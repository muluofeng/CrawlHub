"""小红书专用存储：xhs_note（笔记）+ xhs_note_comment（评论），表结构参考 MediaCrawler。"""
from server.models import XhsNote, XhsNoteComment
from server.stores import PlatformStore


class XhsStore(PlatformStore):
    name = "xhs"
    title = "小红书"
    content_label = "笔记"
    content_model = XhsNote
    comment_model = XhsNoteComment
    content_type = "note"
    content_key = "note_id"
    type_col = "type"
    comment_time_col = "create_time"
    int_fields = {"time", "last_update_time", "liked_count", "collected_count", "comment_count", "share_count",
                  "create_time", "like_count", "sub_comment_count"}
    labels = {
        "note_id": "笔记ID", "type": "类型", "title": "标题", "desc": "正文", "time": "发布时间",
        "last_update_time": "最后编辑", "note_url": "链接", "xsec_token": "xsec_token", "cover_url": "封面",
        "image_list": "图片", "video_url": "视频地址", "tag_list": "话题", "liked_count": "点赞数",
        "collected_count": "收藏数", "comment_count": "评论数", "share_count": "分享数", "ip_location": "IP属地",
        "user_id": "作者ID", "nickname": "作者", "avatar": "作者头像", "user_url": "作者主页",
        "cover_local": "封面（本地）", "images_local": "图片（本地）", "video_local": "视频（本地）", "source_keyword": "关键词", "status": "状态", "first_run_id": "首次运行", "last_run_id": "最近运行",
        "add_ts": "入库时间", "last_modify_ts": "最后更新",
        "comment_id": "评论ID", "parent_comment_id": "回复的评论ID", "root_comment_id": "所属一级评论ID",
        "content": "评论内容", "create_time": "评论时间", "like_count": "点赞数", "sub_comment_count": "回复数",
        "pictures": "评论图片",
    }
    authors_sheet = ("user_url", [("nickname", "作者"), ("user_url", "作者主页")])
    ui = {
        "content": {"id": "note_id", "type": "type", "title": "title", "desc": "desc", "text": "desc",
                    "url": "note_url", "time": "time", "updated": "last_update_time", "author": "nickname",
                    "author_url": "user_url", "author_avatar": "avatar", "cover": "cover_url",
                    "video": "video_url", "images": "image_list", "tags": "tag_list", "ip": "ip_location",
                    "cover_local": "cover_local", "images_local": "images_local", "video_local": "video_local"},
        "metrics": [{"field": "liked_count", "label": "点赞", "sort": "liked"},
                    {"field": "collected_count", "label": "收藏", "sort": "collected"},
                    {"field": "comment_count", "label": "评论", "sort": "comments", "comments": True},
                    {"field": "share_count", "label": "分享", "sort": "shared"}],
        "types": [{"value": "normal", "label": "图文", "color": "red"}, {"value": "video", "label": "视频", "color": "magenta"}],
        "comment": {"id": "comment_id", "text": "content", "time": "create_time", "like": "like_count",
                    "replies": "sub_comment_count", "ip": "ip_location", "author": "nickname", "avatar": "avatar",
                    "author_url": "user_url", "pictures": "pictures"},
    }
    sorts = {
        "": ("last_modify_ts", "最近采集"),
        "liked": ("liked_count", "点赞最多"),
        "collected": ("collected_count", "收藏最多"),
        "comments": ("comment_count", "评论最多"),
        "shared": ("share_count", "分享最多"),
        "created": ("time", "最新发布"),
    }
