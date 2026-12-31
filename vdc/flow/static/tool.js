import {
  $,
  esc,
  opts,
  steps,
  btn,
  tagView,
  tableRow,
  status,
  submit,
  results,
  action,
  hint,
  scanView,
} from "./view.js";
import { preview } from "./preview.js";

const token = $('meta[name="vdc-token"]').content,
  modal = $("#modal"),
  main = $("#main"),
  notice = $("#notice");
let key = sessionStorage.getItem("batch"),
  job = null,
  cfg,
  files = [],
  page = 0,
  stage = 1,
  filter = "",
  search = "",
  file = "",
  locked = false;
let reminder,
  watch,
  epoch = 0;

async function request(path, data, method, download = false) {
  const headers = { "X-VDC-Token": token };
  if (key) headers["X-Batch"] = key;
  if (data) headers["Content-Type"] = "application/json";
  const res = await fetch("/api/" + path, {
    method: method || (data ? "POST" : "GET"),
    headers,
    body: data ? JSON.stringify(data) : undefined,
  });
  if (!res.ok) {
    const msg = (await res.json().catch(() => ({}))).error || "请求未完成，请稍后重试。";
    if (res.status === 404 && key) {
      forget();
      render();
    }
    if (res.status === 409 && key && path !== "batch") {
      modal.close();
      await refresh();
    }
    throw new Error(msg);
  }
  return download ? res.blob() : res.json();
}

function notify(err) {
  const msg = err instanceof Error ? err.message : err;
  const safe = err instanceof TypeError ? "暂时无法连接服务，请检查网络后重试。" : msg;
  if (modal.open) {
    const target = $("#problem");
    target.textContent = safe;
    target.hidden = false;
    return;
  }
  notice.textContent = safe;
  notice.hidden = false;
  clearTimeout(reminder);
  reminder = setTimeout(() => (notice.hidden = true), 6500);
}

function dialog(title, content, wide = false) {
  $("#dialog-title").textContent = title;
  modal.classList.toggle("wide", wide);
  $("#inside").innerHTML = `<div class="problem" role="alert" id="problem" hidden></div>` + content;
  if (!modal.open) modal.showModal();
  $("#inside").scrollTop = 0;
}
modal.onclose = () => {
  if (!modal.open) $("#inside").replaceChildren();
};
$("#dismiss").onclick = () => modal.close();
$("#help").onclick = () =>
  dialog(
    "使用说明",
    `<div class="help">
    <h3>提交文件</h3><p>选择文件或拖放到上传区，确认清单后点击“提交并扫描”。要保持同一车辆在不同文件中的关联，请将这些文件一同提交。</p>
    <h3>查看扫描结果</h3><p>系统识别字段、敏感文本以及影像中的人脸和车牌。扫描结束后自动显示标签，可返回扫描结果查看识别位置与依据。</p>
    <h3>确认标签和策略</h3><p>按需修改分类、保护级别及脱敏策略。无法判断的字段需指定类别或处理方式。只补充可核实的事实，不要用记录数代替人数。影像漏检时可手动补遮。</p>
    <h3>脱敏与下载</h3><p>点击“开始脱敏”后，核对副本并下载所需文件。图片输出为 PNG，视频输出为无声 MP4。批次空闲 45 分钟后自动清除。</p>
    <h3>分级范围</h3><p>根据《汽车数据安全管理若干规定（试行）》、GB/T 43697—2024 等初筛，可按需核对《汽车数据出境安全指引（2026版）》的部分条件。保护级别用于匹配策略，法定分级仍需结合实际业务判断。</p></div>`,
  );

function requirements() {
  dialog(
    "文件要求",
    `<div class="help">
    <h3>批次限制</h3><p>仅上传已获授权的文件。每批最多 12 个文件，合计不超过 512 MB。同批文件共用业务场景和分级条件。</p>
    <h3>表格与文本</h3><p>每个文件不超过 8 MB。CSV、JSON、TXT 使用 UTF-8 编码。表头字段名不能重复。${cfg.xlsx ? "XLSX 仅支持纯数据表，不含公式、宏或嵌入对象。" : ""}</p>
    ${cfg.media ? "<h3>图片与视频</h3><p>JPG、JPEG、PNG 每张不超过 32 MB。MP4 每个不超过 512 MB，最多 18,000 帧，需使用固定帧率。导出的视频不保留音频和字幕轨。</p>" : ""}
    <h3>敏感信息</h3><p>请勿在文件名、表头或 JSON 键中写入个人信息。提交后按文件顺序编号。</p></div>`,
  );
}

