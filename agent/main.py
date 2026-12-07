"""Agent 入口：python -m agent.main

职责（参考 Crawlab Worker 的 Fetch 循环 + 对方方案的租约模型）：
1. 注册：上报主机、能力、插件清单、槽位；
2. 心跳（10s）：续约所有在跑的执行尝试，按响应取消/停止失效任务；连续失联超过租约时长则自行停止全部任务；
3. 领取循环（3s）：有空闲槽位就领取，每个执行尝试启动一个独立子进程（agent.runner）；
4. 采集子进程 stdout/stderr 作为日志批量上传；子进程异常退出时补报 crash。
"""
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import httpx

from agent.apps import list_apps
from agent.capabilities import detect_capabilities, discover_plugins, os_name
from agent.config import AGENT_DIR, settings
from agent.plugin_installer import Installer

ROOT = AGENT_DIR.parent
APPS_REFRESH_SECONDS = 600


def log(msg: str):
    print(f"{time.strftime('%H:%M:%S')} [agent] {msg}", flush=True)


@dataclass
class Job:
    attempt_id: int
    run_id: int
    plugin: str
    slot: str
    proc: subprocess.Popen
    logs: "queue.Queue[tuple[str, str]]" = field(default_factory=queue.Queue)
    cancelled: bool = False     # 用户取消
    invalid: bool = False       # 租约失效
    readers: list = field(default_factory=list)
    stderr_tail: list = field(default_factory=list)


