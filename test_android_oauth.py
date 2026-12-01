"""Offline Google login regression tests. No browser or OTOBANANA calls."""
import base64
import hashlib
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

import android_oauth
import credential_store
import preview


class GoogleLoginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = os.path.join(self.temp.name, "session.dat")
        self.addCleanup(patch.stopall)
        # Only tests use this reversible cipher. APK uses Android Keystore.
        patch.object(credential_store, "_encrypt", lambda value: b"cipher:" + value[::-1]).start()
        patch.object(credential_store, "_decrypt", lambda value: value[7:][::-1]).start()
        patch.dict(preview._credential, {"access_token": "previous", "refresh_token": "old",
                    "user_id": "previous-user"}, clear=True).start()
        self.apply = patch.object(preview, "_apply_auth").start()
        self.save = patch.object(preview, "_save_credential", return_value=True).start()
        self.exchange = patch.object(preview, "_request_oauth_token", return_value={
                    "access_token": "new-private-access", "refresh_token": "new-private-refresh",
                    "expires_in": 3600}).start()
        self.user_id = "a1234567-1234-4234-8234-123456789012"
        self.session = MagicMock()
        self.session.post.return_value.status_code = 200
        self.session.get.return_value.status_code = 200
        self.session.get.return_value.json.return_value = {"username": self.user_id}
        patch.object(preview.dl, "SESSION", self.session).start()

    def begin(self):
        url = android_oauth.begin(self.path)
        self.query = parse_qs(urlsplit(url).query)
        self.pending = credential_store.load(self.path + ".oauth")
        return url

    def callback(self, **values):
        query = {"state": self.query["state"][0], "code": "private-one-time-code", **values}
        return android_oauth.CALLBACK + "?" + urlencode(query)

    def test_authorize_request_has_unique_state_and_s256_and_no_verifier(self):
        url = self.begin()
        self.assertEqual(urlsplit(url).netloc, "auth.prod.otobanana.com")
        self.assertEqual(self.query["identity_provider"], ["Google"])
        self.assertTrue(self.query["state"][0].startswith(android_oauth.STATE_PREFIX))
        self.assertEqual(self.query["redirect_uri"], [android_oauth.CALLBACK])
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.pending["verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(self.query["code_challenge"], [expected])
        self.assertNotIn(self.pending["verifier"], url)
        with open(self.path + ".oauth", "rb") as stream:
            self.assertNotIn(self.pending["verifier"].encode(), stream.read())
        self.assertNotEqual(parse_qs(urlsplit(android_oauth.begin(self.path)).query)["state"], self.query["state"])

    def test_success_initializes_site_and_saves_user_uuid_without_returning_tokens(self):
        self.begin()
        result = android_oauth.finish(self.callback(), self.path)
        self.assertTrue(result["ok"])
        self.assertNotIn("new-private", str(result))
        self.assertFalse(os.path.exists(self.path + ".oauth"))
        grant = self.exchange.call_args.args[0]
        self.assertEqual(grant["code_verifier"], self.pending["verifier"])
        self.assertEqual(grant["redirect_uri"], android_oauth.CALLBACK)
        self.assertEqual(preview._credential["user_id"], self.user_id)
        self.assertEqual(self.session.get.call_args.kwargs["headers"]["authorization"], "new-private-access")
        self.assertFalse(self.session.post.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.session.post.call_args.args[0], preview.API_BASE + "/api/googleSignin")
        self.assertGreater(preview._credential["access_expires_at"], time.time())

    def test_wrong_state_leaves_pending_and_existing_session_intact(self):
        self.begin()
        result = android_oauth.finish(self.callback(state="wrong"), self.path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "state_mismatch")
        self.exchange.assert_not_called()
        self.assertTrue(os.path.isfile(self.path + ".oauth"))
        self.assertEqual(preview._credential["access_token"], "previous")

    def test_callback_cannot_be_replayed(self):
        self.begin()
        callback = self.callback()
        self.assertTrue(android_oauth.finish(callback, self.path)["ok"])
        self.assertFalse(android_oauth.finish(callback, self.path)["ok"])
        self.exchange.assert_called_once()

    def test_expired_grant_is_rejected_and_removed(self):
        self.begin()
        with patch.object(android_oauth.time, "time", return_value=self.pending["expires"] + 1):
            self.assertFalse(android_oauth.finish(self.callback(), self.path)["ok"])
        self.exchange.assert_not_called()
        self.assertFalse(os.path.exists(self.path + ".oauth"))

    def test_provider_denial_is_consumed_and_not_echoed(self):
        self.begin()
        result = android_oauth.finish(self.callback(error="private-detail"), self.path)
        self.assertFalse(result["ok"])
        self.assertNotIn("private-detail", str(result))
        self.assertFalse(os.path.exists(self.path + ".oauth"))
        self.exchange.assert_not_called()

    def test_callback_host_path_and_duplicate_query_are_rejected(self):
        self.begin()
        for callback in [self.callback().replace("otobanana.com", "otobanana.com.evil.example"),
                         self.callback().replace("https://", "http://"),
                         self.callback().replace("/google/", "/signin/"),
                         self.callback() + "&state=other", self.callback() + "#fragment"]:
            with self.subTest(callback=callback):
                self.assertFalse(android_oauth.finish(callback, self.path)["ok"])
        self.exchange.assert_not_called()

    def test_site_failure_does_not_replace_existing_login(self):
        self.begin()
        self.session.post.return_value.status_code = 403
        self.assertFalse(android_oauth.finish(self.callback(), self.path)["ok"])
        self.assertEqual(preview._credential["access_token"], "previous")
        self.save.assert_not_called()

    def test_storage_failure_restores_existing_login(self):
        self.begin()
        self.save.return_value = False
        self.assertFalse(android_oauth.finish(self.callback(), self.path)["ok"])
        self.assertEqual(preview._credential["access_token"], "previous")
        self.assertEqual(preview._credential["user_id"], "previous-user")

    def test_network_errors_are_redacted_and_grant_is_consumed(self):
        self.begin()
        self.exchange.side_effect = RuntimeError("SECRET-MUST-NOT-LEAK")
        result = android_oauth.finish(self.callback(), self.path)
        self.assertFalse(result["ok"])
        self.assertNotIn("SECRET", str(result))
        self.assertFalse(os.path.exists(self.path + ".oauth"))

    def test_early_callback_does_not_consume_pending_grant(self):
        self.begin()
        result = android_oauth.finish(self.callback(code=""), self.path)
        self.assertFalse(result["ok"])
        self.assertTrue(os.path.isfile(self.path + ".oauth"))
        self.assertEqual(android_oauth.status()["code"], "code_missing")
        self.exchange.assert_not_called()

    def test_stage_and_http_status_are_reported_without_provider_details(self):
        import requests
        self.begin()
        response = MagicMock(status_code=400)
        self.exchange.side_effect = requests.HTTPError("SECRET-MUST-NOT-LEAK", response=response)
        result = android_oauth.finish(self.callback(), self.path)
        self.assertFalse(result["ok"])
        self.assertIn("400", result["message"])
        self.assertNotIn("SECRET", str(android_oauth.status()))
        self.assertEqual(android_oauth.status()["code"], "token_failed")

    def test_invalid_grant_is_visible_without_provider_description(self):
        import requests
        self.begin()
        response = requests.Response()
        response.status_code = 400
        response._content = b'{"error":"invalid_grant","error_description":"SECRET"}'
        self.exchange.side_effect = preview.OAuthTokenError(response)
        result = android_oauth.finish(self.callback(), self.path)
        self.assertIn("invalid_grant", result["message"])
        self.assertNotIn("SECRET", str(android_oauth.status()))

    def test_pkce_corruption_is_detected_before_sending_code(self):
        self.begin()
        self.pending["verifier"] = "a-different-verifier"
        credential_store.save(self.path + ".oauth", self.pending)
        result = android_oauth.finish(self.callback(), self.path)
        self.assertFalse(result["ok"])
        self.assertEqual(android_oauth.status()["code"], "pkce_local_mismatch")
        self.exchange.assert_not_called()

    def test_website_callback_cannot_be_exchanged_by_app(self):
        result = android_oauth.finish(android_oauth.CALLBACK + "?state=website-state&code=website-private-code", self.path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "pending_missing")
        self.assertNotIn("website-private-code", str(result))
        self.exchange.assert_not_called()
        self.session.post.assert_not_called()

    def test_app_prefix_cannot_replace_exact_state_validation(self):
        self.begin()
        result = android_oauth.finish(self.callback(state=android_oauth.STATE_PREFIX + "forged"), self.path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "state_mismatch")
        self.exchange.assert_not_called()
        self.assertTrue(os.path.isfile(self.path + ".oauth"))


if __name__ == "__main__":
    unittest.main()
