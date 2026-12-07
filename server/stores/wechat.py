"""微信公众号专用存储：wechat_article（文章）+ wechat_article_comment（评论，第一版不采，先空着）。"""
from server.models import WechatArticle, WechatArticleComment
from server.stores import PlatformStore


class WechatStore(PlatformStore):
    name = "wechat"
    title = "微信公众号"
    content_label = "文章"
    content_model = WechatArticle
    comment_model = WechatArticleComment
    content_type = "article"
    content_key = "article_id"
    type_col = "article_type"
    comment_time_col = "create_time"
    int_fields = {"create_time", "idx", "like_count"}
    heavy_fields = {"content_html"}          # 列表接口不带（一篇几十 KB），详情里按需加载
    labels = {
        "article_id": "文章ID", "biz": "公众号biz", "mid": "群发ID", "idx": "第几篇", "article_type": "类型", "title": "标题",
        "digest": "摘要", "content": "正文", "content_html": "原文HTML", "author": "作者", "account_name": "公众号", "account_avatar": "公众号头像", "avatar_local": "公众号头像（本地）", "cover_url": "封面", "image_list": "图片",
        "article_url": "链接", "create_time": "发布时间", "cover_local": "封面（本地）", "images_local": "图片（本地）",
        "source_keyword": "来源", "status": "状态", "first_run_id": "首次运行", "last_run_id": "最近运行", "add_ts": "入库时间",
        "last_modify_ts": "最后更新", "comment_id": "评论ID", "root_comment_id": "所属一级评论ID", "like_count": "点赞数",
        "nickname": "评论者",
    }
    ui = {
        "content": {"id": "article_id", "type": "article_type", "title": "title", "desc": "digest", "text": "content",
                    "html": "content_html",
                    "url": "article_url", "time": "create_time", "author": "account_name", "cover": "cover_url",
                    "author_avatar": "account_avatar", "author_avatar_local": "avatar_local",
                    "images": "image_list", "cover_local": "cover_local", "images_local": "images_local"},
        "metrics": [],                # 阅读数、点赞、在看只有微信客户端能拿到，第一版不采
        "types": [{"value": "article", "label": "图文", "color": "default"}, {"value": "image", "label": "图片", "color": "orange"},
                  {"value": "video", "label": "视频", "color": "magenta"}, {"value": "audio", "label": "音频", "color": "blue"},
                  {"value": "text", "label": "文字", "color": "default"}],
        "comment": {"id": "comment_id", "text": "content", "time": "create_time", "like": "like_count", "author": "nickname"},
    }
    sorts = {
        "": ("last_modify_ts", "最近采集"),
        "created": ("create_time", "最新发布"),
    }
