import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar, Segmented } from "../components/Ui";
import { fitVerdict, fmtBytes, fmtDur, fmtGiB, fmtSpeed } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, listenEvent, openExternalUrl } from "../lib/tauri";
import type { HubStorageInfo, PartialDownload, Settings } from "../lib/types";

interface HubRepo {
  id: string;
  name: string;
  author: string;
  downloads: number;
  likes: number;
  source: string;
  sources?: string[];
  tags: string[];
  is_official?: boolean;
  url?: string;
}

interface HubFile {
  name: string;
  size: number;
  url: string;
  source_key: string;
  source_label: string;
}

interface SourceProbe {
  key: string;
  label: string;
  label_en: string;
  ok: boolean;
  ms: number;
  error: string;
}

type FilterKey = "all" | "official" | "qwen" | "deepseek" | "mistral" | "glm_kimi";
type SortKey = "downloads" | "likes" | "name";
type HubRouteKey = "auto" | "hf-mirror" | "hf" | "msapi";

const ROUTE_OPTIONS: Array<{
  key: HubRouteKey;
  zh: string;
  en: string;
  shortZh: string;
  shortEn: string;
  descZh: string;
  descEn: string;
}> = [
  {
    key: "auto",
    zh: "智能自动（推荐）",
    en: "Smart Auto (Recommended)",
    shortZh: "智能自动",
    shortEn: "Auto",
    descZh: "按仓库所属平台自动走最快源，断流自动切换备用源",
    descEn: "Routes automatically by repo host with seamless fallback",
  },
  {
    key: "hf-mirror",
    zh: "HF 国内镜像",
    en: "HF Mirror (China)",
    shortZh: "HF 国内镜像",
    shortEn: "HF Mirror",
    descZh: "免代理直连下载 Hugging Face 模型，国内常用",
    descEn: "Direct mirror for Hugging Face without proxy",
  },
  {
    key: "hf",
    zh: "HF 官方（代理优先）",
    en: "Hugging Face Official",
    shortZh: "HF 官方",
    shortEn: "HF Official",
    descZh: "已开系统代理时优先走代理直拉官方源，速度更稳",
    descEn: "Uses system proxy first for direct Hugging Face downloads",
  },
  {
    key: "msapi",
    zh: "魔搭 ModelScope",
    en: "ModelScope Direct",
    shortZh: "魔搭直连",
    shortEn: "ModelScope",
    descZh: "国内直连高速下载，适合魔搭原生及同步仓库",
    descEn: "Direct China CDN for ModelScope & synced repositories",
  },
];

const QUICK_FILTERS: Array<{ key: FilterKey; zh: string; en: string; searchHint?: string }> = [
  { key: "all", zh: "全部", en: "All" },
  { key: "official", zh: "官方推荐", en: "Official" },
  { key: "qwen", zh: "Qwen", en: "Qwen", searchHint: "basalt qwen" },
  { key: "deepseek", zh: "DeepSeek", en: "DeepSeek", searchHint: "basalt deepseek" },
  { key: "mistral", zh: "Mistral", en: "Mistral", searchHint: "basalt mistral" },
  { key: "glm_kimi", zh: "GLM / Kimi", en: "GLM / Kimi", searchHint: "basalt glm" },
];

function normalizeRouteKey(raw?: string): HubRouteKey {
  if (raw === "ms") return "msapi";
  if (raw === "hf-mirror" || raw === "hf" || raw === "msapi" || raw === "auto") return raw;
  return "auto";
}

function extractQuantTag(filename: string): string | null {
  const upper = filename.toUpperCase();
  const patterns: Array<[RegExp, string]> = [
    [/\bNVFP4\b|NVFP4/, "NVFP4"],
    [/STQ[0-9A-Z_]*/, "STQ"],
    [/\bFP8\b|FP8/, "FP8"],
    [/\bBF16\b|BF16/, "BF16"],
    [/\bFP16\b|FP16/, "FP16"],
    [/\bINT8\b|INT8/, "INT8"],
    [/\bINT4\b|INT4/, "INT4"],
    [/Q8_0/, "Q8_0"],
    [/Q6_K/, "Q6_K"],
    [/Q5_K_M/, "Q5_K_M"],
    [/Q4_K_M/, "Q4_K_M"],
    [/Q4_0/, "Q4_0"],
    [/IQ4_XS/, "IQ4_XS"],
    [/\bQ8\b/, "Q8"],
    [/\bQ6\b/, "Q6"],
    [/\bQ4\b/, "Q4"],
  ];
  for (const [re, fallback] of patterns) {
    const m = upper.match(re);
    if (m) return m[0] || fallback;
  }
  return null;
}

function repoMatchesFilter(r: HubRepo, filter: FilterKey): boolean {
  if (filter === "all") return true;
  if (filter === "official") {
    return Boolean(r.is_official) || ["jesdga", "jesdga95"].includes((r.author || "").toLowerCase());
  }
  const hay = `${r.id} ${(r.tags || []).join(" ")}`.toLowerCase();
  if (filter === "qwen") return hay.includes("qwen");
  if (filter === "deepseek") return hay.includes("deepseek");
  if (filter === "mistral") return hay.includes("mistral") || hay.includes("mixtral");
  if (filter === "glm_kimi") return hay.includes("glm") || hay.includes("kimi") || hay.includes("moonshot");
  return true;
}

function computeTierSplit(sizeGib: number, vramGib: number, ramGib: number) {
  if (!sizeGib || sizeGib <= 0) return { vramPct: 0, ramPct: 0, ssdPct: 0, vramEst: 0, ramEst: 0, ssdEst: 0 };
  const availVram = Math.max(0, vramGib - 2.5);
  const availRam = Math.max(0, ramGib - 6.0);
  const vramEst = Math.min(sizeGib, availVram);
  const remAfterVram = Math.max(0, sizeGib - vramEst);
  const ramEst = Math.min(remAfterVram, availRam * 0.85);
  const ssdEst = Math.max(0, remAfterVram - ramEst);
  return {
    vramPct: (vramEst / sizeGib) * 100,
    ramPct: (ramEst / sizeGib) * 100,
    ssdPct: (ssdEst / sizeGib) * 100,
    vramEst,
    ramEst,
    ssdEst,
  };
}

