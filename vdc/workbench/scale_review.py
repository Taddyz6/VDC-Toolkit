"""State transitions and role-specific projections for one cumulative scale review."""

import secrets

from ..files import sha
from ..service.redact import residuals
from .access import Denied, Hidden
from .records import Conflict, now

REVIEW = "SCALE_REVIEW"
WAIT = "SCALE_MATERIAL"
READY = "SCALE_READY"
CLOSED = "SCALE_CLOSED"
ENDED = "SCALE_ENDED"
OPEN = {REVIEW, WAIT, READY}
ACTIONS = {"request", "withdraw", "material", "opinion", "resolve"}
FILE_BYTES = 32 * 1024
STEPS = {
    REVIEW: "复核规模预警",
    WAIT: "等待补充材料",
    READY: "复核补充材料",
    CLOSED: "预警已处理",
    ENDED: "本轮预警已结束",
}


def _stamp(case):
    case["seq"] += 1
    case["updated"] = now()


def _event(case, event, actor=None, **fields):
    _stamp(case)
    case["events"].append({"at": case["updated"], "event": event, "actor": actor, **fields})


def new_review(key, sample, source):
    scope, scene, exercise, metric, period = key
    row = sample["row"]
    case = {
        "id": "wrn-" + secrets.token_hex(8),
        "kind": "scale",
        "scope": scope,
        "scene": scene,
        "exercise": exercise,
        "metric": metric,
        "label": row["label"],
        "period": period,
        "trigger": sample,
        "current": sample,
        "source": source,
        "lines": signatures(sample),
        "live": True,
        "seq": 0,
        "state": REVIEW,
        "created": now(),
        "events": [],
    }
    _event(case, "triggered")
    return case


def signatures(sample):
    return {k: sample["row"][k]["limit"] for k in sample["lines"]}


def incomplete(sample):
    """Content duplicates do not make the measured upload volume incomplete."""
    row = sample["row"]
    return bool(
        sample["pending"]
        or sample["unverified"]
        or row["value"] is None
        or (row["uncertain"] and row["unique"] is None)
    )


def deferred(case):
    """A gap cannot establish a drop, nor indicate that an old review was renewed."""
    return case["live"] and case["state"] == CLOSED and incomplete(case["current"])


def _recheck(case, sample, added):
    """Reopen once per disposition, using counts from the scoped monitor."""
    if case["state"] != CLOSED or not sample["lines"]:
        return None
    previous = next((e for e in reversed(case["events"]) if e["event"] == "resolve"), None)
    if previous is None:
        raise Conflict("预警缺少上次处置依据，无法核对本次变化。")
    before = previous["basis"]["row"]["value"]
    current = sample["row"]["value"]
    if added:
        cause = "line"
    elif current is None or current == before:
        return None
    elif before is None:
        cause = "restored"
    elif current > before:
        # Even a verified lower bound may exceed the previously reviewed value.
        cause = "increase"
    elif incomplete(sample):
        # A revision in flight is not evidence that a contributor left the set.
        return None
    else:
        cause = "decrease"
    return {"cause": cause, "previous": before}


def observe(case, sample, source, day):
    """Reconcile one active episode, preserving every prior decision and its evidence."""
    if sample is None or (not sample["lines"] and not incomplete(sample)):
        case["live"] = False
        case["current"] = sample
        if case["state"] != CLOSED:
            case["state"] = ENDED
        why = (
            "period"
            if case["period"] and case["period"] != day[:4]
            else "below"
            if sample
            else "removed"
        )
        _event(case, "ended", reason=why, as_of=day)
        return True
    limits = signatures(sample)
    added = [k for k, v in limits.items() if case["lines"].get(k) != v]
    # Check the frozen resolution even on first startup with a pre-upgrade
    # ledger whose latest sample was saved without reopening the case.
    recheck = _recheck(case, sample, added)
    if not recheck and case["current"] == sample and case["source"] == source:
        return False
    case["current"] = sample
    case["source"] = source
    case["lines"] = case["lines"] | limits if incomplete(sample) else limits
    if recheck:
        case["state"] = REVIEW
    if added:
        # Preserve existing routing, including an outstanding material request.
        fields = {"recheck": recheck} if recheck else {}
        _event(case, "escalated", lines=added, basis=sample, **fields)
    elif recheck:
        _event(case, "reopened", recheck=recheck, basis=sample)
    else:
        _stamp(case)
    return True


def display_events(case):
    """Recognize pre-upgrade line reopenings without altering the checkpointed event log."""
    events = []
    for event in case["events"]:
        if (
            event["event"] == "escalated"
            and "recheck" not in event
            and events
            and events[-1]["event"] == "resolve"
        ):
            before = events[-1]["basis"]["row"]["value"]
            event = {**event, "recheck": {"cause": "line", "previous": before}}
        events.append(event)
    return events


