# CrawlHub

轻量的分布式采集平台：一个**控制中心**统一管理 2~5 台机器上的 **Agent**，按节点能力派发采集任务，在网页上看日志、远程扫码登录、查结果、导出数据。

- 控制中心：FastAPI + SQLAlchemy + MySQL 8（本地体验可用 SQLite）+ APScheduler
- 管理界面：React 18 + Ant Design 5（源码 `web/`，构建产物 `server/web/dist` 由控制中心直接托管）
- Agent：Python，每个执行尝试一个独立子进程；插件放在 `agent/plugins/`
- 插件：`zhihu_search`（知乎关键词搜索 + 评论）、`mac_ax_flow`（Mac 应用操作模板）、`ax_probe`（内置：控件探查，给写模板的 agent / MCP 用）、`echo`（调度测试）、`remote_demo`（远程验证测试）

## 界面预览

### 执行节点

查看节点在线状态、系统与能力、已安装插件和运行槽位，统一管理多台执行机器。

![CrawlHub 执行节点管理](docs/screenshots/nodes.png)

### 插件管理

查看插件版本、节点覆盖和使用情况，支持上传插件包、下发更新及启用管理。

![CrawlHub 插件管理](docs/screenshots/plugins.png)

### 采集结果

按平台查看采集内容，支持筛选、查看详情以及导出结果。

![CrawlHub 采集结果](docs/screenshots/results.png)

## 快速开始（单机）

```bash
cd CrawlHub
uv venv -p 3.11 .venv
uv pip install -p .venv/bin/python -r requirements-server.txt -r requirements-agent.txt
.venv/bin/python -m playwright install chromium

(cd web && npm install && npm run build)        # 构建管理界面（需要 Node.js 18+）

cp .env.example .env          # 填 MySQL、管理员密码、SECRET_KEY
.venv/bin/python -m server.main --port 9300     # 控制中心，只能单进程运行
```

修改前端时可以用热更新：先启动控制中心，再 `cd web && npm run dev`，打开 `http://localhost:5173`（接口自动代理到 9300）。

管理界面页面：概览（节点在线、运行状态分布、各平台结果数）· 任务（按插件参数自动生成表单、立即运行、Cron）· 运行记录 / 运行详情（实时日志、扫码二维码、执行尝试、附件、取消）· 采集结果（筛选、详情抽屉看原始数据、导出 CSV/JSON）· 模板（AX 操作步骤编辑、试运行）· 节点（在线状态、能力、已安装应用数、新建节点并复制 `.env`）。

应用选择：Mac 节点注册时（之后每 10 分钟）上报已安装应用（名称含中文名、Bundle ID、是否运行中），任务表单里的 `bundle_id` 是可搜索下拉框，不用手填。

浏览器打开 `http://localhost:9300`，用管理员密码登录 →「节点」页新建节点，拿到令牌：

```bash
cp agent/.env.example agent/.env   # 填 CRAWLHUB_AGENT_SERVER 和令牌
.venv/bin/python -m agent.main
```

也可以用命令行创建节点：`.venv/bin/python -m server.cli create-node mac-home`

## 多台机器

- 控制中心部署在一台机器上（需要 MySQL 8），其他机器只装 Agent（`requirements-agent.txt`），把 `CRAWLHUB_AGENT_SERVER` 指向控制中心。
- Agent 主动连控制中心（注册、心跳、领取、上传），节点不需要开放端口。
- 每台机器的浏览器登录态保存在本机 `agent/data/profiles/<平台>`，不会复制到其他机器。

### Linux 节点

5 个平台采集插件（抖音、小红书、知乎、B站、微博）都能在 Linux 节点上跑（Debian / Ubuntu / CentOS 系，x86_64 和 arm64）；
`ax_probe`、`mac_ax_flow` 用的是 macOS 辅助功能接口，只派给 Mac 节点。一键安装：

```bash
bash scripts/install_agent_linux.sh              # 系统依赖 + 中文字体 + Node.js + .venv + Playwright Chromium，最后自检
bash scripts/install_agent_linux.sh --systemd    # 另外装成 systemd 服务（开机自启、崩了自动拉起）
```

- **默认无头**，服务器不用装桌面：扫码二维码上传到控制中心，远程人工验证的画面也来自浏览器内部推流。
  把 `CRAWLHUB_AGENT_HEADLESS` 设成 false 但机器没有图形界面时，会自动改回无头并在日志里提示；要看浏览器窗口就装 Xvfb，用 `xvfb-run .venv/bin/python -m agent.main` 启动。
- **中文字体必须装**（脚本会装 `fonts-noto-cjk`），不然页面和验证码画面里的中文是方框。没装时节点页能力列会标红「缺中文字体」，运行日志也有提示。
- **Node.js**：抖音、知乎的签名要用；没装的节点不会被派这两个插件。
- **浏览器标识跟着系统走**：User-Agent、接口请求头（sec-ch-ua）、抖音接口参数里的系统和浏览器版本，都按节点实际系统和 Playwright Chromium 的真实版本生成（`agent/sdk/fingerprint.py`），不会出现「请求头说是 Mac、页面里读到是 Linux」的对不上。
- Docker 里跑：Chromium 已默认加 `--disable-dev-shm-usage`（容器 /dev/shm 只有 64M）。
- 登录态在每台节点各自的浏览器目录里，Linux 节点要在「账号」页对这台节点重新扫码，或者用「导入 Cookie」。

### Windows 节点

平台采集插件和 Windows 应用操作模板（`win_uia_flow`）都能在 Windows 节点上跑：

```powershell
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements-agent.txt      # Windows 上会自动装 uiautomation
.venv\Scripts\python -m playwright install chromium
copy agent\.env.example agent\.env                       # 填 CRAWLHUB_AGENT_SERVER 和令牌
.venv\Scripts\python -m agent.main
```
- 装了 `uiautomation` 的 Windows 节点会上报能力 `desktop_uia`，「节点」页显示「Windows 控件」；每 10 分钟上报一次正在运行、有窗口的进程，供模板选应用。
- **要在已登录、没锁屏的桌面里运行 Agent**（命令行窗口或「任务计划程序 → 用户登录时运行」），不能装成系统服务：键盘、鼠标只发给前台窗口，锁屏或服务会话里点不到。虚拟机窗口最小化时部分点击也会失效。

## 调度机制

设计参考 Crawlab（任务与队列分离、指定节点优先领取、三种运行模式、Cron、子进程注入环境变量回传数据），并补上租约：

| 机制 | 说明 |
|---|---|
| 运行模式 | 任意节点（按能力自动选）/ 指定节点（离线则等待，不切换）/ 全部在线节点各跑一次 |
| 领取 | Agent 每 3 秒领取一次；先领指定给自己的，再领任意节点的；按优先级、入队顺序；匹配插件、能力和空闲槽位（浏览器默认 2、桌面 1）；MySQL 下用 `SKIP LOCKED` |
| 租约 | 每次执行尝试 90 秒租约，Agent 每 10 秒心跳续约；过期的尝试由回收器标记为 expired，其后续上传一律 409 拒收 |
| 自愈 | Agent 失联超过租约时长会自行停止所有子进程；服务端把过期尝试重新入队 |
| 重试 | `network / timeout / crash / lease_expired` 自动重试，最多 2 次；`need_login / no_permission / unsupported / sign_invalid / error` 不重试 |
| 停止 | 排队中直接移出队列；运行中经心跳通知 Agent 杀进程树；已采到的保留，断点也保留 |
| 等待人工 | 插件调用 `ctx.wait_human()`，运行页显示提示和二维码（远程节点也能扫码） |
| 去重 | 结果按 (平台, 类型, 内容 ID) 去重，重复采集按字段合并更新（这次没取到的空值不覆盖旧值） |
| 变化识别 | 每次运行记录新增 / 修改 / 没变化 / 疑似删除 / 删除 / 恢复，见下方「采集结果的变化识别」 |
| Cron | 5 段 crontab，时区 Asia/Shanghai；上一次运行未结束则跳过；上一轮没跑完就接着它的断点跑（见下方「断点续爬」） |
| 清理 | 每天 03:30 删除 30 天前的日志和附件，结果保留 |

### 断点续爬

插件边采边用 `ctx.save_checkpoint()` 把进度（已存的内容、评论抓到哪、搜索翻到第几页）存到运行上。抖音、知乎、小红书插件都支持，粒度是「一条内容的评论」：中断时正在抓的那条评论会重抓，已入库的按 ID 去重，不会重复。不管运行是怎么断的，都能接着这一轮采：

