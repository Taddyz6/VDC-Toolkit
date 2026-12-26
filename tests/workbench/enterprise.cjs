// The enterprise fixture is isolated from the personal workbench and all network calls.
const assert = require("node:assert/strict");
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
  const scope = async (page, biz, n, paired) => {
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
  assert.equal(await $("#tasks .task").count(), 0);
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
  use(compliance);
  await click("返回待办");
  await see("暂无待办任务");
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
