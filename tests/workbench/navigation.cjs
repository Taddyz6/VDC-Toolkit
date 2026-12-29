// Use two departments with overlapping batches and one open scale review.
const assert = require("node:assert/strict");

module.exports = async function run({ entry, applicant, business, compliance, login, use, capture }) {
  const wide = { width: 1410, height: 900 };
  const phone = { width: 390, height: 844 };
  const resize = async (page, size) => {
    await page.setViewportSize(size);
    assert(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      "Overflow at " + size.width,
    );
  };
  assert.equal(await entry.locator(".roles section").count(), 3);
  assert.equal(await entry.locator("details[open]").count(), 0);
  assert.equal(await entry.locator("article a").count(), 6);
  await resize(entry, { width: 320, height: 760 });
  await entry.locator('nav a[href="#role-compliance"]').click();
  assert(await entry.locator("#role-compliance:target").isVisible());
  await resize(entry, wide);

  for (const [page, expected] of [
    [applicant, ["home", "new", "grade"]],
    [business, ["home", "grade"]],
    [compliance, ["home", "grade", "evaluate", "alerts", "audit"]],
  ]) {
    await page.locator("#desk[data-ready]").waitFor();
    const visible = () =>
      page.locator("#navigation button:visible").evaluateAll((btns) => btns.map((n) => n.id));
    assert.deepEqual(await visible(), expected);
    await resize(page, phone);
    assert(await page.locator("#navigation").isHidden());
    await page.click("#menu");
    assert.deepEqual(await visible(), expected);
    assert.equal(await page.locator("#menu").getAttribute("aria-expanded"), "true");
    await page.keyboard.press("Escape");
    await page.locator("#nav-drawer").waitFor({ state: "hidden" });
    assert(await page.locator("#menu:focus").count());
    await page.click("#menu");
    await resize(page, wide);
    await page.locator("#nav-host #navigation").waitFor();
    assert.deepEqual(await visible(), expected);
    assert.equal(await page.locator("#navigation").count(), 1);
  }
  console.log("PASS three role columns, authorized menus, Escape focus and resize");

  await applicant.click("#new");
  await applicant.locator("#org-scope").waitFor();
  const draft = applicant.locator(".submitline input[type=checkbox]").first();
  await draft.check();
  const query = applicant.locator("#search");
  const cards = applicant.locator("#tasks .task");
  await query.fill("车机重启");
  await query.press("Enter");
  assert(await applicant.locator("#tasks:focus").count());
  assert.equal(await cards.count(), 2);
  const key = (await cards.first().locator(".meta2 span").textContent()).split(" ")[0];
  await query.fill(key.toLowerCase());
  assert.equal(await cards.count(), 1);
  const type = (kind) => applicant.locator('.kind-filter input[value="' + kind + '"]');
  await type("image").check();
  assert.equal(await cards.count(), 0);
  await type("service").check();
  assert.equal(await cards.count(), 1);
  await query.fill("没有匹配记录");
  await applicant.getByRole("button", { name: "重置搜索", exact: true }).click();
  assert.equal(await cards.count(), 2);
  assert.equal(await query.inputValue(), "");
  assert.equal(await applicant.locator("#task-search input:checked").count(), 0);
  assert(await draft.isChecked(), "Searching must not reset the current form");
  const other = await login("applicant", 1);
  await other.locator("#desk[data-ready]").waitFor();
  await other.fill("#search", key);
  await other.click("#task-search button[type=submit]");
  assert.equal(await other.locator("#tasks .task").count(), 0);
  assert(!new URL(other.url()).search, "Queries stay out of the URL");
  console.log("PASS combined search, draft preservation and separation of departments");

  use(compliance);
  for (const width of [320, 375, 390, 555, 556, 740, 768, 900, 920, 1100, 1101, 1180, 1280, 1440, 1920]) {
    await resize(compliance, { width, height: 900 });
    const within = await compliance.evaluate(() => {
      const section = document.querySelector(".hero").getBoundingClientRect();
      return [...document.querySelectorAll(".kind-filter label:not([hidden])")].every(
        (l) => l.getBoundingClientRect().bottom <= section.bottom + 1,
      );
    });
    assert(within, "Filters extend below the banner at " + width);
  }
  await resize(compliance, phone);
  await compliance.click("#menu");
  await capture("mobile-menu");
  await compliance.click("#nav-drawer #audit");
  await compliance.locator("#desk .audit-grid").waitFor();
  assert.equal(await compliance.locator("#audit").getAttribute("aria-current"), "page");
  await compliance.click("#filter-scale input");
  assert(await compliance.locator("#tasks .scale-card").count());
  assert.equal(await compliance.locator("#tasks .task:not(.scale-card)").count(), 0);
  await compliance.click("#task-toggle");
  assert(await compliance.locator("#task-list").isHidden());
  await compliance.click("#task-search button[type=submit]");
  assert(await compliance.locator("#task-list").isVisible());
  await compliance.click("#reset-search");
  await compliance.click("#menu");
  await compliance.click("#help");
  await compliance.locator("#modal").waitFor();
  assert(!(await compliance.locator("#nav-drawer").isVisible()));
  await compliance.keyboard.press("Escape");
  await compliance.click("#menu");
  await compliance.click("#home");
  await compliance.locator("#desk .meta").waitFor();
  assert.equal(await compliance.locator("#home").getAttribute("aria-current"), "page");
  assert.equal(await compliance.locator("#filters button").first().getAttribute("aria-pressed"), "true");
  await resize(compliance, wide);
  await compliance.locator("#tasks .scale-card").click();
  await compliance.locator("#desk .scale-heading").waitFor();
  await capture("scale-inbox");
  console.log("PASS mobile search and drawer actions, help and return to assigned work");
};