function forget() {
  epoch++;
  clearTimeout(watch);
  key = null;
  job = null;
  stage = 1;
  sessionStorage.removeItem("batch");
  filter = search = file = "";
  page = 0;
  files = [];
  modal.close();
}
async function refresh() {
  const n = epoch;
  clearTimeout(watch);
  const data = await request("batch");
  if (n !== epoch) return;
  notice.hidden = true;
  job = data;
  stage = job.stage === "tags" ? 3 : ["masking", "done"].includes(job.stage) ? 4 : 2;
  render();
  if (["scanning", "tagging", "masking"].includes(job.stage)) watch = setTimeout(poll, 650);
}
async function poll() {
  const run = epoch;
  try {
    await refresh();
  } catch (err) {
    if (run !== epoch || !key) return;
    main.setAttribute("aria-busy", "false");
    main.innerHTML = `<section class="panel center" role="alert"><h2>暂时无法获取进度</h2>
      <p>无需重复提交。请检查网络，重新获取本批处理结果。</p>${btn("重新获取", "refresh", "back", "secondary")}</section>`;
    notify(err);
  }
}
function drawTable() {
  const matching = job.items.filter(
    (i) =>
      (!file || String(i.file) === file) &&
      (!filter || { pending: i.unresolved, edited: i.edited, protected: i.action !== "keep" }[filter]) &&
      (!search ||
        [
          i.name,
          cfg.labels[i.label],
          i.category,
          i.attribute,
          i.classification,
          action(i, i.action, cfg),
          i.label,
        ]
          .join(" ")
          .toLowerCase()
          .includes(search.trim().toLowerCase())),
  );
  const total = Math.ceil(matching.length / 10);
  page = Math.max(0, Math.min(total - 1, page));
  $("#rows").innerHTML =
    matching
      .slice(page * 10, page * 10 + 10)
      .map((i) => tableRow(i, cfg, job.stage === "done"))
      .join("") || '<tr><td colspan="6">无符合条件的标签，请调整筛选。</td></tr>';
  $("#pages").innerHTML =
    `<small>共 ${matching.length} 项</small>${total > 1 ? `<div class="line actions">${page > 0 ? btn("上一页", "prev", "", "quiet") : ""}${page + 1} / ${total}${page + 1 < total ? btn("下一页", "next", "", "quiet") : ""}</div>` : ""}`;
}
function render() {
  const done = job?.stage === "done";
  main.setAttribute("aria-busy", "false");
  document.body.dataset.screen = job ? "process" : files.length ? "files" : "upload";
  $("#steps").innerHTML = steps(stage, done, done || job?.stage === "tags");
  if (!job) {
    main.innerHTML = submit(cfg, files);
    $("#picker").onchange = (e) => selectFiles(e.target.files);
    const drop = $("#drop");
    drop.ondragover = (e) => {
      e.preventDefault();
      drop.classList.add("drag");
    };
    drop.ondragleave = (e) => {
      if (!drop.contains(e.relatedTarget)) drop.classList.remove("drag");
    };
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      selectFiles(e.dataTransfer.files);
    };
  } else if (!["tags", "done"].includes(job.stage)) {
    main.innerHTML = status(job);
  } else if (stage === 2) main.innerHTML = scanView(job);
  else if (stage === 4) main.innerHTML = results(job);
  else {
    if (filter === "pending" && !job.items.some((i) => i.unresolved)) filter = "";
    main.innerHTML = tagView(job, cfg);
    $("#filter").value = filter;
    $("#search").value = search;
    $("#file").value = file;
    $("#search").oninput = (e) => {
      page = 0;
      search = e.target.value;
      drawTable();
    };
    $("#filter").onchange = (e) => {
      page = 0;
      filter = e.target.value;
      drawTable();
    };
    $("#file").onchange = (e) => {
      page = 0;
      file = e.target.value;
      drawTable();
    };
    drawTable();
  }
}
function selectFiles(incoming) {
  const next = files.slice();
  try {
    for (const f of incoming) {
      const ext = f.name.lastIndexOf(".") > 0 ? f.name.split(".").pop().toLowerCase() : "";
      if (!Object.hasOwn(cfg.limits, ext)) throw Error("暂不支持此文件格式。");
      if (!f.size) throw Error("无法提交空文件，请重新选择。");
      if (f.size > cfg.limits[ext] * 1048576)
        throw Error(`单个 ${ext.toUpperCase()} 文件不能超过 ${cfg.limits[ext]} MB。`);
      if (!cfg.media && ["png", "jpg", "jpeg", "mp4"].includes(ext))
        throw Error("暂时无法处理图片或视频，请稍后重试。");
      if (!cfg.xlsx && ext === "xlsx") throw Error("暂时无法处理 Excel，请改用 CSV 文件。");
      next.push({
        name: f.name,
        size: f.size,
        type: ext,
        kind: ext === "mp4" ? "video" : /^(jpg|jpeg|png)$/.test(ext) ? "image" : "text",
        raw: f,
      });
    }
    if (next.length > 12 || next.reduce((n, f) => n + f.size, 0) > 512 * 1048576)
      throw Error("每批最多 12 个文件、共 512 MB。");
    files = next;
    notice.hidden = true;
  } catch (e) {
    notify(e);
  }
  render();
}

