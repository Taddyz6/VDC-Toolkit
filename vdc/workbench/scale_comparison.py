"""An alert's evidence at successive events, projected for the current reviewer."""

from decimal import Decimal

from ..files import as_json
from ..grading.cumulative import movements
from . import task_impact, task_remediation
from .records import Conflict
from .scale_review import display_events


def _timeline(case, events):
    resolutions = sum(e["event"] == "resolve" for e in events)
    closed = escalated = reopened = 0
    for point, event in enumerate(events, 1):
        action = event["event"]
        if action == "triggered":
            label = "触发时"
        elif action == "escalated":
            escalated += 1
            label = f"追加达线 {escalated}"
        elif action == "reopened":
            label = ""
        elif action == "resolve":
            closed += 1
            label = "处置时" if resolutions == 1 else f"第 {closed} 次处置"
        elif action == "ended" and case["current"] is not None:
            label = "结束时"
        else:
            continue
        if "recheck" in event:
            reopened += 1
            label = (label + " · " if label else "") + f"第 {reopened} 次重开"
        yield point, label, action, event["at"]
    if case["live"]:
        yield 0, "当前", "current", None


def _delta(after, before):
    if before is None or after is None:
        return None
    # Compare recorded values, avoiding binary round-off in fractional hours.
    value = Decimal(str(after)) - Decimal(str(before))
    return int(value) if value == int(value) else float(value)


def _changes(metric, previous, current):
    old = {e.ref: e for e in previous.entries}
    new = {e.ref: e for e in current.entries}
    try:
        effects = movements(
            metric, {r: e.batch for r, e in old.items()}, {r: e.batch for r, e in new.items()}
        )
    except ValueError as exc:
        raise Conflict("同一批次或影像的依据不一致，无法核对变化。") from exc

    def overlap(rows, ref):
        return rows[ref].counts["overlap"] if ref in rows else None

    result = []
    for ref, entry in (old | new).items():
        before, after = overlap(old, ref), overlap(new, ref)
        if ref in effects:
            kind = "in" if ref in new else "out"
        elif before != after:
            kind = "overlap"
        else:
            continue
        result.append(
            {
                "ref": ref,
                "page": entry.page,
                "generation": entry.meta["generation"],
                "kind": kind,
                "before": before,
                "after": after,
                **effects.get(ref, {"impact": 0}),
            }
        )
    return result


def compare(db, case, reader, *, details, limit):
    """Never send raw memberships, identities or report handles to either output."""
    metric = case["metric"]
    points = []
    sources = {}
    rows = []
    impacts = []
    events = display_events(case)
    followups = task_impact.ImpactView(db, case["id"], events)
    previous = latest = None
    size = 0
    for point, label, action, at in _timeline(case, events):
        snap = reader.snapshot(db, case, point)
        row = snap.sample["row"]
        amount = row["value"]
        if action == "resolve":
            latest = amount
        comparable = (
            previous is not None and previous.totals is not None and snap.totals is not None
        )
        item = {
            "point": point,
            "label": label,
            "event": action,
            "at": at,
            "as_of": snap.sample["as_of"],
            "amount": amount,
            "uncertain": row["uncertain"],
            "coverage": snap.coverage,
            "delta": _delta(amount, points[-1]["amount"]) if points else None,
            "count": len(snap.entries),
            "totals": snap.totals,
            "comparable": comparable,
            "changes": _changes(metric, previous, snap) if comparable else [],
        }
        points.append(item)
        size += len(as_json(item))
        if point in followups.proofs:
            affected = followups.at_point(point, label, snap.entries)
            impacts.extend(affected)
            size += len(as_json(affected))
        if details and snap.entries:
            # Consecutive identical ledgers need just one set of detail rows.
            entries = []
            for entry in snap.entries:
                if entry.ref not in sources:
                    source = {"generation": entry.meta["generation"], "basis": entry.basis}
                    sources[entry.ref] = source
                    size += len(as_json(source))
                entries.append({"ref": entry.ref, **entry.counts})
            if rows and rows[-1]["entries"] == entries:
                rows[-1]["labels"].append(label)
            else:
                rows.append({"labels": [label], "entries": entries})
                size += len(as_json(entries))
        if size > limit:
            raise Conflict("统计明细过大，请缩小范围后核对。")
        previous = snap

    latest_value = points[-1]["amount"] if case["live"] else None
    summary = {
        "metric": metric,
        "live": case["live"],
        "points": points,
        "from_trigger": _delta(latest_value, points[0]["amount"]),
        "from_resolution": _delta(latest_value, latest),
    }
    if followups.proofs:
        summary.update(
            impacts=impacts,
            impact_counts=task_impact.counts(impacts),
            remediation_counts=task_remediation.counts(impacts),
        )
    if details:
        summary.update(sources=sources, ledgers=rows)
    return summary
