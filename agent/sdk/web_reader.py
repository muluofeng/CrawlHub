"""web_read 动作：用 Playwright 在后台（无界面）打开链接、按 CSS 选择器取文字。

插件的 run 运行在 asyncio 事件循环里，Playwright 同步接口不能在其中直接调用，
所以浏览器放在一个专用线程里，所有操作都提交到这个线程执行；整个运行共用一个浏览器。
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from agent.sdk.browser import DEFAULT_UA

# 取元素文字：<br> 转换行、去掉标签，隐藏（折叠）的部分也保留；去掉「展开 / 收起」之类的控件
_TEXT_JS = """el => { const c = el.cloneNode(true);
  c.querySelectorAll('script, style, #flag_ctrl, .crl, button').forEach(x => x.remove());
  return c.innerHTML.replace(/<br\\s*\\/?>/gi, '\\n').replace(/<\\/(p|div|li|h[1-6])>/gi, '\\n')
    .replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .split('\\n').map(s => s.trim()).filter(Boolean).join('\\n'); }"""


# 取元素 HTML（参考 WechatSearchTools 的 extract_article）：保留排版和行内样式；懒加载图片的 data-src 换成真实地址；
# 去掉脚本和事件属性；iframe（视频、小程序等）换成提示文字。返回 {html, images}
_HTML_JS = """el => { const c = el.cloneNode(true);
  c.querySelectorAll('script, noscript').forEach(x => x.remove());
  const abs = s => { try { return new URL(s, location.href).href; } catch (e) { return s; } };
  c.querySelectorAll('img').forEach(i => {
    const s = i.getAttribute('data-src') || i.getAttribute('data-original') || i.getAttribute('src');
    if (s) i.setAttribute('src', abs(s));
    ['data-src', 'data-original', 'srcset', 'loading'].forEach(a => i.removeAttribute(a));
  });
  c.querySelectorAll('iframe').forEach(f => { const p = document.createElement('p');
    p.textContent = '［这里是视频 / 小程序等内容，请到原文查看］';
    p.setAttribute('style', 'color:#888;text-align:center;font-size:14px;padding:8px 0');
    f.replaceWith(p); });
  c.querySelectorAll('*').forEach(x => [...x.attributes].forEach(a => {
    if (/^on/i.test(a.name) || (a.name === 'href' && /^\\s*javascript:/i.test(a.value))) x.removeAttribute(a.name); }));
  const images = [...new Set([...c.querySelectorAll('img')].map(i => i.getAttribute('src') || '').filter(s => /^https?:/.test(s)))];
  return { html: c.innerHTML.trim(), images }; }"""


_SKIP_TYPES = {"image", "media", "font"}


class WebReader:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="web_read")
        self._pw = self._browser = self._page = None

    def _ensure(self):
        if self._page is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=self.headless)
            self._page = self._browser.new_page(user_agent=DEFAULT_UA)
            # 只取文字和 HTML，不用真的加载图片、视频、字体（图片地址照样能从 HTML 里拿到，要下载时另外下）：快很多
            self._page.route("**/*", lambda r: r.abort() if r.request.resource_type in _SKIP_TYPES else r.continue_())

    def _read(self, url: str, selector: str, frame: Optional[str], timeout: float) -> str:
        self._ensure()
        pg = self._page
        pg.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
        root = pg.frame_locator(frame) if frame else pg
        loc = root.locator(selector).first
        loc.wait_for(state="attached", timeout=int(timeout * 1000))
        deadline = time.time() + timeout
        text = ""
        while time.time() < deadline:           # 元素出现后内容常常还在异步加载
            text = loc.evaluate(_TEXT_JS) or ""
            if text.strip():
                break
            time.sleep(0.5)
        return text

    def read(self, url: str, selector: str, frame: Optional[str] = None, timeout: float = 15) -> str:
        return self.pool.submit(self._read, url, selector, frame, timeout).result(timeout=timeout * 2 + 30)

    def _page_vars(self, page_vars: Optional[dict]) -> dict:
        """{"变量": "CSS选择器@属性"}（不写 @属性 取文字）→ {"变量": 值}，取不到为空。如封面：meta[property='og:image']@content

        "var:名字" 取页面脚本里 var 名字 = "值" 的值（如微信公众号头像 var:round_head_img），多个候选用 | 分隔，取第一个有值的。
        """
        out = {}
        html = None
        for var, spec in (page_vars or {}).items():
            if str(spec).startswith("var:"):
                if html is None:
                    html = self._page.content()
                out[var] = ""
                for name in str(spec)[4:].split("|"):
                    m = re.search(r"\bvar\s+" + re.escape(name.strip()) + r"""\s*=\s*(?:htmlDecode\()?\s*["']([^"']*)["']""", html)
                    if m and m.group(1).strip():
                        out[var] = m.group(1).strip()
                        break
                continue
            sel, _, attr = str(spec).rpartition("@") if "@" in str(spec) else (str(spec), "", "")
            try:
                out[var] = self._page.evaluate(
                    "([s, a]) => { const e = document.querySelector(s); if (!e) return '';"
                    " return a ? (e.getAttribute(a) || '') : (e.innerText || e.textContent || ''); }", [sel, attr]) or ""
            except Exception:  # noqa: BLE001  选择器写错等：当成取不到
                out[var] = ""
        return out

    def _read_html(self, url: str, selector: str, frame: Optional[str], timeout: float, page_vars: Optional[dict] = None) -> dict:
        self._ensure()
        pg = self._page
        pg.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
        if "wappoc_appmsgcaptcha" in pg.url or "环境异常" in (pg.title() or ""):
            raise RuntimeError("页面要求验证（环境异常），请稍后再试或放慢采集")
        root = pg.frame_locator(frame) if frame else pg
        loc = root.locator(selector).first
        loc.wait_for(state="attached", timeout=int(timeout * 1000))
        deadline = time.time() + timeout
        out = {"html": "", "images": []}
        while time.time() < deadline:
            out = loc.evaluate(_HTML_JS) or out
            if out.get("html"):
                break
            time.sleep(0.5)
        try:
            out["text"] = loc.evaluate(_TEXT_JS) or ""      # 同一个元素的纯文字（正文），省得再从界面读一遍
        except Exception:  # noqa: BLE001
            out["text"] = ""
        out["vars"] = self._page_vars(page_vars)
        return out

    def read_html(self, url: str, selector: str, frame: Optional[str] = None, timeout: float = 15,
                  page_vars: Optional[dict] = None) -> dict:
        """取元素的 HTML（清洗过）、纯文字和其中图片的地址：{"html", "text", "images": [url, ...], "vars": {page_vars 取到的值}}"""
        return self.pool.submit(self._read_html, url, selector, frame, timeout, page_vars).result(timeout=timeout * 2 + 30)

    def close(self):
        def _close():
            for obj in (self._browser, self._pw):
                try:
                    if obj is not None:
                        obj.close() if obj is self._browser else obj.stop()
                except Exception:  # noqa: BLE001
                    pass
        if self._pw is not None:
            self.pool.submit(_close).result(timeout=30)
        self.pool.shutdown(wait=False)
