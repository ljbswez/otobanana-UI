# -*- coding: utf-8 -*-
"""OTOBANANA 音频下载工具

支持两种链接:
1. 单个音频页:  https://otobanana.com/voiceposts/{id}  (也兼容 /posts/{id}、旧版 /deep/cast/{id})
2. 作者主页:    https://otobanana.com/users/{user_id}  (也兼容旧版 /deep/user/{user_id}/cast)
   会批量下载该作者的全部音频,并按作者名分类保存到 ../../AAA_water。
"""

import hashlib
import os
import re
import socket
import sys
import threading
from urllib.parse import quote, urlparse

import requests

# Windows 控制台默认 GBK,遇 emoji/特殊字符会抛 UnicodeEncodeError,
# 改用 errors="replace" 保证任何标题都能正常打印
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")

# 请求头:模拟浏览器访问,避免被服务器拒绝
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}
# 请求超时时间(秒)
TIMEOUT = 30

# 下载相关配置
CHUNK_SIZE = 256 * 1024  # 流式下载分块大小(256KB),避免大文件一次性占满内存
RETRIES = 3              # 单文件下载失败重试次数(配合断点续传,重试从断点继续)

_print_lock = threading.Lock()


def get_download_dir():
    """相对于项目目录定位音频库,不依赖启动时的工作目录。"""
    base = os.path.dirname(os.path.abspath(__file__))
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        # PyInstaller 默认将 exe 输出到项目的 dist 子目录。
        if os.path.basename(base).lower() == "dist":
            base = os.path.dirname(base)
    return os.path.abspath(os.path.join(base, "..", "..", "AAA_water"))


def _safe_print(msg):
    """并发环境下保证打印不交错"""
    with _print_lock:
        print(msg)


def _proxy_alive(proxy):
    """检查代理地址是否真的在监听(TCP 握手),避免代理残留导致全部请求失败"""
    try:
        parsed = urlparse(proxy)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=2):
            return True
    except Exception:
        return False


def get_working_proxy():
    """探测可用的 HTTP 代理,返回 {'http': ..., 'https': ...};无可用代理返回 None(直连)。

    依次检查环境变量代理和 Windows 系统代理(注册表),
    只采用当前真正可连通的代理,避免代理软件未运行却仍走代理导致报 ProxyError。
    """
    candidates = []
    # 1) 环境变量中的代理(用户显式指定的优先)
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(key)
        if value and value not in candidates:
            candidates.append(value)
    # 2) Windows 注册表中的系统代理
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            if enable and server:
                if not server.lower().startswith(("http://", "https://")):
                    server = "http://" + server
                if server not in candidates:
                    candidates.append(server)
        except Exception:
            pass
    for proxy in candidates:
        if _proxy_alive(proxy):
            return {"http": proxy, "https": proxy}
    return None


# 全局会话:自动选择当前可用的代理(不可用则直连)
# trust_env=False 忽略环境变量代理,避免 7899 之类的旧端口残留覆盖真实代理
SESSION = requests.Session()
SESSION.trust_env = False
_working_proxy = get_working_proxy()
if _working_proxy:
    SESSION.proxies.update(_working_proxy)
    print(f"[网络] 使用代理: {_working_proxy['http']}")
else:
    print("[网络] 未检测到可用代理,将直连访问")

API_BASE = "https://otobanana.com"

# 兼容旧版链接前缀
CAST_URLS = (
    "https://otobanana.com/deep/cast/",
    "https://otobanana.com/general/cast/",
)
USER_URLS = (
    "https://otobanana.com/deep/user/",
    "https://otobanana.com/general/user/",
)


