# -*- coding: utf-8 -*-
"""微信公众号：链接解析、后台文章列表解析、文章页解析、字段映射（对应 wechat_article 表）。"""
import html
import json
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from agent.sdk.inputs import split_inputs, split_lines  # noqa: F401

MP_URL = "https://mp.weixin.qq.com"
# 后台列表里的 item_show_type / 文章页里的 item_show_type
ARTICLE_TYPES = {0: "article", 5: "video", 7: "audio", 8: "image", 10: "text", 11: "article"}
# 文章页打不开的几种提示（页面上的原话）
GONE_HINTS = ("该内容已被发布者删除", "此内容因违规无法查看", "此内容被投诉且经审核涉嫌侵权", "此内容被多人投诉",
              "该公众号已迁移", "此帐号已被屏蔽", "此帐号已自主注销", "此帐号处于帐号迁移流程中", "内容已被删除",
              "链接已过期", "该内容暂时无法查看")


# ---------------- 链接 ----------------
def is_url(text: str) -> bool:
    return "weixin.qq.com/" in (text or "")


def norm_url(text: str) -> str:
    text = html.unescape((text or "").strip())
    if text.startswith("http://"):
        text = "https://" + text[7:]
    elif not text.startswith("https://"):
        text = "https://" + text
    return text.split("#")[0]


def is_biz(text: str) -> bool:
    """公众号的 __biz（一串数字的 base64，M 开头），后台接口里叫 fakeid，两者是同一个值。"""
    return bool(re.fullmatch(r"M[A-Za-z0-9+/]{11,30}={0,2}", (text or "").strip()))


def parse_article_url(url: str) -> Dict:
    """长链接 mp.weixin.qq.com/s?__biz=…&mid=…&idx=…&sn=… → {biz, mid, idx, sn}；短链接（/s/xxxx）没有这些参数，返回空的。"""
    q = {k: v[0] for k, v in parse_qs(urlsplit(html.unescape(url or "")).query).items() if v}
    return {"biz": q.get("__biz", ""), "mid": q.get("mid") or q.get("appmsgid") or "", "idx": q.get("idx") or q.get("itemidx") or "",
            "sn": q.get("sn") or q.get("sign") or ""}


def article_id(biz: str, mid, idx) -> str:
    return f"{biz}_{mid}_{idx or 1}" if biz and mid else ""


def media_folder(d: Dict) -> str:
    """下载的图片存放目录（相对 data/media/wechat）：<biz>/<mid>_<idx>，同一个公众号的文章放在一起；拿不到 biz/mid 时用 article_id。"""
    biz, mid = d.get("biz") or "", str(d.get("mid") or "")
    return f"{biz}/{mid}_{d.get('idx') or 1}" if biz and mid else (d.get("article_id") or "_")


def canonical_url(biz: str, mid, idx, sn: str = "") -> str:
    return f"{MP_URL}/s?__biz={biz}&mid={mid}&idx={idx or 1}" + (f"&sn={sn}" if sn else "")


def _int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------- 后台文章列表（/cgi-bin/appmsgpublish） ----------------
def parse_publish_page(res: Dict) -> Tuple[List[Dict], int, int]:
    """→（文章列表, 这一页有几次群发, 一共几次群发）。publish_page 和 publish_info 都是 JSON 字符串，要再解一层。
    一次群发可以带多篇文章；翻页的 begin 按群发次数算。"""
    page = res.get("publish_page") or {}
    if isinstance(page, str):
        try:
            page = json.loads(page)
        except ValueError:
            page = {}
    publishes = page.get("publish_list") or []
    arts: List[Dict] = []
    for p in publishes:
        info = p.get("publish_info") or {}
        if isinstance(info, str):
            try:
                info = json.loads(info)
            except ValueError:
                continue
        sent = (info.get("sent_info") or {}).get("time")
        for a in info.get("appmsgex") or []:
            if isinstance(a, dict) and not a.get("is_deleted"):
                arts.append({**a, "_sent_time": sent})
    return arts, len(publishes), int(page.get("total_count") or 0)


def article_row(a: Dict, biz: str, account_name: str = "") -> Dict:
    """后台列表里的一篇文章 → wechat_article 的列（不含正文，正文要打开文章页才有）。"""
    info = parse_article_url(a.get("link") or "")
    biz = info["biz"] or biz
    mid = str(a.get("appmsgid") or info["mid"] or "")
    idx = _int(a.get("itemidx") or info["idx"]) or 1
    return {
        "article_id": article_id(biz, mid, idx), "biz": biz, "mid": mid, "idx": idx,
        "article_type": ARTICLE_TYPES.get(_int(a.get("item_show_type")) or 0, "article"),
        "title": html.unescape(str(a.get("title") or "")).strip(), "digest": html.unescape(str(a.get("digest") or "")).strip(),
        "author": a.get("author_name") or "", "account_name": account_name or "",
        "cover_url": a.get("cover") or "", "article_url": canonical_url(biz, mid, idx, info["sn"]) if mid else norm_url(a.get("link") or ""),
        "create_time": _int(a.get("create_time")) or _int(a.get("_sent_time")) or _int(a.get("update_time")),
    }


