import React, { useEffect, useRef, useState } from "react";
import appIconUrl from "../assets/app-icon.png";
import { fmtKt, fmtNum, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, listenEvent } from "../lib/tauri";
import { Icon } from "./Icons";
import { Chip } from "./Ui";

export const Topbar: React.FC = () => {
  const {
    version,
    localMode,
    settings,
    connected,
    engineProc,
    snapshot,
    switchingModelId,
    launcherUpdate,
    engineUpdate,
    t,
    navigate,
    quickSwitchModel,
    quickUnloadModel,
    setConnectModalOpen,
    setUpdateModalOpen,
    setEngineUpdateModalOpen,
    startEngine,
    stopEngine,
  } = useApp();

  const [isMaximized, setIsMaximized] = useState(false);
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const switcherRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | null = null;
    invokeCmd<boolean>("win_is_maximized")
      .then((v) => {
        if (alive && typeof v === "boolean") setIsMaximized(v);
      })
      .catch(() => {});
    listenEvent<{ maximized: boolean }>("window-maximized", (p) => {
      if (alive) setIsMaximized(Boolean(p?.maximized));
    })
      .then((fn) => {
        if (alive) unlisten = fn;
        else fn();
      })
      .catch(() => {});
    return () => {
      alive = false;
      if (unlisten) unlisten();
    };
  }, []);

  useEffect(() => {
    if (!switcherOpen) return;
    const onDown = (e: MouseEvent) => {
      if (switcherRef.current && !switcherRef.current.contains(e.target as Node)) {
        setSwitcherOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSwitcherOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [switcherOpen]);

  const handleMinimize = () => {
    invokeCmd("win_minimize").catch(() => {});
  };

  const handleToggleMaximize = () => {
    invokeCmd<boolean>("win_toggle_maximize")
      .then((v) => {
        if (typeof v === "boolean") setIsMaximized(v);
      })
      .catch(() => {});
  };

  const handleClose = () => {
    invokeCmd("win_close").catch(() => {});
  };

  const models = snapshot?.models || [];
  const loaded = models.find((m) => m.status?.value === "loaded");
  const loading = models.find((m) => m.status?.value === "loading" || m.status?.value === "starting");
  const liveState = snapshot?.live?.state || "idle";
  const weightsIn = loaded
    ? true
    : loading || models.length > 0
    ? false
    : ["ready", "reading", "generating"].includes(liveState);

  let bannerState: "stopping" | "starting" | "loading" | "reading" | "generating" | "ready" | "error" | "offline" =
    "offline";
  let dotTone: "on" | "reading" | "loading" | "warn" | "err" | "gray" = "err";
  let statusLine = t("top.unreachable");

  if (engineProc.state === "stopping") {
    bannerState = "stopping";
    dotTone = "warn";
    statusLine = t("top.stopping");
  } else if ((engineProc.state === "starting" || engineProc.state === "running") && !weightsIn) {
    bannerState = "starting";
    dotTone = "warn";
    const sec = engineProc.started_at ? Math.max(0, Math.floor(Date.now() / 1000 - engineProc.started_at)) : 0;
    statusLine = `${t("top.starting")} · ${sec}s`;
  } else if (connected && snapshot) {
    const name = modelDisplay(loaded?.id || snapshot.engine?.model) || (settings.lang === "zh" ? "无模型" : "No model");
    const ctx =
      snapshot.engine?.context ??
      snapshot.engine?.max_context ??
      snapshot.engine?.context_length ??
      snapshot.engine?.n_ctx ??
      loaded?.context_length ??
      loaded?.meta?.n_ctx;
    const ctxStr = ctx ? ` · ctx ${Number(ctx).toLocaleString()}` : "";

    if (loading) {
      bannerState = "loading";
      dotTone = "loading";
      statusLine = `${t("top.loading")} · ${name}`;
    } else if (weightsIn) {
      if (liveState === "reading") {
        bannerState = "reading";
        dotTone = "reading";
        statusLine = `${t("top.reading")} · ${name}${ctxStr}`;
      } else if (liveState === "generating") {
        bannerState = "generating";
        dotTone = "on";
        statusLine = `${t("top.generating")} · ${name}${ctxStr}`;
      } else {
        bannerState = "ready";
        dotTone = "on";
        statusLine = `${t("top.ready")} · ${name}${ctxStr}`;
      }
    } else {
      bannerState = "error";
      dotTone = "err";
      statusLine = `${t("top.unloaded")} · ${name}`;
    }
  } else if (engineProc.state === "failed") {
    bannerState = "error";
    dotTone = "err";
    statusLine = settings.lang === "zh" ? "启动失败" : "Engine failed";
  } else if (engineProc.state === "idle" && localMode) {
    bannerState = "offline";
    dotTone = "gray";
    statusLine = t("top.unreachable");
  }

  // Smooth 900ms sticky hold on generating/reading so brief SSE micro-pauses never snap-reset Topbar liquid flow
  const [heldActiveState, setHeldActiveState] = useState<"generating" | "reading" | null>(null);
  const holdTimerRef = useRef<number | null>(null);
  useEffect(() => {
    if (bannerState === "generating" || bannerState === "reading") {
      if (holdTimerRef.current !== null) {
        window.clearTimeout(holdTimerRef.current);
        holdTimerRef.current = null;
      }
      setHeldActiveState(bannerState);
    } else if (bannerState === "ready") {
      if (heldActiveState !== null && holdTimerRef.current === null) {
        holdTimerRef.current = window.setTimeout(() => {
          holdTimerRef.current = null;
          setHeldActiveState(null);
        }, 900);
      }
    } else {
      if (holdTimerRef.current !== null) {
        window.clearTimeout(holdTimerRef.current);
        holdTimerRef.current = null;
      }
      setHeldActiveState(null);
    }
  }, [bannerState, heldActiveState]);

  useEffect(() => {
    return () => {
      if (holdTimerRef.current !== null) window.clearTimeout(holdTimerRef.current);
    };
  }, []);

  const visualBannerState =
    bannerState === "ready" && heldActiveState ? heldActiveState : bannerState;

  const prefillLive =
    typeof snapshot?.live?.prefill_tok_s_mean === "number" && snapshot.live.prefill_tok_s_mean > 0
      ? snapshot.live.prefill_tok_s_mean
      : typeof snapshot?.live?.prefill_tok_s === "number" && snapshot.live.prefill_tok_s > 0
      ? snapshot.live.prefill_tok_s
      : 0;
  const decodeLive = typeof snapshot?.live?.tok_s === "number" && snapshot.live.tok_s > 0 ? snapshot.live.tok_s : 0;

  const engineRunning =
    engineProc.state === "starting" || engineProc.state === "running" || engineProc.state === "ready" || connected;
  const launcherLatest = launcherUpdate?.latest || "";
  const launcherPendingReady =
    Boolean(settings.pending_update) && Boolean(launcherLatest) && settings.pending_version === launcherLatest;
  const hasLauncherUpdate =
    launcherUpdate?.state === "outdated" && (launcherPendingReady || settings.skip_version !== launcherLatest);
  const hasEngineUpdate = engineUpdate?.state === "outdated";
  const zh = settings.lang === "zh";
  const canQuickSwitch = connected && models.length > 0;
  const dotPulse =
    bannerState === "ready" ||
    bannerState === "generating" ||
    bannerState === "reading" ||
    bannerState === "starting" ||
    bannerState === "loading";

  return (
    <header className="topbar" data-tauri-drag-region>
      <div className="topbar-left" data-tauri-drag-region>
        <div className="brand" data-tauri-drag-region>
          <div className="brand-logo" data-tauri-drag-region>
            <img
              src={appIconUrl}
              alt="Basalt Launcher"
              className="brand-logo-img"
              draggable={false}
              data-tauri-drag-region
            />
          </div>
          <span className="brand-name" data-tauri-drag-region>
            {t("app.title")}
          </span>
          <span className="brand-ver" data-tauri-drag-region>
            v{version}
          </span>
        </div>

        <div className="topbar-divider" data-tauri-drag-region />

        <div className="top-switcher-anchor" ref={switcherRef}>
          <button
            type="button"
            id="btn-top-model-switcher"
            className={`status-banner state-${visualBannerState} ${canQuickSwitch ? "clickable" : ""} ${
              switcherOpen ? "open" : ""
            }`}
            title={
              canQuickSwitch
                ? zh
                  ? `${statusLine}（点击快速切换模型）`
                  : `${statusLine} (Click to switch model)`
                : statusLine
            }
            onClick={() => {
              if (canQuickSwitch) setSwitcherOpen((v) => !v);
            }}
            aria-expanded={canQuickSwitch ? switcherOpen : undefined}
          >
            <span className={`status-dot ${dotTone} ${dotPulse ? "pulse" : ""}`} />
            <span className="status-text">{statusLine}</span>
            {visualBannerState === "generating" && decodeLive > 0 && (
              <span className="status-rate tabular">{fmtNum(decodeLive, 1)} tok/s</span>
            )}
            {visualBannerState === "reading" && prefillLive > 0 && (
              <span className="status-rate reading tabular">{fmtNum(prefillLive, 0)} tok/s</span>
            )}
            <span className="status-url">{settings.upstream}</span>
            {canQuickSwitch && <span className="status-caret">▾</span>}
          </button>

          {switcherOpen && canQuickSwitch && (
            <div className="top-switcher-popover" role="menu" aria-label={zh ? "快速切换模型" : "Quick Model Switcher"}>
              <div className="top-switcher-head">
                <span>{zh ? "快速切换模型" : "Quick Model Switcher"}</span>
                <span className="tabular">{zh ? `${models.length} 个已配置` : `${models.length} configured`}</span>
              </div>
              <div className="top-switcher-list">
                {models.map((m) => {
                  const isLoaded = m.status?.value === "loaded";
                  const isBusyThis = switchingModelId === m.id;
                  const ctxVal = m.context_length || m.meta?.n_ctx;
                  return (
                    <div key={m.id} className={`top-switcher-item ${isLoaded ? "active" : ""}`}>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className="row-gap" style={{ gap: 6, flexWrap: "nowrap" }}>
                          <span
                            style={{
                              fontSize: 12.5,
                              fontWeight: 650,
                              color: "var(--text-primary)",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                            }}
                            title={m.id}
                          >
                            {modelDisplay(m.id)}
                          </span>
                          {isLoaded && <Chip tone="green">{zh ? "当前" : "Loaded"}</Chip>}
                        </div>
                        {ctxVal && (
                          <div style={{ fontSize: 11, color: "var(--text-tertiary)", marginTop: 2 }}>
                            ctx {fmtKt(ctxVal)}
                          </div>
                        )}
                      </div>
                      {isLoaded ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          disabled={Boolean(switchingModelId)}
                          onClick={async () => {
                            await quickUnloadModel(m.id);
                            setSwitcherOpen(false);
                          }}
                        >
                          {isBusyThis ? "…" : zh ? "卸载" : "Unload"}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          disabled={Boolean(switchingModelId)}
                          onClick={async () => {
                            await quickSwitchModel(m.id);
                            setSwitcherOpen(false);
                          }}
                        >
                          {isBusyThis ? (zh ? "切换中…" : "Loading…") : zh ? "切换" : "Load"}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
              <div className="top-switcher-foot">
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    setSwitcherOpen(false);
                    navigate("models");
                  }}
                >
                  {zh ? "前往模型管理 →" : "Manage Models →"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    setSwitcherOpen(false);
                    setConnectModalOpen(true);
                  }}
                >
                  {zh ? "连接设置" : "Connection"}
                </button>
              </div>
            </div>
          )}
        </div>

        <div className="topbar-drag-spacer" data-tauri-drag-region />
      </div>

      <div className="topbar-actions">
        {hasEngineUpdate && (
          <button
            type="button"
            id="btn-top-engine-update"
            className="btn btn-sm btn-glass"
            onClick={() => {
              if (engineUpdate?.release) setEngineUpdateModalOpen(true);
              else navigate("eng");
            }}
            title={
              zh
                ? `发现 Basalt 引擎新版本 ${engineUpdate?.latest}，点击查看更新并安装`
                : `Basalt Engine ${engineUpdate?.latest} available`
            }
          >
            <Icon name="download" size={13} />
            {zh ? `引擎 ${engineUpdate?.latest}` : `Engine ${engineUpdate?.latest}`}
          </button>
        )}

        {hasLauncherUpdate && (
          <button
            type="button"
            id="btn-top-update"
            className="btn btn-sm btn-primary"
            onClick={() => setUpdateModalOpen(true)}
          >
            <Icon name="download" size={13} />
            {launcherPendingReady
              ? zh
                ? `重启更新 ${launcherLatest}`
                : `Restart ${launcherLatest}`
              : `${t("top.update")} ${launcherLatest}`}
          </button>
        )}

        {localMode &&
          (engineRunning ? (
            <button type="button" id="btn-top-stop" className="btn btn-sm btn-danger" onClick={stopEngine}>
              <Icon name="stop" size={12} />
              {t("top.stop")}
            </button>
          ) : (
            <button type="button" id="btn-top-start" className="btn btn-sm btn-success" onClick={startEngine}>
              <Icon name="play" size={12} />
              {t("top.start")}
            </button>
          ))}

        <button
          type="button"
          id="btn-top-connect"
          className="btn btn-sm btn-glass"
          onClick={() => setConnectModalOpen(true)}
        >
          <Icon name="plug" size={13} />
          {t("top.connect")}
        </button>

        <div className="win-controls-divider" />

        <div className="win-controls" aria-label={zh ? "窗口控制" : "Window Controls"}>
          <button
            type="button"
            id="btn-win-min"
            className="win-btn"
            title={zh ? "最小化" : "Minimize"}
            aria-label={zh ? "最小化" : "Minimize"}
            onClick={handleMinimize}
          >
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.35">
              <path d="M1.5 6h9" strokeLinecap="round" />
            </svg>
          </button>
          <button
            type="button"
            id="btn-win-max"
            className="win-btn"
            title={isMaximized ? (zh ? "还原窗口" : "Restore") : zh ? "最大化" : "Maximize"}
            aria-label={isMaximized ? (zh ? "还原窗口" : "Restore") : zh ? "最大化" : "Maximize"}
            onClick={handleToggleMaximize}
          >
            {isMaximized ? (
              <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
                <rect x="1.8" y="3.6" width="6.6" height="6.6" rx="1" />
                <path d="M3.8 3.6V2.6a1 1 0 0 1 1-1h4.6a1 1 0 0 1 1 1v4.6a1 1 0 0 1-1 1H8.4" />
              </svg>
            ) : (
              <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.25">
                <rect x="2" y="2" width="8" height="8" rx="1.2" />
              </svg>
            )}
          </button>
          <button
            type="button"
            id="btn-win-close"
            className="win-btn win-btn-close"
            title={zh ? "关闭" : "Close"}
            aria-label={zh ? "关闭" : "Close"}
            onClick={handleClose}
          >
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.35">
              <path d="M2.2 2.2l7.6 7.6M9.8 2.2l-7.6 7.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      </div>
    </header>
  );
};
