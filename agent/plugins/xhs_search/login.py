# -*- coding: utf-8 -*-
# 扫码登录流程参考 MediaCrawler（commit b059657）media_platform/xhs/login.py：
#   二维码 img.qrcode-img；没自动弹出时点侧栏「登录」；web_session cookie 变化或 selfinfo 接口成功判定已登录；
#   页面出现「请通过验证」表示要过验证码。
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
#
# CrawlHub 改动：二维码上传到控制中心并进入「等待人工」；验证码不自动处理，截图交给人在浏览器窗口里完成
# （无头模式下提示打开「显示浏览器窗口」后重跑）。
import asyncio
import hashlib
import time

from agent.sdk.browser import open_page

from .helper import XHS_URL

QR_SELECTOR = "img.qrcode-img"
LOGIN_TIMEOUT = 300
VERIFY_TIMEOUT = 600


async def web_session(browser_ctx) -> str:
    for c in await browser_ctx.cookies([XHS_URL]):
        if c.get("name") == "web_session":
            return c.get("value") or ""
    return ""


async def needs_verify(page) -> bool:
    try:
        if "/website-login/captcha" in (page.url or "") or "请通过验证" in (await page.content()):
            return True
        for sel in (".red-captcha", "#red-captcha", ".captcha-container"):
            if await page.locator(sel).first.is_visible(timeout=300):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


async def wait_verify(ctx, page, headless: bool, why: str = "小红书要求过验证"):
    """把验证交给人：截图存档、记告警，然后进入远程处理（画面传到控制中心运行详情页，人在网页上操作，这里重放）。
    无头浏览器也能用；验证码不会自动处理。"""
    art = ctx.upload_artifact("screenshot", await page.screenshot(), "xhs_verify.png")
    ctx.alert("captcha", f"{why}，转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, why, timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)


async def _capture_qr(page) -> bytes:
    img = await page.wait_for_selector(QR_SELECTOR, timeout=8000)
    await asyncio.sleep(1)
    return await img.screenshot()


async def login_by_qrcode(ctx, browser_ctx, page, client, headless: bool):
    ctx.log("小红书未登录，打开登录弹窗获取二维码")
    await open_page(ctx, page, XHS_URL)
    await asyncio.sleep(3)
    guest_session = await web_session(browser_ctx)          # 游客也有 web_session，登录后会变
    try:
        try:
            qr = await _capture_qr(page)
        except Exception:  # noqa: BLE001  没自动弹出：点「登录」
            await page.locator("xpath=//*[@id='app']//button[contains(., '登录')] | //div[contains(@class,'login-btn')]").first.click(timeout=8000)
            qr = await _capture_qr(page)
    except Exception:  # noqa: BLE001
        if await needs_verify(page):
            await wait_verify(ctx, page, headless)
            return await login_by_qrcode(ctx, browser_ctx, page, client, headless)
        ctx.upload_artifact("screenshot", await page.screenshot(), "xhs_login.png")
        ctx.fail("need_login", "没有找到小红书登录二维码（页面结构可能变了，截图已上传）")

    last = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "xhs_qrcode.png")
    ctx.wait_human("请用小红书 App 扫描二维码登录")
    start = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        cur = await web_session(browser_ctx)
        if cur and cur != guest_session:
            await client.update_cookies(browser_ctx)
            if await client.pong():
                ctx.human_done()
                ctx.log("扫码登录成功")
                await asyncio.sleep(3)
                return
        if await needs_verify(page):
            await wait_verify(ctx, page, headless)
            continue
        try:
            qr = await _capture_qr(page)
            h = hashlib.md5(qr).hexdigest()
            if h != last:
                last = h
                ctx.upload_artifact("qrcode", qr, "xhs_qrcode.png")
                ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")
