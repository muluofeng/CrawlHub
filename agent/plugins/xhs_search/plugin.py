"""小红书采集插件：关键词搜索 / 博主主页 / 指定笔记，可带评论。

以 MediaCrawler 小红书模块为蓝本（见 client.py / helper.py / login.py 文件头与 LICENSE_MediaCrawler.txt）：
浏览器负责扫码登录与维护 cookie，数据通过 httpx 调小红书接口获取，请求头签名由 xhshow 库（MIT）计算。
仅供个人学习研究使用，请控制频率。结果写入通用表后同步到 xhs_note / xhs_note_comment。
"""

from agent.sdk.gate import RECENT_PARAMS, gate_params
from agent.sdk.params import with_groups

META = {
    "name": "xhs_search",
    "title": "小红书采集（关键词 / 博主主页 / 指定笔记）",
    "version": "2.6.1",
    "noun": "笔记",
    "mode_defaults": {"search": {"sort": "popularity_descending"}},
    "capabilities": ["browser"],
    "slot": "browser",
    "exclusive": "xhs",        # 同一节点同时只跑一个小红书任务（同一账号、同一浏览器目录）
    "default_daily_limit": 600,   # 账号没单独设置每日上限时用这个（在「账号」页按账号改）
    "account_platform": "xhs",
    "params": {
        "mode": {"label": "采集方式", "default": "search", "desc": "按关键词搜、采某几个博主主页上的笔记，或者直接采指定的笔记",
                 "options": [{"value": "search", "label": "关键词搜索"}, {"value": "creator", "label": "博主主页"},
                             {"value": "detail", "label": "指定笔记"}]},
        "keyword": {"label": "搜索关键词", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["search"]},
                    "desc": "每行一个（也可以用逗号隔开）。多个关键词依次各搜一遍，每个词最多采「最多笔记数」篇；同一篇笔记只存一份"},
        "creator_urls": {"label": "博主主页", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：博主主页链接（https://www.xiaohongshu.com/user/profile/…，最好带 xsec_token）、"
                                 "xhslink.com 分享短链，或用户 ID"},
        "note_urls": {"label": "笔记链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                      "desc": "每行一个：笔记链接（/explore/…，要带 xsec_token，从网页地址栏或分享里复制完整链接）或 xhslink.com 分享短链"},
        "max_items": {"label": "最多笔记数", "default": 20, "when": {"mode": ["search", "creator"]},
                      "desc": "关键词搜索：每个关键词最多采多少篇（上限 200）；博主主页：每个博主最多采多少篇（上限 1000，从最新发布的往前采）"},
        "only_new": {"label": "只采新发布的", "default": False, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的笔记就停（置顶的不算），适合定时盯博主：每次只采上次之后新发的"},
        **RECENT_PARAMS,
        "max_comments": {"label": "每篇最多评论数", "default": 20, "desc": "每篇笔记最多一级评论数，0 表示不抓评论"},
        **gate_params("笔记"),
        "with_sub_comments": {"label": "抓子评论", "default": False, "desc": "是否抓评论下的回复"},
        "max_sub_comments": {"label": "每条评论最多回复数", "default": 10,
                             "desc": "开了抓子评论时，每条一级评论最多抓多少条回复；0 表示不限（热门内容一条评论下可能有上千条回复，很耗额度）"},
        "sort": {"label": "排序", "when": {"mode": ["search"]}, "options": [{"value": "general", "label": "综合"},
                                             {"value": "popularity_descending", "label": "最热"},
                                             {"value": "time_descending", "label": "最新"}],
                 "default": "general", "desc": "搜索结果排序方式"},
        "note_type": {"label": "笔记类型", "when": {"mode": ["search"]}, "options": [{"value": "0", "label": "全部"}, {"value": "1", "label": "视频"},
                                                    {"value": "2", "label": "图文"}], "default": "0", "desc": "只搜视频或图文"},
        "fetch_detail": {"label": "抓笔记详情", "default": True,
                         "desc": "每篇笔记多请求一次详情，拿正文、图片、发布时间、IP 属地、评论 / 收藏 / 分享数；关掉只有列表里的标题、封面和点赞"
                                 "（指定笔记方式总是请求详情）"},
        "download_media": {"label": "下载封面和图片", "default": False,
                           "desc": "存到控制中心（目录在「系统设置」里配），结果页优先显示本地副本，不怕平台地址过期（几个小时就失效）。"
                                   "已经下载过的不会重复下载"},
        "download_video": {"label": "同时下载视频", "default": False, "when": {"download_media": ["true"]},
                           "desc": "视频很占空间（约 10MB 一个），按需打开"},
        "show_browser": {"label": "显示浏览器窗口", "default": False,
                         "desc": "在节点电脑上弹出浏览器窗口；小红书要求过验证码时，需要打开它在窗口里手动完成"},
        "interval": {"label": "请求间隔", "default": [3, 6], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [12, 20], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [30, 70], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "note": "note_id、type（normal / video）、title、desc、time、note_url、cover_url、image_list、video_url、tag_list、"
                "liked_count、collected_count、comment_count、share_count、ip_location、nickname、avatar、user_url",
        "comment": "comment_id、note_id、parent_comment_id、root_comment_id、content、create_time、like_count、"
                   "sub_comment_count、ip_location、pictures、nickname、avatar、user_url",
    },
}

PAGE_SIZE = 20
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio
    import random

    from agent.sdk.browser import import_cookies, open_page, persistent_context

    from .client import (DataFetchError, ForbiddenError, NoteNotFoundError, VerifyError, XhsClient,
                         default_headers)
    from .helper import (XHS_URL, SearchNoteType, SearchSortType, convert_cookies, extract_comment, extract_note,
                         get_search_id, parse_creator_url, parse_note_from_html, parse_note_url, split_inputs, split_lines,
                         NOTE_GONE_MARKS)
    from agent.sdk.inputs import resolve_redirect
    from .login import login_by_qrcode, needs_verify, wait_verify

    from agent.sdk.account import not_logged_in, report

    action = params.get("_action")            # check / login：账号页发起的检查、扫码登录，不采集
    mode = params.get("mode") or "search"
    if mode not in ("search", "creator", "detail"):
        ctx.fail("error", f"采集方式 {mode} 不支持")
    keywords = split_lines(params.get("keyword"))
    keyword = keywords[0] if keywords else ""
    creator_inputs = split_inputs(params.get("creator_urls"))
    note_inputs = split_inputs(params.get("note_urls"))
    if not action:
        if mode == "search" and not keywords:
            ctx.fail("error", "缺少参数：搜索关键词")
        if mode == "creator" and not creator_inputs:
            ctx.fail("error", "缺少参数：博主主页")
        if mode == "detail" and not note_inputs:
            ctx.fail("error", "缺少参数：笔记链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 200 if mode == "search" else 1000))
    only_new = bool(params.get("only_new"))
    # 下载图片 / 视频：默认不下载。兼容早先的取值 none / images / all
    dm = params.get("download_media")
    download = "none" if dm in (None, False, "", "none", "false") else ("all" if dm == "all" or params.get("download_video") else "images")
    cp_key = "|".join(keywords) if mode == "search" else f"{mode}:" + "|".join(creator_inputs if mode == "creator" else note_inputs)
    max_comments = max(0, int(params.get("max_comments", 20)))
    from agent.sdk.gate import CommentGate, RecentSkip
    gate = CommentGate(params, max_comments, mode)
    recent = RecentSkip(ctx, "xhs", params, mode)
    with_sub = bool(params.get("with_sub_comments", False))
    max_sub = max(0, int(params.get("max_sub_comments", 10)))      # 每条一级评论最多抓多少条回复，0 = 不限
    fetch_detail = bool(params.get("fetch_detail", True))
    try:
        sort = SearchSortType(params.get("sort") or "general")
        note_type = SearchNoteType(int(params.get("note_type") or 0))
    except ValueError as e:
        ctx.fail("error", f"参数取值无效：{e}")
    headless = not bool(params.get("show_browser")) and ctx.headless
    ctx.mark_complete(False, {"search": "搜索结果只取前 N 篇，不是完整列表", "creator": "博主笔记按条数上限采，评论也只取前 N 条",
                              "detail": "指定笔记的评论只取前 N 条"}[mode])
    profile = params.get("_profile") or "xhs"      # 用哪个账号（浏览器目录 + 每日额度都按账号分开）
    throttle = ctx.throttle(profile, interval=params.get("interval") or [3, 6],
                            rest_every=params.get("rest_every") or [12, 20],
                            rest_seconds=params.get("rest_seconds") or [30, 70],
                            daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]))
    ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，今天已请求 "
            f"{throttle.today_count()}/{throttle.daily_limit} 次；浏览器{'无头' if headless else '显示窗口'}")
    ctx.log("评论：" + gate.describe() + (f"；{recent.describe()}" if recent.describe() else ""))

    async with persistent_context(ctx, profile, headless=headless) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await open_page(ctx, page, XHS_URL)
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", ".xiaohongshu.com")
            await open_page(ctx, page, XHS_URL)
        await asyncio.sleep(3)
        ua = await page.evaluate("() => navigator.userAgent")
        cookie_str, _ = convert_cookies(await bctx.cookies([XHS_URL]))
        client = XhsClient(default_headers(cookie_str, ua), throttle=throttle)
        if not await client.pong():
            if not_logged_in(ctx, "xhs", params, throttle, "小红书"):
                return
            await login_by_qrcode(ctx, bctx, page, client, headless)
        if await needs_verify(page):
            if action in ("check", "cookie"):
                report(ctx, "xhs", False, status="verify", message="小红书要求过验证", throttle=throttle)
                return
            await wait_verify(ctx, page, headless)
        await client.update_cookies(bctx)
        me = await client.me()
        report(ctx, "xhs", True, me.get("nickname"), me.get("url"), throttle=throttle)
        ctx.log(f"登录态有效：{me.get('nickname') or '（未取到昵称）'}")
        if action in ("check", "login", "cookie"):
            return

        async def save_comments(note_id: str, raw: list, root_id: str):
            items = []
            for c in raw:
                d = extract_comment(note_id, c, root_id)
                if d["comment_id"] and gate.keep(d.get("like_count")):
                    items.append({"platform": "xhs", "item_type": "comment", "item_key": d["comment_id"],
                                  "keyword": srcs.get(note_id) or keyword, "data": d, "raw": c})
            if items:
                ctx.save_items(items)

        async def guarded(coro_factory, what: str):
            """接口要求验证码：像网页版一样，拿响应头里的验证 ID 在浏览器里打开验证页，交给人远程处理后重试一次；
            打不开验证页（页面上没有可以操作的验证），说明这个号被限制了，以 sign_invalid 结束：有别的号就换号，没有就暂停，账号标成被风控歇一会。"""
            try:
                return await coro_factory()
            except VerifyError as e:
                from urllib.parse import quote
                ctx.alert("captcha", f"{what}：{e}", where=what)
                back = page.url if page.url.startswith(XHS_URL) else XHS_URL + "/explore"
                if e.verify_uuid:
                    await page.goto(f"{XHS_URL}/website-login/captcha?redirectPath={quote(back, safe='')}"
                                    f"&verifyUuid={e.verify_uuid}&verifyType={e.verify_type}&verifyBiz=461",
                                    wait_until="domcontentloaded")
                else:
                    await page.reload(wait_until="domcontentloaded")
                await asyncio.sleep(3)
                if not await needs_verify(page):
                    shot = ctx.upload_artifact("screenshot", await page.screenshot(), "xhs_api_captcha.png")
                    ctx.alert("sign_invalid", f"{what}接口要求验证码，但页面上没有弹出验证：是接口层面的限制，人工也点不了", "error",
                              screenshot=shot)
                    ctx.fail("sign_invalid", f"小红书{what}接口要求验证码（{e}），页面上没有可以手动完成的验证：这个号先歇几个小时再用。"
                                             "常见原因：请求太密，或者用了别的会话里拿到的旧 xsec_token")
                await wait_verify(ctx, page, headless, f"小红书{what}接口要求过验证码")
                await client.update_cookies(bctx)
                return await coro_factory()

        async def note_from_page(nid: str, token: str, source: str):
            """像真人点进来一样，在浏览器里打开笔记页，从页面初始数据里读笔记，顺便拿到这次会话的新 xsec_token。
            链接里的 xsec_token 是别的会话发的、放久了，直接拿去调详情接口容易被要求验证码。
            返回 (笔记或 None, 新 token, 是否确认笔记不存在)。"""
            from urllib.parse import quote
            url = f"{XHS_URL}/explore/{nid}" + (f"?xsec_token={quote(token, safe='')}&xsec_source={source or 'pc_feed'}"
                                                if token else "")
            await throttle.wait()                      # 打开页面也算一次请求，一样要隔开
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:  # noqa: BLE001
                ctx.alert("fetch_error", f"打开笔记页失败：{str(e)[:150]}", note_id=nid)
                return None, token, False
            await asyncio.sleep(random.uniform(2, 4))
            if await needs_verify(page):
                await wait_verify(ctx, page, headless, "打开笔记页时小红书要求过验证")
            html = await page.content()
            note = parse_note_from_html(html, nid)
            await client.update_cookies(bctx)
            if note is None:
                return None, token, any(m in html for m in NOTE_GONE_MARKS)
            return note, note.get("xsec_token") or token, False

        # ---------- 断点续爬：额度用完换号、停止后继续、崩溃重试时，控制中心把上次的进度传回来 ----------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的笔记
        seen: set[str] = set(cp.get("seen") or done)              # 遇到过的（含不存在跳过的）
        comments_done = set(cp.get("comments_done") or [])
        pending: dict = dict(cp.get("pending") or {})             # 存了但评论没抓完的：{note_id: {xsec_token, title, comment_count}}
        srcs: dict = dict(cp.get("srcs") or {})                   # 笔记来源（入库的「关键词」列）：关键词 / 主页:昵称 / 指定笔记
        kws: dict = dict(cp.get("kws") or {})                     # 关键词：{词: {page_no, search_id, count, finished}}
        creators: dict = dict(cp.get("creators") or {})           # 博主：{user_id: {cursor, count, finished, nickname, pages}}
        if cp and mode == "search" and not kws and keywords:     # 旧版断点（只有一个关键词）
            kws[keywords[0]] = {"page_no": int(cp.get("page_no") or 1), "search_id": cp.get("search_id") or "",
                                "count": len(done), "finished": False}
        comment_total = int(cp.get("comment_total") or 0)
        forbidden = 0
        if cp:
            ctx.log(f"从断点继续：已存笔记 {len(done)} 篇，还有 {len(pending)} 篇的评论没抓完")

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "seen": sorted(seen), "comments_done": sorted(comments_done),
                                 "pending": pending, "srcs": srcs, "kws": kws, "creators": creators,
                                 "comment_total": comment_total})

        async def do_comments(nid: str, d: dict):
            nonlocal forbidden, comment_total
            if nid in comments_done:
                return
            ok = (max_comments > 0 and d.get("comment_count") != 0
                  and gate.allow(d.get("comment_count"), d.get("liked_count"), nid))
            if ok is None:                                       # 按排名：列表翻完再挑，先留在 pending
                return
            if d.get("comment_count") == 0:
                recent.mark([nid], comments=True)
            if ok:
                try:
                    n = await guarded(lambda: client.get_all_comments(
                        nid, d.get("xsec_token", ""), max_comments, with_sub,
                        lambda raw, root: save_comments(nid, raw, root), max_sub), "评论")
                    forbidden = 0
                    comment_total += n
                    recent.mark([nid], comments=True)
                    ctx.log(f"  《{(d.get('title') or nid)[:30]}》评论 {n} 条")
                except ForbiddenError as e:
                    forbidden += 1
                    ctx.alert("forbidden", f"  评论接口被拦截：{str(e)[:120]}", note_id=nid, reason=str(e)[:500])
                    if forbidden >= 3:
                        ctx.fail("sign_invalid", "评论接口连续 3 次被拦截，签名可能失效或账号被风控")
                    return                                       # 没抓成：留在 pending，继续时再抓
                except (DataFetchError, NoteNotFoundError) as e:
                    ctx.alert("fetch_error", f"  评论获取失败：{str(e)[:200]}", note_id=nid, reason=str(e)[:500])
            comments_done.add(nid)
            pending.pop(nid, None)
            save_cp()

        async def save_notes(posts: list, label: str, detail: bool) -> list:
            """posts：[{id, xsec_token, xsec_source, note_card}]。按需补详情后入库，记进断点；返回入库的数据。"""
            items, fresh_keys = [], []
            rec = recent.check([p["id"] for p in posts])
            for p in posts:
                nid = p["id"]
                seen.add(nid)
                note = None
                r = (rec.get(nid) or {}) if p.get("note_card") else {}   # 有列表信息可用时才跳过
                if r.get("comments"):                      # 评论最近抓过：这次不抓
                    comments_done.add(nid)
                    recent.comment_hits += 1
                if r.get("saved"):                         # 最近采过：用列表信息记进结果，不再请求详情、不下载
                    recent.saved_hits += 1
                elif detail:
                    try:
                        note = await guarded(lambda: client.get_note(nid, p.get("xsec_token", ""), p.get("xsec_source", "")),
                                             "笔记详情")
                    except NoteNotFoundError:
                        ctx.alert("not_found", f"  笔记 {nid} 不存在或已异常，跳过", note_id=nid)
                        continue
                    except (DataFetchError, ForbiddenError) as e:
                        ctx.alert("forbidden" if isinstance(e, ForbiddenError) else "fetch_error",
                                  f"  笔记 {nid} 详情获取失败，用列表里的信息：{str(e)[:100]}", note_id=nid, reason=str(e)[:500])
                    if not note and not p.get("note_card"):
                        ctx.alert("not_found", f"  笔记 {nid} 详情为空（链接里没带 xsec_token 时常见）", note_id=nid)
                        continue
                d = extract_note({**(note or p.get("note_card") or {}), "note_id": nid}, p.get("xsec_token", ""))
                if not r.get("saved"):
                    fresh_keys.append(d["note_id"])
                if download != "none" and not r.get("saved"):
                    imgs = [u for u in (d.get("image_list") or "").split(",") if u]
                    files = [("cover", d.get("cover_url"))] + [(f"img_{i + 1:02d}", u) for i, u in enumerate(imgs)]
                    if download == "all" and d.get("video_url"):
                        files.append(("video", d["video_url"]))
                    local = await asyncio.to_thread(ctx.save_media, "xhs", nid, files, XHS_URL + "/", ua)
                    d["cover_local"] = local.get("cover", "")
                    d["images_local"] = ",".join(local[k] for k, _ in files if k.startswith("img_") and k in local)
                    d["video_local"] = local.get("video", "")
                items.append({"platform": "xhs", "item_type": "note", "item_key": d["note_id"], "keyword": label,
                              "data": d, "raw": note or p})
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            for it in items:
                d = it["data"]
                done.append(d["note_id"])
                srcs[d["note_id"]] = label
                if d["note_id"] not in comments_done:
                    pending[d["note_id"]] = {"xsec_token": d.get("xsec_token", ""), "title": (d.get("title") or "")[:60],
                                             "comment_count": d.get("comment_count"), "liked_count": d.get("liked_count")}
            save_cp()
            return [it["data"] for it in items]

        async def to_long(text: str) -> str:
            if "xhslink.com" in text:
                url = await resolve_redirect(text, ua)
                if not url:
                    ctx.alert("fetch_error", f"短链解析失败：{text}", url=text)
                return url
            return text

        for nid, d in list(pending.items()):                      # 先补上次存了笔记但评论没抓完的
            await do_comments(nid, d)

        if mode == "search":
            for kw in keywords:
                ks = kws.setdefault(kw, {"page_no": 1, "search_id": "", "count": 0, "finished": False})
                if ks.get("finished"):
                    continue
                ks["search_id"] = ks.get("search_id") or get_search_id()
                if len(keywords) > 1:
                    ctx.log(f"关键词「{kw}」：从第 {ks['page_no']} 页开始搜，最多采 {max_items} 篇")
                empty_pages = 0
                while ks["count"] < max_items:
                    try:
                        res = await guarded(lambda: client.search(kw, ks["search_id"], ks["page_no"], PAGE_SIZE, sort, note_type), "搜索")
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"搜索接口被拦截（签名失效或被风控）：{e}")
                    except DataFetchError as e:
                        ctx.fail("error", f"搜索失败：{e}")
                    ks["page_no"] += 1
                    raw_items = [p for p in (res or {}).get("items") or []
                                 if p.get("model_type") not in ("rec_query", "hot_query") and p.get("id")]
                    if not raw_items:
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    posts = [{"id": p["id"], "xsec_token": p.get("xsec_token", ""), "xsec_source": p.get("xsec_source", ""),
                              "note_card": p.get("note_card")} for p in raw_items if p["id"] not in seen]
                    saved = await save_notes(posts[: max_items - ks["count"]], kw, fetch_detail)
                    ks["count"] += len(saved)
                    save_cp()
                    ctx.log(f"「{kw}」第 {ks['page_no'] - 1} 页：保存笔记 {len(saved)} 篇，这个词累计 {ks['count']}/{max_items}")
                    empty_pages = 0 if saved else empty_pages + 1
                    for d in saved:
                        await do_comments(d["note_id"], pending.get(d["note_id"]) or {})
                    if not (res or {}).get("has_more", False):
                        ctx.log(f"「{kw}」搜索结果到底了")
                        break
                    if empty_pages >= 5:
                        ctx.log(f"「{kw}」连续 5 页都是采过的笔记，换下一个词")
                        break
                ks["finished"] = True
                save_cp()
        elif mode == "creator":
            for text in creator_inputs:
                uid, utoken, usource = parse_creator_url(await to_long(text))
                if not uid:
                    ctx.alert("fetch_error", f"认不出博主主页：{text}", url=text)
                    continue
                st = creators.setdefault(uid, {"cursor": "", "count": 0, "finished": False, "pages": 0})
                if st.get("finished"):
                    continue
                ctx.log(f"博主 {st.get('nickname') or uid}：{'从头' if not st['cursor'] else '从断点'}开始翻，最多采 {max_items} 篇"
                        + ("，只采新发布的" if only_new else ""))
                while st["count"] < max_items:
                    try:
                        res = await guarded(lambda: client.get_user_notes(uid, st["cursor"], utoken, usource), "博主笔记")
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"博主笔记接口被拦截（签名失效或被风控）：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"博主笔记获取失败（博主可能被封或主页链接缺 xsec_token）：{str(e)[:200]}",
                                  user_id=uid, reason=str(e)[:500])
                        break
                    notes = [n for n in (res or {}).get("notes") or [] if n.get("note_id")][: max_items - st["count"]]
                    if notes and not st.get("nickname"):
                        st["nickname"] = ((notes[0].get("user") or {}).get("nickname") or (notes[0].get("user") or {}).get("nick_name")
                                          or uid)
                    label = f"主页:{st.get('nickname') or uid}"[:128]
                    posts = [{"id": n["note_id"], "xsec_token": n.get("xsec_token", ""), "xsec_source": "pc_user",
                              "note_card": n} for n in notes if n["note_id"] not in seen]
                    saved = await save_notes(posts, label, fetch_detail)
                    st["count"] += len(saved)
                    st["cursor"] = (res or {}).get("cursor") or ""
                    st["pages"] = st.get("pages", 0) + 1
                    reached_old = False
                    if only_new:
                        new_ids = set(ctx.last_new)
                        top = {n["note_id"] for n in notes if n.get("sticky") or (n.get("interact_info") or {}).get("sticky")}
                        old = [d["note_id"] for d in saved if d["note_id"] not in new_ids]
                        for nid in old:                      # 以前采过的：不再抓评论
                            comments_done.add(nid)
                            pending.pop(nid, None)
                        reached_old = any(nid not in top for nid in old)
                    save_cp()
                    ctx.log(f"  第 {st['pages']} 页：保存笔记 {len(saved)} 篇，这个博主累计 {st['count']}/{max_items}")
                    for d in saved:
                        await do_comments(d["note_id"], pending.get(d["note_id"]) or {})
                    if reached_old:
                        ctx.log("  翻到以前采过的笔记了，后面都是更早发的，这个博主到此为止")
                        break
                    if not (res or {}).get("has_more") or not notes:
                        break
                st["finished"] = True
                save_cp()
        else:
            for text in note_inputs:
                nid, token, source = parse_note_url(await to_long(text))
                if not nid:
                    ctx.alert("fetch_error", f"认不出笔记链接：{text}", url=text)
                    continue
                if nid in seen:
                    await do_comments(nid, pending.get(nid) or {})
                    continue
                if not token:
                    ctx.alert("fetch_error", f"笔记 {nid} 的链接里没有 xsec_token，很可能打不开：从网页地址栏复制完整链接", note_id=nid)
                note, token2, gone = await note_from_page(nid, token, source)
                if gone:
                    seen.add(nid)
                    ctx.alert("not_found", f"笔记 {nid} 不存在、已删除或暂时无法浏览", note_id=nid)
                    continue
                if note is not None:                   # 从页面读到了：不再调详情接口
                    post = {"id": nid, "xsec_token": token2, "xsec_source": source or "pc_feed", "note_card": note}
                    saved = await save_notes([post], "指定笔记", False)
                else:
                    ctx.log(f"笔记 {nid} 的页面里没读到数据，改用详情接口（用打开页面后的新会话）")
                    saved = await save_notes([{"id": nid, "xsec_token": token2, "xsec_source": source or "pc_feed"}], "指定笔记", True)
                for d in saved:
                    ctx.log(f"笔记《{(d.get('title') or nid)[:30]}》已保存")
                    await do_comments(nid, pending.get(nid) or {})

        if gate.waiting and max_comments > 0:                      # 按排名：列表翻完了，挑出互动最高的再抓评论
            from collections import Counter
            ctx.log(gate.pick({k: (v.get("comment_count"), v.get("liked_count"), srcs.get(k)) for k, v in pending.items()},
                              Counter(srcs.get(k) for k in done)))
            for nid, d in list(pending.items()):
                await do_comments(nid, d)
        saved_note = "；".join(x for x in (gate.summary(), recent.summary()) if x)
        ctx.log(f"完成：笔记 {len(done)} 篇，评论 {comment_total} 条；{throttle.summary()}" + (f"；省下的请求：{saved_note}" if saved_note else ""))
