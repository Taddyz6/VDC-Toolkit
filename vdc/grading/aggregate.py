"""Derive narrow, typed rule facts from confirmed aggregate records only."""

from datetime import date
from decimal import Decimal

from .dictionary import FIELDS, MAX_NUMBER

UNIONS = {
    "domestic_vehicles",
    "served_vehicles",
    "affected_vehicles",
    "domestic_people",
    "outbound_ytd_people",
}
MEDIA = {"source_images", "source_real_hours"}
LINKS = {"linked_person", "area_inferred", "geo_inferred", "law_inferred"}
KINDS = {
    **dict.fromkeys(UNIONS, "union"),
    **dict.fromkeys(LINKS, "links"),
    **dict.fromkeys(MEDIA, "source"),
    "external_fusion": "fusion",
    "over_one_month": "span",
    "days": "periods",
}
MAX_BATCHES = 100
# Plausible, but non-equivalent, measures. The submitted number must not be
# silently reinterpreted as a population, a vehicle union or original media.
OTHER_MEASURES = {
    "domestic_vehicles": {
        "qualified": "获测试资质的车辆数",
        "permits": "测试牌照数",
        "rows": "业务记录条数",
    },
    "domestic_people": {"visits": "服务人次", "orders": "工单数"},
    "outbound_ytd_people": {"visits": "服务人次", "orders": "工单数", "cars": "车辆数"},
    "source_real_hours": {"distance": "测试里程（公里）", "clip": "剪辑后时长（小时）"},
    "source_images": {"frames": "视频抽帧数", "copies": "副本图片张数"},
}


def _shape(data, allowed):
    if not isinstance(data, dict) or data.keys() - allowed:
        raise ValueError("台账仅接受约定的汇总字段，不能包含原文、文件路径或其他字段。")


def _flag(value):
    if value is not None and type(value) is not bool:
        raise ValueError("台账核实项请使用布尔值或留空。")
    return value


def _number(value, *, hours=False):
    if value is not None and (
        not (type(value) is int or (hours and type(value) is float)) or not 0 <= value < MAX_NUMBER
    ):
        raise ValueError("台账数量须为有效范围内的非负整数，仅原始影像小时数可为小数。")
    return value


def _date(value):
    if value is None:
        return None
    if isinstance(value, str) and len(value) == 10:
        try:
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
        except ValueError:
            pass
    raise ValueError("请按 YYYY-MM-DD 填写有效的台账日期。")


def _dates(row, *, span=False):
    _shape(row, {"start", "end", "complete"} if span else {"start", "end"})
    left, right = _date(row.get("start")), _date(row.get("end"))
    if left and right and right < left:
        raise ValueError("统计结束日期不能早于开始日期。")
    return left, right


def _months(data):
    start, end = _dates(data, span=True)
    if not (_flag(data.get("complete")) and start and end):
        return None, "须补完整的路口指标起止日期和时间口径。"
    try:
        boundary = start.replace(year=start.year + (start.month == 12), month=start.month % 12 + 1)
    except ValueError:
        return None, "次月没有对应日，须人工核实月份边界，不将天数折算成月。"
    return end > boundary, f"按已确认的日期口径，{start} 至 {end}，一个月对应日为 {boundary}。"


def _days(rows, complete):
    periods = [_dates(r) for r in rows]
    if not complete or any(not a or not b for a, b in periods):
        return None, "须补有效日期段。每段内应逐日有效，不用首尾跨度填补中间缺口。"
    total = last = 0
    for start, end in sorted(periods):
        first, stop = start.toordinal(), end.toordinal()
        total += max(0, stop - max(first, last + 1) + 1)
        last = max(last, stop)
    return total, f"{len(rows)} 段有效日期含首尾，重叠日期只计一次，累计 {total:,} 天。"


def _fusion(rows, complete):
    """All counted batches must describe the same fused or non-fused population."""
    statuses = set()
    for row in rows:
        _shape(row, {"external", "fused"})
        external, fused = _flag(row.get("external")), _flag(row.get("fused"))
        if fused is True and external is not True:
            raise ValueError("确认融合前，须先核实相关车外实景影像或雷达数据来源。")
        statuses.add(False if external is False or fused is False else fused)
    if {True, False} <= statuses:
        return None, "各批次的融合范围不同。请分组核对，单独统计已融合批次的车辆和流量。"
    if not complete or None in statuses:
        return None, "须逐批核实车外数据源、实际融合关联与统计范围。"
    fused = True in statuses
    return fused, f"{len(rows)} 批数据均已核实，" + (
        "均已融合关联。" if fused else "均未融合关联。"
    )


