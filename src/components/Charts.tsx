import React from "react";

export const RingGauge: React.FC<{
  pct: number;
  valueText: string;
  label: string;
  sub?: string;
  color: string;
  size?: number;
}> = ({ pct, valueText, label, sub, color, size = 104 }) => {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(pct) ? pct : 0));
  const stroke = 9.5;
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const dashOffset = circ * (1 - clamped);

  return (
    <div className="ring-item">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="var(--track-bg)"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={dashOffset}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
          style={{ transition: "stroke-dashoffset 260ms ease" }}
        />
        <text
          x="50%"
          y="50%"
          dominantBaseline="central"
          textAnchor="middle"
          fill="var(--text-primary)"
          fontSize="18"
          fontWeight="700"
          fontFamily="var(--font-display)"
          style={{ fontVariantNumeric: "tabular-nums" }}
        >
          {valueText}
        </text>
      </svg>
      <div className="ring-label">{label}</div>
      {sub && <div className="ring-sub">{sub}</div>}
    </div>
  );
};

export const Sparkline: React.FC<{
  data: number[];
  color: string;
  height?: number;
  ymax?: number;
  emptyText?: string;
}> = ({ data, color, height = 74, ymax, emptyText = "–" }) => {
  const pts = (data || []).filter((n) => Number.isFinite(n));
  if (pts.length < 2) {
    return (
      <div
        style={{
          height,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "var(--bg-subtle)",
          borderRadius: 9,
          color: "var(--text-tertiary)",
          fontSize: 12,
        }}
      >
        {emptyText}
      </div>
    );
  }
  const W = 400;
  const H = height;
  const padY = 6;
  const maxVal = ymax ?? Math.max(...pts, 1);
  const minVal = 0;
  const span = Math.max(maxVal - minVal, 1e-6);

  const coords = pts.map((v, i) => {
    const x = (i / (pts.length - 1)) * W;
    const y = H - padY - ((Math.max(minVal, Math.min(maxVal, v)) - minVal) / span) * (H - padY * 2);
    return [x, y] as const;
  });

  const linePath = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${W},${H} L0,${H} Z`;
  const gradId = `sg-${color.replace(/[^a-zA-Z0-9]/g, "")}-${height}`;

  return (
    <svg
      width="100%"
      height={height}
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      style={{ display: "block", borderRadius: 8, background: "var(--bg-subtle)" }}
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.24" />
          <stop offset="100%" stopColor={color} stopOpacity="0.02" />
        </linearGradient>
      </defs>
      <line x1="0" y1={H * 0.5} x2={W} y2={H * 0.5} stroke="var(--border-hairline)" strokeDasharray="3 4" />
      <path d={areaPath} fill={`url(#${gradId})`} />
      <path d={linePath} fill="none" stroke={color} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
};

export const BarChart: React.FC<{
  items: Array<{ label: string; value: number; display: string }>;
  color: string;
  height?: number;
}> = ({ items, color, height = 128 }) => {
  if (!items.length) return null;
  const maxVal = Math.max(...items.map((x) => x.value), 0.001);

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))`,
        gap: 10,
        alignItems: "end",
        height,
        paddingTop: 20,
      }}
    >
      {items.map((it, i) => {
        const barH = Math.max(6, Math.round((it.value / maxVal) * (height - 46)));
        return (
          <div key={i} style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 5 }}>
            <span className="tabular" style={{ fontSize: 11, fontWeight: 650, color: "var(--text-secondary)" }}>
              {it.display}
            </span>
            <div
              style={{
                width: "100%",
                maxWidth: 38,
                height: barH,
                borderRadius: "6px 6px 3px 3px",
                background: color,
                transition: "height 220ms ease",
              }}
            />
            <span className="tabular" style={{ fontSize: 11, color: "var(--text-tertiary)", fontWeight: 550 }}>
              {it.label}
            </span>
          </div>
        );
      })}
    </div>
  );
};

export const ExpertHexMap: React.FC<{
  tier: number[];
  routed: boolean[];
}> = ({ tier, routed }) => {
  const n = tier.length;
  if (!n) return null;

  const cols = n <= 64 ? 16 : n <= 160 ? 24 : 32;
  const cell = 16;
  const gap = 4;
  const rows = Math.ceil(n / cols);
  const width = cols * (cell + gap) + gap;
  const height = rows * (cell + gap) + gap;

  const tierFill = (t: number) => {
    if (t === 0) return "var(--green-bright)";
    if (t === 1) return "var(--accent)";
    if (t === 2) return "var(--orange-bright)";
    return "var(--map-cell)";
  };

  return (
    <div className="expert-map-wrap">
      <svg
        width="100%"
        viewBox={`0 0 ${width} ${height}`}
        style={{ display: "block", maxHeight: 260 }}
      >
        {tier.map((t, idx) => {
          const c = idx % cols;
          const r = Math.floor(idx / cols);
          const x = gap + c * (cell + gap);
          const y = gap + r * (cell + gap);
          const hot = Boolean(routed[idx]);
          return (
            <rect
              key={idx}
              x={x}
              y={y}
              width={cell}
              height={cell}
              rx={4.5}
              fill={tierFill(t)}
              fillOpacity={hot ? 1 : 0.78}
              stroke={hot ? "var(--text-primary)" : "transparent"}
              strokeWidth={hot ? 1.8 : 0}
            >
              <title>{`Expert #${idx} · ${t === 0 ? "VRAM" : t === 1 ? "Peer" : "RAM"}${hot ? " (Routed)" : ""}`}</title>
            </rect>
          );
        })}
      </svg>
    </div>
  );
};
