"""请求节流：给直接调平台接口的插件用（如知乎），降低风控风险。所有平台插件通用。

每次发请求前 await throttle.wait()，它负责：
1. 间隔：两次请求之间随机等 interval 秒；下限 MIN_INTERVAL，填得更小也按下限
2. 长歇：每连续请求 rest_every 次（随机）就歇 rest_seconds 秒，避免匀速请求像脚本
3. 每日上限：同一节点、同一个 key（一般是平台 = 一个登录账号）每天最多 daily_limit 次，
   多个运行共用一个计数（存在 Agent 数据目录，跨进程加锁），超了以 daily_limit 失败，不重试
4. 403 冷却：on_forbidden() 先歇 cooldown 秒并把间隔放慢一倍，返回 True 表示可以重试；
   一次运行最多冷却 max_cooldowns 次，之后返回 False，由插件判定签名失效 / 被风控
"""
import asyncio
import json
import random
import time
from typing import Optional

from filelock import FileLock  # 跨进程锁，Mac / Linux / Windows 通用（fcntl 在 Windows 上没有）

MIN_INTERVAL = 1.5


def _pair(v, default: tuple[float, float]) -> tuple[float, float]:
    try:
        a, b = (float(x) for x in list(v)[:2])
    except (TypeError, ValueError):
        return default
    return (min(a, b), max(a, b))


class Throttle:
    def __init__(self, ctx, key: str, interval=(2, 5), rest_every=(15, 25), rest_seconds=(20, 60),
                 daily_limit: int = 1000, cooldown=(60, 120), max_cooldowns: int = 2):
        self.ctx = ctx
        self.key = key
        lo, hi = _pair(interval, (2, 5))
        if lo < MIN_INTERVAL:
            ctx.log(f"请求间隔下限 {lo} 秒太短，按 {MIN_INTERVAL} 秒处理", "WARN")
            lo, hi = MIN_INTERVAL, max(hi, MIN_INTERVAL + 1)
        self.interval = (lo, hi)
        self.rest_every = tuple(int(x) for x in _pair(rest_every, (15, 25)))
        self.rest_seconds = _pair(rest_seconds, (20, 60))
        self.daily_limit = max(1, int(daily_limit or 1000))
        self.cooldown = _pair(cooldown, (60, 120))
        self.max_cooldowns = max_cooldowns
        self.slow = 1.0                 # 403 后放慢的倍数
        self.cooldowns = 0
        self.count = 0                  # 本次运行发出的请求数
        self.since_rest = 0
        self.next_rest = random.randint(*self.rest_every)
        self.last_at: Optional[float] = None
        self._file = ctx.data_dir / "throttle" / f"{key}.json"
        self._file.parent.mkdir(parents=True, exist_ok=True)

    # ---------------- 每日计数（跨进程） ----------------
    def _take_daily(self) -> int:
        """今日计数 +1 并返回新值；超过上限不加。"""
        today = time.strftime("%Y-%m-%d")
        with FileLock(str(self._file) + ".lock"), open(self._file, "a+", encoding="utf-8") as f:
            f.seek(0)
            try:
                d = json.loads(f.read() or "{}")
            except ValueError:
                d = {}
            n = int(d.get("count", 0)) if d.get("date") == today else 0
            if n >= self.daily_limit:
                return n + 1
            f.seek(0)
            f.truncate()
            f.write(json.dumps({"date": today, "count": n + 1}))
            return n + 1

    def today_count(self) -> int:
        try:
            d = json.loads(self._file.read_text(encoding="utf-8") or "{}")
            return int(d.get("count", 0)) if d.get("date") == time.strftime("%Y-%m-%d") else 0
        except (OSError, ValueError):
            return 0

    # ---------------- 发请求前调用 ----------------
    async def wait(self):
        if self.last_at is not None:
            if self.since_rest >= self.next_rest:
                secs = random.uniform(*self.rest_seconds)
                self.ctx.log(f"已连续请求 {self.since_rest} 次，休息 {secs:.0f} 秒")
                await asyncio.sleep(secs)
                self.since_rest = 0
                self.next_rest = random.randint(*self.rest_every)
            else:
                gap = random.uniform(*self.interval) * self.slow
                await asyncio.sleep(max(0.0, gap - (time.time() - self.last_at)))
        n = self._take_daily()
        if n > self.daily_limit:
            self.ctx.fail("daily_limit", f"{self.key} 今天已经请求 {self.daily_limit} 次，达到每日上限，明天再跑"
                                         "（在「账号」页可以改这个账号的每日上限）")
        self.count += 1
        self.since_rest += 1
        self.last_at = time.time()

    # ---------------- 遇到 403 ----------------
    async def on_forbidden(self, reason: str = "", url: str = "") -> bool:
        """返回 True：已冷却，可以重试；False：冷却次数用完，应当停止。reason / url 记进告警，方便排查。"""
        if self.cooldowns >= self.max_cooldowns:
            self.ctx.alert("forbidden", f"接口连续被拦截，冷却 {self.max_cooldowns} 次后仍然被拦截", "error",
                           key=self.key, url=url, reason=reason, today=self.today_count())
            return False
        self.cooldowns += 1
        self.slow = min(self.slow * 2, 4.0)
        secs = random.uniform(*self.cooldown)
        self.ctx.alert("forbidden", f"接口被拦截（403 / 空响应），先冷却 {secs:.0f} 秒，之后请求间隔放慢到 {self.slow:g} 倍"
                       f"（本次运行第 {self.cooldowns}/{self.max_cooldowns} 次冷却）",
                       key=self.key, url=url, reason=reason, today=self.today_count(), count=self.count)
        await asyncio.sleep(secs)
        self.last_at = time.time()
        return True

    def summary(self) -> str:
        return f"本次请求 {self.count} 次，今天累计 {self.today_count()}/{self.daily_limit} 次"
