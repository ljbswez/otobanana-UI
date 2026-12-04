import { $, store, remember, castKey, navigate, loginLink, hideForWomenControl } from "../core.js";
import { cardHTML, normalize } from "../cards.js";
import { likeSnapshot, receiveLikes } from "../likes.js";
import { normalizeTag, tagURL, titleURL } from "../tags.js";
import { updateCardPlaying } from "../player.js";
import { requestPage } from "../pagination.js";

export async function mount(ctx) {
  await ctx.template("search"); if (!ctx.active()) return;
  const mode = ctx.url.searchParams.get("mode") === "title" ? "title" : "tag";
  const titleMode = mode === "title";
  const name = titleMode ? (ctx.url.searchParams.get("q") || "").trim() : normalizeTag(ctx.url.searchParams.get("tag"));
  const adultValue = ctx.url.searchParams.get("adult");
  const adult = adultValue === null ? store.adult : adultValue !== "false";
  store.adult = adult;
  store.searchMode = mode;
  $("searchMode").value = mode;
  $("searchInputLabel").textContent = titleMode ? "作品名称" : "标签";
  $("tagSearchInput").placeholder = titleMode ? "输入作品名称或部分名称" : "输入标签，例如 #ASMR";
  $("searchModeNote").textContent = titleMode ? "按作品标题包含的文字搜索，不区分英文字母大小写，按最新投稿排序。" : "每次搜索一个标签，按最新投稿排序。标签区分大小写，例如 ASMR 和 asmr 是不同标签。";
  $("tagSearchInput").value = name; $("tagAdult").checked = adult;
  const cacheKey = () => `${mode}-search:${JSON.stringify([name, adult, store.hideForWomen])}`;
  let model = store.cache.get(cacheKey()) || { items: [], cursor: null, tag: null, loaded: false, pages: new Set() };
  let loading = false, failed = false, retryReset = false;
  function render() {
    $("searchGrid").innerHTML = model.items.map(c => cardHTML(c)).join("");
    $("searchTagTitle").textContent = titleMode ? name ? `作品名称：${name}` : "" : model.tag ? `#${model.tag.name}` : name ? `#${name}` : "";
    $("searchCount").textContent = name ? `已加载 ${model.items.length} 个作品` : "";
    $("moreSearch").hidden = !model.cursor;
    $("refreshSearch").hidden = !name;
    $("searchMessage").classList.remove("error"); $("searchLogin").hidden = true;
    $("searchMessage").textContent = !name ? titleMode ? "输入作品名称或部分名称，查询全站对应作品。" : "输入标签或点击作品上的标签，查询全站对应作品。" : model.items.length ? model.cursor ? "可继续加载更早的作品。" : "已加载全部可见作品。" : model.cursor ? titleMode ? "暂未找到标题匹配的作品，可继续加载。" : "本页暂无可见音频作品，可继续加载。" : titleMode ? "没有找到名称匹配的可见音频作品。" : "该标签暂无可见音频作品。";
    updateCardPlaying();
  }
  async function load(reset = false) {
    if (loading || !name) return;
    loading = true; failed = false; $("moreSearch").disabled = true; $("refreshSearch").disabled = true; $("tagHideForWomen").disabled = true;
    $("searchMessage").textContent = titleMode ? "正在按作品名称搜索…" : "正在搜索全站标签作品…"; $("searchMessage").classList.remove("error"); $("searchLogin").hidden = true;
    let requested = reset ? null : model.cursor;
    try {
      const q = new URLSearchParams({ name, is_adult: String(adult) });
      if (store.hideForWomen) q.set("hide_for_women", "true");
      if (requested) q.set("cursor", requested);
      const snapshot = likeSnapshot();
      const page = await requestPage(ctx, `/api/search/${titleMode ? "titles" : "tags"}`, q); if (!ctx.active()) return;
      const data = page.data;
      reset = reset || page.reset;
      if (reset) requested = null;
      const unique = new Map((reset ? [] : model.items).map(c => [castKey(c), c]));
      receiveLikes((data.data || []).map(normalize).filter(c => c?.audio_url), snapshot).forEach(c => unique.set(castKey(c), c));
      const pages = reset ? new Set() : new Set(model.pages); pages.add(requested);
      const next = data.next_cursor || null;
      model = { items: [...unique.values()], tag: data.tag, cursor: pages.has(next) ? null : next, loaded: true, pages };
      remember(cacheKey(), model); render();
    } catch (error) {
      if (!ctx.active()) return;
      failed = true;
      retryReset = reset;
      $("searchMessage").classList.add("error"); $("searchMessage").textContent = error.message;
      $("moreSearch").hidden = false; $("moreSearch").textContent = "重试加载";
      if ([400, 404].includes(error.status)) $("moreSearch").hidden = true;
      if (error.status === 401) { $("searchLogin").href = loginLink(ctx.url.pathname + ctx.url.search); $("searchLogin").hidden = false; $("moreSearch").hidden = true; }
    } finally {
      loading = false;
      if (ctx.active()) {
        $("moreSearch").disabled = false; $("refreshSearch").disabled = false; $("tagHideForWomen").disabled = false;
        if (!failed) $("moreSearch").textContent = "加载更多";
      }
    }
  }
  function search() {
    const value = $("tagSearchInput").value;
    const query = titleMode ? value.trim() : normalizeTag(value);
    if (!query) { $("searchMessage").textContent = titleMode ? "请输入作品名称后再搜索。" : "请输入标签后再搜索。"; $("tagSearchInput").focus(); return; }
    navigate((titleMode ? titleURL : tagURL)(query, $("tagAdult").checked));
  }
  ctx.listen($("tagSearchForm"), "submit", event => { event.preventDefault(); search(); });
  ctx.listen($("searchMode"), "change", () => {
    navigate(($("searchMode").value === "title" ? titleURL : tagURL)($("tagSearchInput").value, $("tagAdult").checked));
  });
  ctx.listen($("tagAdult"), "change", () => {
    store.adult = $("tagAdult").checked;
    if (name) navigate((titleMode ? titleURL : tagURL)(name, store.adult));
  });
  hideForWomenControl(ctx, () => {
    model = { items: [], cursor: null, tag: null, loaded: false, pages: new Set() };
    if (name) void load(true); else render();
  }, "tagHideForWomen");
  ctx.listen($("moreSearch"), "click", () => load(failed && retryReset));
  ctx.listen($("refreshSearch"), "click", () => load(true));
  render();
  if (name && !model.loaded) await load(true);
}
