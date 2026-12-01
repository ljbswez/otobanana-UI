import { $, esc, castKey, showToast } from "./core.js";
import { likeButton } from "./likes.js";
const QUEUE_KEY = "otobanana_queue_v1";
const playQueue = [];  // {id, cast, title, author, url, audio, playing, duration}

function castTitle(cast) {
  const post = cast.post || {};
  return post.title || post.mask_title || "未命名";
}

function castAuthor(cast) {
  const post = cast.post || {};
  const user = post.user || {};
  return user.name || user.username || "未知作者";
}

function castStreamUrl(cast) {
  return "/api/stream?url=" + encodeURIComponent(cast.audio_url);
}

function makeQueueId(cast) {
  return String(cast.post_ptr_id ?? cast.audio_url ?? Math.random());
}

// 加入队列;已在队列则返回已有项。autoplay=true 时立即播放。
function addToQueue(cast, autoplay = false) {
  if (!cast || !cast.audio_url) return null;
  const id = makeQueueId(cast);
  let item = playQueue.find(q => q.id === id);
  if (item) {
    if (autoplay) playQueueItem(item);
    return item;
  }
  item = {
    id, cast,
    title: castTitle(cast),
    author: castAuthor(cast),
    url: castStreamUrl(cast),
    playing: false,
    duration: 0,
    audio: new Audio(),
  };
  item.audio.preload = "none";
  item.audio.src = item.url;
  item.audio.addEventListener("loadedmetadata", () => {
    item.duration = item.audio.duration || 0;
    updateQueueUI();
  });
  item.audio.addEventListener("timeupdate", () => updateQueueUI());
  item.audio.addEventListener("ended", () => {
    item.playing = false;
    updateQueueUI();
    updateCardPlaying();
  });
  item.audio.addEventListener("error", () => {
    item.playing = false;
    updateQueueUI();
    showToast(`播放失败: ${item.title}`, "bad");
  });
  playQueue.push(item);
  saveQueue();
  renderQueue();
  if (autoplay) playQueueItem(item);
  return item;
}

function playQueueItem(item) {
  if (item.playing || !item.audio) return;
  item.audio.play().then(() => {
    item.playing = true;
    updateQueueUI();
    updateCardPlaying();
  }).catch(() => {
    showToast(`无法播放: ${item.title}`, "bad");
  });
}

function toggleQueueItem(id) {
  const item = playQueue.find(q => q.id === id);
  if (!item) return;
  if (item.playing) {
    item.audio.pause();
    item.playing = false;
    updateQueueUI();
    updateCardPlaying();
  } else {
    playQueueItem(item);
  }
}

function seekQueueItem(id, time) {
  const item = playQueue.find(q => q.id === id);
  if (item && isFinite(time)) item.audio.currentTime = time;
}

function removeFromQueue(id) {
  const idx = playQueue.findIndex(q => q.id === id);
  if (idx < 0) return;
  const item = playQueue[idx];
  item.audio.pause();
  item.audio.removeAttribute("src");
  item.audio.load();
  playQueue.splice(idx, 1);
  saveQueue();
  renderQueue();
  updateCardPlaying();
}

function clearQueue() {
  playQueue.forEach(item => {
    item.audio.pause();
    item.audio.removeAttribute("src");
    item.audio.load();
  });
  playQueue.length = 0;
  saveQueue();
  renderQueue();
  updateCardPlaying();
}

// 卡片"播放中"徽标:多路同时播放时,多张卡片一起亮起
function updateCardPlaying() {
  const playingIds = new Set(playQueue.filter(i => i.playing).map(i => i.id));
  document.querySelectorAll(".card").forEach(card => {
    try {
      const cast = JSON.parse(card.dataset.cast);
      const on = playingIds.has(castKey(cast));
      card.classList.toggle("playing", on);
      const badge = card.querySelector(".play-badge");
      if (badge) badge.style.display = on ? "" : "none";
    } catch (e) {}
  });
}

