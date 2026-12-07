"""调度核心：触发运行、节点领取、租约续约、结束与重试、取消、结果入库。

领取顺序参考 Crawlab 的 TaskServerV2.Fetch：先取指定给本节点的队列项，再取任意节点的，
按优先级、入队顺序排序；这里额外做能力与槽位匹配，并用 SKIP LOCKED 支持多节点并发领取。
"""
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.config import settings
from server.db import utcnow
from server.models import Attempt, Node, ResultItem, Run, RunLog, Task, TaskQueue
from server.services import alerts, changes

# 可自动重试的错误类型：网络、超时、进程崩溃、租约过期
RETRYABLE_ERRORS = {"network", "timeout", "crash", "lease_expired"}
ACTIVE_RUN_STATUS = ("queued", "running", "waiting_human")
# 账号类失败：媒体平台按账号处理——有别的号就换号从断点继续，没有就暂停等账号恢复
ACCOUNT_SWITCH_ERRORS = ("daily_limit", "need_login", "sign_invalid", "proxy_error")


class DispatchError(Exception):
    pass


# ---------------- 插件与节点 ----------------
def plugin_meta(db: Session, plugin: str) -> Optional[dict]:
    """从任意上报过该插件的节点取插件 META（插件随 Agent 代码发布）。"""
    for node in db.scalars(select(Node)):
        meta = (node.plugins or {}).get(plugin)
        if meta:
            return meta
    return None


def known_plugins(db: Session) -> dict:
    """汇总所有节点上报的插件，供界面选择。"""
    res: dict = {}
    for node in db.scalars(select(Node).order_by(Node.id)):
        for name, meta in (node.plugins or {}).items():
            res.setdefault(name, meta)
    return res


def node_is_online(node: Node) -> bool:
    return bool(node.last_heartbeat) and node.last_heartbeat > utcnow() - timedelta(seconds=settings.offline_seconds)


def node_matches(node: Node, plugin: str, caps: list) -> bool:
    return plugin in (node.plugins or {}) and set(caps) <= set(node.capabilities or [])


# ---------------- 触发运行 ----------------
def resolve_params(db: Session, task: Task, meta: dict) -> dict:
    """运行参数：插件参数里声明 widget=recipe 的，把模板定义快照进 _recipe，并合并模板变量默认值。"""
    from server.models import AxRecipe
    from server.recipes import validate_recipe

    params = dict(task.params or {})
    for key, spec in (meta.get("params") or {}).items():
        if not isinstance(spec, dict) or spec.get("widget") != "recipe":
            continue
        name = params.get(key)
        rec = db.scalar(select(AxRecipe).where(AxRecipe.name == name)) if name else None
        if rec is None:
            raise DispatchError(f"模板 {name or '(未选择)'} 不存在")
        if not rec.enabled:
            raise DispatchError(f"模板 {name} 已停用")
        want = spec.get("system") or "macos"
        got = (rec.definition or {}).get("system") or "macos"
        if want != got:
            zh = {"macos": "macOS", "windows": "Windows"}
            raise DispatchError(f"模板 {name} 是 {zh.get(got, got)} 模板，这个插件只能跑 {zh.get(want, want)} 模板")
        try:
            validate_recipe(rec.definition)
        except ValueError as e:
            raise DispatchError(f"模板 {name} 校验失败：{e}")
        vars_ = dict(params.get("vars") or {})
        for vname, vspec in (rec.definition.get("vars") or {}).items():
            if vars_.get(vname) in (None, ""):
                vars_[vname] = vspec.get("default", "")
            if vspec.get("required") and vars_.get(vname) in (None, ""):
                raise DispatchError(f"模板变量 {vname} 必填")
        params["vars"] = vars_
        params["_recipe"] = {"name": rec.name, "title": rec.title, "version": rec.version,
                             "definition": rec.definition}
    return params


def _enqueue(db: Session, task: Task, meta: dict, trigger: str, pinned: Optional[int],
             params: Optional[dict] = None) -> Run:
    return _new_run(db, task, meta, trigger, pinned, params)


