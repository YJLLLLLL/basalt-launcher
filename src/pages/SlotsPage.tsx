import React from "react";
import { BarChart } from "../components/Charts";
import { Card, Chip, MeterBar, SegBar } from "../components/Ui";
import { fmtKt, fmtNum } from "../lib/format";
import { useApp } from "../lib/store";

export const SlotsPage: React.FC = () => {
  const { snapshot, lastSnapshot, hw, settings, patchSettings, t } = useApp();
  const M = snapshot || lastSnapshot;
  const slots = M?.slots || [];
  const engTotal = M?.live?.slots?.total || M?.engine?.batch_slots || slots.length;
  const want = Math.max(settings.slots, engTotal, slots.length);
  const gpusCount = (M?.hardware?.gpus?.length ? M.hardware.gpus.length : hw?.data?.gpus?.length) || 1;
  const tierArr = Array.isArray(M?.experts_map?.tier) ? M!.experts_map!.tier! : [];
  const tierCounts = [0, 0, 0, 0];
  for (const tv of tierArr) {
    if (tv >= 0 && tv <= 3) tierCounts[tv]++;
  }
  const cpuIsSsd = tierCounts[2] === 0 && tierCounts[3] > 0;

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("slots.title")}</h1>
          <div className="page-sub">{t("slots.sub")}</div>
        </div>
      </div>

      <Card>
        <div className="row-between" style={{ gap: 20 }}>
          <div style={{ minWidth: 160 }}>
            <div className="setting-name">{t("slots.target")}</div>
            <div className="setting-desc">
              {settings.lang === "zh"
                ? `引擎当前上报 ${engTotal} 个槽位`
                : `Engine reports ${engTotal} slot(s)`}
            </div>
          </div>
          <div style={{ flex: 1, maxWidth: 340, display: "flex", alignItems: "center", gap: 14 }}>
            <input
              type="range"
              className="slider"
              min={1}
              max={32}
              value={settings.slots}
              onChange={(e) => patchSettings({ slots: Number(e.target.value) })}
            />
            <span className="tabular" style={{ fontSize: 16, fontWeight: 700, minWidth: 30, textAlign: "right" }}>
              {settings.slots}
            </span>
          </div>
        </div>
      </Card>

      <div className="slots-grid">
        {Array.from({ length: want }, (_, i) => {
          const s = slots[i];
          if (!s) {
            return (
              <Card
                key={i}
                className="slot-card slot-card-compact"
                title={settings.lang === "zh" ? `槽位 #${i}` : `Slot #${i}`}
                right={<Chip tone="gray">{t("slots.absent")}</Chip>}
              >
                <div style={{ color: "var(--text-secondary)", fontSize: 12.5 }}>
                  {settings.lang === "zh"
                    ? "引擎尚未分配该并发槽位，可在引擎配置中调大 max-running。"
                    : "Not allocated by engine. Increase max-running in engine config to enable."}
                </div>
              </Card>
            );
          }

          const busy = Boolean(s.is_processing);
          const stale = !busy && Boolean(s.ctx_used || s.drafts_offered || s.generated);
          const nctx = s.n_ctx || 1;
          const used = s.ctx_used || 0;
          const hit = s.hit;
          const doff = s.drafts_offered || 0;
          const dacc = s.drafts_accepted || 0;
          const ap = s.accept_pos || [];

          if (!busy && !stale) {
            return (
              <Card
                key={s.id ?? i}
                className="slot-card slot-card-compact"
                title={settings.lang === "zh" ? `槽位 #${s.id ?? i}` : `Slot #${s.id ?? i}`}
                right={<Chip tone="gray">{t("slots.idle")}</Chip>}
              >
                <div className="kv-row" style={{ fontSize: 12.5 }}>
                  <span className="kv-k">{t("slots.ctx")}</span>
                  <span className="kv-v tabular">0 / {fmtKt(nctx)} · 0%</span>
                </div>
              </Card>
            );
          }

          return (
            <Card
              key={s.id ?? i}
              className={`slot-card ${busy ? "slot-card-active" : ""}`}
              title={settings.lang === "zh" ? `槽位 #${s.id ?? i}` : `Slot #${s.id ?? i}`}
              right={
                <div className="row-gap" style={{ gap: 8 }}>
                  {s.path && (
                    <span className="mono" style={{ fontSize: 11.5, color: "var(--accent-text)" }}>
                      {s.path.replace("/v1/", "")}
                    </span>
                  )}
                  {s.tok_s ? <strong className="tabular">{fmtNum(s.tok_s, 1)} tok/s</strong> : null}
                  {busy && (
                    <span className="typing-dots" style={{ color: "var(--green-bright)" }} aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </span>
                  )}
                  <Chip tone={busy ? "green" : stale ? "blue" : "gray"}>
                    {busy ? t("slots.busy") : stale ? t("slots.kept") : t("slots.idle")}
                  </Chip>
                </div>
              }
            >
              <div className="kv-list">
                <div>
                  <div className="kv-row" style={{ marginBottom: 6 }}>
                    <span className="kv-k">{t("slots.ctx")}</span>
                    <span className="kv-v tabular">
                      {fmtKt(used)} / {fmtKt(nctx)} · {Math.round((used / nctx) * 100)}%
                    </span>
                  </div>
                  <MeterBar frac={used / nctx} color="var(--accent)" height={7} active={busy} />
                </div>

                <div>
                  <div className="kv-row" style={{ marginBottom: 6 }}>
                    <span className="kv-k">{t("slots.lookups")}</span>
                    <span className="kv-v tabular">
                      {hit
                        ? (() => {
                            const showPeer = gpusCount >= 2 || (hit.peer || 0) > 0.005;
                            const parts = [`${t("ov.tier.vram")} ${Math.round((hit.vram || 0) * 100)}%`];
                            if (showPeer) {
                              parts.push(`${t("ov.tier.peer")} ${Math.round((hit.peer || 0) * 100)}%`);
                            }
                            parts.push(
                              `${cpuIsSsd ? (settings.lang === "zh" ? "固态盘" : "SSD") : t("ov.tier.ram")} ${Math.round(
                                (hit.cpu || 0) * 100
                              )}%`
                            );
                            if (hit.lookups_s) parts.push(`${hit.lookups_s}/s`);
                            return parts.join(" · ");
                          })()
                        : settings.lang === "zh"
                        ? "尚无专家查找记录"
                        : "No lookups yet"}
                    </span>
                  </div>
                  {hit ? (
                    <SegBar
                      segments={[
                        { frac: hit.vram || 0, color: "var(--green-bright)" },
                        ...(gpusCount >= 2 || (hit.peer || 0) > 0.005
                          ? [{ frac: hit.peer || 0, color: "var(--accent)" }]
                          : []),
                        { frac: hit.cpu || 0, color: cpuIsSsd ? "#8B5CF6" : "var(--orange-bright)" },
                      ]}
                    />
                  ) : (
                    <MeterBar frac={0} color="var(--track-bg)" />
                  )}
                </div>

                <div className="kv-row">
                  <span className="kv-k">{t("slots.drafts")}</span>
                  <span className="kv-v tabular">
                    {doff > 0
                      ? `${dacc} / ${doff} (${Math.round((dacc / doff) * 100)}%)${
                          s.draft_len ? ` · avg ${fmtNum(s.draft_len, 1)}` : ""
                        }`
                      : settings.lang === "zh"
                      ? "未触发草稿"
                      : "No drafts"}
                  </span>
                </div>

                <div className="kv-row">
                  <span className="kv-k">{t("slots.output")}</span>
                  <span className="kv-v tabular">
                    {fmtKt(s.generated || 0)} tok
                    {s.ttft_s !== undefined && s.ttft_s !== null ? ` · TTFT ${fmtNum(s.ttft_s, 2)}s` : ""}
                    {s.prompt_ms !== undefined && s.prompt_ms !== null ? ` · Prompt ${Math.round(s.prompt_ms)}ms` : ""}
                  </span>
                </div>

                {ap.length > 0 && (
                  <div style={{ marginTop: 8, paddingTop: 10, borderTop: "1px solid var(--border-hairline)" }}>
                    <div style={{ fontSize: 12, fontWeight: 650, color: "var(--text-secondary)", marginBottom: 4 }}>
                      {t("slots.acceptTitle")}
                    </div>
                    <BarChart
                      color="var(--teal)"
                      height={104}
                      items={ap.map((a, idx) => ({
                        label: `#${idx + 1}`,
                        value: Math.max(0, a),
                        display: `${Math.round(a * 100)}%`,
                      }))}
                    />
                  </div>
                )}
              </div>
            </Card>
          );
        })}
      </div>
    </div>
  );
};
