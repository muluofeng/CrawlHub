// 媒体平台专用视图（知乎 / 抖音 / 小红书）：数据来自平台专用表，列和字段由后端的平台展示配置（store.ui）决定。
// 默认表格（参考 MediaCrawler 的内容表 / 评论表），指标列可排序；点一行或「详情」打开抽屉：
// 作者、互动数、封面 / 图片 / 视频、正文和分页评论（子评论缩进在一级评论下）；也可切到卡片视图。
import { useEffect, useRef, useState } from "react";
import {
  Avatar, Button, Drawer, Dropdown, Image, Input, List, Segmented, Select, Space, Table, Tag, Tooltip, Typography,
} from "antd";
import type { SorterResult } from "antd/es/table/interface";
import { DownloadOutlined, FileTextOutlined, LinkOutlined, PlayCircleOutlined, UserOutlined } from "@ant-design/icons";
import { api, PlatformStore, PlatformUI } from "../api";
import { fmt, imgUrl, ITEM_STATUS, TimeRange } from "../common";
import { emojify } from "../emoji";
import { Comment, Comments, ContentCard, Tree } from "./ResultContents";

type Row = Record<string, any>;

/** 平台表的一行，按展示配置取出通用含义的字段 */
type Norm = {
  id: string; type?: string; title: string; desc?: string; text: string; url?: string; time?: number; updated?: number;
  author?: string; author_url?: string; author_avatar?: string; author_headline?: string; author_followers?: number;
  cover?: string; video?: string; images: string[]; tags: string[]; ip?: string; duration?: number; raw: Row;
  local: boolean; music?: string;   // local：图片 / 视频是下载到控制中心的副本（不会过期）
};
const norm = (r: Row, ui: PlatformUI): Norm => {
  const g = (k: string) => (ui.content[k] ? r[ui.content[k]] : undefined);
  const list = (v: unknown) => (typeof v === "string" && v ? v.split(",").filter(Boolean) : []);
  const text = emojify(g("text") ?? g("desc") ?? "");
  return {
    id: String(g("id") ?? r.id), type: g("type"), title: String(g("title") || text.slice(0, 60) || g("id") || ""),
    desc: g("desc") == null ? undefined : emojify(g("desc")), text, url: g("url"), time: g("time"), updated: g("updated"), author: g("author"),
    author_url: g("author_url"), author_avatar: g("author_avatar_local") || imgUrl(g("author_avatar")), author_headline: g("author_headline"),
    author_followers: g("author_followers"),
    // 下载过的优先用本地副本：平台给的地址几个小时后就失效
    cover: g("cover_local") || imgUrl(g("cover")), video: g("video_local") || list(g("video"))[0],
    images: list(g("images_local")).length ? list(g("images_local")) : list(g("images")).map((u) => imgUrl(u) ?? u),
    local: !!(g("cover_local") || g("images_local") || g("video_local")), music: g("music"),
    tags: list(g("tags")), ip: g("ip"), duration: g("duration"), raw: r,
  };
};

const n = (v: unknown) => (v === null || v === undefined || v === "" ? <Typography.Text type="secondary">-</Typography.Text> : Number(v).toLocaleString());
/** 秒或毫秒时间戳 → 时间 */
const t = (v: unknown, f = "YYYY-MM-DD HH:mm") => {
  const x = Number(v);
  if (!(x > 1e9)) return "-";
  return fmt(new Date(x > 1e12 ? x : x * 1000).toISOString(), f);
};
const img = (src?: string) => (src ? <img src={src} referrerPolicy="no-referrer" alt="" /> : undefined);

