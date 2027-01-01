// End-to-end: two browsers on one list, both go offline, edit, reconnect, converge.
// Usage: start the server (python -m cartsync serve --port 8765 --db /tmp/e2e.db), then
//   BASE=http://127.0.0.1:8765 node e2e/offline.cjs
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

const BASE = process.env.BASE || "http://127.0.0.1:8765";

async function rows(page) {
  return page.$$eval("#items li", (lis) =>
    lis.map((li) => ({
      name: li.querySelector(".name").textContent,
      note: li.querySelector(".note").value,
      qty: Number(li.querySelector(".count").textContent),
      checked: li.querySelector(".tick").checked,
    })),
  );
}

async function waitSynced(page) {
  await page.waitForFunction(() => document.querySelector("#pending").dataset.count === "0", null, { timeout: 10000 });
}

async function itemRow(page, name) {
  return page.locator("#items li", { has: page.locator(".name", { hasText: name }) });
}

(async () => {
  const browser = await chromium.launch();
  const ana = await (await browser.newContext()).newPage();
  const ben = await (await browser.newContext()).newPage();
  const steps = [];

  await ana.goto(BASE + "/");
  await ana.fill("#list-title", "Weekend shop");
  await ana.click("#create button");
  await ana.waitForSelector("#app:not([hidden])");
  const url = ana.url();
  await ana.fill("#new-name", "milk");
  await ana.press("#new-name", "Enter");
  await ana.fill("#new-name", "eggs");
  await ana.press("#new-name", "Enter");
  await waitSynced(ana);
  steps.push("ana created the list and added 2 items");

  await ben.goto(url);
  await ben.waitForFunction(() => document.querySelectorAll("#items li").length === 2, null, { timeout: 10000 });
  assert.equal(await ben.textContent("#title"), "Weekend shop");
  steps.push("ben opened the shared link and sees both items");

  // both lose signal
  await ana.click("#offline");
  await ben.click("#offline");
  await (await itemRow(ana, "milk")).locator(".inc").click();
  await (await itemRow(ana, "eggs")).locator(".note").fill("free range");
  await (await itemRow(ana, "eggs")).locator(".note").press("Tab");
  await (await itemRow(ben, "milk")).locator(".inc").click();
  ben.once("dialog", (d) => d.accept("eggs (x12)"));
  await (await itemRow(ben, "eggs")).locator(".rename").click();
  await ben.fill("#new-name", "coffee");
  await ben.press("#new-name", "Enter");
  assert.equal(await ana.getAttribute("#pending", "data-count"), "2");
  assert.equal(await ben.getAttribute("#pending", "data-count"), "4");
  steps.push("offline: ana +1 milk and a note on eggs; ben +1 milk, renamed eggs, added coffee");

  // ben reloads the page while offline: his queued changes must survive
  await ben.reload();
  await ben.waitForSelector("#app:not([hidden])");
  assert.equal(await ben.getAttribute("#pending", "data-count"), "4");
  assert.equal((await rows(ben)).length, 3);
  steps.push("ben reloaded while offline: 4 queued changes and 3 items still there");

  await ana.click("#offline");
  await ben.click("#offline");
  await waitSynced(ana);
  await waitSynced(ben);
  // let each side pull the other's changes
  await ana.waitForFunction(() => document.querySelectorAll("#items li").length === 3, null, { timeout: 10000 });
  await ben.waitForFunction(
    () => [...document.querySelectorAll("#items li .note")].some((n) => n.value === "free range"),
    null,
    { timeout: 10000 },
  );
  await ana.waitForFunction(() => document.querySelector("#items li .count")?.textContent === "3", null, { timeout: 10000 });
  const a = await rows(ana);
  const b = await rows(ben);
  const expected = [
    { name: "milk", note: "", qty: 3, checked: false },
    { name: "eggs (x12)", note: "free range", qty: 1, checked: false },
    { name: "coffee", note: "", qty: 1, checked: false },
  ];
  assert.deepEqual(a, expected);
  assert.deepEqual(b, expected);
  steps.push("back online: both show milk ×3, 'eggs (x12)' with note 'free range', coffee");

  const snap = await (await fetch(`${BASE}/api/lists/${url.split("#")[1]}`)).json();
  assert.deepEqual(snap.items.map((i) => [i.name, i.qty]), [["milk", 3], ["eggs (x12)", 1], ["coffee", 1]]);
  steps.push(`server snapshot agrees (${snap.op_count} ops stored)`);

  await (await itemRow(ana, "coffee")).locator(".tick").check();
  await ana.click("#clear");
  await waitSynced(ana);
  await ben.waitForFunction(() => document.querySelectorAll("#items li").length === 2, null, { timeout: 10000 });
  steps.push("ana ticked coffee and cleared ticked items; ben's list dropped it");

  if (process.env.SHOT) await ben.screenshot({ path: process.env.SHOT, fullPage: true });
  await browser.close();
  for (const s of steps) console.log("ok -", s);
  console.log(`e2e passed (${steps.length} steps)`);
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
