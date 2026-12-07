"""桌面模板引擎测试：用内存里的假后端跑模板，验证引擎（agent/sdk/flow.py）和选择器（ax_select）
与系统无关的部分；再把 Windows 的系统库换成假的，冒烟测试 Windows 后端（desktop_win.py）的逻辑。
不操作真实桌面，Mac / Linux 上都能跑。

运行：.venv/bin/python tests/test_desktop_flow.py
"""
import json
import sys
import types
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.sdk import ax_select  # noqa: E402
from agent.sdk.flow import Flow, StepError, run_recipe  # noqa: E402
from server.recipes import validate_recipe  # noqa: E402


# ---------------- 假界面 + 假后端 ----------------
class El:
    def __init__(self, role, name="", value="", cls="", ident="", kids=(), invoke=True):
        self.role, self.name, self.value, self.cls, self.ident = role, name, value, cls, ident
        self.kids = list(kids)
        self.invoke = invoke

    def __repr__(self):
        return f"El({self.role} {self.name!r})"


class FakeApp:
    id = "Weixin.exe"


class FakeBackend:
    system = "windows"
    confirm_needs_front = True

    def __init__(self, wins):
        self.wins = wins
        self.log: list = []
        self.front = True
        self.clip = [0, ""]

    def prop(self, el, key):
        return {"role": el.role, "title": el.name, "identifier": el.ident, "class_name": el.cls,
                "value": el.value, "desc": ""}.get(key, "")

    def role(self, el):
        return el.role

    def dom_classes(self, el):
        return el.cls.split()

    def texts(self, el):
        return [t for t in (el.name, el.value) if t]

    def children(self, el):
        return el.kids

    def walk(self, el, max_depth, path="0"):
        stack = [(el, path, 0)]
        while stack:
            cur, p, d = stack.pop()
            yield p, d, cur
            if d < max_depth:
                for i in range(len(cur.kids) - 1, -1, -1):
                    stack.append((cur.kids[i], f"{p}/{i}", d + 1))

    def text_of(self, el):
        return el.value or el.name

    def deep_text(self, el, max_depth=8):
        own = self.text_of(el)
        if own:
            return own
        return "\n".join(self.text_of(n) for _, d, n in self.walk(el, max_depth) if d and self.text_of(n))

    def describe_full(self, el):
        return f"{el.role} name={el.name!r}"

    def item_attr(self, el, field):
        return self.prop(el, {"name": "title"}.get(field, field))

    def frame(self, el):
        return (0, 0, 10, 10)

    def windows(self, app, title_contains=None):
        return [w for w in self.wins if not title_contains or title_contains in w.name]

    def window_title(self, w):
        return w.name if w is not None else ""

    def front_window(self, app):
        return self.wins[0] if self.wins else None

    def is_frontmost(self, app):
        return self.front

    def activate(self, app, window=None):
        self.log.append(("activate", window.name if window else None))
        self.front = True

    def open_target(self, app, arg):
        self.log.append(("open", arg))

    def close_menus(self, app):
        return True

    def press_menu(self, app, path):
        raise ValueError("Windows 模板不支持 menu 动作")

    def press(self, el):
        self.log.append(("press", el.name))
        return el.invoke

    def select(self, el):
        return False

    def set_value(self, el, text):
        el.value = text
        self.log.append(("set", text))
        return True

    def confirm(self, el):
        self.log.append(("confirm", el.role))

    def focus(self, el):
        return True

    def click_at(self, el, double=False):
        self.log.append(("click_at", el.name))

    def right_click(self, el):
        self.log.append(("right", el.name))

    def type_text(self, text):
        self.log.append(("type", text))

    def key_combo(self, combo):
        self.log.append(("key", combo))

    def scroll(self, el, direction="down", times=3):
        self.log.append(("scroll", direction))

    def screenshot(self, el=None):
        return b"png"

    def clipboard(self):
        return tuple(self.clip)

    def set_clipboard(self, text):
        self.clip[1] = text or ""


