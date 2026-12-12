# Basalt 启动器

原生桌面窗口，图形化展示并操作 Basalt 推理引擎。不启动 HTTP 服务，不跳浏览器。

引擎可以跑在别的机器上：启动器只通过 HTTP / SSE 访问它，本机不需要装引擎、不需要显卡。

> **它是客户端，不是引擎。** 启动器自己不加载模型、不提供推理服务，必须有一个已经在跑的引擎
> （`basalt serve`）供它连接。想让启动器顺手把引擎拉起来，见下文「引擎启停（可选）」。

## 拿到可执行文件

| 平台 | 怎么跑 |
|---|---|
| Windows x64 | 到 [Releases](../../releases) 下载 `basalt-launcher.exe`，单文件免安装，双击即可 |
| Linux / macOS | 仓库里只有源码，用 `python3 gui.py` 运行（见「在 Linux / macOS 上运行」） |

仓库本身不含 exe（构建产物不进版本库），exe 挂在 Release 里；推 tag 时 GitHub Actions 会自动重新打包。

## 快速开始

1. 复制 `config.example.json` 为 `basalt-launcher.json`，放在 `basalt-launcher.exe`（或 `gui.py`）同目录。
2. 把 `upstream` 改成你的引擎地址（引擎在本机就填 `http://127.0.0.1:8080`）。
3. 引擎开了鉴权才需要填 `api_key`，否则留空。
4. 双击 `basalt-launcher.exe`（或 `python3 gui.py`）。

不想写配置文件也行，直接命令行或环境变量：

| 场景 | 命令 |
|---|---|
| 默认（读配置文件，没有则连 127.0.0.1:8080） | `basalt-launcher.exe` |
| 在引擎所在机器上运行 | `basalt-launcher.exe --upstream http://127.0.0.1:8080` |
| 指定密钥 | `basalt-launcher.exe --api-key XXX` |
| 英文界面 | `basalt-launcher.exe --lang en` |
| 期望 6 个并发槽位 | `basalt-launcher.exe --slots 6` |
| 指定别的配置文件 | `basalt-launcher.exe --config D:\cfg\my.json` |
| 启动后直接打开某页 | `basalt-launcher.exe --tab bench` |

`--tab` 可取：`ov` `slots` `hw` `models` `req` `logs` `chat` `bench` `docs` `tools`。

## 在 Linux / macOS 上运行

```bash
# Debian / Ubuntu 先装 tkinter（其他发行版包名类似：python3-tkinter）
sudo apt install python3-tk
pip install pillow        # 可选，装了才有抗锯齿
python3 gui.py --upstream http://127.0.0.1:8080
```

要点：

- 界面字体按平台自动挑（Windows 用 Segoe UI Variable，macOS 用 SF Pro，Linux 在 Inter / Noto Sans / DejaVu Sans 里挑系统里存在的），等宽同理；没有图形环境时启动会给出明确提示而不是一堆 Tcl 报错。
- **无显示器的服务器**跑不了窗口程序。三个选择：`ssh -X` 转发；`Xvfb` + VNC；或者——更推荐——把启动器装在你自己的 Windows / macOS 电脑上，用 `--upstream http://<服务器IP>:8080` 连过去，这本来就是它的设计用法。
- 引擎如果就在这台机器上，配上 `engine_cmd` 就能在界面里直接启停引擎（见下节）。

## 引擎启停（可选）

默认情况下启动器只当客户端。配置了 `engine_cmd` 之后，顶栏会多出「启动引擎 / 停止引擎」两个按钮，
引擎进程的输出会进日志页（来源筛选里选「进程」）。

```json
{
  "upstream": "http://127.0.0.1:8080",
  "engine_cmd": "bash /opt/basalt/start-basalt.sh",
  "engine_cwd": "/opt/basalt",
  "engine_stop_cmd": ""
}
```

- 只在**引擎和启动器跑在同一台机器**时有意义；引擎在远程服务器上时，启停得在服务器上做（用 `scripts/` 里的脚本或 systemd）。
- `engine_stop_cmd` 留空时，启动器直接结束自己拉起的进程：Windows 用 `taskkill /T /F` 连同子进程一起清掉（否则只杀 shell，引擎会变孤儿），POSIX 发 `SIGTERM`。
- 关闭启动器窗口**不会**杀掉它拉起的引擎——引擎是独立进程，界面关掉后它继续跑。
- `scripts/start-basalt.sh`（Linux/macOS）和 `scripts/start-basalt.bat`（Windows）是可直接改的启动脚本模板，路径、端口、槽位数、密钥都用环境变量传，密钥不要写进脚本再提交。

