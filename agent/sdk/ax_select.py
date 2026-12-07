"""选择器匹配：模板引擎（agent/sdk/flow.py）和控件探查（ax_probe / uia_probe）共用这一份。

探查时 find 匹配到几个，模板运行时就是几个——两边调用的是同一段代码。
属性通过桌面后端读取（agent/sdk/desktop.py），所以 macOS（AX）和 Windows（UI Automation）共用；
不传后端 b 时按 macOS 处理（兼容 ax_probe 等老代码）。
选择器字段（与 server/recipes.py 的 Selector 对应）：
  role / subrole（仅 Mac）/ identifier / identifier_contains / dom_class（网页 class，可写列表=命中任一）/ class_name（仅 Windows）/
  title（文字完全相等）/ title_contains / title_regex / desc_contains / value_contains /
  has_text（自身或 4 层内子元素的文字包含）/ has（子元素满足另一个选择器）/
  window（窗口标题包含）/ within（先找父元素，再在它下面找）/ index / max_depth
"""
import re
from typing import Callable, Optional

COND_KEYS = ("role", "subrole", "identifier", "identifier_contains", "dom_class", "class_name", "title",
             "title_contains", "title_regex", "desc_contains", "value_contains", "has_text", "has")
DEFAULT_DEPTH = 40

_mac = None


def _b(b):
    """没传后端时用 macOS 后端（延迟导入：Windows 上不加载 AX 库）。"""
    global _mac
    if b is not None:
        return b
    if _mac is None:
        from agent.sdk.desktop_mac import MacBackend

        _mac = MacBackend()
    return _mac


def texts(el, b=None) -> list[str]:
    """参与文字匹配的属性：Mac 是标题、描述、值；Windows 是 Name、值。"""
    return _b(b).texts(el)


def match(el, sel: dict, b=None) -> bool:
    """元素是否满足选择器里的条件（只看 COND_KEYS，不处理 within / window / index）。"""
    b = _b(b)
    if sel.get("role") and b.prop(el, "role") != sel["role"]:
        return False
    if sel.get("subrole") and b.prop(el, "subrole") != sel["subrole"]:
        return False
    if sel.get("identifier") and b.prop(el, "identifier") != sel["identifier"]:
        return False
    if sel.get("identifier_contains") and sel["identifier_contains"] not in (b.prop(el, "identifier") or ""):
        return False
    if sel.get("class_name") and b.prop(el, "class_name") != sel["class_name"]:
        return False
    if sel.get("dom_class"):
        want = sel["dom_class"] if isinstance(sel["dom_class"], list) else [sel["dom_class"]]
        if not set(want) & set(b.dom_classes(el)):
            return False
    ts = None
    if sel.get("title") is not None:
        ts = b.texts(el)
        if sel["title"] not in [t.strip() for t in ts]:
            return False
    if sel.get("title_contains"):
        ts = ts if ts is not None else b.texts(el)
        if not any(sel["title_contains"] in t for t in ts):
            return False
    if sel.get("title_regex"):
        ts = ts if ts is not None else b.texts(el)
        if not any(re.search(sel["title_regex"], t) for t in ts):
            return False
    if sel.get("desc_contains"):
        d = b.prop(el, "desc")
        if not (isinstance(d, str) and sel["desc_contains"] in d):
            return False
    if sel.get("value_contains"):
        v = b.prop(el, "value")
        if not (isinstance(v, str) and sel["value_contains"] in v):
            return False
    if sel.get("has_text"):
        kw = str(sel["has_text"])
        if not any(kw in t for _, _, node in b.walk(el, 4) for t in b.texts(node)):
            return False
    if sel.get("has"):
        sub = {k: v for k, v in sel["has"].items() if k in COND_KEYS}
        depth = int(sel["has"].get("max_depth") or 6)
        if not any(d > 0 and match(node, sub, b) for _, d, node in b.walk(el, depth)):
            return False
    return True


def windows(app, title_contains: Optional[str] = None, b=None) -> list:
    """应用的窗口。b 为空时 app 是 Mac 应用的 AX 根元素（ax_probe 的老用法）。"""
    if b is None:
        from agent.sdk import ax

        ws = list(ax.attr(app, "AXWindows") or [])
        if title_contains:
            ws = [w for w in ws if title_contains in (ax.attr(w, "AXTitle") or "")]
        return ws
    return b.windows(app, title_contains)


def find_all(sel: dict, scopes: list, item_el=None, on_hit: Optional[Callable] = None, b=None) -> list:
    """按选择器找出所有匹配元素（文档顺序）。

    scopes：在哪些元素下查找（通常是应用的窗口，已按 sel["window"] 过滤）
    item_el：within 为 "$item" 时的当前循环元素
    on_hit(scope)：某个 scope 下有匹配时回调（引擎用来记住结果所在窗口）
    """
    b = _b(b)
    if sel.get("within") == "$item":
        if item_el is None:
            raise ValueError("within: $item 只能在 for_each 的子步骤中使用")
        scopes = [item_el]
    elif sel.get("within"):
        parents = find_all(sel["within"], scopes, item_el, on_hit, b)   # 父元素所在窗口也要回调
        # 父元素匹配到多个时取第一个；within 里写了 index（如 -1 = 最后一个）就按 index 取
        parent = pick(parents, sel["within"])
        scopes = [parent] if parent is not None else []
    depth = int(sel.get("max_depth") or DEFAULT_DEPTH)
    cond = {k: v for k, v in sel.items() if k in COND_KEYS}
    found = []
    for scope in scopes:
        hit = False
        for _, d, el in b.walk(scope, depth):
            if d == 0 and sel.get("within"):
                continue  # 不把父元素自身算进去
            if cond and match(el, cond, b):
                found.append(el)
                hit = True
        if hit and on_hit is not None:
            on_hit(scope)
    return found


def pick(els: list, sel: dict):
    """按 index 取一个（支持负数）；没有返回 None。"""
    if not els:
        return None
    idx = int(sel.get("index", 0) or 0)
    try:
        return els[idx]
    except IndexError:
        return None
