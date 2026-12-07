<div align="center">

# CrawlHub

**把多台机器上的采集任务，放到一个工作台里管理。**

任务调度 · 浏览器采集 · 桌面自动化 · 远程人工验证 · 结构化结果

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](requirements-server.txt)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)](server/)
[![React 18](https://img.shields.io/badge/Web-React%2018-149ECA?logo=react&logoColor=white)](web/)
[![Agent Platforms](https://img.shields.io/badge/Agent-Linux%20%7C%20macOS%20%7C%20Windows-7C5CFC)](#支持的平台)

[快速开始](#快速开始) · [界面预览](#界面预览) · [使用指南](docs/usage.md) · [反馈问题](https://github.com/muluofeng/CrawlHub/issues)

</div>

---

CrawlHub 是面向个人研究与小规模多机任务的分布式采集平台。控制中心管理任务、节点、账号和结果，Agent 在各自的机器上执行浏览器采集或桌面操作。你可以在网页中创建定时任务、查看实时日志、远程扫码登录，以及筛选和导出采集结果。

适合需要统一管理几台执行机器、持续跟踪内容更新，或把重复的桌面读取流程写成模板的场景。

> **使用范围**：部分平台插件移植自 MediaCrawler，受其非商业学习使用许可约束。使用前请阅读[第三方代码与许可](#第三方代码与许可)。

## 核心能力

| 能力 | 可以做什么 |
| --- | --- |
| **统一调度** | 手动运行或设置 Cron，按节点能力、优先级和空闲槽位派发任务 |
| **多平台采集** | 使用内置插件采集内容与评论，按平台支持的方式搜索关键词、访问主页或读取指定内容 |
| **跨系统执行** | 浏览器插件运行于 Linux、macOS、Windows；桌面模板分别使用 macOS AX 或 Windows UI Automation |
| **远程处理** | 在运行详情中查看日志和二维码，通过远程处理面板人工完成浏览器验证 |
| **持续采集** | 利用断点、最近采集记录和账号额度减少重复工作；记录新增、修改等结果变化 |
| **结果管理** | 按平台筛选内容、查看正文和评论，导出 CSV、JSON 或平台专用 Excel，按需保存图片与视频 |
| **日志与告警** | 查看节点心跳、运行记录和告警，配置企业微信、飞书、钉钉、Bark 或通用 Webhook 通知 |
| **插件与模板扩展** | 用 Python 编写插件，用 JSON 描述桌面操作步骤；可向允许更新的节点下发插件包 |

## 界面预览

### 采集结果

在同一个工作台中浏览不同平台的内容，查看互动指标、正文和评论，并按条件导出。

![CrawlHub 采集结果](docs/screenshots/results.png)

<details>
<summary><strong>执行节点：查看在线状态、系统能力与运行槽位</strong></summary>

![CrawlHub 执行节点管理](docs/screenshots/nodes.png)

</details>

<details>
<summary><strong>插件管理：查看版本分布、上传插件包并下发更新</strong></summary>

![CrawlHub 插件管理](docs/screenshots/plugins.png)

</details>

## 支持的平台

### 浏览器采集

| 平台 | 插件 | 采集入口 | 主要结果 | 额外要求 |
| --- | --- | --- | --- | --- |
| 知乎 | `zhihu_search` | 关键词 / 用户主页 / 指定内容 | 回答、文章、评论 | Node.js |
| 抖音 | `douyin_search` | 关键词 / 账号主页 / 指定作品 | 视频、图文、文章、评论 | Node.js |
| 小红书 | `xhs_search` | 关键词 / 博主主页 / 指定笔记 | 笔记、评论 | 链接及登录要求见使用指南 |
| B站 | `bili_search` | 关键词 / UP主主页 / 指定视频 | 视频信息、评论 | 登录或插件支持的游客模式 |
| 微博 | `weibo_search` | 关键词 / 博主主页 / 指定微博 | 微博正文、评论 | 登录或插件支持的游客模式 |
| 微信公众号 | `wechat_search` | 公众号文章 / 指定文章 | 标题、正文、封面、图片 | 公众号列表需登录公众平台后台 |

浏览器插件依赖 Playwright Chromium；各平台可用的字段、登录方式和限制有所不同，详见[平台插件说明](docs/usage.md#插件)。

### 桌面与辅助工具

| 插件 | 运行环境 | 用途 |
| --- | --- | --- |
| `mac_ax_flow` / `ax_probe` | macOS | 执行桌面操作模板 / 探查辅助功能控件树 |
| `win_uia_flow` / `uia_probe` | Windows | 执行桌面操作模板 / 探查 UI Automation 控件树 |
| `echo` | 各系统 | 验证任务领取、日志与结果写入流程 |
| `remote_demo` | 安装 Chromium 的节点 | 使用本地演示页验证远程人工操作流程 |

仓库提供[微信搜公众号](recipes/wechat-sousou-account.json)与[公众号文章采集](recipes/wechat-gzh-articles.json)两个 Windows 桌面模板示例。

## 快速开始

以下为 **macOS / Linux 单机体验**流程。先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)；使用抖音、知乎插件还需让 Node.js 在 Agent 的 `PATH` 中可用。Windows 节点安装步骤见[使用指南](docs/usage.md#windows-节点)。

### 1. 获取项目并安装依赖

```bash
git clone https://github.com/muluofeng/CrawlHub.git
cd CrawlHub

uv venv -p 3.11 .venv
uv pip install -p .venv/bin/python -r requirements-server.txt -r requirements-agent.txt
.venv/bin/python -m playwright install chromium
```

Linux 若缺少 Chromium 系统依赖或中文字体，可使用[Linux 节点安装脚本](docs/usage.md#linux-节点)。

仓库已包含前端构建产物，首次体验可直接启动。修改前端源码时，再执行[开发指南](#本地开发)中的构建步骤。

### 2. 配置控制中心

在仓库根目录新建 `.env`；已有配置时直接编辑。将下面两项替换为自己的强密码和随机密钥：

```dotenv
CRAWLHUB_ADMIN_PASSWORD=replace-with-your-strong-password
CRAWLHUB_SECRET_KEY=replace-with-a-long-random-secret
```

可运行 `.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成随机值。

不设置 `CRAWLHUB_DATABASE_URL` 时，程序使用本地 SQLite，并在启动时创建 `data/crawlhub.db` 和所需表，**无需导入 SQL 文件**。如果复制了 [.env.example](.env.example)，本地体验时请删除或注释其中的 MySQL 连接行。

### 3. 启动控制中心

```bash
.venv/bin/python -m server.main --host 127.0.0.1 --port 9300
```

打开 **<http://localhost:9300>**，用 `.env` 中配置的管理员密码登录。

| 地址 | 用途 |
| --- | --- |
| <http://localhost:9300> | 管理工作台 |
| <http://localhost:9300/docs> | OpenAPI 交互文档 |
| <http://localhost:9300/healthz> | 服务存活检查 |

控制中心使用进程内调度器与 WebSocket 转发，**只能以单进程运行**。

### 4. 注册并启动 Agent

在工作台的「节点」页新建节点，复制生成的节点令牌。首次配置时：

```bash
cp agent/.env.example agent/.env
```

编辑 `agent/.env`，填写地址与刚生成的令牌：

```dotenv
CRAWLHUB_AGENT_SERVER=http://127.0.0.1:9300
CRAWLHUB_AGENT_TOKEN=replace-with-the-generated-node-token
```

在另一个终端进入仓库根目录，启动 Agent：

```bash
.venv/bin/python -m agent.main
```

节点显示「在线」后，即可派发任务。平台账号的扫码登录和验证在任务运行详情页处理。

### 5. 运行第一个任务

1. 进入「任务」，新建任务并选择 **调度测试（`echo`）**。
2. 保留默认参数，选择在线节点，点击运行。
3. 在运行详情中确认日志与成功状态，在「采集结果 → 通用结果」查看生成的 3 条数据。
4. 再按需创建平台采集任务，设置采集范围、账号与数量上限。

`echo` 不访问第三方平台，适合先确认控制中心、Agent 和结果存储之间的流程。

## 工作方式

```mermaid
flowchart TB
    UI[Web 工作台] -->|任务、账号与结果管理| Center[控制中心 · FastAPI]
    Center <--> DB[(SQLite / MySQL 8)]
    subgraph Agents[执行节点]
        Linux[Linux Agent]
        Mac[macOS Agent]
        Windows[Windows Agent]
    end
    Linux -->|心跳、领取任务、上传结果| Center
    Mac -->|心跳、领取任务、上传结果| Center
    Windows -->|心跳、领取任务、上传结果| Center
```

- **控制中心**保存任务配置、运行记录和采集结果，负责调度、租约回收、告警与通知。
- **Agent 主动连接**控制中心，按能力领取任务，每次执行运行于独立子进程；节点无需为调度额外开放入站端口。
- **登录态留在节点本机**，平台结果与按需下载的媒体文件汇集到控制中心。

需要了解重试、互斥、断点和删除识别规则时，参见[调度机制](docs/usage.md#调度机制)与[变化识别](docs/usage.md#采集结果的变化识别)。

## 配置说明

控制中心读取根目录 `.env`，Agent 读取 `agent/.env`。完整配置以 [server/config.py](server/config.py)、[agent/config.py](agent/config.py) 和两份 `.env.example` 为准。

| 位置 | 配置项 | 说明 |
| --- | --- | --- |
| 控制中心 | `CRAWLHUB_ADMIN_PASSWORD` | 工作台密码，也用于管理 API 的 `X-Admin-Token` |
| 控制中心 | `CRAWLHUB_SECRET_KEY` | Session 签名密钥，应配置为长随机值 |
| 控制中心 | `CRAWLHUB_DATABASE_URL` | 默认 SQLite；多节点部署建议使用 MySQL 8 |
| Agent | `CRAWLHUB_AGENT_SERVER` | Agent 能访问的控制中心地址 |
| Agent | `CRAWLHUB_AGENT_TOKEN` | 在「节点」页生成的独立节点令牌 |
| Agent | `CRAWLHUB_AGENT_HEADLESS` | 默认 `true`；二维码与人工验证可在工作台处理 |
| Agent | `CRAWLHUB_AGENT_SLOTS_BROWSER` / `CRAWLHUB_AGENT_SLOTS_DESKTOP` | 默认分别为 `2` / `1` |
| Agent | `CRAWLHUB_AGENT_REMOTE_PLUGINS` | 默认 `off`；可选 `update` 或 `all`，允许接收插件更新 |

### 多节点部署

1. 在控制中心的 `.env` 配置已创建的 MySQL 8 数据库，格式参考 [.env.example](.env.example)；应用启动时创建表。
2. 启动控制中心时改用 `--host 0.0.0.0`，并为 Agent 配置可访问的实际地址。
3. 每台机器安装 Agent 依赖、注册独立节点并配置自己的令牌。
4. 使用平台插件前，在相应节点上完成账号登录；浏览器登录态不自动跨节点复制。

Linux 安装与可选 systemd 托管、Windows 配置及桌面权限要求，见[多节点部署指南](docs/usage.md#多节点部署)。

## 本地开发

| 部分 | 技术与目录 |
| --- | --- |
| 控制中心 | FastAPI、SQLAlchemy、APScheduler，位于 `server/` |
| 管理界面 | React 18、TypeScript、Ant Design 5、Vite，位于 `web/` |
| 执行节点 | Python、Playwright、AX / UI Automation，位于 `agent/` |
| 示例与验证 | 桌面模板位于 `recipes/`，现有验证脚本位于 `tests/` |

前端开发需要 Node.js 18+。控制中心启动后，在另一个终端运行：

```bash
cd web
npm ci
npm run dev
```

访问 <http://localhost:5173>，开发服务器会把 API 请求代理到本机 `9300` 端口。构建生产页面：

```bash
npm run build
```

构建产物写入 `server/web/dist`，由控制中心直接提供访问。

扩展采集能力时，参见[编写新插件](docs/usage.md#写新插件)。现有验证脚本可从仓库根目录执行，例如 `.venv/bin/python tests/test_changes.py`。

## 文档导航

| 想了解什么 | 从这里开始 |
| --- | --- |
| 安装 Linux / Windows 节点 | [多节点部署](docs/usage.md#多节点部署) |
| 任务优先级、租约、重试与断点 | [调度机制](docs/usage.md#调度机制) |
| 评论筛选、请求节流与平台熔断 | [采集保护](docs/usage.md#请求控制与采集保护) |
| 账号登录、额度、代理与通知 | [账号与通知](docs/usage.md#账号与通知无人值守) |
| 远程扫码与浏览器人工验证 | [远程人工验证](docs/usage.md#远程人工验证滑块点图文字验证码) |
| 媒体文件、结果表与变化历史 | [结果存储](docs/usage.md#结果存储媒体平台专用表--通用表) |
| 各平台参数、桌面模板与更新 | [插件说明](docs/usage.md#插件) |
| 对接管理或 Agent API | [接口说明](docs/usage.md#接口)及运行中的 `/docs` |

## 常见问题

<details>
<summary><strong>需要先准备数据库文件或执行 SQL 吗？</strong></summary>

本地 SQLite 体验无需准备数据库文件。首次启动会自动创建库文件和表。使用 MySQL 8 时需先准备实例与数据库，再配置连接；表由程序初始化。已有数据的迁移或升级前，请先备份数据库。

</details>

<details>
<summary><strong>为什么节点在线，任务仍未运行？</strong></summary>

先看「节点」页的能力与槽位，再检查插件是否启用、任务是否指定了正确节点，以及账号状态、额度或采集时段。抖音、知乎需要 Node.js；同账号互斥、平台熔断和离线的指定节点也会使任务等待或暂停。

</details>

<details>
<summary><strong>无头 Linux 节点如何扫码或完成验证？</strong></summary>

二维码和验证画面会显示在运行详情页。遇到浏览器验证时，进入「远程处理」面板人工操作；可以先用 `remote_demo` 测试这条流程。Linux 节点应安装中文字体及 Chromium 系统依赖。

</details>

<details>
<summary><strong>为什么某个平台突然无法采集？</strong></summary>

先查看告警记录和对应运行日志，区分登录失效、账号额度、网络、验证码或签名问题。第三方页面和接口可能变化，插件需要随之维护；平台可用性和可采字段不作长期保证。

</details>

## 反馈与参与

欢迎通过 [Issues](https://github.com/muluofeng/CrawlHub/issues) 反馈问题，或通过 [Pull Requests](https://github.com/muluofeng/CrawlHub/pulls) 提交改进。

报告问题时，请附上系统与 Python 版本、插件名称、复现步骤和已脱敏的错误日志。提交前移除 `.env`、节点令牌、Cookie、数据库及浏览器登录目录中的个人信息。

## 第三方代码与许可

CrawlHub 使用 FastAPI、React、Ant Design、Playwright 等项目，并参考了 [Crawlab](https://github.com/crawlab-team/crawlab) 的任务调度设计。

知乎、抖音、小红书、B站和微博插件包含从 [MediaCrawler](https://github.com/NanmiCoder/MediaCrawler) 移植的代码，受 **非商业学习使用许可证 1.1** 约束，具体声明见各插件目录：

[知乎](agent/plugins/zhihu_search/LICENSE_MediaCrawler.txt) · [抖音](agent/plugins/douyin_search/LICENSE_MediaCrawler.txt) · [小红书](agent/plugins/xhs_search/LICENSE_MediaCrawler.txt) · [B站](agent/plugins/bili_search/LICENSE_MediaCrawler.txt) · [微博](agent/plugins/weibo_search/LICENSE_MediaCrawler.txt)

小红书签名使用 [xhshow](https://github.com/Cloxl/xhshow)，其他移植代码的来源与声明保留在相应文件头。仓库尚未提供统一的根目录许可证；请以各部分明确提供的许可为准。

请在有权访问和处理数据的范围内使用，遵守目标平台规则，尊重内容版权和个人隐私。
