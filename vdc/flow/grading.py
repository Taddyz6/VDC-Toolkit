"""China screening for the four-step tool. Class, attribute and protection are separate.

Only the trusted local scans and typed aggregate facts enter screening. Never pass a
record, field name or raw identifier to OPA. No decision here authorizes disclosure.
"""

from .. import policy
from ..grading.dictionary import BOOK, FIELDS, fields_for, lookup
from .errors import FlowError

GRADES = {
    "normal": "常规保护",
    "personal": "加强保护",
    "sensitive": "严格保护",
    "important": "重点保护",
}
SCENES = {
    "local": "通用场景",
    "service": "售后服务",
    "product_test": "研发设计 · 产品测试",
    "road": "联网运行 · 车路感知",
    "vehicle": "联网运行 · 车辆数据",
}
CLEAR, ADVICE = "已核条件未命中", "仅作保护建议"
GENERAL, PENDING, IMPORTANT = "一般数据候选", "待核实", "重要数据候选"
# Recommendations for processing, not a normative conversion of PI into important data.
_PI = "《个人信息保护法》第四条，需结合可识别性判断。"
_LINK = "可能与人员记录关联，单独出现不能证明可识别自然人。"
_TRIAL = "《汽车数据安全管理若干规定（试行）》第三条"
_IMPACT = "按业务用途初筛，需结合影响和适用目录判断。"
_GEO = "精确位置或连续轨迹可能涉及敏感个人信息。坐标泛化不能替代地理信息保密处理。"
_TYPES = {
    "vin": ("车辆标识", "可关联标识", "personal", _LINK),
    "vehicle_id": ("车辆标识", "内部关联键", "personal", _LINK),
    "plate": ("车辆标识", "可关联标识", "personal", _LINK),
    "order_id": ("业务服务", "工单关联键", "personal", _LINK),
    "fault_id": ("车辆运维", "事件关联键", "personal", _LINK),
    "owner_name": ("人员身份", "个人信息候选", "personal", _PI),
    "id_card": (
        "人员身份",
        "敏感个人信息候选",
        "sensitive",
        "证件标识存在身份冒用风险，按严格保护处理。",
    ),
    "address": ("联系信息", "个人信息候选", "personal", _PI),
    "email": ("联系信息", "个人信息候选", "personal", _PI),
    "phone": ("联系信息", "个人信息候选", "personal", _PI),
    "note": (
        "业务文本",
        "可能含个人信息",
        "personal",
        "自由叙述可混有姓名、电话或地址，需检查上下文。",
    ),
    "model": ("车辆属性", "车型信息", "normal", _IMPACT),
    "version": ("车辆运维", "版本信息", "normal", _IMPACT),
    "fault_code": ("车辆运维", "故障信息", "normal", _IMPACT),
    "elapsed_seconds": ("车辆运维", "相对时间", "normal", _IMPACT),
    "face": ("人员影像", "敏感个人信息候选", "sensitive", _TRIAL + "，人脸检测仅提供待核实线索。"),
    "media": ("影像数据", "可能含敏感个人信息", "sensitive", _TRIAL + "，未检出不能排除敏感内容。"),
    "latitude": ("位置数据", "精确位置线索", "sensitive", _GEO),
    "longitude": ("位置数据", "精确位置线索", "sensitive", _GEO),
    "plain": ("业务数据", "一般字段", "normal", _IMPACT),
    "unknown": ("待确认", "属性待核实", "sensitive", "未能可靠识别，需确认分类或使用保护性处理。"),
}
_MEDIA = {"image", "video"}
_COORDS = {"latitude", "longitude"}
_PEOPLE = {"phone", "owner_name", "email", "address", "id_card", "face"}
_OBSERVED = _PEOPLE | _COORDS | {"vin"}
_ROAD = set(fields_for(lookup({"scene": "perception", "item": "camera_video"})))
_VIN = set(fields_for(lookup({"scene": "vehicle", "item": "raw_vin"})))
_EXTRA = {"scene", "external", "outbound"}
_FACTS = _ROAD | _VIN | {"domestic_people"}


