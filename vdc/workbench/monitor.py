"""Scope totals and a separate, server-only set of per-metric version tags."""

from collections import OrderedDict
from copy import deepcopy
from threading import Lock

from ..grading.alerts import RANK, indicators
from ..grading.cumulative import Batch, measured_fields, summarize
from .history import ELIGIBLE, files_stamp, stamp
from .task_scale import identity


def version(groups):
    return {key: stamp(records) for key, records in groups.items()}


def _summary(history, key, grant, records, day):
    scope, scene, exercise = key
    accepted = []
    batches, namespaces, failed = history.collect(records, accepted=accepted)
    contributors = {}
    for meta, batch in accepted:
        # An earlier archive may count towards a later warning without acquiring
        # a new forward link in its frozen internal report.
        ref = (*identity(meta), meta["state"] == "ARCHIVED")
        for field in measured_fields(batch, day, fleet_comparable=len(namespaces) <= 1):
            contributors.setdefault(field, []).append(ref)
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
    }, {key: tuple(refs) for key, refs in contributors.items()}


class Totals:
    """Cache totals and opaque version tags, never subjects or task metadata."""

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
                return deepcopy(old[1]), old[2]
        item, members = _summary(history, key, grant, records, day)
        if digest and not item["unverified"] and files_stamp(records) == digest:
            with self._lock:
                self._entries[key] = (version, deepcopy(item), members)
                self._entries.move_to_end(key)
                if len(self._entries) > 64:
                    self._entries.popitem(last=False)
        return item, members


def overview(history, grants, grouped, day, cache, *, participants=None):
    normal = dict.fromkeys(("reached", "near", "review"), 0)
    demo = normal.copy()
    items = []
    for key, records in sorted(grouped.items()):
        summary, members = cache.get(history, key, grants[key[0]], records, day)
        if participants is not None:
            participants[key] = members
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
