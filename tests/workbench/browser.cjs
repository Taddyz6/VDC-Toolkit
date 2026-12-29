// Called by python -m tests.workbench.browser. Only the runner's synthetic inputs.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright-core");
const [port, root, media, rules] = process.argv.slice(2);
assert.match(port, /^\d{1,5}$/);
const base = "http://127.0.0.1:" + port + "/";
const portal = pathToFileURL(path.join(root, "tasks", "本机角色入口.html")).href;
async function test() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN,
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update", "--disable-sync"],
  });
  const failures = [];
  let p, desk, modal, id;
  try {
    const context = await browser.newContext({ viewport: { width: 1410, height: 950 }, locale: "zh-CN" });
    context.setDefaultTimeout(15000);
    await context.route("**/*", (route) => {
      const url = route.request().url();
      if (url.startsWith(base) || url === portal) return route.continue();
      failures.push("Non-local request");
      return route.abort();
    });
    context.on("page", (page) => {
      page.on("pageerror", (e) => failures.push(e.message));
      page.on("console", (m) => {
        if (m.type() === "error") failures.push(m.text());
      });
      page.on("response", (r) => {
        if (r.status() >= 400)
          failures.push("HTTP " + r.status() + " " + r.request().method() + " " + new URL(r.url()).pathname);
      });
    });
    const entry = await context.newPage();
    await entry.goto(portal);
    const $ = (s) => p.locator(s);
    const by = (name, area = desk) => area.getByRole("button", { name, exact: true });
    const click = (name, area) => by(name, area).click();
    const see = (name) => desk.getByText(name, { exact: true }).first().waitFor({ timeout: 45000 });
    const check = async (selector) => {
      for (const i of await $(selector + " input[type=checkbox]").all()) await i.check();
    };
    const capture = async (name) => {
      if (process.env.VDC_BROWSER_CAPTURE)
        await p.screenshot({
          path: path.join(process.env.VDC_BROWSER_CAPTURE, name + ".png"),
          fullPage: true,
        });
    };
    async function login(role, index = 0) {
      const [page] = await Promise.all([
        context.waitForEvent("page"),
        entry
          .locator("." + role + " a")
          .nth(index)
          .click(),
      ]);
      await page.locator("#workspace").waitFor();
      assert.equal(page.url(), base, "Invitation must disappear from URL");
      assert.equal(await page.locator("#identity").getAttribute("data-role"), role);
      return page;
    }
    const applicant = await login("applicant");
    let business = await login("business"),
      compliance = await login("compliance");
    function use(page) {
      p = page;
      desk = $("#desk");
      modal = $("#modal");
    }
    async function inbox(page, current = id) {
      use(page);
      await $("#filters button").first().click();
      const card = $("#tasks .task").filter({ hasText: current });
      await card.waitFor({ timeout: 25000 });
      await card.click();
      await desk.locator(".meta").getByText(current, { exact: true }).waitFor();
      assert.match(await desk.locator(".owner").textContent(), /待我办理/);
    }
    async function create(kind) {
      use(applicant);
      await click("新建任务", p);
      await see("新建处理任务");
      if (kind !== "售后工单") await click(kind);
    }
    async function submit(pair = "01") {
      await desk.getByRole("combobox", { name: "业务复核人", exact: true }).selectOption("biz" + pair);
      await desk.getByRole("combobox", { name: "合规复核人", exact: true }).selectOption("audit" + pair);
      await check(".submitline");
      await click("提交预检");
      await see("待确认范围");
      id = await $(".meta span").first().textContent();
      assert.equal(await by("确认并处理").count(), 0);
      assert.equal(await $(".formgrid input").count(), 0);
    }
    async function scope(expectVin = false) {
      await inbox(business);
      await see("确认并处理");
      if (expectVin) {
        assert.equal(await $(".decisionbox input[type=checkbox]").count(), 2);
        assert.match(await $(".decisionbox").innerText(), /合并工单第 2 列/);
      }
      await check(".decisionbox");
      await $(".approvals input").fill("仅保留本次复现所需数据");
      await click("确认并处理");
      await by("确认并处理").waitFor({ state: "hidden" });
    }
    async function results() {
      await see("查看脱敏结果");
      await click("查看脱敏结果");
      await $(".review:not([data-loading]) .coverage").waitFor();
    }
    async function original() {
      await click("查看原件对照");
      await click("确认查看", modal);
      await modal.waitFor({ state: "hidden" });
    }
    async function approve() {
      const biz = p === business;
      assert(biz || p === compliance);
      if (biz) assert.equal(await by("查看原件对照").count(), 0);
      const confirm = by(biz ? "通过业务复核" : "通过合规复核");
      for (let i = 0; i < 5 && (await confirm.isDisabled()); i++) {
        await click("下一处未载入");
        await $(".review:not([data-loading]) .coverage").waitFor();
      }
      assert(await confirm.isEnabled());
      assert.equal(await by("下一处未载入").count(), 0);
      assert.match(await $(".coverage").textContent(), /本轮已全部载入/);
      await check(".decisionbox");
      await $(".approvals input").fill(biz ? "确认结果可用" : "已核对处理边界");
      await click(biz ? "通过业务复核" : "通过合规复核");
      await see(biz ? "待合规复核" : "待归档");
      assert.equal(await by("完成归档").count(), 0);
      assert.equal(await by("脱敏结果").count(), 0);
      await inbox(biz ? compliance : applicant);
    }
    async function reject(reason, comment, position) {
      await click("退回整改");
      await modal.locator("select").first().selectOption(reason);
      if (position) await modal.getByLabel("问题位置").selectOption({ label: position });
      await modal.locator("input").fill(comment);
      await click("确认退回", modal);
      await see("已退回");
      assert.equal(await by("关联新申请").count(), 0);
      await inbox(applicant);
      await see("已退回");
      assert((await desk.innerText()).includes(comment));
      if (position) assert((await desk.innerText()).includes(position));
    }
    async function edit() {
      await click("提交补标", modal);
      await modal.waitFor({ state: "hidden" });
      await scope();
      await results();
    }
    async function archive(expectVin = false) {
      await see("完成归档");
      await click("完成归档");
      await click("确认归档", modal);
      await see("已完成内部归档");
      await click("下载内审报告");
      const [download] = await Promise.all([p.waitForEvent("download"), click("下载 Markdown", modal)]);
      assert(download.suggestedFilename().startsWith("vdc-" + id.toLowerCase() + "-v"));
      const md = await fs.readFile(await download.path(), "utf8");
      await modal.waitFor({ state: "hidden", timeout: 3500 });
      assert.match(md, /· 内部复核报告/);
      assert.match(md, /已载入/);
      if (expectVin) assert.match(md, /合并工单第 2 列.*3 \/ 3.*业务复核人已单独确认/);
      if (expectVin && rules === "yes") {
        assert.match(md, /原始 VIN/);
        assert.match(md, /去标识化 VIN/);
        assert.match(md, /副本单独核实/);
      }
      assert.doesNotMatch(
        md,
        /示例市|1990000|ZZZ900|确认结果可用|已核对处理边界|data:image|blob:|https?:\/\//,
      );
      await click("操作记录");
      await see("本机操作记录");
      assert.match(await desk.innerText(), /生成内审报告/);
      assert.match(await desk.innerText(), /确认结果可用/);
      assert.match(await desk.innerText(), /已核对处理边界/);
    }
    async function holdRefresh(page) {
      // Let a task leave this account between the refresh click and the
      // detail read. No error or stale data should appear in this tab.
      let ready, release;
      const settled = new Promise((resolve) => {
        ready = resolve;
      });
      const gate = new Promise((resolve) => {
        release = resolve;
      });
      const intercept = async (route) => {
        const req = route.request(),
          dst = new URL(req.url());
        if (
          req.method() !== "GET" ||
          !(dst.pathname.startsWith("/api/tasks/vdc-") || dst.searchParams.has("current"))
        )
          return route.fallback();
        ready(req);
        await gate;
        await route.fallback();
      };
      await page.route("**/api/tasks**", intercept);
      await page.locator("#refresh").click();
      let timer, held;
      try {
        held = await Promise.race([
          settled,
          new Promise((_, fail) => {
            timer = setTimeout(() => fail(new Error("Refresh did not check this task")), 8000);
          }),
        ]);
      } finally {
        clearTimeout(timer);
      }
      return async () => {
        const response = page.waitForResponse((r) => r.request() === held, { timeout: 12000 });
        release();
        assert.equal((await response).status(), 200, "A polling read must handle changed access");
        await page.unroute("**/api/tasks**", intercept);
        await page.locator("#desk .meta").getByText(id, { exact: true }).waitFor({ state: "detached" });
        assert(!failures.length, JSON.stringify(failures));
      };
    }
    async function layout() {
      for (const width of [320, 390, 768, 920, 1410]) {
        await p.setViewportSize({ width, height: 900 });
        assert(
          await p.evaluate(
            () =>
              document.documentElement.scrollWidth <= innerWidth + 1 &&
              [...document.querySelectorAll(".viewpane")].every(
                (node) => node.scrollWidth <= node.clientWidth + 1,
              ),
          ),
          "Page or media overflow at " + width,
        );
      }
    }
    const scenarios = {
      impact: require("./impact.cjs"),
      enterprise: require("./enterprise.cjs"),
      navigation: require("./navigation.cjs"),
      evaluation: require("./evaluation.cjs"),
    };
    if (Object.hasOwn(scenarios, process.argv[6])) {
      const scenario = scenarios[process.argv[6]];
      await scenario({
        entry,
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
      });
      assert.deepEqual(failures, []);
      await context.close();
      return;
    }
    for (const page of [business, compliance]) {
      use(page);
      await see("暂无待办任务");
      assert(!(await $("#new").isVisible()));
      assert(!(await $("#examples").isVisible()));
      await layout();
    }
    await capture("waiting");
    use(applicant);
    await see("新建处理任务");
    assert.equal(await $(".ruleopt input").isChecked(), rules === "yes", "grade uploads by default");
    await layout();
    await capture("intake");
    await click("数据分级", p);
    await see("数据自动分级");
    if (rules === "yes") {
      await click("载入分级示例");
      await layout();
      await click("开始分级");
      await see("下载分级记录");
      const output = $(".grade-output");
      assert.match(await output.innerText(), /R6、R7、R8/);
      assert.match(await output.innerText(), /20,000.*100,000 台/);
      assert.match(await output.innerText(), /待补证/);
      assert.match(await output.innerText(), /第 5—6 页/);
      await layout();
      await capture("grading");
      const [report] = await Promise.all([p.waitForEvent("download"), click("下载分级记录")]);
      const md = await fs.readFile(await report.path(), "utf8");
      assert.match(md, /原始影像/);
      assert.match(md, /待补证.*合规复核人/);
      assert.match(md, /1,000,000/);
      assert.doesNotMatch(md, /示例市|1990000|ZZZ900/);
      await click("添加场景");
      assert.equal(await by("下载分级记录").count(), 0);
      const row = $(".grade-case").last();
      await row.getByLabel("业务场景").selectOption("road_analysis");
      await row.getByRole("combobox", { name: "数据项", exact: true }).selectOption("traffic_metrics");
      await row.getByLabel("覆盖至少一个完整路口").selectOption("true");
      await click("按起止日期核算", row);
      await row.getByLabel("开始日期").fill("2026-01-01");
      await row.getByLabel("结束日期").fill("2026-02-02");
      await row.getByLabel("已核实统计范围完整").check();
      await click("开始分级");
      await see("下载分级记录");
      assert.match(await output.innerText(), /命中 T3/);
      await row.locator("summary").first().click();
      await row.getByLabel("业务场景").selectOption("driving_automation");
      assert.equal(await by("下载分级记录").count(), 0);
      await row.getByRole("combobox", { name: "数据项", exact: true }).selectOption("operation_set");
      assert.equal(await row.getByLabel("开始日期").count(), 0);
      await click("逐批核对融合关系", row);
      await row.getByLabel("有适用的车外数据源").selectOption("true");
      await row.getByLabel("已实际融合关联").selectOption("true");
      await row.getByLabel("已核实统计范围完整").check();
      await row.getByLabel("境内采集车累计去重数").fill("100000");
      const area = row.locator(".grade-fact").filter({ hasText: "汇聚可推断重要敏感区域" });
      await click("按关联组核对", area);
      await area.getByLabel("有已确认的关联关系").selectOption("true");
      await area.getByLabel("可据此推断所述信息").selectOption("true");
      await layout();
      await capture("fusion");
      await click("开始分级");
      await see("下载分级记录");
      assert.match(await output.innerText(), /命中 F1、F5/);
      assert.doesNotMatch(await output.innerText(), /命中 T3/);
      assert.equal(await $("#tasks .task").count(), 0);
      console.log("PASS isolated multi-scene grading, threshold, evidence and download");
    } else await see("本机未检测到 OPA");
    await create("售后工单");
    await click("载入样例");
    await see("example.csv");
    await click("提交预检");
    await p.getByText("请分别指定业务复核人和合规复核人。", { exact: true }).waitFor();
    await click("检查字段");
    await p.getByText("检查前请确认本机处理权限。", { exact: true }).waitFor();
    assert.equal(await $(".field-check .notice").count(), 0);
    await check(".submitline");
    await click("检查字段");
    await see("字段与关联检查通过");
    await $(".field-check summary").click();
    assert.equal(await $(".field-check tbody tr").count(), 10);
    assert.doesNotMatch(await $(".field-check").innerText(), /1990000|ZZZ900|示例市|WO-0000/);
    assert.equal(await $("#tasks .task").count(), 0);
    await layout();
    await $(".opts input").first().uncheck();
    assert.equal(await $(".field-check .notice").count(), 0);
    await $(".opts input").first().check();
    await submit();
    assert.equal(await compliance.locator("#tasks .task").count(), 0);
    assert(await $("#toast").isHidden(), "clear old validation messages after successful intake");
    assert.match(await $(".classification").innerText(), /3 张工单关联 2 台车/);
    if (rules === "yes") {
      assert.match(await desk.innerText(), /原始 VIN/);
      assert.match(await desk.innerText(), /个人信息规模/);
      await layout();
      await capture("automatic-scope");
    }
    await scope();
    if (rules === "yes") {
      await inbox(applicant);
      await see("待核查");
      assert.equal(await $(".question:visible").count(), 4);
      const q = (key) => desk.locator('[data-fact="' + key + '"]');
      const year = q("outbound_ytd_people");
      await q("source.linked_person").selectOption("false");
      assert(await year.isVisible(), "the candidate still needs the count");
      await q("candidate.linked_person").selectOption("false");
      assert(await year.isHidden());
      await q("source.linked_person").selectOption("");
      await q("candidate.linked_person").selectOption("");
      assert(await year.isVisible());
      await year.fill("1000000");
      assert.equal(await $(".question select:visible").count(), 2);
      await year.fill("0");
      assert.equal(await $(".question select:visible").count(), 0);
      await q("domestic_people").fill("50");
      await layout();
      await capture("automatic-orders");
      await click("补充已核实事实");
      await click("提交并重新预检", modal);
      await scope();
      console.log("PASS automatic VIN and personal information checks, responsive questions");
    }
    await results();
    assert.doesNotMatch(await desk.innerText(), /19900000001/);
    assert(await by("通过业务复核").isDisabled());
    assert.match(await $(".coverage").textContent(), /3 \/ 7 行/);
    await layout();
    // The permitted projection is identical on both layouts. Column names
    // must follow the actual release fields, even after a scope reduction.
    const copy = $(".records tbody").first();
    const desktopValues = await copy.locator("td").allTextContents();
    for (const width of [320, 390, 552]) {
      await p.setViewportSize({ width, height: 860 });
      const table = await $(".records")
        .first()
        .evaluate((node) => ({
          fits: node.parentElement.scrollWidth <= node.parentElement.clientWidth + 1,
          headers: [...node.tHead.rows[0].cells].map((h) => h.textContent),
          labels: [...node.tBodies[0].rows[0].cells].map((cell) => cell.dataset.column),
        }));
      assert(table.fits, "Mobile table overflow at " + width);
      assert.deepEqual(table.labels, table.headers);
      assert.deepEqual(await copy.locator("td").allTextContents(), desktopValues);
    }
    await p.setViewportSize({ width: 1410, height: 900 });
    await capture("business");
    await approve();
    await results();
    await original();
    assert.match(await desk.innerText(), /19900000001/);
    assert.equal(await $(".manual-note").count(), 0);
    assert(await by("通过合规复核").isDisabled());
    await reject("residual", "请核对备注的敏感片段", "工单表第 3 行");
    await capture("return");
    await click("查看并补标");
    await original();
    assert.match(await $(".records tr.review-target").innerText(), /^3/);
    assert(await $(".note-source").nth(2).isVisible());
    await $(".note-source")
      .nth(2)
      .evaluate((n) => n.setSelectionRange(0, 3));
    await $(".manual-note").nth(2).locator("button").click();
    await edit();
    assert(await by("通过业务复核").isDisabled());
    assert.match(await $(".records tr.review-target").innerText(), /^3/);
    assert.doesNotMatch(await desk.innerText(), /冷启动/);
    await approve();
    await capture("compliance");
    await results();
    await approve();
    await archive();
    assert.match(await desk.innerText(), /查看原件对照/);
    await capture("archive");
    await p.reload();
    await see("已完成内部归档");
    assert.equal(await by("脱敏结果").count(), 0);

    await create("售后工单");
    const raw = await fs.readFile(path.join(root, "sample.csv"), "utf8");
    const ambiguous = {
      name: "example.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(raw.replace("车架号", "vehicle_id")),
    };
    await $("#file-sheet").setInputFiles(ambiguous);
    await check(".submitline");
    await desk.getByRole("combobox", { name: "业务复核人", exact: true }).selectOption("biz01");
    await desk.getByRole("combobox", { name: "合规复核人", exact: true }).selectOption("audit01");
    await click("提交预检");
    await see("请核对第 2 列的车辆键");
    assert.equal(await $(".meta").count(), 0);
    assert.equal(await $(".ruleopt input").isChecked(), rules === "yes");
    assert(await by("提交预检").isDisabled());
    await check(".field-check");
    assert(await by("提交预检").isEnabled());
    await $("#file-sheet").setInputFiles(ambiguous);
    assert.equal(await $(".field-check .notice").count(), 0);
    assert(!(await $(".submitline input").isChecked()));
    await check(".submitline");
    await click("检查字段");
    await see("请核对第 2 列的车辆键");
    assert(!(await $(".field-check input").isChecked()));
    await $(".field-check summary").click();
    await layout();
    await capture("fields");
    await check(".field-check");
    await click("检查字段");
    await see("字段与关联检查通过");
    assert(await $(".field-check input").isChecked());
    if (rules === "yes") {
      await check(".ruleopt");
      await $(".task-grading .advanced-scope > summary").click();
      const scope = desk.getByLabel("工单分级范围");
      assert.equal(await scope.inputValue(), "auto");
      await scope.selectOption("vehicle");
      const form = $(".task-grading");
      await form.locator(".fold > summary").first().click();
      await click("按批次去重", form);
      await form.getByLabel("年度统计截止日").fill("2026-12-01");
      await form.getByLabel("批次日期").fill("2026-01-15");
      await form.getByLabel("本批去重数").fill("600000");
      await click("增加批次", form);
      await form.getByLabel("批次日期").last().fill("2026-11-12");
      await form.getByLabel("本批去重数").last().fill("600000");
      await form.getByLabel("与前序并集重叠").fill("200000");
      await form.getByLabel("已核实统计范围完整").check();
      await layout();
      await capture("annual");
    }
    await submit();
    if (rules === "yes") assert.match(await desk.innerText(), /200,000.*1,000,000 人/);
    await desk.locator("summary").filter({ hasText: "字段识别与处理动作" }).click();
    assert.match(await desk.innerText(), /2（原表 2）/);
    await scope(true);
    if (rules === "yes") {
      await inbox(applicant);
      await see("待核查");
      assert.equal(await by("通过业务复核").count(), 0);
      assert.match(await desk.innerText(), /原件待补证 1 项.*副本待补证 1 项/);
      assert.equal(await $(".question select").count(), 2);
      assert.match(await desk.innerText(), /合规复核人.*原件/);
      await $(".grade-basis summary").first().click();
      assert.match(await desk.innerText(), /1,000,000/);
      await layout();
      await capture("supplement");
      for (const control of await $(".question select").all()) await control.selectOption("false");
      await click("补充已核实事实");
      await click("提交并重新预检", modal);
      await scope(true);
    }
    await results();
    await approve();
    await results();
    await reject("scope", "请移除备注");
    const resume = await holdRefresh(compliance);
    await click("收窄范围并重提");
    await modal.getByText("移除备注", { exact: true }).click();
    await click("重新提交预检", modal);
    await see("待确认范围");
    await resume();
    await scope(true);
    if (rules === "yes") {
      await inbox(applicant);
      await see("待核查");
      assert.match(await desk.innerText(), /工单表 4 → 3 列/);
      assert.equal(await $(".question select").count(), 1);
      assert.match(await $(".question select").getAttribute("aria-label"), /副本/);
      await $(".question select").selectOption("false");
      await click("补充已核实事实");
      await click("提交并重新预检", modal);
      await scope(true);
    }
    await see("待业务复核");
    if (rules !== "yes") assert.match(await desk.innerText(), /工单表 4 → 3 列/);
    await results();
    assert.equal(await $("table.records thead th").count(), 4);
    await click("操作记录");
    await see("本机操作记录");
    assert.match(await desk.innerText(), /申请人收窄保留范围/);
    await resultsFromTab();
    async function resultsFromTab() {
      await click("脱敏结果");
      await $(".review:not([data-loading]) .coverage").waitFor();
    }
    await approve();
    await results();
    await approve();
    await archive(true);
    console.log("PASS file-bound VIN definition, independent confirmation, repeated scope and report");

    await create("售后工单");
    await $(".formgrid select").first().selectOption("tables");
    for (const k of ["vehicles", "orders", "faults"])
      await $("#file-" + k).setInputFiles(path.join(root, "tables", k + ".csv"));
    await check(".submitline");
    await click("检查字段");
    await see("字段与关联需要核对");
    assert(await by("提交预检").isDisabled());
    await check(".file-zone");
    assert.equal(await $(".field-check .notice").count(), 0);
    await click("检查字段");
    await see("字段与关联检查通过");
    await $(".field-check summary").click();
    const links = await $(".field-check").innerText();
    assert.match(links, /主表匹配.*车辆识别代号 6/);
    assert.match(links, /主表匹配.*内部车辆编号 9/);
    assert.doesNotMatch(links, /1990000|ZZZ900|示例市|WO-0000|CAR-000/);
    await layout();
    await capture("matches");
    if (rules === "yes") await $(".ruleopt input").uncheck();
    await submit();
    await scope();
    await results();
    await click("车辆表 3");
    await see("脱敏副本");
    await click("故障表 9");
    await see("脱敏副本");
    assert.match(await $(".coverage").textContent(), /18 \/ 18 行/);
    await layout();
    await approve();
    await results();
    await approve();
    await archive();
    console.log(
      "PASS service · separate roles, inboxes, review, return, revision, archive, tables · OPA " + rules,
    );

    // Two overlapping work orders in a cohort isolated from the single demo.
    const sendBatch = async (key) => {
      await create("售后工单");
      await $(".history-intake summary").click();
      await click(key === "a" ? "载入第一批" : "载入第二批");
      await see("orders-" + key + ".csv");
      assert.equal(await $(".population-inputs select").inputValue(), "internal");
      assert(await $(".population-inputs select").isDisabled());
      await layout();
      await submit();
    };
    await sendBatch("a");
    await scope();
    if (rules === "yes") await inbox(applicant);
    else await see("查看脱敏结果");
    await sendBatch("b");
    await see("跨批统计与关联");
    assert.match(await $(".history-summary").innerText(), /演练样例.*共 2 批/);
    assert.match(await $('[data-scale="vehicles"]').innerText(), /3 台/);
    assert.match(await $('[data-scale="domestic_people"]').innerText(), /重复 1/);
    assert.doesNotMatch(await $(".history-summary").innerText(), /ZZZ900|990000/);
    await scope();
    assert.equal(await $(".history-summary").count(), 0);
    if (rules === "yes") {
      await inbox(applicant);
      await see("待核查");
      await $(".history-more summary").click();
      await $('[data-history="outbound_ytd_people"]').check();
      assert.equal(await $(".question:visible").count(), 1);
      await $('[data-history="domestic_people"]').check();
      assert.equal(await $(".question:visible").count(), 0);
      await $('[data-history="outbound_ytd_people"]').uncheck();
      assert.equal(await $(".question:visible").count(), 3);
      await $('[data-history="outbound_ytd_people"]').check();
      await layout();
      await capture("cross-orders");
      await click("补充已核实事实");
      await click("提交并重新预检", modal);
      await modal.getByText("请确认跨批统计范围和去重口径。", { exact: true }).waitFor();
      await check("#modal");
      await click("提交并重新预检", modal);
      await see("待确认范围");
      assert.match(await desk.innerText(), /跨批统计.*2 批/);
      await scope();
      await see("查看脱敏结果");
    }
    console.log("PASS cross-batch union, applicant-only linkage, scope and selective confirmation");

    if (media === "yes") {
      if (rules === "yes") {
        for (const ext of ["png", "mp4"]) {
          await create("售后工单");
          await check(".submitline");
          await $("#file-sheet").setInputFiles(path.join(root, "sample." + ext));
          const scene = desk.getByRole("combobox", { name: "采集场景", exact: true });
          assert.equal(await scene.inputValue(), "");
          await scene.selectOption("product_test");
          await desk.getByRole("button", { name: /移除点击选择/ }).click();
          await $("#file-media").setInputFiles(path.join(root, "sample." + ext));
          assert.equal(await scene.inputValue(), "");
          assert.equal(await $(".submitline input").isChecked(), false);
          assert.equal(await $(".ruleopt input").isChecked(), true);
          await scene.selectOption(ext === "png" ? "product_test" : "perception");
          await submit();
          assert.match(await $(".classification").innerText(), ext === "png" ? /1 张图片/ : /12 帧/);
          await scope();
          await inbox(applicant);
          await see("待核查");
          assert.equal(await $(".observed-pixels").count(), 2);
          assert.match(await $(".class-tags").innerText(), /人脸/);
          assert.match(await $(".class-tags").innerText(), /车牌/);
          const pair = $(".question").filter({ has: $('[data-fact="source.area"]') });
          assert.equal(await pair.locator("select").count(), 2);
          await $('[data-fact="source.area"]').selectOption("true");
          assert(await $('[data-fact="source.area_inferred"]').isHidden());
          assert(await $('[data-fact="candidate.area_inferred"]').isVisible());
          await $('[data-fact="source.area"]').selectOption("");
          assert(await $('[data-fact="source.area_inferred"]').isVisible());
          const measured = $(".batch-offer input");
          assert(!(await measured.isChecked()));
          await measured.check();
          for (const key of ["source_images", "source_real_hours"])
            assert(await $('[data-fact="' + key + '"]').isHidden());
          const traffic = $('[data-fact="traffic"]');
          await traffic.selectOption("false");
          assert(await $('[data-fact="days"]').isHidden());
          await traffic.selectOption("true");
          assert(await $('[data-fact="days"]').isVisible());
          await traffic.selectOption("false");
          await layout();
          await capture("automatic-" + ext);
          await click("补充已核实事实");
          await click("提交并重新预检", modal);
          await see("待确认范围");
          assert.match(await desk.innerText(), /确认统计范围/);
          await scope();
          await inbox(applicant);
          await see("待核查");
          assert.equal(await $(".batch-offer").count(), 0);
          assert.equal(await $('[data-fact="source_images"]').count(), 0);
          assert.equal(await $('[data-fact="domestic_vehicles"]').count(), 1);
          await click("操作记录");
          await click("清理本机任务");
          await modal.locator("input").fill(id);
          await click("确认清理", modal);
          await see("新建处理任务");
          console.log("PASS", ext, "· automatic routing, real source/copy evidence, selective confirmation");
        }
        // Equal files, distinct uploads. The operator has to confirm whether
        // they are two independent captures or the same original submitted twice.
        let priorUpload;
        for (const n of [1, 2]) {
          await create("路测图片");
          await $("#file-media").setInputFiles(path.join(root, "sample.png"));
          await desk.getByRole("combobox", { name: "采集场景", exact: true }).selectOption("perception");
          await $(".history-intake summary").click();
          await $(".population-inputs input[type=number]").fill("72");
          await $("#file-collectors").setInputFiles({
            name: "fleet.csv",
            mimeType: "text/csv",
            buffer: Buffer.from("vin,domestic\nZZZ90000000000001,yes\nZZZ9000000000000" + n + ",yes\n"),
          });
          await layout();
          await submit();
          await scope();
          await inbox(applicant);
          await see("待核查");
          if (n === 1) priorUpload = id;
        }
        assert.match(await $('[data-scale="domestic_vehicles"]').innerText(), /2 台/);
        assert.match(await $('[data-scale="source_images"]').innerText(), /同内容 1 张/);
        const duplicate = $('[data-history="source_images"]');
        assert.equal(await duplicate.inputValue(), "");
        assert(await $('[data-fact="source_images"]').isVisible());
        await duplicate.selectOption("unique");
        assert(await $('[data-fact="source_images"]').isHidden());
        await $('[data-history="domestic_vehicles"]').check();
        await layout();
        await capture("cross-images");
        await click("补充已核实事实");
        await check("#modal");
        await click("提交并重新预检", modal);
        await see("待确认范围");
        assert.match(await desk.innerText(), /重复提交.*合计 1 张/);
        await scope();
        await inbox(applicant);
        await see("待核查");
        assert.equal(await $('[data-fact="domestic_vehicles"]').count(), 0);
        assert.equal(await $('[data-fact="source_images"]').count(), 0);
        assert.equal(await $('[data-fact="source_real_hours"]').count(), 1);
        assert.equal(await $(".scope-change").count(), 0);
        await inbox(applicant, priorUpload);
        await click("操作记录");
        await click("清理本机任务");
        await modal.locator("input").fill(priorUpload);
        await click("确认清理", modal);
        await see("新建处理任务");
        await inbox(applicant);
        await see("本次分级依据与当前汇总有变化");
        await layout();
        await capture("cross-changed");
        await click("重新核对统计");
        await click("创建新版本", modal);
        await see("待确认范围");
        await scope();
        await inbox(applicant);
        await see("待核查");
        assert.equal(await $(".scope-change").count(), 0);
        assert.equal(await $('[data-fact="domestic_vehicles"]').count(), 1);
        assert.equal(await $('[data-fact="source_images"]').count(), 1);
        console.log("PASS cumulative images, fleet, repeated uploads and rechecking after history changes");
      }
      for (const [kind, ext] of [
        ["路测图片", "png"],
        ["路测视频", "mp4"],
      ]) {
        await create(kind);
        const source = path.join(root, "sample." + ext);
        await $("#file-media").setInputFiles(ext === "png" ? [source, source] : source);
        const scene = desk.getByRole("combobox", { name: "采集场景", exact: true });
        assert.equal(await scene.inputValue(), "");
        await scene.selectOption("product_test");
        if (rules === "yes") await $(".ruleopt input").uncheck();
        await submit();
        await scope();
        if (ext === "mp4") await $("#progress").waitFor();
        await results();
        assert.doesNotMatch(await $(".viewpane").innerText(), /\b(?:null|undefined)\b/);
        assert.equal(await $(".filmstrip").count(), ext === "mp4" ? 1 : 0);
        if (ext === "png") {
          assert(await by("通过业务复核").isDisabled());
          await click("下一张");
          await see("人脸 1");
          assert(await by("下一张").isDisabled());
          assert.match(await $(".coverage").textContent(), /2 \/ 2 张/);
          await click("上一张");
          await see("人脸 1");
        }
        if (ext === "mp4") {
          assert.equal(await $(".filmstrip button").count(), 12);
          await $(".filmstrip button").nth(4).click();
          assert.equal(await $(".playback input[type=number]").inputValue(), "5");
        }
        await reject("residual", "请核对影像边缘", ext === "png" ? "图片 A001" : "A001 第 5 帧");
        await click("查看并补标");
        await original();
        await $(".picture img").nth(1).waitFor();
        await layout();
        if (ext === "mp4") {
          assert.equal(await $(".playback input[type=number]").inputValue(), "5");
          await $(".filmstrip button").first().click();
          await click("下一帧");
          assert.equal(await $(".playback input[type=number]").inputValue(), "2");
          await click("播放");
          await by("播放").waitFor();
          assert.equal(await $(".playback input[type=number]").inputValue(), "12");
        }
        await desk.getByText("手动补框", { exact: true }).click();
        const layer = $("canvas.drawing").last();
        await layer.scrollIntoViewIfNeeded();
        const pos = await layer.boundingBox();
        await p.mouse.move(pos.x + 15, pos.y + 10);
        await p.mouse.down();
        await p.mouse.move(pos.x + 53, pos.y + 50, { steps: 6 });
        await p.mouse.up();
        await click("暂存补框");
        await click("提交补框");
        await edit();
        if (ext === "mp4") {
          const frame = $(".playback input[type=number]");
          await frame.fill("12");
          await frame.press("Tab");
        }
        await see("人工补框 1");
        await approve();
        await results();
        await approve();
        await archive();
        await click("清理本机任务");
        await modal.locator("input").fill(id);
        await click("确认清理", modal);
        await see("新建处理任务");
        await p.waitForFunction((id) => !document.getElementById("tasks").innerText.includes(id), id);
        console.log("PASS", ext, "· CPU processing, viewing, correction, reviews, removal");
      }
    } else console.log("SKIP media · local models and pinned fixtures required");
    // A scope return stops before processing. A linked application has its
    // own designated reviewers. The first pair cannot read its candidate.
    await create("售后工单");
    await click("载入样例");
    await see("example.csv");
    if (rules === "yes") await $(".ruleopt input").uncheck();
    await submit();
    const old = id;
    await inbox(business);
    await reject("data", "请重新核对输入文件");
    assert.equal(await by("脱敏结果").count(), 0);
    await click("关联新申请");
    await see("整改重提");
    await $("#file-sheet").setInputFiles(path.join(root, "sample.csv"));
    if (rules === "yes") await $(".ruleopt input").uncheck();
    await submit("02");
    assert.notEqual(id, old);
    const earlier = [business, compliance, await login("applicant", 1)];
    business = await login("business", 1);
    compliance = await login("compliance", 1);
    await scope();
    await results();
    await approve();
    await results();
    for (const page of earlier) {
      await page.reload();
      await page.locator("#filters button").last().click();
      assert.equal(await page.locator("#tasks .task").filter({ hasText: id }).count(), 0);
    }
    await approve();
    await archive();
    await click("查看原任务 " + old);
    await see("已关联新申请");
    assert.equal(await by("关联新申请").count(), 0);
    await click("查看新申请");
    await see("已完成内部归档");
    await click("操作记录");
    await click("查看原任务 " + old);
    await click("操作记录");
    await click("清理本机任务");
    await modal.locator("input").fill(old);
    await click("确认清理", modal);
    await see("新建处理任务");
    await $("#filters button").last().click();
    await $("#tasks .task").filter({ hasText: old }).waitFor({ state: "detached" });
    await $("#tasks .task").filter({ hasText: id }).click();
    await see("已完成内部归档");
    await click("操作记录");
    await see("本机操作记录");
    assert.equal(await by("查看原任务 " + old).count(), 0);
    assert.match(await desk.innerText(), /已核对处理边界/);
    console.log("PASS six accounts · scope return, linked reapplication and new assignees");
    use(business);
    await click("退出", p);
    await $("#login-form").waitFor();
    assert.equal(await $("#workspace").isVisible(), false);
    assert(await applicant.locator("#workspace").isVisible());
    assert(await compliance.locator("#workspace").isVisible());
    await $("#local-code").fill(await entry.locator(".business code").last().textContent());
    await click("进入我的工作台", p);
    await $("#identity").waitFor();
    assert.match(await $("#identity").textContent(), /biz02/);
    await p.reload();
    await $("#identity").waitFor();
    assert.match(await $("#identity").textContent(), /biz02/);
    assert.deepEqual(failures, []);
    await context.close();
    console.log("PASS logout · other two sessions unchanged");
  } catch (e) {
    if (p)
      console.error(
        "Page",
        await p.locator("#identity").textContent(),
        "desk",
        (await desk.innerText()).slice(0, 400),
        "notice",
        await p.locator("#toast").textContent(),
        "dialog",
        await p.locator("#dialog-error").textContent(),
        "errors",
        failures,
      );
    throw e;
  } finally {
    await browser.close();
  }
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
