// Read-only review of the same scoped differences that appear in both exports.
import { button, el, errorText, fmt, notice, request } from "./ui.js";
import { qty } from "./alerts.js";
import { impactSummary } from "./task-impact.js";

function signed(amount, unit) {
  if (amount == null) return "待核实";
  return (amount > 0 ? "+" : amount < 0 ? "−" : "") + qty(Math.abs(amount), unit);
}

function moment(p, index, media, unit, inspect) {
  const amount = p.totals;
  const card = button("", () => inspect(p.point), "comparison-point");
  card.dataset.point = String(p.point);
  card.setAttribute("aria-label", "核对" + p.label + "的批次");
  const date = p.at ? fmt(p.at, true) : p.as_of;
  const coverage =
    p.coverage === "legacy"
      ? "未留存批次凭据"
      : !amount
        ? "无可核对批次"
        : (media ? "内容去重参考值 " : "可见去重小计 ") + qty(amount.unique, unit);
  card.append(
    el("span", "between", el("strong", "", p.label), el("span", "comparison-jump", "查看批次 ›")),
    el("span", "note", date),
    el("span", "comparison-total", qty(p.amount, unit)),
    el("span", "comparison-delta", index ? "较上一时点 " + signed(p.delta, unit) : "首次触发基准"),
    el("span", "comparison-coverage", coverage),
    el("span", "note", amount ? p.count + " 批 · 跨批重复 " + qty(amount.overlap, unit) : "仅列范围统计"),
  );
  if (media && amount)
    card.append(
      el(
        "span",
        "note",
        "可见上传 " + qty(amount.quantity, unit) + " · 批内同内容 " + qty(amount.within, unit),
      ),
    );
  if (p.uncertain) card.append(el("span", "note", "统计依据待核实"));
  return card;
}

function difference(change, media, unit, locate) {
  const value = (x) => (x == null ? "—" : qty(x, unit));
  const kind = { in: "纳入统计", out: "退出统计", overlap: "重复量变化" }[change.kind];
  return el(
    "div",
    "between comparison-change",
    el(
      "div",
      "",
      el("strong", "", kind + " · " + change.ref + " · V" + change.generation),
      el("p", "note", "跨批重复 " + value(change.before) + " → " + value(change.after)),
    ),
    el(
      "div",
      "",
      el("strong", "", (media ? "上传量 " : "可见净变化 ") + signed(change.impact, unit)),
      media ? el("p", "note", "唯一内容 " + signed(change.content ?? 0, unit)) : null,
    ),
    button("定位批次", locate, "link locate-source", "right"),
  );
}

function overview(data, unit, inspect) {
  const points = data.points,
    media = ["source_images", "source_real_hours"].includes(data.metric),
    resolved = points.some((p) => p.event === "resolve");
  const summary = data.live
    ? "当前较触发时 " +
      signed(data.from_trigger, unit) +
      (resolved ? " · 较最近处置时 " + signed(data.from_resolution, unit) : "")
    : "本轮已结束，不再计算当前值";
  const changes = points
    .slice(1)
    .map((p, i) =>
      el(
        "div",
        "comparison-interval",
        el("strong", "muted", points[i].label + " → " + p.label),
        p.changes.length
          ? p.changes.map((x) =>
              difference(x, media, unit, () =>
                inspect(x.kind === "out" ? points[i].point : p.point, x.page, x.ref),
              ),
            )
          : el("p", "note", p.comparable ? "可核对批次及重复量未变。" : "缺少可比明细，无法核对批次变化。"),
      ),
    );
  return el(
    "div",
    "comparison-view",
    el("div", "between", el("strong", "", "范围累计对比"), el("strong", "comparison-summary", summary)),
    el(
      "div",
      "comparison-moments",
      points.map((p, i) => moment(p, i, media, unit, inspect)),
    ),
    resolved ? null : el("p", "note", "尚无人工处置记录。"),
    points.some((p) => p.coverage !== "complete")
      ? el(
          "p",
          "source-alert",
          "部分时点缺少可核对的批次。仅在可见批次之间去重，不能据此解释整个授权范围的变化。",
        )
      : null,
    impactSummary(data, inspect),
    changes.length ? el("div", "comparison-changes", el("strong", "", "批次变化与累计影响"), changes) : null,
    el(
      "p",
      "note",
      media
        ? "预警按上传总量计算，内容去重只作参考。"
        : "只计算相邻时点新出现或不再出现的标识。批次间分摊的变化可能不影响去重总量。",
    ),
  );
}

export function comparison(t, position, inspect) {
  const area = el("div", "source-comparison");
  area.setAttribute("aria-live", "polite");
  area.hidden = true;
  let serial = 0;
  const toggle = button(
    "对比统计时点",
    () => {
      position.comparing = !position.comparing;
      refresh();
    },
    "outline compare-sources",
  );
  toggle.setAttribute("aria-expanded", "false");
  function clear() {
    ++serial;
    area.replaceChildren();
    area.hidden = true;
    toggle.textContent = "对比统计时点";
    toggle.setAttribute("aria-expanded", "false");
  }
  function markSelection() {
    for (const card of area.querySelectorAll(".comparison-point")) {
      if (card.dataset.point === String(position.point)) card.setAttribute("aria-current", "step");
      else card.removeAttribute("aria-current");
    }
  }
  async function refresh() {
    if (!position.comparing) return clear();
    const ticket = ++serial;
    toggle.textContent = "收起对比";
    toggle.setAttribute("aria-expanded", "true");
    area.hidden = false;
    area.replaceChildren(el("p", "note", "正在核对各时点的批次版本…"));
    const active = () => ticket === serial && area.isConnected && area.closest("details")?.open;
    try {
      const data = await request("tasks/" + t.id + "/comparison", { seq: t.seq, revision: null });
      if (active()) {
        area.replaceChildren(overview(data, t.trigger.row.unit, inspect));
        markSelection();
      }
    } catch (e) {
      if (active()) area.replaceChildren(notice("暂时无法对比统计时点", errorText(e), "amber"));
    }
  }
  return { area, toggle, refresh, clear, markSelection };
}
