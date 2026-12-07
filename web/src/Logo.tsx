// 品牌标识：渐变圆角方块 + 节点汇聚图形（代表多节点采集汇到一处）
export function LogoMark({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden style={{ flex: "none", display: "block" }}>
      <defs>
        <linearGradient id="ch-logo-g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#6366f1" />
          <stop offset="1" stopColor="#8b5cf6" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#ch-logo-g)" />
      <g stroke="#fff" strokeWidth="2" strokeLinecap="round" opacity=".9">
        <path d="M10 11 16 16 22 11M16 16v7" fill="none" />
      </g>
      <g fill="#fff">
        <circle cx="10" cy="11" r="2.6" />
        <circle cx="22" cy="11" r="2.6" />
        <circle cx="16" cy="23" r="2.6" />
        <circle cx="16" cy="16" r="2" />
      </g>
    </svg>
  );
}

export function Logo({ collapsed, light }: { collapsed?: boolean; light?: boolean }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
      <LogoMark />
      {!collapsed && (
        <div style={{ lineHeight: 1.15 }}>
          <div style={{ fontWeight: 700, fontSize: 16, letterSpacing: -.2, color: light ? "#fff" : "var(--ch-text)" }}>CrawlHub</div>
          <div style={{ fontSize: 11, color: light ? "rgba(255,255,255,.7)" : "var(--ch-text-4)" }}>分布式采集平台</div>
        </div>
      )}
    </div>
  );
}
