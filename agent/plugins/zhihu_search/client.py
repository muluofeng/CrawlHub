# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit d172fc8）media_platform/zhihu/client.py
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：去掉代理池；用户主页（回答 / 文章 / 视频列表）按 MediaCrawler main 分支（2026-11）移植，翻页由插件逐页调用；
# 指定回答 / 文章改用 v4 详情接口（原项目解析网页）；全局 config 改为构造参数；
# 403 区分为签名失效（sign_invalid）；评论抓取增加数量上限与回调；
# 所有接口请求统一经过节流器（agent/sdk/throttle.py：间隔、长歇、每日上限、403 冷却后重试一次）。
import asyncio
import json
from typing import Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlencode

import httpx

from .helper import (ZHIHU_URL, ZHIHU_ZHUANLAN_URL, SearchSort, SearchTime, SearchType, ZhihuComment, ZhihuContent,
                     ZhihuExtractor, convert_cookies, sign)


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """403：签名失效或被风控。"""


class ZhiHuClient:
    def __init__(self, headers: Dict[str, str], cookie_dict: Dict[str, str], timeout: int = 15, throttle=None):
        self.timeout = timeout
        self.throttle = throttle        # 节流器；为空时不限速（只在测试里这样用）
        self.default_headers = headers
        self.cookie_dict = cookie_dict
        self._extractor = ZhihuExtractor()

    def _pre_headers(self, url: str) -> Dict:
        """给请求头加签名 x-zst-81 / x-zse-96（依赖 cookie 中的 d_c0）。"""
        if not self.cookie_dict.get("d_c0"):
            raise DataFetchError("cookie 中没有 d_c0，无法签名")
        sign_res = sign(url, self.default_headers["cookie"])
        headers = self.default_headers.copy()
        headers["x-zst-81"] = sign_res["x-zst-81"]
        headers["x-zse-96"] = sign_res["x-zse-96"]
        return headers

    async def request(self, method: str, url: str, **kwargs):
        last: Optional[Exception] = None
        for i in range(3):
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.request(method, url, timeout=self.timeout, **kwargs)
                break
            except httpx.TransportError as e:
                last = e
                await asyncio.sleep(1 + i)
        else:
            raise last  # type: ignore[misc]
        if response.status_code != 200:
            if response.status_code == 403:
                raise ForbiddenError(response.text[:300])
            if response.status_code == 404:  # 没有评论的内容也会返回 404
                return {}
            raise DataFetchError(f"HTTP {response.status_code}: {response.text[:300]}")
        try:
            data: Dict = response.json()
        except json.JSONDecodeError:
            raise DataFetchError(response.text[:300])
        if data.get("error"):
            raise DataFetchError(data.get("error", {}).get("message"))
        return data

    async def get(self, uri: str, params: Optional[Dict] = None):
        final_uri = uri + ("?" + urlencode(params) if isinstance(params, dict) else "")
        base_url = ZHIHU_URL if "/p/" not in uri else ZHIHU_ZHUANLAN_URL
        while True:
            if self.throttle is not None:
                await self.throttle.wait()
            headers = self._pre_headers(final_uri)       # 每次重新签名
            try:
                return await self.request("GET", base_url + final_uri, headers=headers)
            except ForbiddenError as e:
                # 403：先冷却并放慢，再试；冷却次数用完就抛给插件判定签名失效 / 被风控
                if self.throttle is None or not await self.throttle.on_forbidden(str(e)[:300], uri):
                    raise

    async def pong(self) -> bool:
        """检查登录态是否有效。"""
        try:
            res = await self.get("/api/v4/me", {"include": "email,is_active,is_bind_phone"})
            return bool(res.get("uid") and res.get("name"))
        except Exception:  # noqa: BLE001
            return False

    async def me(self) -> Dict:
        """当前登录的用户：昵称和主页。"""
        try:
            res = await self.get("/api/v4/me", {"include": "email,is_active,is_bind_phone"})
        except Exception:  # noqa: BLE001
            return {}
        token = res.get("url_token")
        return {"name": res.get("name"), "url": f"{ZHIHU_URL}/people/{token}" if token else None}

    async def update_cookies(self, browser_context, urls: Optional[List[str]] = None):
        cookies = await browser_context.cookies(urls=urls or [ZHIHU_URL])
        cookie_str, cookie_dict = convert_cookies(cookies)
        self.default_headers["cookie"] = cookie_str
        self.cookie_dict = cookie_dict

    async def search(self, keyword: str, page: int = 1, page_size: int = 20,
                     sort: SearchSort = SearchSort.DEFAULT, note_type: SearchType = SearchType.DEFAULT,
                     search_time: SearchTime = SearchTime.DEFAULT) -> tuple[List[ZhihuContent], Dict]:
        """关键词搜索，返回 (内容列表, 原始响应)。"""
        params = {
            "gk_version": "gz-gaokao", "t": "general", "q": keyword, "correction": 1,
            "offset": (page - 1) * page_size, "limit": page_size, "filter_fields": "",
            "lc_idx": (page - 1) * page_size, "show_all_topics": 0, "search_source": "Filter",
            "time_interval": search_time.value, "sort": sort.value, "vertical": note_type.value,
        }
        res = await self.get("/api/v4/search_v3", params)
        return self._extractor.extract_contents_from_search(res), res

    async def get_content_detail(self, content: ZhihuContent) -> Dict:
        """回答 / 文章详情：搜索接口不给收藏数、感谢数，要单独请求一次。视频不支持，返回空。"""
        if content.content_type == "answer":
            return await self.get(f"/api/v4/answers/{content.content_id}",
                                  {"include": "voteup_count,comment_count,favlists_count,thanks_count"})
        if content.content_type == "article":
            return await self.get(f"/api/v4/articles/{content.content_id}", {})
        return {}

    # ---------------- 用户主页 / 指定内容 ----------------
    MEMBER_INCLUDE = {
        "answers": "data[*].is_normal,admin_closed_comment,reward_info,is_collapsed,annotation_action,annotation_detail,"
                   "collapse_reason,collapsed_by,suggest_edit,comment_count,can_comment,content,editable_content,attachment,"
                   "voteup_count,reshipment_settings,comment_permission,created_time,updated_time,review_info,excerpt,paid_info,"
                   "reaction_instruction,is_labeled,label_info,relationship.is_authorized,voting,is_author,is_thanked,is_nothelp;"
                   "data[*].vessay_info;data[*].author.badge[?(type=best_answerer)].topics;data[*].author.vip_info;"
                   "data[*].question.has_publishing_draft,relationship",
        "articles": "data[*].comment_count,suggest_edit,is_normal,thumbnail_extra_info,thumbnail,can_comment,comment_permission,"
                    "admin_closed_comment,content,voteup_count,created,updated,upvoted_followees,voting,review_info,"
                    "reaction_instruction,is_labeled,label_info;data[*].vessay_info;data[*].author.badge[?(type=best_answerer)].topics;"
                    "data[*].author.vip_info;",
        "zvideos": "similar_zvideo,creation_relationship,reaction_instruction",
    }

    async def get_member_contents(self, url_token: str, kind: str, offset: int = 0, limit: int = 20) -> tuple[List[ZhihuContent], Dict]:
        """用户主页的回答 / 文章 / 视频一页（kind = answers / articles / zvideos，按发布时间倒序）。返回 (内容列表, 原始响应)。"""
        params = {"include": self.MEMBER_INCLUDE[kind], "offset": offset, "limit": limit}
        if kind == "zvideos":
            params["similar_aggregation"] = "true"
        else:
            params["order_by"] = "created"
        res = await self.get(f"/api/v4/members/{url_token}/{kind}", params)
        return self._extractor._extract_content_list((res or {}).get("data") or []), res or {}

    async def get_answer(self, answer_id: str) -> Optional[ZhihuContent]:
        res = await self.get(f"/api/v4/answers/{answer_id}", {
            "include": "content,excerpt,voteup_count,comment_count,favlists_count,thanks_count,created_time,updated_time,question,author"})
        if not res:
            return None
        c = self._extractor._extract_answer_content({**res, "type": res.get("type") or "answer"})
        self._extractor.apply_detail(c, res)
        return c

    async def get_article(self, article_id: str) -> Optional[ZhihuContent]:
        res = await self.get(f"/api/v4/articles/{article_id}", {})
        if not res:
            return None
        c = self._extractor._extract_article_content({**res, "type": res.get("type") or "article"})
        self._extractor.apply_detail(c, res)
        return c

    async def get_root_comments(self, content_id: str, content_type: str, offset: str = "", limit: int = 10,
                                order_by: str = "score") -> Dict:
        uri = f"/api/v4/comment_v5/{content_type}s/{content_id}/root_comment"
        return await self.get(uri, {"order": order_by, "offset": offset, "limit": limit})

    async def get_child_comments(self, root_comment_id: str, offset: str = "", limit: int = 10,
                                 order_by: str = "sort") -> Dict:
        uri = f"/api/v4/comment_v5/comment/{root_comment_id}/child_comment"
        return await self.get(uri, {"order": order_by, "offset": offset, "limit": limit})

    async def get_note_all_comments(self, content: ZhihuContent, max_count: int, with_sub: bool,
                                    callback: Callable[[List[ZhihuComment], List[Dict]], Awaitable[None]],
                                    max_sub: int = 0) -> int:
        """抓取一条内容的一级评论（可选子评论），最多 max_count 条一级评论、每条最多 max_sub 条回复（0 = 不限）。返回总条数。"""
        total, roots, offset, prev_offset, is_end = 0, 0, "", None, False
        while not is_end and roots < max_count:
            prev_offset = offset
            res = await self.get_root_comments(content.content_id, content.content_type, offset, 10)
            if not res:
                break
            paging = res.get("paging", {})
            is_end = paging.get("is_end")
            offset = self._extractor.extract_offset(paging)
            raw = (res.get("data") or [])[: max_count - roots]
            comments = self._extractor.extract_comments(content, raw)
            if not comments:
                break
            await callback(comments, raw)
            roots += len(comments)
            total += len(comments)
            if with_sub:
                total += await self._get_sub_comments(content, comments, callback, max_sub)
            if prev_offset == offset:
                break
        return total

    async def _get_sub_comments(self, content: ZhihuContent, comments: List[ZhihuComment], callback, max_sub: int = 0) -> int:
        total = 0
        for parent in comments:
            if not parent.sub_comment_count:
                continue
            offset, is_end, got = "", False, 0
            while not is_end and (not max_sub or got < max_sub):
                prev_offset = offset
                res = await self.get_child_comments(parent.comment_id, offset, 10)
                if not res:
                    break
                paging = res.get("paging", {})
                is_end = paging.get("is_end")
                offset = self._extractor.extract_offset(paging)
                raw = res.get("data") or []
                if max_sub:
                    raw = raw[: max_sub - got]
                subs = self._extractor.extract_comments(content, raw)
                if not subs:
                    break
                got += len(subs)
                for s in subs:
                    s.parent_comment_id = s.parent_comment_id or parent.comment_id
                    s.root_comment_id = parent.comment_id
                await callback(subs, raw)
                total += len(subs)
                if prev_offset == offset:
                    break
        return total
