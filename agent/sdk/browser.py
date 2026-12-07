"""浏览器工具：按平台使用独立的 persistent profile，并用文件锁保证同一 profile 同时只被一个进程使用。

（Playwright 不允许多个实例同时使用同一个 user_data_dir。）
"""
import asyncio
import functools
import os
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from agent.sdk import fingerprint
from agent.sdk.context import Context, PluginError

STEALTH_JS = Path(__file__).with_name("stealth.min.js")
# 兼容旧代码；浏览器实际用的 UA 由 persistent_context 按本机系统和 Chromium 版本生成（见 fingerprint.py）
DEFAULT_UA = fingerprint.user_agent()
IS_LINUX = sys.platform.startswith("linux")


def has_display() -> bool:
    """Linux 上有没有图形界面（有头浏览器要用）。Mac / Windows 总是有。"""
    return not IS_LINUX or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@functools.lru_cache(maxsize=1)
def has_cjk_fonts() -> bool:
    """Linux 上装没装中文字体。没装的话页面和验证码画面里的中文是方框，点选文字的验证码没法做。"""
    if not IS_LINUX:
        return True
    if not shutil.which("fc-list"):
        return False
    try:
        out = subprocess.run(["fc-list", ":lang=zh", "family"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.strip())


@asynccontextmanager
async def persistent_context(ctx: Context, platform: str, headless: bool = None, user_agent: str = None,
                             wait_lock_seconds: int = 600):
    """user_agent 不传时按本机系统 + 本机 Chromium 大版本生成，和页面里能读到的真实信息一致。"""
    from playwright.async_api import async_playwright

    profile = ctx.profile_dir(platform)
    lock = FileLock(str(profile) + ".lock")
    try:
        lock.acquire(timeout=1)
    except Timeout:
        ctx.log(f"浏览器配置 {platform} 正被本机其他任务使用，排队等待…", "WARN")
        try:
            await asyncio.to_thread(lock.acquire, timeout=wait_lock_seconds)
        except Timeout:
            raise PluginError("timeout", f"等待浏览器配置 {platform} 超时")
    try:
        async with async_playwright() as pw:
            extra = {"proxy": playwright_proxy(ctx.proxy)} if getattr(ctx, "proxy", None) else {}
            want_headless = ctx.headless if headless is None else headless
            if not want_headless and not has_display():
                ctx.log("这台 Linux 节点没有图形界面（没设 DISPLAY），改用无头模式；"
                        "要看浏览器窗口，装 Xvfb 后用 xvfb-run 启动节点", "WARN")
                want_headless = True
            if IS_LINUX:
                if not has_cjk_fonts():
                    ctx.log("这台节点没装中文字体，页面和验证码画面里的中文会显示成方框（点选文字的验证码没法做）。"
                            "装字体：Debian/Ubuntu 用 sudo apt install fonts-noto-cjk", "WARN")
                extra["args"] = ["--disable-dev-shm-usage"]      # Docker 里 /dev/shm 默认只有 64M，Chromium 会崩
            if not user_agent:
                major = await asyncio.to_thread(fingerprint.chromium_major, pw.chromium.executable_path,
                                                getattr(ctx, "data_dir", None))
                user_agent = fingerprint.user_agent(major)
            browser_ctx = await pw.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=want_headless,
                viewport={"width": 1920, "height": 1080},
                user_agent=user_agent,
                locale="zh-CN",
                **extra,
            )
            if STEALTH_JS.exists():
                await browser_ctx.add_init_script(path=str(STEALTH_JS))
            try:
                yield browser_ctx
            finally:
                await browser_ctx.close()
    finally:
        lock.release()


def parse_cookie_text(text: str, domain: str) -> list:
    """把用户粘贴的 Cookie 转成 Playwright 的 cookies。支持两种格式：
    1. 浏览器开发者工具里请求头的 Cookie：「a=1; b=2」（可以带「Cookie:」前缀）；
    2. Cookie 导出插件（如 EditThisCookie / Cookie-Editor）导出的 JSON 数组。"""
    import json
    text = (text or "").strip()
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()
    out = []
    if text.startswith("["):
        for c in json.loads(text):
            if not c.get("name"):
                continue
            item = {"name": str(c["name"]), "value": str(c.get("value", "")), "domain": c.get("domain") or domain,
                    "path": c.get("path") or "/"}
            if c.get("expirationDate") or c.get("expires"):
                item["expires"] = float(c.get("expirationDate") or c.get("expires"))
            for k_src, k_dst in (("httpOnly", "httpOnly"), ("secure", "secure")):
                if k_src in c:
                    item[k_dst] = bool(c[k_src])
            out.append(item)
        return out
    for part in text.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        if name.strip():
            out.append({"name": name.strip(), "value": value.strip(), "domain": domain, "path": "/"})
    return out


async def import_cookies(ctx: Context, browser_ctx, text: str, domain: str) -> int:
    """把粘贴的 Cookie 写进这个账号的浏览器目录（之后一直复用），返回写入的个数。"""
    try:
        cookies = parse_cookie_text(text, domain)
    except ValueError as e:
        raise PluginError("error", f"Cookie 格式不对：{e}")
    if not cookies:
        raise PluginError("error", "没认出 Cookie：请粘贴「名字=值; 名字=值」，或 Cookie 导出插件导出的 JSON")
    await browser_ctx.add_cookies(cookies)
    ctx.log(f"已写入 Cookie {len(cookies)} 个（{', '.join(sorted({c['name'] for c in cookies})[:8])}…），刷新页面检查登录态")
    return len(cookies)


def playwright_proxy(url: str) -> dict:
    """http://用户名:密码@IP:端口 → Playwright 的 proxy 参数（账号密码要单独给）。"""
    from urllib.parse import unquote, urlsplit
    u = urlsplit(url)
    out = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        out["username"], out["password"] = unquote(u.username), unquote(u.password or "")
    return out


def mask_proxy(url: str) -> str:
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return f"{u.scheme}://{u.hostname}:{u.port}" + ("（带账号密码）" if u.username else "")


async def open_page(ctx: Context, page, url: str, timeout: int = 60, tries: int = 2):
    """打开页面：新建的浏览器目录第一次启动常常很慢（实测小红书第一次会超过 30 秒），
    所以默认等 60 秒；超时后先停止加载再试一次，最后一次只等到开始收到响应（commit）就继续。"""
    from playwright.async_api import TimeoutError as PwTimeout

    for i in range(tries):
        last = i == tries - 1
        try:
            return await page.goto(url, wait_until="commit" if last and i else "domcontentloaded", timeout=timeout * 1000)
        except PwTimeout:
            if last:
                raise PluginError("timeout", f"打开 {url} 超时（{timeout} 秒 × {tries} 次），网络慢或浏览器目录异常")
            ctx.log(f"打开 {url} 超过 {timeout} 秒，停止加载后重试", "WARN")
            try:
                await page.evaluate("() => window.stop()")
            except Exception:  # noqa: BLE001
                pass
