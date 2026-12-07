"""桌面操作模板的结构与校验（macOS 用 AX，Windows 用 UI Automation，写法相同）。

模板 = 系统 + 应用 + 变量 + 步骤。步骤只能用白名单动作，保存时逐步校验，错误信息指出「第几步」。
  system=macos（默认）：bundle_id 指定应用，由 mac_ax_flow 执行
  system=windows：process 指定进程名（如 Weixin.exe），由 win_uia_flow 执行；
    role 写控件类型（Button / Edit / Text / Pane / Document ...），identifier 对应 AutomationId，
    class_name 对应 ClassName，dom_class 匹配网页内容 ClassName 里的某一个 class；不支持 menu 动作和 subrole

macOS 示例：
{
  "bundle_id": "com.microsoft.VSCode",
  "manual_accessibility": true,
  "vars": {"keyword": {"default": "", "required": true, "desc": "搜索词"}},
  "steps": [
    {"do": "activate"},
    {"do": "key", "keys": "cmd+shift+f"},
    {"do": "type", "text": "{{keyword}}"},
    {"do": "read", "target": {"role": "AXTextArea"}, "save": {"key": "{{window.title}}"}}
  ]
}

Windows 示例（微信 4.x 搜一搜，需要先开一次讲述人；完整版见「操作模板」页的 Windows 示例）：
{
  "system": "windows", "process": "Weixin.exe", "also_processes": ["WeChatAppEx.exe"],
  "steps": [
    {"do": "type", "target": {"role": "Edit", "identifier": "weixin-search-input"}, "method": "set",
     "text": "{{keyword}}", "confirm": true},
    {"do": "for_each", "target": {"role": "Button", "dom_class": "header-detail"}, "limit": 10,
     "steps": [{"do": "read", "target": "$item", "save": {"fields": {"name": "{{item.text|re:^(\\\\S+)}}"}}}]}
  ]
}
"""
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ACTIONS = ("activate", "open", "menu", "web_read", "key", "type", "click", "wait", "wait_for", "scroll", "read",
           "for_each", "if_exists", "human", "screenshot")

ACTION_DESC = {
    "activate": "激活应用到前台；window=标题包含的文字 可指定窗口",
    "open": "用该应用打开文件（path）或链接（url）",
    "menu": "按菜单栏命令，如 \"窗口 > 备忘录\"、\"文件 > 新建窗口\"（AXPress，不需要前台；仅 macOS）",
    "web_read": "用浏览器（后台无界面）打开 url（或 url_from 元素里的链接），按 CSS 选择器 selector 取文字存进变量 var（iframe 里的内容用 frame 指定）；html=true 取保留排版的 HTML，images_var 存图片地址，text_var 存纯文字",
    "key": "按快捷键，如 cmd+f、return、esc（Windows 写 ctrl+f、enter，cmd 也会当成 ctrl）",
    "type": "输入文字，支持 {{变量}}；method=set 直接给 target 赋值（不需要前台），confirm=true 赋值后触发回车",
    "click": "点击元素：先直接点（Mac 的 AXPress / Windows 的 Invoke），再尝试选中，都不行才用鼠标（需要前台）；button=right 为右键",
    "wait": "等待 seconds 秒，可写 [1, 3] 随机",
    "wait_for": "等待元素出现，超时 timeout 秒",
    "scroll": "在元素上滚动 times 次，direction=up/down",
    "read": "读取元素文字并保存为结果（all=true 读全部匹配，deep=true 合并子孙文字，save.extract 拆字段，depth=合并文字时往下几层，默认 8）",
    "for_each": "对匹配到的每个元素执行子步骤，元素用 $item 引用；scroll_more=可滚动元素 时边滚动边处理（虚拟列表）",
    "if_exists": "元素存在时执行 steps，否则执行 else",
    "human": "暂停并转人工处理（附当前截图），人工完成后继续",
    "screenshot": "截取应用窗口并作为附件上传",
}

