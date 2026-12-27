// Only the assigned reviewer receives a trigger snapshot. Contacts receive a separate projection.
import {
  $,
  badge,
  button,
  confirmScaleReport,
  el,
  field,
  fmt,
  icon,
  idLabel,
  input,
  modal,
  notice,
  select,
  tick,
} from "./ui.js";
import { metric, qty, scenes } from "./alerts.js";
import { sourcePanel } from "./scale-sources.js";

const captions = {
  triggered: "自动生成复核待办",
  escalated: "触及新的规模条件",
  reopened: "再次发起复核",
  ended: "本轮预警结束",
  request: "要求补充材料",
  withdraw: "撤回补件要求",
  opinion: "记录内部意见",
  material: "补充核查材料",
  resolve: "完成预警复核",
};
const endings = {
  below: "已核实的规模回落到门槛以下。",
  period: "原年度统计期间已结束。",
  removed: "该范围内已无参与统计的有效批次。",
};
export const outcomes = { verified: "已核实并处置", dismissed: "核实后排除" };
const time = (v) => fmt(v, true);
const value = (s) => (s ? qty(s.row.value, s.row.unit) : "暂无批次");
const reasons = {
  increase: "累计规模增加",
  decrease: "累计规模减少后仍达线",
  restored: "恢复可核验的达线统计",
  line: "新增达线条件",
};
function recheckText(e) {
  return "上次处置 " + qty(e.recheck.previous, e.basis.row.unit) + " → 重开时 " + value(e.basis);
}

function recheckBanner(t, sources) {
  if (!t.rechecks || !t.live || t.state === "SCALE_CLOSED") return null;
  const index = t.events.findLastIndex((e) => e.recheck);
  const event = t.events[index];
  const update =
    event.basis.row.value !== t.current.row.value
      ? "重开后统计又有变化，请核对当前累计值。"
      : "原处置记录已保留，请核对本次统计依据。";
  const box = notice(
    "第 " + t.rechecks + " 次重开 · " + reasons[event.recheck.cause],
    recheckText(event) + "。" + update,
    "amber",
    button("查看本次变化", () => sources.showChanges(index + 1), "outline", "right"),
  );
  box.classList.add("scale-recheck");
  return box;
}

function limits(s) {
  return s.lines
    .map(
      (k) =>
        (k === "internal" ? "内部管理线" : s.row[k].code + " 规模条件") +
        " " +
        qty(s.row[k].limit, s.row.unit),
    )
    .join("、");
}

function triggerText(start) {
  const { row, lines } = start;
  const hit = row.label + "累计 " + value(start) + "，达到" + limits(start) + "。";
  if (!row.rule) return hit + row.reference + "。";
  if (lines.includes("rule")) return hit + "规则口径为 " + row.reference + "。";
  return (
    hit +
    (row.uncertain ? "尚需核实 " : "触发时未达到 ") +
    row.rule.code +
    " 规模条件（" +
    qty(row.rule.limit, row.unit) +
    " 起）。"
  );
}

function figure(name, quantity, detail) {
  return el(
    "section",
    "scale-figure",
    el("span", "muted", name),
    el("strong", "", quantity),
    el("span", "note", detail),
  );
}

function evidence(t) {
  const start = t.trigger,
    latest = t.current;
  const when = time(t.created);
  const overview = el(
    "div",
    "scale-figures",
    figure("首次触发", value(start), when + " · 北京时间"),
    figure("当前累计", value(latest), latest ? "统计至 " + latest.as_of : "已结束"),
    figure("触发时的范围", start.departments + " 个部门", start.batches + " 批已核验记录"),
  );
  const cause = el(
    "div",
    "scale-cause",
    el("strong", "", icon("info"), "触发依据"),
    el("p", "", triggerText(start)),
    latest && limits(latest) && limits(latest) !== limits(start)
      ? el("p", "", "当前已达" + limits(latest) + "。")
      : null,
    start.row.uncertain ? el("p", "history-warning", start.row.reason) : null,
  );
  const detail = el(
    "details",
    "watch scale-comparison",
    el("summary", "", "查看统计口径与当前规模"),
    el("p", "note", "预警仅核对规模条件。请结合业务场景、来源完整性和其他适用条件复核。"),
    el("h4", "", "首次触发 · " + start.as_of),
    metric(t.metric, start.row),
    start.notes.map((n) => el("p", "note", n)),
  );
  if (latest)
    detail.append(
      el(
        "h4",
        "",
        "当前 · " + latest.as_of + " · " + latest.departments + " 个部门 · " + latest.batches + " 批",
      ),
      metric(t.metric, latest.row),
      ...latest.notes.map((n) => el("p", "note", n)),
    );
  return el(
    "section",
    "scale-basis",
    overview,
    cause,
    latest && latest.row.uncertain
      ? notice("当前依据待核实", latest.row.reason + "。暂时缺少依据不代表风险已解除。", "amber")
      : null,
    detail,
  );
}

