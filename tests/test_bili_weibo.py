"""B 站、微博采集测试（不联网：浏览器和平台接口都用假的）：
多关键词各自封顶去重、主页只采新发布的、指定内容、评论 / 回复封顶和置顶评论、长微博全文、下载开关、缺参数；
控制中心平台表同步（bilibili_video / weibo_note 及评论表）。

运行：.venv/bin/python tests/test_bili_weibo.py
"""
import asyncio
import contextlib
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
import agent.plugins.bili_search.client as bclient  # noqa: E402
import agent.plugins.bili_search.login as blogin  # noqa: E402
import agent.plugins.weibo_search.client as wclient  # noqa: E402
import agent.plugins.weibo_search.login as wlogin  # noqa: E402
from agent.plugins.bili_search import plugin as bili  # noqa: E402
from agent.plugins.weibo_search import plugin as weibo  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from agent.sdk.throttle import Throttle  # noqa: E402

_sleep = asyncio.sleep


async def no_sleep(*_a, **_k):
    await _sleep(0)
asyncio.sleep = no_sleep
CALLS: list = []


class Page:
    url = "https://x/"

    async def evaluate(self, js):
        return "UA"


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
blogin.needs_verify = wlogin.needs_verify = no


# ---------------- 假 B 站 ----------------
SPACE = [{"aid": 900 - i, "bvid": f"BV{900 - i:010d}", "title": f"投稿{i}", "author": "UP甲", "mid": 7, "comment": 1,
          "created": 1700000000 - i} for i in range(40)]


class FakeBili(bclient.BiliClient):
    def __init__(self, *a, **k):
        self.throttle = None

    async def update_cookies(self, *a):
        pass

    async def pong(self):
        return True

    async def nav(self):
        return {"isLogin": True, "uname": "我", "mid": 1}

    async def search(self, kw, page=1, order="", begin=0, end=0):
        CALLS.append(("search", kw, page))
        base = {"a": 0, "b": 3}[kw]
        return {"numPages": 50, "result": [{"type": "video", "aid": 100 + base + (page - 1) * 5 + i, "bvid": "", "title": f"<em>{kw}</em>",
                                            "play": "12", "review": 0} for i in range(5)]}

    async def video_detail(self, aid="", bvid=""):
        CALLS.append(("detail", aid or bvid))
        if bvid == "BV0000000404":
            raise bclient.DataFetchError("code -404 啥都木有")
        a = aid or "777"
        return {"View": {"aid": int(a), "bvid": bvid or f"BV{int(a):010d}", "title": f"视频{a}", "pubdate": 1, "duration": 61,
                         "cid": 5, "pic": "//i0/c.jpg", "owner": {"mid": 7, "name": "UP甲", "face": "//f.jpg"},
                         "stat": {"view": 9, "reply": 2, "coin": 3, "like": 4}}, "Card": {"card": {"fans": 100}},
                "Tags": [{"tag_name": "美食"}]}

    async def creator_videos(self, mid, pn=1, ps=30):
        CALLS.append(("space", pn))
        return {"list": {"vlist": SPACE[(pn - 1) * 30: pn * 30]}, "page": {"count": len(SPACE)}}

    async def play_url(self, aid, cid):
        return {"durl": [{"url": "https://v/1.mp4"}]}

    async def get_all_comments(self, aid, max_count, with_sub, callback, start_next=0, start_roots=0, on_progress=None, max_sub=0):
        CALLS.append(("comments", aid))
        await callback([{"rpid": int(aid) * 10, "content": {"message": "好"}, "member": {"mid": 3, "uname": "路人"}}], "")
        return 1


# ---------------- 假微博 ----------------
def mblog(i, **kw):
    return {"id": str(5000 + i), "text": f"第{i}条 #话题#", "created_at": "Sun Nov 09 10:00:00 +0800 2026", "comments_count": 1,
            "user": {"id": 9, "screen_name": "博主乙", "followers_count": "1.2万"}, **kw}


USER_NOTES = [mblog(0, isTop=1)] + [mblog(i) for i in range(1, 26)]


