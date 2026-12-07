"""数据库引擎与会话。"""
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from server.config import settings

_is_sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    """统一使用不带时区的 UTC 时间存库。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@contextmanager
def session_scope():
    """事务上下文：正常提交，异常回滚。"""
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db():
    """FastAPI 依赖：每个请求一个会话。"""
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def init_db():
    from server import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(engine)
    _add_missing_columns()


def _add_missing_columns():
    """轻量迁移：模型里新增、库里还没有的列，自动 ALTER TABLE ADD COLUMN（只加可空列，不改不删）。"""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing or col.primary_key:
                    continue
                ddl = col.type.compile(dialect=engine.dialect)
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl} NULL"))
                print(f"[db] 已为表 {table.name} 补充列 {col.name} {ddl}")
