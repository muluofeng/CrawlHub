"""抖音采集插件：关键词搜索 / 账号主页 / 指定作品，可带评论。

以 MediaCrawler 抖音模块为蓝本（见 client.py / helper.py / login.py 文件头与 LICENSE_MediaCrawler.txt）：
浏览器负责扫码登录、维护 cookie 和提供 msToken，数据通过 httpx 调抖音接口获取，评论接口的 a_bogus 由 douyin.js 计算。
仅供个人学习研究使用，请控制频率。结果写入通用表后同步到 douyin_aweme / douyin_aweme_comment。
"""

from agent.sdk.gate import RECENT_PARAMS, gate_params
from agent.sdk.params import with_groups

META = {
    "name": "douyin_search",
    "title": "抖音采集（关键词 / 账号主页 / 指定作品）",
    "version": "2.5.0",
    "noun": "作品",
    "mode_defaults": {"search": {"sort": "1", "publish_time": "180"}},
    "capabilities": ["browser", "nodejs"],
    "slot": "browser",
    "exclusive": "douyin",
    "default_daily_limit": 800,   # 账号没单独设置每日上限时用这个（在「账号」页按账号改）
    "account_platform": "douyin",     # 同一节点同时只跑一个抖音任务（同一账号、同一浏览器目录）
    "params": {
        "mode": {"label": "采集方式", "default": "search", "desc": "按关键词搜、采某几个账号主页上的作品，或者直接采指定的作品",
                 "options": [{"value": "search", "label": "关键词搜索"}, {"value": "creator", "label": "账号主页"},
                             {"value": "detail", "label": "指定作品"}]},
        "keyword": {"label": "搜索关键词", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["search"]},
                    "desc": "每行一个（也可以用逗号隔开）。多个关键词依次各搜一遍，每个词最多采「最多作品数」个；同一个作品只存一份。"
                            "一行里写「手工 水饺」是按这两个词一起搜"},
        "creator_urls": {"label": "账号主页", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：主页链接（https://www.douyin.com/user/…）、v.douyin.com 分享短链，或 sec_uid"},
        "aweme_urls": {"label": "作品链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                       "desc": "每行一个：作品链接（/video/…、/note/…、带 modal_id 的链接）、v.douyin.com 分享短链，或作品 ID"},
        "max_items": {"label": "最多作品数", "default": 20, "when": {"mode": ["search", "creator"]},
                      "desc": "关键词搜索：每个关键词最多采多少个（上限 200）；账号主页：每个账号最多采多少个（上限 1000，从最新发布的往前采）"},
        "only_new": {"label": "只采新发布的", "default": False, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的作品就停（置顶的不算），适合定时盯账号：每次只采上次之后新发的，很省请求"},
        **RECENT_PARAMS,
        "max_comments": {"label": "每个作品最多评论数", "default": 20, "desc": "每个作品最多一级评论数，0 表示不抓评论"},
        **gate_params("作品"),
        "with_sub_comments": {"label": "抓子评论", "default": False, "desc": "是否抓评论下的回复"},
        "max_sub_comments": {"label": "每条评论最多回复数", "default": 10,
                             "desc": "开了抓子评论时，每条一级评论最多抓多少条回复；0 表示不限（热门内容一条评论下可能有上千条回复，很耗额度）"},
        "sort": {"label": "排序", "when": {"mode": ["search"]}, "options": [{"value": "0", "label": "综合"}, {"value": "1", "label": "最多点赞"},
                                             {"value": "2", "label": "最新发布"}], "default": "0", "desc": "搜索结果排序方式"},
        "publish_time": {"label": "发布时间", "when": {"mode": ["search"]}, "options": [{"value": "0", "label": "不限"}, {"value": "1", "label": "一天内"},
                                                       {"value": "7", "label": "一周内"}, {"value": "180", "label": "半年内"}],
                         "default": "0", "desc": "只看这段时间内发布的"},
        "download_media": {"label": "下载封面和图片", "default": False,
                           "desc": "存到控制中心（目录在「系统设置」里配），结果页优先显示本地副本，不怕平台地址过期（几个小时就失效）。"
                                   "已经下载过的不会重复下载"},
        "download_video": {"label": "同时下载视频", "default": False, "when": {"download_media": ["true"]},
                           "desc": "视频很占空间（约 10MB 一个），按需打开"},
        "show_browser": {"label": "显示浏览器窗口", "default": False,
                         "desc": "在节点电脑上弹出浏览器窗口；抖音要求滑块或身份验证时，需要打开它在窗口里手动完成"},
        "interval": {"label": "请求间隔", "default": [2, 5], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [15, 25], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [20, 60], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "aweme": "aweme_id、aweme_type（video / note）、title、desc、create_time、aweme_url、cover_url、video_download_url、"
                 "note_download_url、tags、liked_count、collected_count、comment_count、share_count、nickname、avatar、user_url、follower_count",
        "comment": "comment_id、aweme_id、parent_comment_id、root_comment_id、content、create_time、like_count、sub_comment_count、"
                   "ip_location、pictures、nickname、avatar、user_url",
    },
}

PAGE_SIZE = 10        # 抖音搜索每页按 10 个算偏移（原项目做法）
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio

    from agent.sdk.browser import import_cookies, open_page, persistent_context

    from .client import COOKIE_URLS, DataFetchError, DouYinClient, ForbiddenError
    from .helper import (DOUYIN_URL, PublishTimeType, SearchSortType, convert_cookies, extract_aweme, extract_comment,
                         parse_aweme, parse_creator, split_inputs, split_lines)
    from .login import check_self_page, is_logged_in, login_by_qrcode, needs_verify, wait_verify

    from agent.sdk.account import not_logged_in, report

    action = params.get("_action")            # check / login：账号页发起的检查、扫码登录，不采集
    mode = params.get("mode") or "search"
    if mode not in ("search", "creator", "detail"):
        ctx.fail("error", f"采集方式 {mode} 不支持")
    keywords = split_lines(params.get("keyword"))
    keyword = keywords[0] if keywords else ""
    creator_inputs = split_inputs(params.get("creator_urls"))
    aweme_inputs = split_inputs(params.get("aweme_urls"))
    if not action:
        if mode == "search" and not keywords:
            ctx.fail("error", "缺少参数：搜索关键词")
        if mode == "creator" and not creator_inputs:
            ctx.fail("error", "缺少参数：账号主页")
        if mode == "detail" and not aweme_inputs:
            ctx.fail("error", "缺少参数：作品链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 200 if mode == "search" else 1000))
    only_new = bool(params.get("only_new"))
    # 下载图片 / 视频：默认不下载。兼容早先的取值 none / images / all
    dm = params.get("download_media")
    download = "none" if dm in (None, False, "", "none", "false") else ("all" if dm == "all" or params.get("download_video") else "images")
    # 断点归属：参数变了（换关键词 / 换账号列表）就不沿用上次的断点
    cp_key = "|".join(keywords) if mode == "search" else f"{mode}:" + "|".join(creator_inputs if mode == "creator" else aweme_inputs)
    max_comments = max(0, int(params.get("max_comments", 20)))
    from agent.sdk.gate import CommentGate, RecentSkip
    gate = CommentGate(params, max_comments, mode)
    recent = RecentSkip(ctx, "douyin", params, mode)
    with_sub = bool(params.get("with_sub_comments", False))
    max_sub = max(0, int(params.get("max_sub_comments", 10)))      # 每条一级评论最多抓多少条回复，0 = 不限
    try:
        sort = SearchSortType(int(params.get("sort") or 0))
        ptime = PublishTimeType(int(params.get("publish_time") or 0))
    except ValueError as e:
        ctx.fail("error", f"参数取值无效：{e}")
    headless = not bool(params.get("show_browser")) and ctx.headless
    ctx.mark_complete(False, {"search": "搜索结果只取前 N 个，不是完整列表", "creator": "主页作品按条数上限采，评论也只取前 N 条",
                              "detail": "指定作品的评论只取前 N 条"}[mode])
    profile = params.get("_profile") or "douyin"      # 用哪个账号（浏览器目录 + 每日额度都按账号分开）
    throttle = ctx.throttle(profile, interval=params.get("interval") or [2, 5],
                            rest_every=params.get("rest_every") or [15, 25],
                            rest_seconds=params.get("rest_seconds") or [20, 60],
                            daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]))
    ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，今天已请求 "
            f"{throttle.today_count()}/{throttle.daily_limit} 次；浏览器{'无头' if headless else '显示窗口'}")
    ctx.log("评论：" + gate.describe() + (f"；{recent.describe()}" if recent.describe() else ""))

    async with persistent_context(ctx, profile, headless=headless) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await open_page(ctx, page, DOUYIN_URL)
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", ".douyin.com")
            await open_page(ctx, page, DOUYIN_URL)
        await asyncio.sleep(3)
        if not await is_logged_in(bctx, page):
            if not_logged_in(ctx, "douyin", params, throttle, "抖音"):
                return
            await login_by_qrcode(ctx, bctx, page, headless)
        if await needs_verify(page):
            if action in ("check", "cookie"):
                report(ctx, "douyin", False, status="verify", message="抖音要求过验证", throttle=throttle)
                return
            await wait_verify(ctx, page, headless)
        if action in ("check", "login", "cookie"):
            # 检查 / 扫码登录：再打开「我的主页」确认服务器那边也认，并取昵称（采集时不多开这个页面）
            r = await check_self_page(ctx, page)
            if r["status"] != "active":
                report(ctx, "douyin", False, status=r["status"], message=r.get("message"), throttle=throttle)
                ctx.alert("account", f"「我的主页」检查：{r.get('message') or r['status']}", profile=profile)
                return
            report(ctx, "douyin", True, r.get("user_name"), r.get("user_url"), message=r.get("message"), throttle=throttle)
            ctx.log(f"登录态有效：{r.get('user_name') or '（未取到昵称）'}")
            return
        report(ctx, "douyin", True, throttle=throttle)
        ctx.log("登录态有效")
        cookie_str, cookie_dict = convert_cookies(await bctx.cookies(COOKIE_URLS))
        ua = await page.evaluate("() => navigator.userAgent")
        client = DouYinClient(headers={
            "User-Agent": ua, "Cookie": cookie_str,
            "Host": "www.douyin.com", "Origin": DOUYIN_URL + "/", "Referer": DOUYIN_URL + "/",
            "Content-Type": "application/json;charset=UTF-8",
        }, page=page, cookie_dict=cookie_dict, throttle=throttle)

        async def save_comments(aweme_id: str, raw: list, is_sub: bool):
            items = []
            for c in raw:
                d = extract_comment(aweme_id, c, c.get("_root_cid", "") if is_sub else "")
                if d["comment_id"] and gate.keep(d.get("like_count")):
                    items.append({"platform": "douyin", "item_type": "comment", "item_key": d["comment_id"],
                                  "keyword": srcs.get(aweme_id) or keyword, "data": d, "raw": c})
            if items:
                ctx.save_items(items)

        # ---------- 断点续爬：额度用完换号、崩溃重试时，控制中心把上次的进度传回来 ----------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的作品（按顺序）
        done_set = set(done)
        comments_done = set(cp.get("comments_done") or [])        # 评论已抓完的作品
        comment_pos: dict = dict(cp.get("comment_pos") or {})     # 评论抓到一半的作品：[下一页游标, 已抓一级评论数]
        counts: dict = dict(cp.get("comment_counts") or {})       # 作品评论数（为 0 的不用抓）
        likes: dict = dict(cp.get("like_counts") or {})          # 点赞数（评论门槛用）
        titles: dict = dict(cp.get("titles") or {})
        page_no = int(cp.get("page_no") or 0)                     # 下一次要搜的页
        comment_total = int(cp.get("comment_total") or 0)
        creators: dict = dict(cp.get("creators") or {})           # 账号主页：{sec_uid: {cursor, count, finished, nickname}}
        srcs: dict = dict(cp.get("srcs") or {})                   # 作品来源（入库的「关键词」列）：关键词 / 主页:昵称 / 指定作品
        kws: dict = dict(cp.get("kws") or {})                     # 关键词搜索：{关键词: {page_no, count, finished}}
        if cp and mode == "search" and not kws and keywords:     # 旧版断点（只有一个关键词）
            kws[keywords[0]] = {"page_no": page_no, "count": len(done), "finished": False}
        if cp:
            ctx.log(f"从断点继续：已存作品 {len(done)} 个，其中评论抓完 {len(comments_done)} 个" +
                    (f"，关键词已搜完 {sum(1 for k in kws.values() if k.get('finished'))}/{len(keywords)} 个"
                     if mode == "search" else
                     f"，账号主页已采完 {sum(1 for c in creators.values() if c.get('finished'))}/{len(creator_inputs)} 个"
                     if mode == "creator" else ""))

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "comments_done": sorted(comments_done),
                                 "comment_pos": comment_pos, "comment_counts": counts, "like_counts": likes, "titles": titles,
                                 "page_no": page_no, "comment_total": comment_total, "creators": creators, "srcs": srcs,
                                 "kws": kws})

        async def fetch_media(d: dict):
            """按「下载图片 / 视频」把封面、图片（、视频）存到控制中心，本地地址写进 *_local 列。"""
            if download == "none":
                return
            imgs = [u for u in (d.get("note_download_url") or "").split(",") if u]
            files = [("cover", d.get("cover_url"))] + [(f"img_{i + 1:02d}", u) for i, u in enumerate(imgs)]
            if download == "all" and d.get("video_download_url"):
                files.append(("video", d["video_download_url"]))
            local = await asyncio.to_thread(ctx.save_media, "douyin", d["aweme_id"], files, DOUYIN_URL + "/", ua)
            d["cover_local"] = local.get("cover", "")
            d["images_local"] = ",".join(local[k] for k, _ in files if k.startswith("img_") and k in local)
            d["video_local"] = local.get("video", "")

        async def save_awemes(raw_list: list, label: str) -> list:
            """作品入库，记进断点；返回入库的数据（extract_aweme 的结果）。"""
            items, fresh_keys = [], []
            rec = recent.check([str((a or {}).get("aweme_id") or "") for a in raw_list])
            for a in raw_list:
                d = extract_aweme(a)
                if not d["aweme_id"] or d["aweme_id"] in done_set:
                    continue
                r = rec.get(d["aweme_id"]) or {}
                if r.get("comments"):                      # 评论最近抓过：这次不抓
                    comments_done.add(d["aweme_id"])
                    recent.comment_hits += 1
                if r.get("saved"):                         # 最近采过：只记进结果，不下载
                    recent.saved_hits += 1
                else:
                    await fetch_media(d)
                    fresh_keys.append(d["aweme_id"])
                done_set.add(d["aweme_id"])
                items.append({"platform": "douyin", "item_type": "aweme", "item_key": d["aweme_id"],
                              "keyword": label, "data": d, "raw": a})
                done.append(d["aweme_id"])
                counts[d["aweme_id"]] = d.get("comment_count") or 0
                likes[d["aweme_id"]] = d.get("liked_count")
                titles[d["aweme_id"]] = (d.get("title") or "")[:60]
                srcs[d["aweme_id"]] = label
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            save_cp()
            return [it["data"] for it in items]

        async def to_long(text: str) -> str:
            if "v.douyin.com" in text:
                url = await client.resolve_short_url(text if text.startswith("http") else "https://" + text)
                if not url:
                    ctx.alert("fetch_error", f"短链解析失败：{text}", url=text)
                return url
            return text

        forbidden = 0

        async def do_comments(aid: str):
            nonlocal forbidden, comment_total
            if max_comments <= 0 or aid in comments_done:
                return
            if not counts.get(aid):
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

            def progress(cursor, roots):
                comment_pos[aid] = [cursor, roots]
                save_cp()
            try:
                n = await client.get_all_comments(aid, max_comments, with_sub, max_sub=max_sub, callback=
                                                  lambda raw, sub: save_comments(aid, raw, sub),
                                                  start_cursor=start[0], start_roots=start[1], on_progress=progress)
                forbidden = 0
                comment_total += n
                comments_done.add(aid)
                comment_pos.pop(aid, None)
                recent.mark([aid], comments=True)
                save_cp()
                ctx.log(f"  《{(titles.get(aid) or aid)[:30]}》评论 {n} 条" + ("（接着上次）" if start != [0, 0] else ""))
            except ForbiddenError as e:
                forbidden += 1
                ctx.alert("forbidden", f"  评论接口被拦截：{str(e)[:120]}", aweme_id=aid, reason=str(e)[:500])
                if forbidden >= 3:
                    ctx.fail("sign_invalid", "评论接口连续 3 次被拦截，签名可能失效或账号被风控")
            except DataFetchError as e:
                ctx.alert("fetch_error", f"  评论获取失败：{str(e)[:200]}", aweme_id=aid, reason=str(e)[:500])

        # 先把上次存了作品但评论没抓完的补上
        for aid in list(done):
            await do_comments(aid)

        if mode == "search":
            for kw in keywords:
                ks = kws.setdefault(kw, {"page_no": 0, "count": 0, "finished": False})
                if ks.get("finished"):
                    continue
                if len(keywords) > 1:
                    where = "从头" if not ks["page_no"] else f"从第 {ks['page_no'] + 1} 页"
                    ctx.log(f"关键词「{kw}」：{where}开始搜，最多采 {max_items} 个")
                search_id, empty_pages = "", 0
                while ks["count"] < max_items:
                    try:
                        res = await client.search(kw, offset=ks["page_no"] * PAGE_SIZE, sort=sort, publish_time=ptime,
                                                  search_id=search_id)
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"搜索接口被拦截（风控或需要验证）：{e}")
                    except DataFetchError as e:
                        ctx.fail("error", f"搜索失败：{e}")
                    if "data" not in res:
                        if await needs_verify(page):
                            await wait_verify(ctx, page, headless)
                            continue
                        ctx.fail("sign_invalid", f"搜索没有返回数据，账号可能被风控：{str(res)[:200]}")
                    ks["page_no"] += 1
                    search_id = (res.get("extra") or {}).get("logid", "")
                    awemes = []
                    for post in res.get("data") or []:
                        info = post.get("aweme_info") or ((post.get("aweme_mix_info") or {}).get("mix_items") or [None])[0]
                        if info and info.get("aweme_id") and info["aweme_id"] not in done_set:
                            awemes.append(info)
                    if not awemes and not res.get("has_more"):
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    saved = await save_awemes(awemes[: max_items - ks["count"]], kw)
                    ks["count"] += len(saved)
                    save_cp()
                    ctx.log(f"「{kw}」第 {ks['page_no']} 页：保存作品 {len(saved)} 个，这个词累计 {ks['count']}/{max_items}")
                    empty_pages = 0 if saved else empty_pages + 1
                    for d in saved:
                        await do_comments(d["aweme_id"])
                    if not res.get("has_more"):
                        ctx.log(f"「{kw}」搜索结果到底了")
                        break
                    if empty_pages >= 5:
                        ctx.log(f"「{kw}」连续 5 页都是别的关键词已经采过的作品，换下一个词")
                        break
                ks["finished"] = True
                save_cp()
        elif mode == "creator":
            for text in creator_inputs:
                sec_uid = parse_creator(await to_long(text))
                if not sec_uid:
                    ctx.alert("fetch_error", f"认不出账号主页：{text}", url=text)
                    continue
                st = creators.setdefault(sec_uid, {"cursor": 0, "count": 0, "finished": False})
                if st.get("finished"):
                    continue
                if not st.get("nickname"):
                    try:
                        user = (await client.get_user_info(sec_uid)).get("user") or {}
                        st["nickname"], st["aweme_count"] = user.get("nickname") or sec_uid, user.get("aweme_count")
                    except (ForbiddenError, DataFetchError) as e:
                        ctx.alert("fetch_error", f"账号信息获取失败：{str(e)[:200]}", sec_uid=sec_uid, reason=str(e)[:500])
                        st["nickname"] = sec_uid
                label = f"主页:{st['nickname']}"[:128]
                ctx.log(f"账号「{st['nickname']}」（主页共 {st.get('aweme_count', '?')} 个作品）："
                        f"{'从头' if not st['cursor'] else '从断点'}开始翻，最多采 {max_items} 个" + ("，只采新发布的" if only_new else ""))
                reached_old = False
                while st["count"] < max_items:
                    try:
                        res = await client.get_user_aweme_posts(sec_uid, st["cursor"])
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"主页作品接口被拦截（风控或需要验证）：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"主页作品获取失败：{str(e)[:200]}", sec_uid=sec_uid, reason=str(e)[:500])
                        break
                    if res.get("status_code") not in (0, None):
                        ctx.alert("fetch_error", f"主页作品接口返回错误：{str(res)[:200]}", sec_uid=sec_uid)
                        break
                    lst = (res.get("aweme_list") or [])[: max_items - st["count"]]
                    saved = await save_awemes(lst, label)
                    st["count"] += len(saved)
                    st["cursor"] = res.get("max_cursor") or 0
                    if only_new:
                        new_ids = set(ctx.last_new)
                        top = {str(a.get("aweme_id")) for a in lst if a.get("is_top")}
                        old = [d["aweme_id"] for d in saved if d["aweme_id"] not in new_ids]
                        for aid in old:                      # 以前采过的：不再抓评论
                            comments_done.add(aid)
                        reached_old = any(aid not in top for aid in old)
                    save_cp()
                    ctx.log(f"  第 {st.get('pages', 0) + 1} 页：保存作品 {len(saved)} 个，这个账号累计 {st['count']}/{max_items}")
                    st["pages"] = st.get("pages", 0) + 1
                    for d in saved:
                        await do_comments(d["aweme_id"])
                    if reached_old:
                        ctx.log("  翻到以前采过的作品了，后面都是更早发的，这个账号到此为止")
                        break
                    if not res.get("has_more") or not lst:
                        break
                st["finished"] = True
                save_cp()
        else:
            for text in aweme_inputs:
                aid = parse_aweme(await to_long(text))
                if not aid:
                    ctx.alert("fetch_error", f"认不出作品链接：{text}", url=text)
                    continue
                if aid in done_set:
                    await do_comments(aid)
                    continue
                try:
                    a = await client.get_video_by_id(aid)
                except ForbiddenError as e:
                    ctx.fail("sign_invalid", f"作品详情接口被拦截（风控或需要验证）：{e}")
                except DataFetchError as e:
                    ctx.alert("fetch_error", f"作品 {aid} 详情获取失败：{str(e)[:200]}", aweme_id=aid, reason=str(e)[:500])
                    continue
                if not a:
                    ctx.alert("not_found", f"作品 {aid} 不存在或已删除", aweme_id=aid)
                    continue
                saved = await save_awemes([a], "指定作品")
                ctx.log(f"作品《{(titles.get(aid) or aid)[:30]}》已保存")
                for d in saved:
                    await do_comments(d["aweme_id"])
        if gate.waiting and max_comments > 0:                      # 按排名：列表翻完了，挑出互动最高的再抓评论
            ctx.log(gate.pick({k: (counts.get(k), likes.get(k), srcs.get(k)) for k in done}))
            for k in list(done):
                await do_comments(k)
        collected = len(done)

        saved_note = "；".join(x for x in (gate.summary(), recent.summary()) if x)
        ctx.log(f"完成：作品 {collected} 个，评论 {comment_total} 条；{throttle.summary()}" + (f"；省下的请求：{saved_note}" if saved_note else ""))
