"""抖音采集方式测试（不联网：浏览器和平台接口都用假的）：账号主页按条数封顶、只采新发布的（置顶不算）、
断点续爬、短链解析、指定作品。

运行：.venv/bin/python tests/test_douyin_modes.py
"""
import asyncio
import contextlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
import agent.plugins.douyin_search.client as dyclient  # noqa: E402
import agent.plugins.douyin_search.login as dylogin  # noqa: E402
from agent.plugins.douyin_search import plugin  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from agent.sdk.throttle import Throttle  # noqa: E402

_sleep = asyncio.sleep


async def no_sleep(*_a, **_k):
    await _sleep(0)
asyncio.sleep = no_sleep

SEC = "MS4wLjABAAAAtest"
# 主页 40 个作品：最新的 id 最大；第 1 个是置顶的老作品
POSTS = [{"aweme_id": "100", "is_top": 1, "desc": "置顶老作品", "statistics": {"comment_count": 5}}] + \
        [{"aweme_id": str(1000 - i), "desc": f"作品{i}", "statistics": {"comment_count": 3}} for i in range(39)]


class FakeClient:
    calls: list = []

    def __init__(self, *a, **k):
        pass

    async def get_user_info(self, sec_uid):
        return {"user": {"nickname": "测试号", "aweme_count": len(POSTS)}}

    async def get_user_aweme_posts(self, sec_uid, cursor=0):
        cursor = int(cursor or 0)
        FakeClient.calls.append(("posts", cursor))
        page = POSTS[cursor: cursor + 18]
        return {"status_code": 0, "aweme_list": page, "has_more": int(cursor + 18 < len(POSTS)), "max_cursor": cursor + 18}

    async def get_video_by_id(self, aid):
        FakeClient.calls.append(("detail", aid))
        return {} if aid == "404" else {"aweme_id": aid, "desc": f"指定{aid}", "statistics": {"comment_count": 0}}

    async def search(self, kw, offset=0, sort=None, publish_time=None, search_id=""):
        FakeClient.calls.append(("search", kw, offset))
        # 关键词 a 的结果是 1..；b 的结果和 a 重叠一半
        base = {"a": 0, "b": 2}[kw]
        ids = [str(9000 + base + offset + i) for i in range(4)]
        return {"data": [{"aweme_info": {"aweme_id": x, "desc": kw, "statistics": {"comment_count": 0}}} for x in ids],
                "has_more": 1, "extra": {"logid": "L"}}

    async def resolve_short_url(self, url):
        return f"https://www.iesdouyin.com/share/user/{SEC}?x=1" if "user" in url else "https://www.douyin.com/video/777"

    async def get_all_comments(self, aid, max_count, with_sub, callback, start_cursor=0, start_roots=0,
                               on_progress=None, max_sub=0):
        FakeClient.calls.append(("comments", aid))
        await callback([{"cid": f"c{aid}", "text": "hi"}], False)
        return 1


class Page:
    url = "https://www.douyin.com/"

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


async def no(*a, **k):
    return False


async def noop(*a, **k):
    return None

browser.persistent_context, browser.open_page = fake_context, noop
dylogin.is_logged_in, dylogin.needs_verify = yes, no
dyclient.DouYinClient = FakeClient


class Ctx:
    """假的插件上下文：入库时按「库里有没有」算 last_new，和控制中心的 new 一致。"""
    headless = True

    def __init__(self, params, seen=(), checkpoint=None):
        self.params = params
        self.data_dir = Path(tempfile.mkdtemp())
        self.checkpoint = dict(checkpoint or {})
        self.seen = set(seen)               # 以前的运行采过的
        self.this_run = set()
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

    def awemes(self):
        return [i for i in self.items if i["item_type"] == "aweme"]


def run(ctx):
    asyncio.run(plugin.run(ctx, ctx.params))


