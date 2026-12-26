import { button, el, icon, label, select } from "./ui.js";

export function positionText(kind, at) {
  if (kind === "service") return label(at.table) + "第 " + (at.index + 1) + " 行";
  return kind === "image" ? "图片 " + at.asset : at.asset + " 第 " + (at.index + 1) + " 帧";
}

export function loadedText(c) {
  return c.loaded + " / " + c.total + " " + { rows: "行", frames: "帧", images: "张" }[c.unit];
}

// The server owns coverage. The browser only suggests a position within the
// visible page, or the frame currently selected, when returning a task.
export function inspection(t) {
  const panel = el("div", "coverage");
  const reviewing = t.allowed.includes("review");
  const rejection = t.events.findLast((e) => e.event === "decision" && e.decision === "reject");
  const focus = rejection?.location;
  const marker = focus
    ? el(
        "div",
        "review-marker",
        el(
          "span",
          "",
          icon("info"),
          "V" + rejection.generation + " 退回位置 · " + positionText(t.kind, focus),
        ),
        button("定位问题", () => reader.go(focus), "link", "right"),
      )
    : null;
  const seen = new Set();
  let approval,
    loading = true;
  function updateButton() {
    if (!approval) return;
    const blocked = t.scale_gate?.required && t.scale_gate.pending > 0;
    approval.disabled = blocked || loading || !t.coverage?.complete;
    approval.title = blocked
      ? "请先完成同一范围和场景的规模预警复核。"
      : approval.disabled
        ? "需先载入本轮全部副本，再逐项核对。"
        : "";
  }
  const reader = {
    panel,
    marker,
    focus,
    choices: [],
    pause: () => {},
    bind(b) {
      approval = b;
      b.addEventListener("scalegate", updateButton);
      updateButton();
    },
    locationPicker() {
      reader.pause();
      const positions = loading ? [] : reader.choices.slice();
      const picker = select({ "": "整笔任务，不指定位置" });
      for (const [i, at] of positions.entries()) picker.add(new Option(positionText(t.kind, at), String(i)));
      return {
        picker: positions.length ? picker : null,
        value: () => (picker.value ? { location: positions[Number(picker.value)] } : {}),
      };
    },
    busy() {
      loading = true;
      reader.choices = [];
      updateButton();
    },
    loaded(result) {
      for (const key of result.opened) seen.add(key);
      if (!reviewing) {
        const tables = t.kind === "service";
        const total = tables ? Object.values(t.summary.counts).filter(Boolean).length : t.plan.assets.length;
        panel.replaceChildren(
          el("p", "note", "本次已打开 " + seen.size + " / " + total + (tables ? " 张非空表" : " 份影像")),
        );
        return;
      }
      t.coverage = result.coverage;
      loading = false;
      updateButton();
      const c = t.coverage,
        n = c.next;
      const bar = el("progress");
      bar.max = c.total;
      bar.value = c.loaded;
      bar.setAttribute("aria-label", "本轮副本载入进度");
      const target = n ? positionText(t.kind, { ...n, index: n.start }) : "";
      const title = c.complete ? "本轮已全部载入" : "本轮载入进度";
      panel.classList.toggle("complete", c.complete);
      panel.replaceChildren(
        el(
          "div",
          "between load-line",
          el("strong", "", icon(c.complete ? "check" : "eye"), title + " · " + loadedText(c)),
          n ? button("下一处未载入", () => reader.go({ ...n, index: n.start }), "link", "right") : null,
        ),
        bar,
        el(
          "p",
          "note",
          n
            ? "下一处为" + target + "。发现问题可直接退回。"
            : t.kind === "video"
              ? "进度按载入的帧段累计，请逐帧核对后再签署。"
              : "请人工核对内容并逐项确认，载入记录不能代替复核。",
        ),
      );
    },
  };
  panel.setAttribute("aria-live", "polite");
  return reader;
}
