use crate::config::{app_home_dir, Settings};
use crate::hardware::HardwareData;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::net::{TcpListener, UdpSocket};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const GIB: f64 = 1_073_741_824.0;
const BASALT_MAGIC: &[u8; 8] = b"BASALTMF";
const FIXED_PARTS: &[&str] = &[
    "dense",
    "dense_i8",
    "head_i8",
    "hc_fp8",
    "dflash2",
    "mtp/dense",
    "mtp/experts",
];
const TINY_PARTS: &[&str] = &[
    "dense.index",
    "mtp/dense.index",
    "mtp/draft_vocab",
    "experts.layout",
    "tokenizer/merges.txt",
    "tokenizer/token_type.json",
    "tokenizer/tokenizer.json",
    "tokenizer/vocab.json",
];

// ---------------------------------------------------------------- Engine Process Manager

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineProcessState {
    pub state: String, // "idle" | "starting" | "running" | "ready" | "stopping" | "failed"
    pub pid: Option<u32>,
    pub started_at: Option<f64>,
    pub ready_s: Option<f64>,
    pub last_error: String,
    pub last_cmd: String,
    pub port_pid: Option<PortPidInfo>,
}

impl Default for EngineProcessState {
    fn default() -> Self {
        Self {
            state: "idle".to_string(),
            pid: None,
            started_at: None,
            ready_s: None,
            last_error: String::new(),
            last_cmd: String::new(),
            port_pid: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PortPidInfo {
    pub port: u16,
    pub pid: u32,
    pub name: String,
    pub is_engine: bool,
}

pub struct EngineManager {
    pub child: Mutex<Option<Child>>,
    pub status: Mutex<EngineProcessState>,
}

impl EngineManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            status: Mutex::new(EngineProcessState::default()),
        }
    }

    pub fn is_alive(&self) -> bool {
        let mut guard = self.child.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(ch) = guard.as_mut() {
            match ch.try_wait() {
                Ok(None) => return true,
                Ok(Some(_)) | Err(_) => {
                    *guard = None;
                    return false;
                }
            }
        }
        false
    }

    pub fn snapshot(&self) -> EngineProcessState {
        let alive = self.is_alive();
        let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
        if !alive && (st.state == "running" || st.state == "starting") {
            st.pid = None;
            st.state = "idle".to_string();
        }
        st.clone()
    }

    pub fn mark_ready(&self) {
        let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
        if st.state == "starting" || st.state == "running" {
            let now = now_secs();
            if st.ready_s.is_none() {
                st.ready_s = st.started_at.map(|t| (now - t).max(0.1));
            }
            st.state = "ready".to_string();
        }
    }

    pub fn start(&self, app: &AppHandle, settings: &Settings) -> Result<EngineProcessState, String> {
        if self.is_alive() {
            return Ok(self.snapshot());
        }

        let (argv, cwd) = resolve_engine_argv(settings)?;
        if argv.is_empty() {
            return Err("No executable found for Basalt engine".to_string());
        }

        let display_cmd = argv
            .iter()
            .enumerate()
            .map(|(i, a)| {
                if i > 0 && argv[i - 1] == "--api-key" {
                    "******".to_string()
                } else if a.contains(' ') {
                    format!("\"{a}\"")
                } else {
                    a.clone()
                }
            })
            .collect::<Vec<_>>()
            .join(" ");

        let mut cmd = Command::new(&argv[0]);
        cmd.args(&argv[1..])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(dir) = &cwd {
            cmd.current_dir(dir);
        }
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd.spawn().map_err(|e| {
            let msg = format!("Failed to start engine: {e}");
            let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
            st.state = "failed".to_string();
            st.last_error = msg.clone();
            msg
        })?;

        let pid = child.id();
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        {
            let mut ch = self.child.lock().unwrap_or_else(|e| e.into_inner());
            *ch = Some(child);
        }
        {
            let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
            st.state = "starting".to_string();
            st.pid = Some(pid);
            st.started_at = Some(now_secs());
            st.ready_s = None;
            st.last_error.clear();
            st.last_cmd = display_cmd;
        }

        // Stream stdout/stderr into launcher logs without blocking anything
        if let Some(out) = stdout {
            let app_c = app.clone();
            std::thread::spawn(move || {
                let reader = BufReader::new(out);
                for line in reader.lines().map_while(Result::ok) {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        let lvl = classify_log_level(trimmed);
                        let _ = app_c.emit(
                            "engine-logs",
                            json!({
                                "lines": [{ "t": now_secs(), "src": "eng", "lvl": lvl, "msg": trimmed }]
                            }),
                        );
                    }
                }
            });
        }
        if let Some(err) = stderr {
            let app_c = app.clone();
            std::thread::spawn(move || {
                let reader = BufReader::new(err);
                for line in reader.lines().map_while(Result::ok) {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        let lvl = classify_log_level(trimmed);
                        let _ = app_c.emit(
                            "engine-logs",
                            json!({
                                "lines": [{ "t": now_secs(), "src": "eng", "lvl": lvl, "msg": trimmed }]
                            }),
                        );
                    }
                }
            });
        }

        let st = self.snapshot();
        let _ = app.emit("engine-proc", &st);
        Ok(st)
    }

    pub fn stop(&self, app: &AppHandle, settings: &Settings) -> Result<EngineProcessState, String> {
        {
            let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
            st.state = "stopping".to_string();
        }
        let _ = app.emit("engine-proc", self.snapshot());

        // Optional custom stop command
        if !settings.engine_stop_cmd.trim().is_empty() {
            let _ = run_shell_quiet(&settings.engine_stop_cmd);
        }

        // Kill owned child process tree directly (NEVER climb up to parent basalt-launcher.exe)
        let owned_pid = {
            let mut guard = self.child.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(mut ch) = guard.take() {
                let pid = ch.id();
                kill_pid_tree_exact(pid);
                let _ = ch.kill();
                let _ = ch.wait();
                Some(pid)
            } else {
                None
            }
        };

        // Also check if another externally-started basalt process is listening on the upstream port
        let port = extract_port(&settings.upstream).unwrap_or(8080);
        let self_pid = std::process::id();
        if let Some(info) = probe_port_pid(port) {
            if info.is_engine && info.pid != self_pid && Some(info.pid) != owned_pid {
                kill_pid_tree(info.pid);
            }
        }

        {
            let mut st = self.status.lock().unwrap_or_else(|e| e.into_inner());
            st.state = "idle".to_string();
            st.pid = None;
            st.ready_s = None;
            st.port_pid = None;
        }
        let st = self.snapshot();
        let _ = app.emit("engine-proc", &st);
        Ok(st)
    }
}

fn now_secs() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn classify_log_level(line: &str) -> &'static str {
    let l = line.to_ascii_lowercase();
    if l.contains("error") || l.contains("fatal") || l.contains("traceback") || l.contains("exception") {
        "error"
    } else if l.contains("warn") {
        "warn"
    } else if l.contains("ready") || l.contains("listening") || l.contains("loaded") {
        "ok"
    } else {
        "info"
    }
}

pub fn run_shell_quiet(cmd_line: &str) -> Result<String, String> {
    #[cfg(windows)]
    let mut cmd = {
        let mut c = Command::new("cmd");
        c.args(["/C", cmd_line]);
        c.creation_flags(CREATE_NO_WINDOW);
        c
    };
    #[cfg(not(windows))]
    let mut cmd = {
        let mut c = Command::new("sh");
        c.args(["-c", cmd_line]);
        c
    };
    let out = cmd.output().map_err(|e| e.to_string())?;
    Ok(format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    ))
}

/// Returns true only for actual Basalt engine executables (NEVER basalt-launcher.exe).
#[allow(dead_code)]
pub fn is_basalt_engine_exe_name(name: &str) -> bool {
    let low = name.trim().to_ascii_lowercase();
    if low.is_empty() || low.contains("launcher") {
        return false;
    }
    low == "basalt.exe" || low == "basalt"
}

/// Kills the exact target PID and its descendants, without climbing up to parent processes.
pub fn kill_pid_tree_exact(pid: u32) {
    let self_pid = std::process::id();
    if pid == 0 || pid == self_pid {
        return;
    }
    #[cfg(windows)]
    {
        let mut c = Command::new("taskkill");
        c.args(["/PID", &pid.to_string(), "/F", "/T"]);
        c.creation_flags(CREATE_NO_WINDOW);
        let _ = c.output();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").args(["-TERM", &pid.to_string()]).output();
    }
}