def test_all():
    base = {"mode": "creator", "creator_urls": f"https://www.douyin.com/user/{SEC}?from_tab_name=main\nhttps://v.douyin.com/user1/",
            "max_comments": 20, "interval": [2, 3]}

    # 1. 账号主页按条数封顶；同一个账号写了两遍（长链 + 短链）只采一次；来源记成「主页:昵称」
    FakeClient.calls = []
    c1 = Ctx({**base, "max_items": 25})
    run(c1)
    aw = c1.awemes()
    assert len(aw) == 25 and aw[0]["keyword"] == "主页:测试号", (len(aw), aw[0]["keyword"])
    assert [x for x in FakeClient.calls if x[0] == "posts"] == [("posts", 0), ("posts", 18)]
    assert sum(1 for x in FakeClient.calls if x[0] == "comments") == 25
    assert c1.checkpoint["creators"][SEC]["finished"] is True

    # 2. 只采新发布的：账号新发了 2 个作品，翻到以前采过的就停（置顶的老作品不算），老作品不再抓评论
    POSTS.insert(1, {"aweme_id": "2001", "desc": "新作品1", "statistics": {"comment_count": 1}})
    POSTS.insert(1, {"aweme_id": "2002", "desc": "新作品2", "statistics": {"comment_count": 1}})
    FakeClient.calls = []
    c2 = Ctx({**base, "max_items": 100, "only_new": True}, seen=c1.seen)
    run(c2)
    assert [x for x in FakeClient.calls if x[0] == "posts"] == [("posts", 0)], FakeClient.calls
    commented = [x[1] for x in FakeClient.calls if x[0] == "comments"]
    assert commented == ["2002", "2001"], commented
    assert any("翻到以前采过的作品" in m for m in c2.logs)

    # 3. 断点续爬：第一页做完后断了，接着从第二页翻，不重复抓第一页的评论
    FakeClient.calls = []
    c3 = Ctx({**base, "max_items": 30}, checkpoint={
        "keyword": "creator:" + "|".join([f"https://www.douyin.com/user/{SEC}?from_tab_name=main", "https://v.douyin.com/user1/"]),
        "done": [p["aweme_id"] for p in POSTS[:18]], "comments_done": [p["aweme_id"] for p in POSTS[:18]],
        "creators": {SEC: {"cursor": 18, "count": 18, "finished": False, "nickname": "测试号"}}})
    run(c3)
    assert [x for x in FakeClient.calls if x[0] == "posts"] == [("posts", 18)], FakeClient.calls
    assert len(c3.awemes()) == 12 and sum(1 for x in FakeClient.calls if x[0] == "comments") == 12

    # 4. 指定作品：长链、短链、纯 ID；不存在的记告警；认不出的记告警
    FakeClient.calls = []
    c4 = Ctx({"mode": "detail", "aweme_urls": "https://www.douyin.com/video/555\nhttps://v.douyin.com/abc/\n404\n随便写的",
              "max_comments": 20})
    run(c4)
    assert [i["item_key"] for i in c4.awemes()] == ["555", "777"] and c4.awemes()[0]["keyword"] == "指定作品"
    assert [a[0] for a in c4.alerts] == ["not_found", "fetch_error"], c4.alerts

    # 5. 多关键词：依次各搜一遍，每个词最多 max_items 个，重复的作品只存一份、记第一个词
    FakeClient.calls = []
    c5 = Ctx({"mode": "search", "keyword": "a\nb，a", "max_items": 5, "max_comments": 0})
    run(c5)
    by_kw = {}
    for it in c5.awemes():
        by_kw.setdefault(it["keyword"], []).append(it["item_key"])
    assert len(by_kw["a"]) == 5 and len(by_kw["b"]) == 5 and not set(by_kw["a"]) & set(by_kw["b"]), by_kw
    assert c5.checkpoint["kws"]["a"]["finished"] and c5.checkpoint["kws"]["b"]["finished"]
    # 断在第二个词：接着搜 b，不再搜 a
    FakeClient.calls = []
    cp = dict(c5.checkpoint)
    cp["kws"] = {"a": c5.checkpoint["kws"]["a"], "b": {"page_no": 0, "count": 0, "finished": False}}
    cp["done"] = by_kw["a"]
    c6 = Ctx({"mode": "search", "keyword": "a\nb，a", "max_items": 5, "max_comments": 0}, checkpoint=cp)
    run(c6)
    assert {x[1] for x in FakeClient.calls if x[0] == "search"} == {"b"}, FakeClient.calls

    # 6. 下载图片 / 视频：默认存封面和图片，all 时连视频；本地地址写进 *_local
    Ctx.media_calls = []
    c7 = Ctx({"mode": "detail", "aweme_urls": "https://www.douyin.com/video/888", "max_comments": 0,
              "download_media": True, "download_video": True})
    FakeClient.get_video_by_id_orig = FakeClient.get_video_by_id

    async def with_media(self, aid):
        return {"aweme_id": aid, "desc": "x", "statistics": {}, "video": {"cover": {"url_list": ["https://p/c.jpg"]},
                "play_addr": {"url_list": ["https://v/v.mp4"]}}, "music": {"play_url": {"url_list": ["https://m/m.mp3"]}}}
    FakeClient.get_video_by_id = with_media
    run(c7)
    FakeClient.get_video_by_id = FakeClient.get_video_by_id_orig
    d = c7.awemes()[0]["data"]
    assert Ctx.media_calls == [("douyin", "888", ["cover", "video"])], Ctx.media_calls
    assert d["cover_local"].endswith("cover.jpg") and d["video_local"] and d["music_url"] == "https://m/m.mp3", d
    c8 = Ctx({"mode": "detail", "aweme_urls": "https://www.douyin.com/video/889", "max_comments": 0})   # 默认不下载
    Ctx.media_calls = []
    run(c8)
    assert Ctx.media_calls == []
    c9 = Ctx({"mode": "detail", "aweme_urls": "https://www.douyin.com/video/890", "max_comments": 0, "download_media": True})
    FakeClient.get_video_by_id = with_media
    run(c9)                                                     # 只开图片：不下视频
    FakeClient.get_video_by_id = FakeClient.get_video_by_id_orig
    assert Ctx.media_calls == [("douyin", "890", ["cover"])], Ctx.media_calls

    # 5. 缺参数直接失败
    try:
        run(Ctx({"mode": "creator", "creator_urls": ""}))
        raise AssertionError("应该失败")
    except PluginError as e:
        assert "账号主页" in str(e)
    print("全部通过")


if __name__ == "__main__":
    test_all()
