use crate::config::{app_home_dir, data_dir, APP_VERSION, ENGINE_REPO, LAUNCHER_REPO};
use crate::engine::version_tuple;
#[cfg(windows)]
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
#[cfg(windows)]
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const DL_MIRRORS: &[&str] = &["https://gh-proxy.com/", ""];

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

pub async fn check_launcher_update() -> UpdateCheckResult {
    let rel = fetch_latest_release(LAUNCHER_REPO).await;
    let latest = rel.as_ref().map(|r| r.tag.clone());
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
        asset_name: None,
        asset_size: None,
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
    let client = Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(12))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .unwrap_or_else(|_| Client::new());

    let mut last_err = String::new();
    for prefix in DL_MIRRORS {
        if cancel.as_ref().map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
            return Err("Download cancelled".to_string());
        }
        let target = format!("{prefix}{raw_url}");
        let mut have = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
        let mut req = client.get(&target);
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
            json!({ "done": total_uncomp.max(1), "total": total_uncomp.max(1), "speed": 0, "stage": "done", "state": "done", "path": installed }),
        );
        Ok(installed)
    })
    .await
    .map_err(|e| e.to_string())?
}

pub async fn download_launcher_update(app: &AppHandle, release: &ReleaseInfo) -> Result<String, String> {
    let pick = release
        .assets
        .iter()
        .find(|a| a.name.eq_ignore_ascii_case("basalt-launcher.zip"))
        .or_else(|| release.assets.iter().find(|a| a.name.to_ascii_lowercase().ends_with(".zip")))
        .or_else(|| release.assets.iter().find(|a| a.name.to_ascii_lowercase().ends_with(".exe")));

    let (name, url, size_hint) = if let Some(a) = pick {
        (a.name.clone(), a.url.clone(), a.size)
    } else {
        (
            "basalt-launcher.zip".to_string(),
            format!("https://github.com/{LAUNCHER_REPO}/releases/download/{}/basalt-launcher.zip", release.tag),
            0,
        )
    };

    let upd_dir = data_dir().join("updates");
    fs::create_dir_all(&upd_dir).map_err(|e| e.to_string())?;
    let new_exe = upd_dir.join("basalt-launcher.exe.new");

    if name.to_ascii_lowercase().ends_with(".zip") {
        let zip_path = upd_dir.join(&name);
        download_with_mirrors(app, "update-progress", &url, &zip_path, size_hint, None).await?;
        let f = File::open(&zip_path).map_err(|e| e.to_string())?;
        let mut archive = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
        let mut extracted = false;
        for i in 0..archive.len() {
            let mut entry = archive.by_index(i).map_err(|e| e.to_string())?;
            let ename = entry.name().to_ascii_lowercase();
            if ename.ends_with(".exe") && !ename.ends_with('/') {
                let mut out = File::create(&new_exe).map_err(|e| e.to_string())?;
                std::io::copy(&mut entry, &mut out).map_err(|e| e.to_string())?;
                extracted = true;
                break;
            }
        }
        if !extracted {
            return Err("No .exe found inside update archive".to_string());
        }
    } else {
        download_with_mirrors(app, "update-progress", &url, &new_exe, size_hint, None).await?;
    }

    let meta = fs::metadata(&new_exe).map_err(|e| e.to_string())?;
    if meta.len() < 200 * 1024 {
        return Err("Downloaded update file is too small".to_string());
    }
    let mut f = File::open(&new_exe).map_err(|e| e.to_string())?;
    let mut magic = [0u8; 2];
    f.read_exact(&mut magic).map_err(|e| e.to_string())?;
    if &magic != b"MZ" {
        return Err("Downloaded file is not a valid Windows executable".to_string());
    }

    let _ = app.emit("update-progress", json!({ "state": "done" }));
    Ok(new_exe.to_string_lossy().to_string())
}

pub fn apply_launcher_update_and_restart(new_exe_path: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        let current = std::env::current_exe().map_err(|e| e.to_string())?;
        let pid = std::process::id();
        let src = new_exe_path.replace('\'', "''");
        let dst = current.to_string_lossy().replace('\'', "''");
        let ps = format!(
            "$ErrorActionPreference='SilentlyContinue';$p={pid};\
             for($i=0;$i -lt 120;$i++){{if(-not(Get-Process -Id $p -ErrorAction SilentlyContinue)){{break}};Start-Sleep -Milliseconds 500}};\
             Start-Sleep -Milliseconds 300;\
             $s='{src}';$t='{dst}';$bak=$t+'.old';\
             if(Test-Path $bak){{Remove-Item -Force $bak}};\
             if(Test-Path $t){{Move-Item -Force $t $bak}};\
             Move-Item -Force $s $t;\
             if(Test-Path $t){{Start-Process -FilePath $t}}"
        );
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
        let _ = new_exe_path;
        Err("Self-replace update is only supported on Windows builds".to_string())
    }
}
