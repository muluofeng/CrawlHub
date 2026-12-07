import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Alert, App, Button, Card, Col, Collapse, Descriptions, Drawer, Form, Input, InputNumber, Modal, Popconfirm, Row, Segmented, Select,
  Space, Switch, Table, Tag, Tooltip, Typography,
} from "antd";
import { AppleOutlined, DeleteOutlined, EditOutlined, ExperimentOutlined, PlusOutlined, ReloadOutlined, WindowsOutlined } from "@ant-design/icons";
import { api, NodeInfo, Recipe } from "../api";
import AppPicker, { useApps } from "../AppPicker";
import { FieldLabel, descOf, fmt, zhName } from "../common";

const TEMPLATE = {
  bundle_id: "com.microsoft.VSCode",
  manual_accessibility: true,
  step_delay: [0.5, 1.5],
  vars: { path: { default: "", required: true, desc: "文件绝对路径" } },
  steps: [
    { do: "open", path: "{{path}}", note: "用应用打开文件" },
    { do: "wait_for", target: { role: "AXTextArea", window: "{{path|basename}}" }, timeout: 15 },
    { do: "read", target: { role: "AXTextArea", window: "{{path|basename}}" }, save: { key: "{{path}}" } },
  ],
};

type System = "macos" | "windows";
const SYS_LABEL: Record<System, string> = { macos: "macOS", windows: "Windows" };

// 微信 4.x 搜一搜搜公众号（已在真机验证）：需要先开一次 Windows 讲述人，并在微信「发现 → 搜一搜」打开搜一搜
const SEARCH_INPUT = { role: "Edit", identifier: "weixin-search-input" };
const GZH_FILTER = { role: "Button", dom_class: "filter", title: "公众号" };
const WIN_TEMPLATE = {
  system: "windows",
  process: "Weixin.exe",
  also_processes: ["WeChatAppEx.exe"],
  step_delay: [0.5, 1.2],
  vars: {
    keyword: { default: "", required: true, label: "搜索关键词" },
    limit: { default: 10, label: "最多读取几个公众号" },
  },
  steps: [
    { do: "activate", note: "微信切到前台" },
    { do: "wait_for", target: SEARCH_INPUT, timeout: 20, note: "需要先在微信「发现 → 搜一搜」打开搜一搜" },
    { do: "type", target: SEARCH_INPUT, method: "set", text: "{{keyword}}", confirm: true, note: "填关键词并回车" },
    { do: "wait_for", target: { role: "Group", class_name: "unit" }, timeout: 15 },
    { do: "click", target: { role: "ListItem", within: { role: "Group", class_name: "unit" }, index: 2 }, note: "切到「账号」分类" },
    { do: "wait_for", target: GZH_FILTER, timeout: 10 },
    { do: "click", target: GZH_FILTER, note: "只看公众号" },
    { do: "wait", seconds: [2, 3] },
    {
      do: "for_each", target: { role: "Button", dom_class: "header-detail" }, limit: "{{limit}}",
      steps: [{
        do: "read", target: "$item",
        save: {
          key: "{{item.text|re:^(\\S+)}}",
          item_type: "wechat_account",
          fields: {
            name: "{{item.text|re:^(\\S+)}}",
            subject: "{{item.text|re:^\\S+\\s+(.*?)\\s*账号描述}}",
            desc: "{{item.text|after:账号描述:|re:^(.*?)\\s*(?:\\d+篇原创内容)?\\s*(?:\\S+更新)?$|trim}}",
            articles: "{{item.text|re:(\\d+)篇原创内容}}",
            updated: "{{item.text|re:(\\S+更新)$}}",
          },
        },
      }],
    },
  ],
};