// 队列渲染:renderQueue 全量重建列表,updateQueueUI 增量更新(不重建 DOM,拖动进度条不跳动)
function fmtTime(s) {
  if (!isFinite(s) || s <= 0) return "0:00";
  const m = Math.floor(s / 60), sec = Math.floor(s % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}

function renderQueue() {
  $("queueList").innerHTML = playQueue.map(q => `
    <div class="qitem ${q.playing ? "playing" : ""}" data-qid="${esc(q.id)}">
      <button class="qbtn-play" title="${q.playing ? "暂停" : "播放"}">${q.playing ? "❚❚" : "▶"}</button>
      <div class="qinfo">
        <div class="qname" title="${esc(q.title)}">${esc(q.title)}</div>
        <div class="qauthor" title="${esc(q.author)}">${esc(q.author)}</div>
        <div class="qbar-row">
          <input class="qbar" type="range" min="0" max="${q.duration || 0}" step="0.1" value="${q.audio.currentTime || 0}" aria-label="${esc(q.title)} 播放进度">
          <span class="qtime">${fmtTime(q.audio.currentTime || 0)} / ${fmtTime(q.duration || 0)}</span>
        </div>
      </div>
      ${likeButton(q.cast, false)}
      <button class="qbtn-x" title="从列表移除" aria-label="移除 ${esc(q.title)}">✕</button>
    </div>`).join("");
  updateQueueUI();
}

function updateQueueUI() {
  const playing = playQueue.filter(i => i.playing).length;
  $("queueFab").classList.toggle("is-playing", playing > 0);
  $("queueCount").textContent = playing ? `${playing}/${playQueue.length}` : String(playQueue.length);
  $("queueCount2").textContent = String(playQueue.length);
  $("queueEmpty").style.display = playQueue.length ? "none" : "block";
  playQueue.forEach(q => {
    const row = $("queueList").querySelector(`[data-qid="${CSS.escape(q.id)}"]`);
    if (!row) return;
    row.classList.toggle("playing", q.playing);
    const btn = row.querySelector(".qbtn-play");
    btn.textContent = q.playing ? "❚❚" : "▶";
    btn.title = q.playing ? "暂停" : "播放";
    btn.setAttribute("aria-label", `${q.playing ? "暂停" : "播放"} ${q.title}`);
    const bar = row.querySelector(".qbar");
    const t = row.querySelector(".qtime");
    const dur = q.duration || q.audio.duration || 0;
    if (bar.max != dur) bar.max = dur;
    if (document.activeElement !== bar) bar.value = q.audio.currentTime || 0;
    const progress = Number.isFinite(dur) && dur > 0 ? Math.max(0, Math.min(100, (q.audio.currentTime || 0) / dur * 100)) : 0;
    bar.style.setProperty("--progress", `${progress}%`);
    t.textContent = `${fmtTime(q.audio.currentTime || 0)} / ${fmtTime(dur)}`;
  });
}

// ===== 播放列表面板交互 =====
function setQueueOpen(open) {
  const panel = $("queuePanel");
  panel.style.display = open ? "flex" : "none";
  $("queueFab").setAttribute("aria-expanded", String(open));
  if (!open && panel.contains(document.activeElement)) $("queueFab").focus();
}
function toggleQueuePanel() {
  setQueueOpen($("queuePanel").style.display === "none");
}

$("queueFab").addEventListener("click", toggleQueuePanel);
$("queueCollapse").addEventListener("click", () => setQueueOpen(false));
$("queueClear").addEventListener("click", () => {
  if (playQueue.length && confirm("清空播放列表?")) clearQueue();
});
$("queueVolume").addEventListener("input", e => {
  const v = parseFloat(e.target.value);
  playQueue.forEach(i => { i.audio.volume = v; });
  try { localStorage.setItem("otobanana_queue_vol", String(v)); } catch (err) {}
});

// 列表项事件委托:播放/暂停、移除、进度拖动
$("queueList").addEventListener("click", e => {
  const row = e.target.closest(".qitem");
  if (!row) return;
  const id = row.dataset.qid;
  if (e.target.closest(".qbtn-play")) { toggleQueueItem(id); return; }
  if (e.target.closest(".qbtn-x")) { removeFromQueue(id); return; }
});
$("queueList").addEventListener("input", e => {
  if (e.target.classList.contains("qbar")) {
    const row = e.target.closest(".qitem");
    if (row) seekQueueItem(row.dataset.qid, parseFloat(e.target.value));
  }
});

// Esc 收起面板
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && $("queuePanel").style.display !== "none") setQueueOpen(false);
});

// localStorage 持久化:刷新页面后恢复队列(不自动播放)
function saveQueue() {
  try {
    localStorage.setItem(QUEUE_KEY, JSON.stringify(playQueue.map(i => ({ id: i.id, cast: i.cast }))));
  } catch (e) {}
}

function restoreQueue() {
  try {
    const raw = localStorage.getItem(QUEUE_KEY);
    if (!raw) return;
    const items = JSON.parse(raw);
    (Array.isArray(items) ? items : []).slice(0, 50).forEach(i => { if (i && i.cast) addToQueue(i.cast, false); });
  } catch (e) {}
}

// 卡片"▶ 播放"= 加入列表并立即播放(多路,不打断已在播的)
function playFromCard(card) {
  try {
    const cast = JSON.parse(card.dataset.cast);
    if (!cast || !cast.audio_url) { showToast("该内容没有音频", "bad"); return; }
    addToQueue(cast, true);
  } catch (e) {}
}

// 卡片"⬚ 加入列表"= 只入列不播放
function enqueueCard(card) {
  try {
    const cast = JSON.parse(card.dataset.cast);
    if (!cast || !cast.audio_url) { showToast("该内容没有音频", "bad"); return; }
    const item = addToQueue(cast, false);
    showToast(item ? `已加入播放列表(${playQueue.length})` : "加入失败", "ok");
  } catch (e) {}
}


restoreQueue();
try {
  const v = localStorage.getItem("otobanana_queue_vol");
  if (v !== null && Number.isFinite(Number(v))) {
    $("queueVolume").value = v;
    playQueue.forEach(item => { item.audio.volume = Number(v); });
  }
} catch (e) {}
export { playFromCard, enqueueCard, updateCardPlaying };
