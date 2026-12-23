#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bili_dl.py - B 站单链接视频下载器（免大会员）

一条命令：给链接就下载。零第三方 Python 依赖，仅用标准库。
- 不登录 / 无 Cookie：走 B 站 html5 播放接口，默认拿整段 MP4（多数视频 720P，部分可到 1080P，无需 ffmpeg 合并）。
- 可选 --cookie / --cookie-file / --sessdata：普通账号可拿服务端允许的 1080P DASH 流，自动合并音视频。
- 4K/8K/HDR/杜比等大会员权益由 B 站服务端控制，本工具不绕过会员鉴权，只下载当前账号实际有权拿到的最高清晰度。

示例：
  python bili_dl.py "https://www.bilibili.com/video/BV1E5UTzoEoC"
  python bili_dl.py "https://b23.tv/xxxx" -o D:\\Videos -q 720p
  python bili_dl.py BV1xx... --cookie-file cookie.txt -q 1080p
"""
from __future__ import annotations

import argparse
import hashlib
import http.client as http_client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "1.0.0"

UA_DEFAULT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
API_VIEW = "https://api.bilibili.com/x/web-interface/view"
API_NAV = "https://api.bilibili.com/x/web-interface/nav"
API_PLAYURL = "https://api.bilibili.com/x/player/playurl"
API_PLAYURL_WBI = "https://api.bilibili.com/x/player/wbi/playurl"
API_PGC_SEASON = "https://api.bilibili.com/pgc/view/web/season"
API_PGC_PLAYURL = "https://api.bilibili.com/pgc/player/web/playurl"

QUALITY_NAMES = {
    127: "8K 超高清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P 60帧",
    112: "1080P+ 高码率",
    80: "1080P 高清",
    74: "720P 60帧",
    64: "720P 高清",
    32: "480P 清晰",
    16: "360P 流畅",
    6: "240P 极速",
}
# 同清晰度下默认优先 AVC（兼容性最好），其次 HEVC、AV1
CODEC_PREF = ("avc", "hevc", "av1")
CODEC_ID_NAMES = {7: "avc", 12: "hevc", 13: "av1"}

QUALITY_ALIASES = {
    "8k": 127, "8k超清": 127,
    "dolby": 126, "杜比": 126, "杜比视界": 126,
    "hdr": 125,
    "4k": 120, "2160p": 120,
    "1080p60": 116, "1080p+": 112, "1080p": 80, "1080": 80,
    "720p60": 74, "720p": 64, "720": 64,
    "480p": 32, "480": 32,
    "360p": 16, "360": 16,
    "240p": 6, "240": 6,
}

# B 站 WBI 签名固定混淆表
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

CHUNK = 256 * 1024
SHORT_HOSTS = ("b23.tv", "bili2233.cn", "bili33.cn")
URL_RE = re.compile(r"https?://[^\s<>\"'，。；！？）】》]+", re.I)
SHORT_URL_RE = re.compile(
    r"(?<![\w./])((?:b23\.tv|bili2233\.cn|bili33\.cn)/[0-9A-Za-z._?=&%/-]+)", re.I
)
BVID_RE = re.compile(r"BV[0-9A-Za-z]{10}")
BARE_AVID_RE = re.compile(r"^av(\d+)$", re.I)
AVID_PATH_RE = re.compile(r"/video/av(\d+)", re.I)
AVID_QUERY_RE = re.compile(r"[?&]aid=(\d+)", re.I)
EP_PATH_RE = re.compile(r"/bangumi/play/ep(\d+)", re.I)
SS_PATH_RE = re.compile(r"/bangumi/play/ss(\d+)", re.I)
BARE_EP_RE = re.compile(r"^ep(\d+)$", re.I)
BARE_SS_RE = re.compile(r"^ss(\d+)$", re.I)

VIEW_ERROR_HINTS = {
    -400: "BV/av 号可能不正确",
    -403: "无权访问或受地区限制",
    -404: "视频不存在或已被删除",
    62002: "视频不可见（审核中/私密）",
    62004: "视频审核中",
    62012: "仅 UP 主自己可见",
}


class BiliError(Exception):
    """可预期的输入、接口或下载错误。"""


class DownloadError(BiliError):
    pass


class DownloadCancelled(BiliError):
    pass


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def setup_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def pick(d, *keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def to_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_url(url):
    url = (url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    return url


def fmt_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f}GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f}MB"
    if n >= 1024:
        return f"{n / 1024:.0f}KB"
    return f"{int(n)}B"


def fmt_duration(sec):
    sec = to_int(sec, 0) or 0
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_eta(sec):
    sec = max(0, int(round(sec)))
    m, s = divmod(sec, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fmt_mbps(bw):
    try:
        return f"{float(bw) / 1_000_000:.2f}Mbps"
    except (TypeError, ValueError):
        return "?Mbps"


def quality_name(qid):
    qid = to_int(qid)
    return QUALITY_NAMES.get(qid, f"qn={qid}")


def sanitize_filename(name, max_len=100):
    name = str(name or "")
    # Windows 文件名非法字符 + 控制字符
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    # Windows 保留设备名
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", name, re.I):
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "video"


# ---------------------------------------------------------------------------
# HTTP / WBI / Cookie
# ---------------------------------------------------------------------------

class HttpClient:
    def __init__(self, cookie="", ua=UA_DEFAULT, timeout=20.0, verbose=False):
        self.cookie = cookie or ""
        self.ua = ua or UA_DEFAULT
        self.timeout = timeout
        self.verbose = verbose
        self.ssl_ctx = ssl.create_default_context()

    def _browser_headers(self, with_cookie=True):
        headers = {
            "User-Agent": self.ua,
            "Referer": "https://www.bilibili.com/",
            "Origin": "https://www.bilibili.com",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if with_cookie and self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def api_headers(self):
        return self._browser_headers(with_cookie=True)

    def media_headers(self):
        # CDN 只需要 UA + Referer；不要把登录 Cookie 发给 CDN
        return {
            "User-Agent": self.ua,
            "Referer": "https://www.bilibili.com/",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        }

    def open(self, url, headers, timeout=None):
        req = urllib.request.Request(normalize_url(url), headers=headers)
        return urllib.request.urlopen(req, timeout=timeout or self.timeout, context=self.ssl_ctx)

    def get_json(self, url, params=None, retries=3):
        if params:
            query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="")
            full = url + ("&" if "?" in url else "?") + query
        else:
            full = url
        last = None
        for attempt in range(retries):
            try:
                if self.verbose:
                    eprint(f"[debug] GET {full}")
                with self.open(full, self.api_headers()) as resp:
                    raw = resp.read()
                return json.loads(raw.decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (412, 429, 500, 502, 503, 504) and attempt + 1 < retries:
                    time.sleep(1.0 + attempt * 1.5)
                    continue
                raise BiliError(f"接口请求失败: HTTP {e.code} {e.reason} ({url})")
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError,
                    http_client.HTTPException, json.JSONDecodeError) as e:
                last = e
                if attempt + 1 < retries:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise BiliError(f"网络请求失败: {e} ({url})")
        raise BiliError(f"接口请求失败: {last}")

    def resolve_redirect(self, url):
        """跟随短链，返回 (最终 URL, 页面正文前 64KB)。"""
        try:
            req = urllib.request.Request(normalize_url(url), headers=self._browser_headers(with_cookie=False))
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_ctx) as resp:
                final = resp.geturl()
                try:
                    body = resp.read(65536).decode("utf-8", errors="replace")
                except Exception:
                    body = ""
                return final, body
        except urllib.error.HTTPError as e:
            raise BiliError(f"短链请求失败: HTTP {e.code} {e.reason} ({url})")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise BiliError(f"短链解析失败: {e} ({url})")


def wbi_mixin_key(img_key, sub_key):
    raw = img_key + sub_key
    if len(raw) < 64:
        return ""
    return "".join(raw[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def wbi_sign(params, mixin_key):
    p = {str(k): re.sub(r"[!'()*]", "", str(v)) for k, v in params.items() if v is not None}
    p["wts"] = str(int(time.time()))
    p = dict(sorted(p.items()))
    query = urllib.parse.urlencode(p, quote_via=urllib.parse.quote, safe="")
    p["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return p


def normalize_cookie_text(raw, sessdata=None):
    """把 Cookie 头、SESSDATA 裸值、Netscape cookies.txt 文本规范为单行 Cookie 字符串。"""
    raw = (raw or "").strip().strip("\r\n")
    raw = raw.strip().strip("\r\n")
    if "\t" in raw and any(line.count("\t") >= 6 for line in raw.splitlines()):
        # Netscape cookies.txt 导出格式
        pairs = []
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#HttpOnly_"):
                s = s[len("#HttpOnly_"):]
            elif s.startswith("#"):
                continue
            cols = s.split("\t")
            if len(cols) >= 7:
                pairs.append(f"{cols[-2]}={cols[-1]}")
        raw = "; ".join(pairs)
    else:
        if raw.lower().startswith("cookie:"):
            raw = raw.split(":", 1)[1].strip()
        raw = " ".join(line.strip() for line in raw.splitlines() if line.strip())
    sess = sessdata
    if sess:
        sess = sess.strip()
        if sess.lower().startswith("sessdata="):
            sess = sess.split("=", 1)[1].strip()
        if not sess:
            raise BiliError("--sessdata 为空")
        if raw:
            parts = [p.strip() for p in raw.split(";") if p.strip()]
            parts = [p for p in parts if not p.upper().startswith("SESSDATA=")]
            parts.append(f"SESSDATA={sess}")
            raw = "; ".join(parts)
        else:
            raw = f"SESSDATA={sess}"
    if raw and "=" not in raw:
        raw = f"SESSDATA={raw}"
    if raw and ("\n" in raw or "\r" in raw):
        raise BiliError("Cookie 必须规范为单行 name=value; ... 格式")
    return raw


def load_cookie(args):
    raw = ""
    if getattr(args, "cookie", None):
        raw = args.cookie
    elif getattr(args, "cookie_file", None):
        try:
            with open(args.cookie_file, "r", encoding="utf-8-sig", errors="replace") as f:
                raw = f.read()
        except OSError as e:
            raise BiliError(f"读取 Cookie 文件失败: {e}")
    elif os.environ.get("BILI_COOKIE"):
        raw = os.environ["BILI_COOKIE"]
    return normalize_cookie_text(raw, getattr(args, "sessdata", None))


# ---------------------------------------------------------------------------
# 输入解析 / 视频信息
# ---------------------------------------------------------------------------

def _strip_url_punct(u):
    return u.rstrip('.,;:!?)]}>"\'，。；：！？）】》')


def parse_target(raw, http):
    """解析 URL / 短链 / BV / av / 分享文本；返回 (target_dict, page_from_url)。"""
    s = (raw or "").strip().strip('"').strip("'")
    if not s:
        raise BiliError("输入为空：需要 B 站视频链接、BV 号、av 号或 b23.tv 短链")
    m = URL_RE.search(s)
    url = _strip_url_punct(m.group(0)) if m else ""
    if not url:
        m2 = SHORT_URL_RE.search(s)
        if m2:
            url = "https://" + _strip_url_punct(m2.group(1))

    if url:
        page = None
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            if qs.get("p"):
                page = to_int(qs["p"][0])
                if page is not None and page < 1:
                    page = None
        except Exception:
            pass
        mb = BVID_RE.search(url)
        if mb:
            return {"bvid": mb.group(0), "aid": None}, page
        ma = AVID_PATH_RE.search(url) or AVID_QUERY_RE.search(url)
        if ma:
            return {"bvid": None, "aid": ma.group(1)}, page
        me = EP_PATH_RE.search(url)
        if me:
            return {"ep_id": me.group(1)}, None
        ms = SS_PATH_RE.search(url)
        if ms:
            return {"season_id": ms.group(1)}, None
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if host in SHORT_HOSTS or any(host.endswith("." + h) for h in SHORT_HOSTS):
            final, body = http.resolve_redirect(url)
            fp = page
            try:
                q2 = urllib.parse.parse_qs(urllib.parse.urlparse(final).query)
                if fp is None and q2.get("p"):
                    fp = to_int(q2["p"][0])
            except Exception:
                pass
            mb = BVID_RE.search(final)
            if mb:
                return {"bvid": mb.group(0), "aid": None}, fp
            ma = AVID_PATH_RE.search(final) or AVID_QUERY_RE.search(final)
            if ma:
                return {"bvid": None, "aid": ma.group(1)}, fp
            me = EP_PATH_RE.search(final)
            if me:
                return {"ep_id": me.group(1)}, None
            ms = SS_PATH_RE.search(final)
            if ms:
                return {"season_id": ms.group(1)}, None
            for blob in (urllib.parse.unquote(final), body):
                mb = BVID_RE.search(blob)
                if mb:
                    return {"bvid": mb.group(0), "aid": None}, fp
                me = EP_PATH_RE.search(blob)
                if me:
                    return {"ep_id": me.group(1)}, None
                ms = SS_PATH_RE.search(blob)
                if ms:
                    return {"season_id": ms.group(1)}, None
            raise BiliError(f"短链重定向后未找到 BV/av/ep/ss 编号: {final}")
        raise BiliError("URL 中未找到 BV/av/ep/ss 编号（仅支持 B 站普通投稿视频与番剧/影视剧集；直播、课程不在范围内）")

    # 没有 URL：接受裸 BV / av 号，或一段含 BV 号的分享文案
    mb = BVID_RE.search(s)
    if mb:
        return {"bvid": mb.group(0), "aid": None}, None
    ma = BARE_AVID_RE.match(s.strip())
    if ma:
        return {"bvid": None, "aid": ma.group(1)}, None
    stripped = s.strip()
    me = BARE_EP_RE.match(stripped)
    if me:
        return {"ep_id": me.group(1)}, None
    ms = BARE_SS_RE.match(stripped)
    if ms:
        return {"season_id": ms.group(1)}, None
    raise BiliError("无法识别输入：请给 B 站视频/番剧链接、BV 号、av 号、ep/ss 号或 b23.tv 短链")


def is_bangumi_target(target):
    return bool(isinstance(target, dict) and (target.get("ep_id") or target.get("season_id")))


def fetch_pgc_season(http, target):
    """番剧/影视 season 信息；返回 result 字典（含 episodes）。"""
    if target.get("ep_id"):
        params = {"ep_id": str(target["ep_id"])}
    elif target.get("season_id"):
        params = {"season_id": str(target["season_id"])}
    else:
        raise BiliError("不是番剧/影视目标")
    d = http.get_json(API_PGC_SEASON, params)
    code = d.get("code")
    if code != 0:
        hint = VIEW_ERROR_HINTS.get(code, "")
        msg = d.get("message") or d.get("msg") or ""
        raise BiliError(f"获取番剧信息失败: code={code} {msg}{('（' + hint + '）') if hint else ''}")
    season = d.get("result") or d.get("data") or {}
    if not season:
        raise BiliError("番剧接口未返回剧集信息")
    return season


def pgc_episodes(season):
    """规范化番剧剧集列表；duration 从毫秒换算为秒。"""
    episodes = []
    for i, ep in enumerate((season or {}).get("episodes") or [], 1):
        if not isinstance(ep, dict):
            continue
        cid = to_int(ep.get("cid"))
        ep_id = to_int(ep.get("ep_id") or ep.get("id"))
        if not cid or not ep_id:
            continue
        dur_raw = to_int(ep.get("duration"), 0) or 0
        dur_sec = dur_raw // 1000 if dur_raw > 10000 else dur_raw
        title = str(ep.get("title") or i).strip()
        long_title = str(ep.get("long_title") or "").strip()
        part = f"第{title}话 {long_title}".strip() if long_title else f"第{title}话"
        episodes.append({
            "page": i,
            "ep_id": ep_id,
            "cid": cid,
            "title": title,
            "long_title": long_title,
            "part": part,
            "display": part,
            "duration": dur_sec,
            "badge": str(ep.get("badge") or ""),
            "bvid": ep.get("bvid"),
            "aid": ep.get("aid"),
            "cover": ep.get("cover"),
        })
    return episodes


def output_bangumi_filename(season, ep, preview=False):
    title = sanitize_filename(str((season or {}).get("title") or "bangumi"), 70) or "bangumi"
    part = sanitize_filename(str(ep.get("part") or f"第{ep.get('title', ep.get('page', 1))}话"), 48)
    suffix = f" [ep{ep.get('ep_id')}]"
    if preview:
        suffix += "[试看]"
    return sanitize_filename(f"{title} - {part}{suffix}", 130) + ".mp4"


def fetch_view(http, target):
    params = {"bvid": target["bvid"]} if target.get("bvid") else {"aid": str(target["aid"])}
    d = http.get_json(API_VIEW, params)
    code = d.get("code")
    if code != 0:
        hint = VIEW_ERROR_HINTS.get(code, "")
        msg = d.get("message") or ""
        raise BiliError(f"获取视频信息失败: code={code} {msg}{('（' + hint + '）') if hint else ''}")
    data = d.get("data") or {}
    if data.get("redirect_url") or data.get("is_season"):
        raise BiliError("该链接是番剧/影视/课程等内容，暂仅支持普通投稿视频")
    if not data.get("pages") and not data.get("cid"):
        raise BiliError("视频信息缺少 cid/pages")
    return data


def view_pages(view):
    pages = []
    for i, p in enumerate(view.get("pages") or [], 1):
        if not isinstance(p, dict):
            continue
        cid = to_int(p.get("cid"))
        if not cid:
            continue
        pages.append({
            "page": to_int(p.get("page"), i) or i,
            "cid": cid,
            "part": str(p.get("part") or ""),
            "duration": to_int(p.get("duration"), 0) or 0,
        })
    if not pages and view.get("cid"):
        pages.append({
            "page": 1, "cid": to_int(view.get("cid")), "part": str(view.get("title") or ""),
            "duration": to_int(view.get("duration"), 0) or 0,
        })
    return pages


# ---------------------------------------------------------------------------
# 播放地址解析
# ---------------------------------------------------------------------------

def parse_quality(value):
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("", "best", "max", "auto", "最好", "最高"):
        return None
    if s in QUALITY_ALIASES:
        return QUALITY_ALIASES[s]
    if s.endswith("p") and s[:-1].isdigit():
        s = s[:-1]
    if s.isdigit():
        q = int(s)
        if q in QUALITY_NAMES or 1 <= q <= 127:
            return q
    raise BiliError(f"无法识别清晰度: {value}（可用 best / 1080p / 720p / 480p / 360p 或 qn 数字）")


def codec_from_stream(x):
    codecid = to_int(x.get("codecid"))
    if codecid in CODEC_ID_NAMES:
        return CODEC_ID_NAMES[codecid]
    codecs = str(x.get("codecs") or "").lower()
    if codecs.startswith("avc"):
        return "avc"
    if codecs.startswith(("hev", "hvc", "hevc")):
        return "hevc"
    if codecs.startswith("av01"):
        return "av1"
    if codecs.startswith("mp4a"):
        return "aac"
    if codecs.startswith("flac"):
        return "flac"
    if codecs.startswith(("ec-3", "eac3")):
        return "eac3"
    if codecs.startswith(("ac-3", "ac3")):
        return "ac3"
    return f"codecid={codecid}" if codecid is not None else "unknown"


def normalize_stream(x, kind):
    url = normalize_url(pick(x, "baseUrl", "base_url", "url", default="") or "")
    backups = pick(x, "backupUrl", "backup_url", "backup_urls", default=[]) or []
    if isinstance(backups, str):
        backups = [backups]
    backups = [normalize_url(u) for u in backups if u]
    obj = {
        "id": to_int(x.get("id"), 0) or 0,
        "url": url,
        "backup_urls": backups,
        "bandwidth": to_int(x.get("bandwidth"), 0) or 0,
        "mime_type": pick(x, "mimeType", "mime_type"),
        "codecs": x.get("codecs"),
        "codecid": to_int(x.get("codecid")),
        "codec": codec_from_stream(x),
    }
    if kind == "video":
        obj.update({
            "width": to_int(x.get("width")),
            "height": to_int(x.get("height")),
            "frame_rate": pick(x, "frameRate", "frame_rate"),
        })
    return obj


def playurl_error(code, message):
    hints = {
        -404: "视频不存在或已被删除",
        -403: "无权访问或受地区限制",
        -10403: "受地区限制，当前网络无法观看",
        87007: "充电专属内容，当前账号未解锁",
        87008: "付费内容，当前账号未解锁",
    }
    hint = hints.get(code, "")
    return f"code={code} {message or ''}{('（' + hint + '）') if hint else ''}".strip()


def parse_dash_data(data, qn, codec_pref="auto"):
    """从 playurl 的 data/result 字典解析 DASH 流并选出目标清晰度/编码；返回 (result, error)。"""
    dash = data.get("dash") or {}
    videos = [normalize_stream(x, "video") for x in (dash.get("video") or []) if isinstance(x, dict)]
    videos = [v for v in videos if v.get("url")]
    audios = [normalize_stream(x, "audio") for x in (dash.get("audio") or []) if isinstance(x, dict)]
    audios = [a for a in audios if a.get("url")]
    if not audios:
        extras = []
        for key in ("dolby", "flac"):
            obj = dash.get(key) or {}
            arr = obj.get("audio") if isinstance(obj, dict) else None
            if isinstance(arr, dict):
                arr = [arr]
            for x in arr or []:
                if isinstance(x, dict):
                    n = normalize_stream(x, "audio")
                    if n.get("url"):
                        extras.append(n)
        audios = extras
    if not videos:
        return None, "DASH 未返回视频流（可能需要登录 Cookie，或该视频仅提供整段 MP4）"
    ids = sorted({v["id"] for v in videos if v.get("id")}, reverse=True)
    if not ids:
        return None, "DASH 视频流缺少清晰度 ID"
    if qn is None:
        chosen_id = ids[0]
    else:
        lower = [i for i in ids if i <= qn]
        chosen_id = max(lower) if lower else min(ids)
    pool = [v for v in videos if v["id"] == chosen_id]
    codec_note = None
    if codec_pref != "auto":
        filtered = [v for v in pool if v.get("codec") == codec_pref]
        if filtered:
            pool = filtered
        else:
            codec_note = f"{quality_name(chosen_id)} 没有 {codec_pref} 编码，已用其他编码代替"
    if codec_pref == "auto":
        pool.sort(key=lambda v: (
            CODEC_PREF.index(v["codec"]) if v.get("codec") in CODEC_PREF else 99,
            -(v.get("bandwidth") or 0),
        ))
    else:
        pool.sort(key=lambda v: -(v.get("bandwidth") or 0))
    video = pool[0]
    audios.sort(key=lambda a: -(a.get("bandwidth") or 0))
    audio = audios[0] if audios else None
    return {
        "kind": "dash",
        "quality_id": chosen_id,
        "quality_name": quality_name(chosen_id),
        "video": video,
        "audio": audio,
        "available_ids": ids,
        "returned_quality": to_int(data.get("quality")),
        "codec_note": codec_note,
        "accept_quality": data.get("accept_quality") or [],
    }, None


def parse_durl_data(data, preview=False, source="pgc"):
    """解析整段 MP4（durl）响应，返回与 html5 结果同结构的 dict；失败返回 (None, error)。"""
    segs = []
    for i, x in enumerate(data.get("durl") or []):
        if not isinstance(x, dict):
            continue
        u = normalize_url(pick(x, "url", "base_url", "baseUrl", default="") or "")
        if not u:
            continue
        backups = pick(x, "backup_url", "backupUrl", "backup_urls", default=[]) or []
        if isinstance(backups, str):
            backups = [backups]
        backups = [normalize_url(b) for b in backups if b]
        order = to_int(x.get("order"), i + 1 if i > 0 else 1)
        segs.append({
            "url": u, "backup_urls": backups, "size": to_int(x.get("size")),
            "length": to_int(x.get("length")), "order": order if order is not None else i + 1,
        })
    if not segs:
        return None, "接口未返回可下载地址（durl 为空）"
    segs.sort(key=lambda s: s["order"])
    qid = to_int(data.get("quality"), 64) or 64
    return {
        "kind": "html5",
        "quality_id": qid,
        "quality_name": quality_name(qid),
        "segments": segs,
        "format": data.get("format") or "mp4",
        "accept_quality": data.get("accept_quality") or [],
        "source": source,
        "is_preview": bool(preview),
        "timelength": to_int(data.get("timelength")),
        "preview_ms": segs[0].get("length"),
    }, None


class Resolver:
    def __init__(self, http, target):
        self.http = http
        self.target = target
        self._nav = None
        self._mixin = ""
        self._auth_printed = False

    def _target_params(self):
        if self.target.get("bvid"):
            return {"bvid": self.target["bvid"]}
        return {"aid": str(self.target["aid"])}

    def _ensure_nav(self):
        if self._nav is not None:
            return self._nav, self._mixin
        try:
            nav = self.http.get_json(API_NAV, params={"web_location": "333.1387"}, retries=2)
        except BiliError as e:
            if self.http.verbose:
                eprint(f"[debug] nav 请求失败，使用未签名 playurl: {e}")
            self._nav = {}
            self._mixin = ""
            return self._nav, self._mixin
        data = nav.get("data") or {}
        wbi_img = data.get("wbi_img") or {}
        img_url = wbi_img.get("img_url") or ""
        sub_url = wbi_img.get("sub_url") or ""
        img_key = os.path.basename(urllib.parse.urlparse(img_url).path).split(".")[0]
        sub_key = os.path.basename(urllib.parse.urlparse(sub_url).path).split(".")[0]
        self._mixin = wbi_mixin_key(img_key, sub_key)
        self._nav = nav
        return self._nav, self._mixin

    def auth_label(self):
        if not self.http.cookie:
            return "游客（未提供 Cookie）"
        nav, _ = self._ensure_nav()
        data = (nav or {}).get("data") or {}
        if not data.get("isLogin"):
            return "Cookie 无效/未登录（按游客画质下载）"
        vip_obj = data.get("vip") if isinstance(data.get("vip"), dict) else {}
        vip = (data.get("vipStatus") == 1) or (vip_obj.get("status") == 1)
        return f"已登录 {data.get('uname') or ''}（{'大会员' if vip else '普通账号'}）".strip()

    def fetch_html5(self, cid, qn):
        params = self._target_params()
        params.update({
            "cid": str(cid), "qn": str(qn), "fnval": "0",
            "platform": "html5", "high_quality": "1",
        })
        try:
            d = self.http.get_json(API_PLAYURL, params)
        except BiliError as e:
            return None, str(e)
        code = d.get("code")
        if code != 0:
            return None, playurl_error(code, d.get("message"))
        data = d.get("data") or {}
        segs = []
        for i, x in enumerate(data.get("durl") or []):
            if not isinstance(x, dict):
                continue
            u = normalize_url(pick(x, "url", "base_url", "baseUrl", default="") or "")
            if not u:
                continue
            backups = pick(x, "backup_url", "backupUrl", "backup_urls", default=[]) or []
            if isinstance(backups, str):
                backups = [backups]
            backups = [normalize_url(b) for b in backups if b]
            order = to_int(x.get("order"), i + 1 if i > 0 else 1)
            segs.append({
                "url": u, "backup_urls": backups, "size": to_int(x.get("size")),
                "length": to_int(x.get("length")), "order": order if order is not None else i + 1,
            })
        if not segs:
            return None, "接口未返回可下载地址（durl 为空）"
        segs.sort(key=lambda s: s["order"])
        qid = to_int(data.get("quality"), 64) or 64
        return {
            "kind": "html5",
            "quality_id": qid,
            "quality_name": quality_name(qid),
            "segments": segs,
            "format": data.get("format") or "mp4",
            "accept_quality": data.get("accept_quality") or [],
        }, None

    def fetch_dash(self, cid, qn, codec_pref):
        nav, mixin = self._ensure_nav()
        params = self._target_params()
        params.update({
            "cid": str(cid), "qn": str(qn), "fnval": "4048", "fourk": "1", "try_look": "1",
        })
        if mixin:
            params = wbi_sign(params, mixin)
            url = API_PLAYURL_WBI
        else:
            url = API_PLAYURL
        try:
            d = self.http.get_json(url, params)
        except BiliError as e:
            return None, str(e)
        code = d.get("code")
        if code != 0:
            return None, playurl_error(code, d.get("message"))
        data = d.get("data") or {}
        return parse_dash_data(data, qn, codec_pref)

    def fetch_pgc_playurl(self, ep_id, cid, qn, codec_pref="auto"):
        """番剧/影视 PGC playurl；返回 (result, error)。
        免费/已解锁剧集通常返回 DASH（kind=dash）；受限剧集可能返回试看整段 MP4（kind=html5, is_preview=True）。"""
        params = {
            "ep_id": str(ep_id), "cid": str(cid), "qn": str(qn),
            "fnval": "4048", "fourk": "1",
        }
        try:
            d = self.http.get_json(API_PGC_PLAYURL, params)
        except BiliError as e:
            return None, str(e)
        code = d.get("code")
        if code != 0:
            return None, playurl_error(code, d.get("message") or d.get("msg"))
        data = d.get("result") or d.get("data") or {}
        if not data:
            return None, "番剧播放接口未返回数据"
        preview = bool(to_int(data.get("is_preview"), 0))
        dash = data.get("dash") or {}
        if dash.get("video"):
            res, err = parse_dash_data(data, qn, codec_pref)
            if not res:
                return None, err
            res["source"] = "pgc"
            res["is_preview"] = preview
            res["timelength"] = to_int(data.get("timelength"))
            return res, None
        res, err = parse_durl_data(data, preview=preview, source="pgc")
        if not res:
            return None, err
        return res, None

    def probe_pgc(self, ep, codec_pref="auto"):
        """探测某集实际可下载的清晰度；返回 (options, first_result, info)。"""
        first, err = self.fetch_pgc_playurl(ep["ep_id"], ep["cid"], 127, codec_pref)
        if not first:
            raise BiliError(f"获取番剧播放地址失败：{err}")
        if first["kind"] == "dash":
            options = sorted(first.get("available_ids") or [first["quality_id"]], reverse=True)
            return options, first, {"preview": bool(first.get("is_preview"))}
        # 整段 MP4：按 accept_quality 逐档请求，收集实际下发的档位（例如 VIP 试看与部分老番）
        probed = {first["quality_id"]: first}
        aq = []
        for q in first.get("accept_quality") or []:
            qi = to_int(q)
            if qi and qi not in aq:
                aq.append(qi)
        highest = first["quality_id"]
        for q in sorted(aq, reverse=True):
            if q >= highest or q in probed:
                continue
            r, _e = self.fetch_pgc_playurl(ep["ep_id"], ep["cid"], q, codec_pref)
            if r and r["kind"] == "html5" and bool(r.get("is_preview")) == bool(first.get("is_preview")):
                probed[r["quality_id"]] = r
        options = sorted(probed.keys(), reverse=True)
        return options, first, {"preview": bool(first.get("is_preview"))}

    def resolve_pgc_media(self, ep, target_qn, codec_pref="auto"):
        qn = 127 if target_qn is None else target_qn
        res, err = self.fetch_pgc_playurl(ep["ep_id"], ep["cid"], qn, codec_pref)
        if not res:
            raise BiliError(f"获取番剧播放地址失败：{err}")
        return res

    def resolve_media(self, cid, target_qn, codec_pref="auto", mode="auto", cookie_present=False):
        notes = []
        h5_qn = 80 if target_qn is None else min(target_qn, 80)
        dash_qn = 127 if target_qn is None else target_qn

        if mode == "html5":
            h5, h5err = self.fetch_html5(cid, h5_qn)
            if h5:
                return h5, notes
            dash, derr = self.fetch_dash(cid, dash_qn, codec_pref)
            if dash:
                notes.append(f"html5 直链不可用（{h5err}），已改用 DASH")
                return dash, notes
            raise BiliError(f"获取播放地址失败：{h5err or derr}")

        if mode == "dash":
            dash, derr = self.fetch_dash(cid, dash_qn, codec_pref)
            if dash:
                return dash, notes
            raise BiliError(f"获取 DASH 播放地址失败：{derr}")

        # auto：无 Cookie 时默认优先 html5 整段 MP4（多数视频 720P，部分可到 1080P）
        if not cookie_present:
            if target_qn is None:
                h5, h5err = self.fetch_html5(cid, 80)
                if h5:
                    return h5, notes
                dash, derr = self.fetch_dash(cid, 127, codec_pref)
                if dash:
                    notes.append(f"html5 直链不可用（{h5err}），已改用 DASH")
                    return dash, notes
                raise BiliError(f"获取播放地址失败：{h5err or derr}")

            # 指定清晰度：同时看 DASH 与 html5 的实际下发（html5 的 qn 语义因视频而异）
            pool = []
            errors = []
            dash, derr = self.fetch_dash(cid, dash_qn, codec_pref)
            if dash:
                pool.append(("dash", dash))
            else:
                errors.append(derr)
            h5_candidates = []
            hb, hberr = self.fetch_html5(cid, 80)
            if hb:
                h5_candidates.append(hb)
            elif hberr:
                errors.append(hberr)
            if target_qn != 80:
                ht, hterr = self.fetch_html5(cid, max(6, min(target_qn, 80)))
                if ht and not any(
                    c["quality_id"] == ht["quality_id"] and c["segments"][0]["url"] == ht["segments"][0]["url"]
                    for c in h5_candidates
                ):
                    h5_candidates.append(ht)
                elif hterr and not hb:
                    errors.append(hterr)
            for h in h5_candidates:
                pool.append(("h5", h))
            if not pool:
                raise BiliError(f"获取播放地址失败：{'; '.join(e for e in errors if e) or '无可用流'}")
            under = [(src, r) for src, r in pool if r["quality_id"] <= target_qn]
            if under:
                best_q = max(r["quality_id"] for _, r in under)
                tied = [(src, r) for src, r in under if r["quality_id"] == best_q]
            else:
                low_q = min(r["quality_id"] for _, r in pool)
                tied = [(src, r) for src, r in pool if r["quality_id"] == low_q]
            # 同清晰度优先 html5（整段 MP4，无需 ffmpeg 合并）
            for src, r in tied:
                if src == "h5":
                    return r, notes
            return tied[0][1], notes

        # 有 Cookie：先 DASH（可到 1080P），低于 720P 时再看 html5 是否更高
        dash, derr = self.fetch_dash(cid, dash_qn, codec_pref)
        if dash:
            if (target_qn is None or target_qn >= 64) and dash["quality_id"] < 64:
                h5, h5err = self.fetch_html5(cid, h5_qn)
                if h5 and h5["quality_id"] > dash["quality_id"]:
                    notes.append("DASH 实际清晰度低于 html5 直链，已改用更高的直链清晰度")
                    return h5, notes
            return dash, notes
        h5, h5err = self.fetch_html5(cid, h5_qn)
        if h5:
            notes.append(f"DASH 不可用（{derr}），已改用 html5 直链")
            return h5, notes
        raise BiliError(f"获取播放地址失败：{derr or h5err}")


# ---------------------------------------------------------------------------
# 进度显示
# ---------------------------------------------------------------------------

class ProgressBoard:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.lock = threading.Lock()
        self.items = {}
        self.order = []
        self.stop_evt = threading.Event()
        self.thread = None
        self.tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        self.last_len = 0
        self.last_plain_print = 0.0

    def add(self, label, total=None):
        with self.lock:
            if label not in self.items:
                self.order.append(label)
                now = time.monotonic()
                self.items[label] = {"done": 0, "base": 0, "total": total, "t0": now}

    def seed(self, label, done, total=None):
        with self.lock:
            if label not in self.items:
                self.order.append(label)
                self.items[label] = {"done": done, "base": done, "total": total, "t0": time.monotonic()}
            else:
                it = self.items[label]
                it["done"] = done
                it["base"] = done
                it["t0"] = time.monotonic()
                if total:
                    it["total"] = total

    def set_total(self, label, total):
        with self.lock:
            if label in self.items and total:
                self.items[label]["total"] = total

    def finish(self, label, size):
        with self.lock:
            it = self.items.get(label)
            if it is not None:
                it["done"] = size
                it["total"] = size

    def advance(self, label, n):
        with self.lock:
            it = self.items.get(label)
            if it is None:
                return
            it["done"] += n
        if not self.tty and self.enabled and time.monotonic() - self.last_plain_print >= 3.0:
            self.render(False)

    def _format_locked(self, now):
        parts = []
        total_done = 0
        total_size = 0
        all_total = bool(self.order)
        speed_sum = 0.0
        for label in self.order:
            it = self.items[label]
            done = it["done"]
            total = it["total"]
            elapsed = max(now - it["t0"], 0.001)
            speed = max(0, done - it["base"]) / elapsed
            speed_sum += speed
            if total:
                pct = min(100.0, done * 100.0 / total)
                if done >= total:
                    parts.append(f"{label} 100.0% {fmt_size(total)} 已完成")
                else:
                    parts.append(f"{label} {pct:5.1f}% {fmt_size(done)}/{fmt_size(total)} {fmt_size(speed)}/s")
                total_done += min(done, total)
                total_size += total
            else:
                all_total = False
                parts.append(f"{label} {fmt_size(done)} {fmt_size(speed)}/s")
        line = " | ".join(parts)
        if all_total and total_size > 0:
            remaining = max(0, total_size - total_done)
            if remaining <= 0:
                line += " | 完成"
            elif speed_sum > 1:
                line += f" | 剩 {fmt_eta(remaining / speed_sum)}"
        return line

    def render(self, final=False):
        if not self.enabled:
            return
        with self.lock:
            if not self.order:
                return
            line = self._format_locked(time.monotonic())
        if self.tty:
            pad = max(0, self.last_len - len(line))
            sys.stdout.write("\r" + line + " " * pad + ("\n" if final else ""))
            sys.stdout.flush()
            self.last_len = len(line)
        else:
            now = time.monotonic()
            if final or now - self.last_plain_print >= 3.0:
                print("[进度] " + line, flush=True)
                self.last_plain_print = now

    def start(self):
        if not self.enabled or not self.tty:
            return
        self.stop_evt.clear()
        self.last_plain_print = time.monotonic()

        def loop():
            while not self.stop_evt.wait(0.2):
                self.render(False)

        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def stop(self):
        if not self.enabled:
            return
        self.stop_evt.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
            self.thread = None
        self.render(True)


# ---------------------------------------------------------------------------
# 下载 / 合并
# ---------------------------------------------------------------------------

def _content_range_total(value):
    if not value:
        return None
    m = re.search(r"/\s*(\d+)\s*$", value)
    return to_int(m.group(1)) if m else None


def download_file(http, url, backup_urls, dest, label, board=None, expected_size=None, verbose=False,
                  cancel_event=None):
    """下载单个流到 dest，.part 断点续传，主 URL 失败自动切换备用 URL。返回字节数。"""
    if not os.path.isdir(os.path.dirname(os.path.abspath(dest))):
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        size = os.path.getsize(dest)
        if expected_size is None or size == expected_size:
            if board:
                board.seed(label, size, expected_size or size)
            return size
        try:
            os.remove(dest)
        except OSError:
            pass

    part = dest + ".part"
    urls = []
    seen = set()
    for u in [url] + list(backup_urls or []):
        if u:
            nu = normalize_url(u)
            if nu not in seen:
                seen.add(nu)
                urls.append(nu)
    if not urls:
        raise DownloadError(f"{label}: 没有可用的下载地址")

    last_err = None
    for ui, u in enumerate(urls):
        for attempt in range(3):
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("已取消下载")
            start = os.path.getsize(part) if os.path.exists(part) else 0
            headers = http.media_headers()
            if start > 0:
                headers["Range"] = f"bytes={start}-"
            if verbose:
                eprint(f"[debug] 下载 {label} 地址#{ui + 1} 第{attempt + 1}次 Range={headers.get('Range', '-')}")
            try:
                resp = http.open(u, headers, timeout=http.timeout)
                with resp:
                    status = getattr(resp, "status", None) or resp.getcode()
                    if start > 0 and status == 200:
                        # 服务端忽略 Range：从头写
                        start = 0
                        mode = "wb"
                    elif start > 0 and status == 206:
                        mode = "ab"
                    elif start == 0 and status in (200, 206):
                        mode = "wb"
                    else:
                        raise DownloadError(f"意外的 HTTP 状态 {status}")

                    total = None
                    cr_total = _content_range_total(resp.headers.get("Content-Range"))
                    clen = resp.headers.get("Content-Length")
                    clen_i = to_int(clen)
                    if cr_total:
                        total = cr_total
                    elif clen_i is not None:
                        total = (start + clen_i) if (status == 206 and start > 0) else clen_i
                    if total is None:
                        total = expected_size
                    if board:
                        board.seed(label, start, total)
                    if total is not None and start >= total:
                        if os.path.exists(part):
                            os.replace(part, dest)
                            if board:
                                board.finish(label, total)
                            return os.path.getsize(dest)
                        # 本地无文件但声称已到总量：回到开头重下
                        start = 0
                        mode = "wb"
                        with open(part, "wb"):
                            pass
                    with open(part, mode) as f:
                        while True:
                            if cancel_event is not None and cancel_event.is_set():
                                raise DownloadCancelled("已取消下载")
                            chunk = resp.read(CHUNK)
                            if not chunk:
                                break
                            f.write(chunk)
                            if board:
                                board.advance(label, len(chunk))
                final_size = os.path.getsize(part) if os.path.exists(part) else 0
                if total is not None and final_size < total:
                    raise DownloadError(f"下载不完整: {fmt_size(final_size)}/{fmt_size(total)}")
                if final_size <= 0:
                    raise DownloadError("下载结果为空")
                os.replace(part, dest)
                if board:
                    board.finish(label, final_size)
                return final_size
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 416 and start > 0:
                    cur = os.path.getsize(part) if os.path.exists(part) else 0
                    cr = e.headers.get("Content-Range") if e.headers else None
                    hint = _content_range_total(cr) or expected_size
                    if hint and cur >= hint:
                        os.replace(part, dest)
                        return cur
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    continue
                if e.code in (401, 403, 410):
                    # 直链过期或拒绝：换备用 URL，不再耗重试
                    if verbose:
                        eprint(f"[debug] {label} 地址#{ui + 1} 返回 HTTP {e.code}，切换备用地址")
                    break
                if attempt < 2:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                break
            except DownloadError as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError,
                    http_client.HTTPException) as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                break

    if os.path.exists(part):
        sz = os.path.getsize(part)
        if expected_size and sz == expected_size:
            os.replace(part, dest)
            return sz
        if board:
            with board.lock:
                total_b = (board.items.get(label) or {}).get("total")
            if total_b and sz >= total_b:
                os.replace(part, dest)
                return sz
    raise DownloadError(f"{label} 下载失败（已重试全部地址）: {last_err}")


def download_dash_streams(http, result, tmpdir, board, verbose=False, cancel_event=None):
    video = result["video"]
    audio = result.get("audio")
    vpath = os.path.join(tmpdir, "video.m4s")
    apath = os.path.join(tmpdir, "audio.m4s") if audio else None
    board.add("视频")
    if audio:
        board.add("音频")
    errors = []

    def worker(stream, dest, label):
        try:
            download_file(http, stream["url"], stream.get("backup_urls"), dest, label,
                          board=board, verbose=verbose, cancel_event=cancel_event)
        except Exception as e:  # 交给主线程统一抛出
            errors.append((label, e))

    t = None
    if audio:
        t = threading.Thread(target=worker, args=(audio, apath, "音频"), daemon=True)
        t.start()
    worker(video, vpath, "视频")
    if t is not None:
        t.join()
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("已取消下载")
    if errors:
        label, e = errors[0]
        raise BiliError(f"{label}流下载失败: {e}")
    return vpath, apath


def download_progressive(http, result, tmpdir, board, verbose=False, cancel_event=None):
    segs = result["segments"]
    paths = []
    multi = len(segs) > 1
    if not multi:
        board.add("视频")
    for i, seg in enumerate(segs, 1):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("已取消下载")
        label = f"分段{i}" if multi else "视频"
        if multi:
            board.add(label)
        dest = os.path.join(tmpdir, f"seg_{i:03d}.mp4")
        download_file(http, seg["url"], seg.get("backup_urls"), dest, label,
                      board=board, expected_size=seg.get("size"), verbose=verbose,
                      cancel_event=cancel_event)
        paths.append(dest)
    return paths


def run_ffmpeg(cmd, cwd=None, timeout=7200, verbose=False):
    if verbose:
        eprint("[debug] " + " ".join(cmd))
    kwargs = {
        "cwd": cwd, "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE, "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        p = subprocess.run(cmd, **kwargs)
    except FileNotFoundError:
        raise BiliError("未找到 ffmpeg，请安装并加入 PATH")
    except subprocess.TimeoutExpired:
        raise BiliError("ffmpeg 执行超时")
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or b"").decode("utf-8", errors="replace").strip()
        raise BiliError("ffmpeg 合并失败: " + (msg[-800:] if msg else f"exit {p.returncode}"))


def merge_dash(ffmpeg, video_path, audio_path, out_path, verbose=False):
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", video_path]
    if audio_path:
        cmd += ["-i", audio_path]
    cmd += ["-map", "0:v:0"]
    if audio_path:
        cmd += ["-map", "1:a:0"]
    cmd += ["-c", "copy", "-movflags", "+faststart", "-f", "mp4", out_path]
    run_ffmpeg(cmd, verbose=verbose)


def concat_segments(ffmpeg, paths, tmpdir, out_path, verbose=False):
    list_path = os.path.join(tmpdir, "concat.txt")
    with open(list_path, "w", encoding="utf-8", newline="\n") as f:
        for p in paths:
            safe_name = os.path.basename(p).replace("'", "'\\''")
            f.write(f"file '{safe_name}'\n")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", "concat.txt",
        "-c", "copy", "-movflags", "+faststart", "-f", "mp4", out_path,
    ]
    run_ffmpeg(cmd, cwd=tmpdir, verbose=verbose)


def looks_like_mp4(path):
    try:
        with open(path, "rb") as f:
            return b"ftyp" in f.read(64)
    except OSError:
        return False


def describe_media(result):
    if result["kind"] == "dash":
        v = result["video"]
        a = result.get("audio")
        s = (
            f"DASH | {result['quality_name']} ({result['quality_id']}) | "
            f"{v.get('width')}x{v.get('height')} {v.get('frame_rate') or '?'}fps "
            f"{v.get('codec')} {fmt_mbps(v.get('bandwidth'))}"
        )
        if a:
            s += f" + 音频 {a.get('codec')} {fmt_mbps(a.get('bandwidth'))}"
        else:
            s += " + 无音轨"
        return s
    segs = result["segments"]
    total = sum(s.get("size") or 0 for s in segs)
    size_s = f" | 约 {fmt_size(total)}" if total else ""
    return f"html5 直链 | {result['quality_name']} ({result['quality_id']}) | {result.get('format') or 'mp4'} 整段 MP4{size_s}"


def output_filename(view, pg, total_pages):
    title = sanitize_filename(str(view.get("title") or "bilibili"), 80) or "bilibili"
    bvid = view.get("bvid") or f"av{view.get('aid')}"
    base = f"{title} [{bvid}]"
    if total_pages > 1:
        base += f" P{int(pg.get('page') or 1):02d}"
        part = sanitize_filename(str(pg.get("part") or ""), 40)
        if part and part != title:
            base += f" {part}"
    return sanitize_filename(base, 120) + ".mp4"


def build_arg_parser():
    epilog = (
        "示例:\n"
        "  python bili_dl.py \"https://www.bilibili.com/video/BV1E5UTzoEoC\"\n"
        "  python bili_dl.py \"https://b23.tv/xxxx\" -o D:\\Videos -q 720p\n"
        "  python bili_dl.py BV1xx... --cookie-file cookie.txt -q 1080p\n"
        "  python bili_dl.py \"https://www.bilibili.com/video/BV1xx...?p=2\" --all-pages -o D:\\Videos\n"
    )
    p = argparse.ArgumentParser(
        prog="bili_dl",
        description="B 站单链接视频下载器（免大会员；无 Cookie 默认 html5 整段 MP4，多数 720P、部分 1080P）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    p.add_argument("url", nargs="?", help="视频链接 / BV 号 / av 号 / b23.tv 短链；省略则交互输入")
    p.add_argument("-o", "--output", default="downloads", help="保存目录（默认 ./downloads）")
    p.add_argument("-q", "--quality", default="best",
                   help="best（默认）或 1080p / 1080p60 / 720p / 480p / 360p / 240p 或 qn 数字（如 80/64/32）")
    p.add_argument("--codec", choices=["auto", "avc", "hevc", "av1"], default="auto",
                   help="DASH 视频编码偏好；auto 同清晰度优先 avc 兼容性最好（默认 auto）")
    p.add_argument("--page", type=int, default=None, help="分P 序号（1 开始）；默认取链接里的 ?p= 或 P1")
    p.add_argument("--all-pages", action="store_true", dest="all_pages", help="下载全部分P")
    p.add_argument("--mode", choices=["auto", "html5", "dash"], default="auto",
                   help="auto（默认）：无 Cookie 走 html5 720P；dash：强制 DASH 音视频合并（需要 ffmpeg）")
    p.add_argument("--cookie", default=None, help="Cookie 字符串（SESSDATA=...; ...）")
    p.add_argument("--cookie-file", default=None, help="Cookie 文本文件或 Netscape cookies.txt")
    p.add_argument("--sessdata", default=None, help="只给 SESSDATA 值（自动拼 Cookie）")
    p.add_argument("--list", "--info", action="store_true", dest="list_only", help="只解析并显示清晰度/流信息，不下载")
    p.add_argument("--force", action="store_true", help="输出文件已存在时重新下载覆盖")
    p.add_argument("--no-progress", action="store_true", help="不显示进度条")
    p.add_argument("--timeout", type=float, default=20.0, help="网络超时秒数（默认 20）")
    p.add_argument("--verbose", action="store_true", help="输出调试日志（不打印 Cookie）")
    p.add_argument("--version", action="version", version=f"bili-dl {__version__}")
    return p


def main(argv=None):
    setup_console()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    raw = args.url
    if not raw:
        if sys.stdin.isatty():
            try:
                raw = input("请输入 B 站视频链接（或 BV 号 / 短链）：").strip()
            except (EOFError, KeyboardInterrupt):
                eprint("\n已取消")
                return 130
        else:
            raw = sys.stdin.readline().strip()
    if not raw:
        eprint("[错误] 未提供视频链接")
        return 1

    try:
        cookie = load_cookie(args)
        target_qn = parse_quality(args.quality)
        if args.all_pages and args.page is not None:
            raise BiliError("--all-pages 与 --page 不能同时使用")
        http = HttpClient(cookie, UA_DEFAULT, timeout=args.timeout, verbose=args.verbose)
        target, page_from_url = parse_target(raw, http)
        if is_bangumi_target(target):
            raise BiliError("检测到番剧/影视链接：请使用桌面可视化版 bili-dl.exe（已支持番剧）；命令行版仅处理普通投稿视频")
        view = fetch_view(http, target)
        if view.get("bvid"):
            target["bvid"] = view["bvid"]
        pages = view_pages(view)
        if not pages:
            raise BiliError("未找到可用分P")
        total_pages = len(pages)
        if args.all_pages:
            selected_pages = pages
        else:
            want = args.page if args.page is not None else (page_from_url if page_from_url is not None else 1)
            if want < 1 or want > total_pages:
                raise BiliError(f"分P 序号 {want} 超出范围（该视频共 {total_pages} P）")
            selected_pages = [pages[want - 1]]
    except BiliError as e:
        eprint(f"[错误] {e}")
        return 1

    output_dir = os.path.abspath(args.output)
    if not args.list_only:
        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as e:
            eprint(f"[错误] 无法创建输出目录 {output_dir}: {e}")
            return 1

    resolver = Resolver(http, target)
    ffmpeg = shutil.which("ffmpeg")
    owner = (view.get("owner") or {}).get("name") or "?"
    bvid = view.get("bvid") or f"av{view.get('aid')}"
    print(f"标题: {view.get('title') or ''}")
    print(f"作者: {owner} | {bvid} | 时长: {fmt_duration(view.get('duration'))} | 分P: {total_pages}")
    if cookie:
        print(f"账号: {resolver.auth_label()}")
    else:
        print("账号: 游客（免登录 / 免大会员，优先 html5 整段 MP4）")
    if total_pages > 1 and not args.all_pages:
        print(f"[提示] 多P视频共 {total_pages} P，本次下载 P{selected_pages[0]['page']}；要全部下载加 --all-pages")
    print(f"保存目录: {output_dir}")

    failures = []
    done_count = 0
    for idx, pg in enumerate(selected_pages, 1):
        if len(selected_pages) > 1:
            print(f"\n=== [{idx}/{len(selected_pages)}] P{pg['page']} {pg['part']} ({fmt_duration(pg.get('duration'))}) ===")
        try:
            result, notes = resolver.resolve_media(
                pg["cid"], target_qn, args.codec, args.mode, bool(cookie)
            )
            for n in notes:
                print(f"[提示] {n}")
            if result.get("codec_note"):
                print(f"[提示] {result['codec_note']}")
            if target_qn is not None and result["quality_id"] < target_qn:
                print(
                    f"[提示] 请求 {quality_name(target_qn)}，本次选取 {result['quality_name']}"
                    "（优先不超过请求清晰度；若受账号权益限制：1080P 可试普通账号 Cookie，4K/HDR 需大会员）"
                )

            print(f"媒体: {describe_media(result)}")
            if args.list_only:
                if result["kind"] == "dash":
                    av = ", ".join(f"{quality_name(i)}({i})" for i in result.get("available_ids") or [])
                    print(f"当前账号 DASH 可用清晰度: {av}")
                done_count += 1
                continue

            if result["kind"] == "dash":
                if not ffmpeg:
                    if args.mode == "dash":
                        raise BiliError("DASH 模式需要 ffmpeg，但 PATH 中未找到 ffmpeg")
                    h5, h5err = resolver.fetch_html5(pg["cid"], 80 if target_qn is None else min(target_qn, 80))
                    if h5:
                        if h5["quality_id"] < result["quality_id"]:
                            print(
                                f"[提示] 未检测到 ffmpeg，改用免合并的 html5 直链下载"
                                f"（{h5['quality_name']}，低于 DASH 的 {result['quality_name']}）"
                            )
                        else:
                            print("[提示] 未检测到 ffmpeg，改用免合并的 html5 直链下载")
                        result = h5
                        print(f"媒体: {describe_media(result)}")
                    else:
                        raise BiliError("DASH 音视频合并需要 ffmpeg，请安装 ffmpeg 并加入 PATH（或加 --mode html5）")

            out_path = os.path.join(output_dir, output_filename(view, pg, total_pages))
            if os.path.exists(out_path) and not args.force:
                print(f"[跳过] 文件已存在: {out_path}（加 --force 重新下载）")
                done_count += 1
                continue

            rid = f"{bvid}_p{pg['page']}"
            tmpdir = os.path.join(output_dir, ".bili_dl_tmp", rid)
            os.makedirs(tmpdir, exist_ok=True)
            board = ProgressBoard(enabled=not args.no_progress)
            board.start()
            try:
                if result["kind"] == "dash":
                    print("[下载] 音视频分流并发下载，完成后 ffmpeg 无损合并 ...")
                    vpath, apath = download_dash_streams(http, result, tmpdir, board, verbose=args.verbose)
                    merged = os.path.join(tmpdir, "merged.mp4")
                    print("[合并] ffmpeg -c copy 无损封装为 MP4 ...")
                    merge_dash(ffmpeg, vpath, apath, merged, verbose=args.verbose)
                    if not (os.path.exists(merged) and os.path.getsize(merged) > 0):
                        raise BiliError("ffmpeg 未生成有效输出文件")
                    os.replace(merged, out_path)
                else:
                    paths = download_progressive(http, result, tmpdir, board, verbose=args.verbose)
                    if len(paths) == 1:
                        src = paths[0]
                        if not looks_like_mp4(src):
                            print("[提示] 文件头未识别为 MP4，已保留原文件")
                        os.replace(src, out_path)
                    else:
                        if not ffmpeg:
                            raise BiliError("该视频为多段直链，需要 ffmpeg 合并；请安装 ffmpeg 并加入 PATH")
                        merged = os.path.join(tmpdir, "merged.mp4")
                        print(f"[合并] {len(paths)} 段直链，ffmpeg 无损拼接 ...")
                        concat_segments(ffmpeg, paths, tmpdir, merged, verbose=args.verbose)
                        if not (os.path.exists(merged) and os.path.getsize(merged) > 0):
                            raise BiliError("ffmpeg 未生成有效输出文件")
                        os.replace(merged, out_path)
            finally:
                board.stop()

            if not os.path.exists(out_path) or os.path.getsize(out_path) <= 0:
                raise BiliError("输出文件不存在或为空")
            size = os.path.getsize(out_path)
            mp4_ok = looks_like_mp4(out_path)
            check = "MP4 头校验通过" if mp4_ok else "文件已生成（文件头非标准 ftyp，如不能播放请重试）"
            print(f"[完成] {out_path} | {fmt_size(size)} | {check}")
            done_count += 1
            shutil.rmtree(tmpdir, ignore_errors=True)
            parent_tmp = os.path.dirname(tmpdir)
            try:
                os.rmdir(parent_tmp)
            except OSError:
                pass
        except KeyboardInterrupt:
            eprint("\n[中断] 已保留 .part 临时文件，重新运行同一命令可断点续传")
            return 130
        except BiliError as e:
            eprint(f"[失败] P{pg['page']}: {e}")
            failures.append((pg["page"], str(e)))

    if len(selected_pages) > 1:
        print(f"\n汇总: 成功/跳过 {done_count} P，失败 {len(failures)} P")
        for pno, msg in failures:
            print(f"  - P{pno}: {msg}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        eprint("\n[中断]")
        sys.exit(130)