/** 卡片视图 / 评论组件沿用知乎的字段名，这里换算过去 */
const toTree = (r: Row, ui: PlatformUI): Tree => {
  const x = norm(r, ui);
  return {
    id: r.id, platform: "", item_type: x.type ?? "content", item_key: x.id, keyword: r.source_keyword,
    data: { ...r, content_type: x.type, title: x.title, content_text: x.text, content_url: x.url, author_name: x.author,
            author_url: x.author_url, author_avatar: x.author_avatar, author_headline: x.author_headline,
            author_followers: x.author_followers, created_time: x.time && x.time > 1e12 ? Math.round(x.time / 1000) : x.time,
            comment_count: r[ui.metrics.find((m) => m.comments)?.field ?? "comment_count"] },
    first_run_id: r.first_run_id, last_run_id: r.last_run_id, status: r.status,
    first_seen: r.add_ts ? new Date(r.add_ts).toISOString() : "", last_seen: r.last_modify_ts ? new Date(r.last_modify_ts).toISOString() : "",
    child_count: r.collected_comments,
  } as Tree;
};
const toComment = (r: Row, ui: PlatformUI): Comment => {
  const c = ui.comment;
  const time = Number(r[c.time]);
  return {
    id: r.id, replies: (r.replies ?? []).map((x: Row) => toComment(x, ui)),
    data: { ...r, content: r[c.text], user_name: r[c.author] || (c.author_fallback ? r[c.author_fallback] : ""),
            user_avatar: imgUrl(r[c.avatar]), user_url: r[c.author_url], like_count: r[c.like], sub_comment_count: r[c.replies],
            ip_location: r[c.ip], publish_time: time > 1e12 ? Math.round(time / 1000) : time },
  };
};

/** 已采评论里一级评论和回复各多少（累计所有运行采到的） */
const replyNote = (r: Row) => {
  const all = Number(r.collected_comments ?? 0), roots = Number(r.collected_root_comments ?? all);
  return all > roots ? `（一级 ${roots.toLocaleString()} + 回复 ${(all - roots).toLocaleString()}，历次运行累计）` : "";
};

/** 原文 HTML 外壳：图片不带 Referer（微信图床防盗链），链接新窗口打开，正文宽度自适应 */
const articleDoc = (html: string) => `<!doctype html><html><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><base target="_blank">
<style>
  html, body { margin: 0; background: #fff; color: #333; }
  body { padding: 20px 24px; font: 16px/1.75 -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
         overflow-wrap: break-word; }
  img, video, svg, section, table { max-width: 100% !important; }
  img { height: auto !important; }
  a { color: #576b95; }
</style></head><body>${html}</body></html>`;

/** 按原样展示文章：iframe 隔离样式；不给 allow-scripts，正文里即使漏掉脚本也不会执行；高度跟着内容（含后加载的图片）走 */
function ArticleFrame({ store, contentKey, field }: { store: string; contentKey: string; field: string }) {
  const [html, setHtml] = useState<string | null>();
  const [height, setHeight] = useState(600);
  const ref = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    setHtml(undefined);
    api.platformContentField(store, contentKey, field).then((r) => setHtml(r.value ?? "")).catch(() => setHtml(""));
  }, [store, contentKey, field]);
  const onLoad = () => {
    const doc = ref.current?.contentDocument;
    if (!doc) return;
    const fit = () => setHeight(Math.max(200, doc.documentElement.scrollHeight));
    fit();
    new ResizeObserver(fit).observe(doc.body);
  };
  if (html === undefined) return <Typography.Text type="secondary">加载原文…</Typography.Text>;
  if (!html) return <Typography.Text type="secondary">没有原文</Typography.Text>;
  return <iframe ref={ref} title="原文" srcDoc={articleDoc(html)} onLoad={onLoad} sandbox="allow-same-origin allow-popups"
    style={{ width: "100%", height, border: "1px solid var(--ch-border)", borderRadius: 8, background: "#fff", display: "block" }} />;
}

