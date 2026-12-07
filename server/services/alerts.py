"""告警记录：记下运行中调第三方平台时出的问题，供「告警记录」页排查。不推送（推送见 notify.py）。"""
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.orm import Session

from server.db import utcnow
from server.models import Account, Alert, Attempt, Node, Run

CATEGORIES = {
    "forbidden": "接口被拦截",          # 403 / 空响应 / blocked，节流器会冷却后重试
    "captcha": "需要验证码",
    "fetch_error": "接口返回异常",       # 错误码、解析失败
    "not_found": "内容不存在",
    "sign_invalid": "签名失效 / 风控",
    "daily_limit": "达到每日上限",
    "need_login": "未登录 / 登录失效",
    "no_account": "没有可用账号",
    "account": "账号状态异常",
    "proxy_error": "代理连不上",
    "circuit": "平台熔断",
    "network": "网络异常",
    "timeout": "超时",
    "crash": "进程崩溃",
    "lease_expired": "节点失联",
    "no_permission": "缺少权限",
    "unsupported": "不支持",
    "error": "插件报错",
}
DEFAULT_RETENTION_DAYS = 30


def record(db: Session, category: str, message: str, level: str = "warning", *, run: Optional[Run] = None,
           attempt: Optional[Attempt] = None, platform: Optional[str] = None, profile: Optional[str] = None,
           detail: Optional[dict] = None) -> Alert:
    """记一条告警（不提交，跟着调用方的事务走）。运行、尝试给了就自动补齐插件、节点、平台、账号。"""
    if attempt is not None and run is None:
        run = db.get(Run, attempt.run_id)
    node_id = (attempt.node_id if attempt is not None else None) or (run.node_id if run is not None else None)
    plugin = run.plugin if run is not None else None
    if platform is None and plugin and node_id:
        node = db.get(Node, node_id)
        platform = ((node.plugins if node else None) or {}).get(plugin, {}).get("account_platform")
    a = Alert(level="error" if level == "error" else "warning", category=(category or "error")[:32],
              platform=platform, plugin=plugin, node_id=node_id, task_id=run.task_id if run is not None else None,
              run_id=run.id if run is not None else None, attempt_id=attempt.id if attempt is not None else None,
              profile=profile or (attempt.profile if attempt is not None else None),
              message=(message or "")[:4000], detail=detail or None)
    db.add(a)
    return a


def record_account(db: Session, acc: Account, status: str, message: Optional[str]):
    """账号变成失效 / 需要验证 / 被风控时记一条。"""
    what = {"expired": "登录已失效", "verify": "平台要求验证", "risk": "被风控或签名失效"}.get(status)
    if what:
        record(db, "account", f"{acc.platform} 账号 {acc.profile}{what}" + (f"：{message}" if message else ""),
               "error", platform=acc.platform, profile=acc.profile, detail={"status": status, "user_name": acc.user_name})


def cleanup(db: Session, days: int) -> int:
    if days <= 0:
        return 0
    return db.execute(delete(Alert).where(Alert.created_at < utcnow() - timedelta(days=days))).rowcount or 0
