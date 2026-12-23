"""Version-bound internal report, with no raw business values or source paths."""

from .assessment import follow_up


def _service(stats, digest):
    counts = stats["counts"]
    lines = [
        "# 工单复现 · 内部复核记录",
        "",
        f"候选版本 `{digest}`",
        "",
        f"共 {counts['vehicles']} 辆车、{counts['orders']} 张工单、{counts['faults']} 条故障。",
        f"未关联工单的 {stats['excluded_vehicles']} 辆车已排除。",
        "已核对每单故障数量、车辆归属、输出列与已知原值。代号仍可经受限映射回查。",
        "请人工核对剩余描述、事件间隔、稀有组合、授权、接收方和适用规则。",
        "",
        "## 字段识别",
        "",
        "| 表 | 原列序号 | 类别 | 非空值 | 动作 | 依据 |",
        "| --- | ---: | --- | ---: | --- | --- |",
    ]
    for table, fields in sorted(stats["columns"].items()):
        for c in fields:
            lines.append(
                f"| {table} | {c['column']} | {c['label']} | {c['nonempty']} | {c['action']} | {c['reason']} |"
            )
    lines += ["", "## 备注替换", ""]
    for key, count in sorted(stats["replacements"].items()):
        lines.append(f"- {key} 共 {count} 处")
    if not stats["replacements"]:
        lines.append("未发现可自动替换的内容。请检查未命中的备注。")
    return lines


def _media(stats, digest):
    c = stats["counts"]
    lines = [
        "# 前视影像 · 内部复核记录",
        "",
        f"候选版本 `{digest}`",
        "",
        (
            f"共 {c['assets']} 份原件，逐帧处理并回读 {c['frames']} 帧。"
            f"检出 {c['face']} 个人脸框、{c['plate']} 个号牌框，人工补框 {c['manual']} 次。"
        ),
        "同一目标跨帧重复计数。图片按一帧计。未命中不能证明画面无敏感内容。",
        "",
        "## 逐项核对",
        "",
        "| 对象 | 帧数 | 人脸框 | 号牌框 | 两类均未检出帧 | 疑似断检 | 补框次数 | 副本疑似残留 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, counts in sorted(stats["assets"].items()):
        numbers = " | ".join(
            str(counts.get(k, 0))
            for k in (
                "frames",
                "face",
                "plate",
                "no_hits",
                "gap_hints",
                "manual",
                "possible_residuals",
            )
        )
        lines.append(f"| `{key}` | {numbers} |")
    model = stats["model"]
    lines += [
        "",
        (
            f"OpenCV {model['opencv']}，CPU 推理。人脸阈值 {model['face_score']}，"
            f"号牌阈值 {model['plate_score']}。分块检测{'已开启' if model['detail'] else '未开启'}。"
        ),
        "",
        "## 复核重点",
        "",
        "- 优先核对 [逐帧问题清单](issues.jsonl) 中的断检、疑似残留、未遮盖帧和超大异常框。",
        "- 在 `actions.jsonl` 查找 `gap_hints`，在 `rechecks.jsonl` 核对副本上再次检出的框。帧号从 0 起。",
        "- 独立抽查原片未命中段、逆光、小目标、侧脸、反光和遮挡。检查叠加文字、坐标、信号灯及车道线。",
        "- 核对画面方向、时序和来源范围。视频副本无音轨。原件和内部候选均不得使用工单导出命令。",
    ]
    return lines


def report(manifest: dict, digest: str) -> bytes:
    formatter = _media if manifest["kind"] == "media" else _service
    lines = formatter(manifest["stats"], digest)
    scope = manifest["context"]
    if manifest["kind"] == "media":
        purpose = "复盘车辆变道，仅供内部复核"
        lines.insert(
            4,
            f"任务 `{scope['job_id']}` · {purpose} · `{scope['scene']}/{scope['item']}` · 来源批次 `{scope['source_batch']}`\n",
        )
    else:
        lines.insert(
            4, f"任务 `{scope['job_id']}` · 复现同一车辆的车机重启，保留跨表关联及相对时间。\n"
        )
    lines += ["", "## 规则与人工复核", ""]
    if manifest["holds"]:
        lines += ["暂停原因：" + "、".join(manifest["holds"]), ""]
    prompts = {}
    for key, title in (("rule_check", "原件"), ("candidate_check", "候选副本")):
        policy = manifest[key]
        if policy:
            lines.append(
                f"- {title} `{policy['state']}`，命中项 {', '.join(policy['hits']) or '无'}，"
                f"需补证 {', '.join(policy['missing']) or '无'}。"
            )
            for item in follow_up(policy):
                prompts[item["field"]] = item
    if not manifest["rule_check"]:
        lines.append("未执行自动规则核对，适用范围与数据属性需由合规复核人确认。")
    if prompts:
        lines += ["", "### 补证清单", ""]
        for field, item in prompts.items():
            lines.append(f"- `{field}` · {item['owner']} · {item['question']}")
    lines += [
        "",
        "[原件清单](inventory.jsonl) · [识别位置](findings.jsonl) · [实际动作](actions.jsonl) · [回读检查](checks.json) · [文件摘要](manifest.json)",
        "",
        "本报告记录候选版本生成时的检查结果。请用 `verify` 查询当前复核状态。",
    ]
    return ("\n".join(lines) + "\n").encode()
