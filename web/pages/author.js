import { $, store, post, navigate, loginLink, adultControl, remember, castKey, showToast } from "../core.js";
import { cardHTML } from "../cards.js";
import { likeSnapshot, receiveLikes } from "../likes.js";
import { updateCardPlaying } from "../player.js";
import { watchTask } from "../tasks.js";
export async function mount(ctx) {
  await ctx.template("author"); if (!ctx.active()) return;
  const id = encodeURIComponent(ctx.id), selected = new Set();
  const key = () => `author:${id}:${store.adult}`;
  let model = store.cache.get(key()) || { items: [], cursor: null, loaded: false }, loading = false, followed = false;
  const previous = history.state?.from;
  if (previous?.startsWith("/") && !previous.startsWith("//") && !previous.startsWith("/authors/")) $("authorBack").href = previous;
  function selection() {
    $("downloadSelected").textContent = `下载选中 (${selected.size})`;
    $("downloadSelected").disabled = !selected.size;
  }
  function render() {
    $("authorGrid").innerHTML = model.items.map(c => cardHTML(c, selected)).join("");
    $("moreAuthor").hidden = !model.cursor;
    $("authorMessage").textContent = model.items.length ? model.cursor ? "" : "已加载全部" : "暂无作品";
    selection(); updateCardPlaying();
    const user = model.items[0]?.post?.user;
    if (user && $("authorName").textContent === "作者作品") $("authorName").textContent = user.name || user.username || "作者作品";
  }
  async function load(reset = false) {
    if (loading) return;
    loading = true; $("authorMessage").textContent = "加载中…"; $("adult").disabled = true; $("refreshAuthor").disabled = true;
    try {
      const q = new URLSearchParams({ is_adult: String(store.adult) });
      if (!reset && model.cursor) q.set("cursor", model.cursor);
      const snapshot = likeSnapshot();
      const data = await ctx.api(`/api/user/${id}/casts?${q}`); if (!ctx.active()) return;
      const unique = new Map((reset ? [] : model.items).map(c => [castKey(c), c]));
      receiveLikes((data.data || []).filter(c => c.audio_url), snapshot).forEach(c => unique.set(castKey(c), c));
      const next = data.next_cursor || null;
      model = { items: [...unique.values()], cursor: !reset && next === model.cursor ? null : next, loaded: true };
      remember(key(), model); render();
    } catch (error) { if (ctx.active()) $("authorMessage").textContent = "加载失败：" + error.message; }
    finally { loading = false; if (ctx.active()) { $("adult").disabled = false; $("refreshAuthor").disabled = false; } }
  }
  async function detail() {
    try {
      const data = await ctx.api(`/api/user/${id}`); if (!ctx.active()) return;
      const user = data.data || data;
      $("authorName").textContent = user.name || user.username || "作者作品";
      $("authorBio").textContent = user.bio || "";
      followed = !!user.is_followed;
      $("followAuthor").textContent = followed ? "✓ 已关注（点击取消）" : "＋ 关注";
    } catch (error) { if (ctx.active()) $("authorBio").textContent = "作者信息暂不可用：" + error.message; }
  }
  async function batch(all) {
    const button = $(all ? "downloadAll" : "downloadSelected");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const casts = all ? [] : model.items.filter(c => selected.has(castKey(c)));
      const data = await post("/api/batch-download", { user_id: ctx.id, casts, is_adult: all ? "all" : String(store.adult) });
      watchTask(data.task_id); showToast("已加入逐个下载队列，前往下载管理查看进度");
    } catch (error) { showToast(error.message, "bad"); }
    finally { if (ctx.active()) { $("downloadAll").disabled = false; selection(); } }
  }
  adultControl(ctx, () => { selected.clear(); model = { items: [], cursor: null, loaded: false }; void load(true); });
  ctx.listen($("refreshAuthor"), "click", () => { selected.clear(); void load(true); });
  ctx.listen($("moreAuthor"), "click", () => load());
  ctx.listen($("authorGrid"), "change", event => {
    const checkbox = event.target.closest(".card-check"); if (!checkbox) return;
    if (checkbox.checked) selected.add(checkbox.dataset.castId); else selected.delete(checkbox.dataset.castId);
    selection();
  });
  ctx.listen($("selectAll"), "click", () => { if (selected.size === model.items.length) selected.clear(); else model.items.forEach(c => selected.add(castKey(c))); render(); });
  ctx.listen($("downloadAll"), "click", () => batch(true));
  ctx.listen($("downloadSelected"), "click", () => batch(false));
  ctx.listen($("followAuthor"), "click", async () => {
    if (!store.auth.loggedIn) { navigate(loginLink()); return; }
    const button = $("followAuthor"); button.disabled = true;
    try {
      await ctx.api(`/api/user/${id}/follow`, { method: followed ? "DELETE" : "POST" });
      if (!ctx.active()) return;
      followed = !followed; store.cache.delete("following");
      button.textContent = followed ? "✓ 已关注（点击取消）" : "＋ 关注";
    } catch (error) { if (ctx.active()) showToast(error.message, "bad"); }
    finally { if (ctx.active()) button.disabled = false; }
  });
  const observer = new IntersectionObserver(entries => { if (entries[0].isIntersecting && model.loaded && model.cursor) void load(); }, { rootMargin: "400px" });
  observer.observe($("authorSentinel")); ctx.cleanup(() => observer.disconnect());
  void detail(); if (model.loaded) render(); else await load(true);
}
