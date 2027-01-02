import React, { useEffect, useMemo, useRef } from "react";

export const RingGauge: React.FC<{
  pct: number;
  valueText: string;
  label: string;
  sub?: string;
  color: string;
  size?: number;
  warn?: boolean;
}> = ({ pct, valueText, label, sub, color, size = 104, warn = false }) => {
  const uid = React.useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const clamped = Math.max(0, Math.min(1, Number.isFinite(pct) ? pct : 0));
  const stroke = 9.5;
  const r = (size - stroke) / 2;
  const cx = size / 2;
  const cy = size / 2;
  const circ = 2 * Math.PI * r;
  const dashOffset = circ * (1 - clamped);
  const effectiveColor = warn ? "#F59E0B" : color;
  const gradId = `rg-${uid}`;
  const tipAng = -Math.PI / 2 + clamped * Math.PI * 2;
  const tipX = cx + Math.cos(tipAng) * r;
  const tipY = cy + Math.sin(tipAng) * r;

  return (
    <div className={`ring-item ${warn ? "ring-gauge-warn" : ""}`}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <defs>
          <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={warn ? "#F97316" : effectiveColor} stopOpacity="1" />
            <stop offset="100%" stopColor={warn ? "#FBBF24" : effectiveColor} stopOpacity="0.68" />
          </linearGradient>
        </defs>
        <circle
          cx={cx}
          cy={cy}
          r={r}
          fill="none"
          stroke="var(--track-bg)"
          strokeWidth={stroke}
        />
        <circle
          cx={cx}
          cy={cy}
          r={r}
          fill="none"
          stroke={`url(#${gradId})`}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={dashOffset}
          transform={`rotate(-90 ${cx} ${cy})`}
          style={{ transition: "stroke-dashoffset 280ms cubic-bezier(0.22, 1, 0.36, 1)" }}
        />
        {clamped > 0.02 && (
          <circle
            cx={tipX}
            cy={tipY}
            r={3.2}
            fill="#FFFFFF"
            stroke={effectiveColor}
            strokeWidth={1.8}
          />
        )}
        <text
          x="50%"
          y="50%"
          dominantBaseline="central"
          textAnchor="middle"
          fill={warn ? "var(--orange-text)" : "var(--text-primary)"}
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
  compact?: boolean;
  unit?: string;
  showHover?: boolean;
}> = ({
  data,
  color,
  height = 74,
  ymax,
  emptyText = "–",
  live = false,
  compact = false,
  unit = "",
  showHover = false,
}) => {
  const uid = React.useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const [hoverIdx, setHoverIdx] = React.useState<number | null>(null);
  const pts = (data || []).filter((n) => Number.isFinite(n));
  const hasPositive = pts.some((n) => n > 0);
  if (pts.length < 2 || !hasPositive) {
    if (compact) {
      return (
        <div
          style={{
            position: "relative",
            height,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            color: "var(--text-tertiary)",
            fontSize: 10.5,
            fontWeight: 500,
          }}
        >
          <div
            aria-hidden="true"
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              top: "62%",
              borderTop: "1px dashed var(--border-strong)",
              opacity: 0.45,
            }}
          />
          <span
            style={{
              position: "relative",
              padding: "0 6px",
              background: "var(--bg-card)",
              borderRadius: 4,
              opacity: 0.78,
            }}
          >
            {emptyText}
          </span>
        </div>
      );
    }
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
  const padY = compact ? 5 : 8;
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
  const gradId = `sg-${uid}-${color.replace(/[^a-zA-Z0-9]/g, "")}-${height}`;
  const beaconLeftPct = last ? (last[0] / W) * 100 : 100;
  const beaconTopPct = last ? (last[1] / H) * 100 : 50;

  const hIdx = showHover && hoverIdx !== null ? Math.max(0, Math.min(pts.length - 1, hoverIdx)) : null;
  const hPt = hIdx !== null ? coords[hIdx] : null;
  const hVal = hIdx !== null ? pts[hIdx] : null;

  const handleMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!showHover) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    setHoverIdx(Math.round(frac * (pts.length - 1)));
  };

  return (
    <div
      style={{ position: "relative", width: "100%", height, cursor: showHover ? "crosshair" : undefined }}
      onMouseMove={handleMove}
      onMouseLeave={() => showHover && setHoverIdx(null)}
    >
      <svg
        width="100%"
        height={height}
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        style={{
          display: "block",
          borderRadius: compact ? 6 : 8,
          background: compact ? "transparent" : "var(--bg-subtle)",
        }}
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity={compact ? "0.28" : "0.26"} />
            <stop offset="100%" stopColor={color} stopOpacity="0.01" />
          </linearGradient>
        </defs>
        <line
          x1="0"
          y1={H * 0.55}
          x2={W}
          y2={H * 0.55}
          stroke="var(--border-hairline)"
          strokeDasharray="3 4"
        />
        <path d={areaPath} fill={`url(#${gradId})`} />
        <path
          d={linePath}
          fill="none"
          stroke={color}
          strokeWidth={compact ? "2" : "2.2"}
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
        {hPt && (
          <line
            x1={hPt[0]}
            y1={0}
            x2={hPt[0]}
            y2={H}
            stroke={color}
            strokeOpacity="0.48"
            strokeDasharray="2 2"
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>
      {hPt && hVal !== null && (
        <>
          <span
            style={{
              position: "absolute",
              left: `${((hPt[0] / W) * 100).toFixed(2)}%`,
              top: `${((hPt[1] / H) * 100).toFixed(2)}%`,
              width: 7,
              height: 7,
              borderRadius: "50%",
              background: color,
              border: "1.5px solid var(--bg-card)",
              transform: "translate(-50%, -50%)",
              pointerEvents: "none",
            }}
          />
          <span
            className="mono tabular"
            style={{
              position: "absolute",
              top: 2,
              right: 2,
              fontSize: 10,
              fontWeight: 700,
              lineHeight: 1.2,
              padding: "1.5px 5px",
              borderRadius: 5,
              background: "var(--bg-card)",
              border: "1px solid var(--border-strong)",
              color: "var(--text-primary)",
              pointerEvents: "none",
              boxShadow: "0 2px 8px rgba(15, 23, 42, 0.12)",
            }}
          >
            {hVal >= 100 ? Math.round(hVal) : hVal.toFixed(1)}
            {unit ? ` ${unit}` : ""}
          </span>
        </>
      )}
      {live && last && hPt === null && (
        <span
          className="kpi-dot pulse"
          style={{
            position: "absolute",
            left: `${beaconLeftPct.toFixed(2)}%`,
            top: `${beaconTopPct.toFixed(2)}%`,
            width: 7.5,
            height: 7.5,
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

/* ============================================================================
   MoE Expert Placement — Precision Photonic Die Instrument
   1) Liquid Flow 6.0: Recessed Optical Chamber + Spectrometer Grating + Impact Flash + Hardware-Textured Bays
   2) Hex Lattice 3.0: 3D Chamfered Proud Silicon Chips vs Recessed Quartz Wells + Live Diagonal Photonic Scan
   ============================================================================ */

type MoeViewMode = "flow" | "wafer";
type HexSortMode = "physical" | "grouped";

interface TierPalette {
  solid: string;
  rgb: string;
  pulseRgb: string;
  baseRgb: string;
  gratingFill: string;
  // 3D Crystal Facet colors (zero per-cell gradient allocations!)
  hexBody: string;
  hexTopCap: string;
  hexLightBevel: string;
  hexDarkBevel: string;
  hexStroke: string;
  swatchFill: string;
  swatchGlow: string;
  text: string;
  bar: string;
}

const TIER_INFO = [
  { id: 0, zh: "显存", en: "VRAM", code: "VRAM", hw: "HBM / GDDR" },
  { id: 1, zh: "对卡", en: "Peer", code: "PEER", hw: "PCIe P2P" },
  { id: 2, zh: "内存", en: "RAM", code: "RAM", hw: "DDR" },
  { id: 3, zh: "固态盘", en: "SSD", code: "SSD", hw: "NVMe" },
] as const;

const TIER_PALETTES: Record<"light" | "dark", readonly TierPalette[]> = {
  light: [
    // 0: VRAM — Cut Tourmaline Laser Teal-Emerald
    {
      solid: "#0D9488",
      rgb: "13, 148, 136",
      pulseRgb: "16, 185, 129",
      baseRgb: "13, 148, 136",
      gratingFill: "rgba(13, 148, 136, 0.90)",
      hexBody: "#0F9D8D",
      hexTopCap: "#22BEA7",
      hexLightBevel: "rgba(218, 255, 248, 0.62)",
      hexDarkBevel: "rgba(6, 78, 71, 0.34)",
      hexStroke: "rgba(11, 108, 99, 0.48)",
      swatchFill: "#0D9488",
      swatchGlow: "rgba(13, 148, 136, 0.36)",
      text: "#0F766E",
      bar: "linear-gradient(90deg, #0D9488, #10B981)",
    },
    // 1: Peer — Ice Cobalt Sapphire Crystal
    {
      solid: "#2563EB",
      rgb: "37, 99, 235",
      pulseRgb: "59, 130, 246",
      baseRgb: "37, 99, 235",
      gratingFill: "rgba(37, 99, 235, 0.86)",
      hexBody: "#2B6CE6",
      hexTopCap: "#528FF7",
      hexLightBevel: "rgba(224, 242, 255, 0.60)",
      hexDarkBevel: "rgba(23, 56, 148, 0.34)",
      hexStroke: "rgba(29, 78, 216, 0.46)",
      swatchFill: "#2563EB",
      swatchGlow: "rgba(37, 99, 235, 0.34)",
      text: "#1D4ED8",
      bar: "linear-gradient(90deg, #1D4ED8, #3B82F6)",
    },
    // 2: RAM — Brushed Champagne Gold Silicon
    {
      solid: "#D97706",
      rgb: "217, 119, 6",
      pulseRgb: "245, 158, 11",
      baseRgb: "217, 119, 6",
      gratingFill: "rgba(217, 119, 6, 0.86)",
      hexBody: "#DC820E",
      hexTopCap: "#F3A932",
      hexLightBevel: "rgba(255, 246, 214, 0.66)",
      hexDarkBevel: "rgba(138, 62, 6, 0.34)",
      hexStroke: "rgba(180, 83, 9, 0.44)",
      swatchFill: "#D97706",
      swatchGlow: "rgba(217, 119, 6, 0.34)",
      text: "#B45309",
      bar: "linear-gradient(90deg, #B45309, #F59E0B)",
    },
    // 3: SSD — Recessed Matte Smoked Quartz-Violet + Electric Amethyst Pulses
    {
      solid: "#7C3AED",
      rgb: "124, 58, 237",
      pulseRgb: "124, 58, 237",
      baseRgb: "116, 106, 156",
      gratingFill: "rgba(116, 106, 156, 0.46)",
      hexBody: "rgba(132, 124, 168, 0.30)",
      hexTopCap: "rgba(118, 110, 154, 0.22)",
      hexLightBevel: "rgba(255, 255, 255, 0.45)",
      hexDarkBevel: "rgba(56, 48, 86, 0.20)",
      hexStroke: "rgba(110, 100, 148, 0.32)",
      swatchFill: "#7C3AED",
      swatchGlow: "rgba(124, 58, 237, 0.32)",
      text: "#6D28D9",
      bar: "linear-gradient(90deg, rgba(116, 106, 156, 0.72), rgba(124, 58, 237, 0.84))",
    },
  ],
  dark: [
    // 0: VRAM — Laser Mint-Teal Die
    {
      solid: "#2DD4BF",
      rgb: "45, 212, 191",
      pulseRgb: "52, 232, 170",
      baseRgb: "45, 212, 191",
      gratingFill: "rgba(45, 212, 191, 0.90)",
      hexBody: "#128A7B",
      hexTopCap: "#2AD6BE",
      hexLightBevel: "rgba(186, 255, 244, 0.56)",
      hexDarkBevel: "rgba(4, 34, 32, 0.52)",
      hexStroke: "rgba(94, 234, 212, 0.42)",
      swatchFill: "#2DD4BF",
      swatchGlow: "rgba(45, 212, 191, 0.44)",
      text: "#5EEAD4",
      bar: "linear-gradient(90deg, #14B8A6, #34E8AA)",
    },
    // 1: Peer — Ice Cobalt Die
    {
      solid: "#60A5FA",
      rgb: "96, 165, 250",
      pulseRgb: "96, 165, 250",
      baseRgb: "96, 165, 250",
      gratingFill: "rgba(96, 165, 250, 0.88)",
      hexBody: "#2563C8",
      hexTopCap: "#5FA3FA",
      hexLightBevel: "rgba(210, 232, 255, 0.52)",
      hexDarkBevel: "rgba(10, 24, 62, 0.52)",
      hexStroke: "rgba(147, 197, 253, 0.40)",
      swatchFill: "#60A5FA",
      swatchGlow: "rgba(96, 165, 250, 0.44)",
      text: "#93C5FD",
      bar: "linear-gradient(90deg, #3B82F6, #60A5FA)",
    },
    // 2: RAM — Champagne Titanium Die
    {
      solid: "#FBBF24",
      rgb: "251, 191, 36",
      pulseRgb: "251, 191, 36",
      baseRgb: "251, 191, 36",
      gratingFill: "rgba(251, 191, 36, 0.86)",
      hexBody: "#B6720B",
      hexTopCap: "#F4B932",
      hexLightBevel: "rgba(255, 244, 200, 0.56)",
      hexDarkBevel: "rgba(56, 28, 4, 0.52)",
      hexStroke: "rgba(253, 230, 138, 0.38)",
      swatchFill: "#FBBF24",
      swatchGlow: "rgba(251, 191, 36, 0.44)",
      text: "#FDE68A",
      bar: "linear-gradient(90deg, #D97706, #FBBF24)",
    },
    // 3: SSD — Recessed Dark Obsidian-Quartz Well + Electric Amethyst Pulses
    {
      solid: "#A78BFA",
      rgb: "167, 139, 250",
      pulseRgb: "167, 139, 250",
      baseRgb: "136, 126, 182",
      gratingFill: "rgba(136, 126, 182, 0.42)",
      hexBody: "rgba(104, 96, 148, 0.24)",
      hexTopCap: "rgba(72, 66, 108, 0.26)",
      hexLightBevel: "rgba(196, 181, 253, 0.16)",
      hexDarkBevel: "rgba(4, 6, 14, 0.56)",
      hexStroke: "rgba(167, 139, 250, 0.22)",
      swatchFill: "#A78BFA",
      swatchGlow: "rgba(167, 139, 250, 0.42)",
      text: "#C4B5FD",
      bar: "linear-gradient(90deg, rgba(136, 126, 182, 0.64), rgba(167, 139, 250, 0.82))",
    },
  ],
};

interface ExpertMapHardware {
  gpuCount?: number;
  primaryGpuName?: string;
  vramTotalBytes?: number | null;
  peerGpuName?: string;
  pcieLabel?: string;
  ramTotalBytes?: number | null;
  ramUsedBytes?: number | null;
}

interface ExpertMapTelemetry {
  state?: string;
  tokS?: number | null;
  prefillTokS?: number | null;
  hitRates?: { vram: number; peer: number; ram: number; ssd: number } | null;
  lookupsS?: number | null;
  spillBytes?: number | null;
  hardware?: ExpertMapHardware;
}

interface GratingBin {
  idx: number;
  startIdx: number;
  endIdx: number;
  counts: [number, number, number, number];
  fracs: [number, number, number, number];
  dominant: number;
  hotFrac: number;
}

interface CascadeStrand {
  tier: number;
  binIdx: number;
  anchorFrac: number;
}

interface CascadeParticle {
  tier: number;
  binIdx: number;
  anchorFrac: number;
  dir: "down" | "up";
  t: number;
  speed: number;
  tail: number;
}

interface PortRipple {
  x: number;
  y: number;
  tier: number;
  age: number;
  dur: number;
}

interface PromoArc {
  from: number;
  to: number;
  count: number;
  age: number;
  dur: number;
}

interface HexFlash {
  idx: number;
  tier: number;
  age: number;
  dur: number;
}

interface BayRect {
  id: number;
  x: number;
  y: number;
  w: number;
  h: number;
  cx: number;
  frac: number;
  hit: number;
  expCount: number;
}

const STORAGE_VIEW_KEY = "basalt_moe_view_v2";
const STORAGE_SORT_KEY = "basalt_moe_sort_v2";

// Precomputed pointy-top unit hexagon vertices (angles -90, -30, 30, 90, 150, 210 deg)
const HEX_UNIT_COS = [0, 0.8660254, 0.8660254, 0, -0.8660254, -0.8660254];
const HEX_UNIT_SIN = [-1, -0.5, 0.5, 1, 0.5, -0.5];

function roundRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  const rad = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function bezierPoint(
  p0: { x: number; y: number },
  p1: { x: number; y: number },
  p2: { x: number; y: number },
  p3: { x: number; y: number },
  t: number
) {
  const u = 1 - t;
  const tt = t * t;
  const uu = u * u;
  const uuu = uu * u;
  const ttt = tt * t;
  return {
    x: uuu * p0.x + 3 * uu * t * p1.x + 3 * u * tt * p2.x + ttt * p3.x,
    y: uuu * p0.y + 3 * uu * t * p1.y + 3 * u * tt * p2.y + ttt * p3.y,
  };
}

function shortGpuName(raw?: string): string {
  if (!raw) return "";
  return raw
    .replace(/NVIDIA\s+GeForce\s+/i, "")
    .replace(/NVIDIA\s+/i, "")
    .replace(/AMD\s+Radeon\s+/i, "")
    .replace(/Intel\(R\)\s+Arc\(TM\)\s+/i, "Arc ")
    .trim();
}

function fmtGiBCompact(bytes?: number | null): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return "";
  const gib = bytes / (1024 * 1024 * 1024);
  if (gib >= 10) return `${Math.round(gib)}G`;
  return `${gib.toFixed(1)}G`;
}

function fmtSpillLabel(bytes?: number | null): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return "";
  const gib = bytes / (1024 * 1024 * 1024);
  if (gib >= 100) return `${gib.toFixed(0)} GB`;
  if (gib >= 1) return `${gib.toFixed(1)} GB`;
  const mib = bytes / (1024 * 1024);
  return `${Math.round(mib)} MB`;
}

function chooseHexCols(n: number, availW: number): number {
  if (n <= 16) return Math.min(n, 8);
  const ideal = Math.round(Math.sqrt(n * 3.0));
  const maxByWidth = Math.max(12, Math.floor((availW - 44) / 14));
  return Math.max(12, Math.min(48, ideal, maxByWidth));
}

function tracePointyHex(ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number) {
  ctx.beginPath();
  ctx.moveTo(cx + r * HEX_UNIT_COS[0], cy + r * HEX_UNIT_SIN[0]);
  for (let k = 1; k < 6; k++) {
    ctx.lineTo(cx + r * HEX_UNIT_COS[k], cy + r * HEX_UNIT_SIN[k]);
  }
  ctx.closePath();
}

export const ExpertHexMap: React.FC<{
  tier: number[];
  routed?: Array<boolean | number>;
  totalExperts: number;
  lang: "zh" | "en";
  theme: "light" | "dark" | "system";
  telemetry?: ExpertMapTelemetry;
}> = React.memo(({ tier, routed = [], totalExperts, lang, theme, telemetry }) => {
  const zh = lang === "zh";
  const isDark =
    theme === "dark" ||
    (theme === "system" &&
      typeof document !== "undefined" &&
      (document.documentElement.getAttribute("data-theme") === "dark" ||
        (typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches)));
  const palettes = isDark ? TIER_PALETTES.dark : TIER_PALETTES.light;

  const [view, setView] = React.useState<MoeViewMode>(() => {
    try {
      const saved = localStorage.getItem(STORAGE_VIEW_KEY);
      return saved === "wafer" ? "wafer" : "flow";
    } catch {
      return "flow";
    }
  });
  const [sortMode, setSortMode] = React.useState<HexSortMode>(() => {
    try {
      const saved = localStorage.getItem(STORAGE_SORT_KEY);
      return saved === "grouped" ? "grouped" : "physical";
    } catch {
      return "physical";
    }
  });

  const [selectedTier, setSelectedTier] = React.useState<number | null>(null);
  const [hoverBayTier, setHoverBayTier] = React.useState<number | null>(null);
  const [hoverBinIdx, setHoverBinIdx] = React.useState<number | null>(null);
  const [hoverHexIdx, setHoverHexIdx] = React.useState<number | null>(null);
  const [hexResizeTick, setHexResizeTick] = React.useState(0);

  const flowWrapRef = useRef<HTMLDivElement>(null);
  const flowCanvasRef = useRef<HTMLCanvasElement>(null);
  const hexWrapRef = useRef<HTMLDivElement>(null);
  const hexCanvasRef = useRef<HTMLCanvasElement>(null);

  const switchView = (next: MoeViewMode) => {
    setView(next);
    setHoverBayTier(null);
    setHoverBinIdx(null);
    setHoverHexIdx(null);
    try {
      localStorage.setItem(STORAGE_VIEW_KEY, next);
    } catch {
      /* ignore */
    }
  };

  const toggleSort = () => {
    const next: HexSortMode = sortMode === "physical" ? "grouped" : "physical";
    setSortMode(next);
    try {
      localStorage.setItem(STORAGE_SORT_KEY, next);
    } catch {
      /* ignore */
    }
  };

  const n = tier.length;
  const eachExpert = n > 0 && totalExperts > 0 ? totalExperts / n : 1;

  // Real residency counts & fractions
  const tierCounts = useMemo<[number, number, number, number]>(() => {
    const c: [number, number, number, number] = [0, 0, 0, 0];
    for (let i = 0; i < n; i++) {
      const tv = tier[i];
      if (tv >= 0 && tv <= 3) c[tv]++;
    }
    return c;
  }, [tier, n]);

  const tierFracs = useMemo<[number, number, number, number]>(() => {
    const denom = Math.max(1, n);
    return [tierCounts[0] / denom, tierCounts[1] / denom, tierCounts[2] / denom, tierCounts[3] / denom];
  }, [tierCounts, n]);

  const expertCounts = useMemo<[number, number, number, number]>(() => {
    return [
      Math.round(tierCounts[0] * eachExpert),
      Math.round(tierCounts[1] * eachExpert),
      Math.round(tierCounts[2] * eachExpert),
      Math.round(tierCounts[3] * eachExpert),
    ];
  }, [tierCounts, eachExpert]);

  // Telemetry extraction
  const stateStr = String(telemetry?.state || "idle");
  const isGenerating = stateStr === "generating";
  const isPrefill = stateStr === "reading";
  const isActive = isGenerating || isPrefill;
  const spillText = fmtSpillLabel(telemetry?.spillBytes);
  const hwMeta = telemetry?.hardware;

  const hasLiveHit = Boolean(telemetry?.hitRates);
  const hitRates = useMemo<[number, number, number, number]>(() => {
    if (telemetry?.hitRates) {
      return [
        Math.max(0, telemetry.hitRates.vram || 0),
        Math.max(0, telemetry.hitRates.peer || 0),
        Math.max(0, telemetry.hitRates.ram || 0),
        Math.max(0, telemetry.hitRates.ssd || 0),
      ];
    }
    return tierFracs;
  }, [telemetry?.hitRates, tierFracs]);

  const cacheWarning = isGenerating && hasLiveHit && hitRates[0] < 0.72 && hitRates[2] + hitRates[3] > 0.2;

  // Strategy 1: Hardware-auto-detected active tiers ONLY (100% width auto-reflow, zero dead slots)
  const activeTierIds = useMemo<number[]>(() => {
    const ids: number[] = [];
    const gpuCount = hwMeta?.gpuCount ?? 0;
    for (let ti = 0; ti < 4; ti++) {
      const hasRes = tierCounts[ti] > 0;
      const hasHit = hasLiveHit && hitRates[ti] > 0.005;
      if (ti === 1 && !hasRes && gpuCount < 2) continue;
      const hasSpill = ti === 3 && Boolean(spillText);
      if (hasRes || hasHit || hasSpill) {
        ids.push(ti);
      }
    }
    return ids.length > 0 ? ids : [0];
  }, [tierCounts, hitRates, hasLiveHit, spillText, hwMeta?.gpuCount]);

  // Quiet top-strip hardware status chips when a detected tier sits idle at 0%
  const ramTotalLabel = fmtGiBCompact(hwMeta?.ramTotalBytes);
  const ramStandby = !activeTierIds.includes(2) && Boolean(ramTotalLabel);
  const ssdIdle = !activeTierIds.includes(3);

  // Per-tier concise hardware label for bay subtitles
  const tierHwTags = useMemo<[string, string, string, string]>(() => {
    const gpuShort = shortGpuName(hwMeta?.primaryGpuName);
    const vramGiB = fmtGiBCompact(hwMeta?.vramTotalBytes);
    const vramTag = gpuShort ? (vramGiB ? `${gpuShort} · ${vramGiB}` : gpuShort) : vramGiB ? `GPU · ${vramGiB}` : "HBM / GDDR";
    const peerShort = shortGpuName(hwMeta?.peerGpuName);
    const peerTag = peerShort || hwMeta?.pcieLabel || "PCIe P2P";
    const ramTag = ramTotalLabel ? `DDR · ${ramTotalLabel}` : "DDR";
    const ssdTag = "NVMe";
    return [vramTag, peerTag, ramTag, ssdTag];
  }, [hwMeta, ramTotalLabel]);

  useEffect(() => {
    if (selectedTier !== null && !activeTierIds.includes(selectedTier)) {
      setSelectedTier(null);
    }
  }, [activeTierIds, selectedTier]);

  // Model-agnostic top optical grating bins (NEVER hardcoded to 64 layers!)
  const gratingBins = useMemo<GratingBin[]>(() => {
    if (n <= 0) return [];
    const binCount = n <= 32 ? n : Math.min(72, Math.max(40, Math.round(n / 8)));
    const bins: GratingBin[] = [];
    for (let b = 0; b < binCount; b++) {
      const startIdx = Math.floor((b * n) / binCount);
      const endIdx = Math.max(startIdx + 1, Math.floor(((b + 1) * n) / binCount));
      const counts: [number, number, number, number] = [0, 0, 0, 0];
      let hotCnt = 0;
      for (let i = startIdx; i < endIdx; i++) {
        const tv = tier[i];
        if (tv >= 0 && tv <= 3) counts[tv]++;
        if (routed[i]) hotCnt++;
      }
      const span = Math.max(1, endIdx - startIdx);
      let dom = 0;
      let maxC = -1;
      for (let ti = 0; ti < 4; ti++) {
        if (counts[ti] > maxC) {
          maxC = counts[ti];
          dom = ti;
        }
      }
      bins.push({
        idx: b,
        startIdx,
        endIdx,
        counts,
        fracs: [counts[0] / span, counts[1] / span, counts[2] / span, counts[3] / span],
        dominant: dom,
        hotFrac: hotCnt / span,
      });
    }
    return bins;
  }, [tier, routed, n]);

  // Representative S-curve strands linking REAL grating bins -> bottom bays
  const cascadeStrands = useMemo<CascadeStrand[]>(() => {
    const out: CascadeStrand[] = [];
    const bLen = gratingBins.length;
    if (bLen === 0) return out;
    for (const ti of activeTierIds) {
      const matching: number[] = [];
      for (let b = 0; b < bLen; b++) {
        if (gratingBins[b].counts[ti] > 0) matching.push(b);
      }
      if (matching.length === 0) continue;
      const limit = ti === 0 ? 14 : ti === 3 ? 11 : 8;
      const pickCount = Math.min(limit, matching.length);
      for (let k = 0; k < pickCount; k++) {
        const mIdx = pickCount === 1 ? 0 : Math.round((k / (pickCount - 1)) * (matching.length - 1));
        const binIdx = matching[mIdx];
        const anchorFrac = pickCount === 1 ? 0.5 : k / (pickCount - 1);
        out.push({ tier: ti, binIdx, anchorFrac });
      }
    }
    return out;
  }, [gratingBins, activeTierIds]);

  // Which bins have physical optical coupler pins attached
  const strandBinSet = useMemo(() => {
    const s = new Set<number>();
    for (const sd of cascadeStrands) s.add(sd.binIdx);
    return s;
  }, [cascadeStrands]);

  // Real-time impact energy buffers (grating crystal flash + bay intake ripples)
  const binImpactRef = useRef<Float32Array>(new Float32Array(72));
  const binImpactTierRef = useRef<Int8Array>(new Int8Array(72));
  const portRipplesRef = useRef<PortRipple[]>([]);

  // Real snapshot-diff detection -> Promotion Arcs & Hex Flashes
  const prevTierRef = useRef<number[] | null>(null);
  const promosRef = useRef<PromoArc[]>([]);
  const hexFlashesRef = useRef<HexFlash[]>([]);

  useEffect(() => {
    const prev = prevTierRef.current;
    if (prev && prev.length === n && n > 0) {
      const promoPairs = new Map<string, number>();
      const newFlashes: HexFlash[] = [];
      for (let i = 0; i < n; i++) {
        const oldT = prev[i];
        const newT = tier[i];
        if (oldT !== newT && oldT >= 0 && oldT <= 3 && newT >= 0 && newT <= 3) {
          if (newFlashes.length < 64) {
            newFlashes.push({ idx: i, tier: newT, age: 0, dur: 1.6 });
          }
          if (oldT > newT) {
            const key = `${oldT}->${newT}`;
            promoPairs.set(key, (promoPairs.get(key) || 0) + 1);
          }
        }
      }
      if (newFlashes.length > 0) {
        hexFlashesRef.current = [...hexFlashesRef.current.slice(-48), ...newFlashes];
      }
      promoPairs.forEach((cnt, key) => {
        const [fStr, tStr] = key.split("->");
        promosRef.current.push({
          from: Number(fStr),
          to: Number(tStr),
          count: Math.max(1, Math.round(cnt * eachExpert)),
          age: 0,
          dur: 2.4,
        });
      });
      if (promosRef.current.length > 6) {
        promosRef.current = promosRef.current.slice(-6);
      }
    }
    prevTierRef.current = tier.slice();
  }, [tier, n, eachExpert]);

  // Seed particles & initial impact glow so first rendered frame already feels alive!
  const particlesRef = useRef<CascadeParticle[]>([]);
  useEffect(() => {
    const seeded: CascadeParticle[] = [];
    const byTier = new Map<number, CascadeStrand[]>();
    for (const s of cascadeStrands) {
      const list = byTier.get(s.tier) || [];
      list.push(s);
      byTier.set(s.tier, list);
    }
    const imp = new Float32Array(Math.max(72, gratingBins.length));
    const impTier = new Int8Array(Math.max(72, gratingBins.length));
    const baseSpeeds = [0.70, 0.50, 0.35, 0.20];
    for (const ti of activeTierIds) {
      const strands = byTier.get(ti);
      if (!strands || strands.length === 0) continue;
      const weight = hasLiveHit ? hitRates[ti] : tierFracs[ti];
      const count = Math.max(2, Math.min(22, Math.round(weight * 26)));
      for (let k = 0; k < count; k++) {
        const st = strands[k % strands.length];
        const initT = (k / count + ti * 0.19) % 1;
        seeded.push({
          tier: ti,
          binIdx: st.binIdx,
          anchorFrac: st.anchorFrac,
          dir: k % 3 === 0 ? "down" : "up",
          t: initT,
          speed: baseSpeeds[ti] * (0.86 + (k % 4) * 0.08),
          tail: ti === 0 ? 0.18 : 0.13,
        });
        // Prime initial spectrometer peaks for particles near arrival
        if (k % 3 !== 0 && initT > 0.72 && st.binIdx < imp.length) {
          imp[st.binIdx] = Math.max(imp[st.binIdx], (initT - 0.72) * 3.1);
          impTier[st.binIdx] = ti;
        }
      }
    }
    particlesRef.current = seeded;
    binImpactRef.current = imp;
    binImpactTierRef.current = impTier;
  }, [cascadeStrands, activeTierIds, hitRates, tierFracs, hasLiveHit, gratingBins.length]);

  // Flow hit-test geometry ref
  const flowGeometryRef = useRef<{
    cssW: number;
    H: number;
    gratingX: number;
    gratingY: number;
    gratingW: number;
    gratingH: number;
    bays: BayRect[];
  }>({ cssW: 0, H: 272, gratingX: 14, gratingY: 28, gratingW: 0, gratingH: 28, bays: [] });

  const flowStateRef = useRef({
    isDark,
    palettes,
    zh,
    gratingBins,
    cascadeStrands,
    strandBinSet,
    activeTierIds,
    tierFracs,
    hitRates,
    hasLiveHit,
    expertCounts,
    tierHwTags,
    spillText,
    totalExperts,
    isActive,
    isGenerating,
    isPrefill,
    cacheWarning,
    selectedTier,
    hoverBayTier,
    hoverBinIdx,
  });
  flowStateRef.current = {
    isDark,
    palettes,
    zh,
    gratingBins,
    cascadeStrands,
    strandBinSet,
    activeTierIds,
    tierFracs,
    hitRates,
    hasLiveHit,
    expertCounts,
    tierHwTags,
    spillText,
    totalExperts,
    isActive,
    isGenerating,
    isPrefill,
    cacheWarning,
    selectedTier,
    hoverBayTier,
    hoverBinIdx,
  };

  // ============================================================================
  // Precision Photonic Chamber 6.0 — Liquid Flow Animation & Render Loop
  // ============================================================================
  useEffect(() => {
    if (view !== "flow") return;
    let rafId = 0;
    let lastTs = performance.now();

    const draw = (ts: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (ts - lastTs) * 0.001));
      lastTs = ts;
      const now = ts * 0.001;

      const wrap = flowWrapRef.current;
      const cv = flowCanvasRef.current;
      if (!wrap || !cv) {
        rafId = requestAnimationFrame(draw);
        return;
      }

      const cssW = Math.floor(wrap.clientWidth);
      if (cssW <= 40) {
        rafId = requestAnimationFrame(draw);
        return;
      }

      const st = flowStateRef.current;
      const H = 272;
      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      const targetW = Math.round(cssW * dpr);
      const targetH = Math.round(H * dpr);
      if (cv.width !== targetW || cv.height !== targetH) {
        cv.width = targetW;
        cv.height = targetH;
        cv.style.width = `${cssW}px`;
        cv.style.height = `${H}px`;
      }

      const ctx = cv.getContext("2d");
      if (!ctx) {
        rafId = requestAnimationFrame(draw);
        return;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, H);

      // Outer Machined Recessed Optical Chamber frame
      const chX = 1;
      const chY = 1;
      const chW = cssW - 2;
      const chH = H - 2;
      const padX = 14;
      const gratingX = chX + padX;
      const gratingW = chW - padX * 2;
      const gratingY = 26;
      const gratingH = 28; // top 8px relief crown + bottom 20px crystal prism bars
      const bayH = 70;
      const bayY = chY + chH - bayH - 11;
      const bayGap = st.activeTierIds.length >= 4 ? 8 : 11;

      const bayCount = Math.max(1, st.activeTierIds.length);
      const bayW = (gratingW - (bayCount - 1) * bayGap) / bayCount;
      const bayMap = new Map<number, BayRect>();
      const bays: BayRect[] = st.activeTierIds.map((ti, idx) => {
        const bx = gratingX + idx * (bayW + bayGap);
        const rect: BayRect = {
          id: ti,
          x: bx,
          y: bayY,
          w: bayW,
          h: bayH,
          cx: bx + bayW / 2,
          frac: st.tierFracs[ti],
          hit: st.hitRates[ti],
          expCount: st.expertCounts[ti],
        };
        bayMap.set(ti, rect);
        return rect;
      });

      flowGeometryRef.current = { cssW, H, gratingX, gratingY, gratingW, gratingH, bays };

      const bins = st.gratingBins;
      const bLen = Math.max(1, bins.length);
      const hoveredBin =
        st.hoverBinIdx !== null && st.hoverBinIdx >= 0 && st.hoverBinIdx < bins.length
          ? bins[st.hoverBinIdx]
          : null;
      const focusTier = st.hoverBayTier !== null ? st.hoverBayTier : st.selectedTier;

      const slotPitch = gratingW / bLen;
      const binCenterX = (bi: number) => gratingX + (bi + 0.5) * slotPitch;
      const bayAnchorX = (bay: BayRect, frac: number) => bay.x + 22 + frac * Math.max(1, bay.w - 44);

      // 1. Recessed Optical Glass Chamber Substrate + Ambient Volumetric Bloom
      ctx.save();
      roundRectPath(ctx, chX, chY, chW, chH, 13);
      ctx.clip();

      const chBg = ctx.createLinearGradient(0, chY, 0, chY + chH);
      if (st.isDark) {
        chBg.addColorStop(0, "#0A101C");
        chBg.addColorStop(0.48, "#0E1626");
        chBg.addColorStop(1, "#090E18");
      } else {
        chBg.addColorStop(0, "#F1F5FB");
        chBg.addColorStop(0.45, "#F8FAFE");
        chBg.addColorStop(1, "#EDF2FA");
      }
      ctx.fillStyle = chBg;
      ctx.fillRect(chX, chY, chW, chH);

      // Volumetric ambient optical scatter blooms anchored above active bays (subtle photonic depth!)
      for (const b of bays) {
        const pal = st.palettes[b.id];
        const strength = st.hasLiveHit ? Math.max(0.18, b.hit) : Math.max(0.18, b.frac);
        const rad = Math.max(120, b.w * 0.72);
        const bloom = ctx.createRadialGradient(b.cx, bayY - 10, 6, b.cx, bayY - 26, rad);
        const peakAlpha =
          b.id === 0
            ? st.isDark
              ? 0.13 * strength
              : 0.085 * strength
            : b.id === 3
            ? st.isDark
              ? 0.08 * strength
              : 0.05 * strength
            : st.isDark
            ? 0.07 * strength
            : 0.045 * strength;
        bloom.addColorStop(0, `rgba(${pal.pulseRgb}, ${peakAlpha.toFixed(3)})`);
        bloom.addColorStop(1, `rgba(${pal.pulseRgb}, 0)`);
        ctx.fillStyle = bloom;
        ctx.fillRect(chX, gratingY + gratingH, chW, bayY - gratingY - gratingH + 24);
      }

      // Precision Leica/Oscilloscope focal plane hairlines & micro-crosshair ticks
      const sy = gratingY + gratingH + 4;
      const dy = bayY - 2;
      const midSpan = dy - sy;
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.05)" : "rgba(100, 116, 139, 0.08)";
      ctx.lineWidth = 0.75;
      for (let f = 0.25; f <= 0.76; f += 0.25) {
        const ly = Math.round(sy + midSpan * f) + 0.5;
        ctx.beginPath();
        ctx.moveTo(gratingX, ly);
        ctx.lineTo(gratingX + gratingW, ly);
        ctx.stroke();
      }
      // Subtle '+' optical fiducials on focal planes
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.13)" : "rgba(100, 116, 139, 0.16)";
      ctx.lineWidth = 0.8;
      for (let gx = gratingX + 40; gx < gratingX + gratingW - 24; gx += 76) {
        const cyMid = sy + midSpan * 0.5;
        ctx.beginPath();
        ctx.moveTo(gx - 2.5, cyMid);
        ctx.lineTo(gx + 2.5, cyMid);
        ctx.moveTo(gx, cyMid - 2.5);
        ctx.lineTo(gx, cyMid + 2.5);
        ctx.stroke();
      }

      // Left & right machined vernier edge ticks
      ctx.strokeStyle = st.isDark ? "rgba(148, 163, 184, 0.20)" : "rgba(100, 116, 139, 0.22)";
      ctx.lineWidth = 0.8;
      for (let k = 0; k <= 8; k++) {
        const ty = sy + (k / 8) * midSpan;
        const tickLen = k % 4 === 0 ? 5.5 : 3;
        ctx.beginPath();
        ctx.moveTo(chX + 3, ty);
        ctx.lineTo(chX + 3 + tickLen, ty);
        ctx.moveTo(chX + chW - 3 - tickLen, ty);
        ctx.lineTo(chX + chW - 3, ty);
        ctx.stroke();
      }

      // Subtle top recessed bevel shadow inside chamber
      const topShadow = ctx.createLinearGradient(0, chY, 0, chY + 14);
      topShadow.addColorStop(0, st.isDark ? "rgba(0, 0, 0, 0.34)" : "rgba(15, 23, 42, 0.055)");
      topShadow.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = topShadow;
      ctx.fillRect(chX, chY, chW, 14);

      ctx.restore(); // end chamber clip

      // Outer chamber machined hairline frame + corner optical brackets
      roundRectPath(ctx, chX, chY, chW, chH, 13);
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.16)" : "rgba(148, 175, 212, 0.34)";
      ctx.lineWidth = 1;
      ctx.stroke();

      // Corner optical micro-reticles on chamber
      ctx.save();
      ctx.strokeStyle = st.isDark ? "rgba(45, 212, 191, 0.40)" : "rgba(13, 148, 136, 0.38)";
      ctx.lineWidth = 1.2;
      const cl = 9;
      const cm = 5;
      ctx.beginPath();
      ctx.moveTo(chX + cm, chY + cm + cl);
      ctx.lineTo(chX + cm, chY + cm);
      ctx.lineTo(chX + cm + cl, chY + cm);
      ctx.moveTo(chX + chW - cm - cl, chY + cm);
      ctx.lineTo(chX + chW - cm, chY + cm);
      ctx.lineTo(chX + chW - cm, chY + cm + cl);
      ctx.moveTo(chX + cm, chY + chH - cm - cl);
      ctx.lineTo(chX + cm, chY + chH - cm);
      ctx.lineTo(chX + cm + cl, chY + chH - cm);
      ctx.moveTo(chX + chW - cm - cl, chY + chH - cm);
      ctx.lineTo(chX + chW - cm, chY + chH - cm);
      ctx.lineTo(chX + chW - cm, chY + chH - cm - cl);
      ctx.stroke();
      ctx.restore();

      // 2. Top Scale Captions (100% model-agnostic)
      ctx.save();
      ctx.font = '600 9.5px "SF Mono", ui-monospace, -apple-system, sans-serif';
      ctx.textBaseline = "middle";
      const mutedText = st.isDark ? "rgba(148, 163, 184, 0.78)" : "#64748B";
      ctx.fillStyle = mutedText;
      ctx.textAlign = "left";
      ctx.fillText(st.zh ? "▸ 浅层 · INPUT" : "▸ SHALLOW · INPUT", gratingX + 1, 14);
      ctx.textAlign = "right";
      ctx.fillText(st.zh ? "深层 · OUTPUT ◂" : "DEEP · OUTPUT ◂", gratingX + gratingW - 1, 14);

      ctx.textAlign = "center";
      if (hoveredBin) {
        const parts: string[] = [];
        for (const ti of st.activeTierIds) {
          if (hoveredBin.counts[ti] > 0) {
            parts.push(`${st.zh ? TIER_INFO[ti].zh : TIER_INFO[ti].en} ${Math.round(hoveredBin.fracs[ti] * 100)}%`);
          }
        }
        const rangeLabel =
          hoveredBin.startIdx + 1 === hoveredBin.endIdx
            ? `#${hoveredBin.startIdx + 1}`
            : `#${hoveredBin.startIdx + 1}–${hoveredBin.endIdx}`;
        ctx.fillStyle = st.palettes[hoveredBin.dominant].text;
        ctx.font = '700 10px "SF Mono", ui-monospace, monospace';
        ctx.fillText(`${rangeLabel} · ${parts.join(" / ")}`, cssW / 2, 14);
      } else if (focusTier !== null) {
        const info = TIER_INFO[focusTier];
        ctx.fillStyle = st.palettes[focusTier].text;
        ctx.font = '650 10px -apple-system, BlinkMacSystemFont, sans-serif';
        ctx.fillText(
          st.zh
            ? `已聚焦：${info.zh} (${info.code}) · 驻留 ${Math.round(st.tierFracs[focusTier] * 100)}%`
            : `Focus: ${info.en} · Residency ${Math.round(st.tierFracs[focusTier] * 100)}%`,
          cssW / 2,
          14
        );
      } else if (cssW > 460) {
        ctx.fillStyle = st.isDark ? "rgba(148, 163, 184, 0.58)" : "rgba(100, 116, 139, 0.78)";
        ctx.font = '550 9.5px "SF Mono", ui-monospace, -apple-system, sans-serif';
        ctx.fillText(
          st.zh
            ? `MoE 光学层序光栅 · ${st.totalExperts.toLocaleString()} 专家（悬停透视流向）`
            : `MoE Photonic Layer Grating · ${st.totalExperts.toLocaleString()} experts`,
          cssW / 2,
          14
        );
      }
      ctx.restore();

      // 3. Dual-Pass Optical Glass Fibers (Soft Sheath + Crisp Photonic Core)
      const midY = (sy + dy) * 0.52;
      for (let i = 0; i < st.cascadeStrands.length; i++) {
        const sd = st.cascadeStrands[i];
        const bay = bayMap.get(sd.tier);
        if (!bay) continue;
        const pal = st.palettes[sd.tier];
        const sx = binCenterX(sd.binIdx);
        const dx = bayAnchorX(bay, sd.anchorFrac);

        const dimByBay = focusTier !== null && focusTier !== sd.tier;
        const dimByBin = hoveredBin !== null && hoveredBin.idx !== sd.binIdx;
        const isHot =
          (hoveredBin !== null && hoveredBin.idx === sd.binIdx) ||
          (focusTier !== null && focusTier === sd.tier && hoveredBin === null);

        ctx.save();
        if (isHot) {
          // Volumetric sheath
          ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.16 : 0.12})`;
          ctx.lineWidth = 4.2;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);
          ctx.stroke();

          ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.80 : 0.72})`;
          ctx.lineWidth = hoveredBin ? 1.65 : 1.25;
          ctx.stroke();
        } else if (dimByBay || dimByBin) {
          ctx.strokeStyle = `rgba(${pal.baseRgb}, ${st.isDark ? 0.045 : 0.04})`;
          ctx.lineWidth = 0.75;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);
          ctx.stroke();
        } else {
          // Subtle glass optical sheath for depth
          if (sd.tier !== 3) {
            ctx.strokeStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.065 : 0.048})`;
            ctx.lineWidth = 3.2;
            ctx.beginPath();
            ctx.moveTo(sx, sy);
            ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);
            ctx.stroke();
          }
          const coreAlpha =
            sd.tier === 3
              ? st.isDark
                ? 0.18
                : 0.15
              : st.isDark
              ? 0.34
              : 0.28;
          ctx.strokeStyle = `rgba(${sd.tier === 3 ? pal.baseRgb : pal.rgb}, ${coreAlpha})`;
          ctx.lineWidth = sd.tier === 0 ? 1.0 : 0.85;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);
          ctx.stroke();
        }
        ctx.restore();
      }

      // Dynamic hover highlight fibers for ANY hovered grating bin
      if (hoveredBin) {
        const sx = binCenterX(hoveredBin.idx);
        for (const ti of st.activeTierIds) {
          if (hoveredBin.counts[ti] <= 0) continue;
          const bay = bayMap.get(ti);
          if (!bay) continue;
          const pal = st.palettes[ti];
          const dx = bayAnchorX(bay, hoveredBin.idx / Math.max(1, bLen - 1));
          ctx.save();
          ctx.strokeStyle = `rgba(${pal.pulseRgb}, 0.22)`;
          ctx.lineWidth = 5.2;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);
          ctx.stroke();
          ctx.strokeStyle = `rgba(${pal.pulseRgb}, 0.94)`;
          ctx.lineWidth = 1.9;
          ctx.stroke();

          ctx.fillStyle = "#FFFFFF";
          ctx.beginPath();
          ctx.arc(dx, dy, 2.4, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = pal.solid;
          ctx.lineWidth = 1.4;
          ctx.stroke();
          ctx.restore();
        }
      }

      // Decay real-time grating crystal impact energies
      const impArr = binImpactRef.current;
      const impTierArr = binImpactTierRef.current;
      for (let i = 0; i < impArr.length; i++) {
        if (impArr[i] > 0) impArr[i] = Math.max(0, impArr[i] - dt * 2.1);
      }

      // 4. Live Inference Photonic Packets + Impact Injection (Grating Flash + Bay Port Ripples)
      const speedMult = st.cacheWarning ? 0.86 : st.isPrefill ? 1.3 : st.isGenerating ? 1.08 : 0;

      if (st.isActive && st.isPrefill) {
        const spanY = dy - sy;
        const frac = (now * 0.88) % 1;
        const wy = sy + frac * spanY;
        const wg = ctx.createLinearGradient(0, wy - 20, 0, wy + 20);
        wg.addColorStop(0, "rgba(14, 165, 233, 0)");
        wg.addColorStop(0.5, st.isDark ? "rgba(56, 189, 248, 0.24)" : "rgba(14, 165, 233, 0.18)");
        wg.addColorStop(1, "rgba(14, 165, 233, 0)");
        ctx.fillStyle = wg;
        ctx.fillRect(gratingX, wy - 20, gratingW, 40);

        ctx.strokeStyle = st.isDark ? "rgba(186, 230, 253, 0.82)" : "rgba(14, 165, 233, 0.78)";
        ctx.lineWidth = 1.35;
        ctx.beginPath();
        ctx.moveTo(gratingX, wy);
        ctx.lineTo(gratingX + gratingW, wy);
        ctx.stroke();

        for (let i = 0; i < st.cascadeStrands.length; i += 2) {
          const sd = st.cascadeStrands[i];
          const bay = bayMap.get(sd.tier);
          if (!bay) continue;
          if (focusTier !== null && focusTier !== sd.tier) continue;
          const sx = binCenterX(sd.binIdx);
          const dx = bayAnchorX(bay, sd.anchorFrac);
          const pt = bezierPoint({ x: sx, y: sy }, { x: sx, y: midY }, { x: dx, y: midY }, { x: dx, y: dy }, frac);
          const pal = st.palettes[sd.tier];
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 4.4, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.34)`;
          ctx.fill();
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 1.8, 0, Math.PI * 2);
          ctx.fillStyle = "#FFFFFF";
          ctx.fill();
        }
      } else if (st.isActive && st.isGenerating) {
        const particles = particlesRef.current;
        for (let i = 0; i < particles.length; i++) {
          const ptc = particles[i];
          const bay = bayMap.get(ptc.tier);
          if (!bay) continue;
          const prevT = ptc.t;
          ptc.t = (ptc.t + ptc.speed * speedMult * dt) % 1;

          const sx = binCenterX(ptc.binIdx);
          const dx = bayAnchorX(bay, ptc.anchorFrac);

          // Trigger real physical impact glow when an upward beam strikes the top grating bar!
          if (ptc.dir === "up" && prevT > ptc.t) {
            if (ptc.binIdx < impArr.length) {
              impArr[ptc.binIdx] = 1.0;
              impTierArr[ptc.binIdx] = ptc.tier;
            }
            if (portRipplesRef.current.length < 18) {
              portRipplesRef.current.push({ x: dx, y: dy + 1, tier: ptc.tier, age: 0, dur: 0.55 });
            }
          }

          if (focusTier !== null && focusTier !== ptc.tier) continue;
          if (hoveredBin !== null && hoveredBin.counts[ptc.tier] <= 0) continue;

          const pal = st.palettes[ptc.tier];
          const p0 = { x: sx, y: sy };
          const p1 = { x: sx, y: midY };
          const p2 = { x: dx, y: midY };
          const p3 = { x: dx, y: dy };

          const isUp = ptc.dir === "up";
          const headT = isUp ? 1 - ptc.t : ptc.t;
          const sign = isUp ? 1 : -1;
          const hd = bezierPoint(p0, p1, p2, p3, headT);

          ctx.save();
          if (isUp && ptc.tier === 3) {
            // Precision Electric Amethyst NVMe Crystal Capsule + ionized wake
            const tailPt = bezierPoint(p0, p1, p2, p3, Math.min(1, headT + 0.11));
            ctx.strokeStyle = `rgba(${pal.pulseRgb}, 0.42)`;
            ctx.lineWidth = 2.0;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(hd.x, hd.y);
            ctx.lineTo(tailPt.x, tailPt.y);
            ctx.stroke();

            // Outer soft amethyst halo
            roundRectPath(ctx, hd.x - 4.2, hd.y - 6.8, 8.4, 13.0, 3.8);
            ctx.fillStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.28 : 0.20})`;
            ctx.fill();

            // Faceted crystal capsule body
            roundRectPath(ctx, hd.x - 2.4, hd.y - 4.9, 4.8, 9.6, 2.2);
            ctx.fillStyle = st.isDark ? "#A78BFA" : "#7C3AED";
            ctx.fill();

            // Crisp white leading prism edge
            ctx.fillStyle = "#FFFFFF";
            ctx.fillRect(hd.x - 1.5, hd.y - 3.6, 3.0, 1.7);
            ctx.restore();
            continue;
          }

          ctx.lineCap = "round";
          const segs = isUp ? 6 : 2;
          // Soft outer laser bloom sheath on rising weight beams
          if (isUp) {
            const pTail = bezierPoint(p0, p1, p2, p3, Math.min(1, headT + ptc.tail * 0.65));
            ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.24 : 0.18})`;
            ctx.lineWidth = 5.4;
            ctx.beginPath();
            ctx.moveTo(hd.x, hd.y);
            ctx.lineTo(pTail.x, pTail.y);
            ctx.stroke();
          }
          for (let s = 0; s < segs; s++) {
            const a = s / segs;
            const b = (s + 1) / segs;
            const pA = bezierPoint(p0, p1, p2, p3, Math.max(0, Math.min(1, headT + sign * ptc.tail * a)));
            const pB = bezierPoint(p0, p1, p2, p3, Math.max(0, Math.min(1, headT + sign * ptc.tail * b)));
            ctx.strokeStyle = isUp
              ? `rgba(${pal.pulseRgb}, ${Math.pow(1 - a, 1.25) * 0.98})`
              : `rgba(${pal.pulseRgb}, ${(1 - a) * 0.46})`;
            ctx.lineWidth = (isUp ? 2.7 : 1.1) * (1 - a * 0.58);
            ctx.beginPath();
            ctx.moveTo(pA.x, pA.y);
            ctx.lineTo(pB.x, pB.y);
            ctx.stroke();
          }
          if (isUp) {
            ctx.beginPath();
            ctx.arc(hd.x, hd.y, 4.8, 0, Math.PI * 2);
            ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.34)`;
            ctx.fill();
            ctx.beginPath();
            ctx.arc(hd.x, hd.y, 1.85, 0, Math.PI * 2);
            ctx.fillStyle = "#FFFFFF";
            ctx.fill();
          }
          ctx.restore();
        }
      } else {
        // Serene standby photonic heartbeat beads
        const seenPerTier = new Map<number, number>();
        for (let i = 0; i < st.cascadeStrands.length; i++) {
          const sd = st.cascadeStrands[i];
          const countSoFar = seenPerTier.get(sd.tier) || 0;
          if (countSoFar >= 2) continue;
          seenPerTier.set(sd.tier, countSoFar + 1);
          const bay = bayMap.get(sd.tier);
          if (!bay) continue;
          if (focusTier !== null && focusTier !== sd.tier) continue;
          const pal = st.palettes[sd.tier];
          const sx = binCenterX(sd.binIdx);
          const dx = bayAnchorX(bay, sd.anchorFrac);
          const t = 1 - ((now * 0.20 + sd.tier * 0.27 + countSoFar * 0.48) % 1);
          const pt = bezierPoint({ x: sx, y: sy }, { x: sx, y: midY }, { x: dx, y: midY }, { x: dx, y: dy }, t);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 3.4, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.22)`;
          ctx.fill();
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 1.6, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.72)`;
          ctx.fill();
        }
      }

      // Render bay photonic port launch ripples
      portRipplesRef.current = portRipplesRef.current.filter((rp) => rp.age < rp.dur);
      for (const rp of portRipplesRef.current) {
        rp.age += dt;
        const prog = Math.min(1, rp.age / rp.dur);
        const pal = st.palettes[rp.tier];
        ctx.save();
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${(1 - prog) * 0.65})`;
        ctx.lineWidth = 1.2 * (1 - prog * 0.5);
        ctx.beginPath();
        ctx.arc(rp.x, rp.y, 2.5 + prog * 11, Math.PI, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // 5. Top Variable-Relief Optical Spectrometer Grating + Real-Time Impact Flash + Coupler Pins
      const baseTrayY = gratingY + 6;
      const baseTrayH = gratingH - 6; // 22px recessed prism rail; top 6px is dynamic spectrometer lift zone!

      ctx.save();
      roundRectPath(ctx, gratingX, baseTrayY, gratingW, baseTrayH, 6.5);
      ctx.fillStyle = st.isDark ? "rgba(6, 10, 18, 0.76)" : "rgba(226, 234, 246, 0.68)";
      ctx.fill();
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.18)" : "rgba(148, 175, 212, 0.36)";
      ctx.lineWidth = 0.9;
      ctx.stroke();

      const innerPadX = 3;
      const innerPadY = 2.5;
      const innerW = gratingW - innerPadX * 2;
      const baseBarH = baseTrayH - innerPadY * 2;
      const gap = bLen > 52 ? 1.5 : 2.1;
      const barW = Math.max(2.0, (innerW - gap * (bLen - 1)) / bLen);
      const barBottom = baseTrayY + baseTrayH - innerPadY;

      for (let b = 0; b < bins.length; b++) {
        const bin = bins[b];
        const bx = gratingX + innerPadX + b * (barW + gap);
        const isHov = hoveredBin?.idx === b;
        const dim = focusTier !== null && bin.counts[focusTier] === 0;
        const impact = b < impArr.length ? impArr[b] : 0;
        const impactT = b < impTierArr.length ? impTierArr[b] : bin.dominant;

        // Subtle organic spectrometer lift from real impact energy + routed hot fraction!
        const lift = isHov
          ? 5.5
          : st.isActive
          ? Math.min(5.5, impact * 4.8 + bin.hotFrac * 2.4)
          : bin.hotFrac * 1.6;
        const barHeight = baseBarH + lift;
        const barTop = barBottom - barHeight;

        ctx.save();
        ctx.globalAlpha = dim ? 0.15 : 1;
        roundRectPath(ctx, bx, barTop, barW, barHeight, Math.min(2.2, barW * 0.4));
        ctx.clip();

        // Proportional vertical crystal stack (VRAM top -> SSD smoked quartz bottom)
        let curY = barTop;
        for (let ti = 0; ti < 4; ti++) {
          const f = bin.fracs[ti];
          if (f <= 0) continue;
          const segH = Math.max(1, f * barHeight);
          const pal = st.palettes[ti];
          const segDim = focusTier !== null && focusTier !== ti;
          ctx.fillStyle = segDim ? `rgba(${pal.baseRgb}, 0.22)` : pal.gratingFill;
          ctx.fillRect(bx, curY, barW, segH + 0.6);
          curY += segH;
        }

        // Crisp chamfered crystal glass specular sheen
        const sheen = ctx.createLinearGradient(0, barTop, 0, barBottom);
        sheen.addColorStop(0, "rgba(255, 255, 255, 0.46)");
        sheen.addColorStop(0.38, "rgba(255, 255, 255, 0.06)");
        sheen.addColorStop(1, "rgba(0, 0, 0, 0.10)");
        ctx.fillStyle = sheen;
        ctx.fillRect(bx, barTop, barW, barHeight);

        // Impact flash bloom right inside the struck crystal bar!
        if (impact > 0.08 && !dim) {
          ctx.fillStyle = `rgba(255, 255, 255, ${(impact * 0.62).toFixed(3)})`;
          ctx.fillRect(bx, barTop, barW, Math.max(3, barHeight * 0.42));
        }
        ctx.restore();

        // Crisp photonic impact crown glint above struck crystal bar
        if (impact > 0.18 && !dim) {
          const ipal = st.palettes[impactT] || st.palettes[bin.dominant];
          ctx.fillStyle = `rgba(${ipal.pulseRgb}, ${(impact * 0.88).toFixed(3)})`;
          ctx.fillRect(bx, barTop - 2.2, barW, 1.6);
        }

        // Optical coupler pin on bottom edge of grating tray for strand-attached bins
        if (st.strandBinSet.has(b) && !dim) {
          const pinX = bx + barW / 2;
          const pinPal = st.palettes[impact > 0.2 ? impactT : bin.dominant];
          ctx.fillStyle =
            impact > 0.25 || isHov
              ? "#FFFFFF"
              : `rgba(${pinPal.pulseRgb}, ${st.isDark ? 0.62 : 0.56})`;
          ctx.fillRect(pinX - 0.9, baseTrayY + baseTrayH - 0.5, 1.8, 3.2);
        }

        if (isHov) {
          roundRectPath(ctx, bx - 0.6, barTop - 0.6, barW + 1.2, barHeight + 1.2, 2.5);
          ctx.strokeStyle = st.isDark ? "#FFFFFF" : "#0F172A";
          ctx.lineWidth = 1.3;
          ctx.stroke();
        }
      }

      // Moving refractive laser sweep across grating tray
      ctx.save();
      roundRectPath(ctx, gratingX, baseTrayY, gratingW, baseTrayH, 6.5);
      ctx.clip();
      const sweepSpeed = st.isActive ? 0.26 : 0.09;
      const laserX = gratingX - 44 + ((now * sweepSpeed) % 1) * (gratingW + 88);
      const lg = ctx.createLinearGradient(laserX - 36, 0, laserX + 36, 0);
      lg.addColorStop(0, "rgba(255, 255, 255, 0)");
      lg.addColorStop(
        0.5,
        st.isActive
          ? st.isDark
            ? "rgba(255, 255, 255, 0.58)"
            : "rgba(255, 255, 255, 0.82)"
          : st.isDark
          ? "rgba(255, 255, 255, 0.16)"
          : "rgba(255, 255, 255, 0.34)"
      );
      lg.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = lg;
      ctx.fillRect(laserX - 36, baseTrayY, 72, baseTrayH);
      ctx.restore();
      ctx.restore();

      // 6. Tactile Hardware-Differentiated Bottom Bays (Photonic Intake Lens + Micro-Textures + 24-Seg Crystal Gauge)
      const activePromoTargets = new Set<number>();
      for (const pr of promosRef.current) {
        if (pr.age < pr.dur) activePromoTargets.add(pr.to);
      }

      for (let i = 0; i < bays.length; i++) {
        const b = bays[i];
        const info = TIER_INFO[b.id];
        const pal = st.palettes[b.id];
        const dim =
          (focusTier !== null && focusTier !== b.id) ||
          (hoveredBin !== null && hoveredBin.counts[b.id] <= 0);
        const isFocused = st.selectedTier === b.id || st.hoverBayTier === b.id;
        const hasPromo = activePromoTargets.has(b.id);

        ctx.save();
        ctx.globalAlpha = dim ? 0.28 : 1;

        // Clip bay glass housing
        ctx.save();
        roundRectPath(ctx, b.x, b.y, b.w, b.h, 11);
        ctx.clip();

        // Hardware-specific glass housing surface (SSD noticeably more smoked quartz; VRAM brighter optical crystal!)
        const bayGrad = ctx.createLinearGradient(0, b.y, 0, b.y + b.h);
        if (st.isDark) {
          if (b.id === 3) {
            bayGrad.addColorStop(0, isFocused ? "rgba(32, 29, 48, 0.92)" : "rgba(20, 21, 34, 0.90)");
            bayGrad.addColorStop(1, "rgba(13, 15, 25, 0.94)");
          } else {
            bayGrad.addColorStop(0, isFocused ? "rgba(255, 255, 255, 0.095)" : "rgba(255, 255, 255, 0.062)");
            bayGrad.addColorStop(1, "rgba(255, 255, 255, 0.025)");
          }
        } else {
          if (b.id === 3) {
            bayGrad.addColorStop(0, isFocused ? "rgba(246, 244, 252, 0.98)" : "rgba(241, 240, 248, 0.94)");
            bayGrad.addColorStop(1, "rgba(233, 232, 244, 0.92)");
          } else {
            bayGrad.addColorStop(0, isFocused ? "rgba(255, 255, 255, 0.99)" : "rgba(255, 255, 255, 0.94)");
            bayGrad.addColorStop(1, "rgba(246, 249, 254, 0.90)");
          }
        }
        ctx.fillStyle = bayGrad;
        ctx.fillRect(b.x, b.y, b.w, b.h);

        // Distinctive Subtle Hardware Micro-Textures (VRAM silicon buses / Peer PCIe chevrons / RAM DIMM pins / SSD NAND grid)
        ctx.save();
        if (b.id === 0) {
          // HBM / GDDR parallel high-speed micro-bus traces in lower-right corner
          ctx.strokeStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.09 : 0.065})`;
          ctx.lineWidth = 0.85;
          for (let k = 0; k < 4; k++) {
            const ty = b.y + b.h - 22 - k * 4.5;
            ctx.beginPath();
            ctx.moveTo(b.x + b.w * 0.56 + k * 7, ty);
            ctx.lineTo(b.x + b.w - 10, ty);
            ctx.stroke();
          }
        } else if (b.id === 1) {
          // PCIe P2P diagonal differential trace ticks
          ctx.strokeStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.09 : 0.065})`;
          ctx.lineWidth = 0.85;
          for (let k = 0; k < 5; k++) {
            const tx = b.x + b.w * 0.62 + k * 9;
            ctx.beginPath();
            ctx.moveTo(tx, b.y + b.h - 14);
            ctx.lineTo(tx + 8, b.y + b.h - 26);
            ctx.stroke();
          }
        } else if (b.id === 2) {
          // DDR DIMM vertical pin-bus ticks
          ctx.fillStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.11 : 0.075})`;
          for (let tx = b.x + b.w * 0.58; tx < b.x + b.w - 14; tx += 5.5) {
            ctx.fillRect(tx, b.y + b.h - 24, 2.2, 8);
          }
        } else if (b.id === 3) {
          // NVMe recessed NAND flash block micro-matrix
          ctx.fillStyle = `rgba(${pal.baseRgb}, ${st.isDark ? 0.11 : 0.085})`;
          for (let row = 0; row < 2; row++) {
            for (let col = 0; col < 6; col++) {
              ctx.fillRect(b.x + b.w - 64 + col * 8.5, b.y + b.h - 28 + row * 6, 6, 3.8);
            }
          }
        }
        ctx.restore();

        // Top Photonic Intake Lens (recessed bezel + glowing collector bar + downward light curtain)
        const effHit = Math.max(0.08, Math.min(1, st.hasLiveHit ? b.hit : b.frac));
        const bezelW = Math.max(36, b.w - 30);
        const lensW = Math.max(24, bezelW * effHit);

        // Recessed lens housing slot
        roundRectPath(ctx, b.cx - bezelW / 2, b.y, bezelW, 3.4, 1.7);
        ctx.fillStyle = st.isDark ? "rgba(0, 0, 0, 0.45)" : "rgba(148, 175, 212, 0.24)";
        ctx.fill();

        // Downward refracted light cone from intake lens
        const lightCone = ctx.createLinearGradient(0, b.y, 0, b.y + 22);
        lightCone.addColorStop(0, `rgba(${pal.pulseRgb}, ${st.isDark ? 0.22 : 0.13})`);
        lightCone.addColorStop(1, `rgba(${pal.pulseRgb}, 0)`);
        ctx.fillStyle = lightCone;
        ctx.fillRect(b.cx - lensW / 2 - 4, b.y, lensW + 8, 22);

        // Glowing crystalline intake lens core
        roundRectPath(ctx, b.cx - lensW / 2, b.y + 0.3, lensW, 2.8, 1.4);
        ctx.fillStyle = pal.solid;
        ctx.fill();
        // Specular center white hotspot on intake lens
        const hotW = Math.max(8, lensW * 0.32);
        roundRectPath(ctx, b.cx - hotW / 2, b.y + 0.6, hotW, 1.3, 0.7);
        ctx.fillStyle = "rgba(255, 255, 255, 0.65)";
        ctx.fill();

        ctx.restore(); // end bay clip

        // Machined outer bay hairline border + inner top specular catchlight
        roundRectPath(ctx, b.x, b.y, b.w, b.h, 11);
        ctx.strokeStyle =
          hasPromo || isFocused
            ? pal.solid
            : st.cacheWarning && b.id === 3
            ? "rgba(245, 158, 11, 0.60)"
            : st.isDark
            ? "rgba(186, 210, 240, 0.20)"
            : "rgba(148, 175, 212, 0.38)";
        ctx.lineWidth = hasPromo || isFocused ? 1.4 : 0.95;
        ctx.stroke();

        // Precision 24-Segment Crystal LED Residency Gauge along bottom edge
        const pad = 12;
        const trackW = Math.max(24, b.w - pad * 2);
        const segCount = trackW >= 240 ? 28 : 18;
        const segGap = 2.0;
        const segW = (trackW - segGap * (segCount - 1)) / segCount;
        const segY = b.y + b.h - 9.5;
        const segH = 3.8;
        const filledSegs = b.frac > 0.002 ? Math.max(1, Math.round(b.frac * segCount)) : 0;

        for (let s = 0; s < segCount; s++) {
          const sxSeg = b.x + pad + s * (segW + segGap);
          const isLit = s < filledSegs;
          const isTip = isLit && s === filledSegs - 1;
          roundRectPath(ctx, sxSeg, segY, segW, segH, 1.2);
          if (isLit) {
            ctx.fillStyle =
              b.id === 3
                ? isTip
                  ? pal.solid
                  : `rgba(${pal.baseRgb}, ${st.isDark ? 0.78 : 0.68})`
                : isTip
                ? `rgba(${pal.pulseRgb}, 1)`
                : `rgba(${pal.rgb}, ${st.isDark ? 0.86 : 0.82})`;
          } else {
            ctx.fillStyle = st.isDark ? "rgba(255, 255, 255, 0.075)" : "rgba(148, 175, 212, 0.22)";
          }
          ctx.fill();
        }

        // Zero-overlap 2-row precision telemetry typography
        const row1Y = b.y + 22;
        const row2Y = b.y + 44;
        const leftX = b.x + pad;
        const rightX = b.x + b.w - pad;

        ctx.textBaseline = "middle";

        // Row 1 Right metric (with subtle optical pill badge)
        const r1RightTxt = st.hasLiveHit
          ? st.zh
            ? `命中 ${Math.round(b.hit * 100)}%`
            : `Hit ${Math.round(b.hit * 100)}%`
          : st.zh
          ? `驻留 ${Math.round(b.frac * 100)}%`
          : `${Math.round(b.frac * 100)}%`;
        ctx.font = '700 11.5px "SF Mono", ui-monospace, monospace';
        const r1TxtW = ctx.measureText(r1RightTxt).width;
        const pillW = r1TxtW + 12;
        const pillH = 19;
        roundRectPath(ctx, rightX - pillW, row1Y - pillH / 2, pillW, pillH, 6);
        ctx.fillStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.14 : 0.09})`;
        ctx.fill();
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.28 : 0.22})`;
        ctx.lineWidth = 0.8;
        ctx.stroke();

        ctx.textAlign = "right";
        ctx.fillStyle = pal.text;
        ctx.fillText(r1RightTxt, rightX - 6, row1Y + 0.5);

        // Row 1 Left: glowing jewel indicator + bold title + optional hardware badge
        ctx.beginPath();
        ctx.arc(leftX + 4, row1Y, 6.4, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.18)`;
        ctx.fill();
        ctx.beginPath();
        ctx.arc(leftX + 4, row1Y, 3.4, 0, Math.PI * 2);
        ctx.fillStyle = pal.solid;
        ctx.fill();
        ctx.beginPath();
        ctx.arc(leftX + 3.2, row1Y - 0.8, 1.1, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(255, 255, 255, 0.78)";
        ctx.fill();

        const titleTxt = st.zh ? info.zh : info.en;
        ctx.textAlign = "left";
        ctx.font = '700 12.5px -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif';
        ctx.fillStyle = st.isDark ? "#F8FAFC" : "#0F172A";
        ctx.fillText(titleTxt, leftX + 14, row1Y);
        const titleW = ctx.measureText(titleTxt).width;

        const hwTag = st.tierHwTags[b.id];
        if (hwTag) {
          ctx.font = '550 10px "SF Mono", ui-monospace, monospace';
          const hwW = ctx.measureText(hwTag).width;
          const availForHw = rightX - pillW - 10 - (leftX + 14 + titleW + 7);
          if (availForHw >= hwW) {
            ctx.fillStyle = st.isDark ? "rgba(148, 163, 184, 0.76)" : "#64748B";
            ctx.fillText(hwTag, leftX + 14 + titleW + 7, row1Y + 0.5);
          }
        }

        // Row 2 Left & Right
        ctx.font = '600 10.5px "SF Mono", ui-monospace, monospace';
        const r2LeftTxt = st.hasLiveHit
          ? st.zh
            ? `驻留 ${Math.round(b.frac * 100)}%`
            : `Res ${Math.round(b.frac * 100)}%`
          : info.hw;
        const r2LeftW = ctx.measureText(r2LeftTxt).width;

        let r2RightTxt = st.zh
          ? `${b.expCount.toLocaleString()} 专家`
          : `${b.expCount.toLocaleString()} exp`;
        if (b.id === 3 && st.spillText) {
          const fullSsd = st.zh
            ? `${b.expCount.toLocaleString()} 专家 · 溢出 ${st.spillText}`
            : `${b.expCount.toLocaleString()} exp · Spill ${st.spillText}`;
          const compactSsd = st.zh ? `溢出 ${st.spillText}` : `Spill ${st.spillText}`;
          r2RightTxt = ctx.measureText(fullSsd).width + r2LeftW + 14 <= trackW ? fullSsd : compactSsd;
        } else if (ctx.measureText(r2RightTxt).width + r2LeftW + 12 > trackW) {
          r2RightTxt = `${b.expCount.toLocaleString()}`;
        }

        ctx.textAlign = "left";
        ctx.fillStyle = st.isDark ? "rgba(186, 210, 240, 0.78)" : "#475569";
        ctx.fillText(r2LeftTxt, leftX, row2Y);

        ctx.textAlign = "right";
        ctx.fillStyle = st.isDark ? "rgba(148, 163, 184, 0.86)" : "#64748B";
        ctx.fillText(r2RightTxt, rightX, row2Y);

        ctx.restore();
      }

      // 7. Horizontal-Curved Bay-to-Bay Promotion Arcs (real snapshot diff)
      promosRef.current = promosRef.current.filter((pr) => pr.age < pr.dur);
      for (const pr of promosRef.current) {
        pr.age += dt;
        const src = bayMap.get(pr.from);
        const dst = bayMap.get(pr.to);
        if (!src || !dst) continue;
        const pg = Math.min(1, pr.age / pr.dur);
        const fade = pg < 0.14 ? pg / 0.14 : pg > 0.78 ? (1 - pg) / 0.22 : 1;
        const sx = src.cx;
        const syArc = bayY - 1;
        const dx = dst.cx;
        const dyArc = bayY - 1;
        const cx = (sx + dx) / 2;
        const cyM = bayY - 56;

        ctx.save();
        const ag = ctx.createLinearGradient(sx, syArc, dx, dyArc);
        ag.addColorStop(0, `rgba(${st.palettes[pr.from].pulseRgb}, ${fade * 0.92})`);
        ag.addColorStop(1, `rgba(${st.palettes[pr.to].pulseRgb}, ${fade * 0.98})`);
        ctx.strokeStyle = ag;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.moveTo(sx, syArc);
        ctx.quadraticCurveTo(cx, cyM, dx, dyArc);
        ctx.stroke();

        const u = 1 - pg;
        const ox = u * u * sx + 2 * u * pg * cx + pg * pg * dx;
        const oy = u * u * syArc + 2 * u * pg * cyM + pg * pg * dyArc;
        ctx.beginPath();
        ctx.arc(ox, oy, 5.0, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${st.palettes[pr.to].pulseRgb}, ${fade * 0.36})`;
        ctx.fill();
        ctx.beginPath();
        ctx.arc(ox, oy, 2.1, 0, Math.PI * 2);
        ctx.fillStyle = "#FFFFFF";
        ctx.fill();

        const lbl = st.zh
          ? `↑ +${pr.count} 升格${TIER_INFO[pr.to].zh}`
          : `↑ +${pr.count} → ${TIER_INFO[pr.to].code}`;
        ctx.font = '700 9.5px "SF Mono", ui-monospace, monospace';
        const lw = ctx.measureText(lbl).width + 12;
        roundRectPath(ctx, cx - lw / 2, cyM + 2, lw, 17, 8.5);
        ctx.fillStyle = st.isDark ? "rgba(10, 36, 30, 0.96)" : "rgba(236, 253, 245, 0.98)";
        ctx.fill();
        ctx.strokeStyle = `rgba(${st.palettes[pr.to].pulseRgb}, ${fade * 0.74})`;
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = st.palettes[pr.to].text;
        ctx.fillText(lbl, cx, cyM + 10.8);
        ctx.restore();
      }

      rafId = requestAnimationFrame(draw);
    };

    rafId = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(rafId);
  }, [view]);

  // Flow mouse interaction
  const handleFlowMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const g = flowGeometryRef.current;

    if (
      gratingBins.length > 0 &&
      my >= g.gratingY - 4 &&
      my <= g.gratingY + g.gratingH + 6 &&
      mx >= g.gratingX &&
      mx <= g.gratingX + g.gratingW
    ) {
      const f = (mx - g.gratingX) / Math.max(1, g.gratingW);
      const bi = Math.max(0, Math.min(gratingBins.length - 1, Math.floor(f * gratingBins.length)));
      if (bi !== hoverBinIdx) setHoverBinIdx(bi);
      if (hoverBayTier !== null) setHoverBayTier(null);
      return;
    }

    let hitBay: number | null = null;
    for (const b of g.bays) {
      if (mx >= b.x && mx <= b.x + b.w && my >= b.y && my <= b.y + b.h) {
        hitBay = b.id;
        break;
      }
    }
    if (hoverBinIdx !== null) setHoverBinIdx(null);
    if (hitBay !== hoverBayTier) setHoverBayTier(hitBay);
  };

  const handleFlowClick = () => {
    if (hoverBayTier !== null) {
      setSelectedTier((prev) => (prev === hoverBayTier ? null : hoverBayTier));
      return;
    }
    if (hoverBinIdx !== null && gratingBins[hoverBinIdx]) {
      const dom = gratingBins[hoverBinIdx].dominant;
      setSelectedTier((prev) => (prev === dom ? null : dom));
      return;
    }
    if (selectedTier !== null) {
      setSelectedTier(null);
    }
  };

  // ============================================================================
  // Hex Lattice 3.0 — 3D Chamfered Silicon Wafer Die + Live Diagonal Photonic Scan
  // Proud 3D faceted VRAM/RAM micro-chips vs Recessed Matte Smoked-Quartz SSD Wells
  // ============================================================================
  const hexSortPerm = useMemo(() => {
    const indices = Array.from({ length: n }, (_, i) => i);
    indices.sort((a, b) => {
      const ta = tier[a] ?? 3;
      const tb = tier[b] ?? 3;
      if (ta !== tb) return ta - tb;
      return a - b;
    });
    const inv = new Int32Array(n);
    for (let slot = 0; slot < n; slot++) {
      inv[indices[slot]] = slot;
    }
    return { indices, inv };
  }, [tier, n]);

  const hexMorphRef = useRef({
    progress: sortMode === "grouped" ? 1 : 0,
    target: sortMode === "grouped" ? 1 : 0,
  });
  useEffect(() => {
    hexMorphRef.current.target = sortMode === "grouped" ? 1 : 0;
  }, [sortMode]);

  const hexMetaRef = useRef<{
    cols: number;
    rows: number;
    r: number;
    hexW: number;
    rowStep: number;
    originX: number;
    originY: number;
  }>({ cols: 42, rows: 14, r: 12, hexW: 20.8, rowStep: 18, originX: 38, originY: 32 });

  const hexStateRef = useRef({
    tier,
    routed,
    n,
    isDark,
    palettes,
    selectedTier,
    hoverHexIdx,
    hexSortPerm,
    isActive,
    isPrefill,
  });
  hexStateRef.current = {
    tier,
    routed,
    n,
    isDark,
    palettes,
    selectedTier,
    hoverHexIdx,
    hexSortPerm,
    isActive,
    isPrefill,
  };

  useEffect(() => {
    if (view !== "wafer") return;
    let rafId = 0;
    let lastTs = performance.now();

    const drawHex = (ts: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (ts - lastTs) * 0.001));
      lastTs = ts;
      const now = ts * 0.001;

      const wrap = hexWrapRef.current;
      const cv = hexCanvasRef.current;
      if (!wrap || !cv) {
        rafId = requestAnimationFrame(drawHex);
        return;
      }

      const cssW = Math.floor(wrap.clientWidth);
      const st = hexStateRef.current;
      if (cssW <= 40 || st.n === 0) {
        rafId = requestAnimationFrame(drawHex);
        return;
      }

      // Advance 480ms morph smoothly
      const morph = hexMorphRef.current;
      if (Math.abs(morph.progress - morph.target) > 0.001) {
        const dir = morph.target > morph.progress ? 1 : -1;
        morph.progress = Math.max(0, Math.min(1, morph.progress + (dir * dt) / 0.48));
      } else {
        morph.progress = morph.target;
      }
      const p = morph.progress;
      const ease = p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;

      const padL = 38;
      const padR = 16;
      const padT = 26;
      const padB = 16;
      const cols = chooseHexCols(st.n, cssW);
      const rows = Math.ceil(st.n / cols);
      const availW = Math.max(120, cssW - padL - padR);
      const hexW = availW / (cols + 0.55);
      const r = Math.min(14.2, Math.max(4.6, hexW / Math.sqrt(3)));
      const drawR = Math.max(3.6, r * 0.89);
      const actualHexW = r * Math.sqrt(3);
      const rowStep = r * 1.5;
      const gridTotalW = (cols + 0.5) * actualHexW;
      const originX = padL + Math.max(0, (availW - gridTotalW) / 2) + actualHexW / 2;
      const originY = padT + r;
      const H = Math.max(176, Math.ceil(originY + (rows - 1) * rowStep + r + padB));

      hexMetaRef.current = { cols, rows, r, hexW: actualHexW, rowStep, originX, originY };

      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      const targetW = Math.round(cssW * dpr);
      const targetH = Math.round(H * dpr);
      if (cv.width !== targetW || cv.height !== targetH) {
        cv.width = targetW;
        cv.height = targetH;
        cv.style.width = `${cssW}px`;
        cv.style.height = `${H}px`;
      }

      const ctx = cv.getContext("2d");
      if (!ctx) {
        rafId = requestAnimationFrame(drawHex);
        return;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, H);

      // 1. Machined Silicon Wafer Carrier Substrate (gives 3D chips deep optical contrast!)
      ctx.save();
      roundRectPath(ctx, 1, 1, cssW - 2, H - 2, 13);
      ctx.clip();

      const trayGrad = ctx.createLinearGradient(0, 0, cssW, H);
      if (st.isDark) {
        trayGrad.addColorStop(0, "#0A101B");
        trayGrad.addColorStop(0.5, "#0F1727");
        trayGrad.addColorStop(1, "#090E18");
      } else {
        trayGrad.addColorStop(0, "#E9EFF8");
        trayGrad.addColorStop(0.5, "#F2F6FC");
        trayGrad.addColorStop(1, "#E5ECF6");
      }
      ctx.fillStyle = trayGrad;
      ctx.fillRect(0, 0, cssW, H);

      // Subtle inner carrier bevel shadow along top/left
      const inSh = ctx.createLinearGradient(0, 0, 0, 14);
      inSh.addColorStop(0, st.isDark ? "rgba(0, 0, 0, 0.36)" : "rgba(15, 23, 42, 0.06)");
      inSh.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = inSh;
      ctx.fillRect(0, 0, cssW, 14);

      // Faint etched wafer carrier perimeter bus rail
      roundRectPath(ctx, 9, 9, cssW - 18, H - 18, 9);
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.065)" : "rgba(100, 116, 139, 0.11)";
      ctx.lineWidth = 0.75;
      ctx.stroke();

      // Subtle live diagonal photonic inspection wave coordinates
      const diagSpan = cssW + H * 0.65 + 220;
      const scanPos = st.isActive ? ((now * 0.27) % 1) * diagSpan - 110 : -9999;
      const scanBand = 86;

      // Soft ambient diagonal optical sheen behind active hexes
      if (st.isActive) {
        ctx.save();
        ctx.translate(scanPos, 0);
        ctx.transform(1, 0, -0.65, 1, 0, 0);
        const beamGrad = ctx.createLinearGradient(-scanBand, 0, scanBand, 0);
        const beamRgb = st.isPrefill ? "56, 189, 248" : st.isDark ? "45, 212, 191" : "13, 148, 136";
        beamGrad.addColorStop(0, `rgba(${beamRgb}, 0)`);
        beamGrad.addColorStop(0.5, `rgba(${beamRgb}, ${st.isDark ? 0.095 : 0.065})`);
        beamGrad.addColorStop(1, `rgba(${beamRgb}, 0)`);
        ctx.fillStyle = beamGrad;
        ctx.fillRect(-scanBand, 0, scanBand * 2, H);
        ctx.restore();
      }
      ctx.restore(); // end substrate clip

      // Outer machined bezel
      roundRectPath(ctx, 1, 1, cssW - 2, H - 2, 13);
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.16)" : "rgba(148, 175, 212, 0.36)";
      ctx.lineWidth = 1;
      ctx.stroke();

      // Precision silicon wafer corner mounting fiducials (L-brackets + micro alignment circles)
      ctx.save();
      ctx.strokeStyle = st.isDark ? "rgba(45, 212, 191, 0.42)" : "rgba(13, 148, 136, 0.40)";
      ctx.lineWidth = 1.25;
      const cl = 10;
      const m = 6;
      ctx.beginPath();
      ctx.moveTo(m, m + cl);
      ctx.lineTo(m, m);
      ctx.lineTo(m + cl, m);
      ctx.moveTo(cssW - m - cl, m);
      ctx.lineTo(cssW - m, m);
      ctx.lineTo(cssW - m, m + cl);
      ctx.moveTo(m, H - m - cl);
      ctx.lineTo(m, H - m);
      ctx.lineTo(m + cl, H - m);
      ctx.moveTo(cssW - m - cl, H - m);
      ctx.lineTo(cssW - m, H - m);
      ctx.lineTo(cssW - m, H - m - cl);
      ctx.stroke();
      ctx.restore();

      const slotXY = (slot: number) => {
        const row = Math.floor(slot / cols);
        const col = slot % cols;
        const x = originX + col * actualHexW + (row % 2 === 1 ? actualHexW * 0.5 : 0);
        const y = originY + row * rowStep;
        return { x, y, row, col };
      };

      // Pre-compute hovered cell row/col for interactive crosshair axes
      let hoverRow = -1;
      let hoverCol = -1;
      let hoveredCoords: { x: number; y: number; tier: number } | null = null;
      if (st.hoverHexIdx !== null && st.hoverHexIdx < st.n) {
        const slot = ease > 0.5 ? st.hexSortPerm.inv[st.hoverHexIdx] : st.hoverHexIdx;
        hoverRow = Math.floor(slot / cols);
        hoverCol = slot % cols;
      }

      // Coordinate axis labels (C01..Cxx and R01..Rxx) — highlight active hover row/col!
      ctx.save();
      ctx.font = '600 9px "SF Mono", ui-monospace, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const colStep = cols > 24 ? 6 : 4;
      for (let c = 0; c < cols; c += colStep) {
        const cx = originX + c * actualHexW;
        ctx.fillStyle =
          c === hoverCol
            ? st.palettes[0].text
            : st.isDark
            ? "rgba(148, 163, 184, 0.62)"
            : "rgba(100, 116, 139, 0.74)";
        ctx.fillText(`C${String(c + 1).padStart(2, "0")}`, cx, 14);
      }
      ctx.textAlign = "right";
      const rowStepLbl = rows > 12 ? 4 : 2;
      for (let rrIdx = 0; rrIdx < rows; rrIdx += rowStepLbl) {
        const cy = originY + rrIdx * rowStep;
        ctx.fillStyle =
          rrIdx === hoverRow
            ? st.palettes[0].text
            : st.isDark
            ? "rgba(148, 163, 184, 0.62)"
            : "rgba(100, 116, 139, 0.74)";
        ctx.fillText(`R${String(rrIdx + 1).padStart(2, "0")}`, padL - 10, cy);
      }
      ctx.restore();

      // 2. Render 3D Chamfered Silicon Dies (ZERO bullseye dots, ZERO gradient allocations per cell!)
      const capR = drawR * 0.66;
      const wellR = drawR * 0.93;

      for (let i = 0; i < st.n; i++) {
        const tv = st.tier[i] >= 0 && st.tier[i] <= 3 ? st.tier[i] : 3;
        const pal = st.palettes[tv];
        const pPhys = slotXY(i);
        const pGrp = slotXY(st.hexSortPerm.inv[i]);
        const cx = pPhys.x + (pGrp.x - pPhys.x) * ease;
        const cy = pPhys.y + (pGrp.y - pPhys.y) * ease;

        const dim = st.selectedTier !== null && st.selectedTier !== tv;
        const isHot = Boolean(st.routed[i]);
        const isHov = st.hoverHexIdx === i;
        if (isHov) hoveredCoords = { x: cx, y: cy, tier: tv };

        // Diagonal photonic inspection glint calculation (O(1) scalar distance)
        let glint = 0;
        if (st.isActive && !dim) {
          const dist = Math.abs(cx + cy * 0.65 - scanPos);
          if (dist < scanBand) {
            const norm = 1 - dist / scanBand;
            glint = norm * norm;
          }
        }

        ctx.save();
        if (dim) ctx.globalAlpha = 0.14;

        if (tv === 3) {
          // ---- RECESSED MATTE SMOKED-QUARTZ WELL (SSD) ----
          tracePointyHex(ctx, cx, cy, wellR);
          ctx.fillStyle = pal.hexBody;
          ctx.fill();

          // Inner recessed well floor (subtle depth step)
          if (wellR >= 5.2) {
            tracePointyHex(ctx, cx + 0.4, cy + 0.5, wellR * 0.72);
            ctx.fillStyle = pal.hexTopCap;
            ctx.fill();
          }

          // Top-left recessed interior shadow rim (makes well sink INTO the substrate!)
          ctx.beginPath();
          ctx.moveTo(cx + wellR * HEX_UNIT_COS[4], cy + wellR * HEX_UNIT_SIN[4]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[5], cy + wellR * HEX_UNIT_SIN[5]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[0], cy + wellR * HEX_UNIT_SIN[0]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[1], cy + wellR * HEX_UNIT_SIN[1]);
          ctx.strokeStyle = pal.hexDarkBevel;
          ctx.lineWidth = 1.05;
          ctx.stroke();

          // Bottom-right subtle catchlight rim
          ctx.beginPath();
          ctx.moveTo(cx + wellR * HEX_UNIT_COS[1], cy + wellR * HEX_UNIT_SIN[1]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[2], cy + wellR * HEX_UNIT_SIN[2]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[3], cy + wellR * HEX_UNIT_SIN[3]);
          ctx.lineTo(cx + wellR * HEX_UNIT_COS[4], cy + wellR * HEX_UNIT_SIN[4]);
          ctx.strokeStyle = pal.hexLightBevel;
          ctx.lineWidth = 0.75;
          ctx.stroke();

          // Hot routed SSD expert: sharp Electric Amethyst energized outer rim + scan glint
          if (isHot) {
            tracePointyHex(ctx, cx, cy, wellR + 0.2);
            ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${0.88 + glint * 0.12})`;
            ctx.lineWidth = 1.45;
            ctx.stroke();
            if (glint > 0.12) {
              ctx.fillStyle = `rgba(${pal.pulseRgb}, ${(glint * 0.26).toFixed(3)})`;
              ctx.fill();
            }
          }
        } else {
          // ---- PROUD 3D CHAMFERED SILICON CRYSTAL CHIP (VRAM / PEER / RAM) ----
          // 1) Physical elevation cast shadow beneath chip (rises proud above wafer!)
          tracePointyHex(ctx, cx + 0.85, cy + 1.55, drawR);
          ctx.fillStyle = st.isDark ? "rgba(0, 0, 0, 0.48)" : "rgba(15, 23, 42, 0.16)";
          ctx.fill();

          // 2) Outer chamfered crystal body
          tracePointyHex(ctx, cx, cy, drawR);
          ctx.fillStyle = pal.hexBody;
          ctx.fill();

          // 3) Upper-left sunlit chamfer facet (vertices 4 -> 5 -> 0 -> 1 -> center)
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[4], cy + drawR * HEX_UNIT_SIN[4]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[5], cy + drawR * HEX_UNIT_SIN[5]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[0], cy + drawR * HEX_UNIT_SIN[0]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[1], cy + drawR * HEX_UNIT_SIN[1]);
          ctx.closePath();
          ctx.fillStyle = pal.hexLightBevel;
          ctx.fill();

          // 4) Lower-right deep machined shadow bevel (vertices 1 -> 2 -> 3 -> 4 -> center)
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[1], cy + drawR * HEX_UNIT_SIN[1]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[2], cy + drawR * HEX_UNIT_SIN[2]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[3], cy + drawR * HEX_UNIT_SIN[3]);
          ctx.lineTo(cx + drawR * HEX_UNIT_COS[4], cy + drawR * HEX_UNIT_SIN[4]);
          ctx.closePath();
          ctx.fillStyle = pal.hexDarkBevel;
          ctx.fill();

          // 5) Flat polished micro-die top plateau (clean silicon cap — ZERO trypophobic dots!)
          if (drawR >= 5.2) {
            tracePointyHex(ctx, cx, cy - 0.25, capR);
            ctx.fillStyle = pal.hexTopCap;
            ctx.fill();
            // Subtle specular glaze across top cap during live photonic inspection sweep!
            if (glint > 0.05 || isHot) {
              const boost = Math.min(0.68, glint * 0.44 + (isHot ? 0.16 : 0));
              ctx.fillStyle = `rgba(255, 255, 255, ${boost.toFixed(3)})`;
              ctx.fill();
            }
          }

          // 6) Razor-sharp specular highlight ridge on top-left crown edges
          ctx.beginPath();
          ctx.moveTo(cx + drawR * 0.96 * HEX_UNIT_COS[5], cy + drawR * 0.96 * HEX_UNIT_SIN[5]);
          ctx.lineTo(cx + drawR * 0.96 * HEX_UNIT_COS[0], cy + drawR * 0.96 * HEX_UNIT_SIN[0]);
          ctx.lineTo(cx + drawR * 0.96 * HEX_UNIT_COS[1], cy + drawR * 0.96 * HEX_UNIT_SIN[1]);
          ctx.strokeStyle = `rgba(255, 255, 255, ${(0.44 + glint * 0.48).toFixed(3)})`;
          ctx.lineWidth = isHot ? 1.15 : 0.85;
          ctx.stroke();

          // 7) Outer micro-chip die border
          tracePointyHex(ctx, cx, cy, drawR);
          ctx.strokeStyle = isHot ? `rgba(${pal.pulseRgb}, 0.96)` : pal.hexStroke;
          ctx.lineWidth = isHot ? 1.3 : 0.7;
          ctx.stroke();
        }
        ctx.restore();
      }

      // 3. Real snapshot-diff hex promotion/eviction rings
      hexFlashesRef.current = hexFlashesRef.current.filter((fl) => fl.age < fl.dur);
      for (const fl of hexFlashesRef.current) {
        fl.age += dt;
        if (fl.idx >= st.n) continue;
        const prog = Math.min(1, fl.age / fl.dur);
        const pPhys = slotXY(fl.idx);
        const pGrp = slotXY(st.hexSortPerm.inv[fl.idx]);
        const cx = pPhys.x + (pGrp.x - pPhys.x) * ease;
        const cy = pPhys.y + (pGrp.y - pPhys.y) * ease;
        const pal = st.palettes[fl.tier];
        ctx.save();
        tracePointyHex(ctx, cx, cy, drawR * (1 + prog * 0.72));
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${(1 - prog) * 0.92})`;
        ctx.lineWidth = 1.65;
        ctx.stroke();
        ctx.restore();
      }

      // 4. Hovered Hex Optical Crosshair Guides + Elevated Focus Reticle
      if (hoveredCoords) {
        const pal = st.palettes[hoveredCoords.tier];
        ctx.save();
        // Gossamer crosshair lines to axis margins
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.34 : 0.28})`;
        ctx.lineWidth = 0.8;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(padL - 4, hoveredCoords.y);
        ctx.lineTo(hoveredCoords.x - drawR - 3, hoveredCoords.y);
        ctx.moveTo(hoveredCoords.x, 20);
        ctx.lineTo(hoveredCoords.x, hoveredCoords.y - drawR - 3);
        ctx.stroke();
        ctx.setLineDash([]);

        // Sharp dual-ring focus reticle around hovered hex
        tracePointyHex(ctx, hoveredCoords.x, hoveredCoords.y, drawR + 1.3);
        ctx.strokeStyle = st.isDark ? "#FFFFFF" : "#0F172A";
        ctx.lineWidth = 1.85;
        ctx.stroke();
        tracePointyHex(ctx, hoveredCoords.x, hoveredCoords.y, drawR + 3.0);
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, 0.65)`;
        ctx.lineWidth = 1.1;
        ctx.stroke();
        ctx.restore();
      }

      // Keep running smoothly during active inference (photonic scan), morphing, or promotion flashes; idle cleanly when standby!
      if (st.isActive || Math.abs(morph.progress - morph.target) > 0.001 || hexFlashesRef.current.length > 0) {
        rafId = requestAnimationFrame(drawHex);
      }
    };

    rafId = requestAnimationFrame(drawHex);
    return () => cancelAnimationFrame(rafId);
  }, [view, tier, routed, isDark, selectedTier, hoverHexIdx, sortMode, hexSortPerm, hexResizeTick, isActive, isPrefill]);

  // Reliable full-width redraw on window/card resize
  useEffect(() => {
    if (view !== "wafer") return;
    const el = hexWrapRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      setHexResizeTick((k) => k + 1);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [view]);

  const handleHexMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const m = hexMetaRef.current;
    const rowApprox = Math.round((my - m.originY) / Math.max(1, m.rowStep));
    let bestIdx: number | null = null;
    let bestDistSq = m.r * 1.15 * (m.r * 1.15);

    const rMin = Math.max(0, rowApprox - 1);
    const rMax = Math.min(m.rows - 1, rowApprox + 1);
    for (let row = rMin; row <= rMax; row++) {
      const rowOffset = row % 2 === 1 ? m.hexW * 0.5 : 0;
      const colApprox = Math.round((mx - m.originX - rowOffset) / Math.max(1, m.hexW));
      const cMin = Math.max(0, colApprox - 1);
      const cMax = Math.min(m.cols - 1, colApprox + 1);
      for (let col = cMin; col <= cMax; col++) {
        const slot = row * m.cols + col;
        if (slot < 0 || slot >= n) continue;
        const cx = m.originX + col * m.hexW + rowOffset;
        const cy = m.originY + row * m.rowStep;
        const dSq = (mx - cx) * (mx - cx) + (my - cy) * (my - cy);
        if (dSq < bestDistSq) {
          bestDistSq = dSq;
          bestIdx = sortMode === "grouped" ? hexSortPerm.indices[slot] : slot;
        }
      }
    }
    if (bestIdx !== hoverHexIdx) setHoverHexIdx(bestIdx);
  };

  // Top-right dynamic status / hover pill
  const renderRightReadout = () => {
    if (view === "wafer" && hoverHexIdx !== null && hoverHexIdx < n) {
      const tv = tier[hoverHexIdx] >= 0 && tier[hoverHexIdx] <= 3 ? tier[hoverHexIdx] : 3;
      const pal = palettes[tv];
      const info = TIER_INFO[tv];
      const slot = sortMode === "grouped" ? hexSortPerm.inv[hoverHexIdx] : hoverHexIdx;
      const cols = Math.max(1, hexMetaRef.current.cols);
      const rNo = Math.floor(slot / cols) + 1;
      const cNo = (slot % cols) + 1;
      const isHot = Boolean(routed[hoverHexIdx]);
      return (
        <span className="moe-inspect-pill mono">
          <span className="moe-inspect-dot" style={{ background: pal.solid }} />
          #{String(hoverHexIdx + 1).padStart(3, "0")} · R{String(rNo).padStart(2, "0")}C{String(cNo).padStart(2, "0")} ·{" "}
          {zh ? `${info.zh} (${info.code})` : info.code}
          {isHot && <span className="moe-hot-text"> · {zh ? "热路径" : "Hot"}</span>}
        </span>
      );
    }

    if (selectedTier !== null) {
      const info = TIER_INFO[selectedTier];
      const pal = palettes[selectedTier];
      return (
        <button
          type="button"
          className="moe-inspect-pill moe-inspect-clear"
          onClick={() => setSelectedTier(null)}
        >
          <span className="moe-inspect-dot" style={{ background: pal.solid }} />
          {zh ? `已聚焦：${info.zh}` : `Focus: ${info.en}`} · ×
        </button>
      );
    }

    if (isGenerating && hasLiveHit) {
      const vramPct = Math.round(hitRates[0] * 100);
      const lps = telemetry?.lookupsS ? ` · ${Math.round(telemetry.lookupsS)}/s` : "";
      return (
        <span
          className="moe-status-pill mono"
          style={
            cacheWarning
              ? { color: "var(--orange-text)", borderColor: "rgba(245, 158, 11, 0.36)" }
              : { color: palettes[0].text, borderColor: `rgba(${palettes[0].rgb}, 0.32)` }
          }
        >
          <span
            className="moe-inspect-dot"
            style={{ background: cacheWarning ? "#F59E0B" : palettes[0].solid }}
          />
          {cacheWarning
            ? zh
              ? `回源偏高 · 显存命中 ${vramPct}%`
              : `High Spill · VRAM ${vramPct}%`
            : zh
            ? `显存命中 ${vramPct}%${lps}`
            : `VRAM Hit ${vramPct}%${lps}`}
        </span>
      );
    }

    if (isPrefill) {
      const pSpeed = telemetry?.prefillTokS ? ` · ${Math.round(telemetry.prefillTokS).toLocaleString()} tok/s` : "";
      return (
        <span className="moe-status-pill mono" style={{ color: "#0284C7", borderColor: "rgba(14, 165, 233, 0.34)" }}>
          <span className="moe-inspect-dot" style={{ background: "#0EA5E9" }} />
          {zh ? `预填波阵面${pSpeed}` : `Prefill Wave${pSpeed}`}
        </span>
      );
    }

    return (
      <span className="moe-status-pill mono">
        <span className="moe-inspect-dot" style={{ background: palettes[0].solid }} />
        {zh
          ? `静息待命 · 共 ${totalExperts.toLocaleString()} 专家`
          : `Standby · ${totalExperts.toLocaleString()} experts`}
      </span>
    );
  };

  return (
    <div className="moe-die-shell">
      <div className="moe-die-top">
        <div className="moe-top-left">
          <div className="moe-view-seg" role="tablist" aria-label={zh ? "专家分布视图" : "Expert Map View"}>
            <button
              type="button"
              role="tab"
              aria-selected={view === "flow"}
              className={`moe-view-btn ${view === "flow" ? "active" : ""}`}
              onClick={() => switchView("flow")}
            >
              {zh ? "液态流光" : "Liquid Flow"}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "wafer"}
              className={`moe-view-btn ${view === "wafer" ? "active" : ""}`}
              onClick={() => switchView("wafer")}
            >
              {zh ? "专家晶格" : "Hex Lattice"}
            </button>
          </div>

          {view === "wafer" && (
            <button type="button" className="moe-sort-btn" onClick={toggleSort}>
              {sortMode === "physical"
                ? zh
                  ? "按层聚类"
                  : "Group by Tier"
                : zh
                ? "还原物理序"
                : "Physical Order"}
            </button>
          )}

          {ramStandby && (
            <span
              className="moe-hw-pill mono"
              title={zh ? "已检测到系统内存，当前权重直通显存/固态盘" : "System RAM detected; experts currently bypass RAM"}
            >
              {zh ? `${ramTotalLabel} 内存 · 待命` : `${ramTotalLabel} RAM · Standby`}
            </span>
          )}
          {ssdIdle && (
            <span className="moe-dormant-chip mono">
              {zh ? "NVMe 未溢出" : "SSD Idle"}
            </span>
          )}
        </div>

        <div className="moe-top-right">
          <div className="moe-die-readout">{renderRightReadout()}</div>
        </div>
      </div>

      {/* Hardware-detected tier filter pills (Hex Lattice view only) */}
      {view === "wafer" && (
        <div className="moe-die-controls">
          <div className="moe-prop-rail" aria-hidden="true">
            {activeTierIds.map((ti) => {
              const pct = Math.max(0, tierFracs[ti] * 100);
              if (pct <= 0) return null;
              return (
                <div
                  key={ti}
                  className="moe-prop-seg"
                  style={{
                    width: `${pct}%`,
                    background: palettes[ti].bar,
                    opacity: selectedTier !== null && selectedTier !== ti ? 0.18 : 1,
                  }}
                />
              );
            })}
          </div>
          <div
            className="moe-tier-grid"
            style={{ gridTemplateColumns: `repeat(${activeTierIds.length}, minmax(0, 1fr))` }}
          >
            {activeTierIds.map((ti) => {
              const info = TIER_INFO[ti];
              const pal = palettes[ti];
              const isSel = selectedTier === ti;
              const isEmpty = tierCounts[ti] === 0;
              return (
                <button
                  key={ti}
                  type="button"
                  className={`moe-tier-tile ${isSel ? "selected" : ""} ${isEmpty ? "empty" : ""}`}
                  onClick={() => !isEmpty && setSelectedTier(isSel ? null : ti)}
                >
                  <div className="moe-tier-head">
                    <span className="moe-tier-label">
                      <span
                        className="moe-tier-swatch"
                        style={{
                          background: pal.swatchFill,
                          boxShadow: `0 0 8px ${pal.swatchGlow}`,
                        }}
                      />
                      {zh ? info.zh : info.en}
                      <span className="moe-tier-code mono">{info.code}</span>
                    </span>
                    <span className="moe-tier-pct tabular" style={{ color: pal.text }}>
                      {Math.round(tierFracs[ti] * 100)}%
                    </span>
                  </div>
                  <div className="moe-tier-count tabular">
                    {expertCounts[ti].toLocaleString()}
                    <span className="moe-tier-unit">
                      {zh ? "专家" : "exp"}
                      {hasLiveHit
                        ? zh
                          ? ` · 命中 ${Math.round(hitRates[ti] * 100)}%`
                          : ` · Hit ${Math.round(hitRates[ti] * 100)}%`
                        : ""}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div className="moe-die-stage">
        {view === "flow" && (
          <div ref={flowWrapRef} className="moe-canvas-wrap">
            <canvas
              ref={flowCanvasRef}
              className="moe-die-canvas"
              style={{ cursor: hoverBayTier !== null || hoverBinIdx !== null ? "pointer" : "crosshair" }}
              onMouseMove={handleFlowMove}
              onMouseLeave={() => {
                setHoverBayTier(null);
                setHoverBinIdx(null);
              }}
              onClick={handleFlowClick}
            />
          </div>
        )}

        {view === "wafer" && (
          <div ref={hexWrapRef} className="moe-wafer-stage">
            <canvas
              ref={hexCanvasRef}
              className="moe-die-canvas"
              onMouseMove={handleHexMove}
              onMouseLeave={() => setHoverHexIdx(null)}
            />
          </div>
        )}
      </div>
    </div>
  );
});
