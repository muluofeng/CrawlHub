// 结果页「按内容浏览」：每条内容一张卡片（标题、作者、互动数、全文），点「评论」展开采到的评论
import { useEffect, useState } from "react";
import { Avatar, Button, Card, Empty, List, Pagination, Segmented, Space, Spin, Tag, Tooltip, Typography } from "antd";
import {
  DownOutlined, EyeOutlined, HeartOutlined, UpOutlined, LikeOutlined, LinkOutlined, MessageOutlined, StarOutlined, UserOutlined,
} from "@ant-design/icons";
import { api, ResultItem } from "../api";
import { fmt, imgUrl, ITEM_STATUS } from "../common";
import { emojify } from "../emoji";

export type Tree = ResultItem & { child_count?: number };
export type Comment = { id: number; data: Record<string, any>; replies: Comment[] };
export type CommentPage = { total: number; root_total: number; items: Comment[] };
/** 取某条内容的第 page 页一级评论（子评论放在 replies 里） */
export type CommentLoader = (page: number, size: number, sort: string) => Promise<CommentPage>;

const TYPE_TAG: Record<string, { text: string; color: string }> = {
  answer: { text: "回答", color: "blue" }, article: { text: "文章", color: "green" }, zvideo: { text: "视频", color: "purple" },
};

/** 秒级时间戳或字符串转显示时间 */
const ts = (v: unknown) => {
  if (v === null || v === undefined || v === "" || v === 0 || v === "0") return "";
  const n = Number(v);
  if (!Number.isNaN(n) && n > 1e9 && n < 1e11) return fmt(new Date(n * 1000).toISOString(), "YYYY-MM-DD HH:mm");
  return String(v);
};
const num = (v: unknown) => (v === null || v === undefined || v === "" ? null : Number(v).toLocaleString());

function Stat({ icon, label, value, extra }: { icon: JSX.Element; label: string; value: unknown; extra?: string }) {
  const n = num(value);
  if (n === null) return null;
  return <Tooltip title={label}><span style={{ color: "var(--ch-text-2)" }}>{icon} {n}{extra}</span></Tooltip>;
}

const REPLY_STEP = 10;            // 回复每次多展开几条

/** 一条评论；回复默认折叠，点「展开 N 条回复」每次多看 10 条，可收起。openAll 变化时按它统一展开 / 收起 */
function CommentItem({ c, depth = 0, openAll }: { c: Comment; depth?: number; openAll?: { open: boolean; n: number } }) {
  const d = c.data;
  const total = c.replies.length;
  const [shown, setShown] = useState(openAll?.open ? Math.min(total, REPLY_STEP) : 0);
  useEffect(() => { if (openAll) setShown(openAll.open ? Math.min(total, REPLY_STEP) : 0); }, [openAll?.n]);
  const link = { fontSize: 12, cursor: "pointer" } as const;
  return (
    <div style={{ padding: "10px 0", borderTop: depth ? "none" : "1px solid var(--ch-border)", marginLeft: depth ? 40 : 0 }}>
      <Space align="start" size={10}>
        <Avatar size={depth ? 24 : 32} icon={<UserOutlined />}
          src={d.user_avatar ? <img src={imgUrl(d.user_avatar)} referrerPolicy="no-referrer" alt="" /> : undefined} />
        <div>
          <Space size={8} wrap style={{ fontSize: 12, color: "var(--ch-text-3)" }}>
            {d.user_url
              ? <Typography.Link href={d.user_url} target="_blank" strong style={{ fontSize: 13 }}>{d.user_name || d.user_nickname}</Typography.Link>
              : <Typography.Text strong style={{ fontSize: 13 }}>{d.user_name || d.user_nickname || "匿名"}</Typography.Text>}
            {d.ip_location && <span>{d.ip_location}</span>}
            {ts(d.publish_time) && <span>{ts(d.publish_time)}</span>}
            <span><LikeOutlined /> {num(d.like_count) ?? 0}</span>
            {Number(d.sub_comment_count) > 0 && <span>{d.sub_comment_count} 条回复</span>}
          </Space>
          <Typography.Paragraph style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>{emojify(d.content)}</Typography.Paragraph>
        </div>
      </Space>
      {c.replies.slice(0, shown).map((r) => <CommentItem key={r.id} c={r} depth={depth + 1} />)}
      {total > 0 && (
        <Space size={16} style={{ marginLeft: depth ? 40 : 42, marginTop: 4 }}>
          {shown < total && <Typography.Link style={link} onClick={() => setShown(Math.min(total, shown + REPLY_STEP))}>
            {shown === 0 ? `展开 ${total.toLocaleString()} 条回复` : `再展开 ${Math.min(REPLY_STEP, total - shown)} 条（还有 ${(total - shown).toLocaleString()} 条）`}
            <DownOutlined style={{ fontSize: 10, marginLeft: 4 }} /></Typography.Link>}
          {shown > 0 && <Typography.Link type="secondary" style={link} onClick={() => setShown(0)}>
            收起<UpOutlined style={{ fontSize: 10, marginLeft: 4 }} /></Typography.Link>}
        </Space>)}
    </div>
  );
}

