"""macOS Accessibility（AX）封装，抽取自 mac_ax_demo/ax_vscode_demo.py（已在 VSCode 上验证）。

仅能在 macOS 且运行 Agent 的程序已获「辅助功能」授权时使用。
"""
import time
from typing import Callable, Iterator, Optional

import ApplicationServices as AS  # noqa: N814
import Quartz
from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication


def is_trusted() -> bool:
    return bool(AS.AXIsProcessTrusted())


def attr(el, name):
    err, value = AS.AXUIElementCopyAttributeValue(el, name, None)
    return value if err == 0 else None


def children(el) -> list:
    return list(attr(el, "AXChildren") or [])


def text_of(el) -> str:
    """节点可读文字：优先 AXValue（字符串），其次 AXTitle / AXDescription。"""
    v = attr(el, "AXValue")
    if isinstance(v, str) and v.strip():
        return v
    for name in ("AXTitle", "AXDescription"):
        t = attr(el, name)
        if isinstance(t, str) and t.strip():
            return t
    return ""


def describe(el) -> str:
    role = attr(el, "AXRole") or "?"
    t = text_of(el)
    return f'{role} "{t[:60]}"' if t else role


def walk(el, max_depth: int, path: str = "0") -> Iterator[tuple[str, int, object]]:
    """深度优先遍历，产出 (路径, 深度, 元素)。路径形如 0/3/1，用于生成稳定的结果 key。"""
    stack = [(el, path, 0)]
    while stack:
        cur, p, d = stack.pop()
        yield p, d, cur
        if d < max_depth:
            kids = children(cur)
            for i in range(len(kids) - 1, -1, -1):
                stack.append((kids[i], f"{p}/{i}", d + 1))


def find(el, pred: Callable, depth: int = 12):
    for _, _, node in walk(el, depth):
        if pred(node):
            return node
    return None


def press(el) -> bool:
    return AS.AXUIElementPerformAction(el, "AXPress") == 0


def running_app(bundle_id: str) -> Optional[NSRunningApplication]:
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)
    return apps[0] if apps else None


def app_element(bundle_id: str, manual_accessibility: bool = True, activate: bool = False):
    """取应用的 AX 根节点；Electron/Chromium 应用需打开 AXManualAccessibility 才会暴露内容。"""
    app = running_app(bundle_id)
    if app is None:
        return None
    if activate:
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
    el = AS.AXUIElementCreateApplication(app.processIdentifier())
    if manual_accessibility:
        AS.AXUIElementSetAttributeValue(el, "AXManualAccessibility", True)
        time.sleep(1.0)  # 等待 Chromium 构建无障碍树
    return el


def type_text(text: str, interval: float = 0.03):
    """用 CGEvent 逐字输入（支持中文）。"""
    for ch in text:
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(interval)


# ---------------- 模板引擎用：坐标、键盘、鼠标、截图 ----------------
# 美式键盘虚拟键码（字母数字用 CGEventKeyboardSetUnicodeString 无法配合修饰键，必须用键码）
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "esc": 53, "escape": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
}
MODIFIERS = {
    "cmd": Quartz.kCGEventFlagMaskCommand, "command": Quartz.kCGEventFlagMaskCommand,
    "shift": Quartz.kCGEventFlagMaskShift, "alt": Quartz.kCGEventFlagMaskAlternate,
    "option": Quartz.kCGEventFlagMaskAlternate, "ctrl": Quartz.kCGEventFlagMaskControl,
    "control": Quartz.kCGEventFlagMaskControl,
}


def key_combo(combo: str):
    """按组合键，如 "cmd+shift+f"、"return"、"esc"、"cmd+a"。"""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("空的快捷键")
    *mods, key = parts
    if key not in KEYCODES:
        raise ValueError(f"不支持的按键 {key}")
    flags = 0
    for m in mods:
        if m not in MODIFIERS:
            raise ValueError(f"不支持的修饰键 {m}")
        flags |= MODIFIERS[m]
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[key], down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.02)


def frame(el) -> Optional[tuple[float, float, float, float]]:
    """元素在屏幕上的 (x, y, w, h)；取不到返回 None。"""
    pos, size = attr(el, "AXPosition"), attr(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
    ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    if not (ok1 and ok2):
        return None
    return p.x, p.y, s.width, s.height


def _center(el) -> tuple[float, float]:
    f = frame(el)
    if f is None or f[2] <= 0 or f[3] <= 0:
        raise ValueError("元素没有可见位置，无法按坐标操作")
    return f[0] + f[2] / 2, f[1] + f[3] / 2


def click_at(el, double: bool = False):
    """在元素中心点用鼠标事件点击（AXPress 不支持时的兜底）。"""
    x, y = _center(el)
    pt = Quartz.CGPointMake(x, y)
    move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
    time.sleep(0.05)
    for n in range(2 if double else 1):
        for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            ev = Quartz.CGEventCreateMouseEvent(None, t, pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n + 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.03)


def scroll(el, direction: str = "down", times: int = 3, lines: int = 5):
    """把鼠标移到元素中心后滚动滚轮。"""
    x, y = _center(el)
    pt = Quartz.CGPointMake(x, y)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap,
                       Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, Quartz.kCGMouseButtonLeft))
    dy = -lines if direction == "down" else lines
    for _ in range(times):
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, dy)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.15)


