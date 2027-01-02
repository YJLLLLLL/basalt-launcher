import React, { useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icons";
import { MarkdownView } from "../components/MarkdownView";
import { Card, Chip, Switch } from "../components/Ui";
import { modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";

const STARTERS_ZH = [
  "介绍一下 Basalt 的 MoE 专家显存 / 内存 / 固态盘分层机制",
  "用 Python 写一段调用本地 OpenAI 兼容接口的流式请求脚本",
  "对比 int8 和 nvfp4 KV Cache 在长上下文场景下的显存与速度表现",
  "帮我检查如何配置 basalt_config.json 以提升多槽位并发吞吐",
];

const STARTERS_EN = [
  "Explain how Basalt tiers MoE experts across VRAM, RAM, and NVMe SSD",
  "Write a short Python streaming script for the local OpenAI-compatible API",
  "Compare int8 vs nvfp4 KV cache quantization for 128K context windows",
  "Suggest basalt_config.json tuning tips for multi-slot concurrent throughput",
];

export const ChatPage: React.FC = () => {
  const {
    connected,
    snapshot,
    props,
    settings,
    chatMessages,
    chatBusyReqId,
    chatSend,
    chatStop,
    chatClear,
    toast,
    t,
  } = useApp();

  const zh = settings.lang === "zh";
  const [input, setInput] = useState("");
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [saltyMode, setSaltyMode] = useState(false);
  const [thinking, setThinking] = useState(true);
  const [temperature, setTemperature] = useState("0.7");
  const [topP, setTopP] = useState("0.95");
  const [maxTokens, setMaxTokens] = useState("2048");
  const [showParams, setShowParams] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const listRef = useRef<HTMLDivElement>(null);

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
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [chatMessages]);

  const sendText = async (overrideText?: string) => {
    const txt = (overrideText ?? input).trim();
    if ((!txt && !imageUrl) || chatBusyReqId) return;
    if (!overrideText) setInput("");
    const img = overrideText ? null : imageUrl;
    if (!overrideText) setImageUrl(null);
    await chatSend({
      text: txt,
      imageUrl: img,
      model: loadedModel,
      saltyMode,
      thinking,
      temperature: Number(temperature) || 0.7,
      topP: Number(topP) || 0.95,
      maxTokens: Number(maxTokens) || 2048,
    });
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

  const copyReply = (id: string, text: string) => {
    if (!text) return;
    navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopiedId(id);
        toast(t("common.copied"));
        window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1800);
      })
      .catch(() => {});
  };

  const starters = zh ? STARTERS_ZH : STARTERS_EN;

  return (
    <div className="chat-layout">
      <Card>
        <div className="chat-toolbar">
          <div className="row-gap">
            <strong style={{ fontSize: 15 }}>{t("chat.title")}</strong>
            <Chip tone={loadedModel ? "blue" : "gray"}>
              {loadedModel ? modelDisplay(loadedModel) : t("top.unloaded")}
            </Chip>
            {chatBusyReqId && (
              <span className="row-gap" style={{ gap: 6, fontSize: 12, color: "var(--accent-text)", fontWeight: 600 }}>
                <span className="typing-dots">
                  <span />
                  <span />
                  <span />
                </span>
                <span>{zh ? "生成中（切页不断流）" : "Streaming…"}</span>
              </span>
            )}
          </div>
          <div className="row-gap" style={{ fontSize: 12.5 }}>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>Salty</span>
              <Switch checked={saltyMode} onChange={setSaltyMode} />
            </label>
            <label className="row-gap" style={{ gap: 6 }}>
              <span>{zh ? "思考" : "Thinking"}</span>
              <Switch checked={thinking} onChange={setThinking} />
            </label>
            <button type="button" className="btn btn-sm btn-secondary" onClick={() => setShowParams((v) => !v)}>
              {zh ? "采样参数" : "Params"}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              disabled={chatMessages.length === 0 && !chatBusyReqId}
              onClick={chatClear}
            >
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
        {chatMessages.length === 0 ? (
          <div className="chat-empty-hero">
            <div className="chat-empty-badge">
              <Icon name="chat" size={20} />
            </div>
            <div className="chat-empty-title">
              {loadedModel
                ? zh
                  ? `与 ${modelDisplay(loadedModel)} 对话`
                  : `Chat with ${modelDisplay(loadedModel)}`
                : zh
                ? "本地模型交互工作区"
                : "Local Model Chat"}
            </div>
            <div className="chat-empty-sub">
              {zh
                ? "支持 Markdown 代码高亮、思考过程折叠、视觉图片输入，以及切换其他页面时后台持续生成不断流。"
                : "Supports Markdown code rendering, collapsible reasoning, vision images, and persistent streaming across tabs."}
            </div>
            <div className="chat-starter-grid">
              {starters.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="chat-starter-chip"
                  disabled={!connected || !loadedModel || Boolean(chatBusyReqId)}
                  onClick={() => sendText(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          chatMessages.map((m) => {
            const isStreamingThis = chatBusyReqId === m.id;
            return (
              <div key={m.id} className={`chat-bubble ${m.role}`}>
                {m.imageUrl && (
                  <img
                    src={m.imageUrl}
                    alt="attachment"
                    style={{ maxWidth: 240, borderRadius: 9, display: "block", marginBottom: 8 }}
                  />
                )}
                {m.reasoning && (
                  <details className="chat-reasoning" open={!m.content}>
                    <summary>{zh ? "思考过程" : "Reasoning"}</summary>
                    <div style={{ marginTop: 6 }}>{m.reasoning}</div>
                  </details>
                )}
                {m.role === "assistant" ? (
                  <div className="chat-bubble-assistant-body">
                    {m.content ? (
                      <MarkdownView text={m.content} />
                    ) : isStreamingThis ? (
                      <span className="typing-dots" style={{ color: "var(--accent)" }}>
                        <span />
                        <span />
                        <span />
                      </span>
                    ) : null}
                  </div>
                ) : (
                  <div>{m.content}</div>
                )}
                {m.role === "assistant" && (isStreamingThis || m.meta || m.content) && (
                  <div className="chat-bubble-footer">
                    {isStreamingThis ? (
                      <span
                        className="chat-meta"
                        style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "var(--green-text)", fontWeight: 600 }}
                      >
                        <span
                          className="kpi-dot pulse"
                          style={{ background: "var(--green-bright)", color: "var(--green-bright)", width: 6.5, height: 6.5 }}
                        />
                        {snapshot?.live?.tok_s && snapshot.live.tok_s > 0
                          ? `${zh ? "正在生成" : "Generating"} · ${snapshot.live.tok_s.toFixed(1)} tok/s`
                          : zh
                          ? "正在生成…"
                          : "Generating…"}
                      </span>
                    ) : (
                      <span className="chat-meta">{m.meta || (zh ? "已完成" : "Done")}</span>
                    )}
                    {m.content && !isStreamingThis && (
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        style={{ padding: "2px 8px", height: 24, fontSize: 11.5 }}
                        onClick={() => copyReply(m.id, m.content)}
                      >
                        <Icon name="copy" size={12} />
                        {copiedId === m.id ? (zh ? "已复制" : "Copied") : t("common.copy")}
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      <div className="chat-composer-shell">
        {imageUrl && (
          <div className="row-gap" style={{ padding: "0 4px" }}>
            <Chip tone="blue">{zh ? "已附加图片" : "Image attached"}</Chip>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setImageUrl(null)}>
              {t("common.delete")}
            </button>
          </div>
        )}
        <textarea
          className="chat-composer-input"
          rows={2}
          value={input}
          placeholder={t("chat.placeholder")}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              sendText();
            }
          }}
        />
        <div className="chat-composer-bar">
          <div className="row-gap" style={{ gap: 8 }}>
            <label className="btn btn-sm btn-secondary" style={{ cursor: "pointer" }}>
              + {zh ? "图片" : "Image"}
              <input type="file" accept="image/*" hidden onChange={onPickImage} />
            </label>
            <span style={{ fontSize: 11.5, color: "var(--text-tertiary)" }}>
              {zh ? "Enter 发送 · Shift+Enter 换行" : "Enter to send · Shift+Enter for newline"}
            </span>
          </div>
          {chatBusyReqId ? (
            <button type="button" className="btn btn-sm btn-danger" onClick={chatStop}>
              <Icon name="stop" size={12} />
              {t("chat.stop")}
            </button>
          ) : (
            <button
              type="button"
              id="btn-chat-send"
              className="btn btn-sm btn-primary"
              disabled={!connected || !loadedModel || (!input.trim() && !imageUrl)}
              onClick={() => sendText()}
            >
              {t("chat.send")}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
