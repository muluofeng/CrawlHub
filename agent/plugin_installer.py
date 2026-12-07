"""远程插件安装：控制中心下发插件包，本机下载、校验、试导入后原子替换插件目录，不用重启 Agent。

开关（agent/.env）：CRAWLHUB_AGENT_REMOTE_PLUGINS
- off（默认）：不接受远程插件，收到部署单直接回报失败
- update：只允许更新本机已有的插件
- all：也允许安装本机没有的新插件

安装步骤：
1. 本机正在跑这个插件 → 回报「等运行结束」，下次心跳再试（插件可能在 run() 里才导入子模块，中途换文件会新旧混用）
2. 下载 → 核对 sha256 → 解压到 agent/plugins/_stage_<名字>（检查路径，不允许跳出目录）
3. 新开子进程试导入，确认 META.name / version 和部署单一致、有 run 函数
4. 原目录移到 agent/plugins/.backup/<名字>-<旧版本>-<时间>（每个插件保留最近 3 份），新目录改名就位
5. 新开子进程重新扫描插件，把新 META 回报给控制中心
"""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

from agent.config import AGENT_DIR, settings

PLUGINS_DIR = AGENT_DIR / "plugins"
BACKUP_DIR = PLUGINS_DIR / ".backup"
KEEP_BACKUPS = 3
MARK = "@@CRAWLHUB_META@@"

_PROBE = """
import importlib, json, sys
m = importlib.import_module(sys.argv[1])
meta = dict(getattr(m, "META", {}))
print("%s" + json.dumps({"meta": meta, "has_run": callable(getattr(m, "run", None))}, ensure_ascii=False, default=str))
""" % MARK

_DISCOVER = """
import json
from agent.capabilities import discover_plugins
print("%s" + json.dumps(discover_plugins(), ensure_ascii=False, default=str))
""" % MARK


def _log(msg: str):
    print(f"{time.strftime('%H:%M:%S')} [agent] {msg}", flush=True)


