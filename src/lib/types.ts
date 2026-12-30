export type Lang = "zh" | "en";
export type Theme = "light" | "dark";

export type NavKey = "ov" | "slots" | "hw" | "eng" | "models" | "run" | "chat" | "svc" | "set";
export type TabKey =
  | "ov"
  | "slots"
  | "hw"
  | "eng"
  | "models"
  | "lib"
  | "bench"
  | "docs"
  | "tools"
  | "chat"
  | "svc"
  | "req"
  | "logs"
  | "set";

export interface Settings {
  upstream: string;
  api_key: string;
  lang: Lang;
  slots: number;
  models: string[];
  bench: BenchSaved | null;
  engine_cmd: string;
  engine_cwd: string;
  engine_dir: string;
  engine_stop_cmd: string;
  engine_config: string;
  models_dir: string;
  watchdog_stop_cmd: string;
  watchdog_start_cmd: string;
  close_action: "ask" | "exit" | "hide";
  theme: Theme;
  ui_scale: number;
  autostart: boolean;
  auto_model: string;
  auto_check_update: boolean;
  skip_version: string;
  pending_update: string;
  pending_version: string;
  hub_source: "auto" | "msapi" | "ms" | "hf-mirror" | "hf";
}

export interface GpuInfo {
  index: number;
  name: string;
  mem_total?: number | null;
  mem_used?: number | null;
  util?: number | null;
  temp?: number | null;
  driver?: string | null;
  power?: number | null;
  power_limit?: number | null;
  pcie_gen?: number | null;
  pcie_gen_max?: number | null;
  pcie_width?: number | null;
  sm_clock?: number | null;
  mem_clock?: number | null;
}

export interface DiskInfo {
  letter: string;
  total: number;
  free: number;
}

export interface HardwareData {
  gpus: GpuInfo[];
  cpu?: number | null;
  ram_used?: number | null;
  ram_total?: number | null;
  cpu_name?: string | null;
  cores?: number | null;
  threads?: number | null;
  disks?: DiskInfo[];
}

export interface HardwarePayload {
  data: HardwareData;
  hist: Array<{
    index: number;
    util: number[];
    power: number[];
    temp: number[];
    mem_used: number[];
  }>;
  other: {
    cpu: number[];
    ram: number[];
  };
}

export interface PortPidInfo {
  port: number;
  pid: number;
  name: string;
  is_engine: boolean;
}

export interface EngineProcessState {
  state: "idle" | "starting" | "running" | "ready" | "stopping" | "failed";
  pid: number | null;
  started_at: number | null;
  ready_s: number | null;
  last_error: string;
  last_cmd: string;
  port_pid: PortPidInfo | null;
}

export interface EngineSnapshot {
  engine?: {
    model?: string;
    batch_slots?: number;
    running?: number;
    context?: number;
    max_context?: number;
    context_length?: number;
    n_ctx?: number;
    elastic_kv_ceiling?: number;
    expert_slots?: number;
    expert_total?: number;
    spill?: { bytes?: number; experts?: number } | null;
    version?: string;
    state?: string;
    pid?: number;
    [key: string]: unknown;
  };
  live?: {
    state?: string;
    phase?: string;
    tok_s?: number;
    prefill_tok_s?: number;
    prefill_tok_s_mean?: number;
    generated?: number;
    prompt_tokens?: number;
    elapsed_s?: number;
    queued?: number;
    slots?: { total?: number; active?: number };
    [key: string]: unknown;
  };
  best?: {
    tok_s?: number;
    prefill_tok_s?: number;
    decode?: { id?: string | number; tok_s?: number; output_tokens?: number };
    prefill?: { id?: string | number; tok_s?: number; read_tokens?: number };
  };
  totals?: {
    requests?: number;
    prompt_tokens?: number;
    generated_tokens?: number;
  };
  history?: {
    tok_s?: number[];
    prefill_tok_s_mean?: number[];
  };
  experts_map?: {
    total?: number;
    tier?: number[];
    routed?: boolean[];
  };
  models?: Array<{
    id: string;
    status?: { value?: string };
    asleep?: boolean;
    source?: string;
    context_length?: number;
    meta?: { n_ctx?: number };
  }>;
  slots?: Array<{
    id: number;
    is_processing?: boolean;
    ctx_used?: number;
    n_ctx?: number;
    tok_s?: number;
    path?: string;
    hit?: { vram?: number; peer?: number; cpu?: number; lookups_s?: number } | null;
    drafts_offered?: number;
    drafts_accepted?: number;
    draft_len?: number;
    generated?: number;
    ttft_s?: number;
    prompt_ms?: number;
    accept_pos?: number[];
  }>;
  hardware?: HardwareData;
  hardware_static?: {
    gpus?: Array<{ name?: string }>;
    cpu_name?: string;
    cores?: number;
    threads?: number;
    driver?: string;
  };
  requests?: MonitorRequest[] | number;
}

export interface MonitorRequest {
  id: string | number;
  started_at?: number;
  finished_at?: number;
  path?: string;
  model?: string;
  state?: string;
  first_token_s?: number;
  wallclock_s?: number;
  decode_tok_s?: number;
  prompt_ms?: number;
  reused?: number;
  hit_rate?: number;
  pcie_share?: number;
  ssd_share?: number;
  usage?: {
    prompt_tokens?: number;
    input_tokens?: number;
    completion_tokens?: number;
    output_tokens?: number;
    prompt_tokens_details?: { cached_tokens?: number };
  };
  timings?: {
    prompt_n?: number;
    cache_n?: number;
    predicted_n?: number;
    predicted_per_second?: number;
    prompt_per_second?: number;
    draft_n?: number;
    draft_n_accepted?: number;
  };
}

