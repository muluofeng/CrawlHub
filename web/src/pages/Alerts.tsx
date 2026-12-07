// 告警记录：运行中调第三方平台时出的问题（被拦截、验证码、接口异常、签名失效、额度用完、进程崩溃……），按类型、平台、账号排查。
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { App, Button, Card, Input, Popconfirm, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import { ReloadOutlined, WarningOutlined } from "@ant-design/icons";
import { AlertRow, AlertSummary, api } from "../api";
import { expandIcon, fmt, fromNow } from "../common";

const RANGES = [
  { value: 1, label: "最近 1 小时" }, { value: 24, label: "最近 24 小时" }, { value: 24 * 7, label: "最近 7 天" },
  { value: 0, label: "全部" },
];
const PLATFORMS = [{ value: "douyin", label: "抖音" }, { value: "xhs", label: "小红书" }, { value: "zhihu", label: "知乎" },
  { value: "bili", label: "B站" }, { value: "weibo", label: "微博" }, { value: "wechat", label: "微信公众号" }];
// 偏「平台在拦你」的类型标橙，偏「程序 / 环境出错」的标红，其余灰
const CAT_COLOR: Record<string, string> = {
  forbidden: "orange", captcha: "orange", circuit: "red", sign_invalid: "volcano", daily_limit: "gold", need_login: "purple",
  no_account: "purple", account: "purple", fetch_error: "blue", not_found: "default",
  network: "red", timeout: "red", crash: "red", lease_expired: "red", error: "red",
};

export default function Alerts() {
  const { message } = App.useApp();
  const [sp, setSp] = useSearchParams();
  const runId = sp.get("run_id") ? Number(sp.get("run_id")) : undefined;
  const taskId = sp.get("task_id") ? Number(sp.get("task_id")) : undefined;
  const [hours, setHours] = useState<number>(runId || taskId ? 0 : 24);
  const [level, setLevel] = useState<string>();
  const [category, setCategory] = useState<string>();
  const [platform, setPlatform] = useState<string>();
  const [kw, setKw] = useState<string>();
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<AlertRow[]>([]);
  const [total, setTotal] = useState(0);
  const [sum, setSum] = useState<AlertSummary>();
  const [loading, setLoading] = useState(false);

  const filters = { hours: hours || undefined, platform, run_id: runId, task_id: taskId };
  const load = () => {
    setLoading(true);
    Promise.all([
      api.alerts({ ...filters, level, category, kw, page, size: 50 }),
      api.alertSummary(filters),
    ]).then(([p, s]) => { setRows(p.items); setTotal(p.total); setSum(s); }).finally(() => setLoading(false));
  };
  useEffect(load, [hours, level, category, platform, kw, page, runId, taskId]);

  const cats = Object.entries(sum?.by_category ?? {}).sort((a, b) => b[1] - a[1]);
  return (
    <Card title={<Space><WarningOutlined />告警记录
      <Typography.Text type="secondary" style={{ fontWeight: 400 }}>
        运行中调平台接口时出的问题，保留 {sum?.retention_days ?? "-"} 天（在「系统设置」里改）</Typography.Text></Space>}
      extra={<Space>
        <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
        <Popconfirm title="清空全部告警记录？" onConfirm={() => api.clearAlerts().then((r) => { message.success(`已清空 ${r.deleted} 条`); load(); })}>
          <Button danger>清空</Button></Popconfirm>
      </Space>}>
      {(runId || taskId) && <Space style={{ marginBottom: 12 }}>
        <Tag closable onClose={() => setSp({})} color="blue">{runId ? `只看运行 #${runId}` : `只看任务 #${taskId}`}</Tag>
      </Space>}
      <Space wrap style={{ marginBottom: 12 }}>
        <Select style={{ width: 130 }} value={hours} options={RANGES} onChange={(v) => { setHours(v); setPage(1); }} />
        <Select style={{ width: 110 }} allowClear placeholder="平台" value={platform} options={PLATFORMS}
          onChange={(v) => { setPlatform(v); setPage(1); }} />
        <Select style={{ width: 110 }} allowClear placeholder="级别" value={level}
          options={[{ value: "error", label: "错误" }, { value: "warning", label: "警告" }]} onChange={(v) => { setLevel(v); setPage(1); }} />
        <Select style={{ width: 170 }} allowClear placeholder="类型" value={category}
          options={Object.entries(sum?.categories ?? {}).map(([value, label]) => ({ value, label }))}
          onChange={(v) => { setCategory(v); setPage(1); }} />
        <Input.Search style={{ width: 220 }} allowClear placeholder="搜内容" onSearch={(v) => { setKw(v || undefined); setPage(1); }} />
      </Space>
      <Space wrap size={[6, 6]} style={{ marginBottom: 12 }}>
        <Typography.Text type="secondary">按类型：</Typography.Text>
        {cats.length === 0 && <Typography.Text type="secondary">这段时间没有告警</Typography.Text>}
        {cats.map(([c, n]) => (
          <Tag key={c} color={category === c ? "blue" : CAT_COLOR[c]} style={{ cursor: "pointer" }}
            onClick={() => { setCategory(category === c ? undefined : c); setPage(1); }}>
            {sum?.categories[c] ?? c} {n}</Tag>))}
        {sum && (sum.levels.error > 0 || sum.levels.warning > 0) &&
          <Typography.Text type="secondary">（错误 {sum.levels.error}，警告 {sum.levels.warning}）</Typography.Text>}
      </Space>
      <Table rowKey="id" size="small" loading={loading} dataSource={rows} scroll={{ x: 1000 }}
        pagination={{ current: page, pageSize: 50, total, showSizeChanger: false, onChange: setPage,
          showTotal: (t) => `共 ${t} 条` }}
        expandable={{ expandIcon,
          rowExpandable: (a) => !!a.detail && Object.keys(a.detail).length > 0,
          expandedRowRender: (a) => (
            <Space direction="vertical" size={2} style={{ width: "100%" }}>
              {Object.entries(a.detail ?? {}).map(([k, v]) => (
                <Typography.Text key={k} style={{ fontSize: 12, wordBreak: "break-all" }}>
                  <Typography.Text type="secondary">{k}：</Typography.Text>
                  {k === "screenshot" && typeof v === "string" ? <a href={v} target="_blank" rel="noreferrer">查看截图</a> : String(v)}
                </Typography.Text>))}
            </Space>),
        }}
        columns={[
          { title: "时间", dataIndex: "created_at", width: 120,
            render: (v) => <Tooltip title={fmt(v)}>{fromNow(v)}</Tooltip> },
          { title: "类型", width: 150, render: (_, a) => <Space size={4}>
              {a.level === "error" ? <Tag color="red">错误</Tag> : <Tag color="gold">警告</Tag>}
              <Tag color={CAT_COLOR[a.category]}>{a.category_text}</Tag></Space> },
          { title: "平台 / 账号", width: 130, render: (_, a) => a.platform
              ? <Space direction="vertical" size={0}><span>{a.platform_title}</span>
                  {a.profile && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{a.profile}</Typography.Text>}</Space>
              : <Typography.Text type="secondary">{a.plugin ?? "-"}</Typography.Text> },
          { title: "内容", render: (_, a) => <Typography.Paragraph style={{ margin: 0, whiteSpace: "pre-wrap" }}
              ellipsis={{ rows: 3, expandable: true, symbol: "展开" }}>{a.message.trim()}</Typography.Paragraph> },
          { title: "运行", width: 150, render: (_, a) => a.run_id
              ? <Space direction="vertical" size={0}><Link to={`/runs/${a.run_id}`}>#{a.run_id}</Link>
                  {a.task_name && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{a.task_name}</Typography.Text>}</Space>
              : "-" },
          { title: "节点", width: 100, render: (_, a) => a.node_name ?? "-" },
        ]} />
    </Card>
  );
}
