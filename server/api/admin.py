"""管理接口 /api/v1：节点、插件、任务、运行、日志、结果查询与导出、附件下载。"""
import csv
import time
import io
import json
from typing import Optional

import hmac
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.auth import hash_token, is_admin, new_token, require_admin
from server.config import settings
from server.db import get_db, utcnow
from server.models import (Account, Alert, Artifact, Attempt, AxRecipe, Node, NotifyChannel, NotifyLog, PluginDeploy, PluginPackage, ResultChange, ResultItem,
                           ResultScope, Run, RunLog,
                           Task, TaskQueue)
from server.recipes import SYSTEMS, recipe_doc, recipe_plugin, recipe_system, validate_recipe
from server.schemas import NodeCreate, PluginDeployReq, PluginToggleReq, ProbeReq, RecipeIn, RecipeTryReq, TaskIn
from server import stores
from server.services import accounts, alerts, changes, dispatch, notify, plugins, scheduler

router = APIRouter(prefix="/api/v1", tags=["admin"], dependencies=[Depends(require_admin)])
files_router = APIRouter(dependencies=[Depends(require_admin)])
auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# 探查运行、内置任务不计入采集统计（旧数据 kind / hidden 为空时按普通处理）
NOT_PROBE = (Run.kind.is_(None)) | (Run.kind == "collect")     # 探查、账号检查都不算采集运行
NOT_HIDDEN = (Task.hidden.is_(None)) | (Task.hidden.is_(False))
PROBE_PLUGIN = "ax_probe"                       # macOS 节点
PROBE_PLUGIN_WIN = "uia_probe"                  # Windows 节点
PROBE_TASK = "内置：控件探查"


def node_system(node: Node) -> str:
    """节点系统：macos / windows / linux（看能力里的 os:xxx）。"""
    caps = node.capabilities or []
    if "os:win32" in caps:
        return "windows"
    if "os:darwin" in caps:
        return "macos"
    return "linux"


# ---------------- 登录（前端单页应用使用 Session） ----------------
class LoginReq(BaseModel):
    password: str


@auth_router.post("/login")
def login(req: LoginReq, request: Request):
    if not hmac.compare_digest(req.password, settings.admin_password):
        raise HTTPException(401, "密码错误")
    request.session["admin"] = True
    return {"ok": True}


@auth_router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@auth_router.get("/me")
def me(request: Request):
    return {"admin": is_admin(request)}


# ---------------- 序列化 ----------------
def node_dict(n: Node) -> dict:
    return dict(id=n.id, name=n.name, enabled=n.enabled, online=dispatch.node_is_online(n), os=n.os,
                hostname=n.hostname, capabilities=n.capabilities or [], plugins=sorted((n.plugins or {}).keys()),
                slots=n.slots or {}, last_heartbeat=n.last_heartbeat, app_count=len(n.apps or []))


def task_dict(t: Task) -> dict:
    return dict(id=t.id, name=t.name, plugin=t.plugin, params=t.params, run_mode=t.run_mode, node_ids=t.node_ids,
                priority=t.priority, cron=t.cron, collect_mode=t.collect_mode or "full", enabled=t.enabled,
                accounts=t.accounts or [],
                created_at=t.created_at)


def run_dict(r: Run) -> dict:
    return dict(id=r.id, task_id=r.task_id, trigger=r.trigger, plugin=r.plugin, params=r.params, status=r.status,
                pinned_node_id=r.pinned_node_id, node_id=r.node_id, human_message=r.human_message,
                cancel_requested=r.cancel_requested, error_type=r.error_type, error=r.error,
                item_count=r.item_count, kind=r.kind or "collect", complete=r.complete, incomplete_reason=r.incomplete_reason, stats=r.stats,
                resumable=dispatch.is_resumable(r), has_checkpoint=bool(r.checkpoint), resumed=bool(getattr(r, "_resumed", False)),
                created_at=r.created_at, started_at=r.started_at, finished_at=r.finished_at)


def attempt_dict(a: Attempt) -> dict:
    return dict(id=a.id, node_id=a.node_id, attempt_no=a.attempt_no, status=a.status, error_type=a.error_type, profile=a.profile,
                error=a.error, lease_expires_at=a.lease_expires_at, started_at=a.started_at, finished_at=a.finished_at)


def item_dict(i: ResultItem, with_raw: bool = False) -> dict:
    d = dict(id=i.id, platform=i.platform, item_type=i.item_type, item_key=i.item_key, keyword=i.keyword,
             data=i.data, first_run_id=i.first_run_id, last_run_id=i.last_run_id,
             first_seen=i.first_seen, last_seen=i.last_seen, status=i.status or "active", changed_at=i.changed_at)
    if with_raw:
        d["raw"] = i.raw
    return d


# ---------------- 节点 ----------------
@router.get("/nodes")
def list_nodes(db: Session = Depends(get_db)):
    busy = dict(db.execute(select(Attempt.node_id, func.count()).where(Attempt.status == "running")
                           .group_by(Attempt.node_id)).all())
    return [node_dict(n) | {"busy": busy.get(n.id, 0)} for n in db.scalars(select(Node).order_by(Node.id))]


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    """首页概览：节点在线数、近 24 小时运行状态分布、各平台结果数。"""
    nodes = db.scalars(select(Node)).all()
    since = utcnow() - timedelta(hours=24)
    run_status = dict(db.execute(select(Run.status, func.count()).where(Run.created_at >= since, NOT_PROBE)
                                 .group_by(Run.status)).all())
    by_platform = dict(db.execute(select(ResultItem.platform, func.count()).group_by(ResultItem.platform)).all())
    return dict(nodes_total=len(nodes), nodes_online=sum(1 for n in nodes if n.enabled and dispatch.node_is_online(n)),
                tasks_total=db.scalar(select(func.count(Task.id)).where(NOT_HIDDEN)),
                active_runs=db.scalar(select(func.count(Run.id)).where(Run.status.in_(dispatch.ACTIVE_RUN_STATUS))),
                waiting_human=db.scalar(select(func.count(Run.id)).where(Run.status == "waiting_human")),
                runs_24h=run_status, results_total=sum(by_platform.values()), results_by_platform=by_platform)


def create_node(db: Session, name: str) -> tuple[Node, str]:
    name = name.strip()
    if not name:
        raise HTTPException(400, "节点名不能为空")
    if db.scalar(select(Node).where(Node.name == name)):
        raise HTTPException(400, "节点名已存在")
    token = new_token()
    node = Node(name=name, token_hash=hash_token(token), capabilities=[], plugins={}, slots={})
    db.add(node)
    db.commit()
    return node, token


@router.post("/nodes")
def api_create_node(req: NodeCreate, db: Session = Depends(get_db)):
    node, token = create_node(db, req.name)
    return {"node": node_dict(node), "token": token, "tip": "令牌只显示这一次，请写入 Agent 的 .env"}


@router.post("/nodes/{node_id}/toggle")
def toggle_node(node_id: int, db: Session = Depends(get_db)):
    n = db.get(Node, node_id) or _404()
    n.enabled = not n.enabled
    db.commit()
    return node_dict(n)


@router.post("/nodes/{node_id}/reset-token")
def reset_token(node_id: int, db: Session = Depends(get_db)):
    n = db.get(Node, node_id) or _404()
    token = new_token()
    n.token_hash = hash_token(token)
    db.commit()
    return {"token": token}


def node_delete_blockers(db: Session, node_id: int) -> list[str]:
    """删除节点前要先处理掉的引用。历史运行、执行尝试、告警不算——删后它们的节点名显示为空。"""
    reasons = []
    tasks = [t.name for t in db.scalars(select(Task).where(NOT_HIDDEN)) if node_id in (t.node_ids or [])]
    if tasks:
        reasons.append(f"任务指定了这个节点：{'、'.join(tasks[:5])}{' 等' if len(tasks) > 5 else ''}")
    n_acc = db.scalar(select(func.count(Account.id)).where(Account.node_id == node_id))
    if n_acc:
        reasons.append(f"节点上还有 {n_acc} 个账号，请先在「账号」页删除")
    n_run = db.scalar(select(func.count(Run.id)).where(
        Run.status.in_((*dispatch.ACTIVE_RUN_STATUS, "paused")),
        (Run.node_id == node_id) | (Run.pinned_node_id == node_id)))
    n_queue = db.scalar(select(func.count(TaskQueue.id)).where(TaskQueue.node_id == node_id))
    if n_run or n_queue:
        reasons.append("还有排队中、运行中或暂停的运行，请先取消")
    if db.scalar(select(func.count(PluginDeploy.id)).where(
            PluginDeploy.node_id == node_id, PluginDeploy.status.in_(("pending", "installing", "waiting")))):
        reasons.append("还有进行中的插件部署")
    return reasons


@router.delete("/nodes/{node_id}")
def delete_node(node_id: int, db: Session = Depends(get_db)):
    """删除节点：只能删离线、且没有任务 / 账号 / 进行中的运行引用的节点。"""
    n = db.get(Node, node_id) or _404()
    if dispatch.node_is_online(n):
        raise HTTPException(400, f"节点在线，请先停掉这台机器上的 Agent（约 {settings.offline_seconds} 秒后变离线）再删除")
    reasons = node_delete_blockers(db, n.id)
    if reasons:
        raise HTTPException(400, "不能删除：" + "；".join(reasons))
    # 内置任务（控件探查等）里残留的节点 id 一并清掉
    for t in db.scalars(select(Task).where(~NOT_HIDDEN)):
        if n.id in (t.node_ids or []):
            t.node_ids = [i for i in t.node_ids if i != n.id]
    db.delete(n)
    db.commit()
    return {"ok": True}


