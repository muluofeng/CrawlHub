"""列表筛选测试（不联网）：运行记录按插件 / 创建时间，采集结果和平台专用表按入库时间。

运行：.venv/bin/python tests/test_filters.py
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_bili_weibo  # noqa: E402,F401  （借它设置好的临时数据库）

from fastapi.testclient import TestClient  # noqa: E402

from server import stores  # noqa: E402
from server.api.admin import parse_time  # noqa: E402
from server.config import settings  # noqa: E402
from server.db import SessionLocal, init_db  # noqa: E402
from server.main import app  # noqa: E402
from server.models import ResultItem, Run, Task  # noqa: E402

init_db()
cli = TestClient(app)
H = {"X-Admin-Token": settings.admin_password}
T0 = datetime(2026, 3, 1, 4, 0, 0)          # UTC，等于北京时间 3 月 1 日 12:00
iso = lambda d: d.replace(tzinfo=timezone.utc).isoformat()


def test_parse_time():
    assert parse_time("2026-03-01T04:00:00Z") == T0
    assert parse_time("2026-03-01T12:00:00+08:00") == T0
    assert parse_time("2026-03-01 12:00:00") == T0                  # 不带时区：按控制中心时区（上海）
    assert parse_time(None) is None and parse_time("") is None
    assert cli.get("/api/v1/runs?start=乱写", headers=H).status_code == 400


def test_runs_filter():
    db = SessionLocal()
    t = Task(name="筛选测试", plugin="bili_search", params={})
    db.add(t)
    db.flush()
    for i, plug in enumerate(["bili_search", "weibo_search", "bili_search"]):
        db.add(Run(task_id=t.id, plugin=plug, params={}, status="success", created_at=T0 + timedelta(days=i)))
    db.commit()
    get = lambda **p: cli.get("/api/v1/runs", headers=H, params={"task_id": t.id, **p}).json()
    assert get()["total"] == 3
    assert get(plugin="bili_search")["total"] == 2
    assert get(start=iso(T0 + timedelta(hours=1)))["total"] == 2
    assert get(start=iso(T0), end=iso(T0 + timedelta(days=1)))["total"] == 2     # 两端都算
    assert get(plugin="bili_search", end=iso(T0 + timedelta(hours=1)))["total"] == 1
    db.close()


def test_results_filter():
    db = SessionLocal()
    for i in range(3):
        db.add(ResultItem(platform="echo_f", item_type="content", item_key=f"k{i}", data={"title": str(i)},
                          first_run_id=1, last_run_id=1, last_attempt_id=1,
                          first_seen=T0 + timedelta(days=i), last_seen=T0 + timedelta(days=5)))
    db.commit()
    for path in ("/api/v1/results", "/api/v1/results/tree"):
        get = lambda **p: cli.get(path, headers=H, params={"platform": "echo_f", **p}).json()["total"]
        assert get() == 3
        assert get(start=iso(T0 + timedelta(days=1))) == 2
        assert get(end=iso(T0 + timedelta(hours=12))) == 1
    body = cli.get("/api/v1/results/export", headers=H,
                   params={"platform": "echo_f", "start": iso(T0 + timedelta(days=2))}).text
    assert body.count("echo_f") == 1

    st = next(iter(stores.STORES.values()))
    M = st.content_model
    ms = lambda d: int(d.replace(tzinfo=timezone.utc).timestamp() * 1000)
    for i in range(3):
        db.add(M(**{st.content_key: f"flt{i}"}, add_ts=ms(T0 + timedelta(days=i)), first_run_id=1, last_run_id=1))
    db.commit()
    get = lambda **p: cli.get(f"/api/v1/platforms/{st.name}/contents", headers=H, params=p).json()["total"]
    base = get()
    assert get(start=iso(T0 + timedelta(days=1)), end=iso(T0 + timedelta(days=1, hours=1))) == 1
    assert get(start=iso(T0)) >= 3 and get(end=iso(T0 - timedelta(seconds=1))) == base - 3
    csv = cli.get(f"/api/v1/platforms/{st.name}/export", headers=H,
                  params={"table": "content", "start": iso(T0 + timedelta(days=2))}).text
    assert "flt2" in csv and "flt1" not in csv
    db.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
