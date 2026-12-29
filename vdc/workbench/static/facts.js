// The catalog determines applicable facts. Only OPA evaluates the conditions.
import { button, el, field, input, select, tick } from "./ui.js";

const modes = {
  union: ["按批次去重", "先做批内去重。从第二批起，填本批与所有前序批次并集的重叠数。"],
  source: ["按来源累计", "追溯至原始批次。请先核对适用的累计口径，勿以副本时长或解码帧数代替。"],
  periods: ["按有效日期核算", "每段含首尾且逐日有效，重叠日期只计一次。间断日期请分段填写。"],
  span: ["按起止日期核算", "按起始日的次月对应日核算。遇月末无对应日，仍需人工确认。"],
  links: ["按关联组核对", "按已核实的分析范围分组。存在关联键不能单独证明可推断或识别。"],
  fusion: [
    "逐批核对融合关系",
    "核实车外实景影像或雷达数据的来源与实际融合情况。融合范围不同的批次请分组核对。",
  ],
};
export const serviceOptions = {
  auto: "自动匹配 · VIN 与个人信息线索",
  pending: "范围待核实，稍后补充",
  vehicle: "联网运行 · 车辆数据（VIN）",
  domestic_pi: "试行规定 · 个人信息规模",
};

export function control(type, value) {
  if (type === "bool") return select({ "": "未核实", true: "是", false: "否" }, String(value ?? ""));
  if (type === "scope")
    return select({
      "": "请选择核实范围",
      vehicle: serviceOptions.vehicle,
      domestic_pi: serviceOptions.domestic_pi,
    });
  const node = input("未核实", value ?? "", type === "date" ? "date" : "number");
  if (type !== "date") {
    node.min = "0";
    node.max = String(Number.MAX_SAFE_INTEGER);
    node.step = type === "int" ? "1" : "any";
  }
  return node;
}

export function read(node, type) {
  if (!node.checkValidity()) {
    node.reportValidity();
    throw Error("请核对输入格式、单位和数值范围。");
  }
  if (!node.value) return null;
  if (type === "bool") return node.value === "true";
  if (type === "scope" || type === "date") return node.value;
  const value = Number(node.value);
  if (type === "int" && !Number.isSafeInteger(value)) throw Error("请填写可准确计数的非负整数。");
  return value;
}

