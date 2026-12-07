"""插件管理：启停、插件包（上传 / 校验 / 存储）、下发到指定节点。

下发流程：管理员上传 zip → 选节点生成部署单 → 节点心跳领取 → 下载、校验 sha256、试导入 →
原子替换插件目录 → 回报结果并上报新 META。Agent 每次运行都在新子进程里加载插件，所以不用重启。
控制中心只做静态检查（解析 META，不执行插件代码）；真正的导入检查在节点上做。
"""
import ast
import hashlib
import io
import re
import stat
import zipfile
from datetime import timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.config import settings
from server.db import utcnow
from server.models import Node, PluginDeploy, PluginPackage, PluginSetting

MAX_ZIP = 20 * 1024 * 1024          # 上传包大小上限
MAX_UNZIPPED = 50 * 1024 * 1024     # 解压后总大小上限
MAX_FILES = 2000
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
VERSION_RE = re.compile(r"^[\w.+-]{1,32}$")
SKIP_PARTS = {"__pycache__", ".DS_Store", ".git"}
ACTIVE_DEPLOY = ("pending", "installing", "waiting")
STALE_INSTALL = timedelta(minutes=10)   # 安装中超过这么久没回报，重新下发


class PackageError(ValueError):
    pass


# ---------------- 启停 ----------------
def is_enabled(db: Session, name: str) -> bool:
    s = db.scalar(select(PluginSetting).where(PluginSetting.name == name))
    return s is None or bool(s.enabled)


def disabled_names(db: Session) -> set[str]:
    return set(db.scalars(select(PluginSetting.name).where(PluginSetting.enabled.is_(False))))


def set_enabled(db: Session, name: str, enabled: bool):
    s = db.scalar(select(PluginSetting).where(PluginSetting.name == name)) or PluginSetting(name=name)
    s.enabled = enabled
    db.add(s)
    db.commit()