def _new_run(db: Session, task: Task, meta: dict, trigger: str, pinned: Optional[int],
             params: Optional[dict] = None) -> Run:
    params = dict(params if params is not None else (task.params or {}))
    if task.accounts:                        # 媒体平台：任务限定了账号，随运行快照下去，领取时只在这几个里挑
        params["_accounts"] = list(task.accounts)
    run = Run(
        task_id=task.id, trigger=trigger, pinned_node_id=pinned, plugin=task.plugin,
        params=params, priority=task.priority,
        required_caps=list(meta.get("capabilities", [])), slot=meta.get("slot", "browser"),
        status="queued", kind="probe" if meta.get("kind") == "probe" else "collect",
    )
    db.add(run)
    db.flush()
    db.add(TaskQueue(run_id=run.id, plugin=run.plugin, priority=run.priority, node_id=pinned,
                     required_caps=run.required_caps, slot=run.slot))
    return run


def trigger_task(db: Session, task: Task, trigger: str = "manual") -> list[Run]:
    """按运行模式创建运行并入队（random 一条；selected/all 每个节点一条，参考 Crawlab 运行模式）。"""
    meta = plugin_meta(db, task.plugin)
    if not meta:
        raise DispatchError(f"没有任何节点上报插件 {task.plugin}")
    from server.services.plugins import is_enabled
    if not is_enabled(db, task.plugin):
        raise DispatchError(f"插件 {task.plugin} 已停用：到「插件」页启用后再运行")
    caps = meta.get("capabilities", [])
    params = resolve_params(db, task, meta)
    runs: list[Run] = []

    def _enqueue(db, task, meta, trigger, pinned, params):        # 有没跑完、参数没变的上一轮：接着它的断点跑
        prev = last_resumable(db, task, pinned, params)
        if prev is not None:
            resume_run(db, prev, "定时触发" if trigger == "cron" else "再次运行任务")
            prev._resumed = True
            return prev
        return _new_run(db, task, meta, trigger, pinned, params)
    if task.run_mode == "selected":
        if not task.node_ids:
            raise DispatchError("selected 模式需要选择节点")
        for nid in task.node_ids:
            runs.append(_enqueue(db, task, meta, trigger, int(nid), params))
    elif task.run_mode == "all":
        nodes = [n for n in db.scalars(select(Node).where(Node.enabled.is_(True)))
                 if node_is_online(n) and node_matches(n, task.plugin, caps)]
        if not nodes:
            raise DispatchError("没有在线且满足能力要求的节点")
        for n in nodes:
            runs.append(_enqueue(db, task, meta, trigger, n.id, params))
    else:
        runs.append(_enqueue(db, task, meta, trigger, None, params))
    db.commit()
    return runs


# ---------------- 断点续爬：暂停 / 继续 / 放弃 ----------------
def is_resumable(run: Run) -> bool:
    """能接着跑：暂停中的；或者带着断点失败 / 被停止的采集运行。"""
    if (run.kind or "collect") != "collect":
        return False
    return run.status == "paused" or (run.status in ("failed", "cancelled") and bool(run.checkpoint))


def _user_params(p: Optional[dict]) -> dict:
    return {k: v for k, v in (p or {}).items() if not k.startswith("_")}


def last_resumable(db: Session, task: Task, pinned: Optional[int], params: dict) -> Optional[Run]:
    """任务在这个节点（或不指定节点）上最近一次运行如果没跑完、参数也没改，就返回它。"""
    q = select(Run).where(Run.task_id == task.id, (Run.kind.is_(None)) | (Run.kind == "collect"))
    q = q.where(Run.pinned_node_id.is_(None) if pinned is None else Run.pinned_node_id == pinned)
    r = db.scalar(q.order_by(Run.id.desc()).limit(1))
    if r is None or not is_resumable(r) or _user_params(r.params) != _user_params(params):
        return None
    return r


def _run_log(db: Session, run: Run, message: str, level: str = "INFO"):
    """写一条运行日志（挂在最近一次尝试上；还没有尝试的不写）。"""
    aid = db.scalar(select(func.max(Attempt.id)).where(Attempt.run_id == run.id))
    if aid:
        db.add(RunLog(attempt_id=aid, run_id=run.id, level=level, message=message))


