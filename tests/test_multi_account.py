"""多账号 + 断点续爬测试：领取时挑账号、同一账号不并行、额度用完换号重排（不占重试次数）、没号可用时直接结束；
抖音评论从断点游标继续。

运行：.venv/bin/python tests/test_multi_account.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Account, Node, Run, Task  # noqa: E402
from server.services import accounts, dispatch, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None
init_db()
db = SessionLocal()
meta = {"name": "douyin_search", "slot": "browser", "exclusive": "douyin", "account_platform": "douyin"}
node = Node(name="mac", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
            plugins={"douyin_search": meta}, slots={"browser": 3})
task = Task(name="抖音", plugin="douyin_search", params={})
db.add_all([node, task])
db.commit()
free = {"browser": 3}


def test_all():
    a1 = accounts.add_account(db, node, "douyin")
    a2 = accounts.add_account(db, node, "douyin")
    assert (a1.profile, a2.profile) == ("douyin", "douyin_2")
    a1.status = a2.status = "active"
    a1.today_requests, a2.today_requests = 100, 10
    db.commit()

    # 1. 挑今天用得少的；两个运行可以同时跑（各占一个号），第三个等着
    r1 = dispatch._enqueue(db, task, meta, "manual", None)
    r2 = dispatch._enqueue(db, task, meta, "manual", None)
    r3 = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    at1, _ = dispatch.claim(db, node, free)
    at2, _ = dispatch.claim(db, node, free)
    assert (at1.profile, at2.profile) == ("douyin_2", "douyin"), (at1.profile, at2.profile)
    assert dispatch.claim(db, node, free) is None            # 两个号都在用
    # 2. 账号 2 额度用完 → 标记、换号重排（不算失败、不占重试次数）
    run1 = db.get(Run, r1.id)
    run1.checkpoint = {"keyword": "k", "done": ["a1"], "page_no": 1}
    dispatch.finish(db, at1, "failed", "daily_limit", "douyin_2 今天已经请求 800 次")
    db.expire_all()
    assert db.get(Run, r1.id).status == "queued"
    assert accounts.is_exhausted(db.query(Account).filter_by(profile="douyin_2").one())
    # 账号 1 还在用，r1 和 r3 都等着；账号 1 结束后，r1 换到账号 1 并带着断点
    dispatch.finish(db, at2, "success", complete=False)
    at3, run = dispatch.claim(db, node, free)
    assert at3.profile == "douyin" and run.id == r1.id and run.checkpoint["page_no"] == 1, (at3.profile, run.id)
    # 3. 账号 1 也用完 → 没有能用的号：r1 暂停（带着断点等额度恢复）；r3 领取时也暂停、不再排队
    dispatch.finish(db, at3, "failed", "daily_limit", "douyin 今天已经请求 800 次")
    db.expire_all()
    assert db.get(Run, r1.id).status == "paused"
    assert dispatch.claim(db, node, free) is None
    db.expire_all()
    r3n = db.get(Run, r3.id)
    assert r3n.status == "paused" and r3n.error_type == "daily_limit" and "额度已用完" in r3n.error, r3n.error
    # 4. 指定账号的检查运行：只用那个号
    acc = db.query(Account).filter_by(profile="douyin_2").one()
    chk = accounts.enqueue_action(db, acc, "check")
    at4, run4 = dispatch.claim(db, node, free)
    assert run4.id == chk.id and at4.profile == "douyin_2"

    # 4b. 刚添加、没登录过的账号不会被自动挑中；任务限定账号时只在限定的里挑
    dispatch.finish(db, at4, "success", complete=False)
    for x in db.query(Account).all():
        x.exhausted_date, x.status = None, "active"
    a3 = accounts.add_account(db, node, "douyin")                  # douyin_3，未登录
    assert a3.profile == "douyin_3" and not accounts.usable(a3)
    a1r = db.query(Account).filter_by(profile="douyin").one()
    a1r.enabled = False
    a2r = db.query(Account).filter_by(profile="douyin_2").one()
    a2r.enabled = False
    db.commit()
    r5 = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    assert dispatch.claim(db, node, free) is None                  # 只剩未登录的 douyin_3：不挑，暂停等账号
    db.expire_all()
    assert db.get(Run, r5.id).status == "paused"
    a1r = db.query(Account).filter_by(profile="douyin").one()
    a2r = db.query(Account).filter_by(profile="douyin_2").one()
    a1r.enabled = a2r.enabled = True
    task.accounts = [a2r.id]                                        # 任务只允许账号 2
    db.commit()
    r6 = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    assert db.get(Run, r6.id).params["_accounts"] == [a2r.id]
    at6, _ = dispatch.claim(db, node, free)
    assert at6.profile == "douyin_2", at6.profile
    task.accounts = []
    db.commit()

    # 4c. 每日上限按账号设置：默认取插件 META，改大后「已用完」自动解除，恢复默认后又按默认值判断
    meta["default_daily_limit"] = 800
    a2r = db.query(Account).filter_by(profile="douyin_2").one()
    assert accounts.effective_limit(db, a2r) == 800 and a2r.daily_limit is None
    a2r.today_requests = 800
    accounts.mark_exhausted(db, node.id, "douyin", "douyin_search", "douyin_2")
    assert accounts.is_exhausted(a2r)
    accounts.set_limit(db, a2r, 1500)
    assert accounts.effective_limit(db, a2r) == 1500 and not accounts.is_exhausted(a2r)
    accounts.set_limit(db, a2r, None)                              # 改回默认 800，今天已用 800 → 又算用完
    assert a2r.daily_limit is None and accounts.effective_limit(db, a2r) == 800 and accounts.is_exhausted(a2r)
    # 运行结束上报的 daily_limit 不覆盖账号上的设置
    accounts.set_limit(db, a2r, 300)
    a2r.today_requests = 10
    db.commit()
    rr = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    rrun = db.get(Run, rr.id)
    rrun.node_id = node.id
    rrun.output = {"account": {"logged_in": True, "today_requests": 20, "daily_limit": 9999}}
    accounts.on_run_finished(db, rrun, None, None, "douyin_2")
    db.commit()
    db.expire_all()
    a2r = db.query(Account).filter_by(profile="douyin_2").one()
    assert a2r.daily_limit == 300 and a2r.today_requests == 20, (a2r.daily_limit, a2r.today_requests)

    # 5. 抖音评论从断点游标继续
    from agent.plugins.douyin_search.client import DouYinClient
    calls = []

    class Fake(DouYinClient):
        def __init__(self):
            pass

        async def get_comments(self, aweme_id, cursor=0):
            calls.append(cursor)
            return {"has_more": 1, "cursor": cursor + 20, "comments": [{"cid": f"c{cursor}-{i}"} for i in range(20)]}

    got, progress = [], []

    async def cb(raw, sub):
        got.extend(raw)
    n = asyncio.run(Fake().get_all_comments("a", 60, False, cb, start_cursor=20, start_roots=20,
                                            on_progress=lambda c, r: progress.append((c, r))))
    assert calls == [20, 40] and n == 40 and progress == [(40, 40), (60, 60)], (calls, progress)

    # 6. 子评论上限：每条一级评论最多 max_sub 条回复，够了就不再翻页
    sub_calls = []

    class FakeSub(DouYinClient):
        def __init__(self):
            pass

        async def get_comments(self, aweme_id, cursor=0):
            return {"has_more": 0, "cursor": 0, "comments": [{"cid": f"r{i}", "reply_comment_total": 500} for i in range(3)]}

        async def get_sub_comments(self, aweme_id, comment_id, cursor=0):
            sub_calls.append((comment_id, cursor))
            return {"has_more": 1, "cursor": cursor + 20, "comments": [{"cid": f"{comment_id}-{cursor}-{i}"} for i in range(20)]}

    got.clear()
    n = asyncio.run(FakeSub().get_all_comments("a", 20, True, cb, max_sub=25))
    assert n == 3 + 3 * 25 and len(sub_calls) == 6, (n, sub_calls)     # 每条翻 2 页（20 + 5）就停
    print("全部通过")


if __name__ == "__main__":
    test_all()
