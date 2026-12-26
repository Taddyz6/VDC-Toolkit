"""Internal Markdown for scale reviews, built from typed facts, never from free text."""

import re
from collections import Counter
from datetime import datetime
from math import isfinite

from .. import __version__
from ..grading.alerts import LABELS
from ..grading.cumulative import CHINA
from ..grading.dictionary import FIELDS
from ..service.redact import residuals
from . import scale_review as review
from .records import SCALE_KEY, Conflict

MAX_BYTES = 8 * 1024 * 1024

SCENES = {
    "service": "售后工单",
    "product_test": "研发设计 · 产品测试",
    "perception": "联网运行 · 车路感知",
}
STATES = {
    review.REVIEW: "待复核",
    review.WAIT: "等待补充材料",
    review.READY: "待复核补件",
    review.CLOSED: "已处理",
    review.ENDED: "已结束",
}
DECISIONS = {"verified": "已核实并处置", "dismissed": "核实后排除"}
EVENTS = {
    "triggered": "生成预警",
    "escalated": "新增达线条件",
    "request": "发起补件",
    "withdraw": "撤回补件要求",
    "material": "补充材料",
    "opinion": "记录复核意见",
    "resolve": "完成复核",
    "ended": "本轮结束",
}
ENDINGS = {
    "below": "累计规模已核实回落",
    "period": "年度统计期间结束",
    "removed": "已无参与统计的批次",
}


def local(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise Conflict("预警时间缺少时区，暂时无法核对。")
    return stamp.astimezone(CHINA).isoformat(timespec="milliseconds")


def _time(value):
    return local(value)[:19].replace("T", " ")


def unit(metric):
    return "台" if metric == "vehicles" else FIELDS[metric]["unit"]


def _quantity(value, metric):
    if value is None:
        return "待核实"
    if type(value) not in (float, int) or not isfinite(value) or value < 0:
        raise Conflict("预警规模记录不完整。")
    suffix = unit(metric)
    if suffix == "小时" and 0 < value < 1 / 60:
        value *= 3600
        suffix = "秒"
    if type(value) is float:
        number = f"{value:,.9f}".rstrip("0").rstrip(".")
        if value and number == "0":
            return "不足 0.000000001 " + suffix
    else:
        number = f"{value:,d}"
    return number + " " + suffix


def directory_code(identifier):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,31}", identifier):
        raise Conflict("授权范围代号异常。")
    if residuals(identifier, {}) or re.search(r"[0-9]{7}", identifier):
        return "代号已隐藏"
    return f"`{identifier}`"


def basis(sample, metric):
    if sample is None:
        return "此轮统计已结束"
    row = sample["row"]
    parts = []
    for k in ("internal", "rule"):
        line = row[k]
        if not line:
            continue
        name = "内部管理线"
        if k == "rule":
            code = line["code"]
            if not re.fullmatch("[A-Z][A-Z0-9]{0,7}", code):
                raise Conflict("规则标识异常，请核对本机台账。")
            name = code + " 规模条件"
        status = "已达" if k in sample["lines"] else "待核实" if row["uncertain"] else "未达"
        parts.append(name + " " + _quantity(line["limit"], metric) + "（" + status + "）")
    if row["unique"] is not None:
        parts.append("按上传总量预警，唯一内容 " + _quantity(row["unique"], metric))
    if row["uncertain"]:
        parts.append("依据待核实")
    gaps = sample["unverified"] + sample["pending"]
    if gaps:
        parts.append(f"另有 {gaps:d} 批待核验")
    date = datetime.strptime(sample["as_of"], "%Y-%m-%d").date()
    return (
        f"截至 {date}，涉及 {sample['departments']:d} 个部门、{sample['batches']:d} 批已核验记录，累计 "
        + _quantity(row["value"], metric)
        + "。"
        + "，".join(parts)
    )


def _event(e, actor, metric):
    event = e["event"]
    role = "系统" if not e["actor"] else "预警经办人" if e["actor"] == actor else "补件联系人"
    text = EVENTS[event]
    if event == "resolve":
        text += (
            " · "
            + DECISIONS[e["decision"]]
            + "，已记录复核意见。处置时的统计口径 · "
            + basis(e["basis"], metric)
        )
    elif event == "ended":
        text += " · " + ENDINGS[e["reason"]]
    elif event == "material":
        text += " · " + ("含文本附件" if "file" in e else "材料说明")
    elif event == "escalated":
        text += " · " + basis(e["basis"], metric)
    return f"| {_time(e['at'])} | {role} | {text} |"


