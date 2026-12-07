// 管理接口封装：使用 Session Cookie 鉴权，401 时跳转登录页
export type RunStatus = "queued" | "running" | "waiting_human" | "success" | "failed" | "cancelled" | "paused";

export interface PluginParam {
  default?: unknown; required?: boolean; label?: string; desc?: string; widget?: "mac_app" | "recipe" | "recipe_vars" | "textarea";
  system?: "macos" | "windows";      // widget=recipe：只能选这个系统的模板（不写为 macos）
  options?: { value: string; label: string }[];
  when?: Record<string, string[]>;   // 只在其他参数取这些值时显示（如 {mode: ["creator"]}）
  group?: string;                    // 所属分组（见 PluginMeta.groups）
}
/** 参数分组：任务表单按组显示 */
export interface ParamGroup { key: string; title: string; desc?: string; collapsed?: boolean }
export interface PluginMeta {
  name: string; enabled?: boolean; hidden?: boolean; kind?: string; account_platform?: string; title?: string; version?: string; capabilities?: string[]; slot?: string;
  params?: Record<string, PluginParam>; fields?: Record<string, string>; groups?: ParamGroup[];
  noun?: string;                                                    // 这个平台怎么称呼一条内容：作品 / 笔记 / 视频…
  mode_defaults?: Record<string, Record<string, unknown>>;          // 各采集方式的推荐默认值
}
export interface NodeInfo {
  id: number; name: string; enabled: boolean; online: boolean; os?: string; hostname?: string;
  capabilities: string[]; plugins: string[]; slots: Record<string, number>; last_heartbeat?: string; busy: number;
  app_count?: number;
}
export interface AppInfo { bundle_id: string; name: string; running: boolean; nodes: string[] }
export interface RecipeVar { default?: unknown; required?: boolean; label?: string; desc?: string }
export interface Recipe {
  id: number; name: string; title: string; bundle_id: string; system?: "macos" | "windows"; version: number; enabled: boolean; updated_at: string;
  step_count: number; vars: Record<string, RecipeVar>; definition?: Record<string, any>;
}
export interface Task {
  id: number; name: string; plugin: string; params: Record<string, unknown>; run_mode: "random" | "selected" | "all";
  node_ids: number[]; priority: number; cron?: string | null; enabled: boolean; created_at: string;
  collect_mode?: "full" | "incremental"; accounts?: number[];
  last_run?: { id: number; status: RunStatus; created_at: string; item_count: number } | null;
}
export interface Run {
  id: number; task_id: number; task_name?: string; trigger: string; plugin: string; params: Record<string, unknown>;
  status: RunStatus; node_id?: number; node_name?: string; pinned_node_id?: number; pinned_node_name?: string;
  human_message?: string; cancel_requested: boolean; error_type?: string; error?: string; item_count: number;
  created_at: string; started_at?: string; finished_at?: string;
  complete?: boolean | null; incomplete_reason?: string | null; stats?: RunStats | null; kind?: "collect" | "probe" | "account";
  resumable?: boolean; has_checkpoint?: boolean; resumed?: boolean;   // 能否从断点继续；这次「运行任务」是不是接着上一轮
}
export type ChangeKind = "added" | "updated" | "unchanged" | "restored" | "missing" | "removed";
export type RunStats = Partial<Record<ChangeKind, number>> & { judged_delete?: boolean; mode?: string; scopes?: number };
export interface ResultChange {
  id: number; run_id: number; scope_id?: number; item_id: number; change: ChangeKind;
  diff?: Record<string, any> | null; created_at: string; item?: ResultItem | null;
  parent?: { id: number; title: string; url?: string } | null;   // 评论所属的内容
}
export interface RunChanges {
  stats: RunStats; complete?: boolean | null; incomplete_reason?: string | null; collect_mode: string;
  miss_to_delete: number; total: number; items: ResultChange[];
  scopes: { id: number; scope_key: string; keyword?: string; baseline_run_id?: number; item_count: number; last_complete_at?: string }[];
}
export interface Attempt {
  id: number; node_id: number; node_name?: string; attempt_no: number; status: string; error_type?: string; profile?: string | null;
  error?: string; lease_expires_at: string; started_at: string; finished_at?: string;
}
export interface RunDetail extends Run {
  alert_count?: number;   // 这次运行的告警条数
  live_count: number; live_stats?: RunStats; output?: Record<string, any> | null; platforms?: string[]; qrcode_url?: string | null; attempts: Attempt[];
  artifacts: { id: number; kind: string; filename: string; url: string; created_at: string }[];
}
export interface LogLine { id: number; attempt_id: number; ts: string; level: string; message: string }
export interface ResultItem {
  id: number; platform: string; item_type: string; item_key: string; keyword?: string;
  data: Record<string, any>; raw?: unknown; first_run_id: number; last_run_id: number; first_seen: string; last_seen: string;
  status?: "active" | "missing" | "deleted"; changed_at?: string | null; history?: ResultChange[];
}
export interface Stats {
  nodes_total: number; nodes_online: number; tasks_total: number; active_runs: number; waiting_human: number;
  runs_24h: Record<string, number>; results_total: number; results_by_platform: Record<string, number>;
}
export interface Page<T> { total: number; items: T[] }
/** 有专用表的媒体平台（如知乎） */
/** 平台展示配置：平台表列名 → 通用含义（标题、作者、封面……）、指标列、类型标签、评论字段 */
export interface PlatformUI {
  content: Record<string, string>;
  metrics: { field: string; label: string; sort?: string; comments?: boolean }[];
  types: { value: string; label: string; color: string }[];
  comment: Record<string, string>;
}
export interface PlatformStore {
  name: string; title: string; content_label: string; total: number; keywords: string[];
  sorts: { value: string; label: string }[]; content_key: string; comment_key: string; ui: PlatformUI;
}

