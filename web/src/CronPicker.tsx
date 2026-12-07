// 定时选择器：不用写 cron，点选「每隔多久 / 每天几点 / 每周几 / 每月几号」，下面实时显示接下来几次运行时间。
// 高级用户可以切到「自定义」直接写 5 段 cron。值仍然是 cron 字符串（空 = 不定时），和后端兼容。
import { useEffect, useState } from "react";
import { Button, Checkbox, Input, Segmented, Select, Space, Typography } from "antd";
import { api } from "./api";
import { buildCron, CronMode, CronState, describeCron, HOUR_STEPS, MINUTE_STEPS, parseCron, WEEKDAY_NAME, WEEKDAYS } from "./cron";

const two = (n: number) => String(n).padStart(2, "0");
const HOUR_OPTS = Array.from({ length: 24 }, (_, h) => ({ value: h, label: `${two(h)} 点` }));
const MIN_OPTS = Array.from({ length: 12 }, (_, i) => ({ value: i * 5, label: `${two(i * 5)} 分` }));
const DAY_OPTS = Array.from({ length: 31 }, (_, i) => ({ value: i + 1, label: `${i + 1} 号` }));
const MODES: { value: CronMode; label: string }[] = [
  { value: "none", label: "不定时" }, { value: "interval", label: "每隔一段时间" }, { value: "daily", label: "每天" },
  { value: "weekly", label: "每周" }, { value: "monthly", label: "每月" }, { value: "custom", label: "自定义" },
];

export default function CronPicker({ value, onChange }: { value?: string | null; onChange?: (v: string) => void }) {
  const [st, setSt] = useState<CronState>(() => parseCron(value));
  const [preview, setPreview] = useState<{ ok: boolean; error?: string; next: string[] }>();
  // 外部改了值（打开另一个任务）时同步
  useEffect(() => { if ((value ?? "") !== buildCron(st)) setSt(parseCron(value)); }, [value]);
  const set = (patch: Partial<CronState>) => {
    const next = { ...st, ...patch };
    if (patch.mode === "custom" && !next.custom) next.custom = buildCron(st) || "0 9 * * *";
    setSt(next);
    onChange?.(buildCron(next));
  };
  const expr = buildCron(st);
  useEffect(() => {
    if (!expr) { setPreview(undefined); return; }
    const t = setTimeout(() => api.cronPreview(expr).then(setPreview).catch(() => setPreview(undefined)), 300);
    return () => clearTimeout(t);
  }, [expr]);

  const timeRow = (
    <Space wrap>
      <Typography.Text>时间</Typography.Text>
      <Select mode="multiple" style={{ minWidth: 200 }} value={st.hours} options={HOUR_OPTS} maxTagCount="responsive"
        placeholder="几点" onChange={(hours: number[]) => set({ hours })} />
      <Select style={{ width: 90 }} value={st.minute} options={MIN_OPTS} onChange={(minute: number) => set({ minute })} />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>可以选多个钟点，如 9 点和 18 点各跑一次</Typography.Text>
    </Space>);

  return (
    <Space direction="vertical" size={10} style={{ width: "100%" }}>
      <Segmented value={st.mode} options={MODES} onChange={(mode) => set({ mode: mode as CronMode })} />
      {st.mode === "interval" && (
        <Space wrap>
          <Typography.Text>每隔</Typography.Text>
          <Select style={{ width: 90 }} value={st.every}
            options={(st.unit === "minute" ? MINUTE_STEPS : HOUR_STEPS).map((n) => ({ value: n, label: String(n) }))}
            onChange={(every: number) => set({ every })} />
          <Select style={{ width: 90 }} value={st.unit} options={[{ value: "minute", label: "分钟" }, { value: "hour", label: "小时" }]}
            onChange={(unit: "minute" | "hour") => set({ unit, every: unit === "minute" ? 30 : 1 })} />
          {st.unit === "hour" && <>
            <Typography.Text>在第</Typography.Text>
            <Select style={{ width: 90 }} value={st.minute} options={MIN_OPTS} onChange={(minute: number) => set({ minute })} />
          </>}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>间隔太短容易被风控，采集类任务建议 1 小时以上</Typography.Text>
        </Space>)}
      {st.mode === "daily" && timeRow}
      {st.mode === "weekly" && <>
        <Space wrap>
          <Checkbox.Group value={st.weekdays} onChange={(v) => set({ weekdays: v as number[] })}
            options={WEEKDAYS.map((d) => ({ value: d, label: WEEKDAY_NAME[d] }))} />
          <Button size="small" type="link" onClick={() => set({ weekdays: [1, 2, 3, 4, 5] })}>工作日</Button>
          <Button size="small" type="link" onClick={() => set({ weekdays: [6, 0] })}>周末</Button>
        </Space>
        {timeRow}
      </>}
      {st.mode === "monthly" && <>
        <Space wrap>
          <Typography.Text>日期</Typography.Text>
          <Select mode="multiple" style={{ minWidth: 200 }} value={st.days} options={DAY_OPTS} maxTagCount="responsive"
            onChange={(days: number[]) => set({ days })} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>选 29～31 号时，没有这天的月份不跑</Typography.Text>
        </Space>
        {timeRow}
      </>}
      {st.mode === "custom" && (
        <Input value={st.custom} onChange={(e) => set({ custom: e.target.value })} style={{ maxWidth: 320, fontFamily: "monospace" }}
          placeholder="分 时 日 月 周，如 0 9 * * 1-5" />)}
      {st.mode !== "none" && (preview && !preview.ok
        ? <Typography.Text type="danger" style={{ fontSize: 12 }}>{preview.error}</Typography.Text>
        : <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {describeCron(expr)}{preview?.next.length ? `，接下来：${preview.next.map((t) => {
              const d = new Date(t);
              return `${d.getMonth() + 1}-${d.getDate()} ${two(d.getHours())}:${two(d.getMinutes())}`;
            }).join("、")}` : ""}
            <Typography.Text type="secondary" code style={{ marginLeft: 8, fontSize: 11 }}>{expr}</Typography.Text>
          </Typography.Text>)}
    </Space>
  );
}
