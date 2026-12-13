# Basalt Launcher

A desktop console for the Basalt inference engine. Native window, no HTTP server, no browser. Inspect engine state, manage models and configuration, and chat with the loaded model.

![Icon sizes](docs/icon-sizes.png)

The launcher is not the engine itself: it loads no models and serves no inference. It reads and writes through the engine's HTTP API, and additionally starts or stops the engine process when running on the same machine.

## Running

The same binary serves two roles, chosen automatically from `upstream`:

- **On the server**: `upstream` points to a loopback address, or engine paths are configured. An extra **Engine** page appears for starting and stopping the process, editing configuration and switching models.
- **On a client machine**: `upstream` points to a remote address. Only the HTTP API is used, and engine management is hidden.

Windows x64 users can download the single-file `basalt-launcher.exe` from [Releases](../../releases/latest); no installation required. On other platforms, run from source:

```bash
pip install pillow   # optional, enables anti-aliased drawing
python gui.py        # requires Python 3.9+; Linux also needs tkinter
```

Copy `config.example.json` to `basalt-launcher.json` next to the binary and fill in the engine address and key. Command-line flags work too:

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
