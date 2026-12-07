# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit b059657）media_platform/xhs/client.py
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：去掉代理池、国际版；所有请求经过节流器（间隔、长歇、每日上限、403 冷却后重试）；
# 博主主页笔记（user_posted）按 MediaCrawler main 分支（2026-11）移植，翻页改为由插件逐页调用以便封顶和断点续爬。
# 出现验证码（HTTP 461 / 471）区分为 VerifyError，交给插件转人工；评论抓取按一级评论数量封顶并回调入库。
# 请求头 sec-ch-ua / sec-ch-ua-platform（原来写死 Chrome 128 / macOS）改为跟浏览器实际 UA 对齐。
import json
from typing import Awaitable, Callable, Dict, List, Optional
from urllib.parse import quote

import httpx

from agent.sdk.fingerprint import client_hints

from .helper import XHS_API, XHS_URL, SearchNoteType, SearchSortType, convert_cookies, get_search_id, sign_headers

IP_ERROR_CODE = 300012          # 网络 / IP 被限制
SECURITY_LIMIT_CODE = 300011    # 账号安全限制
NOTE_NOT_FOUND_CODES = (-510000, -510001)


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """被风控：HTTP 401 / 403 / 429，或 IP / 账号限制。"""


class VerifyError(Exception):
    """要求过验证码（HTTP 461 / 471）。verify_type / verify_uuid 来自响应头，网页版就是拿它们打开验证页的。"""

    def __init__(self, message: str, verify_type: str = "", verify_uuid: str = ""):
        super().__init__(message)
        self.verify_type, self.verify_uuid = verify_type, verify_uuid


class NoteNotFoundError(Exception):
    pass


def default_headers(cookie_str: str, user_agent: str) -> Dict[str, str]:
    return {
        "accept": "application/json, text/plain, */*", "accept-language": "zh-CN,zh;q=0.9",
        "cache-control": "no-cache", "content-type": "application/json;charset=UTF-8", "origin": XHS_URL,
        "pragma": "no-cache", "priority": "u=1, i", "referer": f"{XHS_URL}/",
        **client_hints(user_agent), "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors", "sec-fetch-site": "same-site", "user-agent": user_agent, "Cookie": cookie_str,
    }


