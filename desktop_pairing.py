"""Short-lived, certificate-pinned LAN handoff. Never serves the desktop API."""
import datetime
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode, urlsplit

LIFETIME = 120


def private_addresses():
    candidates = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # Routing lookup only: no datagram is sent.
            candidates.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        candidates += [r[4][0] for r in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    result = []
    for value in candidates:
        address = ipaddress.ip_address(value)
        # Only RFC1918 addresses are reachable from ordinary home/office LANs.
        # ipaddress.is_private also includes benchmark, documentation and
        # link-local ranges (for example 198.18.0.1), which made the QR point
        # at a virtual adapter instead of the phone's Wi-Fi network.
        rfc1918 = (address in ipaddress.ip_network("10.0.0.0/8")
                   or address in ipaddress.ip_network("172.16.0.0/12")
                   or address in ipaddress.ip_network("192.168.0.0/16"))
        if rfc1918 and not address.is_loopback and not address.is_link_local and value not in result:
            result.append(value)
    return result


def certificate(address, directory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OTOBANANA pairing")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(seconds=30))
            .not_valid_after(now + datetime.timedelta(minutes=10))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path = os.path.join(directory, "certificate.pem")
    key_path = os.path.join(directory, "private.pem")
    for path, data in [(cert_path, cert.public_bytes(serialization.Encoding.PEM)),
                       (key_path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))]:
        with open(path, "wb") as stream:
            stream.write(data)
        os.chmod(path, 0o600)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path, key_path)
    return context, cert.fingerprint(hashes.SHA256()).hex()


class PairingServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        raw, address = self.socket.accept()
        raw.settimeout(5)
        try:
            return self.context.wrap_socket(raw, server_side=True), address
        except Exception:
            raw.close()
            raise


