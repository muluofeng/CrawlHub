// 账号：每个「节点 + 平台」一个登录态。看有没有效、登录的是谁、今天用了多少次；检查、扫码登录、停用巡检。
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Alert, App, Badge, Button, Card, Input, InputNumber, Modal, Popconfirm, Popover, Select, Space, Switch, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import { PlusOutlined, QrcodeOutlined, ReloadOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { Account, api, GuardStatus, SystemSettings } from "../api";
import { fmt, fromNow, usePolling } from "../common";

/** 今日请求 / 每日上限，点数字改上限 */
function LimitCell({ a, onSaved }: { a: Account; onSaved: () => void }) {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [v, setV] = useState<number | null>(a.daily_limit ?? a.effective_limit ?? null);
  const save = (limit: number | null) => api.setAccountLimit(a.id, limit)
    .then(() => { setOpen(false); message.success(limit ? `每日上限改为 ${limit}` : `已恢复默认 ${a.default_limit}`); onSaved(); })
    .catch((e) => message.error(e.message));
  return (
    <Popover open={open} onOpenChange={(o) => { setOpen(o); setV(a.daily_limit ?? a.effective_limit ?? null); }} trigger="click"
      title={`${a.label} 每天最多请求多少次`}
      content={<Space direction="vertical" size={8} style={{ width: 260 }}>
        <InputNumber min={1} max={100000} step={100} value={v} onChange={(x) => setV(x)} style={{ width: "100%" }} addonAfter="次 / 天" />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          插件默认 {a.default_limit} 次。老号、实名号可以调高，新号建议调低。用完后自动换别的号接着采。</Typography.Text>
        <Space>
          <Button type="primary" size="small" disabled={!v} onClick={() => save(v)}>保存</Button>
          {!a.limit_default && <Button size="small" onClick={() => save(null)}>恢复默认</Button>}
        </Space>
      </Space>}>
      <a>
        {a.today_requests ?? 0} / {a.effective_limit ?? "-"}
        {a.limit_default ? <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 4 }}>默认</Typography.Text>
          : <Tag color="blue" style={{ marginLeft: 6 }}>自定义</Tag>}
        {a.ramp_factor !== undefined && a.ramp_factor < 1 &&
          <Tooltip title={`新账号逐步加额度：今天按默认上限 ${a.default_limit} 的 ${Math.round(a.ramp_factor * 100)}%，之后逐天加到 100%（在「系统设置」里改天数）`}>
            <Tag color="cyan" style={{ marginLeft: 6 }}>新号 {Math.round(a.ramp_factor * 100)}%</Tag></Tooltip>}
      </a>
    </Popover>
  );
}

/** 绑定代理：只显示脱敏地址；改的时候重新填完整地址（含账号密码） */
function ProxyCell({ a, onSaved }: { a: Account; onSaved: () => void }) {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [v, setV] = useState("");
  const save = (url: string) => api.setAccountProxy(a.id, url)
    .then(() => { setOpen(false); message.success(url ? "代理已保存，下次采集起生效" : "已改为直连"); onSaved(); })
    .catch((e) => message.error(e.message));
  return (
    <Popover open={open} onOpenChange={(o) => { setOpen(o); setV(""); }} trigger="click" title={`${a.label} 绑定代理`}
      content={<Space direction="vertical" size={8} style={{ width: 330 }}>
        <Input.Password value={v} onChange={(e) => setV(e.target.value)} visibilityToggle
          placeholder={a.proxy ? `当前 ${a.proxy}，要改就重新填完整地址` : "http://用户名:密码@IP:端口"} />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          这个号的浏览器和接口请求都走这个代理，建议一个号固定一个长效静态 IP。支持 http / https / socks5（socks5 不支持账号密码，用 IP 白名单）。
          密码里有 @ : / 等符号要写成 %40 %3A %2F。</Typography.Text>
        <Space>
          <Button type="primary" size="small" disabled={!v.trim()} onClick={() => save(v.trim())}>保存</Button>
          {a.proxy && <Popconfirm title="清除代理，改为直连？" onConfirm={() => save("")}><Button size="small">清除（直连）</Button></Popconfirm>}
        </Space>
      </Space>}>
      <a>
        {a.proxy ? <Space direction="vertical" size={0}>
            <Typography.Text style={{ fontSize: 12 }}>{a.proxy.replace("（带账号密码）", "")}</Typography.Text>
            {a.proxy_error && <Tooltip title={a.proxy_error}><Tag color="red">连不上</Tag></Tooltip>}</Space>
          : <Typography.Text type="secondary">直连</Typography.Text>}
        {!!a.shared_exit?.length && <Tooltip title={`和 ${a.shared_exit.join("、")} 走同一个出口 IP，平台容易把这几个号关联起来，一个被风控可能连带。建议每个号绑一个独立的代理。`}>
          <Tag color="orange" style={{ marginLeft: 4 }}>共用 IP</Tag></Tooltip>}
      </a>
    </Popover>
  );
}

