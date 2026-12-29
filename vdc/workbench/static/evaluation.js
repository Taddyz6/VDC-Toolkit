import { button, el, field, fmt, icon, input, modal, notice, request, select, tick, toast } from "./ui.js";
import { results, compareResults, failures, report } from "./evaluation-results.js";

const kinds = { text: "字段与文本", structured: "结构化", grading: "分级", video: "视频", image: "图片" };
const types = { text: "file", structured: "service", grading: "flow", video: "video", image: "image" };
const sources = {
  synthetic: "自建合成",
  open: "公开资料",
  open_synthetic: "公开合成",
  authorized: "本地授权",
};
const stateNames = {
  done: "已完成",
  queued: "排队中",
  running: "评测中",
  cancelled: "已取消",
  failed: "执行失败",
  interrupted: "已中断",
};
const units = { fields: "列", notes: "条文本", cases: "项条件", models: "辆模拟车", frames: "帧" };
const active = (r) => r.status === "queued" || r.status === "running";
const title = (r) =>
  fmt(r.created, true) +
  " · " +
  r.strategy +
  " · " +
  r.version.toolkit +
  " / " +
  r.version.source.slice(0, 8);
const summary = (s) =>
  Object.entries(s.counts)
    .filter(([, v]) => v)
    .map(
      ([key, n]) =>
        n.toLocaleString() + " " + (key === "frames" && s.kind === "image" ? "张图片" : units[key]),
    )
    .join(" / ");
const api = (operation, body) => request("evaluation" + (operation ? "/" + operation : ""), body);
const tip = (text) => el("p", "muted", text);
const versionText = (s) => s.name + " · " + s.revision;
const itemsOf = (list) => Object.fromEntries(list.map((r) => [r.id, title(r)]));
function localFile(labelText, accept) {
  const n = input("", "", "file");
  n.accept = accept;
  return [field(labelText, n), n];
}

