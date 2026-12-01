"""Explicit Android bootstrap: no platform imports or side effects on desktop."""

import os
import threading
from http.server import ThreadingHTTPServer

_server = None
_lock = threading.Lock()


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
