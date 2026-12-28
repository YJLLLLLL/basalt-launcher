import React, { useMemo } from "react";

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

export const MarkdownView: React.FC<{ text: string }> = ({ text }) => {
  const blocks = useMemo(() => {
    const lines = (text || "").replace(/\r\n/g, "\n").split("\n");
    const out: React.ReactNode[] = [];
    let i = 0;
    let key = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (line.trim().startsWith("```")) {
        const codeLines: string[] = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++;
        out.push(
          <pre key={key++} className="code-block md-code-block">
            {codeLines.join("\n")}
          </pre>
        );
        continue;
      }

      if (!line.trim()) {
        i++;
        continue;
      }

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

      if (/^[-*_]{3,}\s*$/.test(line.trim())) {
        out.push(<hr key={key++} className="md-hr" />);
        i++;
        continue;
      }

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
