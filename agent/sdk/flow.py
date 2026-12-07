"""桌面模板执行引擎：把模板里的步骤逐条翻译成控件查询与键鼠事件。

macOS（mac_ax_flow，AX）和 Windows（win_uia_flow，UI Automation）共用这一个引擎，
系统相关的操作都通过桌面后端完成（agent/sdk/desktop.py）。
模板结构与校验见 server/recipes.py（控制中心保存时已校验，这里按快照执行）。
"""
import hashlib
import os
import random
import re
import time
from typing import Any, Optional

from agent.sdk import ax_select
from agent.sdk.ax_select import COND_KEYS  # noqa: F401  兼容旧引用

VAR_RE = re.compile(r"\{\{\s*([\w.]+(?:\s*\|\s*\w+(?::[^|{}]+)?)*)\s*\}\}")
# 变量过滤器：{{path|basename}}、{{keyword|trim}}、{{item.text|before:公众号|trim}}
FILTERS = {
    "basename": lambda v: os.path.basename(str(v)),
    "dirname": lambda v: os.path.dirname(str(v)),
    "stem": lambda v: os.path.splitext(os.path.basename(str(v)))[0],
    "trim": lambda v: str(v).strip(),
    "lower": lambda v: str(v).lower(),
    "upper": lambda v: str(v).upper(),
    "keep": lambda v, arg: _keep_params(str(v), arg),   # {{x|keep:id}}：链接只保留指定参数
    "url": lambda v: (re.search(r"https?://[^\s，。、“”\"'<>]+", str(v)) or [""])[0],   # 取文字里第一个链接
    # 按分隔文字截取：{{x|before:公众号}} 取第一个「公众号」之前；{{x|after:账号描述:}} 取之后（没有该文字时为空）
    "before": lambda v, arg: str(v).split(arg, 1)[0],
    "after": lambda v, arg: str(v).split(arg, 1)[1] if arg in str(v) else "",
    # 正则截取：{{x|re:^(\S+)}} 取第 1 个分组（没有分组取整个匹配，不匹配为空）；正则里不能出现 | { }
    "re": lambda v, arg: _re_pick(str(v), arg),
    # 日期文字 → 秒级时间戳（本机时区）：「2026年11月11日 21:42」「2026-11-11 21:42:05」；认不出为空
    "ts": lambda v: _to_ts(str(v)),
    # 数字文字 → 整数（如网页里的时间戳 "1794454470"）；不是数字为空
    "int": lambda v: int(float(str(v).strip())) if re.fullmatch(r"-?\d+(\.\d+)?", str(v).strip()) else "",
}

_DATE_RE = re.compile(r"(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?(?:\s*(\d{1,2}):(\d{2})(?::(\d{2}))?)?")


def _to_ts(text: str):
    import datetime as _dt

    m = _DATE_RE.search(text or "")
    if not m:
        return ""
    y, mo, d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    try:
        return int(_dt.datetime(y, mo, d, h, mi, s).timestamp())
    except ValueError:
        return ""


def _re_pick(text: str, pattern: str) -> str:
    try:
        m = re.search(pattern, text, re.S)
    except re.error as e:
        raise ValueError(f"过滤器 re 的正则写错了：{pattern}（{e}）")
    if not m:
        return ""
    return (m.group(1) if m.groups() else m.group(0)) or ""


class StepError(Exception):
    """某一步执行失败；where 形如「第 3 步 click」。"""

    def __init__(self, where: str, message: str, scope=None):
        super().__init__(f"{where}：{message}")
        self.where, self.message, self.scope = where, message, scope


# 选择器匹配逻辑在 agent/sdk/ax_select.py（与控件探查 ax_probe 共用）


def _keep_params(url: str, arg: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    keep = {x for x in arg.split(",") if x}
    parts = urlsplit(url)
    q = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in keep])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, q, parts.fragment))


class Cancelled(Exception):
    """用户在网页上取消了运行。"""


