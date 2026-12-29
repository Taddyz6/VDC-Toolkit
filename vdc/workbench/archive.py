"""Standalone, internal Markdown receipt. Never serialize the whole card or a preview."""

import re
from datetime import UTC, datetime

from .. import __version__
from ..files import TABLES
from ..grading.explain import classification_rows
from ..grading.explain import markdown as grading_rows
from ..report import field_rows
from ..service.catalog import LABELS, TABLE_NAMES
from . import scale_report
from .records import Conflict

TITLES = {"service": "车机重启复现", "image": "路测图片脱敏", "video": "路测视频脱敏"}
UNITS = {"rows": "行", "images": "张", "frames": "帧"}
REASONS = {
    "scope": "保留范围过宽或用途不符",
    "data": "数据不完整或关联错误",
    "residual": "疑似敏感残留",
    "overmask": "误遮或过度处理",
    "utility": "结果不满足复现要求",
    "evidence": "缺少证明材料",
    "authority": "处理权限待核对",
}
CHECKS = {
    "linkage": "车辆、工单与故障关联",
    "utility": "业务可用性",
    "fields": "输出字段、行数与直接标识",
    "residual": "备注和关联还原风险",
    "internal": "仅限内部复核",
    "continuity": "事件顺序与误遮",
    "targets": "人脸、车牌与敏感残留",
    "other": "文字、坐标与场景线索",
    "channels": "音频、附加流与元数据",
}
STAGES = {
    "submitted": "提交申请",
    "scope_return": "范围退回",
    "confirmed": "范围确认",
    "processed": "处理与回读",
    "correct": "补标重提",
    "narrow": "收窄重提",
    "supplement": "补证重提",
    "archived": "内部归档",
}
ROLES = {"business": "业务复核人", "compliance": "合规复核人"}


def _asset(key):
    if not re.fullmatch(r"A[0-9]{3}", key):
        raise Conflict("影像编号与任务格式不符。")
    return key


def _reason(event, kind):
    text = REASONS[event["reason"]]
    at = event.get("location")
    if not at:
        return text
    if "table" in at:
        return f"{text} · {TABLE_NAMES[at['table']]}第 {at['index'] + 1:d} 行"
    asset = _asset(at["asset"])
    return f"{text} · {asset}" + (f" 第 {at['index'] + 1:d} 帧" if kind == "video" else "")


def _history(meta):
    for e in meta["events"]:
        action = e["event"]
        if action not in STAGES and action != "decision":
            continue
        stage = STAGES.get(action)
        outcome = "—"
        if action == "decision":
            stage = ROLES[e["role"]]
            if e["decision"] == "approve":
                outcome = "通过 · " + "、".join(CHECKS[k] for k in e["checks"])
                if e.get("scale_checked"):
                    outcome += " · 已完成规模预警前置核验"
            else:
                outcome = "退回 · " + _reason(e, meta["kind"])
            if c := e.get("coverage"):
                outcome += f" · 已载入 {c['loaded']:d} / {c['total']:d} {UNITS[c['unit']]}"
            else:
                outcome += " · 历史版本未记录逐段载入进度"
        elif action == "scope_return":
            outcome = _reason(e, meta["kind"])
        elif action == "narrow":
            outcome = "移除" + "、".join(LABELS[k] for k in e["removed"])
        elif action == "correct":
            if "row" in e:
                outcome = f"工单表第 {e['row']:d} 行 · {LABELS[e['label']]}"
            else:
                outcome = f"{_asset(e['asset'])} · 新增 {e['edits']:d} 个补框"
        elif action == "supplement":
            entries = [f"补充 {len(e['fields'])} 项事实"] if e["fields"] else []
            if e.get("measured"):
                entries.append(f"确认统计范围后计算 {len(e['measured'])} 项")
            if e.get("recount"):
                entries.append(f"重新核对 {len(e['recount'])} 项累计统计")
            if e.get("history_fields"):
                entries.append(f"采用跨批统计 {len(e['history_fields'])} 项")
            outcome = " · ".join(entries)
        elif action == "processed":
            outcome = "存在阻断项，需核查" if e["holds"] else "回读完成"
        elif action == "confirmed":
            outcome = "确认本轮内部处理范围"
        elif action == "archived":
            outcome = "已关闭页面预览"
        else:
            outcome = "申请人声明具备本机处理权限"
        at = datetime.fromisoformat(e["at"]).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        yield f"| V{e['generation']:d} | {at} | {stage} | {outcome} |"


