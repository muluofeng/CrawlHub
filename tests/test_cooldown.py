"""平台限频冷却测试：微信 200013 这类平台那边的限制，不按 0 点重试，而是冷却 24 / 48 / 72 小时后自动继续；
我们自己的每日上限仍然 0 点恢复；手动「继续」跳过冷却；采集成功后档位清零。

运行：.venv/bin/python tests/test_cooldown.py
"""
import os
import sys
import tempfile
from datetime import timedelta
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
meta = {"name": "wechat_search", "slot": "browser", "account_platform": "wechat"}
node = Node(name="mac", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
            plugins={"wechat_search": meta}, slots={"browser": 3})
task = Task(name="公众号", plugin="wechat_search", params={})
db.add_all([node, task])
db.commit()
free = {"browser": 3}
FREQ = "【平台限频】公众平台提示操作太频繁（公众号:拱宸 的文章列表，ret=200013 freq control）"


def acct() -> Account:
    db.expire_all()
    return db.query(Account).filter_by(platform="wechat").one()


def near(t, hours):
    return abs((t - (utcnow() + timedelta(hours=hours))).total_seconds()) < 60


def test_cooldown():
    a = accounts.add_account(db, node, "wechat")
    a.status = "active"
    db.commit()
    r1 = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    at1, _ = dispatch.claim(db, node, free)

    # 1. 平台限频：暂停、冷却 24 小时，不算「今天额度用完」；暂停原因写清楚什么时候继续
    dispatch.finish(db, at1, "failed", "daily_limit", FREQ)
    a = acct()
    assert db.get(Run, r1.id).status == "paused"
    assert a.cooldown_level == 1 and near(a.cooldown_until, 24) and not accounts.is_exhausted(a)
    assert not accounts.usable(a) and accounts.in_cooldown(a)
    err = db.get(Run, r1.id).error
    assert "平台限频冷却结束" in err and "0 点" not in err.splitlines()[-1], err

    # 2. 0 点「额度恢复」不继续它；冷却期间新来的运行领取时也暂停，原因里带冷却到几点
    assert dispatch.resume_paused(db, None, "新的一天，额度恢复") == []
    r2 = dispatch._enqueue(db, task, meta, "manual", None)
    db.commit()
    assert dispatch.claim(db, node, free) is None
    db.expire_all()
    r2n = db.get(Run, r2.id)
    assert r2n.status == "paused" and r2n.error_type == "daily_limit" and "平台限频，冷却到" in r2n.error, r2n.error
    assert accounts.end_cooldowns(db) == []                         # 还没到点

    # 3. 冷却到点：两个暂停的运行自动继续
    acct().cooldown_until = utcnow() - timedelta(minutes=1)
    db.commit()
    assert sorted(accounts.end_cooldowns(db)) == [r1.id, r2.id]
    db.commit()
    a = acct()
    assert a.cooldown_until is None and a.cooldown_level == 1 and accounts.usable(a)

    # 4. 又被限：加一档（48 小时），另一个运行领取时暂停；冷却期内重复上报不再加档
    at, run = dispatch.claim(db, node, free)
    dispatch.finish(db, at, "failed", "daily_limit", FREQ)
    a = acct()
    assert a.cooldown_level == 2 and near(a.cooldown_until, 48), (a.cooldown_level, a.cooldown_until)
    accounts.mark_cooldown(db, node.id, "wechat", "wechat_search", a.profile)
    assert acct().cooldown_level == 2
    assert dispatch.claim(db, node, free) is None                   # 另一个也暂停
    db.expire_all()
    assert {db.get(Run, r1.id).status, db.get(Run, r2.id).status} == {"paused"}

    # 5. 手动「继续」：跳过冷却立刻试（档位保留）
    from server.api import admin
    admin.resume(r1.id, db=db)
    a = acct()
    assert a.cooldown_until is None and a.cooldown_level == 2 and db.get(Run, r1.id).status == "queued"
    assert "跳过" in db.query(dispatch.RunLog).filter_by(run_id=r1.id).order_by(dispatch.RunLog.id.desc()).first().message

    # 6. 这次采成功了：档位清零
    at, run = dispatch.claim(db, node, free)
    run.output = {"account": {"logged_in": True, "today_requests": 3}}
    dispatch.finish(db, at, "success")
    a = acct()
    assert not a.cooldown_level and a.cooldown_until is None

    # 7. 我们自己的每日上限：照旧标「今天额度用完」、0 点恢复，不进冷却；老版本插件的 freq control 也认得
    assert accounts.is_platform_limit("ret=200013 freq control") and not accounts.is_platform_limit("今天已经请求 60 次")
    r3 = db.get(Run, r2.id)
    dispatch.resume_run(db, r3, "测试")
    db.commit()
    at, _ = dispatch.claim(db, node, free)
    dispatch.finish(db, at, "failed", "daily_limit", "wechat 今天已经请求 60 次，达到每日上限")
    a = acct()
    assert accounts.is_exhausted(a) and not a.cooldown_level and a.cooldown_until is None
    assert "明天 0 点" in db.get(Run, r2.id).error
    print("全部通过")


if __name__ == "__main__":
    test_cooldown()