def resume_run(db: Session, run: Run, why: str = "手动继续"):
    """让没跑完的运行重新排队，从断点接着采（同一个运行：变化识别仍按一整轮算）。"""
    if not is_resumable(run):
        raise DispatchError("这个运行不能继续：只有暂停中的，或带着断点失败 / 停止的采集运行可以继续")
    run.status = "queued"
    run.cancel_requested = False
    run.pause_reason = None
    run.finished_at = None
    run.human_message = None
    run.attempt_base = db.scalar(select(func.count(Attempt.id)).where(Attempt.run_id == run.id)) or 0
    if db.scalar(select(func.count(TaskQueue.id)).where(TaskQueue.run_id == run.id)) == 0:
        db.add(TaskQueue(run_id=run.id, plugin=run.plugin, priority=run.priority, node_id=run.pinned_node_id,
                         required_caps=run.required_caps, slot=run.slot))
    _run_log(db, run, f"{why}：" + ("从断点接着采" if run.checkpoint else "重新排队（插件没有存断点，会从头采）"))


def discard_checkpoint(db: Session, run: Run):
    """放弃断点：下次运行任务从头开始一轮。暂停中的运行改为已停止。"""
    run.checkpoint = None
    if run.status == "paused":
        run.status = "cancelled"
    _run_log(db, run, "已放弃断点，下次运行任务会从头开始")


def _pause(db: Session, run: Run, error_type: str, error: str, platform: str):
    from server.services import accounts
    title = accounts.PLATFORM_TITLE.get(platform, platform)
    run.status, run.finished_at = "paused", utcnow()
    run.error_type = error_type
    run.cancel_requested, run.pause_reason = False, None
    from server.services import guard
    if error_type in (guard.PAUSE_CIRCUIT, guard.PAUSE_HOURS):
        msg = guard.pause_message(db, error_type, platform)
        run.error = (f"{error}\n" if error else "") + f"已暂停：{msg}"
        _run_log(db, run, f"已暂停：{msg}", "WARN")
        return
    if "验证" in (error or ""):                   # 平台要求人工验证（滑块 / 验证码）：不会自己好，要人处理
        run.error = (f"{error}\n已暂停：{title}要求人工验证。在任务里打开「显示浏览器窗口」保存，再回到这里点「继续」，"
                     "在节点电脑弹出的浏览器窗口里完成验证，之后从断点接着采")[:2000]
        _run_log(db, run, "已暂停：平台要求人工验证，打开「显示浏览器窗口」后点「继续」", "WARN")
        return
    when = {"daily_limit": "明天 0 点额度恢复后", "proxy_error": "在「账号」页修好代理后"}.get(error_type, "账号重新登录有效后")
    end = accounts.cooldown_end(db, platform) if error_type == "daily_limit" else None
    if end and (accounts.is_platform_limit(error) or "平台限频" in (error or "")):
        when = f"平台限频冷却结束（{accounts.local_time(end)}）后"
    run.error = f"{error}\n已暂停：没有能用的{title}账号，{when}自动从断点继续；也可以在运行详情页点「继续」"[:2000]
    _run_log(db, run, f"已暂停，{when}自动从断点继续", "WARN")


def resume_paused(db: Session, platform: Optional[str] = None, why: str = "账号可用了",
                  error_types: Optional[tuple] = None) -> list[int]:
    """把暂停中的运行重新排队：额度恢复（0 点）、账号重新登录有效、调高上限、重新启用账号、熔断结束、进入采集时段时调用。
    error_types 给了就只继续因为这几种原因暂停的。平台熔断中、不在采集时段的不继续（到点由 guard.tick 继续）。"""
    from server.services import accounts, guard
    done, gcache = [], {}
    for run in db.scalars(select(Run).where(Run.status == "paused").order_by(Run.id)).all():
        p = (plugin_meta(db, run.plugin) or {}).get("account_platform")
        if platform and p != platform:
            continue
        if error_types and run.error_type not in error_types:
            continue
        if guard.blocked(db, p, gcache):
            continue
        if p and not accounts.has_other_usable(db, p, None, run.pinned_node_id):
            continue
        resume_run(db, run, f"自动继续（{why}）")
        done.append(run.id)
    return done


def has_active_run(db: Session, task_id: int) -> bool:
    return db.scalar(select(func.count(Run.id)).where(
        Run.task_id == task_id, Run.status.in_(ACTIVE_RUN_STATUS))) > 0


