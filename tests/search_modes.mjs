import { readFile } from "node:fs/promises";
import vm from "node:vm";
import assert from "node:assert/strict";
import test from "node:test";

// Run the real search-page lifecycle and URL helpers without launching a browser.
async function harness() {
  const store = { adult: true, hideForWomen: false, cache: new Map() }, calls = [], navigations = [];
  let nodes, current, request = async () => ({ data: [], next_cursor: null });
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, { id, value: "", checked: false, hidden: false, disabled: false,
      textContent: "", innerHTML: "", classList: { add() {}, remove() {} }, focus() { this.focused = true; } });
    return nodes.get(id);
  }
  const context = vm.createContext({ URLSearchParams });
  const coreExports = { $: node, store, remember: (key, value) => store.cache.set(key, value),
    castKey: c => String(c.post_ptr_id), navigate: url => navigations.push(url),
    loginLink: path => `/settings?return=${encodeURIComponent(path)}`,
    hideForWomenControl(ctx, onChange, id = "hideForWomen") {
      const cb = node(id); cb.checked = !!store.hideForWomen;
      ctx.listen(cb, "change", () => { store.hideForWomen = cb.checked; store.cache.clear(); onChange(); });
    } };
  const stubs = {
    "core.js": coreExports,
    "cards.js": { normalize: c => c, cardHTML: c => `<article data-id="${c.post_ptr_id}">${c.post?.title || ""}</article>` },
    "likes.js": { likeSnapshot: () => 0, receiveLikes: casts => casts },
    "player.js": { updateCardPlaying() {} }
  };
  const modules = new Map();
  async function load(name) {
    name = name.replace(/^\.\.\//, "").replace(/^\.\//, "");
    if (modules.has(name)) return modules.get(name);
    const exports = stubs[name];
    const m = exports ? new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
    }, { context }) : new vm.SourceTextModule(await readFile(new URL(`../web/${name === "search.js" ? "pages/search.js" : name}`, import.meta.url), "utf8"), { context });
    modules.set(name, m); await m.link(load); await m.evaluate(); return m;
  }
  const page = (await load("search.js")).namespace;
  function start(path) {
    if (current) current.live = false;
    nodes = new Map();
    const listeners = new Map();
    const ctx = { live: true, url: new URL(path, "http://localhost"), template: async () => {}, active: () => ctx.live,
      api: async url => { calls.push(url); return request(url); },
      listen: (target, type, handler) => listeners.set(`${target.id}:${type}`, handler) };
    current = ctx;
    return { mounted: page.mount(ctx), fire: (id, type = "click") => listeners.get(`${id}:${type}`)?.({ preventDefault() {} }) };
  }
  return { store, calls, navigations, node, start, request(fn) { request = fn; },
    async mount(path) { const result = start(path); await result.mounted; return result; } };
}
const cast = (id, title) => ({ post_ptr_id: id, audio_url: "audio", post: { title } });

