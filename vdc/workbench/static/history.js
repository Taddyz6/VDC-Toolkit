// The applicant sees only server-calculated totals. Never send a client count
// as a selected observation or expose membership keys in the DOM.
import { button, el, field, input, modal, select, tick } from "./ui.js";

const labels = {
  vehicles: "工单涉及车辆",
  domestic_people: "个人信息主体",
  outbound_ytd_people: "年内出境人数",
  domestic_vehicles: "境内采集车",
  source_images: "上传图片",
  source_real_hours: "视频时长",
};
const units = {
  vehicles: "台",
  domestic_people: "人",
  outbound_ytd_people: "人",
  domestic_vehicles: "台",
  source_images: "张",
  source_real_hours: "秒",
};
const methods = {
  domestic_people: "主体均有本人唯一、有效的身份证号，已核对完整处理范围。",
  outbound_ytd_people: "核对当年实际出境日期、涉及的自然人及与 VIN 关联的适用范围。",
  domestic_vehicles: "已核对境内运行的全部采集车，清单包含测试车和量产车。",
  source_images: "已核对完整原始图片来源，不将抽帧或派生副本当作新采集。",
  source_real_hours: "已追溯全部真实环境原始影像，未用剪辑片段代替完整素材。",
};
const format = (n) => n.toLocaleString("zh-CN", { maximumFractionDigits: 6 });
const scopeName = (n) => (n ? "范围 " + n : "演练样例");
function quantity(key, n) {
  if (key !== "source_real_hours" || n < 60) return format(n) + " " + units[key];
  const hours = Math.floor(n / 3600);
  const minutes = Math.floor((n % 3600) / 60);
  const seconds = n % 60;
  return [hours && format(hours) + " 小时", minutes && minutes + " 分", seconds && format(seconds) + " 秒"]
    .filter(Boolean)
    .join(" ");
}

function scopeLabel(h) {
  return h.enterprise ? "企业范围 " + h.group + (h.exercise ? " · 演练样例" : "") : scopeName(h.group);
}

export function populationInput(service, parent, enterprise) {
  const group = input("1 至 999", String(parent?.plan?.population?.group || 1), "number");
  group.min = "1";
  group.max = "999";
  group.step = "1";
  group.required = true;
  const status = select({ "": "未登记", internal: "已核实本批无适用出境", day: "已核实整批实际出境" }, "");
  const on = input("", "", "date");
  const when = field("实际出境日期", on);
  const roster = input("", "", "file");
  roster.accept = ".csv";
  roster.id = "file-collectors";
  const grid = el("div", "population-inputs", enterprise ? null : field("统计范围编号", group));
  const title = el("summary");
  const hint = el("p", "muted");
  const help = el("p", "muted");
  const box = el("details", "fold history-intake", title, grid, hint, help);
  if (service) {
    grid.append(field("本批出境记录", status), when);
    help.textContent =
      "仅登记与本批 VIN 适用范围一致、全体涉及人员同日实际出境的记录。部分出境或日期不同，请使用完整台账。";
  } else {
    grid.append(field("采集车清单（可选）", roster));
    help.textContent =
      "UTF-8 CSV，表头 vin,domestic。每行填写采集车 VIN 和境内运行标记 yes、no 或 unknown。最多 1 万行，仅留本机去重标记。";
  }
  function render() {
    when.hidden = status.value !== "day";
    title.textContent =
      "跨批统计 · " +
      (group.disabled ? "演练样例单独统计" : enterprise ? "按企业授权汇总" : "范围 " + (group.value || "—")) +
      " · 调整口径（可选）";
    hint.textContent = group.disabled
      ? status.disabled
        ? "两批合成工单单独统计。演练设定为无适用出境，不会发送数据。"
        : "内置样例与正常上传分开统计。"
      : (enterprise ? "同一企业、同一授权范围" : "同一申请人、同一范围") +
        (service ? "的工单" : "及同一采集场景的图片和视频") +
        (enterprise ? "经业务确认并完成处理后参与统计。" : "自动汇总。不同授权范围请分开编号。");
  }
  group.oninput = render;
  status.onchange = () => {
    on.value = "";
    render();
  };
  return {
    box,
    reset(sample) {
      group.disabled = Boolean(sample);
      status.disabled = typeof sample === "string";
      status.value = status.disabled ? "internal" : "";
      on.value = "";
      roster.value = "";
      render();
    },
    attach(config) {
      if (!group.checkValidity() || (!group.disabled && !group.value))
        throw Error("统计范围编号应为 1 至 999 的整数。");
      config.population = enterprise ? {} : { group: group.disabled ? 0 : group.valueAsNumber };
      if (service && status.value) {
        if (status.value === "day" && !on.value) throw Error("请补充实际出境日期，或将出境记录改为未登记。");
        config.population.outbound = status.value === "day" ? on.value : "internal";
      }
    },
    upload(data) {
      if (!service && roster.files.length) data.append("collectors", roster.files[0]);
    },
  };
}

