import React, { useEffect, useMemo, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, Segmented } from "../components/Ui";
import { fmtKt, fmtNum, fmtTime } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface ParsedTurn {
  role: string;
  content: string;
  reasoning?: string;
}

function tryParseJson(v: unknown): any {
  if (typeof v === "string") {
    try {
      return JSON.parse(v);
    } catch {
      return v;
    }
  }
  return v;
}

function flattenContent(c: any): string {
  if (typeof c === "string") return c;
  if (Array.isArray(c)) {
    return c
      .map((part) => {
        if (typeof part === "string") return part;
        if (part?.type === "text") return part.text || "";
        if (part?.type === "image_url") return "[Image]";
        return JSON.stringify(part);
      })
      .join("\n");
  }
  if (c && typeof c === "object") return JSON.stringify(c, null, 2);
  return String(c ?? "");
}

function extractTurns(detail: Record<string, unknown> | null): ParsedTurn[] {
  if (!detail) return [];
  const turns: ParsedTurn[] = [];
  const inp = tryParseJson(detail.input);
  if (inp && typeof inp === "object") {
    if (typeof inp.system === "string" && inp.system) {
      turns.push({ role: "system", content: inp.system });
    }
    if (Array.isArray(inp.messages)) {
      for (const m of inp.messages) {
        turns.push({
          role: String(m?.role || "user"),
          content: flattenContent(m?.content),
        });
      }
    } else if (typeof inp.prompt === "string") {
      turns.push({ role: "user", content: inp.prompt });
    }
  } else if (typeof inp === "string" && inp.trim()) {
    turns.push({ role: "user", content: inp });
  }

  const resp = tryParseJson(detail.response);
  if (resp && typeof resp === "object") {
    const choice = resp.choices?.[0];
    const msg = choice?.message || choice?.delta;
    if (msg) {
      turns.push({
        role: String(msg.role || "assistant"),
        content: flattenContent(msg.content),
        reasoning: msg.reasoning_content || msg.reasoning || undefined,
      });
    } else if (Array.isArray(resp.content)) {
      turns.push({ role: "assistant", content: flattenContent(resp.content) });
    } else if (typeof resp.output_text === "string") {
      turns.push({ role: "assistant", content: resp.output_text });
    }
  } else if (typeof resp === "string" && resp.trim()) {
    turns.push({ role: "assistant", content: resp });
  }

  return turns;
}

export const RequestsPage: React.FC = () => {
  const { monitor, settings, toast, t } = useApp();
  const zh = settings.lang === "zh";
  const [view, setView] = useState<"records" | "metrics">("records");
  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [detailTab, setDetailTab] = useState<"messages" | "response" | "input" | "raw">("messages");
  const [metricsText, setMetricsText] = useState("");
  const [loadingMetrics, setLoadingMetrics] = useState(false);

  const rows = monitor?.requests || [];

  const fetchDetail = async (id: string) => {
    setSelectedId(id);
    setDetail(null);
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

  const parsedTurns = useMemo(() => extractTurns(detail), [detail]);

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
            { key: "records", label: zh ? "请求明细" : "Records" },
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
              zh
                ? `最近请求 (${rows.length}${monitor?.capacity ? ` / ${monitor.capacity}` : ""})`
                : `Recent Requests (${rows.length})`
            }
          >
            {rows.length === 0 ? (
              <div className="empty-state">{zh ? "暂无请求记录" : "No requests recorded yet"}</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>{zh ? "时间" : "Time"}</th>
                      <th>{zh ? "接口" : "Path"}</th>
                      <th>{zh ? "状态" : "State"}</th>
                      <th>{zh ? "输入" : "Prompt"}</th>
                      <th>{zh ? "缓存" : "Cache"}</th>
                      <th>{zh ? "输出" : "Output"}</th>
                      <th>tok/s</th>
                      <th>TTFT</th>
                      <th>{zh ? "耗时" : "Wall"}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => {
                      const id = String(r.id);
                      const u = r.usage || {};
                      const tm = r.timings || {};
                      const prompt = u.prompt_tokens || u.input_tokens || tm.prompt_n;
                      const cached = r.reused ?? tm.cache_n ?? u.prompt_tokens_details?.cached_tokens;
                      const outTok = u.completion_tokens || u.output_tokens || tm.predicted_n;
                      const tps = r.decode_tok_s || tm.predicted_per_second;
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
                          <td>{tps ? fmtNum(tps, 1) : "–"}</td>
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
                    { key: "messages", label: zh ? "对话视图" : "Messages" },
                    { key: "response", label: zh ? "响应" : "Response" },
                    { key: "input", label: zh ? "请求体" : "Input" },
                    { key: "raw", label: "JSON" },
                  ]}
                />
              }
            >
              {!detail ? (
                <div className="empty-state">{t("common.loading")}</div>
              ) : detailTab === "messages" ? (
                parsedTurns.length > 0 ? (
                  <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 420, overflowY: "auto" }}>
                    {parsedTurns.map((turn, idx) => (
                      <div key={idx} className="req-msg-card">
                        <div className="row-between" style={{ marginBottom: 6 }}>
                          <Chip
                            tone={
                              turn.role === "assistant"
                                ? "green"
                                : turn.role === "system"
                                ? "orange"
                                : "blue"
                            }
                          >
                            {turn.role}
                          </Chip>
                        </div>
                        {turn.reasoning && (
                          <details className="chat-reasoning" style={{ marginBottom: 6 }}>
                            <summary>{zh ? "思考过程" : "Reasoning"}</summary>
                            <div style={{ marginTop: 4, whiteSpace: "pre-wrap" }}>{turn.reasoning}</div>
                          </details>
                        )}
                        <div className="selectable" style={{ whiteSpace: "pre-wrap", fontSize: 13, lineHeight: 1.6 }}>
                          {turn.content || "–"}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <pre className="code-block" style={{ maxHeight: 360, overflowY: "auto" }}>
                    {JSON.stringify(detail, null, 2)}
                  </pre>
                )
              ) : (
                <pre className="code-block" style={{ maxHeight: 360, overflowY: "auto" }}>
                  {detailTab === "raw"
                    ? JSON.stringify(detail, null, 2)
                    : detailTab === "input"
                    ? typeof detail.input === "string"
                      ? detail.input
                      : JSON.stringify(detail.input ?? detail, null, 2)
                    : typeof detail.response === "string"
                    ? detail.response
                    : JSON.stringify(detail.response ?? detail, null, 2)}
                </pre>
              )}
            </Card>
          )}
        </>
      )}
    </div>
  );
};