/** 详情：作者、时间、互动数、封面 / 图片 / 视频、正文、分页评论 */
function ContentDetail({ store, row }: { store: PlatformStore; row: Row }) {
  const ui = store.ui;
  const x = norm(row, ui);
  const htmlField = ui.content.html;
  const hasHtml = !!htmlField && !!row[`has_${htmlField}`];
  const [view, setView] = useState<"html" | "text">("html");
  const showHtml = hasHtml && view === "html";
  const stat = (label: string, v: unknown, extra?: string) => (
    <div key={label} style={{ background: "var(--ch-fill)", borderRadius: 8, padding: "10px 14px", minWidth: 110 }}>
      <div style={{ fontSize: 12, color: "var(--ch-text-3)" }}>{label}</div>
      <div style={{ fontSize: 20, fontWeight: 500 }}>{n(v)}{extra && <span style={{ fontSize: 12, color: "var(--ch-text-3)", marginLeft: 6 }}>{extra}</span>}</div>
    </div>);
  const pics = x.images.length ? x.images : x.cover ? [x.cover] : [];
  return (
    <div>
      <Space size={12} align="center" style={{ marginBottom: 12 }}>
        <Avatar size={48} src={img(x.author_avatar)} icon={<UserOutlined />} />
        <div>
          <Space size={10} wrap>
            {x.author_url ? <a href={x.author_url} target="_blank" rel="noreferrer" style={{ fontWeight: 500, fontSize: 15 }}>{x.author}</a>
              : <span style={{ fontWeight: 500 }}>{x.author || "匿名"}</span>}
            {x.author_followers != null && <Typography.Text type="secondary">粉丝 {Number(x.author_followers).toLocaleString()}</Typography.Text>}
          </Space>
          {x.author_headline && <div><Typography.Text type="secondary" style={{ fontSize: 13 }}>{x.author_headline}</Typography.Text></div>}
        </div>
      </Space>
      <Space size={16} wrap style={{ marginBottom: 16, fontSize: 12, color: "var(--ch-text-3)" }}>
        <span>发布于 {t(x.time)}</span>
        {x.updated && x.updated !== x.time && <span>编辑于 {t(x.updated)}</span>}
        {x.ip && <span>IP 属地 {x.ip}</span>}
        {x.duration ? <span>时长 {Math.round(Number(x.duration) / 1000)} 秒</span> : null}
        {row.source_keyword && <span>关键词 <Tag>{row.source_keyword}</Tag></span>}
        {row.status && row.status !== "active" && <Tag color={ITEM_STATUS[row.status]?.color}>{ITEM_STATUS[row.status]?.text}</Tag>}
        <span>采集于 {row.last_modify_ts ? fmt(new Date(row.last_modify_ts).toISOString()) : "-"}（运行 #{row.last_run_id}）</span>
      </Space>
      <Space size={10} wrap style={{ marginBottom: 16 }}>
        {ui.metrics.map((m) => stat(m.label, row[m.field], m.comments ? `已采 ${row.collected_comments ?? 0}` : undefined))}
      </Space>
      {x.tags.length > 0 && <div style={{ marginBottom: 12 }}>{x.tags.map((g) => <Tag key={g} color="blue">#{g}</Tag>)}</div>}
      {!showHtml && (pics.length > 0 || x.video) && (
        <div style={{ marginBottom: 16 }}>
          <Image.PreviewGroup>
            <Space size={8} wrap>
              {pics.slice(0, 18).map((p) => <Image key={p} src={p} width={120} height={160} style={{ objectFit: "cover", borderRadius: 6 }}
                referrerPolicy="no-referrer" />)}
            </Space>
          </Image.PreviewGroup>
          {x.video && (x.video.startsWith("/media/")
            ? <video src={x.video} controls preload="metadata" style={{ marginTop: 8, maxWidth: 360, maxHeight: 480, borderRadius: 6, background: "#000" }} />
            : <div style={{ marginTop: 8 }}><Button size="small" icon={<PlayCircleOutlined />} href={x.video} target="_blank">打开视频</Button>
              <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>视频地址有时效，过期后到原文里看；任务里打开「下载图片 / 视频」可以存一份</Typography.Text></div>)}
          {x.local && <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>图片{x.video?.startsWith("/media/") ? "、视频" : ""}是采集时下载到控制中心的副本</Typography.Text></div>}
          {x.music && <div style={{ marginTop: 4 }}><a href={x.music} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>背景音乐</a>
            <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 6 }}>（地址有时效）</Typography.Text></div>}
        </div>)}
      <Space style={{ marginBottom: 8 }} align="center">
        <Typography.Title level={5} style={{ margin: 0 }}>正文<Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
          {x.text.length.toLocaleString()} 字</Typography.Text></Typography.Title>
        {hasHtml && <Segmented size="small" value={view} onChange={(v) => setView(v as "html" | "text")}
          options={[{ value: "html", label: "原文" }, { value: "text", label: "纯文字" }]} />}
        {x.url && <a href={x.url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}><LinkOutlined /> 打开原链接</a>}
      </Space>
      {showHtml
        ? <div style={{ marginBottom: 16 }}><ArticleFrame store={store.name} contentKey={x.id} field={htmlField} /></div>
        : <Typography.Paragraph style={{ whiteSpace: "pre-wrap", lineHeight: 1.9, fontSize: 14 }}
            ellipsis={{ rows: 10, expandable: "collapsible", symbol: (o: boolean) => (o ? "收起" : "展开全文") }}>
            {x.text || "（没有正文）"}
          </Typography.Paragraph>}
      <Typography.Title level={5}>评论<Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
        已采 {row.collected_comments ?? 0} 条{replyNote(row)} / 共 {Number(row[ui.metrics.find((m) => m.comments)?.field ?? "comment_count"] ?? 0).toLocaleString()} 条（平台的评论数含回复）</Typography.Text></Typography.Title>
      {(row.collected_comments ?? 0) > 0
        ? <Comments item={toTree(row, ui)} load={(p, sz, sort) => api.platformComments(store.name, x.id, p, sz, sort)
            .then((d) => ({ ...d, items: d.items.map((c) => toComment(c, ui)) }))} />
        : <Typography.Text type="secondary">没有采到评论（任务参数「每条最多评论数」为 0，或这条内容没有评论）</Typography.Text>}
    </div>
  );
}

export default function PlatformResults({ store, runId, compact, onTotal }: {
  store: PlatformStore; runId?: string; compact?: boolean; onTotal?: (n: number) => void;
}) {
  const ui = store.ui;
  const [f, setF] = useState<Record<string, string | undefined>>({ run_id: runId });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [view, setView] = useState<"table" | "card">("table");
  const [data, setData] = useState<{ total: number; items: Row[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);
  const [reading, setReading] = useState<Row>();
  const set = (k: string, v?: string) => { setF((o) => ({ ...o, [k]: v || undefined })); setPage(1); };
  const key = JSON.stringify(f);
  useEffect(() => { setF((o) => ({ ...o, run_id: runId })); }, [runId]);
  useEffect(() => {
    setLoading(true);
    api.platformContents(store.name, { ...f, page, size }).then((d) => { setData(d); onTotal?.(d.total); })
      .finally(() => setLoading(false));
  }, [store.name, key, page, size]);
  const exportItems = [
    { key: "xlsx", label: <a href={api.platformExportUrl(store.name, "content", { ...f, format: "xlsx" })}>Excel（{store.content_label} / 评论 / 作者 三个工作表）</a> },
    { key: "content", label: <a href={api.platformExportUrl(store.name, "content", f)}>CSV：{store.content_label}表</a> },
    { key: "comment", label: <a href={api.platformExportUrl(store.name, "comment", f)}>CSV：评论表（只含筛出的内容下的评论）</a> },
  ];
  // 表格列 → 后端排序键（只支持从大到小）
  const sortOf: Record<string, string> = Object.fromEntries(ui.metrics.filter((m) => m.sort).map((m) => [m.field, m.sort!]));
  if (ui.content.time) sortOf[ui.content.time] = "created";
  const sortCol = Object.entries(sortOf).find(([, v]) => v === f.sort)?.[0];
  const sorted = (col: string) => (sortOf[col] ? { sorter: true, sortDirections: ["descend" as const], sortOrder: sortCol === col ? "descend" as const : null } : {});
  const typeTag = (v?: string) => { const o = ui.types.find((y) => y.value === v); return v ? <Tag color={o?.color}>{o?.label ?? v}</Tag> : null; };
  const hasCover = !!ui.content.cover;

  return (
    <div>
      <Space wrap style={{ marginBottom: 12 }}>
        {!compact && <>
          <Select allowClear showSearch placeholder="关键词" style={{ width: 150 }} value={f.keyword} onChange={(v) => set("keyword", v)}
            options={store.keywords.map((k) => ({ value: k, label: k }))} />
          <Select allowClear placeholder="类型" style={{ width: 100 }} value={f.content_type} onChange={(v) => set("content_type", v)}
            options={ui.types} />
          <Select allowClear placeholder="状态" style={{ width: 110 }} value={f.status} onChange={(v) => set("status", v)}
            options={Object.entries(ITEM_STATUS).map(([value, s]) => ({ value, label: s.text }))} />
          <Input.Search allowClear placeholder="搜标题" style={{ width: 180 }} onSearch={(v) => set("q", v.trim())} />
          <Input.Search allowClear placeholder="运行 ID" style={{ width: 110 }} defaultValue={f.run_id} onSearch={(v) => set("run_id", v.trim())} />
          <TimeRange value={[f.start, f.end]} placeholder={["入库时间从", "到"]}
            onChange={([a, b]) => { setF((o) => ({ ...o, start: a, end: b })); setPage(1); }} />
        </>}
        {view === "card" && <Select style={{ width: 120 }} value={f.sort ?? ""} onChange={(v) => set("sort", v)} options={store.sorts} />}
        <Segmented value={view} onChange={(v) => setView(v as "table" | "card")}
          options={[{ value: "table", label: "表格" }, { value: "card", label: "卡片" }]} />
        <Dropdown menu={{ items: exportItems }}><Button icon={<DownloadOutlined />}>导出</Button></Dropdown>
      </Space>

      {view === "table" ? (
        <Table rowKey={(r) => String(r[store.content_key])} size="middle" loading={loading} dataSource={data.items}
          scroll={{ x: 1230 + ui.metrics.length * 90 }} locale={{ emptyText: "没有内容" }}
          onChange={(_p, _f, s) => {
            const so = s as SorterResult<Row>;
            set("sort", so.order && sortOf[String(so.columnKey)] ? sortOf[String(so.columnKey)] : "");
          }}
          pagination={{ current: page, pageSize: size, total: data.total, showSizeChanger: true,
                        onChange: (p, s) => { setPage(p); setSize(s); }, showTotal: (x) => `共 ${x} 条${store.content_label}` }}
          onRow={(r) => ({
            style: { cursor: "pointer" },
            onClick: (e) => { if (!(e.target as HTMLElement).closest("a,button,.ant-image")) setReading(r); },   // 点链接时不打开详情
          })}
          columns={[
            { title: "标题", key: "title", width: hasCover ? 440 : 380, render: (_, r) => {
              const x = norm(r, ui);
              return (
                <div style={{ display: "flex", gap: 10, width: hasCover ? 420 : 360 }}>
                  {hasCover && (x.cover
                    ? <Image src={x.cover} width={54} height={72} style={{ objectFit: "cover", borderRadius: 4 }} referrerPolicy="no-referrer" preview={{ mask: false }} />
                    : <div style={{ width: 54, height: 72, background: "var(--ch-fill-2)", borderRadius: 4 }} />)}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      {typeTag(x.type)}
                      {x.url
                        ? <Tooltip title={x.title}><Typography.Link href={x.url} target="_blank" strong ellipsis style={{ flex: 1, minWidth: 0 }}>{x.title}</Typography.Link></Tooltip>
                        : <Typography.Text strong ellipsis={{ tooltip: x.title }} style={{ flex: 1, minWidth: 0 }}>{x.title}</Typography.Text>}
                    </div>
                    <Typography.Text type="secondary" ellipsis={{ tooltip: x.text }} style={{ fontSize: 12, display: "block", marginTop: 2 }}>
                      {x.desc && x.desc !== x.title ? x.desc : x.text.slice(0, 80)}</Typography.Text>
                    {r.status && r.status !== "active" && <Tag color={ITEM_STATUS[r.status]?.color}>{ITEM_STATUS[r.status]?.text}</Tag>}
                  </div>
                </div>);
            } },
            { title: "作者", key: "author", width: 180, render: (_, r) => {
              const x = norm(r, ui);
              return (
                <Space size={8}>
                  <Avatar size={32} src={img(x.author_avatar)} icon={<UserOutlined />} />
                  <Space direction="vertical" size={0}>
                    {x.author_url ? <Typography.Link href={x.author_url} target="_blank">{x.author}</Typography.Link> : <span>{x.author || "-"}</span>}
                    {x.author_followers != null && <Typography.Text type="secondary" style={{ fontSize: 12 }}>粉丝 {Number(x.author_followers).toLocaleString()}</Typography.Text>}
                  </Space>
                </Space>);
            } },
            ...ui.metrics.map((m) => ({
              title: m.label, dataIndex: m.field, key: m.field, width: m.comments ? 110 : 90, align: "right" as const, ...sorted(m.field),
              render: (v: unknown, r: Row) => m.comments
                ? <Space direction="vertical" size={0} style={{ alignItems: "flex-end" }}>{n(v)}
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>已采 {r.collected_comments ?? 0}</Typography.Text></Space>
                : n(v),
            })),
            { title: "发布时间", dataIndex: ui.content.time, key: ui.content.time, width: 110, render: (v: unknown) => t(v, "YYYY-MM-DD"), ...sorted(ui.content.time) },
            { title: "入库时间", dataIndex: "add_ts", width: 130, render: (v: number) => v ? fmt(new Date(v).toISOString(), "YYYY-MM-DD HH:mm") : "-" },
            { title: "关键词", dataIndex: "source_keyword", width: 100, render: (k: string) => k ? <Tag>{k}</Tag> : "-" },
            { title: "", key: "op", width: 70, fixed: "right" as const, render: (_: unknown, r: Row) => (
              <Button size="small" type="link" icon={<FileTextOutlined />} onClick={() => setReading(r)}>详情</Button>) },
          ]} />
      ) : (
        <List loading={loading} dataSource={data.items} locale={{ emptyText: "没有内容" }}
          pagination={{ current: page, pageSize: size, total: data.total, showSizeChanger: true,
                        onChange: (p, s) => { setPage(p); setSize(s); }, showTotal: (x) => `共 ${x} 条${store.content_label}` }}
          renderItem={(r) => <ContentCard key={r.id} item={toTree(r, ui)}
            metrics={store.name === "zhihu" ? undefined : ui.metrics.map((m) => ({ label: m.label, value: r[m.field] }))}
            loadComments={(p, s, sort) => api.platformComments(store.name, String(r[store.content_key]), p, s, sort)
              .then((d) => ({ ...d, items: d.items.map((c) => toComment(c, ui)) }))} />} />
      )}

      <Drawer width={880} open={!!reading} onClose={() => setReading(undefined)} destroyOnClose
        title={reading && <Space>{typeTag(norm(reading, ui).type)}<span>{norm(reading, ui).title}</span></Space>}
        extra={reading && norm(reading, ui).url && <Button type="link" href={norm(reading, ui).url} target="_blank" icon={<LinkOutlined />}>打开原文</Button>}>
        {reading && <ContentDetail store={store} row={reading} />}
      </Drawer>
    </div>
  );
}