def validate(facts):
    if not isinstance(facts, dict) or facts.keys() - _EXTRA - _FACTS:
        raise FlowError("仅允许填写已定义的分级条件。")
    facts = {k: v for k, v in facts.items() if v is not None}
    if "scene" in facts and (not isinstance(facts["scene"], str) or facts["scene"] not in SCENES):
        raise FlowError("请从列表选择业务场景。")
    if any(type(facts[k]) is not bool for k in {"external", "outbound"} & facts.keys()):
        raise FlowError("请用是或否说明分级条件。")
    try:
        policy.encode_facts({k: v for k, v in facts.items() if k in _FACTS})
    except ValueError as exc:
        raise FlowError("请核对分级条件的类型和数值范围。") from exc
    return facts


def _question(key, label, kind, value, help_text):
    return {
        "key": key,
        "label": label,
        "type": kind,
        "value": value,
        "required": False,
        "options": dict(SCENES) if key == "scene" else {},
        "help": help_text,
    }


def _field(key, facts, hints):
    field = FIELDS[key]
    label = field["label"] + (f"（{field['unit']}）" if field["unit"] else "")
    return _question(
        key, label, field["type"], facts.get(key), hints.get(key, "") + field["question"]
    )


def _signals(row):
    """Corrections can add applicable checks, never erase a source signal."""
    labels = {row["label"]}
    if row.get("original") in _OBSERVED:
        labels.add(row["original"])
    if any(b["kind"] == "face" for b in row.get("boxes", ())):
        labels.add("face")
    return labels


def _hints(items):
    """Candidate measurements are hints, never verified size, identity or provenance."""
    hints = {}
    maxima = {"face_short_px": 0, "plate_short_px": 0}
    images = 0
    seconds = 0
    for row in items:
        # Only the scan, never an override, supplies observed quantities.
        label = row.get("original", row["label"])
        metrics = row.get("metrics", {})
        if label == "id_card" and (ids := metrics.get("subject_count")):
            hints["domestic_people"] = f"本批有 {ids:,} 个不同证件值，不等同于人数。"
        if label == "vin" and (vins := metrics.get("vin_count")):
            hints["outbound_ytd_people"] = f"本批有 {vins:,} 个不同 VIN，不等同于当年出境人数。"
        if label != "media":
            continue
        data = row.get("facts", {})
        images += row.get("kind") == "image"
        if row.get("kind") == "video":
            seconds += data.get("seconds", 0)
        for key, previous in maxima.items():
            maxima[key] = max(previous, data.get(key, 0))
    if images:
        hints["source_images"] = f"本批 {images:,} 张，需追溯原图。"
    if seconds:
        hints["source_real_hours"] = f"本批约 {seconds:,.3f} 秒，需追溯原始影像。"
    for key, px in maxima.items():
        hints[key] = (
            f"扫描候选最大短边 {px} 像素，需核实车外真实目标。" if px else "未检出不能直接填零。"
        )
    return hints


def _outbound(scene, labels, kinds):
    if scene == "vehicle" and "vin" in labels:
        return "vehicle", "raw_vin"
    # A common rule family applies to stills and videos. Never mix product
    # testing with connected operation by inferring the activity from an extension.
    if scene == "product_test" and kinds & _MEDIA:
        return "product_test", "test_video" if "video" in kinds else "test_picture"
    if scene == "road":
        if kinds & _MEDIA:
            return "perception", "camera_video" if "video" in kinds else "camera_picture"
        if labels & _COORDS:
            return "perception", "time_position"
    return None


def _match(family, item, facts, opa):
    """Evaluate one applicable group. Coordinates alone have no pixel measurements."""
    keys = set(fields_for(lookup({"scene": family, "item": item})))
    if item == "time_position":
        keys -= {"face_short_px", "plate_short_px"}
    inputs = {key: facts[key] for key in keys & facts.keys()}
    try:
        result = policy.evaluate(
            {"scene": family, "item": item, **inputs}, opa=opa or "opa", explain=True
        )
    except ValueError:
        return set(inputs), None
    result["missing"] = keys.intersection(result["missing"])
    return set(inputs) | result["missing"], result


