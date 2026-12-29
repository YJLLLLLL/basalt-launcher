<div align="center">

<h1>
  <img src="logo-512.png" width="52" align="top" alt="Basalt Launcher Logo" />
  &nbsp;Basalt Launcher
</h1>

<h3>
  Native Desktop Console for the Basalt Local LLM Inference Engine
  <br/>
  <sub>Rust + Tauri v2 · Apple HIG Dual Themes · Liquid Glass MoE Expert Matrix</sub>
</h3>

<p>
  <a href="README.md">简体中文</a> &nbsp;·&nbsp; <strong>English</strong>
</p>

<p>
  <a href="https://github.com/YJLLLLLL/basalt-launcher/releases/latest"><img src="https://img.shields.io/github/v/release/YJLLLLLL/basalt-launcher?style=flat-square&color=0062CC&label=Release" alt="Latest Release" /></a>
  <a href="https://github.com/YJLLLLLL/basalt-launcher/releases"><img src="https://img.shields.io/github/downloads/YJLLLLLL/basalt-launcher/total?style=flat-square&color=10B981&label=Downloads" alt="Total Downloads" /></a>
  <a href="https://github.com/YJLLLLLL/basalt-launcher/commits/main"><img src="https://img.shields.io/github/last-commit/YJLLLLLL/basalt-launcher?style=flat-square&color=6366F1&label=Last%20Commit" alt="Last Commit" /></a>
  <img src="https://img.shields.io/badge/Tauri%20v2-Rust%20%2B%20WebView2-24C8DB?style=flat-square" alt="Tauri v2" />
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?style=flat-square" alt="Windows 10/11" />
  <a href="LICENSE"><img src="https://img.shields.io/github/license/YJLLLLLL/basalt-launcher?style=flat-square&color=64748B" alt="License" /></a>
</p>

<p>
  <a href="https://github.com/YJLLLLLL/basalt-launcher/releases/latest">
    <img src="https://img.shields.io/badge/Download_Portable_Windows_Zip_(~2.8_MB)-0062CC?style=for-the-badge&logo=windows11&logoColor=white" alt="Download Portable Windows Zip" />
  </a>
  &nbsp;
  <a href="https://github.com/jesdga95/basalt">
    <img src="https://img.shields.io/badge/Basalt_Engine_Upstream-1E293B?style=for-the-badge&logo=github&logoColor=white" alt="Basalt Engine Upstream" />
  </a>
</p>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/overview-light.png" />
  <img src="docs/screenshots/overview-light.png" width="100%" alt="Basalt Launcher v2.0 Overview & Liquid Glass MoE Expert Matrix" />
</picture>

<sub><i>Hero preview automatically adapts to your GitHub Light / Dark color scheme</i></sub>

</div>

---

## What is Basalt Launcher?

