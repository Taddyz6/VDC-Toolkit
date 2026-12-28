"""Read-only field-scope snapshots with no raw records or remote assets."""

from html import escape
from importlib.resources import files
from string import Template

from ..appearance import decorate
from ..files import TABLES, file_digest, sha
from ..service.catalog import ACTION_NAMES, LABELS, TABLE_NAMES
from ..service.schema import NECESSITY, OUTPUT
from .revision import publish_file

_MODES = {"proposal": "新范围试算", "candidate": "候选副本", "release": "本地导出目录"}
_REVIEW = {"REVIEW": "等待复核", "REVIEWED": "双人已复核", "HOLD": "暂停复核", "REJECTED": "已退回"}
_GRADES = {
    None: "未执行",
    "unknown": "待补证",
    "hit": "命中",
    "clear_for_tested_rules": "所测规则未命中",
}
_NOTICE = {
    "candidate": "范围核对与人工复核分开记录。导出前仍需核实当前版本和批准有效期。",
    "proposal": "仅对现有副本试算另一份范围。此次试算不会更改批准记录和复核意见。",
    "release": "对照本地导出记录和声明的接收方代号。实际领取人身份与下载行为仍待核实。",
}


def _label(value):
    return escape(str(value))


def _table_row(name, table):
    approved = table["approved"]
    actual = table.get("actual", [])
    limit = table.get("max_rows")
    actual_rows = table.get("actual_rows")
    excess = limit is not None and actual_rows is not None and actual_rows > limit

    def qty(key):
        return len(table[key]) if table.get(key) is not None else "—"

    def tag(key):
        return (
            "warn"
            if approved is None or key not in approved or key not in table["requested"]
            else ""
        )

    chips = "".join(f'<span class="chip {tag(k)}">{LABELS[k]}</span>' for k in actual)
    if unknown := table.get("actual_columns", 0) - len(actual):
        chips += f'<span class="chip warn">未登记列 × {unknown}</span>'
    return f"""<tr>
    <th scope="row">{TABLE_NAMES[name]}<small>{name}.csv</small></th>
    <td>{qty("requested")}</td><td>{qty("approved")}</td><td>{table.get("actual_columns", "—")}</td>
    <td class="limit {"warn" if excess else ""}">{actual_rows if actual_rows is not None else "—"} <span>/ {limit or "—"}</span></td>
    <td><div class="chips">{chips or "未读到支持的列"}</div></td></tr>"""


def _outputs(name, table):
    parts = []
    for key in OUTPUT[name]:
        flags = [key in (table.get(k) or ()) for k in ("requested", "approved", "actual")]
        if not any(flags):
            continue
        cells = "".join(f"<td>{'有' if flag else '—'}</td>" for flag in flags)
        parts.append(
            f'<tr class="{"" if all(flags) else "difference"}"><th scope="row">{LABELS[key]}<small>{key}</small></th>{cells}<td>{NECESSITY[key][1]}</td></tr>'
        )
    return "".join(parts)


def _inputs(entries):
    rows = []
    for field, c in sorted(entries.items(), key=lambda item: item[1]["column"]):
        approved = ACTION_NAMES.get(c["approved_action"], "未列明")
        actual = "、".join(f"{ACTION_NAMES[k]} × {v}" for k, v in sorted(c["observed"].items()))
        destination = LABELS.get(
            c["output"], "仅核对关联" if c["action"] == "resolve" else "不输出"
        )
        signals = [c["reason"]]
        for kind, group in (("格式", "format_hits"), ("主表", "master_hits")):
            for key, n in sorted(c[group].items()):
                signals.append(f"{kind} · {LABELS.get(key, key)} {n}/{c['nonempty']}")
        row_class = (
            ""
            if c["approved_action"] == c["action"]
            and sum(c["observed"].values()) == c["source_rows"]
            else "difference"
        )
        rows.append(f"""<tr class="{row_class}"><th scope="row">{c["column"]} · {LABELS[field]}<small>{field}</small></th>
            <td>{_label("。".join(signals))}</td><td>{approved}</td>
            <td>{ACTION_NAMES[c["action"]]}</td><td>{actual or "缺少记录"}</td><td>{destination}</td></tr>""")
    return "".join(rows)


