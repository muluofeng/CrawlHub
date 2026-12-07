import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button, Card, Descriptions, Drawer, Dropdown, Input, Segmented, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { DownloadOutlined, LikeOutlined, MessageOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, PlatformStore, ResultItem } from "../api";
import { CHANGE, CHANGE_ORDER, DiffList, fieldLabel, fmt, ITEM_STATUS, TimeRange } from "../common";
import ResultContents from "./ResultContents";
import { emojify } from "../emoji";
import PlatformResults from "./PlatformResults";

const TYPE_LABEL: Record<string, string> = { content: "内容", comment: "评论", ax_text: "控件文字", message: "消息" };

/** 从 data 中挑出用于列表展示的标题、正文、链接、指标 */
function summary(d: Record<string, any>) {
  return {
    title: d.title as string | undefined,
    url: (d.url ?? d.content_url) as string | undefined,
    text: emojify(d.content_text ?? d.content ?? d.text ?? d.desc ?? d.message ?? ""),
    author: d.user_nickname as string | undefined,
    likes: d.voteup_count ?? d.like_count,
    comments: d.comment_count,
    ip: d.ip_location as string | undefined,
  };
}

function GenericResults() {
  const [sp, setSp] = useSearchParams();
  const f = { platform: sp.get("platform") ?? undefined, item_type: sp.get("item_type") ?? undefined,
              keyword: sp.get("keyword") ?? undefined, run_id: sp.get("run_id") ?? undefined,
              status: sp.get("status") ?? undefined, change: sp.get("change") ?? undefined,
              start: sp.get("start") ?? undefined, end: sp.get("end") ?? undefined };
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [data, setData] = useState<{ total: number; items: ResultItem[] }>({ total: 0, items: [] });
  const [facets, setFacets] = useState<{ platforms: string[]; item_types: string[]; keywords: string[] }>();
  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState<ResultItem>();
  const view = sp.get("view") ?? "contents";          // contents 按内容浏览（默认）/ table 全部明细
  const [treeTotal, setTreeTotal] = useState(0);

  const load = () => {
    setLoading(true);
    api.results({ generic: true, ...f, page, size }).then(setData).finally(() => setLoading(false));
  };
  useEffect(() => { if (view === "table") load(); }, [sp, page, size]);
  useEffect(() => { api.facets().then(setFacets); }, []);

  const setFilter = (k: string | Record<string, string | undefined>, v?: string) => {
    const n = new URLSearchParams(sp);
    for (const [kk, vv] of Object.entries(typeof k === "string" ? { [k]: v } : k)) { if (vv) n.set(kk, vv); else n.delete(kk); }
    setSp(n);
    setPage(1);
  };
  const openDetail = (i: ResultItem) => api.result(i.id).then(setDetail);

  return (
    <Card title={<Space>采集结果
        <Segmented size="small" value={view} onChange={(v) => setFilter("view", v === "contents" ? undefined : String(v))}
          options={[{ value: "contents", label: "按内容浏览" }, { value: "table", label: "全部明细" }]} />
        <Typography.Text type="secondary" style={{ fontWeight: 400 }}>
          {view === "contents" ? `共 ${treeTotal} 条内容` : `共 ${data.total} 条`}</Typography.Text></Space>}
      extra={<Dropdown menu={{ items: [
          { key: "csv", label: <a href={api.exportUrl("csv", { ...f, generic: true })}>导出 CSV（Excel 可直接打开）</a> },
          { key: "json", label: <a href={api.exportUrl("json", { ...f, generic: true })}>导出 JSON</a> },
        ] }}><Button type="primary" icon={<DownloadOutlined />}>导出当前筛选</Button></Dropdown>}>
      <Space wrap style={{ marginBottom: 16 }}>
        <Select allowClear placeholder="平台" style={{ width: 120 }} value={f.platform}
          onChange={(v) => setFilter("platform", v)} options={facets?.platforms.map((p) => ({ value: p, label: p }))} />
        {view === "table" && <Select allowClear placeholder="类型" style={{ width: 120 }} value={f.item_type}
          onChange={(v) => setFilter("item_type", v)}
          options={facets?.item_types.map((t) => ({ value: t, label: TYPE_LABEL[t] ?? t }))} />}
        <Select allowClear showSearch placeholder="关键词" style={{ width: 160 }} value={f.keyword}
          onChange={(v) => setFilter("keyword", v)} options={facets?.keywords.map((k) => ({ value: k, label: k }))} />
        <Select allowClear placeholder="状态" style={{ width: 120 }} value={f.status}
          onChange={(v) => setFilter("status", v)}
          options={Object.entries(ITEM_STATUS).map(([value, s]) => ({ value, label: s.text }))} />
        <Input.Search allowClear placeholder="运行 ID" style={{ width: 120 }} defaultValue={f.run_id}
          onSearch={(v) => setFilter("run_id", v.trim())} />
        <TimeRange value={[f.start, f.end]} placeholder={["入库时间从", "到"]}
          onChange={([a, b]) => setFilter({ start: a, end: b })} />
        {f.run_id && <Select allowClear placeholder="这次的变化" style={{ width: 130 }} value={f.change}
          onChange={(v) => setFilter("change", v)}
          options={CHANGE_ORDER.map((c) => ({ value: c, label: CHANGE[c].text }))} />}
        {view === "table" && <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}
      </Space>
      {view === "contents" ? <ResultContents filter={f} onDetail={openDetail} onTotal={setTreeTotal} /> : <Table rowKey="id" loading={loading} dataSource={data.items} scroll={{ x: 900 }}
        pagination={{ current: page, pageSize: size, total: data.total, showSizeChanger: true,
                      onChange: (p, s) => { setPage(p); setSize(s); }, showTotal: (t) => `共 ${t} 条` }}
        columns={[
          { title: "类型", width: 130, render: (_, i) => <Space direction="vertical" size={2}>
              <Tag color="geekblue">{i.platform}</Tag><Tag>{TYPE_LABEL[i.item_type] ?? i.item_type}</Tag></Space> },
          { title: "内容", render: (_, i) => {
            const s = summary(i.data);
            return (
              <div style={{ maxWidth: 720 }}>
                {s.title && <div><Typography.Link strong href={s.url} target="_blank">{s.title}</Typography.Link></div>}
                <Typography.Paragraph ellipsis={{ rows: 2 }} style={{ margin: "2px 0" }}>{s.text}</Typography.Paragraph>
                <Space size={12} style={{ fontSize: 12, color: "var(--ch-text-3)" }}>
                  {s.author && <span>{s.author}</span>}
                  {s.likes != null && <span><LikeOutlined /> {s.likes}</span>}
                  {s.comments != null && <span><MessageOutlined /> {s.comments}</span>}
                  {s.ip && <span>{s.ip}</span>}
                </Space>
              </div>);
          } },
          { title: "状态", dataIndex: "status", width: 90, render: (s) => {
              const m = ITEM_STATUS[s ?? "active"];
              return s && s !== "active" ? <Tag color={m.color}>{m.text}</Tag> : <Typography.Text type="secondary">正常</Typography.Text>; } },
          { title: "关键词", dataIndex: "keyword", width: 120, render: (k) => k ? <Tag>{k}</Tag> : "-" },
          { title: "运行", dataIndex: "last_run_id", width: 80, render: (r) => <Link to={`/runs/${r}`}>#{r}</Link> },
          { title: "入库时间", dataIndex: "first_seen", width: 120, render: (v) => fmt(v, "MM-DD HH:mm") },
          { title: "最近采到", dataIndex: "last_seen", width: 120, render: (v) => fmt(v, "MM-DD HH:mm") },
          { title: "", width: 70, render: (_, i) => <Button size="small" type="link" onClick={() => openDetail(i)}>详情</Button> },
        ]} />}
      <Drawer width={720} open={!!detail} onClose={() => setDetail(undefined)}
        title={detail && <Space><Tag color="geekblue">{detail.platform}</Tag>{TYPE_LABEL[detail.item_type] ?? detail.item_type}</Space>}>
        {detail && (
          <Tabs items={[
            { key: "data", label: "字段", children: (
              <Descriptions column={1} bordered size="small" labelStyle={{ width: 160 }}>
                {Object.entries(detail.data).map(([k, v]) => (
                  <Descriptions.Item key={k} label={<span>{fieldLabel(k)}{fieldLabel(k) !== k && <div style={{ fontSize: 11, color: "var(--ch-text-4)", fontFamily: "monospace" }}>{k}</div>}</span>}>
                    <Typography.Paragraph style={{ margin: 0, whiteSpace: "pre-wrap" }} copyable={typeof v === "string" && v.length > 20}>
                      {typeof v === "object" ? JSON.stringify(v) : String(v ?? "")}</Typography.Paragraph>
                  </Descriptions.Item>))}
                <Descriptions.Item label="唯一键">{detail.item_key}</Descriptions.Item>
                <Descriptions.Item label="首次 / 最近采集">{fmt(detail.first_seen)} / {fmt(detail.last_seen)}</Descriptions.Item>
                <Descriptions.Item label="最后一次内容变化">{fmt(detail.changed_at)}</Descriptions.Item>
                <Descriptions.Item label="状态">{ITEM_STATUS[detail.status ?? "active"].text}</Descriptions.Item>
              </Descriptions>) },
            { key: "history", label: `变化历史（${detail.history?.length ?? 0}）`, children: (
              <Table rowKey="id" size="small" pagination={false} dataSource={detail.history ?? []}
                locale={{ emptyText: "还没有变化记录" }}
                columns={[
                  { title: "运行", dataIndex: "run_id", width: 70, render: (r) => <Link to={`/runs/${r}`}>#{r}</Link> },
                  { title: "变化", dataIndex: "change", width: 90, render: (c) => <Tag color={CHANGE[c]?.color}>{CHANGE[c]?.text ?? c}</Tag> },
                  { title: "明细", render: (_, c) => c.change === "added" ? <Typography.Text type="secondary" style={{ fontSize: 12 }}>第一次采到</Typography.Text> : <DiffList diff={c.diff} /> },
                  { title: "时间", dataIndex: "created_at", width: 120, render: (v) => fmt(v) },
                ]} />) },
            { key: "raw", label: "原始数据", children: (
              <pre style={{ fontSize: 12, background: "var(--ch-fill)", padding: 12, borderRadius: 8, overflow: "auto" }}>
                {JSON.stringify(detail.raw ?? null, null, 2)}</pre>) },
          ]} />
        )}
      </Drawer>
    </Card>
  );
}

/** 结果页：媒体平台（知乎等）各有一个页签，数据来自平台专用表；其余结果在「通用结果」页签 */
export default function Results() {
  const [sp, setSp] = useSearchParams();
  const [stores, setStores] = useState<PlatformStore[]>();
  useEffect(() => { api.platformStores().then(setStores).catch(() => setStores([])); }, []);
  if (!stores) return <Card loading />;
  const first = stores.find((s) => s.total > 0)?.name ?? "generic";
  const tab = sp.get("tab") ?? (sp.get("platform") && !stores.some((s) => s.name === sp.get("platform")) ? "generic" : first);
  const setTab = (t: string) => setSp(t === first ? {} : { tab: t });
  return (
    <Card styles={{ body: { paddingTop: 4 } }}>
      <Tabs activeKey={tab} onChange={setTab} items={[
        ...stores.map((s) => ({
          key: s.name, label: `${s.title}（${s.total}）`,
          children: tab === s.name ? <PlatformResults store={s} runId={sp.get("run_id") ?? undefined} /> : null,
        })),
        { key: "generic", label: "通用结果", children: tab === "generic" ? <GenericResults /> : null },
      ]} />
    </Card>
  );
}