export function scopeLine(info) {
  if (!info) return null;
  const a = info.authority;
  const values = [
    a
      ? "企业授权范围 " + a.scope + " · 部门 " + a.department + (info.exercise ? " · 演练样例" : "")
      : scopeName(info.group),
  ];
  if (info.fleet)
    values.push(
      "采集车清单 " +
        info.fleet.rows +
        " 行，境内去重 " +
        info.fleet.vehicles +
        " 台，未核实 " +
        info.fleet.unknown +
        " 行",
    );
  if (info.outbound)
    values.push(info.outbound === "internal" ? "已申报本批无适用出境" : "申报实际出境日 " + info.outbound);
  return el("p", "note", "统计口径 · " + values.join(" · "));
}

function changedNotice(t, ctx) {
  const h = t.history;
  if (!h.changed?.length) return null;
  const affected = h.changed.map((k) => labels[k]).join("、");
  const box = el(
    "div",
    "scope-change",
    el("strong", "", "本次分级依据与当前汇总有变化"),
    el("p", "", affected + "的批次、期间或统计量已变化。当前版本仍按确认时的依据判断。"),
  );
  if (t.allowed.includes("supplement"))
    box.append(
      button(
        "重新核对统计",
        () => {
          modal(
            "重新核对统计",
            el(
              "div",
              "stack",
              el("p", "", affected),
              el(
                "p",
                "",
                "新版本将撤下这些项目的原统计确认，保留其他补证和旧版本记录。业务复核人重新确认范围后，可采用新统计值。",
              ),
            ),
            "创建新版本",
            () => ctx.act(t, "supplement", { refresh_history: h.token }),
          );
        },
        "outline",
        "refresh",
      ),
    );
  else box.append(el("p", "", "请核实变化是否适用于本次任务。若适用，请按流程重新提交复核。"));
  return box;
}

