// Source rows are loaded separately from the case, only for its assigned reviewer.
import { badge, button, el, errorText, fmt, idLabel, notice, request, select, title } from "./ui.js";
import { qty } from "./alerts.js";
import { comparison } from "./scale-comparison.js";

const milestones = { triggered: "首次触发", escalated: "追加达线", reopened: "重开时", resolve: "处置时" };
function measure(label, amount, unit) {
  return el("div", "source-number", el("span", "note", label), el("strong", "", qty(amount, unit)));
}

function rowView(row, t, ctx, unit, media) {
  const report = ["linked", "separate"].includes(row.report);
  return el(
    "article",
    "source-row",
    el(
      "div",
      "between",
      el(
        "div",
        "row",
        badge(row),
        el("strong", "", title(row)),
        el("span", "note", idLabel(row) + " · V" + row.generation),
      ),
      el(
        "div",
        "row",
        button("查看任务", () => ctx.openSource(t, row), "link", "right"),
        report
          ? button("内审报告", () => ctx.openSource(t, row, true), "outline source-report", "file")
          : null,
      ),
    ),
    el("p", "source-basis", el("span", "source-ref", "批次代号 " + row.ref), row.basis + "。"),
    el(
      "div",
      "source-numbers",
      measure(media ? "本批上传" : "本批去重后", row.quantity, unit),
      row.within ? measure("批内同内容", row.within, unit) : null,
      measure(media ? "与前批内容相同" : "与前批重复", row.overlap, unit),
      measure(media ? "新增内容" : "去重新增", row.added, unit),
      measure(media ? "内容去重累计" : "去重累计", row.cumulative, unit),
    ),
    row.report === "separate"
      ? el("p", "note", "原内审报告没有可核对的本单记录，统计参与情况不回写原报告。")
      : null,
    row.report === "unavailable" ? el("p", "source-alert", "归档依据需核验，已暂停内审报告下载。") : null,
  );
}

function content(data, t, ctx, load) {
  if (data.coverage === "legacy")
    return [notice("此时点未留存批次凭据", "仍可查看当时的触发或处置依据，无法按当前任务还原历史明细。")];
  const step = t.events[data.point - 1];
  const sample = !step || step.event === "ended" ? t.current : data.point === 1 ? t.trigger : step.basis;
  const unit = sample.row.unit,
    media = ["source_images", "source_real_hours"].includes(data.metric);
  const subtotal = data.totals,
    limited = data.coverage === "limited";
  const lines = [
    el(
      "div",
      "between source-line",
      el(
        "p",
        "",
        data.as_of + " · " + t.label + " · 范围累计 ",
        el("strong", "", qty(sample.row.value, unit)),
      ),
      el("span", "source-count", "可核对 " + data.total + " 批"),
    ),
    limited && data.total
      ? el("p", "source-alert", "部分批次未展示。仅在可见批次之间核对重复量，下方小计不能代替范围累计。")
      : null,
    sample.row.uncertain ? el("p", "source-alert", sample.row.reason + "。") : null,
  ];
  if (!data.total)
    return [
      ...lines,
      el(
        "p",
        "note",
        limited ? "当前没有同时满足任务权限与版本核验要求的参与批次。" : "该时点没有计入这项指标的批次。",
      ),
    ];
  const totals = el(
    "div",
    "source-numbers source-totals",
    measure(media ? "可见上传总量" : "各批去重数之和", subtotal.quantity, unit),
    measure(media ? "内容重复量" : "跨批重复", subtotal.overlap + (subtotal.within || 0), unit),
    measure(media ? "内容去重参考值" : "可见去重小计", subtotal.unique, unit),
  );
  const note = media
    ? "预警按上传总量计算。字节相同只作核对线索，需区分重传与独立采集。批内重复先单列，同一份内容不重复扣减。"
    : "按任务创建顺序核对。先在批内去重，再与此前全部可见批次比较。新增量用于说明统计构成，不能据此认定单笔任务触发预警。";
  lines.push(totals, el("p", "note", note), ...data.items.map((row) => rowView(row, t, ctx, unit, media)));
  if (data.pages > 1) {
    const earlier = button("上一页", () => load(data.page - 1), "outline");
    const later = button("下一页", () => load(data.page + 1), "outline");
    earlier.disabled = data.page <= 1;
    later.disabled = data.page >= data.pages;
    lines.push(
      el(
        "div",
        "between",
        earlier,
        el("span", "note", "第 " + data.page + " / " + data.pages + " 页"),
        later,
      ),
    );
  }
  return lines;
}

