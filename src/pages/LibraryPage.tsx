import React, { useEffect, useState } from "react";
import { Icon } from "../components/Icons";
import { Card, Chip, MeterBar } from "../components/Ui";
import { fitVerdict, fmtBytes, fmtGiB, fmtSpeed } from "../lib/format";
import { useApp } from "../lib/store";
import { invokeCmd } from "../lib/tauri";

interface HubRepo {
  id: string;
  name: string;
  author: string;
  downloads: number;
  likes: number;
  source: string;
  tags: string[];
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

export const LibraryPage: React.FC = () => {
  const { hw, downloads, settings, toast, t } = useApp();
  const [query, setQuery] = useState("basalt");
  const [repos, setRepos] = useState<HubRepo[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedRepo, setSelectedRepo] = useState<string>("");
  const [files, setFiles] = useState<HubFile[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);
  const [probes, setProbes] = useState<SourceProbe[]>([]);
  const [probing, setProbing] = useState(false);
  const [preferredSource, setPreferredSource] = useState("msapi");

  const vramGib = (hw?.data?.gpus?.[0]?.mem_total || 0) / 1_073_741_824;
  const ramGib = (hw?.data?.ram_total || 0) / 1_073_741_824;

  const doSearch = async (q = query) => {
    setLoading(true);
    try {
      const res = await invokeCmd<HubRepo[]>("search_hub_models", { query: q, limit: 24 });
      setRepos(Array.isArray(res) ? res : []);
    } catch (e) {
      toast(String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    doSearch("basalt");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectRepo = async (repoId: string) => {
    setSelectedRepo(repoId);
    setFilesLoading(true);
    try {
      const res = await invokeCmd<HubFile[]>("list_hub_repo_files", { repo: repoId });
      setFiles(Array.isArray(res) ? res : []);
    } catch (e) {
      toast(String(e));
      setFiles([]);
    } finally {
      setFilesLoading(false);
    }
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
          setPreferredSource(fastest.key);
          toast(
            settings.lang === "zh"
              ? `已自动选择最快可用源：${fastest.label} (${fastest.ms}ms)`
              : `Fastest source: ${fastest.label_en} (${fastest.ms}ms)`
          );
        }
      }
    } catch (e) {
      toast(String(e));
    } finally {
      setProbing(false);
    }
  };

  const startDl = async (repo: string, f: HubFile) => {
    const id = `${repo}/${f.name}`;
    try {
      await invokeCmd("start_model_download", {
        id,
        repo,
        filename: f.name,
        preferredSource,
        sizeHint: f.size,
      });
      toast(settings.lang === "zh" ? `开始下载 ${f.name}` : `Downloading ${f.name}`);
    } catch (e) {
      toast(String(e));
    }
  };

  const dlList = Object.values(downloads);

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("lib.title")}</h1>
          <div className="page-sub">{t("lib.sub")}</div>
        </div>
        <button type="button" className="btn btn-sm btn-secondary" disabled={probing} onClick={runProbe}>
          <Icon name="refresh" size={14} />
          {probing ? t("common.loading") : t("lib.probe")}
        </button>
      </div>

