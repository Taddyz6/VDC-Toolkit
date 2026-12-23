"""Prepare separate aggregate rule inputs for originals and candidate copies."""

from .policy import encode_facts

# Inclusive R5/R6 limits in policy.rego. A detector maximum is only a lower
# bound on the actual maximum, so a small box cannot exclude either condition.
_PIXEL_LIMITS = {"face_short_px": 32, "plate_short_px": 16}


def facts_for(job: dict, *, candidate: bool, observed: dict | None = None) -> dict | None:
    """Use observations from this pass only. Never infer zero from missing detections."""
    if "rule_facts" not in job and job.get("assessment_mode") != "outbound_simulation":
        return None
    supplied = job.get("rule_facts", {})
    encode_facts(supplied)  # Check before discarding or overriding any supplied value.
    facts = supplied.copy()
    if job.get("purpose") == "lane_change_review":
        if job["jurisdictions"] != ["CN"]:
            return None
        for key in ("scene", "item"):
            if facts.get(key) is not None and facts[key] != job[key]:
                raise ValueError("规则事实与影像任务的场景或数据项不一致。")
            facts[key] = job[key]
        if observed is None:
            observed = {}
        encode_facts(observed)
        if observed.keys() - _PIXEL_LIMITS.keys() or None in observed.values():
            raise ValueError("影像检测事实只接受人脸、号牌边界框的实测最大短边。")
        for key, limit in _PIXEL_LIMITS.items():
            if candidate:
                # Preserve original batch counts, hours and inference facts. Only
                # original pixel measurements do not describe the processed pixels.
                facts.pop(key, None)
            confirmed = facts.get(key)
            measured = observed.get(key)
            if measured is not None and (confirmed is not None or measured >= limit):
                facts[key] = max(measured, confirmed or 0)
    elif (
        candidate
        and facts.get("scene") == "vehicle"
        and facts.get("item") in ("raw_vin", "pseudonym_vin")
    ):
        # The service workflow retains its restricted reverse mapping.
        facts.update(item="pseudonym_vin", recoverable=True)
    encode_facts(facts)
    return facts


_QUESTIONS = {
    "scene_item_review": ("合规复核人", "实际业务场景和数据项是什么，现有规则是否覆盖？"),
    "area": ("采集负责人", "是否直接涉及规定的重要敏感区域？"),
    "area_inferred": ("数据分析负责人", "汇聚分析后能否推断规定的重要敏感区域？"),
    "geo_inferred": ("地理信息负责人", "汇聚分析后能否推断涉密或敏感地理信息？"),
    "traffic": ("业务负责人", "是否属于道路车流、人流、物流等数据？"),
    "prefecture_economy": ("业务负责人", "是否反映地级及以上行政区经济运行情况？"),
    "days": ("数据台账负责人", "按适用口径核实的有效累计天数是多少？"),
    "law": ("采集负责人", "是否直接涉及规定的安保、警情现场、公共安全执法活动或人员？"),
    "law_inferred": ("数据分析负责人", "汇聚分析能否推断相关安保、警情或执法现场及人员？"),
    "face_short_px": ("影像复核人", "完整复核后，车外真实人脸框扩边前的最大短边为多少像素？"),
    "plate_short_px": ("影像复核人", "完整复核后，车外真实汽车号牌框扩边前的最大短边为多少像素？"),
    "domestic_vehicles": ("车辆台账负责人", "在境内运行的采集车辆累计去重后有多少台？"),
    "source_real_hours": ("采集批次负责人", "追溯至真实环境的原始影像，累计有多少小时？"),
    "source_images": ("采集批次负责人", "追溯至来源批次，原始图片累计有多少张？"),
    "linked_person": ("合规复核人", "与其他出境信息结合后能否识别个人身份？"),
    "recoverable": ("映射管理人", "能否通过保留的映射等信息还原原始 VIN？"),
    "outbound_ytd_people": (
        "出境台账负责人",
        "自当年 1 月 1 日起累计向境外提供的数据涉及多少名去重自然人？",
    ),
    "domestic_people": ("数据台账负责人", "按适用统计范围，涉及的个人信息主体去重后有多少人？"),
}


def follow_up(decision: dict | None) -> list[dict]:
    """Keep unresolved questions even when another rule already matched."""
    if decision is None:
        return []
    missing = decision.get("missing", [])
    if not missing and decision.get("state") == "unknown":
        missing = ["scene_item_review"]
    prompts = []
    for field in missing:
        owner, question = _QUESTIONS.get(field, _QUESTIONS["scene_item_review"])
        prompts.append({"field": field, "owner": owner, "question": question})
    return prompts
