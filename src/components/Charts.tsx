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
  live?: boolean;
}> = ({ data, color, height = 74, ymax, emptyText = "–", live = false }) => {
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
  const padY = 8;
  const padR = live ? 10 : 0;
  const plotW = W - padR;
  const maxVal = ymax ?? Math.max(...pts, 1);
  const minVal = 0;
  const span = Math.max(maxVal - minVal, 1e-6);

  const coords = pts.map((v, i) => {
    const x = (i / (pts.length - 1)) * plotW;
    const y = H - padY - ((Math.max(minVal, Math.min(maxVal, v)) - minVal) / span) * (H - padY * 2);
    return [x, y] as const;
  });

  const last = coords[coords.length - 1];
  const linePath = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${plotW},${H} L0,${H} Z`;
  const gradId = `sg-${color.replace(/[^a-zA-Z0-9]/g, "")}-${height}`;
  const beaconLeftPct = last ? (last[0] / W) * 100 : 100;
  const beaconTopPct = last ? (last[1] / H) * 100 : 50;

  return (
    <div style={{ position: "relative", width: "100%", height }}>
      <svg
        width="100%"
        height={height}
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        style={{ display: "block", borderRadius: 8, background: "var(--bg-subtle)" }}
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.26" />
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
      {live && last && (
        <span
          className="kpi-dot pulse"
          style={{
            position: "absolute",
            left: `${beaconLeftPct.toFixed(2)}%`,
            top: `${beaconTopPct.toFixed(2)}%`,
            width: 8,
            height: 8,
            borderRadius: "50%",
            background: color,
            color,
            border: "1.5px solid var(--bg-card)",
            boxShadow: "0 0 8px rgba(0, 0, 0, 0.14)",
            transform: "translate(-50%, -50%)",
            pointerEvents: "none",
          }}
        />
      )}
    </div>
  );
};

export const BarChart: React.FC<{
  items: Array<{ label: string; value: number; display: string; tooltipTitle?: string; tooltipLines?: string[] }>;
  color: string;
  height?: number;
}> = ({ items, color, height = 128 }) => {
  if (!items.length) return null;
  const maxVal = Math.max(...items.map((x) => x.value), 0.001);

  return (
    <div
      className="bar-chart-grid"
      style={{
        gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))`,
        height,
      }}
    >
      {items.map((it, i) => {
        const barH = Math.max(6, Math.round((it.value / maxVal) * (height - 50)));
        const hasTip = Boolean(it.tooltipLines && it.tooltipLines.length > 0);
        return (
          <div key={i} className="bar-col">
            {hasTip && (
              <div className="bar-tooltip" role="tooltip">
                <div className="bar-tooltip-title">{it.tooltipTitle || it.label}</div>
                {it.tooltipLines!.map((line, j) => (
                  <div key={j} className="bar-tooltip-line">
                    {line}
                  </div>
                ))}
              </div>
            )}
            <span className="tabular" style={{ fontSize: 11, fontWeight: 650, color: "var(--text-secondary)" }}>
              {it.display}
            </span>
            <div
              className="bar-pillar"
              style={
                {
                  height: barH,
                  background: `linear-gradient(180deg, ${color} 0%, color-mix(in srgb, ${color} 72%, #047857) 100%)`,
                  "--bar-i": i,
                } as React.CSSProperties
              }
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

interface TierPalette {
  fillA: string;
  fillB: string;
  stroke: string;
  facet: string;
  ridge: string;
  caustic: string;
  shadow: string;
  swatchFill: string;
  swatchStroke: string;
  text: string;
  bar: string;
}

const TIER_INFO = [
  { id: 0, zh: "显存", en: "VRAM", code: "VRAM" },
  { id: 1, zh: "对卡", en: "Peer", code: "PEER" },
  { id: 2, zh: "内存", en: "RAM", code: "RAM" },
  { id: 3, zh: "固态盘", en: "SSD", code: "SSD" },
] as const;

const TIER_PALETTES: Record<"light" | "dark", readonly TierPalette[]> = {
  light: [
    // 0: VRAM — Translucent Emerald Crystal Glass
    {
      fillA: "rgba(16, 196, 134, 0.88)",
      fillB: "rgba(5, 146, 102, 0.94)",
      stroke: "rgba(4, 120, 87, 0.56)",
      facet: "rgba(255, 255, 255, 0.30)",
      ridge: "rgba(255, 255, 255, 0.88)",
      caustic: "rgba(110, 245, 198, 0.65)",
      shadow: "rgba(5, 150, 105, 0.22)",
      swatchFill: "#10B981",
      swatchStroke: "#047857",
      text: "#047857",
      bar: "linear-gradient(90deg, #059669, #10C486)",
    },
    // 1: Peer — Translucent Sapphire Crystal Glass
    {
      fillA: "rgba(46, 148, 255, 0.88)",
      fillB: "rgba(0, 102, 224, 0.94)",
      stroke: "rgba(0, 82, 181, 0.54)",
      facet: "rgba(255, 255, 255, 0.30)",
      ridge: "rgba(255, 255, 255, 0.88)",
      caustic: "rgba(147, 210, 255, 0.65)",
      shadow: "rgba(0, 102, 224, 0.22)",
      swatchFill: "#1E88F5",
      swatchStroke: "#0052B5",
      text: "#0052B5",
      bar: "linear-gradient(90deg, #0066DB, #3898FF)",
    },
    // 2: RAM — Translucent Amber Crystal Glass
    {
      fillA: "rgba(252, 174, 28, 0.90)",
      fillB: "rgba(217, 114, 6, 0.95)",
      stroke: "rgba(180, 83, 9, 0.54)",
      facet: "rgba(255, 255, 255, 0.32)",
      ridge: "rgba(255, 255, 255, 0.90)",
      caustic: "rgba(254, 224, 140, 0.68)",
      shadow: "rgba(217, 119, 6, 0.22)",
      swatchFill: "#F59E0B",
      swatchStroke: "#B45309",
      text: "#B45309",
      bar: "linear-gradient(90deg, #D97706, #FBBF24)",
    },
    // 3: SSD — Translucent Amethyst Violet Crystal Glass
    {
      fillA: "rgba(167, 132, 250, 0.86)",
      fillB: "rgba(118, 70, 229, 0.93)",
      stroke: "rgba(96, 48, 206, 0.56)",
      facet: "rgba(255, 255, 255, 0.32)",
      ridge: "rgba(255, 255, 255, 0.90)",
      caustic: "rgba(221, 202, 255, 0.68)",
      shadow: "rgba(109, 40, 217, 0.22)",
      swatchFill: "#8B5CF6",
      swatchStroke: "#6D28D9",
      text: "#6D28D9",
      bar: "linear-gradient(90deg, #7C3AED, #A78BFA)",
    },
  ],
  dark: [
    // 0: VRAM — Backlit Luminous Emerald Glass Prism
    {
      fillA: "rgba(52, 238, 172, 0.86)",
      fillB: "rgba(14, 159, 110, 0.92)",
      stroke: "rgba(110, 250, 200, 0.72)",
      facet: "rgba(255, 255, 255, 0.24)",
      ridge: "rgba(255, 255, 255, 0.72)",
      caustic: "rgba(94, 245, 195, 0.55)",
      shadow: "rgba(16, 185, 129, 0.28)",
      swatchFill: "#1FD998",
      swatchStroke: "#5CF5C0",
      text: "#34E8AA",
      bar: "linear-gradient(90deg, #0E9F6E, #34E8AA)",
    },
    // 1: Peer — Backlit Sapphire Glass Prism
    {
      fillA: "rgba(92, 190, 255, 0.86)",
      fillB: "rgba(26, 127, 232, 0.92)",
      stroke: "rgba(138, 210, 255, 0.72)",
      facet: "rgba(255, 255, 255, 0.24)",
      ridge: "rgba(255, 255, 255, 0.72)",
      caustic: "rgba(125, 211, 252, 0.55)",
      shadow: "rgba(56, 189, 248, 0.26)",
      swatchFill: "#3BA4FA",
      swatchStroke: "#82CEFF",
      text: "#66C2FF",
      bar: "linear-gradient(90deg, #1A7FE8, #54B8FF)",
    },
    // 2: RAM — Backlit Solar Amber Glass Prism
    {
      fillA: "rgba(255, 198, 76, 0.88)",
      fillB: "rgba(217, 119, 6, 0.92)",
      stroke: "rgba(255, 218, 138, 0.72)",
      facet: "rgba(255, 255, 255, 0.24)",
      ridge: "rgba(255, 255, 255, 0.76)",
      caustic: "rgba(253, 224, 138, 0.55)",
      shadow: "rgba(245, 158, 11, 0.26)",
      swatchFill: "#F59E0B",
      swatchStroke: "#FFD580",
      text: "#FFC145",
      bar: "linear-gradient(90deg, #D97706, #FFC145)",
    },
    // 3: SSD — Backlit Luminous Amethyst Glass Prism
    {
      fillA: "rgba(178, 138, 255, 0.84)",
      fillB: "rgba(124, 58, 237, 0.90)",
      stroke: "rgba(210, 182, 255, 0.70)",
      facet: "rgba(255, 255, 255, 0.24)",
      ridge: "rgba(255, 255, 255, 0.74)",
      caustic: "rgba(216, 180, 254, 0.54)",
      shadow: "rgba(139, 92, 246, 0.30)",
      swatchFill: "#9F67FF",
      swatchStroke: "#D4B8FF",
      text: "#C4A5FF",
      bar: "linear-gradient(90deg, #7C3AED, #B794FF)",
    },
  ],
};

function chooseHexCols(n: number, plotW: number, targetH: number): number {
  if (n <= 16) return Math.max(4, n);
  const ideal = Math.max(12, Math.min(n, Math.round(Math.sqrt((n * 0.88 * plotW) / Math.max(120, targetH)))));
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
  return best && bestGap <= ideal * 0.28 ? best : ideal;
}

function addHexToPath(path: Path2D, cx: number, cy: number, rad: number) {
  for (let k = 0; k < 6; k++) {
    const ang = (Math.PI / 180) * (60 * k - 30);
    const px = cx + rad * Math.cos(ang);
    const py = cy + rad * Math.sin(ang);
    if (k === 0) path.moveTo(px, py);
    else path.lineTo(px, py);
  }
  path.closePath();
}

function addUpperGlassFacet(path: Path2D, cx: number, cy: number, rad: number) {
  // Upper crystalline prism wedge catching studio top-light (upper-left -> top -> upper-right -> optical waist)
  const c30 = 0.8660254037844386;
  const inner = rad * 0.92;
  path.moveTo(cx - inner * c30, cy - inner * 0.42);
  path.lineTo(cx, cy - inner);
  path.lineTo(cx + inner * c30, cy - inner * 0.42);
  path.lineTo(cx + inner * c30 * 0.72, cy + inner * 0.04);
  path.lineTo(cx - inner * c30 * 0.72, cy - inner * 0.10);
  path.closePath();
}

function addTopRidgeToPath(path: Path2D, cx: number, cy: number, rad: number) {
  const c30 = 0.8660254037844386;
  path.moveTo(cx - rad * c30, cy - rad * 0.5);
  path.lineTo(cx, cy - rad);
  path.lineTo(cx + rad * c30, cy - rad * 0.5);
}

function addBottomCausticToPath(path: Path2D, cx: number, cy: number, rad: number) {
  const c30 = 0.8660254037844386;
  path.moveTo(cx - rad * c30, cy + rad * 0.5);
  path.lineTo(cx, cy + rad);
  path.lineTo(cx + rad * c30, cy + rad * 0.5);
}

/**
 * Apple Liquid Glass Crystal MoE Expert Matrix.
 * Native DPR Path2D vector batching (zero offscreen bitmap blur across Windows 100%-250% zoom),
 * translucent crystal-glass SSD lenses & backlit jewel-glass active prisms, coordinate rulers,
 * hover crosshairs, and interactive tier spotlight filtering.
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
  const geomRef = useRef<{
    cols: number;
    rows: number;
    r: number;
    ox: number;
    oy: number;
    stepX: number;
    sy: number;
  } | null>(null);

  const [hoverIdx, setHoverIdx] = React.useState<number | null>(null);
  const [hoverTier, setHoverTier] = React.useState<number | null>(null);
  const [lockedTier, setLockedTier] = React.useState<number | null>(null);

  const activeTier = hoverTier !== null ? hoverTier : lockedTier;
  const palettes = TIER_PALETTES[theme];

  const stats = useMemo(() => {
    const n = tier.length;
    const total = totalExperts && totalExperts > 0 ? totalExperts : n;
    const each = n > 0 ? total / n : 1;
    const counts = [0, 0, 0, 0];
    let hotCount = 0;
    for (let i = 0; i < n; i++) {
      const tv = tier[i];
      if (tv >= 0 && tv <= 3) counts[tv]++;
      if (routed[i]) hotCount++;
    }
    return { n, total, each, counts, hotCount };
  }, [tier, routed, totalExperts]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const cv = canvasRef.current;
    if (!wrap || !cv || tier.length === 0) return;

    const isDark = theme === "dark";
    let rafId = 0;

    const paint = (pulse = 0) => {
      const cssW = Math.max(320, Math.floor(wrap.clientWidth));
      const n = tier.length;
      const padL = 38;
      const padR = 16;
      const padT = 22;
      const padB = 14;
      const plotW = Math.max(220, cssW - padL - padR);
      const targetH = n > 1400 ? 310 : n > 400 ? 258 : 210;
      const cols = chooseHexCols(n, plotW, targetH);
      const rows = Math.ceil(n / cols);

      const maxR = n <= 96 ? 16.5 : n <= 256 ? 13.8 : 12.4;
      const sx = (plotW - 12) / (cols + 0.5);
      const r = Math.max(2.6, Math.min(maxR, sx / Math.sqrt(3)));
      const stepX = r * Math.sqrt(3);
      const sy = r * 1.56;
      const gridW = (cols + 0.5) * stepX;
      const gridH = (rows - 1) * sy + r * 2;
      const cssH = Math.max(152, Math.ceil(padT + gridH + padB + 8));

      // Native DPR up to 3x (dynamically updates on Windows WebView2 SetZoomFactor!)
      const dpr = Math.min(3, window.devicePixelRatio || 1);
      const backingW = Math.round(cssW * dpr);
      const backingH = Math.round(cssH * dpr);
      if (cv.width !== backingW || cv.height !== backingH) {
        cv.width = backingW;
        cv.height = backingH;
        cv.style.width = `${cssW}px`;
        cv.style.height = `${cssH}px`;
      }

      const ctx = cv.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);

      const snap = (v: number) => Math.round(v * dpr) / dpr;
      const pxLine = (v: number) => (Math.round(v * dpr) + 0.5) / dpr;

      const ox = padL + (plotW - gridW) / 2 + stepX / 2;
      const oy = padT + (cssH - padT - padB - gridH) / 2 + r;
      geomRef.current = { cols, rows, r, ox, oy, stepX, sy };

      // 1. Subtle architectural precision frame + under-glass optical refraction glow
      const frameX0 = ox - stepX / 2 - 7;
      const frameY0 = oy - r - 6;
      const frameX1 = ox + (cols - 0.5) * stepX + stepX / 2 + 7;
      const frameY1 = oy + (rows - 1) * sy + r + 6;

      // Soft optical light pools behind the glass matrix so crystal cells refract real depth
      ctx.save();
      const glowA = ctx.createRadialGradient(
        frameX0 + (frameX1 - frameX0) * 0.22,
        frameY0 + (frameY1 - frameY0) * 0.25,
        8,
        frameX0 + (frameX1 - frameX0) * 0.22,
        frameY0 + (frameY1 - frameY0) * 0.25,
        (frameX1 - frameX0) * 0.48
      );
      if (isDark) {
        glowA.addColorStop(0, "rgba(46, 230, 166, 0.08)");
        glowA.addColorStop(1, "rgba(46, 230, 166, 0)");
      } else {
        glowA.addColorStop(0, "rgba(56, 189, 248, 0.13)");
        glowA.addColorStop(1, "rgba(56, 189, 248, 0)");
      }
      ctx.fillStyle = glowA;
      ctx.fillRect(frameX0, frameY0, frameX1 - frameX0, frameY1 - frameY0);

      const glowB = ctx.createRadialGradient(
        frameX0 + (frameX1 - frameX0) * 0.78,
        frameY0 + (frameY1 - frameY0) * 0.72,
        8,
        frameX0 + (frameX1 - frameX0) * 0.78,
        frameY0 + (frameY1 - frameY0) * 0.72,
        (frameX1 - frameX0) * 0.45
      );
      if (isDark) {
        glowB.addColorStop(0, "rgba(84, 184, 255, 0.08)");
        glowB.addColorStop(1, "rgba(84, 184, 255, 0)");
      } else {
        glowB.addColorStop(0, "rgba(99, 102, 241, 0.09)");
        glowB.addColorStop(1, "rgba(99, 102, 241, 0)");
      }
      ctx.fillStyle = glowB;
      ctx.fillRect(frameX0, frameY0, frameX1 - frameX0, frameY1 - frameY0);
      ctx.restore();

      // Whisper-quiet precision hairlines behind glass
      ctx.strokeStyle = isDark ? "rgba(148, 163, 184, 0.055)" : "rgba(59, 130, 246, 0.055)";
      ctx.lineWidth = 1 / dpr;
      const gridStep = Math.max(36, Math.round(stepX * 4));
      for (let gx = ox; gx < frameX1; gx += gridStep) {
        const sx0 = pxLine(gx);
        ctx.beginPath();
        ctx.moveTo(sx0, frameY0);
        ctx.lineTo(sx0, frameY1);
        ctx.stroke();
      }
      for (let gy = oy; gy < frameY1; gy += Math.max(30, Math.round(sy * 3))) {
        const sy0 = pxLine(gy);
        ctx.beginPath();
        ctx.moveTo(frameX0, sy0);
        ctx.lineTo(frameX1, sy0);
        ctx.stroke();
      }

      // Precision L-shaped corner calibration brackets
      const brk = 9;
      ctx.strokeStyle = isDark ? "rgba(148, 163, 184, 0.40)" : "rgba(71, 105, 148, 0.30)";
      ctx.lineWidth = 1.2;
      const drawCorner = (x: number, y: number, dx: number, dy: number) => {
        const sx0 = pxLine(x);
        const sy0 = pxLine(y);
        ctx.beginPath();
        ctx.moveTo(sx0 + dx * brk, sy0);
        ctx.lineTo(sx0, sy0);
        ctx.lineTo(sx0, sy0 + dy * brk);
        ctx.stroke();
      };
      drawCorner(frameX0, frameY0, 1, 1);
      drawCorner(frameX1, frameY0, -1, 1);
      drawCorner(frameX0, frameY1, 1, -1);
      drawCorner(frameX1, frameY1, -1, -1);

      // 2. Coordinate rulers (Row ticks on left, Column ticks on top)
      const hovRow = hoverIdx !== null ? Math.floor(hoverIdx / cols) : -1;
      const hovCol = hoverIdx !== null ? hoverIdx % cols : -1;

      ctx.font = `600 9.5px "SF Mono", "Cascadia Mono", "Consolas", monospace`;
      ctx.textBaseline = "middle";

      const rowStride = rows <= 8 ? 2 : rows <= 20 ? 4 : Math.max(4, Math.ceil(rows / 5));
      ctx.textAlign = "right";
      for (let row = 0; row < rows; row++) {
        const isLast = row === rows - 1;
        const isHov = row === hovRow;
        if (!isHov && hovRow >= 0 && Math.abs(row - hovRow) <= 1) continue;
        if (!isHov && row % rowStride !== 0 && !isLast) continue;
        if (isLast && !isHov && rows > 2 && (rows - 1) % rowStride === 1) continue;
        const ry = snap(oy + row * sy);
        ctx.fillStyle = isHov
          ? isDark
            ? "#54B8FF"
            : "#0062CC"
          : isDark
          ? "rgba(148, 163, 184, 0.56)"
          : "rgba(71, 85, 105, 0.64)";
        ctx.fillText(`R${String(row + 1).padStart(2, "0")}`, Math.max(28, frameX0 - 6), ry);
      }

      const colStride = cols <= 12 ? 3 : cols <= 24 ? 6 : 8;
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      for (let col = 0; col < cols; col++) {
        const isLast = col === cols - 1;
        const isHov = col === hovCol;
        if (!isHov && hovCol >= 0 && Math.abs(col - hovCol) <= 2) continue;
        if (!isHov && col % colStride !== 0 && !isLast) continue;
        if (isLast && !isHov && cols > 4 && (cols - 1) % colStride <= 2) continue;
        const cx = snap(ox + col * stepX);
        ctx.fillStyle = isHov
          ? isDark
            ? "#54B8FF"
            : "#0062CC"
          : isDark
          ? "rgba(148, 163, 184, 0.56)"
          : "rgba(71, 85, 105, 0.64)";
        ctx.fillText(`C${String(col + 1).padStart(2, "0")}`, cx, Math.max(13, frameY0 - 4));
      }

      // 3. Hover crosshair guide lines
      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {
        const rowOff = hovRow % 2 === 1 ? stepX / 2 : 0;
        const hcx = pxLine(ox + hovCol * stepX + rowOff);
        const hcy = pxLine(oy + hovRow * sy);
        ctx.save();
        ctx.strokeStyle = isDark ? "rgba(84, 184, 255, 0.36)" : "rgba(0, 98, 204, 0.28)";
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(frameX0, hcy);
        ctx.lineTo(frameX1, hcy);
        ctx.moveTo(hcx, frameY0);
        ctx.lineTo(hcx, frameY1);
        ctx.stroke();
        ctx.restore();
      }

      // 4. Batched Path2D crystal glass prisms with generous optical breathing space (hexR = 0.80)
      const hexR = r * 0.80;
      const ridgeR = hexR * 0.89;
      const shadowPaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const tierPaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const facetPaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const ridgePaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const causticPaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const hotList: number[] = [];

      const shadowDy = Math.max(1.0, Math.min(2.0, r * 0.14));

      for (let i = 0; i < n; i++) {
        const c = i % cols;
        const row = Math.floor(i / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        const tv = tier[i];
        const idx = tv >= 0 && tv <= 3 ? tv : 0;
        if (r >= 4.5) {
          addHexToPath(shadowPaths[idx], cx, cy + shadowDy, hexR * 0.99);
        }
        addHexToPath(tierPaths[idx], cx, cy, hexR);
        if (r >= 5.0) {
          addUpperGlassFacet(facetPaths[idx], cx, cy, hexR);
          addTopRidgeToPath(ridgePaths[idx], cx, cy, ridgeR);
          addBottomCausticToPath(causticPaths[idx], cx, cy, ridgeR);
        }
        if (routed[i]) {
          hotList.push(i);
        }
      }

      // Paint clear frosted SSD glass first (t=3), then backlit jewel glass VRAM/Peer/RAM
      const drawOrder = [3, 0, 1, 2];
      const strokeW = Math.max(0.75, Math.min(1.05, r * 0.085));

      for (const tIdx of drawOrder) {
        if (stats.counts[tIdx] === 0) continue;
        const pal = palettes[tIdx];
        const dimmed = activeTier !== null && activeTier !== tIdx;
        const grad = ctx.createLinearGradient(frameX0, frameY0, frameX1, frameY1);
        grad.addColorStop(0, pal.fillA);
        grad.addColorStop(1, pal.fillB);

        ctx.save();
        // Pass A: Soft optical contact / caustic elevation shadow underneath each glass prism
        if (r >= 4.5 && !dimmed) {
          ctx.fillStyle = pal.shadow;
          ctx.fill(shadowPaths[tIdx]);
        }

        // Pass B: Translucent glass crystal body
        ctx.globalAlpha = dimmed ? (isDark ? 0.14 : 0.22) : 1.0;
        ctx.fillStyle = grad;
        ctx.fill(tierPaths[tIdx]);

        // Pass C: Upper studio-light crystal reflection facet (creates unmistakable glass gloss!)
        if (r >= 5.0 && !dimmed) {
          ctx.fillStyle = pal.facet;
          ctx.fill(facetPaths[tIdx]);
        }

        // Pass D: Razor-sharp outer optical rim
        ctx.strokeStyle = pal.stroke;
        ctx.lineWidth = strokeW;
        ctx.lineJoin = "miter";
        ctx.globalAlpha = dimmed ? 0.22 : 1.0;
        ctx.stroke(tierPaths[tIdx]);

        // Pass E: Crisp bright white upper glass specular ridge + soft lower refracted caustic rim
        if (r >= 5.0 && !dimmed) {
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.strokeStyle = pal.ridge;
          ctx.lineWidth = 0.95;
          ctx.stroke(ridgePaths[tIdx]);

          ctx.strokeStyle = pal.caustic;
          ctx.lineWidth = 0.75;
          ctx.stroke(causticPaths[tIdx]);
        }
        ctx.restore();
      }

      // 5. Routed active hotspots — crisp optical pulse halo (only when routing is live)
      if (hotList.length > 0) {
        ctx.save();
        for (const i of hotList) {
          const tv = tier[i];
          const idx = tv >= 0 && tv <= 3 ? tv : 0;
          if (activeTier !== null && activeTier !== idx) continue;
          const c = i % cols;
          const row = Math.floor(i / cols);
          const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
          const cy = oy + row * sy;
          const wave = 0.5 + 0.5 * Math.sin(pulse + i * 0.4);

          const halo = new Path2D();
          addHexToPath(halo, cx, cy, hexR * (1.12 + wave * 0.08));
          ctx.strokeStyle = isDark ? "rgba(94, 234, 212, 0.90)" : "rgba(0, 112, 243, 0.86)";
          ctx.lineWidth = 1.45;
          ctx.globalAlpha = 0.45 + wave * 0.48;
          ctx.stroke(halo);

          const core = new Path2D();
          addHexToPath(core, cx, cy, hexR * 0.94);
          ctx.strokeStyle = isDark ? "#ECFEFF" : "#FFFFFF";
          ctx.lineWidth = 1.15;
          ctx.globalAlpha = 0.92;
          ctx.stroke(core);

          if (r >= 5) {
            ctx.beginPath();
            ctx.arc(cx, cy, Math.max(1.5, r * 0.19), 0, Math.PI * 2);
            ctx.fillStyle = "#FFFFFF";
            ctx.globalAlpha = 0.9;
            ctx.fill();
          }
        }
        ctx.restore();
      }

      // 6. Hovered cell double-ring precision selection reticle
      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {
        const rowOff = hovRow % 2 === 1 ? stepX / 2 : 0;
        const cx = ox + hovCol * stepX + rowOff;
        const cy = oy + hovRow * sy;
        ctx.save();
        const outer = new Path2D();
        addHexToPath(outer, cx, cy, hexR * 1.24);
        ctx.strokeStyle = isDark ? "#54B8FF" : "#0062CC";
        ctx.lineWidth = 1.8;
        ctx.stroke(outer);

        const inner = new Path2D();
        addHexToPath(inner, cx, cy, hexR * 1.02);
        ctx.strokeStyle = "#FFFFFF";
        ctx.lineWidth = 1.15;
        ctx.stroke(inner);
        ctx.restore();
      }
    };

    paint(0);

    const hasHot = routed.some(Boolean);
    let lastFrame = 0;
    const tick = (ts: number) => {
      if (!document.hidden && ts - lastFrame >= 60) {
        lastFrame = ts;
        paint(ts * 0.0042);
      }
      rafId = window.requestAnimationFrame(tick);
    };
    if (hasHot) {
      rafId = window.requestAnimationFrame(tick);
    }

    const onResize = () => paint(0);
    const ro = new ResizeObserver(onResize);
    ro.observe(wrap);
    window.addEventListener("resize", onResize);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      ro.disconnect();
      window.removeEventListener("resize", onResize);
    };
  }, [tier, routed, theme, hoverIdx, activeTier, palettes, stats.counts]);

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const g = geomRef.current;
    const cv = canvasRef.current;
    if (!g || !cv) return;
    const rect = cv.getBoundingClientRect();
    // Compensate for CSS zoom in browser preview if active
    const scaleX = rect.width > 0 ? cv.clientWidth / rect.width : 1;
    const scaleY = rect.height > 0 ? cv.clientHeight / rect.height : 1;
    const mx = (e.clientX - rect.left) * scaleX;
    const my = (e.clientY - rect.top) * scaleY;
    const approxRow = Math.round((my - g.oy) / g.sy);
    let best = -1;
    let bestD2 = (g.r * 1.12) ** 2;
    for (let row = Math.max(0, approxRow - 1); row <= Math.min(g.rows - 1, approxRow + 1); row++) {
      const rowOff = row % 2 === 1 ? g.stepX / 2 : 0;
      const approxCol = Math.round((mx - g.ox - rowOff) / g.stepX);
      for (let c = Math.max(0, approxCol - 1); c <= Math.min(g.cols - 1, approxCol + 1); c++) {
        const idx = row * g.cols + c;
        if (idx >= tier.length) continue;
        const cx = g.ox + c * g.stepX + rowOff;
        const cy = g.oy + row * g.sy;
        const d2 = (mx - cx) ** 2 + (my - cy) ** 2;
        if (d2 < bestD2) {
          bestD2 = d2;
          best = idx;
        }
      }
    }
    setHoverIdx(best >= 0 ? best : null);
  };

  const zh = lang === "zh";
  const colsForCoord = geomRef.current?.cols || 1;
  const hovTierIdx = hoverIdx !== null ? (tier[hoverIdx] >= 0 && tier[hoverIdx] <= 3 ? tier[hoverIdx] : 0) : null;
  const hovInfo = hovTierIdx !== null ? TIER_INFO[hovTierIdx] : null;
  const hovPal = hovTierIdx !== null ? palettes[hovTierIdx] : null;
  const hovHot = hoverIdx !== null ? Boolean(routed[hoverIdx]) : false;
  const hovRowNum = hoverIdx !== null ? Math.floor(hoverIdx / colsForCoord) + 1 : 0;
  const hovColNum = hoverIdx !== null ? (hoverIdx % colsForCoord) + 1 : 0;

  return (
    <div className="moe-die-shell">
      {/* 1. Integrated Liquid Glass Telemetry Top Bar */}
      <div className="moe-die-top">
        <div className="moe-die-ident">
          <span className={`moe-die-beacon ${stats.hotCount > 0 ? "live" : ""}`} />
          <span className="moe-die-tag mono">SILICON MATRIX</span>
          <span className="moe-die-sep">·</span>
          <span className="moe-die-meta tabular">
            {stats.total.toLocaleString()} {zh ? "专家" : "experts"} · {stats.n} {zh ? "单元" : "cells"}
            <span className="moe-die-muted">
              {" "}
              ({zh ? `约 ${stats.each.toFixed(1)}/格` : `~${stats.each.toFixed(1)}/cell`})
            </span>
          </span>
        </div>

        <div className="moe-die-readout mono">
          {hoverIdx !== null && hovInfo && hovPal ? (
            <span className="moe-inspect-pill">
              <span
                className="moe-inspect-dot"
                style={{ background: hovPal.swatchFill, border: `1px solid ${hovPal.swatchStroke}` }}
              />
              <strong style={{ color: hovPal.text }}>
                #{hoverIdx + 1} · R{String(hovRowNum).padStart(2, "0")}C{String(hovColNum).padStart(2, "0")}
              </strong>
              <span className="moe-die-sep">·</span>
              <span>
                {zh ? hovInfo.zh : hovInfo.en} ({hovInfo.code})
              </span>
              <span className="moe-die-sep">·</span>
              <span className={hovHot ? "moe-hot-text" : "moe-die-muted"}>
                {hovHot ? (zh ? "⚡ 路由激活" : "⚡ ROUTED") : zh ? "静默驻留" : "RESIDENT"}
              </span>
            </span>
          ) : lockedTier !== null ? (
            <button
              type="button"
              className="moe-inspect-pill moe-inspect-clear"
              onClick={() => setLockedTier(null)}
            >
              <span
                className="moe-inspect-dot"
                style={{
                  background: palettes[lockedTier].swatchFill,
                  border: `1px solid ${palettes[lockedTier].swatchStroke}`,
                }}
              />
              <span>
                {zh
                  ? `已聚焦 ${TIER_INFO[lockedTier].zh} · 点击恢复全部`
                  : `Focused ${TIER_INFO[lockedTier].en} · Click to reset`}
              </span>
            </button>
          ) : (
            <span className="moe-status-pill">
              <span className={stats.hotCount > 0 ? "moe-hot-text" : "moe-die-muted"}>
                {stats.hotCount > 0
                  ? zh
                    ? `⚡ 活跃路由 ${stats.hotCount} 格`
                    : `⚡ ${stats.hotCount} Active Routed`
                  : zh
                  ? "活跃路由 0 格"
                  : "0 Active Routed"}
              </span>
              <span className="moe-die-sep">·</span>
              <span className="moe-die-muted">
                {zh ? "点击下方层级可高亮透视" : "Click a tier to isolate"}
              </span>
            </span>
          )}
        </div>
      </div>

      {/* 2. Sleek Segmented Proportion Bar + 4 Liquid Glass Tier Tiles */}
      <div className="moe-die-controls">
        <div className="moe-prop-rail" aria-hidden="true">
          {TIER_INFO.map((m) => {
            const cnt = stats.counts[m.id];
            if (cnt <= 0 || stats.n <= 0) return null;
            const pct = (cnt / stats.n) * 100;
            const dimmed = activeTier !== null && activeTier !== m.id;
            return (
              <div
                key={m.id}
                className="moe-prop-seg"
                style={{
                  width: `${pct}%`,
                  background: palettes[m.id].bar,
                  opacity: dimmed ? 0.22 : 1,
                }}
              />
            );
          })}
        </div>

        <div className="moe-tier-grid">
          {TIER_INFO.map((m) => {
            const pal = palettes[m.id];
            const cnt = stats.counts[m.id];
            const experts = Math.round(cnt * stats.each);
            const pct = stats.n > 0 ? Math.round((cnt / stats.n) * 100) : 0;
            const isSelected = lockedTier === m.id;
            const isDimmed = activeTier !== null && activeTier !== m.id;
            return (
              <button
                key={m.id}
                type="button"
                className={`moe-tier-tile ${isSelected ? "selected" : ""} ${cnt === 0 ? "empty" : ""}`}
                style={{ opacity: isDimmed ? 0.5 : 1 }}
                onMouseEnter={() => cnt > 0 && setHoverTier(m.id)}
                onMouseLeave={() => setHoverTier(null)}
                onClick={() => {
                  if (cnt === 0) return;
                  setLockedTier((prev) => (prev === m.id ? null : m.id));
                }}
              >
                <div className="moe-tier-head">
                  <span className="moe-tier-label">
                    <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
                      <polygon
                        points="8,1 14,4.5 14,11.5 8,15 2,11.5 2,4.5"
                        fill={pal.swatchFill}
                        stroke={pal.swatchStroke}
                        strokeWidth="1.25"
                      />
                    </svg>
                    <span>{zh ? m.zh : m.en}</span>
                    <span className="moe-tier-code mono">{m.code}</span>
                  </span>
                  <span className="moe-tier-pct mono tabular" style={{ color: cnt > 0 ? pal.text : undefined }}>
                    {pct}%
                  </span>
                </div>
                <div className="moe-tier-count tabular mono">
                  {cnt > 0 ? experts.toLocaleString() : "0"}
                  <span className="moe-tier-unit">{zh ? "专家" : "exp"}</span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* 3. Full-Width Razor-Sharp Crystal Glass Silicon Matrix Viewport */}
      <div ref={wrapRef} className="moe-die-stage">
        <canvas
          ref={canvasRef}
          className="moe-die-canvas"
          onMouseMove={handleMouseMove}
          onMouseLeave={() => setHoverIdx(null)}
        />
      </div>
    </div>
  );
});