# ---------------- 领取 ----------------
def claim(db: Session, node: Node, free_slots: dict) -> Optional[tuple[Attempt, Run]]:
    """节点领取一个可执行的运行，创建执行尝试并发放租约。"""
    if not node.enabled:
        return None
    now = utcnow()
    q = (select(TaskQueue)
         .where((TaskQueue.node_id == node.id) | (TaskQueue.node_id.is_(None)))
         # 同优先级按运行创建先后：重试 / 换号重排的运行不会被后来的运行插队
         .order_by(TaskQueue.node_id.is_(None), TaskQueue.priority.desc(), TaskQueue.run_id, TaskQueue.id)
         .limit(50)
         .with_for_update(skip_locked=True))
    # 互斥组：插件 META 声明 "exclusive": "zhihu" 的，同一节点同一组同时只跑一个（同一账号、同一浏览器目录）
    metas = node.plugins or {}
    running_plugins = db.scalars(select(Run.plugin).join(Attempt, Attempt.run_id == Run.id)
                                 .where(Attempt.node_id == node.id, Attempt.status == "running")).all()
    busy_groups = {(metas.get(p) or {}).get("exclusive") for p in running_plugins} - {None, ""}
    from server.services import guard
    gcache: dict = {}
    for item in db.scalars(q).all():
        if item.plugin not in metas:
            continue
        platform = (metas.get(item.plugin) or {}).get("account_platform")
        group = (metas.get(item.plugin) or {}).get("exclusive")
        if group and group in busy_groups and not platform:
            continue                                  # 同组已有运行：留在队列里等它结束（媒体平台改为按账号互斥，见下）
        if not set(item.required_caps or []) <= set(node.capabilities or []):
            continue
        if item.slot != "none" and int(free_slots.get(item.slot, 0)) <= 0:
            continue
        profile, picked = None, ""
        if platform:                                  # 媒体平台：挑一个能用、没被占用的账号；同一账号同时只跑一个
            from server.services import accounts
            pre = db.get(Run, item.run_id)
            if pre is None:
                continue
            if (pre.kind or "collect") == "collect" and guard.blocked(db, platform, gcache):
                continue                              # 平台熔断中 / 不在采集时段：留在队列里，到点再派
            if (pre.kind or "collect") == "collect" and (pre.params or {}).get("guest_mode") in (True, "true", 1):
                picked = "游客访问（不登录、不占账号额度）"     # B站 / 微博的游客模式：不挑账号
            else:
                verdict, profile, picked = accounts.pick(db, node, item.plugin, platform, pre)
                if verdict == "wait":
                    continue
                if verdict == "none":
                    _fail_no_account(db, item, pre, platform, picked)
                    continue
        # 删除队列项成功才算抢到（SQLite 下没有 SKIP LOCKED，靠 rowcount 防重复领取）
        if db.execute(delete(TaskQueue).where(TaskQueue.id == item.id)).rowcount == 0:
            continue
        run = db.get(Run, item.run_id)
        if run is None or run.status != "queued":
            continue
        attempt_no = db.scalar(select(func.count(Attempt.id)).where(Attempt.run_id == run.id)) + 1
        attempt = Attempt(run_id=run.id, node_id=node.id, attempt_no=attempt_no, slot=item.slot, profile=profile,
                          status="running", lease_expires_at=now + timedelta(seconds=settings.lease_seconds))
        db.add(attempt)
        if picked and (run.kind or "collect") == "collect":
            db.flush()
            db.add(RunLog(attempt_id=attempt.id, run_id=run.id, level="INFO",
                          message=f"本次使用{picked}" + ("（接着上次的进度）" if run.checkpoint else "") + _proxy_note(db, node, profile)))
        run.status = "running"
        run.node_id = node.id
        run.started_at = run.started_at or now
        run.error_type = run.error = None
        db.commit()
        return attempt, run
    db.commit()
    return None


def _proxy_note(db: Session, node: Node, profile: Optional[str]) -> str:
    from server.models import Account
    from server.services import accounts
    a = db.scalar(select(Account).where(Account.node_id == node.id, Account.profile == profile)) if profile else None
    return f"，走代理 {accounts.mask_proxy(a.proxy)}" if a is not None and a.proxy else ""


