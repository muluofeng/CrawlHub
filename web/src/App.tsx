import { useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Avatar, Badge, Breadcrumb, Button, Dropdown, Grid, Layout, Menu, Spin, Tag, Tooltip } from "antd";
import {
  ApiOutlined, CloudServerOutlined, DashboardOutlined, DatabaseOutlined, LogoutOutlined, MenuFoldOutlined,
  AppstoreOutlined, BellOutlined, MenuUnfoldOutlined, SafetyCertificateOutlined, ExclamationCircleOutlined,
  HomeOutlined, MoonOutlined, SunOutlined, PartitionOutlined, PlayCircleOutlined, ScheduleOutlined, WarningOutlined, ControlOutlined,
} from "@ant-design/icons";
import { Logo } from "./Logo";
import { useThemeMode } from "./themeMode";
import { api } from "./api";
import { usePolling } from "./common";
import Login from "./pages/Login";
import Accounts from "./pages/Accounts";
import Notifications from "./pages/Notifications";
import Alerts from "./pages/Alerts";
import Settings from "./pages/Settings";
import Dashboard from "./pages/Dashboard";
import Tasks from "./pages/Tasks";
import Runs from "./pages/Runs";
import RunDetail from "./pages/RunDetail";
import Results from "./pages/Results";
import Nodes from "./pages/Nodes";
import Plugins from "./pages/Plugins";
import Recipes from "./pages/Recipes";

const { Sider, Header, Content } = Layout;

type NavItem = { key: string; icon: JSX.Element; label: string };
// 侧栏分组：数据采集（日常用）/ 采集配置（怎么采、用谁的号）/ 系统（机器和告警）
const NAV: { key: string; label: string; children: NavItem[] }[] = [
  { key: "g-home", label: "", children: [{ key: "/", icon: <DashboardOutlined />, label: "概览" }] },
  {
    key: "g-collect", label: "数据采集",
    children: [
      { key: "/tasks", icon: <ScheduleOutlined />, label: "任务" },
      { key: "/runs", icon: <PlayCircleOutlined />, label: "运行记录" },
      { key: "/results", icon: <DatabaseOutlined />, label: "采集结果" },
    ],
  },
  {
    key: "g-config", label: "采集配置",
    children: [
      { key: "/accounts", icon: <SafetyCertificateOutlined />, label: "账号" },
      { key: "/plugins", icon: <AppstoreOutlined />, label: "插件" },
      { key: "/recipes", icon: <PartitionOutlined />, label: "操作模板" },
    ],
  },
  {
    key: "g-system", label: "系统",
    children: [
      { key: "/nodes", icon: <CloudServerOutlined />, label: "节点" },
      { key: "/alerts", icon: <WarningOutlined />, label: "告警记录" },
      { key: "/notifications", icon: <BellOutlined />, label: "通知" },
      { key: "/settings", icon: <ControlOutlined />, label: "系统设置" },
    ],
  },
];

const COLLAPSE_KEY = "crawlhub.sider.collapsed";

