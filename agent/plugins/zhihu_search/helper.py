# -*- coding: utf-8 -*-
# 本文件移植自 MediaCrawler（commit d172fc8）：
#   media_platform/zhihu/help.py、model/m_zhihu.py、constant/zhihu.py、media_platform/zhihu/field.py、
#   tools/user_hash.py、tools/crawler_util.py（extract_text_from_html / convert_cookies）
# Copyright (c) 2025 relakkes@gmail.com
# Repository: https://github.com/NanmiCoder/MediaCrawler
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1（见同目录 LICENSE_MediaCrawler.txt）
# 声明：仅供学习和研究使用，不得用于商业用途，不得大规模爬取或干扰平台运营，应合理控制请求频率。
#
# CrawlHub 改动：合并为单文件；sign() 改为按本文件目录加载 zhihu.js；去掉 creator 相关提取。
import hashlib
import re
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field

# ---------------- 常量（constant/zhihu.py） ----------------
ZHIHU_URL = "https://www.zhihu.com"
ZHIHU_ZHUANLAN_URL = "https://zhuanlan.zhihu.com"
ANSWER_NAME = "answer"
ARTICLE_NAME = "article"
VIDEO_NAME = "zvideo"


# ---------------- 搜索枚举（field.py） ----------------
class SearchTime(Enum):
    DEFAULT = ""
    ONE_DAY = "a_day"
    ONE_WEEK = "a_week"
    ONE_MONTH = "a_month"
    THREE_MONTH = "three_months"
    HALF_YEAR = "half_a_year"
    ONE_YEAR = "a_year"


class SearchType(Enum):
    DEFAULT = ""
    ANSWER = ANSWER_NAME
    ARTICLE = ARTICLE_NAME
    VIDEO = VIDEO_NAME


class SearchSort(Enum):
    DEFAULT = ""
    UPVOTED_COUNT = "upvoted_count"
    CREATE_TIME = "created_time"


# ---------------- 数据模型（model/m_zhihu.py） ----------------
class ZhihuContent(BaseModel):
    """知乎内容（回答、文章、视频）"""
    content_id: str = Field(default="", description="内容 ID")
    content_type: str = Field(default="", description="类型 article | answer | zvideo")
    content_text: str = Field(default="", description="正文纯文本，视频为空")
    content_url: str = Field(default="", description="内容链接")
    question_id: str = Field(default="", description="问题 ID（回答才有）")
    title: str = Field(default="", description="标题")
    desc: str = Field(default="", description="摘要")
    created_time: Optional[int] = Field(default=0, description="创建时间")
    updated_time: Optional[int] = Field(default=0, description="更新时间")
    voteup_count: Optional[int] = Field(default=0, description="赞同数")
    comment_count: Optional[int] = Field(default=0, description="评论数")
    favorites_count: Optional[int] = Field(default=None, description="收藏数（详情接口才有）")
    thanks_count: Optional[int] = Field(default=None, description="感谢数（回答）/ 喜欢数（文章），详情接口才有")
    visits_count: Optional[int] = Field(default=None, description="浏览数（回答所在问题，搜索接口给出）")
    source_keyword: str = Field(default="", description="来源关键词")
    creator_hash: str = Field(default="", description="作者匿名哈希")
    user_nickname: str = Field(default="", description="作者昵称（脱敏）")
    author_name: str = Field(default="", description="作者昵称（公开内容的作者，不脱敏）")
    author_url: str = Field(default="", description="作者主页")
    author_headline: str = Field(default="", description="作者一句话介绍")
    author_followers: Optional[int] = Field(default=None, description="作者粉丝数")
    author_avatar: str = Field(default="", description="作者头像")


