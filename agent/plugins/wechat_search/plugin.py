"""微信公众号采集插件：指定公众号的文章列表 / 指定文章，带正文。

做法和其他平台一样：浏览器负责扫码登录公众平台后台（mp.weixin.qq.com）、维护 cookie，
文章列表通过 httpx 调后台「插入超链接」用的接口获取，正文直接请求文章页。没有签名，不需要微信客户端。
不采阅读数、点赞、在看、评论（这些只有微信客户端能拿到）。
仅供个人学习研究使用，请控制频率。结果写入通用表后同步到 wechat_article。
"""

from agent.sdk.gate import RECENT_PARAMS
from agent.sdk.params import with_groups

PAGE_DAILY_LIMIT = 3000        # 文章页每天最多请求多少次（和后台接口的额度分开算）

META = {
    "name": "wechat_search",
    "title": "微信公众号采集（公众号文章 / 指定文章）",
    "version": "1.0.2",
    "noun": "文章",
    "mode_defaults": {"creator": {"skip_recent_days": "30"}},     # 文章发出后正文很少改，采过的 30 天内不再打开
    "capabilities": ["browser"],
    "slot": "browser",
    "exclusive": "wechat",
    "default_daily_limit": 200,    # 后台接口每个号每天能调的次数有限，先保守设 200（在「账号」页按账号改）
    "account_platform": "wechat",
    "category": "external",
    "params": {
        "mode": {"label": "采集方式", "default": "creator", "desc": "采某几个公众号发过的文章，或者直接采指定的文章",
                 "options": [{"value": "creator", "label": "公众号文章"}, {"value": "detail", "label": "指定文章"}]},
        "creator_urls": {"label": "公众号", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["creator"]},
                         "desc": "每行一个：公众号名称（要和公众号的名称完全一样）、微信号，或者这个公众号的任意一篇文章链接"},
        "article_urls": {"label": "文章链接", "default": "", "required": True, "widget": "textarea", "when": {"mode": ["detail"]},
                         "desc": "每行一个：mp.weixin.qq.com/s/… 或 mp.weixin.qq.com/s?__biz=… 链接"},
        "max_items": {"label": "最多文章数", "default": 20, "when": {"mode": ["creator"]},
                      "desc": "每个公众号最多采多少篇（上限 1000，从最新发布的往前）。每翻一页（5 次群发）用掉 1 次后台接口额度"},
        "only_new": {"label": "只采新发布的", "default": True, "when": {"mode": ["creator"]},
                     "desc": "翻到以前采过的文章就停，适合定时盯公众号：每次只采上次之后新发的，一个公众号一般只用 1 次额度"},
        "fetch_content": {"label": "抓正文", "default": True, "group": "detail", "when": {"mode": ["creator"]},
                          "desc": "逐篇打开文章页取正文和正文里的图片；关掉就只存标题、摘要、封面、链接、发布时间"},
        **RECENT_PARAMS,
        "guest_mode": {"label": "不登录公众平台", "default": False, "when": {"mode": ["detail"]},
                       "desc": "指定文章只请求文章页，本来就用不到后台登录态；打开后不占用任何账号，节点上没有登录过的公众号也能跑"},
        "download_media": {"label": "下载封面和正文图片", "default": False,
                           "desc": "存到控制中心（目录在「系统设置」里配），结果页优先显示本地副本。微信的图片有防盗链，不下载的话在结果页可能显示不出来"},
        "interval": {"label": "请求间隔", "default": [3, 6], "desc": "两次请求之间随机等几秒，下限不低于 1.5 秒"},
        "rest_every": {"label": "每请求多少次歇一会", "default": [15, 25], "desc": "连续请求这么多次（随机）后长歇一次"},
        "rest_seconds": {"label": "长歇秒数", "default": [20, 60], "desc": "每次长歇随机多少秒"},
    },
    "fields": {
        "article": "article_id、biz、mid、idx、article_type（article / image / video / audio / text）、title、digest、content、"
                   "author、account_name、cover_url、image_list、article_url、create_time",
    },
}
with_groups(META)      # 任务表单按组显示参数（见 agent/sdk/params.py）


