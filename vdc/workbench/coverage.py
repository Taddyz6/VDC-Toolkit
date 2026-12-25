"""Per-reviewer preview receipts. Loading a window is not a human sign-off."""

from .records import Conflict

POLICY = "all-preview-windows-v1"
STEPS = {"BUSINESS", "COMPLIANCE"}
UNITS = {"service": "rows", "image": "images", "video": "frames"}


def _sizes(meta):
    # Match the verified candidate, not the upload. Unreferenced vehicles never
    # reach the candidate. A table with zero faults has nothing to load.
    p = meta["plan"]
    if meta["kind"] == "service":
        return {
            "orders": p["counts"]["orders"],
            "vehicles": p["linked"],
            "faults": p["counts"]["faults"],
        }
    return {a["id"]: a["frames"] for a in p["assets"]}


def _binding(meta, actor):
    if meta["state"] not in STEPS or meta["handlers"][meta["state"].lower()] != actor:
        raise Conflict("仅当前指定复核人可记录本轮进度。")
    return {
        "actor": actor,
        "step": meta["state"],
        "generation": meta["generation"],
        "revision": meta["revision"],
    }


def _windows(meta, actor):
    saved = meta.get("read_windows") or {}
    if saved.get("binding") != _binding(meta, actor):
        return {}
    data = saved["ranges"]
    sizes = _sizes(meta)
    if not isinstance(data, dict) or data.keys() - sizes.keys():
        raise Conflict("预览记录与当前副本不符。")
    for key, spans in data.items():
        stop = -1
        for start, end in spans:
            if not (type(start) is int and type(end) is int and stop < start < end <= sizes[key]):
                raise Conflict("预览范围与当前副本不符。")
            stop = end
    return data


def _summary(meta, ranges):
    resources = []
    next_window = None
    field = "table" if meta["kind"] == "service" else "asset"
    for key, size in _sizes(meta).items():
        spans = ranges.get(key, [])
        loaded = sum(end - start for start, end in spans)
        resources.append({"key": key, "loaded": loaded, "total": size})
        if loaded < size and next_window is None:
            first_gap = spans[0][1] if spans and spans[0][0] == 0 else 0
            next_window = {field: key, "start": first_gap}
    total = sum(r["total"] for r in resources)
    return {
        "unit": UNITS[meta["kind"]],
        "loaded": sum(r["loaded"] for r in resources),
        "total": total,
        "resources": resources,
        "complete": next_window is None and total > 0,
        "next": next_window,
    }


def progress(meta, actor):
    return _summary(meta, _windows(meta, actor))


def record(meta, actor, key, result):
    """Union half-open intervals from successful, verified server responses only."""
    size = _sizes(meta)[key]
    start = result["start"]
    count = len(result["rows"] if meta["kind"] == "service" else result["frames"])
    end = start + count
    if (
        result["revision"] != meta["revision"]
        or result["total"] != size
        or not 0 <= start <= end <= size
        or (not count and size)
        or (
            "frames" in result and [f["index"] for f in result["frames"]] != list(range(start, end))
        )
    ):
        raise Conflict("实际载入范围与当前版本不符。")
    ranges = _windows(meta, actor).copy()
    if count:
        merged = []
        for lo, hi in sorted([*ranges.get(key, []), [start, end]]):
            if merged and lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        ranges[key] = merged
    return {"binding": _binding(meta, actor), "ranges": ranges}, _summary(meta, ranges)


def check_location(meta, actor, location):
    field = "table" if meta["kind"] == "service" else "asset"
    if (
        not isinstance(location, dict)
        or location.keys() != {field, "index"}
        or not isinstance(location[field], str)
        or type(location["index"]) is not int
        or not any(
            lo <= location["index"] < hi
            for lo, hi in _windows(meta, actor).get(location[field], ())
        )
    ):
        raise ValueError("退回位置须在本人本轮已载入的行或画面内。")


def check_receipt(meta, event, checks):
    """Keep historical reviews readable. Never promote old 'opened' flags to full coverage."""
    recorded = event.get("coverage")
    if event["decision"] != "approve":
        return
    if recorded is None and "preview_policy" not in meta["plan"]:
        return
    sizes = _sizes(meta)
    full = {key: [[0, size]] for key, size in sizes.items() if size}
    if (
        not full
        or recorded != _summary(meta, full)
        or event.get("checks") != checks
        or set(event.get("opened", ())) != full.keys()
    ):
        raise ValueError("复核记录缺少本版完整的预览范围或核查项。")
