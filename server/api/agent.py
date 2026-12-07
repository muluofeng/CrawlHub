"""Agent 接口 /api/agent/v1：注册、心跳、领取、日志/结果/附件上传、等待人工、结束。

所有与执行尝试相关的上传都先校验租约（get_valid_attempt），过期或已结束的尝试一律 409，
保证失效的旧进程不能污染结果。
"""
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.auth import require_node
from server.config import settings
from server.db import get_db, utcnow
from server.models import Artifact, Attempt, Node, PluginDeploy, PluginPackage, Run, RunLog
from server.schemas import (ClaimedAttempt, ClaimReq, DeployStatusReq, FinishReq, HeartbeatReq, HeartbeatResp,
                            HumanReq, ItemsReq, LogsReq, RegisterReq)
from server.services import alerts, dispatch, fetch_marks, plugins

router = APIRouter(prefix="/api/agent/v1", tags=["agent"])


def _attempt_or_409(db: Session, attempt_id: int, node: Node) -> Attempt:
    a = dispatch.get_valid_attempt(db, attempt_id, node)
    if a is None:
        raise HTTPException(409, "执行尝试已失效（租约过期、已结束或不属于本节点）")
    return a


@router.post("/register")
def register(req: RegisterReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    node.hostname = req.hostname[:128]
    node.os = req.os[:32]
    node.capabilities = req.capabilities
    node.plugins = req.plugins
    node.slots = req.slots
    node.apps = req.apps
    node.status = "online"
    node.last_heartbeat = utcnow()
    db.commit()
    return {"node_id": node.id, "name": node.name, "lease_seconds": settings.lease_seconds}


@router.post("/heartbeat", response_model=HeartbeatResp)
def heartbeat(req: HeartbeatReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    if req.capabilities is not None:
        node.capabilities = req.capabilities
    if req.apps is not None:
        node.apps = req.apps
    if req.plugins is not None:
        node.plugins = req.plugins
    res = dispatch.heartbeat(db, node, req.running)
    return {**res, "plugin_updates": plugins.pending_for_node(db, node)}


# ---------------- 插件下发 ----------------
def _deploy_of(db: Session, deploy_id: int, node: Node) -> PluginDeploy:
    d = db.get(PluginDeploy, deploy_id)
    if d is None or d.node_id != node.id:
        raise HTTPException(404, "部署单不存在或不属于本节点")
    return d


@router.get("/plugin-deploys/{deploy_id}/package")
def deploy_package(deploy_id: int, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    d = _deploy_of(db, deploy_id, node)
    if d.status not in plugins.ACTIVE_DEPLOY:
        raise HTTPException(409, "部署单已结束")
    pkg = db.get(PluginPackage, d.package_id) or None
    path = settings.data_dir / pkg.path if pkg else None
    if path is None or not path.exists():
        raise HTTPException(404, "插件包文件不存在")
    return FileResponse(path, media_type="application/zip", filename=f"{d.name}-{d.version}.zip")


@router.post("/plugin-deploys/{deploy_id}/status")
def deploy_status(deploy_id: int, req: DeployStatusReq, node: Node = Depends(require_node),
                  db: Session = Depends(get_db)):
    d = _deploy_of(db, deploy_id, node)
    plugins.report(db, node, d, req.status, req.message, req.meta, req.prev_version)
    return {"ok": True, "status": d.status}


@router.post("/claim")
def claim(req: ClaimReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    node.last_heartbeat = utcnow()
    node.status = "online"
    res = dispatch.claim(db, node, req.free_slots)
    if res is None:
        return {"attempt": None}
    attempt, run = res
    extra = {}
    if attempt.profile:                          # 媒体平台：把这个账号的每日上限下发给插件的节流器
        from server.models import Account
        from server.services import accounts
        a = db.scalar(select(Account).where(Account.node_id == node.id, Account.profile == attempt.profile))
        if a is not None:
            extra["_daily_limit"] = accounts.effective_limit(db, a)
            if a.proxy:                     # 只随领取下发，不存进运行参数快照（带账号密码）
                extra["_proxy"] = a.proxy
            if (run.params or {}).get("_action") == "cookie":
                extra["_cookie"] = a.cookie_import or ""   # 导入的 Cookie 只下发这一次，随即从库里清掉
                a.cookie_import = None
                db.commit()
    return {"attempt": ClaimedAttempt(id=attempt.id, run_id=run.id, attempt_no=attempt.attempt_no,
                                      plugin=run.plugin,
                                      params={**(run.params or {}), "_trigger": run.trigger,
                                              **({"_profile": attempt.profile} if attempt.profile else {}), **extra,
                                              **({"_checkpoint": run.checkpoint} if run.checkpoint else {})},
                                      slot=attempt.slot)}


@router.get("/attempts/{attempt_id}")
def attempt_state(attempt_id: int, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """插件可轮询：是否仍有效、是否被要求取消。"""
    a = dispatch.get_valid_attempt(db, attempt_id, node)
    if a is None:
        return {"valid": False, "cancel": True}
    run = db.get(Run, a.run_id)
    return {"valid": True, "cancel": bool(run and run.cancel_requested)}


@router.post("/attempts/{attempt_id}/logs")
def upload_logs(attempt_id: int, req: LogsReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    # 日志无害，允许已正常结束的尝试补传最后几行；只拒收已过期（被回收）的尝试
    a = db.get(Attempt, attempt_id)
    if a is None or a.node_id != node.id or a.status == "expired" or \
            (a.status == "running" and a.lease_expires_at <= utcnow()):
        raise HTTPException(409, "执行尝试已失效")
    now = utcnow()
    for line in req.lines:
        db.add(RunLog(attempt_id=a.id, run_id=a.run_id, ts=now, level=line.level[:8].upper(), message=line.message))
    db.commit()
    return {"ok": True}


class AlertReq(BaseModel):
    category: str = "error"
    level: str = "warning"
    message: str
    detail: Optional[dict] = None


@router.post("/attempts/{attempt_id}/alerts")
def upload_alert(attempt_id: int, req: AlertReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """插件 ctx.alert() 上报告警（被拦截、验证码、接口异常……）。和日志一样，只拒收已过期的尝试。"""
    a = db.get(Attempt, attempt_id)
    if a is None or a.node_id != node.id or a.status == "expired":
        raise HTTPException(409, "执行尝试已失效")
    detail = req.detail
    if detail and len(str(detail)) > 8000:
        detail = {"truncated": str(detail)[:8000]}
    alerts.record(db, req.category, req.message, req.level, attempt=a, detail=detail)
    db.commit()
    return {"ok": True}


class FetchQueryReq(BaseModel):
    platform: str
    keys: list[str]
    days: int = 3


class FetchMarkReq(BaseModel):
    platform: str
    keys: list[str]
    saved: bool = False
    comments: bool = False


@router.post("/attempts/{attempt_id}/fetch-marks/query")
def query_fetch_marks(attempt_id: int, req: FetchQueryReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """这些内容最近 days 天有没有被采过（任何任务）。插件据此跳过详情 / 评论。"""
    _attempt_or_409(db, attempt_id, node)
    return {"items": fetch_marks.recent(db, req.platform, req.keys[:500], req.days)}


@router.post("/attempts/{attempt_id}/fetch-marks")
def save_fetch_marks(attempt_id: int, req: FetchMarkReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    _attempt_or_409(db, attempt_id, node)
    fetch_marks.mark(db, req.platform, req.keys[:500], saved=req.saved, comments=req.comments)
    db.commit()
    return {"ok": True}


@router.post("/attempts/{attempt_id}/items")
def upload_items(attempt_id: int, req: ItemsReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    a = _attempt_or_409(db, attempt_id, node)
    new: list = []
    n = dispatch.save_items(db, a, [i.model_dump() for i in req.items], new)
    return {"saved": n, "new": new}           # new：这一轮之前没采到过的 item_key


@router.post("/attempts/{attempt_id}/artifacts")
async def upload_artifact(attempt_id: int, kind: str = Form("file"), file: UploadFile = File(...),
                          node: Node = Depends(require_node), db: Session = Depends(get_db)):
    a = _attempt_or_409(db, attempt_id, node)
    safe = re.sub(r"[^\w.\-]", "_", file.filename or "file")[-80:]
    rel = f"artifacts/{a.run_id}/{uuid.uuid4().hex[:8]}_{safe}"
    path = settings.data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(await file.read())
    art = Artifact(attempt_id=a.id, run_id=a.run_id, kind=kind[:16], filename=safe, path=rel)
    db.add(art)
    db.commit()
    return {"id": art.id, "url": f"/artifacts/{art.id}"}


# ---------------- 媒体文件：插件下载封面 / 图片 / 视频后上传，存到 data/media/<平台>/<内容ID>/ ----------------
# 内容ID 可以用 / 分多级，如微信公众号 <biz>/<mid>_<idx>（同一个公众号的文章放一起，头像放在 <biz>/ 下只存一份）
MEDIA_MAX_MB = 500


def _media_safe(v: str) -> str:
    v = re.sub(r"[^\w.\-]", "_", v)[:120] or "_"
    return "_" if set(v) == {"."} else v            # . / .. 不能当目录名（防止跳出媒体目录）


def _media_dir(db: Session, platform: str, item_key: str):
    from server.services import media
    base = media.root(db)
    parts = [_media_safe(p) for p in str(item_key).split("/") if p.strip()][:4] or ["_"]
    return base, base.joinpath(_media_safe(platform), *parts)


@router.get("/attempts/{attempt_id}/media")
def list_media(attempt_id: int, platform: str, item_key: str, node: Node = Depends(require_node),
               db: Session = Depends(get_db)):
    """这条内容已经存下来的文件（按不带扩展名的文件名），插件据此跳过重复下载。"""
    _attempt_or_409(db, attempt_id, node)
    from server.services import media
    files: dict = {}
    for base in reversed(media.roots(db)):         # 当前目录里的优先；改过目录前存的也算「已有」，不重复下载
        _, d = _media_dir(db, platform, item_key)
        d = base / d.relative_to(media.root(db))
        for p in (d.iterdir() if d.exists() else []):
            if p.is_file():
                files[p.stem] = "/media/" + p.relative_to(base).as_posix()
    return {"files": files}


@router.post("/attempts/{attempt_id}/media")
async def upload_media(attempt_id: int, platform: str = Form(...), item_key: str = Form(...), name: str = Form(...),
                       file: UploadFile = File(...), node: Node = Depends(require_node), db: Session = Depends(get_db)):
    _attempt_or_409(db, attempt_id, node)
    base, d = _media_dir(db, platform, item_key)
    d.mkdir(parents=True, exist_ok=True)
    fname = re.sub(r"[^\w.\-]", "_", name)[:80] or "file"
    path = d / fname
    size = 0
    with open(path, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MEDIA_MAX_MB << 20:
                f.close()
                path.unlink(missing_ok=True)
                raise HTTPException(413, f"文件超过 {MEDIA_MAX_MB}MB")
            f.write(chunk)
    return {"url": "/media/" + path.relative_to(base).as_posix(), "size": size}


@router.put("/attempts/{attempt_id}/checkpoint")
def save_checkpoint(attempt_id: int, body: dict, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """插件保存断点进度（整份覆盖）。重试、换号时作为 _checkpoint 传给下一次尝试。"""
    a = _attempt_or_409(db, attempt_id, node)
    run = db.get(Run, a.run_id)
    run.checkpoint = body
    db.commit()
    return {"ok": True}


# ---------------- 远程人工验证：节点传画面、取操作 ----------------
@router.post("/attempts/{attempt_id}/live/frame")
async def live_frame(attempt_id: int, w: int = Form(...), h: int = Form(...), url: str = Form(""), reason: str = Form(""),
                     file: UploadFile = File(...), node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """上传当前画面（JPEG），顺便取走页面上提交的操作。"""
    from server.services import live
    a = _attempt_or_409(db, attempt_id, node)
    data = await file.read()
    if len(data) > 3 << 20:
        raise HTTPException(413, "画面太大")
    live.put_frame(a.id, data, w, h, url, reason)
    return {"events": live.take_events(a.id)}


@router.websocket("/attempts/{attempt_id}/live/ws")
async def live_ws_node(ws: WebSocket, attempt_id: int):
    """节点端 WebSocket：节点推画面（二进制 JPEG）和心跳 / 页面信息（文本 JSON），控制中心把页面提交的操作马上推给节点。"""
    import asyncio
    import json
    from server.auth import hash_token
    from server.db import SessionLocal
    from server.services import live
    token = ws.headers.get("authorization", "").removeprefix("Bearer ").strip()
    with SessionLocal() as db:
        node = db.scalar(select(Node).where(Node.token_hash == hash_token(token))) if token else None
        a = db.get(Attempt, attempt_id)
        ok = node is not None and a is not None and a.node_id == node.id and a.status == "running"
    if not ok:
        await ws.close(code=4401)
        return
    await ws.accept()
    meta = {"w": 1280, "h": 720, "url": "", "reason": ""}

    async def push_events():
        while True:
            ev = live.take_events(attempt_id)
            if ev:
                await ws.send_text(json.dumps({"events": ev}, ensure_ascii=False))
            await asyncio.sleep(0.005)
    task = asyncio.create_task(push_events())
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                live.put_frame(attempt_id, msg["bytes"], meta["w"], meta["h"], meta["url"], meta["reason"])
            elif msg.get("text"):
                d = json.loads(msg["text"])
                meta.update({k: d[k] for k in ("w", "h", "url", "reason") if k in d})
                live.touch(attempt_id, w=d.get("w"), h=d.get("h"), url=d.get("url"), reason=d.get("reason"))
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        task.cancel()


@router.get("/attempts/{attempt_id}/live/events")
def live_poll(attempt_id: int, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    """两帧之间轻量地取一下页面提交的操作（不传画面），让「按下」等操作更快被执行。"""
    from server.services import live
    a = _attempt_or_409(db, attempt_id, node)
    return {"events": live.take_events(a.id)}


@router.post("/attempts/{attempt_id}/live/end")
def live_end(attempt_id: int, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    from server.services import live
    a = db.get(Attempt, attempt_id)
    if a is not None and a.node_id == node.id:
        live.end(a.id)
    return {"ok": True}


@router.post("/attempts/{attempt_id}/human")
def human(attempt_id: int, req: HumanReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    a = _attempt_or_409(db, attempt_id, node)
    dispatch.set_waiting_human(db, a, req.waiting, req.message)
    return {"ok": True}


@router.post("/attempts/{attempt_id}/finish")
def finish(attempt_id: int, req: FinishReq, node: Node = Depends(require_node), db: Session = Depends(get_db)):
    a = db.get(Attempt, attempt_id)
    if a is None or a.node_id != node.id:
        raise HTTPException(404, "执行尝试不存在")
    if a.status != "running":
        return {"ok": True, "ignored": True, "status": a.status}  # 幂等：重复结束直接忽略
    if a.lease_expires_at <= utcnow():
        raise HTTPException(409, "租约已过期，结果不被接受")
    dispatch.finish(db, a, req.status, req.error_type, (req.error or "")[:5000] or None,
                    req.complete, req.incomplete_reason, req.output)
    return {"ok": True}
