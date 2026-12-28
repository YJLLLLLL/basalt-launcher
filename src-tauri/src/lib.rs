mod config;
mod engine;
mod hardware;
mod http_proxy;
mod hub;
mod stream;
mod updater;

use config::{
    cleanup_old_exe, data_dir, get_autostart, load_prices, load_settings, load_usage_ledger,
    save_prices, save_settings, set_autostart, PricesDoc, Settings, APP_VERSION,
};
use engine::{
    active_engine_version, auto_add_model_to_config, auto_discover_engine, check_environment,
    delete_engine_version, extract_port, get_lan_ip, list_local_docs, model_vram_precheck,
    plan_memory, probe_port_pid, read_json_with_comments, read_local_doc, resolve_active_engine_dir,
    reveal_in_explorer, run_basalt_doctor, run_shell_quiet, scan_engine_versions,
    scan_local_models, set_boot_model, write_engine_config, EngineManager,
};
use hardware::recommend_params;
use http_proxy::{
    build_direct_client, build_stream_client, run_chat_stream, upstream_get_text,
    upstream_request_json, ChatAborts,
};
use hub::{download_model_file, hub_repo_files, hub_search, probe_sources, DownloadManager};
use reqwest::Method;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use stream::{spawn_background_workers, SharedTelemetry};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tokio::sync::watch;
use updater::{
    apply_launcher_update_and_restart, check_engine_update, check_launcher_update,
    download_and_install_engine, download_launcher_update, is_valid_windows_exe,
    repair_engine_environment, sanitize_pending_update, ReleaseInfo,
};

struct AppState {
    settings: Mutex<Settings>,
    settings_tx: watch::Sender<Settings>,
    telemetry: Arc<SharedTelemetry>,
    engine: Arc<EngineManager>,
    http_client: reqwest::Client,
    stream_client: reqwest::Client,
    chat_aborts: ChatAborts,
    downloads: DownloadManager,
    engine_dl_cancel: Mutex<Option<Arc<AtomicBool>>>,
}

impl AppState {
    fn get_settings(&self) -> Settings {
        self.settings.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }
}

// ---------------------------------------------------------------- Settings & App Lifecycle

#[tauri::command]
fn get_bootstrap(state: State<'_, AppState>) -> Value {
    let settings = state.get_settings();
    let local_mode = settings.is_local_mode();
    let connected = *state
        .telemetry
        .connected
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let state_snapshot = state
        .telemetry
        .state_snapshot
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let status = state
        .telemetry
        .status_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let health = state
        .telemetry
        .health_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let props = state
        .telemetry
        .props_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let monitor = state
        .telemetry
        .monitor_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let savings = state
        .telemetry
        .savings_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let hw = state
        .telemetry
        .hw_payload
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();

    json!({
        "version": APP_VERSION,
        "data_dir": data_dir().to_string_lossy().to_string(),
        "local_mode": local_mode,
        "lan_ip": get_lan_ip(),
        "autostart": get_autostart(),
        "settings": settings,
        "connected": connected,
        "engine_proc": state.engine.snapshot(),
        "state_snapshot": state_snapshot,
        "status": status,
        "health": health,
        "props": props,
        "monitor": monitor,
        "savings": savings,
        "hw": hw,
    })
}

fn apply_window_zoom(app: &AppHandle, scale: f64) {
    let clamped = if scale.is_finite() {
        scale.clamp(0.75, 2.5)
    } else {
        1.0
    };
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.set_zoom(clamped);
    }
}