def _criteria(rows, reference):
    # Only display catalog definitions. Never copy the input facts into a label.
    criteria = "、".join(f"{r['id']} {r['criterion']}" for r in rows)
    return f"{reference}，{criteria}。"


def _tag(row, hits, pending, checked, linked, external, scene):
    label = row["label"]
    category, attr, grade, reason = _TYPES[label]
    visual = row.get("kind") in _MEDIA
    if visual and label == "plate":
        category, attr, grade, reason = (
            "车辆影像",
            "号牌影像候选",
            "sensitive",
            _TRIAL + "，需确认是否为车外实景。",
        )
    original = row.get("original", label)
    if original != label and (original != "unknown" or row.get("restricted")):
        floor = _TYPES[original][2]
        if list(GRADES).index(floor) > list(GRADES).index(grade):
            grade = floor
            reason += "沿用原始扫描的保护下限。"
    if original != label and original in _OBSERVED:
        reason += f"保留原扫描的{_TYPES[original][0]}线索参与分级。"
    signals = _signals(row)
    affected = []
    if visual:
        affected.extend(["EXT", "imagery", "pixels"])
    if signals & _COORDS:
        affected.append("AREA")
        if not visual and scene == "road":
            affected.append("imagery")
    if "vin" in signals:
        affected.append("VIN")
    if signals & _PEOPLE or (visual and external) or ("vin" in signals and linked):
        affected.append("PI")
    if evidence := [hits[key] for key in affected if key in hits]:
        grade = "important"
        classification = IMPORTANT
        reason += "".join(evidence)
    elif label == "unknown" or "scope" in pending or pending.intersection(affected):
        classification = PENDING
        reason += "相关分级事实待补充。"
    elif any(key in checked for key in affected):
        classification = CLEAR
        reason += "".join(checked[k] for k in affected if k in checked)
    else:
        classification = GENERAL if grade == "normal" else ADVICE
    return {
        "category": category,
        "attribute": attr,
        "grade": grade,
        "basis": reason,
        "classification": classification,
    }