def _service(plan, evidence):
    from ..service.protection import describe

    if plan.get("strategy"):
        yield describe(plan["strategy"]) + "。策略仅适用于结构化列，备注另按文本规则检查。"
        for line in plan.get("strategy_effects", []):
            yield ""
            yield "预检影响估算　" + line
        yield ""
    tables = evidence["tables"]
    yield "| 标准表 | 确认列数 | 实际列数 | 实际行数 | 输出字段 |"
    yield "| --- | ---: | ---: | ---: | --- |"
    for key in TABLES:
        row = tables[key]
        fields = "、".join(LABELS[k] for k in row["actual"])
        yield (
            f"| {TABLE_NAMES[key]} | {len(plan['outputs'][key])} | {len(row['actual'])} "
            f"| {row['actual_rows']:d} | {fields} |"
        )
    utility = evidence["utility"]
    yield ""
    yield (
        f"{utility['linked_orders']:d} 张工单关联到车辆，{utility['fault_events']:d} 条故障可回查工单。"
        f"{utility['vehicles_with_multiple_orders']:d} 辆车有多张工单。车辆代号仍可通过受限映射回查。"
    )
    yield ""
    yield "## 字段分类与处理依据"
    yield ""
    for file in plan.get("receipt", []):
        if annotations := file.get("annotations"):
            name = TABLE_NAMES.get(file["key"], "合并工单")
            yield (
                f"{name}第 "
                + "、".join(map(str, annotations["columns"]))
                + " 列使用了来源字段注释。"
            )
            yield ""
        if definition := file.get("vin_definition"):
            yield (
                f"合并工单第 {definition['column']:d} 列的车辆键原有歧义。"
                f"{definition['format_hits']:d} / {file['rows']:d} 行符合 VIN 格式。"
                "申请人根据来源字段定义声明为车辆识别代号，业务复核人已单独确认。"
                "格式检查不验证车辆身份真伪。"
            )
            yield ""
    positions = next(
        (f.get("positions") for f in plan.get("receipt", []) if f["key"] == "sheet"), None
    )
    yield (
        "标准化表列号后附合并工单中的原始列号。命中次数按标准化后的行统计。"
        if positions
        else "列号按标准化后的三张表计算。合并工单的原始列序可能不同。"
    )
    yield ""
    yield "| 表与列号 | 数据项 | 非空数 | 识别依据 | 计划动作 | 实际动作及次数 | 输出与用途 |"
    yield "| --- | --- | ---: | --- | --- | --- | --- |"
    yield from field_rows({"columns": plan["columns"], "tables": tables}, positions=positions)
    if evidence["replacements"]:
        yield ""
        yield (
            "备注替换统计包括"
            + "、".join(
                f"{LABELS[k]} {n:d} 处" for k, n in sorted(evidence["replacements"].items())
            )
            + "。"
        )


def _media(plan, result):
    summary = result["summary"]
    c = summary["counts"]
    channels = result["evidence"]["channels"]["assets"]
    video = summary["kind"] == "video"
    scene = {"product_test": "研发测试", "perception": "联网感知"}[plan["scene"]]
    delivery = "无声 MP4，仅保留前视画面与相对时间" if video else "PNG，仅保留前视画面"
    yield f"申报场景为{scene}，用于复核变道过程。输出为{delivery}。"
    yield ""
    yield (
        f"共 {c['assets']:d} 份影像，回读 {c['frames']:d} 帧。检出人脸框 {c['face']:d} 个、"
        f"车牌框 {c['plate']:d} 个，人工补框 {c['manual']:d} 次。图片按单帧计，同一目标跨帧重复计数。"
    )
    yield ""
    yield "| 影像 | 输入帧数 | 回读帧数 | 输入通道数 | 输出通道数 |"
    yield "| --- | ---: | ---: | ---: | ---: |"
    for asset in plan["assets"]:
        key = _asset(asset["id"])
        info = channels[key]
        yield (
            f"| {key} | {asset['frames']:d} | {info['readback_frames']:d} | "
            f"{sum(info['input']['channels'].values()):d} | {sum(info['output']['channels'].values()):d} |"
        )
    yield ""
    yield "回读仍可能漏掉同一目标。路牌文字、地理位置及其他可关联线索需另行核实。"


