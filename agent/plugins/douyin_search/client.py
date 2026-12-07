# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit b059657）media_platform/douyin/client.py
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：去掉代理池；所有请求经过节流器（间隔、长歇、每日上限、403 冷却后重试）；
# 被拦截（空响应 / blocked / 403）区分为 ForbiddenError；评论抓取按一级评论数量封顶并回调入库；
# 账号主页作品、作品详情、短链解析按 MediaCrawler main 分支（2026-11）的实现移植，主页翻页改为由插件逐页调用以便封顶和断点续爬；
# 接口参数里的系统和浏览器版本（原来写死 Mac / Chrome 125）改为跟浏览器实际 UA 对齐，Linux 节点也一致。
import copy
import json
import urllib.parse
from typing import Awaitable, Callable, Dict, List, Optional

import httpx

from agent.sdk.fingerprint import major_of, os_profile, ua_os_kind

from .helper import DOUYIN_URL, PublishTimeType, SearchSortType, convert_cookies, get_a_bogus, get_web_id

# 抖音边缘网关 ArgusSecurityPlugin 要求的请求头，目前不校验取值（原项目注释）
DOUYIN_ARGUS_HEADER_VALUE = "1"
COOKIE_URLS = ["https://douyin.com", DOUYIN_URL, "https://creator.douyin.com", "https://live.douyin.com"]


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """被风控拦截：空响应、blocked、403。"""


