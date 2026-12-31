import { $, esc, media, fileTitle, hint } from "./view.js";

export async function preview(job, index, { dialog, request, notify, save }) {
  const f = job.files[index - 1],
    done = job.stage === "done";
  const url = (frame) => "preview/" + index + "/" + frame;
  if (!media(f)) {
    const data = await request(url(0));
    dialog(
      fileTitle(f) + " · 副本预览",
      `<p>仅显示脱敏副本开头的内容，完整数据请下载核对。</p><pre>${esc(data.text || "内容已置空")}</pre>`,
      true,
    );
    return;
  }
  const row = job.items.find((x) => x.file === index && x.original === "media");
  const { width: w, height: h, frames } = row.facts;
  let frame = 0,
    picture,
    automatic = [],
    boxes = [...(row.boxes || [])],
    origin = null,
    seq = 0;
  dialog(
    fileTitle(f) + (done ? " · 副本预览" : " · 目标核对与补遮"),
    `
 ${done ? "" : hint("蓝框为自动检测，橙框为人工补遮。拖动画框可添加区域。视频补框会在所选帧范围内保持固定位置。")}
 <div class="viewer"><canvas id="photo" aria-label="${done ? "脱敏画面" : "原始画面，可拖动补框"}" class="${done ? "" : "draw"}"></canvas></div>
 <div class="line framebar"><span id="count">正在读取画面…</span>${frames > 1 ? `<label>帧号 <input type="number" id="frame" min="1" max="${frames}" value="1" /> / ${frames}</label><input type="range" aria-label="视频帧" min="1" max="${frames}" value="1" id="scrub"/>` : ""}</div>
 ${
   done
     ? ""
     : `<div class="line framebar"><label>新增区域 <select id="area"><option value="other">其他</option><option value="face">人脸</option><option value="plate">车牌</option><option value="text">文字</option></select></label>
 ${frames > 1 ? `<label>截至第 <input type="number" id="end" min="1" max="${frames}" value="1" /> 帧</label>` : ""}
 <button id="undo" class="quiet">撤销最后一框</button>
 <button id="boxes" class="primary">保存补遮</button></div><ul id="ranges"></ul>`
 }`,
    true,
  );
  const canvas = $("#photo"),
    ctx = canvas.getContext("2d");
  const kinds = { face: "人脸", plate: "车牌", text: "文字", other: "其他" };
  const paint = (temp) => {
    if (!picture || !canvas.isConnected) return;
    ctx.drawImage(picture, 0, 0);
    const draw = ({ box }, color) => {
      const [x, y, r, b] = box;
      ctx.lineWidth = Math.max(canvas.width / 360, 2);
      ctx.strokeStyle = color;
      ctx.strokeRect(
        (x * canvas.width) / w,
        (y * canvas.height) / h,
        ((r - x) * canvas.width) / w,
        ((b - y) * canvas.height) / h,
      );
    };
    if (temp) draw(temp, "#ffaa16");
    for (const item of automatic) draw(item, "#24bcff");
    for (const item of boxes)
      if (item.first_frame <= frame && item.last_frame >= frame) draw(item, "#ffaa16");
    $("#count").textContent =
      w + " × " + h + (done ? " · 脱敏副本" : " · 当前帧检出 " + automatic.length + " 个框");
    if (!done) {
      $("#undo").disabled = !boxes.length;
      $("#ranges").innerHTML = boxes
        .map(
          (b, i) =>
            `<li>${kinds[b.kind]} · ${frames === 1 ? "图片" : "第 " + (b.first_frame + 1) + "–" + (b.last_frame + 1) + " 帧"} · (${b.box.join(", ")}) <button class="link" data-index="${i}">删除</button></li>`,
        )
        .join("");
    }
  };
  async function show(n) {
    const current = ++seq;
    origin = null;
    picture = null;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    $("#count").textContent = "正在读取画面…";
    try {
      const data = await request(url(n));
      const image = new Image();
      image.src = "data:image/png;base64," + data.png;
      await image.decode();
      if (seq !== current || !canvas.isConnected) return;
      frame = n;
      picture = image;
      automatic = data.boxes;
      canvas.width = image.width;
      canvas.height = image.height;
      if ($("#end")) {
        $("#end").min = n + 1;
        $("#end").value = n + 1;
      }
      paint();
    } catch (err) {
      if (current === seq && canvas.isConnected) notify(err);
    }
  }
  if (frames > 1) {
    let timer;
    const seek = (e) => {
      if (!e.target.reportValidity()) return;
      const num = Number(e.target.value);
      if (!Number.isInteger(num) || num < 1 || num > frames) return;
      $("#frame").value = num;
      $("#scrub").value = num;
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (canvas.isConnected) show(num - 1);
      }, 100);
    };
    $("#frame").onchange = seek;
    $("#scrub").oninput = seek;
  }
  if (!done) {
    const pos = (e) => {
      const rect = canvas.getBoundingClientRect();
      return [
        Math.min(w, Math.max(0, ((e.clientX - rect.left) * w) / rect.width)),
        Math.min(h, Math.max(0, ((e.clientY - rect.top) * h) / rect.height)),
      ];
    };
    const region = (e) => {
      const [a, b] = origin,
        [x, y] = pos(e);
      return {
        kind: $("#area").value,
        first_frame: frame,
        last_frame: frames === 1 ? 0 : Number($("#end").value) - 1,
        box: [
          Math.floor(Math.min(a, x)),
          Math.floor(Math.min(b, y)),
          Math.ceil(Math.max(a, x)),
          Math.ceil(Math.max(b, y)),
        ],
      };
    };
    canvas.onpointerdown = (e) => {
      if (!picture || origin || e.button !== 0 || !e.isPrimary) return;
      if ($("#end") && !$("#end").reportValidity()) return;
      canvas.setPointerCapture(e.pointerId);
      origin = pos(e);
    };
    canvas.onpointermove = (e) => {
      if (origin && e.isPrimary) paint(region(e));
    };
    canvas.onpointerup = (e) => {
      if (!origin || !e.isPrimary) return;
      const item = region(e);
      origin = null;
      if (item.box[2] - item.box[0] < 2 || item.box[3] - item.box[1] < 2)
        notify("区域过小，请拖动绘制。");
      else if (boxes.length >= 100) notify("每份影像最多补遮 100 个区域。");
      else boxes.push(item);
      paint();
    };
    canvas.onpointercancel = () => {
      origin = null;
      paint();
    };
    $("#undo").onclick = () => {
      boxes.pop();
      paint();
    };
    $("#ranges").onclick = (e) => {
      if (e.target.dataset.index != null) {
        boxes.splice(Number(e.target.dataset.index), 1);
        paint();
      }
    };
    $("#boxes").onclick = async (e) => {
      e.target.disabled = true;
      try {
        await save({ [row.id]: { boxes: boxes.length ? boxes : null } });
      } catch (err) {
        notify(err);
      } finally {
        e.target.disabled = false;
      }
    };
  }
  await show(0);
}
