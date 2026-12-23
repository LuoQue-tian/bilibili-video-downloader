#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bili_dl.py 离线单元测试：不访问外网（本地回环 HTTP 服务器用于续传测试）。"""
import hashlib
import http.server
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bili_dl as b  # noqa: E402


class FakeHttp:
    def __init__(self, responder=None):
        self.cookie = ""
        self.verbose = False
        self.timeout = 5.0
        self.responder = responder
        self.calls = []

    def get_json(self, url, params=None, retries=3):
        self.calls.append((url, params))
        if self.responder is None:
            raise AssertionError("unexpected get_json call")
        return self.responder(url, params)


def make_dash(videos, audios=None):
    return {"code": 0, "data": {
        "quality": 64,
        "accept_quality": [120, 64, 32, 16],
        "dash": {"video": videos, "audio": audios or []},
    }}


def vstream(qid, codec_id, bw, name=None):
    codecs = {7: "avc1.64001f", 12: "hev1.1.6.L120.90", 13: "av01.0.08M.08"}[codec_id]
    return {
        "id": qid, "baseUrl": f"https://cdn.example/{name or ('v%d_%d' % (qid, codec_id))}.m4s",
        "backupUrl": ["https://backup.example/x.m4s"], "bandwidth": bw, "codecid": codec_id,
        "codecs": codecs, "width": 1280, "height": 720, "frameRate": "30.000", "mimeType": "video/mp4",
    }


def astream(aid, bw, codecs="mp4a.40.2", name=None):
    return {
        "id": aid, "baseUrl": f"https://cdn.example/{name or ('a%d' % aid)}.m4s",
        "bandwidth": bw, "codecs": codecs, "mimeType": "audio/mp4",
    }


def make_resolver(payload):
    http = FakeHttp(lambda url, params: payload)
    r = b.Resolver(http, {"bvid": "BV1E5UTzoEoC", "aid": None})
    r._nav = {"data": {}}
    r._mixin = ""
    return r