def brief(case):
    """Small persistent index for polling. Never duplicate free text in the index."""
    fields = (
        "id",
        "kind",
        "scope",
        "scene",
        "exercise",
        "seq",
        "state",
        "created",
        "updated",
        "metric",
        "label",
        "live",
    )
    item = {k: case[k] for k in fields}
    # Leave the serialized summaries of older cases byte-compatible.
    if any("recheck" in e for e in case["events"]):
        item["rechecks"] = sum("recheck" in e for e in display_events(case))
    item["handled"] = case["state"] not in (REVIEW, READY) and any(
        e["event"] in ACTIONS and e["event"] != "material" for e in case["events"]
    )
    if case["state"] == WAIT:
        requests = [e for e in case["events"] if e["event"] == "request"]
        item["request_round"] = len(requests)
        item["requested"] = requests[-1]["at"]
    return item


def project(item, grant, user, case=None):
    common = {
        "id": item["id"],
        "kind": "scale",
        "seq": item["seq"],
        "revision": None,
        "scope": item["scope"],
        "scope_name": grant.name,
        "scene": item["scene"],
        "exercise": item["exercise"],
        "state": item["state"],
        "updated": item["updated"],
    }
    state = item["state"]
    if user == grant.evidence_contact and state == WAIT:
        # The contact only receives this round's question, even when also a reader.
        out = {
            **common,
            "seq": item["request_round"],
            "updated": item["requested"],
            "mine": True,
            "handled": False,
            "step": "补充预警材料",
            "label": "补充预警材料",
        }
        if case is not None:
            request = next(e for e in reversed(case["events"]) if e["event"] == "request")
            out.update(allowed=["material"], request=request["comment"], requested=request["at"])
        return out
    if user != grant.alert_reviewer:
        raise Hidden
    if case is not None:
        events = display_events(case)
        if count := sum("recheck" in e for e in events):
            item = {**item, "rechecks": count}
    step = "再次复核规模预警" if state == REVIEW and item.get("rechecks") else STEPS[state]
    result = {**item, **common, "mine": state in (REVIEW, READY), "step": step}
    if case is not None:
        allowed = []
        if state in OPEN:
            allowed = ["opinion", "material"]
            if state == WAIT:
                allowed.append("withdraw")
            else:
                allowed.append("resolve")
                if grant.evidence_contact:
                    allowed.append("request")
        result.update({k: case[k] for k in ("trigger", "current", "period", "live")}, events=events)
        if deferred(case):
            result["deferred"] = True
        result.update(
            allowed=allowed, contact=grant.evidence_contact, required=grant.review_before_approval
        )
    return result


def checked_text(value, *, multiline=False):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写核对依据或处置说明。")
    if (not multiline and (len(value) > 600 or not value.isprintable())) or any(
        not c.isprintable() and c not in "\r\n\t" for c in value
    ):
        raise ValueError("说明限单行 600 字，材料请使用可读的纯文本。")
    if "<" in value or ">" in value or residuals(value, {}):
        raise ValueError("请移除标记和疑似个人信息，只提交已脱敏的核查说明。")
    return value if multiline else value.strip()


def checked_material(value):
    if (
        not isinstance(value, dict)
        or value.keys() != {"type", "text"}
        or value["type"] not in ("txt", "md", "csv")
    ):
        raise ValueError("仅接收 TXT、Markdown 或 CSV 纯文本材料。")
    text = checked_text(value["text"], multiline=True)
    raw = text.encode("utf-8")
    if len(raw) > FILE_BYTES:
        raise ValueError("单份材料不能超过 32 KiB。")
    return {"type": value["type"], "text": text, "bytes": len(raw), "sha256": sha(raw)}


def apply_action(case, grant, user, action, args):
    detail = project(brief(case), grant, user, case)
    if action not in ACTIONS:
        raise Denied
    if (
        not isinstance(args, dict)
        or type(args.get("seq")) is not int
        or args["seq"] != detail["seq"]
        or args.get("revision", "") is not None
    ):
        raise Conflict("预警状态或统计依据已更新，请重新打开待办。")
    if case["state"] not in OPEN:
        raise Conflict("本轮预警已结束，不能重复办理。")
    if action not in detail["allowed"]:
        if user == grant.alert_reviewer:
            raise Conflict("请核对预警状态和补件安排后再办理。")
        raise Denied
    data = {k: v for k, v in args.items() if k not in {"seq", "revision"}}
    if action == "material":
        if not data or data.keys() - {"comment", "file"}:
            raise ValueError("请提供材料或已脱敏的说明。")
        if "file" in data:
            doc = checked_material(data["file"])
            files = [e["file"] for e in case["events"] if "file" in e]
            if len(files) >= 16:
                raise ValueError("本次预警的文本附件已达 16 份上限，可继续填写材料说明。")
            data["file"] = doc
        if "comment" in data:
            data["comment"] = checked_text(data["comment"])
        if user == grant.evidence_contact:
            case["state"] = READY
    elif action == "resolve":
        if (
            data.keys() != {"checked", "decision", "comment"}
            or data["checked"] is not True
            or data["decision"] not in ("verified", "dismissed")
        ):
            raise ValueError("请确认本次依据、选择处置结论并填写复核意见。")
        data["comment"] = checked_text(data["comment"])
        data["basis"] = case["current"]
        case["state"] = CLOSED
    else:
        if data.keys() != {"comment"}:
            raise ValueError("请仅填写本次操作的说明。")
        data["comment"] = checked_text(data["comment"])
        if action == "request":
            case["state"] = WAIT
        elif action == "withdraw":
            case["state"] = REVIEW
    _event(case, action, user, **data)
