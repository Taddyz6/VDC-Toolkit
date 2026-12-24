"""Revision integrity, review snapshots and observed changes in a task transaction."""

import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .audit import document
from .files import as_json, file_digest, hashes, parse_json, read_file, read_job, sha
from .policy import rule_hash
from .report import report
from .service import approvals
from .service.preflight import load_tables
from .service.reconcile import compare
from .service.scope import RECORD, assess, layout_for, require_match
from .storage import retire_reviews, transaction

ROLES = ("business", "compliance")


def observe_scope(task, db):
    event = approvals.observe(db)
    if event is not None:
        manifest, digest, reason = event
        state = status_for(db, digest, manifest)
        state.update(
            state="HOLD",
            holds=[*state["holds"], reason],
            scope={**state["scope"], "status": "invalidated"},
        )
        review_snapshot(task, db, state)


@contextmanager
def session(task, *, new=False):
    """Do not undo an observed withdrawal when rejecting the attempted operation."""
    with transaction(task, new=new) as db:
        observe_scope(task, db)
        db.execute("SAVEPOINT operation")
        try:
            yield db
        except Exception as error:
            if db.in_transaction:
                db.execute("ROLLBACK TO operation")
            else:
                # A failed generation already recorded its failed attempt.
                db.execute("BEGIN IMMEDIATE")
            observe_scope(task, db)
            if isinstance(error, RevisionChanged):
                retire_signoff(task, db)
            db.commit()
            raise


def status_for(db, digest: str, manifest: dict) -> dict:
    reviews = {entry["role"]: entry["decision"] for entry in review_log(db, digest)}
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
        "review_only": manifest["kind"] == "media" or RECORD not in manifest["sources"],
        **({"scope": manifest["stats"]["scope"]} if "scope" in manifest["stats"] else {}),
    }


def review_log(db, digest):
    """A rejection follows the exact bytes through repair and revision switches."""
    return [
        {"role": role, "by": reviewer, "decision": decision, "recorded_at": when}
        for role, reviewer, decision, when in db.execute(
            """SELECT role,reviewer,decision,recorded_at FROM reviews WHERE digest=?
               UNION ALL
               SELECT role,reviewer,decision,recorded_at FROM review_history
               WHERE digest=? AND decision='reject' ORDER BY recorded_at""",
            (digest, digest),
        )
    ]


def review_snapshot(task, db, state):
    with tempfile.TemporaryDirectory(dir=task) as stage:
        document(Path(stage), "review", {**state, "review_log": review_log(db, state["digest"])})
        (Path(stage) / "review.json").replace(task / "review.json")


def check_bundle(folder, raw, manifest):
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


class RevisionChanged(ValueError):
    """The approved input or recorded output is no longer reproducible."""


def retire_signoff(task, db):
    current = db.execute("SELECT manifest FROM current WHERE singleton=1").fetchone()
    if not current:
        return
    raw = current[0]
    digest = sha(raw)
    manifest = parse_json(raw)
    state = status_for(db, digest, manifest)
    if not state["reviews"] or state["state"] == "REJECTED":
        return
    attempt = db.execute(
        "INSERT INTO attempts(started,state,digest) VALUES(?,?,?)",
        (datetime.now(UTC).isoformat(), "evidence_changed", digest),
    ).lastrowid
    retire_reviews(db, digest, attempt)
    state = status_for(db, digest, manifest)
    review_snapshot(task, db, {**state, "notice": "受控内容曾发生变化，原签字已归档，需重新核验。"})


def verify_current(task, db, *, recipient=None, repeat=False):
    """Recheck all bytes. Replay content once per locked review or export operation."""
    row = db.execute("SELECT manifest,job_path FROM current WHERE singleton=1").fetchone()
    if not row:
        raise ValueError("尚无完整候选版本。")
    raw, job_path = row
    digest = sha(raw)
    manifest = parse_json(raw)
    if manifest["version"] != __version__:
        raise ValueError("程序版本已变化，请重新处理。")
    service = manifest["kind"] == "service"
    if service:
        approvals.require_current(db, digest)
    try:
        if manifest["rule_check"] and manifest["rule_hash"] != rule_hash():
            raise ValueError("规则文件已变化，请重新处理。")
        job, sources = read_job(Path(job_path))
        if hashes(sources) != manifest["sources"] or job["job_id"] != task.name:
            raise ValueError("任务清单或原始文件已变化，须重新处理和复核。")
        check_bundle(task / digest, raw, manifest)
        if service:
            if not repeat:
                data = load_tables(sources, job.get("comments", {}), layout=layout_for(job))
                result = compare(
                    db, task / digest, job, manifest["sources"], data, sources.get(RECORD)
                )
                require_match(result)
                if read_file(task / digest / "scope-check.json") != as_json(result):
                    raise ValueError("范围核对结果与候选版本不一致。")
            require_match(assess(job, sources.get(RECORD), None))
    except OSError:
        raise RevisionChanged("核验所需文件无法读取，请检查受控目录。") from None
    except ValueError as error:
        raise RevisionChanged(str(error)) from None
    if service and recipient is not None and job["recipient"] != recipient:
        raise ValueError("接收方代号与批准范围不一致。")
    return status_for(db, digest, manifest), manifest
