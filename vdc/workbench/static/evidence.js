// Only server-verified aggregates appear here. Form hints never decide a grade.
import { button, el, modal, table, tick } from "./ui.js";
import { control, read } from "./facts.js";
import { historyChoices } from "./history.js";

const names = { source: "原件", candidate: "副本" };

export function classification(profile, task) {
  const categories = [...profile.categories];
  const counts = task?.summary.counts;
  const observed = task?.grading?.source?.observations;
  if (counts && profile.kind !== "service") {
    for (const [key, label] of [
      ["face", "人脸候选"],
      ["plate", "车牌候选"],
    ]) {
      const measure = observed?.find((o) => o.field === key + "_short_px");
      if (counts[key]) categories.push({ label, count: counts[key], unit: "框", source: "逐帧检测" });
      if (measure?.value != null && (!counts[key] || measure.method === "人工补框"))
        categories.push({
          label,
          count: measure.value,
          unit: "像素",
          source: measure.method + " · 最大短边",
        });
    }
  }
  const labels = [...new Set(categories.map((c) => c.label))];
  const view = el(
    "div",
    "classification",
    el(
      "div",
      "between",
      el("strong", "", "自动分类与本批事实"),
      el("span", "muted", "原件 · " + labels.length + " 类"),
    ),
    el(
      "div",
      "class-tags",
      labels.map((name) => el("span", "", name)),
    ),
    profile.notes.map((text) => el("p", "", text)),
    el(
      "details",
      "class-counts",
      el("summary", "", "查看分类依据和数量"),
      table(
        ["数据类别", "本批数量", "识别依据"],
        categories.map((c) => [c.label, c.count.toLocaleString("zh-CN") + " " + c.unit, c.source]),
      ),
    ),
  );
  return view;
}

export function observedPixels(basis, title) {
  const names = { face_short_px: "人脸", plate_short_px: "车牌" };
  return el(
    "div",
    "observed-pixels",
    el("strong", "", title + " · 目标框最大短边"),
    basis.observations.map((v) =>
      el(
        "span",
        "",
        names[v.field] +
          " " +
          (v.value == null ? "未检出" : v.value + " 像素") +
          (v.method === "人工补框" ? " · 人工补框" : ""),
      ),
    ),
  );
}

function resolvedBy(hint, controls, selected) {
  if (Object.hasOwn(selected, hint.key)) return selected[hint.key] >= hint.min === hint.match;
  const n = controls.get(hint.key)?.node;
  if (!n || !n.value || !n.checkValidity()) return false;
  const meets = hint.min === undefined ? n.value === "true" : Number(n.value) >= hint.min;
  return meets === hint.match;
}