const SELECTOR_HELP_WIN: [string, string][] = [
  ["role", "控件类型，如 Button、Edit、Text、Pane、Window、Document、List、ListItem（不带 Control 后缀）"],
  ["title / title_contains / title_regex", "按 Name 或值匹配（完全相等 / 包含 / 正则）"],
  ["class_name", "ClassName 完全相等，如 Qt51514QWindowIcon"],
  ["dom_class", "网页内容（如微信搜一搜）的 class，命中其中一个即可，如 header-detail；写列表 [\"title\", \"article__item__title\"] 时命中任一"],
  ["identifier / identifier_contains", "AutomationId，如微信搜索框 weixin-search-input"],
  ["value_contains / desc_contains", "按值（ValuePattern / LegacyIAccessible，文章页 Document 的值是链接）/ HelpText 匹配"],
  ["has_text / has", "按子孙文字 / 子孙控件筛选（列表行）"],
  ["window", "只在标题包含该文字的顶层窗口里找（含 also_processes 的窗口）"],
  ["within / index", "先找父元素再在它下面找 / 匹配到多个时取第几个"],
];

const SELECTOR_HELP: [string, string][] = [
  ["role", "控件角色，如 AXButton、AXTextField、AXTextArea、AXStaticText、AXRow"],
  ["title / title_contains / title_regex", "按标题、描述或值匹配（完全相等 / 包含 / 正则）"],
  ["desc_contains / value_contains", "只按 AXDescription / AXValue 包含匹配"],
  ["has_text", "元素自身或子孙的文字包含（按内容筛选列表行）"],
  ["has", "子孙里有满足该选择器的元素（如区分备忘录行和分组标题行）"],
  ["dom_class", "网页元素的 class（Chromium / Electron 应用），如 tr、title"],
  ["identifier / subrole", "原生应用常有的 AXIdentifier、子角色"],
  ["window", "只在标题包含该文字的窗口里找"],
  ["within", "先找父元素（同样是选择器），再在它下面找"],
  ["index", "匹配到多个时取第几个，-1 为最后一个"],
];

const DELAY_HELP: [string, string][] = [
  ["step_delay（模板级）", "每一步执行后的默认间隔，默认 [0.3, 1] 秒随机；写 0 表示不等待"],
  ["delay_before（步骤级）", "执行这一步之前等待"],
  ["delay_after（步骤级）", "执行这一步之后等待，覆盖 step_delay"],
  ["写法", "固定秒数如 2，或随机区间如 [1, 3]；上限 3600 秒"],
  ["wait 动作", "单独插一步等待，等价于 delay，适合放在 for_each 循环里"],
];

const TEMPLATE_HELP: [string, string][] = [
  ["{{变量名}}", "模板变量，如 {{keyword}}"],
  ["{{path|basename}}", "过滤器：basename、dirname、stem、trim、lower、upper、url（取第一个链接）、before:文字 / after:文字（按文字截取前后段）、re:正则（取第 1 个分组）"],
  ["{{clipboard}}", "剪贴板里新复制的内容（没有新内容会报错）；用到时运行前保存、结束后还原你的剪贴板"],
  ["{{window.title}}", "最近一次匹配到元素所在窗口的标题"],
  ["$item / {{item.text}} / {{item.index}}", "for_each 里当前元素、它的文字、序号"],
  ["{{read.text}} / {{read.title}}", "read 的 save 里：这次读到的文字、被读元素的标题（如文章页 Document 的链接和标题）"],
];

const sysOf = (d?: Record<string, any>): System => (d?.system === "windows" ? "windows" : "macos");

/** 切换系统：新建时换成对应示例；已有内容时只改系统和应用字段，步骤保留 */
function switchSystem(d: Record<string, any>, to: System, isNew: boolean): Record<string, any> {
  const tpl = to === "windows" ? WIN_TEMPLATE : TEMPLATE;
  const other = to === "windows" ? TEMPLATE : WIN_TEMPLATE;
  if (isNew && JSON.stringify(d) === JSON.stringify(other)) return tpl;
  const { system, bundle_id, process, also_processes, launch_path, manual_accessibility, ...rest } = d;
  void system; void bundle_id; void process; void also_processes; void launch_path; void manual_accessibility;
  return to === "windows" ? { system: "windows", process: "", ...rest } : { bundle_id: "", ...rest };
}

