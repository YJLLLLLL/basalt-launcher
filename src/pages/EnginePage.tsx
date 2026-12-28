import React, { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar, SegBar, Segmented, Switch } from "../components/Ui";
import { fmtBytes, fmtGiB, fmtSpeed } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, isTauriEnv, pickPathDialog } from "../lib/tauri";
import type { EngineVersionInfo, LocalModelFile } from "../lib/types";

interface EnvCheckItem {
  id: string;
  ok: boolean;
  warn: boolean;
  detail: string;
}

interface MemoryPlan {
  ok: boolean;
  error?: string;
  name?: string;
  total_gib?: number;
  fixed_gib?: number;
  experts_gib?: number;
  kv_gib?: number;
  exp_vram_gib?: number;
  exp_ram_gib?: number;
  exp_disk_gib?: number;
  vram_gib?: number;
  ram_gib?: number;
  layers?: number;
  experts?: number;
  verdict?: string;
}

interface DoctorResult {
  ok: boolean;
  code: number;
  output: string;
  dir: string;
}

export const EnginePage: React.FC = () => {
  const {
    engineProc,
    settings,
    engineUpdate,
    engineDownload,
    patchSettings,
    startEngine,
    stopEngine,
    checkEngineUpdate,
    toast,
    t,
  } = useApp();

  const zh = settings.lang === "zh";
  const [versions, setVersions] = useState<EngineVersionInfo[]>([]);
  const [activeVer, setActiveVer] = useState("");
  const [portPid, setPortPid] = useState<{ port: number; pid: number; name: string; is_engine: boolean } | null>(null);
  const [cfgPath, setCfgPath] = useState("");
  const [cfgObj, setCfgObj] = useState<Record<string, unknown> | null>(null);
  const [cfgErr, setCfgErr] = useState("");
  const [localModels, setLocalModels] = useState<LocalModelFile[]>([]);
  const [checks, setChecks] = useState<EnvCheckItem[]>([]);
  const [planModel, setPlanModel] = useState("");
  const [planCtx, setPlanCtx] = useState(131072);
  const [planKv, setPlanKv] = useState("int8");
  const [planRes, setPlanRes] = useState<MemoryPlan | null>(null);
  const [saving, setSaving] = useState(false);

  // Engine updates & installer state
  const [checkingUpd, setCheckingUpd] = useState(false);
  const [installingEng, setInstallingEng] = useState(false);
  const [releaseModalOpen, setReleaseModalOpen] = useState(false);

  // Path inputs synced with settings
  const [engDirInput, setEngDirInput] = useState(settings.engine_dir);
  const [cfgFileInput, setCfgFileInput] = useState(settings.engine_config);
  const [modelsDirInput, setModelsDirInput] = useState(settings.models_dir);

  // basalt doctor state
  const [doctorBusy, setDoctorBusy] = useState(false);
  const [doctorRes, setDoctorRes] = useState<DoctorResult | null>(null);

  useEffect(() => {
    setEngDirInput(settings.engine_dir);
    setCfgFileInput(settings.engine_config);
    setModelsDirInput(settings.models_dir);
  }, [settings.engine_dir, settings.engine_config, settings.models_dir]);

  const loadAll = useCallback(async () => {
    try {
      const [disc, cfg, files, env] = await Promise.all([
        invokeCmd<{
          versions: EngineVersionInfo[];
          port_pid: typeof portPid;
          active_version?: string;
          discovered: { config: string; engine_dir: string; models_dir: string };
        }>("engine_discover"),
        invokeCmd<{ path: string; config: Record<string, unknown> | null; error: string }>("engine_read_config", {}),
        invokeCmd<LocalModelFile[]>("list_local_models"),
        invokeCmd<{ checks: EnvCheckItem[] }>("engine_check_env"),
      ]);
      const vers = disc?.versions || [];
      setVersions(vers);
      setPortPid(disc?.port_pid || null);
      const detectedVer =
        disc?.active_version || vers.find((v) => v.active)?.version || vers[0]?.version || "";
      setActiveVer(detectedVer);
      setCfgPath(cfg?.path || "");
      setCfgObj(cfg?.config || null);
      setCfgErr(cfg?.error || "");
      const fl = Array.isArray(files) ? files : [];
      setLocalModels(fl);
      if (fl.length && !planModel) setPlanModel(fl[0].path);
      setChecks(env?.checks || []);
      return detectedVer;
    } catch (e) {
      toast(String(e));
      return "";
    }
  }, [planModel, toast]);

  useEffect(() => {
    loadAll().then((ver) => {
      checkEngineUpdate(false, ver || undefined).catch(() => {});
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleCheckEngineUpdate = async () => {
    setCheckingUpd(true);
    try {
      await checkEngineUpdate(true, activeVer || undefined);
    } finally {
      setCheckingUpd(false);
    }
  };

  const handleInstallEngine = async () => {
    if (!engineUpdate?.release) return;
    setInstallingEng(true);
    try {
      const installedDir = await invokeCmd<string>("download_engine_release", {
        release: engineUpdate.release,
      });
      toast(
        zh
          ? `已安装并切换到 ${engineUpdate.latest}（${installedDir}）`
          : `Installed & activated ${engineUpdate.latest}`
      );
      setReleaseModalOpen(false);
      const ver = await loadAll();
      await checkEngineUpdate(false, ver || undefined);
    } catch (e) {
      toast(String(e));
    } finally {
      setInstallingEng(false);
    }
  };

  const handleCancelEngineDownload = async () => {
    try {
      await invokeCmd("cancel_engine_download");
      toast(zh ? "已取消引擎下载" : "Engine download cancelled");
    } catch (e) {
      toast(String(e));
    }
  };

  const handleDeleteVersion = async (v: EngineVersionInfo) => {
    if (
      !window.confirm(
        zh
          ? `确定永久删除旧版引擎目录 ${v.name} 吗？\n${v.path}`
          : `Permanently delete engine directory ${v.name}?\n${v.path}`
      )
    ) {
      return;
    }
    try {
      await invokeCmd("delete_engine_ver", { path: v.path });
      toast(zh ? `已删除 ${v.name}` : `Deleted ${v.name}`);
      loadAll();
    } catch (e) {
      toast(String(e));
    }
  };

  const handleRestartEngine = async () => {
    await stopEngine();
    window.setTimeout(() => {
      startEngine();
    }, 900);
  };

  const handleRunDoctor = async () => {
    setDoctorBusy(true);
    try {
      const r = await invokeCmd<DoctorResult>("run_engine_doctor", {
        engineDir: settings.engine_dir || undefined,
      });
      setDoctorRes(r);
    } catch (e) {
      setDoctorRes({ ok: false, code: -1, output: String(e), dir: "" });
    } finally {
      setDoctorBusy(false);
    }
  };

  const autoDiscover = async () => {
    try {
      const res = await invokeCmd<{
        discovered: { cwd: string; config: string; engine_dir: string; models_dir: string };
      }>("engine_discover");
      const d = res?.discovered;
      if (d && (d.config || d.engine_dir)) {
        await patchSettings({
          engine_cwd: d.cwd || settings.engine_cwd,
          engine_config: d.config || settings.engine_config,
          engine_dir: d.engine_dir || settings.engine_dir,
          models_dir: d.models_dir || settings.models_dir,
        });
        toast(zh ? "已自动探测并填入引擎路径" : "Engine paths auto-discovered");
        const ver = await loadAll();
        checkEngineUpdate(false, ver || undefined).catch(() => {});
      } else {
        toast(zh ? "未在常见目录找到 Basalt 引擎" : "No Basalt engine found in standard locations");
      }
    } catch (e) {
      toast(String(e));
    }
  };

  const savePaths = async () => {
    await patchSettings({
      engine_dir: engDirInput.trim(),
      engine_config: cfgFileInput.trim(),
      models_dir: modelsDirInput.trim(),
    });
    toast(zh ? "引擎路径已保存" : "Engine paths saved");
    const ver = await loadAll();
    checkEngineUpdate(false, ver || undefined).catch(() => {});
  };

  const browseFolder = async (setter: (v: string) => void, title: string) => {
    const picked = await pickPathDialog({ directory: true, title });
    if (picked) setter(picked);
  };

  const browseFile = async (
    setter: (v: string) => void,
    title: string,
    extName: string,
    extensions: string[]
  ) => {
    const picked = await pickPathDialog({
      directory: false,
      title,
      filters: [{ name: extName, extensions }],
    });
    if (picked) setter(picked);
  };

  const runPlanner = async (path = planModel, ctx = planCtx, kv = planKv) => {
    if (!path) return;
    try {
      const r = await invokeCmd<MemoryPlan>("engine_plan_memory", {
        modelPath: path,
        ctx,
        kvType: kv,
      });
      setPlanRes(r);
    } catch (e) {
      toast(String(e));
    }
  };

  useEffect(() => {
    if (planModel) runPlanner(planModel, planCtx, planKv);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planModel, planCtx, planKv]);

  const updateModelField = (idx: number, key: string, val: unknown) => {
    if (!cfgObj) return;
    const models = Array.isArray(cfgObj.models) ? [...(cfgObj.models as Record<string, unknown>[])] : [];
    models[idx] = { ...models[idx], [key]: val };
    setCfgObj({ ...cfgObj, models });
  };

  const removeModelEntry = (idx: number) => {
    if (!cfgObj) return;
    const models = Array.isArray(cfgObj.models) ? [...(cfgObj.models as Record<string, unknown>[])] : [];
    models.splice(idx, 1);
    setCfgObj({ ...cfgObj, models });
  };

  const addModelEntry = () => {
    const base = cfgObj || { server: { host: "0.0.0.0", port: 8080 }, engine: {}, models: [] };
    const models = Array.isArray(base.models) ? [...(base.models as Record<string, unknown>[])] : [];
    models.push({
      alias: `model-${models.length + 1}`,
      model: "",
      "max-running": settings.slots || 3,
      "max-context": 131072,
      kv: "int8",
      vision: "dynamic",
    });
    setCfgObj({ ...base, models });
  };

  const updateSectionField = (section: "server" | "engine", key: string, raw: string) => {
    if (!cfgObj) return;
    const cur = (cfgObj[section] as Record<string, unknown>) || {};
    const num = Number(raw);
    const val = raw !== "" && !Number.isNaN(num) && key !== "host" ? num : raw;
    setCfgObj({ ...cfgObj, [section]: { ...cur, [key]: val } });
  };

  const saveConfig = async () => {
    if (!cfgPath || !cfgObj) return;
    setSaving(true);
    try {
      await invokeCmd("engine_save_config", { path: cfgPath, configVal: cfgObj });
      toast(zh ? "配置已保存并自动备份 .bak（重启引擎后生效）" : "Config saved with .bak backup");
    } catch (e) {
      toast(String(e));
    } finally {
      setSaving(false);
    }
  };

  const cfgModels = (cfgObj?.models as Record<string, unknown>[]) || [];
  const cfgServer = (cfgObj?.server as Record<string, unknown>) || {};
  const cfgEngine = (cfgObj?.engine as Record<string, unknown>) || {};

  const isRunning =
    engineProc.state === "running" || engineProc.state === "starting" || engineProc.state === "ready";
  const dlActive =
    installingEng ||
    engineDownload?.state === "downloading" ||
    engineDownload?.state === "unzipping";
  const dlFrac =
    engineDownload && engineDownload.total > 0 ? engineDownload.done / engineDownload.total : 0;

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("eng.title")}</h1>
          <div className="page-sub">{t("eng.sub")}</div>
        </div>
        <div className="row-gap">
          <button type="button" className="btn btn-sm btn-secondary" onClick={autoDiscover}>
            {t("eng.autofind")}
          </button>
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => loadAll()}>
            <Icon name="refresh" size={14} />
            {t("common.refresh")}
          </button>
        </div>
      </div>

      {/* 1. Process Card */}
      <Card
        title={t("eng.process")}
        right={
          <div className="row-gap">
            <Chip tone={isRunning ? "green" : engineProc.state === "failed" ? "red" : "gray"}>
              {engineProc.state}
              {engineProc.pid ? ` · PID ${engineProc.pid}` : ""}
            </Chip>
            {isRunning ? (
              <>
                <button type="button" className="btn btn-sm btn-secondary" onClick={handleRestartEngine}>
                  {zh ? "重启引擎" : "Restart"}
                </button>
                <button type="button" className="btn btn-sm btn-danger" onClick={stopEngine}>
                  <Icon name="stop" size={13} />
                  {t("top.stop")}
                </button>
              </>
            ) : (
              <button type="button" className="btn btn-sm btn-success" onClick={startEngine}>
                <Icon name="play" size={13} />
                {t("top.start")}
              </button>
            )}
          </div>
        }
      >
        <div className="kv-list">
          <div className="kv-row">
            <span className="kv-k">{zh ? "端口监听探测" : "Port Probe"}</span>
            <span className="kv-v mono">
              {portPid
                ? `:${portPid.port} → PID ${portPid.pid} (${portPid.name || "process"})`
                : zh
                ? "未检测到外部监听进程"
                : "No external listener detected"}
            </span>
          </div>
          {engineProc.last_cmd && <div className="code-block">{engineProc.last_cmd}</div>}
          {engineProc.last_error && (
            <div style={{ color: "var(--red-text)", fontSize: 13, fontWeight: 600 }}>{engineProc.last_error}</div>
          )}

          {/* Path Settings with Native File/Folder Pickers */}
          <div
            style={{
              marginTop: 8,
              paddingTop: 12,
              borderTop: "1px solid var(--border-hairline)",
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div className="grid-3">
              <div>
                <label className="field-label">{zh ? "引擎目录 (engine_dir)" : "Engine Directory"}</label>
                <div className="row-gap" style={{ gap: 6 }}>
                  <input
                    className="input mono"
                    value={engDirInput}
                    onChange={(e) => setEngDirInput(e.target.value)}
                    placeholder="D:\Workspace\Basalt\basalt-v0.8.4"
                  />
                  {isTauriEnv() && (
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() => browseFolder(setEngDirInput, zh ? "选择 Basalt 引擎目录" : "Select Engine Folder")}
                    >
                      {zh ? "浏览" : "Browse"}
                    </button>
                  )}
                </div>
              </div>
              <div>
                <label className="field-label">{zh ? "配置文件 (basalt_config.json)" : "Config File"}</label>
                <div className="row-gap" style={{ gap: 6 }}>
                  <input
                    className="input mono"
                    value={cfgFileInput}
                    onChange={(e) => setCfgFileInput(e.target.value)}
                    placeholder="D:\Workspace\Basalt\basalt_config.json"
                  />
                  {isTauriEnv() && (
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() =>
                        browseFile(setCfgFileInput, zh ? "选择 basalt_config.json" : "Select Config JSON", "JSON", [
                          "json",
                        ])
                      }
                    >
                      {zh ? "浏览" : "Browse"}
                    </button>
                  )}
                </div>
              </div>
              <div>
                <label className="field-label">{zh ? "模型目录 (models_dir)" : "Models Directory"}</label>
                <div className="row-gap" style={{ gap: 6 }}>
                  <input
                    className="input mono"
                    value={modelsDirInput}
                    onChange={(e) => setModelsDirInput(e.target.value)}
                    placeholder="D:\Workspace\Basalt\models"
                  />
                  {isTauriEnv() && (
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() => browseFolder(setModelsDirInput, zh ? "选择模型目录" : "Select Models Folder")}
                    >
                      {zh ? "浏览" : "Browse"}
                    </button>
                  )}
                </div>
              </div>
            </div>
            <div className="row-gap" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn btn-sm btn-primary" onClick={savePaths}>
                {zh ? "应用路径" : "Apply Paths"}
              </button>
            </div>
          </div>
        </div>
      </Card>

      {/* 2. Engine Updates & Installed Versions */}
      <Card
        title={t("eng.versions")}
        subtitle={
          zh
            ? `已安装 ${versions.length} 个本地版本 · 上游源：jesdga95/basalt`
            : `${versions.length} installed · Upstream: jesdga95/basalt`
        }
        right={
          <div className="row-gap">
            <button
              type="button"
              id="btn-check-engine-update"
              className="btn btn-sm btn-secondary"
              disabled={checkingUpd}
              onClick={handleCheckEngineUpdate}
            >
              <Icon name="refresh" size={13} />
              {checkingUpd
                ? zh
                  ? "正在检测…"
                  : "Checking…"
                : zh
                ? "检测引擎更新"
                : "Check Engine Update"}
            </button>
            {engineUpdate?.release && (
              <button
                type="button"
                id="btn-engine-release-notes"
                className="btn btn-sm btn-secondary"
                onClick={() => setReleaseModalOpen(true)}
              >
                {zh ? "更新说明" : "Release Notes"}
              </button>
            )}
            {engineUpdate?.release && (engineUpdate.state === "outdated" || versions.length === 0) && (
              <button
                type="button"
                id="btn-install-engine"
                className="btn btn-sm btn-primary"
                disabled={dlActive}
                onClick={handleInstallEngine}
              >
                <Icon name="download" size={13} />
                {dlActive
                  ? zh
                    ? "安装中…"
                    : "Installing…"
                  : zh
                  ? `下载并安装 ${engineUpdate.latest}`
                  : `Install ${engineUpdate.latest}`}
              </button>
            )}
          </div>
        }
      >
        {/* Upstream Version Status Strip */}
        <div
          className="row-between"
          style={{
            padding: "11px 14px",
            borderRadius: 10,
            background: engineUpdate?.state === "outdated" ? "var(--accent-soft)" : "var(--bg-subtle)",
            border: "1px solid var(--border-hairline)",
            marginBottom: 14,
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <div className="row-gap" style={{ gap: 10 }}>
            <Chip
              tone={
                engineUpdate?.state === "outdated"
                  ? "blue"
                  : engineUpdate?.state === "latest"
                  ? "green"
                  : engineUpdate?.state === "unknown"
                  ? "orange"
                  : "gray"
              }
            >
              {engineUpdate?.state === "outdated"
                ? zh
                  ? "发现新版本"
                  : "Update Available"
                : engineUpdate?.state === "latest"
                ? zh
                  ? "已是最新"
                  : "Up to Date"
                : engineUpdate?.state === "unknown"
                ? zh
                  ? "检测失败"
                  : "Check Failed"
                : zh
                ? "未检测"
                : "Not Checked"}
            </Chip>
            <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>
              {zh ? "当前本机：" : "Local: "}
              <span className="mono">{engineUpdate?.local || activeVer || (zh ? "未安装" : "None")}</span>
              {"  ·  "}
              {zh ? "上游最新：" : "Latest: "}
              <span className="mono">{engineUpdate?.latest || "–"}</span>
            </span>
          </div>
          {engineUpdate?.asset_name && (
            <span className="mono" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              {engineUpdate.asset_name}
              {engineUpdate.asset_size ? ` (${fmtBytes(engineUpdate.asset_size)})` : ""}
            </span>
          )}
        </div>

        {/* Live Engine Download & Extraction Progress */}
        {dlActive && engineDownload && (
          <div
            style={{
              padding: "12px 14px",
              borderRadius: 10,
              background: "var(--bg-subtle)",
              border: "1px solid var(--border-hairline)",
              marginBottom: 14,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div className="row-between">
              <span style={{ fontSize: 13, fontWeight: 650, color: "var(--text-primary)" }}>
                {engineDownload.stage === "unzip"
                  ? zh
                    ? "正在解压并初始化新版引擎目录…"
                    : "Extracting & initializing engine package…"
                  : zh
                  ? "正在下载引擎安装包（自动优先国内镜像）…"
                  : "Downloading engine archive…"}
              </span>
              <button type="button" className="btn btn-sm btn-danger" onClick={handleCancelEngineDownload}>
                {t("common.cancel")}
              </button>
            </div>
            <MeterBar frac={dlFrac} color="var(--accent)" height={8} />
            <div className="row-between tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              <span>
                {engineDownload.stage === "unzip"
                  ? `${engineDownload.done} / ${engineDownload.total} files (${Math.round(dlFrac * 100)}%)`
                  : `${fmtBytes(engineDownload.done)} / ${fmtBytes(engineDownload.total)} (${Math.round(dlFrac * 100)}%)`}
              </span>
              <span>{engineDownload.stage === "dl" ? fmtSpeed(engineDownload.speed) : ""}</span>
            </div>
          </div>
        )}

        {versions.length === 0 ? (
          <div className="empty-state">
            {zh
              ? "未发现本地 basalt-v* 引擎目录。点击右上角「自动探测」或直接「下载并安装」最新引擎。"
              : "No local basalt-v* directories found. Use Auto-Discover or install the latest release above."}
          </div>
        ) : (
          versions.map((v) => (
            <div key={v.path} className="item-row">
              <div className="item-main">
                <div className="item-title">
                  <span>{v.name}</span>
                  <Chip tone="blue">v{v.version}</Chip>
                  {v.active && <Chip tone="green">{zh ? "当前使用" : "Active"}</Chip>}
                  {v.newest && !v.active && <Chip tone="teal">{zh ? "本地最新" : "Newest Local"}</Chip>}
                  {!v.has_venv && <Chip tone="orange">No .venv</Chip>}
                  {!v.has_cublas && <Chip tone="orange">No cuBLAS</Chip>}
                </div>
                <div className="item-meta mono">{v.path}</div>
              </div>
              <div className="row-gap">
                {!v.active && (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={async () => {
                      await patchSettings({ engine_dir: v.path });
                      toast(zh ? `已切换到 ${v.name}` : `Switched to ${v.name}`);
                      const ver = await loadAll();
                      checkEngineUpdate(false, ver || undefined).catch(() => {});
                    }}
                  >
                    {zh ? "设为当前" : "Use"}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => invokeCmd("reveal_file", { path: v.path }).catch(() => {})}
                >
                  {t("common.openDir")}
                </button>
                {!v.active && (
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => handleDeleteVersion(v)}
                  >
                    {t("common.delete")}
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </Card>

      {/* 3. basalt_config.json Editor */}
      <Card
        title={t("eng.config")}
        subtitle={cfgPath || cfgErr || "Not configured"}
        right={
          <div className="row-gap">
            <button type="button" className="btn btn-sm btn-secondary" onClick={addModelEntry}>
              + {t("common.add")}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={!cfgPath || !cfgObj || saving}
              onClick={saveConfig}
            >
              {t("common.save")}
            </button>
          </div>
        }
      >
        {!cfgObj ? (
          <div className="empty-state">{cfgErr || "basalt_config.json not found"}</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="grid-4">
              <div>
                <label className="field-label">server.host</label>
                <input
                  className="input mono"
                  value={String(cfgServer.host ?? "0.0.0.0")}
                  onChange={(e) => updateSectionField("server", "host", e.target.value)}
                />
              </div>
              <div>
                <label className="field-label">server.port</label>
                <input
                  className="input mono"
                  value={String(cfgServer.port ?? 8080)}
                  onChange={(e) => updateSectionField("server", "port", e.target.value)}
                />
              </div>
              <div>
                <label className="field-label">engine.idle-sleep (s)</label>
                <input
                  className="input mono"
                  value={String(cfgEngine["idle-sleep"] ?? "")}
                  onChange={(e) => updateSectionField("engine", "idle-sleep", e.target.value)}
                />
              </div>
              <div>
                <label className="field-label">conversation-cache-mib</label>
                <input
                  className="input mono"
                  value={String(cfgEngine["conversation-cache-mib"] ?? "")}
                  onChange={(e) => updateSectionField("engine", "conversation-cache-mib", e.target.value)}
                />
              </div>
            </div>

            {cfgModels.map((m, idx) => {
              const kvVal = String(m.kv || "int8").toLowerCase();
              const visOn = !["", "off", "none", "false", "disabled"].includes(
                String(m.vision ?? "dynamic").toLowerCase()
              );
              return (
                <div
                  key={idx}
                  style={{
                    padding: 14,
                    borderRadius: 11,
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border-hairline)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <div className="row-between">
                    <div className="row-gap">
                      <strong>{String(m.alias || `Model #${idx + 1}`)}</strong>
                      {idx === 0 && <Chip tone="green">{zh ? "默认启动模型" : "Boot Default"}</Chip>}
                    </div>
                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => removeModelEntry(idx)}>
                      {t("common.delete")}
                    </button>
                  </div>
                  <div className="grid-2">
                    <div>
                      <label className="field-label">alias</label>
                      <input
                        className="input mono"
                        value={String(m.alias ?? "")}
                        onChange={(e) => updateModelField(idx, "alias", e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="field-label">model (.basalt)</label>
                      <div className="row-gap" style={{ gap: 6 }}>
                        <input
                          className="input mono"
                          value={String(m.model ?? "")}
                          onChange={(e) => updateModelField(idx, "model", e.target.value)}
                        />
                        {isTauriEnv() && (
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            onClick={() =>
                              browseFile(
                                (p) => updateModelField(idx, "model", p),
                                zh ? "选择 .basalt 模型文件" : "Select .basalt Model",
                                "Basalt Model",
                                ["basalt"]
                              )
                            }
                          >
                            {zh ? "浏览" : "Browse"}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                  <div className="grid-4">
                    <div>
                      <label className="field-label">max-running</label>
                      <input
                        className="input mono"
                        value={String(m["max-running"] ?? "")}
                        onChange={(e) => updateModelField(idx, "max-running", Number(e.target.value) || e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="field-label">max-context</label>
                      <input
                        className="input mono"
                        value={String(m["max-context"] ?? "")}
                        onChange={(e) => updateModelField(idx, "max-context", Number(e.target.value) || e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="field-label">kv</label>
                      <Segmented
                        small
                        value={(["nvfp4", "int8", "fp16"].includes(kvVal) ? kvVal : "int8") as "nvfp4" | "int8" | "fp16"}
                        onChange={(v) => updateModelField(idx, "kv", v)}
                        options={[
                          { key: "nvfp4", label: "nvfp4" },
                          { key: "int8", label: "int8" },
                          { key: "fp16", label: "fp16" },
                        ]}
                      />
                    </div>
                    <div>
                      <label className="field-label">vision</label>
                      <div className="row-gap" style={{ height: 32 }}>
                        <Switch
                          checked={visOn}
                          onChange={(on) => updateModelField(idx, "vision", on ? "dynamic" : "off")}
                        />
                        <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          {visOn ? "dynamic" : "off"}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* 4. Memory Planner + Environment Diagnostics & basalt doctor */}
      <div className="grid-2">
        <Card title={t("eng.planner")}>
          {localModels.length === 0 ? (
            <div className="empty-state">
              {zh ? "扫描到 .basalt 文件后可进行显存/内存分层估算" : "Add a .basalt file to run memory planning"}
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div>
                <label className="field-label">{zh ? "权重文件" : "Model File"}</label>
                <select className="select mono" value={planModel} onChange={(e) => setPlanModel(e.target.value)}>
                  {localModels.map((f) => (
                    <option key={f.path} value={f.path}>
                      {f.name} ({fmtGiB(f.size)})
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid-2">
                <div>
                  <label className="field-label">Context</label>
                  <select className="select" value={planCtx} onChange={(e) => setPlanCtx(Number(e.target.value))}>
                    <option value={32768}>32K</option>
                    <option value={65536}>64K</option>
                    <option value={131072}>128K</option>
                    <option value={262144}>256K</option>
                  </select>
                </div>
                <div>
                  <label className="field-label">KV Quant</label>
                  <Segmented
                    small
                    value={planKv as "nvfp4" | "int8" | "fp16"}
                    onChange={(v) => setPlanKv(v)}
                    options={[
                      { key: "nvfp4", label: "nvfp4" },
                      { key: "int8", label: "int8" },
                      { key: "fp16", label: "fp16" },
                    ]}
                  />
                </div>
              </div>

              {planRes?.ok && (
                <div className="kv-list" style={{ marginTop: 4 }}>
                  <div className="kv-row">
                    <span className="kv-k">Fixed + KV</span>
                    <span className="kv-v tabular">
                      {planRes.fixed_gib} GiB + {planRes.kv_gib} GiB
                    </span>
                  </div>
                  <div className="kv-row">
                    <span className="kv-k">Experts (VRAM / RAM / Disk)</span>
                    <span className="kv-v tabular">
                      {planRes.exp_vram_gib} / {planRes.exp_ram_gib} / {planRes.exp_disk_gib} GiB
                    </span>
                  </div>
                  <SegBar
                    height={9}
                    segments={[
                      { frac: (planRes.exp_vram_gib || 0) / Math.max(planRes.experts_gib || 1, 0.1), color: "var(--green-bright)" },
                      { frac: (planRes.exp_ram_gib || 0) / Math.max(planRes.experts_gib || 1, 0.1), color: "var(--orange-bright)" },
                      { frac: (planRes.exp_disk_gib || 0) / Math.max(planRes.experts_gib || 1, 0.1), color: "var(--red-bright)" },
                    ]}
                  />
                </div>
              )}
            </div>
          )}
        </Card>

        <Card
          title={t("eng.envCheck")}
          right={
            <button
              type="button"
              id="btn-run-doctor"
              className="btn btn-sm btn-secondary"
              disabled={doctorBusy}
              onClick={handleRunDoctor}
            >
              {doctorBusy
                ? zh
                  ? "自检中…"
                  : "Running…"
                : zh
                ? "运行自检 (basalt doctor)"
                : "Run basalt doctor"}
            </button>
          }
        >
          <div className="kv-list">
            {checks.map((c) => (
              <div key={c.id} className="kv-row">
                <span className="kv-k" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <Chip tone={c.ok ? "green" : c.warn ? "orange" : "red"}>
                    {c.ok ? "OK" : c.warn ? "WARN" : "ERR"}
                  </Chip>
                  <span>{c.id.toUpperCase()}</span>
                </span>
                <span className="kv-v mono" style={{ fontSize: 12 }}>
                  {c.detail}
                </span>
              </div>
            ))}
          </div>

          {doctorRes && (
            <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border-hairline)" }}>
              <div className="row-between" style={{ marginBottom: 6 }}>
                <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--text-secondary)" }}>
                  basalt doctor
                </span>
                <Chip tone={doctorRes.ok ? "green" : "red"}>
                  {doctorRes.ok ? (zh ? "通过" : "Passed") : `Exit ${doctorRes.code}`}
                </Chip>
              </div>
              <pre className="code-block" style={{ maxHeight: 190, overflowY: "auto" }}>
                {doctorRes.output || "–"}
              </pre>
            </div>
          )}
        </Card>
      </div>

      {/* Engine Release Notes Preview Modal */}
      {releaseModalOpen && engineUpdate?.release && (
        <div className="modal-backdrop" onClick={() => setReleaseModalOpen(false)}>
          <div className="modal-card" style={{ maxWidth: 580 }} onClick={(e) => e.stopPropagation()}>
            <div className="row-between">
              <div className="modal-title">
                Basalt Engine {engineUpdate.release.tag}
              </div>
              {engineUpdate.release.published && (
                <Chip tone="gray">{engineUpdate.release.published.slice(0, 10)}</Chip>
              )}
            </div>
            {engineUpdate.asset_name && (
              <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                {zh ? "安装包：" : "Package: "}
                <span className="mono">{engineUpdate.asset_name}</span>
                {engineUpdate.asset_size ? ` · ${fmtBytes(engineUpdate.asset_size)}` : ""}
              </div>
            )}
            <pre className="code-block" style={{ maxHeight: 300, overflowY: "auto", fontFamily: "var(--font-sans)", whiteSpace: "pre-wrap" }}>
              {engineUpdate.release.body || (zh ? "暂无更新说明" : "No release notes provided.")}
            </pre>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setReleaseModalOpen(false)}>
                {t("common.close")}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={dlActive}
                onClick={handleInstallEngine}
              >
                <Icon name="download" size={14} />
                {dlActive
                  ? zh
                    ? "正在下载安装…"
                    : "Installing…"
                  : zh
                  ? `下载并安装 ${engineUpdate.release.tag}`
                  : `Download & Install ${engineUpdate.release.tag}`}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
