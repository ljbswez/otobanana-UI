export const $ = id => document.getElementById(id);
export const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
export const castKey = cast => String(cast.post_ptr_id ?? cast.audio_url ?? "");
const icons = {
  play: '<path d="m9 5 11 7-11 7Z"/>',
  queue: '<path d="M4 6h13M4 11h9M4 16h5m8-3v8m-4-4h8"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
  audio: '<path d="M4 14v-3a8 8 0 0 1 16 0v3M4 12h3v8H5a2 2 0 0 1-2-2v-4a2 2 0 0 1 1-2Zm16 0h-3v8h2a2 2 0 0 0 2-2v-4a2 2 0 0 0-1-2Z"/>',
  comment: '<path d="M21 11a9 9 0 0 1-9 9H3l2-5a9 9 0 1 1 16-4Z"/>',
  gift: '<path d="M3 8h18v4H3Zm2 4v9h14v-9M12 8v13m0-13H8a3 3 0 1 1 3-3Zm0 0h4a3 3 0 1 0-3-3Z"/>'
};
export function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${icons[name] || icons.audio}</svg>`;
}
function loadHideForWomen() {
  try { return localStorage.getItem("otobanana:hideForWomen") === "true"; } catch { return false; }
}
export const store = { auth: { loggedIn: false, userId: "", expired: false }, adult: true, hideForWomen: loadHideForWomen(), tasks: {}, cache: new Map() };
export const events = new EventTarget();
let toastTimer;
export function showToast(message, type = "ok") {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").className = `${type} show`;
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 6000);
}
export async function api(url, options = {}) {
  const requestAuth = store.auth;
  const response = await fetch(url, { cache: "no-store", ...options });
  const data = await response.json();
  if (!response.ok || data.error) {
    if (response.status === 401 && !url.startsWith("/api/bridge") && !url.startsWith("/api/window-login") && url !== "/api/login" && store.auth === requestAuth) setAuth({ logged_in: false, expired: true });
    const error = new Error(data.error || `请求失败 (${response.status})`);
    error.status = response.status; error.code = data.code;
    throw error;
  }
  return data;
}
export const post = (url, body, options = {}) => api(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), ...options,
});
export function setAuth(data) {
  store.auth = { loggedIn: !!data.logged_in, userId: data.user_id || "", expired: !!data.expired,
    state: data.state || (data.logged_in ? "connected" : data.expired ? "expired" : "signed_out"), name: data.display_name || "", mode: data.mode || "" };
  events.dispatchEvent(new Event("auth"));
}
export async function refreshAuth() {
  const data = await api("/api/auth-status"); setAuth(data); return data;
}
export function navigate(url, options = {}) { events.dispatchEvent(new CustomEvent("navigate", { detail: { url, ...options } })); }
export function loginLink(returnTo = location.pathname + location.search) { return `/settings?return=${encodeURIComponent(returnTo)}`; }
export function adultControl(ctx, onChange, forced = false) {
  const checkbox = $("adult");
  if (!checkbox) return;
  checkbox.checked = forced || store.adult; checkbox.disabled = forced;
  ctx.listen(checkbox, "change", () => { store.adult = checkbox.checked; store.cache.clear(); onChange(); });
}
export function hideForWomenControl(ctx, onChange, elementId = "hideForWomen") {
  const checkbox = $(elementId);
  if (!checkbox) return;
  checkbox.checked = !!store.hideForWomen;
  ctx.listen(checkbox, "change", () => {
    store.hideForWomen = checkbox.checked;
    try { localStorage.setItem("otobanana:hideForWomen", String(store.hideForWomen)); } catch {}
    store.cache.clear();
    onChange();
  });
}
export function remember(key, value) {
  store.cache.delete(key); store.cache.set(key, value);
  while (store.cache.size > 16) store.cache.delete(store.cache.keys().next().value);
}