| 怎么断的 | 运行状态 | 怎么接着跑 |
|---|---|---|
| 账号额度用完 / 登录失效 / 被风控，**还有别的号** | 运行中 | 自动换号从断点继续，不占重试次数 |
| 同上，**所有号都不能用** | 已暂停 | 额度原因：每天 0:01 自动继续；账号原因：重新扫码登录有效后自动继续；调高上限、重新启用账号也会触发 |
| 用户点了「停止」 | 已停止 | 运行详情页点「继续」，或再次运行任务 |
| 插件报错 / 重试用完 | 失败 | 同上 |

- **再次运行任务（手动或定时）时**：如果这个任务最近一轮带着断点没跑完、任务参数也没改，就接着那一轮跑（同一个运行编号），不新建运行。改了参数就从头开始新的一轮。
- **放弃断点**：运行详情页点「放弃断点」，下次运行任务从头开始。暂停中的运行点「停止」后不再自动继续，断点保留。
- 接着跑的运行重试次数重新算；变化识别仍按一整轮算，整轮跑完才更新对比基准。
- 写新插件时，在 `run()` 开头读 `ctx.checkpoint`（不是这一轮的就是空字典），每完成一小步调用 `ctx.save_checkpoint({...})`（整份覆盖）。

## 省请求、防封号

提效和防封是一件事：**少发没用的请求**。单号跑得越快越容易被封，要产量就多号、多节点并行。

**省请求（任务参数，5 个平台都有）**

| 参数 | 默认 | 作用 |
|---|---|---|
| 哪些内容要抓评论 | 全部都抓 | 和「最多评论数」联合用：这一项决定**抓不抓**，最多评论数决定**抓多少**。三种方式：**全部都抓**；**按排名**：每个关键词 / 每个账号采到的内容按「点赞 + 评论」排，只给前 N 个或前 N% 抓（冷门热门关键词都能挑出相对好的，列表翻完后再统一抓评论）；**按数值**：内容评论数 ≥ X 或 / 且点赞数 ≥ Y 才抓（某个指标拿不到就不按它判断）。只对关键词搜索、账号主页有用，指定的内容总是抓。旧任务填过门槛的自动当「按数值」 |
| 只保存点赞 ≥ N 的评论 | 0（全存） | 看每条评论自己的点赞数，回复也按这个筛。评论要先抓回来才知道点赞数，所以**不省请求**，只让结果更干净 |
| 各采集方式的推荐默认值 | — | 新建任务、切换采集方式时，没手动改过的参数自动换成推荐值。关键词搜索：采 50 个、按点赞 / 最热排、半年内、按排名前 30% 抓评论、每个 30 条、不抓回复；账号主页：采 30 个、只采新的、全部抓评论、每个 50 条、回复 5 条；指定内容：评论 200 条、回复 20 条。见 `agent/sdk/params.py` 的 MODE_DEFAULTS 和各插件 META["mode_defaults"] |
| 最近采过的跳过 | 3 天 | 同一条内容最近被**任何任务**采过（存在 `content_fetch` 表），这次只记进本任务的结果，不再请求详情、不下载、评论抓过的不再抓。每天定时搜同一个词、几个关键词搜到同一条时最省。「指定内容」模式总是重新抓；要强制重抓选「不跳过」 |
| 抓详情 / 长微博取全文 | 开 | 列表信息够用时关掉，每条省一次请求（B站、小红书、知乎、微博有） |
| 游客访问（不登录） | 关 | **只有 B站、微博**：不登录、不占账号额度、账号不会因此被风控。实测（2026-11）B站搜索和详情可用、评论只能看到前几条；微博搜索和评论可用。知乎、小红书、抖音没登录会直接要求登录，不提供 |

**防封号（「系统设置」→ 采集保护）**

- **平台级熔断**（默认开：30 分钟内 2 个号出事 → 暂停 3 小时）：同一平台几个账号接连被风控或要求验证，说明平台在严查，再换号只会一个个烧掉。熔断后这个平台在跑的停下来转「暂停」（断点保留），排队的不派发，到点自动继续；「账号」页顶部显示熔断状态，可以提前解除。会记告警、发「平台熔断」通知。
- **采集时段**（默认不限）：如 `08:00-23:30`，时段外不派发媒体平台的采集，在跑的停下来转「暂停」，进入时段自动继续。账号检查、扫码登录不受限制。支持跨午夜（`22:00-06:00`），按控制中心电脑的时间。
- **新账号逐步加额度**（默认 3 天）：账号第一次扫码登录有效后的头几天，每日上限从默认值的 30% 逐天加到 100%（「账号」页额度旁显示「新号 30%」）。手动设了上限的、以前就登录过的老账号不打折。
- **共用 IP 提醒**：同一平台的几个账号走同一个出口（同一个代理，或同一台节点都直连）时，「账号」页代理列标「共用 IP」，建议每个号绑一个独立代理。

实现见 `agent/sdk/gate.py`（门槛、最近采过）、`server/services/guard.py`（熔断、时段、加额度）、`server/services/fetch_marks.py`。

## 账号与通知（无人值守）

**账号**（菜单「账号」）：每个「节点 + 平台」对应一个登录态，比如 mac-local 上的知乎。页面上显示：
- 状态：有效 / 已失效 / 需要验证 / 被风控 / 未检查；
- 登录的是谁、今天请求了多少次和每日上限、最后确认有效的时间。

**账号绑定代理**：点「代理」那一格填 `http://用户名:密码@IP:端口`（也支持 https、socks5；socks5 不支持账号密码，浏览器限制）。
- 这个号的浏览器（Playwright 的 proxy 参数）和插件的接口请求（运行进程的 `HTTP(S)_PROXY` 环境变量）都走这个代理，插件不用改代码；和控制中心的通信不走代理。建议一个号固定一个长效静态 IP，不要一个号频繁换 IP。
- 代理地址只在领取时随运行下发，不存进运行参数，页面和日志里只显示去掉账号密码的地址。
- 代理连不上（`proxy_error`，绑了代理时连接失败也算）：这个号先不用、登录状态不变，记告警并通知；有别的号就换号从断点继续，没有就暂停。到「账号」页改好或清除代理后，自动恢复并接着跑。

**每日上限按账号设置**：点「今日请求 / 每日上限」那一格的数字就能改，「恢复默认」改回插件默认值（知乎 1000、抖音 800、小红书 600，来自插件 META 的 `default_daily_limit`）。
- 同一个号的所有任务共用这个额度，每天零点（节点本地时间）清零。领取运行时控制中心把这个号的上限以 `_daily_limit` 下发给插件。
- 调高后，今天还没到新上限的号会自动解除「今天额度已用完」；调低到已用量以下，会马上算作用完，换别的号接着采。
- 任务参数里不再有 `daily_limit`；老任务参数里残留的这个值会被忽略。

账号状态从哪来：
- **插件上报**：知乎、抖音、小红书插件在登录检查后，用 `agent/sdk/account.py` 的 `report()` 上报。采集运行、检查运行、扫码登录运行都会报。
- **按失败类型推断**：运行以 `need_login` / `sign_invalid` / `daily_limit` 失败时，账号状态也会跟着更新。

能做的操作：
- **检查**：排一次只看登录态的运行（`_action=check`），不弹扫码，也不采集。
- **扫码登录**：排一次只登录、不采集的运行（`_action=login`），然后跳到运行详情页扫码。
- **导入 Cookie**：在自己电脑的浏览器里登录好，从开发者工具的请求头复制整段 Cookie（或用 Cookie-Editor 等插件导出 JSON）粘进来，排一次「写入这个账号的浏览器目录 → 检查登录态」的运行（`_action=cookie`），之后和扫码登录一样一直复用。适合没人值守的远程节点。Cookie 只在节点领取这次运行时下发一次，随即从控制中心删除，不进运行参数和日志；导入后仍没登录态会报 `need_login` 并说明原因。
- **巡检**：默认每 6 小时检查一次所有启用的账号，间隔可以在页面上改，填 0 表示关闭。

**定时任务不等扫码**：领取运行时会带上 `_trigger`。定时触发的运行如果发现登录失效，会直接以 `need_login` 结束，并通知你，不会空等 5 分钟。手动运行照常显示二维码。

