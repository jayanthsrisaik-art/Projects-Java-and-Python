// End-to-end check in a real browser against a live uvicorn server.
//   npm run build && node e2e/flow.cjs
// Needs Playwright (npm i -D playwright && npx playwright install chromium) and Python deps.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("playwright");

const PORT = Number(process.env.E2E_PORT || 8765);
const BASE = `http://127.0.0.1:${PORT}`;
const ROOT = path.resolve(__dirname, "..", "..");

async function waitForServer() {
  for (let i = 0; i < 100; i++) {
    try {
      const r = await fetch(`${BASE}/api/join/none`);
      if (r.status === 404) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("server did not start");
}

function check(cond, msg) {
  if (!cond) throw new Error("FAIL: " + msg);
  console.log("ok -", msg);
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "giftdraw-e2e-"));
  const server = spawn("python", ["-m", "uvicorn", "giftdraw.api:create_app", "--factory", "--port", String(PORT)], {
    cwd: ROOT, env: { ...process.env, GIFTDRAW_DB: path.join(dir, "e2e.db") }, stdio: "ignore",
  });
  const browser = await chromium.launch();
  try {
    await waitForServer();
    const orgCtx = await browser.newContext();
    const org = await orgCtx.newPage();
    org.on("dialog", (d) => d.accept());
    await org.goto(BASE + "/");
    await org.fill("#name", "Lab party");
    await org.fill("#budget", "€15");
    await org.click("text=One loop");
    await org.click("button[type=submit]");
    await org.waitForSelector("[data-testid=join-link]");
    const joinUrl = await org.inputValue("[data-testid=join-link]");
    check(/#\/join\//.test(joinUrl), "organizer gets a join link");

    const people = [["Asha", "Rao"], ["Vikram", "rao"], ["Tom", ""], ["Lena", ""], ["Kenji", ""]];
    const pages = {};
    for (const [name, hh] of people) {
      const ctx = await browser.newContext();
      const p = await ctx.newPage();
      p.on("dialog", (d) => d.accept());
      await p.goto(joinUrl);
      await p.fill("#jname", name);
      await p.fill("#jhh", hh);
      await p.click("button[type=submit]");
      await p.waitForSelector("[data-testid=wishlist]");
      await p.fill("[data-testid=wishlist]", `${name} likes tea`);
      await p.click("text=Save wishlist");
      await p.waitForSelector("text=Saved.");
      pages[name] = p;
    }
    check(Object.keys(pages).length === 5, "five people joined in separate browsers");

    await org.reload();
    await org.waitForSelector("[data-testid=feasibility]");
    const feas = await org.textContent("[data-testid=feasibility]");
    check(/Ready to draw 5 people/.test(feas), `feasibility shown: ${feas}`);
    check((await org.textContent("main")).includes("Asha · Vikram"), "household grouping shown case-insensitively");
    await org.click("[data-testid=draw]");
    await org.waitForSelector("text=Names are drawn");

    const pairs = {};
    for (const [name] of people) {
      const p = pages[name];
      await p.reload();
      await p.waitForSelector("[data-testid=recipient]");
      const recipient = (await p.textContent("[data-testid=recipient] .big")).trim();
      const wish = await p.textContent("[data-testid=recipient] .wish");
      check(wish === `${recipient} likes tea`, `${name} sees ${recipient}'s wishlist`);
      pairs[name] = recipient;
    }
    const names = people.map(([n]) => n);
    check(names.every((n) => pairs[n] && pairs[n] !== n), "nobody draws themselves");
    check(new Set(Object.values(pairs)).size === 5, "everyone receives exactly one gift");
    check(pairs.Asha !== "Vikram" && pairs.Vikram !== "Asha", "household members never draw each other");
    let cur = "Asha"; const seen = new Set();
    while (!seen.has(cur)) { seen.add(cur); cur = pairs[cur]; }
    check(seen.size === 5, "draw forms one loop");

    await org.reload();
    await org.waitForSelector("text=has looked");
    const adminText = await org.textContent("main");
    check(!adminText.includes("giving a gift to") && !adminText.includes("likes tea"), "organizer page shows no pairs or wishlists");
    check((await org.locator("text=has looked").count()) === 5, "organizer sees that all 5 have looked");
    await org.setViewportSize({ width: 390, height: 844 });
    await org.screenshot({ path: path.join(dir, "admin.png"), fullPage: true });
    await pages.Asha.screenshot({ path: path.join(dir, "me.png"), fullPage: true });
    console.log("screenshots in", dir);
    console.log("e2e passed");
  } finally {
    await browser.close();
    server.kill();
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
