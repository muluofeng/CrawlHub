import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  Alert, App, Button, Card, Col, Descriptions, Empty, Image, Popconfirm, Result, Row, Space, Switch, Table, Tag,
  Typography,
} from "antd";
import { DeleteOutlined, FileOutlined, LinkOutlined, PlayCircleOutlined, QrcodeOutlined, StopOutlined } from "@ant-design/icons";
import { api, LogLine, PlatformStore, ResultChange, RunChanges, RunDetail as RD } from "../api";
import ResultContents from "./ResultContents";
import LivePanel from "./LivePanel";
import PlatformResults from "./PlatformResults";
import { expandIcon, ACTIVE, CHANGE, ChangeStats, DiffList, ERROR_TYPE, fmt, StatusTag, usePolling } from "../common";

const LEVEL_COLOR: Record<string, string> = { WARN: "#d29922", WARNING: "#d29922", ERROR: "#f85149", STDERR: "#f85149" };

function LogView({ runId, active }: { runId: number; active: boolean }) {
  const [lines, setLines] = useState<LogLine[]>([]);
  const [follow, setFollow] = useState(true);
  const last = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  const pull = () => api.logs(runId, last.current).then((ls) => {
    if (!ls.length) return;
    last.current = ls[ls.length - 1].id;
    setLines((old) => [...old, ...ls].slice(-3000));
  });
  useEffect(() => { last.current = 0; setLines([]); pull(); }, [runId]);
  usePolling(pull, 2000, active);
  useEffect(() => { if (follow && box.current) box.current.scrollTop = box.current.scrollHeight; }, [lines, follow]);

  return (
    <Card title="执行日志" extra={<Space>自动滚动 <Switch size="small" checked={follow} onChange={setFollow} /></Space>}
      styles={{ body: { padding: 0 } }}>
      <div ref={box} style={{
        background: "#0d1117", color: "#c9d1d9", fontFamily: "ui-monospace, Menlo, Consolas, monospace", fontSize: 12.5,
        lineHeight: 1.7, padding: "12px 16px", height: 420, overflow: "auto", borderRadius: "0 0 8px 8px",
      }}>
        {lines.length === 0 ? <span style={{ color: "#6e7681" }}>{active ? "等待日志…" : "没有日志"}</span> :
          lines.map((l) => (
            <div key={l.id} style={{ whiteSpace: "pre-wrap", wordBreak: "break-all", color: LEVEL_COLOR[l.level] }}>
              <span style={{ color: "#6e7681" }}>{fmt(l.ts, "HH:mm:ss")} </span>
              {l.level !== "INFO" && <span>[{l.level}] </span>}{l.message}
            </div>))}
      </div>
    </Card>
  );
}


type ChangeRow = ResultChange & { comments?: ResultChange[]; pseudo?: boolean };

/** 把评论的变化归到所属内容下面：内容本身没变时补一行「内容没变」 */
function groupChanges(items: ResultChange[]): ChangeRow[] {
  const rows: ChangeRow[] = [];
  const byItem = new Map<number, ChangeRow>();
  const orphans: ResultChange[] = [];
  for (const c of items) {
    if (c.item?.item_type === "comment") continue;
    const r: ChangeRow = { ...c, comments: [] };
    rows.push(r);
    byItem.set(c.item_id, r);
  }
  for (const c of items) {
    if (c.item?.item_type !== "comment") continue;
    if (!c.parent) { orphans.push(c); continue; }
    let r = byItem.get(c.parent.id);
    if (!r) {
      r = { id: -c.parent.id, run_id: c.run_id, item_id: c.parent.id, change: "unchanged", created_at: c.created_at,
            item: { id: c.parent.id, data: { title: c.parent.title, content_url: c.parent.url } } as any,
            comments: [], pseudo: true };
      rows.push(r);
      byItem.set(c.parent.id, r);
    }
    r.comments!.push(c);
  }
  return [...rows, ...orphans.map((c) => ({ ...c, comments: [] }))];
}