pub fn kill_pid_tree(pid: u32) {
    let self_pid = std::process::id();
    if pid == 0 || pid == self_pid {
        return;
    }
    #[cfg(windows)]
    {
        let root = find_basalt_root_pid(pid);
        if root > 0 && root != self_pid {
            let mut c = Command::new("taskkill");
            c.args(["/PID", &root.to_string(), "/F", "/T"]);
            c.creation_flags(CREATE_NO_WINDOW);
            let _ = c.output();
        }
        if root != pid && pid != self_pid {
            let mut c2 = Command::new("taskkill");
            c2.args(["/PID", &pid.to_string(), "/F", "/T"]);
            c2.creation_flags(CREATE_NO_WINDOW);
            let _ = c2.output();
        }
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").args(["-TERM", &pid.to_string()]).output();
    }
}

#[allow(dead_code)]
pub fn build_find_basalt_root_ps(pid: u32, self_pid: u32) -> String {
    format!(
        "$m=@{{}}; Get-CimInstance Win32_Process | ForEach-Object {{ $m[[int]$_.ProcessId]=@($_.ParentProcessId,$_.Name) }}; \
         $cur={pid}; $root=$cur; $self={self_pid}; \
         for($i=0;$i -lt 6;$i++){{ \
           if(-not $m.ContainsKey($cur)){{break}}; \
           $pp=[int]$m[$cur][0]; \
           if($pp -le 0 -or $pp -eq $self -or -not $m.ContainsKey($pp)){{break}}; \
           $nm=(''+$m[$pp][1]).ToLower(); \
           if($nm.Contains('launcher')){{ break }}; \
           if($nm -eq 'basalt.exe' -or $nm -eq 'basalt' -or $nm.StartsWith('python')){{ $root=$pp; $cur=$pp }} else {{ break }} \
         }}; Write-Output $root"
    )
}

#[cfg(windows)]
fn find_basalt_root_pid(pid: u32) -> u32 {
    let self_pid = std::process::id();
    let ps = build_find_basalt_root_ps(pid, self_pid);
    let mut c = Command::new("powershell");
    c.args(["-NoProfile", "-Command", &ps]);
    c.creation_flags(CREATE_NO_WINDOW);
    if let Ok(out) = c.output() {
        if let Ok(p) = String::from_utf8_lossy(&out.stdout).trim().parse::<u32>() {
            if p > 0 && p != self_pid {
                return p;
            }
        }
    }
    pid
}

// ---------------------------------------------------------------- Discovery & Versions

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct DiscoveredEngine {
    pub cwd: String,
    pub config: String,
    pub engine_dir: String,
    pub exe: String,
    pub models_dir: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineVersionInfo {
    pub path: String,
    pub name: String,
    pub version: String,
    pub exe: String,
    pub valid: bool,
    pub has_venv: bool,
    pub has_cublas: bool,
    pub active: bool,
    pub newest: bool,
}

pub fn version_tuple(v: &str) -> (u32, u32, u32) {
    let nums: Vec<u32> = v
        .split(|c: char| !c.is_ascii_digit())
        .filter(|s| !s.is_empty())
        .filter_map(|s| s.parse::<u32>().ok())
        .take(3)
        .collect();
    (
        *nums.first().unwrap_or(&0),
        *nums.get(1).unwrap_or(&0),
        *nums.get(2).unwrap_or(&0),
    )
}

/// Extracts the engine root directory from either `.../bin/basalt(.exe)` or `.../.venv/Scripts/python(.exe)`.
pub fn infer_engine_dir_from_exe_path(exe: &Path) -> Option<PathBuf> {
    let parent = exe.parent()?;
    let pname = parent
        .file_name()
        .map(|s| s.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    // Check `.venv/Scripts/python.exe` or `.venv/bin/python` first
    if pname == "scripts" || pname == "bin" {
        if let Some(venv) = parent.parent() {
            let vname = venv
                .file_name()
                .map(|s| s.to_string_lossy().to_ascii_lowercase())
                .unwrap_or_default();
            if vname == ".venv" || vname == "venv" {
                if let Some(root) = venv.parent() {
                    return Some(root.to_path_buf());
                }
            }
        }
    }
    if pname == "bin" {
        if let Some(root) = parent.parent() {
            return Some(root.to_path_buf());
        }
    }
    Some(parent.to_path_buf())
}

/// Parses `--config <path>` or `--config=<path>` from an engine command line.
#[allow(dead_code)]
pub fn parse_config_arg_from_cmdline(cmdline: &str) -> Option<String> {
    let tokens = split_cmdline(cmdline);
    for (idx, tok) in tokens.iter().enumerate() {
        if tok == "--config" || tok == "-c" {
            if let Some(next) = tokens.get(idx + 1) {
                let clean = next.trim().trim_matches('"').trim_matches('\'');
                if !clean.is_empty() {
                    return Some(clean.to_string());
                }
            }
        } else if let Some(rest) = tok.strip_prefix("--config=") {
            let clean = rest.trim().trim_matches('"').trim_matches('\'');
            if !clean.is_empty() {
                return Some(clean.to_string());
            }
        }
    }
    None
}

fn discover_from_path_env() -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Some(path_os) = std::env::var_os("PATH") else {
        return out;
    };
    #[cfg(windows)]
    let exe_names = ["basalt.exe"];
    #[cfg(not(windows))]
    let exe_names = ["basalt", "basalt.exe"];

    for dir in std::env::split_paths(&path_os) {
        if dir.as_os_str().is_empty() {
            continue;
        }
        for nm in exe_names {
            let cand = dir.join(nm);
            if cand.is_file() {
                if let Some(root) = infer_engine_dir_from_exe_path(&cand) {
                    out.push(root);
                }
            }
        }
    }
    out
}

fn discover_from_running_process() -> (Option<PathBuf>, Option<PathBuf>) {
    #[cfg(windows)]
    {
        let ps = "$procs = @(Get-CimInstance Win32_Process | Where-Object { \
            $n = ('' + $_.Name).ToLower(); \
            (-not $n.Contains('launcher')) -and \
            ($n -eq 'basalt.exe' -or ($n.StartsWith('python') -and ('' + $_.CommandLine).ToLower().Contains('basalt'))) \
        } | Select-Object -First 4 ExecutablePath, CommandLine); \
        if ($procs.Count -gt 0) { $procs | ConvertTo-Json -Compress }";
        let mut c = Command::new("powershell");
        c.args(["-NoProfile", "-Command", ps]);
        c.creation_flags(CREATE_NO_WINDOW);
        let Ok(out) = c.output() else {
            return (None, None);
        };
        let txt = String::from_utf8_lossy(&out.stdout).trim().to_string();
        if txt.is_empty() {
            return (None, None);
        }
        let Ok(val) = serde_json::from_str::<Value>(&txt) else {
            return (None, None);
        };
        let list: Vec<&Value> = match &val {
            Value::Array(arr) => arr.iter().collect(),
            Value::Object(_) => vec![&val],
            _ => Vec::new(),
        };
        let mut eng_dir: Option<PathBuf> = None;
        let mut cfg_path: Option<PathBuf> = None;
        for item in list {
            if eng_dir.is_none() {
                if let Some(exe_s) = item.get("ExecutablePath").and_then(|v| v.as_str()) {
                    if !exe_s.trim().is_empty() {
                        if let Some(root) = infer_engine_dir_from_exe_path(Path::new(exe_s.trim())) {
                            if find_exe_in_dir(&root).is_some() {
                                eng_dir = Some(root);
                            }
                        }
                    }
                }
            }
            if cfg_path.is_none() {
                if let Some(cmd_s) = item.get("CommandLine").and_then(|v| v.as_str()) {
                    if let Some(cp) = parse_config_arg_from_cmdline(cmd_s) {
                        let p = PathBuf::from(&cp);
                        if p.is_file() {
                            cfg_path = Some(p);
                        }
                    }
                }
            }
        }
        (eng_dir, cfg_path)
    }
    #[cfg(not(windows))]
    {
        (None, None)
    }
}

fn discover_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    let here = app_home_dir();
    roots.push(here.clone());
    if let Some(p) = here.parent() {
        roots.push(p.to_path_buf());
        if let Some(pp) = p.parent() {
            roots.push(pp.to_path_buf());
        }
    }
    #[cfg(windows)]
    {
        for drive in ["D:\\", "E:\\", "C:\\", "F:\\"] {
            for nm in ["Basalt", "basalt", "Workspace\\Basalt"] {
                let p = PathBuf::from(drive).join(nm);
                if p.is_dir() {
                    roots.push(p);
                }
            }
        }
    }
    if let Some(home) = dirs::home_dir() {
        for nm in ["Basalt", ".basalt", "basalt"] {
            let p = home.join(nm);
            if p.is_dir() {
                roots.push(p);
            }
        }
    }
    let mut uniq = Vec::new();
    let mut seen = HashSet::new();
    for r in roots {
        let key = normalize_path_key(&r.to_string_lossy());
        if seen.insert(key) {
            uniq.push(r);
        }
    }
    uniq
}

