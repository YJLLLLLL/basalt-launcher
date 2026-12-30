import React, { useEffect, useMemo, useState } from "react";
import { BarChart } from "../components/Charts";
import { Icon } from "../components/Icons";
import { Card, Chip, MetricWell, Segmented } from "../components/Ui";
import { extractPort, fmtDur, fmtKt, fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { PricesDoc } from "../lib/types";

type SavingsRange = "today" | "week" | "total";

interface PriceRow {
  id: string;
  model: string;
  inVal: string;
  outVal: string;
  cacheVal: string;
}

export const ServicePage: React.FC = () => {
  const { connected, status, health, monitor, savings, settings, lanIp, patchSettings, toast, t } = useApp();
  const zh = settings.lang === "zh";
  const [range, setRange] = useState<SavingsRange>("today");
  const [priceModal, setPriceModal] = useState(false);
  const [priceMode, setPriceMode] = useState<"visual" | "json">("visual");
  const [prices, setPrices] = useState<PricesDoc | null>(null);
  const [priceJson, setPriceJson] = useState("");
  const [defIn, setDefIn] = useState("1.0");
  const [defOut, setDefOut] = useState("4.0");
  const [defCache, setDefCache] = useState("0.02");
  const [modelRows, setModelRows] = useState<PriceRow[]>([]);
  const [apiKeyInput, setApiKeyInput] = useState(settings.api_key);
  const [showKey, setShowKey] = useState(false);

  const hydrateVisualFromDoc = (doc: PricesDoc) => {
    setDefIn(String(doc.default?.in ?? 1.0));
    setDefOut(String(doc.default?.out ?? 4.0));
    setDefCache(String(doc.default?.cache_hit ?? 0.02));
    setModelRows(
      Object.entries(doc.models || {}).map(([k, r], idx) => ({
        id: `row-${idx}-${k}`,
        model: k,
        inVal: String(r?.in ?? 1.0),
        outVal: String(r?.out ?? 4.0),
        cacheVal: String(r?.cache_hit ?? 0.02),
      }))
    );
  };

  useEffect(() => {
    setApiKeyInput(settings.api_key);
  }, [settings.api_key]);

  useEffect(() => {
    invokeCmd<PricesDoc>("get_prices")
      .then((d) => {
        if (d?.default) {
          setPrices(d);
          setPriceJson(JSON.stringify(d, null, 2));
          hydrateVisualFromDoc(d);
        }
      })
      .catch(() => {});
  }, []);

  const st = (status || {}) as Record<string, any>;
  const hl = (health || {}) as Record<string, any>;
  const conc = st.concurrency || {};
  const ctx = st.context || {};
  const lt = st.last_timings || {};
  const vis = st.vision || {};
  const so = st.structured_output || {};
  const modelName = modelDisplay(st.model || hl.model) || (zh ? "未加载" : "Unloaded");
  const port = extractPort(settings.upstream);
  const lanUrl = `http://${lanIp}:${port}`;

  // Savings aggregates across Today / 7 Days / All Time (gracefully falling back on older payloads)
  const savingsView = useMemo(() => {
    const days = savings.days || [];
    const weekIn = savings.week_in ?? days.reduce((s, d) => s + (d.in_tok || 0), 0);
    const weekOut = savings.week_out ?? days.reduce((s, d) => s + (d.out_tok || 0), 0);
    const weekCache = savings.week_cache ?? 0;

    const totalCost = savings.total_cost ?? savings.week_cost ?? 0;
    const totalReqs = savings.total_reqs ?? savings.week_reqs ?? 0;
    const totalIn = savings.total_in ?? weekIn;
    const totalOut = savings.total_out ?? weekOut;
    const totalCache = savings.total_cache ?? weekCache;
    const totalTokens = savings.total_tokens ?? totalIn + totalOut;
    const totalDays =
      savings.total_days ?? days.filter((d) => d.reqs > 0 || d.in_tok > 0 || d.out_tok > 0).length;

    const active =
      range === "today"
        ? {
            costLabel: t("ov.todaySave"),
            reqsLabel: t("ov.reqsToday"),
            inLabel: zh ? "今日输入 Token" : "Today Input",
            outLabel: zh ? "今日输出 Token" : "Today Output",
            cost: savings.today_cost || 0,
            reqs: savings.today_reqs || 0,
            inTok: savings.today_in || 0,
            outTok: savings.today_out || 0,
            cacheTok: savings.today_cache || 0,
            costSub: zh ? "按单价表折算" : "Est. API savings",
          }
        : range === "week"
        ? {
            costLabel: zh ? "近 7 日节省" : "7-Day Saved",
            reqsLabel: zh ? "近 7 日请求" : "7-Day Requests",
            inLabel: zh ? "近 7 日输入 Token" : "7-Day Input",
            outLabel: zh ? "近 7 日输出 Token" : "7-Day Output",
            cost: savings.week_cost || 0,
            reqs: savings.week_reqs || 0,
            inTok: weekIn,
            outTok: weekOut,
            cacheTok: weekCache,
            costSub: zh ? "最近 7 天合计" : "Past 7 days total",
          }
        : {
            costLabel: zh ? "总共节省" : "All-Time Saved",
            reqsLabel: zh ? "总共请求" : "All-Time Requests",
            inLabel: zh ? "总共输入 Token" : "All-Time Input",
            outLabel: zh ? "总共输出 Token" : "All-Time Output",
            cost: totalCost,
            reqs: totalReqs,
            inTok: totalIn,
            outTok: totalOut,
            cacheTok: totalCache,
            costSub:
              totalDays > 0
                ? zh
                  ? `跨 ${totalDays} 个活跃日永久累计`
                  : `Across ${totalDays} active days`
                : zh
                ? "永久历史累计"
                : "Permanent cumulative total",
          };

    return { active, totalCost, totalReqs, totalTokens, totalDays };
  }, [range, savings, t, zh]);

  // Today's request quality & latency summary from monitor records
  const reqStats = useMemo(() => {
    const reqs = monitor?.requests || [];
    if (!reqs.length) return null;
    const total = reqs.length;
    const ok = reqs.filter((r) => r.state === "completed" || r.state === "ok" || r.state === "done").length;
    const failed = reqs.filter((r) => r.state === "error" || r.state === "failed" || r.state === "aborted").length;
    const speeds = reqs
      .map((r) => r.decode_tok_s || r.timings?.predicted_per_second || 0)
      .filter((v) => v > 0);
    const ttfts = reqs
      .map((r) => r.first_token_s)
      .filter((v): v is number => typeof v === "number" && v >= 0);
    const avgTps = speeds.length ? speeds.reduce((a, b) => a + b, 0) / speeds.length : null;
    const avgTtft = ttfts.length ? ttfts.reduce((a, b) => a + b, 0) / ttfts.length : null;
    const successRate = total > 0 ? Math.round(((total - failed) / total) * 100) : 100;
    return { total, ok, failed, successRate, avgTps, avgTtft };
  }, [monitor]);

  const copyText = (txt: string) => {
    navigator.clipboard?.writeText(txt).then(() => toast(t("common.copied"))).catch(() => {});
  };

  const authHeader = settings.api_key ? ` -H "Authorization: Bearer $BASALT_API_KEY"` : "";
  const curlCmd = `curl ${settings.upstream}/v1/chat/completions${authHeader} -H "Content-Type: application/json" -d '{"model":"${modelName}","messages":[{"role":"user","content":"Hello"}]}'`;

  const buildDocFromVisual = (): PricesDoc => {
    const parseRate = (v: string, fallback: number) => {
      const n = Number(v);
      return Number.isFinite(n) && n >= 0 ? n : fallback;
    };
    const models: PricesDoc["models"] = {};
    for (const row of modelRows) {
      const key = row.model.trim();
      if (!key) continue;
      models[key] = {
        in: parseRate(row.inVal, 1.0),
        out: parseRate(row.outVal, 4.0),
        cache_hit: parseRate(row.cacheVal, 0.02),
      };
    }
    return {
      ...(prices?._note ? { _note: prices._note } : {}),
      default: {
        in: parseRate(defIn, 1.0),
        out: parseRate(defOut, 4.0),
        cache_hit: parseRate(defCache, 0.02),
      },
      models,
    };
  };

  const openPriceModal = () => {
    if (prices) {
      hydrateVisualFromDoc(prices);
      setPriceJson(JSON.stringify(prices, null, 2));
    }
    setPriceMode("visual");
    setPriceModal(true);
  };

  const switchPriceMode = (next: "visual" | "json") => {
    if (next === priceMode) return;
    if (next === "json") {
      setPriceJson(JSON.stringify(buildDocFromVisual(), null, 2));
      setPriceMode("json");
    } else {
      try {
        const parsed = JSON.parse(priceJson) as PricesDoc;
        if (!parsed || typeof parsed !== "object" || !parsed.default) {
          throw new Error(zh ? "JSON 缺少 default 字段" : "JSON missing default rate");
        }
        hydrateVisualFromDoc(parsed);
        setPriceMode("visual");
      } catch (e) {
        toast(zh ? `JSON 格式有误：${String(e)}` : `Invalid JSON: ${String(e)}`);
      }
    }
  };

  const savePrices = async () => {
    try {
      const parsed = priceMode === "visual" ? buildDocFromVisual() : (JSON.parse(priceJson) as PricesDoc);
      await invokeCmd("set_prices", { doc: parsed });
      setPrices(parsed);
      setPriceJson(JSON.stringify(parsed, null, 2));
      hydrateVisualFromDoc(parsed);
      setPriceModal(false);
      toast(zh ? "单价表已保存" : "Price table saved");
    } catch (e) {
      toast(String(e));
    }
  };

  const saveApiKey = async () => {
    await patchSettings({ api_key: apiKeyInput.trim() });
    toast(zh ? "API Key 已保存（重启引擎或重连后生效）" : "API Key saved");
  };

  const { active, totalCost, totalReqs, totalTokens, totalDays } = savingsView;
  const activeTotalTok = active.inTok + active.outTok;

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("svc.title")}</h1>
          <div className="page-sub">{t("svc.sub")}</div>
        </div>
        <Chip tone={connected ? "green" : "gray"}>
          {connected ? `${modelName} · ${st.engine || "basalt"}` : t("top.unreachable")}
        </Chip>
      </div>

      <Card
        title={t("svc.savings")}
        subtitle={
          zh
            ? `历史累计节省 ¥${fmtNum(totalCost, 2)} · ${totalReqs.toLocaleString()} 次请求 · 共 ${fmtKt(totalTokens)} tok${totalDays > 0 ? `（${totalDays} 天记录）` : ""}`
            : `All-time saved: ¥${fmtNum(totalCost, 2)} · ${totalReqs.toLocaleString()} reqs · ${fmtKt(totalTokens)} tok${totalDays > 0 ? ` (${totalDays} days)` : ""}`
        }
        right={
          <div className="row-gap">
            <Segmented
              small
              value={range}
              onChange={setRange}
              options={[
                { key: "today", label: zh ? "今日" : "Today" },
                { key: "week", label: zh ? "近 7 日" : "7 Days" },
                { key: "total", label: zh ? "全部累计" : "All Time" },
              ]}
            />
            <button
              type="button"
              id="btn-edit-prices"
              className="btn btn-sm btn-secondary"
              onClick={openPriceModal}
            >
              {t("svc.editPrices")}
            </button>
          </div>
        }
      >
        <div className="metric-grid" style={{ marginBottom: 16 }}>
          <MetricWell
            label={active.costLabel}
            value={active.reqs > 0 || active.cost > 0 ? `¥${fmtNum(active.cost, 2)}` : "–"}
            sub={active.costSub}
            accent={active.reqs > 0 || active.cost > 0 ? "var(--green-text)" : undefined}
          />
          <MetricWell
            label={active.reqsLabel}
            value={active.reqs.toLocaleString()}
            sub={
              activeTotalTok > 0
                ? zh
                  ? `合计 ${fmtKt(activeTotalTok)} tok`
                  : `Total ${fmtKt(activeTotalTok)} tok`
                : undefined
            }
          />
          <MetricWell
            label={active.inLabel}
            value={fmtKt(active.inTok)}
            sub={
              active.cacheTok > 0
                ? zh
                  ? `缓存命中 ${fmtKt(active.cacheTok)}`
                  : `${fmtKt(active.cacheTok)} cached`
                : undefined
            }
          />
          <MetricWell
            label={active.outLabel}
            value={fmtKt(active.outTok)}
            sub={
              active.reqs > 0 && active.outTok > 0
                ? zh
                  ? `均值 ${fmtKt(Math.round(active.outTok / active.reqs))}/次`
                  : `Avg ${fmtKt(Math.round(active.outTok / active.reqs))}/req`
                : undefined
            }
          />
        </div>

        <BarChart
          color="var(--green-bright)"
          height={148}
          items={(savings.days || []).map((d) => ({
            label: d.label,
            value: d.cost,
            display: d.cost > 0 ? `¥${fmtNum(d.cost, 1)}` : "0",
            tooltipTitle: d.date,
            tooltipLines: [
              zh ? `节省：¥${fmtNum(d.cost, 2)}` : `Saved: ¥${fmtNum(d.cost, 2)}`,
              zh ? `请求：${d.reqs.toLocaleString()} 次` : `Requests: ${d.reqs.toLocaleString()}`,
              zh
                ? `输入 ${fmtKt(d.in_tok)} · 输出 ${fmtKt(d.out_tok)}`
                : `In ${fmtKt(d.in_tok)} · Out ${fmtKt(d.out_tok)}`,
            ],
          }))}
        />
      </Card>

      <div className="grid-2">
        <Card title={zh ? "运行时状态与请求质量" : "Runtime Telemetry & Quality"}>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-k">{zh ? "运行时长" : "Uptime"}</span>
              <span className="kv-v tabular">{fmtDur(st.uptime_s)}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "并发槽位" : "Concurrency"}</span>
              <span className="kv-v tabular">
                {conc.running ?? 0} / {conc.serving ?? "–"} · queued {conc.queued ?? 0}
              </span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "上下文 / 弹性 KV" : "Context / Elastic KV"}</span>
              <span className="kv-v tabular">
                {fmtKt(ctx.native || st.cache_max_tokens)} / {fmtKt(ctx.elastic_kv_ceiling)}
              </span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "多模态视觉" : "Vision"}</span>
              <span className="kv-v">{vis.enabled ? "Enabled" : "Disabled"}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "结构化输出" : "Structured Output"}</span>
              <span className="kv-v">{so.method || "–"}</span>
            </div>
            <div className="kv-row">
              <span className="kv-k">{zh ? "最近请求速度" : "Last Timings"}</span>
              <span className="kv-v tabular">
                {lt.prompt_per_second
                  ? `P ${fmtNum(lt.prompt_per_second, 0)} · D ${fmtNum(lt.predicted_per_second, 1)} tok/s`
                  : "–"}
              </span>
            </div>
            {reqStats && (
              <>
                <div className="kv-row">
                  <span className="kv-k">{zh ? "近期成功率 / 失败" : "Success Rate / Failed"}</span>
                  <span className="kv-v tabular">
                    <span style={{ color: reqStats.failed > 0 ? "var(--orange-text)" : "var(--green-text)" }}>
                      {reqStats.successRate}%
                    </span>
                    {` · ${reqStats.failed} ${zh ? "次异常" : "failed"} (${reqStats.total} ${zh ? "条" : "reqs"})`}
                  </span>
                </div>
                <div className="kv-row">
                  <span className="kv-k">{zh ? "平均生成 / 平均 TTFT" : "Avg Decode / Avg TTFT"}</span>
                  <span className="kv-v tabular">
                    {reqStats.avgTps ? `${fmtNum(reqStats.avgTps, 1)} tok/s` : "–"}
                    {" · "}
                    {reqStats.avgTtft !== null ? `${fmtNum(reqStats.avgTtft, 2)}s` : "–"}
                  </span>
                </div>
              </>
            )}
          </div>
        </Card>

        <Card title={t("svc.endpoints")}>
          <div className="kv-list">
            {[
              ["OpenAI", `${settings.upstream}/v1`],
              ["Anthropic", `${settings.upstream}/v1/messages`],
              ["Responses", `${settings.upstream}/v1/responses`],
              [zh ? "局域网地址" : "LAN Base URL", `${lanUrl}/v1`],
            ].map(([name, url]) => (
              <div key={name} className="kv-row">
                <span className="kv-k">{name}</span>
                <div className="row-gap" style={{ gap: 6 }}>
                  <span className="mono" style={{ fontSize: 12 }}>
                    {url}
                  </span>
                  <button type="button" className="btn btn-sm btn-ghost" onClick={() => copyText(url)}>
                    <Icon name="copy" size={13} />
                  </button>
                </div>
              </div>
            ))}
          </div>

          <div style={{ marginTop: 12, paddingTop: 12, borderTop: "1px solid var(--border-hairline)" }}>
            <label className="field-label">{zh ? "API 鉴权密钥（API Key，留空不启用）" : "API Key (optional)"}</label>
            <div className="row-gap" style={{ gap: 6 }}>
              <input
                type={showKey ? "text" : "password"}
                className="input mono"
                style={{ flex: 1 }}
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="sk-..."
              />
              <button
                type="button"
                className="btn btn-sm btn-secondary"
                onClick={() => setShowKey((v) => !v)}
              >
                {showKey ? (zh ? "隐藏" : "Hide") : zh ? "显示" : "Show"}
              </button>
              <button type="button" className="btn btn-sm btn-primary" onClick={saveApiKey}>
                {t("common.save")}
              </button>
            </div>
          </div>

          <div style={{ marginTop: 12 }}>
            <div className="row-between" style={{ marginBottom: 6 }}>
              <span className="field-label" style={{ margin: 0 }}>
                cURL
              </span>
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => copyText(curlCmd)}>
                {t("common.copy")}
              </button>
            </div>
            <div className="code-block">{curlCmd}</div>
          </div>
        </Card>
      </div>

      {priceModal && prices && (
        <div className="modal-backdrop" onClick={() => setPriceModal(false)}>
          <div className="modal-card" style={{ maxWidth: 660 }} onClick={(e) => e.stopPropagation()}>
            <div className="row-between">
              <div>
                <div className="modal-title">{t("svc.editPrices")}</div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                  {zh ? "单位：元 / 百万 Token（按模型关键字匹配，未命中时使用默认单价）" : "Unit: CNY per 1M tokens (matched by model substring, fallback to default)"}
                </div>
              </div>
              <Segmented
                small
                value={priceMode}
                onChange={switchPriceMode}
                options={[
                  { key: "visual", label: zh ? "可视化表单" : "Visual" },
                  { key: "json", label: zh ? "高级 JSON" : "JSON" },
                ]}
              />
            </div>

            {priceMode === "visual" ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <div
                  style={{
                    padding: "12px 14px",
                    borderRadius: 11,
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border-hairline)",
                  }}
                >
                  <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-primary)", marginBottom: 8 }}>
                    {zh ? "默认兜底单价（元 / 1M tok）" : "Default Fallback Rates (¥ / 1M tok)"}
                  </div>
                  <div className="grid-3">
                    <div>
                      <label className="field-label">{zh ? "输入 (Input)" : "Input"}</label>
                      <input className="input mono" value={defIn} onChange={(e) => setDefIn(e.target.value)} />
                    </div>
                    <div>
                      <label className="field-label">{zh ? "输出 (Output)" : "Output"}</label>
                      <input className="input mono" value={defOut} onChange={(e) => setDefOut(e.target.value)} />
                    </div>
                    <div>
                      <label className="field-label">{zh ? "缓存命中 (Cache)" : "Cache Hit"}</label>
                      <input className="input mono" value={defCache} onChange={(e) => setDefCache(e.target.value)} />
                    </div>
                  </div>
                </div>

                <div>
                  <div className="row-between" style={{ marginBottom: 8 }}>
                    <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-primary)" }}>
                      {zh ? "按模型自定义单价" : "Per-Model Custom Rates"}
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() =>
                        setModelRows((prev) => [
                          ...prev,
                          {
                            id: `row-${Date.now()}-${Math.random()}`,
                            model: "",
                            inVal: defIn,
                            outVal: defOut,
                            cacheVal: defCache,
                          },
                        ])
                      }
                    >
                      + {zh ? "新增模型" : "Add Model"}
                    </button>
                  </div>

                  <div className="price-table-head">
                    <span>{zh ? "模型关键字" : "Model Keyword"}</span>
                    <span>{zh ? "输入" : "Input"}</span>
                    <span>{zh ? "输出" : "Output"}</span>
                    <span>{zh ? "缓存命中" : "Cache"}</span>
                    <span />
                  </div>
                  <div className="price-table-list">
                    {modelRows.length === 0 ? (
                      <div className="empty-state" style={{ padding: "18px 10px", fontSize: 12.5 }}>
                        {zh ? "暂无按模型规则，当前全部模型使用上方默认单价。" : "No custom per-model rows yet."}
                      </div>
                    ) : (
                      modelRows.map((row) => (
                        <div key={row.id} className="price-table-row">
                          <input
                            className="input mono"
                            value={row.model}
                            placeholder="qwen3 / deepseek"
                            onChange={(e) =>
                              setModelRows((prev) =>
                                prev.map((r) => (r.id === row.id ? { ...r, model: e.target.value } : r))
                              )
                            }
                          />
                          <input
                            className="input mono"
                            value={row.inVal}
                            onChange={(e) =>
                              setModelRows((prev) =>
                                prev.map((r) => (r.id === row.id ? { ...r, inVal: e.target.value } : r))
                              )
                            }
                          />
                          <input
                            className="input mono"
                            value={row.outVal}
                            onChange={(e) =>
                              setModelRows((prev) =>
                                prev.map((r) => (r.id === row.id ? { ...r, outVal: e.target.value } : r))
                              )
                            }
                          />
                          <input
                            className="input mono"
                            value={row.cacheVal}
                            onChange={(e) =>
                              setModelRows((prev) =>
                                prev.map((r) => (r.id === row.id ? { ...r, cacheVal: e.target.value } : r))
                              )
                            }
                          />
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => setModelRows((prev) => prev.filter((r) => r.id !== row.id))}
                            title={t("common.delete")}
                          >
                            ✕
                          </button>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <textarea
                className="textarea mono"
                style={{ minHeight: 280 }}
                value={priceJson}
                onChange={(e) => setPriceJson(e.target.value)}
              />
            )}

            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setPriceModal(false)}>
                {t("common.cancel")}
              </button>
              <button type="button" className="btn btn-primary" onClick={savePrices}>
                {t("common.save")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