@router.get("/plugins")
def list_plugins(db: Session = Depends(get_db)):
    off = plugins.disabled_names(db)
    return {k: {**v, "enabled": k not in off} for k, v in dispatch.known_plugins(db).items()}


# ---------------- 插件管理 ----------------
def _remote_mode(n: Node) -> str:
    """节点是否接受远程下发插件：off / update（只更新已有插件）/ all。"""
    for c in n.capabilities or []:
        if c.startswith("remote_plugins:"):
            return c.split(":", 1)[1]
    return "off"


def package_dict(p: PluginPackage) -> dict:
    return dict(id=p.id, name=p.name, version=p.version, sha256=p.sha256, size=p.size, note=p.note,
                created_at=p.created_at, title=(p.meta or {}).get("title"))


def deploy_dict(d: PluginDeploy, nodes: dict) -> dict:
    return dict(id=d.id, package_id=d.package_id, node_id=d.node_id, node_name=nodes.get(d.node_id), name=d.name,
                version=d.version, prev_version=d.prev_version, status=d.status, message=d.message,
                created_at=d.created_at, updated_at=d.updated_at, finished_at=d.finished_at)


@router.get("/plugins/manage")
def manage_plugins(db: Session = Depends(get_db)):
    """插件总览：各节点上的版本、启停、在用任务数、近 7 天运行、插件包和进行中的部署。"""
    nodes = list(db.scalars(select(Node).order_by(Node.id)))
    off = plugins.disabled_names(db)
    since = utcnow() - timedelta(days=7)
    runs = db.execute(select(Run.plugin, Run.status, func.count()).where(Run.created_at >= since, NOT_PROBE)
                      .group_by(Run.plugin, Run.status)).all()
    last_run = dict(db.execute(select(Run.plugin, func.max(Run.created_at)).group_by(Run.plugin)).all())
    tasks = dict(db.execute(select(Task.plugin, func.count()).where(NOT_HIDDEN).group_by(Task.plugin)).all())
    pkgs: dict[str, list] = {}
    for p in db.scalars(select(PluginPackage).order_by(PluginPackage.id.desc())):
        pkgs.setdefault(p.name, []).append(p)
    active = dict(db.execute(select(PluginDeploy.name, func.count()).where(
        PluginDeploy.status.in_(plugins.ACTIVE_DEPLOY)).group_by(PluginDeploy.name)).all())
    names = sorted({k for n in nodes for k in (n.plugins or {})} | set(pkgs))
    out = []
    for name in names:
        holders = [n for n in nodes if name in (n.plugins or {})]
        online = [n for n in holders if dispatch.node_is_online(n)]
        src = (online or holders)
        meta = dict((src[0].plugins or {})[name]) if src else dict((pkgs[name][0].meta or {}))
        versions = sorted({str((n.plugins or {})[name].get("version") or "?") for n in holders})
        stat = {s: c for p, s, c in runs if p == name}
        out.append(dict(
            name=name, title=meta.get("title") or name, builtin=bool(meta.get("hidden")), version=meta.get("version"), versions=versions,
            # 外部：采集第三方平台（带账号）的插件；内部：内置工具、本机应用自动化、测试用。插件 META 可以用 category 指定
            category=meta.get("category") or ("external" if meta.get("account_platform") else "internal"),
            version_mismatch=len(versions) > 1, capabilities=meta.get("capabilities") or [],
            slot=meta.get("slot") or "browser", params=meta.get("params") or {}, fields=meta.get("fields") or {},
            enabled=name not in off, task_count=tasks.get(name, 0),
            runs_7d=dict(success=stat.get("success", 0), failed=stat.get("failed", 0), total=sum(stat.values())),
            last_run_at=last_run.get(name),
            nodes=[dict(id=n.id, name=n.name, online=dispatch.node_is_online(n),
                        version=(n.plugins or {})[name].get("version"), remote=_remote_mode(n)) for n in holders],
            packages=[package_dict(p) for p in pkgs.get(name, [])], active_deploys=active.get(name, 0),
        ))
    return dict(plugins=out, nodes=[dict(id=n.id, name=n.name, online=dispatch.node_is_online(n),
                                         remote=_remote_mode(n), plugins={k: (v or {}).get("version")
                                                                          for k, v in (n.plugins or {}).items()})
                                    for n in nodes])


# ---------------- 控件探查（给 MCP / agent 用） ----------------
@router.post("/probe")
def probe(req: ProbeReq, db: Session = Depends(get_db)):
    """在指定节点上做一次只读控件探查，同步等结果（通常几秒）。

    走正常调度：生成一条 kind=probe 的运行（挂在隐藏的内置任务下），节点领取后在子进程里执行 ax_probe。
    """
    import time as _time

    from server.db import SessionLocal

    node = db.get(Node, req.node_id) or _404()
    if not dispatch.node_is_online(node):
        raise HTTPException(400, f"节点 {node.name} 不在线")
    win = node_system(node) == "windows"
    plugin = PROBE_PLUGIN_WIN if win else PROBE_PLUGIN
    if plugin not in (node.plugins or {}):
        raise HTTPException(400, f"节点 {node.name} 没有 {plugin} 插件：请升级它的 Agent")
    if win and not (req.process or req.bundle_id):
        raise HTTPException(400, "Windows 节点要用 process 指定进程名，如 Weixin.exe")
    if not win and not req.bundle_id:
        raise HTTPException(400, "Mac 节点要用 bundle_id 指定应用")
    task = db.scalar(select(Task).where(Task.plugin == plugin, Task.hidden.is_(True)))
    if task is None:
        task = Task(name=PROBE_TASK + ("（Windows）" if win else ""), plugin=plugin, params={}, run_mode="selected",
                    node_ids=[], hidden=True, enabled=True, collect_mode="incremental")
        db.add(task)
        db.commit()
    if win:
        params = req.model_dump(exclude={"node_id", "timeout", "bundle_id", "manual_accessibility"})
        params["process"] = req.process or req.bundle_id
    else:
        params = req.model_dump(exclude={"node_id", "timeout", "process", "also_processes"})
    meta = (node.plugins or {})[plugin]
    run = dispatch._enqueue(db, task, meta, "probe", node.id, params)
    db.commit()
    run_id = run.id
    deadline = _time.time() + max(5, min(req.timeout, 120))
    while _time.time() < deadline:
        _time.sleep(0.4)
        with SessionLocal() as s2:
            r = s2.get(Run, run_id)
            if r.status in ("success", "failed", "cancelled"):
                arts = s2.scalars(select(Artifact).where(Artifact.run_id == run_id)).all()
                return dict(run_id=run_id, status=r.status, output=r.output, error=r.error, error_type=r.error_type,
                            artifacts=[dict(kind=a.kind, filename=a.filename, url=f"/artifacts/{a.id}") for a in arts])
    return dict(run_id=run_id, status="timeout", output=None,
                error=f"{req.timeout} 秒内没有完成：节点可能正忙，或网络慢。可稍后用运行 #{run_id} 查看结果")


@router.put("/plugins/{name}/enabled")
def toggle_plugin(name: str, req: PluginToggleReq, db: Session = Depends(get_db)):
    plugins.set_enabled(db, name, req.enabled)
    return {"name": name, "enabled": req.enabled}


@router.post("/plugins/packages")
async def upload_package(file: UploadFile = File(...), note: str = Form(""), db: Session = Depends(get_db)):
    """上传插件 zip：校验结构、静态解析 META（不执行代码），按 名称+版本 保存。"""
    data = await file.read(plugins.MAX_ZIP + 1)
    try:
        return package_dict(plugins.save_package(db, data, note))
    except plugins.PackageError as e:
        raise HTTPException(400, str(e))


@router.get("/plugins/packages/{package_id}/download")
def download_package(package_id: int, db: Session = Depends(get_db)):
    p = db.get(PluginPackage, package_id) or _404()
    return FileResponse(settings.data_dir / p.path, media_type="application/zip", filename=f"{p.name}-{p.version}.zip")


@router.delete("/plugins/packages/{package_id}")
def delete_package(package_id: int, db: Session = Depends(get_db)):
    p = db.get(PluginPackage, package_id) or _404()
    if db.scalar(select(PluginDeploy.id).where(PluginDeploy.package_id == p.id,
                                               PluginDeploy.status.in_(plugins.ACTIVE_DEPLOY)).limit(1)):
        raise HTTPException(400, "这个包还有进行中的部署，请先取消")
    db.query(PluginDeploy).filter(PluginDeploy.package_id == p.id).delete(synchronize_session=False)
    (settings.data_dir / p.path).unlink(missing_ok=True)
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.post("/plugins/deploy")
def deploy_plugin(req: PluginDeployReq, db: Session = Depends(get_db)):
    p = db.get(PluginPackage, req.package_id) or _404()
    if not req.node_ids:
        raise HTTPException(400, "请选择要下发的节点")
    try:
        rows = plugins.create_deploys(db, p, req.node_ids)
    except plugins.PackageError as e:
        raise HTTPException(400, str(e))
    _, nodes = _names(db)
    return [deploy_dict(d, nodes) for d in rows]


