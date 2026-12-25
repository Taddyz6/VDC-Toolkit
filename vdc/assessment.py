"""Prepare separate aggregate rule inputs for originals and candidate copies."""

from .grading.dictionary import BOOK, prompt
from .grading.task import calculations, separate
from .policy import encode_facts

# Inclusive R5/R6 limits in the catalog. A detector maximum is only a lower
# bound on the actual maximum, so a small box cannot exclude either condition.
_PIXEL_LIMITS = BOOK["tests"]["face"][2] | BOOK["tests"]["plate"][2]


def facts_for(job: dict, *, candidate: bool, observed: dict | None = None) -> dict | None:
    """Use observations from this pass only. Never infer zero from missing detections."""
    if "rule_facts" not in job and job.get("assessment_mode") != "outbound_simulation":
        return None
    supplied = job.get("rule_facts", {})
    encode_facts(supplied)  # Check before discarding or overriding any supplied value.
    facts = supplied.copy()
    facts.update(calculations(job)[0])
    if job.get("purpose") == "lane_change_review":
        if job["jurisdictions"] != ["CN"]:
            return None
        for key in ("scene", "item"):
            if facts.get(key) is not None and facts[key] != job[key]:
                raise ValueError("规则事实与影像任务的场景或数据项不一致。")
            facts[key] = job[key]
        separate(job, facts, candidate)
        if observed is None:
            observed = {}
        encode_facts(observed)
        if observed.keys() - _PIXEL_LIMITS.keys() or None in observed.values():
            raise ValueError("影像检测事实只接受人脸、号牌边界框的实测最大短边。")
        for key, limit in _PIXEL_LIMITS.items():
            confirmed = facts.get(key)
            measured = observed.get(key)
            if measured is not None and (confirmed is not None or measured >= limit):
                facts[key] = max(measured, confirmed or 0)
    else:
        separate(job, facts, candidate)
    if (
        job.get("purpose") != "lane_change_review"
        and candidate
        and facts.get("scene") == "vehicle"
        and facts.get("item") in ("raw_vin", "pseudonym_vin")
    ):
        # The service workflow retains its restricted reverse mapping.
        facts.update(item="pseudonym_vin", recoverable=True)
    encode_facts(facts)
    return facts


def follow_up(decision: dict | None) -> list[dict]:
    """Keep unresolved questions even when another rule already matched."""
    if decision is None:
        return []
    missing = decision.get("missing", [])
    if not missing and decision.get("state") == "unknown":
        missing = ["scene_item_review"]
    prompts = []
    for field in missing:
        info = prompt(field)
        prompts.append({"field": field, "owner": info["owner"], "question": info["question"]})
    return prompts
