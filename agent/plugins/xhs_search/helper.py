# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit b059657）：
#   media_platform/xhs/help.py（get_search_id）、xhs_sign.py（get_trace_id）、playwright_sign.py（xhshow 签名）、
#   field.py（搜索枚举）、media.py（图片 / 视频 / 封面地址）、store/xhs/__init__.py（笔记 / 评论字段整理）
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 签名依赖 xhshow 开源库（https://github.com/Cloxl/xhshow，MIT License，作者 Cloxl）。
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：合并为单文件；作者 / 评论者保留昵称、头像、主页（原项目脱敏）；计数里的「1.2万」转成整数。
import hashlib
import random
import re
import time
from enum import Enum
from typing import Dict, List, Optional

XHS_URL = "https://www.xiaohongshu.com"
XHS_API = "https://edith.xiaohongshu.com"
XHS_VIDEO_CDN_HOST = "https://sns-video-bd.xhscdn.com"


class SearchSortType(Enum):
    GENERAL = "general"                    # 综合
    MOST_POPULAR = "popularity_descending"  # 最热
    LATEST = "time_descending"             # 最新


class SearchNoteType(Enum):
    ALL = 0
    VIDEO = 1
    IMAGE = 2


def _base36(number: int, alphabet="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") -> str:
    out = ""
    while number:
        number, i = divmod(number, len(alphabet))
        out = alphabet[i] + out
    return out or "0"


def get_search_id() -> str:
    return _base36((int(time.time() * 1000) << 64) + int(random.uniform(0, 2147483646)))


def get_trace_id() -> str:
    return "".join(random.choice("abcdef0123456789") for _ in range(16))


def sign_headers(uri: str, data: Optional[Dict], cookie_str: str, method: str) -> Dict[str, str]:
    """xhshow 纯算法签名（playwright_sign.py: sign_with_xhshow）。"""
    from xhshow import Xhshow
    x = Xhshow()
    if method.upper() == "POST":
        h = x.sign_headers_post(uri=uri, cookies=cookie_str, payload=data if isinstance(data, dict) else {})
    else:
        h = x.sign_headers_get(uri=uri, cookies=cookie_str, params=data if isinstance(data, dict) else {})
    return {"X-S": h.get("x-s", ""), "X-T": h.get("x-t", ""), "x-S-Common": h.get("x-s-common", ""),
            "X-B3-Traceid": h.get("x-b3-traceid", get_trace_id())}


def anonymize_user_id(user_id) -> str:
    s = str(user_id or "").strip()
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] if s else ""


