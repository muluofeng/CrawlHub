"""macOS 桌面后端：把 agent/sdk/ax.py（AX 接口）包装成模板引擎和选择器用的统一接口。

接口约定见 agent/sdk/desktop.py。这里的逻辑原来写在 mac_ax_flow 引擎里，搬过来时行为不变。
"""
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Iterator, Optional

from agent.sdk import ax


@dataclass
class MacApp:
    """一个正在运行的 Mac 应用：Bundle ID + AX 根元素。"""
    bundle_id: str
    el: Any

    @property
    def id(self) -> str:
        return self.bundle_id


class MacBackend:
    system = "macos"
    confirm_needs_front = False     # AXConfirm 不需要前台

    # ---------------- 元素属性 ----------------
    _PROPS = {"role": "AXRole", "subrole": "AXSubrole", "identifier": "AXIdentifier", "desc": "AXDescription",
              "value": "AXValue", "title": "AXTitle"}

    def prop(self, el, key: str):
        """选择器用的属性：role / subrole / identifier / desc / value / title；class_name 在 Mac 上没有。"""
        if key == "class_name":
            return ""
        return ax.attr(el, self._PROPS[key])

    def role(self, el) -> str:
        return ax.attr(el, "AXRole") or ""

    def dom_classes(self, el) -> list:
        return [str(c) for c in (ax.attr(el, "AXDOMClassList") or [])]

    def texts(self, el) -> list[str]:
        """参与文字匹配的属性：标题、描述、值（字符串）。"""
        out = []
        for name in ("AXTitle", "AXDescription", "AXValue"):
            v = ax.attr(el, name)
            if isinstance(v, str) and v:
                out.append(v)
        return out

    def children(self, el) -> list:
        return ax.children(el)

    def walk(self, el, max_depth: int, path: str = "0") -> Iterator[tuple[str, int, object]]:
        return ax.walk(el, max_depth, path)

    def text_of(self, el) -> str:
        return ax.text_of(el)

    def deep_text(self, el, max_depth: int = 8) -> str:
        return ax.deep_text(el, max_depth=max_depth)

    def describe_full(self, el) -> str:
        return ax.describe_full(el)

    def item_attr(self, el, field: str):
        """{{item.xxx}}：按 AX 属性名取，如 item.title → AXTitle。"""
        return ax.attr(el, "AX" + field[:1].upper() + field[1:]) or ""

    def frame(self, el):
        return ax.frame(el)

    # ---------------- 应用与窗口 ----------------
    def windows(self, app: MacApp, title_contains: Optional[str] = None) -> list:
        ws = list(ax.attr(app.el, "AXWindows") or [])
        if title_contains:
            ws = [w for w in ws if title_contains in (ax.attr(w, "AXTitle") or "")]
        return ws

    def window_title(self, w) -> str:
        return (ax.attr(w, "AXTitle") or "") if w is not None else ""

    def front_window(self, app: MacApp):
        w = ax.attr(app.el, "AXFocusedWindow") or ax.attr(app.el, "AXMainWindow")
        if w is not None:
            return w
        ws = self.windows(app)
        return ws[0] if ws else None

    def is_frontmost(self, app: MacApp) -> bool:
        return ax.is_frontmost(app.bundle_id)   # 实时查询，见 ax.frontmost_bundle_id

    def activate(self, app: MacApp, window=None):
        """把应用切到前台（可指定窗口）。后台进程调用 activateWithOptions 常被系统忽略，优先用 AXFrontmost。"""
        import ApplicationServices as AS  # noqa: N814

        if window is not None:
            AS.AXUIElementPerformAction(window, "AXRaise")
            AS.AXUIElementSetAttributeValue(window, "AXMain", True)
        for _ in range(3):
            if self.is_frontmost(app):
                return
            AS.AXUIElementSetAttributeValue(app.el, "AXFrontmost", True)
            time.sleep(0.4)
        if not self.is_frontmost(app):
            running = ax.running_app(app.bundle_id)
            if running is not None:
                from AppKit import NSApplicationActivateIgnoringOtherApps

                running.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                time.sleep(0.5)
        if not self.is_frontmost(app):
            # 最后一招：open -b 相当于在程序坞点了一下该应用，系统通常会切过去
            subprocess.run(["open", "-b", app.bundle_id], check=False)
            for _ in range(6):
                time.sleep(0.5)
                if self.is_frontmost(app):
                    break

    def open_target(self, app: MacApp, arg: str):
        subprocess.run(["open", "-b", app.bundle_id, str(arg)], check=False)

    # ---------------- 菜单 ----------------
    def open_menus(self, app: MacApp) -> list:
        """应用当前打开的菜单（右键菜单出现在窗口或应用的子元素里）。"""
        out = []
        for root in [app.el, *self.windows(app)]:
            out += [m for m in ax.children(root) if ax.attr(m, "AXRole") == "AXMenu"]
        return out

    def close_menus(self, app: MacApp) -> bool:
        """关闭所有打开的菜单并确认已关闭：先 AXCancel，不行再按 Esc。返回是否已全部关闭。"""
        for _ in range(3):
            menus = self.open_menus(app)
            if not menus:
                return True
            for m in menus:
                ax.perform(m, "AXCancel")
            time.sleep(0.3)
            if self.open_menus(app) and self.is_frontmost(app):
                try:
                    ax.key_combo("esc")
                except ValueError:
                    pass
                time.sleep(0.3)
        return not self.open_menus(app)

    def press_menu(self, app: MacApp, path: str):
        """按菜单栏路径逐级查找菜单项并 AXPress，如「窗口 > 备忘录」。失败抛 ValueError。"""
        names = [x.strip() for x in path.split(">") if x.strip()]
        node = ax.attr(app.el, "AXMenuBar")
        if node is None:
            raise ValueError("应用没有菜单栏")
        for depth, name in enumerate(names):
            # 菜单栏项 → AXMenu → 菜单项；逐级向下找标题相等的项
            cands = [c for c in ax.children(node) if (ax.attr(c, "AXTitle") or "").strip() == name]
            if not cands:
                for m in ax.children(node):
                    if ax.attr(m, "AXRole") == "AXMenu":
                        cands += [c for c in ax.children(m) if (ax.attr(c, "AXTitle") or "").strip() == name]
            if not cands:
                raise ValueError(f"菜单里找不到「{name}」（路径 {path}）")
            node = cands[0]
            if depth < len(names) - 1:
                continue
            if ax.attr(node, "AXEnabled") is False:
                raise ValueError(f"菜单项「{name}」当前不可用")
            if not ax.press(node):
                raise ValueError(f"按菜单项「{name}」失败")

    # ---------------- 动作 ----------------
    def press(self, el) -> bool:
        return ax.press(el)

    def select(self, el) -> bool:
        return ax.select(el)

    def set_value(self, el, text: str) -> bool:
        return ax.set_value(el, text)

    def confirm(self, el):
        ax.perform(el, "AXConfirm")

    def focus(self, el) -> bool:
        return ax.focus(el)

    def click_at(self, el, double: bool = False):
        ax.click_at(el, double)

    def right_click(self, el):
        ax.right_click(el)

    def type_text(self, text: str):
        ax.type_text(text)

    def key_combo(self, combo: str):
        ax.key_combo(combo)

    def scroll(self, el, direction: str = "down", times: int = 3):
        ax.scroll(el, direction, times)

    def screenshot(self, el=None) -> Optional[bytes]:
        return ax.screenshot(el)

    def clipboard(self) -> tuple[int, str]:
        return ax.clipboard()

    def set_clipboard(self, text: Optional[str]):
        ax.set_clipboard(text)