function ledger(key, info, catalog, initial, dirty) {
  const kind = catalog.derivations[key],
    yearly = key === "outbound_ytd_people";
  const box = el("div", "grade-ledger", el("p", "muted", modes[kind][1]));
  const complete = tick("已核实统计范围完整", initial?.complete);
  const traced = tick("已追溯原始批次并核实累计口径", initial?.traced);
  const cutoff = control("date", initial?.as_of);
  const measures = catalog.other_measures?.[key];
  const measure = measures ? select({ "": "按所需口径核实", ...measures }, initial?.measure || "") : null;
  const unitHint = el("p", "muted", "其他口径只作线索。切换口径将清空本项的批次数值与核实勾选。");
  if (measure) {
    box.append(field("台账统计口径", measure), unitHint);
    unitHint.hidden = !measure.value;
    measure.onchange = () => {
      // A number entered in kilometres or person-visits must never become a
      // verified count just because the operator switched the drop-down back.
      for (const node of list.querySelectorAll("input")) node.value = "";
      traced.i.checked = complete.i.checked = false;
      unitHint.hidden = !measure.value;
      for (const label of list.querySelectorAll(".measure-name")) label.textContent = quantity();
      dirty();
    };
  }
  function quantity() {
    return measure?.value
      ? measures[measure.value]
      : (kind === "union" ? "本批去重数" : "本批原始量") + "（" + info.unit + "）";
  }
  if (yearly) box.append(field("年度统计截止日", cutoff));
  const list = el("div", "grade-batches");
  const rows = [];
  const plus = button(
    kind === "links" ? "增加关联组" : "增加批次",
    () => {
      add();
      dirty();
    },
    "link",
    "plus",
  );
  function add(data = {}) {
    if (rows.length >= catalog.max_batches) throw Error("已达到单项汇总上限。");
    const line = el("div", "grade-batch"),
      grid = el("div", "grade-grid"),
      num = el("strong");
    const values = {};
    function cell(key, name, type) {
      const node = control(type, data[key]);
      values[key] = () => read(node, type);
      grid.append(field(name, node));
    }
    if (kind === "periods" || kind === "span") {
      cell("start", "开始日期", "date");
      cell("end", "结束日期", "date");
    } else if (kind === "fusion") {
      cell("external", "有适用的车外数据源", "bool");
      cell("fused", "已实际融合关联", "bool");
    } else if (kind === "links") {
      cell("associated", "有已确认的关联关系", "bool");
      const personal = key === "linked_person";
      cell("result", personal ? "可据此识别个人" : "可据此推断所述信息", "bool");
      const direct = grid.lastElementChild;
      const mode = tick("由已核实的结果数推导", data.confirmed_results != null);
      const count = control("int", data.confirmed_results);
      const all = tick("本组已逐项查全", data.fully_checked === true);
      const extra = el(
        "div",
        "grade-count",
        field(personal ? "已证实可识别的人数" : "已证实可推断的结果数", count),
        all.box,
        el("p", "muted", "须先确认有关联。零结果且未查全时仍需补证，数量不计入年度人数。"),
      );
      const syncMode = () => {
        direct.hidden = mode.i.checked;
        extra.hidden = !mode.i.checked;
      };
      mode.i.onchange = () => {
        count.value = direct.querySelector("select").value = "";
        all.i.checked = false;
        syncMode();
        dirty();
      };
      syncMode();
      grid.append(mode.box, extra);
      const directResult = values.result;
      values.result = () => (mode.i.checked ? undefined : directResult());
      values.confirmed_results = () => {
        if (!mode.i.checked) return undefined;
        const n = read(count, "int");
        if (n === null) throw Error("请填写已核实的结果数，或取消按数量推导。");
        return n;
      };
      values.fully_checked = () => (mode.i.checked ? all.i.checked : undefined);
    } else {
      if (yearly) cell("on", "批次日期", "date");
      const valueNode = control(info.type, data.value);
      values.value = () => read(valueNode, info.type);
      grid.append(field(el("span", "measure-name", quantity()), valueNode));
      if (kind === "union" && rows.length) cell("overlap", "与前序并集重叠（" + info.unit + "）", "int");
    }
    const minus = button(
      kind === "links" ? "移除最后一组" : "移除末批",
      () => {
        // Removing an earlier batch would invalidate every subsequent overlap count.
        if (rows.length > 1 && rows.at(-1) === row) {
          rows.pop();
          line.remove();
          sync();
          dirty();
        }
      },
      "link",
    );
    const row = {
      num,
      minus,
      read: () => Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v()])),
    };
    rows.push(row);
    if (kind !== "span") line.append(el("div", "between", num, minus));
    line.append(grid);
    list.append(line);
    sync();
  }
  function sync() {
    rows.forEach(({ num, minus }, i) => {
      num.textContent = kind === "links" ? "关联组 " + (i + 1) : "批次 " + (i + 1);
      minus.hidden = i === 0 || i !== rows.length - 1;
    });
    plus.disabled = rows.length >= catalog.max_batches;
  }
  for (const row of initial?.batches || [initial || {}]) add(row);
  box.append(list);
  if (kind !== "span") box.append(plus);
  if (kind === "source") box.append(traced.box);
  box.append(complete.box);
  return {
    box,
    read() {
      const result = { complete: complete.i.checked };
      if (kind === "span") return { ...result, ...rows[0].read() };
      if (yearly) result.as_of = read(cutoff, "date");
      if (measure?.value) result.measure = measure.value;
      if (kind === "source") result.traced = traced.i.checked;
      result.batches = rows.map((row) => row.read());
      return result;
    },
  };
}

function fact(key, catalog, initial, dirty) {
  const info = catalog.fields[key],
    kind = catalog.derivations[key];
  const title = info.label + (info.unit ? "（" + info.unit + "）" : "");
  const direct = control(info.type, initial.facts?.[key]);
  direct.setAttribute("aria-label", title);
  const hint = el(
    "details",
    "grade-hint",
    el("summary", "", "核对口径"),
    el("p", "", info.question),
    el("p", "", info.owner + " · " + info.proof),
  );
  const box = el("div", "grade-fact");
  const body = el("div");
  let batch;
  const toggle = kind
    ? button(
        "",
        () => {
          setMode(!box.classList.contains("expanded"));
          dirty();
        },
        "link",
      )
    : null;
  const heading = el("div", "between", el("strong", "", title), toggle);
  function setMode(useLedger) {
    if (useLedger && !batch) batch = ledger(key, info, catalog, initial.evidence?.[key], dirty);
    if (toggle) toggle.textContent = useLedger ? "改为直接填写" : modes[kind][0];
    box.classList.toggle("expanded", useLedger);
    body.replaceChildren(useLedger ? batch.box : direct);
  }
  setMode(Boolean(initial.evidence?.[key]));
  box.append(heading, body, hint);
  return {
    box,
    focus: () => body.querySelector("input,select")?.focus(),
    read({ facts, evidence }) {
      if (box.classList.contains("expanded")) evidence[key] = batch.read();
      else {
        const value = read(direct, info.type);
        if (value !== null) facts[key] = value;
      }
    },
  };
}

