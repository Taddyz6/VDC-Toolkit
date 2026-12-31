export const $ = (sel) => document.querySelector(sel);
export const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const icon = (name) => `<svg aria-hidden="true"><use href="#${name}"/></svg>`;
export const size = (n) =>
  n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
export const media = (f) => ["image", "video"].includes(f.kind);
export const btn = (text, act, ico = "", cls = "") =>
  `<button class="${cls}" data-do="${act}">${ico ? icon(ico) : ""}${text}</button>`;
export const opts = (values, selected) =>
  Object.entries(values)
    .map(
      ([key, name]) =>
        `<option value="${esc(key)}" ${key === String(selected) ? "selected" : ""}>${esc(name)}</option>`,
    )
    .join("");
export function action(row, code, cfg) {
  if (media(row)) return { clear: "清理附属信息", mask: "实色遮盖", expand: "扩大遮盖" }[code];
  return cfg.actions[code];
}
export const hint = (text, kind = "") =>
  `<div class="hint ${kind}">${icon("info")}<span>${text}</span></div>`;
const fileIcon = (f) => (["csv", "xlsx"].includes(f.type) ? "sheet" : media(f) ? f.kind : "text");
const badge = (f) => `<span class="file-icon ${fileIcon(f)}">${icon(fileIcon(f))}</span>`;
export const clear = () => btn("清空本批", "reset", "trash", "quiet discard");
const order = (i) => String(i).padStart(2, "0");
export const fileTitle = (f) => `文件 ${order(f.file)} · ${f.type.toUpperCase()}`;
export function steps(stage, finished, canReview) {
  return ["提交", "扫描", "打标签", "脱敏"]
    .map((title, i) => {
      const n = i + 1;
      const past = n < stage || finished;
      const canClick = canReview && n > 1 && n !== stage && (finished || n < 4);
      return `<button class="step ${past ? "past" : ""}" data-do="step:${n}" ${n === stage ? 'aria-current="step"' : ""} ${canClick ? "" : "disabled"}>
        <span class="symbol" aria-hidden="true">${past ? icon("check") : n}</span>${title}</button>`;
    })
    .join('<span class="rail" aria-hidden="true"></span>');
}

function formats(cfg) {
  return Object.keys(cfg.limits).filter((ext) => {
    if (ext === "xlsx") return cfg.xlsx;
    if (["jpg", "jpeg", "png", "mp4"].includes(ext)) return cfg.media;
    return true;
  });
}

export function submit(cfg, files) {
  const types = formats(cfg);
  const input = `<input type="file" hidden multiple id="picker" aria-label="上传文件" accept="${types.map((k) => "." + k).join(",")}"/>`;
  const total = files.reduce((n, f) => n + f.size, 0);
  const limits = `<div class="limits">每批最多 12 个文件，合计不超过 512 MB${btn("文件要求", "limits", "info", "quiet")}</div>`;
  if (!files.length) {
    const names = types
      .filter((k) => k !== "jpeg")
      .map((k) => k.toUpperCase())
      .join("、");
    return `<section aria-label="提交文件" class="upload">
    ${input}
    <div class="panel landing">
      <button id="drop" data-do="choose" aria-label="选择文件" aria-describedby="formats">
        <svg class="upload-art" aria-hidden="true" viewBox="0 0 140 108"><use href="#upload-art"/></svg>
        <strong>将文件拖放至此</strong>
        <span id="formats">支持 ${names}</span>
        <span class="primary pick">${icon("plus")}选择文件</span>
      </button>
    </div>
    ${limits}
    </section>`;
  }
  const list = files
    .map(
      (f, i) => `<li>${badge(f)}
    <span class="filename" title="${esc(f.name)}"><bdi>${esc(f.name)}</bdi></span><small>${size(f.size)}</small>
    <button data-do="remove:${i}" aria-label="移除文件 ${i + 1}" class="remove" title="移除">${icon("close")}</button></li>`,
    )
    .join("");
  return `<section aria-label="提交文件" class="upload">${input}
    <div id="drop" class="panel queue">
      <div class="line"><h2>已选文件 <small>${files.length} / 12</small></h2>
        ${files.length < 12 ? btn("添加文件", "choose", "plus", "secondary") : ""}
      </div>
      <ul class="picked">${list}</ul>
      <div class="controls line"><span>已选 ${files.length} 个文件，共 ${size(total)}</span>
        <button class="primary" data-do="submit">提交并扫描 ${icon("next")}</button></div>
    </div>
    ${limits}
  </section>`;
}

