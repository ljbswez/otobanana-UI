"""Offline tests for v3 tag search, API boundaries, auth and paging."""
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import requests
import preview


def response(data=None, status=200):
    result = Mock(status_code=status, headers={}, cookies={}, raw=None)
    result.json.return_value = data
    return result


SAMPLE_VP = {
    "id": "vp-1",
    "title": "ASMR 作品",
    "isLocked": False,
    "coverImageUrl": "https://media.otobanana.com/cover.webp",
    "authorId": "u-1",
    "authorName": "作者A",
    "authorUsername": "author_a",
    "authorAvatarUrl": "https://media.otobanana.com/avatar.webp",
    "durationSeconds": 125,
    "playCount": 10,
    "likeCount": 5,
    "fallbackAudioUrl": "https://media.otobanana.com/secure/master.mp3",
}


class TagSearchTests(unittest.TestCase):
    def setUp(self):
        self.session = patch.object(preview.dl.SESSION, "get")
        self.get = self.session.start()
        self.addCleanup(self.session.stop)

    def test_queries_v3_voiceposts_with_hashtag_and_normalizes(self):
        self.get.return_value = response({"items": [SAMPLE_VP], "nextCursor": "next-1"})
        data = preview._fetch_tag_search(" ＃ASMR ", "false")
        self.assertEqual(data["tag"], {"id": "ASMR", "name": "ASMR"})
        self.assertEqual(data["next_cursor"], "next-1")
        self.assertEqual(len(data["data"]), 1)
        cast = data["data"][0]
        self.assertEqual(cast["post_ptr_id"], "vp-1")
        self.assertEqual(cast["audio_url"], "https://media.otobanana.com/secure/master.mp3")
        self.assertEqual(cast["duration_time"], "02:05")
        self.assertEqual(cast["post"]["user"]["name"], "作者A")

        call = self.get.call_args
        self.assertEqual(call.args[0], preview.API_BASE + "/api/voiceposts")
        self.assertEqual(call.kwargs["params"], {"hashtag": "ASMR"})
        self.assertFalse(call.kwargs["allow_redirects"])

    def test_invalid_inputs_make_no_network_calls(self):
        for name, adult, cursor in [("", "true", None), ("###", "true", None), ("x" * 101, "true", None),
                                    ("a\nb", "true", None), ("ASMR", "invalid", None), ("ASMR", "true", "x" * 2049)]:
            with self.subTest(name=name), self.assertRaises(preview.TagSearchError) as error:
                preview._fetch_tag_search(name, adult, cursor)
            self.assertEqual(error.exception.status, 400)
        self.get.assert_not_called()

    def test_unicode_and_query_punctuation_remain_one_tag(self):
        name = "耳かき&ASMR/猫"
        self.get.return_value = response({"items": [], "nextCursor": None})
        preview._fetch_tag_search(name)
        call = self.get.call_args
        prepared = requests.Request("GET", call.args[0], params=call.kwargs["params"]).prepare()
        self.assertEqual(parse_qs(urlparse(prepared.url).query), {"hashtag": [name]})

    def test_auth_failure_is_not_misreported_as_empty_results(self):
        self.get.return_value = response(status=401)
        with self.assertRaises(preview.AuthRequiredError):
            preview._fetch_tag_search("ASMR")

    def test_pagination_passes_cursor_and_stops_on_repeat(self):
        self.get.side_effect = [
            response({"items": [], "nextCursor": "a&b"}),
            response({"items": [], "nextCursor": "a&b"}),
        ]
        first = preview._fetch_tag_search("ASMR")
        self.assertEqual(first["next_cursor"], "a&b")
        second = preview._fetch_tag_search("ASMR", cursor=first["next_cursor"])
        self.assertIsNone(second["next_cursor"])
        self.assertTrue(all(call.args[0] == preview.API_BASE + "/api/voiceposts" for call in self.get.call_args_list))
        self.assertEqual(self.get.call_args.kwargs["params"]["cursor"], "a&b")

    def test_network_malformed_data_and_redirects_are_errors(self):
        for invalid in [requests.Timeout(), response(status=302), response([]), response({"items": "bad"}),
                        response({"items": [], "nextCursor": "bad\ncursor"})]:
            with self.subTest(invalid=type(invalid).__name__):
                self.get.side_effect = invalid if isinstance(invalid, Exception) else None
                self.get.return_value = invalid
                with self.assertRaises(preview.TagSearchError) as error:
                    preview._fetch_tag_search("ASMR")
                self.assertEqual(error.exception.status, 502)


if __name__ == "__main__":
    unittest.main()