async function example() {
  const payload = await api("template");
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
  a.download = "vdc-evaluation-template.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

function importSet(onAdded) {
  const name = input("只填写非敏感的测试集名称"),
    rev = input("v1", "v1"),
    source = select(sources);
  name.maxLength = 40;
  rev.maxLength = 24;
  const [a, labels] = localFile("标注文件 · JSON 或 JSONL", ".json,.jsonl");
  const [b, media] = localFile("影像原件 · 仅图片和视频需要", ".png,.jpg,.jpeg,.mp4,.mov,.mkv,.avi");
  const consent = tick("我已确认来源、使用限制和本机评测授权");
  const guide = el(
    "details",
    "ev-guide",
    el("summary", "", "查看标注要求"),
    tip("字段、备注、车型或分级条件用 JSON，最多 6 MiB。文本区间从 0 起，含起点、不含终点。"),
    el("pre", "", JSON.stringify({ format: "vdc.eval.v1", models: ["Model-A", "Model-B"] }, null, 2)),
    tip(
      "上传一张图片或一段视频（32 MiB 内，最多 600 帧）。JSONL 每行一帧，从第 0 帧起，按顺序完整标注，空帧的 objects 也须提供。框使用左、上、右、下像素坐标，右下边界不含。",
    ),
    el(
      "pre",
      "",
      JSON.stringify(
        {
          asset_id: "A01",
          frame: 0,
          source_sha256: "源文件摘要",
          objects: [{ kind: "plate", box: [10, 20, 50, 38], track_id: "P01" }],
        },
        null,
        2,
      ),
    ),
  );
  modal(
    "导入标准测试集",
    el(
      "div",
      "ev-form",
      el("div", "ev-two", field("测试集名称", name), field("版本号", rev)),
      field("数据来源", source),
      a,
      b,
      el("div", "row", button("下载字段与文本模板", example, "link", "down")),
      guide,
      tip("原件仅保存在本机评测目录。归档后可清理原件及历史。相同名称与版本不能覆盖。"),
      consent.box,
    ),
    "导入测试集",
    async () => {
      if (!name.value.trim() || !rev.value.trim() || !labels.files[0] || !consent.i.checked)
        throw Error("请填写名称与版本，选择标注并确认评测授权。");
      const data = new FormData();
      data.append(
        "config",
        JSON.stringify({
          name: name.value.trim(),
          revision: rev.value.trim(),
          source: source.value,
          authorized: true,
        }),
      );
      data.append("labels", labels.files[0]);
      if (media.files[0]) data.append("media", media.files[0]);
      const result = await api("import", data);
      await onAdded(result.id);
    },
  );
}

function history(rows, open, discard) {
  if (!rows.length) return tip("当前测试集还没有评测记录。");
  return tableHistory(rows, open, discard);
}
function tableHistory(rows, open, discard) {
  const body = el("div", "ev-history");
  for (const r of rows) {
    const ready = r.status === "done";
    const line = el(
      "div",
      "ev-hist-row",
      el(
        "div",
        "",
        el("strong", "", r.strategy),
        tip(
          fmt(r.created, true) +
            (ready ? " · " + r.version.toolkit + " / " + r.version.source.slice(0, 10) : ""),
        ),
      ),
      el(
        "div",
        "",
        el("span", "ev-state " + r.status, stateNames[r.status]),
        ready ? tip("失败样本 " + r.failed) : r.message ? tip(r.message) : null,
      ),
      el(
        "div",
        "row",
        ready ? button("查看结果", () => open(r.id), "link") : null,
        !active(r) ? button("清理", () => discard(r), "link") : null,
      ),
    );
    body.append(line);
  }
  return body;
}

export function evaluationPage(status, home) {
  const host = el("section", "ev-center"),
    rail = el("section", "ev-rail card"),
    main = el("section", "ev-main card"),
    area = el("div", "ev-body"),
    progressHost = el("div", "ev-live");
  progressHost.setAttribute("role", "status");
  host.append(rail, main);
  let data,
    selected,
    current,
    prior,
    page = "summary",
    archived = false,
    filter = "",
    watch = 0,
    ticket = 0,
    group = "all",
    strategy = "current",
    pending = null;
  const getSet = () => data.sets.find((x) => x.id === selected);
  const runs = () => data.runs.filter((r) => r.set.id === selected);
  const ready = () => runs().filter((r) => r.status === "done");
  const running = () => data.runs.find(active);
  const visibleSets = () => data.sets.filter((s) => s.archived === archived);
  function reset(key, keepFilter = false) {
    if (!keepFilter) filter = "";
    selected = key;
    current = prior = null;
    page = "summary";
    group = "all";
    strategy = "current";
  }
  function selectSet(key, keepFilter = false) {
    reset(key, keepFilter);
    draw();
  }
  async function load() {
    const n = ++watch;
    try {
      const next = await api("");
      if (!host.isConnected || n !== watch) return;
      data = next;
      if (!visibleSets().some((s) => s.id === selected)) {
        const visible = visibleSets();
        const recent = data.runs.find(
          (r) => (active(r) || r.status === "done") && visible.some((s) => s.id === r.set.id),
        );
        reset(recent?.set.id || visible.find((s) => !s.builtin)?.id || visible[0]?.id);
      }
      draw();
      if (running()) poll();
    } catch (e) {
      if (host.isConnected && n === watch)
        main.replaceChildren(notice("读取评测记录失败", e.message, "red", button("重试", load, "outline")));
    }
  }
  function poll() {
    const n = watch;
    setTimeout(async () => {
      if (!host.isConnected || watch !== n) return;
      try {
        const next = await api("");
        if (!host.isConnected || watch !== n) return;
        const last = running();
        data = next;
        if (running() && last?.id === running().id) {
          live();
          poll();
          return;
        }
        const finished = data.runs.find((r) => r.id === last?.id);
        if (finished?.status === "done" && selected === finished.set.id && pending === finished.id) {
          current = finished.id;
          prior = null;
          page = "summary";
          group = "all";
        }
        pending = null;
        draw();
        if (running()) poll();
      } catch (e) {
        progressHost.replaceChildren(
          notice("暂时无法读取进度", e.message, "red", button("刷新", load, "outline")),
        );
      }
    }, 850);
  }
  function live() {
    const r = running();
    progressHost.replaceChildren();
    if (!r) return;
    const bar = el("progress");
    bar.max = 100;
    bar.value = r.progress;
    bar.setAttribute("aria-label", "评测进度");
    progressHost.append(
      el(
        "div",
        "ev-progress",
        el(
          "div",
          "between",
          el("strong", "", r.set.name + " · " + stateNames[r.status] + " " + r.progress + "%"),
          button(
            "取消评测",
            async () => {
              await api("cancel", { run: r.id });
              pending = null;
              await load();
            },
            "link",
          ),
        ),
        bar,
      ),
    );
  }
  function manage(s, action) {
    const yes = { archive: "归档", restore: "恢复", delete: "彻底清理" }[action];
    modal(
      yes + "测试集",
      el(
        "div",
        "",
        el("strong", "", versionText(s)),
        tip(
          action === "delete"
            ? "将清理本机测试集原件、标注与全部评测记录，此操作不可撤销。"
            : action === "archive"
              ? "归档后仅供回查和对比，恢复后可重新运行。"
              : "恢复后可以重新运行评测。",
        ),
      ),
      yes,
      async () => {
        await api("manage", { set: s.id, action, confirm: true });
        archived = action === "archive";
        reset(action === "delete" ? null : s.id);
        await load();
      },
      action === "delete",
    );
  }
  function discard(r) {
    modal(
      "清理评测记录",
      tip("将移除本次指标及失败明细，测试集和其他评测记录会保留。"),
      "清理本次记录",
      async () => {
        await api("discard", { run: r.id, confirm: true });
        if (current === r.id) current = null;
        if (prior === r.id) prior = null;
        await load();
      },
      true,
    );
  }
  function library() {
    const archivedN = data.sets.filter((s) => s.archived).length;
    const list = el("div", "ev-list");
    const search = input("搜索测试集", filter, "search");
    search.setAttribute("aria-label", "查找测试集");
    function enumerate() {
      list.replaceChildren();
      const sets = visibleSets().filter((s) =>
        versionText(s).toLowerCase().includes(search.value.trim().toLowerCase()),
      );
      for (const builtin of [false, true]) {
        const matching = sets.filter((s) => s.builtin === builtin);
        if (!matching.length) continue;
        list.append(el("h4", "", builtin ? "内置样例" : "我的测试集"));
        for (const s of matching) {
          const b = button("", () => selectSet(s.id, true), "ev-set");
          b.dataset.set = s.id;
          b.setAttribute("aria-pressed", String(selected === s.id));
          b.append(
            el("span", "ev-symbol", icon(types[s.kind])),
            el(
              "span",
              "ev-set-copy",
              el("strong", "", s.name),
              el("small", "", s.revision + " · " + summary(s)),
            ),
          );
          list.append(b);
        }
      }
      if (!sets.length) list.append(tip("暂无匹配的测试集。"));
    }
    function revealSelection() {
      const b = list.querySelector('[aria-pressed="true"]');
      if (!b) return;
      if (b.offsetTop + b.offsetHeight > list.clientHeight) list.scrollTop = b.offsetTop - 40;
      if (b.offsetLeft + b.offsetWidth > list.clientWidth) list.scrollLeft = b.offsetLeft - 8;
    }
    search.oninput = () => {
      filter = search.value;
      enumerate();
      list.scrollTop = list.scrollLeft = 0;
      revealSelection();
    };
    enumerate();
    rail.replaceChildren(
      el(
        "div",
        "between",
        el("h2", "", "标准测试集"),
        button(
          "导入",
          () =>
            importSet(async (id) => {
              archived = false;
              reset(id);
              await load();
              toast("已导入，可开始评测。");
            }),
          "link",
          "plus",
        ),
      ),
      search,
      list,
      el(
        "div",
        "ev-rail-foot between",
        button(
          archived ? "返回在用集" : "已归档 (" + archivedN + ")",
          () => {
            archived = !archived;
            selectSet(visibleSets()[0]?.id);
          },
          "link",
        ),
        button("刷新", load, "link", "refresh"),
      ),
    );
    revealSelection();
  }
  function open(id) {
    current = id;
    prior = null;
    page = "summary";
    group = "all";
    draw();
  }
  function show(next, g = "all") {
    page = next;
    group = g;
    draw();
  }
  function draw() {
    ++ticket;
    library();
    const s = getSet();
    if (!s) {
      main.replaceChildren(
        notice(
          "暂无测试集",
          "归档后仍可查询历史结果。",
          "blue",
          button(
            "查看在用集",
            () => {
              archived = false;
              selectSet(visibleSets()[0]?.id);
            },
            "outline",
          ),
        ),
      );
      return;
    }
    const finished = ready();
    const newest = runs()[0];
    const run = finished.find((r) => r.id === current) || finished[0];
    current = run?.id;
    const profiles = data.profiles[s.kind];
    const mode = select(profiles, strategy);
    mode.setAttribute("aria-label", "评测策略");
    mode.onchange = () => {
      strategy = mode.value;
    };
    const start = button(
      "开始评测",
      async (b) => {
        b.disabled = true;
        try {
          const response = await api("run", { set: s.id, profile: mode.value });
          pending = response.id;
          if (selected === s.id) {
            current = null;
            prior = null;
            page = "summary";
            group = "all";
          }
          await load();
        } finally {
          b.disabled = false;
        }
      },
      "primary",
      "flow",
    );
    const needs =
      s.kind === "grading" && !status.rules
        ? "当前环境未检测到 OPA。"
        : ["image", "video"].includes(s.kind) && !(s.builtin ? status.examples : status.media)
          ? "请核对本机模型、媒体依赖和评测素材。"
          : "";
    start.disabled = Boolean(needs || running());
    const controls = el("div", "ev-start", mode, start);
    const head = el(
      "div",
      "ev-head",
      el(
        "div",
        "",
        el("div", "row", el("span", "ev-type", kinds[s.kind]), el("h2", "", versionText(s))),
        tip(sources[s.source] + " · " + summary(s) + " · 摘要 " + s.digest.slice(0, 10)),
      ),
      !s.archived ? controls : null,
    );
    const more = el(
      "div",
      "between ev-description",
      tip(s.description || "本机独立标注 · 原始样本不在结果中显示"),
      !s.builtin
        ? el(
            "div",
            "row",
            button(
              s.archived ? "恢复测试集" : "归档测试集",
              () => manage(s, s.archived ? "restore" : "archive"),
              "link",
            ),
            s.archived ? button("清理测试集", () => manage(s, "delete"), "link") : null,
          )
        : null,
    );
    const nav = el("div", "ev-tabs");
    for (const [key, name] of Object.entries({
      summary: "评测概览",
      bad: "失败回查",
      compare: "版本对比",
      history: "评测历史",
    })) {
      const b = button(
        name + (key === "history" ? " " + runs().length : key === "bad" && run ? " " + run.failed : ""),
        () => show(key),
      );
      b.setAttribute("aria-pressed", String(key === page));
      b.dataset.tab = key;
      nav.append(b);
    }
    main.replaceChildren(head, more, progressHost, nav, area);
    live();
    if (needs && !s.archived) more.after(notice("离线依赖未就绪", needs));
    if (newest?.message)
      progressHost.after(notice("最近一次" + stateNames[newest.status], newest.message, "red"));
    area.replaceChildren();
    if (page === "history") {
      area.append(history(runs(), open, discard));
      return;
    }
    if (!run) {
      area.append(
        el(
          "div",
          "ev-empty",
          icon("flow"),
          el("h3", "", running()?.set.id === s.id ? "正在处理测试集" : "尚无评测结果"),
          tip(s.archived ? "请先恢复测试集。" : "选择策略后开始评测，结果将保存在当前账号下。"),
          tip("评测独立运行，不进入业务审批和累计规模统计。"),
        ),
      );
      return;
    }
    const target = select(itemsOf(finished), run.id);
    target.onchange = () => {
      current = target.value;
      prior = null;
      group = "all";
      draw();
    };
    const selectors = el("div", "ev-selectors", field(page === "compare" ? "对比记录" : "评测记录", target));
    area.append(selectors);
    const other = finished.filter(
      (r) =>
        r.id !== current &&
        r.set.digest === run.set.digest &&
        r.input_digest === run.input_digest &&
        r.version.metric_version === run.version.metric_version,
    );
    if (page === "compare") {
      if (!other.length) {
        area.append(
          notice(
            "尚无可对比的记录",
            "需使用相同样本、相同指标口径再评测一次。可切换策略或在程序升级后复测。",
          ),
        );
        return;
      }
      if (!other.some((r) => r.id === prior)) {
        // Older releases stored the previous dialogue strategy as "current".
        // Match its recorded name before falling back to a different baseline.
        const text = data.profiles.text;
        let previous;
        if (s.counts.notes && run.profile === "current" && run.strategy === text.current) {
          previous =
            other.find((r) => r.profile === "dialogue" && r.version.source === run.version.source) ||
            other.find((r) => r.strategy === text.dialogue) ||
            other.find((r) => r.profile === "context" && r.version.source === run.version.source);
        }
        const changed = other.filter(
          (r) =>
            r.version.source !== run.version.source ||
            r.version.toolkit !== run.version.toolkit ||
            r.version.policy !== run.version.policy,
        );
        prior = (
          previous ||
          changed.find((r) => r.profile === run.profile && r.strategy === run.strategy) ||
          changed[0] ||
          other.find((r) => r.profile !== run.profile) ||
          other[0]
        ).id;
      }
      const base = select(itemsOf(other), prior);
      base.onchange = () => {
        prior = base.value;
        draw();
      };
      selectors.prepend(field("基准记录", base));
    }
    const context = { run: current };
    if (page === "compare" || (page === "bad" && group !== "all" && prior)) context.base = prior;
    if (page === "bad") {
      area.append(failures(context, group, () => show("compare")));
      return;
    }
    const stamp = ticket;
    const content = el("div", "ev-results", tip("读取指标…"));
    area.append(content);
    api("view", context)
      .then((payload) => {
        if (!host.isConnected || stamp !== ticket) return;
        content.replaceChildren(
          page === "compare"
            ? compareResults(payload, (g) => show("bad", g))
            : results(payload.result, () => show("bad")),
        );
        content.append(
          el(
            "div",
            "between ev-foot",
            button("返回工作台", home, "link"),
            button("导出指标摘要", () => report(payload), "outline", "down"),
          ),
        );
      })
      .catch((e) => {
        if (stamp === ticket) content.replaceChildren(notice("未能读取本次结果", e.message, "red"));
      });
  }
  main.append(tip("正在读取本机评测数据…"));
  load();
  return host;
}