class FakeWeibo(wclient.WeiboClient):
    def __init__(self, *a, **k):
        self.throttle = None

    async def update_cookies(self, *a):
        pass

    async def pong(self):
        return True

    async def config(self):
        return {"login": True, "uid": "1"}

    async def user_index(self, uid):
        return {"userInfo": {"screen_name": "博主乙" if uid == "9" else "我"}, "tabsInfo": {"tabs": [{"tab_type": "weibo", "containerid": f"107603{uid}"}]}}

    async def search(self, kw, page=1, stype="1"):
        CALLS.append(("wsearch", kw, page))
        base = {"x": 0, "y": 2}[kw]
        return {"cards": [{"card_group": [{"card_type": 9, "mblog": mblog(100 + base + (page - 1) * 4 + i)} for i in range(4)]}],
                "cardlistInfo": {"page": page + 1}}

    async def long_text(self, nid):
        CALLS.append(("long", nid))
        return "这是很长很长的全文"

    async def user_notes(self, uid, container, since_id=""):
        s = int(since_id or 0)
        CALLS.append(("wuser", s))
        page = USER_NOTES[s: s + 10]
        return {"cards": [{"card_type": 9, "mblog": m} for m in page], "cardlistInfo": {"since_id": str(s + 10) if s + 10 < len(USER_NOTES) else ""}}

    async def note_detail(self, nid):
        CALLS.append(("wdetail", nid))
        return {} if nid == "404404404404" else mblog(7, id=nid, isLongText=True, pics=[{"large": {"url": "https://p/1.jpg"}}])

    async def get_all_comments(self, nid, max_count, with_sub, callback, start=None, on_progress=None, max_sub=0):
        CALLS.append(("wcomments", nid))
        await callback([{"id": int(nid) * 10, "text": "<a>赞</a>", "user": {"id": 3, "screen_name": "路人"}}], "")
        return 1


REAL_BILI, REAL_WEIBO = bclient.BiliClient, wclient.WeiboClient
bclient.BiliClient = FakeBili
wclient.WeiboClient = FakeWeibo


class Ctx:
    headless = True
    media: list = []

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

    def save_media(self, platform, key, files, referer="", ua="", max_mb=500):
        Ctx.media.append((platform, key, [n for n, u in files if u]))
        return {n: f"/media/{platform}/{key}/{n}" for n, u in files if u}

    def mark_complete(self, *a):
        pass

    def set_output(self, o):
        self.output = o

    def of(self, t):
        return [i for i in self.items if i["item_type"] == t]


def run(mod, ctx):
    asyncio.run(mod.run(ctx, ctx.params))


def calls(kind):
    return [c for c in CALLS if c[0] == kind]


def test_bili():
    # 1. 多关键词：各自封顶、去重，默认补详情（拿到投币、标签、粉丝数）
    CALLS.clear()
    c = Ctx({"mode": "search", "keyword": "a\nb", "max_items": 6, "max_comments": 0})
    run(bili, c)
    by = {}
    for it in c.of("video"):
        by.setdefault(it["keyword"], []).append(it["item_key"])
    assert len(by["a"]) == 6 and len(by["b"]) == 6 and not set(by["a"]) & set(by["b"]), by
    d = c.of("video")[0]["data"]
    assert d["coin_count"] == 3 and d["tags"] == "美食" and d["follower_count"] == 100 and "_cid" not in d, d
    # 2. UP 主主页：封顶 35（翻两页）、只采新发布的
    CALLS.clear()
    c1 = Ctx({"mode": "creator", "creator_urls": "https://space.bilibili.com/7", "max_items": 35, "fetch_detail": False, "max_comments": 20})
    run(bili, c1)
    assert len(c1.of("video")) == 35 and calls("space") == [("space", 1), ("space", 2)] and c1.of("video")[0]["keyword"] == "主页:UP甲"
    assert len(calls("comments")) == 35
    SPACE.insert(0, {"aid": 999, "bvid": "BV0000000999", "title": "新投稿", "author": "UP甲", "mid": 7, "comment": 1})
    CALLS.clear()
    c2 = Ctx({"mode": "creator", "creator_urls": "7", "max_items": 100, "only_new": True, "fetch_detail": False, "max_comments": 20},
             seen=c1.seen)
    run(bili, c2)
    assert calls("space") == [("space", 1)] and [x[1] for x in calls("comments")] == ["999"], CALLS
    # 3. 指定视频：BV 号、av 号；不存在的记告警；认不出的记告警；下载封面 + 视频
    CALLS.clear()
    Ctx.media = []
    c3 = Ctx({"mode": "detail", "video_urls": "https://www.bilibili.com/video/BV1dwuKzmE26/\nav123\nBV0000000404\n乱写",
              "max_comments": 0, "download_media": True, "download_video": True})
    run(bili, c3)
    assert [i["data"]["bvid"] for i in c3.of("video")] == ["BV1dwuKzmE26", "BV0000000123"], [i["data"] for i in c3.of("video")]
    assert [a[0] for a in c3.alerts] == ["not_found", "fetch_error"], c3.alerts
    assert Ctx.media[0][2] == ["cover", "video"] and c3.of("video")[0]["data"]["video_local"]
    try:
        run(bili, Ctx({"mode": "creator", "creator_urls": ""}))
        raise AssertionError
    except PluginError as e:
        assert "UP主主页" in str(e)