export function sourcePanel(t, ctx) {
  const choices = t.live ? { 0: "当前统计" } : {};
  const multiple = t.events.filter((e) => e.event === "resolve").length > 1;
  let count = 0,
    resolved = 0;
  t.events.forEach((e, i) => {
    if (milestones[e.event]) {
      let label = milestones[e.event];
      if (e.recheck) label = "第 " + ++count + " 次重开" + (e.event === "escalated" ? " · 追加达线" : "");
      if (multiple && e.event === "resolve") label = "第 " + ++resolved + " 次处置";
      choices[i + 1] = label + " · " + fmt(e.at, true);
    }
    if (e.event === "ended" && !t.live && t.current) choices[i + 1] = "结束时 · " + fmt(e.at, true);
  });
  const saved = ctx.sourcePosition;
  const position = (ctx.sourcePosition = {
    point: saved && Object.hasOwn(choices, saved.point) ? saved.point : Number(Object.keys(choices)[0]),
    page: saved?.seq === t.seq ? saved.page : 1,
    expanded: !!saved?.expanded,
    comparing: !!saved?.comparing,
    seq: t.seq,
  });
  const choice = select(choices, position.point);
  choice.setAttribute("aria-label", "核对统计时点");
  const result = el("div", "source-results");
  result.setAttribute("aria-live", "polite");
  const compare = comparison(t, position, (point, page = 1, ref = null) => {
    choice.value = String(point);
    return load(page, { ref });
  });
  const panel = el(
    "details",
    "scale-sources",
    el(
      "summary",
      "",
      el("strong", "", "参与统计的任务与去重明细"),
      el("span", "note", "仅列本人有权查看的任务"),
    ),
    el(
      "div",
      "between source-selector",
      el("label", "row", el("span", "muted", "核对时点"), choice),
      el(
        "div",
        "row",
        compare.toggle,
        button("重新核对", () => reload(1), "link", "refresh"),
      ),
    ),
    compare.area,
    result,
  );
  let latest = 0;
  async function load(page, locate = null) {
    const ticket = ++latest;
    position.point = Number(choice.value);
    position.page = page;
    compare.markSelection();
    result.replaceChildren(el("p", "note", "正在核对统计依据和任务权限…"));
    const relevant = () => panel.isConnected && panel.open && ticket === latest;
    try {
      const data = await request("tasks/" + t.id + "/sources", {
        seq: t.seq,
        revision: null,
        point: position.point,
        page,
      });
      if (!relevant()) return;
      const index = locate?.ref ? data.items.findIndex((row) => row.ref === locate.ref) : -1;
      if (locate?.ref && index < 0) {
        compare.refresh();
        result.replaceChildren(
          notice(
            "可核对批次已变化",
            "请重新对比时点并按批次代号核对。",
            "amber",
            button("重新核对来源", () => reload(1), "outline", "refresh"),
          ),
        );
        return;
      }
      result.replaceChildren(...content(data, t, ctx, load).filter(Boolean));
      if (locate) {
        const target = index < 0 ? result : result.querySelectorAll(".source-row")[index];
        if (index >= 0) target.classList.add("is-target");
        target.tabIndex = -1;
        target.focus({ preventScroll: true });
        target.scrollIntoView({ block: index < 0 ? "start" : "center" });
      }
    } catch (e) {
      if (relevant())
        result.replaceChildren(
          notice(
            "暂时无法核对来源批次",
            errorText(e),
            "amber",
            button(
              "刷新预警",
              () => {
                position.page = 1;
                return ctx.load(true);
              },
              "outline",
              "refresh",
            ),
          ),
        );
    }
  }
  function reload(page) {
    compare.refresh();
    load(page);
  }
  choice.onchange = () => load(1);
  panel.ontoggle = () => {
    if (!panel.isConnected) return;
    position.expanded = panel.open;
    if (panel.open) reload(position.page);
    else {
      ++latest;
      compare.clear();
      result.replaceChildren();
    }
  };
  panel.addEventListener("sourceschange", () => {
    if (panel.open) reload(position.page);
  });
  panel.open = position.expanded;
  function showChanges(point) {
    position.comparing = true;
    position.page = 1;
    choice.value = String(point);
    if (panel.open) reload(1);
    else panel.open = true;
    compare.toggle.focus({ preventScroll: true });
    panel.scrollIntoView({ block: "start" });
  }
  return { panel, showChanges };
}
