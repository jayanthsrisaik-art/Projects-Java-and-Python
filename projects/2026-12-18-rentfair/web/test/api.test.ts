import { test } from "node:test";
import assert from "node:assert/strict";
import { Api, ApiError } from "../src/api.js";

function fakeFetch(status: number, body: unknown, seen: { url?: string; init?: RequestInit }) {
  return async (url: string, init?: RequestInit) => {
    seen.url = url;
    seen.init = init;
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };
}

test("sends bearer token and JSON body", async () => {
  const seen: { url?: string; init?: RequestInit } = {};
  const api = new Api("", fakeFetch(200, { ok: 1 }, seen));
  await api.submitBids("h1", "tok", [1, 2]);
  assert.equal(seen.url, "/api/households/h1/bids");
  assert.equal(seen.init?.method, "PUT");
  assert.equal((seen.init?.headers as Record<string, string>)["Authorization"], "Bearer tok");
  assert.equal(seen.init?.body, JSON.stringify({ bids_cents: [1, 2] }));
});

test("surfaces server error detail", async () => {
  const api = new Api("", fakeFetch(409, { detail: "waiting for bids from: Bo" }, {}));
  await assert.rejects(api.solve("h1", "t"), (e: unknown) => e instanceof ApiError && e.status === 409 && e.message.includes("Bo"));
  const api2 = new Api("", fakeFetch(422, { detail: [{ msg: "x" }] }, {}));
  await assert.rejects(api2.create({ name: "", rent_cents: 0, currency: "USD", rooms: [], members: [] }), /invalid input/);
});