def test_bili_comments_client():
    """评论：第一页置顶放最前、一级封顶、回复封顶、断点进度回调。"""
    class C(REAL_BILI):
        def __init__(self):
            self.throttle = None
            self.sub_calls = []

        async def comments(self, aid, next_=0):
            page = [{"rpid": next_ * 100 + i, "rcount": 30} for i in range(3)]
            return {"cursor": {"next": next_ + 1, "is_end": next_ >= 3}, "replies": page,
                    "top": {"upper": {"rpid": 999, "rcount": 0}} if next_ == 0 else None}

        async def sub_comments(self, aid, root, pn=1, ps=20):
            self.sub_calls.append((root, pn))
            return {"replies": [{"rpid": int(root) * 1000 + pn * 100 + i} for i in range(20)], "page": {"count": 30}}
    got, prog = [], []

    async def cb(items, root):
        got.append((root, [x["rpid"] for x in items]))
    cl = C()
    n = asyncio.run(cl.get_all_comments("1", 5, True, cb, on_progress=lambda a, b: prog.append((a, b)), max_sub=25))
    assert got[0] == ("", [999, 0, 1, 2]) and prog == [(1, 4), (2, 5)], (got[:2], prog)      # 置顶 + 第一页 3 条，再补 1 条到 5
    assert n == 5 + 4 * 25 and len(cl.sub_calls) == 8, (n, cl.sub_calls)     # 4 条有回复的一级评论，每条翻 2 页凑 25 条


def test_weibo():
    # 1. 多关键词：封顶、去重、长微博不会被默认判长（列表里没 isLongText）
    CALLS.clear()
    c = Ctx({"mode": "search", "keyword": "x\ny", "max_items": 5, "max_comments": 0})
    run(weibo, c)
    by = {}
    for it in c.of("note"):
        by.setdefault(it["keyword"], []).append(it["item_key"])
    assert len(by["x"]) == 5 and len(by["y"]) == 5 and not set(by["x"]) & set(by["y"]), by
    d = c.of("note")[0]["data"]
    assert d["topics"] == "话题" and d["follower_count"] == 12000 and d["create_time"] and d["note_type"] == "text", d
    # 2. 博主主页：封顶、只采新发布的（置顶不算）
    CALLS.clear()
    c1 = Ctx({"mode": "creator", "creator_urls": "https://weibo.com/u/9", "max_items": 15, "max_comments": 20})
    run(weibo, c1)
    assert len(c1.of("note")) == 15 and calls("wuser") == [("wuser", 0), ("wuser", 10)] and c1.of("note")[0]["keyword"] == "主页:博主乙"
    USER_NOTES.insert(1, mblog(99))
    CALLS.clear()
    c2 = Ctx({"mode": "creator", "creator_urls": "9", "max_items": 100, "only_new": True, "max_comments": 20}, seen=c1.seen)
    run(weibo, c2)
    assert calls("wuser") == [("wuser", 0)] and [x[1] for x in calls("wcomments")] == ["5099"], CALLS
    # 3. 指定微博：长微博取全文、图片下载；不存在的记告警
    CALLS.clear()
    Ctx.media = []
    c3 = Ctx({"mode": "detail", "note_urls": "https://m.weibo.cn/detail/4999999999999\n404404404404\nhttps://weibo.com/rmrb",
              "max_comments": 0, "download_media": True})
    run(weibo, c3)
    d = c3.of("note")[0]["data"]
    assert d["content"] == "这是很长很长的全文" and d["note_type"] == "image" and d["images_local"], d
    assert [a[0] for a in c3.alerts] == ["not_found", "fetch_error"], c3.alerts
    assert Ctx.media[0][2] == ["cover", "img_01"]


