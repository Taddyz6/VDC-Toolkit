// Follow-up is independent of the task's sealed approval and archive.
import { button, commentBox, el, field, fmt, modal, notice, select, tick } from "./ui.js";
import { qty } from "./alerts.js";
import { remediationPanel, requirementBox, remedyProgress, remedyOverview } from "./task-remediation.js";

const topics = {
  authority: "核对本版本的授权范围、适用依据和有效期",
  purpose: "说明本次使用目的和最小必要范围",
  basis: "核对本任务的统计依据及重复情况",
};
const decisions = { maintain: "维持原审批", followup: "另行整改" };
const titles = {
  review: "历史任务待复核",
  material: "等待申请人补件",
  ready: "补件待复核",
  done: "任务复核已办结",
};
const reasons = {
  increase: "累计增加",
  decrease: "累计回落后仍达线",
  line: "新增达线条件",
  restored: "恢复达线统计",
};
const guidance = "仅填写本任务的脱敏说明，不粘贴原件、个人标识或其他任务信息。";

function editor(task, ctx, op) {
  const current = task.impact;
  const send = (data) => ctx.act(task, "impact", { token: current.token, op, ...data });
  if (op === "request") {
    const choice = select(topics, "authority");
    return modal(
      "要求任务补件",
      el(
        "div",
        "stack",
        field("材料要求", choice),
        el("p", "note", "只向原申请人发送所选要求，不附预警记录或其他任务明细。"),
      ),
      "发送补件要求",
      () => send({ topic: choice.value }),
    );
  }
  const material = op === "material";
  const text = commentBox(material ? "材料说明" : "内部复核意见", guidance);
  const outcome = select({ "": "请选择结论", ...decisions }, "");
  const requirement = requirementBox(ctx);
  requirement.field.hidden = true;
  outcome.addEventListener("change", () => {
    requirement.field.hidden = outcome.value !== "followup";
  });
  const confirmed = tick("已核对本版本授权依据及需跟进的事项。");
  modal(
    material ? "补充任务材料" : "完成任务复核",
    el(
      "div",
      "stack",
      material
        ? notice("本次材料要求", topics[current.topic])
        : notice(
            "核对本版本全部待办",
            "原审批和归档保持不变。选择“另行整改”会向原申请人发送要求，未完成的整改合并办理。",
          ),
      material ? null : field("任务复核结论", outcome),
      text.field,
      el("span", "note", material ? guidance : "复核意见仅供内部记录，不发送给申请人。"),
      material ? null : requirement.field,
      material ? null : confirmed.box,
    ),
    material ? "提交材料" : "确认办结",
    () => {
      const comment = text.read();
      if (!comment) throw Error("请填写脱敏说明。");
      if (material) return send({ comment });
      if (!outcome.value || !confirmed.i.checked) throw Error("请选定结论并确认核对依据。");
      const extra = outcome.value === "followup" ? requirement.read() : {};
      return send({ checked: true, decision: outcome.value, comment, ...extra });
    },
  );
}

function history(events) {
  return el(
    "details",
    "impact-log",
    el("summary", "", "任务补件与复核记录 · " + events.length + " 条"),
    events
      .slice()
      .reverse()
      .map((e) => {
        const label =
          e.kind === "material"
            ? "申请人补充材料"
            : e.kind === "request"
              ? "合规复核人要求补件"
              : decisions[e.decision];
        return el(
          "div",
          "impact-entry",
          el("strong", "", label),
          el("span", "note", " · " + fmt(e.at, true)),
          el("p", "", e.comment || topics[e.topic]),
        );
      }),
  );
}

function basis(item, ctx) {
  const stage = item.stage === "ARCHIVED" ? "已归档" : "已审批";
  const measured = (value, partial) =>
    qty(value, item.unit) + (value != null && partial ? "（依据待核实）" : "");
  const movement =
    "上次处置 " +
    measured(item.previous, item.previous_incomplete) +
    " → 重开时 " +
    measured(item.amount, item.incomplete);
  const conditions = item.conditions
    .map((line) => (line.new ? "新增 " : "") + line.label + " " + qty(line.limit, item.unit))
    .join("、");
  return el(
    "div",
    "impact-entry",
    el(
      "div",
      "between",
      el("strong", "", item.label + " · " + reasons[item.cause]),
      button("核对预警", () => ctx.openCase(item.case), "link", "right"),
    ),
    el("p", "", movement + " · 当时" + stage),
    el("p", "note", "重开时达线依据 · " + conditions),
    el("p", "note", fmt(item.at, true) + " · " + item.explanation + "。"),
    item.resolved
      ? el("p", "note", fmt(item.resolved, true) + " · 复核结论为“" + item.outcome + "”。")
      : null,
    remedyProgress(item.remediation),
  );
}

