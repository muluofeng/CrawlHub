# -*- coding: utf-8 -*-
# wbi 签名（BilibiliSign）、链接解析移植自 MediaCrawler（main 分支 2026-11）media_platform/bilibili/help.py
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：字段提取按 CrawlHub 平台表（bilibili_video / bilibili_video_comment）整理，UP 主和评论者保留昵称、头像、主页
# （和抖音 / 小红书一致，原项目脱敏）；补了 av 号、b23.tv 短链解析。
import hashlib
import re
import time
import urllib.parse
from typing import Dict, List, Optional

from agent.sdk.inputs import split_inputs, split_lines  # noqa: F401

BILI_URL = "https://www.bilibili.com"
API_HOST = "https://api.bilibili.com"

SEARCH_ORDERS = {"": "综合", "click": "最多播放", "pubdate": "最新发布", "dm": "最多弹幕", "stow": "最多收藏"}
TIME_RANGES = {"0": 0, "1": 86400, "7": 7 * 86400, "180": 180 * 86400}


class BilibiliSign:
    MAP_TABLE = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39,
                 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63,
                 57, 62, 11, 36, 20, 34, 44, 52]

    def __init__(self, img_key: str, sub_key: str):
        self.img_key, self.sub_key = img_key, sub_key

    def get_salt(self) -> str:
        mixin = self.img_key + self.sub_key
        return "".join(mixin[i] for i in self.MAP_TABLE)[:32]

    def sign(self, req: Dict) -> Dict:
        """加上 wts，按键排序、过滤 !'()*，拼上 salt 算 md5 得到 w_rid。"""
        req = dict(req)
        req["wts"] = int(time.time())
        req = {k: "".join(ch for ch in str(v) if ch not in "!'()*") for k, v in sorted(req.items())}
        query = urllib.parse.urlencode(req)
        req["w_rid"] = hashlib.md5((query + self.get_salt()).encode()).hexdigest()
        return req


def strip_html(s) -> str:
    import html
    return html.unescape(re.sub(r"<[^>]+>", "", str(s or ""))).strip()


def https(url) -> str:
    url = str(url or "")
    return "https:" + url if url.startswith("//") else url


