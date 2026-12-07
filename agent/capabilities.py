"""能力探测与插件发现。

插件约定：agent/plugins/<名称>/plugin.py 中定义
    META = {"name", "title", "version", "capabilities": [...], "slot": "browser|desktop|none",
            "params": {参数名: {"default", "required", "desc"}}, "fields": {...}}
    async def run(ctx, params): ...
plugin.py 顶层只允许轻量导入（重依赖放到 run 内部），保证在任何系统上都能读取 META。
"""
import importlib
import importlib.util
import pkgutil
import platform
import shutil
import sys

from agent import plugins as plugins_pkg


def detect_capabilities() -> list[str]:
    caps = [f"os:{sys.platform}"]
    if importlib.util.find_spec("playwright") is not None:
        caps.append("browser")
    if shutil.which("node"):
        caps.append("nodejs")
    if sys.platform.startswith("linux") and "browser" in caps:
        from agent.sdk.browser import has_cjk_fonts
        if not has_cjk_fonts():
            caps.append("no_cjk_fonts")      # 只是提示，不影响派任务；节点页标红
    if sys.platform == "win32" and importlib.util.find_spec("uiautomation") is not None:
        caps.append("desktop_uia")           # Windows 控件读取 / 操作（UI Automation）
    if sys.platform == "darwin":
        try:
            import ApplicationServices as AS  # noqa: N814

            caps.append("desktop_ax" if AS.AXIsProcessTrusted() else "desktop_ax_untrusted")
        except ImportError:
            pass
    return caps


def os_name() -> str:
    return f"{platform.system()} {platform.release()}"[:32]


def _plugin_dirs():
    """插件包目录；跳过 _stage_*（远程安装的临时目录）等以 _ 或 . 开头的目录。"""
    return [m for m in pkgutil.iter_modules(plugins_pkg.__path__) if m.ispkg and not m.name.startswith(("_", "."))]


def discover_plugins() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for m in _plugin_dirs():
        try:
            mod = importlib.import_module(f"agent.plugins.{m.name}.plugin")
        except Exception as e:  # 插件导入失败不影响其他插件
            print(f"[agent] 插件 {m.name} 加载失败：{e}", file=sys.stderr)
            continue
        meta = dict(getattr(mod, "META", {}))
        if meta.get("name") and hasattr(mod, "run"):
            found[meta["name"]] = meta
    return found


def load_plugin(name: str):
    errors = []
    for m in _plugin_dirs():
        try:
            mod = importlib.import_module(f"agent.plugins.{m.name}.plugin")
        except Exception as e:  # noqa: BLE001  别的插件坏了不影响这个
            errors.append(f"{m.name}: {type(e).__name__}: {e}")
            continue
        if getattr(mod, "META", {}).get("name") == name:
            return mod
    raise LookupError(f"本节点没有插件 {name}" + (f"（加载失败的插件：{'；'.join(errors)}）" if errors else ""))
