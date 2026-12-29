"""Render and validate OPA's per-condition trace. No second policy evaluator."""

from decimal import Decimal

from .dictionary import (
    BOOK,
    FIELDS,
    GUIDE_TITLE,
    OFFICIAL,
    fields_for,
    lookup,
    prompt,
    reference,
)

NAMES = {
    "hit": "命中重要数据条件",
    "unknown": "待补证",
    "clear_for_tested_rules": "所查条件未命中",
}
LIMITS = "当前结果仅核对列出的条件，不能据此认定为一般数据、匿名数据或允许出境。"


def _limit(key, target):
    info = FIELDS[key]
    label = info["label"]
    if target is True:
        return label
    if key == "domestic_people":
        return f"{label} > {target - 1:,} 人"
    return f"{label} ≥ {target:,} {info['unit']}"


def actual(key, value):
    field = FIELDS[key]
    if value is None:
        text = "未核实"
    elif type(value) is bool:
        text = "是" if value else "否"
    else:
        text = f"{value:,} {field['unit']}"
    return field["label"] + " " + text


def _context(mode, targets, facts):
    """Describe the numerical comparison. The only decision is the OPA trace."""
    details = []
    for key, target in targets.items():
        observed = facts.get(key)
        if observed is None or target is True:
            continue
        delta = Decimal(str(observed)) - Decimal(str(target))
        change = "恰好达到" if delta == 0 else "超过" if delta > 0 else "距"
        text = FIELDS[key]["label"] + change + "触发值"
        if delta:
            text += ("还差 " if delta < 0 else " ") + f"{abs(delta):,f} " + FIELDS[key]["unit"]
        details.append(text)
    if len(targets) > 1:
        details.append("任一项成立即可" if mode == "any" else "各项须同时成立")
    return "，".join(details)


def _row(code, name, group, facts, trace):
    title, mode, targets = BOOK["tests"][name]
    fields = list(targets)
    criterion = (" 或 " if mode == "any" else " 且 ").join(
        _limit(k, target) for k, target in targets.items()
    )
    if gate := group.get("gate"):
        fields.insert(0, gate)
        criterion = FIELDS[gate]["label"] + " 且（" + criterion + "）"
    if not isinstance(trace, dict) or trace.keys() != {"value", "missing"}:
        raise ValueError("规则条件的计算记录不完整。")
    value, missing = trace["value"], trace["missing"]
    if (
        (value is not None and type(value) is not bool)
        or not isinstance(missing, list)
        or not all(isinstance(k, str) and k in fields and facts.get(k) is None for k in missing)
        or missing != sorted(set(missing))
        or bool(missing) != (value is None)
    ):
        raise ValueError("规则条件的缺项与事实不符。")
    state = "unknown" if value is None else "hit" if value else "clear_for_tested_rules"
    explanation = ""
    if missing:
        explanation = "待核实" + "、".join(FIELDS[k]["label"] for k in fields if k in missing)
    elif gate and facts.get(gate) is False:
        explanation = "未满足融合关联前提"
    elif any(facts.get(k) is None for k in fields):
        explanation = "已有一项成立" if value else "必要条件未满足"
        explanation += "，本条其余缺项不影响结果"
    if not (gate and facts.get(gate) is False):
        context = _context(mode, targets, facts)
        explanation = "。".join(filter(None, (explanation, context)))
    return {
        "id": code,
        "title": title,
        "state": state,
        "criterion": criterion,
        "fields": fields,
        "observed": "，".join(actual(k, facts.get(k)) for k in fields),
        "explanation": explanation,
        "missing": missing,
    }


