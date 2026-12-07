"""知乎采集插件：关键词搜索 / 用户主页 / 指定回答或文章，可带评论。

以 MediaCrawler 知乎模块为蓝本（见 client.py / helper.py / login.py 文件头与 LICENSE_MediaCrawler.txt）：
浏览器负责扫码登录与维护 cookie，数据通过 httpx 调知乎接口获取，x-zse-96 签名由 zhihu.js 计算。
仅供个人学习研究使用，请控制频率。
"""

from agent.sdk.gate import RECENT_PARAMS, gate_params
from agent.sdk.params import with_groups

META = {
    "name": "zhihu_search",
    "title": "知乎采集（关键词 / 用户主页 / 指定内容）",
    "version": "2.3.0",
    "noun": "内容",
    "mode_defaults": {"search": {"sort": "upvoted_count", "time_range": "half_a_year"}},
    "capabilities": ["browser", "nodejs"],
    "slot": "browser",
    "exclusive": "zhihu",
    "default_daily_limit": 1000,   # 账号没单独设置每日上限时用这个（在「账号」页按账号改）
    "account_platform": "zhihu",   # 用的是哪个平台的登录态（「账号」页按它管理）      # 同一节点同时只跑一个知乎任务（同一账号、同一浏览器目录）
    "params": {
        "mode": {"label": "采集方式", "default": "search", "desc": "按关键词搜、采某几个用户主页上的回答 / 文章 / 视频，或者直接采指定的回答、文章",
                 "options": [{"value": "search", "label": "关键词搜索"}, {"value": "creator", "label": "用户主页"},
                             {"value": "detail", "label": "指定内容"}]},
        "keyword": {"label": "搜索关键词", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["search"]},
                    "desc": "每行一个（也可以用逗号隔开）。多个关键词依次各搜一遍，每个词最多采「最多内容条数」条；同一条内容只存一份"},
        "creator_urls": {"label": "用户主页", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：用户主页链接（https://www.zhihu.com/people/…）或 url_token"},
        "creator_types": {"label": "采哪些内容", "default": "all", "when": {"mode": ["creator"]},
                          "options": [{"value": "all", "label": "回答 + 文章 + 视频"}, {"value": "answer", "label": "只要回答"},
                                      {"value": "article", "label": "只要文章"}, {"value": "zvideo", "label": "只要视频"}],
                          "desc": "全部时按回答、文章、视频的顺序采，每类都从最新发布的往前"},
        "content_urls": {"label": "内容链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                         "desc": "每行一个：回答链接（/question/…/answer/…）或文章链接（zhuanlan.zhihu.com/p/…）。视频和只有问题的链接暂不支持"},
        "max_items": {"label": "最多内容条数", "default": 20, "when": {"mode": ["search", "creator"]},
                      "desc": "关键词搜索：每个关键词最多采多少条（上限 200）；用户主页：每个用户最多采多少条（上限 1000）"},
        "only_new": {"label": "只采新发布的", "default": False, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的内容就停，适合定时盯用户：每次只采上次之后新发的"},
        **RECENT_PARAMS,
        "max_comments": {"label": "每条最多评论数", "default": 20, "desc": "每条内容最多一级评论数，0 表示不抓评论"},
        **gate_params("内容"),
        "with_sub_comments": {"label": "抓子评论", "default": False, "desc": "是否抓子评论"},
        "max_sub_comments": {"label": "每条评论最多回复数", "default": 10,
                             "desc": "开了抓子评论时，每条一级评论最多抓多少条回复；0 表示不限（热门内容一条评论下可能有上千条回复，很耗额度）"},
        "fetch_detail": {"label": "补充收藏数", "default": True, "when": {"mode": ["search", "creator"]},
                         "desc": "每条内容多请求一次详情接口，拿收藏数、感谢 / 喜欢数（指定内容方式本来就有）"},
        "search_type": {"label": "内容类型", "when": {"mode": ["search"]}, "options": [{"value": "", "label": "全部"}, {"value": "answer", "label": "回答"}, {"value": "article", "label": "文章"}, {"value": "zvideo", "label": "视频"}], "default": "", "desc": "回答、文章或视频"},
        "sort": {"label": "排序", "when": {"mode": ["search"]}, "options": [{"value": "", "label": "综合"}, {"value": "upvoted_count", "label": "最多赞同"}, {"value": "created_time", "label": "最新发布"}], "default": "", "desc": "搜索结果排序方式"},
        "time_range": {"label": "时间范围", "when": {"mode": ["search"]}, "options": [{"value": "", "label": "不限"}, {"value": "a_day", "label": "一天内"}, {"value": "a_week", "label": "一周内"}, {"value": "a_month", "label": "一个月内"}, {"value": "three_months", "label": "三个月内"}, {"value": "half_a_year", "label": "半年内"}, {"value": "a_year", "label": "一年内"}], "default": "", "desc": "只看这段时间内发布的"},
        "interval": {"label": "请求间隔", "default": [2, 5], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [15, 25], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [20, 60], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "content": "content_id、content_type、title、content_text（全文）、content_url、author_name、author_url、author_headline、"
                   "author_followers、voteup_count、favorites_count、thanks_count、comment_count、visits_count、created_time、updated_time",
        "comment": "comment_id、content_id、parent_comment_id、root_comment_id、content、like_count、ip_location、publish_time、"
                   "user_name、user_avatar、user_url",
    },
}

ZHIHU_HEADERS = {
    "accept": "*/*",
    "accept-language": "zh-CN,zh;q=0.9",
    "priority": "u=1, i",
    "referer": "https://www.zhihu.com/search?q=python&time_interval=a_year&type=content",
    "x-api-version": "3.0.91",
    "x-app-za": "OS=Web",
    "x-requested-with": "fetch",
    "x-zse-93": "101_3_3.0",
}
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio
    from urllib.parse import quote

    from agent.sdk.browser import import_cookies, persistent_context

    from .client import DataFetchError, ForbiddenError, ZhiHuClient
    from .helper import (ZHIHU_URL, SearchSort, SearchTime, SearchType, ZhihuContent, convert_cookies, parse_content,
                         parse_people, split_inputs, split_lines)
    from .login import has_login_cookie, login_by_qrcode, needs_verify, wait_verify

    from agent.sdk.account import not_logged_in, report

    action = params.get("_action")            # check / login：账号页发起的检查、扫码登录，不采集
    mode = params.get("mode") or "search"
    if mode not in ("search", "creator", "detail"):
        ctx.fail("error", f"采集方式 {mode} 不支持")
    keywords = split_lines(params.get("keyword"))
    keyword = keywords[0] if keywords else ""
    creator_inputs = split_inputs(params.get("creator_urls"))
    content_inputs = split_inputs(params.get("content_urls"))
    if not action:
        if mode == "search" and not keywords:
            ctx.fail("error", "缺少参数：搜索关键词")
        if mode == "creator" and not creator_inputs:
            ctx.fail("error", "缺少参数：用户主页")
        if mode == "detail" and not content_inputs:
            ctx.fail("error", "缺少参数：内容链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 200 if mode == "search" else 1000))
    only_new = bool(params.get("only_new"))
    kinds = {"all": ["answers", "articles", "zvideos"], "answer": ["answers"], "article": ["articles"],
             "zvideo": ["zvideos"]}.get(params.get("creator_types") or "all", ["answers", "articles", "zvideos"])
    cp_key = "|".join(keywords) if mode == "search" else f"{mode}:" + "|".join(creator_inputs if mode == "creator" else content_inputs)
    max_comments = max(0, int(params.get("max_comments", 20)))
    from agent.sdk.gate import CommentGate, RecentSkip
    gate = CommentGate(params, max_comments, mode)
    recent = RecentSkip(ctx, "zhihu", params, mode)
    # 搜索结果按条数上限取前 N 条，不是完整列表：没出现不代表被删，控制中心只识别新增和修改
    ctx.mark_complete(False, {"search": "搜索结果只取前 N 条，不是完整列表", "creator": "用户内容按条数上限采，评论也只取前 N 条",
                              "detail": "指定内容的评论只取前 N 条"}[mode])
    with_sub = bool(params.get("with_sub_comments", False))
    max_sub = max(0, int(params.get("max_sub_comments", 10)))      # 每条一级评论最多抓多少条回复，0 = 不限
    profile = params.get("_profile") or "zhihu"      # 用哪个账号（浏览器目录 + 每日额度都按账号分开）
    throttle = ctx.throttle(profile, interval=params.get("interval") or [2, 5],
                            rest_every=params.get("rest_every") or [15, 25],
                            rest_seconds=params.get("rest_seconds") or [20, 60],
                            daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]))
    ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，每 {throttle.rest_every[0]}～"
            f"{throttle.rest_every[1]} 次歇 {throttle.rest_seconds[0]:g}～{throttle.rest_seconds[1]:g} 秒，"
            f"今天已请求 {throttle.today_count()}/{throttle.daily_limit} 次")
    ctx.log("评论：" + gate.describe() + (f"；{recent.describe()}" if recent.describe() else ""))
    try:
        sort, stype, trange = (SearchSort(params.get("sort", "")), SearchType(params.get("search_type", "")),
                               SearchTime(params.get("time_range", "")))
    except ValueError as e:
        ctx.fail("error", f"参数取值无效：{e}")

    async with persistent_context(ctx, profile) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await page.goto(ZHIHU_URL, wait_until="domcontentloaded")
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", ".zhihu.com")
            await page.goto(ZHIHU_URL, wait_until="domcontentloaded")
        if await needs_verify(page):
            if action in ("check", "cookie"):
                report(ctx, "zhihu", False, status="verify", message="知乎要求安全验证", throttle=throttle)
                return
            await wait_verify(ctx, page, "打开知乎时要求安全验证")
        cookie_str, cookie_dict = convert_cookies(await bctx.cookies([ZHIHU_URL]))
        ua = await page.evaluate("() => navigator.userAgent")        # 和浏览器用同一个 UA
        client = ZhiHuClient(headers={**ZHIHU_HEADERS, "user-agent": ua, "cookie": cookie_str},
                             cookie_dict=cookie_dict, throttle=throttle)

        if not (await has_login_cookie(bctx) and await client.pong()):
            if not_logged_in(ctx, "zhihu", params, throttle, "知乎"):
                return
            await login_by_qrcode(ctx, bctx, page)
            await client.update_cookies(bctx)
            if not await client.pong():
                ctx.fail("need_login", "扫码后登录态校验失败")
        me = await client.me()
        report(ctx, "zhihu", True, me.get("name"), me.get("url"), throttle=throttle)
        ctx.log(f"登录态有效：{me.get('name') or '（未取到昵称）'}")
        if action in ("check", "login", "cookie"):
            return

        if mode == "search":
            # 知乎搜索接口需要先打开一次搜索页拿到相关 cookie（MediaCrawler 的做法）
            await page.goto(f"{ZHIHU_URL}/search?q={quote(keyword)}&type=content", wait_until="domcontentloaded")
            await asyncio.sleep(5)
            await client.update_cookies(bctx)

        async def save_comments(comments, raws):
            kept = [(c, r) for c, r in zip(comments, raws) if gate.keep(c.like_count)]
            if not kept:
                return
            comments, raws = [c for c, _ in kept], [r for _, r in kept]
            ctx.save_items([{"platform": "zhihu", "item_type": "comment", "item_key": c.comment_id,
                             "keyword": srcs.get(f"{c.content_type}:{c.content_id}") or srcs.get(c.content_id) or keyword,
                             "data": c.model_dump(), "raw": r}
                            for c, r in zip(comments, raws)])

        # ---------- 断点续爬：额度用完换号、停止后继续、崩溃重试时，控制中心把上次的进度传回来 ----------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的内容（content_type:content_id）
        done_set = set(done)
        comments_done = set(cp.get("comments_done") or [])        # 评论已抓完（或不用抓）的内容
        pending: dict = dict(cp.get("pending") or {})             # 存了但评论还没抓完的内容（去掉正文）
        srcs: dict = dict(cp.get("srcs") or {})                   # 来源（入库的「关键词」列）：关键词 / 主页:昵称 / 指定内容
        kws: dict = dict(cp.get("kws") or {})                     # 关键词：{词: {page_no, count, finished}}
        creators: dict = dict(cp.get("creators") or {})           # 用户：{url_token: {kind_idx, offset, count, finished, nickname}}
        if cp and mode == "search" and not kws and keywords:     # 旧版断点（只有一个关键词）
            kws[keywords[0]] = {"page_no": int(cp.get("page_no") or 1), "count": len(done), "finished": False}
        comment_total = int(cp.get("comment_total") or 0)
        forbidden = 0
        if cp:
            ctx.log(f"从断点继续：已存内容 {len(done)} 条，还有 {len(pending)} 条的评论没抓完")

        async def call_with_verify(factory, what: str, url: str):
            """接口 403（冷却后还是 403）时打开对应页面看看：跳到了「安全验证」页就转远程人工处理，通过后重试一次；
            没有验证页就是签名失效或被风控，交给外层按 sign_invalid 处理。"""
            try:
                return await factory()
            except ForbiddenError:
                await page.goto(url, wait_until="domcontentloaded")
                await asyncio.sleep(3)
                if not await needs_verify(page):
                    raise
                await wait_verify(ctx, page, f"知乎{what}时要求安全验证")
                await client.update_cookies(bctx)
                return await factory()

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "comments_done": sorted(comments_done),
                                 "pending": pending, "srcs": srcs, "kws": kws, "creators": creators,
                                 "comment_total": comment_total})

        async def do_comments(c: ZhihuContent):
            nonlocal forbidden, comment_total
            key = f"{c.content_type}:{c.content_id}"
            if key in comments_done:
                return
            ok = max_comments > 0 and bool(c.comment_count) and gate.allow(c.comment_count, c.voteup_count, key)
            if ok is None:                                       # 按排名：列表翻完再挑，先留在 pending
                return
            if not c.comment_count:
                recent.mark([key], comments=True)
            if ok:
                try:
                    n = await client.get_note_all_comments(c, max_comments, with_sub, save_comments, max_sub)
                    forbidden = 0
                    comment_total += n
                    recent.mark([key], comments=True)
                    ctx.log(f"  《{(c.title or c.content_id)[:30]}》评论 {n} 条")
                except ForbiddenError as e:
                    forbidden += 1
                    ctx.alert("forbidden", f"  评论接口 403：{str(e)[:120]}", content=key, reason=str(e)[:500])
                    if forbidden >= 3:
                        ctx.fail("sign_invalid", "评论接口连续 3 次 403，签名可能失效或账号被风控")
                    return                                       # 没抓成：留在 pending，继续时再抓
                except DataFetchError as e:
                    ctx.alert("fetch_error", f"  评论获取失败：{str(e)[:200]}", content=key, reason=str(e)[:500])
            comments_done.add(key)
            pending.pop(key, None)
            save_cp()

        async def save_contents(contents: list, label: str, raw_map: dict, detail: bool) -> list:
            """按需补收藏数后入库，记进断点；返回入库的内容。"""
            contents = [c for c in contents if c.content_id and f"{c.content_type}:{c.content_id}" not in done_set]
            rec = recent.check([f"{c.content_type}:{c.content_id}" for c in contents])
            fresh_keys = [k for k in (f"{c.content_type}:{c.content_id}" for c in contents) if not (rec.get(k) or {}).get("saved")]
            recent.saved_hits += len(contents) - len(fresh_keys)
            if detail:
                for c in contents:
                    if f"{c.content_type}:{c.content_id}" not in fresh_keys:
                        continue                           # 最近采过：不再请求详情
                    try:
                        client._extractor.apply_detail(c, await client.get_content_detail(c))
                    except ForbiddenError:
                        ctx.alert("forbidden", f"  《{(c.title or c.content_id)[:30]}》详情接口 403，跳过收藏数", content=c.content_id)
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"  《{(c.title or c.content_id)[:30]}》详情获取失败：{str(e)[:200]}",
                                  content=c.content_id, reason=str(e)[:500])
            items = []
            for c in contents:
                c.source_keyword = label
                key = f"{c.content_type}:{c.content_id}"
                items.append({"platform": "zhihu", "item_type": "content", "item_key": key, "keyword": label,
                              "data": c.model_dump(), "raw": raw_map.get(c.content_id)})
                done.append(key)
                done_set.add(key)
                srcs[key] = label
                if (rec.get(key) or {}).get("comments"):   # 评论最近抓过：这次不抓
                    comments_done.add(key)
                    recent.comment_hits += 1
                else:
                    pending[key] = c.model_dump() | {"content_text": ""}
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            save_cp()
            return contents

        for d in list(pending.values()):                          # 先补上次存了内容但评论没抓完的
            await do_comments(ZhihuContent(**d))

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
                        contents, res = await call_with_verify(
                            lambda: client.search(kw, page=ks["page_no"], sort=sort, note_type=stype, search_time=trange),
                            "搜索", f"{ZHIHU_URL}/search?q={quote(kw)}&type=content")
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"搜索接口返回 403（签名失效或被风控）：{e}")
                    except DataFetchError as e:
                        ctx.fail("error", f"搜索失败：{e}")
                    if not contents:
                        ctx.log(f"「{kw}」没有更多搜索结果")
                        break
                    raw_map = {str((d.get("object") or {}).get("id")): d.get("object") for d in res.get("data", [])}
                    fresh = [c for c in contents if f"{c.content_type}:{c.content_id}" not in done_set][: max_items - ks["count"]]
                    saved = await save_contents(fresh, kw, raw_map, params.get("fetch_detail", True))
                    ks["count"] += len(saved)
                    ks["page_no"] += 1
                    save_cp()
                    ctx.log(f"「{kw}」第 {ks['page_no'] - 1} 页：保存内容 {len(saved)} 条，这个词累计 {ks['count']}/{max_items}")
                    empty_pages = 0 if saved else empty_pages + 1
                    for c in saved:
                        await do_comments(c)
                    if empty_pages >= 5:
                        ctx.log(f"「{kw}」连续 5 页都是采过的内容，换下一个词")
                        break
                ks["finished"] = True
                save_cp()
        elif mode == "creator":
            for text in creator_inputs:
                token = parse_people(text)
                if not token:
                    ctx.alert("fetch_error", f"认不出用户主页：{text}", url=text)
                    continue
                st = creators.setdefault(token, {"kind_idx": 0, "offset": 0, "count": 0, "finished": False})
                if st.get("finished"):
                    continue
                ctx.log(f"用户 {st.get('nickname') or token}：最多采 {max_items} 条" + ("，只采新发布的" if only_new else ""))
                while st["kind_idx"] < len(kinds) and st["count"] < max_items:
                    kind = kinds[st["kind_idx"]]
                    try:
                        contents, res = await call_with_verify(
                            lambda: client.get_member_contents(token, kind, st["offset"], 20),
                            "打开用户主页", f"{ZHIHU_URL}/people/{token}")
                    except ForbiddenError as e:
                        ctx.fail("sign_invalid", f"用户主页接口返回 403（签名失效或被风控）：{e}")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"用户 {token} 的{kind}获取失败：{str(e)[:200]}", url_token=token, reason=str(e)[:500])
                        contents, res = [], {}
                    totals = (res.get("paging") or {}).get("totals") or 0
                    if not contents and st["offset"] == 0 and totals:
                        ctx.alert("fetch_error", f"用户 {token} 显示有 {totals} 条{dict(answers='回答', articles='文章', zvideos='视频')[kind]}，"
                                  "但接口没返回内容（可能已删除、设了仅自己可见，或要求登录查看）", url_token=token)
                    if contents and not st.get("nickname"):
                        st["nickname"] = contents[0].author_name or token
                    label = f"主页:{st.get('nickname') or token}"[:128]
                    raw_map = {str(d.get("id")): d for d in (res.get("data") or [])}
                    fresh = [c for c in contents if f"{c.content_type}:{c.content_id}" not in done_set][: max_items - st["count"]]
                    saved = await save_contents(fresh, label, raw_map, params.get("fetch_detail", True))
                    st["count"] += len(saved)
                    st["offset"] += 20
                    reached_old = False
                    if only_new:
                        new_keys = set(ctx.last_new)
                        old = [f"{c.content_type}:{c.content_id}" for c in saved
                               if f"{c.content_type}:{c.content_id}" not in new_keys]
                        for k in old:
                            comments_done.add(k)
                            pending.pop(k, None)
                        reached_old = bool(old)
                    end = not contents or (res.get("paging") or {}).get("is_end", True) or reached_old
                    if end:                                       # 这类采完了，换下一类
                        st["kind_idx"] += 1
                        st["offset"] = 0
                    save_cp()
                    ctx.log(f"  {dict(answers='回答', articles='文章', zvideos='视频')[kind]}：保存 {len(saved)} 条，这个用户累计 "
                            f"{st['count']}/{max_items}" + ("（翻到以前采过的了）" if reached_old else ""))
                    for c in saved:
                        await do_comments(c)
                st["finished"] = True
                save_cp()
        else:
            for text in content_inputs:
                kind, cid = parse_content(text)
                if kind in ("zvideo", "question"):
                    ctx.alert("fetch_error", f"{'知乎视频' if kind == 'zvideo' else '只有问题的'}链接暂不支持：{text}"
                              + ("（请贴具体回答的链接）" if kind == "question" else ""), url=text)
                    continue
                if not kind:
                    ctx.alert("fetch_error", f"认不出内容链接：{text}", url=text)
                    continue
                key = f"{kind}:{cid}"
                if key in done_set:
                    if key in pending:
                        await do_comments(ZhihuContent(**pending[key]))
                    continue
                try:
                    c = await call_with_verify(lambda: client.get_answer(cid) if kind == "answer" else client.get_article(cid),
                                               "打开内容", text if text.startswith("http") else ZHIHU_URL)
                except ForbiddenError as e:
                    ctx.fail("sign_invalid", f"详情接口返回 403（签名失效或被风控）：{e}")
                except DataFetchError as e:
                    ctx.alert("fetch_error", f"{key} 获取失败：{str(e)[:200]}", content=key, reason=str(e)[:500])
                    continue
                if c is None or not c.content_id:
                    ctx.alert("not_found", f"{key} 不存在或已删除", content=key)
                    continue
                for s_ in await save_contents([c], "指定内容", {}, False):
                    ctx.log(f"《{(s_.title or cid)[:30]}》已保存")
                    await do_comments(s_)
        if gate.waiting and max_comments > 0:                      # 按排名：列表翻完了，挑出互动最高的再抓评论
            from collections import Counter
            ctx.log(gate.pick({k: (v.get("comment_count"), v.get("voteup_count"), srcs.get(k)) for k, v in pending.items()},
                              Counter(srcs.get(k) for k in done)))
            for d in list(pending.values()):
                await do_comments(ZhihuContent(**d))
        collected = len(done)

        saved_note = "；".join(x for x in (gate.summary(), recent.summary()) if x)
        ctx.log(f"完成：内容 {collected} 条，评论 {comment_total} 条；{throttle.summary()}" + (f"；省下的请求：{saved_note}" if saved_note else ""))
