import React, { useMemo, useState } from "react";
import { fmtBytes, fmtSpeed } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";
import type { EngineVersionInfo } from "../lib/types";
import { Icon } from "./Icons";
import { MarkdownView } from "./MarkdownView";

export const Card: React.FC<{
  title?: string;
  subtitle?: string;
  right?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}> = ({ title, subtitle, right, children, className }) => (
  <section className={`card ${className || ""}`}>
    {(title || subtitle || right) && (
      <div className="card-header">
        <div>
          {title && <h2 className="card-title">{title}</h2>}
          {subtitle && <div className="card-subtitle">{subtitle}</div>}
        </div>
        {right && <div className="card-right">{right}</div>}
      </div>
    )}
    {children}
  </section>
);

export const MetricWell: React.FC<{
  label: string;
  value: string;
  sub?: string;
  accent?: string;
}> = ({ label, value, sub, accent }) => (
  <div className="metric-well">
    <div className="metric-label">{label}</div>
    <div className="metric-value" style={accent ? { color: accent } : undefined}>
      {value}
    </div>
    {sub && <div className="metric-sub">{sub}</div>}
  </div>
);

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  small,
}: {
  options: Array<{ key: T; label: string }>;
  value: T;
  onChange: (key: T) => void;
  small?: boolean;
}) {
  return (
    <div className={`seg ${small ? "seg-sm" : ""}`} role="tablist">
      {options.map((opt) => (
        <button
          key={opt.key}
          type="button"
          role="tab"
          aria-selected={opt.key === value}
          className={`seg-btn ${opt.key === value ? "active" : ""}`}
          onClick={() => onChange(opt.key)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

export const Switch: React.FC<{ checked: boolean; onChange: (v: boolean) => void; id?: string }> = ({
  checked,
  onChange,
  id,
}) => (
  <button
    id={id}
    type="button"
    role="switch"
    aria-checked={checked}
    className={`switch ${checked ? "on" : ""}`}
    onClick={() => onChange(!checked)}
  >
    <span className="switch-knob" />
  </button>
);

export const Chip: React.FC<{
  tone?: "blue" | "green" | "orange" | "red" | "teal" | "gray";
  children: React.ReactNode;
}> = ({ tone = "gray", children }) => <span className={`chip chip-${tone}`}>{children}</span>;

export const MeterBar: React.FC<{ frac: number; color: string; height?: number; active?: boolean }> = ({
  frac,
  color,
  height = 7,
  active = false,
}) => {
  const pct = Math.max(0, Math.min(100, (Number.isFinite(frac) ? frac : 0) * 100));
  return (
    <div className="meter-track" style={{ height }}>
      <div
        className={`meter-fill ${active && pct > 0.5 ? "active" : ""}`}
        style={{ width: `${pct}%`, background: color }}
      />
    </div>
  );
};

export const SegBar: React.FC<{
  segments: Array<{ frac: number; color: string }>;
  height?: number;
}> = ({ segments, height = 7 }) => (
  <div className="meter-track" style={{ height }}>
    {segments
      .filter((s) => s.frac > 0.001)
      .map((s, idx) => (
        <div
          key={idx}
          className="meter-fill"
          style={{ width: `${Math.min(100, s.frac * 100)}%`, background: s.color }}
        />
      ))}
  </div>
);

export const ToastHost: React.FC = () => {
  const { toasts } = useApp();
  if (!toasts.length) return null;
  return (
    <div className="toast-host">
      {toasts.map((item) => (
        <div key={item.id} className="toast">
          {item.text}
        </div>
      ))}
    </div>
  );
};

export const ConnectModal: React.FC = () => {
  const { settings, connectModalOpen, setConnectModalOpen, patchSettings, toast, t } = useApp();
  const [url, setUrl] = useState(settings.upstream);
  const [apiKey, setApiKey] = useState(settings.api_key);
  const [saving, setSaving] = useState(false);

  React.useEffect(() => {
    if (connectModalOpen) {
      setUrl(settings.upstream);
      setApiKey(settings.api_key);
    }
  }, [connectModalOpen, settings.upstream, settings.api_key]);

  if (!connectModalOpen) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await patchSettings({ upstream: url.trim() || "http://127.0.0.1:8080", api_key: apiKey.trim() });
      toast(settings.lang === "zh" ? "连接设置已更新" : "Connection updated");
      setConnectModalOpen(false);
    } catch (err) {
      toast(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => setConnectModalOpen(false)}>
      <form className="modal-card" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-title">
          {settings.lang === "zh" ? "连接到 Basalt 引擎" : "Connect to Basalt Engine"}
        </div>
        <div>
          <label className="field-label" htmlFor="conn-url">
            {settings.lang === "zh" ? "引擎地址（本机或局域网 IP）" : "Upstream URL (Local or LAN)"}
          </label>
          <input
            id="conn-url"
            className="input mono"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://127.0.0.1:8080"
          />
        </div>
        <div>
          <label className="field-label" htmlFor="conn-key">
            {settings.lang === "zh" ? "API Key（留空则不带鉴权头）" : "API Key (optional)"}
          </label>
          <input
            id="conn-key"
            type="password"
            className="input mono"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="sk-..."
          />
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => setConnectModalOpen(false)}>
            {t("common.cancel")}
          </button>
          <button type="submit" className="btn btn-primary" disabled={saving}>
            {t("common.save")}
          </button>
        </div>
      </form>
    </div>
  );
};

export const UpdateModal: React.FC = () => {
  const {
    launcherUpdate,
    launcherDownload,
    clearLauncherDownload,
    updateModalOpen,
    setUpdateModalOpen,
    settings,
    patchSettings,
    toast,
    t,
  } = useApp();
  const [busy, setBusy] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [sessionDownloaded, setSessionDownloaded] = useState<{ tag: string; path: string } | null>(null);

  if (!updateModalOpen || !launcherUpdate?.release) return null;
  const rel = launcherUpdate.release;

  // Only treat pending_update as ready if it explicitly matches the current target release tag
  const readyPath =
    sessionDownloaded?.tag === rel.tag
      ? sessionDownloaded.path
      : settings.pending_update && settings.pending_version === rel.tag
      ? settings.pending_update
      : "";

  const isDownloading =
    busy || launcherDownload?.state === "downloading" || launcherDownload?.state === "extracting";
  const dlDone = launcherDownload?.done || 0;
  const dlTotal = launcherDownload?.total || launcherUpdate.asset_size || 0;
  const dlPct =
    launcherDownload?.state === "extracting"
      ? 100
      : dlTotal > 0
      ? Math.min(100, Math.round((dlDone / dlTotal) * 100))
      : 0;

  const handleDownload = async () => {
    setBusy(true);
    clearLauncherDownload();
    try {
      const path = await invokeCmd<string>("download_update_launcher", { release: rel });
      setSessionDownloaded({ tag: rel.tag, path });
      await patchSettings({ pending_update: path, pending_version: rel.tag });
      toast(
        settings.lang === "zh"
          ? "新版本下载并校验完成，点击立即重启更新"
          : "Update downloaded & verified — click Restart to apply"
      );
    } catch (e) {
      toast(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleInstall = async () => {
    if (installing) return;
    setInstalling(true);
    toast(
      settings.lang === "zh"
        ? "正在退出并自动替换重启，请稍候 2 秒…"
        : "Applying update and restarting…"
    );
    try {
      await invokeCmd("install_update_and_restart", { newExePath: readyPath });
    } catch (e) {
      setInstalling(false);
      setSessionDownloaded(null);
      await patchSettings({ pending_update: "", pending_version: "" }).catch(() => {});
      toast(String(e));
    }
  };

  const handleSkip = async () => {
    await patchSettings({ skip_version: rel.tag }).catch(() => {});
    setUpdateModalOpen(false);
    toast(
      settings.lang === "zh"
        ? `已忽略 ${rel.tag}（仍可在设置页手动检查更新）`
        : `Skipped ${rel.tag} (you can still check manually in Settings)`
    );
  };

  return (
    <div className="modal-backdrop" onClick={() => !isDownloading && !installing && setUpdateModalOpen(false)}>
      <div
        role="dialog"
        aria-modal="true"
        className="modal-card"
        style={{ maxWidth: 560 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-title" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
          <span>
            {settings.lang === "zh" ? `发现启动器新版本 ${rel.tag}` : `Launcher Update Available: ${rel.tag}`}
          </span>
          {launcherUpdate.asset_size ? (
            <span className="mono" style={{ fontSize: 12, fontWeight: 500, color: "var(--text-secondary)" }}>
              {fmtBytes(launcherUpdate.asset_size)}
            </span>
          ) : null}
        </div>
        <div className="modal-notes-box">
          {rel.body ? (
            <MarkdownView text={rel.body} />
          ) : (
            <div style={{ color: "var(--text-secondary)", fontSize: 13 }}>
              {settings.lang === "zh" ? "暂无更新说明" : "No release notes provided."}
            </div>
          )}
        </div>

        {isDownloading && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, color: "var(--text-secondary)" }}>
              <span>
                {launcherDownload?.state === "extracting"
                  ? settings.lang === "zh"
                    ? "正在解压并校验安装包…"
                    : "Extracting & verifying executable…"
                  : settings.lang === "zh"
                  ? `正在下载更新… ${dlTotal > 0 ? `${dlPct}%` : ""}`
                  : `Downloading update… ${dlTotal > 0 ? `${dlPct}%` : ""}`}
              </span>
              <span className="mono tabular">
                {launcherDownload?.state === "extracting"
                  ? "100%"
                  : `${fmtBytes(dlDone)}${dlTotal > 0 ? ` / ${fmtBytes(dlTotal)}` : ""}${
                      launcherDownload?.speed ? ` · ${fmtSpeed(launcherDownload.speed)}` : ""
                    }`}
              </span>
            </div>
            <div className="progress-track">
              <div
                className="progress-fill"
                style={{ width: `${Math.max(4, dlPct)}%`, transition: "width 180ms ease-out" }}
              />
            </div>
          </div>
        )}

        <div className="modal-footer" style={{ justifyContent: "space-between" }}>
          <div>
            {!readyPath && !isDownloading && (
              <button type="button" className="btn btn-secondary" onClick={handleSkip}>
                {settings.lang === "zh" ? "忽略此版本" : "Skip Version"}
              </button>
            )}
          </div>
          <div className="row-gap">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={isDownloading || installing}
              onClick={() => setUpdateModalOpen(false)}
            >
              {t("common.close")}
            </button>
            {readyPath ? (
              <button type="button" className="btn btn-primary" disabled={installing} onClick={handleInstall}>
                {installing
                  ? settings.lang === "zh"
                    ? "正在重启并更新…"
                    : "Restarting…"
                  : settings.lang === "zh"
                  ? "立即重启并更新"
                  : "Restart & Install"}
              </button>
            ) : (
              <button type="button" className="btn btn-primary" disabled={isDownloading} onClick={handleDownload}>
                {isDownloading
                  ? launcherDownload?.state === "extracting"
                    ? settings.lang === "zh"
                      ? "正在校验…"
                      : "Verifying…"
                    : settings.lang === "zh"
                    ? "正在下载…"
                    : "Downloading…"
                  : settings.lang === "zh"
                  ? "下载更新"
                  : "Download Update"}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

interface EngineRepairRes {
  ok: boolean;
  path: string;
  repaired_venv?: boolean;
  repaired_cublas?: boolean;
  has_venv?: boolean;
  has_cublas?: boolean;
  log?: string;
  error?: string;
}

interface EngineInstallRes {
  path: string;
  repair?: EngineRepairRes;
  restarted?: boolean;
  was_running?: boolean;
}

function parseVerNums(v?: string | null): [number, number, number] {
  if (!v) return [0, 0, 0];
  const nums = v
    .split(/[^0-9]+/)
    .filter(Boolean)
    .map((x) => parseInt(x, 10) || 0);
  return [nums[0] || 0, nums[1] || 0, nums[2] || 0];
}

function cmpVerNums(a?: string | null, b?: string | null): number {
  const va = parseVerNums(a);
  const vb = parseVerNums(b);
  for (let i = 0; i < 3; i++) {
    if (va[i] !== vb[i]) return va[i] > vb[i] ? 1 : -1;
  }
  return 0;
}

function missingDeps(v: EngineVersionInfo, zh: boolean): string[] {
  const miss: string[] = [];
  if (!v.has_venv) miss.push(zh ? "Python 依赖环境 (.venv)" : "Python .venv");
  if (!v.has_cublas) miss.push(zh ? "CUDA 13 cuBLAS 运行库" : "CUDA 13 cuBLAS");
  return miss;
}

export const EngineUpdateModal: React.FC = () => {
  const {
    engineUpdate,
    engineUpdateModalOpen,
    setEngineUpdateModalOpen,
    engineDownload,
    engineCache,
    engineProc,
    connected,
    settings,
    clearEngineRepair,
    refreshEngineCache,
    checkEngineUpdate,
    toast,
    t,
  } = useApp();

  const [installingEng, setInstallingEng] = useState(false);
  const [repairingEng, setRepairingEng] = useState(false);
  const [installOutcome, setInstallOutcome] = useState<EngineInstallRes | null>(null);
  const [installErr, setInstallErr] = useState("");

  const zh = settings.lang === "zh";
  const rel = engineUpdate?.release || null;
  const latestTag = engineUpdate?.latest || rel?.tag || "";
  const { versions, activeVer } = engineCache;

  const activeItem = useMemo(() => versions.find((v) => v.active) || null, [versions]);
  const localLatestHit = useMemo(() => {
    if (!latestTag) return null;
    return versions.find((v) => cmpVerNums(v.version, latestTag) >= 0) || null;
  }, [versions, latestTag]);
  const localLatestMiss = localLatestHit ? missingDeps(localLatestHit, zh) : [];
  const verdict =
    activeItem && latestTag && cmpVerNums(activeItem.version, latestTag) >= 0
      ? "up_to_date"
      : localLatestHit
      ? "newer_local"
      : "outdated";

  const isRunning =
    engineProc.state === "running" || engineProc.state === "starting" || engineProc.state === "ready" || connected;
  const dlActive =
    installingEng ||
    repairingEng ||
    engineDownload?.state === "downloading" ||
    engineDownload?.state === "unzipping" ||
    engineDownload?.state === "repairing";
  const dlFrac =
    engineDownload && engineDownload.total > 0 ? Math.min(1, engineDownload.done / engineDownload.total) : 0;

  const stageIdx = useMemo(() => {
    if (installOutcome) return installOutcome.repair?.ok ? 4 : 3;
    if (!dlActive) return -1;
    if (repairingEng) return 2;
    const st = engineDownload?.stage || "dl";
    if (st === "dl") return 0;
    if (st === "unzip") return 1;
    if (st === "repair_uv" || st === "repair_venv" || st === "repair_cublas") return 2;
    if (st === "repair_doctor") return 3;
    if (st === "repair_done" || st === "done") return 4;
    return 2;
  }, [dlActive, engineDownload?.stage, installOutcome, repairingEng]);

  const destPreviewDir = useMemo(() => {
    const base =
      activeItem?.path.replace(/[\\/][^\\/]+$/, "") ||
      settings.engine_cwd ||
      "D:\\Basalt";
    const verClean = (rel?.tag || latestTag || "").replace(/^v/, "");
    return verClean ? `${base}\\basalt-v${verClean}` : base;
  }, [activeItem?.path, latestTag, rel?.tag, settings.engine_cwd]);

  React.useEffect(() => {
    if (engineUpdateModalOpen) {
      setInstallOutcome(null);
      setInstallErr("");
    }
  }, [engineUpdateModalOpen, rel?.tag]);

  if (!engineUpdateModalOpen || !rel) return null;

  const handleInstall = async () => {
    setInstallingEng(true);
    setInstallOutcome(null);
    setInstallErr("");
    clearEngineRepair();
    try {
      const res = await invokeCmd<EngineInstallRes>("download_engine_release", {
        release: rel,
        autoRepair: true,
      });
      setInstallOutcome(res);
      if (res?.repair?.ok) {
        toast(
          res.restarted
            ? zh
              ? `已更新到 ${latestTag}、自动配置环境并重启引擎`
              : `Updated to ${latestTag}, repaired env, and restarted`
            : zh
            ? `已安装 ${latestTag} 并完成环境配置与自检`
            : `Installed & configured ${latestTag}`
        );
      } else {
        toast(
          zh
            ? `已解压 ${latestTag}，但环境自检存在告警，请查看详情`
            : `Extracted ${latestTag}, but environment check reported warnings`
        );
      }
      const { ver } = await refreshEngineCache({ deep: false, silent: false });
      await checkEngineUpdate(false, ver || undefined);
    } catch (e) {
      const msg = String(e);
      setInstallErr(msg);
      toast(msg);
    } finally {
      setInstallingEng(false);
    }
  };

  const handleRepairLocal = async () => {
    if (!localLatestHit || dlActive) return;
    setRepairingEng(true);
    setInstallOutcome(null);
    setInstallErr("");
    clearEngineRepair();
    try {
      const res = await invokeCmd<EngineRepairRes>("repair_engine_env", {
        path: localLatestHit.path,
        switchAfter: true,
      });
      setInstallOutcome({ path: localLatestHit.path, repair: res });
      if (res?.ok) {
        toast(
          zh
            ? `${localLatestHit.name} 环境修复成功，已设为当前使用引擎`
            : `Repaired and activated ${localLatestHit.name}`
        );
      } else {
        toast(
          zh
            ? `修复过程遇到异常：${res?.error || "请查看下方修复日志排查"}`
            : `Repair finished with issues: ${res?.error || "check log below"}`
        );
      }
      const { ver } = await refreshEngineCache({ deep: false, silent: false });
      await checkEngineUpdate(false, ver || undefined);
    } catch (e) {
      const msg = String(e);
      setInstallErr(msg);
      toast(msg);
    } finally {
      setRepairingEng(false);
    }
  };

  const handleCancel = async () => {
    try {
      await invokeCmd("cancel_engine_download");
      toast(zh ? "已取消引擎下载" : "Engine download cancelled");
    } catch (e) {
      toast(String(e));
    }
  };

  const handleSkip = () => {
    try {
      window.localStorage.setItem("basalt_skip_engine_ver", rel.tag);
    } catch {
      // ignore storage failures
    }
    setEngineUpdateModalOpen(false);
    toast(
      zh
        ? `已忽略引擎 ${rel.tag} 自动提醒（仍可在引擎页手动检查更新）`
        : `Skipped engine ${rel.tag} popup (still available on Engine page)`
    );
  };

  return (
    <div
      className="modal-backdrop"
      onClick={() => {
        if (!dlActive) setEngineUpdateModalOpen(false);
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Basalt Engine Update"
        className="modal-card"
        style={{ maxWidth: 660 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="row-between">
          <div className="row-gap">
            <div className="modal-title">
              {zh ? "发现 Basalt 引擎新版本" : "Basalt Engine Update"}
            </div>
            <Chip tone="blue">
              v{activeVer || "–"} → {rel.tag}
            </Chip>
          </div>
          {rel.published && <Chip tone="gray">{rel.published.slice(0, 10)}</Chip>}
        </div>

        <div className="modal-meta-grid">
          <div>
            <div style={{ color: "var(--text-tertiary)", marginBottom: 2 }}>
              {zh ? "安装包" : "Package"}
            </div>
            <div className="mono" style={{ fontWeight: 600, wordBreak: "break-all" }}>
              {engineUpdate?.asset_name || "basalt-windows-x64.zip"}
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-tertiary)", marginBottom: 2 }}>
              {zh ? "体积" : "Size"}
            </div>
            <div className="tabular" style={{ fontWeight: 600 }}>
              {engineUpdate?.asset_size ? fmtBytes(engineUpdate.asset_size) : zh ? "未知" : "Unknown"}
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-tertiary)", marginBottom: 2 }}>
              {zh ? "安装目录（保留旧版）" : "Install Dir (keeps old)"}
            </div>
            <div className="mono" style={{ fontWeight: 600, wordBreak: "break-all" }}>
              {destPreviewDir}
            </div>
          </div>
        </div>

        <div>
          <div className="row-between" style={{ marginBottom: 6 }}>
            <span style={{ fontSize: 13, fontWeight: 700, color: "var(--text-primary)" }}>
              {zh ? "本次更新内容" : "What's New"}
            </span>
            {rel.url && (
              <a
                href={rel.url}
                target="_blank"
                rel="noreferrer"
                className="md-link"
                style={{ fontSize: 12 }}
              >
                {zh ? "在 GitHub 查看完整说明 ↗" : "View on GitHub ↗"}
              </a>
            )}
          </div>
          <div className="modal-notes-box">
            {rel.body ? (
              <MarkdownView text={rel.body} />
            ) : (
              <div style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                {zh ? "上游 Release 未附带文字更新说明，可点击右上角在 GitHub 查看提交记录。" : "No release notes text attached."}
              </div>
            )}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, fontWeight: 650, color: "var(--text-secondary)", marginBottom: 6 }}>
            {zh
              ? "全自动升级流程（旧版本目录将保留，随时可回切）："
              : "Automated upgrade pipeline (previous version preserved for rollback):"}
          </div>
          <div className="pipeline-steps">
            {[
              zh ? "1. 镜像下载" : "1. Download",
              zh ? "2. 解压标记" : "2. Extract",
              zh ? "3. 配 .venv/cuBLAS" : "3. .venv & cuBLAS",
              zh ? "4. 自检并切换" : "4. Verify & Switch",
            ].map((lbl, idx) => {
              const cls =
                installErr && stageIdx === idx
                  ? "error"
                  : stageIdx > idx
                  ? "done"
                  : stageIdx === idx && dlActive
                  ? "active"
                  : "";
              return (
                <div key={lbl} className={`pipeline-step ${cls}`}>
                  <span>{cls === "done" ? "✓" : cls === "active" ? "●" : cls === "error" ? "!" : "○"}</span>
                  <span>{lbl}</span>
                </div>
              );
            })}
          </div>
        </div>

        {dlActive && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div className="row-between" style={{ fontSize: 12.5, fontWeight: 600 }}>
              <span>
                {repairingEng || engineDownload?.state === "repairing"
                  ? engineDownload?.detail || (zh ? "正在自动配置 .venv 与 CUDA 13 cuBLAS…" : "Configuring .venv & cuBLAS…")
                  : engineDownload?.stage === "unzip"
                  ? zh
                    ? "正在解压新版引擎并写入版本号…"
                    : "Extracting archive…"
                  : zh
                  ? "正在下载引擎安装包（国内镜像优先）…"
                  : "Downloading engine archive…"}
              </span>
              <span className="tabular mono">
                {engineDownload?.stage === "dl" && !repairingEng
                  ? `${fmtBytes(engineDownload.done)} / ${fmtBytes(engineDownload.total)} · ${fmtSpeed(engineDownload.speed)}`
                  : engineDownload?.stage === "unzip"
                  ? `${Math.round(dlFrac * 100)}%`
                  : ""}
              </span>
            </div>
            <MeterBar
              frac={repairingEng || engineDownload?.state === "repairing" ? 0.82 : dlFrac}
              active={dlActive}
              color="var(--accent)"
              height={8}
            />
          </div>
        )}

        {installErr && (
          <div style={{ fontSize: 12.5, color: "var(--red-text)", fontWeight: 600 }}>{installErr}</div>
        )}

        {installOutcome && (
          <div
            style={{
              padding: "10px 12px",
              borderRadius: 9,
              background: installOutcome.repair?.ok ? "var(--green-soft)" : "var(--orange-soft)",
              fontSize: 12.5,
              display: "flex",
              flexDirection: "column",
              gap: 6,
            }}
          >
            <strong style={{ color: installOutcome.repair?.ok ? "var(--green-text)" : "var(--orange-text)" }}>
              {installOutcome.repair?.ok
                ? installOutcome.restarted
                  ? zh
                    ? "升级完成：已自动配置 .venv / cuBLAS、通过 basalt doctor 自检并重启引擎！"
                    : "Upgrade complete: .venv/cuBLAS verified and engine restarted!"
                  : zh
                  ? "升级完成：已自动配置 .venv / cuBLAS、通过 basalt doctor 自检并设为当前引擎！"
                  : "Upgrade complete: .venv/cuBLAS verified and activated!"
                : zh
                ? "引擎已解压切换，但自动修复存在告警，请查看下方日志："
                : "Engine extracted, but auto-repair reported issues:"}
            </strong>
            {installOutcome.repair?.log && (
              <pre className="code-block" style={{ maxHeight: 130, overflowY: "auto" }}>
                {installOutcome.repair.log}
              </pre>
            )}
          </div>
        )}

        <div className="modal-footer" style={{ justifyContent: "space-between" }}>
          <div>
            {!dlActive && !installOutcome && verdict === "outdated" && (
              <button type="button" className="btn btn-secondary" onClick={handleSkip}>
                {zh ? "忽略此版本" : "Skip Version"}
              </button>
            )}
          </div>
          <div className="row-gap">
            {dlActive && !repairingEng ? (
              <button type="button" className="btn btn-danger" onClick={handleCancel}>
                {t("common.cancel")}
              </button>
            ) : dlActive ? null : (
              <>
                <button type="button" className="btn btn-secondary" onClick={() => setEngineUpdateModalOpen(false)}>
                  {installOutcome ? t("common.close") : zh ? "暂不更新" : "Not Now"}
                </button>
                {!installOutcome &&
                  (verdict === "newer_local" && localLatestHit && localLatestMiss.length > 0 ? (
                    <button type="button" className="btn btn-primary" onClick={handleRepairLocal}>
                      {zh ? `一键修复已下载的 ${latestTag} 并切换` : `Repair Local ${latestTag} & Switch`}
                    </button>
                  ) : (
                    <button type="button" className="btn btn-primary" onClick={handleInstall}>
                      <Icon name="download" size={14} />
                      {isRunning
                        ? zh
                          ? `停止引擎并升级到 ${rel.tag}`
                          : `Stop & Upgrade to ${rel.tag}`
                        : zh
                        ? `确认下载并自动配置 ${rel.tag}`
                        : `Download & Auto-Setup ${rel.tag}`}
                    </button>
                  ))}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export const CloseModal: React.FC = () => {
  const { closeModalOpen, closeModalEngineAlive, setCloseModalOpen, settings, patchSettings } = useApp();
  const [remember, setRemember] = useState(false);

  if (!closeModalOpen) return null;

  const zh = settings.lang === "zh";
  const act = async (mode: "hide" | "exit" | "exit_keep") => {
    if (remember && (mode === "hide" || mode === "exit")) {
      await patchSettings({ close_action: mode });
    }
    setCloseModalOpen(false);
    await invokeCmd("perform_window_close", { action: mode });
  };

  return (
    <div className="modal-backdrop" onClick={() => setCloseModalOpen(false)}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-title">
          {zh ? "关闭 Basalt 启动器" : "Close Basalt Launcher"}
        </div>
        <div style={{ color: "var(--text-secondary)", fontSize: 13.5, lineHeight: 1.55 }}>
          {closeModalEngineAlive
            ? zh
              ? "当前有本程序拉起的 Basalt 推理引擎正在运行。关闭窗口时希望如何处理？"
              : "A local Basalt engine started by this launcher is currently running. What should happen when closing the window?"
            : zh
            ? "关闭窗口时，希望将启动器最小化到系统托盘（可随时从托盘一键打开或启动引擎），还是直接退出程序？"
            : "Would you like to minimize Basalt Launcher to the system tray (so you can reopen or start the engine anytime) or quit completely?"}
        </div>
        <label className="row-gap" style={{ cursor: "pointer", fontSize: 13 }}>
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          <span>{zh ? "记住我的选择（之后可在设置页修改）" : "Remember my choice (changeable in Settings)"}</span>
        </label>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => setCloseModalOpen(false)}>
            {zh ? "取消" : "Cancel"}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => act("hide")}>
            {closeModalEngineAlive
              ? zh
                ? "最小化到托盘（保持引擎运行）"
                : "Minimize to Tray (Keep Engine)"
              : zh
              ? "最小化到系统托盘"
              : "Minimize to Tray"}
          </button>
          <button type="button" className="btn btn-danger" onClick={() => act("exit")}>
            {closeModalEngineAlive
              ? zh
                ? "退出并停止引擎"
                : "Quit & Stop Engine"
              : zh
              ? "直接退出"
              : "Quit"}
          </button>
        </div>
      </div>
    </div>
  );
};

export const ConfirmModal: React.FC = () => {
  const { confirmDialog, resolveConfirm, settings, t } = useApp();

  React.useEffect(() => {
    if (!confirmDialog) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") resolveConfirm(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmDialog, resolveConfirm]);

  if (!confirmDialog) return null;

  const zh = settings.lang === "zh";
  return (
    <div className="modal-backdrop" onClick={() => resolveConfirm(false)}>
      <div
        role="alertdialog"
        aria-modal="true"
        aria-label={confirmDialog.title}
        className="modal-card"
        style={{ maxWidth: 440 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-title">{confirmDialog.title}</div>
        <div style={{ color: "var(--text-secondary)", fontSize: 13.5, lineHeight: 1.55 }}>
          {confirmDialog.message}
        </div>
        {confirmDialog.detail && (
          <div className="code-block" style={{ fontSize: 12, wordBreak: "break-all" }}>
            {confirmDialog.detail}
          </div>
        )}
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={() => resolveConfirm(false)}>
            {confirmDialog.cancelText || t("common.cancel")}
          </button>
          <button
            type="button"
            className={`btn ${confirmDialog.danger ? "btn-danger" : "btn-primary"}`}
            onClick={() => resolveConfirm(true)}
          >
            {confirmDialog.confirmText || (zh ? "确认" : "Confirm")}
          </button>
        </div>
      </div>
    </div>
  );
};