test("legacy tag links remain case sensitive and use the tag endpoint", async () => {
  const h = await harness(); h.request(async () => ({ tag: { name: "ASMR" }, data: [cast("1", "tag")] }));
  await h.mount("/search?tag=%23ASMR&adult=false");
  assert.equal(h.node("searchMode").value, "tag"); assert.equal(h.node("searchTagTitle").textContent, "#ASMR");
  const url = new URL(h.calls[0], "http://localhost"); assert.equal(url.pathname, "/api/search/tags");
  assert.equal(url.searchParams.get("name"), "ASMR"); assert.equal(url.searchParams.get("is_adult"), "false");
});
test("title mode preserves hashes and punctuation and selects the title endpoint", async () => {
  const h = await harness();
  await h.mount("/search?mode=title&q=%23ASMR+%26+test&adult=true");
  assert.equal(h.node("searchMode").value, "title"); assert.equal(h.node("tagSearchInput").value, "#ASMR & test");
  const url = new URL(h.calls[0], "http://localhost"); assert.equal(url.pathname, "/api/search/titles");
  assert.equal(url.searchParams.get("name"), "#ASMR & test");
  assert(h.node("searchMessage").textContent.includes("名称匹配"));
});
test("switching modes and adult filters keeps the query in the navigation URL", async () => {
  const h = await harness(), page = await h.mount("/search?tag=ASMR&adult=false");
  h.node("searchMode").value = "title"; h.node("tagSearchInput").value = "#Night & rain";
  await page.fire("searchMode", "change");
  let url = new URL(h.navigations.at(-1), "http://localhost");
  assert.equal(url.searchParams.get("mode"), "title"); assert.equal(url.searchParams.get("q"), "#Night & rain");
  const titlePage = await h.mount(url.pathname + url.search);
  h.node("tagAdult").checked = true; await titlePage.fire("tagAdult", "change");
  url = new URL(h.navigations.at(-1), "http://localhost");
  assert.equal(url.searchParams.get("mode"), "title"); assert.equal(url.searchParams.get("adult"), "true");
  assert.equal(url.searchParams.get("q"), "#Night & rain");
});
test("empty title mode makes no request and submission explains missing input", async () => {
  const h = await harness(), page = await h.mount("/search?mode=title");
  assert.equal(h.calls.length, 0); await page.fire("tagSearchForm", "submit");
  assert(h.node("searchMessage").textContent.includes("请输入作品名称")); assert(h.node("tagSearchInput").focused);
  h.node("tagSearchInput").value = "  title  "; await page.fire("tagSearchForm", "submit");
  assert.equal(new URL(h.navigations.at(-1), "http://localhost").searchParams.get("q"), "title");
});
test("tag and title results have separate caches and back navigation restores each", async () => {
  const h = await harness(); h.request(async url => ({ data: [cast("1", url.includes("/titles?") ? "Title results" : "Tag results")] }));
  await h.mount("/search?tag=ASMR"); await h.mount("/search?mode=title&q=ASMR");
  assert.match(h.node("searchGrid").innerHTML, /Title results/);
  await h.mount("/search?tag=ASMR"); assert.match(h.node("searchGrid").innerHTML, /Tag results/);
  assert.equal(h.calls.length, 2);
});
test("pagination deduplicates, retains title context and retries a failed page", async () => {
  const h = await harness(); let attempt = 0;
  h.request(async url => {
    const q = new URL(url, "http://localhost").searchParams;
    if (!q.get("cursor")) return { data: [cast("1", "Rain")], next_cursor: "older" };
    if (!attempt++) throw new Error("retry this page");
    return { data: [cast("1", "Rain"), cast("2", "Rain too")], next_cursor: null };
  });
  const page = await h.mount("/search?mode=title&q=Rain&adult=false");
  await page.fire("moreSearch"); assert.equal(h.node("moreSearch").textContent, "重试加载");
  await page.fire("moreSearch"); assert.equal((h.node("searchGrid").innerHTML.match(/<article/g) || []).length, 2);
  const q = new URL(h.calls.at(-1), "http://localhost").searchParams;
  assert.equal(q.get("cursor"), "older"); assert.equal(q.get("name"), "Rain"); assert.equal(q.get("is_adult"), "false");
});
test("description-only candidate pages offer continued paging without declaring no results", async () => {
  const h = await harness(); h.request(async () => ({ data: [], next_cursor: "older" }));
  await h.mount("/search?mode=title&q=Rain");
  assert(h.node("searchMessage").textContent.includes("继续加载")); assert.equal(h.node("moreSearch").hidden, false);
});

test("expired search pagination refreshes once and replaces cached items and cursors", async () => {
  for (const path of ["/search?mode=title&q=Rain", "/search?tag=Rain"]) {
    const h = await harness(); let fresh = 0;
    h.request(async url => {
      if (new URL(url, "http://localhost").searchParams.has("cursor")) {
        throw Object.assign(new Error("Expired"), { status: 410, code: "recommendation_expired" });
      }
      fresh++;
      return { data: [cast(String(fresh), fresh === 1 ? "old Rain" : "fresh Rain")], next_cursor: fresh === 1 ? "old" : "fresh" };
    });
    const page = await h.mount(path);
    await page.fire("moreSearch");
    assert.equal(h.calls.length, 3);
    assert.match(h.node("searchGrid").innerHTML, /fresh Rain/);
    assert.doesNotMatch(h.node("searchGrid").innerHTML, /old Rain/);
    const model = [...h.store.cache.values()][0];
    assert.equal(model.cursor, "fresh");
    assert.equal(model.pages.size, 1);
    assert.equal(model.pages.has(null), true);
    assert.equal(new URL(h.calls.at(-1), "http://localhost").searchParams.has("cursor"), false);
  }
});
test("auth return includes title mode and stale requests cannot replace a newer search", async () => {
  const h = await harness();
  h.request(async () => { const error = new Error("Login"); error.status = 401; throw error; });
  await h.mount("/search?mode=title&q=Rain&adult=false");
  const login = new URL(h.node("searchLogin").href, "http://localhost");
  assert.equal(login.searchParams.get("return"), "/search?mode=title&q=Rain&adult=false");
  let release, started;
  const ready = new Promise(resolve => { started = resolve; });
  h.request(async url => {
    if (url.includes("name=slow")) { started(); await new Promise(resolve => { release = resolve; }); }
    return { data: [cast("1", url.includes("name=slow") ? "slow" : "new")] };
  });
  const slow = h.start("/search?mode=title&q=slow"); await ready;
  await h.mount("/search?mode=title&q=new"); release(); await slow.mounted;
  assert.match(h.node("searchGrid").innerHTML, />new</); assert(!h.node("searchGrid").innerHTML.includes("slow"));
});
