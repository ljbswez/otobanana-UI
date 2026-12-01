"""Local authentication bridge regression tests; no OTOBANANA network calls."""

import json
import os
import tempfile
import threading
import time
import unittest
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import credential_store
import login_window
import preview
import requests


EXTENSION_ORIGIN = "chrome-extension://" + "a" * 32


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_path = preview._credential_file
        self.original_credential = preview._credential.copy()
        self.original_expired = preview._session_expired
        self.original_password = preview._PASSWORD
        preview._credential_file = os.path.join(self.temp.name, "session.dat")
        preview._PASSWORD = ""
        preview._credential.update({
            "auth_version": preview._SESSION_AUTH_VERSION,
            "refresh_token": "", "code_verifier": "", "access_token": "",
            "access_expires_at": 0, "device_id": "", "user_id": ""
        })
        preview._session_expired = False
        preview._apply_auth()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), preview.Handler)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)
        preview._credential_file = self.original_path
        preview._PASSWORD = self.original_password
        preview._credential.clear()
        preview._credential.update(self.original_credential)
        preview._session_expired = self.original_expired
        preview._apply_auth()
        preview._bridge_challenges.clear()
        self.temp.cleanup()

    def request(self, path, method="GET", body=None, origin=None, host=None):
        headers = {}
        if origin:
            headers["Origin"] = origin
        if host:
            headers["Host"] = host
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base + path, method=method, headers=headers,
                          data=json.dumps(body).encode() if body is not None else None)
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def challenge(self):
        status, data = self.request("/api/bridge-challenge", origin=self.base)
        self.assertEqual(status, 200)
        return data["challenge"]

    def test_sync_persists_and_logout_removes_credentials(self):
        challenge = self.challenge()
        body = {"challenge": challenge, "access_token": "private_access",
                "refresh_token": "private_refresh", "device_id": "dev-1"}
        with patch.object(preview, "_verify_session_cookies",
                          return_value=("auto-user-uuid", {"access_token": "rotated_access"})) as verify:
            status, data = self.request("/api/bridge-login", "POST", body, EXTENSION_ORIGIN)
        self.assertEqual((status, data["ok"], data["user_id"]), (200, True, "auto-user-uuid"))
        verify.assert_called_once_with("private_access", "private_refresh", "dev-1")
        with open(preview._credential_file, "rb") as stream:
            stored = stream.read()
        if os.name == "nt":
            self.assertNotIn(b"private_refresh", stored)
        loaded = credential_store.load(preview._credential_file)
        self.assertEqual(loaded["refresh_token"], "private_refresh")
        self.assertEqual(loaded["access_token"], "rotated_access")
        self.assertEqual(loaded["auth_version"], preview._SESSION_AUTH_VERSION)
        self.assertTrue(self.request("/api/auth-status")[1]["logged_in"])
        preview._credential.update({
            "auth_version": preview._SESSION_AUTH_VERSION,
            "refresh_token": "", "code_verifier": "", "access_token": "",
            "access_expires_at": 0, "device_id": "", "user_id": ""
        })
        preview._load_credential()
        self.assertEqual(preview._credential["refresh_token"], "private_refresh")
        self.assertEqual(preview._credential["user_id"], "auto-user-uuid")
        self.assertTrue(self.request("/api/auth-status")[1]["logged_in"])
        self.assertEqual(self.request("/api/logout", "POST")[0], 200)
        self.assertFalse(os.path.exists(preview._credential_file))
        self.assertFalse(self.request("/api/auth-status")[1]["logged_in"])

    def test_challenge_is_single_use_and_requires_trusted_origin(self):
        challenge = self.challenge()
        body = {"challenge": challenge, "refresh_token": "refresh"}
        self.assertEqual(self.request("/api/bridge-login", "POST", body, "http://127.0.0.1:1")[0], 403)
        with patch.object(preview, "_verify_session_cookies", return_value=("uid-1", {})):
            self.assertEqual(self.request("/api/bridge-login", "POST", body, EXTENSION_ORIGIN)[0], 200)
            self.assertEqual(self.request("/api/bridge-login", "POST", body, EXTENSION_ORIGIN)[0], 403)
        self.assertEqual(self.request("/api/bridge-challenge", host="remote.example")[0], 403)

    def test_same_origin_content_script_can_sync_but_other_ports_cannot(self):
        body = {"challenge": self.challenge(), "refresh_token": "refresh"}
        other_origin = "http://127.0.0.1:1"
        self.assertEqual(self.request("/api/bridge-login", "POST", body, other_origin)[0], 403)
        with patch.object(preview, "_verify_session_cookies", return_value=("uid-1", {})):
            status, data = self.request("/api/bridge-login", "POST", body, self.base)
        self.assertEqual((status, data["ok"]), (200, True))

    def test_failed_verification_keeps_previous_session(self):
        preview._credential["auth_version"] = preview._SESSION_AUTH_VERSION
        preview._credential["access_token"] = "old_access"
        preview._credential["refresh_token"] = "old_refresh"
        preview._apply_auth()
        body = {"challenge": self.challenge(), "refresh_token": "bad_refresh"}
        with patch.object(preview, "_verify_session_cookies", side_effect=ValueError("invalid")):
            self.assertEqual(self.request("/api/bridge-login", "POST", body, EXTENSION_ORIGIN)[0], 502)
        self.assertEqual(preview._credential["refresh_token"], "old_refresh")
        self.assertEqual(preview._credential["access_token"], "old_access")

    def test_manual_login_accepts_cookie_header_and_key_value_lines(self):
        with patch.object(preview, "_verify_session_cookies", return_value=("uid-cookie", {})) as verify:
            status, data = self.request(
                "/api/login", "POST",
                {"credential": "Cookie: access_token=at1; refresh_token=rt1; device_id=d1"},
                self.base,
            )
        self.assertEqual((status, data["ok"], data["user_id"]), (200, True, "uid-cookie"))
        verify.assert_called_once_with("at1", "rt1", "d1")

        with patch.object(preview, "_verify_session_cookies",
                          side_effect=[preview.AuthRequiredError("invalid"), ("uid-single", {})]) as verify:
            status, data = self.request("/api/login", "POST", {"credential": "only-refresh-val"}, self.base)
        self.assertEqual((status, data["ok"], data["user_id"]), (200, True, "uid-single"))
        self.assertEqual(verify.call_count, 2)

        curl_cmd = "curl 'https://otobanana.com/api/auth/me' -b 'access_token=at_curl; refresh_token=rt_curl; device_id=dev_curl'"
        with patch.object(preview, "_verify_session_cookies", return_value=("uid-curl", {})) as verify:
            status, data = self.request("/api/login", "POST", {"credential": curl_cmd}, self.base)
        self.assertEqual((status, data["ok"], data["user_id"]), (200, True, "uid-curl"))
        verify.assert_called_once_with("at_curl", "rt_curl", "dev_curl")

    def test_window_login_extracts_cookies_and_restricts_remote_access(self):
        c1 = SimpleCookie()
        c1["access_token"] = "at_win"
        c1["access_token"]["domain"] = ".otobanana.com"
        c2 = SimpleCookie()
        c2["refresh_token"] = "rt_win"
        c2["refresh_token"]["domain"] = "otobanana.com"
        c3 = SimpleCookie()
        c3["access_token"] = "evil_at"
        c3["access_token"]["domain"] = "evil.example"
        self.assertEqual(
            login_window.extract_auth_cookies([c1, c2, c3]),
            {"access_token": "at_win", "refresh_token": "rt_win"},
        )

        # Remote host cannot open native login window
        self.assertEqual(self.request("/api/window-login/start", "POST", {}, host="remote.example")[0], 403)
        self.assertEqual(self.request("/api/window-login/status", host="remote.example")[0], 403)

        # Localhost start spawns worker and saves verified session
        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        fake_proc.communicate.return_value = (
            'OTOBANANA_LOGIN_RESULT:{"access_token":"at_win","refresh_token":"rt_win","device_id":"d_win"}\n',
            "",
        )
        with patch.object(preview, "_window_login_available", return_value=True), \
                patch.object(preview.subprocess, "Popen", return_value=fake_proc), \
                patch.object(preview, "_verify_session_cookies", return_value=("uid-win", {})) as verify:
            status, data = self.request("/api/window-login/start", "POST", {}, self.base)
            self.assertEqual(status, 200)
            self.assertIn(data["phase"], ("waiting", "verifying", "success"))
            deadline = time.time() + 3
            while time.time() < deadline:
                _, st = self.request("/api/window-login/status", origin=self.base)
                if st["phase"] == "success":
                    break
                time.sleep(0.05)
        self.assertEqual(st["phase"], "success")
        self.assertTrue(st["ok"])
        self.assertEqual(st["user_id"], "uid-win")
        verify.assert_called_once_with("at_win", "rt_win", "d_win")
        self.assertTrue(self.request("/api/auth-status")[1]["logged_in"])

    def test_bridge_reports_network_failure_without_claiming_logout(self):
        body = {"challenge": self.challenge(), "refresh_token": "refresh"}
        with patch.object(preview, "_verify_session_cookies", side_effect=requests.exceptions.SSLError("tls")):
            status, data = self.request("/api/bridge-login", "POST", body, self.base)
        self.assertEqual(status, 502)
        self.assertIn("网络或代理", data["error"])

    def test_bridge_identifies_rejected_session(self):
        body = {"challenge": self.challenge(), "refresh_token": "refresh"}
        with patch.object(preview, "_verify_session_cookies",
                          side_effect=preview.AuthRequiredError("OTOBANANA 登录状态无效或已过期，请在原站重新登录后再同步")):
            status, data = self.request("/api/bridge-login", "POST", body, self.base)
        self.assertEqual(status, 401)
        self.assertIn("无效或已过期", data["error"])

    def test_token_exchange_retries_proxy_after_direct_tls_failure(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"access_token": "access", "expires_in": 3600}
        auth_session = MagicMock()
        auth_session.__enter__.return_value = auth_session
        auth_session.post.side_effect = [requests.exceptions.SSLError("tls"), response]
        with patch.object(preview.dl.SESSION, "proxies", {"https": "http://127.0.0.1:7897"}):
            with patch.object(preview.requests, "Session", return_value=auth_session):
                token, _, _ = preview._exchange_access_token("refresh", "verifier")
        self.assertEqual(token, "access")
        self.assertFalse(auth_session.trust_env)
        self.assertEqual(auth_session.post.call_count, 2)
        auth_session.proxies.update.assert_called_once_with({"https": "http://127.0.0.1:7897"})

    def test_token_exchange_uses_direct_connection_and_includes_empty_verifier(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"access_token": "access"}
        auth_session = MagicMock()
        auth_session.__enter__.return_value = auth_session
        auth_session.post.return_value = response
        with patch.object(preview.requests, "Session", return_value=auth_session):
            preview._exchange_access_token("refresh", "")
        self.assertFalse(auth_session.trust_env)
        self.assertEqual(auth_session.post.call_args.kwargs["data"]["code_verifier"], "")
        self.assertFalse(auth_session.post.call_args.kwargs["allow_redirects"])

    def test_token_exchange_rejects_redirect_response(self):
        response = MagicMock(status_code=302)
        auth_session = MagicMock()
        auth_session.__enter__.return_value = auth_session
        auth_session.post.return_value = response
        with patch.object(preview.requests, "Session", return_value=auth_session):
            with self.assertRaises(preview.AuthRequiredError):
                preview._request_oauth_token({"grant_type": "authorization_code"})
        response.json.assert_not_called()

    def test_authorization_code_is_not_retried_after_ambiguous_transport_failure(self):
        auth_session = MagicMock()
        auth_session.__enter__.return_value = auth_session
        auth_session.post.side_effect = requests.exceptions.SSLError("response lost")
        with patch.object(preview.dl.SESSION, "proxies", {"https": "http://127.0.0.1:7897"}), \
                patch.object(preview.requests, "Session", return_value=auth_session):
            with self.assertRaises(requests.exceptions.SSLError):
                preview._request_oauth_token({"grant_type": "authorization_code", "code": "private"})
        self.assertEqual(auth_session.post.call_count, 1)
        auth_session.proxies.update.assert_not_called()

    def test_token_error_keeps_only_standard_error_and_fixed_reason(self):
        response = requests.Response()
        response.status_code = 400
        response._content = b'{"error":"unauthorized_client","error_description":"invalid_redirect SECRET-CODE"}'
        error = preview.OAuthTokenError(response)
        self.assertEqual(error.oauth_error, "unauthorized_client")
        self.assertEqual(error.oauth_reason, "redirect_mismatch")
        self.assertNotIn("SECRET", str(error))
        response._content = b'{"error":"SECRET-TOKEN","error_description":"private account detail"}'
        error = preview.OAuthTokenError(response)
        self.assertEqual(error.oauth_error, "")
        self.assertNotIn("SECRET", str(error))

    def test_legacy_plaintext_file_is_migrated_and_marked_expired(self):
        if os.name != "nt":
            self.skipTest("DPAPI migration is Windows-specific")
        legacy = os.path.join(self.temp.name, "otobanana_token.json")
        with open(legacy, "w", encoding="utf-8") as stream:
            json.dump({"refresh_token": "legacy_refresh", "access_token": "legacy_access",
                       "access_expires_at": 9999999999}, stream)
        with patch.object(credential_store, "legacy_paths", return_value=[legacy]):
            preview._load_credential()
        self.assertFalse(os.path.exists(legacy))
        self.assertEqual(credential_store.load(preview._credential_file)["refresh_token"], "legacy_refresh")
        status_data = self.request("/api/auth-status")[1]
        self.assertFalse(status_data["logged_in"])
        self.assertTrue(status_data["expired"])


if __name__ == "__main__":
    unittest.main()