function CommentChanges({ rows }: { rows: ResultChange[] }) {
  return (
    <Table rowKey="id" size="small" dataSource={rows} pagination={rows.length > 10 ? { pageSize: 10, size: "small" } : false}
      columns={[
        { title: "变化", dataIndex: "change", width: 80, render: (c) => <Tag color={CHANGE[c]?.color}>{CHANGE[c]?.text ?? c}</Tag> },
        { title: "评论", render: (_, c) => {
          const d = c.item?.data ?? {};
          return <Space direction="vertical" size={0}>
            <Typography.Paragraph style={{ margin: 0, fontSize: 13 }} ellipsis={{ rows: 2, expandable: "collapsible" }}>{String(d.content ?? "")}</Typography.Paragraph>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {d.user_name || d.user_nickname} {d.ip_location ? `· ${d.ip_location}` : ""} · 点赞 {Number(d.like_count ?? 0).toLocaleString()}</Typography.Text>
          </Space>; } },
        { title: "明细", width: 280, render: (_, c) => c.change === "added" ? <Typography.Text type="secondary" style={{ fontSize: 12 }}>新采到的评论</Typography.Text> : <DiffList diff={c.diff} /> },
      ]} />
  );
}

/** 本次运行的变化：和这个范围上一轮完整采集对比出的新增 / 修改 / 删除；评论归到所属内容下，点开查看 */
function RunChangesCard({ run }: { run: RD }) {
  const [data, setData] = useState<RunChanges>();
  const [kind, setKind] = useState<string>();
  useEffect(() => { api.runChanges(run.id, { change: kind, size: 500 }).then(setData); }, [run.id, run.status, run.live_count, kind]);
  if (!data) return null;
  const st = data.stats ?? {};
  const done = !ACTIVE.includes(run.status);
  let tip: { type: "success" | "info" | "warning"; text: string };
  if (!done) tip = { type: "info", text: "运行中：新增和修改实时统计，删除要等运行结束后判断" };
  else if (data.collect_mode === "incremental") tip = { type: "info", text: "增量模式：只识别新增和修改，不判断删除" };
  else if (st.judged_delete) tip = { type: "success", text: `本轮完整采完，已和上一轮对比判断删除（连续 ${data.miss_to_delete} 轮没出现才算删除，第 1 轮先标记为疑似删除）` };
  else tip = { type: "warning", text: `本轮没有完整采完，不判断删除：${data.incomplete_reason ?? (run.status === "success" ? "插件没有上报" : "运行没有成功")}` };
  const rows = groupChanges(data.items);
  return (
    <Card title={<Space wrap>本次变化<ChangeStats stats={st} onPick={(c) => setKind(c === kind ? undefined : c)} /></Space>}
      extra={kind && <a onClick={() => setKind(undefined)}>显示全部变化</a>}>
      <Alert type={tip.type} showIcon message={tip.text} style={{ marginBottom: 12 }} />
      <Table rowKey="id" size="small" dataSource={rows} pagination={rows.length > 20 ? { pageSize: 20 } : false}
        locale={{ emptyText: kind ? "没有这类变化" : "没有新增、修改或删除" }}
        expandable={{ expandIcon,
          rowExpandable: (r) => (r.comments?.length ?? 0) > 0,
          expandedRowRender: (r) => <CommentChanges rows={r.comments ?? []} />,
        }}
        columns={[
          { title: "变化", width: 90, render: (_, c) => c.pseudo
              ? <Typography.Text type="secondary" style={{ fontSize: 12 }}>内容没变</Typography.Text>
              : <Tag color={CHANGE[c.change]?.color}>{CHANGE[c.change]?.text ?? c.change}</Tag> },
          { title: "内容", render: (_, c) => {
            const d = c.item?.data ?? {};
            const title = String(d.title ?? d.file ?? d.window ?? (c.item?.item_type === "comment" ? d.content : null) ?? c.item?.item_key ?? c.item_id);
            const url = (d.content_url ?? d.url ?? d.link) as string | undefined;
            const n = c.comments?.length ?? 0;
            const counts = n ? Object.entries((c.comments ?? []).reduce((m: Record<string, number>, x) => ({ ...m, [x.change]: (m[x.change] ?? 0) + 1 }), {})) : [];
            return <Space direction="vertical" size={2}>
              {url ? <Typography.Link href={url} target="_blank">{title} <LinkOutlined /></Typography.Link> : <Typography.Text>{title}</Typography.Text>}
              {(d.author_name || d.artists) && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{String(d.author_name ?? d.artists)}</Typography.Text>}
              {n > 0 && <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                评论变化 {n} 条：{counts.map(([k, v]) => `${CHANGE[k]?.text ?? k} ${v}`).join("，")}（点左侧 + 展开）</Typography.Text>}
            </Space>; } },
          { title: "明细", width: 380, render: (_, c) => c.pseudo ? "-" : c.change === "added" ? <Typography.Text type="secondary" style={{ fontSize: 12 }}>新采到的内容</Typography.Text> : <DiffList diff={c.diff} /> },
        ]} />
      {data.scopes.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 12, marginBottom: 0 }}>
          采集范围：{data.scopes.map((s) => `${s.scope_key}（现存 ${s.item_count} 条${s.baseline_run_id ? `，最近一次完整采完是 #${s.baseline_run_id}` : "，还没有完整采完过"}）`).join("；")}
        </Typography.Paragraph>)}
    </Card>
  );
}

