import React, { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, SegBar, Segmented, Switch } from "../components/Ui";
import { fmtGiB } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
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

export const EnginePage: React.FC = () => {
  const { engineProc, settings, patchSettings, startEngine, stopEngine, toast, t } = useApp();
  const [versions, setVersions] = useState<EngineVersionInfo[]>([]);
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

  const loadAll = useCallback(async () => {
    try {
      const [disc, cfg, files, env] = await Promise.all([
        invokeCmd<{ versions: EngineVersionInfo[]; port_pid: typeof portPid; discovered: { config: string; engine_dir: string; models_dir: string } }>(
          "engine_discover"
        ),
        invokeCmd<{ path: string; config: Record<string, unknown> | null; error: string }>("engine_read_config", {}),
        invokeCmd<LocalModelFile[]>("list_local_models"),
        invokeCmd<{ checks: EnvCheckItem[] }>("engine_check_env"),
      ]);
      setVersions(disc?.versions || []);
      setPortPid(disc?.port_pid || null);
      setCfgPath(cfg?.path || "");
      setCfgObj(cfg?.config || null);
      setCfgErr(cfg?.error || "");
      const fl = Array.isArray(files) ? files : [];
      setLocalModels(fl);
      if (fl.length && !planModel) setPlanModel(fl[0].path);
      setChecks(env?.checks || []);
    } catch (e) {
      toast(String(e));
    }
  }, [planModel, toast]);

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
        toast(settings.lang === "zh" ? "已自动探测并填入引擎路径" : "Engine paths auto-discovered");
        loadAll();
      } else {
        toast(settings.lang === "zh" ? "未在常见目录找到 Basalt 引擎" : "No Basalt engine found in standard locations");
      }
    } catch (e) {
      toast(String(e));
    }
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
      toast(settings.lang === "zh" ? "配置已保存（重启引擎后生效）" : "Config saved (restart engine to apply)");
    } catch (e) {
      toast(String(e));
    } finally {
      setSaving(false);
    }
  };

  const cfgModels = (cfgObj?.models as Record<string, unknown>[]) || [];
  const cfgServer = (cfgObj?.server as Record<string, unknown>) || {};
  const cfgEngine = (cfgObj?.engine as Record<string, unknown>) || {};

  const isRunning = engineProc.state === "running" || engineProc.state === "starting" || engineProc.state === "ready";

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
          <button type="button" className="btn btn-sm btn-secondary" onClick={loadAll}>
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
              <button type="button" className="btn btn-sm btn-danger" onClick={stopEngine}>
                <Icon name="stop" size={13} />
                {t("top.stop")}
              </button>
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
            <span className="kv-k">{settings.lang === "zh" ? "端口监听探测" : "Port Probe"}</span>
            <span className="kv-v mono">
              {portPid
                ? `:${portPid.port} → PID ${portPid.pid} (${portPid.name || "process"})`
                : settings.lang === "zh"
                ? "未检测到外部监听进程"
                : "No external listener detected"}
            </span>
          </div>
          {engineProc.last_cmd && (
            <div className="code-block">{engineProc.last_cmd}</div>
          )}
          {engineProc.last_error && (
            <div style={{ color: "var(--red-text)", fontSize: 13, fontWeight: 600 }}>{engineProc.last_error}</div>
          )}
        </div>
      </Card>

      {/* 2. Engine Versions */}
      <Card title={t("eng.versions")} subtitle={`${versions.length} installed`}>
        {versions.length === 0 ? (
          <div className="empty-state">
            {settings.lang === "zh"
              ? "未发现本地 basalt-v* 引擎目录。点击右上角「自动探测」或在下方设置路径。"
              : "No local basalt-v* directories found."}
          </div>
        ) : (
          versions.map((v) => (
            <div key={v.path} className="item-row">
              <div className="item-main">
                <div className="item-title">
                  <span>{v.name}</span>
                  <Chip tone="blue">v{v.version}</Chip>
                  {v.active && <Chip tone="green">{settings.lang === "zh" ? "当前使用" : "Active"}</Chip>}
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
                      toast(settings.lang === "zh" ? `已切换到 ${v.name}` : `Switched to ${v.name}`);
                      loadAll();
                    }}
                  >
                    {settings.lang === "zh" ? "设为当前" : "Use"}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => invokeCmd("reveal_file", { path: v.path }).catch(() => {})}
                >
                  {t("common.openDir")}
                </button>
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
                    <strong>{String(m.alias || `Model #${idx + 1}`)}</strong>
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
                      <input
                        className="input mono"
                        value={String(m.model ?? "")}
                        onChange={(e) => updateModelField(idx, "model", e.target.value)}
                      />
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

      {/* 4. Memory Planner + Environment Diagnostics */}
      <div className="grid-2">
        <Card title={t("eng.planner")}>
          {localModels.length === 0 ? (
            <div className="empty-state">
              {settings.lang === "zh" ? "扫描到 .basalt 文件后可进行显存/内存分层估算" : "Add a .basalt file to run memory planning"}
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div>
                <label className="field-label">{settings.lang === "zh" ? "权重文件" : "Model File"}</label>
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
                      { frac: (planRes.exp_ram_gib || 0) / Math.max(planRes.experts_gib || 1, 0.1), color: "var(--accent)" },
                      { frac: (planRes.exp_disk_gib || 0) / Math.max(planRes.experts_gib || 1, 0.1), color: "var(--orange-bright)" },
                    ]}
                  />
                </div>
              )}
            </div>
          )}
        </Card>

        <Card title={t("eng.envCheck")}>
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
        </Card>
      </div>
    </div>
  );
};
