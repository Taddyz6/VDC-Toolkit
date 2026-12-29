"""Versioned local workspace, independent review and allowlisted export."""

import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import __version__, delivery
from .assessment import facts_for, follow_up
from .audit import document, service_records
from .files import (
    FILENAMES,
    SAFE_ID,
    as_json,
    file_digest,
    hashes,
    parse_json,
    read_file,
    read_job,
    sha,
)
from .grading.automatic import combine, explain_observations, scopes
from .grading.observations import media_profile
from .grading.task import enrich, verify_copy
from .media.models import DEFAULT_DIR
from .policy import evaluate
from .policy import rule_hash as _rule_hash
from .report import report
from .revisions import (
    ROLES,
    RevisionChanged,
    check_bundle,
    observe_scope,
    retire_signoff,
    review_log,
    review_snapshot,
    session,
    status_for,
    verify_current,
)
from .service import approvals
from .service.catalog import trace
from .service.preflight import classify_orders, load_job_tables
from .service.reconcile import compare
from .service.scope import RECORD, assess, require_match
from .service.transform import transform
from .storage import publish, retire_reviews, transaction


def _assessment(folder, jobs, opa, *, candidate=False, observations=(), decision=None):
    observed, methods = {}, {}
    for item in observations:
        for key, value in item["observed"].items():
            if key not in observed or value > observed[key]:
                observed[key] = value
                methods[key] = "副本回读" if candidate else "原件检测"
                if item.get("manual", {}).get(key) == value:
                    methods[key] = "人工补框"
    inputs, decisions, bases = [], [], []
    for i, job in enumerate(jobs):
        facts = facts_for(job, candidate=candidate, observed=observed)
        inputs.append(facts)
        result = decision if not i else None
        if result is None and facts is not None:
            result = evaluate(facts, opa=opa, explain=True)
        if basis := (result or {}).get("basis"):
            enrich(basis, job, facts, observed, candidate, methods)
            explain_observations(basis, job, observed, methods)
            bases.append(basis)
            result = {k: result[k] for k in ("state", "hits", "missing")}
        decisions.append(result)
    decision = combine(decisions)
    basis = bases[0] if bases else None
    if len(jobs) > 1:
        if len(bases) != len(jobs):
            raise ValueError("自动分级缺少相应数据项的判断依据。")
        basis["additional"] = bases[1:]
    suffix = "candidate" if candidate else "source"
    document(
        folder,
        "facts." + suffix,
        {
            "facts": inputs[0],
            **({"additional": inputs[1:]} if len(inputs) > 1 else {}),
            "observed": observed,
            "source_batch": jobs[0].get("source_batch"),
            "purpose": jobs[0]["purpose"],
        },
    )
    document(
        folder,
        "decision." + suffix,
        {
            "decision": decision,
            **({"basis": basis} if basis else {}),
            "follow_up": follow_up(decision),
            "scope": "internal_review" if "inputs" in jobs[0] else "service_review",
        },
    )
    return decision, basis


def _reuse(previous, task, model, sums, job):
    from .media.pipeline import SCAN_FILES

    if not previous:
        return None
    raw = previous[1]
    manifest = parse_json(raw)
    folder = task / sha(raw)
    if (
        manifest["version"] != __version__
        or manifest["kind"] != "media"
        or model.settings != manifest["stats"]["model"]
        or folder.is_symlink()
        or manifest["order"] != [a["asset_id"] for a in job["inputs"]]
        or any(sums[key] != manifest["sources"].get(key) for key in sums if key != "job.json")
    ):
        return None
    try:
        if all(file_digest(folder / name) == manifest["artifacts"][name] for name in SCAN_FILES):
            return folder
    except (OSError, ValueError):
        pass
    return None


