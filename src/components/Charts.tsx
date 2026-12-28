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

interface TierPalette {
  fillA: string;
  fillB: string;
  stroke: string;
  ridge: string;
  swatch: string;
  text: string;
  bar: string;
  glow: string;
}

const TIER_INFO = [
  { id: 0, zh: "显存", en: "VRAM", code: "VRAM" },
  { id: 1, zh: "对卡", en: "Peer", code: "PEER" },
  { id: 2, zh: "内存", en: "RAM", code: "RAM" },
  { id: 3, zh: "固态盘", en: "SSD", code: "SSD" },
] as const;

const TIER_PALETTES: Record<"light" | "dark", readonly TierPalette[]> = {
  light: [
    // 0: VRAM — Precision Emerald Silicon
    {
      fillA: "#10B981",
      fillB: "#059669",
      stroke: "#047857",
      ridge: "rgba(255, 255, 255, 0.52)",
      swatch: "#0DA872",
      text: "#047857",
      bar: "linear-gradient(90deg, #059669, #10B981)",
      glow: "rgba(16, 185, 129, 0.38)",
    },
    // 1: Peer — Precision Cobalt
    {
      fillA: "#2589FF",
      fillB: "#0066DB",
      stroke: "#0052B5",
      ridge: "rgba(255, 255, 255, 0.50)",
      swatch: "#0A76F2",
      text: "#0052B5",
      bar: "linear-gradient(90deg, #0066DB, #3898FF)",
      glow: "rgba(37, 137, 255, 0.36)",
    },
    // 2: RAM — Warm Precision Amber
    {
      fillA: "#F59E0B",
      fillB: "#D97706",
      stroke: "#B45309",
      ridge: "rgba(255, 255, 255, 0.52)",
      swatch: "#E58A08",
      text: "#B45309",
      bar: "linear-gradient(90deg, #D97706, #FBBF24)",
      glow: "rgba(245, 158, 11, 0.38)",
    },
    // 3: SSD — Machined Ceramic Slate (clean, architectural, recedes gracefully on Light)
    {
      fillA: "#D5DDE8",
      fillB: "#BCC7D8",
      stroke: "#94A3B8",
      ridge: "rgba(255, 255, 255, 0.65)",
      swatch: "#94A3B8",
      text: "#475569",
      bar: "linear-gradient(90deg, #94A3B8, #B8C4D4)",
      glow: "rgba(100, 116, 139, 0.25)",
    },
  ],
  dark: [
    // 0: VRAM — Luminous Emerald Silicon
    {
      fillA: "#2EE6A6",
      fillB: "#0E9F6E",
      stroke: "#4BF5BA",
      ridge: "rgba(255, 255, 255, 0.42)",
      swatch: "#1FD998",
      text: "#34E8AA",
      bar: "linear-gradient(90deg, #0E9F6E, #34E8AA)",
      glow: "rgba(46, 230, 166, 0.44)",
    },
    // 1: Peer — Electric Sapphire
    {
      fillA: "#54B8FF",
      fillB: "#1A7FE8",
      stroke: "#82CEFF",
      ridge: "rgba(255, 255, 255, 0.42)",
      swatch: "#3BA4FA",
      text: "#66C2FF",
      bar: "linear-gradient(90deg, #1A7FE8, #54B8FF)",
      glow: "rgba(84, 184, 255, 0.42)",
    },
    // 2: RAM — Solar Amber
    {
      fillA: "#FFC145",
      fillB: "#D97706",
      stroke: "#FFD580",
      ridge: "rgba(255, 255, 255, 0.44)",
      swatch: "#F59E0B",
      text: "#FFC145",
      bar: "linear-gradient(90deg, #D97706, #FFC145)",
      glow: "rgba(255, 193, 69, 0.40)",
    },
    // 3: SSD — Brushed Titanium Slate
    {
      fillA: "#324056",
      fillB: "#202A3A",
      stroke: "#4A5E7A",
      ridge: "rgba(255, 255, 255, 0.16)",
      swatch: "#596F8E",
      text: "#94A3B8",
      bar: "linear-gradient(90deg, #475569, #64748B)",
      glow: "rgba(148, 163, 184, 0.28)",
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

function addTopRidgeToPath(path: Path2D, cx: number, cy: number, rad: number) {
  // Vertices k=4 (upper-left, 210°), k=5 (top, 270°), k=0 (upper-right, -30°)
  const c30 = 0.8660254037844386;
  path.moveTo(cx - rad * c30, cy - rad * 0.5);
  path.lineTo(cx, cy - rad);
  path.lineTo(cx + rad * c30, cy - rad * 0.5);
}

/**
 * Apple Silicon Precision Vector MoE Expert Matrix.
 * Native DPR Path2D vector batching (zero offscreen bitmap resampling blur on Windows 125%/150%/200% DPI),
 * dual Light Ceramic & Dark Obsidian architectural themes, coordinate rulers, hover crosshairs,
 * and interactive tier spotlight filtering.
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
      const targetH = n > 1400 ? 310 : n > 400 ? 255 : 210;
      const cols = chooseHexCols(n, plotW, targetH);
      const rows = Math.ceil(n / cols);

      const maxR = n <= 96 ? 16.5 : n <= 256 ? 13.5 : 12.2;
      const sx = (plotW - 12) / (cols + 0.5);
      const r = Math.max(2.6, Math.min(maxR, sx / Math.sqrt(3)));
      const stepX = r * Math.sqrt(3);
      const sy = r * 1.54;
      const gridW = (cols + 0.5) * stepX;
      const gridH = (rows - 1) * sy + r * 2;
      const cssH = Math.max(152, Math.ceil(padT + gridH + padB + 8));

      // Native DPR up to 3x for razor-sharp Windows 125%/150%/200%/4K rendering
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

      // 1. Subtle architectural precision backdrop grid + wafer calibration frame
      const frameX0 = ox - stepX / 2 - 7;
      const frameY0 = oy - r - 6;
      const frameX1 = ox + (cols - 0.5) * stepX + stepX / 2 + 7;
      const frameY1 = oy + (rows - 1) * sy + r + 6;

      ctx.strokeStyle = isDark ? "rgba(148, 163, 184, 0.055)" : "rgba(15, 23, 42, 0.045)";
      ctx.lineWidth = 1 / dpr;
      const gridStep = Math.max(32, Math.round(stepX * 4));
      for (let gx = ox; gx < frameX1; gx += gridStep) {
        const sx0 = pxLine(gx);
        ctx.beginPath();
        ctx.moveTo(sx0, frameY0);
        ctx.lineTo(sx0, frameY1);
        ctx.stroke();
      }
      for (let gy = oy; gy < frameY1; gy += Math.max(28, Math.round(sy * 3))) {
        const sy0 = pxLine(gy);
        ctx.beginPath();
        ctx.moveTo(frameX0, sy0);
        ctx.lineTo(frameX1, sy0);
        ctx.stroke();
      }

      // Precision L-shaped corner registration brackets around the silicon die
      const brk = 9;
      ctx.strokeStyle = isDark ? "rgba(148, 163, 184, 0.42)" : "rgba(15, 23, 42, 0.24)";
      ctx.lineWidth = 1.25;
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
          : "rgba(71, 85, 105, 0.62)";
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
          : "rgba(71, 85, 105, 0.62)";
        ctx.fillText(`C${String(col + 1).padStart(2, "0")}`, cx, Math.max(13, frameY0 - 4));
      }

      // 3. Hover crosshair guide lines (behind cells for clean optical layering)
      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {
        const rowOff = hovRow % 2 === 1 ? stepX / 2 : 0;
        const hcx = pxLine(ox + hovCol * stepX + rowOff);
        const hcy = pxLine(oy + hovRow * sy);
        ctx.save();
        ctx.strokeStyle = isDark ? "rgba(84, 184, 255, 0.34)" : "rgba(0, 98, 204, 0.24)";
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

      // 4. Batched Path2D vector construction per tier (razor-sharp, zero bitmap blur!)
      const hexR = r * 0.87;
      const ridgeR = hexR * 0.84;
      const tierPaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const ridgePaths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const hotList: number[] = [];

      for (let i = 0; i < n; i++) {
        const c = i % cols;
        const row = Math.floor(i / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        const tv = tier[i];
        const idx = tv >= 0 && tv <= 3 ? tv : 0;
        addHexToPath(tierPaths[idx], cx, cy, hexR);
        if (r >= 5.2) {
          addTopRidgeToPath(ridgePaths[idx], cx, cy, ridgeR);
        }
        if (routed[i]) {
          hotList.push(i);
        }
      }

      // Paint SSD first (t=3), then VRAM/Peer/RAM so active tiers feel crisp & prominent
      const drawOrder = [3, 0, 1, 2];
      const strokeW = Math.max(0.7, Math.min(1.05, r * 0.085));

      for (const tIdx of drawOrder) {
        if (stats.counts[tIdx] === 0) continue;
        const pal = palettes[tIdx];
        const dimmed = activeTier !== null && activeTier !== tIdx;
        const grad = ctx.createLinearGradient(frameX0, frameY0, frameX1, frameY1);
        grad.addColorStop(0, pal.fillA);
        grad.addColorStop(1, pal.fillB);

        ctx.save();
        ctx.globalAlpha = dimmed ? (isDark ? 0.14 : 0.17) : 1.0;
        ctx.fillStyle = grad;
        ctx.fill(tierPaths[tIdx]);

        ctx.strokeStyle = pal.stroke;
        ctx.lineWidth = strokeW;
        ctx.lineJoin = "miter";
        ctx.globalAlpha = dimmed ? 0.18 : tIdx === 3 ? (isDark ? 0.65 : 0.72) : isDark ? 0.55 : 0.42;
        ctx.stroke(tierPaths[tIdx]);

        // Precision micro specular ridge along top-left & top-right hex bevels
        if (r >= 5.2 && !dimmed) {
          ctx.strokeStyle = pal.ridge;
          ctx.lineWidth = 0.85;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.globalAlpha = tIdx === 3 ? (isDark ? 0.28 : 0.55) : 0.62;
          ctx.stroke(ridgePaths[tIdx]);
        }
        ctx.restore();
      }

      // 5. Routed active hotspots — crisp vector optical pulse (only when routing is live)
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

          // Crisp luminous outer halo
          const halo = new Path2D();
          addHexToPath(halo, cx, cy, hexR * (1.06 + wave * 0.08));
          ctx.strokeStyle = isDark ? "rgba(94, 234, 212, 0.88)" : "rgba(0, 112, 243, 0.85)";
          ctx.lineWidth = 1.45;
          ctx.globalAlpha = 0.45 + wave * 0.48;
          ctx.stroke(halo);

          // Bright precision inner core ring + spark dot
          const core = new Path2D();
          addHexToPath(core, cx, cy, hexR * 0.92);
          ctx.strokeStyle = isDark ? "#ECFEFF" : "#FFFFFF";
          ctx.lineWidth = 1.15;
          ctx.globalAlpha = 0.9;
          ctx.stroke(core);

          if (r >= 5) {
            ctx.beginPath();
            ctx.arc(cx, cy, Math.max(1.5, r * 0.2), 0, Math.PI * 2);
            ctx.fillStyle = "#FFFFFF";
            ctx.globalAlpha = 0.88 + wave * 0.12;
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
        addHexToPath(outer, cx, cy, hexR * 1.18);
        ctx.strokeStyle = isDark ? "#54B8FF" : "#0062CC";
        ctx.lineWidth = 1.8;
        ctx.stroke(outer);

        const inner = new Path2D();
        addHexToPath(inner, cx, cy, hexR * 0.98);
        ctx.strokeStyle = isDark ? "#FFFFFF" : "#FFFFFF";
        ctx.lineWidth = 1.1;
        ctx.stroke(inner);
        ctx.restore();
      }
    };

    paint(0);

    const hasHot = routed.some(Boolean);
    let lastFrame = 0;
    const tick = (ts: number) => {
      if (ts - lastFrame >= 75) {
        lastFrame = ts;
        paint(ts * 0.004);
      }
      rafId = window.requestAnimationFrame(tick);
    };
    if (hasHot) {
      rafId = window.requestAnimationFrame(tick);
    }

    const ro = new ResizeObserver(() => paint(0));
    ro.observe(wrap);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      ro.disconnect();
    };
  }, [tier, routed, theme, hoverIdx, activeTier, palettes, stats.counts]);

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const g = geomRef.current;
    const cv = canvasRef.current;
    if (!g || !cv) return;
    const rect = cv.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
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
      {/* 1. Integrated Precision Telemetry Top Bar */}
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
              <span className="moe-inspect-dot" style={{ background: hovPal.swatch }} />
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
              <span className="moe-inspect-dot" style={{ background: palettes[lockedTier].swatch }} />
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

      {/* 2. Sleek Segmented Proportion Bar + 4 Interactive Tier Filter Tiles */}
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
                        fill={pal.swatch}
                        stroke={pal.stroke}
                        strokeWidth="1.2"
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

      {/* 3. Full-Width Razor-Sharp Native Vector Silicon Die Viewport */}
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


