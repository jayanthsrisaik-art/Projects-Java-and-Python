import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { bars, headline, notes, parseRoute, pct, transferText, type ResultsJson } from "../src/results.js";

// The CLI's JSON for samples/council_cvr.csv has the same shape as /results.
const raw = JSON.parse(readFileSync(new URL("../../../samples/council_expected.json", import.meta.url), "utf8"));
const res: ResultsJson = { ...raw, election: { title: "Council", voters: 49, ballots_cast: 49, tiebreak_seed: "council-2026" } };

test("headline reports the final-round share", () => {
  assert.equal(headline(res), "Birch wins in round 3 with 25 of 45 continuing ballots (55.6%).");
});

test("bars mark winner, eliminated and out candidates", () => {
  const r1 = bars(res.rounds[0], res.winner, false, res.candidates);
  assert.deepEqual(r1.map((b) => [b.name, b.status]),
    [["Alder", "continuing"], ["Birch", "continuing"], ["Dogwood", "continuing"], ["Cedar", "eliminated-now"]]);
  const last = bars(res.rounds[2], res.winner, true, res.candidates);
  assert.equal(last[0].name, "Birch");
  assert.equal(last[0].status, "winner");
  assert.equal(last.filter((b) => b.status === "out").length, 2);
});

test("transfer text names exhaustion reasons", () => {
  assert.equal(transferText(res.rounds[1]),
    "Dogwood eliminated. Ballots moved: 6 → Alder, 3 → Birch, 1 → exhausted (overvote), 1 → exhausted (skipped ranks).");
  assert.equal(transferText(res.rounds[2]), "");
});

test("tie-break explanation", () => {
  const r = { ...res.rounds[0], tiebreak: { method: "previous_round" as const, tied: ["Cedar", "Dogwood"], decided_by_round: 1 } };
  assert.match(transferText(r), /tied with Dogwood; fewer votes in round 1/);
});

test("notes flag plurality and cycle", () => {
  const n = notes(res);
  assert.ok(n.some((s) => s.startsWith("Alder had the most first choices")));
  assert.ok(n.some((s) => s.includes("cycle")));
  assert.ok(n.some((s) => s.startsWith("3 ballot(s) ran out")));
});

test("pct and routes", () => {
  assert.equal(pct(1, 3), 33.3);
  assert.equal(pct(1, 0), 0);
  assert.deepEqual(parseRoute("#/vote/abc/t0k"), { page: "vote", id: "abc", token: "t0k" });
  assert.deepEqual(parseRoute("#/results/abc"), { page: "results", id: "abc" });
  assert.deepEqual(parseRoute("#/admin/abc"), { page: "admin", id: "abc" });
  assert.deepEqual(parseRoute(""), { page: "new" });
  assert.deepEqual(parseRoute("#/vote/abc"), { page: "new" });
});
