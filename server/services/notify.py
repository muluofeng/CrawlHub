"""通知：需要扫码 / 验证、运行失败、账号失效、被风控、达到每日上限时推送给人。

渠道（参考 Crawlab 的通知设置）：企业微信 / 飞书 / 钉钉群机器人、Bark（iPhone 推送）、通用 Webhook。
- emit() 只登记，真正发送在后台线程里做，不拖慢接口和调度
- 同一个 dedupe_key 在 dedupe_hours 内只发一次（比如同一个账号失效，6 小时内只提醒一次）
- 每次发送写 notify_log，页面上能看到发了什么、成没成功
"""
import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.db import session_scope, utcnow
from server.models import NotifyChannel, NotifyLog, Setting

log = logging.getLogger("crawlhub.notify")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notify")

EVENTS = {
    "need_human": "需要扫码 / 验证",
    "run_failed": "运行失败（不再重试）",
    "account_expired": "账号登录失效",
    "account_risk": "账号被风控 / 签名失效",
    "daily_limit": "达到每日请求上限",
    "account_ok": "账号恢复有效",
    "proxy_error": "账号代理连不上",
    "platform_circuit": "平台熔断（暂停采集）",
}
CHANNEL_TYPES = {"wecom": "企业微信机器人", "feishu": "飞书机器人", "dingtalk": "钉钉机器人", "bark": "Bark（iPhone）",
                 "webhook": "通用 Webhook"}
DEFAULTS = {"public_url": "http://localhost:9300", "patrol_hours": 6, "dedupe_hours": 6,
            "alert_retention_days": 30, "log_retention_days": 30,   # 告警记录、运行日志和附件保留天数
            "media_dir": "",
            # 采集保护（见 services/guard.py）
            "breaker_enabled": True, "breaker_accounts": 2, "breaker_window_minutes": 30, "breaker_pause_hours": 3,
            "active_hours": "", "ramp_days": 3}                                       # 图片 / 视频保存目录，空 = 数据目录下的 media


# ---------------- 设置 ----------------
def get_setting(db: Session, key: str):
    s = db.get(Setting, key)
    return (s.value or {}).get("v") if s is not None and s.value is not None else DEFAULTS.get(key)


def set_setting(db: Session, key: str, value):
    s = db.get(Setting, key) or Setting(key=key)
    s.value = {"v": value}
    db.add(s)
    db.commit()


# ---------------- 各渠道的消息格式 ----------------
def _sign(secret: str, ts: str) -> str:
    return base64.b64encode(hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()).decode()


def build_request(ch_type: str, url: str, secret: Optional[str], title: str, text: str, link: Optional[str],
                  event: str) -> tuple[str, dict]:
    """返回 (请求地址, JSON 内容)。"""
    tail = f"\n\n[打开控制中心查看]({link})" if link else ""
    if ch_type == "wecom":
        return url, {"msgtype": "markdown", "markdown": {"content": f"**{title}**\n{text}{tail}"}}
    if ch_type == "feishu":
        body: dict = {"msg_type": "text", "content": {"text": f"{title}\n{text}" + (f"\n{link}" if link else "")}}
        if secret:
            ts = str(int(time.time()))
            # 飞书加签：以 timestamp + "\n" + secret 为密钥，对空串做 HmacSHA256
            body["timestamp"] = ts
            body["sign"] = base64.b64encode(hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
        return url, body
    if ch_type == "dingtalk":
        if secret:
            ts = str(int(time.time() * 1000))
            url = f"{url}{'&' if '?' in url else '?'}timestamp={ts}&sign={urllib.parse.quote_plus(_sign(secret, ts))}"
        return url, {"msgtype": "markdown", "markdown": {"title": title, "text": f"### {title}\n\n{text}{tail}"}}
    if ch_type == "bark":
        return url.rstrip("/"), {"title": title, "body": text, "url": link or "", "group": "CrawlHub"}
    return url, {"event": event, "title": title, "text": text, "url": link, "time": utcnow().isoformat() + "Z"}


def _ok(ch_type: str, resp: httpx.Response) -> tuple[bool, str]:
    if resp.status_code >= 300:
        return False, f"HTTP {resp.status_code} {resp.text[:200]}"
    if ch_type == "webhook":
        return True, ""
    try:
        d = resp.json()
    except ValueError:
        return False, resp.text[:200]
    code = d.get("errcode", d.get("code", d.get("StatusCode", 0)))
    if ch_type == "bark":
        return code == 200, "" if code == 200 else str(d.get("message"))
    return code == 0, "" if code == 0 else str(d.get("errmsg") or d.get("msg") or d)


def send_now(ch: NotifyChannel, title: str, text: str, link: Optional[str], event: str) -> tuple[bool, str]:
    url, body = build_request(ch.type, ch.url, ch.secret, title, text, link, event)
    try:
        resp = httpx.post(url, json=body, timeout=10)
    except httpx.HTTPError as e:
        return False, f"{type(e).__name__}: {e}"[:300]
    return _ok(ch.type, resp)


def _deliver(log_id: int):
    with session_scope() as db:
        row = db.get(NotifyLog, log_id)
        ch = db.get(NotifyChannel, row.channel_id) if row and row.channel_id else None
        if row is None or ch is None:
            return
        ok, err = send_now(ch, row.title, row.text or "", row.url, row.event)
        row.ok, row.error = ok, (err or None)
        if not ok:
            log.warning("通知发送失败（%s）：%s", ch.name, err)


# ---------------- 对外 ----------------
def emit(db: Session, event: str, title: str, text: str, path: Optional[str] = None,
         dedupe_key: Optional[str] = None, dedupe_hours: Optional[float] = None) -> int:
    """登记一条通知并在后台发送。path 是控制中心里的页面路径（如 /runs/12），会拼上访问地址。返回发出的条数。"""
    hours = dedupe_hours if dedupe_hours is not None else float(get_setting(db, "dedupe_hours") or 6)
    if dedupe_key and hours > 0:
        since = utcnow() - timedelta(hours=hours)
        if db.scalar(select(NotifyLog.id).where(NotifyLog.dedupe_key == dedupe_key, NotifyLog.created_at >= since).limit(1)):
            return 0
    link = (str(get_setting(db, "public_url") or "").rstrip("/") + path) if path else None
    chans = [c for c in db.scalars(select(NotifyChannel).where(NotifyChannel.enabled.is_(True)))
             if not c.events or event in c.events]
    if not chans:      # 没配渠道也记一条，页面上能看到「本来要通知什么」
        db.add(NotifyLog(channel_id=None, event=event, dedupe_key=dedupe_key, title=title, text=text, url=link,
                         ok=False, error="没有配置（或订阅这个事件的）通知渠道"))
        db.commit()
        return 0
    rows = [NotifyLog(channel_id=c.id, event=event, dedupe_key=dedupe_key, title=title, text=text, url=link,
                      ok=False, error="发送中") for c in chans]
    db.add_all(rows)
    db.commit()
    for r in rows:
        _pool.submit(_deliver, r.id)
    return len(rows)
