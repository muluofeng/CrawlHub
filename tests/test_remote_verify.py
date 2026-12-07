"""远程人工验证测试：真浏览器打开本地滑块演示页 → 节点循环上传画面 → 控制中心页面提交拖动轨迹 → 节点重放 → 验证通过、会话结束。
另外测：一下瞬移的拖动不算（页面要求多次移动），点击 / 输入 / 结束按钮，接口校验。

运行：.venv/bin/python tests/test_remote_verify.py
"""
import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
os.environ["CRAWLHUB_ADMIN_PASSWORD"] = "pw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from agent.sdk.context import Context, PluginError  # noqa: E402
from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Node, Run, RunLog, Task  # noqa: E402
from server.services import dispatch, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None
HTML = (Path(__file__).resolve().parents[1] / "agent/plugins/remote_demo/demo.html").read_text(encoding="utf-8")


def setup():
    init_db()
    db = SessionLocal()
    node = Node(name="mac", token_hash=hash_token("nodetoken"), enabled=True, status="online", last_heartbeat=utcnow(),
                capabilities=[], plugins={"remote_demo": {"name": "remote_demo", "slot": "browser"}}, slots={"browser": 3})
    task = Task(name="演示", plugin="remote_demo", params={})
    db.add_all([node, task])
    db.commit()
    return db, node, task


def human(admin, run_id, plan, log):
    """模拟控制中心页面上的人：等画面出现后依次提交操作。"""
    deadline = time.time() + 30
    while time.time() < deadline:
        info = admin.get(f"/api/v1/runs/{run_id}/live").json()
        if info.get("active"):
            break
        time.sleep(0.2)
    log.append(("info", info))
    assert admin.get(f"/api/v1/runs/{run_id}/live/frame").content[:2] == b"\xff\xd8"     # JPEG 画面
    for events, wait in plan:
        r = admin.post(f"/api/v1/runs/{run_id}/live/events", json={"events": events})
        log.append(("post", r.status_code))
        time.sleep(wait)


def test_all():
    from playwright.async_api import async_playwright
    db, node, task = setup()
    from server.main import app
    admin = TestClient(app, headers={"X-Admin-Token": "pw"})
    agent_http = TestClient(app, base_url="http://testserver/api/agent/v1", headers={"Authorization": "Bearer nodetoken"})

    # 接口校验：没有会话时提交操作 → 400
    dispatch.trigger_task(db, task)
    at, run = dispatch.claim(db, node, {"browser": 3})
    assert admin.post(f"/api/v1/runs/{run.id}/live/events", json={"events": [{"type": "click", "x": .5, "y": .5}]}).status_code == 400
    assert admin.get(f"/api/v1/runs/{run.id}/live").json() == {"active": False}

    # 滑块：1280×720 视口里圆钮中心 (452, 397)，轨道右端约 x=828；拖到 834 保证到底
    def drag_pts(steps):
        x0, x1, y = 452 / 1280, 834 / 1280, 397 / 720
        return [[x0 + (x1 - x0) * i / steps, y, i * 25] for i in range(steps + 1)]

    async def scenario(plan, timeout=40):
        ctx = Context("http://testserver", "nodetoken", at.id, run.id, {}, Path(_tmp))
        ctx._http = agent_http
        log = []
        th = threading.Thread(target=human, args=(admin, run.id, plan, log), daemon=True)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            await page.set_content(HTML)

            async def done():
                return await page.locator("#captcha").count() == 0
            th.start()
            err = None
            try:
                await ctx.remote_verify(page, done, "演示", timeout=timeout, interval=0.3)
            except PluginError as e:
                err = e
            ok = await page.locator("#ok").is_visible()
            await browser.close()
        th.join(5)
        return err, ok, log

    # 1. 瞬移（只有起点终点两个点）不算 → 再点一下 → 再按人手节奏拖过去 → 通过，会话关闭
    plan = [([{"type": "drag", "points": [drag_pts(1)[0], drag_pts(1)[-1]]}], 1.0),
            ([{"type": "click", "x": 0.5, "y": 0.2}], 0.5),
            ([{"type": "drag", "points": drag_pts(20)}], 0.5)]
    err, ok, log = asyncio.run(scenario(plan))
    assert err is None and ok, (err, log)
    assert log[0][1]["w"] == 1280 and all(x[1] == 200 for x in log[1:]), log
    assert admin.get(f"/api/v1/runs/{run.id}/live").json() == {"active": False}                     # 通过后会话结束
    db.expire_all()
    assert db.get(Run, run.id).status == "running"                                                   # 等待人工已解除
    msgs = [m for (m,) in db.query(RunLog.message).filter(RunLog.run_id == run.id)]
    assert msgs == ["远程操作：拖动", "远程操作：点击", "远程操作：拖动"], msgs                         # 每次人工操作都记日志

    # 1b. 实时拖动：按下 → 分几批发移动的点（带间隔毫秒）→ 松开，节点边收边移动，同样能通过
    pts = drag_pts(24)
    batches = [[[p[0], p[1], 25] for p in pts[i:i + 6]] for i in range(1, len(pts), 6)]
    live_plan = [([{"type": "down", "x": pts[0][0], "y": pts[0][1]}], 0.1)] + \
        [([{"type": "moves", "points": b}], 0.1) for b in batches] + \
        [([{"type": "up", "x": pts[-1][0], "y": pts[-1][1]}], 0.3)]
    err, ok, log = asyncio.run(scenario(live_plan))
    assert err is None and ok, (err, log)
    assert all(x[1] == 200 for x in log[1:]), log

    # 2. 人点了「结束」但没通过 → need_login 失败（采集运行会暂停）
    err, ok, log = asyncio.run(scenario([([{"type": "end"}], 0.2)]))
    assert isinstance(err, PluginError) and err.error_type == "need_login" and "手动结束" in str(err) and not ok, err

    # 3. 没人处理 → 超时
    err, ok, _ = asyncio.run(scenario([], timeout=3))
    assert isinstance(err, PluginError) and "没有完成验证" in str(err)

    # 4. 接口校验：不支持的操作、过长的输入
    from server.services import live
    live.put_frame(at.id, b"\xff\xd8x", 10, 10, "u", "r")
    assert admin.post(f"/api/v1/runs/{run.id}/live/events", json={"events": [{"type": "eval", "js": "x"}]}).status_code == 400
    assert admin.post(f"/api/v1/runs/{run.id}/live/events", json={"events": [{"type": "type", "text": "x" * 300}]}).status_code == 400
    assert TestClient(app).get(f"/api/v1/runs/{run.id}/live/frame").status_code == 401             # 要登录
    # 5. 视频流：有新画面就推一帧（multipart/x-mixed-replace），远程处理结束就断开
    def later():
        time.sleep(0.3)
        live.put_frame(at.id, b"\xff\xd8second", 10, 10, "u", "r")
        time.sleep(0.3)
        live.end(at.id)
    threading.Thread(target=later, daemon=True).start()
    r = admin.get(f"/api/v1/runs/{run.id}/live/stream")
    assert r.headers["content-type"].startswith("multipart/x-mixed-replace")
    assert r.content.count(b"--frame") == 2 and b"second" in r.content, r.content[:200]
    assert admin.get(f"/api/v1/runs/{run.id}/live/stream").status_code == 404                     # 结束后没有流
    print("全部通过")


if __name__ == "__main__":
    test_all()
