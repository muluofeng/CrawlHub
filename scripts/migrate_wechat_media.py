"""把微信公众号的已下载图片从「一篇一个目录」整理成「公众号 / 文章」两级，并更新数据库里的图片地址。

旧：media/wechat/<article_id>/cover.jpg、avatar.png、img_01…
新：media/wechat/<biz>/avatar.png              （同一个公众号的头像只留一份）
    media/wechat/<biz>/<mid>_<idx>/cover.jpg、img_01…

会改的数据：wechat_article 的 cover_local / avatar_local / images_local / content_html，
以及通用结果表 result_item 里对应文章的 data（不改的话下次采集会把路径变化记成「修改」）。

运行（默认只列出要做什么，加 --apply 才真正移动和改库）：
  .venv/bin/python scripts/migrate_wechat_media.py
  .venv/bin/python scripts/migrate_wechat_media.py --apply
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from server.api.agent import _media_safe  # noqa: E402
from server.db import SessionLocal  # noqa: E402
from server.models import ResultItem, WechatArticle  # noqa: E402
from server.services import media  # noqa: E402

FIELDS = ("cover_local", "avatar_local", "images_local", "content_html")


def plan_for(a: WechatArticle):
    """→ (旧目录, 新目录, 头像目录, [(旧前缀, 新前缀)])；拿不到 biz / mid 的不动。"""
    if not (a.biz and a.mid):
        return None
    old = f"wechat/{_media_safe(a.article_id)}"
    acct = f"wechat/{_media_safe(a.biz)}"
    new = f"{acct}/{_media_safe(f'{a.mid}_{a.idx or 1}')}"
    if old == new:
        return None
    # 头像先换（更具体），再换整个目录前缀
    return old, new, acct, [(f"/media/{old}/avatar.", f"/media/{acct}/avatar."), (f"/media/{old}/", f"/media/{new}/")]


def replace_all(v, pairs):
    if not isinstance(v, str):
        return v
    for a, b in pairs:
        v = v.replace(a, b)
    return v


def main(apply: bool):
    moved_files = dropped_avatars = rows = items = 0
    with SessionLocal() as db:
        base = media.root(db)
        print(f"媒体目录：{base}（{'执行' if apply else '只演练，加 --apply 执行'}）")
        for a in db.scalars(select(WechatArticle)):
            p = plan_for(a)
            if p is None:
                continue
            old, new, acct, pairs = p
            src = base / old
            if src.is_dir():
                for f in sorted(src.iterdir()):
                    if not f.is_file():
                        continue
                    if f.stem == "avatar":
                        have = list((base / acct).glob("avatar.*"))
                        if have:                                   # 这个公众号已经有头像了：重复的删掉
                            dropped_avatars += 1
                            print(f"  删重复头像 {f.relative_to(base)}")
                            if apply:
                                f.unlink()
                            continue
                        dst = base / acct / f.name
                    else:
                        dst = base / new / f.name
                    moved_files += 1
                    if apply:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        if dst.exists():
                            f.unlink()                             # 新目录里已有同名文件（新版本采集下过）：留新的
                        else:
                            shutil.move(str(f), str(dst))
                if apply and not any(src.iterdir()):
                    src.rmdir()
                print(f"{old} → {new}（头像 → {acct}/）")
            changed = False
            for col in FIELDS:
                v = getattr(a, col)
                nv = replace_all(v, pairs)
                if nv != v:
                    changed = True
                    if apply:
                        setattr(a, col, nv)
            rows += changed
            # 通用结果表：模板采的 item_key 带模板名前缀，插件采的就是 article_id，按 data 里的 article_id 找
            for it in db.scalars(select(ResultItem).where(ResultItem.platform == "wechat", ResultItem.item_type == "article")):
                if (it.data or {}).get("article_id") != a.article_id:
                    continue
                raw = json.dumps(it.data, ensure_ascii=False)
                nraw = replace_all(raw, pairs)
                if nraw != raw:
                    items += 1
                    if apply:
                        it.data = json.loads(nraw)
        if apply:
            db.commit()
    print(f"\n移动文件 {moved_files} 个，删除重复头像 {dropped_avatars} 个，更新文章 {rows} 篇、通用结果 {items} 条"
          + ("" if apply else "（演练，未改动）"))


if __name__ == "__main__":
    main("--apply" in sys.argv)