@router.get("/plugins/deploys")
def list_deploys(name: Optional[str] = None, limit: int = 50, db: Session = Depends(get_db)):
    q = select(PluginDeploy).order_by(PluginDeploy.id.desc()).limit(min(limit, 500))
    if name:
        q = q.where(PluginDeploy.name == name)
    _, nodes = _names(db)
    return [deploy_dict(d, nodes) for d in db.scalars(q)]


@router.post("/plugins/deploys/{deploy_id}/cancel")
def cancel_deploy(deploy_id: int, db: Session = Depends(get_db)):
    d = db.get(PluginDeploy, deploy_id) or _404()
    if d.status not in ("pending", "waiting"):
        raise HTTPException(400, "只能取消还没开始安装的部署")
    d.status, d.message, d.finished_at = "cancelled", "已手动取消", utcnow()
    db.commit()
    _, nodes = _names(db)
    return deploy_dict(d, nodes)


@router.get("/apps")
def list_apps(node_id: Optional[int] = None, system: Optional[str] = None, db: Session = Depends(get_db)):
    """各节点上报的应用（并集），供模板 / 任务表单选择：Mac 是已安装应用（bundle_id），
    Windows 是正在运行、有窗口的进程（bundle_id 里放进程名）。system=macos / windows 只看这类节点。"""
    q = select(Node).where(Node.enabled.is_(True)).order_by(Node.id)
    if node_id:
        q = q.where(Node.id == node_id)
    res: dict[str, dict] = {}
    for n in db.scalars(q):
        if system and node_system(n) != system:
            continue
        for a in n.apps or []:
            bid = a.get("bundle_id")
            if not bid:
                continue
            cur = res.setdefault(bid, {"bundle_id": bid, "name": a.get("name") or bid, "running": False, "nodes": []})
            cur["running"] = cur["running"] or bool(a.get("running"))
            cur["nodes"].append(n.name)
    return sorted(res.values(), key=lambda a: (not a["running"], a["name"].lower()))


# ---------------- 操作模板（macOS / Windows） ----------------
RECIPE_PLUGIN = "mac_ax_flow"                   # 兼容旧引用；按模板系统选插件用 recipe_plugin()


def recipe_dict(r: AxRecipe, full: bool = True) -> dict:
    d = dict(id=r.id, name=r.name, title=r.title, bundle_id=r.bundle_id, system=recipe_system(r.definition),
             version=r.version, enabled=r.enabled,
             updated_at=r.updated_at, step_count=len((r.definition or {}).get("steps") or []),
             vars=(r.definition or {}).get("vars") or {})
    if full:
        d["definition"] = r.definition
    return d


def save_recipe(db: Session, req: RecipeIn, rec: Optional[AxRecipe] = None) -> AxRecipe:
    name = req.name.strip()
    if not name or not all(c.isalnum() or c in "-_." for c in name):
        raise HTTPException(400, "标识只能包含字母、数字、- _ .")
    try:
        parsed = validate_recipe(req.definition)
    except ValueError as e:
        raise HTTPException(400, f"模板校验失败：{e}")
    if rec is not None and recipe_system(rec.definition) != parsed.system:
        used = [t.name for t in db.scalars(select(Task).where(Task.plugin.in_(list(SYSTEMS.values()))))
                if (t.params or {}).get("recipe") == rec.name and not t.name.startswith("试运行：")]
        if used:
            raise HTTPException(400, f"还有任务在用这个模板（{'、'.join(used[:5])}），不能改系统：另建一个模板")
    dup = db.scalar(select(AxRecipe).where(AxRecipe.name == name))
    if dup is not None and (rec is None or dup.id != rec.id):
        raise HTTPException(400, f"标识 {name} 已存在")
    if rec is None:
        rec = AxRecipe(version=1)
    elif rec.definition != req.definition:
        rec.version += 1
    rec.name, rec.title, rec.enabled = name, req.title.strip() or name, req.enabled
    rec.bundle_id, rec.definition = parsed.app_id, req.definition
    db.add(rec)
    db.commit()
    return rec


@router.get("/recipes")
def list_recipes(db: Session = Depends(get_db)):
    return [recipe_dict(r, full=False) for r in db.scalars(select(AxRecipe).order_by(AxRecipe.id.desc()))]


@router.get("/recipes/doc")
def get_recipe_doc():
    return recipe_doc()


@router.get("/recipes/{recipe_id}")
def get_recipe(recipe_id: int, db: Session = Depends(get_db)):
    return recipe_dict(db.get(AxRecipe, recipe_id) or _404())


@router.post("/recipes")
def create_recipe(req: RecipeIn, db: Session = Depends(get_db)):
    return recipe_dict(save_recipe(db, req))


@router.put("/recipes/{recipe_id}")
def update_recipe(recipe_id: int, req: RecipeIn, db: Session = Depends(get_db)):
    return recipe_dict(save_recipe(db, req, db.get(AxRecipe, recipe_id) or _404()))


@router.delete("/recipes/{recipe_id}")
def delete_recipe(recipe_id: int, db: Session = Depends(get_db)):
    r = db.get(AxRecipe, recipe_id) or _404()
    used = [t.name for t in db.scalars(select(Task).where(Task.plugin.in_(list(SYSTEMS.values()))))
            if (t.params or {}).get("recipe") == r.name]
    if used:
        raise HTTPException(400, f"还有任务在用这个模板：{'、'.join(used[:5])}")
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.post("/recipes/{recipe_id}/try")
def try_recipe(recipe_id: int, req: RecipeTryReq, db: Session = Depends(get_db)):
    """试运行：复用（或创建）一个名为「试运行：<模板>」的任务并立即运行。"""
    r = db.get(AxRecipe, recipe_id) or _404()
    name = f"试运行：{r.title}"[:128]
    plugin = recipe_plugin(r.definition)        # 模板改过系统时，试运行任务跟着换插件
    task = db.scalar(select(Task).where(Task.name == name, Task.plugin.in_(list(SYSTEMS.values()))))
    body = TaskIn(name=name, plugin=plugin, params={"recipe": r.name, "vars": req.vars},
                  run_mode="selected" if req.node_id else "random", node_ids=[req.node_id] if req.node_id else [],
                  collect_mode=(task.collect_mode if task else None) or "full")
    task = save_task(db, body, task)
    try:
        runs = dispatch.trigger_task(db, task, "manual")
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))
    return [run_dict(x) for x in runs]


# ---------------- 任务 ----------------
def save_task(db: Session, req: TaskIn, task: Optional[Task] = None) -> Task:
    if req.run_mode not in ("random", "selected", "all"):
        raise HTTPException(400, "run_mode 只能是 random / selected / all")
    if (task is None or task.plugin != req.plugin) and not plugins.is_enabled(db, req.plugin):
        raise HTTPException(400, f"插件 {req.plugin} 已停用，不能新建任务：到「插件」页启用")
    if req.collect_mode not in ("full", "incremental"):
        raise HTTPException(400, "collect_mode 只能是 full（全量）/ incremental（增量）")
    cron = (req.cron or "").strip() or None
    if cron:
        try:
            scheduler.validate_cron(cron)
        except ValueError as e:
            raise HTTPException(400, f"Cron 表达式无效：{e}")
    task = task or Task()
    task.name, task.plugin, task.params = req.name.strip(), req.plugin, req.params
    task.run_mode, task.node_ids, task.priority = req.run_mode, req.node_ids, req.priority
    task.cron, task.enabled, task.collect_mode = cron, req.enabled, req.collect_mode
    if req.accounts:
        rows = db.scalars(select(Account).where(Account.id.in_(req.accounts))).all()
        bad = [a for a in rows if a.plugin != req.plugin]
        if len(rows) != len(set(req.accounts)) or bad:
            raise HTTPException(400, "选的账号不存在，或不属于这个插件的平台")
    task.accounts = sorted(set(req.accounts))
    db.add(task)
    db.commit()
    scheduler.sync_task(task)
    return task


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db)):
    res = []
    for t in db.scalars(select(Task).where(NOT_HIDDEN).order_by(Task.id.desc())):
        last = db.scalar(select(Run).where(Run.task_id == t.id).order_by(Run.id.desc()).limit(1))
        res.append(task_dict(t) | {"last_run": dict(id=last.id, status=last.status, created_at=last.created_at,
                                                    item_count=last.item_count) if last else None})
    return res


@router.post("/tasks")
def create_task(req: TaskIn, db: Session = Depends(get_db)):
    return task_dict(save_task(db, req))


@router.put("/tasks/{task_id}")
def update_task(task_id: int, req: TaskIn, db: Session = Depends(get_db)):
    return task_dict(save_task(db, req, db.get(Task, task_id) or _404()))


@router.delete("/tasks/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db)):
    t = db.get(Task, task_id) or _404()
    if dispatch.has_active_run(db, t.id):
        raise HTTPException(400, "任务还有未结束的运行，请先取消")
    scheduler.remove_task(t.id)
    run_ids = list(db.scalars(select(Run.id).where(Run.task_id == t.id)))
    if run_ids:
        db.query(TaskQueue).filter(TaskQueue.run_id.in_(run_ids)).delete(synchronize_session=False)
    db.delete(t)
    db.commit()
    return {"ok": True}


@router.post("/tasks/{task_id}/run")
def run_task(task_id: int, db: Session = Depends(get_db)):
    t = db.get(Task, task_id) or _404()
    try:
        runs = dispatch.trigger_task(db, t, "manual")
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))
    return [run_dict(r) for r in runs]