def extract(link):
    """解析链接,返回 (类型, id)。

    类型为 "cast" 表示单个音频,"user" 表示作者主页;
    支持新版 /voiceposts/{id}、/posts/{id}、/users/{user_id} 以及旧版 /deep|general/ 链接;
    无法识别时返回 None。
    """
    link = link.strip()
    parsed = urlparse(link)
    host = (parsed.hostname or "").lower()
    if parsed.scheme in ("http", "https") and host in ("otobanana.com", "www.otobanana.com"):
        path = parsed.path.strip("/")
        parts = [p for p in path.split("/") if p]
        # 新版单条音频: /voiceposts/{id} 或 /posts/{id}
        if len(parts) == 2 and parts[0] in ("voiceposts", "posts"):
            return "cast", parts[1]
        # 新版作者页: /users/{user_id} 或 /users/{user_id}/voiceposts 等子路径
        if len(parts) >= 2 and parts[0] == "users":
            return "user", parts[1]
        # 旧版单条音频: /deep/cast/{id} 或 /general/cast/{id}
        if len(parts) == 3 and parts[0] in ("deep", "general") and parts[1] == "cast":
            return "cast", parts[2]
        # 旧版作者投稿页: /deep/user/{user_id}/cast 或 /general/user/{user_id}/cast
        if len(parts) == 4 and parts[0] in ("deep", "general") and parts[1] == "user" and parts[3] == "cast":
            return "user", parts[2]
    return None


def format_duration(seconds):
    """将秒数格式化为 mm:ss 或 h:mm:ss。"""
    if seconds is None:
        return ""
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return ""
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def normalize_cast(item):
    """将 OTOBANANA 新版 VoicePost / Post 转换为内部统一 cast 结构。

    返回 None 表示非音频条目(如纯文字贴或直播)。
    已处于内部标准结构的数据会原样返回。
    """
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("post"), dict) and ("audio_url" in item or "post_ptr_id" in item):
        return item

    vp = item.get("voicePost") if isinstance(item.get("voicePost"), dict) else None
    voice = item.get("voice") if isinstance(item.get("voice"), dict) else None
    if vp is None and voice is None and "fallbackAudioUrl" not in item and "audioUrl" not in item:
        return None

    src = vp or item
    audio_url = src.get("fallbackAudioUrl") or (voice or {}).get("fallbackAudioUrl") or ""
    if not audio_url:
        candidate = src.get("audioUrl") or (voice or {}).get("audioUrl") or ""
        if candidate and not urlparse(candidate).path.lower().endswith(".m3u8"):
            audio_url = candidate

    author_obj = item.get("author") if isinstance(item.get("author"), dict) else {}
    author_gender = str(src.get("authorGender") or author_obj.get("gender") or item.get("authorGender") or "").lower()
    raw_cat = src.get("category")
    if isinstance(raw_cat, dict):
        category = str(raw_cat.get("slug") or "").lower()
    elif isinstance(raw_cat, str):
        category = raw_cat.lower()
    else:
        voice_cat = (voice or {}).get("category")
        category = str(voice_cat.get("slug") if isinstance(voice_cat, dict) else (voice_cat or "")).lower()

    user = {
        "id": src.get("authorId") or author_obj.get("id") or item.get("authorId") or "",
        "name": src.get("authorName") or author_obj.get("name") or "",
        "username": src.get("authorUsername") or author_obj.get("username") or "",
        "avatar_url": src.get("authorAvatarUrl") or author_obj.get("avatarUrl") or "",
        "gender": author_gender,
    }
    thumb = src.get("coverImageUrl") or (voice or {}).get("thumbnailUrl") or user["avatar_url"] or ""
    duration_seconds = src.get("durationSeconds")
    if duration_seconds is None and voice:
        duration_seconds = voice.get("durationSeconds")
    play_count = src.get("playCount")
    if play_count is None and voice:
        play_count = voice.get("playCount")
    like_count = src.get("likeCount")
    if like_count is None:
        like_count = item.get("likeCount")

    result = {
        "post_ptr_id": src.get("id") or item.get("id") or "",
        "audio_url": audio_url,
        "thumbnail_url": thumb,
        "duration_time": format_duration(duration_seconds),
        "score": None,
        "author_gender": author_gender,
        "category": category,
        "is_locked": bool(src.get("isLocked") or item.get("isLocked")),
        "audio_expires_at": src.get("fallbackAudioUrlExpiresAt") or src.get("audioUrlExpiresAt") or "",
        "post": {
            "title": src.get("title") or item.get("title") or "未命名",
            "text": item.get("body") or "",
            "play_count": play_count,
            "like_count": like_count,
            "comment_count": item.get("commentCount"),
            "gift_banana": item.get("giftTotal"),
            "user": user,
        },
    }
    if isinstance(item.get("isLiked"), bool):
        result["is_liked"] = item["isLiked"]
    elif isinstance(src.get("isLiked"), bool):
        result["is_liked"] = src["isLiked"]
    return result


