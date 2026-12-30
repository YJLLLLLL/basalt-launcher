import React from "react";
import { ExpertHexMap, Sparkline } from "../components/Charts";
import { Icon } from "../components/Icons";
import { Card, Chip, SegBar } from "../components/Ui";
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
  const totals = M?.totals || {};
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
  const sparkEmpty = (hasVal: boolean) => {
    if (!show) return zh ? "未加载模型 · 加载后展示 60 秒速度曲线" : "Load a model to record 60s throughput";
    if (hasVal) return zh ? "近 60 秒无新采样 · 当前速率见右上" : "Idle over last 60s · last rate above";
    return zh ? "尚无请求 · 发送一条请求后显示速度曲线" : "Waiting for requests to plot throughput";
  };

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

      {/* 1. Standalone 4-Column Bento KPI Cards (Zero Card-in-Card Nesting) */}
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-head">
            <span className="kpi-label">
              <span
                className={`kpi-dot ${serving && live.state === "generating" ? "pulse" : ""}`}
                style={{ background: "var(--accent)", color: "var(--accent)" }}
              />
              {t("ov.decode")}
            </span>
          </div>
          <div className="kpi-value" style={dec !== null ? { color: "var(--accent-text)" } : undefined}>
            {dec !== null ? `${fmtNum(dec, 1)} tok/s` : "–"}
          </div>
          <div className="kpi-sub">
            {bestDec ? `${t("ov.best")} ${fmtNum(bestDec, 1)} tok/s` : show ? (zh ? "尚无生成样本" : "No decode yet") : zh ? "等待引擎运行" : "Awaiting engine"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-head">
            <span className="kpi-label">
              <span
                className={`kpi-dot ${serving && live.state === "reading" ? "pulse" : ""}`}
                style={{ background: "var(--teal-bright)", color: "var(--teal-bright)" }}
              />
              {t("ov.prefill")}
            </span>
          </div>
          <div className="kpi-value" style={pre !== null ? { color: "var(--teal-text)" } : undefined}>
            {pre !== null ? `${preApprox ? "~" : ""}${fmtNum(pre, 0)} tok/s` : "–"}
          </div>
          <div className="kpi-sub">
            {bestPre ? `${t("ov.best")} ${fmtNum(bestPre, 0)} tok/s` : show ? (zh ? "尚无预填样本" : "No prefill yet") : zh ? "等待引擎运行" : "Awaiting engine"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-head">
            <span className="kpi-label">
              <span className="kpi-dot" style={{ background: "var(--indigo)" }} />
              {t("ov.ctxLen")}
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
              : `${t("ov.activeSlots")} ${activeSlots} / ${totalSlots}`}
          </div>
        </div>

        {(() => {
          const totalCost = savings.total_cost ?? savings.week_cost ?? 0;
          const totalReqs = savings.total_reqs ?? savings.week_reqs ?? 0;
          const hasToday = savings.today_reqs > 0;
          const showAllTimePrimary = !hasToday && totalCost > 0;
          return (
            <div
              className="kpi-card clickable"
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
                    ? `今日暂无 · 历史累计 ${totalReqs.toLocaleString()} 次`
                    : `0 today · ${totalReqs.toLocaleString()} all-time`
                  : zh
                  ? "今日暂无请求"
                  : "No requests today"}
              </div>
            </div>
          );
        })()}
      </div>

      {/* 2. MoE Expert Placement — ALWAYS VISIBLE before & after running engine */}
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
              <span>
                <span className="legend-dot" style={{ background: "#1E88F5" }} />
                {t("ov.tier.peer")} {Math.round(pFrac * 100)}%
              </span>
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
                <span>
                  <span className="legend-dot" style={{ background: "#1E88F5" }} />
                  {t("ov.tier.peer")}
                </span>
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

      {/* 3. Throughput Trends & Session Totals */}
      <div className="grid-2">
        <Card
          title={t("ov.trendTitle")}
          subtitle={stale ? `${t("ov.trendSub")} · ${zh ? "上一轮" : "Last run"}` : t("ov.trendSub")}
        >
          <div className="chart-box">
            <div className="row-between">
              <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("ov.decode")}
              </span>
              <span className="tabular" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--accent-text)" }}>
                {dec !== null ? `${fmtNum(dec, 1)} tok/s` : "–"}
              </span>
            </div>
            <Sparkline
              data={show ? decHist : []}
              color="var(--accent)"
              height={76}
              live={serving}
              emptyText={sparkEmpty(dec !== null)}
            />

            <div className="row-between" style={{ marginTop: 8 }}>
              <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("ov.prefill")}
              </span>
              <span className="tabular" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--teal-text)" }}>
                {pre !== null ? `${preApprox ? "~" : ""}${fmtNum(pre, 0)} tok/s` : "–"}
              </span>
            </div>
            <Sparkline
              data={show ? preHist : []}
              color="var(--teal)"
              height={76}
              live={serving}
              emptyText={sparkEmpty(pre !== null)}
            />
          </div>
        </Card>

        <Card title={t("ov.totalsTitle")}>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-k">{t("ov.activeSlots")}</span>
              <span className="kv-v tabular">
                {activeSlots} / {totalSlots} ·{" "}
                {live.state === "generating"
                  ? t("top.generating")
                  : live.state === "reading"
                  ? t("top.reading")
                  : serving
                  ? zh
                    ? "空闲待命"
                    : "Idle"
                  : zh
                  ? "未服务"
                  : "Inactive"}
              </span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{t("ov.totalReqs")}</span>
              <span className="kv-v tabular">{totals.requests ?? 0}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{t("ov.totalIn")}</span>
              <span className="kv-v tabular">{fmtKt(totals.prompt_tokens ?? 0)}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{t("ov.totalOut")}</span>
              <span className="kv-v tabular">{fmtKt(totals.generated_tokens ?? 0)}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "历史累计节省" : "All-Time API Savings"}</span>
              <span className="kv-v tabular" style={{ color: "var(--green-text)" }}>
                ¥{fmtNum(savings.total_cost ?? savings.week_cost, 2)} (
                {(savings.total_reqs ?? savings.week_reqs).toLocaleString()} {zh ? "次请求" : "reqs"})
              </span>
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
};
