use chrono::{Duration, Local, TimeZone};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

pub const APP_VERSION: &str = "2.1.4";
pub const LAUNCHER_REPO: &str = "YJLLLLLL/basalt-launcher";
pub const ENGINE_REPO: &str = "jesdga95/basalt";
pub const SLOTS_MIN: u32 = 1;
pub const SLOTS_MAX: u32 = 64;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub upstream: String,
    pub api_key: String,
    pub lang: String,
    pub slots: u32,
    pub models: Vec<String>,
    pub bench: Option<Value>,
    pub engine_cmd: String,
    pub engine_cwd: String,
    pub engine_dir: String,
    pub engine_stop_cmd: String,
    pub engine_config: String,
    pub models_dir: String,
    pub watchdog_stop_cmd: String,
    pub watchdog_start_cmd: String,
    pub close_action: String,
    pub theme: String,
    pub ui_scale: f64,
    pub autostart: bool,
    pub auto_model: String,
    pub auto_check_update: bool,
    pub skip_version: String,
    pub pending_update: String,
    pub pending_version: String,
    pub hub_source: String,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            upstream: "http://127.0.0.1:8080".to_string(),
            api_key: String::new(),
            lang: "zh".to_string(),
            slots: 3,
            models: Vec::new(),
            bench: None,
            engine_cmd: String::new(),
            engine_cwd: String::new(),
            engine_dir: String::new(),
            engine_stop_cmd: String::new(),
            engine_config: String::new(),
            models_dir: String::new(),
            watchdog_stop_cmd: String::new(),
            watchdog_start_cmd: String::new(),
            close_action: "ask".to_string(),
            theme: "light".to_string(),
            ui_scale: 1.0,
            autostart: false,
            auto_model: String::new(),
            auto_check_update: true,
            skip_version: String::new(),
            pending_update: String::new(),
            pending_version: String::new(),
            hub_source: "auto".to_string(),
        }
    }
}

impl Settings {
    pub fn sanitize(&mut self) {
        if self.upstream.trim().is_empty() {
            self.upstream = "http://127.0.0.1:8080".to_string();
        } else {
            self.upstream = self.upstream.trim().trim_end_matches('/').to_string();
        }
        self.slots = self.slots.clamp(SLOTS_MIN, SLOTS_MAX);
        if self.lang != "zh" && self.lang != "en" {
            self.lang = "zh".to_string();
        }
        if !matches!(self.close_action.as_str(), "ask" | "exit" | "hide") {
            self.close_action = "ask".to_string();
        }
        if self.theme != "light" && self.theme != "dark" {
            self.theme = "light".to_string();
        }
        if !self.ui_scale.is_finite() || self.ui_scale < 0.75 || self.ui_scale > 2.5 {
            self.ui_scale = 1.0;
        }
        if !matches!(
            self.hub_source.as_str(),
            "auto" | "msapi" | "ms" | "hf-mirror" | "hf"
        ) {
            self.hub_source = "auto".to_string();
        }
    }

    pub fn is_local_mode(&self) -> bool {
        if !self.engine_cmd.trim().is_empty()
            || !self.engine_config.trim().is_empty()
            || !self.engine_dir.trim().is_empty()
        {
            return true;
        }
        is_loopback_url(&self.upstream)
    }
}

pub fn is_loopback_url(url: &str) -> bool {
    let stripped = url
        .trim()
        .strip_prefix("http://")
        .or_else(|| url.trim().strip_prefix("https://"))
        .unwrap_or(url.trim());
    let host_port = stripped.split('/').next().unwrap_or("");
    let host = if host_port.starts_with('[') {
        host_port
            .split(']')
            .next()
            .unwrap_or("")
            .trim_start_matches('[')
    } else {
        host_port.split(':').next().unwrap_or("")
    };
    let h = host.to_ascii_lowercase();
    h == "127.0.0.1" || h == "localhost" || h == "::1" || h == "0.0.0.0" || h.is_empty()
}

