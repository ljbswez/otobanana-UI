"""Offline integration checks for embedded startup and the native session boundary."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import android_runtime
import credential_store
import preview


class FakeCipher:
    # A reversible test double only; APK uses Android Keystore AES-GCM.
    def encrypt(self, value):
        return base64.b64encode(b"encrypted:" + base64.b64decode(value)).decode()

    def decrypt(self, value):
        raw = base64.b64decode(value)
        if not raw.startswith(b"encrypted:"):
            raise ValueError("Invalid ciphertext")
        return base64.b64encode(raw[len(b"encrypted:"):]).decode()


class AndroidRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for module, name in [(preview, "_HERE"), (preview, "_CLI_DOWNLOAD_DIR"),
                             (preview, "_credential_file"), (preview, "_LOCAL_SESSION_SECRET"),
                             (preview, "_PASSWORD"), (preview, "PORT"),
                             (credential_store, "_encrypt"), (credential_store, "_decrypt"),
                             (android_runtime, "_server")]:
            restore = patch.object(module, name, getattr(module, name))
            restore.start()
            self.addCleanup(restore.stop)
        self.secret = "offline-test-secret-" + "x" * 40
        self.path = os.path.join(self.temp.name, "session.dat")
        self.loader = patch.object(preview, "_load_credential")
        self.loader.start()
        self.addCleanup(self.loader.stop)
        port = android_runtime.start(preview._HERE, self.temp.name, self.path,
                                     self.secret, FakeCipher())
        self.base = "http://127.0.0.1:" + str(port)
        self.addCleanup(self.close_server)

    def close_server(self):
        android_runtime._server.shutdown()
        android_runtime._server.server_close()

    def request(self, path, cookie=None, method="GET", headers=None):
        values = dict(headers or {})
        if cookie is not None:
            values["Cookie"] = "otobanana_local=" + cookie
        return urlopen(Request(self.base + path, method=method, headers=values), timeout=3)

    def test_pages_assets_and_apis_reject_missing_or_wrong_cookie(self):
        for path in ["/", "/static/app.js", "/api/tasks", "/api/platform", "/api/android/google-status"]:
            for cookie in [None, "wrong"]:
                with self.subTest(path=path, cookie=cookie), self.assertRaises(HTTPError) as error:
                    self.request(path, cookie)
                self.assertEqual(error.exception.code, 401)
        with self.request("/", self.secret) as response:
            self.assertIn(b"/static/app.js", response.read())

    def test_cookie_does_not_bypass_origin_guard(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/tasks", self.secret, headers={"Origin": "https://evil.example"})
        self.assertEqual(error.exception.code, 403)

    def test_extension_bridge_is_disabled(self):
        for path, method in [("/api/bridge-challenge", "GET"), ("/api/bridge-login", "POST")]:
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.request(path, self.secret, method)
            self.assertEqual(error.exception.code, 403)

    def test_native_cipher_round_trip_is_used_instead_of_dpapi(self):
        with patch.object(credential_store, "_dpapi", side_effect=AssertionError("Desktop cipher")):
            credential_store.save(self.path, {"access_token": "private-test-value"})
            with open(self.path, "rb") as stream:
                self.assertTrue(stream.read().startswith(b"encrypted:"))
            self.assertEqual(credential_store.load(self.path), {"access_token": "private-test-value"})

    def test_service_restart_rotates_secret_without_starting_second_server(self):
        secret = "replacement-" + "y" * 40
        port = android_runtime.start(preview._HERE, self.temp.name, self.path, secret, FakeCipher())
        self.assertEqual(port, android_runtime._server.server_port)
        with self.assertRaises(HTTPError):
            self.request("/api/tasks", self.secret)
        with self.request("/api/tasks", secret) as response:
            self.assertEqual(response.status, 200)

    def test_weak_secret_is_rejected(self):
        with self.assertRaises(ValueError):
            android_runtime.start(preview._HERE, self.temp.name, self.path, "short", FakeCipher())


if __name__ == "__main__":
    unittest.main()