## 配置项

| 键 | 类型 | 默认 | 环境变量 | 命令行 | 说明 |
|---|---|---|---|---|---|
| `upstream` | 字符串 | `http://127.0.0.1:8080` | `BASALT_UPSTREAM` | `--upstream` | 引擎地址，含端口 |
| `api_key` | 字符串 | 空 | `BASALT_API_KEY` | `--api-key` | 引擎开启鉴权时填；留空则不带 `Authorization` 头 |
| `lang` | `zh` / `en` | `zh` | `BASALT_LANG` | `--lang` | 界面语言 |
| `slots` | 整数 1–64 | `3` | `BASALT_SLOTS` | `--slots` | 期望的并发槽位数，见下文「槽位数」 |
| `models` | 字符串数组 | `[]` | — | — | 引擎 `/v1/models` 列不出来的模型 ID，界面上可直接加载 |
| `engine_cmd` | 字符串 | 空 | `BASALT_ENGINE_CMD` | — | 启动引擎的命令；填了才出现启停按钮 |
| `engine_cwd` | 字符串 | 空 | `BASALT_ENGINE_CWD` | — | `engine_cmd` 的工作目录 |
| `engine_stop_cmd` | 字符串 | 空 | `BASALT_ENGINE_STOP_CMD` | — | 停止引擎的命令；留空则结束启动器拉起的进程 |
| `bench` | 对象 | `null` | — | — | 上次基准结果，由程序自动写入，不用手改 |

### 优先级

**命令行 > 环境变量 > 配置文件 > 内置默认**。

命令行参数全部默认 `None`，只有真的传了才生效，所以不会意外盖掉配置文件。

### 配置文件位置

按顺序找第一个存在的：

1. `--config` 指定的路径
2. 程序目录下的 `basalt-launcher.json`（exe 同目录）
3. `~/.basalt-launcher.json`（用户主目录）

界面里改语言、槽位数、手工补充模型时，会写回**当前读到的那个文件**；一个都没有时写到 `~/.basalt-launcher.json`。写入是原子的（先写 `.tmp` 再 `os.replace`），中途断电不会留下半个文件。

### 密钥安全

- 仓库里只放 `config.example.json`，`api_key` 是空字符串。
- 真实配置 `basalt-launcher.json` 和 `~/.basalt-launcher.json` 已在 `.gitignore` 里，**不要提交**。
- 界面从不显示明文密钥；「工具 → 导出诊断」只写 `api_key: set / not set`。
- 更省事的做法：配置文件里 `api_key` 留空，用环境变量 `BASALT_API_KEY` 传。

## 槽位数

引擎的实际槽位数由**服务端启动参数** `--max-running`（配置文件里是 `max-running`）决定，取值 1–64，并且还受模型自身 `max_slots` 上限约束。**启动器没有 API 可以改它**。

所以这里的 `slots` 是「你期望的槽位数」：

- 槽位页顶部可以随时改：3 / 6 预设，或自定义任意 1–64 的数。
- 启动器按 `max(配置的槽位数, 引擎报告的槽位数, 实际收到的槽位数据)` 画卡片，配置比引擎多时多出来的位置画成「无数据」占位卡片。
- 配置与引擎不一致时，槽位页顶部会明确提示，并告诉你该去服务端改哪个参数。
- 概览页的槽位行同时显示引擎实际值与配置值。

要真的把槽位变成 6，请在引擎那边改，例如：

```bash
basalt-server --max-running 6 ...
```

## 模型

模型页是三层视图：

| 层 | 含义 |
|---|---|
| 引擎列表 | `/v1/models` 返回的模型，含 `preset` / `custom` 来源标记 |
| 手工补充 | 配置文件 `models` 里写的 ID，引擎列表里没有也能加载 |
| 状态 | 已加载 / 加载中 / 启动中 / 休眠 / 未加载，另有「切换中」中间态 |

每个模型显示能力胶囊（图像输入、上下文长度、推理档位）和操作按钮（加载 / 卸载 / 移除）。

**关于切换**：引擎同一时刻只加载一个模型。加载另一个模型时，引擎会结束当前进程并启动下一个，或走 park（模型留在内存、引擎 sleep）。所以界面上切换不是瞬时的，启动器会显示「切换中」并最多等 180 秒，超时自动解除中间态，避免按钮一直灰着。

