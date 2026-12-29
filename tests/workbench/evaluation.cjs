const assert = require("node:assert/strict");
const fs = require("node:fs/promises");

module.exports = async function run({ applicant, business, compliance, login, use, capture, media, rules }) {
  for (const p of [applicant, business]) assert(await p.locator("#evaluate").isHidden());
  use(compliance);
  const p = compliance,
    find = (s) => p.locator(s);
  const button = (name, where = ".ev-center") => find(where).getByRole("button", { name, exact: true });
  const choose = (k) => find('.ev-set[data-set="' + k + '"]').click();
  const tab = (k) => find('.ev-tabs [data-tab="' + k + '"]').click();
  const done = async (profile = "current") => {
    await find(".ev-start select").selectOption(profile);
    const posted = p.waitForResponse((r) => r.url().endsWith("/evaluation/run"));
    await button("开始评测").click();
    assert.equal((await posted).status(), 202);
    await find(".ev-start button:enabled").waitFor({ timeout: 90000 });
    await find(".ev-kpis").waitFor({ timeout: 20000 });
    assert.equal(await find(".ev-main .notice.red").count(), 0);
  };
  const width = async (w) => {
    await p.setViewportSize({ width: w, height: w < 600 ? 844 : 920 });
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert(overflow <= 1, "Page overflow at " + w + " by " + overflow);
  };
  await p.click("#evaluate");
  await choose("service");
  await done("reference");
  await done();
  await find(".ev-results").getByText("分类准确率", { exact: true }).waitFor();
  await capture("evaluation-overview");
  await tab("compare");
  await find(".ev-comparison").waitFor();
  assert.match(await find(".ev-body").innerText(), /策略变化/);
  await capture("evaluation-comparison");
  await find(".ev-change.fixed").click();
  await find(".ev-failures tbody").waitFor();
  await button("回查").first().click();
  await find("#modal[open]").waitFor();
  await p.keyboard.press("Escape");
  await button("返回对比").click();
  await tab("bad");
  await find(".ev-failures tbody").waitFor();
  await capture("evaluation-failures");
  await find(".ev-filters input").fill("F0004");
  await button("查询").click();
  await find(".ev-pager").getByText("共 1 个样本", { exact: true }).waitFor();
  await tab("summary");
  await find(".ev-kpis").waitFor();
  const download = p.waitForEvent("download");
  await button("导出指标摘要").click();
  assert.match((await download).suggestedFilename(), /\.md$/);
  for (const w of [1101, 940, 821, 815, 600, 390, 320]) await width(w);
  await width(390);
  await capture("evaluation-mobile");
  const search = p.getByRole("searchbox", { name: "查找测试集" });
  await search.fill("路测");
  await choose("clip");
  await tab("history");
  assert.equal(await search.inputValue(), "路测");
  assert.equal(await find(".ev-set").count(), 2);
  await search.fill("");
  const selectedVisible = () =>
    find(".ev-list").evaluate((list) => {
      const r = list.querySelector('[aria-pressed="true"]').getBoundingClientRect();
      const links = list.getBoundingClientRect();
      return r.left >= links.left - 1 && r.right <= links.right + 1;
    });
  assert(await selectedVisible(), "Active set should remain in view after clearing search");
  await tab("summary");
  assert(await selectedVisible(), "Active set should remain in view after switching tabs");
  await width(1410);
  await choose("service");
  console.log("PASS evaluation role menus, repeat runs, comparison, failures, mobile and summary");
  await button("导入").click();
  await find('#modal input[placeholder*="非敏感"]').fill("工单校验");
  const sample = {
    format: "vdc.eval.v1",
    notes: [
      { text: "回访电话：19900000001。", expect: "redact", spans: [[5, 16, "phone"]] },
      { text: "示例甲来取车", expect: "redact", spans: [[0, 3, "owner_name"]] },
      { text: "邮箱qa@example.orghhh", expect: "redact", spans: [[2, 16, "email"]] },
      { text: "交车点在模拟村36号。", expect: "redact", spans: [[4, 10, "address"]] },
      { text: "欧丽请给我煮一杯咖啡。", expect: "keep", spans: [] },
      { text: "巡检人员青溪王，工号已核对。", expect: "redact", spans: [[4, 7, "owner_name"]] },
      {
        text: "通知王小乙，电话19900000001",
        expect: "redact",
        spans: [
          [2, 5, "owner_name"],
          [8, 19, "phone"],
        ],
      },
    ],
  };
  await find("#modal input[type=file]")
    .first()
    .setInputFiles({
      name: "data.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(sample)),
    });
  await find("#modal input[type=checkbox]").check();
  await button("导入测试集", "#modal").click();
  await find(".ev-head h2")
    .getByText(/工单校验/)
    .waitFor();
  await done("dialogue");
  await done("context");
  await done();
  const privateText = /19900000001|示例甲|模拟村|王小乙|青溪王|欧丽|qa@example/;
  assert.doesNotMatch(await find(".ev-center").innerText(), privateText);
  assert.match(await find(".ev-results").innerText(), /共多遮 3 个字符/);
  await capture("evaluation-dialogue");
  await tab("compare");
  await find(".ev-comparison").waitFor();
  const chosen = await find(".ev-selectors select option:checked").allTextContents();
  assert.match(chosen[0], / · 对话增强 · /);
  assert.match(chosen[1], / · 对话增强 2 · /);
  assert.equal(await find(".ev-comparison .fixed strong").innerText(), "2");
  assert.equal(await find(".ev-comparison .new strong").innerText(), "0");
  assert.match(await find(".ev-body").innerText(), /各类别未全遮情况/);
  assert.match(await find(".ev-body").innerText(), /非敏感字符误遮率/);
  const exported = p.waitForEvent("download");
  await button("导出指标摘要").click();
  const summary = await fs.readFile(await (await exported).path(), "utf8");
  assert.match(summary, /文本误遮率/);
  assert.match(summary, /未全遮 \/ 自动输出实体/);
  assert.doesNotMatch(summary, privateText);
  for (const w of [1000, 600, 390, 320, 1410]) await width(w);
  await capture("evaluation-dialogue-compare");
  await tab("bad");
  await find(".ev-failures tbody").waitFor();
  await button("回查").first().click();
  await find("#modal[open]").waitFor();
  assert.match(await find("#modal").innerText(), /未全遮的标注区间/);
  assert.doesNotMatch(await find("#modal").innerText(), /19900000001|示例甲/);
  await p.keyboard.press("Escape");
  await find(".ev-filters select").first().selectOption("含误遮字符");
  await find(".ev-pager").getByText("共 1 个样本", { exact: true }).waitFor();
  await button("回查").first().click();
  await find("#modal[open]").waitFor();
  const detail = await find("#modal").innerText();
  assert.match(detail, /误遮的原文区间/);
  assert.match(detail, /\[16,19\)/);
  assert.doesNotMatch(detail, privateText);
  await p.keyboard.press("Escape");
  console.log("PASS dialogue mask boundaries, false positives, comparison and private Markdown");
  await tab("summary");
  await button("归档测试集").click();
  await button("归档", "#modal").click();
  await button("恢复测试集").click();
  await button("恢复", "#modal").click();
  await button("归档测试集").waitFor();
  const other = await login("compliance", 1);
  await other.click("#evaluate");
  await other.locator(".ev-set").first().waitFor();
  assert(!/工单校验/.test(await other.locator(".ev-center").innerText()));
  use(compliance);
  await choose("structured");
  await done();
  assert.match(await find(".ev-body").innerText(), /对账通过/);
  console.log("PASS immutable import, private records, archive, restore and structured readback");
  if (rules === "yes") {
    await choose("grading");
    await done();
    await find(".ev-table tbody").waitFor();
    assert.equal(await find(".ev-table tbody tr").count(), 32);
    await capture("evaluation-rules");
    console.log("PASS rule cases");
  }
  if (media === "yes") {
    await choose("photos");
    await done();
    await choose("clip");
    await done("reference");
    await done();
    await find(".ev-results").getByText("车牌漏遮率", { exact: true }).waitFor();
    await capture("evaluation-video");
    console.log("PASS real CPU image and video evaluation");
  }
  await p.click("#home");
  await find(".ev-center").waitFor({ state: "detached" });

  if (rules === "yes") {
    await p.click("#grade");
    const clickGrade = (name) => p.getByRole("button", { name, exact: true }).click();
    await clickGrade("载入分级示例");
    const testCase = find(".grade-case").first(),
      vinCase = find(".grade-case").last();
    const toggleCase = async (item) => {
      if (!(await item.evaluate((el) => el.open))) await item.locator("summary").first().click();
    };
    await toggleCase(testCase);
    const ledger = testCase.locator(".grade-fact").filter({ hasText: "真实环境原始影像累计时长" });
    const selector = ledger.getByLabel("台账统计口径");
    await selector.selectOption("distance");
    const firstAmount = ledger.locator("input[type=number]").first();
    assert.equal(await firstAmount.inputValue(), "");
    await firstAmount.fill("25000000");
    await toggleCase(vinCase);
    const link = vinCase.locator(".grade-fact").filter({ hasText: "结合其他出境信息可识别自然人" });
    await link.getByRole("button", { name: "按关联组核对" }).click();
    await link.getByLabel("有已确认的关联关系").selectOption("true");
    await link.getByLabel("由已核实的结果数推导").check();
    await link.getByLabel("已证实可识别的人数").fill("1");
    await clickGrade("开始分级");
    await find(".grade-output").getByText("下载分级记录", { exact: true }).waitFor();
    const result = await find(".grade-output").textContent();
    assert.match(result, /测试里程.*不能换算/);
    assert.match(result, /按已核实结果数推导/);
    assert.match(result, /命中 VIN/);
    await toggleCase(testCase);
    await selector.selectOption("");
    assert.equal(await firstAmount.inputValue(), "");
    assert.equal(await ledger.getByLabel("已核实统计范围完整").isChecked(), false);
    assert.equal(await find(".grade-output").textContent(), "");
    console.log("PASS ledger unit reset, association counts and independent OPA outcome");
  }

  use(applicant);
  const a = (s) => applicant.locator(s);
  await applicant.click("#new");
  await a("#file-sheet").setInputFiles({
    name: "work-orders.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "工单号,vehicle_id,车型,软件版本,c01\nWO-000001,ZZZ90000000000001,Test-A,1.0.1,19900000001\n",
    ),
  });
  await applicant.getByText("来源字段注释 · 可选", { exact: true }).click();
  const notes = applicant.getByLabel("来源字段注释");
  await applicant.getByLabel("读取来源数据字典").setInputFiles({
    name: "columns.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "\uFEFF表,字段名,字段注释\r\nsheet,vehicle_id,车辆识别代号\r\nsheet,c01,回访电话\r\n",
    ),
  });
  await applicant.waitForFunction(() =>
    document.querySelector(".annotation-input").value.includes("回访电话"),
  );
  await applicant.getByText("结构化脱敏策略 · 可选", { exact: true }).click();
  await a(".scope-box details input").check();
  await a(".scope-box details select").selectOption("2");
  await a(".submitline input").check();
  await applicant.getByRole("button", { name: "检查字段", exact: true }).click();
  await applicant.getByText("字段与关联检查通过", { exact: true }).waitFor();
  await a(".field-check summary").click();
  const output = await a(".field-check").innerText();
  assert.match(output, /泛化至次版本/);
  assert.match(output, /低频车型涉及 1 辆车/);
  assert.match(output, /抑制低频车型/);
  assert.match(output, /注释/);
  assert.doesNotMatch(output, /19900000001|ZZZ900|WO-000001/);
  await capture("evaluation-policy");
  await notes.fill(JSON.stringify({ sheet: { vehicle_id: "VIN后六位" } }));
  assert.equal(await a(".field-check .notice").count(), 0);
  await applicant.getByRole("button", { name: "检查字段", exact: true }).click();
  await a(".field-check .notice").first().waitFor();
  assert.doesNotMatch(await a(".field-check").innerText(), /字段与关联检查通过/);
  console.log("PASS upload annotations, preservation strategy, masked field evidence and conflict handling");
};
