"""远程人工验证：节点浏览器的实时画面 + 控制中心页面上的人工操作（点击、拖动、输入），都放内存。

节点（插件里的 ctx.remote_verify）每秒上传几帧截图、取走待执行的操作；控制中心页面取最新一帧、提交操作。
控制中心只能单进程运行（见 scheduler.py），所以内存里放状态没问题；重启后会话丢失，插件会重新上传画面。
"""
import threading
import time
from typing import Optional

_lock = threading.Lock()
_sessions: dict[int, dict] = {}          # attempt_id → {frame, w, h, url, reason, ts, events, started}
STALE_SECONDS = 30                        # 这么久没收到画面就当会话已结束（节点断了）
MAX_EVENTS = 50


def put_frame(attempt_id: int, frame: bytes, w: int, h: int, url: str, reason: str):
    with _lock:
        s = _sessions.setdefault(attempt_id, {"events": [], "started": time.time()})
        now = time.time()
        s.update(frame=frame, w=w, h=h, url=url[:500], reason=reason[:200], ts=now, fts=now)


def touch(attempt_id: int, **meta):
    """心跳 / 更新页面信息：录屏推流时页面不变就不出新帧，靠它保持会话不过期。"""
    with _lock:
        s = _sessions.get(attempt_id)
        if s:
            s["ts"] = time.time()
            s.update({k: v for k, v in meta.items() if v is not None})


def take_events(attempt_id: int) -> list:
    with _lock:
        s = _sessions.get(attempt_id)
        if not s:
            return []
        ev, s["events"] = s["events"], []
        return ev


def add_events(attempt_id: int, events: list) -> int:
    with _lock:
        s = _sessions.get(attempt_id)
        if not s:
            return 0
        s["events"] = (s["events"] + events)[-MAX_EVENTS:]
        return len(events)


def end(attempt_id: int):
    with _lock:
        _sessions.pop(attempt_id, None)


def get(attempt_id: int) -> Optional[dict]:
    with _lock:
        s = _sessions.get(attempt_id)
        if not s or not s.get("frame"):
            return None
        if time.time() - s["ts"] > STALE_SECONDS:
            return None
        return dict(s)
