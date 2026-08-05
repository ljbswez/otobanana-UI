# -*- coding: utf-8 -*-
"""OTOBANANA 音频下载工具

支持两种链接:
1. 单个音频页:  https://otobanana.com/deep/cast/{id}  (或 /general/cast/{id})
2. 作者投稿页:  https://otobanana.com/deep/user/{user_id}/cast  (或 /general/user/{user_id}/cast)
   会批量下载该作者的全部音频,并按作者名分类保存到当前目录。
"""

import os
import re
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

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
MAX_WORKERS = 4          # 批量下载时的并发数,可酌情调大(受代理节点带宽限制)

_print_lock = threading.Lock()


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

# 支持的链接前缀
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

    类型为 "cast" 表示单个音频,"user" 表示作者投稿页;
    无法识别时返回 None。
    """
    link = link.strip()
    # 单个音频页:/deep/cast/{id} 或 /general/cast/{id}
    for prefix in CAST_URLS:
        if link.startswith(prefix):
            return "cast", link[len(prefix):]
    # 作者投稿页:/deep/user/{user_id}/cast 或 /general/user/{user_id}/cast
    for prefix in USER_URLS:
        if link.startswith(prefix) and link.endswith("/cast"):
            return "user", link[len(prefix):-len("/cast")]
    return None


def sanitize(name):
    """过滤文件名中的非法字符(Windows 不允许 <>:"/\\|?* 及控制字符)"""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)


def get_json(url):
    """发送 GET 请求并解析 JSON,失败时抛异常"""
    response = SESSION.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def get_extension(audio_url):
    """从音频 URL 中提取扩展名,避免 query 参数干扰"""
    path = urlparse(audio_url).path
    ext = os.path.splitext(path)[1]
    return ext[1:] if ext else "mp3"


def get_author_name(post):
    """获取作者显示名,优先 name,回退 username"""
    user = post.get("user", {})
    return user.get("name") or user.get("username") or "未知作者"


def download_cast(cast, base_dir):
    """下载单条 cast,返回 (是否成功, 提示信息)。

    cast 为 API 返回的单条数据,包含 post.title、post.user、audio_url 等字段。
    支持断点续传:先写入 xxx.part,中断后保留已下载部分;
    重试(或下次运行)时带 Range 头从断点继续,全部下完再改名为正式文件。
    """
    post = cast.get("post", {})
    title = post.get("title") or "未命名"
    author = get_author_name(post)
    audio_url = cast.get("audio_url")
    if not audio_url:
        return False, f"[{author}] {title}: 没有音频链接"

    # 按作者名创建子目录,文件保存在 作者目录/标题.扩展名
    author_dir = os.path.join(base_dir, sanitize(author))
    os.makedirs(author_dir, exist_ok=True)
    filename = f"{sanitize(title)}.{get_extension(audio_url)}"
    filepath = os.path.join(author_dir, filename)
    part_path = filepath + ".part"

    # 已存在则跳过,避免重复下载
    if os.path.exists(filepath):
        return True, f"[{author}] {title}: 已存在,跳过"

    downloaded = os.path.getsize(part_path) if os.path.exists(part_path) else 0
    for attempt in range(1, RETRIES + 1):
        try:
            headers = dict(HEADERS)
            if downloaded:
                headers["Range"] = f"bytes={downloaded}-"
            with SESSION.get(audio_url, headers=headers, timeout=TIMEOUT, stream=True) as response:
                if response.status_code == 416:
                    # 请求范围超出文件末尾:说明 .part 已包含全部内容
                    os.replace(part_path, filepath)
                    return True, f"[{author}] {title} -> {filepath}"
                response.raise_for_status()
                # 206=服务器支持断点续传,追加写入;200=忽略 Range,从头写
                mode = "ab" if (response.status_code == 206 and downloaded) else "wb"
                if mode == "wb":
                    downloaded = 0
                with open(part_path, mode) as file:
                    for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                        if chunk:
                            file.write(chunk)
                            downloaded += len(chunk)
            os.replace(part_path, filepath)
            return True, f"[{author}] {title} -> {filepath}"
        except Exception as e:
            if attempt < RETRIES:
                continue  # 下一轮带新 Range 从断点继续
            hint = f" 已下载 {downloaded / 1024 / 1024:.1f}MB,重新运行可续传" if downloaded else ""
            return False, f"[{author}] {title}: 下载失败 ({e}){hint}"


def fetch(cast_path):
    """下载单个音频"""
    try:
        data = get_json(f"https://api.v2.otobanana.com/api/casts/{cast_path}")
        ok, msg = download_cast(data, ".")
        print(msg)
    except Exception as e:
        print(f"获取音频信息失败: {e}")


def fetch_user_casts(user_id):
    """批量下载某个作者的全部音频(并发下载)。

    is_adult 为 true 和 false 的内容都要获取(成人内容只在 true 时返回);
    响应中的 next_page_url 用于翻页,直到为 null。
    """
    successes = 0
    failures = 0
    seen_ids = set()  # 去重:成人/非成人列表可能重叠
    tasks = []  # 收集所有待下载的 cast
    for is_adult in ("false", "true"):
        url = f"https://api.v2.otobanana.com/api/users/{user_id}/casts?is_adult={is_adult}"
        while url:
            try:
                data = get_json(url)
            except Exception as e:
                print(f"获取投稿列表失败: {e}")
                break
            casts = data.get("data", [])
            if not casts:
                break
            for cast in casts:
                cast_id = cast.get("post_ptr_id")
                if cast_id in seen_ids:
                    continue
                seen_ids.add(cast_id)
                tasks.append(cast)
            url = data.get("next_page_url")  # 翻到下一页
    if not tasks:
        print("\n下载完成: 成功 0 个, 失败 0 个")
        return
    print(f"共 {len(tasks)} 个音频,开始并发下载(并发 {MAX_WORKERS} 个)...")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(download_cast, cast, ".") for cast in tasks]
        for future in as_completed(futures):
            ok, msg = future.result()
            _safe_print(msg)
            if ok:
                successes += 1
            else:
                failures += 1
    print(f"\n下载完成: 成功 {successes} 个, 失败 {failures} 个")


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
    print("文件将按作者名分类保存到当前目录\n")
    main()
