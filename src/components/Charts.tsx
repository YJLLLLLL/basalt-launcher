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
   MoE Expert Placement — Precision Photonic Die Instrument (v6.1 / v3.1)
   1) Liquid Flow 6.1: Zero-stutter persistent particle pool + lerped fibers + momentum inertia
   2) Hex Lattice 3.1: 3D proud silicon chips + focused amethyst elevation + zero overlapping rings
   ============================================================================ */

type MoeViewMode = "flow" | "wafer";
type HexSortMode = "physical" | "grouped";

interface TierPalette {
  solid: string;
  rgb: string;
  pulseRgb: string;
  baseRgb: string;
  gratingFill: string;
  // Translucent machined optical glass cell stops: quiet standby (normal) / routed crystal (hot) / focused
  glassTop: string;
  glassMid: string;
  glassBot: string;
  glassGlowRgb: string;
  glassRim: string;
  glassHotTop: string;
  glassHotMid: string;
  glassHotBot: string;
  glassHotRim: string;
  glassFocusTop: string;
  glassFocusMid: string;
  glassFocusBot: string;
  glassFocusRim: string;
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
    // 0: VRAM — Optical Emerald-Teal Glass
    {
      solid: "#0D9488",
      rgb: "13, 148, 136",
      pulseRgb: "16, 185, 129",
      baseRgb: "13, 148, 136",
      gratingFill: "rgba(13, 148, 136, 0.90)",
      glassTop: "rgba(45, 212, 191, 0.30)",
      glassMid: "rgba(13, 148, 136, 0.44)",
      glassBot: "rgba(15, 118, 110, 0.56)",
      glassGlowRgb: "110, 248, 224",
      glassRim: "rgba(13, 148, 136, 0.38)",
      glassHotTop: "rgba(45, 212, 191, 0.86)",
      glassHotMid: "rgba(16, 172, 152, 0.92)",
      glassHotBot: "rgba(13, 132, 122, 0.96)",
      glassHotRim: "rgba(10, 118, 108, 0.54)",
      glassFocusTop: "rgba(52, 224, 198, 0.88)",
      glassFocusMid: "rgba(16, 176, 156, 0.94)",
      glassFocusBot: "rgba(11, 124, 114, 0.98)",
      glassFocusRim: "rgba(8, 110, 100, 0.58)",
      swatchFill: "#0D9488",
      swatchGlow: "rgba(13, 148, 136, 0.36)",
      text: "#0F766E",
      bar: "linear-gradient(90deg, #0D9488, #10B981)",
    },
    // 1: Peer — Optical Ice Sapphire Glass
    {
      solid: "#2563EB",
      rgb: "37, 99, 235",
      pulseRgb: "59, 130, 246",
      baseRgb: "37, 99, 235",
      gratingFill: "rgba(37, 99, 235, 0.86)",
      glassTop: "rgba(96, 165, 250, 0.28)",
      glassMid: "rgba(59, 130, 246, 0.42)",
      glassBot: "rgba(37, 99, 235, 0.54)",
      glassGlowRgb: "165, 212, 255",
      glassRim: "rgba(37, 99, 235, 0.36)",
      glassHotTop: "rgba(96, 165, 250, 0.86)",
      glassHotMid: "rgba(59, 130, 246, 0.92)",
      glassHotBot: "rgba(29, 78, 216, 0.96)",
      glassHotRim: "rgba(29, 78, 216, 0.52)",
      glassFocusTop: "rgba(110, 175, 252, 0.88)",
      glassFocusMid: "rgba(59, 130, 246, 0.94)",
      glassFocusBot: "rgba(29, 78, 216, 0.98)",
      glassFocusRim: "rgba(24, 66, 173, 0.56)",
      swatchFill: "#2563EB",
      swatchGlow: "rgba(37, 99, 235, 0.34)",
      text: "#1D4ED8",
      bar: "linear-gradient(90deg, #1D4ED8, #3B82F6)",
    },
    // 2: RAM — Optical Champagne Amber Glass
    {
      solid: "#D97706",
      rgb: "217, 119, 6",
      pulseRgb: "245, 158, 11",
      baseRgb: "217, 119, 6",
      gratingFill: "rgba(217, 119, 6, 0.86)",
      glassTop: "rgba(251, 191, 36, 0.28)",
      glassMid: "rgba(245, 158, 11, 0.40)",
      glassBot: "rgba(217, 119, 6, 0.50)",
      glassGlowRgb: "254, 232, 154",
      glassRim: "rgba(180, 83, 9, 0.34)",
      glassHotTop: "rgba(252, 205, 72, 0.86)",
      glassHotMid: "rgba(245, 158, 11, 0.92)",
      glassHotBot: "rgba(217, 119, 6, 0.96)",
      glassHotRim: "rgba(180, 83, 9, 0.50)",
      glassFocusTop: "rgba(252, 210, 82, 0.90)",
      glassFocusMid: "rgba(245, 158, 11, 0.94)",
      glassFocusBot: "rgba(194, 96, 8, 0.98)",
      glassFocusRim: "rgba(158, 82, 6, 0.54)",
      swatchFill: "#D97706",
      swatchGlow: "rgba(217, 119, 6, 0.34)",
      text: "#B45309",
      bar: "linear-gradient(90deg, #B45309, #F59E0B)",
    },
    // 3: SSD — Clear Pale Frosted Amethyst Quartz (passive) -> Vivid Royal Amethyst Optical Glass (focused)
    {
      solid: "#7C3AED",
      rgb: "124, 58, 237",
      pulseRgb: "124, 58, 237",
      baseRgb: "116, 106, 156",
      gratingFill: "rgba(116, 106, 156, 0.46)",
      glassTop: "rgba(167, 139, 250, 0.11)",
      glassMid: "rgba(139, 92, 246, 0.15)",
      glassBot: "rgba(124, 58, 237, 0.19)",
      glassGlowRgb: "196, 181, 253",
      glassRim: "rgba(124, 58, 237, 0.22)",
      glassHotTop: "rgba(167, 139, 250, 0.22)",
      glassHotMid: "rgba(139, 92, 246, 0.28)",
      glassHotBot: "rgba(124, 58, 237, 0.34)",
      glassHotRim: "rgba(124, 58, 237, 0.34)",
      glassFocusTop: "rgba(167, 139, 250, 0.84)",
      glassFocusMid: "rgba(124, 58, 237, 0.92)",
      glassFocusBot: "rgba(91, 33, 182, 0.96)",
      glassFocusRim: "rgba(83, 39, 184, 0.54)",
      swatchFill: "#7C3AED",
      swatchGlow: "rgba(124, 58, 237, 0.32)",
      text: "#6D28D9",
      bar: "linear-gradient(90deg, rgba(116, 106, 156, 0.72), rgba(124, 58, 237, 0.84))",
    },
  ],
  dark: [
    // 0: VRAM — Deep Optical Laser-Teal Sapphire Glass
    {
      solid: "#2DD4BF",
      rgb: "45, 212, 191",
      pulseRgb: "52, 232, 170",
      baseRgb: "45, 212, 191",
      gratingFill: "rgba(45, 212, 191, 0.90)",
      glassTop: "rgba(45, 212, 191, 0.22)",
      glassMid: "rgba(20, 184, 166, 0.32)",
      glassBot: "rgba(13, 148, 136, 0.42)",
      glassGlowRgb: "115, 250, 228",
      glassRim: "rgba(94, 234, 212, 0.32)",
      glassHotTop: "rgba(52, 232, 170, 0.78)",
      glassHotMid: "rgba(20, 184, 166, 0.86)",
      glassHotBot: "rgba(11, 118, 110, 0.94)",
      glassHotRim: "rgba(110, 248, 224, 0.58)",
      glassFocusTop: "rgba(64, 238, 182, 0.84)",
      glassFocusMid: "rgba(20, 188, 170, 0.90)",
      glassFocusBot: "rgba(11, 122, 112, 0.96)",
      glassFocusRim: "rgba(110, 248, 224, 0.64)",
      swatchFill: "#2DD4BF",
      swatchGlow: "rgba(45, 212, 191, 0.44)",
      text: "#5EEAD4",
      bar: "linear-gradient(90deg, #14B8A6, #34E8AA)",
    },
    // 1: Peer — Deep Optical Sapphire Glass
    {
      solid: "#60A5FA",
      rgb: "96, 165, 250",
      pulseRgb: "96, 165, 250",
      baseRgb: "96, 165, 250",
      gratingFill: "rgba(96, 165, 250, 0.88)",
      glassTop: "rgba(96, 165, 250, 0.20)",
      glassMid: "rgba(59, 130, 246, 0.30)",
      glassBot: "rgba(37, 99, 235, 0.40)",
      glassGlowRgb: "180, 222, 255",
      glassRim: "rgba(147, 197, 253, 0.30)",
      glassHotTop: "rgba(125, 184, 255, 0.78)",
      glassHotMid: "rgba(59, 130, 246, 0.86)",
      glassHotBot: "rgba(29, 78, 216, 0.94)",
      glassHotRim: "rgba(180, 222, 255, 0.56)",
      glassFocusTop: "rgba(135, 192, 255, 0.84)",
      glassFocusMid: "rgba(59, 130, 246, 0.90)",
      glassFocusBot: "rgba(29, 78, 216, 0.96)",
      glassFocusRim: "rgba(180, 222, 255, 0.62)",
      swatchFill: "#60A5FA",
      swatchGlow: "rgba(96, 165, 250, 0.44)",
      text: "#93C5FD",
      bar: "linear-gradient(90deg, #3B82F6, #60A5FA)",
    },
    // 2: RAM — Deep Optical Champagne Amber Glass
    {
      solid: "#FBBF24",
      rgb: "251, 191, 36",
      pulseRgb: "251, 191, 36",
      baseRgb: "251, 191, 36",
      gratingFill: "rgba(251, 191, 36, 0.86)",
      glassTop: "rgba(251, 191, 36, 0.20)",
      glassMid: "rgba(245, 158, 11, 0.30)",
      glassBot: "rgba(180, 83, 9, 0.38)",
      glassGlowRgb: "254, 240, 170",
      glassRim: "rgba(253, 230, 138, 0.30)",
      glassHotTop: "rgba(252, 211, 77, 0.78)",
      glassHotMid: "rgba(245, 158, 11, 0.86)",
      glassHotBot: "rgba(180, 83, 9, 0.94)",
      glassHotRim: "rgba(254, 240, 170, 0.56)",
      glassFocusTop: "rgba(253, 218, 92, 0.84)",
      glassFocusMid: "rgba(245, 158, 11, 0.90)",
      glassFocusBot: "rgba(180, 83, 9, 0.96)",
      glassFocusRim: "rgba(254, 240, 170, 0.62)",
      swatchFill: "#FBBF24",
      swatchGlow: "rgba(251, 191, 36, 0.44)",
      text: "#FDE68A",
      bar: "linear-gradient(90deg, #D97706, #FBBF24)",
    },
    // 3: SSD — Dark Smoked Amethyst Quartz (passive) -> Luminous Royal Amethyst Optical Glass (focused)
    {
      solid: "#A78BFA",
      rgb: "167, 139, 250",
      pulseRgb: "167, 139, 250",
      baseRgb: "136, 126, 182",
      gratingFill: "rgba(136, 126, 182, 0.42)",
      glassTop: "rgba(167, 139, 250, 0.085)",
      glassMid: "rgba(139, 92, 246, 0.125)",
      glassBot: "rgba(109, 40, 217, 0.165)",
      glassGlowRgb: "196, 181, 253",
      glassRim: "rgba(167, 139, 250, 0.20)",
      glassHotTop: "rgba(167, 139, 250, 0.18)",
      glassHotMid: "rgba(139, 92, 246, 0.25)",
      glassHotBot: "rgba(109, 40, 217, 0.32)",
      glassHotRim: "rgba(196, 181, 253, 0.34)",
      glassFocusTop: "rgba(196, 181, 253, 0.78)",
      glassFocusMid: "rgba(139, 92, 246, 0.88)",
      glassFocusBot: "rgba(91, 33, 182, 0.95)",
      glassFocusRim: "rgba(216, 180, 254, 0.60)",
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

interface VisualStrand {
  tier: number;
  curBinPos: number;
  targetBinIdx: number;
  curAnchorFrac: number;
  targetAnchorFrac: number;
}

interface CascadeParticle {
  tier: number;
  binPos: number;
  targetBinIdx: number;
  anchorFrac: number;
  targetAnchorFrac: number;
  dir: "down" | "up";
  t: number;
  speed: number;
  tail: number;
  retire: boolean;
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

function fmtLookupsRate(lps?: number | null): string {
  if (!lps || !Number.isFinite(lps) || lps <= 0) return "";
  if (lps >= 10000) return `${(lps / 1000).toFixed(1)}k/s`;
  if (lps >= 1000) return `${Math.round(lps).toLocaleString()}/s`;
  return `${Math.round(lps)}/s`;
}

function chooseHexCols(n: number, availW: number): number {
  if (n <= 16) return Math.min(n, 8);
  const maxByWidth = Math.max(12, Math.floor((availW - 44) / 14));
  const base = Math.max(12, Math.min(48, maxByWidth, Math.round(Math.sqrt(n * 3.05))));
  const minC = Math.max(12, base - 6);
  const maxC = Math.min(48, maxByWidth, base + 6);
  let bestCols = base;
  let bestScore = Infinity;
  for (let c = maxC; c >= minC; c--) {
    const rows = Math.ceil(n / c);
    const wasteFrac = (rows * c - n) / Math.max(1, c);
    const score = wasteFrac + Math.abs(c - base) * 0.045;
    if (score < bestScore) {
      bestScore = score;
      bestCols = c;
    }
  }
  return bestCols;
}

function traceRoundedPointyHex(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  r: number,
  cornerFrac = 0.22
) {
  const frac = Math.min(0.42, Math.max(0.06, cornerFrac));
  ctx.beginPath();
  for (let k = 0; k < 6; k++) {
    const pIdx = (k + 5) % 6;
    const nIdx = (k + 1) % 6;
    const vx = cx + r * HEX_UNIT_COS[k];
    const vy = cy + r * HEX_UNIT_SIN[k];
    const ax = vx + (cx + r * HEX_UNIT_COS[pIdx] - vx) * frac;
    const ay = vy + (cy + r * HEX_UNIT_SIN[pIdx] - vy) * frac;
    const bx = vx + (cx + r * HEX_UNIT_COS[nIdx] - vx) * frac;
    const by = vy + (cy + r * HEX_UNIT_SIN[nIdx] - vy) * frac;
    if (k === 0) ctx.moveTo(ax, ay);
    else ctx.lineTo(ax, ay);
    ctx.quadraticCurveTo(vx, vy, bx, by);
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

  // Target S-curve strands linking REAL grating bins -> bottom bays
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

  const strandBinSet = useMemo(() => {
    const s = new Set<number>();
    for (const sd of cascadeStrands) s.add(sd.binIdx);
    return s;
  }, [cascadeStrands]);

  // Persistent animation buffers — NEVER wiped on SSE ticks!
  const visualStrandsRef = useRef<VisualStrand[]>([]);
  const particlesRef = useRef<CascadeParticle[]>([]);
  const particlesInitRef = useRef(false);
  const binImpactRef = useRef<Float32Array>(new Float32Array(72));
  const binImpactTierRef = useRef<Int8Array>(new Int8Array(72));
  const portRipplesRef = useRef<PortRipple[]>([]);
  const flowMomentumRef = useRef(0.25);
  const lastActiveMsRef = useRef(0);
  const strandCursorRef = useRef<[number, number, number, number]>([0, 0, 0, 0]);

  // Real snapshot-diff detection -> Promotion Arcs (Cascade) + Contained Per-Cell Shimmer (Hex Lattice)
  const prevTierRef = useRef<number[] | null>(null);
  const promosRef = useRef<PromoArc[]>([]);
  const cellFlashRef = useRef<Float32Array>(new Float32Array(0));
  const hexWakeRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (cellFlashRef.current.length !== n) {
      cellFlashRef.current = new Float32Array(n);
    }
    const prev = prevTierRef.current;
    if (prev && prev.length === n && n > 0) {
      const promoPairs = new Map<string, number>();
      const changed: number[] = [];
      for (let i = 0; i < n; i++) {
        const oldT = prev[i];
        const newT = tier[i];
        if (oldT !== newT && oldT >= 0 && oldT <= 3 && newT >= 0 && newT <= 3) {
          changed.push(i);
          if (oldT > newT) {
            const key = `${oldT}->${newT}`;
            promoPairs.set(key, (promoPairs.get(key) || 0) + 1);
          }
        }
      }
      // Subtle contained in-cell shimmer (capped cleanly so bulk 1,800+ migrations stay elegant, ZERO giant overlapping rings!)
      if (changed.length > 0) {
        const step = Math.max(1, Math.floor(changed.length / 24));
        const peak = changed.length > 40 ? 0.55 : 0.85;
        for (let k = 0; k < changed.length; k += step) {
          cellFlashRef.current[changed[k]] = peak;
        }
        hexWakeRef.current();
      }
      promoPairs.forEach((cnt, key) => {
        const [fStr, tStr] = key.split("->");
        const fromT = Number(fStr);
        const toT = Number(tStr);
        const expDelta = Math.max(1, Math.round(cnt * eachExpert));
        // Coalesce if an active arc for the same pair is still early in flight
        const existing = promosRef.current.find((pr) => pr.from === fromT && pr.to === toT && pr.age < 0.8);
        if (existing) {
          existing.count += expDelta;
          existing.age = Math.min(existing.age, 0.25);
        } else {
          promosRef.current.push({
            from: fromT,
            to: toT,
            count: expDelta,
            age: 0,
            dur: 2.3,
          });
        }
      });
      if (promosRef.current.length > 4) {
        promosRef.current = promosRef.current.slice(-4);
      }
    }
    prevTierRef.current = tier.slice();
  }, [tier, n, eachExpert]);

  // Flow hit-test geometry ref
  const flowGeometryRef = useRef<{
    cssW: number;
    H: number;
    gratingX: number;
    gratingY: number;
    gratingW: number;
    gratingH: number;
    bays: BayRect[];
  }>({ cssW: 0, H: 272, gratingX: 14, gratingY: 26, gratingW: 0, gratingH: 28, bays: [] });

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
  // Precision Photonic Chamber 6.1 — Persistent Zero-Stutter 60fps Liquid Flow
  // ============================================================================
  useEffect(() => {
    if (view !== "flow") return;
    let rafId = 0;
    let lastTs = performance.now();

    const baseSpeeds = [0.76, 0.56, 0.40, 0.32];

    const reconcileTopology = (st: typeof flowStateRef.current, dt: number) => {
      // 1. Smoothly reconcile visual strands in-place so background fibers NEVER jump on SSE ticks
      const prevVis = visualStrandsRef.current;
      const nextVis: VisualStrand[] = [];
      const perTierIdx = [0, 0, 0, 0];
      const prevByTier: VisualStrand[][] = [[], [], [], []];
      for (const vs of prevVis) {
        if (vs.tier >= 0 && vs.tier <= 3) prevByTier[vs.tier].push(vs);
      }
      const lerpAlpha = Math.min(1, dt * 5.2);

      for (const target of st.cascadeStrands) {
        const ti = target.tier;
        const idx = perTierIdx[ti]++;
        const old = prevByTier[ti][idx];
        if (old) {
          old.targetBinIdx = target.binIdx;
          old.targetAnchorFrac = target.anchorFrac;
          old.curBinPos += (target.binIdx - old.curBinPos) * lerpAlpha;
          old.curAnchorFrac += (target.anchorFrac - old.curAnchorFrac) * lerpAlpha;
          nextVis.push(old);
        } else {
          nextVis.push({
            tier: ti,
            curBinPos: target.binIdx,
            targetBinIdx: target.binIdx,
            curAnchorFrac: target.anchorFrac,
            targetAnchorFrac: target.anchorFrac,
          });
        }
      }
      visualStrandsRef.current = nextVis;

      // 2. Reconcile persistent particle pool WITHOUT EVER resetting live particles!
      const byTier: CascadeStrand[][] = [[], [], [], []];
      for (const sd of st.cascadeStrands) {
        if (sd.tier >= 0 && sd.tier <= 3) byTier[sd.tier].push(sd);
      }
      const activeSet = new Set(st.activeTierIds);
      const pool = particlesRef.current.filter((p) => activeSet.has(p.tier) && byTier[p.tier].length > 0);

      // First-time seed distributes phases evenly across [0, 1) so initial frame is already richly alive
      if (!particlesInitRef.current && st.cascadeStrands.length > 0) {
        particlesInitRef.current = true;
        const imp = binImpactRef.current;
        const impTier = binImpactTierRef.current;
        for (const ti of st.activeTierIds) {
          const strands = byTier[ti];
          if (!strands.length) continue;
          const weight = st.hasLiveHit ? st.hitRates[ti] : st.tierFracs[ti];
          const count = Math.max(3, Math.min(22, Math.round(weight * 26)));
          for (let k = 0; k < count; k++) {
            const sd = strands[k % strands.length];
            const initT = (k / count + ti * 0.17) % 1;
            const dir: "down" | "up" = k % 4 === 0 ? "down" : "up";
            pool.push({
              tier: ti,
              binPos: sd.binIdx,
              targetBinIdx: sd.binIdx,
              anchorFrac: sd.anchorFrac,
              targetAnchorFrac: sd.anchorFrac,
              dir,
              t: initT,
              speed: baseSpeeds[ti] * (0.88 + (k % 4) * 0.08),
              tail: ti === 0 ? 0.19 : 0.14,
              retire: false,
            });
            if (dir === "up" && initT > 0.76 && sd.binIdx < imp.length) {
              imp[sd.binIdx] = Math.max(imp[sd.binIdx], (initT - 0.76) * 3.2);
              impTier[sd.binIdx] = ti;
            }
          }
        }
        particlesRef.current = pool;
        return;
      }

      // Incremental zero-jank count reconciliation on subsequent frames
      for (const ti of st.activeTierIds) {
        const strands = byTier[ti];
        if (!strands.length) continue;
        const weight = st.hasLiveHit ? st.hitRates[ti] : st.tierFracs[ti];
        // Quantize to steps of 2 so tiny 1-2% hitRate noise never churns particles
        const targetCnt = Math.max(3, Math.min(22, Math.round((weight * 26) / 2) * 2));
        const liveOfTier = pool.filter((p) => p.tier === ti && !p.retire);

        if (liveOfTier.length < targetCnt) {
          const addN = targetCnt - liveOfTier.length;
          for (let a = 0; a < addN; a++) {
            const cur = strandCursorRef.current[ti]++;
            const sd = strands[cur % strands.length];
            pool.push({
              tier: ti,
              binPos: sd.binIdx,
              targetBinIdx: sd.binIdx,
              anchorFrac: sd.anchorFrac,
              targetAnchorFrac: sd.anchorFrac,
              dir: cur % 4 === 0 ? "down" : "up",
              t: (a / Math.max(1, addN)) * 0.25, // enter smoothly from origin
              speed: baseSpeeds[ti] * (0.88 + (cur % 4) * 0.08),
              tail: ti === 0 ? 0.19 : 0.14,
              retire: false,
            });
          }
        } else if (liveOfTier.length > targetCnt + 2) {
          // Gently retire excess particles once they finish their current flight
          const excess = liveOfTier.length - targetCnt;
          for (let r = 0; r < excess; r++) {
            liveOfTier[r].retire = true;
          }
        }
      }
      particlesRef.current = pool;
    };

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

      // Sticky 950ms active hold + smooth momentum inertia (eliminates stop-start stuttering on SSE micro-gaps!)
      if (st.isActive) lastActiveMsRef.current = ts;
      const stickyActive = st.isActive || (lastActiveMsRef.current > 0 && ts - lastActiveMsRef.current < 950);
      const targetMom = st.isPrefill ? 1.25 : stickyActive ? 1.0 : 0.26;
      const momRate = targetMom > flowMomentumRef.current ? 4.8 : 1.4;
      flowMomentumRef.current += (targetMom - flowMomentumRef.current) * Math.min(1, dt * momRate);
      const momentum = flowMomentumRef.current;

      reconcileTopology(st, dt);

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

      const chX = 1;
      const chY = 1;
      const chW = cssW - 2;
      const chH = H - 2;
      const padX = 14;
      const gratingX = chX + padX;
      const gratingW = chW - padX * 2;
      const gratingY = 26;
      const gratingH = 28;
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
      const binCenterX = (bPos: number) => gratingX + (bPos + 0.5) * slotPitch;
      const bayAnchorX = (bay: BayRect, frac: number) => bay.x + 22 + frac * Math.max(1, bay.w - 44);

      // 1. Recessed Optical Glass Chamber Substrate + Volumetric Blooms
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

      const topShadow = ctx.createLinearGradient(0, chY, 0, chY + 14);
      topShadow.addColorStop(0, st.isDark ? "rgba(0, 0, 0, 0.34)" : "rgba(15, 23, 42, 0.055)");
      topShadow.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = topShadow;
      ctx.fillRect(chX, chY, chW, 14);
      ctx.restore();

      roundRectPath(ctx, chX, chY, chW, chH, 13);
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.16)" : "rgba(148, 175, 212, 0.34)";
      ctx.lineWidth = 1;
      ctx.stroke();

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

      // 2. Top Scale Captions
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

      // 3. Smoothly Lerped Optical Fibers + Subtle Continuous Traveling Current Shimmer
      const midY = (sy + dy) * 0.52;
      const visStrands = visualStrandsRef.current;
      const dashFlowOffset = now * (48 * momentum);

      for (let i = 0; i < visStrands.length; i++) {
        const vs = visStrands[i];
        const bay = bayMap.get(vs.tier);
        if (!bay) continue;
        const pal = st.palettes[vs.tier];
        const sx = binCenterX(vs.curBinPos);
        const dx = bayAnchorX(bay, vs.curAnchorFrac);

        const dimByBay = focusTier !== null && focusTier !== vs.tier;
        const dimByBin = hoveredBin !== null && hoveredBin.idx !== vs.targetBinIdx;
        const isHot =
          (hoveredBin !== null && hoveredBin.idx === vs.targetBinIdx) ||
          (focusTier !== null && focusTier === vs.tier && hoveredBin === null);

        ctx.save();
        ctx.beginPath();
        ctx.moveTo(sx, sy);
        ctx.bezierCurveTo(sx, midY, dx, midY, dx, dy);

        if (isHot) {
          ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.16 : 0.12})`;
          ctx.lineWidth = 4.2;
          ctx.stroke();
          ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.80 : 0.72})`;
          ctx.lineWidth = hoveredBin ? 1.65 : 1.25;
          ctx.stroke();
        } else if (dimByBay || dimByBin) {
          ctx.strokeStyle = `rgba(${pal.baseRgb}, ${st.isDark ? 0.045 : 0.04})`;
          ctx.lineWidth = 0.75;
          ctx.stroke();
        } else {
          if (vs.tier !== 3) {
            ctx.strokeStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.065 : 0.048})`;
            ctx.lineWidth = 3.2;
            ctx.stroke();
          }
          const coreAlpha =
            vs.tier === 3
              ? st.isDark
                ? 0.18
                : 0.15
              : st.isDark
              ? 0.34
              : 0.28;
          ctx.strokeStyle = `rgba(${vs.tier === 3 ? pal.baseRgb : pal.rgb}, ${coreAlpha})`;
          ctx.lineWidth = vs.tier === 0 ? 1.0 : 0.85;
          ctx.stroke();

          // Continuous silky upward optical current shimmer along the fiber itself (zero stagnation!)
          if (momentum > 0.32) {
            ctx.setLineDash([12, 46]);
            ctx.lineDashOffset = dashFlowOffset + i * 19;
            ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${((st.isDark ? 0.26 : 0.20) * Math.min(1, momentum)).toFixed(3)})`;
            ctx.lineWidth = vs.tier === 0 ? 1.45 : 1.15;
            ctx.stroke();
            ctx.setLineDash([]);
          }
        }
        ctx.restore();
      }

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

      // Decay real-time grating crystal impact energies smoothly
      const impArr = binImpactRef.current;
      const impTierArr = binImpactTierRef.current;
      for (let i = 0; i < impArr.length; i++) {
        if (impArr[i] > 0) impArr[i] = Math.max(0, impArr[i] - dt * 1.95);
      }

      // 4. Persistent Continuous Photonic Packets (ZERO teleporting/resetting on SSE ticks!)
      const byTierLatest: CascadeStrand[][] = [[], [], [], []];
      for (const sd of st.cascadeStrands) {
        if (sd.tier >= 0 && sd.tier <= 3) byTierLatest[sd.tier].push(sd);
      }

      if (st.isPrefill) {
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

        for (let i = 0; i < visStrands.length; i += 2) {
          const vs = visStrands[i];
          const bay = bayMap.get(vs.tier);
          if (!bay) continue;
          if (focusTier !== null && focusTier !== vs.tier) continue;
          const sx = binCenterX(vs.curBinPos);
          const dx = bayAnchorX(bay, vs.curAnchorFrac);
          const pt = bezierPoint({ x: sx, y: sy }, { x: sx, y: midY }, { x: dx, y: midY }, { x: dx, y: dy }, frac);
          const pal = st.palettes[vs.tier];
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 4.4, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${pal.pulseRgb}, 0.34)`;
          ctx.fill();
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 1.8, 0, Math.PI * 2);
          ctx.fillStyle = "#FFFFFF";
          ctx.fill();
        }
      } else {
        const speedScale = (st.cacheWarning ? 0.88 : 1.06) * momentum;
        const energyAlpha = Math.min(1, 0.42 + momentum * 0.58);
        const kept: CascadeParticle[] = [];

        for (let i = 0; i < particlesRef.current.length; i++) {
          const ptc = particlesRef.current[i];
          const bay = bayMap.get(ptc.tier);
          if (!bay) continue;

          // Smoothly glide endpoints even if topology shifts mid-flight
          ptc.binPos += (ptc.targetBinIdx - ptc.binPos) * Math.min(1, dt * 4.5);
          ptc.anchorFrac += (ptc.targetAnchorFrac - ptc.anchorFrac) * Math.min(1, dt * 4.5);

          ptc.t += ptc.speed * speedScale * dt;

          const sx = binCenterX(ptc.binPos);
          const dx = bayAnchorX(bay, ptc.anchorFrac);

          if (ptc.t >= 1) {
            if (ptc.dir === "up" && momentum > 0.45) {
              const hitBin = Math.max(0, Math.min(impArr.length - 1, Math.round(ptc.binPos)));
              impArr[hitBin] = Math.min(1, impArr[hitBin] + 0.85);
              impTierArr[hitBin] = ptc.tier;
              if (portRipplesRef.current.length < 18) {
                portRipplesRef.current.push({ x: dx, y: dy + 1, tier: ptc.tier, age: 0, dur: 0.55 });
              }
            }
            if (ptc.retire) continue; // gracefully retire at end of flight!
            ptc.t -= 1;
            // Re-bind to the latest real strand ONLY at cycle boundary — zero mid-air teleport!
            const strands = byTierLatest[ptc.tier];
            if (strands && strands.length > 0) {
              const cur = strandCursorRef.current[ptc.tier]++;
              const sd = strands[cur % strands.length];
              ptc.binPos = sd.binIdx;
              ptc.targetBinIdx = sd.binIdx;
              ptc.anchorFrac = sd.anchorFrac;
              ptc.targetAnchorFrac = sd.anchorFrac;
            }
          }
          kept.push(ptc);

          // In calm standby (low momentum), only draw every 3rd particle gently so standby stays serene
          if (momentum < 0.35 && i % 3 !== 0) continue;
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
          ctx.globalAlpha = energyAlpha;

          if (isUp && ptc.tier === 3) {
            const tailPt = bezierPoint(p0, p1, p2, p3, Math.min(1, headT + 0.11));
            ctx.strokeStyle = `rgba(${pal.pulseRgb}, 0.44)`;
            ctx.lineWidth = 2.0;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(hd.x, hd.y);
            ctx.lineTo(tailPt.x, tailPt.y);
            ctx.stroke();

            roundRectPath(ctx, hd.x - 4.2, hd.y - 6.8, 8.4, 13.0, 3.8);
            ctx.fillStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.28 : 0.20})`;
            ctx.fill();

            roundRectPath(ctx, hd.x - 2.4, hd.y - 4.9, 4.8, 9.6, 2.2);
            ctx.fillStyle = st.isDark ? "#A78BFA" : "#7C3AED";
            ctx.fill();

            ctx.fillStyle = "#FFFFFF";
            ctx.fillRect(hd.x - 1.5, hd.y - 3.6, 3.0, 1.7);
            ctx.restore();
            continue;
          }

          ctx.lineCap = "round";
          const segs = isUp ? 6 : 2;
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
              : `rgba(${pal.pulseRgb}, ${(1 - a) * 0.44})`;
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
        particlesRef.current = kept;
      }

      // Bay photonic port launch ripples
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
      const baseTrayH = gratingH - 6;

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

        const lift = isHov
          ? 5.5
          : momentum > 0.4
          ? Math.min(5.5, impact * 4.8 + bin.hotFrac * 2.2)
          : bin.hotFrac * 1.4;
        const barHeight = baseBarH + lift;
        const barTop = barBottom - barHeight;

        ctx.save();
        ctx.globalAlpha = dim ? 0.15 : 1;
        roundRectPath(ctx, bx, barTop, barW, barHeight, Math.min(2.2, barW * 0.4));
        ctx.clip();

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

        const sheen = ctx.createLinearGradient(0, barTop, 0, barBottom);
        sheen.addColorStop(0, "rgba(255, 255, 255, 0.46)");
        sheen.addColorStop(0.38, "rgba(255, 255, 255, 0.06)");
        sheen.addColorStop(1, "rgba(0, 0, 0, 0.10)");
        ctx.fillStyle = sheen;
        ctx.fillRect(bx, barTop, barW, barHeight);

        if (impact > 0.08 && !dim) {
          ctx.fillStyle = `rgba(255, 255, 255, ${(impact * 0.62).toFixed(3)})`;
          ctx.fillRect(bx, barTop, barW, Math.max(3, barHeight * 0.42));
        }
        ctx.restore();

        if (impact > 0.18 && !dim) {
          const ipal = st.palettes[impactT] || st.palettes[bin.dominant];
          ctx.fillStyle = `rgba(${ipal.pulseRgb}, ${(impact * 0.88).toFixed(3)})`;
          ctx.fillRect(bx, barTop - 2.2, barW, 1.6);
        }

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

      // Smooth continuous refractive laser sweep across grating tray
      ctx.save();
      roundRectPath(ctx, gratingX, baseTrayY, gratingW, baseTrayH, 6.5);
      ctx.clip();
      const sweepSpeed = 0.09 + momentum * 0.20;
      const laserX = gratingX - 44 + ((now * sweepSpeed) % 1) * (gratingW + 88);
      const lg = ctx.createLinearGradient(laserX - 36, 0, laserX + 36, 0);
      lg.addColorStop(0, "rgba(255, 255, 255, 0)");
      lg.addColorStop(
        0.5,
        stickyActive
          ? st.isDark
            ? "rgba(255, 255, 255, 0.52)"
            : "rgba(255, 255, 255, 0.78)"
          : st.isDark
          ? "rgba(255, 255, 255, 0.16)"
          : "rgba(255, 255, 255, 0.34)"
      );
      lg.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = lg;
      ctx.fillRect(laserX - 36, baseTrayY, 72, baseTrayH);
      ctx.restore();
      ctx.restore();

      // 6. Tactile Hardware-Differentiated Bottom Bays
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

        ctx.save();
        roundRectPath(ctx, b.x, b.y, b.w, b.h, 11);
        ctx.clip();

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

        ctx.save();
        if (b.id === 0) {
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
          ctx.fillStyle = `rgba(${pal.rgb}, ${st.isDark ? 0.11 : 0.075})`;
          for (let tx = b.x + b.w * 0.58; tx < b.x + b.w - 14; tx += 5.5) {
            ctx.fillRect(tx, b.y + b.h - 24, 2.2, 8);
          }
        } else if (b.id === 3) {
          ctx.fillStyle = `rgba(${pal.baseRgb}, ${st.isDark ? 0.11 : 0.085})`;
          for (let row = 0; row < 2; row++) {
            for (let col = 0; col < 6; col++) {
              ctx.fillRect(b.x + b.w - 64 + col * 8.5, b.y + b.h - 28 + row * 6, 6, 3.8);
            }
          }
        }
        ctx.restore();

        const effHit = Math.max(0.08, Math.min(1, st.hasLiveHit ? b.hit : b.frac));
        const bezelW = Math.max(36, b.w - 30);
        const lensW = Math.max(24, bezelW * effHit);

        roundRectPath(ctx, b.cx - bezelW / 2, b.y, bezelW, 3.4, 1.7);
        ctx.fillStyle = st.isDark ? "rgba(0, 0, 0, 0.45)" : "rgba(148, 175, 212, 0.24)";
        ctx.fill();

        const lightCone = ctx.createLinearGradient(0, b.y, 0, b.y + 22);
        lightCone.addColorStop(0, `rgba(${pal.pulseRgb}, ${st.isDark ? 0.22 : 0.13})`);
        lightCone.addColorStop(1, `rgba(${pal.pulseRgb}, 0)`);
        ctx.fillStyle = lightCone;
        ctx.fillRect(b.cx - lensW / 2 - 4, b.y, lensW + 8, 22);

        roundRectPath(ctx, b.cx - lensW / 2, b.y + 0.3, lensW, 2.8, 1.4);
        ctx.fillStyle = pal.solid;
        ctx.fill();
        const hotW = Math.max(8, lensW * 0.32);
        roundRectPath(ctx, b.cx - hotW / 2, b.y + 0.6, hotW, 1.3, 0.7);
        ctx.fillStyle = "rgba(255, 255, 255, 0.65)";
        ctx.fill();

        ctx.restore();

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

        const row1Y = b.y + 22;
        const row2Y = b.y + 44;
        const leftX = b.x + pad;
        const rightX = b.x + b.w - pad;

        ctx.textBaseline = "middle";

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

      // 7. Horizontal-Curved Bay-to-Bay Promotion Arcs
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
          ? `↑ +${pr.count.toLocaleString()} 升格${TIER_INFO[pr.to].zh}`
          : `↑ +${pr.count.toLocaleString()} → ${TIER_INFO[pr.to].code}`;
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
  // Hex Lattice 3.1 — Persistent RAF Loop, Immaculate Selection Focus, Zero Overlapping Rings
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
    hexWakeRef.current();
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

  const hexSpritesCacheRef = useRef<{
    key: string;
    sizeCss: number;
    halfCss: number;
    normal: HTMLCanvasElement[];
    hot: HTMLCanvasElement[];
    focused: HTMLCanvasElement[];
  }>({ key: "", sizeCss: 0, halfCss: 0, normal: [], hot: [], focused: [] });

  const hexMouseRef = useRef<{ x: number; y: number; inside: boolean }>({ x: -9999, y: -9999, inside: false });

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

  // Wake idle Hex loop cleanly on any state change WITHOUT tearing down RAF!
  useEffect(() => {
    if (view === "wafer") hexWakeRef.current();
  }, [view, tier, routed, isDark, selectedTier, hoverHexIdx, hexSortPerm, isActive, isPrefill]);

  useEffect(() => {
    if (view !== "wafer") return;
    let rafId = 0;
    let running = false;
    let lastTs = performance.now();

    const drawHex = (ts: number) => {
      running = false;
      const dt = Math.min(0.05, Math.max(0.001, (ts - lastTs) * 0.001));
      lastTs = ts;
      const now = ts * 0.001;

      const wrap = hexWrapRef.current;
      const cv = hexCanvasRef.current;
      if (!wrap || !cv) {
        running = true;
        rafId = requestAnimationFrame(drawHex);
        return;
      }

      const cssW = Math.floor(wrap.clientWidth);
      const st = hexStateRef.current;
      if (cssW <= 40 || st.n === 0) {
        running = true;
        rafId = requestAnimationFrame(drawHex);
        return;
      }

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
      const drawR = Math.max(3.6, r * 0.855);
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
      if (!ctx) return;

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, H);

      // 1. Purified Optical Glass Carrier Tray (single crisp border, zero redundant inner frame)
      ctx.save();
      roundRectPath(ctx, 1, 1, cssW - 2, H - 2, 13);
      ctx.clip();

      const trayGrad = ctx.createLinearGradient(0, 0, cssW, H);
      if (st.isDark) {
        trayGrad.addColorStop(0, "#0A101B");
        trayGrad.addColorStop(0.5, "#0F1727");
        trayGrad.addColorStop(1, "#090E18");
      } else {
        trayGrad.addColorStop(0, "#F4F7FC");
        trayGrad.addColorStop(0.5, "#FAFCFF");
        trayGrad.addColorStop(1, "#EFF4FB");
      }
      ctx.fillStyle = trayGrad;
      ctx.fillRect(0, 0, cssW, H);

      const inSh = ctx.createLinearGradient(0, 0, 0, 14);
      inSh.addColorStop(0, st.isDark ? "rgba(0, 0, 0, 0.34)" : "rgba(15, 23, 42, 0.035)");
      inSh.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = inSh;
      ctx.fillRect(0, 0, cssW, 14);

      const diagSpan = cssW + H * 0.65 + 220;
      const scanPos = st.isActive ? ((now * 0.25) % 1) * diagSpan - 110 : -9999;
      const scanBand = 88;

      if (st.isActive) {
        ctx.save();
        ctx.translate(scanPos, 0);
        ctx.transform(1, 0, -0.65, 1, 0, 0);
        const beamGrad = ctx.createLinearGradient(-scanBand, 0, scanBand, 0);
        const focusPal = st.selectedTier !== null ? st.palettes[st.selectedTier] : st.palettes[0];
        const beamRgb = st.isPrefill ? "56, 189, 248" : focusPal.pulseRgb;
        beamGrad.addColorStop(0, `rgba(${beamRgb}, 0)`);
        beamGrad.addColorStop(0.5, `rgba(${beamRgb}, ${st.isDark ? 0.07 : 0.042})`);
        beamGrad.addColorStop(1, `rgba(${beamRgb}, 0)`);
        ctx.fillStyle = beamGrad;
        ctx.fillRect(-scanBand, 0, scanBand * 2, H);
        ctx.restore();
      }
      ctx.restore();

      roundRectPath(ctx, 1, 1, cssW - 2, H - 2, 13);
      ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.14)" : "rgba(148, 175, 212, 0.30)";
      ctx.lineWidth = 1;
      ctx.stroke();

      const cornerPal = st.selectedTier !== null ? st.palettes[st.selectedTier] : st.palettes[0];
      ctx.save();
      ctx.strokeStyle = `rgba(${cornerPal.pulseRgb}, ${st.isDark ? 0.42 : 0.36})`;
      ctx.lineWidth = 1.2;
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

      let hoverRow = -1;
      let hoverCol = -1;
      if (st.hoverHexIdx !== null && st.hoverHexIdx < st.n) {
        const slot = ease > 0.5 ? st.hexSortPerm.inv[st.hoverHexIdx] : st.hoverHexIdx;
        hoverRow = Math.floor(slot / cols);
        hoverCol = slot % cols;
      }

      ctx.save();
      ctx.font = '600 9px "SF Mono", ui-monospace, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const colStep = cols > 24 ? 6 : 4;
      for (let c = 0; c < cols; c += colStep) {
        const cx = originX + c * actualHexW;
        ctx.fillStyle =
          c === hoverCol
            ? cornerPal.text
            : st.isDark
            ? "rgba(148, 163, 184, 0.58)"
            : "rgba(100, 116, 139, 0.70)";
        ctx.fillText(`C${String(c + 1).padStart(2, "0")}`, cx, 14);
      }
      ctx.textAlign = "right";
      const rowStepLbl = rows > 12 ? 4 : 2;
      for (let rrIdx = 0; rrIdx < rows; rrIdx += rowStepLbl) {
        const cy = originY + rrIdx * rowStep;
        ctx.fillStyle =
          rrIdx === hoverRow
            ? cornerPal.text
            : st.isDark
            ? "rgba(148, 163, 184, 0.58)"
            : "rgba(100, 116, 139, 0.70)";
        ctx.fillText(`R${String(rrIdx + 1).padStart(2, "0")}`, padL - 10, cy);
      }
      ctx.restore();

      // 2. Render Uniform Machined Rounded-Vertex Translucent Optical Glass Hexes (3-tier offscreen HiDPI cache)
      const flashes = cellFlashRef.current;
      let anyFlashAlive = false;
      let hoveredCell: { x: number; y: number; tier: number; isHot: boolean; fl: number; glint: number } | null = null;
      const mouse = hexMouseRef.current;

      const spriteKey = `v33_${drawR.toFixed(2)}_${dpr.toFixed(2)}_${st.isDark ? "d" : "l"}`;
      if (hexSpritesCacheRef.current.key !== spriteKey) {
        const padCss = 4;
        const sizeCss = Math.ceil((drawR + padCss) * 2);
        const halfCss = sizeCss / 2;
        const makeSprite = (
          rad: number,
          pal: TierPalette,
          variant: "normal" | "hot" | "focused",
          isPassiveQuartz: boolean
        ): HTMLCanvasElement => {
          const c = document.createElement("canvas");
          c.width = Math.round(sizeCss * dpr);
          c.height = Math.round(sizeCss * dpr);
          const g = c.getContext("2d");
          if (!g) return c;
          g.setTransform(dpr, 0, 0, dpr, 0, 0);

          const cx = halfCss;
          const cy = halfCss;
          const topCol =
            variant === "focused" ? pal.glassFocusTop : variant === "hot" ? pal.glassHotTop : pal.glassTop;
          const midCol =
            variant === "focused" ? pal.glassFocusMid : variant === "hot" ? pal.glassHotMid : pal.glassMid;
          const botCol =
            variant === "focused" ? pal.glassFocusBot : variant === "hot" ? pal.glassHotBot : pal.glassBot;
          const rimCol =
            variant === "focused" ? pal.glassFocusRim : variant === "hot" ? pal.glassHotRim : pal.glassRim;

          // 1) Feather-light soft optical drop depth (skip on passive quartz SSD)
          if (!isPassiveQuartz || variant === "focused") {
            const shAlpha =
              variant === "normal"
                ? st.isDark
                  ? 0.22
                  : 0.07
                : st.isDark
                ? 0.36
                : 0.14;
            traceRoundedPointyHex(g, cx, cy + 1.1, rad * 0.96, 0.22);
            g.fillStyle = st.isDark ? `rgba(0, 0, 0, ${shAlpha})` : `rgba(${pal.rgb}, ${shAlpha})`;
            g.fill();
          }

          // 2) Smooth translucent optical-glass body
          g.save();
          traceRoundedPointyHex(g, cx, cy, rad, 0.22);
          g.clip();

          const bodyGrad = g.createLinearGradient(cx - rad * 0.52, cy - rad, cx + rad * 0.52, cy + rad);
          bodyGrad.addColorStop(0, topCol);
          bodyGrad.addColorStop(0.52, midCol);
          bodyGrad.addColorStop(1, botCol);
          g.fillStyle = bodyGrad;
          g.fillRect(0, 0, sizeCss, sizeCss);

          // 3) Subtle lower-right internal optical refraction glow
          const innerGlow = g.createRadialGradient(
            cx + rad * 0.22,
            cy + rad * 0.34,
            rad * 0.04,
            cx + rad * 0.16,
            cy + rad * 0.26,
            rad * 0.92
          );
          const glowStrength =
            isPassiveQuartz && variant !== "focused"
              ? st.isDark
                ? 0.08
                : 0.10
              : variant === "normal"
              ? st.isDark
                ? 0.11
                : 0.12
              : st.isDark
              ? 0.24
              : 0.22;
          innerGlow.addColorStop(0, `rgba(${pal.glassGlowRgb}, ${glowStrength})`);
          innerGlow.addColorStop(0.62, `rgba(${pal.glassGlowRgb}, ${(glowStrength * 0.2).toFixed(3)})`);
          innerGlow.addColorStop(1, `rgba(${pal.glassGlowRgb}, 0)`);
          g.fillStyle = innerGlow;
          g.fillRect(0, 0, sizeCss, sizeCss);

          // 4) Razor-thin machined top-edge bevel catchlight (ZERO white oval egg, ZERO center white dot!)
          traceRoundedPointyHex(g, cx, cy, Math.max(2, rad - 0.85), 0.22);
          const bevelGrad = g.createLinearGradient(cx - rad * 0.55, cy - rad, cx + rad * 0.55, cy + rad);
          const topWhite =
            isPassiveQuartz && variant !== "focused"
              ? st.isDark
                ? 0.20
                : 0.34
              : variant === "normal"
              ? st.isDark
                ? 0.28
                : 0.44
              : st.isDark
              ? 0.48
              : 0.58;
          bevelGrad.addColorStop(0, `rgba(255, 255, 255, ${topWhite})`);
          bevelGrad.addColorStop(0.42, "rgba(255, 255, 255, 0.02)");
          bevelGrad.addColorStop(
            1,
            `rgba(${pal.glassGlowRgb}, ${variant === "normal" ? 0.14 : 0.28})`
          );
          g.strokeStyle = bevelGrad;
          g.lineWidth = 0.95;
          g.stroke();

          g.restore();

          // 5) Crisp machined outer rounded-hex perimeter
          traceRoundedPointyHex(g, cx, cy, rad, 0.22);
          g.strokeStyle = rimCol;
          g.lineWidth = variant === "normal" ? 0.82 : 0.95;
          g.stroke();

          return c;
        };

        const normal: HTMLCanvasElement[] = [];
        const hot: HTMLCanvasElement[] = [];
        const focused: HTMLCanvasElement[] = [];
        for (let ti = 0; ti < 4; ti++) {
          const pal = st.palettes[ti];
          normal.push(makeSprite(drawR, pal, "normal", ti === 3));
          hot.push(makeSprite(drawR, pal, "hot", ti === 3));
          focused.push(makeSprite(drawR, pal, "focused", false));
        }
        hexSpritesCacheRef.current = { key: spriteKey, sizeCss, halfCss, normal, hot, focused };
      }

      const spCache = hexSpritesCacheRef.current;

      for (let i = 0; i < st.n; i++) {
        const tv = st.tier[i] >= 0 && st.tier[i] <= 3 ? st.tier[i] : 3;
        const pal = st.palettes[tv];
        const pPhys = slotXY(i);
        const pGrp = slotXY(st.hexSortPerm.inv[i]);
        const cx = pPhys.x + (pGrp.x - pPhys.x) * ease;
        const cy = pPhys.y + (pGrp.y - pPhys.y) * ease;

        let fl = i < flashes.length ? flashes[i] : 0;
        if (fl > 0) {
          fl = Math.max(0, fl - dt * 1.65);
          flashes[i] = fl;
          if (fl > 0) anyFlashAlive = true;
        }

        const dim = st.selectedTier !== null && st.selectedTier !== tv;
        const isFocusedTier = st.selectedTier === tv;
        const isHot = Boolean(st.routed[i]);
        const isHov = st.hoverHexIdx === i;

        let glint = 0;
        if (st.isActive && !dim) {
          const dist = Math.abs(cx + cy * 0.65 - scanPos);
          if (dist < scanBand) {
            const norm = 1 - dist / scanBand;
            glint = norm * norm;
          }
        }

        if (isHov) {
          hoveredCell = { x: cx, y: cy, tier: tv, isHot, fl, glint };
        }

        // Dimmed non-selected cells: whisper-quiet frosted silhouettes (ZERO color bleed!)
        if (dim) {
          traceRoundedPointyHex(ctx, cx, cy, drawR * 0.94, 0.22);
          ctx.fillStyle = st.isDark ? "rgba(148, 163, 184, 0.04)" : "rgba(100, 116, 139, 0.055)";
          ctx.fill();
          ctx.strokeStyle = st.isDark ? "rgba(186, 210, 240, 0.05)" : "rgba(100, 116, 139, 0.085)";
          ctx.lineWidth = 0.6;
          ctx.stroke();
          continue;
        }

        // Stamp uniform HiDPI rounded-hex translucent optical glass sprite
        const baseSprite = isFocusedTier
          ? spCache.focused[tv]
          : isHot
          ? spCache.hot[tv]
          : spCache.normal[tv];
        if (baseSprite) {
          if (isFocusedTier && !isHot) ctx.globalAlpha = 0.78;
          ctx.drawImage(
            baseSprite,
            cx - spCache.halfCss,
            cy - spCache.halfCss,
            spCache.sizeCss,
            spCache.sizeCss
          );
          if (isFocusedTier && !isHot) ctx.globalAlpha = 1;
        }

        // Non-bleaching scanline gleam & in-cell migration flash: intensify crystal hue via sprite crossfade + crisp rim
        const boost = Math.min(0.75, glint * 0.55 + fl * 0.75);
        if (boost > 0.08) {
          const glowSprite = tv === 3 || isFocusedTier ? spCache.focused[tv] : spCache.hot[tv];
          if (glowSprite) {
            ctx.globalAlpha = boost;
            ctx.drawImage(
              glowSprite,
              cx - spCache.halfCss,
              cy - spCache.halfCss,
              spCache.sizeCss,
              spCache.sizeCss
            );
            ctx.globalAlpha = 1;
          }
          if (glint > 0.28 || fl > 0.2) {
            traceRoundedPointyHex(ctx, cx, cy, drawR, 0.22);
            ctx.strokeStyle = st.isDark
              ? `rgba(${pal.glassGlowRgb}, ${Math.min(0.88, glint * 0.72 + fl * 0.68).toFixed(3)})`
              : `rgba(${pal.rgb}, ${Math.min(0.72, glint * 0.52 + fl * 0.62).toFixed(3)})`;
            ctx.lineWidth = 1.15;
            ctx.stroke();
          }
        }

        // Subtle VisionOS cursor proximity rim catchlight
        if (mouse.inside) {
          const md = Math.hypot(cx - mouse.x, cy - mouse.y);
          if (md < 92) {
            const prox = (1 - md / 92) * (1 - md / 92);
            if (prox > 0.04) {
              traceRoundedPointyHex(ctx, cx, cy, drawR, 0.22);
              const rimRgb = st.isDark ? pal.glassGlowRgb : pal.rgb;
              ctx.strokeStyle = `rgba(${rimRgb}, ${(prox * (st.isDark ? 0.50 : 0.36)).toFixed(3)})`;
              ctx.lineWidth = 1.05;
              ctx.stroke();
            }
          }
        }
      }

      // 3. Precision Optical Hover Crosshairs + Elevated 1.14x Rounded-Glass Focus Lens
      if (hoveredCell) {
        const pal = st.palettes[hoveredCell.tier];
        ctx.save();
        ctx.strokeStyle = `rgba(${pal.pulseRgb}, ${st.isDark ? 0.40 : 0.34})`;
        ctx.lineWidth = 0.85;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(padL - 4, hoveredCell.y);
        ctx.lineTo(hoveredCell.x - drawR * 1.18, hoveredCell.y);
        ctx.moveTo(hoveredCell.x, 20);
        ctx.lineTo(hoveredCell.x, hoveredCell.y - drawR * 1.18);
        ctx.stroke();
        ctx.setLineDash([]);

        const hSprite = spCache.focused[hoveredCell.tier];
        if (hSprite) {
          const sc = 1.14;
          const sz = spCache.sizeCss * sc;
          ctx.drawImage(hSprite, hoveredCell.x - sz / 2, hoveredCell.y - 0.6 - sz / 2, sz, sz);
        }

        traceRoundedPointyHex(ctx, hoveredCell.x, hoveredCell.y - 0.6, drawR * 1.14 + 0.8, 0.22);
        ctx.strokeStyle = st.isDark ? "#FFFFFF" : "#0F172A";
        ctx.lineWidth = 1.65;
        ctx.stroke();
        ctx.restore();
      }

      if (st.isActive || Math.abs(morph.progress - morph.target) > 0.001 || anyFlashAlive) {
        running = true;
        rafId = requestAnimationFrame(drawHex);
      }
    };

    const wake = () => {
      if (!running) {
        running = true;
        lastTs = performance.now();
        rafId = requestAnimationFrame(drawHex);
      }
    };
    hexWakeRef.current = wake;
    wake();

    const el = hexWrapRef.current;
    let ro: ResizeObserver | null = null;
    if (el && typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => wake());
      ro.observe(el);
    }

    return () => {
      running = false;
      cancelAnimationFrame(rafId);
      hexWakeRef.current = () => {};
      if (ro) ro.disconnect();
    };
  }, [view]);

  const handleHexMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    hexMouseRef.current = { x: mx, y: my, inside: true };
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
    hexWakeRef.current();
  };

  // Top-right dynamic status + persistent clear-focus pill
  const renderRightReadout = () => {
    const focusChip =
      selectedTier !== null ? (
        <button
          type="button"
          className="moe-inspect-pill moe-inspect-clear"
          onClick={() => setSelectedTier(null)}
        >
          <span className="moe-inspect-dot" style={{ background: palettes[selectedTier].solid }} />
          {zh ? `已聚焦：${TIER_INFO[selectedTier].zh}` : `Focus: ${TIER_INFO[selectedTier].en}`} · ×
        </button>
      ) : null;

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
        <div className="row-gap" style={{ gap: 6 }}>
          {focusChip}
          <span className="moe-inspect-pill mono">
            <span className="moe-inspect-dot" style={{ background: pal.solid }} />
            #{String(hoverHexIdx + 1).padStart(3, "0")} · R{String(rNo).padStart(2, "0")}C{String(cNo).padStart(2, "0")} ·{" "}
            {zh ? `${info.zh} (${info.code})` : info.code}
            {isHot && <span className="moe-hot-text"> · {zh ? "热路径" : "Hot"}</span>}
          </span>
        </div>
      );
    }

    if (focusChip) return focusChip;

    if (isGenerating && hasLiveHit) {
      const vramPct = Math.round(hitRates[0] * 100);
      const lpsStr = fmtLookupsRate(telemetry?.lookupsS);
      const lps = lpsStr ? ` · ${lpsStr}` : "";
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
              onMouseLeave={() => {
                hexMouseRef.current.inside = false;
                setHoverHexIdx(null);
                hexWakeRef.current();
              }}
            />
          </div>
        )}
      </div>
    </div>
  );
});
