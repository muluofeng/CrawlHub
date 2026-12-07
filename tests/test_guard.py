"""省请求、防封号测试（不联网）：
评论门槛（和最多评论数联合）、最近采过的跳过（跨任务）、平台级熔断、采集时段、新账号逐步加额度、共用出口提醒、游客访问不占账号。

运行：.venv/bin/python tests/test_guard.py
"""
import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_bili_weibo as tb  # noqa: E402  （复用它的假浏览器、假 B站和测试数据库）

from agent.sdk.gate import CommentGate, to_num  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Account, Node, Run, Task  # noqa: E402
from server.services import accounts, dispatch, fetch_marks, guard, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None


def test_gate():
    assert to_num("1.2万") == 12000 and to_num("3,456") == 3456 and to_num("2k") == 2000 and to_num(None) is None
    assert to_num("暂无") is None and to_num(7) == 7
    g = CommentGate({}, 20)
    assert g.allow(0, 0) and not g.on                                       # 没设门槛：都抓
    g = CommentGate({"comment_min_comments": 10}, 20)
    assert not g.allow(5, 999) and g.allow(10, 0) and g.allow(None, 0)      # 只看评论数；拿不到评论数照抓
    g = CommentGate({"comment_min_comments": 10, "comment_min_likes": "100"}, 20)
    assert g.allow(3, 200) and g.allow(30, 1) and not g.allow(3, 50)        # 任一个
    assert g.allow(None, 200) and not g.allow(None, 50)                     # 评论数拿不到：只看点赞
    g = CommentGate({"comment_min_comments": 10, "comment_min_likes": 100, "comment_gate_logic": "all"}, 20)
    assert not g.allow(30, 1) and g.allow(30, "1.2万") and g.skipped == 1    # 两个都要
    assert "评论数 ≥ 10 且 点赞数 ≥ 100" in g.describe() and "1 条" in g.summary()
    assert CommentGate({"comment_min_likes": 5}, 0).describe() == "不抓评论"
    # 指定的内容：门槛不起作用
    assert CommentGate({"comment_min_comments": 10, "comment_gate_mode": "value"}, 20, "detail").allow(0, 0)
    assert CommentGate({"comment_gate_mode": "rank"}, 20, "detail").allow(0, 0, "x") is True
    # 旧任务没有 comment_gate_mode：填了门槛就是按数值
    assert CommentGate({"comment_min_likes": 5}, 20).kind == "value" and CommentGate({}, 20).kind == "all"


def test_rank_gate():
    g = CommentGate({"comment_gate_mode": "rank", "comment_rank_top": "30%"}, 20)
    assert g.waiting and g.allow(1, 1, "a") is None                         # 列表没翻完：先不定
    cands = {f"a{i}": (i, i * 10, "词A") for i in range(10)}                # 词A：10 条，取 3 条
    cands |= {"b1": (1, 1, "词B"), "b2": (0, 0, "词B")}                     # 冷门的词B：2 条，至少取 1 条
    note = g.pick(cands)
    assert g.picked == {"a9", "a8", "a7", "b1"} and "12 条里挑出 4 条" in note, (g.picked, note)
    assert g.allow(9, 90, "a9") is True and g.allow(0, 0, "a1") is False and g.skipped == 1 and not g.waiting
    g = CommentGate({"comment_gate_mode": "rank", "comment_rank_top": "2"}, 20)
    g.pick({"x": ("1万", None, ""), "y": (None, "500", ""), "z": (3, 3, "")})
    assert g.picked == {"x", "y"}                                          # 前 2 个，"1万" 认得
    g = CommentGate({"comment_gate_mode": "rank"}, 20)
    g.pick({"x": (None, None, ""), "y": (None, None, "")})
    assert g.picked == {"x", "y"}                                          # 一个指标都拿不到：全抓
    g = CommentGate({"comment_gate_mode": "rank", "comment_rank_top": "50%"}, 20)
    g.pick({"x": (1, 1, "k")}, {"k": 4})                                   # 一共 4 条（有的已经不在候选里）→ 取 2
    assert g.picked == {"x"}
    # 只保存点赞够数的评论
    g = CommentGate({"comment_keep_min_likes": 5}, 20)
    assert g.keep(5) and g.keep("1.2万") and g.keep(None) and not g.keep(4) and g.dropped == 1
    assert "只保存点赞 ≥ 5 的评论" in g.describe() and "1 条评论点赞不够" in g.summary()
    assert "前 30% 才抓" in CommentGate({"comment_gate_mode": "rank"}, 20).describe()


