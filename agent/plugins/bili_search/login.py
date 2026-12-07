# -*- coding: utf-8 -*-
# 扫码登录流程参考 MediaCrawler（main 分支 2026-11）media_platform/bilibili/login.py：
#   首页点「登录」，截 .login-scan-box 里的二维码；扫码后 SESSDATA 会被换发成新值，以此 + nav 接口 isLogin 判定登录成功
#   （浏览器里残留的过期 SESSDATA 不算登录）。
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
#
# CrawlHub 改动：二维码上传到控制中心并进入「等待人工」（远程节点也能扫）；二维码过期就重开登录框重新上传；
# 页面要求验证（极验）时转远程人工处理。验证码不自动处理。
import asyncio
import hashlib
import time

from .helper import BILI_URL

LOGIN_ENTRY = ".header-avatar-unlogin-entry, .right-entry__outside.go-login-btn .header-login-entry, .header-login-entry"
QR_SELECTOR = ".login-scan-box img, .login-scan-box canvas"
LOGIN_TIMEOUT = 300
REFRESH_EVERY = 150                 # B 站二维码 3 分钟过期，提前重开
VERIFY_TIMEOUT = 600


async def sessdata(browser_ctx) -> str:
    for c in await browser_ctx.cookies([BILI_URL]):
        if c.get("name") == "SESSDATA":
            return c.get("value") or ""
    return ""


async def needs_verify(page) -> bool:
    """极验验证框（滑块 / 点选）。"""
    try:
        for sel in (".geetest_panel_box", ".geetest_holder", ".geetest_box"):
            if await page.locator(sel).first.is_visible(timeout=300):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


async def wait_verify(ctx, page, why: str = "B站要求验证"):
    art = ctx.upload_artifact("screenshot", await page.screenshot(), "bili_verify.png")
    ctx.alert("captcha", f"{why}，转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, why, timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)


async def _open_qr(page) -> bytes:
    await page.goto(BILI_URL, wait_until="domcontentloaded")
    await asyncio.sleep(2)
    await page.locator(LOGIN_ENTRY).first.click(timeout=15000)
    el = await page.wait_for_selector(QR_SELECTOR, timeout=15000)
    await asyncio.sleep(1.5)
    return await el.screenshot()


async def login_by_qrcode(ctx, browser_ctx, page, client):
    ctx.log("B站未登录，打开登录框获取二维码")
    before = await sessdata(browser_ctx)
    try:
        qr = await _open_qr(page)
    except Exception:  # noqa: BLE001
        ctx.upload_artifact("screenshot", await page.screenshot(), "bili_login.png")
        ctx.fail("need_login", "登录框里没有找到二维码（页面结构可能变化，截图已上传）")
    last = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "bili_qrcode.png")
    ctx.wait_human("请用哔哩哔哩 App 扫描二维码登录")
    start = opened = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        now = await sessdata(browser_ctx)
        if now and now != before:
            await asyncio.sleep(3)
            await client.update_cookies(browser_ctx)
            if await client.pong():
                ctx.human_done()
                ctx.log("扫码登录成功")
                return
        if await needs_verify(page):
            await wait_verify(ctx, page, "B站登录时要求验证")
        try:
            if time.time() - opened > REFRESH_EVERY:
                qr = await _open_qr(page)
                opened = time.time()
            else:
                el = await page.query_selector(QR_SELECTOR)
                qr = await el.screenshot() if el else None
            if qr:
                h = hashlib.md5(qr).hexdigest()
                if h != last:
                    last = h
                    ctx.upload_artifact("qrcode", qr, "bili_qrcode.png")
                    ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001  扫码后登录框关闭时找不到二维码属正常
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")
