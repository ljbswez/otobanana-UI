import { $, api, esc, store, remember, showToast, adultControl, hideForWomenControl } from "../core.js";
import { cardHTML } from "../cards.js";
import { likeSnapshot, receiveLikes } from "../likes.js";
import { updateCardPlaying } from "../player.js";
import { AuthorFeed, RequestQueue } from "../following-data.js";

export async function mount(ctx) {
  await ctx.template("following"); if (!ctx.active()) return;
  let model = store.cache.get("following") || { users: [], cursor: null, loaded: false, feeds: new Map(), query: "" };
  model.feeds ||= new Map();
  model.authorPages ||= new Set();
  let loading = false;
  const groups = new Map(), queue = new RequestQueue(2);
  $("authorSearch").value = model.query || "";
  const save = () => remember("following", model);
  const smallScreen = () => window.matchMedia("(max-width: 1000px)").matches;
  function updateDirectoryToggle() {
    const layout = $("followingLayout");
    layout.classList.toggle("directory-collapsed", !!model.directoryCollapsed);
    const expanded = smallScreen() ? layout.classList.contains("directory-open") : !model.directoryCollapsed;
    $("authorDirectoryToggle").setAttribute("aria-expanded", String(expanded));
    $("authorDirectoryToggle").textContent = expanded ? "收起作者目录" : "展开作者目录";
  }
  function highlightAuthor(id) {
    model.activeAuthor = id;
    for (const button of $("authorDirectoryList").querySelectorAll("[data-author-target]")) {
      if (button.dataset.authorTarget === id) button.setAttribute("aria-current", "location");
      else button.removeAttribute("aria-current");
    }
  }
  const authorVisible = (user, query) => {
    if (store.hideForWomen && String(user.gender || "").toLowerCase() === "male") return false;
    return !query || [user.name, user.username, user.id].some(value => String(value || "").toLowerCase().includes(query));
  };
  function renderDirectory() {
    const query = $("authorSearch").value.trim().toLowerCase();
    const users = model.users.filter(user => authorVisible(user, query));
    const list = $("authorDirectoryList"), oldTop = list.scrollTop;
    list.innerHTML = users.length ? users.map(user => `<button type="button" class="directory-author" data-author-target="${esc(user.id)}" title="${esc(user.name || user.username || user.id)}"><span>${esc(user.name || user.username || "未知作者")}</span><small>@${esc(user.username || user.id)}</small></button>`).join("") : '<p class="muted">无匹配作者</p>';
    list.scrollTop = oldTop;
    $("authorDirectoryStatus").textContent = model.cursor ? `已读取 ${model.users.length} 位作者，继续读取中…` : `共 ${model.users.length} 位作者`;
    highlightAuthor(model.activeAuthor);
  }
  const locationObserver = new IntersectionObserver(entries => {
    const visible = entries.filter(entry => entry.isIntersecting && !entry.target.hidden);
    if (visible.length) highlightAuthor(visible[0].target.dataset.userId);
  }, { rootMargin: "-80px 0px -60% 0px" });
  function cancel(group) {
    group.controller?.abort(); group.controller = null; group.pending = false;
  }
  function updateControls(group) {
    const row = group.element.querySelector(".group-casts");
    const atStart = row.scrollLeft <= 3;
    const atEnd = row.scrollWidth - row.clientWidth - row.scrollLeft <= 3;
    group.element.querySelector(".group-prev").disabled = atStart;
    const next = group.element.querySelector(".group-more");
    next.disabled = group.pending || (atEnd && !group.feed.hasMore && !group.feed.error);
    next.textContent = group.pending ? "加载中…" : group.feed.error && atEnd ? "重试加载" : !atEnd ? "向右 →" : group.feed.hasMore ? "加载更多 →" : "已到末尾";
  }
  async function moveRight(group) {
    const row = group.element.querySelector(".group-casts");
    if (row.scrollWidth - row.clientWidth - row.scrollLeft > 3) {
      row.scrollBy({ left: row.clientWidth + 16, behavior: "smooth" }); return;
    }
    const previousCount = group.feed.items.length;
    await loadGroup(group);
    if (!ctx.active() || !group.element.isConnected) return;
    const next = row.children[previousCount];
    if (next) row.scrollTo({ left: next.offsetLeft - row.children[0].offsetLeft, behavior: "smooth" });
    updateControls(group);
  }
  function renderFeed(group) {
    const { feed, element } = group;
    const cards = element.querySelector(".group-casts");
    const added = feed.items.slice(cards.children.length);
    if (added.length) cards.insertAdjacentHTML("beforeend", added.map(c => cardHTML(c)).join(""));
    const message = element.querySelector(".group-message");
    message.classList.toggle("error", !!feed.error);
    message.textContent = group.pending ? "正在加载作品…" : feed.error ? `加载失败：${feed.error}` : !feed.loaded ? "接近此作者时加载最新作品" : !feed.items.length ? feed.hasMore ? "本页暂无音频作品，可继续加载" : "暂无作品" : !feed.hasMore ? "已加载全部作品" : `已显示 ${feed.items.length} 个作品`;
    updateControls(group);
    updateCardPlaying();
  }
  async function loadGroup(group) {
    if (group.pending || !group.feed.hasMore || group.element.hidden || !ctx.active()) return;
    const controller = new AbortController(); group.controller = controller; group.pending = true;
    renderFeed(group);
    try {
      await queue.run(async () => {
        const feed = group.feed, target = feed.items.length + 3;
        feed.error = "";
        feed.reveal(target - feed.items.length);
        if (feed.items.length < target && (!feed.loaded || feed.cursor)) {
          const requested = feed.cursor;
          const q = new URLSearchParams({ is_adult: String(feed.adult) });
          if (requested) q.set("cursor", requested);
          const snapshot = likeSnapshot();
          const data = await api(`/api/user/${encodeURIComponent(feed.user.id)}/casts?${q}`, { signal: controller.signal });
          if (controller.signal.aborted || group.controller !== controller || !ctx.active()) return;
          feed.accept(data, requested);
          feed.buffer = receiveLikes(feed.buffer, snapshot);
          feed.reveal(target - feed.items.length);
        }
      }, controller.signal);
    } catch (error) {
      if (!controller.signal.aborted && group.controller === controller && ctx.active()) group.feed.error = error.message;
    } finally {
      if (ctx.active() && group.controller === controller) {
        group.pending = false; group.controller = null; save(); renderFeed(group);
      }
    }
  }
  const groupObserver = new IntersectionObserver(entries => {
    for (const entry of entries) {
      const group = groups.get(entry.target.dataset.userId);
      if (group && entry.isIntersecting && !group.element.hidden && !group.feed.loaded && !group.feed.error) void loadGroup(group);
    }
  }, { rootMargin: "300px" });
  function removeGroups() {
    groupObserver.disconnect();
    locationObserver.disconnect();
    for (const group of groups.values()) cancel(group);
    groups.clear(); $("followingGrid").replaceChildren();
  }
  function render() {
    const query = $("authorSearch").value.trim().toLowerCase(); model.query = $("authorSearch").value;
    const ids = new Set(model.users.map(user => String(user.id)));
    for (const [id, group] of groups) {
      if (!ids.has(id)) { cancel(group); groupObserver.unobserve(group.element); locationObserver.unobserve(group.element); group.element.remove(); groups.delete(id); }
    }
    let count = 0;
    for (const user of model.users) {
      const id = String(user.id);
      let group = groups.get(id);
      if (!group) {
        const key = `${id}:${store.adult}`;
        const feed = model.feeds.get(key) || new AuthorFeed(user, store.adult); feed.user = user; model.feeds.set(key, feed);
        const element = document.createElement("article"); element.className = "panel author-card author-group"; element.dataset.userId = id;
        element.innerHTML = `<div class="author-group-header">
          ${user.avatar_url ? `<img class="author-avatar" src="/api/thumb?url=${encodeURIComponent(user.avatar_url)}" alt="" loading="lazy">` : '<span class="author-avatar">👤</span>'}
          <div class="author-group-info"><h2><a data-nav href="/authors/${encodeURIComponent(id)}">${esc(user.name || user.username || "未知作者")}</a></h2>
          <span class="muted">@${esc(user.username || "")} · 粉丝 ${esc(user.follower_count ?? "-")}</span></div>
          <button class="batch-btn unfollow">取消关注</button></div><p class="bio">${esc(user.bio || "")}</p>
          <div class="group-casts" tabindex="0" role="region" aria-label="${esc(user.name || user.username || '作者')}的作品，可左右滑动"></div>
          <div class="group-navigation"><button class="batch-btn group-prev" aria-label="向左查看作品">← 向左</button>
          <p class="group-message muted" role="status"></p><button class="batch-btn group-more" aria-label="向右查看或加载更多作品">加载更多 →</button></div>`;
        group = { feed, element, controller: null, pending: false }; groups.set(id, group); $("followingGrid").append(element);
        const row = element.querySelector(".group-casts");
        const savedLeft = feed.scrollLeft || 0;
        ctx.listen(row, "scroll", () => { feed.scrollLeft = row.scrollLeft; updateControls(group); });
        ctx.listen(row, "keydown", event => {
          if (event.target !== row) return;
          if (event.key === "ArrowRight") { event.preventDefault(); void moveRight(group); }
          else if (event.key === "ArrowLeft") { event.preventDefault(); row.scrollBy({ left: -row.clientWidth - 16, behavior: "smooth" }); }
        });
        renderFeed(group); groupObserver.observe(element);
        locationObserver.observe(element);
        requestAnimationFrame(() => { if (ctx.active() && element.isConnected) { row.scrollLeft = savedLeft; updateControls(group); } });
      }
      const matches = authorVisible(user, query);
      const wasHidden = group.element.hidden; group.element.hidden = !matches;
      if (matches) {
        count++;
        if (wasHidden) { groupObserver.unobserve(group.element); groupObserver.observe(group.element); }
      } else { cancel(group); renderFeed(group); }
    }
    $("followingCount").textContent = `已加载 ${model.users.length} 位作者${query || store.hideForWomen ? ` · 显示 ${count} 位` : ""}`;
    $("followingMessage").textContent = count ? "" : (query || (store.hideForWomen && model.users.length)) ? (model.cursor ? "正在检索更多作者…" : "无匹配作者") : "还没有关注作者";
    $("moreFollowing").hidden = !model.cursor; renderDirectory(); save();
  }
  async function load(reset = false) {
    if (loading) return;
    let advanced = false;
    loading = true; $("refreshFollowing").disabled = true; $("moreFollowing").disabled = true;
    $("followingMessage").textContent = "加载中…";
    if (reset) for (const group of groups.values()) { cancel(group); renderFeed(group); }
    try {
      const requested = reset ? null : model.cursor;
      const q = requested ? `?cursor=${encodeURIComponent(requested)}` : "";
      const data = await ctx.api("/api/followees" + q); if (!ctx.active()) return;
      const unique = new Map((reset ? [] : model.users).map(user => [String(user.id), user]));
      (data.data || []).forEach(user => unique.set(String(user.id), user));
      if (reset) { removeGroups(); model.feeds = new Map(); model.authorPages = new Set(); }
      model.authorPages.add(requested);
      const next = data.next_cursor || null;
      const cursor = model.authorPages.has(next) ? null : next;
      model.users = [...unique.values()]; model.cursor = cursor; model.loaded = true;
      render(); advanced = true;
    } catch (error) {
      if (ctx.active()) { $("followingMessage").textContent = "加载失败：" + error.message; $("authorDirectoryStatus").textContent = "作者列表读取失败，可点击加载更多作者重试"; }
    }
    finally {
      loading = false;
      if (ctx.active()) { $("refreshFollowing").disabled = false; $("moreFollowing").disabled = false; }
      if (advanced && ctx.active() && model.cursor) void load();
    }
  }
  adultControl(ctx, () => { removeGroups(); render(); });
  hideForWomenControl(ctx, () => render());
  ctx.listen($("authorSearch"), "input", () => { render(); if ($("authorSearch").value.trim() && model.cursor) void load(); });
  ctx.listen($("refreshFollowing"), "click", () => load(true));
  ctx.listen($("authorDirectoryToggle"), "click", () => {
    if (smallScreen()) $("followingLayout").classList.toggle("directory-open");
    else model.directoryCollapsed = !model.directoryCollapsed;
    updateDirectoryToggle(); save();
  });
  ctx.listen($("authorDirectoryList"), "click", event => {
    const button = event.target.closest("[data-author-target]"); if (!button) return;
    const group = groups.get(button.dataset.authorTarget); if (!group) return;
    if (smallScreen()) { $("followingLayout").classList.remove("directory-open"); updateDirectoryToggle(); }
    group.element.scrollIntoView({ block: "start", behavior: "smooth" });
    highlightAuthor(button.dataset.authorTarget);
  });
  ctx.listen(ctx.root, "keydown", event => {
    if (event.key === "Escape") { $("followingLayout").classList.remove("directory-open"); updateDirectoryToggle(); }
  });
  ctx.listen($("moreFollowing"), "click", () => load());
  ctx.listen($("followingGrid"), "click", async event => {
    const button = event.target.closest(".unfollow, .group-more, .group-prev"); if (!button || button.disabled) return;
    const id = button.closest(".author-group").dataset.userId, group = groups.get(id);
    if (button.classList.contains("group-more")) { void moveRight(group); return; }
    if (button.classList.contains("group-prev")) {
      const row = group.element.querySelector(".group-casts"); row.scrollBy({ left: -row.clientWidth - 16, behavior: "smooth" }); return;
    }
    button.disabled = true;
    try {
      await ctx.api(`/api/user/${encodeURIComponent(id)}/follow`, { method: "DELETE" }); if (!ctx.active()) return;
      cancel(group); model.users = model.users.filter(user => String(user.id) !== id);
      for (const [key, feed] of model.feeds) if (String(feed.user.id) === id) model.feeds.delete(key);
      render();
    } catch (error) { if (ctx.active()) { button.disabled = false; showToast(error.message, "bad"); } }
  });
  ctx.listen(window, "resize", () => { updateDirectoryToggle(); for (const group of groups.values()) updateControls(group); });
  const observer = new IntersectionObserver(entries => { if (entries[0].isIntersecting && model.loaded && model.cursor) void load(); }, { rootMargin: "300px" });
  observer.observe($("followingSentinel"));
  ctx.cleanup(() => { observer.disconnect(); groupObserver.disconnect(); locationObserver.disconnect(); for (const group of groups.values()) cancel(group); });
  updateDirectoryToggle();
  if (model.loaded) { render(); if (model.cursor) void load(); } else await load(true);
}