      {probes.length > 0 && (
        <Card title={settings.lang === "zh" ? "下载源连通性" : "Download Sources"}>
          <div className="row-gap">
            {probes.map((p) => (
              <button
                key={p.key}
                type="button"
                className={`btn btn-sm ${preferredSource === p.key ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setPreferredSource(p.key)}
              >
                {settings.lang === "zh" ? p.label : p.label_en} · {p.ok ? `${p.ms}ms` : p.error || "Fail"}
              </button>
            ))}
          </div>
        </Card>
      )}

      {dlList.length > 0 && (
        <Card title={settings.lang === "zh" ? "下载任务" : "Active Downloads"}>
          {dlList.map((dl) => {
            const frac = dl.total && dl.total > 0 ? (dl.done || 0) / dl.total : 0;
            return (
              <div key={dl.id} className="item-row" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="row-between">
                  <div className="item-title">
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
                      {dl.state}
                    </Chip>
                    {dl.source && <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>{dl.source}</span>}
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
                    {dl.state === "paused" && dl.repo && (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() =>
                          invokeCmd("start_model_download", {
                            id: dl.id,
                            repo: dl.repo,
                            filename: dl.filename,
                            preferredSource,
                            sizeHint: dl.total || 0,
                          })
                        }
                      >
                        {t("lib.resume")}
                      </button>
                    )}
                  </div>
                </div>
                <MeterBar frac={frac} color={dl.state === "done" ? "var(--green)" : "var(--accent)"} height={8} />
                <div className="row-between" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  <span className="tabular">
                    {fmtBytes(dl.done)} / {fmtBytes(dl.total)} ({Math.round(frac * 100)}%)
                  </span>
                  <span className="tabular">{dl.state === "downloading" ? fmtSpeed(dl.speed) : dl.error || ""}</span>
                </div>
              </div>
            );
          })}
        </Card>
      )}

      <Card>
        <form
          className="row-gap"
          onSubmit={(e) => {
            e.preventDefault();
            doSearch(query);
          }}
        >
          <input
            className="input"
            style={{ flex: 1 }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("lib.searchPlaceholder")}
          />
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? t("common.loading") : t("common.search")}
          </button>
        </form>
      </Card>

      <div className="split-pane">
        <Card title={settings.lang === "zh" ? `社区仓库 (${repos.length})` : `Repositories (${repos.length})`}>
          {repos.length === 0 ? (
            <div className="empty-state">
              {loading
                ? t("common.loading")
                : settings.lang === "zh"
                ? "未找到匹配的模型仓库"
                : "No repositories found"}
            </div>
          ) : (
            <div style={{ maxHeight: 520, overflowY: "auto" }}>
              {repos.map((r) => (
                <div
                  key={r.id}
                  className="item-row"
                  style={{
                    cursor: "pointer",
                    padding: "10px 8px",
                    borderRadius: 8,
                    background: selectedRepo === r.id ? "var(--accent-soft)" : undefined,
                  }}
                  onClick={() => selectRepo(r.id)}
                >
                  <div className="item-main">
                    <div className="item-title" style={{ fontSize: 13 }}>
                      {r.name}
                    </div>
                    <div className="item-meta">
                      {r.author} · ↓ {r.downloads.toLocaleString()}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card
          title={selectedRepo || (settings.lang === "zh" ? "选择左侧仓库查看可下载的 .basalt 文件" : "Select a repository to inspect .basalt files")}
        >
          {filesLoading ? (
            <div className="empty-state">{t("common.loading")}</div>
          ) : !selectedRepo ? (
            <div className="empty-state">
              {settings.lang === "zh"
                ? "点击左侧模型仓库后，将自动列出所有 .basalt 量化文件并评估本机显存适配速度。"
                : "Select a model repo to list .basalt weight files with hardware fit estimates."}
            </div>
          ) : files.length === 0 ? (
            <div className="empty-state">
              {settings.lang === "zh" ? "该仓库下暂无 .basalt 文件" : "No .basalt files in this repository"}
            </div>
          ) : (
            files.map((f) => {
              const sizeGib = f.size / 1_073_741_824;
              const fit = fitVerdict(sizeGib, vramGib, ramGib);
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
              return (
                <div key={f.name} className="item-row">
                  <div className="item-main">
                    <div className="item-title">
                      <span className="mono">{f.name}</span>
                      <Chip tone={tone}>
                        {fitLabel} · {fit.speedHint}
                      </Chip>
                    </div>
                    <div className="item-meta">
                      {fmtGiB(f.size)} · {f.source_label}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => startDl(selectedRepo, f)}
                  >
                    <Icon name="download" size={14} />
                    {t("lib.download")}
                  </button>
                </div>
              );
            })
          )}
        </Card>
      </div>
    </div>
  );
};