def parse_count(v) -> Optional[int]:
    """「1234」「1.2万」「10万+」→ 整数。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().replace("+", "").replace(",", "")
    m = re.match(r"^([\d.]+)\s*([万wW亿]?)$", s)
    if not m:
        return None
    n = float(m.group(1))
    return int(n * {"万": 1e4, "w": 1e4, "W": 1e4, "亿": 1e8}.get(m.group(2), 1))


# ---------------- 媒体地址（media.py） ----------------
def _d(v) -> Dict:
    return v if isinstance(v, dict) else {}


# 接口给的图片地址带有效期签名（sns-webpic-*.xhscdn.com/时间/签名/路径!样式），几个小时后就 403；
# 同一张图在 sns-img-qc.xhscdn.com/路径 上是永久地址、不需要来源，存库前换成它。
XHS_IMG_HOST = "https://sns-img-qc.xhscdn.com"
_SIGNED_IMG = re.compile(r"^https?://sns-webpic[\w-]*\.xhscdn\.com/\d{8,14}/[0-9a-f]{16,64}/([^!?\s]+)")


def permanent_img(url: str) -> str:
    m = _SIGNED_IMG.match(url or "")
    return f"{XHS_IMG_HOST}/{m.group(1)}" if m else (url or "")


def _image_url(item) -> str:
    if not isinstance(item, dict):
        return ""
    url = item.get("url_default") or item.get("url") or ""
    if not url:
        for info in item.get("info_list") or []:
            url = info.get("url") or url
    return permanent_img(url) if isinstance(url, str) else ""


def extract_image_urls(note: Dict) -> List[str]:
    return [u for u in (_image_url(i) for i in note.get("image_list") or []) if u]


def extract_video_url(note: Dict) -> str:
    if note.get("type") != "video":
        return ""
    video = _d(note.get("video"))
    key = _d(video.get("consumer")).get("origin_video_key")
    if key:
        return f"{XHS_VIDEO_CDN_HOST}/{key}"
    stream = _d(_d(video.get("media")).get("stream"))
    items = [i for bucket in stream.values() if isinstance(bucket, list) for i in bucket
             if isinstance(i, dict) and i.get("master_url")]
    items.sort(key=lambda i: (int(i.get("height") or 0), int(i.get("avg_bitrate") or 0)), reverse=True)
    return items[0]["master_url"] if items else ""


def extract_cover_url(note: Dict) -> str:
    video, cover = _d(note.get("video")), _d(note.get("cover"))
    for c in (_d(video.get("cover")).get("url_default"), cover.get("url_default"), cover.get("url")):
        if c:
            return permanent_img(c)
    images = extract_image_urls(note)
    return images[0] if images else ""


# ---------------- 笔记 / 评论字段（store/xhs） ----------------
def _user_url(user_id) -> str:
    return f"{XHS_URL}/user/profile/{user_id}" if user_id else ""


def extract_note(note: Dict, xsec_token: str = "") -> Dict:
    """note：详情接口的 note_card；拿不到详情时也可以传搜索结果里的 note_card（字段少一些）。"""
    note_id = str(note.get("note_id") or note.get("id") or "")
    user = _d(note.get("user"))
    inter = _d(note.get("interact_info"))
    tags = [t.get("name") for t in note.get("tag_list") or [] if t.get("type") == "topic" and t.get("name")]
    desc = (note.get("desc") or "").strip()
    title = (note.get("title") or note.get("display_title") or "").strip() or desc[:100]
    token = xsec_token or note.get("xsec_token") or ""
    return {
        "note_id": note_id,
        "type": note.get("type") or "normal",
        "title": title,
        "desc": desc,
        "time": note.get("time"),
        "last_update_time": note.get("last_update_time"),
        "note_url": f"{XHS_URL}/explore/{note_id}" + (f"?xsec_token={token}&xsec_source=pc_search" if token else ""),
        "xsec_token": token,
        "cover_url": extract_cover_url(note),
        "image_list": ",".join(extract_image_urls(note)),
        "video_url": extract_video_url(note),
        "tag_list": ",".join(dict.fromkeys(tags)),
        "liked_count": parse_count(inter.get("liked_count")),
        "collected_count": parse_count(inter.get("collected_count")),
        "comment_count": parse_count(inter.get("comment_count")),
        "share_count": parse_count(inter.get("share_count")),
        "ip_location": note.get("ip_location") or "",
        "user_id": user.get("user_id") or "",
        "nickname": user.get("nickname") or user.get("nick_name") or "",
        "avatar": user.get("avatar") or "",
        "user_url": _user_url(user.get("user_id")),
        "creator_hash": anonymize_user_id(user.get("user_id")),
    }


def extract_comment(note_id: str, c: Dict, root_id: str = "") -> Dict:
    user = _d(c.get("user_info"))
    target = _d(c.get("target_comment"))
    return {
        "comment_id": str(c.get("id") or ""),
        "note_id": note_id,
        "parent_comment_id": str(target.get("id") or ""),
        "root_comment_id": root_id,
        "content": c.get("content") or "",
        "create_time": c.get("create_time"),
        "like_count": parse_count(c.get("like_count")) or 0,
        "sub_comment_count": parse_count(c.get("sub_comment_count")) or 0,
        "ip_location": c.get("ip_location") or "",
        "pictures": ",".join(u for u in (permanent_img(p.get("url_default", "")) for p in c.get("pictures") or []) if u),
        "user_id": user.get("user_id") or "",
        "nickname": user.get("nickname") or "",
        "avatar": user.get("image") or user.get("avatar") or "",
        "user_url": _user_url(user.get("user_id")),
        "creator_hash": anonymize_user_id(user.get("user_id")),
    }


def convert_cookies(cookies: Optional[List[Dict]]) -> tuple[str, Dict]:
    if not cookies:
        return "", {}
    return ";".join(f"{c.get('name')}={c.get('value')}" for c in cookies), {c.get("name"): c.get("value") for c in cookies}


# ---------------- 链接解析（参考 MediaCrawler help.py） ----------------
from agent.sdk.inputs import split_inputs, split_lines, url_params  # noqa: E402,F401


def parse_note_url(text: str) -> tuple[str, str, str]:
    """笔记链接（/explore/<id>、/discovery/item/<id>，带 xsec_token 的）或笔记 ID → (note_id, xsec_token, xsec_source)。"""
    import re
    text = (text or "").strip()
    if re.fullmatch(r"[0-9a-f]{24}", text):
        return text, "", ""
    m = re.search(r"/(?:explore|discovery/item|item)/([0-9a-zA-Z]+)", text)
    if not m:
        return "", "", ""
    q = url_params(text)
    return m.group(1), q.get("xsec_token", ""), q.get("xsec_source", "")


def parse_creator_url(text: str) -> tuple[str, str, str]:
    """博主主页（/user/profile/<id>?xsec_token=…）或用户 ID → (user_id, xsec_token, xsec_source)。"""
    import re
    text = (text or "").strip()
    if re.fullmatch(r"[0-9a-f]{24}", text):
        return text, "", ""
    m = re.search(r"/user/profile/([0-9a-zA-Z]+)", text)
    if not m:
        return "", "", ""
    q = url_params(text)
    return m.group(1), q.get("xsec_token", ""), q.get("xsec_source", "")


# ---------------- 从笔记页读数据（参考 MediaCrawler extractor.extract_note_detail_from_html） ----------------
def decamelize(obj):
    """noteId → note_id，递归处理字典和列表（页面初始数据是驼峰命名，接口是下划线）。"""
    import re
    if isinstance(obj, dict):
        return {re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", k).lower() if isinstance(k, str) else k: decamelize(v)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [decamelize(v) for v in obj]
    return obj


NOTE_GONE_MARKS = ("当前笔记暂时无法浏览", "笔记不存在", "你访问的页面不见了", "该笔记已被删除")


def parse_note_from_html(html: str, note_id: str):
    """笔记页 HTML 里 window.__INITIAL_STATE__ 的 note.noteDetailMap[笔记ID].note → 下划线命名的笔记；没有返回 None。"""
    import json
    import re
    if not html or "noteDetailMap" not in html:
        return None
    m = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*</script>", html, re.S)
    if not m:
        return None
    try:
        state = json.loads(re.sub(r"(?<=[:\[,])\s*undefined(?=\s*[,}\]])", "null", m.group(1)), strict=False)
    except ValueError:
        return None
    note = (((state.get("note") or {}).get("noteDetailMap") or {}).get(note_id) or {}).get("note")
    return decamelize(note) if isinstance(note, dict) and note.get("noteId") else None

