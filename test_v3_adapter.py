"""Offline tests for OTOBANANA v3 BFF adapter, cookie isolation and refresh."""

import unittest
from unittest.mock import MagicMock, patch

import preview


def make_resp(data=None, status=200, set_cookie=None):
    resp = MagicMock(status_code=status, cookies={}, raw=None)
    resp.headers = {"Set-Cookie": set_cookie} if set_cookie else {}
    resp.json.return_value = data
    return resp


SAMPLE_VP = {
    "id": "vp-100",
    "title": "作品标题",
    "isLocked": False,
    "coverImageUrl": "https://media.otobanana.com/c.webp",
    "authorId": "u-100",
    "authorName": "作者名",
    "authorUsername": "author_u",
    "authorAvatarUrl": "https://media.otobanana.com/a.webp",
    "durationSeconds": 65,
    "playCount": 12,
    "likeCount": 4,
    "fallbackAudioUrl": "https://media.otobanana.com/secure/master.mp3",
}


class V3AdapterTests(unittest.TestCase):
    def setUp(self):
        self.orig_cred = preview._credential.copy()
        self.orig_expired = preview._session_expired
        preview._credential.update({
            "auth_version": preview._SESSION_AUTH_VERSION,
            "access_token": "at-initial",
            "refresh_token": "rt-initial",
            "device_id": "dev-initial",
            "user_id": "me-uuid",
            "code_verifier": "",
            "access_expires_at": 0,
        })
        preview._session_expired = False
        self.save_patch = patch.object(preview, "_save_credential", return_value=True)
        self.save = self.save_patch.start()
        self.addCleanup(self.save_patch.stop)

    def tearDown(self):
        preview._credential.clear()
        preview._credential.update(self.orig_cred)
        preview._session_expired = self.orig_expired
        preview._apply_auth()

    def test_discover_tabs_hit_v3_voiceposts(self):
        expected = [
            ("trend", {"sort": "recommended"}),
            ("new", {"sort": "new"}),
            ("for_men", {"category": "for_men", "sort": "recommended"}),
        ]
        for tab, params in expected:
            with self.subTest(tab=tab), patch.object(preview.dl.SESSION, "get",
                                                     return_value=make_resp({"items": [SAMPLE_VP], "nextCursor": "c2"})) as get:
                out = preview._fetch_list(tab, "true", None)
            self.assertEqual(len(out["data"]), 1)
            self.assertEqual(out["next_cursor"], "c2")
            self.assertEqual(get.call_args.args[0], "https://otobanana.com/api/voiceposts")
            self.assertEqual(get.call_args.kwargs["params"], params)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_timeline_and_likes_filter_voice_posts_and_require_auth(self):
        mixed = [
            {"id": "msg-1", "postType": "message", "body": "text only"},
            {"id": "vp-locked", "voicePost": {**SAMPLE_VP, "id": "vp-locked", "isLocked": True}},
            {"id": "vp-ok", "body": "#tag", "voicePost": SAMPLE_VP},
        ]
        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"results": mixed, "next": "next-tl"})) as get:
            out = preview._fetch_list("timeline", "true", None)
        self.assertEqual([c["post_ptr_id"] for c in out["data"]], ["vp-100"])
        self.assertEqual(out["next_cursor"], "next-tl")
        self.assertEqual(get.call_args.args[0], "https://otobanana.com/api/timeline")
        self.assertIn("access_token=at-initial", get.call_args.kwargs["headers"]["Cookie"])

        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"results": mixed, "next": None})) as get:
            out = preview._fetch_list("likes", "true", None)
        self.assertEqual(len(out["data"]), 1)
        self.assertEqual(get.call_args.args[0], "https://otobanana.com/api/me/liked-posts")
        self.assertEqual(get.call_args.kwargs["params"], {"postType": "voice"})

    def test_expired_recommendation_has_a_recoverable_error_code(self):
        expired = make_resp({"data": {"code": "recommendation_expired"}}, status=410)
        calls = [
            lambda: preview._fetch_list("trend", "true", "expired"),
            lambda: preview._fetch_list("for_men", "true", "expired", hide_for_women=True),
            lambda: preview._fetch_tag_search("ASMR", cursor="expired"),
            lambda: preview._fetch_title_search("ASMR", cursor="expired"),
        ]
        for call in calls:
            with self.subTest(call=call), patch.object(preview.dl.SESSION, "get", return_value=expired) as get:
                with self.assertRaises(preview.TagSearchError) as error:
                    call()
                self.assertEqual(error.exception.status, 410)
                self.assertEqual(error.exception.code, "recommendation_expired")
                get.assert_called_once()
        self.assertFalse(preview._session_expired)
        self.assertEqual(preview._credential["access_token"], "at-initial")

    def test_other_gone_responses_do_not_trigger_recommendation_recovery(self):
        for body in [{"data": {"code": "post_deleted"}}, [], {"data": "invalid"}]:
            with self.subTest(body=body), patch.object(preview.dl.SESSION, "get", return_value=make_resp(body, status=410)):
                self.assertEqual(preview._voiceposts_get({"cursor": "old"}).status_code, 410)
        expired = make_resp({"data": {"code": "recommendation_expired"}}, status=410)
        with patch.object(preview.dl.SESSION, "get", return_value=expired):
            self.assertEqual(preview._voiceposts_get({}).status_code, 410)

    def test_bff_request_persists_refreshed_set_cookie_and_clears_session_jar(self):
        preview.dl.SESSION.cookies.set("leaked", "val", domain="otobanana.com")
        resp = make_resp(
            {"items": [SAMPLE_VP], "nextCursor": None},
            set_cookie="access_token=at-refreshed; Path=/; HttpOnly; Secure",
        )
        with patch.object(preview.dl.SESSION, "get", return_value=resp):
            preview._fetch_list("trend", "true", None)
        self.assertEqual(preview._credential["access_token"], "at-refreshed")
        self.save.assert_called_once()
        self.assertEqual(len(preview.dl.SESSION.cookies), 0)
        self.assertNotIn("authorization", preview.dl.SESSION.headers)

    def test_follow_and_unfollow_use_zeroto_endpoints(self):
        with patch.object(preview.dl.SESSION, "request", return_value=make_resp(status=204)) as req:
            self.assertTrue(preview._follow_user("target-1", True))
            self.assertEqual(req.call_args.args[0], "PUT")
            self.assertEqual(req.call_args.args[1], "https://otobanana.com/api/zeroto/otobanana/users/target-1/follow")
            self.assertEqual(req.call_args.kwargs["json"], {"notify_flag": True})
            self.assertEqual(req.call_args.kwargs["headers"]["Origin"], "https://otobanana.com")

            self.assertTrue(preview._follow_user("target-1", False))
            self.assertEqual(req.call_args.args[0], "DELETE")
            self.assertIsNone(req.call_args.kwargs["json"])

    def test_fetch_user_and_followees_normalize_camel_case_fields(self):
        user_payload = {
            "id": "u-1", "username": "u1", "name": "作者1", "bio": "hello",
            "avatarUrl": "https://media.otobanana.com/u1.webp",
            "followerCount": 42, "followingCount": 3, "isFollowing": True,
        }
        with patch.object(preview.dl.SESSION, "get", return_value=make_resp(user_payload)):
            user = preview._fetch_user("u-1")
        self.assertEqual(user["avatar_url"], "https://media.otobanana.com/u1.webp")
        self.assertEqual(user["follower_count"], 42)
        self.assertTrue(user["is_followed"])

        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"results": [user_payload], "next": "p2"})) as get:
            followees = preview._fetch_followees(None)
        self.assertEqual(get.call_args.args[0], "https://otobanana.com/api/users/me-uuid/following")
        self.assertEqual(followees["next_cursor"], "p2")
        self.assertEqual(followees["data"][0]["follower_count"], 42)

    def test_hide_for_women_filters_male_authors_and_for_women_categories(self):
        female_ok = {**SAMPLE_VP, "id": "vp-f-ok", "authorGender": "female", "category": "for_men"}
        female_for_women = {**SAMPLE_VP, "id": "vp-f-fw", "authorGender": "female", "category": "for_women"}
        female_bl = {**SAMPLE_VP, "id": "vp-f-bl", "authorGender": "female", "category": "bl"}
        male_author = {**SAMPLE_VP, "id": "vp-m", "authorGender": "male", "category": "talk"}
        mixed = [female_ok, female_for_women, female_bl, male_author]

        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"items": mixed, "nextCursor": None})) as get:
            out = preview._fetch_list("new", "true", None, hide_for_women=True)
        self.assertEqual([c["post_ptr_id"] for c in out["data"]], ["vp-f-ok"])
        self.assertEqual(get.call_args.kwargs["params"], {"sort": "new", "gender": "female"})

        # Timeline uses client/adapter filtering on normalized posts
        tl_posts = [{"id": item["id"], "voicePost": item} for item in mixed]
        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"results": tl_posts, "next": None})) as get:
            out_tl = preview._fetch_list("timeline", "true", None, hide_for_women=True)
        self.assertEqual([c["post_ptr_id"] for c in out_tl["data"]], ["vp-f-ok"])
        self.assertNotIn("gender", get.call_args.kwargs["params"])

        # Tag search passes gender=female and filters for_women/bl
        with patch.object(preview.dl.SESSION, "get",
                          return_value=make_resp({"items": mixed, "nextCursor": None})) as get:
            out_tag = preview._fetch_tag_search("ASMR", "true", None, hide_for_women=True)
        self.assertEqual([c["post_ptr_id"] for c in out_tag["data"]], ["vp-f-ok"])
        self.assertEqual(get.call_args.kwargs["params"], {"hashtag": "ASMR", "gender": "female"})

    def test_title_search_filters_titles_and_skips_empty_pages(self):
        non_match = {**SAMPLE_VP, "id": "vp-miss", "title": "完全无关的标题", "authorGender": "female", "category": "for_men"}
        match = {**SAMPLE_VP, "id": "vp-hit", "title": "耳かき asmr 放松", "authorGender": "female", "category": "asmr"}
        male_hit = {**SAMPLE_VP, "id": "vp-m-hit", "title": "ASMR 男性", "authorGender": "male", "category": "for_women"}
        with patch.object(preview.dl.SESSION, "get", side_effect=[
            make_resp({"items": [non_match], "nextCursor": "p2"}),
            make_resp({"items": [match, male_hit], "nextCursor": "p3"}),
        ]) as get:
            out = preview._fetch_title_search("ASMR", "true", None, hide_for_women=True)
        self.assertEqual([c["post_ptr_id"] for c in out["data"]], ["vp-hit"])
        self.assertEqual(out["next_cursor"], "p3")
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].kwargs["params"], {"keyword": "ASMR", "gender": "female"})
        self.assertEqual(get.call_args_list[1].kwargs["params"], {"keyword": "ASMR", "gender": "female", "cursor": "p2"})

    def test_cast_like_read_and_write_use_v3_bff(self):
        post_resp = make_resp({"id": "post-1", "isLiked": True, "likeCount": 18})
        post_resp.content = b'{"id":"post-1"}'
        with patch.object(preview.dl.SESSION, "get", return_value=post_resp) as get:
            state = preview._cast_request("post-1")
        self.assertEqual(state, {"id": "post-1", "is_liked": True, "like_count": 18})
        self.assertEqual(get.call_args.args[0], "https://otobanana.com/api/posts/post-1")

        like_resp = make_resp(status=204)
        like_resp.content = b""
        with patch.object(preview.dl.SESSION, "request", return_value=like_resp) as req:
            res_on = preview._cast_request("post-1", True)
            self.assertEqual(res_on, {"id": "post-1", "is_liked": True})
            self.assertEqual(req.call_args.args[0], "PUT")
            self.assertEqual(req.call_args.args[1], "https://otobanana.com/api/zeroto/otobanana/posts/post-1/like")
            res_off = preview._cast_request("post-1", False)
            self.assertEqual(res_off, {"id": "post-1", "is_liked": False})
            self.assertEqual(req.call_args.args[0], "DELETE")

    def test_app_http_server_falls_back_when_port_is_exclusively_bound(self):
        first = preview._create_server("127.0.0.1", 0)
        try:
            second = preview._create_server("127.0.0.1", first.server_port)
            try:
                self.assertEqual(second.server_port, first.server_port + 1)
            finally:
                second.server_close()
        finally:
            first.server_close()

    def test_desktop_pairing_transfers_v3_cookies_once(self):
        import desktop_pairing
        preview._pairing_account_id = "me-uuid"
        mgr = desktop_pairing.PairingManager(preview._pairing_credentials)
        with patch.object(desktop_pairing, "private_addresses", return_value=["127.0.0.1"]):
            started = mgr.start("127.0.0.1")
        try:
            self.assertEqual(started["state"], "ready")
            self.assertIn("<svg", started["qr_svg"])
            secret = mgr.session["secret"]
            sid = started["id"]
            nonce = "a" * 40
            st, body = mgr.handle("/pair/request", "Pair " + secret, {"session": sid, "device_nonce": nonce, "device_name": "Pixel"})
            self.assertEqual(st, 200)
            self.assertEqual(body["state"], "waiting")
            req_id = mgr.status()["request_id"]
            mgr.approve(sid, req_id)
            st2, claimed = mgr.handle("/pair/claim", "Pair " + secret, {"session": sid, "device_nonce": nonce})
            self.assertEqual(st2, 200)
            self.assertEqual(claimed["credentials"]["auth_version"], preview._SESSION_AUTH_VERSION)
            self.assertEqual(claimed["credentials"]["access_token"], "at-initial")
            self.assertEqual(claimed["credentials"]["refresh_token"], "rt-initial")
            # Second claim is rejected (single-use)
            st3, _ = mgr.handle("/pair/claim", "Pair " + secret, {"session": sid, "device_nonce": nonce})
            self.assertEqual(st3, 409)
        finally:
            mgr.cancel()


if __name__ == "__main__":
    unittest.main()
