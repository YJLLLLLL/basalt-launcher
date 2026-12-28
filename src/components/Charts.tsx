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
  {
    id: 0,
    zh: "显存",
    en: "VRAM",
    top: "#2AF5A8",
    mid: "#10B981",
    bot: "#076348",
    stroke: "#42FFB9",
    glow: "rgba(20, 227, 154, 0.36)",
    dot: "#1EEB9F",
  },
  {
    id: 1,
    zh: "对卡",
    en: "Peer",
    top: "#5CC2FF",
    mid: "#1E88F5",
    bot: "#0D448A",
    stroke: "#82D2FF",
    glow: "rgba(46, 168, 255, 0.36)",
    dot: "#3BB0FF",
  },
  {
    id: 2,
    zh: "内存",
    en: "RAM",
    top: "#FFC95C",
    mid: "#E88B14",
    bot: "#7C4508",
    stroke: "#FFD882",
    glow: "rgba(245, 166, 35, 0.34)",
    dot: "#F5A623",
  },
  {
    id: 3,
    zh: "固态盘",
    en: "SSD",
    top: "#46566E",
    mid: "#2B374A",
    bot: "#192230",
    stroke: "#607594",
    glow: "rgba(96, 117, 148, 0.22)",
    dot: "#6D83A3",
  },
] as const;

