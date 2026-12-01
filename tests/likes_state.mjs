// Exercise the real state module with a minimal document and mocked account API.
// No browser process or network access is required.
import { readFile } from "node:fs/promises";
import vm from "node:vm";
import assert from "node:assert/strict";
import test from "node:test";

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function harness() {
  const buttons = [], counts = [], calls = [], observers = [];
  let response = async (url, options) => ({ is_liked: options.method !== "DELETE", like_count: 11 });
  const toast = { textContent: "", className: "", classList: { remove() {} } };
  const document = {
    body: {}, getElementById: () => toast, addEventListener() {},
    querySelectorAll: selector => selector === "[data-like-id]" ? buttons : selector === "[data-like-count]" ? counts : []
  };
  const context = vm.createContext({ document, EventTarget, Event, CustomEvent,
    location: { pathname: "/discover", search: "" }, URLSearchParams,
    queueMicrotask, clearTimeout, setTimeout: (fn, ms) => setTimeout(fn, ms).unref(),
    MutationObserver: class { constructor(fn) { observers.push(fn); } observe() {} },
    fetch: async (url, options = {}) => {
      calls.push({ url, options });
      const data = await response(url, options);
      return { ok: !data.error, status: data.status || 200, json: async () => data };
    }
  });
  const modules = new Map();
  async function load(name) {
    if (modules.has(name)) return modules.get(name);
    const module = new vm.SourceTextModule(await readFile(new URL(`../web/${name}`, import.meta.url), "utf8"), { context, identifier: name });
    modules.set(name, module);
    await module.link(specifier => load(specifier.replace("./", "")));
    await module.evaluate(); return module;
  }
  const core = (await load("core.js")).namespace;
  const likes = (await load("likes.js")).namespace;
  const cards = (await load("cards.js")).namespace;
  function button(cast, trusted = true) {
    const html = likes.likeButton(cast, trusted);
    const attrs = {}, classes = new Set();
    const node = { dataset: { likeId: likes.likeId(cast) }, textContent: html.match(/>([^<]+)<\/button>/)[1],
      disabled: html.includes(" disabled"), classList: { toggle(name, on) { on ? classes.add(name) : classes.delete(name); } },
      setAttribute(name, value) { attrs[name] = value; }, attrs };
    buttons.push(node); return node;
  }
  const cast = { post_ptr_id: "123", is_liked: false, post: { like_count: 10 } };
  return { core, likes, cards, buttons, calls, toast, cast, button,
    response(fn) { response = fn; },
    count(id = "123") { const node = { dataset: { likeCount: id }, textContent: "❤ 10" }; counts.push(node); return node; },
    async hydrate() { observers.forEach(fn => fn([{ addedNodes: [{ nodeType: 1, matches: () => true }] }])); await pause(10); }
  };
}

