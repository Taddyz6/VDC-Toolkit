// A worksheet uses only scoped aggregates. The same evidence view is used in tasks.
import { button, el, field, modal, notice, request, select, table } from "./ui.js";
import { factEditor } from "./facts.js";

const outcomes = {
  hit: ["命中", "red"],
  unknown: ["待补证", "amber"],
  clear_for_tested_rules: ["未命中", "gray"],
};

function rowLabel(row) {
  const [name, color] = outcomes[row.state];
  return el(
    "div",
    "grade-result",
    el("span", "badge " + color, name),
    el("strong", "", row.id + " · " + row.title),
  );
}

export function basisView(basis, caption, open = false) {
  const content = el(
    "details",
    "grade-basis fold",
    el("summary", "", caption + " · " + basis.scene + " · " + basis.item),
    el("p", "grade-citation", basis.reference + " · " + basis.edition),
  );
  content.open = open;
  if (basis.calculations?.length || basis.sources?.length) {
    const notes = el("div", "grade-evidence");
    for (const calc of basis.calculations || []) {
      notes.append(el("p", "", el("strong", "", calc.label + " · "), calc.explanation));
    }
    const methods = new Map();
    for (const entry of basis.sources || []) {
      if (!methods.has(entry.method)) methods.set(entry.method, []);
      methods.get(entry.method).push(entry.label);
    }
    for (const [method, labels] of methods)
      notes.append(el("p", "", el("strong", "", method + " · "), labels.join("、")));
    content.append(notes);
  }
  if (basis.rows.length) {
    const ranked = ["hit", "unknown", "clear_for_tested_rules"];
    const rows = [...basis.rows].sort((a, b) => ranked.indexOf(a.state) - ranked.indexOf(b.state));
    content.append(
      table(
        ["分级条件", "判定依据", "本次事实"],
        rows.map((r) => [
          rowLabel(r),
          r.criterion,
          el(
            "div",
            "",
            r.observed,
            r.explanation && r.state !== "unknown" ? el("p", "note", r.explanation) : null,
          ),
        ]),
        "grade-table",
      ),
    );
  }
  for (const note of basis.notes) content.append(el("p", "note", note));
  return content;
}

function sceneForm(catalog, initial, dirty, remove) {
  const names = Object.fromEntries(catalog.families.map((f) => [f.scene, f.name]));
  const scene = select({ "": "请选择业务场景", ...names }, initial.scene);
  const header = el("summary"),
    group = el("div", "grade-grid"),
    area = el("div");
  const drop = button("移除本组", remove, "link");
  const row = el("details", "grade-case", header, group, area, drop);
  let position, item, editor;
  row.open = true;
  function title() {
    const selection = scene.value
      ? names[scene.value] + (item.value ? " · " + item.selectedOptions[0].text : "")
      : "待核对场景和数据项";
    header.textContent = "第 " + position + " 组　" + selection;
  }
  function changeItem(values = {}) {
    editor = factEditor(catalog, scene.value, item.value, { initial: values, dirty });
    area.replaceChildren(editor.box);
    title();
  }
  function changeScene(values = {}) {
    const items = Object.assign(
      {},
      ...catalog.families.filter((g) => g.scene === scene.value).map((g) => g.items),
    );
    item = select({ "": "请选择数据项", ...items }, values.item);
    item.disabled = !scene.value;
    item.onchange = () => changeItem();
    group.replaceChildren(field("业务场景", scene), field("数据项", item));
    changeItem(values);
  }
  scene.onchange = () => changeScene();
  changeScene(initial);
  return {
    row,
    renumber(i, total) {
      position = i;
      title();
      drop.hidden = total === 1;
    },
    read() {
      return { scene: scene.value || null, item: item.value || null, ...editor.read() };
    },
    focus(key) {
      row.open = true;
      if (key === "scene_item_review") (scene.value ? item : scene).focus();
      else editor.focus(key);
    },
  };
}