# 每种动作的必填字段
REQUIRED = {
    "open": [("path", "url")],
    "menu": ["menu"],
    "web_read": [("url", "url_from"), "selector", "var"],
    "key": ["keys"],
    "type": ["text"],
    "click": ["target"],
    "wait": ["seconds"],
    "wait_for": ["target"],
    "read": ["target"],
    "for_each": ["target", "steps"],
    "if_exists": ["target", "steps"],
    "human": ["message"],
}


Seconds = Union[float, list[float]]


def check_seconds(v, name: str):
    """秒数：非负数字，或 [最小, 最大]（随机），上限 1 小时。"""
    if v is None:
        return
    vals = v if isinstance(v, list) else [v]
    if isinstance(v, list) and len(v) != 2:
        raise ValueError(f"{name} 写成 [最小, 最大] 两个数")
    if any(x < 0 or x > 3600 for x in vals):
        raise ValueError(f"{name} 需在 0～3600 秒之间")
    if isinstance(v, list) and v[0] > v[1]:
        raise ValueError(f"{name} 的最小值不能大于最大值")


class Selector(BaseModel):
    """元素选择器：字段之间取「与」；字符串值支持 {{变量}}。"""
    model_config = ConfigDict(extra="forbid")

    role: Optional[str] = None             # Mac：AXButton / AXTextField ...；Windows：Button / Edit / Text / Pane ...
    subrole: Optional[str] = None
    title: Optional[str] = None            # 完全相等（AXTitle / AXDescription / AXValue 任一）
    title_contains: Optional[str] = None
    title_regex: Optional[str] = None
    desc_contains: Optional[str] = None    # AXDescription 包含
    value_contains: Optional[str] = None   # AXValue 包含
    has_text: Optional[str] = None         # 元素自身或其子孙（4 层内）的文字包含，适合按内容筛选列表行
    identifier: Optional[str] = None       # Mac：AXIdentifier；Windows：AutomationId
    identifier_contains: Optional[str] = None
    # 网页元素的 class 包含该值（Mac：AXDOMClassList；Windows：网页内容的 ClassName 按空格拆开）；写列表时命中任一即可
    dom_class: Optional[Union[str, list[str]]] = None
    class_name: Optional[str] = None       # Windows 控件的 ClassName（完全相等），如 mmui::XTabBarItem（仅 Windows）
    window: Optional[str] = None           # 只在标题包含该文字的窗口里找
    within: Optional[Union["Selector", Literal["$item"]]] = None   # 先找到父元素再在它下面找；"$item"=for_each 当前元素
    has: Optional["Selector"] = None       # 子孙里有满足该选择器的元素（类似 CSS :has），用于区分列表行类型
    index: int = 0                         # 匹配到多个时取第几个；-1 表示最后一个
    max_depth: int = 40


class SaveSpec(BaseModel):
    """read 结果如何入库。"""
    model_config = ConfigDict(extra="forbid")

    item_type: str = "ax_text"
    key: Optional[str] = None              # 去重键模板，默认 窗口标题 + 文字哈希
    keyword: Optional[str] = None          # 默认取变量 keyword
    fields: dict[str, str] = {}            # 额外字段模板，如 {"link": "{{clipboard}}"}
    extract: dict[str, "Selector"] = {}    # 从读取的元素里按选择器取子元素文字，如 {"title": {"dom_class": "title"}}
    ignore_fields: list[str] = []          # 易变字段（播放量、整行文字等）：变了不算「修改」
    media: Optional["MediaSpec"] = None    # 哪些字段是图片：任务打开「下载图片」时下载到控制中心