# ---------------- 运行 ----------------
def parse_time(v: Optional[str]) -> Optional["datetime"]:
    """筛选用的时间：ISO 字符串（带时区按时区换算；不带时区按控制中心时区），转成库里存的 UTC 无时区时间。"""
    if not v:
        return None
    from datetime import datetime as _dt, timezone as _tz
    from zoneinfo import ZoneInfo
    try:
        t = _dt.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"时间格式不对：{v}")
    if t.tzinfo is None:
        t = t.replace(tzinfo=ZoneInfo(settings.timezone))
    return t.astimezone(_tz.utc).replace(tzinfo=None)


def _names(db: Session) -> tuple[dict, dict]:
    return ({t.id: t.name for t in db.scalars(select(Task))}, {n.id: n.name for n in db.scalars(select(Node))})


@router.get("/runs")
def list_runs(task_id: Optional[int] = None, status: Optional[str] = None, kind: str = "collect",
              plugin: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
              page: int = 1, size: int = 20, db: Session = Depends(get_db)):
    """kind：collect 采集（默认，不含探查）/ probe 探查 / all 全部。start / end：按创建时间筛（含两端）。"""
    q = select(Run)
    if kind in ("probe", "account"):
        q = q.where(Run.kind == kind)
    elif kind != "all" and not task_id:
        q = q.where(NOT_PROBE)
    if task_id:
        q = q.where(Run.task_id == task_id)
    if status:
        q = q.where(Run.status == status)
    if plugin:
        q = q.where(Run.plugin == plugin)
    if (t0 := parse_time(start)):
        q = q.where(Run.created_at >= t0)
    if (t1 := parse_time(end)):
        q = q.where(Run.created_at <= t1)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    runs = db.scalars(q.order_by(Run.id.desc()).offset((max(page, 1) - 1) * size).limit(min(size, 200))).all()
    tasks, nodes = _names(db)
    return {"total": total, "items": [run_dict(r) | {"task_name": tasks.get(r.task_id),
                                                       "node_name": nodes.get(r.node_id),
                                                       "pinned_node_name": nodes.get(r.pinned_node_id)} for r in runs]}


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db)):
    r = db.get(Run, run_id) or _404()
    attempts = db.scalars(select(Attempt).where(Attempt.run_id == r.id).order_by(Attempt.id)).all()
    arts = db.scalars(select(Artifact).where(Artifact.run_id == r.id).order_by(Artifact.id.desc())).all()
    qr = next((a for a in arts if a.kind == "qrcode"), None) if r.status == "waiting_human" else None
    tasks, nodes = _names(db)
    return {**run_dict(r), "task_name": tasks.get(r.task_id), "node_name": nodes.get(r.node_id),
            "pinned_node_name": nodes.get(r.pinned_node_id),
            "live_count": changes.seen_count(db, r.id) or
                          db.scalar(select(func.count(ResultItem.id)).where(ResultItem.last_run_id == r.id)),
            "live_stats": r.stats or changes.run_stats(db, r.id), "output": r.output,
            "platforms": sorted(set(db.scalars(select(ResultItem.platform).where(ResultItem.id.in_(
                select(ResultChange.item_id).where(ResultChange.run_id == r.id)))))),
            "qrcode_url": f"/artifacts/{qr.id}" if qr else None,
            "alert_count": db.scalar(select(func.count(Alert.id)).where(Alert.run_id == r.id)) or 0,
            "attempts": [attempt_dict(a) | {"node_name": nodes.get(a.node_id)} for a in attempts],
            "artifacts": [dict(id=a.id, kind=a.kind, filename=a.filename, url=f"/artifacts/{a.id}",
                               created_at=a.created_at) for a in arts]}


@router.get("/runs/{run_id}/logs")
def get_logs(run_id: int, after_id: int = 0, limit: int = 500, db: Session = Depends(get_db)):
    q = (select(RunLog).where(RunLog.run_id == run_id, RunLog.id > after_id).order_by(RunLog.id).limit(limit))
    return [dict(id=l.id, attempt_id=l.attempt_id, ts=l.ts, level=l.level, message=l.message) for l in db.scalars(q)]


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: int, db: Session = Depends(get_db)):
    r = db.get(Run, run_id) or _404()
    dispatch.cancel_run(db, r)
    return run_dict(r)


# ---------------- 远程人工验证：页面看画面、发操作 ----------------
LIVE_EVENT_TYPES = {"click", "drag", "down", "moves", "up", "type", "key", "scroll", "reload", "end"}


def _live_attempt(db: Session, run_id: int) -> Optional[Attempt]:
    return db.scalar(select(Attempt).where(Attempt.run_id == run_id, Attempt.status == "running").order_by(Attempt.id.desc()))


@router.get("/runs/{run_id}/live")
def live_info(run_id: int, db: Session = Depends(get_db)):
    """这次运行有没有正在进行的远程处理；有的话给画面尺寸、页面地址、最近一帧的时间。"""
    from server.services import live
    a = _live_attempt(db, run_id)
    s = live.get(a.id) if a else None
    if not s:
        return {"active": False}
    return {"active": True, "attempt_id": a.id, "w": s["w"], "h": s["h"], "url": s["url"], "reason": s["reason"],
            "age": round(time.time() - s["ts"], 1), "pending": len(s["events"])}


@router.get("/runs/{run_id}/live/frame")
def live_frame_img(run_id: int, db: Session = Depends(get_db)):
    from fastapi.responses import Response
    from server.services import live
    a = _live_attempt(db, run_id)
    s = live.get(a.id) if a else None
    if not s:
        raise HTTPException(404, "没有正在进行的远程处理")
    return Response(s["frame"], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/runs/{run_id}/live/stream")
async def live_stream(run_id: int, db: Session = Depends(get_db)):
    """画面视频流（MJPEG）：节点传上来一帧就推一帧，<img> 直接播放，比页面轮询少一截延迟。远程处理结束就断开。"""
    import asyncio
    from fastapi.responses import StreamingResponse
    from server.services import live
    a = _live_attempt(db, run_id)
    if not a or not live.get(a.id):
        raise HTTPException(404, "没有正在进行的远程处理")
    attempt_id = a.id

    async def frames():
        last, deadline = 0.0, time.time() + 1800
        while time.time() < deadline:
            s = live.get(attempt_id)
            if not s:
                break
            if s["fts"] != last:
                last = s["fts"]
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(s["frame"])).encode()
                       + b"\r\n\r\n" + s["frame"] + b"\r\n")
            await asyncio.sleep(0.03)
    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class LiveEvents(BaseModel):
    events: list[dict]


@router.post("/runs/{run_id}/live/events")
def live_events(run_id: int, req: LiveEvents, db: Session = Depends(get_db)):
    """页面上的人工操作。坐标是相对画面的比例（0～1），节点按自己的视口换算。
    实时拖动：down {x,y} → moves {points:[[x,y,距上一个点的毫秒]…]}（边拖边发）→ up {x,y}，节点同步移动鼠标；
    其他：click {x,y} / drag {points:[[x,y,ms]…]}（整段重放）/ type {text} / key {key} / scroll {dy} / reload / end。"""
    from server.services import live
    a = _live_attempt(db, run_id)
    if not a or not live.get(a.id):
        raise HTTPException(400, "远程处理已经结束了")
    try:
        clean = _clean_live_events(req.events)
    except ValueError as e:
        raise HTTPException(400, str(e))
    live.add_events(a.id, clean)
    _log_live_events(db, a.id, run_id, clean)
    return {"ok": True, "queued": len(clean)}


LIVE_LOG_KINDS = {"click": "点击", "drag": "拖动", "down": "按住拖动", "type": "输入", "key": "按键", "scroll": "滚动",
                  "reload": "刷新页面", "end": "结束远程处理"}      # 实时拖动的 moves / up 不单独记日志


def _clean_live_events(events: list) -> list:
    clean = []
    for e in (events or [])[:20]:
        t = e.get("type") if isinstance(e, dict) else None
        if t not in LIVE_EVENT_TYPES:
            raise ValueError(f"不支持的操作 {t}")
        if t == "drag" and (not isinstance(e.get("points"), list) or not 2 <= len(e["points"]) <= 600):
            raise ValueError("拖动轨迹不对")
        if t == "moves" and (not isinstance(e.get("points"), list) or not 1 <= len(e["points"]) <= 300):
            raise ValueError("拖动轨迹不对")
        if t == "type" and len(str(e.get("text", ""))) > 200:
            raise ValueError("文字太长")
        clean.append(e)
    return clean


def _log_live_events(db: Session, attempt_id: int, run_id: int, events: list):
    logged = [LIVE_LOG_KINDS[e["type"]] for e in events if e["type"] in LIVE_LOG_KINDS]
    if logged:
        db.add(RunLog(attempt_id=attempt_id, run_id=run_id, level="INFO", message="远程操作：" + "、".join(logged)))
        db.commit()


# 页面端 WebSocket：节点画面一到就推过来，页面上的操作马上转给节点（不走轮询）。挂在不带全局鉴权依赖的路由上，自己校验登录
ws_router = APIRouter()


