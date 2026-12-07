"""数据模型（实体）。

调度相关表的拆分参考 Crawlab：任务定义 task、每次运行 run、待领取队列 task_queue 分开；
在此基础上增加 attempt（执行尝试 + 租约），用于失效回收、重试和拒收过期结果。
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column

from server.db import Base, utcnow

# MySQL 下用 LONGTEXT，避免正文超过 64KB
BigText = Text().with_variant(LONGTEXT(), "mysql")
# 主键：MySQL 用 BIGINT，SQLite 用 INTEGER（才能自增）
PK = BigInteger().with_variant(Integer(), "sqlite")


class Node(Base):
    """执行节点。令牌只保存哈希，明文仅在创建时展示一次。"""
    __tablename__ = "node"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)          # 禁用后不再领取任务
    status: Mapped[str] = mapped_column(String(16), default="offline")    # online / offline
    os: Mapped[Optional[str]] = mapped_column(String(32))
    hostname: Mapped[Optional[str]] = mapped_column(String(128))
    capabilities: Mapped[list] = mapped_column(JSON, default=list)        # 如 ["browser","nodejs","desktop_ax"]
    plugins: Mapped[dict] = mapped_column(JSON, default=dict)             # 插件名 -> META
    slots: Mapped[dict] = mapped_column(JSON, default=dict)               # {"browser":2,"desktop":1}
    apps: Mapped[Optional[list]] = mapped_column(JSON, default=list)      # 已安装应用 [{bundle_id,name,running}]
    last_heartbeat: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Task(Base):
    """任务定义：插件 + 参数 + 运行模式 + 可选 Cron。"""
    __tablename__ = "task"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128))
    plugin: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    run_mode: Mapped[str] = mapped_column(String(16), default="random")   # random / selected / all
    node_ids: Mapped[list] = mapped_column(JSON, default=list)            # selected 模式指定的节点
    priority: Mapped[int] = mapped_column(Integer, default=0)             # 越大越先执行
    cron: Mapped[Optional[str]] = mapped_column(String(64))               # 5 段 crontab，空表示不定时
    # 采集模式：full 全量（每轮从头翻到尾，能识别删除）/ incremental 增量（只采新内容，不判断删除）
    collect_mode: Mapped[Optional[str]] = mapped_column(String(16), default="full")
    hidden: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)   # 内置任务（如控件探查）：任务列表不显示
    accounts: Mapped[Optional[list]] = mapped_column(JSON, default=list)     # 媒体平台：只用这几个账号（account.id），空 = 全部
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Run(Base):
    """一次运行。一次运行可能有多次执行尝试（重试）。"""
    __tablename__ = "run"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")    # manual / cron
    pinned_node_id: Mapped[Optional[int]] = mapped_column(BigInteger)     # 指定节点（selected/all 展开）
    node_id: Mapped[Optional[int]] = mapped_column(BigInteger)            # 最近一次实际执行的节点
    plugin: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSON, default=dict)              # 运行时参数快照
    priority: Mapped[int] = mapped_column(Integer, default=0)
    required_caps: Mapped[list] = mapped_column(JSON, default=list)       # 插件要求的节点能力
    slot: Mapped[str] = mapped_column(String(16), default="browser")      # 占用的槽位类型
    # queued / running / waiting_human / success / failed / cancelled / paused（没号可用，带着断点等额度或登录恢复）
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    human_message: Mapped[Optional[str]] = mapped_column(String(255))     # 等待人工时的提示
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error_type: Mapped[Optional[str]] = mapped_column(String(32))
    error: Mapped[Optional[str]] = mapped_column(Text)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    # 是否把范围完整采完（插件上报）：只有完整采完的运行才判断删除、才能当下一轮的对比基准
    complete: Mapped[Optional[bool]] = mapped_column(Boolean)
    incomplete_reason: Mapped[Optional[str]] = mapped_column(String(255))
    # 变化统计 {added, updated, unchanged, restored, missing, removed, judged_delete}
    stats: Mapped[Optional[dict]] = mapped_column(JSON)
    kind: Mapped[Optional[str]] = mapped_column(String(16), default="collect")   # collect 采集 / probe 探查
    output: Mapped[Optional[dict]] = mapped_column(JSON)                         # 插件 ctx.set_output 的结果
    checkpoint: Mapped[Optional[dict]] = mapped_column(JSON)                     # 断点进度：插件 ctx.save_checkpoint 存，重试 / 换号 / 继续时读
    pause_reason: Mapped[Optional[str]] = mapped_column(String(16))              # 被熔断 / 采集时段叫停：停下后转「暂停」而不是「已取消」
    attempt_base: Mapped[Optional[int]] = mapped_column(Integer)                 # 最近一次「继续」时已有的尝试数：重试次数从这之后算
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class TaskQueue(Base):
    """待领取队列（参考 Crawlab TaskQueueItem）。入队插一行，被领取即删除。"""
    __tablename__ = "task_queue"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("run.id", ondelete="CASCADE"), unique=True)
    plugin: Mapped[str] = mapped_column(String(64))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    node_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)  # 空 = 任意节点
    required_caps: Mapped[list] = mapped_column(JSON, default=list)
    slot: Mapped[str] = mapped_column(String(16), default="browser")      # browser / desktop / none
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Attempt(Base):
    """执行尝试：节点领取时创建，靠心跳续约；租约过期即失效，其后续上传会被拒收。"""
    __tablename__ = "attempt"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("run.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[int] = mapped_column(BigInteger, index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    slot: Mapped[str] = mapped_column(String(16), default="browser")
    # running / success / failed / expired / cancelled
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime)
    profile: Mapped[Optional[str]] = mapped_column(String(64))            # 这次尝试用的账号（浏览器目录名），媒体平台才有
    error_type: Mapped[Optional[str]] = mapped_column(String(32))
    error: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class RunLog(Base):
    """执行日志（插件 stdout/stderr 与 ctx.log）。"""
    __tablename__ = "run_log"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    attempt_id: Mapped[int] = mapped_column(ForeignKey("attempt.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(BigInteger, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    level: Mapped[str] = mapped_column(String(8), default="INFO")
    message: Mapped[str] = mapped_column(Text)


class Artifact(Base):
    """执行附件：二维码、截图、控件树文本等。"""
    __tablename__ = "artifact"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    attempt_id: Mapped[int] = mapped_column(ForeignKey("attempt.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(BigInteger, index=True)
    kind: Mapped[str] = mapped_column(String(16))          # qrcode / screenshot / file
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(512))         # 相对 data_dir 的路径
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ResultItem(Base):
    """采集结果。按 (platform, item_type, item_key) 去重，重复采集只更新数据。"""
    __tablename__ = "result_item"
    __table_args__ = (
        UniqueConstraint("platform", "item_type", "item_key", name="uk_result_key"),
        Index("ix_result_last_run", "last_run_id"),
    )

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32))      # zhihu / mac_ax / echo
    item_type: Mapped[str] = mapped_column(String(32))     # content / comment / ax_text
    item_key: Mapped[str] = mapped_column(String(191))
    keyword: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    data: Mapped[dict] = mapped_column(JSON)               # 结构化字段
    raw: Mapped[Optional[dict]] = mapped_column(JSON)      # 原始数据，便于核对
    first_run_id: Mapped[int] = mapped_column(BigInteger)
    last_run_id: Mapped[int] = mapped_column(BigInteger)
    last_attempt_id: Mapped[int] = mapped_column(BigInteger)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    content_hash: Mapped[Optional[str]] = mapped_column(String(40))        # 内容指纹（不含易变字段）
    status: Mapped[Optional[str]] = mapped_column(String(16), default="active")  # active / missing / deleted
    changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)       # 内容最后一次变化的时间


class ResultScope(Base):
    """采集范围：同一范围的两轮完整采集才能对比出删除。

    范围 = 平台 + 来源（模板名或插件名）+ 类型 + 关键词；桌面应用的数据在各自电脑上，再加上节点。
    """
    __tablename__ = "result_scope"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    scope_key: Mapped[str] = mapped_column(String(191), unique=True)
    platform: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(64))
    item_type: Mapped[str] = mapped_column(String(32))
    keyword: Mapped[Optional[str]] = mapped_column(String(128))
    node_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    baseline_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)     # 最近一次完整采完的运行
    last_complete_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    item_count: Mapped[int] = mapped_column(Integer, default=0)            # 范围内现存（未删除）的条数
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ScopeMember(Base):
    """某条结果在某个范围里的状态。连续 N 轮完整采集都没出现才算删除。"""
    __tablename__ = "scope_member"
    __table_args__ = (
        UniqueConstraint("scope_id", "item_id", name="uk_scope_member"),
        Index("ix_scope_member_run", "scope_id", "last_run_id"),
    )

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    scope_id: Mapped[int] = mapped_column(ForeignKey("result_scope.id", ondelete="CASCADE"))
    item_id: Mapped[int] = mapped_column(ForeignKey("result_item.id", ondelete="CASCADE"), index=True)
    state: Mapped[str] = mapped_column(String(16), default="active")      # active / missing / deleted
    miss_count: Mapped[int] = mapped_column(Integer, default=0)           # 连续几轮完整采集没出现
    first_run_id: Mapped[int] = mapped_column(BigInteger)
    last_run_id: Mapped[int] = mapped_column(BigInteger)                  # 最近一次在这个范围里被采到


class ResultChange(Base):
    """每次运行的采集记录 + 变更日志。

    change：added 新增 / updated 修改 / unchanged 没变化 / restored 删除后又出现 /
            missing 疑似删除（完整采集中第一次没出现）/ removed 确认删除
    """
    __tablename__ = "result_change"
    __table_args__ = (Index("ix_result_change_run", "run_id", "change"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger)
    scope_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    item_id: Mapped[int] = mapped_column(ForeignKey("result_item.id", ondelete="CASCADE"), index=True)
    change: Mapped[str] = mapped_column(String(16))
    diff: Mapped[Optional[dict]] = mapped_column(JSON)                    # {字段: [旧值, 新值]}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AxRecipe(Base):
    """AX 模板：描述某个桌面应用「怎么点、怎么输、读哪里」，由 mac_ax_flow 插件执行。

    触发运行时把 definition 快照进 run.params["_recipe"]，运行中修改模板不影响已入队/在跑的运行。
    """
    __tablename__ = "ax_recipe"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)          # 英文标识，如 vscode-search-read
    title: Mapped[str] = mapped_column(String(128))                      # 中文名
    bundle_id: Mapped[str] = mapped_column(String(128))
    version: Mapped[int] = mapped_column(Integer, default=1)             # definition 每次变化 +1
    definition: Mapped[dict] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PluginSetting(Base):
    """插件在控制中心的设置：停用后不能新建任务，也不再触发运行。"""
    __tablename__ = "plugin_setting"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PluginPackage(Base):
    """上传到控制中心的插件包（zip），可下发到指定节点。同名同版本只能有一个。"""
    __tablename__ = "plugin_package"
    __table_args__ = (UniqueConstraint("name", "version", name="uk_plugin_package"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(512))                  # 相对 data_dir
    meta: Mapped[Optional[dict]] = mapped_column(JSON)              # 从 plugin.py 静态解析出的 META
    note: Mapped[Optional[str]] = mapped_column(String(255))        # 更新说明
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PluginDeploy(Base):
    """部署单：把某个插件包安装到某个节点。节点心跳时领取，装完回报结果。

    status：pending 待领取 / installing 安装中 / waiting 等运行结束 / installed 成功 / failed 失败 / cancelled 已取消
    """
    __tablename__ = "plugin_deploy"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("plugin_package.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    message: Mapped[Optional[str]] = mapped_column(Text)
    prev_version: Mapped[Optional[str]] = mapped_column(String(32))  # 安装前节点上的版本
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


# ---------------- 媒体平台专用表（参考 MediaCrawler：每个平台一张内容表 + 一张评论表） ----------------
# 写入路径：插件 ctx.save_items → 通用表 result_item（去重、变化识别）→ 同步写这里（展示、查询、导出）。
# 评论用 content_id 关联内容、parent_comment_id 关联父评论，不建外键；add_ts / last_modify_ts 为毫秒时间戳。
class ZhihuContent(Base):
    """知乎内容：回答 / 文章 / 视频。"""
    __tablename__ = "zhihu_content"
    __table_args__ = (Index("ix_zhihu_content_kw", "source_keyword"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    content_id: Mapped[str] = mapped_column(String(64), unique=True)
    content_type: Mapped[Optional[str]] = mapped_column(String(16))          # answer / article / zvideo
    title: Mapped[Optional[str]] = mapped_column(String(512))
    desc: Mapped[Optional[str]] = mapped_column(Text)
    content_text: Mapped[Optional[str]] = mapped_column(BigText)
    content_url: Mapped[Optional[str]] = mapped_column(String(512))
    question_id: Mapped[Optional[str]] = mapped_column(String(64))
    created_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 发布时间（秒）
    updated_time: Mapped[Optional[int]] = mapped_column(BigInteger)
    voteup_count: Mapped[Optional[int]] = mapped_column(Integer)
    favorites_count: Mapped[Optional[int]] = mapped_column(Integer)
    thanks_count: Mapped[Optional[int]] = mapped_column(Integer)             # 回答：感谢；文章：喜欢
    comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    visits_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    author_name: Mapped[Optional[str]] = mapped_column(String(128))
    author_url: Mapped[Optional[str]] = mapped_column(String(255))
    author_headline: Mapped[Optional[str]] = mapped_column(String(512))
    author_followers: Mapped[Optional[int]] = mapped_column(Integer)
    author_avatar: Mapped[Optional[str]] = mapped_column(String(512))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    source_keyword: Mapped[Optional[str]] = mapped_column(String(128))
    status: Mapped[Optional[str]] = mapped_column(String(16), default="active")   # 跟通用表的变化识别同步
    result_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    first_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_run_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    add_ts: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_modify_ts: Mapped[Optional[int]] = mapped_column(BigInteger)


class ZhihuComment(Base):
    """知乎评论：一级评论 parent_comment_id 为空，子评论指向父评论。评论者昵称脱敏。"""
    __tablename__ = "zhihu_comment"
    __table_args__ = (Index("ix_zhihu_comment_content", "content_id", "like_count"),
                      Index("ix_zhihu_comment_root", "root_comment_id"))

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    content_id: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[Optional[str]] = mapped_column(String(16))
    parent_comment_id: Mapped[Optional[str]] = mapped_column(String(64))      # 回复的评论
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64))        # 所属一级评论，一级评论为空
    content: Mapped[Optional[str]] = mapped_column(Text)
    publish_time: Mapped[Optional[int]] = mapped_column(BigInteger)
    like_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    dislike_count: Mapped[Optional[int]] = mapped_column(Integer)
    sub_comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    user_nickname: Mapped[Optional[str]] = mapped_column(String(128))         # 脱敏昵称
    user_name: Mapped[Optional[str]] = mapped_column(String(128))             # 昵称
    user_avatar: Mapped[Optional[str]] = mapped_column(String(512))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    source_keyword: Mapped[Optional[str]] = mapped_column(String(128))
    status: Mapped[Optional[str]] = mapped_column(String(16), default="active")
    result_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    first_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_run_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    add_ts: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_modify_ts: Mapped[Optional[int]] = mapped_column(BigInteger)


class _MediaRowMixin:
    """媒体平台专用表的公共列：关键词、状态（跟通用表的变化识别同步）、关联通用表、运行号、入库 / 更新时间（毫秒）。"""
    source_keyword: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    status: Mapped[Optional[str]] = mapped_column(String(16), default="active")
    result_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    first_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_run_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    add_ts: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_modify_ts: Mapped[Optional[int]] = mapped_column(BigInteger)


class DouyinAweme(_MediaRowMixin, Base):
    """抖音作品（视频 / 图文），列名参考 MediaCrawler 的 douyin_aweme。"""
    __tablename__ = "douyin_aweme"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    aweme_id: Mapped[str] = mapped_column(String(64), unique=True)
    aweme_type: Mapped[Optional[str]] = mapped_column(String(16))          # video 视频 / note 图文 / article 文章（长文）
    title: Mapped[Optional[str]] = mapped_column(String(512))
    desc: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 发布时间（秒）
    aweme_url: Mapped[Optional[str]] = mapped_column(String(255))
    cover_url: Mapped[Optional[str]] = mapped_column(String(1024))
    video_download_url: Mapped[Optional[str]] = mapped_column(Text)
    note_download_url: Mapped[Optional[str]] = mapped_column(Text)          # 图文作品的图片，逗号分隔
    duration: Mapped[Optional[int]] = mapped_column(Integer)                # 视频时长（毫秒）
    tags: Mapped[Optional[str]] = mapped_column(String(512))                # 话题，逗号分隔
    liked_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    collected_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    comment_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    share_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    sec_uid: Mapped[Optional[str]] = mapped_column(String(128))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_signature: Mapped[Optional[str]] = mapped_column(String(512))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    follower_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    music_url: Mapped[Optional[str]] = mapped_column(Text)                  # 背景音乐地址（会过期）
    article: Mapped[Optional[str]] = mapped_column(Text)                    # 文章（长文，aweme_type 163）的正文 markdown
    # 下载到控制中心的本地副本（/media/… 地址，图片逗号分隔）：平台的图片 / 视频地址会过期，结果页优先显示这几列
    cover_local: Mapped[Optional[str]] = mapped_column(String(512))
    images_local: Mapped[Optional[str]] = mapped_column(Text)
    video_local: Mapped[Optional[str]] = mapped_column(String(512))


class DouyinAwemeComment(_MediaRowMixin, Base):
    """抖音评论：aweme_id 关联作品，root_comment_id 指向所属一级评论（一级评论为空）。"""
    __tablename__ = "douyin_aweme_comment"
    __table_args__ = (Index("ix_dy_comment_aweme", "aweme_id", "like_count"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    aweme_id: Mapped[str] = mapped_column(String(64))
    parent_comment_id: Mapped[Optional[str]] = mapped_column(String(64))
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    content: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)
    like_count: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    sub_comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    pictures: Mapped[Optional[str]] = mapped_column(Text)
    sec_uid: Mapped[Optional[str]] = mapped_column(String(128))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))


class XhsNote(_MediaRowMixin, Base):
    """小红书笔记，列名参考 MediaCrawler 的 xhs_note。"""
    __tablename__ = "xhs_note"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    note_id: Mapped[str] = mapped_column(String(64), unique=True)
    type: Mapped[Optional[str]] = mapped_column(String(16))                 # normal 图文 / video 视频
    title: Mapped[Optional[str]] = mapped_column(String(512))
    desc: Mapped[Optional[str]] = mapped_column(Text)
    time: Mapped[Optional[int]] = mapped_column(BigInteger)                 # 发布时间（毫秒）
    last_update_time: Mapped[Optional[int]] = mapped_column(BigInteger)
    note_url: Mapped[Optional[str]] = mapped_column(String(512))
    xsec_token: Mapped[Optional[str]] = mapped_column(String(255))
    cover_url: Mapped[Optional[str]] = mapped_column(String(1024))
    image_list: Mapped[Optional[str]] = mapped_column(Text)                 # 图片，逗号分隔
    video_url: Mapped[Optional[str]] = mapped_column(Text)
    tag_list: Mapped[Optional[str]] = mapped_column(String(512))            # 话题，逗号分隔
    liked_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    collected_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    comment_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    share_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    user_id: Mapped[Optional[str]] = mapped_column(String(64))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    # 下载到控制中心的本地副本（/media/… 地址，图片逗号分隔）：平台的图片 / 视频地址会过期，结果页优先显示这几列
    cover_local: Mapped[Optional[str]] = mapped_column(String(512))
    images_local: Mapped[Optional[str]] = mapped_column(Text)
    video_local: Mapped[Optional[str]] = mapped_column(String(512))


class XhsNoteComment(_MediaRowMixin, Base):
    """小红书评论：note_id 关联笔记，root_comment_id 指向所属一级评论（一级评论为空）。"""
    __tablename__ = "xhs_note_comment"
    __table_args__ = (Index("ix_xhs_comment_note", "note_id", "like_count"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    note_id: Mapped[str] = mapped_column(String(64))
    parent_comment_id: Mapped[Optional[str]] = mapped_column(String(64))
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    content: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 毫秒
    like_count: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    sub_comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    pictures: Mapped[Optional[str]] = mapped_column(Text)
    user_id: Mapped[Optional[str]] = mapped_column(String(64))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))


class BiliVideo(_MediaRowMixin, Base):
    """B 站视频，列名参考 MediaCrawler 的 bilibili_video（UP 主昵称、头像、主页保留，和抖音 / 小红书一致）。"""
    __tablename__ = "bilibili_video"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    video_id: Mapped[str] = mapped_column(String(64), unique=True)          # aid
    bvid: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    video_type: Mapped[Optional[str]] = mapped_column(String(16))           # video
    title: Mapped[Optional[str]] = mapped_column(String(512))
    desc: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 发布时间（秒）
    duration: Mapped[Optional[int]] = mapped_column(Integer)                # 时长（秒）
    video_url: Mapped[Optional[str]] = mapped_column(String(255))
    cover_url: Mapped[Optional[str]] = mapped_column(String(1024))
    tags: Mapped[Optional[str]] = mapped_column(String(512))
    tname: Mapped[Optional[str]] = mapped_column(String(64))                # 分区
    play_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    danmaku_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    liked_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    coin_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    favorite_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    share_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    comment_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    user_id: Mapped[Optional[str]] = mapped_column(String(32))              # mid
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    follower_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    cover_local: Mapped[Optional[str]] = mapped_column(String(512))
    images_local: Mapped[Optional[str]] = mapped_column(Text)
    video_local: Mapped[Optional[str]] = mapped_column(String(512))


class BiliVideoComment(_MediaRowMixin, Base):
    """B 站评论：video_id（aid）关联视频，root_comment_id 指向所属一级评论（一级评论为空）。"""
    __tablename__ = "bilibili_video_comment"
    __table_args__ = (Index("ix_bili_comment_video", "video_id", "like_count"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    video_id: Mapped[str] = mapped_column(String(64))
    parent_comment_id: Mapped[Optional[str]] = mapped_column(String(64))
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    content: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 秒
    like_count: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    sub_comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    pictures: Mapped[Optional[str]] = mapped_column(Text)
    user_id: Mapped[Optional[str]] = mapped_column(String(32))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))


class WeiboNote(_MediaRowMixin, Base):
    """微博，列名参考 MediaCrawler 的 weibo_note（博主昵称、头像、主页保留）。"""
    __tablename__ = "weibo_note"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    note_id: Mapped[str] = mapped_column(String(64), unique=True)           # mid
    bid: Mapped[Optional[str]] = mapped_column(String(32))
    note_type: Mapped[Optional[str]] = mapped_column(String(16))            # text 文字 / image 图片 / video 视频
    title: Mapped[Optional[str]] = mapped_column(String(512))               # 正文前 100 字，方便列表展示
    content: Mapped[Optional[str]] = mapped_column(Text)                    # 正文（长微博取全文）
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 秒
    note_url: Mapped[Optional[str]] = mapped_column(String(255))
    cover_url: Mapped[Optional[str]] = mapped_column(String(1024))
    image_list: Mapped[Optional[str]] = mapped_column(Text)                 # 图片，逗号分隔
    video_url: Mapped[Optional[str]] = mapped_column(Text)
    topics: Mapped[Optional[str]] = mapped_column(String(512))              # 话题，逗号分隔
    liked_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    comment_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    share_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    source: Mapped[Optional[str]] = mapped_column(String(128))              # 发布客户端
    user_id: Mapped[Optional[str]] = mapped_column(String(32))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    follower_count: Mapped[Optional[int]] = mapped_column(BigInteger)
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))
    cover_local: Mapped[Optional[str]] = mapped_column(String(512))
    images_local: Mapped[Optional[str]] = mapped_column(Text)
    video_local: Mapped[Optional[str]] = mapped_column(String(512))


class WeiboNoteComment(_MediaRowMixin, Base):
    """微博评论：note_id 关联微博，root_comment_id 指向所属一级评论（一级评论为空）。"""
    __tablename__ = "weibo_note_comment"
    __table_args__ = (Index("ix_weibo_comment_note", "note_id", "like_count"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    note_id: Mapped[str] = mapped_column(String(64))
    parent_comment_id: Mapped[Optional[str]] = mapped_column(String(64))
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    content: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 秒
    like_count: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    sub_comment_count: Mapped[Optional[int]] = mapped_column(Integer)
    ip_location: Mapped[Optional[str]] = mapped_column(String(64))
    pictures: Mapped[Optional[str]] = mapped_column(Text)
    user_id: Mapped[Optional[str]] = mapped_column(String(32))
    nickname: Mapped[Optional[str]] = mapped_column(String(128))
    avatar: Mapped[Optional[str]] = mapped_column(String(1024))
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    creator_hash: Mapped[Optional[str]] = mapped_column(String(32))


class WechatArticle(_MediaRowMixin, Base):
    """微信公众号文章。article_id = biz_mid_idx（公众号 + 群发 + 第几篇），同一篇文章换链接也不变。"""
    __tablename__ = "wechat_article"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    article_id: Mapped[str] = mapped_column(String(96), unique=True)
    biz: Mapped[Optional[str]] = mapped_column(String(48), index=True)      # 公众号的 __biz
    mid: Mapped[Optional[str]] = mapped_column(String(32))
    idx: Mapped[Optional[int]] = mapped_column(Integer)                     # 一次群发里的第几篇
    article_type: Mapped[Optional[str]] = mapped_column(String(16))         # article 图文 / image 图片 / video 视频 / audio 音频 / text 文字
    title: Mapped[Optional[str]] = mapped_column(String(512))
    digest: Mapped[Optional[str]] = mapped_column(Text)                     # 摘要
    content: Mapped[Optional[str]] = mapped_column(BigText)                 # 正文（纯文字）
    content_html: Mapped[Optional[str]] = mapped_column(BigText)            # 正文原样 HTML（清洗过：去脚本，图片换成真实地址）
    author: Mapped[Optional[str]] = mapped_column(String(128))              # 文章署名的作者
    account_name: Mapped[Optional[str]] = mapped_column(String(128))        # 公众号名称
    account_avatar: Mapped[Optional[str]] = mapped_column(String(1024))     # 公众号头像
    avatar_local: Mapped[Optional[str]] = mapped_column(String(512))        # 公众号头像（本地副本）
    cover_url: Mapped[Optional[str]] = mapped_column(String(1024))
    image_list: Mapped[Optional[str]] = mapped_column(BigText)              # 正文里的图片，逗号分隔
    article_url: Mapped[Optional[str]] = mapped_column(String(512))
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 发布时间（秒）
    cover_local: Mapped[Optional[str]] = mapped_column(String(512))
    images_local: Mapped[Optional[str]] = mapped_column(Text)


class WechatArticleComment(_MediaRowMixin, Base):
    """公众号文章评论。第一版不采评论，这张表先空着（平台存储的查询和导出需要有评论表）。"""
    __tablename__ = "wechat_article_comment"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    comment_id: Mapped[str] = mapped_column(String(64), unique=True)
    article_id: Mapped[str] = mapped_column(String(96), index=True)
    root_comment_id: Mapped[Optional[str]] = mapped_column(String(64))
    content: Mapped[Optional[str]] = mapped_column(Text)
    create_time: Mapped[Optional[int]] = mapped_column(BigInteger)          # 秒
    like_count: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    nickname: Mapped[Optional[str]] = mapped_column(String(128))


# ---------------- 账号与通知 ----------------
class Account(Base):
    """平台账号：节点 + 平台 + 浏览器目录 = 一个登录态（参考 MediaCrawler Pro 账号池 / Crawlee SessionPool 的思路，
    目前每个节点每个平台一个，profile 字段为以后多账号轮换留位置）。

    status：unknown 未检查 / active 有效 / expired 已失效 / verify 需要验证 / risk 被风控
    """
    __tablename__ = "account"
    __table_args__ = (UniqueConstraint("node_id", "platform", "profile", name="uk_account"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(BigInteger, index=True)
    platform: Mapped[str] = mapped_column(String(32))                  # zhihu / douyin / xhs
    plugin: Mapped[str] = mapped_column(String(64))                    # 负责这个平台的插件
    profile: Mapped[str] = mapped_column(String(64), default="")       # 浏览器目录名，默认等于平台
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    user_name: Mapped[Optional[str]] = mapped_column(String(128))      # 登录的是谁
    user_url: Mapped[Optional[str]] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)       # 停用后不再巡检
    today_requests: Mapped[Optional[int]] = mapped_column(Integer)     # 节点上报的今日请求数
    requests_date: Mapped[Optional[str]] = mapped_column(String(10))   # 上面这个数是哪天的（过了 0 点就当 0）
    daily_limit: Mapped[Optional[int]] = mapped_column(Integer)        # 这个账号每天最多请求多少次；空 = 用插件默认值
    last_check_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_run_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    message: Mapped[Optional[str]] = mapped_column(String(512))        # 最近一次失败原因
    fail_streak: Mapped[int] = mapped_column(Integer, default=0)       # 连续检查 / 运行失败次数
    first_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime)    # 第一次登录有效（新账号逐步加额度用；老账号为空）
    exhausted_date: Mapped[Optional[str]] = mapped_column(String(10))  # 哪天的额度用完了（YYYY-MM-DD，节点本地日期）
    # 平台限频（如微信 200013）：冷却到这个时间（UTC）前不挑这个号，到点自动继续暂停的运行；
    # 连着被限一次就加一档（24 / 48 / 72 小时），用这个号采集成功一次后清零
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    cooldown_level: Mapped[Optional[int]] = mapped_column(Integer)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # 绑定的代理（http://用户名:密码@IP:端口 / socks5://IP:端口）：这个号的浏览器和接口请求都走它；空 = 直连
    proxy: Mapped[Optional[str]] = mapped_column(String(512))
    proxy_error: Mapped[Optional[str]] = mapped_column(String(512))   # 代理连不上的原因；有值时这个号不会被挑中，改代理后清空
    cookie_import: Mapped[Optional[str]] = mapped_column(Text)        # 待导入的 Cookie：只在领取导入运行时下发一次，下发后立即清空
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NotifyChannel(Base):
    """通知渠道：企业微信 / 飞书 / 钉钉机器人、Bark、通用 Webhook。events 为订阅的事件，空 = 全部。"""
    __tablename__ = "notify_channel"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(16))                      # wecom / feishu / dingtalk / bark / webhook
    url: Mapped[str] = mapped_column(String(512))
    secret: Mapped[Optional[str]] = mapped_column(String(255))         # 飞书 / 钉钉加签密钥
    events: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NotifyLog(Base):
    """通知发送记录（含去重跳过的不记）。"""
    __tablename__ = "notify_log"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    channel_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    event: Mapped[str] = mapped_column(String(32))
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(191), index=True)
    title: Mapped[str] = mapped_column(String(255))
    text: Mapped[Optional[str]] = mapped_column(Text)
    url: Mapped[Optional[str]] = mapped_column(String(512))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[Optional[str]] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Setting(Base):
    """可在页面上修改的系统设置（键值）。"""
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Optional[dict]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ContentFetch(Base):
    """内容最近一次被采的时间（跨任务），给插件「最近采过的跳过」用：几个任务搜到同一条，只请求一次详情和评论。"""
    __tablename__ = "content_fetch"
    __table_args__ = (UniqueConstraint("platform", "item_key", name="uk_content_fetch"),)

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32))
    item_key: Mapped[str] = mapped_column(String(191))
    saved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)       # 内容本身（详情）最近一次采到
    comments_at: Mapped[Optional[datetime]] = mapped_column(DateTime)    # 评论最近一次抓完


class Alert(Base):
    """告警记录：运行中调第三方平台时的异常（被拦截、验证码、接口报错、签名失效、额度用完、进程崩溃……），方便排查。

    插件用 ctx.alert() 上报；运行失败、租约过期、没有可用账号、账号失效时控制中心自动记。按「系统设置」里的天数自动清理。
    """
    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(8), default="warning")            # warning / error
    category: Mapped[str] = mapped_column(String(32), index=True)              # 见 services/alerts.CATEGORIES
    platform: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    plugin: Mapped[Optional[str]] = mapped_column(String(64))
    node_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    task_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    run_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    attempt_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    profile: Mapped[Optional[str]] = mapped_column(String(64))                 # 用的哪个账号（浏览器目录名）
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[Optional[dict]] = mapped_column(JSON)                       # 接口地址、状态码、响应片段等
