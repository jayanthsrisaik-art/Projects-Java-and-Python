// End-to-end: create a household in the UI, bid from three browsers, solve, check.
// Usage: start the server (python -m rentfair serve --port 8765 --db e2e.db), then
//   node web/e2e/flow.cjs http://127.0.0.1:8765
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

const BASE = process.argv[2] || "http://127.0.0.1:8765";
const BIDS = { Ana: ["1500", "900", "600"], Bo: ["1200", "1100", "700"] };

(async () => {
  const browser = await chromium.launch();
  try {
    const org = await browser.newPage();
    await org.goto(BASE + "/");
    await org.click("button[type=submit]");
    await org.waitForSelector("#admin-link");
    const links = {};
    for (const a of await org.$$("a[data-member]")) links[await a.getAttribute("data-member")] = await a.getAttribute("href");
    const adminUrl = await org.getAttribute("#admin-link", "href");
    assert.deepEqual(Object.keys(links), ["Ana", "Bo", "Cy"]);

    for (const name of ["Ana", "Bo", "Cy"]) {
      const ctx = await browser.newContext();
      const p = await ctx.newPage();
      await p.goto(links[name]);
      await p.waitForSelector("#bids");
      if (BIDS[name]) {
        for (let j = 0; j < 3; j++) await p.fill(`input[data-room="${j}"]`, BIDS[name][j]);
      } else {
        // Cy types rough numbers and lets the app scale them to the rent.
        for (let j = 0; j < 3; j++) await p.fill(`input[data-room="${j}"]`, "1");
        await p.click("text=Scale to rent");
      }
      assert.match(await p.textContent(".summary"), /Adds up to the rent/);
      await p.click("#bids button[type=submit]");
      await p.waitForSelector("text=Your bid (submitted");
      await ctx.close();
    }

    await org.goto(adminUrl);
    await org.waitForSelector("#solve");
    assert.equal(await org.locator(".status li.done").count(), 3);
    await org.click("#solve");
    await org.waitForSelector("#result");
    const rows = await org.$$eval("#result tr", (trs) => trs.slice(1).map((tr) => [...tr.children].map((td) => td.textContent)));
    console.log("organizer sees:", JSON.stringify(rows));
    assert.deepEqual(rows, [["Ana", "Big room", "1,300.00"], ["Bo", "Middle room", "900.00"], ["Cy", "Small room", "800.00"]]);

    const ctx = await browser.newContext();
    const bo = await ctx.newPage();
    await bo.goto(links.Bo);
    await bo.waitForSelector("#why");
    const why = await bo.$$eval("#why tr", (trs) => trs.slice(1).map((tr) => tr.lastElementChild.textContent));
    console.log("Bo's surplus per room:", JSON.stringify(why));
    assert.deepEqual(why, ["-100.00", "200.00", "-100.00"]);
    assert.equal(await bo.locator("#bids").count(), 0, "bidding form hidden after solve");
    console.log("e2e OK");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
