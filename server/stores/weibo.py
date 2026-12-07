"""微博专用存储：weibo_note（微博）+ weibo_note_comment（评论），表结构参考 MediaCrawler。"""
from server.models import WeiboNote, WeiboNoteComment
from server.stores import PlatformStore


class WeiboStore(PlatformStore):
    name = "weibo"
    title = "微博"
    content_label = "微博"
    content_model = WeiboNote
    comment_model = WeiboNoteComment
    content_type = "note"
    content_key = "note_id"
    type_col = "note_type"
    comment_time_col = "create_time"
    int_fields = {"create_time", "liked_count", "comment_count", "share_count", "follower_count", "like_count",
                  "sub_comment_count"}
    labels = {
        "note_id": "微博ID", "bid": "短ID", "note_type": "类型", "title": "摘要", "create_time": "发布时间",
        "note_url": "链接", "cover_url": "封面", "image_list": "图片", "video_url": "视频地址", "topics": "话题",
        "liked_count": "点赞数", "comment_count": "评论数", "share_count": "转发数", "ip_location": "IP属地",
        "source": "发布客户端",
        "user_id": "作者ID", "nickname": "作者", "avatar": "作者头像", "user_url": "作者主页", "follower_count": "作者粉丝数",
        "cover_local": "封面（本地）", "images_local": "图片（本地）", "video_local": "视频（本地）", "source_keyword": "关键词",
        "status": "状态", "first_run_id": "首次运行", "last_run_id": "最近运行", "add_ts": "入库时间", "last_modify_ts": "最后更新",
        "comment_id": "评论ID", "parent_comment_id": "回复的评论ID", "root_comment_id": "所属一级评论ID",
        "content": "正文 / 评论内容", "like_count": "点赞数", "sub_comment_count": "回复数", "pictures": "评论图片",
    }
    authors_sheet = ("user_url", [("nickname", "博主"), ("user_url", "主页"), ("follower_count", "粉丝数")])
    ui = {
        "content": {"id": "note_id", "type": "note_type", "title": "title", "desc": "content", "text": "content",
                    "url": "note_url", "time": "create_time", "author": "nickname", "author_url": "user_url",
                    "author_avatar": "avatar", "author_followers": "follower_count", "cover": "cover_url",
                    "video": "video_url", "images": "image_list", "tags": "topics", "ip": "ip_location",
                    "cover_local": "cover_local", "images_local": "images_local", "video_local": "video_local"},
        "metrics": [{"field": "liked_count", "label": "点赞", "sort": "liked"},
                    {"field": "comment_count", "label": "评论", "sort": "comments", "comments": True},
                    {"field": "share_count", "label": "转发", "sort": "shared"}],
        "types": [{"value": "text", "label": "文字", "color": "default"}, {"value": "image", "label": "图片", "color": "orange"},
                  {"value": "video", "label": "视频", "color": "magenta"}],
        "comment": {"id": "comment_id", "text": "content", "time": "create_time", "like": "like_count",
                    "replies": "sub_comment_count", "ip": "ip_location", "author": "nickname", "avatar": "avatar",
                    "author_url": "user_url", "pictures": "pictures"},
    }
    sorts = {
        "": ("last_modify_ts", "最近采集"),
        "liked": ("liked_count", "点赞最多"),
        "comments": ("comment_count", "评论最多"),
        "shared": ("share_count", "转发最多"),
        "created": ("create_time", "最新发布"),
    }
