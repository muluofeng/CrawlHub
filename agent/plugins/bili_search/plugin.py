"""B 站采集插件：关键词搜索 / UP 主主页 / 指定视频，可带评论。

以 MediaCrawler B 站模块为蓝本（见 client.py / helper.py / login.py 文件头与 LICENSE_MediaCrawler.txt）：
浏览器负责扫码登录、维护 cookie，数据通过 httpx 调 B 站接口获取，请求参数用 wbi 签名。
仅供个人学习研究使用，请控制频率。结果写入通用表后同步到 bilibili_video / bilibili_video_comment。
"""

from agent.sdk.gate import RECENT_PARAMS, gate_params
from agent.sdk.params import with_groups

META = {
    "name": "bili_search",
    "title": "B站采集（关键词 / UP主主页 / 指定视频）",
    "version": "1.2.0",
    "noun": "视频",
    "mode_defaults": {"search": {"order": "click", "time_range": "180"}},
    "capabilities": ["browser"],
    "slot": "browser",
    "exclusive": "bili",
    "default_daily_limit": 1000,   # 账号没单独设置每日上限时用这个（在「账号」页按账号改）
    "account_platform": "bili",
    "category": "external",
    "params": {
        "mode": {"label": "采集方式", "default": "search", "desc": "按关键词搜、采某几个 UP 主的投稿，或者直接采指定的视频",
                 "options": [{"value": "search", "label": "关键词搜索"}, {"value": "creator", "label": "UP主主页"},
                             {"value": "detail", "label": "指定视频"}]},
        "keyword": {"label": "搜索关键词", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["search"]},
                    "desc": "每行一个（也可以用逗号隔开）。多个关键词依次各搜一遍，每个词最多采「最多视频数」个；同一个视频只存一份"},
        "creator_urls": {"label": "UP主主页", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：UP 主主页链接（https://space.bilibili.com/…）或 UID"},
        "video_urls": {"label": "视频链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                       "desc": "每行一个：视频链接（/video/BV…）、BV 号、av 号或 b23.tv 分享短链"},
        "max_items": {"label": "最多视频数", "default": 20, "when": {"mode": ["search", "creator"]},
                      "desc": "关键词搜索：每个关键词最多采多少个（上限 200）；UP主主页：每个 UP 主最多采多少个（上限 1000，从最新投稿往前）"},
        "only_new": {"label": "只采新发布的", "default": False, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的视频就停，适合定时盯 UP 主：每次只采上次之后新投稿的"},
        "order": {"label": "排序", "when": {"mode": ["search"]}, "default": "",
                  "options": [{"value": "", "label": "综合"}, {"value": "click", "label": "最多播放"},
                              {"value": "pubdate", "label": "最新发布"}, {"value": "dm", "label": "最多弹幕"},
                              {"value": "stow", "label": "最多收藏"}], "desc": "搜索结果排序方式"},
        "time_range": {"label": "发布时间", "when": {"mode": ["search"]}, "default": "0",
                       "options": [{"value": "0", "label": "不限"}, {"value": "1", "label": "一天内"},
                                   {"value": "7", "label": "一周内"}, {"value": "180", "label": "半年内"}],
                       "desc": "只看这段时间内发布的"},
        "fetch_detail": {"label": "抓视频详情", "default": True, "when": {"mode": ["search", "creator"]},
                         "desc": "每个视频多请求一次详情，拿点赞、投币、分享、标签和 UP 主粉丝数；关掉只有列表里的播放、弹幕、评论数"},
        **RECENT_PARAMS,
        "max_comments": {"label": "每个视频最多评论数", "default": 20, "desc": "每个视频最多一级评论数（含置顶），0 表示不抓评论"},
        **gate_params("视频"),
        "with_sub_comments": {"label": "抓子评论", "default": False, "desc": "是否抓评论下的回复"},
        "max_sub_comments": {"label": "每条评论最多回复数", "default": 10,
                             "desc": "开了抓子评论时，每条一级评论最多抓多少条回复；0 表示不限（热门视频一条评论下可能有上千条回复，很耗额度）"},
        "guest_mode": {"label": "游客访问（不登录）", "default": False,
                       "desc": "不登录、不占用任何账号的额度，账号也不会因为这个任务被风控。实测（2026-11）搜索、视频详情都能用，但评论没登录只能看到前几条；要完整评论就关掉"},
        "download_media": {"label": "下载封面", "default": False,
                           "desc": "存到控制中心（目录在「系统设置」里配），结果页优先显示本地副本。已经下载过的不会重复下载"},
        "download_video": {"label": "同时下载视频", "default": False, "when": {"download_media": ["true"]},
                           "desc": "下载音视频合一的 mp4（最高 720P 左右）；很占空间，按需打开"},
        "interval": {"label": "请求间隔", "default": [2, 5], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [15, 25], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [20, 60], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "video": "video_id（aid）、bvid、title、desc、create_time、duration、video_url、cover_url、tags、tname、play_count、"
                 "danmaku_count、liked_count、coin_count、favorite_count、share_count、comment_count、nickname、avatar、user_url、follower_count",
        "comment": "comment_id、video_id、parent_comment_id、root_comment_id、content、create_time、like_count、sub_comment_count、"
                   "ip_location、pictures、nickname、avatar、user_url",
    },
}
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio
    import time

    from agent.sdk.account import not_logged_in, report
    from agent.sdk.browser import import_cookies, open_page, persistent_context
    from agent.sdk.inputs import resolve_redirect

    from .client import BiliClient, DataFetchError, ForbiddenError
    from .helper import (BILI_URL, TIME_RANGES, comment_row, is_short, parse_creator, parse_video, split_inputs,
                         split_lines, user_url, video_from_detail, video_from_search, video_from_space)
    from .login import login_by_qrcode, needs_verify, wait_verify

    action = params.get("_action")            # check / login / cookie：账号页发起的检查、扫码登录、导入 Cookie，不采集
    mode = params.get("mode") or "search"
    if mode not in ("search", "creator", "detail"):
        ctx.fail("error", f"采集方式 {mode} 不支持")
    keywords = split_lines(params.get("keyword"))
    keyword = keywords[0] if keywords else ""
    creator_inputs = split_inputs(params.get("creator_urls"))
    video_inputs = split_inputs(params.get("video_urls"))
    if not action:
        if mode == "search" and not keywords:
            ctx.fail("error", "缺少参数：搜索关键词")
        if mode == "creator" and not creator_inputs:
            ctx.fail("error", "缺少参数：UP主主页")
        if mode == "detail" and not video_inputs:
            ctx.fail("error", "缺少参数：视频链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 200 if mode == "search" else 1000))
    only_new = bool(params.get("only_new"))
    fetch_detail = bool(params.get("fetch_detail", True))
    max_comments = max(0, int(params.get("max_comments", 20)))
    from agent.sdk.gate import CommentGate, RecentSkip
    gate = CommentGate(params, max_comments, mode)
    recent = RecentSkip(ctx, "bili", params, mode)
    with_sub = bool(params.get("with_sub_comments", False))
    max_sub = max(0, int(params.get("max_sub_comments", 10)))
    dm = params.get("download_media")
    download = "none" if dm in (None, False, "", "none", "false") else ("all" if dm == "all" or params.get("download_video") else "images")
    order = params.get("order") or ""
    span = TIME_RANGES.get(str(params.get("time_range") or "0"), 0)
    cp_key = "|".join(keywords) if mode == "search" else f"{mode}:" + "|".join(creator_inputs if mode == "creator" else video_inputs)
    ctx.mark_complete(False, {"search": "搜索结果只取前 N 个，不是完整列表", "creator": "UP 主投稿按条数上限采，评论也只取前 N 条",
                              "detail": "指定视频的评论只取前 N 条"}[mode])
    guest = params.get("guest_mode") in (True, "true", 1) and not action
    profile = f"bili_guest" if guest else (params.get("_profile") or "bili")      # 用哪个账号（浏览器目录 + 每日额度都按账号分开）
    throttle = ctx.throttle(profile, interval=params.get("interval") or [2, 5],
                            rest_every=params.get("rest_every") or [15, 25],
                            rest_seconds=params.get("rest_seconds") or [20, 60],
                            daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]))
    ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，今天已请求 {throttle.today_count()}/{throttle.daily_limit} 次")
    ctx.log("评论：" + gate.describe() + (f"；{recent.describe()}" if recent.describe() else ""))

    async with persistent_context(ctx, profile) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await open_page(ctx, page, BILI_URL)
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", ".bilibili.com")
            await open_page(ctx, page, BILI_URL)
        await asyncio.sleep(2)
        ua = await page.evaluate("() => navigator.userAgent")
        client = BiliClient({"User-Agent": ua, "Referer": BILI_URL + "/", "Origin": BILI_URL, "Accept": "application/json"},
                            page, {}, throttle=throttle)
        await client.update_cookies(bctx)
        if guest:                                  # 游客：不检查登录、不扫码、不上报账号
            if await needs_verify(page):
                await wait_verify(ctx, page)
            ctx.log("游客访问：不登录，不占用账号额度" + ("（B站没登录时评论只能看到前几条）" if max_comments > 3 else ""))
        else:
            if await needs_verify(page):
                if action in ("check", "cookie"):
                    report(ctx, "bili", False, status="verify", message="B站要求验证", throttle=throttle)
                    return
                await wait_verify(ctx, page)
            if not await client.pong():
                if not_logged_in(ctx, "bili", params, throttle, "B站"):
                    return
                await login_by_qrcode(ctx, bctx, page, client)
            me = await client.nav()
            report(ctx, "bili", True, me.get("uname"), user_url(me.get("mid")), throttle=throttle)
            ctx.log(f"登录态有效：{me.get('uname') or '（未取到昵称）'}")
            if action in ("check", "login", "cookie"):
                return

        # ---------- 断点续爬：额度用完换号、停止后继续、崩溃重试时，控制中心把上次的进度传回来 ----------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的视频（aid）
        done_set = set(done)
        comments_done = set(cp.get("comments_done") or [])
        comment_pos: dict = dict(cp.get("comment_pos") or {})     # 评论抓到一半：{aid: [下一页游标, 已抓一级评论数]}
        counts: dict = dict(cp.get("comment_counts") or {})
        likes: dict = dict(cp.get("like_counts") or {})          # 点赞数（评论门槛用）
        titles: dict = dict(cp.get("titles") or {})
        srcs: dict = dict(cp.get("srcs") or {})
        kws: dict = dict(cp.get("kws") or {})                     # 关键词：{词: {page_no, count, finished}}
        creators: dict = dict(cp.get("creators") or {})           # UP 主：{mid: {pn, count, finished, nickname}}
        comment_total = int(cp.get("comment_total") or 0)
        forbidden = 0
        if cp:
            ctx.log(f"从断点继续：已存视频 {len(done)} 个，其中评论抓完 {len(comments_done)} 个")

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "comments_done": sorted(comments_done),
                                 "comment_pos": comment_pos, "comment_counts": counts, "like_counts": likes, "titles": titles, "srcs": srcs,
                                 "kws": kws, "creators": creators, "comment_total": comment_total})

        async def save_comments(aid: str, raw: list, root: str):
            items = []
            for c in raw:
                d = comment_row(aid, c, root)
                if d["comment_id"] and gate.keep(d.get("like_count")):
                    items.append({"platform": "bili", "item_type": "comment", "item_key": d["comment_id"],
                                  "keyword": srcs.get(aid) or keyword, "data": d, "raw": c})
            if items:
                ctx.save_items(items)

        async def do_comments(aid: str):
            nonlocal forbidden, comment_total
            if max_comments <= 0 or aid in comments_done:
                return
            if counts.get(aid) == 0:
                comments_done.add(aid)
                recent.mark([aid], comments=True)
                return
            ok = gate.allow(counts.get(aid), likes.get(aid), aid)
            if ok is None:                                         # 按排名：列表翻完再挑
                return
            if not ok:                                             # 没到评论门槛：不抓
                comments_done.add(aid)
                return
            start = comment_pos.get(aid) or [0, 0]

            def progress(nxt, roots):
                comment_pos[aid] = [nxt, roots]
                save_cp()
            try:
                n = await client.get_all_comments(aid, max_comments, with_sub, lambda raw, root: save_comments(aid, raw, root),
                                                  start_next=start[0], start_roots=start[1], on_progress=progress, max_sub=max_sub)
                forbidden = 0
                comment_total += n
                comments_done.add(aid)
                comment_pos.pop(aid, None)
                recent.mark([aid], comments=True)
                save_cp()
                ctx.log(f"  《{(titles.get(aid) or aid)[:30]}》评论 {n} 条" + ("（接着上次）" if start != [0, 0] else ""))
            except ForbiddenError as e:
                forbidden += 1
                ctx.alert("forbidden", f"  评论接口被拦截：{str(e)[:120]}", video_id=aid, reason=str(e)[:500])
                if forbidden >= 3:
                    ctx.fail("sign_invalid", "评论接口连续 3 次被拦截，签名可能失效或账号被风控")
            except DataFetchError as e:
                ctx.alert("fetch_error", f"  评论获取失败：{str(e)[:200]}", video_id=aid, reason=str(e)[:500])

        async def fetch_media(d: dict):
            if download == "none":
                return
            files = [("cover", d.get("cover_url"))]
            if download == "all" and d.get("_cid"):
                try:
                    pu = await client.play_url(d["video_id"], d["_cid"])
                    url = ((pu.get("durl") or [{}])[0]).get("url")
                    if url:
                        files.append(("video", url))
                except (ForbiddenError, DataFetchError) as e:
                    ctx.alert("fetch_error", f"  视频地址获取失败：{str(e)[:150]}", video_id=d["video_id"])
            local = await asyncio.to_thread(ctx.save_media, "bili", d["video_id"], files, BILI_URL + "/", ua)
            d["cover_local"] = local.get("cover", "")
            d["video_local"] = local.get("video", "")

        async def save_videos(rows: list, label: str, detail: bool) -> list:
            """视频入库（按需先补详情），记进断点；返回入库的数据。"""
            items, fresh_keys = [], []
            rec = recent.check([d.get("video_id") for d in rows if d.get("video_id") not in done_set])
            for d in rows:
                aid = d.get("video_id")
                if not aid or aid in done_set:
                    continue
                r = rec.get(aid) or {}
                if r.get("comments"):                      # 评论最近抓过：这次不抓
                    comments_done.add(aid)
                    recent.comment_hits += 1
                if r.get("saved"):                         # 最近采过：用列表信息记进结果，不再请求详情、不下载
                    recent.saved_hits += 1
                elif detail:
                    try:
                        det = video_from_detail(await client.video_detail(aid=aid))
                        if det.get("video_id"):
                            d = det
                    except ForbiddenError as e:
                        ctx.alert("forbidden", f"  视频 {aid} 详情被拦截，用列表里的信息：{str(e)[:120]}", video_id=aid)
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"  视频 {aid} 详情获取失败，用列表里的信息：{str(e)[:120]}", video_id=aid)
                if not r.get("saved"):
                    await fetch_media(d)
                    fresh_keys.append(aid)
                data = {k: v for k, v in d.items() if not k.startswith("_")}
                done_set.add(aid)
                done.append(aid)
                counts[aid] = data.get("comment_count")
                likes[aid] = data.get("liked_count")
                titles[aid] = (data.get("title") or "")[:60]
                srcs[aid] = label
                items.append({"platform": "bili", "item_type": "video", "item_key": aid, "keyword": label, "data": data, "raw": d})
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            save_cp()
            return [it["data"] for it in items]

        async def to_long(text: str) -> str:
            if is_short(text):
                url = await resolve_redirect(text, ua)
                if not url:
                    ctx.alert("fetch_error", f"短链解析失败：{text}", url=text)
                return url
            return text

        for aid in list(done):                                    # 先补上次存了视频但评论没抓完的
            await do_comments(aid)

        if mode == "search":
            begin = int(time.time()) - span if span else 0
            for kw in keywords:
                ks = kws.setdefault(kw, {"page_no": 1, "count": 0, "finished": False})
                if ks.get("finished"):
                    continue
                if len(keywords) > 1:
                    ctx.log(f"关键词「{kw}」：从第 {ks['page_no']} 页开始搜，最多采 {max_items} 个")
                empty_pages = 0
                while ks["count"] < max_items:
                    try:
                        res = await client.search(kw, ks["page_no"], order, begin, 0)
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"搜索接口被拦截（风控）：{e}")
                    except DataFetchError as e:
                        ctx.fail("error", f"搜索失败：{e}")
                    ks["page_no"] += 1
                    result = [v for v in res.get("result") or [] if v.get("type", "video") == "video"]
                    if not result:
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    rows = [video_from_search(v) for v in result]
                    rows = [r for r in rows if r["video_id"] not in done_set][: max_items - ks["count"]]
                    saved = await save_videos(rows, kw, fetch_detail)
                    ks["count"] += len(saved)
                    save_cp()
                    ctx.log(f"「{kw}」第 {ks['page_no'] - 1} 页：保存视频 {len(saved)} 个，这个词累计 {ks['count']}/{max_items}")
                    empty_pages = 0 if saved else empty_pages + 1
                    for d in saved:
                        await do_comments(d["video_id"])
                    if ks["page_no"] > int(res.get("numPages") or 0):
                        ctx.log(f"「{kw}」搜索结果到底了")
                        break
                    if empty_pages >= 5:
                        ctx.log(f"「{kw}」连续 5 页都是采过的视频，换下一个词")
                        break
                ks["finished"] = True
                save_cp()
        elif mode == "creator":
            for text in creator_inputs:
                mid = parse_creator(await to_long(text))
                if not mid:
                    ctx.alert("fetch_error", f"认不出 UP 主主页：{text}", url=text)
                    continue
                st = creators.setdefault(mid, {"pn": 1, "count": 0, "finished": False})
                if st.get("finished"):
                    continue
                ctx.log(f"UP 主 {st.get('nickname') or mid}：从第 {st['pn']} 页开始翻，最多采 {max_items} 个" + ("，只采新发布的" if only_new else ""))
                while st["count"] < max_items:
                    try:
                        res = await client.creator_videos(mid, st["pn"])
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"UP 主投稿接口被拦截（风控）：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"UP 主 {mid} 投稿获取失败：{str(e)[:200]}", mid=mid, reason=str(e)[:500])
                        break
                    vlist = ((res.get("list") or {}).get("vlist")) or []
                    total = int((res.get("page") or {}).get("count") or 0)
                    if vlist and not st.get("nickname"):
                        st["nickname"] = vlist[0].get("author") or mid
                    label = f"主页:{st.get('nickname') or mid}"[:128]
                    rows = [video_from_space(v) for v in vlist]
                    top = {r["video_id"] for r in rows if r.get("_top")}
                    rows = [r for r in rows if r["video_id"] not in done_set][: max_items - st["count"]]
                    saved = await save_videos(rows, label, fetch_detail)
                    st["count"] += len(saved)
                    st["pn"] += 1
                    reached_old = False
                    if only_new:
                        new_ids = set(ctx.last_new)
                        old = [d["video_id"] for d in saved if d["video_id"] not in new_ids]
                        for aid in old:
                            comments_done.add(aid)
                        reached_old = any(aid not in top for aid in old)
                    save_cp()
                    ctx.log(f"  第 {st['pn'] - 1} 页：保存视频 {len(saved)} 个，这个 UP 主累计 {st['count']}/{max_items}")
                    for d in saved:
                        await do_comments(d["video_id"])
                    if reached_old:
                        ctx.log("  翻到以前采过的视频了，后面都是更早发的，这个 UP 主到此为止")
                        break
                    if not vlist or (st["pn"] - 1) * 30 >= total:
                        break
                st["finished"] = True
                save_cp()
        else:
            for text in video_inputs:
                kind, vid = parse_video(await to_long(text))
                if not kind:
                    ctx.alert("fetch_error", f"认不出视频链接：{text}", url=text)
                    continue
                try:
                    d = video_from_detail(await client.video_detail(**({"aid": vid} if kind == "aid" else {"bvid": vid})))
                except ForbiddenError as e:
                    ctx.fail("sign_invalid", f"视频详情接口被拦截（风控）：{e}")
                except DataFetchError as e:
                    ctx.alert("not_found" if "-404" in str(e) or "62002" in str(e) else "fetch_error",
                              f"视频 {vid} 获取失败：{str(e)[:200]}", video=vid)
                    continue
                if d["video_id"] in done_set:
                    await do_comments(d["video_id"])
                    continue
                for s_ in await save_videos([d], "指定视频", False):
                    ctx.log(f"视频《{(s_.get('title') or vid)[:30]}》已保存")
                    await do_comments(s_["video_id"])

        if gate.waiting and max_comments > 0:                      # 按排名：列表翻完了，挑出互动最高的再抓评论
            ctx.log(gate.pick({k: (counts.get(k), likes.get(k), srcs.get(k)) for k in done}))
            for k in list(done):
                await do_comments(k)
        saved_note = "；".join(x for x in (gate.summary(), recent.summary()) if x)
        ctx.log(f"完成：视频 {len(done)} 个，评论 {comment_total} 条；{throttle.summary()}" + (f"；省下的请求：{saved_note}" if saved_note else ""))
