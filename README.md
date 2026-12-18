# Basalt Launcher

A desktop console for the Basalt inference engine. Native window, no HTTP server, no browser. Inspect engine state, manage models and configuration, and chat with the loaded model.

![Icon sizes](docs/icon-sizes.png)

The launcher is not the engine itself: it loads no models and serves no inference. It reads and writes through the engine's HTTP API, and additionally starts or stops the engine process when running on the same machine.

## Running

The same binary serves two roles, chosen automatically from `upstream`:

- **On the server**: `upstream` points to a loopback address, or engine paths are configured. An extra **Engine** page appears for starting and stopping the process, editing configuration and switching models.
- **On a client machine**: `upstream` points to a remote address. Only the HTTP API is used, and engine management is hidden.

The binary is self-contained. No installation, no external Python, no third-party packages: hardware detection reads Windows system interfaces directly, and engine management writes only beside the executable or, when that location is read-only, under the user profile.

### First run

The setup asks which role this machine plays before doing anything else. The choice can be changed at any time from the title bar.

**Connect to an existing engine** asks only for the address and key. Nothing is installed and no hardware check is run.

**Run the engine on this machine** uses a three-step setup:

1. **What this machine can run** — GPU, VRAM, CPU and memory read locally, with a verdict for each model size and an estimated decode rate. A smaller GPU lowers the expected speed; it does not make local deployment impossible.
2. **Install the inference engine** — checks for an existing installation and queries the latest release. The target directory is shown on this page. The package is downloaded from the fastest available mirror and unpacked there; manual download and a skip option are available when the network does not cooperate.
3. **Choose a model** — models that fit the detected hardware are listed with their disk footprint, context length and quantization.

The setup can be reopened at any time from the **Engine** page.

### Connecting to a remote engine

The address and key are set under **Connect** in the title bar; the value is written to the configuration file.

Windows x64 users can download the single-file `basalt-launcher.exe` from [Releases](../../releases/latest). On other platforms, run from source:

```bash
pip install pillow   # optional, enables anti-aliased drawing
python gui.py        # requires Python 3.9+; Linux also needs tkinter
```

Command-line flags work too:

```bash
basalt-launcher.exe --upstream http://192.168.1.10:8080 --lang zh
```

Available flags: `--upstream`, `--api-key`, `--lang zh|en`, `--slots`, `--config`, `--tab`. Configuration keys and environment variables are documented in `config.example.json`.

The interface is in English by default. The language switch at the top of the window changes it to Chinese and the choice is remembered.

## Pages

Fourteen pages in total; the **Engine** page is hidden in client mode.

| Page | Contents |
|---|---|
| Overview | Run state, throughput trends, expert placement across VRAM and RAM, engine parameters |
| Slots | Per-slot context usage, expert lookups, draft acceptance, first-token latency |
| Hardware | GPUs, VRAM composition, PCIe traffic, CPU and memory, disk reads; four 60-second mini charts (utilization, power, temperature, VRAM) |
| Models / Library | Load, unload and switch models; available models and download commands; community leaderboard by downloads |
| Service | Service state, today's request statistics, savings at official API prices with a 7-day chart (local price table), endpoint addresses for OpenAI, Anthropic and Responses |
| Requests | Request records and live metrics |
| Logs | Engine and launcher output, filterable by level and source |
| Chat | Streaming chat with image attachments, sampling parameters and reasoning effort |
| Benchmark | Four fixed cases; results stored locally |
| Docs | Search and read the engine's bundled documentation |
| Tools | Tokenizer, endpoint inspector, pricing, diagnostics export |
| Engine | Server mode only: process and watchdog state, configuration editing, model files, memory plan (weights and experts across VRAM/RAM/disk), environment check, installed engine versions |
| Settings | Appearance (light/dark), language, window-close behaviour, start with Windows, auto-load model, connection summary, watchdog controls, footprint estimate, engine parameter suggestions |

Closing the window can either stop the engine or leave it running; the behaviour is chosen on the **Settings** page.

### Savings

Every request recorded by the engine is priced against a local table of official API rates (`~/.basalt-prices.json`, yuan per million tokens; the table is editable from the Service page). The Service page shows today's total, token count and a 7-day bar chart; the Overview shows today's figure as a single row. Models are matched by name; unknown names fall back to the `default` entry.

## License

MIT
