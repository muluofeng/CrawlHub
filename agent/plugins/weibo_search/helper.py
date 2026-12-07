# -*- coding: utf-8 -*-
# 搜索结果过滤（card_type 9）参考 MediaCrawler（main 分支 2026-11）media_platform/weibo/help.py
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：字段按 CrawlHub 平台表（weibo_note / weibo_note_comment）整理，博主和评论者保留昵称、头像、主页
# （原项目脱敏）；补了图片、视频、话题、IP 属地；链接解析支持 weibo.com / m.weibo.cn 各种写法。
import hashlib
import html
import re
from datetime import datetime
from typing import Dict, List, Optional

from agent.sdk.inputs import split_inputs, split_lines  # noqa: F401

M_URL = "https://m.weibo.cn"
SEARCH_TYPES = {"1": "综合", "61": "实时", "60": "热门", "64": "视频"}


def strip_html(s) -> str:
    s = re.sub(r"<br\s*/?>", "\n", str(s or ""))
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse_time(v) -> Optional[int]:
    """「Sun Nov 09 10:00:00 +0800 2026」→ 秒。"""
    try:
        return int(datetime.strptime(str(v), "%a %b %d %H:%M:%S %z %Y").timestamp())
    except (TypeError, ValueError):
        return None


def parse_count(v) -> Optional[int]:
    """粉丝数可能是「12.3万」「1亿」。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    mult = 1
    if s.endswith("万"):
        mult, s = 10000, s[:-1]
    elif s.endswith("亿"):
        mult, s = 100000000, s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return None


def anonymize_user_id(uid) -> str:
    return hashlib.md5(f"weibo:{uid}".encode()).hexdigest()[:16] if uid else ""


def user_url(uid) -> str:
    return f"https://weibo.com/u/{uid}" if uid else ""


def filter_cards(cards: List[Dict]) -> List[Dict]:
    """只留微博（card_type 9），card_group 里的也算。"""
    out = []
    for c in cards or []:
        if c.get("card_type") == 9 and c.get("mblog"):
            out.append(c["mblog"])
        for g in c.get("card_group") or []:
            if g.get("card_type") == 9 and g.get("mblog"):
                out.append(g["mblog"])
    return out


def note_row(m: Dict, long_text: str = "") -> Dict:
    """mblog → weibo_note 的列。long_text：长微博的全文（statuses/extend 拿到的）。"""
    user = m.get("user") or {}
    text = strip_html(long_text or m.get("text"))
    pics = [((p.get("large") or {}).get("url") or p.get("url")) for p in m.get("pics") or [] if isinstance(p, dict)]
    pics = [p for p in pics if p]
    page = m.get("page_info") or {}
    video, cover = "", ""
    if page.get("type") == "video":
        mi = page.get("media_info") or {}
        urls = page.get("urls") or {}
        first_url = next(iter(urls.values()), "") if isinstance(urls, dict) and urls else ""
        video = (mi.get("mp4_720p_mp4") or mi.get("stream_url_hd") or mi.get("mp4_hd_url") or mi.get("stream_url")
                 or first_url or "")
        cover = ((page.get("page_pic") or {}).get("url")) or ""
    topics = re.findall(r"#([^#\n]{1,40})#", text)
    note_id = str(m.get("id") or m.get("mid") or "")
    region = (m.get("region_name") or "").replace("发布于", "").strip()
    return {
        "note_id": note_id, "bid": m.get("bid") or "",
        "note_type": "video" if video else ("image" if pics else "text"),
        "title": text.split("\n")[0][:100], "content": text, "create_time": parse_time(m.get("created_at")),
        "note_url": f"{M_URL}/detail/{note_id}", "cover_url": cover or (pics[0] if pics else ""),
        "image_list": ",".join(pics), "video_url": video, "topics": ",".join(dict.fromkeys(topics))[:500],
        "liked_count": m.get("attitudes_count"), "comment_count": m.get("comments_count"), "share_count": m.get("reposts_count"),
        "ip_location": region, "source": strip_html(m.get("source"))[:128],
        "user_id": str(user.get("id") or ""), "nickname": user.get("screen_name") or "",
        "avatar": user.get("avatar_hd") or user.get("profile_image_url") or "", "user_url": user_url(user.get("id")),
        "follower_count": parse_count(user.get("followers_count")), "creator_hash": anonymize_user_id(user.get("id")),
        "_long": bool(m.get("isLongText")) and not long_text, "_top": bool(m.get("isTop")) or (m.get("title") or {}).get("text") == "置顶",
    }


def comment_row(note_id: str, c: Dict, root_id: str = "") -> Dict:
    user = c.get("user") or {}
    pic = ((c.get("pic") or {}).get("large") or {}).get("url") or ""
    loc = str(c.get("source") or "").replace("来自", "").strip()
    reply_to = str(c.get("reply_id") or "")
    return {
        "comment_id": str(c.get("id") or ""), "note_id": str(note_id),
        "parent_comment_id": reply_to if reply_to and reply_to != root_id else "", "root_comment_id": root_id or "",
        "content": strip_html(c.get("text")), "create_time": parse_time(c.get("created_at")),
        "like_count": c.get("like_count") or c.get("like_counts") or 0, "sub_comment_count": c.get("total_number") or 0,
        "ip_location": loc, "pictures": pic,
        "user_id": str(user.get("id") or ""), "nickname": user.get("screen_name") or "",
        "avatar": user.get("profile_image_url") or "", "user_url": user_url(user.get("id")),
        "creator_hash": anonymize_user_id(user.get("id")),
    }


# ---------------- 链接解析 ----------------
def parse_user(text: str) -> str:
    """博主主页（weibo.com/u/<uid>、weibo.com/<uid>、m.weibo.cn/u/<uid>、m.weibo.cn/profile/<uid>）或 uid → uid；
    个性域名（weibo.com/xxx）认不出，返回空串。"""
    text = (text or "").strip()
    if text.isdigit():
        return text
    m = (re.search(r"(?:weibo\.com|weibo\.cn)/(?:u|profile)/(\d+)(?:[/?#]|$)", text)
         or re.search(r"(?:weibo\.com|weibo\.cn)/(\d{5,})(?:[/?#]|$)", text))
    return m.group(1) if m else ""


def parse_note(text: str) -> str:
    """微博链接（m.weibo.cn/detail/<mid>、m.weibo.cn/status/<mid 或 bid>、weibo.com/<uid>/<bid>）或 mid → mid / bid。"""
    text = (text or "").strip()
    if re.fullmatch(r"\d{10,}", text):
        return text
    m = re.search(r"weibo\.cn/(?:detail|status)/([0-9A-Za-z]+)", text) or re.search(r"weibo\.com/\d+/([0-9A-Za-z]+)", text)
    return m.group(1) if m else ""