切换模型后，对话页的推理强度档位会按新模型的 `reasoning.supported_efforts` 重建——不同模型支持的档位不一样。

**可替换性**：想换模型不用改代码。要么让引擎自己列出，要么把 ID 写进配置文件的 `models` 数组：

```json
{ "models": ["qwen3-30b-a3b", "my-finetune-v2"] }
```

## 十一个标签页

| 页 | 内容 |
|---|---|
| **概览** | 解码/预填充大数字 + 实时折线；专家四层分布条；**576 格专家热力图**（按层顺序，着色为权重所在位置，有请求时按路由热度加深）；引擎参数 12 项；累计统计 |
| **槽位** | 槽位数设置条；每槽独立卡片：上下文占用条、专家查表分布、草稿接受率、按草稿位置的接受率柱、首字延迟 |
| **硬件** | 显卡三个环形表、显存三段构成、PCIe 流量、60 秒利用率折线；CPU 与内存环形表；磁盘读取柱状图 |
| **模型** | 模型列表、来源与能力胶囊、状态、加载 / 卸载 / 切换、手工补充模型、刷新 |
| **服务** | 服务状态与运行时（并发、上下文与弹性上限、图像、结构化输出、协议、上次计时）、读取提示词进度、**今日 API 统计**（请求数 / 成功率 / 输入输出 token / 失败 / 平均速度 / 首字 p50）、**接入指南**（OpenAI / Anthropic / Responses 的 base URL 一键复制、API key 状态、示例 curl）、引擎进程状态 |
| **请求** | 两个视图：**记录**（`/api/monitor` 的完整请求，可读提示词/思考/回答/工具/原始请求与响应）与**指标**（state 流里的复用率、首字、专家命中率、草稿接受率） |
| **日志** | SSE 实时流，可按级别与来源过滤 |
| **对话** | 流式输出、推理强度多档（按当前模型能力生成）、Salty 助手（`live_state` / `search_docs` / `read_doc` 三个工具，最多 6 轮） |
| **基准** | 与引擎控制台同一套四个固定用例（对话 / 结构化 JSON / 散文 / 预填充 16K），顺序固定，结果存本地 |
| **文档** | 搜索引擎自带文档并阅读整页或单节 |
| **工具** | 分词 / 反分词、端点查看（`/props` `/health` `/metrics` `/v1/models` `/api/salty/config`）、唤醒、重置总计、专家缓存保留显存、定价、模型加载与卸载、**导出诊断** |

顶栏：状态指示灯、模型状态、语言切换、原生控制台入口。

## 诊断

「工具 → 导出诊断」会生成 `basalt-diagnostics.txt`（写在配置文件同目录）并复制到剪贴板。内容：Python / 平台 / DPI 缩放 / 是否装了 Pillow、生效的配置文件路径、`upstream` 及其来源、`api_key` 是否设置（不写明文）、语言、配置的槽位数、引擎版本 / 模型 / 槽位 / 上下文、GPU、模型列表、state 流的键、连接状态、最近 60 行日志。

连不上时把这个文件贴到 issue 里，基本够定位。文件本身已在 `.gitignore` 里。

## 高分屏

进程启动时声明 Per-Monitor DPI Aware，界面按实际 DPI 渲染（150% 缩放下是 2560×1600 原生像素，不是拉伸位图）。
所有几何量按 96 dpi 的逻辑像素书写，内部乘以缩放系数；字体用 point，由 Tk 随 DPI 放大。

## 界面设计

按 Apple HIG 的令牌自建一套控件，不依赖 ttk 主题外观。

| 维度 | 取值 |
|---|---|
| 背景 | 三级：`#F2F2F7`（整页）/ `#FFFFFF`（卡片）/ `#EFEFF1`（轨道与填充） |
| 文字 | 四级：`#1C1C1E` / `#6E6E73` / `#8E8E93`（仅占位与装饰）/ 分隔线 `#E5E5EA` |
| 系统色 | 蓝 `#007AFF`、绿 `#34C759`、橙 `#FF9500`、红 `#FF3B30`、紫 `#AF52DE`、青 `#30B0C7`、靛 `#5856D6` |
| 字号 | 34（大数字）/ 22（页标题）/ 17（卡片标题）/ 15（正文）/ 13（次要）/ 12（脚注） |
| 字体 | Windows：`Segoe UI Variable Display`（≥20px）+ `Segoe UI Variable Text`，等宽 `Cascadia Mono`；macOS / Linux 按系统里实际存在的字体自动挑（SF Pro / Inter / Noto Sans / DejaVu Sans，等宽 SF Mono / JetBrains Mono / DejaVu Sans Mono） |
| 栅格 | 页面边距 20、卡片间距 16、卡片内边距 16、圆角 14（卡片）/ 8（控件） |

