"""告警记录测试：运行失败 / 租约过期 / 没号可用 / 账号失效自动记；插件上报接口；查询、统计；按保留天数清理。

运行：.venv/bin/python tests/test_alerts.py
"""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
os.environ["CRAWLHUB_ADMIN_PASSWORD"] = "pw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Alert, Node, Task  # noqa: E402
from server.services import accounts, alerts, dispatch, notify  # noqa: E402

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


def test_all():
    from server.main import app
    c = TestClient(app)
    admin = {"X-Admin-Token": "pw"}
    agent = {"Authorization": "Bearer nodetoken"}

    acc = accounts.add_account(db, node, "douyin")
    acc.status = "active"
    db.commit()

    # 1. 插件上报告警：自动补齐运行、任务、平台、账号
    [run] = dispatch.trigger_task(db, task)
    at, run = dispatch.claim(db, node, free)
    r = c.post(f"/api/agent/v1/attempts/{at.id}/alerts", headers=agent,
               json={"category": "forbidden", "message": "评论接口被拦截", "detail": {"url": "/aweme/v1/web/comment/list/"}})
    assert r.status_code == 200, r.text
    a = db.query(Alert).one()
    assert (a.run_id, a.task_id, a.platform, a.profile, a.level) == (run.id, task.id, "douyin", "douyin", "warning")

    # 2. 运行失败自动记一条错误；额度用完、没号可用 → 再记「没有可用账号」
    dispatch.finish(db, at, "failed", "sign_invalid", "签名失效")
    db.expire_all()
    cats = [x.category for x in db.query(Alert).order_by(Alert.id)]
    assert cats[:2] == ["forbidden", "sign_invalid"], cats
    assert "account" in cats                                  # 账号被标成被风控，也记一条

    # 3. 租约过期
    accounts.set_status(db, acc, "active")
    db.commit()
    [run2] = dispatch.trigger_task(db, task)
    at2, _ = dispatch.claim(db, node, free)
    at2.lease_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    dispatch.expire_leases(db)
    assert db.query(Alert).filter_by(category="lease_expired").count() == 1

    # 4. 查询与统计
    page = c.get("/api/v1/alerts", headers=admin, params={"platform": "douyin"}).json()
    assert page["total"] == db.query(Alert).count() and page["items"][0]["category_text"]
    one = c.get("/api/v1/alerts", headers=admin, params={"category": "forbidden"}).json()
    assert one["total"] == 1 and one["items"][0]["detail"]["url"].startswith("/aweme")
    s = c.get("/api/v1/alerts/summary", headers=admin, params={"hours": 24}).json()
    assert s["by_category"]["forbidden"] == 1 and s["levels"]["warning"] == 1 and s["retention_days"] == 30
    detail = c.get(f"/api/v1/runs/{run.id}", headers=admin).json()
    assert detail["alert_count"] >= 2

    # 5. 保留天数：设置校验、改短立即清理
    old = alerts.record(db, "network", "很久以前的", run=None)
    old.created_at = utcnow() - timedelta(days=10)
    db.commit()
    assert c.put("/api/v1/settings", headers=admin, json={"alert_retention_days": 0}).status_code == 400
    r = c.put("/api/v1/settings", headers=admin, json={"alert_retention_days": 7, "log_retention_days": 14}).json()
    assert r["alert_retention_days"] == 7 and r["log_retention_days"] == 14
    db.expire_all()
    assert db.query(Alert).filter_by(message="很久以前的").count() == 0
    assert c.delete("/api/v1/alerts", headers=admin).json()["deleted"] > 0
    print("全部通过")


if __name__ == "__main__":
    test_all()