/** 编辑模板：JSON + 应用选择 + 动作说明 */
function RecipeDrawer({ open, recipe, onClose, onSaved }: {
  open: boolean; recipe?: Recipe; onClose: () => void; onSaved: (r: Recipe) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [json, setJson] = useState("");
  const [err, setErr] = useState<string>();
  const [saving, setSaving] = useState(false);
  const [doc, setDoc] = useState<Record<string, string>>({});
  useEffect(() => { api.recipeDoc().then((d) => setDoc(d.actions)).catch(() => {}); }, []);

  useEffect(() => {
    if (!open) return;
    setErr(undefined);
    form.setFieldsValue({ name: recipe?.name ?? "", title: recipe?.title ?? "", enabled: recipe?.enabled ?? true });
    setJson(JSON.stringify(recipe?.definition ?? TEMPLATE, null, 2));
  }, [open, recipe]);

  let parsed: Record<string, any> | undefined;
  let parseErr: string | undefined;
  try { parsed = JSON.parse(json || "{}"); } catch (e) { parseErr = (e as Error).message; }

  const system = sysOf(parsed);
  const setApp = (id: string) => {
    if (!parsed) return;
    setJson(JSON.stringify(system === "windows" ? { ...parsed, process: id } : { ...parsed, bundle_id: id }, null, 2));
  };
  const setSystem = (to: System) => {
    if (!parsed || to === system) return;
    setJson(JSON.stringify(switchSystem(parsed, to, !recipe), null, 2));
  };

  const save = async () => {
    const v = await form.validateFields();
    if (!parsed) { setErr(`JSON 格式错误：${parseErr}`); return; }
    setSaving(true);
    try {
      const r = await api.saveRecipe({ ...v, definition: parsed }, recipe?.id);
      message.success(`已保存（v${r.version}）`);
      onSaved(r);
    } catch (e) { setErr((e as Error).message); } finally { setSaving(false); }
  };

  return (
    <Drawer title={recipe ? `编辑操作模板 · ${recipe.title}` : "新建操作模板"} width="min(1180px, 96vw)" open={open} onClose={onClose}
      destroyOnClose extra={<Space><Button onClick={onClose}>取消</Button>
        <Button type="primary" loading={saving} onClick={save}>保存</Button></Space>}>
      <Row gutter={24}>
        <Col xs={24} lg={15}>
          <Form form={form} layout="vertical">
            <Row gutter={12}>
              <Col span={10}><Form.Item name="title" label="名称" rules={[{ required: true }]}><Input placeholder="如：VSCode 搜索并读取" /></Form.Item></Col>
              <Col span={10}><Form.Item name="name" label="标识" rules={[{ required: true }, { pattern: /^[\w.-]+$/, message: "只能包含字母、数字、- _ ." }]}
                tooltip="任务里引用模板用的英文标识"><Input placeholder="如：vscode-search-read" /></Form.Item></Col>
              <Col span={4}><Form.Item name="enabled" label="启用" valuePropName="checked"><Switch /></Form.Item></Col>
            </Row>
            <Row gutter={12}>
              <Col flex="none">
                <Form.Item label="系统">
                  <Segmented value={system} onChange={(v) => setSystem(v as System)} disabled={!parsed} options={[
                    { value: "macos", label: "macOS", icon: <AppleOutlined /> },
                    { value: "windows", label: "Windows", icon: <WindowsOutlined /> }]} />
                </Form.Item>
              </Col>
              <Col flex="auto">
                <Form.Item label={system === "windows" ? "应用进程" : "应用"}
                  extra={system === "windows"
                    ? "选择后写入下方 JSON 的 process；窗口属于别的进程时（如微信的 WeChatAppEx.exe）写进 also_processes"
                    : "选择后会写入下方 JSON 的 bundle_id"}>
                  <AppPicker system={system} value={system === "windows" ? parsed?.process : parsed?.bundle_id} onChange={setApp} />
                </Form.Item>
              </Col>
            </Row>
          </Form>
          {err && <Alert type="error" showIcon closable onClose={() => setErr(undefined)} style={{ marginBottom: 12 }}
            message="保存失败" description={<span style={{ whiteSpace: "pre-wrap" }}>{err}</span>} />}
          {parseErr && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`JSON 格式错误：${parseErr}`} />}
          <Input.TextArea value={json} onChange={(e) => setJson(e.target.value)} spellCheck={false}
            autoSize={{ minRows: 22, maxRows: 40 }}
            style={{ fontFamily: "ui-monospace, Menlo, Consolas, monospace", fontSize: 12.5, lineHeight: 1.6 }} />
        </Col>
        <Col xs={24} lg={9}>
          <Collapse defaultActiveKey={["actions", "delay"]} size="small" items={[
            { key: "actions", label: "动作（do）", children: (
              <Descriptions column={1} size="small" labelStyle={{ width: 90, fontFamily: "monospace" }}>
                {Object.entries(doc).map(([k, v]) => <Descriptions.Item key={k} label={k}>{v}</Descriptions.Item>)}
              </Descriptions>) },
            { key: "selector", label: `元素选择器（target · ${SYS_LABEL[system]}）`, children: (
              <Descriptions column={1} size="small" labelStyle={{ width: 150, fontFamily: "monospace" }}>
                {(system === "windows" ? SELECTOR_HELP_WIN : SELECTOR_HELP).map(([k, v]) => <Descriptions.Item key={k} label={k}>{v}</Descriptions.Item>)}
              </Descriptions>) },
            { key: "delay", label: "时间间隔", children: (
              <Descriptions column={1} size="small" labelStyle={{ width: 150, fontFamily: "monospace" }}>
                {DELAY_HELP.map(([k, v]) => <Descriptions.Item key={k} label={k}>{v}</Descriptions.Item>)}
              </Descriptions>) },
            { key: "tpl", label: "变量写法", children: (
              <Descriptions column={1} size="small" labelStyle={{ width: 150, fontFamily: "monospace" }}>
                {TEMPLATE_HELP.map(([k, v]) => <Descriptions.Item key={k} label={k}>{v}</Descriptions.Item>)}
              </Descriptions>) },
            { key: "tips", label: "怎么找到元素", children: (
              <Typography.Paragraph style={{ margin: 0 }}>
                用控件探查接口 <Typography.Text code>POST /api/v1/probe</Typography.Text> 看界面结构：
                Mac 节点传 <Typography.Text code>bundle_id</Typography.Text>（插件 ax_probe），
                Windows 节点传 <Typography.Text code>process</Typography.Text>（插件 uia_probe）。
                <Typography.Text code>snapshot</Typography.Text> 列控件树，<Typography.Text code>describe</Typography.Text> 给推荐选择器，
                <Typography.Text code>find</Typography.Text> 试选择器匹配几个。
                模板某一步失败时，运行详情会附上当时的截图和控件树（*_failed_ax_tree.txt / *_failed_uia_tree.txt）。
              </Typography.Paragraph>) },
          ]} />
        </Col>
      </Row>
    </Drawer>
  );
}