export interface Account {
  id: number; node_id: number; node_name?: string; node_online: boolean; platform: string; platform_title: string;
  plugin: string; status: "unknown" | "active" | "expired" | "verify" | "risk"; status_text: string;
  user_name?: string | null; user_url?: string | null; enabled: boolean; today_requests?: number | null;
  daily_limit?: number | null; last_check_at?: string | null; last_ok_at?: string | null; last_run_id?: number | null;
  message?: string | null; fail_streak: number; pending: boolean; profile: string; label: string;
  exhausted_today: boolean; cooldown_until?: string | null; cooldown_text?: string | null; cooldown_hours?: number | null; last_used_at?: string | null; usable?: boolean;
  effective_limit?: number; default_limit?: number; limit_default?: boolean;
  proxy?: string | null; proxy_error?: string | null;   // 绑定的代理（脱敏，不含密码）；代理连不上的原因
  ramp_factor?: number;                                 // 新账号逐步加额度：今天按默认上限的多少（1 = 不打折）
  shared_exit?: string[];                               // 和这些账号走同一个出口 IP
  pending_action?: "check" | "login" | null; pending_run_id?: number | null; pending_status?: string | null;
}
export interface NotifyChannel {
  id: number; name: string; type: string; type_text: string; url: string; has_secret: boolean; events: string[];
  enabled: boolean; created_at: string;
}
export interface NotifyLog {
  id: number; channel?: string | null; event: string; event_text: string; title: string; text?: string; url?: string;
  ok: boolean; error?: string | null; created_at: string;
}
export interface SystemSettings {
  public_url: string; patrol_hours: number; dedupe_hours: number;
  alert_retention_days: number; log_retention_days: number;     // 告警记录、运行日志和附件保留天数
  media_dir?: string; media_dir_default?: string;               // 图片 / 视频保存目录（空 = 默认目录）
  // 采集保护
  breaker_enabled?: boolean; breaker_accounts?: number; breaker_window_minutes?: number; breaker_pause_hours?: number;
  active_hours?: string; ramp_days?: number;
}
/** 采集保护状态：正在熔断的平台、是否在采集时段 */
export interface GuardStatus {
  circuits: Record<string, { until: string; reason: string; title: string }>;
  active_hours: string; in_hours: boolean;
}
/** 远程人工验证：节点浏览器的实时画面 */
export interface LiveInfo { active: boolean; attempt_id?: number; w?: number; h?: number; url?: string; reason?: string; age?: number; pending?: number }
/** 远程操作：坐标是相对画面的比例（0～1），拖动轨迹每个点带从按下开始的毫秒数 */
export type LiveEvent =
  | { type: "click"; x: number; y: number }
  | { type: "drag"; points: [number, number, number][] }
  | { type: "down"; x: number; y: number }
  | { type: "moves"; points: [number, number, number][] }   // 实时拖动：[x, y, 距上一个点的毫秒]
  | { type: "up"; x: number; y: number }
  | { type: "type"; text: string }
  | { type: "key"; key: string }
  | { type: "scroll"; dy: number }
  | { type: "reload" }
  | { type: "end" };