function commentBox(label, hint) {
  const box = el("textarea", "case-comment");
  box.maxLength = 600;
  box.rows = 3;
  box.placeholder = hint;
  box.autocomplete = "off";
  return { field: field(label, box), read: () => box.value.trim().replace(/[\r\n]+/g, " ") };
}

function materials(t, ctx) {
  const comment = commentBox("材料说明", "说明已核对的范围、口径和结果，不粘贴原始信息");
  const file = input("", "", "file");
  file.className = "case-file";
  file.accept = ".txt,.csv,.md";
  const content = el(
    "div",
    "stack",
    comment.field,
    field("文本附件（可选）", file),
    el(
      "p",
      "note",
      "请填写说明或添加一份已脱敏的 UTF-8 纯文本材料。支持 TXT、CSV、MD，最多 32 KiB。仅保存文本和摘要，不保留文件名。",
    ),
  );
  async function send() {
    const data = {};
    if (comment.read()) data.comment = comment.read();
    if (file.files.length) {
      const chosen = file.files[0],
        type = chosen.name.split(".").pop().toLowerCase();
      if (!/\.(txt|md|csv)$/i.test(chosen.name) || !chosen.size || chosen.size > 32768)
        throw Error("请提供 32 KiB 以内的非空 TXT、CSV 或 MD 文件。");
      const contents = await chosen.arrayBuffer();
      try {
        data.file = { type, text: new TextDecoder("utf-8", { fatal: true }).decode(contents) };
      } catch {
        throw Error("请将文本材料另存为 UTF-8 编码。");
      }
    }
    if (!data.comment && !data.file) throw Error("请填写说明或添加文本附件。");
    return ctx.act(t, "material", data);
  }
  return { content, send };
}
function contactForm(t, ctx) {
  const upload = materials(t, ctx);
  return el(
    "section",
    "scale-editor stack",
    notice("补件要求", t.request, "amber"),
    el(
      "p",
      "note",
      "收到时间 " + time(t.requested) + "（北京时间）。提交后材料回到预警经办人，当前补件待办关闭。",
    ),
    upload.content,
    el("div", "row", button("提交补充材料", upload.send, "primary", "up")),
  );
}

