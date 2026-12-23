"""Synthetic, deterministic column benchmark. Run from the project root with
python3 -m vdc benchmark

The labels represent source-system definitions. No labels are derived from
the classifier. Ambiguous columns without a unique answer are scored apart.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import NamedTuple

from .classify import classify


class Case(NamedTuple):
    gold: str | None
    table: str
    header: str
    comment: str
    values: tuple[str, ...]
    master: str = "none"


# Source labels and fixed baseline. Matching is case-sensitive and verbatim.
EXACT = {
    "vin": "vin",
    "VIN": "vin",
    "车架号": "vin",
    "车辆识别代号": "vin",
    "vehicle_id": "vehicle_id",
    "车辆编号": "vehicle_id",
    "order_id": "order_id",
    "工单号": "order_id",
    "ticket_id": "order_id",
    "fault_id": "fault_id",
    "故障编号": "fault_id",
    "phone": "phone",
    "联系电话": "phone",
    "手机号": "phone",
    "address": "address",
    "地址": "address",
    "owner_name": "owner_name",
    "车主姓名": "owner_name",
    "note": "note",
    "备注": "note",
    "model": "model",
    "车型": "model",
    "version": "version",
    "软件版本": "version",
    "fault_code": "fault_code",
    "dtc": "fault_code",
    "故障码": "fault_code",
    "elapsed_seconds": "elapsed_seconds",
    "相对秒数": "elapsed_seconds",
}
# All these fields require mapping, deletion or inspection of their text.
PROTECTED = {"vin", "vehicle_id", "order_id", "fault_id", "phone", "address", "owner_name", "note"}

VINS = ("ZZZ90000000000001", "ZZZ90000000000002", "ZZZ90000000000003")
IDS = ("V001", "V002", "V003")
TICKETS = ("WO001", "WO002", "WO003")
EVENTS = ("E001", "E002", "E003")
PHONES = ("19900000001", "199.0000.0002", "199 0000 0003")
ADDR = ("示例市甲路1号", "示例市乙路2号", "示例市丙路3号")
NAMES = ("测试甲", "测试乙", "测试丙")
TEXT = ("首次重启", "更新后重启", "回访电话：19900000003")
MODELS = ("样车甲", "样车乙", "样车丙")
VERSIONS = ("1.2.9", "1.3.0", "2.1.0")
DTC = ("P0420", "U0100", "B0022")
SECONDS = ("0", "7.25", "120")
EMPTY = ("", " ", "")

# Four columns per class. Each is an independent fixture of three values.
LABELED = (
    Case("vin", "vehicles", "VIN", "", VINS),
    Case("vin", "orders", "vehicle_id", "车辆识别代号", VINS),
    Case("vin", "orders", "vehicle_id", "", VINS, "trusted"),
    Case("vin", "faults", "chassis_ref", "", VINS),
    Case("vehicle_id", "vehicles", "vehicle_id", "", IDS),
    Case("vehicle_id", "orders", "车辆编号", "内部主键", IDS),
    Case("vehicle_id", "faults", "vehicle_id", "", IDS, "trusted"),
    Case("vehicle_id", "orders", "VIN", "内部车辆主键", IDS),
    Case("order_id", "orders", "工单号", "", TICKETS),
    Case("order_id", "orders", "ticketId", "", TICKETS),
    Case("order_id", "faults", "ref", "工单编号", TICKETS),
    Case("order_id", "orders", "order_id", "", ("20000000000000001", "20000000000000002", "")),
    Case("fault_id", "faults", "fault_id", "", EVENTS),
    Case("fault_id", "faults", "事件ID", "", EVENTS),
    Case("fault_id", "faults", "eventId", "", EVENTS),
    Case("fault_id", "faults", "seq", "故障事件编号", EVENTS),
    Case("phone", "orders", "phone", "", PHONES),
    Case("phone", "vehicles", "telephone", "", PHONES),
    Case("phone", "orders", "contact_col", "回访电话", PHONES),
    Case("phone", "orders", "c01", "", PHONES),
    Case("address", "vehicles", "地址", "", ADDR),
    Case("address", "orders", "homeAddress", "", ADDR),
    Case("address", "orders", "location", "交车点", ADDR),
    Case("address", "orders", "address", "", EMPTY),
    Case("owner_name", "vehicles", "车主姓名", "", NAMES),
    Case("owner_name", "orders", "customerName", "", NAMES),
    Case("owner_name", "orders", "c02", "联系人姓名", NAMES),
    Case("owner_name", "vehicles", "person", "", NAMES),
    Case("note", "orders", "备注", "", TEXT),
    Case("note", "orders", "DESCRIPTION", "", TEXT),
    Case("note", "orders", "free_text", "故障描述", TEXT),
    Case("note", "orders", "memo", "", TEXT),
    Case("model", "vehicles", "model", "", MODELS),
    Case("model", "vehicles", "VehicleModel", "", MODELS),
    Case("model", "vehicles", "car", "车型", MODELS),
    Case("model", "vehicles", "variant", "", MODELS),
    Case("version", "orders", "软件版本", "", VERSIONS),
    Case("version", "orders", "softwareVersion", "", VERSIONS),
    Case("version", "orders", "phone", "软件版本", VERSIONS),
    Case("version", "orders", "version", "", ("19000000001", "19000000002", "19000000003")),
    Case("fault_code", "faults", "dtc", "", DTC),
    Case("fault_code", "faults", "ＤＴＣ", "", DTC),
    Case("fault_code", "faults", "code", "诊断故障码", DTC),
    Case("fault_code", "faults", "fault-code", "", DTC),
    Case("elapsed_seconds", "faults", "elapsed_seconds", "", SECONDS),
    Case("elapsed_seconds", "faults", "相对时间（秒）", "", SECONDS),
    Case("elapsed_seconds", "faults", "offset", "relative seconds", SECONDS),
    Case("elapsed_seconds", "faults", "t", "", SECONDS),
)

# Here no automatic class is defensible. These are not extra true positives.
REVIEW_ONLY = (
    Case(None, "orders", "vehicle_id", "", VINS),
    Case(None, "orders", "vehicle_id", "", EMPTY, "trusted"),
    Case(None, "orders", "vehicle_id", "", (IDS[0], VINS[1], IDS[2]), "trusted"),
    Case(None, "orders", "vehicle_id", "", VINS, "overlap"),
    Case(None, "orders", "VIN", "", (VINS[0], "NOT-A-VIN", VINS[1])),
    Case(None, "orders", "key", "VIN 或内部编号", IDS),
    Case(None, "orders", "unknown", "driving mode", VINS),
    Case(None, "orders", "unknown", "hotel", PHONES),
)


def classify_case(case: Case) -> str | None:
    vin_keys = id_keys = None
    if case.master != "none":
        vin_keys, id_keys = set(VINS), set(IDS)
        if case.master == "overlap":
            id_keys.add(VINS[0])
    return classify(
        case.header,
        case.comment,
        list(case.values),
        kind=case.table,
        vin_keys=vin_keys,
        id_keys=id_keys,
    )["label"]


def metric(count: int, total: int) -> dict:
    return {"count": count, "denominator": total, "rate": round(count / total, 6)}


def score(predict) -> dict:
    pairs = [(c.gold, predict(c)) for c in LABELED]
    total = len(pairs)
    correct = sum(g == p for g, p in pairs)
    review = sum(p is None for _, p in pairs)
    wrong = total - correct - review
    protected = [p for g, p in pairs if g in PROTECTED]
    missed = sum(p not in PROTECTED for p in protected)
    return {
        "correct": metric(correct, total),
        "misclassified": metric(wrong, total),
        "sent_to_review": metric(review, total),
        "protected_missed": metric(missed, len(protected)),
        "protected_missed_breakdown": {
            "sent_to_review": protected.count(None),
            "assigned_unprotected": missed - protected.count(None),
        },
        "unsafe_auto_on_review_only": metric(
            sum(predict(c) is not None for c in REVIEW_ONLY), len(REVIEW_ONLY)
        ),
    }


def benchmark() -> dict:
    material = json.dumps([LABELED, REVIEW_ONLY, VINS, IDS], ensure_ascii=False).encode()
    return {
        "dataset": "synthetic-service-columns-v1",
        "fixture_sha256": hashlib.sha256(material).hexdigest(),
        "labeled": len(LABELED),
        "by_label": dict(sorted(Counter(c.gold for c in LABELED).items())),
        "review_only": len(REVIEW_ONLY),
        "protected_labels": sorted(PROTECTED),
        "baseline_definition": {
            "method": "仅按固定列名逐字匹配，区分大小写，未命中转复核。忽略注释、样例值和主表。",
            "exact_names": EXACT,
        },
        "metric_definition": {
            "classification": "标对、错分、转复核互斥，分母均为有唯一预设类别的列数。",
            "protected_missed": "应保护字段未自动标为任何保护类别，含转复核。错分到另一保护类别仅计入错分。",
            "unsafe_auto_on_review_only": "应转复核的歧义列被自动定类，单独统计，不进入其余分母。",
            "rate": "比例为计数除以分母，保留六位小数。数据全部合成，不能推算业务准确率或泄露率。",
        },
        "exact_name": score(lambda c: EXACT.get(c.header)),
        "classifier": score(classify_case),
    }
