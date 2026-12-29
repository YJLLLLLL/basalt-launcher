import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar, Segmented } from "../components/Ui";
import { fitVerdict, fmtBytes, fmtDur, fmtGiB, fmtSpeed } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd, listenEvent, openExternalUrl } from "../lib/tauri";
import type { HubStorageInfo, Settings } from "../lib/types";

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
type HubSourceKey = Settings["hub_source"];

const SOURCE_OPTIONS: Array<{ key: HubSourceKey; zh: string; en: string }> = [
  { key: "auto", zh: "自动优选（按仓库源）", en: "Auto (Smart Route)" },
  { key: "msapi", zh: "ModelScope 直链", en: "ModelScope Direct" },
  { key: "ms", zh: "ModelScope 镜像", en: "ModelScope Mirror" },
  { key: "hf-mirror", zh: "HF 镜像", en: "HF Mirror" },
  { key: "hf", zh: "Hugging Face", en: "Hugging Face" },
];

const QUICK_FILTERS: Array<{ key: FilterKey; zh: string; en: string; searchHint?: string }> = [
  { key: "all", zh: "全部", en: "All" },
  { key: "official", zh: "官方 jesdga", en: "Official jesdga" },
  { key: "qwen", zh: "Qwen", en: "Qwen", searchHint: "basalt qwen" },
  { key: "deepseek", zh: "DeepSeek", en: "DeepSeek", searchHint: "basalt deepseek" },
  { key: "mistral", zh: "Mistral", en: "Mistral", searchHint: "basalt mistral" },
  { key: "glm_kimi", zh: "GLM / Kimi", en: "GLM / Kimi", searchHint: "basalt glm" },
];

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