def duration_seconds(v) -> Optional[int]:
    """搜索结果 / 主页列表里的时长是「12:34」或「1:02:03」，详情里是秒数。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    parts = [int(p) for p in str(v).split(":") if p.isdigit()]
    s = 0
    for p in parts:
        s = s * 60 + p
    return s


def _num(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def user_url(mid) -> str:
    return f"https://space.bilibili.com/{mid}" if mid else ""


def anonymize_user_id(uid) -> str:
    return hashlib.md5(f"bili:{uid}".encode()).hexdigest()[:16] if uid else ""


def video_from_detail(d: Dict) -> Dict:
    """/x/web-interface/view/detail 的 data（View + Card + Tags）→ bilibili_video 的列。"""
    view, card = d.get("View") or {}, (d.get("Card") or {}).get("card") or {}
    owner, stat = view.get("owner") or {}, view.get("stat") or {}
    aid = str(view.get("aid") or "")
    tags = [t.get("tag_name") for t in d.get("Tags") or [] if t.get("tag_name")]
    return {
        "video_id": aid, "bvid": view.get("bvid") or "", "video_type": "video",
        "title": strip_html(view.get("title"))[:500], "desc": (view.get("desc") or "").strip(),
        "create_time": view.get("pubdate"), "duration": view.get("duration"),
        "video_url": f"{BILI_URL}/video/{view.get('bvid')}" if view.get("bvid") else f"{BILI_URL}/video/av{aid}",
        "cover_url": https(view.get("pic")), "tags": ",".join(dict.fromkeys(tags)), "tname": view.get("tname") or "",
        "play_count": stat.get("view"), "danmaku_count": stat.get("danmaku"), "liked_count": stat.get("like"),
        "coin_count": stat.get("coin"), "favorite_count": stat.get("favorite"), "share_count": stat.get("share"),
        "comment_count": stat.get("reply"), "user_id": str(owner.get("mid") or ""), "nickname": owner.get("name") or "",
        "avatar": https(owner.get("face") or card.get("face")), "user_url": user_url(owner.get("mid")),
        "follower_count": card.get("fans"), "creator_hash": anonymize_user_id(owner.get("mid")),
        "_cid": view.get("cid"),
    }


def video_from_search(v: Dict) -> Dict:
    """搜索结果（search/type?search_type=video）里的一条 → 列（字段少一些：没有投币、分享、粉丝数）。"""
    aid = str(v.get("aid") or v.get("id") or "")
    return {
        "video_id": aid, "bvid": v.get("bvid") or "", "video_type": "video", "title": strip_html(v.get("title"))[:500],
        "desc": (v.get("description") or "").strip(), "create_time": v.get("pubdate"),
        "duration": duration_seconds(v.get("duration")),
        "video_url": f"{BILI_URL}/video/{v.get('bvid')}" if v.get("bvid") else f"{BILI_URL}/video/av{aid}",
        "cover_url": https(v.get("pic")), "tags": ",".join(t for t in str(v.get("tag") or "").split(",") if t)[:500],
        "tname": v.get("typename") or "", "play_count": _num(v.get("play")), "danmaku_count": _num(v.get("video_review") or v.get("danmaku")),
        "liked_count": _num(v.get("like")), "favorite_count": _num(v.get("favorites")), "comment_count": _num(v.get("review")),
        "user_id": str(v.get("mid") or ""), "nickname": v.get("author") or "", "avatar": https(v.get("upic")),
        "user_url": user_url(v.get("mid")), "creator_hash": anonymize_user_id(v.get("mid")),
    }


def video_from_space(v: Dict) -> Dict:
    """UP 主投稿列表（space/wbi/arc/search 的 vlist）里的一条 → 列。"""
    aid = str(v.get("aid") or "")
    return {
        "video_id": aid, "bvid": v.get("bvid") or "", "video_type": "video", "title": strip_html(v.get("title"))[:500],
        "desc": (v.get("description") or "").strip(), "create_time": v.get("created"),
        "duration": duration_seconds(v.get("length")),
        "video_url": f"{BILI_URL}/video/{v.get('bvid')}" if v.get("bvid") else f"{BILI_URL}/video/av{aid}",
        "cover_url": https(v.get("pic")), "play_count": _num(v.get("play")), "danmaku_count": _num(v.get("video_review")),
        "comment_count": _num(v.get("comment")), "user_id": str(v.get("mid") or ""), "nickname": v.get("author") or "",
        "user_url": user_url(v.get("mid")), "creator_hash": anonymize_user_id(v.get("mid")),
        "_top": bool(v.get("is_top") or v.get("is_pinned")),
    }


def comment_row(aid: str, c: Dict, root_id: str = "") -> Dict:
    member, content = c.get("member") or {}, c.get("content") or {}
    loc = ((c.get("reply_control") or {}).get("location") or "").replace("IP属地：", "")
    pics = [https(p.get("img_src")) for p in content.get("pictures") or [] if p.get("img_src")]
    parent = str(c.get("parent") or "")
    return {
        "comment_id": str(c.get("rpid") or ""), "video_id": str(aid),
        "parent_comment_id": "" if parent in ("", "0") else parent, "root_comment_id": root_id or "",
        "content": content.get("message") or "", "create_time": c.get("ctime"), "like_count": c.get("like") or 0,
        "sub_comment_count": c.get("rcount") or 0, "ip_location": loc, "pictures": ",".join(pics),
        "user_id": str(member.get("mid") or ""), "nickname": member.get("uname") or "", "avatar": https(member.get("avatar")),
        "user_url": user_url(member.get("mid")), "creator_hash": anonymize_user_id(member.get("mid")),
    }


# ---------------- 链接解析 ----------------
def parse_video(text: str) -> tuple[str, str]:
    """视频链接 / BV 号 / av 号 → ("bvid", BV…) 或 ("aid", 数字)；认不出返回 ("", "")。"""
    text = (text or "").strip()
    m = re.search(r"(BV[0-9A-Za-z]{10})", text)
    if m:
        return "bvid", m.group(1)
    m = re.search(r"(?:^|/|\b)av(\d+)", text, re.I)
    if m:
        return "aid", m.group(1)
    return "", ""


def parse_creator(text: str) -> str:
    """UP 主主页（space.bilibili.com/<mid>）或 mid → mid；认不出返回空串。"""
    text = (text or "").strip()
    if text.isdigit():
        return text
    m = re.search(r"space\.bilibili\.com/(\d+)", text)
    return m.group(1) if m else ""


def is_short(text: str) -> bool:
    return "b23.tv" in (text or "")


def wbi_keys_from(urls: List[str]) -> tuple[str, str]:
    img, sub = urls
    return img.rsplit("/", 1)[1].split(".")[0], sub.rsplit("/", 1)[1].split(".")[0]
