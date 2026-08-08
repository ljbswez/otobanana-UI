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
from urllib.parse import urlparse, parse_qs, quote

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
    "timeline": ("/api/timelines", False),   # 关注动态(需登录)
    "likes": ("/api/likes", False),          # 我的喜欢(需登录,实际路径 /api/users/{uuid}/likes)
}

# ---- 登录态(OTOBANANA 凭证) ----
# OTOBANANA 用 AWS Cognito + PKCE OAuth;谷歌登录后浏览器 cookie 里有
# otobanana_refresh_token / otobanana_code_verifier,可换取 access token 并自动续期。
_AWS_CLIENT_ID = "60l60r8dj9k48rjbi41e602bd1"
_AUTH_TOKEN_URL = "https://auth.prod.otobanana.com/oauth2/token"

# 两种凭证模式:
# 1. refresh 模式:refresh_token 非空,access token 过期自动换(谷歌登录推荐)
# 2. 静态模式:refresh_token 为空,直接用用户提供的 access token(过期需重新粘贴)
_credential = {"refresh_token": "", "code_verifier": "", "access_token": "", "access_expires_at": 0, "user_id": ""}
_credential_file = os.path.join(_HERE, "otobanana_token.json")
_auth_lock = threading.RLock()  # RLock:_ensure_access_token 内会嵌套 _apply_auth


class AuthRequiredError(Exception):
    """需要登录(或凭证失效)时抛出,接口返回 401。"""


def _apply_auth():
    """把当前 access token 写入全局会话;未登录则移除。"""
    with _auth_lock:
        if _credential.get("access_token"):
            dl.SESSION.headers["authorization"] = _credential["access_token"]
        else:
            dl.SESSION.headers.pop("authorization", None)