const SITE: Record<string, string> = { douyin: "https://www.douyin.com", xhs: "https://www.xiaohongshu.com", zhihu: "https://www.zhihu.com",
  bili: "https://www.bilibili.com", weibo: "https://m.weibo.cn", wechat: "https://mp.weixin.qq.com" };

/** 导入 Cookie：在自己电脑的浏览器里登录好，把 Cookie 粘过来，节点上就不用扫码（适合没人值守的远程节点） */
function CookieModal({ a, onClose }: { a?: Account; onClose: () => void }) {
  const { message } = App.useApp();
  const nav = useNavigate();
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => setText(""), [a?.id]);
  const submit = async () => {
    if (!a) return;
    setSaving(true);
    try {
      const run = await api.importCookie(a.id, text.trim());
      message.success("已排队导入，几十秒后在运行详情里看结果");
      onClose();
      nav(`/runs/${run.id}`);
    } catch (e) { message.error((e as Error).message); } finally { setSaving(false); }
  };
  return (
    <Modal title={a ? `导入 Cookie：${a.label}` : ""} open={!!a} onCancel={onClose} onOk={submit} okText="导入并检查"
      okButtonProps={{ disabled: !text.trim(), loading: saving }} width={640} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 13 }}>
          1. 在自己电脑的浏览器里打开 {a && <a href={SITE[a.platform]} target="_blank" rel="noreferrer">{SITE[a.platform]}</a>} 并登录这个号；<br />
          2. 按 F12 打开开发者工具 →「网络 / Network」→ 刷新页面 → 点任意一个请求 → 在「请求标头」里复制 <b>Cookie</b> 后面的整段；
          或者用 Cookie-Editor 之类的插件导出 JSON；<br />
          3. 粘到下面，点「导入并检查」。Cookie 写进这个账号在节点上的浏览器目录，之后一直复用，和扫码登录效果一样。
        </Typography.Paragraph>
        <Input.TextArea value={text} onChange={(e) => setText(e.target.value)} autoSize={{ minRows: 5, maxRows: 12 }}
          placeholder="sessionid=xxxx; ttwid=xxxx; …    或者    [{&quot;name&quot;: &quot;sessionid&quot;, &quot;value&quot;: &quot;…&quot;}]"
          style={{ fontFamily: "monospace", fontSize: 12 }} />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          Cookie 等同于登录凭据：只在节点领取这次导入时下发一次，随后从控制中心删掉，不会出现在运行参数和日志里。
          建议用这个号所在的网络环境登录后再复制（绑了代理的号，最好也在同一个代理下登录）。</Typography.Text>
      </Space>
    </Modal>
  );
}

const STATUS_COLOR: Record<string, string> = { unknown: "default", active: "green", expired: "red", verify: "orange", risk: "volcano" };

