"""Compare matching immutable snapshots without treating reruns as new releases."""

from collections import Counter


def compatible(left, right):
    return (
        left["digest"] == right["digest"]
        and left["input_digest"] == right["input_digest"]
        and left["version"]["metric_version"] == right["version"]["metric_version"]
        and left["speed"]["unit"] == right["speed"]["unit"]
        and left["metrics"].keys() == right["metrics"].keys()
    )


def changes(left, right):
    if not compatible(left, right):
        raise ValueError("两次评测的样本、生成素材或指标口径不同，不能直接对比。")
    a = {x["key"]: x for x in left["failures"]}
    b = {x["key"]: x for x in right["failures"]}
    return {
        "fixed": a.keys() - b.keys(),
        "new": b.keys() - a.keys(),
        "persistent": a.keys() & b.keys(),
    }


def _overmask_points(left, right):
    # Optional diagnostics do not invalidate a previous score. Absence of
    # the breakdown on an older snapshot is different from zero extra text.
    a = left["details"].get("overmask", {})
    b = right["details"].get("overmask", {})

    def points(key, total):
        if not a.get(total) or not b.get(total):
            return None
        return round(100 * (b[key] / b[total] - a[key] / a[total]), 5)

    return {"rows": points("affected", "rows"), "characters": points("characters", "background")}


def compare(left, right):
    delta = changes(left, right)
    lv, rv = left["version"], right["version"]

    def identity(k):
        return lv.get(k) != rv.get(k)

    changed = any(identity(k) for k in ("source", "toolkit", "policy")) or left["details"].get(
        "models"
    ) != right["details"].get("models")
    options = identity("profile") or identity("profile_name")
    mode = (
        ("版本与策略变化" if options else "版本变化")
        if changed
        else ("策略变化" if options else "同版本复跑")
    )
    rate = {}
    for key, metric in left["metrics"].items():
        other = right["metrics"][key]
        if not metric["total"] or not other["total"]:
            rate[key] = None
        else:
            rate[key] = round(
                100 * (other["count"] / other["total"] - metric["count"] / metric["total"]), 5
            )
    return {
        "differences": {k: len(v) for k, v in delta.items()},
        "mode": mode,
        "points": rate,
        "overmask_points": _overmask_points(left, right),
        "environment_changed": any(
            identity(k) for k in ("system", "arch", "logical_cpus", "python")
        )
        or any(left["details"].get(k) != right["details"].get(k) for k in ("opencv", "threads")),
    }


def failures(result, *, base=None, group="all", reason="", query="", label="", page=1):
    if (
        group not in ("all", "fixed", "new", "persistent")
        or (not base and group != "all")
        or not all(isinstance(v, str) and len(v) <= 48 for v in (reason, query, label))
        or type(page) is not int
        or not 1 <= page <= 5000
    ):
        raise ValueError("请核对失败样本的筛选条件。")
    diff = changes(base, result) if base else {}
    keys = None if group == "all" else diff[group]
    rows = base["failures"] if group == "fixed" else result["failures"]
    rows = [r for r in rows if keys is None or r["key"] in keys]
    labels = sorted({label for r in rows for label in r.get("labels", ())})
    reasons = Counter(r["reason"] for r in rows)
    selected = [
        r
        for r in rows
        if (not reason or r["reason"] == reason or (reason == "含误遮字符" and "overmasked" in r))
        and (not label or label in r.get("labels", ()))
        and query.strip().upper() in r["key"]
    ]
    first = (page - 1) * 12
    prior = {x["key"]: x for x in base["failures"]} if base else {}
    items = []
    for row in selected[first : first + 12]:
        change = next((k for k, v in diff.items() if row["key"] in v), None)
        item = {**row, "change": change}
        if change == "persistent":
            item["previous"] = prior[row["key"]]["actual"]
        items.append(item)
    return {
        "items": items,
        "total": len(selected),
        "page": page,
        "size": 12,
        "reasons": dict(reasons),
        "overmask_count": sum("overmasked" in r for r in rows),
        "labels": labels,
    }
