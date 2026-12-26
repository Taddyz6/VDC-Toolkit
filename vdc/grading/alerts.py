"""Read-only scale warnings. No regulatory decisions or task transitions here."""

from fractions import Fraction
from math import ceil

from .cumulative import MEDIA, SERVICE, reference, size_test
from .dictionary import FIELDS, MAX_NUMBER

MEASURES = SERVICE | MEDIA | {"vehicles", "domestic_vehicles"}
RANK = {"count": 0, "below": 1, "review": 2, "near": 3, "reached": 4}
LABELS = {
    "vehicles": "工单涉及车辆",
    "domestic_vehicles": "境内采集车",
    "domestic_people": "个人信息主体",
    "outbound_ytd_people": "年内出境人数",
    "source_images": "图片数量",
    "source_real_hours": "视频时长",
}


def validate_limits(limits, percent):
    if type(percent) is not int or not 1 <= percent < 100:
        raise ValueError("接近预警线的比例须为 1 至 99 的整数。")
    if not isinstance(limits, dict) or limits.keys() - MEASURES:
        raise ValueError("内部管理线只能配置已支持的累计规模指标。")
    for key, value in limits.items():
        if (
            not (type(value) is int or (key == "source_real_hours" and type(value) is float))
            or not 0 < value < MAX_NUMBER
        ):
            raise ValueError("管理线须为正整数，只有视频时长可以按小时填写正小数。")


def _ratio(value):
    return Fraction(str(value)) if isinstance(value, float) else Fraction(value)


def _number(n):
    if n is None:
        return None
    return int(n) if n.denominator == 1 else float(n)


def _level(value, near, limit, uncertain):
    if value is not None:
        if value >= limit:
            return "reached"
        if value >= near:
            return "near"
    return "review" if uncertain else "below"


def _line(key, amount, limit, percent, uncertain):
    target = _ratio(limit)
    early = target * percent / 100
    if key != "source_real_hours":
        early = Fraction(ceil(early))
    return {
        "limit": limit,
        "near": _number(early),
        "level": _level(amount, early, target, uncertain),
        "remaining": None if uncertain else _number(max(Fraction(), target - amount)),
    }


def _indicator(key, row, limits, percent):
    unit = "台" if key == "vehicles" else FIELDS[key]["unit"]
    divisor = 3600 if key == "source_real_hours" else 1
    partial = bool(row.get("partial"))
    repeats = key in MEDIA and row.get("overlap", 0) > 0
    reason = []
    if partial:
        reason.append("统计依据不完整，仅列可核实部分")
    if repeats:
        reason.append("同内容文件可能为重传或独立采集，按上传总量预警，请核对来源")
    uncertain = bool(reason)
    amount = _ratio(row["total"]) / divisor if row["total"] or not partial else None
    internal = _line(key, amount, limits[key], percent, uncertain) if key in limits else None
    rule = None
    if key != "vehicles":
        code, target = size_test(key)
        rule = {"code": code, **_line(key, amount, target, percent, uncertain)}
    priority = max(
        (line["level"] for line in [internal, rule] if line),
        default="review" if uncertain else "count",
        key=RANK.get,
    )
    return {
        "label": LABELS[key],
        "unit": unit,
        "value": _number(amount),
        "unique": _number(_ratio(row["unique"]) / divisor) if repeats else None,
        "level": priority,
        "rule": rule,
        "internal": internal,
        "uncertain": uncertain,
        "reason": "。".join(reason),
        "reference": reference(key),
    }


def indicators(rows, limits, percent):
    """Project only totals, not previous, new or matching members of a cohort."""
    return {key: _indicator(key, row, limits, percent) for key, row in rows.items()}
