"""图片 / 视频的保存目录：「系统设置」里的 media_dir，空 = 数据目录下的 media。

文件地址是 /media/<平台>/<内容ID>/<文件名>（相对保存目录）。改过目录后，旧目录不搬，读文件时按
当前目录 → 用过的目录 → 默认目录依次找，所以以前的图片照样能看。
"""
from pathlib import Path

from sqlalchemy.orm import Session

from server.config import settings


def default_root() -> Path:
    return settings.data_dir / "media"


def root(db: Session) -> Path:
    from server.services import notify
    v = (notify.get_setting(db, "media_dir") or "").strip()
    return Path(v).expanduser() if v else default_root()


def roots(db: Session) -> list[Path]:
    """读文件时依次查找的目录（去重保序）。"""
    from server.services import notify
    out = [root(db)] + [Path(p) for p in (notify.get_setting(db, "media_dir_history") or [])] + [default_root()]
    seen, res = set(), []
    for p in out:
        k = str(p.resolve())
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


def set_root(db: Session, path: str) -> str:
    """校验并保存目录：要绝对路径，不存在就建，必须能写。返回规范后的路径（空 = 默认）。"""
    from server.services import notify
    path = (path or "").strip()
    old = root(db)
    if path:
        p = Path(path).expanduser()
        if not p.is_absolute():
            raise ValueError("保存目录要写绝对路径，比如 /Volumes/Data/crawlhub-media")
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".crawlhub_write_test"
            probe.write_text("ok")
            probe.unlink()
        except OSError as e:
            raise ValueError(f"目录不能用：{e}")
        path = str(p)
    if str(old) != (path or str(default_root())):
        hist = [h for h in (notify.get_setting(db, "media_dir_history") or []) if h != str(old)]
        notify.set_setting(db, "media_dir_history", ([str(old)] + hist)[:10])
    notify.set_setting(db, "media_dir", path)
    return path
