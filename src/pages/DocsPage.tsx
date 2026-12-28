import React, { useCallback, useEffect, useState } from "react";
import { MarkdownView } from "../components/MarkdownView";
import { Card, Chip } from "../components/Ui";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface DocHit {
  path: string;
  title?: string;
  snippet?: string;
}

export const DocsPage: React.FC = () => {
  const { connected, settings, toast, t } = useApp();
  const zh = settings.lang === "zh";
  const [query, setQuery] = useState("");
  const [allLocal, setAllLocal] = useState<DocHit[]>([]);
  const [hits, setHits] = useState<DocHit[]>([]);
  const [source, setSource] = useState<"online" | "local">("local");
  const [selected, setSelected] = useState("");
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(false);

  const readDoc = useCallback(async (path: string, mode: "online" | "local") => {
    setSelected(path);
    try {
      if (mode === "online") {
        const res = await invokeCmd<any>("api_get", {
          path: `/api/docs/read?path=${encodeURIComponent(path)}`,
        });
        setContent(typeof res === "string" ? res : res?.content || res?.text || JSON.stringify(res, null, 2));
      } else {
        const txt = await invokeCmd<string>("docs_read_local", { path });
        setContent(typeof txt === "string" ? txt : String(txt || ""));
      }
    } catch (e) {
      if (mode === "online") {
        try {
          const txt = await invokeCmd<string>("docs_read_local", { path });
          setContent(txt);
          return;
        } catch {
          // ignore
        }
      }
      setContent(String(e));
    }
  }, []);

  const loadLocalDocs = useCallback(
    async (q = "") => {
      setLoading(true);
      try {
        let base = allLocal;
        if (base.length === 0) {
          const res = await invokeCmd<DocHit[]>("docs_list_local");
          base = Array.isArray(res) ? res : [];
          setAllLocal(base);
        }
        const ql = q.trim().toLowerCase();
        const filtered = ql
          ? base.filter(
              (d) =>
                (d.path || "").toLowerCase().includes(ql) ||
                (d.title || "").toLowerCase().includes(ql)
            )
          : base;
        setSource("local");
        setHits(filtered);
        if (filtered.length > 0 && (!selected || !filtered.some((x) => x.path === selected))) {
          readDoc(filtered[0].path, "local");
        }
      } catch (e) {
        toast(String(e));
      } finally {
        setLoading(false);
      }
    },
    [allLocal, readDoc, selected, toast]
  );

  const searchDocs = useCallback(
    async (q = query) => {
      if (!connected) {
        await loadLocalDocs(q);
        return;
      }
      setLoading(true);
      try {
        const res = await invokeCmd<any>("api_get", {
          path: `/api/docs/search?q=${encodeURIComponent(q)}`,
        });
        const list: DocHit[] = Array.isArray(res) ? res : res?.results || res?.docs || [];
        if (list.length > 0 || q.trim() !== "") {
          setSource("online");
          setHits(list);
          if (list.length > 0 && (!selected || !list.some((x) => x.path === selected))) {
            readDoc(list[0].path, "online");
          }
          return;
        }
        await loadLocalDocs(q);
      } catch {
        await loadLocalDocs(q);
      } finally {
        setLoading(false);
      }
    },
    [connected, loadLocalDocs, query, readDoc, selected]
  );

  useEffect(() => {
    searchDocs("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connected]);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("docs.title")}</h1>
          <div className="page-sub">{t("docs.sub")}</div>
        </div>
        <Chip tone={source === "online" ? "green" : "blue"}>
          {source === "online"
            ? zh
              ? "在线引擎文档"
              : "Live Engine Docs"
            : zh
            ? "本地引擎目录 (离线可读)"
            : "Local Engine Docs (Offline)"}
        </Chip>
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
            placeholder={zh ? "检索引擎文档（如 kv、speculative、config、models）…" : "Search engine docs…"}
          />
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {t("common.search")}
          </button>
        </form>
      </Card>

      <div className="split-pane">
        <Card title={zh ? `文档列表 (${hits.length})` : `Documents (${hits.length})`}>
          {hits.length === 0 ? (
            <div className="empty-state">
              {loading
                ? t("common.loading")
                : zh
                ? "未找到引擎文档。请在「引擎管理」指定本地引擎目录，或启动引擎后刷新。"
                : "No docs found. Configure engine_dir on Engine page or start the engine."}
            </div>
          ) : (
            <div style={{ maxHeight: 540, overflowY: "auto" }}>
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
                  onClick={() => readDoc(h.path, source)}
                >
                  <div className="item-main">
                    <div className="item-title" style={{ fontSize: 13 }}>
                      {h.title || h.path}
                    </div>
                    {h.title && h.title !== h.path && <div className="item-meta mono">{h.path}</div>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title={selected || (zh ? "文档内容" : "Document Reader")}>
          <div style={{ maxHeight: 580, overflowY: "auto", paddingRight: 4 }}>
            {content ? (
              <MarkdownView text={content} />
            ) : (
              <div className="empty-state">{zh ? "请选择左侧文档" : "Select a document from the list"}</div>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
};
