import {
  $,
  button,
  el,
  field,
  icon,
  idLabel,
  input,
  kinds,
  notice,
  request,
  select,
  steps,
  tick,
  toast,
  upload,
} from "./ui.js";
import { fieldCheck } from "./fields.js";
import { taskFacts } from "./facts.js";
import { populationInput } from "./history.js";
import { organizationInput } from "./organization.js";

const allowed = { service: ".csv", image: ".jpg,.jpeg,.png", video: ".mp4,.mov,.avi,.mkv" };
const suffix = { service: "csv", image: "png", video: "mp4" };
const hints = {
  service: "UTF-8 CSV · 每张表最多 8 MiB、10,000 条记录",
  image: "JPG / PNG · 最多 50 张，每张最多 32 MiB，合计最多 512 MiB",
  video: "MP4 / MOV / AVI / MKV · 单路恒定帧率，最多 512 MiB、18,000 帧",
};
const sampleName = (kind) => "example." + suffix[kind];
const size = (n) =>
  n > 1048576 ? (n / 1048576).toFixed(1) + " MiB" : Math.max(1, Math.ceil(n / 1024)) + " KiB";

export async function intake(ctx, kind = "service", useSample = false, parent = null, incoming = null) {
  const state = ctx.status,
    desk = $("desk"),
    assignee = (role) => {
      const choices = state.assignees[role];
      const prior = parent?.handlers[role];
      const items = choices.map((name) => [name, name]);
      if (choices.length > 1) items.unshift(["", "请选择复核人"]);
      return select(
        Object.fromEntries(items),
        choices.includes(prior) ? prior : choices.length === 1 ? choices[0] : "",
      );
    },
    business = assignee("business"),
    compliance = assignee("compliance"),
    schema = select({ sheet: "合并工单 · 单张表", tables: "标准工单 · 三张表" });
  const scene = select({
    "": "请选择采集场景",
    product_test: "研发设计 · 产品测试",
    perception: "联网运行 · 车路感知",
  });
  const isTable = kind === "service";
  if (
    !isTable &&
    parent?.authority &&
    parent.state !== "RETURNED" &&
    (parent.events[0].rechecking || parent.events.some((e) => e.event === "processed"))
  ) {
    scene.value = parent.events[0].scene;
    scene.disabled = true;
  }
  const population = populationInput(isTable, parent, state.enterprise);
  const files = new Map();
  let sample = false,
    submitting = false;
  const permitted = tick(
    state.enterprise
      ? "我已确认有权在本机处理本批数据并纳入所选企业授权范围的汇总，仅用于内部复核。"
      : "我已确认有权在本机处理本批数据及核对同范围历史记录，仅用于内部复核。",
  );
  const extra = tick("自动分类并分级（中国）", Boolean(parent?.rules || state.rules));
  extra.i.disabled = !state.rules || Boolean(parent?.rules);
  const grading = taskFacts(ctx.catalog, extra.i, kind, scene);
  const org = organizationInput(state.enterprise, parent, incoming, compliance, () => {
    permitted.i.checked = false;
    grading.reset();
    population.reset(sample);
  });
  const dictionary = el("textarea", "annotation-input");
  dictionary.rows = 3;
  dictionary.maxLength = 32768;
  dictionary.setAttribute("aria-label", "来源字段注释");
  dictionary.spellcheck = false;
  const annotationFile = input("", "", "file");
  annotationFile.accept = ".json,.csv";
  annotationFile.hidden = true;
  annotationFile.setAttribute("aria-label", "读取来源数据字典");
  let noteRevision = 0;
  annotationFile.onchange = async () => {
    const file = annotationFile.files[0];
    if (!file || submitting) return;
    annotationFile.value = "";
    const revision = ++noteRevision;
    if (!/\.(?:json|csv)$/i.test(file.name) || !file.size || file.size > 32768)
      return toast("请选择非空、32 KiB 以内的 CSV 或 JSON 字段字典。", true);
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      if (revision !== noteRevision || submitting || !form.isConnected) return;
      dictionary.value = text;
      dictionary.dispatchEvent(new Event("input"));
      toast("已读取字典，请核对字段定义后检查。");
    } catch {
      if (revision === noteRevision) toast("字典应为 UTF-8 编码，请检查后重试。", true);
    }
  };
  const contact = tick("确认 contact_col 字段表示回访电话");
  const opts = {
    model: tick("车型", true),
    note: tick("脱敏备注", true),
    fault_alias: tick("故障代号", true),
  };
  const form = el("div", "intake"),
    drop = el("div", "drops");
  const kindButtons = el(
    "div",
    "types",
    Object.entries(kinds).map(([k, v]) => {
      const b = button(v, () => ctx.create(k), kind === k ? "choice selected" : "choice", k);
      b.setAttribute("aria-pressed", String(k === kind));
      if (parent) b.disabled = true;
      return b;
    }),
  );
  const top = el(
    "div",
    "between",
    el("h2", "", parent ? "整改重提" : "新建处理任务"),
    el("span", "scope-tag", icon("lock"), "仅内部复核"),
  );
  const options = el(
    "div",
    "formgrid",
    field("申请人", el("span", "fixed-id", state.me.id)),
    field(isTable ? "工单格式" : "采集场景", isTable ? schema : scene),
    field("业务复核人", business),
    field("合规复核人", compliance),
  );
  const uploadZone = el("section", "file-zone");
  const enter = (e) => {
    e.preventDefault();
    e.currentTarget.classList.add("drag");
  };
  function load(name, list) {
    if (submitting || !list.length) return;
    if (!parent && (name === "sheet" || name === "media")) {
      const detected = Object.keys(allowed).find((type) =>
        list.every((f) => allowed[type].split(",").some((s) => f.name.toLowerCase().endsWith(s))),
      );
      if (!detected) return toast("请分开上传工单、图片和视频，使用支持的文件格式。", true);
      if (detected !== kind)
        return intake(ctx, detected, false, null, {
          list,
          scope: org?.scope.value,
          business: business.value,
          compliance: compliance.value,
          rules: extra.i.checked,
        });
    }
    const limit = kind === "image" ? 50 : 1;
    if (list.length > limit) return toast("此处最多可选 " + limit + " 份文件。", true);
    if (list.some((f) => !allowed[kind].split(",").some((s) => f.name.toLowerCase().endsWith(s))))
      return toast("文件格式与当前数据类型不符。", true);
    if (
      list.some((f) => !f.size || f.size > { service: 8, image: 32, video: 512 }[kind] * 1048576) ||
      list.reduce((sum, f) => sum + f.size, 0) > 512 * 1048576
    )
      return toast("文件为空或超过上限。" + hints[kind], true);
    if (!isTable && !scene.disabled && files.has(name)) scene.value = "";
    const replaced = files.has(name);
    resetDemo();
    files.set(name, list);
    permitted.i.checked = false;
    redrawFiles(replaced);
  }
  function resetDemo() {
    sample = false;
  }
  function zone(key, name, single) {
    const file = input("", "", "file");
    file.accept = single && !parent ? Object.values(allowed).join(",") : allowed[kind];
    file.multiple = kind === "image" || (single && !parent);
    file.id = "file-" + key;
    file.hidden = true;
    file.onchange = () => load(key, Array.from(file.files));
    const picked = files.get(key) || [];
    const headline = picked.length
      ? picked.length === 1
        ? picked[0].name
        : picked.length + " 张图片已选择"
      : name;
    const helper = picked.length
      ? size(picked.reduce((sum, i) => sum + i.size, 0)) + " · 点击更换"
      : single
        ? hints[kind]
        : "选择 CSV";
    const pick = button("", () => file.click(), "drop" + (picked.length ? " picked" : ""));
    pick.replaceChildren(
      icon(picked.length ? "file" : "up"),
      el("strong", "", headline),
      el("span", "", helper),
    );
    pick.ondragover = enter;
    pick.ondragleave = (e) => e.currentTarget.classList.remove("drag");
    pick.ondrop = (e) => {
      e.preventDefault();
      pick.classList.remove("drag");
      load(key, Array.from(e.dataTransfer.files));
    };
    const row = el("div", "dropwrap", pick, file);
    if (picked.length) {
      const remove = button(
        "",
        () => {
          files.delete(key);
          if (!isTable && !scene.disabled) scene.value = "";
          resetDemo();
          permitted.i.checked = false;
          redrawFiles();
        },
        "icon remove",
        "x",
      );
      remove.setAttribute("aria-label", "移除" + name);
      row.append(remove);
      if (picked.length > 1)
        row.append(
          el(
            "details",
            "filelist",
            el("summary", "", "查看图片顺序"),
            ...picked.map((f, n) => el("p", "", "A" + String(n + 1).padStart(3, "0") + " · " + f.name)),
          ),
        );
    }
    return row;
  }
  const hint = el("p", "muted"),
    example = button("载入样例", () => ctx.create(kind, true, parent), "link", "file");
  if (isTable && (!parent || (org && parent.plan.population?.exercise)))
    population.box.append(
      el(
        "div",
        "row demo-pair",
        el("span", "muted", "跨批演练 · 两批各 2 台车，重复 1 台"),
        button("载入第一批", () => ctx.create("service", "orders-a", parent), "link"),
        button("载入第二批", () => ctx.create("service", "orders-b", parent), "link"),
      ),
    );
  const template = button(
    "下载模板",
    async () => {
      const a = el("a");
      a.href = URL.createObjectURL(await request("sample/service", null, true));
      a.download = "工单导入模板.csv";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    },
    "link",
    "down",
  );
  function redrawFiles(resetPopulation = true) {
    profile?.clear();
    grading.reset();
    if (resetPopulation) population.reset(sample);
    contact.i.checked = false;
    const multi = isTable && schema.value === "tables";
    noteRevision++;
    if (resetPopulation) dictionary.value = "";
    dictionary.placeholder = multi
      ? '{"orders":{"contact_col":"回访电话"},"vehicles":{"car_type":"车型"}}'
      : '{"sheet":{"vehicle_id":"车辆识别代号","c01":"回访电话"}}';
    example.hidden = Boolean(org) || multi || (!isTable && !state.examples);
    template.hidden = !isTable || multi;
    drop.classList.toggle("multi", multi);
    contact.box.hidden = !multi;
    if (multi)
      drop.replaceChildren(zone("vehicles", "车辆表"), zone("orders", "工单表"), zone("faults", "故障表"));
    else
      drop.replaceChildren(
        zone(isTable ? "sheet" : "media", "点击选择或拖放" + (isTable ? "工单" : kinds[kind]) + "文件", true),
      );
    hint.textContent = sample
      ? "已载入本机合成样例。提交后由指定业务复核人确认范围。"
      : multi
        ? hints.service + "。请分别提供含 VIN 的车辆表、工单表和对应故障表。"
        : isTable
          ? "至少包含工单号、车架号（VIN）和软件版本。车辆键有歧义时会提示核对。"
          : "仅处理已授权的前视影像。画面无法确定业务来源，请确认采集场景。";
    hint.classList.toggle("sample", sample);
  }
  schema.onchange = () => {
    files.clear();
    resetDemo();
    permitted.i.checked = false;
    redrawFiles();
  };
  uploadZone.append(
    el("div", "between", el("h3", "", "上传文件"), el("div", "row links", example, template)),
    ...(parent ? [] : [el("p", "muted", "单表或影像可直接拖入。自动切换文件类型，提交后在本机核验内容。")]),
    drop,
    hint,
    contact.box,
    isTable
      ? el(
          "details",
          "reductions",
          el("summary", "", "来源字段注释 · 可选"),
          el(
            "p",
            "muted",
            "支持 JSON 或 UTF-8 CSV（表,字段名,字段注释）。合并表用 sheet，标准三表用 vehicles、orders、faults。仅填原始表头与定义，勿填样例值。冲突时转复核。",
          ),
          annotationFile,
          button("读取本机数据字典", () => annotationFile.click(), "link", "file"),
          dictionary,
        )
      : null,
  );
  const purpose = isTable ? "复现车机重启" : "复核变道过程";
  const scope = el(
    "div",
    "scope-box",
    el("div", "between", el("h3", "", "处理范围"), el("span", "muted", purpose + " · 中国境内内审")),
    el(
      "p",
      "",
      isTable
        ? "车辆和工单分别使用一致代号，保留版本及故障信息，删除电话、地址等直接标识。"
        : "本机 CPU 自动检测人脸和车牌，使用黑色实心框遮盖。" +
            (kind === "video" ? "保留画面和相对时间，排除音频及其他流。" : "输出无附加原始元数据的 PNG。"),
    ),
  );
  const minor = tick("软件版本泛化至次版本（如 3.2.7 → 3.2.x）");
  const minimum = select(
    { 0: "保留全部车型", 2: "少于 2 辆置空", 3: "少于 3 辆置空", 5: "少于 5 辆置空" },
    "0",
  );
  if (isTable)
    scope.append(
      el("div", "row opts", el("span", "muted", "按需保留"), ...Object.values(opts).map((x) => x.box)),
      el(
        "details",
        "reductions",
        el("summary", "", "结构化脱敏策略 · 可选"),
        el("div", "row opts", minor.box, field("低频车型", minimum)),
        el(
          "p",
          "muted",
          "按本批关联工单的不同车辆数统计。泛化后无法分析补丁版本，仅支持三段数字版本和规范后缀。策略只作用于对应列，备注需另行核对。",
        ),
      ),
    );
  const rules = el(
    "div",
    "ruleopt",
    extra.box,
    el(
      "span",
      "muted",
      !state.rules
        ? "本机未检测到 OPA，仅进行内容分类和脱敏，未执行分级。"
        : parent?.rules
          ? "原任务已启用分级，请重新核对本次的范围与事实。"
          : "按实测结果匹配条件，命中或缺少必要事实时暂停审批。",
    ),
  );
  const progress = el("progress"),
    msg = el("span", "muted");
  progress.max = 1;
  progress.hidden = true;
  async function send(fieldsOnly) {
    if (submitting) return;
    const config = { kind, authorized: permitted.i.checked };
    if (!fieldsOnly) {
      if (org) {
        if (!org.scope.value) throw Error("请先选择本批数据的企业授权范围。");
        config.scope = org.scope.value;
      }
      if (!business.value || !compliance.value) throw Error("请分别指定业务复核人和合规复核人。");
      Object.assign(config, {
        business: business.value,
        compliance: compliance.value,
        rules: extra.i.checked,
      });
      if (parent) config.parent = parent.id;
      population.attach(config);
      if (extra.i.checked) Object.assign(config, grading.read());
    }
    if (!isTable) {
      if (!scene.value) throw Error("请先确认本批影像的采集场景。");
      config.scene = scene.value;
    } else {
      config.omit = Object.keys(opts).filter((k) => !opts[k].i.checked);
      const strategy = {};
      if (minor.i.checked) strategy.version = "minor";
      if (opts.model.i.checked && minimum.value !== "0") strategy.model_min = Number(minimum.value);
      if (Object.keys(strategy).length) config.strategy = strategy;
      if (dictionary.value.trim()) config.annotations = dictionary.value.trim();
      config.contact = contact.i.checked;
      config.vin_definition = profile.definition();
    }
    if (files.size !== (isTable && schema.value === "tables" ? 3 : 1))
      throw Error("请先选择所需文件或载入合成样例。");
    if (!config.authorized) {
      permitted.i.focus();
      throw Error((fieldsOnly ? "检查" : "提交") + "前请确认本机处理权限。");
    }
    const data = new FormData();
    data.append("config", JSON.stringify(config));
    if (!fieldsOnly) population.upload(data);
    for (const [k, list] of files) for (const f of list) data.append(k, f, f.name);
    progress.value = 0;
    progress.hidden = false;
    submitting = true;
    form.inert = true;
    try {
      const m = await upload(
        data,
        (p) => {
          progress.value = p;
          msg.textContent =
            p >= 1 ? (fieldsOnly ? "检查字段与关联…" : "校验上传内容…") : "上传 " + Math.round(100 * p) + "%";
        },
        fieldsOnly,
      );
      if (!form.isConnected) return;
      $("toast").hidden = true;
      if (fieldsOnly || m.field_review) profile.show(m.field_review || m);
      else await ctx.open(m.id, true);
    } finally {
      form.inert = false;
      progress.hidden = true;
      submitting = false;
      msg.textContent = "";
    }
  }
  const submit = button("提交预检", () => send(false), "primary", "up");
  const profile = isTable ? fieldCheck(submit) : null;
  const inspect = isTable ? button("检查字段", () => send(true), "outline", "search") : null;
  if (isTable) {
    inspect.title = "仅检查字段和车辆关联，不创建任务";
    for (const item of [contact, permitted, minor, ...Object.values(opts)]) item.i.onchange = profile.clear;
    minimum.onchange = profile.clear;
    dictionary.oninput = () => {
      noteRevision++;
      profile.clear();
    };
    opts.model.i.onchange = () => {
      minimum.disabled = !opts.model.i.checked;
      if (minimum.disabled) minimum.value = "0";
      profile.clear();
    };
  }
  form.append(
    top,
    steps(0),
    kindButtons,
    options,
    ...(org ? [org.box] : []),
    uploadZone,
    scope,
    rules,
    grading.box,
    population.box,
    el("div", "submitline between", permitted.box, el("div", "row", msg, inspect, submit)),
    progress,
    ...(profile ? [profile.box] : []),
  );
  if (parent)
    options.before(
      notice("关联原任务 " + idLabel(parent), "原记录保留。新申请将重新进行预检、范围确认和双人复核。"),
    );
  if (!isTable && !state.media) {
    submit.disabled = true;
    kindButtons.after(
      notice("离线影像组件未就绪", "请在本机准备影像依赖及已校验的人脸、车牌权重，再重启工作台。", "amber"),
    );
  }
  desk.replaceChildren(form);
  redrawFiles();
  if (incoming) {
    business.value = incoming.business;
    compliance.value = incoming.compliance;
    extra.i.checked = incoming.rules;
    load(isTable ? "sheet" : "media", incoming.list);
  }
  if (useSample) {
    const paired = typeof useSample === "string";
    const blob = await request("sample/" + (paired ? useSample : kind), null, true);
    if (!form.isConnected || files.size) return;
    files.set(isTable ? "sheet" : "media", [
      new File([blob], paired ? useSample + ".csv" : sampleName(kind), { type: blob.type }),
    ]);
    sample = useSample;
    if (paired) population.box.open = true;
    if (!isTable) scene.value = "product_test";
    redrawFiles();
    permitted.i.focus({ preventScroll: true });
  }
}
