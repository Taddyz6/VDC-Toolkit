"""Versioned local workspace, independent review and allowlisted export."""

import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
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
from .media.models import DEFAULT_DIR
from .policy import evaluate
from .report import report
from .service.preflight import load_tables
from .service.transform import transform
from .storage import publish, retire_reviews, transaction

ROLES = ("business", "compliance")


def _status(db, digest: str, manifest: dict) -> dict:
    reviews = dict(db.execute("SELECT role, decision FROM reviews WHERE digest=?", (digest,)))
    if manifest["holds"]:
        state = "HOLD"
    elif "reject" in reviews.values():
        state = "REJECTED"
    elif all(reviews.get(role) == "approve" for role in ROLES):
        state = "REVIEWED"
    else:
        state = "REVIEW"
    return {
        "state": state,
        "digest": digest,
        "counts": manifest["stats"]["counts"],
        "rule_check": manifest["rule_check"],
        "candidate_check": manifest["candidate_check"],
        "holds": manifest["holds"],
        "reviews": reviews,
        "review_only": manifest["kind"] == "media",
    }


def _assessment(folder, job, opa, *, candidate=False, observations=(), decision=None):
    observed = {}
    for item in observations:
        for key, value in item["observed"].items():
            observed[key] = max(observed.get(key, 0), value)
    facts = facts_for(job, candidate=candidate, observed=observed)
    if decision is None and facts is not None:
        decision = evaluate(facts, opa=opa)
    suffix = "candidate" if candidate else "source"
    document(
        folder,
        "facts." + suffix,
        {
            "facts": facts,
            "observed": observed,
            "source_batch": job.get("source_batch"),
            "purpose": job["purpose"],
        },
    )
    document(
        folder,
        "decision." + suffix,
        {
            "decision": decision,
            "follow_up": follow_up(decision),
            "scope": "internal_review" if "inputs" in job else "service_review",
        },
    )
    return decision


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


def _process(db, folder, job, sources, sums, opa, data, model, previous, initial, bridge):
    out = folder / "candidate"
    out.mkdir(mode=0o700)
    plan = {"purpose": job["purpose"], "sources": sums, "corrections": job.get("corrections", [])}
    if model is None:
        initial = _assessment(folder, job, opa, decision=initial)
        plan["note_profile"] = job.get("note_profile", "standard")
        document(folder, "plan", {**plan, "columns": data.columns, "outputs": FILENAMES})
        evidence = []
        outputs, stats = transform(
            db,
            data,
            evidence=evidence,
            corrections=job.get("corrections"),
            profile=plan["note_profile"],
        )
        stats["note_profile"] = plan["note_profile"]
        for name, payload in outputs.items():
            (out / name).write_bytes(payload)
            if file_digest(out / name) != sha(payload):
                raise ValueError("候选表写入后回读失败。")
        service_records(folder, sums, data, evidence, stats)
        final = _assessment(folder, job, opa, candidate=True)
    else:
        from .media.pipeline import observations, render, scan

        assets = scan(folder, job, sources, sums, model, previous)
        initial = _assessment(folder, job, opa, observations=observations(job, assets))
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
        stats, checks = render(folder, job, sources, assets, model, bridge=bridge)
        final = _assessment(folder, job, opa, candidate=True, observations=checks.values())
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
        "outputs": {p.name: file_digest(p) for p in out.iterdir()},
        "stats": stats,
        "rule_check": initial,
        "candidate_check": final,
        "holds": holds,
        "artifacts": {p.name: file_digest(p) for p in folder.iterdir() if p != out},
    }


def _rule_hash():
    return sha(read_file(Path(__file__).with_name("policy.rego")))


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
):
    job, sources = read_job(job_path)
    from .media.temporal import MAX_BRIDGE

    if (
        type(bridge) is not int
        or not 0 <= bridge <= MAX_BRIDGE
        or (bridge and job.get("item") not in ("test_video", "camera_video"))
    ):
        raise ValueError("跨帧补框只适用于视频，允许范围为 0 到 6 帧。")
    sums = hashes(sources)
    data = model = None
    if "inputs" in job:
        try:
            from .media.pipeline import detector
        except ImportError:
            raise ValueError("缺少本地影像依赖，请先安装 vdc-toolkit[media]。") from None
        model = detector(models, face_score=face_score, plate_score=plate_score, detail=detail)
    else:
        data = load_tables(sources, job.get("comments", {}))
    source_facts = facts_for(job, candidate=False)
    rules = source_facts is not None
    rule_hash = _rule_hash() if rules else None
    initial = evaluate(source_facts, opa=opa) if model is None and rules else None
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
    task = work / job["job_id"]
    with transaction(task, new=True) as db:
        previous = db.execute("SELECT scope,manifest FROM current").fetchone()
        if previous and previous[0] != scope:
            raise ValueError("接收方、任务或授权范围已变化，请使用新任务编号。")
        if previous and parse_json(previous[1]).get("rule_check") and not rules:
            raise ValueError("当前任务已使用规则核对，不能移除规则事实。")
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
                    db, staging, job, sources, sums, opa, data, model, reuse, initial, bridge
                )
                if rules and rule_hash != _rule_hash():
                    raise ValueError("规则文件已发生变化，请重新核对。")
                if hashes(read_job(job_path)[1]) != sums:
                    raise ValueError("处理期间原件发生变化。")
                manifest["rule_hash"] = rule_hash
                raw = as_json(manifest)
                digest = sha(raw)
                if previous and sha(previous[1]) != digest:
                    retire_reviews(db, sha(previous[1]), attempt)
                folder = task / digest
                (staging / "report.md").write_bytes(report(manifest, digest))
                (staging / "manifest.json").write_bytes(raw)
                _check_bundle(staging, raw, manifest)
                if folder.exists() or folder.is_symlink():
                    try:
                        _check_bundle(folder, raw, manifest)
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
            state = _status(db, digest, manifest)
            _review_snapshot(task, db, state)
            return {"job_id": job["job_id"], **state}
        except Exception:
            db.execute("ROLLBACK TO processing")
            db.execute("UPDATE attempts SET state='failed' WHERE attempt=?", (attempt,))
            db.commit()
            raise


