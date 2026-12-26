"""Route verified observations to existing checks. Keep facts scoped by data item."""

from ..files import as_json, sha
from ..policy import encode_facts
from . import confirmed
from .dictionary import BOOK, FIELDS, fields_for, lookup
from .observations import batch_facts
from .task import scope_info, service_scope


def batch_digest(job_id, hashes, profile):
    # The job file changes on every supplement. The actual uploads and derived
    # quantities must be identical before an attestation can be carried forward.
    uploads = {k: v for k, v in hashes.items() if k != "job.json"}
    return sha(as_json([job_id, uploads, batch_facts(profile)]))


def batch_offer(profile, questions):
    values = batch_facts(profile)
    if not values or not values.keys() <= {q["key"] for q in questions}:
        return None
    if profile["kind"] == "service":
        title = f"按证件号码去重得到 {values['domestic_people']:,} 个不同号码"
        statement = (
            "已核实本批覆盖完整统计范围，所有主体均使用本人唯一、有效的身份证号，"
            "没有遗漏其他人员。仅将去重结果用于本次个人信息主体规模核对。"
        )
    else:
        seconds = values["source_real_hours"] * 3600
        duration = f"{seconds:,.6f}".rstrip("0").rstrip(".")
        title = f"本批共 {values['source_images']:,} 张图片、{duration} 秒视频"
        statement = (
            "已追溯来源，本批是适用累计范围内的全部真实环境原始素材，"
            "未剪辑、未抽帧、无重复上传，且没有其他来源图片或视频。"
        )
    return {"fields": sorted(values), "title": title, "statement": statement}


def scopes(job, profile, sums):
    """Return runtime inputs only, never accept a browser-computed observation."""
    if "auto_grade" not in job:
        return [job]
    declared = job["rule_facts"].copy()
    encode_facts(declared)
    measured = {}
    if "batch_digest" in job["auto_grade"]:
        measured = batch_facts(profile)
        if (
            not measured
            or job["auto_grade"]["batch_digest"] != batch_digest(job["job_id"], sums, profile)
            or measured.keys() & (declared.keys() | job.get("rule_evidence", {}).keys())
        ):
            raise ValueError("本批原件、统计口径或补证已变化，请重新确认统计范围。")
    history = confirmed.values(job, sums)
    if history.keys() & (declared.keys() | job.get("rule_evidence", {}).keys() | measured.keys()):
        raise ValueError("相同条件不可同时采用跨批统计和其他事实。")
    measured.update(history)
    declared.update(measured)
    if "inputs" in job:
        return [{**job, "rule_facts": declared, "measured": measured}]
    if job.get("rule_evidence"):
        raise ValueError("工单台账需在核实的单项范围内提供。")
    # Only match a data item – never infer an actual connected operation,
    # outbound transfer or ability to identify a person from a local join.
    metrics = profile["metrics"]
    if not metrics["valid_vins"]:
        return [{**job, "rule_facts": declared, "measured": measured}]
    names = ["vehicle"]
    if metrics["personal_signals"]:
        names.append("domestic_pi")
    results = []
    for name in names:
        scope = service_scope(name)
        for key in fields_for(lookup(scope)):
            if key in declared:
                scope[key] = declared.pop(key)
        results.append(
            {
                **job,
                "rule_facts": scope,
                "measured": {k: v for k, v in measured.items() if k in scope},
                "copy_review": job["copy_review"] if name == "vehicle" else {},
            }
        )
    if declared:
        raise ValueError("自动匹配的工单范围与补充事实不符。")
    return results


def plan_for(job, profile, sums):
    summary = {"classification": profile} if profile else {}
    if "rule_facts" not in job:
        return summary
    if not profile:
        return summary
    primary, *others = scopes(job, profile, sums)
    info = scope_info(primary)
    if others:
        info["additional"] = [scope_info(item) for item in others]
    if "auto_grade" in job:
        info["automatic"] = True
    return {**summary, "grading_scope": info}


def combine(decisions):
    """A hit blocks the batch, without concealing another check's unknowns."""
    if len(decisions) == 1:
        return decisions[0]
    hits = sorted({k for d in decisions for k in d["hits"]})
    missing = sorted({k for d in decisions for k in d["missing"]})
    return {
        "state": "hit" if hits else "unknown" if missing else "clear_for_tested_rules",
        "hits": hits,
        "missing": missing,
    }


def explain_observations(basis, job, observed, methods):
    if "auto_grade" not in job:
        return
    # Hints for collapsing unanswered controls only. Each rule and each stage
    # must be independently resolved. OPA remains the sole decision maker.
    group = lookup(job["rule_facts"])
    if group and "gate" not in group:
        for q in basis["questions"]:
            skip = []
            for code in q["rules"]:
                _, mode, targets = BOOK["tests"][group["rules"][code]]
                skip.append(
                    [
                        {
                            "field": k,
                            "match": mode == "any",
                            **({"min": v} if v is not True else {}),
                        }
                        for k, v in targets.items()
                        if k != q["field"]
                    ]
                )
            q["skip"] = skip
    if "inputs" in job:
        basis["observations"] = [
            {
                "field": k,
                "label": FIELDS[k]["label"],
                "value": observed.get(k),
                "method": methods.get(k),
            }
            for k in ("face_short_px", "plate_short_px")
        ]
    elif job["rule_facts"].get("scene") == "domestic_pi":
        basis["notes"].append(
            "原件检出个人信息线索。核对同一处理范围的主体规模，不按副本剩余字段或车辆数推算人数。"
        )
    elif job["rule_facts"].get("scene") == "vehicle":
        basis["notes"].append(
            "按已校验的车辆键匹配 VIN 条件。规则所在章节不代表已经发生联网运行或数据出境。"
        )
