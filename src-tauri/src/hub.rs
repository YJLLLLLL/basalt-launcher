use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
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

fn hub_client(timeout_secs: u64) -> Client {
    Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(6))
        .timeout(Duration::from_secs(timeout_secs))
        .user_agent(format!("basalt-launcher/{}", crate::config::APP_VERSION))
        .build()
        .unwrap_or_else(|_| Client::new())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HubRepoItem {
    pub id: String,
    pub name: String,
    pub author: String,
    pub downloads: u64,
    pub likes: u64,
    pub source: String,
    pub tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HubFileItem {
    pub name: String,
    pub size: u64,
    pub url: String,
    pub source_key: String,
    pub source_label: String,
}

pub async fn hub_search(query: &str, limit: usize) -> Result<Vec<HubRepoItem>, String> {
    let q = if query.trim().is_empty() {
        "basalt".to_string()
    } else {
        query.trim().to_string()
    };
    let client = hub_client(10);
    let mut results = Vec::new();
    let mut seen = std::collections::HashSet::new();

    // Try HF-Mirror then Hugging Face
    for base in ["https://hf-mirror.com", "https://huggingface.co"] {
        let url = format!(
            "{base}/api/models?search={}&sort=downloads&direction=-1&limit={limit}",
            urlencoding::encode(&q)
        );
        if let Ok(resp) = client.get(&url).send().await {
            if resp.status().is_success() {
                if let Ok(arr) = resp.json::<Vec<Value>>().await {
                    for item in arr {
                        let id = item.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        if id.is_empty() || !seen.insert(id.to_ascii_lowercase()) {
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
                        results.push(HubRepoItem {
                            id,
                            name,
                            author,
                            downloads: item.get("downloads").and_then(|v| v.as_u64()).unwrap_or(0),
                            likes: item.get("likes").and_then(|v| v.as_u64()).unwrap_or(0),
                            source: if base.contains("mirror") { "hf-mirror".into() } else { "hf".into() },
                            tags,
                        });
                    }
                    break;
                }
            }
        }
    }

    // Also try ModelScope search (POST /api/v1/models matching official toolkit.py)
    let ms_url = "https://www.modelscope.cn/api/v1/models";
    let ms_body = json!({
        "PageSize": limit.min(30),
        "PageNumber": 1,
        "SortBy": "Default",
        "Target": "",
        "SingleCriterion": [],
        "Name": q
    });
    if let Ok(resp) = client.post(ms_url).json(&ms_body).send().await {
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
                        if id.is_empty() || !seen.insert(id.to_ascii_lowercase()) {
                            continue;
                        }
                        results.push(HubRepoItem {
                            id,
                            name: nm.to_string(),
                            author: path.to_string(),
                            downloads: item.get("Downloads").and_then(|x| x.as_u64()).unwrap_or(0),
                            likes: item.get("Stars").and_then(|x| x.as_u64()).unwrap_or(0),
                            source: "msapi".into(),
                            tags: Vec::new(),
                        });
                    }
                }
            }
        }
    }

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

