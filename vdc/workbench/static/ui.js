// Render uploaded and returned data exclusively as text nodes.
const token = document.querySelector('meta[name="vdc-token"]').content;
export const $ = (id) => document.getElementById(id);
export const kinds = { service: "售后工单", image: "路测图片", video: "路测视频" };
export const names = {
  vehicles: "车辆表",
  orders: "工单表",
  faults: "故障表",
  vin: "车辆识别代号",
  vehicle_id: "内部车辆编号",
  phone: "电话",
  email: "邮箱",
  plate: "车牌",
  address: "地址",
  owner_name: "姓名",
  id_card: "身份证号",
  order_id: "工单号",
  fault_id: "故障编号",
  model: "车型",
  version: "软件版本",
  fault_code: "故障码",
  elapsed_seconds: "相对秒数",
  note: "备注",
  vehicle_alias: "车辆代号",
  order_alias: "工单代号",
  fault_alias: "故障代号",
  front_image: "前视画面",
  front_video: "前视视频",
  relative_time: "相对时间",
  image: "图片",
  video: "视频",
  audio: "音频",
  subtitle: "字幕",
  data: "数据流",
  attachment: "附件",
  other: "其他",
  face: "人脸",
  text: "文字",
  map: "一致假名化",
  resolve: "关联匹配",
  remove: "删除",
  redact: "敏感片段替换",
  retain: "原样保留",
  generalize: "泛化至次版本",
  suppress_rare: "按车辆数抑制低频车型",
  suppress: "低频车型置空",
  review: "人工确认",
  no_match: "未命中",
  exclude: "不纳入",
};
export const label = (key) => names[key] || key || "待确认";
export const status = {
  SCALE_REVIEW: ["待复核", "amber", 0],
  SCALE_MATERIAL: ["待补件", "amber", 0],
  SCALE_READY: ["待复审", "blue", 0],
  SCALE_CLOSED: ["已处理", "green", 0],
  SCALE_ENDED: ["已结束", "gray", 0],
  PREFLIGHT: ["预检中", "busy", 0],
  SCOPE: ["待确认范围", "blue", 1],
  BLOCKED: ["预检待修正", "amber", 0],
  QUEUED: ["排队中", "busy", 2],
  RUNNING: ["脱敏中", "busy", 2],
  CANCELLING: ["停止中", "busy", 2],
  BUSINESS: ["待业务复核", "blue", 3],
  COMPLIANCE: ["待合规复核", "blue", 4],
  HOLD: ["待核查", "amber", 3],
  RETURNED: ["已退回", "amber", 1],
  REVIEWED: ["待归档", "blue", 5],
  ARCHIVED: ["已归档", "green", 5],
  FAILED: ["处理失败", "red", 2],
  INVALID: ["核验异常", "red", 2],
  INTERRUPTED: ["已中断", "amber", 2],
  CANCELLED: ["已取消", "gray", 2],
};
export const active = (item) => status[item.state][1] === "busy";
export const idLabel = (item) => item.id.slice(4).toUpperCase();
export const title = (m) =>
  m.kind === "scale"
    ? m.label
    : { service: "车机重启复现", image: "路测图片脱敏", video: "路测视频脱敏" }[m.kind];
