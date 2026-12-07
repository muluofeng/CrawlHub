"""媒体平台专用存储（参考 MediaCrawler 的 store/<平台>）：每个平台一张内容表 + 一张评论表。

分工：
- 通用表 result_item：所有结果都写，负责去重、新增 / 修改 / 删除识别、运行记录（后台记录）
- 平台表（如 zhihu_content / zhihu_comment）：媒体平台的结果入通用表后同步写一份，负责展示、查询、导出
- 没有登记平台存储的结果（AX 模板、echo 等）只用通用表

新增平台：在 server/models.py 建表，写一个 PlatformStore 子类，加进 STORES。插件不用改。
"""
import csv
import io
import time
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.models import ResultChange, ResultItem

SEEN = ("added", "updated", "unchanged", "restored")


def now_ms() -> int:
    return int(time.time() * 1000)


def _int(v) -> Optional[int]:
    try:
        return None if v is None or v == "" else int(float(v))
    except (TypeError, ValueError):
        return None


class PlatformStore:
    name = ""
    title = ""
    content_model = None          # 内容表
    comment_model = None          # 评论表
    content_type = "content"      # 通用表里内容的 item_type
    comment_type = "comment"
    content_key = "content_id"    # 两张表关联用的列
    comment_key = "comment_id"
    int_fields: set = set()
    sorts: dict = {}              # 排序键 → (列名, 中文)
    content_label = "内容"
    # 各平台列名不同（参考 MediaCrawler 的命名），查询时按这些属性取列
    type_col = "content_type"            # 内容类型列
    title_col = "title"                  # 搜标题用的列
    comment_time_col = "publish_time"    # 评论时间列
    comment_like_col = "like_count"
    comment_root_col = "root_comment_id"  # 所属一级评论，一级评论为空
    ui: dict = {}                        # 前端展示配置：字段映射、指标列、类型标签，见 meta()
    heavy_fields: set = set()            # 很大的列（如原文 HTML）：列表里不返回，只给 has_<列名>，详情用 content_field 取

    # ---------------- 写入 ----------------
    def _upsert(self, db: Session, model, key_col: str, key: str, item: ResultItem):
        row = db.scalar(select(model).where(getattr(model, key_col) == key))
        ts = now_ms()
        if row is None:
            row = model(**{key_col: key}, add_ts=ts, first_run_id=item.first_run_id)
            db.add(row)
        cols = {c.name for c in model.__table__.columns}
        for k, v in (item.data or {}).items():
            if k in ("parent_comment_id", "root_comment_id", self.comment_root_col) and str(v) == "0":
                v = None                                       # 知乎一级评论的回复对象是 0
            if k in cols and k not in ("id", key_col):
                setattr(row, k, _int(v) if k in self.int_fields else (None if v is None else (v if isinstance(v, (int, float)) else str(v))))
        row.source_keyword = item.keyword or getattr(row, "source_keyword", None)
        row.result_item_id, row.last_run_id, row.status, row.last_modify_ts = item.id, item.last_run_id, item.status or "active", ts
        return row

    def sync(self, db: Session, item: ResultItem):
        key_name = self.content_key if item.item_type == self.content_type else \
            self.comment_key if item.item_type == self.comment_type else None
        if key_name is None:
            return
        key = str((item.data or {}).get(key_name) or "")
        if not key:
            return
        model = self.content_model if item.item_type == self.content_type else self.comment_model
        self._upsert(db, model, key_name, key, item)

    def set_status(self, db: Session, item: ResultItem):
        for model in (self.content_model, self.comment_model):
            row = db.scalar(select(model).where(model.result_item_id == item.id))
            if row is not None:
                row.status = item.status or "active"

    def backfill(self, db: Session) -> int:
        """平台表为空、通用表里已有这个平台的数据时，一次性导入。"""
        if db.scalar(select(func.count()).select_from(self.content_model)) or \
                db.scalar(select(func.count()).select_from(self.comment_model)):
            return 0
        n = 0
        for item in db.scalars(select(ResultItem).where(ResultItem.platform == self.name)):
            self.sync(db, item)
            n += 1
        db.commit()
        return n

    # ---------------- 查询 ----------------
    def _content_query(self, db: Session, keyword=None, run_id=None, status=None, q=None, content_type=None,
                       added_from=None, added_to=None):
        M = self.content_model
        stmt = select(M)
        if added_from:                                   # 入库时间（毫秒时间戳）
            stmt = stmt.where(M.add_ts >= added_from)
        if added_to:
            stmt = stmt.where(M.add_ts <= added_to)
        if keyword:
            stmt = stmt.where(M.source_keyword == keyword)
        if content_type:
            stmt = stmt.where(getattr(M, self.type_col) == content_type)
        if q:
            stmt = stmt.where(getattr(M, self.title_col).contains(q))
        if status == "active":
            stmt = stmt.where((M.status == "active") | M.status.is_(None))
        elif status:
            stmt = stmt.where(M.status == status)
        if run_id:
            stmt = stmt.where(M.result_item_id.in_(select(ResultChange.item_id).where(
                ResultChange.run_id == run_id, ResultChange.change.in_(SEEN))))
        return stmt

    def row_dict(self, row, light: bool = False) -> dict:
        out = {c.name: getattr(row, c.name) for c in row.__table__.columns}
        if light:
            for f in self.heavy_fields & out.keys():
                out[f"has_{f}"] = bool(out.pop(f))
        return out

    def content_field(self, db: Session, content_key: str, field: str):
        """取一条内容的某一列（详情里按需加载 heavy_fields）；没有这条内容或不是可取的列返回 None。"""
        if field not in self.heavy_fields:
            return None
        M = self.content_model
        return db.scalar(select(getattr(M, field)).where(getattr(M, self.content_key) == content_key))

    def list_contents(self, db: Session, page=1, size=10, sort=None, **filters) -> dict:
        M, C = self.content_model, self.comment_model
        stmt = self._content_query(db, **filters)
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        col, _ = self.sorts.get(sort or "", (None, None))
        order = getattr(M, col).desc() if col else M.last_modify_ts.desc()
        rows = db.scalars(stmt.order_by(order, M.id.desc()).offset((max(page, 1) - 1) * size).limit(min(size, 100))).all()
        keys = [getattr(r, self.content_key) for r in rows]
        counts = dict(db.execute(select(getattr(C, self.content_key), func.count()).where(
            getattr(C, self.content_key).in_(keys)).group_by(getattr(C, self.content_key))).all()) if keys else {}
        root = getattr(C, self.comment_root_col)
        roots = dict(db.execute(select(getattr(C, self.content_key), func.count()).where(
            getattr(C, self.content_key).in_(keys), root.is_(None) | (root == "") | (root == "0"))
            .group_by(getattr(C, self.content_key))).all()) if keys else {}
        return {"total": total, "items": [self.row_dict(r, light=True) | {"collected_comments": counts.get(getattr(r, self.content_key), 0),
                                                              "collected_root_comments": roots.get(getattr(r, self.content_key), 0)}
                                          for r in rows]}

    def list_comments(self, db: Session, content_key: str, page=1, size=10, sort="like") -> dict:
        C = self.comment_model
        root, tcol = getattr(C, self.comment_root_col), getattr(C, self.comment_time_col)
        base = select(C).where(getattr(C, self.content_key) == content_key)
        roots_q = base.where(root.is_(None) | (root == "") | (root == "0"))
        total = db.scalar(select(func.count()).select_from(base.subquery()))
        root_total = db.scalar(select(func.count()).select_from(roots_q.subquery()))
        order = tcol.desc() if sort == "time" else getattr(C, self.comment_like_col).desc()
        roots = db.scalars(roots_q.order_by(order, C.id).offset((max(page, 1) - 1) * size).limit(min(size, 100))).all()
        ids = [getattr(r, self.comment_key) for r in roots]
        replies = db.scalars(base.where(root.in_(ids)).order_by(tcol)).all() if ids else []
        by_root: dict = {}
        for r in replies:
            by_root.setdefault(getattr(r, self.comment_root_col), []).append(self.row_dict(r))
        return {"total": total, "root_total": root_total,
                "items": [self.row_dict(r) | {"replies": by_root.get(getattr(r, self.comment_key), [])} for r in roots]}

    def export_csv(self, db: Session, table: str, **filters) -> str:
        M = self.content_model if table == "content" else self.comment_model
        if table == "content":
            rows = db.scalars(self._content_query(db, **filters).order_by(M.id)).all()
        else:
            keys = select(getattr(self.content_model, self.content_key)).where(
                self.content_model.id.in_(self._content_query(db, **filters).with_only_columns(self.content_model.id)))
            rows = db.scalars(select(M).where(getattr(M, self.content_key).in_(keys)).order_by(M.id)).all()
        cols = [c.name for c in M.__table__.columns]
        buf = io.StringIO()
        buf.write("﻿")
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            w.writerow([getattr(r, c) for c in cols])
        return buf.getvalue()

    # ---------------- Excel：参考 MediaCrawler 的多工作表导出（内容 / 评论 / 作者） ----------------
    labels: dict = {}            # 列名 → 中文表头
    time_fields = {"created_time", "updated_time", "publish_time", "create_time", "time", "last_update_time"}  # 时间戳（秒或毫秒）
    ms_fields = {"add_ts", "last_modify_ts"}                            # 毫秒时间戳
    hidden_cols = {"id", "result_item_id", "creator_hash"}
    authors_sheet = None         # (分组列, [(列, 表头)])：从内容表汇总出作者表

    def _cell(self, col: str, v):
        import datetime as _dt
        if v is None:
            return None
        if col in self.time_fields and isinstance(v, int) and v > 1e9:
            return _dt.datetime.fromtimestamp(v / 1000 if v > 1e12 else v).strftime("%Y-%m-%d %H:%M:%S")
        if col in self.ms_fields and isinstance(v, int) and v > 1e12:
            return _dt.datetime.fromtimestamp(v / 1000).strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(v, str) and len(v) > 32000:                       # Excel 单元格上限 32767
            return v[:32000] + "…（已截断）"
        return v

    def export_xlsx(self, db: Session, **filters) -> bytes:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill

        C, K = self.content_model, self.comment_model
        contents = db.scalars(self._content_query(db, **filters).order_by(C.id)).all()
        keys = [getattr(r, self.content_key) for r in contents]
        comments = db.scalars(select(K).where(getattr(K, self.content_key).in_(keys)).order_by(
            getattr(K, self.content_key), getattr(K, self.comment_root_col), K.id)).all() if keys else []
        wb = Workbook()
        head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1677FF")

        def sheet(ws, cols: list, rows: list):
            ws.append([self.labels.get(c, c) for c in cols])
            for cell in ws[1]:
                cell.font, cell.fill = head_font, head_fill
            for r in rows:
                ws.append([self._cell(c, r.get(c) if isinstance(r, dict) else getattr(r, c)) for c in cols])
            ws.freeze_panes = "A2"
            for i, c in enumerate(cols, start=1):
                # 只看前 60 行数据估列宽；iter_rows 的 max_row 超过实际行数会补出空行，所以按实际行数截
                last = min(ws.max_row, 61)
                width = max([len(str(self.labels.get(c, c)))] + ([len(str(cell.value or "")) for (cell,) in
                                                                  ws.iter_rows(min_col=i, max_col=i, min_row=2, max_row=last)]
                                                                 if last >= 2 else []))
                ws.column_dimensions[ws.cell(1, i).column_letter].width = min(max(width * 1.6, 8), 60)
                if c in ("content_text", "content", "desc", "title"):
                    for (cell,) in ws.iter_rows(min_col=i, max_col=i, min_row=2):
                        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws = wb.active
        ws.title = "内容"
        sheet(ws, [c.name for c in C.__table__.columns if c.name not in self.hidden_cols], contents)
        sheet(wb.create_sheet("评论"), [c.name for c in K.__table__.columns if c.name not in self.hidden_cols], comments)
        if self.authors_sheet:
            group, cols = self.authors_sheet
            agg: dict = {}
            for r in contents:
                g = getattr(r, group)
                if not g:
                    continue
                a = agg.setdefault(g, {c: getattr(r, c, None) for c, _ in cols} | {"content_num": 0, "voteup_sum": 0})
                a["content_num"] += 1
                a["voteup_sum"] += getattr(r, "voteup_count", 0) or 0
            ws3 = wb.create_sheet("作者")
            self.labels = {**self.labels, "content_num": "内容数", "voteup_sum": "赞同合计"}
            sheet(ws3, [c for c, _ in cols] + ["content_num", "voteup_sum"],
                  sorted(agg.values(), key=lambda x: -x["voteup_sum"]))
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def meta(self) -> dict:
        return dict(name=self.name, title=self.title, content_label=self.content_label,
                    sorts=[{"value": k, "label": v[1]} for k, v in self.sorts.items()],
                    content_key=self.content_key, comment_key=self.comment_key, ui=self.ui)


from server.stores.bili import BiliStore  # noqa: E402
from server.stores.douyin import DouyinStore  # noqa: E402
from server.stores.xhs import XhsStore  # noqa: E402
from server.stores.weibo import WeiboStore  # noqa: E402
from server.stores.wechat import WechatStore  # noqa: E402
from server.stores.zhihu import ZhihuStore  # noqa: E402

STORES: dict[str, PlatformStore] = {s.name: s for s in (ZhihuStore(), DouyinStore(), XhsStore(), BiliStore(), WeiboStore(), WechatStore())}


def get(platform: Optional[str]) -> Optional[PlatformStore]:
    return STORES.get(platform or "")


def sync(db: Session, item: ResultItem):
    s = STORES.get(item.platform)
    if s is not None:
        s.sync(db, item)


def set_status(db: Session, item: ResultItem):
    s = STORES.get(item.platform)
    if s is not None:
        s.set_status(db, item)


def backfill_all(db: Session) -> dict:
    return {name: s.backfill(db) for name, s in STORES.items()}
