"""Remember observed approval changes across restores of old files.

Only the bound record beside the original job can invalidate reviews here.
An alternative scope supplied for a diagnostic comparison has no authority.
"""

from datetime import UTC, datetime
from pathlib import Path

from ..files import parse_json, read_file, sha
from ..storage import retire_reviews
from .scope import RECORD, parse_record, validity


def invalidation(db, digest):
    return db.execute(
        "SELECT reason,blocked_through FROM invalidations WHERE digest=?", (digest,)
    ).fetchone()


def _change(path, bound):
    revision = bound["revision"]
    try:
        raw = read_file(path)
        record = parse_record(raw)
    except (ValueError, OSError):
        return "批准范围缺失或记录无效", revision
    if record["scope_id"] != bound["scope_id"]:
        return "批准范围编号已变化", revision
    status = validity(record)
    if status in ("revoked", "expired", "rejected"):
        reason = {"revoked": "已撤销", "expired": "已过期", "rejected": "已退回"}[status]
        return "批准范围" + reason, max(revision, record["revision"])
    if status != "active" or sha(raw) != bound["record_sha256"]:
        return "批准范围已变化或不再有效", max(revision, record["revision"] - 1)
    return None


def observe(db):
    """Retire active decisions once per digest, even if the next operation fails."""
    row = db.execute("SELECT manifest,job_path FROM current WHERE singleton=1").fetchone()
    if not row:
        return None
    raw, source = row
    manifest = parse_json(raw)
    bound = manifest["stats"].get("scope", {})
    if bound.get("status") != "active":
        return None
    change = _change(Path(source).parent / RECORD, bound)
    if not change:
        return None
    digest = sha(raw)
    reason, floor = change
    previous = invalidation(db, digest)
    if previous and previous[1] >= floor:
        return None
    now = datetime.now(UTC).isoformat()
    db.execute(
        "INSERT OR REPLACE INTO invalidations VALUES (?,?,?,?)", (digest, reason, floor, now)
    )
    attempt = db.execute(
        "INSERT INTO attempts(started,state,digest) VALUES(?,?,?)",
        (now, "scope_invalidated", digest),
    ).lastrowid
    retire_reviews(db, digest, attempt)
    return manifest, digest, reason


def require_current(db, digest):
    if stale := invalidation(db, digest):
        raise ValueError(stale[0] + "，请使用更高版本的批准记录重新处理和复核。")


def require_successor(db, previous_raw, assessment):
    """A new revision can narrow permissions but cannot replace the linked activity."""
    prior = parse_json(previous_raw)["stats"].get("scope", {})
    if prior.get("status") != "active":
        return
    if not assessment or assessment["status"] != "active":
        raise ValueError("当前任务已绑定批准范围，不能移除。")
    if prior["scope_id"] != assessment["scope_id"]:
        raise ValueError("批准范围编号已变化，请使用新任务编号。")
    stale = invalidation(db, sha(previous_raw))
    if not stale and assessment["record_sha256"] == prior["record_sha256"]:
        return
    floor = stale[1] if stale else prior["revision"]
    if assessment["revision"] <= floor:
        raise ValueError(f"批准范围已变化，需提供高于 {floor} 的批准版本并重新复核。")