function opinion(t, ctx, action) {
  const [title, label, help] = {
    opinion: ["记录复核意见", "保存意见", "内部意见仅供预警经办人查看，不会发送给补件联系人。"],
    request: [
      "要求补充材料",
      "发送补件要求",
      "此说明将发送给 " + t.contact + "。只写需要核实的事项，不填写跨部门数字、客户标识或其他申请内容。",
    ],
    withdraw: ["撤回补件要求", "确认撤回", "撤回后联系人不能再提交本次材料，预警将回到你的待办。"],
  }[action];
  const c = commentBox(
    action === "request" ? "补件要求" : action === "withdraw" ? "撤回原因" : "复核意见",
    "限 600 字，请勿填写原始敏感值",
  );
  modal(title, el("div", "stack", el("p", "note", help), c.field), label, () => {
    if (!c.read()) throw Error("请填写本次说明。");
    return ctx.act(t, action, { comment: c.read() });
  });
}
function finish(t, ctx) {
  const choice = select({ "": "请选择处置结论", ...outcomes }, "");
  const c = commentBox("复核意见", "请记录核实依据、处置动作和理由");
  const reopened = t.events.findLast((e) => e.recheck);
  const confirmed = tick(
    reopened
      ? "已核对上次处置以来的变化、最新统计口径和本轮材料。"
      : "已核对触发依据、最新统计口径和本轮材料。",
  );
  modal(
    "完成预警复核",
    el(
      "div",
      "stack",
      notice(
        t.label + " · 当前 " + value(t.current),
        (reopened ? recheckText(reopened) + "。历次处置记录将保留。" : "") +
          "本次处置不修改原始统计、自动分级或单笔审批结果。",
        "blue",
      ),
      field("处置结论", choice),
      c.field,
      confirmed.box,
    ),
    "确认处理",
    () => {
      if (!choice.value || !c.read() || !confirmed.i.checked)
        throw Error("请填写结论和复核意见，并确认已核对依据。");
      return ctx.act(t, "resolve", { decision: choice.value, checked: true, comment: c.read() });
    },
  );
}
function controls(t, ctx) {
  const can = (action) => t.allowed.includes(action);
  const resolved = t.events.findLast((e) => e.event === "resolve");
  if (t.state === "SCALE_CLOSED")
    return notice(
      "已完成复核 · " + outcomes[resolved.decision],
      !t.live
        ? "本轮统计已结束，处置记录和当时的依据仍可核对。"
        : t.deferred
          ? "当前依据不完整，暂缓判断是否重开。待核验批次不能作为回落依据。"
          : "处置依据已留存。后续累计规模变化且仍达线，或新增达线条件时，将在本单再次复核。",
      t.deferred ? "amber" : "green",
    );
  if (t.state === "SCALE_ENDED")
    return notice("本轮预警已结束", endings[t.events.at(-1).reason] + "历史记录仍可核对。");
  const pending = t.state === "SCALE_MATERIAL";
  return el(
    "section",
    "scale-editor",
    el(
      "div",
      "between",
      el("h3", "", pending ? "等待补充材料" : t.state === "SCALE_READY" ? "复核补充材料" : "办理预警"),
      el("span", "note", t.required ? "处理后仍需单独审批" : "本范围采用并行复核"),
    ),
    el(
      "p",
      "muted",
      pending
        ? "已向 " + t.contact + " 发送补件要求。收到材料后，待办会自动回到你这里。"
        : can("request")
          ? "可向 " + t.contact + " 要求补件，也可以自行记录核实依据。"
          : "此范围未指定补件联系人，可自行补充材料。",
    ),
    el(
      "div",
      "row scale-controls",
      can("resolve") ? button("完成复核", () => finish(t, ctx), "primary", "check") : null,
      can("request") ? button("要求补件", () => opinion(t, ctx, "request"), "outline", "file") : null,
      can("withdraw") ? button("撤回要求", () => opinion(t, ctx, "withdraw"), "outline") : null,
      button(
        "补充材料",
        () => {
          const m = materials(t, ctx);
          modal("补充材料", m.content, "保存材料", m.send);
        },
        "outline",
        "up",
      ),
      button("记录意见", () => opinion(t, ctx, "opinion"), "outline", "plus"),
    ),
  );
}

function eventRow(e, t) {
  const source = e.event === "triggered" ? t.trigger : e.basis;
  const f = e.file;
  return el(
    "li",
    "scale-event",
    el(
      "div",
      "between",
      el(
        "strong",
        "",
        e.recheck
          ? "再次发起复核 · " + reasons[e.recheck.cause]
          : captions[e.event] + (e.decision ? " · " + outcomes[e.decision] : ""),
      ),
      el("span", "note", (e.actor || "系统") + " · " + time(e.at)),
    ),
    e.comment ? el("p", "event-text", e.comment) : null,
    source
      ? el(
          "p",
          "note",
          (e.recheck
            ? recheckText(e)
            : (e.event === "resolve" ? "处理时" : "当时") + "累计 " + value(source)) +
            " · " +
            source.batches +
            " 批 · " +
            (limits(source) || "依据待核实"),
        )
      : null,
    e.reason ? el("p", "note", endings[e.reason]) : null,
    f
      ? el(
          "details",
          "case-attachment",
          el("summary", "", "查看附件 · " + f.type.toUpperCase() + " · " + f.bytes + " 字节"),
          el("pre", "", f.text),
          el("p", "note", "SHA-256 · " + f.sha256),
        )
      : null,
  );
}

