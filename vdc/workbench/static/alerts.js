// Compliance sees only the aggregate projection from its own session.
import { $, button, el, errorText, field, notice, request, select, toast } from "./ui.js";

export const scenes = {
  service: "售后工单",
  product_test: "研发设计 · 产品测试",
  perception: "联网运行 · 车路感知",
};
const labels = {
  reached: "已达线",
  near: "接近预警线",
  review: "待核实",
  below: "未达预警线",
  count: "仅统计",
};
const priority = Object.keys(labels);
const refreshMs = 12000;
const n = (x) => x.toLocaleString("zh-CN", { maximumFractionDigits: 9 });
export function qty(x, unit) {
  if (x == null) return "待核实";
  if (unit === "小时" && x > 0 && x < 1 / 60) return x * 3600 < 0.001 ? "不足 1 毫秒" : n(x * 3600) + " 秒";
  return n(x) + " " + unit;
}
const count = (stats) => stats.reached + stats.near + stats.review;

function measureLine(row, source, line) {
  const level = line.level;
  const mark = source === "internal" ? "内部管理线" : line.code + " 规模条件";
  const bar = el("progress", "watch-bar");
  bar.max = line.limit;
  if (row.value != null) bar.value = Math.min(row.value, line.limit);
  const label = mark + " · " + qty(line.limit, row.unit);
  bar.setAttribute("aria-label", row.label + " · " + label);
  if (row.value == null) bar.hidden = true;
  const target =
    line.remaining === null
      ? "总量待核"
      : line.remaining > 0
        ? "距线 " + qty(line.remaining, row.unit)
        : source === "internal"
          ? "已达管理线"
          : "已达规模线";
  return el(
    "div",
    "watch-line " + level,
    el("div", "between", el("span", "", label), el("strong", "", target)),
    bar,
    el("p", "note", "从 " + qty(line.near, row.unit) + " 起提醒"),
  );
}

export function metric(key, row, link = null) {
  const tag = row.uncertain && ["reached", "near"].includes(row.level) ? " · 待核实" : "";
  const lines = el("div", "watch-lines");
  if (row.internal) lines.append(measureLine(row, "internal", row.internal));
  if (row.rule) lines.append(measureLine(row, "rule", row.rule));
  if (!row.rule && !row.internal) lines.append(el("p", "muted", "本项未配置内部管理线。"));
  const info = el(
    "div",
    "watch-value",
    el("span", "metric-name", row.label),
    el("strong", "metric-number", row.value == null ? "—" : qty(row.value, row.unit)),
    el("span", "watch-state " + row.level, labels[row.level] + tag),
    row.unique != null ? el("p", "note", "唯一内容 " + qty(row.unique, row.unit)) : null,
    link,
  );
  const hint = row.reason || row.reference;
  const item = el(
    "section",
    "watch-metric",
    info,
    lines,
    el("p", "watch-hint" + (row.uncertain ? " warn" : ""), hint),
  );
  item.dataset.indicator = key;
  item.dataset.level = row.level;
  return item;
}

function groupPanel(g, filter, linkFor) {
  const items = Object.entries(g.rows).filter(([, r]) => !filter || r.level === filter);
  if (!items.length) return null;
  items.sort((a, b) => priority.indexOf(a[1].level) - priority.indexOf(b[1].level));
  const head = el(
    "div",
    "watch-group-head",
    el("div", "between", el("h3", "", g.name), el("span", "scope-tag", scenes[g.scene])),
    el(
      "div",
      "watch-byline",
      g.scope +
        " · " +
        g.departments +
        " 个部门 · 已核验 " +
        g.batches +
        " 批 · 达到 " +
        g.near_percent +
        "% 开始提醒",
    ),
  );
  return el(
    "section",
    "watch-group",
    head,
    items.map(([key, row]) => metric(key, row, linkFor(g, key))),
    g.notes.length
      ? el(
          "div",
          "watch-notes",
          g.notes.map((t) => el("p", "", t)),
        )
      : null,
  );
}

