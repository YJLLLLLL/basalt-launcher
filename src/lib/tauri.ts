import { invoke as tauriInvoke } from "@tauri-apps/api/core";
import { listen as tauriListen, type UnlistenFn } from "@tauri-apps/api/event";
import type { BootstrapPayload, Settings } from "./types";

export const isTauriEnv = (): boolean =>
  typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

const MOCK_SETTINGS: Settings = {
  upstream: "http://127.0.0.1:8080",
  api_key: "",
  lang: "zh",
  slots: 6,
  models: [],
  bench: {
    at: Date.now() / 1000 - 3600,
    model: "Qwen3-235B-A22B",
    rows: {
      conv: { tps: 48.6, n: 620, acc: 72, len: 3.8 },
      struct: { tps: 54.2, n: 1840, acc: 81, len: 4.4 },
      prose: { tps: 46.1, n: 710, acc: 68, len: 3.5 },
      prefill: { tps: 1620, n: 16700 },
    },
  },
  engine_cmd: "",
  engine_cwd: "",
  engine_dir: "D:\\Workspace\\Basalt\\basalt-v0.9.2",
  engine_stop_cmd: "",
  engine_config: "D:\\Workspace\\Basalt\\basalt_config.json",
  models_dir: "D:\\Workspace\\Basalt\\models",
  watchdog_stop_cmd: "",
  watchdog_start_cmd: "",
  close_action: "ask",
  theme: "light",
  ui_scale: 1.0,
  autostart: false,
  auto_model: "",
  auto_check_update: true,
  skip_version: "",
  pending_update: "",
  pending_version: "",
};

