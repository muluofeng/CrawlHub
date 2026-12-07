# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（main 分支 2026-11）media_platform/weibo/client.py（m.weibo.cn 的 H5 接口）
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：去掉代理池；所有请求经过节流器；HTTP 403 / 418 / 432 / 非 JSON（被拦截）区分为 ForbiddenError；
# 博主微博列表用 getIndex 返回的 tabsInfo 取容器 ID（拿不到就用 107603+uid）；补了长微博全文、评论回复翻页；
# 评论按一级评论数量封顶、每条回复数封顶、支持断点续爬。
import copy
import json
import re
from typing import Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlencode

import httpx

from .helper import M_URL


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """被拦截：HTTP 403 / 418 / 432、返回的不是 JSON。"""


class WeiboClient:
    def __init__(self, headers: Dict, page, throttle=None, timeout: int = 30):
        self.headers = headers
        self.page = page
        self.throttle = throttle
        self.timeout = timeout

    async def request(self, method: str, url: str, raw: bool = False, **kwargs):
        async with httpx.AsyncClient(follow_redirects=raw) as client:
            r = await client.request(method, url, timeout=self.timeout, **kwargs)
        if r.status_code in (403, 418, 432, 429):
            raise ForbiddenError(f"HTTP {r.status_code}")
        if raw:
            return r
        try:
            data = r.json()
        except json.JSONDecodeError:
            raise ForbiddenError(f"HTTP {r.status_code} 返回的不是 JSON（可能被要求登录或验证）：{r.text[:120]}")
        if data.get("ok") == 1:
            d = data.get("data")
            return d if isinstance(d, dict) else data       # 回复接口的 data 是列表，max_id 在外层：整份返回
        raise DataFetchError(str(data.get("msg") or data.get("errmsg") or data)[:200])

    async def get(self, uri: str, params: Optional[Dict] = None, headers: Optional[Dict] = None, raw: bool = False):
        while True:
            if self.throttle is not None:
                await self.throttle.wait()
            try:
                return await self.request("GET", f"{M_URL}{uri}" + (f"?{urlencode(params)}" if params else ""),
                                          raw=raw, headers=headers or self.headers)
            except ForbiddenError as e:
                if self.throttle is None or not await self.throttle.on_forbidden(str(e)[:300], uri):
                    raise

    async def update_cookies(self, browser_context):
        cookies = await browser_context.cookies([M_URL])
        self.headers["Cookie"] = ";".join(f"{c['name']}={c['value']}" for c in cookies)

    async def config(self) -> Dict:
        return await self.get("/api/config")

    async def pong(self) -> bool:
        try:
            return bool((await self.config()).get("login"))
        except Exception:  # noqa: BLE001
            return False

    # ---------------- 搜索 / 详情 / 博主 ----------------
    async def search(self, keyword: str, page: int = 1, search_type: str = "1") -> Dict:
        return await self.get("/api/container/getIndex",
                              {"containerid": f"100103type={search_type}&q={keyword}", "page_type": "searchall", "page": page})

    async def note_detail(self, note_id: str) -> Dict:
        """微博详情：m.weibo.cn/detail/<id> 页面里的 $render_data。拿不到返回空。"""
        r = await self.get(f"/detail/{note_id}", raw=True)
        m = re.search(r"var \$render_data = (\[.*?\])\[0\]", r.text, re.S)
        if not m:
            return {}
        try:
            return (json.loads(m.group(1))[0] or {}).get("status") or {}
        except (ValueError, IndexError):
            return {}

    async def long_text(self, note_id: str) -> str:
        res = await self.get("/statuses/extend", {"id": note_id})
        return res.get("longTextContent") or ""

    async def user_index(self, uid: str) -> Dict:
        return await self.get("/api/container/getIndex", {"type": "uid", "value": uid, "containerid": f"100505{uid}"})

    async def user_notes(self, uid: str, container_id: str, since_id: str = "") -> Dict:
        p = {"type": "uid", "value": uid, "containerid": container_id}
        if since_id:
            p["since_id"] = since_id
        return await self.get("/api/container/getIndex", p)

    # ---------------- 评论 ----------------
    async def comments(self, note_id: str, max_id: int = 0, max_id_type: int = 0) -> Dict:
        p = {"id": note_id, "mid": note_id, "max_id_type": max_id_type}
        if max_id:
            p["max_id"] = max_id
        h = copy.copy(self.headers)
        h["Referer"] = f"{M_URL}/detail/{note_id}"
        return await self.get("/comments/hotflow", p, headers=h)

    async def sub_comments(self, cid: str, max_id: int = 0) -> Dict:
        return await self.get("/comments/hotFlowChild", {"cid": cid, "max_id": max_id, "max_id_type": 0})

    async def get_all_comments(self, note_id: str, max_count: int, with_sub: bool,
                               callback: Callable[[List[Dict], str], Awaitable[None]], start: Optional[list] = None,
                               on_progress: Optional[Callable[[list], None]] = None, max_sub: int = 0) -> int:
        """一级评论最多 max_count 条（可选回复，每条最多 max_sub 条，0 = 不限）；callback(评论列表, 所属一级评论 ID) 入库。
        断点续爬：start = [max_id, max_id_type, 已抓一级评论数]，每页处理完调 on_progress([…])。"""
        max_id, max_id_type, roots = (start or [0, 0, 0])
        total = 0
        while roots < max_count:
            try:
                res = await self.comments(note_id, max_id, max_id_type)
            except DataFetchError:                                  # 没有评论 / 评论关闭时返回 ok=0
                break
            items: List[Dict] = (res.get("data") or [])[: max_count - roots]
            if not items:
                break
            await callback(items, "")
            roots += len(items)
            total += len(items)
            if with_sub:
                for c in items:
                    embedded = [x for x in c.get("comments") or [] if isinstance(x, dict)]
                    if max_sub:
                        embedded = embedded[:max_sub]
                    if embedded:
                        await callback(embedded, str(c.get("id")))
                        total += len(embedded)
                    got = len(embedded)
                    if int(c.get("total_number") or 0) <= got or (max_sub and got >= max_sub):
                        continue
                    sub_max, seen = 0, {str(x.get("id")) for x in embedded}
                    while not max_sub or got < max_sub:             # 内嵌的几条不够，再翻回复
                        try:
                            sub = await self.sub_comments(str(c.get("id")), sub_max)
                        except DataFetchError:
                            break
                        subs = [x for x in sub.get("data") or [] if str(x.get("id")) not in seen] if isinstance(sub, dict) else []
                        if max_sub:
                            subs = subs[: max_sub - got]
                        if not subs:
                            break
                        seen |= {str(x.get("id")) for x in subs}
                        await callback(subs, str(c.get("id")))
                        got += len(subs)
                        total += len(subs)
                        sub_max = int(sub.get("max_id") or 0)
                        if not sub_max:
                            break
            max_id, max_id_type = int(res.get("max_id") or 0), int(res.get("max_id_type") or 0)
            if on_progress is not None:
                on_progress([max_id, max_id_type, roots])
            if not max_id:
                break
        return total