test("successful like and unlike synchronize both surfaces and count once", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true, user_id: "a" });
  const card = h.button(h.cast), queue = h.button(h.cast, false), count = h.count();
  await h.likes.toggleLike("123");
  assert.equal(card.attrs["aria-pressed"], "true"); assert.equal(queue.attrs["aria-pressed"], "true");
  assert.equal(count.textContent, "❤ 11"); assert.equal(h.calls[0].options.method, "POST");
  h.response(async () => ({ is_liked: false }));
  await h.likes.toggleLike("123");
  assert.equal(card.attrs["aria-pressed"], "false"); assert.equal(count.textContent, "❤ 10");
  assert.equal(h.calls[1].options.method, "DELETE");
});
test("duplicate clicks share busy state; failures preserve state and permit retry", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true });
  const a = h.button(h.cast), b = h.button(h.cast, false), count = h.count();
  h.response(async () => { await pause(20); return { error: "offline", status: 502 }; });
  const first = h.likes.toggleLike("123");
  assert(a.disabled && b.disabled);
  await Promise.all([first, h.likes.toggleLike("123")]);
  assert.equal(h.calls.length, 1); assert.equal(a.attrs["aria-pressed"], "false");
  assert.equal(count.textContent, "❤ 10"); assert.equal(h.toast.textContent, "offline"); assert(!a.disabled);
  h.response(async () => ({ is_liked: true })); await h.likes.toggleLike("123");
  assert.equal(a.attrs["aria-pressed"], "true");
});
test("restored queue ignores its stale snapshot and fetches server state", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true });
  h.response(async () => ({ is_liked: true, like_count: 20 }));
  const queue = h.button(h.cast, false); await h.hydrate();
  assert.equal(h.calls.length, 1); assert.equal(h.calls[0].options.method, undefined);
  assert.equal(queue.attrs["aria-pressed"], "true");
  const cached = h.button(h.cast); await h.hydrate();
  assert.equal(cached.attrs["aria-pressed"], "true");
});
test("failed unknown state is retryable and never blindly toggled", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true });
  const button = h.button({ post_ptr_id: "123" });
  h.response(async () => ({ error: "unavailable", status: 502 }));
  await h.hydrate(); await h.likes.toggleLike("123");
  assert(h.calls.every(call => !call.options.method)); assert(!button.disabled);
  h.response(async (url, options) => ({ is_liked: options.method === "POST", like_count: 4 }));
  await h.likes.toggleLike("123"); assert.equal(button.attrs["aria-pressed"], "true");
});
test("logout and account switch discard outstanding responses and invalidate cache", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true, user_id: "a" });
  const button = h.button(h.cast);
  h.core.store.cache.set("likes:true", {});
  h.response(async () => { await pause(20); return { is_liked: true }; });
  const operation = h.likes.toggleLike("123");
  h.core.setAuth({ logged_in: false }); await operation;
  assert.equal(button.attrs["aria-pressed"], "false"); assert.equal(h.core.store.cache.size, 0);
  h.response(async () => ({ is_liked: false }));
  h.core.setAuth({ logged_in: true, user_id: "b" }); await pause(10);
  assert.equal(button.attrs["aria-pressed"], "false");
});
test("old account 401 cannot log out a new account", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true, user_id: "a" });
  h.response(async () => { await pause(20); return { error: "expired", status: 401 }; });
  const pending = h.core.api("/api/cast/123").catch(() => {});
  h.core.setAuth({ logged_in: true, user_id: "b" }); await pending;
  assert.equal(h.core.store.auth.userId, "b"); assert(h.core.store.auth.loggedIn);
});
test("anonymous clicks navigate to login and invalid IDs cannot write", async () => {
  const h = await harness(); let target;
  h.core.events.addEventListener("navigate", e => { target = e.detail.url; });
  await h.likes.toggleLike("123"); assert.match(target, /^\/settings\?return=/); assert.equal(h.calls.length, 0);
  h.core.setAuth({ logged_in: true });
  const missing = h.button({ audio_url: "https://example.test/a.mp3" }); assert(missing.disabled);
  await h.likes.toggleLike("../invalid"); assert.equal(h.calls.length, 0);
});
test("known states avoid per-card queries and successful writes invalidate likes list", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true }); h.button(h.cast);
  await h.hydrate(); assert.equal(h.calls.length, 0);
  h.core.store.cache.set("likes:true", {}); h.core.store.cache.set("trend:true", {});
  let changed; h.core.events.addEventListener("like", event => { changed = event.detail; });
  await h.likes.toggleLike("123");
  assert(!h.core.store.cache.has("likes:true")); assert(h.core.store.cache.has("trend:true")); assert.equal(changed.id, "123");
});
test("fresh list refresh updates state, but a pre-mutation list cannot undo a write", async () => {
  const h = await harness(); h.core.setAuth({ logged_in: true }); const button = h.button(h.cast);
  const stale = h.likes.likeSnapshot(); await h.likes.toggleLike("123");
  h.likes.receiveLikes([h.cast], stale);
  assert.equal(button.attrs["aria-pressed"], "true");
  h.likes.receiveLikes([h.cast], h.likes.likeSnapshot());
  assert.equal(button.attrs["aria-pressed"], "false");
  const oldAccount = h.likes.likeSnapshot(); h.core.setAuth({ logged_in: true, user_id: "b" });
  assert.equal(h.likes.receiveLikes([h.cast], oldAccount).length, 0);
});
test("wrapped timeline casts retain IDs, post metadata and account like state", async () => {
  const h = await harness();
  const wrapped = { id: "123", is_liked: true, like_count: 7, mask_title: "Wrapped title", user: { id: "author" },
    cast: { audio_url: "https://media.otobanana.com/a.mp3", post: { user: { name: "Author" } } } };
  const cast = h.cards.normalize(wrapped);
  assert.equal(cast.post_ptr_id, "123"); assert.equal(cast.is_liked, true);
  assert.equal(cast.post.like_count, 7); assert.equal(cast.post.mask_title, "Wrapped title");
  assert.equal(cast.post.user.name, "Author"); assert.equal(cast.post.user.id, "author");
  assert.equal(cast.post.cast, undefined);
});
