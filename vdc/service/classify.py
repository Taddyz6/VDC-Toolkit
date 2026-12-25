"""Conservative, column-level classification for vehicle service records.

Only metadata is normalized with NFKC. Identifiers retain leading zeros
and case, except for ASCII VINs, which are compared in upper case.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Set as AbstractSet
from typing import TypedDict


class Classification(TypedDict):
    label: str | None
    reason: str
    nonempty: int


# Exact aliases. In particular, "vehicle_id" is not an alias for VIN.
_AMBIGUOUS = "vehicle_key"
_ALIASES = {
    _AMBIGUOUS: ("vehicle_id", "车辆ID", "车辆编号", "车辆标识", "车辆标识符"),
    "vin": (
        "VIN",
        "vin_code",
        "vin_number",
        "vehicle_identification_number",
        "车架号",
        "车架号码",
        "车辆识别代号",
        "车辆识别码",
        "车辆识别代码",
    ),
    "vehicle_id": (
        "internal_vehicle_id",
        "vehicle_key",
        "内部车辆编号",
        "内部车辆ID",
        "车辆内部编号",
        "内部车辆主键",
        "车辆主键",
    ),
    "order_id": (
        "order_id",
        "ticket_id",
        "work_order_id",
        "order_no",
        "ticket_no",
        "工单号",
        "工单编号",
        "工单ID",
        "维修工单号",
        "售后工单号",
    ),
    "fault_id": (
        "fault_id",
        "event_id",
        "fault_event_id",
        "故障ID",
        "事件ID",
        "故障编号",
        "故障事件号",
        "故障事件编号",
        "故障事件ID",
    ),
    "phone": (
        "phone",
        "phone_number",
        "telephone",
        "tel",
        "mobile",
        "mobile_no",
        "mobile_phone",
        "联系电话",
        "回访电话",
        "手机号",
        "手机号码",
        "电话",
        "车主手机",
        "车主电话",
        "车主联系电话",
        "车主手机号",
        "车主手机号码",
    ),
    "email": (
        "email",
        "email_address",
        "owner_email",
        "contact_email",
        "邮箱",
        "电子邮箱",
        "电子邮件地址",
        "车主邮箱",
        "联系邮箱",
    ),
    "plate": (
        "license_plate",
        "license_plate_number",
        "plate_number",
        "plate_no",
        "车牌",
        "车牌号",
        "车牌号码",
        "车辆号牌",
        "车辆号牌号码",
        "号牌号码",
    ),
    "id_card": (
        "id_card",
        "id_card_number",
        "身份证号",
        "身份证号码",
        "居民身份证号码",
        "车主身份证号",
    ),
    "address": (
        "address",
        "contact_address",
        "home_address",
        "地址",
        "联系地址",
        "上门地址",
        "收车地址",
        "详细地址",
        "交车点",
        "车主地址",
        "车主联系地址",
    ),
    "owner_name": (
        "owner_name",
        "customer_name",
        "contact_name",
        "车主姓名",
        "车主",
        "客户姓名",
        "联系人姓名",
        "姓名",
    ),
    "note": (
        "note",
        "notes",
        "remark",
        "remarks",
        "description",
        "备注",
        "工单备注",
        "故障描述",
        "故障现象",
    ),
    "model": ("model", "vehicle_model", "car_model", "车型", "车辆型号"),
    "version": (
        "version",
        "software_version",
        "sw_version",
        "sw_ver",
        "版本号",
        "软件版本",
        "软件版本号",
        "车机版本",
        "车机软件版本",
    ),
    "fault_code": (
        "fault_code",
        "dtc",
        "diagnostic_trouble_code",
        "故障码",
        "故障代码",
        "诊断故障码",
    ),
    "elapsed_seconds": (
        "elapsed_seconds",
        "elapsed_s",
        "relative_seconds",
        "相对秒数",
        "相对时间秒",
        "相对时间(秒)",
        "经过秒数",
    ),
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s_-]+", "", text)


def header_terms():
    """Public dictionary entries only. Never include a job's headers or comments."""
    return {k: list(values) for k, values in _ALIASES.items() if k != _AMBIGUOUS}, list(
        _ALIASES[_AMBIGUOUS]
    )


_NAMES = {a: label for label, aliases in _ALIASES.items() for a in aliases}
_HEADERS = {_normalize(a): label for a, label in _NAMES.items()}
_COMMENTS = dict(_NAMES)
for _term in ("内部主键", "内部编号", "系统车号", "内部车辆标识", "internal_id"):
    _COMMENTS[_term] = "vehicle_id"
_COMMENT_LABELS = {_normalize(a): label for a, label in _COMMENTS.items()}


def header_category(header: str) -> str | None:
    """Dictionary hint only. The neutral vehicle_key still needs disambiguation."""
    return _HEADERS.get(_normalize(header))