# ---------------- 文章页 ----------------
def _js(s: str) -> str:
    """页面脚本里的字符串：\\x26 这种转义 + HTML 实体。"""
    s = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s or "")
    return html.unescape(html.unescape(s)).strip()


_RHS = re.compile(r"\s*(?:\|\||htmlDecode\(|\)|\"((?:[^\"\\\n]|\\.)*)\"|'((?:[^'\\\n]|\\.)*)')")


def _var(text: str, name: str) -> str:
    """var name = "值" / '值' / htmlDecode("值") / "" || "值"；取第一个不为空的。"""
    for m in re.finditer(r"\bvar\s+" + name + r"\s*=", text):
        pos = m.end()
        while True:                      # 只认等号后面连着的字符串、|| 和 htmlDecode()，碰到别的（分号、.html(false)）就停
            t = _RHS.match(text, pos)
            if not t:
                break
            pos = t.end()
            v = t.group(1) or t.group(2)
            if v:
                return _js(v)
    return ""


def _meta(sel, prop: str) -> str:
    v = sel.css(f'meta[property="{prop}"]::attr(content)').get() or sel.css(f'meta[name="{prop}"]::attr(content)').get() or ""
    return html.unescape(v).strip()


def html_to_text(fragment: str) -> str:
    """正文 HTML → 纯文字，段落之间换行。"""
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", fragment or "")
    s = re.sub(r"(?i)<br\s*/?>|</(p|section|h[1-6]|li|blockquote|div|tr|figcaption)>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    lines = [ln.strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def parse_article(text: str, url: str = "") -> Dict:
    """文章页 HTML → {state, reason, biz, mid, idx, sn, title, author, account_name, create_time, digest, cover_url,
    article_type, content, image_list}。
    state：ok 正常 / verify 要求验证（环境异常）/ gone 已删除、违规、帐号迁移等 / unknown 认不出。"""
    from parsel import Selector

    text = text or ""
    if "wappoc_appmsgcaptcha" in (url or "") or ("环境异常" in text and "验证" in text and "js_content" not in text):
        return {"state": "verify", "reason": "微信提示环境异常，要求完成验证"}
    sel = Selector(text=text or "<html></html>")
    body = sel.css("#js_content")
    info = parse_article_url(url)
    biz = _var(text, "biz") or info["biz"]
    mid = _var(text, "mid") or info["mid"]
    idx = _var(text, "idx") or info["idx"]
    sn = _var(text, "sn") or info["sn"]
    title = (_var(text, "msg_title") or _meta(sel, "og:title")
             or html_to_text(sel.css("#activity-name").get() or ""))
    if not body and not (title and biz):
        for hint in GONE_HINTS:
            if hint in text:
                return {"state": "gone", "reason": hint}
        return {"state": "unknown", "reason": "页面里没有找到正文"}
    imgs = [u for u in (body.css("img::attr(data-src)").getall() or body.css("img::attr(src)").getall()) if u.startswith("http")]
    digest = _var(text, "msg_desc") or _meta(sel, "og:description") or _meta(sel, "description")
    content = html_to_text(body.get() or "") if body else ""
    return {
        "state": "ok", "reason": "", "biz": biz, "mid": mid, "idx": _int(idx) or 1, "sn": sn, "title": title,
        "author": _meta(sel, "author") or _var(text, "author"),
        "account_name": _var(text, "nickname") or html_to_text(sel.css("#js_name").get() or ""),
        "create_time": _int(_var(text, "ct")) or _int(_var(text, "oriCreateTime")),
        "digest": digest, "cover_url": _var(text, "msg_cdn_url") or _meta(sel, "og:image"),
        "article_type": ARTICLE_TYPES.get(_int(_var(text, "item_show_type")) or 0, "article"),
        "content": content or digest,                 # 图片、视频类的文章没有 js_content，用摘要
        "image_list": ",".join(dict.fromkeys(imgs)),
    }


def row_from_page(art: Dict, url: str = "") -> Dict:
    """只有文章页（指定文章链接）时拼出一行。"""
    biz, mid, idx = art.get("biz") or "", str(art.get("mid") or ""), art.get("idx") or 1
    return {
        "article_id": article_id(biz, mid, idx), "biz": biz, "mid": mid, "idx": idx,
        "article_type": art.get("article_type") or "article", "title": art.get("title") or "", "digest": art.get("digest") or "",
        "author": art.get("author") or "", "account_name": art.get("account_name") or "", "cover_url": art.get("cover_url") or "",
        "article_url": canonical_url(biz, mid, idx, art.get("sn") or "") if biz and mid else url,
        "create_time": art.get("create_time"), "content": art.get("content") or "", "image_list": art.get("image_list") or "",
    }


def merge_page(row: Dict, art: Dict) -> Dict:
    """列表信息 + 文章页：正文、图片用文章页的；列表里空着的字段用文章页补。"""
    row = dict(row)
    row["content"], row["image_list"] = art.get("content") or "", art.get("image_list") or ""
    for k in ("author", "account_name", "cover_url", "digest", "create_time", "title"):
        if not row.get(k) and art.get(k):
            row[k] = art[k]
    return row
