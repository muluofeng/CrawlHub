"""互斥组测试：同一节点上声明了同一个 exclusive 的插件，同时只领取一个。

运行：.venv/bin/python tests/test_exclusive.py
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
from server.models import Node, Task  # noqa: E402
from server.services import dispatch  # noqa: E402

init_db()
db = SessionLocal()
metas = {"zhihu_search": {"name": "zhihu_search", "slot": "browser", "exclusive": "zhihu"},
         "echo": {"name": "echo", "slot": "none"}}
node = Node(name="n1", token_hash="h", enabled=True, status="online", last_heartbeat=utcnow(),
            capabilities=[], plugins=metas, slots={"browser": 2})
db.add(node)
tz, te = Task(name="zh", plugin="zhihu_search", params={}), Task(name="e", plugin="echo", params={})
db.add_all([tz, te])
db.commit()


def test_all():
    r1 = dispatch._enqueue(db, tz, metas["zhihu_search"], "manual", None)
    r2 = dispatch._enqueue(db, tz, metas["zhihu_search"], "manual", None)
    r3 = dispatch._enqueue(db, te, metas["echo"], "manual", None)
    db.commit()
    free = {"browser": 2, "none": 99}
    a1, run1 = dispatch.claim(db, node, free)
    assert run1.id == r1.id
    a2, run2 = dispatch.claim(db, node, free)          # 第二个知乎任务被跳过，先领 echo
    assert run2.id == r3.id, run2.id
    assert dispatch.claim(db, node, free) is None      # 只剩知乎 2，同组还在跑
    dispatch.finish(db, a1, "success", complete=False)
    a3, run3 = dispatch.claim(db, node, free)          # 第一个结束后才领到
    assert run3.id == r2.id
    print("全部通过")


if __name__ == "__main__":
    test_all()
