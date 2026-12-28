import React, { useRef, useState } from "react";
import { Card, Chip } from "../components/Ui";
import { fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { BenchRowResult } from "../lib/types";

const BENCH_CASES: Array<{
  id: "conv" | "struct" | "prose" | "prefill";
  titleZh: string;
  titleEn: string;
  descZh: string;
  descEn: string;
}> = [
  {
    id: "conv",
    titleZh: "技术问答（B-tree vs LSM）",
    titleEn: "Technical Conversation",
    descZh: "约 600 词结构化解释，考察常规推理与草稿加速",
    descEn: "600-word explanation evaluating decode speed and speculative drafting",
  },
  {
    id: "struct",
    titleZh: "结构化 JSON 输出",
    titleEn: "Structured JSON (200 rows)",
    descZh: "200 条严格 JSON 对象数组，考察长输出稳定性与接受率",
    descEn: "200-object JSON array measuring sustained decode and acceptance",
  },
  {
    id: "prose",
    titleZh: "长篇散文（Odyssey）",
    titleEn: "Long-Form Prose",
    descZh: "开放式文本生成，衡量自然语言熵下的真实吞吐",
    descEn: "Essay generation under natural language entropy",
  },
  {
    id: "prefill",
    titleZh: "长上下文 Prefill (~16.7k tok)",
    titleEn: "Long Context Prefill (~16.7k tok)",
    descZh: "确定性种子文档，衡量首字前提示词吞吐（Prompt tok/s）",
    descEn: "Deterministic ~16.7k-token document measuring prefill throughput",
  },
];

function deterministicFiller(chars = 32700): string {
  let state = 20260910 >>> 0;
  const rnd = () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state) >>> 0;
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const syl = ["ba", "ko", "ne", "tri", "su", "mx", "dh", "ra", "qu", "li", "vo", "ze", "pro", "net", "sync", "dat", "mon", "gw", "ssl", "rpc"];
  const words = ["service", "gateway", "remote", "control", "protocol", "server", "agent", "daemon", "transfer", "session", "monitor", "relay"];
  const pick = <T,>(a: T[]) => a[Math.floor(rnd() * a.length)];
  const parts: string[] = [];
  let len = 0;
  while (len < chars) {
    const nm = Array.from({ length: 3 + Math.floor(rnd() * 3) }, () => pick(syl)).join("");
    const port = 1 + Math.floor(rnd() * 65535);
    const proto = rnd() < 0.5 ? "tcp" : "udp";
    const line = `${nm}\t${port}/${proto}\t# ${pick(words)} ${pick(words)}\n`;
    parts.push(line);
    len += line.length;
  }
  return parts.join("").slice(0, chars);
}

function buildBenchBody(id: "conv" | "struct" | "prose" | "prefill", model: string) {
  if (id === "prefill") {
    return {
      model,
      messages: [
        {
          role: "user",
          content: `Document ${Date.now()}:\n${deterministicFiller()}\n\nIn one sentence, what is this document?`,
        },
      ],
      max_tokens: 32,
      temperature: 0,
      chat_template_kwargs: { enable_thinking: false },
    };
  }
  const map = {
    conv: [
      "Explain how a B-tree differs from an LSM tree, with a worked example of each. About 600 words.",
      1200,
      0.6,
    ],
    struct: [
      'Output a JSON array of 200 objects, no prose, no fence. Keys in order: "id" (1..200), "name" ("item_"+id), "category" (cycle alpha,beta,gamma,delta), "value" (id*7), "active" (true if id even), "tags" (["t1","t2"]). Start with [ end with ].',
      4096,
      0,
    ],
    prose: ["Write an essay on the Odyssey.", 1200, 0.6],
  } as const;
  const [prompt, max_tokens, temperature] = map[id];
  return {
    model,
    messages: [{ role: "user", content: prompt }],
    max_tokens,
    temperature,
    chat_template_kwargs: { enable_thinking: false },
  };
}

