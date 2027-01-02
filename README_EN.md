<div align="center">

<h1>
  <img src="logo-512.png" width="52" align="top" alt="Basalt Launcher Logo" />
  &nbsp;Basalt Launcher
</h1>

<h3>
  Lightweight Native Desktop Console for the Basalt Local LLM Inference Engine
  <br/>
  <sub>Rust + Tauri v2 · Apple HIG Dual Themes · Liquid Flow & Optical Hex MoE Console</sub>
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
    <img src="https://img.shields.io/badge/Download_Portable_Windows_Zip_(~3_MB)-0062CC?style=for-the-badge&logo=windows11&logoColor=white" alt="Download Portable Windows Zip" />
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
  <img src="docs/screenshots/overview-light.png" width="100%" alt="Basalt Launcher One-Screen Bento Overview & Liquid Flow MoE Map" />
</picture>

<sub><i>Preview automatically adapts to your GitHub Light / Dark color scheme</i></sub>

</div>

---

## Overview

**Basalt Launcher** is a native desktop console built for the [Basalt](https://github.com/jesdga95/basalt) local LLM inference engine. It never loads model weights or consumes VRAM for inference — instead, it connects via async HTTP/SSE to monitor live throughput and MoE expert placement, manage engine environments, local weights, and online downloads, and provide a built-in streaming multimodal chat & benchmark workbench.

Powered by **Rust + Tauri v2 + Edge WebView2** (~3 MB portable archive), the single binary automatically adapts to two operating modes:

- **Local Server Mode**: When `upstream` targets localhost or engine directories are configured, enables full **Engine** management (process lifecycle, port detection, multi-version switching, proactive update prompts with release previews, automated environment repair, `basalt_config.json` editor, and diagnostics).
- **Remote Client Mode**: When `upstream` points to a LAN or remote host, hides local process controls and operates as a clean remote monitoring, model-switching, and chat client.

---

## Key Highlights

| Highlight | Details |
| :--- | :--- |
| **Native Performance & State Persistence** | Async Tokio SSE streaming and non-blocking hardware telemetry with zero-flicker cached navigation; chat streams, local models, and Model Hub searches persist seamlessly across tab switches; native **90%–125%** WebView2 zoom, system tray integration, and close confirmation modal |
| **One-Screen Bento & 6-State Topbar Aurora** | Four KPI cards integrate 60s sparklines and 7-day savings bars so the entire overview fits on a single screen; the **6-state liquid-aurora Topbar capsule** leads with active state labels (`Generating` / `Reading`), renders a seamless L→R aurora wave & bottom energy rail, and opens the frosted Quick Model Switcher |
| **Dual-View MoE Expert Map** | Switch seamlessly between **`Liquid Flow`** (hardware auto-detected active tiers with 60fps persistent photon stream, optical layer grating & promotion arcs) and **`Hex Lattice`** (high-DPI offscreen-cached rounded optical-glass hexagons with dual-luminance hierarchy, flush grid alignment, smooth cluster morphing & zero-bleed tier isolation) |
| **Smart Engine & Permanent Savings Ledger** | Auto-discovers engine folders (nested subdirectories, running processes, and `PATH`) with **proactive engine update dialogs** and release previews; multi-source Model Hub with resumable downloads; **`Today / 7 Days / All Time`** permanent savings ledger & one-click API endpoints |

---

## Interface Showcase

### 1. Dual-View MoE Expert Map & Quick Model Switcher

Track real-time expert residency and migrations across **VRAM (Emerald) · Peer (Sapphire) · RAM (Amber) · SSD (Amethyst Purple)** with two high-DPI vector/canvas views:

- **`Liquid Flow` (default, see hero above)**: Automatically detects active hardware tiers and reflows widths with zero dead bays; couples a variable-relief optical layer grating to a 60fps persistent photon packet stream and curved promotion arcs during live tier migrations.
- **`Hex Lattice`**: Offscreen-cached rounded optical-glass hexagons pairing calm low-saturation standby tiles with luminous routed hotspots; features flush rectangular row alignment, smooth `Group by Tier` morphing, `92px` cursor proximity rim lighting, a `1.14×` hover lens with `Rxx/Cxx` crosshairs, and zero-bleed single-tier focus isolation. Click the Topbar capsule anytime to open the frosted **Quick Model Switcher** popover.

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hex-lattice-dark.png" alt="Dark Mode Hex Lattice: flush 48x12 rounded optical-glass hexagons and diagonal laser sweep" />
      <br/><sub><b>Dark Mode Hex Lattice</b> · Flush 48×12 rounded optical glass & true-hue laser sweep</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/quick-switcher.png" alt="Light Mode Hex Lattice and frosted Topbar Quick Model Switcher" />
      <br/><sub><b>Light Mode Hex Lattice & Quick Switcher</b> · Frosted popover from the Topbar capsule</sub>
    </td>
  </tr>
</table>

<br/>

### 2. Model Hub & Resumable Multi-Source Downloads

Search and filter Basalt-ready repositories across **ModelScope, HF Mirror, and Hugging Face** through a unified route menu with instant latency probing. Preview hardware fit estimates before downloading, manage transfers in a collapsible queue with instant pause/resume, **per-task route switching**, partial file cleanup, and automatic registration into `basalt_config.json`.

<p align="center">
  <img src="docs/screenshots/model-hub.png" width="94%" alt="Model Hub multi-source search, latency probe, and resumable download queue" />
</p>

<br/>

### 3. Permanent API Savings Ledger & Automated Engine Management

- **Service & Savings**: Track cumulative local inference savings against an editable per-model pricing table (Visual Form + Advanced JSON toggle, distinguishing cached vs. uncached tokens), switching freely across **`Today / 7 Days / All Time`**. Hover over any bar in the 7-day chart for exact daily savings, request counts, and token totals.
- **Engine Management**: Manage side-by-side engine versions, edit `basalt_config.json` with automatic `.bak` backups, run full-width two-column **environment diagnostics (`basalt doctor`)**, receive **proactive engine update prompts with release previews**, and auto-repair `.venv` and CUDA 13 `cuBLAS`.

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/service-savings.png" alt="Service & Savings: Today / 7 Days / All Time permanent ledger and API endpoints" />
      <br/><sub><b>Permanent Savings Ledger & Endpoints</b> · Three ranges + visual price editor</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/engine-manage.png" alt="Engine Management: multi-version switcher, config editor, and full-width diagnostics" />
      <br/><sub><b>Engine Management & Diagnostics</b> · Instant cached view + two-column checks</sub>
    </td>
  </tr>
</table>

---

## Complete Feature Matrix

### Monitoring & Telemetry

| Module | Capabilities |
| :--- | :--- |
| **Overview** | One-screen Bento layout (4 KPI cards with embedded 60s curves & 7-day savings bars); 6-state seamless L→R aurora Topbar capsule; dual-view MoE Expert Map: **`Liquid Flow`** (persistent 60fps photon stream, optical layer grating & promotion arcs) and **`Hex Lattice`** (rounded optical-glass hexagons, flush alignment, cluster morphing & zero-bleed focus) |
| **Slots** | Responsive 2-column grid showing per-slot context usage, expert tier hit breakdown (VRAM / Peer / CPU), speculative draft acceptance, TTFT, and decode speed; active slots feature breathing borders, animated typing dots, and shimmering progress bars |
| **Hardware** | Independent background telemetry via `nvidia-smi` and system sensors (works offline) with 4 SVG ring gauges (VRAM / Utilization / Temp / Power), PCIe link info, CPU / RAM / disk usage, and 60s sparklines |

### Engine & Model Management

| Module | Capabilities |
| :--- | :--- |
| **Engine** | Auto-discovery across engine folders, running processes, and `PATH`; process start/stop & port probing; multi-version management; formatted upstream release previews; one-click `.venv` & CUDA 13 `cuBLAS` repair; visual `basalt_config.json` editor with `.bak` backup; full-width environment checks & `basalt doctor` |
| **Local Models** | Auto-scans `.basalt` weights with header validation; one-click hot-swap, boot default selection, VRAM pre-check, config registration, and safe deletion via glass confirm modal |
| **Model Hub** | Multi-source search & tag filtering, unified route latency probe popover, hardware fit estimation bars, collapsible resumable download queue with instant pause/resume/per-task route switch/delete, and automatic config registration |

### Workspace & System Tools

| Module | Capabilities |
| :--- | :--- |
| **Chat** | Persistent streaming across tab switches (never loses history or aborts on navigation); 4 starter prompt chips, Markdown headings/lists/code blocks, collapsible reasoning, vision image attachments, sampling controls, one-click reply copy, and instant abort |
| **Benchmarks, Docs & Tools** | 4 reproducible throughput benchmarks, bundled offline engine docs reader, Tokenizer / Detokenizer, HTTP API endpoint inspector, volatile engine session counter tool, and one-click JSON diagnostics export |
| **Service, Logs & Settings** | Permanent `Today / 7 Days / All Time` savings ledger with archival rollover, visual price table editor (plus Advanced JSON mode), one-click OpenAI / Anthropic / Responses / LAN endpoints, request inspector & `/metrics`, filterable live logs, Light/Dark themes, ZH/EN i18n, 90%–125% native zoom, tray & autostart preferences, collapsible Advanced Watchdog commands, and rollback-safe in-app self-updater |

---

## Quick Start

> [!NOTE]
> **Requirements**: Windows 10 / 11 (x64) with **Microsoft Edge WebView2 Runtime** (pre-installed on Windows 11 and updated Windows 10; install Evergreen Runtime from Microsoft if using stripped/LTSC builds).

### Portable Download (Recommended)

1. Download `basalt-launcher.zip` from [GitHub Releases](https://github.com/YJLLLLLL/basalt-launcher/releases/latest);
2. Extract to a permanent directory (avoid running directly inside an archive viewer's temp folder);
3. Launch `basalt-launcher.exe`. All settings, pricing tables, and permanent savings history stay self-contained inside `basalt-launcher-data/`, and future releases update seamlessly in-app.

### Environment Variable Overrides (Optional)

Useful for multi-instance or scripted setups; overrides take precedence over `basalt-launcher-data/basalt-launcher.json`:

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
# Install dependencies and run in dev mode
npm install
npm run tauri dev

# Build frontend and single-executable Windows binary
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
