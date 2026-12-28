"""Task-version membership in enterprise scale reviews. No source names or subjects."""

import re

from ..files import as_json, parse_json, sha
from ..grading.alerts import LABELS
from . import scale_report as report
from . import scale_review as review
from .records import SCALE_KEY, Conflict

SCHEMA = """
CREATE TABLE IF NOT EXISTS scale_participation (
    source_tag TEXT NOT NULL,
    version_tag TEXT NOT NULL,
    case_id TEXT NOT NULL REFERENCES scale_cases(id),
    first_events INTEGER NOT NULL CHECK(first_events>0),
    PRIMARY KEY (version_tag, case_id)
);
CREATE INDEX IF NOT EXISTS scale_source ON scale_participation(source_tag);
CREATE TABLE IF NOT EXISTS scale_checkpoints (
    source_tag TEXT NOT NULL,
    version_tag TEXT NOT NULL,
    phase TEXT NOT NULL,
    body BLOB NOT NULL,
    PRIMARY KEY (version_tag, phase)
);
CREATE INDEX IF NOT EXISTS scale_proof_source ON scale_checkpoints(source_tag);
"""


def source_tag(m):
    return sha(as_json([m["id"], m["created"]]))


def identity(m):
    tag = source_tag(m)
    return tag, sha(
        as_json([tag, m["generation"], m["revision"], m["seal"], m["stamp"], m["authority"]])
    )


def register(db, case, members):
    if members:
        db.executemany(
            "INSERT INTO scale_participation(source_tag,version_tag,case_id,first_events) VALUES(?,?,?,?) "
            "ON CONFLICT(version_tag,case_id) DO NOTHING",
            (
                (tag, version, case["id"], len(case["events"]))
                for tag, version, archived in members
                if not archived
            ),
        )


def related(db, meta, binding, read):
    first = meta["events"][0]
    rows = db.execute(
        "SELECT c.*,p.first_events FROM scale_participation p JOIN scale_cases c ON c.id=p.case_id "
        "WHERE p.source_tag=? AND p.version_tag=? AND c.binding=? AND c.scene=? AND c.exercise=? "
        "ORDER BY p.case_id",
        (*identity(meta), binding, first["scene"], first["exercise"]),
    )
    # The case body can contain multiple attachments. Release it before reading
    # the next case instead of retaining a whole scope's worth of private text.
    for row in rows:
        case = read(row)
        if case["scope"] != meta["authority"]["scope"]:
            raise Conflict("关联预警范围与本任务不一致。")
        if not SCALE_KEY.fullmatch(case["id"]) or not 0 < row["first_events"] <= len(
            case["events"]
        ):
            raise Conflict(MISMATCH)
        yield {**case, "first_events": row["first_events"]}


def status(case):
    state = case["state"]
    point = {"state": state, "seq": case["seq"], "text": report.STATES[state]}
    if state == review.CLOSED:
        last = next((e for e in reversed(case["events"]) if e["event"] == "resolve"), None)
        if last is None:
            raise Conflict("关联预警缺少处置记录。")
        point.update(
            decision=last["decision"],
            at=last["at"],
            text=report.DECISIONS[last["decision"]],
            basis=report.basis(last["basis"], case["metric"]),
        )
        if not any(e["event"] == "resolve" for e in case["events"][case["first_events"] :]):
            point["text"] += "（记录关联前已有处置，不能据此确认已核对本版本）"
        if not case["live"]:
            point["text"] += "，统计已结束"
    elif state == review.ENDED:
        last = case["events"][-1]
        point.update(at=last["at"], text="自动结束 · " + report.ENDINGS[last["reason"]])
    elif latest := next(
        (e for e in reversed(case["events"]) if e["event"] in ("escalated", "reopened")), None
    ):
        point.update(basis=report.basis(latest["basis"], case["metric"]))
        # A further line reached during an open recheck refreshes the basis,
        # but does not start another round or erase the existing recheck state.
        if "recheck" in latest or any("recheck" in e for e in case["events"]):
            reason = (
                report.RECHECKS[latest["recheck"]["cause"]]
                if "recheck" in latest
                else "复核期间追加达线条件"
            )
            point.update(at=latest["at"], text=point["text"] + " · 再次复核 · " + reason)
    return point


def item(case):
    metric = case["metric"]
    return {
        "id": case["id"],
        "metric": metric,
        "label": LABELS[metric],
        "triggered": case["created"],
        "basis": report.basis(case["trigger"], metric),
        "current": status(case),
    }


MISMATCH = "关联预警与本轮核验记录不一致，请核对本机台账。"


def _fingerprint(case, count):
    # Scale updates can change the latest amount and revision without appending
    # an event. Only the trigger and the event prefix are immutable.
    return sha(
        as_json(
            [
                case[k]
                for k in (
                    "id",
                    "scope",
                    "scene",
                    "exercise",
                    "period",
                    "metric",
                    "created",
                    "trigger",
                    "first_events",
                )
            ]
            + [case["events"][:count]]
        )
    )


def _pin(db, case, owner):
    count = len(case["events"])
    pin = {key: case[key] for key in ("id", "seq", "state", "live")}
    pin.update(count=count, digest=_fingerprint(case, count))
    # A query report can cover other tasks and grants. It is never linked here.
    receipt = db.execute(
        "SELECT report_id AS id,digest AS sha256 FROM scale_exports WHERE case_id=? AND seq=? "
        "AND actor=? AND mode='single' ORDER BY at DESC,rowid DESC LIMIT 1",
        (case["id"], case["seq"], owner),
    ).fetchone()
    if receipt:
        if not re.fullmatch("sra-[0-9a-f]{16}", receipt["id"]) or not re.fullmatch(
            "[0-9a-f]{64}", receipt["sha256"]
        ):
            raise Conflict("关联预警报告编号或摘要异常。")
        pin["report"] = dict(receipt)
    return pin


