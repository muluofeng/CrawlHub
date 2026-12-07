"""插件运行上下文 ctx（在执行子进程内使用）。

参考 Crawlab Runner 的做法：Agent 启动子进程时注入 CRAWLHUB_SERVER / CRAWLHUB_TOKEN / CRAWLHUB_ATTEMPT_ID
等环境变量，插件通过 ctx 直接把结果、附件、等待人工状态上报给控制中心；
日志写到 stdout，由 Agent 统一采集上传（stderr 同样采集）。
"""
import asyncio
import random
import sys
import time
from pathlib import Path
from typing import Any, Optional, Union

import httpx


class PluginError(Exception):
    """插件主动失败。error_type 决定是否重试：
    network / timeout 可重试；need_login / no_permission / unsupported / sign_invalid / error 不重试。"""

    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type


class AttemptInvalid(Exception):
    """控制中心返回 409：本次执行尝试已失效（租约过期 / 已取消），应立即停止。"""


class Context:
    def __init__(self, server: str, token: str, attempt_id: int, run_id: int, params: dict,
                 data_dir: Path, headless: bool = True):
        self.attempt_id = attempt_id
        self.run_id = run_id
        self.params = params
        self.data_dir = data_dir
        self.headless = headless
        self.complete: Optional[bool] = None       # 是否把范围完整采完，见 mark_complete
        self.incomplete_reason: Optional[str] = None
        self.output: Optional[dict] = None         # 结构化返回值，见 set_output
        self.last_new: list = []                   # 最近一次 save_items 里新出现的 item_key
        self.checkpoint: dict = dict(params.get("_checkpoint") or {})   # 断点进度：重试 / 换号时控制中心传回来的
        # 账号绑定的代理（领取时控制中心下发）：插件的接口请求经环境变量走代理，浏览器见 browser.persistent_context
        self.proxy: Optional[str] = params.get("_proxy") or None
        self._server, self._token = server.rstrip("/"), token
        # 和控制中心通信不走代理（trust_env=False：不读 HTTP_PROXY 等环境变量）
        self._http = httpx.Client(base_url=server.rstrip("/") + "/api/agent/v1",
                                  headers={"Authorization": f"Bearer {token}"}, timeout=30, trust_env=False)

    # ---------------- 基础 ----------------
    def _call(self, method: str, path: str, **kw) -> Any:
        last: Optional[Exception] = None
        for i in range(3):
            try:
                r = self._http.request(method, path, **kw)
                if r.status_code == 409:
                    raise AttemptInvalid(r.text)
                r.raise_for_status()
                return r.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                last = e
                time.sleep(1 + i)
        raise PluginError("network", f"请求控制中心失败：{last}")

    def log(self, message: str, level: str = "INFO"):
        """日志写 stdout，Agent 负责上传。格式：@@LEVEL@@消息"""
        for line in str(message).splitlines() or [""]:
            print(f"@@{level.upper()}@@{line}", flush=True)

    def alert(self, category: str, message: str, level: str = "warning", **detail):
        """记一条告警（同时写一行 WARN 日志），在控制中心「告警记录」页按类型、平台、账号查。不会让运行失败。

        category：forbidden 被拦截 / captcha 验证码 / fetch_error 接口异常 / not_found 内容不存在 / account 账号异常 / error 其他；
        detail：接口地址、状态码、响应片段等，方便排查（别放 Cookie、Token）。
        """
        self.log(message, "ERROR" if level == "error" else "WARN")
        try:
            self._http.post(f"/attempts/{self.attempt_id}/alerts",
                            json={"category": category, "level": level, "message": str(message)[:4000],
                                  "detail": {k: (v if isinstance(v, (int, float, bool)) or v is None else str(v)[:1000])
                                             for k, v in detail.items()} or None})
        except Exception:  # noqa: BLE001  告警上报失败不影响采集
            pass

    def fail(self, error_type: str, message: str):
        raise PluginError(error_type, message)

    # ---------------- 结果 ----------------
    def save_items(self, items: list[dict]) -> int:
        """上报结果。每条需要 platform、item_type、item_key、data，可选 keyword、raw。

        调用后 self.last_new 是这批里「这一轮之前没采到过」的 item_key 列表（判断「只采新发布的」用）。
        """
        saved, self.last_new = 0, []
        for i in range(0, len(items), 100):
            r = self._call("POST", f"/attempts/{self.attempt_id}/items", json={"items": items[i:i + 100]})
            saved += r["saved"]
            self.last_new += list(r.get("new") or [])
        return saved

    def recent_fetched(self, platform: str, keys: list, days: int) -> dict:
        """这些内容最近 days 天有没有被（任何任务）采过：{key: {"saved": bool, "comments": bool}}，没采过的不在里面。"""
        out: dict = {}
        for i in range(0, len(keys), 200):
            r = self._call("POST", f"/attempts/{self.attempt_id}/fetch-marks/query",
                           json={"platform": platform, "keys": keys[i:i + 200], "days": days})
            out.update(r.get("items") or {})
        return out

    def mark_fetched(self, platform: str, keys: list, saved: bool = False, comments: bool = False):
        """记下这些内容刚采过（saved：内容本身；comments：评论），给「最近采过的跳过」用。"""
        for i in range(0, len(keys), 200):
            self._call("POST", f"/attempts/{self.attempt_id}/fetch-marks",
                       json={"platform": platform, "keys": keys[i:i + 200], "saved": saved, "comments": comments})

    MEDIA_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/avif": ".avif", "image/gif": ".gif",
                 "image/heic": ".heic", "video/mp4": ".mp4", "video/quicktime": ".mov", "audio/mpeg": ".mp3", "audio/mp4": ".m4a"}

    def save_media(self, platform: str, item_key: str, files: list, referer: str = "", user_agent: str = "",
                   max_mb: int = 500, workers: int = 4) -> dict:
        """下载封面 / 图片 / 视频并上传到控制中心，返回 {文件名: /media/… 地址}。

        files：[(文件名不带扩展名, 原地址)]，如 [("cover", url), ("img_01", url), ("video", url)]。
        这条内容已经存过的文件不再下载；下载走本进程的代理设置（账号绑定的代理）；单个失败只记告警，不影响采集。
        同时下载 workers 个（默认 4）。
        这是同步方法，异步插件里用 await asyncio.to_thread(ctx.save_media, …) 调。
        """
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        try:
            have = self._call("GET", f"/attempts/{self.attempt_id}/media",
                              params={"platform": platform, "item_key": item_key})["files"]
        except PluginError:
            have = {}
        out: dict = {}
        headers = {"User-Agent": user_agent or "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                                               "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"}
        if referer:
            headers["Referer"] = referer
        todo = []
        for name, url in files:
            if not url:
                continue
            if name in have:
                out[name] = have[name]
            else:
                todo.append((name, url))

        def one(name: str, url: str):
            try:
                with tempfile.TemporaryFile() as tmp:
                    with httpx.Client(follow_redirects=True, timeout=60, headers=headers) as c:
                        with c.stream("GET", url) as r:
                            r.raise_for_status()
                            ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
                            size = 0
                            for chunk in r.iter_bytes(1 << 20):
                                size += len(chunk)
                                if size > max_mb << 20:
                                    raise ValueError(f"超过 {max_mb}MB，跳过")
                                tmp.write(chunk)
                    tmp.seek(0)
                    ext = self.MEDIA_EXT.get(ctype) or (".mp4" if name == "video" else ".jpg")
                    res = self._http.post(f"/attempts/{self.attempt_id}/media",
                                          data={"platform": platform, "item_key": item_key, "name": name + ext},
                                          files={"file": (name + ext, tmp)}, timeout=300)
                    if res.status_code == 409:
                        raise AttemptInvalid(res.text)
                    res.raise_for_status()
                    return res.json()["url"]
            except AttemptInvalid:
                raise
            except Exception as e:  # noqa: BLE001  单个文件失败不影响采集
                self.alert("fetch_error", f"{platform} {item_key} 的{name}下载失败：{str(e)[:150]}", url=url[:500])
            return None

        if len(todo) <= 1 or workers <= 1:
            got = [one(n, u) for n, u in todo]
        else:
            with ThreadPoolExecutor(max_workers=min(workers, len(todo)), thread_name_prefix="media") as pool:
                got = list(pool.map(lambda f: one(*f), todo))   # map 按顺序返回；AttemptInvalid 在这里抛出
        for (name, _), u in zip(todo, got):
            if u:
                out[name] = u
        return out

    def save_checkpoint(self, data: dict):
        """保存断点进度（整份覆盖）。进程崩溃、节点掉线、额度用完换号后，下一次尝试从这里继续。"""
        self.checkpoint = data
        self._call("PUT", f"/attempts/{self.attempt_id}/checkpoint", json=data)

    def set_output(self, output: dict):
        """把结构化结果交回控制中心（存到运行记录的 output）。探查类插件用它代替 save_items。"""
        self.output = output

    def mark_complete(self, complete: bool, reason: str = ""):
        """声明这次是否把范围完整采完（如列表从头翻到尾、没跳过任何一条）。

        只有完整采完的运行，控制中心才会判断「以前有、这次没有」= 删除；不调用按没采完处理。"""
        self.complete = bool(complete)
        self.incomplete_reason = None if complete else (reason or "没采完")

    def upload_artifact(self, kind: str, data: Union[bytes, str, Path], filename: str = "file") -> str:
        """上传附件（qrcode / screenshot / file），返回控制中心中的地址。"""
        if isinstance(data, (str, Path)):
            p = Path(data)
            content, filename = p.read_bytes(), filename if filename != "file" else p.name
        else:
            content = data
        res = self._call("POST", f"/attempts/{self.attempt_id}/artifacts", data={"kind": kind},
                         files={"file": (filename, content)})
        return res["url"]

    # ---------------- 等待人工 / 取消 ----------------
    def wait_human(self, message: str):
        """进入「等待人工处理」（如扫码、过验证码），控制中心页面会提示并展示二维码。"""
        self._call("POST", f"/attempts/{self.attempt_id}/human", json={"waiting": True, "message": message})
        self.log(f"等待人工处理：{message}", "WARN")

    def human_done(self):
        self._call("POST", f"/attempts/{self.attempt_id}/human", json={"waiting": False})
        self.log("人工处理完成，继续执行")

    # ---------------- 远程人工验证 ----------------
    async def remote_verify(self, page, is_done, reason: str, timeout: int = 600, interval: float = 0.5) -> None:
        """平台要求验证（滑块、点图、文字验证码）时交给人：把浏览器画面实时传到控制中心运行详情页的「远程处理」，
        人在网页上拖动 / 点击 / 输入，这里同步在浏览器里执行（拖动保留人的轨迹和快慢），直到 is_done() 为真。
        优先走 WebSocket + Chrome 录屏推流（画面一变就推、操作马上到，跟手）；连不上就退回截图轮询。
        无头浏览器也能用。超时或人点了「结束」但还没通过，以 need_login 失败（采集运行会暂停、断点保留）。
        is_done：async () -> bool，判断验证是否已经通过。"""
        self.wait_human(f"{reason}：到控制中心这次运行的详情页，在「远程处理」画面里完成验证（拖滑块、点图片、输入文字）")
        deadline = time.time() + timeout
        try:
            try:
                if await self._remote_verify_ws(page, is_done, reason, deadline):
                    return
            except PluginError:
                raise
            except AttemptInvalid:
                raise
            except Exception as e:  # noqa: BLE001  WebSocket / 录屏用不了：退回截图轮询
                self.log(f"实时通道不可用，改用截图轮询（{type(e).__name__}: {str(e)[:120]}）", "WARN")
            await self._remote_verify_poll(page, is_done, reason, max(5, int(deadline - time.time())), interval)
        finally:
            try:
                self._http.post(f"/attempts/{self.attempt_id}/live/end", timeout=10)
            except Exception:  # noqa: BLE001
                pass

    async def _remote_verify_ws(self, page, is_done, reason: str, deadline: float) -> bool:
        """WebSocket + CDP 录屏推流。通过返回 True；连接断了返回 False（调用方退回轮询）；超时 / 人结束抛 PluginError。"""
        import asyncio
        import base64
        import json as _json
        import websockets

        self._live_dragging = False
        vp = page.viewport_size or {"width": 1920, "height": 1080}
        url = self._server.replace("https://", "wss://").replace("http://", "ws://") + \
            f"/api/agent/v1/attempts/{self.attempt_id}/live/ws"
        async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {self._token}"},
                                      max_size=None, open_timeout=5, proxy=None) as ws:
            await ws.send(_json.dumps({"type": "meta", "w": vp["width"], "h": vp["height"], "url": page.url, "reason": reason}))
            cdp = await page.context.new_cdp_session(page)
            latest: dict = {"frame": None}
            fresh = asyncio.Event()

            async def ack(session_id):
                try:
                    await cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
                except Exception:  # noqa: BLE001  页面关掉时的回执失败不用管
                    pass

            def on_frame(params):
                latest["frame"] = base64.b64decode(params["data"])
                fresh.set()
                asyncio.ensure_future(ack(params["sessionId"]))
            cdp.on("Page.screencastFrame", on_frame)
            await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 55, "maxWidth": vp["width"],
                                                     "maxHeight": vp["height"], "everyNthFrame": 1})
            try:                                       # 先推一张完整截图，静止页面也有画面
                latest["frame"] = await page.screenshot(type="jpeg", quality=55)
                fresh.set()
            except Exception:  # noqa: BLE001
                pass
            events: asyncio.Queue = asyncio.Queue()

            async def sender():                        # 只推最新一帧：网络慢时丢掉中间帧，不越积越多
                last_meta = 0.0
                while True:
                    try:
                        await asyncio.wait_for(fresh.wait(), 3)
                    except asyncio.TimeoutError:
                        pass
                    if fresh.is_set():
                        fresh.clear()
                        await ws.send(latest["frame"])
                    if time.time() - last_meta > 3:    # 心跳 + 页面地址
                        last_meta = time.time()
                        await ws.send(_json.dumps({"type": "meta", "url": page.url}))

            async def receiver():
                async for msg in ws:
                    d = _json.loads(msg)
                    if d.get("events"):
                        await events.put(d["events"])
            tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
            self.log("远程处理：实时通道已连接（录屏推流）")
            gave_up, check_at, last_check = False, 0.0, 0.0
            try:
                while time.time() < deadline:
                    if any(t.done() for t in tasks):    # 连接断了：交给轮询接着处理
                        for t in tasks:
                            if t.done() and t.exception():
                                self.log(f"实时通道断开：{t.exception()}", "WARN")
                        return False
                    try:
                        evs = await asyncio.wait_for(events.get(), 0.25)
                    except asyncio.TimeoutError:
                        evs = None
                    if evs:
                        gave_up = await self._run_events(page, evs, vp) or gave_up
                        if not self._live_dragging:      # 点击 / 松开之后：等页面反应一下再检查
                            check_at = time.time() + 0.8
                    now = time.time()
                    if not self._live_dragging and (gave_up or (check_at and now >= check_at) or now - last_check > 2):
                        last_check, check_at = now, 0.0
                        try:
                            done = await is_done()
                        except Exception:  # noqa: BLE001
                            done = False
                        if done:
                            self.human_done()
                            self.log("远程验证已通过，继续采集")
                            return True
                        if gave_up:
                            raise PluginError("need_login", f"远程处理被手动结束，但验证还没有通过（{reason}）")
                raise PluginError("need_login", f"规定时间内没有完成验证（{reason}）：运行已暂停，处理完后点「继续」")
            finally:
                for t in tasks:
                    t.cancel()
                try:
                    await cdp.send("Page.stopScreencast")
                    await cdp.detach()
                except Exception:  # noqa: BLE001
                    pass

    async def _remote_verify_poll(self, page, is_done, reason: str, timeout: int, interval: float) -> None:
        """退路：截图轮询（每轮截图上传、取操作；两帧之间每 0.1 秒轻量取一次操作）。"""
        import asyncio
        start, last_check, gave_up = time.time(), 0.0, False
        self._live_dragging = False                    # 实时拖动中（按下了还没松开）：加快截图和取操作，画面跟手
        try:
            while time.time() - start < timeout:
                vp = page.viewport_size or {"width": 1920, "height": 1080}
                try:
                    shot = await page.screenshot(type="jpeg", quality=35 if self._live_dragging else 55, animations="allow",
                                                 caret="initial")
                except Exception:  # noqa: BLE001  页面正在跳转时截图会失败，下一轮再截
                    shot = None
                events = await asyncio.to_thread(self._live_frame, shot, vp, page.url, reason) if shot else []
                gave_up = await self._run_events(page, events, vp) or gave_up
                if self._live_dragging:                   # 拖动中：不检查、不等，马上截下一帧（画面跟手）
                    continue
                if events:
                    await asyncio.sleep(0.8)              # 等页面对操作做出反应
                if events or gave_up or time.time() - last_check > 2:
                    last_check = time.time()
                    try:
                        done = await is_done()
                    except Exception:  # noqa: BLE001
                        done = False
                    if done:
                        self.human_done()
                        self.log("远程验证已通过，继续采集")
                        return
                    if gave_up:
                        raise PluginError("need_login", f"远程处理被手动结束，但验证还没有通过（{reason}）")
                # 两帧之间每 0.1 秒轻量地取一下操作：人一按下，节点马上跟上，不用等下一帧
                waited = 0.0
                while waited < interval:
                    await asyncio.sleep(0.1)
                    waited += 0.1
                    polled = await asyncio.to_thread(self._live_poll)
                    if polled:
                        gave_up = await self._run_events(page, polled, vp) or gave_up
                        if not self._live_dragging:      # 点击 / 松开之后：等页面反应，下一轮马上检查是否通过
                            await asyncio.sleep(0.8)
                            last_check = 0.0
                        break
            raise PluginError("need_login", f"规定时间内没有完成验证（{reason}）：运行已暂停，处理完后点「继续」")
        finally:
            pass

    async def _run_events(self, page, events: list, vp: dict) -> bool:
        """依次执行页面提交的操作；返回人有没有点「结束」。"""
        gave_up = False
        for ev in events:
            if ev.get("type") == "end":
                gave_up = True
                continue
            try:
                await self._replay(page, ev, vp)
            except Exception as e:  # noqa: BLE001
                self.log(f"远程操作执行失败：{str(e)[:150]}", "WARN")
        return gave_up

    def _live_poll(self) -> list:
        try:
            r = self._http.get(f"/attempts/{self.attempt_id}/live/events", timeout=5)
        except httpx.TransportError:
            return []
        if r.status_code == 409:
            raise AttemptInvalid(r.text)
        return list(r.json().get("events") or []) if r.status_code == 200 else []

    def _live_frame(self, shot: bytes, vp: dict, url: str, reason: str) -> list:
        """上传一帧画面，返回页面上提交的操作。网络抖动时这一帧作废，返回空。"""
        try:
            r = self._http.post(f"/attempts/{self.attempt_id}/live/frame",
                                data={"w": str(vp["width"]), "h": str(vp["height"]), "url": url or "", "reason": reason},
                                files={"file": ("frame.jpg", shot, "image/jpeg")}, timeout=15)
        except httpx.TransportError:
            return []
        if r.status_code == 409:
            raise AttemptInvalid(r.text)
        if r.status_code != 200:
            return []
        return list(r.json().get("events") or [])

    async def _replay(self, page, ev: dict, vp: dict):
        """在浏览器里重放一个人工操作。坐标是相对画面的比例（0～1）。"""
        import asyncio
        w, h = vp["width"], vp["height"]

        def xy(x, y):
            return max(0.0, min(w - 1.0, float(x) * w)), max(0.0, min(h - 1.0, float(y) * h))
        t = ev.get("type")
        if t == "down":                           # 实时拖动：按下 → 一批批移动（保留人的节奏）→ 松开
            await page.mouse.move(*xy(ev["x"], ev["y"]))
            await page.mouse.down()
            self._live_dragging = True
        elif t == "moves":
            # 一批里的第一个点马上执行：实时通道里点是按人拖动的节奏一个个到的，再按间隔等一遍就会越积越慢；
            # 一批里有多个点（退回模式 80ms 打包一次）时，后面的点按原来的间隔补上，保留人的节奏
            for i, p in enumerate(ev["points"]):
                if i:
                    await asyncio.sleep(min(max(float(p[2]) if len(p) > 2 else 16.0, 0.0), 300.0) / 1000)
                await page.mouse.move(*xy(p[0], p[1]))
        elif t == "up":
            if "x" in ev:
                await page.mouse.move(*xy(ev["x"], ev["y"]))
            await page.mouse.up()
            self._live_dragging = False
        elif t == "click":
            await page.mouse.click(*xy(ev["x"], ev["y"]), delay=random.randint(60, 130))
        elif t == "drag":                         # 按人拖动时的轨迹和时间间隔重放
            pts = ev["points"]
            await page.mouse.move(*xy(pts[0][0], pts[0][1]))
            await page.mouse.down()
            prev = float(pts[0][2]) if len(pts[0]) > 2 else 0.0
            for p in pts[1:]:
                ms = float(p[2]) if len(p) > 2 else prev + 16
                await asyncio.sleep(min(max(ms - prev, 0.0), 500.0) / 1000)
                prev = ms
                await page.mouse.move(*xy(p[0], p[1]))
            await page.mouse.up()
        elif t == "type":
            await page.keyboard.type(str(ev.get("text", ""))[:200], delay=random.randint(60, 120))
        elif t == "key" and ev.get("key") in ("Enter", "Backspace", "Tab", "Escape", "ArrowLeft", "ArrowRight"):
            await page.keyboard.press(ev["key"])
        elif t == "scroll":
            await page.mouse.wheel(0, max(-3000.0, min(3000.0, float(ev.get("dy", 0)))))
        elif t == "reload":
            await page.reload(wait_until="domcontentloaded")

    def is_cancelled(self) -> bool:
        st = self._call("GET", f"/attempts/{self.attempt_id}")
        return (not st["valid"]) or st["cancel"]

    # ---------------- 工具 ----------------
    async def sleep_jitter(self, low: float = 2, high: float = 5):
        """随机间隔，降低风控风险。"""
        await asyncio.sleep(random.uniform(low, high))

    def throttle(self, key: str, **kw):
        """请求节流器：间隔下限、定期长歇、每日上限、403 冷却。见 agent/sdk/throttle.py。"""
        from agent.sdk.throttle import Throttle

        return Throttle(self, key, **kw)

    def profile_dir(self, platform: str) -> Path:
        """平台专用浏览器登录目录（登录态保留在本节点）。"""
        p = self.data_dir / "profiles" / platform
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _refresh_account_usage(self):
        """账号上报是在登录检查后做的，那时还没开始采集；结束时把今日请求数换成最新的，「账号」页的额度才会跟着变。"""
        th = getattr(self, "account_throttle", None)
        acc = (self.output or {}).get("account") if isinstance(self.output, dict) else None
        if th is not None and isinstance(acc, dict):
            try:
                acc["today_requests"] = th.today_count()
            except Exception:  # noqa: BLE001
                pass

    def finish(self, status: str, error_type: Optional[str] = None, error: Optional[str] = None):
        self._refresh_account_usage()
        try:
            self._call("POST", f"/attempts/{self.attempt_id}/finish",
                       json={"status": status, "error_type": error_type, "error": error,
                             "complete": self.complete, "incomplete_reason": self.incomplete_reason,
                             "output": self.output})
        except AttemptInvalid:
            print("@@WARN@@执行尝试已失效，结果未被接受", file=sys.stderr, flush=True)