class MediaSpec(BaseModel):
    """save.media：任务打开「下载图片」时，按这些字段下载封面和图片，写进 cover_local / images_local，原文 HTML 换成本地副本。"""
    model_config = ConfigDict(extra="forbid")

    cover: Optional[str] = None            # 封面地址所在字段，如 cover_url
    avatar: Optional[str] = None           # 作者 / 公众号头像地址所在字段，下载后写进 avatar_local
    images: Optional[str] = None           # 图片地址（逗号分隔）所在字段，如 image_list
    html: Optional[str] = None             # 原文 HTML 所在字段：其中的图片地址换成本地副本
    id: Optional[str] = None               # 存放目录用哪个字段（默认去重键），如 article_id
    folder: Optional[str] = None           # 存放目录模板（优先于 id），可用 / 分级，如 {{save.biz}}/{{save.mid}}_{{save.idx}}
    avatar_folder: Optional[str] = None    # 头像的存放目录模板，如 {{save.biz}}：同一个账号的头像只存一份
    referer: Optional[str] = None          # 下载时带的 Referer


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    do: Literal[ACTIONS]  # type: ignore[valid-type]
    note: Optional[str] = None                     # 备注，日志里显示
    optional: bool = False                         # 失败时只记警告，继续下一步
    target: Optional[Union[Selector, Literal["$item"]]] = None
    text: Optional[str] = None
    keys: Optional[str] = None
    path: Optional[str] = None
    url: Optional[str] = None
    seconds: Optional[Seconds] = None
    delay_before: Optional[Seconds] = None         # 执行这一步之前等待
    delay_after: Optional[Seconds] = None          # 执行这一步之后等待（覆盖模板的 step_delay）
    timeout: float = 10
    direction: Literal["up", "down"] = "down"
    times: int = 3
    limit: Optional[Union[int, str]] = None        # for_each 最多处理多少个，支持 "{{max_items}}"
    steps: Optional[list["Step"]] = None
    else_: Optional[list["Step"]] = None
    all: bool = False                              # read：读取全部匹配元素
    deep: bool = False                             # read：元素自身没有文字时，合并子孙元素的文字
    depth: Optional[int] = Field(None, ge=1, le=60)   # read：deep 和 save.extract 合并子孙文字时最多往下几层（默认 8；文章正文常要 20+）
    button: Literal["left", "right"] = "left"      # click：right=鼠标右键（弹出右键菜单，需前台）
    scroll_more: Optional[Selector] = None         # for_each：处理完可见元素后滚动该元素加载更多（虚拟列表）
    max_scrolls: int = 200                         # for_each + scroll_more：最多滚动次数
    retry: int = 0                                 # for_each：某一项的子步骤失败时重试几次
    retry_delay: Optional[Seconds] = None          # for_each：重试前等待，默认 1.5 秒
    dedupe_by: Optional[Selector] = None           # for_each + scroll_more：用元素里的这个子元素文字判断是否处理过（默认整行文字）
    skip_failed: bool = False                      # for_each：重试仍失败就跳过这一项（记警告），不中断整个运行
    save: Optional[SaveSpec] = None
    message: Optional[str] = None
    window: Optional[str] = None                   # activate：把标题包含该文字的窗口提到最前
    menu: Optional[str] = None                     # menu：菜单路径，用 > 分隔
    selector: Optional[str] = None                 # web_read：CSS 选择器
    frame: Optional[str] = None                    # web_read：内容在 iframe 里时，iframe 的 CSS 选择器
    var: Optional[str] = None                      # web_read：结果存进这个变量，后续步骤用 {{变量名}} 引用
    url_from: Optional[Union["Selector", Literal["$item"]]] = None   # web_read：链接取自这个元素的文字（第一个链接），代替 url
    html: bool = False                             # web_read：取清洗过的 HTML（保留排版，图片换成真实地址）而不是文字
    images_var: Optional[str] = None               # web_read html=true：正文里图片的地址（逗号分隔）存进这个变量
    text_var: Optional[str] = None                 # web_read html=true：同一元素的纯文字（正文）存进这个变量
    show_browser: bool = False                     # web_read：显示浏览器窗口（默认无界面，避免挡住要操作的应用）
    page_vars: dict[str, str] = {}                 # web_read html=true：再从页面取一些值，{"变量": "CSS选择器@属性"}，如封面 meta[property='og:image']@content
    method: Literal["keys", "set"] = "keys"        # type：keys=模拟键盘（需前台）；set=直接写 AXValue（后台可用）
    confirm: bool = False                          # type method=set：赋值后执行 AXConfirm（相当于回车）

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _rename_else(cls, v: Any):
        if isinstance(v, dict) and "else" in v:
            v = dict(v)
            v["else_"] = v.pop("else")
        return v

    @model_validator(mode="after")
    def _check_required(self):
        for f in REQUIRED.get(self.do, []):
            names = f if isinstance(f, tuple) else (f,)
            if all(getattr(self, n) in (None, "", []) for n in names):
                raise ValueError(f"动作 {self.do} 需要字段 {' 或 '.join(names)}")
        for name in ("seconds", "delay_before", "delay_after", "retry_delay"):
            check_seconds(getattr(self, name), name)
        if self.do == "type" and self.method == "set" and not self.target:
            raise ValueError("type 用 method=set 时需要 target（要赋值的输入框）")
        if self.target == "$item" and self.do in ("for_each",):
            raise ValueError("for_each 的 target 不能是 $item")
        return self


class VarSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default: Any = ""
    required: bool = False
    label: str = ""            # 中文名称，表单里显示；不填时取 desc 的第一句
    desc: str = ""


SYSTEMS = {"macos": "mac_ax_flow", "windows": "win_uia_flow"}   # 系统 → 执行模板的插件


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system: Literal["macos", "windows"] = "macos"
    bundle_id: Optional[str] = None        # macOS：应用的 Bundle ID
    process: Optional[str] = None          # Windows：主进程名，如 Weixin.exe
    also_processes: list[str] = []         # Windows：这些进程的窗口也算这个应用的（如微信的 WeChatAppEx.exe）
    launch_path: Optional[str] = None      # Windows：应用没运行时用这个程序路径打开（不填就不自动打开）
    manual_accessibility: bool = False     # Electron / Chromium 应用需要 true（仅 macOS）
    launch: bool = True                    # 应用未运行时自动打开
    launch_args: list[str] = []            # 启动参数，如网易云需要 ["--force-renderer-accessibility"] 才暴露界面
    platform: Optional[str] = None         # 结果的 platform 字段，默认 macOS 为 mac_ax、Windows 为 win_uia
    step_delay: Seconds = [0.3, 1.0]       # 每一步执行后的默认间隔（秒），可写固定值或 [最小, 最大] 随机
    vars: dict[str, VarSpec] = {}
    steps: list[Step]

    @model_validator(mode="after")
    def _check(self):
        check_seconds(self.step_delay, "step_delay")
        if self.system == "macos":
            if not self.bundle_id:
                raise ValueError("macOS 模板需要 bundle_id")
            for f in ("process", "launch_path"):
                if getattr(self, f):
                    raise ValueError(f"{f} 只用于 Windows 模板（system 设为 windows）")
            if self.also_processes:
                raise ValueError("also_processes 只用于 Windows 模板（system 设为 windows）")
        else:
            if not self.process:
                raise ValueError("Windows 模板需要 process（进程名，如 Weixin.exe）")
            if self.bundle_id:
                raise ValueError("Windows 模板用 process 指定应用，不用 bundle_id")
            if self.manual_accessibility:
                raise ValueError("manual_accessibility 只用于 macOS 模板")
        _check_steps(self.steps, self.system, "")
        return self

    @property
    def app_id(self) -> str:
        return (self.bundle_id if self.system == "macos" else self.process) or ""


_MAC_ONLY_SEL = ("subrole",)
_WIN_ONLY_SEL = ("class_name",)