export const stepTitles = ["申请预检", "范围确认", "脱敏处理", "业务复核", "合规复核", "内部归档"];
export const reasons = {
  scope: "保留范围过宽或用途不符",
  data: "数据不完整或关联错误",
  residual: "仍有疑似敏感残留",
  overmask: "误遮或过度处理",
  utility: "结果无法满足复现要求",
  evidence: "缺少证明材料",
  authority: "处理权限待核对",
};
export const cues = {
  possible_residual: "疑似残留",
  gap: "断检提示",
  assisted_gap: "跨帧补框",
  count_drop: "检出数下降",
  plate_edge_review: "车牌贴边",
  repeated_pattern: "重复图案",
  no_mask: "无自动遮盖",
  oversized_proposal: "异常大框",
};
export function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const x of children.flat())
    if (x !== null && x !== undefined)
      node.append(x instanceof Node ? x : document.createTextNode(String(x)));
  return node;
}
export function icon(name) {
  const ns = "http://www.w3.org/2000/svg",
    svg = document.createElementNS(ns, "svg"),
    use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
export function button(text, callback, cls = "", symbol = null) {
  const b = el("button", cls, symbol ? icon(symbol) : null, text);
  b.type = "button";
  b.addEventListener("click", async () => {
    if (b.disabled || b.dataset.working) return;
    b.dataset.working = "true";
    b.setAttribute("aria-busy", "true");
    try {
      await callback(b);
    } catch (e) {
      toast(e.message, true);
    } finally {
      delete b.dataset.working;
      b.removeAttribute("aria-busy");
    }
  });
  return b;
}
export function input(placeholder = "", value = "", type = "text") {
  const i = el("input");
  i.type = type;
  i.placeholder = placeholder;
  i.value = value;
  i.autocomplete = "off";
  return i;
}
export function commentBox(label, hint) {
  const box = el("textarea", "case-comment");
  box.maxLength = 600;
  box.rows = 3;
  box.placeholder = hint;
  box.autocomplete = "off";
  return { field: field(label, box), read: () => box.value.trim().replace(/[\r\n]+/g, " ") };
}

export function materialBox(label, hint) {
  const comment = commentBox(label, hint);
  const file = input("", "", "file");
  file.className = "case-file";
  file.accept = ".txt,.csv,.md";
  const content = el(
    "div",
    "stack",
    comment.field,
    field("文本附件（可选）", file),
    el(
      "p",
      "note",
      "请填写说明或添加一份已脱敏的 UTF-8 纯文本材料。支持 TXT、CSV、MD，最多 32 KiB。仅保存文本和摘要，不保留文件名。",
    ),
  );
  async function read() {
    const data = {};
    if (comment.read()) data.comment = comment.read();
    if (file.files.length) {
      const chosen = file.files[0],
        type = chosen.name.split(".").pop().toLowerCase();
      if (!/\.(txt|md|csv)$/i.test(chosen.name) || !chosen.size || chosen.size > 32768)
        throw Error("请提供 32 KiB 以内的非空 TXT、CSV 或 MD 文件。");
      const contents = await chosen.arrayBuffer();
      try {
        data.file = { type, text: new TextDecoder("utf-8", { fatal: true }).decode(contents) };
      } catch {
        throw Error("请将文本材料另存为 UTF-8 编码。");
      }
    }
    if (!data.comment && !data.file) throw Error("请填写说明或添加文本附件。");
    return data;
  }
  return { content, read };
}

export function textAttachment(f) {
  return f
    ? el(
        "details",
        "case-attachment",
        el("summary", "", "查看附件 · " + f.type.toUpperCase() + " · " + f.bytes + " 字节"),
        el("pre", "", f.text),
        el("p", "note", "SHA-256 · " + f.sha256),
      )
    : null;
}

export function field(title, node, cls = "") {
  return el("label", "field " + cls, el("span", "fieldname", title), node);
}
export function select(options, value) {
  const s = el("select");
  for (const [k, name] of Object.entries(options)) s.add(new Option(name, k));
  if (value != null) s.value = value;
  return s;
}
export function tick(text, on = false) {
  const i = input("", "", "checkbox");
  i.checked = on;
  return { i, box: el("label", "tick", i, el("span", "", text)) };
}
export function notice(head, body, type = "blue", extra = null) {
  return el(
    "div",
    "notice " + type,
    icon(type === "green" ? "check" : "info"),
    el("div", "grow", el("strong", "", head), body ? el("p", "", body) : null),
    extra,
  );
}
export function badge(m) {
  const [caption, type] = status[m.state];
  return el("span", "badge " + type, caption);
}
export function table(headers, rows, cls = "") {
  const t = el(
    "table",
    cls,
    el(
      "thead",
      "",
      el(
        "tr",
        "",
        headers.map((h) => {
          const heading = el("th", "", h);
          heading.scope = "col";
          return heading;
        }),
      ),
    ),
    el(
      "tbody",
      "",
      rows.map((r) =>
        el(
          "tr",
          "",
          r.map((x, i) => {
            const cell = el("td", "", x ?? "—");
            cell.dataset.column = headers[i];
            return cell;
          }),
        ),
      ),
    ),
  );
  const host = el("div", "scroll", t);
  host.tabIndex = 0;
  return host;
}
// The queue, annual measurement window and evidence log share the same calendar day.
const beijing = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hourCycle: "h23",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
export function fmt(date, full = false) {
  const parts = Object.fromEntries(beijing.formatToParts(new Date(date)).map((p) => [p.type, p.value]));
  const short = parts.month + "-" + parts.day + " " + parts.hour + ":" + parts.minute;
  return full ? parts.year + "-" + short + ":" + parts.second : short;
}
export function steps(index, archived = false, warn = false) {
  return el(
    "ol",
    "steps",
    stepTitles.map((t, i) => {
      const done = archived || index > i;
      const li = el(
        "li",
        done ? "done" : i === index ? (warn ? "current warn" : "current") : "",
        el("span", "stepno", done ? icon("check") : i + 1),
        el("span", "", t),
      );
      if (index === i) li.setAttribute("aria-current", "step");
      return li;
    }),
  );
}
export function errorText(e) {
  return e instanceof TypeError ? "暂时无法连接本机服务，请检查启动窗口后再刷新。" : e.message;
}
let timer;
export function toast(text, error = false) {
  const node = $("toast");
  clearTimeout(timer);
  node.textContent = text;
  node.className = error ? "bad" : "";
  node.hidden = false;
  timer = setTimeout(() => (node.hidden = true), error ? 6000 : 3000);
}
const sessionKey = "vdc.local.session";
export const signedIn = () => Boolean(sessionStorage.getItem(sessionKey));
export function signOut() {
  sessionStorage.removeItem(sessionKey);
  $("workspace").hidden = $("controls").hidden = $("menu").hidden = true;
  $("nav-drawer").close();
  $("modal").close();
  location.replace("/");
}
export async function signIn(code) {
  sessionStorage.removeItem(sessionKey);
  const info = await request("login", { code });
  sessionStorage.setItem(sessionKey, info.session);
}
function headers() {
  const session = sessionStorage.getItem(sessionKey);
  const result = { "X-VDC-Token": token };
  if (session) result["X-VDC-Session"] = session;
  return result;
}
function checkSession(status, message) {
  if (signedIn() && (status === 401 || (status === 403 && message?.includes("本地会话已变化")))) signOut();
}
export async function request(path, body, binary = false) {
  const opts = { headers: headers(), cache: "no-store", credentials: "omit", redirect: "error" };
  if (body) {
    opts.method = "POST";
    if (body instanceof FormData) opts.body = body;
    else {
      opts.body = JSON.stringify(body);
      opts.headers["Content-Type"] = "application/json";
    }
  }
  const res = await fetch("/api/" + path, opts);
  if (!res.ok) {
    const err = new Error((await res.json()).error || "请求未完成");
    err.status = res.status;
    checkSession(res.status, err.message);
    throw err;
  }
  return binary ? res.blob() : res.json();
}
export function upload(data, progress, fieldsOnly = false) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", fieldsOnly ? "/api/fields" : "/api/tasks");
    for (const [k, v] of Object.entries(headers())) xhr.setRequestHeader(k, v);
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(e.loaded / e.total);
    };
    xhr.onload = () => {
      checkSession(xhr.status, xhr.response?.error);
      xhr.status === (fieldsOnly ? 200 : 202) || (xhr.status === 200 && xhr.response?.field_review?.proposal)
        ? resolve(xhr.response)
        : reject(Error(xhr.response?.error || "提交失败，请检查上传大小和文件格式。"));
    };
    xhr.onerror = () => reject(Error("上传中断，请检查本机服务。"));
    xhr.send(data);
  });
}
export function localReportCheck(records, label, match, miss) {
  const choose = input("", "", "file"),
    result = el("span", "note", "文件仅在本页核对，不上传。");
  choose.hidden = true;
  choose.accept = ".md";
  result.setAttribute("role", "status");
  const pick = button(label, () => choose.click(), "outline", "file");
  choose.onchange = async () => {
    const file = choose.files[0];
    choose.value = "";
    if (!file) return;
    result.className = "note";
    if (!file.size || file.size > 8 * 1024 * 1024 || !file.name.toLowerCase().endsWith(".md")) {
      result.textContent = "请选择不超过 8 MiB 的 Markdown 报告。";
      return;
    }
    pick.disabled = true;
    result.textContent = "正在本机核对…";
    try {
      const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      const digest = Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
      const matched = records.find((r) => r.sha256 === digest);
      result.classList.add(matched ? "matched" : "unmatched");
      result.textContent = matched ? "摘要匹配 · " + match(matched) : miss;
    } catch {
      result.textContent = "无法读取或计算文件摘要，可手动比对报告的 SHA-256。";
    } finally {
      pick.disabled = false;
    }
  };
  return el("div", "row verify-report", choose, pick, result);
}