class Ctx:
    headless = True

    def __init__(self):
        self.items, self.logs, self.artifacts = [], [], []
        self.complete = None

    def log(self, m, level="INFO"):
        self.logs.append((level, m))

    def is_cancelled(self):
        return False

    def save_items(self, items):
        self.items += items
        return len(items)

    def upload_artifact(self, kind, data, filename="file"):
        self.artifacts.append(filename)
        return "/artifacts/1"

    def mark_complete(self, complete, reason=""):
        self.complete = (complete, reason)

    def fail(self, error_type, message):
        raise RuntimeError(f"{error_type}: {message}")

    def finish(self, *a):
        pass

    def save_media(self, platform, item_key, files, referer="", user_agent=""):
        self.media = (platform, item_key, files, referer)
        # 模拟第 2 张图下载失败：只有封面和第 1 张
        return {n: f"/media/{platform}/{item_key}/{n}.jpg" for n, _ in files if n != "img_02"}


def wechat_ui():
    """主窗口（标题「微信」）里也有一个搜索框，搜一搜是另一个顶层 Pane（标题也叫「微信」）。"""
    main = El("Window", "微信", cls="mmui::MainWindow", kids=[
        El("Button", "搜一搜", cls="mmui::XTabBarItem"),
        El("Edit", "", ident="weixin-search-input"),
    ])
    rows = [El("ListItem", "", kids=[El("Text", f"文章{i}"), El("Text", f"2026-11-0{i}")]) for i in range(1, 4)]
    sousou = El("Pane", "微信", kids=[
        El("Button", "公众号", invoke=False),
        El("Edit", ""),
        El("Button", "搜索"),
        El("List", "", kids=[El("Text", "新白鹿"), *rows]),
    ])
    return main, sousou


SOUSOU = {"role": "Pane", "title": "微信", "max_depth": 0}
RECIPE = {
    "system": "windows", "process": "Weixin.exe", "also_processes": ["WeChatAppEx.exe"], "step_delay": 0,
    "vars": {"keyword": {"default": "", "required": True}},
    "steps": [
        {"do": "activate"},
        {"do": "click", "target": {"role": "Button", "class_name": "mmui::XTabBarItem", "title": "搜一搜"}},
        {"do": "wait_for", "target": {"role": "Edit", "within": SOUSOU}, "timeout": 1},
        {"do": "click", "target": {"role": "Button", "title": "公众号", "within": SOUSOU}},
        {"do": "type", "target": {"role": "Edit", "within": SOUSOU}, "method": "set", "text": "{{keyword}}",
         "confirm": True},
        {"do": "key", "keys": "ctrl+a"},
        {"do": "if_exists", "target": {"role": "Text", "title": "不存在"}, "steps": [{"do": "key", "keys": "esc"}],
         "else": [{"do": "screenshot", "note": "else 分支"}]},
        {"do": "read", "target": {"role": "Text", "title": "{{keyword}}", "within": SOUSOU},
         "save": {"key": "{{keyword}}"}},
        {"do": "for_each", "target": {"role": "ListItem", "within": SOUSOU}, "limit": 2, "steps": [
            {"do": "read", "target": "$item", "deep": True,
             "save": {"key": "{{item.index}}", "extract": {"title": {"role": "Text", "index": 0}},
                      "fields": {"win": "{{window.title}}"}}},
        ]},
    ],
}

failed = 0


def check(cond, msg):
    global failed
    if not cond:
        failed += 1
        print("✗", msg)
    else:
        print("✓", msg)


# ---------------- 1. 模板校验 ----------------
check(validate_recipe(RECIPE).app_id == "Weixin.exe", "Windows 模板校验通过，app_id 是进程名")
check(validate_recipe(dict(RECIPE, steps=[{"do": "click", "target": {"role": "Button", "dom_class": "filter"}}])) is not None,
      "Windows 模板可以用 dom_class（网页内容）")
