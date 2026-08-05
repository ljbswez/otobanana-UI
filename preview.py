# -*- coding: utf-8 -*-
"""OTOBANANA 预览 UI —— 本地 Web 服务

用法:python preview.py
然后浏览器打开 http://127.0.0.1:8000

说明:
- 列表数据、音频流、封面图全部经由本服务转发(走已有脚本的代理逻辑),
  浏览器无需直连外网,Clash 开不开都能自适应。
- 下载复用 だうんろだ.py 的断点续传逻辑,保存到启动本服务的当前目录,
  按作者名分类。
"""
import importlib.util
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# 复用已有下载脚本的代理探测 / 下载逻辑
# 文件名可能因环境而异(main.py / だうんろだ.py),自适应查找含 download_cast 的模块
_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_download_module():
    import importlib.util as _ilu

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

PORT = 8000
API_BASE = "https://api.v2.otobanana.com"

# tab -> (API 路径, 是否强制 is_adult=true)
# for_men 分类传 is_adult=false 会返回 400,所以强制 true
ENDPOINTS = {
    "trend": ("/api/casts/scoreindex", False),
    "new": ("/api/casts/latestindex", False),
    "for_men": ("/api/casts/scoreindex/for_men", True),
}

_download_pool = ThreadPoolExecutor(max_workers=2)
_tasks = {}  # task_id -> {"status": "running|done|failed", "msg": ...}
_tasks_lock = threading.Lock()


def _fetch_list(tab, is_adult, cursor):
    path, force_adult = ENDPOINTS[tab]
    if force_adult:
        is_adult = "true"
    url = f"{API_BASE}{path}?is_adult={is_adult}"
    if cursor:
        url += f"&cursor={cursor}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    response.raise_for_status()
    data = response.json()
    # 兼容两种翻页格式
    if not data.get("next_cursor") and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        data["next_cursor"] = (qs.get("cursor") or [None])[0]
    return data


def _fetch_user_casts(user_id, is_adult, cursor):
    """获取某个作者的作品列表"""
    url = f"{API_BASE}/api/users/{user_id}/casts?is_adult={is_adult}"
    if cursor:
        url += f"&cursor={cursor}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    response.raise_for_status()
    data = response.json()
    # 兼容两种翻页格式：部分API返回 next_page_url 而非 next_cursor
    if not data.get("next_cursor") and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        data["next_cursor"] = (qs.get("cursor") or [None])[0]
    return data


def _start_download(cast, base_dir):
    task_id = f"{int(time.time() * 1000)}-{threading.get_ident()}"
    with _tasks_lock:
        _tasks[task_id] = {"status": "running", "msg": "下载中..."}

    def run():
        try:
            ok, msg = dl.download_cast(cast, base_dir)
        except Exception as e:
            ok, msg = False, f"下载异常: {e}"
        with _tasks_lock:
            _tasks[task_id] = {"status": "done" if ok else "failed", "msg": msg}

    _download_pool.submit(run)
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
        self.end_headers()
        self.wfile.write(body)

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/":
                self._send_file(os.path.join(_HERE, "index.html"), "text/html; charset=utf-8")
            elif u.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif u.path == "/api/casts":
                tab = (q.get("tab") or ["trend"])[0]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                self._send_json(_fetch_list(tab, is_adult, cursor))
            elif u.path in ("/api/stream", "/api/thumb"):
                self._proxy((q.get("url") or [""])[0], force_image=(u.path == "/api/thumb"))
            elif u.path == "/api/tasks":
                with _tasks_lock:
                    self._send_json(dict(_tasks))
            elif u.path.startswith("/api/user/") and u.path.endswith("/casts"):
                # /api/user/{user_id}/casts
                user_id = u.path[len("/api/user/"):-len("/casts")]
                is_adult = (q.get("is_adult") or ["true"])[0]
                cursor = (q.get("cursor") or [None])[0]
                self._send_json(_fetch_user_casts(user_id, is_adult, cursor))
            else:
                self.send_error(404)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    # ---------- POST ----------
    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/download":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            cast = body.get("cast")
            if not cast:
                self._send_json({"error": "缺少 cast 数据"}, status=400)
                return
            task_id = _start_download(cast, os.getcwd())
            self._send_json({"task_id": task_id})
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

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
        headers = dict(dl.HEADERS)
        headers.setdefault("Referer", "https://otobanana.com/")
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        try:
            # 图片请求不用 stream，完整下载后再发送，确保数据完整性
            upstream = dl.SESSION.get(url, headers=headers, stream=not force_image, timeout=dl.TIMEOUT)
        except Exception as e:
            print(f"[proxy] 请求失败: {url[:120]} — {e}")
            self.send_error(502, str(e))
            return

        # ---- 图片：完整下载后发送 ----
        if force_image:
            upstream_ct = upstream.headers.get("Content-Type", "")
            try:
                data = upstream.content
            except Exception as e:
                print(f"[proxy] 图片读取失败: {url[:120]} — {e}")
                upstream.close()
                self.send_error(502, str(e))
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
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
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
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"OTOBANANA 预览服务已启动: http://127.0.0.1:{PORT}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