export function downloadMarkdown(report) {
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([report.markdown], { type: "text/markdown;charset=utf-8" }));
  a.download = report.filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

export function confirmScaleReport(description, generate, after) {
  modal(
    "导出预警复核报告",
    el(
      "div",
      "stack",
      notice("仅限内部审计", description, "blue"),
      el(
        "p",
        "",
        "报告包含触发依据、补件次数、处置结论和统计时点对比。可核对的任务按本预警内的批次代号列出统计依据、去重明细和变化影响。",
      ),
      el("p", "note", "明细按导出时的单笔权限核对。不含意见原文、附件、经办账号、任务编号或原始标识。"),
      el(
        "p",
        "note",
        "生成操作将记入预警单。下载的文件须单独保管，后续变更或权限调整不会更新或收回已下载的副本。",
      ),
    ),
    "下载 Markdown",
    async () => {
      const result = await generate();
      if (!result) return;
      downloadMarkdown(result);
      toast("已生成 " + result.receipt.count + " 张预警单的复核报告，请查看浏览器下载记录。");
      if (after) await after();
    },
  );
}

export function modal(title, body, submit = null, action = null, danger = false) {
  const dialog = $("modal"),
    buttons = $("dialog-actions"),
    msg = $("dialog-error");
  $("dialog-title").textContent = title;
  $("dialog-body").replaceChildren(body);
  msg.hidden = true;
  const close = () => dialog.close(),
    cancel = button(submit ? "取消" : "知道了", close, submit ? "outline" : "primary");
  buttons.replaceChildren(cancel);
  if (submit) {
    const act = button(
      submit,
      async () => {
        msg.hidden = true;
        dialog.dataset.working = "true";
        cancel.disabled = $("close").disabled = true;
        try {
          await action();
          close();
        } catch (e) {
          msg.textContent = errorText(e);
          msg.hidden = false;
        } finally {
          delete dialog.dataset.working;
          cancel.disabled = $("close").disabled = false;
        }
      },
      danger ? "danger" : "primary",
    );
    buttons.append(act);
  }
  dialog.oncancel = (e) => {
    if (dialog.dataset.working) e.preventDefault();
  };
  dialog.onclose = () => {
    $("dialog-body").replaceChildren();
    buttons.replaceChildren();
  };
  $("close").onclick = close;
  dialog.showModal();
}
