import { $, store, events, adultControl, hideForWomenControl, remember, castKey, navigate, showToast } from "./core.js";
import { normalizeTag, tagURL, titleURL } from "./tags.js";
import { cardHTML, normalize } from "./cards.js";
import { likeId, knownUnliked, likeSnapshot, receiveLikes } from "./likes.js";
import { updateCardPlaying } from "./player.js";
import { requestPage } from "./pagination.js";
export async function mountFeed(ctx, kind, title) {
  await ctx.template("feed");
  if (!ctx.active()) return;
  let tab = kind === "discover" ? ctx.url.searchParams.get("tab") || "trend" : kind;
  if (kind === "discover" && !["trend", "new", "for_men"].includes(tab)) tab = "trend";
  if (tab === "for_men") store.adult = true;
  $("feedTitle").textContent = title;
  $("feedDescription").textContent = kind === "discover" ? "浏览热门与最新作品，或按名称、标签寻找想听的声音。" : kind === "likes" ? "你在 OTOBANANA 标记喜欢的作品，随时回来再听。" : "查看已关注作者的最新投稿。";
  $("discoverTabs").hidden = kind !== "discover";
  $("discoverSearchForm").hidden = kind !== "discover";
  $("discoverSearchMode").value = store.searchMode === "title" ? "title" : "tag";
  function searchMode() {
    const titleMode = $("discoverSearchMode").value === "title";
    store.searchMode = titleMode ? "title" : "tag";
    $("discoverSearchLabel").textContent = titleMode ? "作品名称" : "标签";
    $("discoverTagInput").placeholder = titleMode ? "输入作品名称或部分名称" : "输入标签，例如 #ASMR";
    $("discoverTagInput").setAttribute("aria-label", titleMode ? "搜索全站作品名称" : "搜索全站标签");
  }
  searchMode();
  ctx.listen($("discoverSearchMode"), "change", searchMode);
  ctx.listen($("discoverSearchForm"), "submit", event => {
    event.preventDefault();
    const titleMode = $("discoverSearchMode").value === "title", value = $("discoverTagInput").value;
    const query = titleMode ? value.trim() : normalizeTag(value);
    if (query) navigate((titleMode ? titleURL : tagURL)(query));
    else { showToast(titleMode ? "请输入作品名称后再搜索" : "请输入标签后再搜索", "bad"); $("discoverTagInput").focus(); }
  });
  $("discoverTabs").querySelectorAll("a").forEach(link => link.classList.toggle("active", new URL(link.href).searchParams.get("tab") === tab));
  const key = () => `${tab}:${tab === "for_men" || store.adult}:${store.hideForWomen}`;
  let model = store.cache.get(key()) || { items: [], cursor: null, loaded: false };
  let loading = false, refreshLikes = false;
  function render() {
    $("grid").innerHTML = model.items.map(c => cardHTML(c)).join("");
    $("moreFeed").hidden = !model.cursor;
    $("feedMessage").textContent = model.items.length ? model.cursor ? "" : "已加载全部" : "暂无内容";
    $("feedStatus").textContent = `已加载 ${model.items.length} 条`;
    updateCardPlaying();
  }
  async function load(reset = false) {
    if (loading) return;
    loading = true; $("moreFeed").disabled = true; $("refreshFeed").disabled = true; $("adult").disabled = true; $("hideForWomen").disabled = true;
    $("feedMessage").textContent = "加载中…";
    try {
      const q = new URLSearchParams({ tab, is_adult: String(tab === "for_men" || store.adult) });
      if (store.hideForWomen) q.set("hide_for_women", "true");
      if (!reset && model.cursor) q.set("cursor", model.cursor);
      const snapshot = likeSnapshot();
      const page = await requestPage(ctx, "/api/casts", q);
      const data = page.data;
      reset = reset || page.reset;
      if (!ctx.active()) return;
      const items = receiveLikes((data.data || []).map(normalize).filter(c => c?.audio_url)
        .map(c => tab === "likes" ? { ...c, is_liked: true } : c), snapshot)
        .filter(c => tab !== "likes" || !knownUnliked(c));
      const unique = new Map((reset ? [] : model.items).map(c => [castKey(c), c]));
      items.forEach(c => unique.set(castKey(c), c));
      const next = data.next_cursor || null;
      model = { items: [...unique.values()], cursor: next === model.cursor && !reset ? null : next, loaded: true };
      remember(key(), model); render();
    } catch (error) {
      if (ctx.active()) $("feedMessage").textContent = "加载失败：" + error.message;
    } finally {
      loading = false;
      if (ctx.active()) { $("moreFeed").disabled = false; $("refreshFeed").disabled = false; $("adult").disabled = tab === "for_men"; $("hideForWomen").disabled = false; }
      if (ctx.active() && refreshLikes) { refreshLikes = false; void load(true); }
    }
  }
  adultControl(ctx, () => { model = { items: [], cursor: null, loaded: false }; void load(true); }, tab === "for_men");
  hideForWomenControl(ctx, () => { model = { items: [], cursor: null, loaded: false }; void load(true); });
  ctx.listen($("refreshFeed"), "click", () => load(true));
  ctx.listen($("moreFeed"), "click", () => load());
  if (tab === "likes") ctx.listen(events, "like", event => {
    if (event.detail.liked) {
      if (loading) refreshLikes = true; else void load(true);
      return;
    }
    model.items = model.items.filter(c => likeId(c) !== event.detail.id);
    render();
  });
  const observer = new IntersectionObserver(entries => { if (entries[0].isIntersecting && model.loaded && model.cursor) void load(); }, { rootMargin: "400px" });
  observer.observe($("feedSentinel")); ctx.cleanup(() => observer.disconnect());
  if (model.loaded) render(); else await load(true);
}
