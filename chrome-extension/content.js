"use strict";

// Credentials travel only between isolated extension contexts and the local server.
window.addEventListener("message", async event => {
  if (event.source !== window || event.origin !== location.origin) return;
  const message = event.data;
  if (!message || message.source !== "otobanana-web" || message.type !== "sync") return;
  if (typeof message.challenge !== "string" || typeof message.requestId !== "string") return;
  window.postMessage({
    source: "otobanana-extension", type: "sync-started", requestId: message.requestId
  }, location.origin);
  let result;
  try {
    const credentials = await chrome.runtime.sendMessage({
      type: "sync",
      challenge: message.challenge,
      userId: typeof message.userId === "string" ? message.userId : ""
    });
    if (credentials?.ok === false) throw new Error(credentials.error || "读取登录状态失败");
    if (credentials?.challenge !== message.challenge || (!credentials.access_token && !credentials.refresh_token)) {
      throw new Error("扩展返回的登录状态无效，请刷新页面后重试");
    }
    let response;
    try {
      response = await fetch("/api/bridge-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(credentials)
      });
    } catch (error) {
      throw new Error("无法连接本地工具服务，请确认工具仍在运行，然后刷新页面重试");
    }
    result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || "同步失败");
  } catch (error) {
    result = { ok: false, error: error.message || "扩展通信失败，请刷新页面后重试" };
  }
  window.postMessage({
    source: "otobanana-extension",
    type: "sync-result",
    requestId: message.requestId,
    ok: !!result?.ok,
    userId: result?.user_id || "",
    error: result?.error || ""
  }, location.origin);
});
