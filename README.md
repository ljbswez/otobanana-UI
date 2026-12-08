# OTOBANANA Downloader

一个本地运行的 [OTOBANANA](https://otobanana.com/) 音声作品浏览、试听、管理与下载工具，提供 **本地 Web UI（Windows 可打包单文件 EXE）**、**交互式 CLI**、**Chrome 登录同步扩展**、**局域网二维码配对** 与 **Android 原生 App 外壳**。

> 本项目基于 [wploits/otobanana-downloader](https://github.com/)（GPL-3.0）持续演进，已全面适配 OTOBANANA 新版 Nuxt BFF 接口（`https://otobanana.com/api/*`）与 `HttpOnly` Cookie 会话机制。

## 主要功能

2.4.0 修复了热门推荐翻页游标过期后持续出现 HTTP 410 的问题：发现页及搜索页会自动重新获取第一页并更新分页状态。详见 [修复说明](HOTFIX.md)。

Android 安装包：[Otobanana-Android-2.4.0.apk](releases/android/Otobanana-Android-2.4.0.apk)（原签名覆盖升级，versionCode 15）。手机端支持扫码连接电脑账号及新版登录文件自动导入，详见 [Android 说明](android/README.md)。

Windows 配套版：[OtobananaApp-2.4.0.exe](releases/windows/OtobananaApp-2.4.0.exe)。手机二维码配对必须使用此版本生成二维码。

- **新版原站全量适配**：完整对接 OTOBANANA 新版接口，支持直链 MP3（`fallbackAudioUrl`）流式播放（`Range` 拖动）与断点续传下载，签名链接 403 过期时自动刷新重试。
- **深色暖金界面（零构建纯前端）**：`index.html` + `web/` 原生 ES Module，无需 Node/npm 构建；支持分组导航、响应式手机抽屉菜单与多路音频播放列表（站内切页保持播放不中断）。
- **多维度浏览与检索**：
  - 发现页（趋势 / 最新 / 男性向）
  - **全站作品搜索**：支持「标签」与「作品名称（标题）」双模式切换
  - **屏蔽女性向（男博主）开关**：支持跨页面持久化保存，自动过滤男博主与女性向 / BL 分类作品
  - 关注动态、我的关注（带可收起作者目录与横向懒加载）、我的喜欢、作者主页
- **账号交互与多种便捷登录方式**：
  - **内置独立原生登录窗口**（Windows Edge WebView2 / `pywebview`）：免装浏览器扩展，登录成功后自动读取 `HttpOnly` Cookie 并关闭窗口
  - **Chrome 同步扩展**（[chrome-extension/](chrome-extension/README.md)）：适合需要 Google 快捷登录的场景
  - **手动导入**：支持直接粘贴浏览器 DevTools 右键 **Copy as cURL**、`Cookie` 请求头或 `REFRESH_TOKEN=...`
  - **局域网二维码加密配对**：电脑生成 2 分钟一次性二维码 + 证书固定临时局域网 HTTPS，将登录态安全传输给手机端
  - 支持作品 **喜欢 / 取消喜欢**（卡片与播放列表实时同步）以及作者 **关注 / 取消关注**
- **稳健的下载与断点续传**：
  - 按 `作者名/作品标题.ext` 分类保存，自动清理 Windows 非法字符与保留文件名
  - 256 KB 分块写入 `.part`，支持 `Range` 断点续传与落盘大小校验，同标题不同扩展名自动跳过去重
  - Windows 端口独占绑定（`SO_EXCLUSIVEADDRUSE`），多开实例自动顺延端口
  - 代理自动探测（兼容系统代理 / 环境变量代理，无代理时自动直连）

## 快速开始

### 环境要求

- Python 3.10+
- Windows 10/11（使用内置原生登录窗口需系统自带 Edge WebView2 Runtime）

### 安装依赖

```powershell
pip install -r requirements.txt
```

### 运行方式

```powershell
# 启动本地 Web 服务（默认 http://127.0.0.1:8000，端口占用自动顺延）
python preview.py

# 启动服务并自动打开浏览器（桌面端入口）
python app.py

# 指定自定义下载目录
python preview.py --download-dir "D:\OtobananaDownloads"

# 交互式命令行下载（支持单条作品链接或作者主页链接）
python main.py
```

> 默认下载目录位于相对于项目目录的 `../../AAA_water`（可通过 `--download-dir` 显式指定任意路径）。

## 页面路由一览

| 页面 | 路径 | 说明 |
| --- | --- | --- |
| 发现 | `/discover` | 趋势、最新、男性向分类，支持快速搜索与屏蔽女性向开关 |
| 作品搜索 | `/search` | 全站「标签」/「作品名称」搜索与分页 |
| 关注动态 | `/timeline` | 已关注作者的最新音声投稿（需登录） |
| 我的关注 | `/following` | 关注作者目录、分组横向浏览、屏蔽男博主与取关（需登录） |
| 我的喜欢 | `/likes` | 账号喜欢的音声作品，支持直接取消喜欢（需登录） |
| 作者作品 | `/authors/{id}` | 作者信息、关注/取关、勾选下载与全部下载 |
| 下载管理 | `/downloads` | 查看单曲与批量任务进度、跳过/失败统计及保存目录 |
| 账号设置 | `/settings` | 原生登录窗口、局域网扫码配对、Chrome 扩展同步与手动导入 |

## 打包构建

### Windows 单文件 EXE（PyInstaller）

```powershell
pip install pyinstaller
pyinstaller --noconfirm OtobananaApp.spec
# 输出位于 dist/OtobananaApp.exe
```

打包后的无窗口 EXE 会将运行日志写入 `%LOCALAPPDATA%\OtobananaApp\server.log`（不含任何登录凭证），并在 `%LOCALAPPDATA%\OtobananaApp\chrome-extension` 自动释放同步扩展文件。

### Android APK

详见 [android/README.md](android/README.md)。发布签名请先复制 [android/gradle.properties.example](android/gradle.properties.example) 为 `android/gradle.properties` 并填写自己的 keystore 配置（切勿将真实 keystore 与密码提交到仓库）。

### 公网远程部署（可选）

详见 [deploy/DEPLOY.md](deploy/DEPLOY.md)，支持通过 Cloudflare Tunnel 搭配 Basic Auth 口令与 `--trusted-origin` 保护安全访问。

## 安全与隐私设计

- **凭证本地加密**：Windows 下登录会话使用当前用户 DPAPI 加密保存于 `%LOCALAPPDATA%\OtobananaApp\session.dat`，永不写入日志。
- **Cookie 严格隔离**：登录 Cookie 仅在请求 `https://otobanana.com/api/*` 时按次附加并禁止重定向，绝不转发给媒体 CDN 或第三方域名。
- **本机安全边界**：媒体代理仅允许 `*.otobanana.com` 白名单主机；扩展同步、原生登录窗口与局域网配对均校验本机来源、Origin 与一次性短期令牌。

## 离线测试

所有自动化测试均完全离线（不发起真实 OTOBANANA 网络请求）：

```powershell
# Python 单元测试（85 项）
python -m unittest test_auth_bridge test_downloads test_tag_search test_web_routes test_android_oauth test_android_runtime test_v3_adapter

# 前端状态单元测试（需 Node.js）
node --experimental-vm-modules --test --test-isolation=none tests/likes_state.mjs tests/search_modes.mjs
node --experimental-vm-modules --test --test-isolation=none tests/pagination.test.mjs tests/feed_pagination.test.mjs
node --test tests/following_data.test.mjs tests/tags.test.mjs
```

## 开源协议

本项目遵循 [GNU General Public License v3.0 (GPL-3.0)](LICENSE) 协议开源。原项目作者为 `wploits`。请合理合法使用本工具，尊重创作者版权与平台条款。
