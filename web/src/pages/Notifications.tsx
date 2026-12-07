// 通知：渠道（企业微信 / 飞书 / 钉钉机器人、Bark、通用 Webhook）、订阅的事件、控制中心访问地址、发送记录。
import { useEffect, useState } from "react";
import {
  Alert, App, Button, Card, Checkbox, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Switch, Table, Tag,
  Tooltip, Typography,
} from "antd";
import { BellOutlined, PlusOutlined, SendOutlined } from "@ant-design/icons";
import { api, NotifyChannel, NotifyLog, SystemSettings } from "../api";
import { fmt } from "../common";

const URL_HINT: Record<string, string> = {
  wecom: "群聊 → 添加群机器人 → 复制 Webhook 地址（https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…）",
  feishu: "群设置 → 群机器人 → 自定义机器人 → Webhook 地址；开了「签名校验」就把密钥填在下面",
  dingtalk: "群设置 → 机器人 → 自定义 → Webhook 地址；安全设置选「加签」就把 SEC 开头的密钥填在下面",
  bark: "Bark App 首页的地址，形如 https://api.day.app/你的Key（不要带后面的示例文字）",
  webhook: "任意接收 POST JSON 的地址，内容为 {event, title, text, url, time}",
};

function ChannelModal({ open, channel, meta, onClose, onSaved }: {
  open: boolean; channel?: NotifyChannel; meta?: { events: Record<string, string>; types: Record<string, string> };
  onClose: () => void; onSaved: () => void;
}) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const type: string | undefined = Form.useWatch("type", form);
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(channel ? { ...channel, secret: undefined } : { type: "wecom", enabled: true, events: Object.keys(meta?.events ?? {}) });
  }, [open, channel?.id]);
  const save = async () => {
    const v = await form.validateFields();
    try {
      await api.saveChannel({ ...v, secret: v.secret === undefined ? null : v.secret }, channel?.id);
      message.success("已保存，可以点「测试」发一条试试");
      onSaved();
    } catch (e: any) { message.error(e.message); }
  };
  return (
    <Modal title={channel ? `编辑通知渠道：${channel.name}` : "添加通知渠道"} open={open} onCancel={onClose} onOk={save} okText="保存" width={620} destroyOnClose>
      <Form form={form} layout="vertical">
        <Form.Item name="type" label="类型" rules={[{ required: true }]}>
          <Select options={Object.entries(meta?.types ?? {}).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="name" label="名称"><Input placeholder="比如：我的企业微信群" /></Form.Item>
        <Form.Item name="url" label="地址" extra={type && URL_HINT[type]} rules={[{ required: true, message: "请填写地址" }]}>
          <Input placeholder="https://…" />
        </Form.Item>
        {(type === "feishu" || type === "dingtalk") && (
          <Form.Item name="secret" label="加签密钥（可选）"
            extra={channel?.has_secret ? "已设置过密钥；不改就留空，要清掉就填一个空格再删掉后保存" : "没开签名校验就不用填"}>
            <Input.Password placeholder={channel?.has_secret ? "（已设置）" : ""} />
          </Form.Item>)}
        <Form.Item name="events" label="订阅哪些事件" extra="不勾等于全部">
          <Checkbox.Group options={Object.entries(meta?.events ?? {}).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="enabled" label="启用" valuePropName="checked"><Switch /></Form.Item>
      </Form>
    </Modal>
  );
}

export default function Notifications() {
  const { message } = App.useApp();
  const [meta, setMeta] = useState<{ events: Record<string, string>; types: Record<string, string> }>();
  const [chans, setChans] = useState<NotifyChannel[]>([]);
  const [logs, setLogs] = useState<NotifyLog[]>([]);
  const [settings, setSettings] = useState<SystemSettings>();
  const [edit, setEdit] = useState<{ open: boolean; ch?: NotifyChannel }>({ open: false });
  const load = () => Promise.all([api.notifyChannels(), api.notifyLogs()]).then(([c, l]) => { setChans(c); setLogs(l); });
  useEffect(() => { api.notifyMeta().then(setMeta); api.settings().then(setSettings); load(); }, []);

  const test = async (c: NotifyChannel) => {
    const r = await api.testChannel(c.id);
    r.ok ? message.success(`「${c.name}」测试消息已发出，去看看收到没有`) : message.error(`发送失败：${r.error}`);
    load();
  };

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card title={<Space><BellOutlined />通知</Space>}
        extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setEdit({ open: true })}>添加渠道</Button>}>
        {chans.length === 0 && <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="还没有通知渠道"
          description="需要扫码 / 验证、运行失败、账号失效、被风控、达到每日上限时会推送过来。没配渠道时这些事件只记在下面的发送记录里。" />}
        <Table rowKey="id" dataSource={chans} pagination={false} size="middle"
          columns={[
            { title: "名称", dataIndex: "name" },
            { title: "类型", dataIndex: "type_text", width: 140, render: (t) => <Tag>{t}</Tag> },
            { title: "地址", dataIndex: "url", render: (u: string) => <Typography.Text type="secondary" ellipsis style={{ maxWidth: 320 }}>{u.replace(/(key=|access_token=|hook\/|day\.app\/)(.{4}).+/, "$1$2…")}</Typography.Text> },
            { title: "订阅", dataIndex: "events", render: (ev: string[]) => ev.length === 0 ? "全部事件"
                : <Tooltip title={ev.map((e) => meta?.events[e] ?? e).join("、")}>{ev.length} 种事件</Tooltip> },
            { title: "启用", dataIndex: "enabled", width: 70, render: (v, c) => <Switch size="small" checked={v}
                onChange={(on) => api.saveChannel({ name: c.name, type: c.type, url: c.url, events: c.events, enabled: on }, c.id).then(load)} /> },
            { title: "", width: 200, render: (_, c) => <Space size={0}>
                <Button size="small" type="link" icon={<SendOutlined />} onClick={() => test(c)}>测试</Button>
                <Button size="small" type="link" onClick={() => setEdit({ open: true, ch: c })}>编辑</Button>
                <Popconfirm title="删除这个通知渠道？" onConfirm={() => api.deleteChannel(c.id).then(load)}>
                  <Button size="small" type="link" danger>删除</Button></Popconfirm>
              </Space> },
          ]} />
        <Space style={{ marginTop: 16 }} wrap>
          <Typography.Text>控制中心访问地址</Typography.Text>
          <Input style={{ width: 280 }} value={settings?.public_url} onChange={(e) => setSettings((s) => s && { ...s, public_url: e.target.value })}
            onBlur={() => settings && api.saveSettings({ public_url: settings.public_url }).then(setSettings).then(() => message.success("访问地址已保存"))
              .catch((e) => message.error(e.message))} />
          <Typography.Text type="secondary">通知里的链接用它拼。想在手机上点开扫码，要填手机能访问到的地址（局域网 IP 或内网穿透地址）。</Typography.Text>
        </Space>
        <Space style={{ marginTop: 8 }} wrap>
          <Typography.Text>同一件事多久内只提醒一次</Typography.Text>
          <InputNumber min={0} max={72} value={settings?.dedupe_hours} addonAfter="小时" style={{ width: 130 }}
            onChange={(v) => v !== null && api.saveSettings({ dedupe_hours: Number(v) }).then(setSettings)} />
          <Typography.Text type="secondary">比如同一个账号失效，在这段时间内只提醒一次。</Typography.Text>
        </Space>
      </Card>

      <Card title="发送记录" size="small" extra={<Button size="small" onClick={load}>刷新</Button>}>
        <Table rowKey="id" dataSource={logs} size="small" pagination={{ pageSize: 20, hideOnSinglePage: true }}
          locale={{ emptyText: "还没有通知" }}
          columns={[
            { title: "时间", dataIndex: "created_at", width: 130, render: (v) => fmt(v) },
            { title: "事件", dataIndex: "event_text", width: 140, render: (t) => <Tag>{t}</Tag> },
            { title: "内容", render: (_, l) => <Space direction="vertical" size={0}>
                <Typography.Text strong>{l.title}</Typography.Text>
                {l.text && <Typography.Text type="secondary" ellipsis style={{ fontSize: 12, maxWidth: 520 }}>{l.text}</Typography.Text>}
              </Space> },
            { title: "渠道", dataIndex: "channel", width: 140, render: (c) => c ?? <Typography.Text type="secondary">（无）</Typography.Text> },
            { title: "结果", width: 220, render: (_, l) => l.ok ? <Tag color="green">已发送</Tag>
                : <Tooltip title={l.error}><Tag color={l.channel ? "red" : "default"}>{l.channel ? (l.error === "发送中" ? "发送中" : "失败") : "未发送"}</Tag>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>{l.channel ? "" : l.error}</Typography.Text></Tooltip> },
          ]} />
      </Card>
      <ChannelModal open={edit.open} channel={edit.ch} meta={meta} onClose={() => setEdit({ open: false })}
        onSaved={() => { setEdit({ open: false }); load(); }} />
    </Space>
  );
}
