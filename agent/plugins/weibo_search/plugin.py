"""微博采集插件：关键词搜索 / 博主主页 / 指定微博，可带评论。

以 MediaCrawler 微博模块为蓝本（见 client.py / helper.py / login.py 文件头与 LICENSE_MediaCrawler.txt）：
浏览器负责扫码登录、维护 cookie，数据通过 httpx 调 m.weibo.cn 的 H5 接口获取。
仅供个人学习研究使用，请控制频率。结果写入通用表后同步到 weibo_note / weibo_note_comment。
"""

from agent.sdk.gate import RECENT_PARAMS, gate_params
from agent.sdk.params import with_groups

META = {
    "name": "weibo_search",
    "title": "微博采集（关键词 / 博主主页 / 指定微博）",
    "version": "1.2.0",
    "noun": "微博",
    "mode_defaults": {"search": {"search_type": "60"}},
    "capabilities": ["browser"],
    "slot": "browser",
    "exclusive": "weibo",
    "default_daily_limit": 800,    # 账号没单独设置每日上限时用这个（在「账号」页按账号改）
    "account_platform": "weibo",
    "category": "external",
    "params": {
        "mode": {"label": "采集方式", "default": "search", "desc": "按关键词搜、采某几个博主主页上的微博，或者直接采指定的微博",
                 "options": [{"value": "search", "label": "关键词搜索"}, {"value": "creator", "label": "博主主页"},
                             {"value": "detail", "label": "指定微博"}]},
        "keyword": {"label": "搜索关键词", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["search"]},
                    "desc": "每行一个（也可以用逗号隔开）。多个关键词依次各搜一遍，每个词最多采「最多微博数」条；同一条微博只存一份"},
        "creator_urls": {"label": "博主主页", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：博主主页链接（weibo.com/u/…、m.weibo.cn/u/… 或 m.weibo.cn/profile/…）或 UID；"
                                 "个性域名（weibo.com/xxx）的请在网页上点开头像，复制带数字 UID 的地址"},
        "note_urls": {"label": "微博链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                      "desc": "每行一个：m.weibo.cn/detail/…、m.weibo.cn/status/…、weibo.com/UID/… 链接或微博 ID"},
        "max_items": {"label": "最多微博数", "default": 20, "when": {"mode": ["search", "creator"]},
                      "desc": "关键词搜索：每个关键词最多采多少条（上限 200）；博主主页：每个博主最多采多少条（上限 1000，从最新发布的往前）"},
        "only_new": {"label": "只采新发布的", "default": False, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的微博就停（置顶的不算），适合定时盯博主：每次只采上次之后新发的"},
        "search_type": {"label": "搜索类型", "when": {"mode": ["search"]}, "default": "1",
                        "options": [{"value": "1", "label": "综合"}, {"value": "61", "label": "实时"},
                                    {"value": "60", "label": "热门"}, {"value": "64", "label": "视频"}], "desc": "微博搜索的分类"},
        "fetch_long_text": {"label": "长微博取全文", "default": True,
                            "desc": "列表里的长微博只有前一百多字；打开后每条长微博多请求一次拿全文"},
        **RECENT_PARAMS,
        "max_comments": {"label": "每条最多评论数", "default": 20, "desc": "每条微博最多一级评论数，0 表示不抓评论"},
        **gate_params("微博"),
        "with_sub_comments": {"label": "抓子评论", "default": False, "desc": "是否抓评论下的回复"},
        "max_sub_comments": {"label": "每条评论最多回复数", "default": 10,
                             "desc": "开了抓子评论时，每条一级评论最多抓多少条回复；0 表示不限（热门微博一条评论下可能有上千条回复，很耗额度）"},
        "guest_mode": {"label": "游客访问（不登录）", "default": False,
                       "desc": "不登录、不占用任何账号的额度，账号也不会因为这个任务被风控。实测（2026-11）搜索、评论都能用；翻得多了微博可能要求登录，那时会停下来，关掉游客访问再继续"},
        "download_media": {"label": "下载封面和图片", "default": False,
                           "desc": "存到控制中心（目录在「系统设置」里配），结果页优先显示本地副本。已经下载过的不会重复下载"},
        "download_video": {"label": "同时下载视频", "default": False, "when": {"download_media": ["true"]},
                           "desc": "视频很占空间，按需打开"},
        "interval": {"label": "请求间隔", "default": [2, 5], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [15, 25], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [20, 60], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "note": "note_id、bid、note_type（text / image / video）、content、create_time、note_url、cover_url、image_list、video_url、"
                "topics、liked_count、comment_count、share_count、ip_location、source、nickname、avatar、user_url、follower_count",
        "comment": "comment_id、note_id、parent_comment_id、root_comment_id、content、create_time、like_count、sub_comment_count、"
                   "ip_location、pictures、nickname、avatar、user_url",
    },
}
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio

    from agent.sdk.account import not_logged_in, report
    from agent.sdk.browser import import_cookies, open_page, persistent_context

    from .client import DataFetchError, ForbiddenError, WeiboClient
    from .helper import M_URL, comment_row, filter_cards, note_row, parse_note, parse_user, split_inputs, split_lines, user_url
    from .login import login_by_qrcode, needs_verify, wait_verify

    action = params.get("_action")            # check / login / cookie：账号页发起的检查、扫码登录、导入 Cookie，不采集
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
            ctx.fail("error", "缺少参数：微博链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 200 if mode == "search" else 1000))
    only_new = bool(params.get("only_new"))
    fetch_long = bool(params.get("fetch_long_text", True))
    max_comments = max(0, int(params.get("max_comments", 20)))
    from agent.sdk.gate import CommentGate, RecentSkip
    gate = CommentGate(params, max_comments, mode)
    recent = RecentSkip(ctx, "weibo", params, mode)
    with_sub = bool(params.get("with_sub_comments", False))
    max_sub = max(0, int(params.get("max_sub_comments", 10)))
    dm = params.get("download_media")
    download = "none" if dm in (None, False, "", "none", "false") else ("all" if dm == "all" or params.get("download_video") else "images")
    stype = str(params.get("search_type") or "1")
    cp_key = "|".join(keywords) if mode == "search" else f"{mode}:" + "|".join(creator_inputs if mode == "creator" else note_inputs)
    ctx.mark_complete(False, {"search": "搜索结果只取前 N 条，不是完整列表", "creator": "博主微博按条数上限采，评论也只取前 N 条",
                              "detail": "指定微博的评论只取前 N 条"}[mode])
    guest = params.get("guest_mode") in (True, "true", 1) and not action
    profile = f"weibo_guest" if guest else (params.get("_profile") or "weibo")      # 用哪个账号（浏览器目录 + 每日额度都按账号分开）
    throttle = ctx.throttle(profile, interval=params.get("interval") or [2, 5],
                            rest_every=params.get("rest_every") or [15, 25],
                            rest_seconds=params.get("rest_seconds") or [20, 60],
                            daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]))
    ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，今天已请求 {throttle.today_count()}/{throttle.daily_limit} 次")
    ctx.log("评论：" + gate.describe() + (f"；{recent.describe()}" if recent.describe() else ""))

    async with persistent_context(ctx, profile) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await open_page(ctx, page, M_URL)
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", ".weibo.cn")
            await open_page(ctx, page, M_URL)
        await asyncio.sleep(2)
        ua = await page.evaluate("() => navigator.userAgent")
        client = WeiboClient({"User-Agent": ua, "Referer": M_URL + "/", "Accept": "application/json, text/plain, */*",
                              "X-Requested-With": "XMLHttpRequest", "MWeibo-Pwa": "1"}, page, throttle=throttle)
        await client.update_cookies(bctx)
        if guest:                                  # 游客：不检查登录、不扫码、不上报账号
            if await needs_verify(page):
                await wait_verify(ctx, page)
            ctx.log("游客访问：不登录，不占用账号额度")
        else:
            if await needs_verify(page):
                if action in ("check", "cookie"):
                    report(ctx, "weibo", False, status="verify", message="微博要求安全验证", throttle=throttle)
                    return
                await wait_verify(ctx, page)
            if not await client.pong():
                if not_logged_in(ctx, "weibo", params, throttle, "微博"):
                    return
                await login_by_qrcode(ctx, bctx, page, client)
            cfg = await client.config()
            uid = str(cfg.get("uid") or "")
            name = ""
            try:
                name = ((await client.user_index(uid)).get("userInfo") or {}).get("screen_name") or "" if uid else ""
            except (ForbiddenError, DataFetchError):
                pass
            report(ctx, "weibo", True, name, user_url(uid), throttle=throttle)
            ctx.log(f"登录态有效：{name or uid or '（未取到昵称）'}")
            if action in ("check", "login", "cookie"):
                return

        # ---------- 断点续爬：额度用完换号、停止后继续、崩溃重试时，控制中心把上次的进度传回来 ----------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的微博
        done_set = set(done)
        comments_done = set(cp.get("comments_done") or [])
        comment_pos: dict = dict(cp.get("comment_pos") or {})     # 评论抓到一半：{note_id: [max_id, max_id_type, 已抓一级评论数]}
        counts: dict = dict(cp.get("comment_counts") or {})
        likes: dict = dict(cp.get("like_counts") or {})          # 点赞数（评论门槛用）
        titles: dict = dict(cp.get("titles") or {})
        srcs: dict = dict(cp.get("srcs") or {})
        kws: dict = dict(cp.get("kws") or {})                     # 关键词：{词: {page_no, count, finished}}
        creators: dict = dict(cp.get("creators") or {})           # 博主：{uid: {since_id, container, count, finished, nickname}}
        comment_total = int(cp.get("comment_total") or 0)
        forbidden = 0
        if cp:
            ctx.log(f"从断点继续：已存微博 {len(done)} 条，其中评论抓完 {len(comments_done)} 条")

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "comments_done": sorted(comments_done),
                                 "comment_pos": comment_pos, "comment_counts": counts, "like_counts": likes, "titles": titles, "srcs": srcs,
                                 "kws": kws, "creators": creators, "comment_total": comment_total})

        async def save_comments(note_id: str, raw: list, root: str):
            items = []
            for c in raw:
                d = comment_row(note_id, c, root)
                if d["comment_id"] and gate.keep(d.get("like_count")):
                    items.append({"platform": "weibo", "item_type": "comment", "item_key": d["comment_id"],
                                  "keyword": srcs.get(note_id) or keyword, "data": d, "raw": c})
            if items:
                ctx.save_items(items)

        async def do_comments(nid: str):
            nonlocal forbidden, comment_total
            if max_comments <= 0 or nid in comments_done:
                return
            if counts.get(nid) == 0:
                comments_done.add(nid)
                recent.mark([nid], comments=True)
                return
            ok = gate.allow(counts.get(nid), likes.get(nid), nid)
            if ok is None:                                         # 按排名：列表翻完再挑
                return
            if not ok:                                             # 没到评论门槛：不抓
                comments_done.add(nid)
                return
            start = comment_pos.get(nid)

            def progress(pos):
                comment_pos[nid] = pos
                save_cp()
            try:
                n = await client.get_all_comments(nid, max_comments, with_sub, lambda raw, root: save_comments(nid, raw, root),
                                                  start=start, on_progress=progress, max_sub=max_sub)
                forbidden = 0
                comment_total += n
                comments_done.add(nid)
                comment_pos.pop(nid, None)
                recent.mark([nid], comments=True)
                save_cp()
                ctx.log(f"  「{(titles.get(nid) or nid)[:30]}」评论 {n} 条" + ("（接着上次）" if start else ""))
            except ForbiddenError as e:
                forbidden += 1
                ctx.alert("forbidden", f"  评论接口被拦截：{str(e)[:120]}", note_id=nid, reason=str(e)[:500])
                if forbidden >= 3:
                    ctx.fail("sign_invalid", "评论接口连续 3 次被拦截，账号可能被风控")

        async def full_row(m: dict) -> dict:
            d = note_row(m)
            if d.get("_long") and fetch_long:
                try:
                    lt = await client.long_text(d["note_id"])
                    if lt:
                        d = note_row(m, lt)
                except (ForbiddenError, DataFetchError) as e:
                    ctx.alert("fetch_error", f"  微博 {d['note_id']} 全文获取失败，先存摘要：{str(e)[:120]}", note_id=d["note_id"])
            return d

        async def fetch_media(d: dict):
            if download == "none":
                return
            imgs = [u for u in (d.get("image_list") or "").split(",") if u]
            files = [("cover", d.get("cover_url"))] + [(f"img_{i + 1:02d}", u) for i, u in enumerate(imgs)]
            if download == "all" and d.get("video_url"):
                files.append(("video", d["video_url"]))
            local = await asyncio.to_thread(ctx.save_media, "weibo", d["note_id"], files, "https://weibo.com/", ua)
            d["cover_local"] = local.get("cover", "")
            d["images_local"] = ",".join(local[k] for k, _ in files if k.startswith("img_") and k in local)
            d["video_local"] = local.get("video", "")

        async def save_notes(mblogs: list, label: str) -> list:
            items, fresh_keys = [], []
            rec = recent.check([note_row(m).get("note_id") for m in mblogs])
            for m in mblogs:
                nid = note_row(m).get("note_id")
                if not nid or nid in done_set:
                    continue
                r = rec.get(nid) or {}
                if r.get("comments"):                      # 评论最近抓过：这次不抓
                    comments_done.add(nid)
                    recent.comment_hits += 1
                if r.get("saved"):                         # 最近采过：不再取全文、不下载，用列表信息记进结果
                    recent.saved_hits += 1
                    d = note_row(m)
                else:
                    d = await full_row(m)
                    await fetch_media(d)
                    fresh_keys.append(nid)
                data = {k: v for k, v in d.items() if not k.startswith("_")}
                done_set.add(nid)
                done.append(nid)
                counts[nid] = data.get("comment_count")
                likes[nid] = data.get("liked_count")
                titles[nid] = (data.get("title") or "")[:60]
                srcs[nid] = label
                items.append({"platform": "weibo", "item_type": "note", "item_key": nid, "keyword": label, "data": data, "raw": m})
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            save_cp()
            return [it["data"] for it in items]

        for nid in list(done):                                    # 先补上次存了微博但评论没抓完的
            await do_comments(nid)

        if mode == "search":
            for kw in keywords:
                ks = kws.setdefault(kw, {"page_no": 1, "count": 0, "finished": False})
                if ks.get("finished"):
                    continue
                if len(keywords) > 1:
                    ctx.log(f"关键词「{kw}」：从第 {ks['page_no']} 页开始搜，最多采 {max_items} 条")
                empty_pages = 0
                while ks["count"] < max_items:
                    try:
                        res = await client.search(kw, ks["page_no"], stype)
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"搜索接口被拦截：{e}")
                    except DataFetchError as e:
                        if ks["page_no"] == 1:
                            ctx.alert("fetch_error", f"「{kw}」搜索失败：{str(e)[:150]}", keyword=kw)
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    ks["page_no"] += 1
                    mblogs = filter_cards(res.get("cards") or [])
                    if not mblogs:
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    fresh = [m for m in mblogs if str(m.get("id") or m.get("mid")) not in done_set][: max_items - ks["count"]]
                    saved = await save_notes(fresh, kw)
                    ks["count"] += len(saved)
                    save_cp()
                    ctx.log(f"「{kw}」第 {ks['page_no'] - 1} 页：保存微博 {len(saved)} 条，这个词累计 {ks['count']}/{max_items}")
                    empty_pages = 0 if saved else empty_pages + 1
                    for d in saved:
                        await do_comments(d["note_id"])
                    if not (res.get("cardlistInfo") or {}).get("page"):
                        ctx.log(f"「{kw}」搜索结果到底了")
                        break
                    if empty_pages >= 5:
                        ctx.log(f"「{kw}」连续 5 页都是采过的微博，换下一个词")
                        break
                ks["finished"] = True
                save_cp()
        elif mode == "creator":
            for text in creator_inputs:
                buid = parse_user(text)
                if not buid:
                    ctx.alert("fetch_error", f"认不出博主主页（个性域名请换成带数字 UID 的地址）：{text}", url=text)
                    continue
                st = creators.setdefault(buid, {"since_id": "", "count": 0, "finished": False})
                if st.get("finished"):
                    continue
                if not st.get("container"):
                    try:
                        idx = await client.user_index(buid)
                        info = idx.get("userInfo") or {}
                        st["nickname"] = info.get("screen_name") or buid
                        tabs = ((idx.get("tabsInfo") or {}).get("tabs")) or []
                        tabs = tabs.values() if isinstance(tabs, dict) else tabs
                        st["container"] = next((t.get("containerid") for t in tabs
                                                if t.get("tab_type") == "weibo" or t.get("tabKey") == "weibo"), "") or f"107603{buid}"
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"博主主页接口被拦截：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"博主 {buid} 信息获取失败：{str(e)[:150]}", uid=buid)
                        st["container"] = f"107603{buid}"
                label = f"主页:{st.get('nickname') or buid}"[:128]
                ctx.log(f"博主 {st.get('nickname') or buid}：{'从头' if not st['since_id'] else '从断点'}开始翻，最多采 {max_items} 条"
                        + ("，只采新发布的" if only_new else ""))
                while st["count"] < max_items:
                    try:
                        res = await client.user_notes(buid, st["container"], st["since_id"])
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"博主微博接口被拦截：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"博主 {buid} 的微博获取失败：{str(e)[:150]}", uid=buid)
                        break
                    mblogs = filter_cards(res.get("cards") or [])
                    rows = [note_row(m) for m in mblogs]
                    top = {r["note_id"] for r in rows if r.get("_top")}
                    fresh = [m for m in mblogs if str(m.get("id") or m.get("mid")) not in done_set][: max_items - st["count"]]
                    saved = await save_notes(fresh, label)
                    st["count"] += len(saved)
                    st["since_id"] = str((res.get("cardlistInfo") or {}).get("since_id") or "")
                    reached_old = False
                    if only_new:
                        new_ids = set(ctx.last_new)
                        old = [d["note_id"] for d in saved if d["note_id"] not in new_ids]
                        for nid in old:
                            comments_done.add(nid)
                        reached_old = any(nid not in top for nid in old)
                    save_cp()
                    ctx.log(f"  保存微博 {len(saved)} 条，这个博主累计 {st['count']}/{max_items}")
                    for d in saved:
                        await do_comments(d["note_id"])
                    if reached_old:
                        ctx.log("  翻到以前采过的微博了，后面都是更早发的，这个博主到此为止")
                        break
                    if not mblogs or not st["since_id"]:
                        break
                st["finished"] = True
                save_cp()
        else:
            for text in note_inputs:
                nid = parse_note(text)
                if not nid:
                    ctx.alert("fetch_error", f"认不出微博链接：{text}", url=text)
                    continue
                try:
                    m = await client.note_detail(nid)
                except ForbiddenError as e:
                    ctx.fail("sign_invalid", f"微博详情被拦截：{e}")
                if not m:
                    ctx.alert("not_found", f"微博 {nid} 不存在、已删除或没有权限查看", note=nid)
                    continue
                real = str(m.get("id") or m.get("mid") or nid)
                if real in done_set:
                    await do_comments(real)
                    continue
                for s_ in await save_notes([m], "指定微博"):
                    ctx.log(f"微博「{(s_.get('title') or real)[:30]}」已保存")
                    await do_comments(s_["note_id"])

        if gate.waiting and max_comments > 0:                      # 按排名：列表翻完了，挑出互动最高的再抓评论
            ctx.log(gate.pick({k: (counts.get(k), likes.get(k), srcs.get(k)) for k in done}))
            for k in list(done):
                await do_comments(k)
        saved_note = "；".join(x for x in (gate.summary(), recent.summary()) if x)
        ctx.log(f"完成：微博 {len(done)} 条，评论 {comment_total} 条；{throttle.summary()}" + (f"；省下的请求：{saved_note}" if saved_note else ""))
