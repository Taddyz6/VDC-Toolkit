"""Map observed evidence to safe, editable handling choices. Never trust client defaults."""

from ..service.catalog import LABELS as FIELDS
from . import grading
from .errors import FlowError

LABELS = {
    **{k: v for k, v in FIELDS.items() if not k.endswith("_alias")},
    "vin": "车辆识别代号 VIN",
    "owner_name": "姓名",
    "note": "自由文本",
    "latitude": "纬度",
    "longitude": "经度",
    "plain": "一般字段",
    "unknown": "待确定",
    "face": "人脸",
    "media": "影像及附属信息",
}
ACTIONS = {
    "keep": "保留",
    "alias": "一致映射",
    "mask": "替换",
    "clear": "置空",
    "generalize": "泛化",
    "redact": "片段替换",
    "expand": "扩大遮盖",
}
CONFIDENCE = {"high": "高", "medium": "中", "low": "低"}
IDENTIFIERS = {"vin", "vehicle_id", "order_id", "fault_id"}
ORDINARY = {"plain", "model", "version", "fault_code", "elapsed_seconds"}
COORDINATES = {"latitude", "longitude"}
TABLE_LABELS = [k for k in LABELS if k not in ("media", "face", "unknown")]
VISUAL = {"video", "image"}


def labels_for(item):
    if item["kind"] in VISUAL:
        return ["media"] if item["original"] == "media" else ["face", "plate"]
    return TABLE_LABELS


def policy(item, grade):
    label = item["label"]
    if item["kind"] in VISUAL:
        if label == "media":
            return ["clear"]
        return ["expand", "mask"] if grade == "important" else ["mask", "expand"]
    if label == "unknown":
        return ["clear", "mask"]
    actions = ["alias", "mask", "clear"] if label in IDENTIFIERS else ["mask", "clear", "alias"]
    if label in COORDINATES and label == item["original"] and grade != "important":
        actions.insert(0, "generalize")
    if not item.get("restricted"):
        if label == "note" and grade == "personal":
            actions.insert(0, "redact")
        if label in ORDINARY and grade == "normal":
            actions.insert(0, "keep")
        if label == item["original"] == "version":
            actions.insert(1, "generalize")
    return actions


def action_name(item):
    if item["kind"] in VISUAL:
        return {"mask": "实色遮盖", "expand": "扩大遮盖", "clear": "清理附属信息"}[item["action"]]
    return ACTIONS[item["action"]]


def patches(previous, edits):
    """Return a copy so a failed correction cannot invalidate a working version."""
    changes = {k: v.copy() for k, v in previous.items()}
    for index, patch in edits.items():
        if (
            index not in previous
            or not isinstance(patch, dict)
            or set(patch) - {"label", "grade", "action", "boxes"}
        ):
            raise FlowError("标签编号或可修改内容无效。")
        next_patch = changes[index].copy()
        if "label" in patch:
            next_patch.pop("action", None)
            next_patch.pop("grade", None)
        if "grade" in patch:
            next_patch.pop("action", None)
        for key, value in patch.items():
            if value is None:
                next_patch.pop(key, None)
            else:
                next_patch[key] = value
        changes[index] = next_patch
    return changes


def decide(raw, changes, facts, opa, *, edits=None):
    items = []
    for n, source in enumerate(raw):
        row = {**source, "id": str(n), "original": source["label"]}
        patch = changes[row["id"]]
        if "label" in patch:
            if patch["label"] not in labels_for(row):
                raise FlowError("分类不适用于该字段或影像目标。")
            row["label"] = patch["label"]
        if "boxes" in patch:
            from .media import validate_boxes

            if row["original"] != "media":
                raise FlowError("只能为影像补充区域。")
            validate_boxes(patch["boxes"], row["facts"])
            row["boxes"] = patch["boxes"]
        items.append(row)
    report = grading.evaluate(items, facts, opa)
    levels = list(grading.GRADES)
    for row, tag in zip(items, report.pop("tags"), strict=True):
        patch = changes[row["id"]]
        base = tag["grade"]
        requested = patch.get("grade", base)
        if requested not in levels:
            raise FlowError("保护级别无效。")
        allowed = levels[levels.index(base) :]
        # A new fact can make an earlier manual exception unsafe. Invalidate the
        # obsolete override before showing the revised plan, but reject new ones.
        explicit = (edits or {}).get(row["id"], {})
        if requested not in allowed:
            if edits is None or "grade" in explicit:
                raise FlowError("保护级别低于本次计算的建议。")
            requested = base
            patch.pop("grade", None)
        actions = policy(row, requested)
        selected = patch.get("action", actions[0])
        if selected not in actions:
            if edits is None or "action" in explicit:
                raise FlowError("处理方式与该项的识别结果或保护要求冲突。")
            selected = actions[0]
            patch.pop("action", None)
        row.update(
            tag,
            grade=requested,
            floor=base,
            levels=allowed,
            actions=actions,
            action=selected,
            labels=labels_for(row),
            edited=bool(patch),
            overrides=list(patch),
            suggested=actions[0],
            unresolved=row["label"] == "unknown" and "action" not in patch,
        )
    return report, items
