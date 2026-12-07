"""小红书采集方式测试（不联网）：多关键词、博主主页封顶 / 只采新发布的（置顶不算）/ 断点、指定笔记（没 token 记告警）。

运行：.venv/bin/python tests/test_xhs_modes.py
"""
import asyncio
import contextlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
import agent.plugins.xhs_search.client as xclient  # noqa: E402
import agent.plugins.xhs_search.login as xlogin  # noqa: E402
from agent.plugins.xhs_search import plugin  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from agent.sdk.throttle import Throttle  # noqa: E402

_sleep = asyncio.sleep


async def no_sleep(*_a, **_k):
    await _sleep(0)
asyncio.sleep = no_sleep

UID = "5eb8e1d400000000010075ae"
NOTES = [{"note_id": "a" * 24, "sticky": True, "display_title": "置顶", "user": {"nickname": "博主甲"}}] + \
        [{"note_id": f"{i:024x}", "display_title": f"笔记{i}", "xsec_token": f"t{i}", "user": {"nickname": "博主甲"}}
         for i in range(1, 46)]


class FakeClient:
    calls: list = []

    def __init__(self, *a, **k):
        pass

    async def pong(self):
        return True

    async def me(self):
        return {"nickname": "我"}

    async def update_cookies(self, *a):
        pass

    async def search(self, kw, search_id, page, size, sort, note_type):
        FakeClient.calls.append(("search", kw, page))
        base = {"x": 0, "y": 3}[kw]
        return {"items": [{"id": f"{9000 + base + (page - 1) * 5 + i:024x}", "xsec_token": "s", "note_card": {"display_title": kw}}
                          for i in range(5)], "has_more": True}

    async def get_note(self, nid, token, source=""):
        FakeClient.calls.append(("detail", nid))
        return {"note_id": nid, "title": f"详情{nid[-3:]}", "interact_info": {"comment_count": "2"}} if token else {}

    async def get_user_notes(self, uid, cursor="", token="", source=""):
        c = int(cursor or 0)
        FakeClient.calls.append(("user", c))
        return {"notes": NOTES[c: c + 30], "has_more": c + 30 < len(NOTES), "cursor": str(c + 30)}

    async def get_all_comments(self, nid, token, max_count, with_sub, callback, max_sub=0):
        FakeClient.calls.append(("comments", nid))
        await callback([{"id": f"c{nid}", "content": "hi"}], "")
        return 1


# 笔记页：b8 页面里有初始数据（带新 token）；ba 已删除；其他页面没数据
STATE = ('<script>window.__INITIAL_STATE__={"note":{"noteDetailMap":{"66fad51c000000001b0224b8":{"note":{"noteId":'
         '"66fad51c000000001b0224b8","title":"页面里的标题","xsecToken":"FRESH","interactInfo":{"commentCount":"3"},'
         '"imageList":[{"urlDefault":"https://i/1.jpg"}],"video":undefined}}}}}</script>')


class Page:
    url = "https://www.xiaohongshu.com/"
    html = ""

    async def evaluate(self, js):
        return "UA"

    async def goto(self, url, **k):
        FakeClient.calls.append(("page", url.split("/explore/")[-1].split("?")[0]))
        Page.html = STATE if "1b0224b8" in url else "<p>当前笔记暂时无法浏览</p>" if "1b0224ba" in url else "<html></html>"

    async def content(self):
        return Page.html

    async def reload(self, **k):
        pass

    async def screenshot(self):
        return b"png"


class BCtx:
    pages = [Page()]

    async def cookies(self, urls=None):
        return []


@contextlib.asynccontextmanager
async def fake_context(*a, **k):
    yield BCtx()


async def no(*a, **k):
    return False


async def noop(*a, **k):
    return None

browser.persistent_context, browser.open_page = fake_context, noop
xlogin.needs_verify = no
xclient.XhsClient = FakeClient


class Ctx:
    headless = True

    def __init__(self, params, seen=(), checkpoint=None):
        self.params = params
        self.data_dir = Path(tempfile.mkdtemp())
        self.checkpoint = dict(checkpoint or {})
        self.seen, self.this_run = set(seen), set()
        self.items, self.logs, self.alerts, self.output, self.last_new = [], [], [], None, []

    def log(self, m, level="INFO"):
        self.logs.append(m)

    def alert(self, category, message, level="warning", **d):
        self.alerts.append((category, message))

    def fail(self, t, m):
        raise PluginError(t, m)

    def throttle(self, key, **kw):
        return Throttle(self, key, **kw)

    def save_items(self, items):
        self.last_new = []
        for it in items:
            k = it["item_key"]
            if k not in self.seen or k in self.this_run:
                self.last_new.append(k)
            self.this_run.add(k)
            self.seen.add(k)
        self.items += items
        return len(items)

    def save_checkpoint(self, d):
        self.checkpoint = d

    media_calls: list = []

    def save_media(self, platform, item_key, files, referer="", user_agent="", max_mb=500):
        Ctx.media_calls.append((platform, item_key, [n for n, u in files if u]))
        return {n: f"/media/{platform}/{item_key}/{n}.jpg" for n, u in files if u}

    def mark_complete(self, *a):
        pass

    def set_output(self, o):
        self.output = o

    def notes(self):
        return [i for i in self.items if i["item_type"] == "note"]


def run(ctx):
    asyncio.run(plugin.run(ctx, ctx.params))


