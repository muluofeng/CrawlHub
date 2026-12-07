import { useEffect, useState } from "react";
import { Alert, App, Badge, Button, Card, Form, Input, Modal, Popconfirm, Popover, Space, Switch, Table, Tag, Tooltip, Typography } from "antd";
import { DeleteOutlined, KeyOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, NodeInfo } from "../api";
import { fromNow, usePolling } from "../common";

const CAP_LABEL: Record<string, string> = {
  browser: "浏览器", nodejs: "Node.js", desktop_ax: "桌面 AX", desktop_ax_untrusted: "AX 未授权", desktop_uia: "Windows 控件",
  "os:darwin": "macOS", "os:linux": "Linux", "os:win32": "Windows", no_cjk_fonts: "缺中文字体",
};
const CAP_TIP: Record<string, string> = {
  no_cjk_fonts: "浏览器里的中文会显示成方框，验证码画面看不清。Debian/Ubuntu：sudo apt install fonts-noto-cjk，装完重启节点",
  desktop_ax_untrusted: "在 Mac「系统设置 → 隐私与安全性 → 辅助功能」里给终端 / Python 授权",
};

const PLUGIN_PREVIEW = 3;   // 表格里直接显示几个插件，其余收进「+N」

/** 插件列：只露前几个，其余悬停 / 点击「+N」查看，避免一行十几个标签把行撑得很高 */
function PluginTags({ plugins }: { plugins: string[] }) {
  if (!plugins?.length) return <Typography.Text type="secondary">-</Typography.Text>;
  const shown = plugins.slice(0, PLUGIN_PREVIEW);
  const rest = plugins.length - shown.length;
  const all = <Space size={[0, 6]} wrap style={{ maxWidth: 360 }}>
    {plugins.map((p) => <Tag key={p} color="blue">{p}</Tag>)}</Space>;
  return <Space size={[0, 4]} wrap>
    {shown.map((p) => <Tag key={p} color="blue">{p}</Tag>)}
    {rest > 0 && <Popover title={`共 ${plugins.length} 个插件`} content={all} trigger={["hover", "click"]}>
      <Tag style={{ cursor: "pointer" }}>+{rest}</Tag></Popover>}
  </Space>;
}

export default function Nodes() {
  const { message } = App.useApp();
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [token, setToken] = useState<{ name: string; token: string }>();
  const [form] = Form.useForm();

  const load = () => { setLoading(true); api.nodes().then(setNodes).finally(() => setLoading(false)); };
  useEffect(load, []);
  usePolling(() => api.nodes().then(setNodes), 5000);

  const create = async () => {
    const { name } = await form.validateFields();
    try {
      const r = await api.createNode(name);
      setCreating(false);
      form.resetFields();
      setToken({ name: r.node.name, token: r.token });
      load();
    } catch (e) { message.error((e as Error).message); }
  };

  const remove = async (n: NodeInfo) => {
    try {
      await api.deleteNode(n.id);
      message.success(`已删除节点「${n.name}」`);
      load();
    } catch (e) { message.error((e as Error).message, 6); }
  };

  const envText = token ? `CRAWLHUB_AGENT_SERVER=${location.origin}\nCRAWLHUB_AGENT_TOKEN=${token.token}` : "";

  return (
    <Card title="执行节点" extra={<Space>
      <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
      <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>新建节点</Button>
    </Space>}>
      <Table rowKey="id" loading={loading} dataSource={nodes} scroll={{ x: 1200 }} pagination={false}
        columns={[
          { title: "节点", width: 200, render: (_, n) => <Space direction="vertical" size={0}>
              <Typography.Text strong>{n.name}</Typography.Text>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>{n.hostname ?? "未连接过"}</Typography.Text></Space> },
          { title: "状态", width: 90, render: (_, n) => !n.enabled ? <Badge status="default" text="已禁用" />
              : n.online ? <Badge status="success" text="在线" /> : <Badge status="error" text="离线" /> },
          { title: "系统", width: 140, render: (_, n) => <Space direction="vertical" size={0}>
              <span>{n.os ?? "-"}</span>
              {!!n.app_count && <Typography.Text type="secondary" style={{ fontSize: 12 }}>已安装应用 {n.app_count} 个</Typography.Text>}</Space> },
          { title: "能力", dataIndex: "capabilities", width: 220, render: (cs: string[]) => <Space size={[0, 4]} wrap>
              {cs.filter((c) => !c.startsWith("os:")).map((c) =>
                <Tooltip key={c} title={CAP_TIP[c]}>
                  <Tag color={c.endsWith("untrusted") || c.startsWith("no_") ? "red" : "green"}>{CAP_LABEL[c] ?? c}</Tag></Tooltip>)}</Space> },
          { title: "插件", dataIndex: "plugins", width: 300, render: (ps: string[]) => <PluginTags plugins={ps} /> },
          { title: "运行中 / 槽位", width: 110, render: (_, n) => <Tooltip title={Object.entries(n.slots).filter(([k]) => k !== "none")
              .map(([k, v]) => `${k}: ${v}`).join("，")}>{n.busy} / {(n.slots.browser ?? 0) + (n.slots.desktop ?? 0)}</Tooltip> },
          { title: "最后心跳", dataIndex: "last_heartbeat", width: 110, render: (v) => fromNow(v) },
          { title: "操作", width: 290, render: (_, n) => <Space>
              <Tooltip title={n.enabled ? "禁用后不再领取新任务" : "启用"}>
                <Switch checked={n.enabled} checkedChildren="启用" unCheckedChildren="禁用"
                  onChange={() => api.toggleNode(n.id).then(load)} /></Tooltip>
              <Popconfirm title="重置后旧令牌立即失效，确定？" onConfirm={() =>
                api.resetToken(n.id).then((r) => setToken({ name: n.name, token: r.token }))}>
                <Button size="small" icon={<KeyOutlined />}>重置令牌</Button></Popconfirm>
              {n.online
                ? <Tooltip title="节点在线，先停掉这台机器上的 Agent 再删除">
                    <Button size="small" danger icon={<DeleteOutlined />} disabled>删除</Button></Tooltip>
                : <Popconfirm title={`删除节点「${n.name}」？`} okText="删除" okButtonProps={{ danger: true }}
                    description="令牌随之作废，不能恢复。历史运行记录保留，但节点名会显示为空" onConfirm={() => remove(n)}>
                    <Button size="small" danger icon={<DeleteOutlined />}>删除</Button></Popconfirm>}
            </Space> },
        ]} />

      <Modal title="新建节点" open={creating} onOk={create} onCancel={() => setCreating(false)} okText="创建">
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="节点名称" rules={[{ required: true }]} extra="建议用机器用途命名，如 mac-home、linux-vps-1">
            <Input autoFocus />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title={`节点「${token?.name}」的令牌`} open={!!token} onCancel={() => setToken(undefined)}
        footer={<Button type="primary" onClick={() => setToken(undefined)}>我已保存</Button>} width={640}>
        <Alert type="warning" showIcon message="令牌只显示这一次，请立即保存" style={{ marginBottom: 16 }} />
        <Typography.Paragraph>把下面内容写入该机器的 <Typography.Text code>agent/.env</Typography.Text>：</Typography.Paragraph>
        <Typography.Paragraph copyable={{ text: envText }}>
          <pre style={{ background: "var(--ch-fill)", padding: 12, borderRadius: 8, margin: 0 }}>{envText}</pre>
        </Typography.Paragraph>
        <Typography.Paragraph>然后启动：<Typography.Text code copyable>.venv/bin/python -m agent.main</Typography.Text></Typography.Paragraph>
      </Modal>
    </Card>
  );
}