function screen(back, refresh, linkFor) {
  let data = null,
    filter = "",
    demo = false;
  const stamp = el("p", "note", "正在核对本机记录…");
  const sample = button(
    "演练批次",
    () => {
      demo = !demo;
      filter = "";
      render();
    },
    "outline",
  );
  sample.id = "alert-sample";
  sample.hidden = true;
  const scope = select({ "": "全部授权范围" }, "");
  const scene = select({ "": "全部场景", ...scenes }, "");
  const filters = el("div", "watch-selects", field("授权范围", scope), field("业务场景", scene), sample);
  const controls = el("div", "watch-counts");
  const body = el("div", "watch-body");
  const caveat = el("p", "watch-context");
  const edit = button("刷新预警", refresh, "outline", "refresh");
  const panel = el(
    "section",
    "watch",
    el(
      "div",
      "watch-head between",
      el("div", "", el("h2", "", "累计规模预警"), stamp),
      el("div", "row", edit, button("返回待办", back, "link")),
    ),
    filters,
    caveat,
    controls,
    body,
    el(
      "details",
      "watch-help",
      el("summary", "", "统计和预警口径"),
      el(
        "p",
        "",
        "按同一企业授权范围、场景和已处理版本核算。工单车辆与境内采集车分开统计。主体按可核验的证件去重，年度人数只含当年已登记的实际出境批次。",
      ),
      el(
        "p",
        "",
        "视频时长按原始帧数和帧率核算。疑似重传按上传总量预警，同时显示按唯一文件计的规模。缺少主体标识、登记日期或完整采集车清单时须核对台账。",
      ),
      el(
        "p",
        "",
        "同一指标触及多条线只计一次。达线后系统向指定经办人派发复核待办。办理记录与规模值分开，处置完成后达线数仍反映当前规模。启用联动的范围需先完成预警复核才能通过合规审批。",
      ),
    ),
  );
  scope.onchange = scene.onchange = () => {
    filter = "";
    render();
  };
  const stats = {};
  for (const level of ["reached", "near", "review"]) {
    const amount = el("strong", "", "0");
    const b = button(
      "",
      () => {
        filter = filter === level ? "" : level;
        render();
      },
      "watch-count " + level,
    );
    b.dataset.filter = level;
    b.append(el("span", "", labels[level]), amount);
    stats[level] = { b, amount };
    controls.append(b);
  }
  function render() {
    if (!data) return;
    const used = data.groups.filter(
      (g) => (!scope.value || scope.value === g.scope) && (!scene.value || scene.value === g.scene),
    );
    const groups = used.filter((g) => g.exercise === demo);
    sample.hidden = !demo && !data.groups.some((g) => g.exercise);
    sample.textContent = demo ? "返回正式批次" : "演练批次 · " + count(data.demo_counts);
    sample.setAttribute("aria-pressed", String(demo));
    caveat.classList.toggle("sample", demo);
    caveat.textContent = demo
      ? "演练批次单独统计，样例不会增加正式预警数。"
      : "按授权范围汇总，每项指标只计一次。规模预警供复核使用，未判定其他适用条件。";
    const metrics = groups.flatMap((g) => Object.values(g.rows));
    for (const [level, { b, amount }] of Object.entries(stats)) {
      amount.textContent = String(metrics.filter((r) => r.level === level).length);
      b.setAttribute("aria-pressed", String(filter === level));
    }
    const nodes = groups.map((g) => groupPanel(g, filter, linkFor)).filter(Boolean);
    body.replaceChildren(
      ...(nodes.length
        ? nodes
        : [
            el(
              "div",
              "watch-empty",
              el("strong", "", groups.length ? "没有匹配的预警指标" : "暂无已处理批次"),
              el(
                "p",
                "muted",
                groups.length
                  ? "再次点击所选状态即可查看全部指标。"
                  : "业务确认范围并完成处理后，符合条件的批次会自动汇总。",
              ),
            ),
          ]),
    );
  }
  function update(next, message) {
    data = next;
    stamp.textContent = message;
    controls.hidden = filters.hidden = caveat.hidden = !data;
    if (!data) {
      body.replaceChildren(notice("预警暂不可用", "请重新刷新，暂不显示上次的汇总结果。", "amber"));
      return;
    }
    if (scope.options.length === 1)
      for (const g of data.scopes) scope.add(new Option(g.name + " · " + g.id, g.id));
    render();
  }
  controls.hidden = filters.hidden = caveat.hidden = true;
  return { panel, update, render };
}