export interface SavingsSummary {
  today_cost: number;
  today_reqs: number;
  today_in: number;
  today_out: number;
  today_cache: number;
  week_cost: number;
  week_reqs: number;
  week_in?: number;
  week_out?: number;
  week_cache?: number;
  week_tokens: number;
  total_cost?: number;
  total_reqs?: number;
  total_in?: number;
  total_out?: number;
  total_cache?: number;
  total_tokens?: number;
  total_days?: number;
  days: Array<{
    date: string;
    label: string;
    cost: number;
    reqs: number;
    in_tok: number;
    out_tok: number;
  }>;
}

export interface PriceRate {
  in: number;
  out: number;
  cache_hit: number;
}

export interface PricesDoc {
  _note?: string;
  default: PriceRate;
  models: Record<string, PriceRate>;
}

export interface LogEntry {
  t: number;
  src: string;
  lvl: string;
  msg: string;
}

export interface LocalModelFile {
  name: string;
  rel: string;
  path: string;
  size: number;
  in_cfg: boolean;
  alias: string | null;
  valid: boolean;
  version: number;
}

export interface EngineVersionInfo {
  path: string;
  name: string;
  version: string;
  exe: string;
  valid: boolean;
  has_venv: boolean;
  has_cublas: boolean;
  active: boolean;
  newest: boolean;
}

export interface EnvCheckItem {
  id: string;
  ok: boolean;
  warn: boolean;
  detail: string;
}

export interface EngineCacheState {
  loaded: boolean;
  loading: boolean;
  versions: EngineVersionInfo[];
  activeVer: string;
  portPid: PortPidInfo | null;
  cfgPath: string;
  cfgObj: Record<string, unknown> | null;
  cfgErr: string;
  cfgDirty: boolean;
  checks: EnvCheckItem[];
}

export interface DownloadProgress {
  id: string;
  state: "downloading" | "paused" | "done" | "error";
  filename: string;
  remote_filename?: string;
  repo?: string;
  repo_source?: string;
  source?: string;
  source_key?: string;
  done?: number;
  total?: number;
  speed?: number;
  eta_s?: number | null;
  path?: string;
  error?: string;
}

export interface PartialDownload {
  filename: string;
  bytes: number;
  path: string;
  id?: string;
  repo?: string;
  repo_source?: string;
  remote_filename?: string;
  total?: number;
}

export interface HubStorageInfo {
  models_dir: string;
  disk_free: number;
  disk_total: number;
  local_files: string[];
  partials: PartialDownload[];
}

export interface EngineDownloadProgress {
  done: number;
  total: number;
  speed: number;
  stage: "dl" | "unzip" | "repair_uv" | "repair_venv" | "repair_cublas" | "repair_doctor" | "repair_done" | "repair_error" | "done";
  state: "downloading" | "unzipping" | "repairing" | "done" | "cancelled" | "error";
  detail?: string;
  path?: string;
}

export interface EngineRepairProgress {
  path: string;
  step: "uv" | "venv" | "cublas" | "doctor" | "done" | "error";
  status: "running" | "done" | "error";
  detail: string;
  log?: string;
}

export interface LauncherDownloadProgress {
  done?: number;
  total?: number;
  speed?: number;
  stage?: string;
  state: "downloading" | "extracting" | "done" | "error";
  error?: string;
}

export interface BenchRowResult {
  tps: number;
  n: number;
  acc?: number | null;
  len?: number | null;
  est?: boolean;
}

export interface BenchSaved {
  at: number;
  model: string;
  rows: Record<string, BenchRowResult>;
}

export interface ReleaseInfo {
  tag: string;
  published?: string | null;
  body: string;
  url: string;
  assets: Array<{ name: string; url: string; size: number }>;
}

export interface UpdateCheckResult {
  state: "latest" | "outdated" | "unknown";
  local: string;
  latest: string | null;
  release: ReleaseInfo | null;
  asset_name?: string | null;
  asset_size?: number | null;
}

export interface BootstrapPayload {
  version: string;
  data_dir: string;
  local_mode: boolean;
  lan_ip: string;
  autostart: boolean;
  settings: Settings;
  connected: boolean;
  engine_proc: EngineProcessState;
  state_snapshot: EngineSnapshot | null;
  status: Record<string, unknown> | null;
  health: Record<string, unknown> | null;
  props: Record<string, unknown> | null;
  monitor: { requests?: MonitorRequest[]; capacity?: number } | null;
  savings: SavingsSummary;
  hw: HardwarePayload | null;
}

export interface ChatMsg {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning?: string;
  imageUrl?: string;
  meta?: string;
}

export interface HubRepo {
  id: string;
  name: string;
  author: string;
  downloads: number;
  likes: number;
  source: string;
  sources?: string[];
  tags?: string[];
  is_official?: boolean;
  url?: string;
}

export interface HubFile {
  name: string;
  size: number;
  url?: string;
  source_key?: string;
  source_label?: string;
}

export interface SourceProbe {
  key: string;
  label: string;
  label_en: string;
  ok: boolean;
  ms: number | null;
  error: string;
}

export interface HubCacheState {
  loaded: boolean;
  query: string;
  limit: number;
  repos: HubRepo[];
  selectedRepo: string;
  files: HubFile[];
  probes: SourceProbe[];
  storage: HubStorageInfo | null;
}

export interface ConfirmOptions {
  title: string;
  message: string;
  detail?: string;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
}

