import { invoke as tauriInvoke } from "@tauri-apps/api/core";
import { listen as tauriListen, type UnlistenFn } from "@tauri-apps/api/event";
import { open as tauriOpenDialog } from "@tauri-apps/plugin-dialog";
import { openUrl as tauriOpenUrl } from "@tauri-apps/plugin-opener";
import type { BootstrapPayload, Settings } from "./types";

export const isTauriEnv = (): boolean =>
  typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export async function openExternalUrl(url: string): Promise<void> {
  if (!url) return;
  if (isTauriEnv()) {
    try {
      await tauriOpenUrl(url);
      return;
    } catch {
      // fallback below
    }
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export async function pickPathDialog(opts: {
  directory?: boolean;
  filters?: Array<{ name: string; extensions: string[] }>;
  title?: string;
}): Promise<string | null> {
  if (!isTauriEnv()) return null;
  try {
    const res = await tauriOpenDialog({
      directory: Boolean(opts.directory),
      multiple: false,
      title: opts.title,
      filters: opts.filters,
    });
    return typeof res === "string" ? res : null;
  } catch {
    return null;
  }
}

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
  engine_dir: "D:\\Workspace\\Basalt\\basalt-v0.8.4",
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
  hub_source: "auto",
};

// Realistic 576-cell shallow->deep Basalt MoE expert distribution (~64% VRAM, ~6% RAM, ~30% SSD)
const MOCK_TIER_576 = Array.from({ length: 576 }, (_, i) => {
  const depth = i / 576; // 0 = shallow input layers, 1 = deep output layers
  const h = ((i * 2654435761) >>> 0) % 100;
  // Shallow layers stay hot in VRAM; middle transitions; deeper layers spill more to SSD while keeping hot VRAM pockets
  const vramCut = Math.round(92 - depth * 54 + Math.sin(depth * Math.PI * 5) * 9);
  const ramCut = Math.min(96, vramCut + (depth > 0.22 && depth < 0.85 ? 9 : 4));
  if (h < vramCut) return 0; // VRAM
  if (h < ramCut) return 2; // RAM
  return 3; // SSD
});
const MOCK_ROUTED_576 = Array.from({ length: 576 }, (_, i) => i % 23 === 0 || i % 41 === 3);

const MOCK_BOOTSTRAP: BootstrapPayload = {
  version: "2.1.4",
  data_dir: "D:\\Basalt\\basalt-launcher-data",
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
      context: 131072,
      max_context: 131072,
      elastic_kv_ceiling: 262144,
      expert_slots: 3910,
      expert_total: 10240,
      spill: { bytes: 8.6 * 1_073_741_824, experts: 2275 },
      version: "0.8.4",
    },
    live: {
      state: "generating",
      tok_s: 52.4,
      prefill_tok_s_mean: 1580,
      generated: 428,
      elapsed_s: 8.2,
      slots: { total: 6, active: 2 },
    },
    best: {
      decode: { id: "req-1042", tok_s: 61.8, output_tokens: 680 },
      prefill: { id: "req-1041", tok_s: 1940, read_tokens: 12400 },
    },
    totals: { requests: 128, prompt_tokens: 482_000, generated_tokens: 146_000 },
    history: {
      tok_s: Array.from({ length: 48 }, (_, i) => 38 + Math.sin(i * 0.35) * 11 + (i % 5)),
      prefill_tok_s_mean: Array.from({ length: 48 }, (_, i) => 1250 + Math.cos(i * 0.25) * 280 + i * 5),
    },
    experts_map: {
      total: 10240,
      tier: MOCK_TIER_576,
      routed: MOCK_ROUTED_576,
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
        hit: { vram: 0.87, peer: 0, cpu: 0.13, lookups_s: 184 },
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
        hit: { vram: 0.90, peer: 0, cpu: 0.10, lookups_s: 160 },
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
    engine: "basalt 0.8.4",
    version: "0.8.4",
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
        decode_tok_s: 53.1,
        prompt_ms: 290,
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
        decode_tok_s: 51.8,
        prompt_ms: 6390,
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
    week_in: 2_072_000,
    week_out: 619_000,
    week_cache: 1_380_000,
    week_tokens: 2_691_000,
    total_cost: 1286.45,
    total_reqs: 2418,
    total_in: 18_420_000,
    total_out: 4_860_000,
    total_cache: 11_200_000,
    total_tokens: 23_280_000,
    total_days: 38,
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

let mockMaximized = false;

const mockPartials = [
  {
    filename: "DeepSeek-V3.1-Terminus-NVFP4.basalt",
    bytes: Math.round(42.6 * 1_073_741_824),
    path: "D:\\Workspace\\Basalt\\models\\DeepSeek-V3.1-Terminus-NVFP4.basalt.part",
    id: "SC117/DeepSeek-V3.1-Terminus-Basalt/DeepSeek-V3.1-Terminus-NVFP4.basalt",
    repo: "SC117/DeepSeek-V3.1-Terminus-Basalt",
    repo_source: "hf-mirror",
    remote_filename: "DeepSeek-V3.1-Terminus-NVFP4.basalt",
    total: Math.round(342 * 1_073_741_824),
  },
];

const mockListeners = new Map<string, Set<(payload: unknown) => void>>();

function emitMockEvent(event: string, payload: unknown) {
  const set = mockListeners.get(event);
  if (!set) return;
  for (const fn of set) {
    try {
      fn(payload);
    } catch {
      // ignore
    }
  }
}

export async function invokeCmd<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (isTauriEnv()) {
    return tauriInvoke<T>(cmd, args);
  }
  if (cmd === "get_bootstrap") {
    const search = typeof window !== "undefined" ? window.location.search : "";
    if (search.includes("offline=1")) {
      return {
        ...MOCK_BOOTSTRAP,
        connected: false,
        state_snapshot: null,
        engine_proc: { ...MOCK_BOOTSTRAP.engine_proc, state: "idle", pid: null },
      } as unknown as T;
    }
    if (search.includes("ssd96=1") && MOCK_BOOTSTRAP.state_snapshot) {
      const tier96 = Array.from({ length: 576 }, (_, i) =>
        i === 7 || i === 35 || i === 37 ? 0 : i % 26 === 2 ? 2 : 3
      );
      return {
        ...MOCK_BOOTSTRAP,
        state_snapshot: {
          ...MOCK_BOOTSTRAP.state_snapshot,
          experts_map: {
            total: 10240,
            tier: tier96,
            routed: Array.from({ length: 576 }, () => false),
          },
        },
      } as unknown as T;
    }
    return MOCK_BOOTSTRAP as unknown as T;
  }
  if (cmd === "set_ui_zoom") {
    return null as unknown as T;
  }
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
      discovered: { cwd: "D:\\Basalt", config: "D:\\Basalt\\basalt_config.json", engine_dir: "D:\\Basalt\\basalt-v0.8.0-windows-x64", exe: "D:\\Basalt\\basalt-v0.8.0-windows-x64\\bin\\basalt.exe", models_dir: "D:\\Basalt\\models" },
      versions: [
        { path: "D:\\Basalt\\basalt-v0.11.0", name: "basalt-v0.11.0", version: "0.11.0", exe: "D:\\Basalt\\basalt-v0.11.0\\bin\\basalt.exe", valid: true, has_venv: false, has_cublas: true, active: false, newest: true },
        { path: "D:\\Basalt\\basalt-v0.8.0-windows-x64", name: "basalt-v0.8.0-windows-x64", version: "0.8.0", exe: "D:\\Basalt\\basalt-v0.8.0-windows-x64\\bin\\basalt.exe", valid: true, has_venv: true, has_cublas: true, active: true, newest: false },
        { path: "D:\\Basalt\\basalt-v0.7.3-windows-x64", name: "basalt-v0.7.3-windows-x64", version: "0.7.3", exe: "D:\\Basalt\\basalt-v0.7.3-windows-x64\\bin\\basalt.exe", valid: true, has_venv: true, has_cublas: true, active: false, newest: false },
      ],
      port_pid: { port: 8080, pid: 18420, name: "basalt.exe", is_engine: true },
      active_version: "0.8.0",
    } as unknown as T;
  }
  if (cmd === "engine_read_config") {
    return {
      path: "D:\\Basalt\\basalt_config.json",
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
        { id: "exe", ok: true, warn: false, detail: "D:\\Basalt\\basalt-v0.8.0-windows-x64" },
        { id: "venv", ok: true, warn: false, detail: ".venv OK" },
        { id: "cublas", ok: true, warn: false, detail: "cuBLAS runtime available" },
        { id: "config", ok: true, warn: false, detail: "D:\\Basalt\\basalt_config.json" },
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
  if (cmd === "check_launcher_only") {
    return { state: "latest", local: "2.1.4", latest: "v2.1.4", release: null } as unknown as T;
  }
  if (cmd === "check_updates") {
    return {
      launcher: { state: "latest", local: "2.1.4", latest: "v2.1.4", release: null },
      engine: {
        state: "outdated",
        local: "0.8.0",
        latest: "v0.11.0",
        asset_name: "basalt-v0.11.0-windows-x64.zip",
        asset_size: 106_430_464,
        release: {
          tag: "v0.11.0",
          published: "2026-12-26T10:00:00Z",
          body: "## What's New in Basalt v0.11.0\n\n- **MoE Expert Routing**: +16% decode throughput on NVFP4 weights with lower PCIe stalls\n- **Elastic KV Cache**: improved memory reclamation under concurrent multi-slot load\n- **Windows Stability**: fixed `basalt doctor --json` reporting & graceful unload cleanup\n\n> Note: New engine builds require `.venv` (`uv sync`) and CUDA 13 `cuBLAS`, which Basalt Launcher configures automatically.",
          url: "https://github.com/jesdga95/basalt/releases/tag/v0.11.0",
          assets: [{ name: "basalt-v0.11.0-windows-x64.zip", url: "https://github.com/jesdga95/basalt/releases/download/v0.11.0/basalt-v0.11.0-windows-x64.zip", size: 106_430_464 }],
        },
      },
    } as unknown as T;
  }
  if (cmd === "repair_engine_env") {
    return {
      ok: true,
      path: String(args?.path || "D:\\Basalt\\basalt-v0.11.0"),
      repaired_venv: true,
      repaired_cublas: false,
      has_venv: true,
      has_cublas: true,
      doctor: { ok: true, code: 0, output: "[OK] python: .venv/Scripts/python.exe\n[OK] cuda: CUDA 13.0\n[OK] cublas: cublas64_13.dll" },
      log: "[OK] uv ready: uv\n[OK] .venv created via uv sync\n[OK] CUDA 13 cuBLAS available\n--- basalt doctor ---\n[OK] python: .venv/Scripts/python.exe\n[OK] cublas: OK",
      error: "",
    } as unknown as T;
  }
  if (cmd === "download_engine_release") {
    return {
      path: "D:\\Basalt\\basalt-v0.11.0",
      restarted: false,
      was_running: false,
      repair: { ok: true, repaired_venv: true, repaired_cublas: true, log: "[OK] .venv created\n[OK] cuBLAS ready" },
    } as unknown as T;
  }
  if (cmd === "docs_list_local") {
    return [
      { path: "models/index.md", title: "models/index.md" },
      { path: "configuration/serve.md", title: "configuration/serve.md" },
    ] as unknown as T;
  }
  if (cmd === "docs_read_local") {
    return "# Basalt Models\n\nSupported `.basalt` quantized packages with MoE **VRAM / Peer / RAM / SSD** tiering.\n\n## Configuration\n\n- `kv`: `nvfp4`, `int8`, or `fp16`\n- `max-context`: per-slot context window\n\n```json\n{\n  \"kv\": \"int8\",\n  \"max-context\": 131072\n}\n```" as unknown as T;
  }
  if (cmd === "run_engine_doctor") {
    return { ok: true, code: 0, output: "[OK] CUDA 13.0 detected\n[OK] cuBLAS runtime healthy\n[OK] Python .venv ready", dir: "D:\\Basalt\\basalt-v0.8.0-windows-x64" } as unknown as T;
  }
  if (cmd === "engine_plan_memory") {
    return {
      ok: true,
      name: "Qwen3-235B-A22B-NVFP4.basalt",
      total_gib: 118.0,
      fixed_gib: 4.8,
      experts_gib: 113.2,
      kv_gib: 4.2,
      exp_vram_gib: 13.0,
      exp_ram_gib: 88.4,
      exp_disk_gib: 11.8,
      vram_gib: 24.0,
      ram_gib: 128.0,
    } as unknown as T;
  }
  if (cmd === "api_get") {
    const p = String(args?.path || "");
    if (p.startsWith("/api/monitor?id=")) {
      return {
        id: "req-1042",
        input: {
          model: "Qwen3-235B-A22B-NVFP4",
          messages: [
            { role: "system", content: "You are a concise assistant." },
            { role: "user", content: "Summarize how Basalt tiers MoE experts across VRAM, RAM, and SSD." },
          ],
        },
        response: {
          choices: [
            {
              message: {
                role: "assistant",
                reasoning_content: "Break down the four residency tiers: VRAM, Peer GPU, Host RAM, and NVMe SSD spill.",
                content: "Basalt keeps hot routed experts in VRAM, spills colder experts to Peer GPU / System RAM, and streams cold weights from NVMe SSD when needed.",
              },
            },
          ],
        },
      } as unknown as T;
    }
    if (p.startsWith("/api/docs/search")) {
      return {
        results: [
          { path: "models/index.md", title: "Models & Quantization" },
          { path: "configuration/serve.md", title: "Serve Config Reference" },
        ],
      } as unknown as T;
    }
    if (p.startsWith("/api/docs/read")) {
      return {
        content: "# Basalt Serve Configuration\n\nBasalt supports **MoE expert tiering** and `elastic_kv_ceiling`.\n\n> Tip: Use `int8` KV cache for 128K+ context windows.\n\n```json\n{\n  \"server\": { \"host\": \"0.0.0.0\", \"port\": 8080 },\n  \"models\": [{ \"alias\": \"qwen3-235b\", \"kv\": \"int8\" }]\n}\n```",
      } as unknown as T;
    }
  }
  if (cmd === "api_get_text") {
    return "# HELP basalt_decode_tokens_per_second Live decode speed\nbasalt_decode_tokens_per_second 52.4\nbasalt_requests_total 128\n" as unknown as T;
  }
  if (cmd === "model_switch") {
    return { ok: true, mode: "api" } as unknown as T;
  }
  if (cmd === "model_set_boot") {
    return String(args?.modelId || "qwen3-235b") as unknown as T;
  }
  if (cmd === "win_is_maximized") {
    return mockMaximized as unknown as T;
  }
  if (cmd === "win_toggle_maximize") {
    mockMaximized = !mockMaximized;
    return mockMaximized as unknown as T;
  }
  if (cmd === "win_minimize") {
    return null as unknown as T;
  }
  if (cmd === "win_close") {
    const offline = typeof window !== "undefined" && window.location.search.includes("offline=1");
    if (MOCK_SETTINGS.close_action === "ask") {
      emitMockEvent("window-close-requested", { engine_alive: !offline });
    }
    return null as unknown as T;
  }
  if (cmd === "hub_storage_info") {
    return {
      models_dir: MOCK_SETTINGS.models_dir || "D:\\Workspace\\Basalt\\models",
      disk_free: 1140 * 1_073_741_824,
      disk_total: 2000 * 1_073_741_824,
      local_files: [
        "Qwen3-235B-A22B-NVFP4.basalt",
        "Qwen4-35B-A3B-NVFP4.basalt",
      ],
      partials: mockPartials.map((p) => ({ ...p })),
    } as unknown as T;
  }
  if (cmd === "delete_partial_download" || cmd === "delete_model_download") {
    const fn = String(args?.filename || "").replace(/\.part$/i, "").toLowerCase();
    const id = args?.id ? String(args.id) : null;
    for (let i = mockPartials.length - 1; i >= 0; i--) {
      if (mockPartials[i].filename.toLowerCase() === fn) {
        mockPartials.splice(i, 1);
      }
    }
    emitMockEvent("download-removed", { id, filename: String(args?.filename || "") });
    return null as unknown as T;
  }
  if (cmd === "start_model_download") {
    const id = String(args?.id || "");
    const repo = String(args?.repo || "");
    const fname = String(args?.filename || "");
    const pref = String(args?.preferredSource || "auto");
    const rsrc = String(args?.repoSource || "");
    const leaf = fname.split("/").pop() || fname;
    const total = Number(args?.sizeHint || 94.6 * 1_073_741_824);
    const existing = mockPartials.find((p) => p.filename.toLowerCase() === leaf.toLowerCase());
    const done = existing ? existing.bytes : Math.round(total * 0.14);
    const effectiveKey =
      pref !== "auto" && pref
        ? pref
        : rsrc.startsWith("hf")
        ? "hf-mirror"
        : "msapi";
    const labelMap: Record<string, string> = {
      msapi: "魔搭 ModelScope",
      ms: "魔搭 ModelScope",
      "hf-mirror": "HF 国内镜像",
      hf: "HF 官方",
    };
    const speed = effectiveKey === "hf-mirror" ? 64 * 1024 * 1024 : effectiveKey === "hf" ? 82 * 1024 * 1024 : 48 * 1024 * 1024;
    emitMockEvent("download-progress", {
      id,
      state: "downloading",
      filename: leaf,
      remote_filename: fname,
      repo,
      repo_source: rsrc || "msapi",
      source: labelMap[effectiveKey] || "魔搭 ModelScope",
      source_key: effectiveKey,
      done,
      total,
      speed,
      eta_s: Math.max(10, Math.round((total - done) / speed)),
    });
    return null as unknown as T;
  }
  if (cmd === "cancel_model_download") {
    const id = String(args?.id || "");
    const fname = String(args?.filename || id.split("/").pop() || "");
    const leaf = fname.split("/").pop() || fname;
    const existing = mockPartials.find((p) => p.filename.toLowerCase() === leaf.toLowerCase());
    emitMockEvent("download-progress", {
      id,
      state: "paused",
      filename: leaf,
      done: existing ? existing.bytes : Math.round(13.2 * 1_073_741_824),
      speed: 0,
      eta_s: null,
    });
    return null as unknown as T;
  }
  if (cmd === "search_hub_models") {
    const q = String(args?.query || "basalt").trim().toLowerCase();
    const allRepos = [
      {
        id: "jesdga/Qwen3-235B-A22B-NVFP4-Basalt",
        name: "Qwen3-235B-A22B-NVFP4-Basalt",
        author: "jesdga",
        downloads: 18420,
        likes: 342,
        source: "msapi",
        sources: ["hf", "msapi"],
        tags: ["basalt", "qwen3", "nvfp4", "moe"],
        is_official: true,
        url: "https://huggingface.co/jesdga/Qwen3-235B-A22B-NVFP4-Basalt",
      },
      {
        id: "jesdga/Qwen3-30B-A3B-STQ-Basalt",
        name: "Qwen3-30B-A3B-STQ-Basalt",
        author: "jesdga",
        downloads: 12910,
        likes: 215,
        source: "msapi",
        sources: ["hf", "msapi"],
        tags: ["basalt", "qwen3", "stq", "moe"],
        is_official: true,
        url: "https://huggingface.co/jesdga/Qwen3-30B-A3B-STQ-Basalt",
      },
      {
        id: "SC117/DeepSeek-V3.1-Terminus-Basalt",
        name: "DeepSeek-V3.1-Terminus-Basalt",
        author: "SC117",
        downloads: 9410,
        likes: 189,
        source: "hf-mirror",
        sources: ["hf"],
        tags: ["basalt", "deepseek", "nvfp4"],
        is_official: false,
        url: "https://huggingface.co/SC117/DeepSeek-V3.1-Terminus-Basalt",
      },
      {
        id: "nokeepai/GLM-4.5-Air-Basalt",
        name: "GLM-4.5-Air-Basalt",
        author: "nokeepai",
        downloads: 6180,
        likes: 112,
        source: "hf-mirror",
        sources: ["hf", "msapi"],
        tags: ["basalt", "glm", "q4"],
        is_official: false,
        url: "https://huggingface.co/nokeepai/GLM-4.5-Air-Basalt",
      },
      {
        id: "florian862-art/Mistral-Small-3.2-24B-Basalt",
        name: "Mistral-Small-3.2-24B-Basalt",
        author: "florian862-art",
        downloads: 4320,
        likes: 76,
        source: "hf-mirror",
        sources: ["hf"],
        tags: ["basalt", "mistral", "fp8"],
        is_official: false,
        url: "https://huggingface.co/florian862-art/Mistral-Small-3.2-24B-Basalt",
      },
      {
        id: "jesdga/Kimi-K2-Instruct-Basalt",
        name: "Kimi-K2-Instruct-Basalt",
        author: "jesdga",
        downloads: 8740,
        likes: 264,
        source: "msapi",
        sources: ["hf", "msapi"],
        tags: ["basalt", "kimi", "nvfp4"],
        is_official: true,
        url: "https://modelscope.cn/models/jesdga/Kimi-K2-Instruct-Basalt",
      },
    ];
    if (q.includes("/") && !q.includes(" ")) {
      const clean = q.replace(/^https?:\/\/[^/]+\/(models\/)?/i, "").split("/").slice(0, 2).join("/");
      const [author = "", name = clean] = clean.split("/");
      return [
        {
          id: clean,
          name,
          author,
          downloads: 0,
          likes: 0,
          source: q.includes("modelscope") ? "msapi" : "hf-mirror",
          sources: ["hf", "msapi"],
          tags: ["direct"],
          is_official: author === "jesdga" || author === "jesdga95",
          url: `https://huggingface.co/${clean}`,
        },
      ] as unknown as T;
    }
    const filtered =
      !q || q === "basalt"
        ? allRepos
        : allRepos.filter((r) => `${r.id} ${r.tags.join(" ")}`.toLowerCase().includes(q));
    return filtered as unknown as T;
  }
  if (cmd === "list_hub_repo_files") {
    const repo = String(args?.repo || "");
    if (repo.toLowerCase().includes("deepseek")) {
      return [
        {
          name: "DeepSeek-V3.1-Terminus-NVFP4.basalt",
          size: 342 * 1_073_741_824,
          url: "https://hf-mirror.com/SC117/DeepSeek-V3.1-Terminus-Basalt/resolve/main/DeepSeek-V3.1-Terminus-NVFP4.basalt",
          source_key: "hf-mirror",
          source_label: "HF 镜像",
        },
        {
          name: "DeepSeek-V3.1-Terminus-STQ4.basalt",
          size: 268 * 1_073_741_824,
          url: "https://hf-mirror.com/SC117/DeepSeek-V3.1-Terminus-Basalt/resolve/main/DeepSeek-V3.1-Terminus-STQ4.basalt",
          source_key: "hf-mirror",
          source_label: "HF 镜像",
        },
      ] as unknown as T;
    }
    if (repo.toLowerCase().includes("30b")) {
      return [
        {
          name: "Qwen3-30B-A3B-NVFP4.basalt",
          size: 16.4 * 1_073_741_824,
          url: "https://www.modelscope.cn/api/v1/models/jesdga/Qwen3-30B-A3B-STQ-Basalt/repo?FilePath=Qwen3-30B-A3B-NVFP4.basalt",
          source_key: "msapi",
          source_label: "ModelScope 直链",
        },
        {
          name: "Qwen3-30B-A3B-Q8_0.basalt",
          size: 31.2 * 1_073_741_824,
          url: "https://www.modelscope.cn/api/v1/models/jesdga/Qwen3-30B-A3B-STQ-Basalt/repo?FilePath=Qwen3-30B-A3B-Q8_0.basalt",
          source_key: "msapi",
          source_label: "ModelScope 直链",
        },
      ] as unknown as T;
    }
    return [
      {
        name: "Qwen3-235B-A22B-NVFP4.basalt",
        size: 118.0 * 1_073_741_824,
        url: "https://www.modelscope.cn/api/v1/models/jesdga/Qwen3-235B-A22B-NVFP4-Basalt/repo?FilePath=Qwen3-235B-A22B-NVFP4.basalt",
        source_key: "msapi",
        source_label: "ModelScope 直链",
      },
      {
        name: "Qwen3-235B-A22B-STQ4.basalt",
        size: 94.6 * 1_073_741_824,
        url: "https://www.modelscope.cn/api/v1/models/jesdga/Qwen3-235B-A22B-NVFP4-Basalt/repo?FilePath=Qwen3-235B-A22B-STQ4.basalt",
        source_key: "msapi",
        source_label: "ModelScope 直链",
      },
      {
        name: "Qwen3-235B-A22B-FP8.basalt",
        size: 224.0 * 1_073_741_824,
        url: "https://www.modelscope.cn/api/v1/models/jesdga/Qwen3-235B-A22B-NVFP4-Basalt/repo?FilePath=Qwen3-235B-A22B-FP8.basalt",
        source_key: "msapi",
        source_label: "ModelScope 直链",
      },
    ] as unknown as T;
  }
  if (cmd === "probe_download_sources") {
    return [
      { key: "hf-mirror", label: "HF 国内镜像", label_en: "HF Mirror", ok: true, ms: 68, error: "" },
      { key: "hf", label: "HF 官方", label_en: "Hugging Face", ok: true, ms: 142, error: "" },
      { key: "msapi", label: "魔搭 ModelScope", label_en: "ModelScope", ok: true, ms: 46, error: "" },
    ] as unknown as T;
  }
  if (cmd === "set_prices") {
    return null as unknown as T;
  }
  if (cmd === "api_post") {
    return { ok: true } as unknown as T;
  }
  if (cmd === "chat_stream_start") {
    const reqId = String(args?.requestId || "");
    const reasoning = "正在分析用户问题并组织结构化回复，结合 Basalt MoE 分层推理特性给出简明示例。";
    const reply =
      "### Basalt 本地推理已就绪\n\n当前模型正在通过 **VRAM / RAM / SSD 三级专家分层** 稳定运行，并支持以下能力：\n\n- **OpenAI / Anthropic 双协议**：无缝对接 Cursor、Claude Code、Open WebUI\n- **弹性 KV Cache**：高并发槽位下自动动态回收显存\n\n```python\nfrom openai import OpenAI\n\nclient = OpenAI(base_url=\"http://127.0.0.1:8080/v1\", api_key=\"local\")\nresp = client.chat.completions.create(\n    model=\"Qwen3-235B-A22B-NVFP4\",\n    messages=[{\"role\": \"user\", \"content\": \"Hello Basalt!\"}],\n)\nprint(resp.choices[0].message.content)\n```";
    window.setTimeout(() => {
      emitMockEvent("chat-chunk", {
        id: reqId,
        data: { choices: [{ delta: { reasoning_content: reasoning } }] },
      });
    }, 80);
    window.setTimeout(() => {
      emitMockEvent("chat-chunk", {
        id: reqId,
        data: {
          choices: [{ delta: { content: reply } }],
          timings: { predicted_per_second: 54.6, predicted_n: 142 },
        },
      });
      emitMockEvent("chat-chunk", { id: reqId, done: true });
    }, 240);
    return null as unknown as T;
  }
  if (cmd === "chat_stream_abort") {
    const reqId = String(args?.requestId || "");
    emitMockEvent("chat-chunk", { id: reqId, done: true, aborted: true });
    return null as unknown as T;
  }
  return {} as T;
}

export async function listenEvent<T>(event: string, handler: (payload: T) => void): Promise<UnlistenFn> {
  if (isTauriEnv()) {
    return tauriListen<T>(event, (e) => handler(e.payload));
  }
  const fn = handler as (payload: unknown) => void;
  let set = mockListeners.get(event);
  if (!set) {
    set = new Set();
    mockListeners.set(event, set);
  }
  set.add(fn);
  return () => {
    set?.delete(fn);
  };
}
