// Task-private instructions and evidence never travel through a scope report.
import {
  button,
  commentBox,
  el,
  field,
  fmt,
  materialBox,
  modal,
  notice,
  select,
  textAttachment,
  tick,
} from "./ui.js";

export const stages = {
  draft: "待明确整改要求",
  requested: "待整改",
  submitted: "待验收",
  returned: "已退回待整改",
  accepted: "已验收",
};
const actions = { issue: "明确整改要求", submit: "提交整改材料", accept: "验收通过", return: "退回整改" };
const captions = {
  issue: "整改要求",
  submit: "申请人提交材料",
  return: "合规复核人退回",
  accept: "验收通过",
};
const hint = "仅填写本任务的脱敏信息，不含其他任务、人员标识或内部意见。";

function categoryField(ctx, op) {
  const pick = select({ "": "不标注类别", ...ctx.status.remediation_categories[op] }, "");
  return {
    field: field((op === "issue" ? "整改" : "退回") + "类别（可选，写入整改附录）", pick, "remedy-category"),
    read: () => (pick.value ? { category: pick.value } : {}),
  };
}

export function requirementBox(ctx) {
  const category = categoryField(ctx, "issue");
  const text = commentBox("发给申请人的整改要求", "写明需要纠正的问题、应提交的材料和验收依据");
  return {
    field: el(
      "div",
      "stack",
      category.field,
      text.field,
      el("p", "note", "仅向原申请人发送以上要求。" + hint),
    ),
    read() {
      const requirement = text.read();
      if (!requirement) throw Error("请单独填写发给申请人的整改要求。");
      return { requirement, ...category.read() };
    },
  };
}

function editor(task, ctx, op, label) {
  const { token } = task.impact;
  const send = (fields) => ctx.act(task, "impact", { token, op, ...fields });
  if (op === "issue") {
    const requirement = requirementBox(ctx);
    return modal(label, requirement.field, "发送整改要求", () => send(requirement.read()));
  }
  if (op === "submit") {
    const material = materialBox("整改说明", "说明纠正措施、核查范围和结果");
    return modal(label, material.content, "确认提交", async () => send(await material.read()));
  }
  const accept = op === "accept";
  const category = accept ? null : categoryField(ctx, "return");
  const comment = commentBox(
    accept ? "内部验收意见" : "发给申请人的退回原因",
    accept ? "说明验收依据和结果" : "写明材料缺口和需要补正的内容",
  );
  const checked = tick("已逐项核对整改要求、本轮提交的材料及补正结果。");
  return modal(
    label,
    el(
      "div",
      "stack",
      accept
        ? notice(
            "验收本轮整改",
            "验收意见仅在原合规复核人的任务详情中留存。申请人可见验收结果，原审批和归档保持不变。",
            "green",
          )
        : notice("退回原申请人补正", "申请人将收到下方原因和新的提交待办。此前材料会保留。", "amber"),
      category?.field,
      comment.field,
      accept ? checked.box : el("p", "note", hint),
    ),
    accept ? "确认验收" : "确认退回",
    () => {
      const text = comment.read();
      if (!text) throw Error(accept ? "请填写验收意见。" : "请说明退回原因和补正要求。");
      if (accept && !checked.i.checked) throw Error("请确认已核对本轮整改材料。");
      return send(accept ? { comment: text, checked: true } : { reason: text, ...category.read() });
    },
  );
}

export function entry(e, category = null, name = null) {
  return el(
    "div",
    "remedy-entry is-" + e.kind,
    el("div", "between", el("strong", "", name || captions[e.kind]), el("span", "note", fmt(e.at, true))),
    category ? el("span", "remedy-tag", category) : null,
    e.comment || e.reason || e.requirement ? el("p", "", e.comment || e.reason || e.requirement) : null,
    textAttachment(e.file),
  );
}

function earlier(label, events) {
  return el(
    "details",
    "impact-log",
    el("summary", "", label),
    events
      .slice()
      .reverse()
      .map((event) => entry(event)),
  );
}

function guidance(state, allowed) {
  if (state === "draft") return "旧复核记录未单列整改要求。请补充申请人可见的要求，内部意见仍保密。";
  if (state === "accepted") return "本轮整改已完成，原审批和归档记录保持不变。";
  if (state === "submitted")
    return allowed.includes("accept")
      ? "请核对整改要求与最新材料，验收通过或退回补正。"
      : "材料已送交原合规复核人，等待验收。";
  return allowed.includes("submit") ? "请按下列要求提交脱敏说明或文本附件。" : "等待原申请人提交整改材料。";
}

export function remediationPanel(task, ctx) {
  const { cycles, state, allowed } = task.impact.remediation;
  const events = cycles.at(-1).events;
  const requirements = events.filter((e) => e.kind === "issue");
  const actionsTaken = events.filter((e) => e.kind !== "issue");
  const last = events.at(-1);
  const current = last && last.kind !== "issue";
  const prior = current ? actionsTaken.slice(0, -1) : actionsTaken;
  const status = state === "accepted" ? " done" : "";
  return el(
    "section",
    "remediation" + status,
    el(
      "div",
      "between",
      el("strong", "remedy-title", "任务整改 · 第 " + cycles.length + " 轮"),
      el("span", "impact-state" + status, stages[state]),
    ),
    el("p", "note", guidance(state, allowed)),
    requirements.map((e) => entry(e, ctx.status.remediation_categories.issue[e.category])),
    current ? entry(last, ctx.status.remediation_categories[last.kind]?.[last.category]) : null,
    prior.length ? earlier("本轮此前的提交与退回 · " + prior.length + " 条", prior) : null,
    cycles
      .slice(0, -1)
      .map((cycle, index) => earlier("第 " + (index + 1) + " 轮整改 · " + stages[cycle.state], cycle.events))
      .reverse(),
    allowed.length
      ? el(
          "div",
          "row impact-actions",
          allowed.map((op) => {
            const label = op === "submit" && state === "returned" ? "重新提交整改材料" : actions[op];
            return button(
              label,
              () => editor(task, ctx, op, label),
              op === "return" ? "outline" : "primary",
              op === "accept" ? "check" : "right",
            );
          }),
        )
      : null,
  );
}

// This projection contains counts and timestamps only, including on closed alerts.
export function remedyProgress(record) {
  if (!record) return null;
  const last = record.timeline.at(-1);
  return el(
    "div",
    "remedy-progress",
    el(
      "strong",
      record.state === "accepted" ? "complete" : "",
      "第 " + record.cycle + " 轮整改 · " + record.status,
    ),
    el("span", "", "提交 " + record.submissions + " 次 · 退回 " + record.returns + " 次"),
    last ? el("span", "note", captions[last.kind] + " · " + fmt(last.at, true)) : null,
  );
}

export function remedyOverview(counts) {
  if (!counts?.total) return null;
  const active = Object.keys(stages)
    .filter((key) => counts[key])
    .map((key) => stages[key] + " " + counts[key] + " 个");
  return el(
    "p",
    "remedy-totals",
    el("strong", "", "整改跟进 · " + counts.total + " 个版本"),
    "　" + active.join("，") + "。",
  );
}