class ParseTests(unittest.TestCase):
    def test_parse_quality(self):
        self.assertIsNone(b.parse_quality("best"))
        self.assertEqual(b.parse_quality("1080p"), 80)
        self.assertEqual(b.parse_quality("1080P60"), 116)
        self.assertEqual(b.parse_quality("720p"), 64)
        self.assertEqual(b.parse_quality("720"), 64)
        self.assertEqual(b.parse_quality("80"), 80)
        self.assertEqual(b.parse_quality("4k"), 120)
        with self.assertRaises(b.BiliError):
            b.parse_quality("ultra-mega")

    def test_sanitize_filename(self):
        self.assertEqual(b.sanitize_filename('a<b>c:d"e/f\\g|h?i*j'), "a_b_c_d_e_f_g_h_i_j")
        self.assertEqual(b.sanitize_filename("  title...  "), "title")
        self.assertEqual(b.sanitize_filename("CON"), "_CON")
        self.assertTrue(len(b.sanitize_filename("长" * 300, 80)) <= 80)

    def test_output_filename_single_and_multipart(self):
        view = {"title": 'A/B: "test"', "bvid": "BV1E5UTzoEoC"}
        self.assertEqual(b.output_filename(view, {"page": 1, "part": "x"}, 1), "A_B_ _test_ [BV1E5UTzoEoC].mp4")
        name = b.output_filename(view, {"page": 2, "part": "第二段"}, 3)
        self.assertIn("P02", name)
        self.assertIn("第二段", name)
        self.assertTrue(name.endswith(".mp4"))

    def test_parse_target_bv_and_page(self):
        target, page = b.parse_target("https://www.bilibili.com/video/BV1E5UTzoEoC?p=3&share_source=copy", None)
        self.assertEqual(target, {"bvid": "BV1E5UTzoEoC", "aid": None})
        self.assertEqual(page, 3)

    def test_parse_target_share_text(self):
        target, page = b.parse_target("【标题】 https://www.bilibili.com/video/BV1E5UTzoEoC?share_source=copy_web", None)
        self.assertEqual(target["bvid"], "BV1E5UTzoEoC")
        self.assertIsNone(page)

    def test_parse_target_av_variants(self):
        self.assertEqual(b.parse_target("av12345", None)[0], {"bvid": None, "aid": "12345"})
        self.assertEqual(b.parse_target("https://www.bilibili.com/video/av12345", None)[0],
                         {"bvid": None, "aid": "12345"})
        self.assertEqual(b.parse_target("https://www.bilibili.com/video/BV1E5UTzoEoC?aid=99", None)[0]["bvid"],
                         "BV1E5UTzoEoC")

    def test_parse_target_short_link_mock(self):
        class ShortHttp:
            def resolve_redirect(self, url):
                return "https://www.bilibili.com/video/BV1E5UTzoEoC?p=2&share_source=copy", ""

        target, page = b.parse_target("https://b23.tv/AbCdEfG", ShortHttp())
        self.assertEqual(target["bvid"], "BV1E5UTzoEoC")
        self.assertEqual(page, 2)

    def test_parse_target_invalid(self):
        with self.assertRaises(b.BiliError):
            b.parse_target("", None)
        with self.assertRaises(b.BiliError):
            b.parse_target("https://example.com/hello", None)
        with self.assertRaises(b.BiliError):
            b.parse_target("not a link", None)

    def test_view_pages(self):
        view = {"cid": 111, "title": "T", "duration": 10, "pages": [
            {"page": 1, "cid": 111, "part": "P1", "duration": 10},
            {"page": 2, "cid": 222, "part": "P2", "duration": 12},
        ]}
        pages = b.view_pages(view)
        self.assertEqual([p["cid"] for p in pages], [111, 222])
        self.assertEqual(pages[1]["part"], "P2")
        self.assertEqual(b.view_pages({"cid": "333", "title": "Solo"})[0]["cid"], 333)

    def test_fetch_view_errors(self):
        http = FakeHttp(lambda url, params: {"code": -404, "message": "啥都木有"})
        with self.assertRaises(b.BiliError) as ctx:
            b.fetch_view(http, {"bvid": "BV1E5UTzoEoC"})
        self.assertIn("视频不存在", str(ctx.exception))

        http2 = FakeHttp(lambda url, params: {"code": 0, "data": {"redirect_url": "https://x", "cid": 1}})
        with self.assertRaises(b.BiliError) as ctx2:
            b.fetch_view(http2, {"bvid": "BV1E5UTzoEoC"})
        self.assertIn("番剧", str(ctx2.exception))


class CookieAndWbiTests(unittest.TestCase):
    def test_wbi_mixin_and_sign(self):
        raw = "".join(chr(ord("a") + i % 26) for i in range(64))
        mixin = b.wbi_mixin_key(raw[:32], raw[32:])
        self.assertEqual(len(mixin), 32)
        self.assertEqual(mixin, "".join(raw[i] for i in b.MIXIN_KEY_ENC_TAB)[:32])
        with mock.patch.object(b.time, "time", return_value=1700000000):
            signed = b.wbi_sign({"b": "x!y", "a": "1"}, mixin)
        self.assertEqual(signed["wts"], "1700000000")
        self.assertEqual(signed["b"], "xy")
        base = dict(signed)
        base.pop("w_rid")
        query = urllib.parse.urlencode(dict(sorted(base.items())), quote_via=urllib.parse.quote, safe="")
        self.assertEqual(signed["w_rid"], hashlib.md5((query + mixin).encode()).hexdigest())

    def test_load_cookie_variants(self):
        args = SimpleNamespace(cookie=None, cookie_file=None, sessdata="abc%2Cdef")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BILI_COOKIE", None)
            self.assertEqual(b.load_cookie(args), "SESSDATA=abc%2Cdef")

        args2 = SimpleNamespace(cookie="SESSDATA=old; bili_jct=1", cookie_file=None, sessdata="new")
        self.assertEqual(b.load_cookie(args2), "bili_jct=1; SESSDATA=new")

        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "cookies.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# Netscape HTTP Cookie File\n")
                f.write(".bilibili.com\tTRUE\t/\tTRUE\t0\tSESSDATA\tvalue1\n")
                f.write("#HttpOnly_.bilibili.com\tTRUE\t/\tFALSE\t0\tbili_jct\tvalue2\n")
            args3 = SimpleNamespace(cookie=None, cookie_file=path, sessdata=None)
            self.assertEqual(b.load_cookie(args3), "SESSDATA=value1; bili_jct=value2")


