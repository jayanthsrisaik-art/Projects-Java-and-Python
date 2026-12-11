import { test } from "node:test";
import assert from "node:assert/strict";
import {
  adminLink, describeEvent, describeFeasibility, householdGroups, parseRoute, TokenVault, type KeyValueStore,
} from "../src/logic.js";

test("parseRoute recognises every page", () => {
  assert.deepEqual(parseRoute(""), { page: "home" });
  assert.deepEqual(parseRoute("#/"), { page: "home" });
  assert.deepEqual(parseRoute("#/admin/abc123"), { page: "admin", exchangeId: "abc123" });
  assert.deepEqual(parseRoute("#/admin/abc123/tok_-9"), { page: "admin", exchangeId: "abc123", token: "tok_-9" });
  assert.deepEqual(parseRoute("#/join/Xy-z"), { page: "join", code: "Xy-z" });
  assert.deepEqual(parseRoute("#/me/abc/t0k"), { page: "me", exchangeId: "abc", token: "t0k" });
});

test("parseRoute rejects unsafe or unknown paths", () => {
  assert.equal(parseRoute("#/admin/../etc").page, "notfound");
  assert.equal(parseRoute("#/join/a b").page, "notfound");
  assert.equal(parseRoute("#/join/a/b").page, "notfound");
  assert.equal(parseRoute("#/elsewhere").page, "notfound");
  assert.equal(parseRoute("#/admin").page, "notfound");
});

test("links keep secrets in the fragment", () => {
  const link = adminLink("http://localhost:8000", "e1", "secret");
  assert.equal(link, "http://localhost:8000/#/admin/e1/secret");
  assert.ok(new URL(link).pathname === "/" && new URL(link).hash.includes("secret"));
});

class MemStore implements KeyValueStore {
  data = new Map<string, string>();
  getItem(k: string) { return this.data.get(k) ?? null; }
  setItem(k: string, v: string) { this.data.set(k, v); }
  removeItem(k: string) { this.data.delete(k); }
}

test("TokenVault stores tokens per exchange and survives blocked storage", () => {
  const vault = new TokenVault(new MemStore());
  vault.saveOrganizer("a", "org-a");
  vault.saveParticipant("a", "me-a");
  vault.saveParticipant("b", "me-b");
  assert.equal(vault.organizer("a"), "org-a");
  assert.equal(vault.organizer("b"), null);
  vault.forgetParticipant("a");
  assert.equal(vault.participant("a"), null);
  assert.equal(vault.participant("b"), "me-b");
  const broken = new TokenVault({
    getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); }, removeItem() { throw new Error("blocked"); },
  });
  broken.saveOrganizer("x", "y");
  assert.equal(broken.organizer("x"), null);
  broken.forgetParticipant("x");
});

test("describeFeasibility formats counts and failures", () => {
  assert.deepEqual(describeFeasibility({ feasible: true, reason: null, message: "OK", count: 22296, givers: [], receivers: [] }, 9),
    { tone: "ok", text: "Ready to draw 9 people — 22,296 possible draws." });
  assert.deepEqual(describeFeasibility({ feasible: true, reason: null, message: "OK", count: null, givers: [], receivers: [] }, 40),
    { tone: "ok", text: "Ready to draw 40 people." });
  const bad = describeFeasibility({ feasible: false, reason: "hall", message: "Ana, Ben and Cai ...", givers: [], receivers: [] }, 5);
  assert.equal(bad.tone, "bad");
  assert.equal(bad.text, "Ana, Ben and Cai ...");
});

test("describeEvent never names people and explains repairs", () => {
  assert.equal(describeEvent({ at: 0, kind: "drawn", method: "rejection", changed: 0 }), "Names drawn uniformly at random");
  assert.equal(describeEvent({ at: 0, kind: "withdrawn", method: "min_change", changed: 1 }),
    "A participant was withdrawn; repaired with the fewest possible changes: 1 person's recipient changed");
  assert.equal(describeEvent({ at: 0, kind: "withdrawn", method: null, changed: 0 }), "A participant was removed");
  assert.equal(describeEvent({ at: 0, kind: "late_join", method: "splice", changed: 1 }),
    "Late joiner added spliced into one existing pair: 1 person's recipient changed");
  assert.equal(describeEvent({ at: 0, kind: "withdrawn", method: "redraw", changed: 4 }),
    "A participant was withdrawn; repaired by redrawing the loop: 4 people's recipient changed");
});

test("householdGroups groups case-insensitively and skips singletons", () => {
  const groups = householdGroups([
    { name: "Asha", household: "Rao" }, { name: "Vikram", household: " rao" }, { name: "Tom", household: "Becker" },
    { name: "Kenji", household: "" },
  ]);
  assert.deepEqual(groups, ["Asha · Vikram"]);
});