try:
    validate_recipe(dict(RECIPE, steps=[{"do": "click", "target": {"role": "Button", "subrole": "x"}}]))
    check(False, "Windows 模板写 subrole 应该报错")
except ValueError:
    check(True, "Windows 模板写 subrole 报错")

# ---------------- 2. 选择器：within + max_depth 0 只认顶层搜一搜窗口 ----------------
main, sousou = wechat_ui()
b = FakeBackend([main, sousou])
edits = ax_select.find_all({"role": "Edit", "within": SOUSOU}, b.windows(FakeApp()), b=b)
check(len(edits) == 1 and edits[0] is sousou.kids[1], "within 顶层 Pane 时不会找到主窗口里的搜索框")
check(len(ax_select.find_all({"role": "Edit"}, b.windows(FakeApp(), "微信"), b=b)) == 2, "不限定 within 时两个窗口的搜索框都匹配")
check(len(ax_select.find_all({"class_name": "mmui::XTabBarItem"}, [main], b=b)) == 1, "class_name 按 ClassName 匹配")
check(len(ax_select.find_all({"role": "ListItem", "has_text": "文章2"}, [sousou], b=b)) == 1, "has_text 按子孙文字筛选列表行")

# ---------------- 2b. dom_class 列表（命中任一）和 read 的 depth ----------------
deep = El("Text", "正文")
for _ in range(12):
    deep = El("Group", kids=[deep])
article = El("Document", "文章", cls="", kids=[El("Text", "头条", cls="title"), El("Text", "次条", cls="article__item__title x"),
                                             El("Text", "阅读 1万"), El("Group", cls="content", kids=[deep])])
b = FakeBackend([El("Window", "微信", kids=[article])])
got = ax_select.find_all({"role": "Text", "dom_class": ["title", "article__item__title"]}, b.windows(FakeApp()), b=b)
check([e.name for e in got] == ["头条", "次条"], "dom_class 写列表时命中任一 class，按文档顺序返回")
check(ax_select.find_all({"dom_class": "x"}, b.windows(FakeApp()), b=b)[0].name == "次条", "dom_class 字符串仍按单个 class 匹配")
ctx = Ctx()
r = dict(RECIPE, steps=[{"do": "read", "target": {"role": "Document"}, "save": {"key": "a", "extract": {"body": {"dom_class": "content"}}}}])
run_recipe(ctx, {"vars": {}}, r, "wx-depth", FakeApp(), b)
check(ctx.items[0]["data"]["body"] == "", "extract 默认只往下 8 层，读不到第 13 层的正文")
ctx = Ctx()
r["steps"][0]["depth"] = 20
run_recipe(ctx, {"vars": {}}, r, "wx-depth", FakeApp(), b)
check(ctx.items[0]["data"]["body"] == "正文", "read 写 depth=20 时 extract 能读到深层正文")
check(validate_recipe(dict(RECIPE, steps=[{"do": "click", "target": {"dom_class": ["a", "b"]}}])) is not None, "模板校验接受 dom_class 列表")
art = El("Document", "文章标题", value="https://mp.weixin.qq.com/s?__biz=AA==&mid=1&idx=1&sn=x&key=tmp")
b = FakeBackend([El("Window", "微信", kids=[art])])
ctx = Ctx()
r = dict(RECIPE, steps=[{"do": "read", "target": {"role": "Document"}, "save": {
    "key": "{{read.text|url|keep:__biz,mid,idx,sn}}", "fields": {"title": "{{read.title}}"}}}])
run_recipe(ctx, {"vars": {}}, r, "wx-read", FakeApp(), b)
check(ctx.items[0]["item_key"] == "wx-read:https://mp.weixin.qq.com/s?__biz=AA%3D%3D&mid=1&idx=1&sn=x",
      "{{read.text}} 是读到的文字（文档的链接），可接过滤器做去重键")