def evaluate(items, facts, opa=None):
    """Return editable suggestions for one batch; missing external facts stay explicit."""
    facts = validate(facts)
    labels = {signal for row in items for signal in _signals(row)}
    kinds = {r.get("kind") for r in items}
    inferred = "service" if labels & {"order_id", "fault_id", "fault_code"} else "local"
    scene = facts.get("scene", inferred)
    questions = [
        _question(
            "scene",
            "业务场景",
            "select",
            scene,
            "根据工单或故障字段建议售后服务，测试和联网运行需按实际来源选择。",
        )
    ]
    media = bool(kinds & _MEDIA)
    cross = bool(media or labels & (_COORDS | {"vin"}))
    if cross:
        questions.append(
            _question(
                "outbound",
                "核对出境数据项",
                "bool",
                facts.get("outbound", False),
                "仅核对所选场景的《汽车数据出境安全指引（2026版）》条件。",
            )
        )
    route = _outbound(scene, labels, kinds) if cross and facts.get("outbound") else None
    hints = _hints(items)
    hits = {}
    pending = set()
    checked = {}
    missing = set()
    active = set()
    warnings = []
    rules = []
    # Verified pixels refer to real, exterior targets. Detector suggestions never
    # supply these facts. A positive manual measurement also answers Article 3(4).
    external = facts.get("external") if media else None
    if media:
        if (
            route
            and route[0] in {"perception", "product_test"}
            and any(facts.get(key, 0) > 0 for key in ("face_short_px", "plate_short_px"))
        ):
            if external is False:
                raise FlowError("已填写车外真实目标的正像素值，请核对车外影像判断。")
            external = True
        questions.append(
            _question(
                "external",
                "含人脸、车牌等信息的车外影像",
                "bool",
                external,
                "请核实实际画面和拍摄范围。模型框、框大小或未检出均不能独立判断。",
            )
        )
        if external:
            hits["EXT"] = _TRIAL + "第（四）项，已确认车外影像包含人脸或号牌等信息。"
        elif external is None:
            missing.add("external")
            pending.add("EXT")
        else:
            checked["EXT"] = "未命中试行规定第三条第（四）项。"
    if labels & _COORDS:
        active.add("area")
        if facts.get("area") is True:
            hits["AREA"] = _TRIAL + "第（一）项，地理信息涉及重要敏感区域。"
        elif "area" not in facts:
            pending.add("AREA")
            missing.add("area")
        else:
            checked["AREA"] = "未命中试行规定第三条第（一）项的位置条件。"
    if cross and facts.get("outbound"):
        if route:
            rules.append(route)
            if scene == "road" and labels & _COORDS:
                warnings.append(
                    "《指引》第 12 页注 9 要求含空间位置坐标的地理信息数据已采用国家认定的地理信息保密处理技术完成处理。"
                )
        else:
            pending.add("scope")
            missing.add("scene")
            warnings.append(
                "需核实出境场景。仅支持产品测试影像、车路感知影像或定位、联网车辆原始 VIN。"
            )
    linked = bool(route and scene == "vehicle" and facts.get("linked_person"))
    if labels & _PEOPLE or external or linked:
        active.add("domestic_people")
        if "domestic_people" in facts:
            rules.append(("domestic_pi", "personal_info"))
        else:
            missing.add("domestic_people")
            pending.add("PI")
    codes = list(hits)
    names = {"EXT": "车外影像含人脸或号牌等信息", "AREA": "涉及重要敏感区域的地理信息"}
    unavailable = False
    for family, item in rules:
        scope = {"domestic_pi": "PI", "vehicle": "VIN"}.get(family, "imagery")
        applicable, result = _match(family, item, facts, opa)
        active.update(applicable)
        if result is None:
            pending.add(scope)
            unavailable = True
            continue
        codes.extend(result["hits"])
        if gaps := result["missing"]:
            # In a mixed batch a face-size observation is not evidence about a
            # coordinate column, even when both are collected by a single car.
            if gaps & {"face_short_px", "plate_short_px"}:
                pending.add("pixels")
            if gaps - {"face_short_px", "plate_short_px"}:
                pending.add(scope)
            missing.update(gaps)
        basis = result["basis"]
        rows = [r for r in basis["rows"] if r["state"] == "hit"]
        names.update({r["id"]: r["criterion"] for r in rows})
        if pixels := [r for r in rows if r["id"] in {"R5", "R6"}]:
            hits["pixels"] = _criteria(pixels, basis["reference"])
        if other := [r for r in rows if r["id"] not in {"R5", "R6"}]:
            hits[scope] = _criteria(other, basis["reference"])
        elif scope not in pending:
            checked[scope] = f"{basis['reference']}，适用条件未命中。"
    if unavailable:
        warnings.append("分级规则核对未完成，相关条件待核实。")
    questions.extend(_field(k, facts, hints) for k in FIELDS if k in active)
    tags = [_tag(row, hits, pending, checked, linked, external, scene) for row in items]
    classifications = {tag["classification"] for tag in tags}
    if hits:
        classification = IMPORTANT
    elif PENDING in classifications or pending or not items:
        classification = PENDING
    elif CLEAR in classifications:
        classification = CLEAR
    else:
        classification = ADVICE if ADVICE in classifications else GENERAL
    summary = []
    if codes:
        criteria = "、".join(f"{names[c]}（{c}）" if c in names else c for c in codes)
        summary.append(f"命中{criteria}，详见分级依据。")
    if classification == CLEAR:
        summary.append("仅限已核对的条件，不能据此判为一般数据或认定允许出境。")
    elif not codes and not missing and not unavailable:
        summary.append("按业务用途和信息属性初筛，仍需核对影响程度与适用目录。")
    if missing:
        summary.append("部分条件待核实，可先进行保护性脱敏。")
    summary.extend(warnings)
    valid = {q["key"] for q in questions}
    return {
        "tags": tags,
        "scene": scene,
        "classification": classification,
        "summary": "".join(summary),
        "questions": questions,
        "facts": {k: v for k, v in facts.items() if k in valid},
        "hits": codes,
        "missing": sorted(missing),
        "edition": BOOK["edition"],
        "engine_unavailable": unavailable,
    }