/** 试运行：填变量、选节点 */
function TryModal({ recipe, nodes, onClose }: { recipe?: Recipe; nodes: NodeInfo[]; onClose: () => void }) {
  const { message } = App.useApp();
  const nav = useNavigate();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!recipe) return;
    form.resetFields();
    form.setFieldsValue({ vars: Object.fromEntries(Object.entries(recipe.vars).map(([k, v]) => [k, v.default ?? ""])) });
  }, [recipe]);
  const win = recipe?.system === "windows";
  const ax = nodes.filter((n) => n.capabilities.includes(win ? "desktop_uia" : "desktop_ax"));
  const submit = async () => {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const runs = await api.tryRecipe(recipe!.id, v.vars ?? {}, v.node_id);
      message.success("已提交试运行");
      nav(`/runs/${runs[0].id}`);
    } catch (e) { message.error((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title={`试运行 · ${recipe?.title ?? ""}`} open={!!recipe} onCancel={onClose} onOk={submit} okText="运行"
      confirmLoading={busy} destroyOnClose>
      <Alert type="warning" showIcon style={{ marginBottom: 16 }}
        message="运行期间会在该节点上操作应用（切到前台、按键、点击），请暂时不要操作那台电脑" />
      <Form form={form} layout="vertical">
        {Object.entries(recipe?.vars ?? {}).map(([k, v]) => (
          <Form.Item key={k} name={["vars", k]} label={<FieldLabel zh={zhName(k, v)} field={k} />} extra={descOf(k, v)}
            rules={v.required ? [{ required: true, message: `${k} 必填` }] : undefined}
            valuePropName={typeof v.default === "boolean" ? "checked" : "value"}>
            {typeof v.default === "number" ? <InputNumber style={{ width: "100%" }} /> :
              typeof v.default === "boolean" ? <Switch /> : <Input />}
          </Form.Item>))}
        <Form.Item name="node_id" label="节点"
          extra={win ? "不选则任意一个能操作 Windows 控件的在线节点" : "不选则任意一个有桌面 AX 能力的在线节点"}>
          <Select allowClear placeholder="任意节点" options={ax.map((n) => ({
            value: n.id, label: `${n.name}${n.online ? "" : "（离线）"}`, disabled: !n.online }))} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function Recipes() {
  const { message } = App.useApp();
  const apps = useApps();
  const [list, setList] = useState<Recipe[]>([]);
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [drawer, setDrawer] = useState<{ open: boolean; recipe?: Recipe }>({ open: false });
  const [trying, setTrying] = useState<Recipe>();
  const appName = (bid: string) => apps.find((a) => a.bundle_id.toLowerCase() === bid.toLowerCase())?.name;

  const load = () => {
    setLoading(true);
    Promise.all([api.recipes(), api.nodes()]).then(([r, n]) => { setList(r); setNodes(n); }).finally(() => setLoading(false));
  };
  useEffect(load, []);
  const edit = (r: Recipe) => api.recipe(r.id).then((full) => setDrawer({ open: true, recipe: full }));

  return (
    <Card title="操作模板"
      extra={<Space>
        <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setDrawer({ open: true })}>新建操作模板</Button>
      </Space>}>
      <Typography.Paragraph type="secondary" style={{ marginTop: -4 }}>
        操作模板描述「打开哪个应用、怎么点、怎么输入、读哪里」。新建任务时选择插件「Mac 应用操作模板」或「Windows 应用操作模板」，再选模板、填变量即可。
      </Typography.Paragraph>
      <Table rowKey="id" loading={loading} dataSource={list} scroll={{ x: 1000 }} pagination={false}
        columns={[
          { title: "名称", width: 240, render: (_, r) => <Space direction="vertical" size={0}>
              <Space size={4}><Typography.Text strong>{r.title}</Typography.Text>{!r.enabled && <Tag>已停用</Tag>}</Space>
              <Typography.Text type="secondary" style={{ fontSize: 12, fontFamily: "monospace" }}>{r.name}</Typography.Text></Space> },
          { title: "系统", width: 110, render: (_, r) => r.system === "windows"
              ? <Tag icon={<WindowsOutlined />} color="blue">Windows</Tag> : <Tag icon={<AppleOutlined />}>macOS</Tag> },
          { title: "应用", width: 220, render: (_, r) => <Space direction="vertical" size={0}>
              <span>{appName(r.bundle_id) ?? "-"}</span>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.bundle_id}</Typography.Text></Space> },
          { title: "变量", render: (_, r) => Object.keys(r.vars).length ? <Space size={[0, 4]} wrap>
              {Object.entries(r.vars).map(([k, v]) => <Tooltip key={k} title={v.desc}><Tag color={v.required ? "blue" : undefined}>{k}</Tag></Tooltip>)}
            </Space> : "-" },
          { title: "步骤", dataIndex: "step_count", width: 70 },
          { title: "版本", dataIndex: "version", width: 70, render: (v) => `v${v}` },
          { title: "更新时间", dataIndex: "updated_at", width: 140, render: (v) => fmt(v) },
          { title: "操作", width: 260, fixed: "right", render: (_, r) => <Space>
              <Button type="primary" size="small" icon={<ExperimentOutlined />} disabled={!r.enabled} onClick={() => setTrying(r)}>试运行</Button>
              <Button size="small" icon={<EditOutlined />} onClick={() => edit(r)}>编辑</Button>
              <Popconfirm title="删除这个模板？" onConfirm={() => api.deleteRecipe(r.id).then(load).catch((e) => message.error(e.message))}>
                <Button size="small" danger icon={<DeleteOutlined />} /></Popconfirm>
            </Space> },
        ]} />
      <RecipeDrawer open={drawer.open} recipe={drawer.recipe} onClose={() => setDrawer({ open: false })}
        onSaved={() => { setDrawer({ open: false }); load(); }} />
      <TryModal recipe={trying} nodes={nodes} onClose={() => setTrying(undefined)} />
    </Card>
  );
}
