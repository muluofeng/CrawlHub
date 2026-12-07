"""微信公众号采集测试（不联网：浏览器、后台接口、文章页都用假的）：
链接和后台列表解析、文章页解析（正常 / 要求验证 / 已删除）、后台接口返回码（频率限制、登录失效）、
公众号文章封顶和只采新发布的、名称对不上不乱猜、频率限制时保存进度并从断点继续、指定文章不需要登录、
账号检查、控制中心平台表同步（wechat_article）。

运行：.venv/bin/python tests/test_wechat.py
"""
import asyncio
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ.setdefault("CRAWLHUB_DATABASE_URL", f"sqlite:///{_tmp}/t.db")
os.environ.setdefault("CRAWLHUB_DATA_DIR", _tmp)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.sdk.browser as browser  # noqa: E402
import agent.plugins.wechat_search.client as wclient  # noqa: E402
from agent.plugins.wechat_search import helper  # noqa: E402
from agent.plugins.wechat_search import plugin as wechat  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from agent.sdk.throttle import Throttle  # noqa: E402

_sleep = asyncio.sleep


async def no_sleep(*_a, **_k):
    await _sleep(0)
asyncio.sleep = no_sleep
CALLS: list = []
BIZ = "MzA5MDAxMjY2MA=="
HOME = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=123456"


class Page:
    url = HOME
    html = ""

    async def evaluate(self, js):
        return "UA"

    async def content(self):
        return Page.html


class BCtx:
    pages = [Page()]

    async def cookies(self, urls=None):
        return [{"name": "slave_sid", "value": "s"}]


@contextlib.asynccontextmanager
async def fake_context(*a, **k):
    yield BCtx()


async def noop(*a, **k):
    return None
browser.persistent_context, browser.open_page = fake_context, noop


# ---------------- 假数据 ----------------
def link(mid, idx=1):
    return f"http://mp.weixin.qq.com/s?__biz={BIZ}&amp;mid={mid}&amp;idx={idx}&amp;sn=sn{mid}{idx}&amp;chksm=x#rd"


def publish(mid, n=1, **kw):
    """一次群发，带 n 篇文章；和真实返回一样，publish_info 是 JSON 字符串。"""
    return {"publish_type": 1, "publish_info": json.dumps({"sent_info": {"time": 1700000000 + mid}, "appmsgex": [
        {"aid": f"{mid}_{i}", "appmsgid": mid, "itemidx": i, "title": f"文章{mid}-{i}", "digest": "摘要", "link": link(mid, i),
         "cover": "https://mmbiz.qpic.cn/c.jpg", "create_time": 1700000000 + mid, "author_name": "小编", "item_show_type": 0, **kw}
        for i in range(1, n + 1)]})}


PUBLISHES = [publish(900 - i, 2 if i == 0 else 1) for i in range(12)]       # 12 次群发，第一次带 2 篇


def page_html(mid, idx=1, body="<p>第一段</p><p>第二段&amp;完</p><img data-src='https://mmbiz.qpic.cn/1.png'/>"):
    return f"""<html><head><meta property="og:title" content="网页标题"/><meta name="author" content="署名作者"/></head><body>
<h1 id="activity-name">文章{mid}-{idx}</h1><a id="js_name"> 测试公众号 </a>
<div id="js_content">{body}<script>x</script></div>
<script>var biz = "" || "{BIZ}"; var mid = "{mid}" || ""; var idx = "{idx}" || ""; var sn = "sn{mid}{idx}" || "";
var ct = "1700000123"; var nickname = htmlDecode("测试公众号"); var msg_title = '文章{mid}\\x26amp;{idx}'.html(false);
var msg_desc = htmlDecode("页面摘要"); var msg_cdn_url = "https://mmbiz.qpic.cn/cover.jpg"; var item_show_type = "0";</script></body></html>"""


VERIFY_HTML = "<html><body><div class='weui-msg'>环境异常</div><p>当前环境异常，完成验证后即可继续访问。</p><a>去验证</a></body></html>"
GONE_HTML = "<html><body><div class='weui-msg__title'>该内容已被发布者删除</div></body></html>"


