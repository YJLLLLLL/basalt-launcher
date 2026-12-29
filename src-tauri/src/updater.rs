use crate::config::{app_home_dir, data_dir, Settings, APP_VERSION, ENGINE_REPO, LAUNCHER_REPO};
use crate::engine::{check_cublas, run_basalt_doctor, version_tuple};
#[cfg(windows)]
use crate::engine::normalize_path_key;
#[cfg(windows)]
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const UV_INDEXES: &[Option<&str>] = &[
    Some("https://pypi.tuna.tsinghua.edu.cn/simple"),
    Some("https://mirrors.aliyun.com/pypi/simple/"),
    None,
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReleaseAsset {
    pub name: String,
    pub url: String,
    pub size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReleaseInfo {
    pub tag: String,
    pub published: Option<String>,
    pub body: String,
    pub url: String,
    pub assets: Vec<ReleaseAsset>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UpdateCheckResult {
    pub state: String, // "latest" | "outdated" | "unknown"
    pub local: String,
    pub latest: Option<String>,
    pub release: Option<ReleaseInfo>,
    pub asset_name: Option<String>,
    pub asset_size: Option<u64>,
}

fn gh_client(timeout_secs: u64, use_system_proxy: bool) -> Client {
    let mut b = Client::builder()
        .connect_timeout(Duration::from_secs(7))
        .timeout(Duration::from_secs(timeout_secs))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"));
    if !use_system_proxy {
        b = b.no_proxy();
    }
    b.build().unwrap_or_else(|_| Client::new())
}

pub async fn fetch_latest_release(repo: &str) -> Option<ReleaseInfo> {
    let direct_client = gh_client(10, false);
    let proxy_client = gh_client(10, true);
    let api_url = format!("https://api.github.com/repos/{repo}/releases/latest");
    let page_url = format!("https://github.com/{repo}/releases/latest");

    let attempts: [(&Client, String); 3] = [
        (&direct_client, format!("https://gh-proxy.com/{api_url}")),
        (&direct_client, api_url.clone()),
        (&proxy_client, api_url.clone()),
    ];

    for (client, u) in &attempts {
        if let Ok(resp) = client
            .get(u)
            .header("Accept", "application/vnd.github+json")
            .send()
            .await
        {
            if resp.status().is_success() {
                if let Ok(d) = resp.json::<Value>().await {
                    if let Some(tag) = d.get("tag_name").and_then(|v| v.as_str()) {
                        let assets = d
                            .get("assets")
                            .and_then(|a| a.as_array())
                            .map(|arr| {
                                arr.iter()
                                    .filter_map(|x| {
                                        let name = x.get("name")?.as_str()?.to_string();
                                        let url = x.get("browser_download_url")?.as_str()?.to_string();
                                        let size = x.get("size").and_then(|s| s.as_u64()).unwrap_or(0);
                                        Some(ReleaseAsset { name, url, size })
                                    })
                                    .collect()
                            })
                            .unwrap_or_default();
                        return Some(ReleaseInfo {
                            tag: tag.trim().to_string(),
                            published: d.get("published_at").and_then(|v| v.as_str()).map(|s| s.to_string()),
                            body: d.get("body").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                            url: d
                                .get("html_url")
                                .and_then(|v| v.as_str())
                                .unwrap_or(&page_url)
                                .to_string(),
                            assets,
                        });
                    }
                }
            }
        }
    }

    // Fallback: 302 redirect from /releases/latest (doesn't consume GitHub API rate limit)
    for use_proxy in [false, true] {
        let mut b = Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(9))
            .user_agent(format!("basalt-launcher/{APP_VERSION}"));
        if !use_proxy {
            b = b.no_proxy();
        }
        let Ok(no_redir) = b.build() else { continue };
        let urls = if use_proxy {
            vec![page_url.clone()]
        } else {
            vec![format!("https://gh-proxy.com/{page_url}"), page_url.clone()]
        };
        for u in urls {
            if let Ok(resp) = no_redir.head(&u).send().await {
                if let Some(loc) = resp.headers().get("location").and_then(|v| v.to_str().ok()) {
                    if let Some(pos) = loc.find("/releases/tag/") {
                        let tag = loc[pos + 14..]
                            .split(['?', '#', '/'])
                            .next()
                            .unwrap_or("")
                            .trim();
                        if !tag.is_empty() {
                            return Some(ReleaseInfo {
                                tag: tag.to_string(),
                                published: None,
                                body: String::new(),
                                url: page_url,
                                assets: Vec::new(),
                            });
                        }
                    }
                }
            }
        }
    }

    None
}

pub fn pick_engine_asset(release: &ReleaseInfo) -> (String, String, u64) {
    let v = release.tag.trim().trim_start_matches('v');
    let exact = format!("basalt-v{v}-windows-x64.zip");
    if let Some(a) = release.assets.iter().find(|a| a.name == exact) {
        return (a.name.clone(), a.url.clone(), a.size);
    }
    if let Some(a) = release.assets.iter().find(|a| {
        let low = a.name.to_ascii_lowercase();
        low.contains("windows") && low.contains("x64") && low.ends_with(".zip")
    }) {
        return (a.name.clone(), a.url.clone(), a.size);
    }
    (
        exact.clone(),
        format!("https://github.com/{ENGINE_REPO}/releases/download/{}/{exact}", release.tag),
        0,
    )
}

pub fn pick_launcher_asset(release: &ReleaseInfo) -> (String, String, u64) {
    let pick = release
        .assets
        .iter()
        .find(|a| a.name.eq_ignore_ascii_case("basalt-launcher.zip"))
        .or_else(|| release.assets.iter().find(|a| a.name.to_ascii_lowercase().ends_with(".zip")))
        .or_else(|| release.assets.iter().find(|a| a.name.to_ascii_lowercase().ends_with(".exe")));

    if let Some(a) = pick {
        (a.name.clone(), a.url.clone(), a.size)
    } else {
        (
            "basalt-launcher.zip".to_string(),
            format!(
                "https://github.com/{LAUNCHER_REPO}/releases/download/{}/basalt-launcher.zip",
                release.tag
            ),
            0,
        )
    }
}

pub async fn check_launcher_update() -> UpdateCheckResult {
    let rel = fetch_latest_release(LAUNCHER_REPO).await;
    let latest = rel.as_ref().map(|r| r.tag.clone());
    let (asset_name, asset_size) = rel
        .as_ref()
        .map(|r| {
            let (nm, _u, sz) = pick_launcher_asset(r);
            (Some(nm), Some(sz))
        })
        .unwrap_or((None, None));
    let state = if let Some(ref tag) = latest {
        let a = version_tuple(APP_VERSION);
        let b = version_tuple(tag);
        if b == (0, 0, 0) {
            "unknown"
        } else if a >= b {
            "latest"
        } else {
            "outdated"
        }
    } else {
        "unknown"
    };
    UpdateCheckResult {
        state: state.to_string(),
        local: APP_VERSION.to_string(),
        latest,
        release: rel,
        asset_name,
        asset_size,
    }
}

pub async fn check_engine_update(local_ver: &str) -> UpdateCheckResult {
    let rel = fetch_latest_release(ENGINE_REPO).await;
    let latest = rel.as_ref().map(|r| r.tag.clone());
    let (asset_name, asset_size) = rel
        .as_ref()
        .map(|r| {
            let (nm, _u, sz) = pick_engine_asset(r);
            (Some(nm), Some(sz))
        })
        .unwrap_or((None, None));
    let state = if let Some(ref tag) = latest {
        let a = version_tuple(local_ver);
        let b = version_tuple(tag);
        if b == (0, 0, 0) {
            "unknown"
        } else if a == (0, 0, 0) {
            "outdated"
        } else if a >= b {
            "latest"
        } else {
            "outdated"
        }
    } else {
        "unknown"
    };
    UpdateCheckResult {
        state: state.to_string(),
        local: local_ver.to_string(),
        latest,
        release: rel,
        asset_name,
        asset_size,
    }
}

pub async fn download_with_mirrors(
    app: &AppHandle,
    event_name: &str,
    raw_url: &str,
    dest: &Path,
    size_hint: u64,
    cancel: Option<Arc<AtomicBool>>,
) -> Result<(), String> {
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let part = PathBuf::from(format!("{}.part", dest.display()));
    let direct_client = Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(12))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .unwrap_or_else(|_| Client::new());
    let proxy_client = Client::builder()
        .connect_timeout(Duration::from_secs(12))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .unwrap_or_else(|_| Client::new());

    let targets: Vec<(&Client, String)> = if raw_url.contains("github.com") {
        vec![
            (&direct_client, format!("https://gh-proxy.com/{raw_url}")),
            (&direct_client, raw_url.to_string()),
            (&proxy_client, raw_url.to_string()),
        ]
    } else {
        vec![
            (&direct_client, raw_url.to_string()),
            (&proxy_client, raw_url.to_string()),
        ]
    };

    let mut last_err = String::new();
    for (client, target) in &targets {
        if cancel.as_ref().map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
            return Err("Download cancelled".to_string());
        }
        let mut have = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
        let mut req = client.get(target);
        if have > 0 {
            req = req.header("Range", format!("bytes={have}-"));
        }
        let resp = match req.send().await {
            Ok(r) => r,
            Err(e) => {
                last_err = e.to_string();
                continue;
            }
        };
        let status = resp.status().as_u16();
        if status != 200 && status != 206 {
            last_err = format!("HTTP {status}");
            continue;
        }
        let ctype = resp
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_ascii_lowercase();
        if ctype.starts_with("text/html") {
            last_err = "Mirror returned HTML parking page".to_string();
            continue;
        }
        if have > 0 && status != 206 {
            have = 0;
        }
        let clen = resp.content_length().unwrap_or(0);
        let total = if clen > 0 { have + clen } else { size_hint };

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
        let mut stream = resp.bytes_stream();
        let mut failed = None;

        let _ = app.emit(
            event_name,
            json!({ "done": done, "total": total, "speed": 0, "stage": "dl", "state": "downloading" }),
        );

        while let Some(item) = stream.next().await {
            if cancel.as_ref().map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
                let _ = file.flush();
                let _ = app.emit(
                    event_name,
                    json!({ "done": done, "total": total, "speed": 0, "stage": "dl", "state": "cancelled" }),
                );
                return Err("Download cancelled".to_string());
            }
            match item {
                Ok(chunk) => {
                    if let Err(e) = file.write_all(&chunk) {
                        failed = Some(e.to_string());
                        break;
                    }
                    done += chunk.len() as u64;
                    if last_emit.elapsed().as_millis() >= 200 {
                        let dt = t0.elapsed().as_secs_f64().max(0.05);
                        let speed = ((done - start_done) as f64 / dt) as u64;
                        let _ = app.emit(
                            event_name,
                            json!({ "done": done, "total": total, "speed": speed, "stage": "dl", "state": "downloading" }),
                        );
                        last_emit = Instant::now();
                    }
                }
                Err(e) => {
                    failed = Some(e.to_string());
                    break;
                }
            }
        }
        let _ = file.flush();
        if let Some(e) = failed {
            last_err = e;
            continue;
        }
        if total > 0 && done < total {
            last_err = format!("Short read ({done}/{total})");
            continue;
        }
        fs::rename(&part, dest).map_err(|e| e.to_string())?;
        return Ok(());
    }
    Err(last_err)
}

