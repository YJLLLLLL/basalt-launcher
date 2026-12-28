# Basalt Launcher v2

A fast, lightweight native desktop console for the **Basalt** LLM inference engine — rebuilt with **Tauri v2 (Rust + Edge WebView2 + React/TypeScript)** and styled following **Apple Human Interface Guidelines (HIG)** with high-contrast Light & Dark themes.

## Highlights

- **Zero-lag Native Architecture**: Rebuilt with **Tauri v2 (Rust + Edge WebView2 + React/TypeScript)** — instant page switching, crisp Windows ClearType typography, and native hardware UI zoom (`90%–125%`).
- **Apple Liquid Glass MoE Expert Matrix**: High-DPI native `Path2D` vector honeycomb across **Light Optical Ice-Glass** and **Dark Smoked Crystal** themes, featuring coordinate rulers, hover crosshairs, live routing pulses, and click-to-isolate tier spotlighting (`VRAM / Peer / RAM / SSD`).
- **Engine Update Preview & Auto-Repair**: Preview formatted release notes before downloading upstream `jesdga95/basalt` builds; automatically configures `uv` + `.venv` (with China PyPI mirror failover) and CUDA 13 `cuBLAS` DLLs, verified via `basalt doctor --json`.
- **Native Rust Backend**: Asynchronous Tokio SSE streams (`/api/state/stream`, `/api/logs/stream`), non-blocking hardware telemetry (`nvidia-smi` + `sysinfo`), `.basalt` binary header parsing & VRAM/RAM memory planner, and multi-source resumable model downloads (ModelScope Direct / Mirror / HF-Mirror / Hugging Face).
- **Portable Windows Package & Seamless v1.3.x Migration**: Ships as a single self-contained `basalt-launcher.exe` (~2.8 MB zipped) alongside `basalt-launcher-data/`. Existing **v1.3.x** users can simply extract the new `basalt-launcher.zip` and replace `basalt-launcher.exe` while keeping `basalt-launcher-data/` — all settings, price tables, and daily usage/savings history migrate automatically.

## Pages

14 full views (Engine page automatically hidden in remote client mode):
- **Monitor**: Overview, Slots, Hardware
- **Engine & Models**: Engine (process, `basalt_config.json`, versions, memory planner, environment check), Local Models, Model Hub
- **Workspace**: Benchmark (4 reproducible suites), Docs, Tools (Tokenizer, API Inspector, Diagnostics), Chat (streaming, thinking blocks, vision, Salty)
- **System**: Service & Savings (7-day chart + editable pricing), Requests & `/metrics`, Live Logs, Settings

## Development

```bash
npm install
npm run tauri dev
```

### Production Build

```bash
npm run build
npx tauri build --no-bundle
```

## License

MIT
