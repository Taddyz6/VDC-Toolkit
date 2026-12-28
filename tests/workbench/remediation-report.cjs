// Cross-check the read-only remedy timeline against the unchanged task archive and dated copies.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const { createHash } = require("node:crypto");

module.exports = function reportChecks({ $, click, layout, capture }) {
  let base, pending;
  const records = () => $(".remedy-archive");
  const digest = (s) => createHash("sha256").update(s).digest("hex");
  const privateNote =
    /请补充回查结果|已抽查确认|已检查到期副本|已移除过期文件|内部验收结论|回查授权到期副本|本次历史任务内部意见|原始材料名/;
  const privateText = new RegExp(privateNote.source + "|ZZZ900|990000|apply0|biz0|audit0");
  async function download({ remedy = false, scale = false, history = false, business = false } = {}) {
    await click(history ? "下载含整改进展的内审报告" : "下载内审报告");
    const dialog = $("#modal");
    const more = dialog.locator(".remediation-option input");
    await dialog.waitFor();
    assert.equal(await more.count(), business ? 0 : 1);
    const restricted = dialog.locator(".scale-option input");
    if (!business) {
      assert.equal(await more.isChecked(), history);
      if (remedy) await more.check();
      assert.equal(await dialog.locator(".remediation-preview").isVisible(), remedy);
    } else assert.doesNotMatch(await dialog.innerText(), /历次整改|整改进展|验收通过/);
    assert.equal(await restricted.count(), scale ? 1 : 0);
    if (scale) {
      assert(!(await restricted.isChecked()));
      await restricted.check();
      if (remedy) await capture("audit-appendix-choices");
    }
    assert.doesNotMatch(await dialog.innerText(), privateText);
    const [file] = await Promise.all([
      dialog.page().waitForEvent("download"),
      click("下载 Markdown", dialog),
    ]);
    await dialog.waitFor({ state: "hidden" });
    const text = await fs.readFile(await file.path(), "utf8");
    assert.equal(file.suggestedFilename().includes("-remediation-"), remedy);
    assert.equal(text.includes("## 历次整改跟进"), remedy);
    assert.equal(text.includes("受限预警附录"), scale);
    if (!scale) assert.doesNotMatch(text, /wrn-|sra-|内部管理线/);
    assert.doesNotMatch(text, privateText);
    return text;
  }
  async function timeline() {
    await click("整改记录", $(".tabs"));
    await records().waitFor();
    assert.doesNotMatch(await records().innerText(), /undefined|NaN|wrn-|sra-/);
  }
  async function overview() {
    await click("复核摘要", $(".tabs"));
    await $(".remediation").waitFor();
  }
  async function verify(text, ok) {
    const area = records().locator(".verify-report");
    await area
      .locator("input")
      .setInputFiles({ name: "ignored-name.md", mimeType: "text/markdown", buffer: Buffer.from(text) });
    await area
      .locator("[role=status]")
      .filter({ hasText: ok ? "摘要匹配" : "未匹配" })
      .waitFor();
    assert.doesNotMatch(await area.innerText(), /ignored/);
  }
  return {
    async archive() {
      await timeline();
      assert.match(await records().innerText(), /副本留存与清理/);
      assert.equal(await records().getByRole("button", { name: /下载/ }).count(), 0);
      await overview();
      await click("完成归档");
      await click("确认归档", $("#modal"));
      await $("#modal").waitFor({ state: "hidden" });
      await $(".remediation").waitFor();
      base = await download();
    },
    async pending() {
      assert.equal(await download(), base);
      await timeline();
      pending = await download({ remedy: true, history: true });
      assert(pending.startsWith(base));
      assert.match(pending, /待验收/);
      assert(pending.includes(digest(base)));
      assert.doesNotMatch(pending, /验收通过/);
      await records().locator(".verify-report input").waitFor({ state: "attached" });
      await verify(pending, true);
      await verify(pending + "x", false);
      await overview();
      console.log(
        "PASS archived while open, frozen original and optional progress during acceptance, personal file check",
      );
    },
    async accepted() {
      await timeline();
      const history = records();
      assert.equal(await history.locator(".remedy-entry").count(), 5);
      await history.locator(".case-attachment summary").click();
      const raw = await history.innerText();
      for (const word of [
        "请回查授权到期副本",
        "已移除过期文件",
        "请补充回查结果",
        "缺少复查依据",
        "已抽查确认无残留",
        "内部验收结论",
      ])
        assert(raw.includes(word), word);
      assert.equal(await history.locator(".verify-report").count(), 0);
      await layout();
      await capture("audit-reviewed");
      await history.page().setViewportSize({ width: 390, height: 880 });
      await capture("audit-reviewed-mobile");
      await history.page().setViewportSize({ width: 1410, height: 950 });
      const both = await download({ scale: true, history: true, remedy: true });
      assert.match(both, /退回 1 次/);
      assert.match(both, /原归档报告（含受限预警附录） SHA-256/);
      assert.match(both, /副本留存与清理/);
      assert.match(both, /缺少复查依据/);
      assert.match(both, /验收通过/);
      await verify(both, true);
      await verify(pending, false);
      await overview();
      console.log(
        "PASS chronological evidence, assigned-only acceptance notes, independent warning and remedy appendices",
      );
    },
    async recovered() {
      assert.equal(await download(), base);
      await timeline();
      assert.equal(await records().locator(".remedy-entry").count(), 5);
      assert.doesNotMatch(await records().textContent(), /内部验收结论|本次历史任务内部意见/);
      await verify(pending, true);
      const done = await download({ history: true, remedy: true });
      assert(done.startsWith(base));
      assert.match(done, /验收通过/);
      assert.match(done, /提交 2 次/);
      await verify(done, true);
      await verify(pending, true);
      await layout();
      await capture("audit-owner");
    },
    async business() {
      await $("#filters button").last().click();
      await $("#tasks .task").filter({ hasText: "已归档" }).click();
      await $("#desk").getByRole("button", { name: "下载内审报告" }).waitFor();
      assert.equal(await $(".tabs").getByRole("button", { name: "整改记录" }).count(), 0);
      assert.doesNotMatch(await $("#desk").textContent(), privateNote);
      assert.equal(await download({ business: true }), base);
      console.log(
        "PASS original report stable across roles, owner can recheck two dated copies, business role cannot access remediation",
      );
    },
  };
};
