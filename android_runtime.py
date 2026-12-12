"""Explicit Android bootstrap: no platform imports or side effects on desktop."""

import os
import threading
from http.server import ThreadingHTTPServer

_server = None
_lock = threading.Lock()


def cancel_login():
    import preview
    with preview._auth_lock:
        preview._auth_epoch += 1


def accept_credentials(text):
    """Validate native QR/file imports without passing credentials to JavaScript."""
    import preview
    import requests
    if not preview._LOCAL_SESSION_SECRET or not isinstance(text, str) or len(text.encode("utf-8")) > 16384:
        return {"ok": False, "message": "登录文件无效或本地服务未就绪"}
    with preview._auth_lock:
        epoch = preview._auth_epoch
    try:
        access, refresh, device, single = preview._parse_manual_credentials({"credential": text})
        if not (access or refresh):
            raise ValueError("Missing session cookies")
        try:
            preview._accept_session_cookies(access, refresh, device, expected_epoch=epoch)
        except preview.AuthRequiredError:
            if not single:
                raise
            preview._accept_session_cookies("", access, device, expected_epoch=epoch)
        return {"ok": True, "message": "账号已连接"}
    except preview.AuthRequiredError:
        return {"ok": False, "message": "原站登录状态无效或操作已取消，请在电脑重新登录后再配对"}
    except requests.RequestException:
        return {"ok": False, "message": "手机已收到登录信息，但无法连接原站验证。请检查手机网络后重新配对"}
    except Exception:
        return {"ok": False, "message": "验证未完成，请检查网络和新版登录文件；原有账号已保留"}


def begin_google():
    import android_oauth
    import preview
    if not preview._LOCAL_SESSION_SECRET:
        raise RuntimeError("Android runtime is not ready")
    return android_oauth.begin(preview._credential_file)


def finish_google(uri):
    import android_oauth
    import preview
    if not preview._LOCAL_SESSION_SECRET:
        return {"ok": False, "message": "本地服务尚未就绪"}
    return android_oauth.finish(uri, preview._credential_file)


def start(asset_dir, download_dir, credential_file, secret, cipher):
    """Start the loopback server once; Java owns the process and session cookie."""
    global _server
    with _lock:
        if not secret or len(secret) < 32:
            raise ValueError("A strong local session secret is required")
        import credential_store
        import preview
        if _server is not None:
            preview._LOCAL_SESSION_SECRET = secret
            return _server.server_address[1]

        # Java uses base64 strings across the bridge, avoiding signed byte arrays.
        import base64
        credential_store.configure_cipher(
            lambda data: base64.b64decode(str(cipher.encrypt(base64.b64encode(data).decode("ascii")))),
            lambda data: base64.b64decode(str(cipher.decrypt(base64.b64encode(data).decode("ascii")))),
        )
        os.makedirs(download_dir, exist_ok=True)
        preview._HERE = os.path.abspath(asset_dir)
        preview._CLI_DOWNLOAD_DIR = os.path.abspath(download_dir)
        preview._credential_file = os.path.abspath(credential_file)
        preview._LOCAL_SESSION_SECRET = secret
        preview._PASSWORD = ""
        preview._load_credential()
        server = ThreadingHTTPServer(("127.0.0.1", 0), preview.Handler)
        server.daemon_threads = True
        preview.PORT = server.server_address[1]
        threading.Thread(target=server.serve_forever, name="android-http", daemon=True).start()
        _server = server
        return preview.PORT
