// Server-filtered results contain no comments, file contents or contributor identifiers.
import {
  badge,
  button,
  confirmScaleReport,
  el,
  errorText,
  field,
  fmt,
  idLabel,
  input,
  notice,
  request,
  select,
  status,
} from "./ui.js";
import { qty, scenes } from "./alerts.js";
import { outcomes } from "./scale.js";

const states = Object.fromEntries(
  Object.entries(status)
    .filter(([k]) => k.startsWith("SCALE_"))
    .map(([k, v]) => [k, v[0]]),
);
const initial = { scope: "", scene: "", state: "", by: "created", start: "", end: "", batch: "formal" };

function card(t, open) {
  const completed = t.state === "SCALE_CLOSED";
  const item = el(
    "article",
    "audit-entry",
    el(
      "div",
      "between",
      el(
        "div",
        "row",
        badge(t),
        t.resolved && !completed && t.live ? el("strong", "muted", "再次复核") : null,
        el("strong", "", t.label),
        el("span", "audit-amount", "触发值 " + qty(t.value, t.unit)),
      ),
      button("查看记录", () => open(t.id), "link", "right"),
    ),
    el("div", "audit-scope", t.scope_name + " · " + t.scope + " / " + scenes[t.scene]),
    el(
      "div",
      "audit-moments",
      el("div", "", el("span", "note", "首次触发"), el("time", "", fmt(t.created, true))),
      el(
        "div",
        "",
        el("span", "note", t.resolved && !completed ? "上次处置" : "处置结果"),
        el(
          "strong",
          "",
          t.decision ? outcomes[t.decision] : t.state === "SCALE_ENDED" ? "自动结束" : "尚未处置",
        ),
        t.resolved ? el("time", "note", fmt(t.resolved, true)) : null,
      ),
      el(
        "div",
        "",
        el("span", "note", "复核记录"),
        el("span", "", "补充材料 " + t.materials + " 次 · 意见 " + t.opinions + " 条"),
      ),
    ),
    el(
      "div",
      "note audit-id",
      "预警单 " + idLabel(t) + " · 版本 " + t.seq + (t.live ? "" : " · 本轮统计已结束"),
    ),
  );
  item.dataset.state = t.state;
  return item;
}

