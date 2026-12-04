import { test } from "node:test";
import assert from "node:assert/strict";
import { ApiError, client, splitCandidates } from "../src/api.js";

function fakeFetch(responses: Array<() => Response>) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const f = (async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const next = responses.shift();
    if (!next) throw new Error("no more responses");
    return next();
  }) as unknown as typeof fetch;
  return { f, calls };
}
const ok = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status });
const netErr = () => { throw new TypeError("fetch failed"); };

test("cast retries network failures with the identical request", async () => {
  const { f, calls } = fakeFetch([netErr, netErr, ok({ receipt: "aaaa-bbbb", replayed: true })]);
  const r = await client(f).cast("e1", "tok", ["A", "B"]);
  assert.deepEqual(r, { receipt: "aaaa-bbbb", replayed: true });
  assert.equal(calls.length, 3);
  assert.equal(new Set(calls.map((c) => String(c.init?.body))).size, 1);
  const headers = calls[0].init?.headers as Record<string, string>;
  assert.equal(headers.Authorization, "Bearer tok");
});

test("cast does not retry when the server answered", async () => {
  const { f, calls } = fakeFetch([ok({ detail: "this token has already been used for a different ballot" }, 409)]);
  await assert.rejects(client(f).cast("e1", "tok", ["A"]), (e: unknown) =>
    e instanceof ApiError && e.status === 409 && e.message.includes("already been used"));
  assert.equal(calls.length, 1);
});

test("validation errors become readable messages", async () => {
  const { f } = fakeFetch([ok({ detail: [{ loc: ["body"], msg: "bad" }] }, 422)]);
  await assert.rejects(client(f).create("t", ["a"], 1), (e: unknown) => e instanceof ApiError && e.message === "invalid input");
});

test("close sends the admin key header", async () => {
  const { f, calls } = fakeFetch([ok({ status: "closed" })]);
  await client(f).close("e 1", "k3y");
  assert.equal(calls[0].url, "/api/elections/e%201/close");
  assert.equal((calls[0].init?.headers as Record<string, string>)["X-Admin-Key"], "k3y");
});

test("splitCandidates trims and drops blank lines", () => {
  assert.deepEqual(splitCandidates(" Lisbon \r\n\nKraków\n  \nValencia"), ["Lisbon", "Kraków", "Valencia"]);
});
