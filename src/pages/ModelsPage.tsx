import React, { useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip } from "../components/Ui";
import { fmtGiB, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { LocalModelFile } from "../lib/types";

export const ModelsPage: React.FC = () => {
  const {
    connected,
    snapshot,
    settings,
    localModels,
    refreshLocalModels,
    refreshEngineCache,
    confirm,
    toast,
    t,
  } = useApp();
  const zh = settings.lang === "zh";
  const [busyId, setBusyId] = useState<string | null>(null);
  const [switchElapsed, setSwitchElapsed] = useState(0);
  const [switchError, setSwitchError] = useState("");
  const [manualId, setManualId] = useState("");
  const localFiles = localModels;

  const refreshLocal = () => refreshLocalModels(true);

  useEffect(() => {
    refreshLocalModels(true);
  }, [refreshLocalModels]);

  useEffect(() => {
    if (!busyId) {
      setSwitchElapsed(0);
      return;
    }
    const start = Date.now();
    const timer = window.setInterval(() => {
      setSwitchElapsed(Math.floor((Date.now() - start) / 1000));
    }, 500);
    return () => window.clearInterval(timer);
  }, [busyId]);

  const engModels = snapshot?.models || [];

  const switchModel = async (id: string) => {
    setBusyId(id);
    setSwitchError("");
    try {
      const res = await invokeCmd<{ ok?: boolean; mode?: string; note?: string }>("model_switch", {
        modelId: id,
      });
      if (res?.mode === "restart") {
        toast(
          zh
            ? `热切换受限，已自动设为启动模型并重启引擎加载 ${modelDisplay(id)}`
            : `Hot-swap unavailable; restarted engine with ${modelDisplay(id)}`
        );
      } else {
        toast(zh ? `已加载模型：${modelDisplay(id)}` : `Loaded ${modelDisplay(id)}`);
      }
    } catch (e) {
      const msg = String(e);
      setSwitchError(msg);
      toast(msg);
    } finally {
      setBusyId(null);
    }
  };

  const unloadModel = async (id: string) => {
    setBusyId(id);
    setSwitchError("");
    try {
      await invokeCmd("api_post", { path: "/v1/unload", body: { model: id } });
      toast(zh ? `已卸载：${modelDisplay(id)}` : `Unloaded ${modelDisplay(id)}`);
    } catch (e) {
      const msg = String(e);
      setSwitchError(msg);
      toast(msg);
    } finally {
      setBusyId(null);
    }
  };

  const setBootDefault = async (id: string) => {
    try {
      const alias = await invokeCmd<string>("model_set_boot", { modelId: id });
      toast(
        zh
          ? `已将 ${modelDisplay(alias || id)} 设为默认启动模型`
          : `Set ${modelDisplay(alias || id)} as boot default`
      );
      refreshLocal();
      refreshEngineCache({ deep: false, silent: true }).catch(() => {});
    } catch (e) {
      toast(String(e));
    }
  };

  const addFileToConfig = async (file: LocalModelFile) => {
    try {
      const cfgRes = await invokeCmd<{ path: string; config: Record<string, unknown> | null }>(
        "engine_read_config",
        {}
      );
      if (!cfgRes?.path || !cfgRes.config) {
        toast(zh ? "未找到 basalt_config.json，请先在引擎页配置" : "basalt_config.json not found");
        return;
      }
      const cfg = { ...cfgRes.config };
      const models = Array.isArray(cfg.models) ? [...cfg.models] : [];
      const alias = modelDisplay(file.name).toLowerCase();
      models.push({
        alias,
        model: file.rel,
        "max-running": settings.slots || 3,
        "max-context": 131072,
        kv: "int8",
        vision: "dynamic",
      });
      cfg.models = models;
      await invokeCmd("engine_save_config", { path: cfgRes.path, configVal: cfg });
      toast(zh ? `已将 ${file.name} 写入配置` : `Added ${file.name} to engine config`);
      refreshLocal();
      refreshEngineCache({ deep: false, silent: true }).catch(() => {});
    } catch (e) {
      toast(String(e));
    }
  };

  const deleteLocal = async (file: LocalModelFile) => {
    const ok = await confirm({
      title: zh ? "永久删除本地模型文件" : "Delete Model Weight File",
      message: zh
        ? `确定永久删除权重文件「${file.name}」（${fmtGiB(file.size)}）吗？此操作无法撤销。`
        : `Permanently delete "${file.name}" (${fmtGiB(file.size)})? This cannot be undone.`,
      detail: file.path,
      confirmText: zh ? "永久删除" : "Delete Permanently",
      danger: true,
    });
    if (!ok) return;
    try {
      await invokeCmd("delete_local_model", { path: file.path });
      toast(zh ? "文件已删除" : "File deleted");
      refreshLocal();
    } catch (e) {
      toast(String(e));
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("models.title")}</h1>
          <div className="page-sub">{t("models.sub")}</div>
        </div>
        <button type="button" className="btn btn-sm btn-secondary" onClick={refreshLocal}>
          <Icon name="refresh" size={14} />
          {t("common.refresh")}
        </button>
      </div>

      {busyId && (
        <div className="update-banner loading-wave">
          <div className="row-gap">
            <Chip tone="blue">{zh ? "切换中" : "Switching"}</Chip>
            <span style={{ fontSize: 13, fontWeight: 600 }}>
              {zh
                ? `正在切换至 ${modelDisplay(busyId)}（已耗时 ${switchElapsed}s）…`
                : `Switching to ${modelDisplay(busyId)} (${switchElapsed}s)…`}
            </span>
          </div>
        </div>
      )}

      {switchError && (
        <Card>
          <div className="row-between" style={{ gap: 12 }}>
            <div style={{ fontSize: 13, color: "var(--red-text)", fontWeight: 600 }}>{switchError}</div>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setSwitchError("")}>
              {t("common.close")}
            </button>
          </div>
        </Card>
      )}

      {connected && (
        <Card
          title={zh ? "引擎可用模型" : "Engine Models"}
          subtitle={
            zh
              ? `共 ${engModels.length} 个模型条目，支持显存预检、一键热切换与设为启动默认`
              : `${engModels.length} model(s) registered in engine`
          }
        >
          {engModels.length === 0 ? (
            <div className="empty-state">
              {zh ? "引擎未返回模型列表" : "No models returned by engine"}
            </div>
          ) : (
            engModels.map((m) => {
              const st = m.status?.value || "unloaded";
              const isLoaded = st === "loaded";
              const isLoading = st === "loading" || st === "starting";
              return (
                <div key={m.id} className="item-row">
                  <div className="item-main">
                    <div className="item-title">
                      <span>{modelDisplay(m.id)}</span>
                      <Chip tone={isLoaded ? "green" : isLoading ? "orange" : "gray"}>
                        {isLoaded ? t("models.loaded") : isLoading ? t("top.loading") : t("models.unloaded")}
                      </Chip>
                      {m.asleep && <Chip tone="teal">Asleep</Chip>}
                    </div>
                    <div className="item-meta mono">
                      {m.id}
                      {m.context_length ? ` · ctx ${m.context_length.toLocaleString()}` : ""}
                    </div>
                  </div>
                  <div className="row-gap">
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      disabled={busyId !== null}
                      onClick={() => setBootDefault(m.id)}
                    >
                      {zh ? "设为启动模型" : "Set Boot"}
                    </button>
                    {isLoaded ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={busyId !== null}
                        onClick={() => unloadModel(m.id)}
                      >
                        {t("models.unload")}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busyId !== null || isLoading}
                        onClick={() => switchModel(m.id)}
                      >
                        {t("models.load")}
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}

          <div
            style={{
              marginTop: 14,
              paddingTop: 14,
              borderTop: "1px solid var(--border-hairline)",
              display: "flex",
              gap: 10,
            }}
          >
            <input
              className="input mono"
              placeholder={t("models.manualAdd")}
              value={manualId}
              onChange={(e) => setManualId(e.target.value)}
            />
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!manualId.trim() || busyId !== null}
              onClick={() => {
                const id = manualId.trim();
                setManualId("");
                switchModel(id);
              }}
            >
              {t("models.load")}
            </button>
          </div>
        </Card>
      )}

      <Card title={t("models.localFiles")} subtitle={`${localFiles.length} .basalt`}>
        {localFiles.length === 0 ? (
          <div className="empty-state">
            {zh
              ? "暂未扫描到本地 .basalt 文件，可前往「在线模型库」下载或在「引擎管理」指定模型目录。"
              : "No local .basalt files found. Download one from Model Hub or configure models_dir on Engine page."}
          </div>
        ) : (
          localFiles.map((f) => (
            <div key={f.path} className="item-row">
              <div className="item-main">
                <div className="item-title">
                  <span className="mono">{f.name}</span>
                  <Chip tone={f.in_cfg ? "green" : "gray"}>
                    {f.in_cfg ? t("models.inCfg") : zh ? "未入配置" : "Unconfigured"}
                  </Chip>
                  {!f.valid && <Chip tone="orange">v{f.version}</Chip>}
                </div>
                <div className="item-meta">
                  {fmtGiB(f.size)} · <span className="mono">{f.rel}</span>
                </div>
              </div>
              <div className="row-gap">
                {f.in_cfg && f.alias && (
                  <button
                    type="button"
                    className="btn btn-sm btn-secondary"
                    onClick={() => setBootDefault(f.alias!)}
                  >
                    {zh ? "设为启动模型" : "Set Boot"}
                  </button>
                )}
                {!f.in_cfg && (
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => addFileToConfig(f)}>
                    {t("models.addCfg")}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => invokeCmd("reveal_file", { path: f.path }).catch(() => {})}
                >
                  <Icon name="folder" size={14} />
                  {t("common.openDir")}
                </button>
                <button type="button" className="btn btn-sm btn-danger" onClick={() => deleteLocal(f)}>
                  {t("common.delete")}
                </button>
              </div>
            </div>
          ))
        )}
      </Card>
    </div>
  );
};
