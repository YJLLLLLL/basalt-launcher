use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};
use sysinfo::Disks;
use tauri::{AppHandle, Emitter};
use tokio::sync::Mutex;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadSource {
    pub key: &'static str,
    pub label: &'static str,
    pub label_en: &'static str,
    pub kind: &'static str,
    pub base: &'static str,
}

pub const SOURCES: &[DownloadSource] = &[
    DownloadSource {
        key: "msapi",
        label: "魔搭 ModelScope",
        label_en: "ModelScope Direct",
        kind: "msapi",
        base: "https://www.modelscope.cn/api/v1/models",
    },
    DownloadSource {
        key: "ms",
        label: "魔搭备用源",
        label_en: "ModelScope Mirror",
        kind: "ms",
        base: "https://www.modelscope.cn/models",
    },
    DownloadSource {
        key: "hf-mirror",
        label: "HF 国内镜像",
        label_en: "HF Mirror",
        kind: "hf",
        base: "https://hf-mirror.com",
    },
    DownloadSource {
        key: "hf",
        label: "HF 官方",
        label_en: "Hugging Face",
        kind: "hf",
        base: "https://huggingface.co",
    },
];

pub fn source_url(src: &DownloadSource, repo: &str, filename: &str) -> String {
    let r = repo.trim().trim_matches('/');
    let f = filename.trim().trim_start_matches('/');
    let ef = urlencoding::encode(f);
    match src.kind {
        "ms" => format!("{}/{}/resolve/master/{}", src.base, r, ef),
        "msapi" => format!(
            "{}/{}/repo?Revision=master&FilePath={}",
            src.base,
            urlencoding::encode(r),
            ef
        ),
        _ => format!("{}/{}/resolve/main/{}", src.base, r, ef),
    }
}

pub fn repo_homepage_url(repo: &str, source: &str) -> String {
    let r = repo.trim().trim_matches('/');
    if source.starts_with("ms") {
        format!("https://modelscope.cn/models/{r}")
    } else {
        format!("https://huggingface.co/{r}")
    }
}

pub fn is_official_author(author: &str) -> bool {
    let a = author.trim().to_ascii_lowercase();
    a == "jesdga" || a == "jesdga95"
}

/// Parses direct `owner/repo` strings or full Hugging Face / HF-Mirror / ModelScope URLs.
/// Returns `Some((normalized_repo_id, optional_source_hint))`.
pub fn parse_direct_repo_input(input: &str) -> Option<(String, Option<&'static str>)> {
    let raw = input.trim();
    if raw.is_empty() || raw.contains(char::is_whitespace) {
        return None;
    }

    let (path_str, source_hint) = if let Some(rest) = raw
        .strip_prefix("https://")
        .or_else(|| raw.strip_prefix("http://"))
    {
        let mut parts = rest.splitn(2, '/');
        let host = parts.next()?.to_ascii_lowercase();
        let path = parts.next()?.split(['?', '#']).next().unwrap_or("");
        if host.contains("modelscope.cn") {
            let trimmed = path
                .trim_matches('/')
                .strip_prefix("models/")
                .unwrap_or(path.trim_matches('/'));
            (trimmed, Some("msapi"))
        } else if host.contains("hf-mirror.com") {
            let trimmed = path
                .trim_matches('/')
                .strip_prefix("models/")
                .unwrap_or(path.trim_matches('/'));
            (trimmed, Some("hf-mirror"))
        } else if host.contains("huggingface.co") {
            let trimmed = path
                .trim_matches('/')
                .strip_prefix("models/")
                .unwrap_or(path.trim_matches('/'));
            (trimmed, Some("hf"))
        } else {
            return None;
        }
    } else if raw.contains('/') {
        (raw.trim_matches('/'), None)
    } else {
        return None;
    };

    let segs: Vec<&str> = path_str
        .split('/')
        .filter(|s| !s.is_empty())
        .collect();
    if segs.len() < 2 {
        return None;
    }
    let owner = segs[0];
    let repo = segs[1];
    let valid_seg = |s: &str| {
        !s.is_empty()
            && s != "."
            && s != ".."
            && s.chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
    };
    if !valid_seg(owner) || !valid_seg(repo) {
        return None;
    }
    Some((format!("{owner}/{repo}"), source_hint))
}

/// Computes smart ordered download mirrors based on user preference and repo origin.
pub fn order_sources(preferred_source: &str, repo_source: &str) -> Vec<&'static DownloadSource> {
    let pref = preferred_source.trim();
    let hf_first = repo_source.starts_with("hf");
    let default_order: [&str; 4] = if hf_first {
        ["hf-mirror", "hf", "msapi", "ms"]
    } else {
        ["msapi", "ms", "hf-mirror", "hf"]
    };

    let mut keys: Vec<&str> = Vec::with_capacity(4);
    if !pref.is_empty() && pref != "auto" && SOURCES.iter().any(|s| s.key == pref) {
        keys.push(pref);
        if pref == "msapi" {
            keys.push("ms");
        }
    }
    for k in default_order {
        if !keys.contains(&k) {
            keys.push(k);
        }
    }

    keys.into_iter()
        .filter_map(|k| SOURCES.iter().find(|s| s.key == k))
        .collect()
}

/// Official Hugging Face should prefer the user's system proxy first (avoids 7s timeout behind GFW);
/// domestic mirrors (ModelScope / HF Mirror) prefer direct connection first for max speed.
pub fn source_prefers_proxy(source_key: &str) -> bool {
    source_key == "hf"
}

/// Never let an irrelevant fallback mirror's HTTP 404 overwrite a real disconnect/timeout error.
pub fn pick_best_download_error(primary: Option<String>, not_found: Option<String>) -> String {
    primary
        .or(not_found)
        .unwrap_or_else(|| "所有下载线路均暂时不可用，请切换线路或检查网络后重试".to_string())
}