export function auditController(show, home, open) {
  let last = null;
  return function browse(restore = false) {
    const starting = restore && last ? last.filters : initial;
    let batch = starting.batch,
      serial = 0,
      result = null;
    const scope = select({ "": "全部经办范围" }, "");
    if (starting.scope) scope.add(new Option(starting.scope, starting.scope, true, true));
    const controls = {
      scope,
      scene: select({ "": "全部场景", ...scenes }, starting.scene),
      state: select({ "": "全部状态", ...states }, starting.state),
      by: select({ created: "首次触发", resolved: "最近处置" }, starting.by),
      start: input("", starting.start, "date"),
      end: input("", starting.end, "date"),
    };
    const message = el("div", "audit-message");
    message.setAttribute("role", "status");
    const list = el("div", "audit-list");
    const pager = el("div", "row audit-pager");
    const summary = el("div", "audit-summary");
    const switches = el("div", "row audit-batches");
    const category = (value) => (value === "exercise" ? "演练批次" : "正式批次");
    const clear = () => {
      batch = "formal";
      for (const [k, c] of Object.entries(controls)) c.value = initial[k];
      return run();
    };
    const exportAll = button(
      "导出查询结果",
      () => {
        const checked = result;
        if (!checked) return;
        const f = checked.filters;
        const range = f.scope ? scope.selectedOptions[0].textContent : "本人经办的全部范围";
        const chosen = [
          category(f.batch),
          range,
          scenes[f.scene] || "全部场景",
          states[f.state] || "全部状态",
        ];
        const by = f.by === "resolved" ? "最近处置" : "首次触发";
        const days = [f.start ? "自 " + f.start + " 起" : "", f.end ? "截至 " + f.end : ""].filter(Boolean);
        chosen.push(by + "（" + (days.join("，") || "日期不限") + "）");
        confirmScaleReport(
          chosen.join(" · ") +
            "。共 " +
            checked.total +
            " 张匹配的预警单，包含全部 " +
            checked.pages +
            " 页。",
          async () => {
            try {
              const exported = await request("scale-audit/report", {
                filters: checked.filters,
                snapshot: checked.snapshot,
              });
              if (panel.isConnected && result === checked) return exported;
            } catch (e) {
              if (e.status === 409) changed();
              throw e;
            }
          },
        );
      },
      "outline audit-export",
      "down",
    );
    const query = button("查询预警", () => run(), "primary", "search");
    const panel = el(
      "section",
      "audit-page",
      el(
        "div",
        "between audit-head",
        el("div", "", el("h2", "", "历史预警"), el("p", "note", "仅展示本人经办范围内的预警单 · 北京时间")),
        button("返回待办", home, "link"),
      ),
      switches,
      el(
        "div",
        "audit-filter",
        el(
          "div",
          "audit-grid",
          field("授权范围", controls.scope),
          field("业务场景", controls.scene),
          field("处理状态", controls.state),
          field("日期口径", controls.by),
          field("起始日期", controls.start),
          field("结束日期", controls.end),
        ),
        el(
          "div",
          "between",
          el("p", "note audit-hint"),
          el("div", "row", button("重置", clear, "link"), query),
        ),
      ),
      el("div", "between audit-results", summary, exportAll),
      message,
      list,
      pager,
    );
    const hint = panel.querySelector(".audit-hint");
    for (const [k, c] of Object.entries(controls)) {
      c.id = "audit-" + k;
      c.oninput = changed;
      c.onchange = changed;
      c.onkeydown = (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          run();
        }
      };
    }
    for (const k of ["formal", "exercise"]) {
      const b = button(
        category(k),
        () => {
          batch = k;
          return run();
        },
        "audit-tab",
      );
      b.dataset.batch = k;
      switches.append(b);
    }

    function resetResults() {
      serial++;
      result = null;
      exportAll.disabled = true;
      list.replaceChildren();
      pager.replaceChildren();
      summary.replaceChildren(el("strong", "", "查询结果"));
      message.replaceChildren();
      hint.textContent =
        controls.by.value === "resolved"
          ? "按最近一次人工处置日期查询，含起止当天。"
          : "按首次触发日期查询，含起止当天。";
    }
    function changed() {
      resetResults();
      message.replaceChildren(el("p", "note", "筛选条件已改变，请重新查询。"));
      query.disabled = false;
    }
    function pageView(data) {
      result = data;
      last = { filters: data.filters, page: data.page };
      scope.replaceChildren(new Option("全部经办范围", ""));
      for (const entry of data.scopes) scope.add(new Option(entry.name + " · " + entry.id, entry.id));
      scope.value = data.filters.scope;
      const counts = data.counts;
      const pending = counts.SCALE_REVIEW + counts.SCALE_MATERIAL + counts.SCALE_READY;
      summary.replaceChildren(
        el("strong", "", category(data.filters.batch) + " · " + data.total + " 张"),
        el(
          "span",
          "note",
          "未办结 " + pending + " · 已处理 " + counts.SCALE_CLOSED + " · 已结束 " + counts.SCALE_ENDED,
        ),
      );
      exportAll.disabled = !data.total;
      message.replaceChildren();
      if (!data.total) {
        list.append(
          el(
            "div",
            "watch-empty",
            el("strong", "", "没有符合条件的预警"),
            el(
              "p",
              "note",
              batch === "formal"
                ? "可调整日期、场景或状态。样例请切换到演练批次。"
                : "可调整筛选条件，或检查演练批次是否已经达线。",
            ),
          ),
        );
        return;
      }
      list.replaceChildren(...data.items.map((t) => card(t, open)));
      if (data.pages > 1) {
        const prev = button("上一页", () => run(data.page - 1, null, true), "outline"),
          next = button("下一页", () => run(data.page + 1, null, true), "outline");
        prev.disabled = data.page <= 1;
        next.disabled = data.page >= data.pages;
        pager.replaceChildren(prev, el("span", "note", "第 " + data.page + " / " + data.pages + " 页"), next);
      }
    }
    async function run(page = 1, restored = null, paging = false) {
      const moving = paging ? result.snapshot : null;
      resetResults();
      const token = serial;
      for (const b of switches.children) b.setAttribute("aria-pressed", String(b.dataset.batch === batch));
      const data = restored || Object.fromEntries(Object.entries(controls).map(([k, c]) => [k, c.value]));
      if (!controls.start.validity.valid || !controls.end.validity.valid) {
        message.replaceChildren(el("p", "history-warning", "请补全日期或清空日期条件。"));
        return;
      }
      if (data.start && data.end && data.start > data.end) {
        message.replaceChildren(el("p", "history-warning", "起始日期不能晚于结束日期。"));
        return;
      }
      query.disabled = true;
      message.replaceChildren(el("p", "note", "正在核对本人经办的预警记录…"));
      try {
        const params = new URLSearchParams({ ...data, batch, page });
        const response = await request("scale-audit?" + params);
        if (token !== serial || !panel.isConnected) return;
        if (moving && moving !== response.snapshot) {
          message.replaceChildren(
            notice("预警记录已变化", "请重新查询，核对最新匹配范围后再翻页或导出。", "amber"),
          );
          return;
        }
        pageView(response);
        if (moving) summary.scrollIntoView({ block: "start" });
      } catch (e) {
        if (token === serial && panel.isConnected)
          message.replaceChildren(notice("历史预警查询未完成", errorText(e), "amber"));
      } finally {
        if (token === serial) query.disabled = false;
      }
    }
    show(panel);
    return run(restore && last ? last.page : 1, starting);
  };
}