自绘控件：

- `Btn` 胶囊按钮（primary / secondary / plain / danger，含悬停、按下、禁用态）
- `Seg` 分段控件（灰轨 + 白色选中胶囊 + 发丝线），选中胶囊带滑动缓动
- `Switch` iOS 开关（三次缓出动画）
- `Chip` 状态 / 能力胶囊
- `RCard` 圆角卡片容器（两层投影 + 可选发丝描边），承载 Treeview、Text、Entry 等原生控件
- 绘图基元：圆角矩形、胶囊条、多段条、环形表（圆头端点）、趋势线（末端圆点 + 浅色面积）、柱状、圆点图例

卡片只用两级极浅投影，不用材质模糊；除状态色外不引入额外强调色。

### 抗锯齿

Tk 的 Canvas 没有抗锯齿，圆角、圆弧、圆点全是硬边锯齿。启动器用 Pillow 以 4 倍超采样绘制后 LANCZOS 下采样成带 alpha 的 PNG，缓存后贴到 Canvas 上：

- 圆角矩形、圆角描边、环形表（含圆头端点）、实心圆点、开关圆钮、Seg 选中胶囊、按钮胶囊都走这条路径；
- 贴图按「尺寸 + 圆角 + 颜色」做键缓存，上限 360 张，超出按 FIFO 淘汰；
- **Pillow 是可选依赖**。没装（或打包时没带）时自动回退到 Tk 原生画法，功能完全一致，只是边缘有锯齿。

装法：`pip install pillow`。从源码跑没装 Pillow 也能用；打包时 spec 已把 `PIL.Image` / `PIL.ImageDraw` / `PIL.ImageTk` 列为隐藏导入。

## 数据链路

```
后台线程  --SSE-->  api/state/stream  ,  api/logs/stream
          --轮询-->  api/monitor（仅在请求页）
主线程    --queue--> tkinter Canvas 自绘（折线 / 环形 / 柱状 / 进度条 / 热力图）
```

API key 由程序注入请求头，界面不显示也不外传。

## 从源码运行

```bash
pip install pillow      # 可选，装了才有抗锯齿
python gui.py           # Windows / macOS
python3 gui.py          # Linux（需要 tkinter，Debian/Ubuntu: sudo apt install python3-tk）
```

Python ≥ 3.9，除 Pillow 外只用标准库。

## FAQ

**顶栏一直显示「无法连接」。**
先确认引擎在跑：`curl http://<引擎地址>/health`。然后检查 `upstream` 是不是写成了 `https`（引擎默认是 http）、端口对不对、防火墙放没放。导出一份诊断贴出来更快。

**仓库里为什么没有 exe？**
exe 是构建产物，挂在 [Releases](../../releases) 里；`dist/` 被 `.gitignore` 忽略。推 tag 时 GitHub Actions 会自动在 Windows 上打包并挂到 Release。

**能直接在 Linux 服务器上跑吗？**
`basalt-launcher.exe` 是 Windows 专用，Linux 上跑不了。Linux 用 `python3 gui.py`（需要 tkinter 和图形环境）。**无显示器的服务器上开不了窗口**——用 `ssh -X`、Xvfb + VNC，或者干脆把启动器装在自己电脑上，用 `--upstream http://<服务器IP>:8080` 连过去。

**它能不能自己把引擎跑起来？**
默认不能，它只是客户端。配置 `engine_cmd` 之后顶栏会多出「启动引擎 / 停止引擎」，见「引擎启停（可选）」。引擎在远程服务器上时，启停要在服务器那边做。

**配置了 6 个槽位，界面还是 3 个。**
槽位数只能由引擎的 `--max-running` 决定，启动器改不了。界面会明确提示不一致，去服务端改参数后重启引擎。配置值只影响展示和占位卡片。

**模型页里没有我的模型。**
引擎 `/v1/models` 没列出来时，用「手工补充」加进去，或写进配置文件的 `models` 数组。