export function impactPanel(t, ctx) {
  const work = t.impact;
  if (work.unavailable) return notice("历史任务复核暂不可用", "请核对本机历史任务记录后刷新。", "red");
  const remedy = work.remediation ? remediationPanel(t, ctx) : null;
  if (!work.state) return remedy;
  const applicant = work.allowed.includes("material");
  const open = work.items?.filter((i) => i.state !== "done") || [];
  const prior = work.items?.filter((i) => i.state === "done") || [];
  const last = work.events?.at(-1);
  const actions = { material: "补充任务材料", resolve: "完成任务复核", request: "要求任务补件" };
  const review = el(
    "section",
    "task-impact",
    el(
      "div",
      "between",
      el("strong", "impact-title", applicant ? "本任务需要补充材料" : titles[work.state]),
      el("span", "note", "V" + t.generation + " · 原审批与归档记录保留"),
    ),
    work.topic ? el("p", "", topics[work.topic] + "。") : null,
    applicant ? el("p", "note", guidance) : null,
    !applicant && !work.items && work.state !== "done"
      ? el("p", "note", "请按原指派核对本版本的使用目的和授权范围，仅展示本任务的办理记录。")
      : null,
    open.map((item) => basis(item, ctx)),
    work.state === "ready" && last?.kind === "material" ? notice("最新补件", last.comment) : null,
    work.state === "done" && last?.kind === "resolve"
      ? notice(decisions[last.decision], last.comment, last.decision === "followup" ? "amber" : "green")
      : null,
    prior.length
      ? el(
          "details",
          "impact-log",
          el("summary", "", "已核对的影响依据 · " + prior.length + " 项"),
          prior.map((item) => basis(item, ctx)),
        )
      : null,
    work.events?.length ? history(work.events) : null,
    work.allowed.length
      ? el(
          "div",
          "row impact-actions",
          ["resolve", "request", "material"]
            .filter((op) => work.allowed.includes(op))
            .map((op) =>
              button(
                actions[op],
                () => editor(t, ctx, op),
                op === "request" ? "outline" : "primary",
                op === "resolve" ? "check" : "right",
              ),
            ),
        )
      : null,
  );
  return remedy ? el("div", "impact-panels", remedy, review) : review;
}

export function impactSummary(
  { impacts: rows, impact_counts: counts, remediation_counts: remedies },
  inspect,
) {
  if (!rows) return null;
  if (!rows.length)
    return el(
      "p",
      "note impact-empty",
      "历史任务影响 · 暂无可核对的历史任务记录。仅核对重开时已审批且当前有权查看的参与版本。",
    );
  const pending = remedies?.pending_versions ?? counts.total - counts.done;
  return el(
    "section",
    "impact-summary",
    el(
      "div",
      "between",
      el("strong", "", "历史任务影响"),
      el("strong", "comparison-summary", "可核对 " + counts.total + " 个版本 · 待跟进 " + pending + " 个"),
    ),
    el(
      "p",
      "note",
      "按各版本最近一次受影响时的阶段去重，已审批 " +
        counts.approved +
        " 个，已归档 " +
        counts.archived +
        " 个。只统计本人有权核对的版本。",
    ),
    el(
      "div",
      "impact-counts",
      Object.entries({ review: "待复核", material: "待补件", ready: "补件待复核", done: "已办结" }).map(
        ([key, name]) => el("span", "", name, el("strong", "", String(counts[key]))),
      ),
    ),
    remedyOverview(remedies),
    rows
      .slice()
      .reverse()
      .map((row) =>
        el(
          "div",
          "impact-entry impact-row",
          el(
            "div",
            "between",
            el("strong", "", row.label + " · " + row.phase + " · " + row.ref + " · V" + row.generation),
            el(
              "span",
              "impact-state" + (row.state === "done" && !row.remediation ? " done" : ""),
              row.outcome,
            ),
          ),
          el(
            "div",
            "between",
            el("span", "note", row.explanation),
            button("定位任务", () => inspect(row.point, row.page, row.ref), "link", "right"),
          ),
          remedyProgress(row.remediation),
        ),
      ),
  );
}