pub fn app_home_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            return dir.to_path_buf();
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn dir_writable(dir: &Path) -> bool {
    if fs::create_dir_all(dir).is_err() {
        return false;
    }
    let probe = dir.join(".basalt_write_test");
    if fs::write(&probe, b"ok").is_ok() {
        let _ = fs::remove_file(&probe);
        true
    } else {
        false
    }
}

pub fn data_dir() -> PathBuf {
    let beside = app_home_dir().join("basalt-launcher-data");
    if dir_writable(&beside) {
        return beside;
    }
    if let Some(local) = dirs::data_local_dir() {
        let fallback = local.join("basalt-launcher-data");
        if dir_writable(&fallback) {
            return fallback;
        }
    }
    let home = dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".basalt-launcher-data");
    let _ = fs::create_dir_all(&home);
    home
}

pub fn config_file_path() -> PathBuf {
    data_dir().join("basalt-launcher.json")
}

pub fn prices_file_path() -> PathBuf {
    data_dir().join("basalt-prices.json")
}

pub fn usage_daily_path() -> PathBuf {
    data_dir().join("basalt-usage-daily.json")
}

pub fn atomic_write_json<T: Serialize>(path: &Path, val: &T) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("json.tmp");
    let data = serde_json::to_string_pretty(val).map_err(|e| e.to_string())?;
    fs::write(&tmp, data).map_err(|e| e.to_string())?;
    fs::rename(&tmp, path).or_else(|_| {
        let _ = fs::copy(&tmp, path);
        let _ = fs::remove_file(&tmp);
        Ok::<(), std::io::Error>(())
    }).map_err(|e| e.to_string())
}

pub fn migrate_legacy_data() {
    let dd = data_dir();
    let Some(home) = dirs::home_dir() else {
        return;
    };
    let pairs = [
        (home.join(".basalt-launcher.json"), dd.join("basalt-launcher.json")),
        (app_home_dir().join("basalt-launcher.json"), dd.join("basalt-launcher.json")),
        (home.join(".basalt-prices.json"), dd.join("basalt-prices.json")),
        (home.join(".basalt-usage-daily.json"), dd.join("basalt-usage-daily.json")),
    ];
    for (src, dst) in pairs {
        if src != dst && src.is_file() && !dst.is_file() {
            if let Ok(raw) = fs::read(&src) {
                let _ = fs::write(&dst, raw);
            }
        }
    }
}

pub fn cleanup_old_exe() {
    if let Ok(exe) = std::env::current_exe() {
        let old = PathBuf::from(format!("{}.old", exe.display()));
        if old.is_file() {
            let _ = fs::remove_file(old);
        }
    }
}

pub fn load_settings() -> Settings {
    migrate_legacy_data();
    let mut best: Option<(usize, Settings)> = None;
    let mut candidates = vec![config_file_path(), app_home_dir().join("basalt-launcher.json")];
    if let Some(home) = dirs::home_dir() {
        candidates.push(home.join(".basalt-launcher.json"));
    }

    for path in candidates {
        if !path.is_file() {
            continue;
        }
        if let Ok(raw) = fs::read_to_string(&path) {
            if let Ok(parsed) = serde_json::from_str::<Settings>(&raw) {
                let score = [
                    !parsed.upstream.is_empty(),
                    !parsed.api_key.is_empty(),
                    !parsed.engine_cwd.is_empty(),
                    !parsed.engine_config.is_empty(),
                ]
                .iter()
                .filter(|&&b| b)
                .count();
                if best.as_ref().map(|(s, _)| score > *s).unwrap_or(true) {
                    best = Some((score, parsed));
                }
            }
        }
    }

    let mut settings = best.map(|(_, s)| s).unwrap_or_default();

    // Environment overrides
    if let Ok(v) = std::env::var("BASALT_UPSTREAM") {
        if !v.trim().is_empty() {
            settings.upstream = v;
        }
    }
    if let Ok(v) = std::env::var("BASALT_API_KEY") {
        if !v.trim().is_empty() {
            settings.api_key = v;
        }
    }
    if let Ok(v) = std::env::var("BASALT_LANG") {
        if !v.trim().is_empty() {
            settings.lang = v;
        }
    }
    if let Ok(v) = std::env::var("BASALT_SLOTS") {
        if let Ok(n) = v.trim().parse::<u32>() {
            settings.slots = n;
        }
    }
    if let Ok(v) = std::env::var("BASALT_ENGINE_CONFIG") {
        if !v.trim().is_empty() {
            settings.engine_config = v;
        }
    }
    if let Ok(v) = std::env::var("BASALT_MODELS_DIR") {
        if !v.trim().is_empty() {
            settings.models_dir = v;
        }
    }

    settings.sanitize();
    settings
}

