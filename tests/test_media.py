"""媒体下载测试：ctx.save_media 从（本地假的）图片服务器下载 → 上传控制中心 → 已有的不再下载 → /media 能取回（要登录）。
平台表的 *_local 列同步。

运行：.venv/bin/python tests/test_media.py
"""
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
os.environ["CRAWLHUB_ADMIN_PASSWORD"] = "pw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from agent.sdk.context import Context  # noqa: E402
from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import DouyinAweme, Node, Task  # noqa: E402
from server.services import dispatch, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None
hits = []
JPG = b"\xff\xd8\xff" + b"0" * 1000


class H(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        hits.append((self.path, self.headers.get("Referer")))
        if self.path == "/404.jpg":
            self.send_response(404)
            self.end_headers()
            return
        body = JPG if self.path.endswith(".jpg") else b"MP4DATA"
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg" if self.path.endswith(".jpg") else "video/mp4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_all():
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    init_db()
    db = SessionLocal()
    meta = {"name": "douyin_search", "slot": "browser"}
    node = Node(name="mac", token_hash=hash_token("nodetoken"), enabled=True, status="online", last_heartbeat=utcnow(),
                capabilities=[], plugins={"douyin_search": meta}, slots={"browser": 3})
    task = Task(name="抖音", plugin="douyin_search", params={})
    db.add_all([node, task])
    db.commit()
    dispatch.trigger_task(db, task)
    at, run = dispatch.claim(db, node, {"browser": 3})

    from server.main import app
    client = TestClient(app, base_url="http://testserver/api/agent/v1", headers={"Authorization": "Bearer nodetoken"})
    ctx = Context("http://testserver", "nodetoken", at.id, run.id, {}, Path(_tmp))
    ctx._http = client
    alerts = []
    ctx.alert = lambda cat, msg, level="warning", **d: alerts.append((cat, msg))

    files = [("cover", f"{base}/c.jpg"), ("img_01", f"{base}/1.jpg"), ("img_02", f"{base}/404.jpg"), ("video", f"{base}/v.mp4")]
    out = ctx.save_media("douyin", "777", files, referer="https://www.douyin.com/")
    assert set(out) == {"cover", "img_01", "video"}, out
    assert out["cover"] == "/media/douyin/777/cover.jpg" and out["video"] == "/media/douyin/777/video.mp4"
    assert all(r == "https://www.douyin.com/" for _, r in hits)
    assert len(alerts) == 1 and "img_02" in alerts[0][1]                 # 404 的记告警，不影响别的
    n = len(hits)
    again = ctx.save_media("douyin", "777", files[:2])                    # 已有的不再下载
    assert again == {k: out[k] for k in ("cover", "img_01")} and len(hits) == n

    admin = TestClient(app)
    assert admin.get(out["cover"]).status_code == 401                     # 要登录
    r = admin.get(out["cover"], headers={"X-Admin-Token": "pw"})
    assert r.status_code == 200 and r.content == JPG
    assert admin.get("/media/%2e%2e/t.db", headers={"X-Admin-Token": "pw"}).status_code == 404

    # 多级内容ID：<公众号>/<文章>，头像在公众号目录下；. 和 .. 不能跳出媒体目录
    nested = ctx.save_media("wechat", "Mz==/2247_1", [("img_01", f"{base}/1.jpg")])
    assert nested["img_01"] == "/media/wechat/Mz__/2247_1/img_01.jpg", nested
    head = ctx.save_media("wechat", "Mz==", [("avatar", f"{base}/c.jpg")])
    assert head["avatar"] == "/media/wechat/Mz__/avatar.jpg", head
    assert ctx.save_media("wechat", "Mz==", [("avatar", f"{base}/c.jpg")]) == head      # 账号目录里只看文件，不受子目录影响
    evil = ctx.save_media("wechat", "../../etc/x", [("img_01", f"{base}/1.jpg")])
    assert evil["img_01"] == "/media/wechat/_/_/etc/x/img_01.jpg", evil
    assert admin.get(nested["img_01"], headers={"X-Admin-Token": "pw"}).content == JPG

    # 改保存目录：校验绝对路径；新文件存到新目录；旧目录里的照样能看、也算「已有」不重复下载
    assert admin.put("/api/v1/settings", headers={"X-Admin-Token": "pw"}, json={"media_dir": "relative/dir"}).status_code == 400
    newdir = Path(tempfile.mkdtemp()) / "media2"
    r = admin.put("/api/v1/settings", headers={"X-Admin-Token": "pw"}, json={"media_dir": str(newdir)})
    assert r.status_code == 200 and r.json()["media_dir"] == str(newdir) and r.json()["media_dir_default"].endswith("media")
    n = len(hits)
    out2 = ctx.save_media("douyin", "777", files[:2] + [("img_03", f"{base}/3.jpg")])
    assert len(hits) == n + 1 and (newdir / "douyin" / "777" / "img_03.jpg").exists()      # 只下了新的那张
    assert out2["cover"] == out["cover"]
    assert admin.get(out["cover"], headers={"X-Admin-Token": "pw"}).status_code == 200      # 旧目录的文件
    assert admin.get(out2["img_03"], headers={"X-Admin-Token": "pw"}).content == JPG        # 新目录的文件
    assert admin.put("/api/v1/settings", headers={"X-Admin-Token": "pw"}, json={"media_dir": ""}).json()["media_dir"] == ""
    assert admin.get(out2["img_03"], headers={"X-Admin-Token": "pw"}).status_code == 200    # 改回默认后，用过的目录还能找

    # 平台表同步本地副本列
    dispatch.save_items(db, at, [{"platform": "douyin", "item_type": "aweme", "item_key": "777",
                                  "data": {"aweme_id": "777", "title": "t", "cover_local": out["cover"], "music_url": "m"}}])
    row = db.query(DouyinAweme).filter_by(aweme_id="777").one()
    assert row.cover_local == out["cover"] and row.music_url == "m"
    srv.shutdown()
    print("全部通过")


if __name__ == "__main__":
    test_all()
