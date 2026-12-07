"""Windows 桌面后端：用 UI Automation（uiautomation 库，和 WechatSearchTools 同一个）操作和读取 Windows 应用。

接口约定见 agent/sdk/desktop.py，和 macOS 后端（desktop_mac.py）一一对应，模板引擎和选择器两边共用。

和 Mac 的对应关系：
  role        控件类型去掉 Control 后缀：Button / Edit / Text / Pane / Window / Document / List / ListItem ...
  title       Name
  identifier  AutomationId
  class_name  ClassName（如微信的 mmui::MainWindow、mmui::XTabBarItem）
  desc        HelpText，没有时取 LegacyIAccessible.Description
  value       ValuePattern.Value，没有时取 LegacyIAccessible.Value（微信文章页的 Document 里是文章链接）
应用 = 进程名（如 Weixin.exe）+ 附属进程；窗口 = 这些进程的顶层窗口。

键盘、鼠标只发给前台窗口（Windows 的限制）：Agent 要运行在已登录、没锁屏的桌面会话里（不能做成系统服务），
运行期间不要操作那台电脑。InvokePattern 点击、ValuePattern 赋值、读取不需要前台。
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Iterator, Optional

import uiautomation as auto

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

try:  # 坐标统一用物理像素（和 BoundingRectangle 一致），高分屏缩放下点击才不会偏
    auto.SetDpiAwareness(dpiAwarenessPerMonitor=True)
except Exception:  # noqa: BLE001
    pass
try:
    auto.SetGlobalSearchTimeout(2)
except Exception:  # noqa: BLE001
    pass
# 句柄类返回值按指针宽度取，64 位系统上不截断
user32.GetForegroundWindow.restype = wt.HWND


from agent.sdk.desktop_win_proc import proc_name, running_pids, window_pid  # noqa: E402,F401


@dataclass
class WinApp:
    """一个 Windows 应用：主进程名 + 附属进程（它们的窗口也算这个应用的，如微信的 WeChatAppEx.exe）。"""
    process: str
    also: list[str] = field(default_factory=list)
    launch_path: str = ""

    @property
    def id(self) -> str:
        return self.process

    @property
    def names(self) -> set[str]:
        return {self.process.lower(), *(x.lower() for x in self.also)}

    def running(self) -> bool:
        return bool(running_pids({self.process.lower()}))


# ---------------- 键盘、鼠标（SendInput） ----------------
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_WHEEL = 0x800
WHEEL_DELTA = 120


def _send(*inputs: INPUT):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise ValueError("发送键鼠事件失败（屏幕锁定、或有更高权限的窗口在前台？）")


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


def _mouse(flags: int, data: int = 0) -> INPUT:
    i = INPUT(type=0)
    i.u.mi = MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
    return i


VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "space": 0x20, "backspace": 0x08, "esc": 0x1B, "escape": 0x1B,
    "delete": 0x2E, "del": 0x2E, "forwarddelete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC,
    "]": 0xDD, "'": 0xDE,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B}
# cmd / command 当作 Ctrl：从 Mac 模板抄过来的快捷键（cmd+a、cmd+v）在 Windows 上就是 Ctrl
MODS = {"ctrl": 0x11, "control": 0x11, "cmd": 0x11, "command": 0x11, "shift": 0x10, "alt": 0x12, "option": 0x12,
        "win": 0x5B}


def key_combo(combo: str):
    """按组合键，如 ctrl+f、enter、esc、ctrl+shift+a、alt+f4。"""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("空的快捷键")
    *mods, key = parts
    if key not in VK:
        raise ValueError(f"不支持的按键 {key}")
    vks = []
    for m in mods:
        if m not in MODS:
            raise ValueError(f"不支持的修饰键 {m}（可用 ctrl / shift / alt / win）")
        vks.append(MODS[m])
    vks.append(VK[key])
    ext = lambda v: KEYEVENTF_EXTENDEDKEY if v in EXTENDED else 0  # noqa: E731
    _send(*[_key(v, 0, ext(v)) for v in vks], *[_key(v, 0, ext(v) | KEYEVENTF_KEYUP) for v in reversed(vks)])
    time.sleep(0.05)


def type_text(text: str, interval: float = 0.02):
    """逐字输入（Unicode，支持中文，不受输入法影响）；换行按回车。"""
    for ch in text:
        if ch == "\n":
            _send(_key(0x0D), _key(0x0D, 0, KEYEVENTF_KEYUP))
        elif ch != "\r":
            units = ch.encode("utf-16-le")
            codes = [int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)]
            _send(*[_key(0, c, KEYEVENTF_UNICODE) for c in codes],
                  *[_key(0, c, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP) for c in codes])
        time.sleep(interval)


def _move(x: int, y: int):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)


def click_xy(x: int, y: int, double: bool = False, right: bool = False):
    _move(x, y)
    down, up = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if right else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    for _ in range(2 if double else 1):
        _send(_mouse(down), _mouse(up))
        time.sleep(0.06)


def wheel(x: int, y: int, direction: str, notches: int):
    _move(x, y)
    delta = -WHEEL_DELTA if direction == "down" else WHEEL_DELTA
    for _ in range(notches):
        _send(_mouse(MOUSEEVENTF_WHEEL, delta))
        time.sleep(0.08)


def foreground_pid() -> int:
    hwnd = user32.GetForegroundWindow()  # 没有前台窗口时为 None
    return window_pid(hwnd) if hwnd else 0


def bring_to_front(hwnd: int) -> bool:
    """把窗口切到前台。后台进程直接 SetForegroundWindow 常被系统拒绝，先挂到当前前台线程的输入队列上。"""
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    fg = user32.GetForegroundWindow()
    cur = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_tid and fg_tid != cur and user32.AttachThreadInput(cur, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur, fg_tid, False)
    time.sleep(0.2)
    if (user32.GetForegroundWindow() or 0) != hwnd:
        # 再试一次：先按一下 Alt（系统允许刚有键盘输入的进程切前台）
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.2)
    return (user32.GetForegroundWindow() or 0) == hwnd


# ---------------- 后端 ----------------
def _p(el, pid):
    try:
        return el.GetPattern(pid)
    except Exception:  # noqa: BLE001  COM 调用失败（控件已销毁等）
        return None


def _s(v) -> str:
    return v if isinstance(v, str) else ""


class WinBackend:
    system = "windows"
    confirm_needs_front = True      # Windows 没有 AXConfirm，confirm 要按回车

    # ---------------- 元素属性 ----------------
    def role(self, el) -> str:
        try:
            return (el.ControlTypeName or "").removesuffix("Control")
        except Exception:  # noqa: BLE001
            return ""

    def value(self, el) -> str:
        p = _p(el, auto.PatternId.ValuePattern)
        if p is not None:
            try:
                v = _s(p.Value)
                if v:
                    return v
            except Exception:  # noqa: BLE001
                pass
        lp = _p(el, auto.PatternId.LegacyIAccessiblePattern)
        if lp is not None:
            try:
                return _s(lp.Value)
            except Exception:  # noqa: BLE001
                pass
        return ""

    def desc(self, el) -> str:
        try:
            h = _s(el.HelpText)
        except Exception:  # noqa: BLE001
            h = ""
        if h:
            return h
        lp = _p(el, auto.PatternId.LegacyIAccessiblePattern)
        try:
            return _s(lp.Description) if lp is not None else ""
        except Exception:  # noqa: BLE001
            return ""

    def name(self, el) -> str:
        try:
            return _s(el.Name)
        except Exception:  # noqa: BLE001
            return ""

    def prop(self, el, key: str):
        try:
            if key == "role":
                return self.role(el)
            if key in ("title",):
                return self.name(el)
            if key == "identifier":
                return _s(el.AutomationId)
            if key == "class_name":
                return _s(el.ClassName)
            if key == "desc":
                return self.desc(el)
            if key == "value":
                return self.value(el)
        except Exception:  # noqa: BLE001
            return ""
        return ""   # subrole：Windows 没有

    def dom_classes(self, el) -> list:
        """网页内容（Chromium / WebView2，如微信搜一搜）的 ClassName 是网页 class 用空格拼起来的。"""
        return (self.prop(el, "class_name") or "").split()

    def texts(self, el) -> list[str]:
        """参与文字匹配：Name 和值（ValuePattern / LegacyIAccessible）。"""
        return [t for t in (self.name(el), self.value(el)) if t]

    def children(self, el) -> list:
        try:
            return el.GetChildren()
        except Exception:  # noqa: BLE001
            return []

    def walk(self, el, max_depth: int, path: str = "0") -> Iterator[tuple[str, int, object]]:
        stack = [(el, path, 0)]
        while stack:
            cur, p, d = stack.pop()
            yield p, d, cur
            if d < max_depth:
                kids = self.children(cur)
                for i in range(len(kids) - 1, -1, -1):
                    stack.append((kids[i], f"{p}/{i}", d + 1))

    def text_of(self, el) -> str:
        """可读文字：值优先（输入框、文档链接），其次 Name、描述。"""
        for t in (self.value(el), self.name(el), self.desc(el)):
            if t.strip():
                return t
        return ""

    TEXT_ROLES = ("Text", "Hyperlink", "Edit", "Document", "ListItem", "DataItem", "Header", "HeaderItem",
                  "TreeItem", "Button", "MenuItem", "TabItem")

    def deep_text(self, el, max_depth: int = 8) -> str:
        own = self.text_of(el)
        if own.strip():
            return own
        out: list[str] = []
        for _, d, node in self.walk(el, max_depth):
            if d == 0 or self.role(node) not in self.TEXT_ROLES:
                continue
            t = self.text_of(node).strip()
            if t and t not in out:
                out.append(t)
        return "\n".join(out)

    def describe_full(self, el) -> str:
        parts = [self.role(el) or "?"]
        try:
            for label, v in (("name", self.name(el)), ("id", _s(el.AutomationId)), ("class", _s(el.ClassName)),
                             ("value", self.value(el))):
                if v.strip():
                    parts.append(f'{label}="{v.strip()[:60]}"')
        except Exception:  # noqa: BLE001
            pass
        return " ".join(parts)

    def item_attr(self, el, field: str):
        """{{item.xxx}}：name / title / value / desc / role / class_name / identifier。"""
        key = {"name": "title", "id": "identifier", "automation_id": "identifier", "class": "class_name"}.get(field, field)
        return self.prop(el, key) or ""

    def frame(self, el):
        try:
            r = el.BoundingRectangle
            return float(r.left), float(r.top), float(r.width()), float(r.height())
        except Exception:  # noqa: BLE001
            return None

    def _center(self, el) -> tuple[int, int]:
        sip = _p(el, auto.PatternId.ScrollItemPattern)
        if sip is not None:
            try:
                sip.ScrollIntoView(waitTime=0.2)
            except Exception:  # noqa: BLE001
                pass
        f = self.frame(el)
        if f is None or f[2] <= 0 or f[3] <= 0:
            raise ValueError("元素没有可见位置，无法按坐标操作")
        try:
            offscreen = bool(el.IsOffscreen)
        except Exception:  # noqa: BLE001
            offscreen = False
        if offscreen:   # 滚动后仍在可视区域外：按坐标点会点到屏幕上别的东西
            raise ValueError("元素不在可见区域（滚动后仍在窗口外），为避免点错位置已停止")
        return int(f[0] + f[2] / 2), int(f[1] + f[3] / 2)

    # ---------------- 应用与窗口 ----------------
    def windows(self, app: WinApp, title_contains: Optional[str] = None) -> list:
        names = app.names
        out = []
        for w in self.children(auto.GetRootControl()):
            try:
                if proc_name(w.ProcessId) not in names:
                    continue
            except Exception:  # noqa: BLE001
                continue
            if title_contains and title_contains not in self.name(w):
                continue
            out.append(w)
        return out

    def window_title(self, w) -> str:
        return self.name(w) if w is not None else ""

    def front_window(self, app: WinApp):
        ws = self.windows(app)
        hwnd = user32.GetForegroundWindow() or 0
        for w in ws:
            try:
                if w.NativeWindowHandle == hwnd:
                    return w
            except Exception:  # noqa: BLE001
                pass
        return ws[0] if ws else None

    def is_frontmost(self, app: WinApp) -> bool:
        return proc_name(foreground_pid()) in app.names

    def activate(self, app: WinApp, window=None):
        w = window if window is not None else self.front_window(app)
        if w is None:
            return
        try:
            hwnd = w.NativeWindowHandle
        except Exception:  # noqa: BLE001
            hwnd = 0
        if not bring_to_front(hwnd):
            try:
                w.SetFocus()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.3)

    def launch(self, app: WinApp, args: list[str]):
        if not app.launch_path:
            raise ValueError(f"{app.process} 没有运行，模板里也没写 launch_path（程序路径），没法自动打开")
        subprocess.Popen([app.launch_path, *args], cwd=os.path.dirname(app.launch_path) or None,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

    def open_target(self, app: WinApp, arg: str):
        if app.launch_path:
            subprocess.Popen([app.launch_path, str(arg)], creationflags=0x00000008 | 0x00000200)
        else:
            os.startfile(str(arg))   # noqa: S606  用默认程序打开

    # ---------------- 菜单 ----------------
    def open_menus(self, app: WinApp) -> list:
        """弹出菜单是顶层的 Menu 控件（类名常为 #32768）。"""
        out = []
        for w in self.children(auto.GetRootControl()):
            try:
                if self.role(w) == "Menu" and proc_name(w.ProcessId) in app.names:
                    out.append(w)
            except Exception:  # noqa: BLE001
                pass
        return out

    def close_menus(self, app: WinApp) -> bool:
        for _ in range(3):
            if not self.open_menus(app):
                return True
            if self.is_frontmost(app):
                try:
                    key_combo("esc")
                except ValueError:
                    pass
            time.sleep(0.3)
        return not self.open_menus(app)

    def press_menu(self, app: WinApp, path: str):
        raise ValueError("Windows 模板不支持 menu 动作：用 click 依次点菜单项")

    # ---------------- 动作 ----------------
    def press(self, el) -> bool:
        """InvokePattern（按钮、链接）；不需要前台。"""
        p = _p(el, auto.PatternId.InvokePattern)
        if p is None:
            return False
        try:
            p.Invoke(waitTime=0.1)
            return True
        except Exception:  # noqa: BLE001
            return False

    def select(self, el) -> bool:
        """SelectionItemPattern（列表项、标签页）；不需要前台。"""
        p = _p(el, auto.PatternId.SelectionItemPattern)
        if p is None:
            return False
        try:
            p.Select(waitTime=0.1)
            return True
        except Exception:  # noqa: BLE001
            return False

    def set_value(self, el, text: str) -> bool:
        p = _p(el, auto.PatternId.ValuePattern)
        if p is None:
            return False
        try:
            if p.IsReadOnly:
                return False
            p.SetValue(text, waitTime=0.1)
            return True
        except Exception:  # noqa: BLE001
            return False

    def confirm(self, el):
        self.focus(el)
        key_combo("enter")

    def focus(self, el) -> bool:
        try:
            el.SetFocus()
            return True
        except Exception:  # noqa: BLE001
            return False

    def click_at(self, el, double: bool = False):
        x, y = self._center(el)
        click_xy(x, y, double=double)

    def right_click(self, el):
        x, y = self._center(el)
        click_xy(x, y, right=True)

    def type_text(self, text: str):
        type_text(text)

    def key_combo(self, combo: str):
        key_combo(combo)

    def scroll(self, el, direction: str = "down", times: int = 3):
        x, y = self._center(el)
        wheel(x, y, direction, max(1, times) * 2)

    def screenshot(self, el=None) -> Optional[bytes]:
        """截元素所在区域（屏幕上看到的样子；被别的窗口挡住时截到的是挡住它的窗口）。"""
        target = el if el is not None else auto.GetRootControl()
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            if not target.CaptureToImage(path):
                return None
            with open(path, "rb") as f:
                data = f.read()
            return data or None
        except Exception:  # noqa: BLE001
            return None
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def clipboard(self) -> tuple[int, str]:
        try:
            text = auto.GetClipboardText() or ""
        except Exception:  # noqa: BLE001
            text = ""
        return int(user32.GetClipboardSequenceNumber()), text

    def set_clipboard(self, text: Optional[str]):
        try:
            auto.SetClipboardText(text or "")
        except Exception:  # noqa: BLE001
            pass
