# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（main 分支 2026-11）media_platform/bilibili/client.py
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：去掉代理池（代理由 CrawlHub 按账号绑定）、粉丝 / 关注 / 动态接口；所有请求经过节流器；
# 412 / -352 / -412（风控）区分为 ForbiddenError；评论按一级评论数量封顶、每条回复数封顶、支持断点续爬；
# wbi 密钥缓存在客户端里，不用每次读 localStorage。
import json
from typing import Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlencode

import httpx

from .helper import API_HOST, BilibiliSign, wbi_keys_from

RISK_CODES = {-352, -412, -509, -799}          # 风控校验失败 / 请求被拦截 / 请求过于频繁


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """被风控拦截：HTTP 412、code -352 / -412 等。"""


class BiliClient:
    def __init__(self, headers: Dict, page, cookie_dict: Dict, throttle=None, timeout: int = 30):
        self.headers = headers
        self.page = page
        self.cookie_dict = cookie_dict
        self.throttle = throttle
        self.timeout = timeout
        self._wbi: Optional[tuple] = None

    async def request(self, method: str, url: str, **kwargs):
        async with httpx.AsyncClient() as client:
            r = await client.request(method, url, timeout=self.timeout, **kwargs)
        if r.status_code in (412, 403, 429):
            raise ForbiddenError(f"HTTP {r.status_code}")
        try:
            data = r.json()
        except json.JSONDecodeError:
            raise DataFetchError(r.text[:300])
        code = data.get("code")
        if code in RISK_CODES:
            raise ForbiddenError(f"code {code} {data.get('message', '')}")
        if code != 0:
            raise DataFetchError(f"code {code} {data.get('message', '')}")
        return data.get("data") or {}

    async def wbi_keys(self) -> tuple:
        if self._wbi:
            return self._wbi
        urls = ""
        try:
            ls = await self.page.evaluate("() => window.localStorage")
            urls = ls.get("wbi_img_urls", "") or (f"{ls.get('wbi_img_url')}-{ls.get('wbi_sub_url')}"
                                                  if ls.get("wbi_img_url") and ls.get("wbi_sub_url") else "")
        except Exception:  # noqa: BLE001
            urls = ""
        if urls and "-" in urls:
            self._wbi = wbi_keys_from(urls.split("-", 1))
        else:                                          # 未登录时 nav 返回 -101，但 data 里照样有 wbi_img
            async with httpx.AsyncClient() as client:
                r = await client.get(f"{API_HOST}/x/web-interface/nav", headers=self.headers, timeout=self.timeout)
            img = ((r.json().get("data") or {}).get("wbi_img")) or {}
            if not img.get("img_url"):
                raise DataFetchError("拿不到 wbi 签名密钥")
            self._wbi = wbi_keys_from([img["img_url"], img["sub_url"]])
        return self._wbi

    async def get(self, uri: str, params: Optional[Dict] = None, sign: bool = True):
        while True:
            if self.throttle is not None:
                await self.throttle.wait()
            p = dict(params or {})
            if sign and p:
                p = BilibiliSign(*await self.wbi_keys()).sign(p)
            try:
                return await self.request("GET", f"{API_HOST}{uri}" + (f"?{urlencode(p)}" if p else ""), headers=self.headers)
            except ForbiddenError as e:
                if self.throttle is None or not await self.throttle.on_forbidden(str(e)[:300], uri):
                    raise

    async def update_cookies(self, browser_context):
        cookies = await browser_context.cookies(["https://www.bilibili.com"])
        self.headers["Cookie"] = ";".join(f"{c['name']}={c['value']}" for c in cookies)
        self.cookie_dict = {c["name"]: c["value"] for c in cookies}

    async def nav(self) -> Dict:
        return await self.get("/x/web-interface/nav", sign=False)

    async def pong(self) -> bool:
        try:
            return bool((await self.nav()).get("isLogin"))
        except Exception:  # noqa: BLE001
            return False

    # ---------------- 搜索 / 详情 / UP 主 ----------------
    async def search(self, keyword: str, page: int = 1, order: str = "", pubtime_begin: int = 0, pubtime_end: int = 0) -> Dict:
        return await self.get("/x/web-interface/wbi/search/type", {
            "search_type": "video", "keyword": keyword, "page": page, "page_size": 20, "order": order,
            "pubtime_begin_s": pubtime_begin, "pubtime_end_s": pubtime_end})

    async def video_detail(self, aid: str = "", bvid: str = "") -> Dict:
        return await self.get("/x/web-interface/view/detail", {"aid": aid} if aid else {"bvid": bvid}, sign=False)

    async def play_url(self, aid, cid) -> Dict:
        """音视频合一的 mp4 直链（fnval=1，最高 720P 左右；要更高清晰度得下 DASH 再用 ffmpeg 合流，这里不做）。"""
        return await self.get("/x/player/wbi/playurl", {"avid": aid, "cid": cid, "qn": 64, "fnval": 1, "platform": "html5"})

    async def creator_videos(self, mid: str, pn: int = 1, ps: int = 30) -> Dict:
        """UP 主投稿，按发布时间倒序。这个接口风控比较严，返回 -352 时会冷却后重试。"""
        return await self.get("/x/space/wbi/arc/search", {"mid": mid, "pn": pn, "ps": ps, "order": "pubdate"})

    async def creator_info(self, mid: str) -> Dict:
        return await self.get("/x/space/wbi/acc/info", {"mid": mid})

    # ---------------- 评论 ----------------
    async def comments(self, aid: str, next_: int = 0) -> Dict:
        return await self.get("/x/v2/reply/wbi/main", {"oid": aid, "mode": 3, "type": 1, "ps": 20, "next": next_})

    async def sub_comments(self, aid: str, root: str, pn: int = 1, ps: int = 20) -> Dict:
        return await self.get("/x/v2/reply/reply", {"oid": aid, "type": 1, "root": root, "pn": pn, "ps": ps}, sign=False)

    async def get_all_comments(self, aid: str, max_count: int, with_sub: bool,
                               callback: Callable[[List[Dict], str], Awaitable[None]], start_next: int = 0, start_roots: int = 0,
                               on_progress: Optional[Callable[[int, int], None]] = None, max_sub: int = 0) -> int:
        """一级评论最多 max_count 条（可选回复，每条最多 max_sub 条，0 = 不限）；callback(评论列表, 所属一级评论 ID) 入库。
        断点续爬：从游标 start_next（已抓 start_roots 条一级评论）接着翻，每页处理完调 on_progress(下一页游标, 已抓条数)。"""
        total, roots, next_, first = 0, start_roots, start_next, start_next == 0
        while roots < max_count:
            try:
                res = await self.comments(aid, next_)
            except DataFetchError as e:
                if "12002" in str(e) or "12009" in str(e):         # 评论区已关闭 / 视频不存在
                    break
                raise
            cursor = res.get("cursor") or {}
            items: List[Dict] = res.get("replies") or []
            if first:                                               # 第一页的置顶评论单独给，放在最前面
                tops = [t for t in [(res.get("top") or {}).get("upper")] + list(res.get("top_replies") or []) if t]
                ids = {str(t.get("rpid")) for t in tops}
                items = tops + [c for c in items if str(c.get("rpid")) not in ids]
                first = False
            items = items[: max_count - roots]
            if not items:
                break
            await callback(items, "")
            roots += len(items)
            total += len(items)
            if with_sub:
                for c in items:
                    if not c.get("rcount"):
                        continue
                    pn, got = 1, 0
                    while not max_sub or got < max_sub:
                        sub = await self.sub_comments(aid, str(c["rpid"]), pn)
                        subs = sub.get("replies") or []
                        if max_sub:
                            subs = subs[: max_sub - got]
                        if not subs:
                            break
                        await callback(subs, str(c["rpid"]))
                        got += len(subs)
                        total += len(subs)
                        if int((sub.get("page") or {}).get("count") or 0) <= pn * 20:
                            break
                        pn += 1
            next_ = cursor.get("next") or 0
            if on_progress is not None:
                on_progress(next_, roots)
            if cursor.get("is_end") or not next_:
                break
        return total