class Agent:
    def __init__(self):
        if not settings.token:
            sys.exit("缺少 CRAWLHUB_AGENT_TOKEN：请在控制中心「节点」页新建节点并把令牌写入 agent/.env")
        self.http = httpx.Client(base_url=settings.server.rstrip("/") + "/api/agent/v1",
                                 headers={"Authorization": f"Bearer {settings.token}"}, timeout=20)
        self.jobs: dict[int, Job] = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.lease_seconds = 90
        self.last_hb_ok = time.time()
        self.apps_sent_at = 0.0        # 已安装应用列表上次上报时间（每 10 分钟刷新）
        self.plugins = discover_plugins()
        self.plugins_dirty = False     # 远程安装后插件清单变了，下次心跳上报
        self.installer = Installer(self.http, busy=self.plugin_busy, current=lambda: self.plugins,
                                   on_installed=self.plugins_changed)
        self.capabilities = detect_capabilities() + self.installer.capability()
        self.slots = {"browser": settings.slots_browser, "desktop": settings.slots_desktop, "none": 99}

    # ---------------- 与控制中心通信 ----------------
    def post(self, path: str, **kw) -> Optional[httpx.Response]:
        try:
            return self.http.post(path, **kw)
        except httpx.HTTPError as e:
            log(f"请求 {path} 失败：{e}")
            return None

    def register(self):
        while not self.stop.is_set():
            r = self.post("/register", json=dict(hostname=settings.hostname, os=os_name(),
                                                 capabilities=self.capabilities, plugins=self.plugins,
                                                 slots=self.slots, apps=self.safe_list_apps()))
            if r is not None and r.status_code == 200:
                d = r.json()
                self.lease_seconds = d.get("lease_seconds", 90)
                self.apps_sent_at = time.time()
                log(f"已注册为节点「{d['name']}」(id={d['node_id']})，能力={self.capabilities}，"
                    f"插件={list(self.plugins)}，远程插件={self.installer.mode}")
                if "no_cjk_fonts" in self.capabilities:
                    log("警告：这台节点没装中文字体，浏览器里的中文会显示成方框（验证码画面看不清）。"
                        "Debian/Ubuntu：sudo apt install fonts-noto-cjk，装完重启节点")
                if "browser" in self.capabilities and "nodejs" not in self.capabilities:
                    log("提示：没装 Node.js，抖音采集、知乎采集不会派到这台节点")
                return
            if r is not None and r.status_code == 401:
                sys.exit(f"节点令牌无效：{r.text}")
            log("注册失败，5 秒后重试")
            time.sleep(5)

    def plugin_busy(self, name: str) -> bool:
        with self.lock:
            return any(j.plugin == name and j.proc.poll() is None for j in self.jobs.values())

    def plugins_changed(self, plugins: dict):
        self.plugins = plugins
        self.plugins_dirty = True

    @staticmethod
    def safe_list_apps() -> list:
        try:
            return list_apps()
        except Exception as e:  # 扫描失败不影响注册和心跳
            log(f"扫描已安装应用失败：{e}")
            return []

    # ---------------- 心跳 ----------------
    def heartbeat_loop(self):
        while not self.stop.wait(settings.heartbeat_interval):
            with self.lock:
                running = list(self.jobs)
            body = {"running": running, "capabilities": detect_capabilities() + self.installer.capability()}
            if self.plugins_dirty:
                body["plugins"] = self.plugins
                self.plugins_dirty = False
            if time.time() - self.apps_sent_at > APPS_REFRESH_SECONDS:
                body["apps"] = self.safe_list_apps()
                self.apps_sent_at = time.time()
            r = self.post("/heartbeat", json=body)
            if r is not None and r.status_code == 200:
                self.last_hb_ok = time.time()
                d = r.json()
                for aid in d.get("cancel", []):
                    self.kill(aid, cancelled=True)
                for aid in d.get("invalid", []):
                    self.kill(aid, invalid=True)
                if d.get("plugin_updates"):
                    self.installer.handle(d["plugin_updates"])
            elif r is not None and r.status_code == 401:
                log("令牌被重置或节点被删除，停止所有任务")
                self.kill_all(invalid=True)
            elif time.time() - self.last_hb_ok > self.lease_seconds:
                # 失联超过租约：服务端已判定过期，旧进程必须停止，避免重复执行
                log("与控制中心失联超过租约时长，停止全部任务")
                self.kill_all(invalid=True)

    # ---------------- 领取与执行 ----------------
    def free_slots(self) -> dict:
        with self.lock:
            used: dict[str, int] = {}
            for j in self.jobs.values():
                used[j.slot] = used.get(j.slot, 0) + 1
        return {k: v - used.get(k, 0) for k, v in self.slots.items()}

    def claim_loop(self):
        while not self.stop.is_set():
            self.reap_finished()
            free = self.free_slots()
            claimed = False
            if any(v > 0 for k, v in free.items() if k != "none"):
                r = self.post("/claim", json={"free_slots": free})
                if r is not None and r.status_code == 200 and r.json().get("attempt"):
                    self.spawn(r.json()["attempt"])
                    claimed = True
            if not claimed:
                self.stop.wait(settings.claim_interval)

    def spawn(self, a: dict):
        env = dict(os.environ,
                   CRAWLHUB_SERVER=settings.server, CRAWLHUB_TOKEN=settings.token,
                   CRAWLHUB_ATTEMPT_ID=str(a["id"]), CRAWLHUB_RUN_ID=str(a["run_id"]),
                   CRAWLHUB_PLUGIN=a["plugin"], CRAWLHUB_PARAMS=json.dumps(a["params"], ensure_ascii=False),
                   CRAWLHUB_DATA_DIR=str(settings.data_dir), CRAWLHUB_HEADLESS="1" if settings.headless else "0",
                   PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        kw = {"start_new_session": True} if os.name == "posix" else \
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        proc = subprocess.Popen([sys.executable, "-m", "agent.runner"], cwd=str(ROOT), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", bufsize=1, **kw)
        job = Job(attempt_id=a["id"], run_id=a["run_id"], plugin=a["plugin"], slot=a["slot"], proc=proc)
        for stream, is_err in ((proc.stdout, False), (proc.stderr, True)):
            t = threading.Thread(target=self._read_stream, args=(job, stream, is_err), daemon=True)
            t.start()
            job.readers.append(t)
        with self.lock:
            self.jobs[job.attempt_id] = job
        log(f"领取运行 #{a['run_id']}（尝试 {a['id']}，第 {a['attempt_no']} 次），插件 {a['plugin']}，pid={proc.pid}")

    def _read_stream(self, job: Job, stream, is_err: bool):
        for line in stream:
            line = line.rstrip("\n")
            level, msg = ("STDERR" if is_err else "INFO"), line
            if line.startswith("@@") and "@@" in line[2:]:
                level, msg = line[2:].split("@@", 1)
            if is_err:
                job.stderr_tail = (job.stderr_tail + [line])[-20:]
            job.logs.put((level, msg))

    def ship_logs(self, job: Job):
        lines = []
        while not job.logs.empty() and len(lines) < 500:
            level, msg = job.logs.get_nowait()
            lines.append({"level": level, "message": msg})
        if not lines:
            return
        r = self.post(f"/attempts/{job.attempt_id}/logs", json={"lines": lines})
        if r is not None and r.status_code == 409 and not job.invalid:
            self.kill(job.attempt_id, invalid=True)

    def log_loop(self):
        while not self.stop.wait(1):
            with self.lock:
                jobs = list(self.jobs.values())
            for j in jobs:
                self.ship_logs(j)

    def reap_finished(self):
        with self.lock:
            done = [j for j in self.jobs.values() if j.proc.poll() is not None]
        for j in done:
            for t in j.readers:
                t.join(timeout=2)
            while not j.logs.empty():
                self.ship_logs(j)
            rc = j.proc.returncode
            if j.invalid:
                log(f"尝试 {j.attempt_id} 已失效并停止")
            elif j.cancelled:
                self.post(f"/attempts/{j.attempt_id}/finish", json={"status": "cancelled", "error": "用户取消"})
                log(f"尝试 {j.attempt_id} 已取消")
            elif rc not in (0, 2, 3):
                tail = "\n".join(j.stderr_tail[-5:])
                self.post(f"/attempts/{j.attempt_id}/finish",
                          json={"status": "failed", "error_type": "crash", "error": f"子进程退出码 {rc}\n{tail}"})
                log(f"尝试 {j.attempt_id} 崩溃，退出码 {rc}")
            else:
                log(f"尝试 {j.attempt_id} 结束，退出码 {rc}")
            with self.lock:
                self.jobs.pop(j.attempt_id, None)

    # ---------------- 停止进程 ----------------
    def kill(self, attempt_id: int, cancelled: bool = False, invalid: bool = False):
        with self.lock:
            job = self.jobs.get(attempt_id)
        if job is None or job.proc.poll() is not None:
            return
        job.cancelled |= cancelled
        job.invalid |= invalid
        log(f"停止尝试 {attempt_id}（{'取消' if cancelled else '失效'}）")
        _kill_tree(job.proc)

    def kill_all(self, invalid: bool = False):
        with self.lock:
            ids = list(self.jobs)
        for aid in ids:
            self.kill(aid, invalid=invalid)

    def shutdown(self):
        """Agent 退出：停止子进程并报 crash，让控制中心立即重试，而不是等租约过期。"""
        self.stop.set()
        with self.lock:
            jobs = list(self.jobs.values())
        for j in jobs:
            _kill_tree(j.proc)
            self.post(f"/attempts/{j.attempt_id}/finish",
                      json={"status": "failed", "error_type": "crash", "error": "Agent 退出"})

    def run(self):
        self.register()
        for target in (self.heartbeat_loop, self.log_loop):
            threading.Thread(target=target, daemon=True).start()
        log(f"开始领取任务，槽位 {self.slots}")
        self.claim_loop()


def _kill_tree(proc: subprocess.Popen):
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    except (ProcessLookupError, PermissionError):
        pass


def main():
    agent = Agent()

    def _sig(*_):
        log("收到退出信号，正在停止…")
        agent.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    agent.run()


if __name__ == "__main__":
    main()