pub fn save_settings(settings: &Settings) -> Result<(), String> {
    atomic_write_json(&config_file_path(), settings)
}

// ---------------------------------------------------------------- Pricing & Savings Ledger

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct PriceRate {
    #[serde(rename = "in")]
    pub input: f64,
    pub out: f64,
    pub cache_hit: f64,
}

impl Default for PriceRate {
    fn default() -> Self {
        Self {
            input: 1.0,
            out: 4.0,
            cache_hit: 0.02,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct PricesDoc {
    #[serde(rename = "_note", default)]
    pub note: String,
    pub default: PriceRate,
    pub models: HashMap<String, PriceRate>,
}

impl Default for PricesDoc {
    fn default() -> Self {
        let mut models = HashMap::new();
        models.insert("deepseek-flash".into(), PriceRate { input: 1.0, out: 4.0, cache_hit: 0.02 });
        models.insert("deepseek-v4-pro".into(), PriceRate { input: 4.5, out: 13.5, cache_hit: 0.15 });
        models.insert("deepseek-v4-flash".into(), PriceRate { input: 0.22, out: 0.66, cache_hit: 0.007 });
        models.insert("claude-sonnet".into(), PriceRate { input: 21.0, out: 105.0, cache_hit: 2.1 });
        models.insert("claude-opus".into(), PriceRate { input: 105.0, out: 525.0, cache_hit: 10.5 });
        models.insert("gpt-5".into(), PriceRate { input: 9.0, out: 72.0, cache_hit: 0.9 });
        models.insert("glm-5".into(), PriceRate { input: 0.5, out: 2.0, cache_hit: 0.1 });
        models.insert("kimi-k2".into(), PriceRate { input: 1.0, out: 4.0, cache_hit: 0.1 });
        models.insert("minimax".into(), PriceRate { input: 1.0, out: 4.0, cache_hit: 0.1 });
        Self {
            note: "元/百万 token，官方定价快照；可在服务页省钱统计里修改".into(),
            default: PriceRate { input: 1.0, out: 4.0, cache_hit: 0.02 },
            models,
        }
    }
}

pub fn load_prices() -> PricesDoc {
    let p = prices_file_path();
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(doc) = serde_json::from_str::<PricesDoc>(&raw) {
            return doc;
        }
    }
    PricesDoc::default()
}

pub fn save_prices(doc: &PricesDoc) -> Result<(), String> {
    atomic_write_json(&prices_file_path(), doc)
}

pub fn price_for<'a>(doc: &'a PricesDoc, model: &str) -> &'a PriceRate {
    let low = model.trim().to_ascii_lowercase();
    if let Some(r) = doc.models.get(&low) {
        return r;
    }
    for (k, r) in &doc.models {
        let kl = k.to_ascii_lowercase();
        if !kl.is_empty() && (low.contains(&kl) || kl.contains(&low)) {
            return r;
        }
    }
    &doc.default
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct DailyEntry {
    pub in_tok: u64,
    pub out_tok: u64,
    pub cache_tok: u64,
    pub reqs: u64,
    pub cost_yuan: f64,
    #[serde(default)]
    pub seen_ids: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct ArchivedTotals {
    pub in_tok: u64,
    pub out_tok: u64,
    pub cache_tok: u64,
    pub reqs: u64,
    pub cost_yuan: f64,
    pub days: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct UsageLedger {
    pub days: HashMap<String, DailyEntry>,
    #[serde(default)]
    pub archived: ArchivedTotals,
}

fn val_to_u64(v: &Value) -> Option<u64> {
    v.as_u64()
        .or_else(|| v.as_i64().map(|n| n.max(0) as u64))
        .or_else(|| v.as_f64().filter(|f| f.is_finite()).map(|f| f.max(0.0) as u64))
}

fn val_to_f64(v: &Value) -> Option<f64> {
    v.as_f64().filter(|f| f.is_finite())
}

/// Parses v2.1.3+ (`archived` + `days`), v2.0.0 (`in_tok`/`out_tok`/`cache_tok`/`cost_yuan`),
/// and legacy v1.3.x (`tokens`/`money`/`reqs`) `basalt-usage-daily.json` files without dropping history.
pub fn parse_usage_ledger(raw: &str) -> UsageLedger {
    let Ok(val) = serde_json::from_str::<Value>(raw) else {
        return UsageLedger::default();
    };
    let Some(root) = val.as_object() else {
        return UsageLedger::default();
    };

    let archived = root
        .get("archived")
        .and_then(|v| v.as_object())
        .map(|obj| ArchivedTotals {
            in_tok: obj.get("in_tok").and_then(val_to_u64).unwrap_or(0),
            out_tok: obj.get("out_tok").and_then(val_to_u64).unwrap_or(0),
            cache_tok: obj.get("cache_tok").and_then(val_to_u64).unwrap_or(0),
            reqs: obj.get("reqs").and_then(val_to_u64).unwrap_or(0),
            cost_yuan: obj.get("cost_yuan").and_then(val_to_f64).unwrap_or(0.0),
            days: obj.get("days").and_then(val_to_u64).unwrap_or(0),
        })
        .unwrap_or_default();

    let has_days_wrapper = root.get("days").and_then(|v| v.as_object()).is_some();
    let days_obj = root
        .get("days")
        .and_then(|v| v.as_object())
        .unwrap_or(root);

    let mut days = HashMap::new();
    for (k, v) in days_obj {
        if !has_days_wrapper && k == "archived" {
            continue;
        }
        let Some(obj) = v.as_object() else {
            continue;
        };
        let has_split_tok = obj.contains_key("in_tok") || obj.contains_key("out_tok");
        let legacy_tokens = obj.get("tokens").and_then(val_to_u64).unwrap_or(0);
        let in_tok = if has_split_tok {
            obj.get("in_tok").and_then(val_to_u64).unwrap_or(0)
        } else {
            legacy_tokens
        };
        let out_tok = obj.get("out_tok").and_then(val_to_u64).unwrap_or(0);
        let cache_tok = obj.get("cache_tok").and_then(val_to_u64).unwrap_or(0);
        let reqs = obj.get("reqs").and_then(val_to_u64).unwrap_or(0);
        let cost_yuan = obj
            .get("cost_yuan")
            .and_then(val_to_f64)
            .or_else(|| obj.get("money").and_then(val_to_f64))
            .unwrap_or(0.0);
        let seen_ids = obj
            .get("seen_ids")
            .and_then(|x| x.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|s| s.as_str().map(|t| t.to_string()))
                    .collect()
            })
            .unwrap_or_default();

        let day_key = obj
            .get("day")
            .and_then(|x| x.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(k)
            .to_string();

        days.insert(
            day_key,
            DailyEntry {
                in_tok,
                out_tok,
                cache_tok,
                reqs,
                cost_yuan,
                seen_ids,
            },
        );
    }

    UsageLedger { days, archived }
}

pub fn load_usage_ledger() -> UsageLedger {
    let p = usage_daily_path();
    if let Ok(raw) = fs::read_to_string(&p) {
        return parse_usage_ledger(&raw);
    }
    UsageLedger::default()
}

pub fn archive_overflow_days(ledger: &mut UsageLedger, max_days: usize) {
    if ledger.days.len() <= max_days {
        return;
    }
    let mut keys: Vec<String> = ledger.days.keys().cloned().collect();
    keys.sort();
    let drop_n = keys.len().saturating_sub(max_days);
    for k in keys.into_iter().take(drop_n) {
        if let Some(old) = ledger.days.remove(&k) {
            ledger.archived.in_tok = ledger.archived.in_tok.saturating_add(old.in_tok);
            ledger.archived.out_tok = ledger.archived.out_tok.saturating_add(old.out_tok);
            ledger.archived.cache_tok = ledger.archived.cache_tok.saturating_add(old.cache_tok);
            ledger.archived.reqs = ledger.archived.reqs.saturating_add(old.reqs);
            ledger.archived.cost_yuan += old.cost_yuan;
            if old.reqs > 0 || old.in_tok > 0 || old.out_tok > 0 {
                ledger.archived.days = ledger.archived.days.saturating_add(1);
            }
        }
    }
}

pub fn merge_monitor_requests(requests: &[Value]) -> Value {
    let prices = load_prices();
    let mut ledger = load_usage_ledger();
    let mut dirty = false;

    for r in requests {
        let id = r
            .get("id")
            .and_then(|v| v.as_str().map(|s| s.to_string()).or_else(|| v.as_i64().map(|n| n.to_string())))
            .unwrap_or_default();
        if id.is_empty() {
            continue;
        }
        let state = r.get("state").and_then(|v| v.as_str()).unwrap_or("");
        if state == "running" || state == "queued" {
            continue;
        }
        let ts = r
            .get("started_at")
            .or_else(|| r.get("finished_at"))
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let day = if ts > 1_000_000_000.0 {
            Local
                .timestamp_opt(ts as i64, 0)
                .single()
                .map(|dt| dt.format("%Y-%m-%d").to_string())
                .unwrap_or_else(|| Local::now().format("%Y-%m-%d").to_string())
        } else {
            Local::now().format("%Y-%m-%d").to_string()
        };

        let entry = ledger.days.entry(day).or_default();
        if entry.seen_ids.contains(&id) {
            continue;
        }

        let u = r.get("usage");
        let t = r.get("timings");
        let prompt = u
            .and_then(|x| x.get("prompt_tokens").or_else(|| x.get("input_tokens")))
            .or_else(|| t.and_then(|x| x.get("prompt_n")))
            .and_then(|v| v.as_u64())
            .unwrap_or(0);
        let cached = t
            .and_then(|x| x.get("cache_n"))
            .or_else(|| u.and_then(|x| x.get("prompt_tokens_details")).and_then(|x| x.get("cached_tokens")))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
            .min(prompt);
        let out_tok = u
            .and_then(|x| x.get("completion_tokens").or_else(|| x.get("output_tokens")))
            .or_else(|| t.and_then(|x| x.get("predicted_n")))
            .and_then(|v| v.as_u64())
            .unwrap_or(0);

        if prompt == 0 && out_tok == 0 {
            continue;
        }

        let model = r.get("model").and_then(|v| v.as_str()).unwrap_or("");
        let rate = price_for(&prices, model);
        let uncached = prompt.saturating_sub(cached);
        let cost = (uncached as f64 * rate.input
            + cached as f64 * rate.cache_hit
            + out_tok as f64 * rate.out)
            / 1_000_000.0;

        entry.in_tok += prompt;
        entry.out_tok += out_tok;
        entry.cache_tok += cached;
        entry.reqs += 1;
        entry.cost_yuan += cost;
        entry.seen_ids.push(id);
        if entry.seen_ids.len() > 2000 {
            let drain = entry.seen_ids.len() - 1000;
            entry.seen_ids.drain(0..drain);
        }
        dirty = true;
    }

    if dirty {
        // Keep only the most recent 60 days inline, rolling older days into `archived` so all-time totals never shrink
        archive_overflow_days(&mut ledger, 60);
        let _ = atomic_write_json(&usage_daily_path(), &ledger);
    }

    build_savings_summary(&ledger)
}

pub fn build_savings_summary(ledger: &UsageLedger) -> Value {
    let today = Local::now().date_naive();
    let mut series = Vec::with_capacity(7);
    let mut week_cost = 0.0;
    let mut week_reqs = 0u64;
    let mut week_in = 0u64;
    let mut week_out = 0u64;
    let mut week_cache = 0u64;

    for offset in (0..7).rev() {
        let d = today - Duration::days(offset);
        let key = d.format("%Y-%m-%d").to_string();
        let label = d.format("%m-%d").to_string();
        let ent = ledger.days.get(&key);
        let cost = ent.map(|e| e.cost_yuan).unwrap_or(0.0);
        let reqs = ent.map(|e| e.reqs).unwrap_or(0);
        let in_t = ent.map(|e| e.in_tok).unwrap_or(0);
        let out_t = ent.map(|e| e.out_tok).unwrap_or(0);
        let cache_t = ent.map(|e| e.cache_tok).unwrap_or(0);
        week_cost += cost;
        week_reqs = week_reqs.saturating_add(reqs);
        week_in = week_in.saturating_add(in_t);
        week_out = week_out.saturating_add(out_t);
        week_cache = week_cache.saturating_add(cache_t);
        series.push(json!({
            "date": key,
            "label": label,
            "cost": (cost * 1000.0).round() / 1000.0,
            "reqs": reqs,
            "in_tok": in_t,
            "out_tok": out_t,
        }));
    }

    let mut total_cost = ledger.archived.cost_yuan;
    let mut total_reqs = ledger.archived.reqs;
    let mut total_in = ledger.archived.in_tok;
    let mut total_out = ledger.archived.out_tok;
    let mut total_cache = ledger.archived.cache_tok;
    let mut total_days = ledger.archived.days;

    for ent in ledger.days.values() {
        total_cost += ent.cost_yuan;
        total_reqs = total_reqs.saturating_add(ent.reqs);
        total_in = total_in.saturating_add(ent.in_tok);
        total_out = total_out.saturating_add(ent.out_tok);
        total_cache = total_cache.saturating_add(ent.cache_tok);
        if ent.reqs > 0 || ent.in_tok > 0 || ent.out_tok > 0 {
            total_days = total_days.saturating_add(1);
        }
    }

    let week_tokens = week_in.saturating_add(week_out);
    let total_tokens = total_in.saturating_add(total_out);

    let today_key = today.format("%Y-%m-%d").to_string();
    let today_ent = ledger.days.get(&today_key);
    json!({
        "today_cost": today_ent.map(|e| (e.cost_yuan * 1000.0).round() / 1000.0).unwrap_or(0.0),
        "today_reqs": today_ent.map(|e| e.reqs).unwrap_or(0),
        "today_in": today_ent.map(|e| e.in_tok).unwrap_or(0),
        "today_out": today_ent.map(|e| e.out_tok).unwrap_or(0),
        "today_cache": today_ent.map(|e| e.cache_tok).unwrap_or(0),
        "week_cost": (week_cost * 1000.0).round() / 1000.0,
        "week_reqs": week_reqs,
        "week_in": week_in,
        "week_out": week_out,
        "week_cache": week_cache,
        "week_tokens": week_tokens,
        "total_cost": (total_cost * 1000.0).round() / 1000.0,
        "total_reqs": total_reqs,
        "total_in": total_in,
        "total_out": total_out,
        "total_cache": total_cache,
        "total_tokens": total_tokens,
        "total_days": total_days,
        "days": series,
    })
}

// ---------------------------------------------------------------- Windows Autostart

#[cfg(windows)]
pub fn set_autostart(on: bool) -> Result<(), String> {
    use winreg::enums::*;
    use winreg::RegKey;
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let (key, _) = hkcu
        .create_subkey(r"Software\Microsoft\Windows\CurrentVersion\Run")
        .map_err(|e| e.to_string())?;
    if on {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let val = format!("\"{}\"", exe.display());
        key.set_value("BasaltLauncher", &val)
            .map_err(|e| e.to_string())?;
    } else {
        let _ = key.delete_value("BasaltLauncher");
    }
    Ok(())
}

#[cfg(not(windows))]
pub fn set_autostart(_on: bool) -> Result<(), String> {
    Ok(())
}

#[cfg(windows)]
pub fn get_autostart() -> bool {
    use winreg::enums::*;
    use winreg::RegKey;
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    if let Ok(key) = hkcu.open_subkey(r"Software\Microsoft\Windows\CurrentVersion\Run") {
        let val: Result<String, _> = key.get_value("BasaltLauncher");
        return val.map(|s| !s.is_empty()).unwrap_or(false);
    }
    false
}

#[cfg(not(windows))]
pub fn get_autostart() -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_legacy_v136_usage_ledger() {
        let raw = r#"{
            "days": {
                "2026-12-26": { "day": "2026-12-26", "money": 8.75, "tokens": 420000, "reqs": 19 },
                "2026-12-27": { "in_tok": 100000, "out_tok": 25000, "cache_tok": 30000, "reqs": 7, "cost_yuan": 1.25, "seen_ids": ["r1"] }
            }
        }"#;
        let ledger = parse_usage_ledger(raw);
        let d1 = ledger.days.get("2026-12-26").expect("v1.3.6 day preserved");
        assert_eq!(d1.reqs, 19);
        assert_eq!(d1.in_tok + d1.out_tok, 420000);
        assert!((d1.cost_yuan - 8.75).abs() < 1e-9);

        let d2 = ledger.days.get("2026-12-27").expect("v2.0.0 day preserved");
        assert_eq!(d2.in_tok, 100000);
        assert_eq!(d2.out_tok, 25000);
        assert_eq!(d2.cache_tok, 30000);
        assert_eq!(d2.reqs, 7);
        assert!((d2.cost_yuan - 1.25).abs() < 1e-9);
        assert_eq!(d2.seen_ids, vec!["r1".to_string()]);
    }

