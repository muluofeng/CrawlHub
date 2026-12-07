"""桌面后端：模板引擎（agent/sdk/flow.py）和选择器（ax_select.py）通过它操作桌面应用，不直接碰系统接口。

  macOS   → desktop_mac.MacBackend（AX，agent/sdk/ax.py）
  Windows → desktop_win.WinBackend（UI Automation，uiautomation 库）

两个后端提供同一组方法（按需导入，Mac 上不会加载 Windows 的库，反之亦然）：
  元素：prop(el, key) role(el) dom_classes(el) texts(el) children(el) walk(el, depth, path)
        text_of(el) deep_text(el, depth) describe_full(el) item_attr(el, field) frame(el)
  应用：windows(app, title_contains) window_title(w) front_window(app) is_frontmost(app) activate(app, window)
        open_target(app, arg) open_menus(app) close_menus(app) press_menu(app, path)
  动作：press select set_value confirm focus click_at right_click type_text key_combo scroll screenshot
        clipboard set_clipboard；confirm_needs_front 表示 confirm 是否要求前台
动作失败抛 ValueError（引擎转成「第 N 步：…」的报错）。
"""


def get_backend(system: str):
    if system == "windows":
        from agent.sdk.desktop_win import WinBackend

        return WinBackend()
    from agent.sdk.desktop_mac import MacBackend

    return MacBackend()