def calls(kind):
    return [x for x in FakeClient.calls if x[0] == kind]


def test_all():
    # 1. 多关键词：每个词各自封顶，重复的只存一份
    FakeClient.calls = []
    c = Ctx({"mode": "search", "keyword": "x\ny", "max_items": 6, "max_comments": 0})
    run(c)
    by = {}
    for it in c.notes():
        by.setdefault(it["keyword"], []).append(it["item_key"])
    assert len(by["x"]) == 6 and len(by["y"]) == 6 and not set(by["x"]) & set(by["y"]), by
    assert len(calls("detail")) == 12

    # 2. 博主主页：封顶 35 篇（翻两页），来源「主页:昵称」，用每篇自己的 xsec_token 取详情
    FakeClient.calls = []
    url = f"https://www.xiaohongshu.com/user/profile/{UID}?xsec_token=U&xsec_source=pc_feed"
    c1 = Ctx({"mode": "creator", "creator_urls": url, "max_items": 35, "max_comments": 20})
    run(c1)
    assert len(c1.notes()) == 35 and c1.notes()[1]["keyword"] == "主页:博主甲", c1.notes()[1]["keyword"]
    assert calls("user") == [("user", 0), ("user", 30)]
    assert len(calls("comments")) == 35                       # 置顶那篇没 token、详情为空：用列表信息，评论数未知也照抓
    # 3. 只采新发布的：新发 2 篇，翻到老的就停，老的不抓评论
    NOTES.insert(1, {"note_id": "b" * 24, "display_title": "新1", "xsec_token": "n1", "user": {"nickname": "博主甲"}})
    NOTES.insert(1, {"note_id": "c" * 24, "display_title": "新2", "xsec_token": "n2", "user": {"nickname": "博主甲"}})
    FakeClient.calls = []
    c2 = Ctx({"mode": "creator", "creator_urls": url, "max_items": 100, "only_new": True, "max_comments": 20}, seen=c1.seen)
    run(c2)
    assert calls("user") == [("user", 0)], FakeClient.calls
    assert [x[1] for x in calls("comments")] == ["c" * 24, "b" * 24], calls("comments")
    # 4. 断点：第一页做完断了，接着翻第二页
    FakeClient.calls = []
    cp = {"keyword": f"creator:{url}", "done": [n["note_id"] for n in NOTES[:30]], "comments_done": [n["note_id"] for n in NOTES[:30]],
          "creators": {UID: {"cursor": "30", "count": 30, "finished": False, "nickname": "博主甲", "pages": 1}}}
    c3 = Ctx({"mode": "creator", "creator_urls": url, "max_items": 40, "max_comments": 0}, checkpoint=cp)
    run(c3)
    assert calls("user") == [("user", 30)] and len(c3.notes()) == 10, (calls("user"), len(c3.notes()))

    # 5. 指定笔记：先开笔记页，从页面读数据（不调详情接口），用页面给的新 token 抓评论；
    #    已删除的记「不存在」；页面没数据的才退回详情接口；没 token、认不出的记告警
    FakeClient.calls = []
    Ctx.media_calls = []
    c4 = Ctx({"mode": "detail", "max_comments": 20, "download_media": True,
              "note_urls": "https://www.xiaohongshu.com/explore/66fad51c000000001b0224b8?xsec_token=T&xsec_source=pc_search\n"
                           "https://www.xiaohongshu.com/explore/66fad51c000000001b0224ba?xsec_token=T\n"
                           "https://www.xiaohongshu.com/explore/66fad51c000000001b0224b9\n乱写的"})
    run(c4)
    assert [i["item_key"] for i in c4.notes()] == ["66fad51c000000001b0224b8"] and c4.notes()[0]["keyword"] == "指定笔记"
    d = c4.notes()[0]["data"]
    assert d["title"] == "页面里的标题" and d["xsec_token"] == "FRESH" and d["comment_count"] == 3, d
    assert [x[0] for x in FakeClient.calls] == ["page", "comments", "page", "page", "detail"], FakeClient.calls
    cats = [a[0] for a in c4.alerts]
    assert cats == ["not_found", "fetch_error", "not_found", "fetch_error"], c4.alerts

    # 5b. 接口要求验证码、页面上却没弹验证：按风控（sign_invalid）结束，不再让人去点空白页
    async def captcha(*a, **k):
        raise xclient.VerifyError("出现验证码 Verifytype=124")
    FakeClient.search, orig = captcha, FakeClient.search
    c5 = Ctx({"mode": "search", "keyword": "x", "max_items": 3, "max_comments": 0})
    c5.upload_artifact = lambda *a, **k: "/artifacts/1"
    try:
        run(c5)
        raise AssertionError("应该失败")
    except PluginError as e:
        assert e.error_type == "sign_invalid" and "歇" in str(e), e
    FakeClient.search = orig

    # 6. 打开「下载封面和图片」：本地地址写进 *_local；默认（前面几个用例）不下载
    assert [x[1] for x in Ctx.media_calls] == ["66fad51c000000001b0224b8"] and c4.notes()[0]["data"].get("cover_local") is not None

    try:
        run(Ctx({"mode": "detail", "note_urls": ""}))
        raise AssertionError("应该失败")
    except PluginError as e:
        assert "笔记链接" in str(e)
    print("全部通过")


if __name__ == "__main__":
    test_all()
