import { el, label, notice, table, tick } from "./ui.js";

const hits = (counts) =>
  Object.entries(counts || {})
    .map(([key, count]) => label(key) + " " + count)
    .join("、");

export function fieldEvidence(col) {
  const formats = hits(col.format_hits),
    links = hits(col.master_hits);
  return el(
    "div",
    "field-evidence",
    col.reason,
    formats ? el("span", "", "格式命中 · " + formats) : null,
    links ? el("span", "", "主表匹配 · " + links) : null,
  );
}

const translate = (s) =>
  s.replace(/\b(vehicles|orders|faults|vin|version|order_id|fault_code|elapsed_seconds)\b/g, label);

function details(profile) {
  const entries = Object.entries(profile.columns);
  const count = entries.reduce((sum, [, fields]) => sum + fields.length, 0);
  const list = el("details", "fold", el("summary", "", "查看 " + count + " 列的识别依据与处理建议"));
  for (const [key, columns] of entries) {
    list.append(
      el("h3", "", (key === "sheet" ? "合并工单" : label(key)) + " · " + profile.counts[key] + " 行"),
      table(
        ["列", "候选类别", "非空数", "识别依据", "建议动作"],
        columns.map((col) => [
          col.column,
          col.label ? label(col.label) : el("strong", "pending-field", "待核对"),
          col.nonempty,
          fieldEvidence(col),
          label(col.action),
        ]),
        "field-matrix",
      ),
    );
  }
  list.append(
    el(
      "p",
      "note",
      "格式命中按整格计数，主表匹配按键值计数。检查只显示列号和统计，不检查备注片段或生成副本。",
    ),
  );
  return list;
}

export function fieldCheck(submit) {
  const box = el("section", "field-check");
  box.setAttribute("aria-label", "提交前字段检查");
  box.setAttribute("aria-live", "polite");
  let definition;
  function clear() {
    definition = undefined;
    box.replaceChildren();
    submit.disabled = false;
  }
  function show(profile) {
    const ready = profile.status === "READY";
    const candidate = profile.proposal || definition;
    submit.disabled = !ready;
    box.replaceChildren();
    if (ready)
      box.append(
        notice(
          "字段与关联检查通过",
          "关联 " + profile.linked + " 辆车。尚未创建任务，提交后仍需正式预检和范围确认。",
          "green",
        ),
      );
    else if (profile.proposal) {
      const pos = candidate.column;
      const col = profile.columns.sheet[pos - 1];
      box.append(
        notice(
          "请核对第 " + pos + " 列的车辆键",
          col.nonempty +
            " 行均符合 VIN 格式。仅凭格式无法判断含义。请查阅原表字段定义，无法确认时请更换数据或提供车辆主表。",
          "amber",
        ),
      );
    } else {
      const n = profile.issue_count;
      box.append(
        notice(
          "字段与关联需要核对",
          "发现 " +
            n +
            " 项问题" +
            (n > profile.issues.length ? "，仅展示前 " + profile.issues.length + " 项" : "") +
            "。未创建任务。",
          "amber",
        ),
        el(
          "ul",
          "field-issues",
          profile.issues.map((s) => el("li", "", translate(s))),
        ),
      );
    }
    if (candidate) {
      const choice = tick(
        "我已核对来源字段定义，合并工单第 " + candidate.column + " 列为车辆识别代号（VIN）。",
        !!definition,
      );
      choice.i.onchange = () => {
        if (!profile.proposal) return clear();
        definition = choice.i.checked ? candidate : undefined;
        submit.disabled = !definition;
      };
      box.append(choice.box);
    }
    if (profile.strategy_effects?.length)
      box.append(notice("脱敏策略影响预估", profile.strategy_effects.join(""), "amber"));
    box.append(details(profile));
    box.querySelector(".notice").scrollIntoView({ block: "nearest" });
  }
  return { box, show, clear, definition: () => definition };
}

export const declaredVin = (plan) =>
  plan.receipt?.find((file) => file.key === "sheet" && file.vin_definition);