pub async fn download_and_install_engine(
    app: &AppHandle,
    release: &ReleaseInfo,
    parent_dir: Option<PathBuf>,
    cancel: Arc<AtomicBool>,
) -> Result<String, String> {
    let (asset_name, url, size_hint) = pick_engine_asset(release);
    let ver = release.tag.trim().trim_start_matches('v');
    let base_parent = parent_dir
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(app_home_dir);
    let dest_dir = base_parent.join(format!("basalt-v{ver}"));
    fs::create_dir_all(&dest_dir).map_err(|e| e.to_string())?;

    let zip_path = dest_dir.join(&asset_name);
    download_with_mirrors(app, "engine-download-progress", &url, &zip_path, size_hint, Some(cancel.clone())).await?;

    // Extract zip on blocking thread pool with live unzip progress
    let app_c = app.clone();
    let dest_c = dest_dir.clone();
    let zip_c = zip_path.clone();
    let tag_c = release.tag.clone();

    tokio::task::spawn_blocking(move || -> Result<String, String> {
        let f = File::open(&zip_c).map_err(|e| format!("Open zip failed: {e}"))?;
        let mut archive = zip::ZipArchive::new(f).map_err(|e| format!("Invalid zip archive: {e}"))?;

        let mut names = Vec::with_capacity(archive.len());
        let mut total_uncomp: u64 = 0;
        for i in 0..archive.len() {
            if let Ok(entry) = archive.by_index(i) {
                let nm = entry.name().to_string();
                if !nm.ends_with('/') {
                    total_uncomp += entry.size();
                }
                names.push(nm);
            }
        }
        let top_prefix = names
            .first()
            .and_then(|first| first.split('/').next())
            .map(|seg| format!("{seg}/"))
            .filter(|pref| names.iter().all(|n| n.starts_with(pref)))
            .unwrap_or_default();

        let mut un_done: u64 = 0;
        let mut last_emit = Instant::now();
        let _ = app_c.emit(
            "engine-download-progress",
            json!({ "done": 0, "total": total_uncomp.max(1), "speed": 0, "stage": "unzip", "state": "unzipping" }),
        );

        for i in 0..archive.len() {
            if cancel.load(Ordering::SeqCst) {
                return Err("Extraction cancelled".to_string());
            }
            let mut entry = archive.by_index(i).map_err(|e| e.to_string())?;
            let raw_name = entry.name().to_string();
            if raw_name.trim().is_empty() || raw_name.ends_with('/') {
                continue;
            }
            let rel = raw_name.strip_prefix(&top_prefix).unwrap_or(&raw_name);
            let out_path = dest_c.join(rel);
            if let Some(p) = out_path.parent() {
                fs::create_dir_all(p).map_err(|e| e.to_string())?;
            }
            let mut out_file = File::create(&out_path).map_err(|e| e.to_string())?;
            let copied = std::io::copy(&mut entry, &mut out_file).map_err(|e| e.to_string())?;
            un_done += copied;
            if last_emit.elapsed().as_millis() >= 200 {
                let _ = app_c.emit(
                    "engine-download-progress",
                    json!({ "done": un_done, "total": total_uncomp.max(1), "speed": 0, "stage": "unzip", "state": "unzipping" }),
                );
                last_emit = Instant::now();
            }
        }

        // Write VERSION file (official release zip does not include VERSION)
        let _ = fs::write(dest_c.join("VERSION"), &tag_c);
        let _ = fs::remove_file(&zip_c);

        let installed = dest_c.to_string_lossy().to_string();
        let _ = app_c.emit(
            "engine-download-progress",
            json!({ "done": total_uncomp.max(1), "total": total_uncomp.max(1), "speed": 0, "stage": "unzip", "state": "unzipping", "path": installed }),
        );
        Ok(installed)
    })
    .await
    .map_err(|e| e.to_string())?
}

