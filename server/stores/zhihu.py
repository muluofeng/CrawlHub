"""知乎专用存储：zhihu_content（回答 / 文章 / 视频）+ zhihu_comment（评论），表结构参考 MediaCrawler。"""
from server.models import ZhihuComment, ZhihuContent


def _base():
    from server.stores import PlatformStore
    return PlatformStore


class ZhihuStore(_base()):
    name = "zhihu"
    title = "知乎"
    content_label = "文章 / 回答"
    content_model = ZhihuContent
    comment_model = ZhihuComment
    int_fields = {"created_time", "updated_time", "voteup_count", "favorites_count", "thanks_count", "comment_count",
                  "visits_count", "author_followers", "publish_time", "like_count", "dislike_count", "sub_comment_count"}
    labels = {
        "content_id": "内容ID", "content_type": "类型", "title": "标题", "desc": "摘要", "content_text": "正文",
        "content_url": "链接", "question_id": "问题ID", "created_time": "发布时间", "updated_time": "编辑时间",
        "voteup_count": "赞同数", "favorites_count": "收藏数", "thanks_count": "感谢/喜欢数", "comment_count": "评论数",
        "visits_count": "浏览量", "author_name": "作者", "author_url": "作者主页", "author_headline": "作者简介",
        "author_followers": "作者粉丝数", "author_avatar": "作者头像", "source_keyword": "关键词", "status": "状态", "first_run_id": "首次运行",
        "last_run_id": "最近运行", "add_ts": "入库时间", "last_modify_ts": "最后更新",
        "comment_id": "评论ID", "parent_comment_id": "回复的评论ID", "root_comment_id": "所属一级评论ID",
        "content": "评论内容", "publish_time": "评论时间", "like_count": "点赞数", "dislike_count": "点踩数",
        "sub_comment_count": "回复数", "ip_location": "IP属地", "user_nickname": "评论者（脱敏）",
        "user_name": "评论者", "user_avatar": "评论者头像", "user_url": "评论者主页",
    }
    authors_sheet = ("author_url", [("author_name", "作者"), ("author_url", "作者主页"), ("author_headline", "作者简介"),
                                    ("author_followers", "作者粉丝数")])
    ui = {
        "content": {"id": "content_id", "type": "content_type", "title": "title", "desc": "desc", "text": "content_text",
                    "url": "content_url", "time": "created_time", "updated": "updated_time", "author": "author_name",
                    "author_url": "author_url", "author_avatar": "author_avatar", "author_headline": "author_headline",
                    "author_followers": "author_followers"},
        "metrics": [{"field": "voteup_count", "label": "赞同", "sort": "voteup"},
                    {"field": "favorites_count", "label": "收藏", "sort": "favorites"},
                    {"field": "thanks_count", "label": "感谢/喜欢"},
                    {"field": "comment_count", "label": "评论", "sort": "comments", "comments": True},
                    {"field": "visits_count", "label": "浏览"}],
        "types": [{"value": "answer", "label": "回答", "color": "blue"}, {"value": "article", "label": "文章", "color": "green"},
                  {"value": "zvideo", "label": "视频", "color": "purple"}],
        "comment": {"id": "comment_id", "text": "content", "time": "publish_time", "like": "like_count",
                    "replies": "sub_comment_count", "ip": "ip_location", "author": "user_name",
                    "author_fallback": "user_nickname", "avatar": "user_avatar", "author_url": "user_url"},
    }
    sorts = {
        "": ("last_modify_ts", "最近采集"),
        "voteup": ("voteup_count", "赞同最多"),
        "favorites": ("favorites_count", "收藏最多"),
        "comments": ("comment_count", "评论最多"),
        "created": ("created_time", "最新发布"),
    }
