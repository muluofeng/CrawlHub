import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Form, Grid, Input, Tooltip, Typography, App } from "antd";
import { CloudServerOutlined, DatabaseOutlined, LockOutlined, MoonOutlined, SafetyCertificateOutlined, SunOutlined } from "@ant-design/icons";
import { api } from "../api";
import { Logo, LogoMark } from "../Logo";
import { useThemeMode } from "../themeMode";

const FEATURES = [
  { icon: <CloudServerOutlined />, t: "多节点调度", d: "任务自动分发到在线节点，掉线自动接续" },
  { icon: <SafetyCertificateOutlined />, t: "账号与登录态", d: "扫码登录、风控告警，一处集中管理" },
  { icon: <DatabaseOutlined />, t: "增量采集", d: "记录每条数据的新增、修改与删除" },
];

export default function Login({ onLogin }: { onLogin: () => void }) {
  const nav = useNavigate();
  const { message } = App.useApp();
  const screens = Grid.useBreakpoint();
  const { isDark, toggle } = useThemeMode();
  const [loading, setLoading] = useState(false);

  const submit = async ({ password }: { password: string }) => {
    setLoading(true);
    try {
      await api.login(password);
      onLogin();
      nav("/");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ minHeight: "100vh", display: "flex", background: "var(--ch-surface)" }}>
      {screens.lg && (
        <div style={{
          flex: "0 0 46%", position: "relative", overflow: "hidden", color: "#fff", padding: "48px 56px",
          display: "flex", flexDirection: "column", justifyContent: "space-between",
          background: "radial-gradient(1200px 600px at -10% -10%, #6d5efc 0%, transparent 60%), radial-gradient(900px 500px at 110% 110%, #8b5cf6 0%, transparent 55%), #312e81",
        }}>
          {/* 背景网格 */}
          <div aria-hidden style={{
            position: "absolute", inset: 0, opacity: .14, pointerEvents: "none",
            backgroundImage: "linear-gradient(rgba(255,255,255,.5) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.5) 1px, transparent 1px)",
            backgroundSize: "40px 40px", maskImage: "radial-gradient(ellipse at 30% 40%, #000 30%, transparent 75%)",
            WebkitMaskImage: "radial-gradient(ellipse at 30% 40%, #000 30%, transparent 75%)",
          }} />
          <div style={{ position: "relative" }}><Logo light /></div>
          <div style={{ position: "relative", maxWidth: 440 }}>
            <div style={{ fontSize: 34, fontWeight: 700, lineHeight: 1.25, letterSpacing: -.5 }}>
              把分散在各个平台的数据，<br />稳定地采回来。
            </div>
            <div style={{ marginTop: 32, display: "flex", flexDirection: "column", gap: 18 }}>
              {FEATURES.map((f) => (
                <div key={f.t} style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
                  <span style={{
                    width: 36, height: 36, borderRadius: 10, display: "grid", placeItems: "center", flex: "none", fontSize: 16,
                    background: "rgba(255,255,255,.12)", boxShadow: "inset 0 0 0 1px rgba(255,255,255,.18)",
                  }}>{f.icon}</span>
                  <div>
                    <div style={{ fontWeight: 600 }}>{f.t}</div>
                    <div style={{ color: "rgba(255,255,255,.72)", fontSize: 13 }}>{f.d}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div style={{ position: "relative", fontSize: 12, color: "rgba(255,255,255,.55)" }}>© CrawlHub</div>
        </div>
      )}
      <div style={{
        flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 24,
        position: "relative",
        background: screens.lg ? "var(--ch-surface)" : "radial-gradient(800px 400px at 50% -10%, var(--ch-primary-soft), var(--ch-surface) 70%)",
      }}>
        <Tooltip title={isDark ? "切换到浅色模式" : "切换到深色模式"}>
          <Button type="text" shape="circle" aria-label="切换深浅色" icon={isDark ? <SunOutlined /> : <MoonOutlined />}
            onClick={toggle} style={{ position: "absolute", top: 16, right: 16 }} />
        </Tooltip>
        <div style={{ width: "100%", maxWidth: 360 }}>
          {!screens.lg && <div style={{ marginBottom: 28 }}><LogoMark size={44} /></div>}
          <Typography.Title level={2} style={{ margin: 0, letterSpacing: -.4 }}>欢迎回来</Typography.Title>
          <Typography.Paragraph type="secondary" style={{ marginTop: 6, marginBottom: 32 }}>
            输入管理员密码登录 CrawlHub 控制中心
          </Typography.Paragraph>
          <Form onFinish={submit} size="large" layout="vertical" requiredMark={false}>
            <Form.Item name="password" label="管理员密码" rules={[{ required: true, message: "请输入管理员密码" }]}>
              <Input.Password prefix={<LockOutlined style={{ color: "var(--ch-text-4)" }} />} placeholder="请输入密码" autoFocus />
            </Form.Item>
            <Button type="primary" htmlType="submit" block loading={loading} style={{ height: 44, marginTop: 4 }}>登录</Button>
          </Form>
        </div>
      </div>
    </div>
  );
}