export function supplements(t, ctx) {
  const allowed = t.allowed.includes("supplement");
  const controls = new Map(),
    groups = new Map();
  const label = el("h3"),
    total = el("span", "muted");
  total.setAttribute("aria-live", "polite");
  const box = el("div", "supplements", el("div", "between", label, total));
  const cross = historyChoices(t, refresh);
  if (cross) box.append(cross.box);
  const offer = cross ? null : t.batch_offer;
  const useBatch = tick(offer?.statement || "");
  if (allowed && offer)
    box.append(
      el(
        "div",
        "batch-offer",
        el("strong", "", offer.title),
        useBatch.box,
        el("p", "note", "仅在上述范围完全一致时勾选，否则保留待补证或按完整台账填写。"),
      ),
    );
  const paired = t.kind !== "service";
  for (const key of ["shared", "separate"]) {
    const group = el("div", "question-group");
    if (paired) group.append(el("h4", "", key === "shared" ? "共用统计口径" : "原件与副本分别核实"));
    groups.set(key, group);
    box.append(group);
  }
  const rows = new Map();
  for (const q of t.questions) {
    const node = q.type ? control(q.type) : null;
    const stage = q.channels.map((c) => names[c]).join(" / ");
    const owner = q.owner + " · " + stage;
    const separate = q.channels.length === 1;
    const key = paired ? q.field : q.key;
    if (!rows.has(key)) {
      const answer = el("div", "answers");
      const row = el(
        "div",
        "question" + (q.type === "scope" ? " scope-question" : ""),
        el(
          "div",
          "grow",
          el("strong", "", (paired ? q.owner : owner) + (q.rules.length ? " · " + q.rules.join("、") : "")),
          el("p", "", q.question),
          paired
            ? el("details", "question-guide", el("summary", "", "核对口径"), el("p", "muted", q.proof))
            : el("p", "muted", q.proof),
        ),
        answer,
      );
      groups.get(separate ? "separate" : "shared").append(row);
      rows.set(key, { row, answer });
    }
    const slot = el(
      "label",
      "answer",
      paired && separate ? el("span", "", stage) : null,
      node || el("span", "muted", "需专项核查"),
    );
    rows.get(key).answer.append(slot);
    controls.set(q.key, { node, q, slot });
    if (node) {
      node.dataset.fact = q.key;
      node.disabled = !allowed;
      node.setAttribute("aria-label", owner + " · " + q.question);
      node.addEventListener("input", refresh);
      if (q.minimum != null) {
        node.min = String(q.minimum);
        node.placeholder = "实测 " + q.minimum + " 像素";
      }
    }
  }
  function refresh() {
    const selected = cross?.read().values || {};
    let count = 0;
    for (const { node, q, slot } of controls.values()) {
      const calculated =
        Object.hasOwn(selected, q.key) || (useBatch.i.checked && offer.fields.includes(q.key));
      // Only collapse an unanswered control when every affected rule on
      // every affected stage is resolved by another entry. Keep explicit input.
      slot.hidden =
        calculated ||
        Boolean(
          !node?.value &&
            q.unless?.length &&
            q.unless.every((alternatives) => alternatives.some((h) => resolvedBy(h, controls, selected))),
        );
      if (!slot.hidden) count++;
    }
    for (const { row, answer } of rows.values()) row.hidden = !answer.querySelector(".answer:not([hidden])");
    for (const group of groups.values()) group.hidden = !group.querySelector(".question:not([hidden])");
    label.textContent = allowed ? "仅补充未确定的事实" : "待补证事项";
    total.textContent =
      count + " 项" + (t.questions.length > count ? " · 已收起 " + (t.questions.length - count) + " 项" : "");
  }
  useBatch.i.onchange = refresh;
  refresh();
  if (allowed)
    box.append(
      button(
        "补充已核实事实",
        () => {
          const facts = {};
          let pixels = false;
          for (const { node, q, slot } of controls.values()) {
            if (slot.hidden || !node) continue;
            const value = read(node, q.type);
            if (value !== null) {
              facts[q.key] = value;
              pixels ||= q.pixel;
            }
          }
          const use = useBatch.i.checked;
          const adopted = cross?.read();
          const statement = tick(
            "已核实所选项目的统计主体、期间和去重依据，确认未遗漏适用批次，也未计入无关任务。",
          );
          if (!Object.keys(facts).length && !use && !adopted?.payload)
            throw Error("请至少提供一项已核实的事实。");
          const confirm = tick("已按原始尺度核实车外真实目标，并完整检查对应的原件或副本。未检出不视为零。");
          modal(
            "确认补充事实",
            el(
              "div",
              "stack",
              el("p", "muted", "填报账号 · " + ctx.status.me.id),
              el("p", "", "仅填报已核实的事实。提交后创建新版本，并重新核对范围。"),
              use
                ? el("div", "grade-evidence", el("strong", "", offer.title), el("p", "", offer.statement))
                : null,
              adopted?.payload
                ? el(
                    "div",
                    "grade-evidence",
                    el("strong", "", "采用跨批统计 · " + t.history.as_of + " · " + t.history.batches + " 批"),
                    adopted.labelsSelected.map((label) => el("p", "", label)),
                    statement.box,
                  )
                : null,
              pixels ? confirm.box : null,
            ),
            "提交并重新预检",
            () => {
              if (adopted?.payload && !statement.i.checked) throw Error("请确认跨批统计范围和去重口径。");
              if (pixels && !confirm.i.checked) throw Error("请先确认核查范围、真实目标和像素尺度。");
              return ctx.act(t, "supplement", {
                facts,
                ...(pixels ? { pixels_confirmed: true } : {}),
                ...(use ? { use_batch: true } : {}),
                ...(adopted?.payload ? { use_history: adopted.payload } : {}),
              });
            },
          );
        },
        "outline",
      ),
    );
  return box;
}
