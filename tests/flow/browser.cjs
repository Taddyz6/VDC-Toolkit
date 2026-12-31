// Browser acceptance for the four stages. No approval accounts or production service.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const [port, inputs, opa] = process.argv.slice(2);
assert.match(port, /^\d{1,5}$/);
const base = "http://127.0.0.1:" + port + "/";
async function run() {
  const filenames = await fs.readdir(inputs);
  const workbook = filenames.includes("input.xlsx");
  const media = filenames.includes("front.mp4");
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROME_BIN,
    args: ["--disable-background-networking", "--disable-component-update", "--disable-sync"],
  });
  let p, context;
  try {
    context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-CN",
      acceptDownloads: true,
    });
    const errors = [];
    context.setDefaultTimeout(14000);
    await context.route("**/*", (r) => {
      if (r.request().url().startsWith(base)) return r.continue();
      errors.push("Unexpected external request");
      return r.abort();
    });
    p = await context.newPage();
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    const unwanted =
      /离线|本机|本地|模拟|演示|样例|示例|审批|申请人|复核人|登录|归档|整改|预警|评测中心/;
    const checkCopy = async () => {
      assert.doesNotMatch(await p.locator("body").innerText(), unwanted);
      assert.equal(await p.locator('[data-do^="sample:"]').count(), 0);
    };
    const see = async (name, fullPage = false) => {
      await checkCopy();
      if (!process.env.FLOW_CAPTURES) return;
      // Expand the viewport for long pages so sticky actions don't cover any rows.
      const original = p.viewportSize();
      const grow = fullPage && (await p.evaluate(() => document.documentElement.scrollHeight));
      try {
        if (grow > original.height) await p.setViewportSize({ ...original, height: grow });
        await p.evaluate(
          () =>
            new Promise((resolve) =>
              requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
            ),
        );
        await p.screenshot({ path: path.join(process.env.FLOW_CAPTURES, name + ".png"), fullPage });
      } finally {
        if (grow > original.height) await p.setViewportSize(original);
      }
    };
    const fit = async (...sizes) => {
      for (const width of sizes) {
        await p.setViewportSize({ width, height: width < 550 ? 740 : 900 });
        const [outer, inner] = await p.evaluate(() => [
          document.documentElement.scrollWidth,
          window.innerWidth,
        ]);
        assert(outer <= inner, "Horizontal overflow at " + width);
      }
    };
    const loc = (key) => p.locator('[data-do="' + key + '"]').first();
    const click = async (key) => {
      await loc(key).click();
    };
    const step = async (name) =>
      await p.locator("nav [aria-current]").filter({ hasText: name }).waitFor();
    const pick = async (...names) => {
      await p.setInputFiles(
        "#picker",
        names.map((name) => path.join(inputs, name)),
      );
      assert.equal(await p.locator(".picked li").count(), names.length);
      assert(await loc("submit").isEnabled());
      await checkCopy();
    };
    const result = async () => {
      await click("mask");
      await step("脱敏");
      await p.locator(".results").waitFor();
      await checkCopy();
    };
    const ready = async () => {
      await p.evaluate(() => {
        const nav = document.querySelector("nav");
        window.scanCopy = null;
        const observer = new MutationObserver(() => {
          if (nav.querySelector("[aria-current]")?.textContent.includes("扫描")) {
            window.scanCopy = document.body.innerText;
            observer.disconnect();
          }
        });
        observer.observe(nav, { childList: true, subtree: true, attributes: true });
      });
      await click("submit");
      await p.locator("#rows").waitFor();
      await step("打标签");
      const scanCopy = await p.evaluate(() => window.scanCopy);
      assert(scanCopy, "Expected an active scanning step");
      assert.doesNotMatch(scanCopy, unwanted);
      await checkCopy();
    };
    const reset = async () => {
      await click("reset");
      await click("confirm");
      await step("提交");
      await p.locator("#drop").waitFor();
    };
    const save = async () => {
      await p.locator("#save").click();
      await p.locator("#modal").waitFor({ state: "hidden" });
    };
    const close = () => p.locator("#dismiss").click();
    const download = async (name) => {
      const pending = p.waitForEvent("download");
      await click("get:" + name);
      const d = await pending;
      assert.equal(d.suggestedFilename(), name);
      return fs.readFile(await d.path());
    };
    await p.goto(base);
    await p.locator("#drop").waitFor();
    assert.equal(await p.locator("nav button").count(), 4);
    await fit(320, 390);
    await see("home-mobile", true);
    await fit(768, 980, 1440);
    await see("home");
    if (await p.locator("#help").isVisible()) {
      await p.locator("#help").click();
      await p.locator("#modal").waitFor();
      await checkCopy();
      await close();
    }
    await click("limits");
    await p.locator("#modal").waitFor();
    assert.match(await p.locator("#inside").innerText(), /512 MB/);
    await checkCopy();
    await close();
    assert.equal(await loc("submit").count(), 0);
    const picker = p.waitForEvent("filechooser");
    await click("choose");
    await (await picker).setFiles(path.join(inputs, "note.txt"));
    await p.locator(".picked li").waitFor();
    const dataTransfer = await p.evaluateHandle(
      (text) => {
        const dt = new DataTransfer();
        dt.items.add(new File([text], "售后工单.csv", { type: "text/csv" }));
        return dt;
      },
      await fs.readFile(path.join(inputs, "售后工单.csv"), "utf8"),
    );
    await p.dispatchEvent("#drop", "dragover", { dataTransfer });
    assert(await p.locator("#drop.drag").count());
    await p.dispatchEvent("#drop", "drop", { dataTransfer });
    await dataTransfer.dispose();
    assert.equal(await p.locator(".picked li").count(), 2);
    await click("remove:0");
    assert.match(await p.locator(".filename").innerText(), /售后工单\.csv/);
    await fit(320, 390, 1440);
    console.log("PASS choose, drag and drop, removal, upload requirements");
    await see("picked", true);
    // Interrupt delivery of the first status response only. The batch remains
    // on the test server, and retry must never submit another file.
    let uploads = 0;
    p.on("request", (req) => {
      if (req.url().endsWith("/api/submit")) uploads++;
    });
    await p.route("**/api/batch", (route) => route.abort("internetdisconnected"), { times: 1 });
    await click("submit");
    await loc("refresh").waitFor();
    await checkCopy();
    await click("refresh");
    await p.locator("#rows").waitFor();
    await step("打标签");
    assert.equal(uploads, 1);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /ERR_INTERNET_DISCONNECTED/);
    errors.shift();
    console.log("PASS reconnect retrieves the real batch without re-uploading");
    assert.equal(await p.locator("#rows tr").count(), 10);
    assert.doesNotMatch(await p.locator("main").innerText(), /19900000001|ZZZ90000000000001/);
    await fit(320, 390, 768, 980, 1440);
    await click("step:2");
    await p.locator(".evidence").first().waitFor();
    await see("scanned", true);
    await checkCopy();
    await click("step:3");
    await click("next");
    await click("prev");
    await p.locator("#search").fill("软件版本");
    assert.equal(await p.locator("#rows tr").count(), 1);
    await click("edit:3");
    await p.selectOption("#action", "generalize");
    await see("strategy");
    await checkCopy();
    await save();
    assert.match(await p.locator("#rows").innerText(), /泛化/);
    await p.locator("#search").fill("");
    await click("facts");
    await p.locator("#facts input").first().fill("100001");
    await checkCopy();
    await save();
    if (opa === "yes") assert.match(await p.locator(".scope").innerText(), /重要数据候选/);
    await p.reload();
    await p.locator("#rows").waitFor();
    assert.match(await p.locator("#rows").innerText(), /泛化/);
    await see("tags", true);
    await fit(390);
    await see("tags-mobile");
    await fit(1440);
    await result();
    const file = await download("01-redacted.csv");
    assert.match(file.toString(), /1\.0\.x/);
    assert.equal(file.toString().match(/V-[0-9a-f]{24}/g).length, 3);
    assert.doesNotMatch(file.toString(), /19900000001|海岚市|ZZZ90000000000001/);
    assert.match((await download("tags.csv")).toString(), /泛化/);
    assert.match((await download("summary.md")).toString(), /脱敏摘要/);
    await click("preview:1");
    await p.locator("pre").waitFor();
    await close();
    await fit(320, 390);
    await see("result-mobile", true);
    await fit(1440);
    await see("result", true);
    await click("reopen");
    await click("retag");
    await step("打标签");
    await click("edit:3");
    await click("restore");
    await p.waitForFunction(() => document.querySelector("#action").value === "keep");
    await save();
    await result();
    assert.match((await download("01-redacted.csv")).toString(), /1\.0\.1/);
    await reset();
    console.log(
      "PASS four stages, facts, filters, strategy edits, reload, preview, three downloads and reprocessing",
    );
    await p.setViewportSize({ width: 375, height: 760 });
    await pick(
      "a/orders.csv",
      "b/orders.csv",
      "stream.json",
      "note.txt",
      ...(workbook ? ["input.xlsx"] : []),
    );
    await ready();
    await click("pending");
    await p.selectOption("#label", "owner_name");
    await p.waitForFunction(() => document.querySelector("#action").value === "mask");
    await save();
    await click("pending");
    await p.selectOption("#action", "clear");
    await save();
    await result();
    const left = (await download("01-redacted.csv")).toString();
    assert.match(left, /\[姓名\]/);
    const alias = left.match(/V-[0-9a-f]{24}/)[0];
    assert((await download("02-redacted.csv")).toString().includes(alias));
    assert.equal(JSON.parse((await download("03-redacted.json")).toString())[0].VIN, alias);
    assert.doesNotMatch((await download("04-redacted.txt")).toString(), /19900000001/);
    if (workbook) assert.equal((await download("05-redacted.xlsx")).subarray(0, 2).toString(), "PK");
    await reset();
    console.log("PASS same names, mixed file batch, unknowns and cross-file consistency on mobile");
    if (media) {
      for (const kind of ["image", "video"]) {
        await fit(1330);
        await pick(kind === "image" ? "front.png" : "front.mp4");
        await ready();
        await click("preview:1");
        await p.locator("#count").filter({ hasText: "检出" }).waitFor();
        if (kind === "video") await p.locator("#end").fill("12");
        await see("inspect-" + kind);
        const box = await p.locator("#photo").boundingBox();
        await p.mouse.move(box.x + box.width * 0.05, box.y + box.height * 0.06);
        await p.mouse.down();
        await p.mouse.move(box.x + box.width * 0.17, box.y + box.height * 0.14);
        await p.mouse.up();
        assert.equal(await p.locator("#ranges li").count(), 1);
        await p.locator("#boxes").click();
        await p.locator("#modal").waitFor({ state: "hidden" });
        assert.match(await p.locator("#rows").innerText(), /补遮 1 处/);
        await click("edit:1");
        await p.selectOption("#action", "expand");
        await save();
        await result();
        await click("preview:1");
        await p.locator("#count").filter({ hasText: "副本" }).waitFor();
        if (kind === "video") {
          const wait = p.waitForResponse((res) => res.url().endsWith("/preview/1/11"));
          await p.locator("#frame").fill("12");
          await p.locator("#frame").press("Tab");
          assert.equal((await wait).status(), 200);
          await p.locator("#count").filter({ hasText: "副本" }).waitFor();
        }
        const rgb = await p
          .locator("#photo")
          .evaluate((c) =>
            Array.from(
              c
                .getContext("2d")
                .getImageData(Math.round(c.width * 0.1), Math.round(c.height * 0.1), 1, 1).data,
            ),
          );
        assert(rgb.slice(0, 3).every((v) => v < 20));
        await see("masked-" + kind);
        await close();
        const data = await download(kind === "image" ? "01-redacted.png" : "01-redacted.mp4");
        assert(data.length > 1200);
        await reset();
        console.log(
          "PASS uploaded " +
            kind +
            " detection, extra region, expanded mask, readback, preview & download",
        );
      }
    }
    assert.deepEqual(errors, []);
    console.log("PASS 320-1440px, local requests only, no browser errors");
  } catch (error) {
    console.error(error.message);
    if (p)
      console.error(
        "UI status",
        await p.locator(".problem:visible,#notice:visible,main h2,.hint:visible").allTextContents(),
      );
    throw error;
  } finally {
    try {
      await context?.close();
    } finally {
      await browser.close();
    }
  }
}
run().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