export function alertController(open, back, linkFor) {
  const launch = $("alerts"),
    badge = $("alert-count");
  let ui = null,
    bound = null,
    enabled = false,
    active = null,
    last = 0,
    snapshot = null,
    text = "",
    prior = "";
  function paintTask() {
    if (!bound?.host.isConnected) return;
    const { host, scope, scene, demo } = bound;
    const group = snapshot?.groups.find((g) => g.scope === scope && g.scene === scene && g.exercise === demo);
    const signature = JSON.stringify(group ?? !!snapshot);
    if (bound.signature === signature) return;
    bound.signature = signature;
    const rows = group ? Object.values(group.rows) : [];
    const levels = rows.map((r) => r.level);
    const label = ["reached", "near", "review"]
      .map((k) => [labels[k], levels.filter((level) => level === k).length])
      .filter(([, amount]) => amount)
      .map(([name, amount]) => name + " " + amount + " 项")
      .join(" · ");
    const status = group ? label || "暂无预警" : snapshot ? "暂无可汇总批次" : "汇总暂不可用";
    const reasons = [];
    if (rows.some((r) => r.rule?.level === "reached")) reasons.push("规则规模条件");
    if (rows.some((r) => r.internal?.level === "reached")) reasons.push("内部管理线");
    const summary = el(
      "summary",
      "",
      "本范围规模预警 · " +
        (demo ? "演练批次 · " : "") +
        status +
        (reasons.length ? " · 触及" + reasons.join("和") : ""),
    );
    host.dataset.level = group?.level || "review";
    host.replaceChildren(summary);
    if (group) host.append(groupPanel(group, "", linkFor));
    host.append(el("p", "note", "显示本范围同场景的当前累计值。请单独核对本任务采用的历史版本和适用条件。"));
  }
  function refresh() {
    if (!enabled || active) return active;
    active = (async () => {
      try {
        const data = await request("alerts");
        const stats = data.counts,
          current = count(stats);
        const latest = JSON.stringify(
          data.groups
            .filter((g) => !g.exercise)
            .flatMap((g) =>
              Object.entries(g.rows)
                .filter(([, r]) => Object.hasOwn(stats, r.level))
                .map(([key, r]) => [g.scope, g.scene, key, r.level]),
            )
            .sort(),
        );
        badge.textContent = String(current);
        badge.dataset.level = stats.reached
          ? "reached"
          : stats.near
            ? "near"
            : stats.review
              ? "review"
              : "none";
        launch.title =
          "已达线 " + stats.reached + " 项 · 接近 " + stats.near + " 项 · 待核实 " + stats.review + " 项";
        if (prior && prior !== latest && current && !ui?.panel.isConnected)
          toast("规模预警已更新 · " + launch.title);
        prior = latest;
        snapshot = data;
        text =
          "统计至 " +
          data.as_of +
          " · " +
          new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" }) +
          " 刷新（北京时间） · 每 12 秒自动核对";
      } catch (e) {
        snapshot = null;
        badge.textContent = "!";
        badge.dataset.level = "review";
        text = launch.title = errorText(e);
      } finally {
        last = Date.now();
        active = null;
      }
      if (ui?.panel.isConnected) ui.update(snapshot, text);
      paintTask();
    })();
    return active;
  }
  launch.onclick = () => {
    if (!enabled) return;
    if (!ui?.panel.isConnected) {
      ui = screen(back, refresh, linkFor);
      open(ui.panel);
      if (snapshot) ui.update(snapshot, text);
    }
    refresh();
  };
  return {
    relink() {
      if (ui?.panel.isConnected) ui.render();
      if (bound?.host.isConnected) {
        bound.signature = null;
        paintTask();
      }
    },
    attach(t) {
      bound = null;
      if (!enabled || t.state !== "COMPLIANCE" || !t.authority) return;
      const host = el("details", "task-alert watch");
      $("desk").querySelector(".tabs")?.before(host);
      bound = {
        host,
        scope: t.authority.scope,
        scene: t.kind === "service" ? "service" : t.plan.scene,
        demo: !!t.plan.population.exercise,
      };
      paintTask();
      if (Date.now() - last > 1000) refresh();
    },
    start() {
      enabled = true;
      launch.hidden = false;
      refresh();
      setInterval(() => {
        if (!document.hidden) refresh();
      }, refreshMs);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden && Date.now() - last > 1000) refresh();
      });
    },
    refresh,
  };
}