def _link(rows, complete):
    positive = unknown = counted = 0
    for row in rows:
        _shape(row, {"associated", "result", "confirmed_results", "fully_checked"})
        associated, result = _flag(row.get("associated")), _flag(row.get("result"))
        # Count independently confirmed outcomes only, not common join keys.
        # This evidence can establish a relationship, never a cumulative population.
        count, checked = _number(row.get("confirmed_results")), _flag(row.get("fully_checked"))
        if count is not None or checked is not None:
            if result is not None or count is None or associated is not True:
                raise ValueError("按结果数推导时需确认关联并填写核实数，勿同时指定判断结果。")
            counted += 1
            result = True if count > 0 else False if checked else None
        if result is True and associated is not True:
            raise ValueError("肯定推断须有已确认的关联范围，不能仅靠推测。")
        if associated is True and result is True:
            positive += 1
        elif associated is None or (associated and result is None):
            unknown += 1
    value = True if positive else None if unknown or not complete else False
    reason = f"核对 {len(rows)} 组关联，已证实 {positive} 组，未核实 {unknown} 组。"
    if counted:
        reason += f"其中 {counted} 组按已核实结果数推导，零结果须逐组查全。各组数量不计入累计规模。"
    if not complete:
        reason += "关联范围尚不完整，不能据此排除风险。"
    return value, reason


def _source(key, rows, complete, traced):
    values = []
    for row in rows:
        _shape(row, {"value"})
        values.append(_number(row.get("value"), hours=key == "source_real_hours"))
    if not (_flag(traced) and complete and None not in values):
        return None, "原始批次、派生关系或适用统计口径未核实。请补全源台账。"
    # Avoid binary float errors from adding hours across many batches.
    total = sum(Decimal(str(v)) for v in values)
    if total >= MAX_NUMBER:
        raise ValueError("累计规模超过支持的精确计数范围。")
    number = int(total) if total == int(total) else float(total)
    if Decimal(str(number)) != total:
        raise ValueError("累计小时数精度超出支持范围，请核实原始计量单位。")
    return number, f"按 {len(rows)} 批已核实的原始规模相加，合计 {number:,} {FIELDS[key]['unit']}。"


def _distinct(key, rows, complete, as_of):
    yearly = key == "outbound_ytd_people"
    end = _date(as_of) if yearly else None
    total = overlaps = 0
    uncertain = False
    for pos, row in enumerate(rows):
        _shape(row, {"value", "overlap", "on"} if yearly else {"value", "overlap"})
        new = _number(row.get("value"))
        overlap = _number(row.get("overlap", None if pos else 0))
        if yearly:
            stamp = _date(row.get("on"))
            if not (stamp and end and stamp.year == end.year and stamp <= end):
                uncertain = True
        if new is None or overlap is None:
            uncertain = True
            continue
        if overlap > new or (not uncertain and overlap > total) or (not pos and overlap):
            raise ValueError("重叠数不能超过本批去重数或前序并集数，第一批重叠数须为零。")
        total += new - overlap
        overlaps += overlap
    if not complete or uncertain:
        return None, (
            "须核实当年 1 月 1 日至截止日内的批次日期。" if yearly else ""
        ) + "请确认各批覆盖、批内去重及与前序并集的重叠量。"
    _number(total)
    unit = FIELDS[key]["unit"]
    period = f"{end.year} 年 1 月 1 日至 {end}，" if yearly else ""
    return (
        total,
        f"{period}{len(rows)} 批，批内去重数之和 {total + overlaps:,}，扣除与前序并集的重叠 {overlaps:,}，合计 {total:,} {unit}。",
    )


def derive(key, data):
    """Never invent zero, extrapolate a sample or silently skip an unknown batch."""
    if key not in KINDS:
        raise ValueError("该项需要直接核实，不能从批次汇总推导。")
    if key == "over_one_month":
        return _months(data)
    allowed = {"batches", "complete"}
    if key in OTHER_MEASURES:
        allowed.add("measure")
    if key in MEDIA:
        allowed.add("traced")
    if key == "outbound_ytd_people":
        allowed.add("as_of")
    _shape(data, allowed)
    rows = data.get("batches")
    if not isinstance(rows, list) or len(rows) > MAX_BATCHES:
        raise ValueError(f"每一项汇总需提供批次列表，最多 {MAX_BATCHES} 批。")
    complete = _flag(data.get("complete")) is True and bool(rows)
    if key == "days":
        return _days(rows, complete)
    if key == "external_fusion":
        return _fusion(rows, complete)
    if key in LINKS:
        return _link(rows, complete)
    if key in MEDIA:
        result = _source(key, rows, complete, data.get("traced"))
    else:
        result = _distinct(key, rows, complete, data.get("as_of"))
    if "measure" in data:
        code = data["measure"]
        if not isinstance(code, str) or code not in OTHER_MEASURES[key]:
            raise ValueError("台账来源口径不受支持。")
        label = OTHER_MEASURES[key][code]
        return (
            None,
            f"本批提供的是{label}，不能换算为{FIELDS[key]['label']}。请按所需口径补充原始台账。",
        )
    return result
