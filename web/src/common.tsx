// 公共组件与工具：状态标签、时间格式化、轮询 Hook
import { DatePicker, Tag, Typography } from "antd";
import {
  CheckCircleOutlined, ClockCircleOutlined, CloseCircleOutlined, ExclamationCircleOutlined, MinusCircleOutlined,
  DownOutlined, PauseCircleOutlined, SyncOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import utc from "dayjs/plugin/utc";
import relativeTime from "dayjs/plugin/relativeTime";
import "dayjs/locale/zh-cn";
import { useEffect, useRef, useState } from "react";
import type { PluginParam, RecipeVar } from "./api";

dayjs.extend(utc);
dayjs.extend(relativeTime);
dayjs.locale("zh-cn");

/** 有防盗链、不带来源就 403 的图床（微博），改由控制中心代取 */
const PROXY_IMG_HOSTS = /(^|\.)sinaimg\.cn$/i;
/** 小红书：带有效期签名的地址（几个小时后 403）换成同一张图的永久地址；原图很大，显示时压成 1080 宽 webp */
const XHS_SIGNED = /^https?:\/\/sns-webpic[\w-]*\.xhscdn\.com\/\d{8,14}\/[0-9a-f]{16,64}\/([^!?\s]+)/i;
const XHS_IMG = /^https:\/\/sns-img-[\w-]+\.xhscdn\.com\/[^?]+$/i;
const XHS_VIEW = "?imageView2/2/w/1080/format/webp";
export const imgUrl = (u?: string | null): string | undefined => {
  if (!u) return undefined;
  const m = XHS_SIGNED.exec(u);
  if (m) return `https://sns-img-qc.xhscdn.com/${m[1]}${XHS_VIEW}`;
  if (XHS_IMG.test(u)) return u + XHS_VIEW;
  try {
    const h = new URL(u, window.location.href).hostname;
    return PROXY_IMG_HOSTS.test(h) ? `/img-proxy?u=${encodeURIComponent(u)}` : u;
  } catch { return u; }
};

/** 服务端存的是不带时区的 UTC 时间，转本地时间显示 */
export const fmt = (v?: string | null, f = "MM-DD HH:mm:ss") => (v ? dayjs.utc(v).local().format(f) : "-");
export const fromNow = (v?: string | null) => (v ? dayjs.utc(v).local().fromNow() : "-");

export const STATUS: Record<string, { text: string; color: string; icon: JSX.Element }> = {
  queued: { text: "排队中", color: "default", icon: <ClockCircleOutlined /> },
  running: { text: "运行中", color: "processing", icon: <SyncOutlined spin /> },
  waiting_human: { text: "等待人工", color: "warning", icon: <ExclamationCircleOutlined /> },
  success: { text: "成功", color: "success", icon: <CheckCircleOutlined /> },
  failed: { text: "失败", color: "error", icon: <CloseCircleOutlined /> },
  cancelled: { text: "已停止", color: "default", icon: <MinusCircleOutlined /> },
  paused: { text: "已暂停", color: "warning", icon: <PauseCircleOutlined /> },
  expired: { text: "已过期", color: "error", icon: <CloseCircleOutlined /> },
};

export const ACTIVE = ["queued", "running", "waiting_human"];

/** 表格展开行的图标：收起时箭头朝下，展开后转成朝上。用法：<Table expandable={{ expandIcon, ... }} /> */
export function expandIcon<T>({ expanded, onExpand, record, expandable }: {
  expanded: boolean; onExpand: (record: T, e: React.MouseEvent<HTMLElement>) => void; record: T; expandable: boolean;
}) {
  if (!expandable) return null;
  return (
    <span role="button" title={expanded ? "收起" : "展开"} onClick={(e) => { e.stopPropagation(); onExpand(record, e); }}
      style={{ display: "inline-flex", padding: 4, cursor: "pointer", color: expanded ? "var(--ch-primary)" : "var(--ch-text-3)" }}>
      <DownOutlined style={{ fontSize: 12, transition: "transform .2s", transform: expanded ? "rotate(180deg)" : "none" }} />
    </span>
  );
}

export function StatusTag({ status }: { status: string }) {
  const s = STATUS[status] ?? { text: status, color: "default", icon: null };
  return <Tag color={s.color} icon={s.icon}>{s.text}</Tag>;
}

export const RUN_MODE: Record<string, string> = { random: "任意节点", selected: "指定节点", all: "全部节点" };

export const ERROR_TYPE: Record<string, string> = {
  network: "网络错误", timeout: "超时", crash: "进程崩溃", lease_expired: "租约过期", need_login: "需要登录",
  no_permission: "缺少权限", unsupported: "不支持", sign_invalid: "签名失效/风控", daily_limit: "达到每日上限", proxy_error: "代理连不上", circuit: "平台熔断", off_hours: "不在采集时段", error: "错误",
};

/** 定时轮询；enabled 为 false 时停止 */
export function usePolling(fn: () => void, ms: number, enabled = true) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    if (!enabled) return;
    const t = setInterval(() => ref.current(), ms);
    return () => clearInterval(t);
  }, [ms, enabled]);
}