class FakeClient(wclient.WechatClient):
    freq_at = None              # 第几次列表请求时返回频率限制

    async def update_cookies(self, *a):
        pass

    async def search_biz(self, query, begin=0, count=5):
        CALLS.append(("search", query))
        return {"list": [{"fakeid": "MzAxOTk5OTk5OQ==", "nickname": "测试公众号日报", "alias": "other"},
                         {"fakeid": BIZ, "nickname": "测试公众号", "alias": "test_gzh"}], "total": 2}

    async def list_articles(self, fakeid, begin=0, count=5):
        CALLS.append(("list", begin))
        if FakeClient.freq_at is not None and len([c for c in CALLS if c[0] == "list"]) == FakeClient.freq_at:
            raise wclient.FreqLimitError("ret=200013 freq control")
        return {"publish_page": json.dumps({"total_count": len(PUBLISHES), "publish_list": PUBLISHES[begin: begin + count]})}

    async def article_html(self, url):
        CALLS.append(("page", url))
        if "deleted" in url:
            return GONE_HTML, url
        if "verify" in url:
            return VERIFY_HTML, url
        info = helper.parse_article_url(url)
        return page_html(info["mid"] or "777", info["idx"] or "1"), url


REAL_CLIENT = wclient.WechatClient
wclient.WechatClient = FakeClient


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
        self.checkpoint = json.loads(json.dumps(d))

    def save_media(self, platform, key, files, referer="", ua="", max_mb=500):
        Ctx.media.append((platform, key, [n for n, u in files if u]))
        return {n: f"/media/{platform}/{key}/{n}" for n, u in files if u}

    def upload_artifact(self, kind, data, filename="file"):
        return "art"

    async def remote_verify(self, page, is_done, reason, timeout=600, interval=0.5):
        Page.url = "https://mp.weixin.qq.com/s/ok"          # 人工验证完成后页面回到文章

    def mark_complete(self, *a):
        pass

    def set_output(self, o):
        self.output = o


def run(ctx):
    asyncio.run(wechat.run(ctx, ctx.params))


def calls(kind):
    return [c for c in CALLS if c[0] == kind]


def test_helper():
    info = helper.parse_article_url(link(123, 2))
    assert info == {"biz": BIZ, "mid": "123", "idx": "2", "sn": "sn1232"}, info
    assert helper.parse_article_url("https://mp.weixin.qq.com/s/AbCdEf")["biz"] == ""
    assert helper.is_biz(BIZ) and not helper.is_biz("人民日报") and not helper.is_biz("rmrbwx")
    assert helper.norm_url("mp.weixin.qq.com/s/AbC#rd") == "https://mp.weixin.qq.com/s/AbC"
    arts, n, total = helper.parse_publish_page({"publish_page": json.dumps({"total_count": 12, "publish_list": [
        publish(5, 2), publish(4, is_deleted=True), {"publish_info": "坏的"}]})})
    assert (len(arts), n, total) == (2, 3, 12), (len(arts), n, total)               # 已删除的不要，坏的跳过，页数按群发次数算
    row = helper.article_row(arts[1], "", "号")
    assert row["article_id"] == f"{BIZ}_5_2" and row["article_url"] == f"https://mp.weixin.qq.com/s?__biz={BIZ}&mid=5&idx=2&sn=sn52"
    assert row["create_time"] == 1700000005 and row["account_name"] == "号" and "content" not in row, row
    art = helper.parse_article(page_html(88, 3), "https://mp.weixin.qq.com/s/short")
    assert art["state"] == "ok" and (art["biz"], art["mid"], art["idx"]) == (BIZ, "88", 3), art
    assert art["content"] == "第一段\n第二段&完" and art["image_list"] == "https://mmbiz.qpic.cn/1.png", art
    assert art["title"] == "文章88&3" and art["account_name"] == "测试公众号" and art["author"] == "署名作者", art
    assert art["create_time"] == 1700000123 and art["cover_url"].endswith("cover.jpg")
    assert helper.parse_article(VERIFY_HTML)["state"] == "verify"
    assert helper.parse_article("", "https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?x=1")["state"] == "verify"
    gone = helper.parse_article(GONE_HTML)
    assert gone["state"] == "gone" and "删除" in gone["reason"], gone
    assert helper.parse_article("<html><body>啥也没有</body></html>")["state"] == "unknown"
    assert wclient.pick_account([{"nickname": "甲乙"}, {"nickname": "甲", "alias": "Jia"}], "jia")["nickname"] == "甲"
    assert wclient.pick_account([{"nickname": "甲乙"}], "甲") is None