class PairingManager:
    def __init__(self, credential_provider):
        self.provider = credential_provider
        self.lock = threading.RLock()
        self.operation_lock = threading.RLock()
        self.server = self.timer = self.directory = None
        self.session = None

    def _stop_listener(self, expected=None):
        with self.lock:
            if expected is not None and self.session is not expected:
                return
            server, directory, timer = self.server, self.directory, self.timer
            self.server = self.directory = self.timer = None
        if timer:
            timer.cancel()
        if server:
            server.shutdown()
            server.server_close()
        if directory:
            directory.cleanup()

    def cancel(self, session_id=None):
        with self.operation_lock:
            with self.lock:
                if session_id is not None and (not self.session or self.session["id"] != session_id):
                    raise ValueError("配对已变化")
                if self.session and self.session["state"] not in ("completed", "expired"):
                    self.session["state"] = "cancelled"
            self._stop_listener()

    def _expire(self, expected):
        with self.lock:
            if self.session is not expected:
                return
            if self.session and self.session["state"] != "completed":
                self.session["state"] = "expired"
        self._stop_listener(expected)

    def status(self):
        with self.lock:
            if not self.session:
                return {"state": "idle"}
            s = self.session
            return {"id": s["id"], "state": s["state"], "device_name": s.get("device_name", ""),
                    "code": s.get("code", ""), "request_id": s.get("request_id", ""),
                    "expires_in": max(0, int(s["expires"] - time.monotonic()))}

    def approve(self, session_id, request_id):
        with self.lock:
            s = self.session
            if not s or s["id"] != session_id or s["expires"] <= time.monotonic() or s["state"] != "waiting" or s.get("request_id") != request_id:
                raise ValueError("配对请求已失效，请重新扫描二维码")
            s["state"] = "approved"
            return self.status()

    def start(self, address):
        with self.operation_lock:
            return self._start(address)

    def _start(self, address):
        if address not in private_addresses():
            raise ValueError("请选择本机可用的局域网地址")
        self.cancel()
        directory = tempfile.TemporaryDirectory(prefix="otobanana-pair-")
        try:
            context, fingerprint = certificate(address, directory.name)
            manager = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_POST(self):
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        if not 0 < length <= 4096:
                            raise ValueError()
                        data = json.loads(self.rfile.read(length))
                        status, body = manager.handle(urlsplit(self.path).path, self.headers.get("Authorization", ""), data)
                    except (ValueError, TypeError, UnicodeError):
                        status, body = 400, {"error": "无效配对请求"}
                    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    try:
                        self.wfile.write(payload)
                    except OSError:
                        pass

            server = PairingServer((address, 0), Handler)
            server.context = context
            session = {"id": secrets.token_urlsafe(18), "secret": secrets.token_urlsafe(32), "state": "ready",
                       "expires": time.monotonic() + LIFETIME}
            uri = "otobanana-app://pair?" + urlencode({"version": "1", "url": f"https://{address}:{server.server_port}",
                    "session": session["id"], "secret": session["secret"], "fingerprint": fingerprint})
            import qrcode
            from qrcode.image.svg import SvgPathImage
            qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
            qr.add_data(uri)
            qr.make(fit=True)
            svg = qr.make_image(image_factory=SvgPathImage).to_string(encoding="unicode")
            with self.lock:
                self.server, self.directory, self.session = server, directory, session
                threading.Thread(target=server.serve_forever, name="pairing-https", daemon=True).start()
                self.timer = threading.Timer(LIFETIME, lambda: self._expire(session))
                self.timer.daemon = True
                self.timer.start()
            return {**self.status(), "qr_svg": svg}
        except Exception:
            if "server" in locals():
                server.server_close()
            directory.cleanup()
            raise

    def handle(self, path, authorization, data):
        with self.lock:
            s = self.session
            if not isinstance(data, dict) or not s or not hmac.compare_digest(authorization, "Pair " + s["secret"]) or not hmac.compare_digest(str(data.get("session", "")), s["id"]):
                return 403, {"error": "配对信息无效"}
            if s["expires"] <= time.monotonic() or s["state"] in ("expired", "cancelled", "completed", "failed"):
                return 410, {"error": "二维码已失效，请在电脑重新生成"}
            nonce = data.get("device_nonce")
            if not isinstance(nonce, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", nonce):
                return 400, {"error": "无效设备信息"}
            if path == "/pair/request":
                if s["state"] == "ready":
                    name = data.get("device_name", "Android")
                    if not isinstance(name, str):
                        return 400, {"error": "无效设备信息"}
                    s.update(state="waiting", device_nonce=nonce, device_name="".join(c for c in name if ord(c) >= 32)[:80],
                             request_id=secrets.token_urlsafe(18), code=f"{secrets.randbelow(1000000):06d}")
                if s.get("device_nonce") != nonce:
                    return 409, {"error": "已有另一台设备请求配对，请重新生成二维码"}
                return 200, {"state": s["state"], "code": s["code"]}
            if s.get("device_nonce") != nonce:
                return 403, {"error": "设备校验失败"}
            if path == "/pair/complete" and s["state"] == "sent":
                s["state"] = "completed"
                timer = threading.Timer(.5, lambda: self._stop_listener(s))
                timer.daemon = True
                timer.start()
                return 200, {"ok": True}
            if path != "/pair/claim":
                return 404, {"error": "未知配对操作"}
            if s["state"] == "waiting":
                return 202, {"state": "waiting"}
            if s["state"] != "approved":
                return 409, {"error": "此二维码已使用，请重新生成"}
            s["state"] = "sending"  # Claim once, before releasing the lock.
            session = s
        try:
            credentials = self.provider()
        except Exception:
            with self.lock:
                session["state"] = "failed"
            return 409, {"error": "电脑账号已变更或失效，请重新连接账号后配对"}
        with self.lock:
            if self.session is not session or session["state"] != "sending" or session["expires"] <= time.monotonic():
                return 410, {"error": "配对已取消或过期"}
            session["state"] = "sent"
            return 200, {"credentials": credentials}
