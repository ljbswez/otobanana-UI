"""Local fixture server for the browser smoke test; never calls OTOBANANA."""
import io
import base64
from pathlib import Path
import sys
import tempfile
import threading
import time
import wave
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preview

logged_in = False
following_scenario = False
stats_lock = threading.Lock()
stats = {"active": 0, "maximum": 0, "calls": {}}
search_calls = {}
user_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
author = {"id": user_id, "name": "测试作者 ✨", "username": "fixture", "bio": "离线浏览器测试", "is_followed": True}
casts = [{"post_ptr_id": str(i), "audio_url": f"https://media.otobanana.com/{i}.wav", "post": {"title": f"测试作品 {i}", "user": author, "text": "#ASMR ＃耳かき #asmr"}, "duration_time": "0:20"} for i in range(18)]
audio = io.BytesIO()
with wave.open(audio, "wb") as wav:
    wav.setnchannels(1)
    wav.setsampwidth(2)
    wav.setframerate(8000)
    wav.writeframes(b"\0\0" * 8000 * 20)
audio_bytes = audio.getvalue()


class Response:
    status_code = 200
    headers = {"Content-Length": str(len(audio_bytes))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        for offset in range(0, len(audio_bytes), 32000):
            time.sleep(0.08)
            yield audio_bytes[offset:offset + 32000]


def fetch_list(tab, is_adult, cursor):
    if tab == "new":
        time.sleep(0.4)
    data = casts if tab not in ("timeline", "likes") else [{"cast": cast, "user": author} for cast in casts]
    return {"data": data, "next_cursor": None}


preview.dl.SESSION.get = lambda *args, **kwargs: Response()
preview._ensure_access_token = lambda: logged_in
preview._fetch_list = fetch_list


def search_tags(name, is_adult, cursor):
    name = name.strip().lstrip("#＃").strip()
    key = (name, is_adult, cursor)
    search_calls[key] = search_calls.get(key, 0) + 1
    if name == "missing":
        raise preview.TagSearchError("找不到该标签，请检查标签拼写及大小写", 404, "tag_not_found")
    if name == "LOGIN" and not logged_in:
        raise preview.AuthRequiredError("请先登录后搜索")
    if name == "slow":
        time.sleep(0.35)
    if name == "RETRY" and cursor and search_calls[key] == 1:
        raise preview.TagSearchError("模拟网络故障，请重试")
    indexes = [] if name == "empty" else [0, 1] if not cursor else [1, 2]
    return {
        "tag": {"id": name, "name": name, "post_count": 3},
        "data": [{**casts[i], "post_ptr_id": f"search:{name}:{i}", "post": {**casts[i]["post"], "title": f"{name} {'成人' if is_adult == 'true' else '普通'} {i}"}} for i in indexes],
        "next_cursor": "older" if not cursor and indexes else None,
    }


preview._fetch_tag_search = search_tags
preview._fetch_user = lambda uid: author
def fetch_user_casts(uid, adult, cursor):
    if not following_scenario:
        return {"data": casts[:3], "next_cursor": None}
    key = f"{uid}:{adult}:{cursor or '-'}"
    with stats_lock:
        stats["active"] += 1
        stats["maximum"] = max(stats["maximum"], stats["active"])
        stats["calls"][key] = stats["calls"].get(key, 0) + 1
        attempt = stats["calls"][key]
    try:
        time.sleep(0.18)
        if uid == "retry-author" and attempt == 1:
            raise RuntimeError("offline retry scenario")
        if uid == "empty-author":
            return {"data": [], "next_cursor": None}
        indexes = range(8) if cursor is None else range(7, 10)
        return {
            "data": [{**casts[i], "post": {"title": f"{'成人' if adult == 'true' else '普通'}作品 {i}", "user": {}}, "thumbnail_url": "https://media.otobanana.com/fixture.png"} for i in indexes],
            "next_cursor": "older" if cursor is None else None,
        }
    finally:
        with stats_lock:
            stats["active"] -= 1


preview._fetch_user_casts = fetch_user_casts
preview._fetch_followees = lambda cursor: {
    "data": ([author, {**author, "id": "retry-author", "name": "重试作者", "username": "retry"}] if not cursor else [{**author, "id": "empty-author", "name": "空作者", "username": "empty"}]) if following_scenario else [author],
    "next_cursor": "2" if following_scenario and not cursor else None,
}
preview._follow_user = lambda uid, follow: True
preview._credential["user_id"] = user_id
preview._PASSWORD = ""


class Handler(preview.Handler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if urlparse(self.path).path == "/__fixture_stats":
            with stats_lock:
                self._send_json(stats)
            return
        if urlparse(self.path).path == "/api/thumb" and following_scenario:
            data = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/a9sAAAAASUVORK5CYII=")
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if urlparse(self.path).path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio_bytes)))
            self.end_headers()
            try:
                self.wfile.write(audio_bytes)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        super().do_GET()

    def do_POST(self):
        global logged_in, following_scenario
        path = urlparse(self.path).path
        if path == "/__fixture_following":
            following_scenario = True
            self._send_json({"ok": True})
            return
        if path == "/__fixture_shutdown":
            self._send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path in ("/api/login", "/api/logout"):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            logged_in = path == "/api/login"
            self._send_json({"user_id": user_id, "logged_in": logged_in})
            return
        super().do_POST()


with tempfile.TemporaryDirectory() as directory:
    preview._download_dir = lambda: directory
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print("FIXTURE_PORT=" + str(server.server_port), flush=True)
    server.serve_forever()
    server.server_close()
