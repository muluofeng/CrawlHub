// 插件管理：总览、启停、各节点版本、插件包上传、下发到指定节点、部署记录
import { useEffect, useMemo, useState } from "react";
import {
  Alert, App, Button, Card, Checkbox, Empty, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tabs, Tag,
  Tooltip, Typography, Upload,
} from "antd";
import { CloudUploadOutlined, DownloadOutlined, InboxOutlined, ReloadOutlined, SendOutlined } from "@ant-design/icons";
import { api, ManagedPlugin, PluginDeploy, PluginOverview, PluginPackage, RemoteMode } from "../api";
import { expandIcon, CAP_LABEL, fmt, SLOT_LABEL, usePolling, zhName } from "../common";

const DEPLOY_STATUS: Record<string, { text: string; color: string }> = {
  pending: { text: "待领取", color: "default" },
  installing: { text: "安装中", color: "processing" },
  waiting: { text: "等运行结束", color: "warning" },
  installed: { text: "已安装", color: "success" },
  failed: { text: "失败", color: "error" },
  cancelled: { text: "已取消", color: "default" },
};
const REMOTE: Record<RemoteMode, { text: string; color: string; tip: string }> = {
  off: { text: "未开启远程插件", color: "default", tip: "这台节点不接受下发：在它的 agent/.env 里设置 CRAWLHUB_AGENT_REMOTE_PLUGINS=update 或 all，并重启 Agent" },
  update: { text: "可更新已有插件", color: "blue", tip: "只能更新这台节点上已有的插件" },
  all: { text: "可安装任意插件", color: "purple", tip: "可以更新已有插件，也可以安装新插件" },
};
const kb = (n: number) => (n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`);

function DeployStatusTag({ d }: { d: PluginDeploy }) {
  const s = DEPLOY_STATUS[d.status] ?? { text: d.status, color: "default" };
  return <Tag color={s.color}>{s.text}</Tag>;
}

/** 下发：选插件包版本和目标节点 */
function DeployModal({ open, plugin, pkgId, overview, onClose, onDone }: {
  open: boolean; plugin?: ManagedPlugin; pkgId?: number; overview?: PluginOverview;
  onClose: () => void; onDone: () => void;
}) {
  const { message } = App.useApp();
  const [pid, setPid] = useState<number>();
  const [nodeIds, setNodeIds] = useState<number[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) { setPid(pkgId ?? plugin?.packages[0]?.id); setNodeIds([]); } }, [open, pkgId, plugin?.name]);
  const pkg = plugin?.packages.find((p) => p.id === pid);
  const nodes = overview?.nodes ?? [];
  const blocked = (n: (typeof nodes)[number]) =>
    n.remote === "off" ? REMOTE.off.tip :
      n.remote === "update" && !n.plugins[plugin?.name ?? ""] ? "这台节点只允许更新已有插件，而它没有装这个插件" : undefined;
  const submit = async () => {
    if (!pid || nodeIds.length === 0) return;
    setSaving(true);
    try {
      await api.deployPlugin(pid, nodeIds);
      message.success(`已下发到 ${nodeIds.length} 台节点，节点心跳时（约 10 秒内）开始安装`);
      onDone();
    } catch (e: any) { message.error(e.message); } finally { setSaving(false); }
  };
  return (
    <Modal title={`下发插件：${plugin?.title ?? ""}`} open={open} onCancel={onClose} onOk={submit} okText="下发"
      okButtonProps={{ disabled: !pid || nodeIds.length === 0, loading: saving }} width={600} destroyOnClose>
      {!plugin?.packages.length ? <Alert type="warning" showIcon message="这个插件还没有上传过插件包，请先上传" /> : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <div>
            <Typography.Text strong>插件包版本</Typography.Text>
            <Select style={{ width: "100%", marginTop: 6 }} value={pid} onChange={setPid}
              options={plugin.packages.map((p) => ({
                value: p.id, label: <span>v{p.version}<Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                  {fmt(p.created_at)} · {p.sha256.slice(0, 8)}{p.note ? ` · ${p.note}` : ""}</Typography.Text></span>,
              }))} />
          </div>
          <div>
            <Typography.Text strong>目标节点</Typography.Text>
            <div style={{ marginTop: 6 }}>
              {nodes.map((n) => {
                const why = blocked(n);
                const cur = n.plugins[plugin.name];
                return (
                  <div key={n.id} style={{ padding: "6px 0", borderBottom: "1px solid #f0f0f0" }}>
                    <Tooltip title={why}>
                      <Checkbox disabled={!!why} checked={nodeIds.includes(n.id)}
                        onChange={(e) => setNodeIds((ids) => e.target.checked ? [...ids, n.id] : ids.filter((x) => x !== n.id))}>
                        <Space size={6} wrap>
                          <span>{n.name}</span>
                          {n.online ? <Tag color="green">在线</Tag> : <Tag>离线（上线后安装）</Tag>}
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            当前 {cur ? `v${cur}` : "未安装"}{pkg && cur === pkg.version ? "（已是这个版本）" : ""}</Typography.Text>
                          <Tag color={REMOTE[n.remote].color}>{REMOTE[n.remote].text}</Tag>
                        </Space>
                      </Checkbox>
                    </Tooltip>
                  </div>);
              })}
            </div>
          </div>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: 0 }}>
            节点下载后会先核对 sha256、在子进程里试导入，通过了才替换插件目录，旧版本留在 agent/plugins/.backup。
            节点正在跑这个插件时会等运行结束再装。不用重启 Agent，下一次运行就用新版本。
          </Typography.Paragraph>
        </Space>)}
    </Modal>
  );
}

/** 上传插件包 */
function UploadModal({ open, onClose, onUploaded }: {
  open: boolean; onClose: () => void; onUploaded: (p: PluginPackage) => void;
}) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File>();
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string>();
  useEffect(() => { if (open) { setFile(undefined); setNote(""); setErr(undefined); } }, [open]);
  const submit = async () => {
    if (!file) return;
    setSaving(true);
    setErr(undefined);
    try {
      const p = await api.uploadPlugin(file, note);
      message.success(`已上传 ${p.name} v${p.version}`);
      onUploaded(p);
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  };
  return (
    <Modal title="上传插件包" open={open} onCancel={onClose} onOk={submit} okText="上传"
      okButtonProps={{ disabled: !file, loading: saving }} destroyOnClose>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Upload.Dragger accept=".zip" maxCount={1} beforeUpload={(f) => { setFile(f); return false; }}
          onRemove={() => setFile(undefined)} fileList={file ? [{ uid: "1", name: file.name, status: "done" } as any] : []}>
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">点击或拖入插件 zip</p>
          <p className="ant-upload-hint">把插件目录整个打包，如 <code>cd agent/plugins && zip -r echo.zip echo</code>；
            插件名和版本从 plugin.py 的 META 读取，发新版本前先把 META.version 改大</p>
        </Upload.Dragger>
        <Input placeholder="更新说明（可选），如：修复歌词为空" value={note} onChange={(e) => setNote(e.target.value)} maxLength={255} />
        {err && <Alert type="error" showIcon message="上传失败" description={err} />}
      </Space>
    </Modal>
  );
}

function DeployTable({ rows, onChanged }: { rows: PluginDeploy[]; onChanged: () => void }) {
  const { message } = App.useApp();
  return (
    <Table rowKey="id" size="small" dataSource={rows} pagination={rows.length > 10 ? { pageSize: 10 } : false}
      locale={{ emptyText: "还没有部署记录" }}
      columns={[
        { title: "#", dataIndex: "id", width: 60 },
        { title: "插件", dataIndex: "name", width: 130 },
        { title: "节点", dataIndex: "node_name", width: 120 },
        { title: "版本", width: 150, render: (_, d) => <span>{d.prev_version ? `v${d.prev_version} → ` : ""}v{d.version}</span> },
        { title: "状态", width: 110, render: (_, d) => <DeployStatusTag d={d} /> },
        { title: "说明", dataIndex: "message", render: (m) => m ? <Typography.Paragraph style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12 }}
            ellipsis={{ rows: 3, expandable: true }}>{m}</Typography.Paragraph> : "-" },
        { title: "时间", width: 130, render: (_, d) => fmt(d.finished_at ?? d.updated_at) },
        { title: "", width: 70, render: (_, d) => ["pending", "waiting"].includes(d.status) && (
          <Button size="small" type="link" onClick={() => api.cancelDeploy(d.id).then(onChanged).catch((e) => message.error(e.message))}>取消</Button>) },
      ]} />
  );
}

function PluginDetail({ p, onDeploy, onChanged }: { p: ManagedPlugin; onDeploy: (pkgId?: number) => void; onChanged: () => void }) {
  const { message } = App.useApp();
  const [deploys, setDeploys] = useState<PluginDeploy[]>([]);
  const load = () => api.deploys(p.name).then(setDeploys);
  useEffect(() => { load(); }, [p.name, p.active_deploys, p.versions.join()]);
  return (
    <Tabs size="small" items={[
      { key: "nodes", label: `节点与版本（${p.nodes.length}）`, children: (
        <Table rowKey="id" size="small" pagination={false} dataSource={p.nodes}
          locale={{ emptyText: "还没有节点装这个插件" }}
          columns={[
            { title: "节点", dataIndex: "name" },
            { title: "在线", dataIndex: "online", render: (o) => o ? <Tag color="green">在线</Tag> : <Tag>离线</Tag> },
            { title: "版本", dataIndex: "version", render: (v) => <Tag color={p.version_mismatch && v !== p.packages[0]?.version ? "orange" : "default"}>v{v}</Tag> },
            { title: "远程插件", dataIndex: "remote", render: (r: RemoteMode) => <Tooltip title={REMOTE[r].tip}><Tag color={REMOTE[r].color}>{REMOTE[r].text}</Tag></Tooltip> },
          ]} />) },
      { key: "params", label: `参数（${Object.keys(p.params).length}）`, children: (
        <Table rowKey="key" size="small" pagination={false}
          dataSource={Object.entries(p.params).map(([key, v]) => ({ key, ...v }))}
          locale={{ emptyText: "没有参数" }}
          columns={[
            { title: "名称", render: (_, r) => zhName(r.key, r) },
            { title: "字段名", dataIndex: "key", render: (k) => <Typography.Text code>{k}</Typography.Text> },
            { title: "默认值", dataIndex: "default", render: (d) => <Typography.Text type="secondary">{JSON.stringify(d)}</Typography.Text> },
            { title: "必填", dataIndex: "required", width: 60, render: (r) => r ? "是" : "" },
            { title: "说明", dataIndex: "desc" },
          ]} />) },
      { key: "packages", label: `插件包（${p.packages.length}）`, children: (
        <Table rowKey="id" size="small" pagination={false} dataSource={p.packages}
          locale={{ emptyText: "还没有上传过插件包" }}
          columns={[
            { title: "版本", dataIndex: "version", render: (v) => <Tag color="blue">v{v}</Tag> },
            { title: "说明", dataIndex: "note", render: (n) => n ?? "-" },
            { title: "sha256", dataIndex: "sha256", render: (h) => <Tooltip title={h}><Typography.Text code>{h.slice(0, 12)}</Typography.Text></Tooltip> },
            { title: "大小", dataIndex: "size", render: kb },
            { title: "上传时间", dataIndex: "created_at", render: (v) => fmt(v) },
            { title: "", width: 200, render: (_, k) => (
              <Space size={0}>
                <Button size="small" type="link" icon={<SendOutlined />} onClick={() => onDeploy(k.id)}>下发</Button>
                <Button size="small" type="link" icon={<DownloadOutlined />} href={api.packageUrl(k.id)}>下载</Button>
                <Popconfirm title={`删除插件包 v${k.version}？已装到节点上的不受影响`}
                  onConfirm={() => api.deletePackage(k.id).then(onChanged).catch((e) => message.error(e.message))}>
                  <Button size="small" type="link" danger>删除</Button>
                </Popconfirm>
              </Space>) },
          ]} />) },
      { key: "deploys", label: "部署记录", children: <DeployTable rows={deploys} onChanged={() => { load(); onChanged(); }} /> },
    ]} />
  );
}

export default function Plugins() {
  const { message } = App.useApp();
  const [data, setData] = useState<PluginOverview>();
  const [recent, setRecent] = useState<PluginDeploy[]>([]);
  const [loading, setLoading] = useState(false);
  const [upload, setUpload] = useState(false);
  const [deploy, setDeploy] = useState<{ plugin?: ManagedPlugin; pkgId?: number }>();
  const load = () => {
    setLoading(true);
    return Promise.all([api.pluginOverview(), api.deploys()])
      .then(([o, d]) => { setData(o); setRecent(d); }).finally(() => setLoading(false));
  };
  useEffect(() => { load(); }, []);
  const active = recent.some((d) => ["pending", "installing", "waiting"].includes(d.status));
  usePolling(() => Promise.all([api.pluginOverview(), api.deploys()]).then(([o, d]) => { setData(o); setRecent(d); }), 3000, active);
  const remoteOn = useMemo(() => (data?.nodes ?? []).filter((n) => n.remote !== "off").length, [data]);
  const [tab, setTab] = useState<"external" | "internal">(() => {
    try { return (localStorage.getItem("plugins.tab") as "external" | "internal") || "external"; } catch { return "external"; }
  });
  useEffect(() => { try { localStorage.setItem("plugins.tab", tab); } catch { /* 无痕模式等 */ } }, [tab]);
  const catOf = (p: ManagedPlugin) => p.category ?? "internal";
  const shown = (data?.plugins ?? []).filter((p) => catOf(p) === tab);
  const counts = { external: (data?.plugins ?? []).filter((p) => catOf(p) === "external").length,
                   internal: (data?.plugins ?? []).filter((p) => catOf(p) === "internal").length };

  const toggle = (p: ManagedPlugin, enabled: boolean) =>
    api.togglePlugin(p.name, enabled).then(() => { message.success(enabled ? `已启用 ${p.title}` : `已停用 ${p.title}`); load(); })
      .catch((e) => message.error(e.message));

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card title={<Space>插件<Typography.Text type="secondary" style={{ fontWeight: 400 }}>共 {data?.plugins.length ?? 0} 个</Typography.Text></Space>}
        extra={<Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<CloudUploadOutlined />} onClick={() => setUpload(true)}>上传插件包</Button>
        </Space>}>
        <Alert type="info" showIcon style={{ marginBottom: 8, padding: "8px 12px" }}
          message={<span>插件随 Agent 发布；改了插件代码后，可以在这里上传新版本、下发到指定节点，不用重启 Agent。
            节点要先在 agent/.env 里开启 <Typography.Text code>CRAWLHUB_AGENT_REMOTE_PLUGINS=update</Typography.Text>（只更新已有插件）
            或 <Typography.Text code>all</Typography.Text> 才接受下发（默认关闭，当前 {data?.nodes.length ?? 0} 台节点里已开启 {remoteOn} 台）。
            停用插件后不能新建任务，也不会再触发运行。</span>} />
        <Tabs activeKey={tab} onChange={(k) => setTab(k as "external" | "internal")} items={[
          { key: "external", label: <Tooltip title="采集第三方平台（抖音、小红书、知乎等），要用平台账号">外部 · 平台采集 {counts.external}</Tooltip> },
          { key: "internal", label: <Tooltip title="内置工具、本机应用自动化、测试用插件">内部 · 工具和测试 {counts.internal}</Tooltip> },
        ]} />
        <Table rowKey="name" loading={loading} dataSource={shown} pagination={false} scroll={{ x: 1160 }}
          expandable={{ expandIcon, expandedRowRender: (p) => <PluginDetail p={p} onDeploy={(pkgId) => setDeploy({ plugin: p, pkgId })} onChanged={load} /> }}
          columns={[
            { title: "插件", width: 260, render: (_, p) => <Space direction="vertical" size={0}>
                <Space size={6}><Typography.Text strong>{p.title}</Typography.Text>
                  {p.builtin && <Tooltip title="内置插件：给控件探查 / MCP 用，不出现在新建任务里"><Tag color="purple">内置</Tag></Tooltip>}</Space>
                <Typography.Text type="secondary" style={{ fontSize: 12, fontFamily: "ui-monospace, Menlo, monospace" }}>{p.name}</Typography.Text>
              </Space> },
            { title: "版本", width: 170, render: (_, p) => p.versions.length === 0 ? <Typography.Text type="secondary">节点上没有</Typography.Text> :
                <Space size={4} wrap>
                  {p.versions.map((v) => <Tag key={v} color={p.version_mismatch ? "orange" : "default"}>v{v}</Tag>)}
                  {p.version_mismatch && <Tooltip title="各节点上的版本不一致，展开看每台节点的版本"><Typography.Text type="warning" style={{ fontSize: 12 }}>不一致</Typography.Text></Tooltip>}
                  {p.packages[0] && !p.versions.includes(p.packages[0].version) &&
                    <Tooltip title="已上传、还没下发到任何节点"><Tag color="blue">新包 v{p.packages[0].version}</Tag></Tooltip>}
                </Space> },
            { title: "节点", width: 90, render: (_, p) => {
                const on = p.nodes.filter((n) => n.online).length;
                return <Tooltip title={p.nodes.map((n) => `${n.name}${n.online ? "" : "（离线）"} v${n.version}`).join("、") || "无"}>
                  {on}/{p.nodes.length} 在线</Tooltip>; } },
            { title: "需要", width: 200, render: (_, p) => <Space size={4} wrap>
                {p.capabilities.map((c) => <Tag key={c}>{CAP_LABEL[c] ?? c}</Tag>)}
                <Tag color="blue">{SLOT_LABEL[p.slot] ?? p.slot}</Tag></Space> },
            { title: "使用情况", width: 170, render: (_, p) => <Space direction="vertical" size={0} style={{ fontSize: 12 }}>
                <span>任务 {p.task_count} 个</span>
                <span>近 7 天运行 {p.runs_7d.total} 次{p.runs_7d.failed ? <Typography.Text type="danger">（失败 {p.runs_7d.failed}）</Typography.Text> : ""}</span>
                {p.active_deploys > 0 && <Typography.Text type="warning">部署中 {p.active_deploys}</Typography.Text>}
              </Space> },
            { title: "启用", width: 80, render: (_, p) => p.enabled || p.task_count === 0 ? (
                p.enabled && p.task_count > 0
                  ? <Popconfirm title={`有 ${p.task_count} 个任务在用，停用后它们（包括定时）不会再触发运行，确定停用？`} onConfirm={() => toggle(p, false)}>
                      <Switch checked />
                    </Popconfirm>
                  : <Switch checked={p.enabled} onChange={(v) => toggle(p, v)} />)
                : <Switch checked={false} onChange={() => toggle(p, true)} /> },
            { title: "", width: 90, render: (_, p) => <Button size="small" icon={<SendOutlined />}
                disabled={!p.packages.length} onClick={() => setDeploy({ plugin: p })}>下发</Button> },
          ]} />
      </Card>

      <Card title="最近部署" size="small">
        {recent.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有下发过插件" /> :
          <DeployTable rows={recent} onChanged={load} />}
      </Card>

      <UploadModal open={upload} onClose={() => setUpload(false)} onUploaded={(pkg) => {
        setUpload(false);
        load().then(() => api.pluginOverview().then((o) => {
          setData(o);
          const p = o.plugins.find((x) => x.name === pkg.name);
          if (p) setDeploy({ plugin: p, pkgId: pkg.id });      // 上传完直接进入下发
        }));
      }} />
      <DeployModal open={!!deploy} plugin={deploy?.plugin} pkgId={deploy?.pkgId} overview={data}
        onClose={() => setDeploy(undefined)} onDone={() => { setDeploy(undefined); load(); }} />
    </Space>
  );
}
