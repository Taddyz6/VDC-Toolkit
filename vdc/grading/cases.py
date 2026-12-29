"""Combine independent, scoped fact sets without blending their thresholds."""

from ..policy import encode_facts, evaluate, rule_hash
from .aggregate import KINDS, MAX_BATCHES, OTHER_MEASURES, derive
from .dictionary import BOOK, FIELDS, fields_for, lookup, reference
from .explain import LIMITS, NAMES, markdown

MAX_CASES = 12


def example():
    """Deliberately incomplete synthetic inputs shared by the worksheet and CLI."""
    return {
        "cases": [
            {
                "scene": "product_test",
                "item": "test_video",
                "facts": {"plate_short_px": 20},
                "evidence": {
                    "domestic_vehicles": {
                        "complete": True,
                        "batches": [{"value": 60000}, {"value": 60000, "overlap": 20000}],
                    },
                    "source_real_hours": {
                        "complete": True,
                        "traced": True,
                        "batches": [{"value": 1200}, {"value": 802}],
                    },
                },
            },
            {
                "scene": "vehicle",
                "item": "pseudonym_vin",
                "facts": {"recoverable": True, "outbound_ytd_people": 1000000},
            },
        ]
    }


def catalog():
    groups = []
    for f in BOOK["families"]:
        title, url = reference(f)
        groups.append(
            {
                "scene": f["scene"],
                "name": f["name"],
                "items": f["items"],
                "fields": fields_for(f),
                "conditions": {code: BOOK["tests"][name][0] for code, name in f["rules"].items()},
                "reference": title,
                "url": url,
            }
        )
    return {
        "edition": BOOK["edition"],
        "families": groups,
        "fields": FIELDS,
        "derivations": KINDS,
        "other_measures": OTHER_MEASURES,
        "max_batches": MAX_BATCHES,
        "max_cases": MAX_CASES,
    }


def prepare(case):
    if not isinstance(case, dict) or case.keys() - {"scene", "item", "facts", "evidence"}:
        raise ValueError("每个场景只接受场景代码、数据项、汇总事实与台账。")
    scope = {k: case.get(k) for k in ("scene", "item")}
    encode_facts(scope)
    group = lookup(scope)
    values = case.get("facts", {})
    evidence = case.get("evidence", {})
    allowed = set(fields_for(group)) if group else set()
    if (
        not isinstance(values, dict)
        or not isinstance(evidence, dict)
        or values.keys() & evidence.keys()
        or (values.keys() | evidence.keys()) - allowed
    ):
        raise ValueError("请先核实场景和数据项。同一条件只能使用适用的直接事实或一份汇总台账。")
    encode_facts(values)
    facts = {**scope, **values}
    calculations = []
    for key, data in evidence.items():
        try:
            value, explanation = derive(key, data)
        except ValueError as exc:
            raise ValueError(f"{FIELDS[key]['label']} · {exc}") from None
        facts[key] = value
        calculations.append(
            {
                "field": key,
                "label": FIELDS[key]["label"],
                "explanation": explanation,
                "confirmed": value is not None,
            }
        )
    encode_facts(facts)
    return facts, calculations


def grade(data, *, opa="opa"):
    entries = data.get("cases") if isinstance(data, dict) else None
    if (
        not isinstance(entries, list)
        or data.keys() != {"cases"}
        or not 1 <= len(entries) <= MAX_CASES
    ):
        raise ValueError(f"请分别提供 1 至 {MAX_CASES} 组场景事实。")
    prepared = []
    for position, entry in enumerate(entries, 1):
        try:
            prepared.append(prepare(entry))
        except ValueError as exc:
            raise ValueError(f"第 {position} 组 · {exc}") from None
    original = rule_hash()
    results = []
    for i, (facts, calculations) in enumerate(prepared, 1):
        result = evaluate(facts, opa=opa, explain=True)
        result["basis"]["calculations"] = calculations
        results.append({"position": i, **result})
    if original != rule_hash():
        raise ValueError("核对期间规则包已更改，请重新核对全部场景。")
    hits = [r["position"] for r in results if r["hits"]]
    pending = [r["position"] for r in results if r["missing"]]
    state = "hit" if hits else "unknown" if pending else "clear_for_tested_rules"
    return {
        "state": state,
        "conclusion": NAMES[state],
        "rule_hash": original,
        "edition": BOOK["edition"],
        "hit_cases": hits,
        "pending_cases": pending,
        "results": results,
        "limits": LIMITS,
    }


def export(summary):
    """An independent worksheet never includes raw uploads or task identifiers."""
    lines = [
        "# 汽车数据分级核对记录",
        "",
        (
            f"**{summary['conclusion']}** · 共 {len(summary['results'])} 组，"
            f"命中 {len(summary['hit_cases'])} 组，仍待补证 {len(summary['pending_cases'])} 组。"
        ),
        "",
        LIMITS,
        "",
        f"规则包 `{summary['edition']}` · SHA-256 `{summary['rule_hash']}`",
        "",
    ]
    if summary["pending_cases"]:
        numbers = "、".join(str(n) for n in summary["pending_cases"])
        lines += [f"第 {numbers} 组仍需补证。已命中的组也可能有其他条件待核实。", ""]
    for result in summary["results"]:
        conclusion = (
            "命中 " + "、".join(result["hits"]) if result["hits"] else result["basis"]["conclusion"]
        )
        lines.extend(
            [f"## 第 {result['position']} 组 · {conclusion}", "", *markdown(result["basis"])]
        )
    return "\n".join(lines)
