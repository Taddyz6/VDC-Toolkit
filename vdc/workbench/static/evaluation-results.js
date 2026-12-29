import {
  button,
  downloadMarkdown,
  el,
  field,
  fmt,
  input,
  label,
  modal,
  notice,
  request,
  select,
  table,
} from "./ui.js";

const keys = {
  text: ["classification", "entity_miss", "redaction", "uncovered"],
  structured: ["masked", "link", "model", "version"],
  grading: ["rule", "missing"],
  image: ["face_miss", "plate_miss", "false_mask", "empty"],
  video: ["face_miss", "plate_miss", "false_mask", "empty"],
};
const guidance = {
  text: "分类准确率以有明确类别的字段为分母，转复核也计入未正确分类。应转复核的歧义列另计。敏感字段错分到另一保护类计入错分。实体识别按原文区间和类别严格匹配，转人工的正样本文本全部计入漏识别。自动输出中的未全遮指至少一个标注字符未被覆盖。误遮只统计完整标注且实际返回的文本，按多遮的文本条数或标注以外的字符数计算。仅核对指定实体和转人工的文本不参与误遮统计。整条文本的替换、类别及位置都正确才算脱敏成功。",
  structured:
    "每辆模拟车对应两张工单和两条故障记录。逐单核对代号唯一性、关联、标识删除、备注、版本和车型，全部符合本次策略才计成功。原粒度与收窄策略按各自预期评分。代号可回查，不能据此认定已匿名化。",
  grading:
    "每个用例核对指定规则的命中、未命中或待补证，并单独比对需要补充的事实集合。其他条件可能仍需补证。通过用例不代表通过合规审查。",
  media:
    "漏遮按目标帧统计，任何一部分未被最终遮盖框并集覆盖即计一次。误遮按实际写入的框统计，和同类标注完全不相交计一次。空帧误遮按无目标帧统计。检出按同类框交并比至少 0.5 一对一匹配。小目标按短边不足 32 像素的人脸或不足 16 像素的车牌统计。",
};
const reasons = { fixed: "已修复", new: "新增失败", persistent: "持续失败", all: "全部失败" };
const display = (k) => ({ face: "人脸", plate: "车牌" })[k] || label(k);
const pct = (a, b) => (b ? ((100 * a) / b).toFixed(2) + "%" : "—");
const rate = (m) => (m ? pct(m.count, m.total) : "—");
const ratio = (m) => m.count.toLocaleString() + " / " + m.total.toLocaleString();
const calc = (v) => (v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(2));
const subtitle = (s) => el("p", "muted", s);
const numeric = (x, digits = 2) => Number(x).toLocaleString("zh-CN", { maximumFractionDigits: digits });
const head = (text, side = null) => el("div", "between ev-heading", el("h3", "", text), side);
const signature = (r) => r.version.toolkit + " / " + r.version.source.slice(0, 10);
const applicable = (r) => Object.entries(r.metrics).filter(([, v]) => v.total);
const method = (r) => guidance[r.set.kind] || guidance.media;
const reading =
  "本机 CPU 时间包含评测子进程、原生线程和已结束的规则子进程。墙钟耗时计入处理、核验和评分，不含排队与上传。吞吐按墙钟计算。";
