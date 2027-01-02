import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { fmtNum, modelDisplay } from "./format";
import { createTranslator } from "./i18n";
import { invokeCmd, isTauriEnv, listenEvent } from "./tauri";
import type {
  BootstrapPayload,
  ChatMsg,
  ConfirmOptions,
  DownloadProgress,
  EngineCacheState,
  EngineDownloadProgress,
  EngineProcessState,
  EngineRepairProgress,
  EngineSnapshot,
  EngineVersionInfo,
  EnvCheckItem,
  HardwarePayload,
  HubCacheState,
  LauncherDownloadProgress,
  LocalModelFile,
  LogEntry,
  MonitorRequest,
  NavKey,
  PortPidInfo,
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

const SALTY_SYSTEM =
  "You are Salty, the assistant built into Basalt Launcher. Basalt is a high-performance MoE LLM inference engine. Be concise, precise, and helpful when explaining configuration, performance, and troubleshooting.";

interface ToastItem {
  id: number;
  text: string;
}

export interface EngineRefreshResult {
  ver: string;
  vers: EngineVersionInfo[];
  discovered?: { cwd: string; config: string; engine_dir: string; models_dir: string };
}

export interface ChatSendPayload {
  text: string;
  imageUrl: string | null;
  model: string;
  saltyMode: boolean;
  thinking: boolean;
  temperature: number;
  topP: number;
  maxTokens: number;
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
  engineCache: EngineCacheState;
  localModels: LocalModelFile[];
  localModelsLoaded: boolean;
  hubCache: HubCacheState;
  chatMessages: ChatMsg[];
  chatBusyReqId: string | null;
  switchingModelId: string | null;
  confirmDialog: ConfirmOptions | null;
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
  engineUpdateModalOpen: boolean;
  closeModalOpen: boolean;
  closeModalEngineAlive: boolean;
  toasts: ToastItem[];
  t: (key: string) => string;
  navigate: (target: NavKey | TabKey, sub?: TabKey) => void;
  patchSettings: (patch: Partial<Settings>) => Promise<void>;
  toast: (text: string) => void;
  confirm: (opts: ConfirmOptions) => Promise<boolean>;
  resolveConfirm: (accepted: boolean) => void;
  clearLogs: () => void;
  clearEngineRepair: () => void;
  clearLauncherDownload: () => void;
  removeDownloadEntry: (id: string, filename?: string) => void;
  refreshEngineCache: (opts?: { deep?: boolean; silent?: boolean }) => Promise<EngineRefreshResult>;
  setEngineCfgObj: (next: Record<string, unknown> | null, dirty?: boolean) => void;
  refreshLocalModels: (silent?: boolean) => Promise<LocalModelFile[]>;
  patchHubCache: (patch: Partial<HubCacheState>) => void;
  chatSend: (payload: ChatSendPayload) => Promise<void>;
  chatStop: () => Promise<void>;
  chatClear: () => void;
  quickSwitchModel: (modelId: string) => Promise<boolean>;
  quickUnloadModel: (modelId: string) => Promise<boolean>;
  setConnectModalOpen: (v: boolean) => void;
  setUpdateModalOpen: (v: boolean) => void;
  setEngineUpdateModalOpen: (v: boolean) => void;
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
  week_in: 0,
  week_out: 0,
  week_cache: 0,
  week_tokens: 0,
  total_cost: 0,
  total_reqs: 0,
  total_in: 0,
  total_out: 0,
  total_cache: 0,
  total_tokens: 0,
  total_days: 0,
  days: [],
};

const EMPTY_ENGINE_CACHE: EngineCacheState = {
  loaded: false,
  loading: false,
  versions: [],
  activeVer: "",
  portPid: null,
  cfgPath: "",
  cfgObj: null,
  cfgErr: "",
  cfgDirty: false,
  checks: [],
};

const EMPTY_HUB_CACHE: HubCacheState = {
  loaded: false,
  query: "basalt",
  limit: 30,
  repos: [],
  selectedRepo: "",
  files: [],
  probes: [],
  storage: null,
};

function parseSemVer(v?: string | null): [number, number, number] {
  if (!v) return [0, 0, 0];
  const nums = v
    .split(/[^0-9]+/)
    .filter(Boolean)
    .map((x) => parseInt(x, 10) || 0);
  return [nums[0] || 0, nums[1] || 0, nums[2] || 0];
}

function cmpSemVer(a?: string | null, b?: string | null): number {
  const va = parseSemVer(a);
  const vb = parseSemVer(b);
  for (let i = 0; i < 3; i++) {
    if (va[i] !== vb[i]) return va[i] > vb[i] ? 1 : -1;
  }
  return 0;
}

const AppStore = createContext<AppStoreValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [ready, setReady] = useState(false);
  const [version, setVersion] = useState("2.1.4");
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
  const [engineCache, setEngineCache] = useState<EngineCacheState>(EMPTY_ENGINE_CACHE);
  const engineReqSeqRef = useRef(0);
  const [localModels, setLocalModels] = useState<LocalModelFile[]>([]);
  const [localModelsLoaded, setLocalModelsLoaded] = useState(false);
  const [hubCache, setHubCache] = useState<HubCacheState>(EMPTY_HUB_CACHE);
  const [chatMessages, setChatMessages] = useState<ChatMsg[]>([]);
  const [chatBusyReqId, setChatBusyReqId] = useState<string | null>(null);
  const chatMessagesRef = useRef<ChatMsg[]>([]);
  const chatActiveReqRef = useRef<string | null>(null);
  const chatStartAtRef = useRef<number>(0);
  chatMessagesRef.current = chatMessages;
  const [switchingModelId, setSwitchingModelId] = useState<string | null>(null);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmOptions | null>(null);
  const confirmResolverRef = useRef<((ok: boolean) => void) | null>(null);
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
  const [engineUpdateModalOpen, setEngineUpdateModalOpen] = useState(false);
  const autoEnginePopupShownRef = useRef(false);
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

  const setEngineCfgObj = useCallback((next: Record<string, unknown> | null, dirty = true) => {
    setEngineCache((prev) => ({
      ...prev,
      cfgObj: next,
      cfgDirty: dirty,
    }));
  }, []);

  const refreshEngineCache = useCallback(
    async (opts?: { deep?: boolean; silent?: boolean }): Promise<EngineRefreshResult> => {
      const deep = Boolean(opts?.deep);
      const silent = Boolean(opts?.silent);
      const seq = ++engineReqSeqRef.current;
      setEngineCache((prev) => ({ ...prev, loading: true }));
      try {
        const [disc, cfg, env] = await Promise.all([
          invokeCmd<{
            versions: EngineVersionInfo[];
            port_pid: PortPidInfo | null;
            active_version?: string;
            discovered?: { cwd: string; config: string; engine_dir: string; models_dir: string };
          }>("engine_discover", { deep }),
          invokeCmd<{ path: string; config: Record<string, unknown> | null; error: string }>(
            "engine_read_config",
            {}
          ),
          invokeCmd<{ checks: EnvCheckItem[] }>("engine_check_env"),
        ]);
        const vers = disc?.versions || [];
        const detectedVer =
          disc?.active_version || vers.find((v) => v.active)?.version || vers[0]?.version || "";
        if (seq === engineReqSeqRef.current) {
          setEngineCache((prev) => {
            const keepUnsavedCfg = silent && prev.cfgDirty && prev.cfgObj !== null;
            return {
              loaded: true,
              loading: false,
              versions: vers,
              activeVer: detectedVer,
              portPid: disc?.port_pid || null,
              cfgPath: cfg?.path || "",
              cfgObj: keepUnsavedCfg ? prev.cfgObj : cfg?.config || null,
              cfgErr: cfg?.error || "",
              cfgDirty: keepUnsavedCfg ? prev.cfgDirty : false,
              checks: env?.checks || [],
            };
          });
        }
        return { ver: detectedVer, vers, discovered: disc?.discovered };
      } catch (e) {
        if (seq === engineReqSeqRef.current) {
          setEngineCache((prev) => ({ ...prev, loading: false }));
        }
        if (!silent) toast(String(e));
        return { ver: "", vers: [] };
      }
    },
    [toast]
  );

  const refreshLocalModels = useCallback(async (silent = false): Promise<LocalModelFile[]> => {
    try {
      const list = await invokeCmd<LocalModelFile[]>("list_local_models");
      const arr = Array.isArray(list) ? list : [];
      setLocalModels(arr);
      setLocalModelsLoaded(true);
      return arr;
    } catch (e) {
      setLocalModelsLoaded(true);
      if (!silent) toast(String(e));
      return [];
    }
  }, [toast]);

  const patchHubCache = useCallback((patch: Partial<HubCacheState>) => {
    setHubCache((prev) => ({ ...prev, ...patch }));
  }, []);

  const confirm = useCallback((opts: ConfirmOptions): Promise<boolean> => {
    return new Promise((resolve) => {
      if (confirmResolverRef.current) {
        confirmResolverRef.current(false);
      }
      confirmResolverRef.current = resolve;
      setConfirmDialog(opts);
    });
  }, []);

  const resolveConfirm = useCallback((accepted: boolean) => {
    const fn = confirmResolverRef.current;
    confirmResolverRef.current = null;
    setConfirmDialog(null);
    if (fn) fn(accepted);
  }, []);

  useEffect(() => {
    let alive = true;
    const unsubs: Array<() => void> = [];

    (async () => {
      try {
        const boot = await invokeCmd<BootstrapPayload>("get_bootstrap");
        if (!alive) return;
        setVersion(boot.version || "2.1.4");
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

        // Silently warm up EnginePage & ModelsPage caches shortly after boot so tab switching is instant
        if (boot.local_mode) {
          window.setTimeout(() => {
            if (!alive) return;
            refreshEngineCache({ deep: false, silent: true }).catch(() => {});
            refreshLocalModels(true).catch(() => {});
          }, 500);
        }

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
          refreshEngineCache({ deep: false, silent: true }).catch(() => {});
          refreshLocalModels(true).catch(() => {});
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
      unsubs.push(
        await listenEvent<{ id: string; data?: any; error?: string; done?: boolean; aborted?: boolean }>(
          "chat-chunk",
          (ev) => {
            if (ev.id !== chatActiveReqRef.current) return;
            if (ev.error) {
              setChatMessages((prev) =>
                prev.map((m) => (m.id === ev.id ? { ...m, content: m.content + `\n[Error] ${ev.error}` } : m))
              );
            }
            if (ev.data) {
              const choice = ev.data.choices?.[0];
              const delta = choice?.delta || {};
              const textPiece = typeof delta.content === "string" ? delta.content : "";
              const reasonPiece =
                typeof delta.reasoning_content === "string"
                  ? delta.reasoning_content
                  : typeof delta.reasoning === "string"
                  ? delta.reasoning
                  : "";
              const timings = ev.data.timings;
              const usage = ev.data.usage;
              if (textPiece || reasonPiece || timings || usage) {
                setChatMessages((prev) =>
                  prev.map((m) => {
                    if (m.id !== ev.id) return m;
                    let meta = m.meta;
                    if (timings?.predicted_per_second) {
                      meta = `${fmtNum(timings.predicted_per_second, 1)} tok/s · ${
                        timings.predicted_n || usage?.completion_tokens || 0
                      } tok`;
                    } else if (usage?.completion_tokens) {
                      const dt = Math.max(0.05, (Date.now() - chatStartAtRef.current) / 1000);
                      meta = `${fmtNum(usage.completion_tokens / dt, 1)} tok/s · ${usage.completion_tokens} tok`;
                    }
                    return {
                      ...m,
                      content: m.content + textPiece,
                      reasoning: (m.reasoning || "") + reasonPiece,
                      meta,
                    };
                  })
                );
              }
            }
            if (ev.done) {
              chatActiveReqRef.current = null;
              setChatBusyReqId(null);
            }
          }
        )
      );
    })();

    return () => {
      alive = false;
      unsubs.forEach((u) => u());
    };
  }, [refreshEngineCache, refreshLocalModels, toast]);

  useEffect(() => {
    if (
      !ready ||
      !localMode ||
      !settings.auto_check_update ||
      !engineCache.loaded ||
      autoEnginePopupShownRef.current ||
      updateModalOpen
    ) {
      return;
    }
    if (engineUpdate?.state !== "outdated" || !engineUpdate.release || !engineUpdate.latest) return;
    let skipped = false;
    try {
      skipped = window.localStorage.getItem("basalt_skip_engine_ver") === engineUpdate.latest;
    } catch {
      skipped = false;
    }
    const alreadyInstalledHealthy = engineCache.versions.some(
      (v) => cmpSemVer(v.version, engineUpdate.latest) >= 0 && v.has_venv && v.has_cublas
    );
    if (!skipped && !alreadyInstalledHealthy) {
      autoEnginePopupShownRef.current = true;
      setEngineUpdateModalOpen(true);
    }
  }, [
    ready,
    localMode,
    settings.auto_check_update,
    engineUpdate,
    engineCache.loaded,
    engineCache.versions,
    updateModalOpen,
  ]);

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

  const quickSwitchModel = useCallback(
    async (modelId: string): Promise<boolean> => {
      const clean = modelId.trim();
      if (!clean || switchingModelId) return false;
      setSwitchingModelId(clean);
      try {
        const res = await invokeCmd<{ ok?: boolean; mode?: string; note?: string }>("model_switch", {
          modelId: clean,
        });
        if (res?.mode === "restart") {
          toast(
            settings.lang === "zh"
              ? `热切换受限，已自动设为启动模型并重启引擎加载 ${modelDisplay(clean)}`
              : `Hot-swap unavailable; restarted engine with ${modelDisplay(clean)}`
          );
        } else {
          toast(
            settings.lang === "zh"
              ? `已切换加载模型：${modelDisplay(clean)}`
              : `Loaded ${modelDisplay(clean)}`
          );
        }
        return true;
      } catch (e) {
        toast(String(e));
        return false;
      } finally {
        setSwitchingModelId(null);
      }
    },
    [settings.lang, switchingModelId, toast]
  );

  const quickUnloadModel = useCallback(
    async (modelId: string): Promise<boolean> => {
      const clean = modelId.trim();
      if (!clean || switchingModelId) return false;
      setSwitchingModelId(clean);
      try {
        await invokeCmd("api_post", { path: "/v1/unload", body: { model: clean } });
        toast(settings.lang === "zh" ? `已卸载：${modelDisplay(clean)}` : `Unloaded ${modelDisplay(clean)}`);
        return true;
      } catch (e) {
        toast(String(e));
        return false;
      } finally {
        setSwitchingModelId(null);
      }
    },
    [settings.lang, switchingModelId, toast]
  );

  const chatSend = useCallback(
    async (payload: ChatSendPayload) => {
      const txt = payload.text.trim();
      if ((!txt && !payload.imageUrl) || chatActiveReqRef.current) return;
      if (!connected || !payload.model) {
        toast(settings.lang === "zh" ? "引擎未连接或未加载模型" : "Engine offline or no model loaded");
        return;
      }

      const userMsg: ChatMsg = {
        id: `u-${Date.now()}`,
        role: "user",
        content: txt,
        imageUrl: payload.imageUrl || undefined,
      };
      const reqId = `a-${Date.now()}`;
      const asstMsg: ChatMsg = { id: reqId, role: "assistant", content: "", reasoning: "" };

      const history = [...chatMessagesRef.current, userMsg];
      setChatMessages([...history, asstMsg]);
      setChatBusyReqId(reqId);
      chatActiveReqRef.current = reqId;
      chatStartAtRef.current = Date.now();

      const apiMessages: Array<Record<string, unknown>> = [];
      if (payload.saltyMode) {
        apiMessages.push({ role: "system", content: SALTY_SYSTEM });
      }
      for (const m of history) {
        if (m.imageUrl) {
          apiMessages.push({
            role: m.role,
            content: [
              { type: "text", text: m.content || "Describe this image." },
              { type: "image_url", image_url: { url: m.imageUrl } },
            ],
          });
        } else {
          apiMessages.push({ role: m.role, content: m.content });
        }
      }

      const body: Record<string, unknown> = {
        model: payload.model,
        messages: apiMessages,
        stream: true,
        temperature: Number.isFinite(payload.temperature) ? payload.temperature : 0.7,
        top_p: Number.isFinite(payload.topP) ? payload.topP : 0.95,
        max_tokens: Number.isFinite(payload.maxTokens) ? payload.maxTokens : 2048,
        chat_template_kwargs: { enable_thinking: payload.thinking },
      };

      try {
        await invokeCmd("chat_stream_start", { requestId: reqId, body });
      } catch (e) {
        chatActiveReqRef.current = null;
        setChatBusyReqId(null);
        toast(String(e));
      }
    },
    [connected, settings.lang, toast]
  );

  const chatStop = useCallback(async () => {
    const reqId = chatActiveReqRef.current;
    if (!reqId) return;
    await invokeCmd("chat_stream_abort", { requestId: reqId }).catch(() => {});
    chatActiveReqRef.current = null;
    setChatBusyReqId(null);
  }, []);

  const chatClear = useCallback(() => {
    if (chatActiveReqRef.current) {
      invokeCmd("chat_stream_abort", { requestId: chatActiveReqRef.current }).catch(() => {});
      chatActiveReqRef.current = null;
      setChatBusyReqId(null);
    }
    setChatMessages([]);
  }, []);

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
    engineCache,
    localModels,
    localModelsLoaded,
    hubCache,
    chatMessages,
    chatBusyReqId,
    switchingModelId,
    confirmDialog,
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
    engineUpdateModalOpen,
    closeModalOpen,
    closeModalEngineAlive,
    toasts,
    t,
    navigate,
    patchSettings,
    toast,
    confirm,
    resolveConfirm,
    clearLogs,
    clearEngineRepair,
    clearLauncherDownload,
    removeDownloadEntry,
    refreshEngineCache,
    setEngineCfgObj,
    refreshLocalModels,
    patchHubCache,
    chatSend,
    chatStop,
    chatClear,
    quickSwitchModel,
    quickUnloadModel,
    setConnectModalOpen,
    setUpdateModalOpen,
    setEngineUpdateModalOpen,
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
