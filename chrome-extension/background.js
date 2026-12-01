"use strict";

function chooseCookie(cookies, name) {
  const candidates = cookies.filter(cookie => cookie.name === name &&
    (cookie.domain === "otobanana.com" || cookie.domain === ".otobanana.com"));
  candidates.sort((a, b) => (b.path === "/") - (a.path === "/"));
  return candidates[0]?.value || "";
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.type !== "sync") return;
  (async () => {
    const page = new URL(sender.url || "");
    if (page.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(page.hostname)) {
      throw new Error("请在本机下载工具页面操作");
    }
    if (typeof message.challenge !== "string" || message.challenge.length < 32) {
      throw new Error("同步请求无效，请重试");
    }
    const cookies = await chrome.cookies.getAll({ domain: "otobanana.com" });
    const accessToken = chooseCookie(cookies, "access_token");
    const refreshToken = chooseCookie(cookies, "refresh_token");
    const deviceId = chooseCookie(cookies, "device_id");
    if (!accessToken && !refreshToken) {
      throw new Error("未找到 OTOBANANA 登录状态，请先在原站完成登录");
    }
    // The content script submits this from the tool page's origin. Chrome can block
    // loopback fetches made by an extension service worker before they reach the server.
    return {
      challenge: message.challenge,
      access_token: accessToken,
      refresh_token: refreshToken,
      device_id: deviceId,
      user_id: message.userId || ""
    };
  })().then(sendResponse).catch(error => {
    sendResponse({ ok: false, error: error.message || "同步失败" });
  });
  return true;
});
