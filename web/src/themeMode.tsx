// 亮 / 暗模式：没手动选过就跟随系统；手动切换后记在浏览器里（本机偏好，读写失败就只在本页生效）
import { createContext, useContext, useEffect, useState } from "react";

const KEY = "crawlhub.theme";
type Pref = "light" | "dark" | null;

const readPref = (): Pref => {
  try { const v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : null; } catch { return null; }
};
const systemDark = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-color-scheme: dark)").matches;

const Ctx = createContext<{ isDark: boolean; toggle: () => void }>({ isDark: false, toggle: () => {} });
export const useThemeMode = () => useContext(Ctx);

export function ThemeModeProvider({ children }: { children: (isDark: boolean) => React.ReactNode }) {
  const [pref, setPref] = useState<Pref>(readPref);
  const [sys, setSys] = useState(systemDark);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!mq) return;
    const h = () => setSys(mq.matches);
    mq.addEventListener("change", h);
    return () => mq.removeEventListener("change", h);
  }, []);
  const isDark = pref ? pref === "dark" : sys;
  useEffect(() => {
    const el = document.documentElement;
    el.dataset.theme = isDark ? "dark" : "light";
    el.style.colorScheme = isDark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", isDark ? "#0a0a0b" : "#f5f6f8");
  }, [isDark]);
  const toggle = () => {
    const next = isDark ? "light" : "dark";
    setPref(next);
    try { localStorage.setItem(KEY, next); } catch { /* 隐私模式等 */ }
  };
  return <Ctx.Provider value={{ isDark, toggle }}>{children(isDark)}</Ctx.Provider>;
}