@ws_router.websocket("/api/v1/runs/{run_id}/live/ws")
async def live_ws_viewer(ws: WebSocket, run_id: int):
    import asyncio
    from server.db import SessionLocal
    from server.services import live
    if not is_admin(ws):
        await ws.close(code=4401)
        return
    with SessionLocal() as db:
        a = _live_attempt(db, run_id)
        attempt_id = a.id if a else None
    if not attempt_id or not live.get(attempt_id):
        await ws.close(code=4404)
        return
    await ws.accept()

    async def push_frames():
        last = 0.0
        while True:
            s = live.get(attempt_id)
            if not s:
                await ws.close(code=4000)
                return
            if s["fts"] != last:
                last = s["fts"]
                await ws.send_bytes(s["frame"])
            await asyncio.sleep(0.01)
    task = asyncio.create_task(push_frames())
    try:
        while True:
            data = json.loads(await ws.receive_text())
            try:
                clean = _clean_live_events(data.get("events"))
            except ValueError as e:
                await ws.send_text(json.dumps({"error": str(e)}, ensure_ascii=False))
                continue
            live.add_events(attempt_id, clean)
            if any(e["type"] in LIVE_LOG_KINDS for e in clean):
                with SessionLocal() as db:
                    _log_live_events(db, attempt_id, run_id, clean)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        task.cancel()


@router.post("/runs/{run_id}/resume")
def resume(run_id: int, db: Session = Depends(get_db)):
    """从断点继续：暂停中的，或带着断点失败 / 停止的采集运行。"""
    r = db.get(Run, run_id) or _404()
    why = "手动继续"
    if r.status == "paused" and r.error_type == "daily_limit":     # 被平台限频暂停的：用户要求现在就试，去掉冷却
        p = (dispatch.plugin_meta(db, r.plugin) or {}).get("account_platform")
        cleared = accounts.clear_cooldown(db, p) if p else []
        if cleared:
            why = f"手动继续（跳过{'、'.join(cleared)}的平台限频冷却；如果还被限，会冷却更久）"
    try:
        dispatch.resume_run(db, r, why)
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))
    db.commit()
    return run_dict(r)


@router.post("/runs/{run_id}/discard-checkpoint")
def discard_checkpoint(run_id: int, db: Session = Depends(get_db)):
    """放弃断点：下次运行任务从头开始。"""
    r = db.get(Run, run_id) or _404()
    if r.status in dispatch.ACTIVE_RUN_STATUS:
        raise HTTPException(400, "运行还没结束，先停止再放弃断点")
    dispatch.discard_checkpoint(db, r)
    db.commit()
    return run_dict(r)


# ---------------- 结果 ----------------
def query_results(db: Session, platform: Optional[str] = None, item_type: Optional[str] = None,
                  run_id: Optional[int] = None, keyword: Optional[str] = None, status: Optional[str] = None,
                  change: Optional[str] = None, generic: bool = False, start: Optional[str] = None,
                  end: Optional[str] = None):
    """run_id：这次运行采到的（按采集记录）；change：配合 run_id 只看某种变化；status：active / missing / deleted；
    start / end：入库时间（第一次采到的时间）范围。"""
    q = select(ResultItem).order_by(ResultItem.id.desc())
    if generic:                                    # 只看通用结果：媒体平台在自己的专用视图里看
        q = q.where(ResultItem.platform.not_in(list(stores.STORES)))
    # 有采集记录的运行按记录查（能查到被后续运行再次采到的）；旧运行没有记录，退回按 last_run_id 查
    if run_id and db.scalar(select(ResultChange.id).where(ResultChange.run_id == run_id).limit(1)):
        kinds = [change] if change else list(changes.SEEN)
        q = q.where(ResultItem.id.in_(select(ResultChange.item_id).where(ResultChange.run_id == run_id,
                                                                         ResultChange.change.in_(kinds))))
        run_id = None
    if status == "active":
        q = q.where((ResultItem.status == "active") | ResultItem.status.is_(None))
    elif status:
        q = q.where(ResultItem.status == status)
    if platform:
        q = q.where(ResultItem.platform == platform)
    if item_type:
        q = q.where(ResultItem.item_type == item_type)
    if run_id:
        q = q.where(ResultItem.last_run_id == run_id)
    if keyword:
        q = q.where(ResultItem.keyword == keyword)
    if (t0 := parse_time(start)):
        q = q.where(ResultItem.first_seen >= t0)
    if (t1 := parse_time(end)):
        q = q.where(ResultItem.first_seen <= t1)
    return q


@router.get("/results")
def list_results(platform: Optional[str] = None, item_type: Optional[str] = None, run_id: Optional[int] = None,
                 keyword: Optional[str] = None, status: Optional[str] = None, change: Optional[str] = None,
                 page: int = 1, size: int = 50, raw: bool = False, generic: bool = False,
                 start: Optional[str] = None, end: Optional[str] = None, db: Session = Depends(get_db)):
    q = query_results(db, platform, item_type, run_id, keyword, status, change, generic, start, end)
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    items = db.scalars(q.offset((max(page, 1) - 1) * size).limit(min(size, 500))).all()
    return {"total": total, "items": [item_dict(i, raw) for i in items]}


CHILD_TYPES = ("comment",)     # 挂在某条内容下面的子结果类型


def _key_field(platform: str) -> str:
    """内容和评论共有的关联字段：知乎 content_id、抖音 aweme_id、小红书 note_id；其他平台默认 content_id。"""
    st = stores.get(platform)
    return st.content_key if st else "content_id"


def _parent_key(item: ResultItem) -> Optional[str]:
    return str((item.data or {}).get(_key_field(item.platform)) or "") or None


@router.get("/results/tree")
def results_tree(platform: Optional[str] = None, run_id: Optional[int] = None, keyword: Optional[str] = None,
                 status: Optional[str] = None, change: Optional[str] = None, page: int = 1, size: int = 20,
                 generic: bool = False, start: Optional[str] = None, end: Optional[str] = None,
                 db: Session = Depends(get_db)):
    """按内容浏览：只列内容（不含评论），每条带上已采到的评论数，评论在展开时再取。"""
    q = query_results(db, platform, None, run_id, keyword, status, change, generic, start, end).where(
        ResultItem.item_type.not_in(CHILD_TYPES))
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    items = db.scalars(q.offset((max(page, 1) - 1) * size).limit(min(size, 200))).all()
    keys = {k for k in (_parent_key(i) for i in items) if k}
    counts: dict = {}
    if keys:
        ck = ResultItem.data["content_id"].as_string()
        counts = dict(db.execute(select(ResultItem.platform + "|" + ck, func.count())
                                 .where(ResultItem.item_type.in_(CHILD_TYPES), ck.in_(keys))
                                 .group_by(ResultItem.platform, ck)).all())
    return {"total": total, "items": [item_dict(i) | {"child_count": counts.get(f"{i.platform}|{_parent_key(i)}", 0)}
                                      for i in items]}


@router.get("/results/item/{item_id}/comments")
def result_comments(item_id: int, page: int = 1, size: int = 10, db: Session = Depends(get_db)):
    """某条内容下采到的评论：一级评论按点赞数排序、分页，子评论放在父评论的 replies 里。"""
    parent = db.get(ResultItem, item_id) or _404()
    key = _parent_key(parent)
    if not key:
        return {"total": 0, "items": []}
    rows = db.scalars(select(ResultItem).where(ResultItem.platform == parent.platform,
                                               ResultItem.item_type.in_(CHILD_TYPES),
                                               ResultItem.data["content_id"].as_string() == key)).all()
    by_id = {str((r.data or {}).get("comment_id") or r.item_key): item_dict(r) | {"replies": []} for r in rows}
    roots = []
    for cid, c in by_id.items():
        pid = str(c["data"].get("parent_comment_id") or "")
        (by_id[pid]["replies"] if pid and pid in by_id and pid != cid else roots).append(c)
    like = lambda c: int(c["data"].get("like_count") or 0)  # noqa: E731
    roots.sort(key=like, reverse=True)
    for c in by_id.values():
        c["replies"].sort(key=lambda r: r["data"].get("publish_time") or 0)
    size = max(1, min(size, 100))
    start = (max(page, 1) - 1) * size
    return {"total": len(rows), "root_total": len(roots), "items": roots[start:start + size]}


# ---------------- 媒体平台专用表 ----------------
def _store(name: str):
    st = stores.get(name)
    if st is None:
        raise HTTPException(404, f"平台 {name} 没有专用存储")
    return st


@router.get("/platforms")
def list_platform_stores(db: Session = Depends(get_db)):
    """有专用表的媒体平台，及各自的关键词（供筛选）。"""
    out = []
    for st in stores.STORES.values():
        kws = [k for (k,) in db.execute(select(st.content_model.source_keyword).where(
            st.content_model.source_keyword.is_not(None)).distinct().limit(200))]
        total = db.scalar(select(func.count()).select_from(st.content_model))
        out.append(st.meta() | {"keywords": kws, "total": total})
    return out


def _ms_range(start: Optional[str], end: Optional[str]) -> dict:
    """平台专用表的入库时间 add_ts 是毫秒时间戳。"""
    from datetime import timezone as _tz
    ms = lambda t: int(t.replace(tzinfo=_tz.utc).timestamp() * 1000) if t else None
    return {"added_from": ms(parse_time(start)), "added_to": ms(parse_time(end))}


@router.get("/platforms/{name}/contents")
def platform_contents(name: str, keyword: Optional[str] = None, run_id: Optional[int] = None,
                      status: Optional[str] = None, q: Optional[str] = None, content_type: Optional[str] = None,
                      sort: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                      page: int = 1, size: int = 10, db: Session = Depends(get_db)):
    return _store(name).list_contents(db, page=page, size=size, sort=sort, keyword=keyword, run_id=run_id,
                                      status=status, q=q, content_type=content_type, **_ms_range(start, end))