export function status(job) {
  const mask = job.stage === "masking";
  const f = job.files[job.progress.file - 1];
  const failed = job.stage === "failed";
  const tagging = job.stage === "tagging";
  const title = failed
    ? "扫描未完成"
    : mask
      ? "正在脱敏"
      : tagging
        ? "正在匹配标签和策略"
        : "正在扫描文件";
  let note = mask ? "生成并检查脱敏副本" : "扫描完成后将自动显示标签与策略";
  if (tagging) note = "正在核对类别和分级依据";
  else if (f?.kind === "video" && job.progress.frames) {
    const frames = job.progress.frames;
    note = mask && frames > f.rows ? `正在检查第 ${frames - f.rows} 帧` : `已处理 ${frames} 帧`;
  }
  return `<section class="panel center" role="status">
    ${failed ? icon("info") : '<span class="spinner"></span>'}
    <h2>${title}</h2>
    <p>${failed ? esc(job.error) : !f || tagging ? note : `第 ${f.file} / ${job.files.length} 个文件 · ${f.type.toUpperCase()}<br>${note}`}</p>
    ${btn(failed ? "重新提交" : "取消处理", "reset", "", "secondary")}
  </section>`;
}
export function scanView(job) {
  return `<section class="panel"><div class="line"><h2>扫描结果</h2>${clear()}</div><p>这里保留首次扫描的结果。修改标签后，原始记录仍可查看。</p>
 ${job.files
   .map(
     (
       f,
     ) => `<details ${f.file === 1 ? "open" : ""}><summary>${fileTitle(f)}　${f.rows} ${media(f) ? "帧" : "行或记录"} · ${f.items} 项</summary>
 ${job.items
   .filter((i) => i.file === f.file)
   .map(
     (i) =>
       `<div class="evidence"><b>${esc(i.name)}</b><small>${i.count} 处</small><span>${esc(i.reason)}</span></div>`,
   )
   .join("")}</details>`,
   )
   .join("")}
 <div class="controls line"><span>已按识别结果匹配标签和策略</span>${btn("查看标签", "step:3", "tag", "primary")}</div></section>`;
}
export function tagView(job, cfg) {
  const r = job.report,
    done = job.stage === "done",
    m = job.items[0].metrics;
  const mediaFiles = job.files.filter(media);
  const pending = job.items.filter((i) => i.unresolved).length;
  const edited = job.items.filter((i) => i.edited).length;
  return `<section class="panel tags"><div class="line"><h2>${done ? "已采用的标签" : "核对标签与策略"}</h2>
 <div class="line actions">${btn("扫描结果", "step:2", "scan", "quiet")}${clear()}</div></div>
 ${job.error ? hint(esc(job.error), "amber") : ""}
 <div class="stats"><span><b>${job.files.length}</b> 个文件</span>
 ${m.vin_count ? `<span><b>${m.vin_count}</b> 个不同 VIN</span>` : ""}
 <span><b>${job.items.length}</b> 个处理项</span>${edited ? `<span>已调整 <b>${edited}</b> 项</span>` : ""}
 ${pending ? `<span class="warn">需确认 <b>${pending}</b></span>` : ""}</div>
 <div class="scope"><div><div class="risk"><strong>${cfg.scenes[r.scene]}</strong><span class="pill ${r.classification === "重要数据候选" ? "red" : r.missing.length ? "gold" : ""}">${esc(r.classification)}</span></div>
 <p>${esc(r.summary)}${
   r.missing.length
     ? "<br>待核实 · " +
       r.questions
         .filter((q) => r.missing.includes(q.key))
         .slice(0, 3)
         .map((q) => esc(q.label))
         .join("、") +
       (r.missing.length > 3 ? " 等" : "")
     : ""
 }</p></div>${btn(done ? "查看依据" : r.missing.length ? "补充条件（" + r.missing.length + "）" : "场景与条件", "facts", "edit", "secondary")}</div>
 ${mediaFiles.length ? `<div class="films">${mediaFiles.map((f) => btn(fileTitle(f) + (done ? " · 查看副本" : " · 核对与补遮"), "preview:" + f.file, "eye", "secondary")).join("")}</div>` : ""}
 <div class="line filters">
 <label class="search">${icon("search-icon")}<input type="search" id="search" aria-label="查找标签" placeholder="搜索位置、标签或属性" /></label>
 <select id="file" aria-label="按文件筛选"><option value="">全部文件</option>${job.files.map((f) => `<option value="${f.file}">${fileTitle(f)}</option>`).join("")}</select>
 <select id="filter" aria-label="按状态筛选"><option value="">全部状态</option><option value="pending">需确认</option><option value="edited">已调整</option><option value="protected">执行保护</option></select>
 </div>
 <div class="tablebox"><table><thead><tr><th>文件与位置</th><th>分类标签</th><th>属性与分级</th><th>保护级别</th><th>脱敏策略</th><th>操作</th></tr></thead><tbody id="rows"></tbody></table></div>
 <div class="pages line" id="pages"></div>
 <div class="controls line sticky"><span class="${pending ? "" : "guidance"}">${done ? "已生成脱敏副本" : pending ? `有 ${pending} 项无法自动判定，请确认类别或指定保护方式。` : "可按当前建议脱敏，或逐项修改。"} </span>
 ${done ? btn("返回结果", "step:4", "next", "primary") : pending ? btn("处理待确认项", "pending", "edit", "primary") : btn("开始脱敏", "mask", "safe", "primary")}</div></section>`;
}