def _legacy_sanitize(name):
    """过滤文件名中的非法字符(Windows 不允许 <>:"/\\|?* 及控制字符)"""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)


def sanitize(name, max_units=110):
    """生成 Windows 安全名称,保留合法符号,限制 UTF-16 长度。"""
    original = str(name)
    cleaned = _legacy_sanitize(original).rstrip(" .")
    if not cleaned:
        cleaned = "未命名_" + hashlib.sha256(original.encode("utf-8")).hexdigest()[:10]
    if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]", cleaned.split(".")[0].rstrip(), re.I):
        cleaned = "_" + cleaned
    if len(cleaned.encode("utf-16-le")) // 2 > max_units:
        suffix = "_" + hashlib.sha256(original.encode("utf-8")).hexdigest()[:10]
        cleaned = cleaned.encode("utf-16-le")[:(max_units - len(suffix)) * 2].decode(
            "utf-16-le", errors="ignore").rstrip(" .") + suffix
    return cleaned


def get_download_path(cast, base_dir):
    """所有下载及文件锁共用的路径规则。"""
    post = cast.get("post") or {}
    author_name = get_author_name(post)
    author = sanitize(author_name, max_units=70)
    # 旧版本已创建的合法长作者名目录继续复用。
    legacy_author = _legacy_sanitize(str(author_name)).rstrip(" .")
    if legacy_author and legacy_author == sanitize(author_name, max_units=255):
        legacy_dir = os.path.abspath(os.path.join(base_dir, legacy_author))
        if os.name == "nt" and not legacy_dir.startswith("\\\\?\\"):
            legacy_dir = "\\\\?\\UNC\\" + legacy_dir[2:] if legacy_dir.startswith("\\\\") else "\\\\?\\" + legacy_dir
        if os.path.isdir(legacy_dir):
            author = legacy_author
    title = sanitize(post.get("title") or "未命名")
    extension = get_extension(cast.get("audio_url") or "")
    path = os.path.abspath(os.path.join(base_dir, author, f"{title}.{extension}"))
    if os.name == "nt" and not path.startswith("\\\\?\\"):
        path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
    return path


def _verify_file(path, expected_size=None):
    """读取实际文件,拒绝空文件、缺失文件和长度不符的文件。"""
    with open(path, "rb") as file:
        size = os.fstat(file.fileno()).st_size
        if not file.read(1) or (expected_size is not None and size != expected_size):
            raise OSError(f"文件校验失败: 实际 {size} 字节, 预期 {expected_size} 字节")
    return size


class DownloadIndex:
    """单个任务内复用目录索引;命中后仍读取文件校验。"""

    def __init__(self):
        self.directories = {}

    def _directory(self, directory):
        stamp = os.stat(directory).st_mtime_ns
        cached = self.directories.get(directory)
        if cached is None or cached[0] != stamp:
            files = {}
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_file():
                        stem, _ = os.path.splitext(entry.name)
                        files.setdefault(os.path.normcase(stem), set()).add(entry.path)
            cached = (stamp, files)
            self.directories[directory] = cached
        return cached[1]

    def find(self, filepath, title):
        directory, filename = os.path.split(filepath)
        extensions = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".mp4", ".webm"}
        extensions.add(os.path.splitext(filename)[1].lower())
        titles = {os.path.splitext(filename)[0], _legacy_sanitize(str(title)).rstrip(" .")}
        candidates = {filepath}
        files = self._directory(directory)
        for stem in titles:
            candidates.update(files.get(os.path.normcase(stem), ()))
        for candidate in candidates:
            if os.path.splitext(candidate)[1].lower() not in extensions:
                continue
            try:
                _verify_file(candidate)
            except OSError:
                continue
            return candidate
        return None

    def record(self, filepath):
        directory, filename = os.path.split(filepath)
        cached = self.directories.get(directory)
        if cached is not None:
            files = cached[1]
            files.setdefault(os.path.normcase(os.path.splitext(filename)[0]), set()).add(filepath)
            self.directories[directory] = (os.stat(directory).st_mtime_ns, files)