**通知**（菜单「通知」）：
- 渠道：企业微信机器人、飞书机器人（支持加签）、钉钉机器人（支持加签）、Bark（iPhone 推送）、通用 Webhook。可以订阅部分事件，也可以订阅全部。
- 事件：需要扫码或验证、运行失败（重试完仍失败）、账号登录失效、被风控或签名失效、达到每日上限、账号恢复。
- 同一件事在设定时间内（默认 6 小时）只提醒一次。消息在后台发送，每条都记在「发送记录」里；没配渠道时，也会记下本来要发的内容。
- 通知里的链接用「控制中心访问地址」拼出来。想在手机上点开链接扫码，这里要填手机能访问到的地址。

**运行类型**：采集 `collect`、控件探查 `probe`、账号检查 `account`。后两种不计入采集统计，运行列表默认也不显示。

## 远程人工验证（滑块、点图、文字验证码）

平台要求验证时不自动破解，交给人，但人**不用在节点电脑前**：
1. 插件发现验证（抖音的验证码中间页 / 滑块；小红书接口返回 461 / 471 时，按响应头里的 `Verifyuuid` 像网页版一样打开验证页；知乎跳到「安全验证」页），运行进入「等待人工」，按「通知」页推送（带运行详情链接，手机上也能点开）。
2. 运行详情页出现「远程处理」面板：节点浏览器的实时画面。直接在画面上**点击**、**按住拖动**——拖动是实时同步的，节点跟着你的手移动，拼图滑块可以看着画面对准缺口再松手。文字验证码在下面输入；还有回车、退格、滚动、刷新页面。触屏也能操作。面板标题旁的「实时」表示走的是实时通道，「普通」表示退回了轮询（会慢一些）。
3. 插件发现验证已通过就自动继续采集，面板消失。10 分钟没处理完或点了「结束」，运行暂停（断点保留），之后点「继续」。

实现：
- 插件里调用 `await ctx.remote_verify(page, is_done, 原因)`。
- **实时通道（默认）**：节点和页面各连一条 WebSocket 到控制中心（`/api/agent/v1/attempts/{id}/live/ws`、`/api/v1/runs/{id}/live/ws`），控制中心在内存里中转。节点用 Chrome 录屏推流（CDP `Page.startScreencast`），页面一变就推一帧；页面上的按下 / 移动 / 松开马上推给节点，用 `page.mouse` 执行。本机实测「拖动 → 节点浏览器收到」中位数约 7ms，「节点动了 → 你看到新画面」约 13ms，合计约 25ms（跨网络要再加上网络延迟）。
- **退路**：WebSocket 连不上（比如中间的代理不支持）时，节点改成截图轮询（每 0.5 秒一帧、每 0.1 秒取一次操作），页面改成 MJPEG 视频流 + 普通请求。
- 节点主动连控制中心，不用开端口，无头浏览器、没显示器的 Linux 也能用。节点的实时通道不走账号绑定的代理。Agent 需要 `websockets>=15`（已加进 `requirements-agent.txt`）。
- 画面和操作只放控制中心内存里，不进数据库；只有管理员能看、能操作，每次操作记一行运行日志（「远程操作：拖动」）。
- 一下子瞬移过去的拖动多半会被验证码拒绝，要像平时一样按住慢慢拖。
- 自测：隐藏插件 `remote_demo` 打开一个本地的滑块演示页，不访问任何平台，可以用来试整条链路；也可以跑 `tests/test_remote_verify.py`。

## 图片 / 视频下载

抖音、小红书任务里有两个开关，**默认都关**：「下载封面和图片」（`download_media`），打开后才出现「同时下载视频」（`download_video`）。
- Agent 采集时下载（走账号绑定的代理，带平台 Referer），上传到控制中心保存，地址形如 `/media/douyin/<作品ID>/cover.jpg`（要登录才能看）。插件里用 `ctx.save_media(平台, 内容ID, [(文件名, 地址)…])`。
- **保存目录**在「系统设置 → 图片 / 视频」里配：控制中心这台机器上的绝对路径，不存在会自动建，保存前会检查能不能写；留空用默认的 `data/media`。改目录后旧文件不搬：读文件时按当前目录 → 用过的目录 → 默认目录依次找，以前的图片照样能看，也不会重复下载。
- 平台表多了 `cover_local`、`images_local`、`video_local` 三列，结果页优先显示本地副本；本地视频在详情里直接播放。平台原来给的图片 / 视频地址几个小时后会失效。
- 同一条内容已经存过的文件不再下载；单个文件下载失败只记「接口返回异常」告警，不影响采集；单个文件上限 500MB。
- 媒体文件不随日志清理，需要时手动删保存目录下的文件。抖音作品另外记了背景音乐地址 `music_url`（会过期，没下载）。

## 告警记录与系统设置

**告警记录**（菜单「系统 → 告警记录」）：运行中调第三方平台时出的问题都记下来，方便排查。和「通知」不同，这里只记录、不推送。

| 来源 | 类型 |
|---|---|
| 插件 `ctx.alert(类型, 内容, 级别, **详情)` | 接口被拦截（403 / 空响应，节流器冷却时自动记）、需要验证码（附截图链接）、接口返回异常、内容不存在、账号状态异常 |
| 控制中心自动记 | 运行失败（签名失效、未登录、额度用完、超时、进程崩溃、插件报错……）、节点失联（租约过期）、没有可用账号、账号变成失效 / 需要验证 / 被风控 |

- 每条记录带平台、账号（浏览器目录名）、任务、运行、节点和详情（接口地址、状态码、响应片段），可以按时间、平台、级别、类型、关键字筛选；顶部按类型统计条数，点一下就只看这一类。
- 运行详情页显示这次运行的告警条数，点进去只看这次运行的。
- 写插件时，被平台拦截、接口异常这类「没让运行失败、但值得排查」的情况用 `ctx.alert()` 代替 `ctx.log(..., "WARN")`；详情里别放 Cookie、Token。

**系统设置**（菜单「系统 → 系统设置」）：
- 告警记录保留天数（默认 30）、运行日志和附件保留天数（默认 30），每天 03:30 清理；告警保留天数改短后立即清理一次。采集结果不会删。
- 图片 / 视频保存目录（见上一节）。
- 控制中心访问地址、提醒去重时间、账号巡检间隔（和「通知」「账号」页上的是同一份设置）。

## 结果存储：媒体平台专用表 + 通用表

| 数据 | 存在哪 | 结果页 |
|---|---|---|
| 媒体平台（知乎、抖音、小红书） | 平台专用表，参考 MediaCrawler 的设计：每个平台一张内容表加一张评论表，如 `zhihu_content`、`zhihu_comment` | 每个平台一个页签，默认是表格视图：赞同、收藏、评论、发布时间几列可以点表头排序；展开一行看这条内容的评论，一级评论每页 10 条，子评论缩进在一级评论下；「正文」在抽屉里看全文；也可以切到卡片视图。导出 Excel 时一个文件三个工作表：内容 / 评论 / 作者（参考 MediaCrawler 的 Excel 导出），也可以按表导出 CSV |
| 其他（AX 模板、echo 等） | 只存通用表 `result_item` | 「通用结果」页签 |

- **写入流程**：插件调用 `ctx.save_items` → 通用表 `result_item`（去重，识别新增 / 修改 / 删除，记录每次运行的采集）→ 同步写平台专用表（`server/stores/`）。媒体平台的数据在通用表里还留着一份，用作后台记录，所以运行详情的「本次变化」照常可用。
- **专用表的关联方式**：
  - 评论用 `content_id` 关联内容，用 `root_comment_id` 关联所属一级评论，用 `parent_comment_id` 关联回复的评论；
  - 不建外键，`(content_id, like_count)` 和 `root_comment_id` 上建了索引；
  - 每行都有 `add_ts` / `last_modify_ts`（毫秒时间戳）和 `status`（和变化识别同步）。
- **导入已有数据**：平台表为空时，启动会自动从通用表导入已有的数据。
- **新增一个媒体平台**：
  1. 在 `server/models.py` 里建两张表，公共列用 `_MediaRowMixin`；
  2. 写一个 `PlatformStore` 子类，配置关联列、评论时间列、`ui`（标题、作者、封面等字段映射，指标列，类型标签），登记到 `server/stores/__init__.py` 的 `STORES` 里；
  3. 前端不用改，结果页按 `ui` 渲染。
- **接口**：
  - `GET /api/v1/platforms`
  - `GET /api/v1/platforms/{平台}/contents`（参数：`keyword` / `content_type` / `status` / `q` / `run_id` / `sort`）
  - `GET /api/v1/platforms/{平台}/contents/{content_id}/comments`（参数：`page` / `size` / `sort=like|time`）
  - `GET /api/v1/platforms/{平台}/export?format=xlsx`（三个工作表），或 `?table=content|comment`（CSV）

