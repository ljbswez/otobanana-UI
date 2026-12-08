import { $, store, events, post, setAuth, refreshAuth, navigate, showToast } from "../core.js";
import { requestExtensionSync } from "../extension-sync.js";

export async function mount(ctx) {
  await ctx.template("settings"); if (!ctx.active()) return;
  const returnTo = ctx.url.searchParams.get("return");
  let android = false;
  let windowLoginSupported = true;
  let platform = {};
  let pollTimer = null;
  let pair = null, pairTimer = null, pairLoading = false, pairTicket = 0;

  function stopPolling() {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  }

  function safeReturn() {
    if (!returnTo || !returnTo.startsWith("/") || returnTo.startsWith("//")) return null;
    const url = new URL(returnTo, location.origin);
    return url.origin === location.origin && /^\/(discover|timeline|following|likes|downloads|search|authors\/[^/]+)(?:\/)?$/.test(url.pathname) ? url.pathname + url.search : null;
  }

  function setWindowBusy(busy, label = "等待窗口登录…") {
    const btn = $("windowLoginBtn");
    if (!btn) return;
    btn.disabled = busy;
    btn.textContent = busy ? label : store.auth.loggedIn ? "🔑 重新打开登录窗口" : "🔑 打开登录窗口";
  }

  function render() {
    const auth = store.auth, connected = auth.loggedIn;
    const state = connected ? "connected" : auth.state || (auth.expired ? "expired" : "signed_out");
    const titles = { connected: "账号已连接", expired: "需要重新登录", network_error: "暂时无法验证登录", signed_out: "尚未登录" };
    $("accountStateTitle").textContent = connected && auth.name ? auth.name + " · 已连接" : titles[state] || "正在检查登录状态";
    $("accountState").className = "account-state " + state;
    if (connected) {
      $("loginStatusText").textContent = "登录信息已在本机加密保存并自动续期，后续启动自动恢复。";
    } else if (auth.expired) {
      $("loginStatusText").textContent = "登录凭证已过期，请点击下方按钮重新登录。";
    } else if (android) {
      $("loginStatusText").textContent = "扫描电脑二维码，或选择已有登录文件。";
    } else if (windowLoginSupported) {
      $("loginStatusText").textContent = "点击下方按钮弹出独立登录窗口，完成登录即可自动同步（邮箱登录稳定；如需 Google 登录可展开下方 Chrome 扩展同步）。";
    } else {
      $("loginStatusText").textContent = "请使用下方 Chrome 扩展同步或粘贴 Cookie / cURL 登录。";
    }
    $("desktopConnect").hidden = android;
    $("androidConnect").hidden = !android;
    $("windowLoginBtn").hidden = !windowLoginSupported || android;
    if (!$("windowLoginBtn").disabled) {
      $("windowLoginBtn").textContent = connected ? "🔑 重新打开登录窗口" : "🔑 打开登录窗口";
    }
    $("pairingPanel").hidden = android || !connected;
    $("logoutBtn").hidden = !connected;
    $("loginUserId").value = auth.userId || "";
    $("saveUserBtn").hidden = !connected; $("saveUserBtn").style.display = connected ? "" : "none";
    if (!connected) { clearTimeout(pairTimer); pairTimer = null; }
  }

  function drawPair(data) {
    pair = data;
    const active = ["ready", "waiting", "approved", "sending", "sent"].includes(data.state);
    $("cancelPairing").hidden = !active;
    $("approvePairing").hidden = data.state !== "waiting";
    $("pairingCode").hidden = !data.code || !active; $("pairingCode").textContent = data.code || "";
    if (data.qr_svg) { $("pairQr").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(data.qr_svg); $("pairQrWrap").hidden = false; }
    if (!active) { $("pairQrWrap").hidden = true; $("pairQr").removeAttribute("src"); }
    const left = Number(data.expires_in) || 0;
    const states = {
      ready: "请用手机 App 扫描二维码，还剩 " + left + " 秒。",
      waiting: (data.device_name || "Android 手机") + " 请求连接，请核对双方配对码后确认。",
      approved: "已确认手机，正在传送登录信息…",
      sending: "正在传送登录信息…",
      sent: "手机正在验证账号，请保持 App 打开…",
      completed: "手机已连接，之后可以独立使用。",
      expired: "配对窗口已结束，可重新生成二维码。",
      cancelled: "配对已取消，可重新生成。",
      failed: "配对未完成，请检查电脑账号后重新生成。",
    };
    $("pairingStatus").textContent = states[data.state] || ($("pairAddress").options.length ? "首次配对请让手机与电脑处于同一局域网。" : "未找到局域网地址，请连接网络后重试。");
  }

  async function updatePairing() {
    clearTimeout(pairTimer);
    if (android || !store.auth.loggedIn || !ctx.active() || pairLoading) return;
    pairLoading = true; const ticket = pairTicket;
    try {
      const data = await ctx.api("/api/pairing/status"); if (!ctx.active() || ticket !== pairTicket) return;
      const selected = $("pairAddress").value;
      $("pairAddress").replaceChildren(...(data.addresses || []).map(address => new Option(address, address)));
      if ((data.addresses || []).includes(selected)) $("pairAddress").value = selected;
      $("showPairing").disabled = !(data.addresses || []).length;
      drawPair(data);
    } catch {
      if (ctx.active()) $("pairingStatus").textContent = "无法读取配对状态，请检查局域网连接。";
    } finally {
      pairLoading = false;
      if (ctx.active() && !android && store.auth.loggedIn) pairTimer = setTimeout(updatePairing, 1000);
    }
  }

  function success(data) {
    stopPolling();
    setWindowBusy(false);
    const uid = data.user_id || data.userId || $("loginUserId").value.trim();
    store.cache.clear(); setAuth({ logged_in: true, user_id: uid, mode: "cookie", state: "connected" });
    $("loginToken").value = ""; $("loginMsg").textContent = "登录成功"; showToast("登录成功");
    const target = safeReturn();
    if (target) navigate(target, { replace: true });
    else void updatePairing();
  }

  async function pollWindowStatus() {
    if (!ctx.active()) return;
    try {
      const state = await ctx.api("/api/window-login/status");
      if (!ctx.active()) return;
      if (state.message) $("loginMsg").textContent = state.message;
      if (state.phase === "waiting" || state.phase === "verifying") {
        setWindowBusy(true, state.phase === "verifying" ? "正在验证登录…" : "等待窗口登录…");
        pollTimer = setTimeout(pollWindowStatus, 800);
        return;
      }
      stopPolling();
      setWindowBusy(false);
      if (state.phase === "success" && state.ok) success(state);
    } catch (error) {
      if (!ctx.active()) return;
      stopPolling();
      setWindowBusy(false);
      $("loginMsg").textContent = error.message;
    }
  }

  ctx.listen(events, "auth", render);
  ctx.listen(window, "otobanana-auth-changed", async event => {
    if (!ctx.active() || !android) return;
    if (!event.detail?.ok) {
      $("loginMsg").textContent = event.detail?.message || "账号连接未完成，请重试";
      return;
    }
    try {
      const data = await refreshAuth();
      if (ctx.active() && data.logged_in) success(data);
    } catch {
      if (ctx.active()) $("loginMsg").textContent = "无法读取账号状态，请刷新重试";
    }
  });

  ctx.listen($("windowLoginBtn"), "click", async () => {
    stopPolling();
    setWindowBusy(true, "正在打开登录窗口…");
    $("loginMsg").textContent = "正在启动独立登录窗口…";
    try {
      const state = await post("/api/window-login/start", {}, { signal: ctx.signal });
      if (!ctx.active()) return;
      if (state.message) $("loginMsg").textContent = state.message;
      if (state.phase === "success" && state.ok) success(state);
      else if (state.phase === "waiting" || state.phase === "verifying") {
        setWindowBusy(true, "等待窗口登录…");
        pollTimer = setTimeout(pollWindowStatus, 800);
      } else setWindowBusy(false);
    } catch (error) {
      if (!ctx.active()) return;
      setWindowBusy(false);
      $("loginMsg").textContent = "启动登录窗口失败：" + error.message;
    }
  });

  ctx.listen($("openSiteLogin"), "click", () => { window.open("https://otobanana.com/login", "_blank", "noopener"); });

  ctx.listen($("copyExtensionPath"), "click", async () => {
    if (!platform.extension_path) { $("loginMsg").textContent = "扩展文件夹位于项目内的 chrome-extension 目录。"; return; }
    try { await navigator.clipboard.writeText(platform.extension_path); showToast("扩展文件夹路径已复制"); }
    catch { $("loginMsg").textContent = "扩展文件夹：" + platform.extension_path; }
  });

  ctx.listen($("syncLogin"), "click", async () => {
    const button = $("syncLogin"); button.disabled = true; button.textContent = "同步中…"; $("loginMsg").textContent = "";
    try {
      const challenge = await ctx.api("/api/bridge-challenge");
      const data = await requestExtensionSync(challenge.challenge, $("loginUserId").value.trim(), ctx.signal);
      if (ctx.active()) success(data);
    } catch (error) { if (ctx.active()) $("loginMsg").textContent = error.message; }
    finally { if (ctx.active()) { button.disabled = false; button.textContent = "同步 Chrome 登录"; } }
  });

  ctx.listen($("showPairing"), "click", async () => {
    const button = $("showPairing"); if (button.disabled) return;
    button.disabled = true; const ticket = ++pairTicket;
    try {
      const data = await post("/api/pairing/start", { address: $("pairAddress").value });
      if (ctx.active() && ticket === pairTicket) drawPair(data);
    } catch (error) { if (ctx.active()) $("pairingStatus").textContent = error.message; }
    finally { if (ctx.active()) { button.disabled = false; void updatePairing(); } }
  });

  ctx.listen($("approvePairing"), "click", async () => {
    const button = $("approvePairing"); button.disabled = true;
    try {
      const data = await post("/api/pairing/approve", { id: pair?.id, request_id: pair?.request_id });
      if (ctx.active()) drawPair(data);
    } catch (error) { if (ctx.active()) $("pairingStatus").textContent = error.message; }
    finally { if (ctx.active()) button.disabled = false; }
  });

  ctx.listen($("cancelPairing"), "click", async () => {
    ++pairTicket;
    try {
      const data = await post("/api/pairing/cancel", { id: pair?.id });
      if (ctx.active()) drawPair(data);
    } catch (error) { if (ctx.active()) $("pairingStatus").textContent = error.message; }
  });

  ctx.listen($("scanPairing"), "click", () => { location.href = "otobanana-app://pair-login"; });
  ctx.listen($("importCredentialFile"), "click", () => { location.href = "otobanana-app://import-credential"; });

  ctx.listen($("loginSubmit"), "click", async () => {
    const text = $("loginToken").value.trim(), body = { user_id: $("loginUserId").value.trim() };
    if (!text) { $("loginMsg").textContent = "请先粘贴凭证"; return; }
    const button = $("loginSubmit"); button.disabled = true; button.textContent = "验证中…";
    const refresh = text.match(/REFRESH_TOKEN=([^\s;'"`]+)/i);
    const access = text.match(/ACCESS_TOKEN=([^\s;'"`]+)/i);
    const device = text.match(/DEVICE_ID=([^\s;'"`]+)/i);
    if (refresh || access) {
      if (refresh) body.refresh_token = refresh[1];
      if (access) body.access_token = access[1];
      if (device) body.device_id = device[1];
    } else {
      body.credential = text;
    }
    try {
      const data = await post("/api/login", body, { signal: ctx.signal });
      if (ctx.active()) success(data);
    } catch (error) { if (ctx.active()) $("loginMsg").textContent = "登录失败：" + error.message; }
    finally { if (ctx.active()) { button.disabled = false; button.textContent = "验证并导入"; } }
  });

  ctx.listen($("saveUserBtn"), "click", async () => {
    const userId = $("loginUserId").value.trim();
    if (!userId) { $("loginMsg").textContent = "请填写主页 UUID"; return; }
    try {
      const data = await post("/api/update-user", { user_id: userId }, { signal: ctx.signal });
      if (!ctx.active()) return;
      store.cache.clear(); setAuth({ logged_in: true, user_id: data.user_id || userId }); $("loginMsg").textContent = "主页 UUID 已保存";
      const target = safeReturn(); if (target) navigate(target, { replace: true });
    } catch (error) { if (ctx.active()) $("loginMsg").textContent = error.message; }
  });

  ctx.listen($("logoutBtn"), "click", async () => {
    try {
      await post("/api/logout", {}, { signal: ctx.signal }); if (!ctx.active()) return;
      await refreshAuth();
      store.cache.clear(); $("loginToken").value = ""; $("loginMsg").textContent = "已退出工具登录"; render();
    } catch (error) { if (ctx.active()) $("loginMsg").textContent = error.message; }
  });

  ctx.cleanup(() => {
    stopPolling();
    clearTimeout(pairTimer);
    if (pair?.id && ["ready", "waiting", "approved"].includes(pair.state)) {
      void post("/api/pairing/cancel", { id: pair.id }, { keepalive: true }).catch(() => {});
    }
    const input = $("loginToken"); if (input) input.value = "";
  });

  try {
    platform = await ctx.api("/api/platform");
    if (!ctx.active()) return;
    android = !!platform.android;
    windowLoginSupported = !!platform.window_login;
    if (android) {
      $("extensionLogin").hidden = true;
      $("manualLogin").open = false;
    } else if (!windowLoginSupported) {
      $("extensionLogin").open = true;
    } else {
      ctx.api("/api/window-login/status").then(state => {
        if (!ctx.active()) return;
        if (state.phase === "waiting" || state.phase === "verifying") {
          $("loginMsg").textContent = state.message || "等待窗口登录…";
          setWindowBusy(true, state.phase === "verifying" ? "正在验证登录…" : "等待窗口登录…");
          pollTimer = setTimeout(pollWindowStatus, 800);
        }
      }).catch(() => {});
    }
  } catch {
    $("loginMsg").textContent = "无法读取运行环境。";
  }
  if (!ctx.active()) return;
  render();
  if (!android && store.auth.loggedIn) void updatePairing();
}
