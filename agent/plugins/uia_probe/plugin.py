"""Windows 控件探查（内置）：给写模板的人 / agent 看 Windows 应用的界面结构、试选择器、截图。

和 Mac 的 ax_probe 对应，参数和返回结构一致；选择器匹配用 agent/sdk/ax_select.py + Windows 后端，
和模板引擎 win_uia_flow 是同一份代码：这里 find 到几个，运行时就是几个。
绝对只读：不点击、不输入、不按键、不切前台、不打开应用，也不保存采集结果。

op：windows / snapshot / describe / find / screenshot
路径：w<窗口序号>/<子序号>/...，如 w0/3/1/12；窗口序号是该应用（含附属进程）全部顶层窗口里的顺序。
每行描述：控件类型 #AutomationId .ClassName "Name / 值"
"""

META = {
    "name": "uia_probe",
    "title": "Windows 控件探查（内置，写模板用）",
    "version": "1.0.0",
    "capabilities": ["desktop_uia"],
    "slot": "none",
    "hidden": True,
    "kind": "probe",
    "params": {
        "op": {"label": "操作", "default": "snapshot", "required": True,
               "desc": "windows / snapshot / describe / find / screenshot"},
        "process": {"label": "进程名", "default": "", "required": True, "desc": "要探查的应用进程，如 Weixin.exe"},
        "also_processes": {"label": "附属进程", "default": [], "desc": "它们的窗口也算这个应用的，如 WeChatAppEx.exe"},
        "window": {"label": "窗口标题", "default": "", "desc": "只看标题包含这段文字的窗口"},
        "path": {"label": "控件路径", "default": "", "desc": "describe / screenshot 的目标，snapshot 时只看这个子树"},
        "role": {"label": "核对类型", "default": "", "desc": "可选：路径上的控件必须是这个类型，否则报界面已变化"},
        "selector": {"label": "选择器", "default": {}, "desc": "find 用：和模板里 target 的写法一样"},
        "query": {"label": "关键词", "default": "", "desc": "snapshot 只返回文字、类型、AutomationId、类名包含它的控件及其祖先"},
        "depth": {"label": "深度", "default": 40, "desc": "遍历深度"},
        "max_nodes": {"label": "最多行数", "default": 300, "desc": "snapshot 最多返回多少行，超出截断"},
    },
}

TEXT_MAX = 80
REPEAT_MIN = 4
REPEAT_SHOW = 2
MAX_FIND = 30


