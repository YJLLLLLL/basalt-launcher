import React, { useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, Segmented } from "../components/Ui";
import { fmtKt, fmtNum, fmtTime } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

export const RequestsPage: React.FC = () => {
  const { monitor, settings, toast, t } = useApp();
  const [view, setView] = useState<"records" | "metrics">("records");
  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [detailTab, setDetailTab] = useState<"input" | "response" | "raw">("response");
  const [metricsText, setMetricsText] = useState("");
  const [loadingMetrics, setLoadingMetrics] = useState(false);

  const rows = monitor?.requests || [];

  const fetchDetail = async (id: string) => {
    setSelectedId(id);
    try {
      const res = await invokeCmd<Record<string, unknown>>("api_get", {
        path: `/api/monitor?id=${encodeURIComponent(id)}`,
      });
      setDetail(res);
    } catch (e) {
      setDetail({ error: String(e) });
    }
  };

  const fetchMetrics = async () => {
    setLoadingMetrics(true);
    try {
      const txt = await invokeCmd<string>("api_get_text", { path: "/metrics" });
      setMetricsText(typeof txt === "string" ? txt : JSON.stringify(txt, null, 2));
    } catch (e) {
      toast(String(e));
    } finally {
      setLoadingMetrics(false);
    }
  };

  useEffect(() => {
    if (view === "metrics") fetchMetrics();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("req.title")}</h1>
          <div className="page-sub">{t("req.sub")}</div>
        </div>
        <Segmented
          value={view}
          onChange={setView}
          options={[
            { key: "records", label: settings.lang === "zh" ? "请求明细" : "Records" },
            { key: "metrics", label: "Prometheus /metrics" },
          ]}
        />
      </div>

      {view === "metrics" ? (
        <Card
          title="Prometheus /metrics"
          right={
            <button type="button" className="btn btn-sm btn-secondary" onClick={fetchMetrics} disabled={loadingMetrics}>
              <Icon name="refresh" size={14} />
              {t("common.refresh")}
            </button>
          }
        >
          <pre className="code-block" style={{ maxHeight: 540, overflowY: "auto" }}>
            {metricsText || (loadingMetrics ? t("common.loading") : "–")}
          </pre>
        </Card>
      ) : (
        <>
          <Card
            title={
              settings.lang === "zh"
                ? `最近请求 (${rows.length}${monitor?.capacity ? ` / ${monitor.capacity}` : ""})`
                : `Recent Requests (${rows.length})`
            }
          >
            {rows.length === 0 ? (
              <div className="empty-state">
                {settings.lang === "zh" ? "暂无请求记录" : "No requests recorded yet"}
              </div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>{settings.lang === "zh" ? "时间" : "Time"}</th>
                      <th>{settings.lang === "zh" ? "接口" : "Path"}</th>
                      <th>{settings.lang === "zh" ? "状态" : "State"}</th>
                      <th>{settings.lang === "zh" ? "输入" : "Prompt"}</th>
                      <th>{settings.lang === "zh" ? "缓存" : "Cache"}</th>
                      <th>{settings.lang === "zh" ? "输出" : "Output"}</th>
                      <th>tok/s</th>
                      <th>TTFT</th>
                      <th>{settings.lang === "zh" ? "耗时" : "Wall"}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => {
                      const id = String(r.id);
                      const u = r.usage || {};
                      const tm = r.timings || {};
                      const prompt = u.prompt_tokens || u.input_tokens || tm.prompt_n;
                      const cached = tm.cache_n ?? u.prompt_tokens_details?.cached_tokens;
                      const outTok = u.completion_tokens || u.output_tokens || tm.predicted_n;
                      const isSel = selectedId === id;
                      return (
                        <tr
                          key={id}
                          className={`clickable ${isSel ? "selected" : ""}`}
                          onClick={() => fetchDetail(id)}
                        >
                          <td className="mono">{fmtTime(r.started_at)}</td>
                          <td className="mono">{(r.path || "").replace("/v1/", "")}</td>
                          <td>
                            <Chip tone={r.state === "completed" ? "green" : r.state === "running" ? "blue" : "orange"}>
                              {r.state || "–"}
                            </Chip>
                          </td>
                          <td>{fmtKt(prompt)}</td>
                          <td>{cached !== undefined ? fmtKt(cached) : "–"}</td>
                          <td>{fmtKt(outTok)}</td>
                          <td>{tm.predicted_per_second ? fmtNum(tm.predicted_per_second, 1) : "–"}</td>
                          <td>{r.first_token_s !== undefined ? `${fmtNum(r.first_token_s, 2)}s` : "–"}</td>
                          <td>{r.wallclock_s !== undefined ? `${fmtNum(r.wallclock_s, 1)}s` : "–"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {selectedId && (
            <Card
              title={`Request #${selectedId}`}
              right={
                <Segmented
                  small
                  value={detailTab}
                  onChange={setDetailTab}
                  options={[
                    { key: "response", label: settings.lang === "zh" ? "响应" : "Response" },
                    { key: "input", label: settings.lang === "zh" ? "请求体" : "Input" },
                    { key: "raw", label: "JSON" },
                  ]}
                />
              }
            >
              <pre className="code-block" style={{ maxHeight: 340, overflowY: "auto" }}>
                {!detail
                  ? t("common.loading")
                  : detailTab === "raw"
                  ? JSON.stringify(detail, null, 2)
                  : detailTab === "input"
                  ? String(detail.input ?? JSON.stringify(detail, null, 2))
                  : String(detail.response ?? JSON.stringify(detail, null, 2))}
              </pre>
            </Card>
          )}
        </>
      )}
    </div>
  );
};
