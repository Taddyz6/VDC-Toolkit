"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const data = JSON.parse($("payload").content.textContent);
  $("payload").remove();
  const { revision, frames, width, height, fps, total } = data;
  const first = frames[0].index,
    last = frames[frames.length - 1].index;
  const original = Boolean(frames[0].source);
  const canvas = $("canvas"),
    image = $("image"),
    ctx = canvas.getContext("2d");
  const names = { face: "人脸", plate: "车牌", text: "文字", other: "其他" };
  const labels = { model: "自动遮盖", manual: "已有补框", gap: "临时补框", draft: "新增补框" };
  const colors = {
    model: "#38ddc2",
    manual: "#71bcff",
    gap: "#ffc357",
    draft: "#ce9aff",
    residual: "#ff7162",
    uncovered: "#ff87c9",
  };
  const hasGap = (f) => f.hints.length > 0;
  const hasHint = (f) => hasGap(f) || f.patterns.length > 0 || f.plateEdges.length > 0;
  const flagged = (f) => hasHint(f) || f.remaining.length > 0;
  const absent = (kind) => (f) => !f.masks.some((m) => m.kind === kind && m.origin === "model");
  const passNames = new Map([
    ["face_focus", "局部复检"],
    ["focus", "局部复检"],
    ["lowlight", "暗光复检"],
    ["directional", "方向增强"],
    ["side", "单侧遮挡复检"],
    ["split", "中部遮挡复检"],
    ["contrast", "灰度对比复检"],
    ["edge_focus", "小车牌局部确认"],
    ["edge_scale", "贴边车牌换尺度确认"],
  ]);
  const faceRechecked = (m) => m.kind === "face" && m.pass === "face_focus";
  const rechecked = (m) => m.kind === "plate" && passNames.has(m.pass);
  const occluded = (m) => m.pass === "side" || m.pass === "split";
  const extended = (m) => Boolean(m.side_support);
  const maskLabel = (m) => {
    const source = passNames.get(m.pass) || labels[m.origin];
    if (m.face_margin) return source + " · 人脸边缘补遮";
    return source + (extended(m) ? " · 侧边补遮" : "");
  };
  const filters = [
    ["断检、疑似残留及车牌疑点", flagged],
    ["断检或临时补框", hasGap],
    ["副本疑似残留", (f) => f.remaining.length],
    ["没有遮盖框", (f) => !f.masks.length],
    ["模型未检出人脸", absent("face")],
    ["模型未检出车牌", absent("plate")],
    ["异常大框", (f) => f.reasons.includes("oversized_proposal")],
    ["检出数量下降", (f) => f.drops.length],
    ["车牌补充检出", (f) => f.masks.some(rechecked)],
    ["车牌遮挡复检", (f) => f.masks.some(occluded)],
    ["车牌侧边补遮", (f) => f.masks.some(extended)],
    ["车牌与重复条纹易混淆", (f) => f.patterns.length],
    ["车牌贴边大框待核对", (f) => f.plateEdges.length],
    ["人脸补充检出", (f) => f.masks.some(faceRechecked)],
    ["人脸边缘补遮", (f) => f.masks.some((m) => m.face_margin)],
    ["本页全部帧", () => true],
  ];
  const labelled = Boolean(data.assessment.truth_sha256);
  const all = filters.length - 1;
  const missed = (f) => f.uncovered.length > 0;
  if (labelled) {
    $("truthLegend").hidden = false;
    filters.push(["标注区域未遮全", missed]);
    filters.push(["未遮全且复检无命中", (f) => missed(f) && !f.remaining.length]);
  }
  const tones = (f) => {
    if (missed(f)) return "uncovered";
    if (f.remaining.length) return "residual";
    if (hasHint(f)) return "gap";
    if (!f.masks.length) return "blank";
    return f.drops.length ? "drop" : "";
  };
  const make = (tag, text, cls = "") => {
    const el = document.createElement(tag);
    el.textContent = text;
    el.className = cls;
    return el;
  };
  const pad = (n) => String(n).padStart(2, "0");
  const stamp = (i) => {
    const ms = Math.round((i / fps) * 1000);
    return (
      pad(Math.floor(ms / 60000)) +
      ":" +
      pad(Math.floor(ms / 1000) % 60) +
      "." +
      String(ms % 1000).padStart(3, "0")
    );
  };
  let pos = 0,
    channel = "candidate",
    kind = "face",
    timer = null;
  let drag = null,
    edits = [],
    matches = [],
    loaded = false,
    dirty = false;
  const here = () => frames[pos];
  const current = () => edits.filter((e) => e.first_frame === here().index);
  const ticks = frames.map((f) => make("i", "", tones(f)));
  $("ticks").replaceChildren(...ticks);
  $("privacy").textContent = original ? "受限 · 含原始画面" : "仅供内部复核";
  $("privacy").classList.toggle("private", original);
  $("modes").hidden = !original;
  $("title").textContent = revision.asset_id + " · " + (total > 1 ? "视频逐帧复核" : "图片复核");
  $("meta").textContent =
    revision.job_id +
    "　/　版本 " +
    revision.digest.slice(0, 10) +
    "　/　" +
    (total > 1 ? "本页 " + first + " – " + last + " 帧，共 " + total + " 帧" : "单张图片");
  $("dimensions").textContent = width + " × " + height + " px";
  if (labelled)
    $("meta").textContent += "　/　标注对照 · 本页 " + data.assessment.uncovered_frames.length + " 帧未遮全";
  $("index").min = first;
  $("index").max = last;
  $("total").textContent = "/ " + (total - 1);
  $("scrub").max = frames.length - 1;
  for (const id of ["index", "scrub", "play"]) $(id).disabled = frames.length === 1;
  function resize() {
    const s = Math.min($("stage").clientWidth / width, $("stage").clientHeight / height);
    const w = width * s,
      h = height * s,
      dpr = window.devicePixelRatio || 1;
    $("imageBox").style.width = w + "px";
    $("imageBox").style.height = h + "px";
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    paint();
  }
  function mark(box, color, label, dashed = false) {
    const sx = canvas.clientWidth / width,
      sy = canvas.clientHeight / height;
    const [x, y, r, b] = box.map((v, i) => v * (i % 2 ? sy : sx));
    ctx.lineWidth = 2;
    ctx.strokeStyle = color;
    ctx.setLineDash(dashed ? [5, 3] : []);
    ctx.strokeRect(x, y, r - x, b - y);
    if (!label) return;
    ctx.font = "bold 11px sans-serif";
    const tw = ctx.measureText(label).width + 10;
    const tx = Math.max(0, Math.min(x, canvas.clientWidth - tw));
    const ty = y > 20 ? y - 18 : Math.min(b, canvas.clientHeight - 18);
    ctx.fillStyle = color;
    ctx.fillRect(tx, ty, tw, 18);
    ctx.fillStyle = "#10212a";
    ctx.fillText(label, tx + 5, ty + 13);
  }
  function paint() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!loaded) return;
    const frame = here();
    if ($("overlay").checked) {
      for (const mask of frame.masks) {
        mark(mask.box, colors[mask.origin], names[mask.kind] + (mask.origin === "gap" ? " · 暂补" : ""));
      }
      for (const hint of frame.hints) {
        if (!hint.anchors) mark(hint.box, colors.gap, "断检建议", true);
      }
      for (const box of frame.patterns) mark(box, colors.gap, "条纹疑点", true);
      for (const box of frame.plateEdges) mark(box, colors.gap, "贴边大框待核对", true);
      for (const hit of frame.remaining)
        mark(hit.box, colors.residual, missed(frame) ? "" : "疑似残留", true);
      for (const hit of frame.uncovered) mark(hit.box, colors.uncovered, names[hit.kind] + " · 未遮全", true);
      for (const edit of current()) mark(edit.box, colors.draft, names[edit.kind] + " · 新增", true);
    }
    if (drag) mark(drag.box, colors.draft, "", true);
  }
  function load() {
    loaded = false;
    image.style.visibility = "hidden";
    $("error").hidden = true;
    paint();
    image.src = "data:image/jpeg;base64," + here()[channel];
  }
  image.onload = () => {
    loaded = true;
    image.style.visibility = "visible";
    paint();
  };
  image.onerror = () => {
    loaded = false;
    $("error").hidden = false;
    pause();
  };
  function filterQueue() {
    const chosen = filters[Number($("category").value)][1];
    matches = [];
    const items = [];
    frames.forEach((frame, i) => {
      if (!chosen(frame)) return;
      matches.push(i);
      const item = make("button", frame.index);
      item.dataset.frame = i;
      item.onclick = () => go(i);
      items.push(item);
    });
    $("queue").replaceChildren(...items);
    $("count").textContent = "本页匹配 " + matches.length + " 帧";
    $("before").disabled = $("after").disabled = matches.length === 0;
    if (!matches.length) $("queue").append(make("span", "此筛选没有匹配帧", "muted"));
  }
  function moveMatch(direction) {
    const next =
      direction === 1
        ? matches.find((i) => i > pos)
        : matches
            .slice()
            .reverse()
            .find((i) => i < pos);
    if (matches.length) go(next ?? (direction === 1 ? matches[0] : matches[matches.length - 1]));
  }
  function controls() {
    const f = here();
    $("prev").disabled = pos === 0;
    $("next").disabled = pos === frames.length - 1;
    $("index").value = f.index;
    $("scrub").value = pos;
    $("time").textContent = stamp(f.index);
    const q = $("queue");
    for (const button of q.querySelectorAll("button")) {
      const active = Number(button.dataset.frame) === pos;
      button.setAttribute("aria-current", String(active));
      if (
        active &&
        (button.offsetTop < q.offsetTop + q.scrollTop ||
          button.offsetTop + button.offsetHeight > q.offsetTop + q.scrollTop + q.clientHeight)
      ) {
        q.scrollTop = button.offsetTop - q.offsetTop;
      }
    }
    const notices = [];
    if (missed(f)) notices.push("标注中有 " + f.uncovered.length + " 个区域未被遮全，请核对粉色虚线框。");
    if (missed(f) && !f.remaining.length) notices.push("本帧模型复检未命中。");
    if (f.remaining.length) notices.push("副本仍有可疑区域，请核对红色虚线框。");
    if (hasGap(f))
      notices.push(
        f.hints.some((h) => h.anchors)
          ? "含跨帧推算位置，请逐一核对目标和范围。"
          : "前后帧提示断检，请检查相邻画面。",
      );
    if (!f.masks.length) notices.push("本帧未遮盖，请检查是否漏检。");
    if (f.patterns.length) notices.push("虚线处有规则条纹，未据此自动遮盖。请对照原件确认是否需要补框。");
    if (f.plateEdges.length)
      notices.push("贴边大框未通过换尺度复检，未据此自动遮盖。请对照原件核对近景车牌，必要时补框。");
    if (f.masks.some(faceRechecked)) notices.push("本帧含局部复检的人脸，请核对边缘及相邻人脸。");
    if (f.masks.some(occluded)) notices.push("疑似遮挡车牌，请核对两端是否属于同一目标，是否遗漏邻车。");
    else if (f.masks.some(rechecked)) notices.push("本帧含补充检出的车牌，请核对位置及周边小目标。");
    if (f.masks.some(extended)) notices.push("车牌遮盖已沿连续底色扩展，请核对两端和相邻物体。");
    if (f.reasons.includes("oversized_proposal")) notices.push("已排除异常大框，请检查原画面。");
    for (const d of f.drops)
      notices.push(
        "第 " +
          d.start +
          " 帧起" +
          names[d.kind] +
          "检出数下降，之前 " +
          d.before +
          " 个，本帧 " +
          d.now +
          " 个。请核对有无遮挡或出画。",
      );
    $("notice").className = tones(f);
    $("notice").textContent = notices.join("") || "本帧无自动提示，仍需检查远处目标、边缘和叠加文字。";
    const manual = current();
    const buttons = [];
    for (const target of [...f.hints, ...f.remaining]) {
      const title = target.anchors ? "采用推算位置" : "按建议位置补框";
      const button = make("button", names[target.kind] + " · " + title + " " + (buttons.length + 1), "small");
      button.title =
        (target.anchors ? "参考帧 " + target.anchors.join("、") + "　" : "") + target.box.join(", ");
      button.disabled = manual.some((m) => m.kind === target.kind && String(m.box) === String(target.box));
      button.onclick = () => {
        if (loaded) add(target.kind, target.box);
      };
      buttons.push(button);
    }
    $("suggestions").replaceChildren(...buttons);
    const all = [...f.masks, ...manual.map((e) => ({ ...e, origin: "draft" }))];
    $("boxesTitle").textContent = "第 " + f.index + " 帧 · " + all.length + " 个框";
    $("boxes").replaceChildren(
      ...all.map((m) => {
        const line = make("div", "", "top");
        line.append(
          make("span", names[m.kind] + " · " + maskLabel(m), m.origin === "draft" ? "tone draft" : ""),
          make("code", m.box.join(", ")),
        );
        return line;
      }),
    );
    $("undo").disabled = !manual.length;
    $("download").disabled = !edits.length;
    $("saveText").textContent = "导出补框清单" + (edits.length ? " (" + edits.length + ")" : "");
    ticks[pos].classList.toggle("draft", manual.length > 0);
  }
  function pause() {
    clearInterval(timer);
    timer = null;
    $("play").textContent = "▶";
    $("play").setAttribute("aria-label", "播放");
  }
  function go(i, playing = false) {
    if (!Number.isInteger(i) || drag) return;
    if (!playing) pause();
    pos = Math.max(0, Math.min(i, frames.length - 1));
    $("feedback").textContent = "";
    controls();
    load();
  }
  function toggle() {
    if (timer) return pause();
    if (frames.length === 1 || drag) return;
    if (pos === frames.length - 1) go(0);
    $("play").textContent = "Ⅱ";
    $("play").setAttribute("aria-label", "暂停");
    timer = setInterval(
      () => {
        if (pos === frames.length - 1) pause();
        else if (loaded) go(pos + 1, true);
      },
      Math.max(40, 1000 / fps),
    );
  }
  function add(type, box) {
    pause();
    const frame = here().index;
    edits.push({ kind: type, first_frame: frame, last_frame: frame, box });
    dirty = true;
    $("overlay").checked = true;
    controls();
    paint();
    $("feedback").textContent = "已记录本帧补框。导入并重跑后才会写入副本。";
  }
  function point(e) {
    const r = canvas.getBoundingClientRect();
    return [
      Math.max(0, Math.min(width, ((e.clientX - r.left) * width) / r.width)),
      Math.max(0, Math.min(height, ((e.clientY - r.top) * height) / r.height)),
    ];
  }
  canvas.onpointerdown = (e) => {
    if (!loaded || drag || e.button !== 0) return;
    pause();
    const [x, y] = point(e);
    drag = { x, y, id: e.pointerId, box: [x, y, x, y] };
    canvas.setPointerCapture(e.pointerId);
  };
  function update(e) {
    if (drag?.id !== e.pointerId) return;
    const [x, y] = point(e);
    drag.box = [
      Math.floor(Math.min(x, drag.x)),
      Math.floor(Math.min(y, drag.y)),
      Math.ceil(Math.max(x, drag.x)),
      Math.ceil(Math.max(y, drag.y)),
    ];
    paint();
  }
  canvas.onpointermove = update;
  canvas.onpointerup = (e) => {
    if (drag?.id !== e.pointerId) return;
    update(e);
    const box = drag.box;
    drag = null;
    if (box[2] - box[0] >= 2 && box[3] - box[1] >= 2) add(kind, box);
    else paint();
  };
  canvas.onpointercancel = canvas.onlostpointercapture = () => {
    drag = null;
    paint();
  };
  $("undo").onclick = () => {
    pause();
    const edit = current().at(-1);
    if (!edit) return;
    edits.splice(edits.lastIndexOf(edit), 1);
    dirty = Boolean(edits.length);
    controls();
    paint();
    $("feedback").textContent = "已撤销本帧最后一个新增框。";
  };
  $("download").onclick = () => {
    pause();
    if (!edits.length) return;
    const payload = JSON.stringify({ ...revision, corrections: edits }, null, 2);
    const url = URL.createObjectURL(new Blob([payload], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = revision.asset_id + "-" + first + "-" + last + "-" + revision.digest.slice(0, 10) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    dirty = false;
    $("feedback").textContent = "请检查下载的 JSON 清单，再用 vdc revise 导入。";
  };
  for (const button of $("kinds").children)
    button.onclick = () => {
      kind = button.dataset.kind;
      for (const el of $("kinds").children) el.setAttribute("aria-pressed", String(el === button));
    };
  for (const button of $("modes").children)
    button.onclick = () => {
      if (drag) return;
      channel = button.id;
      for (const el of $("modes").children) el.setAttribute("aria-pressed", String(el === button));
      go(pos);
    };
  $("overlay").onchange = paint;
  $("play").onclick = toggle;
  $("prev").onclick = () => go(pos - 1);
  $("next").onclick = () => go(pos + 1);
  $("before").onclick = () => moveMatch(-1);
  $("after").onclick = () => moveMatch(1);
  $("scrub").oninput = (e) => go(Number(e.target.value));
  $("index").onchange = (e) =>
    go(e.target.validity.valid && e.target.value ? Number(e.target.value) - first : pos);
  $("index").onkeydown = (e) => {
    if (e.key === "Enter") e.target.blur();
  };
  $("category").onchange = () => {
    filterQueue();
    go(matches[0] ?? pos);
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && drag) {
      drag = null;
      paint();
      return;
    }
    if (e.target.matches("input,select") || e.ctrlKey || e.altKey || e.metaKey || drag) return;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      go(pos + (e.key === "ArrowRight" ? 1 : -1));
    } else if (e.code === "Space" && !e.target.matches("button")) {
      e.preventDefault();
      toggle();
    }
  });
  window.addEventListener("beforeunload", (e) => {
    if (dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
  filters.forEach(([title, test], i) => {
    const count = frames.filter(test).length;
    $("category").add(new Option(title + " · " + count + " 帧", i));
  });
  $("category").value = String(labelled && frames.some(missed) ? all + 1 : frames.some(flagged) ? 0 : all);
  filterQueue();
  new ResizeObserver(resize).observe($("stage"));
  resize();
  go(matches[0] ?? 0);
})();
