"""扫描本机已安装的应用，供控制中心在任务表单里做「应用选择」下拉。

只读 Info.plist，不依赖 pyobjc；运行状态在 macOS 上用 NSWorkspace 补充（取不到就当未运行）。
Windows 节点返回正在运行、有窗口的进程（进程名如 Weixin.exe）；其他系统返回空列表。
"""
import plistlib
import re
import sys
from pathlib import Path

SEARCH_DIRS = ["/Applications", "/System/Applications", "/System/Applications/Utilities",
               "/Applications/Utilities", str(Path.home() / "Applications")]


_NAME_RE = re.compile(r'"?(CFBundleDisplayName|CFBundleName)"?\s*=\s*"((?:[^"\\]|\\.)*)"\s*;')


def _local_name(path: Path) -> str | None:
    """中文名（如「备忘录」「微信」）：新系统用 InfoPlist.loctable，老应用用 zh-Hans.lproj/InfoPlist.strings。"""
    res = path / "Contents" / "Resources"
    try:
        with open(res / "InfoPlist.loctable", "rb") as f:
            table = plistlib.load(f)
        for loc in ("zh_CN", "zh-Hans", "zh_Hans"):
            d = table.get(loc) or {}
            if d.get("CFBundleDisplayName") or d.get("CFBundleName"):
                return d.get("CFBundleDisplayName") or d.get("CFBundleName")
    except Exception:
        pass
    for lproj in ("zh-Hans.lproj", "zh_CN.lproj", "zh-CN.lproj"):
        p = res / lproj / "InfoPlist.strings"
        if not p.is_file():
            continue
        raw = p.read_bytes()
        try:
            d = plistlib.loads(raw)
            if isinstance(d, dict) and (d.get("CFBundleDisplayName") or d.get("CFBundleName")):
                return d.get("CFBundleDisplayName") or d.get("CFBundleName")
        except Exception:
            pass
        for enc in ("utf-16", "utf-8"):
            try:
                found = dict((k, v) for k, v in _NAME_RE.findall(raw.decode(enc)))
            except UnicodeError:
                continue
            if found:
                return found.get("CFBundleDisplayName") or found.get("CFBundleName")
    return None


def _read_app(path: Path) -> dict | None:
    try:
        with open(path / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
    except Exception:
        return None
    bid = info.get("CFBundleIdentifier")
    if not isinstance(bid, str) or not bid:
        return None
    name = _local_name(path) or info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem
    return {"bundle_id": bid, "name": str(name), "path": str(path),
            "version": str(info.get("CFBundleShortVersionString") or "")}


def _running_bundle_ids() -> set[str]:
    try:
        from AppKit import NSWorkspace

        return {a.bundleIdentifier() for a in NSWorkspace.sharedWorkspace().runningApplications()
                if a.bundleIdentifier()}
    except Exception:
        return set()


def _windows_apps() -> list[dict]:
    """Windows：有可见顶层窗口的进程（进程名当 bundle_id，窗口标题当名称），不用 COM，任何线程都能调。"""
    import ctypes
    import ctypes.wintypes as wt

    from agent.sdk.desktop_win_proc import proc_name

    user32 = ctypes.WinDLL("user32")
    found: dict[str, dict] = {}

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # 4=GW_OWNER：跳过弹窗
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = proc_name(pid.value)
        if exe and exe not in found and exe not in ("explorer.exe", "textinputhost.exe", "applicationframehost.exe"):
            found[exe] = {"bundle_id": exe, "name": buf.value or exe, "running": True}
        return True

    user32.EnumWindows(cb, 0)
    return sorted(found.values(), key=lambda a: a["name"].lower())


def list_apps() -> list[dict]:
    if sys.platform == "win32":
        return _windows_apps()
    if sys.platform != "darwin":
        return []
    found: dict[str, dict] = {}
    for d in SEARCH_DIRS:
        base = Path(d)
        if not base.is_dir():
            continue
        candidates = []
        for p in base.iterdir():
            if p.suffix == ".app":
                candidates.append(p)
            elif p.is_dir() and not p.name.startswith("."):
                # 一层子目录，如 /Applications/Microsoft Office/xxx.app
                try:
                    candidates.extend(c for c in p.iterdir() if c.suffix == ".app")
                except OSError:
                    pass
        for p in candidates:
            app = _read_app(p)
            if app and app["bundle_id"] not in found:
                found[app["bundle_id"]] = app
    running = _running_bundle_ids()
    for bid, app in found.items():
        app["running"] = bid in running
    return sorted(found.values(), key=lambda a: (not a["running"], a["name"].lower()))


if __name__ == "__main__":
    apps = list_apps()
    print(len(apps), "个应用")
    for a in apps[:15]:
        print(("●" if a["running"] else "○"), a["name"], a["bundle_id"])