const extraLabels = { rows: "文本误遮率", characters: "非敏感字符误遮率" };
function maskMetrics(r) {
  const m = r.details.overmask;
  if (!m) return {};
  return {
    rows: { name: extraLabels.rows, count: m.affected, total: m.rows, higher: false },
    characters: { name: extraLabels.characters, count: m.characters, total: m.background, higher: false },
  };
}
function precisionNote(m) {
  if (!m.rows) return "没有自动输出且完整标注的文本，无法计算误遮率。";
  return (
    "按完整标注核对 " +
    numeric(m.rows) +
    " 条自动输出，其中 " +
    numeric(m.affected) +
    " 条误遮，共多遮 " +
    numeric(m.characters) +
    " 个字符。整段误遮 " +
    numeric(m.whole) +
    " 处，边界多遮 " +
    numeric(m.edge) +
    " 处。"
  );
}
function groupRates(r) {
  return Object.fromEntries(
    Object.entries(r.groups)
      .filter(([, g]) => g.uncovered != null)
      .map(([k, g]) => [k, { count: g.uncovered, total: g.total - g.held }]),
  );
}
function speed(r) {
  const s = r.speed;
  return el(
    "div",
    "ev-speed",
    ...[
      ["CPU 耗时", numeric(s.cpu_s, 4) + " 秒"],
      ["墙钟耗时", numeric(s.wall_s, 4) + " 秒"],
      ["单位 CPU 时间", numeric(s.cpu_ms, 4) + " ms/" + s.unit],
      ["处理效率", numeric(s.throughput) + " " + s.unit + "/秒"],
    ].map(([name, value]) => el("div", "", el("small", "", name), el("strong", "", value))),
  );
}
function provenance(r) {
  const v = r.version;
  return el(
    "details",
    "ev-guide",
    el("summary", "", "统计口径与版本依据"),
    subtitle(method(r)),
    subtitle(reading),
    subtitle("单次运行仅代表当前样本和本机环境。无分母的指标不计算。"),
    el(
      "dl",
      "ev-digest",
      ...[
        ["策略", r.strategy],
        ["工具版本", v.toolkit],
        ["程序摘要", v.source],
        ["指标版本", v.metric_version],
        ["测试集摘要", r.digest],
        ["输入摘要", r.input_digest],
        ["规则包摘要", v.policy],
        [
          "环境",
          v.system + " / " + v.arch + " · " + (v.logical_cpus || "未知") + " 逻辑核 · Python " + v.python,
        ],
        ["OpenCV", r.details.opencv],
        ["权重版本", r.details.models?.revision],
        ...Object.entries(r.details.models?.sha256 || {}),
      ]
        .filter(([, value]) => value != null)
        .flatMap(([k, v]) => [el("dt", "", k), el("dd", "", v)]),
    ),
  );
}
function extra(r) {
  const d = r.details;
  const body = el("div", "");
  if (Object.keys(r.groups).length) {
    body.append(
      head("敏感信息分类明细", subtitle("未命中数含转人工")),
      table(
        ["类别", "标注实体", "未命中", "其中转人工", "漏识别率", "自动输出未全遮 / 自动输出实体"],
        Object.entries(r.groups).map(([name, g]) => [
          display(name),
          g.total,
          g.missed,
          g.held,
          pct(g.missed, g.total),
          g.uncovered != null && g.total > g.held ? g.uncovered + " / " + (g.total - g.held) : "—",
        ]),
        "ev-table",
      ),
    );
  }
  if (d.checks) {
    body.append(
      head("分级依据核对", subtitle("点击条件查看事实与依据")),
      table(
        ["条件", "预期", "实际", "核对"],
        d.checks.map((c) => [
          button(
            c.code + " · " + c.title,
            () =>
              modal(
                "分级条件 · " + c.code,
                el(
                  "div",
                  "ev-form",
                  el("strong", "", c.title),
                  tipPair("规则依据", c.source),
                  tipPair("判定条件", c.basis),
                  tipPair("本次事实", c.observed),
                  tipPair("核对说明", c.note || c.actual),
                ),
              ),
            "link",
          ),
          c.expected,
          c.actual,
          c.pass ? "一致" : "待核查",
        ]),
        "ev-table",
      ),
    );
  }
  if (d.vehicles) {
    body.append(
      head("三表回读结果"),
      subtitle(
        d.vehicles +
          " 辆车，" +
          d.orders +
          " 张工单，" +
          d.faults +
          " 条故障记录。按本次策略，" +
          d.generalized +
          " 张工单的版本已泛化，" +
          d.suppressed +
          " 辆车的车型已置空。",
      ),
      subtitle(d.reconciled ? "字段、代号与处理记录对账通过，保留仅限内审约束。" : "对账有差异，请回查。"),
    );
  }
  if (d.frames) {
    body.append(
      head("目标连续性", subtitle("相同轨迹内统计")),
      table(
        ["类别", "轨迹数", "全程未检出", "补遮有效目标帧", "最长连续漏遮"],
        ["face", "plate"].map((k) => [
          display(k),
          d[k].tracks,
          d[k].never_detected_tracks,
          d[k].gap_gain,
          d[k].longest_unmasked_run + " 帧",
        ]),
        "ev-table",
      ),
    );
  }
  return body;
}
const tipPair = (title, value) => el("div", "", el("strong", "", title), el("p", "", value));
export function results(r, backtrace) {
  const metrics = { ...r.metrics, ...maskMetrics(r) };
  const focus =
    !metrics.classification?.total && metrics.rows?.total
      ? ["redaction", "uncovered", "rows", "held"]
      : keys[r.set.kind];
  const main = focus.filter((k) => metrics[k]?.total);
  for (const [k] of applicable(r)) if (main.length < 4 && !main.includes(k)) main.push(k);
  if (!main.length) main.push(...keys[r.set.kind].filter((k) => metrics[k]).slice(0, 3));
  const cards = el(
    "div",
    "ev-kpis",
    main.map((k) => {
      const m = metrics[k];
      return el(
        "div",
        "ev-kpi" + (m.higher === false && m.count ? " caution" : ""),
        el("span", "", m.name),
        el("strong", "", rate(m)),
        el("small", "", m.total ? ratio(m) : "无适用样本"),
      );
    }),
  );
  const other = Object.entries(metrics).filter(([k]) => !main.includes(k));
  const panel = el(
    "section",
    "",
    cards,
    el(
      "div",
      "between ev-version",
      subtitle("版本 " + signature(r) + " · " + r.strategy),
      r.failed
        ? button("回查 " + r.failed + " 个失败样本", backtrace, "link", "right")
        : el("span", "ev-good", "本次未发现失败样本"),
    ),
  );
  if (r.details.observe)
    panel.prepend(
      notice("仅核对指定实体", r.details.observe + " 条文本仅有部分适用标注，不计入整条文本脱敏成功率。"),
    );
  const held = metrics.held,
    uncovered = metrics.uncovered;
  if (held?.total && held.total === held.count) {
    panel.prepend(
      notice(
        "本批敏感文本均已拦截",
        "没有自动输出，无法计算输出残留比例。转人工不计入自动脱敏成功。",
        "amber",
      ),
    );
  } else if (uncovered?.count) {
    panel.prepend(
      notice(
        "自动输出仍有未全遮实体",
        uncovered.count + " / " + uncovered.total + " 个标注实体未完整覆盖，请回查失败样本。",
        "amber",
      ),
    );
  }
  if (other.length) {
    panel.append(
      el(
        "div",
        "ev-metrics",
        other.map(([, m]) =>
          el(
            "div",
            "",
            el("span", "", m.name),
            el("strong", "", rate(m)),
            el("small", "", m.total ? ratio(m) : "无适用样本"),
          ),
        ),
      ),
    );
  }
  if (r.details.overmask) panel.append(subtitle(precisionNote(r.details.overmask)));
  else if (metrics.uncovered) panel.append(subtitle("此历史记录未统计文本误遮。"));
  panel.append(
    head("CPU 处理效率", subtitle(r.speed.units + " " + r.speed.unit)),
    speed(r),
    provenance(r),
    extra(r),
  );
  return panel;
}
function diffCell(n, higher) {
  const cls = n == null || n === 0 || higher == null ? "" : n > 0 === higher ? "ev-good" : "ev-warn";
  return el("strong", cls, calc(n));
}
const rateCell = (m) =>
  el("div", "ev-rate", el("strong", "", rate(m)), el("small", "", m.total ? ratio(m) : "无分母"));
