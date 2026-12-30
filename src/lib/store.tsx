import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { createTranslator } from "./i18n";
import { invokeCmd, isTauriEnv, listenEvent } from "./tauri";
import type {
  BootstrapPayload,
  DownloadProgress,
  EngineDownloadProgress,
  EngineProcessState,
  EngineRepairProgress,
  EngineSnapshot,
  HardwarePayload,
  LauncherDownloadProgress,
  LogEntry,
  MonitorRequest,
  NavKey,
  SavingsSummary,
  Settings,
  TabKey,
  UpdateCheckResult,
} from "./types";

export const NAV_TABS: Record<NavKey, TabKey[]> = {
  ov: ["ov"],
  slots: ["slots"],
  hw: ["hw"],
  eng: ["eng"],
  models: ["models", "lib"],
  run: ["bench", "docs", "tools"],
  chat: ["chat"],
  svc: ["svc", "req", "logs"],
  set: ["set"],
};

const TAB_OWNER: Record<TabKey, NavKey> = {
  ov: "ov",
  slots: "slots",
  hw: "hw",
  eng: "eng",
  models: "models",
  lib: "models",
  bench: "run",
  docs: "run",
  tools: "run",
  chat: "chat",
  svc: "svc",
  req: "svc",
  logs: "svc",
  set: "set",
};

interface ToastItem {
  id: number;
  text: string;
}

interface AppStoreValue {
  ready: boolean;
  version: string;
  dataDir: string;
  localMode: boolean;
  lanIp: string;
  settings: Settings;
  connected: boolean;
  engineProc: EngineProcessState;
  snapshot: EngineSnapshot | null;
  lastSnapshot: EngineSnapshot | null;
  status: Record<string, unknown> | null;
  health: Record<string, unknown> | null;
  props: Record<string, unknown> | null;
  monitor: { requests?: MonitorRequest[]; capacity?: number } | null;
  savings: SavingsSummary;
  hw: HardwarePayload | null;
  logs: LogEntry[];
  downloads: Record<string, DownloadProgress>;
  launcherUpdate: UpdateCheckResult | null;
  launcherDownload: LauncherDownloadProgress | null;
  engineUpdate: UpdateCheckResult | null;
  engineDownload: EngineDownloadProgress | null;
  engineRepair: EngineRepairProgress | null;
  navKey: NavKey;
  tab: TabKey;
  connectModalOpen: boolean;
  updateModalOpen: boolean;
  closeModalOpen: boolean;
  closeModalEngineAlive: boolean;
  toasts: ToastItem[];
  t: (key: string) => string;
  navigate: (target: NavKey | TabKey, sub?: TabKey) => void;
  patchSettings: (patch: Partial<Settings>) => Promise<void>;
  toast: (text: string) => void;
  clearLogs: () => void;
  clearEngineRepair: () => void;
  clearLauncherDownload: () => void;
  removeDownloadEntry: (id: string, filename?: string) => void;
  setConnectModalOpen: (v: boolean) => void;
  setUpdateModalOpen: (v: boolean) => void;
  setCloseModalOpen: (v: boolean) => void;
  startEngine: () => Promise<void>;
  stopEngine: () => Promise<void>;
  checkLauncherUpdate: (manual?: boolean) => Promise<void>;
  checkEngineUpdate: (manual?: boolean, localVerOverride?: string) => Promise<UpdateCheckResult | null>;
}

const DEFAULT_SETTINGS: Settings = {
  upstream: "http://127.0.0.1:8080",
  api_key: "",
  lang: "zh",
  slots: 3,
  models: [],
  bench: null,
  engine_cmd: "",
  engine_cwd: "",
  engine_dir: "",
  engine_stop_cmd: "",
  engine_config: "",
  models_dir: "",
  watchdog_stop_cmd: "",
  watchdog_start_cmd: "",
  close_action: "ask",
  theme: "light",
  ui_scale: 1.0,
  autostart: false,
  auto_model: "",
  auto_check_update: true,
  skip_version: "",
  pending_update: "",
  pending_version: "",
  hub_source: "auto",
};

const EMPTY_SAVINGS: SavingsSummary = {
  today_cost: 0,
  today_reqs: 0,
  today_in: 0,
  today_out: 0,
  today_cache: 0,
  week_cost: 0,
  week_reqs: 0,
  week_tokens: 0,
  days: [],
};

