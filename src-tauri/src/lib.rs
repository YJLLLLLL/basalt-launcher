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
    auto_discover_engine, check_environment, extract_port, get_lan_ip, plan_memory,
    probe_port_pid, read_json_with_comments, reveal_in_explorer, run_shell_quiet,
    scan_engine_versions, scan_local_models, write_engine_config, EngineManager,
};
use hardware::recommend_params;
use http_proxy::{
    build_direct_client, build_stream_client, run_chat_stream, upstream_get_text,
    upstream_request_json, ChatAborts,
};
use hub::{download_model_file, hub_repo_files, hub_search, probe_sources, DownloadManager};
use reqwest::Method;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use stream::{spawn_background_workers, SharedTelemetry};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tokio::sync::watch;
use updater::{
    apply_launcher_update_and_restart, check_engine_update, check_launcher_update,
    download_launcher_update, ReleaseInfo,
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

#[tauri::command]
fn update_settings(patch: Value, state: State<'_, AppState>) -> Result<Value, String> {
    let mut cur = state.get_settings();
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
    Ok(json!({
        "settings": cur,
        "local_mode": cur.is_local_mode(),
    }))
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
            // Stop launcher-owned engine before exiting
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
async fn engine_discover(state: State<'_, AppState>) -> Result<Value, String> {
    let cfg = state.get_settings();
    tokio::task::spawn_blocking(move || {
        let disc = auto_discover_engine();
        let versions = scan_engine_versions(&cfg);
        let port = extract_port(&cfg.upstream).unwrap_or(8080);
        let port_pid = probe_port_pid(port);
        json!({
            "discovered": disc,
            "versions": versions,
            "port_pid": port_pid,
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
    tokio::task::spawn_blocking(move || write_engine_config(&PathBuf::from(&path), &config_val))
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

    tauri::async_runtime::spawn(async move {
        let _ = download_model_file(app, id_c, repo, filename, dest_dir, pref, hint, cancel).await;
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
async fn check_updates(engine_local_ver: Option<String>) -> Result<Value, String> {
    let launcher = check_launcher_update().await;
    let engine = if let Some(v) = engine_local_ver.filter(|s| !s.trim().is_empty()) {
        Some(check_engine_update(&v).await)
    } else {
        None
    };
    Ok(json!({ "launcher": launcher, "engine": engine }))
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
    let initial_settings = load_settings();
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
            // System Tray Icon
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

            // Launch async background streams & hardware monitor
            spawn_background_workers(app.handle().clone(), settings_rx, telemetry, engine_mgr);

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let app = window.app_handle();
                let st = app.state::<AppState>();
                let cfg = st.get_settings();
                if st.engine.is_alive() {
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
            engine_discover,
            engine_read_config,
            engine_save_config,
            list_local_models,
            delete_local_model,
            engine_plan_memory,
            engine_check_env,
            run_watchdog_cmd,
            reveal_file,
            get_prices,
            set_prices,
            search_hub_models,
            list_hub_repo_files,
            probe_download_sources,
            start_model_download,
            cancel_model_download,
            check_updates,
            download_update_launcher,
            install_update_and_restart,
            export_diagnostics,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Basalt Launcher");
}
