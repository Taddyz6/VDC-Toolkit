"""Version-bound internal report, with no raw business values or source paths."""

from .assessment import follow_up
from .files import TABLES
from .grading.explain import classification_rows
from .grading.explain import markdown as grading_rows
from .service.catalog import ACTION_NAMES, LABELS, TABLE_NAMES, target
from .service.schema import NECESSITY


def field_rows(stats, *, positions=None):
    """Show input positions only when the sealed original sheet provided them."""
    for name in TABLES:
        table = stats["tables"][name]
        for c in stats["columns"][name]:
            field = c["label"]
            output = target(name, field, c["action"])
            if output:
                usage = f"{LABELS[output]} · {NECESSITY[output][1]}"
            else:
                usage = "仅核对关联" if c["action"] == "resolve" else "不输出"
            observed = "、".join(
                f"{ACTION_NAMES[k]} {n}" for k, n in sorted(table["observed"][field].items())
            )
            shape = "、".join(
                f"{LABELS.get(k, k)} {n}" for k, n in sorted(c["format_hits"].items())
            )
            links = "、".join(f"{LABELS[k]} {n}" for k, n in sorted(c["master_hits"].items()))
            cues = [c["reason"]]
            if shape:
                cues.append(f"格式命中 {shape}")
            if links:
                cues.append(f"主表匹配 {links}")
            source = (
                f"（原表第 {positions[field]:d} 列）" if positions and field in positions else ""
            )
            yield (
                f"| {TABLE_NAMES[name]} {c['column']}{source} | {LABELS[field]} | {c['nonempty']} | "
                f"{'。'.join(cues)} | {ACTION_NAMES[c['action']]} | {observed} | {usage} |"
            )