def _fail_no_account(db: Session, item: TaskQueue, run: Run, platform: str, reasons: str):
    """没有能用的账号（全部额度用完 / 失效 / 停用）：采集运行暂停（等账号恢复后自动继续），检查 / 登录运行直接结束。"""
    from server.services import accounts, notify

    db.execute(delete(TaskQueue).where(TaskQueue.id == item.id))
    exhausted = "额度已用完" in reasons or "平台限频" in reasons
    title = accounts.PLATFORM_TITLE.get(platform, platform)
    error_type = "daily_limit" if exhausted else "proxy_error" if "代理连不上" in reasons else "need_login"
    alerts.record(db, "no_account", f"没有能用的{title}账号：{reasons}", "error", run=run, platform=platform)
    if (run.kind or "collect") == "collect":
        _pause(db, run, error_type, f"没有能用的{title}账号：{reasons}", platform)
        what = ("已暂停，平台限频冷却结束后自动继续" if "平台限频" in reasons else
                "已暂停，明天 0 点额度恢复后自动继续" if exhausted else "已暂停，账号重新登录后自动继续")
    else:
        run.status, run.finished_at = "failed", utcnow()
        run.error_type, run.error = error_type, f"没有能用的{title}账号：{reasons}"
        what = "没有执行"
    notify.emit(db, "daily_limit" if exhausted else "account_expired",
                f"{title}没有能用的账号，运行 #{run.id} {what}", reasons, f"/runs/{run.id}",
                dedupe_key=f"platform:{platform}:none:{accounts.today()}", dedupe_hours=6)


# ---------------- 租约 ----------------
def get_valid_attempt(db: Session, attempt_id: int, node: Node) -> Optional[Attempt]:
    """校验执行尝试仍有效：属于该节点、运行中、租约未过期。无效返回 None（调用方回 409）。"""
    a = db.get(Attempt, attempt_id)
    if a is None or a.node_id != node.id or a.status != "running" or a.lease_expires_at <= utcnow():
        return None
    return a


def heartbeat(db: Session, node: Node, running_ids: list[int]) -> dict:
    """续约节点上所有在跑的执行尝试；返回需要取消和已失效的列表。"""
    now = utcnow()
    node.last_heartbeat = now
    node.status = "online"
    renewed, cancel, invalid = [], [], []
    for aid in running_ids:
        a = get_valid_attempt(db, aid, node)
        if a is None:
            invalid.append(aid)
            continue
        a.lease_expires_at = now + timedelta(seconds=settings.lease_seconds)
        renewed.append(aid)
        run = db.get(Run, a.run_id)
        if run is not None and run.cancel_requested:
            cancel.append(aid)
    db.commit()
    return {"renewed": renewed, "cancel": cancel, "invalid": invalid}


# ---------------- 结束与重试 ----------------
def _paused_by_guard(db: Session, run: Run) -> bool:
    """熔断 / 采集时段叫停的运行：停下来后转「暂停」（断点保留，到点自动继续），而不是「已取消」。"""
    if not run.pause_reason:
        return False
    from server.services import accounts
    platform = (plugin_meta(db, run.plugin) or {}).get("account_platform") or ""
    _pause(db, run, run.pause_reason, "", platform)
    return True