export const LibraryPage: React.FC = () => {
  const { hw, downloads, settings, patchSettings, navigate, toast, t } = useApp();
  const zh = settings.lang === "zh";

  const [query, setQuery] = useState("basalt");
  const [limit, setLimit] = useState(30);
  const [repos, setRepos] = useState<HubRepo[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeFilter, setActiveFilter] = useState<FilterKey>("all");
  const [sortBy, setSortBy] = useState<SortKey>("downloads");

  const [selectedRepo, setSelectedRepo] = useState<string>("");
  const [files, setFiles] = useState<HubFile[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);

  const [probes, setProbes] = useState<SourceProbe[]>([]);
  const [probing, setProbing] = useState(false);
  const [storage, setStorage] = useState<HubStorageInfo | null>(null);

  const preferredSource: HubSourceKey = settings.hub_source || "auto";
  const selectReqId = useRef(0);

  const gpuName = hw?.data?.gpus?.[0]?.name || (zh ? "未检测到独立显卡" : "No GPU detected");
  const vramGib = (hw?.data?.gpus?.[0]?.mem_total || 0) / 1_073_741_824;
  const ramGib = (hw?.data?.ram_total || 0) / 1_073_741_824;

  const refreshStorage = useCallback(async () => {
    try {
      const info = await invokeCmd<HubStorageInfo>("hub_storage_info");
      if (info && typeof info.models_dir === "string") {
        setStorage(info);
      }
    } catch {
      // ignore
    }
  }, []);

  const selectRepo = useCallback(
    async (repo: HubRepo | string, sourceOverride?: string) => {
      const repoId = typeof repo === "string" ? repo : repo.id;
      const repoSource = sourceOverride ?? (typeof repo === "string" ? "" : repo.source);
      const reqId = ++selectReqId.current;
      setSelectedRepo(repoId);
      setFilesLoading(true);
      try {
        const res = await invokeCmd<HubFile[]>("list_hub_repo_files", {
          repo: repoId,
          repoSource: repoSource || undefined,
        });
        if (reqId === selectReqId.current) {
          setFiles(Array.isArray(res) ? res : []);
        }
      } catch (e) {
        if (reqId === selectReqId.current) {
          toast(String(e));
          setFiles([]);
        }
      } finally {
        if (reqId === selectReqId.current) {
          setFilesLoading(false);
        }
      }
    },
    [toast]
  );

  const doSearch = useCallback(
    async (q = query, lim = limit, resetFilter = false) => {
      setLoading(true);
      if (resetFilter) setActiveFilter("all");
      try {
        const res = await invokeCmd<HubRepo[]>("search_hub_models", { query: q, limit: lim });
        const list = Array.isArray(res) ? res : [];
        setRepos(list);
        if (list.length > 0) {
          const keepExisting = list.find((r) => r.id === selectedRepo);
          const pick = keepExisting || list[0];
          if (!keepExisting) {
            selectRepo(pick);
          }
        } else {
          setSelectedRepo("");
          setFiles([]);
        }
      } catch (e) {
        toast(String(e));
      } finally {
        setLoading(false);
      }
    },
    [limit, query, selectRepo, selectedRepo, toast]
  );

  useEffect(() => {
    refreshStorage();
    doSearch("basalt", 30, false);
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

  const setSourcePref = (src: HubSourceKey) => {
    patchSettings({ hub_source: src }).catch(() => {});
  };

  const runProbe = async () => {
    setProbing(true);
    try {
      const res = await invokeCmd<SourceProbe[]>("probe_download_sources", {
        repo: selectedRepo || "",
        filename: files[0]?.name || "",
      });
      if (Array.isArray(res)) {
        setProbes(res);
        const fastest = res.filter((p) => p.ok).sort((a, b) => a.ms - b.ms)[0];
        if (fastest) {
          toast(
            zh
              ? `测速完成 · 最快可用源：${fastest.label} (${fastest.ms}ms)`
              : `Probe complete · Fastest: ${fastest.label_en} (${fastest.ms}ms)`
          );
        } else {
          toast(zh ? "测速完成 · 所有镜像均暂不可达，请检查网络或代理" : "Probe complete · No mirrors reachable");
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

  // If filter change hides the currently selected repo, auto-select the first visible one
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
    const map = new Map<string, { filename: string; bytes: number; path: string }>();
    for (const p of storage?.partials || []) {
      map.set(p.filename.toLowerCase(), p);
    }
    return map;
  }, [storage]);

  const startDl = async (repoId: string, repoSource: string, f: HubFile) => {
    const id = `${repoId}/${f.name}`;
    try {
      await invokeCmd("start_model_download", {
        id,
        repo: repoId,
        filename: f.name,
        preferredSource,
        repoSource: repoSource || f.source_key || "",
        sizeHint: f.size,
      });
      toast(zh ? `开始下载 ${f.name}` : `Downloading ${f.name}`);
    } catch (e) {
      toast(String(e));
    }
  };

  const handleDeletePartial = async (filename: string) => {
    try {
      await invokeCmd("delete_partial_download", { filename });
      toast(zh ? `已清理断点缓存：${filename}.part` : `Deleted partial cache: ${filename}.part`);
      await refreshStorage();
    } catch (e) {
      toast(String(e));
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

  const diskFreeGib = (storage?.disk_free || 0) / 1_073_741_824;
  const diskLow = storage && storage.disk_free > 0 && diskFreeGib < 40;

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("lib.title")}</h1>
          <div className="page-sub">{t("lib.sub")}</div>
        </div>
        <div className="row-gap">
          <button
            type="button"
            className="btn btn-sm btn-secondary"
            onClick={() => refreshStorage()}
            title={zh ? "刷新本地模型目录与磁盘空间" : "Refresh local storage & disk space"}
          >
            <Icon name="refresh" size={14} />
            {zh ? "刷新状态" : "Refresh"}
          </button>
          <button type="button" className="btn btn-sm btn-secondary" disabled={probing} onClick={runProbe}>
            <Icon name="svc" size={14} />
            {probing ? t("common.loading") : t("lib.probe")}
          </button>
        </div>
      </div>

      {/* Capability, Storage & Download Source Strip */}
      <div className="hub-cap-strip">
        <div className="hub-cap-cell">
          <div className="hub-cap-label">
            <span>{zh ? "本机硬件评估基准" : "Hardware Fit Baseline"}</span>
            <Chip tone={vramGib > 0 ? "blue" : "gray"}>
              {vramGib > 0 ? `${vramGib.toFixed(0)} GiB VRAM` : "CPU"}
            </Chip>
          </div>
          <div className="hub-cap-val" title={gpuName}>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {gpuName}
            </span>
            <span style={{ color: "var(--text-tertiary)", flexShrink: 0 }} className="tabular">
              · {ramGib > 0 ? `${ramGib.toFixed(0)} GiB RAM` : "–"}
            </span>
          </div>
        </div>

        <div className="hub-cap-cell">
          <div className="hub-cap-label">
            <span>{zh ? "下载目录与磁盘余量" : "Target Directory & Free Space"}</span>
            {storage && storage.disk_free > 0 && (
              <Chip tone={diskLow ? "orange" : "green"}>
                {zh ? `可用 ${fmtGiB(storage.disk_free)}` : `${fmtGiB(storage.disk_free)} free`}
              </Chip>
            )}
          </div>
          <div className="hub-cap-val">
            <span className="hub-cap-path" title={storage?.models_dir || settings.models_dir}>
              {storage?.models_dir || settings.models_dir || (zh ? "默认数据目录/models" : "Default data/models")}
            </span>
            {storage?.models_dir && (
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                style={{ padding: "2px 6px", flexShrink: 0 }}
                title={zh ? "在资源管理器中打开目录" : "Reveal in File Explorer"}
                onClick={() => invokeCmd("reveal_file", { path: storage.models_dir }).catch(() => {})}
              >
                <Icon name="folder" size={13} />
              </button>
            )}
          </div>
        </div>

        <div className="hub-cap-cell">
          <div className="hub-cap-label">
            <span>{zh ? "下载线路偏好（持久化）" : "Download Mirror (Saved)"}</span>
            <span style={{ fontSize: 10.5, color: "var(--text-tertiary)" }}>
              {zh ? "直连+代理自动容错" : "Direct + Proxy fallback"}
            </span>
          </div>
          <div className="hub-source-bar">
            <select
              className="hub-source-select"
              value={preferredSource}
              onChange={(e) => setSourcePref(e.target.value as HubSourceKey)}
            >
              {SOURCE_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {zh ? opt.zh : opt.en}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Inline Probe Latency Strip */}
      {probes.length > 0 && (
        <div className="hub-probe-row">
          <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-secondary)" }}>
            {zh ? "镜像测速：" : "Mirror latency:"}
          </span>
          <button
            type="button"
            className={`hub-probe-pill ${preferredSource === "auto" ? "active" : ""}`}
            onClick={() => setSourcePref("auto")}
          >
            {zh ? "自动优选" : "Auto"}
          </button>
          {probes.map((p) => (
            <button
              key={p.key}
              type="button"
              className={`hub-probe-pill ${preferredSource === p.key ? "active" : ""}`}
              onClick={() => setSourcePref(p.key as HubSourceKey)}
              title={p.ok ? `${p.ms}ms` : p.error}
            >
              <span className={`hub-probe-dot ${p.ok ? "ok" : "fail"}`} />
              <span>{zh ? p.label : p.label_en}</span>
              <span className="tabular">{p.ok ? `${p.ms}ms` : p.error || "Fail"}</span>
            </button>
          ))}
        </div>
      )}

      {/* Active Downloads & Disk Partial Cache Recovery */}
      {(dlList.length > 0 || orphanPartials.length > 0) && (
        <Card
          title={
            zh
              ? `下载队列与断点续传 (${dlList.length + orphanPartials.length})`
              : `Downloads & Resumable Cache (${dlList.length + orphanPartials.length})`
          }
        >
          <div className="hub-dl-list">
            {dlList.map((dl) => {
              const frac = dl.total && dl.total > 0 ? Math.min(1, (dl.done || 0) / dl.total) : 0;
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
                          ? zh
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
                          ? "失败"
                          : "Error"}
                      </Chip>
                      {dl.source && (
                        <span style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>{dl.source}</span>
                      )}
                    </div>
                    <div className="row-gap">
                      {dl.state === "downloading" && (
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => invokeCmd("cancel_model_download", { id: dl.id })}
                        >
                          {t("lib.pause")}
                        </button>
                      )}
                      {(dl.state === "paused" || dl.state === "error") && dl.repo && (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={() =>
                            invokeCmd("start_model_download", {
                              id: dl.id,
                              repo: dl.repo,
                              filename: dl.filename,
                              preferredSource,
                              repoSource: dl.repo_source || "",
                              sizeHint: dl.total || 0,
                            })
                          }
                        >
                          {dl.state === "error" ? (zh ? "重试" : "Retry") : t("lib.resume")}
                        </button>
                      )}
                      {(dl.state === "paused" || dl.state === "error") && (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => handleDeletePartial(dl.filename)}
                        >
                          {zh ? "删除断点" : "Delete .part"}
                        </button>
                      )}
                      {dl.state === "done" && (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={() => navigate("models")}
                        >
                          {zh ? "前往模型管理 →" : "Open Models →"}
                        </button>
                      )}
                    </div>
                  </div>
                  <MeterBar
                    frac={frac}
                    color={
                      dl.state === "done"
                        ? "var(--green-bright)"
                        : dl.state === "error"
                        ? "var(--red-bright)"
                        : "var(--accent)"
                    }
                    height={7}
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

            {orphanPartials.map((p) => (
              <div key={p.filename} className="hub-dl-row">
                <div className="row-between">
                  <div className="item-title" style={{ fontSize: 13 }}>
                    <span className="mono">{p.filename}</span>
                    <Chip tone="orange">{zh ? "未完成断点缓存" : "Unfinished .part"}</Chip>
                    <span className="tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      {zh ? `已下载 ${fmtGiB(p.bytes)}` : `${fmtGiB(p.bytes)} on disk`}
                    </span>
                  </div>
                  <div className="row-gap">
                    <span style={{ fontSize: 11.5, color: "var(--text-tertiary)" }}>
                      {zh ? "在下方选中同名文件点击下载即可续传" : "Click Download on matching file below to resume"}
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      onClick={() => handleDeletePartial(p.filename)}
                    >
                      {zh ? "清理缓存" : "Delete .part"}
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Search + Direct URL/Repo Paste + Quick Filters + Sort */}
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
                    ? "搜索模型关键词，或直接粘贴 owner/repo、Hugging Face / ModelScope 仓库链接…"
                    : "Search keywords, or paste owner/repo or Hugging Face / ModelScope repo URL…"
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
                { key: "likes", label: zh ? "点赞" : "Likes" },
                { key: "name", label: zh ? "名称" : "Name" },
              ]}
            />
          </div>
        </div>
      </Card>

      {/* Master-Detail Split View */}
      <div className="hub-split">
        <Card
          title={
            zh
              ? `社区仓库 (${displayedRepos.length}${displayedRepos.length !== repos.length ? ` / ${repos.length}` : ""})`
              : `Repositories (${displayedRepos.length}${displayedRepos.length !== repos.length ? ` / ${repos.length}` : ""})`
          }
        >
          {displayedRepos.length === 0 ? (
            <div className="empty-state">
              {loading
                ? t("common.loading")
                : zh
                ? "当前筛选下未找到匹配的模型仓库，可切换“全部”或直接粘贴 owner/repo 仓库地址"
                : "No repositories matched. Switch to All or paste an owner/repo URL directly."}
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
                          {hasMs && <span className="hub-mini-badge ms">MS</span>}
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
            (zh ? "选择左侧仓库查看可下载的 .basalt 文件" : "Select a repository to inspect .basalt files")
          }
          right={
            selectedRepoObj?.url ? (
              <button
                type="button"
                className="btn btn-sm btn-secondary"
                onClick={() => openExternalUrl(selectedRepoObj.url!)}
              >
                {zh ? "打开仓库主页 ↗" : "Open Repo ↗"}
              </button>
            ) : undefined
          }
        >
          {filesLoading ? (
            <div className="empty-state">{t("common.loading")}</div>
          ) : !selectedRepo ? (
            <div className="empty-state">
              {zh
                ? "点击左侧模型仓库后，将自动列出所有 .basalt 量化文件并评估本机显存适配速度。"
                : "Select a model repo to list .basalt weight files with hardware fit estimates."}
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
                const activeDl = downloads[dlId];
                const isDownloading = activeDl?.state === "downloading";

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

                const remainingBytes = Math.max(0, f.size - (partial?.bytes || 0));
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
                          {!isLocal && partial && (
                            <Chip tone="orange">
                              {zh ? `断点已下 ${fmtGiB(partial.bytes)}` : `Partial ${fmtGiB(partial.bytes)}`}
                            </Chip>
                          )}
                          {insufficientDisk && (
                            <Chip tone="red">{zh ? "磁盘空间不足" : "Low disk space"}</Chip>
                          )}
                        </div>
                      </div>

                      <div className="row-gap" style={{ flexShrink: 0 }}>
                        {isDownloading ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            onClick={() => invokeCmd("cancel_model_download", { id: dlId })}
                          >
                            {t("lib.pause")}{" "}
                            {activeDl?.total
                              ? `${Math.round(((activeDl.done || 0) / activeDl.total) * 100)}%`
                              : ""}
                          </button>
                        ) : isLocal ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            onClick={() => navigate("models")}
                          >
                            {zh ? "前往加载 →" : "Load Model →"}
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            disabled={Boolean(insufficientDisk)}
                            onClick={() => startDl(selectedRepo, selectedRepoObj?.source || f.source_key, f)}
                          >
                            <Icon name="download" size={14} />
                            {partial
                              ? zh
                                ? "继续续传"
                                : "Resume"
                              : t("lib.download")}
                          </button>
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
                          <strong>{fmtGiB(f.size)}</strong> · {f.source_label}
                        </span>
                        <span className="row-gap" style={{ gap: 10 }}>
                          {split.vramEst > 0 && (
                            <span>
                              <span className="hub-fit-dot" style={{ background: "var(--green-bright)" }} />
                              VRAM {split.vramEst.toFixed(1)}G
                            </span>
                          )}
                          {split.ramEst > 0 && (
                            <span>
                              <span className="hub-fit-dot" style={{ background: "var(--accent)" }} />
                              RAM {split.ramEst.toFixed(1)}G
                            </span>
                          )}
                          {split.ssdEst > 0.1 && (
                            <span>
                              <span className="hub-fit-dot" style={{ background: "var(--orange-bright)" }} />
                              SSD {split.ssdEst.toFixed(1)}G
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
