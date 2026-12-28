import React from "react";
import { modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { Icon } from "./Icons";

export const Topbar: React.FC = () => {
  const {
    version,
    localMode,
    settings,
    connected,
    engineProc,
    snapshot,
    launcherUpdate,
    engineUpdate,
    t,
    navigate,
    setConnectModalOpen,
    setUpdateModalOpen,
    startEngine,
    stopEngine,
  } = useApp();

  const models = snapshot?.models || [];
  const loaded = models.find((m) => m.status?.value === "loaded");
  const loading = models.find((m) => m.status?.value === "loading" || m.status?.value === "starting");
  const liveState = snapshot?.live?.state || "idle";
  const busy = liveState === "reading" || liveState === "generating";
  const weightsIn = loaded
    ? true
    : loading || models.length > 0
    ? false
    : ["ready", "reading", "generating"].includes(liveState);

  let dotTone: "on" | "warn" | "err" | "gray" = "err";
  let statusLine = t("top.unreachable");

  if (engineProc.state === "stopping") {
    dotTone = "warn";
    statusLine = t("top.stopping");
  } else if ((engineProc.state === "starting" || engineProc.state === "running") && !weightsIn) {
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
      dotTone = "warn";
      statusLine = `${t("top.loading")} · ${name}`;
    } else if (weightsIn) {
      dotTone = busy ? "warn" : "on";
      const phase =
        liveState === "reading"
          ? ` · ${t("top.reading")}`
          : liveState === "generating"
          ? ` · ${t("top.generating")}`
          : "";
      statusLine = `${t("top.ready")} · ${name}${ctxStr}${phase}`;
    } else {
      dotTone = "err";
      statusLine = `${t("top.unloaded")} · ${name}`;
    }
  } else if (engineProc.state === "idle" && localMode) {
    dotTone = "gray";
    statusLine = t("top.unreachable");
  }

  const engineRunning =
    engineProc.state === "starting" || engineProc.state === "running" || engineProc.state === "ready" || connected;
  const launcherLatest = launcherUpdate?.latest || "";
  const launcherPendingReady =
    Boolean(settings.pending_update) && Boolean(launcherLatest) && settings.pending_version === launcherLatest;
  const hasLauncherUpdate =
    launcherUpdate?.state === "outdated" && (launcherPendingReady || settings.skip_version !== launcherLatest);
  const hasEngineUpdate = engineUpdate?.state === "outdated";

  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="brand">
          <div className="brand-logo">
            <Icon name="logo" size={16} />
          </div>
          <span className="brand-name">{t("app.title")}</span>
          <span className="brand-ver">v{version}</span>
        </div>

        <div className="topbar-divider" />

        <div className="status-banner" title={statusLine}>
          <span className={`status-dot ${dotTone}`} />
          <span className="status-text">{statusLine}</span>
          <span className="status-url">{settings.upstream}</span>
        </div>
      </div>

      <div className="topbar-actions">
        {hasEngineUpdate && (
          <button
            type="button"
            id="btn-top-engine-update"
            className="btn btn-sm btn-secondary"
            onClick={() => navigate("eng")}
            title={
              settings.lang === "zh"
                ? `发现 Basalt 引擎新版本 ${engineUpdate?.latest}`
                : `Basalt Engine ${engineUpdate?.latest} available`
            }
          >
            <Icon name="download" size={14} />
            {settings.lang === "zh" ? `引擎 ${engineUpdate?.latest}` : `Engine ${engineUpdate?.latest}`}
          </button>
        )}

        {hasLauncherUpdate && (
          <button
            type="button"
            id="btn-top-update"
            className="btn btn-sm btn-primary"
            onClick={() => setUpdateModalOpen(true)}
          >
            <Icon name="download" size={14} />
            {launcherPendingReady
              ? settings.lang === "zh"
                ? `重启更新 ${launcherLatest}`
                : `Restart ${launcherLatest}`
              : `${t("top.update")} ${launcherLatest}`}
          </button>
        )}

        {localMode &&
          (engineRunning ? (
            <button type="button" id="btn-top-stop" className="btn btn-sm btn-danger" onClick={stopEngine}>
              <Icon name="stop" size={13} />
              {t("top.stop")}
            </button>
          ) : (
            <button type="button" id="btn-top-start" className="btn btn-sm btn-success" onClick={startEngine}>
              <Icon name="play" size={13} />
              {t("top.start")}
            </button>
          ))}

        <button
          type="button"
          id="btn-top-connect"
          className="btn btn-sm btn-secondary"
          onClick={() => setConnectModalOpen(true)}
        >
          <Icon name="plug" size={14} />
          {t("top.connect")}
        </button>
      </div>
    </header>
  );
};
