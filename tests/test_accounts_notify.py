"""账号与通知测试：运行结束时按插件上报 / 失败类型更新账号状态；状态变化发通知；同一件事去重；各渠道消息格式。

运行：.venv/bin/python tests/test_accounts_notify.py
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
from server.models import Account, Attempt, Node, NotifyChannel, NotifyLog, Run, Task  # noqa: E402
from server.services import accounts, dispatch, notify  # noqa: E402

sent = []


class Resp:
    status_code = 200
    text = "{}"

    def json(self):
        return {"errcode": 0}


notify.httpx.post = lambda url, json=None, timeout=None: (sent.append((url, json)), Resp())[1]
notify._pool.submit = lambda fn, *a: fn(*a)          # 同步发送，方便断言

init_db()
db = SessionLocal()
node = Node(name="mac", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(), capabilities=[],
            plugins={"zhihu_search": {"name": "zhihu_search", "slot": "browser", "account_platform": "zhihu"}}, slots={})
task = Task(name="知乎", plugin="zhihu_search", params={})
db.add_all([node, task])
db.add(NotifyChannel(name="企微", type="wecom", url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x", events=[], enabled=True))
db.commit()


def run_once(status="success", output=None, error_type=None, error=None, trigger="manual"):
    r = Run(task_id=task.id, plugin="zhihu_search", params={}, slot="browser", status="running", node_id=node.id, trigger=trigger)
    db.add(r)
    db.flush()
    a = Attempt(run_id=r.id, node_id=node.id, lease_expires_at=utcnow() + timedelta(minutes=5))
    db.add(a)
    db.commit()
    dispatch.finish(db, a, status, error_type, error, complete=False, output=output)
    db.expire_all()
    return r


def acct():
    return db.query(Account).one()


def test_all():
    # 1. 采集运行上报已登录 → 账号有效，记下登录用户
    run_once(output={"account": {"platform": "zhihu", "logged_in": True, "user_name": "张三", "today_requests": 12, "daily_limit": 1000}})
    a = acct()
    assert (a.status, a.user_name, a.today_requests) == ("active", "张三", 12) and not sent
    # 2. 定时任务发现登录失效（need_login）→ 已失效 + 通知一次
    run_once("failed", error_type="need_login", error="登录已失效：定时任务没人值守", trigger="cron")
    assert acct().status == "expired" and len(sent) == 1 and "登录已失效" in sent[0][1]["markdown"]["content"]
    # 3. 再失败一次：状态没变，不重复通知；也不发「运行失败」（账号类失败由账号通知覆盖）
    run_once("failed", error_type="need_login", error="登录已失效")
    assert len(sent) == 1, sent
    # 4. 扫码登录成功 → 恢复有效，发「恢复」通知
    run_once(output={"account": {"platform": "zhihu", "logged_in": True, "user_name": "张三"}})
    assert acct().status == "active" and len(sent) == 2 and "恢复" in sent[1][1]["markdown"]["content"]
    # 5. 普通失败（network 重试完）→ 发「运行失败」
    run_once("failed", error_type="error", error="解析失败")
    assert len(sent) == 3 and "失败" in sent[2][1]["markdown"]["content"]
    # 6. 被风控 → risk
    run_once("failed", error_type="sign_invalid", error="评论接口连续 3 次 403")
    assert acct().status == "risk" and len(sent) == 4
    # 6b. 达到每日上限：即使上报了「已登录」也要提醒；同一天只提醒一次
    n = len(sent)
    out = {"account": {"platform": "zhihu", "logged_in": True}}
    run_once("failed", output=out, error_type="daily_limit", error="今天已经请求 800 次")
    assert any("用完" in x[1]["markdown"]["content"] for x in sent[n:])
    k = len(sent)
    run_once("failed", output=out, error_type="daily_limit", error="今天已经请求 800 次")
    assert not any("用完" in x[1]["markdown"]["content"] for x in sent[k:])
    # 7. 去重：同一个 dedupe_key 只发一次
    assert notify.emit(db, "need_human", "t", "x", "/runs/1", dedupe_key="k1") == 1
    assert notify.emit(db, "need_human", "t", "x", "/runs/1", dedupe_key="k1") == 0
    # 8. 各渠道格式
    u, b = notify.build_request("dingtalk", "https://oapi.dingtalk.com/robot/send?access_token=a", "SECabc", "标题", "内容", "http://h/x", "test")
    assert "timestamp=" in u and "sign=" in u and b["msgtype"] == "markdown"
    u, b = notify.build_request("feishu", "https://open.feishu.cn/open-apis/bot/v2/hook/a", "s", "标题", "内容", None, "test")
    assert b["msg_type"] == "text" and b["sign"] and b["timestamp"]
    u, b = notify.build_request("bark", "https://api.day.app/KEY/", None, "标题", "内容", "http://h/x", "test")
    assert u == "https://api.day.app/KEY" and b["url"] == "http://h/x"
    # 9. 巡检：节点在线、没有排队的检查 → 排一次 kind=account 的运行
    assert accounts.patrol(db) == 1 and accounts.patrol(db) == 0
    r = db.query(Run).filter_by(kind="account").one()
    assert r.params == {"_action": "check", "_profile": "zhihu"} and r.pinned_node_id == node.id
    assert db.query(NotifyLog).filter(NotifyLog.ok.is_(True)).count() >= 4
    print("全部通过")


if __name__ == "__main__":
    test_all()