function Shell() {
  const nav = useNavigate();
  const loc = useLocation();
  const screens = Grid.useBreakpoint();
  const { isDark, toggle: toggleTheme } = useThemeMode();
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === "1"; } catch { return false; }
  });
  const toggle = (v: boolean) => {
    setCollapsed(v);
    try { localStorage.setItem(COLLAPSE_KEY, v ? "1" : "0"); } catch { /* 隐私模式等：只在本页生效 */ }
  };
  const [waiting, setWaiting] = useState(0);
  const refresh = () => api.stats().then((s) => setWaiting(s.waiting_human)).catch(() => {});
  useEffect(() => { refresh(); }, []);
  usePolling(refresh, 5000);

  const key = "/" + (loc.pathname.split("/")[1] || "");
  const narrow = screens.lg === false; // 小屏总是折叠
  const isCollapsed = narrow || collapsed;

  const items = NAV.map((g) => ({
    type: "group" as const, key: g.key, label: g.label || undefined,
    children: g.children.map((c) => ({
      key: c.key, icon: c.key === "/runs" && isCollapsed && waiting > 0 ? <Badge dot offset={[-2, 2]}>{c.icon}</Badge> : c.icon,
      label: c.key === "/runs" && waiting > 0
        ? <span style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            {c.label}<Badge count={waiting} size="small" title="等待人工处理" /></span>
        : c.label,
    })),
  }));
  const group = NAV.find((g) => g.children.some((c) => c.key === key));
  const page = group?.children.find((c) => c.key === key);
  const crumbs = [group?.label, page?.label, loc.pathname.startsWith("/runs/") ? `#${loc.pathname.split("/")[2]}` : undefined]
    .filter(Boolean) as string[];

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider className="ch-sider" collapsible collapsed={isCollapsed} trigger={null} width={232} collapsedWidth={72}
        style={{ position: "sticky", top: 0, height: "100vh" }}>
        <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
          <div style={{ height: 64, display: "flex", alignItems: "center", padding: isCollapsed ? "0 20px" : "0 20px", flex: "none" }}>
            <Link to="/" style={{ color: "inherit" }}><Logo collapsed={isCollapsed} /></Link>
          </div>
          <div style={{ flex: 1, overflow: "auto", paddingBottom: 8 }}>
            <Menu mode="inline" selectedKeys={[key]} items={items} onClick={(e) => nav(e.key)} />
          </div>
          {!narrow && (
            <div className="ch-sider-foot" style={{ padding: 10, flex: "none" }}>
              <Button type="text" block icon={isCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                onClick={() => toggle(!collapsed)}
                style={{ justifyContent: isCollapsed ? "center" : "flex-start", color: "var(--ch-text-3)" }}>
                {!isCollapsed && "收起侧栏"}
              </Button>
            </div>
          )}
        </div>
      </Sider>
      <Layout>
        <Header className="ch-header" style={{ display: "flex", alignItems: "center", gap: 12, position: "sticky", top: 0, zIndex: 10 }}>
          <Breadcrumb items={[
            { title: <Link to="/" style={{ color: "var(--ch-text-4)" }}><HomeOutlined /></Link> },
            ...crumbs.map((c, i) => ({ title: <span style={{ color: i === crumbs.length - 1 ? "var(--ch-text)" : "var(--ch-text-3)", fontWeight: i === crumbs.length - 1 ? 500 : 400 }}>{c}</span> })),
          ]} />
          <div style={{ flex: 1 }} />
          {waiting > 0 && (
            <Link to="/runs?status=waiting_human">
              <Tag color="warning" icon={<ExclamationCircleOutlined />} style={{ marginInlineEnd: 0, padding: "2px 10px", borderRadius: 999 }}>
                {waiting} 个运行等待人工处理
              </Tag>
            </Link>
          )}
          <Tooltip title={isDark ? "切换到浅色模式" : "切换到深色模式"}>
            <Button type="text" shape="circle" aria-label="切换深浅色" icon={isDark ? <SunOutlined /> : <MoonOutlined />} onClick={toggleTheme} />
          </Tooltip>
          <Tooltip title="API 文档">
            <Button type="text" shape="circle" icon={<ApiOutlined />} href="/docs" target="_blank" />
          </Tooltip>
          <Dropdown trigger={["click"]} menu={{
            items: [{ key: "logout", icon: <LogoutOutlined />, label: "退出登录", danger: true }],
            onClick: () => { api.logout().finally(() => nav("/login")); },
          }}>
            <Button type="text" style={{ display: "flex", alignItems: "center", gap: 8, paddingInline: 6 }}>
              <Avatar size={26} style={{ background: "linear-gradient(135deg,#6366f1,#8b5cf6)", fontSize: 12 }}>管</Avatar>
              {screens.sm && <span style={{ color: "var(--ch-text-2)" }}>管理员</span>}
            </Button>
          </Dropdown>
        </Header>
        <Content style={{ padding: screens.md ? 24 : 12, minWidth: 0 }}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/tasks" element={<Tasks />} />
            <Route path="/runs" element={<Runs />} />
            <Route path="/runs/:id" element={<RunDetail />} />
            <Route path="/results" element={<Results />} />
            <Route path="/nodes" element={<Nodes />} />
            <Route path="/recipes" element={<Recipes />} />
            <Route path="/plugins" element={<Plugins />} />
            <Route path="/accounts" element={<Accounts />} />
            <Route path="/notifications" element={<Notifications />} />
            <Route path="/alerts" element={<Alerts />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  );
}

export default function App() {
  const loc = useLocation();
  const [authed, setAuthed] = useState<boolean | null>(null);
  useEffect(() => { api.me().then((r) => setAuthed(r.admin)).catch(() => setAuthed(false)); }, [loc.pathname]);

  if (loc.pathname === "/login") return <Login onLogin={() => setAuthed(true)} />;
  if (authed === null) return <Spin fullscreen />;
  if (!authed) return <Navigate to="/login" replace />;
  return <Shell />;
}
