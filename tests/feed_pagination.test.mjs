import { readFile } from "node:fs/promises";
import vm from "node:vm";
import assert from "node:assert/strict";
import test from "node:test";

test("discover feed replaces an expired snapshot and continues with the fresh cursor", async () => {
  const nodes = new Map(), listeners = new Map(), calls = [], store = { adult: true, hideForWomen: true, cache: new Map() };
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, { id, value: "", textContent: "", innerHTML: "", hidden: false,
      setAttribute() {}, querySelectorAll: () => [], classList: { toggle() {} } });
    return nodes.get(id);
  };
  const stubs = {
    "core.js": { $: node, store, events: {}, adultControl() {}, hideForWomenControl() {},
      remember: (key, model) => store.cache.set(key, model), castKey: c => c.post_ptr_id, navigate() {}, showToast() {} },
    "cards.js": { normalize: c => c, cardHTML: c => `<article>${c.post.title}</article>` },
    "likes.js": { likeId() {}, knownUnliked: () => false, likeSnapshot: () => 0, receiveLikes: casts => casts },
    "player.js": { updateCardPlaying() {} },
  };
  const context = vm.createContext({ URLSearchParams, URL, IntersectionObserver: class { observe() {} disconnect() {} } });
  const modules = new Map();
  async function load(path) {
    const name = path.replace(/^\.\//, "");
    if (modules.has(name)) return modules.get(name);
    const exports = stubs[name];
    const mod = exports ? new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
    }, { context }) : new vm.SourceTextModule(await readFile(new URL(`../web/${name}`, import.meta.url), "utf8"), { context });
    modules.set(name, mod); await mod.link(load); await mod.evaluate(); return mod;
  }
  let firstPages = 0;
  const cast = title => ({ post_ptr_id: title, post: { title }, audio_url: "audio" });
  const ctx = { template: async () => {}, active: () => true, url: new URL("http://localhost/discover"), cleanup() {},
    listen: (target, type, callback) => listeners.set(target.id + ":" + type, callback),
    api: async url => {
      calls.push(url);
      const cursor = new URL(url, "http://localhost").searchParams.get("cursor");
      if (cursor === "expired") throw Object.assign(new Error("Expired"), { status: 410, code: "recommendation_expired" });
      if (cursor === "fresh") return { data: [cast("next")], next_cursor: null };
      firstPages++;
      return { data: [cast(firstPages === 1 ? "old" : "new")], next_cursor: firstPages === 1 ? "expired" : "fresh" };
    } };
  await (await load("feed.js")).namespace.mountFeed(ctx, "discover", "发现");
  await listeners.get("moreFeed:click")();
  assert.equal(calls.length, 3);
  assert.match(node("grid").innerHTML, /new/);
  assert.doesNotMatch(node("grid").innerHTML, /old/);
  assert.equal([...store.cache.values()][0].cursor, "fresh");
  assert.equal(new URL(calls[2], "http://localhost").searchParams.get("hide_for_women"), "true");
  await listeners.get("moreFeed:click")();
  assert.match(node("grid").innerHTML, /next/);
  assert.equal(new URL(calls[3], "http://localhost").searchParams.get("cursor"), "fresh");
  assert.equal(node("moreFeed").hidden, true);
});
