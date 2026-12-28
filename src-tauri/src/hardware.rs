use serde::{Deserialize, Serialize};
use std::collections::{HashMap, VecDeque};
use std::process::Command;
use sysinfo::{Disks, System};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GpuInfo {
    pub index: u32,
    pub name: String,
    pub mem_total: Option<u64>,
    pub mem_used: Option<u64>,
    pub util: Option<u32>,
    pub temp: Option<u32>,
    pub driver: Option<String>,
    pub power: Option<f64>,
    pub power_limit: Option<f64>,
    pub pcie_gen: Option<u32>,
    pub pcie_gen_max: Option<u32>,
    pub pcie_width: Option<u32>,
    pub sm_clock: Option<u32>,
    pub mem_clock: Option<u32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiskInfo {
    pub letter: String,
    pub total: u64,
    pub free: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareData {
    pub gpus: Vec<GpuInfo>,
    pub cpu: f32,
    pub ram_used: u64,
    pub ram_total: u64,
    pub cpu_name: String,
    pub cores: usize,
    pub threads: usize,
    pub disks: Vec<DiskInfo>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GpuHistory {
    pub index: u32,
    pub util: Vec<u32>,
    pub power: Vec<f64>,
    pub temp: Vec<u32>,
    pub mem_used: Vec<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OtherHistory {
    pub cpu: Vec<f32>,
    pub ram: Vec<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwarePayload {
    pub data: HardwareData,
    pub hist: Vec<GpuHistory>,
    pub other: OtherHistory,
}

#[derive(Default)]
struct GpuRing {
    util: VecDeque<u32>,
    power: VecDeque<f64>,
    temp: VecDeque<u32>,
    mem_used: VecDeque<u64>,
}

pub struct HardwareSampler {
    sys: System,
    disks: Disks,
    cpu_hist: VecDeque<f32>,
    ram_hist: VecDeque<f64>,
    gpu_hist: HashMap<u32, GpuRing>,
    last_disks_refresh: std::time::Instant,
    cached_disks: Vec<DiskInfo>,
    cached_cpu_name: String,
    cached_cores: usize,
    cached_threads: usize,
    nvidia_missing: bool,
}

impl HardwareSampler {
    pub fn new() -> Self {
        let mut sys = System::new_all();
        sys.refresh_cpu_usage();
        sys.refresh_memory();
        let cpu_name = sys
            .cpus()
            .first()
            .map(|c| c.brand().trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "CPU".to_string());
        let threads = sys.cpus().len().max(1);
        let cores = sys.physical_core_count().unwrap_or(threads);
        let disks = Disks::new_with_refreshed_list();
        let cached_disks = extract_disks(&disks);

        Self {
            sys,
            disks,
            cpu_hist: VecDeque::with_capacity(64),
            ram_hist: VecDeque::with_capacity(64),
            gpu_hist: HashMap::new(),
            last_disks_refresh: std::time::Instant::now(),
            cached_disks,
            cached_cpu_name: cpu_name,
            cached_cores: cores,
            cached_threads: threads,
            nvidia_missing: false,
        }
    }

    pub fn sample(&mut self) -> HardwarePayload {
        self.sys.refresh_cpu_usage();
        self.sys.refresh_memory();

        let cpu = (self.sys.global_cpu_usage() * 10.0).round() / 10.0;
        let ram_total = self.sys.total_memory();
        let ram_used = self.sys.used_memory();

        if self.last_disks_refresh.elapsed().as_secs() >= 20 {
            self.disks.refresh(true);
            self.cached_disks = extract_disks(&self.disks);
            self.last_disks_refresh = std::time::Instant::now();
        }

        let gpus = if self.nvidia_missing {
            Vec::new()
        } else {
            match query_nvidia_smi() {
                Some(list) => list,
                None => {
                    self.nvidia_missing = true;
                    Vec::new()
                }
            }
        };

        push_cap(&mut self.cpu_hist, cpu, 60);
        if ram_total > 0 {
            push_cap(
                &mut self.ram_hist,
                ((ram_used as f64 / ram_total as f64) * 10000.0).round() / 10000.0,
                60,
            );
        }

        for g in &gpus {
            let ring = self.gpu_hist.entry(g.index).or_default();
            if let Some(u) = g.util {
                push_cap(&mut ring.util, u, 60);
            }
            if let Some(p) = g.power {
                push_cap(&mut ring.power, p, 60);
            }
            if let Some(t) = g.temp {
                push_cap(&mut ring.temp, t, 60);
            }
            if let Some(m) = g.mem_used {
                push_cap(&mut ring.mem_used, m, 60);
            }
        }

        let mut hist: Vec<GpuHistory> = self
            .gpu_hist
            .iter()
            .map(|(&idx, r)| GpuHistory {
                index: idx,
                util: r.util.iter().copied().collect(),
                power: r.power.iter().copied().collect(),
                temp: r.temp.iter().copied().collect(),
                mem_used: r.mem_used.iter().copied().collect(),
            })
            .collect();
        hist.sort_by_key(|h| h.index);

        HardwarePayload {
            data: HardwareData {
                gpus,
                cpu,
                ram_used,
                ram_total,
                cpu_name: self.cached_cpu_name.clone(),
                cores: self.cached_cores,
                threads: self.cached_threads,
                disks: self.cached_disks.clone(),
            },
            hist,
            other: OtherHistory {
                cpu: self.cpu_hist.iter().copied().collect(),
                ram: self.ram_hist.iter().copied().collect(),
            },
        }
    }
}

fn push_cap<T>(q: &mut VecDeque<T>, val: T, cap: usize) {
    q.push_back(val);
    while q.len() > cap {
        q.pop_front();
    }
}

fn extract_disks(disks: &Disks) -> Vec<DiskInfo> {
    let mut out = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for d in disks.list() {
        let mp = d.mount_point().to_string_lossy().to_string();
        if mp.is_empty() || d.total_space() == 0 {
            continue;
        }
        #[cfg(windows)]
        let label = mp.trim_end_matches('\\').to_string();
        #[cfg(not(windows))]
        let label = mp.clone();

        if seen.insert(label.clone()) {
            out.push(DiskInfo {
                letter: label,
                total: d.total_space(),
                free: d.available_space(),
            });
        }
    }
    out.sort_by(|a, b| a.letter.cmp(&b.letter));
    out
}

fn run_smi(fields: &str) -> Result<String, bool> {
    let mut cmd = Command::new("nvidia-smi");
    cmd.args([
        &format!("--query-gpu={fields}"),
        "--format=csv,noheader,nounits",
    ]);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    match cmd.output() {
        Ok(out) if out.status.success() => Ok(String::from_utf8_lossy(&out.stdout).to_string()),
        Ok(_) => Err(false),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Err(true),
        Err(_) => Err(false),
    }
}

/// Returns None only if nvidia-smi executable is completely missing.
pub fn query_nvidia_smi() -> Option<Vec<GpuInfo>> {
    let ext = "index,name,memory.total,memory.used,utilization.gpu,temperature.gpu,driver_version,power.draw,power.limit,pcie.link.gen.current,pcie.link.gen.max,pcie.link.width.current,clocks.sm,clocks.mem";
    let basic = "index,name,memory.total,memory.used,utilization.gpu,temperature.gpu,driver_version";

    let raw = match run_smi(ext) {
        Ok(s) if !s.trim().is_empty() => s,
        Err(true) => return None,
        _ => match run_smi(basic) {
            Ok(s) => s,
            Err(true) => return None,
            Err(false) => return Some(Vec::new()),
        },
    };

    let mut gpus = Vec::new();
    for line in raw.lines() {
        let parts: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
        if parts.len() < 7 {
            continue;
        }
        let Ok(index) = parts[0].parse::<u32>() else {
            continue;
        };
        let pf = |i: usize| parts.get(i).and_then(|s| s.parse::<f64>().ok());
        let pu = |i: usize| pf(i).map(|v| v.max(0.0).round() as u32);
        let mt = pf(2).map(|v| (v * 1_048_576.0) as u64);
        let mu = pf(3).map(|v| (v * 1_048_576.0) as u64);

        gpus.push(GpuInfo {
            index,
            name: parts[1].to_string(),
            mem_total: mt,
            mem_used: mu,
            util: pu(4),
            temp: pu(5),
            driver: (!parts[6].is_empty()).then(|| parts[6].to_string()),
            power: pf(7),
            power_limit: pf(8),
            pcie_gen: pu(9),
            pcie_gen_max: pu(10),
            pcie_width: pu(11),
            sm_clock: pu(12),
            mem_clock: pu(13),
        });
    }
    Some(gpus)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RecommendParams {
    pub vram_reserve_mib: u32,
    pub ram_reserve_mib: u32,
    pub resident_gib: u32,
    pub max_context: u32,
}

pub fn recommend_params(hw: Option<&HardwareData>) -> RecommendParams {
    let mut out = RecommendParams {
        vram_reserve_mib: 1024,
        ram_reserve_mib: 4096,
        resident_gib: 4,
        max_context: 524_288,
    };
    if let Some(h) = hw {
        let vram_gib = h
            .gpus
            .first()
            .and_then(|g| g.mem_total)
            .map(|b| b as f64 / 1_073_741_824.0)
            .unwrap_or(0.0);
        if vram_gib > 0.0 {
            let res = ((vram_gib * 0.08).round() * 1024.0) as u32 / 256 * 256;
            out.vram_reserve_mib = res.clamp(512, 4096);
            let for_exp = (vram_gib - 2.5 - (out.vram_reserve_mib as f64 / 1024.0)).max(0.0);
            out.resident_gib = (for_exp.round() as u32).clamp(1, 64);
            if vram_gib < 8.0 {
                out.max_context = 131_072;
            } else if vram_gib < 11.0 {
                out.max_context = 262_144;
            }
        }
        let ram_gib = h.ram_total as f64 / 1_073_741_824.0;
        if ram_gib > 0.0 {
            let res = ((ram_gib * 0.12).round() * 1024.0) as u32 / 256 * 256;
            out.ram_reserve_mib = res.clamp(1024, 16_384);
        }
    }
    out
}
