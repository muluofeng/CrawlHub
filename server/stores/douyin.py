"""抖音专用存储：douyin_aweme（作品）+ douyin_aweme_comment（评论），表结构参考 MediaCrawler。"""
from server.models import DouyinAweme, DouyinAwemeComment
from server.stores import PlatformStore


class DouyinStore(PlatformStore):
    name = "douyin"
    title = "抖音"
    content_label = "作品"
    content_model = DouyinAweme
    comment_model = DouyinAwemeComment
    content_type = "aweme"
    content_key = "aweme_id"
    type_col = "aweme_type"
    heavy_fields = {"article"}            # 文章正文（几 KB 到几十 KB）：列表接口不带，详情里按需加载
    comment_time_col = "create_time"
    int_fields = {"create_time", "duration", "liked_count", "collected_count", "comment_count", "share_count",
                  "follower_count", "like_count", "sub_comment_count"}
    labels = {
        "aweme_id": "作品ID", "aweme_type": "类型", "title": "标题", "desc": "描述", "create_time": "发布时间",
        "aweme_url": "链接", "cover_url": "封面", "video_download_url": "视频地址", "note_download_url": "图片",
        "duration": "时长（毫秒）", "tags": "话题", "liked_count": "点赞数", "collected_count": "收藏数",
        "comment_count": "评论数", "share_count": "分享数", "ip_location": "IP属地", "sec_uid": "作者 sec_uid",
        "nickname": "作者", "avatar": "作者头像", "user_signature": "作者简介", "user_url": "作者主页",
        "follower_count": "作者粉丝数", "music_url": "背景音乐", "cover_local": "封面（本地）", "images_local": "图片（本地）",
        "video_local": "视频（本地）", "source_keyword": "关键词", "status": "状态", "first_run_id": "首次运行",
        "last_run_id": "最近运行", "add_ts": "入库时间", "last_modify_ts": "最后更新",
        "comment_id": "评论ID", "parent_comment_id": "回复的评论ID", "root_comment_id": "所属一级评论ID",
        "content": "评论内容", "like_count": "点赞数", "sub_comment_count": "回复数", "pictures": "评论图片", "article": "文章正文",
    }
    authors_sheet = ("user_url", [("nickname", "作者"), ("user_url", "作者主页"), ("user_signature", "作者简介"),
                                  ("follower_count", "作者粉丝数")])
    ui = {
        "content": {"id": "aweme_id", "type": "aweme_type", "title": "title", "desc": "desc", "text": "desc",
                    "url": "aweme_url", "time": "create_time", "author": "nickname", "author_url": "user_url",
                    "author_avatar": "avatar", "author_headline": "user_signature", "author_followers": "follower_count",
                    "cover": "cover_url", "video": "video_download_url", "images": "note_download_url", "tags": "tags",
                    "cover_local": "cover_local", "images_local": "images_local", "video_local": "video_local", "music": "music_url",
                    "ip": "ip_location", "duration": "duration"},
        "metrics": [{"field": "liked_count", "label": "点赞", "sort": "liked"},
                    {"field": "collected_count", "label": "收藏", "sort": "collected"},
                    {"field": "comment_count", "label": "评论", "sort": "comments", "comments": True},
                    {"field": "share_count", "label": "分享", "sort": "shared"}],
        "types": [{"value": "video", "label": "视频", "color": "magenta"}, {"value": "note", "label": "图文", "color": "orange"},
                  {"value": "article", "label": "文章", "color": "blue"}],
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
        "created": ("create_time", "最新发布"),
    }