**Basalt Launcher** is a lightweight native desktop console built for the [Basalt](https://github.com/jesdga95/basalt) local LLM inference engine. It does not load model weights or run inference itself — instead, it connects via async HTTP/SSE to visualize live throughput and MoE expert placement, manage local engine builds and models, and provide a built-in multimodal chat & benchmark workbench.

Rebuilt from scratch in **v2.0** with **Rust + Tauri v2 + Edge WebView2** (~2.8 MB portable zip), the same binary automatically adapts to two roles:

- **Local Server Mode**: When `upstream` targets localhost or engine directories are configured, unlocks the full **Engine** management view (process lifecycle, `basalt_config.json` editor, upstream updater, `.venv` / CUDA 13 `cuBLAS` auto-repair, and memory planner).
- **Remote Client Mode**: When `upstream` points to a LAN or remote host, hides local process controls and operates as a clean remote telemetry & chat client.

---

## What's New in v2.0

| Highlight | Improvement |
| :--- | :--- |
| **Zero-Lag Rust + Tauri v2 Core** | Fully async Tokio SSE streaming and non-blocking hardware sampling — instant tab switching plus native **90%–125%** WebView2 hardware zoom |
| **Apple Liquid Glass MoE Matrix** | High-DPI native `Path2D` vector honeycomb across **Light Optical Ice-Glass** & **Dark Smoked Crystal** themes with coordinate rulers and tier isolation |
| **Engine Update Preview & Auto-Repair** | Preview formatted release notes before downloading; auto-bootstraps `uv` + `.venv` (with mirror failover) and CUDA 13 `cuBLAS`, verified by `basalt doctor` |
| **Portable & Seamless v1.3.x Migration** | All state lives cleanly in `basalt-launcher-data/`; existing v1.3.x users keep all settings, pricing tables, and daily savings history automatically |

---

## Feature Highlights

### 1. Apple Liquid Glass MoE Expert Matrix

Inspect real-time expert placement across **VRAM · Peer · RAM · SSD** with native high-DPI vector rendering that stays razor-sharp at every Windows scale factor. Even when 95%+ of experts spill to SSD, translucent frosted ice-glass / smoked-crystal prisms keep every cell distinct, paired with **hover crosshair reticles** and **click-to-isolate tier spotlighting**.

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/moe-spotlight-light.png" alt="Light Optical Glass — RAM tier spotlight isolation" />
      <br/><sub><b>Light Optical Glass</b> · Click any tier pill (e.g. RAM) to isolate spillover</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/moe-crosshair-dark.png" alt="Dark Smoked Crystal — hover crosshair and live coordinate readout" />
      <br/><sub><b>Dark Smoked Crystal</b> · Precision hover crosshairs & live coordinate inspector</sub>
    </td>
  </tr>
</table>

<br/>

### 2. Engine Update Preview & One-Click Environment Repair

Preview formatted upstream `jesdga95/basalt` release notes before downloading, then let the 4-stage automated pipeline handle mirror download, extraction, `uv sync` `.venv` provisioning, CUDA 13 `cuBLAS` DLL resolution, and `basalt doctor --json` verification — or repair already-downloaded local engine folders in place with one click.

<p align="center">
  <img src="docs/screenshots/engine-update-modal.png" width="92%" alt="Engine update release notes preview modal and 4-step auto-repair pipeline" />
</p>

<br/>

### 3. Independent Hardware Telemetry & API Savings Ledger

- **Hardware Telemetry**: Reads `nvidia-smi` and system sensors independently of engine connectivity, rendering 4 crisp SVG ring gauges and 60-second sparklines.
- **Service & Savings**: Estimates equivalent cloud API savings against an editable per-model pricing table (accounting for prompt cache hits), complete with a 7-day bar chart and one-click OpenAI / Anthropic / Responses / LAN endpoints.

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hardware-dark.png" alt="Hardware telemetry ring gauges and 60s sparklines" />
      <br/><sub><b>Hardware Telemetry</b> · 4 SVG ring gauges + 60s live sparklines</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/service-light.png" alt="Service endpoints and 7-day API savings chart" />
      <br/><sub><b>Service & Savings</b> · 7-day savings chart + multi-protocol endpoints</sub>
    </td>
  </tr>
</table>

---

## Complete Feature Overview

### Monitoring & Telemetry

| View | Capabilities |
| :--- | :--- |
| **Overview** | Live decode/prefill throughput & session peaks, elastic KV ceiling, daily savings, Liquid Glass MoE matrix, and 60s speed sparklines |
| **Slots** | Per-slot context utilization, expert tier hit breakdown (VRAM / Peer / CPU), speculative draft acceptance, and TTFT |
| **Hardware** | GPU VRAM / utilization / temperature / power / PCIe link, CPU & RAM footprint, disk capacity, and 60s mini charts |

### Engine & Model Management

| View | Capabilities |
| :--- | :--- |
| **Engine** | Process lifecycle & port detection, multi-version switcher, update preview & `.venv`/CUDA 13 `cuBLAS` repair, `basalt_config.json` editor, and VRAM/RAM memory planner |
| **Local Models** | Auto-scan `.basalt` files, binary header validation, model switching with VRAM pre-check, and boot model configuration |
| **Model Hub** | Auto-probing multi-source resumable downloads (ModelScope Direct / Mirror / HF-Mirror / Hugging Face) with automatic config registration |

### Workspace & System

| View | Capabilities |
| :--- | :--- |
| **Chat** | Streaming responses, collapsible reasoning blocks, multimodal image input, sampling controls, and instant abort |
| **Benchmark & Tools** | 4 reproducible throughput benchmarks, bundled offline engine documentation reader, tokenizer inspector, API tester, and diagnostics export |
| **Service, Logs & Settings** | 7-day API savings ledger & editable price table, request inspector & `/metrics`, filterable live logs, Light/Dark themes, ZH/EN i18n, 90%–125% native zoom, Windows autostart, and rollback-safe self-updater |

---

## Installation & Upgrading

> [!NOTE]
> **Requirements**: Windows 10 / 11 (x64) with **Microsoft Edge WebView2 Runtime** (pre-installed on Windows 11 and updated Windows 10).

> [!TIP]
> **Upgrading from v1.3.x**: Due to a PowerShell quoting bug in older `v1.3.2–v1.3.6` binaries, please download the latest `basalt-launcher.zip` from Releases, overwrite `basalt-launcher.exe`, and **keep your existing `basalt-launcher-data/` folder** — all settings, price tables, and daily savings history migrate automatically.

### Portable Download (Recommended)

1. Download `basalt-launcher.zip` from [GitHub Releases](https://github.com/YJLLLLLL/basalt-launcher/releases/latest);
2. Extract to a permanent folder (avoid running directly inside an archive viewer's temp folder);
3. Launch `basalt-launcher.exe`. All configuration and history stay self-contained inside `basalt-launcher-data/`.

### Environment Variable Overrides

```powershell
$env:BASALT_UPSTREAM="http://192.168.1.10:8080"
$env:BASALT_API_KEY="sk-your-key"
$env:BASALT_LANG="en"
.\basalt-launcher.exe
```

Supported variables: `BASALT_UPSTREAM`, `BASALT_API_KEY`, `BASALT_LANG` (`zh` / `en`), `BASALT_SLOTS`, `BASALT_ENGINE_CONFIG`, `BASALT_MODELS_DIR`.

### Build from Source

Prerequisites: Node.js 22+, Rust stable toolchain (MSVC Build Tools on Windows).

```bash
npm install
npm run tauri dev

# Production single-executable build
npm run build
npx tauri build --no-bundle
```

---

## Tech Stack & Credits

- **Stack**: [Tauri v2](https://v2.tauri.app/) · [Rust](https://www.rust-lang.org/) (Tokio / Reqwest / Sysinfo) · [React 19](https://react.dev/) · TypeScript · Vanilla CSS (Apple HIG Tokens)
- **Upstream Engine**: Built for [jesdga95/basalt](https://github.com/jesdga95/basalt).

---

<div align="center">

```
              /\
             /  \
         ___/ /\ \___
        /  / /  \ \  \
       /__/ /____\ \__\
          \/______\/
       [══════════════]
        BASALT LAUNCHER
```

<sub>Built with Rust & Tauri v2 · Released under the <a href="LICENSE">MIT License</a></sub>

</div>