def _requeue_or_fail(db: Session, run: Run, attempt: Attempt):
    if run.cancel_requested:
        if _paused_by_guard(db, run):
            return
        run.status = "cancelled"
        run.finished_at = utcnow()
        return
    if attempt.error_type in ACCOUNT_SWITCH_ERRORS and attempt.profile and (run.kind or "collect") == "collect":
        # 媒体平台账号出问题（额度用完 / 登录失效 / 被风控）：还有别的账号能用就换号从断点继续（不占重试次数），
        # 没有就暂停，等额度恢复或账号重新登录后自动继续
        from server.services import accounts
        node = db.get(Node, attempt.node_id)
        platform = accounts.platform_of(node, run.plugin)
        if platform:
            if attempt.error_type == "daily_limit" and accounts.is_platform_limit(attempt.error):
                a = accounts.mark_cooldown(db, attempt.node_id, platform, run.plugin, attempt.profile)
                why = f"被平台限频了，{accounts.cooldown_hours(a)} 小时内（到 {accounts.local_time(a.cooldown_until)}）不用这个号"
            elif attempt.error_type == "daily_limit":
                a = accounts.mark_exhausted(db, attempt.node_id, platform, run.plugin, attempt.profile)
                why = "今天的额度用完了"
            elif attempt.error_type == "proxy_error":
                # 代理连不上：这个号先不用（不改登录状态），到「账号」页修好代理后自动恢复
                from server.services import notify
                a = accounts.get_or_create(db, attempt.node_id, platform, run.plugin, attempt.profile)
                a.proxy_error = (attempt.error or "代理连不上")[:512]
                why = f"的代理 {accounts.mask_proxy(a.proxy) or ''} 连不上"
                notify.emit(db, "proxy_error", f"{accounts.label(a)}的代理连不上",
                            f"{a.proxy_error}\n到「账号」页检查或更换代理；在这之前这个号不会被挑中。", "/accounts",
                            dedupe_key=f"account:{a.id}:proxy")
            else:
                accounts.on_run_finished(db, run, attempt.error_type, attempt.error, attempt.profile)
                a = accounts.get_or_create(db, attempt.node_id, platform, run.plugin, attempt.profile)
                why = "登录失效了" if attempt.error_type == "need_login" else "被风控了"
            from server.services import guard
            blocked = guard.blocked(db, platform)
            if blocked:                                 # 这个号出事刚好触发了熔断（或已不在采集时段）：不换号，暂停
                _pause(db, run, blocked, attempt.error or "", platform)
                return
            if accounts.has_other_usable(db, platform, attempt.profile, run.pinned_node_id):
                run.status = "queued"
                run.error_type, run.error = attempt.error_type, attempt.error
                db.add(TaskQueue(run_id=run.id, plugin=run.plugin, priority=run.priority, node_id=run.pinned_node_id,
                                 required_caps=run.required_caps, slot=run.slot))
                db.add(RunLog(attempt_id=attempt.id, run_id=run.id, level="WARN",
                              message=f"{accounts.label(a)}{why}，换别的账号从断点继续"))
                return
            if attempt.error_type == "daily_limit":     # 更新账号信息、发「所有账号额度用完」通知
                accounts.on_run_finished(db, run, attempt.error_type, attempt.error, attempt.profile)
            _pause(db, run, attempt.error_type, attempt.error or "", platform)
            return
    retries = db.scalar(select(func.count(Attempt.id)).where(
        Attempt.run_id == run.id, Attempt.attempt_no > (run.attempt_base or 0),
        Attempt.error_type.in_(RETRYABLE_ERRORS))) or 0
    if attempt.error_type in RETRYABLE_ERRORS and retries <= settings.max_retries:
        run.status = "queued"
        run.error_type, run.error = attempt.error_type, attempt.error
        db.add(TaskQueue(run_id=run.id, plugin=run.plugin, priority=run.priority, node_id=run.pinned_node_id,
                         required_caps=run.required_caps, slot=run.slot))
        return
    run.status = "failed"
    run.error_type, run.error = attempt.error_type, attempt.error
    run.finished_at = utcnow()


def _refresh_item_count(db: Session, run: Run):
    """本次运行采到的条数（按采集记录算；旧数据没有记录时按 last_run_id 算）。"""
    run.item_count = changes.seen_count(db, run.id) or \
        db.scalar(select(func.count(ResultItem.id)).where(ResultItem.last_run_id == run.id)) or 0


def finish(db: Session, attempt: Attempt, status: str, error_type: Optional[str] = None, error: Optional[str] = None,
           complete: Optional[bool] = None, incomplete_reason: Optional[str] = None, output: Optional[dict] = None):
    """执行尝试结束（幂等：已结束的尝试直接忽略）。"""
    if attempt.status != "running":
        return
    attempt.status = status if status in ("success", "failed", "cancelled") else "failed"
    attempt.error_type = error_type if attempt.status == "failed" else None
    attempt.error = error
    attempt.finished_at = utcnow()
    run = db.get(Run, attempt.run_id)
    if attempt.status == "failed":
        alerts.record(db, attempt.error_type or "error", attempt.error or "插件没有给出原因", "error", run=run, attempt=attempt)
    if run is not None:
        _refresh_item_count(db, run)
        run.human_message = None
        if output is not None:
            run.output = output
        if attempt.status == "success":
            run.status = "success"
            run.error_type = run.error = None
            run.finished_at = utcnow()
            if run.kind in ("probe", "account"):
                pass                             # 探查 / 账号检查不产生采集结果，不做变化识别
            else:
                run.complete = bool(complete)
                run.incomplete_reason = None if complete else (incomplete_reason or "插件没有上报是否完整采完")[:255]
                changes.finalize_run(db, run)    # 判断删除、更新范围基准、写变化统计
        else:
            # 失败 / 取消：已采到的新增和修改照常统计，但没采完，不判断删除
            run.stats = changes.run_stats(db, run.id) | {"judged_delete": False}
            if attempt.status == "cancelled":
                if not _paused_by_guard(db, run):
                    run.status = "cancelled"
                    run.finished_at = utcnow()
            else:
                _requeue_or_fail(db, run, attempt)
        if run.status in ("success", "failed"):
            _after_final(db, run, attempt)
    db.commit()


