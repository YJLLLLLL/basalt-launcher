use crate::config::{merge_monitor_requests, Settings};
use crate::engine::EngineManager;
use crate::hardware::{HardwarePayload, HardwareSampler};
use crate::http_proxy::{build_direct_client, build_stream_client, join_url, upstream_request_json};
use futures_util::StreamExt;
use reqwest::Method;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};
use tokio::sync::watch;

pub struct SharedTelemetry {
    pub connected: Mutex<bool>,
    pub state_snapshot: Mutex<Option<Value>>,
    pub status_data: Mutex<Option<Value>>,
    pub health_data: Mutex<Option<Value>>,
    pub props_data: Mutex<Option<Value>>,
    pub monitor_data: Mutex<Option<Value>>,
    pub savings_data: Mutex<Value>,
    pub hw_payload: Mutex<Option<HardwarePayload>>,
    pub last_tray_menu_sig: Mutex<String>,
    pub last_tray_tooltip: Mutex<String>,
}

impl SharedTelemetry {
    pub fn new() -> Self {
        let ledger = crate::config::load_usage_ledger();
        Self {
            connected: Mutex::new(false),
            state_snapshot: Mutex::new(None),
            status_data: Mutex::new(None),
            health_data: Mutex::new(None),
            props_data: Mutex::new(None),
            monitor_data: Mutex::new(None),
            savings_data: Mutex::new(crate::config::build_savings_summary(&ledger)),
            hw_payload: Mutex::new(None),
            last_tray_menu_sig: Mutex::new(String::new()),
            last_tray_tooltip: Mutex::new(String::new()),
        }
    }
}

