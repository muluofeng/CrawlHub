"""B 站专用存储：bilibili_video（视频）+ bilibili_video_comment（评论），表结构参考 MediaCrawler。"""
from server.models import BiliVideo, BiliVideoComment
from server.stores import PlatformStore


class BiliStore(PlatformStore):
    name = "bili"
    title = "B站"
    content_label = "视频"
    content_model = BiliVideo
    comment_model = BiliVideoComment
    content_type = "video"
    content_key = "video_id"
    type_col = "video_type"
    comment_time_col = "create_time"
    int_fields = {"create_time", "duration", "play_count", "danmaku_count", "liked_count", "coin_count", "favorite_count",
                  "share_count", "comment_count", "follower_count", "like_count", "sub_comment_count"}
    labels = {
        "video_id": "视频ID（aid）", "bvid": "BV号", "video_type": "类型", "title": "标题", "desc": "简介", "create_time": "发布时间",
        "duration": "时长（秒）", "video_url": "链接", "cover_url": "封面", "tags": "标签", "tname": "分区",
        "play_count": "播放数", "danmaku_count": "弹幕数", "liked_count": "点赞数", "coin_count": "投币数",
        "favorite_count": "收藏数", "share_count": "分享数", "comment_count": "评论数",
        "user_id": "作者ID", "nickname": "作者", "avatar": "作者头像", "user_url": "作者主页", "follower_count": "作者粉丝数",
        "cover_local": "封面（本地）", "images_local": "图片（本地）", "video_local": "视频（本地）", "source_keyword": "关键词",
        "status": "状态", "first_run_id": "首次运行", "last_run_id": "最近运行", "add_ts": "入库时间", "last_modify_ts": "最后更新",
        "comment_id": "评论ID", "parent_comment_id": "回复的评论ID", "root_comment_id": "所属一级评论ID",
        "content": "评论内容", "like_count": "点赞数", "sub_comment_count": "回复数", "pictures": "评论图片",
        "ip_location": "IP属地",
    }
    authors_sheet = ("user_url", [("nickname", "UP 主"), ("user_url", "主页"), ("follower_count", "粉丝数")])
    ui = {
        "content": {"id": "video_id", "type": "video_type", "title": "title", "desc": "desc", "text": "desc",
                    "url": "video_url", "time": "create_time", "author": "nickname", "author_url": "user_url",
                    "author_avatar": "avatar", "author_followers": "follower_count", "cover": "cover_url", "tags": "tags",
                    "duration": "duration", "cover_local": "cover_local", "video_local": "video_local"},
        "metrics": [{"field": "play_count", "label": "播放", "sort": "played"},
                    {"field": "liked_count", "label": "点赞", "sort": "liked"},
                    {"field": "coin_count", "label": "投币", "sort": "coins"},
                    {"field": "favorite_count", "label": "收藏", "sort": "collected"},
                    {"field": "danmaku_count", "label": "弹幕", "sort": "danmaku"},
                    {"field": "comment_count", "label": "评论", "sort": "comments", "comments": True}],
        "types": [{"value": "video", "label": "视频", "color": "cyan"}],
        "comment": {"id": "comment_id", "text": "content", "time": "create_time", "like": "like_count",
                    "replies": "sub_comment_count", "ip": "ip_location", "author": "nickname", "avatar": "avatar",
                    "author_url": "user_url", "pictures": "pictures"},
    }
    sorts = {
        "": ("last_modify_ts", "最近采集"),
        "played": ("play_count", "播放最多"),
        "liked": ("liked_count", "点赞最多"),
        "coins": ("coin_count", "投币最多"),
        "collected": ("favorite_count", "收藏最多"),
        "danmaku": ("danmaku_count", "弹幕最多"),
        "comments": ("comment_count", "评论最多"),
        "created": ("create_time", "最新发布"),
    }
