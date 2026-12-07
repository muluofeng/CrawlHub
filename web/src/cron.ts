// 定时：在「用户能看懂的选项」和 5 段 cron（分 时 日 月 周，周日 = 0）之间互相转换。
export type CronMode = "none" | "interval" | "daily" | "weekly" | "monthly" | "custom";
export interface CronState {
  mode: CronMode;
  every: number; unit: "minute" | "hour";   // 每隔一段时间
  hours: number[]; minute: number;          // 每天 / 每周 / 每月：几点（可多选）、几分
  weekdays: number[];                       // 每周：1 = 周一 … 6 = 周六，0 = 周日
  days: number[];                           // 每月：几号
  custom: string;
}

export const MINUTE_STEPS = [5, 10, 15, 20, 30];
export const HOUR_STEPS = [1, 2, 3, 4, 6, 8, 12];
export const WEEKDAYS = [1, 2, 3, 4, 5, 6, 0];
export const WEEKDAY_NAME: Record<number, string> = { 0: "周日", 1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六" };

export const DEFAULT_STATE: CronState = {
  mode: "none", every: 1, unit: "hour", hours: [9], minute: 0, weekdays: [1, 2, 3, 4, 5], days: [1], custom: "",
};

const nums = (s: string, lo: number, hi: number): number[] | null => {
  if (!/^\d+(,\d+)*$/.test(s)) return null;
  const out = s.split(",").map(Number);
  return out.every((n) => n >= lo && n <= hi) ? Array.from(new Set(out)).sort((a, b) => a - b) : null;
};

/** 展开星期字段（支持 1-5、0,6、7=周日） */
const weekdays = (s: string): number[] | null => {
  const out = new Set<number>();
  for (const part of s.split(",")) {
    const m = part.match(/^(\d)(?:-(\d))?$/);
    if (!m) return null;
    const a = Number(m[1]), b = m[2] !== undefined ? Number(m[2]) : a;
    if (a > 7 || b > 7 || b < a) return null;
    for (let i = a; i <= b; i++) out.add(i % 7);
  }
  return Array.from(out);
};

export function parseCron(expr?: string | null): CronState {
  const e = (expr ?? "").trim();
  if (!e) return { ...DEFAULT_STATE };
  const custom = { ...DEFAULT_STATE, mode: "custom" as const, custom: e };
  const f = e.split(/\s+/);
  if (f.length !== 5) return custom;
  const [mi, h, dom, mon, dow] = f;
  let m = mi.match(/^\*\/(\d+)$/);
  if (m && h === "*" && dom === "*" && mon === "*" && dow === "*" && MINUTE_STEPS.includes(Number(m[1])))
    return { ...DEFAULT_STATE, mode: "interval", every: Number(m[1]), unit: "minute" };
  m = h.match(/^\*\/(\d+)$/);
  const minute = nums(mi, 0, 59);
  if (m && minute?.length === 1 && dom === "*" && mon === "*" && dow === "*" && HOUR_STEPS.includes(Number(m[1])))
    return { ...DEFAULT_STATE, mode: "interval", every: Number(m[1]), unit: "hour", minute: minute[0] };
  const hours = nums(h, 0, 23);
  if (!minute || minute.length !== 1 || !hours || mon !== "*") return custom;
  const base = { ...DEFAULT_STATE, hours, minute: minute[0] };
  if (dom === "*" && dow === "*") return { ...base, mode: "daily" };
  if (dom === "*") { const w = weekdays(dow); return w ? { ...base, mode: "weekly", weekdays: w } : custom; }
  if (dow === "*") { const d = nums(dom, 1, 31); return d ? { ...base, mode: "monthly", days: d } : custom; }
  return custom;
}

export function buildCron(s: CronState): string {
  const hs = (s.hours.length ? s.hours : [9]).slice().sort((a, b) => a - b).join(",");
  switch (s.mode) {
    case "none": return "";
    case "interval": return s.unit === "minute" ? `*/${s.every} * * * *` : `${s.minute} */${s.every} * * *`;
    case "daily": return `${s.minute} ${hs} * * *`;
    case "weekly": return `${s.minute} ${hs} * * ${(s.weekdays.length ? s.weekdays : [1]).slice().sort((a, b) => a - b).join(",")}`;
    case "monthly": return `${s.minute} ${hs} ${(s.days.length ? s.days : [1]).slice().sort((a, b) => a - b).join(",")} * *`;
    default: return s.custom.trim();
  }
}

const two = (n: number) => String(n).padStart(2, "0");

/** 一句话说明，如「每天 09:00、18:00」「每周一、三、五 08:30」「每隔 2 小时（整点）」 */
export function describeCron(expr?: string | null): string {
  const e = (expr ?? "").trim();
  if (!e) return "不定时";
  const s = parseCron(e);
  const times = s.hours.slice().sort((a, b) => a - b).map((h) => `${two(h)}:${two(s.minute)}`).join("、");
  switch (s.mode) {
    case "interval": return s.unit === "minute" ? `每隔 ${s.every} 分钟` : `每隔 ${s.every} 小时（第 ${s.minute} 分）`;
    case "daily": return `每天 ${times}`;
    case "weekly": {
      const ws = s.weekdays.slice().sort((a, b) => (a || 7) - (b || 7));
      const label = ws.length === 5 && [1, 2, 3, 4, 5].every((d) => ws.includes(d)) ? "工作日"
        : ws.length === 2 && ws.includes(0) && ws.includes(6) ? "周末"
          : ws.map((d) => WEEKDAY_NAME[d]).join("、");
      return `每${label === "工作日" || label === "周末" ? "个" : ""}${label} ${times}`;
    }
    case "monthly": return `每月 ${s.days.join("、")} 号 ${times}`;
    default: return `自定义：${e}`;
  }
}