def _process(db, folder, job, sources, sums, opa, data, model, previous, initial, bridge, progress):
    out = folder / "candidate"
    out.mkdir(mode=0o700)
    plan = {"purpose": job["purpose"], "sources": sums, "corrections": job.get("corrections", [])}
    classification = None
    if model is None:
        if progress:
            progress("transform", 0)
        plan["note_profile"] = job.get("note_profile", "standard")
        if data.strategy:
            plan["strategy"] = data.strategy
        document(
            folder,
            "plan",
            {**plan, "columns": data.columns, "outputs": FILENAMES, "layout": data.layout},
        )
        evidence = []
        outputs, stats = transform(
            db,
            data,
            evidence=evidence,
            corrections=job.get("corrections"),
            profile=plan["note_profile"],
        )
        stats["note_profile"] = plan["note_profile"]
        if "auto_grade" in job:
            classification = classify_orders(data, job, evidence=evidence)
        jobs = scopes(job, classification, sums)
        initial, source_grade = _assessment(folder, jobs, opa, decision=initial)
        if outputs.keys() != set(FILENAMES):
            raise ValueError("工单候选文件与任务范围不符。")
        for name, payload in outputs.items():
            (out / name).write_bytes(payload)
            if file_digest(out / name) != sha(payload):
                raise ValueError("候选表写入后回读失败。")
        service_records(folder, sums, data, evidence, stats)
        del evidence
        if progress:
            progress("reconcile", 0)
        comparison = compare(db, folder, job, sums, data, sources.get(RECORD))
        require_match(comparison)
        document(folder, "scope-check", comparison)
        document(folder, "catalog", trace(data, comparison))
        stats.update({k: v for k, v in comparison.items() if k != "issues"})
        final, copy_grade = _assessment(folder, jobs, opa, candidate=True)
    else:
        from .media.pipeline import observations, render, scan

        assets = scan(folder, job, sources, sums, model, previous, progress=progress)
        planned = {
            a["asset_id"] + (".mp4" if a["type"] == "video" else ".png") for a in job["inputs"]
        }
        if {a["output"] for a in assets} != planned or len(assets) != len(planned):
            raise ValueError("影像资产清单与任务范围不符。")
        if "auto_grade" in job:
            classification = media_profile(job["inputs"][0]["type"], assets, sums)
        jobs = scopes(job, classification, sums)
        initial, source_grade = _assessment(
            folder, jobs, opa, observations=observations(job, assets)
        )
        document(
            folder,
            "plan",
            {
                **plan,
                "retain": job["retain"],
                "settings": model.settings,
                "mask": "solid_black",
                "bridge": bridge,
                "targets": "findings.jsonl",
                "outputs": [a["output"] for a in assets],
            },
        )
        stats, checks = render(
            folder, job, sources, assets, model, bridge=bridge, progress=progress
        )
        if {p.name for p in out.iterdir()} != planned:
            raise ValueError("影像候选文件与任务范围不符。")
        final, copy_grade = _assessment(
            folder, jobs, opa, candidate=True, observations=checks.values()
        )
    output_digests = {p.name: file_digest(p) for p in out.iterdir()}
    verify_copy(job, output_digests)
    holds = []
    if model is not None:
        if job["jurisdictions"] != ["CN"]:
            holds.append("适用地区需另行核实")
        if stats["counts"]["gap_hints"]:
            holds.append("断检提示或跨帧补框待确认")
        if stats["counts"]["possible_residuals"]:
            holds.append("副本疑似残留")
    for decision, title in ((initial, "原件"), (final, "副本")):
        if decision and decision["state"] != "clear_for_tested_rules":
            holds.append(title + "规则命中或待补证")
    return {
        "version": __version__,
        "context": {
            key: job[key]
            for key in (
                "job_id",
                "purpose",
                "scene",
                "item",
                "source_batch",
                "jurisdictions",
                "assessment_mode",
            )
            if key in job
        },
        "kind": "media" if model is not None else "service",
        "order": [a["asset_id"] for a in job.get("inputs", [])],
        "sources": sums,
        "outputs": output_digests,
        **({"classification": classification} if classification else {}),
        **(
            {"grading": {"source": source_grade, "candidate": copy_grade}}
            if source_grade and copy_grade
            else {}
        ),
        "stats": stats,
        "rule_check": initial,
        "candidate_check": final,
        "holds": holds,
        "artifacts": {p.name: file_digest(p) for p in folder.iterdir() if p != out},
    }