def test_bili_rank():
    """按排名：列表翻完才抓评论，只给点赞最高的抓；评论按点赞筛着存。"""
    orig = tb.FakeBili.video_detail

    async def detail(self, aid="", bvid=""):
        r = await orig(self, aid, bvid)
        r["View"]["stat"]["like"] = int(aid or 0)                          # 点赞数 = aid：100～104
        return r
    tb.FakeBili.video_detail = detail
    try:
        tb.CALLS.clear()
        c = tb.Ctx({"mode": "search", "keyword": "a", "max_items": 5, "max_comments": 20,
                    "comment_gate_mode": "rank", "comment_rank_top": "40%", "comment_keep_min_likes": 1})
        tb.run(tb.bili, c)
        kinds = [x[0] for x in tb.CALLS if x[0] in ("detail", "comments")]
        assert kinds == ["detail"] * 5 + ["comments"] * 2, tb.CALLS           # 先翻完列表，再抓评论
        assert sorted(x[1] for x in tb.calls("comments")) == ["103", "104"], tb.CALLS
        assert c.of("comment") == []                                       # 假评论没有点赞：都没存
        assert any("挑出 2 条抓评论" in m for m in c.logs) and any("2 条评论点赞不够" in m for m in c.logs), c.logs
    finally:
        tb.FakeBili.video_detail = orig


class RecentCtx(tb.Ctx):
    """会查 / 记「最近采过」的 Ctx（真 Ctx 走控制中心接口，这里用内存）。"""
    marks: dict = {}

    def recent_fetched(self, platform, keys, days):
        return {k: v for k, v in RecentCtx.marks.items() if k in keys}

    def mark_fetched(self, platform, keys, saved=False, comments=False):
        for k in keys:
            m = RecentCtx.marks.setdefault(k, {"saved": False, "comments": False})
            m["saved"] |= saved
            m["comments"] |= comments


def test_bili_gate_and_recent():
    # 1. 评论门槛：假 B站详情里评论 2、点赞 4
    for params, want in (({"comment_min_comments": 3}, 0), ({"comment_min_likes": 3}, 5),
                         ({"comment_min_comments": 3, "comment_min_likes": 3}, 5),
                         ({"comment_min_comments": 3, "comment_min_likes": 3, "comment_gate_logic": "all"}, 0)):
        tb.CALLS.clear()
        c = tb.Ctx({"mode": "search", "keyword": "a", "max_items": 5, "max_comments": 20, **params})
        tb.run(tb.bili, c)
        assert len(tb.calls("comments")) == want, (params, tb.calls("comments"))
        if want == 0:
            assert any("评论门槛跳过了 5 条" in m for m in c.logs), c.logs[-1]

    # 2. 最近采过的跳过：第一次全抓并记下；第二次（换个任务、同一批视频）不再请求详情和评论
    RecentCtx.marks = {}
    tb.CALLS.clear()
    tb.run(tb.bili, RecentCtx({"mode": "search", "keyword": "a", "max_items": 5, "max_comments": 20}))
    assert len(tb.calls("detail")) == 5 and len(tb.calls("comments")) == 5
    assert len(RecentCtx.marks) == 5 and all(m["saved"] and m["comments"] for m in RecentCtx.marks.values())
    tb.CALLS.clear()
    c2 = RecentCtx({"mode": "search", "keyword": "a", "max_items": 5, "max_comments": 20})
    tb.run(tb.bili, c2)
    assert tb.calls("detail") == [] and tb.calls("comments") == [], tb.CALLS
    assert len(c2.of("video")) == 5                                       # 照样记进这个任务的结果
    assert any("5 条最近采过" in m and "5 条的评论最近抓过" in m for m in c2.logs), c2.logs[-1]
    # 选「不跳过」：照常全抓
    tb.CALLS.clear()
    tb.run(tb.bili, RecentCtx({"mode": "search", "keyword": "a", "max_items": 5, "max_comments": 20, "skip_recent_days": "0"}))
    assert len(tb.calls("detail")) == 5 and len(tb.calls("comments")) == 5
    # 指定视频：用户点名要的，不跳过
    tb.CALLS.clear()
    RecentCtx.marks["777"] = {"saved": True, "comments": True}
    tb.run(tb.bili, RecentCtx({"mode": "detail", "video_urls": "av777", "max_comments": 20}))
    assert tb.calls("detail") and tb.calls("comments"), tb.CALLS


