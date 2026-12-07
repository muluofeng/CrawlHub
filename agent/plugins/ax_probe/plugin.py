"""控件探查（内置）：给写模板的 agent / MCP 工具看界面结构、试选择器、截图。

绝对只读：不点击、不输入、不按键、不切前台、不打开应用，也不保存采集结果；
结果用 ctx.set_output 交回控制中心（运行记录的 output 字段）。
选择器匹配用 agent/sdk/ax_select.py，和模板引擎 mac_ax_flow 是同一份代码：这里 find 到几个，运行时就是几个。

op：
  windows    列出应用的窗口
  snapshot   精简控件树（折叠空壳层级、合并重复兄弟、可按 query 裁剪）
  describe   某个控件的全部属性、可执行动作、推荐选择器（每个都在真实界面上算过匹配数）
  find       在真实界面上试一个选择器：匹配数和每个匹配的摘要
  screenshot 截窗口或某个控件
路径：w<窗口序号>/<子序号>/...，如 w0/3/1/12；窗口序号是应用全部窗口里的顺序。
"""

META = {
    "name": "ax_probe",
    "title": "Mac 控件探查（内置，写模板用）",
    "version": "2.0.0",
    "capabilities": ["desktop_ax"],
    "slot": "none",          # 只读，不和正在跑的模板抢桌面槽位
    "hidden": True,          # 不出现在新建任务的插件列表里
    "kind": "probe",         # 运行记录标为「探查」，不计入采集统计
    "params": {
        "op": {"label": "操作", "default": "snapshot", "required": True,
               "desc": "windows / snapshot / describe / find / screenshot"},
        "bundle_id": {"label": "应用", "default": "", "required": True, "widget": "mac_app", "desc": "要探查的应用"},
        "window": {"label": "窗口标题", "default": "", "desc": "只看标题包含这段文字的窗口"},
        "path": {"label": "控件路径", "default": "", "desc": "describe / screenshot 的目标，snapshot 时只看这个子树"},
        "role": {"label": "核对角色", "default": "", "desc": "可选：路径上的控件必须是这个角色，否则报界面已变化"},
        "selector": {"label": "选择器", "default": {}, "desc": "find 用：和模板里 target 的写法一样"},
        "query": {"label": "关键词", "default": "", "desc": "snapshot 只返回文字、角色、identifier、class 包含它的控件及其祖先"},
        "depth": {"label": "深度", "default": 40, "desc": "遍历深度"},
        "max_nodes": {"label": "最多行数", "default": 300, "desc": "snapshot 最多返回多少行，超出截断"},
        "manual_accessibility": {"label": "开启网页内核无障碍", "default": True, "desc": "Electron / Chromium 应用需要"},
    },
}

TEXT_MAX = 80
REPEAT_MIN = 4        # 连续这么多个同类兄弟才合并
REPEAT_SHOW = 2       # 合并时展开前几个
MAX_FIND = 30