def _check_bundle(folder, raw, manifest):
    candidate = folder / "candidate"
    if folder.is_symlink() or candidate.is_symlink() or not candidate.is_dir():
        raise ValueError("候选目录无效。")
    expected = manifest["outputs"]
    if {p.name for p in candidate.iterdir()} != set(expected):
        raise ValueError("候选文件清单已变化，暂停导出。")
    if (
        {p.name for p in folder.iterdir()}
        != set(manifest["artifacts"]) | {"candidate", "report.md", "manifest.json"}
        or read_file(folder / "manifest.json") != raw
        or read_file(folder / "report.md") != report(manifest, sha(raw))
        or any(file_digest(folder / name) != value for name, value in manifest["artifacts"].items())
    ):
        raise ValueError("处理证据、报告或清单已变化。")
    if any(file_digest(candidate / name) != value for name, value in expected.items()):
        raise ValueError("候选数据已变化，原复核意见失效。")


def _verify(task, db):
    row = db.execute("SELECT manifest,job_path FROM current WHERE singleton=1").fetchone()
    if not row:
        raise ValueError("尚无完整候选版本。")
    raw, job_path = row
    digest = sha(raw)
    manifest = parse_json(raw)
    if manifest["version"] != __version__:
        raise ValueError("程序版本已变化，请重新处理。")
    if manifest["rule_check"] and manifest["rule_hash"] != _rule_hash():
        raise ValueError("规则文件已变化，请重新处理。")
    job, sources = read_job(Path(job_path))
    if hashes(sources) != manifest["sources"] or job["job_id"] != task.name:
        raise ValueError("任务清单或原始文件已变化，须重新处理和复核。")
    _check_bundle(task / digest, raw, manifest)
    return _status(db, digest, manifest), manifest


def _log(db, digest):
    return [
        {"role": role, "by": reviewer, "decision": decision, "recorded_at": when}
        for role, reviewer, decision, when in db.execute(
            "SELECT role,reviewer,decision,recorded_at FROM reviews WHERE digest=? ORDER BY recorded_at",
            (digest,),
        )
    ]


def _review_snapshot(task, db, state):
    with tempfile.TemporaryDirectory(dir=task) as stage:
        document(Path(stage), "review", {**state, "review_log": _log(db, state["digest"])})
        (Path(stage) / "review.json").replace(task / "review.json")


def verify(task: Path) -> dict:
    with transaction(task) as db:
        state, _ = _verify(task, db)
        return {**state, "review_log": _log(db, state["digest"])}


def review(task: Path, digest: str, role: str, reviewer: str, decision: str) -> dict:
    if (
        role not in ROLES
        or decision not in {"approve", "reject"}
        or not SAFE_ID.fullmatch(reviewer)
    ):
        raise ValueError("请核对复核角色、人员编号及结论。")
    with transaction(task) as db:
        state, _ = _verify(task, db)
        if digest != state["digest"] or state["state"] != "REVIEW":
            raise ValueError("版本不匹配或当前状态不允许继续复核。")
        try:
            db.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?)",
                (digest, role, reviewer.casefold(), decision, datetime.now(UTC).isoformat()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("该角色已复核，或同一人员不能兼任两个复核角色。") from None
        new_state = _verify(task, db)[0]
        _review_snapshot(task, db, new_state)
        return new_state


def export(task: Path, digest: str, destination: Path) -> dict:
    if destination.resolve().is_relative_to(task.resolve()):
        raise ValueError("导出目录须与内部任务目录分离。")
    with transaction(task) as db:
        state, manifest = _verify(task, db)
        if state["review_only"]:
            raise ValueError("影像候选只允许内部复核，禁止导出。")
        if digest != state["digest"] or state["state"] != "REVIEWED":
            raise ValueError("需指定当前版本并通过业务、合规两方复核。")
        output = {name: read_file(task / digest / "candidate" / name) for name in FILENAMES}
        if hashes(output) != manifest["outputs"]:
            raise ValueError("交付文件与复核版本不一致。")
        release = {
            "format": 2,
            "purpose": "restart_reproduction",
            "revision": digest,
            "files": hashes(output),
            "sizes": {name: len(raw) for name, raw in output.items()},
        }
        publish(destination, {**output, "manifest.json": as_json(release)})
        return {"state": "EXPORTED", "counts": state["counts"]}