    #[test]
    fn parses_v136_settings_and_prices() {
        let legacy_cfg = r#"{
            "upstream": "http://127.0.0.1:8080",
            "api_key": "sk-test",
            "lang": "zh",
            "slots": 4,
            "models": ["qwen3-235b"],
            "bench": null,
            "engine_dir": "D:\\Basalt\\basalt-v0.11.0",
            "close_action": "hide",
            "theme": "dark",
            "ui_scale": 1.1,
            "autostart": true,
            "auto_model": "qwen3",
            "auto_check_update": true,
            "skip_version": "v1.3.7",
            "pending_update": "D:\\Basalt\\basalt-launcher-data\\updates\\basalt-launcher.exe.new",
            "pending_version": "v2.0.0"
        }"#;
        let mut s: Settings = serde_json::from_str(legacy_cfg).expect("v1.3.6 settings parse");
        s.sanitize();
        assert_eq!(s.api_key, "sk-test");
        assert_eq!(s.engine_dir, r"D:\Basalt\basalt-v0.11.0");
        assert_eq!(s.theme, "dark");
        assert_eq!(s.skip_version, "v1.3.7");

        let legacy_prices = r#"{
            "_note": "custom",
            "default": { "in": 2.0, "out": 6.0 },
            "models": { "qwen": { "in": 0.5, "out": 1.5, "cache_hit": 0.05 } }
        }"#;
        let doc: PricesDoc = serde_json::from_str(legacy_prices).expect("v1.3.6 prices parse");
        assert!((doc.default.input - 2.0).abs() < 1e-9);
        assert!((doc.default.cache_hit - 0.02).abs() < 1e-9);
        assert_eq!(doc.models.len(), 1);
    }

    #[test]
    fn archives_overflow_days_and_builds_all_time_summary() {
        let today = Local::now().date_naive();
        let today_key = today.format("%Y-%m-%d").to_string();
        let two_days_ago = (today - Duration::days(2)).format("%Y-%m-%d").to_string();
        let old_key = (today - Duration::days(90)).format("%Y-%m-%d").to_string();
        let older_key = (today - Duration::days(95)).format("%Y-%m-%d").to_string();

        let raw = format!(
            r#"{{
                "archived": {{ "in_tok": 50000, "out_tok": 10000, "cache_tok": 5000, "reqs": 3, "cost_yuan": 2.5, "days": 2 }},
                "days": {{
                    "{older_key}": {{ "in_tok": 20000, "out_tok": 5000, "cache_tok": 2000, "reqs": 2, "cost_yuan": 1.25 }},
                    "{old_key}": {{ "in_tok": 30000, "out_tok": 8000, "cache_tok": 3000, "reqs": 4, "cost_yuan": 1.75 }},
                    "{two_days_ago}": {{ "in_tok": 100000, "out_tok": 20000, "cache_tok": 40000, "reqs": 10, "cost_yuan": 6.0 }},
                    "{today_key}": {{ "in_tok": 80000, "out_tok": 15000, "cache_tok": 30000, "reqs": 8, "cost_yuan": 4.5 }}
                }}
            }}"#
        );

        let mut ledger = parse_usage_ledger(&raw);
        assert_eq!(ledger.archived.reqs, 3);
        assert_eq!(ledger.archived.days, 2);

        // Roll over to max 2 days: older_key + old_key fold into archived without losing cumulative sums
        archive_overflow_days(&mut ledger, 2);
        assert_eq!(ledger.days.len(), 2);
        assert_eq!(ledger.archived.reqs, 3 + 2 + 4);
        assert_eq!(ledger.archived.days, 2 + 2);
        assert_eq!(ledger.archived.in_tok, 50000 + 20000 + 30000);
        assert_eq!(ledger.archived.out_tok, 10000 + 5000 + 8000);
        assert!((ledger.archived.cost_yuan - 5.5).abs() < 1e-9);

        let sum = build_savings_summary(&ledger);
        assert_eq!(sum["today_reqs"].as_u64(), Some(8));
        assert_eq!(sum["today_in"].as_u64(), Some(80000));
        assert_eq!(sum["today_out"].as_u64(), Some(15000));
        assert_eq!(sum["week_reqs"].as_u64(), Some(18));
        assert_eq!(sum["week_in"].as_u64(), Some(180000));
        assert_eq!(sum["week_out"].as_u64(), Some(35000));
        assert_eq!(sum["week_cache"].as_u64(), Some(70000));
        assert_eq!(sum["total_reqs"].as_u64(), Some(27));
        assert_eq!(sum["total_in"].as_u64(), Some(280000));
        assert_eq!(sum["total_out"].as_u64(), Some(58000));
        assert_eq!(sum["total_cache"].as_u64(), Some(80000));
        assert_eq!(sum["total_tokens"].as_u64(), Some(338000));
        assert_eq!(sum["total_days"].as_u64(), Some(6));
        assert!((sum["total_cost"].as_f64().unwrap() - 16.0).abs() < 1e-6);
    }
}


