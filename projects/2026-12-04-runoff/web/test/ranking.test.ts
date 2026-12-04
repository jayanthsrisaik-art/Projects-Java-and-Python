import { test } from "node:test";
import assert from "node:assert/strict";
import { add, initial, move, ordinal, remove, validate } from "../src/ranking.js";

const C = ["Lisbon", "Kraków", "Valencia"];

test("add, move and remove keep a valid ranking", () => {
  let s = initial(C);
  assert.equal(validate(s), "Rank at least one choice.");
  s = add(add(s, "Valencia"), "Lisbon");
  assert.deepEqual(s.ranked, ["Valencia", "Lisbon"]);
  assert.deepEqual(s.unranked, ["Kraków"]);
  s = move(s, "Lisbon", -1);
  assert.deepEqual(s.ranked, ["Lisbon", "Valencia"]);
  assert.equal(move(s, "Lisbon", -1), s, "moving past the top is a no-op");
  assert.equal(move(s, "Valencia", 1), s, "moving past the bottom is a no-op");
  s = remove(s, "Lisbon", C);
  assert.deepEqual(s.ranked, ["Valencia"]);
  assert.deepEqual(s.unranked, ["Lisbon", "Kraków"], "removed choice returns in ballot order");
  assert.equal(validate(s), null);
});

test("adding twice or removing an unranked choice changes nothing", () => {
  const s = add(initial(C), "Kraków");
  assert.equal(add(s, "Kraków"), s);
  assert.equal(remove(s, "Lisbon", C), s);
});

test("ordinals", () => {
  assert.deepEqual([1, 2, 3, 4, 11, 12, 13, 21, 22, 103, 111].map(ordinal),
    ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "103rd", "111th"]);
});
