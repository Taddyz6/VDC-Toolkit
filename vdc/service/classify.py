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
    _AMBIGUOUS: ("vehicle_id", "chassis_ref", "车辆ID", "车辆编号", "车辆标识", "车辆标识符"),
    "vin": (
        "VIN",
        "vin_code",
        "Vehicle.VehicleIdentification.VIN",
        "VIN码",
        "VIN号",
        "vin_no",
        "chassis_number",
        "chassis_no",
        "底盘号",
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
        "dol_vehicle_id",
        "车辆档案号",
        "车辆内部ID",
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
        "work_order_no",
        "service_order_no",
        "维修单号",
        "工单流水号",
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
        "contact_mobile",
        "contact_phone",
        "callback_phone",
        "联系人手机",
        "回访手机号",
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
        "Vehicle.VehicleIdentification.LicensePlate",
        "license_plate_no",
        "registration_plate",
        "机动车号牌",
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
        "memo",
        "service_memo",
        "description",
        "备注",
        "工单备注",
        "故障描述",
        "故障现象",
    ),
    "model": (
        "Vehicle.VehicleIdentification.Model",
        "model",
        "vehicle_model",
        "car_model",
        "车型",
        "车辆型号",
    ),
    "version": (
        "version",
        "software_version",
        "sw_version",
        "ivi_software_version",
        "车机系统版本",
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
        "dtc_code",
        "诊断故障代码",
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


# Only strip documented source-system qualifiers, never arbitrary prefixes.
_SOURCE = re.compile(r"^(?:dms|tsp|obd|crm|售后系统|车联网平台)[._:\s-]+", re.IGNORECASE)
_SEMANTIC = {
    "vehicleidentificationnumber(vin)": "vin",
    "车辆识别代号(vin)": "vin",
    "车架号(vin)": "vin",
    "vin(车架号)": "vin",
    "vin(车辆识别代号)": "vin",
}
_FRAGMENT = re.compile(
    r"(?:vin|车架号|车辆识别代号|vehicle[\s_-]*id).{0,15}(?:[0-9]\s*[-_~至]\s*[0-9]|[前后末尾]\s*[\d一二三四五六七八九十两]+|截断|掩码|哈希|摘要|脱敏|hash|prefix|suffix|partial|masked|last[\s_-]*\d+)"
    r"|(?:first|last|前|后|末|尾)\s*[\d一二三四五六七八九十两]+\s*(?:characters?|digits?|位)(?:\s+of)?(?:\s+(?:the|each vehicle's))?.{0,35}(?:vin|vehicle identification number|车架号|车辆识别代号)"
    r"|(?:partial|hashed|masked|truncated|截断|脱敏)[\s_-]*(?:vin|车架号|车辆识别代号)",
    re.IGNORECASE,
)
# Distinguish a column definition from the stated provenance of a derived attribute.
_DERIVED = re.compile(
    r"(?:as determined by decoding|decoded from|derived from)\s+(?:the\s+)?(?:vehicle identification number\s*)?(?:\(vin\)|vin)(?=\s*[.,;]?\s*$)"
    r"|(?:由|根据)(?:VIN|车架号|车辆识别代号)(?:解析|推导|解码)(?:得到|得出|而来)?",
    re.IGNORECASE,
)


def header_category(header: str) -> str | None:
    """Dictionary hint only. The neutral vehicle_key still needs disambiguation."""
    key = _normalize(_SOURCE.sub("", unicodedata.normalize("NFKC", header)))
    return _HEADERS.get(key) or _SEMANTIC.get(key)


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


_MODEL_YEAR = re.compile(r"\bmodel[\s_-]*year\b|车型(?:年份|年款)|车辆年款", re.IGNORECASE)
_YEAR_HEADER = {"modelyear", "车型年款", "车型年份", "车辆年款", "年款"}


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
    # Only allow exact paths in the supported VSS branches. For example a
    # license-plate *lamp* signal may mention plates in its description.
    path = _normalize(header)
    if (
        path.startswith(
            (
                "vehicle.vehicleidentification.",
                "vehicle.body.lights.licenseplate",
                "vehicle.diagnostics.dtc",
            )
        )
        and not name
    ):
        return result(None, "车辆信号路径不在当前支持范围内，不能按局部词语或说明中的示例推断")
    metadata = unicodedata.normalize("NFKC", header + "\n" + comment)
    if _normalize(header) in _YEAR_HEADER or _MODEL_YEAR.search(metadata):
        return result(None, "车型年份与车型、软件版本含义不同，需核对年份字段用途")
    if _FRAGMENT.search(metadata):
        return result(None, "截断或变换标识不能作为完整车辆键，需核实来源及关联条件")
    hints = _comment_labels(_DERIVED.sub("", unicodedata.normalize("NFKC", comment)))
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
        if values and all(is_vin_format(v) for v in values):
            return result(None, "未匹配字段定义，样例符合 17 位车架号格式，不能仅凭长度判定")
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
    if path.startswith("vehicle.vehicleidentification.") and name == label:
        return result(label, "车辆信号规范（VSS）完整路径匹配")
    return result(label, "字段别名匹配" if name == label else "注释提供明确类别")
