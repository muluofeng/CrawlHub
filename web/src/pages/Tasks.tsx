import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Alert, Anchor, App, Button, Card, Col, Descriptions, Drawer, Form, Grid, Input, InputNumber, Popconfirm, Radio, Row, Select, Space,
  Switch, Table, Tag, Tooltip, Typography,
} from "antd";
import { DeleteOutlined, EditOutlined, PlayCircleOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { Account, api, NodeInfo, PluginMeta, PluginParam, Recipe, RecipeVar, Task } from "../api";
import { commentSummary } from "../commentSummary";
import AppPicker from "../AppPicker";
import CronPicker from "../CronPicker";
import { describeCron } from "../cron";
import { expandIcon, CAP_LABEL, descOf, FieldLabel, fmt, paramSummary, RUN_MODE, SLOT_LABEL, StatusTag, usePolling, useShowCodes, zhName } from "../common";


/** 根据默认值类型渲染参数输入控件；数组/对象用 JSON 文本编辑 */
function paramKind(p: PluginParam | RecipeVar): "string" | "number" | "boolean" | "json" {
  const d = p.default;
  if (typeof d === "number") return "number";
  if (typeof d === "boolean") return "boolean";
  if (d !== null && typeof d === "object") return "json";
  return "string";
}

function TaskDrawer({ open, task, plugins, nodes, onClose, onSaved }: {
  open: boolean; task?: Task; plugins: Record<string, PluginMeta>; nodes: NodeInfo[];
  onClose: () => void; onSaved: () => void;
}) {
  const [form] = Form.useForm();
  const prevMode = useRef<string>();                  // 上一次的采集方式：切换时套推荐默认值
  const { message } = App.useApp();
  const [saving, setSaving] = useState(false);
  const [showCodes, setShowCodes] = useShowCodes();
  const plugin: string | undefined = Form.useWatch("plugin", form);
  const runMode: string | undefined = Form.useWatch("run_mode", form);
  const meta = plugin ? plugins[plugin] : undefined;
  const [recipes, setRecipes] = useState<Recipe[]>([]);
  useEffect(() => { if (open) api.recipes().then(setRecipes).catch(() => setRecipes([])); }, [open]);
  const [accts, setAccts] = useState<Account[]>([]);
  useEffect(() => { if (open) api.accounts().then(setAccts).catch(() => setAccts([])); }, [open]);
  const platAccts = accts.filter((a) => meta?.account_platform && a.platform === meta.account_platform);
  // 插件里声明 widget=recipe 的参数（mac_ax_flow 的 recipe），选中模板后按模板变量渲染 recipe_vars
  const recipeKey = Object.entries(meta?.params ?? {}).find(([, p]) => p.widget === "recipe")?.[0];
  const recipeName: string | undefined = Form.useWatch(["params", recipeKey ?? "__none__"], form);
  const recipe = recipes.find((r) => r.name === recipeName);
  // 参数里声明了 when 的（如抖音「账号主页」只在采集方式 = 账号主页时显示），按当前表单取值决定显示哪些
  const formParams: Record<string, unknown> = Form.useWatch("params", form) ?? {};
  const visible = (p: PluginParam) => !p.when || Object.entries(p.when).every(([wk, vals]) =>
    vals.includes(String(formParams[wk] ?? meta?.params?.[wk]?.default ?? "")));

  const toFormParams = (m: PluginMeta | undefined, values: Record<string, unknown>) => {
    const out: Record<string, unknown> = {};
    for (const [k, p] of Object.entries(m?.params ?? {})) {
      const v = k in values ? values[k] : p.default;
      out[k] = p.widget === "recipe_vars" ? { ...((v as object) ?? {}) }
        : paramKind(p) === "json" ? JSON.stringify(v ?? null) : v;
    }
    // 旧任务没有「哪些内容要抓评论」：填过评论门槛的就是「按数值」（和插件的判断一致）
    if (m?.params?.comment_gate_mode && !("comment_gate_mode" in values) &&
        (Number(values.comment_min_comments) > 0 || Number(values.comment_min_likes) > 0)) out.comment_gate_mode = "value";
    return out;
  };
  /** 新建任务 / 换插件：参数用默认值，再套上当前采集方式的推荐默认值 */
  const freshParams = (m: PluginMeta | undefined) => {
    const out = toFormParams(m, {});
    return { ...out, ...(m?.mode_defaults?.[String(out.mode ?? "")] ?? {}) };
  };
  const varsKey = Object.entries(meta?.params ?? {}).find(([, p]) => p.widget === "recipe_vars")?.[0];
  // 编辑已有任务时，任务里没填的模板变量补上模板默认值
  useEffect(() => {
    if (!open || !recipe || !varsKey) return;
    const cur = form.getFieldValue(["params", varsKey]) ?? {};
    const filled = { ...cur };
    for (const [k, v] of Object.entries(recipe.vars)) if (filled[k] === undefined || filled[k] === "") filled[k] = v.default ?? "";
    form.setFieldValue(["params", varsKey], filled);
  }, [open, recipe?.name, varsKey]);
  const onRecipeChange = (name: string) => {
    const r = recipes.find((x) => x.name === name);
    if (varsKey) form.setFieldValue(["params", varsKey],
      Object.fromEntries(Object.entries(r?.vars ?? {}).map(([k, v]) => [k, v.default ?? ""])));
    if (r && !form.getFieldValue("name")) form.setFieldValue("name", r.title);
  };

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    if (task) {
      const ps = toFormParams(plugins[task.plugin], task.params);
      form.setFieldsValue({ ...task, cron: task.cron ?? "", collect_mode: task.collect_mode ?? "full", params: ps });
      prevMode.current = ps.mode === undefined ? undefined : String(ps.mode);
    } else {
      // 默认选第一个能用的插件（跳过停用的和 ax_probe 这类内置隐藏插件）
      const first = Object.values(plugins).find((p) => p.enabled !== false && !p.hidden)?.name ?? Object.keys(plugins)[0];
      form.setFieldsValue({ plugin: first, run_mode: "random", priority: 0, enabled: true, cron: "", collect_mode: "full",
                            params: freshParams(plugins[first]) });
      const m0 = form.getFieldValue(["params", "mode"]);
      prevMode.current = m0 === undefined ? undefined : String(m0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, task]);

  const onPluginChange = (p: string) => {
    const ps = freshParams(plugins[p]);
    prevMode.current = ps.mode === undefined ? undefined : String(ps.mode);
    form.setFieldValue("params", ps);
  };

  // 切换采集方式（关键词 / 主页 / 指定内容）：没手动改过的参数换成这种方式的推荐默认值
  const curMode = formParams.mode === undefined ? undefined : String(formParams.mode);
  useEffect(() => {
    const prev = prevMode.current;
    prevMode.current = curMode;
    if (!open || !curMode || prev === undefined || prev === curMode) return;     // 刚打开 / 刚换插件：已经套过了
    const defs = meta?.mode_defaults?.[curMode];
    if (!defs) return;
    for (const [k, v] of Object.entries(defs))
      if (!form.isFieldTouched(["params", k])) form.setFieldValue(["params", k], v);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [curMode]);

  // 一个插件参数的输入控件（按 when 决定显不显示）
  const renderParam = ([k, p]: [string, PluginParam]) => {
              const kind = paramKind(p);
              if (!visible(p)) return null;
              if (p.widget === "recipe") return (
                <Form.Item key={k} name={["params", k]} label={<FieldLabel zh={zhName(k, p)} field={k} />}
                  rules={[{ required: true, message: "请选择模板" }]}
                  extra={recipes.length === 0 ? <span>还没有模板，先到 <Link to="/recipes">操作模板</Link> 页新建</span> : recipe ?
                    <span>应用 {recipe.bundle_id} · {recipe.step_count} 步 · v{recipe.version}</span> : descOf(k, p)}
                  // 选错系统的模板（比如旧任务）也要提示出来
                  validateStatus={recipe && (recipe.system ?? "macos") !== (p.system ?? "macos") ? "error" : undefined}
                  help={recipe && (recipe.system ?? "macos") !== (p.system ?? "macos")
                    ? `这是 ${recipe.system === "windows" ? "Windows" : "macOS"} 模板，这个插件跑不了，请换一个` : undefined}>
                  <Select showSearch optionFilterProp="label" onChange={onRecipeChange} placeholder="选择操作模板"
                    options={recipes.filter((r) => r.enabled && (r.system ?? "macos") === (p.system ?? "macos"))
                      .map((r) => ({ value: r.name, label: `${r.title}（${r.name}）` }))} />
                </Form.Item>);
              if (p.widget === "recipe_vars") return !recipe ? null : Object.keys(recipe.vars).length === 0 ? (
                <Typography.Paragraph key={k} type="secondary">这个模板没有变量</Typography.Paragraph>) : (
                <Card key={k} size="small" type="inner" title={<FieldLabel zh={zhName(k, p)} field={k} />} style={{ marginBottom: 16 }}>
                  {Object.entries(recipe.vars).map(([vk, vp]) => {
                    const vkind = paramKind(vp);
                    return (
                      <Form.Item key={vk} name={["params", k, vk]} valuePropName={vkind === "boolean" ? "checked" : "value"}
                        label={<FieldLabel zh={zhName(vk, vp)} field={vk} />} extra={descOf(vk, vp)}
                        rules={vp.required ? [{ required: true, message: `请填写${zhName(vk, vp)}` }] : undefined}>
                        {vkind === "number" ? <InputNumber style={{ width: "100%" }} /> : vkind === "boolean" ? <Switch /> : <Input />}
                      </Form.Item>);
                  })}
                </Card>);
              return (
                <Form.Item key={k} name={["params", k]} label={<FieldLabel zh={zhName(k, p)} field={k} />} extra={descOf(k, p)}
                  valuePropName={kind === "boolean" ? "checked" : "value"}
                  rules={p.required ? [{ required: true, message: `请填写${zhName(k, p)}` }] : undefined}>
                  {p.widget === "mac_app" ? <AppPicker /> : p.widget === "textarea" ? (
                    <Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} placeholder="每行一个" />
                  ) : p.options ? (
                    <Select options={p.options.map((o) => ({ value: o.value, label: <span>{o.label}
                      {showCodes && o.value && <Typography.Text type="secondary" style={{ marginLeft: 6, fontSize: 12 }}>{o.value}</Typography.Text>}</span> }))} />
                  ) : kind === "number" ? <InputNumber style={{ width: "100%" }} /> :
                    kind === "boolean" ? <Switch /> :
                      kind === "json" ? <Input style={{ fontFamily: "monospace" }} /> : <Input />}
                </Form.Item>
              );
  };
  // 按组显示：META 里有 groups 的插件（5 个平台采集）分组折叠显示；没有的照旧平铺
  const paramEntries = Object.entries(meta?.params ?? {});
  const accountsField = meta?.account_platform ? (
    <Form.Item name="accounts" label={<FieldLabel zh="使用账号" field="accounts" />}
      extra={platAccts.length === 0 ? "还没有这个平台的账号：到「账号」页添加并扫码登录" :
        "不选 = 用全部可用账号。运行时自动挑「有效、今天还有额度、没在用」的那个；额度用完会换下一个从断点接着采。只选一个就固定用这个号。"}>
      <Select mode="multiple" allowClear placeholder="全部可用账号"
        options={platAccts.map((a) => ({
          value: a.id,
          label: <span>{a.label}<Typography.Text type="secondary" style={{ marginLeft: 6, fontSize: 12 }}>
            {a.node_name} · {a.status === "unknown" && a.profile !== a.platform ? "未登录" : a.status_text}{a.exhausted_today ? " · 今天额度已用完" : ""}</Typography.Text></span>,
        }))} />
    </Form.Item>) : null;
  const grouped = !!meta?.groups?.length;
  // 宽字段（多行输入、模板、JSON）占整行，其余两列排
  const isWide = (p: PluginParam) => p.widget === "textarea" || p.widget === "recipe" || p.widget === "recipe_vars" || paramKind(p) === "json";
  const cells = (entries: [string, PluginParam][]) => {
    const out: React.ReactNode[] = [];
    for (const e of entries) {
      const el = renderParam(e);
      if (!el) continue;
      if (ROW_BREAK.has(e[0]) && out.length) out.push(<Col key={`br-${e[0]}`} span={24} />);   // 另起一行
      out.push(<Col key={e[0]} xs={24} md={isWide(e[1]) ? 24 : 12}>{el}</Col>);
    }
    return out;
  };
  // 组内排序：评论组按「抓哪些 → 抓多少、存哪些 → 回复」三行排，相关的放在一起
  const inGroup = (key: string) => {
    const es = paramEntries.filter(([, p]) => (p.group ?? "other") === key);
    const order = GROUP_ORDER[key];
    if (!order) return es;
    const idx = (k: string) => (order.includes(k) ? order.indexOf(k) : order.length);
    return es.slice().sort((a, b) => idx(a[0]) - idx(b[0]));
  };
  type Section = { key: string; title: string; desc?: string; collapsed?: boolean; extra?: React.ReactNode; body: React.ReactNode };
  const paramSections: Section[] = !meta ? [] : grouped ? (meta.groups ?? []).map((g): Section | null => {
    const fs = cells(inGroup(g.key));
    const acc = g.key === "access" && accountsField && !formParams.guest_mode ? accountsField : null;
    if (fs.length === 0 && !acc) return null;
    return { key: g.key, title: g.title, desc: g.desc, collapsed: g.collapsed,
             body: <>
               {g.key === "comment" && <Alert type="info" showIcon style={{ marginBottom: 16 }}
                 message={commentSummary(meta, { ...Object.fromEntries(paramEntries.map(([k, p]) => [k, p.default])), ...formParams })} />}
               <Row gutter={16}>{fs}{acc && <Col span={24}>{acc}</Col>}</Row></> };
  }).filter((x): x is Section => x !== null) : [{
    key: "params", title: "插件参数",
    body: <Row gutter={16}>{cells(paramEntries)}{accountsField && <Col span={24}>{accountsField}</Col>}</Row> }];
  const [openSec, setOpenSec] = useState<Record<string, boolean>>({});     // 默认收起的组（请求节奏）点开后的状态
  const scrollRef = useRef<HTMLDivElement>(null);
  const screens = Grid.useBreakpoint();

  const submit = async () => {
    const v = await form.validateFields();
    const allParams = form.getFieldValue("params") ?? {};          // 含折叠起来的分组里的参数
    const params: Record<string, unknown> = {};
    for (const [k, p] of Object.entries(meta?.params ?? {})) {
      let val = allParams[k];
      if (p.widget === "recipe_vars") { params[k] = { ...(form.getFieldValue(["params", k]) ?? {}), ...(val ?? {}) }; continue; }
      if (paramKind(p) === "json") {
        try { val = JSON.parse(val || "null"); } catch {
          message.error(`参数 ${k} 不是合法 JSON`); return;
        }
      }
      params[k] = val;
    }
    setSaving(true);
    try {
      await api.saveTask({ ...v, params, cron: v.cron || null, node_ids: v.node_ids ?? [], accounts: v.accounts ?? [] }, task?.id);
      message.success("已保存");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const capTags = meta && <Space size={4} wrap>
    {(meta.capabilities ?? []).map((c) => <Tooltip key={c} title={`需要节点能力 ${c}`}><Tag>{CAP_LABEL[c] ?? c}</Tag></Tooltip>)}
    <Tooltip title={`占用槽位 ${meta.slot ?? "browser"}`}><Tag color="blue">{SLOT_LABEL[meta.slot ?? "browser"] ?? meta.slot}</Tag></Tooltip></Space>;
  const sections: Section[] = [
    { key: "basic", title: "基本信息", extra: capTags, body: (
      <Row gutter={16}>
        <Col xs={24} md={12}>
          <Form.Item name="name" label={<FieldLabel zh="任务名称" field="name" />} rules={[{ required: true, message: "请填写任务名称" }]}>
            <Input placeholder="如：知乎-大模型" /></Form.Item></Col>
        <Col xs={24} md={12}>
          <Form.Item name="plugin" label={<FieldLabel zh="采集插件" field="plugin" />} rules={[{ required: true, message: "请选择插件" }]}>
            <Select onChange={onPluginChange} options={Object.values(plugins)
              .filter((p) => (p.enabled !== false && !p.hidden) || p.name === task?.plugin).map((p) => ({
              value: p.name, label: <span>{p.title ?? p.name} {showCodes && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{p.name}</Typography.Text>}</span>,
            }))} />
          </Form.Item></Col>
      </Row>) },
    ...paramSections,
    { key: "run", title: "运行设置", desc: "什么时候跑、在哪台节点跑、结果怎么对比", body: (
      <Row gutter={16}>
        <Col span={24}>
          <Form.Item name="cron" label={<FieldLabel zh="定时" field="cron" />}
            tooltip="按控制中心电脑的时间。选「不定时」就只能手动运行">
            <CronPicker /></Form.Item></Col>
        <Col xs={12} md={6}>
          <Form.Item name="priority" label={<FieldLabel zh="优先级" field="priority" />} tooltip="数字越大越先执行"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
        <Col xs={12} md={6}>
          <Form.Item name="enabled" label={<FieldLabel zh="启用" field="enabled" />} valuePropName="checked"><Switch /></Form.Item></Col>
        <Col xs={24} md={12}>
          <Form.Item name="run_mode" label={<FieldLabel zh="运行模式" field="run_mode" />}>
            <Radio.Group optionType="button" options={[
              { value: "random", label: "任意节点" }, { value: "selected", label: "指定节点" }, { value: "all", label: "全部节点" },
            ]} />
          </Form.Item></Col>
        <Col xs={24} md={12}>
          <Form.Item name="collect_mode" label={<FieldLabel zh="采集模式" field="collect_mode" />}
            extra="全量：每轮从头翻到尾，能识别新增、修改、删除。增量：只采新内容，只识别新增和修改。">
            <Radio.Group optionType="button" options={[
              { value: "full", label: "全量" }, { value: "incremental", label: "增量" },
            ]} />
          </Form.Item></Col>
        {runMode === "selected" && <Col span={24}>
          <Form.Item name="node_ids" label={<FieldLabel zh="指定节点" field="node_ids" />} extra="节点离线时任务会等待，不会切换到其他节点"
            rules={[{ required: true, message: "请选择节点" }]}>
            <Select mode="multiple" options={nodes.map((n) => ({ value: n.id, label: `${n.name}${n.online ? "" : "（离线）"}` }))} />
          </Form.Item></Col>}
      </Row>) },
  ];

  return (
    <Drawer title={task ? `编辑任务 #${task.id}` : "新建任务"} width="min(1120px, 96vw)" open={open} onClose={onClose} destroyOnClose
      styles={{ body: { padding: 0, display: "flex", overflow: "hidden" } }}
      extra={<Space>
        <Tooltip title="在中文名后面显示英文字段名（name、plugin、mode…），对照接口或排查问题时用">
          <Space size={6}><Switch size="small" checked={showCodes} onChange={setShowCodes} />
            <Typography.Text type="secondary" style={{ fontSize: 13 }}>显示字段名</Typography.Text></Space></Tooltip>
        <Button onClick={onClose}>取消</Button><Button type="primary" loading={saving} onClick={submit}>保存</Button></Space>}>
      {screens.md && (
        <div style={{ width: 168, flex: "none", borderRight: "1px solid var(--ch-border)", padding: "16px 8px", overflowY: "auto" }}>
          <Anchor affix={false} targetOffset={16} getContainer={() => scrollRef.current ?? window}
            onClick={(e) => e.preventDefault()}
            items={sections.map((sec) => ({ key: sec.key, href: `#task-sec-${sec.key}`, title: sec.title }))} />
        </div>)}
      <div ref={scrollRef} style={{ flex: 1, overflowY: "auto", padding: "16px 24px" }}>
        {Object.keys(plugins).length === 0 && (
          <Alert type="warning" showIcon style={{ marginBottom: 16 }}
            message="还没有节点上报插件" description="请先在「节点」页新建节点并启动 Agent。" />
        )}
        <Form form={form} layout="vertical">
          {sections.map((sec) => {
            const shown = !sec.collapsed || openSec[sec.key];
            return (
              <Card key={sec.key} id={`task-sec-${sec.key}`} size="small" style={{ marginBottom: 16 }}
                title={<Space size={8} wrap><span>{sec.title}</span>
                  {sec.desc && <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>{sec.desc}</Typography.Text>}</Space>}
                extra={sec.collapsed ? <Button type="link" size="small" onClick={() => setOpenSec((o) => ({ ...o, [sec.key]: !shown }))}>
                  {shown ? "收起" : "展开"}</Button> : sec.extra}
                styles={{ body: shown ? undefined : { display: "none" } }}>
                {sec.body}
              </Card>);
          })}
        </Form>
      </div>
    </Drawer>
  );
}

const GROUP_ORDER: Record<string, string[]> = {
  comment: ["comment_gate_mode", "comment_rank_top", "comment_min_comments", "comment_min_likes", "comment_gate_logic",
            "max_comments", "comment_keep_min_likes", "with_sub_comments", "max_sub_comments"],
};
const ROW_BREAK = new Set(["max_comments", "with_sub_comments"]);

export default function Tasks() {
  const nav = useNavigate();
  const { message } = App.useApp();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [plugins, setPlugins] = useState<Record<string, PluginMeta>>({});
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [drawer, setDrawer] = useState<{ open: boolean; task?: Task }>({ open: false });

  const load = () => {
    setLoading(true);
    Promise.all([api.tasks(), api.plugins(), api.nodes()])
      .then(([t, p, n]) => { setTasks(t); setPlugins(p); setNodes(n); })
      .finally(() => setLoading(false));
  };
  useEffect(load, []);
  usePolling(() => api.tasks().then(setTasks), 5000);

  const run = async (t: Task) => {
    try {
      const runs = await api.runTask(t.id);
      const resumed = runs.filter((r) => r.resumed);
      if (resumed.length) message.success(`上一轮没跑完，接着运行 #${resumed.map((r) => r.id).join("、#")} 的断点继续（要从头来，先在运行详情页点「放弃断点」）`, 6);
      else message.success(`已提交 ${runs.length} 个运行`);
      nav(runs.length === 1 ? `/runs/${runs[0].id}` : `/runs?task_id=${t.id}`);
    } catch (e) { message.error((e as Error).message); }
  };

  const nodeName = useMemo(() => Object.fromEntries(nodes.map((n) => [n.id, n.name])), [nodes]);

  // 筛选（前端过滤，条件记在地址栏里，刷新不丢）
  const [sp, setSp] = useSearchParams();
  const q = sp.get("q") ?? "", fMode = sp.get("run_mode") ?? undefined, fLast = sp.get("last") ?? undefined;
  const fPlugin = sp.get("plugin") ?? undefined, fEnabled = sp.get("enabled") ?? undefined;
  const setF = (k: string, v?: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }); };
  const LAST: Record<string, { label: string; match: (s?: string) => boolean }> = {
    success: { label: "成功", match: (s) => s === "success" },
    failed: { label: "失败", match: (s) => s === "failed" || s === "expired" },
    active: { label: "进行中", match: (s) => s === "queued" || s === "running" || s === "waiting_human" },
    stopped: { label: "已停止 / 暂停", match: (s) => s === "cancelled" || s === "paused" },
    never: { label: "从没运行过", match: (s) => !s },
  };
  const shown = useMemo(() => {
    const kw = q.trim().toLowerCase();
    return tasks.filter((t) => {
      if (fMode && t.run_mode !== fMode) return false;
      if (fPlugin && t.plugin !== fPlugin) return false;
      if (fEnabled && String(t.enabled) !== fEnabled) return false;
      if (fLast && !LAST[fLast]?.match(t.last_run?.status)) return false;
      if (!kw) return true;
      const hay = [String(t.id), t.name, t.plugin, plugins[t.plugin]?.title ?? "", JSON.stringify(t.params ?? {})].join(" ").toLowerCase();
      return kw.split(/\s+/).every((w) => hay.includes(w));
    });
  }, [tasks, plugins, q, fMode, fLast, fPlugin, fEnabled]);
  const filtered = !!(q || fMode || fLast || fPlugin || fEnabled);
  const [kwInput, setKwInput] = useState(q);

  return (
    <Card title="采集任务" extra={<Space>
      <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
      <Button type="primary" icon={<PlusOutlined />} onClick={() => setDrawer({ open: true })}>新建任务</Button>
    </Space>}>
      <Space wrap style={{ marginBottom: 16 }}>
        <Input.Search allowClear placeholder="搜任务名 / 插件 / 关键词 / 链接" style={{ width: 280 }} value={kwInput}
          onSearch={(v) => setF("q", v.trim())} onChange={(e) => { setKwInput(e.target.value); if (!e.target.value) setF("q"); }} />
        <Select allowClear showSearch optionFilterProp="label" placeholder="插件" style={{ width: 180 }} value={fPlugin}
          onChange={(v) => setF("plugin", v)}
          options={Array.from(new Set(tasks.map((t) => t.plugin))).map((p) => ({ value: p, label: (plugins[p]?.title ?? p).replace(/（.*）$/, "") }))} />
        <Select allowClear placeholder="运行模式" style={{ width: 120 }} value={fMode} onChange={(v) => setF("run_mode", v)}
          options={Object.entries(RUN_MODE).map(([value, label]) => ({ value, label }))} />
        <Select allowClear placeholder="最近运行" style={{ width: 140 }} value={fLast} onChange={(v) => setF("last", v)}
          options={Object.entries(LAST).map(([value, o]) => ({ value, label: o.label }))} />
        <Select allowClear placeholder="启用状态" style={{ width: 110 }} value={fEnabled} onChange={(v) => setF("enabled", v)}
          options={[{ value: "true", label: "启用中" }, { value: "false", label: "已停用" }]} />
        {filtered && <>
          <Typography.Text type="secondary">筛出 {shown.length} / {tasks.length} 个</Typography.Text>
          <Button type="link" onClick={() => { setKwInput(""); setSp(new URLSearchParams(), { replace: true }); }}>清空筛选</Button></>}
      </Space>
      <Table rowKey="id" loading={loading} dataSource={shown} scroll={{ x: 1250 }} tableLayout="fixed"
        expandable={{ expandIcon, expandedRowRender: (t) => (
          <Descriptions size="small" column={2} bordered>
            {paramSummary(plugins[t.plugin], t.params).map(([k, v]) => (
              <Descriptions.Item key={k} label={k}><span style={{ whiteSpace: "pre-wrap" }}>{v}</span></Descriptions.Item>))}
            <Descriptions.Item label="原始参数" span={2}>
              <Typography.Paragraph type="secondary" style={{ margin: 0, fontSize: 12, fontFamily: "ui-monospace, Menlo, monospace" }}
                ellipsis={{ rows: 1, expandable: "collapsible", symbol: (o: boolean) => (o ? "收起" : "展开") }}>
                {JSON.stringify(t.params)}</Typography.Paragraph></Descriptions.Item>
          </Descriptions>) }}
        columns={[
          { title: "ID", dataIndex: "id", width: 64 },
          { title: "名称", dataIndex: "name", width: 170, render: (v, t) => <Space wrap size={4}>
              <Typography.Text strong>{v}</Typography.Text>{!t.enabled && <Tag>已停用</Tag>}</Space> },
          { title: "插件", dataIndex: "plugin", width: 190, render: (p) => (
              <Space direction="vertical" size={0} style={{ maxWidth: "100%" }}>
                <Typography.Text ellipsis={{ tooltip: plugins[p]?.title ?? p }} style={{ maxWidth: 180 }}>
                  {(plugins[p]?.title ?? p).replace(/（.*）$/, "")}</Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12, fontFamily: "ui-monospace, Menlo, monospace" }}>{p}</Typography.Text>
              </Space>) },
          { title: "关键参数", width: 260, ellipsis: { showTitle: false }, render: (_, t) => {
              const all = paramSummary(plugins[t.plugin], t.params);
              const short = all.slice(0, 3).map(([k, v]) => `${k}：${v}`).join(" · ");
              return <Tooltip title={<div>{all.map(([k, v]) => <div key={k}>{k}：{v}</div>)}</div>}>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{short || "-"}</Typography.Text></Tooltip>;
            } },
          { title: "运行模式", width: 100, render: (_, t) => t.run_mode === "selected"
              ? <Tooltip title={t.node_ids.map((i) => nodeName[i]).join("、")}>{RUN_MODE[t.run_mode]}</Tooltip>
              : RUN_MODE[t.run_mode] },
          { title: "定时", dataIndex: "cron", width: 140, render: (c) => c
              ? <Tooltip title={<span style={{ fontFamily: "monospace" }}>{c}</span>}><Tag color="purple" style={{ whiteSpace: "normal" }}>{describeCron(c)}</Tag></Tooltip> : "-" },
          { title: "最近运行", width: 170, render: (_, t) => t.last_run
              ? <Space direction="vertical" size={0}><Link to={`/runs/${t.last_run.id}`}><StatusTag status={t.last_run.status} /></Link>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>{fmt(t.last_run.created_at)} · {t.last_run.item_count} 条</Typography.Text></Space>
              : "-" },
          { title: "操作", fixed: "right", width: 250, render: (_, t) => (
            <Space>
              <Button type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => run(t)}>运行</Button>
              <Button size="small" icon={<EditOutlined />} onClick={() => setDrawer({ open: true, task: t })}>编辑</Button>
              <Popconfirm title="删除这个任务？" onConfirm={() => api.deleteTask(t.id).then(load).catch((e) => message.error(e.message))}>
                <Button size="small" danger icon={<DeleteOutlined />} />
              </Popconfirm>
            </Space>) },
        ]} />
      <TaskDrawer open={drawer.open} task={drawer.task} plugins={plugins} nodes={nodes}
        onClose={() => setDrawer({ open: false })} onSaved={() => { setDrawer({ open: false }); load(); }} />
    </Card>
  );
}