// ---------------------------------------------------------------- Engine Auto-Repair (.venv via uv + CUDA 13 cuBLAS)

fn has_engine_venv(dir: &Path) -> bool {
    dir.join(".venv/Scripts/python.exe").is_file() || dir.join(".venv/bin/python").is_file()
}

fn run_quiet_cmd(program: &str, args: &[&str], cwd: Option<&Path>, envs: &[(&str, &str)]) -> Result<(bool, String), String> {
    let mut cmd = Command::new(program);
    cmd.args(args);
    if let Some(d) = cwd {
        cmd.current_dir(d);
    }
    for (k, v) in envs {
        cmd.env(k, v);
    }
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd.output().map_err(|e| e.to_string())?;
    let mut txt = String::from_utf8_lossy(&out.stdout).to_string();
    let err = String::from_utf8_lossy(&out.stderr);
    if !err.is_empty() {
        if !txt.is_empty() {
            txt.push('\n');
        }
        txt.push_str(&err);
    }
    Ok((out.status.success(), txt.trim().to_string()))
}

fn private_uv_home() -> PathBuf {
    data_dir().join("uv")
}

fn find_private_uv_exe() -> Option<PathBuf> {
    let home = private_uv_home();
    #[cfg(windows)]
    let rels = ["bin/uv.exe", "Scripts/uv.exe", "uv.exe"];
    #[cfg(not(windows))]
    let rels = ["bin/uv", "uv"];
    for r in rels {
        let p = home.join(r);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

fn find_usable_uv_cmd() -> Option<Vec<String>> {
    // 1. uv on PATH
    if let Ok((true, _)) = run_quiet_cmd("uv", &["--version"], None, &[]) {
        return Some(vec!["uv".to_string()]);
    }
    // 2. Private uv inside basalt-launcher-data/uv
    if let Some(exe) = find_private_uv_exe() {
        let s = exe.to_string_lossy().to_string();
        if let Ok((true, _)) = run_quiet_cmd(&s, &["--version"], None, &[]) {
            return Some(vec![s]);
        }
    }
    // 3. python -m uv / py -m uv
    for py in ["python", "py", "python3"] {
        if let Ok((true, _)) = run_quiet_cmd(py, &["-m", "uv", "--version"], None, &[]) {
            return Some(vec![py.to_string(), "-m".to_string(), "uv".to_string()]);
        }
    }
    None
}

async fn download_standalone_uv(app: &AppHandle) -> Option<PathBuf> {
    #[cfg(windows)]
    let asset = "uv-x86_64-pc-windows-msvc.zip";
    #[cfg(not(windows))]
    let asset = "";
    if asset.is_empty() {
        return None;
    }
    let home = private_uv_home();
    let bin_dir = home.join("bin");
    let _ = fs::create_dir_all(&bin_dir);
    let zip_path = home.join(asset);
    let url = format!("https://github.com/astral-sh/uv/releases/latest/download/{asset}");
    if download_with_mirrors(app, "engine-repair-dl", &url, &zip_path, 0, None).await.is_err() {
        let _ = fs::remove_file(&zip_path);
        return None;
    }
    let extracted = tokio::task::spawn_blocking(move || -> Option<PathBuf> {
        let f = File::open(&zip_path).ok()?;
        let mut archive = zip::ZipArchive::new(f).ok()?;
        for i in 0..archive.len() {
            let Ok(mut entry) = archive.by_index(i) else { continue };
            let nm = entry.name().replace('\\', "/");
            if nm.ends_with("/uv.exe") || nm == "uv.exe" {
                let dst = bin_dir.join("uv.exe");
                if let Ok(mut out) = File::create(&dst) {
                    if std::io::copy(&mut entry, &mut out).is_ok() {
                        let _ = fs::remove_file(&zip_path);
                        return Some(dst);
                    }
                }
            }
        }
        let _ = fs::remove_file(&zip_path);
        None
    })
    .await
    .ok()
    .flatten();
    extracted
}

async fn ensure_uv_cmd(app: &AppHandle, sibling_dirs: &[PathBuf]) -> Result<Vec<String>, String> {
    if let Some(found) = tokio::task::spawn_blocking(find_usable_uv_cmd).await.ok().flatten() {
        return Ok(found);
    }

    // Fast path on Windows: download standalone uv.exe (zero system Python needed!)
    if let Some(exe) = download_standalone_uv(app).await {
        let s = exe.to_string_lossy().to_string();
        let s_chk = s.clone();
        if let Ok(Ok((true, _))) = tokio::task::spawn_blocking(move || run_quiet_cmd(&s_chk, &["--version"], None, &[])).await {
            return Ok(vec![s]);
        }
    }

    // Fallback: pip install uv into private basalt-launcher-data/uv using system or sibling Python
    let sibs = sibling_dirs.to_vec();
    tokio::task::spawn_blocking(move || -> Result<Vec<String>, String> {
        let mut py_cands: Vec<String> = vec!["python".into(), "py".into(), "python3".into()];
        for s in &sibs {
            for rel in [".venv/Scripts/python.exe", ".venv/bin/python"] {
                let p = s.join(rel);
                if p.is_file() {
                    py_cands.push(p.to_string_lossy().to_string());
                }
            }
        }
        let home = private_uv_home();
        let _ = fs::create_dir_all(&home);
        let home_str = home.to_string_lossy().to_string();
        let mut last_err = String::from("No usable Python or standalone uv found");

        for py in py_cands {
            if !matches!(run_quiet_cmd(&py, &["--version"], None, &[]), Ok((true, _))) {
                continue;
            }
            for idx in UV_INDEXES {
                let mut args = vec![
                    "-m",
                    "pip",
                    "install",
                    "--prefix",
                    &home_str,
                    "--disable-pip-version-check",
                    "--no-warn-script-location",
                    "uv",
                ];
                if let Some(u) = idx {
                    args.push("-i");
                    args.push(u);
                }
                match run_quiet_cmd(&py, &args, None, &[]) {
                    Ok((true, _)) => {
                        if let Some(exe) = find_private_uv_exe() {
                            return Ok(vec![exe.to_string_lossy().to_string()]);
                        }
                    }
                    Ok((false, out)) => last_err = out,
                    Err(e) => last_err = e,
                }
            }
        }
        Err(format!("Failed to install uv: {}", last_err.chars().take(260).collect::<String>()))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn emit_repair(app: &AppHandle, target: &str, step: &str, status: &str, detail: &str, log: &str, also_dl: bool) {
    let _ = app.emit(
        "engine-repair-progress",
        json!({
            "path": target,
            "step": step,
            "status": status,
            "detail": detail,
            "log": log,
        }),
    );
    if also_dl {
        let _ = app.emit(
            "engine-download-progress",
            json!({
                "done": 1,
                "total": 1,
                "speed": 0,
                "stage": format!("repair_{step}"),
                "state": if status == "error" { "error" } else if status == "done" { "done" } else { "repairing" },
                "detail": detail,
                "path": target,
            }),
        );
    }
}

#[cfg(windows)]
async fn repair_cublas_windows(app: &AppHandle, target_dir: &Path, sibling_dirs: &[PathBuf]) -> Result<String, String> {
    let bin_dir = target_dir.join("bin");
    let _ = fs::create_dir_all(&bin_dir);
    let mut need: Vec<&str> = ["cublas64_13.dll", "cublasLt64_13.dll"]
        .into_iter()
        .filter(|n| !bin_dir.join(n).is_file())
        .collect();
    if need.is_empty() || check_cublas(target_dir) {
        return Ok("CUDA 13 cuBLAS already available".to_string());
    }

    // 1. Copy instantaneously from any sibling Basalt engine directory
    let target_key = normalize_path_key(&target_dir.to_string_lossy());
    let mut copied_from = String::new();
    for sib in sibling_dirs {
        if normalize_path_key(&sib.to_string_lossy()) == target_key {
            continue;
        }
        let sbin = sib.join("bin");
        let mut remaining = Vec::new();
        for dll in need {
            let src = sbin.join(dll);
            if src.is_file() && fs::copy(&src, bin_dir.join(dll)).is_ok() {
                copied_from = sib
                    .file_name()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_default();
            } else {
                remaining.push(dll);
            }
        }
        need = remaining;
        if need.is_empty() {
            return Ok(format!("Copied CUDA 13 cuBLAS DLLs from {copied_from}"));
        }
    }

    // 2. Fetch official NVIDIA CUDA 13 libcublas redist zip and extract only the 2 DLLs
    let arch = if target_dir.to_string_lossy().to_ascii_lowercase().contains("arm64") {
        "windows-arm64"
    } else {
        "windows-x86_64"
    };
    let index_url = format!("https://developer.download.nvidia.com/compute/cuda/redist/libcublas/{arch}/");
    let mut html = String::new();
    for use_proxy in [false, true] {
        let client = gh_client(25, use_proxy);
        if let Ok(resp) = client.get(&index_url).send().await {
            if resp.status().is_success() {
                if let Ok(t) = resp.text().await {
                    html = t;
                    break;
                }
            }
        }
    }
    if html.is_empty() {
        return Err(format!("Cannot fetch NVIDIA cuBLAS index: {index_url}"));
    }

    let prefix = format!("libcublas-{arch}-");
    let suffix = "-archive.zip";
    let mut best_ver: (u32, u32, u32, u32) = (0, 0, 0, 0);
    let mut best_name = String::new();
    let mut rest = html.as_str();
    while let Some(pos) = rest.find(&prefix) {
        rest = &rest[pos + prefix.len()..];
        if let Some(end) = rest.find(suffix) {
            let ver_s = &rest[..end];
            let nums: Vec<u32> = ver_s.split('.').filter_map(|p| p.parse::<u32>().ok()).collect();
            if nums.len() == 4 {
                let tup = (nums[0], nums[1], nums[2], nums[3]);
                if tup > best_ver {
                    best_ver = tup;
                    best_name = format!("{prefix}{ver_s}{suffix}");
                }
            }
        }
    }
    if best_name.is_empty() {
        return Err("No NVIDIA libcublas archive found".to_string());
    }

    let tmp_zip = std::env::temp_dir().join(&best_name);
    let dl_url = format!("{index_url}{best_name}");
    download_with_mirrors(app, "engine-repair-dl", &dl_url, &tmp_zip, 0, None).await?;

    let bin_c = bin_dir.clone();
    let need_owned: Vec<String> = need.into_iter().map(|s| s.to_string()).collect();
    let tmp_c = tmp_zip.clone();
    let extracted = tokio::task::spawn_blocking(move || -> Result<Vec<String>, String> {
        let f = File::open(&tmp_c).map_err(|e| e.to_string())?;
        let mut archive = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
        let mut still_missing = need_owned;
        for i in 0..archive.len() {
            let Ok(mut entry) = archive.by_index(i) else { continue };
            let nm = entry.name().replace('\\', "/");
            if let Some(pos) = still_missing.iter().position(|dll| nm.ends_with(&format!("/{dll}")) || nm == *dll) {
                let dll = still_missing.remove(pos);
                let mut dst = File::create(bin_c.join(&dll)).map_err(|e| e.to_string())?;
                std::io::copy(&mut entry, &mut dst).map_err(|e| e.to_string())?;
                if still_missing.is_empty() {
                    break;
                }
            }
        }
        let _ = fs::remove_file(&tmp_c);
        Ok(still_missing)
    })
    .await
    .map_err(|e| e.to_string())??;

    if !extracted.is_empty() {
        return Err(format!("Downloaded {best_name} but still missing: {}", extracted.join(", ")));
    }
    Ok(format!("Downloaded CUDA 13 cuBLAS from {best_name}"))
}

pub async fn repair_engine_environment(
    app: &AppHandle,
    settings: &Settings,
    target_dir: &Path,
    sibling_dirs: &[PathBuf],
    emit_dl_stage: bool,
) -> Result<Value, String> {
    let target_str = target_dir.to_string_lossy().to_string();
    if !target_dir.is_dir() {
        return Err(format!("Engine directory not found: {target_str}"));
    }

    let mut logs: Vec<String> = Vec::new();
    let mut repaired_venv = false;
    let mut repaired_cublas = false;
    let mut errors: Vec<String> = Vec::new();

    // 1. Repair .venv via uv sync
    if !has_engine_venv(target_dir) {
        emit_repair(app, &target_str, "uv", "running", "正在检查/准备 uv 包管理器…", "", emit_dl_stage);
        match ensure_uv_cmd(app, sibling_dirs).await {
            Ok(uv_argv) => {
                logs.push(format!("[OK] uv ready: {}", uv_argv.join(" ")));
                emit_repair(
                    app,
                    &target_str,
                    "venv",
                    "running",
                    "正在执行 uv sync 创建 .venv Python 运行环境（国内镜像加速）…",
                    &logs.join("\n"),
                    emit_dl_stage,
                );

                let target_c = target_dir.to_path_buf();
                let sync_res = tokio::task::spawn_blocking(move || -> Result<String, String> {
                    let mut last_out = String::new();
                    for idx in UV_INDEXES {
                        let mut args: Vec<&str> = uv_argv.iter().skip(1).map(|s| s.as_str()).collect();
                        args.push("sync");
                        let envs: Vec<(&str, &str)> = match idx {
                            Some(url) => vec![("UV_INDEX_URL", url), ("UV_DEFAULT_INDEX", url)],
                            None => vec![],
                        };
                        match run_quiet_cmd(&uv_argv[0], &args, Some(&target_c), &envs) {
                            Ok((true, out)) if has_engine_venv(&target_c) => {
                                return Ok(out);
                            }
                            Ok((_, out)) => {
                                last_out = out;
                            }
                            Err(e) => {
                                last_out = e;
                            }
                        }
                    }
                    Err(last_out)
                })
                .await
                .map_err(|e| e.to_string())?;

                match sync_res {
                    Ok(out) => {
                        repaired_venv = true;
                        let tail: String = out.lines().rev().take(6).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join("\n");
                        logs.push(format!("[OK] .venv created via uv sync\n{tail}"));
                    }
                    Err(err) => {
                        let short: String = err.lines().rev().take(8).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join("\n");
                        logs.push(format!("[FAIL] uv sync: {short}"));
                        errors.push(format!("创建 .venv 失败：{short}"));
                    }
                }
            }
            Err(e) => {
                logs.push(format!("[FAIL] uv setup: {e}"));
                errors.push(format!("准备 uv 失败：{e}"));
            }
        }
    } else {
        logs.push("[OK] .venv already exists".to_string());
    }

    // 2. Repair CUDA 13 cuBLAS DLLs on Windows
    #[cfg(windows)]
    {
        if !check_cublas(target_dir) {
            emit_repair(
                app,
                &target_str,
                "cublas",
                "running",
                "正在从旧版引擎复制或下载 CUDA 13 cuBLAS 运行库…",
                &logs.join("\n"),
                emit_dl_stage,
            );
            match repair_cublas_windows(app, target_dir, sibling_dirs).await {
                Ok(msg) => {
                    repaired_cublas = true;
                    logs.push(format!("[OK] {msg}"));
                }
                Err(e) => {
                    logs.push(format!("[FAIL] cuBLAS: {e}"));
                    errors.push(format!("补齐 cuBLAS 失败：{e}"));
                }
            }
        } else {
            logs.push("[OK] CUDA 13 cuBLAS available".to_string());
        }
    }
    #[cfg(not(windows))]
    {
        let _ = &mut repaired_cublas;
    }

    // 3. Verify with `basalt doctor --json`
    emit_repair(
        app,
        &target_str,
        "doctor",
        "running",
        "正在运行 basalt doctor 复检验证环境…",
        &logs.join("\n"),
        emit_dl_stage,
    );
    let cfg_c = settings.clone();
    let dir_s = target_str.clone();
    let doctor_res = tokio::task::spawn_blocking(move || run_basalt_doctor(&cfg_c, Some(&dir_s)))
        .await
        .map_err(|e| e.to_string())?;
    let doctor_val = match doctor_res {
        Ok(v) => v,
        Err(e) => json!({ "ok": false, "code": -1, "output": e, "checks": [] }),
    };

    let venv_ok = has_engine_venv(target_dir);
    let cublas_ok = check_cublas(target_dir);
    let doc_ok = doctor_val.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
    let all_ok = errors.is_empty() && venv_ok && cublas_ok && doc_ok;

    if let Some(doc_out) = doctor_val.get("output").and_then(|v| v.as_str()) {
        if !doc_out.is_empty() {
            logs.push(format!("--- basalt doctor ---\n{doc_out}"));
        }
    }

    let final_log = logs.join("\n");
    let summary = if all_ok {
        "环境修复完成并通过 basalt doctor 自检"
    } else if !errors.is_empty() {
        errors[0].as_str()
    } else {
        "已补齐基础环境，但 basalt doctor 仍有异常项，请查看诊断输出"
    };

    emit_repair(
        app,
        &target_str,
        if all_ok { "done" } else { "error" },
        if all_ok { "done" } else { "error" },
        summary,
        &final_log,
        emit_dl_stage,
    );

    Ok(json!({
        "ok": all_ok,
        "path": target_str,
        "repaired_venv": repaired_venv,
        "repaired_cublas": repaired_cublas,
        "has_venv": venv_ok,
        "has_cublas": cublas_ok,
        "doctor": doctor_val,
        "log": final_log,
        "error": errors.join("; "),
    }))
}

pub fn is_valid_windows_exe(path: &Path) -> bool {
    let Ok(meta) = fs::metadata(path) else {
        return false;
    };
    if !meta.is_file() || meta.len() < 200 * 1024 {
        return false;
    }
    let Ok(mut f) = File::open(path) else {
        return false;
    };
    let mut magic = [0u8; 2];
    f.read_exact(&mut magic).is_ok() && &magic == b"MZ"
}

/// Validates and cleans stale `pending_update` / `pending_version` fields on startup.
/// Returns `true` if `settings` was modified and should be persisted.
pub fn sanitize_pending_update(settings: &mut Settings) -> bool {
    let p = settings.pending_update.trim().to_string();
    let v = settings.pending_version.trim().to_string();
    if p.is_empty() && v.is_empty() {
        return false;
    }

    let current_ver = version_tuple(APP_VERSION);
    let pending_ver = version_tuple(&v);
    let is_newer = pending_ver != (0, 0, 0) && pending_ver > current_ver;
    let file_ok = !p.is_empty() && is_valid_windows_exe(Path::new(&p));

    if is_newer && file_ok {
        return false;
    }

    // If we are already running >= pending_version, clean up any leftover staged .exe.new
    if !p.is_empty() && !is_newer {
        let stale = Path::new(&p);
        if stale.is_file() && p.to_ascii_lowercase().ends_with(".exe.new") {
            let _ = fs::remove_file(stale);
        }
    }

    settings.pending_update.clear();
    settings.pending_version.clear();
    true
}

#[allow(dead_code)]
pub fn build_windows_self_update_ps(src_exe: &str, target_exe: &str, pid: u32) -> String {
    let src = src_exe.replace('\'', "''");
    let dst = target_exe.replace('\'', "''");
    format!(
        "$ErrorActionPreference='SilentlyContinue';\
         $p={pid};\
         $s='{src}';\
         $t='{dst}';\
         if(-not(Test-Path -LiteralPath $s)){{exit 1}};\
         for($i=0;$i -lt 120;$i++){{if(-not(Get-Process -Id $p -ErrorAction SilentlyContinue)){{break}};Start-Sleep -Milliseconds 500}};\
         Start-Sleep -Milliseconds 500;\
         $bak=$t+'.old';\
         if(Test-Path -LiteralPath $bak){{Remove-Item -LiteralPath $bak -Force}};\
         for($r=0;$r -lt 10;$r++){{if(-not(Test-Path -LiteralPath $t)){{break}};Move-Item -LiteralPath $t -Destination $bak -Force;if(-not(Test-Path -LiteralPath $t)){{break}};Start-Sleep -Milliseconds 300}};\
         Move-Item -LiteralPath $s -Destination $t -Force;\
         if(-not(Test-Path -LiteralPath $t) -and (Test-Path -LiteralPath $bak)){{Move-Item -LiteralPath $bak -Destination $t -Force}};\
         if(Test-Path -LiteralPath $t){{Start-Process -FilePath $t}}"
    )
}

pub async fn download_launcher_update(app: &AppHandle, release: &ReleaseInfo) -> Result<String, String> {
    let (name, url, size_hint) = pick_launcher_asset(release);

    let upd_dir = data_dir().join("updates");
    fs::create_dir_all(&upd_dir).map_err(|e| e.to_string())?;
    let new_exe = upd_dir.join("basalt-launcher.exe.new");

    if name.to_ascii_lowercase().ends_with(".zip") {
        let zip_path = upd_dir.join(&name);
        download_with_mirrors(app, "update-progress", &url, &zip_path, size_hint, None).await?;
        let _ = app.emit(
            "update-progress",
            json!({ "stage": "extract", "state": "extracting" }),
        );
        let zip_c = zip_path.clone();
        let out_c = new_exe.clone();
        tokio::task::spawn_blocking(move || -> Result<(), String> {
            let f = File::open(&zip_c).map_err(|e| e.to_string())?;
            let mut archive = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
            // Prefer exact basalt-launcher/basalt-launcher.exe, else shortest .exe path
            let mut best_idx: Option<(usize, usize)> = None;
            for i in 0..archive.len() {
                if let Ok(entry) = archive.by_index(i) {
                    let ename = entry.name().replace('\\', "/").to_ascii_lowercase();
                    if ename.ends_with(".exe") && !ename.ends_with('/') {
                        if ename == "basalt-launcher/basalt-launcher.exe" {
                            best_idx = Some((i, 0));
                            break;
                        }
                        if best_idx.map(|(_, len)| ename.len() < len).unwrap_or(true) {
                            best_idx = Some((i, ename.len()));
                        }
                    }
                }
            }
            let Some((idx, _)) = best_idx else {
                return Err("No .exe found inside update archive".to_string());
            };
            let mut entry = archive.by_index(idx).map_err(|e| e.to_string())?;
            let mut out = File::create(&out_c).map_err(|e| e.to_string())?;
            std::io::copy(&mut entry, &mut out).map_err(|e| e.to_string())?;
            let _ = fs::remove_file(&zip_c);
            Ok(())
        })
        .await
        .map_err(|e| e.to_string())??;
    } else {
        download_with_mirrors(app, "update-progress", &url, &new_exe, size_hint, None).await?;
    }

    if !is_valid_windows_exe(&new_exe) {
        let _ = fs::remove_file(&new_exe);
        let _ = app.emit(
            "update-progress",
            json!({ "stage": "error", "state": "error", "error": "Invalid Windows executable" }),
        );
        return Err("下载的更新包校验失败（文件损坏或不是有效的 Windows 可执行文件）".to_string());
    }

    let _ = app.emit("update-progress", json!({ "stage": "done", "state": "done" }));
    Ok(new_exe.to_string_lossy().to_string())
}

pub fn apply_launcher_update_and_restart(new_exe_path: &str) -> Result<(), String> {
    if !is_valid_windows_exe(Path::new(new_exe_path)) {
        return Err("更新文件不存在或已损坏，请重新下载".to_string());
    }

    #[cfg(windows)]
    {
        let current = std::env::current_exe().map_err(|e| e.to_string())?;
        let pid = std::process::id();
        let ps = build_windows_self_update_ps(new_exe_path, &current.to_string_lossy(), pid);
        let utf16: Vec<u8> = ps.encode_utf16().flat_map(|u| u.to_le_bytes()).collect();
        let enc = B64.encode(&utf16);
        let mut cmd = Command::new("powershell");
        cmd.args([
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-EncodedCommand",
            &enc,
        ]);
        cmd.creation_flags(CREATE_NO_WINDOW);
        cmd.spawn().map_err(|e| e.to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        Err("Self-replace update is only supported on Windows builds".to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn windows_self_update_ps_has_semicolons_and_rollback() {
        let ps = build_windows_self_update_ps(
            r"D:\User's Apps\basalt-launcher-data\updates\basalt-launcher.exe.new",
            r"D:\User's Apps\basalt-launcher.exe",
            4242,
        );
        assert!(ps.contains("$ErrorActionPreference='SilentlyContinue';$p=4242;"));
        assert!(ps.contains("D:\\User''s Apps\\basalt-launcher.exe"));
        assert!(ps.contains("if(-not(Test-Path -LiteralPath $s)){exit 1};"));
        assert!(ps.contains("if(-not(Test-Path -LiteralPath $t) -and (Test-Path -LiteralPath $bak)){Move-Item -LiteralPath $bak -Destination $t -Force};"));
        assert!(ps.contains("Start-Process -FilePath $t"));
    }

    #[test]
    fn sanitize_pending_update_clears_stale_or_missing_files() {
        let mut s = Settings::default();
        s.pending_update = "/tmp/nonexistent-basalt-update.exe.new".into();
        s.pending_version = "v2.0.1".into();
        assert!(sanitize_pending_update(&mut s));
        assert!(s.pending_update.is_empty());
        assert!(s.pending_version.is_empty());

        // Create a valid fake MZ executable >= 200 KiB
        let valid_path = std::env::temp_dir().join("basalt_test_valid_upd.exe.new");
        let mut buf = vec![0u8; 210 * 1024];
        buf[0] = b'M';
        buf[1] = b'Z';
        fs::write(&valid_path, &buf).unwrap();
        assert!(is_valid_windows_exe(&valid_path));

        let (maj, min, _patch) = version_tuple(APP_VERSION);
        let newer_tag = format!("v{maj}.{}.0", min + 1);
        let same_tag = format!("v{APP_VERSION}");

        // Newer version + valid file -> kept
        s.pending_update = valid_path.to_string_lossy().to_string();
        s.pending_version = newer_tag;
        assert!(!sanitize_pending_update(&mut s));
        assert!(!s.pending_update.is_empty());

        // Same version (already upgraded to current APP_VERSION) -> cleared & file removed
        s.pending_version = same_tag;
        assert!(sanitize_pending_update(&mut s));
        assert!(s.pending_update.is_empty());
        assert!(s.pending_version.is_empty());
        assert!(!valid_path.exists());
    }
}