/** 本次运行采集到的结果：媒体平台（知乎等）用平台专用表的文章视图，其余用通用视图 */
function RunResultsCard({ run }: { run: RD }) {
  const [stores, setStores] = useState<PlatformStore[]>([]);
  useEffect(() => { api.platformStores().then(setStores).catch(() => setStores([])); }, []);
  const media = stores.filter((s) => (run.platforms ?? []).includes(s.name));
  const hasGeneric = (run.platforms ?? []).some((p) => !stores.some((s) => s.name === p));
  return (
    <Card title={<Space>采集结果<Typography.Text type="secondary" style={{ fontWeight: 400 }}>{run.live_count} 条（含评论）</Typography.Text></Space>}>
      {run.live_count === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无结果" /> : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {media.map((s) => (
            <div key={s.name}>
              {(media.length > 1 || hasGeneric) && <Typography.Title level={5}>{s.title}</Typography.Title>}
              <PlatformResults store={s} runId={String(run.id)} compact key={`${s.name}-${run.live_count}`} />
              <Link to={`/results?tab=${s.name}&run_id=${run.id}`}>在结果页按条件筛选 / 导出 →</Link>
            </div>))}
          {(hasGeneric || (!media.length && run.live_count > 0)) && (
            <div>
              {media.length > 0 && <Typography.Title level={5}>其他结果</Typography.Title>}
              <ResultContents key={run.live_count} filter={{ run_id: String(run.id) }} onTotal={() => undefined} />
              <Link to={`/results?tab=generic&run_id=${run.id}`}>在结果页查看 / 导出 →</Link>
            </div>)}
        </Space>)}
    </Card>
  );
}

/** 控件探查的结果：控件树以文本显示，其余字段以 JSON 显示 */
function ProbeOutput({ run }: { run: RD }) {
  const out = run.output;
  if (!out) return <Card title="探查结果"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={ACTIVE.includes(run.status) ? "探查中…" : "没有结果"} /></Card>;
  const { tree, ...rest } = out;
  return (
    <Card title={<Space>{run.kind === "account" ? "账号检查结果" : "探查结果"}{out.op && <Tag color="purple">{String(out.op)}</Tag>}<Typography.Text type="secondary" style={{ fontWeight: 400 }}>{out.bundle_id ? String(out.bundle_id) : ""}</Typography.Text></Space>}>
      {tree && <pre style={{ maxHeight: 520, overflow: "auto", background: "var(--ch-fill)", border: "1px solid var(--ch-border)", borderRadius: 8,
                             padding: 12, fontSize: 12, lineHeight: 1.6, margin: "0 0 12px" }}>{String(tree)}</pre>}
      <pre style={{ maxHeight: 420, overflow: "auto", background: "var(--ch-fill)", border: "1px solid var(--ch-border)", borderRadius: 8,
                    padding: 12, fontSize: 12, margin: 0, whiteSpace: "pre-wrap" }}>{JSON.stringify(rest, null, 2)}</pre>
    </Card>
  );
}