## 采集结果的变化识别

一次运行就是「一轮」。同一**范围**的两轮完整采集对比，才能识别删除。

- **范围** = 平台 + 来源（模板名或插件名）+ 类型 + 关键词；桌面应用的数据在各自电脑上，再加上节点。
- **新增**：唯一键以前没有；或这个范围已经完整采完过，这条第一次进入。
- **修改**：按字段合并后，非易变字段有变化，变更表里记下「字段：旧值 → 新值」。
  - 易变字段（播放量、窗口标题、整行文字）不算修改：插件在每条结果里传 `volatile`，模板在 `save` 里写 `ignore_fields`。
  - 新值为空（这次没取到，比如歌词抓取失败）时保留旧值，不算修改。
- **删除**：只有同时满足以下三条才判断：
  1. 任务是「全量」采集模式；
  2. 运行成功；
  3. 插件上报 `ctx.mark_complete(True)`，表示完整采完。
  满足时，范围里以前有、这一轮没出现的数据，第 1 轮标为**疑似删除**，连续 2 轮没出现标为**删除**。删除是软删除，记录不会真的删掉，之后又采到会标为**恢复**。
- **不判断删除的情况**：运行失败或被取消；达到条数上限（`limit` / `max_items`）；有失败后被跳过的项；`max_scrolls` 用完了还没到底；增量模式。这几种情况只统计新增和修改。
- `mac_ax_flow` 会自动上报是否完整采完（循环正常走到列表末尾、没有跳过任何一项才算）。知乎搜索只取前 N 条，固定上报「没采完」。

页面上看变化：
- 运行列表有「变化」列。
- 运行详情有「本次变化」卡片：显示是否判断了删除和原因，以及每条变化的明细。
- 结果页可以按状态筛选（正常 / 疑似删除 / 已删除）；按运行 ID 查看时，还能按变化类型筛选。
- 结果详情里有「变化历史」。

涉及的表：
- `result_scope`：范围
- `scope_member`：每条结果在范围里的状态和连续没出现的次数
- `result_change`：每次运行的采集记录和变更日志
- `result_item` 新增 `content_hash`、`status`、`changed_at`
- `run` 新增 `complete`、`incomplete_reason`、`stats`
- `task` 新增 `collect_mode`

模拟测试：`.venv/bin/python tests/test_changes.py`

## 插件

评论相关的三个参数五个平台通用：`max_comments` 每条内容最多抓多少条一级评论；`with_sub_comments` 是否抓回复；`max_sub_comments` 每条一级评论最多抓多少条回复（默认 10，0 = 不限）。热门内容一条评论下可能有上千条回复，不限的话一个作品就能吃掉几百次请求额度。

### zhihu_search：知乎采集（关键词 / 用户主页 / 指定内容）+ 评论
- 能力要求：`browser`（Playwright）、`nodejs`（签名脚本需要 Node.js 在 PATH 中）
- **采集方式** `mode`（插件 ID 不变，老任务默认按关键词搜索）：

  | 方式 | 填什么 | 说明 |
  |---|---|---|
  | 关键词搜索 `search` | `keyword`：每行一个、`search_type`、`sort`、`time_range` | 每个词最多 `max_items` 条（上限 200），断点按词记 |
  | 用户主页 `creator` | `creator_urls`：每行一个 `https://www.zhihu.com/people/…` 或 url_token；`creator_types` 全部 / 只要回答 / 文章 / 视频 | 按回答、文章、视频的顺序，每类从最新发布的往前采，每个用户一共最多 `max_items` 条（上限 1000）；`only_new` 翻到采过的就停。用户内容被删或设了仅自己可见时记告警 |
  | 指定内容 `detail` | `content_urls`：回答链接（`/question/…/answer/…`）、文章链接（`zhuanlan.zhihu.com/p/…`） | 用 v4 详情接口，自带收藏 / 感谢数。视频和只有问题的链接暂不支持（记告警） |
- 通用参数：`max_items`、`max_comments`、`with_sub_comments`、`max_sub_comments`、`search_type`、`sort`、`time_range`、`interval`、`rest_every`、`rest_seconds`
- **采集字段**：内容采集全文、链接、作者，以及赞同、收藏、感谢或喜欢、评论数、问题浏览量。收藏数和感谢 / 喜欢数，搜索接口不返回，要靠 `fetch_detail`（默认开启）给每条内容多请求一次详情接口。
- **结果页**：默认「按内容浏览」，每条内容一张卡片，可以展开全文，点「评论」展开采到的评论（按点赞数排序，子评论缩进显示）；切到「全部明细」是原来的表格。
- **节流**：所有接口请求都经过 `ctx.throttle("zhihu")`，实现在 `agent/sdk/throttle.py`，其他平台插件也可以用。
  - 两次请求之间随机等 `interval` 秒，默认 2～5 秒，下限 1.5 秒；
  - 每连续请求 `rest_every` 次（默认随机 15～25 次）长歇 `rest_seconds` 秒（默认 20～60 秒）；
  - 每天的请求上限按账号设置（「账号」页，默认 1000 次）。同一个账号的多个任务共用这个计数，计数存在 `agent/data/throttle/<浏览器目录名>.json`。超过上限以 `daily_limit` 失败：有别的号可用就换号从断点接着采，没有就暂停，额度恢复后自动继续；
  - 遇到 403 先冷却 60～120 秒，并把请求间隔放慢一倍，然后重新签名重试。每次运行最多冷却 2 次，还是 403 才报 `sign_invalid`。
