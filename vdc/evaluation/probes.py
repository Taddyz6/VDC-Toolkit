"""Independently specified expectations. Never generate the answer with OPA."""

from ..service import benchmark as columns
from ..service import note_benchmark as notes


def service_cases():
    fields = []
    extra = (
        columns.Case("vin", "orders", "DMS.ChassisNo", "", columns.VINS, "trusted"),
        columns.Case("vin", "orders", "车架号（VIN）", "", columns.VINS),
        columns.Case("vin", "orders", "vehicle_id", "车辆识别代号（VIN）", columns.VINS, "trusted"),
        columns.Case("phone", "orders", "CRM.ContactMobile", "", columns.PHONES),
        columns.Case("fault_code", "faults", "OBD.DTC_Code", "", columns.DTC),
        columns.Case("order_id", "orders", "工单流水号", "", ("W01", "W02")),
        columns.Case(None, "vehicles", "vin_1_10", "VIN", tuple(v[:10] for v in columns.VINS)),
        columns.Case(None, "orders", "VIN_hash", "VIN", columns.VINS),
        columns.Case(None, "orders", "vehicle_id", "内部编号或 VIN", columns.VINS, "trusted"),
    )
    for item in columns.LABELED + columns.REVIEW_ONLY + extra:
        data = {
            "table": item.table,
            "header": item.header,
            "comment": item.comment,
            "values": list(item.values),
            "gold": item.gold,
        }
        if item.master != "none":
            data.update(vin_keys=list(columns.VINS), id_keys=list(columns.IDS))
            if item.master == "overlap":
                data["id_keys"].append(columns.VINS[0])
        fields.append(data)
    sentences = []
    for parts in notes._REPLACE:
        text, expected, spans = notes._answer(parts)
        sentences.append(
            {
                "text": text,
                "expect": "redact",
                "spans": [list(s) for s in spans],
                "answer": expected,
            }
        )
    for group, expect in ((notes._KEEP, "keep"), (notes._REVIEW, "review")):
        sentences.extend({"text": t, "expect": expect, "spans": []} for t in group)
    return {"fields": fields, "notes": sentences}


def rule_cases():
    # One named clause per case. Other missing facts must not be silently
    # assumed false. A pass needs the exact impact-relevant gap list too.
    examples = []

    def add(title, scene, item, code, expected, facts=None, evidence=None, missing=()):
        examples.append(
            {
                "title": title,
                "code": code,
                "expected": expected,
                "missing": sorted(missing),
                "case": {
                    "scene": scene,
                    "item": item,
                    "facts": facts or {},
                    "evidence": evidence or {},
                },
            }
        )

    def road(title, code, outcome, facts=None, evidence=None, missing=()):
        add(title, "product_test", "test_video", code, outcome, facts, evidence, missing)

    for code, key, name, boundary in (
        ("R5", "face_short_px", "车外真实人脸短边", 32),
        ("R6", "plate_short_px", "车外真实车牌短边", 16),
        ("R7", "domestic_vehicles", "境内采集车辆数", 100000),
        ("R8", "source_real_hours", "实景原始影像小时数", 2000),
        ("R9", "source_images", "原始图片张数", 10000000),
    ):
        for count, outcome in ((boundary - 1, False), (boundary, True)):
            road(f"{name} {count:,}", code, outcome, {key: count})
    road("未检验目标真实性", "R6", None, missing=["plate_short_px"])
    road(
        "直接信息不足但关联可推断",
        "R1",
        True,
        evidence={
            "area_inferred": {
                "complete": False,
                "batches": [{"associated": True, "confirmed_results": 1}],
            }
        },
    )
    for overlap, outcome in ((20000, True), (20001, False), (None, None)):
        road(
            "车辆并集 · " + (f"重叠 {overlap:,}" if overlap else "重叠量未知"),
            "R7",
            outcome,
            evidence={
                "domestic_vehicles": {
                    "complete": True,
                    "batches": [{"value": 60000}, {"value": 60000, "overlap": overlap}],
                }
            },
            missing=["domestic_vehicles"] if outcome is None else [],
        )
    for traced in (True, False):
        road(
            "派生视频 · " + ("已追溯" if traced else "原始批次未核实"),
            "R8",
            True if traced else None,
            evidence={
                "source_real_hours": {
                    "complete": True,
                    "traced": traced,
                    "batches": [{"value": 1200.5}, {"value": 799.5}],
                }
            },
            missing=[] if traced else ["source_real_hours"],
        )
    dates = {
        "days": {
            "complete": True,
            "batches": [
                {"start": "2026-01-01", "end": "2026-01-20"},
                {"start": "2026-01-16", "end": "2026-01-30"},
            ],
        }
    }
    for economy in (True, False, None):
        road(
            "流量累计 30 天 · "
            + {True: "可反映经济运行", False: "不满足地域条件", None: "地域条件未知"}[economy],
            "R3",
            economy,
            {"traffic": True, "prefecture_economy": economy},
            dates,
            ["prefecture_economy"] if economy is None else [],
        )
    for count, outcome in ((100000, False), (100001, True)):
        add(
            f"境内个人信息主体 {count:,} 人",
            "domestic_pi",
            "personal_info",
            "PI",
            outcome,
            {"domestic_people": count},
        )
    for recover, outcome in ((True, True), (False, False), (None, None)):
        add(
            "去标识化 VIN · "
            + {True: "仍可还原", False: "经核实不可还原", None: "可还原性未知"}[recover],
            "vehicle",
            "pseudonym_vin",
            "VIN",
            outcome,
            {"recoverable": recover, "linked_person": True, "outbound_ytd_people": 1000000},
            missing=["recoverable"] if recover is None else [],
        )
    for count, checked, outcome in ((1, False, True), (0, True, False), (0, False, None)):
        add(
            f"年度并集达线 · 已确认 {count} 人" + ("且查全" if checked else "，未查全"),
            "vehicle",
            "raw_vin",
            "VIN",
            outcome,
            evidence={
                "linked_person": {
                    "complete": True,
                    "batches": [
                        {"associated": True, "confirmed_results": count, "fully_checked": checked}
                    ],
                },
                "outbound_ytd_people": {
                    "complete": True,
                    "as_of": "2026-09-01",
                    "batches": [
                        {"on": "2026-01-01", "value": 800000},
                        {"on": "2026-08-01", "value": 400000, "overlap": 200000},
                    ],
                },
            },
            missing=["linked_person"] if outcome is None else [],
        )
    add(
        "混入上年人数",
        "vehicle",
        "raw_vin",
        "VIN",
        None,
        {"linked_person": True},
        {
            "outbound_ytd_people": {
                "complete": True,
                "as_of": "2026-09-01",
                "batches": [{"on": "2025-12-31", "value": 1000000}],
            }
        },
        ["outbound_ytd_people"],
    )
    for flags, outcome in (((True, True), True), ((False, False), False), ((True, False), None)):
        add(
            "车辆运行数据集 · " + {True: "均融合", False: "未融合", None: "融合范围混合"}[outcome],
            "driving_automation",
            "operation_set",
            "F5",
            outcome,
            {"domestic_vehicles": 100000},
            {
                "external_fusion": {
                    "complete": True,
                    "batches": [{"external": True, "fused": f} for f in flags],
                }
            },
            ["external_fusion"] if outcome is None else [],
        )
    return examples