function shortGpuLabel(raw: string): string {
  return raw
    .replace(/^NVIDIA\s+GeForce\s+/i, "")
    .replace(/^NVIDIA\s+/i, "")
    .replace(/^AMD\s+Radeon\s+/i, "")
    .trim();
}

export const LibraryPage: React.FC = () => {
  const {
    hw,
    downloads,
    settings,
    hubCache,
    patchHubCache,
    patchSettings,
    navigate,
    toast,
    removeDownloadEntry,
    t,
  } = useApp();
  const zh = settings.lang === "zh";

  const [query, setQuery] = useState(hubCache.query || "basalt");
  const [limit, setLimit] = useState(hubCache.limit || 30);
  const [repos, setRepos] = useState<HubRepo[]>(() =>
    hubCache.repos.map((r) => ({ ...r, tags: r.tags || [] }))
  );
  const [loading, setLoading] = useState(false);
  const [activeFilter, setActiveFilter] = useState<FilterKey>("all");
  const [sortBy, setSortBy] = useState<SortKey>("downloads");

  const [selectedRepo, setSelectedRepo] = useState<string>(hubCache.selectedRepo || "");
  const [files, setFiles] = useState<HubFile[]>(() =>
    hubCache.files.map((f) => ({
      name: f.name,
      size: f.size,
      url: f.url || "",
      source_key: f.source_key || "",
      source_label: f.source_label || "",
    }))
  );
  const [filesLoading, setFilesLoading] = useState(false);

  const [probes, setProbes] = useState<SourceProbe[]>(() =>
    hubCache.probes.map((p) => ({ ...p, ms: p.ms ?? 0 }))
  );
  const [probing, setProbing] = useState(false);
  const [routeMenuOpen, setRouteMenuOpen] = useState(false);
  const [queueOpen, setQueueOpen] = useState(true);

  const [storage, setStorage] = useState<HubStorageInfo | null>(hubCache.storage);
  const [pausingIds, setPausingIds] = useState<Record<string, boolean>>({});
  const [deletingNames, setDeletingNames] = useState<Record<string, boolean>>({});

  const preferredRoute: HubRouteKey = normalizeRouteKey(settings.hub_source);
  const selectReqId = useRef(0);
  const routeAnchorRef = useRef<HTMLDivElement | null>(null);

  const gpuRaw = hw?.data?.gpus?.[0]?.name || "";
  const gpuShort = gpuRaw ? shortGpuLabel(gpuRaw) : "";
  const vramGib = (hw?.data?.gpus?.[0]?.mem_total || 0) / 1_073_741_824;
  const ramGib = (hw?.data?.ram_total || 0) / 1_073_741_824;

  // Close route popover on outside click or Escape
  useEffect(() => {
    if (!routeMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (routeAnchorRef.current && !routeAnchorRef.current.contains(e.target as Node)) {
        setRouteMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setRouteMenuOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [routeMenuOpen]);

  const refreshStorage = useCallback(async () => {
    try {
      const info = await invokeCmd<HubStorageInfo>("hub_storage_info");
      if (info && typeof info.models_dir === "string") {
        setStorage(info);
        patchHubCache({ storage: info });
      }
    } catch {
      // ignore
    }
  }, [patchHubCache]);

  const selectRepo = useCallback(
    async (repo: HubRepo | string, sourceOverride?: string) => {
      const repoId = typeof repo === "string" ? repo : repo.id;
      const repoSource = sourceOverride ?? (typeof repo === "string" ? "" : repo.source);
      const reqId = ++selectReqId.current;
      setSelectedRepo(repoId);
      patchHubCache({ selectedRepo: repoId });
      setFilesLoading(true);
      try {
        const res = await invokeCmd<HubFile[]>("list_hub_repo_files", {
          repo: repoId,
          repoSource: repoSource || undefined,
        });
        if (reqId === selectReqId.current) {
          const list = Array.isArray(res) ? res : [];
          setFiles(list);
          patchHubCache({ selectedRepo: repoId, files: list });
        }
      } catch (e) {
        if (reqId === selectReqId.current) {
          toast(String(e));
          setFiles([]);
          patchHubCache({ selectedRepo: repoId, files: [] });
        }
      } finally {
        if (reqId === selectReqId.current) {
          setFilesLoading(false);
        }
      }
    },
    [patchHubCache, toast]
  );

  const doSearch = useCallback(
    async (q = query, lim = limit, resetFilter = false) => {
      setLoading(true);
      if (resetFilter) setActiveFilter("all");
      try {
        const res = await invokeCmd<HubRepo[]>("search_hub_models", { query: q, limit: lim });
        const list = Array.isArray(res) ? res : [];
        setRepos(list);
        patchHubCache({ loaded: true, query: q, limit: lim, repos: list });
        if (list.length > 0) {
          const keepExisting = list.find((r) => r.id === selectedRepo);
          const pick = keepExisting || list[0];
          if (!keepExisting) {
            selectRepo(pick);
          }
        } else {
          setSelectedRepo("");
          setFiles([]);
          patchHubCache({ selectedRepo: "", files: [] });
        }
      } catch (e) {
        toast(String(e));
      } finally {
        setLoading(false);
      }
    },
    [limit, patchHubCache, query, selectRepo, selectedRepo, toast]
  );

  useEffect(() => {
    refreshStorage();
    if (!hubCache.loaded || hubCache.repos.length === 0) {
      doSearch(hubCache.query || "basalt", hubCache.limit || 30, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let unsub: (() => void) | null = null;
    listenEvent("download-installed", () => {
      refreshStorage();
    })
      .then((fn) => {
        unsub = fn;
      })
      .catch(() => {});
    return () => {
      if (unsub) unsub();
    };
  }, [refreshStorage]);

  const setRoutePref = (src: HubRouteKey) => {
    patchSettings({ hub_source: src as Settings["hub_source"] }).catch(() => {});
  };

  const probeMap = useMemo(() => {
    const map = new Map<string, SourceProbe>();
    for (const p of probes) map.set(p.key, p);
    return map;
  }, [probes]);

  const fastestProbe = useMemo(
    () => probes.filter((p) => p.ok).sort((a, b) => a.ms - b.ms)[0] || null,
    [probes]
  );

  // If Smart Auto is active and probe proved HF official is reachable & faster than HF mirror, adapt automatically for HF repos
  const resolveEffectiveRoute = useCallback(
    (repoSource: string, overrideRoute?: HubRouteKey): HubRouteKey => {
      const target = overrideRoute ?? preferredRoute;
      if (target !== "auto") return target;
      if (repoSource.startsWith("hf")) {
        const pHf = probeMap.get("hf");
        const pMirror = probeMap.get("hf-mirror");
        if (pHf?.ok && (!pMirror?.ok || pHf.ms + 15 < pMirror.ms)) {
          return "hf";
        }
      }
      return "auto";
    },
    [preferredRoute, probeMap]
  );

  const runProbe = async () => {
    setProbing(true);
    try {
      const res = await invokeCmd<SourceProbe[]>("probe_download_sources", {
        repo: "",
        filename: "",
      });
      if (Array.isArray(res)) {
        setProbes(res);
        const best = res.filter((p) => p.ok).sort((a, b) => a.ms - b.ms)[0];
        if (best) {
          toast(
            zh
              ? `测速完成 · 最快节点：${best.label} (${best.ms}ms)`
              : `Probe complete · Fastest: ${best.label_en} (${best.ms}ms)`
          );
        } else {
          toast(zh ? "测速完成 · 暂未探测到可用节点，请检查网络或代理" : "No mirror reachable right now");
        }
      }
    } catch (e) {
      toast(String(e));
    } finally {
      setProbing(false);
    }
  };

  const displayedRepos = useMemo(() => {
    const filtered = repos.filter((r) => repoMatchesFilter(r, activeFilter));
    const sorted = [...filtered];
    if (sortBy === "downloads") {
      sorted.sort((a, b) => b.downloads - a.downloads);
    } else if (sortBy === "likes") {
      sorted.sort((a, b) => b.likes - a.likes || b.downloads - a.downloads);
    } else {
      sorted.sort((a, b) => a.name.localeCompare(b.name));
    }
    return sorted;
  }, [activeFilter, repos, sortBy]);

  const selectedRepoObj = useMemo(
    () => repos.find((r) => r.id === selectedRepo) || null,
    [repos, selectedRepo]
  );

  useEffect(() => {
    if (displayedRepos.length > 0 && !displayedRepos.some((r) => r.id === selectedRepo)) {
      selectRepo(displayedRepos[0]);
    }
  }, [displayedRepos, selectRepo, selectedRepo]);

  const localSet = useMemo(() => {
    const set = new Set<string>();
    for (const f of storage?.local_files || []) {
      set.add(f.toLowerCase());
    }
    return set;
  }, [storage]);

  const partialMap = useMemo(() => {
    const map = new Map<string, PartialDownload>();
    for (const p of storage?.partials || []) {
      map.set(p.filename.toLowerCase(), p);
    }
    return map;
  }, [storage]);

  useEffect(() => {
    setPausingIds((prev) => {
      const keys = Object.keys(prev);
      if (keys.length === 0) return prev;
      let changed = false;
      const next: Record<string, boolean> = {};
      for (const k of keys) {
        if (downloads[k]?.state === "downloading") {
          next[k] = true;
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [downloads]);

  const startDl = async (repoId: string, repoSource: string, f: HubFile) => {
    const id = `${repoId}/${f.name}`;
    const effRoute = resolveEffectiveRoute(repoSource || f.source_key || "");
    setQueueOpen(true);
    setPausingIds((prev) => {
      if (!prev[id]) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
    try {
      await invokeCmd("start_model_download", {
        id,
        repo: repoId,
        filename: f.name,
        preferredSource: effRoute,
        repoSource: repoSource || f.source_key || "",
        sizeHint: f.size,
      });
      toast(zh ? `开始下载 ${f.name}` : `Downloading ${f.name}`);
    } catch (e) {
      toast(String(e));
    }
  };

  const handleResumeOrSwitch = async (
    item: {
      id: string;
      repo: string;
      filename: string;
      remote_filename?: string;
      repo_source?: string;
      total?: number;
    },
    overrideRoute?: HubRouteKey
  ) => {
    const effRoute = resolveEffectiveRoute(item.repo_source || "", overrideRoute);
    setQueueOpen(true);
    setPausingIds((prev) => {
      if (!prev[item.id]) return prev;
      const next = { ...prev };
      delete next[item.id];
      return next;
    });
    try {
      await invokeCmd("start_model_download", {
        id: item.id,
        repo: item.repo,
        filename: item.remote_filename || item.filename,
        preferredSource: effRoute,
        repoSource: item.repo_source || "",
        sizeHint: item.total || 0,
      });
      if (overrideRoute) {
        const meta = ROUTE_OPTIONS.find((o) => o.key === overrideRoute);
        const label = meta ? (zh ? meta.shortZh : meta.shortEn) : overrideRoute;
        toast(
          zh
            ? `已切换至「${label}」，保留断点继续下载 ${item.filename}`
            : `Switched to ${label}, resuming ${item.filename}`
        );
      } else {
        toast(zh ? `继续下载 ${item.filename}` : `Resuming ${item.filename}`);
      }
    } catch (e) {
      toast(String(e));
    }
  };

  const handlePause = async (id: string, filename: string) => {
    setPausingIds((prev) => ({ ...prev, [id]: true }));
    try {
      await invokeCmd("cancel_model_download", { id, filename });
      window.setTimeout(() => {
        refreshStorage();
      }, 260);
    } catch (e) {
      setPausingIds((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
      toast(String(e));
    }
  };

  const handleDeleteDownload = async (id: string | undefined, filename: string, wasActive = false) => {
    const key = filename.toLowerCase();
    setDeletingNames((prev) => ({ ...prev, [key]: true }));
    try {
      await invokeCmd("delete_model_download", { id: id || null, filename });
      removeDownloadEntry(id || "", filename);
      toast(
        wasActive
          ? zh
            ? `已取消下载并删除缓存：${filename}`
            : `Cancelled and deleted: ${filename}`
          : zh
          ? `已删除未完成文件：${filename}.part`
          : `Deleted partial file: ${filename}.part`
      );
      await refreshStorage();
    } catch (e) {
      toast(String(e));
    } finally {
      setDeletingNames((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  };

  const handleFilterClick = (key: FilterKey) => {
    setActiveFilter(key);
    const meta = QUICK_FILTERS.find((f) => f.key === key);
    if (key !== "all" && key !== "official" && meta?.searchHint) {
      const hasLocalMatch = repos.some((r) => repoMatchesFilter(r, key));
      if (!hasLocalMatch) {
        setQuery(meta.searchHint);
        doSearch(meta.searchHint, limit, false);
      }
    }
  };

  const dlList = Object.values(downloads);
  const activeDlFilenames = useMemo(
    () => new Set(dlList.map((d) => d.filename.toLowerCase())),
    [dlList]
  );
  const orphanPartials = useMemo(
    () => (storage?.partials || []).filter((p) => !activeDlFilenames.has(p.filename.toLowerCase())),
    [activeDlFilenames, storage]
  );

  const totalQueueCount = dlList.length + orphanPartials.length;
  const activeRunningCount = dlList.filter((d) => d.state === "downloading").length;

  const diskFreeGib = (storage?.disk_free || 0) / 1_073_741_824;
  const diskLow = Boolean(storage && storage.disk_free > 0 && diskFreeGib < 40);
  const activeRouteMeta = ROUTE_OPTIONS.find((o) => o.key === preferredRoute) || ROUTE_OPTIONS[0];
  const modelsDirDisplay =
    storage?.models_dir || settings.models_dir || (zh ? "默认数据目录/models" : "Default data/models");

  return (
    <div className="page-container">
      {/* Zone 1: Single-Row Compact Utility Header */}
      <div className="hub-topbar">
        <div className="hub-topbar-left">
          <h1 className="page-title">{t("lib.title")}</h1>
          <div className="hub-storage-pill" title={modelsDirDisplay}>
            <Icon name="folder" size={13} />
            <span
              className="hub-storage-path"
              onClick={() => {
                if (storage?.models_dir) {
                  invokeCmd("reveal_file", { path: storage.models_dir }).catch(() => {});
                }
              }}
            >
              {modelsDirDisplay}
            </span>
            {storage && storage.disk_free > 0 && (
              <span className={`hub-storage-free ${diskLow ? "low" : ""}`}>
                · {zh ? `余 ${fmtGiB(storage.disk_free)}` : `${fmtGiB(storage.disk_free)} free`}
              </span>
            )}
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              style={{ padding: "1px 4px", minHeight: 20 }}
              title={zh ? "刷新本地模型目录与空间" : "Refresh local directory & disk space"}
              onClick={() => refreshStorage()}
            >
              <Icon name="refresh" size={12} />
            </button>
          </div>
        </div>

        <div className="hub-topbar-right">
          {/* Unified Download Route + Latency Probe Popover */}
          <div className="hub-route-anchor" ref={routeAnchorRef}>
            <button
              type="button"
              id="btn-hub-route"
              className={`hub-route-trigger ${routeMenuOpen ? "open" : ""}`}
              onClick={() => setRouteMenuOpen((v) => !v)}
            >
              <span className="hub-route-dot" />
              <span>
                {zh ? `线路：${activeRouteMeta.shortZh}` : `Route: ${activeRouteMeta.shortEn}`}
              </span>
              <span style={{ fontSize: 10, opacity: 0.65 }}>{routeMenuOpen ? "▴" : "▾"}</span>
            </button>

            {routeMenuOpen && (
              <div className="hub-route-popover" role="dialog" aria-label={zh ? "下载线路设置" : "Download Route"}>
                <div className="hub-route-pop-hdr">
                  <div className="hub-route-pop-title">{zh ? "下载线路" : "Download Route"}</div>
                  <div className="hub-route-pop-sub">
                    {zh
                      ? "决定新下载与续传优先使用的镜像；正在下载的任务也可在下方队列单独换源。"
                      : "Applies to new & resumed downloads. Active tasks can also switch routes inline."}
                  </div>
                </div>

                <div className="hub-route-list">
                  {ROUTE_OPTIONS.map((opt) => {
                    const isSelected = preferredRoute === opt.key;
                    const pr = opt.key !== "auto" ? probeMap.get(opt.key) : null;
                    const isFastest = Boolean(fastestProbe && opt.key === fastestProbe.key);
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        className={`hub-route-opt ${isSelected ? "active" : ""}`}
                        onClick={() => {
                          setRoutePref(opt.key);
                          toast(
                            zh
                              ? `默认下载线路已设为：${opt.shortZh}`
                              : `Default route set to ${opt.shortEn}`
                          );
                        }}
                      >
                        <div className="hub-route-opt-main">
                          <div className="hub-route-opt-name">
                            <span>{isSelected ? "●" : "○"}</span>
                            <span>{zh ? opt.zh : opt.en}</span>
                            {isFastest && (
                              <Chip tone="green">{zh ? "最快" : "Fastest"}</Chip>
                            )}
                          </div>
                          <div className="hub-route-opt-desc">{zh ? opt.descZh : opt.descEn}</div>
                        </div>
                        {pr && (
                          <span className={`hub-route-ping ${pr.ok ? "ok" : "fail"}`}>
                            {pr.ok ? `${pr.ms}ms` : pr.error || "不可达"}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>

                <div className="hub-route-pop-foot">
                  <span style={{ fontSize: 11, color: "var(--text-tertiary)" }}>
                    {fastestProbe
                      ? zh
                        ? `推荐最快：${fastestProbe.label} (${fastestProbe.ms}ms)`
                        : `Fastest: ${fastestProbe.label_en} (${fastestProbe.ms}ms)`
                      : zh
                      ? "下载慢时可先测延迟再切换"
                      : "Test mirror latency anytime"}
                  </span>
                  <button
                    type="button"
                    id="btn-hub-probe"
                    className="btn btn-sm btn-secondary"
                    disabled={probing}
                    onClick={runProbe}
                  >
                    <Icon name="svc" size={13} />
                    {probing ? (zh ? "测速中…" : "Probing…") : zh ? "测试各源延迟" : "Test Mirrors"}
                  </button>
                </div>
              </div>
            )}
          </div>

          {totalQueueCount > 0 && (
            <button
              type="button"
              id="btn-hub-queue-toggle"
              className={`hub-queue-toggle ${queueOpen ? "active" : ""}`}
              onClick={() => setQueueOpen((v) => !v)}
            >
              {activeRunningCount > 0 && <span className="hub-queue-pulse" />}
              <span>
                {zh ? `下载任务 (${totalQueueCount})` : `Downloads (${totalQueueCount})`}
              </span>
              <span style={{ fontSize: 10, opacity: 0.7 }}>{queueOpen ? "▴" : "▾"}</span>
            </button>
          )}
        </div>
      </div>

      {/* Zone 2A: Compact Search & Filter Bar (Immediately Above the Fold) */}
      <Card>
        <div className="hub-toolbar-card">
          <form
            className="row-gap"
            onSubmit={(e) => {
              e.preventDefault();
              doSearch(query, limit, true);
            }}
          >
            <div className="hub-search-wrap">
              <input
                className="input"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={
                  zh
                    ? "搜索模型（如 Qwen、DeepSeek）或直接粘贴 Hugging Face / 魔搭仓库链接…"
                    : "Search models (e.g. Qwen, DeepSeek) or paste a Hugging Face / ModelScope repo URL…"
                }
              />
              {query && (
                <button
                  type="button"
                  className="hub-search-clear"
                  aria-label={zh ? "清空" : "Clear"}
                  onClick={() => {
                    setQuery("basalt");
                    doSearch("basalt", limit, true);
                  }}
                >
                  ×
                </button>
              )}
            </div>
            <button type="submit" className="btn btn-primary" disabled={loading}>
              {loading ? t("common.loading") : t("common.search")}
            </button>
          </form>

          <div className="hub-filter-row">
            <div className="hub-filter-pills">
              {QUICK_FILTERS.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`hub-pill ${activeFilter === f.key ? "active" : ""}`}
                  onClick={() => handleFilterClick(f.key)}
                >
                  {zh ? f.zh : f.en}
                </button>
              ))}
            </div>

            <Segmented
              small
              value={sortBy}
              onChange={(v) => setSortBy(v as SortKey)}
              options={[
                { key: "downloads", label: zh ? "下载量" : "Downloads" },
                { key: "likes", label: zh ? "热度" : "Likes" },
                { key: "name", label: zh ? "名称" : "Name" },
              ]}
            />
          </div>
        </div>
      </Card>

      {/* Zone 2B: Compact Collapsible Download Queue (with Per-Task Inline Route Switch) */}
      {totalQueueCount > 0 && queueOpen && (
        <Card
          title={zh ? `下载任务 (${totalQueueCount})` : `Downloads (${totalQueueCount})`}
          subtitle={
            zh
              ? "速度慢或中断时可直接在任务右侧换线路，自动保留断点继续下载"
              : "Switch routes inline on any task without losing partial progress"
          }
          right={
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setQueueOpen(false)}
            >
              {zh ? "收起 ▴" : "Collapse ▴"}
            </button>
          }
        >
          <div className="hub-dl-list">
            {dlList.map((dl) => {
              const frac = dl.total && dl.total > 0 ? Math.min(1, (dl.done || 0) / dl.total) : 0;
              const isPausing = Boolean(pausingIds[dl.id]);
              const isDeleting = Boolean(deletingNames[dl.filename.toLowerCase()]);
              const savedPartial = partialMap.get(dl.filename.toLowerCase());
              const resumeRepo = dl.repo || savedPartial?.repo || "";
              const resumeRemote = dl.remote_filename || savedPartial?.remote_filename || dl.filename;
              const resumeRepoSource = dl.repo_source || savedPartial?.repo_source || "";
              const resumeTotal = dl.total || savedPartial?.total || 0;

              return (
                <div key={dl.id} className="hub-dl-row">
                  <div className="row-between">
                    <div className="item-title" style={{ fontSize: 13 }}>
                      <span className="mono">{dl.filename}</span>
                      <Chip
                        tone={
                          dl.state === "done"
                            ? "green"
                            : dl.state === "error"
                            ? "red"
                            : dl.state === "paused"
                            ? "orange"
                            : "blue"
                        }
                      >
                        {dl.state === "downloading"
                          ? isPausing
                            ? zh
                              ? "暂停中…"
                              : "Pausing…"
                            : zh
                            ? "下载中"
                            : "Downloading"
                          : dl.state === "paused"
                          ? zh
                            ? "已暂停"
                            : "Paused"
                          : dl.state === "done"
                          ? zh
                            ? "已完成"
                            : "Done"
                          : zh
                          ? "已中断"
                          : "Interrupted"}
                      </Chip>
                      {dl.source && (
                        <span style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                          {dl.source}
                        </span>
                      )}
                    </div>

                    <div className="row-gap">
                      {dl.state !== "done" && resumeRepo && (
                        <select
                          className="hub-task-route"
                          value=""
                          disabled={isDeleting}
                          title={zh ? "为该任务更换下载线路并保留断点续传" : "Switch mirror and resume"}
                          onChange={(e) => {
                            const next = e.target.value as HubRouteKey;
                            if (!next) return;
                            handleResumeOrSwitch(
                              {
                                id: dl.id,
                                repo: resumeRepo,
                                filename: dl.filename,
                                remote_filename: resumeRemote,
                                repo_source: resumeRepoSource,
                                total: resumeTotal,
                              },
                              next
                            );
                          }}
                        >
                          <option value="">{zh ? "换线路" : "Switch Route"}</option>
                          <option value="hf-mirror">{zh ? "HF 国内镜像" : "HF Mirror"}</option>
                          <option value="hf">{zh ? "HF 官方(代理)" : "HF Official"}</option>
                          <option value="msapi">{zh ? "魔搭 ModelScope" : "ModelScope"}</option>
                          <option value="auto">{zh ? "智能自动" : "Smart Auto"}</option>
                        </select>
                      )}

                      {dl.state === "downloading" && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            disabled={isPausing || isDeleting}
                            onClick={() => handlePause(dl.id, dl.filename)}
                          >
                            {isPausing ? (zh ? "暂停中…" : "Pausing…") : t("lib.pause")}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            disabled={isDeleting}
                            onClick={() => handleDeleteDownload(dl.id, dl.filename, true)}
                          >
                            {isDeleting ? (zh ? "删除中…" : "Deleting…") : zh ? "取消并删除" : "Cancel"}
                          </button>
                        </>
                      )}

                      {(dl.state === "paused" || dl.state === "error") && resumeRepo && (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          disabled={isDeleting}
                          onClick={() =>
                            handleResumeOrSwitch({
                              id: dl.id,
                              repo: resumeRepo,
                              filename: dl.filename,
                              remote_filename: resumeRemote,
                              repo_source: resumeRepoSource,
                              total: resumeTotal,
                            })
                          }
                        >
                          {dl.state === "error" ? (zh ? "重试" : "Retry") : zh ? "继续下载" : "Resume"}
                        </button>
                      )}

                      {(dl.state === "paused" || dl.state === "error") && (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={isDeleting}
                          onClick={() => handleDeleteDownload(dl.id, dl.filename, false)}
                        >
                          {isDeleting ? (zh ? "删除中…" : "Deleting…") : zh ? "删除文件" : "Delete"}
                        </button>
                      )}

                      {dl.state === "done" && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => navigate("models")}
                          >
                            {zh ? "前往模型管理 →" : "Open Models →"}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => removeDownloadEntry(dl.id, dl.filename)}
                          >
                            {zh ? "移除" : "Dismiss"}
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  <MeterBar
                    frac={frac}
                    active={dl.state === "downloading"}
                    color={
                      dl.state === "done"
                        ? "var(--green-bright)"
                        : dl.state === "error"
                        ? "var(--red-bright)"
                        : dl.state === "paused"
                        ? "var(--orange-bright)"
                        : "var(--accent)"
                    }
                    height={6}
                  />

                  <div className="row-between" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    <span className="tabular">
                      {fmtBytes(dl.done)} / {fmtBytes(dl.total)} ({Math.round(frac * 100)}%)
                    </span>
                    <span
                      className="tabular"
                      style={{ color: dl.state === "error" ? "var(--red-text)" : undefined }}
                    >
                      {dl.state === "downloading"
                        ? `${fmtSpeed(dl.speed)}${
                            dl.eta_s && dl.eta_s > 0
                              ? ` · ${zh ? "预计剩余" : "ETA"} ${fmtDur(dl.eta_s)}`
                              : ""
                          }`
                        : dl.error || ""}
                    </span>
                  </div>
                </div>
              );
            })}

            {orphanPartials.map((p) => {
              const isDeleting = Boolean(deletingNames[p.filename.toLowerCase()]);
              const pFrac = p.total && p.total > 0 ? Math.min(1, p.bytes / p.total) : 0;
              const taskId = p.id || (p.repo ? `${p.repo}/${p.remote_filename || p.filename}` : p.filename);
              return (
                <div key={p.filename} className="hub-dl-row">
                  <div className="row-between">
                    <div className="item-title" style={{ fontSize: 13 }}>
                      <span className="mono">{p.filename}</span>
                      <Chip tone="orange">{zh ? "已暂停 · 断点缓存" : "Paused .part"}</Chip>
                      <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                        {p.total && p.total > 0
                          ? `${fmtGiB(p.bytes)} / ${fmtGiB(p.total)} (${Math.round(pFrac * 100)}%)`
                          : zh
                          ? `已下载 ${fmtGiB(p.bytes)}`
                          : `${fmtGiB(p.bytes)} on disk`}
                      </span>
                    </div>
                    <div className="row-gap">
                      {p.repo && (
                        <select
                          className="hub-task-route"
                          value=""
                          disabled={isDeleting}
                          title={zh ? "指定线路继续下载该断点" : "Resume via specific route"}
                          onChange={(e) => {
                            const next = e.target.value as HubRouteKey;
                            if (!next) return;
                            handleResumeOrSwitch(
                              {
                                id: taskId,
                                repo: p.repo!,
                                filename: p.filename,
                                remote_filename: p.remote_filename || p.filename,
                                repo_source: p.repo_source || "",
                                total: p.total || 0,
                              },
                              next
                            );
                          }}
                        >
                          <option value="">{zh ? "换线路" : "Switch Route"}</option>
                          <option value="hf-mirror">{zh ? "HF 国内镜像" : "HF Mirror"}</option>
                          <option value="hf">{zh ? "HF 官方(代理)" : "HF Official"}</option>
                          <option value="msapi">{zh ? "魔搭 ModelScope" : "ModelScope"}</option>
                          <option value="auto">{zh ? "智能自动" : "Smart Auto"}</option>
                        </select>
                      )}
                      {p.repo ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          disabled={isDeleting}
                          onClick={() =>
                            handleResumeOrSwitch({
                              id: taskId,
                              repo: p.repo!,
                              filename: p.filename,
                              remote_filename: p.remote_filename || p.filename,
                              repo_source: p.repo_source || "",
                              total: p.total || 0,
                            })
                          }
                        >
                          {zh ? "继续下载" : "Resume"}
                        </button>
                      ) : (
                        <span style={{ fontSize: 11.5, color: "var(--text-tertiary)" }}>
                          {zh ? "选中下方对应模型即可续传" : "Select matching model below to resume"}
                        </span>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={isDeleting}
                        onClick={() => handleDeleteDownload(p.id, p.filename, false)}
                      >
                        {isDeleting ? (zh ? "删除中…" : "Deleting…") : zh ? "删除文件" : "Delete"}
                      </button>
                    </div>
                  </div>
                  {p.total && p.total > 0 ? (
                    <MeterBar frac={pFrac} color="var(--orange-bright)" height={5} />
                  ) : null}
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {/* Zone 3: Master-Detail Model Browser (Primary Workspace) */}
      <div className="hub-split">
        <Card
          title={
            zh
              ? `模型仓库 (${displayedRepos.length}${displayedRepos.length !== repos.length ? ` / ${repos.length}` : ""})`
              : `Repositories (${displayedRepos.length}${displayedRepos.length !== repos.length ? ` / ${repos.length}` : ""})`
          }
        >
          {displayedRepos.length === 0 ? (
            <div className="empty-state">
              {loading
                ? t("common.loading")
                : zh
                ? "当前筛选下未找到匹配的模型仓库，可切换“全部”或直接粘贴仓库地址"
                : "No repositories matched. Switch to All or paste a repo URL directly."}
            </div>
          ) : (
            <>
              <div className="hub-repo-list">
                {displayedRepos.map((r) => {
                  const isOfficial =
                    Boolean(r.is_official) || ["jesdga", "jesdga95"].includes((r.author || "").toLowerCase());
                  const sources = r.sources && r.sources.length > 0 ? r.sources : [r.source];
                  const hasMs = sources.some((s) => s.startsWith("ms"));
                  const hasHf = sources.some((s) => s.startsWith("hf"));
                  return (
                    <button
                      key={r.id}
                      type="button"
                      className={`hub-repo-item ${selectedRepo === r.id ? "active" : ""}`}
                      onClick={() => selectRepo(r)}
                    >
                      <div className="hub-repo-top">
                        <span className="hub-repo-name">{r.name}</span>
                        <span className="hub-repo-badges">
                          {isOfficial && (
                            <span className="hub-mini-badge official">{zh ? "官方" : "Official"}</span>
                          )}
                          {hasMs && <span className="hub-mini-badge ms">{zh ? "魔搭" : "MS"}</span>}
                          {hasHf && <span className="hub-mini-badge hf">HF</span>}
                        </span>
                      </div>
                      <div className="hub-repo-meta">
                        <span>{r.author || "community"}</span>
                        {r.downloads > 0 && <span>↓ {r.downloads.toLocaleString()}</span>}
                        {r.likes > 0 && <span>♥ {r.likes.toLocaleString()}</span>}
                      </div>
                    </button>
                  );
                })}
              </div>

              {repos.length >= limit && limit < 60 && (
                <div style={{ marginTop: 10, textAlign: "center" }}>
                  <button
                    type="button"
                    className="btn btn-sm btn-secondary"
                    disabled={loading}
                    onClick={() => {
                      const nextLim = Math.min(60, limit + 30);
                      setLimit(nextLim);
                      doSearch(query, nextLim, false);
                    }}
                  >
                    {loading ? t("common.loading") : zh ? "加载更多仓库…" : "Load more repositories…"}
                  </button>
                </div>
              )}
            </>
          )}
        </Card>

        <Card
          title={
            selectedRepo ||
            (zh ? "选择左侧仓库查看可下载版本" : "Select a repository to view .basalt files")
          }
          right={
            <div className="row-gap">
              {(gpuShort || ramGib > 0) && (
                <span className="hub-hw-badge" title={gpuRaw || undefined}>
                  {zh ? "本机参考：" : "Fit for: "}
                  {gpuShort ? `${gpuShort} ${vramGib.toFixed(0)}G` : "CPU"}
                  {ramGib > 0 ? ` · ${ramGib.toFixed(0)}G${zh ? " 内存" : " RAM"}` : ""}
                </span>
              )}
              {selectedRepoObj?.url && (
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => openExternalUrl(selectedRepoObj.url!)}
                >
                  {zh ? "主页 ↗" : "Repo ↗"}
                </button>
              )}
            </div>
          }
        >
          {filesLoading ? (
            <div className="empty-state">{t("common.loading")}</div>
          ) : !selectedRepo ? (
            <div className="empty-state">
              {zh
                ? "在左侧点选模型仓库，右侧会列出各个量化版本以及你电脑的显存适配情况。"
                : "Select a repository on the left to browse quantized .basalt weights."}
            </div>
          ) : files.length === 0 ? (
            <div className="empty-state">
              {zh
                ? "该仓库下暂无 .basalt 权重文件（可能仅包含 GGUF 或 Safetensors 格式）"
                : "No .basalt weight files found in this repository."}
            </div>
          ) : (
            <div className="hub-file-list">
              {files.map((f) => {
                const leaf = f.name.split("/").pop() || f.name;
                const lowerLeaf = leaf.toLowerCase();
                const isLocal = localSet.has(lowerLeaf);
                const partial = partialMap.get(lowerLeaf);
                const dlId = `${selectedRepo}/${f.name}`;
                const activeDl =
                  downloads[dlId] || dlList.find((d) => d.filename.toLowerCase() === lowerLeaf);
                const activeDlId = activeDl?.id || dlId;
                const isDownloading = activeDl?.state === "downloading";
                const isPausing = Boolean(pausingIds[activeDlId]);
                const isDeleting = Boolean(deletingNames[lowerLeaf]);

                // Single source of truth for progress so right-pane card never contradicts top queue
                const liveDoneBytes = activeDl ? activeDl.done || 0 : partial?.bytes || 0;
                const livePct =
                  activeDl?.total && activeDl.total > 0
                    ? Math.round((liveDoneBytes / activeDl.total) * 100)
                    : f.size > 0 && liveDoneBytes > 0
                    ? Math.round((liveDoneBytes / f.size) * 100)
                    : 0;

                const quant = extractQuantTag(leaf);
                const sizeGib = f.size / 1_073_741_824;
                const fit = fitVerdict(sizeGib, vramGib, ramGib);
                const split = computeTierSplit(sizeGib, vramGib, ramGib);

                const tone =
                  fit.kind === "fast"
                    ? "green"
                    : fit.kind === "ok"
                    ? "blue"
                    : fit.kind === "tight"
                    ? "orange"
                    : "red";
                const fitLabel =
                  fit.kind === "fast"
                    ? t("lib.fitFast")
                    : fit.kind === "ok"
                    ? t("lib.fitOk")
                    : fit.kind === "tight"
                    ? t("lib.fitTight")
                    : t("lib.fitNo");

                const remainingBytes = Math.max(0, f.size - liveDoneBytes);
                const insufficientDisk =
                  !isLocal &&
                  storage &&
                  storage.disk_free > 0 &&
                  remainingBytes > 0 &&
                  remainingBytes + 256 * 1024 * 1024 > storage.disk_free;

                return (
                  <div key={f.name} className="hub-file-card">
                    <div className="hub-file-head">
                      <div className="hub-file-title-col">
                        <div className="hub-file-name">{leaf}</div>
                        <div className="hub-file-chips">
                          {quant && <Chip tone="teal">{quant}</Chip>}
                          <Chip tone={tone}>
                            {fitLabel} · {fit.speedHint}
                          </Chip>
                          {isLocal && <Chip tone="green">{zh ? "✓ 已在本地" : "✓ Downloaded"}</Chip>}
                          {!isLocal && isDownloading && (
                            <Chip tone="blue">
                              {zh ? `下载中 ${livePct}%` : `Downloading ${livePct}%`}
                            </Chip>
                          )}
                          {!isLocal && !isDownloading && liveDoneBytes > 0 && (
                            <Chip tone="orange">
                              {zh ? `已暂停 ${fmtGiB(liveDoneBytes)}` : `Paused ${fmtGiB(liveDoneBytes)}`}
                            </Chip>
                          )}
                          {insufficientDisk && (
                            <Chip tone="red">{zh ? "磁盘空间不足" : "Low disk space"}</Chip>
                          )}
                        </div>
                      </div>

                      <div className="row-gap" style={{ flexShrink: 0 }}>
                        {isDownloading ? (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm btn-secondary"
                              disabled={isPausing || isDeleting}
                              onClick={() => handlePause(activeDlId, leaf)}
                            >
                              {isPausing ? (zh ? "暂停中…" : "Pausing…") : t("lib.pause")}
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              disabled={isDeleting}
                              onClick={() => handleDeleteDownload(activeDlId, leaf, true)}
                            >
                              {isDeleting ? (zh ? "删除中…" : "Deleting…") : zh ? "取消" : "Cancel"}
                            </button>
                          </>
                        ) : isLocal ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            onClick={() => navigate("models")}
                          >
                            {zh ? "前往加载 →" : "Load →"}
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              disabled={Boolean(insufficientDisk) || isDeleting}
                              onClick={() => startDl(selectedRepo, selectedRepoObj?.source || f.source_key, f)}
                            >
                              <Icon name="download" size={14} />
                              {liveDoneBytes > 0 || activeDl?.state === "paused"
                                ? zh
                                  ? "继续下载"
                                  : "Resume"
                                : t("lib.download")}
                            </button>
                            {(partial || activeDl?.state === "paused" || activeDl?.state === "error") && (
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                disabled={isDeleting}
                                onClick={() => handleDeleteDownload(partial?.id || activeDlId, leaf, false)}
                              >
                                {isDeleting ? (zh ? "删除中…" : "Deleting…") : zh ? "删除断点" : "Delete"}
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </div>

                    <div className="hub-fit-bar-wrap">
                      <div
                        className="hub-fit-bar"
                        title={
                          zh
                            ? `预估分层：显存 ${split.vramEst.toFixed(1)} GiB · 内存 ${split.ramEst.toFixed(
                                1
                              )} GiB · SSD ${split.ssdEst.toFixed(1)} GiB`
                            : `Est. placement: VRAM ${split.vramEst.toFixed(1)} GiB · RAM ${split.ramEst.toFixed(
                                1
                              )} GiB · SSD ${split.ssdEst.toFixed(1)} GiB`
                        }
                      >
                        {split.vramPct > 0 && (
                          <div className="hub-fit-seg-vram" style={{ width: `${split.vramPct}%` }} />
                        )}
                        {split.ramPct > 0 && (
                          <div className="hub-fit-seg-ram" style={{ width: `${split.ramPct}%` }} />
                        )}
                        {split.ssdPct > 0 && (
                          <div className="hub-fit-seg-ssd" style={{ width: `${split.ssdPct}%` }} />
                        )}
                      </div>
                      <div className="hub-fit-legend">
                        <span>
                          <strong>{fmtGiB(f.size)}</strong>
                        </span>
                        <span className="row-gap" style={{ gap: 10 }}>
                          {split.vramEst > 0 && (
                            <span>
                              <span className="hub-fit-dot" style={{ background: "var(--green-bright)" }} />
                              {zh ? "显存" : "VRAM"} {split.vramEst.toFixed(1)}G
                            </span>
                          )}
                          {split.ramEst > 0 && (
                            <span>
                              <span className="hub-fit-dot" style={{ background: "var(--accent)" }} />
                              {zh ? "内存" : "RAM"} {split.ramEst.toFixed(1)}G
                            </span>
                          )}
                          {split.ssdEst > 0.1 && (
                            <span>
                              <span
                                className="hub-fit-dot"
                                style={{ background: settings.theme === "dark" ? "#A78BFA" : "#8B5CF6" }}
                              />
                              {zh ? "固态盘" : "SSD"} {split.ssdEst.toFixed(1)}G
                            </span>
                          )}
                        </span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
