"""Offline HTTP regression tests for page routes and static resource boundaries."""
import os
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import preview


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), preview.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(2)

    def setUp(self):
        self.password = patch.object(preview, "_PASSWORD", "")
        self.password.start()
        self.addCleanup(self.password.stop)

    def get(self, path, headers=None):
        return urlopen(Request(self.base + path, headers=headers or {}), timeout=3)

    def test_all_pages_can_be_opened_directly(self):
        for path in sorted(preview._PAGE_PATHS) + ["/authors/test-author", "/discover?tab=new", "/settings?return=%2Flikes"]:
            with self.subTest(path=path), self.get(path) as response:
                body = response.read().decode("utf-8")
                self.assertIn('/static/app.js', body)
                self.assertNotIn('id="loginToken"', body)
                self.assertEqual(response.headers.get_content_type(), "text/html")

    def test_declared_assets_are_packaged_and_served(self):
        for asset in sorted(preview._WEB_FILES):
            with self.subTest(asset=asset), self.get("/static/" + asset) as response:
                self.assertTrue(response.read())
                self.assertTrue(os.path.isfile(os.path.join(preview._HERE, "web", *asset.split("/"))))
                expected = {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}[os.path.splitext(asset)[1]]
                self.assertEqual(response.headers.get_content_type(), expected)

    def test_unknown_pages_and_private_files_are_not_exposed(self):
        for path in ["/missing", "/authors/", "/authors/a/other", "/api/missing", "/main.py", "/static/main.py", "/static/../main.py", "/static/%2e%2e/credential_store.py", "/static/pages/../../main.py", "/static/app.js/extra"]:
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.get(path)
            self.assertEqual(error.exception.code, 404)

    def test_basic_auth_covers_pages_and_assets(self):
        with patch.object(preview, "_PASSWORD", "offline-test-password"):
            for path in ["/", "/downloads", "/authors/test", "/static/app.js", "/static/pages/settings.html"]:
                with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                    self.get(path)
                self.assertEqual(error.exception.code, 401)

    def test_origin_checks_still_cover_new_resources(self):
        for path in ["/discover", "/static/app.js", "/api/tasks"]:
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.get(path, {"Origin": "https://untrusted.example"})
            self.assertEqual(error.exception.code, 403)

    def test_single_task_reports_skip_separately_and_keeps_metadata(self):
        cast = {"post": {"title": "作品", "user": {"name": "作者"}}, "audio_url": "https://media.otobanana.com/a.mp3"}
        with patch.dict(preview._tasks, {}, clear=True), \
                patch.object(preview._download_pool, "submit", side_effect=lambda run: run()), \
                patch.object(preview, "_locked_download_cast", return_value=(True, "[作者] 作品: 已存在,跳过")):
            task_id = preview._start_download(cast, ".")
            task = preview._tasks[task_id]
            self.assertEqual((task["success"], task["skipped"], task["failed"]), (0, 1, 0))
            self.assertEqual(task["title"], "作品")
            self.assertEqual(task["author"], "作者")
            self.assertEqual(task["kind"], "single")
            self.assertTrue(task["created_at"])
            self.assertTrue(os.path.isabs(task["download_dir"]))

    def test_tag_search_route_preserves_query_and_pagination(self):
        result = {"tag": {"id": "tag", "name": "ASMR"}, "data": [], "next_cursor": "next"}
        with patch.object(preview, "_fetch_tag_search", return_value=result) as search:
            with self.get("/api/search/tags?name=ASMR&is_adult=false&cursor=a%26b") as response:
                self.assertEqual(json.load(response), result)
        search.assert_called_once_with("ASMR", "false", "a&b")

    def test_missing_tag_returns_distinct_http_error(self):
        with patch.object(preview, "_fetch_tag_search", side_effect=preview.TagSearchError("找不到该标签", 404, "tag_not_found")):
            with self.assertRaises(HTTPError) as error:
                self.get("/api/search/tags?name=missing")
            self.assertEqual(error.exception.code, 404)
            self.assertEqual(json.load(error.exception)["code"], "tag_not_found")

    def test_expired_recommendation_is_not_wrapped_as_a_generic_502(self):
        for path, target in [("/api/casts?cursor=old", "_fetch_list"),
                             ("/api/search/tags?name=ASMR&cursor=old", "_fetch_tag_search"),
                             ("/api/search/titles?name=ASMR&cursor=old", "_fetch_title_search")]:
            with self.subTest(path=path), patch.object(preview, target, side_effect=preview.TagSearchError(
                    "推荐列表已过期，请刷新列表", 410, "recommendation_expired")):
                with self.assertRaises(HTTPError) as error:
                    self.get(path)
                self.assertEqual(error.exception.code, 410)
                self.assertEqual(json.load(error.exception)["code"], "recommendation_expired")


if __name__ == "__main__":
    unittest.main()