def _service(stats, digest):
    counts = stats["counts"]
    scope = stats["scope"]
    lines = [
        "# 车机重启复现 · 工单复核记录",
        "",
        f"候选版本 `{digest}`",
        "",
        "## 申请与实际输出范围核对",
        "",
    ]
    if scope["status"] == "active":
        lines += [
            f"生成时申请与批准记录一致，实际列、行数及处理动作已核对。共检查 {stats['actions_checked']} 个输入单元格。",
            "",
            (
                f"范围 `{scope['scope_id']}` 第 {scope['revision']} 版，业务版本 `{scope['activity_version']}`。"
                f"有效期从 `{scope['valid_from']}` 至 `{scope['valid_until']}`，到期即失效。"
            ),
            "接收方、用途和授权编号按本地声明比对。批准来源由经办人核验，程序未核验真实身份。",
            "",
        ]
    else:
        lines += ["**仅限内部复核。** 未关联独立批准记录，不允许导出。", ""]
    lines += [
        "| 数据表 | 申请列数 | 批准列数 | 实际列数 | 实有行数 / 批准上限 | 实际输出 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for name in TABLES:
        t = stats["tables"][name]
        approved = len(t["approved"]) if t["approved"] is not None else "—"
        columns = "、".join(LABELS[col] for col in t["actual"])
        requested = len(t["requested"]) if t["approved"] is not None else "—"
        lines.append(
            f"| {TABLE_NAMES[name]} | {requested} | {approved} | {len(t['actual'])} | {t['actual_rows']} / {t.get('max_rows', '—')} | {columns} |"
        )
    utility = stats["utility"]
    lines += [
        "",
        "## 业务可用性与剩余风险",
        "",
        (
            f"- 保留 {counts['vehicles']} 辆车、{counts['orders']} 张工单、{counts['faults']} 条故障。"
            f"另有 {stats['excluded_vehicles']} 辆车未关联工单，已排除。"
        ),
        (
            f"- {utility['vehicles_with_multiple_orders']} 辆车关联多张工单，{utility['orders_with_multiple_faults']} 张工单含多条故障。"
            f"已逐行核对车辆归属、软件版本、每单故障数、故障码、相对秒数及 {utility['within_order_intervals']} 个同单相邻事件间隔。"
        ),
        "- 已回查候选中的已知原值。代号仍能通过受限映射回查，版本和故障组合也可能提供识别线索。",
        "- 业务复核人需确认事件含义及时间基准，合规复核人需核实必要性、批准来源、接收方及规则适用范围。",
        "",
        "## 字段识别与实际处置",
        "",
        "| 源表及列号 | 数据项 | 非空数 | 识别依据 | 计划动作 | 实际动作及次数 | 输出与用途 |",
        "| --- | --- | ---: | --- | --- | --- | --- |",
        *field_rows(stats),
        "",
        "格式按整格统计。主表匹配表示值一致，仍需结合字段定义判断。故障表由工单关联车辆，随附车辆键只用于交叉核对。",
        "",
        "[逐表范围与执行记录](scope-check.json) · [数据项目录和字段来源](catalog.json) · [处理计划](plan.json)",
        "",
        "## 备注处理",
        "",
    ]
    if "note" not in stats["tables"]["orders"]["actual"]:
        return lines + ["本次不输出备注，未执行备注片段识别或替换。"]
    lines += [
        f"处理规则 `{stats['note_profile']}`。原文位置和规则名见[识别明细](findings.jsonl)。",
        "",
    ]
    for key, count in sorted(stats["replacements"].items()):
        lines.append(f"- {LABELS.get(key, key)}共替换 {count} 处")
    if not stats["replacements"]:
        lines.append("没有自动替换记录。")
    return lines + ["", "请检查剩余故障描述是否仍包含姓名、地址、其他身份线索或不必要的信息。"]


def _index_table(index):
    labels = {
        "possible_residual": "副本疑似残留",
        "assisted_gap": "跨帧推算已遮盖",
        "gap": "断检提示",
        "count_drop": "检出数下降",
        "no_mask": "本帧无遮盖",
        "oversized_proposal": "异常大框",
        "repeated_pattern": "车牌与重复条纹易混淆",
        "plate_edge_review": "车牌贴边大框待核对",
    }
    lines = [
        "## 待核对的帧",
        "",
        "| 影像 | 提示 | 涉及帧数 | 前 8 段帧号（从 0 计） |",
        "| --- | --- | ---: | --- |",
    ]
    for key, groups in sorted(index.items()):
        for code, label in labels.items():
            if code in groups:
                entry = groups[code]
                intervals = "、".join(str(a) if a == b else f"{a}–{b}" for a, b in entry["ranges"])
                lines.append(f"| `{key}` | {label} | {entry['frames']} | {intervals} |")
    return lines + [
        "",
        "各类提示可能重叠。检出数下降可能来自遮挡、出画或漏检。连续未检出的目标仍需人工查找。",
        "用 `vdc preview 任务目录 --asset-id 影像编号 --start 起始帧` 查看相邻画面并补框。",
        "",
    ]


def _channel_rows(review):
    types = {
        "video": "视频",
        "audio": "音频",
        "image": "图片",
        "subtitle": "字幕",
        "data": "数据流",
        "attachment": "附件流",
        "other": "其他流",
    }

    def channels(entries):
        return "、".join(f"{types[k]} {n}" for k, n in sorted(entries.items())) or "—"

    lines = [
        "## 画面、通道与覆盖范围",
        "",
        "| 影像 | 原件通道 | 副本通道 | 未复制的通道 | 元数据条目（原件 / 副本） | 回读帧数 |",
        "| --- | --- | --- | --- | ---: | ---: |",
    ]
    for key, item in sorted(review["assets"].items()):
        source, output = item["input"], item["output"]
        lines.append(
            f"| `{key}` | {channels(source['channels'])} | {channels(output['channels'])} | {channels(item['excluded_channels'])} | {source['metadata_entries']} / {output['metadata_entries']} | {item['readback_frames']} |"
        )
    lines += [
        "",
        "仅统计解析器可见的通道和元数据条目。视频副本可能含编码器生成的技术标签。未复制的通道没有做内容识别。",
        "遮盖车牌后仍可能识别场景位置。地理信息专项处理状态待核实。详见[通道核对与未决事项](media-scope.json)。",
        "",
    ]
    for _, item in sorted(review["manual_review"].items()):
        lines.append(f"- {item['owner']}需{item['question']}")
    return lines + [""]


def _media(stats, digest):
    c = stats["counts"]
    lines = [
        "# 前视影像 · 内部复核记录",
        "",
        f"候选版本 `{digest}`",
        "",
        (
            f"共 {c['assets']} 份原件，逐帧处理并回读 {c['frames']} 帧。"
            f"检出 {c['face']} 个人脸框、{c['plate']} 个车牌框，人工补框 {c['manual']} 次。"
        ),
        "同一目标跨帧重复计数。图片按一帧计。未命中不能证明画面无敏感内容。",
        "",
        "## 逐项核对",
        "",
        "| 对象 | 帧数 | 人脸框 | 车牌框 | 两类均未检出帧 | 断检提示 | 人工补框 | 副本疑似残留 |",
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
            f"车牌阈值 {model['plate_score']}。增强检测{'已开启' if model['detail'] else '未开启'}。"
        ),
        "",
    ]
    if model.get("face_focus"):
        lines += [
            (
                f"原片人脸局部复检 {c.get('face_focus_windows', 0)} 个窗口，"
                f"补充检出 {c.get('face_focus_hits', 0)} 个框，已计入人脸框数。"
                "低分候选只用于定位。局部复检仍须达到人脸阈值，并与候选位置吻合。"
            ),
            "",
        ]
    if c.get("face_extensions"):
        lines += [
            (
                f"静态图片中有 {c['face_extensions']} 个人脸框因偏窄或疑似局部受挡而补遮边缘。"
                "请对照原件核实面部两侧与下缘。"
            ),
            "",
        ]
    if c.get("plate_edge_windows"):
        lines += [
            (
                f"静态图片车牌大框复检 {c['plate_edge_windows']} 次，"
                f"小车牌局部确认 {c.get('plate_edge_focus_hits', 0)} 个，"
                f"换尺度补充检出 {c.get('plate_edge_scale_hits', 0)} 个。"
                f"原图中有 {c['plate_edge_reviews']} 个贴边大框未直接用于遮盖。"
                "请对照原件核查贴边大框提示，发现漏遮时补框。"
            ),
            "",
        ]
    if model.get("plate_focus"):
        lines += [
            (
                f"原片车牌局部复检 {c.get('plate_focus_windows', 0)} 个窗口（含暗光复检），"
                f"局部放大检出 {c.get('plate_focus_hits', 0)} 个框，"
                f"暗光复检检出 {c.get('plate_lowlight_hits', 0)} 个框。"
                f"方向增强检出 {c.get('plate_directional_hits', 0)} 个框。"
                f"另检查 {c.get('plate_panel_windows', 0)} 个底色或明暗对比窗口，"
                f"中部遮挡复检检出 {c.get('plate_split_hits', 0)} 个框，"
                f"单侧遮挡复检检出 {c.get('plate_side_hits', 0)} 个框，"
                f"灰度对比复检检出 {c.get('plate_contrast_hits', 0)} 个框。"
                f"根据连续底色扩展侧边遮盖 {c.get('plate_extensions', 0)} 次。"
                "各类检出已计入车牌框数，扩边不改变原检测框。"
            ),
            "",
        ]
        if c.get("plate_pattern_frames"):
            # Earlier bundles pin the exact wording of their generated report.
            summary = f"原件有 {c['plate_pattern_frames']} 帧的局部复检与重复条纹混淆。"
            if model.get("plate_still_grilles"):
                summary = (
                    f"原件有 {c['plate_pattern_frames']} 帧存在车牌与重复条纹混淆的疑点，"
                    f"其中成对格栅待核对框 {c.get('plate_grille_reviews', 0)} 个。"
                )
            lines += [
                summary + "相关候选未自动遮盖，请对照原件检查，确认是车牌时补框。",
                "",
            ]
        if c.get("plate_split_hits") or c.get("plate_side_hits"):
            lines += [
                (
                    "请逐帧确认遮挡复检框。中部遮挡复检只在检测输入中跳过两段底色间的列，"
                    "存在错配相邻物体的风险。候选副本按原图坐标连续遮盖。"
                ),
                "",
            ]
    if stats.get("bridge"):
        lines += [
            (
                f"跨帧辅助遮盖上限为 {stats['bridge']} 帧，已临时补框 {c['assisted']} 次。"
                "推算位置须人工确认，单独计数。"
            ),
            "",
        ]
    if stats.get("review_index"):
        lines += _index_table(stats["review_index"])
    if stats.get("channel_review"):
        lines += _channel_rows(stats["channel_review"])
    lines += [
        "## 复核重点",
        "",
        "- 优先核对 [逐帧问题清单](issues.jsonl) 中的断检、疑似残留、未遮盖帧和超大异常框。",
        "- 在 `actions.jsonl` 查找 `gap_hints`，在 `rechecks.jsonl` 核对副本上再次检出的框。帧号从 0 起。",
        "- 独立抽查原片未命中段、逆光、小目标、侧脸、反光和遮挡。",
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
    lines += ["", *classification_rows(manifest.get("classification")), "## 规则与人工复核", ""]
    if manifest["holds"]:
        lines += ["暂停原因：" + "、".join(manifest["holds"]), ""]
    if manifest.get("grading"):
        lines += [
            manifest["grading"]["source"]["limits"],
            "",
            f"规则包 SHA-256 `{manifest['rule_hash']}`",
            "",
        ]
    for stage in ("source", "candidate"):
        if not (basis := manifest.get("grading", {}).get(stage)):
            continue
        lines += [
            "### " + ("原件" if stage == "source" else "副本") + "分级依据",
            "",
            *grading_rows(basis),
        ]
    prompts = {}
    for key, title in (("rule_check", "原件"), ("candidate_check", "候选副本")):
        policy = manifest[key]
        if policy and not manifest.get("grading"):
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