class ZhihuComment(BaseModel):
    """知乎评论"""
    comment_id: str = Field(default="", description="评论 ID")
    parent_comment_id: Optional[str] = Field(default="", description="回复的评论 ID（回复子评论时指向那条子评论）")
    root_comment_id: Optional[str] = Field(default="", description="所属一级评论 ID（一级评论为空）")
    content: str = Field(default="", description="评论内容")
    publish_time: Optional[int] = Field(default=0, description="发布时间")
    sub_comment_count: Optional[int] = Field(default=0, description="子评论数")
    like_count: Optional[int] = Field(default=0, description="点赞数")
    dislike_count: Optional[int] = Field(default=0, description="点踩数")
    ip_location: str = Field(default="", description="IP 属地")
    content_id: str = Field(default="", description="所属内容 ID")
    content_type: str = Field(default="", description="所属内容类型")
    creator_hash: str = Field(default="", description="评论者匿名哈希")
    user_nickname: str = Field(default="", description="评论者昵称（脱敏）")
    user_name: str = Field(default="", description="评论者昵称")
    user_avatar: str = Field(default="", description="评论者头像")
    user_url: str = Field(default="", description="评论者主页")


class ZhihuCreator(BaseModel):
    creator_hash: str = ""
    user_nickname: str = ""


# ---------------- 工具（tools/*） ----------------
def anonymize_user_id(user_id) -> str:
    """原始用户 ID → sha256 截断 16 位，用于归属分组且不暴露真实身份。"""
    if user_id is None:
        return ""
    s = str(user_id).strip()
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] if s else ""


def mask_nickname(name) -> str:
    """昵称脱敏：首尾各留 1 字。"""
    if name is None:
        return ""
    s = str(name)
    if len(s) <= 1:
        return "*"
    if len(s) == 2:
        return s[0] + "*"
    return s[0] + "***" + s[-1]


def extract_text_from_html(html: Optional[str]) -> str:
    if not html:
        return ""
    clean_html = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL)
    return re.sub(r"<[^>]+>", "", clean_html).strip()


def convert_cookies(cookies: Optional[List[Dict]]) -> tuple[str, Dict]:
    if not cookies:
        return "", {}
    cookies_str = ";".join(f"{c.get('name')}={c.get('value')}" for c in cookies)
    return cookies_str, {c.get("name"): c.get("value") for c in cookies}


# ---------------- 签名（help.py: sign） ----------------
_ZHIHU_SIGN_JS = None


def sign(url: str, cookies: str) -> Dict:
    """知乎 x-zse-96 签名：执行 zhihu.js（需要本机安装 Node.js）。"""
    global _ZHIHU_SIGN_JS
    if _ZHIHU_SIGN_JS is None:
        import execjs

        js = Path(__file__).with_name("zhihu.js").read_text(encoding="utf-8-sig")
        _ZHIHU_SIGN_JS = execjs.compile(js)
    return _ZHIHU_SIGN_JS.call("get_sign", url, cookies)


