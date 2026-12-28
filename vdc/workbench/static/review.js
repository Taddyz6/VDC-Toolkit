import {
  button,
  cues,
  el,
  field,
  icon,
  input,
  label,
  modal,
  notice,
  select,
  table,
  tick,
  toast,
} from "./ui.js";

function modify(t, ctx, change, description) {
  if (!t.allowed.includes("correct")) return;
  modal(
    "提交补标并重新预检",
    el(
      "div",
      "stack",
      el("strong", "", description),
      notice(
        "生成 V" + (t.generation + 1),
        "补标只会增加遮盖。新版本重新确认范围、处理并复核，旧版意见仅留作历史。",
        "amber",
      ),
      el("p", "muted", "补标账号 · " + ctx.status.me.id),
    ),
    "提交补标",
    () => ctx.act(t, "correct", change),
  );
}
function manualNote(row, n, t, ctx) {
  const text = el("textarea", "note-source");
  text.readOnly = true;
  text.value = row.note;
  text.rows = 3;
  text.setAttribute("aria-label", "工单第 " + n + " 行原备注");
  const kind = select(
    Object.fromEntries(
      [
        "owner_name",
        "address",
        "phone",
        "plate",
        "vin",
        "email",
        "id_card",
        "vehicle_id",
        "order_id",
        "fault_id",
      ].map((k) => [k, label(k)]),
    ),
  );
  kind.setAttribute("aria-label", "补标类别");
  const btn = button(
    "补标选中文字",
    () => {
      if (text.selectionStart === text.selectionEnd) throw Error("请先在原备注中选中需要补充脱敏的文字。");
      const position = (end) => {
        const tokens = row.note.match(/\r\n|[\s\S]/gu) || [];
        let consumed = 0,
          points = 0;
        for (const ch of tokens) {
          if (consumed >= end) break;
          points += Array.from(ch).length;
          consumed += ch === "\r\n" ? 1 : ch.length;
        }
        return points;
      };
      const start = position(text.selectionStart),
        end = position(text.selectionEnd);
      modify(
        t,
        ctx,
        { row: n, start, end, label: kind.value },
        "工单第 " + n + " 行 · " + label(kind.value) + " · " + (end - start) + " 个字符",
      );
    },
    "outline",
  );
  return el("div", "manual-note", text, el("div", "row", kind, btn));
}
function tables(view, t, ctx, common) {
  const counts = t.summary.counts;
  const reader = common.reader,
    focus = reader.focus;
  const resume = t.coverage?.next;
  let name = focus?.table ?? resume?.table ?? "orders",
    start = Math.floor((focus?.index ?? resume?.start ?? 0) / 20) * 20;
  reader.go = (at) => {
    name = at.table;
    start = Math.floor(at.index / 20) * 20;
    return draw();
  };
  const tabs = el("div", "tabletabs"),
    note = el("p", "note", "相同车辆使用同一代号。原件对照只展示与副本行对应的标准化输入。"),
    page = el("div", ""),
    nav = el("div", "between pager");
  view.append(tabs, note, page, nav);
  const draw = async () => {
    tabs.replaceChildren(
      ...["orders", "vehicles", "faults"].map((k) =>
        button(
          label(k) + " " + counts[k],
          () => {
            name = k;
            start = 0;
            return draw();
          },
          name === k ? "selected" : "",
        ),
      ),
    );
    page.replaceChildren(el("p", "loading", "正在核验副本…"));
    nav.replaceChildren();
    const result = await common.read({ table: name, start });
    if (!result) return;
    const rows = result.rows.map((r, i) => [start + i + 1, ...r]);
    reader.choices = result.rows.map((_, i) => ({ table: name, index: start + i }));
    const out = rows.length
      ? table(["行", ...result.fields.map(label)], rows, "records")
      : notice("本批无故障明细", "空表不计入载入进度。");
    const here = focus?.table === name && focus.index >= start && focus.index < start + rows.length;
    if (here) out.querySelectorAll("tbody tr")[focus.index - start].classList.add("review-target");
    page.replaceChildren(
      el(
        "div",
        "between result-head",
        el("strong", "", "脱敏副本"),
        el("span", "muted", "共 " + result.total + " 行"),
      ),
      out,
    );
    if (result.source && rows.length) {
      const compare = el("div", "source-list");
      result.source.forEach((row, i) => {
        const n = i + start + 1;
        const details = el("details", "source-row", el("summary", "", "第 " + n + " 行 · 标准化原件"));
        details.open = here ? start + i === focus.index : i === 0;
        const cells = Object.entries(row).map(([key, value]) =>
          el("div", "source-field", el("span", "", label(key)), el("span", "", value || "—")),
        );
        details.append(el("div", "source-grid", ...cells));
        if (row.note && name === "orders" && result.fields.includes("note") && common.canEdit)
          details.append(el("p", "note", "选取原备注片段可补充脱敏"), manualNote(row, n, t, ctx));
        compare.append(details);
      });
      page.append(compare);
    }
    const prev = button(
        "上一页",
        () => {
          start -= 20;
          return draw();
        },
        "outline",
      ),
      next = button(
        "下一页",
        () => {
          start += 20;
          return draw();
        },
        "outline",
      );
    prev.disabled = start === 0;
    next.disabled = start + 20 >= result.total;
    if (result.total > 20)
      nav.append(
        el("span", "muted", "第 " + (start + 1) + " – " + (start + rows.length) + " 行"),
        el("div", "row", prev, next),
      );
  };
  return draw;
}
function media(view, t, ctx, common) {
  const assets = t.plan.assets,
    video = t.kind === "video";
  const reader = common.reader,
    focus = reader.focus,
    resume = t.coverage?.next;
  let asset = assets.find((a) => a.id === (focus?.asset ?? resume?.asset)) || assets[0],
    pos = focus?.index ?? resume?.start ?? 0,
    batch = [],
    playing = false,
    timer = null,
    selection = null,
    pending = [];
  const choose = select(
    Object.fromEntries(
      assets.map((a, i) => [
        a.id,
        (video ? "视频 " : "图片 ") + (i + 1) + " / " + assets.length + " · " + a.id,
      ]),
    ),
  );
  choose.setAttribute("aria-label", "影像编号");
  choose.value = asset.id;
  const metric = el("span", "muted"),
    frames = el("div", "frames"),
    issues = el("div", "flags"),
    jump = el("div", "jumps"),
    editor = el("div", "edit-area"),
    legend = el("div", "legend"),
    strip = el("div", "filmstrip"),
    bar = el("div", "playback"),
    pane = el("div", "viewpane");
  const overlay = tick("标出遮盖位置", false);
  const back = button("上一" + (video ? "帧" : "张"), () => move(-1), "outline"),
    forward = button("下一" + (video ? "帧" : "张"), () => move(1), "outline");
  const play = button(
    "播放",
    () => {
      if (selection) throw Error("请先暂存或清除当前选区。");
      if (playing) {
        pause();
        return;
      }
      if (pos === asset.frames - 1) pos = 0;
      playing = true;
      play.textContent = "暂停";
      return advance();
    },
    "outline",
  );
  const range = input("", "0", "range"),
    index = input("", "1", "number");
  range.min = 0;
  range.step = 1;
  range.setAttribute("aria-label", "拖动选帧");
  index.min = 1;
  index.step = 1;
  index.setAttribute("aria-label", "跳至帧号");
  index.onchange = () => {
    if (!index.checkValidity() || !index.value) {
      index.value = pos + 1;
      return;
    }
    seek(Number(index.value) - 1);
  };
  range.oninput = () => {
    pause();
    index.value = Number(range.value) + 1;
  };
  range.onchange = () => seek(Number(range.value));
  choose.onchange = () => change(choose.value);
  overlay.i.onchange = () => draw();
  const counter = el("span", "muted frame-total");
  bar.append(back, ...(video ? [play, range, index, counter] : []), forward);
  if (!video && assets.length === 1) bar.hidden = true;
  pane.append(
    el("div", "between framehead", el("div", "row", choose, metric), overlay.box),
    frames,
    bar,
    ...(video ? [strip] : []),
    legend,
    issues,
    jump,
    editor,
  );
  view.append(pane);
  function pause() {
    playing = false;
    clearTimeout(timer);
    play.textContent = "播放";
  }
  common.pause = pause;
  reader.pause = pause;
  reader.go = (at) => (video ? seek(at.index) : change(at.asset));
  function filmstrip() {
    strip.replaceChildren(
      ...batch.map((f) => {
        const img = el("img");
        img.alt = "";
        img.src = "data:image/jpeg;base64," + f.candidate;
        const b = button("", () => seek(f.index), f.reasons.length ? "flagged" : "");
        b.replaceChildren(img, el("span", "", f.index + 1));
        b.setAttribute("aria-label", "查看第 " + (f.index + 1) + " 帧");
        b.title = f.reasons.map((k) => cues[k] || k).join("、");
        return b;
      }),
    );
  }
  async function advance() {
    if (!pane.isConnected || document.hidden || !playing) {
      pause();
      return;
    }
    try {
      await draw();
    } catch (e) {
      toast(e.message, true);
      pause();
      return;
    }
    if (!playing || pos >= asset.frames - 1) {
      pause();
      return;
    }
    const [p, q = 1] = String(asset.fps).split("/").map(Number);
    timer = setTimeout(
      () => {
        pos++;
        advance();
      },
      Math.max(60, (1000 * q) / p),
    );
  }
  function change(id) {
    pause();
    if (pending.length || selection) {
      choose.value = asset.id;
      toast("请先提交或清除当前图片上的补框。", true);
      return;
    }
    asset = assets.find((a) => a.id === id);
    choose.value = id;
    pos = 0;
    batch = [];
    return draw();
  }
  async function seek(n) {
    pause();
    if (n < 0 || n >= asset.frames) return;
    if (selection) {
      range.value = pos;
      index.value = pos + 1;
      toast("请先暂存或清除当前选区。", true);
      return;
    }
    pos = n;
    try {
      await draw();
    } catch (e) {
      toast(e.message, true);
    }
  }
  function move(offset) {
    return video ? seek(pos + offset) : change(assets[assets.indexOf(asset) + offset].id);
  }
  function panel(frame, key, canvas) {
    const img = el("img");
    img.alt = key === "candidate" ? "脱敏后画面" : "原始画面";
    img.src = "data:image/jpeg;base64," + frame[key];
    img.draggable = false;
    const cap = el("div", "frame-cap", key === "candidate" ? "脱敏副本" : "原件");
    return el("figure", "", el("div", "picture", img, canvas), cap);
  }
  const kind = select({ face: "人脸", plate: "车牌", text: "画面文字", other: "其他" });
  kind.setAttribute("aria-label", "补框类别");
  const end = input("", "1", "number");
  end.step = 1;
  end.setAttribute("aria-label", "补框截止帧号");
  const toggle = tick("手动补框", false);
  toggle.i.onchange = () => {
    pause();
    selection = null;
    draw();
  };
  function paint(canvas, frame) {
    const c = canvas.getContext("2d"),
      sx = canvas.width / asset.width,
      sy = canvas.height / asset.height;
    c.clearRect(0, 0, canvas.width, canvas.height);
    function rect(box, color, fill = false) {
      const [x, y, r, b] = box,
        points = [x * sx, y * sy, (r - x) * sx, (b - y) * sy];
      c.lineWidth = Math.max(canvas.width / 330, 1.5);
      c.strokeStyle = color;
      c.strokeRect(...points);
      if (fill) {
        c.fillStyle = "rgba(255,184,61,0.20)";
        c.fillRect(...points);
      }
    }
    if (overlay.i.checked)
      for (const mask of frame.masks) rect(mask.box, mask.kind === "face" ? "#63f2d1" : "#6fb7ff");
    for (const mark of pending)
      if (mark.first_frame <= pos && pos <= mark.last_frame) rect(mark.box, "#ffbe50", true);
    if (selection) rect(selection, "#ffb338", true);
  }
  function drawing(layer, frame) {
    const canvas = el("canvas"),
      scale = Math.min(1, 1280 / Math.max(asset.width, asset.height));
    canvas.width = Math.round(asset.width * scale);
    canvas.height = Math.round(asset.height * scale);
    canvas.className = toggle.i.checked ? "drawing" : "";
    const pixel = (e) => {
      const b = canvas.getBoundingClientRect();
      return [
        Math.max(0, Math.min(asset.width, ((e.clientX - b.left) * asset.width) / b.width)),
        Math.max(0, Math.min(asset.height, ((e.clientY - b.top) * asset.height) / b.height)),
      ];
    };
    let from;
    function update(e) {
      if (!from || !canvas.hasPointerCapture(e.pointerId)) return;
      const [x, y] = pixel(e);
      selection = [
        Math.floor(Math.min(from[0], x)),
        Math.floor(Math.min(from[1], y)),
        Math.ceil(Math.max(from[0], x)),
        Math.ceil(Math.max(from[1], y)),
      ];
      layer.forEach((c) => paint(c, frame));
    }
    canvas.onpointerdown = (e) => {
      if (!toggle.i.checked || e.button !== 0) return;
      pause();
      canvas.setPointerCapture(e.pointerId);
      from = pixel(e);
      update(e);
    };
    canvas.onpointermove = update;
    canvas.onpointerup = (e) => {
      if (!from) return;
      update(e);
      from = null;
      if (selection[2] <= selection[0] || selection[3] <= selection[1]) selection = null;
      editorUI();
    };
    canvas.onpointercancel = () => {
      from = null;
      selection = null;
      draw();
    };
    paint(canvas, frame);
    layer.push(canvas);
    return canvas;
  }
  function editorUI() {
    editor.replaceChildren();
    if (!common.canEdit) return;
    const msg = el(
      "div",
      "between",
      toggle.box,
      el(
        "span",
        "muted",
        pending.length ? "已暂存 " + pending.length + " 个补框" : "只增加遮盖，不移除模型遮盖",
      ),
    );
    editor.append(msg);
    if (!toggle.i.checked && !pending.length) return;
    end.min = pos + 1;
    end.max = asset.frames;
    end.value = pos + 1;
    const add = button(
      "暂存补框",
      () => {
        if (!selection || !end.checkValidity() || !end.value) throw Error("请先拖动框选区域并核对截止帧。");
        pending.push({
          kind: kind.value,
          box: selection,
          first_frame: pos,
          last_frame: Number(end.value) - 1,
        });
        selection = null;
        return draw();
      },
      "outline",
      "plus",
    );
    if (toggle.i.checked)
      editor.append(
        el(
          "p",
          "note",
          selection
            ? "已框选区域，请指定类别后暂存。"
            : "在画面上按住并拖动框选。" + (video ? "跨帧使用同一位置，移动目标请分段标注。" : ""),
        ),
        el("div", "row tools", field("遮盖类别", kind), video ? field("截止帧（含）", end) : null, add),
      );
    if (pending.length || selection) {
      const undo = button(
        selection ? "清除选区" : "撤回上一框",
        () => {
          if (selection) selection = null;
          else pending.pop();
          return draw();
        },
        "outline",
      );
      const send = button(
        "提交补框",
        () => {
          if (!pending.length || selection) throw Error("请先暂存当前选区，再提交全部补框。");
          modify(t, ctx, { asset: asset.id, edits: pending }, asset.id + " · " + pending.length + " 个补框");
        },
        "primary",
      );
      editor.append(
        el(
          "div",
          "between staged",
          el(
            "div",
            "grow",
            pending.map((e) =>
              el(
                "p",
                "note",
                label(e.kind) +
                  (video ? " · 第 " + (e.first_frame + 1) + " – " + (e.last_frame + 1) + " 帧" : "") +
                  " · " +
                  e.box.join(", "),
              ),
            ),
          ),
          el("div", "row", undo, send),
        ),
      );
    }
  }
  async function draw() {
    const n = pos,
      a = asset;
    back.disabled = video ? n === 0 : assets[0] === a;
    forward.disabled = video ? n === a.frames - 1 : assets.at(-1) === a;
    range.max = a.frames - 1;
    range.value = n;
    index.max = a.frames;
    index.value = n + 1;
    counter.textContent = "/ " + a.frames + " 帧";
    metric.textContent = a.width + " × " + a.height;
    let frame = batch.find((x) => x.index === n);
    if (!frame) {
      batch = [];
      strip.replaceChildren();
      frames.replaceChildren(el("div", "loading", "正在核验并读取画面…"));
      issues.replaceChildren();
      editor.replaceChildren();
      legend.replaceChildren();
      jump.replaceChildren();
      const r = await common.read({ asset: a.id, start: Math.floor(n / 24) * 24 });
      if (!r || pos !== n || a !== asset) return;
      batch = r.frames;
      frame = batch.find((f) => f.index === n);
      if (video) filmstrip();
    }
    reader.choices = [{ asset: a.id, index: n }];
    if (video)
      for (const [i, b] of Array.from(strip.children).entries()) {
        b.setAttribute("aria-current", String(batch[i].index === n));
      }
    const layer = [];
    frames.classList.toggle("two", !!frame.source);
    frames.replaceChildren(panel(frame, "candidate", drawing(layer, frame)));
    if (frame.source) frames.append(panel(frame, "source", drawing(layer, frame)));
    const count = (type) => frame.masks.filter((m) => m.kind === type).length;
    legend.replaceChildren(
      el("span", "", "本帧遮盖 " + frame.masks.length + " 处"),
      el("span", "face", "人脸 " + count("face")),
      el("span", "plate", "车牌 " + count("plate")),
      el("span", "muted", "人工补框 " + frame.masks.filter((m) => m.origin === "manual").length),
    );
    issues.replaceChildren(...frame.reasons.map((k) => el("span", "flag", cues[k] || k)));
    jump.replaceChildren();
    if (video) {
      const hits = t.evidence.flags[a.id] || {};
      for (const [k, entry] of Object.entries(hits)) {
        const next = entry.ranges.find(([start]) => start > n) || entry.ranges[0];
        if (next)
          jump.append(
            button((cues[k] || k) + " · " + entry.frames + " 帧", () => seek(next[0]), "link", "right"),
          );
      }
      jump.append(
        el("p", "note", "帧号从 1 开始。缩略图只显示副本，橙点表示核查提示。点击缩略图可逐帧查看。"),
      );
    }
    editorUI();
  }
  return () => {
    pause();
    batch = [];
    frames.replaceChildren();
    return draw();
  };
}

