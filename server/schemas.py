"""接口 DTO。"""
from typing import Any, Optional

from pydantic import BaseModel, Field


# ---------------- Agent 接口 ----------------
class RegisterReq(BaseModel):
    """节点注册：上报主机信息、能力、插件清单、槽位。"""
    hostname: str = ""
    os: str = ""
    capabilities: list[str] = []
    plugins: dict[str, dict] = {}
    slots: dict[str, int] = {}
    apps: list[dict] = []          # 已安装应用（仅 macOS）


class HeartbeatReq(BaseModel):
    """心跳：携带本节点正在执行的尝试 ID，用于续约。"""
    running: list[int] = []
    capabilities: Optional[list[str]] = None
    apps: Optional[list[dict]] = None   # 定期刷新已安装应用列表，不传则不更新
    plugins: Optional[dict[str, dict]] = None   # 插件清单有变化（如远程安装后）时上报


class HeartbeatResp(BaseModel):
    renewed: list[int]
    cancel: list[int]     # 需要取消（用户点了取消）
    invalid: list[int]    # 已失效（租约过期/被回收），节点应立即停止
    plugin_updates: list[dict] = []   # 待安装的插件 [{deploy_id, name, version, sha256, size}]


class DeployStatusReq(BaseModel):
    """节点回报插件安装进度。"""
    status: str = Field(description="installing / waiting / installed / failed")
    message: Optional[str] = None
    meta: Optional[dict[str, Any]] = None        # 安装成功后的新 META
    prev_version: Optional[str] = None


class ClaimReq(BaseModel):
    """领取：上报当前空闲槽位。"""
    free_slots: dict[str, int] = {}


class ClaimedAttempt(BaseModel):
    id: int
    run_id: int
    attempt_no: int
    plugin: str
    params: dict[str, Any]
    slot: str


class LogLine(BaseModel):
    level: str = "INFO"
    message: str


class LogsReq(BaseModel):
    lines: list[LogLine]


class ResultItemIn(BaseModel):
    """一条采集结果；item_key 在同平台同类型内唯一，用于去重。"""
    platform: str
    item_type: str
    item_key: str
    keyword: Optional[str] = None
    data: dict[str, Any]
    raw: Optional[Any] = None
    volatile: list[str] = []   # 易变字段（播放量、窗口标题等）：变了也不算「修改」


class ItemsReq(BaseModel):
    items: list[ResultItemIn]


class HumanReq(BaseModel):
    """等待人工处理（扫码、验证码）开始/结束。"""
    waiting: bool
    message: Optional[str] = None


class FinishReq(BaseModel):
    status: str = Field(description="success / failed / cancelled")
    error_type: Optional[str] = None
    error: Optional[str] = None
    complete: Optional[bool] = None            # 是否把范围完整采完（不传 = 未知，按没采完处理）
    incomplete_reason: Optional[str] = None
    output: Optional[dict[str, Any]] = None    # 插件 ctx.set_output 的结构化结果（如控件探查）


# ---------------- 管理接口 ----------------
class TaskIn(BaseModel):
    """创建/修改任务。"""
    name: str
    plugin: str
    params: dict[str, Any] = {}
    run_mode: str = "random"
    node_ids: list[int] = []
    priority: int = 0
    cron: Optional[str] = None
    collect_mode: str = "full"     # full 全量 / incremental 增量
    accounts: list[int] = []       # 媒体平台：只用这几个账号，空 = 全部可用账号
    enabled: bool = True


class NodeCreate(BaseModel):
    name: str


class RecipeIn(BaseModel):
    """创建/修改模板；definition 的结构见 server/recipes.py。"""
    name: str
    title: str
    definition: dict[str, Any]
    enabled: bool = True


class ProbeReq(BaseModel):
    """控件探查：在指定节点上对某个应用执行一次只读探查，同步等待结果。"""
    node_id: int
    op: str = "snapshot"
    bundle_id: str = ""               # Mac 节点：应用的 Bundle ID
    process: str = ""                 # Windows 节点：进程名，如 Weixin.exe
    also_processes: list[str] = []    # Windows 节点：这些进程的窗口也算这个应用的
    window: str = ""
    path: str = ""
    role: str = ""
    selector: dict[str, Any] = {}
    query: str = ""
    depth: int = 40
    max_nodes: int = 300
    manual_accessibility: bool = True
    timeout: int = 40                 # 最多等多少秒


class PluginToggleReq(BaseModel):
    enabled: bool


class PluginDeployReq(BaseModel):
    """把插件包下发到这些节点。"""
    package_id: int
    node_ids: list[int]


class RecipeTryReq(BaseModel):
    """试运行模板：填变量，可指定节点。"""
    vars: dict[str, Any] = {}
    node_id: Optional[int] = None
