"""断点续爬测试：没号可用时暂停、额度 / 账号恢复后自动继续、再次运行任务接着上一轮、停止后继续、放弃断点、改参数从头来。

运行：.venv/bin/python tests/test_resume.py
"""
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
meta = {"name": "douyin_search", "slot": "browser", "exclusive": "douyin", "account_platform": "douyin",
        "default_daily_limit": 800}
node = Node(name="mac", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
            plugins={"douyin_search": meta}, slots={"browser": 3})
task = Task(name="抖音", plugin="douyin_search", params={"keyword": "饺子"}, run_mode="random")
db.add_all([node, task])
db.commit()
free = {"browser": 3}
CP = {"keyword": "饺子", "done": ["a1", "a2"], "page_no": 1}


def run_of(rid):
    db.expire_all()
    return db.get(Run, rid)


def start():
    got = dispatch.claim(db, node, free)
    assert got is not None
    return got


def test_all():
    acc = accounts.add_account(db, node, "douyin")
    acc.status = "active"
    db.commit()

    # 1. 额度用完、没有别的号 → 暂停（不算失败），断点保留
    [r] = dispatch.trigger_task(db, task)
    at, run = start()
    run.checkpoint = dict(CP)
    dispatch.finish(db, at, "failed", "daily_limit", "douyin 今天已经请求 800 次")
    r = run_of(r.id)
    assert r.status == "paused" and r.error_type == "daily_limit" and "自动从断点继续" in r.error, (r.status, r.error)
    assert dispatch.is_resumable(r) and r.checkpoint == CP

    # 2. 再次运行任务：接着这一轮（同一个运行），没额度领取时又暂停
    [r2] = dispatch.trigger_task(db, task)
    assert r2.id == r.id and r2._resumed and run_of(r.id).status == "queued"
    assert dispatch.claim(db, node, free) is None
    assert run_of(r.id).status == "paused"

    # 3. 调高上限 → 自动继续，带着断点领取
    accounts.set_limit(db, db.query(Account).one(), 2000)
    db.commit()
    assert run_of(r.id).status == "queued"
    at, run = start()
    assert run.id == r.id and run.checkpoint == CP and at.profile == "douyin"

    # 4. 登录失效 → 暂停；账号重新登录有效 → 自动继续
    dispatch.finish(db, at, "failed", "need_login", "抖音未登录")
    assert run_of(r.id).status == "paused" and db.query(Account).one().status == "expired"
    accounts.set_status(db, db.query(Account).one(), "active")
    db.commit()
    assert run_of(r.id).status == "queued"
    at, run = start()

    # 5. 用户停止 → 已停止但能继续；再次运行任务就接着跑
    dispatch.cancel_run(db, run)
    dispatch.finish(db, at, "cancelled")
    r = run_of(r.id)
    assert r.status == "cancelled" and dispatch.is_resumable(r)
    [r3] = dispatch.trigger_task(db, task)
    assert r3.id == r.id and run_of(r.id).cancel_requested is False
    at, run = start()

    # 6. 继续后重试次数重新算：之前的网络失败不占这次的重试次数
    for _ in range(3):
        dispatch.finish(db, at, "failed", "network", "超时")
        if run_of(r.id).status != "queued":
            break
        at, run = start()
    assert run_of(r.id).status == "failed"            # 网络失败 3 次（重试 2 次）后失败，断点还在
    assert dispatch.is_resumable(run_of(r.id))
    dispatch.resume_run(db, run_of(r.id))
    db.commit()
    at, run = start()
    dispatch.finish(db, at, "failed", "network", "超时")
    assert run_of(r.id).status == "queued", "继续之后应该还能自动重试"
    at, run = start()

    # 7. 跑完 → 下次运行任务是新的一轮
    dispatch.finish(db, at, "success", complete=False)
    [r4] = dispatch.trigger_task(db, task)
    assert r4.id != r.id and not getattr(r4, "_resumed", False)

    # 8. 放弃断点 → 下次从头来
    at, run = start()
    run.checkpoint = dict(CP)
    dispatch.finish(db, at, "failed", "error", "插件报错")
    assert dispatch.is_resumable(run_of(r4.id))
    dispatch.discard_checkpoint(db, run_of(r4.id))
    db.commit()
    assert not dispatch.is_resumable(run_of(r4.id))
    [r5] = dispatch.trigger_task(db, task)
    assert r5.id != r4.id

    # 9. 改了任务参数 → 不接上一轮
    at, run = start()
    run.checkpoint = dict(CP)
    dispatch.finish(db, at, "failed", "error", "插件报错")
    task.params = {"keyword": "包子"}
    db.commit()
    [r6] = dispatch.trigger_task(db, task)
    assert r6.id != r5.id

    # 10. 暂停中的运行被停止：不再自动继续
    at, run = start()
    dispatch.finish(db, at, "failed", "daily_limit", "额度用完")
    assert run_of(r6.id).status == "paused"
    dispatch.cancel_run(db, run_of(r6.id))
    db.query(Account).one().exhausted_date = None
    assert dispatch.resume_paused(db) == []
    assert run_of(r6.id).status == "cancelled"
    print("全部通过")


if __name__ == "__main__":
    test_all()