export function compareResults({ base: a, result: b, comparison: c }, review) {
  const nodes = el(
    "section",
    "",
    head(c.mode, subtitle("对比值减基准值 · 百分点")),
    el(
      "div",
      "ev-comparison",
      ...Object.entries(c.differences).map(([key, n]) => {
        const btn = button("", () => review(key), "ev-change " + key);
        btn.disabled = !n;
        btn.append(el("span", "", reasons[key]), el("strong", "", n));
        return btn;
      }),
    ),
  );
  const tableRows = Object.entries(b.metrics).map(([k, m]) => [
    m.name,
    rateCell(a.metrics[k]),
    rateCell(m),
    diffCell(c.points[k], m.higher),
  ]);
  const am = maskMetrics(a),
    bm = maskMetrics(b);
  const measuredCell = (m) => (m ? rateCell(m) : "未统计");
  if (a.details.overmask || b.details.overmask) {
    for (const [k, labelText] of Object.entries(extraLabels))
      tableRows.push([
        labelText,
        measuredCell(am[k]),
        measuredCell(bm[k]),
        diffCell(c.overmask_points[k], false),
      ]);
  }
  const ag = groupRates(a),
    bg = groupRates(b);
  const byKind = Object.entries(bg)
    .filter(([k]) => ag[k])
    .map(([k, g]) => [
      display(k),
      rateCell(ag[k]),
      rateCell(g),
      diffCell(ag[k].total && g.total ? 100 * (g.count / g.total - ag[k].count / ag[k].total) : null, false),
    ]);
  nodes.append(
    table(["指标", "基准记录", "对比记录", "变化值"], tableRows, "ev-table"),
    subtitle("分母变化时请同时核对计数。程序摘要发生变化只表明代码不同，不能单独解释效果变化。"),
    ...(byKind.length
      ? [
          head("各类别未全遮情况", subtitle("未全遮实体 / 自动输出实体")),
          table(["类别", "基准记录", "对比记录", "变化值"], byKind, "ev-table"),
        ]
      : []),
    head("运行环境与效率"),
    table(
      ["项目", "基准记录", "对比记录"],
      [
        ["程序版本", signature(a), signature(b)],
        ["策略", a.strategy, b.strategy],
        ["CPU 秒", numeric(a.speed.cpu_s, 4), numeric(b.speed.cpu_s, 4)],
        ["墙钟秒", numeric(a.speed.wall_s, 4), numeric(b.speed.wall_s, 4)],
        ["毫秒/" + b.speed.unit, numeric(a.speed.cpu_ms, 4), numeric(b.speed.cpu_ms, 4)],
        [b.speed.unit + "/秒", numeric(a.speed.throughput), numeric(b.speed.throughput)],
      ],
      "ev-table",
    ),
  );
  if (c.environment_changed)
    nodes.append(notice("运行环境存在差异", "建议在一致环境下再次评测后比较处理效率。"));
  nodes.append(provenance(b));
  return nodes;
}
function diagram(d) {
  const canvas = el("canvas", "ev-canvas");
  canvas.setAttribute("aria-label", "标注框与实际遮盖框位置对照，不含原始图像");
  const scale = Math.min(840 / d.width, 480 / d.height);
  canvas.width = Math.max(1, Math.round(d.width * scale));
  canvas.height = Math.max(1, Math.round(d.height * scale));
  const ctx = canvas.getContext("2d");
  ctx.lineWidth = 2;
  for (const [field, color] of [
    ["masks", "#1162cf"],
    ["truth", "#cd5200"],
  ]) {
    ctx.strokeStyle = color;
    ctx.setLineDash(field === "truth" ? [6, 4] : []);
    for (const [, x, y, right, bottom] of d[field]) {
      const box = [x * scale, y * scale, (right - x) * scale, (bottom - y) * scale];
      if (field === "masks") {
        ctx.fillStyle = "#2d83f82e";
        ctx.fillRect(...box);
      }
      ctx.strokeRect(...box);
    }
  }
  return el(
    "div",
    "",
    canvas,
    subtitle(
      "橙色虚线为标注，蓝色为实际遮盖。图中不含原始像素。" + (d.partial ? "仅展示前 64 个遮盖框。" : ""),
    ),
    el(
      "details",
      "ev-guide",
      el("summary", "", "查看原始坐标范围"),
      ...["truth", "masks"].map((k) =>
        tipPair(
          k === "truth" ? "预期位置" : "实际位置",
          d[k].map(([kind, ...box]) => display(kind) + " [" + box.join(", ") + "]").join("、") || "未发现",
        ),
      ),
    ),
  );
}
function inspect(row) {
  const detail = el(
    "div",
    "ev-form",
    tipPair("失败原因", row.reason),
    tipPair("预期", row.expected),
    tipPair(row.change === "fixed" ? "基准记录" : "实际", row.actual),
  );
  if (row.overmasked) detail.append(tipPair("误遮的原文区间", row.overmasked));
  if (row.uncovered) detail.append(tipPair("未全遮的标注区间", row.uncovered));
  if (row.previous) detail.append(tipPair("基准记录", row.previous));
  if (row.diagram) detail.append(diagram(row.diagram));
  detail.append(subtitle("仅显示编号、类别和位置。请以原测试集对应的标注行回查。"));
  modal("样本 " + row.key + (row.frame != null ? " · 帧 " + row.frame : ""), detail);
}

