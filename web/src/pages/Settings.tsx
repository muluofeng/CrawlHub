// 系统设置：数据保留天数、通知用的访问地址、提醒去重、采集保护（熔断、采集时段、新号加额度）、账号巡检间隔。改完即生效。
import { useEffect, useState } from "react";
import { App, Button, Card, Form, Input, InputNumber, Space, Switch, Typography } from "antd";
import { ControlOutlined } from "@ant-design/icons";
import { api, SystemSettings } from "../api";

export default function Settings() {
  const { message } = App.useApp();
  const [form] = Form.useForm<SystemSettings>();
  const [saving, setSaving] = useState(false);
  const [defaultDir, setDefaultDir] = useState("");
  useEffect(() => { api.settings().then((s) => { form.setFieldsValue(s); setDefaultDir(s.media_dir_default ?? ""); }); }, []);

  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      form.setFieldsValue(await api.saveSettings({ ...v, media_dir: v.media_dir ?? "", active_hours: v.active_hours ?? "" }));
      message.success("已保存");
    } catch (e) { message.error((e as Error).message); } finally { setSaving(false); }
  };

  return (
    <Card title={<Space><ControlOutlined />系统设置</Space>} style={{ maxWidth: 820 }}
      extra={<Button type="primary" loading={saving} onClick={save}>保存</Button>}>
      <Form form={form} layout="vertical">
        <Typography.Title level={5}>数据保留</Typography.Title>
        <Form.Item name="alert_retention_days" label="告警记录保留天数" rules={[{ required: true }]}
          extra="被拦截、验证码、接口异常、运行失败等告警，超过这么多天的每天 03:30 自动删除；改短后立即清理一次。">
          <InputNumber min={1} max={3650} addonAfter="天" style={{ width: 180 }} />
        </Form.Item>
        <Form.Item name="log_retention_days" label="运行日志和附件保留天数" rules={[{ required: true }]}
          extra="运行日志、截图、二维码等附件，每天 03:30 清理。采集结果不会删。">
          <InputNumber min={1} max={3650} addonAfter="天" style={{ width: 180 }} />
        </Form.Item>

        <Typography.Title level={5} style={{ marginTop: 8 }}>图片 / 视频</Typography.Title>
        <Form.Item name="media_dir" label="保存目录"
          extra={<span>任务里打开「下载封面和图片 / 视频」后，文件存到<b>控制中心这台机器</b>的这个目录（绝对路径，不存在会自动建）。
            留空用默认目录 <Typography.Text code>{defaultDir}</Typography.Text>。改目录后旧文件不搬，原来的图片照样能看。
            视频很占空间，可以指向大容量磁盘。</span>}>
          <Input style={{ width: 460 }} placeholder={defaultDir || "留空用默认目录"} allowClear />
        </Form.Item>

        <Typography.Title level={5} style={{ marginTop: 8 }}>通知</Typography.Title>
        <Form.Item name="public_url" label="控制中心访问地址"
          extra="通知里的链接用它拼。想在手机上点开扫码，要填手机能访问到的地址（局域网 IP 或内网穿透地址）。">
          <Input style={{ width: 360 }} placeholder="http://192.168.1.10:9300" />
        </Form.Item>
        <Form.Item name="dedupe_hours" label="同一件事多久内只提醒一次" extra="比如同一个账号失效，在这段时间内只提醒一次。">
          <InputNumber min={0} max={72} addonAfter="小时" style={{ width: 180 }} />
        </Form.Item>

        <Typography.Title level={5} style={{ marginTop: 8 }}>采集保护（少被风控、少封号）</Typography.Title>
        <Form.Item label="平台级熔断" extra="短时间内同一平台有几个账号接连被风控或要求验证，说明平台在严查：整个平台暂停一阵，在跑的停下来（断点保留），到点自动继续。可以在「账号」页提前解除。">
          <Space wrap>
            <Form.Item name="breaker_enabled" valuePropName="checked" noStyle><Switch /></Form.Item>
            <Form.Item name="breaker_window_minutes" noStyle><InputNumber min={1} max={1440} addonAfter="分钟内" style={{ width: 140 }} /></Form.Item>
            <Form.Item name="breaker_accounts" noStyle><InputNumber min={1} max={20} addonAfter="个账号出事" style={{ width: 150 }} /></Form.Item>
            <Form.Item name="breaker_pause_hours" noStyle><InputNumber min={0.1} max={72} step={0.5} addonBefore="暂停" addonAfter="小时" style={{ width: 170 }} /></Form.Item>
          </Space>
        </Form.Item>
        <Form.Item name="active_hours" label="采集时段"
          extra="只在这个时段里采集（按控制中心电脑的时间），像真人一样晚上不刷；时段外在跑的停下来（断点保留），到点自动继续。账号检查、扫码登录不受限制。留空表示不限。跨午夜写 22:00-06:00。">
          <Input style={{ width: 200 }} placeholder="如 08:00-23:30，留空不限" allowClear />
        </Form.Item>
        <Form.Item name="ramp_days" label="新账号逐步加额度"
          extra="账号第一次扫码登录有效后的这几天，每日上限从默认值的 30% 逐天加到 100%（手动设了上限的账号不打折）；0 表示关闭。以前就登录过的老账号不受影响。">
          <InputNumber min={0} max={30} addonAfter="天" style={{ width: 180 }} />
        </Form.Item>

        <Typography.Title level={5} style={{ marginTop: 8 }}>账号</Typography.Title>
        <Form.Item name="patrol_hours" label="账号巡检间隔" extra="每隔多久在后台检查一次登录态（不采集、不弹扫码）；0 表示关闭。">
          <InputNumber min={0} max={168} addonAfter="小时" style={{ width: 180 }} />
        </Form.Item>
      </Form>
    </Card>
  );
}