/** 告警记录：运行中调第三方平台时的异常 */
export interface AlertRow {
  id: number; created_at: string; level: "warning" | "error"; category: string; category_text: string;
  platform?: string | null; platform_title?: string | null; plugin?: string | null; node_id?: number | null; node_name?: string | null;
  task_id?: number | null; task_name?: string | null; run_id?: number | null; attempt_id?: number | null; profile?: string | null;
  message: string; detail?: Record<string, unknown> | null;
}
export interface AlertSummary {
  categories: Record<string, string>; by_category: Record<string, number>; by_platform: Record<string, number>;
  levels: { warning: number; error: number }; retention_days: number;
}

export type RemoteMode = "off" | "update" | "all";
export interface PluginPackage {
  id: number; name: string; version: string; sha256: string; size: number; note?: string | null; created_at: string;
  title?: string;
}
export interface PluginDeploy {
  id: number; package_id: number; node_id: number; node_name?: string; name: string; version: string;
  prev_version?: string | null; status: "pending" | "installing" | "waiting" | "installed" | "failed" | "cancelled";
  message?: string | null; created_at: string; updated_at: string; finished_at?: string | null;
}
export interface ManagedPlugin {
  name: string; title: string; builtin?: boolean; category?: "internal" | "external"; version?: string; versions: string[]; version_mismatch: boolean;
  capabilities: string[]; slot: string; params: Record<string, PluginParam>; fields: Record<string, string>;
  enabled: boolean; task_count: number; runs_7d: { success: number; failed: number; total: number };
  last_run_at?: string | null; active_deploys: number; packages: PluginPackage[];
  nodes: { id: number; name: string; online: boolean; version?: string; remote: RemoteMode }[];
}
export interface PluginOverview {
  plugins: ManagedPlugin[];
  nodes: { id: number; name: string; online: boolean; remote: RemoteMode; plugins: Record<string, string | undefined> }[];
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;   // 上传文件时由浏览器设置 multipart 边界
  const res = await fetch(url, {
    method,
    credentials: "same-origin",
    headers: body !== undefined && !form ? { "Content-Type": "application/json" } : undefined,
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
  });
  if (res.status === 401 && !url.startsWith("/api/v1/auth/")) {
    if (location.pathname !== "/login") location.href = "/login";
    throw new ApiError(401, "需要登录");
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* 非 JSON */ }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

const qs = (p: Record<string, unknown>) =>
  new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => [k, String(v)])).toString();

