"""省请求的两个公共开关（5 个平台插件共用）。

1. 评论门槛 CommentGate：和「每条最多评论数」(max_comments) 联合配置——
   max_comments 管「抓多少」，门槛管「哪些内容值得抓」，三种方式：全部都抓 / 按排名（每个关键词、账号互动最高的前 N 个
   或前 N%，冷门热门关键词都能挑出相对好的）/ 按数值（评论数、点赞数下限，任一个或两个都满足）。
   另外「只保存点赞 ≥ N 的评论」看的是每条评论自己的点赞数：不省请求，只让结果更干净。
2. 最近采过的跳过 RecentSkip：同一条内容最近 N 天被任何任务采过（不只是这个任务），这次只把它记进本任务的结果，
   不再请求详情、不再下载图片、评论也抓过的就不再抓评论。几个关键词搜到同一条、每天定时搜同一个词时最省。
"""
import re
from typing import Optional

RANK_OPTIONS = [{"value": "10%", "label": "前 10%"}, {"value": "20%", "label": "前 20%"},
                {"value": "30%", "label": "前 30%"}, {"value": "50%", "label": "前 50%"},
                {"value": "5", "label": "前 5 个"}, {"value": "10", "label": "前 10 个"}, {"value": "20", "label": "前 20 个"}]
_LIST = {"mode": ["search", "creator"]}            # 门槛只对「关键词搜索 / 账号主页」有用；指定的内容总是抓评论


def gate_params(noun: str = "内容") -> dict:
    """评论相关的筛选参数。noun：这个平台怎么称呼一条内容（作品 / 笔记 / 视频 / 微博 / 内容）。"""
    return {
        "comment_gate_mode": {
            "label": f"哪些{noun}要抓评论", "default": "all", "when": _LIST,
            "options": [{"value": "all", "label": "全部都抓"},
                        {"value": "rank", "label": "互动最高的前几个（按排名）"},
                        {"value": "value", "label": "互动达到指定数值的"}],
            "desc": f"按排名：每个关键词 / 每个账号采到的{noun}按「点赞 + 评论」排，只给排在前面的抓评论，"
                    "关键词冷门热门都能挑出相对好的；列表翻完后再统一抓评论。按数值：自己定点赞数、评论数的下限"},
        "comment_rank_top": {
            "label": "取前多少", "default": "30%", "when": {**_LIST, "comment_gate_mode": ["rank"]}, "options": RANK_OPTIONS,
            "desc": f"每个关键词 / 每个账号分开排。比例按这次采到的{noun}数算，至少 1 个"},
        "comment_min_comments": {
            "label": f"{noun}评论数 ≥", "default": 0, "when": {**_LIST, "comment_gate_mode": ["value"]},
            "desc": f"{noun}本身的评论数达到这个数才抓它的评论；0 表示不看评论数"},
        "comment_min_likes": {
            "label": f"{noun}点赞数 ≥", "default": 0, "when": {**_LIST, "comment_gate_mode": ["value"]},
            "desc": f"{noun}本身的点赞数达到这个数才抓它的评论；0 表示不看点赞数（知乎按赞同数）"},
        "comment_gate_logic": {
            "label": "两个条件的关系", "default": "any", "when": {**_LIST, "comment_gate_mode": ["value"]},
            "options": [{"value": "any", "label": "满足任一个就抓"}, {"value": "all", "label": "两个都满足才抓"}],
            "desc": "评论数和点赞数都填了时才有用；只填一个时就看那一个"},
        "comment_keep_min_likes": {
            "label": "只保存点赞 ≥ N 的评论", "default": 0,
            "desc": "看的是每条评论自己的点赞数。评论还是要先抓回来才知道点赞数，所以不省请求，只让结果更干净；"
                    "回复也按这个筛。0 表示全部保存"},
    }


COMMENT_GATE_PARAMS = gate_params()

RECENT_PARAMS = {
    "skip_recent_days": {"label": "最近采过的跳过", "default": "3", "when": {"mode": ["search", "creator"]},
                         "options": [{"value": "0", "label": "不跳过"}, {"value": "1", "label": "1 天内采过的"},
                                     {"value": "3", "label": "3 天内采过的"}, {"value": "7", "label": "7 天内采过的"},
                                     {"value": "30", "label": "30 天内采过的"}],
                         "desc": "同一条内容最近被任何任务采过，这次只记进结果，不再请求详情、下载图片和评论，省额度、少被风控。"
                                 "想强制重新抓就选「不跳过」"},
}


