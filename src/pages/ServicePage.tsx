import React, { useEffect, useMemo, useState } from "react";
import { BarChart } from "../components/Charts";
import { Icon } from "../components/Icons";
import { Card, Chip, MetricWell } from "../components/Ui";
import { extractPort, fmtDur, fmtKt, fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { PricesDoc } from "../lib/types";

export const ServicePage: React.FC = () => {
  const { connected, status, health, monitor, savings, settings, lanIp, patchSettings, toast, t } = useApp();
  const zh = settings.lang === "zh";
  const [priceModal, setPriceModal] = useState(false);
  const [prices, setPrices] = useState<PricesDoc | null>(null);
  const [priceJson, setPriceJson] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState(settings.api_key);
  const [showKey, setShowKey] = useState(false);

  useEffect(() => {
    setApiKeyInput(settings.api_key);
  }, [settings.api_key]);

  useEffect(() => {
    invokeCmd<PricesDoc>("get_prices")
      .then((d) => {
        if (d?.default) {
          setPrices(d);
          setPriceJson(JSON.stringify(d, null, 2));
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

  const savePrices = async () => {
    try {
      const parsed = JSON.parse(priceJson) as PricesDoc;
      await invokeCmd("set_prices", { doc: parsed });
      setPrices(parsed);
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
            ? `近 7 日累计节省 ¥${fmtNum(savings.week_cost, 2)} · ${savings.week_reqs} 次请求 · ${fmtKt(savings.week_tokens)} tok`
            : `7-day total: ¥${fmtNum(savings.week_cost, 2)} · ${savings.week_reqs} reqs · ${fmtKt(savings.week_tokens)} tok`
        }
        right={
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => setPriceModal(true)}>
            {t("svc.editPrices")}
          </button>
        }
      >
        <div className="metric-grid" style={{ marginBottom: 16 }}>
          <MetricWell
            label={t("ov.todaySave")}
            value={savings.today_reqs > 0 ? `¥${fmtNum(savings.today_cost, 2)}` : "–"}
            accent={savings.today_reqs > 0 ? "var(--green-text)" : undefined}
          />
          <MetricWell label={t("ov.reqsToday")} value={String(savings.today_reqs)} />
          <MetricWell label={zh ? "今日输入 Token" : "Today Input"} value={fmtKt(savings.today_in)} />
          <MetricWell label={zh ? "今日输出 Token" : "Today Output"} value={fmtKt(savings.today_out)} />
        </div>

        <BarChart
          color="var(--green-bright)"
          height={145}
          items={(savings.days || []).map((d) => ({
            label: d.label,
            value: d.cost,
            display: d.cost > 0 ? `¥${fmtNum(d.cost, 1)}` : "0",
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
          <div className="modal-card" style={{ maxWidth: 560 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">{t("svc.editPrices")}</div>
            <textarea
              className="textarea mono"
              style={{ minHeight: 280 }}
              value={priceJson}
              onChange={(e) => setPriceJson(e.target.value)}
            />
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