pub async fn hub_repo_files(repo: &str) -> Result<Vec<HubFileItem>, String> {
    let client = hub_client(10);
    let r = repo.trim().trim_matches('/');

    // 1. Try ModelScope repo files API
    let ms_url = format!(
        "https://www.modelscope.cn/api/v1/models/{}/repo/files?Revision=master&Recursive=True",
        r
    );
    if let Ok(resp) = client.get(&ms_url).send().await {
        if resp.status().is_success() {
            if let Ok(v) = resp.json::<Value>().await {
                if let Some(arr) = v.pointer("/Data/Files").and_then(|x| x.as_array()) {
                    let mut out = Vec::new();
                    for f in arr {
                        let nm = f.get("Path").or_else(|| f.get("Name")).and_then(|x| x.as_str()).unwrap_or("");
                        if nm.to_ascii_lowercase().ends_with(".basalt") {
                            let size = f.get("Size").and_then(|x| x.as_u64()).unwrap_or(0);
                            out.push(HubFileItem {
                                name: nm.to_string(),
                                size,
                                url: source_url(&SOURCES[0], r, nm),
                                source_key: SOURCES[0].key.to_string(),
                                source_label: SOURCES[0].label.to_string(),
                            });
                        }
                    }
                    if !out.is_empty() {
                        return Ok(out);
                    }
                }
            }
        }
    }

    // 2. Try HF-Mirror / Hugging Face tree API
    for (idx, base) in [(2usize, "https://hf-mirror.com"), (3usize, "https://huggingface.co")] {
        let url = format!("{base}/api/models/{r}/tree/main");
        if let Ok(resp) = client.get(&url).send().await {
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
                                url: source_url(&SOURCES[idx], r, nm),
                                source_key: SOURCES[idx].key.to_string(),
                                source_label: SOURCES[idx].label.to_string(),
                            });
                        }
                    }
                    if !out.is_empty() {
                        return Ok(out);
                    }
                }
            }
        }
    }

    Ok(Vec::new())
}

pub async fn probe_sources(repo: &str, filename: &str) -> Vec<Value> {
    let client = hub_client(5);
    let mut handles = Vec::new();

    for src in SOURCES {
        let c = client.clone();
        let url = if !repo.is_empty() && !filename.is_empty() {
            source_url(src, repo, filename)
        } else {
            format!("{}/", src.base)
        };
        let s = src.clone();
        let has_file = !filename.is_empty();
        handles.push(tokio::spawn(async move {
            let t0 = Instant::now();
            let res = c
                .get(&url)
                .header("Range", "bytes=0-0")
                .header("Accept-Encoding", "identity")
                .send()
                .await;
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
        self.active.lock().await.insert(id.to_string(), cancel.clone());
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
    size_hint: u64,
    cancel: Arc<AtomicBool>,
) -> Result<String, String> {
    fs::create_dir_all(&dest_dir).map_err(|e| e.to_string())?;
    let base_name = std::path::Path::new(&filename)
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| filename.clone());
    let dest = dest_dir.join(&base_name);
    let part = PathBuf::from(format!("{}.part", dest.display()));

    let mut ordered: Vec<&DownloadSource> = SOURCES.iter().collect();
    if !preferred_source.is_empty() {
        ordered.sort_by_key(|s| if s.key == preferred_source { 0 } else { 1 });
    }

    let client = Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(10))
        .user_agent(format!("basalt-launcher/{}", crate::config::APP_VERSION))
        .build()
        .unwrap_or_else(|_| Client::new());

    let mut last_err = String::new();

    for src in ordered {
        if cancel.load(Ordering::SeqCst) {
            let _ = app.emit(
                "download-progress",
                json!({ "id": id, "state": "paused", "filename": base_name }),
            );
            return Err("Download paused/cancelled".to_string());
        }

        let url = source_url(src, &repo, &filename);
        let mut have = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);

        let mut req = client.get(&url);
        if have > 0 {
            req = req.header("Range", format!("bytes={have}-"));
        }

        let resp = match req.send().await {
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
        let total = if clen > 0 {
            have + clen
        } else {
            size_hint
        };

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
                "source": src.label,
                "source_key": src.key,
                "done": done,
                "total": total,
                "speed": 0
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
                        "done": done,
                        "total": total,
                        "speed": 0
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
                        let _ = app.emit(
                            "download-progress",
                            json!({
                                "id": id,
                                "state": "downloading",
                                "filename": base_name,
                                "repo": repo,
                                "source": src.label,
                                "source_key": src.key,
                                "done": done,
                                "total": total,
                                "speed": speed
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
                "source": src.label,
                "done": done,
                "total": total.max(done),
                "speed": 0,
                "path": final_path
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
            "error": last_err
        }),
    );
    Err(last_err)
}
