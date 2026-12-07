"""变化识别模拟测试：用临时 SQLite 库跑几轮运行，检查新增 / 修改 / 疑似删除 / 删除 / 恢复 / 不判断删除的情况。

运行：.venv/bin/python -m pytest tests/test_changes.py  或  .venv/bin/python tests/test_changes.py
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
from server.models import Attempt, ResultItem, Run, Task  # noqa: E402
from server.services import dispatch  # noqa: E402

init_db()
db = SessionLocal()
task = Task(name="t", plugin="mac_ax_flow", params={}, collect_mode="full")
db.add(task)
db.commit()


def song(key, title, lyric="", plays=0):
    return {"platform": "netease_music", "item_type": "song", "item_key": key, "keyword": "我喜欢的音乐",
            "data": {"title": title, "lyric": lyric, "plays": plays}, "volatile": ["plays"]}


def run(items, complete=True, status="success"):
    r = Run(task_id=task.id, plugin="mac_ax_flow", params={"_recipe": {"name": "netease-liked-songs"}},
            slot="desktop", node_id=1, status="running")
    db.add(r)
    db.flush()
    a = Attempt(run_id=r.id, node_id=1, lease_expires_at=utcnow() + timedelta(minutes=5))
    db.add(a)
    db.commit()
    dispatch.save_items(db, a, items)
    dispatch.save_items(db, a, items)          # 重复上传：应幂等
    dispatch.finish(db, a, status, complete=complete, incomplete_reason=None if complete else "达到条数上限")
    db.refresh(r)
    return r


def status(key):
    db.expire_all()
    return db.query(ResultItem).filter_by(item_key=key).one().status


def test_all():
    r1 = run([song("a", "A"), song("b", "B"), song("c", "C")])
    assert r1.stats["added"] == 3 and r1.item_count == 3, r1.stats

    # 播放量变了（易变字段）+ 歌词这次没取到（空值）：都不算修改；B 改了标题：算修改
    r2 = run([song("a", "A", plays=99), song("b", "B2"), song("c", "C")])
    assert (r2.stats["unchanged"], r2.stats["updated"]) == (2, 1), r2.stats

    r3 = run([song("a", "A", lyric="歌词"), song("b", "B2")])     # C 第一次没出现：疑似删除
    assert r3.stats["updated"] == 1 and r3.stats["missing"] == 1, r3.stats
    assert status("c") == "missing"

    r4 = run([song("a", "A", lyric=""), song("b", "B2")], complete=False)   # 没采完：不判断删除，歌词不被清空
    assert r4.stats["judged_delete"] is False and r4.stats["missing"] == 0, r4.stats
    db.expire_all()
    assert db.query(ResultItem).filter_by(item_key="a").one().data["lyric"] == "歌词"

    r5 = run([song("a", "A", lyric="歌词"), song("b", "B2")])     # C 第二次完整采集仍没出现：删除
    assert r5.stats["removed"] == 1 and status("c") == "deleted", r5.stats

    r6 = run([song("a", "A", lyric="歌词"), song("b", "B2"), song("c", "C"), song("d", "D")])
    assert (r6.stats["restored"], r6.stats["added"]) == (1, 1), r6.stats
    assert status("c") == "active"

    r7 = run([song("a", "A", lyric="歌词")], status="failed")    # 失败：不判断删除
    assert r7.stats["judged_delete"] is False and status("b") == "active"

    task.collect_mode = "incremental"
    db.commit()
    r8 = run([song("e", "E")])                                     # 增量模式：完整采完也不判断删除
    assert r8.stats["judged_delete"] is False and r8.stats["missing"] == 0 and status("a") == "active", r8.stats
    print("全部通过")


if __name__ == "__main__":
    test_all()
