import React, { useState } from "react";
import { Card } from "../components/Ui";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

export const ToolsPage: React.FC = () => {
  const { connected, settings, toast, t } = useApp();
  const [tokText, setTokText] = useState("Hello Basalt! 你好，玄武岩推理引擎。");
  const [tokResult, setTokResult] = useState("");
  const [detokIds, setDetokIds] = useState("");
  const [detokResult, setDetokResult] = useState("");

  const [apiMethod, setApiMethod] = useState<"GET" | "POST">("GET");
  const [apiPath, setApiPath] = useState("/v1/status");
  const [apiBody, setApiBody] = useState("{}");
  const [apiOut, setApiOut] = useState("");

  const [priceModel, setPriceModel] = useState("");
  const [priceIn, setPriceIn] = useState("1.0");
  const [priceOut, setPriceOut] = useState("4.0");
  const [diagPath, setDiagPath] = useState("");

  const runTokenize = async () => {
    try {
      const r = await invokeCmd<any>("api_post", { path: "/tokenize", body: { content: tokText } });
      const ids = r?.tokens || r?.ids || r;
      setTokResult(
        Array.isArray(ids)
          ? `Count: ${ids.length}\n[${ids.join(", ")}]`
          : JSON.stringify(r, null, 2)
      );
      if (Array.isArray(ids)) setDetokIds(ids.join(", "));
    } catch (e) {
      setTokResult(String(e));
    }
  };

  const runDetokenize = async () => {
    try {
      const tokens = detokIds
        .split(/[\s,]+/)
        .filter(Boolean)
        .map((x) => Number(x))
        .filter((n) => !Number.isNaN(n));
      const r = await invokeCmd<any>("api_post", { path: "/detokenize", body: { tokens } });
      setDetokResult(typeof r?.content === "string" ? r.content : JSON.stringify(r, null, 2));
    } catch (e) {
      setDetokResult(String(e));
    }
  };

  const runApi = async () => {
    try {
      const res =
        apiMethod === "GET"
          ? await invokeCmd<unknown>("api_get", { path: apiPath })
          : await invokeCmd<unknown>("api_post", { path: apiPath, body: JSON.parse(apiBody || "{}") });
      setApiOut(JSON.stringify(res, null, 2));
    } catch (e) {
      setApiOut(String(e));
    }
  };

  const applyPricing = async () => {
    try {
      const body: Record<string, unknown> = {
        input_per_million: Number(priceIn),
        output_per_million: Number(priceOut),
      };
      if (priceModel.trim()) body.model = priceModel.trim();
      await invokeCmd("api_post", { path: "/api/pricing", body });
      toast(settings.lang === "zh" ? "已推送运行时单价" : "Runtime pricing updated");
    } catch (e) {
      toast(String(e));
    }
  };

  const exportDiag = async () => {
    try {
      const p = await invokeCmd<string>("export_diagnostics");
      setDiagPath(p);
      toast(settings.lang === "zh" ? "诊断报告已导出" : "Diagnostics exported");
    } catch (e) {
      toast(String(e));
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("tools.title")}</h1>
          <div className="page-sub">{t("tools.sub")}</div>
        </div>
      </div>

      <div className="grid-2">
        <Card title="Tokenizer / Detokenizer">
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <textarea className="textarea" value={tokText} onChange={(e) => setTokText(e.target.value)} />
            <div className="row-gap">
              <button type="button" className="btn btn-sm btn-primary" disabled={!connected} onClick={runTokenize}>
                Tokenize
              </button>
            </div>
            {tokResult && <pre className="code-block">{tokResult}</pre>}

            <label className="field-label" style={{ marginTop: 6 }}>
              Token IDs (comma separated)
            </label>
            <div className="row-gap">
              <input
                className="input mono"
                style={{ flex: 1 }}
                value={detokIds}
                onChange={(e) => setDetokIds(e.target.value)}
                placeholder="101, 2048, ..."
              />
              <button type="button" className="btn btn-sm btn-secondary" disabled={!connected} onClick={runDetokenize}>
                Detokenize
              </button>
            </div>
            {detokResult && <pre className="code-block">{detokResult}</pre>}
          </div>
        </Card>

        <Card title={settings.lang === "zh" ? "API 端点调试器" : "HTTP Endpoint Inspector"}>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="row-gap">
              <select
                className="select"
                style={{ width: 92 }}
                value={apiMethod}
                onChange={(e) => setApiMethod(e.target.value as "GET" | "POST")}
              >
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </select>
              <input
                className="input mono"
                style={{ flex: 1 }}
                value={apiPath}
                onChange={(e) => setApiPath(e.target.value)}
              />
              <button type="button" className="btn btn-sm btn-primary" disabled={!connected} onClick={runApi}>
                Send
              </button>
            </div>
            {apiMethod === "POST" && (
              <textarea
                className="textarea mono"
                value={apiBody}
                onChange={(e) => setApiBody(e.target.value)}
                placeholder="{}"
              />
            )}
            <pre className="code-block" style={{ maxHeight: 260, overflowY: "auto" }}>
              {apiOut || "Response will appear here…"}
            </pre>
          </div>
        </Card>
      </div>

      <div className="grid-2">
        <Card
          title={settings.lang === "zh" ? "引擎运行时价格与计数" : "Engine Runtime Pricing & Counters"}
          subtitle={
            settings.lang === "zh"
              ? "仅作用于引擎当前内存会话计数（重启后清零），不影响「服务与统计」页的永久省钱账本"
              : "Applies only to the engine's volatile in-memory session counter — does not affect the persistent Savings ledger"
          }
        >
          <div className="grid-3" style={{ marginBottom: 12 }}>
            <div>
              <label className="field-label">Model (optional)</label>
              <input className="input mono" value={priceModel} onChange={(e) => setPriceModel(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Input / 1M</label>
              <input className="input mono" value={priceIn} onChange={(e) => setPriceIn(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Output / 1M</label>
              <input className="input mono" value={priceOut} onChange={(e) => setPriceOut(e.target.value)} />
            </div>
          </div>
          <div className="row-gap">
            <button type="button" className="btn btn-sm btn-primary" disabled={!connected} onClick={applyPricing}>
              {t("common.apply")}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-danger"
              disabled={!connected}
              onClick={async () => {
                try {
                  await invokeCmd("api_post", { path: "/api/totals-reset", body: {} });
                  toast(settings.lang === "zh" ? "引擎会话计数已重置" : "Session totals reset");
                } catch (e) {
                  toast(String(e));
                }
              }}
            >
              {settings.lang === "zh" ? "重置会话统计" : "Reset Totals"}
            </button>
          </div>
        </Card>

        <Card title={settings.lang === "zh" ? "诊断包导出" : "Diagnostics Export"}>
          <p style={{ fontSize: 13, color: "var(--text-secondary)", marginBottom: 12 }}>
            {settings.lang === "zh"
              ? "将当前配置、硬件快照、连接状态与运行信息打包为 JSON 以便排查问题（自动保存在数据目录）。"
              : "Export settings, hardware telemetry, and engine state into a JSON report inside your data directory."}
          </p>
          <div className="row-gap">
            <button type="button" className="btn btn-sm btn-primary" onClick={exportDiag}>
              {settings.lang === "zh" ? "导出诊断 JSON" : "Export Diagnostics"}
            </button>
            {diagPath && (
              <button
                type="button"
                className="btn btn-sm btn-secondary"
                onClick={() => invokeCmd("reveal_file", { path: diagPath }).catch(() => {})}
              >
                {t("common.openDir")}
              </button>
            )}
          </div>
          {diagPath && (
            <div className="code-block" style={{ marginTop: 10 }}>
              {diagPath}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