def run(
    job_path: Path,
    work: Path,
    *,
    opa="opa",
    models=DEFAULT_DIR,
    face_score=0.65,
    plate_score=0.5,
    detail=False,
    bridge=0,
    progress=None,
):
    """Optionally emit (stage, completed_frames) during processing, never after commit."""
    if progress:
        progress("prepare", 0)
    job, sources = read_job(job_path)
    from .media.temporal import MAX_BRIDGE

    if (
        type(bridge) is not int
        or not 0 <= bridge <= MAX_BRIDGE
        or (bridge and job.get("item") not in ("test_video", "camera_video"))
    ):
        raise ValueError("跨帧补框只适用于视频，允许范围为 0 到 6 帧。")
    sums = hashes(sources)
    task = work / job["job_id"]
    data = model = assessment = None
    if "inputs" in job:
        try:
            from .media.pipeline import detector
        except ImportError:
            raise ValueError("缺少本地影像依赖，请先安装 vdc-toolkit[media]。") from None
        model = detector(models, face_score=face_score, plate_score=plate_score, detail=detail)
    else:
        data = load_job_tables(sources, job)
        if (task / "state.sqlite3").exists():
            with transaction(task) as db:
                observe_scope(task, db)
        assessment = assess(job, sources.get(RECORD), data)
        require_match(assessment)
    source_facts = None if "auto_grade" in job else facts_for(job, candidate=False)
    rules = source_facts is not None or "auto_grade" in job
    rule_hash = _rule_hash() if rules else None
    initial = (
        evaluate(source_facts, opa=opa, explain=True)
        if model is None and source_facts is not None
        else None
    )
    scope = sha(
        as_json(
            {
                k: job[k]
                for k in (
                    "job_id",
                    "purpose",
                    "recipient",
                    "authorization_ref",
                    "source_batch",
                    "jurisdictions",
                    "scene",
                    "item",
                    "assessment_mode",
                    "retain",
                )
                if k in job
            }
        )
    )
    with session(task, new=True) as db:
        previous = db.execute("SELECT scope,manifest,job_path FROM current").fetchone()
        if previous and previous[0] != scope:
            raise ValueError("接收方、任务或授权范围已变化，请使用新任务编号。")
        if previous and parse_json(previous[1]).get("rule_check") and not rules:
            raise ValueError("当前任务已使用规则核对，不能移除规则事实。")
        if previous and data is not None:
            approvals.require_successor(db, previous[1], assessment)
            if (
                RECORD in parse_json(previous[1])["sources"]
                and Path(previous[2]).parent.resolve() != job_path.parent.resolve()
            ):
                raise ValueError("批准记录来源目录变更，请使用新任务编号。")
        reuse = _reuse(previous, task, model, sums, job) if model is not None else None
        attempt = db.execute(
            "INSERT INTO attempts(started,state,scan_reused) VALUES(?,?,?)",
            (datetime.now(UTC).isoformat(), "started", int(bool(reuse))),
        ).lastrowid
        # Keep a record of failed work but roll back any new aliases and approvals.
        db.execute("SAVEPOINT processing")
        try:
            with tempfile.TemporaryDirectory(prefix=".vdc-", dir=task) as scratch:
                staging = Path(scratch) / "revision"
                staging.mkdir(mode=0o700)
                manifest = _process(
                    db,
                    staging,
                    job,
                    sources,
                    sums,
                    opa,
                    data,
                    model,
                    reuse,
                    initial,
                    bridge,
                    progress,
                )
                if progress:
                    progress("verify", 0)
                if rules and rule_hash != _rule_hash():
                    raise ValueError("规则文件已发生变化，请重新核对。")
                if hashes(read_job(job_path)[1]) != sums:
                    raise ValueError("处理期间原件发生变化。")
                if data is not None:
                    require_match(assess(job, sources.get(RECORD), data))
                manifest["rule_hash"] = rule_hash
                raw = as_json(manifest)
                digest = sha(raw)
                if previous and sha(previous[1]) != digest:
                    retire_reviews(db, sha(previous[1]), attempt)
                folder = task / digest
                (staging / "report.md").write_bytes(report(manifest, digest))
                (staging / "manifest.json").write_bytes(raw)
                # Reopen the serialized representation, exactly as verify will.
                check_bundle(staging, raw, parse_json(raw))
                if folder.exists() or folder.is_symlink():
                    try:
                        check_bundle(folder, raw, manifest)
                    except (OSError, ValueError):
                        if folder.is_symlink():
                            raise ValueError("候选版本路径为符号链接。") from None
                        folder.rename(task / f".quarantine-{attempt}-{digest}")
                        retire_reviews(db, digest, attempt)
                        staging.rename(folder)
                else:
                    retire_reviews(db, digest, attempt)
                    staging.rename(folder)
            db.execute(
                "INSERT OR REPLACE INTO current VALUES(1,?,?,?)",
                (raw, str(job_path.absolute()), scope),
            )
            db.execute(
                "UPDATE attempts SET state='complete',digest=? WHERE attempt=?", (digest, attempt)
            )
            state = status_for(db, digest, manifest)
            review_snapshot(task, db, state)
            return {"job_id": job["job_id"], **state}
        except Exception:
            db.execute("ROLLBACK TO processing")
            db.execute("UPDATE attempts SET state='failed' WHERE attempt=?", (attempt,))
            db.commit()
            raise