fn hub_client(timeout_secs: Option<u64>, use_system_proxy: bool) -> Client {
    let mut b = Client::builder()
        .connect_timeout(Duration::from_secs(7))
        .user_agent(format!("basalt-launcher/{}", crate::config::APP_VERSION));
    if let Some(secs) = timeout_secs {
        b = b.timeout(Duration::from_secs(secs));
    }
    if !use_system_proxy {
        b = b.no_proxy();
    }
    b.build().unwrap_or_else(|_| Client::new())
}

async fn get_with_fallback(
    direct: &Client,
    proxy: &Client,
    url: &str,
    range_header: Option<&str>,
    proxy_first: bool,
) -> Result<reqwest::Response, reqwest::Error> {
    let (first, second) = if proxy_first {
        (proxy, direct)
    } else {
        (direct, proxy)
    };
    let mut req1 = first.get(url);
    if let Some(rg) = range_header {
        req1 = req1.header("Range", rg).header("Accept-Encoding", "identity");
    }
    match req1.send().await {
        Ok(r) => Ok(r),
        Err(_) => {
            let mut req2 = second.get(url);
            if let Some(rg) = range_header {
                req2 = req2.header("Range", rg).header("Accept-Encoding", "identity");
            }
            req2.send().await
        }
    }
}

