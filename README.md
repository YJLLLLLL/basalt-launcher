# Basalt Launcher v2

A fast, lightweight native desktop console for the **Basalt** LLM inference engine — rebuilt with **Tauri v2 (Rust + Edge WebView2 + React/TypeScript)** and styled following **Apple Human Interface Guidelines (HIG)** with high-contrast Light & Dark themes.

## Highlights

- **Zero-lag UI**: GPU-accelerated WebView2 rendering, instant page switching (< 3 ms), and crisp DirectWrite typography for both English and CJK.
- **Native Rust Backend**: Asynchronous Tokio SSE streams (`/api/state/stream`, `/api/logs/stream`), non-blocking hardware telemetry (`nvidia-smi` + `sysinfo`), `.basalt` binary header parsing & VRAM/RAM memory planner, and multi-source resumable model downloads (ModelScope Direct / Mirror / HF-Mirror / Hugging Face).
- **Apple HIG Visual System**: High-contrast semantic color tokens (Light & Dark), tabular numeric typography, crisp hairline card boundaries, and native SVG gauges/sparklines/MoE expert maps.
- **Portable Windows Package**: Ships as a single self-contained `basalt-launcher.exe` (~10 MB) alongside `basalt-launcher-data/` for settings, API price tables, and daily savings logs.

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