# ---------------- 字段提取（help.py: ZhihuExtractor） ----------------
class ZhihuExtractor:
    def extract_contents_from_search(self, json_data: Dict) -> List[ZhihuContent]:
        if not json_data:
            return []
        search_result: List[Dict] = json_data.get("data", [])
        search_result = [s for s in search_result if s.get("type") in ["search_result", "zvideo"]]
        return self._extract_content_list([s.get("object") for s in search_result if s.get("object")])

    def _extract_content_list(self, content_list: List[Dict]) -> List[ZhihuContent]:
        res: List[ZhihuContent] = []
        for content in content_list or []:
            t = content.get("type")
            if t == ANSWER_NAME:
                res.append(self._extract_answer_content(content))
            elif t == ARTICLE_NAME:
                res.append(self._extract_article_content(content))
            elif t == VIDEO_NAME:
                res.append(self._extract_zvideo_content(content))
        return res

    def _extract_answer_content(self, answer: Dict) -> ZhihuContent:
        res = ZhihuContent()
        res.content_id = str(answer.get("id") or "")
        res.content_type = answer.get("type")
        res.content_text = extract_text_from_html(answer.get("content", ""))
        res.question_id = str(answer.get("question", {}).get("id") or "")
        res.content_url = f"{ZHIHU_URL}/question/{res.question_id}/answer/{res.content_id}"
        res.title = extract_text_from_html(answer.get("title", "") or (answer.get("question") or {}).get("title", ""))
        res.desc = extract_text_from_html(answer.get("description", "") or answer.get("excerpt", ""))
        res.created_time = answer.get("created_time")
        res.updated_time = answer.get("updated_time")
        res.voteup_count = answer.get("voteup_count", 0)
        res.comment_count = answer.get("comment_count", 0)
        res.visits_count = answer.get("visits_count")
        self._fill_content_author(res, answer.get("author"))
        return res

    def _extract_article_content(self, article: Dict) -> ZhihuContent:
        res = ZhihuContent()
        res.content_id = str(article.get("id") or "")
        res.content_type = article.get("type")
        res.content_text = extract_text_from_html(article.get("content"))
        res.content_url = f"{ZHIHU_ZHUANLAN_URL}/p/{res.content_id}"
        res.title = extract_text_from_html(article.get("title"))
        res.desc = extract_text_from_html(article.get("excerpt"))
        res.created_time = article.get("created_time", 0) or article.get("created", 0)
        res.updated_time = article.get("updated_time", 0) or article.get("updated", 0)
        res.voteup_count = article.get("voteup_count", 0)
        res.comment_count = article.get("comment_count", 0)
        self._fill_content_author(res, article.get("author"))
        return res

    def _extract_zvideo_content(self, zvideo: Dict) -> ZhihuContent:
        res = ZhihuContent()
        res.content_id = str(zvideo.get("id") or "")
        res.content_type = zvideo.get("type")
        if isinstance(zvideo.get("video"), dict):
            res.content_url = f"{ZHIHU_URL}/zvideo/{res.content_id}"
            res.created_time = zvideo.get("published_at")
            res.updated_time = zvideo.get("updated_at")
        else:
            res.content_url = zvideo.get("video_url") or f"{ZHIHU_URL}/zvideo/{res.content_id}"
            res.created_time = zvideo.get("created_at")
        res.title = extract_text_from_html(zvideo.get("title"))
        res.desc = extract_text_from_html(zvideo.get("description"))
        res.voteup_count = zvideo.get("voteup_count")
        res.comment_count = zvideo.get("comment_count")
        self._fill_content_author(res, zvideo.get("author"))
        return res

    @staticmethod
    def _author(author: Optional[Dict]) -> ZhihuCreator:
        res = ZhihuCreator()
        try:
            if not author:
                return res
            if not author.get("id"):
                author = author.get("member") or {}
            res.creator_hash = anonymize_user_id(author.get("id"))
            res.user_nickname = mask_nickname(author.get("name"))
        except Exception:  # noqa: BLE001  被封禁用户数据结构不同
            pass
        return res

    def _fill_content_author(self, target: "ZhihuContent", author: Optional[Dict]):
        """内容作者：公开发布内容的作者，保留真实昵称和主页（评论者仍然脱敏）。"""
        self._fill_author(target, author)
        a = author or {}
        if not a.get("id") and a.get("member"):
            a = a["member"]
        name = str(a.get("name") or "")
        if name and name != "匿名用户":
            target.author_name = name
            token = a.get("url_token")
            target.author_url = f"{ZHIHU_URL}/people/{token}" if token else ""
            target.author_headline = extract_text_from_html(a.get("headline") or "")
            target.author_followers = a.get("follower_count")
            target.author_avatar = a.get("avatar_url") or ""
        elif name:
            target.author_name = "匿名用户"

    @staticmethod
    def apply_detail(target: "ZhihuContent", detail: Dict):
        """详情接口补充的计数：收藏、感谢 / 喜欢；赞同和评论数也用更新的值。"""
        if not detail:
            return
        target.favorites_count = detail.get("favlists_count")
        target.thanks_count = detail.get("thanks_count", detail.get("liked_count"))
        for k in ("voteup_count", "comment_count"):
            if detail.get(k) is not None:
                setattr(target, k, detail[k])

    def _fill_author(self, target, author: Optional[Dict]):
        a = self._author(author)
        target.creator_hash, target.user_nickname = a.creator_hash, a.user_nickname

    def extract_comments(self, page_content: ZhihuContent, comments: List[Dict]) -> List[ZhihuComment]:
        return [self._extract_comment(page_content, c) for c in (comments or []) if c.get("type") == "comment"]

    def _extract_comment(self, page_content: ZhihuContent, comment: Dict) -> ZhihuComment:
        res = ZhihuComment()
        res.comment_id = str(comment.get("id", ""))
        pid = str(comment.get("reply_comment_id") or "")
        res.parent_comment_id = "" if pid == "0" else pid          # 一级评论接口给的是 0
        res.content = extract_text_from_html(comment.get("content"))
        res.publish_time = comment.get("created_time")
        res.sub_comment_count = comment.get("child_comment_count") or 0
        res.like_count = comment.get("like_count") or 0
        res.dislike_count = comment.get("dislike_count") or 0
        res.ip_location = self._extract_comment_ip_location(comment.get("comment_tag"))
        res.content_id = page_content.content_id
        res.content_type = page_content.content_type
        self._fill_author(res, comment.get("author"))
        self._fill_comment_user(res, comment.get("author"))
        return res

    @staticmethod
    def _fill_comment_user(target: "ZhihuComment", author: Optional[Dict]):
        """评论者的昵称、头像、主页（匿名用户只留「匿名用户」）。"""
        a = author or {}
        if not a.get("id") and a.get("member"):
            a = a["member"]
        name = str(a.get("name") or "")
        target.user_name = name
        if name and name != "匿名用户" and not a.get("is_anonymous"):
            target.user_avatar = a.get("avatar_url") or ""
            token = a.get("url_token")
            target.user_url = f"{ZHIHU_URL}/people/{token}" if token else ""

    @staticmethod
    def _extract_comment_ip_location(comment_tags: Optional[List[Dict]]) -> str:
        for ct in comment_tags or []:
            if ct.get("type") == "ip_info":
                return ct.get("text") or ""
        return ""

    @staticmethod
    def extract_offset(paging_info: Dict) -> str:
        next_url = paging_info.get("next")
        if not next_url:
            return ""
        return parse_qs(urlparse(next_url).query).get("offset", [""])[0]


# ---------------- 链接解析 ----------------
from agent.sdk.inputs import split_inputs, split_lines  # noqa: E402,F401


def parse_people(text: str) -> str:
    """用户主页（https://www.zhihu.com/people/<url_token>[/answers]）或 url_token → url_token；认不出返回空串。"""
    import re
    text = (text or "").strip()
    m = re.search(r"zhihu\.com/(?:people|org)/([^/?#]+)", text)
    if m:
        return m.group(1)
    if "/" not in text and "." not in text and not text.isdigit() and re.fullmatch(r"[\w\-]+", text):
        return text
    return ""


def parse_content(text: str) -> tuple[str, str]:
    """内容链接 → (类型, ID)：回答 /question/…/answer/<id>、文章 zhuanlan.zhihu.com/p/<id>、视频 /zvideo/<id>；
    只有问题链接时返回 ("question", 问题 ID)；认不出返回 ("", "")。"""
    import re
    text = (text or "").strip()
    for kind, pat in (("answer", r"/answer/(\d+)"), ("article", r"/p/(\d+)"), ("zvideo", r"/zvideo/(\d+)"),
                      ("question", r"/question/(\d+)")):
        m = re.search(pat, text)
        if m:
            return kind, m.group(1)
    return "", ""

