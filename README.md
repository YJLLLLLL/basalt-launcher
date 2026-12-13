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

On a machine without an installed engine, a four-step setup runs automatically:

1. **What this machine can run** — GPU, VRAM, CPU and memory read locally, with a verdict for each model size and an estimated decode rate.
2. **Install the inference engine** — checks for an existing installation and queries the latest release. The download is unpacked beside the application; manual download is offered when the network does not cooperate.
3. **Choose a model** — models that fit the detected hardware are listed with their disk footprint, context length and quantization.
4. **Ready** — starts the engine with the chosen model.

The wizard can be reopened at any time from the **Engine** page.

### Connecting to a remote engine

In client mode there is no engine to install, so the wizard does not appear. Fill in the address and key under **Connect** in the title bar; the value is written to the configuration file.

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

Thirteen pages in total; the **Engine** page is hidden in client mode.

| Page | Contents |
|---|---|
| Overview | Run state, throughput trends, expert placement across VRAM and RAM, engine parameters |
| Slots | Per-slot context usage, expert lookups, draft acceptance, first-token latency |
| Hardware | GPUs, VRAM composition, PCIe traffic, CPU and memory, disk reads |
| Models / Library | Load, unload and switch models; available models and download commands |
| Service | Service state, today's request statistics, endpoint addresses for OpenAI, Anthropic and Responses |
| Requests | Request records and live metrics |
| Logs | Engine and launcher output, filterable by level and source |
| Chat | Streaming chat with image attachments, sampling parameters and reasoning effort |
| Benchmark | Four fixed cases; results stored locally |
| Docs | Search and read the engine's bundled documentation |
| Tools | Tokenizer, endpoint inspector, diagnostics export |
| Engine | Server mode only: process and watchdog state, configuration editing, model files |

Closing the window can either stop the engine or leave it running.

## License

MIT
