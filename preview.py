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
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# ---- 批量下载:勾选下载 / 作者页"下载全部" ----
_batch_pool = ThreadPoolExecutor(max_workers=4)  # 批量下载并发数
_batch_tasks = {}  # task_id -> {"status", "total", "done", "success", "failed", "current", "msg"}
_batch_lock = threading.Lock()

# 同一作品的文件级锁:防止单曲下载与批量下载并发写同一个 .part 文件造成损坏
_dl_locks = {}  # key -> [threading.Lock, last_used_ts, busy_count]
_dl_locks_guard = threading.Lock()


def _locked_download_cast(cast, base_dir):
    """带文件级互斥的 download_cast 包装。

    锁 key 对齐 download_cast 的真实落盘路径(作者目录/标题.ext),
    保证指向同一 .part 文件的下载串行执行。
    """
    post = cast.get("post", {}) or {}
    audio_url = cast.get("audio_url") or ""
    author = dl.get_author_name(post)
    title = post.get("title") or "未命名"
    ext = dl.get_extension(audio_url)
    key = f"{base_dir}\x00{dl.sanitize(author)}\x00{dl.sanitize(title)}\x00{ext}"
    with _dl_locks_guard:
        entry = _dl_locks.get(key)
        if entry is None:
            entry = [threading.Lock(), time.time(), 0]
            _dl_locks[key] = entry
        entry[2] += 1  # busy 计数:持锁期间禁止被 prune 清理
        lock = entry[0]
    try:
        with lock:
            with _dl_locks_guard:
                entry[1] = time.time()
            return dl.download_cast(cast, base_dir)
    finally:
        with _dl_locks_guard:
            entry[2] -= 1


def _prune_batch_tasks(keep=100):
    """只保留最近 keep 个已结束的批量任务,防止 /api/tasks 响应体无限增长。"""
    with _batch_lock:
        keys = [k for k, t in _batch_tasks.items() if t["status"] in ("done", "failed")]
        for k in keys[:-keep]:
            del _batch_tasks[k]
    # 顺带清理超过 1 小时未使用且当前无人持有的文件锁,防止锁表无限增长
    now = time.time()
    with _dl_locks_guard:
        stale = [k for k, (_, ts, busy) in _dl_locks.items() if busy == 0 and now - ts > 3600]
        for k in stale:
            del _dl_locks[k]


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
            ok, msg = _locked_download_cast(cast, base_dir)
        except Exception as e:
            ok, msg = False, f"下载异常: {e}"
        with _tasks_lock:
            _tasks[task_id] = {"status": "done" if ok else "failed", "msg": msg}

    _download_pool.submit(run)
    return task_id


def _fetch_all_user_casts(user_id, is_adult):
    """翻页拉取某个作者的全部作品,按 post_ptr_id 去重。

    is_adult: "true" / "false" / "all"(两档都拉,与命令行版一致)。
    某页失败时记入 errors 并停止该档翻页,已拉到的数据仍然可用。
    返回 (cast 列表, 错误信息列表)。
    """
    seen = {}
    errors = []
    flags = ("false", "true") if is_adult == "all" else (is_adult,)
    for flag in flags:
        cursor = None
        while True:
            try:
                data = _fetch_user_casts(user_id, flag, cursor)
            except Exception as e:
                errors.append(f"is_adult={flag} 拉取失败: {e}")
                break
            for cast in data.get("data", []):
                cid = cast.get("post_ptr_id")
                # 统一用字符串做去重 key(None 时退回 audio_url),避免 int/str 类型不一致导致重复
                key = str(cid) if cid is not None else ("n:" + str(cast.get("audio_url") or ""))
                seen.setdefault(key, cast)
            nxt = data.get("next_cursor")
            if not nxt or nxt == cursor:  # cursor 必须前进,防止 API 异常时无限翻页
                break
            cursor = nxt
    return list(seen.values()), errors


def _start_batch_download(user_id, casts, is_adult, base_dir):
    """启动批量下载任务,返回 task_id。

    两种模式:
    - casts 非空:下载给定的 cast 列表(作者页勾选下载)
    - casts 为空且 user_id 非空:自动翻页拉取该作者全部作品(下载全部)
    并发下载复用 dl.download_cast,自带断点续传、跳过已存在、按作者分目录。
    """
    task_id = f"batch-{int(time.time() * 1000)}-{threading.get_ident()}"
    with _batch_lock:
        _batch_tasks[task_id] = {
            "status": "running", "total": 0, "done": 0,
            "success": 0, "failed": 0, "current": "准备中...", "msg": "",
        }

    def run():
        items = list(casts) if casts else []
        errors = []
        if not items and user_id:
            try:
                items, errors = _fetch_all_user_casts(user_id, is_adult)
            except Exception as e:
                errors = [str(e)]
        total = len(items)
        with _batch_lock:
            t = _batch_tasks[task_id]
            t["total"] = total
            t["current"] = f"共 {total} 个音频" if total else ""
        if total == 0:
            with _batch_lock:
                _batch_tasks[task_id]["status"] = "failed"
                _batch_tasks[task_id]["msg"] = "没有可下载的音频" + (f" ({errors[0]})" if errors else "")
            _prune_batch_tasks()
            return
        futures = {_batch_pool.submit(_locked_download_cast, cast, base_dir): cast for cast in items}
        for future in as_completed(futures):
            try:
                ok, msg = future.result()
            except Exception as e:
                ok, msg = False, f"下载异常: {e}"
            with _batch_lock:
                t = _batch_tasks[task_id]
                t["done"] += 1
                if ok:
                    t["success"] += 1
                else:
                    t["failed"] += 1
                t["current"] = msg
                if t["done"] >= t["total"]:
                    t["status"] = "done"
                    tail = f"; 部分列表拉取失败: {errors[0]}" if errors else ""
                    t["msg"] = f"下载完成: 成功 {t['success']} 个, 失败 {t['failed']} 个{tail}"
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
                with _tasks_lock, _batch_lock:
                    self._send_json({**dict(_tasks), **dict(_batch_tasks)})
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
        if u.path == "/api/download":
            self._post_download()
        elif u.path == "/api/batch-download":
            self._post_batch_download()
        else:
            self.send_error(404)

    def _read_json_body(self, max_bytes=10 * 1024 * 1024):
        length = int(self.headers.get("Content-Length") or 0)
        if length > max_bytes:
            raise ValueError(f"请求体过大(>{max_bytes} 字节)")
        return json.loads(self.rfile.read(length) or b"{}")

    def _post_download(self):
        try:
            body = self._read_json_body()
            cast = body.get("cast")
            if not cast:
                self._send_json({"error": "缺少 cast 数据"}, status=400)
                return
            task_id = _start_download(cast, os.getcwd())
            self._send_json({"task_id": task_id})
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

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
            task_id = _start_batch_download(user_id, casts, is_adult, os.getcwd())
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
