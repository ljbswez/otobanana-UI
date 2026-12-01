"""Offline regression tests for download paths, deduplication and resume."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
import preview


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cast = {
            "post": {"title": "测试作品", "user": {"name": "测试作者"}},
            "audio_url": "https://media.otobanana.com/audio.mp3",
        }
        self.author = self.root / "测试作者"
        self.target = self.author / "测试作品.mp3"
        self.session = patch.object(main, "SESSION").start()
        self.addCleanup(patch.stopall)
        response = MagicMock(status_code=200)
        response.headers = {}
        response.iter_content.return_value = [b"audio"]
        self.session.get.return_value.__enter__.return_value = response
        self.response = response

    def test_default_path_is_relative_to_project(self):
        project = self.root / "download_tool" / "project"
        with patch.object(main, "__file__", str(project / "main.py")), \
                patch.object(main.sys, "frozen", False, create=True), \
                patch.object(preview, "_CLI_DOWNLOAD_DIR", ""):
            self.assertEqual(preview._download_dir(), str(self.root / "AAA_water"))

    def test_frozen_dist_uses_same_library(self):
        executable = self.root / "download_tool" / "project" / "dist" / "app.exe"
        with patch.object(main.sys, "frozen", True, create=True), \
                patch.object(main.sys, "executable", str(executable)):
            self.assertEqual(main.get_download_dir(), str(self.root / "AAA_water"))

    def test_creates_author_folder_and_downloads(self):
        ok, _ = preview._locked_download_cast(self.cast, str(self.root))
        self.assertTrue(ok)
        self.assertEqual(self.target.read_bytes(), b"audio")
        self.assertFalse(Path(str(self.target) + ".part").exists())

    def test_existing_audio_is_skipped_across_extensions(self):
        self.author.mkdir()
        for extension in ("mp3", "m4a"):
            with self.subTest(extension=extension):
                existing = self.author / ("测试作品." + extension)
                existing.write_bytes(b"existing")
                ok, msg = preview._locked_download_cast(self.cast, str(self.root))
                self.assertTrue(ok)
                self.assertIn("跳过", msg)
                self.assertEqual(existing.read_bytes(), b"existing")
                self.session.get.assert_not_called()
                existing.unlink()

    def test_part_resumes_and_unrelated_files_are_preserved(self):
        self.author.mkdir()
        unrelated = self.author / "其他作品.mp3"
        unrelated.write_bytes(b"other")
        Path(str(self.target) + ".part").write_bytes(b"partial-")
        self.response.status_code = 206
        self.response.headers = {"Content-Range": "bytes 8-12/13", "Content-Length": "5"}
        ok, _ = preview._locked_download_cast(self.cast, str(self.root))
        self.assertTrue(ok)
        self.assertEqual(self.session.get.call_args.kwargs["headers"]["Range"], "bytes=8-")
        self.assertEqual(self.target.read_bytes(), b"partial-audio")
        self.assertEqual(unrelated.read_bytes(), b"other")

    def run_download_all(self, casts):
        finished = threading.Event()
        with patch.object(preview, "_iter_user_casts", return_value=iter(casts)), \
                patch.object(preview, "_prune_batch_tasks", side_effect=finished.set):
            task_id = preview._start_batch_download("author-id", [], "all", str(self.root))
            self.assertTrue(finished.wait(5), "Batch did not finish")
        self.addCleanup(preview._batch_tasks.pop, task_id, None)
        return preview._batch_tasks[task_id]

    def test_download_all_counts_existing_separately(self):
        self.author.mkdir()
        self.target.write_bytes(b"existing")
        task = self.run_download_all([self.cast])
        self.assertEqual(task["status"], "done")
        self.assertEqual((task["success"], task["skipped"], task["failed"]), (0, 1, 0))
        self.assertIn(str(self.root), task["msg"])
        self.session.get.assert_not_called()

    def test_download_all_downloads_only_missing_files(self):
        self.author.mkdir()
        self.target.write_bytes(b"existing")
        new_cast = {**self.cast, "post_ptr_id": "new", "post": {**self.cast["post"], "title": "新作品"}}
        task = self.run_download_all([self.cast, new_cast])
        self.assertEqual((task["success"], task["skipped"], task["failed"]), (1, 1, 0))
        self.assertEqual((self.author / "新作品.mp3").read_bytes(), b"audio")
        self.assertEqual(self.target.read_bytes(), b"existing")
        self.session.get.assert_called_once()

    def test_unusual_names_create_real_files(self):
        for author in ("CON", "NUL.txt", "...", '<>:"/\\|?*', "作者✨🎧. ", "长名字🎵" * 80):
            with self.subTest(author=author):
                cast = {**self.cast, "post": {"title": "AUX. ", "user": {"name": author}}}
                ok, msg = preview._locked_download_cast(cast, str(self.root))
                self.assertTrue(ok, msg)
                path = main.get_download_path(cast, str(self.root))
                self.assertEqual(Path(path).read_bytes(), b"audio")
                self.assertNotEqual(Path(path).parent, self.root)

    def test_shortened_names_remain_distinct(self):
        prefix = "作者🎧" * 100
        self.assertNotEqual(main.sanitize(prefix + "甲"), main.sanitize(prefix + "乙"))
        self.assertNotEqual(main.sanitize("???"), main.sanitize("***"))
        self.assertLessEqual(len(main.sanitize(prefix).encode("utf-16-le")) // 2, 110)

    def test_reuses_existing_long_author_directory_and_legacy_title(self):
        author = "作者" * 50
        title = "作品" * 65
        old_dir = self.root / author
        old_dir.mkdir()
        existing = old_dir / (title + ".mp3")
        existing.write_bytes(b"existing")
        cast = {**self.cast, "post": {"title": title, "user": {"name": author}}}
        ok, msg = preview._locked_download_cast(cast, str(self.root))
        self.assertTrue(ok)
        self.assertIn("跳过", msg)
        self.session.get.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"existing")

    def test_existing_empty_file_is_downloaded_again(self):
        self.author.mkdir()
        self.target.touch()
        task = self.run_download_all([self.cast])
        self.assertEqual((task["success"], task["skipped"], task["failed"]), (1, 0, 0))
        self.assertEqual(self.target.read_bytes(), b"audio")

    def test_empty_response_is_failure(self):
        self.response.iter_content.return_value = []
        task = self.run_download_all([self.cast])
        self.assertEqual((task["success"], task["skipped"], task["failed"]), (0, 0, 1))
        self.assertFalse(self.target.exists())

    def test_missing_file_after_rename_is_failure(self):
        with patch.object(main.os, "replace"):
            task = self.run_download_all([self.cast])
        self.assertEqual((task["success"], task["skipped"], task["failed"]), (0, 0, 1))
        self.assertFalse(self.target.exists())

    def test_incomplete_response_is_not_promoted(self):
        self.response.headers = {"Content-Length": "100"}
        ok, _ = preview._locked_download_cast(self.cast, str(self.root))
        self.assertFalse(ok)
        self.assertFalse(self.target.exists())
        self.assertTrue(Path(str(self.target) + ".part").exists())

    def test_416_requires_matching_nonempty_local_file(self):
        self.author.mkdir()
        part = Path(str(self.target) + ".part")
        self.response.status_code = 416
        for length in (None, "0", "10", "4"):
            with self.subTest(length=length):
                part.write_bytes(b"done")
                self.response.headers = {"Content-Range": "bytes */" + length} if length else {}
                ok, msg = preview._locked_download_cast(self.cast, str(self.root))
                self.assertEqual(ok, length == "4", msg)
                self.assertEqual(self.target.exists(), length == "4")

    def test_resume_rejects_wrong_range(self):
        self.author.mkdir()
        part = Path(str(self.target) + ".part")
        part.write_bytes(b"partial-")
        self.response.status_code = 206
        self.response.headers = {"Content-Range": "bytes 0-4/13"}
        ok, _ = preview._locked_download_cast(self.cast, str(self.root))
        self.assertFalse(ok)
        self.assertEqual(part.read_bytes(), b"partial-")
        self.assertFalse(self.target.exists())

    def test_next_page_is_requested_only_after_first_file_is_saved(self):
        second = {**self.cast, "post_ptr_id": "second", "post": {**self.cast["post"], "title": "第二个"}}
        calls = []

        def page(user_id, flag, cursor):
            calls.append(cursor)
            if cursor is None:
                return {"data": [self.cast], "next_cursor": "page2"}
            self.assertEqual(self.target.read_bytes(), b"audio")
            self.assertFalse(Path(str(self.target) + ".part").exists())
            return {"data": [second], "next_cursor": None}

        finished = threading.Event()
        with patch.object(preview, "_fetch_user_casts", side_effect=page), \
                patch.object(preview, "_prune_batch_tasks", side_effect=finished.set):
            task_id = preview._start_batch_download("author", [], "true", str(self.root))
            self.assertTrue(finished.wait(5))
        task = preview._batch_tasks.pop(task_id)
        self.assertEqual(task["success"], 2, task["msg"])
        self.assertEqual(calls, [None, "page2"])
        self.assertEqual((self.author / "第二个.mp3").read_bytes(), b"audio")

    def test_directory_index_avoids_rescanning_after_each_download(self):
        library = main.DownloadIndex()
        original_scandir = main.os.scandir
        with patch.object(main.os, "scandir", wraps=original_scandir) as scan:
            for index in range(10):
                cast = {**self.cast, "post": {**self.cast["post"], "title": str(index)}}
                ok, msg = preview._locked_download_cast(cast, str(self.root), library)
                self.assertTrue(ok, msg)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(len(list(self.author.glob("*.mp3"))), 10)

    def test_first_file_is_saved_before_next_item_is_consumed(self):
        second = {**self.cast, "post_ptr_id": "second", "post": {**self.cast["post"], "title": "第二个"}}

        def items():
            yield self.cast
            self.assertEqual(self.target.read_bytes(), b"audio")
            self.assertFalse(Path(str(self.target) + ".part").exists())
            yield second

        task = self.run_download_all(items())
        self.assertEqual(task["status"], "done", task["msg"])
        self.assertEqual(task["success"], 2)

    def test_failure_of_one_file_does_not_stop_remaining_files(self):
        missing = {"post_ptr_id": "missing", "post": self.cast["post"]}
        task = self.run_download_all([missing, self.cast])
        self.assertEqual((task["success"], task["failed"], task["done"]), (1, 1, 2))
        self.assertEqual(self.target.read_bytes(), b"audio")

    def test_index_rechecks_deleted_and_externally_added_files(self):
        library = main.DownloadIndex()
        self.author.mkdir()
        self.target.write_bytes(b"existing")
        ok, msg = preview._locked_download_cast(self.cast, str(self.root), library)
        self.assertIn("跳过", msg)
        self.target.unlink()
        ok, msg = preview._locked_download_cast(self.cast, str(self.root), library)
        self.assertTrue(ok, msg)
        self.assertEqual(self.target.read_bytes(), b"audio")
        self.target.unlink()
        alternate = self.author / "测试作品.m4a"
        alternate.write_bytes(b"external")
        ok, msg = preview._locked_download_cast(self.cast, str(self.root), library)
        self.assertIn("跳过", msg)
        self.assertEqual(alternate.read_bytes(), b"external")
        self.assertEqual(self.session.get.call_count, 1)

    def test_pagination_stops_cycles_and_deduplicates_ids(self):
        errors = []
        first = {**self.cast, "post_ptr_id": 1}
        duplicate = {**self.cast, "post_ptr_id": "1"}
        with patch.object(preview, "_fetch_user_casts", side_effect=[
            {"data": [first], "next_cursor": "a"},
            {"data": [duplicate], "next_cursor": "b"},
            {"data": [duplicate], "next_cursor": "a"},
        ]) as fetch:
            items = list(preview._iter_user_casts("author", "true", errors))
        self.assertEqual(items, [first])
        self.assertEqual(fetch.call_count, 3)

    def test_extract_supports_v3_and_legacy_urls(self):
        cases = [
            ("https://otobanana.com/voiceposts/abc-123", ("cast", "abc-123")),
            ("https://otobanana.com/posts/abc-123?from=feed", ("cast", "abc-123")),
            ("https://otobanana.com/users/user-uuid-1/", ("user", "user-uuid-1")),
            ("https://otobanana.com/users/user-uuid-1/voiceposts", ("user", "user-uuid-1")),
            ("https://otobanana.com/deep/cast/old-1", ("cast", "old-1")),
            ("https://otobanana.com/general/user/old-u/cast", ("user", "old-u")),
            ("https://example.com/voiceposts/abc", None),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                self.assertEqual(main.extract(url), expected)

    def test_normalize_cast_handles_v3_post_and_skips_non_voice(self):
        post = {
            "id": "post-1",
            "title": "新标题",
            "body": "介绍 #ASMR",
            "commentCount": 3,
            "giftTotal": 100,
            "author": {"id": "u-1", "name": "声优A", "username": "va_a", "avatarUrl": "https://media.otobanana.com/a.webp"},
            "voicePost": {
                "id": "post-1",
                "title": "新标题",
                "isLocked": False,
                "coverImageUrl": None,
                "authorId": "u-1",
                "authorName": "声优A",
                "authorUsername": "va_a",
                "authorAvatarUrl": "https://media.otobanana.com/a.webp",
                "durationSeconds": 3665,
                "playCount": 99,
                "likeCount": 12,
                "audioUrl": "https://api.otobanana.com/assets/x/hls/hls.m3u8?token=1",
                "fallbackAudioUrl": "https://media.otobanana.com/secure/master.mp3?Expires=1",
            },
        }
        norm = main.normalize_cast(post)
        self.assertEqual(norm["post_ptr_id"], "post-1")
        self.assertEqual(norm["audio_url"], "https://media.otobanana.com/secure/master.mp3?Expires=1")
        self.assertEqual(norm["thumbnail_url"], "https://media.otobanana.com/a.webp")
        self.assertEqual(norm["duration_time"], "1:01:05")
        self.assertEqual(norm["post"]["text"], "介绍 #ASMR")
        self.assertEqual(norm["post"]["comment_count"], 3)
        self.assertEqual(norm["post"]["gift_banana"], 100)
        self.assertIsNone(main.normalize_cast({"id": "text-only", "postType": "message", "body": "hello"}))

    def test_403_expired_signed_url_refreshes_once_and_succeeds(self):
        expired = MagicMock(status_code=403, headers={})
        fresh = MagicMock(status_code=200, headers={})
        fresh.iter_content.return_value = [b"fresh-audio"]
        self.session.get.side_effect = [
            MagicMock(__enter__=MagicMock(return_value=expired), __exit__=MagicMock(return_value=False)),
            MagicMock(__enter__=MagicMock(return_value=fresh), __exit__=MagicMock(return_value=False)),
        ]
        cast = {**self.cast, "post_ptr_id": "p-expired"}
        ok, msg = main.download_cast(
            cast, str(self.root),
            refresh_url=lambda c: "https://media.otobanana.com/secure/fresh.mp3",
        )
        self.assertTrue(ok, msg)
        self.assertEqual(self.target.read_bytes(), b"fresh-audio")
        self.assertEqual(self.session.get.call_args_list[1].args[0], "https://media.otobanana.com/secure/fresh.mp3")


if __name__ == "__main__":
    unittest.main()
