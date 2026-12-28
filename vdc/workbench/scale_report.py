"""Internal Markdown for scale reviews, built from typed facts, never from free text."""

import re
from collections import Counter
from datetime import datetime
from itertools import pairwise
from math import isfinite

from .. import __version__
from ..grading.alerts import LABELS
from ..grading.cumulative import CHINA, MEDIA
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
    "reopened": "再次发起复核",
    "request": "发起补件",
    "withdraw": "撤回补件要求",
    "material": "补充材料",
    "opinion": "记录复核意见",
    "resolve": "完成复核",
    "ended": "本轮结束",
}
RECHECKS = {
    "increase": "累计规模增加",
    "decrease": "累计规模减少后仍达线",
    "restored": "恢复可核验的达线统计",
    "line": "新增达线条件",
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
    elif "recheck" in e:
        check = e["recheck"]
        text = (
            "再次发起复核 · "
            + RECHECKS[check["cause"]]
            + "。上次处置 "
            + _quantity(check["previous"], metric)
            + "，重开时 "
            + _quantity(e["basis"]["row"]["value"], metric)
            + "。"
            + basis(e["basis"], metric)
        )
    elif event == "escalated":
        text += " · " + basis(e["basis"], metric)
    return f"| {_time(e['at'])} | {role} | {text} |"


def _signed(value, metric):
    if value is None:
        return "待核实"
    sign = "+" if value > 0 else "−" if value < 0 else ""
    return sign + _quantity(abs(value), metric)


def _table(*cells):
    return "| " + " | ".join(cells) + " |"


def _head(*labels):
    yield _table(*labels)
    yield _table(*("---" for _ in labels))


def _status(point):
    if point["coverage"] == "legacy":
        return "未留存批次凭据"
    if point["totals"] is None:
        return "无可核对批次"
    return "部分可核对" if point["coverage"] == "limited" else "已核对"


def _timeline(data, media):
    points, metric = data["points"], data["metric"]
    yield "### 统计时点对比"
    yield ""
    resolved = any(p["event"] == "resolve" for p in points)
    if data["live"]:
        summary = "当前较触发时 " + _signed(data["from_trigger"], metric)
        if resolved:
            summary += "，较最近处置时 " + _signed(data["from_resolution"], metric)
        yield summary + "。"
    else:
        yield "本轮已结束，不再计算当前值。关闭前留有回落依据的，另列结束时数据。"
    if not resolved:
        yield "尚无人工处置记录。"
    yield ""
    yield from _head(
        "时点",
        "统计日",
        "范围累计",
        "较上一时点",
        "可核对批次",
        "可见上传量" if media else "批内去重数之和",
        *(["批内同内容"] if media else []),
        "跨批重复",
        "内容去重参考值" if media else "可见去重小计",
        "批次核对",
    )
    for n, p in enumerate(points):
        totals = p["totals"]
        yield _table(
            p["label"],
            p["as_of"],
            _quantity(p["amount"], metric),
            _signed(p["delta"], metric) if n else "—",
            str(p["count"]) if totals else "—",
            *(
                _quantity(totals[k], metric) if totals else "—"
                for k in (
                    ("quantity", "within", "overlap", "unique")
                    if media
                    else ("quantity", "overlap", "unique")
                )
            ),
            _status(p) + ("，依据待核实" if p["uncertain"] else ""),
        )
    yield ""
    if any(p["coverage"] != "complete" for p in points):
        yield "部分时点缺少可核对的批次。仅在可见批次之间去重，不能据此解释整个授权范围的变化。未展示不代表退出统计。"
        yield ""
    if any(p["uncertain"] for p in points):
        yield "范围差额按当时记录的数值计算。标为待核实的依据仍需复核，缺失数值不按零计。"
        yield ""


def _effects(data, media):
    points, metric = data["points"], data["metric"]
    if len(points) < 2:
        return
    yield "### 批次变化与累计影响"
    yield ""
    if media:
        yield "影像按上传量预警。字节相同可能是重传或独立采集，内容去重仅供核对，不冲减预警值。"
    else:
        yield "按相邻时点可见批次的并集核算。仅新出现或不再出现的标识改变小计，多批涉及同一标识时只计一次。"
    yield ""
    if any(p["changes"] for p in points):
        headers = ["时段", "批次代号", "变化", "跨批重复（前 → 后）"]
        headers.extend(("上传量影响", "唯一内容影响") if media else ("可见去重小计影响",))
        yield from _head(*headers)
    notes = []
    for before, after in pairwise(points):
        period = before["label"] + " → " + after["label"]
        if not after["comparable"]:
            notes.append("- " + period + " · 缺少可比明细，无法核对批次变化。")
        elif not after["changes"]:
            notes.append("- " + period + " · 可核对批次及重复量未变。")
        for change in after["changes"]:
            kind = {"in": "纳入统计", "out": "退出统计", "overlap": "重复量变化"}[change["kind"]]
            repeated = " → ".join(
                _quantity(change[k], metric) if change[k] is not None else "—"
                for k in ("before", "after")
            )
            values = [_signed(change["impact"], metric)]
            if media:
                values.append(_signed(change.get("content", 0), metric))
            yield _table(period, change["ref"], kind, repeated, *values)
    yield ""
    if notes:
        yield from notes
        yield ""


def _ledger(data, media):
    metric = data["metric"]
    if not data["sources"]:
        return
    yield "### 批次来源与去重明细"
    yield ""
    yield "批次代号仅对应本预警中的一个任务版本，可在预警详情核对。按任务创建顺序分摊新增量，分摊变化不等于累计规模变化。"
    yield ""
    yield from _head("批次代号", "版本", "本批统计依据")
    for ref, src in data["sources"].items():
        yield _table(ref, f"V{src['generation']:d}", src["basis"])
    yield ""
    for ledger in data["ledgers"]:
        yield "**" + "、".join(ledger["labels"]) + "**"
        yield ""
        headers = ["批次代号", "本批上传" if media else "本批去重后"]
        keys = ["quantity"]
        if media:
            headers.append("批内同内容")
            keys.append("within")
        headers += [
            "跨批重复",
            "新增内容" if media else "去重新增",
            "内容去重累计" if media else "去重累计",
        ]
        keys += ["overlap", "added", "cumulative"]
        yield from _head(*headers)
        for row in ledger["entries"]:
            yield _table(row["ref"], *(_quantity(row[k], metric) for k in keys))
        yield ""


def _impacts(comparison):
    if "impacts" not in comparison:
        return
    yield "### 历史任务影响"
    yield ""
    rows = comparison["impacts"]
    if not rows:
        yield "当前没有可核对的历史任务影响记录。权限、任务版本或历史凭据受限时，不据此认定其他任务未受影响。"
        yield ""
        return
    counts = comparison["impact_counts"]
    yield (
        f"可核对的历史任务共 {counts['total']} 个版本。按各版本最近一次受影响时的阶段去重，"
        f"已审批 {counts['approved']} 个，已归档 {counts['archived']} 个。"
    )
    yield ""
    yield (
        f"待复核 {counts['review']} 个，待补件 {counts['material']} 个，"
        f"补件待复核 {counts['ready']} 个，已办结 {counts['done']} 个。"
    )
    yield ""
    yield "仅列本人有权核对的批次，处理进度以本次导出为准。后续复核不改写原审批或归档报告。"
    yield ""
    yield from _head("重开时点", "批次代号", "当时阶段", "判定依据", "复核进度或结论", "整改进度")
    for row in rows:
        status = row.get("remediation", {}).get("status", "—")
        yield _table(
            row["label"], row["ref"], row["phase"], row["explanation"], row["outcome"], status
        )
    yield ""
    follow = comparison["remediation_counts"]
    if follow["total"]:
        yield from _remediation(rows, follow)


def _remediation(rows, counts):
    yield "#### 整改跟进"
    yield ""
    yield (
        f"涉及 {counts['total']} 个可见版本，按每个版本的最新整改进度计数。"
        f"待明确要求 {counts['draft']} 个，待整改 {counts['requested']} 个，"
        f"已退回待整改 {counts['returned']} 个，待验收 {counts['submitted']} 个，已验收 {counts['accepted']} 个。"
    )
    yield ""
    yield "历史复核办结后，整改仍需单独验收。多次重开合并办理的整改只列一次，不附要求、材料或意见原文。"
    yield ""
    labels = {"issue": "下达要求", "submit": "提交材料", "return": "退回补正", "accept": "验收通过"}
    seen = set()
    for row in rows:
        item = row.get("remediation")
        if not item:
            continue
        key = (row["ref"], item["cycle"])
        if key in seen:
            continue
        seen.add(key)
        yield (
            f"- {row['ref']} · 第 {item['cycle']} 轮整改 · {item['status']}。"
            f"提交 {item['submissions']} 次，退回 {item['returns']} 次。"
        )
        for event in item["timeline"]:
            yield f"  - {_time(event['at'])} · {labels[event['kind']]}"
    yield ""


def _section(case, actor, i, comparison):
    if not SCALE_KEY.fullmatch(case["id"]):
        raise Conflict("预警单编号异常。")
    metric = case["metric"]
    events = review.display_events(case)
    state = case["state"]
    resolved = [e for e in events if e["event"] == "resolve"]
    if state == review.CLOSED:
        result = DECISIONS[resolved[-1]["decision"]] + " · " + _time(resolved[-1]["at"])
    elif state == review.ENDED:
        result = "本次复核自动结束" if resolved else "本轮自动结束，未作人工处置"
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
    if review.deferred(case):
        yield "- 当前依据不完整，暂缓判断是否重开。待核验批次不能作为已确认回落的依据。"
    counts = Counter(e["event"] for e in events)
    if rechecks := sum("recheck" in e for e in events):
        yield f"- 再次复核 {rechecks} 次，已完成处置 {len(resolved)} 次。上次处置仅对应当时的统计依据。"
    yield (
        f"- 发起补件 {counts['request']} 次，撤回 {counts['withdraw']} 次，"
        f"补充材料 {counts['material']} 次，记录复核意见 {counts['opinion'] + counts['resolve']} 条。"
    )
    yield ""
    media = metric in MEDIA
    yield from _timeline(comparison, media)
    yield from _effects(comparison, media)
    yield from _impacts(comparison)
    yield from _ledger(comparison, media)
    yield "### 复核记录"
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
    for i, (case, comparison) in enumerate(cases, 1):
        if batch is not None and batch != case["exercise"]:
            raise Conflict("不同批次类型不能合并生成报告。")
        batch = case["exercise"]
        part = "\n".join(_section(case, actor, i, comparison))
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
                "记录按预警单计数。范围累计沿用各时点的预警依据，批次明细按导出时的单笔权限与版本凭据核对。"
                "不附任务编号、人员标识、经办账号、意见原文或补件内容。权限与统计后续变化不会更新已导出的文件。"
            ),
            "",
            *sections,
        ]
    )
    if len(body.encode("utf-8")) > MAX_BYTES:
        raise Conflict("本次报告过大，请缩小日期或授权范围后再导出。")
    return body