check(ctx.items[0]["data"]["title"] == "文章标题", "{{read.title}} 取被读元素的标题")
art.kids = [El("Text", "", ident="publish_time", kids=[El("Text", "2026年11月11日 21:42")])]
ctx = Ctx()
r = dict(RECIPE, platform="wechat", steps=[{"do": "read", "target": {"role": "Document"}, "save": {
    "key": "k", "item_type": "article", "extract": {"publish_time": {"identifier": "publish_time"}},
    "fields": {"create_time": "{{save.publish_time|ts}}", "again": "{{save.create_time}}"}}}])
run_recipe(ctx, {"vars": {}}, r, "wx-save", FakeApp(), b)
row = ctx.items[0]
check(row["data"]["create_time"] and row["data"]["again"] == row["data"]["create_time"],
      "{{save.xxx}} 引用 extract 和前面 fields 取到的值")
check(row["platform"] == "wechat" and row["item_type"] == "article", "模板写 platform 时结果归到该平台（进平台专用表）")


class FakeWeb:
    def __init__(self):
        self.calls = []

    def read_html(self, url, selector, frame, timeout, page_vars=None):
        self.calls.append((url, selector))
        return {"html": "<p>正文<img src='https://mmbiz.qpic.cn/a.jpg'></p>", "images": ["https://mmbiz.qpic.cn/a.jpg"],
                "text": "正文", "vars": {k: "https://mmbiz.qpic.cn/cover.jpg" for k in (page_vars or {})}}

    def close(self):
        pass


flow = Flow(Ctx(), dict(RECIPE, steps=[]), {}, FakeApp(), "x", b)
flow.web = FakeWeb()
flow.run_step({"do": "web_read", "url_from": {"role": "Document"}, "selector": "#js_content", "var": "h", "html": True,
               "images_var": "imgs", "text_var": "plain"}, "第 1 步 web_read")
check(flow.vars["plain"] == "正文", "web_read text_var：同一元素的纯文字存进变量")
check(flow.web.calls == [("https://mp.weixin.qq.com/s?__biz=AA==&mid=1&idx=1&sn=x&key=tmp", "#js_content")],
      "web_read url_from：链接取自元素文字（文章页 Document 的值）")
check(flow.vars["h"].startswith("<p>正文") and flow.vars["imgs"] == "https://mmbiz.qpic.cn/a.jpg", "web_read html=true：HTML 和图片地址存进变量")
try:
    flow.run_step({"do": "web_read", "url_from": {"role": "Button"}, "selector": "#x", "var": "h"}, "第 2 步 web_read")
    check(False, "url_from 找不到元素应该报错")
except StepError as e:
    check("找不到元素" in str(e) and flow.vars["h"] == "", "url_from 找不到元素时报错，并清空变量（不沿用上一篇）")
flow.run_step({"do": "web_read", "url_from": {"role": "Document"}, "selector": "#js_content", "var": "h", "html": True,
               "page_vars": {"cover": "meta[property='og:image']@content"}}, "第 3 步 web_read")
check(flow.vars["cover"] == "https://mmbiz.qpic.cn/cover.jpg", "web_read page_vars：从页面取封面等值存进变量")


class FlakyWeb(FakeWeb):
    tries = 0

    def read_html(self, *a, **k):
        self.tries += 1
        if self.tries == 1:
            raise RuntimeError("Page.goto: Timeout 20000ms exceeded")
        return super().read_html(*a, **k)


flow.web = FlakyWeb()
flow.run_step({"do": "web_read", "url": "https://mp.weixin.qq.com/s?x=1", "selector": "#js_content", "var": "h", "html": True},
              "第 4 步 web_read")
check(flow.web.tries == 2 and flow.vars["h"].startswith("<p>"), "web_read 打开失败自动重试一次（浏览器刚启动时常见）")

# ---------------- 5b2. page_vars 的 var:名字（页面脚本变量，如公众号头像） ----------------
from agent.sdk.web_reader import WebReader