async def run(ctx, params):
    import asyncio

    from agent.sdk.account import not_logged_in, report
    from agent.sdk.browser import import_cookies, open_page, persistent_context
    from agent.sdk.gate import RecentSkip

    from .client import DataFetchError, ForbiddenError, FreqLimitError, LoginExpired, WechatClient, pick_account
    from .helper import (MP_URL, article_row, is_biz, is_url, media_folder, merge_page, norm_url, parse_article, parse_article_url,
                         parse_publish_page, row_from_page, split_inputs, split_lines)
    from .login import account_name, browser_article, login_by_qrcode, read_token

    action = params.get("_action")            # check / login / cookie：账号页发起的检查、扫码登录、导入 Cookie，不采集
    mode = params.get("mode") or "creator"
    if mode not in ("creator", "detail"):
        ctx.fail("error", f"采集方式 {mode} 不支持")
    creator_inputs = split_lines(params.get("creator_urls"))        # 公众号名称里可能有空格，只按换行和逗号分
    article_inputs = split_inputs(params.get("article_urls"))
    if not action:
        if mode == "creator" and not creator_inputs:
            ctx.fail("error", "缺少参数：公众号")
        if mode == "detail" and not article_inputs:
            ctx.fail("error", "缺少参数：文章链接")
    max_items = max(1, min(int(params.get("max_items", 20)), 1000))
    only_new = params.get("only_new", True) in (True, "true", 1)
    fetch_content = params.get("fetch_content", True) in (True, "true", 1) or mode == "detail"
    download = params.get("download_media") not in (None, False, "", "none", "false")
    recent = RecentSkip(ctx, "wechat", params, mode)
    cp_key = f"{mode}:" + "|".join(creator_inputs if mode == "creator" else article_inputs)
    ctx.mark_complete(False, {"creator": "公众号文章按篇数上限采，不是完整列表", "detail": "只采指定的文章"}[mode])
    guest = mode == "detail" and params.get("guest_mode") in (True, "true", 1) and not action
    need_login = bool(action) or mode == "creator"              # 指定文章只请求文章页，用不到后台登录态
    profile = "wechat_guest" if guest else (params.get("_profile") or "wechat")
    pace = dict(interval=params.get("interval") or [3, 6], rest_every=params.get("rest_every") or [15, 25],
                rest_seconds=params.get("rest_seconds") or [20, 60])
    throttle = ctx.throttle(profile, daily_limit=int(params.get("_daily_limit") or META["default_daily_limit"]), **pace)
    page_throttle = ctx.throttle(f"{profile}_page", daily_limit=PAGE_DAILY_LIMIT, **pace)
    if need_login:
        ctx.log(f"节流：间隔 {throttle.interval[0]:g}～{throttle.interval[1]:g} 秒，后台接口今天已请求 "
                f"{throttle.today_count()}/{throttle.daily_limit} 次")
    if recent.describe():
        ctx.log(recent.describe())

    async with persistent_context(ctx, profile) as bctx:
        page = bctx.pages[0] if bctx.pages else await bctx.new_page()
        await open_page(ctx, page, MP_URL + "/")
        if action == "cookie":                     # 账号页「导入 Cookie」：写进浏览器目录后刷新，再按检查流程确认
            await import_cookies(ctx, bctx, params.get("_cookie") or "", "mp.weixin.qq.com")
            await open_page(ctx, page, MP_URL + "/")
        ua = await page.evaluate("() => navigator.userAgent")
        client = WechatClient({"User-Agent": ua, "Accept": "application/json, text/javascript, */*; q=0.01",
                               "X-Requested-With": "XMLHttpRequest"}, page, throttle=throttle, page_throttle=page_throttle)
        if need_login:
            client.token = await read_token(page)
            if not client.token:
                if not_logged_in(ctx, "wechat", params, throttle, "公众平台"):
                    return
                await login_by_qrcode(ctx, bctx, page, client)
            await client.update_cookies(bctx)
            name = await account_name(page)
            report(ctx, "wechat", True, name, MP_URL, throttle=throttle)
            ctx.log(f"登录态有效：{name or '（未取到公众号名称）'}")
            if action in ("check", "login", "cookie"):
                return
        else:
            ctx.log("指定文章：只请求文章页，不用公众平台的登录态，不占后台接口额度")

        # ---------------- 断点续爬：额度用完换号、停止后继续、崩溃重试时，控制中心把上次的进度传回来 ----------------
        cp = ctx.checkpoint if ctx.checkpoint.get("keyword") == cp_key else {}
        done: list = list(cp.get("done") or [])                   # 已存的文章
        done_set = set(done)
        creators: dict = dict(cp.get("creators") or {})           # 公众号：{输入: {fakeid, nickname, begin, count, finished}}
        state = {"browser": False, "no_content": 0}               # browser：httpx 被要求验证后，这次运行改用浏览器打开文章页
        if cp:
            ctx.log(f"从断点继续：已存文章 {len(done)} 篇")

        def save_cp():
            ctx.save_checkpoint({"keyword": cp_key, "done": done, "creators": creators})

        async def backend(call, what: str):
            """调后台接口；频率限制、登录失效、被拦截在这里统一处理（保存进度后失败），其余错误交给调用处。"""
            try:
                return await call()
            except FreqLimitError as e:
                save_cp()
                # 【平台限频】：控制中心据此让这个号冷却 24 小时起（不是 0 点就重试），见 server/services/accounts.py
                ctx.fail("daily_limit", f"【平台限频】公众平台提示操作太频繁（{what}，{e}）：微信暂时限制了这个号调后台接口，"
                                        "进度已保存。这个限制不按 0 点解除，控制中心会让这个号先歇 24 小时再自动从断点继续；"
                                        "新注册的号更容易触发，建议先在电脑上登录公众号后台正常用几天，或者再加一个号")
            except LoginExpired as e:
                save_cp()
                report(ctx, "wechat", False, message="公众平台登录已失效", throttle=throttle)
                ctx.fail("need_login", f"公众平台登录已失效（{what}，{e}），请到「账号」页重新扫码登录")
            except ForbiddenError as e:
                save_cp()
                ctx.fail("sign_invalid", f"{what}被拦截：{e}")

        async def fetch_article(url: str) -> dict:
            """打开文章页并解析；返回 parse_article 的结果（state 不是 ok 时没有正文）。"""
            try:
                if not state["browser"]:
                    text, final = await client.article_html(url)
                    art = parse_article(text, final)
                    if art["state"] != "verify":
                        return art
                    state["browser"] = True
                    ctx.log("文章页要求验证，这次运行后面的文章改用浏览器打开", "WARN")
                else:
                    await page_throttle.wait()
                return parse_article(await browser_article(ctx, page, url), page.url)
            except (ForbiddenError, DataFetchError) as e:
                return {"state": "error", "reason": str(e)[:150]}

        async def fetch_media(d: dict):
            if not download:
                return
            imgs = [u for u in (d.get("image_list") or "").split(",") if u]
            files = [("cover", d.get("cover_url"))] + [(f"img_{i + 1:02d}", u) for i, u in enumerate(imgs)]
            local = await asyncio.to_thread(ctx.save_media, "wechat", media_folder(d), files, MP_URL + "/", ua)
            d["cover_local"] = local.get("cover", "")
            d["images_local"] = ",".join(local[k] for k, _ in files if k.startswith("img_") and k in local)

        async def save_articles(rows: list, label: str) -> list:
            """rows：列表信息（指定文章时已经带正文）。按需补正文、下载图片后入库，返回存下的行。"""
            items, fresh_keys = [], []
            rec = recent.check([r["article_id"] for r in rows])
            for d in rows:
                aid = d["article_id"]
                if not aid or aid in done_set:
                    continue
                if (rec.get(aid) or {}).get("saved"):          # 最近采过：只记进结果，不再打开文章页、不下载
                    recent.saved_hits += 1
                elif "content" in d:                           # 指定文章：正文已经有了
                    await fetch_media(d)
                    fresh_keys.append(aid)
                elif fetch_content:
                    art = await fetch_article(d["article_url"])
                    if art["state"] == "ok":
                        d = merge_page(d, art)
                        await fetch_media(d)
                        fresh_keys.append(aid)
                    else:
                        state["no_content"] += 1
                        ctx.alert("not_found" if art["state"] == "gone" else "fetch_error",
                                  f"  「{d['title'][:30]}」正文没取到，先存列表信息：{art.get('reason') or art['state']}",
                                  article_id=aid, url=d["article_url"])
                done_set.add(aid)
                done.append(aid)
                items.append({"platform": "wechat", "item_type": "article", "item_key": aid, "keyword": label, "data": d})
            if items:
                ctx.save_items(items)
                recent.mark(fresh_keys, saved=True)
            save_cp()
            return [it["data"] for it in items]

        async def resolve(text: str, st: dict) -> bool:
            """公众号名称 / 微信号 / 文章链接 / biz → fakeid（= biz）和名称；认不出返回 False。"""
            if st.get("fakeid"):
                return True
            if is_url(text):
                url = norm_url(text)
                art = await fetch_article(url)
                st["fakeid"] = art.get("biz") or parse_article_url(url)["biz"]
                st["nickname"] = art.get("account_name") or ""
                if not st["fakeid"]:
                    ctx.alert("fetch_error", f"从文章链接里没认出公众号（{art.get('reason') or '没有 __biz'}）：{text}", url=text)
                    return False
            elif is_biz(text):
                st["fakeid"] = text.strip()
            else:
                try:
                    res = await backend(lambda: client.search_biz(text), f"搜索公众号「{text}」")
                except DataFetchError as e:
                    ctx.alert("fetch_error", f"搜索公众号「{text}」失败：{str(e)[:150]}", name=text)
                    return False
                found = res.get("list") or []
                hit = pick_account(found, text)
                if not hit:
                    names = "、".join((x.get("nickname") or "") for x in found[:5])
                    ctx.alert("not_found", f"没有找到名称完全一样的公众号「{text}」" + (f"，搜到的是：{names}" if names else "")
                              + "。请填完整名称、微信号，或者贴一篇它的文章链接", name=text)
                    return False
                st["fakeid"], st["nickname"] = hit.get("fakeid") or "", hit.get("nickname") or text
            return bool(st["fakeid"])

        if mode == "creator":
            for text in creator_inputs:
                st = creators.setdefault(text, {"fakeid": "", "nickname": "", "begin": 0, "count": 0, "finished": False})
                if st.get("finished"):
                    continue
                if not await resolve(text, st):
                    continue
                save_cp()
                label = f"公众号:{st.get('nickname') or text}"[:128]
                ctx.log(f"公众号 {st.get('nickname') or text}：{'从头' if not st['begin'] else '从断点'}开始翻，最多采 {max_items} 篇"
                        + ("，只采新发布的" if only_new else ""))
                while st["count"] < max_items:
                    try:
                        res = await backend(lambda: client.list_articles(st["fakeid"], st["begin"]), f"{label} 的文章列表")
                    except DataFetchError as e:
                        ctx.alert("fetch_error", f"{label} 的文章列表获取失败：{str(e)[:150]}", name=text)
                        break
                    arts, publishes, total = parse_publish_page(res)
                    rows = [article_row(a, st["fakeid"], st.get("nickname") or "") for a in arts]
                    fresh = [r for r in rows if r["article_id"] and r["article_id"] not in done_set][: max_items - st["count"]]
                    saved = await save_articles(fresh, label)
                    st["count"] += len(saved)
                    st["begin"] += publishes
                    if not st.get("nickname"):                      # 用 biz 填的：名称从文章页里补
                        st["nickname"] = next((d.get("account_name") for d in saved if d.get("account_name")), "")
                    reached_old = only_new and any(d["article_id"] not in set(ctx.last_new) for d in saved)
                    save_cp()
                    ctx.log(f"  保存文章 {len(saved)} 篇，这个公众号累计 {st['count']}/{max_items}")
                    if reached_old:
                        ctx.log("  翻到以前采过的文章了，后面都是更早发的，这个公众号到此为止")
                        break
                    if not publishes or (total and st["begin"] >= total):
                        break
                st["finished"] = True
                save_cp()
        else:
            for text in article_inputs:
                if not is_url(text):
                    ctx.alert("fetch_error", f"认不出文章链接：{text}", url=text)
                    continue
                url = norm_url(text)
                art = await fetch_article(url)
                if art["state"] == "gone":
                    ctx.alert("not_found", f"文章打不开（{art['reason']}）：{text}", url=text)
                    continue
                row = row_from_page(art, url) if art["state"] == "ok" else {}
                if not row.get("article_id"):
                    ctx.alert("fetch_error", f"文章没取到（{art.get('reason') or '页面里没有文章信息'}）：{text}", url=text)
                    continue
                for d in await save_articles([row], "指定文章"):
                    ctx.log(f"文章「{(d.get('title') or d['article_id'])[:30]}」已保存")

        notes = [x for x in (recent.summary(), f"{state['no_content']} 篇正文没取到" if state["no_content"] else "") if x]
        ctx.log(f"完成：文章 {len(done)} 篇；后台接口{throttle.summary()}，文章页请求 {page_throttle.count} 次"
                + (f"；{'；'.join(notes)}" if notes else ""))