ACCOUNT_ERRORS = ("need_login", "sign_invalid", "daily_limit")    # 这几类由账号通知覆盖，不再单独发「运行失败」


def _after_final(db: Session, run: Run, attempt: Attempt):
    """运行到达最终状态后：更新账号状态（并按需通知）；最终失败的采集运行发「运行失败」通知。"""
    from server.services import accounts, notify

    err_type = attempt.error_type if run.status == "failed" else None
    try:
        accounts.on_run_finished(db, run, err_type, attempt.error if err_type else None, attempt.profile)
    except Exception:  # noqa: BLE001  账号更新失败不影响运行结束
        import logging
        logging.getLogger("crawlhub").exception("更新账号状态失败")
    if run.status == "failed" and (run.kind or "collect") == "collect" and err_type not in ACCOUNT_ERRORS:
        task = db.get(Task, run.task_id)
        notify.emit(db, "run_failed", f"运行 #{run.id} 失败：{task.name if task else run.plugin}",
                    f"[{err_type}] {(attempt.error or '')[:300]}", f"/runs/{run.id}", dedupe_key=f"run:{run.id}:failed")


def expire_leases(db: Session) -> int:
    """回收租约过期的执行尝试（节点断网 / Agent 退出），并按规则重试。"""
    now = utcnow()
    expired = db.scalars(select(Attempt).where(Attempt.status == "running", Attempt.lease_expires_at < now)).all()
    for a in expired:
        a.status = "expired"
        a.error_type = "lease_expired"
        a.error = "租约过期：节点失联或 Agent 退出"
        a.finished_at = now
        run = db.get(Run, a.run_id)
        alerts.record(db, "lease_expired", a.error, "error", run=run, attempt=a)
        if run is not None and run.status in ("running", "waiting_human"):
            run.human_message = None
            _refresh_item_count(db, run)
            _requeue_or_fail(db, run, a)
            if run.status == "failed":
                _after_final(db, run, a)
    # 节点离线判定（参考 Crawlab Master 监控，这里按心跳时间判断）
    db.execute(update(Node).where(Node.status == "online",
                                  Node.last_heartbeat < now - timedelta(seconds=settings.offline_seconds))
               .values(status="offline"))
    db.commit()
    return len(expired)


# ---------------- 等待人工 / 取消 ----------------
def set_waiting_human(db: Session, attempt: Attempt, waiting: bool, message: Optional[str]):
    run = db.get(Run, attempt.run_id)
    if run is None or run.status not in ("running", "waiting_human"):
        return
    was_waiting = run.status == "waiting_human"
    run.status = "waiting_human" if waiting else "running"
    run.human_message = message if waiting else None
    db.commit()
    if waiting and not was_waiting and (run.params or {}).get("_action") != "login":   # 自己点的扫码登录不用再提醒
        from server.services import notify
        task = db.get(Task, run.task_id)
        notify.emit(db, "need_human", f"需要你处理：{message or '扫码 / 验证'}",
                    f"任务「{task.name if task else run.plugin}」运行 #{run.id} 在等你，二维码 / 截图在运行详情页。",
                    f"/runs/{run.id}", dedupe_key=f"run:{run.id}:human")


def cancel_run(db: Session, run: Run):
    """取消：排队中直接删除队列项；运行中打标记，由心跳通知节点杀进程（参考 Crawlab Cancel）。"""
    if run.status == "queued":
        db.execute(delete(TaskQueue).where(TaskQueue.run_id == run.id))
        run.status = "cancelled"
        run.cancel_requested = True
        run.finished_at = utcnow()
    elif run.status in ("running", "waiting_human"):
        run.cancel_requested = True
        run.pause_reason = None                  # 用户手动停止：不转暂停
    elif run.status == "paused":                 # 暂停中的停掉：不再自动继续（断点保留，还能手动继续）
        run.status = "cancelled"
        _run_log(db, run, "已停止，不再自动继续；断点保留，可以在运行详情页点「继续」")
    db.commit()


# ---------------- 结果入库 ----------------
def save_items(db: Session, attempt: Attempt, items: list[dict], new_keys: Optional[list] = None) -> int:
    """入库并识别新增 / 修改（见 services/changes.py）；重复上传幂等。"""
    run = db.get(Run, attempt.run_id)
    return changes.save_items(db, run, attempt.id, items, new_keys)