function submitPatch(edits = {}, facts = {}, previewOnly = false) {
  return request(previewOnly ? "suggest" : "tag", { edits, facts, revision: job.revision });
}
async function save(edits, facts) {
  job = await submitPatch(edits, facts);
  modal.close();
  render();
}
const subset = (dict, keys) => Object.fromEntries(keys.map((k) => [k, dict[k]]));
function edit(id) {
  const orig = job.items[+id],
    done = job.stage === "done";
  let patch = {},
    current = orig;
  dialog(
    done ? "标签详情" : "修改标签与策略",
    `<div class="detail"><strong>文件 ${orig.file} · ${esc(orig.name)}</strong>
 <p>自动识别为${cfg.labels[orig.original]}，可信度${cfg.confidence[orig.confidence]}，共 ${orig.count} 处。</p>
 <p>${esc(orig.reason)}</p></div>
 <div id="editfields"></div>
 <div class="commands line">
 ${done ? "" : btn("恢复自动建议", "restore", "", "quiet")}
 <button class="primary" id="save">${done ? "关闭" : "保存调整"}</button></div>`,
  );
  function draw() {
    const i = current;
    const changeable = i.labels.length > 1 && !done;
    const tags = subset(cfg.labels, i.labels);
    const strategies = Object.fromEntries(i.actions.map((k) => [k, action(i, k, cfg)]));
    $("#editfields").innerHTML = `<div class="formgrid">
 <label>分类标签<select id="label" ${changeable ? "" : "disabled"}>${i.original === "unknown" ? '<option value="unknown">待确定</option>' : ""}${opts(tags, i.label)}</select></label>
 <label>保护级别<select id="grade" ${done ? "disabled" : ""}>${opts(subset(cfg.grades, i.levels), i.grade)}</select></label>
 <label class="full">脱敏策略<select id="action" ${done ? "disabled" : ""}>${i.unresolved ? '<option value="" selected>选择保护方式或更正分类</option>' : ""}${opts(strategies, i.unresolved ? "" : i.action)}</select></label>
 </div>
 <p class="advice">${esc(i.category)} · ${esc(i.attribute)} · ${esc(i.classification)}</p>
 ${hint(esc(i.basis))}<p>${i.restricted ? "原始扫描有敏感线索，不能直接保留原值。" : ""}保护级别可在建议基础上调高。${i.unresolved ? "无法确认时，可选择置空或替换。" : ""}</p>`;
    $("#label").onchange = () =>
      recalc({ label: $("#label").value === "unknown" ? null : $("#label").value });
    $("#grade").onchange = () => recalc({ ...patch, grade: $("#grade").value, action: null });
    $("#action").onchange = () => {
      patch.action = $("#action").value;
    };
  }
  async function recalc(next) {
    $("#save").disabled = true;
    $("#editfields").inert = true;
    try {
      const data = await submitPatch({ [id]: next }, {}, true);
      patch = next;
      current = data.items[+id];
      draw();
    } catch (err) {
      notify(err);
      draw();
    } finally {
      if ($("#save")) {
        $("#save").disabled = false;
        $("#editfields").inert = false;
      }
    }
  }
  draw();
  const restore = $('[data-do="restore"]');
  if (restore) restore.onclick = () => recalc({ label: null, grade: null, action: null });
  $("#save").onclick = async (e) => {
    if (done) return modal.close();
    if (!$("#action").value) return notify("请明确选择分类或保护方式。");
    e.target.disabled = true;
    try {
      await save({ [id]: patch });
    } catch (err) {
      notify(err);
    } finally {
      e.target.disabled = false;
    }
  };
}

