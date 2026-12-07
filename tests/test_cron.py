"""定时：按标准 crontab 语义解析星期（周日 = 0 或 7，1 = 周一）。APScheduler 3 自带的 from_crontab 把 0 当周一，要转换。

运行：.venv/bin/python tests/test_cron.py
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.services.scheduler import make_trigger  # noqa: E402


def weekdays(expr, n=7):
    t = make_trigger(expr)
    prev, out = None, set()
    start = datetime(2026, 11, 9, 0, 0, tzinfo=t.timezone)       # 周一
    for _ in range(n):
        prev = t.get_next_fire_time(prev, prev or start)
        out.add(prev.strftime("%a"))
    return out


def test_all():
    assert weekdays("0 9 * * 1-5") == {"Mon", "Tue", "Wed", "Thu", "Fri"}
    assert weekdays("0 9 * * 1,3,5") == {"Mon", "Wed", "Fri"}
    assert weekdays("0 9 * * 0") == weekdays("0 9 * * 7") == {"Sun"}
    assert weekdays("0 9 * * 6-7") == weekdays("0 9 * * 0,6") == {"Sat", "Sun"}
    assert weekdays("0 9 * * *") == {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
    assert weekdays("0 9 * * mon") == {"Mon"}
    for bad in ("0 9 * * 8", "乱写"):
        try:
            make_trigger(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    print("全部通过")


if __name__ == "__main__":
    test_all()
