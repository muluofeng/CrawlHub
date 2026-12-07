"""跨任务的「最近采过」：同一条内容几天内被多个任务搜到时，只请求一次详情和评论（见 agent/sdk/gate.py RecentSkip）。"""
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.db import utcnow
from server.models import ContentFetch

KEEP_DAYS = 60          # 超过这么久的标记没用了（「最近采过的跳过」最多选 30 天），定时清掉


def recent(db: Session, platform: str, keys: list, days: int) -> dict:
    if days <= 0 or not keys:
        return {}
    since = utcnow() - timedelta(days=days)
    rows = db.scalars(select(ContentFetch).where(ContentFetch.platform == platform[:32],
                                                 ContentFetch.item_key.in_([k[:191] for k in keys])))
    out = {}
    for r in rows:
        saved = bool(r.saved_at and r.saved_at >= since)
        comments = bool(r.comments_at and r.comments_at >= since)
        if saved or comments:
            out[r.item_key] = {"saved": saved, "comments": comments}
    return out


def mark(db: Session, platform: str, keys: list, saved: bool = False, comments: bool = False):
    if not (saved or comments):
        return
    now = utcnow()
    platform = platform[:32]
    keys = list(dict.fromkeys(k[:191] for k in keys if k))
    have = {r.item_key: r for r in db.scalars(select(ContentFetch).where(ContentFetch.platform == platform,
                                                                          ContentFetch.item_key.in_(keys)))}
    for k in keys:
        r = have.get(k)
        if r is None:
            try:
                with db.begin_nested():
                    r = ContentFetch(platform=platform, item_key=k)
                    db.add(r)
            except IntegrityError:                     # 别的任务同时插了同一条
                r = db.scalar(select(ContentFetch).where(ContentFetch.platform == platform, ContentFetch.item_key == k))
                if r is None:
                    continue
        if saved:
            r.saved_at = now
        if comments:
            r.comments_at = now


def cleanup(db: Session) -> int:
    cut = utcnow() - timedelta(days=KEEP_DAYS)
    n = db.execute(delete(ContentFetch).where(
        (ContentFetch.saved_at.is_(None) | (ContentFetch.saved_at < cut)) &
        (ContentFetch.comments_at.is_(None) | (ContentFetch.comments_at < cut)))).rowcount
    db.commit()
    return n or 0