function conditions() {
  const done = job.stage === "done";
  const r = job.report;
  const form = r.questions
    .map((q) => {
      let value = q.value ?? "";
      let widget;
      if (q.type === "bool" || q.type === "select") {
        const options = q.type === "bool" ? { "": "待核实", true: "是", false: "否" } : q.options;
        widget = `<select>${opts(options, value)}</select>`;
      } else
        widget = `<input type="number" min="0" step="${q.type === "int" ? "1" : "any"}" value="${esc(value)}" placeholder="待核实" />`;
      return `<label>${esc(q.label)}${widget}<small>${esc(q.help)}</small></label>`;
    })
    .join("");
  dialog(
    "业务场景与分级条件",
    `${hint("仅补充可核实的事实。未知条件留空，不按零或否计算。变更场景后会重新匹配适用条件。")}
 <fieldset class="formgrid" id="facts" ${done ? "disabled" : ""}>${form}</fieldset>
 <p>规则版本 ${esc(r.edition)}${cfg.rules ? "" : " · 部分规则暂不可用，相关条件待核实"}</p>
 <div class="commands line">${done ? "" : btn("恢复自动判断", "clearfacts", "", "quiet")}<button class="primary" id="save">${done ? "关闭" : "保存并重新分级"}</button></div>`,
    true,
  );
  const apply = async (reset) => {
    const changes = {};
    const fields = $("#facts").querySelectorAll("input,select");
    for (let i = 0; i < fields.length; i++) {
      const q = r.questions[i],
        el = fields[i];
      if (reset) {
        changes[q.key] = null;
        continue;
      }
      if (!el.reportValidity()) return;
      const value =
        el.value === ""
          ? null
          : q.type === "bool"
            ? el.value === "true"
            : q.type === "select"
              ? el.value
              : Number(el.value);
      if (q.value !== value) changes[q.key] = value;
    }
    try {
      $("#save").disabled = true;
      await save({}, changes);
    } catch (err) {
      notify(err);
    } finally {
      if ($("#save")) $("#save").disabled = false;
    }
  };
  $("#save").onclick = () => (done ? modal.close() : apply(false));
  if (!done) $('[data-do="clearfacts"]').onclick = () => apply(true);
}
// Report bytes sent by the browser. Scanning starts only after the server accepts the batch.
function upload(form) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/submit");
    xhr.setRequestHeader("X-VDC-Token", token);
    xhr.responseType = "json";
    xhr.upload.onprogress = ({ lengthComputable, loaded, total }) => {
      if (!lengthComputable || !total) return;
      $("#sent").value = loaded / total;
      $("#transfer").textContent =
        loaded < total ? "正在上传 " + Math.floor((100 * loaded) / total) + "%" : "正在确认文件";
    };
    xhr.onerror = xhr.onabort = () => reject(new Error("上传中断，请检查网络后重新提交。"));
    xhr.onload = () => {
      if (xhr.status === 202 && xhr.response?.key) resolve(xhr.response);
      else reject(new Error(xhr.response?.error || "上传失败，请检查文件后重试。"));
    };
    xhr.send(form);
  });
}

