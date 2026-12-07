# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit b059657）：
#   media_platform/douyin/help.py（get_web_id、a_bogus 签名）、field.py（搜索枚举）、media.py（媒体地址提取）、
#   store/douyin/__init__.py（作品 / 评论字段整理）
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：合并为单文件；签名脚本按本文件目录加载；作者 / 评论者保留昵称、头像、主页（原项目脱敏）；
# 图文作品的类型、链接单独处理；话题、时长、粉丝数一并整理。
import hashlib
import json
import random
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

DOUYIN_URL = "https://www.douyin.com"
_sign_js = None


class SearchSortType(Enum):
    GENERAL = 0       # 综合
    MOST_LIKE = 1     # 最多点赞
    LATEST = 2        # 最新发布


class PublishTimeType(Enum):
    UNLIMITED = 0
    ONE_DAY = 1
    ONE_WEEK = 7
    SIX_MONTH = 180


def get_web_id() -> str:
    """随机 webid（help.py: get_web_id）。"""
    def e(t):
        if t is not None:
            return str(t ^ (int(16 * random.random()) >> (t // 4)))
        return "".join([str(int(1e7)), "-", str(int(1e3)), "-", str(int(4e3)), "-", str(int(8e3)), "-", str(int(1e11))])

    web_id = "".join(e(int(x)) if x in "018" else x for x in e(None))
    return web_id.replace("-", "")[:19]


def get_a_bogus(uri: str, query_string: str, user_agent: str) -> str:
    """a_bogus 签名：执行 douyin.js（需要本机安装 Node.js）。评论回复接口用 sign_reply，其余用 sign_datail。"""
    global _sign_js
    if _sign_js is None:
        import execjs
        _sign_js = execjs.compile(Path(__file__).with_name("douyin.js").read_text(encoding="utf-8-sig"))
    return _sign_js.call("sign_reply" if "/reply" in uri else "sign_datail", query_string, user_agent)


def anonymize_user_id(user_id) -> str:
    s = str(user_id or "").strip()
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] if s else ""


# ---------------- 媒体地址（media.py） ----------------
_VIDEO_ADDR_KEYS = ("play_addr_h264", "play_addr_256", "play_addr")
_COVER_KEYS = ("raw_cover", "origin_cover", "cover", "dynamic_cover")


def _url_list_of(container) -> List[str]:
    if not isinstance(container, dict):
        return []
    return [u for u in (container.get("url_list") or []) if u and isinstance(u, str)]


def extract_image_urls(aweme: Dict) -> List[str]:
    """图文作品的图片（url_list 最后一个通常是无水印原图）。"""
    urls = []
    for image in aweme.get("images") or []:
        c = _url_list_of(image)
        if c:
            urls.append(c[-1])
    return urls


def extract_cover_url(aweme: Dict) -> str:
    video = aweme.get("video")
    if not isinstance(video, dict):
        return ""
    for key in _COVER_KEYS:
        c = _url_list_of(video.get(key))
        if c:
            return c[-1]
    return ""


def extract_video_urls(aweme: Dict) -> List[str]:
    video = aweme.get("video")
    if not isinstance(video, dict):
        return []
    for key in _VIDEO_ADDR_KEYS:
        c = _url_list_of(video.get(key))
        if c:
            return list(reversed(c))
    return []


def _avatar(user: Dict) -> str:
    for key in ("avatar_thumb", "avatar_medium", "avatar_168x168", "avatar_larger"):
        c = _url_list_of(user.get(key))
        if c:
            return c[0]
    return ""


def _user_url(user: Dict) -> str:
    return f"{DOUYIN_URL}/user/{user['sec_uid']}" if user.get("sec_uid") else ""


# ---------------- 作品 / 评论字段（store/douyin） ----------------
def extract_article(aweme: Dict) -> Dict:
    """抖音「文章」（长文，aweme_type 163）：正文在 article_info.article_content（JSON 字符串，含 markdown）。
    这类作品的 video.play_addr 只是背景音乐，不是视频。不是文章返回空字典。"""
    info = aweme.get("article_info") or {}
    if aweme.get("aweme_type") != 163 and not info.get("article_content"):
        return {}
    content = info.get("article_content") or ""
    try:
        c = json.loads(content) if isinstance(content, str) else (content or {})
    except ValueError:
        c = {}
    return {"title": (info.get("article_title") or "").strip(),
            "markdown": (c.get("markdown") or c.get("long_article_abstract") or "").strip()}


def extract_aweme(aweme: Dict) -> Dict:
    aweme_id = str(aweme.get("aweme_id") or "")
    author = aweme.get("author") or {}
    stat = aweme.get("statistics") or {}
    images = extract_image_urls(aweme)
    article = extract_article(aweme)
    is_note = not article and (bool(images) or aweme.get("aweme_type") in (2, 68, 150))
    desc = (aweme.get("desc") or "").strip()
    title = (aweme.get("item_title") or "").strip() or article.get("title") or desc.split("\n")[0][:100]
    tags = [t.get("hashtag_name") for t in (aweme.get("text_extra") or []) if t.get("hashtag_name")]
    video = aweme.get("video") or {}
    return {
        "aweme_id": aweme_id,
        "aweme_type": "article" if article else ("note" if is_note else "video"),
        "title": title,
        "desc": desc,
        "create_time": aweme.get("create_time"),
        "aweme_url": f"{DOUYIN_URL}/{'note' if is_note else 'video'}/{aweme_id}",
        "cover_url": extract_cover_url(aweme) or (images[0] if images else ""),
        "video_download_url": "" if (is_note or article) else (extract_video_urls(aweme) or [""])[0],   # 文章的"视频"只是配乐
        "note_download_url": ",".join(images),
        "duration": video.get("duration") or aweme.get("duration"),
        "tags": ",".join(dict.fromkeys(tags)),
        "article": article.get("markdown") or None,
        "liked_count": stat.get("digg_count"),
        "collected_count": stat.get("collect_count"),
        "comment_count": stat.get("comment_count"),
        "share_count": stat.get("share_count"),
        "ip_location": aweme.get("ip_attribution") or "",
        "sec_uid": author.get("sec_uid") or "",
        "nickname": author.get("nickname") or "",
        "avatar": _avatar(author),
        "user_signature": (author.get("signature") or "").strip(),
        "user_url": _user_url(author),
        "follower_count": author.get("follower_count"),
        "creator_hash": anonymize_user_id(author.get("uid")),
        "music_url": ((_url_list_of((aweme.get("music") or {}).get("play_url")) or [""])[-1]),
    }


def extract_comment(aweme_id: str, c: Dict, root_id: str = "") -> Dict:
    user = c.get("user") or {}
    pics = []
    for image in c.get("image_list") or []:
        u = _url_list_of(image.get("origin_url"))
        if u:
            pics.append(u[-1])
    reply_to = str(c.get("reply_to_reply_id") or c.get("reply_id") or "")
    return {
        "comment_id": str(c.get("cid") or ""),
        "aweme_id": aweme_id,
        "parent_comment_id": "" if reply_to in ("", "0") else reply_to,
        "root_comment_id": root_id,
        "content": c.get("text") or "",
        "create_time": c.get("create_time"),
        "like_count": c.get("digg_count") or 0,
        "sub_comment_count": c.get("reply_comment_total") or 0,
        "ip_location": c.get("ip_label") or "",
        "pictures": ",".join(pics),
        "sec_uid": user.get("sec_uid") or "",
        "nickname": user.get("nickname") or "",
        "avatar": _avatar(user),
        "user_url": _user_url(user),
        "creator_hash": anonymize_user_id(user.get("uid")),
    }


def convert_cookies(cookies: Optional[List[Dict]]) -> tuple[str, Dict]:
    if not cookies:
        return "", {}
    return ";".join(f"{c.get('name')}={c.get('value')}" for c in cookies), {c.get("name"): c.get("value") for c in cookies}



# ---------------- 链接解析（参考 MediaCrawler help.py） ----------------
def parse_creator(text: str) -> str:
    """主页链接 https://www.douyin.com/user/<sec_uid>?… 或直接 sec_uid → sec_uid；解析不了返回空串（短链先解析成长链再调）。"""
    import re
    text = (text or "").strip()
    if not text:
        return ""
    m = re.search(r"/user/([^/?#]+)", text)
    if m:
        return m.group(1)
    if not text.startswith("http") and "douyin.com" not in text and re.fullmatch(r"[\w\-]+", text):
        return text
    return ""


def parse_aweme(text: str) -> str:
    """作品链接（/video/<id>、/note/<id>、?modal_id=<id>）或纯数字 ID → aweme_id；解析不了返回空串。"""
    import re
    text = (text or "").strip()
    if text.isdigit():
        return text
    m = re.search(r"[?&]modal_id=(\d+)", text) or re.search(r"/(?:video|note|slides)/(\d+)", text)
    return m.group(1) if m else ""


from agent.sdk.inputs import split_inputs, split_lines  # noqa: E402,F401  多行输入解析，三个平台共用