async fn post_json_with_fallback(
    direct: &Client,
    proxy: &Client,
    url: &str,
    body: &Value,
) -> Result<reqwest::Response, reqwest::Error> {
    match direct.post(url).json(body).send().await {
        Ok(r) => Ok(r),
        Err(_) => proxy.post(url).json(body).send().await,
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HubRepoItem {
    pub id: String,
    pub name: String,
    pub author: String,
    pub downloads: u64,
    pub likes: u64,
    pub source: String,
    pub sources: Vec<String>,
    pub tags: Vec<String>,
    pub is_official: bool,
    pub url: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HubFileItem {
    pub name: String,
    pub size: u64,
    pub url: String,
    pub source_key: String,
    pub source_label: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadMetaEntry {
    pub id: String,
    pub repo: String,
    pub repo_source: String,
    pub remote_filename: String,
    pub filename: String,
    pub total: u64,
}

fn download_meta_path() -> PathBuf {
    crate::config::data_dir().join("hub-downloads.json")
}

fn load_download_meta_map() -> HashMap<String, DownloadMetaEntry> {
    let p = download_meta_path();
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(map) = serde_json::from_str::<HashMap<String, DownloadMetaEntry>>(&raw) {
            return map;
        }
    }
    HashMap::new()
}

pub fn save_download_meta(entry: &DownloadMetaEntry) {
    let mut map = load_download_meta_map();
    map.insert(entry.filename.to_ascii_lowercase(), entry.clone());
    let _ = crate::config::atomic_write_json(&download_meta_path(), &map);
}

pub fn remove_download_meta(filename: &str) {
    let leaf = Path::new(filename)
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| filename.to_string());
    let key = leaf
        .strip_suffix(".part")
        .or_else(|| leaf.strip_suffix(".PART"))
        .unwrap_or(&leaf)
        .to_ascii_lowercase();
    let mut map = load_download_meta_map();
    if map.remove(&key).is_some() {
        let _ = crate::config::atomic_write_json(&download_meta_path(), &map);
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PartialDownload {
    pub filename: String,
    pub bytes: u64,
    pub path: String,
    pub id: Option<String>,
    pub repo: Option<String>,
    pub repo_source: Option<String>,
    pub remote_filename: Option<String>,
    pub total: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HubStorageInfo {
    pub models_dir: String,
    pub disk_free: u64,
    pub disk_total: u64,
    pub local_files: Vec<String>,
    pub partials: Vec<PartialDownload>,
}

pub fn disk_space_for_path(target_dir: &Path) -> (u64, u64) {
    let mut probe = target_dir.to_path_buf();
    while !probe.exists() {
        if let Some(parent) = probe.parent() {
            if parent == probe {
                break;
            }
            probe = parent.to_path_buf();
        } else {
            break;
        }
    }
    let canon = fs::canonicalize(&probe).unwrap_or(probe);
    let canon_str = canon.to_string_lossy().to_ascii_lowercase();

    let disks = Disks::new_with_refreshed_list();
    let mut best_len: usize = 0;
    let mut best_space = (0u64, 0u64);

    for d in disks.list() {
        let mp = d.mount_point().to_string_lossy().to_ascii_lowercase();
        let mp_clean = mp.trim_end_matches(['\\', '/']);
        let matches = if mp_clean.is_empty() {
            canon_str.starts_with('/')
        } else {
            canon_str.starts_with(mp_clean)
        };
        if matches && mp.len() >= best_len {
            best_len = mp.len();
            best_space = (d.available_space(), d.total_space());
        }
    }
    best_space
}

pub fn get_hub_storage_info(models_dir: &Path) -> HubStorageInfo {
    let (disk_free, disk_total) = disk_space_for_path(models_dir);
    let meta_map = load_download_meta_map();
    let mut local_files = Vec::new();
    let mut partials = Vec::new();

    if let Ok(entries) = fs::read_dir(models_dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            if !path.is_file() {
                continue;
            }
            let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            let lower = name.to_ascii_lowercase();
            if lower.ends_with(".basalt") {
                local_files.push(name.to_string());
            } else if lower.ends_with(".basalt.part") {
                let bytes = entry.metadata().map(|m| m.len()).unwrap_or(0);
                let base = name[..name.len() - ".part".len()].to_string();
                let meta = meta_map.get(&base.to_ascii_lowercase());
                partials.push(PartialDownload {
                    filename: base,
                    bytes,
                    path: path.to_string_lossy().to_string(),
                    id: meta.map(|m| m.id.clone()),
                    repo: meta.map(|m| m.repo.clone()),
                    repo_source: meta.map(|m| m.repo_source.clone()),
                    remote_filename: meta.map(|m| m.remote_filename.clone()),
                    total: meta.and_then(|m| (m.total > 0).then_some(m.total)),
                });
            }
        }
    }

    local_files.sort();
    partials.sort_by(|a, b| a.filename.cmp(&b.filename));

    HubStorageInfo {
        models_dir: models_dir.to_string_lossy().to_string(),
        disk_free,
        disk_total,
        local_files,
        partials,
    }
}

pub fn delete_partial_download(models_dir: &Path, filename: &str) -> Result<(), String> {
    let trimmed = filename.trim();
    if trimmed.is_empty()
        || trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains("..")
    {
        return Err("Invalid partial filename".to_string());
    }
    let part_name = if trimmed.to_ascii_lowercase().ends_with(".basalt.part") {
        trimmed.to_string()
    } else if trimmed.to_ascii_lowercase().ends_with(".basalt") {
        format!("{trimmed}.part")
    } else {
        return Err("Refusing to delete non-.basalt.part file".to_string());
    };
    let target = models_dir.join(&part_name);
    let mut last_err = String::new();
    for _ in 0..12 {
        if !target.exists() {
            remove_download_meta(&part_name);
            return Ok(());
        }
        match fs::remove_file(&target) {
            Ok(()) => {
                remove_download_meta(&part_name);
                return Ok(());
            }
            Err(e) => {
                last_err = e.to_string();
                std::thread::sleep(Duration::from_millis(80));
            }
        }
    }
    Err(format!("删除断点文件失败（文件可能仍被占用）：{last_err}"))
}

pub async fn hub_search(query: &str, limit: usize) -> Result<Vec<HubRepoItem>, String> {
    let limit = limit.clamp(1, 60);
    let trimmed = query.trim();

    // Direct owner/repo or URL paste support
    if let Some((direct_repo, source_hint)) = parse_direct_repo_input(trimmed) {
        let parts: Vec<&str> = direct_repo.splitn(2, '/').collect();
        let author = parts.first().copied().unwrap_or("").to_string();
        let name = parts.get(1).copied().unwrap_or(&direct_repo).to_string();
        let src = source_hint.unwrap_or("hf-mirror").to_string();
        let mut sources = vec![src.clone()];
        if source_hint.is_none() {
            sources = vec!["hf".to_string(), "msapi".to_string()];
        }
        return Ok(vec![HubRepoItem {
            id: direct_repo.clone(),
            name,
            author: author.clone(),
            downloads: 0,
            likes: 0,
            source: src.clone(),
            sources,
            tags: vec!["direct".to_string()],
            is_official: is_official_author(&author),
            url: repo_homepage_url(&direct_repo, &src),
        }]);
    }

    let q = if trimmed.is_empty() {
        "basalt".to_string()
    } else {
        trimmed.to_string()
    };

    let direct = hub_client(Some(10), false);
    let proxy = hub_client(Some(10), true);
    let mut results: Vec<HubRepoItem> = Vec::new();
    let mut index_by_id: HashMap<String, usize> = HashMap::new();

    // 1. Try HF-Mirror then Hugging Face (each with direct + system proxy fallback)
    for base in ["https://hf-mirror.com", "https://huggingface.co"] {
        let url = format!(
            "{base}/api/models?search={}&sort=downloads&direction=-1&limit={limit}",
            urlencoding::encode(&q)
        );
        let proxy_first = !base.contains("mirror");
        if let Ok(resp) = get_with_fallback(&direct, &proxy, &url, None, proxy_first).await {
            if resp.status().is_success() {
                if let Ok(arr) = resp.json::<Vec<Value>>().await {
                    let src_key = if base.contains("mirror") { "hf-mirror" } else { "hf" };
                    for item in arr {
                        let id = item
                            .get("id")
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_string();
                        if id.is_empty() {
                            continue;
                        }
                        let key = id.to_ascii_lowercase();
                        if index_by_id.contains_key(&key) {
                            continue;
                        }
                        let parts: Vec<&str> = id.splitn(2, '/').collect();
                        let (author, name) = if parts.len() == 2 {
                            (parts[0].to_string(), parts[1].to_string())
                        } else {
                            (String::new(), id.clone())
                        };
                        let tags = item
                            .get("tags")
                            .and_then(|v| v.as_array())
                            .map(|a| {
                                a.iter()
                                    .filter_map(|x| x.as_str().map(|s| s.to_string()))
                                    .take(6)
                                    .collect()
                            })
                            .unwrap_or_default();
                        let is_official = is_official_author(&author);
                        let url = repo_homepage_url(&id, src_key);
                        index_by_id.insert(key, results.len());
                        results.push(HubRepoItem {
                            id,
                            name,
                            author,
                            downloads: item.get("downloads").and_then(|v| v.as_u64()).unwrap_or(0),
                            likes: item.get("likes").and_then(|v| v.as_u64()).unwrap_or(0),
                            source: src_key.to_string(),
                            sources: vec!["hf".to_string()],
                            tags,
                            is_official,
                            url,
                        });
                    }
                    break;
                }
            }
        }
    }

    // 2. Also query ModelScope (POST /api/v1/models) and merge sources for dual-hosted repos
    let ms_url = "https://www.modelscope.cn/api/v1/models";
    let ms_body = json!({
        "PageSize": limit.min(40),
        "PageNumber": 1,
        "SortBy": "Default",
        "Target": "",
        "SingleCriterion": [],
        "Name": q
    });
    if let Ok(resp) = post_json_with_fallback(&direct, &proxy, ms_url, &ms_body).await {
        if resp.status().is_success() {
            if let Ok(v) = resp.json::<Value>().await {
                if let Some(arr) = find_ms_models_array(&v) {
                    for item in arr {
                        let path = item
                            .get("Path")
                            .and_then(|x| x.as_str())
                            .or_else(|| item.pointer("/Organization/Path").and_then(|x| x.as_str()))
                            .or_else(|| item.pointer("/Organization/Name").and_then(|x| x.as_str()))
                            .unwrap_or("");
                        let nm = item
                            .get("Name")
                            .or_else(|| item.get("ModelName"))
                            .and_then(|x| x.as_str())
                            .unwrap_or("");
                        let id = if !path.is_empty() && !nm.is_empty() {
                            format!("{path}/{nm}")
                        } else {
                            nm.to_string()
                        };
                        if id.is_empty() {
                            continue;
                        }
                        let key = id.to_ascii_lowercase();
                        let dl = item.get("Downloads").and_then(|x| x.as_u64()).unwrap_or(0);
                        let likes = item.get("Stars").and_then(|x| x.as_u64()).unwrap_or(0);
                        if let Some(&idx) = index_by_id.get(&key) {
                            let existing = &mut results[idx];
                            if !existing.sources.iter().any(|s| s == "msapi") {
                                existing.sources.push("msapi".to_string());
                            }
                            existing.downloads = existing.downloads.max(dl);
                            existing.likes = existing.likes.max(likes);
                            continue;
                        }
                        let is_official = is_official_author(path);
                        let url = repo_homepage_url(&id, "msapi");
                        index_by_id.insert(key, results.len());
                        results.push(HubRepoItem {
                            id,
                            name: nm.to_string(),
                            author: path.to_string(),
                            downloads: dl,
                            likes,
                            source: "msapi".into(),
                            sources: vec!["msapi".to_string()],
                            tags: Vec::new(),
                            is_official,
                            url,
                        });
                    }
                }
            }
        }
    }

    // Official jesdga repos float gracefully among top matches, then sort by downloads
    results.sort_by(|a, b| b.downloads.cmp(&a.downloads));
    Ok(results)
}

fn find_ms_models_array(node: &Value) -> Option<&Vec<Value>> {
    match node {
        Value::Array(arr) => {
            if arr
                .first()
                .and_then(|v| v.as_object())
                .map(|o| o.contains_key("Name") || o.contains_key("ModelName"))
                .unwrap_or(false)
            {
                return Some(arr);
            }
            for x in arr {
                if let Some(found) = find_ms_models_array(x) {
                    return Some(found);
                }
            }
            None
        }
        Value::Object(map) => {
            for v in map.values() {
                if let Some(found) = find_ms_models_array(v) {
                    return Some(found);
                }
            }
            None
        }
        _ => None,
    }
}

async fn fetch_ms_repo_files(direct: &Client, proxy: &Client, repo: &str) -> Vec<HubFileItem> {
    let ms_url = format!(
        "https://www.modelscope.cn/api/v1/models/{}/repo/files?Revision=master&Recursive=True",
        repo
    );
    if let Ok(resp) = get_with_fallback(direct, proxy, &ms_url, None, false).await {
        if resp.status().is_success() {
            if let Ok(v) = resp.json::<Value>().await {
                if let Some(arr) = v.pointer("/Data/Files").and_then(|x| x.as_array()) {
                    let mut out = Vec::new();
                    for f in arr {
                        let nm = f
                            .get("Path")
                            .or_else(|| f.get("Name"))
                            .and_then(|x| x.as_str())
                            .unwrap_or("");
                        if nm.to_ascii_lowercase().ends_with(".basalt") {
                            let size = f.get("Size").and_then(|x| x.as_u64()).unwrap_or(0);
                            out.push(HubFileItem {
                                name: nm.to_string(),
                                size,
                                url: source_url(&SOURCES[0], repo, nm),
                                source_key: SOURCES[0].key.to_string(),
                                source_label: SOURCES[0].label.to_string(),
                            });
                        }
                    }
                    return out;
                }
            }
        }
    }
    Vec::new()
}

async fn fetch_hf_repo_files(direct: &Client, proxy: &Client, repo: &str) -> Vec<HubFileItem> {
    for (idx, base) in [
        (2usize, "https://hf-mirror.com"),
        (3usize, "https://huggingface.co"),
    ] {
        let url = format!("{base}/api/models/{repo}/tree/main");
        if let Ok(resp) = get_with_fallback(direct, proxy, &url, None, idx == 3).await {
            if resp.status().is_success() {
                if let Ok(arr) = resp.json::<Vec<Value>>().await {
                    let mut out = Vec::new();
                    for f in arr {
                        let nm = f.get("path").and_then(|x| x.as_str()).unwrap_or("");
                        if nm.to_ascii_lowercase().ends_with(".basalt") {
                            let size = f
                                .pointer("/lfs/size")
                                .or_else(|| f.get("size"))
                                .and_then(|x| x.as_u64())
                                .unwrap_or(0);
                            out.push(HubFileItem {
                                name: nm.to_string(),
                                size,
                                url: source_url(&SOURCES[idx], repo, nm),
                                source_key: SOURCES[idx].key.to_string(),
                                source_label: SOURCES[idx].label.to_string(),
                            });
                        }
                    }
                    if !out.is_empty() {
                        return out;
                    }
                }
            }
        }
    }
    Vec::new()
}

pub async fn hub_repo_files(repo: &str, repo_source: Option<&str>) -> Result<Vec<HubFileItem>, String> {
    let direct = hub_client(Some(10), false);
    let proxy = hub_client(Some(10), true);
    let r = repo.trim().trim_matches('/');
    let prefer_hf = repo_source.map(|s| s.starts_with("hf")).unwrap_or(false);

    if prefer_hf {
        let hf = fetch_hf_repo_files(&direct, &proxy, r).await;
        if !hf.is_empty() {
            return Ok(hf);
        }
        let ms = fetch_ms_repo_files(&direct, &proxy, r).await;
        return Ok(ms);
    } else {
        let ms = fetch_ms_repo_files(&direct, &proxy, r).await;
        if !ms.is_empty() {
            return Ok(ms);
        }
        let hf = fetch_hf_repo_files(&direct, &proxy, r).await;
        return Ok(hf);
    }
}

/// Probes real platform reachability & latency for the 3 user-facing routes (`hf-mirror`, `hf`, `msapi`)
/// without probing a single repo file (which previously caused false HTTP 404s on HF-only repos).
pub async fn probe_sources(_repo: &str, _filename: &str) -> Vec<Value> {
    let direct = hub_client(Some(6), false);
    let proxy = hub_client(Some(6), true);

    let targets: &[(&str, &str, &str, &str, bool, bool)] = &[
        (
            "hf-mirror",
            "HF 国内镜像",
            "HF Mirror",
            "https://hf-mirror.com/api/models?limit=1",
            false,
            false,
        ),
        (
            "hf",
            "HF 官方",
            "Hugging Face",
            "https://huggingface.co/api/models?limit=1",
            true,
            false,
        ),
        (
            "msapi",
            "魔搭 ModelScope",
            "ModelScope",
            "https://www.modelscope.cn/api/v1/models",
            false,
            true,
        ),
    ];

    let mut handles = Vec::new();
    for &(key, label, label_en, url, proxy_first, is_ms_post) in targets {
        let d = direct.clone();
        let p = proxy.clone();
        handles.push(tokio::spawn(async move {
            let t0 = Instant::now();
            let res = if is_ms_post {
                let body = json!({ "PageSize": 1, "PageNumber": 1, "Name": "basalt" });
                post_json_with_fallback(&d, &p, url, &body).await
            } else {
                get_with_fallback(&d, &p, url, None, proxy_first).await
            };
            let ms = t0.elapsed().as_millis() as u64;
            match res {
                Ok(r) if r.status().is_success() => json!({
                    "key": key,
                    "label": label,
                    "label_en": label_en,
                    "ok": true,
                    "ms": ms,
                    "error": ""
                }),
                Ok(r) => json!({
                    "key": key,
                    "label": label,
                    "label_en": label_en,
                    "ok": false,
                    "ms": ms,
                    "error": format!("HTTP {}", r.status().as_u16())
                }),
                Err(e) => json!({
                    "key": key,
                    "label": label,
                    "label_en": label_en,
                    "ok": false,
                    "ms": ms,
                    "error": if e.is_timeout() { "连接超时".to_string() } else { "无法连接".to_string() }
                }),
            }
        }));
    }

    let mut out = Vec::new();
    for h in handles {
        if let Ok(v) = h.await {
            out.push(v);
        }
    }
    out
}

// ---------------------------------------------------------------- Resumable Multi-Source Downloader

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CancelKind {
    Running,
    Paused,
    Deleted,
    Replaced,
}

struct ActiveDownloadHandle {
    gen: u64,
    filename_lower: String,
    cancel_tx: tokio::sync::watch::Sender<CancelKind>,
}

#[derive(Default)]
pub struct DownloadManager {
    next_gen: std::sync::atomic::AtomicU64,
    active: Mutex<HashMap<String, ActiveDownloadHandle>>,
}

impl DownloadManager {
    /// Registers a new download task, immediately replacing any prior duplicate task for the same ID or filename.
    /// Returns `(generation, cancel_receiver, replaced_existing)`.
    pub async fn register(&self, id: &str, filename: &str) -> (u64, tokio::sync::watch::Receiver<CancelKind>, bool) {
        let gen = self.next_gen.fetch_add(1, Ordering::SeqCst) + 1;
        let leaf_lower = Path::new(filename)
            .file_name()
            .map(|s| s.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_else(|| filename.to_ascii_lowercase());
        let (tx, rx) = tokio::sync::watch::channel(CancelKind::Running);
        let mut guard = self.active.lock().await;

        // Cancel any previous task targeting the exact same ID or destination filename so no zombie writers exist
        let mut to_remove = Vec::new();
        let mut replaced = false;
        for (k, h) in guard.iter() {
            if k == id || h.filename_lower == leaf_lower {
                let _ = h.cancel_tx.send(CancelKind::Replaced);
                replaced = true;
                if k != id {
                    to_remove.push(k.clone());
                }
            }
        }
        for k in to_remove {
            guard.remove(&k);
        }
        guard.insert(
            id.to_string(),
            ActiveDownloadHandle {
                gen,
                filename_lower: leaf_lower,
                cancel_tx: tx,
            },
        );
        (gen, rx, replaced)
    }

    /// Signals instant pause (<1ms wakeup via watch channel). Returns true if an active task matched.
    pub async fn cancel(&self, id: &str) -> bool {
        let guard = self.active.lock().await;
        if let Some(h) = guard.get(id) {
            let _ = h.cancel_tx.send(CancelKind::Paused);
            return true;
        }
        false
    }

    /// Signals instant cancellation (`Paused` or `Deleted`) for any active task matching either ID or filename.
    pub async fn cancel_matching(&self, id: Option<&str>, filename: &str, kind: CancelKind) -> bool {
        let leaf_lower = Path::new(filename)
            .file_name()
            .map(|s| s.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_else(|| filename.to_ascii_lowercase());
        let leaf_clean = leaf_lower.strip_suffix(".part").unwrap_or(&leaf_lower);
        let mut guard = self.active.lock().await;
        let mut matched_keys = Vec::new();
        for (k, h) in guard.iter() {
            if id.map(|target| k == target).unwrap_or(false) || h.filename_lower == leaf_clean {
                let _ = h.cancel_tx.send(kind);
                matched_keys.push(k.clone());
            }
        }
        if kind == CancelKind::Deleted {
            for k in &matched_keys {
                guard.remove(k);
            }
        }
        !matched_keys.is_empty()
    }

    pub async fn remove_if_gen(&self, id: &str, gen: u64) {
        let mut guard = self.active.lock().await;
        if guard.get(id).map(|h| h.gen == gen).unwrap_or(false) {
            guard.remove(id);
        }
    }
}

async fn wait_for_cancel(rx: &mut tokio::sync::watch::Receiver<CancelKind>) -> CancelKind {
    let cur = *rx.borrow();
    if cur != CancelKind::Running {
        return cur;
    }
    while rx.changed().await.is_ok() {
        let next = *rx.borrow();
        if next != CancelKind::Running {
            return next;
        }
    }
    // Sender dropped -> treat as deleted/replaced so no stale paused UI card is emitted
    CancelKind::Deleted
}

pub async fn download_model_file(
    app: AppHandle,
    id: String,
    repo: String,
    filename: String,
    dest_dir: PathBuf,
    preferred_source: String,
    repo_source: String,
    size_hint: u64,
    mut cancel_rx: tokio::sync::watch::Receiver<CancelKind>,
) -> Result<String, String> {
    fs::create_dir_all(&dest_dir).map_err(|e| e.to_string())?;
    let base_name = Path::new(&filename)
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| filename.clone());
    let dest = dest_dir.join(&base_name);
    let part = PathBuf::from(format!("{}.part", dest.display()));

    let existing_part = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);

    // Persist metadata right away so unfinished .part files remain resumable even after restart
    save_download_meta(&DownloadMetaEntry {
        id: id.clone(),
        repo: repo.clone(),
        repo_source: repo_source.clone(),
        remote_filename: filename.clone(),
        filename: base_name.clone(),
        total: size_hint,
    });

    // Immediate queue feedback so Pause / Cancel-Delete buttons appear instantaneously while connecting
    let _ = app.emit(
        "download-progress",
        json!({
            "id": id,
            "state": "downloading",
            "filename": base_name,
            "remote_filename": filename,
            "repo": repo,
            "repo_source": repo_source,
            "source": "正在连接镜像…",
            "done": existing_part,
            "total": size_hint,
            "speed": 0,
            "eta_s": Value::Null,
        }),
    );

    // Pre-flight disk space check using size_hint if available
    if size_hint > 0 {
        let (free_bytes, _) = disk_space_for_path(&dest_dir);
        let needed = size_hint.saturating_sub(existing_part);
        let margin: u64 = 256 * 1024 * 1024;
        if free_bytes > 0 && needed > 0 && free_bytes < needed.saturating_add(margin) {
            let free_gib = free_bytes as f64 / 1_073_741_824.0;
            let need_gib = needed as f64 / 1_073_741_824.0;
            let msg = format!(
                "磁盘剩余空间不足：可用 {free_gib:.1} GiB，还需 {need_gib:.1} GiB"
            );
            let _ = app.emit(
                "download-progress",
                json!({
                    "id": id,
                    "state": "error",
                    "filename": base_name,
                    "remote_filename": filename,
                    "repo": repo,
                    "repo_source": repo_source,
                    "done": existing_part,
                    "total": size_hint,
                    "error": msg,
                }),
            );
            return Err(msg);
        }
    }

    let ordered = order_sources(&preferred_source, &repo_source);
    let direct_client = hub_client(None, false);
    let proxy_client = hub_client(None, true);

    let mut primary_err: Option<String> = None;
    let mut not_found_err: Option<String> = None;

    for src in ordered {
        let cur_cancel = *cancel_rx.borrow();
        if cur_cancel != CancelKind::Running {
            if cur_cancel == CancelKind::Paused {
                let have_now = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
                let _ = app.emit(
                    "download-progress",
                    json!({
                        "id": id,
                        "state": "paused",
                        "filename": base_name,
                        "remote_filename": filename,
                        "repo": repo,
                        "repo_source": repo_source,
                        "done": have_now,
                        "total": size_hint,
                        "speed": 0,
                        "eta_s": Value::Null,
                    }),
                );
            }
            return Err("Download paused/cancelled".to_string());
        }

        let url = source_url(src, &repo, &filename);
        let mut have = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
        let range_hdr = (have > 0).then(|| format!("bytes={have}-"));
        let proxy_first = source_prefers_proxy(src.key);

        // Show which mirror we are currently trying to connect to
        let _ = app.emit(
            "download-progress",
            json!({
                "id": id,
                "state": "downloading",
                "filename": base_name,
                "remote_filename": filename,
                "repo": repo,
                "repo_source": repo_source,
                "source": format!("连接 {}…", src.label),
                "source_key": src.key,
                "done": have,
                "total": size_hint,
                "speed": 0,
                "eta_s": Value::Null,
            }),
        );

        // Interruptible HTTP connect — Pause/Delete/Switch Route works in <5ms even if a mirror hangs!
        let resp_opt = tokio::select! {
            biased;
            kind = wait_for_cancel(&mut cancel_rx) => {
                if kind == CancelKind::Paused {
                    let _ = app.emit(
                        "download-progress",
                        json!({
                            "id": id,
                            "state": "paused",
                            "filename": base_name,
                            "remote_filename": filename,
                            "repo": repo,
                            "repo_source": repo_source,
                            "done": have,
                            "total": size_hint,
                            "speed": 0,
                            "eta_s": Value::Null,
                        }),
                    );
                }
                return Err("Download paused/cancelled".to_string());
            }
            r = get_with_fallback(&direct_client, &proxy_client, &url, range_hdr.as_deref(), proxy_first) => r,
        };

        let resp = match resp_opt {
            Ok(r) => r,
            Err(e) => {
                if primary_err.is_none() {
                    let reason = if e.is_timeout() {
                        "连接超时".to_string()
                    } else if e.is_connect() {
                        "无法连接服务器".to_string()
                    } else {
                        e.to_string()
                    };
                    primary_err = Some(format!("{}：{reason}", src.label));
                }
                continue;
            }
        };

        let status = resp.status().as_u16();
        if status != 200 && status != 206 {
            let msg = format!("{}：HTTP {status}", src.label);
            if status == 404 {
                if not_found_err.is_none() {
                    not_found_err = Some(msg);
                }
            } else if primary_err.is_none() {
                primary_err = Some(msg);
            }
            continue;
        }
        let ctype = resp
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_ascii_lowercase();
        if ctype.starts_with("text/html") {
            if primary_err.is_none() {
                primary_err = Some(format!("{}：返回了非权重页面", src.label));
            }
            continue;
        }

        if have > 0 && status != 206 {
            have = 0;
        }
        let clen = resp.content_length().unwrap_or(0);
        let total = if clen > 0 { have + clen } else { size_hint };

        if total > 0 && total != size_hint {
            save_download_meta(&DownloadMetaEntry {
                id: id.clone(),
                repo: repo.clone(),
                repo_source: repo_source.clone(),
                remote_filename: filename.clone(),
                filename: base_name.clone(),
                total,
            });
        }

        // Re-check disk space with exact server Content-Length if we didn't know it earlier
        if size_hint == 0 && total > 0 {
            let (free_bytes, _) = disk_space_for_path(&dest_dir);
            let needed = total.saturating_sub(have);
            let margin: u64 = 256 * 1024 * 1024;
            if free_bytes > 0 && needed > 0 && free_bytes < needed.saturating_add(margin) {
                let free_gib = free_bytes as f64 / 1_073_741_824.0;
                let need_gib = needed as f64 / 1_073_741_824.0;
                let msg = format!(
                    "磁盘剩余空间不足：可用 {free_gib:.1} GiB，还需 {need_gib:.1} GiB"
                );
                let _ = app.emit(
                    "download-progress",
                    json!({
                        "id": id,
                        "state": "error",
                        "filename": base_name,
                        "remote_filename": filename,
                        "repo": repo,
                        "repo_source": repo_source,
                        "done": have,
                        "total": total,
                        "error": msg,
                    }),
                );
                return Err(msg);
            }
        }

        // Windows-safe open retry in case a hot route switch just dropped the previous handle
        let mut file = {
            let mut opened = None;
            let mut open_err = String::new();
            for _ in 0..10 {
                match OpenOptions::new()
                    .create(true)
                    .write(true)
                    .append(have > 0)
                    .truncate(have == 0)
                    .open(&part)
                {
                    Ok(f) => {
                        opened = Some(f);
                        break;
                    }
                    Err(e) => {
                        open_err = e.to_string();
                        tokio::time::sleep(Duration::from_millis(60)).await;
                    }
                }
            }
            match opened {
                Some(f) => f,
                None => return Err(format!("无法写入断点文件：{open_err}")),
            }
        };

        let mut done = have;
        let start_done = have;
        let t0 = Instant::now();
        let mut last_emit = Instant::now();

        let _ = app.emit(
            "download-progress",
            json!({
                "id": id,
                "state": "downloading",
                "filename": base_name,
                "remote_filename": filename,
                "repo": repo,
                "repo_source": repo_source,
                "source": src.label,
                "source_key": src.key,
                "done": done,
                "total": total,
                "speed": 0,
                "eta_s": Value::Null,
            }),
        );

        let mut stream = resp.bytes_stream();
        let mut stream_err = None;

        loop {
            let next_chunk = tokio::select! {
                biased;
                kind = wait_for_cancel(&mut cancel_rx) => {
                    let _ = file.flush();
                    drop(file);
                    if kind == CancelKind::Paused {
                        let _ = app.emit(
                            "download-progress",
                            json!({
                                "id": id,
                                "state": "paused",
                                "filename": base_name,
                                "remote_filename": filename,
                                "repo": repo,
                                "repo_source": repo_source,
                                "source": src.label,
                                "source_key": src.key,
                                "done": done,
                                "total": total,
                                "speed": 0,
                                "eta_s": Value::Null,
                            }),
                        );
                    }
                    return Err("Download paused/cancelled".to_string());
                }
                item = stream.next() => item,
            };

            let Some(chunk) = next_chunk else {
                break;
            };

            match chunk {
                Ok(bytes) => {
                    if let Err(e) = file.write_all(&bytes) {
                        stream_err = Some(e.to_string());
                        break;
                    }
                    done += bytes.len() as u64;
                    if last_emit.elapsed().as_millis() >= 200 {
                        let dt = t0.elapsed().as_secs_f64().max(0.05);
                        let speed = ((done - start_done) as f64 / dt) as u64;
                        let eta_s = if total > done && speed > 0 {
                            Some((total - done) / speed)
                        } else {
                            None
                        };
                        let _ = app.emit(
                            "download-progress",
                            json!({
                                "id": id,
                                "state": "downloading",
                                "filename": base_name,
                                "remote_filename": filename,
                                "repo": repo,
                                "repo_source": repo_source,
                                "source": src.label,
                                "source_key": src.key,
                                "done": done,
                                "total": total,
                                "speed": speed,
                                "eta_s": eta_s,
                            }),
                        );
                        last_emit = Instant::now();
                    }
                }
                Err(e) => {
                    stream_err = Some(e.to_string());
                    break;
                }
            }
        }

        let _ = file.flush();
        drop(file);
        if let Some(e) = stream_err {
            if primary_err.is_none() {
                primary_err = Some(format!("{}：传输中断（{e}）", src.label));
            }
            continue;
        }
        if total > 0 && done < total {
            if primary_err.is_none() {
                primary_err = Some(format!("{}：连接提前中断，已保存断点", src.label));
            }
            continue;
        }

        fs::rename(&part, &dest).map_err(|e| e.to_string())?;
        remove_download_meta(&base_name);
        let final_path = dest.to_string_lossy().to_string();
        let _ = app.emit(
            "download-progress",
            json!({
                "id": id,
                "state": "done",
                "filename": base_name,
                "remote_filename": filename,
                "repo": repo,
                "repo_source": repo_source,
                "source": src.label,
                "source_key": src.key,
                "done": done,
                "total": total.max(done),
                "speed": 0,
                "eta_s": 0,
                "path": final_path,
            }),
        );
        return Ok(final_path);
    }

    let final_cancel = *cancel_rx.borrow();
    if final_cancel != CancelKind::Running {
        if final_cancel == CancelKind::Paused {
            let _ = app.emit(
                "download-progress",
                json!({
                    "id": id,
                    "state": "paused",
                    "filename": base_name,
                    "remote_filename": filename,
                    "repo": repo,
                    "repo_source": repo_source,
                    "done": fs::metadata(&part).map(|m| m.len()).unwrap_or(0),
                    "total": size_hint,
                    "speed": 0,
                    "eta_s": Value::Null,
                }),
            );
        }
        return Err("Download paused/cancelled".to_string());
    }

    let final_err = pick_best_download_error(primary_err, not_found_err);
    let _ = app.emit(
        "download-progress",
        json!({
            "id": id,
            "state": "error",
            "filename": base_name,
            "remote_filename": filename,
            "repo": repo,
            "repo_source": repo_source,
            "done": fs::metadata(&part).map(|m| m.len()).unwrap_or(0),
            "total": size_hint,
            "error": final_err,
        }),
    );
    Err(final_err)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_direct_repo_and_urls() {
        assert_eq!(
            parse_direct_repo_input("jesdga/Qwen3-235B-A22B-NVFP4"),
            Some(("jesdga/Qwen3-235B-A22B-NVFP4".to_string(), None))
        );
        assert_eq!(
            parse_direct_repo_input("https://huggingface.co/jesdga/Qwen3-235B-A22B-NVFP4/tree/main"),
            Some(("jesdga/Qwen3-235B-A22B-NVFP4".to_string(), Some("hf")))
        );
        assert_eq!(
            parse_direct_repo_input("https://hf-mirror.com/SC117/DeepSeek-V3-Basalt?download=1"),
            Some(("SC117/DeepSeek-V3-Basalt".to_string(), Some("hf-mirror")))
        );
        assert_eq!(
            parse_direct_repo_input("https://www.modelscope.cn/models/jesdga/Qwen3-30B-A3B/files"),
            Some(("jesdga/Qwen3-30B-A3B".to_string(), Some("msapi")))
        );
        assert_eq!(parse_direct_repo_input("basalt"), None);
        assert_eq!(parse_direct_repo_input("Qwen3 NVFP4"), None);
        assert_eq!(parse_direct_repo_input("https://example.com/a/b"), None);
    }

    #[test]
    fn orders_sources_intelligently() {
        let hf_auto: Vec<&str> = order_sources("auto", "hf-mirror")
            .into_iter()
            .map(|s| s.key)
            .collect();
        assert_eq!(hf_auto, vec!["hf-mirror", "hf", "msapi", "ms"]);

        let ms_auto: Vec<&str> = order_sources("auto", "msapi")
            .into_iter()
            .map(|s| s.key)
            .collect();
        assert_eq!(ms_auto, vec!["msapi", "ms", "hf-mirror", "hf"]);

        let pinned: Vec<&str> = order_sources("hf", "msapi")
            .into_iter()
            .map(|s| s.key)
            .collect();
        assert_eq!(pinned, vec!["hf", "msapi", "ms", "hf-mirror"]);

        let ms_pinned: Vec<&str> = order_sources("msapi", "hf-mirror")
            .into_iter()
            .map(|s| s.key)
            .collect();
        assert_eq!(ms_pinned, vec!["msapi", "ms", "hf-mirror", "hf"]);
    }

    #[test]
    fn hf_official_prefers_proxy_and_non_404_error_wins() {
        assert!(source_prefers_proxy("hf"));
        assert!(!source_prefers_proxy("hf-mirror"));
        assert!(!source_prefers_proxy("msapi"));
        assert!(!source_prefers_proxy("ms"));

        let err = pick_best_download_error(
            Some("HF 国内镜像：连接提前中断，已保存断点".to_string()),
            Some("魔搭备用源：HTTP 404".to_string()),
        );
        assert!(err.contains("HF 国内镜像"));
        assert!(!err.contains("404"));
    }

    #[test]
    fn identifies_official_author() {
        assert!(is_official_author("jesdga"));
        assert!(is_official_author("JESDGA95"));
        assert!(!is_official_author("SC117"));
    }

    #[test]
    fn partial_delete_blocks_unsafe_paths_and_removes_valid_part() {
        let tmp = std::env::temp_dir().join(format!("basalt-hub-test-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let p = tmp.join("demo.basalt.part");
        fs::write(&p, b"partial").unwrap();

        assert!(delete_partial_download(&tmp, "../secret.basalt.part").is_err());
        assert!(delete_partial_download(&tmp, "demo.txt").is_err());
        assert!(delete_partial_download(&tmp, "demo.basalt").is_ok());
        assert!(!p.exists());

        let _ = fs::remove_dir_all(&tmp);
    }

    #[tokio::test]
    async fn download_manager_cancels_duplicates_and_wakes_immediately() {
        let dm = DownloadManager::default();
        let (gen1, rx1, rep1) = dm.register("repo/a.basalt", "a.basalt").await;
        assert!(!rep1);
        // Registering same file again must immediately replace gen1!
        let (gen2, mut rx2, rep2) = dm.register("repo/a.basalt", "a.basalt").await;
        assert!(rep2);
        assert_ne!(gen1, gen2);
        assert_eq!(*rx1.borrow(), CancelKind::Replaced);
        assert_eq!(*rx2.borrow(), CancelKind::Running);

        // Stale gen1 remove must NOT remove gen2!
        dm.remove_if_gen("repo/a.basalt", gen1).await;
        assert!(dm.cancel("repo/a.basalt").await);
        assert_eq!(wait_for_cancel(&mut rx2).await, CancelKind::Paused);
        dm.remove_if_gen("repo/a.basalt", gen2).await;

        // Delete matching by filename must send CancelKind::Deleted
        let (_gen3, mut rx3, rep3) = dm.register("other/b.basalt", "sub/b.basalt").await;
        assert!(!rep3);
        assert!(dm.cancel_matching(None, "b.basalt", CancelKind::Deleted).await);
        assert_eq!(wait_for_cancel(&mut rx3).await, CancelKind::Deleted);
    }
}