class FakePage:
    def content(self):
        return '<script>var round_head_img = "";\nvar hd_head_img = "http://wx.qlogo.cn/mmhead/abc/0";</script>'

    def evaluate(self, js, arg):
        return "og-cover" if arg[0].startswith("meta") else ""


wr = WebReader.__new__(WebReader)
wr._page = FakePage()
got = wr._page_vars({"avatar": "var:round_head_img|hd_head_img", "cover": "meta[property='og:image']@content", "none": "var:nope"})
check(got == {"avatar": "http://wx.qlogo.cn/mmhead/abc/0", "cover": "og-cover", "none": ""},
      "page_vars：var: 取脚本变量（候选用 | 分隔，跳过空值），其余按选择器@属性")

# ---------------- 5c. 下载图片：save.media + 任务参数 download_media ----------------
MEDIA_STEP = {"do": "read", "target": {"role": "Document"}, "save": {
    "key": "AA_1_1", "item_type": "article",
    "fields": {"article_id": "AA_1_1", "cover_url": "https://mmbiz.qpic.cn/cover.jpg", "account_avatar": "http://mmbiz.qpic.cn/head/0",
               "image_list": "https://mmbiz.qpic.cn/a.jpg?x=1&y=2,https://mmbiz.qpic.cn/b.jpg",
               "content_html": '<img src="https://mmbiz.qpic.cn/a.jpg?x=1&amp;y=2"><img src="https://mmbiz.qpic.cn/b.jpg">'},
    "media": {"cover": "cover_url", "avatar": "account_avatar", "images": "image_list", "html": "content_html", "id": "article_id",
              "referer": "https://mp.weixin.qq.com/"}}}
ctx = Ctx()
run_recipe(ctx, {"vars": {}}, dict(RECIPE, platform="wechat", steps=[MEDIA_STEP]), "wx-media", FakeApp(), b)
check(not hasattr(ctx, "media") and "cover_local" not in ctx.items[0]["data"], "任务没开「下载图片」时不下载")
ctx = Ctx()
run_recipe(ctx, {"vars": {}, "download_media": True}, dict(RECIPE, platform="wechat", steps=[MEDIA_STEP]), "wx-media", FakeApp(), b)
d = ctx.items[0]["data"]
check(ctx.media[0] == "wechat" and ctx.media[1] == "AA_1_1" and ctx.media[3] == "https://mp.weixin.qq.com/",
      "下载按平台 + id 字段存放，带 Referer（和 wechat_search 插件同一目录）")
check(d["cover_local"] == "/media/wechat/AA_1_1/cover.jpg" and d["images_local"] == "/media/wechat/AA_1_1/img_01.jpg",
      "cover_local / images_local 只列下载成功的")
check(d["avatar_local"] == "/media/wechat/AA_1_1/avatar.jpg" and "avatar" not in d["images_local"], "头像下载后写进 avatar_local，不混进正文图片")
check('src="/media/wechat/AA_1_1/img_01.jpg"' in d["content_html"] and "https://mmbiz.qpic.cn/b.jpg" in d["content_html"],
      "原文里下载成功的图片换成本地副本（含 &amp; 写法），失败的保留原地址")


class MediaLogCtx(Ctx):
    def save_media(self, platform, item_key, files, referer="", user_agent=""):
        self.calls = getattr(self, "calls", []) + [(item_key, [n for n, _ in files])]
        return {n: f"/media/{platform}/{item_key}/{n}.jpg" for n, _ in files}


step = json.loads(json.dumps(MEDIA_STEP))
step["save"]["fields"].update(biz="AA==", mid="1", idx="1")
step["save"]["media"].update(folder="{{save.biz}}/{{save.mid}}_{{save.idx}}", avatar_folder="{{save.biz}}")
ctx = MediaLogCtx()
run_recipe(ctx, {"vars": {}, "download_media": True}, dict(RECIPE, platform="wechat", steps=[step]), "wx-media", FakeApp(), b)
d = ctx.items[0]["data"]
check(ctx.calls == [("AA==/1_1", ["cover", "img_01", "img_02"]), ("AA==", ["avatar"])],
      "media.folder 按「公众号/文章」分级存放，头像单独存到公众号目录（avatar_folder）")