/** 采集结果的变化类型 */
export const CHANGE: Record<string, { text: string; color: string }> = {
  added: { text: "新增", color: "green" },
  updated: { text: "修改", color: "blue" },
  unchanged: { text: "没变化", color: "default" },
  restored: { text: "恢复", color: "cyan" },
  missing: { text: "疑似删除", color: "orange" },
  removed: { text: "删除", color: "red" },
};
export const CHANGE_ORDER = ["added", "updated", "restored", "missing", "removed", "unchanged"];

/** 结果当前状态 */
export const ITEM_STATUS: Record<string, { text: string; color: string }> = {
  active: { text: "正常", color: "default" },
  missing: { text: "疑似删除", color: "orange" },
  deleted: { text: "已删除", color: "red" },
};

/** 一行变化统计，如「新增 3 · 修改 1 · 没变化 6」；为 0 的不显示 */
export function ChangeStats({ stats, onPick }: { stats?: Record<string, any> | null; onPick?: (c: string) => void }) {
  if (!stats) return <span>-</span>;
  const shown = CHANGE_ORDER.filter((c) => (stats[c] ?? 0) > 0);
  if (!shown.length) return <span>-</span>;
  return <>{shown.map((c) => (
    <Tag key={c} color={CHANGE[c].color} style={{ cursor: onPick ? "pointer" : undefined }} onClick={() => onPick?.(c)}>
      {CHANGE[c].text} {stats[c]}</Tag>))}</>;
}

/** 表单标签：中文名称为主，英文字段名作为注解 */
/** 表单里要不要在中文名后面显示英文字段名（name、plugin、mode…）。默认不显示，开关存在浏览器里，所有页面同步 */
const CODES_KEY = "crawlhub.showFieldCodes";
const readCodes = () => { try { return localStorage.getItem(CODES_KEY) === "1"; } catch { return false; } };
export function useShowCodes(): [boolean, (v: boolean) => void] {
  const [v, setV] = useState(readCodes);
  useEffect(() => {
    const h = () => setV(readCodes());
    window.addEventListener("crawlhub-codes", h);
    return () => window.removeEventListener("crawlhub-codes", h);
  }, []);
  const set = (x: boolean) => {
    try { localStorage.setItem(CODES_KEY, x ? "1" : "0"); } catch { /* 隐私模式等：只在本页生效 */ }
    window.dispatchEvent(new Event("crawlhub-codes"));
  };
  return [v, set];
}

export function FieldLabel({ zh, field }: { zh: string; field: string }) {
  const [show] = useShowCodes();
  return <span>{zh}{show && <Typography.Text type="secondary" style={{ marginLeft: 6, fontSize: 12, fontFamily: "ui-monospace, Menlo, monospace" }}>{field}</Typography.Text>}</span>;
}