const COMMENT_PAGE = 10;

const genericLoader = (id: number): CommentLoader => (page, size) => api.resultComments(id, page, size);

export function Comments({ item, load }: { item: Tree; load: CommentLoader }) {
  const [data, setData] = useState<CommentPage>();
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState("like");
  const [loading, setLoading] = useState(false);
  const [openAll, setOpenAll] = useState({ open: false, n: 0 });
  useEffect(() => {
    setLoading(true);
    load(page, COMMENT_PAGE, sort).then(setData).finally(() => setLoading(false));
  }, [item.id, page, sort]);
  if (!data) return <Spin size="small" style={{ margin: 12 }} />;
  if (!data.total) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有采到评论" />;
  const total = Number(item.data.comment_count);
  return (
    <div style={{ marginTop: 8, background: "var(--ch-fill)", borderRadius: 8, padding: "4px 16px" }}>
      <Typography.Text type="secondary" style={{ fontSize: 12, display: "block", padding: "8px 0" }}>
        已采到 {data.total} 条{total ? `（这条内容共 ${total.toLocaleString()} 条评论）` : ""}，
        <Segmented size="small" value={sort} onChange={(v) => { setSort(String(v)); setPage(1); }}
          options={[{ value: "like", label: "按点赞" }, { value: "time", label: "按时间" }]} />
        {data.items.some((c) => c.replies.length > 0) && (
          <Typography.Link style={{ fontSize: 12, marginLeft: 12 }} onClick={() => setOpenAll((o) => ({ open: !o.open, n: o.n + 1 }))}>
            {openAll.open ? "回复全部收起" : "回复全部展开"}</Typography.Link>)}
      </Typography.Text>
      <Spin spinning={loading}>{data.items.map((c) => <CommentItem key={c.id} c={c} openAll={openAll} />)}</Spin>
      {data.root_total > COMMENT_PAGE && (
        <Pagination size="small" style={{ padding: "10px 0", textAlign: "right" }} current={page} pageSize={COMMENT_PAGE}
          total={data.root_total} onChange={setPage} showTotal={(t) => `一级评论 ${t} 条`} />)}
    </div>
  );
}

