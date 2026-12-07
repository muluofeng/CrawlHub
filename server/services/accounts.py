"""账号管理：每个「节点 + 平台」一个登录态，记录有没有效、登录的是谁、今天用了多少次。

- 状态来源：插件在运行结束时用 ctx.set_output({"account": {...}}) 上报（采集运行、检查运行、扫码登录运行都会报）；
  运行以 need_login / sign_invalid / daily_limit 失败时也会据此更新
- 状态变化时发通知：失效 / 需要验证 → account_expired，被风控 → account_risk，恢复 → account_ok
- 巡检：每隔 patrol_hours 小时给每个启用的账号排一次「检查登录」运行（只打开首页看登录态，不采集、不弹扫码）
- 「扫码登录」：排一次只登录不采集的运行，二维码照常出现在运行详情页
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.db import utcnow
from server.models import Account, Node, Run, Task
from server.services import notify

log = logging.getLogger("crawlhub.accounts")
STATUS = {"unknown": "未登录 / 未检查", "active": "有效", "expired": "已失效", "verify": "需要验证", "risk": "被风控"}
PLATFORM_TITLE = {"zhihu": "知乎", "douyin": "抖音", "xhs": "小红书", "bili": "B站", "weibo": "微博", "wechat": "微信公众号"}
ACCOUNT_TASK = "内置：账号检查（{}）"


def platform_of(node: Optional[Node], plugin: str) -> Optional[str]:
    """插件 META 里的 account_platform：这个插件用哪个平台的登录态。"""
    meta = ((node.plugins if node else None) or {}).get(plugin) or {}
    return meta.get("account_platform")


def get_or_create(db: Session, node_id: int, platform: str, plugin: str, profile: Optional[str] = None) -> Account:
    profile = profile or platform
    a = db.scalar(select(Account).where(Account.node_id == node_id, Account.platform == platform,
                                        Account.profile == profile))
    if a is None:
        a = Account(node_id=node_id, platform=platform, plugin=plugin, profile=profile, status="unknown", fail_streak=0)
        db.add(a)
        db.flush()
    a.plugin = plugin
    return a


# ---------------- 多账号：挑号、额度用完 ----------------
def today() -> str:
    """节点本地日期（节流器按它计每日额度）。控制中心和节点同一时区时一致。"""
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


def requests_today(a: Account) -> int:
    """今天已请求次数：上报的是昨天的数（过了 0 点还没再跑过）就当 0。"""
    if a.requests_date and a.requests_date != today():
        return 0
    return a.today_requests or 0


def set_requests(a: Account, n: int):
    a.today_requests, a.requests_date = int(n), today()


def is_exhausted(a: Account) -> bool:
    return a.exhausted_date == today()


# ---------------- 平台限频冷却 ----------------
# 两种「用到上限」要分开：我们自己设的每日上限 0 点清零，0 点继续没问题；
# 平台那边的频率限制（微信 200013 等）不按 0 点解除，触发后要等一天左右，新号更久——0 点去重试多半还会被拦。
# 插件用 ctx.fail("daily_limit", PLATFORM_LIMIT_TAG + 说明) 表示是平台限的；老版本微信插件的「freq control」也认。
PLATFORM_LIMIT_TAG = "【平台限频】"
COOLDOWN_HOURS = (24, 48, 72)


def is_platform_limit(error: Optional[str]) -> bool:
    return bool(error) and (PLATFORM_LIMIT_TAG in error or "freq control" in error)


def in_cooldown(a: Account) -> bool:
    return bool(a.cooldown_until and a.cooldown_until > utcnow())


def local_time(t: Optional[datetime]) -> str:
    """UTC 时间 → 控制中心时区的「11-12 09:38」"""
    if not t:
        return ""
    from zoneinfo import ZoneInfo
    from server.config import settings
    return t.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(settings.timezone)).strftime("%m-%d %H:%M")


def mark_cooldown(db: Session, node_id: int, platform: str, plugin: str, profile: Optional[str]) -> Account:
    """这个号被平台限频：按档位冷却（冷却结束后再被限就加一档；冷却期内的重复上报不加档）。"""
    a = get_or_create(db, node_id, platform, plugin, profile)
    if not in_cooldown(a):
        a.cooldown_level = min((a.cooldown_level or 0) + 1, len(COOLDOWN_HOURS))
        a.cooldown_until = utcnow() + timedelta(hours=COOLDOWN_HOURS[a.cooldown_level - 1])
    return a


def cooldown_hours(a: Account) -> int:
    return COOLDOWN_HOURS[max(1, min(a.cooldown_level or 1, len(COOLDOWN_HOURS))) - 1]


def cooldown_end(db: Session, platform: str) -> Optional[datetime]:
    """这个平台冷却中的账号里，最早什么时候能用"""
    ends = [a.cooldown_until for a in db.scalars(select(Account).where(Account.platform == platform)) if in_cooldown(a)]
    return min(ends) if ends else None


def clear_cooldown(db: Session, platform: str) -> list[str]:
    """手动「继续」时：用户要求立刻再试，去掉这个平台账号的冷却（档位保留，再被限会冷却更久）"""
    out = []
    for a in db.scalars(select(Account).where(Account.platform == platform)):
        if in_cooldown(a):
            a.cooldown_until = None
            out.append(label(a))
    return out


def end_cooldowns(db: Session) -> list[int]:
    """每分钟：冷却到期的账号恢复可用，因为没号可用而暂停的运行从断点继续。"""
    from server.services import dispatch
    now, platforms = utcnow(), set()
    for a in db.scalars(select(Account).where(Account.cooldown_until.is_not(None), Account.cooldown_until <= now)):
        a.cooldown_until = None
        platforms.add(a.platform)
    resumed = []
    for p in sorted(platforms):
        resumed += dispatch.resume_paused(db, p, "平台限频冷却结束", error_types=("daily_limit",))
    return resumed


def usable(a: Account) -> bool:
    """能被自动挑中：启用、今天还有额度，并且确认登录过（有效）。
    「未检查」只对平台的第一个（默认）账号放行——它可能是老数据，登录态一直在用；
    后来添加的账号必须扫码登录、确认有效后才会被挑中。"""
    if not a.enabled or is_exhausted(a) or a.proxy_error or in_cooldown(a):
        return False
    return a.status == "active" or (a.status == "unknown" and a.profile == a.platform)


# ---------------- 代理 ----------------
PROXY_SCHEMES = ("http", "https", "socks5")


def validate_proxy(url: str) -> str:
    """校验并规范代理地址；不合法抛 ValueError。"""
    from urllib.parse import urlsplit
    url = (url or "").strip()
    if "://" not in url:
        url = "http://" + url
    u = urlsplit(url)
    if u.scheme not in PROXY_SCHEMES:
        raise ValueError(f"代理协议只支持 {' / '.join(PROXY_SCHEMES)}")
    try:
        port = u.port
    except ValueError:
        raise ValueError("端口不对")
    if not u.hostname or not port:
        raise ValueError("代理地址要写成 http://IP:端口 或 http://用户名:密码@IP:端口")
    if u.scheme == "socks5" and u.username:
        raise ValueError("浏览器（Chromium）不支持带账号密码的 socks5 代理，请改用 http 代理，或用 IP 白名单方式的 socks5")
    return url


def mask_proxy(url: Optional[str]) -> Optional[str]:
    """页面上显示的代理：去掉账号密码。"""
    if not url:
        return None
    from urllib.parse import urlsplit
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        port = None
    return f"{u.scheme}://{u.hostname}:{port}" + ("（带账号密码）" if u.username else "")


def set_proxy(db: Session, a: Account, url: Optional[str]):
    """绑定 / 清除代理。改过以后清掉「代理连不上」，暂停中的运行接着跑。"""
    a.proxy = validate_proxy(url) if url and url.strip() else None
    a.proxy_error = None
    from server.services import dispatch
    dispatch.resume_paused(db, a.platform, f"{label(a)}改了代理")


def busy_profiles(db: Session, node_id: int) -> set:
    """这台节点上正在被执行尝试占用的账号。"""
    from server.models import Attempt
    return set(db.scalars(select(Attempt.profile).where(Attempt.node_id == node_id, Attempt.status == "running",
                                                       Attempt.profile.is_not(None))))


def label(a: Account) -> str:
    n = a.profile[len(a.platform) + 1:] if a.profile.startswith(a.platform + "_") else "1"
    return f"{PLATFORM_TITLE.get(a.platform, a.platform)}账号 {n}" + (f"（{a.user_name}）" if a.user_name else "")


def pick(db: Session, node: Node, plugin: str, platform: str, run: Run) -> tuple[str, Optional[str], str]:
    """领取时给这次运行挑账号。返回 (结果, 账号 profile, 说明)：
    ok 挑到了 / wait 都在被占用，留在队列里等 / none 没有能用的（全部额度用完或失效）。"""
    busy = busy_profiles(db, node.id)
    want = (run.params or {}).get("_profile")
    if want:                                   # 账号页发起的检查 / 扫码登录：指定账号
        return ("wait", None, "") if want in busy else ("ok", want, "")
    allowed = set((run.params or {}).get("_accounts") or [])
    accts = list(db.scalars(select(Account).where(Account.node_id == node.id, Account.platform == platform)))
    if allowed:
        accts = [a for a in accts if a.id in allowed]
        if not accts:                          # 任务选的账号都不在这台节点上：留给别的节点
            return "wait", None, ""
    elif not accts:                            # 还没有账号记录：用默认目录
        return ("wait", None, "") if platform in busy else ("ok", platform, "")
    ok = [a for a in accts if usable(a) and a.profile not in busy]
    if ok:
        # 优先：确认有效的 → 今天用得少的 → 最久没用的
        ok.sort(key=lambda a: (a.status != "active", requests_today(a), a.last_used_at or utcnow().replace(year=2000)))
        a = ok[0]
        a.last_used_at = utcnow()
        return "ok", a.profile, label(a)
    if any(usable(a) and a.profile in busy for a in accts):
        return "wait", None, ""
    # 这台节点上没有能用的，但别的节点上还有（任务选的账号里、或同平台的）：留给别的节点
    others = select(Account).where(Account.platform == platform, Account.node_id != node.id)
    if run.pinned_node_id is None and any(usable(a) and (not allowed or a.id in allowed) for a in db.scalars(others)):
        return "wait", None, ""
    def why(a: Account) -> str:
        if not a.enabled:
            return "已停用"
        if a.proxy_error:
            return "代理连不上"
        if in_cooldown(a):
            return f"平台限频，冷却到 {local_time(a.cooldown_until)}"
        return "今天额度已用完" if is_exhausted(a) else STATUS.get(a.status, a.status)
    reasons = "；".join(f"{label(a)}：{why(a)}" for a in accts)
    return "none", None, reasons


DEFAULT_LIMITS = {"zhihu": 1000, "douyin": 800, "xhs": 600, "bili": 1000, "weibo": 800, "wechat": 200}    # 插件 META 里没写 default_daily_limit 时的兜底


def default_limit(db: Session, a: Account) -> int:
    """插件默认的每日上限（META.default_daily_limit），账号没单独设置时用它。"""
    node = db.get(Node, a.node_id)
    meta = ((node.plugins if node else None) or {}).get(a.plugin) or {}
    return int(meta.get("default_daily_limit") or DEFAULT_LIMITS.get(a.platform, 800))


def effective_limit(db: Session, a: Account) -> int:
    """账号今天的上限：手动设的优先；没设时用插件默认值，新账号头几天再按比例打折（见 guard.ramp_factor）。"""
    if a.daily_limit:
        return int(a.daily_limit)
    from server.services import guard
    return max(1, int(default_limit(db, a) * guard.ramp_factor(db, a)))


def set_limit(db: Session, a: Account, limit: Optional[int]):
    """改账号的每日上限（None = 恢复默认），并按新上限重新判断今天额度是否用完。"""
    a.daily_limit = int(limit) if limit else None
    used_up = requests_today(a) >= effective_limit(db, a)
    if used_up and not is_exhausted(a):
        a.exhausted_date = today()
    elif not used_up and is_exhausted(a):
        a.exhausted_date = None
        from server.services import dispatch
        dispatch.resume_paused(db, a.platform, f"{label(a)}调高了每日上限")


def mark_exhausted(db: Session, node_id: int, platform: str, plugin: str, profile: Optional[str]) -> Account:
    a = get_or_create(db, node_id, platform, plugin, profile)
    a.exhausted_date = today()
    set_requests(a, max(requests_today(a), effective_limit(db, a)))
    return a


def has_other_usable(db: Session, platform: str, exclude: Optional[str], node_id: Optional[int]) -> bool:
    q = select(Account).where(Account.platform == platform)
    if node_id:
        q = q.where(Account.node_id == node_id)
    return any(usable(a) and a.profile != exclude for a in db.scalars(q))


def _title(a: Account, db: Session) -> str:
    node = db.get(Node, a.node_id)
    return f"{PLATFORM_TITLE.get(a.platform, a.platform)}账号（节点 {node.name if node else a.node_id}）"


def set_status(db: Session, a: Account, status: str, message: Optional[str] = None, run_id: Optional[int] = None):
    prev = a.status
    a.status = status
    a.last_check_at = utcnow()
    if run_id:
        a.last_run_id = run_id
    if status == "active":
        if a.first_ok_at is None:                # 第一次登录有效（以前登录过的老账号记成很早，不按新账号限额）
            a.first_ok_at = utcnow() if a.last_ok_at is None else datetime(2000, 1, 1)
        a.last_ok_at, a.fail_streak, a.message = utcnow(), 0, None
    else:
        a.fail_streak = (a.fail_streak or 0) + 1
        a.message = (message or "")[:512] or a.message
    if prev == status:
        return
    if status in ("expired", "verify", "risk"):
        from server.services import alerts
        alerts.record_account(db, a, status, message)
    if status in ("verify", "risk"):             # 平台级熔断：短时间内好几个号接连出事就整个平台停一阵
        from server.services import guard
        guard.record_risk(db, a, status, message)
    if status == "active":                       # 账号恢复有效：暂停中的运行接着跑
        from server.services import dispatch
        dispatch.resume_paused(db, a.platform, f"{label(a)}已登录有效")
    path = "/accounts"
    who = _title(a, db)
    if status in ("expired", "verify"):
        what = "登录已失效，需要重新扫码" if status == "expired" else "平台要求过验证"
        notify.emit(db, "account_expired", f"{who}{what}",
                    f"{message or what}\n到控制中心「账号」页点「扫码登录」处理；没有别的号可用的采集运行会暂停，登录有效后自动从断点继续。",
                    path, dedupe_key=f"account:{a.id}:{status}")
    elif status == "risk":
        notify.emit(db, "account_risk", f"{who}被风控或签名失效", message or "接口连续被拦截，建议暂停一段时间再跑",
                    path, dedupe_key=f"account:{a.id}:risk")
    elif status == "active" and prev in ("expired", "verify", "risk"):
        notify.emit(db, "account_ok", f"{who}已恢复有效", f"当前登录：{a.user_name or '（未知昵称）'}", path,
                    dedupe_key=f"account:{a.id}:ok", dedupe_hours=0)


def on_run_finished(db: Session, run: Run, error_type: Optional[str], error: Optional[str], profile: Optional[str] = None):
    """运行结束后更新账号：优先看插件上报的 output.account，其次看失败类型。"""
    node = db.get(Node, run.node_id) if run.node_id else None
    platform = platform_of(node, run.plugin)
    if not node or not platform:
        return
    info = (run.output or {}).get("account") if isinstance(run.output, dict) else None
    if not info and error_type not in ("need_login", "sign_invalid", "daily_limit"):
        return
    a = get_or_create(db, node.id, platform, run.plugin, profile or (info or {}).get("profile"))
    if info:
        if info.get("user_name"):
            a.user_name = str(info["user_name"])[:128]
        if info.get("user_url"):
            a.user_url = str(info["user_url"])[:255]
        if info.get("today_requests") is not None:
            set_requests(a, info["today_requests"])
        # 上限以账号上的设置为准（插件按领取时下发的 _daily_limit 计数），上报的值不覆盖设置
        if requests_today(a) >= effective_limit(db, a):
            a.exhausted_date = today()
    if error_type is None and (run.kind or "collect") == "collect" and a.cooldown_level:
        a.cooldown_level, a.cooldown_until = None, None     # 采集成功了：平台限频档位清零
    if error_type == "daily_limit" and is_platform_limit(error):
        # 平台限频：冷却已在 dispatch 里记上（mark_cooldown），不算「今天额度用完」——那是我们自己的每日上限
        notify.emit(db, "daily_limit", f"{label(a)}被平台限频，{local_time(a.cooldown_until)} 后自动重试",
                    f"{error or ''}\n运行 #{run.id} 已暂停。平台的频率限制不按 0 点解除，这个号先冷却 "
                    f"{cooldown_hours(a)} 小时，到点自动从断点继续；连着被限会冷却更久（最长 72 小时）。"
                    "想提前试可以在运行详情页点「继续」。".strip(), f"/runs/{run.id}",
                    dedupe_key=f"account:{a.id}:cooldown:{a.cooldown_level}", dedupe_hours=24)
    elif error_type == "daily_limit":
        a.exhausted_date = today()
        # 走到这里说明没有别的账号可换了：提醒一次（按平台按天去重）
        notify.emit(db, "daily_limit", f"{PLATFORM_TITLE.get(platform, platform)}所有账号今天的额度都用完了",
                    f"{error or ''}\n运行 #{run.id} 已暂停，明天 0 点额度恢复后自动从断点继续。".strip(), f"/runs/{run.id}", dedupe_key=f"platform:{platform}:limit:{today()}", dedupe_hours=24)
    if info and info.get("logged_in"):
        status = "active"
        a.proxy_error = None                         # 能登录说明代理（如果有）是通的
    elif info and info.get("status") in STATUS:
        status = info["status"]
    elif error_type == "need_login":
        status = "verify" if error and "验证" in error else "expired"
    elif error_type == "sign_invalid":
        status = "risk"
    elif error_type == "daily_limit":
        status = a.status if a.status != "unknown" else "active"
    else:
        status = "expired"
    msg = (info or {}).get("message") or (error if error_type else None)
    if a.status == "unknown" and status == "expired" and (run.kind == "account" or a.last_ok_at is None):
        # 从没登录成功过的账号（比如刚添加、扫码超时）：还是「未登录」，不算失效，也不发失效通知
        a.message, a.last_check_at, a.last_run_id = (msg or "还没有扫码登录")[:512], utcnow(), run.id
        return
    set_status(db, a, status, msg, run.id)


# ---------------- 检查 / 扫码登录运行 ----------------
def _hidden_task(db: Session, plugin: str, platform: str) -> Task:
    t = db.scalar(select(Task).where(Task.plugin == plugin, Task.hidden.is_(True)))
    if t is None:
        t = Task(name=ACCOUNT_TASK.format(PLATFORM_TITLE.get(platform, platform)), plugin=plugin, params={},
                 run_mode="selected", node_ids=[], hidden=True, enabled=True, collect_mode="incremental")
        db.add(t)
        db.flush()
    return t


def enqueue_action(db: Session, a: Account, action: str) -> Run:
    """action：check 只检查登录态（不弹扫码、不采集）/ login 扫码登录（不采集）/ cookie 导入 Cookie 后检查。"""
    from server.services import dispatch

    node = db.get(Node, a.node_id)
    if node is None or not dispatch.node_is_online(node):
        raise dispatch.DispatchError("节点不在线")
    meta = (node.plugins or {}).get(a.plugin)
    if not meta:
        raise dispatch.DispatchError(f"节点上没有插件 {a.plugin}")
    task = _hidden_task(db, a.plugin, a.platform)
    run = dispatch._enqueue(db, task, meta, "account", node.id, {"_action": action, "_profile": a.profile})
    run.kind = "account"
    db.commit()
    return run


def pending_action(db: Session, a: Account) -> Optional[Run]:
    """这个账号正在排队 / 进行中的检查或扫码登录运行。"""
    from server.services.dispatch import ACTIVE_RUN_STATUS
    runs = db.scalars(select(Run).where(Run.kind == "account", Run.plugin == a.plugin, Run.pinned_node_id == a.node_id,
                                        Run.status.in_(ACTIVE_RUN_STATUS)))
    return next((r for r in runs if ((r.params or {}).get("_profile") or a.platform) == a.profile), None)


def has_pending_action(db: Session, a: Account) -> bool:
    return pending_action(db, a) is not None


def add_account(db: Session, node: Node, platform: str) -> Account:
    """在节点上给平台加一个账号：浏览器目录按 平台_序号 命名（第一个账号是平台名本身）。"""
    plugin = next((p for p, m in (node.plugins or {}).items() if (m or {}).get("account_platform") == platform), None)
    if not plugin:
        raise ValueError(f"节点 {node.name} 上没有{PLATFORM_TITLE.get(platform, platform)}插件")
    used = set(db.scalars(select(Account.profile).where(Account.node_id == node.id, Account.platform == platform)))
    profile = platform if platform not in used else next(f"{platform}_{i}" for i in range(2, 100) if f"{platform}_{i}" not in used)
    a = get_or_create(db, node.id, platform, plugin, profile)
    db.commit()
    return a


def patrol(db: Session) -> int:
    """巡检：给每个启用、节点在线、没有在排队的账号排一次检查。"""
    from server.services import dispatch

    n = 0
    for a in db.scalars(select(Account).where(Account.enabled.is_(True))):
        node = db.get(Node, a.node_id)
        if node is None or not dispatch.node_is_online(node) or has_pending_action(db, a):
            continue
        try:
            enqueue_action(db, a, "check")
            n += 1
        except dispatch.DispatchError as e:
            log.info("账号 %s 巡检跳过：%s", a.id, e)
    return n


def discover(db: Session) -> int:
    """按节点上报的插件，给每个「节点 + 媒体平台」建好账号记录（状态未检查），账号页一打开就能看到。"""
    n = 0
    for node in db.scalars(select(Node)):
        for plugin, meta in (node.plugins or {}).items():
            p = (meta or {}).get("account_platform")
            if p and not db.scalar(select(Account.id).where(Account.node_id == node.id, Account.platform == p)):
                get_or_create(db, node.id, p, plugin)
                n += 1
    db.commit()
    return n