export function historyView(t, ctx) {
  const h = t.history;
  if (!h) return null;
  if (h.unavailable) return el("p", "history-warning", "跨批记录已变化或暂时无法核验，请重新打开任务。");
  const service = h.scope === "service";
  const rows = el("div", "history-rows");
  for (const [key, r] of Object.entries(h.rows)) {
    const incomplete = r.partial || h.unverified > 0;
    const media = key === "source_images" || key === "source_real_hours";
    const value = (n) => quantity(key, n);
    const total = incomplete && r.total === 0 ? "待核实" : value(r.total);
    const row = el(
      "div",
      "scale-item",
      el("span", "scale-label", labels[key]),
      el("strong", "", total),
      el("span", "scale-ref", r.reference),
      el(
        "span",
        "scale-math",
        incomplete && r.total === 0
          ? "缺少完整依据"
          : h.enterprise
            ? incomplete
              ? "仅列已核实部分"
              : "授权范围累计"
            : (incomplete ? "已核实部分 · " : "") +
              "历史 " +
              format(r.before) +
              " + 本批 " +
              format(r.current) +
              (media ? " " + units[key] : " − 重复 " + format(r.overlap) + " · 新增 " + format(r.added)),
      ),
      incomplete ? el("span", "history-warning", "范围未核全") : null,
      media && r.unique < r.total
        ? el(
            "span",
            "history-warning",
            (h.enterprise ? "存在同内容文件" : "同内容 " + value(r.overlap)) +
              " · 唯一内容 " +
              value(r.unique),
          )
        : null,
    );
    row.dataset.scale = key;
    rows.append(row);
  }
  const notes = el("div", "history-notes");
  if (service && h.enterprise)
    notes.append(
      el(
        "p",
        "",
        "工单车辆和个人信息主体分别去重。当年出境人数按实际出境日期单独计算。汇总不展示成员、历史任务和联系方式。",
      ),
    );
  else if (service) {
    const l = h.links;
    notes.append(
      el(
        "p",
        "",
        "本批 " +
          l.shared +
          " 台车在历史工单中出现，其中 " +
          l.seen_with_id +
          " 台曾关联证件。重复车人组合 " +
          l.repeated +
          " 组。跨批重复的手机号或邮箱共 " +
          l.shared_contacts +
          " 个，仅作线索，不计作人数。",
      ),
      el(
        "p",
        "",
        "累计有 " +
          l.multi_people +
          " 台车对应多个证件，" +
          l.multi_vehicles +
          " 个证件对应多台车。关联线索不证明能够结合其他出境信息识别个人。",
      ),
      el(
        "p",
        "",
        "主体按有效格式的证件去重。当年出境人数仅统计 1 月 1 日以来已登记的 " +
          h.annual_batches +
          " 批，按自然人去重。",
      ),
    );
  } else
    notes.append(
      el("p", "", "图片和视频按原件累计，视频帧不计入图片。同内容仅表示文件字节相同，须核实是否为重复提交。"),
    );
  notes.append(
    el(
      "p",
      "",
      (h.enterprise ? "仅含当前企业授权范围" : "仅含本账号同范围") +
        (service ? "的工单" : "、同一采集场景的影像") +
        "，每项历史任务只取已处理并可核验的当前版本。未处理、已退回和已清理的任务不计入。",
    ),
  );
  const title = el(
    "div",
    "between",
    el("strong", "", h.enterprise ? "企业累计规模" : "跨批统计与关联"),
    el("span", "history-period", scopeLabel(h) + " · 截至 " + h.as_of + " · 含本批共 " + h.batches + " 批"),
  );
  return el(
    "section",
    "history-summary",
    title,
    rows,
    changedNotice(t, ctx),
    h.links?.linked_earlier
      ? el(
          "p",
          "scale-lead",
          "本批 " +
            h.links.linked_earlier +
            " 台车在历史结构化字段中关联过个人信息线索，需核对实际关联范围。",
        )
      : null,
    h.notes.map((s) => el("p", "history-warning", s)),
    el(
      "details",
      "history-more",
      el(
        "summary",
        "",
        service ? (h.enterprise ? "查看企业统计口径" : "查看车人关联与统计口径") : "查看素材统计口径",
      ),
      notes,
    ),
    el(
      "p",
      "muted",
      service
        ? "仅对照规模条件。关联线索不能直接作为可识别个人的结论。"
        : "上传量不直接等同于原始规模，采用后还需核对其他条件。",
    ),
  );
}

export function historyChoices(t, changed) {
  const h = t.history;
  if (!t.allowed.includes("supplement") || !h?.rows) return null;
  const eligible = Object.entries(h.rows).filter(([, row]) => Object.keys(row.options).length);
  if (!eligible.length || eligible.every(([k]) => t.batch_offer?.fields.includes(k))) return null;
  const box = el(
    "div",
    "history-pick",
    el("strong", "", "采用已核实的跨批统计"),
    el(
      "p",
      "muted",
      scopeLabel(h) + " · " + h.batches + " 批 · 截至 " + h.as_of + "。仅选择已覆盖完整口径的项目。",
    ),
  );
  const options = [];
  for (const [key, row] of eligible) {
    const label = labels[key] + " · " + quantity(key, row.total);
    let choice, get;
    if (row.options.unique !== undefined) {
      const pick = select(
        {
          "": "待核实，暂不采用",
          total: "独立采集 · 累计 " + quantity(key, row.total),
          unique: "已核实为重复提交 · 计 " + quantity(key, row.unique),
        },
        "",
      );
      choice = field(labels[key] + " · 发现同内容文件", pick);
      get = () => pick.value;
      pick.dataset.history = key;
      pick.onchange = changed;
    } else {
      const selected = tick(label);
      choice = selected.box;
      get = () => (selected.i.checked ? "total" : "");
      selected.i.dataset.history = key;
      selected.i.onchange = changed;
    }
    box.append(el("div", "history-choice", choice, el("p", "note", methods[key])));
    options.push({ key, row, get });
  }
  return {
    box,
    read() {
      const choices = {},
        values = {},
        labelsSelected = [];
      for (const { key, row, get } of options) {
        const mode = get();
        if (!mode) continue;
        choices[key] = mode;
        values[key] = row.options[mode];
        const note =
          mode === "unique" ? " · 已排除重复提交" : row.options.unique !== undefined ? " · 独立采集" : "";
        labelsSelected.push(
          labels[key] + " " + quantity(key, mode === "unique" ? row.unique : row.total) + note,
        );
      }
      return { values, labelsSelected, payload: labelsSelected.length ? { token: h.token, choices } : null };
    },
  };
}