export function failures(context, group, back) {
  const reason = select({ "": "全部原因" }),
    category = select({ "": "全部类别" }),
    query = input("如 T0001", "", "search");
  const list = el("div", ""),
    box = el("div", "ev-failures");
  let stamp = 0;
  async function search(page = 1) {
    const current = ++stamp;
    try {
      const data = await request("evaluation/failures", {
        ...context,
        filters: { group, reason: reason.value, label: category.value, query: query.value, page },
      });
      if (current !== stamp || !box.isConnected) return;
      if (reason.options.length === 1) {
        for (const [k, n] of Object.entries(data.reasons)) reason.add(new Option(k + " · " + n, k));
        if (data.overmask_count) reason.add(new Option("含误遮字符 · " + data.overmask_count, "含误遮字符"));
      }
      if (category.options.length === 1) for (const k of data.labels) category.add(new Option(display(k), k));
      const pages = Math.max(1, Math.ceil(data.total / data.size));
      const prev = button("上一页", () => search(page - 1), "outline"),
        next = button("下一页", () => search(page + 1), "outline");
      prev.disabled = page === 1;
      next.disabled = page === pages;
      list.replaceChildren(
        data.total
          ? table(
              ["样本编号", "失败原因", "预期与实际", "操作"],
              data.items.map((r) => [
                el("div", "", el("strong", "", r.key), r.frame != null ? subtitle("帧 " + r.frame) : null),
                r.reason,
                el("div", "ev-preview", el("p", "", r.expected), subtitle(r.actual)),
                button("回查", () => inspect(r), "link", "eye"),
              ]),
              "ev-table",
            )
          : notice("无匹配的失败样本", "请核对当前版本和筛选条件。"),
        el(
          "div",
          "between ev-pager",
          tipCount(data.total),
          el("div", "row", prev, el("span", "", page + " / " + pages), next),
        ),
      );
    } catch (e) {
      if (current === stamp) list.replaceChildren(notice("回查失败", e.message, "red"));
    }
  }
  const tipCount = (n) => subtitle("共 " + n + " 个样本");
  query.maxLength = 48;
  query.onkeydown = (e) => {
    if (e.key === "Enter") search();
  };
  reason.onchange = category.onchange = () => search();
  box.append(
    head(reasons[group], context.base ? button("返回对比", back, "link") : null),
    el(
      "div",
      "ev-filters",
      field("失败原因", reason),
      field("目标类别", category),
      field("样本编号", query),
      button("查询", () => search(), "outline", "search"),
    ),
    subtitle(
      "F 字段、T 文本、S 模拟车辆、M 图片或视频帧、R 分级条件。编号从 1 开始，视频帧号与文本区间从 0 开始。",
    ),
    list,
  );
  search();
  return box;
}

