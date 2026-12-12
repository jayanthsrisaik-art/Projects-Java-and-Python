import { test } from "node:test";
import assert from "node:assert/strict";
import { Api, ApiError } from "../src/api.js";

type Call = { url: string; init?: RequestInit };

function fakeFetch(status: number, body: unknown, calls: Call[]) {
  return async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };
}

test("organizer calls send the organizer header and JSON body", async () => {
  const calls: Call[] = [];
  const api = new Api("http://x", fakeFetch(201, { added: 2, feasibility: { feasible: true } }, calls));
  const res = await api.addExclusion("e1", "org", 3, 4, true);
  assert.equal(res.added, 2);
  assert.equal(calls[0].url, "http://x/api/exchanges/e1/exclusions");
  assert.equal(calls[0].init?.method, "POST");
  const headers = calls[0].init?.headers as Record<string, string>;
  assert.equal(headers["X-Organizer-Token"], "org");
  assert.equal(headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(String(calls[0].init?.body)), { giver_id: 3, receiver_id: 4, both_ways: true });
});

test("participant calls use the participant header only", async () => {
  const calls: Call[] = [];
  const api = new Api("", fakeFetch(200, { exchange: {}, me: {}, recipient: null }, calls));
  await api.me("tok");
  const headers = calls[0].init?.headers as Record<string, string>;
  assert.deepEqual(headers, { "X-Participant-Token": "tok" });
  assert.equal(calls[0].init?.body, undefined);
});

test("business errors become ApiError with server message and detail", async () => {
  const api = new Api("", fakeFetch(422, {
    error: "infeasible", message: "Ana and Ben may only give to Cai", detail: { givers: ["Ana", "Ben"], receivers: ["Cai"] },
  }, []));
  await assert.rejects(api.draw("e", "t"), (err: unknown) => {
    assert.ok(err instanceof ApiError);
    assert.equal(err.status, 422);
    assert.equal(err.code, "infeasible");
    assert.equal(err.message, "Ana and Ben may only give to Cai");
    assert.deepEqual(err.detail.givers, ["Ana", "Ben"]);
    return true;
  });
});

test("FastAPI validation errors are summarised", async () => {
  const api = new Api("", fakeFetch(422, { detail: [{ msg: "String should have at least 1 character" }] }, []));
  await assert.rejects(api.join("c", "", ""), /Please check the form: String should have at least 1 character/);
});

test("non-JSON failures still raise ApiError", async () => {
  const api = new Api("", async () => new Response("boom", { status: 502 }));
  await assert.rejects(api.joinInfo("c"), (err: unknown) => err instanceof ApiError && err.status === 502 && err.code === "http_error");
});
