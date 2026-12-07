# -*- coding: utf-8 -*-
# 扫码登录流程参考 MediaCrawler（main 分支 2026-11）media_platform/weibo/login.py：
#   打开 passport.weibo.com 的 SSO 登录页，截二维码；cookie 里出现 SSOLoginState 或 WBPSESS 变化判定登录成功，
#   之后打开 m.weibo.cn 换 H5 的 cookie。
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
#
# CrawlHub 改动：二维码上传到控制中心并进入「等待人工」；二维码变化时重新上传；超时以 need_login 失败；
# 出现安全验证页时转远程人工处理。验证码不自动处理。
import asyncio
import hashlib
import time

from .helper import M_URL

SSO_URL = "https://passport.weibo.com/sso/signin?entry=miniblog&source=miniblog"
QR_SELECTOR = "img.w-full.h-full, img[src*='qr'], .qrcode img"
LOGIN_TIMEOUT = 300
VERIFY_TIMEOUT = 600


async def _cookie(browser_ctx, name: str) -> str:
    for c in await browser_ctx.cookies():
        if c.get("name") == name:
            return c.get("value") or ""
    return ""


async def needs_verify(page) -> bool:
    """安全验证页（验证码 / 滑块）。"""
    try:
        url = page.url or ""
        if "security" in url or "verify" in url:
            return True
        return "安全验证" in (await page.title())
    except Exception:  # noqa: BLE001
        return False


async def wait_verify(ctx, page, why: str = "微博要求安全验证"):
    art = ctx.upload_artifact("screenshot", await page.screenshot(), "weibo_verify.png")
    ctx.alert("captcha", f"{why}，转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, why, timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)


async def login_by_qrcode(ctx, browser_ctx, page, client):
    ctx.log("微博未登录，打开登录页获取二维码")
    await page.goto(SSO_URL, wait_until="domcontentloaded")
    try:
        el = await page.wait_for_selector(QR_SELECTOR, timeout=20000)
        await asyncio.sleep(1.5)
        qr = await el.screenshot()
    except Exception:  # noqa: BLE001
        ctx.upload_artifact("screenshot", await page.screenshot(), "weibo_login.png")
        ctx.fail("need_login", "登录页上没有找到二维码（页面结构可能变化，截图已上传）")
    before = await _cookie(browser_ctx, "WBPSESS")
    last = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "weibo_qrcode.png")
    ctx.wait_human("请用微博 App 扫描二维码登录")
    start = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        if await _cookie(browser_ctx, "SSOLoginState") or (await _cookie(browser_ctx, "WBPSESS")) not in ("", before):
            await asyncio.sleep(3)
            await page.goto(M_URL, wait_until="domcontentloaded")       # 换 m.weibo.cn 的 H5 cookie
            await asyncio.sleep(3)
            await client.update_cookies(browser_ctx)
            if await client.pong():
                ctx.human_done()
                ctx.log("扫码登录成功")
                return
        if await needs_verify(page):
            await wait_verify(ctx, page, "微博登录时要求安全验证")
        try:
            el = await page.query_selector(QR_SELECTOR)
            if el:
                qr = await el.screenshot()
                h = hashlib.md5(qr).hexdigest()
                if h != last:
                    last = h
                    ctx.upload_artifact("qrcode", qr, "weibo_qrcode.png")
                    ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")
