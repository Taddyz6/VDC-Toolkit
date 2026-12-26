"""Tie task assessments to a confirmed scope, source statistics and an exact copy."""

from ..files import as_json, sha
from ..policy import encode_facts
from . import confirmed
from .cases import prepare
from .dictionary import FIELDS, fields_for, lookup, reference
from .explain import actual

SERVICE_ITEMS = {"vehicle": "raw_vin", "domestic_pi": "personal_info"}
PIXELS = {"face_short_px", "plate_short_px"}
# A conclusion about linkage or what is visible in the original is not an
# observation about the candidate. Only the scope and source totals are shared.
SEPARATE = PIXELS | {
    "linked_person",
    "area",
    "area_inferred",
    "geo_inferred",
    "law",
    "law_inferred",
}


def service_scope(name):
    if not isinstance(name, str) or name not in SERVICE_ITEMS:
        raise ValueError("请选择已核实的车辆标识场景或个人信息规模核对。")
    return {"scene": name, "item": SERVICE_ITEMS[name]}


def configure(job, config):
    service = "inputs" not in job
    name = config.get("rule_scope", "auto")
    if service:
        scope = {} if name in ("auto", "pending") else service_scope(name)
    else:
        scope = {"scene": job["scene"], "item": job["item"]}
    inputs = config.get("rule_inputs", {})
    if not isinstance(inputs, dict) or inputs.keys() - {"facts", "evidence"}:
        raise ValueError("分级输入只能包含汇总条件和台账。")
    merged, _ = prepare({**scope, **inputs})
    if PIXELS.intersection(merged) or "recoverable" in merged:
        raise ValueError("像素值与映射状态不可在申请时预填。")
    job["rule_facts"] = {**scope, **inputs.get("facts", {})}
    if inputs.get("evidence"):
        job["rule_evidence"] = inputs["evidence"]
    job["copy_review"] = {}
    if name == "auto":
        job["auto_grade"] = {}


def scope_info(job):
    facts = job.get("rule_facts", {})
    group = lookup(facts)
    if not group:
        return {
            "scene": "场景待核实",
            "item": "数据项待核实",
            "reference": "先补充业务场景和数据项",
        }
    return {
        "scene": group["name"],
        "item": group["items"][facts["item"]],
        "reference": reference(group)[0],
        "direct": [
            actual(k, facts[k])
            for k in fields_for(group)
            if facts.get(k) is not None and k not in job.get("measured", ())
        ],
        "measured": [
            actual(k, facts[k])
            for k in fields_for(group)
            if k in job.get("measured", ())
            and k not in job.get("auto_grade", {}).get("history", {})
        ],
        "history": [c["label"] + " · " + c["explanation"] for c in confirmed.calculations(job)],
        "derived": [c["label"] + " · " + c["explanation"] for c in calculations(job)[1]],
        "copy": [actual(k, v) for k, v in job.get("copy_review", {}).get("facts", {}).items()],
    }


def calculations(job):
    if "rule_evidence" not in job:
        return {}, []
    scope = job.get("rule_facts", {})
    case = {k: scope[k] for k in ("scene", "item") if k in scope}
    if job.get("purpose") == "lane_change_review":
        case.update(scene=job["scene"], item=job["item"])
    evidence = job["rule_evidence"]
    facts, notes = prepare({**case, "evidence": evidence})
    if scope.keys() & evidence.keys():
        raise ValueError("相同分级条件不可同时使用直接输入和台账。")
    return {k: facts[k] for k in evidence}, notes


def independent(job):
    """Only legacy flat job manifests declared non-pixel facts for both passes."""
    return "copy_review" in job or "rule_evidence" in job


def separate(job, facts, candidate):
    """Use the same original statistics, but never reuse a source-only assertion."""
    if not independent(job):
        if candidate:
            for key in PIXELS:
                facts.pop(key, None)
        return
    copy = job.get("copy_review", {})
    if not isinstance(copy, dict) or (copy and copy.keys() != {"digest", "facts"}):
        raise ValueError("副本补证须绑定本任务的确切副本版本。")
    values = copy.get("facts", {})
    encode_facts(values)
    family = lookup(facts)
    active = set(fields_for(family)) if family else set()
    if values.keys() - (active & SEPARATE) or any(v is None for v in values.values()):
        raise ValueError("请单独核对本版副本的关联、汇聚与影像事实。")
    if candidate:
        for key in SEPARATE:
            facts.pop(key, None)
        facts.update(values)


def verify_copy(job, outputs):
    if (record := job.get("copy_review")) and record.get("digest") != sha(as_json(outputs)):
        raise ValueError("副本内容或处理方式已变化，请重新核实副本专属事实。")


def enrich(basis, job, facts, observed, candidate, methods):
    basis["calculations"] = calculations(job)[1] + confirmed.calculations(job)
    if candidate and independent(job):
        basis["calculations"] = [
            entry for entry in basis["calculations"] if entry["field"] not in SEPARATE
        ]
    sources = {}
    for row in basis["rows"]:
        for key in row["fields"]:
            if facts.get(key) is None:
                continue
            if key in PIXELS and observed.get(key) == facts[key]:
                method = (
                    methods[key] + "，需复核真实目标"
                    if "auto_grade" in job
                    else "本轮影像检测，需复核真实目标"
                )
            elif key == "recoverable" and candidate:
                method = "引擎保留受限映射"
            elif key in job.get("auto_grade", {}).get("history", {}):
                method = "跨批统计 · 已核实范围与口径"
            elif key in job.get("measured", ()):
                method = "确认统计范围后按本批原件计算"
            elif key in job.get("rule_evidence", {}) and not (
                candidate and independent(job) and key in SEPARATE
            ):
                method = "台账汇总"
            elif key in SEPARATE and independent(job):
                method = "副本单独核实" if candidate else "原件单独核实"
            else:
                method = "申报事实"
            sources[key] = method
    basis["sources"] = [{"label": FIELDS[k]["label"], "method": v} for k, v in sources.items()]