class DashTests(unittest.TestCase):
    def setUp(self):
        self.payload = make_dash(
            [
                vstream(64, 12, 2_000_000, "v64_hevc"),   # 720P HEVC 码率更高
                vstream(64, 7, 1_500_000, "v64_avc"),     # 720P AVC
                vstream(32, 7, 900_000, "v32_avc"),
                vstream(120, 12, 9_000_000, "v120_hevc"), # 4K HEVC
            ],
            [
                astream(30216, 64_000, name="a_low"),
                astream(30280, 192_000, name="a_high"),
                astream(30232, 128_000, name="a_mid"),
            ],
        )

    def test_default_best_and_codec_preference(self):
        r = make_resolver(self.payload)
        res, err = r.fetch_dash(123, 127, "auto")
        self.assertIsNone(err)
        self.assertEqual(res["quality_id"], 120)
        self.assertEqual(res["video"]["url"], "https://cdn.example/v120_hevc.m4s")
        self.assertEqual(res["available_ids"], [120, 64, 32])
        res2, _ = r.fetch_dash(123, 64, "auto")
        self.assertEqual(res2["quality_id"], 64)
        # 同清晰度 auto 优先 AVC（兼容性），而不是码率更高的 HEVC
        self.assertEqual(res2["video"]["url"], "https://cdn.example/v64_avc.m4s")
        res3, _ = r.fetch_dash(123, 64, "hevc")
        self.assertEqual(res3["video"]["url"], "https://cdn.example/v64_hevc.m4s")
        self.assertEqual(res3["codec_note"], None)
        res4, _ = r.fetch_dash(123, 64, "av1")
        self.assertIsNotNone(res4["codec_note"])
        self.assertEqual(res4["quality_id"], 64)

    def test_quality_lower_bound_and_audio(self):
        r = make_resolver(self.payload)
        res, _ = r.fetch_dash(123, 112, "auto")  # 没有 1080P+，取 <=112 的最高 64
        self.assertEqual(res["quality_id"], 64)
        self.assertEqual(res["audio"]["id"], 30280)
        self.assertEqual(res["audio"]["url"], "https://cdn.example/a_high.m4s")
        self.assertEqual(res["video"]["backup_urls"], ["https://backup.example/x.m4s"])

    def test_dash_error(self):
        r = make_resolver({"code": 87007, "message": "充电专属"})
        res, err = r.fetch_dash(123, 127, "auto")
        self.assertIsNone(res)
        self.assertIn("充电专属", err)
        self.assertIn("87007", err)


class FakeSelectResolver(b.Resolver):
    def __init__(self, h5_map, dash_map):
        super().__init__(None, {"bvid": "BV1E5UTzoEoC", "aid": None})
        self.h5_map = h5_map
        self.dash_map = dash_map
        self.h5_calls = []

    def fetch_html5(self, cid, qn):
        self.h5_calls.append(qn)
        return self.h5_map.get(qn, (None, "no h5"))

    def fetch_dash(self, cid, qn, codec_pref):
        return self.dash_map.get(qn, (None, "no dash"))


def h5(q):
    return {"kind": "html5", "quality_id": q, "quality_name": f"q{q}", "segments": [{"url": f"u{q}"}]}