- **同账号互斥**：插件 META 里声明了 `"exclusive": "zhihu"`，同一节点同一时间只跑一个知乎任务，后来的留在队列里等。
- 首次运行会进入「等待人工」，在运行详情页扫码登录；之后复用本机登录态。
- 以 [MediaCrawler](https://github.com/NanmiCoder/MediaCrawler) 知乎模块为蓝本移植（commit d172fc8），**该部分代码受其「非商业学习使用许可证 1.1」约束，仅限个人学习研究，禁止商用**，许可证见 `agent/plugins/zhihu_search/LICENSE_MediaCrawler.txt`。内容作者保留昵称、头像、主页、简介和粉丝数；评论者保留昵称（`user_name`）、头像（`user_avatar`）、主页（`user_url`）。脱敏昵称 `user_nickname` 和匿名 ID `creator_hash` 也照样保留，需要匿名导出时用这两列；知乎上的匿名用户只记录为「匿名用户」。
- 签名失效时报 `sign_invalid`（知乎返回 403），需要更新 `zhihu.js`。

### douyin_search：抖音采集（关键词 / 账号主页 / 指定作品）+ 评论
- 能力要求：`browser`、`nodejs`（评论接口的 `a_bogus` 签名由 `douyin.js` 计算）
- **采集方式** `mode`（新建任务时先选它，表单只显示这种方式要填的参数；插件 ID 仍是 `douyin_search`，老任务不受影响，默认按关键词搜索）：

  | 方式 | 填什么 | 说明 |
  |---|---|---|
  | 关键词搜索 `search` | `keyword`：每行一个（也可以逗号隔开）、`sort`、`publish_time` | 多个关键词依次各搜一遍，每个词最多采 `max_items` 个（上限 200）；不同词搜到同一个作品只存一份，「关键词」列记第一次搜到它的词；断点按词记，断在第几个词就从第几个词接着搜。一行里写「手工 水饺」是按这两个词一起搜 |
  | 账号主页 `creator` | `creator_urls`：每行一个主页链接、`v.douyin.com` 分享短链或 sec_uid | 每个账号从最新发布的往前采，最多 `max_items` 个（上限 1000）；主页作品列表一页 18 个，直接用列表里的字段，不逐个请求详情。`only_new` 开着时翻到以前采过的作品就停（置顶的不算），以前采过的不再抓评论，适合定时盯账号 |
  | 指定作品 `detail` | `aweme_urls`：每行一个作品链接（`/video/…`、`/note/…`、带 `modal_id` 的）、分享短链或作品 ID | 每个作品请求一次详情；不存在的记「内容不存在」告警 |

  结果表的「关键词」列记来源：搜索时是关键词，账号主页是「主页:昵称」，指定作品是「指定作品」。三种方式都支持断点续爬（账号主页按每个账号的翻页游标接着翻）。
  MediaCrawler 的抖音创作者模式不限条数、会把主页作品全部翻完并逐个请求详情；这里改成按条数封顶、用列表字段，省请求。
- 通用参数：`max_items`、`max_comments`、`with_sub_comments`、`max_sub_comments`、`sort`（综合 / 最多点赞 / 最新）、`publish_time`、`show_browser`、`interval`、`rest_every`、`rest_seconds`（每日上限在「账号」页设置，默认 800）
- 登录：第一次运行进入「等待人工」，在运行详情页用抖音 App 扫码。之后复用本机的登录状态。
- **验证码不会自动处理**：抖音要求滑块或身份验证时，插件会截图并转人工处理。这时打开「显示浏览器窗口」重跑，在节点电脑弹出的浏览器窗口里手动完成验证；无头模式下没法操作，会直接失败，并在报错里说明怎么做。
- 结果存进 `douyin_aweme` / `douyin_aweme_comment`，作品类型分 `video` 视频、`note` 图文和 `article` 文章（抖音长文，`aweme_type` 163），带封面、图片、视频地址和话题。视频地址有时效。文章的正文 markdown 存在 `article` 列（大字段，列表接口不带，用 `/contents/{作品ID}/field/article` 取）；文章的「视频地址」其实只是配乐，所以不填、也不下载。
- 同账号互斥 `exclusive: douyin`。代码移植自 MediaCrawler（commit b059657；账号主页、作品详情、短链解析参考 main 分支 2026-11 的实现），同样受「非商业学习使用许可证 1.1」约束。

### xhs_search：小红书采集（关键词 / 博主主页 / 指定笔记）+ 评论
- 能力要求：`browser`。签名用 [xhshow](https://github.com/Cloxl/xhshow)（MIT，和 MediaCrawler 用的是同一个库），已加入 `requirements-agent.txt`。
- **采集方式** `mode`（插件 ID 不变，老任务默认按关键词搜索）：

  | 方式 | 填什么 | 说明 |
  |---|---|---|
  | 关键词搜索 `search` | `keyword`：每行一个、`sort`、`note_type` | 每个词最多 `max_items` 篇（上限 200），断点按词记 |
  | 博主主页 `creator` | `creator_urls`：每行一个 `/user/profile/…` 链接（最好带 `xsec_token`）、`xhslink.com` 短链或用户 ID | 每个博主从最新发布的往前，最多 `max_items` 篇（上限 1000），一页 30 篇；`only_new` 翻到采过的就停（置顶的不算）；详情用每篇自己的 `xsec_token` 取 |
  | 指定笔记 `detail` | `note_urls`：笔记链接（`/explore/…`，**要带 `xsec_token`**，从地址栏复制完整链接）或短链 | 先在浏览器里打开笔记页（像真人点进来），从页面的初始数据读笔记，并拿到这次会话的新 `xsec_token` 用来抓评论；页面里没数据才退回详情接口；已删除 / 无法浏览的记「内容不存在」。不直接拿链接里的旧 token 调详情接口——那个 token 是别的会话发的，放久了直接用容易被要求验证码 |
- 通用参数：`max_items`、`max_comments`、`with_sub_comments`、`max_sub_comments`、`sort`（综合 / 最热 / 最新）、`note_type`（全部 / 视频 / 图文）、`fetch_detail`、`show_browser`、`interval`（默认 3～6 秒）、`rest_every`、`rest_seconds`（每日上限在「账号」页设置，默认 600）
- 搜索结果只有标题和点赞数。打开 `fetch_detail` 后，每篇笔记会多请求一次详情，拿到正文、图片、发布时间、IP 属地、收藏数和分享数。计数里的「1.2万」会转成整数。
- 验证码分两种：
  - **页面上弹出验证**（「请通过验证」或跳到验证页）：截图后转人工，需要「显示浏览器窗口」，在节点电脑的窗口里完成。
  - **只有接口要求验证码**（接口返回 461 / 471，刷新后页面上没有可以点的验证）：人工也处理不了，按风控（`sign_invalid`）结束——有别的号就换号从断点继续，没有就暂停；这个号标成「被风控」，歇几个小时，巡检确认有效后自动继续。
- 结果存进 `xhs_note` / `xhs_note_comment`，笔记类型分 `normal` 图文和 `video` 视频。同账号互斥 `exclusive: xhs`。代码移植自 MediaCrawler（commit b059657）。

### bili_search：B站采集（关键词 / UP主主页 / 指定视频）+ 评论
- 能力要求：`browser`。请求参数用 wbi 签名（`helper.BilibiliSign`，密钥从页面 localStorage 或 nav 接口取）。
- **采集方式** `mode`：

  | 方式 | 填什么 | 说明 |
  |---|---|---|
  | 关键词搜索 `search` | `keyword`：每行一个、`order`（综合 / 最多播放 / 最新发布 / 最多弹幕 / 最多收藏）、`time_range` | 每个词最多 `max_items` 个（上限 200），断点按词记 |
  | UP主主页 `creator` | `creator_urls`：每行一个 `space.bilibili.com/<UID>` 或 UID | 按投稿时间倒序，每个 UP 主最多 `max_items` 个（上限 1000）；`only_new` 翻到采过的就停。这个接口风控较严，返回 -352 时会冷却后重试，还不行按「被风控」处理 |
  | 指定视频 `detail` | `video_urls`：视频链接、BV 号、av 号或 `b23.tv` 短链 | 视频不存在的记「内容不存在」告警 |
- `fetch_detail`（默认开）：搜索 / 主页列表里没有投币、分享、点赞、标签和 UP 主粉丝数，每个视频多请求一次详情。
- 评论：第一页的置顶评论放在最前面（算在条数里）；回复按「每条评论最多回复数」封顶；断点按评论游标续。
- 下载：「下载封面」默认关；「同时下载视频」下的是音视频合一的 mp4（最高 720P 左右），要更高画质得下 DASH 再用 ffmpeg 合流（MediaCrawler 的做法），这里没做。
- 登录：扫码（首页点登录，二维码上传到控制中心，过期自动刷新；以 SESSDATA 换发且 nav 接口 isLogin 为准，浏览器里残留的过期 SESSDATA 不算），也可以导入 Cookie。登录时出现极验验证会转远程人工处理。
- 结果存进 `bilibili_video` / `bilibili_video_comment`，UP 主和评论者保留昵称、头像、主页（MediaCrawler 教学版会脱敏）。代码移植自 MediaCrawler（main 分支 2026-11），同样受「非商业学习使用许可证 1.1」约束。

### weibo_search：微博采集（关键词 / 博主主页 / 指定微博）+ 评论
- 能力要求：`browser`。数据走 m.weibo.cn 的 H5 接口。
- **采集方式** `mode`：

  | 方式 | 填什么 | 说明 |
  |---|---|---|
  | 关键词搜索 `search` | `keyword`：每行一个、`search_type`（综合 / 实时 / 热门 / 视频） | 每个词最多 `max_items` 条（上限 200） |
  | 博主主页 `creator` | `creator_urls`：`weibo.com/u/<UID>`、`m.weibo.cn/u/<UID>`、`m.weibo.cn/profile/<UID>` 或 UID | 从最新发的往前，最多 `max_items` 条（上限 1000）；`only_new` 翻到采过的就停（置顶的不算）。个性域名（weibo.com/xxx）认不出，要换成带数字 UID 的地址 |
  | 指定微博 `detail` | `note_urls`：`m.weibo.cn/detail/…`、`m.weibo.cn/status/…`、`weibo.com/<UID>/<bid>` 或微博 ID | 读详情页里的 `$render_data`；不存在、已删除或没权限看的记「内容不存在」 |
- `fetch_long_text`（默认开）：列表里的长微博只有前一百多字，多请求一次 `statuses/extend` 拿全文。
- 评论：`comments/hotflow` 翻一级评论；回复先用接口内嵌的几条，不够再翻 `comments/hotFlowChild`，按「每条评论最多回复数」封顶。
- 下载：「下载封面和图片」默认关，「同时下载视频」可选（带 weibo.com 的 Referer）。
- 登录：在 passport.weibo.com 扫码（SSOLoginState 出现或 WBPSESS 变化判定成功），登录后打开 m.weibo.cn 换 H5 的 cookie；导入 Cookie 时请从 m.weibo.cn 页面复制。
- 结果存进 `weibo_note` / `weibo_note_comment`（类型分文字 / 图片 / 视频，带话题、IP 属地、发布客户端），博主和评论者保留昵称、头像、主页。代码移植自 MediaCrawler（main 分支 2026-11），同样受「非商业学习使用许可证 1.1」约束。

### ax_probe：Mac 控件探查（内置，写模板用）

`ax_probe` 是给写模板的 agent 用的只读探查工具，以后会以 MCP 工具的形式提供出去。它由原来的 `mac_ax_read` 改造而来；原来「打开文件并读取内容」的用法，改用「VSCode 读取日报」这类模板。

- **绝对只读**：不点击、不输入、不按键、不切前台、不打开应用，也不保存采集结果。
- **结果怎么返回**：通过 `ctx.set_output` 写进运行记录的 `output` 字段。
- **运行记录**：探查运行标为「探查」，运行列表默认不显示，筛选「控件探查」才能看到，也不计入采集统计。
- **任务**：探查挂在隐藏的内置任务「内置：控件探查」下，任务列表不显示。新建任务时也看不到这个插件。
- **槽位**：占用 `none` 槽位，不用等正在运行的模板。
- **选择器匹配**：和模板引擎共用 `agent/sdk/ax_select.py`，所以探查时 `find` 匹配到几个，模板运行时就是几个。

同步调用 `POST /api/v1/probe`，一般 3～5 秒返回：

```json
{"node_id": 1, "op": "snapshot", "bundle_id": "com.microsoft.VSCode", "query": "codicon-search", "max_nodes": 300}
```

| op | 用途 | 主要参数 |
|---|---|---|
| `windows` | 列出应用的窗口：路径 `w0`、标题、位置、是否主窗口 | — |
| `snapshot` | 精简控件树：每行是「路径 角色[子角色] #identifier .class "文字"」。会折叠只有一个子节点的包装层，去掉图标字形和空容器，4 个以上的同类兄弟节点合并成「同类 ×N」 | `window`、`path`（只看子树）、`query`（只返回命中的控件和它们的祖先）、`depth`、`max_nodes` |
| `describe` | 某个控件的全部属性、可执行动作（有 AXPress 就能在后台点击）、可写属性、祖先链，以及推荐选择器（每个候选都在真实界面上算过匹配数，并给出目标排在第几个） | `path`、`role`（核对角色，对不上就报「界面已经变了」） |
| `find` | 拿一个选择器在真实界面上试：匹配数，以及每个匹配的路径、描述和位置 | `selector`（写法和模板里的 `target` 一样） |
| `screenshot` | 截窗口或某个控件，作为附件返回。窗口不在屏幕上显示时（锁屏、在别的桌面空间、最小化），会在 `note` 里注明「截图多半只有壁纸」 | `path` |

路径形如 `w0/3/1/12`，开头的 `w0` 是窗口在应用全部窗口里的序号。界面变化后路径会失效，这时会直接报错，不会悄悄换成别的控件，需要重新 `snapshot`。

**权限**：「系统设置 → 隐私与安全性 → 辅助功能」，给**启动 Agent 的程序**授权（终端、iTerm，或 launchd 下的 Python）。截图还需要「屏幕录制」权限。

### mac_ax_flow：Mac 应用操作模板（AX 自动操作 + 读取）
「引擎 + 模板」：插件只是执行器，操作步骤写在「操作模板」页（存控制中心数据库），任务里选模板、填变量。
- 模板 = `bundle_id` + `vars`（变量）+ `steps`（步骤）。动作白名单：`activate`（可带 `window`）、`open`、`menu`（菜单栏路径，如 `窗口 > 备忘录`）、`key`、`type`（`method=set` 直接赋值）、`click`、`wait`、`wait_for`、`scroll`、`read`、`for_each`、`if_exists`、`human`、`screenshot`；不提供删除、执行命令、写文件。
- 元素用 AX 属性定位（`role`、`title` / `title_contains` / `title_regex`、`desc_contains`、`value_contains`、`identifier` / `identifier_contains`、`has_text`（子孙文字包含）、`has`（子孙里有满足子选择器的元素，类似 CSS `:has`）、`window`、`within`、`index`），不靠坐标。字段名照 `ax_probe` 的 `snapshot` / `describe` 结果写；不确定时用 `find` 先试匹配数。
- 变量写法：`{{变量}}`、过滤器 `{{path|basename}}`（basename / dirname / stem / trim / lower / upper / url，以及按文字截取的 `before:文字`、`after:文字`，如 `{{item.text|before:公众号|trim}}`；`re:正则` 取第 1 个分组，如 `{{item.text|re:^(\S+)}}`，正则里不能写 `|`、`{`、`}`）、`{{window.title}}`、for_each 里的 `$item`、`{{item.text}}`、`{{item.index}}`；`read` 的 `save` 里可用 `{{read.text}}`（这次读到的文字）、`{{read.title}}` 等（被读元素的属性），`save.fields` 里可用 `{{save.字段}}` 引用 `extract` 和前面 `fields` 已取到的值；`{{x|ts}}` 把「2026年11月11日 21:42」这类日期转成秒级时间戳，`{{x|int}}` 把数字文字转成整数（如网页里的时间戳）。
- 结果进媒体平台页：模板顶层写 `"platform": "wechat"` 等平台名，`item_type` 和字段按该平台专用表来（如微信公众号是 `article` + `article_id`、`title`、`content`、`create_time`…），结果会同步进平台表，在「采集结果」对应标签里展示；不写时 macOS 为 `mac_ax`、Windows 为 `win_uia`，只在「通用结果」里。
- 时间间隔：模板级 `step_delay` 是每一步执行完后的默认间隔，默认 `[0.3, 1]` 秒随机；步骤级 `delay_before` / `delay_after` 指定这一步执行前、执行后各等多久（`delay_after` 覆盖默认值）。都可以写固定秒数（`2`）或随机区间（`[1, 3]`），上限 3600 秒；超过 1 秒的等待会写进运行日志。
- 网页内核应用（Chromium / CEF / Electron）：`dom_class` 按网页 class 定位；`read` 的 `deep: true` 合并子元素文字、`save.extract` 拆成多个字段；`save.ignore_fields` 列出易变字段（如悬停时会变的整行文字 `text`），变了不算修改；`for_each` 的 `scroll_more` 处理虚拟滚动列表（边滚动边读、按内容去重）。
- 容错：`for_each` 的 `retry`（失败重试几次）、`retry_delay`、`skip_failed`（重试仍失败就跳过这一项，不中断运行）。
- 剪贴板：`{{clipboard}}` 取新复制的内容（没变化就报错，防止串号）；用到剪贴板的模板会在运行前保存、结束后还原你的剪贴板文字。过滤器支持参数，如 `{{clipboard|url|keep:id}}` 只保留链接里的 id 参数。
- 网易云音乐（3.x，CEF 内核）默认不对 AX 开放界面，需要用 `--force-renderer-accessibility` 启动（模板里写 `launch_args`）；歌曲链接只能通过右键「复制链接」获取，所以「网易云 我喜欢的音乐」模板运行时需要网易云在前台、不要操作电脑。
- 桌面 + 网页结合：`web_read` 用后台无界面浏览器（Playwright）打开链接，按 CSS 选择器 `selector` 取文字存进变量 `var`，内容在 iframe 里时用 `frame` 指定；整个运行共用一个浏览器，结束时关闭。例如网易云模板：右键「复制链接」→ `web_read` 打开 `{{clipboard|url|keep:id}}`，从 `#g_iframe` 里的 `#lyric-content` 取歌词 → 和歌名、歌手、链接一起保存。
  - `url_from`：链接取自界面上某个元素的文字（第一个链接），代替 `url`，如微信文章页 Document 的值就是文章链接。
  - `html: true`：取保留排版的 HTML（去掉脚本和事件属性，懒加载图片的 `data-src` 换成真实地址，iframe 换成提示文字），`images_var` 把正文图片地址（逗号分隔）存进另一个变量，`text_var` 把同一元素的纯文字存进变量（正文不用再从界面读，快很多）。后台浏览器不加载图片、视频和字体。
  - 浏览器默认无界面（不管节点的 HEADLESS 设置）：桌面模板运行时弹出浏览器窗口会挡住要操作的应用；要看浏览器时写 `show_browser: true`。
  - `page_vars`（html 模式）：顺便从页面取一些值存进变量，`{"变量": "CSS选择器@属性"}`，如封面 `{"article_cover": "meta[property='og:image']@content"}`；`"var:名字"` 取页面脚本里 `var 名字 = "…"` 的值，多个候选用 `|` 分隔，如公众号头像 `"var:round_head_img|hd_head_img"`。
  - 微信文章链接要用微信客户端给的完整链接（带 `key`、`pass_ticket`，即 `url_from` 文章页 Document）：去掉这些参数的规范链接请求多了会被要求验证（「环境异常」），带凭据的不会。
- 下载图片：`read` 的 `save.media` 声明哪些字段是图片——`{"cover": "cover_url", "avatar": "account_avatar", "images": "image_list", "html": "content_html", "folder": "{{save.biz}}/{{save.mid}}_{{save.idx}}", "avatar_folder": "{{save.biz}}", "referer": "https://mp.weixin.qq.com/"}`。任务参数「下载图片」（`download_media`，Mac / Windows 应用操作模板插件都有）打开时，封面和图片下载到控制中心（`ctx.save_media`，已下载的不重复下载），写进 `cover_local` / `avatar_local` / `images_local`，`html` 字段里的图片地址换成本地副本；没打开时只存原地址。`folder` 是存放目录（可用 `/` 分级，没写时用 `id` 字段、再没有用去重键），`avatar_folder` 让头像按账号只存一份。
- 媒体目录结构：`<媒体目录>/<平台>/<内容ID>/`，内容ID 可以分级。微信公众号（模板和 `wechat_search` 插件一致）是 `wechat/<biz>/avatar.png` + `wechat/<biz>/<mid>_<idx>/cover.jpg、img_01…`：一个公众号一个目录，`biz` 是公众号的永久 ID（名称会改、日期上传时拿不到，所以不用）。目录名里的 `=` 等字符会换成 `_`。数据库里存的是 `/media/…` 地址，不要手动移动文件，换位置用「系统设置」里的媒体目录；从旧的「一篇一个目录」升级用 `scripts/migrate_wechat_media.py`（默认演练，`--apply` 执行）。
- 保存时逐步校验，错误指出「第 N 步 → 字段」；运行失败时附上失败时的截图和控件树。
- 触发运行时把模板快照进运行参数（`_recipe`，含版本号），运行中修改模板不影响已在跑的运行。
- 键盘和鼠标事件只会发给最前面的应用：引擎每次按键、输入前都会确认目标应用在前台，不在就停下，避免打进别的应用。**运行期间不要操作那台电脑。** macOS 不允许后台进程在有人操作别的应用时抢焦点；引擎会先提示，并等最多 15 秒。
- 尽量写「后台模板」：`click`（AXPress，不行就选中 AXSelected）、`type` + `method=set`、`menu`、`read` 都不需要应用在前台，可以和人同时使用电脑。只有 `key`、`type`（默认模拟键盘）、坐标点击和 `scroll` 需要前台。
- VSCode 读大文件：VSCode 一次只向屏幕阅读器 / AX 开放 `editor.accessibilityPageSize` 行（默认 500），超过的部分读不到。需要在 VSCode 用户设置里调大，例如 `"editor.accessibilityPageSize": 5000`；已验证 2128 行的文件可以完整读出、逐字一致。
- 已验证：`vscode-open-read`（打开文件并读取）、`notes-read`（备忘录按关键词逐条读取，全程后台运行；窗口被关掉时用 `menu` 重新打开；纯图片的备忘录自动跳过）。
- 示例（VSCode 打开文件并读取）：
```json
{"bundle_id": "com.microsoft.VSCode", "manual_accessibility": true,
 "vars": {"path": {"default": "", "required": true, "desc": "文件绝对路径"}},
 "steps": [
   {"do": "open", "path": "{{path}}"},
   {"do": "wait_for", "target": {"role": "AXTextArea", "window": "{{path|basename}}"}, "timeout": 15},
   {"do": "read", "target": {"role": "AXTextArea", "window": "{{path|basename}}"}, "save": {"key": "{{path}}"}}]}
```

### win_uia_flow：Windows 应用操作模板（UI Automation 自动操作 + 读取）

和 `mac_ax_flow` 共用同一个模板引擎（`agent/sdk/flow.py`）和模板写法，底层换成 Windows 的 UI Automation（`uiautomation` 库，和 WechatSearchTools 是同一个）。系统相关的操作都在桌面后端里：macOS 是 `agent/sdk/desktop_mac.py`，Windows 是 `agent/sdk/desktop_win.py`。
- 模板写 `"system": "windows"`，用 `process` 指定进程名（如 `Weixin.exe`）。窗口属于别的进程时（如微信的文章、小程序窗口在 `WeChatAppEx.exe` 里），写进 `also_processes`，它们的顶层窗口也算这个应用的。应用没运行时，用 `launch_path`（程序路径）打开；不填就报错，不会自动打开。
- 选择器字段对应：`role` 写控件类型（`Button`、`Edit`、`Text`、`Pane`、`Window`、`Document`、`List`、`ListItem`…，不带 Control 后缀），`title` 系列对应 Name 和值，`identifier` 对应 AutomationId，`class_name` 对应 ClassName（完全相等），网页内容（如微信搜一搜，ClassName 是空格拼起来的网页 class）用 `dom_class` 匹配其中某一个 class（如 `header-detail`、`selected`），`value_contains` 对应 ValuePattern / LegacyIAccessible 的值（微信文章页 Document 的值是文章链接）。`subrole` 和 `menu` 动作只能用于 macOS，保存时会报错。
- 动作：`click` 先用 Invoke，再试 SelectionItem 选中，都不行才用鼠标点（需要前台）；`type` + `method=set` 用 ValuePattern 直接赋值，不需要前台；`key` 写 `ctrl+f`、`enter`，`cmd` 也会当成 `ctrl`；`type`（模拟键盘）逐字发送 Unicode，中文不受输入法影响。
- **微信 4.x 要先开一次讲述人**：微信 4.x（Qt 界面）没检测到屏幕阅读器时，只对外暴露一个空的「Weixin」窗格，搜一搜里的控件一个都看不到。在 Windows 上按 `Ctrl+Win+Enter` 打开讲述人后，控件树才出来（WechatSearchTools 也是这么做的）。
- 微信 4.x 的搜一搜是嵌在主窗口里的 Chromium 网页（进程是 `WeChatAppEx.exe`）：输入框是 `{"role": "Edit", "identifier": "weixin-search-input"}`，支持 `method=set` 直接赋值；分类标签（AI 搜索 / 全部 / 账号…）没有文字，只能按位置取（`index: 2` 是「账号」）；公众号结果是 `{"role": "Button", "dom_class": "header-detail"}`，文字形如「名称 主体 账号描述: 简介 N篇原创内容 X前更新」，用 `re` 过滤器拆字段。
- 同名窗口：`max_depth: 0` 表示只认顶层窗口本身，如 `"within": {"role": "Pane", "title": "微信", "max_depth": 0}`。
- 控件探查：`POST /api/v1/probe` 对 Windows 节点传 `process`（可加 `also_processes`），由内置的 `uia_probe` 执行，op 和返回结构与 `ax_probe` 相同；`describe` 会列出控件支持的 Pattern（有 Invoke 就能后台点击）。
- 示例（微信 4.x 搜一搜搜公众号，已在 Windows 11 + 微信 4.x 真机验证；运行前微信停在「发现 → 搜一搜」）：
```json
{"system": "windows", "process": "Weixin.exe", "also_processes": ["WeChatAppEx.exe"],
 "vars": {"keyword": {"default": "", "required": true, "label": "搜索关键词"},
          "limit": {"default": 10, "label": "最多读取几个公众号"}},
 "steps": [
   {"do": "activate"},
   {"do": "wait_for", "target": {"role": "Edit", "identifier": "weixin-search-input"}, "timeout": 20},
   {"do": "type", "target": {"role": "Edit", "identifier": "weixin-search-input"}, "method": "set", "text": "{{keyword}}", "confirm": true},
   {"do": "wait_for", "target": {"role": "Group", "class_name": "unit"}, "timeout": 15},
   {"do": "click", "target": {"role": "ListItem", "within": {"role": "Group", "class_name": "unit"}, "index": 2}},
   {"do": "wait_for", "target": {"role": "Button", "dom_class": "filter", "title": "公众号"}, "timeout": 10},
   {"do": "click", "target": {"role": "Button", "dom_class": "filter", "title": "公众号"}},
   {"do": "wait", "seconds": [2, 3]},
   {"do": "for_each", "target": {"role": "Button", "dom_class": "header-detail"}, "limit": "{{limit}}", "steps": [
     {"do": "read", "target": "$item", "save": {"key": "{{item.text|re:^(\\S+)}}", "item_type": "wechat_account", "fields": {
       "name": "{{item.text|re:^(\\S+)}}",
       "subject": "{{item.text|re:^\\S+\\s+(.*?)\\s*账号描述}}",
       "desc": "{{item.text|after:账号描述:|re:^(.*?)\\s*(?:\\d+篇原创内容)?\\s*(?:\\S+更新)?$|trim}}",
       "articles": "{{item.text|re:(\\d+)篇原创内容}}",
       "updated": "{{item.text|re:(\\S+更新)$}}"}}}]}]}
```

- 现成的微信模板放在 `recipes/` 目录（格式就是 `POST /api/v1/recipes` 的请求体，可直接导入）：
  - `wechat-sousou-account`「微信搜一搜：公众号」：按关键词搜公众号，保存名称、主体、简介、原创篇数、更新时间（上面的示例）。
  - `wechat-gzh-articles`「微信公众号：采集文章」：变量 `account`（公众号完整名称）、`limit`（最多几篇）。搜到名称完全一致的公众号 → 打开主页切到「文章」→ 逐篇点开文章卡片，直接从微信里读标题、作者、发布时间、正文，再用 `web_read`（`url_from` 文章页 + `html: true`）打开文章链接取原文 HTML 和图片地址（参考 WechatSearchTools 的 `extract_article`，但不转 Markdown、不上传）→ 关掉文章回到主页（列表不够时向下滚动加载）。详情里「原文」按公众号原样显示（iframe 隔离、不执行脚本），「纯文字」是从微信读到的正文。封面取自文章页的 `og:image`、摘要取自 `description`。任务打开「下载图片」时封面和正文图片存到控制中心，原文显示本地副本（每篇多 20～40 秒）；不打开时图片不带 Referer 直接引用微信图床。结果写 `platform: wechat`，进「采集结果 → 微信公众号」，`article_id` 和 `wechat_search` 插件一样是 `biz_mid_idx`，两边采到同一篇只有一行。实测 10 篇约 4 分钟；任务建议用「增量」模式。
- 微信 4.x 公众号主页和文章在搜一搜右侧的侧栏里，以标签页打开，文章总是新开在最右边，所以「关掉文章」= 关侧栏最后一个标签页：`{"role": "Button", "class_name": "ImageButton", "title": "关闭", "within": {"role": "Pane", "class_name": "Tab", "index": -1, "within": 侧栏}}`（`within` 里的 `index` 选第几个父元素；`DropDownTabRowView` 里那个关闭按钮是隐藏的，点了没反应）。侧栏和搜一搜是两个结构相同的 `Chrome_WidgetWin_0`，用 `has` 看里面的 Document 区分：`{"role": "Pane", "class_name": "Chrome_WidgetWin_0", "max_depth": 1, "has": {"role": "Document", "title_regex": "^(https?://|weixin://resourceid/(?!Search/))", "max_depth": 12}}`。
- 文章列表有三种卡片（当天只有一篇 / 当天头条 / 当天次条），标题的 class 不统一，统一按「含『阅读 N』那一行的卡片」匹配：`dom_class` 写列表 `["article-item", "article-item__header__extend", "js_article_card"]` + `has` 阅读数，`dedupe_by` 取标题做滚动去重。
- 文章页：点开后先 `wait_for` 标题控件 `#activity-name` 再读，否则正文还没加载出来；文章里嵌的视频等也是 `mp.weixin.qq.com` 的 Document，用 `title_regex: "^https://mp\\.weixin\\.qq\\.com/s[?/]"` 只认文章本身；正文嵌套很深，`read` 要写 `"depth": 40`，`save.extract` 才能把 `#js_content` 读全；标题和链接用 `{{read.title}}`、`{{read.text|url|keep:__biz,mid,idx,sn}}`。
- 定时运行的前提：虚拟机开着、已登录且**没锁屏**（锁屏时鼠标点击无效）、讲述人开着、微信停在搜一搜、Agent 在桌面会话里运行；运行期间不要操作那台电脑。

### 插件管理与远程下发

「插件」页可以：
- 查看每个插件在各节点上的版本，版本不一致时会标出来；
- 查看参数说明、在用任务数、近 7 天运行次数；
- 启用或停用插件：停用后不能新建任务，也不会再触发运行，定时任务也一样；
- 上传插件包，下发到指定节点，查看部署记录、取消部署、回滚。

**下发流程**（不用重启 Agent，下一次运行生效）：
1. 改好插件代码，先把 `META.version` 改大，再打包，例如 `cd agent/plugins && zip -r echo.zip echo`。
2. 在「插件」页上传。控制中心只做静态检查：zip 结构、路径安全、`plugin.py` 语法、`META` 的 name 和 version、有没有 `run`。不执行插件代码。同名同版本不能重复上传不同的内容。
3. 选择版本和目标节点，生成部署单。节点下次心跳（10 秒内）领取后：
   1. 下载插件包并核对 sha256，解压到 `agent/plugins/_stage_<名字>`；
   2. 在子进程里试导入，检查 META 和部署单一致；
   3. 把原目录移到 `agent/plugins/.backup/`（每个插件保留最近 3 份），新目录改名就位；
   4. 回报结果和新的 META。
4. 节点正在运行这个插件时，部署单显示「等运行结束」，运行完才替换，避免新旧代码混用。试导入失败时不替换，部署单显示具体报错。
5. **回滚**：把旧版本的插件包再下发一次。

**节点开关**（`agent/.env`，默认关闭）：

```
CRAWLHUB_AGENT_REMOTE_PLUGINS=update   # 只允许更新本机已有的插件
# CRAWLHUB_AGENT_REMOTE_PLUGINS=all    # 也允许安装本机没有的新插件
```

开启后，控制中心就能往这台机器推代码并执行，所以由每台节点自己决定开不开。

限制：
- 不会自动 `pip install`，新依赖要在节点上手动安装；
- `agent/sdk`、`agent/main.py` 等 Agent 核心代码不是插件，改了还是要升级并重启 Agent。

### 写新插件
在 `agent/plugins/<名字>/plugin.py` 中定义（直接调平台接口的插件，建议用 `ctx.throttle(平台名)` 节流，并在 META 里加 `"exclusive": "平台名"` 让同账号的任务互斥）：

```python
META = {"name": "xxx", "title": "...", "version": "1.0.0",
        "capabilities": ["browser"], "slot": "browser",   # browser / desktop / none
        "params": {"keyword": {"default": "", "required": True, "desc": "..."}}}

async def run(ctx, params):
    ctx.log("...")
    ctx.save_items([{"platform": "x", "item_type": "content", "item_key": "唯一ID", "keyword": "...", "data": {...}, "raw": {...}}])
    ctx.upload_artifact("screenshot", png_bytes, "a.png")
    ctx.wait_human("请扫码"); ...; ctx.human_done()
    ctx.mark_complete(True)            # 完整采完（列表从头到尾、没跳过）；不调用 = 没采完，不判断删除
    ctx.fail("need_login", "原因")      # 主动失败
```

`plugin.py` 顶层只做轻量导入，重依赖放进 `run()` 里，保证所有系统都能读到 META。重启 Agent 后插件自动上报。

参数声明里可以加：`"options"` 下拉选项；`"widget": "textarea"` 多行输入（每行一个）；`"when": {"mode": ["creator"]}` 只在另一个参数取这些值时显示，用来做「采集方式」这类分支，隐藏的参数不校验必填。定义完 `META` 后调用 `with_groups(META)`（`agent/sdk/params.py`），任务表单就按「采集什么 / 数量和筛选 / 详情和去重 / 评论 / 图片视频 / 账号和访问 / 请求节奏」分组折叠显示：常见参数按名字自动归组，特殊参数在声明里写 `"group": "<组 key>"`，没归上的进「其他」；「请求节奏」默认收起。`ctx.save_items()` 之后 `ctx.last_new` 是这批里这一轮之前没采到过的 item_key，可以用来判断「只采新的」。

## 接口

- 管理接口 `/api/v1/*`：Session 登录或请求头 `X-Admin-Token: <管理员密码>`，文档见 `/docs`
- Agent 接口 `/api/agent/v1/*`：请求头 `Authorization: Bearer <节点令牌>`

```bash
curl -H 'X-Admin-Token: 密码' -H 'Content-Type: application/json' \
  -X POST localhost:9300/api/v1/tasks -d '{"name":"知乎-大模型","plugin":"zhihu_search","params":{"keyword":"大模型","max_items":10}}'
curl -H 'X-Admin-Token: 密码' -X POST localhost:9300/api/v1/tasks/1/run
curl -H 'X-Admin-Token: 密码' 'localhost:9300/api/v1/results/export?format=csv&platform=zhihu' -o zhihu.csv
```
