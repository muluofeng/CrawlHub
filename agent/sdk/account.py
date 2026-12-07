"""账号状态上报：媒体插件在登录检查后调用，控制中心据此更新「账号」页、在失效 / 恢复时发通知。

另外约定两个内置参数（由控制中心传入，用户不用填）：
- _action：check 只检查登录态（未登录也不弹扫码）/ login 只扫码登录 / cookie 导入 Cookie 后检查；都不采集
- _trigger：cron 表示定时触发——没人值守，未登录时直接失败，不等 5 分钟扫码
"""
from typing import Optional


def report(ctx, platform: str, logged_in: bool, user_name: Optional[str] = None, user_url: Optional[str] = None,
           status: Optional[str] = None, message: Optional[str] = None, throttle=None):
    info = {"platform": platform, "profile": getattr(ctx, "params", {}).get("_profile") or platform,
            "logged_in": bool(logged_in), "user_name": user_name, "user_url": user_url,
            "status": status or ("active" if logged_in else "expired"), "message": message}
    if throttle is not None:
        info["today_requests"] = throttle.today_count()
        info["daily_limit"] = throttle.daily_limit
        ctx.account_throttle = throttle       # 运行结束时再取一次今日请求数（这里是登录检查时，采集还没开始）
    ctx.set_output({**(ctx.output or {}), "account": info})


def unattended(params: dict) -> bool:
    return params.get("_trigger") == "cron"


def not_logged_in(ctx, platform: str, params: dict, throttle=None, title: str = "") -> bool:
    """未登录时的统一处理：检查动作 → 上报后结束（返回 True，插件直接 return）；
    定时触发 → 上报后失败，不等扫码；其余（手动运行 / 扫码登录动作）→ 返回 False，插件继续走扫码。"""
    action = params.get("_action")
    if action == "cookie":
        report(ctx, platform, False, message="导入的 Cookie 没有登录态（无效或已过期）", throttle=throttle)
        ctx.fail("need_login", f"导入的{title} Cookie 没有登录态：可能已过期，或者复制时漏了（要在已登录的页面里复制完整 Cookie）")
    if action == "check":
        report(ctx, platform, False, message="未登录或登录已失效", throttle=throttle)
        ctx.log(f"{title}未登录或登录已失效")
        return True
    if unattended(params):
        report(ctx, platform, False, message="定时任务运行时发现登录已失效", throttle=throttle)
        ctx.fail("need_login", f"{title}登录已失效：定时任务没人值守，不等待扫码。请到「账号」页点「扫码登录」")
    return False
