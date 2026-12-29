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
import { navigation } from "./navigation.js";
import { alertController } from "./alerts.js";
import { scalePage } from "./scale.js";
import { refreshTaskReview } from "./task-scale.js";
import { intake } from "./intake.js";
import { gradingPage } from "./grading.js";
import { workflow, progress, downloadReport } from "./workflow.js";

let list = [],
  filter = "mine",
  selection = null,
  task = null,
  mode = "create",
  epoch = 0,
  refresh = 0,
  loading = null,
  originTask = null,
  sourceTrip = null,
  fromAudit = false,
  showAudit = null,
  busy = false;
const nav = navigation();
let initialView = true;
const ctx = { status: null, open, openCase, openSource, create, view, act, load };
const isApplicant = () => ctx.status?.me.role === "applicant";
function sidebar() {
  const groups = {
    mine: "我的待办",
    ...(isApplicant() ? { tracking: "进行中" } : { handled: "我已办" }),
    all: "全部",
  };
  nav.select(mode);
  const types = nav.types(ctx.status.scale_audit || list.some((m) => m.kind === "scale"));
  const search = $("search").value.toLowerCase().trim();
  const filtered = list.filter(
    (m) =>
      (!types.length || types.includes(m.kind)) &&
      [
        m.id,
        m.actor,
        m.handler,
        m.step,
        title(m),
        kinds[m.kind],
        status[m.state][0],
        m.kind === "scale"
          ? "规模预警 " + m.scope_name + " " + m.scope + " " + (m.exercise ? "演练" : "正式")
          : "",
      ]
        .join(" ")
        .toLowerCase()
        .includes(search),
  );
  const matching = !!search || types.length > 0;
  $("count").textContent = (matching ? "匹配 " : "共 ") + filtered.length + " 项";
  $("reset-search").disabled = !matching && !$("search").value;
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
    const scale = m.kind === "scale";
    if (scale) b.classList.add("scale-card");
    b.setAttribute("aria-pressed", String(selection === m.id));
    const line = el("div", "between", el("strong", "", title(m)), badge(m));
    const changed = el("time", "", fmt(m.updated));
    changed.dateTime = m.updated;
    changed.title = "最近更新 · " + fmt(m.updated, true) + "（北京时间）";
    changed.setAttribute("aria-label", changed.title);
    b.append(
      el("span", "tile " + m.kind, icon(scale ? "info" : m.kind)),
      el(
        "div",
        "grow",
        line,
        scale
          ? el("div", "scale-caption", (m.exercise ? "演练 · " : "") + "规模预警 · " + m.scope_name)
          : null,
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
          el("span", "", scale ? idLabel(m) : idLabel(m) + " · V" + m.generation),
          changed,
        ),
      ),
    );
    return b;
  });
  const area = $("tasks"),
    top = area.scrollTop;
  if (!nodes.length) {
    const clear = filter === "mine" && !matching;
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
        matching
          ? button("重置搜索", resetSearch, "link")
          : clear && list.length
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
  sourceTrip = originTask = null;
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
          : ctx.status.alerts
            ? "获指派的规模预警达线后直接进入待办。单笔申请在业务通过后进入合规复核。"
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
  if (initialView) return;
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
async function openSource(t, row, report = false) {
  if (task !== t || t.kind !== "scale") return;
  const trip = {
    caseId: t.id,
    target: row.id,
    generation: row.generation,
    scope: t.scope,
    fromAudit,
    originTask,
    position: { ...ctx.sourcePosition },
  };
  return open(row.id, false, report ? "report" : null, trip);
}

async function open(id, created = false, tab = null, trip = null) {
  const returning = trip?.caseId === id;
  ctx.sourcePosition = returning ? trip.position : null;
  fromAudit = returning ? trip.fromAudit : tab === "audit";
  if (returning) originTask = trip.originTask;
  else if (fromAudit || id !== originTask?.caseId) originTask = null;
  if (trip?.target === id) sourceTrip = trip;
  else if (sourceTrip?.target !== id) sourceTrip = null;
  const stamp = ++epoch;
  selection = id;
  mode = "task";
  task = null;
  if (created) {
    filter = "all";
    nav.reset();
  }
  sidebar();
  $("desk").replaceChildren(el("div", "loading", "正在核对本机任务…"));
  try {
    const { tasks, current } = await request("tasks?current=" + encodeURIComponent(id));
    if (stamp !== epoch) return;
    list = tasks;
    sidebar();
    if (
      sourceTrip &&
      (!current ||
        current.generation !== sourceTrip.generation ||
        current.authority?.scope !== sourceTrip.scope)
    ) {
      await open(sourceTrip.caseId, false, null, sourceTrip);
      toast("原任务版本已变化，请重新核对预警来源。");
      return;
    }
    if (!current) {
      await home();
      toast("任务已清理或已转入新一轮审批。");
      return;
    }
    view(current, tab);
    move();
    if (tab === "report" && sourceTrip) {
      if (current.allowed.includes("report")) downloadReport(current, ctx);
      else toast("本版本暂时无法下载内审报告，请在任务中核对。", true);
    }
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
  if (t.kind === "scale") {
    if (fromAudit && showAudit && t.reports) return scalePage(t, ctx, () => showAudit(true), "返回历史预警");
    const src = originTask?.caseId === t.id ? originTask : null;
    return scalePage(
      t,
      ctx,
      src
        ? async () => {
            await open(src.id, false, src.viewer ? "viewer" : null);
            if (task?.id === src.id && task.seq === src.seq && task.revision === src.revision) {
              const field = $("desk").querySelector(".approvals input");
              if (field) field.value = src.comment;
              const links = $("desk").querySelector(".linked-list");
              if (links && src.expanded) links.open = true;
            }
          }
        : null,
    );
  }
  workflow(t, ctx, tab);
  if (sourceTrip?.target === t.id && sourceTrip.generation === t.generation) {
    const back = sourceTrip;
    const link = button(
      "返回预警详情",
      () => open(back.caseId, false, null, back),
      "link back-to-warning",
      "right",
    );
    $("desk").querySelector(".heading .scope-tag")?.before(link);
  }
  alerts.attach(t);
  paintGate(t);
}

function openCase(caseId) {
  if (task && ["COMPLIANCE", "REVIEWED", "ARCHIVED"].includes(task.state)) {
    const field = $("desk").querySelector(".approvals input");
    originTask = {
      caseId,
      id: task.id,
      seq: task.seq,
      revision: task.revision,
      viewer: !!field,
      comment: field?.value || "",
      expanded: !!$("desk").querySelector(".linked-list[open]"),
    };
  } else originTask = null;
  return open(caseId);
}

function caseLink(group, key) {
  const match = list.find(
    (m) =>
      m.kind === "scale" &&
      m.metric &&
      m.live &&
      m.scope === group.scope &&
      m.scene === group.scene &&
      m.exercise === group.exercise &&
      (key ? m.metric === key : m.state !== "SCALE_CLOSED"),
  );
  if (!match) return null;
  const text =
    match.state === "SCALE_CLOSED"
      ? "查看处置记录"
      : match.state === "SCALE_MATERIAL"
        ? "查看补件进度"
        : match.rechecks
          ? "再次复核"
          : "办理预警";
  return button(text, () => openCase(match.id), "link case-link", "right");
}
function paintGate(t) {
  if (!t?.scale_gate || task !== t) return;
  const desk = $("desk"),
    gate = t.scale_gate;
  const old = desk.querySelector(".scale-gate");
  const approve = desk.querySelector(".approvals button.primary");
  approve?.dispatchEvent(new Event("scalegate"));
  old?.remove();
  if (!gate.pending) return;
  const group = {
    scope: t.authority.scope,
    scene: t.kind === "service" ? "service" : t.plan.scene,
    exercise: !!t.plan.population.exercise,
  };
  const link = caseLink(group);
  const hint = gate.required
    ? "通过合规复核前须完成预警复核，仍可退回整改。"
    : "本范围可并行办理预警和合规复核。";
  const note = notice(
    (group.exercise ? "演练 · " : "") + "同一范围和场景有 " + gate.pending + " 项预警待处理",
    hint + (link ? "" : "请由预警经办人处理。"),
    "amber",
    link,
  );
  note.classList.add("scale-gate");
  desk.querySelector(".tabs")?.before(note);
}
function activeRemediation() {
  return $("desk").querySelector(".remedy-archive") ? "remediation" : null;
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
    if (result.submitted) {
      selection = task = null;
      await load(true);
      await home();
      toast("材料已提交，待办已回到预警经办人。");
      return;
    } else if (result.deleted) {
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
        (current.seq !== m.seq ||
          current.history?.token !== m.history?.token ||
          current.impact?.token !== m.impact?.token)
      ) {
        view(current, activeRemediation());
        if (action === "report" && data.include_remediation) {
          $("modal").close();
          toast("记录已更新，请重新核对整改进展后再下载。", true);
          return;
        }
      } else if (current?.scale_gate && task === m) {
        m.scale_gate = current.scale_gate;
        m.scale_review = current.scale_review;
        refreshTaskReview(m, ctx);
        paintGate(m);
      }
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
  $("home").disabled = $("new").disabled = !ok;
  $("grade").disabled = $("evaluate").disabled = !ok;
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
        if (status.scale_audit) {
          const { auditController } = await import("./audit.js");
          showAudit = auditController(
            (panel) => workspacePanel("audit", panel),
            home,
            (id) => open(id, false, "audit"),
          );
          $("audit").onclick = () => showAudit();
          $("audit").hidden = false;
        }
        ctx.status = status;
        $("version").textContent = "VDC Toolkit " + ctx.status.version + " · 本地 CPU";
        const me = ctx.status.me;
        $("identity").textContent = $("identity").title = me.label + " · " + me.id;
        $("identity").dataset.role = me.role;
        $("identity").hidden = $("workspace").hidden = false;
        nav.show();
        $("new").hidden = !isApplicant();
        $("evaluate").hidden = me.role !== "compliance";
        $("signin").hidden = true;
        if (isApplicant()) sampleCards();
        if (status.alerts) alerts.start();
      }
      const watching = selection && !busy && task;
      const query = watching
        ? "?current=" + encodeURIComponent(selection) + "&after=" + (force ? 0 : task.seq)
        : "";
      const {
        tasks: updated,
        current,
        scale_gate: gate,
        scale_review: linked,
        impact,
      } = await request("tasks" + query);
      if (ticket !== refresh || stamp !== epoch) return;
      online(true);
      if (force || JSON.stringify(updated) !== JSON.stringify(list) || !$("filters").childElementCount) {
        list = updated;
        sidebar();
        alerts.relink();
        paintGate(task);
        // Business approval and archiving can change task access without a new case revision.
        if (!current && watching === task && task?.kind === "scale") {
          $("desk").querySelector(".scale-sources[open]")?.dispatchEvent(new Event("sourceschange"));
        }
      }
      if (!$("desk").dataset.ready) {
        $("desk").dataset.ready = "true";
        await home();
        initialView = false;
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
          // A manual refresh can finish after the user has opened the download dialog.
          // Leave it alone if the full, role-filtered archived task is still identical.
          if (
            current.state === "ARCHIVED" &&
            $("modal").open &&
            JSON.stringify(current) === JSON.stringify(task)
          )
            return;
          if ($("modal").open && !$("modal").dataset.working) $("modal").close();
          view(current, activeRemediation());
        } else if (
          watching === task &&
          impact !== undefined &&
          JSON.stringify(impact) !== JSON.stringify(task.impact ?? null)
        ) {
          // Follow-up activity cannot advance an approved task's own version.
          if ($("modal").open && !$("modal").dataset.working) {
            $("modal").close();
            toast("跟进记录已更新，请核对最新内容。", true);
          }
          await open(task.id, false, activeRemediation());
        } else if ((gate || linked) && watching === task) {
          if (gate && JSON.stringify(gate) !== JSON.stringify(task.scale_gate)) {
            task.scale_gate = gate;
            paintGate(task);
          }
          if (linked && JSON.stringify(linked) !== JSON.stringify(task.scale_review)) {
            if (linked.unavailable || task.scale_review?.unavailable) {
              await open(task.id, false, activeRemediation());
              return;
            }
            task.scale_review = linked;
            refreshTaskReview(task, ctx);
          }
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
      el("h3", "", "查找任务"),
      el(
        "p",
        "",
        "输入任务编号、类型或经办账号，可同时勾选多种类型。结果只包含当前账号可见的任务，选择一项即可查看详情。窄屏下从右上角打开导航，点“我的任务”旁的“展开”查看列表。",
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
          ? "在“规模预警”核对累计规模。达线后，经办人可在“我的待办”核对依据、要求补件并记录处置。处置后累计规模有变化且仍达线时，原单再次进入待办。已启用前置核验的范围须先完成复核。演练与正式批次分开办理。"
          : "可在新建工单的“跨批统计”中依次载入两批合成样例。业务确认范围并完成处理后，获授权的账号可核对去重后的累计规模。",
      ),
      ctx.status?.scale_audit
        ? el(
            "p",
            "",
            "在“历史预警”打开本人经办的预警，展开“参与统计的任务与去重明细”，点“对比统计时点”。用报告中的批次代号核对纳入、退出及重复量变化。单张和批量复核报告只在可见批次间计算去重结果。",
          )
        : null,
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
function workspacePanel(name, panel) {
  sourceTrip = originTask = null;
  ++epoch;
  selection = task = null;
  mode = name;
  sidebar();
  $("desk").replaceChildren(panel);
  move();
}
const alerts = alertController((panel) => workspacePanel("alerts", panel), home, caseLink);
$("new").onclick = () => create();
$("evaluate").onclick = async () => {
  if (mode === "evaluation") return move();
  const stamp = epoch;
  try {
    const { evaluationPage } = await import("./evaluation.js");
    if (stamp === epoch) workspacePanel("evaluation", evaluationPage(ctx.status, home));
  } catch (e) {
    toast(errorText(e), true);
  }
};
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
$("refresh").onclick = async () => {
  $("refresh").disabled = true;
  try {
    alerts.refresh();
    await load(true);
  } finally {
    $("refresh").disabled = false;
  }
};
function searchTasks(focus) {
  if (!ctx.status) return;
  // Search all authorized tabs. Leave any task, draft or review in place.
  filter = "all";
  sidebar();
  nav.results(focus);
}
function resetSearch() {
  filter = "all";
  nav.reset();
  sidebar();
  $("search").focus();
}
$("task-search").oninput = () => searchTasks(false);
$("task-search").onsubmit = (event) => {
  event.preventDefault();
  searchTasks(true);
};
$("reset-search").onclick = resetSearch;
$("home").onclick = () => {
  nav.reset();
  filter = "mine";
  if (mode === "create" && !list.length) {
    sidebar();
    nav.results(true);
    return;
  }
  home();
};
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
