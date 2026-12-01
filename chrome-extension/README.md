# Chrome 登录同步扩展

1. 在 Chrome 打开 `chrome://extensions`，启用“开发者模式”。
2. 点击“加载已解压的扩展程序”。源码运行时选择本目录 `chrome-extension/`；exe 版选择 `%LOCALAPPDATA%\OtobananaApp\chrome-extension`，启动 exe 后会自动生成。
3. 在普通 Chrome 标签页登录 [OTOBANANA](https://otobanana.com/general/auth/signin)，然后返回本地下载工具的“账号设置”页面，点击“同步 Chrome 登录”。

更新扩展文件后，在 `chrome://extensions` 点击该扩展的“重新加载”，再刷新工具页面。若提示“无法连接本地工具服务”，请先确认本地工具仍在运行，并使用当前工具打开的 `127.0.0.1` 页面。

扩展仅有 OTOBANANA 网站与本机 `127.0.0.1`/`localhost` 的权限。它只发送 OTOBANANA 的 refresh token 和 code verifier 到本机服务，不读取 Google Cookie，也不会把凭证交给网页脚本。同步成功后，后端在当前 Windows 用户的本地应用数据目录加密保存会话；关闭 Chrome 后仍可继续使用工具。原站会话失效时重新登录并同步即可。

此扩展只适用于本机页面。通过公网隧道或 Android WebView 访问时，可在账号设置的“手动导入”中使用原有流程。
