"""删除节点测试：在线不能删；被任务 / 账号 / 进行中的运行 / 队列 / 插件部署引用时不能删并说明原因；
引用清掉后能删，令牌随之作废；内置任务里残留的节点 id 一并清掉，历史运行保留。

运行：.venv/bin/python tests/test_node_delete.py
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
from server.models import Account, Node, PluginDeploy, Run, Task, TaskQueue  # noqa: E402


def test_all():
    init_db()
    db = SessionLocal()
    from server.main import app
    c = TestClient(app, headers={"X-Admin-Token": "pw"})

    def delete(nid):
        return c.delete(f"/api/v1/nodes/{nid}")

    old = utcnow() - timedelta(hours=1)
    live = Node(name="live", token_hash=hash_token("t-live"), enabled=True, last_heartbeat=utcnow(),
                capabilities=[], plugins={}, slots={})
    dead = Node(name="dead", token_hash=hash_token("t-dead"), enabled=True, last_heartbeat=old,
                capabilities=[], plugins={}, slots={})
    never = Node(name="never", token_hash=hash_token("t-never"), enabled=True, capabilities=[], plugins={}, slots={})
    db.add_all([live, dead, never])
    db.commit()
    live_id, dead_id, never_id = live.id, dead.id, never.id   # 删掉后再读属性会报错，先存下来

    # 1. 不存在 404；在线不能删（禁用了但还在发心跳也不行）
    assert delete(9999).status_code == 404
    r = delete(live.id)
    assert r.status_code == 400 and "在线" in r.json()["detail"]
    live.enabled = False
    db.commit()
    assert delete(live.id).status_code == 400

    # 2. 从没连上过、没有引用：直接能删，令牌作废
    assert delete(never_id).status_code == 200
    db.expire_all()
    assert db.get(Node, never_id) is None
    agent = TestClient(app, headers={"Authorization": "Bearer t-never"})
    assert agent.post("/api/agent/v1/heartbeat", json={}).status_code == 401

    # 3. 各种引用：都列在原因里
    task = Task(name="知乎采集", plugin="zhihu_search", run_mode="selected", node_ids=[dead.id])
    hidden = Task(name="内置：控件探查", plugin="ax_probe", run_mode="selected", node_ids=[dead.id, live.id], hidden=True)
    db.add_all([task, hidden])
    db.commit()
    acc = Account(node_id=dead.id, platform="zhihu", plugin="zhihu_search", profile="zhihu")
    paused = Run(task_id=task.id, plugin="zhihu_search", pinned_node_id=dead.id, status="paused")
    done = Run(task_id=task.id, plugin="zhihu_search", node_id=dead.id, status="success")
    deploy = PluginDeploy(package_id=1, node_id=dead.id, name="zhihu_search", version="1", status="pending")
    db.add_all([acc, paused, done, deploy])
    db.commit()
    q = TaskQueue(run_id=done.id, plugin="zhihu_search", node_id=dead.id)
    db.add(q)
    db.commit()
    msg = delete(dead.id).json()["detail"]
    for word in ("知乎采集", "1 个账号", "运行", "插件部署"):
        assert word in msg, msg
    assert "控件探查" not in msg   # 内置任务不拦

    # 4. 逐个清掉引用：每清一个，原因少一条
    task.node_ids = []
    db.delete(acc)
    paused.status = "cancelled"
    db.delete(q)
    db.commit()
    msg = delete(dead.id).json()["detail"]
    assert msg == "不能删除：还有进行中的插件部署", msg
    deploy.status = "installed"
    db.commit()

    # 5. 能删了：历史运行保留，内置任务里的节点 id 被清掉、别的节点 id 不动
    done_id, hidden_id = done.id, hidden.id
    assert delete(dead_id).status_code == 200
    db.expire_all()
    assert db.get(Node, dead_id) is None and db.get(Run, done_id) is not None
    assert db.get(Task, hidden_id).node_ids == [live_id]
    assert c.get(f"/api/v1/runs/{done_id}").status_code == 200   # 节点没了，运行详情还能打开
    assert [n["name"] for n in c.get("/api/v1/nodes").json()] == ["live"]
    print("全部通过")


if __name__ == "__main__":
    test_all()