/** 参数的中文名：优先 label；没有时取说明的第一句；都没有就用字段名 */
export function zhName(key: string, p: PluginParam | RecipeVar): string {
  if (p.label) return p.label;
  const first = (p.desc ?? "").split(/[，,。；;（(：:]/)[0].trim();
  return first && first.length <= 12 ? first : key;
}

/** 任务参数的中文摘要：按插件声明的顺序，只取当前采集方式下用得到的、有值的参数；下拉选项换成中文，开关显示是 / 否，
 *  多行（关键词、链接）合成「a、b、c」。返回 [中文名, 值] 列表。 */
export function paramSummary(meta: { params?: Record<string, PluginParam> } | undefined, params: Record<string, unknown>): [string, string][] {
  const out: [string, string][] = [];
  const spec = meta?.params ?? {};
  const cur = (k: string) => (k in params ? params[k] : spec[k]?.default);
  for (const [k, p] of Object.entries(spec)) {
    if (p.widget === "recipe_vars") continue;
    if (p.when && !Object.entries(p.when).every(([wk, vals]) => vals.includes(String(cur(wk) ?? "")))) continue;
    const v = cur(k);
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0)) continue;
    let text: string;
    if (p.options) text = p.options.find((o) => o.value === String(v))?.label ?? String(v);
    else if (typeof v === "boolean") { if (!v) continue; text = "是"; }
    else if (Array.isArray(v)) text = v.join("～");
    else if (typeof v === "object") text = JSON.stringify(v);
    else text = String(v).split(/[\n,，]+/).map((x) => x.trim()).filter(Boolean).join("、");
    out.push([zhName(k, p), text]);
  }
  // 插件没声明的参数（比如老任务里残留的）放最后，保留英文名
  for (const [k, v] of Object.entries(params)) {
    if (!(k in spec) && !k.startsWith("_") && v !== "" && v !== null && v !== undefined) out.push([k, JSON.stringify(v)]);
  }
  return out;
}

/** 说明：和中文名重复时不再显示 */
export function descOf(key: string, p: PluginParam | RecipeVar): string | undefined {
  const d = (p.desc ?? "").trim();
  return d && d !== zhName(key, p) ? d : undefined;
}


/** 插件需要的节点能力、占用的槽位 */
export const CAP_LABEL: Record<string, string> = { browser: "浏览器", nodejs: "Node.js", desktop_ax: "桌面控件读取", desktop_uia: "Windows 控件操作", "os:darwin": "macOS", "os:linux": "Linux", "os:win32": "Windows" };
export const SLOT_LABEL: Record<string, string> = { browser: "浏览器槽位", desktop: "桌面槽位", none: "不占槽位" };

/** 结果字段的中文名（变化明细、详情里用）；没有的直接显示字段名 */
export const FIELD_LABEL: Record<string, string> = {
  title: "标题", content_text: "正文", content: "内容", content_url: "原文链接", url: "链接", link: "链接", desc: "摘要",
  content_type: "内容类型", content_id: "内容 ID", question_id: "问题 ID",
  author_name: "作者", author_url: "作者主页", author_headline: "作者简介", author_followers: "作者粉丝数",
  user_nickname: "昵称", creator_hash: "用户标识", voteup_count: "赞同数", favorites_count: "收藏数",
  thanks_count: "感谢 / 喜欢数", visits_count: "浏览量", comment_count: "评论数", like_count: "点赞数",
  dislike_count: "点踩数", sub_comment_count: "回复数", ip_location: "IP 属地", publish_time: "发布时间",
  created_time: "发布时间", updated_time: "编辑时间", parent_comment_id: "回复的评论", source_keyword: "来源关键词",
  text: "文字", lyric: "歌词", artists: "歌手", album: "专辑", file: "文件", window: "窗口", note: "备注",
  message: "内容", index: "序号", miss_count: "连续没出现次数",
};
export const fieldLabel = (k: string) => FIELD_LABEL[k] ?? k;

const isEmpty = (v: unknown) => v === null || v === undefined || v === "";
const LONG = 60;

