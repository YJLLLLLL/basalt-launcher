import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar, Segmented, Switch } from "../components/Ui";
import { fmtBytes } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, isTauriEnv, pickPathDialog } from "../lib/tauri";
import type { EngineVersionInfo } from "../lib/types";

interface DoctorCheck {
  id?: string;
  status?: string;
  message?: string;
}

interface DoctorResult {
  ok: boolean;
  code: number;
  output: string;
  checks?: DoctorCheck[];
  python?: string;
  dir: string;
}

interface RepairResult {
  ok: boolean;
  path: string;
  repaired_venv?: boolean;
  repaired_cublas?: boolean;
  has_venv?: boolean;
  has_cublas?: boolean;
  doctor?: DoctorResult;
  log?: string;
  error?: string;
}

function parseVer(v?: string | null): [number, number, number] {
  if (!v) return [0, 0, 0];
  const nums = v
    .split(/[^0-9]+/)
    .filter(Boolean)
    .map((x) => parseInt(x, 10) || 0);
  return [nums[0] || 0, nums[1] || 0, nums[2] || 0];
}

function cmpVer(a?: string | null, b?: string | null): number {
  const va = parseVer(a);
  const vb = parseVer(b);
  for (let i = 0; i < 3; i++) {
    if (va[i] !== vb[i]) return va[i] > vb[i] ? 1 : -1;
  }
  return 0;
}

function missingList(v: EngineVersionInfo, zh: boolean): string[] {
  const miss: string[] = [];
  if (!v.has_venv) miss.push(zh ? "Python 依赖环境 (.venv)" : "Python .venv");
  if (!v.has_cublas) miss.push(zh ? "CUDA 13 cuBLAS 运行库" : "CUDA 13 cuBLAS");
  return miss;
}

