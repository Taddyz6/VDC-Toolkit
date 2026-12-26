import {
  $,
  active,
  badge,
  button,
  el,
  errorText,
  fmt,
  icon,
  idLabel,
  kinds,
  modal,
  notice,
  request,
  signIn,
  signOut,
  signedIn,
  status,
  title,
  toast,
} from "./ui.js";
import { alertController } from "./alerts.js";
import { intake } from "./intake.js";
import { gradingPage } from "./grading.js";
import { workflow, progress } from "./workflow.js";

let list = [],
  filter = "mine",
  selection = null,
  task = null,
  mode = "create",
  epoch = 0,
  refresh = 0,
  loading = null,
  busy = false;
const ctx = { status: null, open, create, view, act, load };
const isApplicant = () => ctx.status?.me.role === "applicant";
function sidebar() {
  const groups = {
    mine: "我的待办",
    ...(isApplicant() ? { tracking: "进行中" } : { handled: "我已办" }),
    all: "全部",
  };
  $("count").textContent = list.length + " 项";
  const search = $("search").value.toLowerCase().trim();
  const filtered = list.filter((m) =>
    [m.id, m.actor, m.handler, m.step, title(m), kinds[m.kind], status[m.state][0]]
      .join(" ")
      .toLowerCase()
      .includes(search),
  );
  const subset = (k) =>
    filtered.filter((m) => k === "all" || (k === "tracking" ? active(m) || (!m.mine && !!m.handler) : m[k]));
  $("filters").replaceChildren(
    ...Object.keys(groups).map((k) => {
      const b = button(
        groups[k] + " " + subset(k).length,
        () => {
          filter = k;
          sidebar();
          const matches = subset(k);
          if (mode !== "create" && matches.length && !matches.some((m) => m.id === selection))
            open(matches[0].id);
        },
        filter === k ? "selected" : "",
      );
      b.setAttribute("aria-pressed", String(filter === k));
      return b;
    }),
  );
  const nodes = subset(filter).map((m) => {
    const b = button("", () => open(m.id), "task" + (selection === m.id ? " selected" : ""));
    b.setAttribute("aria-pressed", String(selection === m.id));
    const line = el("div", "between", el("strong", "", title(m)), badge(m));
    b.append(
      el("span", "tile " + m.kind, icon(m.kind)),
      el(
        "div",
        "grow",
        line,
        m.step
          ? el(
              "div",
              m.mine ? "turn mine" : "turn",
              m.mine ? "待我办理 · " + m.step : [m.handler, m.step].filter(Boolean).join(" · "),
            )
          : null,
        el(
          "div",
          "between muted meta2",
          el("span", "", idLabel(m) + " · V" + m.generation),
          el("time", "", fmt(m.updated)),
        ),
      ),
    );
    return b;
  });
  const area = $("tasks"),
    top = area.scrollTop;
  if (!nodes.length) {
    const clear = filter === "mine" && !search;
    nodes.push(
      el(
        "div",
        "empty",
        icon(clear ? "check" : "list"),
        clear ? "暂无我的待办" : "没有匹配的任务",
        el(
          "p",
          "",
          clear
            ? isApplicant()
              ? "退回、补证和归档会出现在这里"
              : "轮到你办理时，任务会自动显示"
            : "可切换筛选或清空搜索",
        ),
        clear && list.length
          ? button(
              "查看全部相关任务",
              () => {
                filter = "all";
                sidebar();
              },
              "link",
            )
          : null,
      ),
    );
  }
  area.replaceChildren(...nodes);
  area.scrollTop = top;
  $("examples").hidden = !isApplicant() || (list.length > 0 && mode !== "create");
  $("subheading").textContent =
    ctx.status.me.label +
    "工作台 · " +
    list.filter((m) => m.mine).length +
    " 项待办 · " +
    list.filter(active).length +
    " 项处理中";
}
function waiting() {
  ++epoch;
  selection = task = null;
  mode = "waiting";
  const biz = ctx.status.me.role === "business";
  sidebar();
  $("desk").replaceChildren(
    el(
      "div",
      "waiting",
      el("span", "waiting-mark", icon("list")),
      el("h2", "", "暂无待办任务"),
      el(
        "p",
        "muted",
        biz
          ? "预检通过后，分配给你的申请会自动出现在这里。"
          : "指定你复核的任务，在业务通过后会自动出现在这里。",
      ),
      el(
        "div",
        "duties",
        ...(biz
          ? [
              ["01", "确认范围", "检查使用目的、数据范围和必要性。"],
              ["02", "复核副本", "查看处理结果，检查业务可用性。"],
              ["03", "提交意见", "通过后转合规复核，或退回申请人。"],
            ]
          : [
              ["01", "核查依据", "核对申报范围和实际处理记录。"],
              ["02", "检查残留", "查看脱敏副本，必要时对照原件。"],
              ["03", "提交意见", "通过后由申请人归档，或退回整改。"],
            ]
        ).map(([n, h, d]) => el("section", "", el("span", "", n), el("h3", "", h), el("p", "muted", d))),
      ),
      button("刷新待办", () => load(true), "outline", "refresh"),
    ),
  );
}
async function home() {
  const first = list.find((m) => m.mine);
  if (first) return open(first.id);
  if (isApplicant()) {
    if (!list.length) return create();
    filter = "all";
    return open(list[0].id);
  }
  waiting();
}
function sampleCards() {
  if (ctx.status.enterprise) {
    $("sample-cards").replaceChildren(
      ...["第一批", "第二批"].map((name, i) =>
        button(
          "合成工单 · " + name,
          () => create("service", i ? "orders-b" : "orders-a"),
          "sample-card",
          "service",
        ),
      ),
    );
    return;
  }
  const details = {
    service: "车机重启 · 3 条工单",
    image: "人脸与车牌 · 1 张图片",
    video: "连续帧遮盖 · 12 帧视频",
  };
  $("sample-cards").replaceChildren(
    ...Object.keys(kinds)
      .filter((k) => k === "service" || ctx.status.examples)
      .map((k) => {
        const b = button("", () => create(k, true), "sample-card");
        b.replaceChildren(
          el("span", "tile " + k, icon(k)),
          el("span", "grow", el("strong", "", kinds[k]), el("span", "muted", details[k])),
          icon("right"),
        );
        return b;
      }),
  );
}
function move() {
  if (matchMedia("(max-width: 900px)").matches || $("desk").getBoundingClientRect().top < 0)
    $("desk").scrollIntoView({ block: "start" });
}
async function create(kind = "service", demo = false, parent = null) {
  if (!isApplicant()) return;
  ++epoch;
  selection = task = null;
  mode = "create";
  sidebar();
  await intake(ctx, kind, demo, parent);
  move();
}
async function open(id, created = false, tab = null) {
  const stamp = ++epoch;
  selection = id;
  mode = "task";
  task = null;
  if (created) {
    filter = "all";
    $("search").value = "";
    $("tasks").scrollTop = 0;
  }
  sidebar();
  $("desk").replaceChildren(el("div", "loading", "正在核对本机任务…"));
  try {
    const { tasks, current } = await request("tasks?current=" + encodeURIComponent(id));
    if (stamp !== epoch) return;
    list = tasks;
    sidebar();
    if (!current) {
      await home();
      toast("任务已清理或已转入新一轮审批。");
      return;
    }
    view(current, tab);
    move();
  } catch (e) {
    if (stamp !== epoch) return;
    $("desk").replaceChildren(
      notice(
        "无法打开任务",
        errorText(e),
        "red",
        button(
          "刷新列表",
          async () => {
            await load(true);
            if (stamp === epoch) await home();
          },
          "outline",
        ),
      ),
    );
  }
}
function view(t, tab = null) {
  if (!t || selection !== t.id) return;
  task = t;
  workflow(t, ctx, tab);
  alerts.attach(t);
}
async function act(m, action, data) {
  const stamp = epoch;
  if (busy && action !== "preview") throw Error("上一项操作仍在提交。");
  if (action !== "preview") busy = true;
  try {
    const result = await request("tasks/" + m.id + "/" + action, {
      seq: m.seq,
      revision: m.revision,
      ...data,
    });
    if (action === "preview") return result;
    if (stamp !== epoch) return;
    if (action === "report") return result;
    if (result.deleted) {
      await create();
      toast("已清理该任务的本地文件和记录。");
    } else {
      view(result);
      move();
    }
    await load(true);
  } catch (e) {
    if (e.status === 409 && stamp === epoch && action !== "preview") {
      const { current } = await request("tasks?current=" + encodeURIComponent(m.id));
      if (
        stamp === epoch &&
        current &&
        (current.seq !== m.seq || current.history?.token !== m.history?.token)
      )
        view(current);
    }
    throw e;
  } finally {
    if (action !== "preview") busy = false;
  }
}
function online(ok, msg) {
  $("live").textContent = ok ? "本机运行" : "连接中断";
  $("live").classList.toggle("off", !ok);
  $("connection").hidden = ok;
  $("connection").textContent = msg || "";
  $("new").disabled = !ok;
  $("grade").disabled = !ok;
}
async function load(force = false) {
  if (loading && !force) return loading;
  const ticket = ++refresh,
    stamp = epoch;
  const run = async () => {
    try {
      if (!ctx.status) {
        const status = await request("status");
        if (status.rules) ctx.catalog = await request("grading");
        ctx.status = status;
        $("version").textContent = "VDC Toolkit " + ctx.status.version + " · 本地 CPU";
        const me = ctx.status.me;
        $("identity").textContent = me.label + " · " + me.id;
        $("identity").dataset.role = me.role;
        for (const k of ["identity", "help", "logout", "workspace"]) $(k).hidden = false;
        $("new").hidden = !isApplicant();
        $("signin").hidden = true;
        if (isApplicant()) sampleCards();
        if (status.alerts) alerts.start();
      }
      const watching = selection && !busy && task;
      const query = watching
        ? "?current=" + encodeURIComponent(selection) + "&after=" + (force ? 0 : task.seq)
        : "";
      const { tasks: updated, current } = await request("tasks" + query);
      if (ticket !== refresh || stamp !== epoch) return;
      online(true);
      if (force || JSON.stringify(updated) !== JSON.stringify(list) || !$("filters").childElementCount) {
        list = updated;
        sidebar();
      }
      if (!$("desk").dataset.ready) {
        $("desk").dataset.ready = "true";
        await home();
        return;
      }
      if (mode === "waiting" && list.some((m) => m.mine) && filter === "mine") {
        await home();
        return;
      }
      if (watching && selection && !busy && task) {
        const m = list.find((x) => x.id === selection);
        if (!m) {
          if ($("modal").open && !$("modal").dataset.working) $("modal").close();
          await home();
          toast("任务已清理或已转入新一轮审批。");
          return;
        }
        if (current && current.id === selection && current.seq >= task.seq) {
          if ($("modal").open && !$("modal").dataset.working) $("modal").close();
          view(current);
        } else if (m.seq === task.seq && active(m)) progress(m);
      }
    } catch (e) {
      if (ticket === refresh && stamp === epoch) online(false, errorText(e) + "  请刷新页面重连。");
    }
  };
  loading = run();
  try {
    await loading;
  } finally {
    if (ticket === refresh) loading = null;
  }
}
function help() {
  modal(
    "使用本机工作台",
    el(
      "div",
      "help",
      notice(
        "仅在本机使用",
        "原件、受限映射和复核记录保存在本地。本机登录码对应固定角色，操作记录绑定当前账号。请勿共享登录码。",
      ),
      el("h3", "", "1  提交与核对范围"),
      el(
        "p",
        "",
        "上传获授权的工单、图片或视频。系统会自动分类，工单车辆键有歧义时按提示核实。影像须确认采集场景。指定两名复核人后提交，业务复核人先确认用途和范围。",
      ),
      el("h3", "", "2  数据分级与补证"),
      el(
        "p",
        "",
        "本机有 OPA 时默认启用分级。原件和副本分别核对，命中或缺证会暂停审批。申请人在复核摘要补充未决事实。有权限的申请人可在核对同一范围的历史批次后，选择已覆盖完整口径的统计值。",
      ),
      el(
        "p",
        "",
        ctx.status?.alerts
          ? "在“规模预警”按授权范围和场景核对累计规模。演练批次单独查看。内部管理线与规则规模条件分别提示，不会自动改变任务结论。查看合计不授予单笔任务审批权限。"
          : "可在新建工单的“跨批统计”中依次载入两批合成样例。业务确认范围并完成处理后，获授权的账号可核对去重后的累计规模。",
      ),
      el("h3", "", "3  检查结果与退回整改"),
      el(
        "p",
        "",
        "打开脱敏结果，用“下一处未载入”查看剩余内容。发现问题可选择行号、图片或帧号直接退回，由申请人补标或收窄范围后重新预检。",
      ),
      el("h3", "", "4  复核与归档"),
      el(
        "p",
        "",
        "两位复核人须分别载入本轮全部副本并逐项确认。申请人归档后，本任务三人可在复核摘要下载 Markdown 内审报告。归档不授予对外提供权限。",
      ),
      el("h3", "", "数据清理"),
      el(
        "p",
        "",
        "退出页面不会删除文件。申请人可在允许清理的状态下，从操作记录清理原件、副本、映射和全部历史。",
      ),
      el(
        "div",
        "capabilities",
        ...[
          ["工单处理", true],
          ["影像模型", ctx.status?.media],
          ["自动分级", ctx.status?.rules],
        ].map(([t, v]) => el("span", "badge " + (v ? "green" : "gray"), t + " · " + (v ? "可用" : "未就绪"))),
      ),
    ),
  );
}
const alerts = alertController((panel) => {
  ++epoch;
  selection = task = null;
  mode = "alerts";
  sidebar();
  $("desk").replaceChildren(panel);
  move();
}, home);
$("new").onclick = () => create();
$("grade").onclick = () => {
  if (mode === "grading") return move();
  ++epoch;
  selection = task = null;
  mode = "grading";
  sidebar();
  $("desk").replaceChildren(gradingPage(ctx.catalog, home));
  move();
};
$("help").onclick = help;
$("refresh").onclick = () => {
  load(true);
  alerts.refresh();
};
$("search").oninput = sidebar;
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && ctx.status) load();
});
async function poll() {
  await load();
  setTimeout(poll, document.hidden ? 5000 : list.some(active) ? 650 : 1900);
}
$("logout").onclick = async () => {
  $("logout").disabled = true;
  try {
    await request("logout", {});
  } finally {
    signOut();
  }
};
async function enter(code) {
  $("login").disabled = true;
  $("login-error").hidden = true;
  try {
    if (code) await signIn(code);
    if (!signedIn()) return;
    await poll();
  } catch (e) {
    $("login-error").textContent = errorText(e);
    $("login-error").hidden = false;
  } finally {
    $("local-code").value = "";
    $("login").disabled = false;
    if (!ctx.status) $("signin").hidden = false;
  }
}
$("login-form").onsubmit = (e) => {
  e.preventDefault();
  const code = $("local-code").value.trim();
  if (code && !$("login").disabled) enter(code);
};
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
const invite = new URLSearchParams(location.hash.slice(1)).get("entry");
if (location.hash) history.replaceState(null, "", "/");
enter(invite);
