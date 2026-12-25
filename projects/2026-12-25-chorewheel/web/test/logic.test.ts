import { test } from "node:test";
import assert from "node:assert/strict";
import {
  balanceBar, barScale, dayLabel, describeBalance, formatMinutes, groupByDay, plannedLoad, swapCandidates,
  type Member, type PlanItem,
} from "../src/logic.js";

const item = (over: Partial<PlanItem>): PlanItem => ({
  chore_id: 1, chore: "dishes", day: "2026-12-25", minutes: 20, assignee: 1, assignee_name: "Ana",
  pinned: false, note: "", changed: false, eligible: [1, 2, 3], ...over,
});
const member = (id: number, over: Partial<Member> = {}): Member => ({
  id, name: `m${id}`, share: 1, active: true, credit: 0, balance: 0, projected: 0, away_today: false, ...over,
});

test("formatMinutes", () => {
  assert.equal(formatMinutes(5), "5 min");
  assert.equal(formatMinutes(60), "1 h");
  assert.equal(formatMinutes(-95.4), "1 h 35 min");
});

test("describeBalance", () => {
  assert.equal(describeBalance(0.3), "even");
  assert.equal(describeBalance(-0.4), "even");
  assert.equal(describeBalance(30), "ahead 30 min");
  assert.equal(describeBalance(-97.1), "owes 1 h 37 min");
});

test("balanceBar is capped and sided", () => {
  assert.deepEqual(balanceBar(0, 100), { side: "even", pct: 0 });
  assert.deepEqual(balanceBar(50, 100), { side: "ahead", pct: 25 });
  assert.deepEqual(balanceBar(-300, 100), { side: "owes", pct: 50 });
});

test("barScale never below one hour", () => {
  assert.equal(barScale([member(1, { balance: 10 })]), 60);
  assert.equal(barScale([member(1, { balance: -10, projected: 120 })]), 120);
});

test("groupByDay keeps order and sums minutes per member", () => {
  const g = groupByDay([
    item({}), item({ chore_id: 2, minutes: 45 }), item({ day: "2026-12-26", assignee: 2 }),
    item({ day: "2026-12-26", assignee: null }),
  ]);
  assert.equal(g.length, 2);
  assert.deepEqual(g[0].minutesByMember, { 1: 65 });
  assert.deepEqual(g[1].minutesByMember, { 2: 20 });
  assert.equal(g[1].items.length, 2);
});

test("dayLabel", () => {
  assert.equal(dayLabel("2026-12-25", "2026-12-25"), "Today");
  assert.equal(dayLabel("2026-12-26", "2026-12-25"), "Tomorrow");
  assert.equal(dayLabel("2026-12-24", "2026-12-25"), "Yesterday");
  assert.equal(dayLabel("2026-12-27", "2026-12-25"), "Sun 27 Dec");
  assert.equal(dayLabel("2027-01-01", "2026-12-31"), "Tomorrow");
});

test("swapCandidates excludes assignee, inactive and ineligible", () => {
  const ms = [member(1), member(2, { active: false }), member(3), member(4)];
  assert.deepEqual(swapCandidates(item({ eligible: [1, 2, 3] }), ms).map((m) => m.id), [3]);
});

test("plannedLoad", () => {
  assert.deepEqual(plannedLoad([item({}), item({ assignee: 2, minutes: 5 }), item({ minutes: 10 })]), { 1: 30, 2: 5 });
});
