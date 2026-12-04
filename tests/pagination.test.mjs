import { readFile } from "node:fs/promises";
import vm from "node:vm";
import assert from "node:assert/strict";
import test from "node:test";

const context = vm.createContext({ URLSearchParams });
const mod = new vm.SourceTextModule(await readFile(new URL("../web/pagination.js", import.meta.url), "utf8"), { context });
await mod.link(() => {}); await mod.evaluate();
const { requestPage } = mod.namespace;
const expired = () => Object.assign(new Error("Expired"), { status: 410, code: "recommendation_expired" });

test("recovery keeps filters, removes only cursor, and never mutates the request", async () => {
  const params = new URLSearchParams({ tab: "for_men", hide_for_women: "true", name: "#ASMR & 雨", cursor: "old" });
  const calls = [];
  const page = await requestPage({ active: () => true, api: async url => {
    calls.push(url); if (calls.length === 1) throw expired(); return { data: [], next_cursor: "fresh" };
  } }, "/api/casts", params);
  assert.equal(page.reset, true);
  assert.equal(calls.length, 2);
  const fresh = new URL(calls[1], "http://localhost").searchParams;
  assert.equal(fresh.has("cursor"), false);
  for (const key of ["tab", "hide_for_women", "name"]) assert.equal(fresh.get(key), params.get(key));
  assert.equal(params.get("cursor"), "old");
});

test("fresh-page errors are propagated after one retry", async () => {
  let calls = 0;
  await assert.rejects(requestPage({ active: () => true, api: async () => { calls++; throw expired(); } },
    "/api/casts", new URLSearchParams({ cursor: "old" })), { code: "recommendation_expired" });
  assert.equal(calls, 2);
});

test("unrelated failures, first pages and inactive pages never auto-retry", async () => {
  for (const [error, params, active] of [
    [Object.assign(new Error("Deleted"), { status: 410, code: "deleted" }), { cursor: "old" }, true],
    [Object.assign(expired(), { status: 502 }), { cursor: "old" }, true],
    [expired(), {}, true], [expired(), { cursor: "old" }, false],
  ]) {
    let calls = 0;
    await assert.rejects(requestPage({ active: () => active, api: async () => { calls++; throw error; } },
      "/api/casts", new URLSearchParams(params)), e => e === error);
    assert.equal(calls, 1);
  }
});
