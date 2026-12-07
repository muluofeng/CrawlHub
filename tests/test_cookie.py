"""导入 Cookie 测试：两种粘贴格式的解析；接口排运行、Cookie 只在领取时下发一次（不进运行参数）；插件按「cookie」动作写入后检查。

运行：.venv/bin/python tests/test_cookie.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["CRAWLHUB_DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
os.environ["CRAWLHUB_DATA_DIR"] = _tmp
os.environ["CRAWLHUB_ADMIN_PASSWORD"] = "pw"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from agent.sdk.account import not_logged_in  # noqa: E402
from agent.sdk.browser import import_cookies, parse_cookie_text  # noqa: E402
from agent.sdk.context import PluginError  # noqa: E402
from server.auth import hash_token  # noqa: E402
from server.db import SessionLocal, init_db, utcnow  # noqa: E402
from server.models import Account, Node, Run  # noqa: E402
from server.services import accounts, notify  # noqa: E402

notify._pool.submit = lambda fn, *a: None


def test_all():
    # 1. 解析：请求头格式（带 Cookie: 前缀、值里有 =）、导出插件的 JSON
    cs = parse_cookie_text("Cookie: sessionid=abc; ttwid=1%7Cx=y ; bad", ".douyin.com")
    assert [(c["name"], c["value"], c["domain"]) for c in cs] == [("sessionid", "abc", ".douyin.com"), ("ttwid", "1%7Cx=y", ".douyin.com")]
    js = parse_cookie_text('[{"name":"a1","value":"v","domain":".xiaohongshu.com","path":"/","expirationDate":1999999999,'
                           '"httpOnly":true,"secure":true},{"value":"no-name"}]', ".xiaohongshu.com")
    assert js == [{"name": "a1", "value": "v", "domain": ".xiaohongshu.com", "path": "/", "expires": 1999999999.0,
                   "httpOnly": True, "secure": True}]

    class Ctx:
        params, output, logs = {"_action": "cookie"}, None, []

        def log(self, m, level="INFO"):
            self.logs.append(m)

        def set_output(self, o):
            self.output = o

        def fail(self, t, m):
            raise PluginError(t, m)

    class BCtx:
        added = []

        async def add_cookies(self, cookies):
            BCtx.added += cookies
    assert asyncio.run(import_cookies(Ctx(), BCtx(), "a=1; b=2", ".zhihu.com")) == 2 and len(BCtx.added) == 2
    try:
        asyncio.run(import_cookies(Ctx(), BCtx(), "乱写的", ".zhihu.com"))
        raise AssertionError
    except PluginError:
        pass
    # 导入后还是没登录：报 need_login，说明原因
    c = Ctx()
    try:
        not_logged_in(c, "douyin", c.params, None, "抖音")
        raise AssertionError
    except PluginError as e:
        assert e.error_type == "need_login" and "Cookie" in str(e) and c.output["account"]["logged_in"] is False

    # 2. 接口：排一次 cookie 动作；Cookie 不在运行参数里，领取时下发一次后清空
    init_db()
    db = SessionLocal()
    meta = {"name": "douyin_search", "slot": "browser", "account_platform": "douyin"}
    node = Node(name="mac", token_hash=hash_token("nodetoken"), enabled=True, status="online", last_heartbeat=utcnow(),
                capabilities=[], plugins={"douyin_search": meta}, slots={"browser": 3})
    db.add(node)
    db.commit()
    acc = accounts.add_account(db, node, "douyin")
    db.commit()
    from server.main import app
    c = TestClient(app)
    admin, agent = {"X-Admin-Token": "pw"}, {"Authorization": "Bearer nodetoken"}
    assert c.post(f"/api/v1/accounts/{acc.id}/cookie", headers=admin, json={"cookie": "随便"}).status_code == 400
    r = c.post(f"/api/v1/accounts/{acc.id}/cookie", headers=admin, json={"cookie": "sessionid=SECRET; a=b"})
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    db.expire_all()
    run = db.get(Run, run_id)
    assert run.kind == "account" and run.params["_action"] == "cookie" and "SECRET" not in str(run.params)
    assert c.post(f"/api/v1/accounts/{acc.id}/cookie", headers=admin, json={"cookie": "a=b"}).status_code == 400  # 已在排队
    att = c.post("/api/agent/v1/claim", headers=agent, json={"free_slots": {"browser": 3}}).json()["attempt"]
    assert att["params"]["_cookie"] == "sessionid=SECRET; a=b" and att["params"]["_profile"] == acc.profile
    db.expire_all()
    assert db.get(Account, acc.id).cookie_import is None and "SECRET" not in str(db.get(Run, run_id).params)
    print("全部通过")


if __name__ == "__main__":
    test_all()