export function factEditor(catalog, scene, item, { initial = {}, task = false, dirty = () => {} } = {}) {
  const family = catalog.families.find((g) => g.scene === scene && Object.hasOwn(g.items, item));
  const box = el("div", "grade-editor");
  const facts = new Map();
  if (family) {
    const grid = el("div", "grade-grid");
    for (const key of family.fields) {
      if (task && ["face_short_px", "plate_short_px", "recoverable"].includes(key)) continue;
      const f = fact(key, catalog, initial, dirty);
      facts.set(key, f);
      grid.append(f.box);
    }
    box.append(el("p", "grade-citation", family.reference));
    if (family.fields.includes("linked_person"))
      box.append(
        el(
          "p",
          "note",
          "年度人数仅填与其他出境信息结合后可识别的去重人数。工单数、车辆数和全部出境人数不能直接代替。",
        ),
      );
    box.append(grid);
  } else box.append(el("p", "muted", "先核对业务来源和数据项。未确定范围时，系统仅提示补充范围。"));
  return {
    box,
    focus: (key) => facts.get(key)?.focus(),
    read() {
      const result = { facts: {}, evidence: {} };
      for (const f of facts.values()) f.read(result);
      return result;
    },
  };
}

// A changed file or scene discards the old evidence. The normal intake
// collects no per-rule facts before validated observations become available.
export function taskFacts(catalog, enabled, kind, scene) {
  const box = el("div", "task-grading");
  const service = kind === "service",
    scope = select(serviceOptions);
  const body = el("div");
  const advanced = el("details", "advanced-scope", el("summary", "", "调整核对范围或提供台账"));
  if (service) {
    advanced.append(field("工单分级范围", scope), body);
    box.append(advanced);
  } else box.append(body);
  let editor;
  function refresh() {
    box.hidden = !enabled.checked;
    editor = null;
    body.replaceChildren();
    if (box.hidden || !catalog) return;
    const name = service ? scope.value : scene.value;
    if (service)
      advanced.firstChild.textContent =
        name === "auto" ? "按工单内容自动匹配 · 调整范围或提供台账" : serviceOptions[name] + " · 调整";
    if (name === "auto") {
      body.append(
        el(
          "p",
          "muted",
          "按实际车辆键匹配 VIN 条件。字段或备注含个人信息线索时，另核主体规模。选择单项仅核对指定范围。",
        ),
      );
      return;
    }
    const item = service ? catalog.service_items[name] : catalog.media_items[name]?.[kind];
    if (!item) {
      body.append(
        el(
          "p",
          "muted",
          service
            ? "处理后将暂停审批，请申请人确认适用的场景与数据项。"
            : "请先选择采集场景，确认对应的数据项。",
        ),
      );
      return;
    }
    editor = factEditor(catalog, name, item, { task: true });
    body.append(
      el(
        "p",
        "muted",
        service
          ? name === "vehicle"
            ? "车辆字段不能证明可识别个人。原件的关联结论不沿用到副本。"
            : "按个人信息主体去重统计，不能直接使用工单行数或车辆数。"
          : "请核对所选场景与数据项。像素由处理时检测并单独复核，原件的汇聚结论不沿用到副本。",
      ),
      el("details", "fold", el("summary", "", "补充分级事实与批次台账（可选）"), editor.box),
    );
  }
  scope.onchange = scene.onchange = enabled.onchange = refresh;
  function reset() {
    scope.value = "auto";
    advanced.open = false;
    refresh();
  }
  return {
    box,
    reset,
    read() {
      const config = service ? { rule_scope: scope.value } : {};
      if (editor) config.rule_inputs = editor.read();
      return config;
    },
  };
}
