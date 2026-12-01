import { $, api, esc, icon, store, events, navigate, refreshAuth, loginLink, showToast } from "./core.js";
import { submitDownload, wakeTasks } from "./tasks.js";

const routes = {
  discover: { title: "发现", module: "discover" }, timeline: { title: "关注动态", module: "timeline", auth: true },
  search: { title: "作品搜索", module: "search" },
  following: { title: "我的关注", module: "following", auth: true }, likes: { title: "我的喜欢", module: "likes", auth: true },
  downloads: { title: "下载管理", module: "downloads" }, settings: { title: "账号设置", module: "settings" },
  authors: { title: "作者作品", module: "author" }
};
let current, player, sequence = 0;
let lastLoggedIn = false;
const positions = new Map();
function closeMenu() {
  $("appNav").classList.remove("open");
  $("menuToggle").setAttribute("aria-expanded", "false");
  $("navBackdrop").hidden = true;
  document.body.classList.remove("nav-open");
  $("pageRoot").inert = false;
  $("playerRoot").inert = false;
}
function makeContext(url, id, controller) {
  const cleanups = [];
  const ctx = {
    url, id, root: $("pageRoot"), signal: controller.signal,
    active: () => !controller.signal.aborted,
    api: (path, options = {}) => api(path, { ...options, signal: controller.signal }),
    listen(target, event, handler) { target.addEventListener(event, handler, { signal: controller.signal }); },
    cleanup(fn) { cleanups.push(fn); },
    async template(name) {
      const response = await fetch(`/static/pages/${name}.html`, { signal: controller.signal });
      if (!response.ok) throw new Error("页面模板加载失败");
      const html = await response.text();
      if (ctx.active()) ctx.root.innerHTML = html;
    },
    dispose() { cleanups.forEach(fn => fn()); controller.abort(); }
  };
  return ctx;
}
async function renderRoute(url, scroll = 0) {
  const ticket = ++sequence;
  if (current) current.dispose();
  const segments = url.pathname.split("/").filter(Boolean);
  const route = routes[segments[0]];
  const valid = route && (segments[0] === "authors" ? segments.length === 2 : segments.length === 1);
  const controller = new AbortController();
  const ctx = makeContext(url, segments[1] || "", controller);
  current = ctx;
  ctx.root.innerHTML = '<div class="loading-state" role="status"><span class="loading-orbit" aria-hidden="true"></span><p>正在加载页面…</p></div>';
  closeMenu();
  document.querySelectorAll(".app-nav a").forEach(link => {
    if (link.pathname === url.pathname) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
  if (!valid) { ctx.root.innerHTML = '<h1>页面不存在</h1><p><a href="/discover" data-nav>返回发现</a></p>'; return; }
  $("pageTitle").textContent = route.title; document.title = `OTOBANANA · ${route.title}`;
  const needsUserId = segments[0] === "following" && !store.auth.userId;
  if (route.auth && (!store.auth.loggedIn || needsUserId)) {
    if (store.auth.state === "network_error") {
      ctx.root.innerHTML = '<h1>' + route.title + '</h1><div class="panel"><p>暂时无法验证账号，登录信息已保留。请检查网络后重试。</p><button class="batch-btn" id="retryPageAuth">重新检查登录</button></div>';
      ctx.listen($("retryPageAuth"), "click", () => { void refreshAuth().catch(error => showToast(error.message, "bad")); });
      return;
    }
    const message = store.auth.loggedIn ? "请先在账号设置填写你的主页 UUID，再查看此页面。" : "登录后查看此页面。";
    ctx.root.innerHTML = `<h1>${route.title}</h1><div class="panel"><p>${message}</p><a href="${esc(loginLink(url.pathname + url.search))}" data-nav>前往账号设置${store.auth.loggedIn ? "" : "登录"}</a></div>`;
    return;
  }
  try {
    const page = await import(`./pages/${route.module}.js`);
    if (ticket !== sequence) return;
    await page.mount(ctx);
    if (ticket !== sequence) return;
    player.updateCardPlaying();
    requestAnimationFrame(() => { if (ctx.active()) window.scrollTo(0, scroll); });
  } catch (error) {
    if (error.name === "AbortError" || ticket !== sequence) return;
    ctx.root.innerHTML = `<div class="panel error">页面加载失败：${esc(error.message)}</div>`;
  }
}
function changeRoute(raw, { replace = false, pop = false } = {}) {
  const url = new URL(raw, location.origin);
  if (url.origin !== location.origin) return;
  const old = current?.url;
  if (old) positions.set(old.pathname + old.search, window.scrollY);
  if (!pop) history[replace ? "replaceState" : "pushState"]({ from: old ? old.pathname + old.search : "/discover" }, "", url.pathname + url.search);
  void renderRoute(url, positions.get(url.pathname + url.search) || 0);
}
events.addEventListener("navigate", event => changeRoute(event.detail.url, event.detail));
window.addEventListener("popstate", () => changeRoute(location.href, { pop: true }));
events.addEventListener("auth", () => {
  $("accountLink").textContent = store.auth.loggedIn ? "账号 · 已连接" : store.auth.state === "network_error" ? "账号 · 连接待恢复" : store.auth.expired ? "账号 · 登录过期" : "账号设置";
  $("accountLink").classList.toggle("signed-in", store.auth.loggedIn);
  $("accountLink").classList.toggle("expired", store.auth.expired);
  const section = current?.url.pathname.split("/")[1];
  if (current && routes[section]?.auth && (!store.auth.loggedIn || lastLoggedIn !== store.auth.loggedIn)) void renderRoute(current.url);
  lastLoggedIn = store.auth.loggedIn;
});
document.addEventListener("click", event => {
  const link = event.target.closest("a[data-nav]");
  if (link && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && !link.target) {
    event.preventDefault(); navigate(link.href); return;
  }
  const card = event.target.closest(".card"), button = event.target.closest("button");
  if (!card || !button || !player) return;
  if (button.classList.contains("btn-play")) player.playFromCard(card);
  else if (button.classList.contains("btn-enq")) player.enqueueCard(card);
  else if (button.classList.contains("btn-dl")) void submitDownload(JSON.parse(card.dataset.cast), button);
});
$("menuToggle").addEventListener("click", () => {
  const open = $("appNav").classList.toggle("open"); $("menuToggle").setAttribute("aria-expanded", String(open));
  $("navBackdrop").hidden = !open;
  document.body.classList.toggle("nav-open", open);
  $("pageRoot").inert = open;
  $("playerRoot").inert = open;
});
$("navBackdrop").addEventListener("click", closeMenu);
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("appNav").classList.contains("open")) { closeMenu(); $("menuToggle").focus(); }
});
window.addEventListener("resize", () => { if (innerWidth > 760) closeMenu(); });
$("backTop").addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));
window.addEventListener("scroll", () => $("backTop").classList.toggle("visible", window.scrollY > innerHeight), { passive: true });
document.addEventListener("error", event => {
  const image = event.target;
  if (image.tagName !== "IMG") return;
  const replacement = document.createElement("span"); replacement.className = "placeholder"; replacement.innerHTML = icon("audio"); image.replaceWith(replacement);
}, true);
async function init() {
  const response = await fetch("/static/player.html");
  if (!response.ok) throw new Error("播放器加载失败");
  $("playerRoot").innerHTML = await response.text();
  player = await import("./player.js");
  try { await refreshAuth(); } catch (error) { showToast(error.message, "bad"); }
  if (location.pathname === "/") history.replaceState({}, "", "/discover" + location.search);
  history.scrollRestoration = "manual";
  await renderRoute(new URL(location.href));
  wakeTasks();
}
init().catch(error => { $("pageRoot").innerHTML = `<p class="error">启动失败：${esc(error.message)}</p>`; });
