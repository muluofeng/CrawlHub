import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Card, Col, Empty, Row, Table, Tooltip, Typography } from "antd";
import {
  ArrowRightOutlined, CloudServerOutlined, DatabaseOutlined, ExclamationCircleOutlined, PlayCircleOutlined,
  ScheduleOutlined, SearchOutlined,
} from "@ant-design/icons";
import { api, Run, Stats } from "../api";
import { fmt, fromNow, STATUS, StatusTag, usePolling } from "../common";
import { STATUS_COLOR } from "../theme";

const PLATFORM: Record<string, string> = {
  douyin: "抖音", xhs: "小红书", zhihu: "知乎", bili: "B站", weibo: "微博", wechat: "微信公众号",
};
const STATUS_ORDER = ["success", "running", "queued", "waiting_human", "paused", "failed", "cancelled", "expired"];

/** 指标卡：左上角着色图标，大号数字，下面一行补充说明 */
function Kpi({ icon, tint, label, value, suffix, hint, to, alert }: {
  icon: JSX.Element; tint: string; label: string; value: number; suffix?: string; hint?: React.ReactNode; to?: string; alert?: boolean;
}) {
  const card = (
    <Card className={`ch-kpi${to ? " is-link" : ""}${alert ? " is-alert" : ""}`} styles={{ body: { padding: 20 } }} style={{ height: "100%" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}>
        <span style={{
          width: 34, height: 34, borderRadius: 10, display: "grid", placeItems: "center", fontSize: 16,
          color: tint, background: `${tint}14`, boxShadow: `inset 0 0 0 1px ${tint}22`,
        }}>{icon}</span>
        <Typography.Text type="secondary" ellipsis style={{ fontWeight: 500, minWidth: 0 }}>{label}</Typography.Text>
      </div>
      <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
        <span style={{ fontSize: 30, fontWeight: 650, letterSpacing: -.5, lineHeight: 1, color: alert ? "var(--ch-warn-text)" : "var(--ch-text)" }}>
          {value.toLocaleString()}</span>
        {suffix && <Typography.Text type="secondary" style={{ fontSize: 14 }}>{suffix}</Typography.Text>}
      </div>
      {hint && <div style={{ marginTop: 10, fontSize: 12, color: "var(--ch-text-3)" }}>{hint}</div>}
    </Card>
  );
  return to ? <Link to={to} style={{ display: "block", height: "100%" }}>{card}</Link> : card;
}

export default function Dashboard() {
  const [stats, setStats] = useState<Stats>();
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const load = () => {
    api.stats().then(setStats);
    api.runs({ size: 8 }).then((r) => setRuns(r.items)).finally(() => setLoading(false));
  };
  useEffect(load, []);
  usePolling(load, 5000);

  const runs24 = stats?.runs_24h ?? {};
  const total24 = Object.values(runs24).reduce((a, b) => a + b, 0);
  const entries24 = STATUS_ORDER.filter((k) => runs24[k]).map((k) => [k, runs24[k]] as const)
    .concat(Object.entries(runs24).filter(([k, v]) => v && !STATUS_ORDER.includes(k)));
  const finished = (runs24.success ?? 0) + (runs24.failed ?? 0);
  const successRate = finished ? Math.round(((runs24.success ?? 0) / finished) * 100) : null;

  const platforms = Object.entries(stats?.results_by_platform ?? {}).sort((a, b) => b[1] - a[1]);
  const maxP = platforms[0]?.[1] ?? 0;
  const waiting = stats?.waiting_human ?? 0;
  const online = stats?.nodes_online ?? 0;
  const nodesTotal = stats?.nodes_total ?? 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <div>
          <Typography.Title level={3} style={{ margin: 0, letterSpacing: -.3 }}>概览</Typography.Title>
          <Typography.Text type="secondary">节点、运行和采集结果的实时情况</Typography.Text>
        </div>
        <Typography.Text type="secondary" style={{ fontSize: 12, display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span className="ch-live-dot" />每 5 秒自动刷新
        </Typography.Text>
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={12} xl={6}>
          <Kpi icon={<CloudServerOutlined />} tint="#6366f1" label="在线节点" value={online} suffix={`/ ${nodesTotal}`} to="/nodes"
            hint={nodesTotal === 0 ? "还没有节点" : online === nodesTotal ? "全部在线" : `${nodesTotal - online} 台离线`} />
        </Col>
        <Col xs={12} xl={6}>
          <Kpi icon={<PlayCircleOutlined />} tint="#0ea5e9" label="进行中的运行" value={stats?.active_runs ?? 0} to="/runs?status=running"
            hint={`共 ${stats?.tasks_total ?? 0} 个采集任务`} />
        </Col>
        <Col xs={12} xl={6}>
          <Kpi icon={<ExclamationCircleOutlined />} tint="#f59e0b" label="等待人工处理" value={waiting} to="/runs?status=waiting_human"
            alert={waiting > 0} hint={waiting > 0 ? "扫码登录或过验证后会自动继续" : "没有需要处理的"} />
        </Col>
        <Col xs={12} xl={6}>
          <Kpi icon={<DatabaseOutlined />} tint="#10b981" label="采集结果总数" value={stats?.results_total ?? 0} to="/results"
            hint={`来自 ${platforms.length} 个平台`} />
        </Col>
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={10}>
          <Card title="近 24 小时运行" style={{ height: "100%" }}
            extra={successRate !== null && <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              成功率 <b style={{ color: successRate >= 90 ? "#10b981" : successRate >= 60 ? "#f59e0b" : "#ef4444", fontSize: 14 }}>{successRate}%</b></Typography.Text>}>
            {total24 === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="近 24 小时没有运行" /> : (
              <>
                <div style={{ display: "flex", alignItems: "baseline", gap: 6, marginBottom: 14 }}>
                  <span style={{ fontSize: 28, fontWeight: 650, letterSpacing: -.5, lineHeight: 1 }}>{total24.toLocaleString()}</span>
                  <Typography.Text type="secondary">次运行</Typography.Text>
                </div>
                <div style={{ display: "flex", height: 10, borderRadius: 999, overflow: "hidden", background: "var(--ch-fill-2)", gap: 2 }}>
                  {entries24.map(([k, v]) => (
                    <Tooltip key={k} title={`${STATUS[k]?.text ?? k}：${v}`}>
                      <div style={{ width: `${(v / total24) * 100}%`, minWidth: 4, background: STATUS_COLOR[k] ?? "#cbd5e1" }} />
                    </Tooltip>
                  ))}
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0,1fr))", gap: "10px 16px", marginTop: 18 }}>
                  {entries24.map(([k, v]) => (
                    <Link key={k} to={`/runs?status=${k}`} style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--ch-text-2)" }}>
                      <span style={{ width: 8, height: 8, borderRadius: 3, background: STATUS_COLOR[k] ?? "#cbd5e1", flex: "none" }} />
                      <span>{STATUS[k]?.text ?? k}</span>
                      <span style={{ marginLeft: "auto", fontWeight: 600 }}>{v}</span>
                      <span style={{ color: "var(--ch-text-4)", fontSize: 12, width: 36, textAlign: "right" }}>{Math.round((v / total24) * 100)}%</span>
                    </Link>
                  ))}
                </div>
              </>
            )}
          </Card>
        </Col>
        <Col xs={24} md={12} lg={7}>
          <Card title="各平台结果" style={{ height: "100%" }} extra={<Link to="/results">查看</Link>}>
            {platforms.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无结果" /> : (
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {platforms.map(([p, n]) => (
                  <Link key={p} to={`/results?platform=${p}`} style={{ color: "inherit" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6, fontSize: 13 }}>
                      <span style={{ color: "var(--ch-text-2)", fontWeight: 500 }}>{PLATFORM[p] ?? p}</span>
                      <span style={{ fontWeight: 600 }}>{n.toLocaleString()}</span>
                    </div>
                    <div style={{ height: 6, borderRadius: 999, background: "var(--ch-fill-2)", overflow: "hidden" }}>
                      <div style={{ height: "100%", width: `${maxP ? Math.max((n / maxP) * 100, 2) : 0}%`, borderRadius: 999,
                        background: "linear-gradient(90deg,#6366f1,#8b5cf6)" }} />
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </Card>
        </Col>
        <Col xs={24} md={12} lg={7}>
          <Card title="快速入口" style={{ height: "100%" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {[
                { to: "/tasks", icon: <ScheduleOutlined />, tint: "#6366f1", t: "采集任务", d: "新建或运行采集任务" },
                { to: "/nodes", icon: <CloudServerOutlined />, tint: "#0ea5e9", t: "执行节点", d: "添加节点、查看在线状态" },
                { to: "/results", icon: <SearchOutlined />, tint: "#10b981", t: "采集结果", d: "筛选、导出采集到的数据" },
              ].map((i) => (
                <Link key={i.to} to={i.to} className="ch-quick">
                  <span style={{ width: 34, height: 34, borderRadius: 10, display: "grid", placeItems: "center", color: i.tint, background: `${i.tint}14`, flex: "none" }}>{i.icon}</span>
                  <span style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 500, color: "var(--ch-text)" }}>{i.t}</div>
                    <div style={{ fontSize: 12, color: "var(--ch-text-3)" }}>{i.d}</div>
                  </span>
                  <ArrowRightOutlined className="ch-quick-arrow" />
                </Link>
              ))}
            </div>
          </Card>
        </Col>
      </Row>

      <Card title="最近运行" extra={<Link to="/runs">全部运行 <ArrowRightOutlined style={{ fontSize: 11 }} /></Link>}
        styles={{ body: { padding: 0 } }}>
        <Table rowKey="id" size="middle" pagination={false} dataSource={runs} loading={loading} scroll={{ x: 700 }}
          columns={[
            { title: "运行", dataIndex: "id", render: (id) => <Link to={`/runs/${id}`} style={{ fontWeight: 500 }}>#{id}</Link>, width: 90 },
            { title: "任务", dataIndex: "task_name", render: (v) => <Typography.Text strong>{v}</Typography.Text> },
            { title: "插件", dataIndex: "plugin", render: (p) => <Typography.Text type="secondary" style={{ fontFamily: "ui-monospace, Menlo, monospace", fontSize: 12 }}>{p}</Typography.Text> },
            { title: "节点", dataIndex: "node_name", render: (v) => v ?? <Typography.Text type="secondary">-</Typography.Text> },
            { title: "状态", dataIndex: "status", render: (s) => <StatusTag status={s} />,
              filters: Object.entries(STATUS).map(([k, v]) => ({ text: v.text, value: k })),
              onFilter: (v, r) => r.status === v },
            { title: "结果", dataIndex: "item_count", align: "right", render: (n) => (n ?? 0).toLocaleString() },
            { title: "创建时间", dataIndex: "created_at", render: (v) => <Tooltip title={fmt(v)}><span style={{ color: "var(--ch-text-3)" }}>{fromNow(v)}</span></Tooltip> },
          ]} />
      </Card>
    </div>
  );
}
