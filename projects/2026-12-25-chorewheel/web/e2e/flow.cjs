// End-to-end check: seed the sample house, start the real server with a pinned
// clock, and drive the UI in Chromium. Run from web/: `npm run build && npm run e2e`.
const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..", "..");
const PY = process.env.PYTHON || "python3";
const PORT = 8765 + Math.floor(Math.random() * 1000);
const BASE = `http://127.0.0.1:${PORT}`;

async function waitFor(url, ms = 15000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { if ((await fetch(url)).ok) return; } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error("server did not start");
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "chorewheel-e2e-"));
  const db = path.join(dir, "house.db");
  execFileSync(PY, ["-m", "chorewheel", "seed", "samples/house.json", "--db", db], { cwd: ROOT });
  const server = spawn(PY, ["-m", "chorewheel", "serve", "--db", db, "--port", String(PORT), "--today", "2026-12-25"],
    { cwd: ROOT, stdio: "ignore" });
  const browser = await chromium.launch();
  try {
    await waitFor(`${BASE}/api/state`);
    const page = await browser.newPage();
    await page.goto(BASE);
    await page.waitForSelector('[data-member="Ana"]');
    const balance = async (name) => page.locator(`[data-member="${name}"] .balance`).textContent();
    assert.equal(await balance("Ana"), "ahead 2 h 46 min");
    assert.equal(await balance("Chi"), "owes 1 h 59 min");

    // Chi cooks today (most behind): mark done, balance improves by 45 - 15 = 30 minutes
    const cook = page.locator('#today [data-chore="cook dinner"]');
    assert.match(await cook.locator(".assignee").textContent(), /Chi/);
    await cook.getByRole("button", { name: "Done" }).click();
    await page.waitForSelector('#today .settled[data-chore="cook dinner"]');
    assert.equal(await balance("Chi"), "owes 1 h 29 min");

    // Undo restores it
    await page.locator('#today .settled[data-chore="cook dinner"]').getByRole("button", { name: "Undo" }).click();
    await page.waitForSelector('#today .row:not(.settled)[data-chore="cook dinner"]');
    assert.equal(await balance("Chi"), "owes 1 h 59 min");

    // Swap tomorrow's dishes (Ben) to Eli and accept it
    const row = page.locator('#plan [data-chore="dishes"][data-day="2026-12-26"]');
    assert.match(await row.locator(".assignee").textContent(), /Ben/);
    await row.getByLabel("hand to").selectOption({ label: "Eli" });
    await page.getByRole("button", { name: "Accept as Eli" }).click();
    await page.waitForSelector('#plan [data-chore="dishes"][data-day="2026-12-26"] .tag:text("swapped")');
    assert.match(await row.locator(".assignee").textContent(), /^Eli/);

    // A trip for Ben removes him from those days
    await page.locator('#add-away select').selectOption({ label: "Ben" });
    await page.fill('#add-away input[name="away-start"]', "2026-12-30");
    await page.fill('#add-away input[name="away-end"]', "2026-12-31");
    await page.locator('#add-away button').click();
    await page.waitForFunction(() => document.querySelector("#setup").textContent.includes("Ben away 2026-12-30 – 2026-12-31"));
    for (const day of ["2026-12-30", "2026-12-31"]) {
      const names = await page.locator(`#plan [data-day="${day}"] .assignee`).allTextContents();
      assert.ok(names.length > 0 && names.every((n) => !n.startsWith("Ben")), `${day}: ${names}`);
    }

    // Server-side validation surfaces in the error banner
    await page.fill('#add-member input[name="member-name"]', "Ana");
    await page.locator('#add-member button').click();
    await page.waitForSelector('#error:not([hidden])');
    assert.match(await page.locator("#error").textContent(), /already exists/);

    // Names are rendered as text, not markup
    await page.fill('#add-member input[name="member-name"]', "<img src=x onerror=alert(1)>");
    await page.locator('#add-member button').click();
    await page.waitForSelector('[data-member="<img src=x onerror=alert(1)>"]');
    assert.equal(await page.locator("#balances img").count(), 0);
    // someone who joins today owes nothing for chores done before they arrived
    assert.equal(await balance("<img src=x onerror=alert(1)>"), "even");

    await page.screenshot({ path: path.join(dir, "e2e.png"), fullPage: true });
    console.log(`e2e ok (screenshot: ${path.join(dir, "e2e.png")})`);
  } finally {
    await browser.close();
    server.kill();
  }
})().catch((e) => { console.error(e); process.exit(1); });