function chooseHexCols(n: number, width: number, targetH: number): number {
  if (n <= 16) return Math.max(4, n);
  const ideal = Math.max(12, Math.min(n, Math.round(Math.sqrt((n * 0.866 * width) / Math.max(84, targetH)))));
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

function buildHexStamp(
  r: number,
  dpr: number,
  meta: (typeof TIER_META)[number],
  isHot: boolean
): HTMLCanvasElement {
  const pad = isHot ? Math.max(4, r * 0.45) : Math.max(2, r * 0.2);
  const size = Math.ceil((r + pad) * 2);
  const off = document.createElement("canvas");
  off.width = Math.max(4, Math.round(size * dpr));
  off.height = Math.max(4, Math.round(size * dpr));
  const ctx = off.getContext("2d");
  if (!ctx) return off;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const cx = size / 2;
  const cy = size / 2;
  const rad = r * 0.9;

  const trace = (scale: number) => {
    ctx.beginPath();
    for (let k = 0; k < 6; k++) {
      const ang = (Math.PI / 180) * (60 * k - 30);
      const px = cx + rad * scale * Math.cos(ang);
      const py = cy + rad * scale * Math.sin(ang);
      if (k === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
  };

  if (isHot) {
    ctx.save();
    ctx.shadowColor = meta.id === 3 ? "rgba(125, 249, 255, 0.72)" : meta.glow;
    ctx.shadowBlur = Math.max(5, r * 0.7);
    trace(1.0);
    ctx.fillStyle = meta.top;
    ctx.fill();
    ctx.restore();
  }

  // Faceted silicon bevel fill (top specular -> deep base)
  trace(1.0);
  const grad = ctx.createLinearGradient(cx, cy - rad, cx, cy + rad);
  grad.addColorStop(0, isHot ? meta.top : meta.mid);
  grad.addColorStop(0.55, meta.mid);
  grad.addColorStop(1, meta.bot);
  ctx.fillStyle = grad;
  ctx.globalAlpha = isHot ? 1.0 : meta.id === 3 ? 0.88 : 0.94;
  ctx.fill();
  ctx.globalAlpha = 1.0;

  // Inner specular top highlight facet for depth
  if (r >= 4.5) {
    trace(0.68);
    const sheen = ctx.createLinearGradient(cx, cy - rad * 0.7, cx, cy + rad * 0.4);
    sheen.addColorStop(0, isHot ? "rgba(255,255,255,0.45)" : "rgba(255,255,255,0.18)");
    sheen.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = sheen;
    ctx.fill();
  }

  // Precision hairline edge / active router rim
  trace(1.0);
  ctx.strokeStyle = isHot ? "#E6FBFF" : meta.stroke;
  ctx.globalAlpha = isHot ? 0.96 : meta.id === 3 ? 0.45 : 0.62;
  ctx.lineWidth = isHot ? Math.max(1.3, r * 0.18) : Math.max(0.65, r * 0.09);
  ctx.stroke();

  if (isHot && r >= 5) {
    ctx.beginPath();
    ctx.arc(cx, cy, Math.max(1.2, r * 0.2), 0, Math.PI * 2);
    ctx.fillStyle = "rgba(255, 255, 255, 0.92)";
    ctx.globalAlpha = 0.92;
    ctx.fill();
  }

  return off;
}

/**
 * Apple Silicon Precision Telemetry MoE Expert Honeycomb.
 * Offscreen-cached faceted hex sprites draw 16..10,000+ experts in < 1.5ms,
 * with interactive hover inspection and live routed hotspot glow.
 */
export const ExpertHexMap: React.FC<{
  tier: number[];
  routed: boolean[];
  totalExperts?: number;
  lang: "zh" | "en";
  theme: "light" | "dark";
}> = React.memo(({ tier, routed, totalExperts, lang }) => {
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
    let topTier = 0;
    for (let t = 1; t < 4; t++) {
      if (counts[t] > counts[topTier]) topTier = t;
    }
    const topPct = n > 0 ? Math.round((counts[topTier] / n) * 100) : 0;
    return { n, total, each, counts, hotCount, topTier, topPct };
  }, [tier, routed, totalExperts]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const cv = canvasRef.current;
    if (!wrap || !cv || tier.length === 0) return;

    let rafId = 0;
    let stamps: { r: number; dpr: number; normal: HTMLCanvasElement[]; hot: HTMLCanvasElement[] } | null = null;

    const paint = (pulse = 0) => {
      const cssW = Math.max(260, wrap.clientWidth);
      const n = tier.length;
      const targetH = n > 1200 ? 250 : 210;
      const cols = chooseHexCols(n, cssW, targetH);
      const rows = Math.ceil(n / cols);
      const sx = (cssW - 18) / (cols + 0.5);
      const r = Math.max(2.2, Math.min(17.5, (sx / Math.sqrt(3)) * 0.91));
      const sy = r * 1.54;
      const cssH = Math.max(146, Math.min(316, Math.ceil(rows * sy + r * 2.2 + 16)));

      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      if (cv.width !== Math.round(cssW * dpr) || cv.height !== Math.round(cssH * dpr)) {
        cv.width = Math.round(cssW * dpr);
        cv.height = Math.round(cssH * dpr);
        cv.style.width = `${cssW}px`;
        cv.style.height = `${cssH}px`;
      }

      if (!stamps || Math.abs(stamps.r - r) > 0.05 || stamps.dpr !== dpr) {
        stamps = {
          r,
          dpr,
          normal: TIER_META.map((m) => buildHexStamp(r, dpr, m, false)),
          hot: TIER_META.map((m) => buildHexStamp(r, dpr, m, true)),
        };
      }

      const ctx = cv.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);

      // Subtle precision telemetry background grid
      ctx.strokeStyle = "rgba(148, 163, 184, 0.055)";
      ctx.lineWidth = 1;
      for (let gx = 24; gx < cssW; gx += 48) {
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, cssH);
        ctx.stroke();
      }
      for (let gy = 24; gy < cssH; gy += 48) {
        ctx.beginPath();
        ctx.moveTo(0, gy);
        ctx.lineTo(cssW, gy);
        ctx.stroke();
      }

      const stepX = r * Math.sqrt(3);
      const gridW = (cols + 0.5) * stepX;
      const gridH = rows * sy + r * 0.5;
      const ox = (cssW - gridW) / 2 + stepX / 2;
      const oy = (cssH - gridH) / 2 + r;
      geomRef.current = { cols, rows, r, ox, oy, stepX, sy };

      // Pass 1: non-routed cells
      const normSz = stamps.normal[0].width / dpr;
      const hotSz = stamps.hot[0].width / dpr;
      const hotList: number[] = [];

      for (let i = 0; i < n; i++) {
        if (routed[i]) {
          hotList.push(i);
          continue;
        }
        const c = i % cols;
        const row = Math.floor(i / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        const tv = tier[i];
        const idx = tv >= 0 && tv <= 3 ? tv : 0;
        ctx.drawImage(stamps.normal[idx], cx - normSz / 2, cy - normSz / 2, normSz, normSz);
      }

      // Pass 2: routed hot experts on top with crisp kinetic shimmer
      for (const i of hotList) {
        const c = i % cols;
        const row = Math.floor(i / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        const tv = tier[i];
        const idx = tv >= 0 && tv <= 3 ? tv : 0;
        ctx.globalAlpha = 0.88 + 0.12 * Math.sin(pulse + i * 0.35);
        ctx.drawImage(stamps.hot[idx], cx - hotSz / 2, cy - hotSz / 2, hotSz, hotSz);
      }
      ctx.globalAlpha = 1.0;

      // Pass 3: hovered cell precision reticle
      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {
        const c = hoverIdx % cols;
        const row = Math.floor(hoverIdx / cols);
        const cx = ox + c * stepX + (row % 2 === 1 ? stepX / 2 : 0);
        const cy = oy + row * sy;
        ctx.beginPath();
        for (let k = 0; k < 6; k++) {
          const ang = (Math.PI / 180) * (60 * k - 30);
          const px = cx + r * 1.12 * Math.cos(ang);
          const py = cy + r * 1.12 * Math.sin(ang);
          if (k === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.strokeStyle = "#FFFFFF";
        ctx.lineWidth = Math.max(1.8, r * 0.22);
        ctx.stroke();
      }
    };

    paint(0);

    // Lightweight gentle shimmer ONLY when routed hotspots exist
    const hasHot = routed.some(Boolean);
    let lastFrame = 0;
    const tick = (ts: number) => {
      if (ts - lastFrame >= 90) {
        lastFrame = ts;
        paint(ts * 0.003);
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
  }, [tier, routed, hoverIdx]);

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const g = geomRef.current;
    const cv = canvasRef.current;
    if (!g || !cv) return;
    const rect = cv.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const approxRow = Math.round((my - g.oy) / g.sy);
    let best = -1;
    let bestD2 = (g.r * 1.18) ** 2;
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
  const hoveredTier = hoverIdx !== null ? TIER_META[tier[hoverIdx] >= 0 && tier[hoverIdx] <= 3 ? tier[hoverIdx] : 0] : null;
  const hoveredHot = hoverIdx !== null ? Boolean(routed[hoverIdx]) : false;

  return (
    <div className="expert-hud-panel">
      {/* Precision Top Telemetry Strip */}
      <div className="expert-hud-header">
        <div className="expert-hud-title">
          <span className={`expert-hud-dot ${stats.hotCount > 0 ? "live" : ""}`} />
          <span className="mono">
            MOE MATRIX · {stats.total.toLocaleString()} {zh ? "专家" : "EXPERTS"} · {stats.n} {zh ? "单元" : "CELLS"}
          </span>
        </div>
        <div className="expert-hud-readout mono">
          {hoverIdx !== null && hoveredTier ? (
            <>
              <span style={{ color: hoveredTier.dot, fontWeight: 700 }}>
                #{hoverIdx + 1} · {zh ? hoveredTier.zh : hoveredTier.en}
              </span>
              <span className="expert-hud-sep">·</span>
              <span>
                {zh ? "层区" : "Layer"} {Math.round(((hoverIdx + 1) / Math.max(1, stats.n)) * 100)}%
              </span>
              <span className="expert-hud-sep">·</span>
              <span style={{ color: hoveredHot ? "#7DF9FF" : "#94A3B8" }}>
                {hoveredHot ? (zh ? "⚡ 路由激活" : "⚡ ROUTED") : zh ? "静默驻留" : "RESIDENT"}
              </span>
            </>
          ) : (
            <>
              <span>
                {zh ? `每格 ≈ ${stats.each.toFixed(1)} 专家` : `~${stats.each.toFixed(1)} exp/cell`}
              </span>
              <span className="expert-hud-sep">·</span>
              <span style={{ color: stats.hotCount > 0 ? "#7DF9FF" : "#94A3B8" }}>
                {zh ? `活跃路由 ${stats.hotCount} 格` : `Active Routed: ${stats.hotCount}`}
              </span>
            </>
          )}
        </div>
      </div>

      {/* Main Split: Left Precision Metrics + Right Obsidian Hex Matrix */}
      <div className="expert-hud-body">
        <div className="expert-hud-legend">
          {TIER_META.map((m) => {
            const cnt = stats.counts[m.id];
            const experts = Math.round(cnt * stats.each);
            const pct = stats.n > 0 ? Math.round((cnt / stats.n) * 100) : 0;
            return (
              <div key={m.id} className="expert-tier-item">
                <div className="expert-tier-row">
                  <span className="expert-tier-name">
                    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
                      <polygon
                        points="8,1 14,4.5 14,11.5 8,15 2,11.5 2,4.5"
                        fill={m.mid}
                        stroke={m.stroke}
                        strokeWidth="1.2"
                      />
                    </svg>
                    <span>{zh ? m.zh : m.en}</span>
                  </span>
                  <span className="expert-tier-val tabular mono" style={{ opacity: cnt > 0 ? 1 : 0.42 }}>
                    {cnt > 0 ? experts.toLocaleString() : "0"}
                    <span className="expert-tier-pct">{pct}%</span>
                  </span>
                </div>
                <div className="expert-tier-track">
                  <div
                    className="expert-tier-fill"
                    style={{
                      width: `${pct}%`,
                      background: `linear-gradient(90deg, ${m.mid}, ${m.top})`,
                    }}
                  />
                </div>
              </div>
            );
          })}

          <div className="expert-hud-foot">
            <span className="expert-hud-foot-label">{zh ? "主要驻留" : "Dominant"}</span>
            <span className="expert-hud-foot-val tabular" style={{ color: TIER_META[stats.topTier].dot }}>
              {zh ? TIER_META[stats.topTier].zh : TIER_META[stats.topTier].en} {stats.topPct}%
            </span>
          </div>
        </div>

        <div ref={wrapRef} className="expert-hud-canvas-wrap">
          <canvas
            ref={canvasRef}
            className="expert-hud-canvas"
            onMouseMove={handleMouseMove}
            onMouseLeave={() => setHoverIdx(null)}
          />
        </div>
      </div>
    </div>
  );
});