def _term_pattern(term: str) -> str:
    # Keep word boundaries for English terms: “driving” must not trigger VIN.
    if term.isascii():
        words = r"[\s_-]*".join(map(re.escape, term.split("_")))
        return rf"(?<![a-z0-9]){words}(?![a-z0-9])"
    return re.escape(term)


# Longest first so “车主联系电话” denotes one phone field.
_TERMS = re.compile(
    "|".join(_term_pattern(a) for a in sorted(_COMMENTS, key=len, reverse=True)),
    re.IGNORECASE | re.ASCII,
)
_UNCERTAIN = re.compile(
    r"不是|不含|非|待定|待核|可能|未知|不确定|[?？]|\b(?:not|unknown)\b", re.IGNORECASE
)
_VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}", re.ASCII | re.IGNORECASE)
_LOCAL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,15}")
_SECONDS = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def is_vin_format(value: str) -> bool:
    """Check lexical form only. Market-specific validity is a separate decision."""
    return _VIN.fullmatch(value) is not None


def _comment_labels(comment: str) -> set[str]:
    text = unicodedata.normalize("NFKC", comment).lower()
    # Preserve separators between English words in free-form comments.
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+", "", text)
    return {_COMMENT_LABELS[_normalize(m.group())] for m in _TERMS.finditer(text)}


def _resolve_vehicle_key(
    values: list[str],
    kind: str,
    vin_keys: AbstractSet[str] | None,
    id_keys: AbstractSet[str] | None,
) -> str | None:
    if not values:
        return None
    if kind == "vehicles":
        # A 17-character key on the master requires an explicit definition.
        return "vehicle_id" if all(_LOCAL_ID.fullmatch(v) for v in values) else None
    return resolve_keys(values, vin_keys, id_keys)


def resolve_keys(
    values: list[str], vin_keys: AbstractSet[str] | None, id_keys: AbstractSet[str] | None
) -> str | None:
    """Resolve one full batch against the VIN and internal identifier sets."""

    resolved = None
    for value in values:
        is_vin = is_vin_format(value) and vin_keys is not None and value.upper() in vin_keys
        is_id = id_keys is not None and value in id_keys
        if is_vin == is_id:  # neither key set or both
            return None
        current = "vin" if is_vin else "vehicle_id"
        if resolved and current != resolved:
            return None
        resolved = current
    return resolved


def classify(
    header: str,
    comment: str,
    samples: list[str],
    *,
    kind: str,
    vin_keys: set[str] | None = None,
    id_keys: set[str] | None = None,
) -> Classification:
    """Classify one column. Never include raw metadata or values in the result.

    Supply normalized VIN keys and case-sensitive local keys from a validated
    master. The caller must check required fields and foreign keys on all rows.
    """
    values = [v.strip() for v in samples if v and v.strip()]

    def result(label: str | None, reason: str) -> Classification:
        return {"label": label, "reason": reason, "nonempty": len(values)}

    if kind not in {"vehicles", "orders", "faults"}:
        return result(None, "未知表类型")
    name = header_category(header)
    hints = _comment_labels(comment)
    if _UNCERTAIN.search(unicodedata.normalize("NFKC", comment)):
        return result(None, "注释包含否定或不确定表述")
    if name:
        hints.add(name)
    if _AMBIGUOUS in hints:
        if hints - {_AMBIGUOUS, "vin", "vehicle_id"}:
            return result(None, "车辆键与其他类别冲突")
        hints.remove(_AMBIGUOUS)
        if not hints:
            label = _resolve_vehicle_key(values, kind, vin_keys, id_keys)
            if label is None:
                return result(None, "车辆键缺少唯一的主表匹配或字段定义")
            reason = "主表内部编号格式" if kind == "vehicles" else "唯一匹配主表键域"
            return result(label, reason)
    if not hints:
        return result(None, "未匹配已知字段或注释")
    if len(hints) != 1:
        return result(None, "字段名与注释冲突或存在多个候选类别")

    label = hints.pop()
    if label == "vin" and (not values or not all(is_vin_format(v) for v in values)):
        return result(None, "缺少有效样例或车辆识别代号格式异常")
    if label == "elapsed_seconds" and not all(_SECONDS.fullmatch(v) for v in values):
        return result(None, "相对时间须为非负秒数")
    if (
        label == "vehicle_id"
        and id_keys is not None
        and kind != "vehicles"
        and any(v not in id_keys for v in values)
    ):
        return result(None, "内部编号与主表不一致")
    if (
        label == "vin"
        and vin_keys is not None
        and kind != "vehicles"
        and any(v.upper() not in vin_keys for v in values)
    ):
        return result(None, "车辆识别代号与主表不一致")
    return result(label, "字段别名匹配" if name == label else "注释提供明确类别")
