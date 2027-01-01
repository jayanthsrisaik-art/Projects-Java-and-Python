import { test } from "node:test";
import assert from "node:assert/strict";
import { Replica, type KV, type SyncRequest, type SyncResponse } from "../src/replica.js";
import { canonical, parseHlc, type Op } from "../src/core.js";

const NOW = 1_767_258_000_000;

class MemKV implements KV {
  m = new Map<string, string>();
  get(k: string) {
    return this.m.get(k) ?? null;
  }
  set(k: string, v: string) {
    this.m.set(k, v);
  }
}

/** Minimal in-memory version of cartsync/protocol.py for client tests. */
class FakeServer {
  log: Op[] = [];
  now = NOW;
  loseNextResponse = false;
  down = false;
  handle = async (_list: string, req: SyncRequest): Promise<SyncResponse> => {
    if (this.down) throw new Error("network down");
    const accepted: string[] = [];
    const rejected: SyncResponse["rejected"] = [];
    for (const op of req.ops) {
      const existing = this.log.find((o) => o.id === op.id);
      if (existing) {
        if (canonical(existing) === canonical(op)) accepted.push(op.id);
        else rejected.push({ id: op.id, reason: "id_conflict", retry: false });
      } else if (op.kind === "add" && op.delta === 0) {
        rejected.push({ id: op.id, reason: "invalid: delta", retry: false });
      } else if (parseHlc(op.hlc)[0] > this.now + 60_000) {
        rejected.push({ id: op.id, reason: "clock_ahead", retry: true });
      } else {
        this.log.push(op);
        accepted.push(op.id);
      }
    }
    const resp = { server_time: this.now, cursor: this.log.length, more: false, accepted, rejected, ops: this.log.slice(req.since) };
    if (this.loseNextResponse) {
      this.loseNextResponse = false;
      throw new Error("response lost");
    }
    return resp;
  };
}

test("offline edits on two phones merge: increments add up, fields merge", async () => {
  const srv = new FakeServer();
  const a = new Replica("L", "ana", new MemKV(), () => NOW);
  const b = new Replica("L", "ben", new MemKV(), () => NOW);
  const milk = a.addItem("milk");
  await a.sync(srv.handle);
  await b.sync(srv.handle);
  assert.deepEqual(b.view().map((i) => i.name), ["milk"]);
  // both offline
  a.bump(milk, 1);
  a.setNote(milk, "2%");
  b.bump(milk, 1);
  b.rename(milk, "oat milk");
  assert.equal(a.pendingCount, 2);
  await a.sync(srv.handle);
  await b.sync(srv.handle);
  await a.sync(srv.handle);
  assert.deepEqual(a.view(), b.view());
  assert.deepEqual(a.view(), [{ id: milk, name: "oat milk", note: "2%", qty: 3, checked: false }]);
  assert.equal(a.pendingCount + b.pendingCount, 0);
});

test("pending ops survive a reload and are not resent twice", async () => {
  const srv = new FakeServer();
  const kv = new MemKV();
  const a = new Replica("L", "ana", kv, () => NOW);
  const id = a.addItem("bread");
  const again = new Replica("L", "ana", kv, () => NOW);
  assert.equal(again.pendingCount, 2);
  again.bump(id, 1);
  assert.match(kv.get("cartsync:list:L:ana")!, /"next":5/); // item id + 3 op ids used; counting survives the reload
  await again.sync(srv.handle);
  assert.equal(srv.log.length, 3);
  assert.equal(again.view()[0].qty, 2);
});

test("lost response: retry is idempotent, nothing duplicated", async () => {
  const srv = new FakeServer();
  const a = new Replica("L", "ana", new MemKV(), () => NOW);
  const id = a.addItem("eggs");
  a.bump(id, 1);
  srv.loseNextResponse = true;
  await assert.rejects(a.sync(srv.handle));
  assert.equal(a.pendingCount, 3);
  await a.sync(srv.handle);
  assert.equal(srv.log.length, 3);
  assert.equal(a.pendingCount, 0);
  assert.equal(a.view()[0].qty, 2);
});

test("network failure leaves local state usable", async () => {
  const srv = new FakeServer();
  srv.down = true;
  const a = new Replica("L", "ana", new MemKV(), () => NOW);
  a.addItem("tea");
  await assert.rejects(a.sync(srv.handle));
  assert.equal(a.view()[0].name, "tea");
  assert.equal(a.pendingCount, 2);
});

test("a phone whose clock is 10 minutes ahead is corrected and its pending ops re-stamped", async () => {
  const srv = new FakeServer();
  let normalNow = NOW;
  const normal = new Replica("L", "norm", new MemKV(), () => normalNow);
  const item = normal.addItem("rice");
  await normal.sync(srv.handle);
  // a fast phone edits before it has ever talked to the server
  const fast = new Replica("L", "fast", new MemKV(), () => NOW + 600_000);
  await fast.sync(srv.handle); // learns the offset; nothing pending yet
  const fresh = new Replica("L", "fast2", new MemKV(), () => NOW + 600_000);
  fresh.rename(item, "basmati rice"); // stamped 10 minutes in the future
  await fresh.sync(srv.handle);
  assert.equal(fresh.pendingCount, 0);
  const stored = srv.log.find((o) => o.id.startsWith("fast2:"))!;
  assert.ok(parseHlc(stored.hlc)[0] <= NOW + 60_000, "re-stamped within the server's window");
  assert.ok(Math.abs(fresh.clockOffsetMs + 600_000) < 5);
  // one second later the normal phone renames again: it must win
  srv.now += 1000;
  normalNow += 1000;
  await normal.sync(srv.handle);
  normal.rename(item, "jasmine rice");
  await normal.sync(srv.handle);
  await fresh.sync(srv.handle);
  await fast.sync(srv.handle);
  assert.equal(fresh.view()[0].name, "jasmine rice");
  assert.deepEqual(fast.view(), fresh.view());
});

test("server-refused ops are dropped and reported", async () => {
  const srv = new FakeServer();
  const a = new Replica("L", "ana", new MemKV(), () => NOW);
  const id = a.addItem("oats");
  // forge an invalid op as if an old client version had queued it
  (a as unknown as { emit: (i: string, b: object) => void }).emit(id, { kind: "add", delta: 0 });
  await a.sync(srv.handle);
  assert.equal(a.pendingCount, 0);
  assert.equal(a.dropped.length, 1);
  assert.equal(a.view()[0].qty, 1);
});

test("two tabs sharing storage do not clobber each other", async () => {
  const kv = new MemKV();
  const t1 = new Replica("L", "ana", kv, () => NOW);
  const t2 = new Replica("L", "ana", kv, () => NOW);
  const id = t1.addItem("apples");
  t2.bump(id, 1); // t2 loads t1's ops before writing
  t1.setChecked(id, true);
  const fresh = new Replica("L", "ana", kv, () => NOW);
  assert.deepEqual(fresh.view(), [{ id, name: "apples", note: "", qty: 2, checked: true }]);
  assert.equal(new Set(JSON.parse(kv.get("cartsync:list:L:ana")!).ops.map((o: Op) => o.id)).size, 4);
});

test("clearChecked deletes only ticked items", () => {
  const a = new Replica("L", "ana", new MemKV(), () => NOW);
  const x = a.addItem("x");
  a.addItem("y");
  a.setChecked(x, true);
  assert.equal(a.clearChecked(), 1);
  assert.deepEqual(a.view().map((i) => i.name), ["y"]);
  assert.throws(() => a.addItem("   "));
  assert.throws(() => a.bump(x, 0));
});