export const EnginePage: React.FC = () => {
  const {
    connected,
    engineProc,
    engineCache,
    refreshEngineCache,
    setEngineCfgObj,
    settings,
    engineUpdate,
    engineDownload,
    engineRepair,
    engineUpdateModalOpen,
    setEngineUpdateModalOpen,
    clearEngineRepair,
    patchSettings,
    startEngine,
    stopEngine,
    checkEngineUpdate,
    confirm,
    toast,
    t,
  } = useApp();

  const zh = settings.lang === "zh";
  const {
    loaded: cacheLoaded,
    versions,
    activeVer,
    portPid,
    cfgPath,
    cfgObj,
    cfgErr,
    checks,
  } = engineCache;
  const effectivePortPid = portPid || engineProc.port_pid;
  const [saving, setSaving] = useState(false);

  // Engine updates state
  const [checkingUpd, setCheckingUpd] = useState(false);

  // Standalone repair state
  const [repairingPath, setRepairingPath] = useState<string | null>(null);
  const [lastRepairResult, setLastRepairResult] = useState<RepairResult | null>(null);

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

  const loadAll = useCallback(
    (deep = false) => refreshEngineCache({ deep, silent: false }),
    [refreshEngineCache]
  );

  useEffect(() => {
    // Stale-while-revalidate: cached data renders instantly with zero flicker; silently revalidate in background
    refreshEngineCache({ deep: false, silent: true }).then(({ ver }) => {
      if (!engineUpdate || (ver && engineUpdate.local !== ver)) {
        checkEngineUpdate(false, ver || undefined).catch(() => {});
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Smart 3-way verdict matching main:gui.py `_ev_verdict`:
  // - "up_to_date": active >= latest
  // - "newer_local": latest is ALREADY downloaded on disk (just needs repair and/or switch!)
  // - "outdated": latest is NOT on disk yet -> open Update Preview Modal before downloading!
  const activeItem = useMemo(() => versions.find((v) => v.active) || null, [versions]);
  const latestTag = engineUpdate?.latest || "";
  const localLatestHit = useMemo(() => {
    if (!latestTag) return null;
    return versions.find((v) => cmpVer(v.version, latestTag) >= 0) || null;
  }, [versions, latestTag]);

  const verdict: "up_to_date" | "newer_local" | "outdated" | "unknown" = useMemo(() => {
    if (!cacheLoaded || !latestTag || engineUpdate?.state === "unknown") return "unknown";
    if (activeItem && cmpVer(activeItem.version, latestTag) >= 0) return "up_to_date";
    if (localLatestHit) return "newer_local";
    if (engineUpdate?.state === "outdated") return "outdated";
    return "up_to_date";
  }, [activeItem, cacheLoaded, engineUpdate?.state, latestTag, localLatestHit]);

  const activeBroken = Boolean(
    activeItem && (!activeItem.has_venv || !activeItem.has_cublas || (doctorRes && !doctorRes.ok && doctorRes.dir === activeItem.path))
  );

  const handleCheckEngineUpdate = async () => {
    setCheckingUpd(true);
    try {
      const res = await checkEngineUpdate(true, activeVer || undefined);
      if (res?.state === "outdated" && res.release) {
        const alreadyOnDisk = versions.some((v) => cmpVer(v.version, res.latest) >= 0);
        if (!alreadyOnDisk) {
          setEngineUpdateModalOpen(true);
        }
      }
    } finally {
      setCheckingUpd(false);
    }
  };

  const openUpdatePreview = () => {
    setEngineUpdateModalOpen(true);
  };

  const handleRepairVersion = async (v: EngineVersionInfo, switchAfter = false) => {
    if (repairingPath || dlActive) return;
    setRepairingPath(v.path);
    setLastRepairResult(null);
    clearEngineRepair();
    toast(
      zh
        ? `开始为 ${v.name} 自动配置 .venv / cuBLAS 环境，请稍候…`
        : `Repairing environment for ${v.name}…`
    );
    try {
      const res = await invokeCmd<RepairResult>("repair_engine_env", {
        path: v.path,
        switchAfter,
      });
      setLastRepairResult(res);
      if (res?.doctor) setDoctorRes(res.doctor);
      if (res?.ok) {
        toast(
          switchAfter
            ? zh
              ? `${v.name} 环境修复成功，已设为当前使用引擎`
              : `Repaired and activated ${v.name}`
            : zh
            ? `${v.name} 环境修复成功并通过自检`
            : `${v.name} repaired and passed doctor check`
        );
      } else {
        toast(
          zh
            ? `修复过程遇到异常：${res?.error || "请展开下方修复日志排查"}`
            : `Repair finished with issues: ${res?.error || "check log below"}`
        );
      }
      const { ver } = await loadAll();
      await checkEngineUpdate(false, ver || undefined);
    } catch (e) {
      const msg = String(e);
      setLastRepairResult({ ok: false, path: v.path, error: msg, log: msg });
      toast(msg);
    } finally {
      setRepairingPath(null);
    }
  };

  const handleUseVersion = async (v: EngineVersionInfo) => {
    await patchSettings({ engine_dir: v.path });
    const miss = missingList(v, zh);
    if (miss.length > 0) {
      toast(
        zh
          ? `已切换到 ${v.name}，但缺少 ${miss.join("、")}，请点击「一键修复环境」后再启动`
          : `Switched to ${v.name}, but missing ${miss.join(", ")} — click Repair before starting`
      );
    } else {
      toast(zh ? `已切换到 ${v.name}` : `Switched to ${v.name}`);
    }
    const { ver } = await loadAll();
    checkEngineUpdate(false, ver || undefined).catch(() => {});
  };

  const handleDeleteVersion = async (v: EngineVersionInfo) => {
    const ok = await confirm({
      title: zh ? "永久删除旧版引擎目录" : "Delete Engine Directory",
      message: zh
        ? `确定永久删除引擎版本「${v.name}」吗？此操作无法撤销。`
        : `Permanently delete engine version "${v.name}"? This cannot be undone.`,
      detail: v.path,
      confirmText: zh ? "永久删除" : "Delete Permanently",
      danger: true,
    });
    if (!ok) return;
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

  const handleRunDoctor = async (targetDir?: string) => {
    setDoctorBusy(true);
    try {
      const r = await invokeCmd<DoctorResult>("run_engine_doctor", {
        engineDir: targetDir || settings.engine_dir || undefined,
      });
      setDoctorRes(r);
    } catch (e) {
      setDoctorRes({ ok: false, code: -1, output: String(e), dir: targetDir || "" });
    } finally {
      setDoctorBusy(false);
    }
  };

  const autoDiscover = async () => {
    try {
      const res = await invokeCmd<{
        discovered: { cwd: string; config: string; engine_dir: string; models_dir: string };
      }>("engine_discover", { deep: true });
      const d = res?.discovered;
      if (d && (d.config || d.engine_dir)) {
        await patchSettings({
          engine_cwd: d.cwd || settings.engine_cwd,
          engine_config: d.config || settings.engine_config,
          engine_dir: d.engine_dir || settings.engine_dir,
          models_dir: d.models_dir || settings.models_dir,
        });
        toast(zh ? "已自动探测并填入引擎路径" : "Engine paths auto-discovered");
        const { ver } = await loadAll(true);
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
    const { ver } = await loadAll(false);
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

  const updateModelField = (idx: number, key: string, val: unknown) => {
    if (!cfgObj) return;
    const models = Array.isArray(cfgObj.models) ? [...(cfgObj.models as Record<string, unknown>[])] : [];
    models[idx] = { ...models[idx], [key]: val };
    setEngineCfgObj({ ...cfgObj, models }, true);
  };

  const removeModelEntry = (idx: number) => {
    if (!cfgObj) return;
    const models = Array.isArray(cfgObj.models) ? [...(cfgObj.models as Record<string, unknown>[])] : [];
    models.splice(idx, 1);
    setEngineCfgObj({ ...cfgObj, models }, true);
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
    setEngineCfgObj({ ...base, models }, true);
  };

  const updateSectionField = (section: "server" | "engine", key: string, raw: string) => {
    if (!cfgObj) return;
    const cur = (cfgObj[section] as Record<string, unknown>) || {};
    const num = Number(raw);
    const val = raw !== "" && !Number.isNaN(num) && key !== "host" ? num : raw;
    setEngineCfgObj({ ...cfgObj, [section]: { ...cur, [key]: val } }, true);
  };

  const saveConfig = async () => {
    if (!cfgPath || !cfgObj) return;
    setSaving(true);
    try {
      await invokeCmd("engine_save_config", { path: cfgPath, configVal: cfgObj });
      setEngineCfgObj(cfgObj, false);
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
    engineProc.state === "running" || engineProc.state === "starting" || engineProc.state === "ready" || connected;
  const dlActive =
    engineDownload?.state === "downloading" ||
    engineDownload?.state === "unzipping" ||
    engineDownload?.state === "repairing";
  const localLatestMiss = localLatestHit ? missingList(localLatestHit, zh) : [];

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
              {effectivePortPid
                ? `:${effectivePortPid.port} → PID ${effectivePortPid.pid} (${effectivePortPid.name || "process"})`
                : !cacheLoaded
                ? zh
                  ? "正在探测端口监听…"
                  : "Probing port listener…"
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
                    placeholder="D:\Basalt\basalt-v0.11.0"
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
                    placeholder="D:\Basalt\basalt_config.json"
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
                    placeholder="D:\Basalt\models"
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

      {/* 2. Engine Updates, Smart Auto-Repair & Installed Versions */}
      <Card
        title={t("eng.versions")}
        subtitle={
          !cacheLoaded
            ? zh
              ? "正在加载本地引擎目录与版本信息…"
              : "Loading local engine versions…"
            : zh
            ? `已安装 ${versions.length} 个本地版本 · 上游源：jesdga95/basalt（更新后自动配置 .venv 与 CUDA 13 cuBLAS）`
            : `${versions.length} installed · Upstream: jesdga95/basalt (auto-configures .venv & cuBLAS)`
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
            {cacheLoaded && engineUpdate?.release && (
              <button
                type="button"
                id="btn-engine-release-notes"
                className="btn btn-sm btn-secondary"
                onClick={openUpdatePreview}
              >
                {zh ? "查看更新内容" : "What's New"}
              </button>
            )}
            {cacheLoaded && verdict === "newer_local" && localLatestHit ? (
              localLatestMiss.length > 0 ? (
                <button
                  type="button"
                  id="btn-repair-and-switch"
                  className="btn btn-sm btn-primary"
                  disabled={Boolean(repairingPath) || dlActive}
                  onClick={() => handleRepairVersion(localLatestHit, true)}
                >
                  {repairingPath === localLatestHit.path
                    ? zh
                      ? "正在修复环境…"
                      : "Repairing…"
                    : zh
                    ? `一键修复 ${latestTag} 环境并切换`
                    : `Repair & Switch to ${latestTag}`}
                </button>
              ) : (
                <button
                  type="button"
                  id="btn-switch-latest-local"
                  className="btn btn-sm btn-primary"
                  onClick={() => handleUseVersion(localLatestHit)}
                >
                  {zh ? `切换到 ${latestTag}` : `Switch to ${latestTag}`}
                </button>
              )
            ) : (
              cacheLoaded &&
              engineUpdate?.release &&
              (verdict === "outdated" || versions.length === 0) && (
                <button
                  type="button"
                  id="btn-install-engine"
                  className="btn btn-sm btn-primary"
                  disabled={dlActive}
                  onClick={openUpdatePreview}
                >
                  <Icon name="download" size={13} />
                  {dlActive
                    ? zh
                      ? "更新中…"
                      : "Updating…"
                    : zh
                    ? `查看更新并升级 ${latestTag}`
                    : `Preview & Update ${latestTag}`}
                </button>
              )
            )}
          </div>
        }
      >
        {/* Smart 3-Way Upstream Status Strip */}
        <div
          className="row-between"
          style={{
            padding: "11px 14px",
            borderRadius: 10,
            background:
              verdict === "newer_local" && localLatestMiss.length > 0
                ? "var(--orange-soft)"
                : verdict === "outdated" || verdict === "newer_local"
                ? "var(--accent-soft)"
                : "var(--bg-subtle)",
            border: "1px solid var(--border-hairline)",
            marginBottom: 14,
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <div className="row-gap" style={{ gap: 10, flexWrap: "wrap" }}>
            <Chip
              tone={
                !cacheLoaded
                  ? "gray"
                  : verdict === "up_to_date"
                  ? "green"
                  : verdict === "newer_local" && localLatestMiss.length > 0
                  ? "orange"
                  : verdict === "outdated" || verdict === "newer_local"
                  ? "blue"
                  : "gray"
              }
            >
              {!cacheLoaded
                ? zh
                  ? "读取中"
                  : "Loading"
                : verdict === "up_to_date"
                ? zh
                  ? "已是最新"
                  : "Up to Date"
                : verdict === "newer_local"
                ? localLatestMiss.length > 0
                  ? zh
                    ? "已下载 · 待修复环境"
                    : "Downloaded · Needs Repair"
                  : zh
                  ? "本机已装新版"
                  : "Ready Locally"
                : verdict === "outdated"
                ? zh
                  ? "发现新版本"
                  : "Update Available"
                : zh
                ? "检测失败"
                : "Unavailable"}
            </Chip>
            <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>
              {!cacheLoaded
                ? zh
                  ? "正在同步本地引擎版本与上游状态…"
                  : "Syncing local engine versions and upstream status…"
                : verdict === "newer_local" && localLatestMiss.length > 0
                ? zh
                  ? `本机已下载最新版 ${latestTag}（当前仍在使用 ${activeVer || "–"}），但缺少 ${localLatestMiss.join("、")}，需先一键修复环境后再切换启动`
                  : `${latestTag} is already downloaded locally, but missing ${localLatestMiss.join(", ")} — click Repair to fix automatically`
                : verdict === "newer_local"
                ? zh
                  ? `本机已安装最新版 ${latestTag}（环境完整），当前使用 ${activeVer || "–"}`
                  : `${latestTag} is installed locally and ready (active: ${activeVer || "–"})`
                : zh
                ? `当前使用：${activeVer || "未安装"} · 上游最新：${latestTag || "–"}`
                : `Active: ${activeVer || "None"} · Latest: ${latestTag || "–"}`}
            </span>
          </div>
          {engineUpdate?.asset_name && (
            <span className="mono" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              {engineUpdate.asset_name}
              {engineUpdate.asset_size ? ` (${fmtBytes(engineUpdate.asset_size)})` : ""}
            </span>
          )}
        </div>

        {/* Active Version Broken-Env Auto-Repair Alert Box */}
        {activeItem && activeBroken && (
          <div className="repair-panel">
            <div className="row-between" style={{ flexWrap: "wrap", gap: 10 }}>
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                <div style={{ fontSize: 13.5, fontWeight: 700, color: "var(--orange-text)" }}>
                  {zh
                    ? `当前引擎 ${activeItem.name} 缺少启动依赖，直接启动会失败`
                    : `Active engine ${activeItem.name} is missing runtime dependencies`}
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                  {zh
                    ? `检测到缺少：${missingList(activeItem, zh).join("、") || "自检异常"}。点击右侧按钮将自动准备 uv、通过国内镜像执行 uv sync 建 .venv 并从旧版/官方源补齐 CUDA 13 cuBLAS，无需手动操作。`
                    : `Missing: ${missingList(activeItem, zh).join(", ") || "doctor check failed"}. Click Auto-Repair to install .venv via uv sync and provision CUDA 13 cuBLAS automatically.`}
                </div>
              </div>
              <div className="row-gap">
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={Boolean(repairingPath) || dlActive}
                  onClick={() => handleRepairVersion(activeItem, false)}
                >
                  {repairingPath === activeItem.path
                    ? zh
                      ? "正在自动修复…"
                      : "Repairing…"
                    : zh
                    ? "一键修复环境"
                    : "Auto-Repair Env"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  disabled={doctorBusy}
                  onClick={() => handleRunDoctor(activeItem.path)}
                >
                  {zh ? "重新自检" : "Re-check"}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Live Repair Progress Panel (for any version currently repairing or just finished) */}
        {(repairingPath || engineRepair || lastRepairResult) && !engineUpdateModalOpen && (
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
              <div className="row-gap">
                <Chip
                  tone={
                    repairingPath || engineRepair?.status === "running"
                      ? "blue"
                      : lastRepairResult?.ok || engineRepair?.status === "done"
                      ? "green"
                      : "orange"
                  }
                >
                  {repairingPath || engineRepair?.status === "running"
                    ? zh
                      ? "环境修复中"
                      : "Repairing"
                    : lastRepairResult?.ok || engineRepair?.status === "done"
                    ? zh
                      ? "修复完成"
                      : "Repaired"
                    : zh
                    ? "存在告警"
                    : "Warning"}
                </Chip>
                <span style={{ fontSize: 13, fontWeight: 650, color: "var(--text-primary)" }}>
                  {engineRepair?.detail ||
                    (lastRepairResult?.ok
                      ? zh
                        ? "已完成 .venv / cuBLAS 配置并通过 basalt doctor 复检"
                        : "Environment repaired and verified"
                      : lastRepairResult?.error || (zh ? "正在准备环境…" : "Preparing…"))}
                </span>
              </div>
              {!repairingPath && (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    clearEngineRepair();
                    setLastRepairResult(null);
                  }}
                >
                  {t("common.close")}
                </button>
              )}
            </div>
            {(lastRepairResult?.log || engineRepair?.log) && (
              <pre className="code-block" style={{ maxHeight: 160, overflowY: "auto" }}>
                {lastRepairResult?.log || engineRepair?.log}
              </pre>
            )}
          </div>
        )}

        {!cacheLoaded ? (
          <div className="empty-state">
            {zh ? "正在读取本地引擎目录…" : "Scanning local engine directories…"}
          </div>
        ) : versions.length === 0 ? (
          <div className="empty-state">
            {zh
              ? "未发现本地 basalt-v* 引擎目录。点击右上角「自动探测」或「查看更新并升级」安装最新引擎。"
              : "No local basalt-v* directories found. Use Auto-Discover or install the latest release above."}
          </div>
        ) : (
          versions.map((v) => {
            const broken = !v.has_venv || !v.has_cublas;
            const isRepThis = repairingPath === v.path;
            return (
              <div key={v.path} className="item-row">
                <div className="item-main">
                  <div className="item-title">
                    <span>{v.name}</span>
                    <Chip tone="blue">v{v.version}</Chip>
                    {v.active && <Chip tone="green">{zh ? "当前使用" : "Active"}</Chip>}
                    {v.newest && !v.active && <Chip tone="teal">{zh ? "本地最新" : "Newest Local"}</Chip>}
                    {!v.has_venv && <Chip tone="orange">{zh ? "缺少 .venv" : "Missing .venv"}</Chip>}
                    {!v.has_cublas && <Chip tone="orange">{zh ? "缺少 cuBLAS 13" : "Missing cuBLAS"}</Chip>}
                  </div>
                  <div className="item-meta mono">{v.path}</div>
                </div>
                <div className="row-gap">
                  {broken && (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={Boolean(repairingPath) || dlActive}
                      onClick={() => handleRepairVersion(v, !v.active && v.newest)}
                    >
                      {isRepThis
                        ? zh
                          ? "修复中…"
                          : "Repairing…"
                        : zh
                        ? "一键修复环境"
                        : "Repair Env"}
                    </button>
                  )}
                  {!v.active && (
                    <button
                      type="button"
                      className={`btn btn-sm ${broken ? "btn-secondary" : "btn-primary"}`}
                      disabled={Boolean(repairingPath) || dlActive}
                      onClick={() => handleUseVersion(v)}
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
                      disabled={Boolean(repairingPath) || dlActive}
                      onClick={() => handleDeleteVersion(v)}
                    >
                      {t("common.delete")}
                    </button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </Card>

      {/* 3. basalt_config.json Editor */}
      <Card
        title={t("eng.config")}
        subtitle={!cacheLoaded ? (zh ? "正在读取配置…" : "Loading config…") : cfgPath || cfgErr || "Not configured"}
        right={
          <div className="row-gap">
            <button type="button" className="btn btn-sm btn-secondary" disabled={!cacheLoaded} onClick={addModelEntry}>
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
        {!cacheLoaded ? (
          <div className="empty-state">
            {zh ? "正在读取 basalt_config.json…" : "Loading basalt_config.json…"}
          </div>
        ) : !cfgObj ? (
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

      {/* 4. Environment Diagnostics & basalt doctor */}
      <Card
        title={t("eng.envCheck")}
        subtitle={
          zh
            ? "实时校验 GPU 驱动、引擎二进制、Python .venv、CUDA 13 cuBLAS、配置文件与端口状态"
            : "Checks GPU driver, engine binary, Python .venv, CUDA 13 cuBLAS, config file, and port"
        }
        right={
          <button
            type="button"
            id="btn-run-doctor"
            className="btn btn-sm btn-secondary"
            disabled={doctorBusy}
            onClick={() => handleRunDoctor()}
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
        {!cacheLoaded ? (
          <div className="empty-state">{zh ? "正在检查本机运行环境…" : "Checking runtime environment…"}</div>
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))",
              gap: "8px 28px",
            }}
          >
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
        )}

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
  );
};
