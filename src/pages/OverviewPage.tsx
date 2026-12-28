import React from "react";
import { ExpertHexMap, Sparkline } from "../components/Charts";
import { Card, Chip, MetricWell } from "../components/Ui";
import { fmtKt, fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";

export const OverviewPage: React.FC = () => {
  const { connected, snapshot, lastSnapshot, savings, settings, navigate, t } = useApp();
  const M = snapshot || lastSnapshot;
  const stale = !snapshot && Boolean(lastSnapshot);
  const live = M?.live || {};
  const best = M?.best || {};
  const eng = M?.engine || {};
  const totals = M?.totals || {};
  const hist = M?.history || {};
  const em = M?.experts_map || {};
  const tier = em.tier || [];
  const routed = em.routed || [];

  const vramCnt = tier.filter((x) => x === 0).length;
  const peerCnt = tier.filter((x) => x === 1).length;
  const ramCnt = tier.filter((x) => x === 2).length;
  const hotCnt = routed.filter(Boolean).length;

  const activeSlots = live.slots?.active ?? (M?.slots || []).filter((s) => s.is_processing).length;
  const totalSlots = live.slots?.total ?? eng.batch_slots ?? settings.slots;
  const loadedModel =
    (M?.models || []).find((m) => m.status?.value === "loaded")?.id || eng.model || "";

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("ov.title")}</h1>
          <div className="page-sub">{t("ov.sub")}</div>
        </div>
        <div className="row-gap">
          {stale && (
            <Chip tone="orange">{settings.lang === "zh" ? "显示上一轮运行数据" : "Showing last run"}</Chip>
          )}
          {loadedModel && <Chip tone="blue">{modelDisplay(loadedModel)}</Chip>}
        </div>
      </div>

      {!connected && !M && (
        <Card>
          <div className="empty-state">{t("common.offline")}</div>
        </Card>
      )}

      <Card
        title={settings.lang === "zh" ? "运行状态" : "Live Status"}
        right={
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => navigate("svc")}>
            {settings.lang === "zh" ? "查看服务与账单 →" : "Service & Savings →"}
          </button>
        }
      >
        <div className="metric-grid">
          <MetricWell
            label={t("ov.decode")}
            value={live.tok_s ? `${fmtNum(live.tok_s, 1)} tok/s` : "–"}
            sub={best.tok_s ? `${t("ov.best")} ${fmtNum(best.tok_s, 1)} tok/s` : "–"}
            accent="var(--accent-text)"
          />
          <MetricWell
            label={t("ov.prefill")}
            value={live.prefill_tok_s ? `${fmtNum(live.prefill_tok_s, 0)} tok/s` : "–"}
            sub={best.prefill_tok_s ? `${t("ov.best")} ${fmtNum(best.prefill_tok_s, 0)} tok/s` : "–"}
            accent="var(--teal-text)"
          />
          <MetricWell
            label={t("ov.activeSlots")}
            value={`${activeSlots} / ${totalSlots}`}
            sub={
              live.state === "generating"
                ? t("top.generating")
                : live.state === "reading"
                ? t("top.reading")
                : settings.lang === "zh"
                ? "空闲待命"
                : "Idle"
            }
          />
          <MetricWell
            label={t("ov.todaySave")}
            value={`¥${fmtNum(savings.today_cost, 2)}`}
            sub={`${t("ov.reqsToday")} ${savings.today_reqs}`}
            accent="var(--green-text)"
          />
        </div>
      </Card>

      <div className="grid-2">
        <Card title={t("ov.trendTitle")} subtitle={t("ov.trendSub")}>
          <div className="chart-box">
            <div className="row-between">
              <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("ov.decode")}
              </span>
              <span className="tabular" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--accent-text)" }}>
                {live.tok_s ? `${fmtNum(live.tok_s, 1)} tok/s` : "–"}
              </span>
            </div>
            <Sparkline
              data={hist.tok_s || []}
              color="var(--accent)"
              height={78}
              emptyText={settings.lang === "zh" ? "等待采样数据…" : "Waiting for samples…"}
            />

            <div className="row-between" style={{ marginTop: 8 }}>
              <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("ov.prefill")}
              </span>
              <span className="tabular" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--teal-text)" }}>
                {live.prefill_tok_s ? `${fmtNum(live.prefill_tok_s, 0)} tok/s` : "–"}
              </span>
            </div>
            <Sparkline
              data={hist.prefill_tok_s_mean || []}
              color="var(--teal)"
              height={78}
              emptyText={settings.lang === "zh" ? "等待采样数据…" : "Waiting for samples…"}
            />
          </div>
        </Card>

        <Card title={t("ov.totalsTitle")}>
          <div className="kv-list">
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
              <span className="kv-k">{t("ov.ctxLen")}</span>
              <span className="kv-v tabular">
                {eng.context_length || eng.n_ctx
                  ? `${Number(eng.context_length || eng.n_ctx).toLocaleString()} tok`
                  : "–"}
              </span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{settings.lang === "zh" ? "近 7 日累计节省" : "7-Day API Savings"}</span>
              <span className="kv-v tabular" style={{ color: "var(--green-text)" }}>
                ¥{fmtNum(savings.week_cost, 2)} ({savings.week_reqs}{" "}
                {settings.lang === "zh" ? "次请求" : "reqs"})
              </span>
            </div>
          </div>
        </Card>
      </div>

      {tier.length > 0 && (
        <Card
          title={t("ov.expertsTitle")}
          subtitle={t("ov.expertsSub")}
          right={
            <div className="legend-row">
              <span>
                <span className="legend-dot" style={{ background: "var(--green-bright)" }} />
                {t("ov.tier.vram")} {vramCnt}
              </span>
              {peerCnt > 0 && (
                <span>
                  <span className="legend-dot" style={{ background: "var(--accent)" }} />
                  {t("ov.tier.peer")} {peerCnt}
                </span>
              )}
              <span>
                <span className="legend-dot" style={{ background: "var(--orange-bright)" }} />
                {t("ov.tier.ram")} {ramCnt}
              </span>
              <span>
                <span className="legend-dot" style={{ background: "var(--text-primary)" }} />
                {t("ov.tier.hot")} {hotCnt}
              </span>
            </div>
          }
        >
          <ExpertHexMap tier={tier} routed={routed} />
        </Card>
      )}
    </div>
  );
};