/// Expands a list of base roots to also include `root/engine` and `root/engines` subdirectories.
fn expand_engine_containers(roots: &[PathBuf]) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let mut push_uniq = |p: PathBuf| {
        if p.is_dir() {
            let key = normalize_path_key(&p.to_string_lossy());
            if seen.insert(key) {
                out.push(p);
            }
        }
    };
    for r in roots {
        push_uniq(r.clone());
        push_uniq(r.join("engine"));
        push_uniq(r.join("engines"));
    }
    out
}

fn find_exe_in_dir(dir: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    let names = ["bin/basalt.exe", "basalt.exe"];
    #[cfg(not(windows))]
    let names = ["bin/basalt", "basalt", "bin/basalt.exe", "basalt.exe"];
    for rel in names {
        let p = dir.join(rel);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

fn find_config_in_dir(dir: &Path) -> Option<PathBuf> {
    for nm in ["basalt_config.json", "config.json"] {
        let c = dir.join(nm);
        if c.is_file() {
            return Some(c);
        }
    }
    None
}

fn discover_in_roots(
    roots: &[PathBuf],
    running_eng: Option<PathBuf>,
    running_cfg: Option<PathBuf>,
    path_engines: &[PathBuf],
) -> DiscoveredEngine {
    // 1. Collect all valid engine directories from running process, roots (+ engine/engines subdirs), and PATH
    let mut candidates: Vec<PathBuf> = Vec::new();
    let mut seen = HashSet::new();
    let mut push_cand = |p: PathBuf| {
        if p.is_dir() && find_exe_in_dir(&p).is_some() {
            let key = normalize_path_key(&p.to_string_lossy());
            if seen.insert(key) {
                candidates.push(p);
            }
        }
    };

    if let Some(ref re) = running_eng {
        push_cand(re.clone());
    }
    for container in expand_engine_containers(roots) {
        push_cand(container.clone());
        if let Ok(rd) = fs::read_dir(&container) {
            for ent in rd.flatten() {
                let p = ent.path();
                let nm = ent.file_name().to_string_lossy().to_ascii_lowercase();
                if p.is_dir() && nm.starts_with("basalt") && !nm.contains("launcher") {
                    push_cand(p);
                }
            }
        }
    }
    for pe in path_engines {
        push_cand(pe.clone());
    }

    // Choose running engine if present, else highest version (preferring healthy .venv + cuBLAS on tie)
    let eng_dir: Option<PathBuf> = if let Some(re) = running_eng.filter(|p| find_exe_in_dir(p).is_some()) {
        Some(re)
    } else {
        candidates.into_iter().max_by(|a, b| {
            let va = version_tuple(&extract_engine_version(
                a,
                &a.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
            ));
            let vb = version_tuple(&extract_engine_version(
                b,
                &b.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
            ));
            let ha = (a.join(".venv/Scripts/python.exe").is_file() || a.join(".venv/bin/python").is_file())
                && check_cublas(a);
            let hb = (b.join(".venv/Scripts/python.exe").is_file() || b.join(".venv/bin/python").is_file())
                && check_cublas(b);
            va.cmp(&vb).then_with(|| ha.cmp(&hb))
        })
    };

    // 2. Find best basalt_config.json (running process -> ancestors of engine_dir -> roots)
    let mut cfg: Option<PathBuf> = running_cfg.filter(|p| p.is_file());
    if cfg.is_none() {
        if let Some(ref ed) = eng_dir {
            let mut cur: Option<&Path> = Some(ed.as_path());
            for _ in 0..4 {
                if let Some(d) = cur {
                    if let Some(found) = find_config_in_dir(d) {
                        cfg = Some(found);
                        break;
                    }
                    cur = d.parent();
                } else {
                    break;
                }
            }
        }
    }
    if cfg.is_none() {
        for r in roots {
            if let Some(found) = find_config_in_dir(r) {
                cfg = Some(found);
                break;
            }
        }
    }

    if eng_dir.is_none() && cfg.is_none() {
        return DiscoveredEngine::default();
    }

    let cwd_path = cfg
        .as_deref()
        .and_then(|p| p.parent())
        .map(|p| p.to_path_buf())
        .or_else(|| eng_dir.as_deref().and_then(|p| p.parent()).map(|p| p.to_path_buf()))
        .or_else(|| roots.first().cloned())
        .unwrap_or_default();

    let exe = eng_dir
        .as_deref()
        .and_then(find_exe_in_dir)
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();

    // 3. Resolve models_dir (config entries -> sibling models/ -> root models/)
    let mut models_dir = String::new();
    if let Some(cpath) = &cfg {
        if let Ok(val) = read_json_with_comments(cpath) {
            if let Some(arr) = val.get("models").and_then(|m| m.as_array()) {
                for m in arr {
                    if let Some(mp) = m.get("model").or_else(|| m.get("path")).and_then(|v| v.as_str()) {
                        let full = if Path::new(mp).is_absolute() {
                            PathBuf::from(mp)
                        } else {
                            cpath.parent().unwrap_or(&cwd_path).join(mp)
                        };
                        if let Some(dir) = full.parent() {
                            if dir.is_dir() {
                                models_dir = dir.to_string_lossy().to_string();
                                break;
                            }
                        }
                    }
                }
            }
        }
    }
    if models_dir.is_empty() {
        let mut model_cands = Vec::new();
        if !cwd_path.as_os_str().is_empty() {
            model_cands.push(cwd_path.join("models"));
        }
        if let Some(ref ed) = eng_dir {
            model_cands.push(ed.join("models"));
            if let Some(p) = ed.parent() {
                model_cands.push(p.join("models"));
                if let Some(pp) = p.parent() {
                    model_cands.push(pp.join("models"));
                }
            }
        }
        for r in roots {
            model_cands.push(r.join("models"));
        }
        for cand in model_cands {
            if cand.is_dir() {
                models_dir = cand.to_string_lossy().to_string();
                break;
            }
        }
    }

    DiscoveredEngine {
        cwd: cwd_path.to_string_lossy().to_string(),
        config: cfg.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        engine_dir: eng_dir.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        exe,
        models_dir,
    }
}

pub fn auto_discover_engine_with_opts(include_process_scan: bool) -> DiscoveredEngine {
    let roots = discover_roots();
    let (running_eng, running_cfg) = if include_process_scan {
        discover_from_running_process()
    } else {
        (None, None)
    };
    let path_engines = discover_from_path_env();
    discover_in_roots(&roots, running_eng, running_cfg, &path_engines)
}

pub fn auto_discover_engine() -> DiscoveredEngine {
    auto_discover_engine_with_opts(true)
}

/// Fills only empty engine/config/models fields on cold startup without ever overwriting user values.
/// Returns true if any setting was populated.
pub fn fill_empty_engine_paths(settings: &mut Settings) -> bool {
    let need_dir = settings.engine_dir.trim().is_empty();
    let need_cfg = settings.engine_config.trim().is_empty();
    let need_models = settings.models_dir.trim().is_empty();
    if !need_dir && !need_cfg && !need_models {
        return false;
    }
    let disc = auto_discover_engine();
    let mut changed = false;
    if need_dir && !disc.engine_dir.is_empty() {
        settings.engine_dir = disc.engine_dir;
        changed = true;
    }
    if need_cfg && !disc.config.is_empty() {
        settings.engine_config = disc.config;
        changed = true;
    }
    if need_models && !disc.models_dir.is_empty() {
        settings.models_dir = disc.models_dir;
        changed = true;
    }
    if settings.engine_cwd.trim().is_empty() && !disc.cwd.is_empty() && changed {
        settings.engine_cwd = disc.cwd;
    }
    changed
}

pub fn probe_engine_dir(dir: &Path, active_dir: &str) -> EngineVersionInfo {
    let exe = find_exe_in_dir(dir);
    let name = dir
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| dir.to_string_lossy().to_string());
    let has_venv = dir.join(".venv/Scripts/python.exe").is_file()
        || dir.join(".venv/bin/python").is_file();
    let has_cublas = check_cublas(dir);
    let version = extract_engine_version(dir, &name);
    let active = !active_dir.is_empty()
        && normalize_path_key(&dir.to_string_lossy()) == normalize_path_key(active_dir);

    EngineVersionInfo {
        path: dir.to_string_lossy().to_string(),
        name,
        version,
        exe: exe.as_ref().map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        valid: exe.is_some(),
        has_venv,
        has_cublas,
        active,
        newest: false,
    }
}

fn extract_engine_version(dir: &Path, folder_name: &str) -> String {
    for rel in ["VERSION", "bin/VERSION", "version.txt"] {
        if let Ok(s) = fs::read_to_string(dir.join(rel)) {
            let t = s.trim();
            if !t.is_empty() {
                return t.trim_start_matches('v').to_string();
            }
        }
    }
    let low = folder_name.to_ascii_lowercase();
    if let Some(pos) = low.find("v") {
        let rest = &folder_name[pos + 1..];
        let v: String = rest
            .chars()
            .take_while(|c| c.is_ascii_digit() || *c == '.')
            .collect();
        if v.contains('.') {
            return v;
        }
    }
    folder_name.to_string()
}

pub fn check_cublas(engine_root: &Path) -> bool {
    #[cfg(not(windows))]
    {
        let _ = engine_root;
        true
    }
    #[cfg(windows)]
    {
        let dlls = ["cublas64_13.dll", "cublasLt64_13.dll"];
        let has_any = |dir: &Path| dlls.iter().any(|dll| dir.join(dll).is_file());
        let search_dirs = [
            engine_root.join("bin"),
            engine_root.to_path_buf(),
            engine_root.join(".venv/Lib/site-packages/nvidia/cublas/bin"),
        ];
        if search_dirs.iter().any(|d| has_any(d)) {
            return true;
        }
        if let Ok(path_env) = std::env::var("PATH") {
            for entry in path_env.split(';') {
                let p = Path::new(entry.trim());
                if !entry.trim().is_empty() && has_any(p) {
                    return true;
                }
            }
        }
        let mut cuda_roots: Vec<PathBuf> = vec![
            PathBuf::from(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"),
            PathBuf::from(r"C:\Program Files (x86)\NVIDIA GPU Computing Toolkit\CUDA"),
        ];
        for env_key in ["CUDA_PATH", "CUDA_HOME"] {
            if let Ok(val) = std::env::var(env_key) {
                if !val.trim().is_empty() {
                    cuda_roots.push(PathBuf::from(val.trim()));
                }
            }
        }
        for root in cuda_roots {
            if !root.is_dir() {
                continue;
            }
            if has_any(&root.join("bin/x64")) || has_any(&root.join("bin")) {
                return true;
            }
            if let Ok(rd) = fs::read_dir(&root) {
                for ent in rd.flatten() {
                    let p = ent.path();
                    if p.is_dir() && (has_any(&p.join("bin/x64")) || has_any(&p.join("bin"))) {
                        return true;
                    }
                }
            }
        }
        false
    }
}

pub fn scan_engine_versions_with_opts(
    settings: &Settings,
    include_process_scan: bool,
) -> Vec<EngineVersionInfo> {
    let mut dirs_to_check = Vec::new();
    let mut base_parents = discover_roots();
    if !settings.engine_cwd.trim().is_empty() {
        base_parents.insert(0, PathBuf::from(&settings.engine_cwd));
    }
    if !settings.engine_config.trim().is_empty() {
        if let Some(p) = Path::new(&settings.engine_config).parent() {
            base_parents.insert(0, p.to_path_buf());
        }
    }
    if !settings.engine_dir.trim().is_empty() {
        let ed = PathBuf::from(&settings.engine_dir);
        if ed.is_dir() {
            dirs_to_check.push(ed.clone());
            if let Some(p) = ed.parent() {
                base_parents.insert(0, p.to_path_buf());
            }
        }
    }
    if include_process_scan {
        let (running_eng, _) = discover_from_running_process();
        if let Some(re) = running_eng {
            dirs_to_check.push(re.clone());
            if let Some(p) = re.parent() {
                base_parents.push(p.to_path_buf());
            }
        }
    }
    for pe in discover_from_path_env() {
        dirs_to_check.push(pe);
    }

    let parents = expand_engine_containers(&base_parents);
    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for parent in parents {
        if find_exe_in_dir(&parent).is_some() {
            let key = normalize_path_key(&parent.to_string_lossy());
            if seen.insert(key) {
                out.push(probe_engine_dir(&parent, &settings.engine_dir));
            }
        }
        if let Ok(rd) = fs::read_dir(&parent) {
            for ent in rd.flatten() {
                let p = ent.path();
                let nm = ent.file_name().to_string_lossy().to_ascii_lowercase();
                if p.is_dir() && nm.starts_with("basalt") && !nm.contains("launcher") && find_exe_in_dir(&p).is_some() {
                    let key = normalize_path_key(&p.to_string_lossy());
                    if seen.insert(key) {
                        out.push(probe_engine_dir(&p, &settings.engine_dir));
                    }
                }
            }
        }
    }
    for d in dirs_to_check {
        let key = normalize_path_key(&d.to_string_lossy());
        if seen.insert(key) && find_exe_in_dir(&d).is_some() {
            out.push(probe_engine_dir(&d, &settings.engine_dir));
        }
    }

    out.sort_by(|a, b| version_tuple(&b.version).cmp(&version_tuple(&a.version)));
    if let Some(first) = out.first_mut() {
        first.newest = true;
    }
    out
}

pub fn scan_engine_versions(settings: &Settings) -> Vec<EngineVersionInfo> {
    scan_engine_versions_with_opts(settings, true)
}

pub fn resolve_engine_argv(settings: &Settings) -> Result<(Vec<String>, Option<PathBuf>), String> {
    if !settings.engine_cmd.trim().is_empty() {
        let parts = split_cmdline(&settings.engine_cmd);
        let cwd = if !settings.engine_cwd.trim().is_empty() {
            Some(PathBuf::from(&settings.engine_cwd))
        } else {
            None
        };
        return Ok((parts, cwd));
    }

    let need_disc = settings.engine_dir.trim().is_empty() || settings.engine_config.trim().is_empty();
    let disc = if need_disc {
        auto_discover_engine()
    } else {
        DiscoveredEngine::default()
    };
    let eng_dir = if !settings.engine_dir.trim().is_empty() {
        settings.engine_dir.clone()
    } else {
        disc.engine_dir.clone()
    };
    let cfg = if !settings.engine_config.trim().is_empty() {
        settings.engine_config.clone()
    } else {
        disc.config.clone()
    };

    let exe = if !eng_dir.is_empty() {
        find_exe_in_dir(Path::new(&eng_dir))
    } else {
        None
    }
    .or_else(|| (!disc.exe.is_empty()).then(|| PathBuf::from(&disc.exe)))
    .ok_or_else(|| "Engine executable (basalt.exe) not found. Configure engine directory on the Engine page.".to_string())?;

    if cfg.is_empty() || !Path::new(&cfg).is_file() {
        return Err(format!("Engine config file (basalt_config.json) not found: {cfg}"));
    }

    let cwd = if !settings.engine_cwd.trim().is_empty() {
        Some(PathBuf::from(&settings.engine_cwd))
    } else {
        Path::new(&cfg).parent().map(|p| p.to_path_buf())
    };

    let mut argv = vec![
        exe.to_string_lossy().to_string(),
        "serve".to_string(),
        "--config".to_string(),
        cfg,
    ];

    let exe_dir = exe.parent().unwrap_or_else(|| Path::new("."));
    let root = if exe_dir.file_name().map(|s| s.eq_ignore_ascii_case("bin")).unwrap_or(false) {
        exe_dir.parent().unwrap_or(exe_dir)
    } else {
        exe_dir
    };

    let venv_win = root.join(".venv/Scripts/python.exe");
    let venv_unix = root.join(".venv/bin/python");
    let mut missing = Vec::new();
    if !venv_win.is_file() && !venv_unix.is_file() {
        missing.push("Python 运行环境 (.venv)");
    }
    if !check_cublas(root) {
        missing.push("CUDA 13 cuBLAS 运行库");
    }
    if !missing.is_empty() {
        let folder = root
            .file_name()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_else(|| root.to_string_lossy().to_string());
        return Err(format!(
            "引擎 {folder} 缺少 {}，无法直接启动。请前往「引擎管理」点击「一键修复环境」自动补齐后再启动。",
            missing.join("、")
        ));
    }

    if venv_win.is_file() {
        argv.push("--python".to_string());
        argv.push(venv_win.to_string_lossy().to_string());
    } else if venv_unix.is_file() {
        argv.push("--python".to_string());
        argv.push(venv_unix.to_string_lossy().to_string());
    }

    if !settings.api_key.trim().is_empty() {
        argv.push("--api-key".to_string());
        argv.push(settings.api_key.trim().to_string());
    }

    Ok((argv, cwd))
}

fn split_cmdline(s: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut in_q = false;
    for ch in s.chars() {
        match ch {
            '"' => in_q = !in_q,
            c if c.is_whitespace() && !in_q => {
                if !cur.is_empty() {
                    out.push(std::mem::take(&mut cur));
                }
            }
            c => cur.push(c),
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

pub fn normalize_path_key(p: &str) -> String {
    let pb = fs::canonicalize(p).unwrap_or_else(|_| PathBuf::from(p));
    let s = pb.to_string_lossy().replace('\\', "/");
    #[cfg(windows)]
    {
        s.trim_start_matches("//?/").to_ascii_lowercase()
    }
    #[cfg(not(windows))]
    {
        s
    }
}

// ---------------------------------------------------------------- Engine Config JSON

pub fn read_json_with_comments(path: &Path) -> Result<Value, String> {
    let raw = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let cleaned: String = raw
        .lines()
        .filter(|l| !l.trim_start().starts_with("//"))
        .collect::<Vec<_>>()
        .join("\n");
    serde_json::from_str(&cleaned).map_err(|e| format!("Invalid JSON in {}: {e}", path.display()))
}

pub fn write_engine_config(path: &Path, val: &Value) -> Result<(), String> {
    crate::config::atomic_write_json(path, val)
}

// ---------------------------------------------------------------- Local .basalt Scanner & Pack Parser

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LocalModelFile {
    pub name: String,
    pub rel: String,
    pub path: String,
    pub size: u64,
    pub in_cfg: bool,
    pub alias: Option<String>,
    pub valid: bool,
    pub version: u32,
}

pub fn scan_local_models(settings: &Settings) -> Vec<LocalModelFile> {
    let need_disc =
        settings.engine_config.trim().is_empty() || settings.models_dir.trim().is_empty();
    let disc = if need_disc {
        auto_discover_engine_with_opts(false)
    } else {
        DiscoveredEngine::default()
    };
    let cfg_path = if !settings.engine_config.trim().is_empty() {
        PathBuf::from(&settings.engine_config)
    } else if !disc.config.is_empty() {
        PathBuf::from(&disc.config)
    } else {
        PathBuf::new()
    };

    let cfg_dir = cfg_path
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(app_home_dir);

    let mut in_cfg_map: HashMap<String, String> = HashMap::new();
    if cfg_path.is_file() {
        if let Ok(cfg) = read_json_with_comments(&cfg_path) {
            if let Some(models) = cfg.get("models").and_then(|v| v.as_array()) {
                for m in models {
                    if let Some(mp) = m.get("model").or_else(|| m.get("path")).and_then(|v| v.as_str()) {
                        let abs = if Path::new(mp).is_absolute() {
                            PathBuf::from(mp)
                        } else {
                            cfg_dir.join(mp)
                        };
                        let alias = m.get("alias").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        in_cfg_map.insert(normalize_path_key(&abs.to_string_lossy()), alias);
                    }
                }
            }
        }
    }

    let mut dirs = Vec::new();
    if !settings.models_dir.trim().is_empty() {
        dirs.push(PathBuf::from(&settings.models_dir));
    }
    if !disc.models_dir.is_empty() {
        dirs.push(PathBuf::from(&disc.models_dir));
    }
    dirs.push(cfg_dir.join("models"));
    dirs.push(cfg_dir.clone());

    let mut seen_files = HashSet::new();
    let mut out = Vec::new();

    for d in dirs {
        if !d.is_dir() {
            continue;
        }
        let Ok(rd) = fs::read_dir(&d) else { continue };
        for ent in rd.flatten() {
            let p = ent.path();
            if !p.is_file() {
                continue;
            }
            let Some(ext) = p.extension().and_then(|e| e.to_str()) else {
                continue;
            };
            if !ext.eq_ignore_ascii_case("basalt") {
                continue;
            }
            let key = normalize_path_key(&p.to_string_lossy());
            if !seen_files.insert(key.clone()) {
                continue;
            }
            let size = ent.metadata().map(|m| m.len()).unwrap_or(0);
            let name = p.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
            let rel = p
                .strip_prefix(&cfg_dir)
                .map(|r| r.to_string_lossy().replace('\\', "/"))
                .unwrap_or_else(|_| p.to_string_lossy().to_string());
            let (valid, version) = validate_basalt_header(&p);
            let alias = in_cfg_map.get(&key).cloned();
            let in_cfg = alias.is_some();

            out.push(LocalModelFile {
                name,
                rel,
                path: p.to_string_lossy().to_string(),
                size,
                in_cfg,
                alias: alias.filter(|a| !a.is_empty()),
                valid,
                version,
            });
        }
    }

    out.sort_by(|a, b| a.name.to_ascii_lowercase().cmp(&b.name.to_ascii_lowercase()));
    out
}

fn validate_basalt_header(path: &Path) -> (bool, u32) {
    let Ok(mut f) = File::open(path) else {
        return (false, 0);
    };
    let mut buf = [0u8; 24];
    if f.read_exact(&mut buf).is_err() {
        return (false, 0);
    }
    if &buf[0..8] != BASALT_MAGIC {
        return (false, 0);
    }
    let ver = u32::from_le_bytes([buf[8], buf[9], buf[10], buf[11]]);
    (ver >= 2, ver)
}

pub fn plan_memory(model_path: &Path, ctx: u64, kv_type: &str, vram_gib: f64, ram_gib: f64) -> Value {
    let Ok(mut f) = File::open(model_path) else {
        return json!({ "ok": false, "error": format!("Cannot open {}", model_path.display()) });
    };
    let file_size = f.metadata().map(|m| m.len()).unwrap_or(0);
    let mut head = vec![0u8; 65536.min(file_size as usize)];
    if f.read_exact(&mut head).is_err() || head.len() < 64 {
        return json!({ "ok": false, "error": "File too short" });
    }
    if &head[0..8] != BASALT_MAGIC {
        return json!({ "ok": false, "error": "Not a .basalt archive" });
    }
    let version = u32::from_le_bytes(head[8..12].try_into().unwrap());
    let count = u32::from_le_bytes(head[12..16].try_into().unwrap()).min(511) as usize;
    let total = u64::from_le_bytes(head[16..24].try_into().unwrap());

    let mut sections: HashMap<String, (u64, u64)> = HashMap::new();
    for i in 0..count {
        let off = 64 + i * 128;
        if off + 128 > head.len() {
            break;
        }
        let name_end = head[off..off + 64].iter().position(|&b| b == 0).unwrap_or(64);
        let name = String::from_utf8_lossy(&head[off..off + name_end]).to_string();
        let soff = u64::from_le_bytes(head[off + 64..off + 72].try_into().unwrap());
        let ssize = u64::from_le_bytes(head[off + 72..off + 80].try_into().unwrap());
        if !name.is_empty() {
            sections.insert(name, (soff, ssize));
        }
    }

    let meta: Value = sections
        .get("meta")
        .and_then(|&(soff, ssize)| {
            if ssize > 8 * 1024 * 1024 {
                return None;
            }
            f.seek(SeekFrom::Start(soff)).ok()?;
            let mut buf = vec![0u8; ssize as usize];
            f.read_exact(&mut buf).ok()?;
            serde_json::from_slice(&buf).ok()
        })
        .unwrap_or(Value::Null);

    let kv = meta.get("gguf_kv").unwrap_or(&Value::Null);
    let layers = kv
        .get("qwen4exp.block_count")
        .or_else(|| kv.get("general.block_count"))
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    let experts_count = kv.get("qwen4exp.expert_count").and_then(|v| v.as_u64()).unwrap_or(0);
    let kv_heads = kv.get("qwen4exp.attention.head_count_kv").and_then(|v| v.as_u64()).unwrap_or(0);
    let value_len = kv.get("qwen4exp.attention.value_length").and_then(|v| v.as_u64()).unwrap_or(0);
    let attn_layers = kv
        .get("qwen4exp.attention.recurrent_layers")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter(|x| x.as_bool() == Some(false)).count() as u64)
        .filter(|&n| n > 0)
        .unwrap_or(layers);

    let sec_gib = |n: &str| sections.get(n).map(|&(_, s)| s as f64 / GIB).unwrap_or(0.0);
    let fixed_gib: f64 = FIXED_PARTS.iter().chain(TINY_PARTS.iter()).map(|n| sec_gib(n)).sum();
    let experts_gib = sec_gib("experts");
    let per_val = match kv_type.to_ascii_lowercase().as_str() {
        "fp16" => 2.0,
        "nvfp4" | "q4_0" => 0.5625,
        "fp8" => 0.6,
        _ => 1.0625,
    };
    let kv_cache_gib = if attn_layers > 0 && kv_heads > 0 && value_len > 0 {
        (ctx.max(1) as f64) * (attn_layers as f64) * (kv_heads as f64) * (value_len as f64) * 2.0 * per_val / GIB
    } else {
        2.5
    };

    let vram_avail = (vram_gib - 1.0).max(0.0);
    let ram_avail = (ram_gib - 4.0).max(0.0);
    let vram_for_exp = (vram_avail - fixed_gib - kv_cache_gib).max(0.0);
    let exp_in_vram = experts_gib.min(vram_for_exp);
    let rem_after_vram = (experts_gib - exp_in_vram).max(0.0);
    let exp_in_ram = rem_after_vram.min(ram_avail);
    let exp_on_disk = (rem_after_vram - exp_in_ram).max(0.0);

    let verdict = if fixed_gib + kv_cache_gib > vram_avail + 0.5 && vram_gib > 0.0 {
        "tight"
    } else if exp_on_disk > 0.2 {
        "disk_spill"
    } else if exp_in_ram > 0.2 {
        "hybrid"
    } else {
        "vram_full"
    };

    json!({
        "ok": true,
        "name": model_path.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
        "version": version,
        "total_gib": (total as f64 / GIB * 100.0).round() / 100.0,
        "fixed_gib": (fixed_gib * 100.0).round() / 100.0,
        "experts_gib": (experts_gib * 100.0).round() / 100.0,
        "kv_gib": (kv_cache_gib * 100.0).round() / 100.0,
        "exp_vram_gib": (exp_in_vram * 100.0).round() / 100.0,
        "exp_ram_gib": (exp_in_ram * 100.0).round() / 100.0,
        "exp_disk_gib": (exp_on_disk * 100.0).round() / 100.0,
        "vram_gib": (vram_gib * 10.0).round() / 10.0,
        "ram_gib": (ram_gib * 10.0).round() / 10.0,
        "layers": layers,
        "experts": experts_count,
        "verdict": verdict,
    })
}

// ---------------------------------------------------------------- Port & Environment Check

pub fn extract_port(url: &str) -> Option<u16> {
    let stripped = url
        .trim()
        .strip_prefix("http://")
        .or_else(|| url.trim().strip_prefix("https://"))
        .unwrap_or(url.trim());
    let host_port = stripped.split('/').next()?;
    if let Some((_, p)) = host_port.rsplit_once(':') {
        p.parse::<u16>().ok()
    } else if url.starts_with("https://") {
        Some(443)
    } else {
        Some(80)
    }
}

pub fn probe_port_pid(port: u16) -> Option<PortPidInfo> {
    #[cfg(windows)]
    {
        let mut c = Command::new("netstat");
        c.args(["-ano", "-p", "TCP"]);
        c.creation_flags(CREATE_NO_WINDOW);
        let out = c.output().ok()?;
        let txt = String::from_utf8_lossy(&out.stdout);
        let needle = format!(":{port}");
        for line in txt.lines() {
            let cols: Vec<&str> = line.split_whitespace().collect();
            if cols.len() >= 5 && cols[3].eq_ignore_ascii_case("LISTENING") && cols[1].ends_with(&needle) {
                if let Ok(pid) = cols[4].parse::<u32>() {
                    let name = process_name_for_pid(pid);
                    let is_engine = is_basalt_engine_pid(pid, &name);
                    return Some(PortPidInfo { port, pid, name, is_engine });
                }
            }
        }
        None
    }
    #[cfg(not(windows))]
    {
        let _ = port;
        None
    }
}

#[cfg(windows)]
fn process_name_for_pid(pid: u32) -> String {
    let mut c = Command::new("tasklist");
    c.args(["/FI", &format!("PID eq {pid}"), "/FO", "CSV", "/NH"]);
    c.creation_flags(CREATE_NO_WINDOW);
    if let Ok(out) = c.output() {
        let s = String::from_utf8_lossy(&out.stdout);
        if let Some(first) = s.lines().next() {
            if let Some(nm) = first.split(',').next() {
                return nm.trim_matches('"').to_string();
            }
        }
    }
    String::new()
}

#[cfg(windows)]
fn is_basalt_engine_pid(pid: u32, name: &str) -> bool {
    if pid == 0 || pid == std::process::id() {
        return false;
    }
    let low = name.to_ascii_lowercase();
    if low.contains("launcher") {
        return false;
    }
    if is_basalt_engine_exe_name(&low) {
        return true;
    }
    if low.starts_with("python") {
        let mut c = Command::new("powershell");
        c.args([
            "-NoProfile",
            "-Command",
            &format!("(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"),
        ]);
        c.creation_flags(CREATE_NO_WINDOW);
        if let Ok(out) = c.output() {
            let cmdline = String::from_utf8_lossy(&out.stdout).to_ascii_lowercase();
            if !cmdline.contains("basalt-launcher")
                && (cmdline.contains("basalt") || cmdline.contains("serve.server"))
            {
                return true;
            }
        }
    }
    false
}

pub fn check_environment(settings: &Settings, hw: Option<&HardwareData>) -> Vec<Value> {
    let mut items = Vec::new();
    let need_disc =
        settings.engine_dir.trim().is_empty() || settings.engine_config.trim().is_empty();
    let disc = if need_disc {
        auto_discover_engine_with_opts(false)
    } else {
        DiscoveredEngine::default()
    };
    let eng_dir = if !settings.engine_dir.trim().is_empty() {
        PathBuf::from(&settings.engine_dir)
    } else if !disc.engine_dir.is_empty() {
        PathBuf::from(&disc.engine_dir)
    } else {
        PathBuf::new()
    };
    let cfg_path = if !settings.engine_config.trim().is_empty() {
        PathBuf::from(&settings.engine_config)
    } else if !disc.config.is_empty() {
        PathBuf::from(&disc.config)
    } else {
        PathBuf::new()
    };

    // 1. GPU
    let gpu_ok = hw.map(|h| !h.gpus.is_empty()).unwrap_or(false);
    let gpu_detail = hw
        .and_then(|h| h.gpus.first())
        .map(|g| {
            format!(
                "{} · {:.1} GiB{}",
                g.name,
                g.mem_total.unwrap_or(0) as f64 / GIB,
                g.driver.as_ref().map(|d| format!(" · Driver {d}")).unwrap_or_default()
            )
        })
        .unwrap_or_else(|| "No NVIDIA GPU detected via nvidia-smi".to_string());
    items.push(json!({ "id": "gpu", "ok": gpu_ok, "warn": !gpu_ok, "detail": gpu_detail }));

    // 2. Engine binary
    let exe_found = !eng_dir.as_os_str().is_empty() && find_exe_in_dir(&eng_dir).is_some();
    items.push(json!({
        "id": "exe",
        "ok": exe_found,
        "warn": false,
        "detail": if exe_found { eng_dir.to_string_lossy().to_string() } else { "basalt executable not found".to_string() }
    }));

    // 3. Python venv
    let venv_ok = eng_dir.join(".venv/Scripts/python.exe").is_file()
        || eng_dir.join(".venv/bin/python").is_file();
    items.push(json!({
        "id": "venv",
        "ok": venv_ok,
        "warn": !venv_ok && exe_found,
        "detail": if venv_ok { ".venv OK".to_string() } else { "Missing engine .venv".to_string() }
    }));

    // 4. cuBLAS
    let cublas_ok = !eng_dir.as_os_str().is_empty() && check_cublas(&eng_dir);
    items.push(json!({
        "id": "cublas",
        "ok": cublas_ok,
        "warn": !cublas_ok,
        "detail": if cublas_ok { "cuBLAS runtime available".to_string() } else { "cuBLAS DLL not found in engine or PATH".to_string() }
    }));

    // 5. Config file
    let cfg_ok = cfg_path.is_file() && read_json_with_comments(&cfg_path).is_ok();
    items.push(json!({
        "id": "config",
        "ok": cfg_ok,
        "warn": false,
        "detail": if cfg_ok { cfg_path.to_string_lossy().to_string() } else { "basalt_config.json missing or invalid".to_string() }
    }));

    // 6. Local models
    let locals = scan_local_models(settings);
    items.push(json!({
        "id": "models",
        "ok": !locals.is_empty(),
        "warn": locals.is_empty(),
        "detail": format!("{} .basalt file(s) found", locals.len())
    }));

    // 7. Port
    let port = extract_port(&settings.upstream).unwrap_or(8080);
    let port_free = TcpListener::bind(("127.0.0.1", port)).is_ok();
    items.push(json!({
        "id": "port",
        "ok": true,
        "warn": false,
        "detail": if port_free { format!("Port {port} available") } else { format!("Port {port} in use (engine may be running)") }
    }));

    items
}

pub fn get_lan_ip() -> String {
    if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
        if sock.connect("8.8.8.8:80").is_ok() {
            if let Ok(addr) = sock.local_addr() {
                return addr.ip().to_string();
            }
        }
    }
    "127.0.0.1".to_string()
}

pub fn reveal_in_explorer(path: &str) -> Result<(), String> {
    let p = Path::new(path);
    #[cfg(windows)]
    {
        if p.is_file() {
            Command::new("explorer")
                .args([format!("/select,{}", p.display())])
                .spawn()
                .map_err(|e| e.to_string())?;
        } else {
            Command::new("explorer")
                .arg(p)
                .spawn()
                .map_err(|e| e.to_string())?;
        }
        Ok(())
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .args(["-R", path])
            .spawn()
            .map_err(|e| e.to_string())?;
        Ok(())
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let dir = if p.is_file() {
            p.parent().unwrap_or(p)
        } else {
            p
        };
        Command::new("xdg-open")
            .arg(dir)
            .spawn()
            .map_err(|e| e.to_string())?;
        Ok(())
    }
}

// ---------------------------------------------------------------- VRAM Pre-Check, Boot Model & Auto-Add

pub fn local_vram_free_mib() -> Option<u64> {
    let mut cmd = Command::new("nvidia-smi");
    cmd.args(["--query-gpu=memory.free", "--format=csv,noheader,nounits"]);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    let s = String::from_utf8_lossy(&out.stdout);
    s.lines()
        .next()
        .and_then(|l| l.trim().parse::<f64>().ok())
        .map(|v| v.max(0.0) as u64)
}

pub fn resolve_cfg_path(settings: &Settings) -> Option<PathBuf> {
    if !settings.engine_config.trim().is_empty() {
        let p = PathBuf::from(settings.engine_config.trim());
        if p.is_file() {
            return Some(p);
        }
    }
    let d = auto_discover_engine();
    if !d.config.is_empty() {
        let p = PathBuf::from(d.config);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

pub fn resolve_active_engine_dir(settings: &Settings) -> Option<PathBuf> {
    if !settings.engine_dir.trim().is_empty() {
        let p = PathBuf::from(settings.engine_dir.trim());
        if p.is_dir() {
            return Some(p);
        }
    }
    let d = auto_discover_engine();
    if !d.engine_dir.is_empty() {
        let p = PathBuf::from(d.engine_dir);
        if p.is_dir() {
            return Some(p);
        }
    }
    None
}

pub fn active_engine_version(settings: &Settings) -> String {
    if let Some(dir) = resolve_active_engine_dir(settings) {
        let nm = dir
            .file_name()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_default();
        return extract_engine_version(&dir, &nm);
    }
    String::new()
}

pub fn model_vram_precheck(settings: &Settings, model_id: &str) -> Result<(), String> {
    let Some(cfg_path) = resolve_cfg_path(settings) else {
        return Ok(());
    };
    let Ok(cfg) = read_json_with_comments(&cfg_path) else {
        return Ok(());
    };
    let cfg_dir = cfg_path.parent().unwrap_or_else(|| Path::new("."));
    let mut model_file: Option<PathBuf> = None;
    if let Some(arr) = cfg.get("models").and_then(|v| v.as_array()) {
        for m in arr {
            let alias = m.get("alias").and_then(|v| v.as_str()).unwrap_or("");
            if alias.eq_ignore_ascii_case(model_id) {
                if let Some(rel) = m.get("model").and_then(|v| v.as_str()) {
                    let p = if Path::new(rel).is_absolute() {
                        PathBuf::from(rel)
                    } else {
                        cfg_dir.join(rel)
                    };
                    if p.is_file() {
                        model_file = Some(p);
                    }
                }
                break;
            }
        }
    }
    let Some(mf) = model_file else { return Ok(()) };
    // Check if dense (no experts section) vs MoE — only block dense models that cannot fit VRAM
    let plan = plan_memory(&mf, 32768, "int8", 0.0, 0.0);
    let experts_gib = plan.get("experts_gib").and_then(|v| v.as_f64()).unwrap_or(0.0);
    if experts_gib > 0.5 {
        // MoE models spill experts to RAM/SSD; let engine plan it
        return Ok(());
    }
    let need_mib = fs::metadata(&mf).map(|m| m.len() / (1024 * 1024)).unwrap_or(0);
    let Some(free_mib) = local_vram_free_mib() else {
        return Ok(());
    };
    let reserve_mib = cfg
        .pointer("/engine/vram-reserve-mib")
        .and_then(|v| v.as_u64())
        .unwrap_or(1024);
    let work_mib = 1229u64;
    let budget = free_mib.saturating_sub(reserve_mib + work_mib);
    if need_mib > budget {
        let up = |m: u64| (m + 1023) / 1024;
        return Err(format!(
            "VRAM insufficient for {}: model needs ~{} GiB, free VRAM {} GiB (available ~{} GiB after {} GiB reserve + 1 GiB workspace)",
            model_id,
            up(need_mib),
            up(free_mib),
            up(budget),
            up(reserve_mib)
        ));
    }
    Ok(())
}

pub fn set_boot_model(settings: &Settings, model_id: &str) -> Result<String, String> {
    let cfg_path = resolve_cfg_path(settings)
        .ok_or_else(|| "basalt_config.json not found".to_string())?;
    let mut cfg = read_json_with_comments(&cfg_path)?;
    let arr = cfg
        .get_mut("models")
        .and_then(|v| v.as_array_mut())
        .ok_or_else(|| "No models array in basalt_config.json".to_string())?;
    let target = model_id.trim().to_ascii_lowercase();
    let idx = arr.iter().position(|m| {
        let a = m.get("alias").and_then(|v| v.as_str()).unwrap_or("").to_ascii_lowercase();
        let f = m.get("model").and_then(|v| v.as_str()).unwrap_or("").to_ascii_lowercase();
        a == target || f.contains(&target)
    });
    let Some(i) = idx else {
        return Err(format!("Model '{model_id}' not found in basalt_config.json"));
    };
    if i > 0 {
        let item = arr.remove(i);
        arr.insert(0, item);
        let bak = PathBuf::from(format!("{}.bak", cfg_path.display()));
        let _ = fs::copy(&cfg_path, &bak);
        write_engine_config(&cfg_path, &cfg)?;
    }
    Ok(cfg_path.to_string_lossy().to_string())
}

pub fn auto_add_model_to_config(settings: &Settings, file_path: &Path) -> Result<bool, String> {
    let Some(cfg_path) = resolve_cfg_path(settings) else {
        return Ok(false);
    };
    let mut cfg = read_json_with_comments(&cfg_path)?;
    let cfg_dir = cfg_path.parent().unwrap_or_else(|| Path::new("."));
    let target_key = normalize_path_key(&file_path.to_string_lossy());

    let models = cfg
        .as_object_mut()
        .ok_or_else(|| "Invalid config root".to_string())?
        .entry("models")
        .or_insert_with(|| json!([]))
        .as_array_mut()
        .ok_or_else(|| "models is not an array".to_string())?;

    for m in models.iter() {
        if let Some(rel) = m.get("model").and_then(|v| v.as_str()) {
            let abs = if Path::new(rel).is_absolute() {
                PathBuf::from(rel)
            } else {
                cfg_dir.join(rel)
            };
            if normalize_path_key(&abs.to_string_lossy()) == target_key {
                return Ok(true); // already present
            }
        }
    }

    let rel = file_path
        .strip_prefix(cfg_dir)
        .map(|p| p.to_string_lossy().replace('\\', "/"))
        .unwrap_or_else(|_| file_path.to_string_lossy().replace('\\', "/"));
    let alias = file_path
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "model".to_string());

    models.push(json!({
        "alias": alias,
        "model": rel,
        "max-running": settings.slots.max(1),
        "max-context": 131072,
        "kv": "int8",
        "vision": "dynamic"
    }));
    let bak = PathBuf::from(format!("{}.bak", cfg_path.display()));
    let _ = fs::copy(&cfg_path, &bak);
    write_engine_config(&cfg_path, &cfg)?;
    Ok(true)
}

pub fn delete_engine_version(path: &str, active_dir: &str) -> Result<(), String> {
    let p = PathBuf::from(path);
    if !p.is_dir() {
        return Err("Directory does not exist".to_string());
    }
    if !active_dir.is_empty() && normalize_path_key(path) == normalize_path_key(active_dir) {
        return Err("Cannot delete currently active engine version; switch to another version first".to_string());
    }
    if find_exe_in_dir(&p).is_none() {
        return Err("Refusing to delete directory that does not contain a Basalt binary".to_string());
    }
    fs::remove_dir_all(&p).map_err(|e| format!("Failed to delete {}: {e}", p.display()))
}

pub fn run_basalt_doctor(settings: &Settings, engine_dir_opt: Option<&str>) -> Result<Value, String> {
    let dir = engine_dir_opt
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .or_else(|| resolve_active_engine_dir(settings))
        .ok_or_else(|| "Engine directory not found".to_string())?;
    let exe = find_exe_in_dir(&dir)
        .ok_or_else(|| format!("basalt executable not found in {}", dir.display()))?;

    let mut cmd = Command::new(&exe);
    cmd.args(["doctor", "--json"]).current_dir(&dir);
    let venv_win = dir.join(".venv/Scripts/python.exe");
    let venv_unix = dir.join(".venv/bin/python");
    if venv_win.is_file() {
        cmd.args(["--python", &venv_win.to_string_lossy()]);
    } else if venv_unix.is_file() {
        cmd.args(["--python", &venv_unix.to_string_lossy()]);
    }
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd.output().map_err(|e| format!("Failed to run doctor: {e}"))?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    let combined = format!("{stdout}{stderr}").trim().to_string();

    if let Some(idx) = combined.find('{') {
        if let Ok(parsed) = serde_json::from_str::<Value>(&combined[idx..]) {
            let ok = parsed.get("ok").and_then(|v| v.as_bool()).unwrap_or(out.status.success());
            let checks = parsed.get("checks").cloned().unwrap_or_else(|| json!([]));
            let python_exe = parsed
                .pointer("/python/executable")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            let mut lines = Vec::new();
            if let Some(arr) = checks.as_array() {
                for ck in arr {
                    let st = ck.get("status").and_then(|v| v.as_str()).unwrap_or("info");
                    let id = ck.get("id").and_then(|v| v.as_str()).unwrap_or("check");
                    let msg = ck.get("message").and_then(|v| v.as_str()).unwrap_or("");
                    let tag = if st == "ok" { "[OK]" } else if st == "warn" { "[WARN]" } else { "[FAIL]" };
                    lines.push(format!("{tag} {id}: {msg}"));
                }
            }
            let readable = if lines.is_empty() { combined.clone() } else { lines.join("\n") };
            return Ok(json!({
                "ok": ok,
                "code": out.status.code().unwrap_or(-1),
                "output": readable,
                "checks": checks,
                "python": python_exe,
                "dir": dir.to_string_lossy().to_string(),
            }));
        }
    }

    // Fallback to plain `basalt doctor` if --json wasn't supported
    let mut cmd2 = Command::new(&exe);
    cmd2.arg("doctor").current_dir(&dir);
    if venv_win.is_file() {
        cmd2.args(["--python", &venv_win.to_string_lossy()]);
    } else if venv_unix.is_file() {
        cmd2.args(["--python", &venv_unix.to_string_lossy()]);
    }
    #[cfg(windows)]
    cmd2.creation_flags(CREATE_NO_WINDOW);
    let out2 = cmd2.output().unwrap_or(out);
    let txt2 = format!(
        "{}{}",
        String::from_utf8_lossy(&out2.stdout),
        String::from_utf8_lossy(&out2.stderr)
    )
    .trim()
    .to_string();

    Ok(json!({
        "ok": out2.status.success(),
        "code": out2.status.code().unwrap_or(-1),
        "output": txt2,
        "checks": [],
        "python": "",
        "dir": dir.to_string_lossy().to_string(),
    }))
}

// ---------------------------------------------------------------- Local Engine Docs Reader

pub fn list_local_docs(settings: &Settings) -> Vec<Value> {
    let Some(root) = resolve_active_engine_dir(settings) else {
        return Vec::new();
    };
    let docs_root = if root.join("docs").is_dir() {
        root.join("docs")
    } else {
        root.clone()
    };
    let mut out = Vec::new();
    collect_md_files(&docs_root, &docs_root, 0, &mut out);
    out.sort_by(|a, b| {
        let pa = a.get("path").and_then(|v| v.as_str()).unwrap_or("");
        let pb = b.get("path").and_then(|v| v.as_str()).unwrap_or("");
        let rank = |p: &str| {
            if p == "models/index.md" || p == "README.md" {
                0
            } else if p.starts_with("changelog/") {
                3
            } else if p.contains('/') {
                1
            } else {
                2
            }
        };
        rank(pa).cmp(&rank(pb)).then_with(|| pa.cmp(pb))
    });
    out
}

fn collect_md_files(base: &Path, dir: &Path, depth: usize, out: &mut Vec<Value>) {
    if depth > 4 {
        return;
    }
    let Ok(rd) = fs::read_dir(dir) else { return };
    for ent in rd.flatten() {
        let p = ent.path();
        let nm = ent.file_name().to_string_lossy().to_string();
        if nm.starts_with('.') || nm == "node_modules" || nm == ".venv" || nm == "bin" {
            continue;
        }
        if p.is_dir() {
            collect_md_files(base, &p, depth + 1, out);
        } else if nm.to_ascii_lowercase().ends_with(".md") {
            let rel = p
                .strip_prefix(base)
                .map(|r| r.to_string_lossy().replace('\\', "/"))
                .unwrap_or(nm);
            out.push(json!({ "path": rel, "title": rel }));
        }
    }
}

pub fn read_local_doc(settings: &Settings, rel_path: &str) -> Result<String, String> {
    let root = resolve_active_engine_dir(settings)
        .ok_or_else(|| "Engine directory not found".to_string())?;
    let clean = rel_path.trim().trim_start_matches('/').replace('\\', "/");
    if clean.contains("..") {
        return Err("Invalid doc path".to_string());
    }
    let candidates = [
        root.join("docs").join(&clean),
        root.join(&clean),
    ];
    for c in candidates {
        if c.is_file() {
            return fs::read_to_string(&c).map_err(|e| e.to_string());
        }
    }
    Err(format!("Local document not found: {clean}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn engine_exe_matcher_never_matches_launcher() {
        assert!(is_basalt_engine_exe_name("basalt.exe"));
        assert!(is_basalt_engine_exe_name("BASALT.EXE"));
        assert!(is_basalt_engine_exe_name("basalt"));
        assert!(!is_basalt_engine_exe_name("basalt-launcher.exe"));
        assert!(!is_basalt_engine_exe_name("Basalt-Launcher.exe"));
        assert!(!is_basalt_engine_exe_name("basalt_launcher.exe"));
        assert!(!is_basalt_engine_exe_name(""));
    }

    #[test]
    fn root_pid_script_excludes_self_and_launcher() {
        let ps = build_find_basalt_root_ps(2222, 1111);
        assert!(ps.contains("$self=1111;"));
        assert!(ps.contains("$pp -eq $self"));
        assert!(ps.contains("$nm.Contains('launcher')"));
        assert!(ps.contains("$nm -eq 'basalt.exe'"));
        assert!(!ps.contains("StartsWith('basalt')"));
    }

    #[test]
    fn infers_engine_dir_and_config_from_cmdline() {
        let p1 = Path::new("/opt/Basalt/engine/basalt-v0.12.0/bin/basalt");
        assert_eq!(
            infer_engine_dir_from_exe_path(p1),
            Some(PathBuf::from("/opt/Basalt/engine/basalt-v0.12.0"))
        );
        let p2 = Path::new("/opt/Basalt/engine/basalt-v0.12.0/.venv/bin/python");
        assert_eq!(
            infer_engine_dir_from_exe_path(p2),
            Some(PathBuf::from("/opt/Basalt/engine/basalt-v0.12.0"))
        );
        assert_eq!(
            parse_config_arg_from_cmdline(
                r#"basalt.exe serve --config "D:\My Basalt\basalt_config.json" --api-key abc"#
            ),
            Some(r"D:\My Basalt\basalt_config.json".to_string())
        );
        assert_eq!(
            parse_config_arg_from_cmdline("basalt serve --config=/data/basalt_config.json"),
            Some("/data/basalt_config.json".to_string())
        );
    }

    #[test]
    fn discovers_nested_engine_subdir_and_parent_config() {
        let root = std::env::temp_dir().join(format!("basalt-disc-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let launcher_dir = root.join("basalt-launcher");
        let eng_bin = launcher_dir.join("engine/basalt-v0.12.0/bin");
        let models_dir = root.join("models");
        fs::create_dir_all(&eng_bin).unwrap();
        fs::create_dir_all(&models_dir).unwrap();
        fs::write(eng_bin.join("basalt"), b"fake").unwrap();
        fs::write(eng_bin.join("basalt.exe"), b"fake").unwrap();
        fs::write(root.join("basalt_config.json"), r#"{"models": []}"#).unwrap();

        let disc = discover_in_roots(&[launcher_dir.clone(), root.clone()], None, None, &[]);
        assert!(disc.engine_dir.ends_with("basalt-v0.12.0"), "got {}", disc.engine_dir);
        assert!(disc.config.ends_with("basalt_config.json"), "got {}", disc.config);
        assert!(disc.models_dir.ends_with("models"), "got {}", disc.models_dir);

        let _ = fs::remove_dir_all(&root);
    }
}