class DouYinClient:
    def __init__(self, headers: Dict, page, cookie_dict: Dict, throttle=None, timeout: int = 30):
        self.headers = headers
        self.headers.setdefault("x-tt-argus", DOUYIN_ARGUS_HEADER_VALUE)
        uifid = cookie_dict.get("UIFID") or cookie_dict.get("UIFID_TEMP", "")
        if uifid:
            self.headers.setdefault("uifid", uifid)
        self.page = page                # 已打开抖音的浏览器页面：取 localStorage 里的 msToken
        self.cookie_dict = cookie_dict
        self.throttle = throttle
        self.timeout = timeout
        self.keyword = ""

    async def _common_params(self) -> Dict:
        local_storage: Dict = await self.page.evaluate("() => window.localStorage")
        ua = self.headers.get("User-Agent", "")          # 系统和版本跟浏览器实际用的 UA 对齐
        prof = os_profile({"mac": "darwin", "windows": "win32", "linux": "linux"}[ua_os_kind(ua)])
        return {
            "device_platform": "webapp", "aid": "6383", "channel": "channel_pc_web", "version_code": "190600",
            "version_name": "19.6.0", "update_version_code": "170400", "pc_client_type": "1", "cookie_enabled": "true",
            "browser_language": "zh-CN", "browser_platform": prof["nav"], "browser_name": "Chrome",
            "browser_version": f"{major_of(ua)}.0.0.0", "browser_online": "true", "engine_name": "Blink",
            "os_name": prof["os_name"], "os_version": prof["os_version"], "cpu_core_num": "8", "device_memory": "8", "engine_version": "109.0",
            "platform": "PC", "screen_width": "2560", "screen_height": "1440", "effective_type": "4g",
            "round_trip_time": "50", "webid": get_web_id(), "msToken": local_storage.get("xmst"),
        }

    async def request(self, method: str, url: str, **kwargs):
        async with httpx.AsyncClient() as client:
            response = await client.request(method, url, timeout=self.timeout, **kwargs)
        if response.status_code == 403 or response.text in ("", "blocked"):
            raise ForbiddenError(f"HTTP {response.status_code} {response.text[:200]}")
        try:
            return response.json()
        except json.JSONDecodeError:
            raise DataFetchError(response.text[:300])

    async def get(self, uri: str, params: Dict, headers: Optional[Dict] = None):
        while True:
            if self.throttle is not None:
                await self.throttle.wait()
            p = dict(params)
            p.update(await self._common_params())
            h = headers or self.headers
            if "/v1/web/general/search" not in uri:          # 搜索接口不需要 a_bogus
                p["a_bogus"] = get_a_bogus(uri, urllib.parse.urlencode(p), h["User-Agent"])
            try:
                return await self.request("GET", f"{DOUYIN_URL}{uri}", params=p, headers=h)
            except ForbiddenError as e:
                if self.throttle is None or not await self.throttle.on_forbidden(str(e)[:300], uri):
                    raise

    async def update_cookies(self, browser_context):
        cookie_str, cookie_dict = convert_cookies(await browser_context.cookies(COOKIE_URLS))
        self.headers["Cookie"] = cookie_str
        self.cookie_dict = cookie_dict

    def _referer_headers(self) -> Dict:
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(f"{DOUYIN_URL}/search/{self.keyword}?type=general", safe=":/?=&")
        return headers

    async def search(self, keyword: str, offset: int = 0, sort: SearchSortType = SearchSortType.GENERAL,
                     publish_time: PublishTimeType = PublishTimeType.UNLIMITED, search_id: str = "") -> Dict:
        self.keyword = keyword
        params = {
            "search_channel": "aweme_general", "enable_history": "1", "keyword": keyword,
            "search_source": "tab_search", "query_correct_type": "1", "is_filter_search": "0",
            "from_group_id": "", "offset": offset, "count": "15", "need_filter_settings": "1",
            "list_type": "multi", "search_id": search_id,
        }
        if sort != SearchSortType.GENERAL or publish_time != PublishTimeType.UNLIMITED:
            params["filter_selected"] = json.dumps({"sort_type": str(sort.value), "publish_time": str(publish_time.value)})
            params["is_filter_search"] = 1
        return await self.get("/aweme/v1/web/general/search/single/", params, headers=self._referer_headers())

    # ---------------- 账号主页 / 指定作品 ----------------
    async def get_user_info(self, sec_user_id: str) -> Dict:
        return await self.get("/aweme/v1/web/user/profile/other/",
                              {"sec_user_id": sec_user_id, "publish_video_strategy_type": 2, "personal_center_strategy": 1})

    async def get_user_aweme_posts(self, sec_user_id: str, max_cursor=0) -> Dict:
        """主页作品一页（18 个，按发布时间倒序，置顶的在最前面）。返回 aweme_list、has_more、max_cursor。"""
        return await self.get("/aweme/v1/web/aweme/post/",
                              {"sec_user_id": sec_user_id, "count": 18, "max_cursor": max_cursor or "",
                               "locate_query": "false", "publish_video_strategy_type": 2})

    async def get_video_by_id(self, aweme_id: str) -> Dict:
        """作品详情。抖音 detail 接口的风控要求 uifid 和 verifyFp / fp（取自 cookie s_v_web_id）成套出现，缺一直接 403。"""
        s_v_web_id = self.cookie_dict.get("s_v_web_id", "")
        params = {"aweme_id": aweme_id, "uifid": self.cookie_dict.get("UIFID") or self.cookie_dict.get("UIFID_TEMP", ""),
                  "verifyFp": s_v_web_id, "fp": s_v_web_id}
        headers = copy.copy(self.headers)
        headers.pop("Origin", None)
        res = await self.get("/aweme/v1/web/aweme/detail/", params, headers)
        return res.get("aweme_detail") or {}

    async def resolve_short_url(self, short_url: str) -> str:
        """v.douyin.com 短链 → 跳转后的完整地址（失败返回空串）。"""
        try:
            async with httpx.AsyncClient(follow_redirects=False) as client:
                r = await client.get(short_url, timeout=10, headers={"User-Agent": self.headers.get("User-Agent", "")})
            return r.headers.get("Location", "") if r.status_code in (301, 302, 303, 307, 308) else ""
        except httpx.HTTPError:
            return ""

    async def get_comments(self, aweme_id: str, cursor: int = 0) -> Dict:
        return await self.get("/aweme/v1/web/comment/list/",
                              {"aweme_id": aweme_id, "cursor": cursor, "count": 20, "item_type": 0},
                              headers=self._referer_headers())

    async def get_sub_comments(self, aweme_id: str, comment_id: str, cursor: int = 0) -> Dict:
        return await self.get("/aweme/v1/web/comment/list/reply/",
                              {"comment_id": comment_id, "cursor": cursor, "count": 20, "item_type": 0,
                               "item_id": aweme_id}, headers=self._referer_headers())

    async def get_all_comments(self, aweme_id: str, max_count: int, with_sub: bool,
                               callback: Callable[[List[Dict], bool], Awaitable[None]],
                               start_cursor: int = 0, start_roots: int = 0,
                               on_progress: Optional[Callable[[int, int], None]] = None, max_sub: int = 0) -> int:
        """一级评论最多 max_count 条（可选子评论，每条一级评论最多 max_sub 条回复，0 = 不限）；
        callback(评论原始数据列表, 是否子评论) 负责入库。返回本次抓到的条数。

        断点续爬：从 start_cursor（已抓 start_roots 条一级评论）接着翻；每处理完一页一级评论（含其子评论）
        调用 on_progress(下一页游标, 已抓一级评论数)，由插件存进断点进度。
        """
        total, roots = 0, start_roots
        cursor, has_more = start_cursor, 1
        while has_more and roots < max_count:
            res = await self.get_comments(aweme_id, cursor)
            has_more, cursor = res.get("has_more", 0), res.get("cursor", 0)
            comments = (res.get("comments") or [])[: max_count - roots]
            if not comments:
                break
            await callback(comments, False)
            roots += len(comments)
            total += len(comments)
            if with_sub:
                for c in comments:
                    if not c.get("reply_comment_total"):
                        continue
                    sub_cursor, sub_more, got = 0, 1, 0
                    while sub_more and (not max_sub or got < max_sub):
                        sub = await self.get_sub_comments(aweme_id, c["cid"], sub_cursor)
                        sub_more, sub_cursor = sub.get("has_more", 0), sub.get("cursor", 0)
                        items = sub.get("comments") or []
                        if max_sub:
                            items = items[: max_sub - got]
                        if not items:
                            break
                        got += len(items)
                        for s in items:
                            s["_root_cid"] = c["cid"]
                        await callback(items, True)
                        total += len(items)
            if on_progress is not None:
                on_progress(cursor, roots)
        return total
