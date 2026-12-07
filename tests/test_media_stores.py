"""抖音 / 小红书专用表测试：插件结果入通用表后同步写平台表；评论按各自的时间列、一级评论分页；Excel 三个工作表。

运行：.venv/bin/python tests/test_media_stores.py
"""
import io
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.plugins.douyin_search.helper import extract_aweme, extract_comment as dy_comment  # noqa: E402
from agent.plugins.xhs_search.helper import extract_comment as xhs_comment, extract_note  # noqa: E402
from server import stores  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Attempt, DouyinAweme, DouyinAwemeComment, Run, Task, XhsNote, XhsNoteComment  # noqa: E402
from server.services import dispatch  # noqa: E402

init_db()
db = SessionLocal()


def run(plugin, items):
    t = Task(name=plugin, plugin=plugin, params={}, collect_mode="incremental")
    db.add(t)
    db.flush()
    r = Run(task_id=t.id, plugin=plugin, params={}, slot="browser", status="running")
    db.add(r)
    db.flush()
    a = Attempt(run_id=r.id, node_id=1, lease_expires_at=utcnow() + timedelta(minutes=5))
    db.add(a)
    db.commit()
    dispatch.save_items(db, a, items)
    dispatch.finish(db, a, "success", complete=False)


def test_douyin():
    aw = extract_aweme({"aweme_id": "a1", "desc": "第一行\n更多", "create_time": 1700000000, "statistics": {"digg_count": 9},
                        "author": {"nickname": "作者", "sec_uid": "S"}, "video": {"cover": {"url_list": ["https://c"]}}})
    c1 = dy_comment("a1", {"cid": "c1", "text": "一级", "digg_count": 3, "create_time": 1700000100, "user": {"nickname": "甲"}})
    c2 = dy_comment("a1", {"cid": "c2", "text": "回复", "digg_count": 1, "create_time": 1700000200, "reply_id": "c1",
                           "user": {"nickname": "乙"}}, root_id="c1")
    run("douyin_search", [{"platform": "douyin", "item_type": "aweme", "item_key": "a1", "keyword": "k", "data": aw},
                          {"platform": "douyin", "item_type": "comment", "item_key": "c1", "keyword": "k", "data": c1},
                          {"platform": "douyin", "item_type": "comment", "item_key": "c2", "keyword": "k", "data": c2}])
    db.expire_all()
    row = db.query(DouyinAweme).one()
    assert (row.title, row.liked_count, row.nickname) == ("第一行", 9, "作者"), (row.title, row.liked_count)
    assert db.query(DouyinAwemeComment).count() == 2
    st = stores.get("douyin")
    page = st.list_comments(db, "a1")
    assert page["root_total"] == 1 and page["items"][0]["replies"][0]["comment_id"] == "c2", page
    lst = st.list_contents(db, sort="liked")
    assert lst["items"][0]["collected_comments"] == 2


def test_xhs():
    n = extract_note({"note_id": "n1", "title": "笔记", "desc": "正文", "time": 1730000000000,
                      "interact_info": {"liked_count": "1.2万"}, "user": {"user_id": "u", "nickname": "博主"}}, "tok")
    c = xhs_comment("n1", {"id": "x1", "content": "评论", "like_count": "5", "create_time": 1730000001000,
                           "user_info": {"user_id": "v", "nickname": "丙"}})
    run("xhs_search", [{"platform": "xhs", "item_type": "note", "item_key": "n1", "keyword": "k", "data": n},
                       {"platform": "xhs", "item_type": "comment", "item_key": "x1", "keyword": "k", "data": c}])
    db.expire_all()
    row = db.query(XhsNote).one()
    assert row.liked_count == 12000 and row.note_url.endswith("xsec_source=pc_search")
    assert db.query(XhsNoteComment).one().like_count == 5
    st = stores.get("xhs")
    assert st.list_comments(db, "n1", sort="time")["root_total"] == 1
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(st.export_xlsx(db)))
    assert wb.sheetnames == ["内容", "评论", "作者"] and wb["内容"].max_row == 2


if __name__ == "__main__":
    test_douyin()
    test_xhs()
    print("全部通过")
