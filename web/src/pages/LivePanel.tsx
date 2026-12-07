// 远程人工验证：显示节点浏览器的实时画面，在画面上点击 / 拖动 / 输入，操作转发到节点浏览器里执行。
// 拖动会记录完整轨迹和时间，节点按同样的节奏重放（过滑块靠的是人的真实手势）。
import { useEffect, useRef, useState } from "react";
import { App, Button, Card, Input, Popconfirm, Space, Tag, Tooltip, Typography } from "antd";
import { ArrowDownOutlined, ArrowUpOutlined, DesktopOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, LiveEvent, LiveInfo } from "../api";
import { usePolling } from "../common";

type Pt = [number, number, number];

export default function LivePanel({ runId, waiting }: { runId: number; waiting: boolean }) {
  const { message } = App.useApp();
  const [info, setInfo] = useState<LiveInfo>();
  const [streamKey, setStreamKey] = useState(0);
  const [trail, setTrail] = useState<Pt[]>([]);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const img = useRef<HTMLImageElement>(null);
  // 实时拖动：按下就发 down，移动的点每 80ms 打包发一次（带点与点之间的毫秒数），松开发 up；节点同步移动鼠标
  const drag = useRef<{ buf: Pt[]; last: number; lastFlush: number; t0: number } | null>(null);
  const queue = useRef<LiveEvent[]>([]);
  const flushing = useRef(false);
  const [dragging, setDragging] = useState(false);
  // 实时通道：WebSocket 直接收画面（二进制 JPEG）、发操作，不走轮询。连不上时退回视频流 + 普通请求
  const ws = useRef<WebSocket | null>(null);
  const [wsOk, setWsOk] = useState(false);
  const lastUrl = useRef<string>();

  const load = () => api.liveInfo(runId).then(setInfo).catch(() => {});
  useEffect(() => { load(); }, [runId]);
  usePolling(load, 1000, waiting || !!info?.active);
  useEffect(() => {
    if (!info?.active || !info.attempt_id) return;
    const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/v1/runs/${runId}/live/ws`);
    sock.binaryType = "blob";
    sock.onopen = () => { ws.current = sock; setWsOk(true); };
    sock.onmessage = (m) => {
      if (typeof m.data === "string") { const d = JSON.parse(m.data); if (d.error) message.error(d.error); return; }
      const u = URL.createObjectURL(m.data as Blob);
      if (img.current) img.current.src = u;            // 直接改 DOM，不触发 React 重渲染，画面更顺
      const old = lastUrl.current;
      lastUrl.current = u;
      if (old) setTimeout(() => URL.revokeObjectURL(old), 1000);
    };
    sock.onclose = () => { if (ws.current === sock) ws.current = null; setWsOk(false); };
    return () => { sock.close(); };
  }, [runId, info?.active, info?.attempt_id]);
  // 切到实时通道那一下 React 会把 <img> 的 src 清掉：把最近收到的一帧放回去（静止页面不会马上来新帧）
  useEffect(() => { if (wsOk && img.current && lastUrl.current) img.current.src = lastUrl.current; }, [wsOk]);
  if (!info?.active) return null;
  const wsOpen = () => ws.current?.readyState === WebSocket.OPEN;

  const rel = (e: React.PointerEvent): [number, number] => {
    const r = img.current!.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
  };
  const flush = async () => {                          // 按顺序一批批发出去，不并发，保证节点上的先后顺序
    if (flushing.current || queue.current.length === 0) return;
    flushing.current = true;
    const batch = queue.current.splice(0);
    try { await api.liveEvents(runId, batch); } catch (e) { message.error((e as Error).message); queue.current = []; }
    finally { flushing.current = false; if (queue.current.length) flush(); }
  };
  const push = (...evs: LiveEvent[]) => {
    if (wsOpen() && queue.current.length === 0) { ws.current!.send(JSON.stringify({ events: evs })); return; }
    queue.current.push(...evs);
    flush();
  };
  const send = async (events: LiveEvent[], tip?: string) => {
    if (wsOpen()) { ws.current!.send(JSON.stringify({ events })); if (tip) message.success(tip, 1.5); return; }
    setSending(true);
    try {
      await api.liveEvents(runId, events);
      if (tip) message.success(tip, 1.5);
    } catch (e) { message.error((e as Error).message); } finally { setSending(false); }
  };
  const down = (e: React.PointerEvent) => {
    e.preventDefault();
    img.current?.setPointerCapture(e.pointerId);
    const [x, y] = rel(e);
    const now = performance.now();
    drag.current = { buf: [], last: now, lastFlush: now, t0: now };
    setTrail([[x, y, 0]]);
    setDragging(true);
    push({ type: "down", x, y });
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const now = performance.now();
    if (now - d.last < 10) return;                     // 约 100 个点 / 秒，足够还原手势
    const [x, y] = rel(e);
    d.buf.push([x, y, Math.round(now - d.last)]);
    d.last = now;
    setTrail((t) => [...t, [x, y, Math.round(now - d.t0)]]);
    if (now - d.lastFlush >= (wsOpen() ? 16 : 80)) {      // 实时通道几乎每个点都马上发；退回模式 80ms 打包一次
      d.lastFlush = now;
      push({ type: "moves", points: d.buf.splice(0) });
    }
  };
  const up = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    const [x, y] = rel(e);
    const evs: LiveEvent[] = d.buf.length ? [{ type: "moves", points: d.buf.splice(0) }] : [];
    push(...evs, { type: "up", x, y });
    setDragging(false);
    setTimeout(() => setTrail([]), 800);
  };

  const w = info.w ?? 1920, h = info.h ?? 1080;
  return (
    <Card title={<Space><DesktopOutlined />远程处理<Tag color="orange">{info.reason || "需要人工验证"}</Tag>
      {wsOk ? <Tooltip title="画面和操作走 WebSocket 实时通道"><Tag color="green">实时</Tag></Tooltip>
        : <Tooltip title="实时通道没连上，用视频流 + 普通请求，会慢一些"><Tag>普通</Tag></Tooltip>}</Space>}
      style={{ borderColor: "#faad14" }}
      extra={<Space wrap>
        <Tooltip title="页面向上滚"><Button size="small" icon={<ArrowUpOutlined />} onClick={() => send([{ type: "scroll", dy: -400 }])} /></Tooltip>
        <Tooltip title="页面向下滚"><Button size="small" icon={<ArrowDownOutlined />} onClick={() => send([{ type: "scroll", dy: 400 }])} /></Tooltip>
        <Button size="small" icon={<ReloadOutlined />} onClick={() => send([{ type: "reload" }], "已刷新节点上的页面")}>刷新页面</Button>
        <Popconfirm title="结束远程处理？验证还没通过的话，运行会暂停（断点保留）" onConfirm={() => send([{ type: "end" }])}>
          <Button size="small" danger>结束</Button></Popconfirm>
      </Space>}>
      <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
        下面是节点浏览器的实时画面（视频流，节点每传一帧就显示一帧）。直接在画面上操作：<b>点击</b>图片 / 按钮，<b>按住慢慢拖</b>滑块——
        节点会同步移动，画面稍有延迟（蓝色圆圈是你的手指 / 鼠标位置），拼图滑块看着画面对准缺口、停一下再松手；文字验证码在下面输入。验证通过后自动继续采集，这个面板会自动消失。
      </Typography.Paragraph>
      <div style={{ position: "relative", width: "100%", maxWidth: 1100, aspectRatio: `${w} / ${h}`, background: "#000", borderRadius: 6, overflow: "hidden" }}>
        <img ref={img} src={wsOk ? undefined : `/api/v1/runs/${runId}/live/stream?a=${info.attempt_id}&k=${streamKey}`}
          alt="节点画面" draggable={false}
          onError={() => { if (!wsOk) setTimeout(() => setStreamKey((k) => k + 1), 1000); }}
          onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={(e) => up(e)}
          style={{ width: "100%", height: "100%", display: "block", touchAction: "none", userSelect: "none", cursor: "crosshair" }} />
        {trail.length > 0 && (() => {        // 你的手指 / 鼠标位置：淡蓝色圆点 + 淡淡的轨迹；主要看画面里的滑块跟没跟上
          const [cx, cy] = trail[trail.length - 1];
          return (<>
            <svg viewBox="0 0 1 1" preserveAspectRatio="none" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
              <polyline points={trail.map((p) => `${p[0]},${p[1]}`).join(" ")} fill="none" stroke="rgba(22,119,255,0.25)" strokeWidth={0.003} />
            </svg>
            <div style={{ position: "absolute", left: `${cx * 100}%`, top: `${cy * 100}%`, width: 22, height: 22, marginLeft: -11, marginTop: -11,
              borderRadius: "50%", border: "2px solid rgba(22,119,255,0.8)", background: "rgba(22,119,255,0.15)", pointerEvents: "none" }} />
          </>);
        })()}
      </div>
      <Space style={{ marginTop: 12 }} wrap>
        <Input.Search style={{ width: 300 }} placeholder="输入文字（先点一下画面里的输入框）" enterButton="发送" value={text}
          loading={sending} onChange={(e) => setText(e.target.value)}
          onSearch={(v) => { if (v) { send([{ type: "type", text: v }], "已输入"); setText(""); } }} />
        <Button onClick={() => send([{ type: "key", key: "Enter" }])}>回车</Button>
        <Button onClick={() => send([{ type: "key", key: "Backspace" }])}>退格</Button>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {dragging ? "拖动中，节点在同步移动… · " : ""}画面 {info.age ?? "-"} 秒前{info.pending ? ` · ${info.pending} 个操作等待节点执行` : ""} · {info.url}
        </Typography.Text>
      </Space>
    </Card>
  );
}