check(d["avatar_local"] == "/media/wechat/AA==/avatar.jpg" and d["cover_local"] == "/media/wechat/AA==/1_1/cover.jpg"
      and "avatar" not in d["images_local"], "分级存放时各字段指向各自目录，头像不混进正文图片")
import datetime as _dt
flow = Flow(Ctx(), dict(RECIPE, steps=[]), {}, FakeApp(), "x", FakeBackend([]))
flow.vars["pt"] = "2026年11月11日 21:42"
check(flow.render("{{pt|ts}}") == int(_dt.datetime(2026, 11, 11, 21, 42).timestamp()), "ts：中文日期 + 时分 → 秒级时间戳")
flow.vars["pt"] = "发布于 2026-11-01"
check(flow.render("{{pt|ts}}") == int(_dt.datetime(2026, 11, 1).timestamp()), "ts：只有日期时按 0 点")
flow.vars["pt"] = "昨天"
check(flow.render("{{pt|ts}}") == "", "ts：认不出的文字为空")
flow.vars["ct"] = " 1794454470 "
check(flow.render("{{ct|int}}") == 1794454470 and flow.render("{{pt|int}}") == "", "int：数字文字 → 整数，不是数字为空")
flow.vars["u"] = "https://mp.weixin.qq.com/s?__biz=MzA3Nzg0ODUzMQ==&mid=2659584219&idx=2&sn=19ae&key=x"
check(flow.render("{{u|re:__biz=([^&]+)}}_{{u|re:[?&]mid=(\\d+)}}_{{u|re:[?&]idx=(\\d+)}}") == "MzA3Nzg0ODUzMQ==_2659584219_2",
      "多个变量拼出微信 article_id（biz_mid_idx）")
tabs = El("Pane", "标签栏", kids=[El("Pane", "主页", cls="Tab", kids=[El("Button", "关闭", ident="close-profile")]),
                                El("Pane", "文章", cls="Tab", kids=[El("Button", "关闭", ident="close-article")])])
b = FakeBackend([El("Window", "微信", kids=[tabs])])
last = ax_select.find_all({"role": "Button", "title": "关闭", "within": {"class_name": "Tab", "index": -1}}, b.windows(FakeApp()), b=b)
check([e.ident for e in last] == ["close-article"], "within 写 index=-1 时在最后一个父元素里找")
first = ax_select.find_all({"role": "Button", "title": "关闭", "within": {"class_name": "Tab"}}, b.windows(FakeApp()), b=b)
check([e.ident for e in first] == ["close-profile"], "within 不写 index 时仍取第一个父元素")

# ---------------- 3. 跑完整模板 ----------------
main, sousou = wechat_ui()
b = FakeBackend([main, sousou])
ctx = Ctx()
run_recipe(ctx, {"vars": {"keyword": "新白鹿"}}, RECIPE, "wx-test", FakeApp(), b)
acts = b.log
check(("press", "搜一搜") in acts, "click 先走 press（Invoke）")
check(("click_at", "公众号") in acts, "press、select 都不行时退回鼠标点击")
check(("set", "新白鹿") in acts and ("confirm", "Edit") in acts, "type method=set 赋值 + confirm")
check(("key", "ctrl+a") in acts, "key 动作交给后端解析")
check(("key", "esc") not in acts, "if_exists 不成立时不执行 steps")
check(any(a.startswith("else") for a in ctx.artifacts) or "else 分支.png" in ctx.artifacts, "if_exists 不成立时执行 else")
keys = [i["item_key"] for i in ctx.items]
check(keys[0] == "wx-test:新白鹿", "read 用 save.key 作去重键")
check(len(ctx.items) == 3, "for_each limit=2：1 条 + 2 条")
row = ctx.items[1]["data"]
check(row["title"] == "文章1" and "2026-11-01" in row["text"], "deep 读取合并子元素文字，extract 拆字段")
check(row["win"] == "微信" and ctx.items[1]["platform"] == "win_uia", "{{window.title}} 和 Windows 默认 platform")
check(ctx.complete and ctx.complete[0] is False, "for_each 只处理了一部分时标记为没采完")