const MOCK_BOOTSTRAP: BootstrapPayload = {
  version: "2.0.0",
  data_dir: "D:\\Workspace\\Basalt\\basalt-launcher-data",
  local_mode: true,
  lan_ip: "192.168.1.24",
  autostart: false,
  settings: MOCK_SETTINGS,
  connected: true,
  engine_proc: {
    state: "ready",
    pid: 18420,
    started_at: Date.now() / 1000 - 1842,
    ready_s: 14.2,
    last_error: "",
    last_cmd: "basalt.exe serve --config basalt_config.json",
    port_pid: { port: 8080, pid: 18420, name: "basalt.exe", is_engine: true },
  },
  state_snapshot: {
    engine: {
      model: "Qwen3-235B-A22B-NVFP4",
      batch_slots: 6,
      context_length: 131072,
      version: "0.9.2",
    },
    live: {
      state: "generating",
      tok_s: 52.4,
      prefill_tok_s: 1580,
      generated: 428,
      elapsed_s: 8.2,
      slots: { total: 6, active: 2 },
    },
    best: { tok_s: 61.8, prefill_tok_s: 1940 },
    totals: { requests: 128, prompt_tokens: 482_000, generated_tokens: 146_000 },
    history: {
      tok_s: Array.from({ length: 48 }, (_, i) => 38 + Math.sin(i * 0.35) * 11 + (i % 5)),
      prefill_tok_s_mean: Array.from({ length: 48 }, (_, i) => 1250 + Math.cos(i * 0.25) * 280 + i * 5),
    },
    experts_map: {
      total: 128,
      tier: Array.from({ length: 128 }, (_, i) => (i < 82 ? 0 : i < 102 ? 1 : 2)),
      routed: Array.from({ length: 128 }, (_, i) => i % 9 === 0 || i % 17 === 2),
    },
    models: [
      { id: "Qwen3-235B-A22B-NVFP4", status: { value: "loaded" }, context_length: 131072 },
      { id: "DeepSeek-V4-Flash-NVFP4", status: { value: "unloaded" }, context_length: 131072 },
      { id: "Qwen4-35B-A3B-NVFP4", status: { value: "unloaded" }, context_length: 262144 },
    ],
    slots: [
      {
        id: 0,
        is_processing: true,
        ctx_used: 24500,
        n_ctx: 131072,
        tok_s: 52.4,
        path: "/v1/chat/completions",
        hit: { vram: 0.86, peer: 0.06, cpu: 0.08, lookups_s: 184 },
        drafts_offered: 240,
        drafts_accepted: 178,
        draft_len: 4.1,
        generated: 428,
        ttft_s: 0.31,
        prompt_ms: 290,
        accept_pos: [0.84, 0.72, 0.61, 0.51, 0.42, 0.34],
      },
      {
        id: 1,
        is_processing: true,
        ctx_used: 9800,
        n_ctx: 131072,
        tok_s: 49.1,
        path: "/v1/messages",
        hit: { vram: 0.91, peer: 0.04, cpu: 0.05, lookups_s: 160 },
        drafts_offered: 120,
        drafts_accepted: 94,
        draft_len: 4.5,
        generated: 214,
        ttft_s: 0.24,
        prompt_ms: 190,
        accept_pos: [0.88, 0.78, 0.66, 0.56, 0.48],
      },
      {
        id: 2,
        is_processing: false,
        ctx_used: 18200,
        n_ctx: 131072,
        tok_s: 0,
        hit: { vram: 0.89, peer: 0.03, cpu: 0.08, lookups_s: 0 },
        drafts_offered: 80,
        drafts_accepted: 54,
        draft_len: 3.6,
        generated: 310,
        ttft_s: 0.38,
        prompt_ms: 410,
        accept_pos: [0.76, 0.62, 0.50, 0.39],
      },
      { id: 3, is_processing: false, ctx_used: 0, n_ctx: 131072 },
    ],
  },
  status: {
    model: "Qwen3-235B-A22B-NVFP4",
    engine: "basalt 0.9.2",
    uptime_s: 4920,
    concurrency: { running: 2, serving: 6, queued: 0, preempted: 0 },
    context: { native: 131072, elastic_kv_ceiling: 262144 },
    vision: { enabled: true, available: true },
    structured_output: { method: "xgrammar", constrained_decoding: true },
    dialects: ["OpenAI", "Anthropic", "Responses"],
    cache_max_tokens: 131072,
    last_timings: { prompt_per_second: 1580, predicted_per_second: 52.4, draft_n: 240, draft_n_accepted: 178 },
  },
  health: { loading: false, max_context: 131072 },
  props: { default_generation_settings: { params: { temperature: 0.7, top_p: 0.95, max_tokens: 2048 } } },
  monitor: {
    capacity: 100,
    requests: [
      {
        id: "req-1042",
        started_at: Date.now() / 1000 - 45,
        path: "/v1/chat/completions",
        model: "Qwen3-235B-A22B-NVFP4",
        state: "completed",
        first_token_s: 0.28,
        wallclock_s: 6.4,
        usage: { prompt_tokens: 4820, completion_tokens: 340, prompt_tokens_details: { cached_tokens: 3200 } },
        timings: { prompt_n: 4820, cache_n: 3200, predicted_n: 340, predicted_per_second: 53.1 },
      },
      {
        id: "req-1041",
        started_at: Date.now() / 1000 - 180,
        path: "/v1/messages",
        model: "Qwen3-235B-A22B-NVFP4",
        state: "completed",
        first_token_s: 0.34,
        wallclock_s: 11.2,
        usage: { prompt_tokens: 12400, completion_tokens: 580, prompt_tokens_details: { cached_tokens: 9600 } },
        timings: { prompt_n: 12400, cache_n: 9600, predicted_n: 580, predicted_per_second: 51.8 },
      },
    ],
  },
  savings: {
    today_cost: 42.68,
    today_reqs: 64,
    today_in: 382_000,
    today_out: 118_000,
    today_cache: 240_000,
    week_cost: 248.92,
    week_reqs: 412,
    week_tokens: 3_180_000,
    days: [
      { date: "2026-12-22", label: "12-22", cost: 28.4, reqs: 45, in_tok: 210000, out_tok: 64000 },
      { date: "2026-12-23", label: "12-23", cost: 35.1, reqs: 58, in_tok: 290000, out_tok: 88000 },
      { date: "2026-12-24", label: "12-24", cost: 41.2, reqs: 71, in_tok: 340000, out_tok: 102000 },
      { date: "2026-12-25", label: "12-25", cost: 22.8, reqs: 36, in_tok: 180000, out_tok: 52000 },
      { date: "2026-12-26", label: "12-26", cost: 39.6, reqs: 67, in_tok: 320000, out_tok: 94000 },
      { date: "2026-12-27", label: "12-27", cost: 39.14, reqs: 71, in_tok: 350000, out_tok: 101000 },
      { date: "2026-12-28", label: "12-28", cost: 42.68, reqs: 64, in_tok: 382000, out_tok: 118000 },
    ],
  },
  hw: {
    data: {
      cpu: 26.4,
      ram_used: 58 * 1_073_741_824,
      ram_total: 128 * 1_073_741_824,
      cpu_name: "AMD Ryzen 9 9950X 16-Core Processor",
      cores: 16,
      threads: 32,
      gpus: [
        {
          index: 0,
          name: "NVIDIA GeForce RTX 4090",
          mem_used: 20.6 * 1_073_741_824,
          mem_total: 24 * 1_073_741_824,
          util: 86,
          temp: 64,
          power: 332,
          power_limit: 450,
          driver: "572.42",
          pcie_gen: 4,
          pcie_gen_max: 4,
          pcie_width: 16,
        },
      ],
      disks: [
        { letter: "D:", total: 2000 * 1_073_741_824, free: 1140 * 1_073_741_824 },
        { letter: "C:", total: 1000 * 1_073_741_824, free: 412 * 1_073_741_824 },
      ],
    },
    hist: [{ index: 0, util: [65, 72, 80, 86, 84, 88], power: [260, 290, 315, 332], temp: [58, 60, 63, 64], mem_used: [20e9, 20.6e9] }],
    other: {
      cpu: Array.from({ length: 30 }, (_, i) => 18 + Math.sin(i * 0.4) * 10 + (i % 4)),
      ram: Array.from({ length: 30 }, () => 0.453),
    },
  },
};

