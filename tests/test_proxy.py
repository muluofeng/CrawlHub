"""账号绑定代理测试：地址校验与脱敏、领取时下发（不进运行参数快照）、代理连不上换号 / 暂停、改代理后自动继续、
Agent 侧把代理异常归为 proxy_error、Playwright 代理参数。

运行：.venv/bin/python tests/test_proxy.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
os.environ["CRAWLHUB_ADMIN_PASSWORD"] = "pw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agent.runner import classify  # noqa: E402
from agent.sdk.browser import playwright_proxy  # noqa: E402
from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Account, Alert, Node, Run, Task  # noqa: E402
from server.services import accounts, dispatch, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None
init_db()
db = SessionLocal()
meta = {"name": "douyin_search", "slot": "browser", "account_platform": "douyin", "default_daily_limit": 800}
node = Node(name="mac", token_hash=hash_token("nodetoken"), enabled=True, status="online", last_heartbeat=utcnow(),
            capabilities=[], plugins={"douyin_search": meta}, slots={"browser": 3})
task = Task(name="抖音", plugin="douyin_search", params={"keyword": "饺子"})
db.add_all([node, task])
db.commit()
free = {"browser": 3}
PROXY = "http://user:p%40ss@1.2.3.4:8080"


def test_all():
    # 1. 校验与脱敏
    assert accounts.validate_proxy("1.2.3.4:8080") == "http://1.2.3.4:8080"
    for bad in ("ftp://1.2.3.4:21", "http://1.2.3.4", "socks5://u:p@1.2.3.4:1080", "http://:80"):
        try:
            accounts.validate_proxy(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert accounts.mask_proxy(PROXY) == "http://1.2.3.4:8080（带账号密码）"
    assert playwright_proxy(PROXY) == {"server": "http://1.2.3.4:8080", "username": "user", "password": "p@ss"}

    from server.main import app
    c = TestClient(app)
    admin = {"X-Admin-Token": "pw"}
    agent = {"Authorization": "Bearer nodetoken"}
    a1 = accounts.add_account(db, node, "douyin")
    a2 = accounts.add_account(db, node, "douyin")
    a1.status = a2.status = "active"
    a2.today_requests = 500                         # 让账号 1 先被挑中
    db.commit()

    # 2. 接口设置代理：页面只回显脱敏地址；非法地址 400
    assert c.put(f"/api/v1/accounts/{a1.id}", headers=admin, json={"proxy": "ftp://x:1"}).status_code == 400
    assert c.put(f"/api/v1/accounts/{a1.id}", headers=admin, json={"proxy": PROXY}).status_code == 200
    rows = {r["id"]: r for r in c.get("/api/v1/accounts", headers=admin).json()}
    assert rows[a1.id]["proxy"] == "http://1.2.3.4:8080（带账号密码）" and "p%40ss" not in str(rows)

    # 3. 领取时下发 _proxy，但运行参数快照里没有；运行日志写明走哪个代理（脱敏）
    [run] = dispatch.trigger_task(db, task)
    r = c.post("/api/agent/v1/claim", headers=agent, json={"free_slots": free})
    assert r.status_code == 200, r.text
    att = r.json()["attempt"]
    assert att["params"]["_proxy"] == PROXY and att["params"]["_profile"] == "douyin"
    db.expire_all()
    assert "_proxy" not in (db.get(Run, run.id).params or {})
    from server.models import RunLog
    msg = db.query(RunLog).filter_by(run_id=run.id).first().message
    assert "走代理 http://1.2.3.4:8080" in msg and "p%40ss" not in msg, msg

    # 4. 代理连不上：这个号先不用（登录状态不变），换账号 2 从断点继续，发通知、记告警
    from server.models import Attempt
    at = db.get(Attempt, att["id"])
    dispatch.finish(db, at, "failed", "proxy_error", "ProxyError: [Errno 61] Connection refused")
    db.expire_all()
    a1 = db.get(Account, a1.id)
    assert a1.proxy_error and a1.status == "active" and not accounts.usable(a1)
    assert db.get(Run, run.id).status == "queued"
    at2, _ = dispatch.claim(db, node, free)
    assert at2.profile == "douyin_2"
    assert db.query(Alert).filter_by(category="proxy_error").count() == 1

    # 5. 账号 2 也用完了 → 暂停；改好账号 1 的代理 → 自动继续，又能挑到账号 1
    dispatch.finish(db, at2, "failed", "daily_limit", "额度用完")
    db.expire_all()
    assert db.get(Run, run.id).status == "paused"
    assert c.put(f"/api/v1/accounts/{a1.id}", headers=admin, json={"proxy": "http://5.6.7.8:3128"}).status_code == 200
    db.expire_all()
    assert db.get(Account, a1.id).proxy_error is None and db.get(Run, run.id).status == "queued"
    at3, _ = dispatch.claim(db, node, free)
    assert at3.profile == "douyin"
    # 清除代理 = 直连
    assert c.put(f"/api/v1/accounts/{a1.id}", headers=admin, json={"proxy": ""}).status_code == 200
    db.expire_all()
    assert db.get(Account, a1.id).proxy is None

    # 6. Agent 侧：环境变量里的代理连不上 → proxy_error；浏览器报错也能认出来
    os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"      # 9 号端口没人监听

    async def call():
        async with httpx.AsyncClient(timeout=5) as cl:
            await cl.get("https://www.douyin.com/")
    try:
        asyncio.run(call())
        raise AssertionError("应该连不上")
    except Exception as e:  # noqa: BLE001
        assert classify(e, proxied=True) == "proxy_error", (type(e), e)
        assert classify(e) == "network"                   # 没绑代理时同样的错误算网络问题
    finally:
        os.environ.pop("HTTPS_PROXY")
    assert classify(Exception("Page.goto: net::ERR_PROXY_CONNECTION_FAILED at https://www.douyin.com/")) == "proxy_error"
    assert classify(httpx.ConnectError("boom")) == "network"
    print("全部通过")


if __name__ == "__main__":
    test_all()
