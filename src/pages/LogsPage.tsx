import React, { useEffect, useMemo, useRef, useState } from "react";
import { Card, Segmented, Switch } from "../components/Ui";
import { fmtLogTs } from "../lib/format";
import { useApp } from "../lib/store";

export const LogsPage: React.FC = () => {
  const { logs, clearLogs, settings, toast, t } = useApp();
  const [filter, setFilter] = useState<"all" | "warn" | "eng">("all");
  const [search, setSearch] = useState("");
  const [wrap, setWrap] = useState(true);
  const [autoScroll, setAutoScroll] = useState(true);
  const viewerRef = useRef<HTMLDivElement>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return logs
      .filter((l) => {
        if (filter === "warn") return l.lvl === "warn" || l.lvl === "error" || l.lvl === "ok";
        if (filter === "eng") return l.src === "eng";
        return true;
      })
      .filter((l) => !q || (l.msg || "").toLowerCase().includes(q) || (l.src || "").toLowerCase().includes(q))
      .slice(-800);
  }, [logs, filter, search]);

  useEffect(() => {
    if (autoScroll && viewerRef.current) {
      viewerRef.current.scrollTop = viewerRef.current.scrollHeight;
    }
  }, [filtered.length, autoScroll]);

  const copyLogs = () => {
    const text = filtered.map((l) => `${fmtLogTs(l.t)} [${l.src || "sys"}] ${l.msg}`).join("\n");
    navigator.clipboard?.writeText(text).then(() => toast(t("common.copied"))).catch(() => {});
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("logs.title")}</h1>
          <div className="page-sub">{t("logs.sub")}</div>
        </div>
        <div className="row-gap">
          <button type="button" className="btn btn-sm btn-secondary" onClick={copyLogs}>
            {t("common.copy")}
          </button>
          <button type="button" className="btn btn-sm btn-danger" onClick={clearLogs}>
            {t("common.clear")}
          </button>
        </div>
      </div>

      <Card>
        <div className="row-between" style={{ marginBottom: 12, flexWrap: "wrap" }}>
          <div className="row-gap">
            <Segmented
              small
              value={filter}
              onChange={setFilter}
              options={[
                { key: "all", label: settings.lang === "zh" ? "全部" : "All" },
                { key: "warn", label: settings.lang === "zh" ? "警告/错误" : "Warn/Err" },
                { key: "eng", label: settings.lang === "zh" ? "本地引擎" : "Engine" },
              ]}
            />
            <input
              className="input"
              style={{ width: 220, height: 29 }}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={settings.lang === "zh" ? "过滤关键字…" : "Filter logs…"}
            />
          </div>

          <div className="row-gap" style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
            <span className="tabular">{filtered.length} lines</span>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>{settings.lang === "zh" ? "自动换行" : "Wrap"}</span>
              <Switch checked={wrap} onChange={setWrap} />
            </label>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>{settings.lang === "zh" ? "自动滚底" : "Follow"}</span>
              <Switch checked={autoScroll} onChange={setAutoScroll} />
            </label>
          </div>
        </div>

        <div className="log-viewer" ref={viewerRef}>
          {filtered.length === 0 ? (
            <div style={{ color: "var(--text-tertiary)" }}>
              {settings.lang === "zh" ? "暂无日志输出" : "No log entries yet."}
            </div>
          ) : (
            filtered.map((l, idx) => (
              <div key={idx} className={`log-line ${wrap ? "wrap" : "nowrap"} log-lvl-${l.lvl || "info"}`}>
                <span className="log-ts">{fmtLogTs(l.t)}</span>
                <span className="log-src">{l.src || "sys"}</span>
                <span className="log-msg">{l.msg}</span>
              </div>
            ))
          )}
        </div>
      </Card>
    </div>
  );
};