def to_num(v) -> Optional[float]:
    """把各平台的计数转成数字：1234、"1,234"、"1.2万"、"3亿"、"1.5w"、"2k"；认不出返回 None。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("+", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([万亿wWkK]?)", s)
    if not m:
        return None
    n = float(m.group(1))
    return n * {"万": 1e4, "w": 1e4, "W": 1e4, "亿": 1e8, "k": 1e3, "K": 1e3}.get(m.group(2), 1)


def _rank_top(v) -> tuple:
    """"30%" → ("pct", 30)；"10" → ("n", 10)；认不出按前 30%。"""
    t = str(v or "").strip()
    try:
        if t.endswith("%"):
            x = float(t[:-1])
            if 0 < x <= 100:
                return "pct", x
        elif t:
            x = int(float(t))
            if x > 0:
                return "n", x
    except ValueError:
        pass
    return "pct", 30.0


class CommentGate:
    """哪些内容要抓评论（kind：all 全部 / rank 按排名 / value 按数值），以及抓回来的评论保存哪些。

    按排名的用法：列表阶段 allow() 返回 None（先不定，也别记成「评论抓完」）；列表翻完后插件调 pick() 挑出排在前面的，
    再对所有内容调一遍抓评论，这时 allow() 才给出 True / False。断点续采时 pick() 按断点里的点赞、评论数重排，结果一样。
    """

    def __init__(self, params: dict, max_comments: int, mode: str = "search"):
        self.max = max(0, int(max_comments or 0))
        self.min_c = max(0, int(to_num(params.get("comment_min_comments")) or 0))
        self.min_l = max(0, int(to_num(params.get("comment_min_likes")) or 0))
        self.logic = "all" if params.get("comment_gate_logic") == "all" else "any"
        self.keep_min = max(0, int(to_num(params.get("comment_keep_min_likes")) or 0))
        kind = params.get("comment_gate_mode")
        if kind not in ("all", "rank", "value"):            # 旧任务没有这一项：填了门槛就是按数值
            kind = "value" if (self.min_c or self.min_l) else "all"
        if mode not in ("search", "creator") or (kind == "value" and not (self.min_c or self.min_l)):
            kind = "all"                                   # 指定的内容：用户点名要的，总是抓
        self.kind = kind
        self.top = _rank_top(params.get("comment_rank_top"))
        self.picked: Optional[set] = None
        self.skipped = 0                                   # 没过门槛、没抓评论的内容数
        self.dropped = 0                                   # 点赞不够、没保存的评论数

    @property
    def on(self) -> bool:
        return self.max > 0 and self.kind != "all"

    @property
    def waiting(self) -> bool:
        """按排名、列表还没翻完：先别抓评论。"""
        return self.kind == "rank" and self.picked is None

    def allow(self, comments=None, likes=None, key=None) -> Optional[bool]:
        """这条内容要不要抓评论（max_comments 为 0 的情况由插件自己判断）。返回 None：按排名还没挑，等列表翻完。
        按数值时某个指标拿不到（比如列表里没有点赞数）就不按它判断；两个都拿不到时照抓，宁可多抓不漏。"""
        if self.kind == "all":
            return True
        if self.kind == "rank":
            if self.picked is None:
                return None
            ok = key is None or str(key) in self.picked
            if not ok:
                self.skipped += 1
            return ok
        checks = []
        if self.min_c:
            n = to_num(comments)
            checks.append(None if n is None else n >= self.min_c)
        if self.min_l:
            n = to_num(likes)
            checks.append(None if n is None else n >= self.min_l)
        known = [c for c in checks if c is not None]
        if not known:
            return True
        ok = all(known) if self.logic == "all" else any(known)
        if not ok:
            self.skipped += 1
        return ok

    def _top_label(self) -> str:
        unit, x = self.top
        return f"前 {x:g}%" if unit == "pct" else f"前 {x} 个"

    def pick(self, cands: dict, totals: Optional[dict] = None) -> str:
        """按排名挑。cands：{key: (评论数, 点赞数, 分组)}，分组是关键词 / 账号（各自分开排）；
        totals：各分组一共采了多少（算比例用，不传就按 cands 数）。返回给日志的一句话；不是按排名返回空串。"""
        if self.kind != "rank" or self.max <= 0:
            return ""
        import math
        groups: dict = {}
        for k, (c, l, g) in cands.items():
            groups.setdefault(g or "", []).append((str(k), to_num(c), to_num(l)))
        unit, x = self.top
        picked: set = set()
        for g, rows in groups.items():
            total = max(len(rows), int((totals or {}).get(g) or 0))
            n = max(1, math.ceil(total * x / 100)) if unit == "pct" else int(x)
            if all(c is None and lk is None for _, c, lk in rows):      # 一个指标都拿不到：没法排，全抓
                picked.update(k for k, _, _ in rows)
                continue
            rows.sort(key=lambda r: (r[1] or 0) + (r[2] or 0), reverse=True)
            picked.update(k for k, _, _ in rows[:n])
        self.picked = picked
        return (f"评论：列表翻完了，按互动（点赞 + 评论）排名，每个关键词 / 账号取{self._top_label()}，"
                f"{len(cands)} 条里挑出 {len(picked)} 条抓评论")

    def keep(self, likes) -> bool:
        """这条评论要不要保存（看评论自己的点赞数）。拿不到点赞数的照存。"""
        if self.keep_min <= 0:
            return True
        n = to_num(likes)
        if n is None or n >= self.keep_min:
            return True
        self.dropped += 1
        return False

    def describe(self) -> str:
        if self.max <= 0:
            return "不抓评论"
        if self.kind == "rank":
            who = f"每个关键词 / 账号互动最高的{self._top_label()} 才抓（列表翻完再挑）"
        elif self.kind == "value":
            parts = []
            if self.min_c:
                parts.append(f"评论数 ≥ {self.min_c}")
            if self.min_l:
                parts.append(f"点赞数 ≥ {self.min_l}")
            who = "只抓" + (" 且 " if self.logic == "all" else " 或 ").join(parts) + " 的内容"
        else:
            who = ""
        keep = f"，只保存点赞 ≥ {self.keep_min} 的评论" if self.keep_min else ""
        return f"每条内容最多抓 {self.max} 条一级评论" + (f"，{who}" if who else "") + keep

    def summary(self) -> str:
        parts = []
        if self.skipped:
            parts.append(f"评论门槛跳过了 {self.skipped} 条内容")
        if self.dropped:
            parts.append(f"{self.dropped} 条评论点赞不够、没保存")
        return "，".join(parts)


class RecentSkip:
    """查 / 记「最近采过」。控制中心连不上或旧版本时当作都没采过（照常抓），不影响采集。"""

    def __init__(self, ctx, platform: str, params: dict, mode: str):
        try:
            days = int(params.get("skip_recent_days", RECENT_PARAMS["skip_recent_days"]["default"]) or 0)
        except (TypeError, ValueError):
            days = 0
        self.days = days if mode in ("search", "creator") else 0       # 指定内容：用户点名要的，总是重新抓
        self.ctx, self.platform = ctx, platform
        self.saved_hits = 0
        self.comment_hits = 0

    def check(self, keys: list) -> dict:
        """{key: {"saved": bool, "comments": bool}}，只含最近 days 天采过的。"""
        keys = [str(k) for k in keys if k]
        if self.days <= 0 or not keys or not hasattr(self.ctx, "recent_fetched"):
            return {}
        try:
            got = self.ctx.recent_fetched(self.platform, keys, self.days) or {}
        except Exception:  # noqa: BLE001
            return {}
        return got

    def mark(self, keys: list, saved: bool = False, comments: bool = False):
        keys = [str(k) for k in keys if k]
        if not keys or not hasattr(self.ctx, "mark_fetched"):
            return
        try:
            self.ctx.mark_fetched(self.platform, keys, saved=saved, comments=comments)
        except Exception:  # noqa: BLE001
            pass

    def describe(self) -> str:
        return (f"{self.days} 天内已经采过的内容跳过，不重复抓详情和评论（更早采过的照常重抓）"
                if self.days > 0 else "")

    def summary(self) -> str:
        parts = []
        if self.saved_hits:
            parts.append(f"{self.saved_hits} 条最近采过、没再请求详情")
        if self.comment_hits:
            parts.append(f"{self.comment_hits} 条的评论最近抓过、没再抓")
        return "，".join(parts)