@router.get("/platforms/{name}/contents/{content_key}/field/{field}")
def platform_content_field(name: str, content_key: str, field: str, db: Session = Depends(get_db)):
    """详情里按需加载的大字段（如微信文章的原文 HTML）。"""
    st = _store(name)
    if field not in st.heavy_fields:
        raise HTTPException(400, f"{field} 不是可单独加载的字段")
    return {"value": st.content_field(db, content_key, field)}


@router.get("/platforms/{name}/contents/{content_key}/comments")
def platform_comments(name: str, content_key: str, page: int = 1, size: int = 10, sort: str = "like",
                      db: Session = Depends(get_db)):
    return _store(name).list_comments(db, content_key, page=page, size=size, sort=sort)


@router.get("/platforms/{name}/export")
def platform_export(name: str, table: str = "content", format: str = "csv", keyword: Optional[str] = None,
                    run_id: Optional[int] = None, status: Optional[str] = None, q: Optional[str] = None,
                    content_type: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                    db: Session = Depends(get_db)):
    """导出。format=xlsx：一个 Excel，内容 / 评论 / 作者三个工作表（参考 MediaCrawler）；
    format=csv：按 table=content 内容表 / comment 评论表（只含筛选出的内容下的评论）。"""
    st = _store(name)
    if format == "xlsx":
        from urllib.parse import quote as _q
        body = st.export_xlsx(db, keyword=keyword, run_id=run_id, status=status, q=q, content_type=content_type,
                              **_ms_range(start, end))
        fname = f"{name}_{keyword or 'all'}_{utcnow().strftime('%Y%m%d_%H%M%S')}.xlsx"
        return StreamingResponse(iter([body]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_q(fname)}"})
    if table not in ("content", "comment"):
        raise HTTPException(400, "table 只能是 content 或 comment")
    body = st.export_csv(db, table, keyword=keyword, run_id=run_id, status=status, q=q, content_type=content_type,
                         **_ms_range(start, end))
    fname = f"{name}_{table}.csv"
    return StreamingResponse(iter([body]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename={fname}"})


@router.get("/results/facets")
def result_facets(db: Session = Depends(get_db)):
    """结果筛选项：平台、类型、关键词。"""
    generic = ResultItem.platform.not_in(list(stores.STORES))     # 媒体平台在自己的页签里筛选
    return dict(platforms=[p for (p,) in db.execute(select(ResultItem.platform).where(generic).distinct())],
                item_types=[t for (t,) in db.execute(select(ResultItem.item_type).where(generic).distinct())],
                keywords=[k for (k,) in db.execute(select(ResultItem.keyword).where(ResultItem.keyword.is_not(None), generic)
                                                   .distinct().limit(200))])


@router.get("/results/item/{item_id}")
def get_result(item_id: int, db: Session = Depends(get_db)):
    """详情 + 变化历史（不含「没变化」，最近 50 条）。"""
    i = db.get(ResultItem, item_id) or _404()
    hist = db.scalars(select(ResultChange).where(ResultChange.item_id == i.id, ResultChange.change != "unchanged")
                      .order_by(ResultChange.id.desc()).limit(50)).all()
    return item_dict(i, with_raw=True) | {"history": [change_dict(c) for c in hist]}


def change_dict(c: ResultChange) -> dict:
    return dict(id=c.id, run_id=c.run_id, scope_id=c.scope_id, item_id=c.item_id, change=c.change, diff=c.diff,
                created_at=c.created_at)


@router.get("/runs/{run_id}/changes")
def run_changes(run_id: int, change: Optional[str] = None, page: int = 1, size: int = 50,
                db: Session = Depends(get_db)):
    """这次运行的变化：统计、涉及的范围、变化明细（默认不含「没变化」）。"""
    r = db.get(Run, run_id) or _404()
    q = select(ResultChange).where(ResultChange.run_id == r.id)
    q = q.where(ResultChange.change == change) if change else q.where(ResultChange.change != "unchanged")
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(ResultChange.id).offset((max(page, 1) - 1) * size).limit(min(size, 500))).all()
    items = {i.id: i for i in db.scalars(select(ResultItem).where(ResultItem.id.in_([c.item_id for c in rows])))}
    # 评论挂到所属内容下：给每条评论变化带上父内容的 id、标题、链接
    keys = {(i.platform, _parent_key(i)) for i in items.values() if i.item_type in CHILD_TYPES and _parent_key(i)}
    parents: dict = {}
    for plat in {pl for pl, _ in keys}:
        ck = ResultItem.data[_key_field(plat)].as_string()
        for p in db.scalars(select(ResultItem).where(ResultItem.platform == plat,
                                                     ResultItem.item_type.not_in(CHILD_TYPES),
                                                     ck.in_({k for pl, k in keys if pl == plat}))):
            d = p.data or {}
            parents[(p.platform, _parent_key(p))] = dict(
                id=p.id, title=d.get("title") or (d.get("desc") or "")[:60] or p.item_key,
                url=d.get("content_url") or d.get("aweme_url") or d.get("note_url") or d.get("url"))
    scope_ids = set(db.scalars(select(ResultChange.scope_id).where(ResultChange.run_id == r.id).distinct()))
    scopes = db.scalars(select(ResultScope).where(ResultScope.id.in_([s for s in scope_ids if s]))).all()
    task = db.get(Task, r.task_id)
    stats = r.stats or changes.run_stats(db, r.id)
    mode = stats.get("mode") or (task.collect_mode if task else None) or "full"   # 优先用运行当时的模式
    return dict(stats=stats, complete=r.complete,
                incomplete_reason=r.incomplete_reason, collect_mode=mode,
                miss_to_delete=changes.MISS_TO_DELETE, total=total,
                scopes=[dict(id=s.id, scope_key=s.scope_key, keyword=s.keyword, baseline_run_id=s.baseline_run_id,
                             item_count=s.item_count, last_complete_at=s.last_complete_at) for s in scopes],
                items=[change_dict(c) | {"item": item_dict(items[c.item_id]) if c.item_id in items else None,
                                         "parent": parents.get((items[c.item_id].platform, _parent_key(items[c.item_id])))
                                         if c.item_id in items and items[c.item_id].item_type in CHILD_TYPES else None}
                       for c in rows])


@router.get("/results/export")
def export_results(format: str = "csv", platform: Optional[str] = None, item_type: Optional[str] = None,
                   run_id: Optional[int] = None, keyword: Optional[str] = None, status: Optional[str] = None,
                   change: Optional[str] = None, generic: bool = False, start: Optional[str] = None,
                   end: Optional[str] = None, db: Session = Depends(get_db)):
    items = db.scalars(query_results(db, platform, item_type, run_id, keyword, status, change, generic, start, end)).all()
    if format == "json":
        body = json.dumps([item_dict(i) for i in items], ensure_ascii=False, default=str, indent=2)
        return StreamingResponse(iter([body]), media_type="application/json",
                                 headers={"Content-Disposition": "attachment; filename=results.json"})
    base_cols = ["platform", "item_type", "item_key", "keyword", "status", "last_run_id", "last_seen", "changed_at"]
    data_cols: list[str] = []
    for i in items:
        for k in (i.data or {}):
            if k not in data_cols:
                data_cols.append(k)
    buf = io.StringIO()
    buf.write("﻿")  # Excel 识别 UTF-8
    w = csv.writer(buf)
    w.writerow(base_cols + data_cols)
    for i in items:
        d = i.data or {}
        w.writerow([getattr(i, c) for c in base_cols] +
                   [json.dumps(d.get(c), ensure_ascii=False) if isinstance(d.get(c), (dict, list)) else d.get(c)
                    for c in data_cols])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=results.csv"})


# ---------------- 附件 ----------------
@files_router.get("/media/{path:path}")
def get_media(path: str, db: Session = Depends(get_db)):
    """采集时下载的封面 / 图片 / 视频（需要登录）。按当前保存目录 → 用过的目录 → 默认目录依次找。"""
    from server.services import media
    for base in media.roots(db):
        root = base.resolve()
        p = (root / path).resolve()
        if root in p.parents and p.is_file():
            return FileResponse(p)
    raise HTTPException(404, "文件不存在")


# 有防盗链的图床：不带来源（Referer）会 403，页面又为了抖音、小红书统一不带来源，所以由控制中心带上平台的来源代取。
# 只放行这里列出的域名，免得被当成任意地址的转发器。
IMG_PROXY_REFERERS = {"sinaimg.cn": "https://weibo.com/"}
IMG_PROXY_MAX = 15 * 1024 * 1024


@files_router.get("/img-proxy")
def img_proxy(u: str):
    """代取外链图片（目前是微博图床）。需要登录；浏览器缓存一天。"""
    import httpx
    from urllib.parse import urlparse
    p = urlparse(u)
    host = (p.hostname or "").lower()
    ref = next((r for d, r in IMG_PROXY_REFERERS.items() if host == d or host.endswith("." + d)), None)
    if p.scheme not in ("http", "https") or not ref:
        raise HTTPException(400, "这个地址不支持代取")
    try:
        r = httpx.get(u, headers={"Referer": ref, "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}, timeout=15, follow_redirects=False)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"取图失败：{e}")
    ct = r.headers.get("content-type", "")
    if r.status_code != 200 or not ct.startswith(("image/", "video/")) or len(r.content) > IMG_PROXY_MAX:
        raise HTTPException(404 if r.status_code in (403, 404) else 502, f"图片取不到（{r.status_code}）")
    return StreamingResponse(iter([r.content]), media_type=ct, headers={"Cache-Control": "private, max-age=86400"})


@files_router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: int, db: Session = Depends(get_db)):
    a = db.get(Artifact, artifact_id) or _404()
    path = settings.data_dir / a.path
    if not path.exists():
        raise HTTPException(404, "附件文件不存在")
    return FileResponse(path, filename=a.filename)


def _404():
    raise HTTPException(404, "不存在")


# ---------------- 账号 ----------------
def account_dict(a: Account, nodes: dict, online: dict) -> dict:
    return dict(id=a.id, node_id=a.node_id, node_name=nodes.get(a.node_id), node_online=online.get(a.node_id, False),
                platform=a.platform, platform_title=accounts.PLATFORM_TITLE.get(a.platform, a.platform), plugin=a.plugin,
                status=a.status, status_text=accounts.STATUS.get(a.status, a.status), user_name=a.user_name,
                user_url=a.user_url, enabled=a.enabled, today_requests=accounts.requests_today(a),
                daily_limit=a.daily_limit, limit_default=a.daily_limit is None,
                last_check_at=a.last_check_at, last_ok_at=a.last_ok_at, last_run_id=a.last_run_id, message=a.message,
                fail_streak=a.fail_streak, pending=False, profile=a.profile, label=accounts.label(a),
                exhausted_today=accounts.is_exhausted(a), last_used_at=a.last_used_at,
                cooldown_until=a.cooldown_until if accounts.in_cooldown(a) else None,
                cooldown_text=accounts.local_time(a.cooldown_until) if accounts.in_cooldown(a) else None,
                cooldown_hours=accounts.cooldown_hours(a) if accounts.in_cooldown(a) else None,
                proxy=accounts.mask_proxy(a.proxy), proxy_error=a.proxy_error)   # 代理只回显脱敏后的地址


@router.get("/accounts")
def list_accounts(db: Session = Depends(get_db)):
    accounts.discover(db)
    node_rows = list(db.scalars(select(Node)))
    nodes = {n.id: n.name for n in node_rows}
    online = {n.id: dispatch.node_is_online(n) for n in node_rows}
    rows = db.scalars(select(Account).order_by(Account.platform, Account.node_id)).all()
    from server.services import guard
    # 同一平台、启用的账号走同一个出口 IP（同一个代理，或同一台节点上都直连）：平台容易把它们关联起来
    exits: dict = {}
    for a in rows:
        if a.enabled:
            key = (a.platform, f"proxy:{a.proxy}" if a.proxy else f"node:{a.node_id}")
            exits.setdefault(key, []).append(a)
    out = []
    for a in rows:
        pr = accounts.pending_action(db, a)
        same = exits.get((a.platform, f"proxy:{a.proxy}" if a.proxy else f"node:{a.node_id}"), []) if a.enabled else []
        out.append(account_dict(a, nodes, online) | {
            "pending": pr is not None, "pending_action": (pr.params or {}).get("_action") if pr else None,
            "pending_run_id": pr.id if pr else None, "pending_status": pr.status if pr else None,
            "usable": accounts.usable(a), "effective_limit": accounts.effective_limit(db, a),
            "default_limit": accounts.default_limit(db, a),
            "ramp_factor": round(guard.ramp_factor(db, a), 2) if not a.daily_limit else 1,
            "shared_exit": [accounts.label(x) for x in same if x.id != a.id]})
    return out


@router.get("/accounts/guard")
def account_guard(db: Session = Depends(get_db)):
    """采集保护状态：正在熔断的平台、是否在采集时段。"""
    from server.services import guard, notify
    win = notify.get_setting(db, "active_hours") or ""
    return {"circuits": guard.status(db), "active_hours": win,
            "in_hours": guard.in_window(guard.parse_window(win) if win else None)}


@router.post("/accounts/guard/{platform}/reset")
def account_guard_reset(platform: str, db: Session = Depends(get_db)):
    from server.services import guard
    resumed = guard.reset(db, platform, "手动解除熔断")
    db.commit()
    return {"resumed": resumed}


class AccountUpdate(BaseModel):
    enabled: Optional[bool] = None
    daily_limit: Optional[int] = None      # 每日上限；配合 reset_limit=true 恢复插件默认值
    reset_limit: bool = False
    proxy: Optional[str] = None            # 绑定代理；空字符串 = 清除（直连）


@router.put("/accounts/{account_id}")
def update_account(account_id: int, req: AccountUpdate, db: Session = Depends(get_db)):
    a = db.get(Account, account_id) or _404()
    if req.enabled is not None:
        a.enabled = req.enabled
        if req.enabled:
            dispatch.resume_paused(db, a.platform, f"{accounts.label(a)}重新启用")
    if req.reset_limit:
        accounts.set_limit(db, a, None)
    elif req.daily_limit is not None:
        if not 1 <= req.daily_limit <= 100000:
            raise HTTPException(400, "每日上限要在 1～100000 之间")
        accounts.set_limit(db, a, req.daily_limit)
    if req.proxy is not None:
        try:
            accounts.set_proxy(db, a, req.proxy)
        except ValueError as e:
            raise HTTPException(400, str(e))
    db.commit()
    return {"ok": True, "daily_limit": accounts.effective_limit(db, a)}


class CookieImport(BaseModel):
    cookie: str


@router.post("/accounts/{account_id}/cookie")
def import_cookie(account_id: int, req: CookieImport, db: Session = Depends(get_db)):
    """导入 Cookie：排一次「写入 Cookie → 检查登录态」的运行。Cookie 只在节点领取时下发一次，不进运行参数和日志。"""
    a = db.get(Account, account_id) or _404()
    text = (req.cookie or "").strip()
    if "=" not in text and not text.startswith("["):
        raise HTTPException(400, "没认出 Cookie：粘贴「名字=值; 名字=值」，或 Cookie 导出插件导出的 JSON")
    if len(text) > 100_000:
        raise HTTPException(400, "Cookie 太长了")
    if accounts.has_pending_action(db, a):
        raise HTTPException(400, "这个账号已经有一个检查 / 登录在排队或进行中")
    a.cookie_import = text
    try:
        run = accounts.enqueue_action(db, a, "cookie")
    except dispatch.DispatchError as e:
        a.cookie_import = None
        db.commit()
        raise HTTPException(400, str(e))
    return run_dict(run)


@router.post("/accounts/{account_id}/{action}")
def account_action(account_id: int, action: str, db: Session = Depends(get_db)):
    """check：检查登录态（不弹扫码、不采集）；login：扫码登录（二维码在返回的运行详情页）。"""
    if action not in ("check", "login"):
        _404()
    a = db.get(Account, account_id) or _404()
    if accounts.has_pending_action(db, a):
        raise HTTPException(400, "这个账号已经有一个检查 / 登录在排队或进行中")
    try:
        run = accounts.enqueue_action(db, a, action)
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))
    return run_dict(run)


class AccountAdd(BaseModel):
    node_id: int
    platform: str


@router.post("/accounts")
def add_account(req: AccountAdd, db: Session = Depends(get_db)):
    """在节点上给平台加一个账号（新的浏览器目录），加完点「扫码登录」用另一个号扫。"""
    node = db.get(Node, req.node_id) or _404()
    try:
        a = accounts.add_account(db, node, req.platform)
    except ValueError as e:
        raise HTTPException(400, str(e))
    nodes = {node.id: node.name}
    return account_dict(a, nodes, {node.id: dispatch.node_is_online(node)})


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db)):
    """删除账号记录（节点上的浏览器目录不删，重新添加同名账号还能用回原来的登录态）。"""
    a = db.get(Account, account_id) or _404()
    if accounts.has_pending_action(db, a) or a.profile in accounts.busy_profiles(db, a.node_id):
        raise HTTPException(400, "这个账号正在被使用，稍后再删")
    db.delete(a)
    db.commit()
    return {"ok": True}


