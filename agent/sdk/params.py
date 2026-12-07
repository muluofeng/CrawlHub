"""插件参数分组：任务表单按组显示（采集什么 / 数量和筛选 / 详情和去重 / 评论 / 图片视频 / 账号和访问 / 请求节奏），设置更清楚。

用法：plugin.py 里定义完 META 后调用 with_groups(META)。常见参数按名字自动归组，
特殊参数可以在参数里自己写 "group": "<组 key>"；没归上的放进「其他」。
"""

PARAM_GROUPS = [
    {"key": "target", "title": "采集什么", "desc": "采集方式，以及要搜的关键词 / 要采的主页 / 要采的链接"},
    {"key": "scope", "title": "数量和筛选", "desc": "采多少、只采新的、排序、发布时间、内容类型"},
    {"key": "detail", "title": "详情和去重", "desc": "要不要逐条补详情，最近采过的要不要跳过"},
    {"key": "comment", "title": "评论", "desc": "哪些内容要抓评论、每个抓多少、要不要抓回复、保存哪些评论"},
    {"key": "media", "title": "图片 / 视频", "desc": "要不要下载封面、图片、视频到控制中心"},
    {"key": "access", "title": "账号和访问", "desc": "用哪些账号、要不要登录、显不显示浏览器窗口"},
    {"key": "pace", "title": "请求节奏", "desc": "请求间隔和歇一会的节奏，一般不用改；调快容易被风控", "collapsed": True},
    {"key": "other", "title": "其他", "desc": ""},
]

GROUP_OF = {
    # 采集什么
    "mode": "target", "keyword": "target", "creator_types": "target",
    # 数量和筛选
    "max_items": "scope", "only_new": "scope", "order": "scope", "sort": "scope", "time_range": "scope",
    "publish_time": "scope", "search_type": "scope", "note_type": "scope",
    # 详情和去重
    "fetch_detail": "detail", "fetch_long_text": "detail", "skip_recent_days": "detail",
    # 评论
    "max_comments": "comment", "comment_gate_mode": "comment", "comment_rank_top": "comment",
    "comment_min_comments": "comment", "comment_min_likes": "comment", "comment_gate_logic": "comment",
    "comment_keep_min_likes": "comment", "with_sub_comments": "comment", "max_sub_comments": "comment",
    # 图片 / 视频
    "download_media": "media", "download_video": "media",
    # 账号和访问
    "guest_mode": "access", "show_browser": "access",
    # 请求节奏
    "interval": "pace", "rest_every": "pace", "rest_seconds": "pace",
}


# 不同采集方式的推荐默认值：新建任务 / 切换采集方式时，前端把没手动改过的参数换成这一套。
# 关键词搜索：多采些候选，按排名只给互动高的抓评论，不抓回复（回复多是 @ 和表情，很费额度）。
# 账号主页：盯的号发的都相关，全部抓评论、多抓些，只采新发布的做增量。
# 指定作品：点名要的，评论抓最多。各插件可以在 META["mode_defaults"] 里补自己的（如排序、发布时间）。
MODE_DEFAULTS = {
    "search": {"max_items": 50, "skip_recent_days": "3", "max_comments": 30, "comment_gate_mode": "rank",
               "comment_rank_top": "30%", "with_sub_comments": False, "comment_keep_min_likes": 0},
    "creator": {"max_items": 30, "only_new": True, "skip_recent_days": "1", "max_comments": 50,
                "comment_gate_mode": "all", "with_sub_comments": True, "max_sub_comments": 5, "comment_keep_min_likes": 0},
    "detail": {"max_comments": 200, "with_sub_comments": True, "max_sub_comments": 20, "comment_keep_min_likes": 0},
}


def group_of(name: str) -> str:
    if name in GROUP_OF:
        return GROUP_OF[name]
    if name.endswith("_urls"):                       # creator_urls / video_urls / note_urls / aweme_urls / content_urls
        return "target"
    return "other"


def with_groups(meta: dict) -> dict:
    """给 META 里每个参数补上 group，并附上分组定义 META["groups"]（前端按这个顺序和标题显示）。"""
    for name, p in (meta.get("params") or {}).items():
        p.setdefault("group", group_of(name))
    meta.setdefault("groups", PARAM_GROUPS)
    params = meta.get("params") or {}
    if "max_sub_comments" in params and "with_sub_comments" in params:   # 回复数跟着「抓子评论」：关着时不显示
        params["max_sub_comments"].setdefault("when", {"with_sub_comments": ["true"]})
        params["max_sub_comments"]["desc"] = params["max_sub_comments"].get("desc", "").replace("开了抓子评论时，", "")
    if "mode" in params:                             # 有「采集方式」的插件：附上各方式的推荐默认值（只含这个插件有的参数）
        own = meta.get("mode_defaults") or {}
        meta["mode_defaults"] = {m: {k: v for k, v in {**MODE_DEFAULTS.get(m, {}), **own.get(m, {})}.items() if k in params}
                                 for m in set(MODE_DEFAULTS) | set(own)}
    return meta
