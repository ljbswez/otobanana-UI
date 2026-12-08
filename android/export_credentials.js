// Run in DevTools on https://otobanana.com. Prefer the desktop app's QR pairing.
(() => {
  if (location.origin !== "https://otobanana.com") {
    alert("请在已登录的 OTOBANANA 官网运行，或使用电脑工具的扫码配对。");
    return;
  }
  // The new site's HttpOnly cookies cannot be read through document.cookie.
  const contents = prompt("新版官网登录 Cookie 为 HttpOnly。推荐在电脑工具登录后扫码。\n如需文件导入，请从开发者工具 Network 中复制官网请求的 Cookie 请求头或 Copy as cURL，并粘贴到此处：");
  if (!contents) return;
  if (new TextEncoder().encode(contents).length > 16384 || !/(?:^|[;\s,'"`])(?:access_token|refresh_token)=/i.test(contents)) {
    alert("未找到新版登录 Cookie，未创建文件。请改用扫码配对。");
    return;
  }
  const fileUrl = URL.createObjectURL(new Blob([contents], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = fileUrl;
  link.download = "otobanana-login.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(fileUrl), 1000);
  alert("已生成登录文件。请通过 USB 传到手机导入，完成后删除临时文件。");
})();