async function handle(code, which) {
  switch (code) {
    case "refresh":
      await poll();
      break;
    case "choose":
      $("#picker").click();
      break;
    case "remove":
      files.splice(Number(which), 1);
      render();
      break;
    case "limits":
      requirements();
      break;
    case "submit": {
      if (!files.length) return;
      const data = new FormData();
      files.forEach((f) => data.append("files", f.raw));
      main.setAttribute("aria-busy", "true");
      main.innerHTML =
        '<section class="panel center" role="status"><h2 id="transfer">正在上传文件</h2><progress id="sent" aria-label="上传进度" max="1"></progress></section>';
      try {
        const next = await upload(data);
        key = next.key;
        sessionStorage.setItem("batch", key);
        files = [];
        stage = 2;
        document.body.dataset.screen = "process";
        $("#steps").innerHTML = steps(stage, false, false);
        main.innerHTML =
          '<section class="panel center" role="status"><span class="spinner"></span><h2>文件已提交</h2><p>正在获取扫描进度</p></section>';
        window.scrollTo(0, 0);
        await poll();
      } catch (err) {
        render();
        throw err;
      }
      break;
    }
    case "step":
      stage = Number(which);
      render();
      window.scrollTo(0, 0);
      break;
    case "reopen":
      dialog(
        "返回标签调整",
        '<p>将清除本批已生成的副本、标签清单和摘要，保留原件、扫描结果和标签调整。重新脱敏会生成新代号。已下载的文件不受影响。</p><div class="commands line">' +
          btn("取消", "cancel", "", "secondary") +
          btn("返回打标签", "retag", "", "primary") +
          "</div>",
      );
      break;
    case "retag":
      job = await request("reopen", { revision: job.revision });
      modal.close();
      stage = 3;
      filter = search = file = "";
      page = 0;
      render();
      window.scrollTo(0, 0);
      break;
    case "reset":
      dialog(
        "清空当前批次",
        `<p>将移除原件、所有标签调整和已生成的副本。已下载的文件不受影响。</p><div class="commands line">${btn("取消", "cancel", "", "secondary")}${btn("确认清空", "confirm", "", "primary")}</div>`,
      );
      break;
    case "cancel":
      modal.close();
      break;
    case "confirm":
      await request("batch", null, "DELETE");
      forget();
      render();
      window.scrollTo(0, 0);
      break;
    case "pending":
      page = 0;
      filter = "pending";
      file = search = "";
      render();
      edit(job.items.find((i) => i.unresolved).id);
      break;
    case "edit":
      edit(which);
      break;
    case "facts":
      conditions();
      break;
    case "mask":
      job = await request("mask", { revision: job.revision });
      stage = 4;
      render();
      window.scrollTo(0, 0);
      await poll();
      break;
    case "preview":
      await preview(job, Number(which), { dialog, request, notify, save });
      break;
    case "get": {
      const blob = await request("result/" + which, null, "GET", true);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = which;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      break;
    }
    case "prev":
    case "next":
      page += code === "prev" ? -1 : 1;
      drawTable();
      $(".filters").scrollIntoView({ block: "start" });
      break;
  }
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-do]");
  if (!b || locked || b.disabled || ["restore", "clearfacts"].includes(b.dataset.do)) return;
  locked = true;
  b.disabled = true;
  try {
    const [code, arg] = b.dataset.do.split(":");
    await handle(code, arg);
  } catch (err) {
    notify(err);
  } finally {
    locked = false;
    b.disabled = false;
  }
});
for (const kind of ["dragover", "drop"]) window.addEventListener(kind, (e) => e.preventDefault());
try {
  cfg = await request("options");
  if (key) await poll();
  else render();
} catch (err) {
  if (!key && cfg) render();
  else main.textContent = "服务连接中断，请刷新页面重试。";
  notify(err);
}
