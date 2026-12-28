// Work through both paths without granting anyone access to another department's task.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");

module.exports = async function run({
  applicant,
  business,
  compliance,
  login,
  use,
  check,
  layout,
  capture,
  $,
  click,
}) {
  const archives = require("./remediation-report.cjs")({ $, click, layout, capture });
  const other = await login("applicant", 1);
  const independent = await login("compliance", 1);
  async function mine(page) {
    use(page);
    await page.bringToFront();
    await $("#filters button").first().click();
    await $("#refresh").click();
  }
  const row = (label) => $("#tasks .task").filter({ hasText: label });
  const panel = () => $(".task-impact");
  const verifyScope = async () => {
    await $(".impact-summary").waitFor();
    assert.equal(await $(".impact-row").count(), 2);
    assert.doesNotMatch(
      await $(".impact-summary").innerText(),
      /apply0|biz0|audit0|vdc-|ZZZ900|990000|undefined|NaN/,
    );
  };
  await mine(compliance);
  await $("#tasks .scale-card").click();
  await click("查看本次变化");
  await $(".comparison-moments").waitFor();
  assert.equal(await $(".impact-summary").count(), 1);
  await verifyScope();
  assert.deepEqual(await $(".impact-counts strong").allTextContents(), ["1", "1", "0", "0"]);
  assert.match(await $(".impact-summary").innerText(), /已审批 1 个，已归档 1 个/);
  assert.match(await $(".impact-summary").innerText(), /待补件/);
  assert.match(await $(".impact-summary").innerText(), /待复核/);
  assert.match(await $(".impact-summary").innerText(), /未纳入/);
  await layout();
  await capture("impact-scope");
  await click("定位任务", $(".impact-row").filter({ hasText: "已审批" }));
  await click("查看任务", $(".source-row.is-target"));
  await panel().waitFor();
  assert.match(await panel().innerText(), /原审批已有对应处置依据/);
  assert.match(await panel().innerText(), /重开时达线依据 · 内部管理线 2 人/);
  await click("返回预警详情");
  await verifyScope();
  console.log(
    "PASS historical impact counts, source location, approval stage, scoped return and five widths",
  );

  for (const page of [business, applicant, independent]) {
    await mine(page);
    assert.equal(await row(/历史任务复核|补充任务材料|复核任务补件/).count(), 0);
    assert.equal(await panel().count(), 0);
  }
  const submit = async (comment) => {
    await click("补充任务材料", panel());
    await $("#modal textarea").fill(comment);
    await click("提交材料", $("#modal"));
    await $("#modal").waitFor({ state: "hidden" });
    await panel().waitFor({ state: "detached" });
  };
  await mine(other);
  await row("补充任务材料").click();
  assert.doesNotMatch(
    await panel().innerText(),
    /部门|wrn-|预警单|上次处置|重开|累计|个人信息主体|内部管理线|规模条件/,
  );
  await layout();
  await capture("impact-applicant");
  await submit("本次申请仅用于复现故障");
  await mine(compliance);
  await row("复核任务补件").click();
  await panel().filter({ hasText: "本次申请仅用于复现故障" }).waitFor();
  await click("要求任务补件", panel());
  await $("#modal select").selectOption("basis");
  await click("发送补件要求", $("#modal"));
  await $("#modal").waitFor({ state: "hidden" });
  await mine(other);
  await row("补充任务材料").click();
  await panel().filter({ hasText: "统计依据" }).waitFor();
  await submit("已按本版本说明统计依据");
  await mine(compliance);
  await row("复核任务补件").click();
  await panel().filter({ hasText: "已按本版本说明统计依据" }).waitFor();
  await layout();
  await capture("impact-review");
  await compliance.setViewportSize({ width: 390, height: 880 });
  await capture("impact-mobile");
  await compliance.setViewportSize({ width: 1410, height: 950 });
  const finish = async (value) => {
    await click("完成任务复核", panel());
    await $("#modal select").first().selectOption(value);
    await $("#modal textarea").first().fill("本次历史任务内部意见");
    await check("#modal");
    if (value === "followup") {
      await click("确认办结", $("#modal"));
      await $("#dialog-error").filter({ hasText: "整改要求" }).waitFor({ timeout: 2800 });
      await $("#modal textarea").nth(1).fill("请回查授权到期副本是否已清理");
      await $("#modal .remedy-category select").selectOption("retention", { timeout: 2600 });
    }
    await click("确认办结", $("#modal"));
    await $("#modal").waitFor({ state: "hidden" });
    await panel().filter({ hasText: "任务复核已办结" }).waitFor();
    const previous = panel().locator(".impact-log").filter({ hasText: "已核对的影响依据" });
    await previous.locator("summary").click();
    assert.match(
      await previous.innerText(),
      value === "maintain" ? /复核结论为“维持原审批”/ : /复核结论为“另行整改”/,
    );
  };
  await finish("maintain");
  assert.equal(await row("复核任务补件").count(), 0);
  await row("历史任务复核").click();
  await finish("followup");
  assert.equal(await row("历史任务复核").count(), 0);
  assert.equal(await $("#tasks .scale-card").count(), 1);
  await $("#tasks .scale-card").click();
  await click("查看本次变化");
  await verifyScope();
  assert.match(await $(".impact-summary").innerText(), /维持原审批/);
  assert.match(await $(".impact-summary").innerText(), /另行整改/);
  await click("导出复核报告");
  const [download] = await Promise.all([
    compliance.waitForEvent("download"),
    click("下载 Markdown", $("#modal")),
  ]);
  const text = await fs.readFile(await download.path(), "utf8");
  assert.match(text, /历史任务影响/);
  assert.match(text, /维持原审批/);
  assert.match(text, /另行整改/);
  assert.match(text, /整改跟进/);
  assert.match(text, /待整改 1 个/);
  assert.doesNotMatch(text, /回查授权到期副本/);
  assert.doesNotMatch(
    text,
    /本次历史任务内部意见|已按本版本说明|仅用于复现故障|vdc-|ZZZ900|990000|apply0|biz0|audit0/,
  );
  await $("#modal").waitFor({ state: "hidden" });
  console.log(
    "PASS task-only material, extra request, two independent outcomes, no duplicate todos or sensitive report text",
  );
  await click("完成复核");
  await $("#modal select").selectOption("verified");
  await $("#modal .case-comment").fill("核对本轮演练");
  await check("#modal");
  await click("确认处理", $("#modal"));
  await $("#modal").waitFor({ state: "hidden" });
  await click("查看历史任务影响");
  await verifyScope();
  assert.deepEqual(await $(".impact-counts strong").allTextContents(), ["0", "0", "0", "2"]);
  assert.match(await $(".impact-summary").innerText(), /待跟进 1 个/);
  assert.match(await $(".impact-summary").innerText(), /待整改/);
  assert.match(await $(".impact-summary").innerText(), /另行整改/);
  assert.equal(await $("#tasks .scale-card").count(), 0);
  await layout();
  console.log("PASS closed review retains historical outcomes and pending remediation");

  const remedy = () => $(".remediation");
  const stable = async (status) => {
    await $("#modal").waitFor({ state: "hidden" });
    await remedy().filter({ hasText: status }).waitFor();
  };
  const visible = async (page, step) => {
    await mine(page);
    await row(step).first().waitFor();
    assert.equal(await row(step).count(), 1);
    await row(step).click();
    await remedy().waitFor();
    assert.doesNotMatch(await remedy().innerText(), /undefined|NaN|wrn-/);
  };
  for (const page of [business, other, independent]) {
    await mine(page);
    assert.equal(await row(/整改/).count(), 0);
    assert.equal(await remedy().count(), 0);
  }
  await visible(applicant, "提交整改材料");
  assert.equal(await panel().count(), 0);
  assert.match(await remedy().innerText(), /请回查授权到期副本/);
  assert.doesNotMatch(await remedy().innerText(), /内部意见|部门|累计|预警单|个人信息主体/);
  await archives.archive();
  await click("提交整改材料", remedy());
  await click("确认提交", $("#modal"));
  await $("#dialog-error").filter({ hasText: "填写说明" }).waitFor();
  await $("#modal textarea").fill("已检查到期副本");
  await $("#modal input[type=file]").setInputFiles({
    name: "原始材料名.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("本次核验仅保留摘要\n已移除过期文件"),
  });
  await click("确认提交", $("#modal"));
  await stable("待验收");
  assert.equal(await row("提交整改材料").count(), 0);
  await archives.pending();
  await visible(compliance, "整改验收");
  assert.match(await remedy().innerText(), /已检查到期副本/);
  await remedy().locator(".case-attachment summary").click();
  assert.match(await remedy().innerText(), /已移除过期文件/);
  assert.doesNotMatch(await remedy().innerText(), /原始材料名/);
  await layout();
  await capture("remedy-check");
  await click("退回整改", remedy());
  await $("#modal textarea").fill("请补充回查结果");
  await $("#modal .remedy-category select").selectOption("verification");
  await click("确认退回", $("#modal"));
  await stable("已退回待整改");
  assert.equal(await row("整改验收").count(), 0);
  await visible(applicant, "重新提交整改材料");
  assert.match(await remedy().innerText(), /请补充回查结果/);
  assert.match(await remedy().innerText(), /请回查授权到期副本/);
  assert.doesNotMatch(await remedy().innerText(), /内部意见/);
  await layout();
  await capture("remedy-returned");
  await applicant.setViewportSize({ width: 390, height: 880 });
  await capture("remedy-mobile");
  await applicant.setViewportSize({ width: 1410, height: 950 });
  await click("重新提交整改材料", remedy());
  await $("#modal textarea").fill("已抽查确认无残留");
  await click("确认提交", $("#modal"));
  await stable("待验收");
  console.log("PASS isolated task remedy, UTF-8 attachment, return and resubmission at five widths");
  await visible(compliance, "整改验收");
  assert.match(await remedy().innerText(), /已抽查确认无残留/);
  await click("验收通过", remedy());
  await $("#modal textarea").fill("内部验收结论");
  await click("确认验收", $("#modal"));
  await $("#dialog-error").filter({ hasText: "核对" }).waitFor();
  await check("#modal");
  await click("确认验收", $("#modal"));
  await stable("已验收");
  assert.equal(await row("整改验收").count(), 0);
  assert.match(await remedy().innerText(), /内部验收结论/);
  assert.equal(await remedy().locator(".case-attachment").count(), 1);
  await capture("remedy-complete");
  await archives.accepted();
  await panel().locator(".impact-log").filter({ hasText: "已核对的影响依据" }).locator("summary").click();
  await click("核对预警", panel());
  await click("查看历史任务影响");
  await verifyScope();
  const summary = await $(".impact-summary").innerText();
  assert.match(summary, /待跟进 0 个/);
  assert.match(summary, /已验收/);
  assert.match(summary, /提交 2 次/);
  assert.match(summary, /退回 1 次/);
  await layout();
  await capture("remedy-summary");
  await click("导出复核报告");
  const [updated] = await Promise.all([
    compliance.waitForEvent("download"),
    click("下载 Markdown", $("#modal")),
  ]);
  const result = await fs.readFile(await updated.path(), "utf8");
  assert.match(result, /已验收 1 个/);
  assert.match(result, /验收通过/);
  assert.match(result, /提交 2 次/);
  assert.match(result, /退回 1 次/);
  assert.doesNotMatch(
    result + summary,
    /请补充回查结果|已抽查确认|已检查到期副本|已移除过期文件|内部验收结论|回查授权到期副本|内部意见|原始材料名/,
  );
  assert.doesNotMatch(text, /验收通过/);
  use(applicant);
  await applicant.bringToFront();
  await $("#refresh").click();
  await $("#refresh:enabled").waitFor();
  await stable("已验收");
  assert.doesNotMatch(await remedy().textContent(), /内部意见|内部验收结论/);
  console.log("PASS accepted once, private notes stay private, closed-case preview and redacted re-export");
  await archives.recovered();
  await mine(business);
  await archives.business();
};