def cast_key(cast):
    """成人/普通列表共用去重规则,无 ID 时按音频 URL 去重。"""
    cid = cast.get("post_ptr_id")
    return str(cid) if cid is not None else ("url:" + str(cast.get("audio_url") or ""))


def get_json(url):
    """发送 GET 请求并解析 JSON,失败时抛异常"""
    response = SESSION.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def get_extension(audio_url):
    """从音频 URL 中提取扩展名,避免 query 参数干扰"""
    path = urlparse(audio_url).path
    ext = os.path.splitext(path)[1]
    return ext[1:].lower() if re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", ext) else "mp3"


def get_author_name(post):
    """获取作者显示名,优先 name,回退 username"""
    user = post.get("user") or {}
    return user.get("name") or user.get("username") or "未知作者"


def download_cast(cast, base_dir, library=None, refresh_url=None):
    """下载单条 cast,返回 (是否成功, 提示信息)。

    cast 为 API 返回的单条数据,包含 post.title、post.user、audio_url 等字段。
    支持断点续传:先写入 xxx.part,中断后保留已下载部分;
    重试(或下次运行)时带 Range 头从断点继续,全部下完再改名为正式文件。
    当签名音频链接过期返回 403 且提供了 refresh_url 回调时,自动刷新链接并重试一次。
    """
    cast = normalize_cast(cast) or cast
    post = cast.get("post") or {}
    title = post.get("title") or "未命名"
    author = get_author_name(post)
    audio_url = cast.get("audio_url")
    if not audio_url:
        return False, f"[{author}] {title}: 没有音频链接"

    # 按作者名创建子目录,文件保存在 作者目录/标题.扩展名
    filepath = get_download_path(cast, base_dir)
    author_dir, filename = os.path.split(filepath)
    try:
        os.makedirs(author_dir, exist_ok=True)
    except OSError as e:
        return False, f"[{author}] {title}: 无法创建作者文件夹 ({e})"
    part_path = filepath + ".part"

    # 检索已有完整音频;同标题即使扩展名变化也跳过, .part 仍保留续传。
    library = library if library is not None else DownloadIndex()
    if library.find(filepath, title):
        return True, f"[{author}] {title}: 已存在,跳过"

    downloaded = os.path.getsize(part_path) if os.path.exists(part_path) else 0
    refreshed = False
    for attempt in range(1, RETRIES + 1):
        try:
            downloaded = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
            headers = dict(HEADERS)
            headers["Accept-Encoding"] = "identity"
            if downloaded:
                headers["Range"] = f"bytes={downloaded}-"
            with SESSION.get(audio_url, headers=headers, timeout=TIMEOUT, stream=True) as response:
                if response.status_code == 403 and refresh_url and not refreshed:
                    refreshed = True
                    new_url = refresh_url(cast)
                    if new_url:
                        audio_url = new_url
                        continue
                if response.status_code == 416:
                    # 仅当服务器总长度与本地文件一致才视为完成。
                    match = re.fullmatch(r"bytes \*/(\d+)", response.headers.get("Content-Range", ""))
                    if not match:
                        raise OSError("服务器未提供可验证的完整文件长度")
                    expected_size = int(match.group(1))
                    _verify_file(part_path, expected_size)
                    os.replace(part_path, filepath)
                    _verify_file(filepath, expected_size)
                    library.record(filepath)
                    return True, f"[{author}] {title} -> {filepath}"
                response.raise_for_status()
                # 206=服务器支持断点续传,追加写入;200=忽略 Range,从头写
                mode = "ab" if (response.status_code == 206 and downloaded) else "wb"
                length = response.headers.get("Content-Length")
                expected_size = (downloaded if mode == "ab" else 0) + int(length) if length else None
                if response.status_code == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match.group(1)) != (downloaded if mode == "ab" else 0):
                        raise OSError("服务器续传范围不匹配")
                    expected_size = int(match.group(3))
                if mode == "wb":
                    downloaded = 0
                with open(part_path, mode) as file:
                    for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                        if chunk:
                            file.write(chunk)
                            downloaded += len(chunk)
            actual_size = _verify_file(part_path, expected_size)
            os.replace(part_path, filepath)
            _verify_file(filepath, actual_size)
            library.record(filepath)
            return True, f"[{author}] {title} -> {filepath}"
        except Exception as e:
            if attempt < RETRIES:
                continue  # 下一轮带新 Range 从断点继续
            hint = f" 已下载 {downloaded / 1024 / 1024:.1f}MB,重新运行可续传" if downloaded else ""
            return False, f"[{author}] {title}: 下载失败 ({e}){hint}"