function displayed(result, group) {
  const b = result.basis;
  const detail = el("div", "grade-detail");
  const status = result.hits.length ? "命中 " + result.hits.join("、") : b.conclusion;
  detail.append(
    el(
      "div",
      "between",
      el("h3", "", "第 " + result.position + " 组 · " + b.item),
      el("span", "badge " + outcomes[result.state][1], status),
    ),
    basisView(b, "查看依据", true),
  );
  if (b.questions.length) {
    const questions = el(
      "details",
      "fold grade-questions",
      el("summary", "", "人工补证 · " + b.questions.length + " 项"),
    );
    for (const q of b.questions)
      questions.append(
        el(
          "div",
          "question",
          el(
            "div",
            "grow",
            el("strong", "", q.owner + " · " + (q.rules.join("、") || "适用范围")),
            el("p", "", q.question),
            el("p", "muted", q.proof),
          ),
          button("去补充", () => group.focus(q.field), "link"),
        ),
      );
    questions.open = b.questions.length <= 3;
    detail.append(questions);
  }
  return detail;
}

function renderSheet(result, groups) {
  const download = button(
    "下载分级记录",
    () => {
      const link = el("a");
      link.href = URL.createObjectURL(new Blob([result.markdown], { type: "text/markdown;charset=utf-8" }));
      link.download = "vdc-grading.md";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 2000);
    },
    "outline",
    "down",
  );
  const summary =
    "共 " +
    groups.length +
    " 组，命中 " +
    result.hit_cases.length +
    " 组，仍待补证 " +
    result.pending_cases.length +
    " 组。";
  return [
    notice(
      result.conclusion,
      summary + result.limits,
      result.state === "hit" ? "red" : result.pending_cases.length ? "amber" : "blue",
      download,
    ),
    ...result.results.map((r, i) => displayed(r, groups[i])),
  ];
}

export function gradingPage(catalog, home) {
  const page = el(
    "section",
    "grade-page",
    el("div", "between", el("h2", "", "数据自动分级"), button("返回工作台", home, "link")),
  );
  if (!catalog) {
    page.append(
      notice("本机未检测到 OPA", "请准备本地 OPA 1.x 并重启工作台。其他本机处理功能仍可使用。", "amber"),
    );
    return page;
  }
  const form = el("div"),
    list = el("div"),
    output = el("div", "grade-output");
  const groups = [];
  let edited = false;
  output.setAttribute("aria-live", "polite");
  output.tabIndex = -1;
  function dirty() {
    edited = true;
    output.replaceChildren();
  }
  form.oninput = form.onchange = dirty;
  function sync() {
    groups.forEach((g, i) => g.renumber(i + 1, groups.length));
    plus.disabled = groups.length >= catalog.max_cases;
  }
  function append(initial = {}) {
    const g = sceneForm(catalog, initial, dirty, () => {
      groups.splice(groups.indexOf(g), 1);
      g.row.remove();
      sync();
      dirty();
    });
    groups.push(g);
    list.append(g.row);
    sync();
    return g;
  }
  function replace(values) {
    list.replaceChildren();
    groups.length = 0;
    output.replaceChildren();
    for (const v of values) append(v).row.open = values.length === 1;
    edited = false;
  }
  function confirmReplace(values) {
    if (edited)
      modal("替换分级条件", el("p", "", "当前输入和核对结果将被清空。"), "确认替换", () => replace(values));
    else replace(values);
  }
  const plus = button(
    "添加场景",
    () => {
      const g = append();
      dirty();
      g.focus("scene_item_review");
    },
    "outline",
    "plus",
  );
  const start = button(
    "开始分级",
    async () => {
      const cases = groups.map((g) => g.read());
      output.replaceChildren();
      form.inert = true;
      try {
        const result = await request("grading", { cases });
        if (!page.isConnected) return;
        for (const group of groups) group.row.open = false;
        output.replaceChildren(...renderSheet(result, groups));
        output.focus({ preventScroll: true });
        output.scrollIntoView({ block: "start" });
      } finally {
        form.inert = false;
      }
    },
    "primary",
    "check",
  );
  const tools = el(
    "div",
    "between grade-tools",
    el("span", "muted", "规则包 " + catalog.edition),
    el(
      "div",
      "row links",
      button("载入分级示例", () => confirmReplace(catalog.example), "link", "file"),
      button("清空", () => confirmReplace([{}]), "link"),
    ),
  );
  form.append(tools, list, el("div", "between grade-commands", plus, start));
  page.append(
    el("p", "muted", "仅核对汇总事实，不创建任务。每组独立判断，未核实的条件请留空。离开前可下载本地记录。"),
    form,
    output,
  );
  append();
  return page;
}
