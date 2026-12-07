// 全局主题：靛蓝主色、细边框 + 极轻阴影的卡片，分浅色 / 深色两套。改配色只改这里和 styles.css 里的 --ch-* 变量
import { theme as antdTheme, type ThemeConfig } from "antd";

export const BRAND = "#4f46e5";

/** 运行状态对应的颜色（概览页的分布条、图例用；亮暗通用） */
export const STATUS_COLOR: Record<string, string> = {
  success: "#10b981", failed: "#ef4444", running: "#6366f1", queued: "#94a3b8",
  waiting_human: "#f59e0b", cancelled: "#cbd5e1", paused: "#fbbf24", expired: "#f87171",
};

const FONT = '-apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

const shared: ThemeConfig["token"] = {
  colorSuccess: "#10b981", colorWarning: "#f59e0b", colorError: "#ef4444",
  borderRadius: 8, borderRadiusLG: 12, borderRadiusSM: 6,
  fontFamily: FONT, fontFamilyCode: 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
  wireframe: false,
};

const light: ThemeConfig = {
  algorithm: antdTheme.defaultAlgorithm,
  token: {
    ...shared,
    colorPrimary: BRAND, colorInfo: BRAND, colorLink: BRAND,
    colorTextBase: "#101828", colorBgLayout: "#f5f6f8",
    colorBorder: "#e4e7ec", colorBorderSecondary: "#eef0f3",
    boxShadowTertiary: "0 1px 2px rgba(16,24,40,.04)",
  },
  components: {
    Layout: { bodyBg: "#f5f6f8", siderBg: "#ffffff", headerBg: "transparent", headerHeight: 60, headerPadding: "0 24px" },
    Menu: {
      itemBg: "transparent", subMenuItemBg: "transparent",
      itemSelectedBg: "#eef0ff", itemSelectedColor: BRAND, itemHoverBg: "#f3f4f6", itemActiveBg: "#eef0ff",
      itemColor: "#475467", itemHoverColor: "#101828", groupTitleColor: "#98a2b3", groupTitleFontSize: 12,
      itemBorderRadius: 8, itemMarginInline: 10, itemHeight: 38, iconSize: 16, collapsedIconSize: 17, activeBarBorderWidth: 0,
    },
    Card: { headerFontSize: 15, headerHeight: 54, paddingLG: 20, headerFontSizeSM: 14 },
    Table: {
      headerBg: "#f9fafb", headerColor: "#667085", headerSplitColor: "transparent", rowHoverBg: "#f9fafb",
      headerBorderRadius: 8, cellPaddingBlock: 12, borderColor: "#eef0f3", fixedHeaderSortActiveBg: "#f3f4f6",
    },
    Button: { primaryShadow: "0 1px 2px rgba(79,70,229,.25)", defaultShadow: "none", dangerShadow: "none", fontWeight: 500 },
    Tag: { defaultBg: "#f2f4f7", defaultColor: "#344054" },
    Descriptions: { labelBg: "#f9fafb" },
    Segmented: { itemSelectedBg: "#ffffff", trackBg: "#eef0f3" },
    Statistic: { contentFontSize: 28 },
  },
};

// 深色：参考 Linear / Vercel —— 中性炭黑（不带蓝调）、低饱和靛紫强调色只用在按钮和选中态，链接用文字色
const DARK_PRIMARY = "#5e6ad2";
const dark: ThemeConfig = {
  algorithm: antdTheme.darkAlgorithm,
  token: {
    ...shared,
    colorPrimary: DARK_PRIMARY, colorInfo: DARK_PRIMARY,
    colorLink: "#e4e4e7", colorLinkHover: "#a5adff", colorLinkActive: "#c7cbff",
    colorSuccess: "#3fb68b", colorWarning: "#e2a336", colorError: "#eb5757",
    colorTextBase: "#ededef", colorBgBase: "#0a0a0b", colorBgLayout: "#0a0a0b",
    colorBgContainer: "#121214", colorBgElevated: "#1a1a1d",
    colorBorder: "#2a2a2f", colorBorderSecondary: "#1f1f23",
    colorFillSecondary: "rgba(255,255,255,.06)", colorFillTertiary: "rgba(255,255,255,.04)",
    boxShadowTertiary: "none",
  },
  components: {
    Layout: { bodyBg: "#0a0a0b", siderBg: "#0d0d0f", headerBg: "transparent", headerHeight: 60, headerPadding: "0 24px" },
    Menu: {
      itemBg: "transparent", subMenuItemBg: "transparent", darkItemBg: "transparent",
      itemSelectedBg: "rgba(255,255,255,.07)", itemSelectedColor: "#ffffff", itemHoverBg: "rgba(255,255,255,.045)",
      itemActiveBg: "rgba(255,255,255,.07)", itemColor: "#9b9ba3", itemHoverColor: "#ededef",
      groupTitleColor: "#5f5f68", groupTitleFontSize: 12,
      itemBorderRadius: 8, itemMarginInline: 10, itemHeight: 38, iconSize: 16, collapsedIconSize: 17, activeBarBorderWidth: 0,
    },
    Card: { headerFontSize: 15, headerHeight: 54, paddingLG: 20, headerFontSizeSM: 14 },
    Table: {
      headerBg: "#151517", headerColor: "#8e8e96", headerSplitColor: "transparent", rowHoverBg: "#17171a",
      headerBorderRadius: 8, cellPaddingBlock: 12, borderColor: "#1f1f23", fixedHeaderSortActiveBg: "#1a1a1d",
    },
    Tabs: { itemSelectedColor: "#ededef", itemColor: "#8e8e96", itemHoverColor: "#ededef", inkBarColor: "#8b93ff" },
    Button: { primaryShadow: "none", defaultShadow: "none", dangerShadow: "none", fontWeight: 500, defaultBg: "#17171a", defaultBorderColor: "#2a2a2f" },
    Input: { activeBorderColor: "#5e6ad2", hoverBorderColor: "#3a3a40" },
    Select: { optionSelectedBg: "rgba(255,255,255,.07)" },
    Tag: { defaultBg: "rgba(255,255,255,.06)", defaultColor: "#c7c7cc" },
    Descriptions: { labelBg: "#151517" },
    Segmented: { itemSelectedBg: "#2a2a2f", trackBg: "#17171a" },
    Statistic: { contentFontSize: 28 },
  },
};

export const getTheme = (isDark: boolean): ThemeConfig => (isDark ? dark : light);