def fetch_post_audio_url(post_id):
    """重新拉取单条作品详情以获取最新签名音频直链。"""
    if not post_id:
        return ""
    try:
        raw = get_json(f"{API_BASE}/api/posts/{quote(str(post_id), safe='')}")
        cast = normalize_cast(raw)
        return (cast or {}).get("audio_url") or ""
    except Exception:
        return ""


def fetch(cast_id):
    """下载单个音频"""
    try:
        raw = get_json(f"{API_BASE}/api/posts/{quote(str(cast_id), safe='')}")
        cast = normalize_cast(raw)
        if not cast:
            print("该链接不是可下载的音频作品")
            return
        ok, msg = download_cast(cast, get_download_dir())
        print(msg)
    except Exception as e:
        print(f"获取音频信息失败: {e}")


def fetch_user_casts(user_id):
    """逐页读取作者作品,逐个下载并校验落盘。"""
    successes = 0
    skipped = 0
    failures = 0
    seen_ids = set()
    library = DownloadIndex()
    base_dir = get_download_dir()
    print("逐个下载: 每个作品保存并校验后再继续下一个。")
    cursor = None
    seen_cursors = set()
    while cursor not in seen_cursors:
        seen_cursors.add(cursor)
        url = f"{API_BASE}/api/posts?author={quote(str(user_id), safe='')}&postType=voice"
        if cursor:
            url += f"&cursor={quote(str(cursor), safe='')}"
        try:
            data = get_json(url)
        except Exception as e:
            print(f"获取投稿列表失败: {e}")
            break
        raw_items = data.get("results") or data.get("items") or data.get("data") or []
        if not raw_items:
            break
        for raw in raw_items:
            cast = normalize_cast(raw)
            if not cast or not cast.get("audio_url"):
                continue
            cast_id = cast_key(cast)
            if cast_id in seen_ids:
                continue
            seen_ids.add(cast_id)
            try:
                ok, msg = download_cast(
                    cast, base_dir, library,
                    refresh_url=lambda c: fetch_post_audio_url(c.get("post_ptr_id")),
                )
            except Exception as e:
                ok, msg = False, f"下载异常: {e}"
            _safe_print(msg)
            if ok and msg.endswith(": 已存在,跳过"):
                skipped += 1
            elif ok:
                successes += 1
            else:
                failures += 1
        nxt = data.get("next") or data.get("nextCursor") or data.get("next_cursor")
        if not nxt or nxt == cursor:
            break
        cursor = nxt
    print(f"\n处理完成: 新下载 {successes} 个, 已存在跳过 {skipped} 个, 失败 {failures} 个")


def main():
    """主循环:等待用户输入链接,支持 q 退出"""
    while True:
        link = input("请输入链接(输入 q 退出): ").strip()
        if link.lower() in ("q", "quit", "exit"):
            print("再见!")
            break
        result = extract(link)
        if result is None:
            print("无法识别的链接,请粘贴 OTOBANANA 的音频页或作者投稿页链接")
            continue
        kind, path = result
        if kind == "cast":
            fetch(path)
        else:
            fetch_user_casts(path)


if __name__ == "__main__":
    print("OTOBANANA 音频下载工具")
    print("支持: 单个音频链接 / 作者投稿页链接(批量下载全部音频)")
    print(f"文件将按作者名分类保存到 {get_download_dir()}\n")
    main()