const AppStore = createContext<AppStoreValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [ready, setReady] = useState(false);
  const [version, setVersion] = useState("2.1.2");
  const [dataDir, setDataDir] = useState("");
  const [localMode, setLocalMode] = useState(true);
  const [lanIp, setLanIp] = useState("127.0.0.1");
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [connected, setConnected] = useState(false);
  const [engineProc, setEngineProc] = useState<EngineProcessState>({
    state: "idle",
    pid: null,
    started_at: null,
    ready_s: null,
    last_error: "",
    last_cmd: "",
    port_pid: null,
  });
  const [snapshot, setSnapshot] = useState<EngineSnapshot | null>(null);
  const [lastSnapshot, setLastSnapshot] = useState<EngineSnapshot | null>(null);
  const [status, setStatus] = useState<Record<string, unknown> | null>(null);
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [props, setProps] = useState<Record<string, unknown> | null>(null);
  const [monitor, setMonitor] = useState<{ requests?: MonitorRequest[]; capacity?: number } | null>(null);
  const [savings, setSavings] = useState<SavingsSummary>(EMPTY_SAVINGS);
  const [hw, setHw] = useState<HardwarePayload | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [downloads, setDownloads] = useState<Record<string, DownloadProgress>>({});
  const [launcherUpdate, setLauncherUpdate] = useState<UpdateCheckResult | null>(null);
  const [launcherDownload, setLauncherDownload] = useState<LauncherDownloadProgress | null>(null);
  const [engineUpdate, setEngineUpdate] = useState<UpdateCheckResult | null>(null);
  const [engineDownload, setEngineDownload] = useState<EngineDownloadProgress | null>(null);
  const [engineRepair, setEngineRepair] = useState<EngineRepairProgress | null>(null);
  const [navKey, setNavKey] = useState<NavKey>("ov");
  const [tab, setTab] = useState<TabKey>("ov");
  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const [updateModalOpen, setUpdateModalOpen] = useState(false);
  const [closeModalOpen, setCloseModalOpen] = useState(false);
  const [closeModalEngineAlive, setCloseModalEngineAlive] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const toast = useCallback((text: string) => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-3), { id, text }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((x) => x.id !== id));
    }, 3600);
  }, []);

  const t = useMemo(() => createTranslator(settings.lang), [settings.lang]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", settings.theme);
    document.documentElement.lang = settings.lang === "zh" ? "zh-CN" : "en";
    const scale = Number.isFinite(settings.ui_scale) ? Math.max(0.75, Math.min(2.5, settings.ui_scale)) : 1.0;
    if (isTauriEnv()) {
      document.documentElement.style.zoom = "";
      invokeCmd("set_ui_zoom", { scale }).catch(() => {});
    } else {
      document.documentElement.style.zoom = scale === 1 ? "" : String(scale);
    }
  }, [settings.theme, settings.lang, settings.ui_scale]);

  const checkLauncherUpdate = useCallback(
    async (manual = false) => {
      try {
        const res = await invokeCmd<UpdateCheckResult>("check_launcher_only", {});
        if (res && res.state) {
          setLauncherUpdate(res);
          if (manual) {
            if (res.state === "outdated") {
              setUpdateModalOpen(true);
            } else if (res.state === "latest") {
              toast(settings.lang === "zh" ? `启动器已是最新版本 v${version}` : `Launcher is up to date (v${version})`);
            } else {
              toast(settings.lang === "zh" ? "暂时无法连接到 GitHub Releases" : "Unable to reach GitHub Releases");
            }
          }
        }
      } catch (e) {
        if (manual) toast(String(e));
      }
    },
    [settings.lang, toast, version]
  );

  const checkEngineUpdate = useCallback(
    async (manual = false, localVerOverride?: string): Promise<UpdateCheckResult | null> => {
      try {
        const res = await invokeCmd<{ launcher: UpdateCheckResult; engine: UpdateCheckResult | null }>(
          "check_updates",
          localVerOverride ? { engineLocalVer: localVerOverride } : {}
        );
        if (res?.launcher) setLauncherUpdate(res.launcher);
        if (res?.engine) {
          setEngineUpdate(res.engine);
          if (manual) {
            if (res.engine.state === "outdated") {
              toast(
                settings.lang === "zh"
                  ? `发现引擎新版本 ${res.engine.latest}（当前 ${res.engine.local || "未安装"}）`
                  : `Engine update available: ${res.engine.latest} (local ${res.engine.local || "none"})`
              );
            } else if (res.engine.state === "latest") {
              toast(
                settings.lang === "zh"
                  ? `引擎已是最新版本 ${res.engine.latest || res.engine.local}`
                  : `Engine is up to date (${res.engine.latest || res.engine.local})`
              );
            } else {
              toast(settings.lang === "zh" ? "无法检测上游引擎版本（网络超时或受限）" : "Could not check engine release");
            }
          }
          return res.engine;
        }
        return null;
      } catch (e) {
        if (manual) toast(String(e));
        return null;
      }
    },
    [settings.lang, toast]
  );

  useEffect(() => {
    let alive = true;
    const unsubs: Array<() => void> = [];

    (async () => {
      try {
        const boot = await invokeCmd<BootstrapPayload>("get_bootstrap");
        if (!alive) return;
        setVersion(boot.version || "2.1.2");
        setDataDir(boot.data_dir || "");
        setLocalMode(boot.local_mode);
        setLanIp(boot.lan_ip || "127.0.0.1");
        setSettings(boot.settings);
        setConnected(boot.connected);
        setEngineProc(boot.engine_proc);
        setSnapshot(boot.state_snapshot);
        if (boot.state_snapshot) setLastSnapshot(boot.state_snapshot);
        setStatus(boot.status);
        setHealth(boot.health);
        setProps(boot.props);
        setMonitor(boot.monitor);
        if (boot.savings) setSavings(boot.savings);
        if (boot.hw) setHw(boot.hw);
        setReady(true);

        // Check launcher updates fast & independently of engine state; check engine updates separately
        if (boot.settings.auto_check_update) {
          window.setTimeout(() => {
            invokeCmd<UpdateCheckResult>("check_launcher_only", {})
              .then((r) => {
                if (!alive) return;
                if (r?.state) setLauncherUpdate(r);
              })
              .catch(() => {});
          }, 400);
          window.setTimeout(() => {
            invokeCmd<{ launcher: UpdateCheckResult; engine: UpdateCheckResult | null }>("check_updates", {})
              .then((r) => {
                if (!alive) return;
                if (r?.launcher && r.launcher.state !== "unknown") setLauncherUpdate(r.launcher);
                if (r?.engine) setEngineUpdate(r.engine);
              })
              .catch(() => {});
          }, 1500);
        }
      } catch {
        if (alive) setReady(true);
      }
    })();

    (async () => {
      unsubs.push(
        await listenEvent<EngineSnapshot>("engine-state", (s) => {
          setSnapshot(s);
          setLastSnapshot(s);
          setConnected(true);
        })
      );
      unsubs.push(
        await listenEvent<{ connected: boolean }>("connection-state", (p) => {
          setConnected(p.connected);
          if (!p.connected) setSnapshot(null);
        })
      );
      unsubs.push(
        await listenEvent<EngineProcessState>("engine-proc", (p) => {
          setEngineProc(p);
        })
      );
      unsubs.push(
        await listenEvent<{
          status: Record<string, unknown> | null;
          health: Record<string, unknown> | null;
          props: Record<string, unknown> | null;
          monitor: { requests?: MonitorRequest[]; capacity?: number } | null;
          savings: SavingsSummary;
          engine_proc: EngineProcessState;
        }>("service-poll", (p) => {
          setStatus(p.status);
          setHealth(p.health);
          if (p.props) setProps(p.props);
          if (p.monitor) setMonitor(p.monitor);
          if (p.savings) setSavings(p.savings);
          if (p.engine_proc) setEngineProc(p.engine_proc);
        })
      );
      unsubs.push(
        await listenEvent<HardwarePayload>("hw-update", (p) => {
          setHw(p);
        })
      );
      unsubs.push(
        await listenEvent<{ reset?: boolean; lines?: LogEntry[] }>("engine-logs", (p) => {
          setLogs((prev) => {
            const base = p.reset ? [] : prev;
            const incoming = Array.isArray(p.lines) ? p.lines : [];
            if (!incoming.length && !p.reset) return prev;
            const merged = [...base, ...incoming];
            return merged.length > 2500 ? merged.slice(-1800) : merged;
          });
        })
      );
      unsubs.push(
        await listenEvent<DownloadProgress>("download-progress", (p) => {
          setDownloads((prev) => {
            const existing = prev[p.id];
            const merged: DownloadProgress = existing
              ? {
                  ...existing,
                  ...p,
                  repo: p.repo || existing.repo,
                  repo_source: p.repo_source || existing.repo_source,
                  remote_filename: p.remote_filename || existing.remote_filename,
                  total: p.total && p.total > 0 ? p.total : existing.total,
                  source: p.source || existing.source,
                }
              : p;
            return { ...prev, [p.id]: merged };
          });
        })
      );
      unsubs.push(
        await listenEvent<{ id?: string | null; filename?: string }>("download-removed", (p) => {
          const targetLeaf = (p.filename || "").split(/[\\/]/).pop()?.replace(/\.part$/i, "").toLowerCase() || "";
          setDownloads((prev) => {
            let changed = false;
            const next: Record<string, DownloadProgress> = {};
            for (const [k, v] of Object.entries(prev)) {
              const vLeaf = (v.filename || "").split(/[\\/]/).pop()?.replace(/\.part$/i, "").toLowerCase() || "";
              const hitId = Boolean(p.id && k === p.id);
              const hitFile = Boolean(targetLeaf && vLeaf === targetLeaf);
              if (hitId || hitFile) {
                changed = true;
                continue;
              }
              next[k] = v;
            }
            return changed ? next : prev;
          });
        })
      );
      unsubs.push(
        await listenEvent<{ filename: string; added_to_cfg: boolean }>("download-installed", (p) => {
          toast(
            p.added_to_cfg
              ? `已下载并自动写入配置：${p.filename}`
              : `下载完成：${p.filename}`
          );
        })
      );
      unsubs.push(
        await listenEvent<EngineDownloadProgress>("engine-download-progress", (p) => {
          setEngineDownload(p);
        })
      );
      unsubs.push(
        await listenEvent<EngineRepairProgress>("engine-repair-progress", (p) => {
          setEngineRepair(p);
        })
      );
      unsubs.push(
        await listenEvent<LauncherDownloadProgress>("update-progress", (p) => {
          setLauncherDownload(p);
        })
      );
      unsubs.push(
        await listenEvent<{ engine_alive?: boolean }>("window-close-requested", (p) => {
          setCloseModalEngineAlive(Boolean(p?.engine_alive));
          setCloseModalOpen(true);
        })
      );
    })();

    return () => {
      alive = false;
      unsubs.forEach((u) => u());
    };
  }, [toast]);

  const navigate = useCallback((target: NavKey | TabKey, sub?: TabKey) => {
    if (target in NAV_TABS) {
      const nk = target as NavKey;
      const subs = NAV_TABS[nk];
      const nextSub = sub && subs.includes(sub) ? sub : subs[0];
      setNavKey(nk);
      setTab(nextSub);
    } else {
      const tk = target as TabKey;
      const nk = TAB_OWNER[tk] || "ov";
      setNavKey(nk);
      setTab(tk);
    }
  }, []);

  const patchSettings = useCallback(async (patch: Partial<Settings>) => {
    const res = await invokeCmd<{ settings: Settings; local_mode: boolean }>("update_settings", {
      patch,
    });
    if (res?.settings) {
      setSettings(res.settings);
      setLocalMode(res.local_mode);
    } else {
      setSettings((prev) => ({ ...prev, ...patch }));
    }
  }, []);

  const startEngine = useCallback(async () => {
    try {
      const st = await invokeCmd<EngineProcessState>("engine_start");
      if (st) setEngineProc(st);
      toast(settings.lang === "zh" ? "正在启动 Basalt 引擎…" : "Starting Basalt engine…");
    } catch (e) {
      toast(String(e));
    }
  }, [settings.lang, toast]);

  const stopEngine = useCallback(async () => {
    try {
      const st = await invokeCmd<EngineProcessState>("engine_stop");
      if (st) setEngineProc(st);
      toast(settings.lang === "zh" ? "引擎已停止" : "Engine stopped");
    } catch (e) {
      toast(String(e));
    }
  }, [settings.lang, toast]);

  const clearLogs = useCallback(() => setLogs([]), []);
  const clearEngineRepair = useCallback(() => setEngineRepair(null), []);
  const clearLauncherDownload = useCallback(() => setLauncherDownload(null), []);
  const removeDownloadEntry = useCallback((id: string, filename?: string) => {
    const targetLeaf = (filename || "").split(/[\\/]/).pop()?.replace(/\.part$/i, "").toLowerCase() || "";
    setDownloads((prev) => {
      let changed = false;
      const next: Record<string, DownloadProgress> = {};
      for (const [k, v] of Object.entries(prev)) {
        const vLeaf = (v.filename || "").split(/[\\/]/).pop()?.replace(/\.part$/i, "").toLowerCase() || "";
        if ((id && k === id) || (targetLeaf && vLeaf === targetLeaf)) {
          changed = true;
          continue;
        }
        next[k] = v;
      }
      return changed ? next : prev;
    });
  }, []);

  const value: AppStoreValue = {
    ready,
    version,
    dataDir,
    localMode,
    lanIp,
    settings,
    connected,
    engineProc,
    snapshot,
    lastSnapshot,
    status,
    health,
    props,
    monitor,
    savings,
    hw,
    logs,
    downloads,
    launcherUpdate,
    launcherDownload,
    engineUpdate,
    engineDownload,
    engineRepair,
    navKey,
    tab,
    connectModalOpen,
    updateModalOpen,
    closeModalOpen,
    closeModalEngineAlive,
    toasts,
    t,
    navigate,
    patchSettings,
    toast,
    clearLogs,
    clearEngineRepair,
    clearLauncherDownload,
    removeDownloadEntry,
    setConnectModalOpen,
    setUpdateModalOpen,
    setCloseModalOpen,
    startEngine,
    stopEngine,
    checkLauncherUpdate,
    checkEngineUpdate,
  };

  return <AppStore.Provider value={value}>{children}</AppStore.Provider>;
};

export function useApp(): AppStoreValue {
  const ctx = useContext(AppStore);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}