def freeze(db, meta, phase, binding, grant, cases):
    source, version = identity(meta)
    record = {
        "phase": phase,
        "version": version,
        "binding": binding,
        "required": grant.review_before_approval,
        "cases": [_pin(db, case, grant.alert_reviewer) for case in cases],
    }
    body = as_json(record)
    db.execute(
        "INSERT INTO scale_checkpoints(source_tag,version_tag,phase,body) VALUES (?,?,?,?)",
        (source, version, phase, body),
    )
    return {**meta.get("scale_proofs", {}), phase: sha(body)}


def _point(db, case, pin, owner):
    n = pin["count"]
    if (
        not case
        or not 0 < n <= len(case["events"])
        or pin["seq"] > case["seq"]
        or _fingerprint(case, n) != pin["digest"]
        or (
            pin["seq"] == case["seq"]
            and (
                case["state"] != pin["state"]
                or case["live"] != pin["live"]
                or len(case["events"]) != n
            )
        )
    ):
        raise Conflict(MISMATCH)
    frozen = {
        **case,
        "events": case["events"][:n],
        "state": pin["state"],
        "seq": pin["seq"],
        "live": pin["live"],
    }
    point = status(frozen)
    if receipt := pin.get("report"):
        if not db.execute(
            "SELECT 1 FROM scale_exports WHERE case_id=? AND seq=? AND actor=? AND mode='single' "
            "AND report_id=? AND digest=?",
            (pin["id"], pin["seq"], owner, receipt["id"], receipt["sha256"]),
        ).fetchone():
            raise Conflict(MISMATCH)
        point["report"] = receipt
    return point


def _outcome(pins):
    states = {p["state"] for p in pins}
    if not states:
        return "none"
    if states & review.OPEN:
        return "pending"
    if states == {review.ENDED}:
        return "ended"
    if states == {review.CLOSED}:
        return "handled"
    return "mixed"


def checkpoint_event(meta, phase):
    event = next(
        (
            e
            for e in reversed(meta["events"])
            if e["generation"] == meta["generation"]
            and (
                e["event"] == "archived"
                if phase == "archive"
                else e["event"] == "decision"
                and e["role"] == "compliance"
                and e["decision"] == "approve"
            )
        ),
        None,
    )
    if not event or event["revision"] != meta["revision"]:
        raise Conflict(MISMATCH)
    return event


def checkpoint_data(db, meta, phase, binding):
    source, version = identity(meta)
    evidence = db.execute(
        "SELECT body FROM scale_checkpoints WHERE source_tag=? AND version_tag=? AND phase=?",
        (source, version, phase),
    ).fetchone()
    event = checkpoint_event(meta, phase)
    expected = meta.get("scale_proofs", {}).get(phase)
    if not evidence and expected is None and "scale_recorded" not in event:
        return {"outcome": "legacy", "required": True if event.get("scale_checked") else None}, []
    if (
        not evidence
        or not isinstance(evidence["body"], bytes)
        or sha(evidence["body"]) != expected
        or event.get("scale_recorded") is not True
    ):
        raise Conflict(MISMATCH)
    record = parse_json(evidence["body"])
    required = record["required"]
    if (
        record["phase"] != phase
        or record["version"] != version
        or (phase == "approval" and required is not event.get("scale_checked", False))
    ):
        raise Conflict(MISMATCH)
    if record["binding"] != binding:
        return {"outcome": "restricted"}, []
    pins = record["cases"]
    return {"required": required, "outcome": _outcome(pins)}, pins


def project(db, meta, binding, grant, read, *, detailed):
    data = {}
    checkpoints = {}
    if meta["state"] in ("REVIEWED", "ARCHIVED"):
        data["approval"], checkpoints["approval"] = checkpoint_data(db, meta, "approval", binding)
    if meta["state"] == "ARCHIVED":
        data["archive"], checkpoints["archive"] = checkpoint_data(db, meta, "archive", binding)
    if any(point["outcome"] == "restricted" for point in data.values()):
        return data
    if not detailed and not checkpoints:
        return None
    # Validate the archived evidence even for a shared report. Members without
    # both permissions receive no identifiers, counts, thresholds or decisions.
    expected = {}
    for phase, pins in checkpoints.items():
        for pin in pins:
            expected.setdefault(pin["id"], {})[phase] = pin
    items = []
    for case in related(db, meta, binding, read):
        marks = expected.pop(case["id"], {})
        points = {
            phase: _point(db, case, pin, grant.alert_reviewer) for phase, pin in marks.items()
        }
        if detailed and (meta["state"] != "ARCHIVED" or points):
            items.append(item(case) | points)
    if expected:
        raise Conflict(MISMATCH)
    if detailed and (meta["state"] != "ARCHIVED" or items):
        data["items"] = sorted(items, key=lambda row: row["triggered"], reverse=True)
    return data


def forget(db, meta):
    args = (source_tag(meta),)
    db.execute("DELETE FROM scale_participation WHERE source_tag=?", args)
    db.execute("DELETE FROM scale_checkpoints WHERE source_tag=?", args)