def reconcile(
    task: Path,
    *,
    scope: Path | None = None,
    release: Path | None = None,
    recipient: str | None = None,
    page: bool = False,
) -> dict:
    """Diagnose the actual current copy. A separate proposal can never grant access."""
    if (scope is not None and release is not None) or (recipient is not None and release is None):
        raise ValueError("试算范围和核对导出目录应分开进行。接收方代号仅用于核对导出目录。")
    with session(task) as db:
        row = db.execute("SELECT manifest,job_path FROM current WHERE singleton=1").fetchone()
        if not row:
            raise ValueError("尚无完整候选版本。")
        raw, source = row
        manifest = parse_json(raw)
        if manifest["version"] != __version__ or manifest["kind"] != "service":
            raise ValueError("仅支持当前程序生成的工单版本。")
        digest = sha(raw)
        folder = task / digest
        try:
            job, sources = read_job(Path(source))
            sums = hashes(sources)
        except (ValueError, OSError):
            raise RevisionChanged("当前任务或原始文件不可读，请重新核验。") from None
        if any(p.is_symlink() or not p.is_dir() for p in (folder, folder / "candidate")):
            raise RevisionChanged("当前候选目录无效，请重新处理。")
        if job["job_id"] != task.name or any(
            sums.get(k) != manifest["sources"].get(k) for k in ("job.json", *FILENAMES)
        ):
            raise RevisionChanged("任务或原表已变化，请先重新处理。")
        data = load_job_tables(sources, job)
        approval = read_file(scope) if scope is not None else sources.get(RECORD)
        result = compare(db, folder, job, manifest["sources"], data, approval, release=release)
        issues = result["issues"]
        status = status_for(db, digest, manifest)
        if invalid := approvals.invalidation(db, digest):
            issues.append(invalid[0])
        if release is not None:
            delivery.check(
                db,
                release,
                digest,
                manifest,
                job,
                recipient,
                status["state"],
                issues,
            )
        if sums != manifest["sources"]:
            issues.append("当前批准范围已变化，请重新处理和复核")
        if manifest["rule_check"] and manifest["rule_hash"] != _rule_hash():
            issues.append("规则版本已变化")
            retire_signoff(task, db)
        if result["scope"]["status"] == "internal_only":
            issues.append("未提供独立批准范围，仅限内审")
        try:
            check_bundle(folder, raw, manifest)
        except (ValueError, OSError):
            issues.append("当前候选、清单或处理证据与生成版本不一致")
            retire_signoff(task, db)
        if (
            scope is None
            and release is None
            and issues
            and not invalid
            and RECORD in manifest["sources"]
        ):
            retire_signoff(task, db)
        status = status_for(db, digest, manifest)
        result = {
            "state": "NEEDS_REVIEW" if issues else "MATCH",
            "mode": "release"
            if release is not None
            else ("proposal" if scope is not None else "candidate"),
            "digest": digest,
            "review_state": "HOLD" if invalid else status["state"],
            "rules": {
                kind: (manifest[key] or {}).get("state")
                for kind, key in (("source", "rule_check"), ("candidate", "candidate_check"))
            },
            "counts": manifest["stats"]["counts"],
            "cells": sum(len(data.tables[t]) * len(cols) for t, cols in data.columns.items()),
            **result,
        }
        if page:
            from .review.scope_page import publish_page

            result["page"] = publish_page(task, result, trace(data, result))
        return result


def verify(task: Path) -> dict:
    with session(task) as db:
        state, manifest = verify_current(task, db)
        if manifest["kind"] == "service":
            state["deliveries"] = delivery.active(db, state["digest"])
        return {**state, "review_log": review_log(db, state["digest"])}


def review(task: Path, digest: str, role: str, reviewer: str, decision: str) -> dict:
    if (
        role not in ROLES
        or decision not in {"approve", "reject"}
        or not SAFE_ID.fullmatch(reviewer)
    ):
        raise ValueError("请核对复核角色、人员编号及结论。")
    with session(task) as db:
        state, _ = verify_current(task, db)
        if digest != state["digest"] or state["state"] != "REVIEW":
            raise ValueError("版本不匹配或当前状态不允许继续复核。")
        try:
            db.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?)",
                (digest, role, reviewer.casefold(), decision, datetime.now(UTC).isoformat()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("该角色已复核，或同一人员不能兼任两个复核角色。") from None
        new_state = verify_current(task, db, repeat=True)[0]
        review_snapshot(task, db, new_state)
        return new_state


def export(task: Path, digest: str, destination: Path, *, recipient: str | None = None) -> dict:
    if destination.resolve().is_relative_to(task.resolve()):
        raise ValueError("导出目录须与内部任务目录分离。")
    with session(task) as db:
        state, manifest = verify_current(task, db, recipient=recipient)
        if manifest["kind"] == "media":
            raise ValueError("影像候选只允许内部复核，禁止导出。")
        if state["review_only"]:
            raise ValueError("缺少独立批准范围，工单候选只允许内部复核。")
        if digest != state["digest"] or state["state"] != "REVIEWED":
            raise ValueError("需指定当前版本并通过业务、合规两方复核。")
        output = {name: read_file(task / digest / "candidate" / name) for name in FILENAMES}
        if hashes(output) != manifest["outputs"]:
            raise RevisionChanged("交付文件与复核版本不一致。")
        receipt, files = delivery.prepare(digest, output)

        def confirm(staging):
            # A change during staging must stop publication and roll back the receipt.
            delivery.issue(db, digest, receipt, files, staging)
            verify_current(task, db, recipient=recipient, repeat=True)

        publish(destination, files, before_publish=confirm)
        return {"state": "EXPORTED", "counts": state["counts"], "receipt": receipt}