export const BenchmarkPage: React.FC = () => {
  const { connected, snapshot, settings, patchSettings, toast, t } = useApp();
  const [running, setRunning] = useState(false);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [rows, setRows] = useState<Record<string, BenchRowResult>>(settings.bench?.rows || {});
  const cancelRef = useRef(false);

  const loadedModel =
    (snapshot?.models || []).find((m) => m.status?.value === "loaded")?.id ||
    snapshot?.engine?.model ||
    "";

  const runSuite = async () => {
    if (!connected || !loadedModel) {
      toast(settings.lang === "zh" ? "请先启动引擎并加载模型" : "Load a model before running benchmarks");
      return;
    }
    cancelRef.current = false;
    setRunning(true);
    const out: Record<string, BenchRowResult> = {};
    setRows({});

    for (const c of BENCH_CASES) {
      if (cancelRef.current) break;
      setActiveId(c.id);
      const t0 = performance.now();
      try {
        const resp = await invokeCmd<any>("api_post", {
          path: "/v1/chat/completions",
          body: buildBenchBody(c.id, loadedModel),
        });
        const wallSec = Math.max(0.05, (performance.now() - t0) / 1000);
        const tm = resp?.timings || {};
        const u = resp?.usage || {};
        const predN = tm.predicted_n || u.completion_tokens || 0;
        const promptN = tm.prompt_n || u.prompt_tokens || 0;
        const dn = tm.draft_n || 0;
        const da = tm.draft_n_accepted || 0;
        const acc = dn > 0 ? (100 * da) / dn : null;
        const dlen = dn > 0 && predN > da ? predN / (predN - da) : null;

        out[c.id] =
          c.id === "prefill"
            ? { tps: tm.prompt_per_second || promptN / wallSec, n: promptN, est: !tm.prompt_per_second }
            : { tps: tm.predicted_per_second || predN / wallSec, n: predN, acc, len: dlen, est: !tm.predicted_per_second };
        setRows({ ...out });
      } catch (e) {
        toast(`${c.id}: ${String(e)}`);
        break;
      }
    }

    setActiveId(null);
    setRunning(false);
    if (Object.keys(out).length > 0) {
      await patchSettings({
        bench: { at: Math.floor(Date.now() / 1000), model: modelDisplay(loadedModel), rows: out },
      });
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("bench.title")}</h1>
          <div className="page-sub">{t("bench.sub")}</div>
        </div>
        {running ? (
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => {
              cancelRef.current = true;
            }}
          >
            {t("common.cancel")}
          </button>
        ) : (
          <button type="button" className="btn btn-primary" disabled={!connected || !loadedModel} onClick={runSuite}>
            {t("bench.run")}
          </button>
        )}
      </div>

      <Card
        title={loadedModel ? modelDisplay(loadedModel) : t("top.unloaded")}
        subtitle={
          settings.bench?.at
            ? `${settings.lang === "zh" ? "上次记录" : "Last run"}: ${new Date(
                settings.bench.at * 1000
              ).toLocaleString()} · ${settings.bench.model}`
            : undefined
        }
      >
        {BENCH_CASES.map((c) => {
          const r = rows[c.id];
          const isCur = activeId === c.id;
          return (
            <div key={c.id} className="item-row">
              <div className="item-main">
                <div className="item-title">
                  <span>{settings.lang === "zh" ? c.titleZh : c.titleEn}</span>
                  {isCur && <Chip tone="blue">{settings.lang === "zh" ? "评测中…" : "Running…"}</Chip>}
                </div>
                <div className="item-meta">{settings.lang === "zh" ? c.descZh : c.descEn}</div>
              </div>
              <div className="row-gap tabular" style={{ fontWeight: 700, fontSize: 14 }}>
                {r ? (
                  <>
                    <span style={{ color: "var(--accent-text)" }}>
                      {fmtNum(r.tps, c.id === "prefill" ? 0 : 1)} tok/s
                    </span>
                    {r.acc !== undefined && r.acc !== null && (
                      <Chip tone="green">
                        acc {fmtNum(r.acc, 0)}% · {fmtNum(r.len, 2)}x
                      </Chip>
                    )}
                  </>
                ) : (
                  <span style={{ color: "var(--text-tertiary)" }}>–</span>
                )}
              </div>
            </div>
          );
        })}
      </Card>
    </div>
  );
};
