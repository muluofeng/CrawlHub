"""AX 模板引擎：按控制中心「模板」页定义的步骤操作 Mac 应用并读取文字。

模板 = 应用 + 变量 + 步骤（打开、按键、输入、点击、等待、滚动、读取、循环、条件、转人工、截图）。
任务只需选模板、填变量；模板在触发运行时以快照形式下发（params["_recipe"]）。
"""

META = {
    "name": "mac_ax_flow",
    "title": "Mac 应用操作模板（AX 自动操作 + 读取）",
    "version": "1.3.0",
    "capabilities": ["desktop_ax"],
    "slot": "desktop",
    "params": {
        "recipe": {"label": "操作模板", "default": "", "required": True, "widget": "recipe", "desc": "要执行的模板（在「模板」页管理）"},
        "vars": {"label": "模板变量", "default": {}, "widget": "recipe_vars", "desc": "模板变量"},
        "download_media": {"label": "下载图片", "default": False,
                           "desc": "模板里声明了图片字段（save.media）时，把封面和正文图片下载到控制中心（目录在「系统设置」里配），"
                                   "原文里的图片换成本地副本，原链接失效后也能看。会占磁盘，一篇文章约几 MB"},
    },
    "fields": {"bundle_id": "应用", "recipe": "模板", "window": "窗口标题", "role": "控件角色", "text": "文字"},
}


async def run(ctx, params):
    import subprocess
    import time

    from agent.sdk import ax
    from agent.sdk.desktop_mac import MacApp, MacBackend
    from agent.sdk.flow import run_recipe

    snap = params.get("_recipe") or {}
    recipe = snap.get("definition")
    if not recipe:
        ctx.fail("error", "缺少模板快照：请在任务里选择模板后重新运行")
    if (recipe.get("system") or "macos") != "macos":
        ctx.fail("unsupported", "这是 Windows 模板，要用「Windows 应用操作模板」插件运行")
    name = snap.get("name") or params.get("recipe") or "recipe"
    bundle_id = recipe["bundle_id"]
    ctx.log(f"模板「{snap.get('title', name)}」v{snap.get('version', '?')}，应用 {bundle_id}，"
            f"共 {len(recipe.get('steps') or [])} 步，变量 {params.get('vars') or {}}")

    if not ax.is_trusted():
        ctx.fail("no_permission", "运行 Agent 的程序没有「辅助功能」权限：系统设置 → 隐私与安全性 → 辅助功能")
    if ax.running_app(bundle_id) is None:
        if not recipe.get("launch", True):
            ctx.fail("unsupported", f"应用 {bundle_id} 未运行（模板设置了 launch=false）")
        ctx.log(f"应用未运行，正在后台打开 {bundle_id}")
        args = ["open", "-g", "-b", bundle_id]                        # -g：后台打开，不抢前台
        if recipe.get("launch_args"):
            args += ["--args", *recipe["launch_args"]]
        subprocess.run(args, check=False)
        for _ in range(40):
            if ax.running_app(bundle_id):
                break
            time.sleep(0.5)
        time.sleep(3)
    el = ax.app_element(bundle_id, manual_accessibility=bool(recipe.get("manual_accessibility")))
    if el is None:
        ctx.fail("unsupported", f"找不到正在运行的应用 {bundle_id}")

    if not (ax.attr(el, "AXWindows") or []):
        ctx.log("应用当前没有打开的窗口：模板可用 menu 动作（如「窗口 > xxx」）打开", "WARN")

    run_recipe(ctx, params, recipe, name, MacApp(bundle_id, el), MacBackend())
