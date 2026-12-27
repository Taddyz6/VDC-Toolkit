// The enterprise fixture is isolated from the personal workbench and all network calls.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
module.exports = async function run({
  applicant,
  business,
  compliance,
  login,
  use,
  inbox,
  see,
  check,
  layout,
  capture,
  $,
  click,
  rules,
  media,
  root,
}) {
  const other = await login("applicant", 1);
  const reviewer = await login("business", 1);
  const independent = await login("compliance", 1);
  for (const page of [applicant, other, business, reviewer]) {
    assert(await page.locator("#alerts").isHidden());
    assert(await page.locator("#audit").isHidden());
  }
  for (const page of [compliance, independent]) {
    use(page);
    assert(await $("#alerts").isVisible());
    await $("#alerts").click();
    await see("累计规模预警");
    await see("暂无已处理批次");
    await layout();
  }
  use(applicant);
  await see("新建处理任务");
  assert.equal(await $("#org-scope").inputValue(), "joint");
  assert.match(await $(".org-intake").innerText(), /售后服务部/);
  assert.doesNotMatch(await $("#desk").innerText(), /研发独立核查|biz02|audit02/);
  use(other);
  await see("新建处理任务");
  const scope = async (page, biz, n, paired, extraPerson = false) => {
    use(page);
    await click("新建任务", page);
    await see("新建处理任务");
    if (paired) {
      await $(".history-intake summary").click();
      await click(n === 1 ? "载入第一批" : "载入第二批");
      await see(n === 1 ? "orders-a.csv" : "orders-b.csv");
    } else {
      const row1 = "order_id,vin,model,version,id_card\n";
      const data = [
        "A01,ZZZ90000000000001,Test-A,1.0,990000199001010017",
        "A02,ZZZ90000000000002,Test-B,1.1,990000199001010025",
        "A03,ZZZ90000000000003,Test-C,1.2,990000199001010033",
      ];
      if (extraPerson) data[0] = "A04,ZZZ90000000000001,Test-A,1.0,990000199001010041";
      await $("#file-sheet").setInputFiles({
        name: "test.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(row1 + data.slice(n - 1, n + 1).join("\n") + "\n"),
      });
    }
    if (n === 2) {
      const choice = page.getByRole("combobox", { name: "合规复核人", exact: true });
      assert.equal(await $("#org-scope").inputValue(), "");
      await $("#org-scope").selectOption("road");
      assert.equal(await choice.inputValue(), "audit02");
      await $("#org-scope").selectOption("joint");
      assert.equal(await choice.inputValue(), "audit01");
      assert.doesNotMatch(await choice.innerText(), /audit02/);
    }
    await layout();
    if (n === 2 && paired) await capture("enterprise-intake");
    await check(".submitline");
    await click("提交预检");
    await see("待确认范围");
    assert.equal(await $(".history-summary").count(), 0);
    const key = await $(".meta span").first().textContent();
    await inbox(biz, key);
    await check(".decisionbox");
    await click("确认并处理");
    if (rules === "yes") {
      await inbox(page, key);
      await see("待核查");
    } else {
      await see("查看脱敏结果");
      use(page);
      await $("#filters button").last().click();
      await $("#tasks .task").filter({ hasText: key }).click();
      await see("查看脱敏结果");
    }
    assert.equal(await $(".history-summary").count(), n === 1 ? 0 : 1);
    if (n === 2) {
      assert.match(await $('[data-scale="vehicles"]').innerText(), /3 台/);
      assert.doesNotMatch(
        await $(".history-summary").innerText(),
        /历史 |跨批重复|重合|手机号|apply01|undefined/,
      );
    }
    return key;
  };
  const first = await scope(applicant, business, 1, true);
  const second = await scope(other, reviewer, 2, true);
  assert.doesNotMatch(await $("#tasks").innerText(), new RegExp(first));
  if (rules === "yes") {
    await $('[data-history="outbound_ytd_people"]').check();
    await $('[data-history="domestic_people"]').check();
    await click("补充已核实事实");
    await check("#modal");
    await click("提交并重新预检", $("#modal"));
    await see("待确认范围");
    assert.match(await $("#desk").innerText(), /企业授权范围 joint/);
    await inbox(reviewer, second);
    await check(".decisionbox");
    await click("确认并处理");
    await see("查看脱敏结果");
  }
  use(compliance);
  await $("#alerts").click();
  await click("刷新预警");
  await $("#alert-sample").click();
  await $('[data-indicator="domestic_people"]').waitFor();
  assert.match(await $('[data-indicator="domestic_people"]').innerText(), /3 人/);
  assert.match(await $(".watch-head").innerText(), /北京时间/);
  assert.equal(await $("#alert-count").textContent(), "0");
  await $("#alert-sample").click();
  await see("暂无已处理批次");
  console.log(
    "PASS enterprise grant selection, separate departments, protected task totals, drills isolated",
  );
  await scope(applicant, business, 1, false);
  await scope(other, reviewer, 2, false);
  use(compliance);
  await compliance.bringToFront();
  // Automatic refresh must discover a risk without assignment, reload or forced refresh.
  await $('[data-indicator="domestic_people"][data-level="reached"]').waitFor({ timeout: 30000 });
  assert.equal(await $("#alert-count").textContent(), "3");
  await $("#tasks .scale-card").nth(1).waitFor({ timeout: 10000 });
  assert.equal(await $("#tasks .task:not(.scale-card)").count(), 0);
  assert.equal(await $("#tasks .scale-card").count(), 2);
  assert.equal(await $("#tasks .scale-card").filter({ hasText: "演练" }).count(), 1);
  await $(".watch-metric .case-link").waitFor();
  assert.equal(await $(".watch-metric .case-link").count(), 1);
  assert.equal(await $('[data-indicator="vehicles"]').getAttribute("data-level"), "near");
  assert.match(await $('[data-indicator="outbound_ytd_people"]').innerText(), /待核实/);
  assert.doesNotMatch(await $("#desk").innerText(), /ZZZ900|990000|apply0|biz0|vdc-|undefined|NaN/);
  await layout();
  await capture("enterprise-alerts");
  await compliance.setViewportSize({ width: 390, height: 860 });
  await capture("enterprise-phone");
  await compliance.setViewportSize({ width: 1410, height: 900 });
  await $('[data-filter="near"]').click();
  assert.equal(await $(".watch-metric").count(), 1);
  await $('[data-filter="near"]').click();
  assert.equal(await $(".watch-metric").count(), 3);
  use(independent);
  await click("刷新预警");
  await see("暂无已处理批次");
  assert.doesNotMatch(await $("#desk").innerText(), /售后与研发|joint/);
  assert.equal(await $("#tasks .scale-card").count(), 0);
  use(compliance);
  await click("返回待办");
  await see("规模预警复核");
  assert.equal(await $("#alert-count").textContent(), "3");
  console.log(
    "PASS read-only enterprise warning badge, threshold separation, mobile and unauthorized scopes",
  );
  await inbox(reviewer, second);
  await click("查看脱敏结果");
  await $(".review:not([data-loading]) .coverage").waitFor();
  const submit = reviewer.getByRole("button", { name: "通过业务复核", exact: true });
  for (let i = 0; i < 5 && (await submit.isDisabled()); i++) {
    await click("下一处未载入");
    await $(".review:not([data-loading]) .coverage").waitFor();
  }
  await check(".decisionbox");
  await click("通过业务复核");
  await inbox(compliance, second);
  await see("待合规复核");
  const banner = $(".task-alert");
  await banner.locator("summary").waitFor({ timeout: 5000 });
  assert.match(await banner.innerText(), /演练.*已达线/);
  assert.match(await banner.innerText(), /内部管理线/);
  await banner.locator("summary").click();
  assert.equal(await banner.locator(".watch-metric").count(), 3);
  assert.doesNotMatch(await banner.innerText(), /待核实|ZZZ900|apply0/);
  await layout();
  await capture("enterprise-review");
  await click("查看脱敏结果");
  await $(".review:not([data-loading]) .coverage").waitFor();
  await $(".approvals input").fill("请核对规模适用范围");
  await banner.locator("summary").click();
  assert.equal(await $(".approvals input").inputValue(), "请核对规模适用范围");
  console.log("PASS compliance sees current scope warnings without losing the review form");
  const approve = compliance.getByRole("button", { name: "通过合规复核", exact: true });
  for (let i = 0; i < 5 && (await $(".coverage:not(.complete)").count()); i++) {
    await click("下一处未载入");
    await $(".review:not([data-loading]) .coverage").waitFor();
  }
  assert(await approve.isDisabled());
  assert.equal(await $(".task-scale .linked-case").count(), 1);
  await $(".task-scale summary").first().click();
  await click("查看预警复核记录", $(".linked-case"));
  await see("规模预警复核");
  const sources = $(".scale-sources");
  const source = $(".source-row");
  const chooseSources = async () => {
    assert.equal(await sources.count(), 1);
    await sources.locator("summary").click();
    await source.first().waitFor({ timeout: 7000 });
    assert.equal(await source.count(), 1);
    assert((await source.innerText()).includes(second));
    assert(!(await sources.innerText()).includes(first));
    assert.doesNotMatch(
      await sources.innerText(),
      /ZZZ900|990000|audit0|biz0|apply0|undefined|NaN|null|hidden-original/,
    );
    assert.match(await sources.innerText(), /仅在可见批次/);
    assert.match(await source.innerText(), /证件号/);
    assert.match(await source.innerText(), /2 人/);
    assert.match(await source.innerText(), /0 人/);
  };
  await chooseSources();
  const code = (await source.innerText()).match(/[A-Z]{4}-[A-Z]{4}-[A-Z]{4}/)?.[0];
  assert(code, "Report alias should match the visible source");
  const comparison = sources.locator(".source-comparison");
  await click("对比统计时点", sources);
  await comparison.locator(".comparison-point").nth(1).waitFor();
  assert.equal(await comparison.locator(".comparison-point").count(), 2);
  assert.match(await comparison.innerText(), /尚无人工处置记录/);
  assert.doesNotMatch(
    await comparison.innerText(),
    /vdc-|apply0|biz0|audit0|ZZZ900|990000|NaN|undefined|null/,
  );
  assert(!(await comparison.innerText()).includes(first));
  await click("收起对比", sources);
  await comparison.waitFor({ state: "hidden" });
  assert.equal(await source.locator(".source-report").count(), 0);
  await click("查看任务", source);
  await see("待合规复核");
  await click("返回预警详情");
  await source.waitFor();
  await click("返回原任务");
  await $(".review:not([data-loading]) .coverage").waitFor();
  assert.equal(await $(".approvals input").inputValue(), "请核对规模适用范围");
  assert(await $(".linked-case").isVisible());
  const [caseResponse] = await Promise.all([
    compliance.waitForResponse((resp) => {
      const url = new URL(resp.url());
      return (
        url.pathname === "/api/tasks" &&
        url.searchParams.get("current")?.startsWith("wrn-") &&
        !url.searchParams.has("after")
      );
    }),
    $(".scale-gate .case-link").click(),
  ]);
  await see("规模预警复核");
  await see("触发依据");
  const fixedTime = await compliance.evaluate(async () => {
    const { fmt } = await import("/static/ui.js");
    return fmt("2025-12-31T16:02:00Z", true);
  });
  assert.equal(fixedTime, "2026-01-01 00:02:00");
  // The inbox shows the last update. The first trigger can be much earlier.
  const { current: shown, tasks: queue } = await caseResponse.json();
  const updated = queue.find((row) => row.id === shown.id).updated;
  const beijing = (value) =>
    new Date(Date.parse(value) + 8 * 3600 * 1000).toISOString().slice(0, 19).replace("T", " ");
  const clock = $("#tasks .selected time");
  assert.equal(await clock.innerText(), beijing(updated).slice(5, 16));
  assert.equal(await clock.getAttribute("datetime"), updated);
  assert.match(await clock.getAttribute("title"), /最近更新/);
  assert.equal((await $(".scale-figure .note").first().innerText()).slice(0, 19), beijing(shown.created));
  assert.match(await $(".scale-cause").innerText(), /内部管理线 3 人/);
  assert.match(await $(".scale-cause").innerText(), /未达到 PI 规模条件/);
  assert.match(await $(".scale-page").innerText(), /演练批次/);
  assert.match(await $(".scale-page").innerText(), /3 人/);
  assert.doesNotMatch(await $(".scale-page").innerText(), /ZZZ900|990000|undefined|NaN|biz0/);
  await layout();
  await capture("scale-review");
  await click("记录意见");
  await $("#modal .case-comment").fill("仅供合规复核的独立意见");
  await click("保存意见", $("#modal"));
  await see("仅供合规复核的独立意见");
  await click("要求补件");
  await $("#modal .case-comment").fill("请补充核对范围说明");
  await click("发送补件要求", $("#modal"));
  await see("等待补充材料");
  assert.equal(await compliance.getByRole("button", { name: "完成复核", exact: true }).count(), 0);
  use(applicant);
  await $("#refresh").click();
  assert.equal(await $("#tasks .scale-card").count(), 0);
  use(other);
  await $("#filters button").first().click();
  await $("#tasks .scale-card").click({ timeout: 14000 });
  await see("请补充核对范围说明");
  assert.equal(await $(".scale-page .case-report").count(), 0);
  assert.equal(await other.locator(".scale-sources").count(), 0);
  assert.equal(await compliance.locator(".scale-sources").count(), 1);
  assert.doesNotMatch(
    await $(".scale-page").innerText(),
    /内部管理线|独立意见|3 人|个人信息主体|触发依据|audit01/,
  );
  await layout();
  await capture("scale-request");
  await $(".case-comment").fill("已覆盖当期两部门台账");
  await $(".case-file").setInputFiles({
    name: "non-text.txt",
    mimeType: "text/plain",
    buffer: Buffer.from([0xff, 0xd8, 0xfe]),
  });
  await click("提交补充材料");
  await $("#toast").filter({ hasText: "UTF-8" }).waitFor();
  assert.equal(await $(".case-comment").inputValue(), "已覆盖当期两部门台账");
  await $(".case-file").setInputFiles({
    name: "hidden-original.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("已按有效标识去重。\n已复核所属范围。"),
  });
  await click("提交补充材料");
  await $("#tasks .scale-card").waitFor({ state: "detached" });
  use(compliance);
  await compliance.bringToFront();
  await see("已覆盖当期两部门台账");
  await $(".case-attachment summary").click();
  assert.match(await $(".case-attachment").innerText(), /已按有效标识去重/);
  assert.doesNotMatch(await $(".case-attachment").innerText(), /hidden-original/);
  await layout();
  await capture("scale-recheck");
  await click("完成复核");
  await $("#modal select").selectOption("verified");
  await $("#modal .case-comment").fill("已核对台账并记录处置");
  await check("#modal");
  await click("确认处理", $("#modal"));
  // The case can render its decision behind the dialog before the server's
  // refreshed inbox arrives. The dialog closes only after both have completed.
  await $("#modal").waitFor({ state: "hidden" });
  await see("已核对台账并记录处置");
  assert.equal(await $("#tasks .scale-card").count(), 1);
  assert.equal(await $("#tasks .scale-card").filter({ hasText: "演练" }).count(), 0);
  await capture("scale-complete");
  await click("返回原任务");
  await see("待合规复核");
  await $(".review:not([data-loading]) .coverage").waitFor();
  assert.equal(await $(".approvals input").inputValue(), "请核对规模适用范围");
  assert(await approve.isEnabled());
  await check(".decisionbox");
  await click("通过合规复核");
  await see("待归档");
  assert.equal(await $("#tasks .scale-card").count(), 1);
  console.log(
    "PASS trigger, owner-only notes, scoped evidence request, UTF-8 attachment, final decision and same-scope approval gate",
  );
  const reviewReport = async (label, multi) => {
    await click(label);
    const dialog = $("#modal");
    await dialog.waitFor();
    assert.match(await dialog.innerText(), /不含.*意见.*附件/);
    assert.match(await dialog.innerText(), /批次代号/);
    assert.match(await dialog.innerText(), /去重/);
    const [download] = await Promise.all([
      compliance.waitForEvent("download"),
      click("下载 Markdown", dialog),
    ]);
    assert.match(download.suggestedFilename(), /^sra-[a-f0-9]{16}\.md$/);
    const md = await fs.readFile(await download.path(), "utf8");
    assert.match(md, /规模预警复核报告 · 演练批次/);
    assert.match(md, /内部管理线 3 人/);
    assert.match(md, /已核实并处置/);
    assert.match(md, /发起补件 1 次/);
    assert.match(md, /记录复核意见 2 条/);
    assert.match(md, multi ? /最近处置日期/ : /单张预警单/);
    assert.match(md, /统计时点对比/);
    assert.match(md, /批次来源与去重明细/);
    assert.match(md, /批次变化与累计影响/);
    assert(md.includes(code));
    assert(!md.includes(first) && !md.includes(second) && !md.includes("vdc-"));
    assert.deepEqual([...new Set(md.match(/[A-Z]{4}-[A-Z]{4}-[A-Z]{4}/g))], [code]);
    assert.doesNotMatch(
      md,
      /正式批次|audit0|apply0|biz0|ZZZ900|990000|独立意见|核对范围说明|有效标识去重|已核对台账并记录处置|hidden-original/,
    );
    await dialog.waitFor({ state: "hidden" });
    return md;
  };
  await $("#audit").click();
  await see("历史预警");
  await $('.audit-entry[data-state="SCALE_REVIEW"]').waitFor();
  assert.equal(await $(".audit-entry").count(), 1);
  await click("演练批次");
  await $('.audit-entry[data-state="SCALE_CLOSED"]').waitFor();
  assert.equal(await $(".audit-entry").count(), 1);
  await $("#audit-scope").selectOption("joint");
  assert.equal(await $("#audit-scope option").count(), 2);
  await $("#audit-scene").selectOption("product_test");
  await click("查询预警");
  await see("没有符合条件的预警");
  assert(await $(".audit-export").isDisabled());
  await $("#audit-scene").selectOption("service");
  await $("#audit-state").selectOption("SCALE_CLOSED");
  await $("#audit-by").selectOption("resolved");
  await $("#audit-start").fill("2001-01-01");
  await $("#audit-end").fill("2000-01-01");
  await click("查询预警");
  await see("起始日期不能晚于结束日期。");
  await $("#audit-end").fill("2099-12-31");
  await click("查询预警");
  await $(".audit-entry").waitFor();
  assert.doesNotMatch(
    await $(".audit-entry").innerText(),
    /独立意见|已核对台账并记录处置|有效标识去重|hidden-original/,
  );
  await layout();
  await capture("audit-history");
  await compliance.setViewportSize({ width: 390, height: 860 });
  await capture("audit-mobile");
  await compliance.setViewportSize({ width: 1410, height: 950 });
  const groupMarkdown = await reviewReport("导出查询结果", true);
  await $(".audit-entry button").click();
  await see("触发依据");
  await see("仅供合规复核的独立意见");
  await see("已核对台账并记录处置");
  await $(".case-attachment summary").click();
  assert.match(await $(".case-attachment").innerText(), /已按有效标识去重/);
  const caseMarkdown = await reviewReport("导出复核报告", false);
  await $(".case-receipts summary").filter({ hasText: "2 次" }).waitFor();
  await $(".case-receipts summary").click();
  assert.match(await $(".case-receipts").innerText(), /SHA-256/);
  const transfers = [];
  const record = (req) => {
    if (req.method() !== "GET") transfers.push(req.method());
  };
  compliance.on("request", record);
  const verify = async (text, expected) => {
    await $(".verify-report input").setInputFiles({
      name: "ignored-local-name.md",
      mimeType: "text/markdown",
      buffer: Buffer.from(text),
    });
    await $(".verify-report [role=status]").filter({ hasText: expected }).waitFor();
    assert.doesNotMatch(await $(".verify-report").innerText(), /ignored-local-name/);
  };
  await verify(groupMarkdown, groupMarkdown.match(/sra-[a-f0-9]{16}/)[0]);
  await verify(caseMarkdown + "x", "未匹配");
  await verify(caseMarkdown, caseMarkdown.match(/sra-[a-f0-9]{16}/)[0]);
  compliance.off("request", record);
  assert.equal(transfers.length, 0);
  await layout();
  await capture("audit-case");
  await chooseSources();
  await click("对比统计时点", sources);
  const moments = comparison.locator(".comparison-point");
  await moments.nth(2).waitFor();
  assert.equal(await moments.count(), 3);
  const selected = comparison.locator('.comparison-point[aria-current="step"]');
  assert.equal(await selected.count(), 1);
  assert.match(await selected.innerText(), /当前/);
  assert.match(await comparison.innerText(), /触发时/);
  assert.match(await comparison.innerText(), /处置时/);
  assert.match(await comparison.innerText(), /当前/);
  assert.match(await comparison.innerText(), /仅在可见批次/);
  assert.doesNotMatch(await comparison.innerText(), /vdc-|NaN|undefined|null|独立意见|有效标识/);
  await layout();
  await capture("report-comparison");
  await compliance.setViewportSize({ width: 390, height: 875 });
  assert.equal(await compliance.evaluate(() => innerWidth), 390);
  await capture("report-comparison-mobile");
  await moments.first().click();
  assert.equal(await sources.locator("select").inputValue(), "1");
  assert.match(await selected.innerText(), /触发时/);
  if (rules === "yes") {
    // The second task was resubmitted after this trigger. Never substitute V2 for V1.
    await sources.getByText(/当前没有同时满足任务权限/).waitFor();
    assert.equal(await source.count(), 0);
    assert(!(await $(".source-results").innerText()).includes(code));
    assert.match(caseMarkdown, /无可核对批次/);
    assert.match(caseMarkdown, /无法核对批次变化/);
  } else {
    await source.waitFor();
    assert((await source.innerText()).includes(code));
  }
  await moments.nth(1).click();
  assert.match(await selected.innerText(), /处置时/);
  await source.waitFor();
  assert((await source.innerText()).includes(code));
  await moments.last().click();
  assert.match(await selected.innerText(), /当前/);
  await source.waitFor();
  assert.equal(await sources.locator("select").inputValue(), "0");
  await compliance.setViewportSize({ width: 1410, height: 950 });
  await click("收起对比", sources);
  console.log("PASS report timeline, matching scoped aliases, both downloads, read-only preview and mobile");
  const point = sources.locator("select");
  const last = await point.locator("option").last().getAttribute("value");
  assert.notEqual(last, "0");
  await point.selectOption(last);
  await source.waitFor();
  await click("查看任务", source);
  await see("待归档");
  await click("返回预警详情");
  await source.waitFor();
  assert.equal(await point.inputValue(), last);
  await click("返回历史预警");
  await $(".audit-entry").waitFor();
  assert.equal(await $("#audit-state").inputValue(), "SCALE_CLOSED");
  assert.equal(await $("#audit-end").inputValue(), "2099-12-31");
  await $("#audit-start").fill("2002-01-01");
  assert(await $(".audit-export").isDisabled());
  use(independent);
  await $("#audit").click();
  await see("没有符合条件的预警");
  assert.doesNotMatch(await $("#desk").innerText(), /joint|联合核查|复核意见甲/);
  await click("演练批次");
  await see("没有符合条件的预警");
  assert.equal(await $(".audit-entry").count(), 0);
  assert.equal(await $("#audit-scope option").count(), 2);
  use(compliance);
  console.log(
    "PASS review history filters, paging safety, single and filtered Markdown downloads, private receipts, separate scopes",
  );
  await inbox(other, second);
  await see("完成归档");
  assert.match(await $(".task-scale").innerText(), /已处理/);
  assert.equal(await $(".linked-case").count(), 0);
  await click("完成归档");
  await click("确认归档", $("#modal"));
  await $("#modal").waitFor({ state: "hidden" });
  await see("已完成内部归档");
  const downloadInternal = async (withDetails, mayInclude = false) => {
    await click("下载内审报告");
    const dialog = $("#modal");
    const option = dialog.locator(".scale-option input");
    assert.equal(await option.count(), mayInclude ? 1 : 0);
    if (mayInclude) {
      assert(!(await option.isChecked()));
      if (withDetails) await option.check();
    }
    if (withDetails) await capture("task-export");
    const [file] = await Promise.all([
      dialog.page().waitForEvent("download"),
      click("下载 Markdown", dialog),
    ]);
    await dialog.waitFor({ state: "hidden" });
    assert.equal(file.suggestedFilename().includes("-scale.md"), withDetails);
    const content = await fs.readFile(await file.path(), "utf8");
    assert.match(content, /关联预警复核/);
    assert.match(content, /关联预警已处理/);
    assert.doesNotMatch(
      content,
      /独立意见|核对范围说明|有效标识去重|已核对台账并记录处置|audit0|apply0|biz0|ZZZ900|990000|hidden-original|undefined|NaN/,
    );
    if (!withDetails) assert.doesNotMatch(content, /内部管理线|已核实并处置|sra-|wrn-/);
    return content;
  };
  const ordinary = await downloadInternal(false);
  const openArchive = async (page) => {
    use(page);
    await $("#filters button").last().click();
    await $("#tasks .task").filter({ hasText: second }).click();
    await see("已完成内部归档");
  };
  await openArchive(reviewer);
  assert.equal(await $(".linked-case").count(), 0);
  assert.equal(await downloadInternal(false), ordinary);
  await openArchive(compliance);
  await $(".task-scale details > summary").first().click();
  const linked = $(".linked-case");
  assert.equal(await linked.count(), 1);
  const excerpt = await linked.innerText();
  assert.match(excerpt, /触发依据/);
  assert.match(excerpt, /已核实并处置/);
  assert.match(excerpt, /内部管理线 3 人/);
  const caseId = caseMarkdown.match(/wrn-[a-f0-9]{16}/)[0];
  const receipt = caseMarkdown.match(/sra-[a-f0-9]{16}/)[0];
  assert(excerpt.includes(receipt));
  assert.doesNotMatch(excerpt, /独立意见|有效标识去重|hidden-original|apply0|biz0/);
  assert.equal(await linked.locator(".verify-report input").count(), 1);
  compliance.on("request", record);
  await verify(groupMarkdown, "未匹配");
  await verify(caseMarkdown, receipt);
  compliance.off("request", record);
  assert.equal(transfers.length, 0);
  await layout();
  await $("#toast").waitFor({ state: "hidden" });
  await capture("task-linked");
  await compliance.setViewportSize({ width: 390, height: 875 });
  await capture("task-linked-mobile");
  await compliance.setViewportSize({ width: 1410, height: 950 });
  await click("查看预警复核记录", linked);
  await see("规模预警复核");
  await see(caseId.slice(4).toUpperCase());
  await see("已核对台账并记录处置");
  await chooseSources();
  assert.equal(await source.locator(".source-report").count(), 1);
  await layout();
  await capture("case-sources");
  await compliance.setViewportSize({ width: 390, height: 875 });
  await capture("case-sources-mobile");
  assert(await $(".scale-heading h2").evaluate((node) => node.offsetHeight < 40));
  assert(await $(".scale-heading .grow").evaluate((node) => node.offsetWidth > 235));
  await compliance.setViewportSize({ width: 1410, height: 950 });
  await click("内审报告", source);
  await $("#modal .scale-option input").waitFor();
  assert(!(await $("#modal .scale-option input").isChecked()));
  const [viaCase] = await Promise.all([
    compliance.waitForEvent("download"),
    click("下载 Markdown", $("#modal")),
  ]);
  await $("#modal").waitFor({ state: "hidden" });
  assert.equal(await fs.readFile(await viaCase.path(), "utf8"), ordinary);
  await click("返回预警详情");
  await source.waitFor();
  await click("返回原任务");
  console.log(
    "PASS authorized source drilldown, visible-only overlap, return navigation, guarded report and mobile",
  );
  await see("已完成内部归档");
  assert(await $(".linked-case").isVisible());
  assert.equal(await downloadInternal(false, true), ordinary);
  const extra = await downloadInternal(true, true);
  assert(extra.includes(receipt) && extra.includes(caseId));
  assert(!extra.includes(groupMarkdown.match(/sra-[a-f0-9]{16}/)[0]));
  assert.match(extra, /内部管理线 3 人/);
  assert.match(extra, /已核实并处置/);
  console.log(
    "PASS task-specific basis, protected return, default report for three assignees and restricted appendix with exact version receipt",
  );
  // Formal test records are synthetic. Keep the earlier exercise and both of
  // its archived reports intact while the other case goes through a second round.
  const reviewFormal = async (decision, note) => {
    await click("完成复核");
    await $("#modal select").selectOption(decision);
    await $("#modal .case-comment").fill(note);
    await check("#modal");
    await click("确认处理", $("#modal"));
    await $("#modal").waitFor({ state: "hidden" });
    await see(note);
  };
  await $("#filters button").first().click();
  await $("#tasks .scale-card").click();
  await see("规模预警复核");
  const formalId = await $(".scale-heading .meta span").first().textContent();
  assert.notEqual(formalId, caseId.slice(4).toUpperCase());
  await reviewFormal("verified", "本轮统计已核对");
  await $("#tasks .scale-card").waitFor({ state: "detached" });
  await scope(applicant, business, 1, false);
  use(compliance);
  await compliance.bringToFront();
  await $("#alerts").click();
  await click("刷新预警");
  await $(".watch-metric .case-link").filter({ hasText: "查看处置记录" }).waitFor();
  assert.equal(await $("#tasks .scale-card").count(), 0);
  await scope(applicant, business, 1, false, true);
  use(compliance);
  await compliance.bringToFront();
  await click("刷新预警");
  const repeat = $("#tasks .scale-card").filter({ hasText: formalId });
  await repeat.waitFor({ timeout: 22000 });
  assert.equal(await $("#tasks .scale-card").count(), 1);
  assert.match(await repeat.innerText(), /再次复核/);
  await repeat.click();
  await see(formalId);
  const hint = $(".scale-recheck");
  await hint.waitFor({ timeout: 5000 });
  assert.match(await hint.innerText(), /累计规模增加/);
  assert.match(await hint.innerText(), /上次处置 3 人/);
  assert.match(await hint.innerText(), /重开时 4 人/);
  assert.equal(await $(".scale-event").filter({ hasText: "再次发起复核" }).count(), 1);
  await click("查看本次变化", hint);
  await $(".comparison-point").nth(3).waitFor();
  assert.match(await $(".source-selector select option:checked").innerText(), /重开/);
  assert.equal(await $(".comparison-point").count(), 4);
  const focus = $('.comparison-point[aria-current="step"]');
  assert.equal(await focus.count(), 1);
  assert.match(await focus.innerText(), /第 1 次重开/);
  const selector = $(".source-selector select");
  const reopenedPoint = await selector.inputValue();
  await selector.selectOption("0");
  assert.match(await focus.innerText(), /当前/);
  await selector.selectOption(reopenedPoint);
  assert.match(await focus.innerText(), /第 1 次重开/);
  await $(".comparison-point").filter({ hasText: "第 1 次重开" }).click();
  await $(".source-results").filter({ hasText: "当前没有同时满足" }).waitFor();
  assert.match(await $(".source-selector select option:checked").innerText(), /重开/);
  assert.equal(await $(".source-row").count(), 0);
  assert.doesNotMatch(await $(".scale-body").innerText(), /ZZZ900|990000|undefined|NaN|null|vdc-/);
  await layout();
  await capture("scale-reopened");
  await compliance.setViewportSize({ width: 390, height: 860 });
  await capture("scale-reopened-mobile");
  await compliance.setViewportSize({ width: 1410, height: 950 });
  await reviewFormal("dismissed", "再次核验该统计口径");
  await $(".scale-event").filter({ hasText: "完成预警复核" }).nth(1).waitFor();
  assert.equal(await $("#tasks .scale-card").count(), 0);
  await $("#audit").click();
  await see("历史预警");
  await $('.audit-entry[data-state="SCALE_CLOSED"]').waitFor();
  assert.equal(await $(".audit-entry").count(), 1);
  await click("查看记录", $(".audit-entry"));
  await see(formalId);
  await click("导出复核报告");
  const [rechecked] = await Promise.all([
    compliance.waitForEvent("download"),
    click("下载 Markdown", $("#modal")),
  ]);
  const recheckedText = await fs.readFile(await rechecked.path(), "utf8");
  await $("#modal").waitFor({ state: "hidden" });
  assert.match(recheckedText, /再次复核 1 次，已完成处置 2 次/);
  assert.match(recheckedText, /第 1 次重开/);
  assert.match(recheckedText, /第 2 次处置/);
  assert.match(recheckedText, /上次处置 3 人，重开时 4 人/);
  assert.doesNotMatch(
    recheckedText,
    /演练批次|vdc-|ZZZ900|990000|audit0|biz0|apply0|本轮统计已核对|再次核验该统计口径/,
  );
  use(independent);
  await $("#audit").click();
  await see("历史预警");
  assert.equal(await $(".audit-entry").count(), 0);
  assert(!(await $("#desk").innerText()).includes(formalId));
  console.log(
    "PASS duplicate upload stays closed, unique growth reopens only the assigned case, two reviews and their separately pinned report on desktop and mobile",
  );
  if (media === "yes") {
    use(applicant);
    await click("新建任务", applicant);
    await click("路测图片");
    await $("#file-media").setInputFiles(path.join(root, "sample.png"));
    await applicant.getByRole("combobox", { name: "采集场景", exact: true }).selectOption("product_test");
    await $(".history-intake summary").click();
    await $("#file-collectors").setInputFiles({
      name: "cars.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("vin,domestic\nZZZ90000000000001,yes\n"),
    });
    await check(".submitline");
    await click("提交预检");
    await see("待确认范围");
    const key = await $(".meta span").first().textContent();
    await inbox(business, key);
    await check(".decisionbox");
    await click("确认并处理");
    if (rules === "yes") await inbox(applicant, key);
    else await see("查看脱敏结果");
    use(compliance);
    await $("#alerts").click();
    await click("刷新预警");
    await $('[data-indicator="source_images"]').waitFor();
    assert.match(await $('[data-indicator="domestic_vehicles"]').innerText(), /1 台/);
    await layout();
    await capture("enterprise-scenes");
    console.log("PASS named media, fleet and service dimensions stay separate");
  }
};