def dh(q):
    return {"kind": "dash", "quality_id": q, "quality_name": f"q{q}"}


class ResolveMediaTests(unittest.TestCase):
    def test_no_cookie_default_prefers_html5(self):
        r = FakeSelectResolver({80: (h5(64), None)}, {})
        res, _ = r.resolve_media(1, None, "auto", "auto", False)
        self.assertEqual((res["kind"], res["quality_id"]), ("html5", 64))
        self.assertEqual(r.h5_calls, [80])

    def test_explicit_720_uses_dash_when_html5_only_has_over_or_low(self):
        r = FakeSelectResolver({80: (h5(80), None), 64: (h5(16), None)}, {64: (dh(32), None)})
        res, _ = r.resolve_media(1, 64, "auto", "auto", False)
        self.assertEqual((res["kind"], res["quality_id"]), ("dash", 32))

    def test_explicit_720_prefers_html5_under_when_dash_missing(self):
        r = FakeSelectResolver({80: (h5(80), None), 64: (h5(16), None)}, {})
        res, _ = r.resolve_media(1, 64, "auto", "auto", False)
        self.assertEqual((res["kind"], res["quality_id"]), ("html5", 16))

    def test_explicit_480_chooses_dash_exact_over_html5_low(self):
        r = FakeSelectResolver({80: (h5(64), None), 32: (h5(16), None)}, {32: (dh(32), None)})
        res, _ = r.resolve_media(1, 32, "auto", "auto", False)
        self.assertEqual((res["kind"], res["quality_id"]), ("dash", 32))

    def test_tie_prefers_html5(self):
        r = FakeSelectResolver({80: (h5(64), None), 16: (h5(16), None)}, {16: (dh(16), None)})
        res, _ = r.resolve_media(1, 16, "auto", "auto", False)
        self.assertEqual(res["kind"], "html5")
        self.assertEqual(res["quality_id"], 16)

    def test_only_over_target_available_picks_lowest_over(self):
        r = FakeSelectResolver({80: (h5(16), None), 6: (h5(16), None)}, {6: (dh(16), None)})
        res, _ = r.resolve_media(1, 6, "auto", "auto", False)
        self.assertEqual((res["kind"], res["quality_id"]), ("html5", 16))

    def test_cookie_uses_dash_and_falls_back_to_html5_if_dash_low(self):
        r = FakeSelectResolver({80: (h5(64), None)}, {127: (dh(80), None)})
        res, _ = r.resolve_media(1, None, "auto", "auto", True)
        self.assertEqual((res["kind"], res["quality_id"]), ("dash", 80))
        self.assertEqual(r.h5_calls, [])

        r2 = FakeSelectResolver({80: (h5(64), None)}, {127: (dh(32), None)})
        res2, _ = r2.resolve_media(1, None, "auto", "auto", True)
        self.assertEqual((res2["kind"], res2["quality_id"]), ("html5", 64))

    def test_force_dash_and_errors(self):
        r = FakeSelectResolver({80: (h5(64), None)}, {})
        with self.assertRaises(b.BiliError):
            r.resolve_media(1, None, "auto", "dash", False)
        res, _ = r.resolve_media(1, None, "auto", "html5", False)
        self.assertEqual(res["kind"], "html5")
        r2 = FakeSelectResolver({}, {})
        with self.assertRaises(b.BiliError):
            r2.resolve_media(1, None, "auto", "auto", False)


