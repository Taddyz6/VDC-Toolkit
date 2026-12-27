"""Cross-batch observations. Only aggregates leave this module, never join keys."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from itertools import chain, islice

from .aggregate import _date
from .dictionary import BOOK, FIELDS

CHINA = timezone(timedelta(hours=8))
MEDIA = {"source_images", "source_real_hours"}
SERVICE = {"domestic_people", "outbound_ytd_people"}


def today():
    return datetime.now(CHINA).date()


@dataclass(frozen=True, slots=True, repr=False)
class Batch:
    """Distinct, local comparison tokens. None for a fleet means no reliable total."""

    kind: str
    vehicles: frozenset = frozenset()
    people: frozenset = frozenset()
    links: frozenset = frozenset()
    contacts: frozenset = frozenset()
    linked: frozenset = frozenset()
    covered: bool = False
    outbound: str | None = None
    fleet: frozenset | None = None
    fleet_pending: bool = False
    images: tuple = ()
    video: tuple | None = None


def _union(previous, current, *, complete=True):
    seen = set().union(*previous)
    overlap = len(seen.intersection(current))
    added = len(current) - overlap
    total = len(seen) + added
    return {
        "before": len(seen),
        "current": len(current),
        "overlap": overlap,
        "added": added,
        "total": total,
        "options": {"total": total} if complete else {},
    }


def _year(batch, day):
    if batch.outbound == "internal":
        return False
    try:
        when = _date(batch.outbound)
    except ValueError:
        return None
    if not when or when > day:
        return None
    return when.year == day.year


def measured_fields(batch, day, *, fleet_comparable):
    """Metrics with verified input in this batch, not necessarily a unique increment."""
    if batch.kind == "service":
        if batch.vehicles:
            yield "vehicles"
        if batch.people:
            yield "domestic_people"
            if _year(batch, day):
                yield "outbound_ytd_people"
    else:
        if batch.fleet and fleet_comparable:
            yield "domestic_vehicles"
        if batch.images:
            yield "source_images"
        if batch.video and batch.video[1] > 0:
            yield "source_real_hours"


def _service(previous, current, day):
    ledger = [*previous, current]
    years = [_year(item, day) for item in ledger]
    annual = [
        b.people if counted else frozenset() for b, counted in zip(ledger, years, strict=True)
    ]
    gaps = sum(not b.covered for b in ledger)
    unknown = years.count(None)
    incomplete = sum(
        bool(in_year and not b.covered) for b, in_year in zip(ledger, years, strict=True)
    )
    rows = {
        "vehicles": _union([b.vehicles for b in previous], current.vehicles),
        "domestic_people": _union([b.people for b in previous], current.people, complete=not gaps),
        "outbound_ytd_people": _union(
            annual[:-1], annual[-1], complete=not (unknown or incomplete)
        ),
    }
    # Only explicit identifiers can supply a person count. Co-occurrence is a
    # lead for review and never substitutes for the VIN combination test.
    rows["vehicles"]["options"] = {}
    rows["domestic_people"]["partial"] = bool(gaps or not rows["domestic_people"]["total"])
    rows["outbound_ytd_people"]["partial"] = bool(unknown or incomplete)
    if not rows["domestic_people"]["total"]:
        rows["domestic_people"]["options"] = {}
    prior = set().union(*(b.links for b in previous))
    pairs = prior | current.links
    vehicles = Counter(v for v, _ in pairs)
    people = Counter(p for _, p in pairs)
    links = {
        "shared": rows["vehicles"]["overlap"],
        "linked_earlier": len(
            current.vehicles.intersection(set().union(*(b.linked for b in previous)))
        ),
        "shared_contacts": len(
            current.contacts.intersection(set().union(*(b.contacts for b in previous)))
        ),
        "seen_with_id": len(current.vehicles.intersection({v for v, _ in prior})),
        "repeated": len(prior.intersection(current.links)),
        "multi_people": sum(n > 1 for n in vehicles.values()),
        "multi_vehicles": sum(n > 1 for n in people.values()),
    }
    notes = []
    if gaps:
        notes.append(
            f"{gaps} 批缺少完整一致的主体标识。证件数仅为已识别的线索，不按车辆或工单数补齐。"
        )
    if unknown or incomplete:
        reasons = []
        if unknown:
            reasons.append(f"{unknown} 批出境状态或日期待核实")
        if incomplete:
            reasons.append(f"年内有 {incomplete} 批主体标识不全")
        notes.append("，".join(reasons) + "。上传时间和内部审批记录均不能证明已出境。")
    return {
        "rows": rows,
        "links": links,
        "notes": notes,
        "annual_batches": years.count(True),
    }


def _amount(value):
    return int(value) if value.denominator == 1 else float(value)


def _files(batch, hours):
    if hours:
        if batch.video:
            yield batch.video
    else:
        for key in batch.images:
            yield key, 1


def _file_counts(batches, hours):
    """Classify every upload just once, including duplicates within a batch."""
    seen = {}
    for batch in batches:
        local = set()
        quantity = within = overlap = 0
        for key, value in _files(batch, hours):
            quantity += value
            if key in local:
                within += value
            elif key in seen:
                if seen[key] != value:
                    raise ValueError("相同视频的时长记录不一致，须核对原件。")
                overlap += value
            else:
                seen[key] = value
            local.add(key)
        yield {"quantity": quantity, "overlap": overlap, "within": within}


def _identifier_counts(metric, batches):
    seen = set()
    for batch in batches:
        if metric in SERVICE:
            keys = batch.people
        elif metric == "vehicles":
            keys = batch.vehicles
        else:
            keys = batch.fleet or ()
        # The batch already contains distinct keys. A single union suffices.
        before = len(seen)
        seen.update(keys)
        yield {"quantity": len(keys), "overlap": len(keys) - (len(seen) - before)}


def breakdown(metric, batches):
    """Reconcile only the caller's verified visible contributors, in display order.

    Keep exact durations until display. Upload totals still drive media alerts.
    """
    if metric not in SERVICE | MEDIA | {"vehicles", "domestic_vehicles"}:
        raise ValueError("不支持的规模指标。")
    hours = metric == "source_real_hours"
    rows = []
    totals = {"quantity": 0, "overlap": 0, "unique": 0}
    if metric in MEDIA:
        totals["within"] = 0
        counts = _file_counts(batches, hours)
    else:
        counts = _identifier_counts(metric, batches)

    def amounts(row):
        if hours:
            return {k: _amount(Fraction(v, 3600)) for k, v in row.items()}
        return row

    for row in counts:
        for k, value in row.items():
            totals[k] += value
        added = row["quantity"] - row["overlap"] - row.get("within", 0)
        totals["unique"] += added
        rows.append(amounts({**row, "added": added, "cumulative": totals["unique"]}))
    return {"totals": amounts(totals), "rows": rows}


def movements(metric, before, after):
    """Net effect of entering/leaving *visible versions*, never of shared keys.

    Seed each side with the entire opposite union. Only a newly covered (or
    actually lost) key counts, once in creation order. Upload impact is gross.
    """
    if metric not in SERVICE | MEDIA | {"vehicles", "domestic_vehicles"}:
        raise ValueError("不支持的规模指标。")
    if any(before[k] != after[k] for k in before.keys() & after.keys()):
        raise ValueError("同一批次版本的统计依据不一致。")
    hours = metric == "source_real_hours"
    media = metric in MEDIA
    changed = {}
    for selected, other, sign in ((before, after, -1), (after, before, 1)):
        refs = [k for k in selected if k not in other]
        if not refs:
            continue
        batches = chain(other.values(), (selected[k] for k in refs))
        counts = _file_counts(batches, hours) if media else _identifier_counts(metric, batches)
        for ref, row in zip(refs, islice(counts, len(other), None), strict=True):
            unique = sign * (row["quantity"] - row["overlap"] - row.get("within", 0))
            if not media:
                changed[ref] = {"impact": unique}
            else:
                gross = sign * row["quantity"]
                changed[ref] = {
                    "impact": _amount(Fraction(gross, 3600)) if hours else gross,
                    "content": _amount(Fraction(unique, 3600)) if hours else unique,
                }
    return changed


def _sources(ledger, *, hours, exact=False):
    seen = {}
    total = Fraction()
    for batch in ledger:
        before = total
        for name, amount in _files(batch, hours):
            if seen.setdefault(name, amount) != amount:
                raise ValueError("相同视频的时长记录不一致，须核对原件。")
            total += amount
    unique = sum(seen.values(), Fraction())
    # A content match can be either a duplicate upload or an independent
    # capture. Do not choose one interpretation or round per file.
    options = {"total": _amount(total / 3600 if hours else total)}
    if unique < total:
        options["unique"] = _amount(unique / 3600 if hours else unique)
    return {
        "before": _amount(before),
        "current": _amount(total - before),
        "total": total if exact else _amount(total),
        "overlap": total - unique if exact else _amount(total - unique),
        "unique": unique if exact else _amount(unique),
        "added": _amount(total - before),
        "options": options,
    }


def _media(previous, current, *, exact_seconds):
    ledger = [*previous, current]
    gaps = sum(b.fleet is None or b.fleet_pending for b in ledger)
    rows = {
        "domestic_vehicles": _union(
            [b.fleet or () for b in previous], current.fleet or (), complete=not gaps
        ),
        "source_images": _sources(ledger, hours=False),
        "source_real_hours": _sources(ledger, hours=True, exact=exact_seconds),
    }
    notes = []
    rows["domestic_vehicles"]["partial"] = bool(gaps)
    if gaps:
        notes.append(f"{gaps} 批缺少完整的境内采集车清单。工单车辆和画面中的车牌不计作采集车。")
    if any(rows[k]["overlap"] for k in MEDIA):
        notes.append("存在字节相同的文件。请区分重复提交与独立采集，无法统一确认时按完整台账核对。")
    return {"rows": rows, "notes": notes}


def summarize(previous: list[Batch], current: Batch, as_of: date, *, exact_seconds=False):
    """Keep rational seconds for threshold checks, JSON numbers for task evidence."""
    service = current.kind == "service"
    if any((b.kind == "service") != service for b in previous):
        raise ValueError("工单与路采数据不可共用统计口径。")
    result = (
        _service(previous, current, as_of)
        if service
        else _media(previous, current, exact_seconds=exact_seconds)
    )
    for field, row in result["rows"].items():
        row["reference"] = reference(field)
    return {"as_of": as_of.isoformat(), "batches": len(previous) + 1, **result}


def size_test(field):
    """Use the same inclusive minimum as the policy engine for both displays."""
    family, code = {
        "domestic_people": ("pi", "PI"),
        "outbound_ytd_people": ("vin", "VIN"),
        "domestic_vehicles": ("vehicles", "R7"),
        "source_images": ("images", "R9"),
        "source_real_hours": ("hours", "R8"),
    }[field]
    return code, BOOK["tests"][family][2][field]


def reference(field):
    """Display only the size test. OPA checks all remaining predicates."""
    if field == "vehicles":
        return "工单主表 VIN · 不作采集车数"
    code, limit = size_test(field)
    unit = FIELDS[field]["unit"]
    rule = f"超过 {limit - 1:,}" if field == "domestic_people" else f"≥ {limit:,}"
    suffix = "，另核关联条件" if field == "outbound_ytd_people" else ""
    return f"{code} · {rule} {unit}{suffix}"