export default function RunDetail() {
  const id = Number(useParams().id);
  const { message } = App.useApp();
  const [run, setRun] = useState<RD>();
  const [err, setErr] = useState<string>();
  const load = () => api.run(id).then(setRun).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [id]);
  const active = !!run && ACTIVE.includes(run.status);
  usePolling(load, 2000, active);

  if (err) return <Result status="404" title="运行不存在" subTitle={err} />;
  if (!run) return <Card loading />;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={<Space>运行 #{run.id}<StatusTag status={run.status} />
          {run.cancel_requested && active && <Tag color="red">取消中</Tag>}</Space>}
        extra={<Space>
          {run.resumable && <Button type="primary" icon={<PlayCircleOutlined />}
            onClick={() => api.resumeRun(run.id).then(load).then(() => message.success(run.has_checkpoint ? "已重新排队，从断点接着采" : "已重新排队"))
              .catch((e) => message.error(e.message))}>继续</Button>}
          {(active || run.status === "paused") && (
            <Popconfirm title={run.status === "paused" ? "停止后不再自动继续（断点保留，之后还能手动继续）" : "确定停止这次运行？已采到的会保留，之后可以从断点继续"}
              onConfirm={() => api.cancelRun(run.id).then(load).then(() => message.info(run.status === "paused" ? "已停止" : "已发送停止"))}>
              <Button danger icon={<StopOutlined />}>停止</Button>
            </Popconfirm>)}
          {run.has_checkpoint && !active && (
            <Popconfirm title="放弃断点？下次运行这个任务会从头开始一轮（已采到的数据不删）"
              onConfirm={() => api.discardCheckpoint(run.id).then(load).then(() => message.success("已放弃断点"))}>
              <Button icon={<DeleteOutlined />}>放弃断点</Button>
            </Popconfirm>)}
        </Space>}>
        {run.resumable && (
          <Alert type="info" showIcon style={{ marginBottom: 16 }}
            message={run.status === "paused" ? "已暂停：带着断点等账号恢复" : "这次没跑完，断点已保存"}
            description={run.status === "paused"
              ? "额度用完的，明天 0 点自动继续；账号失效的，重新扫码登录后自动继续。也可以现在点「继续」，或者再次运行这个任务（都会接着这一轮采，不会从头来）。"
              : "点「继续」，或者再次运行这个任务（手动或定时），都会接着这一轮从断点采，不会从头来。想重新开始一轮，先点「放弃断点」。"} />
        )}
        {run.error_type && (
          <Alert type={run.status === "paused" ? "warning" : "error"} showIcon style={{ marginBottom: 16 }}
            message={`${ERROR_TYPE[run.error_type] ?? run.error_type}（${run.error_type}）`}
            description={<Typography.Paragraph style={{ margin: 0, whiteSpace: "pre-wrap" }}>{run.error}</Typography.Paragraph>} />
        )}
        <Descriptions column={{ xs: 1, sm: 2, lg: 4 }} size="small">
          <Descriptions.Item label="任务"><Link to={`/runs?task_id=${run.task_id}`}>{run.task_name ?? run.task_id}</Link></Descriptions.Item>
          <Descriptions.Item label="插件"><Tag color="blue">{run.plugin}</Tag></Descriptions.Item>
          <Descriptions.Item label="触发">{run.trigger === "cron" ? "定时" : run.trigger === "probe" ? "控件探查" : run.trigger === "account" ? "账号检查 / 扫码登录" : "手动"}</Descriptions.Item>
          <Descriptions.Item label="节点">{run.node_name ?? "-"}{run.pinned_node_name && <Typography.Text type="secondary">（指定 {run.pinned_node_name}）</Typography.Text>}</Descriptions.Item>
          <Descriptions.Item label="结果数"><Link to={`/results?run_id=${run.id}`}>{run.live_count}</Link></Descriptions.Item>
          <Descriptions.Item label="变化"><ChangeStats stats={run.live_stats} /></Descriptions.Item>
          <Descriptions.Item label="创建">{fmt(run.created_at)}</Descriptions.Item>
          <Descriptions.Item label="开始">{fmt(run.started_at)}</Descriptions.Item>
          <Descriptions.Item label="结束">{fmt(run.finished_at)}</Descriptions.Item>
          <Descriptions.Item label="告警">{run.alert_count
            ? <Link to={`/alerts?run_id=${run.id}`}><Typography.Text type="warning">{run.alert_count} 条 →</Typography.Text></Link>
            : <Typography.Text type="secondary">无</Typography.Text>}</Descriptions.Item>
        </Descriptions>
      </Card>

      {run.status === "waiting_human" && !run.qrcode_url && (
        <Alert type="warning" showIcon message={`等待人工处理：${run.human_message ?? ""}`} />)}
      {active && <LivePanel runId={run.id} waiting={run.status === "waiting_human"} />}

      {run.status === "waiting_human" && run.qrcode_url && (
        <Card title={<Space><QrcodeOutlined />需要人工处理</Space>} style={{ borderColor: "#faad14" }}>
          <Row gutter={24} align="middle">
            {run.qrcode_url && (
              <Col><div style={{ padding: 12, border: "1px dashed #faad14", borderRadius: 8, background: "var(--ch-warn-bg)" }}>
                <Image src={run.qrcode_url} width={220} height={220} preview={false} style={{ imageRendering: "pixelated" }} />
              </div></Col>)}
            <Col flex="auto">
              <Typography.Title level={4} style={{ marginTop: 0 }}>{run.human_message ?? "请处理"}</Typography.Title>
              <Typography.Paragraph type="secondary">
                二维码过期会自动刷新，本页每 2 秒更新一次。扫码成功后任务自动继续。
              </Typography.Paragraph>
            </Col>
          </Row>
        </Card>
      )}

      <Row gutter={16}>
        <Col xs={24} xl={16}><LogView runId={run.id} active={active} /></Col>
        <Col xs={24} xl={8}>
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Card title="参数" size="small">
              <pre style={{ margin: 0, fontSize: 12, whiteSpace: "pre-wrap" }}>{JSON.stringify(run.params, null, 2)}</pre>
            </Card>
            <Card title="附件" size="small">
              {run.artifacts.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无" /> :
                <Space direction="vertical">{run.artifacts.map((a) => (
                  <a key={a.id} href={a.url} target="_blank" rel="noreferrer"><FileOutlined /> <Tag>{a.kind}</Tag>{a.filename}</a>))}
                </Space>}
            </Card>
          </Space>
        </Col>
      </Row>

      {run.kind === "probe" || run.kind === "account" ? <ProbeOutput run={run} /> : <RunChangesCard run={run} />}

      {run.kind !== "probe" && run.kind !== "account" && <RunResultsCard run={run} />}

      <Card title="执行尝试" size="small">
        <Table rowKey="id" size="small" pagination={false} dataSource={run.attempts} scroll={{ x: 800 }}
          locale={{ emptyText: "等待节点领取…" }}
          columns={[
            { title: "#", dataIndex: "attempt_no", width: 50 },
            { title: "节点", dataIndex: "node_name" },
            { title: "账号", dataIndex: "profile", render: (p) => p ?? "-" },
            { title: "状态", dataIndex: "status", render: (s) => <StatusTag status={s} /> },
            { title: "开始", dataIndex: "started_at", render: (v) => fmt(v) },
            { title: "结束", dataIndex: "finished_at", render: (v) => fmt(v) },
            { title: "租约到期", render: (_, a) => a.status === "running" ? fmt(a.lease_expires_at) : "-" },
            { title: "错误", render: (_, a) => a.error_type ? <Typography.Text type="danger">[{a.error_type}] {a.error}</Typography.Text> : "-" },
          ]} />
      </Card>
    </Space>
  );
}
