import React, { useEffect, useState } from "react";
import { Card } from "../components/Ui";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface DocHit {
  path: string;
  title?: string;
  snippet?: string;
}

export const DocsPage: React.FC = () => {
  const { connected, settings, toast, t } = useApp();
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<DocHit[]>([]);
  const [selected, setSelected] = useState("");
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(false);

  const searchDocs = async (q = query) => {
    if (!connected) return;
    setLoading(true);
    try {
      const res = await invokeCmd<any>("api_get", {
        path: `/api/docs/search?q=${encodeURIComponent(q)}`,
      });
      const list: DocHit[] = Array.isArray(res) ? res : res?.results || res?.docs || [];
      setHits(list);
      if (list.length > 0 && !selected) {
        readDoc(list[0].path);
      }
    } catch (e) {
      toast(String(e));
    } finally {
      setLoading(false);
    }
  };

  const readDoc = async (path: string) => {
    setSelected(path);
    try {
      const res = await invokeCmd<any>("api_get", {
        path: `/api/docs/read?path=${encodeURIComponent(path)}`,
      });
      setContent(typeof res === "string" ? res : res?.content || res?.text || JSON.stringify(res, null, 2));
    } catch (e) {
      setContent(String(e));
    }
  };

  useEffect(() => {
    if (connected) searchDocs("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connected]);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("docs.title")}</h1>
          <div className="page-sub">{t("docs.sub")}</div>
        </div>
      </div>

      <Card>
        <form
          className="row-gap"
          onSubmit={(e) => {
            e.preventDefault();
            searchDocs(query);
          }}
        >
          <input
            className="input"
            style={{ flex: 1 }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={settings.lang === "zh" ? "检索引擎文档（如 kv、speculative、config）…" : "Search engine docs…"}
          />
          <button type="submit" className="btn btn-primary" disabled={!connected || loading}>
            {t("common.search")}
          </button>
        </form>
      </Card>

      <div className="split-pane">
        <Card title={settings.lang === "zh" ? `文档列表 (${hits.length})` : `Documents (${hits.length})`}>
          {hits.length === 0 ? (
            <div className="empty-state">
              {connected ? (loading ? t("common.loading") : "–") : t("common.offline")}
            </div>
          ) : (
            <div style={{ maxHeight: 520, overflowY: "auto" }}>
              {hits.map((h) => (
                <div
                  key={h.path}
                  className="item-row"
                  style={{
                    cursor: "pointer",
                    padding: "9px 8px",
                    borderRadius: 8,
                    background: selected === h.path ? "var(--accent-soft)" : undefined,
                  }}
                  onClick={() => readDoc(h.path)}
                >
                  <div className="item-main">
                    <div className="item-title" style={{ fontSize: 13 }}>
                      {h.title || h.path}
                    </div>
                    <div className="item-meta mono">{h.path}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title={selected || (settings.lang === "zh" ? "文档内容" : "Document Reader")}>
          <pre
            className="selectable"
            style={{
              margin: 0,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              fontFamily: "var(--font-sans)",
              fontSize: 13.5,
              lineHeight: 1.7,
              color: "var(--text-primary)",
              maxHeight: 560,
              overflowY: "auto",
            }}
          >
            {content || (settings.lang === "zh" ? "请选择左侧文档" : "Select a document from the list")}
          </pre>
        </Card>
      </div>
    </div>
  );
};
