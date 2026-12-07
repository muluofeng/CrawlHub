"""后台调度：Cron 定时触发、租约回收、过期日志清理。

Cron 的做法参考 Crawlab schedule 服务：每个启用的定时任务注册一个条目，触发即入队；
这里额外加「上一次运行未结束则跳过」，避免同一任务重叠运行。
注意：控制中心只能以单进程运行（uvicorn 不要开多 worker），否则定时任务会重复触发。
"""
import logging
import shutil
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import delete, select

from server.config import settings
from server.db import session_scope, utcnow
from server.models import Artifact, RunLog, Task
from server.services import accounts, dispatch, notify

log = logging.getLogger("crawlhub.scheduler")
scheduler = BackgroundScheduler(timezone=settings.timezone)


def _job_id(task_id: int) -> str:
    return f"task-{task_id}"


_DOW = ["sun", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _dow_part(part: str) -> str:
    """标准 crontab 的星期（0 / 7 = 周日，1 = 周一）转成 APScheduler 认的英文缩写。
    APScheduler 3 的 from_crontab 直接把数字当成「0 = 周一」，不转的话 1-5 会变成周二到周六。"""
    step = ""
    if "/" in part:
        part, step = part.split("/", 1)
        step = "/" + step
    if part in ("*", "?") or not any(ch.isdigit() for ch in part):
        return part + step
    if "-" in part:
        a, b = part.split("-", 1)
        a_, b_ = int(a), int(b)
        if b_ == 7 and a_ > 0:                       # 如 5-7：周五到周日，拆成 fri-sat,sun
            return f"{_DOW[a_]}-sat{step},sun" if a_ <= 6 else "sun"
        return f"{_DOW[a_]}-{_DOW[b_]}{step}"
    return _DOW[int(part)] + step


def make_trigger(expr: str) -> CronTrigger:
    """按标准 crontab 语义（分 时 日 月 周，周日 = 0 或 7）生成触发器。"""
    fields = (expr or "").split()
    if len(fields) == 5:
        try:
            fields[4] = ",".join(_dow_part(p) for p in fields[4].split(","))
        except (ValueError, IndexError):
            raise ValueError(f"星期写得不对：{fields[4]}")
    return CronTrigger.from_crontab(" ".join(fields), timezone=settings.timezone)


def validate_cron(expr: str) -> None:
    make_trigger(expr)


def run_cron_task(task_id: int):
    with session_scope() as db:
        task = db.get(Task, task_id)
        if task is None or not task.enabled or not task.cron:
            return
        if dispatch.has_active_run(db, task.id):
            log.info("任务 %s 上一次运行未结束，跳过本次定时触发", task.id)
            return
        try:
            dispatch.trigger_task(db, task, trigger="cron")
        except dispatch.DispatchError as e:
            log.warning("任务 %s 定时触发失败：%s", task.id, e)


def sync_task(task: Task):
    """任务新增/修改/删除后同步定时条目。"""
    jid = _job_id(task.id)
    if scheduler.get_job(jid):
        scheduler.remove_job(jid)
    if task.enabled and task.cron:
        scheduler.add_job(run_cron_task, make_trigger(task.cron),
                          id=jid, args=[task.id], max_instances=1, coalesce=True, misfire_grace_time=60)


def remove_task(task_id: int):
    jid = _job_id(task_id)
    if scheduler.get_job(jid):
        scheduler.remove_job(jid)


def reap():
    try:
        with session_scope() as db:
            n = dispatch.expire_leases(db)
            if n:
                log.warning("回收过期执行尝试 %d 个", n)
    except Exception:
        log.exception("回收租约失败")


def guard_tick():
    """采集保护：熔断到期恢复、采集时段开始 / 结束（见 services/guard.py）。"""
    from server.services import guard
    try:
        with session_scope() as db:
            r = guard.tick(db)
            if r["resumed"] or r["paused"]:
                log.info("采集保护：继续 %s，停下 %s", r["resumed"], r["paused"])
        with session_scope() as db:
            from server.services import accounts
            ids = accounts.end_cooldowns(db)
            if ids:
                log.info("平台限频冷却结束，自动继续：%s", ids)
    except Exception:
        log.exception("采集保护巡视失败")


def cleanup():
    """删除保留期之前的日志、附件和告警记录（结果表保留）。保留天数在「系统设置」页改。"""
    from server.services import alerts
    with session_scope() as db:
        days = int(notify.get_setting(db, "log_retention_days") or settings.log_retention_days)
        n = alerts.cleanup(db, int(notify.get_setting(db, "alert_retention_days") or alerts.DEFAULT_RETENTION_DAYS))
        if n:
            log.info("清理告警记录 %s 条", n)
        from server.services import fetch_marks
        fetch_marks.cleanup(db)
    cutoff = utcnow() - timedelta(days=days)
    with session_scope() as db:
        db.execute(delete(RunLog).where(RunLog.ts < cutoff))
        old = db.scalars(select(Artifact).where(Artifact.created_at < cutoff)).all()
        for a in old:
            (settings.data_dir / a.path).unlink(missing_ok=True)
            db.delete(a)
    # 清理空的附件目录
    for d in (settings.data_dir / "artifacts").glob("*"):
        if d.is_dir() and not any(d.iterdir()):
            shutil.rmtree(d, ignore_errors=True)


def start():
    with session_scope() as db:
        for task in db.scalars(select(Task).where(Task.enabled.is_(True), Task.cron.is_not(None))):
            try:
                sync_task(task)
            except ValueError:
                log.error("任务 %s 的 Cron 表达式无效：%s", task.id, task.cron)
    scheduler.add_job(reap, "interval", seconds=settings.reaper_interval, id="reaper", max_instances=1)
    scheduler.add_job(cleanup, "cron", hour=3, minute=30, id="cleanup", max_instances=1)
    scheduler.add_job(resume_after_reset, "cron", hour=0, minute=1, id="quota-reset", max_instances=1)
    scheduler.add_job(guard_tick, "interval", seconds=60, id="guard", max_instances=1, coalesce=True)
    with session_scope() as db:
        hours = float(notify.get_setting(db, "patrol_hours") or 6)
    reschedule_patrol(hours)
    scheduler.start()


def resume_after_reset():
    """每天 0 点后额度清零：因为额度用完而暂停的运行自动从断点继续。"""
    with session_scope() as db:
        ids = dispatch.resume_paused(db, None, "新的一天，额度恢复")
        if ids:
            log.info("额度恢复，自动继续暂停的运行：%s", ids)


def account_patrol():
    """账号巡检：补齐账号记录，给每个启用的账号排一次「检查登录」。"""
    try:
        with session_scope() as db:
            accounts.discover(db)
            n = accounts.patrol(db)
            if n:
                log.info("账号巡检：排了 %d 个检查", n)
    except Exception:
        log.exception("账号巡检失败")


def reschedule_patrol(hours: float):
    """巡检间隔（小时），0 表示关闭巡检。"""
    if scheduler.get_job("account-patrol"):
        scheduler.remove_job("account-patrol")
    if hours and hours > 0:
        scheduler.add_job(account_patrol, "interval", hours=hours, id="account-patrol", max_instances=1,
                          coalesce=True, jitter=300)


def shutdown():
    if scheduler.running:
        scheduler.shutdown(wait=False)
