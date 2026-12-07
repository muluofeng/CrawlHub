"""采集结果入库与变化识别：新增 / 修改 / 没变化 / 疑似删除 / 删除 / 恢复。

- 新增：唯一键（平台 + 类型 + item_key）以前没有；或范围已有基准、这条第一次进入这个范围。
- 修改：按字段合并后，非易变字段有变化。新值为空（这次没取到）时保留旧值，不算修改。
- 删除：只在「全量模式 + 运行成功 + 插件上报完整采完」时判断：
  范围里以前有、这一轮没出现 → 疑似删除；连续 MISS_TO_DELETE 轮没出现 → 删除。软删除，记录不真删。
- 恢复：被判删除后又采到。
"""
import hashlib
import json
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.db import utcnow
from server import stores
from server.models import ResultChange, ResultItem, ResultScope, Run, ScopeMember, Task

MISS_TO_DELETE = 2                       # 连续几轮完整采集没出现才确认删除
SEEN = ("added", "updated", "unchanged", "restored")    # 本轮采到了
DIFF_CLIP = 2000                          # 变更明细里每个值最多保留的字数


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


def fingerprint(data: dict, volatile: set) -> str:
    stable = {k: v for k, v in (data or {}).items() if k not in volatile}
    return hashlib.sha1(json.dumps(stable, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _clip(v: Any) -> Any:
    if isinstance(v, str) and len(v) > DIFF_CLIP:
        return v[:DIFF_CLIP] + f"…（共 {len(v)} 字）"
    return v


def merge(old: dict, new: dict, volatile: set) -> tuple[dict, dict]:
    """按字段合并。返回 (合并后的数据, 有意义的变化 {字段: [旧, 新]})。"""
    merged = dict(old or {})
    diff = {}
    for k, v in (new or {}).items():
        if _empty(v) and not _empty(merged.get(k)):
            continue                          # 这次没取到：保留旧值
        if merged.get(k) != v:
            if k not in volatile:
                diff[k] = [_clip(merged.get(k)), _clip(v)]
            merged[k] = v
    return merged, diff


def scope_key(run: Run, item: dict) -> tuple[str, dict]:
    source = ((run.params or {}).get("_recipe") or {}).get("name") or run.plugin
    attrs = dict(platform=item["platform"], source=str(source)[:64], item_type=item["item_type"],
                 keyword=item.get("keyword") or None,
                 node_id=run.node_id if run.slot == "desktop" else None)   # 桌面应用：每台电脑的数据各自成范围
    parts = [attrs["platform"], attrs["source"], attrs["item_type"], attrs["keyword"] or ""]
    if attrs["node_id"]:
        parts.append(f"node{attrs['node_id']}")
    key = "|".join(parts)
    if len(key) > 191:
        key = key[:150] + "|" + hashlib.sha1(key.encode()).hexdigest()
    return key, attrs


def _get_scope(db: Session, run: Run, item: dict, cache: dict) -> ResultScope:
    key, attrs = scope_key(run, item)
    if key in cache:
        return cache[key]
    sc = db.scalar(select(ResultScope).where(ResultScope.scope_key == key))
    if sc is None:
        try:
            with db.begin_nested():
                sc = ResultScope(scope_key=key, **attrs)
                db.add(sc)
        except IntegrityError:
            sc = db.scalar(select(ResultScope).where(ResultScope.scope_key == key))
    cache[key] = sc
    return sc


def _record(db: Session, run_id: int, scope_id: Optional[int], item_id: int, change: str, diff: Optional[dict] = None):
    """本轮采到的记录每条结果只留一行（重复上传幂等）；后来的修改合并进去。"""
    if change in SEEN:
        row = db.scalar(select(ResultChange).where(ResultChange.run_id == run_id, ResultChange.item_id == item_id,
                                                   ResultChange.change.in_(SEEN)))
        if row is not None:
            if diff:
                row.diff = {**(row.diff or {}), **diff}
                if row.change == "unchanged":
                    row.change = "updated"
            return
    db.add(ResultChange(run_id=run_id, scope_id=scope_id, item_id=item_id, change=change, diff=diff))


def save_items(db: Session, run: Run, attempt_id: int, items: list[dict], new_keys: Optional[list] = None) -> int:
    """入库。new_keys 传一个列表进来时，把「这一轮之前没采到过」的 item_key 追加进去（插件判断「只采新发布的」用）。"""
    now = utcnow()
    cache: dict = {}
    n = 0
    for it in items:
        key = dict(platform=str(it["platform"])[:32], item_type=str(it["item_type"])[:32],
                   item_key=str(it["item_key"])[:191])
        volatile = set(it.get("volatile") or [])
        data = it.get("data") or {}
        scope = _get_scope(db, run, {**it, **key}, cache)
        existing = db.scalar(select(ResultItem).filter_by(**key))
        change, diff = "unchanged", None
        if existing is None:
            try:
                with db.begin_nested():
                    existing = ResultItem(**key, data=data, raw=it.get("raw"), keyword=it.get("keyword") or None,
                                          first_run_id=run.id, last_run_id=run.id, last_attempt_id=attempt_id,
                                          first_seen=now, last_seen=now, status="active", changed_at=now,
                                          content_hash=fingerprint(data, volatile))
                    db.add(existing)
                change = "added"
            except IntegrityError:
                existing = db.scalar(select(ResultItem).filter_by(**key))
        if change != "added":
            merged, diff = merge(existing.data, data, volatile)
            existing.data = merged
            if it.get("raw") is not None:
                existing.raw = it["raw"]
            if it.get("keyword"):
                existing.keyword = it["keyword"]
            existing.last_run_id, existing.last_attempt_id, existing.last_seen = run.id, attempt_id, now
            existing.content_hash = fingerprint(merged, volatile)
            if diff:
                existing.changed_at = now
                change = "updated"
            diff = diff or None

        m = db.scalar(select(ScopeMember).where(ScopeMember.scope_id == scope.id, ScopeMember.item_id == existing.id))
        if m is None:
            db.add(ScopeMember(scope_id=scope.id, item_id=existing.id, first_run_id=run.id, last_run_id=run.id))
            if change == "unchanged" and scope.baseline_run_id:
                change = "added"                  # 已有基准的范围里第一次出现：对这个范围是新增
        else:
            if m.state == "deleted":
                change = "restored"
            m.state, m.miss_count, m.last_run_id = "active", 0, run.id
        existing.status = "active"
        if new_keys is not None and existing.first_run_id == run.id:
            new_keys.append(key["item_key"])
        _record(db, run.id, scope.id, existing.id, change, diff)
        db.flush()
        stores.sync(db, existing)          # 媒体平台：同步写平台专用表（如 zhihu_content / zhihu_comment）
        n += 1
    db.commit()
    return n


def _sync_item_status(db: Session, item_id: int):
    states = set(db.scalars(select(ScopeMember.state).where(ScopeMember.item_id == item_id)))
    item = db.get(ResultItem, item_id)
    if item is not None:
        item.status = "active" if "active" in states else ("missing" if "missing" in states else "deleted")
        stores.set_status(db, item)


def finalize_run(db: Session, run: Run):
    """运行成功结束后调用：判断删除、更新范围基准、写统计。不负责 commit。"""
    task = db.get(Task, run.task_id)
    mode = (task.collect_mode if task else None) or "full"
    scope_ids = list(db.scalars(select(ScopeMember.scope_id).where(ScopeMember.last_run_id == run.id).distinct()))
    judge = bool(run.complete) and mode == "full"
    now = utcnow()
    for sid in scope_ids:
        sc = db.get(ResultScope, sid)
        if judge:
            gone = db.scalars(select(ScopeMember).where(ScopeMember.scope_id == sid, ScopeMember.state != "deleted",
                                                        ScopeMember.last_run_id != run.id)).all()
            for m in gone:
                m.miss_count += 1
                m.state = "deleted" if m.miss_count >= MISS_TO_DELETE else "missing"
                db.add(ResultChange(run_id=run.id, scope_id=sid, item_id=m.item_id,
                                    change="removed" if m.state == "deleted" else "missing",
                                    diff={"miss_count": m.miss_count}))
                db.flush()
                _sync_item_status(db, m.item_id)
            sc.baseline_run_id, sc.last_complete_at = run.id, now
        sc.last_run_id = run.id
        db.flush()
        sc.item_count = db.scalar(select(func.count(ScopeMember.id)).where(
            ScopeMember.scope_id == sid, ScopeMember.state != "deleted")) or 0
    db.flush()
    run.stats = {**run_stats(db, run.id), "judged_delete": judge, "mode": mode, "scopes": len(scope_ids)}


def run_stats(db: Session, run_id: int) -> dict:
    rows = db.execute(select(ResultChange.change, func.count()).where(ResultChange.run_id == run_id)
                      .group_by(ResultChange.change)).all()
    out = {c: 0 for c in ("added", "updated", "unchanged", "restored", "missing", "removed")}
    out.update({c: n for c, n in rows})
    return out


def seen_count(db: Session, run_id: int) -> int:
    return db.scalar(select(func.count(ResultChange.id)).where(ResultChange.run_id == run_id,
                                                               ResultChange.change.in_(SEEN))) or 0