export const api = {
  login: (password: string) => request("POST", "/api/v1/auth/login", { password }),
  logout: () => request("POST", "/api/v1/auth/logout"),
  me: () => request<{ admin: boolean }>("GET", "/api/v1/auth/me"),

  stats: () => request<Stats>("GET", "/api/v1/stats"),
  nodes: () => request<NodeInfo[]>("GET", "/api/v1/nodes"),
  createNode: (name: string) => request<{ node: NodeInfo; token: string }>("POST", "/api/v1/nodes", { name }),
  toggleNode: (id: number) => request("POST", `/api/v1/nodes/${id}/toggle`),
  resetToken: (id: number) => request<{ token: string }>("POST", `/api/v1/nodes/${id}/reset-token`),
  deleteNode: (id: number) => request("DELETE", `/api/v1/nodes/${id}`),
  plugins: () => request<Record<string, PluginMeta>>("GET", "/api/v1/plugins"),
  apps: (nodeId?: number, system?: "macos" | "windows") => request<AppInfo[]>("GET", `/api/v1/apps?${qs({ node_id: nodeId, system })}`),

  recipes: () => request<Recipe[]>("GET", "/api/v1/recipes"),
  recipe: (id: number) => request<Recipe>("GET", `/api/v1/recipes/${id}`),
  recipeDoc: () => request<{ actions: Record<string, string>; selector_fields: string[] }>("GET", "/api/v1/recipes/doc"),
  saveRecipe: (r: { name: string; title: string; definition: unknown; enabled: boolean }, id?: number) =>
    id ? request<Recipe>("PUT", `/api/v1/recipes/${id}`, r) : request<Recipe>("POST", "/api/v1/recipes", r),
  deleteRecipe: (id: number) => request("DELETE", `/api/v1/recipes/${id}`),
  tryRecipe: (id: number, vars: Record<string, unknown>, nodeId?: number) =>
    request<Run[]>("POST", `/api/v1/recipes/${id}/try`, { vars, node_id: nodeId ?? null }),

  tasks: () => request<Task[]>("GET", "/api/v1/tasks"),
  saveTask: (t: Partial<Task>, id?: number) =>
    id ? request<Task>("PUT", `/api/v1/tasks/${id}`, t) : request<Task>("POST", "/api/v1/tasks", t),
  deleteTask: (id: number) => request("DELETE", `/api/v1/tasks/${id}`),
  runTask: (id: number) => request<Run[]>("POST", `/api/v1/tasks/${id}/run`),

  runs: (p: { task_id?: number; status?: string; kind?: string; plugin?: string; start?: string; end?: string;
              page?: number; size?: number }) =>
    request<Page<Run>>("GET", `/api/v1/runs?${qs(p)}`),
  run: (id: number) => request<RunDetail>("GET", `/api/v1/runs/${id}`),
  logs: (id: number, afterId: number) => request<LogLine[]>("GET", `/api/v1/runs/${id}/logs?after_id=${afterId}`),
  cancelRun: (id: number) => request("POST", `/api/v1/runs/${id}/cancel`),
  liveInfo: (id: number) => request<LiveInfo>("GET", `/api/v1/runs/${id}/live`),
  liveEvents: (id: number, events: LiveEvent[]) => request("POST", `/api/v1/runs/${id}/live/events`, { events }),
  resumeRun: (id: number) => request<Run>("POST", `/api/v1/runs/${id}/resume`),
  discardCheckpoint: (id: number) => request<Run>("POST", `/api/v1/runs/${id}/discard-checkpoint`),

  results: (p: Record<string, unknown>) => request<Page<ResultItem>>("GET", `/api/v1/results?${qs(p)}`),
  runChanges: (id: number, p: Record<string, unknown> = {}) =>
    request<RunChanges>("GET", `/api/v1/runs/${id}/changes?${qs(p)}`),
  accounts: () => request<Account[]>("GET", "/api/v1/accounts"),
  cronPreview: (expr: string) => request<{ ok: boolean; error?: string; next: string[] }>("GET", `/api/v1/cron/preview?expr=${encodeURIComponent(expr)}`),
  accountGuard: () => request<GuardStatus>("GET", "/api/v1/accounts/guard"),
  resetCircuit: (platform: string) => request<{ resumed: number[] }>("POST", `/api/v1/accounts/guard/${platform}/reset`),
  accountAction: (id: number, action: "check" | "login") => request<Run>("POST", `/api/v1/accounts/${id}/${action}`),
  addAccount: (nodeId: number, platform: string) => request<Account>("POST", "/api/v1/accounts", { node_id: nodeId, platform }),
  deleteAccount: (id: number) => request("DELETE", `/api/v1/accounts/${id}`),
  updateAccount: (id: number, enabled: boolean) => request("PUT", `/api/v1/accounts/${id}`, { enabled }),
  importCookie: (id: number, cookie: string) => request<Run>("POST", `/api/v1/accounts/${id}/cookie`, { cookie }),
  setAccountProxy: (id: number, proxy: string) => request("PUT", `/api/v1/accounts/${id}`, { proxy }),
  setAccountLimit: (id: number, limit: number | null) =>
    request("PUT", `/api/v1/accounts/${id}`, limit ? { daily_limit: limit } : { reset_limit: true }),
  checkAllAccounts: () => request<{ queued: number }>("POST", "/api/v1/accounts-check-all"),
  notifyMeta: () => request<{ events: Record<string, string>; types: Record<string, string> }>("GET", "/api/v1/notify/meta"),
  notifyChannels: () => request<NotifyChannel[]>("GET", "/api/v1/notify/channels"),
  saveChannel: (c: Record<string, unknown>, id?: number) =>
    request<NotifyChannel>(id ? "PUT" : "POST", id ? `/api/v1/notify/channels/${id}` : "/api/v1/notify/channels", c),
  deleteChannel: (id: number) => request("DELETE", `/api/v1/notify/channels/${id}`),
  testChannel: (id: number) => request<{ ok: boolean; error?: string }>("POST", `/api/v1/notify/channels/${id}/test`),
  notifyLogs: () => request<NotifyLog[]>("GET", "/api/v1/notify/logs?limit=100"),
  settings: () => request<SystemSettings>("GET", "/api/v1/settings"),
  alerts: (p: Record<string, unknown>) => request<Page<AlertRow>>("GET", `/api/v1/alerts?${qs(p)}`),
  alertSummary: (p: Record<string, unknown>) => request<AlertSummary>("GET", `/api/v1/alerts/summary?${qs(p)}`),
  clearAlerts: () => request<{ deleted: number }>("DELETE", "/api/v1/alerts"),
  saveSettings: (s: Partial<SystemSettings>) => request<SystemSettings>("PUT", "/api/v1/settings", s),
  pluginOverview: () => request<PluginOverview>("GET", "/api/v1/plugins/manage"),
  togglePlugin: (name: string, enabled: boolean) => request("PUT", `/api/v1/plugins/${name}/enabled`, { enabled }),
  uploadPlugin: (file: File, note: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("note", note);
    return request<PluginPackage>("POST", "/api/v1/plugins/packages", fd);
  },
  deletePackage: (id: number) => request("DELETE", `/api/v1/plugins/packages/${id}`),
  packageUrl: (id: number) => `/api/v1/plugins/packages/${id}/download`,
  deployPlugin: (packageId: number, nodeIds: number[]) =>
    request<PluginDeploy[]>("POST", "/api/v1/plugins/deploy", { package_id: packageId, node_ids: nodeIds }),
  deploys: (name?: string) => request<PluginDeploy[]>("GET", `/api/v1/plugins/deploys?${qs({ name, limit: 100 })}`),
  cancelDeploy: (id: number) => request<PluginDeploy>("POST", `/api/v1/plugins/deploys/${id}/cancel`),
  resultsTree: (p: Record<string, unknown>) =>
    request<Page<ResultItem & { child_count?: number }>>("GET", `/api/v1/results/tree?${qs(p)}`),
  platformStores: () => request<PlatformStore[]>("GET", "/api/v1/platforms"),
  platformContents: (name: string, p: Record<string, unknown>) =>
    request<Page<Record<string, any>>>("GET", `/api/v1/platforms/${name}/contents?${qs(p)}`),
  platformComments: (name: string, key: string, page = 1, size = 10, sort = "like") =>
    request<{ total: number; root_total: number; items: Record<string, any>[] }>(
      "GET", `/api/v1/platforms/${name}/contents/${encodeURIComponent(key)}/comments?${qs({ page, size, sort })}`),
  platformContentField: (name: string, key: string, field: string) =>
    request<{ value: string | null }>("GET",
      `/api/v1/platforms/${name}/contents/${encodeURIComponent(key)}/field/${encodeURIComponent(field)}`),
  platformExportUrl: (name: string, table: "content" | "comment", p: Record<string, unknown>) =>
    `/api/v1/platforms/${name}/export?${qs({ table, ...p })}`,
  resultComments: (id: number, page = 1, size = 10) =>
    request<{ total: number; root_total: number; items: (ResultItem & { replies: any[] })[] }>(
      "GET", `/api/v1/results/item/${id}/comments?${qs({ page, size })}`),
  result: (id: number) => request<ResultItem>("GET", `/api/v1/results/item/${id}`),
  facets: () => request<{ platforms: string[]; item_types: string[]; keywords: string[] }>("GET", "/api/v1/results/facets"),
  exportUrl: (format: "csv" | "json", p: Record<string, unknown>) => `/api/v1/results/export?${qs({ format, ...p })}`,
};
