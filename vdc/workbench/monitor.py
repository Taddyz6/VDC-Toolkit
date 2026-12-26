"""Compliance-only projections. Never include contributors, identifiers or task links."""

from collections import OrderedDict
from copy import deepcopy
from threading import Lock

from ..grading.alerts import RANK, indicators
from ..grading.cumulative import Batch, summarize
from .history import ELIGIBLE, files_stamp, stamp


def version(groups):
    return {key: stamp(records) for key, records in groups.items()}


def _summary(history, key, grant, records, day):
    scope, scene, exercise = key
    batches, namespaces, failed = history.collect(records)
    if batches:
        data = summarize(batches[:-1], batches[-1], day, exact_seconds=True)
    else:
        data = summarize([], Batch("service" if scene == "service" else "image"), day)
        data["notes"] = []
    rows = data["rows"]
    pending = sum(m["state"] not in ELIGIBLE and m["state"] != "INVALID" for _, m in records)
    if pending:
        data["notes"].append(
            f"{pending} 批原有记录待重新核验，暂不计入数量。请勿据此降低风险判断。"
        )
    if failed > pending:
        data["notes"].append(f"{failed - pending} 批未通过版本或原件核验，汇总不完整。")
    if failed:
        for row in rows.values():
            row["partial"] = True
    if len(namespaces) > 1:
        rows["domestic_vehicles"] = {"total": 0, "partial": True}
        data["notes"].append("采集车清单来自不同密钥范围，无法合并去重。")
    amounts = indicators(rows, grant.limits, grant.near_percent)
    return {
        "scope": scope,
        "name": grant.name,
        "scene": scene,
        "exercise": exercise,
        "departments": len({m["authority"]["department"] for _, m in records}),
        "batches": len(batches),
        "unverified": failed - pending,
        "pending": pending,
        "near_percent": grant.near_percent,
        "notes": data["notes"],
        "rows": amounts,
        "level": max((r["level"] for r in amounts.values()), key=RANK.get),
    }


class Totals:
    """Keep only aggregate projections. Reuse never applies to adoption or approval."""

    def __init__(self):
        self._entries = OrderedDict()
        self._lock = Lock()

    def clear(self):
        with self._lock:
            self._entries.clear()

    def get(self, history, key, grant, records, day):
        digest = files_stamp(records)
        version = (day, digest, grant.name, grant.near_percent, grant.limits.copy())
        with self._lock:
            old = self._entries.get(key)
            if digest and old and old[0] == version:
                self._entries.move_to_end(key)
                return deepcopy(old[1])
        item = _summary(history, key, grant, records, day)
        if digest and not item["unverified"] and files_stamp(records) == digest:
            with self._lock:
                self._entries[key] = (version, deepcopy(item))
                self._entries.move_to_end(key)
                if len(self._entries) > 64:
                    self._entries.popitem(last=False)
        return item


def overview(history, grants, grouped, day, cache):
    normal = dict.fromkeys(("reached", "near", "review"), 0)
    demo = normal.copy()
    items = []
    for key, records in sorted(grouped.items()):
        summary = cache.get(history, key, grants[key[0]], records, day)
        items.append(summary)
        counts = demo if summary["exercise"] else normal
        for row in summary["rows"].values():
            if row["level"] in counts:
                counts[row["level"]] += 1
    items.sort(key=lambda x: (x["exercise"], -RANK[x["level"]]))
    return {
        "as_of": day.isoformat(),
        "scopes": [{"id": key, "name": g.name} for key, g in grants.items()],
        "groups": items,
        "counts": normal,
        "demo_counts": demo,
    }
