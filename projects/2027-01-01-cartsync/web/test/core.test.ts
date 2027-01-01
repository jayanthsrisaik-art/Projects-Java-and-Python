import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { HLC, compareHlc, formatHlc, materialize, parseHlc, type Op } from "../src/core.js";

type Case = { name: string; ops: Op[]; expected: unknown };
const cases = (JSON.parse(readFileSync(new URL("../../../samples/vectors.json", import.meta.url), "utf8")) as { cases: Case[] }).cases;

function* permutations<T>(xs: T[]): Generator<T[]> {
  if (xs.length <= 1) {
    yield xs;
    return;
  }
  for (let i = 0; i < xs.length; i++) {
    const rest = [...xs.slice(0, i), ...xs.slice(i + 1)];
    for (const p of permutations(rest)) yield [xs[i], ...p];
  }
}

function seeded(seed: number) {
  let s = seed >>> 0;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
}

for (const c of cases) {
  test(`vector: ${c.name} (every order)`, () => {
    if (c.ops.length <= 6) {
      for (const p of permutations(c.ops)) assert.deepEqual(materialize(p), c.expected);
    } else {
      const rnd = seeded(7);
      for (let i = 0; i < 300; i++) {
        const p = [...c.ops].sort(() => rnd() - 0.5);
        assert.deepEqual(materialize(p), c.expected);
      }
    }
  });
}

test("sample file merges to the same list as the Python CLI", () => {
  const ops = (JSON.parse(readFileSync(new URL("../../../samples/two_phones_offline.json", import.meta.url), "utf8")) as { ops: Op[] }).ops;
  const expected = JSON.parse(readFileSync(new URL("../../../samples/two_phones_offline.expected.json", import.meta.url), "utf8"));
  assert.deepEqual(materialize(ops), expected);
});

test("hlc stays monotonic when the wall clock goes back", () => {
  let t = 5000;
  const h = new HLC("a", () => t);
  const a = h.now();
  t = 4000;
  const b = h.now();
  assert.equal(compareHlc(a, b), -1);
  assert.deepEqual(parseHlc(b).slice(0, 2), [5000, 1]);
});

test("hlc stamps after observing sort after the remote stamp", () => {
  const h = new HLC("b", () => 1000);
  const remote = formatHlc(90000, 7, "a");
  h.observe(remote);
  assert.equal(compareHlc(h.now(), remote), 1);
});

test("node id breaks ties", () => {
  assert.equal(compareHlc(formatHlc(1, 0, "a"), formatHlc(1, 0, "b")), -1);
  assert.throws(() => parseHlc("nope"));
});
