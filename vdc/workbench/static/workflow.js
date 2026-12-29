import {
  $,
  active,
  badge,
  button,
  cues,
  downloadMarkdown,
  el,
  field,
  fmt,
  icon,
  idLabel,
  input,
  kinds,
  label,
  modal,
  notice,
  reasons,
  select,
  status,
  steps,
  table,
  tick,
  title,
  toast,
} from "./ui.js";
import { viewer } from "./review.js";
import { taskReview } from "./task-scale.js";
import { impactPanel } from "./task-impact.js";
import { basisView } from "./grading.js";
import { historyView, scopeLine } from "./history.js";
import { archiveHistory, progressOption } from "./remediation-report.js";
import { classification, supplements, observedPixels } from "./evidence.js";
import { declaredVin, fieldEvidence } from "./fields.js";
import { inspection, loadedText, positionText } from "./inspection.js";

const phaseNames = {
  inspect: "校验原件",
  prepare: "准备离线组件",
  scan: "逐帧检测",
  mask: "写入遮盖",
  readback: "回读复检",
  transform: "生成假名化副本",
  reconcile: "核对范围与关联",
  verify: "核验版本",
};
const checkNames = {
  linkage: "核对了车辆、工单和故障之间的关联",
  utility: "确认副本保留了复现或复核所需的信息",
  fields: "核对了实际输出字段、行数及直接标识处理方式",
  residual: "检查了备注残留与关联还原风险",
  internal: "确认当前结果仅限内部复核",
  continuity: "核对了画面完整性、事件顺序与误遮情况",
  targets: "检查了人脸、车牌、漏遮与疑似残留",
  other: "已核查画面文字、坐标、可定位场景等额外风险",
  channels: "核对了音频、附加流和元数据处理范围",
};
const events = {
  narrow: "申请人收窄保留范围",
  submitted: "提交申请并确认本机处理权限",
  inspected: "预检完成，等待范围确认",
  blocked: "预检发现需修正内容",
  confirmed: "确认本次用途与输出范围",
  started: "开始执行工具链",
  processed: "处理及回读核验完成",
  original: "查看原件对照",
  viewed: "打开脱敏副本",
  scope_return: "范围退回",
  archived: "完成内部归档",
  report: "生成内审报告",
  cancel: "申请停止",
  cancelled: "已取消",
  failed: "处理失败",
  invalidated: "完整性核验异常",
  retry: "重新预检",
  interrupted: "处理意外中断",
  correct: "提交人工补标",
  supplement: "补充规则事实",
  replaced: "已关联新申请",
};
const roles = { BUSINESS: "业务复核", COMPLIANCE: "合规复核" };
const automatic = ["PREFLIGHT", "QUEUED", "RUNNING", "CANCELLING"];
const problems = ["FAILED", "CANCELLED", "INTERRUPTED", "INVALID", "BLOCKED", "RETURNED"];
const decisionText = { pending: "待复核", reject: "已退回", approve: "已通过" };
const ruleText = { unknown: "待补证", hit: "命中重要数据条件", clear_for_tested_rules: "所查条件未命中" };
const contents = { source: "原件", candidate: "副本" };
const stage = (t) => {
  const reject = t.events.findLast(
    (e) => e.generation === t.generation && e.event === "decision" && e.decision === "reject",
  );
  if (t.state === "RETURNED" && reject) return reject.role === "business" ? 3 : 4;
  if (["CANCELLED", "CANCELLING", "INTERRUPTED", "FAILED", "INVALID"].includes(t.state) && !t.plan?.counts)
    return 0;
  return status[t.state][2];
};
function rowHead(text, hint) {
  return el("div", "between rowhead", el("h3", "", text), hint ? el("span", "muted", hint) : null);
}
const accountRole = { applicant: "申请人", business: "业务复核人", compliance: "合规复核人" };
function nextOwner(t) {
  if (t.superseded_by) return "已关联重提";
  if (active(t)) return "本机处理队列";
  if (!t.handler) return t.state === "ARCHIVED" ? "内部流程已结束" : "本次处理已停止";
  return t.mine ? "待我办理 · " + t.step : "当前经办 · " + accountRole[t.handler_role] + " " + t.handler;
}
function flowHeader(t) {
  return el(
    "div",
    "between heading",
    el(
      "div",
      "grow",
      el(
        "div",
        "meta",
        kinds[t.kind],
        el("span", "", idLabel(t)),
        el("span", "", "V" + t.generation),
        el("span", "owner", nextOwner(t)),
      ),
      el("div", "row heading-line", el("h2", "", title(t)), badge(t)),
    ),
    el("span", "scope-tag", icon("lock"), "仅内部复核"),
  );
}
function facts(t) {
  const post = !!t.summary,
    c = t.summary?.counts || t.plan.counts;
  if (!c) return null;
  const fields =
    t.kind === "service"
      ? [
          [post ? "输出车辆" : "关联车辆", post ? c.vehicles : t.plan.linked, "台"],
          ["售后工单", c.orders, "条"],
          ["故障明细", c.faults, "条"],
          [
            post ? "备注替换" : "备注拟替换",
            post ? Object.values(t.evidence.replacements).reduce((a, b) => a + b, 0) : t.plan.note_matches,
            "处",
          ],
        ]
      : post
        ? [
            [
              t.kind === "image" ? "处理图片" : "回读视频",
              t.kind === "image" ? c.assets : c.frames,
              t.kind === "image" ? "张" : "帧",
            ],
            ["人脸检出", c.face, "框"],
            ["车牌检出", c.plate, "框"],
            ["写入遮盖", c.masks, "次"],
          ]
        : [
            ["原始文件", c.assets, "份"],
            ["解码画面", c.frames, "帧"],
            ["附加通道", t.plan.assets.reduce((n, a) => n + a.streams - 1, 0), "路"],
            ["元数据条目", t.plan.assets.reduce((n, a) => n + a.inventory.metadata_entries, 0), "条"],
          ];
  return el(
    "div",
    "facts",
    fields.map(([k, n, u]) =>
      el("div", "fact", el("span", "", k), el("div", "", el("strong", "", n ?? "—"), u)),
    ),
  );
}
function decision(t, ctx, reader = null) {
  const scope = t.state === "SCOPE",
    archive = t.state === "REVIEWED",
    review = roles[t.state];
  const comment = input("选填，请勿粘贴原始数据");
  comment.maxLength = 200;
  const checks = scope
    ? [
        tick(
          t.rules
            ? "已核对本批用途、分类和分级范围、逐项必要性与处理方式。"
            : "已核对本批用途、数据范围、逐项必要性与处理方式。",
        ),
      ]
    : t.checks.map((k) => tick(checkNames[k]));
  const vin = scope && declaredVin(t.plan)?.vin_definition;
  if (vin)
    checks.push(
      tick("我已单独核对合并工单第 " + vin.column + " 列的来源定义，确认其为车辆识别代号（VIN）。"),
    );
  const body = el(
    "div",
    "decisionbox",
    rowHead(
      archive ? "内部归档" : scope ? "确认处理范围" : review,
      archive ? "归档后关闭原件与副本预览" : "签署账号 · " + ctx.status.me.id,
    ),
    ...checks.map((x) => x.box),
  );
  const approve = button(
    scope ? "确认并处理" : archive ? "完成归档" : "通过" + review,
    async () => {
      if (review && $("desk").querySelector(".review[data-loading]"))
        throw Error("请等当前内容核验并载入后再复核。");
      if ($("desk").querySelector(".staged")) throw Error("有尚未提交的补框，请先提交或撤回。");
      if (checks.some((c) => !c.i.checked)) throw Error("请完成逐项核对，无法确认时请退回。");
      if (archive) {
        modal(
          "确认内部归档",
          el("p", "", "归档后保留摘要和复核记录，页面将停止提供原件与副本预览。文件仍在本机保存。"),
          "确认归档",
          () => ctx.act(t, "archive", {}),
        );
      } else {
        await ctx.act(t, scope ? "scope" : "review", {
          comment: comment.value.trim(),
          decision: "approve",
          ...(scope ? { confirmed: true } : { checks: t.checks }),
          ...(vin ? { verified_vin_column: vin.column } : {}),
        });
      }
    },
    "primary",
    "check",
  );
  if (reader) reader.bind(approve);
  const reject = button(
    "退回整改",
    () => {
      const location = reader?.locationPicker();
      const reason = select(reasons, scope ? "scope" : "residual"),
        revisionNote = input("请说明需要修改的内容，不填原始值", comment.value);
      revisionNote.maxLength = 200;
      modal(
        "退回整改",
        el(
          "div",
          "stack",
          field("退回原因", reason),
          location?.picker ? field("问题位置", location.picker) : null,
          field("整改意见", revisionNote),
          el("p", "muted", "将保留本次决定和原因。重新提交或补标后，需要重新核对范围和复核。"),
        ),
        "确认退回",
        () =>
          ctx.act(t, scope ? "scope" : "review", {
            comment: revisionNote.value.trim(),
            decision: "reject",
            reason: reason.value,
            ...location?.value(),
          }),
        true,
      );
    },
    "outline",
  );
  body.append(
    el(
      "div",
      "between approvals",
      archive ? el("span", "muted", "归档账号 · " + ctx.status.me.id) : field("审批意见", comment),
      el("div", "row", !archive ? reject : null, approve),
    ),
  );
  return body;
}
function narrow(t, ctx) {
  if (!t.allowed.includes("narrow") || !t.plan.outputs) return null;
  const retained = Object.values(t.plan.outputs)
    .flat()
    .filter((k) => ["model", "note", "fault_alias"].includes(k));
  if (!retained.length) return null;
  return button(
    "收窄范围并重提",
    () => {
      const xs = retained.map((k) => [k, tick("移除" + label(k))]);
      modal(
        "收窄工单范围",
        el(
          "div",
          "stack",
          notice(
            "沿用已提交的原件",
            "仅允许移除可选输出。新版本需要重新确认范围，处理完成后再由两位复核人分别核对。",
          ),
          ...xs.map(([, v]) => v.box),
          el("p", "muted", "原申请人 · " + ctx.status.me.id),
        ),
        "重新提交预检",
        () => {
          const omit = xs.filter(([, v]) => v.i.checked).map(([k]) => k);
          if (!omit.length) throw Error("请至少移除一项可选输出。");
          return ctx.act(t, "narrow", { omit });
        },
      );
    },
    "link",
    "flow",
  );
}
function comparison(t) {
  if (!t.prior || !t.plan.outputs) return null;
  const p = t.prior,
    action = t.events.find(
      (e) => e.generation === t.generation && ["narrow", "correct", "supplement"].includes(e.event),
    );
  if (!action) return null;
  const changes = [];
  if (action.removed) changes.push("已移除" + action.removed.map(label).join("、"));
  if (action.row) changes.push("第 " + action.row + " 行补标" + label(action.label));
  if (action.edits) changes.push(action.asset + " 新增 " + action.edits + " 个补框");
  if (action.fields) changes.push("补充 " + action.fields.length + " 项规则事实");
  const before = p.counts,
    after = t.summary?.counts;
  if (before && after) {
    if (t.kind === "service") {
      for (const name of ["orders", "vehicles", "faults"]) {
        const diff = t.plan.outputs[name].length - p.outputs[name].length;
        if (diff)
          changes.push(
            label(name) + " " + p.outputs[name].length + " → " + t.plan.outputs[name].length + " 列",
          );
      }
      if (["orders", "vehicles", "faults"].every((k) => before[k] === after[k])) changes.push("三表行数不变");
    } else changes.push("实际遮盖 " + before.masks + " → " + after.masks + " 次");
  }
  return notice(
    "V" + p.generation + " → V" + t.generation + " · 变更对比",
    changes.join("，") + "。本轮复核按新版本单独记录。",
  );
}
function planned(t, ctx) {
  const p = t.plan,
    box = el("div", "scope-review");
  if (!p.counts) return box;
  const service = t.kind === "service";
  const adjust = narrow(t, ctx);
  if (adjust)
    box.append(
      el("div", "between adjust", el("span", "muted", "可取消非必要字段，原件无需重新上传。"), adjust),
    );
  box.append(
    el(
      "div",
      "summary-line",
      ...Object.entries(accountRole).map(([role, name]) =>
        el("span", "", name + " ", el("strong", "", t.handlers[role])),
      ),
      el("span", "", "用途 ", el("strong", "", service ? "车机重启复现" : "变道过程复核")),
      el("span", "", "自动分级 ", el("strong", "", t.rules ? "已启用" : "未启用")),
      !service
        ? el(
            "span",
            "",
            "场景 ",
            el("strong", "", p.scene === "product_test" ? "研发设计 · 产品测试" : "联网运行 · 车路感知"),
          )
        : null,
    ),
  );
  if (p.strategy) {
    const values = [];
    if (p.strategy.version) values.push("软件版本保留至次版本");
    if (p.strategy.model_min) values.push("关联车辆少于 " + p.strategy.model_min + " 辆的车型置空");
    box.append(el("p", "note", "结构化列处理 · " + values.join("，") + "。备注另行核对。"));
    if (p.strategy_effects?.length)
      box.append(notice("脱敏策略影响预估", p.strategy_effects.join(""), "amber"));
  }
  if (p.classification) box.append(classification(p.classification));
  if (p.population) box.append(scopeLine(p.population));
  if (t.history && !t.summary) box.append(historyView(t, ctx));
  const scopes = p.grading_scope ? [p.grading_scope, ...(p.grading_scope.additional || [])] : [];
  for (const info of scopes) {
    const labels = [];
    for (const [key, title] of [
      ["direct", "申报事实"],
      ["derived", "汇总台账"],
      ["history", "已确认累计口径"],
      ["measured", "确认统计范围后按本批原件计算"],
      ["copy", "副本单独核实"],
    ]) {
      if (info[key]?.length) labels.push(el("p", "", title + " · " + info[key].join("、")));
    }
    box.append(
      el(
        "div",
        "grade-evidence",
        el(
          "strong",
          "",
          (p.grading_scope.automatic ? "自动匹配 · " : "分级范围 · ") + info.scene + " · " + info.item,
        ),
        el("p", "", info.reference),
        ...labels,
      ),
    );
  }
  if (service) {
    const file = declaredVin(p);
    if (file) {
      const v = file.vin_definition;
      box.append(
        notice(
          "申请人补充了车辆键定义 · 合并工单第 " + v.column + " 列",
          v.format_hits +
            " / " +
            file.rows +
            " 行符合 VIN 格式。申请人声明该列为车辆识别代号。请依据来源定义核对，格式本身不能证明字段含义。",
          "amber",
        ),
      );
    }
    const rows = ["orders", "vehicles", "faults"].map((k) => {
      const est = k === "vehicles" ? p.linked : p.counts[k],
        act = t.evidence?.tables[k];
      return [
        label(k),
        p.counts[k],
        est,
        act ? act.actual_rows : "—",
        el(
          "div",
          "chips",
          p.outputs[k].map((v) => {
            const c = el("span", "chip", label(v));
            c.title = p.necessity[v];
            return c;
          }),
        ),
      ];
    });
    box.append(
      rowHead("申请范围与实际输出", t.evidence ? "字段集合、行数和关联已核对" : "仅纳入工单所关联的车辆"),
      table(["数据表", "输入行", "计划行", "实际行", "保留字段"], rows, "plan"),
      el("p", "note", "车辆与工单使用一致代号。保留的映射可还原关联，副本仍需受控使用。"),
    );
    const need = el(
      "details",
      "fold",
      el("summary", "", "逐项保留依据"),
      table(
        ["字段", "用途"],
        Object.entries(p.necessity).map(([k, v]) => [label(k), v]),
      ),
    );
    box.append(need);
    const cols = el("details", "fold", el("summary", "", "字段识别与处理动作"));
    for (const f of p.receipt || [])
      if (f.annotations) {
        box.append(
          el(
            "p",
            "note",
            (f.key === "sheet" ? "合并工单" : label(f.key)) +
              "第 " +
              f.annotations.columns.join("、") +
              " 列参考了来源字段注释。请核实来源定义。",
          ),
        );
      }
    const positions = p.receipt?.find((item) => item.key === "sheet")?.positions;
    for (const k of ["orders", "vehicles", "faults"]) {
      const matrix = p.columns[k];
      if (!matrix) continue;
      cols.append(
        rowHead(
          label(k),
          positions ? "列号对应标准表，括号内为合并工单原始列号" : "列序号以标准化输入表为准",
        ),
        table(
          ["列", "识别类别", "非空数", "识别依据", "动作", "实际次数"],
          matrix.map((c) => {
            const obs = t.evidence?.tables[k].observed[c.label];
            return [
              positions?.[c.label] ? c.column + "（原表 " + positions[c.label] + "）" : c.column,
              label(c.label),
              c.nonempty,
              fieldEvidence(c),
              label(c.action),
              obs
                ? Object.entries(obs)
                    .map(([name, num]) => label(name) + " " + num)
                    .join(" / ")
                : "—",
            ];
          }),
        ),
      );
    }
    box.append(cols);
  } else {
    box.append(
      rowHead("影像通道与范围", p.outputs.map(label).join("、")),
      table(
        ["文件", "尺寸", "原始通道", "计划帧数", "副本回读", "排除通道"],
        p.assets.map((a) => {
          const info = t.evidence?.channels.assets[a.id],
            tracks = a.inventory.channels;
          const text = (d) =>
            Object.entries(d)
              .map(([k, n]) => label(k) + " × " + n)
              .join("、") || "无";
          return [
            a.id,
            a.width + " × " + a.height,
            text(tracks),
            a.frames,
            info?.readback_frames ?? "—",
            text(Object.fromEntries(Object.entries(tracks).filter(([k]) => k !== t.kind))),
          ];
        }),
      ),
      el(
        "p",
        "note",
        "画面用于核对道路环境与变道过程。人脸和车牌采用实心遮盖。" +
          (t.kind === "video" ? "保留相对时间以核对事件顺序，跨帧补框上限为 4 帧。" : "图片重新编码为 PNG。"),
      ),
    );
    box.append(
      el(
        "details",
        "fold",
        el("summary", "", "通道清单与处理边界"),
        el(
          "p",
          "note",
          "不复制原始音轨、字幕和附加通道。仅核对解析器报告的元数据条目，未逐项识别其内容。编码器可能写入基础容器信息。",
        ),
        table(
          ["编号", "原始元数据", "输出元数据", "输出通道"],
          p.assets.map((a) => {
            const x = t.evidence?.channels.assets[a.id]?.output;
            return [
              a.id,
              a.inventory.metadata_entries,
              x?.metadata_entries ?? "—",
              x ? Object.keys(x.channels).map(label).join("、") : "—",
            ];
          }),
        ),
      ),
    );
  }
  return box;
}
function rules(t, ctx) {
  if (!t.rules || !t.summary) return null;
  const rows = Object.entries(t.summary.rules).map(([name, r]) => [
    contents[name],
    ruleText[r?.state] || "未核对",
    r?.hits.join("、") || "—",
    r?.missing.length ?? 0,
  ]);
  const box = el(
    "section",
    "section",
    rowHead("数据自动分级", "原件和副本分别判断"),
    table(["对象", "状态", "命中", "缺项"], rows),
  );
  if (t.grading?.source) {
    box.append(el("p", "note", t.grading.source.limits));
    for (const k of ["source", "candidate"]) {
      const basis = t.grading[k];
      if (!basis) continue;
      if (basis.observations) box.append(observedPixels(basis, contents[k]));
      for (const item of [basis, ...(basis.additional || [])])
        box.append(basisView(item, contents[k] + "分级依据"));
    }
  }
  if (rows.some((r) => r[2] !== "—"))
    box.append(
      notice(
        "本轮已命中重要数据条件",
        "已暂停审批。请先核对命中依据并交合规复核人研判。补证仅用于核实其他条件。",
        "amber",
      ),
    );
  if (t.questions.length) box.append(supplements(t, ctx));
  return box;
}
function ledger(t) {
  const p = t.plan;
  const events = t.events.filter((e) => e.generation === t.generation);
  const row = (step, evt, what) => [
    step,
    evt?.actor || (evt ? "本机处理" : "—"),
    evt ? fmt(evt.at, true) : "—",
    evt ? what : "未完成",
  ];
  const request = events.find((e) => ["submitted", "narrow", "correct", "supplement"].includes(e.event));
  const gate = events.findLast((e) => ["confirmed", "scope_return"].includes(e.event));
  const done = events.findLast((e) => e.event === "processed");
  const track = [
    row("申请预检", request, t.kind === "service" ? "复现车机重启" : "复核变道过程"),
    row("范围确认", gate, gate?.event === "confirmed" ? "已确认内部范围" : "退回整改"),
    row("脱敏处理", done, done?.holds?.length ? "回读完成，有阻断项" : "已完成回读"),
  ];
  for (const [code, caption] of Object.entries(roles)) {
    const evt = events.find((e) => e.role === code.toLowerCase() && e.event === "decision");
    track.push(row(caption, evt, decisionText[evt?.decision]));
  }
  track.push(
    row(
      "内部归档",
      events.find((e) => e.event === "archived"),
      "仅限内审",
    ),
  );
  const box = el(
    "section",
    "ledger",
    rowHead("V" + t.generation + " 流程档案", "当前状态 · " + status[t.state][0]),
    table(["环节", "经办账号", "本机时间", "结果"], track),
  );
  const receipts = p.receipt || [];
  if (receipts.length) {
    const evidence = el(
      "details",
      "fold proofs",
      el("summary", "", "输入文件与版本依据 · " + receipts.length + " 份"),
      table(
        ["输入", "大小（字节）", "原始行数", "文件摘要"],
        receipts.map((r) => [
          r.key === "sheet" ? "合并工单" : label(r.key),
          r.bytes.toLocaleString(),
          r.rows ?? "—",
          el("code", "hash", r.sha256),
        ]),
        "proof-table",
      ),
    );
    for (const [k, x] of [
      ["内部确认范围", t.seal],
      ["规则包", p.rule_hash],
      ["脱敏副本版本", t.revision],
    ]) {
      if (x) evidence.append(el("p", "proof", el("strong", "", k), el("code", "hash", x)));
    }
    evidence.append(
      el(
        "p",
        "note",
        "以上均为本机计算的 SHA-256 摘要，便于核对版本。合并工单保留标准化分表。内部记录不能证明授权来源或经办人身份。",
      ),
    );
    box.append(evidence);
  }
  return box;
}
function history(t, ctx) {
  const list = el("ol", "timeline");
  for (const e of [...t.events].reverse()) {
    const who = e.actor || "系统";
    const title =
      e.event === "decision"
        ? roles[e.role.toUpperCase()] + " · " + decisionText[e.decision]
        : events[e.event] || e.event;
    const more = [];
    if (e.assigned) more.push("业务复核人 " + e.assigned.business + "，合规复核人 " + e.assigned.compliance);
    if (e.removed) more.push("移除" + e.removed.map(label).join("、"));
    if (e.reason) more.push(reasons[e.reason]);
    if (e.comment) more.push("意见 · " + e.comment);
    if (e.replacement) more.push("新任务 " + e.replacement.slice(4).toUpperCase());
    if (e.location) more.push("退回位置 · " + positionText(t.kind, e.location));
    if (e.coverage) more.push("本轮已载入 " + loadedText(e.coverage));
    else if (e.opened)
      more.push("历史版本已打开 " + e.opened.length + (t.kind === "service" ? " 张表" : " 份影像"));
    if (e.checks) more.push("已核对 " + e.checks.map((k) => checkNames[k]).join("、"));
    if (e.scale_checked) more.push("已完成规模预警前置核验");
    if (e.restricted) more.push("含受限预警附录");
    if (e.measured) more.push("确认统计范围后计算 " + e.measured.length + " 项");
    if (e.recount?.length) more.push("重新核对 " + e.recount.length + " 项累计统计");
    if (e.history_fields?.length) more.push("采用跨批统计 " + e.history_fields.length + " 项");
    if (e.row) more.push("工单第 " + e.row + " 行 · " + label(e.label));
    if (e.asset || e.table)
      more.push(
        (e.asset || label(e.table)) +
          (e.start != null ? " · 从第 " + (e.start + 1) + (e.asset ? " 帧" : " 行") + "开始" : ""),
      );
    if (e.edits) more.push(e.edits + " 处补框");
    if (e.fields?.length) more.push("已补 " + e.fields.length + " 项事实");
    if (e.seal) more.push("范围摘要 " + e.seal.slice(0, 12));
    if (e.outputs) {
      const items = Array.isArray(e.outputs) ? e.outputs : Object.values(e.outputs).flat();
      more.push("保留 " + [...new Set(items)].map(label).join("、"));
    }
    if (e.revision) more.push("版本摘要 " + e.revision.slice(0, 12));
    if (e.previous) more.push("基于 " + e.previous.slice(0, 12));
    list.append(
      el(
        "li",
        "",
        el(
          "div",
          "between",
          el("strong", "", "V" + e.generation + " · " + title),
          el("time", "", fmt(e.at, true)),
        ),
        el("p", "", who, ...more.map((x) => "　" + x)),
      ),
    );
  }
  const box = el(
    "div",
    "",
    ledger(t),
    rowHead("本机操作记录", "按北京时间倒序 · 经办账号由本机会话记录"),
    list,
  );
  if (t.parent_available)
    box.prepend(
      button("查看原任务 " + t.parent.slice(4).toUpperCase(), () => ctx.open(t.parent), "link", "flow"),
    );
  if (t.allowed.includes("purge"))
    box.append(
      el(
        "div",
        "between cleanup",
        el("p", "muted", "清理会一并删除本机原件、映射、候选版本和操作记录。"),
        button(
          "清理本机任务",
          () => {
            const code = input("输入 " + idLabel(t));
            modal(
              "永久清理这项任务",
              el(
                "div",
                "stack",
                notice("此操作不可撤销", "任务的全部原件、副本、复核记录及受限映射将从工作目录移除。", "red"),
                t.authority
                  ? el(
                      "p",
                      "note",
                      "本任务的历史复核及整改材料也会删除，累计规模将重新核算。单独保存的预警复核历史与补件材料仍会保留。",
                    )
                  : null,
                field("输入任务编号 " + idLabel(t) + " 确认", code),
              ),
              "确认清理",
              async () => {
                if (code.value.trim().toUpperCase() !== idLabel(t)) throw Error("任务编号不一致，未清理。");
                await ctx.act(t, "purge", { confirm: t.id });
              },
              true,
            );
          },
          "outline",
        ),
      ),
    );
  return box;
}
export function progress(m) {
  const host = $("progress");
  if (!host) return;
  const p = m.progress || {},
    label = phaseNames[p.phase] || status[m.state][0];
  const track = el("progress");
  track.setAttribute("aria-label", label);
  const count = ["scan", "mask", "readback"].includes(p.phase) && p.total;
  if (count) {
    track.max = p.total;
    track.value = p.done;
  }
  const info = count
    ? p.done + " / " + p.total + " 帧 · " + Math.floor((100 * p.done) / p.total) + "%"
    : p.phase === "inspect" && p.done
      ? "已读取 " + p.done + " 帧"
      : "";
  host.replaceChildren(el("div", "between", el("strong", "", label), el("span", "muted", info)), track);
}
function pending(t, ctx) {
  const p = el("section", "processing");
  p.id = "progress";
  const note = el(
    "div",
    "",
    p,
    el("p", "muted", "单队列按序处理。进度来自本机工具链，关闭页面不会停止已提交的任务。"),
  );
  if (t.allowed.includes("cancel"))
    note.append(
      button(
        "取消任务",
        () => {
          modal(
            "停止当前任务",
            el("p", "", "工具链会在下一个可中断步骤停止。未完成的副本不会进入复核。"),
            "确认停止",
            () => ctx.act(t, "cancel", {}),
            true,
          );
        },
        "outline",
      ),
    );
  return note;
}
function failure(t, ctx) {
  const e = t.events.findLast((e) => e.reason);
  const feedback = {
    BLOCKED: ["预检需修正", "请按以下提示核对原始表格后重新提交。"],
    FAILED: ["处理未完成", t.error],
    INTERRUPTED: ["上次运行意外中断", "请重新预检并核对本批范围。"],
    INVALID: ["版本核验异常", "原件、处理记录或复核状态已发生变化。已停止提供结果和签署入口。"],
    CANCELLED: ["任务已取消", "本次处理已停止，可重新预检后再确认。"],
    RETURNED: [
      "已退回整改",
      [
        e?.location ? positionText(t.kind, e.location) : null,
        reasons[e?.reason] || "请核对原件与处理范围",
        e?.comment,
      ]
        .filter(Boolean)
        .join("。"),
    ],
  };
  const [head, body] = feedback[t.state];
  const block = el("div", "stack", notice(head, body, t.state === "INVALID" ? "red" : "amber"));
  for (const issue of t.plan.issues || []) block.append(el("p", "issue", issue));
  if (t.plan.unsupported_notes?.length) {
    const types = t.plan.unsupported_notes.map((k) =>
      k === "other_document" ? "其他证件号码" : "支付或银行账号",
    );
    block.append(
      el(
        "p",
        "note",
        "疑似包含" + types.join("、") + "。当前规则不支持处理，请移除备注或核实来源后重新提交。",
      ),
    );
  }
  if (t.plan.note_rows?.length)
    block.append(el("p", "muted", "需核对工单行号（最多 100 行）　" + t.plan.note_rows.join("、")));
  const actions = el("div", "row");
  if (t.allowed.includes("retry"))
    actions.append(button("重新预检", () => ctx.act(t, "retry", {}), "outline", "refresh"));
  const revise = narrow(t, ctx);
  if (revise) actions.append(revise);
  if (t.allowed.includes("correct"))
    actions.append(button("查看并补标", () => ctx.view(t, "viewer"), "primary", "eye"));
  if (t.allowed.includes("replace"))
    actions.append(button("关联新申请", () => ctx.create(t.kind, false, t), "outline", "plus"));
  block.append(actions);
  return block;
}
function summary(t, ctx) {
  const s = t.summary,
    service = t.kind === "service";
  if (!s) return null;
  const elms = el("div", "summary");
  if (t.plan.classification) elms.append(classification(t.plan.classification, t));
  if (t.history) elms.append(historyView(t, ctx));
  if (service) {
    const u = t.evidence.utility;
    elms.append(
      rowHead("回读与关联核对", "已按申请范围比对"),
      el(
        "div",
        "utility",
        el("div", "", icon("check"), u.linked_orders + " 条工单可关联车辆"),
        el("div", "", icon("check"), u.fault_events + " 条故障可回查工单"),
        el("div", "", icon("check"), u.vehicles_with_multiple_orders + " 台车辆关联多张工单"),
        el("div", "", icon("check"), "已知敏感值回查通过"),
      ),
    );
    elms.append(el("p", "note", "自动回查只覆盖已知值和现有规则，请另行核对备注、上下文及关联还原风险。"));
  } else {
    const flagged = Object.entries(cues).filter(([k]) => s.cues[k] > 0);
    elms.append(
      rowHead("影像核查提示", "同一帧可有多项提示"),
      el(
        "div",
        "cuegrid",
        ...(flagged.length
          ? flagged.map(([k, text]) => {
              const p = el("progress");
              p.max = s.counts.frames;
              p.value = s.cues[k];
              return el(
                "div",
                "",
                el(
                  "div",
                  "between",
                  text,
                  el("strong", "", s.cues[k] + (t.kind === "image" ? " 张" : " 帧")),
                ),
                p,
              );
            })
          : [el("p", "muted", "未触发现有复检提示，仍需人工查看副本。")]),
      ),
      el(
        "p",
        "note",
        "检测框按帧计数，同一目标可能多次出现。自动检测不覆盖画面中的全部文字、位置和敏感场景。",
      ),
    );
  }
  elms.append(
    rowHead("双人复核", t.rules ? "已启用自动分级" : "未启用自动分级"),
    el(
      "div",
      "decisions",
      Object.entries(s.reviews).map(([k, v]) =>
        el(
          "div",
          "between",
          el("span", "", roles[k.toUpperCase()]),
          el("strong", "", v === "pending" && t.state === "HOLD" ? "暂停" : decisionText[v]),
        ),
      ),
    ),
  );
  const policy = rules(t, ctx);
  if (policy) elms.append(policy);
  return elms;
}
export function downloadReport(t, ctx, includeProgress = false) {
  const progress = progressOption(t, includeProgress);
  const option = t.scale_review?.items?.length ? tick("附带受限预警明细，仅供本人核对") : null;
  option?.box.classList.add("scale-option");
  modal(
    "下载内审报告",
    el(
      "div",
      "stack",
      el("strong", "", title(t) + " · " + idLabel(t) + " · V" + t.generation),
      el(
        "p",
        "",
        "报告包含本轮范围、实际处理、规则核对、审批期间的退回与修正、双人复核进度和版本摘要。不会附带原件、副本、经办账号或自由填写的意见。",
      ),
      t.scale_review
        ? el("p", "", "默认只记录合规通过和归档时的预警复核状态，不包含预警单号、累计规模和具体处置结论。")
        : null,
      progress?.content,
      t.impact?.unavailable ? el("p", "note", "跟进记录暂时无法核验，本次下载不含后续整改进展。") : null,
      option?.box,
      option
        ? el(
            "p",
            "note",
            "勾选后另附预警单号、触发值、处置依据与结论，以及当时已生成的同版单张报告编号和摘要。请单独保管，勿转发给其他任务参与人。",
          )
        : null,
      notice(
        "仅限内部留存",
        "下载的 Markdown 文件需单独保管。清理工作台任务时，已下载的文件不会一并删除。",
        "amber",
      ),
    ),
    "下载 Markdown",
    async () => {
      const fields = { ...(option?.i.checked ? { include_scale: true } : {}), ...progress?.fields() };
      const report = await ctx.act(t, "report", fields);
      if (!report) return;
      downloadMarkdown(report);
      if (fields.include_remediation) {
        toast("已生成含整改进展的副本，原归档报告保持不变。");
        await ctx.open(t.id, false, "remediation");
      } else toast("已生成内审报告，请在浏览器下载记录中查看。");
    },
  );
}
function noticeFor(t, ctx) {
  if (t.superseded_by)
    return notice(
      "已关联新申请",
      t.superseded_by_available === false
        ? "本次记录仅供回溯，关联的新任务已不可用。"
        : "本次记录仅供回溯，新任务将独立完成复核。",
      "blue",
      t.superseded_by_available ? button("查看新申请", () => ctx.open(t.superseded_by), "outline") : null,
    );
  if (t.state !== "ARCHIVED" && t.handler && !t.mine && !problems.includes(t.state))
    return notice(
      "等待" + accountRole[t.handler_role] + " " + t.handler + " 办理",
      "当前环节为“" + t.step + "”。状态更新后会自动显示在此处。",
      "blue",
      t.allowed.includes("preview")
        ? button("查看脱敏结果", () => ctx.view(t, "viewer"), "outline", "eye")
        : null,
    );
  if (t.state === "SCOPE")
    return notice("请核对使用范围", "确认申报与实际输入、必要字段和处理动作一致后，再启动本机脱敏。");
  if (roles[t.state])
    return notice(
      "请完成" + roles[t.state],
      t.state === "BUSINESS"
        ? "检查脱敏后能否完成原用途。如发现误遮、漏遮或缺少内容，请注明原因并退回申请人。"
        : "核对保留范围与敏感残留，必要时查看原件。请确认处理边界后再提交意见。",
      "blue",
      button("查看脱敏结果", () => ctx.view(t, "viewer"), "primary", "eye"),
    );
  if (t.state === "HOLD") {
    const reason = (key) => {
      const rule = t.summary.rules[key];
      const details = [];
      if (rule?.hits.length) details.push("命中 " + rule.hits.join("、"));
      if (rule?.missing.length) details.push("待补证 " + rule.missing.length + " 项");
      return contents[key] + (details.join("，") || "分级待核查");
    };
    const why = {
      SOURCE_RULE: reason("source"),
      CANDIDATE_RULE: reason("candidate"),
      GAP_CHECK: "断检或跨帧补框待核对",
      RESIDUAL_CHECK: "副本疑似残留",
      JURISDICTION_CHECK: "适用地区待核实",
    };
    return notice(
      "已暂停签署",
      t.summary.holds.map((k) => why[k] || k).join("，") + "。请查看副本或补充依据。",
      "amber",
      button("关联新申请", () => ctx.create(t.kind, false, t), "outline"),
    );
  }
  if (t.state === "ARCHIVED")
    return notice(
      "已完成内部归档",
      "保留当前版本的摘要和复核记录。原件及副本仍保存在本机，未进行对外传输。",
      "green",
      t.allowed.includes("report")
        ? button("下载内审报告", () => downloadReport(t, ctx), "outline", "file")
        : null,
    );
  if (t.state === "REVIEWED")
    return notice("双人复核已完成", "当前范围和版本已经核对。归档前仍可查看副本。", "green");
  return null;
}
export function workflow(t, ctx, choice = null) {
  const host = $("desk"),
    main = el("div", "panel");
  const tabs = { overview: "复核摘要" };
  if (t.impact?.remediation) tabs.remediation = "整改记录";
  if (t.summary && t.allowed.includes("preview")) tabs.viewer = "脱敏结果";
  if (t.plan.counts && t.state !== "SCOPE") tabs.scope = "范围对账";
  tabs.history = "操作记录";
  if (t.summary) tabs.json = "接口 JSON";
  const which = Object.hasOwn(tabs, choice) ? choice : "overview";
  const buttons = el(
    "div",
    "tabs",
    Object.entries(tabs).map(([k, v]) => {
      const b = button(
        v,
        () => (["history", "remediation"].includes(k) ? ctx.open(t.id, false, k) : ctx.view(t, k)),
        k === which ? "selected" : "",
        {
          overview: "list",
          remediation: "file",
          viewer: "eye",
          scope: "flow",
          history: "time",
          json: "code",
        }[k],
      );
      b.setAttribute("aria-pressed", String(k === which));
      return b;
    }),
  );
  if (t.state === "SCOPE") buttons.firstChild.lastChild.textContent = "范围确认";
  if (automatic.includes(t.state)) buttons.firstChild.lastChild.textContent = "处理进度";
  host.replaceChildren(
    flowHeader(t),
    steps(stage(t), t.state === "ARCHIVED", problems.includes(t.state) || t.state === "HOLD"),
    buttons,
    main,
  );
  if (which === "remediation") {
    main.append(archiveHistory(t, ctx, () => downloadReport(t, ctx, true)));
    return;
  }
  if (which === "history") {
    main.append(history(t, ctx));
    return;
  }
  if (which === "json") {
    main.append(
      el("p", "note", "仅显示经版本校验的汇总字段，不包含原始数据或人员代号。"),
      el("pre", "", JSON.stringify(t.summary, null, 2)),
    );
    return;
  }
  if (which === "viewer") {
    if (t.scale_review) main.append(taskReview(t, ctx));
    if (t.state === "HOLD") main.append(noticeFor(t, ctx));
    const container = el("div", "review"),
      reader = inspection(t);
    main.append(container);
    viewer(container, t, ctx, reader).catch((e) => {
      if (container.isConnected) container.replaceChildren(notice("预览未完成", e.message, "red"));
    });
    if (t.allowed.includes("review")) main.append(decision(t, ctx, reader));
    return;
  }
  if (which === "scope") {
    const diff = comparison(t);
    if (diff) main.append(diff);
    main.append(planned(t, ctx));
    return;
  }
  if (active(t)) {
    main.append(pending(t, ctx));
    progress(t);
    return;
  }
  const metrics = facts(t),
    banner = noticeFor(t, ctx);
  if (t.impact) main.append(impactPanel(t, ctx));
  if (metrics) main.append(metrics);
  const diff = comparison(t);
  if (diff) main.append(diff);
  if (problems.includes(t.state)) main.append(failure(t, ctx));
  if (banner) main.append(banner);
  if (t.scale_review) main.append(taskReview(t, ctx));
  if (t.state === "SCOPE") main.append(planned(t, ctx));
  if (t.allowed.includes("scope")) main.append(decision(t, ctx));
  if (t.summary) main.append(summary(t, ctx));
  if (t.allowed.includes("archive")) main.append(decision(t, ctx));
}
