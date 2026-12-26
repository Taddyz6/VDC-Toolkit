"""Cross-batch observations. Only aggregates leave this module, never join keys."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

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


def _sources(ledger, *, hours, exact=False):
    seen = {}
    total = Fraction()
    for batch in ledger:
        before = total
        items = (
            ([batch.video] if batch.video else [])
            if hours
            else ((name, 1) for name in batch.images)
        )
        for name, amount in items:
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