export function tableRow(i, cfg, done) {
  const visual = media(i);
  const label = i.unresolved ? "需确认" : cfg.labels[i.label];
  return `<tr class="${i.unresolved ? "pending" : ""}">
 <td><small>文件 ${order(i.file)} ${i.edited ? " · 已调整" : ""}</small>${esc(i.name)}</td>
 <td><b>${label}</b><small>${i.category} · ${i.count} ${visual && i.label !== "media" ? "框" : "处"}</small></td>
 <td>${i.attribute}<small>${i.classification}</small></td>
 <td><span class="pill ${i.grade}">${cfg.grades[i.grade]}</span></td>
 <td>${i.unresolved ? "待指定" : action(i, i.action, cfg)}${i.boxes?.length ? `<small>补遮 ${i.boxes.length} 处</small>` : ""}</td>
 <td>${btn(done ? "详情" : i.unresolved ? "确认" : "修改", "edit:" + i.id, "", "link")}</td></tr>`;
}
export function results(job) {
  return `<section class="panel results">
 <div class="line"><div class="line success"><div class="symbol">${icon("check")}</div><div><h2>脱敏完成</h2>
 <p>${job.files.length} 个副本 · ${job.items.length} 个处理项${job.result.edited ? ` · 已调整 ${job.result.edited} 项` : ""}</p></div></div><div class="actions line">${btn("查看标签", "step:3", "tag", "quiet")}${btn("调整后重新脱敏", "reopen", "back", "quiet")}</div></div>
 <div class="stats">${Object.entries(job.result.counts)
   .map(([k, n]) => `<span>${k} <b>${n}</b></span>`)
   .join("")}</div>
 <h3>脱敏副本</h3>
 ${job.files
   .map(
     (
       f,
     ) => `<div class="line artifact">${badge(f)}<div><b>${fileTitle(f)}</b><small>${f.output} · ${size(f.size)}</small></div>
 <div class="line actions">${btn("预览", "preview:" + f.file, "eye", "quiet")}${btn("下载", "get:" + f.output, "down", "primary")}</div></div>`,
   )
   .join("")}
 <div class="downloads">${btn("标签清单 · CSV", "get:tags.csv", "down", "quiet")}${btn("结果摘要 · Markdown", "get:summary.md", "down", "quiet")}</div>
 ${hint(esc(job.report.classification) + " · " + esc(job.report.summary) + "<br>" + esc(job.result.notes.join("")), job.report.missing.length || job.report.classification === "重要数据候选" ? "amber" : "")}
 <div class="controls line"><small>批次空闲 45 分钟后自动清除，请及时下载。</small>${btn("清空并开始新一批", "reset", "back", "secondary")}</div>
 </section>`;
}