def test_account_usage_at_finish():
    """账号上报在登录检查后（还没采集），结束时要换成最新的今日请求数（以前一直停在采集前的数）。"""
    from types import SimpleNamespace
    from agent.sdk.account import report
    from agent.sdk.context import Context

    class Th:
        n, daily_limit = 0, 800

        def today_count(self):
            return self.n
    th = Th()
    ctx = SimpleNamespace(params={"_profile": "douyin"}, output=None)
    ctx.set_output = lambda o: setattr(ctx, "output", o)
    report(ctx, "douyin", True, "我", throttle=th)
    assert ctx.output["account"]["today_requests"] == 0
    th.n = 34                                                              # 采集发了 34 次请求
    Context._refresh_account_usage(ctx)
    assert ctx.output["account"]["today_requests"] == 34


def test_requests_cross_day():
    """今日请求数过了 0 点、还没再上报时按 0 算（显示和挑号都是）。"""
    a = Account(today_requests=500)
    assert accounts.requests_today(a) == 500                               # 旧数据没有日期：照用
    accounts.set_requests(a, 34)
    assert accounts.requests_today(a) == 34 and a.requests_date == accounts.today()
    a.requests_date = "2000-01-01"
    assert accounts.requests_today(a) == 0


def test_fetch_marks_service():
    init_db()
    db = SessionLocal()
    assert fetch_marks.recent(db, "bili", ["1", "2"], 3) == {}
    fetch_marks.mark(db, "bili", ["1", "2", "2"], saved=True)
    fetch_marks.mark(db, "bili", ["1"], comments=True)
    db.commit()
    got = fetch_marks.recent(db, "bili", ["1", "2", "3"], 3)
    assert got == {"1": {"saved": True, "comments": True}, "2": {"saved": True, "comments": False}}, got
    assert fetch_marks.recent(db, "weibo", ["1"], 3) == {}                 # 按平台分开
    from server.models import ContentFetch
    for r in db.query(ContentFetch).all():                                 # 4 天前采的：3 天窗口外
        r.saved_at = r.comments_at = utcnow() - timedelta(days=4)
    db.commit()
    assert fetch_marks.recent(db, "bili", ["1"], 3) == {} and fetch_marks.recent(db, "bili", ["1"], 7)
    db.close()


def setup_platform(db, name="mac2"):
    meta = {"name": "bili_search", "slot": "browser", "account_platform": "bili", "default_daily_limit": 1000}
    node = Node(name=name, token_hash="h" + name, enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
                plugins={"bili_search": meta}, slots={"browser": 5})
    task = Task(name="B站", plugin="bili_search", params={"keyword": "a"}, run_mode="random")
    db.add_all([node, task])
    db.commit()
    accs = []
    for prof in ("bili", "bili_2", "bili_3"):
        a = accounts.get_or_create(db, node.id, "bili", "bili_search", prof)
        a.status, a.last_ok_at, a.first_ok_at = "active", utcnow(), datetime(2000, 1, 1)
        accs.append(a)
    db.commit()
    return node, task, accs