/** 显示一个字段值：时间戳转时间、链接可点、数字加千分位 */
export function FieldValue({ k, v }: { k: string; v: unknown }) {
  if (isEmpty(v)) return <Typography.Text type="secondary">（空）</Typography.Text>;
  if (/_time$/.test(k) && Number(v) > 1e9 && Number(v) < 1e11)
    return <span>{dayjs.unix(Number(v)).format("YYYY-MM-DD HH:mm")}</span>;
  if (typeof v === "string" && /^https?:\/\//.test(v))
    return <Typography.Link href={v} target="_blank" style={{ fontSize: 12, wordBreak: "break-all" }}>{v}</Typography.Link>;
  if (typeof v === "number") return <span>{v.toLocaleString()}</span>;
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return <span>{s.length > LONG ? `${s.slice(0, LONG)}…` : s}</span>;
}

/** 变化明细：中文字段名；以前没有的字段标「新采到」，数字显示增减，长文本只说变了多少字。多列排布，长值独占一行 */
export function DiffList({ diff }: { diff?: Record<string, any> | null }) {
  if (!diff) return <span>-</span>;
  const cell = (k: string, wide: boolean, body: JSX.Element) => (
    <div key={k} style={{ gridColumn: wide ? "1 / -1" : undefined, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>
      <Typography.Text type="secondary">{fieldLabel(k)}：</Typography.Text>{body}
    </div>);
  const isWide = (v: unknown) => typeof v === "string" && (v.length > 16 || /^https?:\/\//.test(v));
  const fresh = <Tag color="green" style={{ fontSize: 11, lineHeight: "16px", marginInlineStart: 4, marginInlineEnd: 0 }}>新采到</Tag>;
  return (
    <div style={{ fontSize: 12, lineHeight: 1.9, display: "grid", columnGap: 16,
                  gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))" }}>
      {Object.entries(diff).map(([k, v]) => {
        if (!Array.isArray(v)) return <div key={k} style={{ gridColumn: "1 / -1", color: "var(--ch-text-3)" }}>连续 {String(v)} 轮完整采集没出现</div>;
        const [a, b] = v;
        if (isEmpty(a)) return cell(k, isWide(b), <><FieldValue k={k} v={b} />{fresh}</>);
        if ((typeof a === "number" && typeof b === "number") || (!Number.isNaN(Number(a)) && !Number.isNaN(Number(b)) && a !== "" && b !== "" && !/_id$/.test(k) && !/_time$/.test(k))) {
          const d = Number(b) - Number(a);
          return cell(k, false, <>{Number(a).toLocaleString()} → {Number(b).toLocaleString()}
            <Typography.Text type={d > 0 ? "success" : "danger"} style={{ fontSize: 12, marginLeft: 4 }}>{d > 0 ? `+${d.toLocaleString()}` : d.toLocaleString()}</Typography.Text></>);
        }
        const sa = String(a), sb = String(b ?? "");
        if (sa.length > LONG || sb.length > LONG)
          return cell(k, true, <>内容有变化（{sa.length.toLocaleString()} 字 → {sb.length.toLocaleString()} 字）</>);
        return cell(k, isWide(a) || isWide(b), <><Typography.Text delete type="secondary"><FieldValue k={k} v={a} /></Typography.Text> → <FieldValue k={k} v={b} /></>);
      })}
    </div>
  );
}


/** 时间范围筛选：值是一对 ISO 时间字符串（带时区），空 = 不限。常用范围一点就选。 */
export function TimeRange({ value, onChange, placeholder, width = 340 }: {
  value: [string | undefined, string | undefined]; onChange: (v: [string | undefined, string | undefined]) => void;
  placeholder?: [string, string]; width?: number;
}) {
  const now = dayjs();
  const v = value[0] || value[1] ? [value[0] ? dayjs(value[0]) : null, value[1] ? dayjs(value[1]) : null] as [dayjs.Dayjs | null, dayjs.Dayjs | null] : null;
  return (
    <DatePicker.RangePicker showTime={{ format: "HH:mm" }} format="YYYY-MM-DD HH:mm" allowEmpty={[true, true]}
      placeholder={placeholder ?? ["开始时间", "结束时间"]} style={{ width }} value={v}
      presets={[
        { label: "今天", value: [now.startOf("day"), now.endOf("day")] },
        { label: "昨天", value: [now.subtract(1, "day").startOf("day"), now.subtract(1, "day").endOf("day")] },
        { label: "最近 24 小时", value: [now.subtract(24, "hour"), now] },
        { label: "最近 3 天", value: [now.subtract(3, "day").startOf("day"), now.endOf("day")] },
        { label: "最近 7 天", value: [now.subtract(7, "day").startOf("day"), now.endOf("day")] },
        { label: "最近 30 天", value: [now.subtract(30, "day").startOf("day"), now.endOf("day")] },
        { label: "本月", value: [now.startOf("month"), now.endOf("day")] },
      ]}
      onChange={(r) => onChange([r?.[0]?.second(0).toISOString() ?? undefined, r?.[1]?.second(59).toISOString() ?? undefined])} />
  );
}
