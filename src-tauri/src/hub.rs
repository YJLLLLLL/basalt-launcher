use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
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
        label: "ModelScope 直链",
        label_en: "ModelScope Direct",
        kind: "msapi",
        base: "https://www.modelscope.cn/api/v1/models",
    },
    DownloadSource {
        key: "ms",
        label: "ModelScope 镜像",
        label_en: "ModelScope Mirror",
        kind: "ms",
        base: "https://www.modelscope.cn/models",
    },
    DownloadSource {
        key: "hf-mirror",
        label: "HF 镜像",
        label_en: "HF Mirror",
        kind: "hf",
        base: "https://hf-mirror.com",
    },
    DownloadSource {
        key: "hf",
        label: "Hugging Face",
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
) -> Result<reqwest::Response, reqwest::Error> {
    let mut req1 = direct.get(url);
    if let Some(rg) = range_header {
        req1 = req1.header("Range", rg).header("Accept-Encoding", "identity");
    }
    match req1.send().await {
        Ok(r) => Ok(r),
        Err(_) => {
            let mut req2 = proxy.get(url);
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
pub struct PartialDownload {
    pub filename: String,
    pub bytes: u64,
    pub path: String,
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
                partials.push(PartialDownload {
                    filename: base,
                    bytes,
                    path: path.to_string_lossy().to_string(),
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
    if target.is_file() {
        fs::remove_file(&target).map_err(|e| e.to_string())?;
    }
    Ok(())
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
        if let Ok(resp) = get_with_fallback(&direct, &proxy, &url, None).await {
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
    if let Ok(resp) = get_with_fallback(direct, proxy, &ms_url, None).await {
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
        if let Ok(resp) = get_with_fallback(direct, proxy, &url, None).await {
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

pub async fn probe_sources(repo: &str, filename: &str) -> Vec<Value> {
    let direct = hub_client(Some(5), false);
    let proxy = hub_client(Some(5), true);
    let mut handles = Vec::new();

    for src in SOURCES {
        let d = direct.clone();
        let p = proxy.clone();
        let url = if !repo.is_empty() && !filename.is_empty() {
            source_url(src, repo, filename)
        } else {
            format!("{}/", src.base)
        };
        let s = src.clone();
        let has_file = !filename.is_empty();
        handles.push(tokio::spawn(async move {
            let t0 = Instant::now();
            let res = get_with_fallback(&d, &p, &url, Some("bytes=0-0")).await;
            let ms = t0.elapsed().as_millis() as u64;
            match res {
                Ok(r) if r.status().as_u16() == 200 || r.status().as_u16() == 206 => {
                    let ctype = r
                        .headers()
                        .get("content-type")
                        .and_then(|v| v.to_str().ok())
                        .unwrap_or("")
                        .to_ascii_lowercase();
                    let ok = !ctype.starts_with("text/html") || !has_file;
                    json!({
                        "key": s.key,
                        "label": s.label,
                        "label_en": s.label_en,
                        "ok": ok,
                        "ms": ms,
                        "error": if ok { "" } else { "HTML parking page" }
                    })
                }
                Ok(r) => json!({
                    "key": s.key,
                    "label": s.label,
                    "label_en": s.label_en,
                    "ok": false,
                    "ms": ms,
                    "error": format!("HTTP {}", r.status().as_u16())
                }),
                Err(e) => json!({
                    "key": s.key,
                    "label": s.label,
                    "label_en": s.label_en,
                    "ok": false,
                    "ms": ms,
                    "error": e.to_string().chars().take(80).collect::<String>()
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

#[derive(Default)]
pub struct DownloadManager {
    active: Mutex<HashMap<String, Arc<AtomicBool>>>,
}

impl DownloadManager {
    pub async fn register(&self, id: &str) -> Arc<AtomicBool> {
        let cancel = Arc::new(AtomicBool::new(false));
        self.active
            .lock()
            .await
            .insert(id.to_string(), cancel.clone());
        cancel
    }

    pub async fn cancel(&self, id: &str) {
        if let Some(c) = self.active.lock().await.get(id) {
            c.store(true, Ordering::SeqCst);
        }
    }

    pub async fn remove(&self, id: &str) {
        self.active.lock().await.remove(id);
    }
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
    cancel: Arc<AtomicBool>,
) -> Result<String, String> {
    fs::create_dir_all(&dest_dir).map_err(|e| e.to_string())?;
    let base_name = Path::new(&filename)
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| filename.clone());
    let dest = dest_dir.join(&base_name);
    let part = PathBuf::from(format!("{}.part", dest.display()));

    // Pre-flight disk space check using size_hint if available
    let existing_part = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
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

    let mut last_err = String::new();

    for src in ordered {
        if cancel.load(Ordering::SeqCst) {
            let _ = app.emit(
                "download-progress",
                json!({
                    "id": id,
                    "state": "paused",
                    "filename": base_name,
                    "repo": repo,
                    "repo_source": repo_source,
                }),
            );
            return Err("Download paused/cancelled".to_string());
        }

        let url = source_url(src, &repo, &filename);
        let mut have = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
        let range_hdr = (have > 0).then(|| format!("bytes={have}-"));

        let resp = match get_with_fallback(
            &direct_client,
            &proxy_client,
            &url,
            range_hdr.as_deref(),
        )
        .await
        {
            Ok(r) => r,
            Err(e) => {
                last_err = format!("{}: {e}", src.label);
                continue;
            }
        };

        let status = resp.status().as_u16();
        if status != 200 && status != 206 {
            last_err = format!("{}: HTTP {status}", src.label);
            continue;
        }
        let ctype = resp
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_ascii_lowercase();
        if ctype.starts_with("text/html") {
            last_err = format!("{}: returned HTML page", src.label);
            continue;
        }

        if have > 0 && status != 206 {
            have = 0;
        }
        let clen = resp.content_length().unwrap_or(0);
        let total = if clen > 0 { have + clen } else { size_hint };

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

        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .append(have > 0)
            .truncate(have == 0)
            .open(&part)
            .map_err(|e| e.to_string())?;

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

        while let Some(chunk) = stream.next().await {
            if cancel.load(Ordering::SeqCst) {
                let _ = file.flush();
                let _ = app.emit(
                    "download-progress",
                    json!({
                        "id": id,
                        "state": "paused",
                        "filename": base_name,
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
                return Err("Download paused".to_string());
            }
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
        if let Some(e) = stream_err {
            last_err = format!("{}: {e}", src.label);
            continue;
        }
        if total > 0 && done < total {
            last_err = format!("{}: short read ({done}/{total})", src.label);
            continue;
        }

        fs::rename(&part, &dest).map_err(|e| e.to_string())?;
        let final_path = dest.to_string_lossy().to_string();
        let _ = app.emit(
            "download-progress",
            json!({
                "id": id,
                "state": "done",
                "filename": base_name,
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

    let _ = app.emit(
        "download-progress",
        json!({
            "id": id,
            "state": "error",
            "filename": base_name,
            "repo": repo,
            "repo_source": repo_source,
            "done": fs::metadata(&part).map(|m| m.len()).unwrap_or(0),
            "total": size_hint,
            "error": last_err,
        }),
    );
    Err(last_err)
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
}