# Archive-time wording keeps already issued documents byte-stable.
SCALE_FORMAT = 2
OUTCOMES = {
    "none": "未记录与本版本直接关联的预警",
    "pending": "仍有未办结的关联预警",
    "handled": "关联预警已处理",
    "ended": "关联预警本轮已自动结束",
    "mixed": "关联预警分别经人工处理或自动结束",
    "legacy": "历史版本未留存关联明细，无法追溯当时的预警情况",
    "restricted": "预警授权已变更，未展示原记录",
}
PHASES = {"approval": "合规通过时", "archive": "归档时"}


def _point_text(point):
    value = point["text"]
    if point.get("at"):
        value += " · " + scale_report.local(point["at"])[:19].replace("T", " ")
    return f"{value}（预警版本 {point['seq']:d}）"


def _scale_section(data, detailed, version):
    if type(version) is not int or version not in (1, SCALE_FORMAT):
        raise Conflict("无法核对归档时的预警报告格式。")
    yield "## 关联预警复核"
    yield ""
    required = data["approval"].get("required")
    if required is True:
        yield "合规通过前已完成同一授权范围、场景和批次类型的预警前置核验。"
    elif required is False:
        yield "合规通过时允许并行办理预警，单笔审批通过不代表预警已办结。"
    else:
        yield "原前置核验设置无法从当前可查记录中确认。"
    yield ""
    for key, title in PHASES.items():
        outcome = data[key]["outcome"]
        label = (
            "关联预警已自动结束，未作人工处置"
            if version == 1 and outcome == "ended"
            else OUTCOMES[outcome]
        )
        yield f"- {title} · {label}。"
    yield ""
    yield "仅记录当时已核验的关联情况。参与累计统计不代表本任务单独触发预警，后续变化不回写本报告。"
    yield ""
    if not detailed:
        return
    yield "### 受限附录 · 关联预警依据与处置"
    yield ""
    yield "仅供兼任本任务合规复核人和预警经办人的人员核对。以下时间均为北京时间。报告编号和摘要仅对应当时已生成的同版本单张报告。"
    yield ""
    for i, row in enumerate(data["items"], 1):
        at = scale_report.local(row["triggered"])[:19].replace("T", " ")
        yield f"#### {i}. {row['label']} · `{row['id']}`"
        yield ""
        yield f"- 首次触发 · {at}"
        yield "- 触发依据 · " + row["basis"] + "。"
        previous = None
        for phase, title in PHASES.items():
            point = row.get(phase)
            if point is None:
                yield f"- {title} · 未留存此项关联"
            elif point == previous:
                yield f"- {title} · 与合规通过时相同"
            else:
                yield f"- {title} · {_point_text(point)}"
                if point.get("basis") and point["basis"] != row["basis"]:
                    label = "处置依据" if "decision" in point else "追加触发依据"
                    yield "  - " + label + " · " + point["basis"] + "。"
                if ref := point.get("report"):
                    yield f"  - 预警复核报告 `{ref['id']}` · SHA-256 `{ref['sha256']}`"
            previous = point
        yield ""