export function ContentCard({ item, onDetail, loadComments, metrics }: {
  item: Tree; onDetail?: (i: ResultItem) => void; loadComments?: CommentLoader;
  metrics?: { label: string; value: unknown }[];          // 平台自己的指标（抖音点赞、分享……），不传用知乎的
}) {
  const [open, setOpen] = useState(false);
  const d = item.data;
  const title = String(d.title || d.file || d.window || item.item_key);
  const url = (d.content_url || d.url || d.link) as string | undefined;
  const text = emojify(d.content_text ?? d.content ?? d.text ?? d.desc ?? d.lyric ?? "");
  const type = TYPE_TAG[String(d.content_type)];
  const author = (d.author_name || d.user_nickname || d.artists) as string | undefined;
  const status = item.status && item.status !== "active" ? ITEM_STATUS[item.status] : undefined;
  const isAnswer = d.content_type === "answer";
  return (
    <Card size="small" style={{ marginBottom: 12 }} styles={{ body: { padding: "14px 18px" } }}>
      <Space size={8} wrap style={{ marginBottom: 6 }}>
        {type ? <Tag color={type.color}>{type.text}</Tag> : <Tag>{item.item_type}</Tag>}
        {url ? <Typography.Link strong href={url} target="_blank" style={{ fontSize: 15 }}>{title} <LinkOutlined /></Typography.Link>
          : <Typography.Text strong style={{ fontSize: 15 }}>{title}</Typography.Text>}
        {status && <Tag color={status.color}>{status.text}</Tag>}
      </Space>
      <Space size={12} wrap style={{ fontSize: 12, color: "var(--ch-text-3)", marginBottom: 8 }}>
        {author && <Avatar size={20} src={d.author_avatar ? <img src={imgUrl(d.author_avatar)} referrerPolicy="no-referrer" alt="" /> : undefined} icon={<UserOutlined />} />}
        {author && (d.author_url
          ? <Typography.Link href={d.author_url} target="_blank" style={{ fontSize: 12 }}>{author}</Typography.Link>
          : <span>{author}</span>)}
        {d.author_headline && <span style={{ maxWidth: 360, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{d.author_headline}</span>}
        {num(d.author_followers) && <span>粉丝 {num(d.author_followers)}</span>}
        {ts(d.created_time) && <span>发布于 {ts(d.created_time)}</span>}
        {ts(d.updated_time) && ts(d.updated_time) !== ts(d.created_time) && <span>编辑于 {ts(d.updated_time)}</span>}
      </Space>
      {text && (
        <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 10 }}
          ellipsis={{ rows: 4, expandable: "collapsible", symbol: (exp: boolean) => (exp ? "收起" : `展开全文（${text.length.toLocaleString()} 字）`) }}>
          {text}
        </Typography.Paragraph>
      )}
      <Space size={20} wrap>
        {metrics ? metrics.filter((m) => !/评论/.test(m.label)).map((m) => (
          <Tooltip key={m.label} title={m.label}><span style={{ color: "var(--ch-text-2)" }}>{m.label} {num(m.value) ?? "-"}</span></Tooltip>)) : <>
          <Stat icon={<LikeOutlined />} label="赞同" value={d.voteup_count} />
          <Stat icon={<StarOutlined />} label="收藏" value={d.favorites_count} />
          <Stat icon={<HeartOutlined />} label={isAnswer ? "感谢" : "喜欢"} value={d.thanks_count} />
          <Stat icon={<EyeOutlined />} label="问题浏览量" value={d.visits_count} /></>}
        {d.comment_count !== undefined || item.child_count ? (
          <Button size="small" type={open ? "primary" : "default"} icon={<MessageOutlined />}
            disabled={!item.child_count} onClick={() => setOpen(!open)}>
            评论 {num(d.comment_count) ?? ""}{item.child_count ? `（已采 ${item.child_count}）` : "（未采）"}
          </Button>) : null}
        {item.keyword && <Tag>{item.keyword}</Tag>}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>采集于 {fmt(item.last_seen)}</Typography.Text>
        {onDetail && <Button size="small" type="link" onClick={() => onDetail(item)}>原始数据</Button>}
      </Space>
      {open && <Comments item={item} load={loadComments ?? genericLoader(item.id)} />}
    </Card>
  );
}

export default function ResultContents({ filter, onDetail, onTotal }: {
  filter: Record<string, string | undefined>; onDetail?: (i: ResultItem) => void; onTotal: (n: number) => void;
}) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const [data, setData] = useState<{ total: number; items: Tree[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);
  const key = JSON.stringify(filter);
  useEffect(() => { setPage(1); }, [key]);
  useEffect(() => {
    setLoading(true);
    const { item_type: _t, ...f } = filter;          // 按内容浏览时不按类型筛选
    api.resultsTree({ generic: true, ...f, page, size }).then((d) => { setData(d); onTotal(d.total); }).finally(() => setLoading(false));
  }, [key, page, size]);
  return (
    <List loading={loading} dataSource={data.items} locale={{ emptyText: "没有内容" }}
      pagination={{ current: page, pageSize: size, total: data.total, showSizeChanger: true,
                    onChange: (p, s) => { setPage(p); setSize(s); }, showTotal: (t) => `共 ${t} 条内容` }}
      renderItem={(i) => <ContentCard key={i.id} item={i} onDetail={onDetail} />} />
  );
}

