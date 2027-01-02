import React from "react";
import { RingGauge, Sparkline } from "../components/Charts";
import { Card, MeterBar } from "../components/Ui";
import { fmtGiB, fmtNum } from "../lib/format";
import { useApp } from "../lib/store";

export const HardwarePage: React.FC = () => {
  const { hw, snapshot, settings, t } = useApp();
  const localData = hw?.data;
  const engHw = snapshot?.hardware;

  const gpus = engHw?.gpus?.length ? engHw.gpus : localData?.gpus || [];
  const cpuPct = engHw?.cpu ?? localData?.cpu ?? null;
  const ramUsed = engHw?.ram_used ?? localData?.ram_used ?? 0;
  const ramTotal = engHw?.ram_total ?? localData?.ram_total ?? 1;
  const cpuName = snapshot?.hardware_static?.cpu_name || localData?.cpu_name || "CPU";
  const cores = snapshot?.hardware_static?.cores || localData?.cores;
  const threads = snapshot?.hardware_static?.threads || localData?.threads;
  const disks = localData?.disks || [];
  const cpuHist = hw?.other?.cpu || [];
  const ramHist = (hw?.other?.ram || []).map((v) => v * 100);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("hw.title")}</h1>
          <div className="page-sub">{t("hw.sub")}</div>
        </div>
      </div>

      {gpus.length > 0 ? (
        gpus.map((g) => {
          const used = g.mem_used || 0;
          const total = g.mem_total || 1;
          const pwrFrac =
            g.power !== null && g.power !== undefined && g.power_limit
              ? g.power / g.power_limit
              : 0;
          return (
            <Card
              key={g.index}
              title={g.name || `GPU ${g.index}`}
              subtitle={[
                g.driver ? `Driver ${g.driver}` : "",
                g.pcie_gen ? `PCIe Gen${g.pcie_gen} x${g.pcie_width || "?"}` : "",
                g.sm_clock ? `SM ${g.sm_clock} MHz` : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            >
              <div className="ring-grid">
                <RingGauge
                  pct={used / total}
                  valueText={`${Math.round((used / total) * 100)}%`}
                  label={t("hw.vram")}
                  sub={`${fmtGiB(used)} / ${fmtGiB(total)}`}
                  color="var(--green-bright)"
                  warn={used / total >= 0.9}
                />
                <RingGauge
                  pct={(g.util || 0) / 100}
                  valueText={g.util !== null && g.util !== undefined ? `${Math.round(g.util)}%` : "–"}
                  label={t("hw.util")}
                  color="var(--accent)"
                />
                <RingGauge
                  pct={(g.temp || 0) / 100}
                  valueText={g.temp !== null && g.temp !== undefined ? `${Math.round(g.temp)}°C` : "–"}
                  label={t("hw.temp")}
                  color="var(--orange-bright)"
                  warn={Boolean(g.temp !== null && g.temp !== undefined && g.temp >= 78)}
                />
                <RingGauge
                  pct={pwrFrac}
                  valueText={
                    g.power !== null && g.power !== undefined ? `${Math.round(g.power)}W` : "–"
                  }
                  label={t("hw.power")}
                  sub={g.power_limit ? `/ ${Math.round(g.power_limit)} W` : undefined}
                  color="var(--teal)"
                />
              </div>
            </Card>
          );
        })
      ) : (
        <Card title={t("hw.noGpu")} subtitle={t("hw.noGpuSub")}>
          <div style={{ color: "var(--text-secondary)", fontSize: 13 }}>–</div>
        </Card>
      )}

      <Card
        title={t("hw.cpuRam")}
        subtitle={`${cpuName}${cores ? ` · ${cores}C / ${threads || cores}T` : ""}`}
      >
        <div className="kv-list" style={{ gap: 14 }}>
          <div>
            <div className="kv-row" style={{ marginBottom: 6 }}>
              <span className="kv-k">{t("hw.cpu")}</span>
              <span className="kv-v tabular">{cpuPct !== null ? `${fmtNum(cpuPct, 1)}%` : "–"}</span>
            </div>
            <MeterBar frac={(cpuPct || 0) / 100} color="var(--accent)" height={8} />
          </div>

          <div>
            <div className="kv-row" style={{ marginBottom: 6 }}>
              <span className="kv-k">{t("hw.ram")}</span>
              <span className="kv-v tabular">
                {fmtGiB(ramUsed)} / {fmtGiB(ramTotal)} ({Math.round((ramUsed / ramTotal) * 100)}%)
              </span>
            </div>
            <MeterBar frac={ramUsed / ramTotal} color="var(--teal)" height={8} />
          </div>

          {gpus[0] && (
            <div>
              <div className="kv-row" style={{ marginBottom: 6 }}>
                <span className="kv-k">{t("hw.vram")}</span>
                <span className="kv-v tabular">
                  {fmtGiB(gpus[0].mem_used || 0)} / {fmtGiB(gpus[0].mem_total || 1)}
                </span>
              </div>
              <MeterBar
                frac={(gpus[0].mem_used || 0) / (gpus[0].mem_total || 1)}
                color="var(--green-bright)"
                height={8}
                active={Boolean(snapshot?.live?.state === "generating" || snapshot?.live?.state === "reading")}
              />
            </div>
          )}
        </div>

        {(cpuHist.length >= 2 || ramHist.length >= 2) && (
          <div className="grid-2" style={{ marginTop: 16 }}>
            <div className="chart-box">
              <span style={{ fontSize: 12, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("hw.cpu")} · 60s
              </span>
              <Sparkline data={cpuHist} color="var(--accent)" ymax={100} height={58} />
            </div>
            <div className="chart-box">
              <span style={{ fontSize: 12, fontWeight: 650, color: "var(--text-secondary)" }}>
                {t("hw.ram")} · 60s
              </span>
              <Sparkline data={ramHist} color="var(--teal)" ymax={100} height={58} />
            </div>
          </div>
        )}
      </Card>

      {disks.length > 0 && (
        <Card title={t("hw.storage")}>
          <div className="grid-3">
            {disks.slice(0, 6).map((dk) => {
              const used = Math.max(0, dk.total - dk.free);
              const frac = dk.total > 0 ? used / dk.total : 0;
              return (
                <div key={dk.letter} className="metric-well">
                  <div className="row-between" style={{ marginBottom: 6 }}>
                    <strong className="mono">{dk.letter}</strong>
                    <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      {fmtGiB(used)} / {fmtGiB(dk.total)}
                    </span>
                  </div>
                  <MeterBar frac={frac} color={frac > 0.9 ? "var(--red)" : "var(--accent)"} height={7} />
                  <div className="metric-sub" style={{ marginTop: 6 }}>
                    {t("hw.free")}: {fmtGiB(dk.free)} ({settings.lang === "zh" ? "已用" : "Used"}{" "}
                    {Math.round(frac * 100)}%)
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}
    </div>
  );
};