def internal_report(meta, result, *, scale=None, detailed=False):
    """Render a verified, archived revision. Omit names, comments, row values and paths."""
    summary, plan = result["summary"], meta["plan"]
    archived = [e for e in meta["events"] if e["event"] == "archived"]
    if (
        meta["state"] != "ARCHIVED"
        or summary["state"] != "REVIEWED"
        or not summary["review_only"]
        or not result["evidence"]["matched"]
        or summary["revision"] != meta["revision"]
        or len(archived) != 1
        or archived[0]["actor"] != meta["actor"]
        or archived[0]["generation"] != meta["generation"]
        or archived[0]["revision"] != meta["revision"]
    ):
        raise Conflict("仅可生成本轮已核验的内部归档报告。")
    kind = summary["kind"]
    details = _service(plan, result["evidence"]) if kind == "service" else _media(plan, result)
    context = []
    if grant := plan.get("population", {}).get("authority"):
        kind_label = "演练批次" if plan["population"].get("exercise") else "正式批次"
        context = [
            (
                f"企业 {scale_report.directory_code(grant['org'])} · 企业授权范围 {scale_report.directory_code(grant['scope'])} · "
                f"申报部门 {scale_report.directory_code(grant['department'])} · {kind_label}。"
            ),
            "",
        ]
    if bool(context) != bool(scale) or (detailed and not (scale and scale.get("items"))):
        raise Conflict("缺少可供核验的本轮预警记录。")
    lines = [
        f"# {TITLES[kind]} · 内部复核报告" + ("（含受限预警附录）" if detailed else ""),
        "",
        f"任务 `{meta['id']}` · V{meta['generation']:d} · VDC Toolkit {__version__}",
        "",
        (
            "**内部归档已完成。** 当前副本与确认范围一致，业务复核和合规复核均已通过。"
            "本记录仅用于本机内审，不授予对外提供权限。"
        ),
        "",
        "## 本轮范围与处理结果",
        "",
        *context,
        *details,
        "",
        *classification_rows(plan.get("classification")),
        "## 规则核对",
        "",
    ]
    for key, label in (("source", "原件"), ("candidate", "副本")):
        rule = summary["rules"][key]
        if rule is None:
            finding = "未启用自动分级"
        elif rule["state"] == "clear_for_tested_rules":
            finding = "本轮已执行的规则未命中"
        else:
            raise Conflict("规则仍有疑点，无法生成已归档报告。")
        lines.append(f"- {label} · {finding}")
        if basis := result.get("grading", {}).get(key):
            lines.extend(["", *grading_rows(basis, links=False)])
    lines += [
        "",
        "规则仅核对已实现的条件。内部复核不能替代实际授权、匿名化认定或地理信息专项处理。",
        "",
        *(_scale_section(scale, detailed, archived[0].get("scale_format", 1)) if scale else ()),
        "## 复核与整改记录",
        "",
        "| 版本 | 时间（UTC） | 环节或角色 | 处理结果 |",
        "| --- | --- | --- | --- |",
        *_history(meta),
        "",
        (
            "行号、帧号从 1 开始。载入量按系统向本轮复核人返回的副本范围去重，不能据此证明已逐项检查。"
            "账号、原件访问记录及自由填写的意见仅在本机操作记录中查看。"
        ),
        "",
        "## 本轮版本依据",
        "",
        f"- 确认范围 SHA-256 `{meta['seal']}`",
        f"- 候选版本 SHA-256 `{meta['revision']}`",
    ]
    if plan.get("rule_hash"):
        lines.append(f"- 规则包 SHA-256 `{plan['rule_hash']}`")
    for item in plan.get("receipt", []):
        key = item["key"]
        name = (
            ("合并工单" if key == "sheet" else TABLE_NAMES[key])
            if kind == "service"
            else _asset(key)
        )
        lines.append(f"- 输入{name} SHA-256 `{item['sha256']}`")
    lines += ["", "摘要用于与本机记录核对。下载的副本不会随工作台清理或后续状态变化自动更新。"]
    suffix = "-scale" if detailed else ""
    markdown = "\n".join(lines) + "\n"
    if len(markdown.encode("utf-8")) > scale_report.MAX_BYTES:
        raise Conflict("内审报告过大，请先核对本机归档与关联预警。")
    return {
        "filename": f"{meta['id']}-v{meta['generation']:d}-review{suffix}.md",
        "markdown": markdown,
    }