export async function invokeCmd<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (isTauriEnv()) {
    return tauriInvoke<T>(cmd, args);
  }
  // Browser-preview mock fallback so UI can be inspected outside Tauri
  if (cmd === "get_bootstrap") return MOCK_BOOTSTRAP as unknown as T;
  if (cmd === "update_settings") {
    Object.assign(MOCK_SETTINGS, (args?.patch as Record<string, unknown>) || {});
    return { settings: { ...MOCK_SETTINGS }, local_mode: true } as unknown as T;
  }
  if (cmd === "list_local_models") {
    return [
      { name: "Qwen3-235B-A22B-NVFP4.basalt", rel: "models/Qwen3-235B-A22B-NVFP4.basalt", path: "D:\\Workspace\\Basalt\\models\\Qwen3-235B-A22B-NVFP4.basalt", size: 118 * 1_073_741_824, in_cfg: true, alias: "qwen3-235b", valid: true, version: 2 },
      { name: "Qwen4-35B-A3B-NVFP4.basalt", rel: "models/Qwen4-35B-A3B-NVFP4.basalt", path: "D:\\Workspace\\Basalt\\models\\Qwen4-35B-A3B-NVFP4.basalt", size: 19.8 * 1_073_741_824, in_cfg: true, alias: "qwen4-35b-a3b", valid: true, version: 2 },
    ] as unknown as T;
  }
  if (cmd === "engine_discover") {
    return {
      discovered: { cwd: "D:\\Workspace\\Basalt", config: "D:\\Workspace\\Basalt\\basalt_config.json", engine_dir: "D:\\Workspace\\Basalt\\basalt-v0.9.2", exe: "D:\\Workspace\\Basalt\\basalt-v0.9.2\\bin\\basalt.exe", models_dir: "D:\\Workspace\\Basalt\\models" },
      versions: [{ path: "D:\\Workspace\\Basalt\\basalt-v0.9.2", name: "basalt-v0.9.2", version: "0.9.2", exe: "D:\\Workspace\\Basalt\\basalt-v0.9.2\\bin\\basalt.exe", valid: true, has_venv: true, has_cublas: true, active: true, newest: true }],
      port_pid: { port: 8080, pid: 18420, name: "basalt.exe", is_engine: true },
    } as unknown as T;
  }
  if (cmd === "engine_read_config") {
    return {
      path: "D:\\Workspace\\Basalt\\basalt_config.json",
      error: "",
      config: {
        server: { host: "0.0.0.0", port: 8080, "model-cache-mib": 4096 },
        engine: { "idle-sleep": 0, "conversation-cache-mib": 2048 },
        models: [
          { alias: "qwen3-235b", model: "models/Qwen3-235B-A22B-NVFP4.basalt", "max-running": 6, "max-context": 131072, kv: "int8", vision: "dynamic" },
        ],
      },
    } as unknown as T;
  }
  if (cmd === "engine_check_env") {
    return {
      checks: [
        { id: "gpu", ok: true, warn: false, detail: "NVIDIA GeForce RTX 4090 · 24.0 GiB · Driver 572.42" },
        { id: "exe", ok: true, warn: false, detail: "D:\\Workspace\\Basalt\\basalt-v0.9.2" },
        { id: "venv", ok: true, warn: false, detail: ".venv OK" },
        { id: "cublas", ok: true, warn: false, detail: "cuBLAS runtime available" },
        { id: "config", ok: true, warn: false, detail: "D:\\Workspace\\Basalt\\basalt_config.json" },
        { id: "models", ok: true, warn: false, detail: "2 .basalt file(s) found" },
        { id: "port", ok: true, warn: false, detail: "Port 8080 in use (engine running)" },
      ],
      recommend: { vram_reserve_mib: 2048, ram_reserve_mib: 15360, resident_gib: 19, max_context: 524288 },
    } as unknown as T;
  }
  if (cmd === "get_prices") {
    return {
      default: { in: 1.0, out: 4.0, cache_hit: 0.02 },
      models: {
        "deepseek-v4-pro": { in: 4.5, out: 13.5, cache_hit: 0.15 },
        "claude-sonnet": { in: 21.0, out: 105.0, cache_hit: 2.1 },
        "gpt-5": { in: 9.0, out: 72.0, cache_hit: 0.9 },
      },
    } as unknown as T;
  }
  if (cmd === "check_updates") {
    return { launcher: { state: "latest", local: "2.0.0", latest: "v2.0.0", release: null }, engine: null } as unknown as T;
  }
  return {} as T;
}

export async function listenEvent<T>(event: string, handler: (payload: T) => void): Promise<UnlistenFn> {
  if (isTauriEnv()) {
    return tauriListen<T>(event, (e) => handler(e.payload));
  }
  return () => {};
}