class XhsClient:
    def __init__(self, headers: Dict[str, str], throttle=None, timeout: int = 30):
        self.headers = headers
        self.throttle = throttle
        self.timeout = timeout

    async def request(self, method: str, url: str, **kwargs):
        async with httpx.AsyncClient() as client:
            response = await client.request(method, url, timeout=self.timeout, **kwargs)
        if response.status_code in (461, 471):
            raise VerifyError(f"出现验证码 Verifytype={response.headers.get('Verifytype')}",
                              response.headers.get("Verifytype") or "", response.headers.get("Verifyuuid") or "")
        if response.status_code in (401, 403, 429):
            raise ForbiddenError(f"HTTP {response.status_code}")
        try:
            data = response.json()
        except (TypeError, ValueError):
            raise DataFetchError(response.text[:300])
        code = data.get("code") if isinstance(data, dict) else None
        if code == IP_ERROR_CODE:
            raise ForbiddenError("网络 / IP 被限制（300012）")
        if code == SECURITY_LIMIT_CODE:
            raise ForbiddenError("账号安全限制（300011）")
        if data.get("success"):
            return data.get("data", {})
        if code in NOTE_NOT_FOUND_CODES:
            raise NoteNotFoundError(f"笔记不存在或异常（{code}）")
        raise DataFetchError(data.get("msg") or response.text[:300])

    async def _send(self, method: str, uri: str, data: Optional[Dict] = None):
        while True:
            if self.throttle is not None:
                await self.throttle.wait()
            headers = {**self.headers, **sign_headers(uri, data or {}, self.headers.get("Cookie", ""), method)}
            try:
                if method == "GET":
                    qs = "&".join(f"{k}={quote(str(v) if v is not None else '', safe=',')}" for k, v in (data or {}).items())
                    return await self.request("GET", f"{XHS_API}{uri}" + (f"?{qs}" if qs else ""), headers=headers)
                body = json.dumps(data or {}, separators=(",", ":"), ensure_ascii=False)
                return await self.request("POST", f"{XHS_API}{uri}", data=body.encode("utf-8"), headers=headers)
            except ForbiddenError as e:
                if self.throttle is None or not await self.throttle.on_forbidden(str(e)[:300], uri):
                    raise

    async def update_cookies(self, browser_context):
        cookie_str, _ = convert_cookies(await browser_context.cookies([XHS_URL]))
        self.headers["Cookie"] = cookie_str

    async def pong(self) -> bool:
        """查自己的信息判断登录态（和其他请求一样走节流，计入每日上限）。"""
        uri = "/api/sns/web/v1/user/selfinfo"
        if self.throttle is not None:
            await self.throttle.wait()                   # 计入每日上限和请求间隔
        headers = {**self.headers, **sign_headers(uri, {}, self.headers.get("Cookie", ""), "GET")}
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(f"{XHS_API}{uri}", headers=headers, timeout=self.timeout)
            return r.status_code == 200 and bool(((r.json().get("data") or {}).get("result") or {}).get("success"))
        except Exception:  # noqa: BLE001
            return False

    async def me(self) -> Dict:
        """当前登录的用户：从 selfinfo 里找昵称和用户 ID（字段位置不固定，按名字找）。"""
        uri = "/api/sns/web/v1/user/selfinfo"
        if self.throttle is not None:
            await self.throttle.wait()
        headers = {**self.headers, **sign_headers(uri, {}, self.headers.get("Cookie", ""), "GET")}
        try:
            async with httpx.AsyncClient() as client:
                data = (await client.get(f"{XHS_API}{uri}", headers=headers, timeout=self.timeout)).json()
        except Exception:  # noqa: BLE001
            return {}

        def find(d, key):
            if isinstance(d, dict):
                if d.get(key):
                    return d[key]
                for v in d.values():
                    r = find(v, key)
                    if r:
                        return r
            return None
        uid = find(data, "user_id")
        return {"nickname": find(data, "nickname"), "url": f"{XHS_URL}/user/profile/{uid}" if uid else None}

    async def search(self, keyword: str, search_id: str, page: int = 1, page_size: int = 20,
                     sort: SearchSortType = SearchSortType.GENERAL, note_type: SearchNoteType = SearchNoteType.ALL) -> Dict:
        return await self._send("POST", "/api/sns/web/v1/search/notes", {
            "keyword": keyword, "page": page, "page_size": page_size, "search_id": search_id,
            "sort": sort.value, "note_type": note_type.value,
        })

    async def get_note(self, note_id: str, xsec_token: str, xsec_source: str = "pc_search") -> Dict:
        res = await self._send("POST", "/api/sns/web/v1/feed", {
            "source_note_id": note_id, "image_formats": ["jpg", "webp", "avif"], "extra": {"need_body_topic": 1},
            "xsec_source": xsec_source or "pc_search", "xsec_token": xsec_token,
        })
        items = (res or {}).get("items") or []
        return items[0].get("note_card", {}) if items else {}

    async def get_user_notes(self, user_id: str, cursor: str = "", xsec_token: str = "", xsec_source: str = "pc_feed") -> Dict:
        """博主主页笔记一页（30 篇，按发布时间倒序，置顶的在前）。返回 notes、has_more、cursor；每篇带自己的 xsec_token。"""
        return await self._send("GET", "/api/sns/web/v1/user_posted", {
            "num": 30, "cursor": cursor, "user_id": user_id, "image_formats": "jpg,webp,avif",
            "xsec_token": xsec_token, "xsec_source": xsec_source or "pc_feed",
        })

    async def get_comments(self, note_id: str, xsec_token: str, cursor: str = "") -> Dict:
        return await self._send("GET", "/api/sns/web/v2/comment/page", {
            "note_id": note_id, "cursor": cursor, "top_comment_id": "", "image_formats": "jpg,webp,avif",
            "xsec_token": xsec_token,
        })

    async def get_sub_comments(self, note_id: str, root_id: str, xsec_token: str, cursor: str = "") -> Dict:
        return await self._send("GET", "/api/sns/web/v2/comment/sub/page", {
            "note_id": note_id, "root_comment_id": root_id, "num": "10", "cursor": cursor,
            "image_formats": "jpg,webp,avif", "top_comment_id": "", "xsec_token": xsec_token,
        })

    async def get_all_comments(self, note_id: str, xsec_token: str, max_count: int, with_sub: bool,
                               callback: Callable[[List[Dict], str], Awaitable[None]], max_sub: int = 0) -> int:
        """一级评论最多 max_count 条（可选子评论，每条最多 max_sub 条回复，0 = 不限）；
        callback(评论原始数据列表, 所属一级评论 ID) 负责入库。返回总条数。"""
        total = roots = 0
        cursor, has_more = "", True
        while has_more and roots < max_count:
            res = await self.get_comments(note_id, xsec_token, cursor)
            has_more, cursor = res.get("has_more", False), res.get("cursor", "")
            comments = (res.get("comments") or [])[: max_count - roots]
            if not comments:
                break
            await callback(comments, "")
            roots += len(comments)
            total += len(comments)
            if not with_sub:
                continue
            for c in comments:
                subs = c.get("sub_comments") or []         # 接口顺带返回的前几条回复
                if max_sub:
                    subs = subs[:max_sub]
                if subs:
                    await callback(subs, c["id"])
                    total += len(subs)
                got = len(subs)
                sub_more, sub_cursor = c.get("sub_comment_has_more"), c.get("sub_comment_cursor", "")
                while sub_more and (not max_sub or got < max_sub):
                    try:
                        sub = await self.get_sub_comments(note_id, c["id"], xsec_token, sub_cursor)
                    except DataFetchError:
                        break
                    sub_more, sub_cursor = sub.get("has_more", False), sub.get("cursor", "")
                    items = sub.get("comments") or []
                    if max_sub:
                        items = items[: max_sub - got]
                    if not items:
                        break
                    got += len(items)
                    await callback(items, c["id"])
                    total += len(items)
        return total


def new_search_id() -> str:
    return get_search_id()