@router.post("/accounts-check-all")
def check_all_accounts(db: Session = Depends(get_db)):
    accounts.discover(db)
    return {"queued": accounts.patrol(db)}


# ---------------- 通知 ----------------
class ChannelIn(BaseModel):
    name: str
    type: str
    url: str
    secret: Optional[str] = None
    events: list[str] = []
    enabled: bool = True


def channel_dict(c: NotifyChannel) -> dict:
    return dict(id=c.id, name=c.name, type=c.type, type_text=notify.CHANNEL_TYPES.get(c.type, c.type), url=c.url,
                has_secret=bool(c.secret), events=c.events or [], enabled=c.enabled, created_at=c.created_at)


@router.get("/notify/meta")
def notify_meta():
    return {"events": notify.EVENTS, "types": notify.CHANNEL_TYPES}


@router.get("/notify/channels")
def list_channels(db: Session = Depends(get_db)):
    return [channel_dict(c) for c in db.scalars(select(NotifyChannel).order_by(NotifyChannel.id))]


def _save_channel(db: Session, req: ChannelIn, c: Optional[NotifyChannel] = None) -> NotifyChannel:
    if req.type not in notify.CHANNEL_TYPES:
        raise HTTPException(400, "不支持的渠道类型")
    if not req.url.startswith(("http://", "https://")):
        raise HTTPException(400, "地址要以 http:// 或 https:// 开头")
    c = c or NotifyChannel()
    c.name, c.type, c.url, c.enabled = req.name.strip() or notify.CHANNEL_TYPES[req.type], req.type, req.url.strip(), req.enabled
    c.events = [e for e in req.events if e in notify.EVENTS]
    if req.secret is not None:                      # 不传表示不改；传空字符串表示清掉
        c.secret = req.secret.strip() or None
    db.add(c)
    db.commit()
    return c


