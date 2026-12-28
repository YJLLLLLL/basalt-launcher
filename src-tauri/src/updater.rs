use crate::config::{data_dir, APP_VERSION, ENGINE_REPO, LAUNCHER_REPO};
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
}

fn gh_client(timeout_secs: u64) -> Client {
    Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(6))
        .timeout(Duration::from_secs(timeout_secs))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .unwrap_or_else(|_| Client::new())
}

pub async fn fetch_latest_release(repo: &str) -> Option<ReleaseInfo> {
    let client = gh_client(10);
    let api_url = format!("https://api.github.com/repos/{repo}/releases/latest");
    let page_url = format!("https://github.com/{repo}/releases/latest");

    for prefix in DL_MIRRORS {
        let u = format!("{prefix}{api_url}");
        if let Ok(resp) = client
            .get(&u)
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

    // Fallback: 302 redirect from /releases/latest
    let no_redir = Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(8))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .ok()?;
    for prefix in DL_MIRRORS {
        let u = format!("{prefix}{page_url}");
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

    None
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
    }
}

pub async fn check_engine_update(local_ver: &str) -> UpdateCheckResult {
    let rel = fetch_latest_release(ENGINE_REPO).await;
    let latest = rel.as_ref().map(|r| r.tag.clone());
    let state = if let Some(ref tag) = latest {
        let a = version_tuple(local_ver);
        let b = version_tuple(tag);
        if a == (0, 0, 0) || b == (0, 0, 0) {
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
        local: local_ver.to_string(),
        latest,
        release: rel,
    }
}

pub async fn download_with_mirrors(
    app: &AppHandle,
    event_name: &str,
    raw_url: &str,
    dest: &Path,
    size_hint: u64,
) -> Result<(), String> {
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let part = PathBuf::from(format!("{}.part", dest.display()));
    let client = Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(10))
        .user_agent(format!("basalt-launcher/{APP_VERSION}"))
        .build()
        .unwrap_or_else(|_| Client::new());

    let mut last_err = String::new();
    for prefix in DL_MIRRORS {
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

        while let Some(item) = stream.next().await {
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
                            json!({ "done": done, "total": total, "speed": speed, "state": "downloading" }),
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
        let _ = app.emit(
            event_name,
            json!({ "done": done, "total": total.max(done), "speed": 0, "state": "done" }),
        );
        return Ok(());
    }
    Err(last_err)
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
        download_with_mirrors(app, "update-progress", &url, &zip_path, size_hint).await?;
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
        download_with_mirrors(app, "update-progress", &url, &new_exe, size_hint).await?;
    }

    // Validate Windows PE header 'MZ' and minimum size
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