def test_client_codes():
    """后台接口的返回码：0 正常、200013 频率限制、200003 登录失效、其他是普通错误；没有 token 算未登录；每次调用都计入节流。"""
    class Resp:
        status_code, text = 200, ""

        def __init__(self, data):
            self._d = data

        def json(self):
            return self._d

    class Th:
        n = 0

        async def wait(self):
            Th.n += 1

    class C(REAL_CLIENT):
        ret = 0
        sent = None

        async def request(self, method, url, follow=False, **kw):
            C.sent = (url, kw["params"], kw["headers"])
            return Resp({"base_resp": {"ret": C.ret, "err_msg": "m"}, "list": [1]})
    c = C({"User-Agent": "UA", "Cookie": "a=1"}, None, throttle=Th())
    try:
        asyncio.run(c.search_biz("x"))
        raise AssertionError
    except wclient.LoginExpired:
        pass
    assert c.set_token(HOME) == "123456" and c.set_token("https://mp.weixin.qq.com/") == ""
    c.set_token(HOME)
    assert asyncio.run(c.list_articles(BIZ, 5))["list"] == [1]
    url, p, h = C.sent
    assert url.endswith("/cgi-bin/appmsgpublish") and (p["fakeid"], p["begin"], p["token"], p["f"]) == (BIZ, 5, "123456", "json")
    assert h["Cookie"] == "a=1" and "token=123456" in h["Referer"] and Th.n == 1
    for ret, exc in ((200013, wclient.FreqLimitError), (200003, wclient.LoginExpired), (64004, wclient.DataFetchError)):
        C.ret = ret
        try:
            asyncio.run(c.search_biz("x"))
            raise AssertionError(ret)
        except exc:
            pass


def test_creator():
    # 1. 按名称：挑名称完全一样的那个；封顶 8 篇（第一次群发带 2 篇，翻 2 页）；正文和图片来自文章页
    CALLS.clear()
    c1 = Ctx({"mode": "creator", "creator_urls": "测试公众号", "max_items": 8, "only_new": False, "download_media": True})
    Ctx.media = []
    run(c1)
    assert len(c1.items) == 8 and calls("list") == [("list", 0), ("list", 5)], (len(c1.items), CALLS)
    it = c1.items[0]
    assert (it["platform"], it["item_type"], it["item_key"], it["keyword"]) == ("wechat", "article", f"{BIZ}_900_1", "公众号:测试公众号")
    d = it["data"]
    assert d["content"] == "第一段\n第二段&完" and d["title"] == "文章900-1" and d["author"] == "小编" and d["account_name"] == "测试公众号"
    assert d["cover_local"] and d["images_local"] and Ctx.media[0] == ("wechat", f"{BIZ}/900_1", ["cover", "img_01"])
    assert c1.items[1]["item_key"] == f"{BIZ}_900_2" and c1.output["account"]["logged_in"]
    assert len(calls("page")) == 8 and "__biz=" in calls("page")[0][1] and "&amp;" not in calls("page")[0][1]
    # 2. 只采新发布的：新发一篇后再跑，只翻第一页就停
    PUBLISHES.insert(0, publish(999))
    CALLS.clear()
    c2 = Ctx({"mode": "creator", "creator_urls": "test_gzh", "max_items": 100}, seen=c1.seen)
    run(c2)
    assert calls("list") == [("list", 0)] and c2.last_new == [f"{BIZ}_999_1"], (CALLS, c2.last_new)
    PUBLISHES.pop(0)
    # 3. 名称对不上：不乱猜，记告警；用文章链接认公众号（不调搜索）；不抓正文时不打开文章页
    CALLS.clear()
    c3 = Ctx({"mode": "creator", "creator_urls": f"测试\nhttps://mp.weixin.qq.com/s/short", "max_items": 3, "only_new": False,
              "fetch_content": False})
    run(c3)
    assert [a[0] for a in c3.alerts] == ["not_found"] and "测试公众号日报" in c3.alerts[0][1], c3.alerts
    assert len(c3.items) == 3 and len(calls("search")) == 1 and len(calls("page")) == 1, CALLS      # 那 1 次是认公众号用的
    assert "content" not in c3.items[0]["data"] and c3.items[0]["keyword"] == "公众号:测试公众号"
    try:
        run(Ctx({"mode": "creator", "creator_urls": ""}))
        raise AssertionError
    except PluginError as e:
        assert "公众号" in str(e)