def _detail(name, table, entries):
    opened = " open" if name == "orders" else ""
    return f"""<details{opened}>
        <summary>{TABLE_NAMES[name]}<span>{len(entries)} 个输入字段</span></summary>
        <div class="scroll"><table class="matrix"><caption>输出字段与复现用途</caption>
        <thead><tr><th>字段</th><th>申请</th><th>批准</th><th>实有</th><th>保留用途</th></tr></thead>
        <tbody>{_outputs(name, table)}</tbody></table></div>
        <div class="scroll"><table class="inputs"><caption>原表逐列处置</caption>
        <thead><tr><th>列号与数据项</th><th>识别依据</th><th>批准动作</th><th>计划动作</th><th>执行记录</th><th>计划去向</th></tr></thead>
        <tbody>{_inputs(entries)}</tbody></table></div>
        </details>"""


def _html(result, catalog):
    t = result["tables"]
    scope = result["scope"]
    ok = result["state"] == "MATCH"
    mode = result["mode"]
    notes = ""
    if result["issues"]:
        items = "".join(f"<li>{_label(s)}</li>" for s in result["issues"])
        notes = f'<section class="issues"><h2>需核对的差异</h2><ul>{items}</ul></section>'
    library = files("vdc.review")
    template = Template(decorate(library.joinpath("scope.html").read_text(encoding="utf-8")))
    u = result["utility"]
    current = scope.get("revision")
    period = "未提供"
    if current:
        period = (
            f"{scope['valid_from']} 至 {scope['valid_until']}".replace("T", " ").replace("Z", "")
            + " UTC"
        )
    description = (
        {
            "candidate": "申请、批准和实际输出一致",
            "proposal": "现有副本与试算范围一致",
            "release": "导出内容与当前复核版本一致",
        }[mode]
        if ok
        else "发现差异，需重新核对"
    )
    notice = _NOTICE[mode]
    if mode == "proposal" and not ok:
        extra = [
            f"{TABLE_NAMES[name]}的{LABELS[key]}"
            for name, table in t.items()
            for key in table.get("actual", ())
            if table["approved"] is not None and key not in table["approved"]
        ]
        if extra:
            description = f"{'、'.join(extra)}超出试算范围"
            notice = "若采用此范围，须调整申请、重新生成副本并复核。本次试算不会更改原批准记录和复核意见。"
    return template.substitute(
        style=library.joinpath("scope.css").read_text(encoding="utf-8"),
        mode=_MODES[mode],
        review=_REVIEW[result["review_state"]],
        verdict=description,
        theme="match" if ok else "alert",
        symbol="✓" if ok else "!",
        notice=notice,
        issues=notes,
        digest=result["digest"],
        short=result["digest"][:12],
        period=period,
        version=f"第 {current} 版" if current else "未关联",
        activity=_label(scope.get("activity_version", "未关联")),
        table_rows="".join(_table_row(k, t[k]) for k in TABLES),
        details="".join(
            _detail(k, t[k], catalog["sources"][k]) for k in ("orders", "vehicles", "faults")
        ),
        actions=result["actions_checked"],
        cells=result["cells"],
        links=u["vehicles_with_multiple_orders"],
        multiple=u["orders_with_multiple_faults"],
        intervals=u["within_order_intervals"],
        projection="逐行一致" if u["projection"] == "passed" else "待核对",
        residual="回查通过" if u["known_residuals"] == "passed" else "待核对",
        source_rule=_GRADES.get(result["rules"]["source"], "待核实"),
        copy_rule=_GRADES.get(result["rules"]["candidate"], "待核实"),
    ).encode()


def publish_page(task, result, catalog):
    content = _html(result, catalog)
    directory = task / "previews"
    if directory.is_symlink():
        raise ValueError("复核页目录不允许使用符号链接。")
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / f"scope-{result['mode']}-{sha(content)[:16]}.html"
    if not target.exists() or target.is_symlink() or file_digest(target) != sha(content):
        publish_file(target, content)
    return str(target.absolute())
