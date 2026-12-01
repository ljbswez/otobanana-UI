# 公网部署指南(随时随地访问)

让手机 / 异地电脑通过 HTTPS 访问本工具的完整方案。本地 `python preview.py` 只监听
`127.0.0.1`,手机无法访问;公网部署后任意设备输入网址即可使用(含安卓 APK 的 WebView 壳)。

> 安全提示:公网暴露后,**必须设置访问口令**(`--password`),否则任何人可用你的 token 下载作品。
> 登录凭证与访问口令分离:口令只保护本服务,凭证仍只存在服务端。Windows 本机版加密保存于 `%LOCALAPPDATA%\OtobananaApp\session.dat`;Linux 服务端仍使用 `otobanana_token.json`。Chrome 扩展同步仅用于本机页面,公网/Android 请使用登录面板中的手动导入。

---

## 方式 A:Cloudflare Tunnel(推荐,免费,无需买服务器)

Cloudflare 官方内网穿透,自带 HTTPS 证书,无固定 IP 也能用,域名免费。

### 一键脚本

```powershell
.\deploy\run_public.ps1 -Password 你的访问口令
# 可选:-Port 8000 -DownloadDir "D:\Otobanana"
```

脚本会:
1. 首次自动下载 `cloudflared.exe`(约 50MB,来自 GitHub)
2. 启动 quick tunnel,得到 `https://随机名.trycloudflare.com`
3. 以该域名为 trusted-origin 启动服务(`0.0.0.0` + Basic Auth)

运行后手机浏览器打开打印出的 `https://...trycloudflare.com`,弹出登录框:
用户名任意,密码填你设置的访问口令,即可像本地一样浏览 / 登录 / 下载。

### 手动步骤(不想用脚本时)

```powershell
# 1. 下载 cloudflared:https://github.com/cloudflare/cloudflared/releases
# 2. 起隧道(先不用管后端,域名照样分配)
.\cloudflared.exe tunnel --url http://127.0.0.1:8000
# 3. 看到 https://xxxx.trycloudflare.com 后,另开窗口启动服务:
python preview.py --host 0.0.0.0 --port 8000 --password 口令 --trusted-origin xxxx.trycloudflare.com
```

### 说明

- quick tunnel 的 `trycloudflare.com` 域名每次启动都会变;需要固定域名请用 Cloudflare
  Zero Trust 创建 named tunnel 并绑定自己的域名(教程见 Cloudflare 文档),再把该域名传给
  `--trusted-origin`。
- 电脑需要保持开机、脚本窗口不要关。

---

## 方式 B:云服务器 + nginx + HTTPS(有服务器时)

适合长期稳定使用,域名固定、性能更好。

```bash
# 服务器上(Linux),先装 Python3 + requests
pip install requests

# 1. 把项目上传到服务器,启动服务(绑定本机即可,由 nginx 反代)
python preview.py --host 127.0.0.1 --port 8000 --password 口令 \
    --trusted-origin 你的域名 --download-dir /srv/otobanana/downloads

# 2. nginx 反代 + HTTPS(certbot 自动证书)
# /etc/nginx/sites-available/otobanana:
#   server {
#       server_name 你的域名;
#       location / {
#           proxy_pass http://127.0.0.1:8000;
#           proxy_set_header Host $host;
#           proxy_set_header X-Forwarded-For $remote_addr;
#       }
#   }
sudo certbot --nginx -d 你的域名
```

`--trusted-origin` 传你的域名(不带 https:// 前缀),浏览器 Origin 校验才会放行。

---

## 服务端参数速查

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址;公网部署用 `0.0.0.0` |
| `--port` | `8000` | 监听端口(被占用自动顺延) |
| `--password` | 空 | Basic Auth 访问口令;**公网部署必填** |
| `--trusted-origin` | 空 | 额外信任的浏览器 Origin 域名(可多次);公网隧道/域名必须加,否则浏览器请求被 403 |
| `--download-dir` | 见下 | 下载保存目录;默认相对于项目目录的 `../../AAA_water`;exe 支持放在项目目录或其 `dist/` 中 |

## 注意事项

1. **口令别设太弱**;Basic Auth 走 HTTPS 传输,明文口令在 TLS 隧道内是安全的。
2. `--trusted-origin` 只放行该域名的浏览器请求,防跨站;非浏览器请求(脚本)不受 Origin 限制,
   但受 Basic Auth 保护。
3. 公网服务的下载文件存在服务端 `--download-dir`;手机下载走浏览器,保存在手机系统 Downloads。
4. 云服务器部署建议再用 systemd 托管服务,崩溃自动重启(教程略,可自行搜索 "systemd service")。
