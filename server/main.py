"""控制中心入口：python -m server.main （单进程运行，不要开多个 worker）。

管理界面是 React + Ant Design 单页应用（源码 web/，构建产物 server/web/dist），由本服务直接托管。
"""
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from server.api import admin, agent
from server.config import BASE_DIR, settings
from server.db import init_db
from server.services import scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
DIST = BASE_DIR / "server" / "web" / "dist"

if settings.admin_password == "admin" or settings.secret_key == "change-me":
    logging.getLogger("crawlhub").warning(
        "正在使用默认的管理员密码或 Session 密钥，请在 .env 里设置 CRAWLHUB_ADMIN_PASSWORD 和 CRAWLHUB_SECRET_KEY")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    from server import stores
    from server.db import SessionLocal
    with SessionLocal() as db:                    # 媒体平台专用表为空时，从通用表导入已有数据
        done = {k: v for k, v in stores.backfill_all(db).items() if v}
        if done:
            logging.getLogger("crawlhub").info("平台专用表已从通用表导入：%s", done)
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="CrawlHub 控制中心", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, max_age=7 * 24 * 3600)
app.include_router(agent.router)
app.include_router(admin.auth_router)
app.include_router(admin.router)
app.include_router(admin.files_router)
app.include_router(admin.ws_router)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


# ---------------- 前端单页应用 ----------------
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    """除 API 外的路径都返回 index.html，由前端路由处理。"""
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    index = DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    return HTMLResponse("<p>前端尚未构建：cd web && npm install && npm run build</p>", 503)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9300)
    a = p.parse_args()
    uvicorn.run(app, host=a.host, port=a.port)
