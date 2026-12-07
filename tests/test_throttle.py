"""节流器测试：间隔下限、定期长歇、每日上限（多个运行共用）、403 冷却与重试。不真的睡眠。

运行：.venv/bin/python tests/test_throttle.py
"""
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.sdk import throttle as T  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402

slept: list[float] = []


async def fake_sleep(s):
    slept.append(s)

T.asyncio.sleep = fake_sleep          # 不真的等


class Ctx:
    def __init__(self, d):
        self.data_dir = Path(d)
        self.logs = []
        self.alerts = []

    def log(self, m, level="INFO"):
        self.logs.append((level, m))

    def fail(self, t, m):
        raise PluginError(t, m)

    def alert(self, category, message, level="warning", **detail):
        self.alerts.append((category, level, detail))
        self.log(message, "WARN")


def run(c):
    return asyncio.run(c)


def test_all():
    d = tempfile.mkdtemp()
    ctx = Ctx(d)
    # 1. 间隔下限
    th = T.Throttle(ctx, "x", interval=[0, 0], rest_every=[3, 3], rest_seconds=[30, 30], daily_limit=100)
    assert th.interval[0] == T.MIN_INTERVAL and any("太短" in m for _, m in ctx.logs)

    # 2. 第一次不等；之后每次间隔 ≥ 下限；每 3 次长歇 30 秒
    async def go(n):
        for _ in range(n):
            await th.wait()
    slept.clear()
    run(go(7))
    rests = [s for s in slept if s == 30]
    gaps = [s for s in slept if s != 30]
    assert len(rests) == 2, slept            # 第 4、7 次之前各歇一次
    assert all(g <= 2.5 + 0.01 for g in gaps) and len(gaps) == 4, slept
    assert th.count == 7 and th.today_count() == 7

    # 3. 每日上限：另一个运行（新实例、同一个 key）共用计数
    th2 = T.Throttle(ctx, "x", interval=[2, 3], daily_limit=9)
    run(th2.wait()); run(th2.wait())          # 第 8、9 次
    try:
        run(th2.wait())
        raise AssertionError("应当达到每日上限")
    except PluginError as e:
        assert e.error_type == "daily_limit", e
    assert th2.today_count() == 9

    # 4. 403 冷却：两次可以重试，第三次不行；间隔放慢
    th3 = T.Throttle(ctx, "y", interval=[2, 3], cooldown=[60, 60], max_cooldowns=2)
    assert run(th3.on_forbidden()) and th3.slow == 2
    assert run(th3.on_forbidden()) and th3.slow == 4
    assert run(th3.on_forbidden()) is False
    # 每次被拦截都记告警：前两次是冷却（警告），第三次放弃（错误），带上接口地址
    assert [(c, lv) for c, lv, _ in th3.ctx.alerts[-3:]] == [("forbidden", "warning"), ("forbidden", "warning"), ("forbidden", "error")]

    # 5. 知乎客户端：403 → 冷却 → 重新签名重试 → 成功
    from agent.plugins.zhihu_search.client import ForbiddenError, ZhiHuClient
    th4 = T.Throttle(ctx, "z", interval=[2, 3], cooldown=[60, 60])
    cli = ZhiHuClient(headers={"cookie": "d_c0=1"}, cookie_dict={"d_c0": "1"}, throttle=th4)
    cli._pre_headers = lambda uri: {"cookie": "d_c0=1"}
    calls = []

    async def fake_request(method, url, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise ForbiddenError("403")
        return {"ok": True}
    cli.request = fake_request
    assert run(cli.get("/api/v4/me")) == {"ok": True}
    assert len(calls) == 2 and th4.cooldowns == 1 and th4.count == 2
    print("全部通过")


if __name__ == "__main__":
    test_all()