class Html5Tests(unittest.TestCase):
    def test_segments_parse_and_sort(self):
        resp = {"code": 0, "data": {
            "quality": 64, "format": "mp4720", "accept_quality": [64, 16],
            "durl": [
                {"order": 2, "size": 20, "url": "https://cdn/seg2.mp4", "backup_url": "https://b/seg2.mp4"},
                {"order": 1, "size": 10, "url": "https://cdn/seg1.mp4"},
            ],
        }}
        http = FakeHttp(lambda url, params: resp)
        r = b.Resolver(http, {"bvid": "BV1E5UTzoEoC", "aid": None})
        res, err = r.fetch_html5(123, 80)
        self.assertIsNone(err)
        self.assertEqual(res["kind"], "html5")
        self.assertEqual(res["quality_id"], 64)
        self.assertEqual([s["order"] for s in res["segments"]], [1, 2])
        self.assertEqual(res["segments"][1]["backup_urls"], ["https://b/seg2.mp4"])
        # 确认请求参数是 html5 模式
        _, params = http.calls[0]
        self.assertEqual(params["platform"], "html5")
        self.assertEqual(params["high_quality"], "1")
        self.assertEqual(params["fnval"], "0")

    def test_html5_error(self):
        http = FakeHttp(lambda url, params: {"code": 87008, "message": "付费"})
        r = b.Resolver(http, {"bvid": "BV1E5UTzoEoC", "aid": None})
        res, err = r.fetch_html5(123, 80)
        self.assertIsNone(res)
        self.assertIn("付费", err)


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    payload = b""
    seen_ranges = []

    def do_GET(self):
        if self.path.startswith("/403"):
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/ignore"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            self.wfile.write(self.payload)
            return
        rng = self.headers.get("Range")
        type(self).seen_ranges.append(rng)
        if rng and rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0])
            if start >= len(self.payload):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(self.payload)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = self.payload[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(self.payload) - 1}/{len(self.payload)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            self.wfile.write(self.payload)

    def log_message(self, fmt, *args):
        pass


class DownloadFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = bytes(range(256)) * 1200  # 307200 bytes
        _RangeHandler.payload = cls.payload
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        _RangeHandler.seen_ranges = []
        self.http = b.HttpClient("", timeout=5)

    def tearDown(self):
        self.td.cleanup()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_fresh_download(self):
        dest = os.path.join(self.td.name, "out", "video.mp4")
        size = b.download_file(self.http, self.url("/file"), [], dest, "视频", expected_size=len(self.payload))
        self.assertEqual(size, len(self.payload))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.payload)
        self.assertFalse(os.path.exists(dest + ".part"))

    def test_resume_with_range(self):
        dest = os.path.join(self.td.name, "video.mp4")
        part = dest + ".part"
        with open(part, "wb") as f:
            f.write(self.payload[:65536])
        board = b.ProgressBoard(enabled=False)
        board.add("视频")
        size = b.download_file(self.http, self.url("/file"), [], dest, "视频", board=board,
                               expected_size=len(self.payload))
        self.assertEqual(size, len(self.payload))
        self.assertEqual(_RangeHandler.seen_ranges, ["bytes=65536-"])
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.payload)

    def test_fallback_to_backup_url_on_403(self):
        dest = os.path.join(self.td.name, "video.mp4")
        size = b.download_file(self.http, self.url("/403"), [self.url("/file")], dest, "视频",
                               expected_size=len(self.payload))
        self.assertEqual(size, len(self.payload))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.payload)

    def test_server_ignores_range_restarts_cleanly(self):
        dest = os.path.join(self.td.name, "video.mp4")
        with open(dest + ".part", "wb") as f:
            f.write(b"stale partial bytes")
        size = b.download_file(self.http, self.url("/ignore"), [], dest, "视频", expected_size=len(self.payload))
        self.assertEqual(size, len(self.payload))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.payload)

    def test_existing_complete_dest_is_skipped(self):
        dest = os.path.join(self.td.name, "video.mp4")
        with open(dest, "wb") as f:
            f.write(self.payload)
        size = b.download_file(self.http, self.url("/file"), [], dest, "视频", expected_size=len(self.payload))
        self.assertEqual(size, len(self.payload))
        self.assertEqual(_RangeHandler.seen_ranges, [])

    def test_unrecoverable_failure_raises(self):
        dest = os.path.join(self.td.name, "video.mp4")
        with self.assertRaises(b.BiliError):
            b.download_file(self.http, self.url("/403"), [], dest, "视频", expected_size=len(self.payload))


