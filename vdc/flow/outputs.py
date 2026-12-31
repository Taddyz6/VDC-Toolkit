"""Result files contain processing labels and counts. Never write sample values or aliases here."""

import csv
import io
from collections import Counter

from .grading import GRADES, SCENES
from .selection import CONFIDENCE, LABELS, VISUAL, action_name


def clean(value):
    value = str(value).replace("\r", " ").replace("\n", " ")
    if value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def tags_csv(items, report):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "文件序号",
            "类型",
            "位置",
            "数量",
            "原识别",
            "最终标签",
            "数据类别",
            "属性",
            "分级研判",
            "保护建议",
            "采用级别",
            "处理方式",
            "可信度",
            "人工修改",
            "扫描依据",
            "分级依据",
            "场景",
            "人工补框数",
        ]
    )
    for row in items:
        writer.writerow(
            map(
                clean,
                [
                    row["file"],
                    row["kind"],
                    row["name"],
                    row["count"],
                    LABELS[row["original"]],
                    LABELS[row["label"]],
                    row["category"],
                    row["attribute"],
                    row["classification"],
                    GRADES[row["floor"]],
                    GRADES[row["grade"]],
                    action_name(row),
                    CONFIDENCE[row["confidence"]],
                    "是" if row["edited"] else "否",
                    row["reason"],
                    row["basis"],
                    SCENES[report["scene"]],
                    len(row.get("boxes", [])),
                ],
            )
        )
    return buf.getvalue().encode("utf-8-sig")


def results(items, report, files):
    counts = Counter(action_name(row) for row in items)
    changes = sum(row["edited"] for row in items)
    boxes = sum(len(row.get("boxes", [])) for row in items)
    lines = [
        "# 汽车数据脱敏摘要",
        "",
        f"已处理 {len(files)} 个文件，共 {len(items)} 个处理项，人工调整 {changes} 项，补遮 {boxes} 个区域。",
        "",
        f"业务场景为{SCENES[report['scene']]}。分级研判为{report['classification']}。",
        "",
        report["summary"],
        "",
        "## 脱敏副本",
        "",
    ]
    for i, entry in enumerate(files, 1):
        lines.append(
            f"- 文件 {i:02d} · {entry['kind'].upper()} → {entry['output']}，共 {entry['items']} 项"
        )
    lines += ["", "## 处理方式", "", "按字段、文本类别或影像通道分组计数。", ""]
    lines.extend(f"- {key} {count} 项" for key, count in counts.items())
    facts = []
    missing = []
    for q in report["questions"]:
        if q["value"] is None or q["key"] in report["missing"]:
            missing.append(q["label"])
        else:
            value = q["value"]
            if type(value) is bool:
                value = "是" if value else "否"
            facts.append(f"- {q['label']} · {q.get('options', {}).get(str(value), value)}")
    if facts:
        lines += ["", "## 判定条件", "", *facts]
    if missing:
        lines += ["", "## 待核实的条件", "", *(f"- {k}" for k in missing)]
    notes = ["请核对副本是否有漏遮或误遮。本次处理不能证明匿名化或满足对外提供条件。"]
    if "alias" in (r["action"] for r in items):
        notes.append("同批同类标识使用一致代号，仍可能通过关联识别个人。")
    if any(row["kind"] in VISUAL for row in items):
        notes.append(
            "影像目标按帧计次，不代表人数或车辆数。文字、地理信息等未自动检测的目标请人工检查。"
        )
    if any(row["label"] == "unknown" for row in items):
        notes.append("有未定类别的字段已按人工指定的保护方式处理。")
    lines += ["", "## 注意事项", "", *(f"- {n}" for n in notes), ""]
    return {
        "counts": dict(counts),
        "edited": changes,
        "boxes": boxes,
        "notes": notes,
        "text": "\n".join(lines),
    }


def excerpt(path):
    """Small, local, output-only excerpt. The client renders it as a text node."""
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            rows = book.worksheets[0].iter_rows(max_row=8, max_col=12, values_only=True)
            return "\n".join(
                "  ".join("" if v is None else str(v)[:120] for v in row).rstrip() for row in rows
            ).strip()[:2500]
        finally:
            book.close()
    with path.open(encoding="utf-8-sig") as handle:
        return "".join(handle.read(2500).splitlines(keepends=True)[:12])
