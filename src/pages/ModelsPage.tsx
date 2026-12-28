import React, { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip } from "../components/Ui";
import { fmtGiB, modelDisplay } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { LocalModelFile } from "../lib/types";

export const ModelsPage: React.FC = () => {
  const { connected, snapshot, settings, toast, t } = useApp();
  const [localFiles, setLocalFiles] = useState<LocalModelFile[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [manualId, setManualId] = useState("");

  const refreshLocal = useCallback(async () => {
    try {
      const list = await invokeCmd<LocalModelFile[]>("list_local_models");
      setLocalFiles(Array.isArray(list) ? list : []);
    } catch {
      setLocalFiles([]);
    }
  }, []);

  useEffect(() => {
    refreshLocal();
  }, [refreshLocal]);

  const engModels = snapshot?.models || [];

  const postModel = async (path: string, id: string) => {
    setBusyId(id);
    try {
      await invokeCmd("api_post", { path, body: { model: id } });
      toast(
        settings.lang === "zh"
          ? `已发送操作请求：${modelDisplay(id)}`
          : `Request sent for ${modelDisplay(id)}`
      );
    } catch (e) {
      toast(String(e));
    } finally {
      setBusyId(null);
    }
  };

  const addFileToConfig = async (file: LocalModelFile) => {
    try {
      const cfgRes = await invokeCmd<{ path: string; config: Record<string, unknown> | null }>(
        "engine_read_config",
        {}
      );
      if (!cfgRes?.path || !cfgRes.config) {
        toast(settings.lang === "zh" ? "未找到 basalt_config.json，请先在引擎页配置" : "basalt_config.json not found");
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
      toast(settings.lang === "zh" ? `已将 ${file.name} 写入配置` : `Added ${file.name} to engine config`);
      refreshLocal();
    } catch (e) {
      toast(String(e));
    }
  };

  const deleteLocal = async (file: LocalModelFile) => {
    if (
      !window.confirm(
        settings.lang === "zh"
          ? `确定永久删除权重文件 ${file.name}（${fmtGiB(file.size)}）吗？`
          : `Permanently delete ${file.name} (${fmtGiB(file.size)})?`
      )
    ) {
      return;
    }
    try {
      await invokeCmd("delete_local_model", { path: file.path });
      toast(settings.lang === "zh" ? "文件已删除" : "File deleted");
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

      {connected && (
        <Card
          title={settings.lang === "zh" ? "引擎可用模型" : "Engine Models"}
          subtitle={
            settings.lang === "zh"
              ? `共 ${engModels.length} 个模型条目，支持一键热切换加载/卸载`
              : `${engModels.length} model(s) registered in engine`
          }
        >
          {engModels.length === 0 ? (
            <div className="empty-state">
              {settings.lang === "zh" ? "引擎未返回模型列表" : "No models returned by engine"}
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
                    {isLoaded ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={busyId === m.id}
                        onClick={() => postModel("/v1/unload", m.id)}
                      >
                        {t("models.unload")}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busyId === m.id || isLoading}
                        onClick={() => postModel("/v1/load", m.id)}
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
                postModel("/v1/load", id);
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
            {settings.lang === "zh"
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
                    {f.in_cfg ? t("models.inCfg") : settings.lang === "zh" ? "未入配置" : "Unconfigured"}
                  </Chip>
                  {!f.valid && <Chip tone="orange">v{f.version}</Chip>}
                </div>
                <div className="item-meta">
                  {fmtGiB(f.size)} · <span className="mono">{f.rel}</span>
                </div>
              </div>
              <div className="row-gap">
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