export default function Accounts() {
  const { message } = App.useApp();
  const nav = useNavigate();
  const [rows, setRows] = useState<Account[]>([]);
  const [loading, setLoading] = useState(false);
  const [settings, setSettings] = useState<SystemSettings>();
  const [guard, setGuard] = useState<GuardStatus>();
  const load = () => Promise.all([api.accounts().then(setRows), api.accountGuard().then(setGuard).catch(() => {})]);
  useEffect(() => { setLoading(true); load().finally(() => setLoading(false)); api.settings().then(setSettings); }, []);
  usePolling(load, 5000, rows.some((r) => r.pending));

  const act = async (a: Account, action: "check" | "login") => {
    try {
      const run = await api.accountAction(a.id, action);
      if (action === "login") nav(`/runs/${run.id}`);      // 去运行详情页扫码
      else { message.success(`已排队检查 ${a.platform_title}（运行 #${run.id}），几十秒后刷新`); load(); }
    } catch (e: any) { message.error(e.message); }
  };
  const [cookieFor, setCookieFor] = useState<Account>();
  const [adding, setAdding] = useState(false);
  const [addNode, setAddNode] = useState<number>();
  const [addPlat, setAddPlat] = useState<string>();
  const nodeOpts = Array.from(new Map(rows.map((r) => [r.node_id, r.node_name ?? String(r.node_id)])).entries())
    .map(([value, label]) => ({ value, label }));
  const platOpts = Array.from(new Map(rows.map((r) => [r.platform, r.platform_title])).entries()).map(([value, label]) => ({ value, label }));
  const add = async () => {
    if (!addNode || !addPlat) return;
    try {
      const a = await api.addAccount(addNode, addPlat);
      setAdding(false);
      message.success(`已添加「${a.label}」，点它的「扫码登录」，用另一个号扫`);
      load();
    } catch (e: any) { message.error(e.message); }
  };
  const isBad = (r: Account) => r.enabled && ["expired", "verify", "risk"].includes(r.status);
  const bad = rows.filter(isBad);
  // 按节点分 Tab：选中的节点记在地址栏（刷新、分享都还在这个节点）；没选过时默认第一台在线的节点
  const [sp, setSp] = useSearchParams();
  const nodes = Array.from(new Map(rows.map((r) => [r.node_id, r])).values()).sort((a, b) => a.node_id - b.node_id);
  const wanted = Number(sp.get("node"));
  const curNode = nodes.some((n) => n.node_id === wanted) ? wanted : (nodes.find((n) => n.node_online) ?? nodes[0])?.node_id;
  const shown = rows.filter((r) => r.node_id === curNode);

  return (
    <Card title={<Space><SafetyCertificateOutlined />账号<Typography.Text type="secondary" style={{ fontWeight: 400 }}>每台节点上每个平台一个登录态</Typography.Text></Space>}
      extra={<Space>
        <Button icon={<ReloadOutlined />} onClick={() => { setLoading(true); load().finally(() => setLoading(false)); }}>刷新</Button>
        <Button icon={<PlusOutlined />} onClick={() => { setAddNode(curNode ?? nodeOpts[0]?.value); setAddPlat("douyin"); setAdding(true); }}>添加账号</Button>
        <Button onClick={() => api.checkAllAccounts().then((r) => { message.success(`已排队检查 ${r.queued} 个账号`); load(); })}>全部检查</Button>
      </Space>}>
      {Object.entries(guard?.circuits ?? {}).map(([p, c]) => (
        <Alert key={p} type="error" showIcon style={{ marginBottom: 12 }}
          message={`${c.title}采集已熔断，${fmt(c.until)} 自动恢复`}
          description={`${c.reason}，平台可能正在严查。这段时间${c.title}的采集不派发，在跑的已停下（断点保留），到点自动接着采。`}
          action={<Popconfirm title={`现在解除${c.title}的熔断？`} description="建议先确认账号状态正常、风头已过"
            onConfirm={() => api.resetCircuit(p).then((r) => { message.success(`已解除，继续 ${r.resumed.length} 个暂停的运行`); load(); })}>
            <Button size="small">提前解除</Button></Popconfirm>} />))}
      {guard && guard.active_hours && !guard.in_hours && <Alert type="info" showIcon style={{ marginBottom: 12 }}
        message={`现在不在采集时段（${guard.active_hours}），媒体平台的采集先不派发，到点自动继续`}
        description="账号检查、扫码登录不受影响。在「系统设置」→ 采集保护里改时段。" />}
      {bad.length > 0 && <Alert type="warning" showIcon style={{ marginBottom: 12 }}
        message={`${bad.map((b) => `${b.platform_title}（${b.node_name}）`).join("、")}需要处理`}
        description="点「扫码登录」后在运行详情页扫码。在这之前，没有别的号可用的采集运行会暂停（带着断点），登录有效后自动接着采。" />}
      <Space style={{ marginBottom: 12 }} wrap>
        <Typography.Text type="secondary">巡检：每</Typography.Text>
        <InputNumber size="small" min={0} max={168} step={1} style={{ width: 70 }} value={settings?.patrol_hours}
          onChange={(v) => v !== null && api.saveSettings({ patrol_hours: Number(v) }).then((s) => { setSettings(s); message.success(Number(v) ? `已改为每 ${v} 小时巡检一次` : "已关闭巡检"); })} />
        <Typography.Text type="secondary">小时在后台检查一次登录态（只打开首页看是否登录，不采集、不弹扫码；0 表示关闭）。失效时按「通知」页的设置推送。</Typography.Text>
      </Space>
      {nodes.length > 0 && <Tabs activeKey={String(curNode)} onChange={(k) => setSp({ node: k }, { replace: true })}
        items={nodes.map((n) => {
          const list = rows.filter((r) => r.node_id === n.node_id);
          const warn = list.filter(isBad).length;
          return { key: String(n.node_id), label: (
            <Space size={6}>
              <Badge status={n.node_online ? "success" : "default"} title={n.node_online ? "在线" : "离线"} />
              {n.node_name ?? `节点 ${n.node_id}`}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>{list.length}</Typography.Text>
              {warn > 0 && <Badge count={warn} size="small" title="需要处理的账号" />}
            </Space>) };
        })} />}
      <Table rowKey="id" loading={loading} dataSource={shown} pagination={false} scroll={{ x: 1180 }}
        locale={{ emptyText: "节点上还没有知乎 / 抖音 / 小红书 / B站 / 微博 / 微信公众号插件" }}
        columns={[
          { title: "账号", width: 150, render: (_, a) => <Space direction="vertical" size={0}>
              <Tag color="blue">{a.platform_title}</Tag>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {a.label.replace(/（.*）$/, "")}<Tooltip title={`浏览器目录 ${a.profile}`}> · {a.profile}</Tooltip></Typography.Text>
            </Space> },
          { title: "状态", width: 230, render: (_, a) => (
            <Space direction="vertical" size={0}>
              <Space size={4} wrap>
                {a.status === "unknown" && a.profile !== a.platform ? <Tag>未登录</Tag> : <Tag color={STATUS_COLOR[a.status]}>{a.status_text}</Tag>}
                {a.pending && (a.pending_action === "login"
                  ? <Link to={`/runs/${a.pending_run_id}`}><Tag color="processing">{a.pending_status === "waiting_human" ? "等待扫码 →" : "准备扫码…"}</Tag></Link>
                  : <Tag color="processing">检查中</Tag>)}
                {a.exhausted_today && <Tag color="gold">今天额度已用完</Tag>}
                {a.cooldown_text && <Tooltip title={`平台（不是我们）限制了这个号的请求频率。这个限制不按 0 点解除，先歇 ${a.cooldown_hours} 小时，到点自动从断点继续；连着被限会歇更久（最长 72 小时）。想提前试，到暂停的运行详情页点「继续」。`}>
                  <Tag color="orange">平台限频，{a.cooldown_text} 后恢复</Tag></Tooltip>}</Space>
              {a.message && a.status !== "active" && <Tooltip title={a.message}><Typography.Text type="secondary" ellipsis style={{ fontSize: 12, maxWidth: 200 }}>{a.message}</Typography.Text></Tooltip>}
            </Space>) },
          { title: "登录用户", width: 160, render: (_, a) => a.user_url ? <a href={a.user_url} target="_blank" rel="noreferrer">{a.user_name || "主页"}</a>
              : a.user_name || <Typography.Text type="secondary">{a.status === "active" ? "（未取到昵称）" : "-"}</Typography.Text> },
          { title: <Tooltip title="按账号计：同一个号的所有任务共用这个额度，每天零点（节点本地时间）清零">今日请求 / 每日上限</Tooltip>,
            width: 170, render: (_, a) => <LimitCell a={a} onSaved={load} /> },
          { title: <Tooltip title="这个号的浏览器和接口请求走哪个代理；代理连不上时这个号暂停使用，改好后自动恢复">代理</Tooltip>,
            width: 170, render: (_, a) => <ProxyCell a={a} onSaved={load} /> },
          { title: "最后确认有效", width: 130, render: (_, a) => a.last_ok_at ? <Tooltip title={fmt(a.last_ok_at)}>{fromNow(a.last_ok_at)}</Tooltip> : "-" },
          { title: "最后检查", width: 130, render: (_, a) => a.last_check_at
              ? <Space size={4}><Tooltip title={fmt(a.last_check_at)}>{fromNow(a.last_check_at)}</Tooltip>{a.last_run_id && <Link to={`/runs/${a.last_run_id}`}>#{a.last_run_id}</Link>}</Space> : "-" },
          { title: "巡检", width: 70, render: (_, a) => <Switch size="small" checked={a.enabled}
              onChange={(v) => api.updateAccount(a.id, v).then(load)} /> },
          { title: "", width: 320, fixed: "right" as const, render: (_, a) => (
            <Space size={0}>
              <Button size="small" type="link" disabled={a.pending || !a.node_online} onClick={() => act(a, "check")}>检查</Button>
              <Button size="small" type="link" icon={<QrcodeOutlined />} disabled={a.pending || !a.node_online}
                onClick={() => act(a, "login")}>扫码登录</Button>
              <Button size="small" type="link" disabled={a.pending || !a.node_online} onClick={() => setCookieFor(a)}>导入 Cookie</Button>
              {a.profile !== a.platform && <Popconfirm title="删除这个账号记录？（节点上的浏览器目录保留，重新添加还能用回原来的登录）"
                onConfirm={() => api.deleteAccount(a.id).then(load).catch((e) => message.error(e.message))}>
                <Button size="small" type="link" danger>删除</Button></Popconfirm>}
            </Space>) },
        ]} />
      <CookieModal a={cookieFor} onClose={() => setCookieFor(undefined)} />
      <Modal title="添加账号" open={adding} onCancel={() => setAdding(false)} onOk={add} okText="添加">
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">同一台电脑上可以挂多个同平台的账号，每个账号用自己的浏览器目录和每日额度。
            采集时自动挑「有效、今天还有额度、没在用」的账号；一个号额度用完，运行会换下一个号从断点接着采。</Typography.Text>
          <Select style={{ width: "100%" }} value={addNode} onChange={setAddNode} options={nodeOpts} placeholder="节点" />
          <Select style={{ width: "100%" }} value={addPlat} onChange={setAddPlat} options={platOpts} placeholder="平台" />
        </Space>
      </Modal>
    </Card>
  );
}
