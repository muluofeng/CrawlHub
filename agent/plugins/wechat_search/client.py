# -*- coding: utf-8 -*-
"""微信公众平台后台接口（mp.weixin.qq.com 登录后，「插入超链接 → 选择其他公众号」用的两个接口）+ 文章页。

- /cgi-bin/searchbiz：按名称搜公众号，得到 fakeid（就是文章链接里的 __biz）
- /cgi-bin/appmsgpublish：按 fakeid 翻这个公众号发过的文章
这两个接口没有签名，凭登录后的 cookie + 地址里的 token 调用；每个号每天能调的次数有限，超了返回 200013。
文章页（mp.weixin.qq.com/s…）是公开的，不带登录 cookie 请求，用单独的节流器，不占后台接口的额度。
仅供个人学习研究使用，请控制频率。
"""
import json
import re
from typing import Dict, Optional, Tuple

import httpx

from .helper import MP_URL

FREQ_CODES = (200013,)                    # 操作太频繁（freq control）
LOGIN_CODES = (200003, 200040, -6)        # 登录失效 / token 不对 / 需要重新登录
LIST_PAGE = 5                             # 后台页面自己每页取 5 次群发，照这个数取


class DataFetchError(Exception):
    pass


class ForbiddenError(Exception):
    """被拦截：HTTP 403 / 429、返回的不是 JSON。"""


class FreqLimitError(Exception):
    """后台接口返回 200013：这个号调得太频繁，要等一段时间（常见是当天）才恢复。"""


class LoginExpired(Exception):
    """后台登录失效，要重新扫码。"""


class WechatClient:
    def __init__(self, headers: Dict, page, throttle=None, page_throttle=None, timeout: int = 30):
        self.headers = headers
        self.page = page
        self.throttle = throttle                # 后台接口：按账号计每日上限
        self.page_throttle = page_throttle      # 文章页：只控制间隔
        self.timeout = timeout
        self.token = ""

    async def request(self, method: str, url: str, follow: bool = False, **kwargs) -> httpx.Response:
        try:
            async with httpx.AsyncClient(follow_redirects=follow) as client:
                r = await client.request(method, url, timeout=self.timeout, **kwargs)
        except httpx.HTTPError as e:
            raise DataFetchError(f"请求失败：{type(e).__name__} {str(e)[:120]}")
        if r.status_code in (403, 418, 429):
            raise ForbiddenError(f"HTTP {r.status_code}")
        return r

    def set_token(self, url: str) -> str:
        m = re.search(r"[?&]token=(\d+)", url or "")
        self.token = m.group(1) if m else ""
        return self.token

    async def update_cookies(self, browser_context):
        cookies = await browser_context.cookies([MP_URL])
        self.headers["Cookie"] = ";".join(f"{c['name']}={c['value']}" for c in cookies)

    # ---------------- 后台接口 ----------------
    async def api(self, uri: str, params: Dict) -> Dict:
        if not self.token:
            raise LoginExpired("没有 token（未登录）")
        if self.throttle is not None:
            await self.throttle.wait()
        h = {**self.headers, "Referer": f"{MP_URL}/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77"
                                        f"&token={self.token}&lang=zh_CN"}
        r = await self.request("GET", f"{MP_URL}{uri}", headers=h,
                               params={**params, "token": self.token, "lang": "zh_CN", "f": "json", "ajax": "1"})
        try:
            data = r.json()
        except json.JSONDecodeError:
            raise ForbiddenError(f"HTTP {r.status_code} 返回的不是 JSON：{r.text[:120]}")
        base = data.get("base_resp") or {}
        ret = base.get("ret", 0)
        if ret == 0:
            return data
        msg = f"ret={ret} {base.get('err_msg') or ''}".strip()
        if ret in FREQ_CODES:
            raise FreqLimitError(msg)
        if ret in LOGIN_CODES:
            raise LoginExpired(msg)
        raise DataFetchError(msg)

    async def search_biz(self, query: str, begin: int = 0, count: int = 5) -> Dict:
        """→ {"list": [{fakeid, nickname, alias, round_head_img, signature, service_type}], "total": N}"""
        return await self.api("/cgi-bin/searchbiz", {"action": "search_biz", "begin": begin, "count": count, "query": query})

    async def list_articles(self, fakeid: str, begin: int = 0, count: int = LIST_PAGE) -> Dict:
        """→ {"publish_page": "<JSON 字符串>"}，用 helper.parse_publish_page 解。begin 按群发次数算。"""
        return await self.api("/cgi-bin/appmsgpublish", {"sub": "list", "search_field": "null", "begin": begin, "count": count,
                                                         "query": "", "fakeid": fakeid, "type": "101_1", "free_publish_type": 1,
                                                         "sub_action": "list_ex"})

    # ---------------- 文章页 ----------------
    async def article_html(self, url: str) -> Tuple[str, str]:
        """→（HTML, 跳转后的地址）。不带登录 cookie。"""
        if self.page_throttle is not None:
            await self.page_throttle.wait()
        h = {"User-Agent": self.headers.get("User-Agent", ""), "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
             "Accept-Language": "zh-CN,zh;q=0.9"}
        r = await self.request("GET", url, follow=True, headers=h)
        return r.text, str(r.url)


def pick_account(items: list, name: str) -> Optional[Dict]:
    """搜索结果里挑名称或微信号完全一样的；没有完全一样的不猜，返回 None。"""
    name = (name or "").strip()
    for x in items or []:
        if (x.get("nickname") or "").strip() == name or (x.get("alias") or "").strip().lower() == name.lower():
            return x
    return None
