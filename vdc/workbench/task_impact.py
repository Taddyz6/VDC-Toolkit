"""Post-approval checks on the exact versions present when a scale review reopened.

The original tasks, checkpoints and case events are read-only here. One journal
per authorized task version coalesces several indicators and later reopenings.
"""

from collections import Counter, deque

from ..files import as_json, parse_json, sha
from . import scale_review as review
from . import scale_sources as sources
from . import task_remediation as remedy
from . import task_scale
from .access import Denied, visible
from .records import Conflict, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS scale_impacts (
    binding TEXT NOT NULL,
    source_tag TEXT NOT NULL,
    version_tag TEXT NOT NULL,
    state TEXT NOT NULL,
    remedy TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL,
    body BLOB NOT NULL,
    token TEXT NOT NULL,
    PRIMARY KEY(binding,version_tag)
);
CREATE INDEX IF NOT EXISTS impact_source ON scale_impacts(source_tag);
"""
HISTORICAL = {"REVIEWED", "ARCHIVED"}
STEPS = {"review": "历史任务复核", "material": "补充任务材料", "ready": "复核任务补件"}
TOPICS = {"authority", "purpose", "basis"}
DECISIONS = {"maintain": "维持原审批", "followup": "另行整改"}
REASONS = {
    "covered": "原审批已有对应处置依据，需按本次达线情况重新复核",
    "gap": "原处置缺少本版本的参与凭据，需补充材料",
    "late": "原审批引用的处置未纳入本版本，需补充授权依据",
    "unlinked": "原审批未关联本次预警，需补充授权依据",
    "pending": "原审批时预警未完成人工处置，需补充材料",
    "legacy": "历史审批未留存可核验的预警依据，需补充材料",
}
STAGES = {"REVIEWED": "已审批", "ARCHIVED": "已归档"}
STATES = {"review": "待复核", "material": "待补件", "ready": "补件待复核", "done": "已办结"}
MISMATCH = "历史任务复核依据不一致，请核对本机记录。"
# Only checksums of exact, binding- and version-specific journals. No file,
# report, user, authorization decision or plaintext survives in this cache.
_SCANNED = deque(maxlen=128)


def upgrade(db):
    """Derive only the routing column on old ledgers, never change existing records."""
    if any(row["name"] == "remedy" for row in db.execute("PRAGMA table_info(scale_impacts)")):
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE scale_impacts ADD COLUMN remedy TEXT NOT NULL DEFAULT ''")
        rows = db.execute("SELECT binding,version_tag,body,token FROM scale_impacts")
        for row in rows:
            try:
                if not isinstance(row["body"], bytes) or sha(row["body"]) != row["token"]:
                    continue
                data = parse_json(row["body"])
                if data["binding"] != row["binding"] or data["version"] != row["version_tag"]:
                    continue
                status = remedy.Timeline(data["events"]).state
            except (KeyError, TypeError, AttributeError, ValueError, IndexError):
                continue
            if status:
                db.execute(
                    "UPDATE scale_impacts SET remedy=? WHERE binding=? AND version_tag=?",
                    (status, row["binding"], row["version_tag"]),
                )


def eligible(meta, who):
    return bool(
        meta.get("authority")
        and meta["state"] in HISTORICAL
        and who["role"] in ("applicant", "compliance")
        and visible(meta, who)
    )


def _read(db, binding, meta, *, applicant=False):
    source, version = task_scale.identity(meta)
    row = db.execute(
        "SELECT * FROM scale_impacts WHERE binding=? AND version_tag=?", (binding, version)
    ).fetchone()
    if not row or (applicant and row["state"] != "material" and row["remedy"] in ("", "draft")):
        return None
    if row["source_tag"] != source:
        raise Conflict(MISMATCH)
    return _checked(row, meta["handlers"])


def _checked(row, handlers):
    if not isinstance(row["body"], bytes) or sha(row["body"]) != row["token"]:
        raise Conflict(MISMATCH)
    try:
        value = parse_json(row["body"])
        last = value["events"][-1]
        scanned = row["token"] in _SCANNED
        track = remedy.Timeline(value["events"], handlers, scan_attachments=not scanned)
        if (
            row["remedy"] == track.state
            and value["version"] == row["version_tag"]
            and value["binding"] == row["binding"]
            and row["state"] == last["state"]
            and row["updated"] == last["at"]
        ):
            if track.cycles and not scanned:
                _SCANNED.append(row["token"])
            return value["events"], row["token"], track
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        pass
    raise Conflict(MISMATCH)


def holds_task(db, meta):
    """Cleanup removes all bindings. Check each journal even if the index says closed."""
    rows = db.execute(
        "SELECT * FROM scale_impacts WHERE source_tag=?", (task_scale.source_tag(meta),)
    )
    for row in rows:
        if row["remedy"] not in ("", "accepted"):
            return True
        try:
            _checked(row, meta["handlers"])
        except Conflict:
            return True
    return False


def _verified(db, binding, meta, *, applicant=False):
    """Reject a follow-up whose underlying approval or archive is no longer verifiable."""
    record = _read(db, binding, meta, applicant=applicant)
    if record:
        phases = ("approval", "archive") if meta["state"] == "ARCHIVED" else ("approval",)
        for phase in phases:
            status, _ = task_scale.checkpoint_data(db, meta, phase, binding)
            if status["outcome"] == "restricted":
                raise Conflict(MISMATCH)
    return record


def _save(db, binding, meta, events, token):
    source, version = task_scale.identity(meta)
    body = as_json({"binding": binding, "version": version, "events": events})
    last = events[-1]
    status = remedy.Timeline(events, meta["handlers"]).state
    if token is None:
        cursor = db.execute(
            "INSERT INTO scale_impacts(binding,source_tag,version_tag,state,updated,body,token,remedy) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(binding,version_tag) DO NOTHING",
            (binding, source, version, last["state"], last["at"], body, sha(body), status),
        )
    else:
        cursor = db.execute(
            "UPDATE scale_impacts SET state=?,updated=?,body=?,token=?,remedy=? "
            "WHERE binding=? AND source_tag=? AND version_tag=? AND token=?",
            (last["state"], last["at"], body, sha(body), status, binding, source, version, token),
        )
    if cursor.rowcount != 1:
        raise Conflict("历史任务复核已更新，请刷新。")


def _stage_and_reason(db, meta, binding, case, point, tag, when, recovering, manifests):
    # A pin counts events, not case revisions. This also disambiguates
    # approvals and reopenings stamped within the same millisecond.
    stage = None
    reason = "unlinked"
    for phase, label in (("approval", "REVIEWED"), ("archive", "ARCHIVED")):
        if phase == "archive" and meta["state"] != "ARCHIVED":
            break
        status, pins = task_scale.checkpoint_data(db, meta, phase, binding)
        if status["outcome"] == "restricted":
            return None
        pin = next((p for p in pins if p["id"] == case["id"]), None)
        if pin and pin["count"] >= point:
            break
        if not pin and recovering and task_scale.checkpoint_event(meta, phase)["at"] >= when:
            break
        stage = label
        if phase == "approval":
            if status["outcome"] == "legacy":
                reason = "legacy"
            elif pin:
                reason = "pending"
                if pin["state"] == review.CLOSED:
                    position = pin["count"]
                    # Only positive membership in the reviewed snapshot is proof.
                    approved = case["events"][position - 1]
                    if position not in manifests:
                        manifests[position] = sources.pinned_versions(db, case, position)
                    known = manifests[position]
                    reason = "late" if known is not None and tag not in known else "gap"
                    if approved["event"] == "resolve" and known and tag in known:
                        # A gap in a different contribution does not by itself
                        # establish a missing document for this applicant.
                        reason = "covered"
    return (stage, reason) if stage else None


def assess(db, binding, case, records, members, *, recovering):
    """Publish at most one reason per (case, reopening, verified task version)."""
    events = review.display_events(case)
    point = next((n for n, e in reversed(list(enumerate(events, 1))) if "recheck" in e), None)
    if not point or case["state"] not in review.OPEN:
        return
    event = events[point - 1]
    try:
        tags = sources.pinned_versions(db, case, point)
    except Conflict:
        # A damaged pre-upgrade point is never reconstructed from today's data.
        # Reading or acting on that point will fail closed on the original proof.
        if recovering:
            return
        raise
    if not tags:
        # Never replace an absent historical manifest with today's members.
        return
    proof = sha(as_json(event))
    manifests = {}
    verified = {version for _, version, _ in members}
    for _, meta in records:
        if meta["state"] not in HISTORICAL:
            continue
        _, version = task_scale.identity(meta)
        tag = sources.version_tag(case, version)
        if version not in verified or tag not in tags:
            continue
        try:
            history, token, _ = _read(db, binding, meta) or ([], None, None)
            if any(e.get("case") == case["id"] and e["point"] == point for e in history):
                continue
            outcome = _stage_and_reason(
                db, meta, binding, case, point, tag, event["at"], recovering, manifests
            )
        except Conflict:
            # A damaged task record must not suppress a scope warning or
            # unrelated recipients. Never replace it or assign on a guess.
            # Writes below remain in the same transaction as the alert.
            continue
        if not outcome:
            continue
        stage, reason = outcome
        state = history[-1]["state"] if history else "done"
        entry = {
            "case": case["id"],
            "point": point,
            "kind": "assess",
            "at": event["at"],
            "stage": stage,
            "reason": reason,
            "proof": proof,
        }
        # Keep a single existing invitation or a pending response. A reviewer
        # can ask a different question after considering all of the grounds.
        if reason != "covered" and state in ("done", "review"):
            state = "material"
            entry["topic"] = "authority"
        elif state == "done":
            state = "review"
        entry["state"] = state
        _save(db, binding, meta, [*history, entry], token)


def route(data, who, state, status, updated, handlers):
    applicant = who["role"] == "applicant"
    actions = []
    if status in remedy.STEPS and (status in remedy.APPLICANT) == applicant:
        actions.append(remedy.STEPS[status])
    if state in STEPS and (state == "material") == applicant:
        actions.append(STEPS[state])
    if not actions:
        # Waiting for the other party is trackable, never another todo.
        if data["state"] == "ARCHIVED" and status in ("submitted", "requested", "returned"):
            role = "compliance" if status == "submitted" else "applicant"
            data.update(
                step=remedy.STEPS[status],
                handler=handlers[role],
                handler_role=role,
                updated=max(data["updated"], updated),
            )
        return
    data.update(
        mine=True,
        handled=False,
        step=" · ".join(actions),
        handler=who["id"],
        handler_role=who["role"],
        updated=max(data["updated"], updated),
    )


def inbox(db, binding, selected, who):
    """Read only status fields for eligible versions, without polling one task at a time."""
    versions = list(selected)
    for start in range(0, len(versions), 400):
        batch = versions[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        states = db.execute(
            "SELECT version_tag,source_tag,state,remedy,updated FROM scale_impacts "
            f"WHERE binding=? AND version_tag IN ({placeholders}) "
            "AND (state!='done' OR remedy NOT IN ('','accepted'))",
            (binding, *batch),
        )
        for version, source, state, status, updated in states:
            expected, row, handlers = selected[version]
            if expected == source:
                route(row, who, state, status, updated, handlers)


def _progress(events):
    """The first disposition following an assessment seals that round."""
    end = None
    completed = {}
    for i in reversed(range(len(events))):
        event = events[i]
        if event["kind"] == "resolve":
            end = i
        elif event["kind"] == "assess":
            completed[i] = end
    return completed


def _outcome(events, position, track):
    if position is not None:
        end = events[position]
        return {
            "state": "done",
            "outcome": DECISIONS[end["decision"]],
            "resolved": end["at"],
            **track.summary(position),
        }
    state = events[-1]["state"]
    return {"state": state, "outcome": STATES[state]}


def _check_event(db, meta, case, entry):
    point = entry["point"]
    tag = sources.version_tag(case, task_scale.identity(meta)[1])
    events = review.display_events(case)
    if (
        not 0 < point <= len(events)
        or "recheck" not in events[point - 1]
        or sha(as_json(events[point - 1])) != entry["proof"]
        or tag not in (sources.pinned_versions(db, case, point) or ())
    ):
        raise Conflict(MISMATCH)
    return events[point - 1]


def _measurement(case, point, event):
    """Return only the two frozen amounts and lines reached at this reopening."""
    sample = event["basis"]
    row = sample["row"]
    previous = next(
        (e["basis"] for e in reversed(case["events"][: point - 1]) if e["event"] == "resolve"), None
    )
    if previous is None or previous["row"]["value"] != event["recheck"]["previous"]:
        raise Conflict(MISMATCH)
    conditions = []
    for key in sample["lines"]:
        line = row[key]
        label = "内部管理线" if key == "internal" else line["code"] + " 规模条件"
        conditions.append(
            {"label": label, "limit": line["limit"], "new": key in event.get("lines", ())}
        )
    return {
        "unit": row["unit"],
        "cause": event["recheck"]["cause"],
        "previous": event["recheck"]["previous"],
        "previous_incomplete": review.incomplete(previous),
        "amount": row["value"],
        "incomplete": review.incomplete(sample),
        "conditions": conditions,
    }


def project(db, binding, meta, who, grant, read):
    if not eligible(meta, who):
        return None
    applicant = who["role"] == "applicant"
    record = _verified(db, binding, meta, applicant=applicant)
    if not record:
        return None
    events, token, track = record
    state = events[-1]["state"]
    work = {"state": state, "token": token}
    if state == "material":
        work["topic"] = next(e["topic"] for e in reversed(events) if "topic" in e)
    # A different compliance assignee may review only their own task, never
    # the case, its scope totals or sources from another department.
    items = []
    closed = _progress(events)
    for i, entry in enumerate(events):
        if entry["kind"] != "assess":
            continue
        row = db.execute(
            "SELECT * FROM scale_cases WHERE binding=? AND id=?", (binding, entry["case"])
        ).fetchone()
        if not row:
            raise Conflict(MISMATCH)
        case = read(row)
        event = _check_event(db, meta, case, entry)
        if applicant or who["id"] != grant.alert_reviewer:
            continue
        items.append(
            {key: entry[key] for key in ("case", "point", "at", "stage", "reason")}
            | {
                "explanation": REASONS[entry["reason"]],
                "metric": case["metric"],
                "label": case["label"],
                **_measurement(case, entry["point"], event),
                **_outcome(events, closed[i], track),
            }
        )
    if visible_remedy := track.view(applicant):
        work["remediation"] = visible_remedy
    if applicant:
        if state != "material":
            work.pop("state")
        work["allowed"] = ["material"] if state == "material" else []
        return work
    work["allowed"] = ["request", "resolve"] if state in ("review", "ready") else []
    work["events"] = [e for e in events if e["kind"] in ("request", "material", "resolve")]
    if items:
        work["items"] = items
    return work


def act(db, binding, meta, who, grant, read, args):
    work = project(db, binding, meta, who, grant, read)
    if not work:
        raise Denied
    op = args.get("op")
    if not isinstance(op, str):
        raise Denied
    if args.get("token") != work["token"]:
        raise Conflict("历史任务复核已更新，请刷新后核对。")
    if op not in work["allowed"] and op not in remedy.OPS:
        raise Denied
    fields = {k: v for k, v in args.items() if k not in {"op", "token"}}
    event = {"kind": op, "at": now()}
    if op in remedy.OPS:
        event.update(remedy.action(op, fields, work.get("remediation"), who))
    elif op == "request":
        if (
            fields.keys() != {"topic"}
            or not isinstance(fields["topic"], str)
            or fields["topic"] not in TOPICS
        ):
            raise ValueError("请选择本任务需要补充的材料类型。")
        event.update(state="material", topic=fields["topic"])
    elif op == "material":
        if fields.keys() != {"comment"}:
            raise ValueError("请仅提交本任务的脱敏说明。")
        event.update(state="ready", comment=review.checked_text(fields["comment"]))
    else:
        if fields.get("decision") == "followup":
            event["requirement"] = remedy.instruction(fields.pop("requirement", None))
            event.update(remedy.category(fields, "issue"))
            event["actor"] = who["id"]
        if (
            fields.keys() != {"decision", "checked", "comment"}
            or fields["checked"] is not True
            or not isinstance(fields["decision"], str)
            or fields["decision"] not in DECISIONS
        ):
            raise ValueError("请核对本任务依据，选择复核结论并填写说明。")
        event.update(
            state="done",
            decision=fields["decision"],
            comment=review.checked_text(fields["comment"]),
        )
    record = _read(db, binding, meta)
    if not record or record[1] != work["token"]:
        raise Conflict("历史任务复核已更新，请刷新后核对。")
    if op in remedy.OPS:
        event["state"] = record[0][-1]["state"]
    _save(db, binding, meta, [*record[0], event], work["token"])


class ImpactView:
    """One case and request only. Reuse typed outcomes, never private material or links."""

    def __init__(self, db, case_id, events):
        self.db = db
        self.case_id = case_id
        self.proofs = {i: sha(as_json(e)) for i, e in enumerate(events, 1) if "recheck" in e}
        self.by_ref = {}
        if self.proofs:
            self.binding = db.execute(
                "SELECT binding FROM scale_cases WHERE id=?", (case_id,)
            ).fetchone()[0]

    def _index(self, meta):
        record = _verified(self.db, self.binding, meta)
        if not record:
            return {}
        events, _, track = record
        projected = {}
        for index, end in _progress(events).items():
            entry = events[index]
            if entry["case"] != self.case_id:
                continue
            point = entry["point"]
            if point in projected or self.proofs.get(point) != entry["proof"]:
                raise Conflict(MISMATCH)
            projected[point] = {
                "stage": entry["stage"],
                "reason": entry["reason"],
                "phase": STAGES[entry["stage"]],
                "explanation": REASONS[entry["reason"]],
                **_outcome(events, end, track),
            }
        return projected

    def at_point(self, point, label, entries):
        # Reader has already checked assignment, pinned membership, version,
        # and uniqueness of the per-case reference for these visible rows.
        result = []
        for source in entries:
            if source.meta["state"] not in HISTORICAL:
                continue
            if source.ref not in self.by_ref:
                self.by_ref[source.ref] = self._index(source.meta)
            if row := self.by_ref[source.ref].get(point):
                result.append(
                    {
                        "ref": source.ref,
                        "page": source.page,
                        "generation": source.meta["generation"],
                        "point": point,
                        "label": label,
                        **row,
                    }
                )
        return result


def counts(rows):
    """Each visible alias is counted once at its most recent affected stage."""
    latest = {row["ref"]: row for row in rows}
    phases = Counter(row["stage"] for row in latest.values())
    progress = Counter(row["state"] for row in latest.values())
    return {
        "total": len(latest),
        "approved": phases["REVIEWED"],
        "archived": phases["ARCHIVED"],
        **{state: progress[state] for state in STATES},
    }