**点了加载，界面卡在「切换中」。**
引擎切换模型要结束当前进程再起下一个，大模型可能要几十秒。最多等 180 秒，超时自动解除；真卡住就去看日志页。

**列表是空的 / 数据不刷新。**
确认服务没关；模型页会显示上次刷新时间，点「刷新」重取。

**引擎输出在界面里看不到。**
只有配置了 `engine_cmd` 并由启动器拉起的引擎，输出才会进日志页（来源筛选选「进程」）。外部启动的引擎日志走引擎自己的 SSE，日志页筛选「引擎」即可。

## 实现约束

改 `gui.py` 时容易踩的几点：

- 自定义控件不要定义名为 `_w` 的方法，`tk.Misc._w()` 返回控件路径名，会被同名方法覆盖（`Btn` 里的文本宽度计算因此叫 `_tw`）；
- `RCard.inner` 必须用 `grid` 管理。只用 `place` 的话卡片没有几何管理子控件，`pack(fill="x")` 时高度会塌成 1px；
- 带圆角描边的输入区要把 `RCard(pad=…)` 留出内缩（10~12），`pad=0` 时内部控件会把圆角和描边完全盖住；
- 页面里的 `tk.Canvas` 要显式 `width=1, height=1`，否则 Tk 会按内容包围盒申报尺寸，把窗口撑高；
- `aa_*` 系列函数内部已经乘过缩放系数，传给 `SC.create_image` 的必须是逻辑坐标，不能再乘一次，否则贴图会跑到角落；
- PIL 的 `ImageDraw.arc` 永远从 `start` 顺时针画到 `end`，要画逆时针弧必须传 `start=-90-360*p, end=-90`，不能靠交换起止角度；
- 同名实例属性会跨页互相覆盖（模型页的容器曾被工具页同名属性盖掉，模型行被建到不可见的页里）。新增页面时给容器起带页面前缀的名字。
- Windows 下起子进程别无脑 `shell=True`：`terminate()` 只杀得掉 `cmd.exe`，真正的引擎会变成孤儿进程。只有 `.bat` / `.cmd` 才过 shell，其余拆成参数列表；结束时要 `taskkill /T /F` 连同子进程一起清掉。
- `subprocess` 用 `text=True` 时默认按 UTF-8 解码，`taskkill` 在中文系统上输出是 GBK，会抛 `UnicodeDecodeError`。不需要它的输出就直接丢到 `DEVNULL`。

## 重新打包

```bash
python -m PyInstaller basalt-gui.spec --noconfirm --clean
```

产物 `dist\basalt-launcher.exe`（约 12 MB，含 Tcl/Tk 运行时、Pillow 与图标 `basalt.ico`）。

Anaconda 环境下的坑，spec 里都已显式处理：

- tkinter 运行时不在默认搜索路径 → 打包 `Library/bin/tcl86t.dll`、`tk86t.dll`，脚本库映射到 `_tcl_data` / `_tk_data`，`gui.py` 在导入 tkinter 前设置 `TCL_LIBRARY` / `TK_LIBRARY`；
- `ctypes`（DPI 感知要用）依赖 libffi → 额外打包 `Library/bin/ffi.dll`、`ffi-7.dll`、`ffi-8.dll`，否则打包后会在 `import ctypes` 处报 `DLL load failed while importing _ctypes`；
- Pillow 必须显式列为隐藏导入，且不能放进 `excludes`，否则 exe 里没有抗锯齿；
- 图标：spec 用 `icon=` 写入 exe，同时把 `basalt.ico` 放进数据区供运行时设置窗口图标。

打包环境根目录默认取当前解释器所在环境（conda / venv 都适用），需要时用环境变量 `BASALT_CONDA` 指定，例如：

```bash
set BASALT_CONDA=D:\Program Files\Anaconda\envs\tcnatt
python -m PyInstaller basalt-gui.spec --noconfirm --clean
```

### 自动打包（GitHub Actions）

`.github/workflows/build.yml` 会在 Windows runner 上装 Pillow + PyInstaller 并打包：

- 推到 `main`：产出 artifact，确认能打包成功；
- 推 `v*` tag：自动把 `basalt-launcher.exe` 挂到对应 Release。

```bash
git tag v1.1.0 && git push origin v1.1.0
```

不需要本地装 PyInstaller 就能拿到 exe。