pub fn spawn_background_workers(
    app: AppHandle,
    settings_rx: watch::Receiver<Settings>,
    telemetry: Arc<SharedTelemetry>,
    engine: Arc<EngineManager>,
) {
    // 1. Hardware sampler loop (every 2.0s on blocking pool — NEVER blocks UI)
    {
        let app_c = app.clone();
        let tel = telemetry.clone();
        tauri::async_runtime::spawn(async move {
            let sampler = Arc::new(Mutex::new(HardwareSampler::new()));
            loop {
                let s_clone = sampler.clone();
                if let Ok(payload) = tokio::task::spawn_blocking(move || {
                    let mut guard = s_clone.lock().unwrap_or_else(|e| e.into_inner());
                    guard.sample()
                })
                .await
                {
                    {
                        let mut guard = tel.hw_payload.lock().unwrap_or_else(|e| e.into_inner());
                        *guard = Some(payload.clone());
                    }
                    let _ = app_c.emit("hw-update", &payload);
                }
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    }

    // 2. Engine SSE State Stream (/api/state/stream) with guaranteed trailing-edge flush
    {
        let app_c = app.clone();
        let mut rx = settings_rx.clone();
        let tel = telemetry.clone();
        let eng = engine.clone();
        tauri::async_runtime::spawn(async move {
            let client = build_stream_client();
            loop {
                let cfg = rx.borrow_and_update().clone();
                let url = join_url(&cfg.upstream, "/api/state/stream");
                let mut req = client.get(&url).header("Accept", "text/event-stream");
                if !cfg.api_key.trim().is_empty() {
                    req = req.header("Authorization", format!("Bearer {}", cfg.api_key.trim()));
                }

                let connect_fut = req.send();
                let resp_res = tokio::select! {
                    r = connect_fut => r,
                    _ = rx.changed() => {
                        set_connected(&app_c, &tel, false);
                        continue;
                    }
                };

                match resp_res {
                    Ok(resp) if resp.status().is_success() => {
                        set_connected(&app_c, &tel, true);
                        let mut stream = resp.bytes_stream();
                        let mut buf: Vec<u8> = Vec::new();
                        let mut last_emit = Instant::now() - Duration::from_secs(1);
                        let mut pending: Option<Value> = None;

                        loop {
                            let flush_delay = if pending.is_some() {
                                let elapsed = last_emit.elapsed();
                                if elapsed >= Duration::from_millis(220) {
                                    Duration::from_millis(1)
                                } else {
                                    Duration::from_millis(220) - elapsed
                                }
                            } else {
                                Duration::from_secs(3600)
                            };

                            tokio::select! {
                                item = stream.next() => {
                                    match item {
                                        Some(Ok(bytes)) => {
                                            buf.extend_from_slice(&bytes);
                                            while let Some(pos) = buf.iter().position(|&b| b == b'\n') {
                                                let raw_line: Vec<u8> = buf.drain(..=pos).collect();
                                                let line = String::from_utf8_lossy(&raw_line).trim().to_string();
                                                if let Some(rest) = line.strip_prefix("data:") {
                                                    if let Ok(val) = serde_json::from_str::<Value>(rest.trim()) {
                                                        if has_loaded_model(&val) {
                                                            eng.mark_ready();
                                                        }
                                                        pending = Some(val);
                                                    }
                                                }
                                            }
                                            if pending.is_some() && last_emit.elapsed() >= Duration::from_millis(220) {
                                                if let Some(val) = pending.take() {
                                                    emit_state(&app_c, &tel, val);
                                                    last_emit = Instant::now();
                                                }
                                            }
                                        }
                                        Some(Err(_)) | None => {
                                            if let Some(val) = pending.take() {
                                                emit_state(&app_c, &tel, val);
                                            }
                                            break;
                                        }
                                    }
                                }
                                _ = tokio::time::sleep(flush_delay), if pending.is_some() => {
                                    if let Some(val) = pending.take() {
                                        emit_state(&app_c, &tel, val);
                                        last_emit = Instant::now();
                                    }
                                }
                                _ = rx.changed() => {
                                    break;
                                }
                            }
                        }
                        set_connected(&app_c, &tel, false);
                    }
                    _ => {
                        set_connected(&app_c, &tel, false);
                    }
                }

                tokio::select! {
                    _ = tokio::time::sleep(Duration::from_millis(1500)) => {}
                    _ = rx.changed() => {}
                }
            }
        });
    }

    // 3. Engine SSE Logs Stream (/api/logs/stream)
    {
        let app_c = app.clone();
        let mut rx = settings_rx.clone();
        tauri::async_runtime::spawn(async move {
            let client = build_stream_client();
            let mut last_cursor: Option<String> = None;
            let mut instance_id: Option<String> = None;

            loop {
                let cfg = rx.borrow_and_update().clone();
                let path = match &last_cursor {
                    Some(cur) => format!(
                        "/api/logs/stream?after={}&instance={}",
                        urlencoding::encode(cur),
                        urlencoding::encode(instance_id.as_deref().unwrap_or(""))
                    ),
                    None => "/api/logs/stream".to_string(),
                };
                let url = join_url(&cfg.upstream, &path);
                let mut req = client.get(&url).header("Accept", "text/event-stream");
                if !cfg.api_key.trim().is_empty() {
                    req = req.header("Authorization", format!("Bearer {}", cfg.api_key.trim()));
                }

                let resp_res = tokio::select! {
                    r = req.send() => r,
                    _ = rx.changed() => {
                        last_cursor = None;
                        instance_id = None;
                        let _ = app_c.emit("engine-logs", json!({ "reset": true, "lines": [] }));
                        continue;
                    }
                };

                if let Ok(resp) = resp_res {
                    if resp.status().is_success() {
                        let mut stream = resp.bytes_stream();
                        let mut buf: Vec<u8> = Vec::new();
                        loop {
                            let item = tokio::select! {
                                i = stream.next() => i,
                                _ = rx.changed() => {
                                    last_cursor = None;
                                    instance_id = None;
                                    let _ = app_c.emit("engine-logs", json!({ "reset": true, "lines": [] }));
                                    break;
                                }
                            };
                            match item {
                                Some(Ok(bytes)) => {
                                    buf.extend_from_slice(&bytes);
                                    while let Some(pos) = buf.iter().position(|&b| b == b'\n') {
                                        let raw_line: Vec<u8> = buf.drain(..=pos).collect();
                                        let line = String::from_utf8_lossy(&raw_line).trim().to_string();
                                        if let Some(rest) = line.strip_prefix("data:") {
                                            if let Ok(d) = serde_json::from_str::<Value>(rest.trim()) {
                                                let next_inst = d
                                                    .get("instance_id")
                                                    .and_then(|v| v.as_str())
                                                    .map(|s| s.to_string());
                                                let reset = d.get("reset").and_then(|v| v.as_bool()).unwrap_or(false)
                                                    || (instance_id.is_some() && next_inst.is_some() && instance_id != next_inst);
                                                if reset {
                                                    last_cursor = None;
                                                }
                                                if next_inst.is_some() {
                                                    instance_id = next_inst;
                                                }
                                                if let Some(nxt) = d.get("next") {
                                                    last_cursor = nxt
                                                        .as_str()
                                                        .map(|s| s.to_string())
                                                        .or_else(|| nxt.as_i64().map(|n| n.to_string()));
                                                }
                                                let lines = d.get("lines").cloned().unwrap_or_else(|| json!([]));
                                                let _ = app_c.emit(
                                                    "engine-logs",
                                                    json!({ "reset": reset, "lines": lines }),
                                                );
                                            }
                                        }
                                    }
                                }
                                Some(Err(_)) | None => break,
                            }
                        }
                    }
                }

                tokio::select! {
                    _ = tokio::time::sleep(Duration::from_secs(2)) => {}
                    _ = rx.changed() => {
                        last_cursor = None;
                        instance_id = None;
                    }
                }
            }
        });
    }

    // 4. Service / Health / Props / Monitor poller (every 2.5s)
    {
        let app_c = app.clone();
        let mut rx = settings_rx;
        let tel = telemetry;
        let eng = engine;
        tauri::async_runtime::spawn(async move {
            let client = build_direct_client(3);
            let mut props_fetched_for = String::new();

            loop {
                let cfg = rx.borrow_and_update().clone();
                let connected = *tel.connected.lock().unwrap_or_else(|e| e.into_inner());
                let proc_state = eng.snapshot();

                // Always probe /health lightly if connected or starting, and periodically even if offline
                let should_poll_full = connected
                    || matches!(proc_state.state.as_str(), "starting" | "running" | "ready");

                let hl = if should_poll_full {
                    upstream_request_json(&client, &cfg.upstream, &cfg.api_key, Method::GET, "/health", None)
                        .await
                        .ok()
                } else {
                    None
                };

                if should_poll_full || hl.is_some() {
                    let st = upstream_request_json(&client, &cfg.upstream, &cfg.api_key, Method::GET, "/v1/status", None)
                        .await
                        .ok();
                    let mon = upstream_request_json(&client, &cfg.upstream, &cfg.api_key, Method::GET, "/api/monitor", None)
                        .await
                        .ok();

                    let mut props_out = None;
                    if props_fetched_for != cfg.upstream && (st.is_some() || hl.is_some()) {
                        if let Ok(p) = upstream_request_json(&client, &cfg.upstream, &cfg.api_key, Method::GET, "/props", None).await {
                            props_fetched_for = cfg.upstream.clone();
                            props_out = Some(p);
                        }
                    }

                    let savings = if let Some(ref m) = mon {
                        if let Some(arr) = m.get("requests").and_then(|v| v.as_array()) {
                            let arr_clone = arr.clone();
                            tokio::task::spawn_blocking(move || merge_monitor_requests(&arr_clone))
                                .await
                                .ok()
                        } else {
                            None
                        }
                    } else {
                        None
                    };

                    {
                        let mut g = tel.status_data.lock().unwrap_or_else(|e| e.into_inner());
                        *g = st.clone();
                    }
                    {
                        let mut g = tel.health_data.lock().unwrap_or_else(|e| e.into_inner());
                        *g = hl.clone();
                    }
                    if let Some(ref p) = props_out {
                        let mut g = tel.props_data.lock().unwrap_or_else(|e| e.into_inner());
                        *g = Some(p.clone());
                    }
                    if let Some(ref m) = mon {
                        let mut g = tel.monitor_data.lock().unwrap_or_else(|e| e.into_inner());
                        *g = Some(m.clone());
                    }
                    if let Some(ref sv) = savings {
                        let mut g = tel.savings_data.lock().unwrap_or_else(|e| e.into_inner());
                        *g = sv.clone();
                    }

                    let props_cur = tel.props_data.lock().unwrap_or_else(|e| e.into_inner()).clone();
                    let savings_cur = tel.savings_data.lock().unwrap_or_else(|e| e.into_inner()).clone();

                    let _ = app_c.emit(
                        "service-poll",
                        json!({
                            "status": st,
                            "health": hl,
                            "props": props_cur,
                            "monitor": mon,
                            "savings": savings_cur,
                            "engine_proc": eng.snapshot(),
                        }),
                    );
                } else {
                    let _ = app_c.emit("engine-proc", eng.snapshot());
                }

                crate::sync_tray_state(&app_c);

                tokio::select! {
                    _ = tokio::time::sleep(Duration::from_millis(2500)) => {}
                    _ = rx.changed() => {
                        props_fetched_for.clear();
                    }
                }
            }
        });
    }
}

fn has_loaded_model(val: &Value) -> bool {
    val.get("models")
        .and_then(|m| m.as_array())
        .map(|arr| {
            arr.iter()
                .any(|x| x.pointer("/status/value").and_then(|s| s.as_str()) == Some("loaded"))
        })
        .unwrap_or(false)
}

fn emit_state(app: &AppHandle, tel: &SharedTelemetry, val: Value) {
    {
        let mut g = tel.state_snapshot.lock().unwrap_or_else(|e| e.into_inner());
        *g = Some(val.clone());
    }
    let _ = app.emit("engine-state", &val);
    crate::sync_tray_state(app);
}

fn set_connected(app: &AppHandle, tel: &SharedTelemetry, on: bool) {
    let changed = {
        let mut g = tel.connected.lock().unwrap_or_else(|e| e.into_inner());
        let prev = *g;
        *g = on;
        prev != on
    };
    if changed {
        if !on {
            let mut st = tel.state_snapshot.lock().unwrap_or_else(|e| e.into_inner());
            *st = None;
        }
        let _ = app.emit("connection-state", json!({ "connected": on }));
        crate::sync_tray_state(app);
    }
}
