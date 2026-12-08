# -*- coding: utf-8 -*-
"""OTOBANANA 预览 UI —— 本地 Web 服务

用法:python preview.py
然后浏览器打开 http://127.0.0.1:8000

说明:
- 列表数据、音频流、封面图全部经由本服务转发(走已有脚本的代理逻辑),
  浏览器无需直连外网,Clash 开不开都能自适应。
- 下载复用 main.py 的断点续传逻辑,默认保存到相对项目目录的 ../../AAA_water,
  按作者名分类。
"""
import base64
import importlib.util
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
import requests

# 复用已有下载脚本的代理探测 / 下载逻辑
# 文件名可能因环境而异(main.py / だうんろだ.py),自适应查找含 download_cast 的模块
def _resource_dir():
    """返回资源目录:PyInstaller 打包态用 _MEIPASS 临时解包目录,否则用脚本目录。

    --add-data 打入的 index.html / main.py 在打包态位于 _MEIPASS 下。
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


_HERE = _resource_dir()

# 只公开明确列出的前端资源,不将项目目录作为静态文件服务器。
_WEB_FILES = {
    "app.js", "core.js", "cards.js", "feed.js", "likes.js", "player.js", "player.html", "pagination.js",
    "tasks.js", "extension-sync.js", "following-data.js", "tags.js", "styles.css", "layout.css",
    "pages/feed.html", "pages/author.html", "pages/following.html",
    "pages/downloads.html", "pages/settings.html", "pages/discover.js",
    "pages/timeline.js", "pages/likes.js", "pages/author.js",
    "pages/following.js", "pages/downloads.js", "pages/settings.js", "pages/search.js", "pages/search.html",
}
_PAGE_PATHS = {"/", "/discover", "/timeline", "/following", "/likes", "/downloads", "/settings", "/search"}


def _is_page_path(path):
    return path in _PAGE_PATHS or re.fullmatch(r"/authors/[A-Za-z0-9_-]+", path) is not None


def _load_download_module():
    import importlib.util as _ilu

    # 优先静态 import:PyInstaller 会把 main.py 编译进程序,其内部 import
    # requests / concurrent.futures 等走正常打包路径。frozen 环境下改用
    # spec_from_file_location 动态加载会因 PyInstaller 对纯 Python 标准库包
    # (concurrent)的特殊处理而抛 ModuleNotFoundError。
    try:
        import main as _static_dl
        return _static_dl
    except Exception:
        pass

    def try_load(path):
        try:
            spec = _ilu.spec_from_file_location("dl", path)
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod if hasattr(mod, "download_cast") else None
        except Exception:
            return None

    for name in ("main.py", "だうんろだ.py", "otobanana_downloader.py"):
        path = os.path.join(_HERE, name)
        if os.path.isfile(path):
            mod = try_load(path)
            if mod:
                return mod
    # 兜底:扫描同目录所有 .py
    for f in sorted(os.listdir(_HERE)):
        if not f.endswith(".py") or f in ("preview.py",):
            continue
        mod = try_load(os.path.join(_HERE, f))
        if mod:
            return mod
    raise RuntimeError("找不到下载模块(main.py / だうんろだ.py)")


dl = _load_download_module()
import credential_store

PORT = 8000
SERVER_READY = threading.Event()


class AppHTTPServer(ThreadingHTTPServer):
    """Windows 下启用 SO_EXCLUSIVEADDRUSE，防止多个 exe 实例复用同一端口。"""
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _create_server(host, port):
    for offset in range(50):
        try:
            return AppHTTPServer((host, port + offset), Handler)
        except OSError:
            continue
    raise RuntimeError(f"端口 {port}-{port + 49} 全部被占用,无法启动")

# ---- 公网部署配置(由 main() 的命令行参数设置) ----
_PASSWORD = ""            # Basic Auth 口令;为空则不做认证(仅限本机使用)
_LOCAL_SESSION_SECRET = ""  # Embedded app: native WebView-only session cookie.
_TRUSTED_ORIGINS = set()  # 额外信任的浏览器 Origin 域名(公网隧道域名);127.0.0.1/localhost 始终放行
API_BASE = "https://otobanana.com"

# tab -> (BFF API 路径, 固定查询参数, 是否强制成人标记)
ENDPOINTS = {
    "trend": ("/api/voiceposts", {"sort": "recommended"}, False),
    "new": ("/api/voiceposts", {"sort": "new"}, False),
    "for_men": ("/api/voiceposts", {"category": "for_men", "sort": "recommended"}, True),
    "timeline": ("/api/timeline", {"scope": "followers"}, False),          # 关注动态(需登录)
    "likes": ("/api/me/liked-posts", {"postType": "voice"}, False),        # 我的喜欢(需登录)
}

# ---- 登录态(OTOBANANA 新版 Nuxt BFF Cookie 会话) ----
# 新版官网在 otobanana.com 域名下使用 access_token / refresh_token HttpOnly Cookie。
# 保留 _AWS_CLIENT_ID / _AUTH_TOKEN_URL 供 android_oauth 模块兼容引用。
_AWS_CLIENT_ID = "60l60r8dj9k48rjbi41e602bd1"
_AUTH_TOKEN_URL = "https://auth.prod.otobanana.com/oauth2/token"
_SESSION_AUTH_VERSION = 3
_AUTH_COOKIE_NAMES = ("access_token", "refresh_token", "device_id")

_credential = {
    "auth_version": _SESSION_AUTH_VERSION,
    "refresh_token": "",
    "code_verifier": "",
    "access_token": "",
    "access_expires_at": 0,
    "device_id": "",
    "user_id": "",
}
_session_expired = False
_auth_epoch = 0


_credential_file = credential_store.credential_path(_HERE)
_auth_lock = threading.RLock()  # RLock:_ensure_access_token 内会嵌套 _apply_auth
_bridge_challenges = {}
_bridge_lock = threading.Lock()


class AuthRequiredError(Exception):
    """需要登录(或凭证失效)时抛出,接口返回 401。"""


def _sanitize_cookie_value(value):
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if not cleaned or any(ord(c) < 32 or c in ";\r\n" for c in cleaned):
        return ""
    return cleaned


def _has_v3_session():
    with _auth_lock:
        return (
            _credential.get("auth_version") == _SESSION_AUTH_VERSION
            and bool(_credential.get("access_token") or _credential.get("refresh_token"))
            and not _session_expired
        )


def _apply_auth():
    """新版 Cookie 会话仅通过 _bff_request 按次附加,确保全局会话绝不携带登录态。"""
    with _auth_lock:
        if hasattr(dl.SESSION, "headers"):
            dl.SESSION.headers.pop("authorization", None)
        if hasattr(dl.SESSION, "cookies"):
            try:
                dl.SESSION.cookies.clear()
            except Exception:
                pass


def _build_cookie_header(access_token="", refresh_token="", device_id=""):
    parts = []
    for name, value in (
        ("access_token", access_token),
        ("refresh_token", refresh_token),
        ("device_id", device_id),
    ):
        cleaned = _sanitize_cookie_value(value)
        if cleaned:
            parts.append(f"{name}={cleaned}")
    return "; ".join(parts)


def _current_cookie_header():
    with _auth_lock:
        if _credential.get("auth_version") != _SESSION_AUTH_VERSION:
            return ""
        return _build_cookie_header(
            _credential.get("access_token") or "",
            _credential.get("refresh_token") or "",
            _credential.get("device_id") or "",
        )


def _extract_response_cookies(response):
    """从上游响应的 Set-Cookie 中提取更新后的登录 Cookie(忽略清空指令)。"""
    found = {}
    raw_headers = []
    raw = getattr(response, "raw", None)
    raw_hdrs = getattr(raw, "headers", None)
    if raw_hdrs is not None and hasattr(raw_hdrs, "getlist"):
        try:
            raw_headers.extend(raw_hdrs.getlist("Set-Cookie"))
        except Exception:
            pass
    if not raw_headers:
        hdrs = getattr(response, "headers", None)
        if hdrs is not None and hasattr(hdrs, "get"):
            sc = hdrs.get("Set-Cookie")
            if isinstance(sc, str) and sc:
                raw_headers.append(sc)
    for line in raw_headers:
        jar = SimpleCookie()
        try:
            jar.load(line)
        except Exception:
            continue
        for name in _AUTH_COOKIE_NAMES:
            if name in jar:
                morsel = jar[name]
                val = _sanitize_cookie_value(morsel.value)
                max_age = str(morsel.get("max-age") or "").strip()
                if val and max_age != "0":
                    found[name] = val
    resp_cookies = getattr(response, "cookies", None)
    if resp_cookies is not None and hasattr(resp_cookies, "get"):
        for name in _AUTH_COOKIE_NAMES:
            if name not in found:
                try:
                    val = _sanitize_cookie_value(resp_cookies.get(name) or "")
                except Exception:
                    val = ""
                if val:
                    found[name] = val
    return found


def _persist_refreshed_cookies(updated):
    """当 BFF 自动通过 Set-Cookie 续期 access_token/refresh_token 时落盘保存。"""
    if not updated:
        return
    changed = False
    with _auth_lock:
        if _credential.get("auth_version") != _SESSION_AUTH_VERSION:
            return
        for name in _AUTH_COOKIE_NAMES:
            val = updated.get(name)
            if val and _credential.get(name) != val:
                _credential[name] = val
                changed = True
        if changed:
            _save_credential()


def _bff_request(method, path, *, params=None, json_body=None, extra_headers=None,
                 cookie_header=None, persist_cookies=True):
    """向 OTOBANANA 新版 BFF 发起请求:仅对固定站内路径附加 Cookie,禁止重定向。"""
    headers = dict(dl.HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    ck = _current_cookie_header() if cookie_header is None else cookie_header
    if ck:
        headers["Cookie"] = ck
    url = API_BASE + path
    try:
        if method.upper() == "GET" and json_body is None:
            response = dl.SESSION.get(
                url, params=params, headers=headers,
                timeout=dl.TIMEOUT, allow_redirects=False,
            )
        else:
            response = dl.SESSION.request(
                method.upper(), url, params=params, json=json_body, headers=headers,
                timeout=dl.TIMEOUT, allow_redirects=False,
            )
    finally:
        # 防止 requests.Session 自动缓存 Set-Cookie 并泄漏到其他域名请求
        if hasattr(dl.SESSION, "cookies"):
            try:
                dl.SESSION.cookies.clear()
            except Exception:
                pass
    if persist_cookies:
        _persist_refreshed_cookies(_extract_response_cookies(response))
    return response


def _exchange_access_token(refresh_token, code_verifier):
    """用 refresh token 换 access token,返回 (access_token, expires_in, new_refresh_token)。"""
    data = {
        "grant_type": "refresh_token",
        "client_id": _AWS_CLIENT_ID,
        "refresh_token": refresh_token,
        "code_verifier": code_verifier or "",
    }
    j = _request_oauth_token(data)
    return j.get("access_token"), j.get("expires_in"), j.get("refresh_token")


class OAuthTokenError(requests.exceptions.HTTPError):
    """A token failure whose text is safe to display or log."""
    def __init__(self, response):
        self.oauth_error = ""
        self.oauth_reason = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                candidate = body.get("error")
                if candidate in {"invalid_request", "invalid_client", "invalid_grant", "unauthorized_client",
                                  "unsupported_grant_type", "invalid_scope", "server_error", "temporarily_unavailable"}:
                    self.oauth_error = candidate
                # The provider's free-form description must never leave this scope.
                description = body.get("error_description")
                if isinstance(description, str):
                    lowered = description.lower()
                    if "invalid_redirect" in lowered:
                        self.oauth_reason = "redirect_mismatch"
                    elif "code_verifier" in lowered or "code verifier" in lowered or "pkce" in lowered:
                        self.oauth_reason = "pkce_rejected"
        except (TypeError, ValueError):
            pass
        text = "Cognito token request rejected (HTTP " + str(response.status_code)
        if self.oauth_error:
            text += " / " + self.oauth_error
        super().__init__(text + ")", response=response)


def _request_oauth_token(data):
    """Cognito grants use an isolated session, with no API authorization header."""
    # Keep authentication separate from the API session so an existing access
    # token is never sent to Cognito. Prefer direct access; some local proxies
    # accept connections but fail TLS or alter the token endpoint's response.
    with requests.Session() as auth_session:
        auth_session.trust_env = False
        try:
            resp = auth_session.post(_AUTH_TOKEN_URL, data=data, headers=dl.HEADERS,
                                     timeout=dl.TIMEOUT, allow_redirects=False)
        except requests.exceptions.RequestException:
            # A code might already have been consumed if the response was lost.
            # Never automatically submit a one-time authorization code twice.
            if data.get("grant_type") == "authorization_code":
                raise
            if not dl.SESSION.proxies:
                raise
            print("[auth] 直连认证服务失败，尝试代理")
            auth_session.proxies.update(dl.SESSION.proxies)
            resp = auth_session.post(_AUTH_TOKEN_URL, data=data, headers=dl.HEADERS,
                                     timeout=dl.TIMEOUT, allow_redirects=False)
    if resp.status_code >= 400:
        raise OAuthTokenError(resp)
    if resp.status_code != 200:
        raise AuthRequiredError("认证服务器返回了异常响应")
    return resp.json()


def _ensure_access_token():
    """检查当前是否持有新版 BFF 登录态(续期由原站 BFF 通过 Set-Cookie 自动完成)。"""
    return _has_v3_session()


def _save_credential():
    try:
        keys = ("auth_version", "refresh_token", "code_verifier",
                "access_token", "access_expires_at", "device_id", "user_id")
        credential_store.save(_credential_file, {k: _credential.get(k, "") for k in keys})
        return True
    except Exception as e:
        print(f"[auth] 保存凭证失败: {type(e).__name__}")
        return False


def _load_credential():
    global _session_expired
    candidates = [_credential_file] + credential_store.legacy_paths(_HERE)
    for path in dict.fromkeys(candidates):
        if not os.path.isfile(path):
            continue
        try:
            if path == _credential_file:
                saved = credential_store.load(path)
            else:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)
            version = saved.get("auth_version")
            if saved.get("refresh_token") or saved.get("access_token"):
                with _auth_lock:
                    _credential["auth_version"] = version if version == _SESSION_AUTH_VERSION else 2
                    _credential["refresh_token"] = saved.get("refresh_token") or ""
                    _credential["code_verifier"] = saved.get("code_verifier") or ""
                    _credential["access_token"] = saved.get("access_token") or ""
                    _credential["access_expires_at"] = saved.get("access_expires_at") or 0
                    _credential["device_id"] = saved.get("device_id") or ""
                    _credential["user_id"] = saved.get("user_id") or ""
                    _session_expired = (_credential["auth_version"] != _SESSION_AUTH_VERSION)
                if _session_expired:
                    print("[auth] 检测到旧版 OTOBANANA 凭证，需要重新同步登录")
                else:
                    print("[auth] 已加载本地登录凭证")
            else:
                old = (saved.get("credential") or saved.get("token")
                       or saved.get("header_value") or "")
                if old:
                    with _auth_lock:
                        _credential["auth_version"] = 2
                        _credential["access_token"] = old
                        _credential["user_id"] = saved.get("user_id") or ""
                        _session_expired = True
                    print("[auth] 检测到旧格式登录凭证，需要重新同步登录")
            if path != _credential_file and (_credential["refresh_token"] or _credential["access_token"]):
                if _save_credential():
                    os.remove(path)
            break
        except Exception:
            print("[auth] 无法读取本地登录凭证")
    _apply_auth()


def _verify_session_cookies(access_token="", refresh_token="", device_id=""):
    """用隔离会话向 /api/auth/me 校验新版 Cookie 会话，返回 (user_id, refreshed_cookies)。"""
    cookie_header = _build_cookie_header(access_token, refresh_token, device_id)
    if not cookie_header:
        raise AuthRequiredError("未找到有效的 OTOBANANA 登录 Cookie")
    headers = {**dl.HEADERS, "Cookie": cookie_header}
    with requests.Session() as auth_session:
        auth_session.trust_env = False
        if getattr(dl.SESSION, "proxies", None):
            auth_session.proxies.update(dl.SESSION.proxies)
        resp = auth_session.get(
            f"{API_BASE}/api/auth/me", headers=headers,
            timeout=dl.TIMEOUT, allow_redirects=False,
        )
    if resp.status_code in (204, 401, 403):
        raise AuthRequiredError("OTOBANANA 登录状态无效或已过期，请在原站重新登录后再同步")
    if resp.status_code != 200:
        if resp.status_code >= 400:
            resp.raise_for_status()
        raise AuthRequiredError("OTOBANANA 认证服务返回了异常响应")
    try:
        me = resp.json()
    except ValueError as e:
        raise AuthRequiredError("OTOBANANA 返回的用户资料无效") from e
    if not isinstance(me, dict) or not me.get("id"):
        raise AuthRequiredError("OTOBANANA 登录状态无效或已过期，请在原站重新登录后再同步")
    return str(me["id"]).strip(), _extract_response_cookies(resp)


def _accept_session_cookies(access_token="", refresh_token="", device_id="", user_id="", expected_epoch=None):
    """先验证新版 Cookie 会话，再原子替换现有登录态，失败时保留旧会话。"""
    global _session_expired
    access_token = _sanitize_cookie_value(access_token)
    refresh_token = _sanitize_cookie_value(refresh_token)
    device_id = _sanitize_cookie_value(device_id)
    if not (access_token or refresh_token):
        raise AuthRequiredError("未找到有效的 OTOBANANA 登录状态")
    me_id, updated = _verify_session_cookies(access_token, refresh_token, device_id)
    with _auth_lock:
        if expected_epoch is not None and expected_epoch != _auth_epoch:
            raise AuthRequiredError("登录已取消，请重新连接")
        original = _credential.copy()
        original_expired = _session_expired
        _credential["auth_version"] = _SESSION_AUTH_VERSION
        _credential["access_token"] = updated.get("access_token") or access_token
        _credential["refresh_token"] = updated.get("refresh_token") or refresh_token
        _credential["device_id"] = updated.get("device_id") or device_id
        _credential["code_verifier"] = ""
        _credential["access_expires_at"] = 0
        _credential["user_id"] = me_id or user_id.strip() or _credential.get("user_id") or ""
        _session_expired = False
        _apply_auth()
        if not _save_credential():
            _credential.clear()
            _credential.update(original)
            _session_expired = original_expired
            _apply_auth()
            raise OSError("无法保存本地登录状态")
        return _credential["user_id"]


def _parse_manual_credentials(body):
    """解析手动导入的凭证，兼容 KEY=VALUE、Cookie 请求头、JSON 对象和单值 token。"""
    access_token = _sanitize_cookie_value(body.get("access_token") or "")
    refresh_token = _sanitize_cookie_value(body.get("refresh_token") or "")
    device_id = _sanitize_cookie_value(body.get("device_id") or "")
    raw = (body.get("credential") or body.get("token") or "").strip()
    if raw and not (access_token or refresh_token):
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    access_token = _sanitize_cookie_value(parsed.get("access_token") or "")
                    refresh_token = _sanitize_cookie_value(parsed.get("refresh_token") or "")
                    device_id = _sanitize_cookie_value(parsed.get("device_id") or "")
            except ValueError:
                pass
        if not (access_token or refresh_token):
            text = re.sub(r"^cookie\s*:\s*", "", raw, flags=re.I)
            pairs = re.findall(
                r"(?:^|[;\s,'\"`])(access_token|refresh_token|device_id)=([^;\s,'\"`\\]+)",
                text, flags=re.I,
            )
            for key, value in pairs:
                lk = key.lower()
                cleaned = _sanitize_cookie_value(value)
                if lk == "access_token" and cleaned:
                    access_token = cleaned
                elif lk == "refresh_token" and cleaned:
                    refresh_token = cleaned
                elif lk == "device_id" and cleaned:
                    device_id = cleaned
        if not (access_token or refresh_token):
            cleaned = _sanitize_cookie_value(raw)
            if cleaned:
                # 裸粘贴单值时，优先作为 access_token 和 refresh_token 候选
                return cleaned, "", device_id, True
    return access_token, refresh_token, device_id, False


def _refresh_me():
    """在已持有 Cookie 会话时拉取 /api/auth/me 自动补全 user_id 或检测会话失效。"""
    global _session_expired
    if not _has_v3_session():
        return ""
    resp = _bff_request("GET", "/api/auth/me")
    if resp.status_code == 200:
        try:
            me = resp.json()
        except ValueError:
            return ""
        if isinstance(me, dict) and me.get("id"):
            uid = str(me["id"]).strip()
            with _auth_lock:
                if uid and _credential.get("user_id") != uid:
                    _credential["user_id"] = uid
                    _save_credential()
            return uid
    if resp.status_code in (204, 401, 403):
        with _auth_lock:
            _session_expired = True
    return ""


# ---- 内置原生登录窗口（Windows Edge WebView2 子进程） ----
_window_login_lock = threading.Lock()
_window_login_state = {
    "phase": "idle",       # idle | opening | waiting | verifying | success | cancelled | failed
    "ok": False,
    "message": "",
    "user_id": "",
}
_window_login_proc = None


def _window_login_available():
    """仅本机桌面端且环境具备 pywebview 时可用（Android / 远程访问禁用）。"""
    if _LOCAL_SESSION_SECRET:
        return False
    if getattr(sys, "frozen", False):
        return os.name == "nt"
    return importlib.util.find_spec("webview") is not None


def _window_login_command():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--login-window"]
    return [sys.executable, os.path.join(_HERE, "login_window.py")]


def _set_window_login_state(phase, ok=False, message="", user_id=""):
    with _window_login_lock:
        _window_login_state.update(
            phase=phase, ok=bool(ok), message=str(message or ""), user_id=str(user_id or ""),
        )


def _window_login_status():
    with _window_login_lock:
        return dict(_window_login_state)


def _parse_window_login_output(stdout_text):
    """解析 login_window 子进程标准输出，返回 (kind, payload)。"""
    for line in reversed((stdout_text or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith("OTOBANANA_LOGIN_RESULT:"):
            raw = stripped[len("OTOBANANA_LOGIN_RESULT:"):]
            data = json.loads(raw)
            if isinstance(data, dict):
                return "result", data
        elif stripped == "OTOBANANA_LOGIN_CANCELLED":
            return "cancelled", None
        elif stripped.startswith("OTOBANANA_LOGIN_ERROR:"):
            return "error", stripped[len("OTOBANANA_LOGIN_ERROR:"):].strip()
    return "empty", None


def _start_window_login():
    """在独立子进程中弹出原生登录窗口，后台线程等待其回传 Cookie 并完成校验。"""
    global _window_login_proc
    if not _window_login_available():
        raise RuntimeError("当前环境不支持内置登录窗口")
    with _window_login_lock:
        if _window_login_proc is not None and _window_login_proc.poll() is None:
            return dict(_window_login_state)
        _window_login_state.update(
            phase="waiting", ok=False,
            message="已打开登录窗口，请在弹出的窗口中完成 OTOBANANA 登录（登录成功后窗口将自动关闭）。",
            user_id="",
        )
        cmd = _window_login_command()
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except OSError as error:
            _window_login_state.update(
                phase="failed", ok=False,
                message=f"无法启动登录窗口（{type(error).__name__}）", user_id="",
            )
            return dict(_window_login_state)
        _window_login_proc = proc

    def _wait_worker(process):
        global _window_login_proc
        try:
            try:
                stdout_text, _ = process.communicate(timeout=300)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                except Exception:
                    pass
                _set_window_login_state("failed", False, "登录窗口等待超时，请重试。")
                return
            try:
                kind, payload = _parse_window_login_output(stdout_text)
            except ValueError:
                _set_window_login_state("failed", False, "登录窗口返回了无效数据，请重试。")
                return
            if kind == "result":
                _set_window_login_state("verifying", False, "已捕获登录状态，正在验证并加密保存…")
                try:
                    uid = _accept_session_cookies(
                        access_token=payload.get("access_token") or "",
                        refresh_token=payload.get("refresh_token") or "",
                        device_id=payload.get("device_id") or "",
                    )
                    _set_window_login_state("success", True, "登录成功，凭证已在本地加密保存。", uid)
                except AuthRequiredError as e:
                    _set_window_login_state("failed", False, str(e))
                except requests.exceptions.RequestException:
                    _set_window_login_state("failed", False, "无法连接 OTOBANANA 验证登录，请检查网络或代理设置。")
                except Exception as e:
                    print(f"[auth] 窗口登录校验失败: {type(e).__name__}")
                    _set_window_login_state("failed", False, "登录验证失败，请重试。")
            elif kind == "cancelled":
                _set_window_login_state("cancelled", False, "已关闭登录窗口（未完成登录）。")
            elif kind == "error":
                _set_window_login_state("failed", False, payload or "登录窗口启动失败。")
            else:
                _set_window_login_state("failed", False, "登录窗口已退出但未获取到登录状态，请重试。")
        finally:
            with _window_login_lock:
                if _window_login_proc is process:
                    _window_login_proc = None

    threading.Thread(target=_wait_worker, args=(proc,), daemon=True).start()
    return _window_login_status()


# ---- 电脑扫码配对传凭证给手机（2.2.0 局域网证书固定临时 HTTPS） ----
_pairing_manager = None
_pairing_account_id = ""


def _extension_dir():
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "OtobananaApp", "chrome-extension")
    return os.path.join(_HERE, "chrome-extension")


def _pairing_credentials():
    with _auth_lock:
        if (not _has_v3_session()
                or not _credential.get("user_id")
                or _credential.get("user_id") != _pairing_account_id):
            raise AuthRequiredError("电脑账号已变化或失效，请重新登录后配对")
        return {
            "auth_version": _SESSION_AUTH_VERSION,
            "access_token": _credential.get("access_token") or "",
            "refresh_token": _credential.get("refresh_token") or "",
            "device_id": _credential.get("device_id") or "",
            "user_id": _credential.get("user_id") or "",
        }


def _get_pairing_manager():
    global _pairing_manager
    if _pairing_manager is None:
        import desktop_pairing
        _pairing_manager = desktop_pairing.PairingManager(_pairing_credentials)
    return _pairing_manager


def _cancel_pairing():
    if _pairing_manager is not None:
        try:
            _pairing_manager.cancel()
        except Exception:
            pass

# ---- 下载保存目录 ----
# 默认使用相对于项目目录的 ../../AAA_water,脚本和 exe 共用。
_CLI_DOWNLOAD_DIR = ""  # 由命令行 --download-dir 设置


def _download_dir():
    """返回下载保存目录,实际下载时创建作者子目录。"""
    if _CLI_DOWNLOAD_DIR:
        return _CLI_DOWNLOAD_DIR
    return dl.get_download_dir()


_download_pool = ThreadPoolExecutor(max_workers=1)
_download_gate = threading.Lock()  # 所有网页下载共用,一次只处理一个作品
_tasks = {}  # task_id -> {"status": "running|done|failed", "msg": ...}
_tasks_lock = threading.Lock()

# 代理转发(/api/stream、/api/thumb)只允许 OTOBANANA 相关域名,
# 防止 SSRF 或非预期目标被代理访问
_ALLOWED_PROXY_HOSTS = (
    "otobanana.com", "www.otobanana.com",
    "api.otobanana.com", "api.v2.otobanana.com", "api.v3.otobanana.com",
    "media.otobanana.com", "auth.prod.otobanana.com",
    "support.otobanana.com",
)


def _is_allowed_proxy_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in _ALLOWED_PROXY_HOSTS or host.endswith(".otobanana.com")

# ---- 批量下载:勾选下载 / 作者页"下载全部" ----
_batch_tasks = {}  # task_id -> {"status", "total", "done", "success", "failed", "current", "msg"}
_batch_lock = threading.Lock()

# 同一作品的文件级锁:防止单曲下载与批量下载并发写同一个 .part 文件造成损坏
_dl_locks = {}  # key -> [threading.Lock, last_used_ts, busy_count]
_dl_locks_guard = threading.Lock()


def _refresh_cast_audio_url(cast):
    """签名音频直链 403 过期时，通过新版 BFF 重新拉取作品详情换取新直链。"""
    post_id = (cast or {}).get("post_ptr_id")
    if not post_id:
        return ""
    try:
        resp = _bff_request("GET", f"/api/posts/{quote(str(post_id), safe='')}")
        if resp.status_code != 200:
            return ""
        refreshed = dl.normalize_cast(resp.json())
        return (refreshed or {}).get("audio_url") or ""
    except Exception:
        return ""


def _locked_download_cast(cast, base_dir, library=None):
    """带文件级互斥的 download_cast 包装。

    按作者目录和标题加锁,保证同标题不同扩展名也能串行检查重复。
    """
    cast = dl.normalize_cast(cast) or cast
    key = os.path.normcase(os.path.splitext(dl.get_download_path(cast, base_dir))[0])
    with _dl_locks_guard:
        entry = _dl_locks.get(key)
        if entry is None:
            entry = [threading.Lock(), time.time(), 0]
            _dl_locks[key] = entry
        entry[2] += 1  # busy 计数:持锁期间禁止被 prune 清理
        lock = entry[0]
    try:
        with _download_gate, lock:
            with _dl_locks_guard:
                entry[1] = time.time()
            return dl.download_cast(cast, base_dir, library, refresh_url=_refresh_cast_audio_url)
    finally:
        with _dl_locks_guard:
            entry[2] -= 1


def _prune_batch_tasks(keep=100):
    """只保留最近 keep 个已结束的批量任务,防止 /api/tasks 响应体无限增长。"""
    with _batch_lock:
        keys = [k for k, t in _batch_tasks.items() if t["status"] in ("done", "failed")]
        for k in keys[:-keep]:
            del _batch_tasks[k]
    with _tasks_lock:
        keys = [k for k, t in _tasks.items() if t["status"] in ("done", "failed")]
        for key in keys[:-keep]:
            del _tasks[key]
    # 顺带清理超过 1 小时未使用且当前无人持有的文件锁,防止锁表无限增长
    now = time.time()
    with _dl_locks_guard:
        stale = [k for k, (_, ts, busy) in _dl_locks.items() if busy == 0 and now - ts > 3600]
        for k in stale:
            del _dl_locks[k]


def _is_auth_failure(response):
    """判断响应是否为认证失败:401 必是;400 仅当 body 带认证失败特征
    (如 /api/timelines 未登录返回 400 + code=verify_failed)。"""
    if response.status_code == 401:
        return True
    if response.status_code == 400:
        try:
            j = response.json()
        except Exception:
            return False
        code = str(j.get("code") or "")
        msg = str(j.get("message") or "")
        return "verify" in code.lower() or "認証" in msg or "auth" in msg.lower()
    return False


def _normalize_user(user):
    """将新版 User 字段(camelCase)补全为前端通用的 snake_case 别名。"""
    if not isinstance(user, dict):
        return {}
    out = dict(user)
    if "avatarUrl" in user and "avatar_url" not in out:
        out["avatar_url"] = user.get("avatarUrl") or ""
    if "followerCount" in user and "follower_count" not in out:
        out["follower_count"] = user.get("followerCount")
    if "followingCount" in user and "following_count" not in out:
        out["following_count"] = user.get("followingCount")
    if "isFollowing" in user and "is_followed" not in out:
        out["is_followed"] = bool(user.get("isFollowing"))
    return out


_FOR_WOMEN_CATEGORIES = frozenset({"for_women", "bl"})


def _is_truthy_param(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _is_blocked_for_women(cast):
    """屏蔽女性向/男博主开关开启时，过滤男博主与女性向/BL 分类作品。"""
    if not isinstance(cast, dict):
        return False
    gender = str(cast.get("author_gender") or (cast.get("post") or {}).get("user", {}).get("gender") or "").lower()
    category = str(cast.get("category") or "").lower()
    return gender == "male" or category in _FOR_WOMEN_CATEGORIES


def _normalize_cast_list(items, hide_for_women=False):
    """批量规范化作品列表,跳过非音频或未解锁付费作品;按需过滤女性向/男博主。"""
    result = []
    for raw in items or []:
        cast = dl.normalize_cast(raw)
        if not (cast and cast.get("audio_url") and not cast.get("is_locked")):
            continue
        if hide_for_women and _is_blocked_for_women(cast):
            continue
        result.append(cast)
    return result


def _extract_next_cursor(data, current_cursor=None):
    """兼容新版 nextCursor / next 以及旧版 next_cursor / next_page_url 分页字段。"""
    if not isinstance(data, dict):
        return None
    nxt = data.get("nextCursor") or data.get("next") or data.get("next_cursor")
    if not nxt and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        nxt = (qs.get("cursor") or qs.get("page") or [None])[0]
    if not isinstance(nxt, str):
        return None
    nxt = nxt.strip()
    if not nxt or nxt == current_cursor:
        return None
    return nxt


def _summarize(r):
    """把 API 响应压缩成脱敏摘要(状态码/结构/条数/首条标题),不暴露完整内容。"""
    s = {"status": r.status_code}
    try:
        j = r.json()
        if isinstance(j, dict):
            s["keys"] = list(j.keys())[:10]
            data = j.get("results") or j.get("items") or j.get("data") or []
            if isinstance(data, list):
                s["data_len"] = len(data)
                if data and isinstance(data[0], dict):
                    first = data[0]
                    s["first_keys"] = list(first.keys())[:10]
                    norm = dl.normalize_cast(first)
                    if norm:
                        s["first_title"] = (norm.get("post", {}).get("title") or "")[:40]
                        s["first_has_audio"] = bool(norm.get("audio_url"))
    except Exception:
        s["raw"] = (r.text or "")[:200]
    return s


def _diagnose():
    """登录诊断:探测 /api/auth/me、timeline 与 likes,返回脱敏结构摘要。"""
    with _auth_lock:
        out = {
            "logged_in": _has_v3_session(),
            "mode": "cookie" if _credential.get("auth_version") == _SESSION_AUTH_VERSION else "legacy",
            "user_id": _credential.get("user_id") or "(未设置)",
            "has_refresh_token": bool(_credential.get("refresh_token")),
            "expired": _session_expired,
        }
    for key, path, params in (
        ("me", "/api/auth/me", None),
        ("timeline", "/api/timeline", {"scope": "followers"}),
        ("likes", "/api/me/liked-posts", {"postType": "voice"}),
    ):
        try:
            r = _bff_request("GET", path, params=params)
            out[key] = _summarize(r)
        except Exception as e:
            out[key] = {"error": type(e).__name__}
    return out


def _voiceposts_get(params):
    response = _bff_request("GET", "/api/voiceposts", params=params)
    if response.status_code == 410 and params.get("cursor"):
        try:
            body = response.json()
            detail = body.get("data") if isinstance(body, dict) else None
        except ValueError:
            detail = None
        if isinstance(detail, dict) and detail.get("code") == "recommendation_expired":
            raise TagSearchError("推荐列表已过期，请刷新列表", 410, "recommendation_expired")
    return response


def _fetch_list(tab, is_adult, cursor, hide_for_women=False):
    global _session_expired
    if tab not in ENDPOINTS:
        raise ValueError(f"不支持的分类: {tab}")
    path, base_params, _ = ENDPOINTS[tab]
    if tab in ("timeline", "likes") and not _has_v3_session():
        raise AuthRequiredError("该页面需要登录，请在账号设置同步或导入登录状态")
    params = dict(base_params)
    if hide_for_women and path == "/api/voiceposts":
        params["gender"] = "female"
    if cursor:
        params["cursor"] = cursor
    response = _voiceposts_get(params) if path == "/api/voiceposts" else _bff_request("GET", path, params=params)
    if _is_auth_failure(response):
        if tab in ("timeline", "likes"):
            with _auth_lock:
                _session_expired = True
        raise AuthRequiredError("需要登录（凭证无效或已过期，请在账号设置重新同步）")
    response.raise_for_status()
    data = response.json()
    raw_items = data.get("results") if tab in ("timeline", "likes") else data.get("items")
    if raw_items is None:
        raw_items = data.get("data") or []
    return {
        "data": _normalize_cast_list(raw_items, hide_for_women=hide_for_women),
        "next_cursor": _extract_next_cursor(data, cursor),
    }


class TagSearchError(Exception):
    def __init__(self, message, status=502, code="upstream_error"):
        super().__init__(message)
        self.status = status
        self.code = code


_tag_cache = OrderedDict()
_tag_cache_lock = threading.Lock()


def _tag_search_get(path, params):
    """只访问固定 API 路径,查询参数单独编码,不跟随重定向。"""
    response = _voiceposts_get(params) if path == "/api/voiceposts" else _bff_request("GET", path, params=params)
    if _is_auth_failure(response):
        raise AuthRequiredError("标签搜索需要登录，请在账号设置重新登录")
    if response.status_code != 200:
        raise TagSearchError("原站标签搜索暂时不可用，请稍后重试")
    return response


def _fetch_tag_search(name, is_adult="true", cursor=None, hide_for_women=False):
    name = name.strip().lstrip("#＃").strip()
    if not name or len(name) > 100 or any(ord(c) < 32 for c in name):
        raise TagSearchError("请输入有效标签，长度不超过 100 个字符", 400, "invalid_name")
    if is_adult not in ("true", "false"):
        raise TagSearchError("成人内容筛选参数无效", 400, "invalid_filter")
    if cursor is not None and (len(cursor) > 2048 or any(ord(c) < 32 for c in cursor)):
        raise TagSearchError("分页参数无效", 400, "invalid_cursor")
    try:
        params = {"hashtag": name}
        if hide_for_women:
            params["gender"] = "female"
        if cursor:
            params["cursor"] = cursor
        response = _tag_search_get("/api/voiceposts", params)
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise TagSearchError("原站返回的作品列表无效，请重试")
        nxt_raw = data.get("nextCursor")
        if nxt_raw is not None:
            if not isinstance(nxt_raw, str) or len(nxt_raw) > 2048 or any(ord(c) < 32 for c in nxt_raw):
                raise TagSearchError("原站返回的分页信息无效，请重试")
            nxt = nxt_raw.strip() or None
        else:
            nxt = None
        tag = {"id": name, "name": name}
        return {
            "tag": tag,
            "data": _normalize_cast_list(data["items"], hide_for_women=hide_for_women),
            "next_cursor": nxt if nxt != cursor else None,
        }
    except (requests.RequestException, ValueError, TypeError) as error:
        raise TagSearchError("无法读取原站标签搜索结果，请检查网络后重试") from error


def _fetch_title_search(name, is_adult="true", cursor=None, hide_for_women=False):
    """按作品名称（标题）全站搜索，支持新版 /api/voiceposts?keyword=...，仅保留标题匹配项。"""
    name = str(name or "").strip()
    if not name or len(name) > 100 or any(ord(c) < 32 for c in name):
        raise TagSearchError("请输入作品名称，长度不超过 100 个字符", 400, "invalid_name")
    if is_adult not in ("true", "false"):
        raise TagSearchError("成人内容筛选参数无效", 400, "invalid_filter")
    if cursor is not None and (len(cursor) > 2048 or any(ord(c) < 32 for c in cursor)):
        raise TagSearchError("分页参数无效", 400, "invalid_cursor")
    needle = name.casefold()
    seen = set()
    try:
        for _ in range(3):
            seen.add(cursor)
            params = {"keyword": name}
            if hide_for_women:
                params["gender"] = "female"
            if cursor:
                params["cursor"] = cursor
            response = _tag_search_get("/api/voiceposts", params)
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise TagSearchError("原站返回的作品列表无效，请重试")
            casts = _normalize_cast_list(data["items"], hide_for_women=hide_for_women)
            matches = [
                c for c in casts
                if needle in str((c.get("post") or {}).get("title") or "").casefold()
            ]
            nxt_raw = data.get("nextCursor")
            if nxt_raw is not None:
                if not isinstance(nxt_raw, str) or len(nxt_raw) > 2048 or any(ord(c) < 32 for c in nxt_raw):
                    raise TagSearchError("原站返回的分页信息无效，请重试")
                nxt = nxt_raw.strip() or None
            else:
                nxt = None
            if nxt in seen:
                nxt = None
            if matches or not nxt:
                return {"query": name, "data": matches, "next_cursor": nxt}
            cursor = nxt
        return {"query": name, "data": [], "next_cursor": cursor}
    except (requests.RequestException, ValueError, TypeError) as error:
        raise TagSearchError("无法读取原站作品名称搜索结果，请检查网络后重试") from error


class CastError(Exception):
    def __init__(self, message, status=502, code="cast_failed"):
        super().__init__(message)
        self.status = status
        self.code = code


def _cast_request(cast_id, liked=None):
    """查询单条作品喜欢状态，或向新版原站写入喜欢 / 取消喜欢。"""
    global _session_expired
    if not isinstance(cast_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cast_id):
        raise CastError("作品 ID 无效", 400, "invalid_cast_id")
    if not _has_v3_session():
        raise AuthRequiredError("请先登录后操作喜欢")
    try:
        if liked is None:
            response = _bff_request("GET", f"/api/posts/{quote(cast_id, safe='')}")
        else:
            headers = {"Origin": API_BASE, "Referer": f"{API_BASE}/"}
            response = _bff_request(
                "PUT" if liked else "DELETE",
                f"/api/zeroto/otobanana/posts/{quote(cast_id, safe='')}/like",
                extra_headers=headers,
            )
        if _is_auth_failure(response):
            with _auth_lock:
                _session_expired = True
            raise AuthRequiredError("登录已过期，请重新登录后操作喜欢")
        if not 200 <= response.status_code < 300:
            status = response.status_code
            messages = {403: "无权访问该作品", 404: "作品不存在或已删除", 429: "操作过于频繁，请稍后重试"}
            raise CastError(messages.get(status, "原站请求失败，请稍后重试"),
                            status if status in messages else 502)
        data = response.json() if getattr(response, "content", None) else {}
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if not isinstance(data, dict):
            raise CastError("原站作品数据格式异常")
        result = {"id": cast_id}
        if liked is None:
            is_liked = data.get("isLiked")
            if not isinstance(is_liked, bool):
                is_liked = data.get("is_liked")
            if not isinstance(is_liked, bool):
                raise CastError("原站未返回作品喜欢状态")
            result["is_liked"] = is_liked
        else:
            result["is_liked"] = bool(liked)
        count = data.get("likeCount")
        if count is None:
            count = (data.get("voicePost") or {}).get("likeCount") if isinstance(data.get("voicePost"), dict) else None
        if count is None:
            count = (data.get("post") or {}).get("like_count") if isinstance(data.get("post"), dict) else None
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            result["like_count"] = count
        return result
    except (AuthRequiredError, CastError):
        raise
    except (requests.RequestException, ValueError, TypeError) as error:
        raise CastError("无法连接原站更新喜欢状态，请检查网络后重试") from error


def _fetch_user_casts(user_id, is_adult, cursor):
    """获取某个作者的音频作品列表(带完整简介、标签与直链 MP3)。"""
    params = {"author": str(user_id), "postType": "voice"}
    if cursor:
        params["cursor"] = cursor
    response = _bff_request("GET", "/api/posts", params=params)
    if _is_auth_failure(response):
        raise AuthRequiredError("需要登录（凭证无效或已过期，请在账号设置重新同步）")
    response.raise_for_status()
    data = response.json()
    raw_items = data.get("results") or data.get("items") or data.get("data") or []
    return {
        "data": _normalize_cast_list(raw_items),
        "next_cursor": _extract_next_cursor(data, cursor),
    }


def _fetch_user(user_id):
    """获取用户详情(含 is_followed 关注状态)。"""
    response = _bff_request("GET", f"/api/users/{quote(str(user_id), safe='')}")
    if _is_auth_failure(response):
        raise AuthRequiredError("需要登录（凭证无效或已过期，请在账号设置重新同步）")
    response.raise_for_status()
    return _normalize_user(response.json())


def _follow_user(user_id, follow):
    """关注(follow=True)/取关(follow=False)作者。"""
    global _session_expired
    if not _has_v3_session():
        raise AuthRequiredError("关注作者需要先登录，请在账号设置同步登录状态")
    path = f"/api/zeroto/otobanana/users/{quote(str(user_id), safe='')}/follow"
    headers = {"Origin": API_BASE, "Referer": f"{API_BASE}/"}
    response = _bff_request(
        "PUT" if follow else "DELETE",
        path,
        json_body={"notify_flag": True} if follow else None,
        extra_headers=headers,
    )
    if _is_auth_failure(response):
        with _auth_lock:
            _session_expired = True
        raise AuthRequiredError("需要登录（凭证无效或已过期，请在账号设置重新同步）")
    response.raise_for_status()
    return True


def _require_current_user_id():
    if not _has_v3_session():
        raise AuthRequiredError("需要登录，请在账号设置同步或导入登录状态")
    uid = _credential.get("user_id") or _refresh_me()
    if not uid:
        raise AuthRequiredError("需要登录（未能识别当前账号，请在账号设置重新同步）")
    return uid


def _fetch_followees(cursor):
    """获取当前登录用户关注的作者列表(游标分页)。"""
    global _session_expired
    uid = _require_current_user_id()
    params = {"cursor": cursor} if cursor else None
    response = _bff_request("GET", f"/api/users/{quote(str(uid), safe='')}/following", params=params)
    if _is_auth_failure(response):
        with _auth_lock:
            _session_expired = True
        raise AuthRequiredError("需要登录（凭证无效或已过期，请在账号设置重新同步）")
    response.raise_for_status()
    data = response.json()
    raw_users = data.get("results") or data.get("items") or data.get("data") or []
    return {
        "data": [_normalize_user(u) for u in raw_users if isinstance(u, dict)],
        "next_cursor": _extract_next_cursor(data, cursor),
    }


def _fetch_followees_all():
    """一次性抓取全部关注作者(自动按游标翻页合并)。"""
    all_users = []
    seen_ids = set()
    cursor = None
    seen_cursors = set()
    pages = 0
    while cursor not in seen_cursors and pages < 200:
        seen_cursors.add(cursor)
        pages += 1
        data = _fetch_followees(cursor)
        for user in data.get("data") or []:
            uid = str(user.get("id") or "")
            if uid and uid in seen_ids:
                continue
            if uid:
                seen_ids.add(uid)
            all_users.append(user)
        nxt = data.get("next_cursor")
        if not nxt or nxt == cursor:
            break
        cursor = nxt
    if pages >= 200:
        print("[followees] 超过 200 页上限,停止翻页")
    return {"data": all_users, "next_cursor": None, "total": len(all_users)}


def _start_download(cast, base_dir):
    cast = dl.normalize_cast(cast) or cast
    task_id = "single-" + secrets.token_hex(12)
    post = cast.get("post") or {}
    with _tasks_lock:
        _tasks[task_id] = {
            "status": "running", "msg": "", "current": "等待逐个下载",
            "kind": "single", "title": post.get("title") or "未命名",
            "author": dl.get_author_name(post), "created_at": time.time(),
            "download_dir": os.path.abspath(base_dir), "total": 1, "done": 0,
            "success": 0, "skipped": 0, "failed": 0,
        }

    def run():
        try:
            ok, msg = _locked_download_cast(cast, base_dir)
        except Exception as e:
            ok, msg = False, f"下载异常: {e}"
        with _tasks_lock:
            skipped = ok and msg.endswith(": 已存在,跳过")
            _tasks[task_id].update({
                "status": "done" if ok else "failed", "msg": msg, "done": 1,
                "success": int(ok and not skipped), "skipped": int(skipped), "failed": int(not ok),
            })
        _prune_batch_tasks()

    _download_pool.submit(run)
    return task_id


def _iter_user_casts(user_id, is_adult, errors):
    """逐页产出作品,本页下载完再翻页,只保存去重 ID。"""
    seen = set()
    cursor = None
    seen_pages = set()
    flag = "true" if is_adult == "all" else is_adult
    while cursor not in seen_pages:
        seen_pages.add(cursor)
        try:
            data = _fetch_user_casts(user_id, flag, cursor)
        except Exception as e:
            errors.append(f"作品列表拉取失败: {e}")
            break
        for cast in data.get("data", []):
            key = dl.cast_key(cast)
            if key not in seen:
                seen.add(key)
                yield cast
        nxt = data.get("next_cursor")
        if not nxt or nxt == cursor:  # cursor 必须前进,防止 API 异常时无限翻页
            break
        cursor = nxt


def _start_batch_download(user_id, casts, is_adult, base_dir):
    """启动批量下载任务,返回 task_id。

    两种模式:
    - casts 非空:下载给定的 cast 列表(作者页勾选下载)
    - casts 为空且 user_id 非空:自动翻页拉取该作者全部作品(下载全部)
    逐个下载、落盘并校验后再继续;任务内共用作者目录索引。
    """
    task_id = "batch-" + secrets.token_hex(12)
    with _batch_lock:
        _batch_tasks[task_id] = {
            "status": "running", "total": 0, "done": 0,
            "kind": "batch", "title": "选中作品下载" if casts else "作者全部作品下载",
            "author": dl.get_author_name((casts[0].get("post") or {})) if casts else "",
            "created_at": time.time(),
            "success": 0, "skipped": 0, "failed": 0,
            "discovering": not bool(casts),
            "download_dir": os.path.abspath(base_dir), "current": "准备中...", "msg": "",
        }

    def run():
        errors = []
        items = iter(casts) if casts else _iter_user_casts(user_id, is_adult, errors)
        library = dl.DownloadIndex()
        seen = set()
        with _batch_lock:
            _batch_tasks[task_id]["total"] = len(casts) if casts else 0
        try:
            for cast in items:
                if casts:
                    key = dl.cast_key(cast)
                    if key in seen:
                        with _batch_lock:
                            _batch_tasks[task_id]["total"] -= 1
                        continue
                    seen.add(key)
                with _batch_lock:
                    t = _batch_tasks[task_id]
                    if not casts:
                        t["total"] += 1
                    post = cast.get("post") or {}
                    if not t["author"]:
                        t["author"] = dl.get_author_name(post)
                    t["current"] = f"正在处理: {post.get('title') or '未命名'}"
                try:
                    ok, msg = _locked_download_cast(cast, base_dir, library)
                except Exception as e:
                    ok, msg = False, f"下载异常: {e}"
                with _batch_lock:
                    t = _batch_tasks[task_id]
                    t["done"] += 1
                    if ok and msg.endswith(": 已存在,跳过"):
                        t["skipped"] += 1
                    elif ok:
                        t["success"] += 1
                    else:
                        t["failed"] += 1
                    t["current"] = msg
        except Exception as e:
            errors.append(str(e))
        with _batch_lock:
            t = _batch_tasks[task_id]
            t["discovering"] = False
            t["status"] = "failed" if errors or not t["done"] else "done"
            tail = f"; 列表读取失败: {errors[0]}" if errors else ""
            t["msg"] = (f"处理完成: 新下载 {t['success']} 个, 已存在跳过 {t['skipped']} 个, "
                        f"失败 {t['failed']} 个; 保存目录: {t['download_dir']}{tail}")
            if not t["done"] and not errors:
                t["msg"] = "没有可下载的音频"
        _prune_batch_tasks()

    threading.Thread(target=run, daemon=True).start()
    return task_id


class Handler(BaseHTTPRequestHandler):
    server_version = "OtobananaPreview/1.0"

    def log_message(self, fmt, *args):
        print(f"[{time.strftime('%H:%M:%S')}] {fmt % args}")

    # ---------- 工具 ----------
    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin", "")
        if self.path == "/api/bridge-login" and self._is_extension_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, ctype):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def _check_origin(self):
        """拒绝来自非本服务的跨站请求(浏览器 Origin/Referer 校验)。

        本机 127.0.0.1/localhost 始终放行;公网部署时额外信任
        --trusted-origin 指定的隧道域名(避免带凭证的会话被陌生站点跨站利用)。
        """
        origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
        if not origin:
            return True  # 非浏览器请求(curl/脚本)放行
        try:
            host = (urlparse(origin).hostname or "").lower()
        except Exception:
            return False
        return host in ("127.0.0.1", "localhost") or host in _TRUSTED_ORIGINS

    @staticmethod
    def _is_extension_origin(origin):
        parsed = urlparse(origin)
        return (parsed.scheme == "chrome-extension" and len(parsed.hostname or "") == 32
                and all(char in "abcdefghijklmnop" for char in parsed.hostname))

    def _is_local_bridge_request(self):
        host = urlparse("http://" + self.headers.get("Host", "")).hostname
        return host in ("127.0.0.1", "localhost") and self.client_address[0] in ("127.0.0.1", "::1")

    def _is_bridge_origin(self, origin):
        if self._is_extension_origin(origin):
            return True
        expected = "http://" + self.headers.get("Host", "")
        return origin == expected and urlparse(expected).hostname in ("127.0.0.1", "localhost")

    def _check_auth(self):
        """Basic Auth 校验;未设置 _PASSWORD 时放行(仅限本机使用)。"""
        if _LOCAL_SESSION_SECRET:
            from http.cookies import SimpleCookie, CookieError
            try:
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                cookie = cookies.get("otobanana_local")
                return bool(cookie and secrets.compare_digest(cookie.value, _LOCAL_SESSION_SECRET))
            except CookieError:
                return False
        if not _PASSWORD:
            return True
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(auth[6:]).decode("utf-8", "replace").partition(":")
                return pw == _PASSWORD
            except Exception:
                return False
        return False

    def _require_auth(self):
        """未通过认证时返回 401 并提示浏览器弹出 Basic Auth 输入框。"""
        if self._check_auth():
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Otobanana"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path != "/" and not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
        if not self._require_auth():
            return
        try:
            if _is_page_path(u.path):
                self._send_file(os.path.join(_HERE, "index.html"), "text/html; charset=utf-8")
            elif u.path.startswith("/static/") and u.path[len("/static/"):] in _WEB_FILES:
                asset = u.path[len("/static/"):]
                extension = os.path.splitext(asset)[1]
                mime = {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}[extension]
                self._send_file(os.path.join(_HERE, "web", *asset.split("/")), mime + "; charset=utf-8")
            elif u.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif u.path == "/api/casts":
                tab = (q.get("tab") or ["trend"])[0]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                hide_for_women = _is_truthy_param((q.get("hide_for_women") or [""])[0])
                if hide_for_women:
                    self._send_json(_fetch_list(tab, is_adult, cursor, hide_for_women=True))
                else:
                    self._send_json(_fetch_list(tab, is_adult, cursor))
            elif u.path == "/api/search/tags":
                name = (q.get("name") or [""])[0]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                hide_for_women = _is_truthy_param((q.get("hide_for_women") or [""])[0])
                if hide_for_women:
                    self._send_json(_fetch_tag_search(name, is_adult, cursor, hide_for_women=True))
                else:
                    self._send_json(_fetch_tag_search(name, is_adult, cursor))
            elif u.path == "/api/search/titles":
                name = (q.get("name") or [""])[0]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                hide_for_women = _is_truthy_param((q.get("hide_for_women") or [""])[0])
                if hide_for_women:
                    self._send_json(_fetch_title_search(name, is_adult, cursor, hide_for_women=True))
                else:
                    self._send_json(_fetch_title_search(name, is_adult, cursor))
            elif u.path.startswith("/api/cast/"):
                cast_id = u.path[len("/api/cast/"):]
                if cast_id and "/" not in cast_id:
                    self._send_json(_cast_request(cast_id))
                else:
                    self.send_error(404)
            elif u.path in ("/api/stream", "/api/thumb"):
                self._proxy((q.get("url") or [""])[0], force_image=(u.path == "/api/thumb"))
            elif u.path == "/api/platform":
                self._send_json({"android": bool(_LOCAL_SESSION_SECRET),
                                 "window_login": _window_login_available() and self._is_local_bridge_request(),
                                 "extension_path": _extension_dir() if not _LOCAL_SESSION_SECRET else "",
                                 "download_dir": _download_dir()})
            elif u.path == "/api/window-login/status":
                if _LOCAL_SESSION_SECRET or not self._is_local_bridge_request():
                    self._send_json({"error": "仅本机桌面端支持内置登录窗口"}, status=403)
                    return
                self._send_json(_window_login_status())
            elif u.path == "/api/pairing/status":
                if _LOCAL_SESSION_SECRET or not self._is_local_bridge_request():
                    self._send_json({"error": "仅允许电脑本机操作配对"}, status=403)
                    return
                import desktop_pairing
                status_data = _get_pairing_manager().status()
                status_data["addresses"] = desktop_pairing.private_addresses()
                self._send_json(status_data)
            elif u.path == "/api/android/google-status":
                if not _LOCAL_SESSION_SECRET:
                    self.send_error(404)
                    return
                import android_oauth
                self._send_json(android_oauth.status())
            elif u.path == "/api/tasks":
                with _tasks_lock, _batch_lock:
                    self._send_json({**dict(_tasks), **dict(_batch_tasks)})
            elif u.path == "/api/auth-status":
                valid = _ensure_access_token()
                with _auth_lock:
                    has_any = bool(_credential.get("refresh_token") or _credential.get("access_token"))
                    expired = (not valid) and (has_any or _session_expired)
                    self._send_json({"logged_in": valid,
                                     "user_id": _credential.get("user_id") or "",
                                     "mode": "cookie" if _credential.get("auth_version") == _SESSION_AUTH_VERSION else "legacy",
                                     "state": "connected" if valid else "expired" if expired else "signed_out",
                                     "expired": expired})
            elif u.path == "/api/bridge-challenge":
                if _LOCAL_SESSION_SECRET:
                    self._send_json({"error": "Android 请手动导入登录凭证"}, status=403)
                    return
                if not self._is_local_bridge_request():
                    self._send_json({"error": "请在本机页面使用 Chrome 扩展"}, status=403)
                    return
                challenge = secrets.token_urlsafe(32)
                with _bridge_lock:
                    now = time.time()
                    for key, expiry in list(_bridge_challenges.items()):
                        if expiry <= now:
                            del _bridge_challenges[key]
                    _bridge_challenges[challenge] = now + 60
                self._send_json({"challenge": challenge})
            elif u.path == "/api/followees":
                if (q.get("all") or ["0"])[0] == "1":
                    self._send_json(_fetch_followees_all())
                else:
                    cursor = (q.get("cursor") or [None])[0]
                    self._send_json(_fetch_followees(cursor))
            elif u.path == "/api/diagnose":
                self._send_json(_diagnose())
            elif u.path.startswith("/api/user/") and u.path.endswith("/casts"):
                # /api/user/{user_id}/casts
                user_id = u.path[len("/api/user/"):-len("/casts")]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                self._send_json(_fetch_user_casts(user_id, is_adult, cursor))
            elif u.path.startswith("/api/user/"):
                # /api/user/{user_id} 用户详情(含 is_followed 关注状态)
                user_id = u.path[len("/api/user/"):]
                if user_id and "/" not in user_id:
                    self._send_json(_fetch_user(user_id))
                else:
                    self.send_error(404)
            else:
                self.send_error(404)
        except (TagSearchError, CastError) as e:
            self._send_json({"error": str(e), "code": e.code}, status=e.status)
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except requests.exceptions.HTTPError as e:
            status = getattr(getattr(e, "response", None), "status_code", 0)
            print(f"[error] GET {u.path}: upstream HTTP {status}")
            self._send_json({"error": f"原站接口返回异常（HTTP {status}），请稍后重试"}, status=502)
        except requests.exceptions.RequestException as e:
            print(f"[error] GET {u.path}: {type(e).__name__}")
            self._send_json({"error": "无法连接 OTOBANANA，请检查网络或代理设置"}, status=502)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
        except Exception as e:
            print(f"[error] GET {u.path}: {type(e).__name__}: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    # ---------- POST ----------
    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/bridge-login":
            if _LOCAL_SESSION_SECRET:
                self._send_json({"error": "Android 不支持 Chrome 登录同步"}, status=403)
                return
            self._post_bridge_login()
            return
        if not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
        if not self._require_auth():
            return
        if u.path == "/api/download":
            self._post_download()
        elif u.path == "/api/batch-download":
            self._post_batch_download()
        elif u.path == "/api/login":
            self._post_login()
        elif u.path == "/api/window-login/start":
            if _LOCAL_SESSION_SECRET or not self._is_local_bridge_request():
                self._send_json({"error": "仅本机桌面端支持内置登录窗口"}, status=403)
                return
            try:
                self._send_json(_start_window_login())
            except RuntimeError as e:
                self._send_json({"error": str(e)}, status=400)
            except Exception as e:
                print(f"[auth] 启动登录窗口失败: {type(e).__name__}")
                self._send_json({"error": "无法启动内置登录窗口"}, status=500)
        elif u.path == "/api/update-user":
            self._post_update_user()
        elif u.path == "/api/logout":
            self._post_logout()
        elif u.path in ("/api/pairing/start", "/api/pairing/approve", "/api/pairing/cancel"):
            self._post_pairing(u.path)
        elif u.path.startswith("/api/cast/") and u.path.endswith("/like"):
            cast_id = u.path[len("/api/cast/"):-len("/like")]
            if cast_id and "/" not in cast_id:
                self._handle_cast_like(cast_id, True)
            else:
                self.send_error(404)
        elif u.path.startswith("/api/user/") and u.path.endswith("/follow"):
            user_id = u.path[len("/api/user/"):-len("/follow")]
            if user_id and "/" not in user_id:
                self._post_follow(user_id)
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def do_OPTIONS(self):
        if self.path != "/api/bridge-login" or not self._is_local_bridge_request():
            self.send_error(404)
            return
        origin = self.headers.get("Origin", "")
        if not self._is_extension_origin(origin):
            self.send_error(403)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _post_pairing(self, path):
        global _pairing_account_id
        if (_LOCAL_SESSION_SECRET or not self._is_local_bridge_request()
                or not self._is_bridge_origin(self.headers.get("Origin", ""))):
            self._send_json({"error": "仅允许电脑本机操作配对"}, status=403)
            return
        try:
            data = self._read_json_body(max_bytes=4096)
            manager = _get_pairing_manager()
            if path.endswith("/cancel"):
                manager.cancel(data.get("id"))
                self._send_json(manager.status())
            elif path.endswith("/approve"):
                self._send_json(manager.approve(data.get("id"), data.get("request_id")))
            else:
                if not _has_v3_session():
                    self._send_json({"error": "请先在电脑完成登录，再为手机配对"}, status=409)
                    return
                uid = _credential.get("user_id") or _refresh_me()
                if not uid:
                    self._send_json({"error": "未能识别当前账号，请重新登录后再配对"}, status=409)
                    return
                _pairing_account_id = uid
                self._send_json(manager.start(data.get("address")))
        except (ValueError, TypeError):
            self._send_json({"error": "配对信息已失效或地址无效，请重新生成二维码"}, status=400)
        except Exception as e:
            print(f"[pairing] 创建配对失败: {type(e).__name__}")
            self._send_json({"error": "无法创建配对连接，请检查局域网及防火墙设置"}, status=503)

    def _handle_cast_like(self, cast_id, liked):
        try:
            self._send_json(_cast_request(cast_id, liked))
        except CastError as e:
            self._send_json({"error": str(e), "code": e.code}, status=e.status)
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)

    def _post_follow(self, user_id):
        try:
            _follow_user(user_id, True)
            self._send_json({"ok": True, "followed": True})
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except requests.exceptions.HTTPError as e:
            status = getattr(getattr(e, "response", None), "status_code", 0)
            print(f"[error] POST follow: upstream HTTP {status}")
            self._send_json({"error": f"关注操作失败（原站返回 HTTP {status}）"}, status=502)
        except requests.exceptions.RequestException as e:
            print(f"[error] POST follow: {type(e).__name__}")
            self._send_json({"error": "无法连接 OTOBANANA，请检查网络或代理设置"}, status=502)
        except Exception as e:
            print(f"[error] POST follow: {type(e).__name__}: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    # ---------- DELETE(取关等) ----------
    def do_DELETE(self):
        if not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
        if not self._require_auth():
            return
        u = urlparse(self.path)
        try:
            if u.path.startswith("/api/cast/") and u.path.endswith("/like"):
                cast_id = u.path[len("/api/cast/"):-len("/like")]
                if cast_id and "/" not in cast_id:
                    self._handle_cast_like(cast_id, False)
                else:
                    self.send_error(404)
            elif u.path.startswith("/api/user/") and u.path.endswith("/follow"):
                user_id = u.path[len("/api/user/"):-len("/follow")]
                if user_id and "/" not in user_id:
                    _follow_user(user_id, False)
                    self._send_json({"ok": True, "followed": False})
                else:
                    self.send_error(404)
            else:
                self.send_error(404)
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except requests.exceptions.HTTPError as e:
            status = getattr(getattr(e, "response", None), "status_code", 0)
            print(f"[error] DELETE {u.path}: upstream HTTP {status}")
            self._send_json({"error": f"取消关注失败（原站返回 HTTP {status}）"}, status=502)
        except requests.exceptions.RequestException as e:
            print(f"[error] DELETE {u.path}: {type(e).__name__}")
            self._send_json({"error": "无法连接 OTOBANANA，请检查网络或代理设置"}, status=502)
        except Exception as e:
            print(f"[error] DELETE {u.path}: {type(e).__name__}: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _read_json_body(self, max_bytes=10 * 1024 * 1024):
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > max_bytes:
            raise ValueError(f"请求体过大(>{max_bytes} 字节)")
        return json.loads(self.rfile.read(length) or b"{}")

    def _post_bridge_login(self):
        origin = self.headers.get("Origin", "")
        if not self._is_local_bridge_request() or not self._is_bridge_origin(origin):
            self._send_json({"error": "仅允许本机 Chrome 扩展同步"}, status=403)
            return
        try:
            body = self._read_json_body(max_bytes=16 * 1024)
            challenge = body.get("challenge")
            with _bridge_lock:
                expires = _bridge_challenges.pop(challenge, 0) if isinstance(challenge, str) else 0
            if expires <= time.time():
                self._send_json({"error": "同步请求已过期,请重试"}, status=403)
                return
            access_token = body.get("access_token") or ""
            refresh_token = body.get("refresh_token") or ""
            device_id = body.get("device_id") or ""
            user_id = body.get("user_id") or ""
            if (not isinstance(access_token, str) or len(access_token) > 8192
                    or not isinstance(refresh_token, str) or len(refresh_token) > 8192
                    or not isinstance(device_id, str) or len(device_id) > 256
                    or not isinstance(user_id, str) or len(user_id) > 128
                    or not (access_token.strip() or refresh_token.strip())):
                self._send_json({"error": "未找到有效的 OTOBANANA 登录状态"}, status=400)
                return
            user_id = _accept_session_cookies(
                access_token=access_token,
                refresh_token=refresh_token,
                device_id=device_id,
                user_id=user_id,
            )
            self._send_json({"ok": True, "mode": "cookie", "user_id": user_id})
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except requests.exceptions.HTTPError as e:
            response = e.response
            status = response.status_code if response is not None else 0
            if status in (400, 401, 403):
                self._send_json({"error": f"OTOBANANA 拒绝了登录请求（HTTP {status}）"}, status=502)
            else:
                self._send_json({"error": "OTOBANANA 认证服务暂时不可用，请稍后重试"}, status=502)
        except requests.exceptions.RequestException as e:
            print(f"[auth] 认证服务网络故障: {type(e).__name__}")
            self._send_json({"error": "无法连接 OTOBANANA 认证服务，请检查网络或代理设置"}, status=502)
        except Exception as e:
            print(f"[auth] 扩展同步失败: {type(e).__name__}")
            self._send_json({"error": "同步失败，请查看本地工具日志"}, status=502)

    def _post_download(self):
        try:
            body = self._read_json_body()
            cast = body.get("cast")
            if not cast:
                self._send_json({"error": "缺少 cast 数据"}, status=400)
                return
            task_id = _start_download(cast, _download_dir())
            self._send_json({"task_id": task_id})
        except Exception as e:
            print(f"[error] POST download: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_batch_download(self):
        """批量下载:body 传 casts 数组(勾选)或 user_id(作者全部)。"""
        try:
            body = self._read_json_body()
            casts = body.get("casts") or []
            user_id = body.get("user_id") or ""
            is_adult = body.get("is_adult") or "true"
            if not isinstance(casts, list):
                self._send_json({"error": "casts 必须是数组"}, status=400)
                return
            if not casts and not user_id:
                self._send_json({"error": "缺少 casts 或 user_id"}, status=400)
                return
            task_id = _start_batch_download(user_id, casts, is_adult, _download_dir())
            self._send_json({"task_id": task_id})
        except Exception as e:
            print(f"[error] POST batch-download: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_login(self):
        """手动导入新版 OTOBANANA 登录 Cookie(access_token / refresh_token / Cookie 串)。"""
        try:
            body = self._read_json_body()
            user_id = (body.get("user_id") or "").strip()
            access_token, refresh_token, device_id, single = _parse_manual_credentials(body)
            if not (access_token or refresh_token):
                self._send_json({"error": "缺少有效的登录凭证（请粘贴 refresh_token / access_token 或 Cookie 串）"}, status=400)
                return
            try:
                resolved_uid = _accept_session_cookies(
                    access_token=access_token,
                    refresh_token=refresh_token,
                    device_id=device_id,
                    user_id=user_id,
                )
            except AuthRequiredError:
                if not single:
                    raise
                # 仅粘贴单段 token 时，补充作为 refresh_token 再试一次
                resolved_uid = _accept_session_cookies(
                    access_token="",
                    refresh_token=access_token,
                    device_id=device_id,
                    user_id=user_id,
                )
            self._send_json({"ok": True, "mode": "cookie", "user_id": resolved_uid})
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except requests.exceptions.RequestException as e:
            print(f"[auth] 手动登录网络故障: {type(e).__name__}")
            self._send_json({"error": "无法连接 OTOBANANA 认证服务，请检查网络或代理设置"}, status=502)
        except Exception as e:
            print(f"[error] POST login: {type(e).__name__}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_update_user(self):
        """已登录状态下单独更新主页 UUID。"""
        try:
            body = self._read_json_body()
            uid = (body.get("user_id") or "").strip()
            with _auth_lock:
                if not _has_v3_session():
                    self._send_json({"error": "未登录"}, status=401)
                    return
                if not uid:
                    self._send_json({"error": "缺少 user_id"}, status=400)
                    return
                _credential["user_id"] = uid
            _save_credential()
            self._send_json({"ok": True, "user_id": uid})
        except Exception as e:
            print(f"[error] POST update-user: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_logout(self):
        global _session_expired, _pairing_account_id, _auth_epoch
        _cancel_pairing()
        _pairing_account_id = ""
        with _auth_lock:
            _auth_epoch += 1
            _credential["auth_version"] = _SESSION_AUTH_VERSION
            _credential["refresh_token"] = _credential["code_verifier"] = _credential["access_token"] = ""
            _credential["device_id"] = ""
            _credential["access_expires_at"] = 0
            _credential["user_id"] = ""
            _session_expired = False
        _apply_auth()
        for path in dict.fromkeys([_credential_file] + credential_store.legacy_paths(_HERE)):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
        self._send_json({"ok": True})

    # ---------- 流式转发(支持 Range,音频可拖动进度条) ----------
    # 上游图片接口返回的 Content-Type 是 application/octet-stream,
    # 浏览器 <img> 会拒绝渲染,这里按 URL 扩展名强制为 image/*。
    _IMAGE_TYPES = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif",
        ".svg": "image/svg+xml", ".ico": "image/x-icon",
    }

    def _proxy(self, url, force_image=False):
        if not url or not url.startswith(("https://", "http://")):
            self.send_error(400, "invalid url")
            return
        if not _is_allowed_proxy_url(url):
            print(f"[proxy] 拒绝非白名单 URL: {url[:120]}")
            self.send_error(403, "url not allowed")
            return
        headers = dict(dl.HEADERS)
        headers.setdefault("Referer", "https://otobanana.com/")
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        try:
            # 图片请求不用 stream，完整下载后再发送，确保数据完整性
            # allow_redirects=False:不跟随上游重定向,防止凭证随跨域重定向外泄
            upstream = dl.SESSION.get(url, headers=headers, stream=not force_image,
                                      timeout=dl.TIMEOUT, allow_redirects=False)
        except Exception as e:
            print(f"[proxy] 请求失败: {url[:120]} — {e}")
            self.send_error(502, "upstream request failed")
            return

        # ---- 图片：完整下载后发送 ----
        if force_image:
            upstream_ct = upstream.headers.get("Content-Type", "")
            try:
                data = upstream.content
            except Exception as e:
                print(f"[proxy] 图片读取失败: {url[:120]} — {e}")
                upstream.close()
                self.send_error(502, "image read failed")
                return
            upstream.close()
            if upstream.status_code != 200:
                print(f"[proxy] 图片上游返回 {upstream.status_code}: {url[:100]}")
                self.send_error(502, f"upstream returned {upstream.status_code}")
                return
            ext = os.path.splitext(urlparse(url).path)[1].lower()
            mime = self._IMAGE_TYPES.get(ext)
            if not mime:
                # 无扩展名：保留上游有效 MIME，octet-stream 则用 png 兜底
                mime = upstream_ct if upstream_ct and upstream_ct != "application/octet-stream" else "image/png"
            print(f"[thumb] {len(data)}B mime={mime} upstream_ct={upstream_ct}  {url[:100]}")
            if len(data) < 100:
                print(f"[thumb] ⚠ 数据太小({len(data)}B)，可能是错误响应")
                self.send_error(502, "empty or invalid image")
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            # 封面/头像基本不变,允许浏览器缓存,减少切页重复下载
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        # ---- 音频：流式转发（支持 Range） ----
        if upstream.status_code not in (200, 206):
            print(f"[proxy] 上游返回 {upstream.status_code}: {url[:120]}")
        self.send_response(upstream.status_code)
        forwarded = {}
        for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
            if h in upstream.headers:
                forwarded[h] = upstream.headers[h]
        for h, v in forwarded.items():
            self.send_header(h, v)
        # 音频流不缓存(可能很大且会过期)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        try:
            for chunk in upstream.iter_content(64 * 1024):
                if chunk:
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            upstream.close()


def main():
    global _CLI_DOWNLOAD_DIR, _PASSWORD, _TRUSTED_ORIGINS, PORT
    import argparse

    parser = argparse.ArgumentParser(description="OTOBANANA 预览/下载服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址(公网部署用 0.0.0.0;默认 127.0.0.1 仅本机)")
    parser.add_argument("--port", type=int, default=PORT, help=f"监听端口(默认 {PORT},被占用时自动顺延)")
    parser.add_argument("--password", default="", help="访问口令(Basic Auth);公网部署强烈建议设置,否则任何人可访问")
    parser.add_argument("--trusted-origin", action="append", default=[], metavar="HOST",
                        help="额外信任的浏览器 Origin 域名(可多次;公网隧道域名必须加,否则页面请求被 403)")
    parser.add_argument("--download-dir", default="", help="下载保存目录(默认:相对于项目目录的 ../../AAA_water)")
    args = parser.parse_args()

    if args.download_dir:
        _CLI_DOWNLOAD_DIR = os.path.abspath(args.download_dir)
        os.makedirs(_CLI_DOWNLOAD_DIR, exist_ok=True)
    _PASSWORD = args.password
    for host in args.trusted_origin:
        _TRUSTED_ORIGINS.add(host.strip().lower())

    _load_credential()
    # 端口被占用时自动顺延,使用独占绑定并把实际端口写回模块级 PORT 后通知 SERVER_READY
    server = _create_server(args.host, args.port)
    PORT = server.server_port
    SERVER_READY.set()
    print(f"OTOBANANA 预览服务已启动: http://{args.host}:{PORT}")
    if _PASSWORD:
        print("已启用 Basic Auth 访问口令")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
