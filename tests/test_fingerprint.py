"""浏览器标识跟节点系统对齐的测试（不联网、不开浏览器）。

运行：.venv/bin/python tests/test_fingerprint.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
from agent.sdk import fingerprint as fp  # noqa: E402
from agent.plugins.douyin_search.client import DouYinClient  # noqa: E402
from agent.plugins.xhs_search.client import default_headers  # noqa: E402


def test_user_agent():
    assert fp.user_agent(156, "linux") == ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                           "Chrome/156.0.0.0 Safari/537.36")
    assert "Macintosh" in fp.user_agent(140, "darwin") and "Windows NT 10.0" in fp.user_agent(140, "win32")
    assert fp.user_agent(plat="linux").count("Chrome/128.0.0.0") == 1          # 读不到版本用 128
    assert fp.major_of(fp.user_agent(156)) == 156 and fp.major_of("乱写") == fp.FALLBACK_MAJOR
    # arm 机器上 Chromium 的 UA 和 navigator.platform 也都是 x86_64（Debian arm64 容器实测）
    assert fp.os_profile("linux")["nav"] == "Linux x86_64"
    assert fp.os_profile("darwin")["nav"] == "MacIntel"


def test_client_hints():
    h = fp.client_hints(fp.user_agent(156, "linux"))
    assert h["sec-ch-ua-platform"] == '"Linux"' and 'v="156"' in h["sec-ch-ua"], h
    assert fp.client_hints(fp.user_agent(140, "darwin"))["sec-ch-ua-platform"] == '"macOS"'
    # 小红书请求头跟着 UA 走，不再写死 macOS / 128
    xh = default_headers("a=1", fp.user_agent(150, "linux"))
    assert xh["sec-ch-ua-platform"] == '"Linux"' and 'v="150"' in xh["sec-ch-ua"] and xh["Cookie"] == "a=1"


def test_douyin_params():
    class Page:
        async def evaluate(self, js):
            return {"xmst": "tok"}
    c = DouYinClient(headers={"User-Agent": fp.user_agent(150, "linux")}, page=Page(), cookie_dict={})
    p = asyncio.run(c._common_params())
    assert p["os_name"] == "Linux" and p["browser_version"] == "150.0.0.0" and p["browser_platform"] == "Linux x86_64"
    c = DouYinClient(headers={"User-Agent": fp.user_agent(140, "darwin")}, page=Page(), cookie_dict={})
    p = asyncio.run(c._common_params())
    assert (p["os_name"], p["browser_platform"], p["os_version"]) == ("Mac OS", "MacIntel", "10.15.7")


def test_chromium_major_cache():
    d = Path(tempfile.mkdtemp())
    exe = d / "chrome"
    exe.write_text("#!/bin/sh\necho 'Google Chrome for Testing 156.0.8078.4'\n")
    exe.chmod(0o755)
    assert fp.chromium_major(str(exe), d) == 156
    exe.write_text("#!/bin/sh\necho 'Chromium 999.0.0.0'\n")                    # 第二次读缓存，不再执行
    assert fp.chromium_major(str(exe), d) == 156
    assert fp.chromium_major(str(d / "不存在"), d) == fp.FALLBACK_MAJOR
    assert fp.chromium_major("", d) == fp.FALLBACK_MAJOR


def test_linux_checks():
    old = browser.IS_LINUX, dict(os.environ)
    try:
        browser.IS_LINUX = True
        for k in ("DISPLAY", "WAYLAND_DISPLAY"):
            os.environ.pop(k, None)
        assert not browser.has_display()
        os.environ["DISPLAY"] = ":99"
        assert browser.has_display()
        browser.IS_LINUX = False
        os.environ.pop("DISPLAY")
        assert browser.has_display()                                            # Mac / Windows 总是有
    finally:
        browser.IS_LINUX = old[0]
        os.environ.clear()
        os.environ.update(old[1])


if __name__ == "__main__":
    test_user_agent()
    test_client_hints()
    test_douyin_params()
    test_chromium_major_cache()
    test_linux_checks()
    print("全部通过")
