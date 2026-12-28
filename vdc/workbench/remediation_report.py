"""Opt-in, dated supplement to a verified, unchanged internal task report.

Never print free text, attachment data, the impact token or inferred categories.
The same allowlist is used for both assignees, independently of scale access.
"""

import re
from collections import Counter

from ..files import sha
from . import scale_report
from .access import Denied
from .records import Conflict, now
from .task_remediation import CATEGORIES, LABELS

DIGEST = re.compile(r"[0-9a-f]{64}")


def _time(value):
    # Parse stored times before writing any part of them into Markdown.
    return scale_report.local(value)[:23].replace("T", " ")


def _row(entry, counts):
    kind = entry["kind"]
    counts[kind] += 1
    if kind == "submit":
        method = "仅说明"
        if "file" in entry:
            method = "说明和文本附件" if entry.get("comment") else "仅文本附件"
        action = "提交材料" if counts[kind] == 1 else "重新提交材料"
        return action, f"第 {counts[kind]} 次提交 · {method}"
    if kind == "accept":
        return "验收通过", "合规复核人已确认"
    value = CATEGORIES[kind][entry["category"]] if "category" in entry else "未标注类别"
    if kind == "issue":
        return ("下达要求" if counts[kind] == 1 else "追加要求"), value
    return "退回补正", value


def _lines(work, when, base, *, restricted):
    cycles = work["cycles"]
    yield "## 历次整改跟进"
    yield ""
    summary = f"**当前状态 · {LABELS[work['state']]}**　共 {len(cycles)} 轮整改"
    if len(cycles) > 1:
        done = sum(c["state"] == "accepted" for c in cycles)
        total = Counter(e["kind"] for c in cycles for e in c["events"])
        summary += (
            f"，其中已验收 {done} 轮，累计提交 {total['submit']} 次，退回 {total['return']} 次"
        )
    yield f"{summary}。导出时点为 {_time(when)}（北京时间）。"
    yield ""
    yield "上文为原归档报告。下列记录按本任务版本逐轮列示，同轮合并的整改只计一次。原审批及归档结论保持不变。"
    yield ""
    source = "原归档报告（含受限预警附录）" if restricted else "原归档报告"
    yield f"{source} SHA-256 `{sha(base.encode())}`"
    yield ""
    yield "要求和退回原因只列复核人明确选择的类别。材料仅列提交形式。原文、附件和内部意见仅在任务中按权限查看。"
    yield ""
    for num, cycle in enumerate(cycles, 1):
        entries = cycle["events"]
        totals = Counter(e["kind"] for e in entries)
        yield f"### 第 {num} 轮整改 · {LABELS[cycle['state']]}"
        yield ""
        if cycle["state"] == "draft":
            yield "旧版复核选择了另行整改，尚未单独下达要求。"
            yield ""
            continue
        yield f"下达及追加要求 {totals['issue']} 次，提交 {totals['submit']} 次，退回 {totals['return']} 次。"
        yield ""
        yield "| 顺序 | 办理时间（北京时间） | 办理事项 | 类别、材料形式或结果 |"
        yield "| ---: | --- | --- | --- |"
        counts = Counter()
        for index, event in enumerate(entries, 1):
            action, result = _row(event, counts)
            yield f"| {index} | {_time(event['at'])} | {action} | {result} |"
        yield ""


def supplement(report, impact, token, *, restricted):
    if not impact or not (work := impact.get("remediation")):
        raise Denied
    if token != impact["token"]:
        raise Conflict("整改记录已更新，请重新打开任务并核对各轮记录后导出。")
    stamp = now()
    base = report["markdown"]
    markdown = base + "\n" + "\n".join(_lines(work, stamp, base, restricted=restricted))
    raw = markdown.encode("utf-8")
    if len(raw) > scale_report.MAX_BYTES:
        raise Conflict("附带整改进展的报告过大。可单独下载原归档报告。")
    when = re.sub(r"[^0-9]", "", _time(stamp))
    filename = report["filename"].removesuffix(".md") + f"-remediation-{when}.md"
    receipt = {
        "at": stamp,
        "cycle": len(work["cycles"]),
        "state": work["state"],
        "sha256": sha(raw),
    }
    return {"filename": filename, "markdown": markdown}, receipt


def private_receipts(data, who):
    """Strip private receipt fields from shared events even after a grant change."""
    data.pop("remediation_reports", None)
    visible = (data.get("impact") or {}).get("remediation")
    scale = (data.get("scale_review") or {}).get("items")
    records = []
    for event in data["events"]:
        proof = event.pop("remediation_export", None)
        if (
            not visible
            or not isinstance(proof, dict)
            or event["event"] != "report"
            or event.get("actor") != who["id"]
            or event.get("revision") != data["revision"]
            or event.get("generation") != data["generation"]
            or ("restricted" in event and (event["restricted"] is not True or not scale))
        ):
            continue
        # Keep the projection independent of any new internal fields in the log.
        try:
            if (
                not DIGEST.fullmatch(proof["sha256"])
                or proof["state"] not in LABELS
                or type(proof["cycle"]) is not int
                or not 1 <= proof["cycle"] <= len(visible["cycles"])
            ):
                continue
            records.append(
                {
                    "at": scale_report.local(proof["at"]),
                    "sha256": proof["sha256"],
                    "cycle": proof["cycle"],
                    "state": proof["state"],
                    "restricted": event.get("restricted") is True,
                }
            )
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    if records:
        data["remediation_reports"] = records[::-1]
