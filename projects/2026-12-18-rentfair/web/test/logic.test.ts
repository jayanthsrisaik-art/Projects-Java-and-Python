import { test } from "node:test";
import assert from "node:assert/strict";
import { bidSummary, formatMoney, householdLink, parseMoney, parseNames, parseRoute, scaleToTotal } from "../src/logic.js";

test("parseMoney accepts common formats and rejects junk", () => {
  assert.equal(parseMoney("1,234.56"), 123456);
  assert.equal(parseMoney("$1200"), 120000);
  assert.equal(parseMoney("12.5"), 1250);
  assert.equal(parseMoney("0"), 0);
  assert.equal(parseMoney("12.345"), null);
  assert.equal(parseMoney("-5"), null);
  assert.equal(parseMoney("abc"), null);
  assert.equal(parseMoney(""), null);
});

test("formatMoney round-trips through parseMoney", () => {
  for (const c of [0, 5, 99, 100, 123456, 987654321]) assert.equal(parseMoney(formatMoney(c)), c);
  assert.equal(formatMoney(-4763100), "-47,631.00");
});

test("scaleToTotal is exact, proportional and deterministic", () => {
  assert.deepEqual(scaleToTotal([1, 1, 1], 100), [34, 33, 33]);
  assert.deepEqual(scaleToTotal([0, 0], 101), [51, 50]);
  assert.deepEqual(scaleToTotal([200, 100, 100], 300000), [150000, 75000, 75000]);
  const big = scaleToTotal([7_000_000_001, 3, 9_999_999_999], 9_000_000_000);
  assert.equal(big.reduce((a, b) => a + b, 0), 9_000_000_000);
  for (let seed = 1; seed < 200; seed++) {
    const vals = Array.from({ length: 2 + (seed % 6) }, (_, i) => (seed * 7919 + i * 104729) % 50000);
    const total = 1000 + seed * 37;
    const out = scaleToTotal(vals, total);
    assert.equal(out.reduce((a, b) => a + b, 0), total);
    assert.ok(out.every((v) => v >= 0));
  }
});

test("bidSummary reports what is left or over", () => {
  assert.deepEqual(bidSummary([100, 200], 300), { sum: 300, diff: 0, ok: true });
  assert.deepEqual(bidSummary([100, 150], 300), { sum: 250, diff: 50, ok: false });
  assert.equal(bidSummary([100, null], 100).ok, false);
});

test("routes keep tokens in the fragment", () => {
  assert.deepEqual(parseRoute("#/h/abc/tok"), { page: "household", id: "abc", token: "tok" });
  assert.deepEqual(parseRoute("#/created/abc"), { page: "created", id: "abc" });
  assert.deepEqual(parseRoute(""), { page: "create" });
  assert.equal(householdLink("http://x", "a b", "t/1"), "http://x/#/h/a%20b/t%2F1");
  assert.deepEqual(parseNames(" Ana \n\nBo\r\n"), ["Ana", "Bo"]);
});
