use futures_util::StreamExt;
use reqwest::{Client, Method};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter};
use tokio::sync::Mutex;

pub fn build_direct_client(timeout_secs: u64) -> Client {
    Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(timeout_secs))
        .user_agent(format!("basalt-launcher/{}", crate::config::APP_VERSION))
        .build()
        .unwrap_or_else(|_| Client::new())
}

pub fn build_stream_client() -> Client {
    Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(5))
        .user_agent(format!("basalt-launcher/{}", crate::config::APP_VERSION))
        .build()
        .unwrap_or_else(|_| Client::new())
}

pub fn join_url(base: &str, path: &str) -> String {
    let b = base.trim().trim_end_matches('/');
    let p = if path.starts_with('/') {
        path.to_string()
    } else {
        format!("/{path}")
    };
    format!("{b}{p}")
}

pub async fn upstream_request_json(
    client: &Client,
    base: &str,
    api_key: &str,
    method: Method,
    path: &str,
    body: Option<Value>,
) -> Result<Value, String> {
    let url = join_url(base, path);
    let mut req = client.request(method, &url);
    if !api_key.trim().is_empty() {
        req = req.header("Authorization", format!("Bearer {}", api_key.trim()));
    }
    if let Some(b) = body {
        req = req.json(&b);
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        // Return structured error body if available
        if let Ok(v) = serde_json::from_str::<Value>(&text) {
            let msg = v
                .get("error")
                .and_then(|e| e.get("message").or(Some(e)))
                .and_then(|m| m.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| text.clone());
            return Err(format!("HTTP {}: {}", status.as_u16(), msg));
        }
        return Err(format!("HTTP {}: {}", status.as_u16(), text.chars().take(300).collect::<String>()));
    }
    if text.trim().is_empty() {
        return Ok(json!({ "ok": true }));
    }
    serde_json::from_str(&text).or_else(|_| Ok(json!({ "text": text })))
}

pub async fn upstream_get_text(
    client: &Client,
    base: &str,
    api_key: &str,
    path: &str,
) -> Result<String, String> {
    let url = join_url(base, path);
    let mut req = client.get(&url);
    if !api_key.trim().is_empty() {
        req = req.header("Authorization", format!("Bearer {}", api_key.trim()));
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!("HTTP {}: {}", status.as_u16(), text.chars().take(300).collect::<String>()));
    }
    Ok(text)
}

#[derive(Default)]
pub struct ChatAborts {
    flags: Mutex<HashMap<String, Arc<AtomicBool>>>,
}

impl ChatAborts {
    pub async fn register(&self, id: &str) -> Arc<AtomicBool> {
        let flag = Arc::new(AtomicBool::new(false));
        self.flags.lock().await.insert(id.to_string(), flag.clone());
        flag
    }

    pub async fn abort(&self, id: &str) {
        if let Some(f) = self.flags.lock().await.get(id) {
            f.store(true, Ordering::SeqCst);
        }
    }

    pub async fn remove(&self, id: &str) {
        self.flags.lock().await.remove(id);
    }
}

pub async fn run_chat_stream(
    app: AppHandle,
    client: Client,
    base: String,
    api_key: String,
    request_id: String,
    body: Value,
    abort_flag: Arc<AtomicBool>,
) {
    let url = join_url(&base, "/v1/chat/completions");
    let mut req = client
        .post(&url)
        .header("Accept", "text/event-stream")
        .json(&body);
    if !api_key.trim().is_empty() {
        req = req.header("Authorization", format!("Bearer {}", api_key.trim()));
    }

    let resp = match req.send().await {
        Ok(r) => r,
        Err(e) => {
            let _ = app.emit(
                "chat-chunk",
                json!({ "id": request_id, "error": e.to_string(), "done": true }),
            );
            return;
        }
    };

    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let text = resp.text().await.unwrap_or_default();
        let _ = app.emit(
            "chat-chunk",
            json!({
                "id": request_id,
                "error": format!("HTTP {code}: {}", text.chars().take(400).collect::<String>()),
                "done": true
            }),
        );
        return;
    }

    let mut stream = resp.bytes_stream();
    let mut buf: Vec<u8> = Vec::new();

    while let Some(item) = stream.next().await {
        if abort_flag.load(Ordering::SeqCst) {
            let _ = app.emit(
                "chat-chunk",
                json!({ "id": request_id, "aborted": true, "done": true }),
            );
            return;
        }
        let chunk = match item {
            Ok(b) => b,
            Err(e) => {
                let _ = app.emit(
                    "chat-chunk",
                    json!({ "id": request_id, "error": e.to_string(), "done": true }),
                );
                return;
            }
        };
        buf.extend_from_slice(&chunk);

        while let Some(pos) = buf.iter().position(|&b| b == b'\n') {
            let raw_line: Vec<u8> = buf.drain(..=pos).collect();
            let line = String::from_utf8_lossy(&raw_line).trim().to_string();

            if !line.starts_with("data:") {
                continue;
            }
            let payload = line.trim_start_matches("data:").trim();
            if payload == "[DONE]" {
                let _ = app.emit("chat-chunk", json!({ "id": request_id, "done": true }));
                return;
            }
            if let Ok(parsed) = serde_json::from_str::<Value>(payload) {
                let _ = app.emit(
                    "chat-chunk",
                    json!({ "id": request_id, "data": parsed, "done": false }),
                );
            }
        }
    }

    let _ = app.emit("chat-chunk", json!({ "id": request_id, "done": true }));
}