def _section(case, actor, i):
    if not SCALE_KEY.fullmatch(case["id"]):
        raise Conflict("预警单编号异常。")
    metric = case["metric"]
    events = case["events"]
    state = case["state"]
    resolved = [e for e in events if e["event"] == "resolve"]
    if state == review.CLOSED:
        result = DECISIONS[resolved[-1]["decision"]] + " · " + _time(resolved[-1]["at"])
    elif state == review.ENDED:
        result = "本轮自动结束，未作人工处置"
    else:
        result = "本轮未办结"
    if state != review.CLOSED and resolved:
        result += "。此前曾作处置，详见下方历史记录"
    yield f"## {i}. {LABELS[metric]} · {STATES[state]}"
    yield ""
    yield (
        f"- 预警单 `{case['id']}` · 记录版本 {case['seq']:d} · 授权范围 {directory_code(case['scope'])} · "
        + SCENES[case["scene"]]
    )
    yield "- 首次触发 · " + _time(case["created"])
    yield "- 触发依据 · " + basis(case["trigger"], metric) + "。"
    if case["current"] != case["trigger"]:
        yield "- 最近统计 · " + basis(case["current"], metric) + "。"
    if not case["live"] and state == review.CLOSED:
        result += "。此轮统计已结束"
    yield "- 处置结果 · " + result + "。"
    counts = Counter(e["event"] for e in events)
    yield (
        f"- 发起补件 {counts['request']} 次，撤回 {counts['withdraw']} 次，"
        f"补充材料 {counts['material']} 次，记录复核意见 {counts['opinion'] + counts['resolve']} 条。"
    )
    yield ""
    yield "| 时间（北京时间） | 角色 | 复核记录 |"
    yield "| --- | --- | --- |"
    for event in events:
        yield _event(event, actor, metric)
    yield ""


def _selection(query):
    if not query:
        return "单张预警单"
    start, end = query["start"], query["end"]
    field = "首次触发日期" if query["by"] == "created" else "最近处置日期"
    if start and end:
        window = f"{start} 至 {end}" if start != end else start
    elif start or end:
        window = f"自 {start} 起" if start else f"截至 {end}"
    else:
        window = "不限" if query["by"] == "created" else "不限，仅含有处置记录的预警单"
    scope = directory_code(query["scope"]) if query["scope"] else "本人经办的全部范围"
    return " · ".join(
        [
            scope,
            SCENES.get(query["scene"], "全部场景"),
            STATES.get(query["state"], "全部状态"),
            f"{field}（{window}）",
        ]
    )


def render(cases, actor, report_id, at, query):
    sections = []
    counts = Counter()
    batch = None
    size = 0
    for i, case in enumerate(cases, 1):
        if batch is not None and batch != case["exercise"]:
            raise Conflict("不同批次类型不能合并生成报告。")
        batch = case["exercise"]
        part = "\n".join(_section(case, actor, i))
        size += len(part.encode("utf-8"))
        if size > MAX_BYTES:
            raise Conflict("本次报告过大，请缩小日期或授权范围后再导出。")
        sections.append(part)
        counts[case["state"]] += 1
    if not sections:
        raise Conflict("没有可导出的预警记录。")
    label = "演练批次" if batch else "正式批次"
    body = "\n".join(
        [
            "# 规模预警复核报告 · " + label,
            "",
            f"报告 `{report_id}` · 生成于 {_time(at)}（北京时间） · VDC Toolkit {__version__}",
            "",
            "**仅限内部审计。** 报告记录生成时的预警状态。达线仅说明规模条件，处置结果不能替代单笔审批、分级或出境判定。",
            "",
            "## 核查范围",
            "",
            _selection(query) + "。",
            "",
            f"共 {len(sections)} 张预警单。"
            + "，".join(f"{name} {counts[k]} 张" for k, name in STATES.items() if counts[k])
            + "。",
            "",
            (
                "记录按预警单计数。意见、补件正文、附件、经办账号与来源任务信息仅限授权人员在本机核对。"
                "下方记录按发生顺序列出，后续变化不会更新已导出的文件。"
            ),
            "",
            *sections,
        ]
    )
    if len(body.encode("utf-8")) > MAX_BYTES:
        raise Conflict("本次报告过大，请缩小日期或授权范围后再导出。")
    return body
