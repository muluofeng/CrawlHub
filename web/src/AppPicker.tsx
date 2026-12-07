import { useEffect, useMemo, useState } from "react";
import { Select, Space, Tag, Typography } from "antd";
import { api, AppInfo } from "./api";

type System = "macos" | "windows";
const cache: Partial<Record<System | "all", Promise<AppInfo[]>>> = {};
/** 节点上报的应用（页面内按系统缓存一次）：Mac 是已安装应用，Windows 是正在运行、有窗口的进程 */
export function useApps(system?: System) {
  const [apps, setApps] = useState<AppInfo[]>([]);
  useEffect(() => {
    const k = system ?? "all";
    cache[k] = cache[k] ?? api.apps(undefined, system).catch(() => { delete cache[k]; return []; });
    cache[k]!.then(setApps);
  }, [system]);
  return apps;
}

/** 应用选择：按名称 / Bundle ID（Windows 是进程名）搜索后选择；列表里没有时可直接选用输入的值 */
export default function AppPicker({ value, onChange, style, system }: {
  value?: string; onChange?: (v: string) => void; style?: React.CSSProperties; system?: System;
}) {
  const apps = useApps(system);
  const win = system === "windows";
  const idName = win ? "进程名" : "Bundle ID";
  const [q, setQ] = useState("");
  const same = (a: string, b?: string) => (win ? a.toLowerCase() === (b ?? "").toLowerCase() : a === b);
  const current = apps.find((a) => same(a.bundle_id, value));
  const options = useMemo(() => {
    const kw = q.trim().toLowerCase();
    const opts = apps
      .filter((a) => !kw || a.name.toLowerCase().includes(kw) || a.bundle_id.toLowerCase().includes(kw))
      .slice(0, 80)
      .map((a) => ({
        value: a.bundle_id,
        label: (
          <Space size={6}>
            <Typography.Text strong>{a.name}</Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{a.bundle_id}</Typography.Text>
            {a.running && <Tag color="green" style={{ marginInlineEnd: 0 }}>运行中</Tag>}
          </Space>),
      }));
    const raw = q.trim();
    const looksLikeId = win ? /\.exe$/i.test(raw) : raw.includes(".");
    if (looksLikeId && !apps.some((a) => same(a.bundle_id, raw))) {
      opts.unshift({ value: raw, label: <span>使用输入的{idName}：<Typography.Text code>{raw}</Typography.Text></span> });
    }
    if (value && !opts.some((o) => same(o.value, value))) {
      opts.unshift({ value, label: <span>{current?.name ?? value} <Typography.Text type="secondary">{value}</Typography.Text></span> });
    }
    return opts;
  }, [apps, q, value, current, win]);

  return (
    <div style={style}>
      <Select showSearch value={value || undefined} options={options} filterOption={false} onSearch={setQ}
        onChange={(v) => { setQ(""); onChange?.(v); }} onDropdownVisibleChange={(o) => !o && setQ("")}
        placeholder={win ? "搜索窗口标题或进程名，如 微信 / Weixin.exe" : "搜索应用名称或 Bundle ID，如 备忘录 / Code"}
        style={{ width: "100%" }} popupMatchSelectWidth={480}
        notFoundContent={apps.length ? "没有匹配的应用" : win ? "Windows 节点还没上报正在运行的应用，可直接输入进程名（以 .exe 结尾）" : "节点还没上报应用列表"} />
      {value && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {current ? <>{current.name}{current.running ? "（运行中）" : "（未运行）"} · 节点 {current.nodes.join("、")}</>
            : apps.length ? (win ? "Windows 节点上现在没有这个进程的窗口" : "已安装应用列表里没有这个 Bundle ID") : ""}
        </Typography.Text>)}
    </div>
  );
}
