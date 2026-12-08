# Android 独立应用

APK 内置 Python 3.10、requests、本地 HTTP 服务和完整网页界面。浏览、播放与下载都在手机上执行，不需要电脑服务或公网隧道。支持 Android 7.0/API 24 以上的 **64 位 ARM 手机**，另包含 x86_64 模拟器运行库；访问原站仍需网络。

## 安装与使用

当前发布版：**2.4.0 / versionCode 15**，包含推荐分页 HTTP 410 自动恢复及新版 Cookie 会话登录。
下载 [签名 APK](../releases/android/Otobanana-Android-2.4.0.apk)，可覆盖安装原签名的 2.3.1（versionCode 13）及更早版本。

1. 将项目 `dist/Otobanana-Android.apk`（签名 release 包副本）或 `app-release.apk` 传到手机，允许对应文件管理器安装应用，然后安装。升级使用原有签名；不要为解决签名问题直接卸载，卸载会删除应用内下载和登录状态。
2. 首次启动允许通知，便于查看本地下载服务。界面连接手机自己的 `127.0.0.1`，不会要求填写电脑地址。
3. 在“账号设置”选择“扫描电脑二维码”，或选择新版登录凭证文件自动验证导入。手机登录成功后可独立使用。
4. 按作品逐个下载，保存结构为 `AAA_water/作者名/作品标题.ext`。下载继续使用文件锁、目录去重、`.part` 续传和真实文件校验。
5. 点击应用顶部菜单的“导出已下载作品”，选择手机文件夹。应用按作者复制已经完成的文件，重新读取并比对 SHA-256；相同内容跳过，同名不同内容添加摘要后缀，不覆盖已有作品。导出失败保留原文件，可重试。`.part` 不导出。

## 扫码连接电脑账号

1. 电脑运行 2.4.0 工具，在账号设置完成官网登录。
2. 手机与电脑连接同一局域网，电脑生成登录二维码。
3. 手机账号设置点击扫码，首次允许相机权限，扫描电脑二维码。
4. 核对双方显示的六位配对码，在电脑点击确认。手机自动验证并加密保存新版 Cookie 会话。

二维码有效期两分钟且只能使用一次；传输使用临时 HTTPS 及二维码固定的证书。
可随时取消，取消后的验证结果不会替换原账号。电脑旧版 2.3.1 的登录格式已失效，应先更新到新版。

## 从电脑浏览器导入文件

新版原站使用 HttpOnly Cookie，`document.cookie` 及旧版导出脚本无法自动读取。优先使用扫码；需要文件导入时：

1. 在电脑 Chrome 或 Edge 登录 OTOBANANA，打开 `https://otobanana.com` 页面。
2. 开发者工具 Network 中找到已登录的官网 `/api/*` 请求，将 Cookie 请求头或 Copy as cURL 内容保存为 TXT。也可运行 `android/export_credentials.js`，按提示粘贴请求内容并下载文件。
3. 通过 USB 将文件复制到手机的 Download 文件夹。
4. App 账号设置点“选择凭证文件”，选中 TXT 后自动验证导入。支持新版 `access_token` / `refresh_token` / `device_id`、Cookie 请求头和 cURL。App 使用 Android Keystore 加密保存，凭证不会注入网页输入框。
5. 确认登录成功后，删除电脑和手机上的临时 TXT。凭证等同密码，不要通过聊天、邮件或网盘传输。

重新登录后若续期失败，重新扫码或导入新版文件。旧版 `otobanana_refresh_token` / `CODE_VERIFIER` 文件无法用于新版官网。

浏览器已有原站登录会话时，可能无需再次输入密码就请求打开 OTOBANANA；这本身不代表失败。只有校验回调、兑换令牌并保存成功才会显示已登录。没有授权码的提前回调不会消耗待完成登录；账号设置会显示具体失败阶段及 HTTP 状态，诊断记录不包含授权码、令牌或原始异常内容。

2.1.2 将授权请求的客户端、回调地址和 PKCE 摘要绑定到加密的待完成记录，兑换前检查一致性；授权码遇到网络异常时不会自动重发。兑换失败会显示经过白名单筛选的标准错误类型，如 `invalid_grant` 或 `invalid_client`，不会显示认证服务器的原始描述。`invalid_grant` 不能单独证明原因：授权码过期、已被兑换或原站网页抢先处理回调均需继续区分；使用原站网页回调的兼容性问题仍需要实机验证，不能仅凭离线测试认定登录完成。

## 文件与后台行为

默认下载目录为应用专属外部目录：

```text
Android/data/com.otobanana.app/files/AAA_water/
```

外部目录不可用时使用应用内部目录。Android 可能限制文件管理器直接访问，所以使用应用的导出入口。**卸载应用会删除应用专属文件；需要长期保留的作品请先导出。** 导出目录中的既有文件用于导出去重；下载前去重仍以应用内音频库为准。

服务通过前台通知运行，切换页面、锁屏或返回桌面不会主动停止下载。系统省电策略、强行停止、重启或服务时限仍可能中断。任务列表保存在内存中，进程结束后不会自动重建队列；重新提交下载会跳过完整文件并尝试续传 `.part`。本版不保证后台播放持续运行。

## 构建

需要 JDK 17、Gradle 8.5、Python 3.10（Windows `py -3.10`）及 Android SDK 34/build-tools 34.0.0。首次构建需要网络下载 Chaquopy 和 Python 依赖，无需安装 NDK。

```powershell
$env:JAVA_HOME = 'C:\Program Files\Eclipse Adoptium\jdk-17.0.20.8-hotspot'
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
& 'F:\gradle\gradle-8.5\bin\gradle.bat' -p android assembleDebug assembleRelease
```

产物：`android/app/build/outputs/apk/debug/app-debug.apk` 和 `release/app-release.apk`。release 使用 `android/gradle.properties` 与 `android/keystore/` 中的现有签名配置；请妥善备份，勿提交密码或密钥。debug 与 release 签名不同，不能相互覆盖安装。

构建任务仅复制 `main.py`、`preview.py`、`credential_store.py`、`android_runtime.py`、`android_oauth.py` 及 `index.html`、`web/`，不会打包电脑凭证或下载目录。修改页面或 Python 后必须重新构建 APK。

## 安全与验证

Python 仅绑定回环地址，每次服务启动生成随机 HttpOnly 会话 Cookie；所有页面和 API 均需认证，Chrome 登录桥在 Android 禁用。明文网络仅允许回环域名，原站链接交给系统浏览器。凭证使用 Android Keystore AES-GCM 加密，禁止系统备份。

```powershell
python -m unittest test_android_oauth test_android_runtime test_downloads test_auth_bridge test_web_routes test_tag_search
adb devices -l
adb install -r android/app/build/outputs/apk/release/app-release.apk
```

实机检查：首次启动与重启、手动登录、作品播放、单曲和批量下载、重复文件跳过、锁屏后任务状态、选择文件夹导出及导出失败重试。离线 Python 测试不替代设备上的 Keystore、WebView 和文件授权测试。

### 回调路由验证（开发）

```powershell
.\tests\android_callback_routes.ps1 -Adb F:\adb_tools\adb.exe -DeviceId <设备序列号>
```

脚本只查询 Android Intent 解析，不打开网页或发起授权。覆盖 App 回调参数顺序、取消授权、原站回调、普通网页、错误域名和路径。Manifest 使用 API 19 起的 SSP 模式匹配授权标识；`port=0` 是阻止 authority 兜底匹配的保留值，不是实际网络端口。修改规则后必须运行设备路由验证，避免误接管原站登录。
