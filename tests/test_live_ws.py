"""远程人工验证（实时通道）测试：起一个真的控制中心（uvicorn），节点用真浏览器打开滑块演示页，走 WebSocket + Chrome 录屏推流；
模拟的页面端也用 WebSocket 收画面、发「按下 → 移动 → 松开」，验证通过；顺便量一下「发出移动 → 收到新画面」的延迟。
另外测：页面端没登录连不上；节点令牌不对连不上。

运行：.venv/bin/python tests/test_live_ws.py
"""
import asyncio
import json
import os
import socket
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

import uvicorn  # noqa: E402
import websockets  # noqa: E402

from agent.sdk.context import Context  # noqa: E402
from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Node, Run, Task  # noqa: E402
from server.services import dispatch, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None
HTML = (Path(__file__).resolve().parents[1] / "agent/plugins/remote_demo/demo.html").read_text(encoding="utf-8")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_all():
    init_db()
    db = SessionLocal()
    node = Node(name="mac", token_hash=hash_token("nodetoken"), enabled=True, status="online", last_heartbeat=utcnow(),
                capabilities=[], plugins={"remote_demo": {"name": "remote_demo", "slot": "browser"}}, slots={"browser": 3})
    task = Task(name="演示", plugin="remote_demo", params={})
    db.add_all([node, task])
    db.commit()
    dispatch.trigger_task(db, task)
    at, run = dispatch.claim(db, node, {"browser": 3})
    run_id, attempt_id = run.id, at.id

    from server.main import app
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"
    stats: dict = {}

    async def viewer():
        url = f"ws://127.0.0.1:{port}/api/v1/runs/{run_id}/live/ws"
        for _ in range(100):                                       # 等节点开始推画面
            try:
                sock = await websockets.connect(url, additional_headers={"X-Admin-Token": "pw"}, proxy=None)
                break
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        frames = []

        async def collect():                                       # 记录每一帧到达的时间
            try:
                async for m in sock:
                    if isinstance(m, bytes):
                        frames.append(time.time() * 1000)
            except Exception:  # noqa: BLE001
                pass
        async with sock:
            first = await asyncio.wait_for(sock.recv(), 10)
            assert isinstance(first, bytes) and first[:2] == b"\xff\xd8"
            c = asyncio.create_task(collect())
            page = stats["page"]
            await page.evaluate("() => { window.__mt = []; addEventListener('mousemove', () => __mt.push(Date.now())); }")
            x0, x1, y = 452 / 1280, 834 / 1280, 397 / 720
            await sock.send(json.dumps({"events": [{"type": "down", "x": x0, "y": y}]}))
            await asyncio.sleep(0.3)
            sent = []
            for i in range(1, 31):                                 # 像人一样每 30ms 发一个点
                sent.append(time.time() * 1000)
                await sock.send(json.dumps({"events": [{"type": "moves", "points": [[x0 + (x1 - x0) * i / 30, y, 30]]}]}))
                await asyncio.sleep(0.03)
            await asyncio.sleep(0.5)
            mt = await page.evaluate("() => window.__mt")
            await sock.send(json.dumps({"events": [{"type": "up", "x": x1, "y": y}]}))
            moves = mt[-30:]                                       # 最后 30 次移动对应发出的 30 个点
            stats["input"] = [m - t for m, t in zip(moves, sent)]                       # 你拖 → 节点浏览器收到
            stats["frame"] = [min((f for f in frames if f >= m), default=m + 9999) - m for m in moves]   # 节点动了 → 你看到新画面
            try:
                await asyncio.wait_for(c, 8)
            except asyncio.TimeoutError:
                c.cancel()

    async def main():
        from playwright.async_api import async_playwright
        ctx = Context(base, "nodetoken", attempt_id, run_id, {}, Path(_tmp))
        logs = []
        ctx.log = lambda m, level="INFO": logs.append(m)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            await page.set_content(HTML)
            stats["page"] = page

            async def done():
                return await page.locator("#captcha").count() == 0
            v = asyncio.create_task(viewer())
            await ctx.remote_verify(page, done, "演示", timeout=40)
            ok = await page.locator("#ok").is_visible()
            await browser.close()
            await asyncio.wait_for(v, 10)
        return ok, logs

    ok, logs = asyncio.run(main())
    assert ok, logs
    assert any("实时通道已连接" in m for m in logs), logs                    # 走的是实时通道，不是轮询
    inp, frm = sorted(stats["input"]), sorted(stats["frame"])
    tot = sorted(i + f for i, f in zip(stats["input"], stats["frame"]))
    med = lambda v: v[len(v) // 2]                                         # noqa: E731
    print(f"实时通道延迟（30 个点，中位数 / 最慢）：拖动到达节点 {med(inp):.0f}/{inp[-1]:.0f}ms，"
          f"节点画面回来 {med(frm):.0f}/{frm[-1]:.0f}ms，合计 {med(tot):.0f}/{tot[-1]:.0f}ms")
    assert med(tot) < 300, tot
    db.expire_all()
    assert db.get(Run, run_id).status == "running"                          # 等待人工已解除

    # 鉴权：页面端没登录、节点令牌不对都连不上
    async def denied():
        for url, hdr in ((f"ws://127.0.0.1:{port}/api/v1/runs/{run_id}/live/ws", {}),
                         (f"ws://127.0.0.1:{port}/api/agent/v1/attempts/{attempt_id}/live/ws", {"Authorization": "Bearer bad"})):
            try:
                async with websockets.connect(url, additional_headers=hdr, proxy=None) as s:
                    await asyncio.wait_for(s.recv(), 2)
                raise AssertionError(f"不应该连上：{url}")
            except websockets.ConnectionClosed as e:
                assert e.rcvd is not None and e.rcvd.code in (4401, 4404), e
            except websockets.InvalidStatus:
                pass
    asyncio.run(denied())
    server.should_exit = True
    print("全部通过")


if __name__ == "__main__":
    test_all()
