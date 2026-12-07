"""采集保护：平台级熔断、采集时段、新账号逐步加额度。目的都是少被风控、少封号。

- 熔断：短时间内同一平台有好几个账号接连被风控（或要求验证），说明平台正在严查，
  这时还换号接着跑只会把号一个个烧掉。熔断后这个平台暂停 N 小时：在跑的运行停下来（断点保留、状态「暂停」），
  排队的不派发，到点自动从断点继续。在「账号」页可以手动提前恢复。
- 采集时段：只在设定的时段（如 08:00-23:30）派发媒体平台的采集；时段外在跑的停下来暂停，到点自动继续。
  账号检查 / 扫码登录不受影响。
- 新账号逐步加额度：账号第一次登录有效后的头几天，每日上限按比例从低往高加。

设置都在「系统设置」页，状态存在 setting 表（breaker_state），控制中心重启不丢。
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.db import utcnow
from server.models import Account, Run

STATE_KEY = "breaker_state"
RISK_STATUSES = ("risk", "verify")
PAUSE_CIRCUIT = "circuit"
PAUSE_HOURS = "off_hours"
RAMP_START = 0.3                     # 新账号第一天按默认上限的 30%


# ---------------- 设置 ----------------
def _get(db: Session, key: str):
    from server.services import notify
    return notify.get_setting(db, key)


def _state(db: Session) -> dict:
    from server.services import notify
    return dict(notify.get_setting(db, STATE_KEY) or {})


def _save_state(db: Session, st: dict):
    from server.models import Setting
    s = db.get(Setting, STATE_KEY) or Setting(key=STATE_KEY)
    s.value = {"v": st}
    db.add(s)


def _parse(ts: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def _title(platform: str) -> str:
    from server.services import accounts
    return accounts.PLATFORM_TITLE.get(platform, platform)


# ---------------- 熔断 ----------------
def tripped_until(db: Session, platform: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """这个平台熔断到什么时候；没熔断返回 None。"""
    until = _parse((_state(db).get(platform) or {}).get("until"))
    return until if until and until > (now or utcnow()) else None


def status(db: Session) -> dict:
    """{平台: {until, reason}}：正在熔断的平台（给「账号」页显示）。"""
    now = utcnow()
    out = {}
    for p, v in _state(db).items():
        if p.startswith("_"):
            continue
        until = _parse((v or {}).get("until"))
        if until and until > now:
            out[p] = {"until": until, "reason": v.get("reason") or "", "title": _title(p)}
    return out


def record_risk(db: Session, a: Account, status_: str, message: Optional[str] = None):
    """账号刚变成「被风控 / 要验证」时调用：窗口内不同账号数达到阈值就熔断。"""
    if status_ not in RISK_STATUSES or not _get(db, "breaker_enabled"):
        return
    now = utcnow()
    window = timedelta(minutes=float(_get(db, "breaker_window_minutes") or 30))
    st = _state(db)
    ps = dict(st.get(a.platform) or {})
    events = [e for e in (ps.get("events") or []) if (_parse(e[0]) or now) >= now - window]
    events.append([now.isoformat(), a.id])
    ps["events"] = events[-50:]
    st[a.platform] = ps
    accounts_hit = {e[1] for e in events}
    need = max(1, int(_get(db, "breaker_accounts") or 2))
    if len(accounts_hit) >= need and not tripped_until(db, a.platform, now):
        hours = float(_get(db, "breaker_pause_hours") or 3)
        mins = int(window.total_seconds() // 60)
        reason = f"{mins} 分钟内 {len(accounts_hit)} 个账号接连被风控或要求验证"
        ps.update(until=(now + timedelta(hours=hours)).isoformat(), reason=reason, tripped_at=now.isoformat(), events=[])
        _save_state(db, st)
        _on_trip(db, a.platform, reason, hours)
        return
    _save_state(db, st)


def _on_trip(db: Session, platform: str, reason: str, hours: float):
    from server.services import alerts, notify
    title = _title(platform)
    text = (f"{reason}，平台可能正在严查。{title}的采集暂停 {hours:g} 小时：在跑的停下来（断点保留），排队的先不派发，"
            f"到点自动从断点继续。可以在「账号」页提前恢复。")
    alerts.record(db, "circuit", f"{title}熔断：{text}", "error", platform=platform)
    notify.emit(db, "platform_circuit", f"{title}采集已熔断 {hours:g} 小时", text, "/accounts",
                dedupe_key=f"platform:{platform}:circuit", dedupe_hours=1)
    request_pause(db, platform, PAUSE_CIRCUIT)


def reset(db: Session, platform: str, why: str = "手动恢复") -> list[int]:
    st = _state(db)
    if platform in st:
        st[platform] = {"events": []}
        _save_state(db, st)
    from server.services import dispatch
    return dispatch.resume_paused(db, platform, why)


# ---------------- 采集时段 ----------------
def active_window(db: Session) -> Optional[tuple[int, int]]:
    """采集时段（分钟数，开始, 结束）；没设返回 None。支持跨午夜，如 22:00-06:00。"""
    return parse_window(str(_get(db, "active_hours") or ""))


def parse_window(text: str) -> Optional[tuple[int, int]]:
    text = (text or "").strip().replace("～", "-").replace("~", "-").replace("：", ":")
    if not text:
        return None
    try:
        a, b = (x.strip() for x in text.split("-", 1))
        mins = []
        for x in (a, b):
            h, m = (x.split(":") + ["0"])[:2]
            h, m = int(h), int(m)
            if not (0 <= h <= 24 and 0 <= m < 60) or h * 60 + m > 1440:
                raise ValueError
            mins.append(h * 60 + m)
    except ValueError:
        raise ValueError("采集时段格式不对，例：08:00-23:30（跨午夜写 22:00-06:00）")
    if mins[0] == mins[1]:
        raise ValueError("采集时段的开始和结束不能一样")
    return mins[0], mins[1]


def in_window(win: Optional[tuple[int, int]], now: Optional[datetime] = None) -> bool:
    if not win:
        return True
    now = now or datetime.now()                      # 按控制中心本地时间
    m = now.hour * 60 + now.minute
    a, b = win
    return a <= m < b if a < b else (m >= a or m < b)


def blocked(db: Session, platform: Optional[str], cache: Optional[dict] = None) -> Optional[str]:
    """这个平台现在能不能派发采集：能返回 None，不能返回原因 PAUSE_CIRCUIT / PAUSE_HOURS。"""
    if not platform:
        return None
    if cache is not None and platform in cache:
        return cache[platform]
    why = PAUSE_CIRCUIT if tripped_until(db, platform) else None if in_window(active_window(db)) else PAUSE_HOURS
    if cache is not None:
        cache[platform] = why
    return why


def pause_message(db: Session, kind: str, platform: str) -> str:
    title = _title(platform)
    if kind == PAUSE_CIRCUIT:
        until = tripped_until(db, platform)
        reason = (_state(db).get(platform) or {}).get("reason") or "多个账号接连被风控"
        local = until.replace(tzinfo=None) if until else None
        return f"{title}熔断中（{reason}）" + (f"，{_fmt_local(local)} 后自动从断点继续" if local else "")
    win = str(_get(db, "active_hours") or "")
    return f"不在采集时段（{win}），到点自动从断点继续"


def _fmt_local(utc_naive: datetime) -> str:
    """数据库里是 UTC：换成控制中心本地时间显示。"""
    from datetime import timezone
    return utc_naive.replace(tzinfo=timezone.utc).astimezone().strftime("%m-%d %H:%M")


# ---------------- 停下在跑的 ----------------
def request_pause(db: Session, platform: Optional[str], kind: str) -> list[int]:
    """让这个平台（None = 所有媒体平台）在跑的采集停下来，转成「暂停」（心跳通知节点停进程，断点保留）。"""
    from server.services import dispatch
    ids = []
    for run in db.scalars(select(Run).where(Run.status.in_(("running", "waiting_human")))).all():
        if (run.kind or "collect") != "collect" or run.cancel_requested:
            continue
        p = (dispatch.plugin_meta(db, run.plugin) or {}).get("account_platform")
        if not p or (platform and p != platform):
            continue
        run.pause_reason = kind
        run.cancel_requested = True
        dispatch._run_log(db, run, pause_message(db, kind, p) + "：正在停下来", "WARN")
        ids.append(run.id)
    return ids


# ---------------- 每分钟巡视 ----------------
def tick(db: Session, now_local: Optional[datetime] = None) -> dict:
    """每分钟：熔断到期 → 从断点继续；进入采集时段 → 继续暂停中的；离开采集时段 → 停下在跑的。"""
    from server.services import dispatch
    out = {"resumed": [], "paused": []}
    now = utcnow()
    st = _state(db)
    expired = []
    for p, v in list(st.items()):
        if p.startswith("_"):
            continue
        until = _parse((v or {}).get("until"))
        if until and until <= now:
            st[p] = {"events": (v or {}).get("events") or []}
            expired.append(p)
    inside = in_window(active_window(db), now_local)
    entered = inside and st.get("_hours") == "out"
    st["_hours"] = "in" if inside else "out"
    _save_state(db, st)
    for p in expired:
        out["resumed"] += dispatch.resume_paused(db, p, "熔断结束")
    if entered:                                      # 刚进入时段：时段外暂停的、等着的都继续
        out["resumed"] += dispatch.resume_paused(db, None, "进入采集时段")
    elif inside:                                     # 保险：时段内还挂着「时段外暂停」的（比如刚改了设置）
        out["resumed"] += dispatch.resume_paused(db, None, "在采集时段内", error_types=(PAUSE_HOURS,))
    else:
        out["paused"] += request_pause(db, None, PAUSE_HOURS)
    return out


# ---------------- 新账号逐步加额度 ----------------
def ramp_factor(db: Session, a: Account, now: Optional[datetime] = None) -> float:
    """账号第一次登录有效后的头 ramp_days 天：上限从 30% 线性加到 100%。老账号、没设的都是 1。"""
    days = int(_get(db, "ramp_days") or 0)
    if days <= 0 or not a.first_ok_at:
        return 1.0
    age = ((now or utcnow()) - a.first_ok_at).total_seconds() / 86400
    if age >= days:
        return 1.0
    return min(1.0, RAMP_START + (1 - RAMP_START) * int(age) / days)
