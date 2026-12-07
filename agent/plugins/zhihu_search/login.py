# -*- coding: utf-8 -*-
# 扫码登录流程参考 MediaCrawler（commit d172fc8）media_platform/zhihu/login.py：
#   以 cookie z_c0 判定登录成功，截取 canvas.Qrcode-qrcode 作为二维码。
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
#
# CrawlHub 改动：二维码不再本地弹窗，而是上传到控制中心并进入「等待人工」，
# 远程节点也能在 Web 页面扫码；二维码变化（过期刷新）时重新上传，超时以 need_login 失败。
import asyncio
import hashlib
import time

from .helper import ZHIHU_URL

QR_SELECTOR = "canvas.Qrcode-qrcode"
LOGIN_TIMEOUT = 300     # 等待扫码的总时长（秒）
REFRESH_EVERY = 100     # 每隔多久刷新一次登录页，避免二维码过期


async def has_login_cookie(browser_ctx) -> bool:
    return any(c.get("name") == "z_c0" and c.get("value") for c in await browser_ctx.cookies([ZHIHU_URL]))


async def _capture_qr(page) -> bytes:
    canvas = await page.wait_for_selector(QR_SELECTOR, timeout=15000)
    await asyncio.sleep(1)  # 等 canvas 画完
    return await canvas.screenshot()


async def login_by_qrcode(ctx, browser_ctx, page):
    ctx.log("知乎未登录，打开登录页获取二维码")
    await page.goto(f"{ZHIHU_URL}/signin", wait_until="domcontentloaded")
    try:
        qr = await _capture_qr(page)
    except Exception:  # noqa: BLE001
        shot = await page.screenshot()
        ctx.upload_artifact("screenshot", shot, "zhihu_signin.png")
        ctx.fail("need_login", "登录页上没有找到二维码（页面结构可能变化，截图已上传）")

    last_hash = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "zhihu_qrcode.png")
    ctx.wait_human("请用知乎 App 扫描二维码登录")
    start = last_refresh = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        if await has_login_cookie(browser_ctx):
            ctx.human_done()
            ctx.log("扫码登录成功")
            await asyncio.sleep(3)  # 等待登录后跳转、写入 cookie
            return
        try:
            if time.time() - last_refresh > REFRESH_EVERY:
                await page.reload(wait_until="domcontentloaded")
                last_refresh = time.time()
            qr = await _capture_qr(page)
            h = hashlib.md5(qr).hexdigest()
            if h != last_hash:  # 二维码刷新了，重新上传
                last_hash = h
                ctx.upload_artifact("qrcode", qr, "zhihu_qrcode.png")
                ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001  扫码后页面跳转时找不到 canvas 属正常
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")


VERIFY_TIMEOUT = 600


async def needs_verify(page) -> bool:
    """知乎风控时会跳到「安全验证」页（/account/unhuman），要人拖滑块或点图。"""
    try:
        if "/account/unhuman" in (page.url or ""):
            return True
        return "安全验证" in (await page.title())
    except Exception:  # noqa: BLE001
        return False


async def wait_verify(ctx, page, why: str = "知乎要求安全验证"):
    """截图存档、记告警，然后进入远程处理：画面传到控制中心运行详情页，人在网页上操作，这里重放。验证码不会自动处理。"""
    art = ctx.upload_artifact("screenshot", await page.screenshot(), "zhihu_verify.png")
    ctx.alert("captcha", f"{why}，转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, why, timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)