async def run(ctx, params):
    import json

    import uiautomation as auto

    from agent.sdk import ax_select
    from agent.sdk.desktop_win import WinApp, WinBackend, user32

    b = WinBackend()
    op = (params.get("op") or "snapshot").strip()
    process = (params.get("process") or params.get("bundle_id") or "").strip()
    if op not in ("windows", "snapshot", "describe", "find", "screenshot"):
        ctx.fail("error", f"不支持的 op：{op}（可选 windows / snapshot / describe / find / screenshot）")
    if not process:
        ctx.fail("error", "缺少参数 process（进程名，如 Weixin.exe）")
    also = params.get("also_processes") or []
    if isinstance(also, str):
        also = [x.strip() for x in also.replace("，", ",").split(",") if x.strip()]
    app = WinApp(process=process, also=list(also))
    if not app.running():
        ctx.fail("unsupported", f"{process} 没有在运行（探查不会自动打开应用）")

    all_windows = b.windows(app)
    wfilter = (params.get("window") or "").strip()
    roots = [(i, w) for i, w in enumerate(all_windows) if not wfilter or wfilter in b.name(w)]
    depth = int(params.get("depth") or 40)

    # ---------------- 工具 ----------------
    def s(v):
        return v.strip() if isinstance(v, str) else ""

    def rid(el):
        """控件身份（同一个控件每次取到的包装对象不同，要比较 RuntimeId）。"""
        for get in (lambda: el.GetRuntimeId(), lambda: el.Element.GetRuntimeId()):
            try:
                v = get()
                if v:
                    return tuple(v)
            except Exception:  # noqa: BLE001
                pass
        f = b.frame(el)
        return (el.ProcessId, el.ControlTypeName, b.name(el), s(el.AutomationId), f)

    def label(el) -> str:
        parts = [b.role(el) or "?"]
        ident = s(b.prop(el, "identifier"))
        if ident:
            parts.append(f"#{ident[:60]}")
        cls = s(b.prop(el, "class_name"))
        if cls:
            parts.append(f".{cls[:60]}")
        t = " / ".join(dict.fromkeys(x.strip() for x in b.texts(el) if x.strip()))
        if t:
            t = t.replace("\n", " ").replace("\r", " ")
            parts.append(f'"{t[:TEXT_MAX]}{"…" if len(t) > TEXT_MAX else ""}"')
        return " ".join(parts)

    def resolve(path: str, check_role: bool = True):
        parts = path.strip().split("/")
        if not parts or not parts[0].startswith("w") or not parts[0][1:].isdigit():
            ctx.fail("error", f"路径格式不对：{path}（应形如 w0/3/1）")
        wi = int(parts[0][1:])
        if wi >= len(all_windows):
            ctx.fail("unsupported", f"窗口 w{wi} 不存在（现在有 {len(all_windows)} 个窗口），界面已经变了，请重新 snapshot")
        el = all_windows[wi]
        for p in parts[1:]:
            kids = b.children(el)
            if not p.isdigit() or int(p) >= len(kids):
                ctx.fail("unsupported", f"路径 {path} 在第 {p} 段失效：界面已经变了，请重新 snapshot")
            el = kids[int(p)]
        want = (params.get("role") or "").strip() if check_role else ""
        if want and b.role(el) != want:
            ctx.fail("unsupported", f"路径 {path} 上现在是 {b.role(el)}，不是 {want}：界面已经变了，请重新 snapshot")
        return el

    def path_index() -> dict:
        idx = {}
        for wi, w in enumerate(all_windows):
            for p, _, el in b.walk(w, depth, path=f"w{wi}"):
                idx.setdefault(rid(el), p)
        return idx

    def count(sel: dict) -> list:
        scopes = b.windows(app, (sel.get("window") or "") or wfilter or None)
        try:
            return ax_select.find_all(sel, scopes, b=b)
        except ValueError as e:
            ctx.fail("error", str(e))

    def window_info(i, w) -> dict:
        f = b.frame(w)
        try:
            hwnd = w.NativeWindowHandle
        except Exception:  # noqa: BLE001
            hwnd = 0
        return dict(path=f"w{i}", title=b.name(w), role=b.role(w), class_name=s(b.prop(w, "class_name")),
                    process=_proc(w), focused=bool(hwnd and hwnd == (user32.GetForegroundWindow() or 0)),
                    minimized=bool(hwnd and user32.IsIconic(hwnd)), frame=[round(x) for x in f] if f else None)

    def _proc(w) -> str:
        from agent.sdk.desktop_win import proc_name
        try:
            return proc_name(w.ProcessId)
        except Exception:  # noqa: BLE001
            return ""

    def done(output: dict, summary: str):
        output = {"op": op, "process": process, **output}
        ctx.set_output(output)
        ctx.log(summary)

    # ---------------- windows ----------------
    if op == "windows":
        ws = [window_info(i, w) for i, w in enumerate(all_windows)]
        return done({"windows": ws, "frontmost": b.is_frontmost(app)}, f"{len(ws)} 个窗口")

    if not roots and op != "find":
        ctx.fail("unsupported", f"{process} 没有" + (f"标题含「{wfilter}」的窗口" if wfilter else "可见的窗口（最小化到托盘？）"))

    # ---------------- snapshot ----------------
    if op == "snapshot":
        query = (params.get("query") or "").strip().lower()
        max_nodes = max(20, min(int(params.get("max_nodes") or 300), 2000))
        if params.get("path"):
            start = [(params["path"].strip(), resolve(params["path"]))]
        else:
            start = [(f"w{i}", w) for i, w in roots]
        total = 0

        def build(el, path, d):
            nonlocal total
            total += 1
            kids = b.children(el)
            txt = " ".join(x.strip() for x in b.texts(el) if x.strip())
            return {"p": path, "l": label(el), "role": b.role(el), "t": txt,
                    "id": bool(s(b.prop(el, "identifier"))),
                    "k": [build(c, f"{path}/{i}", d + 1) for i, c in enumerate(kids)] if d < depth else [],
                    "more": len(kids) if d >= depth else 0}

        trees = [build(el, p, 0) for p, el in start]

        def sig(n) -> str:
            return n["l"].split(' "')[0]

        def hits(n) -> bool:
            n["hit"] = query in n["l"].lower()
            n["sub"] = any([hits(k) for k in n["k"]])
            return n["hit"] or n["sub"]

        if query:
            for t in trees:
                hits(t)
        lines: list[str] = []
        truncated = False

        def visible(n) -> list:
            return [k for k in n["k"] if not query or k.get("hit") or k.get("sub")]

        def noise(k, parent) -> bool:
            if query and k.get("hit"):
                return False
            if not k["k"] and k["role"] == "Text" and not k["id"] \
                    and (len(k["t"]) <= 1 or (k["t"] and k["t"] in parent["t"])):
                return True
            return (not k["t"] and not k["id"] and " " not in k["l"] and all(noise(c, k) for c in k["k"]))

        def emit(n, indent, skipped=0):
            nonlocal truncated
            if len(lines) >= max_nodes:
                truncated = True
                return
            kids = [k for k in visible(n) if not noise(k, n)]
            if n["p"].count("/") > 0 and not n["t"] and not n["id"] and len(kids) == 1 \
                    and not (query and n.get("hit")):
                return emit(kids[0], indent, skipped + 1)
            note = f"  （折叠了 {skipped} 层包装）" if skipped else ""
            more = f"  （还有 {n['more']} 个子控件，加大 depth 或用 path 展开）" if n["more"] else ""
            lines.append(f"{'  ' * indent}{n['p']}  {n['l']}{note}{more}")
            i = 0
            while i < len(kids):
                j = i
                while j + 1 < len(kids) and sig(kids[j + 1]) == sig(kids[i]):
                    j += 1
                run_len = j - i + 1
                if not query and run_len >= REPEAT_MIN:
                    for k in kids[i:i + REPEAT_SHOW]:
                        emit(k, indent + 1)
                    if len(lines) < max_nodes:
                        lines.append(f"{'  ' * (indent + 1)}… 同类 {sig(kids[i])} 共 {run_len} 个"
                                     f"（{kids[i]['p']} 到 {kids[j]['p']}，用 path 查看某一个）")
                else:
                    for k in kids[i:j + 1]:
                        emit(k, indent + 1)
                i = j + 1

        for t in trees:
            emit(t, 0)
        note = "已截断：用 query 或 path 缩小范围，或加大 max_nodes" if truncated else ""
        return done({"windows": [window_info(i, w) for i, w in roots], "total": total, "shown": len(lines),
                     "truncated": truncated, "note": note, "tree": "\n".join(lines)},
                    f"共 {total} 个控件，返回 {len(lines)} 行" + ("（已截断）" if truncated else ""))

    # ---------------- describe ----------------
    if op == "describe":
        if not params.get("path"):
            ctx.fail("error", "describe 需要 path")
        el = resolve(params["path"])
        attrs = {}
        for key, get in (("ControlType", lambda: el.ControlTypeName), ("Name", lambda: el.Name),
                         ("AutomationId", lambda: el.AutomationId), ("ClassName", lambda: el.ClassName),
                         ("LocalizedControlType", lambda: el.LocalizedControlType), ("HelpText", lambda: el.HelpText),
                         ("Value", lambda: b.value(el)), ("Description", lambda: b.desc(el)),
                         ("IsEnabled", lambda: el.IsEnabled), ("IsOffscreen", lambda: el.IsOffscreen),
                         ("ProcessId", lambda: el.ProcessId), ("NativeWindowHandle", lambda: el.NativeWindowHandle)):
            try:
                v = get()
            except Exception:  # noqa: BLE001
                continue
            if isinstance(v, (str, int, float, bool)) and v != "":
                attrs[key] = v[:500] if isinstance(v, str) else v
        patterns = []
        for pname in ("InvokePattern", "ValuePattern", "SelectionItemPattern", "TogglePattern", "ExpandCollapsePattern",
                      "ScrollItemPattern", "ScrollPattern", "TextPattern", "LegacyIAccessiblePattern", "WindowPattern"):
            pid = getattr(auto.PatternId, pname, None)
            try:
                if pid is not None and el.GetPattern(pid) is not None:
                    patterns.append(pname.removesuffix("Pattern"))
            except Exception:  # noqa: BLE001
                pass
        f = b.frame(el)
        parts = params["path"].strip().split("/")
        ancestors = []
        for k in range(len(parts) - 1, 0, -1):
            p = "/".join(parts[:k])
            ancestors.append((p, resolve(p, check_role=False)))

        role = b.role(el)
        name = s(b.name(el))
        ident = s(b.prop(el, "identifier"))
        cls = s(b.prop(el, "class_name"))
        val = s(b.value(el))
        cands: list[tuple[str, dict]] = []
        if ident:
            cands.append(("AutomationId 最稳定", {"role": role, "identifier": ident}))
        if cls:
            cands.append((f"类名「{cls}」", {"role": role, "class_name": cls}))
            if name and len(name) <= 40:
                cands.append(("类名 + 文字", {"role": role, "class_name": cls, "title": name}))
        if name and len(name) <= 40:
            cands.append(("按文字，文字变了会失效", {"role": role, "title": name}))
        if val and not name and len(val) <= 40:
            cands.append(("按值", {"role": role, "value_contains": val}))
        cands.append(("只按类型", {"role": role}))
        anchor = None
        for p, a in ancestors:
            aid, acls = s(b.prop(a, "identifier")), s(b.prop(a, "class_name"))
            if aid:
                anchor = {"role": b.role(a), "identifier": aid}
            elif acls:
                anchor = {"role": b.role(a), "class_name": acls}
            elif b.role(a) in ("List", "Tree", "Table", "DataGrid", "Document", "ToolBar", "Menu", "Tab"):
                anchor = {"role": b.role(a)}
            if anchor:
                break
        me = rid(el)
        suggestions, seen = [], set()
        for why, sel in cands:
            for v in [sel] + ([{**sel, "within": anchor}] if anchor else []):
                key = repr(v)
                if key in seen:
                    continue
                seen.add(key)
                found = count(v)
                pos = next((i for i, x in enumerate(found) if rid(x) == me), -1)
                if pos < 0:
                    continue
                pick = dict(v, index=pos) if len(found) > 1 and pos > 0 else v
                suggestions.append(dict(selector=pick, count=len(found), index=pos,
                                        why=why + ("，限定在父级里" if "within" in v else ""), unique=len(found) == 1))
        suggestions.sort(key=lambda x: (not x["unique"], x["count"]))
        return done({"path": params["path"], "label": label(el), "attributes": attrs, "patterns": patterns,
                     "frame": [round(x) for x in f] if f else None, "child_count": len(b.children(el)),
                     "ancestors": [{"path": p, "label": label(a)} for p, a in ancestors[:8]],
                     "suggestions": suggestions[:8],
                     "hint": "有 Invoke 可以后台点击，有 SelectionItem 可以后台选中，有 Value 可以 type method=set 直接赋值；"
                             "都没有时 click 会用鼠标点（需要前台）"},
                    f"{label(el)}：支持 {', '.join(patterns) or '无'}，{len(suggestions)} 个候选选择器")

    # ---------------- find ----------------
    if op == "find":
        sel = params.get("selector") or {}
        if isinstance(sel, str):
            try:
                sel = json.loads(sel)
            except ValueError:
                ctx.fail("error", "selector 不是合法 JSON")
        if not isinstance(sel, dict) or not sel:
            ctx.fail("error", "find 需要 selector，如 {\"role\": \"Button\", \"title\": \"搜一搜\"}")
        if sel.get("within") == "$item":
            ctx.fail("error", "within: $item 只在 for_each 里有意义：探查时把父元素的选择器写进 within")
        found = count(sel)
        idx = path_index() if found else {}
        picked = ax_select.pick(found, sel)
        matches = []
        for i, el in enumerate(found[:MAX_FIND]):
            f = b.frame(el)
            matches.append(dict(index=i, path=idx.get(rid(el)), label=label(el), frame=[round(x) for x in f] if f else None))
        picked_index = next((i for i, x in enumerate(found) if picked is not None and x is picked), None)
        return done({"selector": sel, "count": len(found), "matches": matches, "picked_index": picked_index,
                     "note": (f"只列出前 {MAX_FIND} 个" if len(found) > MAX_FIND else "") +
                             ("；click / read 等单个目标的步骤取第 index 个（默认第 0 个），for_each 会逐个处理全部"
                              if len(found) > 1 else "")},
                    f"选择器匹配 {len(found)} 个")

    # ---------------- screenshot ----------------
    el = resolve(params["path"]) if params.get("path") else roots[0][1]
    png = b.screenshot(el)
    if not png:
        ctx.fail("unsupported", "截图失败（屏幕锁定或窗口最小化？）")
    url = ctx.upload_artifact("screenshot", png, f"probe_{process}.png")
    f = b.frame(el)
    front = b.is_frontmost(app)
    return done({"path": params.get("path") or f"w{roots[0][0]}", "label": label(el), "artifact_url": url,
                 "frame": [round(x) for x in f] if f else None, "frontmost": front,
                 "note": "" if front else "应用不在前台：截到的是屏幕上这块区域，可能被别的窗口挡住；锁屏或最小化时截不到"},
                f"已截图 {label(el)}")