def _check_selector(sel: Optional["Selector"], system: str, where: str):
    if sel is None or not isinstance(sel, Selector):
        return
    bad = _MAC_ONLY_SEL if system == "windows" else _WIN_ONLY_SEL
    for f in bad:
        if getattr(sel, f):
            raise ValueError(f"{where}{f} 只能用于 {'macOS' if system == 'windows' else 'Windows'} 模板")
    if system == "windows" and sel.role and sel.role.startswith("AX"):
        raise ValueError(f"{where}role 写成了 Mac 的 {sel.role}：Windows 写控件类型，如 Button、Edit、Text、Pane")
    for sub in (sel.within, sel.has):
        _check_selector(sub if isinstance(sub, Selector) else None, system, where)


def _check_steps(steps: Optional[list["Step"]], system: str, prefix: str):
    """按系统检查动作和选择器字段（嵌套的子步骤也查）。"""
    for i, st in enumerate(steps or [], 1):
        where = f"{prefix}第 {i} 步 → " if not prefix else f"{prefix}{i} → "
        if system == "windows" and st.do == "menu":
            raise ValueError(f"{where}Windows 模板不支持 menu 动作：用 click 依次点菜单项")
        for sel in (st.target, st.scroll_more, st.dedupe_by, st.url_from):
            _check_selector(sel if isinstance(sel, Selector) else None, system, where)
        if st.save:
            for sel in st.save.extract.values():
                _check_selector(sel, system, where)
        _check_steps(st.steps, system, f"{where}子步骤 ")
        _check_steps(st.else_, system, f"{where}else 子步骤 ")


def _loc_text(loc: tuple) -> str:
    """把 ('steps', 3, 'steps', 0, 'target') 转成「第 4 步 → 子步骤 1 → target」。"""
    parts, i = [], 0
    while i < len(loc):
        k = loc[i]
        if k in ("steps", "else_") and i + 1 < len(loc) and isinstance(loc[i + 1], int):
            prefix = "第" if not parts else ("子步骤" if k == "steps" else "else 子步骤")
            parts.append(f"{prefix} {loc[i + 1] + 1} 步" if prefix == "第" else f"{prefix} {loc[i + 1] + 1}")
            i += 2
            continue
        if isinstance(k, str) and not k.startswith(("Selector", "literal", "function")):
            parts.append(k)
        i += 1
    return " → ".join(parts) or "模板"


def validate_recipe(definition: dict) -> Recipe:
    """校验模板，失败抛 ValueError，信息形如「第 3 步 → target → role：…」。"""
    try:
        return Recipe.model_validate(definition)
    except ValidationError as e:
        errs = e.errors()
        # target 是「选择器 | "$item"」联合类型，选择器写错时 "$item" 分支的报错是噪音
        main = [x for x in errs if not any(isinstance(k, str) and k.startswith("literal[") for k in x["loc"])]
        msgs = []
        for err in (main or errs)[:5]:
            msgs.append(f"{_loc_text(err['loc'])}：{_zh(err)}")
        raise ValueError("；".join(msgs)) from None


def _zh(err: dict) -> str:
    t = err["type"]
    if t == "extra_forbidden":
        return "不支持的字段"
    if t == "missing":
        return "缺少该字段"
    if t == "literal_error":
        return f"只能是 {err.get('ctx', {}).get('expected', '')}"
    if t.endswith(("_type", "_parsing")):
        return f"类型不对（{err['msg']}）"
    return err["msg"].removeprefix("Value error, ")


def recipe_doc() -> dict:
    """给前端展示的动作说明。"""
    return {"actions": ACTION_DESC, "selector_fields": list(Selector.model_fields), "systems": SYSTEMS}


def recipe_system(definition: dict) -> str:
    return (definition or {}).get("system") or "macos"


def recipe_plugin(definition: dict) -> str:
    """执行这个模板的插件名。"""
    return SYSTEMS[recipe_system(definition)]