def test_freq_limit_resume():
    """第 2 页遇到频率限制：以 daily_limit 失败、进度已保存；带着断点再跑，从第 2 页接着翻，不重复存。"""
    CALLS.clear()
    FakeClient.freq_at = 2
    c = Ctx({"mode": "creator", "creator_urls": BIZ, "max_items": 9, "only_new": False})
    try:
        run(c)
        raise AssertionError
    except PluginError as e:
        assert e.error_type == "daily_limit" and "200013" in str(e), e
    finally:
        FakeClient.freq_at = None
    assert len(c.items) == 6 and c.checkpoint["creators"][BIZ]["begin"] == 5 and not calls("search"), c.checkpoint
    CALLS.clear()
    c2 = Ctx({"mode": "creator", "creator_urls": BIZ, "max_items": 9, "only_new": False}, checkpoint=c.checkpoint)
    run(c2)
    assert calls("list") == [("list", 5)] and len(c2.items) == 3, (CALLS, len(c2.items))
    assert not {i["item_key"] for i in c.items} & {i["item_key"] for i in c2.items}
    assert c2.items[0]["keyword"] == "公众号:测试公众号"                  # 用 biz 填的：名称从文章页补上


def test_detail_and_verify():
    # 指定文章：不需要登录（地址里没有 token 也能跑）、不调后台接口；删除的、认不出的记告警
    CALLS.clear()
    Page.url = "https://mp.weixin.qq.com/"
    try:
        c = Ctx({"mode": "detail", "article_urls": f"http://mp.weixin.qq.com/s?__biz={BIZ}&mid=55&idx=2&sn=abc#rd\nhttps://mp.weixin.qq.com/s/deleted\n乱写", "guest_mode": True})
        run(c)
        assert [i["item_key"] for i in c.items] == [f"{BIZ}_55_2"] and c.items[0]["data"]["content"], c.items
        assert c.items[0]["keyword"] == "指定文章" and c.output is None and not calls("list") and not calls("search")
        assert [a[0] for a in c.alerts] == ["not_found", "fetch_error"], c.alerts
        # httpx 被要求验证：改用浏览器打开，转人工验证后拿到正文
        Page.html = page_html(66)
        c2 = Ctx({"mode": "detail", "article_urls": "https://mp.weixin.qq.com/s/verify"})
        run(c2)
        assert [i["item_key"] for i in c2.items] == [f"{BIZ}_66_1"], c2.items
        # 账号检查：没登录时只上报，不弹扫码
        c3 = Ctx({"_action": "check"})
        run(c3)
        assert c3.output["account"]["logged_in"] is False and not c3.items
    finally:
        Page.url = HOME
    c4 = Ctx({"_action": "check"})
    run(c4)
    assert c4.output["account"]["logged_in"] is True and c4.output["account"]["platform"] == "wechat"


def test_server_table():
    from server.db import SessionLocal, init_db, utcnow
    from server.models import Node, Task, WechatArticle
    from server.services import dispatch, notify
    from server import stores
    notify._pool.submit = lambda fn, *a: None
    init_db()
    db = SessionLocal()
    node = Node(name="wx-n", token_hash="wx-h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
                plugins={"echo": {"name": "echo", "slot": "none"}}, slots={"browser": 3})
    task = Task(name="wx-t", plugin="echo", params={})
    db.add_all([node, task])
    db.commit()
    dispatch.trigger_task(db, task)
    at, _ = dispatch.claim(db, node, {"browser": 3})
    arts, _, _ = helper.parse_publish_page({"publish_page": json.dumps({"publish_list": [publish(7)]})})
    row = helper.article_row(arts[0], BIZ, "测试公众号")
    full = helper.merge_page(row, helper.parse_article(page_html(7)))
    item = {"platform": "wechat", "item_type": "article", "item_key": row["article_id"], "keyword": "公众号:测试公众号"}
    dispatch.save_items(db, at, [{**item, "data": full}])
    a = db.query(WechatArticle).one()
    assert (a.article_id, a.biz, a.idx, a.account_name, a.create_time) == (f"{BIZ}_7_1", BIZ, 1, "测试公众号", 1700000007)
    assert a.content == "第一段\n第二段&完" and a.source_keyword == "公众号:测试公众号"
    dispatch.save_items(db, at, [{**item, "data": row}])               # 最近采过、这次只有列表信息：正文不能被清掉
    db.expire_all()
    assert db.query(WechatArticle).one().content == "第一段\n第二段&完"
    s = stores.get("wechat")
    assert s.meta()["ui"]["metrics"] == [] and s.list_contents(db)["total"] == 1
    assert s.export_xlsx(db) and "测试公众号" in s.export_csv(db, "content")


def test_all():
    test_helper()
    test_client_codes()
    test_creator()
    test_freq_limit_resume()
    test_detail_and_verify()
    test_server_table()
    print("全部通过")


if __name__ == "__main__":
    test_all()
