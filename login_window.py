# -*- coding: utf-8 -*-
"""独立的原生登录窗口（基于 Windows Edge WebView2 / pywebview）。

由 preview.py 作为子进程启动，避免 GUI 主线程与 HTTP 服务线程冲突。
登录成功后通过标准输出匿名管道把 Cookie JSON 回传给父进程，不落盘、不写日志。
"""
import json
import os
import sys
import threading
import time
from urllib.parse import urlparse

LOGIN_URL = "https://otobanana.com/login"
RESULT_PREFIX = "OTOBANANA_LOGIN_RESULT:"
CANCEL_MARKER = "OTOBANANA_LOGIN_CANCELLED"
ERROR_PREFIX = "OTOBANANA_LOGIN_ERROR:"
_TARGET_COOKIES = ("access_token", "refresh_token", "device_id")


def _clean_cookie(value):
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if not cleaned or any(ord(c) < 32 or c in ";\r\n" for c in cleaned):
        return ""
    return cleaned


def _domain_matches(domain):
    host = str(domain or "").strip().lower().lstrip(".")
    return not host or host == "otobanana.com" or host.endswith(".otobanana.com")


def extract_auth_cookies(cookies):
    """从 pywebview get_cookies() 返回的 SimpleCookie / dict 列表中提取登录 Cookie。"""
    found = {}
    for item in cookies or []:
        if hasattr(item, "items"):
            for name, morsel in item.items():
                if name not in _TARGET_COOKIES:
                    continue
                if hasattr(morsel, "value"):
                    domain = morsel.get("domain", "") if hasattr(morsel, "get") else ""
                    if not _domain_matches(domain):
                        continue
                    val = _clean_cookie(morsel.value)
                elif isinstance(morsel, str):
                    val = _clean_cookie(morsel)
                else:
                    continue
                if val:
                    found[name] = val
    return found


def _is_otobanana_url(url):
    try:
        parsed = urlparse(str(url or ""))
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and host in ("otobanana.com", "www.otobanana.com")
    except Exception:
        return False


def run_login_window():
    """弹出原生登录窗口并在检测到登录 Cookie 后自动关闭并回传结果。"""
    try:
        import webview
    except Exception:
        return {"ok": False, "error": "当前环境未安装 pywebview，无法打开原生登录窗口"}

    state = {"result": None, "closed": False}
    closed_event = threading.Event()

    window = webview.create_window(
        "OTOBANANA 登录（登录成功后将自动关闭）",
        LOGIN_URL,
        width=500,
        height=740,
        min_size=(400, 560),
        resizable=True,
    )

    def on_closed():
        state["closed"] = True
        closed_event.set()

    window.events.closed += on_closed

    def watch(win):
        # 等待页面完成初次加载
        if closed_event.wait(1.0):
            return
        while not closed_event.is_set():
            try:
                current_url = win.get_current_url() or ""
                if _is_otobanana_url(current_url):
                    raw_cookies = win.get_cookies()
                    found = extract_auth_cookies(raw_cookies)
                    if found.get("access_token") or found.get("refresh_token"):
                        # 稍微等待 0.3 秒确保 refresh_token / access_token 均已写入
                        time.sleep(0.3)
                        try:
                            again = extract_auth_cookies(win.get_cookies())
                            found.update(again)
                        except Exception:
                            pass
                        state["result"] = found
                        try:
                            win.destroy()
                        except Exception:
                            pass
                        return
            except Exception:
                pass
            if closed_event.wait(0.7):
                return

    try:
        gui = "edgechromium" if os.name == "nt" else None
        webview.start(watch, window, gui=gui, private_mode=True)
    except Exception as error:
        return {"ok": False, "error": f"无法启动原生登录窗口（{type(error).__name__}）"}

    if state["result"]:
        return {"ok": True, "cookies": state["result"]}
    return {"ok": False, "cancelled": True}


def run_cli():
    """子进程入口：将结构化结果输出到父进程管道。"""
    outcome = run_login_window()
    out = sys.stdout
    if out is None:
        return 0 if outcome.get("ok") else 1
    if outcome.get("ok"):
        out.write(RESULT_PREFIX + json.dumps(outcome["cookies"], ensure_ascii=False) + "\n")
        out.flush()
        return 0
    if outcome.get("cancelled"):
        out.write(CANCEL_MARKER + "\n")
        out.flush()
        return 0
    out.write(ERROR_PREFIX + str(outcome.get("error") or "登录窗口启动失败") + "\n")
    out.flush()
    return 1


if __name__ == "__main__":
    sys.exit(run_cli())
