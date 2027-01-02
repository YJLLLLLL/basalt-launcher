import React from "react";
import { ExpertHexMap, Sparkline } from "../components/Charts";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar, SegBar } from "../components/Ui";
import { fmtGiB, fmtKt, fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import type { MonitorRequest } from "../lib/types";

export const OverviewPage: React.FC = () => {
  const {
    connected,
    localMode,
    snapshot,
    lastSnapshot,
    monitor,
    savings,
    hw,
    settings,
    launcherUpdate,
    setConnectModalOpen,
    setUpdateModalOpen,
    navigate,
    t,
  } = useApp();

  const zh = settings.lang === "zh";
  const M = snapshot || lastSnapshot;
  const stale = !snapshot && Boolean(lastSnapshot);
  const live = M?.live || {};
  const best = M?.best || {};
  const eng = M?.engine || {};
  const hist = M?.history || {};
  const models = M?.models || [];
  const em = M?.experts_map || {};
  const tier = Array.isArray(em.tier) ? em.tier : [];
  const routed = Array.isArray(em.routed) ? em.routed : [];

  // Mirror main:gui.py `_weights_in()` — never trust config fields after unload
  const modelStatuses = new Set(models.map((m) => m.status?.value).filter(Boolean));
  const loadingModel = modelStatuses.has("loading") || modelStatuses.has("starting");
  const weightsIn = modelStatuses.has("loaded")
    ? true
    : loadingModel || modelStatuses.size > 0
    ? false
    : ["ready", "reading", "generating"].includes(String(live.state || ""));
  const serving = Boolean(connected && weightsIn && !loadingModel);
  const show = serving || stale;

  const loadedModelObj = models.find((m) => m.status?.value === "loaded");
  const loadedModel = loadedModelObj?.id || (show ? eng.model || "" : "");

  // Recent requests (state stream may supply array OR integer count)
  const reqs: MonitorRequest[] = Array.isArray(M?.requests)
    ? M.requests
    : Array.isArray(monitor?.requests)
    ? monitor.requests
    : [];
  const r0 = reqs[0] || null;

  // Decode & Prefill speed with exact real Basalt field names + fallbacks
  const r0Dec = r0?.decode_tok_s || r0?.timings?.predicted_per_second || 0;
  const dec = show
    ? (live.tok_s && live.tok_s > 0 ? live.tok_s : r0Dec > 0 ? r0Dec : null)
    : null;
  const bestDec = best.decode?.tok_s ?? best.tok_s ?? null;

  const livePre =
    (typeof live.prefill_tok_s_mean === "number" && live.prefill_tok_s_mean > 0
      ? live.prefill_tok_s_mean
      : typeof live.prefill_tok_s === "number" && live.prefill_tok_s > 0
      ? live.prefill_tok_s
      : null);

  let pre: number | null = null;
  let preApprox = false;
  if (show) {
    if (livePre !== null) {
      pre = livePre;
      if ((live.prompt_tokens || 0) > 32768 || ((live.prompt_tokens || 0) > 0 && (live.prompt_tokens || 0) < 512)) {
        preApprox = true;
      }
    } else if (r0) {
      if (r0.timings?.prompt_per_second && r0.timings.prompt_per_second > 0) {
        pre = r0.timings.prompt_per_second;
        preApprox = true;
      } else if (r0.prompt_ms && r0.prompt_ms > 0) {
        const pTok = r0.usage?.prompt_tokens || r0.usage?.input_tokens || r0.timings?.prompt_n || 0;
        const reused = r0.reused ?? r0.timings?.cache_n ?? r0.usage?.prompt_tokens_details?.cached_tokens ?? 0;
        const eff = Math.max(0, pTok - reused);
        if (eff > 0) {
          pre = eff / (r0.prompt_ms / 1000);
          preApprox = true;
        }
      }
    }
  }
  const bestPre = best.prefill?.tok_s ?? best.prefill_tok_s ?? null;

  const activeSlots = live.slots?.active ?? eng.running ?? (M?.slots || []).filter((s) => s.is_processing).length;
  const totalSlots = live.slots?.total ?? eng.batch_slots ?? settings.slots;

  const ctxSlot =
    eng.context ??
    eng.max_context ??
    eng.context_length ??
    eng.n_ctx ??
    loadedModelObj?.context_length ??
    loadedModelObj?.meta?.n_ctx ??
    null;
  const ctxCeil = eng.elastic_kv_ceiling ?? null;

  // MoE Expert Placement calculations (identical basis for header & legend)
  const hasMap = show && tier.length > 0;
  const resident =
    serving &&
    !eng.spill &&
    (eng.expert_slots ?? 0) > 0 &&
    (eng.expert_slots ?? 0) >= (eng.expert_total ?? 0);

  let vFrac = 0;
  let pFrac = 0;
  let cFrac = 0;
  let sFrac = 0;
  let hasRate = false;
  if (resident) {
    vFrac = 1;
    hasRate = true;
  } else if (serving && r0 && typeof r0.hit_rate === "number") {
    const p = r0.pcie_share || 0;
    const s = eng.spill ? r0.ssd_share || 0 : 0;
    vFrac = r0.hit_rate * (1 - p);
    pFrac = p;
    sFrac = s;
    cFrac = Math.max(0, (1 - r0.hit_rate) * (1 - p) - s);
    hasRate = true;
  }

  const totalExperts = em.total || eng.expert_total || tier.length;
  const eachExpert = tier.length > 0 && totalExperts > 0 ? totalExperts / tier.length : 1;
  const tierCounts = [0, 0, 0, 0];
  for (const tv of tier) {
    if (tv >= 0 && tv <= 3) tierCounts[tv]++;
  }

  const gpus = (M?.hardware?.gpus?.length ? M.hardware.gpus : hw?.data?.gpus) || [];

  let totalLookupsS: number | null = null;
  let liveHitRates: { vram: number; peer: number; ram: number; ssd: number } | null = null;
  const activeHitSlots = (M?.slots || []).filter((s) => s.is_processing && s.hit);
  if (serving && activeHitSlots.length > 0) {
    let wSum = 0;
    let hv = 0;
    let hp = 0;
    let hc = 0;
    let lSum = 0;
    let hasLookups = false;
    for (const s of activeHitSlots) {
      const hit = s.hit!;
      const ls = typeof hit.lookups_s === "number" && hit.lookups_s > 0 ? hit.lookups_s : 0;
      if (ls > 0) {
        lSum += ls;
        hasLookups = true;
      }
      const w = ls > 0 ? ls : 1;
      wSum += w;
      hv += (hit.vram || 0) * w;
      hp += (hit.peer || 0) * w;
      hc += (hit.cpu || 0) * w;
    }
    if (hasLookups) totalLookupsS = lSum;
    if (wSum > 0) {
      let vR = hv / wSum;
      let pR = hp / wSum;
      const cpuR = hc / wSum;
      if (gpus.length < 2 && tierCounts[1] === 0 && pR > 0) {
        vR += pR;
        pR = 0;
      }
      let ramR = cpuR;
      let ssdR = 0;
      if (tierCounts[2] === 0 && tierCounts[3] > 0) {
        ramR = 0;
        ssdR = cpuR;
      } else if (tierCounts[3] > 0 && r0 && typeof r0.ssd_share === "number" && r0.ssd_share > 0) {
        ssdR = Math.min(cpuR, r0.ssd_share);
        ramR = Math.max(0, cpuR - ssdR);
      } else if (tierCounts[2] > 0 && tierCounts[3] > 0) {
        const offSum = tierCounts[2] + tierCounts[3];
        ssdR = cpuR * (tierCounts[3] / offSum);
        ramR = Math.max(0, cpuR - ssdR);
      }
      liveHitRates = { vram: vR, peer: pR, ram: ramR, ssd: ssdR };
    }
  } else if (hasRate) {
    liveHitRates = { vram: vFrac, peer: pFrac, ram: cFrac, ssd: sFrac };
  }

  let expertSummaryRight: React.ReactNode = null;
  if (!show) {
    expertSummaryRight = (
      <Chip tone="gray">
        {connected
          ? loadingModel
            ? t("top.loading")
            : t("top.unloaded")
          : zh
          ? "引擎未启动"
          : "Engine Offline"}
      </Chip>
    );
  } else if (resident) {
    expertSummaryRight = (
      <Chip tone="green">
        {zh
          ? `全部 ${Number(eng.expert_total || totalExperts).toLocaleString()} 个专家常驻显存`
          : `All ${Number(eng.expert_total || totalExperts).toLocaleString()} experts resident in VRAM`}
      </Chip>
    );
  } else if (hasMap) {
    const inVram = Math.round(tierCounts[0] * eachExpert);
    const inPeer = Math.round(tierCounts[1] * eachExpert);
    const inRam = Math.round(tierCounts[2] * eachExpert);
    const onSsd = Math.round(tierCounts[3] * eachExpert);
    const spillGib = eng.spill?.bytes ? fmtGiB(eng.spill.bytes) : null;
    const parts: string[] = [];
    if (inVram > 0) parts.push(zh ? `显存 ${inVram.toLocaleString()}` : `VRAM ${inVram.toLocaleString()}`);
    if (inPeer > 0) parts.push(zh ? `对卡 ${inPeer.toLocaleString()}` : `Peer ${inPeer.toLocaleString()}`);
    if (inRam > 0) parts.push(zh ? `内存 ${inRam.toLocaleString()}` : `RAM ${inRam.toLocaleString()}`);
    if (onSsd > 0) parts.push(zh ? `固态盘 ${onSsd.toLocaleString()}` : `SSD ${onSsd.toLocaleString()}`);
    expertSummaryRight = (
      <div className="row-gap" style={{ gap: 8 }}>
        {parts.length > 0 && (
          <span className="tabular" style={{ fontSize: 12, fontWeight: 600, color: "var(--text-secondary)" }}>
            {parts.join(" · ")}
          </span>
        )}
        {spillGib && (
          <Chip tone="gray">{zh ? `磁盘溢出 ${spillGib}` : `SSD Spill ${spillGib}`}</Chip>
        )}
      </div>
    );
  } else if (eng.spill) {
    const onSsd = eng.spill.experts || 0;
    const totE = eng.expert_total || 0;
    const inVram = Math.max(0, totE - onSsd);
    const spillGib = eng.spill.bytes ? fmtGiB(eng.spill.bytes) : "";
    expertSummaryRight = (
      <span className="tabular" style={{ fontSize: 12.5, fontWeight: 600, color: "var(--text-secondary)" }}>
        {zh
          ? `显存 ${inVram.toLocaleString()} · 固态盘 ${onSsd.toLocaleString()}${spillGib ? ` (${spillGib})` : ""}`
          : `VRAM ${inVram.toLocaleString()} · SSD ${onSsd.toLocaleString()}${spillGib ? ` (${spillGib})` : ""}`}
      </span>
    );
  } else {
    expertSummaryRight = <Chip tone="blue">{zh ? "等待首条请求" : "Awaiting request"}</Chip>;
  }

  const decHist = hist.tok_s || [];
  const preHist = hist.prefill_tok_s_mean || [];
  const ramTotalBytes = M?.hardware?.ram_total ?? hw?.data?.ram_total ?? null;
  const ramUsedBytes = M?.hardware?.ram_used ?? hw?.data?.ram_used ?? null;

  const slotList = M?.slots || [];
  const maxKvFrac = slotList.reduce((mx, s) => {
    const f = s.n_ctx && s.n_ctx > 0 ? Math.min(1, (s.ctx_used || 0) / s.n_ctx) : 0;
    return Math.max(mx, f);
  }, 0);
  const kvLoadFrac = maxKvFrac > 0.01 ? maxKvFrac : activeSlots / Math.max(1, totalSlots);

  const recentDays = (savings.days || []).slice(-7);
  const miniBars =
    recentDays.length > 0
      ? recentDays
      : Array.from({ length: 7 }, (_, i) => ({ date: "", label: `D${i + 1}`, cost: 0, reqs: 0, in_tok: 0, out_tok: 0 }));
  const miniBarMax = Math.max(...miniBars.map((d) => d.cost || 0), 0.01);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("ov.title")}</h1>
          <div className="page-sub">{t("ov.sub")}</div>
        </div>
        <div className="row-gap">
          {stale && (
            <Chip tone="orange">{zh ? "显示上一轮运行数据" : "Showing last run"}</Chip>
          )}
          {loadedModel && <Chip tone="blue">{modelDisplay(loadedModel)}</Chip>}
        </div>
      </div>

      {launcherUpdate?.state === "outdated" &&
        (Boolean(settings.pending_update && settings.pending_version === launcherUpdate.latest) ||
          settings.skip_version !== launcherUpdate.latest) && (
          <div className="update-banner">
            <div className="row-gap" style={{ gap: 10 }}>
              <Chip tone="blue">{zh ? "启动器更新" : "Launcher Update"}</Chip>
              <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>
                {zh
                  ? `发现 Basalt 启动器新版本 ${launcherUpdate.latest}（无需启动引擎即可直接更新）`
                  : `Basalt Launcher ${launcherUpdate.latest} is available (no need to start engine)`}
              </span>
            </div>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setUpdateModalOpen(true)}>
              <Icon name="download" size={13} />
              {settings.pending_update && settings.pending_version === launcherUpdate.latest
                ? zh
                  ? `立即重启并更新 ${launcherUpdate.latest}`
                  : `Restart & Install ${launcherUpdate.latest}`
                : zh
                ? `查看并更新 ${launcherUpdate.latest}`
                : `View & Update ${launcherUpdate.latest}`}
            </button>
          </div>
        )}

      {!connected && !M && (
        <div
          className="card row-between"
          style={{ padding: "12px 16px", gap: 14, flexWrap: "wrap" }}
        >
          <div className="row-gap" style={{ gap: 9 }}>
            <span className="status-dot gray" />
            <span style={{ fontSize: 13, color: "var(--text-secondary)", fontWeight: 550 }}>
              {t("common.offline")}
            </span>
          </div>
          <div className="row-gap" style={{ gap: 8 }}>
            {localMode && (
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => navigate("eng")}>
                {zh ? "检查引擎配置" : "Engine Setup"}
              </button>
            )}
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setConnectModalOpen(true)}>
              {zh ? "连接远程地址 →" : "Remote Address →"}
            </button>
          </div>
        </div>
      )}

      {/* 1. One-Screen 4-Column Rich Bento KPI Cards (Sparklines + KV Load + 7-Day Savings Fused) */}
      <div className="kpi-grid">
        <div
          className={`kpi-card kpi-card-rich ${
            serving && live.state === "generating" ? "kpi-live-accent" : ""
          }`}
        >
          <div className="kpi-head">
            <span className="kpi-label">
              <span
                className={`kpi-dot ${serving && live.state === "generating" ? "pulse" : ""}`}
                style={{ background: "var(--accent)", color: "var(--accent)" }}
              />
              {t("ov.decode")}
            </span>
            {bestDec ? (
              <span className="kpi-peak-tag tabular">
                {zh ? `峰值 ${fmtNum(bestDec, 1)}` : `Peak ${fmtNum(bestDec, 1)}`}
              </span>
            ) : null}
          </div>
          <div className="kpi-value" style={dec !== null ? { color: "var(--accent-text)" } : undefined}>
            {dec !== null ? `${fmtNum(dec, 1)} tok/s` : "–"}
          </div>
          <div className="kpi-visual-foot">
            <Sparkline
              compact
              showHover
              unit="tok/s"
              data={show ? decHist : []}
              color="var(--accent)"
              height={44}
              live={serving && live.state === "generating"}
              emptyText={zh ? "等待生成采样 · 60s" : "Awaiting decode · 60s"}
            />
          </div>
        </div>

        <div
          className={`kpi-card kpi-card-rich ${
            serving && live.state === "reading" ? "kpi-live-teal" : ""
          }`}
        >
          <div className="kpi-head">
            <span className="kpi-label">
              <span
                className={`kpi-dot ${serving && live.state === "reading" ? "pulse" : ""}`}
                style={{ background: "var(--teal-bright)", color: "var(--teal-bright)" }}
              />
              {t("ov.prefill")}
            </span>
            {bestPre ? (
              <span className="kpi-peak-tag tabular">
                {zh ? `峰值 ${fmtNum(bestPre, 0)}` : `Peak ${fmtNum(bestPre, 0)}`}
              </span>
            ) : null}
          </div>
          <div className="kpi-value" style={pre !== null ? { color: "var(--teal-text)" } : undefined}>
            {pre !== null ? `${preApprox ? "~" : ""}${fmtNum(pre, 0)} tok/s` : "–"}
          </div>
          <div className="kpi-visual-foot">
            <Sparkline
              compact
              showHover
              unit="tok/s"
              data={show ? preHist : []}
              color="var(--teal)"
              height={44}
              live={serving && live.state === "reading"}
              emptyText={zh ? "等待预填采样 · 60s" : "Awaiting prefill · 60s"}
            />
          </div>
        </div>

        <div className="kpi-card kpi-card-rich">
          <div className="kpi-head">
            <span className="kpi-label">
              <span className="kpi-dot" style={{ background: "var(--indigo)" }} />
              {t("ov.ctxLen")}
            </span>
            <span className="kpi-peak-tag tabular">
              {activeSlots} / {totalSlots} ·{" "}
              {live.state === "generating"
                ? t("top.generating")
                : live.state === "reading"
                ? t("top.reading")
                : serving
                ? zh
                  ? "空闲"
                  : "Idle"
                : zh
                ? "待机"
                : "Off"}
            </span>
          </div>
          <div className="kpi-value">
            {ctxSlot ? `${fmtKt(ctxSlot)}${totalSlots > 1 ? ` × ${totalSlots}` : ""}` : "–"}
          </div>
          <div className="kpi-sub">
            {ctxCeil && ctxSlot && ctxCeil > ctxSlot
              ? zh
                ? `弹性 KV 上限 ${fmtKt(ctxCeil)}`
                : `Elastic KV up to ${fmtKt(ctxCeil)}`
              : ctxCeil && ctxSlot && serving
              ? zh
                ? "已达弹性 KV 上限"
                : "At elastic ceiling"
              : zh
              ? "槽位上下文实时水位"
              : "Live slot context load"}
          </div>
          <div className="kpi-visual-foot" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <MeterBar
              frac={kvLoadFrac}
              color="var(--indigo)"
              height={6}
              active={serving && activeSlots > 0}
            />
            <div className="row-between" style={{ fontSize: 10.5, color: "var(--text-tertiary)" }}>
              <span>{maxKvFrac > 0.01 ? (zh ? "峰值 KV 占用" : "Peak KV") : zh ? "并发活跃率" : "Slot Load"}</span>
              <span className="mono tabular">{Math.round(kvLoadFrac * 100)}%</span>
            </div>
          </div>
        </div>

        {(() => {
          const totalCost = savings.total_cost ?? savings.week_cost ?? 0;
          const totalReqs = savings.total_reqs ?? savings.week_reqs ?? 0;
          const hasToday = savings.today_reqs > 0;
          const showAllTimePrimary = !hasToday && totalCost > 0;
          return (
            <div
              className="kpi-card kpi-card-rich clickable"
              role="button"
              tabIndex={0}
              onClick={() => navigate("svc")}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate("svc");
                }
              }}
            >
              <div className="kpi-head">
                <span className="kpi-label">
                  <span className="kpi-dot" style={{ background: "var(--green-bright)" }} />
                  {showAllTimePrimary ? (zh ? "累计节省" : "All-Time Saved") : t("ov.todaySave")}
                </span>
                <span className="kpi-action">{zh ? "账单 →" : "Details →"}</span>
              </div>
              <div
                className="kpi-value"
                style={hasToday || showAllTimePrimary ? { color: "var(--green-text)" } : undefined}
              >
                {hasToday
                  ? `¥${fmtNum(savings.today_cost, 2)}`
                  : showAllTimePrimary
                  ? `¥${fmtNum(totalCost, 2)}`
                  : "–"}
              </div>
              <div className="kpi-sub">
                {hasToday
                  ? totalCost > savings.today_cost
                    ? zh
                      ? `今日 ${savings.today_reqs} 次 · 累计 ¥${fmtNum(totalCost, 2)}`
                      : `${savings.today_reqs} today · Total ¥${fmtNum(totalCost, 2)}`
                    : `${t("ov.reqsToday")} ${savings.today_reqs}`
                  : showAllTimePrimary
                  ? zh
                    ? `今日暂无 · 累计 ${totalReqs.toLocaleString()} 次`
                    : `0 today · ${totalReqs.toLocaleString()} all-time`
                  : zh
                  ? "今日暂无请求"
                  : "No requests today"}
              </div>
              <div className="kpi-visual-foot">
                <div className="kpi-mini-bars" aria-label={zh ? "近 7 日节省微图" : "7-day savings"}>
                  {miniBars.map((d, idx) => {
                    const hPct = d.cost > 0 ? Math.max(14, Math.round((d.cost / miniBarMax) * 100)) : 10;
                    return (
                      <div
                        key={d.date || idx}
                        className={`kpi-mini-bar ${d.cost > 0 ? "" : "zero"}`}
                        style={{ height: `${hPct}%` }}
                        title={`${d.date || d.label}: ¥${fmtNum(d.cost || 0, 2)} (${d.reqs || 0}${zh ? " 次" : " req"})`}
                      />
                    );
                  })}
                </div>
              </div>
            </div>
          );
        })()}
      </div>

      {/* 2. MoE Expert Placement — Hardware-Aware Liquid Flow 4.0 */}
      <Card
        title={t("ov.expertsTitle")}
        subtitle={
          stale
            ? `${t("ov.expertsSub")} · ${zh ? "上一轮快照" : "Last run"}`
            : t("ov.expertsSub")
        }
        right={expertSummaryRight}
      >
        {hasMap ? (
          <ExpertHexMap
            tier={tier}
            routed={routed}
            totalExperts={totalExperts}
            lang={settings.lang}
            theme={settings.theme}
            telemetry={{
              state: serving ? String(live.state || "ready") : "idle",
              tokS: dec,
              prefillTokS: pre,
              hitRates: liveHitRates,
              lookupsS: totalLookupsS,
              spillBytes: eng.spill?.bytes ?? null,
              hardware: {
                gpuCount: gpus.length,
                primaryGpuName: gpus[0]?.name || "",
                vramTotalBytes: gpus[0]?.mem_total ?? null,
                peerGpuName: gpus[1]?.name || "",
                pcieLabel: gpus[0]?.pcie_gen
                  ? `PCIe Gen${gpus[0].pcie_gen} x${gpus[0].pcie_width || 16}`
                  : "",
                ramTotalBytes,
                ramUsedBytes,
              },
            }}
          />
        ) : hasRate ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <SegBar
              height={11}
              segments={[
                { frac: vFrac, color: "#10B981" },
                { frac: pFrac, color: "#1E88F5" },
                { frac: cFrac, color: "#E88B14" },
                { frac: sFrac, color: "#8B5CF6" },
              ]}
            />
            <div className="legend-row">
              <span>
                <span className="legend-dot" style={{ background: "#10B981" }} />
                {t("ov.tier.vram")} {Math.round(vFrac * 100)}%
              </span>
              {gpus.length >= 2 || pFrac > 0.005 ? (
                <span>
                  <span className="legend-dot" style={{ background: "#1E88F5" }} />
                  {t("ov.tier.peer")} {Math.round(pFrac * 100)}%
                </span>
              ) : null}
              <span>
                <span className="legend-dot" style={{ background: "#E88B14" }} />
                {t("ov.tier.ram")} {Math.round(cFrac * 100)}%
              </span>
              <span>
                <span className="legend-dot" style={{ background: "#8B5CF6" }} />
                {zh ? "固态盘" : "SSD"} {Math.round(sFrac * 100)}%
              </span>
            </div>
          </div>
        ) : (
          <div
            className="row-between"
            style={{
              padding: "13px 15px",
              borderRadius: 10,
              background: "var(--bg-subtle)",
              border: "1px solid var(--border-hairline)",
              gap: 14,
              flexWrap: "wrap",
            }}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>
                {!connected
                  ? zh
                    ? "启动引擎并加载 MoE 模型后，此处实时展示各层专家的显存 / 内存 / 固态盘去向"
                    : "Start the engine and load a MoE model to inspect live expert placement across VRAM, RAM, and SSD"
                  : !serving
                  ? zh
                    ? "未加载模型，加载后将展示各层专家驻留分布"
                    : "No model loaded — load a model to inspect expert placement"
                  : zh
                  ? "模型已就绪，发送一条请求后展示实时专家分布"
                  : "Model ready — send a request to display live expert placement"}
              </div>
              <div className="legend-row" style={{ fontSize: 12 }}>
                <span>
                  <span className="legend-dot" style={{ background: "#10B981" }} />
                  {t("ov.tier.vram")}
                </span>
                {gpus.length >= 2 && (
                  <span>
                    <span className="legend-dot" style={{ background: "#1E88F5" }} />
                    {t("ov.tier.peer")}
                  </span>
                )}
                <span>
                  <span className="legend-dot" style={{ background: "#E88B14" }} />
                  {t("ov.tier.ram")}
                </span>
                <span>
                  <span className="legend-dot" style={{ background: "#8B5CF6" }} />
                  {zh ? "固态盘" : "SSD"}
                </span>
              </div>
            </div>
            {connected && (
              <div className="row-gap">
                {!serving ? (
                  <button type="button" className="btn btn-sm btn-secondary" onClick={() => navigate("models")}>
                    {zh ? "前往模型页加载 →" : "Go to Models →"}
                  </button>
                ) : (
                  <button type="button" className="btn btn-sm btn-secondary" onClick={() => navigate("chat")}>
                    {zh ? "前往对话页测试 →" : "Open Chat →"}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
};
