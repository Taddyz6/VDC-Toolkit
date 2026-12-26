// Render only server-approved fields. The approval gate can cover more cases than a task.
import { badge, button, el, fmt, icon, idLabel, notice } from "./ui.js";
import { verifyReport } from "./scale.js";

const phases = { approval: "合规通过时", archive: "归档时" };
const captions = {
  none: "未记录直接关联的预警",
  pending: "仍有预警未办结",
  handled: "关联预警已处理",
  mixed: "部分已处理，部分自动结束",
  ended: "自动结束，未作人工处置",
  legacy: "历史版本未留存关联明细",
  restricted: "预警授权已变更，原记录不可见",
};

function phaseLabel(phase, data) {
  const result = data[phase];
  const type = result.outcome === "handled" ? "green" : result.outcome === "pending" ? "amber" : "quiet";
  return el(
    "div",
    "record-phase " + type,
    el("span", "note", phases[phase]),
    el("strong", "", captions[result.outcome]),
  );
}

function point(label, p, first) {
  return el(
    "div",
    "linked-step",
    el("span", "note", label),
    el(
      "div",
      "",
      el("strong", "", p.text),
      el("span", "note", (p.at ? " · " + fmt(p.at, true) : "") + " · 预警版本 " + p.seq),
      p.basis && p.basis !== first
        ? el("p", "", ("decision" in p ? "处置依据" : "追加触发依据") + " · " + p.basis)
        : null,
    ),
  );
}

function linkedCase(row, t, ctx) {
  const same = row.archive && row.approval && row.approval.seq === row.archive.seq;
  const recent = row.archive || row.approval;
  const stages = [];
  if (row.approval) stages.push(point(same ? "合规通过及归档时" : "合规通过时", row.approval, row.basis));
  if (row.archive && !same) stages.push(point("归档时", row.archive, row.basis));
  if (!recent || recent.seq !== row.current.seq) stages.push(point("当前记录", row.current, row.basis));
  const receipts = new Map();
  for (const p of [row.approval, row.archive]) {
    if (p?.report) receipts.set(p.report.id, p);
  }
  return el(
    "article",
    "linked-case",
    el(
      "div",
      "between",
      el(
        "div",
        "row",
        badge(row.current),
        el("strong", "", row.label),
        el("span", "note", "预警单 " + idLabel(row)),
      ),
      button("查看预警复核记录", () => ctx.openCase(row.id), "link", "right"),
    ),
    el("p", "note", "首次触发 " + fmt(row.triggered, true) + " · 北京时间"),
    el("p", "linked-basis", el("strong", "", "触发依据"), " · " + row.basis + "。"),
    stages,
    t.state === "ARCHIVED" && row.archive && row.archive.seq !== row.current.seq
      ? el("p", "linked-update", "归档后预警有更新，报告仍按归档记录生成。")
      : null,
    [...receipts.values()].map((p) =>
      el(
        "details",
        "linked-receipt",
        el("summary", "", "预警复核报告 · " + p.report.id + " · 预警版本 " + p.seq),
        el("p", "note", "SHA-256 · " + p.report.sha256),
      ),
    ),
    receipts.size
      ? verifyReport(
          [...receipts.values()].map((p) => ({ ...p.report, seq: p.seq })),
          true,
        )
      : null,
  );
}

export function taskReview(t, ctx) {
  const data = t.scale_review;
  if (data.unavailable)
    return notice("关联预警暂时无法核验", "请核对本机预警台账后重新打开任务。已暂停归档和报告下载。", "red");
  const items = data.items;
  const title = el(
    "div",
    "between",
    el("strong", "row", icon("flow"), "任务关联预警"),
    data.approval?.required == null
      ? null
      : el("span", "note", data.approval.required ? "已完成前置核验" : "合规通过时允许并行复核"),
  );
  const panel = el("section", "task-scale", title);
  if (data.approval)
    panel.append(
      el(
        "div",
        "task-phases",
        Object.keys(phases)
          .filter((k) => data[k])
          .map((k) => phaseLabel(k, data)),
      ),
    );
  if (items?.length) {
    const pending = items.filter((x) => !["SCALE_CLOSED", "SCALE_ENDED"].includes(x.current.state)).length;
    panel.append(
      el(
        "details",
        "linked-list",
        el(
          "summary",
          "",
          "查看 " + items.length + " 张关联预警的触发依据和处置结果",
          pending ? " · 当前 " + pending + " 张未办结" : "",
        ),
        el(
          "p",
          "note",
          "本版本参与下列累计统计，可能与其他批次重复。首次触发值为范围合计，不能据此认定由本任务单独触发。",
        ),
        items.map((row) => linkedCase(row, t, ctx)),
      ),
    );
  } else if (!data.approval) {
    panel.append(el("p", "note", "本版本暂无直接关联的预警。同范围的其他预警仍可能影响合规复核。"));
  }
  return panel;
}

export function refreshTaskReview(t, ctx) {
  const previous = document.querySelector("#desk .task-scale");
  if (!previous || !t.scale_review) return;
  const next = taskReview(t, ctx);
  const more = next.querySelector("details");
  if (more) more.open = !!previous.querySelector("details[open]");
  previous.replaceWith(next);
}