async def run(ctx, params):
    import ApplicationServices as AS  # noqa: N814

    from agent.sdk import ax, ax_select

    op = (params.get("op") or "snapshot").strip()
    bundle_id = (params.get("bundle_id") or "").strip()
    if op not in ("windows", "snapshot", "describe", "find", "screenshot"):
        ctx.fail("error", f"不支持的 op：{op}（可选 windows / snapshot / describe / find / screenshot）")
    if not bundle_id:
        ctx.fail("error", "缺少参数 bundle_id")
    if not ax.is_trusted():
        ctx.fail("no_permission", "运行 Agent 的程序没有「辅助功能」权限：系统设置 → 隐私与安全性 → 辅助功能")
    if ax.running_app(bundle_id) is None:
        ctx.fail("unsupported", f"应用 {bundle_id} 没有在运行（探查不会自动打开应用）")
    app = ax.app_element(bundle_id, manual_accessibility=bool(params.get("manual_accessibility", True)))
    if app is None:
        ctx.fail("unsupported", f"找不到正在运行的应用 {bundle_id}")

    all_windows = list(ax.attr(app, "AXWindows") or [])
    wfilter = (params.get("window") or "").strip()
    roots = [(i, w) for i, w in enumerate(all_windows) if not wfilter or wfilter in (ax.attr(w, "AXTitle") or "")]
    depth = int(params.get("depth") or 40)

    # ---------------- 工具 ----------------
    def s(v):
        return v.strip() if isinstance(v, str) else ""

    def classes(el) -> list:
        return [str(c) for c in (ax.attr(el, "AXDOMClassList") or [])]

    def label(el) -> str:
        """一行描述：角色[子角色] #identifier .class "文字"。"""
        parts = [ax.attr(el, "AXRole") or "?"]
        sub = ax.attr(el, "AXSubrole")
        if sub:
            parts[0] += f"[{sub}]"
        ident = s(ax.attr(el, "AXIdentifier"))
        if ident:
            parts.append(f"#{ident[:60]}")
        cls = classes(el)
        if cls:
            parts.append("." + ".".join(cls[:3]))
        t = " / ".join(dict.fromkeys(x.strip() for x in ax_select.texts(el) if x.strip()))
        if t:
            t = t.replace("\n", " ")
            parts.append(f'"{t[:TEXT_MAX]}{"…" if len(t) > TEXT_MAX else ""}"')
        return " ".join(parts)

    def resolve(path: str, check_role: bool = True):
        """按路径找控件；路径失效（界面变了）报错，不会悄悄换成别的控件。"""
        parts = path.strip().split("/")
        if not parts or not parts[0].startswith("w") or not parts[0][1:].isdigit():
            ctx.fail("error", f"路径格式不对：{path}（应形如 w0/3/1）")
        wi = int(parts[0][1:])
        if wi >= len(all_windows):
            ctx.fail("unsupported", f"窗口 w{wi} 不存在（现在有 {len(all_windows)} 个窗口），界面已经变了，请重新 snapshot")
        el = all_windows[wi]
        for p in parts[1:]:
            kids = ax.children(el)
            if not p.isdigit() or int(p) >= len(kids):
                ctx.fail("unsupported", f"路径 {path} 在第 {p} 段失效：界面已经变了，请重新 snapshot")
            el = kids[int(p)]
        want = (params.get("role") or "").strip() if check_role else ""
        if want and ax.attr(el, "AXRole") != want:
            ctx.fail("unsupported", f"路径 {path} 上现在是 {ax.attr(el, 'AXRole')}，不是 {want}：界面已经变了，请重新 snapshot")
        return el

    def path_index() -> dict:
        """元素 → 路径（AX 元素可以比较和哈希）。"""
        idx = {}
        for wi, w in enumerate(all_windows):
            for p, _, el in ax.walk(w, depth, path=f"w{wi}"):
                idx.setdefault(el, p)
        return idx

    def scopes_for(sel: dict) -> list:
        return ax_select.windows(app, (sel.get("window") or "") or wfilter or None)

    def count(sel: dict) -> list:
        try:
            return ax_select.find_all(sel, scopes_for(sel))
        except ValueError as e:
            ctx.fail("error", str(e))

    def window_info(i, w) -> dict:
        f = ax.frame(w)
        return dict(path=f"w{i}", title=s(ax.attr(w, "AXTitle")), main=bool(ax.attr(w, "AXMain")),
                    focused=bool(ax.attr(w, "AXFocused")), minimized=bool(ax.attr(w, "AXMinimized")),
                    frame=[round(x) for x in f] if f else None)

    def done(output: dict, summary: str):
        output = {"op": op, "bundle_id": bundle_id, **output}
        ctx.set_output(output)
        ctx.log(summary)

    # ---------------- windows ----------------
    if op == "windows":
        ws = [window_info(i, w) for i, w in enumerate(all_windows)]
        return done({"windows": ws, "frontmost": ax.is_frontmost(bundle_id)}, f"{len(ws)} 个窗口")

    if not roots and op != "find":
        ctx.fail("unsupported", f"应用 {bundle_id} 没有" + (f"标题含「{wfilter}」的窗口" if wfilter else "打开的窗口"))

    # ---------------- snapshot ----------------
    if op == "snapshot":
        query = (params.get("query") or "").strip().lower()
        max_nodes = max(20, min(int(params.get("max_nodes") or 300), 2000))
        if params.get("path"):
            start = [(params["path"].strip(), resolve(params["path"]))]
        else:
            start = [(f"w{i}", w) for i, w in roots]

        # 先建树：(路径, 元素, 一行描述, 子节点)
        total = 0

        def build(el, path, d):
            nonlocal total
            total += 1
            kids = ax.children(el)
            txt = " ".join(x.strip() for x in ax_select.texts(el) if x.strip())
            return {"p": path, "l": label(el), "role": ax.attr(el, "AXRole") or "", "t": txt,
                    "id": bool(s(ax.attr(el, "AXIdentifier"))),
                    "k": [build(c, f"{path}/{i}", d + 1) for i, c in enumerate(kids)] if d < depth else [],
                    "more": len(kids) if d >= depth else 0}

        trees = [build(el, p, 0) for p, el in start]

        def sig(n) -> str:
            return n["l"].split(' "')[0]  # 角色 + id + class，不含文字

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
            """不单独列出：按钮里的图标字形、和父级重复的文字、什么特征都没有的空容器。"""
            if query and k.get("hit"):
                return False
            if not k["k"] and k["role"] == "AXStaticText" and not k["id"] \
                    and (len(k["t"]) <= 1 or (k["t"] and k["t"] in parent["t"])):
                return True
            return (not k["t"] and not k["id"] and "." not in k["l"].split(" ")[-1] and " " not in k["l"]
                    and all(noise(c, k) for c in k["k"]))

        def emit(n, indent, skipped=0):
            nonlocal truncated
            if len(lines) >= max_nodes:
                truncated = True
                return
            kids = [k for k in visible(n) if not noise(k, n)]
            # 包装层（没有文字、没有 identifier、只有一个可见子节点）折叠掉，只在子节点那行注明跳过了几层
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
        err, names = AS.AXUIElementCopyAttributeNames(el, None)
        err2, actions = AS.AXUIElementCopyActionNames(el, None)
        attrs = {}
        for n in (names or []):
            v = ax.attr(el, n)
            if isinstance(v, (str, int, float, bool)) and v != "":
                attrs[n] = v[:500] if isinstance(v, str) else v
        cls = classes(el)
        if cls:
            attrs["AXDOMClassList"] = cls
        f = ax.frame(el)
        settable = {}
        for n in ("AXValue", "AXSelected", "AXFocused"):
            e, ok = AS.AXUIElementIsAttributeSettable(el, n, None)
            if e == 0:
                settable[n] = bool(ok)
        # 祖先链：用来挑 within
        parts = params["path"].strip().split("/")
        ancestors = []
        for k in range(len(parts) - 1, 0, -1):
            p = "/".join(parts[:k])
            ancestors.append((p, resolve(p, check_role=False)))

        role = ax.attr(el, "AXRole")
        text = next((x.strip() for x in ax_select.texts(el) if x.strip()), "")
        desc = s(ax.attr(el, "AXDescription"))
        ident = s(ax.attr(el, "AXIdentifier"))
        cands: list[tuple[str, dict]] = []
        if ident:
            cands.append(("identifier 最稳定", {"role": role, "identifier": ident}))
        for c in cls[:3]:
            cands.append((f"网页 class「{c}」", {"role": role, "dom_class": c}))
        if text and len(text) <= 40:
            cands.append(("按文字，文字变了会失效", {"role": role, "title": text}))
        if desc and desc != text:
            cands.append(("按描述", {"role": role, "desc_contains": desc[:40]}))
        cands.append(("只按角色", {"role": role}))
        # 不唯一时，加上最近一个有特征（id / class）的祖先做 within
        anchor = None
        for p, a in ancestors:
            aid, acls = s(ax.attr(a, "AXIdentifier")), classes(a)
            if aid:
                anchor = {"role": ax.attr(a, "AXRole"), "identifier": aid}
            elif acls:
                anchor = {"role": ax.attr(a, "AXRole"), "dom_class": acls[0]}
            elif ax.attr(a, "AXRole") in ("AXTable", "AXList", "AXOutline", "AXWebArea", "AXToolbar", "AXMenu"):
                anchor = {"role": ax.attr(a, "AXRole")}
            if anchor:
                break
        suggestions = []
        seen = set()
        for why, sel in cands:
            variants = [sel] + ([{**sel, "within": anchor}] if anchor else [])
            for v in variants:
                key = repr(v)
                if key in seen:
                    continue
                seen.add(key)
                found = count(v)
                pos = next((i for i, x in enumerate(found) if x == el), -1)
                if pos < 0:
                    continue          # 这个选择器找不到目标（比如祖先不在第一个匹配里）
                pick = dict(v, index=pos) if len(found) > 1 and pos > 0 else v
                suggestions.append(dict(selector=pick, count=len(found), index=pos, why=why + ("，限定在父级里" if "within" in v else ""),
                                        unique=len(found) == 1))
        suggestions.sort(key=lambda x: (not x["unique"], x["count"]))
        return done({"path": params["path"], "label": label(el), "attributes": attrs, "actions": list(actions or []),
                     "settable": settable, "frame": [round(x) for x in f] if f else None,
                     "child_count": len(ax.children(el)),
                     "ancestors": [{"path": p, "label": label(a)} for p, a in ancestors[:8]],
                     "suggestions": suggestions[:8],
                     "hint": "有 AXPress 可以后台点击；右键菜单、悬停需要前台鼠标；settable.AXValue 为真可以直接写值输入"},
                    f"{label(el)}：{len(actions or [])} 个动作，{len(suggestions)} 个候选选择器")

    # ---------------- find ----------------
    if op == "find":
        sel = params.get("selector") or {}
        if isinstance(sel, str):
            import json
            try:
                sel = json.loads(sel)
            except ValueError:
                ctx.fail("error", "selector 不是合法 JSON")
        if not isinstance(sel, dict) or not sel:
            ctx.fail("error", "find 需要 selector，如 {\"role\": \"AXButton\", \"title\": \"搜索\"}")
        if sel.get("within") == "$item":
            ctx.fail("error", "within: $item 只在 for_each 里有意义：探查时把父元素的选择器写进 within")
        found = count(sel)
        idx = path_index() if found else {}
        picked = ax_select.pick(found, sel)
        matches = []
        for i, el in enumerate(found[:MAX_FIND]):
            f = ax.frame(el)
            matches.append(dict(index=i, path=idx.get(el), label=label(el), frame=[round(x) for x in f] if f else None))
        return done({"selector": sel, "count": len(found), "matches": matches,
                     "picked_index": (found.index(picked) if picked is not None else None),
                     "note": (f"只列出前 {MAX_FIND} 个" if len(found) > MAX_FIND else "") +
                             ("；click / read 等单个目标的步骤取第 index 个（默认第 0 个），for_each 会逐个处理全部"
                              if len(found) > 1 else "")},
                    f"选择器匹配 {len(found)} 个")

    # ---------------- screenshot ----------------
    el = resolve(params["path"]) if params.get("path") else roots[0][1]

    def visible_on_screen() -> bool:
        """目标控件所在的窗口是否真的显示在屏幕上（锁屏、屏保、在别的桌面空间、最小化时都不在）。"""
        try:
            import Quartz

            wpath = (params.get("path") or f"w{roots[0][0]}").split("/")[0]
            wf = ax.frame(all_windows[int(wpath[1:])])
            if not wf:
                return True
            pid = ax.running_app(bundle_id).processIdentifier()
            infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
            for i in infos or []:
                if i.get("kCGWindowOwnerPID") != pid:
                    continue
                b = dict(i.get("kCGWindowBounds") or {})
                if all(abs(float(b.get(k, 0)) - v) <= 12 for k, v in zip(("X", "Y", "Width", "Height"), wf)):
                    return True
            return False
        except Exception:  # noqa: BLE001  判断不了就不提示
            return True

    on_screen = visible_on_screen()
    png = ax.screenshot(el)
    if not png:
        ctx.fail("unsupported", "截图失败：运行 Agent 的程序可能没有「屏幕录制」权限")
    url = ctx.upload_artifact("screenshot", png, f"probe_{bundle_id}.png")
    f = ax.frame(el)
    front = ax.is_frontmost(bundle_id)
    return done({"path": params.get("path") or f"w{roots[0][0]}", "label": label(el), "artifact_url": url,
                 "frame": [round(x) for x in f] if f else None, "frontmost": front, "on_screen": on_screen,
                 "note": ("应用窗口现在不在屏幕上显示（锁屏、屏保、在别的桌面空间或最小化），截图多半只有壁纸，"
                          "不能用来判断界面；控件信息以 snapshot / describe 为准") if not on_screen else
                         ("" if front else "应用不在前台：截到的是屏幕上这块区域，可能被别的窗口挡住")},
                f"已截图 {label(el)}")
