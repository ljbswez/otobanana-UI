# -*- coding: utf-8 -*-
"""OTOBANANA 应用入口 —— 启动本地服务并自动打开浏览器。

PyInstaller 打包此文件为 exe(--noconsole)后,双击即可使用:
服务在后台线程运行,默认浏览器自动打开 http://127.0.0.1:端口。
"""
import os
import shutil
import socket
import sys
import threading
import time
import webbrowser

# 子进程原生登录窗口模式:在打开日志文件或启动 HTTP 服务之前直接进入 WebView 登录窗口,
# 确保登录凭证仅通过父子进程匿名管道回传,绝不写入 server.log。
if "--login-window" in sys.argv:
    import login_window
    sys.exit(login_window.run_cli())

# PyInstaller --noconsole 下 sys.stdout/stderr 为 None,main.py 顶层 print 会抛
# AttributeError 导致启动即崩溃;改为写入本地日志文件(失败则回退 os.devnull)。
def _open_app_log():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    log_dir = os.path.join(base, "OtobananaApp")
    log_path = os.path.join(log_dir, "server.log")
    try:
        os.makedirs(log_dir, exist_ok=True)
        mode = "w" if (os.path.isfile(log_path) and os.path.getsize(log_path) > 1024 * 1024) else "a"
        return open(log_path, mode, encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return open(os.devnull, "w", encoding="utf-8")


if sys.stdout is None or sys.stderr is None:
    _log_stream = _open_app_log()
    if sys.stdout is None:
        sys.stdout = _log_stream
    if sys.stderr is None:
        sys.stderr = _log_stream

import preview


def _install_extension_files():
    """Keep unpacked extension files in a stable location for the one-file exe."""
    if not getattr(sys, "frozen", False):
        return
    source = os.path.join(preview._resource_dir(), "chrome-extension")
    if not os.path.isdir(source):
        return
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    target = os.path.join(base, "OtobananaApp", "chrome-extension")
    try:
        shutil.copytree(source, target, dirs_exist_ok=True)
    except OSError as error:
        print(f"无法准备 Chrome 扩展文件: {error}")


def _wait_for_port(port, timeout=15):
    """轮询等待服务端口就绪,返回是否成功。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main():
    _install_extension_files()
    preview.SERVER_READY.clear()
    server_thread = threading.Thread(target=preview.main, daemon=True)
    server_thread.start()
    # 等待当前实例完成独占端口绑定再打开浏览器,防止连上残留旧进程
    if preview.SERVER_READY.wait(timeout=60):
        webbrowser.open(f"http://127.0.0.1:{preview.PORT}")
    else:
        print(f"服务启动超时,请手动打开 http://127.0.0.1:{preview.PORT}")
    try:
        server_thread.join()
    except KeyboardInterrupt:
        print("\n已退出")


if __name__ == "__main__":
    main()
