import { api, esc, store, events, navigate, loginLink, showToast } from "./core.js";

// Account likes are shared by cards and queue rows, never persisted as truth.
const states = new Map(), queries = [];
let generation = 0, revision = 0, activeQueries = 0;
const castAccounts = new WeakMap();
const validId = value => /^[A-Za-z0-9_-]{1,128}$/.test(value);
export const likeId = cast => cast?.post_ptr_id == null ? "" : String(cast.post_ptr_id);
export const knownUnliked = cast => states.get(likeId(cast))?.liked === false;
function stateFor(id) {
  if (!states.has(id)) states.set(id, { liked: null, count: null, busy: false, query: null, failed: false, revision: 0 });
  return states.get(id);
}
export const likeSnapshot = () => ({ generation, revision });
export function receiveLikes(casts, snapshot) {
  if (snapshot.generation !== generation) return [];
  for (const cast of casts) {
    castAccounts.set(cast, generation);
    const state = stateFor(likeId(cast));
    if (!store.auth.loggedIn || state.busy || state.query || state.revision > snapshot.revision) continue;
    if (typeof cast.is_liked === "boolean") state.liked = cast.is_liked;
    if (Number.isInteger(cast.post?.like_count)) state.count = Math.max(0, cast.post.like_count);
    state.failed = false;
  }
  paint();
  return casts;
}
function label(state) {
  return state.busy || state.query ? "处理中…" : state.failed && state.liked === null ? "重试喜欢" : state.liked ? "♥ 已喜欢" : "♡ 喜欢";
}
export function likeButton(cast, trusted = true) {
  const id = likeId(cast), state = stateFor(id), valid = validId(id);
  if (trusted && (!castAccounts.has(cast) || castAccounts.get(cast) === generation) && store.auth.loggedIn && !state.busy && !state.query) {
    if (state.liked === null && typeof cast.is_liked === "boolean") state.liked = cast.is_liked;
    if (state.count === null && Number.isInteger(cast.post?.like_count)) state.count = Math.max(0, cast.post.like_count);
  }
  return `<button type="button" class="btn-like${state.liked && store.auth.loggedIn ? " liked" : ""}" data-like-id="${esc(id)}" aria-pressed="${!!state.liked && store.auth.loggedIn}" aria-label="${state.liked ? "取消喜欢" : "喜欢作品"}" ${!valid || state.busy || state.query ? "disabled" : ""} title="${valid ? "喜欢状态同步至 OTOBANANA 账号" : "缺少有效作品 ID，无法操作喜欢"}">${label(state)}</button>`;
}
function paint() {
  document.querySelectorAll("[data-like-id]").forEach(button => {
    const id = button.dataset.likeId, state = stateFor(id), liked = store.auth.loggedIn && state.liked === true;
    button.disabled = !validId(id) || state.busy || !!state.query;
    button.classList.toggle("liked", liked);
    button.setAttribute("aria-pressed", String(liked));
    button.setAttribute("aria-busy", String(state.busy || !!state.query));
    button.setAttribute("aria-label", liked ? "取消喜欢" : "喜欢作品");
    const text = label(state);
    if (button.textContent !== text) button.textContent = text;
  });
  document.querySelectorAll("[data-like-count]").forEach(node => {
    const count = states.get(node.dataset.likeCount)?.count;
    if (count !== null && count !== undefined) {
      const text = `❤ ${count.toLocaleString()}`;
      if (node.textContent !== text) node.textContent = text;
    }
  });
}
function pump() {
  while (activeQueries < 2 && queries.length) {
    const job = queries.shift(); activeQueries++;
    Promise.resolve().then(job).finally(() => { activeQueries--; pump(); });
  }
}
function loadState(id) {
  const state = stateFor(id);
  if (state.query) return state.query;
  const ticket = generation;
  state.query = new Promise(resolve => {
    queries.push(async () => {
      try {
        if (ticket !== generation) return;
        const data = await api(`/api/cast/${encodeURIComponent(id)}`);
        if (ticket !== generation) return;
        state.liked = data.is_liked;
        if (Number.isInteger(data.like_count)) state.count = data.like_count;
        state.failed = false;
      } catch (error) {
        if (ticket === generation) { state.failed = true; state.error = error.message; }
      } finally {
        state.query = null;
        if (ticket === generation) paint();
        resolve();
      }
    });
  });
  paint(); pump();
  return state.query;
}
function hydrate() {
  paint();
  if (!store.auth.loggedIn) return;
  document.querySelectorAll("[data-like-id]").forEach(button => {
    const id = button.dataset.likeId, state = stateFor(id);
    if (validId(id) && state.liked === null && !state.query && !state.failed && !state.busy) void loadState(id);
  });
}
export async function toggleLike(id) {
  if (!store.auth.loggedIn) { navigate(loginLink()); return; }
  if (!validId(id)) { showToast("缺少有效作品 ID，无法操作喜欢", "bad"); return; }
  const state = stateFor(id);
  if (state.busy) return;
  const ticket = generation;
  state.busy = true; paint();
  try {
    if (state.liked === null) await loadState(id);
    if (ticket !== generation) return;
    if (state.liked === null) throw new Error(state.error || "无法核实喜欢状态，请重试");
    const desired = !state.liked;
    const data = await api(`/api/cast/${encodeURIComponent(id)}/like`, { method: desired ? "POST" : "DELETE" });
    if (ticket !== generation) return;
    state.liked = data.is_liked;
    state.revision = ++revision;
    if (Number.isInteger(data.like_count)) state.count = data.like_count;
    else if (state.count !== null) state.count = Math.max(0, state.count + (desired ? 1 : -1));
    state.failed = false;
    for (const key of store.cache.keys()) if (key.startsWith("likes:")) store.cache.delete(key);
    events.dispatchEvent(new CustomEvent("like", { detail: { id, liked: state.liked, count: state.count } }));
    showToast(state.liked ? "已喜欢" : "已取消喜欢");
  } catch (error) {
    if (ticket === generation) showToast(error.message, "bad");
  } finally {
    state.busy = false;
    if (ticket === generation) paint();
  }
}
events.addEventListener("auth", () => {
  generation++; states.clear(); store.cache.clear();
  paint(); hydrate();
});
if (typeof document !== "undefined") {
  document.addEventListener("click", event => {
    const button = event.target.closest("button[data-like-id]");
    if (button && !button.disabled) { event.preventDefault(); void toggleLike(button.dataset.likeId); }
  });
  let scheduled = false;
  if (typeof MutationObserver !== "undefined" && document.body) {
    new MutationObserver(records => {
      if (!records.some(record => [...record.addedNodes].some(node => node.nodeType === 1 &&
        (node.matches("[data-like-id], [data-like-count]") || node.querySelector("[data-like-id], [data-like-count]"))))) return;
      if (scheduled) return;
      scheduled = true;
      queueMicrotask(() => { scheduled = false; hydrate(); });
    }).observe(document.body, { childList: true, subtree: true });
  }
}
