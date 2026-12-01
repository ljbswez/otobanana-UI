export function requestExtensionSync(challenge, userId, signal) {
  return new Promise((resolve, reject) => {
    const requestId = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()));
    let acknowledged = false;
    const ackTimer = setTimeout(() => finish(new Error("未检测到 Chrome 扩展，请先在 chrome://extensions 加载扩展")), 2000);
    const resultTimer = setTimeout(() => finish(new Error("同步超时，请重试")), 45000);
    function finish(error, data) {
      clearTimeout(ackTimer);
      clearTimeout(resultTimer);
      window.removeEventListener("message", onMessage);
      signal?.removeEventListener("abort", onAbort);
      if (error) reject(error); else resolve(data);
    }
    function onMessage(event) {
      const data = event.data;
      if (event.source !== window || event.origin !== location.origin ||
          data?.source !== "otobanana-extension" || data.requestId !== requestId) return;
      if (data.type === "sync-started") {
        acknowledged = true;
        clearTimeout(ackTimer);
      } else if (data.type === "sync-result") {
        if (!acknowledged) clearTimeout(ackTimer);
        finish(data.ok ? null : new Error(data.error || "同步失败"), data);
      }
    }
    function onAbort() { finish(new DOMException("页面已离开", "AbortError")); }
    if (signal?.aborted) { onAbort(); return; }
    signal?.addEventListener("abort", onAbort, { once: true });
    window.addEventListener("message", onMessage);
    window.postMessage({ source: "otobanana-web", type: "sync", requestId, challenge, userId }, location.origin);
  });
}