class Flow:
    def __init__(self, ctx, recipe: dict, vars_: dict, app, recipe_name: str, backend=None):
        """app：后端的应用对象（MacApp / WinApp）；backend 不传时用 macOS 后端。"""
        if backend is None:
            from agent.sdk.desktop_mac import MacBackend

            backend = MacBackend()
        self.ctx = ctx
        self.b = backend
        self.recipe = recipe
        self.vars = dict(vars_)
        self.app = app
        self.bundle_id = app.id                 # Mac 是 Bundle ID，Windows 是进程名
        self.platform = recipe.get("platform") or ("win_uia" if backend.system == "windows" else "mac_ax")
        self.recipe_name = recipe_name
        self.saved = 0
        self.skipped = 0
        self.incomplete: list[str] = []    # 没采完的原因（达到上限、有跳过……）：有任何一条就不判断删除
        self.last_window = None        # 最近一次匹配到元素所在的窗口，用于失败截图
        self.item_stack: list[dict] = []
        self.web = None                      # web_read 用的浏览器，首次使用时启动
        self._reading = None                 # read 保存时正在处理的 (元素, 文字, 已取到的字段)，供 {{read.text}} / {{save.xxx}} 使用
        self.download_media = False          # 任务参数「下载图片」：按 save.media 把封面 / 正文图片下载到控制中心
        self.clip_mark = self.b.clipboard()[0]   # 剪贴板变更计数：{{clipboard}} 只接受这之后的新内容

    # ---------------- 变量替换 ----------------
    def _lookup(self, expr: str) -> Any:
        name, *filters = [x.strip() for x in expr.split("|")]
        v = self._lookup_raw(name)
        for f in filters:
            fname, _, arg = f.partition(":")
            if fname not in FILTERS:
                raise ValueError(f"不支持的变量过滤器 {fname}（可用：{', '.join(FILTERS)}）")
            v = FILTERS[fname](v, arg) if arg else FILTERS[fname](v)
        return v

    def _lookup_raw(self, name: str) -> Any:
        if name == "clipboard":
            # 点了「复制」后应用写剪贴板可能慢一拍：没有新内容时最多等 2 秒
            deadline = time.time() + 2.0
            count, text = self.b.clipboard()
            while count == self.clip_mark and time.time() < deadline:
                time.sleep(0.2)
                count, text = self.b.clipboard()
            if count == self.clip_mark:
                raise ValueError("剪贴板没有新内容（复制没有成功？）")
            return text
        if name == "window.title":
            return self.b.window_title(self.last_window or self.front_window())
        if name.startswith("read.") and self._reading is not None:
            # read 的 save 里：{{read.text}} 是这次读到的文字，{{read.title}} 等是被读元素的属性
            el, text = self._reading[:2]
            field = name[5:]
            return text if field == "text" else self.b.item_attr(el, field)
        if name.startswith("save.") and self._reading is not None:
            # read 的 save.fields 里：{{save.xxx}} 引用这条结果已经取到的字段（extract 的、前面 fields 的）
            return self._reading[2].get(name[5:], "")
        if name.startswith("item.") and self.item_stack:
            cur = self.item_stack[-1]
            field = name[5:]
            if field == "index":
                return cur["index"]
            if field == "text":
                return self.b.text_of(cur["el"])
            return self.b.item_attr(cur["el"], field)
        return self.vars.get(name, "")

    def render(self, v: Any) -> Any:
        if isinstance(v, str):
            m = VAR_RE.fullmatch(v.strip())
            if m:  # 整个字符串就是一个变量时保留原类型（如数字）
                return self._lookup(m.group(1))
            return VAR_RE.sub(lambda mm: str(self._lookup(mm.group(1))), v)
        if isinstance(v, dict):
            return {k: self.render(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.render(x) for x in v]
        return v

    # ---------------- 元素查找 ----------------
    def windows(self, title_contains: Optional[str] = None) -> list:
        return self.b.windows(self.app, title_contains)

    def front_window(self):
        return self.b.front_window(self.app)

    def _texts(self, el) -> list[str]:
        return self.b.texts(el)

    def _match(self, el, sel: dict) -> bool:
        return ax_select.match(el, sel, self.b)

    def find_all(self, sel: dict, scopes: Optional[list] = None) -> list:
        """按选择器找出所有匹配元素（文档顺序）。within 先定位父元素再在其下查找。"""
        sel = self.render(sel)
        wins: set = set()                        # 只有从应用窗口开始找时，才记为「结果所在窗口」
        if scopes is None:
            scopes = self.windows(sel.get("window"))
            wins = {id(w) for w in scopes}
        item_el = self.item_stack[-1]["el"] if self.item_stack else None

        def on_hit(scope):
            if id(scope) in wins:
                self.last_window = scope   # 记住结果所在窗口：用于 {{window.title}} 和失败截图
        return ax_select.find_all(sel, scopes, item_el=item_el, on_hit=on_hit, b=self.b)

    def find(self, sel: dict):
        return ax_select.pick(self.find_all(sel), sel)

    def resolve(self, target, where: str):
        if target == "$item":
            if not self.item_stack:
                raise StepError(where, "$item 只能在 for_each 的子步骤中使用")
            return self.item_stack[-1]["el"]
        el = self.find(target)
        if el is None:
            raise StepError(where, f"找不到元素 {self.sel_text(target)}")
        return el

    @staticmethod
    def sel_text(sel) -> str:
        if not isinstance(sel, dict):
            return str(sel)
        return " ".join(f"{k}={v}" for k, v in sel.items() if v not in (None, "", 0, 40) and k != "within") + \
            (f" (within {Flow.sel_text(sel['within'])})" if isinstance(sel.get("within"), dict) else
             " (within $item)" if sel.get("within") else "")

    # ---------------- 执行 ----------------
    def close_menus(self) -> bool:
        """关闭所有打开的菜单并确认已关闭；返回是否已全部关闭。"""
        return self.b.close_menus(self.app)

    def frontmost(self) -> bool:
        return self.b.is_frontmost(self.app)

    def activate(self, window: Optional[str] = None, where: str = "activate"):
        """把应用切到前台（可指定窗口：标题包含这段文字）。"""
        target = None
        if window:
            ws = self.windows(self.render(window))
            if not ws:
                raise StepError(where, f"没有标题包含「{self.render(window)}」的窗口")
            target = ws[0]
            self.last_window = target
        self.b.activate(self.app, target)

    def ensure_front(self, where: str):
        """键盘输入前必须确认目标应用在前台，否则按键会打进别的应用。"""
        if not self.frontmost():
            self.activate(where=where)
        if not self.frontmost():
            # 系统不允许后台进程在用户正操作别的应用时抢焦点：提示后等一会儿，人工点一下目标窗口即可继续
            self.ctx.log(f"{self.bundle_id} 不在前台：请点一下该应用窗口，并在运行期间不要操作这台电脑（最多等 15 秒）", "WARN")
            deadline = time.time() + 15
            while time.time() < deadline and not self.frontmost():
                time.sleep(0.5)
        if not self.frontmost():
            raise StepError(where, "无法把应用切到前台（有人正在使用其他应用？），为避免按键打进别的应用已停止")

    def run_steps(self, steps: list[dict], prefix: str = ""):
        for i, step in enumerate(steps, 1):
            where = f"{prefix}第 {i} 步 {step['do']}" if not prefix else f"{prefix}{i} {step['do']}"
            if self.ctx.is_cancelled():
                raise Cancelled()
            note = f"（{step['note']}）" if step.get("note") else ""
            if step.get("delay_before") is not None:
                self.pause(step["delay_before"], "执行前等待")
            self.ctx.log(f"▶ {where}{note}")
            try:
                try:
                    self.run_step(step, where)
                except ValueError as e:
                    raise StepError(where, str(e))
            except StepError as e:
                if step.get("optional"):
                    self.ctx.log(f"可选步骤失败，继续：{e}", "WARN")
                else:
                    raise
            # 步骤间隔：这一步单独设置的 delay_after 优先，否则用模板的 step_delay（默认 0.3～1 秒随机）
            if step.get("delay_after") is not None:
                self.pause(step["delay_after"], "执行后等待")
            else:
                self.pause(self.recipe.get("step_delay", [0.3, 1.0]), None)

    def pause(self, spec, label: Optional[str]):
        """按「固定秒数 / [最小, 最大] 随机」等待；超过 1 秒的等待写日志，长等待期间也能响应取消。"""
        sec = random.uniform(float(spec[0]), float(spec[1])) if isinstance(spec, list) else float(spec or 0)
        if sec <= 0:
            return
        if label or sec >= 1:
            self.ctx.log(f"  {label or '步骤间隔'} {sec:.1f} 秒")
        end = time.time() + sec
        while True:
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(left, 5))
            if left > 5 and self.ctx.is_cancelled():
                raise Cancelled()

    def run_step(self, s: dict, where: str):
        do = s["do"]
        if do == "activate":
            self.activate(s.get("window"), where)
            time.sleep(0.3)
        elif do == "open":
            arg = self.render(s.get("path") or s.get("url"))
            self.b.open_target(self.app, str(arg))
            time.sleep(1.0)
        elif do == "web_read":
            self.web_read(s, where)
        elif do == "menu":
            try:
                self.b.press_menu(self.app, str(self.render(s["menu"])))
            except ValueError as e:
                raise StepError(where, str(e))
            time.sleep(0.8)
        elif do == "key":
            self.ensure_front(where)
            try:
                self.b.key_combo(self.render(s["keys"]))
            except ValueError as e:
                raise StepError(where, str(e))
        elif do == "type" and s.get("method") == "set":
            el = self.resolve(s["target"], where)
            text = str(self.render(s["text"]))
            if not self.b.set_value(el, text):
                raise StepError(where, "该输入框不支持直接赋值（值不可写），请改用 method=keys")
            if s.get("confirm"):
                if self.b.confirm_needs_front:
                    self.ensure_front(where)
                self.b.confirm(el)
        elif do == "type":
            if s.get("target"):
                el = self.resolve(s["target"], where)
                self.ensure_front(where)
                if not self.b.focus(el):
                    try:
                        self.b.click_at(el)
                    except ValueError as e:
                        raise StepError(where, str(e))
                time.sleep(0.2)
            self.ensure_front(where)
            self.b.type_text(str(self.render(s["text"])))
        elif do == "click":
            el = self.resolve(s["target"], where)
            if s.get("button") == "right":
                self.ensure_front(where)
                # 安全：菜单还开着时再按右键，松开鼠标会直接选中鼠标下的菜单项（可能是「删除」）
                if not self.close_menus():
                    raise StepError(where, "有菜单没能关闭，为避免误点菜单项已停止")
                try:
                    self.b.right_click(el)
                except ValueError as e:
                    raise StepError(where, str(e))
            elif not self.b.press(el) and not self.b.select(el):
                self.ensure_front(where)
                try:
                    self.b.click_at(el)
                except ValueError as e:
                    raise StepError(where, f"控件不支持直接点击且{e}")
        elif do == "wait":
            sec = s["seconds"]
            time.sleep(random.uniform(*sec[:2]) if isinstance(sec, list) else float(sec))
        elif do == "wait_for":
            if self.wait_for(s["target"], float(s.get("timeout") or 10)) is None:
                raise StepError(where, f"等待 {s.get('timeout') or 10}s 仍未出现 {self.sel_text(s['target'])}")
        elif do == "scroll":
            el = self.resolve(s["target"], where) if s.get("target") else self.front_window()
            if el is None:
                raise StepError(where, "没有可滚动的窗口")
            self.ensure_front(where)
            try:
                self.b.scroll(el, s.get("direction") or "down", int(s.get("times") or 3))
            except ValueError as e:
                raise StepError(where, str(e))
        elif do == "read":
            self.read(s, where)
        elif do == "for_each":
            self.for_each(s, where)
        elif do == "if_exists":
            hit = self.wait_for(s["target"], 2.0) is not None
            branch = s.get("steps") if hit else (s.get("else") or s.get("else_"))
            self.ctx.log(f"  条件{'成立' if hit else '不成立'}")
            if branch:
                self.run_steps(branch, prefix=f"{where} → 子步骤 ")
        elif do == "human":
            self.human(s, where)
        elif do == "screenshot":
            self.snapshot(kind="screenshot", name=self.render(s.get("note") or "screenshot"))
        else:
            raise StepError(where, f"不支持的动作 {do}")

    def web_read(self, s: dict, where: str):
        """浏览器打开链接取文字（html=true 取清洗过的 HTML），存进变量（先清空，避免失败时沿用上一项的值）。

        链接来自 url（可用变量），或 url_from：界面上某个元素的文字里的第一个链接（如微信文章页 Document 的值）。
        images_var：html 模式下，正文里图片的地址（逗号分隔）存进这个变量；text_var：html 模式下同一元素的纯文字。
        浏览器默认无界面：桌面模板运行时弹出浏览器窗口会挡住要操作的应用；show_browser=true 时按节点设置。
        """
        name = s["var"]
        self.vars[name] = ""
        for v in (s.get("images_var"), s.get("text_var")):
            if v:
                self.vars[v] = ""
        for v in (s.get("page_vars") or {}):
            self.vars[v] = ""
        if s.get("url_from"):
            el = self.resolve(s["url_from"], where)
            url = FILTERS["url"](self.b.text_of(el))
        else:
            url = str(self.render(s["url"])).strip()
        if not url.startswith(("http://", "https://")):
            raise StepError(where, f"不是有效的链接：{url[:80] or '(空)'}")
        if self.web is None:
            from agent.sdk.web_reader import WebReader

            headless = bool(getattr(self.ctx, "headless", True)) if s.get("show_browser") else True
            self.web = WebReader(headless=headless)
            self.ctx.log("  启动后台浏览器")
        timeout = float(s.get("timeout") or 15)
        selector, frame = str(self.render(s["selector"])), self.render(s.get("frame")) or None
        short = url if len(url) <= 80 else url[:80] + "…"
        plain = ""
        for attempt in (1, 2):   # 打开失败重试一次：第一次常常是浏览器刚启动、页面加载慢
            try:
                if s.get("html"):
                    got = self.web.read_html(url, selector, frame, timeout, s.get("page_vars") or None)
                    text, images, plain = got.get("html") or "", got.get("images") or [], got.get("text") or ""
                    for v, val in (got.get("vars") or {}).items():
                        self.vars[v] = str(val or "").strip()
                else:
                    text, images = self.web.read(url, selector, frame, timeout), []
                break
            except Exception as e:  # noqa: BLE001  Playwright 超时等
                msg = str(e).splitlines()[0][:120] if str(e) else type(e).__name__
                if attempt == 2 or "要求验证" in msg:
                    raise StepError(where, f"打开 {short} 读取 {selector} 失败：{msg}")
                self.ctx.log(f"  打开网页失败，重试一次：{msg}", "WARN")
                time.sleep(2)
        if not text.strip():
            raise StepError(where, f"{short} 里 {selector} 没有内容")
        self.vars[name] = text
        if s.get("images_var"):
            self.vars[s["images_var"]] = ",".join(images)
        if s.get("text_var"):
            self.vars[s["text_var"]] = plain
        what = f"HTML {len(text)} 字符、图片 {len(images)} 张" if s.get("html") else f"{len(text.splitlines())} 行、{len(text)} 字"
        self.ctx.log(f"  网页读取 {what} → {{{{{name}}}}}")

    def close(self):
        if self.web is not None:
            try:
                self.web.close()
            except Exception:  # noqa: BLE001
                pass
            self.web = None

    def wait_for(self, target, timeout: float):
        deadline = time.time() + timeout
        while True:
            el = self.find(target) if target != "$item" else (self.item_stack[-1]["el"] if self.item_stack else None)
            if el is not None or time.time() >= deadline:
                return el
            time.sleep(0.5)

    def _read_texts(self, s: dict, where: str) -> list:
        if s["target"] == "$item":
            els = [self.resolve("$item", where)]
        else:
            els = self.find_all(s["target"])
            if not s.get("all"):
                idx = int(s["target"].get("index", 0) or 0)
                els = els[idx:idx + 1] if idx >= 0 else els[idx:][:1]
        # U+FFFC 是图片等附件的占位符，去掉后只剩空白就当没有文字
        depth = int(s.get("depth") or 8)
        texts = [(el, (self.b.deep_text(el, max_depth=depth) if s.get("deep") else self.b.text_of(el)).replace("\ufffc", ""))
                 for el in els]
        return [(el, t) for el, t in texts if t.strip()]

    def read(self, s: dict, where: str):
        # 应用可能还在渲染（如 VSCode 刚加载文件、刚改设置）：读到空时重试一会儿
        # 默认重试 3 秒，循环里 1.5 秒；步骤里写了 timeout 就按 timeout
        wait = float(s["timeout"]) if s.get("timeout") is not None else (1.5 if self.item_stack else 3.0)
        deadline = time.time() + wait
        texts = self._read_texts(s, where)
        while not texts and time.time() < deadline:
            time.sleep(0.5)
            texts = self._read_texts(s, where)
        if not texts:
            if self.item_stack:   # 循环中某一条没有文字（如纯图片备忘录）只跳过，不让整个运行失败
                self.ctx.log(f"  第 {self.item_stack[-1]['index']} 个元素没有文字，跳过", "WARN")
                return
            raise StepError(where, f"没有读到文字 {self.sel_text(s['target'])}")
        save = s.get("save") or {}
        win_title = self.b.window_title(self.last_window or self.front_window())
        items = []
        for el, text in texts:
            self._reading = (el, text, {})
            try:
                items.append(self._read_item(s, save, el, text, win_title))
            finally:
                self._reading = None
        self.saved += self.ctx.save_items(items)
        self.clip_mark = self.b.clipboard()[0]   # 下一次 {{clipboard}} 必须是新复制的内容
        self.ctx.log(f"  读取 {len(items)} 段文字，共 {sum(len(t) for _, t in texts)} 字，已保存")

    def _read_item(self, s: dict, save: dict, el, text: str, win_title: str) -> dict:
        """一个被读元素 → 一条结果；save 里的模板可以用 {{read.text}} / {{read.title}} 引用这个元素。"""
        key_src = self.render(save["key"]) if save.get("key") else f"{win_title}|{hashlib.sha1(text.encode()).hexdigest()}"
        key = f"{self.recipe_name}:{key_src}"
        if len(key) > 180:
            key = f"{self.recipe_name}:{hashlib.sha1(key.encode()).hexdigest()}"
        data = {"bundle_id": self.bundle_id, "recipe": self.recipe_name, "window": win_title,
                "role": self.b.role(el), "text": text}
        self._reading = (el, text, data)           # fields 里的 {{save.xxx}} 读这份 data
        for k, sub in (save.get("extract") or {}).items():
            found = self.find_all(sub, scopes=[el])
            data[k] = self.b.deep_text(found[0], max_depth=int(s.get("depth") or 8)) if found else ""
        for k, tpl in (save.get("fields") or {}).items():
            data[k] = self.render(tpl)
        if self.download_media and save.get("media"):
            self._download_media(save["media"], data, key_src)
        keyword =self.render(save["keyword"]) if save.get("keyword") else (self.vars.get("keyword") or self.bundle_id)
        return {"platform": self.platform, "item_type": save.get("item_type") or "ax_text",
                "item_key": key, "keyword": str(keyword)[:128], "data": data,
                "volatile": ["window", *(save.get("ignore_fields") or [])]}

    def _download_media(self, media: dict, data: dict, key_src: str):
        """按 save.media 下载图片到控制中心（ctx.save_media），结果写进 cover_local / images_local，
        原文 HTML 里的图片地址换成本地副本。media：{cover, avatar, images, html: 字段名；referer}。
        存放目录：folder（模板，可用 / 分级，如 {{save.biz}}/{{save.mid}}_{{save.idx}}），没写时用 id 字段，再没有用去重键；
        avatar（作者 / 公众号头像）写了 avatar_folder（如 {{save.biz}}）时按账号只存一份，下载后写进 avatar_local。
        单张失败只记告警（save_media 内部处理），不影响这条结果保存。"""
        cover = str(data.get(media.get("cover") or "") or "").strip()
        avatar = str(data.get(media.get("avatar") or "") or "").strip()
        imgs = [u for u in str(data.get(media.get("images") or "") or "").split(",") if u.strip()]
        if not cover and not imgs and not avatar:
            return
        referer = str(self.render(media.get("referer") or ""))
        folder = str(self.render(media["folder"])).strip("/ ") if media.get("folder") else ""
        folder = folder or str(data.get(media.get("id") or "") or "") or key_src
        avatar_folder = str(self.render(media["avatar_folder"])).strip("/ ") if media.get("avatar_folder") else ""
        files = ([("cover", cover)] if cover else []) + \
            ([("avatar", avatar)] if avatar and not avatar_folder else []) + \
            [(f"img_{i + 1:02d}", u) for i, u in enumerate(imgs)]
        local = self.ctx.save_media(self.platform, folder, files, referer, "") if files else {}
        if avatar and avatar_folder:        # 头像按账号存一份（如 wechat/<biz>/avatar），不跟着每篇文章重复存
            local.update(self.ctx.save_media(self.platform, avatar_folder, [("avatar", avatar)], referer, ""))
            files.append(("avatar", avatar))
        if cover:
            data["cover_local"] = local.get("cover", "")
        if avatar:
            data["avatar_local"] = local.get("avatar", "")
        data["images_local"] = ",".join(local[n] for n, _ in files if n.startswith("img_") and n in local)
        hf = media.get("html")
        if hf and data.get(hf):
            html = str(data[hf])
            for n, u in files:
                if n in local and n.startswith("img_"):
                    # innerHTML 里属性值的 & 写成 &amp;，两种写法都换
                    html = html.replace(u.replace("&", "&amp;"), local[n]).replace(u, local[n])
            data[hf] = html
        self.ctx.log(f"  下载图片 {len(local)}/{len(files)} 张到控制中心")

    def for_each(self, s: dict, where: str):
        limit = self.render(s.get("limit")) if s.get("limit") is not None else None
        limit = int(limit) if limit not in (None, "", 0, "0") else None   # 0 / 留空 = 不限
        if s.get("scroll_more"):
            return self.for_each_scrolling(s, where, limit)
        total = len(self.find_all(s["target"]))
        if total == 0:
            raise StepError(where, f"没有匹配的元素 {self.sel_text(s['target'])}")
        n = min(total, limit) if limit else total
        self.ctx.log(f"  匹配到 {total} 个元素，处理 {n} 个")
        if n < total:
            self.incomplete.append(f"{where}：只处理了前 {n} 个（共 {total} 个）")
        for i in range(n):
            # 每轮重新查找：前一轮的点击可能让界面重建，旧元素引用失效
            els = self.find_all(s["target"])
            if i >= len(els):
                self.ctx.log(f"  第 {i + 1} 个元素已不存在，提前结束", "WARN")
                self.incomplete.append(f"{where}：第 {i + 1} 个元素已不存在，提前结束")
                break
            self._run_item(s, where, els[i], i + 1)

    def _sig(self, el, s: dict) -> str:
        """元素的身份：dedupe_by 指定的子元素文字，默认整行文字。"""
        if s.get("dedupe_by"):
            found = self.find_all(s["dedupe_by"], scopes=[el])
            return self.b.deep_text(found[0]) if found else ""
        return self.b.deep_text(el, max_depth=6)

    def _run_item(self, s: dict, where: str, el, index: int, refind=None):
        """执行 for_each 的一项：失败按 retry 重试（重试前用 refind 重新定位元素），仍失败时 skip_failed=true 则跳过。"""
        tries = int(s.get("retry") or 0) + 1
        for attempt in range(1, tries + 1):
            if attempt > 1 and refind is not None:
                el = refind() or el
            self.item_stack.append({"el": el, "index": index})
            try:
                self.run_steps(s["steps"], prefix=f"{where} #{index} → 子步骤 ")
                return
            except StepError as e:
                if attempt < tries:
                    self.ctx.log(f"  第 {index} 项失败，重试（{attempt}/{tries - 1}）：{e.message}", "WARN")
                    if not self.close_menus():
                        raise StepError(where, f"第 {index} 项：有菜单没能关闭，为避免误点菜单项已停止")
                    self.pause(s.get("retry_delay") if s.get("retry_delay") is not None else 1.5, "重试前等待")
                elif s.get("skip_failed"):
                    self.ctx.log(f"  第 {index} 项重试后仍失败，跳过：{e}", "WARN")
                    self.skipped += 1
                    self.incomplete.append(f"{where}：第 {index} 项失败被跳过")
                    return
                else:
                    raise
            finally:
                self.item_stack.pop()

    def for_each_scrolling(self, s: dict, where: str, limit: Optional[int]):
        """虚拟列表：只处理当前渲染出来、还没处理过的元素；处理完滚动 scroll_more 元素加载更多，直到没有新元素。"""
        seen: set[str] = set()
        done, scrolls, idle = 0, 0, 0
        max_scrolls = int(s.get("max_scrolls") or 200)
        while True:
            # 每次只取「第一个还没处理过」的元素就处理：虚拟列表会在处理过程中重新渲染，
            # 提前收集的元素引用会失效，所以每处理一个都重新查一遍
            progressed = False
            while True:
                nxt = None
                for el in self.find_all(s["target"]):
                    sig = self._sig(el, s)
                    if sig and sig not in seen:
                        nxt = (sig, el)
                        break
                if nxt is None:
                    break
                seen.add(nxt[0])
                done += 1
                progressed = True
                sig0 = nxt[0]
                self._run_item(s, where, nxt[1], done,
                               refind=lambda: next((e for e in self.find_all(s["target"]) if self._sig(e, s) == sig0), None))
                if limit and done >= limit:
                    self.ctx.log(f"  已处理 {done} 个，达到上限")
                    self.incomplete.append(f"{where}：达到条数上限 {limit}，后面的没看")
                    return
            idle = 0 if progressed else idle + 1
            if idle >= 2:           # 连续两次滚动都没有新元素：到底了
                break
            if scrolls >= max_scrolls:
                self.ctx.log(f"  已滚动 {scrolls} 次，达到 max_scrolls 上限", "WARN")
                self.incomplete.append(f"{where}：滚动 {scrolls} 次达到 max_scrolls 上限，可能没到底")
                break
            box = self.find(s["scroll_more"])
            if box is None:
                raise StepError(where, f"找不到要滚动的元素 {self.sel_text(s['scroll_more'])}")
            self.ensure_front(where)
            try:
                self.b.scroll(box, "down", int(s.get("times") or 3))
            except ValueError as e:
                raise StepError(where, str(e))
            scrolls += 1
            time.sleep(1.0)        # 等虚拟列表渲染新行
        if done == 0:
            raise StepError(where, f"没有匹配的元素 {self.sel_text(s['target'])}")
        self.ctx.log(f"  共处理 {done} 个元素（滚动 {scrolls} 次）")

    def human(self, s: dict, where: str):
        self.snapshot(kind="screenshot", name="human")
        self.ctx.wait_human(str(self.render(s["message"])))
        if s.get("target"):
            timeout = max(float(s.get("timeout") or 300), 30)
            el = self.wait_for(s["target"], timeout)
            if el is None:
                raise StepError(where, f"人工处理超时（{int(timeout)}s）")
        else:
            time.sleep(float(s["seconds"]) if isinstance(s.get("seconds"), (int, float)) else 60)
        self.ctx.human_done()

    def snapshot(self, kind: str = "screenshot", name: str = "screenshot"):
        png = self.b.screenshot(self.front_window())
        if png:
            self.ctx.upload_artifact(kind, png, f"{name}.png")

    def dump(self, scope=None, max_depth: int = 40) -> str:
        scopes = [scope] if scope is not None else self.windows()
        lines = []
        for w in scopes:
            for _, d, el in self.b.walk(w, max_depth):
                lines.append("  " * d + self.b.describe_full(el))
        return "\n".join(lines)