#[tauri::command]
fn update_settings(patch: Value, app: AppHandle, state: State<'_, AppState>) -> Result<Value, String> {
    let mut cur = state.get_settings();
    let prev_scale = cur.ui_scale;
    let mut cur_val = serde_json::to_value(&cur).map_err(|e| e.to_string())?;
    if let (Some(dst), Some(src)) = (cur_val.as_object_mut(), patch.as_object()) {
        for (k, v) in src {
            dst.insert(k.clone(), v.clone());
        }
    }
    cur = serde_json::from_value(cur_val).map_err(|e| e.to_string())?;
    cur.sanitize();
    save_settings(&cur)?;
    {
        let mut g = state.settings.lock().unwrap_or_else(|e| e.into_inner());
        *g = cur.clone();
    }
    let _ = state.settings_tx.send(cur.clone());
    if (cur.ui_scale - prev_scale).abs() > 0.001 || patch.get("ui_scale").is_some() {
        apply_window_zoom(&app, cur.ui_scale);
    }
    Ok(json!({
        "settings": cur,
        "local_mode": cur.is_local_mode(),
    }))
}

#[tauri::command]
fn set_ui_zoom(scale: f64, app: AppHandle) {
    apply_window_zoom(&app, scale);
}

#[tauri::command]
fn toggle_autostart(on: bool, state: State<'_, AppState>) -> Result<bool, String> {
    set_autostart(on)?;
    let mut cur = state.get_settings();
    cur.autostart = on;
    let _ = save_settings(&cur);
    {
        let mut g = state.settings.lock().unwrap_or_else(|e| e.into_inner());
        *g = cur;
    }
    Ok(on)
}