class BangumiAndAuthTests(unittest.TestCase):
    def test_parse_bangumi_targets(self):
        t, p = b.parse_target("https://www.bilibili.com/bangumi/play/ep3854828?from_spmid=666.25.episode.0", None)
        self.assertEqual(t, {"ep_id": "3854828"})
        self.assertTrue(b.is_bangumi_target(t))
        self.assertEqual(b.parse_target("https://www.bilibili.com/bangumi/play/ss28747", None)[0],
                         {"season_id": "28747"})
        self.assertEqual(b.parse_target("ep3854828", None)[0], {"ep_id": "3854828"})
        self.assertEqual(b.parse_target("ss28747", None)[0], {"season_id": "28747"})
        self.assertFalse(b.is_bangumi_target({"bvid": "BV1E5UTzoEoC", "aid": None}))

        class ShortHttp:
            def resolve_redirect(self, url):
                return "https://www.bilibili.com/bangumi/play/ep3854828?share_source=copy", ""

        t2, _ = b.parse_target("https://b23.tv/AbCdEfG", ShortHttp())
        self.assertEqual(t2, {"ep_id": "3854828"})

    def test_pgc_episodes_and_filename(self):
        season = {"title": "凡人修仙传", "episodes": [
            {"ep_id": 3854828, "cid": 44372004117, "title": "204", "long_title": "慕兰之战28",
             "duration": 1194000, "badge": "会员", "bvid": "BV1fwCozJEgq", "aid": 117768372358079},
            {"ep_id": 733316, "cid": 1022370693, "title": "1", "long_title": "凡人风起天南1重制版",
             "duration": 1203160, "badge": ""},
        ]}
        eps = b.pgc_episodes(season)
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0]["duration"], 1194)
        self.assertEqual(eps[0]["part"], "第204话 慕兰之战28")
        self.assertEqual(eps[1]["duration"], 1203)
        preview_name = b.output_bangumi_filename(season, eps[0], preview=True)
        full_name = b.output_bangumi_filename(season, eps[1], preview=False)
        self.assertIn("凡人修仙传", preview_name)
        self.assertIn("第204话 慕兰之战28", preview_name)
        self.assertIn("[ep3854828][试看].mp4", preview_name)
        self.assertNotIn("试看", full_name)
        self.assertTrue(full_name.endswith(".mp4"))

    def test_auth_label_expired_vip_is_regular(self):
        def expired(url, params):
            return {"code": 0, "data": {"isLogin": True, "uname": "tester", "vipStatus": 0, "vipType": 1,
                                        "vip": {"status": 0, "type": 1}}}

        http = FakeHttp(expired)
        http.cookie = "SESSDATA=value"
        self.assertEqual(b.Resolver(http, {}).auth_label(), "已登录 tester（普通账号）")

        def active(url, params):
            return {"code": 0, "data": {"isLogin": True, "uname": "tester", "vipStatus": 1, "vipType": 1,
                                        "vip": {"status": 1, "type": 1}}}

        http2 = FakeHttp(active)
        http2.cookie = "SESSDATA=value"
        self.assertEqual(b.Resolver(http2, {}).auth_label(), "已登录 tester（大会员）")

    def test_pgc_playurl_dash_and_preview(self):
        dash_payload = {"code": 0, "result": {
            "quality": 80, "is_preview": 0, "timelength": 1203198,
            "accept_quality": [80, 64, 32, 16],
            "dash": {
                "video": [
                    {"id": 80, "baseUrl": "https://cdn/v80.m4s", "bandwidth": 1500000, "codecid": 7,
                     "width": 1920, "height": 1080, "frameRate": "25"},
                    {"id": 64, "baseUrl": "https://cdn/v64.m4s", "bandwidth": 900000, "codecid": 7,
                     "width": 1280, "height": 720, "frameRate": "25"},
                ],
                "audio": [{"id": 30280, "baseUrl": "https://cdn/a.m4s", "bandwidth": 192000, "codecs": "mp4a.40.2"}],
            },
        }}
        preview_payload = {"code": 0, "result": {
            "quality": 64, "is_preview": 1, "timelength": 1193365, "format": "mp4",
            "accept_quality": [112, 80, 64, 32, 16],
            "durl": [{"order": 1, "size": 39344858, "length": 180160,
                      "url": "https://cdn/preview.mp4", "backup_url": "https://b/preview.mp4"}],
        }}

        def responder(url, params):
            return dash_payload if str(params.get("ep_id")) == "733316" else preview_payload

        http = FakeHttp(responder)
        r = b.Resolver(http, {"ep_id": "733316"})
        res, err = r.fetch_pgc_playurl("733316", 1022370693, 80, "auto")
        self.assertIsNone(err)
        self.assertEqual(res["kind"], "dash")
        self.assertEqual(res["quality_id"], 80)
        self.assertEqual(res["available_ids"], [80, 64])
        self.assertFalse(res["is_preview"])
        res2, err2 = r.fetch_pgc_playurl("3854828", 44372004117, 64, "auto")
        self.assertIsNone(err2)
        self.assertEqual(res2["kind"], "html5")
        self.assertEqual(res2["quality_id"], 64)
        self.assertTrue(res2["is_preview"])
        self.assertEqual(res2["preview_ms"], 180160)
        self.assertEqual(res2["segments"][0]["backup_urls"], ["https://b/preview.mp4"])
        # 确认请求的是 PGC 接口而不是 UGC 接口
        self.assertTrue(any("pgc/player/web/playurl" in c[0] for c in http.calls))

    def test_probe_pgc_preview_collects_actual_options(self):
        class PreviewResolver(b.Resolver):
            def fetch_pgc_playurl(self, ep_id, cid, qn, codec_pref="auto"):
                qmap = {127: 80, 112: 80, 80: 80, 64: 64, 32: 32, 16: 16}
                q = qmap.get(qn, 16)
                if qn == 127 or qn >= 80:
                    return {"kind": "html5", "quality_id": 80, "is_preview": True, "preview_ms": 180160,
                            "segments": [{"url": "u", "length": 180160, "size": 100}],
                            "accept_quality": [112, 80, 64, 32, 16]}, None
                return {"kind": "html5", "quality_id": q, "is_preview": True, "preview_ms": 180160,
                        "segments": [{"url": "u", "length": 180160, "size": 100}],
                        "accept_quality": [112, 80, 64, 32, 16]}, None

        r = PreviewResolver(FakeHttp(), {"ep_id": "3854828"})
        options, first, info = r.probe_pgc({"ep_id": 3854828, "cid": 44372004117}, "auto")
        self.assertEqual(options, [80, 64, 32, 16])
        self.assertTrue(info["preview"])
        self.assertTrue(first["is_preview"])

    def test_gui_cookie_text_extraction(self):
        import bili_dl_gui as g
        curl = "curl --url 'https://x' -b $'buvid3=abc; rpdid=|x\\'y; SESSDATA=ss%2C123; bili_jct=j' -H 'x: y'"
        self.assertEqual(g.extract_cookie_from_clipboard(curl), "buvid3=abc; rpdid=|x'y; SESSDATA=ss%2C123; bili_jct=j")
        self.assertEqual(g.extract_cookie_from_clipboard("Cookie: SESSDATA=abc; bili_jct=1\n"), "SESSDATA=abc; bili_jct=1")
        self.assertEqual(g.extract_cookie_from_clipboard("SESSDATA=abc"), "SESSDATA=abc")
        self.assertEqual(g.normalize_cookie_input("SESSDATA=abc"), "SESSDATA=abc")


if __name__ == "__main__":
    unittest.main(verbosity=2)