export async function viewer(root, t, ctx, reader) {
  let stamp = 0;
  const zone = el("div", "viewzone"),
    toggle = button("查看原件对照", () => toggleOriginal(), "outline", "eye");
  const common = {
    reader,
    original: false,
    pause: () => {},
    canEdit: t.allowed.includes("correct"),
    async read(body) {
      const current = ++stamp;
      root.dataset.loading = "true";
      reader.busy();
      let r;
      try {
        r = await ctx.act(t, "preview", { ...body, original: common.original });
      } catch (e) {
        if (current === stamp) reader.panel.textContent = "本次读取未完成，请重新打开脱敏结果。";
        throw e;
      }
      if (!root.isConnected || stamp !== current || r.revision !== t.revision) return null;
      delete root.dataset.loading;
      reader.loaded(r);
      return r;
    },
  };
  const tag = el("span", "muted", "仅展示脱敏副本");
  const bar = el("div", "between viewerhead", tag, t.allowed.includes("original") ? toggle : null);
  root.append(bar);
  if (reader.marker) root.append(reader.marker);
  root.append(zone, reader.panel);
  const draw = t.kind === "service" ? tables(zone, t, ctx, common) : media(zone, t, ctx, common);
  async function change(show) {
    stamp++;
    common.original = show;
    toggle.replaceChildren(icon("eye"), show ? "隐藏原件" : "查看原件对照");
    tag.textContent = show ? "原件对照已开启 · 请注意屏幕隐私" : "仅展示脱敏副本";
    tag.className = show ? "sensitive" : "muted";
    await draw();
  }
  function toggleOriginal() {
    common.pause();
    if (common.original) return change(false);
    modal(
      "查看受限原件",
      el(
        "div",
        "stack",
        notice(
          "原件可能含直接标识",
          "只在有权查看且周围环境适合时开启。每次读取原件都会记入操作记录。",
          "amber",
        ),
        el("p", "muted", "查看账号 · " + ctx.status.me.id),
      ),
      "确认查看",
      () => change(true),
    );
  }
  await draw();
}
