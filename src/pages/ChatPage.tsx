import React, { useEffect, useRef, useState } from "react";
import { Card, Chip, Switch } from "../components/Ui";
import { fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, listenEvent } from "../lib/tauri";

interface ChatMsg {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning?: string;
  imageUrl?: string;
  meta?: string;
}

const SALTY_SYSTEM =
  "You are Salty, the assistant built into Basalt Launcher. Basalt is a high-performance MoE LLM inference engine. Be concise, precise, and helpful when explaining configuration, performance, and troubleshooting.";

export const ChatPage: React.FC = () => {
  const { connected, snapshot, props, settings, toast, t } = useApp();
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [busyReqId, setBusyReqId] = useState<string | null>(null);
  const [saltyMode, setSaltyMode] = useState(false);
  const [thinking, setThinking] = useState(true);
  const [temperature, setTemperature] = useState("0.7");
  const [topP, setTopP] = useState("0.95");
  const [maxTokens, setMaxTokens] = useState("2048");
  const [showParams, setShowParams] = useState(false);

  const listRef = useRef<HTMLDivElement>(null);
  const activeReqRef = useRef<string | null>(null);
  const startAtRef = useRef<number>(0);

  const loadedModel =
    (snapshot?.models || []).find((m) => m.status?.value === "loaded")?.id ||
    snapshot?.engine?.model ||
    "";

  useEffect(() => {
    const p = (props as any)?.default_generation_settings?.params;
    if (p) {
      if (p.temperature !== undefined) setTemperature(String(p.temperature));
      if (p.top_p !== undefined) setTopP(String(p.top_p));
      if (p.max_tokens !== undefined) setMaxTokens(String(p.max_tokens));
    }
  }, [props]);

  useEffect(() => {
    let unsub: (() => void) | null = null;
    listenEvent<{ id: string; data?: any; error?: string; done?: boolean; aborted?: boolean }>(
      "chat-chunk",
      (ev) => {
        if (ev.id !== activeReqRef.current) return;
        if (ev.error) {
          setMessages((prev) =>
            prev.map((m) => (m.id === ev.id ? { ...m, content: m.content + `\n[Error] ${ev.error}` } : m))
          );
        }
        if (ev.data) {
          const choice = ev.data.choices?.[0];
          const delta = choice?.delta || {};
          const textPiece = typeof delta.content === "string" ? delta.content : "";
          const reasonPiece =
            typeof delta.reasoning_content === "string"
              ? delta.reasoning_content
              : typeof delta.reasoning === "string"
              ? delta.reasoning
              : "";
          const timings = ev.data.timings;
          const usage = ev.data.usage;

          if (textPiece || reasonPiece || timings || usage) {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== ev.id) return m;
                let meta = m.meta;
                if (timings?.predicted_per_second) {
                  meta = `${fmtNum(timings.predicted_per_second, 1)} tok/s · ${timings.predicted_n || usage?.completion_tokens || 0} tok`;
                } else if (usage?.completion_tokens) {
                  const dt = Math.max(0.05, (Date.now() - startAtRef.current) / 1000);
                  meta = `${fmtNum(usage.completion_tokens / dt, 1)} tok/s · ${usage.completion_tokens} tok`;
                }
                return {
                  ...m,
                  content: m.content + textPiece,
                  reasoning: (m.reasoning || "") + reasonPiece,
                  meta,
                };
              })
            );
          }
        }
        if (ev.done) {
          activeReqRef.current = null;
          setBusyReqId(null);
        }
      }
    ).then((u) => {
      unsub = u;
    });
    return () => {
      if (unsub) unsub();
    };
  }, []);

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages]);

  const send = async () => {
    const txt = input.trim();
    if ((!txt && !imageUrl) || busyReqId) return;
    if (!connected || !loadedModel) {
      toast(settings.lang === "zh" ? "引擎未连接或未加载模型" : "Engine offline or no model loaded");
      return;
    }

    const userMsg: ChatMsg = {
      id: `u-${Date.now()}`,
      role: "user",
      content: txt,
      imageUrl: imageUrl || undefined,
    };
    const reqId = `a-${Date.now()}`;
    const asstMsg: ChatMsg = { id: reqId, role: "assistant", content: "", reasoning: "" };

    const history = [...messages, userMsg];
    setMessages([...history, asstMsg]);
    setInput("");
    setImageUrl(null);
    setBusyReqId(reqId);
    activeReqRef.current = reqId;
    startAtRef.current = Date.now();

    const apiMessages: Array<Record<string, unknown>> = [];
    if (saltyMode) {
      apiMessages.push({ role: "system", content: SALTY_SYSTEM });
    }
    for (const m of history) {
      if (m.imageUrl) {
        apiMessages.push({
          role: m.role,
          content: [
            { type: "text", text: m.content || "Describe this image." },
            { type: "image_url", image_url: { url: m.imageUrl } },
          ],
        });
      } else {
        apiMessages.push({ role: m.role, content: m.content });
      }
    }

    const body: Record<string, unknown> = {
      model: loadedModel,
      messages: apiMessages,
      stream: true,
      temperature: Number(temperature) || 0.7,
      top_p: Number(topP) || 0.95,
      max_tokens: Number(maxTokens) || 2048,
      chat_template_kwargs: { enable_thinking: thinking },
    };

    try {
      await invokeCmd("chat_stream_start", { requestId: reqId, body });
    } catch (e) {
      activeReqRef.current = null;
      setBusyReqId(null);
      toast(String(e));
    }
  };

  const stop = async () => {
    if (!busyReqId) return;
    await invokeCmd("chat_stream_abort", { requestId: busyReqId }).catch(() => {});
    activeReqRef.current = null;
    setBusyReqId(null);
  };

  const onPickImage = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") setImageUrl(reader.result);
    };
    reader.readAsDataURL(file);
    e.target.value = "";
  };

  return (
    <div className="chat-layout">
      <Card>
        <div className="chat-toolbar">
          <div className="row-gap">
            <strong style={{ fontSize: 15 }}>{t("chat.title")}</strong>
            <Chip tone={loadedModel ? "blue" : "gray"}>
              {loadedModel ? modelDisplay(loadedModel) : t("top.unloaded")}
            </Chip>
          </div>
          <div className="row-gap" style={{ fontSize: 12.5 }}>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>Salty</span>
              <Switch checked={saltyMode} onChange={setSaltyMode} />
            </label>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>{settings.lang === "zh" ? "思考" : "Thinking"}</span>
              <Switch checked={thinking} onChange={setThinking} />
            </label>
            <button type="button" className="btn btn-sm btn-secondary" onClick={() => setShowParams((v) => !v)}>
              {settings.lang === "zh" ? "采样参数" : "Params"}
            </button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setMessages([])}>
              {t("common.clear")}
            </button>
          </div>
        </div>

        {showParams && (
          <div className="grid-3" style={{ marginTop: 12, paddingTop: 12, borderTop: "1px solid var(--border-hairline)" }}>
            <div>
              <label className="field-label">Temperature</label>
              <input className="input mono" value={temperature} onChange={(e) => setTemperature(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Top P</label>
              <input className="input mono" value={topP} onChange={(e) => setTopP(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Max Tokens</label>
              <input className="input mono" value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} />
            </div>
          </div>
        )}
      </Card>

      <div className="card chat-messages" ref={listRef}>
        {messages.length === 0 ? (
          <div className="empty-state" style={{ margin: "auto" }}>
            {settings.lang === "zh"
              ? "直接开始与当前加载的模型对话，支持流式输出与图像附件。"
              : "Start chatting with the loaded model. Supports streaming responses and vision attachments."}
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`chat-bubble ${m.role}`}>
              {m.imageUrl && (
                <img
                  src={m.imageUrl}
                  alt="attachment"
                  style={{ maxWidth: 220, borderRadius: 8, display: "block", marginBottom: 8 }}
                />
              )}
              {m.reasoning && (
                <details className="chat-reasoning" open={!m.content}>
                  <summary>{settings.lang === "zh" ? "思考过程" : "Reasoning"}</summary>
                  <div style={{ marginTop: 6 }}>{m.reasoning}</div>
                </details>
              )}
              <div>{m.content || (busyReqId === m.id ? "…" : "")}</div>
              {m.meta && <div className="chat-meta">{m.meta}</div>}
            </div>
          ))
        )}
      </div>

      <Card>
        {imageUrl && (
          <div className="row-gap" style={{ marginBottom: 8 }}>
            <Chip tone="blue">{settings.lang === "zh" ? "已附加图片" : "Image attached"}</Chip>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setImageUrl(null)}>
              {t("common.delete")}
            </button>
          </div>
        )}
        <div className="chat-composer">
          <label className="btn btn-secondary" style={{ cursor: "pointer" }}>
            + {settings.lang === "zh" ? "图片" : "Image"}
            <input type="file" accept="image/*" hidden onChange={onPickImage} />
          </label>
          <textarea
            className="textarea"
            style={{ minHeight: 42, maxHeight: 150, flex: 1 }}
            rows={1}
            value={input}
            placeholder={t("chat.placeholder")}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          {busyReqId ? (
            <button type="button" className="btn btn-danger" onClick={stop}>
              {t("chat.stop")}
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!connected || !loadedModel || (!input.trim() && !imageUrl)}
              onClick={send}
            >
              {t("chat.send")}
            </button>
          )}
        </div>
      </Card>
    </div>
  );
};