def _exchange_access_token(refresh_token, code_verifier):
    """用 refresh token 换 access token,返回 (access_token, expires_in, new_refresh_token)。"""
    data = {
        "grant_type": "refresh_token",
        "client_id": _AWS_CLIENT_ID,
        "refresh_token": refresh_token,
    }
    if code_verifier:
        data["code_verifier"] = code_verifier
    resp = dl.SESSION.post(_AUTH_TOKEN_URL, data=data, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    resp.raise_for_status()
    j = resp.json()
    return j.get("access_token"), j.get("expires_in"), j.get("refresh_token")


def _ensure_access_token():
    """确保 access token 有效;refresh 模式下过期自动续期。返回是否可用。"""
    with _auth_lock:
        if not _credential.get("refresh_token"):
            return bool(_credential.get("access_token"))
        if _credential.get("access_token") and _credential.get("access_expires_at", 0) > time.time():
            return True
        try:
            at, expires_in, new_rt = _exchange_access_token(
                _credential["refresh_token"], _credential.get("code_verifier") or "")
            if not at:
                print("[auth] 刷新 token 失败:响应无 access_token")
                return False
            _credential["access_token"] = at
            _credential["access_expires_at"] = time.time() + int(expires_in or 3500) - 60
            if new_rt:
                _credential["refresh_token"] = new_rt
            _save_credential()
            _apply_auth()
            return True
        except Exception as e:
            print(f"[auth] 刷新 token 失败: {e}")
            return False


def _save_credential():
    try:
        with open(_credential_file, "w", encoding="utf-8") as f:
            json.dump({k: _credential[k] for k in
                       ("refresh_token", "code_verifier", "access_token", "access_expires_at", "user_id")},
                      f, ensure_ascii=False)
        # 凭证文件含长期有效的 refresh token,尽量收紧权限(Unix 生效)
        try:
            os.chmod(_credential_file, 0o600)
        except Exception:
            pass
    except Exception as e:
        print(f"[auth] 保存凭证失败: {e}")


def _load_credential():
    if os.path.isfile(_credential_file):
        try:
            with open(_credential_file, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("refresh_token") or saved.get("access_token"):
                _credential["refresh_token"] = saved.get("refresh_token") or ""
                _credential["code_verifier"] = saved.get("code_verifier") or ""
                _credential["access_token"] = saved.get("access_token") or ""
                _credential["access_expires_at"] = saved.get("access_expires_at") or 0
                _credential["user_id"] = saved.get("user_id") or ""
                print("[auth] 已加载本地登录凭证")
            else:
                # 旧格式(credential/header_value):视为静态 access token
                old = (saved.get("credential") or saved.get("token")
                       or saved.get("header_value") or "")
                if old:
                    _credential["access_token"] = old
                    _credential["user_id"] = saved.get("user_id") or ""
                    print("[auth] 已加载旧格式登录凭证(静态 token)")
        except Exception:
            pass
    _apply_auth()


def _probe_token(cred):
    """探测静态 access token 是否有效(裸值或 Bearer 前缀)。返回 (ok, header_value)。"""
    for header in (cred, f"Bearer {cred}"):
        try:
            r = dl.SESSION.get(f"{API_BASE}/api/timelines?is_adult=true",
                               headers={**dl.HEADERS, "authorization": header}, timeout=dl.TIMEOUT)
            if r.status_code == 200:
                return True, header
        except Exception:
            continue
    return False, ""

_download_pool = ThreadPoolExecutor(max_workers=2)
_tasks = {}  # task_id -> {"status": "running|done|failed", "msg": ...}
_tasks_lock = threading.Lock()

# 代理转发(/api/stream、/api/thumb)只允许 OTOBANANA 相关域名,
# 防止登录后带 authorization 头的会话被跨站/SSRF 利用外泄凭证
_ALLOWED_PROXY_HOSTS = (
    "otobanana.com", "www.otobanana.com",
    "api.v2.otobanana.com", "api.v3.otobanana.com",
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


def _summarize(r):
    """把 API 响应压缩成脱敏摘要(状态码/结构/条数/首条标题),不暴露完整内容。"""
    s = {"status": r.status_code}
    try:
        j = r.json()
        s["keys"] = list(j.keys())[:10]
        data = j.get("data") or []
        s["data_len"] = len(data)
        if data:
            first = data[0]
            s["first_keys"] = list(first.keys())[:10]
            s["first_keys_all"] = list(first.keys())
            s["fields"] = {k: k in first for k in
                           ("audio_url", "thumbnail_url", "post", "user", "id", "post_ptr_id",
                            "cast_id", "duration_time", "score", "created_at")}
            post = first.get("post") or {}
            s["first_title"] = (post.get("title") or first.get("title") or "")[:40]
            s["first_has_audio"] = bool(first.get("audio_url"))
            cast_obj = first.get("cast") or {}
            user_obj = first.get("user") or {}
            if isinstance(cast_obj, dict):
                s["cast_keys"] = list(cast_obj.keys())[:14]
                s["cast_has_audio"] = bool(cast_obj.get("audio_url"))
                s["cast_has_thumbnail"] = bool(cast_obj.get("thumbnail_url"))
                s["cast_has_post"] = bool(cast_obj.get("post"))
                s["cast_title"] = str((cast_obj.get("post") or {}).get("title") or cast_obj.get("title") or "")[:40]
            else:
                s["cast_type"] = type(cast_obj).__name__
            if isinstance(user_obj, dict):
                s["user_keys"] = list(user_obj.keys())[:8]
            else:
                s["user_type"] = type(user_obj).__name__
    except Exception:
        s["raw"] = r.text[:300]
    return s


def _diagnose():
    """登录诊断:直接探测 timeline / likes,返回结构摘要,供排查"登录后无数据"。"""
    with _auth_lock:
        out = {
            "logged_in": bool(_credential.get("access_token")),
            "mode": "refresh" if _credential.get("refresh_token") else "static",
            "user_id": _credential.get("user_id") or "(未设置)",
            "has_refresh_token": bool(_credential.get("refresh_token")),
        }
    _ensure_access_token()
    try:
        r = dl.SESSION.get(f"{API_BASE}/api/timelines?is_adult=true",
                           headers=dl.HEADERS, timeout=dl.TIMEOUT)
        out["timeline"] = _summarize(r)
    except Exception as e:
        out["timeline"] = {"error": str(e)[:200]}
    uid = _credential.get("user_id")
    if uid:
        try:
            r = dl.SESSION.get(f"{API_BASE}/api/users/{uid}/likes?is_adult=true",
                               headers=dl.HEADERS, timeout=dl.TIMEOUT)
            out["likes"] = _summarize(r)
        except Exception as e:
            out["likes"] = {"error": str(e)[:200]}
    else:
        out["likes"] = {"error": "未设置主页 UUID(登录面板里填)"}
    return out


def _fetch_list(tab, is_adult, cursor):
    _ensure_access_token()
    path, force_adult = ENDPOINTS[tab]
    if force_adult:
        is_adult = "true"
    if tab == "likes":
        uid = _credential.get("user_id")
        if not uid:
            raise AuthRequiredError("我的喜欢页需要登录,并在登录面板填写你的主页 UUID")
        url = f"{API_BASE}/api/users/{uid}/likes?is_adult={is_adult}"
    else:
        url = f"{API_BASE}{path}?is_adult={is_adult}"
    if cursor:
        url += f"&cursor={cursor}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response) and _ensure_access_token():
        # 可能是 access token 过期:刷新后重试一次
        response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response):
        try:
            msg = response.json().get("message") or ""
        except Exception:
            msg = ""
        raise AuthRequiredError(f"需要登录:{msg}" if msg else "需要登录(凭证无效或已过期,请重新提取)")
    # 诊断:打印受保护 tab 的响应结构,便于排查"登录后无数据"
    if tab in ("timeline", "likes") and response.status_code == 200:
        try:
            _j = response.json()
            _first = _j.get("data") or []
            _inner = list(_first[0].keys())[:6] if _first else []
            print(f"[fetch] {tab} 200 keys={list(_j.keys())[:8]} data_len={len(_first)} first_keys={_inner}")
        except Exception:
            pass
    response.raise_for_status()  # 其余 400/5xx 原样上抛,不误报为登录问题
    data = response.json()
    # 兼容两种翻页格式
    if not data.get("next_cursor") and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        data["next_cursor"] = (qs.get("cursor") or [None])[0]
    return data


def _fetch_user_casts(user_id, is_adult, cursor):
    """获取某个作者的作品列表"""
    _ensure_access_token()
    url = f"{API_BASE}/api/users/{user_id}/casts?is_adult={is_adult}"
    if cursor:
        url += f"&cursor={cursor}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if response.status_code == 401 and _ensure_access_token():
        response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    response.raise_for_status()
    data = response.json()
    # 兼容两种翻页格式：部分API返回 next_page_url 而非 next_cursor
    if not data.get("next_cursor") and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        data["next_cursor"] = (qs.get("cursor") or [None])[0]
    return data


def _fetch_user(user_id):
    """获取用户详情(含 is_followed 关注状态)。"""
    _ensure_access_token()
    url = f"{API_BASE}/api/users/{user_id}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response) and _ensure_access_token():
        # 可能是 access token 过期:刷新后重试一次
        response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response):
        raise AuthRequiredError("需要登录(凭证无效或已过期,请重新提取)")
    response.raise_for_status()
    return response.json()


def _follow_user(user_id, follow):
    """关注(follow=True)/取关(follow=False)作者。"""
    _ensure_access_token()
    url = f"{API_BASE}/api/users/{user_id}/follow"
    response = dl.SESSION.request("POST" if follow else "DELETE", url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response) and _ensure_access_token():
        response = dl.SESSION.request("POST" if follow else "DELETE", url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response):
        raise AuthRequiredError("需要登录(凭证无效或已过期,请重新提取)")
    response.raise_for_status()
    return True


def _fetch_followees(cursor):
    """获取当前登录用户关注的作者列表(分页,按 Laravel 数字页码 page)。"""
    uid = _credential.get("user_id")
    if not uid:
        raise AuthRequiredError("需要登录,并在登录面板填写你的主页 UUID")
    _ensure_access_token()
    url = f"{API_BASE}/api/users/{uid}/followees"
    if cursor:
        url += f"?page={quote(str(cursor))}"
    response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response) and _ensure_access_token():
        response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
    if _is_auth_failure(response):
        raise AuthRequiredError("需要登录(凭证无效或已过期,请重新提取)")
    response.raise_for_status()
    data = response.json()
    # followees 用 Laravel 数字分页(next_page_url?page=N);统一映射为 next_cursor 供前端使用
    nxt = data.get("next_cursor")
    if not nxt and data.get("next_page_url"):
        parsed = urlparse(data["next_page_url"])
        qs = parse_qs(parsed.query)
        nxt = (qs.get("cursor") or qs.get("page") or [None])[0]
    data["next_cursor"] = nxt
    return data