export function verifyReport(records, linked = false) {
  const choose = input("", "", "file"),
    result = el("span", "note", "文件仅在本页核对，不上传。");
  choose.hidden = true;
  choose.accept = ".md";
  result.setAttribute("role", "status");
  const pick = button(linked ? "核对关联报告" : "核对报告文件", () => choose.click(), "outline", "file");
  choose.onchange = async () => {
    const file = choose.files[0];
    choose.value = "";
    if (!file) return;
    result.className = "note";
    if (!file.size || file.size > 8 * 1024 * 1024 || !file.name.toLowerCase().endsWith(".md")) {
      result.textContent = "请选择不超过 8 MiB 的 Markdown 报告。";
      return;
    }
    pick.disabled = true;
    result.textContent = "正在本机核对…";
    try {
      const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      const digest = Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
      const matched = records.find((r) => r.sha256 === digest);
      result.classList.add(matched ? "matched" : "unmatched");
      result.textContent = matched
        ? "摘要匹配 · " + matched.id + " · 记录版本 " + matched.seq
        : linked
          ? "未匹配本任务留存的单张报告，请核对版本并排除批量报告。"
          : "未匹配最近 10 次记录，请核对预警单和文件版本。";
    } catch {
      result.textContent = "无法读取或计算文件摘要，可手动比对报告的 SHA-256。";
    } finally {
      pick.disabled = false;
    }
  };
  return el("div", "row verify-report", choose, pick, result);
}

function reportTrail(t) {
  if (!t.reports?.count) return null;
  return el(
    "details",
    "case-receipts",
    el("summary", "", "报告生成记录 · " + t.reports.count + " 次"),
    el("p", "note", "可核对最近 10 次生成的报告。摘要匹配仅说明文件与对应版本一致，不能证明已审批。"),
    verifyReport(t.reports.recent),
    t.reports.recent.map((x) =>
      el(
        "section",
        "receipt-line",
        el(
          "div",
          "between",
          el("strong", "", x.mode === "single" ? "单张复核报告" : "查询结果报告"),
          el("time", "note", time(x.at) + " · 北京时间"),
        ),
        el("div", "note", x.id + " · 记录版本 " + x.seq + " · " + x.actor),
        el("p", "note", "SHA-256 · " + x.sha256),
      ),
    ),
  );
}

export function scalePage(t, ctx, back, backLabel = "返回原任务") {
  const contact = !!t.request;
  const sources = contact ? null : sourcePanel(t, ctx);
  const header = el(
    "div",
    "between scale-heading",
    el(
      "div",
      "grow",
      el(
        "div",
        "meta",
        t.exercise ? "演练批次" : "正式批次",
        el("span", "", idLabel(t)),
        el("span", "owner", t.mine ? "待我办理 · " + t.step : t.step),
      ),
      el("div", "row heading-line", el("h2", "", contact ? "补充预警材料" : "规模预警复核"), badge(t)),
      el(
        "p",
        "scale-byline",
        t.scope_name + " · " + t.scope + " / " + scenes[t.scene] + (contact ? "" : " / " + t.label),
      ),
    ),
    el(
      "div",
      "row case-nav",
      back ? button(backLabel, back, "link", "right") : null,
      !contact && t.reports
        ? button(
            "导出复核报告",
            () =>
              confirmScaleReport(
                (t.exercise ? "演练批次" : "正式批次") +
                  " · " +
                  t.scope_name +
                  " · " +
                  t.label +
                  " · 记录版本 " +
                  t.seq +
                  "。仅导出当前预警单。",
                () => ctx.act(t, "report", {}),
                () => ctx.load(true),
              ),
            "outline case-report",
            "down",
          )
        : null,
    ),
  );
  $("desk").replaceChildren(
    el(
      "article",
      "scale-page",
      header,
      t.exercise ? el("p", "watch-context sample", "演练批次与正式批次分开办理。") : null,
      contact
        ? contactForm(t, ctx)
        : el(
            "div",
            "scale-body",
            recheckBanner(t, sources),
            evidence(t),
            sources.panel,
            controls(t, ctx),
            reportTrail(t),
            el(
              "section",
              "scale-log",
              el(
                "div",
                "between",
                el("h3", "", "复核记录"),
                el("span", "note", t.events.length + " 条 · 北京时间"),
              ),
              el(
                "ol",
                "scale-events",
                t.events
                  .slice()
                  .reverse()
                  .map((e) => eventRow(e, t)),
              ),
            ),
          ),
    ),
  );
}
