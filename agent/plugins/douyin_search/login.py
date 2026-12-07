# -*- coding: utf-8 -*-
# 扫码登录流程参考 MediaCrawler（commit b059657）media_platform/douyin/login.py：
#   登录弹窗 #login-panel-new、二维码 #animate_qrcode_container img；
#   localStorage.HasUserLogin == "1" 或 cookie LOGIN_STATUS == "1" 判定已登录。
# Copyright (c) 2025 relakkes@gmail.com · NON-COMMERCIAL LEARNING LICENSE 1.1（见 LICENSE_MediaCrawler.txt）
#
# CrawlHub 改动：二维码上传到控制中心并进入「等待人工」，远程节点也能在 Web 页面扫码；
# 不自动过滑块验证码（原项目有自动拖动滑块）：出现验证时截图交给人处理——
# 显示浏览器窗口时在窗口里手动完成，无头模式下提示打开「显示浏览器窗口」后重跑。
import asyncio
import hashlib
import time

from agent.sdk.browser import open_page

from .helper import DOUYIN_URL

QR_SELECTOR = "#animate_qrcode_container img"
DIALOG_SELECTOR = "#login-panel-new"
LOGIN_TIMEOUT = 300
VERIFY_TIMEOUT = 300


async def is_logged_in(browser_ctx, page) -> bool:
    for p in browser_ctx.pages:
        try:
            if (await p.evaluate("() => window.localStorage.getItem('HasUserLogin')")) == "1":
                return True
        except Exception:  # noqa: BLE001
            pass
    cookies = await browser_ctx.cookies([DOUYIN_URL])
    return any(c.get("name") == "LOGIN_STATUS" and c.get("value") == "1" for c in cookies)


SELF_URL = f"{DOUYIN_URL}/user/self"


async def check_self_page(ctx, page) -> dict:
    """打开「我的主页」确认服务器还认这份登录（MediaCrawler 只看本地的 HasUserLogin / LOGIN_STATUS，
    服务器那边失效了也看不出来）。返回 {"status": active / expired / verify, "user_name", "user_url"}。

    判断：出现验证 → verify；跳到登录页或弹出登录框 → expired；页面标题形如「某某的抖音」→ active，并取昵称。
    """
    import re

    await open_page(ctx, page, SELF_URL)
    title = ""
    for _ in range(10):                                   # 主页是前端渲染的，标题和登录框都要等一会儿
        await asyncio.sleep(1.5)
        if await needs_verify(page):
            return {"status": "verify"}
        try:
            if await page.locator(DIALOG_SELECTOR).first.is_visible(timeout=300) or "/login" in page.url:
                return {"status": "expired", "message": "打开「我的主页」时要求登录"}
        except Exception:  # noqa: BLE001
            pass
        title = await page.title()
        m = re.match(r"^(.+?)的(个人)?(主页|抖音)", title or "")
        if m:
            url = page.url.split("?")[0]
            return {"status": "active", "user_name": m.group(1).strip(),
                    "user_url": url if "/user/" in url and not url.endswith("/self") else None}
    # 没认出标题：页面上有没有「登录」按钮（未登录时右上角是登录按钮）
    try:
        if await page.locator("xpath=//p[text() = '登录'] | //button[normalize-space()='登录']").first.is_visible(timeout=500):
            return {"status": "expired", "message": "「我的主页」显示未登录"}
    except Exception:  # noqa: BLE001
        pass
    ctx.upload_artifact("screenshot", await page.screenshot(), "douyin_self.png")
    return {"status": "active", "message": f"没认出主页标题（{title[:40]}），按本地登录标记算有效；截图已上传"}


async def needs_verify(page) -> bool:
    """出现验证码中间页 / 滑块 / 身份验证弹窗。"""
    try:
        if "验证码中间页" in (await page.title()):
            return True
        for sel in ("#captcha_container", "#captcha-verify-image", ".captcha-verify-container", "#uc-second-verify"):
            if await page.locator(sel).first.is_visible(timeout=300):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


async def wait_verify(ctx, page, headless: bool):
    """把验证交给人：截图存档、记告警，然后进入远程处理——画面实时传到控制中心运行详情页，人在网页上拖滑块 / 点图片，
    这里在浏览器里重放；无头浏览器也能用。验证码不会自动处理。"""
    shot = await page.screenshot()
    art = ctx.upload_artifact("screenshot", shot, "douyin_verify.png")
    ctx.alert("captcha", "抖音弹出了验证（滑块或身份验证），转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, "抖音要求验证（滑块或身份验证）", timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)


async def _open_dialog(page):
    try:
        await page.wait_for_selector(DIALOG_SELECTOR, timeout=10000)
    except Exception:  # noqa: BLE001  没有自动弹出：点右上角「登录」
        await page.locator("xpath=//p[text() = '登录'] | //button[contains(., '登录')]").first.click(timeout=10000)
        await asyncio.sleep(1)


async def _capture_qr(page) -> bytes:
    img = await page.wait_for_selector(QR_SELECTOR, timeout=15000)
    await asyncio.sleep(1)
    return await img.screenshot()


async def login_by_qrcode(ctx, browser_ctx, page, headless: bool):
    ctx.log("抖音未登录，打开登录弹窗获取二维码")
    await open_page(ctx, page, DOUYIN_URL)
    await asyncio.sleep(2)
    try:
        await _open_dialog(page)
        qr = await _capture_qr(page)
    except Exception:  # noqa: BLE001
        if await needs_verify(page):
            await wait_verify(ctx, page, headless)
            return await login_by_qrcode(ctx, browser_ctx, page, headless)
        ctx.upload_artifact("screenshot", await page.screenshot(), "douyin_login.png")
        ctx.fail("need_login", "没有找到抖音登录二维码（页面结构可能变了，截图已上传）")

    last = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "douyin_qrcode.png")
    ctx.wait_human("请用抖音 App 扫描二维码登录（扫码后手机上可能还要确认）")
    start = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        if await is_logged_in(browser_ctx, page):
            ctx.human_done()
            ctx.log("扫码登录成功")
            await asyncio.sleep(5)                       # 等跳转、写 cookie
            if await needs_verify(page):
                await wait_verify(ctx, page, headless)
            return
        if await needs_verify(page):                     # 扫码后要求身份验证 / 滑块
            await wait_verify(ctx, page, headless)
            continue
        try:
            qr = await _capture_qr(page)
            h = hashlib.md5(qr).hexdigest()
            if h != last:                                # 二维码过期刷新了，重新上传
                last = h
                ctx.upload_artifact("qrcode", qr, "douyin_qrcode.png")
                ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001  扫码后弹窗变化时找不到二维码属正常
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")