def _fetch_followees_all():
    """一次性抓取全部关注作者(自动翻页合并,基于 last_page/next_page_url 判定)。"""
    uid = _credential.get("user_id")
    if not uid:
        raise AuthRequiredError("需要登录,并在登录面板填写你的主页 UUID")
    _ensure_access_token()
    all_users = []
    page = 1
    while True:
        url = f"{API_BASE}/api/users/{uid}/followees?page={page}"
        response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
        if _is_auth_failure(response) and _ensure_access_token():
            response = dl.SESSION.get(url, headers=dl.HEADERS, timeout=dl.TIMEOUT)
        if _is_auth_failure(response):
            raise AuthRequiredError("需要登录(凭证无效或已过期,请重新提取)")
        response.raise_for_status()
        data = response.json()
        all_users.extend(data.get("data") or [])
        last_page = data.get("last_page")
        if last_page is None:
            if not data.get("next_page_url"):
                break
        elif page >= int(last_page):
            break
        page += 1
        if page > 200:  # 安全上限,防止异常无限翻页
            print("[followees] 超过 200 页上限,停止翻页")
            break
    return {"data": all_users, "next_cursor": None, "total": len(all_users)}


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

    def _check_origin(self):
        """拒绝来自非本服务的跨站请求(浏览器 Origin/Referer 校验)。"""
        origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
        if not origin:
            return True  # 非浏览器请求(curl/脚本)放行
        try:
            host = (urlparse(origin).hostname or "").lower()
        except Exception:
            return False
        return host in ("127.0.0.1", "localhost")

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path != "/" and not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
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
            elif u.path == "/api/auth-status":
                with _auth_lock:
                    self._send_json({"logged_in": bool(_credential.get("access_token")),
                                     "user_id": _credential.get("user_id") or "",
                                     "mode": "refresh" if _credential.get("refresh_token") else "static"})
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
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except Exception as e:
            print(f"[error] GET {self.path}: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    # ---------- POST ----------
    def do_POST(self):
        if not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
        u = urlparse(self.path)
        if u.path == "/api/download":
            self._post_download()
        elif u.path == "/api/batch-download":
            self._post_batch_download()
        elif u.path == "/api/login":
            self._post_login()
        elif u.path == "/api/update-user":
            self._post_update_user()
        elif u.path == "/api/logout":
            self._post_logout()
        elif u.path.startswith("/api/user/") and u.path.endswith("/follow"):
            user_id = u.path[len("/api/user/"):-len("/follow")]
            if user_id and "/" not in user_id:
                self._post_follow(user_id)
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def _post_follow(self, user_id):
        try:
            _follow_user(user_id, True)
            self._send_json({"ok": True, "followed": True})
        except AuthRequiredError as e:
            self._send_json({"error": str(e)}, status=401)
        except Exception as e:
            print(f"[error] POST follow: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    # ---------- DELETE(取关等) ----------
    def do_DELETE(self):
        if not self._check_origin():
            self._send_json({"error": "跨站请求被拒绝"}, status=403)
            return
        u = urlparse(self.path)
        try:
            if u.path.startswith("/api/user/") and u.path.endswith("/follow"):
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
        except Exception as e:
            print(f"[error] DELETE {self.path}: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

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
            task_id = _start_batch_download(user_id, casts, is_adult, os.getcwd())
            self._send_json({"task_id": task_id})
        except Exception as e:
            print(f"[error] POST batch-download: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_login(self):
        """接收凭证并验证,支持两种模式:
        - refresh_token + code_verifier:谷歌登录,自动续期(推荐)
        - credential:直接给 access token(静态,过期需重新粘贴)
        """
        try:
            body = self._read_json_body()
            user_id = (body.get("user_id") or "").strip()
            refresh_token = (body.get("refresh_token") or "").strip()
            code_verifier = (body.get("code_verifier") or "").strip()
            if refresh_token:
                with _auth_lock:
                    _credential["refresh_token"] = refresh_token
                    _credential["code_verifier"] = code_verifier
                    _credential["access_token"] = ""
                    _credential["access_expires_at"] = 0
                    if user_id:
                        _credential["user_id"] = user_id
                if not _ensure_access_token():  # 立即换一次验证
                    with _auth_lock:
                        _credential["refresh_token"] = _credential["code_verifier"] = ""
                    _apply_auth()
                    self._send_json({"error": "refresh token 无效或已过期,请重新提取"}, status=401)
                    return
                _save_credential()
                self._send_json({"ok": True, "mode": "refresh", "user_id": _credential["user_id"]})
                return
            # 静态 access token
            cred = (body.get("credential") or body.get("token") or "").strip()  # 兼容旧字段名
            if not cred:
                self._send_json({"error": "缺少凭证"}, status=400)
                return
            ok, header = _probe_token(cred)
            if not ok:
                self._send_json({"error": "凭证无效或已过期,请重新提取"}, status=401)
                return
            with _auth_lock:
                _credential["refresh_token"] = ""
                _credential["code_verifier"] = ""
                _credential["access_token"] = header
                _credential["access_expires_at"] = 0
                if user_id:
                    _credential["user_id"] = user_id
            _apply_auth()
            _save_credential()
            self._send_json({"ok": True, "mode": "static", "user_id": _credential["user_id"]})
        except Exception as e:
            print(f"[error] POST login: {e}")
            self._send_json({"error": "内部错误,详见服务端日志"}, status=500)

    def _post_update_user(self):
        """已登录状态下单独更新主页 UUID(我的喜欢页需要)。"""
        try:
            body = self._read_json_body()
            uid = (body.get("user_id") or "").strip()
            with _auth_lock:
                if not (_credential.get("access_token") or _credential.get("refresh_token")):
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
        with _auth_lock:
            _credential["refresh_token"] = _credential["code_verifier"] = _credential["access_token"] = ""
            _credential["access_expires_at"] = 0
            _credential["user_id"] = ""
        _apply_auth()
        try:
            if os.path.isfile(_credential_file):
                os.remove(_credential_file)
        except Exception:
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
    _load_credential()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"OTOBANANA 预览服务已启动: http://127.0.0.1:{PORT}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