def _run_py(code: str, *args: str, timeout: int = 60) -> dict:
    """新开 Python 子进程执行（干净的 sys.modules，读到的是磁盘上的最新代码）。"""
    p = subprocess.run([sys.executable, "-c", code, *args], cwd=str(AGENT_DIR.parent), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    for line in p.stdout.splitlines():
        if line.startswith(MARK):
            return json.loads(line[len(MARK):])
    tail = "\n".join((p.stderr or p.stdout).strip().splitlines()[-8:])
    raise RuntimeError(tail or f"子进程退出码 {p.returncode}")


def discover_fresh() -> dict:
    return _run_py(_DISCOVER)


def _safe_extract(data: bytes, dest: Path):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if not str(target).startswith(str(dest.resolve()) + "/") and target != dest.resolve():
                raise RuntimeError(f"包里有不安全的路径：{info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
    (dest / "__init__.py").touch(exist_ok=True)      # 插件目录必须是 Python 包


class Installer:
    def __init__(self, http, busy: Callable[[str], bool], current: Callable[[], dict],
                 on_installed: Callable[[dict], None]):
        self.http = http                 # Agent 的 httpx.Client（已带节点令牌）
        self.busy = busy                 # busy(name)：本机是否正在跑这个插件
        self.current = current           # 当前插件清单 {name: META}
        self.on_installed = on_installed  # 装完后用新的插件清单回调
        self.mode = (settings.remote_plugins or "off").strip().lower()
        self.lock = threading.Lock()
        self.working: set[int] = set()   # 正在处理的部署单
        self.waiting_said: set[int] = set()

    def capability(self) -> list[str]:
        return [f"remote_plugins:{self.mode}"] if self.mode in ("update", "all") else []

    def handle(self, updates: list[dict]):
        for u in updates:
            with self.lock:
                if u["deploy_id"] in self.working:
                    continue
                self.working.add(u["deploy_id"])
            threading.Thread(target=self._safe_install, args=(u,), daemon=True).start()

    def _report(self, deploy_id: int, status: str, message: str = "", **kw):
        try:
            self.http.post(f"/plugin-deploys/{deploy_id}/status", json={"status": status, "message": message, **kw})
        except Exception as e:  # noqa: BLE001  下次心跳会重新下发
            _log(f"回报部署 #{deploy_id} 状态失败：{e}")

    def _safe_install(self, u: dict):
        try:
            self._install(u)
        except Exception as e:  # noqa: BLE001
            _log(f"安装插件 {u['name']} {u['version']} 失败：{e}")
            self._report(u["deploy_id"], "failed", str(e)[:1500])
        finally:
            shutil.rmtree(PLUGINS_DIR / f"_stage_{u['name']}", ignore_errors=True)
            with self.lock:
                self.working.discard(u["deploy_id"])

    def _install(self, u: dict):
        did, name, version = u["deploy_id"], u["name"], str(u["version"])
        cur = self.current()
        if self.mode not in ("update", "all"):
            return self._report(did, "failed", "本机没有开启远程插件：在 agent/.env 里设置 "
                                               "CRAWLHUB_AGENT_REMOTE_PLUGINS=update（只更新已有插件）或 all，然后重启 Agent")
        if self.mode == "update" and name not in cur:
            return self._report(did, "failed", f"本机没有插件 {name}，而本机只允许更新已有插件"
                                               "（CRAWLHUB_AGENT_REMOTE_PLUGINS=all 才能安装新插件）")
        prev = str((cur.get(name) or {}).get("version") or "") or None
        if self.busy(name):
            if did not in self.waiting_said:
                self.waiting_said.add(did)
                self._report(did, "waiting", f"本机正在运行 {name}，等运行结束后安装", prev_version=prev)
            return
        _log(f"开始安装插件 {name} {version}（当前 {prev or '未安装'}）")
        self._report(did, "installing", "下载中", prev_version=prev)

        r = self.http.get(f"/plugin-deploys/{did}/package", timeout=120)
        if r.status_code == 409:
            return                                       # 部署单已被取消
        r.raise_for_status()
        data = r.content
        digest = hashlib.sha256(data).hexdigest()
        if digest != u["sha256"]:
            raise RuntimeError(f"sha256 校验失败：期望 {u['sha256'][:12]}…，实际 {digest[:12]}…")

        stage = PLUGINS_DIR / f"_stage_{name}"
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        _safe_extract(data, stage)
        try:
            probe = _run_py(_PROBE, f"agent.plugins._stage_{name}.plugin")
        except subprocess.TimeoutExpired:
            raise RuntimeError("试导入超时（plugin.py 顶层不要做耗时操作）")
        except RuntimeError as e:
            lines = str(e).strip().splitlines()
            raise RuntimeError(f"试导入失败：{lines[-1] if lines else e}\n\n" + "\n".join(lines[-6:]))
        meta = probe["meta"]
        if meta.get("name") != name or str(meta.get("version")) != version:
            raise RuntimeError(f"包里的 META 是 {meta.get('name')} {meta.get('version')}，和部署单 {name} {version} 不一致")
        if not probe["has_run"]:
            raise RuntimeError("plugin.py 里没有 run(ctx, params)")

        if self.busy(name):                              # 下载期间又开始跑了：下次再装
            self._report(did, "waiting", f"本机正在运行 {name}，等运行结束后安装", prev_version=prev)
            return
        live = self._live_dir(name, cur)
        if live is not None:
            BACKUP_DIR.mkdir(exist_ok=True)
            live.rename(BACKUP_DIR / f"{name}-{prev or 'unknown'}-{time.strftime('%Y%m%d%H%M%S')}")
            self._trim_backups(name)
        stage.rename(PLUGINS_DIR / (live.name if live is not None else name))

        plugins = discover_fresh()
        if name not in plugins:
            raise RuntimeError("已替换，但重新扫描时没加载到这个插件（可在 agent/plugins/.backup 里找回旧版本）")
        self.on_installed(plugins)
        _log(f"插件 {name} 已更新到 {version}")
        self._report(did, "installed", f"已从 {prev or '未安装'} 更新到 {version}，下次运行生效",
                     meta=plugins[name], prev_version=prev)

    @staticmethod
    def _live_dir(name: str, cur: dict):
        """找到本机这个插件所在的目录（目录名一般等于插件名，也兼容不一致的情况）。"""
        d = PLUGINS_DIR / name
        if (d / "plugin.py").exists():
            return d
        for p in PLUGINS_DIR.iterdir():
            if p.is_dir() and not p.name.startswith((".", "_")) and (p / "plugin.py").exists():
                if f'"name": "{name}"' in (p / "plugin.py").read_text(encoding="utf-8", errors="replace"):
                    return p
        return None

    @staticmethod
    def _trim_backups(name: str):
        olds = sorted(BACKUP_DIR.glob(f"{name}-*"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in olds[KEEP_BACKUPS:]:
            shutil.rmtree(p, ignore_errors=True)