def run_recipe(ctx, params: dict, recipe: dict, name: str, app, backend):
    """执行模板（mac_ax_flow / win_uia_flow 共用）：跑步骤、失败时留现场、还原剪贴板、判断是否完整采完。"""
    import json

    from agent.sdk.context import AttemptInvalid

    # 用到剪贴板的模板：先保存你当前的剪贴板文字，结束后（无论成败）还原
    uses_clip = "{{clipboard" in json.dumps(recipe, ensure_ascii=False).replace(" ", "")
    saved_clip = backend.clipboard()[1] if uses_clip else None

    flow = Flow(ctx, recipe, params.get("vars") or {}, app, name, backend)
    flow.download_media = params.get("download_media") in (True, "true", 1, "1")
    try:
        flow.run_steps(recipe.get("steps") or [])
    except Cancelled:
        ctx.finish("cancelled", None, "用户取消")
        raise AttemptInvalid("cancelled")
    except StepError as e:
        # 失败现场：窗口截图 + 控件树，方便对照修改模板
        try:
            flow.snapshot(kind="screenshot", name="failed")
            ctx.upload_artifact("file", flow.dump(flow.last_window or flow.front_window()).encode("utf-8"),
                                f"{name}_failed_{'uia' if backend.system == 'windows' else 'ax'}_tree.txt")
        except Exception as ex:  # noqa: BLE001
            ctx.log(f"保存失败现场出错：{ex}", "WARN")
        ctx.fail("unsupported", str(e))
    finally:
        try:
            flow.close_menus()
        except Exception:  # noqa: BLE001
            pass
        flow.close()   # 关闭 web_read 启动的浏览器
        if uses_clip:
            backend.set_clipboard(saved_clip)
            ctx.log("已还原剪贴板")

    ctx.log(f"模板执行完成，共保存 {flow.saved} 条" + (f"，跳过 {flow.skipped} 项" if flow.skipped else ""))
    if flow.incomplete:
        reason = "；".join(flow.incomplete[:3]) + (f" 等 {len(flow.incomplete)} 处" if len(flow.incomplete) > 3 else "")
        ctx.mark_complete(False, reason)
        ctx.log(f"本轮没有完整采完（{reason}），控制中心不会据此判断删除")
    else:
        ctx.mark_complete(True)
        ctx.log("本轮完整采完：控制中心会和上一轮对比，识别删除")
    if flow.saved == 0:
        ctx.fail("unsupported", "模板执行完了但没有读取到任何内容：请检查模板里是否有 read 步骤")
