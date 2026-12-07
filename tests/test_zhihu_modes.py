"""知乎采集方式测试（不联网）：多关键词各自封顶、用户主页按回答 / 文章依次采且封顶、只采新发布的、指定回答 / 文章、不支持的链接记告警。

运行：.venv/bin/python tests/test_zhihu_modes.py
"""
import asyncio
import contextlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
import agent.plugins.zhihu_search.client as zclient  # noqa: E402
import agent.plugins.zhihu_search.login as zlogin  # noqa: E402
from agent.plugins.zhihu_search import plugin  # noqa: E402
from agent.plugins.zhihu_search.helper import ZhihuContent, ZhihuExtractor  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from agent.sdk.throttle import Throttle  # noqa: E402

_sleep = asyncio.sleep


async def no_sleep(*_a, **_k):
    await _sleep(0)
asyncio.sleep = no_sleep

ANSWERS = [{"id": 5000 - i, "type": "answer", "question": {"id": 1, "title": f"问题{i}"}, "comment_count": 1,
            "author": {"id": "u1", "name": "答主甲", "url_token": "jia"}} for i in range(25)]
ARTICLES = [{"id": 7000 - i, "type": "article", "title": f"文章{i}", "comment_count": 0,
             "author": {"id": "u1", "name": "答主甲", "url_token": "jia"}} for i in range(5)]


class FakeClient:
    calls: list = []

    def __init__(self, *a, **k):
        self._extractor = ZhihuExtractor()

    async def pong(self):
        return True

    async def me(self):
        return {"name": "我"}

    async def update_cookies(self, *a, **k):
        pass

    async def search(self, kw, page=1, **k):
        FakeClient.calls.append(("search", kw, page))
        base = {"x": 0, "y": 2}[kw]
        data = [{"type": "search_result", "object": {"id": 100 + base + (page - 1) * 4 + i, "type": "answer",
                                                     "question": {"id": 9, "title": kw}, "comment_count": 0}} for i in range(4)]
        return self._extractor.extract_contents_from_search({"data": data}), {"data": data}

    async def get_content_detail(self, c):
        FakeClient.calls.append(("detail", c.content_id))
        return {"favlists_count": 3}

    async def get_member_contents(self, token, kind, offset=0, limit=20):
        FakeClient.calls.append((kind, offset))
        src = {"answers": ANSWERS, "articles": ARTICLES, "zvideos": []}[kind]
        page = src[offset: offset + limit]
        return self._extractor._extract_content_list(page), {"data": page, "paging": {"is_end": offset + limit >= len(src)}}

    async def get_answer(self, cid):
        FakeClient.calls.append(("answer", cid))
        if cid == "404":
            return None
        return self._extractor._extract_answer_content({"id": cid, "type": "answer", "question": {"id": 2, "title": "指定的问题"},
                                                         "comment_count": 2})

    async def get_article(self, cid):
        FakeClient.calls.append(("article", cid))
        return self._extractor._extract_article_content({"id": cid, "type": "article", "title": "指定文章", "comment_count": 0})

    async def get_note_all_comments(self, c, max_count, with_sub, callback, max_sub=0):
        FakeClient.calls.append(("comments", c.content_id))
        return 1


class Page:
    url = "https://www.zhihu.com/"

    async def goto(self, *a, **k):
        return None

    async def evaluate(self, js):
        return "UA"


class BCtx:
    pages = [Page()]

    async def cookies(self, urls=None):
        return []


@contextlib.asynccontextmanager
async def fake_context(*a, **k):
    yield BCtx()


async def yes(*a, **k):
    return True

browser.persistent_context = fake_context
zlogin.has_login_cookie = yes
zclient.ZhiHuClient = FakeClient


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

    def mark_complete(self, *a):
        pass

    def set_output(self, o):
        self.output = o

    def contents(self):
        return [i for i in self.items if i["item_type"] == "content"]


def run(ctx):
    asyncio.run(plugin.run(ctx, ctx.params))


def calls(kind):
    return [x for x in FakeClient.calls if x[0] == kind]


def test_all():
    # 1. 多关键词：每个词各自封顶，重复的只存一份；收藏数照补
    FakeClient.calls = []
    c = Ctx({"mode": "search", "keyword": "x\ny", "max_items": 5, "max_comments": 0})
    run(c)
    by = {}
    for it in c.contents():
        by.setdefault(it["keyword"], []).append(it["item_key"])
    assert len(by["x"]) == 5 and len(by["y"]) == 5 and not set(by["x"]) & set(by["y"]), by
    assert len(calls("detail")) == 10 and c.contents()[0]["data"]["favorites_count"] == 3

    # 2. 用户主页：先回答（翻两页）再文章，封顶 28 条；来源「主页:昵称」；回答标题取问题标题
    FakeClient.calls = []
    c1 = Ctx({"mode": "creator", "creator_urls": "https://www.zhihu.com/people/jia/answers", "max_items": 28,
              "max_comments": 20, "fetch_detail": False})
    run(c1)
    kinds = [it["data"]["content_type"] for it in c1.contents()]
    assert kinds.count("answer") == 25 and kinds.count("article") == 3, kinds
    assert c1.contents()[0]["keyword"] == "主页:答主甲" and c1.contents()[0]["data"]["title"] == "问题0"
    assert calls("answers") == [("answers", 0), ("answers", 20)] and calls("articles") == [("articles", 0)]
    assert len(calls("comments")) == 25                       # 文章评论数 0 不抓

    # 3. 只采新发布的：新增 1 条回答，翻到老的就停、换文章，老内容不抓评论
    ANSWERS.insert(0, {"id": 9999, "type": "answer", "question": {"id": 3, "title": "新问题"}, "comment_count": 1,
                       "author": {"id": "u1", "name": "答主甲", "url_token": "jia"}})
    FakeClient.calls = []
    c2 = Ctx({"mode": "creator", "creator_urls": "jia", "max_items": 100, "only_new": True, "max_comments": 20,
              "creator_types": "answer", "fetch_detail": False}, seen=c1.seen)
    run(c2)
    assert calls("answers") == [("answers", 0)] and [x[1] for x in calls("comments")] == ["9999"], FakeClient.calls

    # 4. 指定内容：回答、文章能采；视频、只有问题、认不出、不存在的记告警
    FakeClient.calls = []
    c3 = Ctx({"mode": "detail", "max_comments": 20, "content_urls": "\n".join([
        "https://www.zhihu.com/question/2/answer/321", "https://zhuanlan.zhihu.com/p/654", "https://www.zhihu.com/zvideo/1",
        "https://www.zhihu.com/question/2", "https://www.zhihu.com/question/2/answer/404", "乱写"])})
    run(c3)
    assert [i["item_key"] for i in c3.contents()] == ["answer:321", "article:654"], [i["item_key"] for i in c3.contents()]
    assert c3.contents()[0]["data"]["title"] == "指定的问题" and c3.contents()[0]["keyword"] == "指定内容"
    assert [a[0] for a in c3.alerts] == ["fetch_error", "fetch_error", "not_found", "fetch_error"], c3.alerts
    assert [x[1] for x in calls("comments")] == ["321"]

    try:
        run(Ctx({"mode": "creator", "creator_urls": ""}))
        raise AssertionError("应该失败")
    except PluginError as e:
        assert "用户主页" in str(e)
    print("全部通过")


if __name__ == "__main__":
    test_all()
