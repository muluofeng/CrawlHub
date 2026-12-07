"""Windows 应用操作模板：按控制中心「操作模板」页定义的步骤，用 UI Automation 操作 Windows 应用并读取文字。

和 Mac 的 mac_ax_flow 共用同一个模板引擎（agent/sdk/flow.py）和模板写法，只是底层换成 Windows 后端
（agent/sdk/desktop_win.py）。模板里 system 为 windows，用 process（进程名，如 Weixin.exe）指定应用。
"""

META = {
    "name": "win_uia_flow",
    "title": "Windows 应用操作模板（UI Automation 自动操作 + 读取）",
    "version": "1.1.0",
    "capabilities": ["desktop_uia"],
    "slot": "desktop",
    "params": {
        "recipe": {"label": "操作模板", "default": "", "required": True, "widget": "recipe", "system": "windows",
                   "desc": "要执行的模板（在「操作模板」页管理，只列出 Windows 模板）"},
        "vars": {"label": "模板变量", "default": {}, "widget": "recipe_vars", "desc": "模板变量"},
        "download_media": {"label": "下载图片", "default": False,
                           "desc": "模板里声明了图片字段（save.media）时，把封面和正文图片下载到控制中心（目录在「系统设置」里配），"
                                   "原文里的图片换成本地副本，原链接失效后也能看。会占磁盘，一篇文章约几 MB"},
    },
    "fields": {"bundle_id": "应用", "recipe": "模板", "window": "窗口标题", "role": "控件类型", "text": "文字"},
}


async def run(ctx, params):
    import time

    from agent.sdk.desktop_win import WinApp, WinBackend
    from agent.sdk.flow import run_recipe

    snap = params.get("_recipe") or {}
    recipe = snap.get("definition")
    if not recipe:
        ctx.fail("error", "缺少模板快照：请在任务里选择模板后重新运行")
    if recipe.get("system") != "windows":
        ctx.fail("unsupported", "这是 macOS 模板，要用「Mac 应用操作模板」插件运行")
    name = snap.get("name") or params.get("recipe") or "recipe"
    app = WinApp(process=recipe["process"], also=list(recipe.get("also_processes") or []),
                 launch_path=recipe.get("launch_path") or "")
    backend = WinBackend()
    ctx.log(f"模板「{snap.get('title', name)}」v{snap.get('version', '?')}，应用 {app.process}，"
            f"共 {len(recipe.get('steps') or [])} 步，变量 {params.get('vars') or {}}")

    if not app.running():
        if not recipe.get("launch", True):
            ctx.fail("unsupported", f"{app.process} 没有运行（模板设置了 launch=false）")
        ctx.log(f"{app.process} 没有运行，正在打开 {app.launch_path or '(未配置 launch_path)'}")
        try:
            backend.launch(app, list(recipe.get("launch_args") or []))
        except (ValueError, OSError) as e:
            ctx.fail("unsupported", f"打开 {app.process} 失败：{e}")
        for _ in range(60):
            if backend.windows(app):
                break
            time.sleep(0.5)
        time.sleep(3)

    if not backend.windows(app):
        ctx.log(f"{app.process} 当前没有可见窗口（最小化到托盘？）：模板第一步可以先 activate 或点托盘图标", "WARN")

    run_recipe(ctx, params, recipe, name, app, backend)