# ---------------- 4. 失败现场 ----------------
main, sousou = wechat_ui()
b = FakeBackend([main, sousou])
ctx = Ctx()
bad = dict(RECIPE, steps=[{"do": "click", "target": {"role": "Button", "title": "不存在的按钮"}}])
try:
    run_recipe(ctx, {"vars": {}}, bad, "wx-bad", FakeApp(), b)
    check(False, "找不到元素应该失败")
except RuntimeError as e:
    check("找不到元素" in str(e), "找不到元素时报「第 1 步 click：找不到元素」")
check("wx-bad_failed_uia_tree.txt" in ctx.artifacts and "failed.png" in ctx.artifacts, "失败时上传截图和控件树")

# ---------------- 5. menu 在 Windows 后端报错（而不是崩溃） ----------------
flow = Flow(Ctx(), dict(RECIPE, steps=[]), {}, FakeApp(), "x", FakeBackend([]))
try:
    flow.run_step({"do": "menu", "menu": "文件 > 打开"}, "第 1 步 menu")
    check(False, "menu 应该报错")
except StepError as e:
    check("不支持 menu" in str(e), "Windows 后端的 menu 转成 StepError")

# ---------------- 5b. 文字截取过滤器（微信搜一搜公众号结果的整段文字） ----------------
flow.vars["t"] = "杭州城管 杭州市城市管理局(杭州市综合行政执法局) 账号描述: 城市管理，让生活更美好 3512篇原创内容 14小时前更新"
check(flow.render("{{t|re:^(\\S+)}}") == "杭州城管", "re 过滤器取第 1 个分组")
check(flow.render("{{t|re:^\\S+\\s+(.*?)\\s*账号描述}}") == "杭州市城市管理局(杭州市综合行政执法局)", "re 过滤器：非贪婪 + 中文")
check(flow.render("{{t|after:账号描述:|re:^(.*?)\\s*(?:\\d+篇原创内容.*)?$|trim}}") == "城市管理，让生活更美好", "after + re 串联")
check(flow.render("{{t|before:账号描述|trim}}").endswith("执法局)"), "before + trim")
check(flow.render("{{t|after:不存在}}") == "" and flow.render("{{t|re:^(\\d+)}}") == "", "截不到时为空")
try:
    flow.render("{{t|re:(}}")
    check(False, "坏正则应该报错")
except ValueError as e:
    check("正则写错" in str(e), "坏正则报 ValueError（运行时转成 StepError）")


# ---------------- 6. Windows 后端冒烟（系统库换成假的） ----------------
class FakePattern:
    def __init__(self, value="", readonly=False):
        self.Value, self.IsReadOnly, self.Description = value, readonly, ""
        self.calls = []

    def SetValue(self, v, waitTime=0):
        self.Value = v

    def Invoke(self, waitTime=0):
        self.calls.append("invoke")


class FakeCtl:
    def __init__(self, typ, name="", pid=1, kids=(), patterns=None, cls="", aid=""):
        self.ControlTypeName, self.Name, self.ProcessId = typ, name, pid
        self.ClassName, self.AutomationId, self.HelpText = cls, aid, ""
        self.NativeWindowHandle = 0
        self._kids = list(kids)
        self._patterns = patterns or {}

    def GetChildren(self):
        return self._kids

    def GetPattern(self, pid):
        return self._patterns.get(pid)


fake_auto = types.ModuleType("uiautomation")
fake_auto.PatternId = types.SimpleNamespace(ValuePattern=1, LegacyIAccessiblePattern=2, InvokePattern=3,
                                            SelectionItemPattern=4, ScrollItemPattern=5)
