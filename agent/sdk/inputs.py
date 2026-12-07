"""插件参数里的多行输入：关键词列表、链接列表。"""
import re
from typing import List


def split_lines(v) -> List[str]:
    """关键词列表：按换行、逗号、分号分隔（一行里的空格保留，「手工 水饺」是一个搜索词），去重保序。"""
    parts = [str(x) for x in v] if isinstance(v, list) else re.split(r"[\n\r,，;；]+", str(v or ""))
    return list(dict.fromkeys(p.strip() for p in parts if p.strip()))


def split_inputs(v) -> List[str]:
    """链接 / ID 列表：按换行、空格、逗号分隔，去重保序。"""
    parts = [str(x) for x in v] if isinstance(v, list) else re.split(r"[\s,，;；]+", str(v or ""))
    return list(dict.fromkeys(p.strip() for p in parts if p.strip()))


def url_params(url: str) -> dict:
    from urllib.parse import parse_qs, urlsplit
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items() if v}


async def resolve_redirect(url: str, user_agent: str = "") -> str:
    """分享短链（v.douyin.com / xhslink.com / zhihu.com 短链）→ 跳转后的地址；失败返回空串。走进程的代理设置。"""
    import httpx
    if not url.startswith("http"):
        url = "https://" + url
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=10) as c:
            r = await c.get(url, headers={"User-Agent": user_agent or "Mozilla/5.0"})
        return str(r.url) if str(r.url) != url else ""
    except httpx.HTTPError:
        return ""