export function report({ result: r, base, comparison }) {
  const lines = ["# 效果评测摘要", "", "数据来源与范围以本机测试集登记为准。仅含指标，无原始内容。", ""];
  for (const record of [base, r].filter(Boolean)) {
    const v = record.version,
      s = record.speed;
    lines.push(
      "## " + (record === base ? "基准" : "本次") + "记录",
      "",
      "北京时间 " + fmt(record.created, true) + "，策略为" + record.strategy + "。",
      "",
      "- 工具 " + v.toolkit + " · " + v.source,
      "- 样本 " + record.digest,
      "- 输入 " + record.input_digest,
      "- 指标 " + v.metric_version + " · " + v.system + " / " + v.arch + " · Python " + v.python,
      ...(v.policy ? ["- 规则包 " + v.policy] : []),
      ...(record.details.models
        ? [
            "- OpenCV " + record.details.opencv + " · " + record.details.threads + " 线程",
            "- 权重版本 " + record.details.models.revision,
            ...Object.entries(record.details.models.sha256).map(
              ([id, digest]) => "- 模型 " + id + " · " + digest,
            ),
          ]
        : []),
      "- 失败样本 " + record.failed + " 个",
      "- 处理量 " + s.units + " " + s.unit + "，平均 CPU 时间 " + s.cpu_ms + " 毫秒/" + s.unit,
      "- CPU " + s.cpu_s + " 秒，墙钟 " + s.wall_s + " 秒，" + s.throughput + " " + s.unit + "/秒",
      "",
      "| 指标 | 计数 / 分母 | 比例 |",
      "| --- | ---: | ---: |",
    );
    for (const m of Object.values({ ...record.metrics, ...maskMetrics(record) }))
      lines.push("| " + m.name + " | " + ratio(m) + " | " + rate(m) + " |");
    lines.push("");
    if (record.details.overmask) lines.push(precisionNote(record.details.overmask), "");
    else if (record.metrics.uncovered) lines.push("此历史记录未统计文本误遮。", "");
    const grouped = Object.entries(groupRates(record));
    if (grouped.length) {
      lines.push("| 类别 | 未全遮 / 自动输出实体 | 未全遮率 | 转人工实体 |", "| --- | ---: | ---: | ---: |");
      for (const [k, m] of grouped)
        lines.push(
          "| " +
            display(k) +
            " | " +
            ratio(m) +
            " | " +
            rate(m) +
            " | " +
            numeric(record.groups[k].held) +
            " |",
        );
      lines.push("");
    }
    if (record.details.observe)
      lines.push("其中 " + record.details.observe + " 条仅核对指定实体，不计入整条脱敏成功率。", "");
    if (record.metrics.held?.total && record.metrics.held.count === record.metrics.held.total)
      lines.push("需要检查的敏感文本全部转人工，没有自动输出。未全遮比例无分母。", "");
    if (record.details.vehicles)
      lines.push(
        "三表回读中，" +
          record.details.generalized +
          " 张工单的版本已泛化，" +
          record.details.suppressed +
          " 辆车的车型已置空。",
        "",
      );
  }
  if (comparison) {
    lines.push("## " + comparison.mode, "", "差值为对比记录减去基准记录，分母变化时请同时核对计数。", "");
    if (comparison.environment_changed) lines.push("运行环境发生变化，耗时不可直接归因于算法。", "");
    for (const [k, n] of Object.entries(comparison.differences)) lines.push("- " + reasons[k] + " " + n);
    for (const [k, n] of Object.entries(comparison.points))
      if (n != null) lines.push("- " + r.metrics[k].name + " " + calc(n) + " 个百分点");
    for (const [k, n] of Object.entries(comparison.overmask_points))
      if (n != null) lines.push("- " + extraLabels[k] + " " + calc(n) + " 个百分点");
  }
  lines.push("", "## 统计口径", "", method(r), "", reading, "", "结果仅反映本批样本，不构成合规结论。");
  downloadMarkdown({ filename: "VDC-效果评测-" + r.id.slice(-8) + ".md", markdown: lines.join("\n") + "\n" });
}