#[tauri::command]
fn perform_window_close(action: String, app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    let settings = state.get_settings();
    match action.as_str() {
        "hide" => {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.hide();
            }
        }
        "exit_keep" => {
            app.exit(0);
        }
        _ => {
            if state.engine.is_alive() {
                let _ = state.engine.stop(&app, &settings);
            }
            app.exit(0);
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- Upstream HTTP & Streaming Chat

#[tauri::command]
async fn api_get(path: String, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    upstream_request_json(&state.http_client, &cfg.upstream, &cfg.api_key, Method::GET, &path, None).await
}

#[tauri::command]
async fn api_post(path: String, body: Value, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    upstream_request_json(
        &state.http_client,
        &cfg.upstream,
        &cfg.api_key,
        Method::POST,
        &path,
        Some(body),
    )
    .await
}

#[tauri::command]
async fn api_delete(path: String, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    upstream_request_json(&state.http_client, &cfg.upstream, &cfg.api_key, Method::DELETE, &path, None).await
}

#[tauri::command]
async fn api_get_text(path: String, state: State<'_, AppState>) -> Result<String, String> {
    let cfg = state.get_settings();
    upstream_get_text(&state.http_client, &cfg.upstream, &cfg.api_key, &path).await
}

#[tauri::command]
async fn chat_stream_start(
    request_id: String,
    body: Value,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let cfg = state.get_settings();
    let flag = state.chat_aborts.register(&request_id).await;
    let client = state.stream_client.clone();
    let req_id_c = request_id.clone();

    tauri::async_runtime::spawn(async move {
        run_chat_stream(app, client, cfg.upstream, cfg.api_key, req_id_c, body, flag).await;
    });
    Ok(())
}

#[tauri::command]
async fn chat_stream_abort(request_id: String, state: State<'_, AppState>) -> Result<(), String> {
    state.chat_aborts.abort(&request_id).await;
    state.chat_aborts.remove(&request_id).await;
    Ok(())
}

// ---------------------------------------------------------------- Engine Process, Config, Files, Planner

#[tauri::command]
async fn engine_start(app: AppHandle, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    let eng = state.engine.clone();
    let st = tokio::task::spawn_blocking(move || eng.start(&app, &cfg))
        .await
        .map_err(|e| e.to_string())??;
    Ok(serde_json::to_value(st).unwrap_or(Value::Null))
}

#[tauri::command]
async fn engine_stop(app: AppHandle, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    let eng = state.engine.clone();
    let st = tokio::task::spawn_blocking(move || eng.stop(&app, &cfg))
        .await
        .map_err(|e| e.to_string())??;
    Ok(serde_json::to_value(st).unwrap_or(Value::Null))
}

#[tauri::command]
async fn model_switch(model_id: String, app: AppHandle, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    let mid_check = model_id.clone();
    let cfg_check = cfg.clone();

    // 1. Pre-check VRAM for dense models before touching running engine
    tokio::task::spawn_blocking(move || model_vram_precheck(&cfg_check, &mid_check))
        .await
        .map_err(|e| e.to_string())??;

    // 2. Try native hot-swap via /v1/load first
    let load_res = upstream_request_json(
        &state.http_client,
        &cfg.upstream,
        &cfg.api_key,
        Method::POST,
        "/v1/load",
        Some(json!({ "model": model_id })),
    )
    .await;

    match load_res {
        Ok(v) => Ok(json!({ "ok": true, "mode": "api", "response": v })),
        Err(err) => {
            let low = err.to_ascii_lowercase();
            // Do NOT restart engine if engine explicitly reported out of VRAM / max-context too large
            if low.contains("out of device memory") || low.contains("max-context") {
                return Err(err);
            }
            if !cfg.is_local_mode() {
                return Err(err);
            }
            // Fallback: move model to boot position and restart local engine cleanly
            let cfg_boot = cfg.clone();
            let mid_boot = model_id.clone();
            let boot_res = tokio::task::spawn_blocking(move || set_boot_model(&cfg_boot, &mid_boot))
                .await
                .map_err(|e| e.to_string())?;
            if boot_res.is_err() {
                return Err(err);
            }

            let eng = state.engine.clone();
            let app_c = app.clone();
            let cfg_r = cfg.clone();
            tokio::task::spawn_blocking(move || {
                let _ = eng.stop(&app_c, &cfg_r);
                std::thread::sleep(std::time::Duration::from_millis(800));
                eng.start(&app_c, &cfg_r)
            })
            .await
            .map_err(|e| e.to_string())??;

            Ok(json!({ "ok": true, "mode": "restart", "note": err }))
        }
    }
}

#[tauri::command]
async fn model_set_boot(model_id: String, state: State<'_, AppState>) -> Result<String, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || set_boot_model(&cfg, &model_id))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn engine_discover(state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || {
        let disc = auto_discover_engine();
        let versions = scan_engine_versions(&cfg);
        let port = extract_port(&cfg.upstream).unwrap_or(8080);
        let port_pid = probe_port_pid(port);
        let local_ver = active_engine_version(&cfg);
        json!({
            "discovered": disc,
            "versions": versions,
            "port_pid": port_pid,
            "active_version": local_ver,
        })
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn engine_read_config(path: Option<String>, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || {
        let target = path
            .filter(|s| !s.trim().is_empty())
            .or_else(|| (!cfg.engine_config.trim().is_empty()).then(|| cfg.engine_config.clone()))
            .or_else(|| {
                let d = auto_discover_engine();
                (!d.config.is_empty()).then_some(d.config)
            });
        let Some(p) = target else {
            return Ok(json!({ "path": "", "config": Value::Null, "error": "basalt_config.json not found" }));
        };
        match read_json_with_comments(&PathBuf::from(&p)) {
            Ok(val) => Ok(json!({ "path": p, "config": val, "error": "" })),
            Err(e) => Ok(json!({ "path": p, "config": Value::Null, "error": e })),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn engine_save_config(path: String, config_val: Value) -> Result<(), String> {
    tokio::task::spawn_blocking(move || {
        let p = PathBuf::from(&path);
        if p.is_file() {
            let bak = PathBuf::from(format!("{}.bak", p.display()));
            let _ = std::fs::copy(&p, &bak);
        }
        write_engine_config(&p, &config_val)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn delete_engine_ver(path: String, state: State<'_, AppState>) -> Result<(), String> {
    let cfg = state.get_settings();
    let active = resolve_active_engine_dir(&cfg)
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    tokio::task::spawn_blocking(move || delete_engine_version(&path, &active))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn run_engine_doctor(engine_dir: Option<String>, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || run_basalt_doctor(&cfg, engine_dir.as_deref()))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn list_local_models(state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || {
        let files = scan_local_models(&cfg);
        serde_json::to_value(files).unwrap_or_else(|_| json!([]))
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn delete_local_model(path: String) -> Result<(), String> {
    tokio::task::spawn_blocking(move || {
        let p = PathBuf::from(&path);
        if !p.extension().map(|e| e.eq_ignore_ascii_case("basalt")).unwrap_or(false) {
            return Err("Refusing to delete non-.basalt file".to_string());
        }
        std::fs::remove_file(&p).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn engine_plan_memory(
    model_path: String,
    ctx: u64,
    kv_type: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    let hw = state
        .telemetry
        .hw_payload
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let vram_gib = hw
        .as_ref()
        .and_then(|h| h.data.gpus.first())
        .and_then(|g| g.mem_total)
        .map(|b| b as f64 / 1_073_741_824.0)
        .unwrap_or(0.0);
    let ram_gib = hw
        .as_ref()
        .map(|h| h.data.ram_total as f64 / 1_073_741_824.0)
        .unwrap_or(0.0);

    tokio::task::spawn_blocking(move || {
        plan_memory(&PathBuf::from(&model_path), ctx, &kv_type, vram_gib, ram_gib)
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn engine_check_env(state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    let hw = state
        .telemetry
        .hw_payload
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    tokio::task::spawn_blocking(move || {
        let checks = check_environment(&cfg, hw.as_ref().map(|p| &p.data));
        let rec = recommend_params(hw.as_ref().map(|p| &p.data));
        json!({ "checks": checks, "recommend": rec })
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn run_watchdog_cmd(cmd: String) -> Result<String, String> {
    tokio::task::spawn_blocking(move || run_shell_quiet(&cmd))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn reveal_file(path: String) -> Result<(), String> {
    reveal_in_explorer(&path)
}

// ---------------------------------------------------------------- Local Engine Docs

#[tauri::command]
async fn docs_list_local(state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || Value::Array(list_local_docs(&cfg)))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn docs_read_local(path: String, state: State<'_, AppState>) -> Result<String, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || read_local_doc(&cfg, &path))
        .await
        .map_err(|e| e.to_string())?
}

// ---------------------------------------------------------------- Pricing & Savings

#[tauri::command]
fn get_prices() -> PricesDoc {
    load_prices()
}

#[tauri::command]
fn set_prices(doc: PricesDoc) -> Result<Value, String> {
    save_prices(&doc)?;
    let ledger = load_usage_ledger();
    Ok(config::build_savings_summary(&ledger))
}

// ---------------------------------------------------------------- Model Hub & Downloads

#[tauri::command]
async fn search_hub_models(query: String, limit: Option<usize>) -> Result<Value, String> {
    let items = hub_search(&query, limit.unwrap_or(24)).await?;
    Ok(serde_json::to_value(items).unwrap_or_else(|_| json!([])))
}

#[tauri::command]
async fn list_hub_repo_files(repo: String) -> Result<Value, String> {
    let files = hub_repo_files(&repo).await?;
    Ok(serde_json::to_value(files).unwrap_or_else(|_| json!([])))
}

#[tauri::command]
async fn probe_download_sources(repo: String, filename: String) -> Result<Value, String> {
    Ok(Value::Array(probe_sources(&repo, &filename).await))
}

#[tauri::command]
async fn start_model_download(
    id: String,
    repo: String,
    filename: String,
    preferred_source: Option<String>,
    size_hint: Option<u64>,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let cfg = state.get_settings();
    let disc = auto_discover_engine();
    let dest_dir = if !cfg.models_dir.trim().is_empty() {
        PathBuf::from(&cfg.models_dir)
    } else if !disc.models_dir.is_empty() {
        PathBuf::from(&disc.models_dir)
    } else {
        data_dir().join("models")
    };

    let cancel = state.downloads.register(&id).await;
    let id_c = id.clone();
    let pref = preferred_source.unwrap_or_default();
    let hint = size_hint.unwrap_or(0);
    let cfg_c = cfg.clone();

    tauri::async_runtime::spawn(async move {
        if let Ok(saved_path) =
            download_model_file(app.clone(), id_c.clone(), repo, filename.clone(), dest_dir, pref, hint, cancel).await
        {
            let added = tokio::task::spawn_blocking(move || {
                auto_add_model_to_config(&cfg_c, &PathBuf::from(&saved_path)).unwrap_or(false)
            })
            .await
            .unwrap_or(false);
            let _ = app.emit(
                "download-installed",
                json!({ "id": id_c, "filename": filename, "added_to_cfg": added }),
            );
        }
    });
    Ok(())
}

#[tauri::command]
async fn cancel_model_download(id: String, state: State<'_, AppState>) -> Result<(), String> {
    state.downloads.cancel(&id).await;
    state.downloads.remove(&id).await;
    Ok(())
}

// ---------------------------------------------------------------- Updates & Diagnostics

#[tauri::command]
async fn check_updates(engine_local_ver: Option<String>, state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    let status_ver = state
        .telemetry
        .status_data
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .as_ref()
        .and_then(|v| v.get("version").and_then(|s| s.as_str()).map(|s| s.to_string()));
    let snap_ver = state
        .telemetry
        .state_snapshot
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .as_ref()
        .and_then(|v| v.pointer("/engine/version").and_then(|s| s.as_str()).map(|s| s.to_string()));

    let local_eng = engine_local_ver
        .filter(|s| !s.trim().is_empty())
        .or(status_ver)
        .or(snap_ver)
        .or_else(|| {
            let v = active_engine_version(&cfg);
            (!v.is_empty()).then_some(v)
        })
        .unwrap_or_default();

    let (launcher, engine) = tokio::join!(
        check_launcher_update(),
        check_engine_update(&local_eng)
    );
    Ok(json!({ "launcher": launcher, "engine": engine }))
}

#[tauri::command]
async fn download_engine_release(
    release: ReleaseInfo,
    auto_repair: Option<bool>,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    let cfg = state.get_settings();
    let was_running = cfg.is_local_mode()
        && (state.engine.is_alive()
            || *state
                .telemetry
                .connected
                .lock()
                .unwrap_or_else(|e| e.into_inner()));

    if was_running {
        let eng = state.engine.clone();
        let app_stop = app.clone();
        let cfg_stop = cfg.clone();
        let _ = tokio::task::spawn_blocking(move || eng.stop(&app_stop, &cfg_stop)).await;
    }

    let parent = resolve_active_engine_dir(&cfg)
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .or_else(|| {
            (!cfg.engine_cwd.trim().is_empty()).then(|| PathBuf::from(cfg.engine_cwd.trim()))
        });
    let cancel = Arc::new(AtomicBool::new(false));
    {
        let mut g = state.engine_dl_cancel.lock().unwrap_or_else(|e| e.into_inner());
        *g = Some(cancel.clone());
    }
    let installed_res = download_and_install_engine(&app, &release, parent, cancel).await;
    {
        let mut g = state.engine_dl_cancel.lock().unwrap_or_else(|e| e.into_inner());
        *g = None;
    }
    let installed_dir = installed_res?;

    // Automatically repair .venv (uv sync) and CUDA 13 cuBLAS DLLs so the new version can actually start!
    let do_repair = auto_repair.unwrap_or(true);
    let repair_res = if do_repair {
        let cfg_scan = cfg.clone();
        let siblings: Vec<PathBuf> = tokio::task::spawn_blocking(move || {
            scan_engine_versions(&cfg_scan)
                .into_iter()
                .map(|v| PathBuf::from(v.path))
                .collect()
        })
        .await
        .unwrap_or_default();

        repair_engine_environment(&app, &cfg, &PathBuf::from(&installed_dir), &siblings, true)
            .await
            .unwrap_or_else(|e| json!({ "ok": false, "error": e }))
    } else {
        let _ = app.emit(
            "engine-download-progress",
            json!({ "done": 1, "total": 1, "speed": 0, "stage": "done", "state": "done", "path": installed_dir }),
        );
        json!({ "ok": true, "skipped": true })
    };

    let repair_ok = repair_res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);

    // Switch settings.engine_dir to the newly installed engine
    let mut next_cfg = state.get_settings();
    next_cfg.engine_dir = installed_dir.clone();
    let _ = save_settings(&next_cfg);
    {
        let mut g = state.settings.lock().unwrap_or_else(|e| e.into_inner());
        *g = next_cfg.clone();
    }
    let _ = state.settings_tx.send(next_cfg.clone());

    let mut restarted = false;
    if was_running && repair_ok {
        let eng = state.engine.clone();
        let app_start = app.clone();
        if let Ok(Ok(_)) = tokio::task::spawn_blocking(move || eng.start(&app_start, &next_cfg)).await {
            restarted = true;
        }
    }

    Ok(json!({
        "path": installed_dir,
        "repair": repair_res,
        "restarted": restarted,
        "was_running": was_running,
    }))
}

#[tauri::command]
async fn repair_engine_env(
    path: String,
    switch_after: Option<bool>,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    let cfg = state.get_settings();
    let cfg_scan = cfg.clone();
    let siblings: Vec<PathBuf> = tokio::task::spawn_blocking(move || {
        scan_engine_versions(&cfg_scan)
            .into_iter()
            .map(|v| PathBuf::from(v.path))
            .collect()
    })
    .await
    .unwrap_or_default();

    let res = repair_engine_environment(&app, &cfg, &PathBuf::from(&path), &siblings, false).await?;
    let ok = res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
    if switch_after.unwrap_or(false) && ok {
        let mut next_cfg = state.get_settings();
        next_cfg.engine_dir = path.clone();
        let _ = save_settings(&next_cfg);
        {
            let mut g = state.settings.lock().unwrap_or_else(|e| e.into_inner());
            *g = next_cfg.clone();
        }
        let _ = state.settings_tx.send(next_cfg);
    }
    Ok(res)
}

#[tauri::command]
fn cancel_engine_download(state: State<'_, AppState>) {
    if let Some(flag) = state
        .engine_dl_cancel
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .as_ref()
    {
        flag.store(true, Ordering::SeqCst);
    }
}

#[tauri::command]
async fn download_update_launcher(
    release: ReleaseInfo,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let path = download_launcher_update(&app, &release).await?;
    let mut cfg = state.get_settings();
    cfg.pending_update = path.clone();
    cfg.pending_version = release.tag;
    let _ = save_settings(&cfg);
    {
        let mut g = state.settings.lock().unwrap_or_else(|e| e.into_inner());
        *g = cfg;
    }
    Ok(path)
}

#[tauri::command]
fn install_update_and_restart(new_exe_path: String, app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    if !is_valid_windows_exe(Path::new(&new_exe_path)) {
        let mut cfg = state.get_settings();
        if !cfg.pending_update.is_empty() || !cfg.pending_version.is_empty() {
            cfg.pending_update.clear();
            cfg.pending_version.clear();
            let _ = save_settings(&cfg);
            if let Ok(mut g) = state.settings.lock() {
                *g = cfg.clone();
            }
            let _ = state.settings_tx.send(cfg);
        }
        return Err("更新文件不存在或已损坏，请重新下载".to_string());
    }
    let settings = state.get_settings();
    if state.engine.is_alive() {
        let _ = state.engine.stop(&app, &settings);
    }
    apply_launcher_update_and_restart(&new_exe_path)?;
    app.exit(0);
    Ok(())
}

#[tauri::command]
fn export_diagnostics(state: State<'_, AppState>) -> Result<String, String> {
    let boot = get_bootstrap(state);
    let out_path = data_dir().join(format!(
        "basalt-diagnostics-{}.json",
        chrono::Local::now().format("%Y%m%d-%H%M%S")
    ));
    config::atomic_write_json(&out_path, &boot)?;
    Ok(out_path.to_string_lossy().to_string())
}

// ---------------------------------------------------------------- Tauri Entry Point

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    cleanup_old_exe();
    let mut initial_settings = load_settings();
    if sanitize_pending_update(&mut initial_settings) {
        let _ = save_settings(&initial_settings);
    }
    let (settings_tx, settings_rx) = watch::channel(initial_settings.clone());
    let telemetry = Arc::new(SharedTelemetry::new());
    let engine_mgr = Arc::new(EngineManager::new());

    let app_state = AppState {
        settings: Mutex::new(initial_settings),
        settings_tx,
        telemetry: telemetry.clone(),
        engine: engine_mgr.clone(),
        http_client: build_direct_client(20),
        stream_client: build_stream_client(),
        chat_aborts: ChatAborts::default(),
        downloads: DownloadManager::default(),
        engine_dl_cancel: Mutex::new(None),
    };

    let mut builder = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init());

    #[cfg(not(any(target_os = "android", target_os = "ios")))]
    {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.show();
                let _ = win.unminimize();
                let _ = win.set_focus();
            }
        }));
    }

    builder
        .manage(app_state)
        .setup(move |app| {
            let show_i = MenuItem::with_id(app, "show", "Show Basalt Launcher", true, None::<&str>)?;
            let quit_i = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_i, &quit_i])?;

            let mut tray = TrayIconBuilder::with_id("basalt-tray")
                .menu(&menu)
                .tooltip(format!("Basalt Launcher {APP_VERSION}"))
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                    "quit" => {
                        let st = app.state::<AppState>();
                        let cfg = st.get_settings();
                        if st.engine.is_alive() {
                            let _ = st.engine.stop(app, &cfg);
                        }
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            let _ = tray.build(app);

            let init_scale = app.state::<AppState>().get_settings().ui_scale;
            if (init_scale - 1.0).abs() > 0.001 {
                apply_window_zoom(app.handle(), init_scale);
            }

            spawn_background_workers(app.handle().clone(), settings_rx, telemetry, engine_mgr);
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let app = window.app_handle();
                let st = app.state::<AppState>();
                let cfg = st.get_settings();
                let owned_alive = st.engine.is_alive();
                if owned_alive {
                    match cfg.close_action.as_str() {
                        "hide" => {
                            api.prevent_close();
                            let _ = window.hide();
                        }
                        "exit" => {
                            let _ = st.engine.stop(app, &cfg);
                        }
                        _ => {
                            api.prevent_close();
                            let _ = app.emit("window-close-requested", json!({ "engine_alive": true }));
                        }
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_bootstrap,
            update_settings,
            set_ui_zoom,
            toggle_autostart,
            perform_window_close,
            api_get,
            api_post,
            api_delete,
            api_get_text,
            chat_stream_start,
            chat_stream_abort,
            engine_start,
            engine_stop,
            model_switch,
            model_set_boot,
            engine_discover,
            engine_read_config,
            engine_save_config,
            delete_engine_ver,
            run_engine_doctor,
            list_local_models,
            delete_local_model,
            engine_plan_memory,
            engine_check_env,
            run_watchdog_cmd,
            reveal_file,
            docs_list_local,
            docs_read_local,
            get_prices,
            set_prices,
            search_hub_models,
            list_hub_repo_files,
            probe_download_sources,
            start_model_download,
            cancel_model_download,
            check_updates,
            download_engine_release,
            repair_engine_env,
            cancel_engine_download,
            download_update_launcher,
            install_update_and_restart,
            export_diagnostics,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Basalt Launcher");
}