edit_value = FakePattern("https://mp.weixin.qq.com/s?__biz=1")
root = FakeCtl("PaneControl", "桌面", kids=[
    FakeCtl("WindowControl", "微信", pid=100, cls="mmui::MainWindow"),
    FakeCtl("PaneControl", "微信", pid=200, kids=[FakeCtl("DocumentControl", "文章", patterns={1: edit_value})]),
    FakeCtl("WindowControl", "记事本", pid=300),
])
fake_auto.GetRootControl = lambda: root
fake_auto.SetDpiAwareness = lambda **k: None
fake_auto.SetGlobalSearchTimeout = lambda s: None
fake_auto.GetClipboardText = lambda: "剪贴板"
fake_auto.SetClipboardText = lambda t: None
fake_auto.uiautomation = fake_auto

with mock.patch.dict(sys.modules, {"uiautomation": fake_auto}), \
        mock.patch("ctypes.WinDLL", create=True, new=lambda *a, **k: mock.MagicMock()), \
        mock.patch("ctypes.WINFUNCTYPE", create=True, new=lambda *a: (lambda f: f)):
    import importlib

    import agent.sdk.desktop_win_proc as dwp
    importlib.reload(dwp)
    import agent.sdk.desktop_win as dw
    importlib.reload(dw)
    names = {100: "weixin.exe", 200: "wechatappex.exe", 300: "notepad.exe"}
    with mock.patch.object(dw, "proc_name", side_effect=lambda pid: names.get(pid, "")):
        wb = dw.WinBackend()
        app = dw.WinApp("Weixin.exe", also=["WeChatAppEx.exe"])
        ws = wb.windows(app)
        check([w.Name for w in ws] == ["微信", "微信"], "Windows 后端：只取主进程和附属进程的顶层窗口")
        check(wb.windows(dw.WinApp("Weixin.exe")) == [root._kids[0]], "Windows 后端：不写 also_processes 只有主进程窗口")
        doc = ws[1]._kids[0]
        check(wb.role(doc) == "Document", "Windows 后端：role 去掉 Control 后缀")
        check(wb.text_of(doc).startswith("https://mp.weixin.qq.com"), "Windows 后端：文档的值（链接）优先作为文字")
        check(wb.texts(doc) == ["文章", edit_value.Value], "Windows 后端：texts 是 Name + 值")
        check(wb.prop(ws[0], "class_name") == "mmui::MainWindow", "Windows 后端：class_name 取 ClassName")
        check(wb.dom_classes(ws[0]) == ["mmui::MainWindow"], "Windows 后端：dom_classes 是 ClassName 按空格拆开")
        check(wb.set_value(doc, "x") and edit_value.Value == "x", "Windows 后端：ValuePattern 赋值")
        check(wb.press(doc) is False, "Windows 后端：没有 InvokePattern 时 press 返回 False（交给鼠标兜底）")
        check(wb.item_attr(ws[0], "class") == "mmui::MainWindow", "Windows 后端：{{item.class}}")
        sent = []
        with mock.patch.object(dw, "_send", side_effect=lambda *i: sent.append(len(i))):
            dw.key_combo("ctrl+shift+a")
            check(sent[-1] == 6, "Windows 后端：ctrl+shift+a 是 3 个按下 + 3 个松开")
            dw.key_combo("cmd+v")
            check(sent[-1] == 4, "Windows 后端：cmd 当成 ctrl")
            sent.clear()
            dw.type_text("微信a😀", interval=0)
            check(sent == [2, 2, 2, 4], "Windows 后端：中文逐字 Unicode 输入，emoji 按代理对发送")
        for bad_combo in ("ctrl+nokey", "hyper+a"):
            try:
                dw.key_combo(bad_combo)
                check(False, f"{bad_combo} 应该报错")
            except ValueError:
                check(True, f"Windows 后端：不支持的按键 {bad_combo} 报 ValueError")

print("全部通过" if not failed else f"{failed} 项失败")
sys.exit(1 if failed else 0)
