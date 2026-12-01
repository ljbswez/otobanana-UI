// Run only in the browser console on https://otobanana.com after signing in.
(() => {
  const cookies = {};
  document.cookie.split(";").forEach((part) => {
    const separator = part.indexOf("=");
    if (separator < 0) return;
    const name = part.slice(0, separator).trim();
    const value = part.slice(separator + 1);
    cookies[name] = decodeURIComponent(value);
  });

  const refreshToken = cookies.otobanana_refresh_token || "";
  const codeVerifier = cookies.otobanana_code_verifier || "";
  if (!refreshToken || !codeVerifier) {
    alert("未找到完整登录凭证。请确认已在此浏览器登录 OTOBANANA 后重试。");
    return;
  }

  const contents = `REFRESH_TOKEN=${refreshToken}\nCODE_VERIFIER=${codeVerifier}\n`;
  const fileUrl = URL.createObjectURL(new Blob([contents], { type: "text/plain" }));
  const link = document.createElement("a");
  link.href = fileUrl;
  link.download = "otobanana-login.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(fileUrl), 1000);
  alert("已下载凭证文件。请通过 USB 传到手机并导入，之后删除临时文件。");
})();
