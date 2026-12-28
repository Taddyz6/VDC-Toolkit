// A read-only, task-scoped history. The export request contains no text or attachment.
import { button, el, fmt, localReportCheck, tick } from "./ui.js";
import { entry, stages } from "./task-remediation.js";

const count = (events, kind) => events.filter((e) => e.kind === kind).length;

function totals(round) {
  return "提交 " + count(round.events, "submit") + " 次 · 退回 " + count(round.events, "return") + " 次";
}

export function progressOption(task, selected) {
  const record = task.impact?.remediation;
  if (!record) return null;
  const option = tick("附带历次整改进展", selected);
  option.box.classList.add("remediation-option");
  const { cycles, state } = record;
  const preview = el(
    "div",
    "remediation-preview",
    el("strong", "", "共 " + cycles.length + " 轮 · 当前" + stages[state]),
    el("p", "", "按轮列出要求和退回类别、材料形式、办理时间与验收结果。不附原文、附件或意见。"),
    el("p", "note", "将另存带导出时点的副本，原归档报告保持不变。"),
  );
  preview.hidden = !selected;
  option.i.addEventListener("change", () => {
    preview.hidden = !option.i.checked;
  });
  return {
    content: el("div", "remediation-choice", option.box, preview),
    fields: () =>
      option.i.checked ? { include_remediation: true, remediation_token: task.impact.token } : {},
  };
}

function roundRecord(round, index, current, categories) {
  let issues = 0,
    submissions = 0,
    returns = 0;
  const status = round.state;
  const events = round.events.map((e) => {
    const caption = {
      issue: () => (++issues === 1 ? "下达整改要求" : "追加整改要求"),
      submit: () => "第 " + ++submissions + " 次提交材料",
      return: () => "第 " + ++returns + " 次退回补正",
      accept: () => "验收通过",
    }[e.kind]();
    const category = categories[e.kind]?.[e.category] || (categories[e.kind] ? "未标注类别" : null);
    return el("li", "", entry(e, category, caption));
  });
  const panel = el(
    "details",
    "remedy-round",
    el(
      "summary",
      "",
      el("strong", "", "第 " + (index + 1) + " 轮整改"),
      el("span", "impact-state" + (status === "accepted" ? " done" : ""), stages[status]),
      el("span", "note", totals(round)),
    ),
    events.length
      ? el("ol", "remedy-sequence", events)
      : el("p", "note", "旧版已记录另行整改，尚未向申请人下达整改要求。"),
  );
  panel.open = current;
  return panel;
}

function receiptText(r) {
  return (
    fmt(r.at, true) +
    " · 第 " +
    r.cycle +
    " 轮 · " +
    stages[r.state] +
    (r.restricted ? " · 含受限预警附录" : "")
  );
}

function receipts(items) {
  if (!items?.length) return null;
  return el(
    "section",
    "case-receipts personal-receipts",
    el("strong", "", "本人生成的含整改进展报告 · " + items.length + " 份"),
    el("p", "note", "选择已下载的整份内审报告，核对文件内容是否与生成时一致。"),
    localReportCheck(
      items,
      "核对报告文件",
      receiptText,
      "未匹配本人在本任务中生成的含整改进展报告，请核对文件和版本。",
    ),
    el(
      "details",
      "receipt-log",
      el("summary", "", "查看生成时间与文件摘要"),
      items.map((r) =>
        el("div", "receipt-line", el("strong", "", receiptText(r)), el("p", "note", "SHA-256 · " + r.sha256)),
      ),
    ),
  );
}

export function archiveHistory(t, ctx, download) {
  const { cycles, state } = t.impact.remediation;
  const events = cycles.flatMap((c) => c.events);
  const latest = events.at(-1);
  const applicant = ctx.status.me.role === "applicant";
  return el(
    "section",
    "remedy-archive",
    el(
      "div",
      "between archive-heading",
      el(
        "div",
        "",
        el("h3", "", "历次整改记录"),
        el(
          "p",
          "note",
          "V" +
            t.generation +
            " · " +
            (latest ? "最近办理 " + fmt(latest.at, true) + "（北京时间）" : "待明确整改要求"),
        ),
      ),
      t.allowed.includes("report") ? button("下载含整改进展的内审报告", download, "primary", "file") : null,
    ),
    el(
      "div",
      "remedy-stats" + (state === "accepted" ? " done" : ""),
      [
        ["当前状态", stages[state]],
        ["整改轮次", cycles.length + " 轮"],
        ["提交材料", count(events, "submit") + " 次"],
        ["退回补正", count(events, "return") + " 次"],
      ].map(([label, value]) => el("div", "", el("span", "note", label), el("strong", "", value))),
    ),
    el(
      "p",
      "note",
      applicant
        ? "只显示本任务发给你的要求、已提交材料、退回原因和验收结果。"
        : "内部验收意见仅供本人在此任务中核对，报告不附意见原文。",
      t.state === "ARCHIVED" ? "原审批及归档记录保持不变。" : "完成内部归档后可下载内审报告。",
    ),
    cycles
      .map((c, i) => roundRecord(c, i, i === cycles.length - 1, ctx.status.remediation_categories))
      .reverse(),
    receipts(t.remediation_reports),
  );
}
