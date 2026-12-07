"""远程人工验证演示：打开一个本地的「滑块验证」演示页，等人在控制中心的「远程处理」面板里拖过去。
不访问任何平台，用来自测远程处理的整条链路（节点截图上传 → 页面操作 → 节点重放 → 通过后继续）。"""
from pathlib import Path

META = {
    "name": "remote_demo",
    "title": "远程验证测试（测试用）",
    "version": "1.0.1",
    "capabilities": ["browser"],
    "slot": "browser",
    "params": {"timeout": {"label": "等待秒数", "default": 600, "desc": "多久没人处理就结束（运行会暂停）"}},
}


async def run(ctx, params):
    from playwright.async_api import async_playwright

    html = (Path(__file__).parent / "demo.html").read_text(encoding="utf-8")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=ctx.headless)
        page = await browser.new_page(viewport={"width": 1280, "height": 720})
        await page.set_content(html)

        async def done():
            return await page.locator("#captcha").count() == 0
        ctx.log("演示页已打开：到运行详情页的「远程处理」里把蓝色圆钮拖到最右边")
        await ctx.remote_verify(page, done, "演示：拖动滑块完成验证", timeout=int(params.get("timeout") or 300))
        ctx.log("演示验证已通过")
        ctx.set_output({"passed": True})
        await browser.close()