def focus(el) -> bool:
    return AS.AXUIElementSetAttributeValue(el, "AXFocused", True) == 0


def screenshot(el=None) -> Optional[bytes]:
    """截取元素（通常是窗口）所在区域；el 为空时截全屏。需要「屏幕录制」权限，否则可能只截到桌面。"""
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        out = f.name
    cmd = ["screencapture", "-x"]
    f_ = frame(el) if el is not None else None
    if f_ and f_[2] > 0 and f_[3] > 0:
        cmd += ["-R", f"{int(f_[0])},{int(f_[1])},{int(f_[2])},{int(f_[3])}"]
    try:
        subprocess.run(cmd + [out], check=True, timeout=15)
        with open(out, "rb") as fh:
            return fh.read()
    except Exception:
        return None
    finally:
        try:
            import os

            os.remove(out)
        except OSError:
            pass


def describe_full(el) -> str:
    """转储用：角色 + 标题/描述/标识/值，便于照着写选择器。"""
    parts = [attr(el, "AXRole") or "?"]
    sub = attr(el, "AXSubrole")
    if sub:
        parts.append(f"[{sub}]")
    for name, label in (("AXTitle", "title"), ("AXDescription", "desc"), ("AXIdentifier", "id")):
        v = attr(el, name)
        if isinstance(v, str) and v.strip():
            parts.append(f'{label}="{v.strip()[:60]}"')
    v = attr(el, "AXValue")
    if isinstance(v, str) and v.strip():
        parts.append(f'value="{v.strip()[:60]}"')
    return " ".join(parts)


def set_value(el, text: str) -> bool:
    """直接写 AXValue（原生输入框、搜索框可用，不需要应用在前台）。"""
    return AS.AXUIElementSetAttributeValue(el, "AXValue", text) == 0


def perform(el, action: str) -> bool:
    return AS.AXUIElementPerformAction(el, action) == 0


def select(el) -> bool:
    """选中元素（表格/列表行），不需要前台。"""
    ok, settable = AS.AXUIElementIsAttributeSettable(el, "AXSelected", None)
    return bool(ok == 0 and settable) and AS.AXUIElementSetAttributeValue(el, "AXSelected", True) == 0


def right_click(el):
    """在元素中心点按鼠标右键（弹出右键菜单），需要应用在前台。"""
    x, y = _center(el)
    pt = Quartz.CGPointMake(x, y)
    for t in (Quartz.kCGEventMouseMoved, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(None, t, pt, Quartz.kCGMouseButtonRight)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.05)


def deep_text(el, max_depth: int = 8, sep: str = "\n") -> str:
    """元素自身文字；没有时按文档顺序合并子孙元素的文字（去掉连续重复）。"""
    own = text_of(el)
    if own.strip():
        return own
    parts: list[str] = []
    for _, d, node in walk(el, max_depth):
        if d == 0:
            continue
        t = text_of(node).strip()
        if t and (not parts or parts[-1] != t) and attr(node, "AXRole") in ("AXStaticText", "AXHeading", "AXLink",
                                                                           "AXTextField", "AXTextArea", "AXCell"):
            parts.append(t)
    # 标题元素和它里面的静态文字常常重复，只保留一次
    seen, out = set(), []
    for t in parts:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return sep.join(out)


def clipboard() -> tuple[int, str]:
    """(变更计数, 文本)；计数用于判断剪贴板是否有新内容。"""
    from AppKit import NSPasteboard, NSPasteboardTypeString

    pb = NSPasteboard.generalPasteboard()
    return int(pb.changeCount()), str(pb.stringForType_(NSPasteboardTypeString) or "")


def set_clipboard(text: Optional[str]):
    from AppKit import NSPasteboard, NSPasteboardTypeString

    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    if text is not None:
        pb.setString_forType_(text, NSPasteboardTypeString)


def frontmost_bundle_id() -> Optional[str]:
    """当前前台应用的 Bundle ID（实时）。

    不用 NSWorkspace.frontmostApplication：它靠运行循环里的通知刷新，在没有运行循环的长时间进程里
    会一直停留在旧值；AX 系统级元素的 AXFocusedApplication 在部分环境下返回 -25204。
    这里用系统自带的 lsappinfo 实时查询，失败时再退回 NSWorkspace。
    """
    import subprocess

    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        out = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn],
                             capture_output=True, text=True, timeout=3).stdout
        if "=" in out:
            return out.split("=", 1)[1].strip().strip('"') or None
    except Exception:
        pass
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.bundleIdentifier() if app else None


def is_frontmost(bundle_id: str) -> bool:
    return frontmost_bundle_id() == bundle_id
