import React, { useEffect, useMemo, useRef } from "react";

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
  const hasPositive = pts.some((n) => n > 0);
  if (pts.length < 2 || !hasPositive) {
    return (
      <div
        style={{
          height,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "var(--bg-subtle)",
          borderRadius: 9,
          border: "1px solid var(--border-hairline)",
          color: "var(--text-tertiary)",
          fontSize: 12,
          padding: "0 12px",
          textAlign: "center",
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
      <path
        d={linePath}
        fill="none"
        stroke={color}
        strokeWidth="2.2"
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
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

const TIER_META = [
  { id: 0, zh: "显存", en: "VRAM", fill: "#22A84A", stroke: "#137A32", darkFill: "#30D158", darkStroke: "#1D9B3E" },
  { id: 1, zh: "对卡", en: "Peer", fill: "#0071E3", stroke: "#0051A8", darkFill: "#3395FF", darkStroke: "#1B6FD4" },
  { id: 2, zh: "内存", en: "RAM", fill: "#E87B14", stroke: "#B55800", darkFill: "#FF9F0A", darkStroke: "#CC7A00" },
  { id: 3, zh: "固态盘", en: "SSD", fill: "#E03A33", stroke: "#A81E18", darkFill: "#FF453A", darkStroke: "#CC2B22" },
] as const;

function chooseHexCols(n: number, width: number, targetH: number): number {
  if (n <= 16) return Math.max(4, n);
  const ideal = Math.max(12, Math.min(n, Math.round(Math.sqrt((n * 0.866 * width) / Math.max(80, targetH)))));
  // Prefer an exact divisor within 25% so the final row is complete (matching main:gui.py)
  let best = 0;
  let bestGap = 1e9;
  const lim = Math.floor(Math.sqrt(n));
  for (let d = 8; d <= lim; d++) {
    if (n % d !== 0) continue;
    for (const c of [d, n / d]) {
      if (c >= 12 && Math.abs(c - ideal) < bestGap) {
        best = c;
        bestGap = Math.abs(c - ideal);
      }
    }
  }
  return best && bestGap <= ideal * 0.25 ? best : ideal;
}

/**
 * High-performance HiDPI Canvas Pointy-Top Hexagon Honeycomb for Basalt MoE experts_map.
 * Supports 16 to 10,000+ cells across all 4 tiers (0=VRAM, 1=Peer, 2=RAM, 3=SSD) in < 2ms.
 */
export const ExpertHexMap: React.FC<{
  tier: number[];
  routed: boolean[];
  totalExperts?: number;
  lang: "zh" | "en";
  theme: "light" | "dark";
}> = React.memo(({ tier, routed, totalExperts, lang, theme }) => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const stats = useMemo(() => {
    const n = tier.length;
    const total = totalExperts && totalExperts > 0 ? totalExperts : n;
    const each = n > 0 ? total / n : 1;
    const counts = [0, 0, 0, 0];
    for (let i = 0; i < n; i++) {
      const t = tier[i];
      if (t >= 0 && t <= 3) counts[t]++;
    }
    let topTier = 0;
    for (let t = 1; t < 4; t++) {
      if (counts[t] > counts[topTier]) topTier = t;
    }
    const topPct = n > 0 ? Math.round((counts[topTier] / n) * 100) : 0;
    return { n, total, each, counts, topTier, topPct };
  }, [tier, totalExperts]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const cv = canvasRef.current;
    if (!wrap || !cv || tier.length === 0) return;

    const paint = () => {
      const cssW = Math.max(240, wrap.clientWidth);
      const n = tier.length;
      const targetH = n > 1200 ? 250 : 200;
      const cols = chooseHexCols(n, cssW, targetH);
      const rows = Math.ceil(n / cols);
      const sx = (cssW - 12) / (cols + 0.5);
      const r = Math.max(2.0, Math.min(18, (sx / Math.sqrt(3)) * 0.92));
      const sy = r * 1.52;
      const cssH = Math.max(130, Math.min(320, Math.ceil(rows * sy + r * 2 + 12)));

      const dpr = window.devicePixelRatio || 1;
      cv.width = Math.round(cssW * dpr);
      cv.height = Math.round(cssH * dpr);
      cv.style.width = `${cssW}px`;
      cv.style.height = `${cssH}px`;

      const ctx = cv.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);

      const gridW = (cols + 0.5) * (r * Math.sqrt(3));
      const gridH = rows * sy + r * 0.5;
      const ox = (cssW - gridW) / 2 + (r * Math.sqrt(3)) / 2;
      const oy = (cssH - gridH) / 2 + r;
      const stepX = r * Math.sqrt(3);
      const isDark = theme === "dark";
      const hotStroke = isDark ? "#FFFFFF" : "#111116";

      // Precompute unit hexagon vertex offsets (pointy-top)
      const hx = new Float32Array(6);
      const hy = new Float32Array(6);
      for (let k = 0; k < 6; k++) {
        const ang = (Math.PI / 180) * (60 * k - 30);
        hx[k] = r * 0.94 * Math.cos(ang);
        hy[k] = r * 0.94 * Math.sin(ang);
      }

      const drawHex = (cx: number, cy: number) => {
        ctx.beginPath();
        ctx.moveTo(cx + hx[0], cy + hy[0]);
        for (let k = 1; k < 6; k++) ctx.lineTo(cx + hx[k], cy + hy[k]);
        ctx.closePath();
      };

      for (let i = 0; i < n; i++) {
        const c = i % cols;
        const row = Math.floor(i / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        const tv = tier[i];
        const meta = TIER_META[tv >= 0 && tv <= 3 ? tv : 0];
        const isHot = Boolean(routed[i]);

        drawHex(cx, cy);
        ctx.fillStyle = isDark ? meta.darkFill : meta.fill;
        ctx.globalAlpha = isHot ? 1.0 : 0.84;
        ctx.fill();
        ctx.globalAlpha = 1.0;
        ctx.strokeStyle = isHot ? hotStroke : isDark ? meta.darkStroke : meta.stroke;
        ctx.lineWidth = isHot ? Math.max(1.4, r * 0.24) : Math.max(0.7, r * 0.12);
        ctx.stroke();
      }
    };

    paint();
    const ro = new ResizeObserver(() => paint());
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [tier, routed, theme]);

  const isDark = theme === "dark";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
        {lang === "zh"
          ? `共 ${stats.total.toLocaleString()} 个专家（${stats.n} 格 · 每格 ≈ ${stats.each.toFixed(1)} 个专家）`
          : `${stats.total.toLocaleString()} total experts (${stats.n} cells · ~${stats.each.toFixed(1)} experts/cell)`}
      </div>
      <div
        className="expert-map-wrap"
        style={{
          display: "grid",
          gridTemplateColumns: "178px minmax(0, 1fr)",
          gap: 14,
          alignItems: "center",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 9, paddingLeft: 4 }}>
          {TIER_META.map((m) => {
            const cnt = stats.counts[m.id];
            const experts = Math.round(cnt * stats.each);
            return (
              <div key={m.id} className="row-between" style={{ fontSize: 12.5 }}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 7, color: "var(--text-secondary)", fontWeight: 600 }}>
                  <svg width="14" height="14" viewBox="0 0 16 16">
                    <polygon
                      points="8,1 14,4.5 14,11.5 8,15 2,11.5 2,4.5"
                      fill={isDark ? m.darkFill : m.fill}
                      stroke={isDark ? m.darkStroke : m.stroke}
                      strokeWidth="1.2"
                    />
                  </svg>
                  {lang === "zh" ? m.zh : m.en}
                </span>
                <span className="tabular" style={{ fontWeight: 700, color: cnt > 0 ? "var(--text-primary)" : "var(--text-tertiary)" }}>
                  {cnt > 0 ? `${experts.toLocaleString()}` : "0"}
                </span>
              </div>
            );
          })}
          <div
            style={{
              marginTop: 4,
              paddingTop: 8,
              borderTop: "1px solid var(--border-hairline)",
              fontSize: 11.5,
              fontWeight: 600,
              color: "var(--text-secondary)",
            }}
          >
            {lang === "zh"
              ? `主要驻留：${TIER_META[stats.topTier].zh} (${stats.topPct}%)`
              : `Dominant: ${TIER_META[stats.topTier].en} (${stats.topPct}%)`}
          </div>
        </div>

        <div ref={wrapRef} style={{ width: "100%", minWidth: 0 }}>
          <canvas ref={canvasRef} style={{ display: "block" }} />
        </div>
      </div>
    </div>
  );
});