@router.post("/notify/channels")
def create_channel(req: ChannelIn, db: Session = Depends(get_db)):
    return channel_dict(_save_channel(db, req))


@router.put("/notify/channels/{cid}")
def update_channel(cid: int, req: ChannelIn, db: Session = Depends(get_db)):
    return channel_dict(_save_channel(db, req, db.get(NotifyChannel, cid) or _404()))


@router.delete("/notify/channels/{cid}")
def delete_channel(cid: int, db: Session = Depends(get_db)):
    db.delete(db.get(NotifyChannel, cid) or _404())
    db.commit()
    return {"ok": True}


@router.post("/notify/channels/{cid}/test")
def test_channel(cid: int, db: Session = Depends(get_db)):
    """同步发一条测试消息，直接返回成功与否。"""
    c = db.get(NotifyChannel, cid) or _404()
    link = str(notify.get_setting(db, "public_url") or "").rstrip("/") + "/accounts"
    ok, err = notify.send_now(c, "CrawlHub 测试通知", "能收到这条，说明通知渠道配置正确。", link, "test")
    db.add(NotifyLog(channel_id=c.id, event="test", title="CrawlHub 测试通知", text="测试", url=link, ok=ok, error=err or None))
    db.commit()
    return {"ok": ok, "error": err}


@router.get("/notify/logs")
def notify_logs(limit: int = 50, db: Session = Depends(get_db)):
    chans = {c.id: c.name for c in db.scalars(select(NotifyChannel))}
    rows = db.scalars(select(NotifyLog).order_by(NotifyLog.id.desc()).limit(min(limit, 200))).all()
    return [dict(id=r.id, channel=chans.get(r.channel_id) if r.channel_id else None, event=r.event,
                 event_text=notify.EVENTS.get(r.event, "测试" if r.event == "test" else r.event), title=r.title,
                 text=r.text, url=r.url, ok=r.ok, error=r.error, created_at=r.created_at) for r in rows]


# ---------------- 系统设置 ----------------
class SettingsIn(BaseModel):
    public_url: Optional[str] = None
    patrol_hours: Optional[float] = None
    dedupe_hours: Optional[float] = None
    alert_retention_days: Optional[int] = None
    log_retention_days: Optional[int] = None
    media_dir: Optional[str] = None        # 图片 / 视频保存目录（控制中心这台机器上的绝对路径），空 = 默认
    # 采集保护（services/guard.py）
    breaker_enabled: Optional[bool] = None
    breaker_accounts: Optional[int] = None
    breaker_window_minutes: Optional[int] = None
    breaker_pause_hours: Optional[float] = None
    active_hours: Optional[str] = None     # 「08:00-23:30」，空 = 不限
    ramp_days: Optional[int] = None        # 新账号逐步加额度的天数，0 = 关


@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    from server.services import media
    return {k: notify.get_setting(db, k) for k in notify.DEFAULTS} | {"media_dir_default": str(media.default_root())}


@router.put("/settings")
def put_settings(req: SettingsIn, db: Session = Depends(get_db)):
    if req.public_url is not None:
        if req.public_url and not req.public_url.startswith(("http://", "https://")):
            raise HTTPException(400, "访问地址要以 http:// 或 https:// 开头")
        notify.set_setting(db, "public_url", req.public_url.rstrip("/"))
    if req.patrol_hours is not None:
        if req.patrol_hours < 0 or req.patrol_hours > 168:
            raise HTTPException(400, "巡检间隔要在 0～168 小时之间（0 表示关闭）")
        notify.set_setting(db, "patrol_hours", req.patrol_hours)
        scheduler.reschedule_patrol(req.patrol_hours)
    if req.dedupe_hours is not None:
        notify.set_setting(db, "dedupe_hours", max(0.0, req.dedupe_hours))
    for key in ("alert_retention_days", "log_retention_days"):
        v = getattr(req, key)
        if v is not None:
            if not 1 <= v <= 3650:
                raise HTTPException(400, "保留天数要在 1～3650 之间")
            notify.set_setting(db, key, int(v))
    from server.services import guard
    if req.breaker_enabled is not None:
        notify.set_setting(db, "breaker_enabled", bool(req.breaker_enabled))
    for key, lo, hi, what in (("breaker_accounts", 1, 20, "熔断账号数"), ("breaker_window_minutes", 1, 1440, "熔断统计窗口（分钟）"),
                              ("breaker_pause_hours", 0.1, 72, "熔断暂停时长（小时）"), ("ramp_days", 0, 30, "新账号加额度天数")):
        v = getattr(req, key)
        if v is not None:
            if not lo <= v <= hi:
                raise HTTPException(400, f"{what}要在 {lo:g}～{hi:g} 之间")
            notify.set_setting(db, key, v)
    if req.active_hours is not None:
        try:
            win = guard.parse_window(req.active_hours)
        except ValueError as e:
            raise HTTPException(400, str(e))
        notify.set_setting(db, "active_hours", "" if not win else
                           f"{win[0] // 60:02d}:{win[0] % 60:02d}-{win[1] // 60:02d}:{win[1] % 60:02d}")
        guard.tick(db)                                     # 改了时段马上生效（停下 / 继续）
        db.commit()
    if req.media_dir is not None:
        from server.services import media
        try:
            media.set_root(db, req.media_dir)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if req.alert_retention_days is not None:              # 改短了立即清掉超期的
        alerts.cleanup(db, req.alert_retention_days)
        db.commit()
    return get_settings(db)


# ---------------- 定时预览 ----------------
@router.get("/cron/preview")
def cron_preview(expr: str, n: int = 3):
    """定时表达式接下来几次运行时间（按控制中心时区），给任务表单的定时选择器显示。"""
    from datetime import datetime
    try:
        trig = scheduler.make_trigger(expr.strip())
    except ValueError as e:
        return {"ok": False, "error": f"定时格式不对：{e}", "next": []}
    out, prev = [], None
    now = datetime.now(trig.timezone)
    for _ in range(max(1, min(n, 10))):
        t = trig.get_next_fire_time(prev, prev or now)
        if t is None:
            break
        out.append(t.isoformat())
        prev = t
    return {"ok": True, "next": out}


# ---------------- 告警记录 ----------------
def alert_dict(a: Alert, nodes: dict, tasks: dict) -> dict:
    return dict(id=a.id, created_at=a.created_at, level=a.level, category=a.category,
                category_text=alerts.CATEGORIES.get(a.category, a.category), platform=a.platform,
                platform_title=accounts.PLATFORM_TITLE.get(a.platform or "", a.platform), plugin=a.plugin,
                node_id=a.node_id, node_name=nodes.get(a.node_id), task_id=a.task_id, task_name=tasks.get(a.task_id),
                run_id=a.run_id, attempt_id=a.attempt_id, profile=a.profile, message=a.message, detail=a.detail)


def _alert_query(q, level, category, platform, run_id, task_id, hours, kw):
    if level:
        q = q.where(Alert.level == level)
    if category:
        q = q.where(Alert.category.in_(category.split(",")))
    if platform:
        q = q.where(Alert.platform == platform)
    if run_id:
        q = q.where(Alert.run_id == run_id)
    if task_id:
        q = q.where(Alert.task_id == task_id)
    if hours:
        q = q.where(Alert.created_at >= utcnow() - timedelta(hours=hours))
    if kw:
        q = q.where(Alert.message.like(f"%{kw}%"))
    return q


@router.get("/alerts")
def list_alerts(level: Optional[str] = None, category: Optional[str] = None, platform: Optional[str] = None,
                run_id: Optional[int] = None, task_id: Optional[int] = None, hours: Optional[float] = None,
                kw: Optional[str] = None, page: int = 1, size: int = 50, db: Session = Depends(get_db)):
    size = max(1, min(size, 200))
    base = _alert_query(select(Alert), level, category, platform, run_id, task_id, hours, kw)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(Alert.id.desc()).offset((max(page, 1) - 1) * size).limit(size)).all()
    tasks, nodes = _names(db)
    return {"total": total, "items": [alert_dict(a, nodes, tasks) for a in rows]}


@router.get("/alerts/summary")
def alert_summary(hours: Optional[float] = 24, platform: Optional[str] = None, run_id: Optional[int] = None,
                  task_id: Optional[int] = None, db: Session = Depends(get_db)):
    """按类型、平台统计条数（筛选条件同列表，不含类型 / 级别），供页面顶部的统计用。"""
    q = _alert_query(select(Alert.category, Alert.level, Alert.platform, func.count()), None, None, platform,
                     run_id, task_id, hours, None).group_by(Alert.category, Alert.level, Alert.platform)
    by_cat: dict = {}
    by_platform: dict = {}
    levels = {"warning": 0, "error": 0}
    for cat, level, plat, n in db.execute(q).all():
        by_cat[cat] = by_cat.get(cat, 0) + n
        by_platform[plat or ""] = by_platform.get(plat or "", 0) + n
        levels[level] = levels.get(level, 0) + n
    return {"categories": alerts.CATEGORIES, "by_category": by_cat, "by_platform": by_platform, "levels": levels,
            "retention_days": notify.get_setting(db, "alert_retention_days")}


@router.delete("/alerts")
def clear_alerts(db: Session = Depends(get_db)):
    from sqlalchemy import delete
    n = db.execute(delete(Alert)).rowcount
    db.commit()
    return {"deleted": n}
