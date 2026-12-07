"""媒体平台专用表测试：知乎结果入通用表后同步写 zhihu_content / zhihu_comment，状态跟着变化识别走。

运行：.venv/bin/python tests/test_stores.py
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

from server import stores  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Attempt, Run, Task, ZhihuComment, ZhihuContent  # noqa: E402
from server.services import dispatch  # noqa: E402

init_db()
db = SessionLocal()
task = Task(name="zh", plugin="zhihu_search", params={}, collect_mode="full")
db.add(task)
db.commit()


def run(items, complete=True):
    r = Run(task_id=task.id, plugin="zhihu_search", params={}, slot="browser", status="running")
    db.add(r)
    db.flush()
    a = Attempt(run_id=r.id, node_id=1, lease_expires_at=utcnow() + timedelta(minutes=5))
    db.add(a)
    db.commit()
    dispatch.save_items(db, a, items)
    dispatch.finish(db, a, "success", complete=complete)
    return r


def content(cid, vote, fav=None):
    return {"platform": "zhihu", "item_type": "content", "item_key": f"answer:{cid}", "keyword": "kw",
            "data": {"content_id": cid, "content_type": "answer", "title": f"T{cid}", "voteup_count": vote,
                     "favorites_count": fav, "comment_count": 2, "author_name": "作者"}}


def comment(cid, content_id, like, root=""):
    return {"platform": "zhihu", "item_type": "comment", "item_key": cid, "keyword": "kw",
            "data": {"comment_id": cid, "content_id": content_id, "content": f"评论{cid}", "like_count": like,
                     "parent_comment_id": "0", "root_comment_id": root}}


def test_all():
    run([content("a", 10, 3), content("b", 5), comment("c1", "a", 9), comment("c2", "a", 20), comment("c3", "a", 1, root="c2")])
    db.expire_all()
    assert db.query(ZhihuContent).count() == 2 and db.query(ZhihuComment).count() == 3
    st = stores.get("zhihu")
    page = st.list_comments(db, "a", page=1, size=10)
    assert page["root_total"] == 2 and [c["comment_id"] for c in page["items"]] == ["c2", "c1"], page
    assert page["items"][0]["replies"][0]["comment_id"] == "c3"
    assert db.query(ZhihuComment).filter_by(comment_id="c1").one().parent_comment_id is None   # 0 → 空
    lst = st.list_contents(db, sort="voteup")
    assert [r["content_id"] for r in lst["items"]] == ["a", "b"] and lst["items"][0]["collected_comments"] == 3

    # 修改同步到平台表；空值不覆盖旧收藏数
    run([content("a", 12, None), content("b", 5), comment("c1", "a", 9), comment("c2", "a", 20), comment("c3", "a", 1, root="c2")])
    db.expire_all()
    a = db.query(ZhihuContent).filter_by(content_id="a").one()
    assert a.voteup_count == 12 and a.favorites_count == 3, (a.voteup_count, a.favorites_count)

    # 删除识别：b 连续两轮完整采集没出现 → 平台表状态也变成 deleted
    run([content("a", 12), comment("c1", "a", 9), comment("c2", "a", 20), comment("c3", "a", 1, root="c2")])
    run([content("a", 12), comment("c1", "a", 9), comment("c2", "a", 20), comment("c3", "a", 1, root="c2")])
    db.expire_all()
    assert db.query(ZhihuContent).filter_by(content_id="b").one().status == "deleted"
    assert "content_id" in st.export_csv(db, "content").splitlines()[0]
    print("全部通过")


if __name__ == "__main__":
    test_all()