def test_weibo_comments_client():
    """评论：内嵌回复 + hotFlowChild 翻页，回复封顶，一级封顶，断点进度。"""
    class C(REAL_WEIBO):
        def __init__(self):
            self.throttle = None
            self.child = []

        async def comments(self, nid, max_id=0, max_id_type=0):
            return {"data": [{"id": max_id * 10 + i, "total_number": 9, "comments": [{"id": 7000 + i}, {"id": 7100 + i}]} for i in range(3)],
                    "max_id": max_id + 1, "max_id_type": 0}

        async def sub_comments(self, cid, max_id=0):
            self.child.append((cid, max_id))
            return {"data": [{"id": int(cid) * 100 + max_id * 10 + i} for i in range(3)], "max_id": max_id + 1}
    got, prog = [], []

    async def cb(items, root):
        got.append((root, len(items)))
    cl = C()
    n = asyncio.run(cl.get_all_comments("1", 4, True, cb, on_progress=lambda p: prog.append(p), max_sub=5))
    assert n == 4 + 4 * 5 and prog == [[1, 0, 3], [2, 0, 4]], (n, prog)
    assert all(r == "" or c <= 5 for r, c in got)


def test_server_tables():
    from server.db import SessionLocal, init_db, utcnow
    from server.models import BiliVideo, BiliVideoComment, Node, Task, WeiboNote, WeiboNoteComment
    from server.services import dispatch, notify
    from agent.plugins.bili_search.helper import comment_row as bc, video_from_detail
    from agent.plugins.weibo_search.helper import comment_row as wc, note_row
    notify._pool.submit = lambda fn, *a: None
    init_db()
    db = SessionLocal()
    node = Node(name="n", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
                plugins={"bili_search": {"name": "bili_search", "slot": "browser"}}, slots={"browser": 3})
    task = Task(name="t", plugin="bili_search", params={})
    db.add_all([node, task])
    db.commit()
    dispatch.trigger_task(db, task)
    at, _ = dispatch.claim(db, node, {"browser": 3})
    v = {k: x for k, x in video_from_detail(asyncio.run(FakeBili().video_detail(aid="5"))).items() if not k.startswith("_")}
    n = {k: x for k, x in note_row(mblog(1)).items() if not k.startswith("_")}
    dispatch.save_items(db, at, [
        {"platform": "bili", "item_type": "video", "item_key": v["video_id"], "keyword": "k", "data": v},
        {"platform": "bili", "item_type": "comment", "item_key": "c1", "data": bc("5", {"rpid": "c1", "content": {"message": "hi"},
                                                                                         "reply_control": {"location": "IP属地：上海"}}, "")},
        {"platform": "weibo", "item_type": "note", "item_key": n["note_id"], "keyword": "k", "data": n},
        {"platform": "weibo", "item_type": "comment", "item_key": "w1", "data": wc(n["note_id"], {"id": "w1", "text": "<b>好</b>",
                                                                                                 "source": "来自北京"}, "")},
    ])
    bv, bcm = db.query(BiliVideo).one(), db.query(BiliVideoComment).one()
    wn, wcm = db.query(WeiboNote).one(), db.query(WeiboNoteComment).one()
    assert (bv.video_id, bv.coin_count, bv.follower_count, bv.source_keyword) == ("5", 3, 100, "k")
    assert (bcm.video_id, bcm.ip_location) == ("5", "上海")
    assert (wn.note_id, wn.follower_count, wn.topics) == ("5001", 12000, "话题")
    assert (wcm.content, wcm.ip_location) == ("好", "北京")
    from server import stores
    assert stores.get("bili").meta() and stores.get("weibo").meta()


def test_all():
    test_bili()
    test_bili_comments_client()
    test_weibo()
    test_weibo_comments_client()
    test_server_tables()
    print("全部通过")


if __name__ == "__main__":
    test_all()