# ---------------- 插件包 ----------------
def _read_meta(source: str) -> dict:
    """静态解析 plugin.py 里的 META = {...}（不执行代码）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise PackageError(f"plugin.py 有语法错误：第 {e.lineno} 行 {e.msg}")
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "META" for t in node.targets):
            try:
                meta = ast.literal_eval(node.value)
            except ValueError:
                raise PackageError("META 里只能写字面量（字符串、数字、列表、字典），不能有变量或函数调用")
            if not isinstance(meta, dict):
                raise PackageError("META 必须是字典")
            if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run" for n in tree.body):
                raise PackageError("plugin.py 里没有 run(ctx, params) 函数")
            return meta
    raise PackageError("plugin.py 里没有 META = {...}")


def normalize_zip(data: bytes) -> tuple[bytes, dict]:
    """校验并重新打包：去掉外层目录和缓存文件，返回 (规范化后的 zip, META)。"""
    if len(data) > MAX_ZIP:
        raise PackageError(f"插件包超过 {MAX_ZIP // 1024 // 1024}MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PackageError("不是有效的 zip 文件")
    files = []
    total = 0
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir():
            continue
        parts = name.split("/")
        if name.startswith("/") or ".." in parts or ":" in parts[0]:
            raise PackageError(f"包里有不安全的路径：{name}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise PackageError(f"包里不能有符号链接：{name}")
        if any(p in SKIP_PARTS for p in parts) or name.endswith(".pyc") or parts[-1].startswith("._"):
            continue
        total += info.file_size
        files.append((parts, info))
    if not files:
        raise PackageError("包是空的")
    if len(files) > MAX_FILES or total > MAX_UNZIPPED:
        raise PackageError("包里的文件太多或太大")
    # 允许两种结构：plugin.py 在根目录，或在唯一的一层目录下（如 echo/plugin.py）
    roots = {p[0] for p, _ in files}
    prefix = 1 if not any(p == ["plugin.py"] for p, _ in files) and len(roots) == 1 else 0
    entries = {"/".join(p[prefix:]): info for p, info in files if len(p) > prefix}
    if "plugin.py" not in entries:
        raise PackageError("包里找不到 plugin.py（应在根目录，或在唯一的一层目录下）")
    meta = _read_meta(zf.read(entries["plugin.py"]).decode("utf-8", "replace"))
    name, version = str(meta.get("name") or ""), str(meta.get("version") or "")
    if not NAME_RE.match(name):
        raise PackageError(f"META.name 「{name}」不合法：只能用小写字母、数字、下划线，且以字母开头")
    if not VERSION_RE.match(version):
        raise PackageError(f"META.version 「{version}」不合法")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(entries):
            z.writestr(path, zf.read(entries[path]))
    return out.getvalue(), meta


def save_package(db: Session, data: bytes, note: Optional[str]) -> PluginPackage:
    content, meta = normalize_zip(data)
    name, version = meta["name"], str(meta["version"])
    digest = hashlib.sha256(content).hexdigest()
    old = db.scalar(select(PluginPackage).where(PluginPackage.name == name, PluginPackage.version == version))
    if old is not None:
        if old.sha256 == digest:
            return old                     # 同一个包重复上传
        raise PackageError(f"{name} 已有版本 {version} 且内容不同：请先在 plugin.py 里把 META.version 改大")
    rel = f"plugins/{name}/{version}-{digest[:8]}.zip"
    path = settings.data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    pkg = PluginPackage(name=name, version=version, sha256=digest, size=len(content), path=rel, meta=meta,
                        note=(note or "").strip()[:255] or None)
    db.add(pkg)
    db.commit()
    return pkg


# ---------------- 下发 ----------------
def create_deploys(db: Session, pkg: PluginPackage, node_ids: list[int]) -> list[PluginDeploy]:
    out = []
    for nid in dict.fromkeys(int(n) for n in node_ids):
        node = db.get(Node, nid)
        if node is None:
            raise PackageError(f"节点 {nid} 不存在")
        # 同一节点同一插件只保留最新的一张未完成部署单
        for d in db.scalars(select(PluginDeploy).where(PluginDeploy.node_id == nid, PluginDeploy.name == pkg.name,
                                                       PluginDeploy.status.in_(("pending", "waiting")))):
            d.status, d.message, d.finished_at = "cancelled", "被更新的部署单取代", utcnow()
        d = PluginDeploy(package_id=pkg.id, node_id=nid, name=pkg.name, version=pkg.version, status="pending",
                         prev_version=str(((node.plugins or {}).get(pkg.name) or {}).get("version") or "") or None)
        db.add(d)
        out.append(d)
    db.commit()
    return out


def pending_for_node(db: Session, node: Node) -> list[dict]:
    """心跳时下发给节点的待安装列表。安装中但太久没回报的也重新下发。"""
    now = utcnow()
    rows = db.scalars(select(PluginDeploy).where(PluginDeploy.node_id == node.id,
                                                 PluginDeploy.status.in_(ACTIVE_DEPLOY))
                      .order_by(PluginDeploy.id)).all()
    out = []
    for d in rows:
        if d.status == "installing" and d.updated_at and now - d.updated_at < STALE_INSTALL:
            continue
        pkg = db.get(PluginPackage, d.package_id)
        if pkg is None:
            continue
        out.append(dict(deploy_id=d.id, name=d.name, version=d.version, sha256=pkg.sha256, size=pkg.size))
    return out


def report(db: Session, node: Node, d: PluginDeploy, status: str, message: Optional[str],
           meta: Optional[dict], prev_version: Optional[str]):
    if d.status in ("installed", "failed", "cancelled"):
        return                                   # 已结束：忽略迟到的回报
    if status not in ("installing", "waiting", "installed", "failed"):
        status = "failed"
    d.status, d.message = status, (message or "")[:2000] or None
    if prev_version:
        d.prev_version = prev_version[:32]
    if status in ("installed", "failed"):
        d.finished_at = utcnow()
    if status == "installed" and meta:
        plugins = dict(node.plugins or {})
        plugins[d.name] = meta
        node.plugins = plugins
    db.commit()