def test_breaker_and_hours():
    db = SessionLocal()
    node, task, accs = setup_platform(db)
    free = {"browser": 5}

    # 两个运行在跑
    [r1] = dispatch.trigger_task(db, task)
    a1, run1 = dispatch.claim(db, node, free)
    task2 = Task(name="B站2", plugin="bili_search", params={"keyword": "b"}, run_mode="random")
    db.add(task2)
    db.commit()
    [r2] = dispatch.trigger_task(db, task2)
    a2, run2 = dispatch.claim(db, node, free)
    assert a1.profile != a2.profile

    # 1. 第一个号被风控：换号继续，还没熔断
    run1.checkpoint = {"keyword": "a", "done": ["1"]}
    dispatch.finish(db, a1, "failed", "sign_invalid", "评论接口连续 3 次被拦截")
    db.expire_all()
    assert db.get(Run, r1.id).status == "queued" and not guard.tripped_until(db, "bili")
    # 2. 30 分钟内第二个号也被风控 → 熔断：这个运行暂停（不再换第三个号），另一个在跑的被叫停
    a1b, run1 = dispatch.claim(db, node, free)
    dispatch.finish(db, a1b, "failed", "sign_invalid", "又被拦截")
    db.expire_all()
    assert guard.tripped_until(db, "bili"), guard.status(db)
    r1_ = db.get(Run, r1.id)
    assert r1_.status == "paused" and r1_.error_type == "circuit" and "熔断中" in r1_.error, (r1_.status, r1_.error)
    r2_ = db.get(Run, r2.id)
    assert r2_.cancel_requested and r2_.pause_reason == "circuit"
    hb = dispatch.heartbeat(db, node, [a2.id])
    assert a2.id in hb["cancel"]
    dispatch.finish(db, a2, "cancelled", None, "用户取消")              # 节点停进程后上报「取消」→ 转暂停
    db.expire_all()
    assert db.get(Run, r2.id).status == "paused" and db.get(Run, r2.id).error_type == "circuit"
    # 熔断中：新排队的不派发；账号恢复有效也不会把熔断暂停的运行放出来
    dispatch.trigger_task(db, task)                       # 再次运行任务：重新排队，但熔断中不派发
    assert dispatch.claim(db, node, free) is None
    accounts.set_status(db, accs[0], "active")
    db.commit()
    assert db.get(Run, r2.id).status == "paused"
    from server.models import Alert
    assert db.query(Alert).filter(Alert.category == "circuit").count() == 1

    # 3. 熔断到期 → tick 自动从断点继续
    st = guard._state(db)
    st["bili"]["until"] = (utcnow() - timedelta(minutes=1)).isoformat()
    guard._save_state(db, st)
    db.commit()
    res = guard.tick(db)
    db.commit()
    db.expire_all()
    assert r2.id in res["resumed"] and db.get(Run, r2.id).status == "queued", res
    assert not guard.tripped_until(db, "bili")

    # 4. 手动解除：再熔断一次，用 reset 解除
    for a in accs[1:]:
        a.status = "active"
    db.commit()
    for a in accs[:2]:
        accounts.set_status(db, a, "risk", "测试")
    db.commit()
    assert guard.tripped_until(db, "bili")
    guard.reset(db, "bili")
    db.commit()
    assert not guard.tripped_until(db, "bili")

    # 5. 采集时段：时段外不派发、在跑的叫停；进入时段自动继续
    for a in accs:
        a.status = "active"
    db.commit()
    db.query(Run).filter(Run.status.in_(("queued", "running", "paused"))).update({"status": "cancelled"})
    db.query(dispatch.TaskQueue).delete()
    db.commit()
    notify.set_setting(db, "active_hours", "08:00-23:30")
    [r4] = dispatch.trigger_task(db, task2)
    a4, _ = dispatch.claim(db, node, free) if guard.in_window(guard.active_window(db)) else (None, None)
    night = datetime(2026, 11, 10, 2, 0)
    morning = datetime(2026, 11, 10, 8, 1)
    if a4 is None:                                     # 测试机现在就在时段外：先手动领一下（模拟时段内开始的）
        notify.set_setting(db, "active_hours", "")
        a4, _ = dispatch.claim(db, node, free)
        notify.set_setting(db, "active_hours", "08:00-23:30")
    res = guard.tick(db, now_local=night)
    db.commit()
    db.expire_all()
    assert r4.id in res["paused"] and db.get(Run, r4.id).pause_reason == "off_hours"
    dispatch.finish(db, a4, "cancelled", None, "用户取消")
    db.expire_all()
    r4_ = db.get(Run, r4.id)
    assert r4_.status == "paused" and r4_.error_type == "off_hours" and "不在采集时段" in r4_.error, r4_.error
    res = guard.tick(db, now_local=morning)                  # 进入时段
    db.commit()
    db.expire_all()
    assert r4.id in res["resumed"] and db.get(Run, r4.id).status == "queued", res
    assert guard.parse_window("22:00-06:00") == (1320, 360) and guard.in_window((1320, 360), night)
    assert not guard.in_window((480, 1410), night) and guard.in_window((480, 1410), morning)
    for bad in ("8点到9点", "08:00-08:00", "25:00-26:00"):
        try:
            guard.parse_window(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    notify.set_setting(db, "active_hours", "")
    db.close()


def test_ramp_and_shared_exit():
    db = SessionLocal()
    node, task, accs = setup_platform(db, "mac3")
    fresh = accounts.get_or_create(db, node.id, "bili", "bili_search", "bili_new")
    db.commit()
    accounts.set_status(db, fresh, "active")                  # 第一次登录有效
    db.commit()
    assert fresh.first_ok_at and fresh.first_ok_at.year > 2000
    assert accounts.effective_limit(db, fresh) == 300          # 1000 × 30%
    fresh.first_ok_at = utcnow() - timedelta(days=2, hours=1)
    assert accounts.effective_limit(db, fresh) == int(1000 * (0.3 + 0.7 * 2 / 3))
    fresh.first_ok_at = utcnow() - timedelta(days=3, hours=1)
    assert accounts.effective_limit(db, fresh) == 1000
    fresh.first_ok_at = utcnow()
    fresh.daily_limit = 2000                                   # 手动设的上限不打折
    assert accounts.effective_limit(db, fresh) == 2000
    old = accs[0]                                             # 老账号（以前登录过）不打折
    old.first_ok_at, old.last_ok_at = None, utcnow() - timedelta(days=30)
    accounts.set_status(db, old, "active")
    assert old.first_ok_at.year == 2000 and accounts.effective_limit(db, old) == 1000
    notify.set_setting(db, "ramp_days", 0)
    fresh.daily_limit = None
    assert accounts.effective_limit(db, fresh) == 1000         # 关掉
    notify.set_setting(db, "ramp_days", 3)

    from fastapi.testclient import TestClient
    from server.main import app
    from server.config import settings
    cli = TestClient(app)
    h = {"X-Admin-Token": settings.admin_password}
    accs[1].proxy = "http://1.1.1.1:8000"
    db.commit()
    rows = {r["profile"]: r for r in cli.get("/api/v1/accounts", headers=h).json() if r["node_id"] == node.id}
    assert len(rows["bili"]["shared_exit"]) == 2 and rows["bili_2"]["shared_exit"] == [], rows["bili"]["shared_exit"]
    g = cli.get("/api/v1/accounts/guard", headers=h).json()
    assert g["circuits"] == {} and g["in_hours"] is True
    r = cli.put("/api/v1/settings", headers=h, json={"active_hours": "8:00～23:30", "breaker_accounts": 3})
    assert r.status_code == 200 and r.json()["active_hours"] == "08:00-23:30" and r.json()["breaker_accounts"] == 3, r.text
    assert cli.put("/api/v1/settings", headers=h, json={"active_hours": "乱写"}).status_code == 400
    cli.put("/api/v1/settings", headers=h, json={"active_hours": "", "breaker_accounts": 2})
    db.close()


def test_guest_dispatch():
    db = SessionLocal()
    node, task, accs = setup_platform(db, "mac4")
    db.query(Run).filter(Run.status.in_(("queued", "running", "paused"))).update({"status": "cancelled"})
    db.query(dispatch.TaskQueue).delete()
    for a in accs:
        a.enabled = False                                     # 一个能用的号都没有
    db.commit()
    gt = Task(name="游客", plugin="bili_search", params={"keyword": "a", "guest_mode": True}, run_mode="random")
    db.add(gt)
    db.commit()
    [r] = dispatch.trigger_task(db, gt)
    got = dispatch.claim(db, node, {"browser": 5})
    assert got is not None and got[0].profile is None, got        # 不挑账号也能派
    db.close()

    # 插件：游客模式用单独的浏览器目录，不上报账号
    tb.CALLS.clear()
    c = tb.Ctx({"mode": "search", "keyword": "a", "max_items": 2, "max_comments": 5, "guest_mode": True})
    used = []
    orig = tb.browser.persistent_context

    def spy(ctx, profile, *a, **k):
        used.append(profile)
        return orig(ctx, profile, *a, **k)
    tb.browser.persistent_context = spy
    try:
        tb.run(tb.bili, c)
    finally:
        tb.browser.persistent_context = orig
    assert used == ["bili_guest"] and not (c.output or {}).get("account"), (used, c.output)
    assert any("游客访问" in m for m in c.logs) and len(c.of("video")) == 2


if __name__ == "__main__":
    test_gate()
    test_rank_gate()
    test_bili_rank()
    test_bili_gate_and_recent()
    test_account_usage_at_finish()
    test_requests_cross_day()
    test_fetch_marks_service()
    test_breaker_and_hours()
    test_ramp_and_shared_exit()
    test_guest_dispatch()
    print("全部通过")
