import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button, Card, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, PluginMeta, Run, Task } from "../api";
import { ChangeStats, ERROR_TYPE, fmt, STATUS, StatusTag, TimeRange, usePolling } from "../common";

export default function Runs() {
  const [sp, setSp] = useSearchParams();
  const status = sp.get("status") ?? undefined;
  const taskId = sp.get("task_id") ? Number(sp.get("task_id")) : undefined;
  const kind = sp.get("kind") ?? "collect";
  const plugin = sp.get("plugin") ?? undefined;
  const start = sp.get("start") ?? undefined, end = sp.get("end") ?? undefined;
  const [tasks, setTasks] = useState<Task[]>([]);
  const [plugins, setPlugins] = useState<Record<string, PluginMeta>>({});
  useEffect(() => { api.tasks().then(setTasks).catch(() => {}); api.plugins().then(setPlugins).catch(() => {}); }, []);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: Run[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);

  const load = (quiet = false) => {
    if (!quiet) setLoading(true);
    api.runs({ status, task_id: taskId, kind, plugin, start, end, page, size: 20 }).then(setData).finally(() => setLoading(false));
  };
  useEffect(() => load(), [status, taskId, page, kind, plugin, start, end]);
  usePolling(() => load(true), 4000);

  const setFilter = (k: string | Record<string, string | undefined>, v?: string) => {
    const n = new URLSearchParams(sp);
    for (const [kk, vv] of Object.entries(typeof k === "string" ? { [k]: v } : k)) { if (vv) n.set(kk, vv); else n.delete(kk); }
    setSp(n);
    setPage(1);
  };
  const filtered = !!(status || taskId || plugin || start || end || kind !== "collect");
  const pluginTitle = (p: string) => (plugins[p]?.title ?? p).replace(/（.*）$/, "");

  return (
    <Card title="运行记录" extra={<Button icon={<ReloadOutlined />} onClick={() => load()}>刷新</Button>}>
      <Space wrap style={{ marginBottom: 16 }}>
        <Select style={{ width: 120 }} value={kind} onChange={(v) => setFilter("kind", v === "collect" ? undefined : v)}
          options={[{ value: "collect", label: "采集运行" }, { value: "probe", label: "控件探查" }, { value: "account", label: "账号检查" }, { value: "all", label: "全部" }]} />
        <Select allowClear showSearch optionFilterProp="label" placeholder="任务" style={{ width: 220 }}
          value={taskId} onChange={(v?: number) => setFilter("task_id", v ? String(v) : undefined)}
          options={[...tasks.map((t) => ({ value: t.id, label: `#${t.id} ${t.name}` })),
                    ...(taskId && !tasks.some((t) => t.id === taskId) ? [{ value: taskId, label: `任务 #${taskId}` }] : [])]} />
        <Select allowClear showSearch optionFilterProp="label" placeholder="插件" style={{ width: 180 }}
          value={plugin} onChange={(v) => setFilter("plugin", v)}
          options={Object.keys(plugins).map((p) => ({ value: p, label: pluginTitle(p) }))} />
        <Select allowClear placeholder="状态" style={{ width: 120 }} value={status}
          onChange={(v) => setFilter("status", v)}
          options={Object.entries(STATUS).filter(([k]) => k !== "expired").map(([k, v]) => ({ value: k, label: v.text }))} />
        <TimeRange value={[start, end]} placeholder={["创建时间从", "到"]}
          onChange={([a, b]) => setFilter({ start: a, end: b })} />
        {filtered && <Button type="link" onClick={() => { setSp(new URLSearchParams()); setPage(1); }}>清空筛选</Button>}
      </Space>
      <Table rowKey="id" loading={loading} dataSource={data.items} scroll={{ x: 1000 }}
        pagination={{ current: page, total: data.total, pageSize: 20, onChange: setPage, showTotal: (t) => `共 ${t} 条` }}
        columns={[
          { title: "运行", dataIndex: "id", width: 80, render: (id) => <Link to={`/runs/${id}`}>#{id}</Link> },
          { title: "任务", dataIndex: "task_name", render: (v, r) => <Link to={`/runs?task_id=${r.task_id}`}>{v ?? `#${r.task_id}`}</Link> },
          { title: "插件", dataIndex: "plugin", render: (p) => <Tooltip title={p}><Tag>{pluginTitle(p)}</Tag></Tooltip> },
          { title: "触发", dataIndex: "trigger", render: (t) => t === "cron" ? <Tag color="purple">定时</Tag> : t === "probe" ? <Tag color="geekblue">探查</Tag> : t === "account" ? <Tag color="cyan">账号</Tag> : <Tag>手动</Tag> },
          { title: "节点", render: (_, r) => r.node_name ?? (r.pinned_node_name ? <Typography.Text type="secondary">等待 {r.pinned_node_name}</Typography.Text> : "-") },
          { title: "状态", dataIndex: "status", render: (s, r) => (
            <Space direction="vertical" size={0}>
              <Space size={4}><StatusTag status={s} />{r.resumable && <Tooltip title="断点已保存：点进去「继续」，或再次运行任务都会接着采"><Tag color="blue">可继续</Tag></Tooltip>}</Space>
              {r.error_type && <Tooltip title={r.error}><Typography.Text type="danger" style={{ fontSize: 12 }}>
                {ERROR_TYPE[r.error_type] ?? r.error_type}</Typography.Text></Tooltip>}
            </Space>) },
          { title: "结果数", dataIndex: "item_count", render: (n, r) => <Link to={`/results?run_id=${r.id}`}>{n}</Link> },
          { title: "变化", render: (_, r) => <ChangeStats stats={r.stats} /> },
          { title: "创建时间", dataIndex: "created_at", render: (v) => fmt(v) },
          { title: "结束时间", dataIndex: "finished_at", render: (v) => fmt(v) },
        ]} />
    </Card>
  );
}