def describe(facts, decision, traces):
    group = lookup(facts)
    scope_unknown = ["scene_item_review"]
    expected = group["rules"] if group else {}
    if not isinstance(traces, dict) or traces.keys() != expected.keys():
        raise ValueError("规则表与计算明细不一致。")
    rows = [_row(code, name, group, facts, traces[code]) for code, name in expected.items()]
    hits = sorted(r["id"] for r in rows if r["state"] == "hit")
    missing = sorted({k for r in rows for k in r["missing"]}) if group else scope_unknown
    if hits != decision["hits"] or missing != decision["missing"]:
        raise ValueError("计算明细与规则结果不一致。")
    title, url = (
        reference(group) if group else (GUIDE_TITLE + " 第二部分 · 请先核对数据项", OFFICIAL)
    )
    questions = [
        dict(field=k, **prompt(k), rules=[r["id"] for r in rows if k in r["missing"]])
        for k in (fields_for(group) if group else scope_unknown)
        if k in missing
    ]
    notes = []
    if group:
        if group["scene"] == "perception":
            notes.append(
                "按第 12 页注 9，位置轨迹、自动驾驶地图、构图等含空间位置坐标的地理信息数据，应已采用国家认定的地理信息保密处理技术完成处理。请地理信息负责人另核技术认定、适用范围与处理证明。"
            )
        if group["scene"] in {"perception", "product_test"}:
            notes.append(
                "像素条件针对车外真实目标。自动检测框需核实目标真实性，未检出或仅检出小框不能代替完整核查。"
            )
        if "linked_person" in fields_for(group):
            notes.append(
                "年度人数仅统计与其他出境信息结合后可识别的自然人。单个 VIN、工单与车辆的表间关联均不能证明可识别个人。"
            )
        if group["scene"] == "other":
            notes.append("其他业务仍须按数据项说明匹配适用条款，不能仅判断是否收到通知。")
        if "training_set" in group["items"]:
            notes.append(
                "驾驶自动化训练及特征数据按配套问答第 27、28 问累计源影像时长和图片张数，不作内容去重。"
            )
    return {
        "edition": BOOK["edition"],
        "scene": group["name"] if group else "场景待核实",
        "item": group["items"][facts["item"]] if group else "数据项待核实",
        "reference": title,
        "url": url,
        "conclusion": NAMES[decision["state"]],
        "rows": rows,
        "questions": questions,
        "notes": notes,
        "limits": LIMITS,
    }


def classification_rows(profile):
    if not profile:
        return
    yield "## 自动分类与本批事实"
    yield ""
    for note in profile["notes"]:
        yield "- " + note
    yield ""
    yield "| 数据类别 | 本批数量 | 识别依据 |"
    yield "| --- | ---: | --- |"
    for item in profile["categories"]:
        yield f"| {item['label']} | {item['count']:,} {item['unit']} | {item['source']} |"
    yield ""


def markdown(basis, *, links=True):
    """All labels, URLs and units come from the packaged catalog, never a file name."""
    yield f"**{basis['scene']} · {basis['item']}**　{basis['conclusion']}"
    yield ""
    title = basis["reference"]
    citation = f"[{title}]({basis['url']})" if links else title
    yield f"依据为{citation}。规则包 `{basis['edition']}`。"
    yield ""
    if basis.get("observations"):
        for item in basis["observations"]:
            value = item["value"]
            text = f"{value:,} 像素" if value is not None else "未检出，不推定为零"
            yield f"- {item.get('method') or '本轮检测'} · {item['label']} · {text}"
        yield ""
    if basis["rows"]:
        yield "| 条件 | 判定依据 | 本次事实 | 结果 |"
        yield "| --- | --- | --- | --- |"
        for r in basis["rows"]:
            detail = "。" + r["explanation"] if r.get("explanation") and not r["missing"] else ""
            yield f"| {r['id']} {r['title']} | {r['criterion']} | {r['observed']} | {NAMES[r['state']]}{detail} |"
        yield ""
    for calc in basis.get("calculations", []):
        yield f"- {calc['label']} · {calc['explanation']}"
    for method in dict.fromkeys(x["method"] for x in basis.get("sources", [])):
        labels = "、".join(s["label"] for s in basis["sources"] if s["method"] == method)
        yield f"- {method} · {labels}"
    for note in basis["notes"]:
        yield "- " + note
    if basis["notes"] or basis.get("sources") or basis.get("calculations"):
        yield ""
    for q in basis["questions"]:
        rules = "、".join(q["rules"]) or "适用范围"
        yield f"- 待补证 · {rules} · {q['owner']} · {q['question']} {q['proof']}。"
    if basis["questions"]:
        yield ""
    for additional in basis.get("additional", []):
        yield from markdown(additional, links=links)
