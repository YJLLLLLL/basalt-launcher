import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Card, Chip } from "../components/Ui";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface DocHit {
  path: string;
  title?: string;
  snippet?: string;
}

function renderInline(text: string): React.ReactNode {
  const parts: React.ReactNode[] = [];
  const regex = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = regex.exec(text)) !== null) {
    if (match.index > last) {
      parts.push(text.slice(last, match.index));
    }
    const tok = match[0];
    if (tok.startsWith("`") && tok.endsWith("`")) {
      parts.push(
        <code key={key++} className="md-inline-code">
          {tok.slice(1, -1)}
        </code>
      );
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      parts.push(<strong key={key++}>{tok.slice(2, -2)}</strong>);
    } else if (tok.startsWith("[")) {
      const m = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      if (m) {
        parts.push(
          <a key={key++} href={m[2]} target="_blank" rel="noreferrer" className="md-link">
            {m[1]}
          </a>
        );
      } else {
        parts.push(tok);
      }
    }
    last = match.index + tok.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

const MarkdownView: React.FC<{ text: string }> = ({ text }) => {
  const blocks = useMemo(() => {
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    const out: React.ReactNode[] = [];
    let i = 0;
    let key = 0;

    while (i < lines.length) {
      const line = lines[i];

      // Fenced code block
      if (line.trim().startsWith("```")) {
        const codeLines: string[] = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++; // skip closing ```
        out.push(
          <pre key={key++} className="code-block md-code-block">
            {codeLines.join("\n")}
          </pre>
        );
        continue;
      }

      // Blank line
      if (!line.trim()) {
        i++;
        continue;
      }

      // Headings
      const hm = /^(#{1,4})\s+(.+)$/.exec(line);
      if (hm) {
        const lvl = hm[1].length;
        const content = renderInline(hm[2]);
        if (lvl === 1) out.push(<h1 key={key++}>{content}</h1>);
        else if (lvl === 2) out.push(<h2 key={key++}>{content}</h2>);
        else if (lvl === 3) out.push(<h3 key={key++}>{content}</h3>);
        else out.push(<h4 key={key++}>{content}</h4>);
        i++;
        continue;
      }

      // Horizontal rule
      if (/^[-*_]{3,}\s*$/.test(line.trim())) {
        out.push(<hr key={key++} className="md-hr" />);
        i++;
        continue;
      }

      // Blockquote
      if (line.trim().startsWith(">")) {
        const qLines: string[] = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          qLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i++;
        }
        out.push(
          <blockquote key={key++} className="md-quote">
            {renderInline(qLines.join(" "))}
          </blockquote>
        );
        continue;
      }

      // Markdown table
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const parseCells = (row: string) =>
          row
            .trim()
            .replace(/^\||\|$/g, "")
            .split("|")
            .map((c) => c.trim());
        const headers = parseCells(line);
        i += 2;
        const rows: string[][] = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          rows.push(parseCells(lines[i]));
          i++;
        }
        out.push(
          <div key={key++} className="table-wrap" style={{ margin: "10px 0" }}>
            <table className="data-table">
              <thead>
                <tr>
                  {headers.map((h, ci) => (
                    <th key={ci}>{renderInline(h)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, ri) => (
                  <tr key={ri}>
                    {headers.map((_, ci) => (
                      <td key={ci}>{renderInline(r[ci] || "")}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
        continue;
      }

      // Unordered list
      if (/^\s*[-*+]\s+/.test(line)) {
        const items: string[] = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*+]\s+/, ""));
          i++;
        }
        out.push(
          <ul key={key++} className="md-list">
            {items.map((it, idx) => (
              <li key={idx}>{renderInline(it)}</li>
            ))}
          </ul>
        );
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const items: string[] = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
          i++;
        }
        out.push(
          <ol key={key++} className="md-list">
            {items.map((it, idx) => (
              <li key={idx}>{renderInline(it)}</li>
            ))}
          </ol>
        );
        continue;
      }

      // Paragraph
      const pLines: string[] = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !/^\s*[-*+]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !lines[i].trim().startsWith(">")
      ) {
        pLines.push(lines[i]);
        i++;
      }
      out.push(<p key={key++}>{renderInline(pLines.join(" "))}</p>);
    }

    return out;
  }, [text]);

  return <div className="md-body selectable">{blocks}</div>;
};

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

  const readDoc = useCallback(
    async (path: string, mode: "online" | "local") => {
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
        // Fallback to local doc read if online read failed
        if (mode === "online") {
          try {
            const txt = await invokeCmd<string>("docs_read_local", { path });
            setContent(txt);
            return;
          } catch {
            // ignore fallback failure
          }
        }
        setContent(String(e));
      }
    },
    []
  );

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
        // Fallback to local docs if engine returned empty list on blank query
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
