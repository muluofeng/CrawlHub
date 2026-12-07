# -*- coding: utf-8 -*-
"""公众平台后台扫码登录、登录态检查；文章页要求验证时转人工。

登录成功的判据：地址跳到带 token= 的后台首页（/cgi-bin/home?…&token=123456）。
二维码上传到控制中心并进入「等待人工」；二维码变化时重新上传；超时以 need_login 失败。验证码不自动处理。
"""
import asyncio
import hashlib
import re
import time

from .helper import MP_URL

QR_SELECTOR = "img[src*='scanloginqrcode'], img.login__type__container__scan__qrcode, .login__type__container__scan img"
LOGIN_TIMEOUT = 300
VERIFY_TIMEOUT = 600
NAME_JS = """() => {
  try { const d = window.wx && wx.commonData && wx.commonData.data; if (d && (d.nick_name || d.user_name)) return d.nick_name || d.user_name; } catch (e) {}
  const el = document.querySelector('.weui-desktop-account__nickname, .acount_box-nickname, .weui-desktop-account__info');
  return el ? (el.innerText || '').trim() : '';
}"""


def _token(url: str) -> str:
    m = re.search(r"[?&]token=(\d+)", url or "")
    return m.group(1) if m else ""


async def read_token(page, wait: float = 6) -> str:
    """已登录时打开 mp.weixin.qq.com 会跳到带 token 的后台首页；等几秒看地址里有没有 token。"""
    end = time.time() + wait
    while True:
        t = _token(getattr(page, "url", "") or "")
        if t or time.time() >= end:
            return t
        await asyncio.sleep(0.5)


async def account_name(page) -> str:
    try:
        return str(await page.evaluate(NAME_JS) or "")[:64]
    except Exception:  # noqa: BLE001
        return ""


async def login_by_qrcode(ctx, browser_ctx, page, client):
    ctx.log("公众平台未登录，打开登录页获取二维码")
    await page.goto(MP_URL + "/", wait_until="domcontentloaded")
    try:
        el = await page.wait_for_selector(QR_SELECTOR, timeout=20000)
        await asyncio.sleep(1.5)
        qr = await el.screenshot()
    except Exception:  # noqa: BLE001
        ctx.upload_artifact("screenshot", await page.screenshot(), "wechat_login.png")
        ctx.fail("need_login", "登录页上没有找到二维码（页面结构可能变化，截图已上传）")
    last = hashlib.md5(qr).hexdigest()
    ctx.upload_artifact("qrcode", qr, "wechat_qrcode.png")
    ctx.wait_human("请用公众号管理员或运营者的微信扫描二维码，并在手机上确认登录")
    start = time.time()
    while time.time() - start < LOGIN_TIMEOUT:
        await asyncio.sleep(2)
        if client.set_token(page.url):
            await asyncio.sleep(2)
            await client.update_cookies(browser_ctx)
            ctx.human_done()
            ctx.log("扫码登录成功")
            return
        try:
            el = await page.query_selector(QR_SELECTOR)
            if el:
                qr = await el.screenshot()
                h = hashlib.md5(qr).hexdigest()
                if h != last:
                    last = h
                    ctx.upload_artifact("qrcode", qr, "wechat_qrcode.png")
                    ctx.log("二维码已刷新")
        except Exception:  # noqa: BLE001
            pass
    ctx.fail("need_login", f"{LOGIN_TIMEOUT} 秒内未完成扫码登录")


# ---------------- 文章页要求验证（环境异常） ----------------
async def needs_verify(page) -> bool:
    try:
        if "wappoc_appmsgcaptcha" in (page.url or ""):
            return True
        text = await page.evaluate("() => document.body ? document.body.innerText.slice(0, 400) : ''")
        return "环境异常" in (text or "")
    except Exception:  # noqa: BLE001
        return False


async def wait_verify(ctx, page, why: str = "微信提示环境异常，要求完成验证"):
    art = ctx.upload_artifact("screenshot", await page.screenshot(), "wechat_verify.png")
    ctx.alert("captcha", f"{why}，转远程人工处理", "error", page=page.url, screenshot=art)

    async def done():
        return not await needs_verify(page)
    await ctx.remote_verify(page, done, why, timeout=VERIFY_TIMEOUT)
    await asyncio.sleep(2)


async def browser_article(ctx, page, url: str) -> str:
    """用浏览器打开文章页（httpx 被要求验证时用）；页面要求验证就转人工，完成后返回 HTML。"""
    from agent.sdk.browser import open_page

    await open_page(ctx, page, url)
    await asyncio.sleep(1.5)
    if await needs_verify(page):
        await wait_verify(ctx, page)
    return await page.content()
