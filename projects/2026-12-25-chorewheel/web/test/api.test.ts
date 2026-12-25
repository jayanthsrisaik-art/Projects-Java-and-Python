import { test } from "node:test";
import assert from "node:assert/strict";
import { Api, ApiError } from "../src/api.js";

function fakeFetch(status: number, body: unknown, seen: { url?: string; init?: RequestInit }) {
  return async (url: string, init?: RequestInit) => {
    seen.url = url;
    seen.init = init;
    return new Response(JSON.stringify(body), { status });
  };
}

test("posts JSON and returns the body", async () => {
  const seen: { url?: string; init?: RequestInit } = {};
  const api = new Api("http://x", fakeFetch(200, { done_by: 2 }, seen));
  assert.deepEqual(await api.done(1, "2026-12-25"), { done_by: 2 });
  assert.equal(seen.url, "http://x/api/done");
  assert.equal(seen.init?.method, "POST");
  assert.deepEqual(JSON.parse(String(seen.init?.body)), { chore_id: 1, day: "2026-12-25" });
});

test("string detail becomes the error message", async () => {
  const api = new Api("", fakeFetch(409, { detail: "already settled; undo it first" }, {}));
  await assert.rejects(api.skip(1, "2026-12-25"), (e: unknown) =>
    e instanceof ApiError && e.status === 409 && e.message === "already settled; undo it first");
});

test("validation detail list is joined", async () => {
  const api = new Api("", fakeFetch(422, { detail: [{ msg: "too big" }, { msg: "bad date" }] }, {}));
  await assert.rejects(api.addMember("x", 3), /too big; bad date/);
});

test("GET sends no body", async () => {
  const seen: { url?: string; init?: RequestInit } = {};
  await new Api("", fakeFetch(200, { today: "2026-12-25" }, seen)).state();
  assert.equal(seen.init?.method, "GET");
  assert.equal(seen.init?.body, undefined);
});
