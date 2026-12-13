# Basalt 启动器

原生桌面窗口（Windows exe），图形化查看并操作 Basalt 推理引擎。不启动 HTTP 服务，不跳浏览器。

![各尺寸图标](docs/icon-sizes.png)

## 两种用法：服务器本机 / 局域网客户端

同一个 exe 可以装两处，界面会**自动识别模式**：

| 装在哪里 | 做什么 | 界面差别 |
|---|---|---|
| **远程 Windows 服务器本机** | 管理引擎进程、改配置、切模型、看状态、对话 | 多出「引擎」页，顶栏多出「启动引擎 / 停止引擎」 |
| **你的本机电脑** | 通过局域网连服务器的 8080 端口，看状态、查请求、对话 | 自动隐藏「引擎」页，只走 HTTP API，不碰服务器进程 |

判断规则：`upstream` 指向回环地址（`127.0.0.1` / `localhost`）或配置了 `engine_cmd` / `engine_config` 时按「服务器本机」显示；否则按「客户端」显示。两种模式的数据展示、对话、基准、文档、工具页完全一致。

> 启动器本身不是引擎。它不加载模型、不提供推理服务；服务器本机模式下它只是帮你启停 `basalt.exe` 并改参数，推理仍由引擎完成。

## 拿到可执行文件

| 平台 | 怎么跑 |
|---|---|
| Windows x64 | 到 [Releases](../../releases/latest) 下载 `basalt-launcher.exe`，**单文件免安装，双击即可**，不需要装 Python |
| Linux / macOS | 仓库里只有源码，用 `python3 gui.py` 运行（见文末说明） |

exe 是构建产物，**不进版本库**（否则每改一次代码就多 20 MB，clone 会越来越慢）。发布流程：打 tag → GitHub Actions 在 Windows runner 上自动打包并挂到对应 Release。

```bash
git tag v1.0.2 && git push origin v1.0.2
```

版本号只有一个来源：`gui.py` 的 `APP_VERSION`。`basalt-gui.spec` 会读它注入 exe 的文件属性，界面窗口标题也显示它。**改版本只改这一处。**

## 快速开始

### 服务器本机（管引擎）

1. 复制 `config.example.json` 为 `basalt-launcher.json`，和 `basalt-launcher.exe` 放同一目录。
2. `upstream` 保持 `http://127.0.0.1:8080`；按实际情况填 `engine_config`（留空则自动探测）、`models_dir`、`watchdog_stop_cmd` / `watchdog_start_cmd`。
3. 双击 exe，进「引擎」页确认配置路径、模型文件、exe 路径都被探测到。
4. 要改参数：在「引擎」页编辑 → 保存并重启（会弹窗确认）。**有守护脚本时必须先停守护**，否则旧参数会把引擎拉回来。

### 本机客户端（连远程引擎）

1. 同样复制配置，把 `upstream` 改成 `http://<服务器IP>:8080`。
2. 引擎开了鉴权才填 `api_key`，否则留空。
3. 双击 exe，直接用「概览 / 服务 / 请求 / 对话」等页；不会看到引擎管理入口。

不想写配置文件也行，直接命令行或环境变量：

| 场景 | 命令 |
|---|---|
| 默认（读配置文件，没有则连 127.0.0.1:8080） | `basalt-launcher.exe` |
| 指定远程引擎 | `basalt-launcher.exe --upstream http://<服务器IP>:8080` |
| 指定密钥 | `basalt-launcher.exe --api-key XXX` |
| 英文界面 | `basalt-launcher.exe --lang en` |
| 期望 6 个并发槽位 | `basalt-launcher.exe --slots 6` |
| 指定别的配置文件 | `basalt-launcher.exe --config D:\cfg\my.json` |
| 启动后直接打开某页 | `basalt-launcher.exe --tab bench` |

`--tab` 可取：`ov` `slots` `hw` `models` `lib` `svc` `eng` `req` `logs` `chat` `bench` `docs` `tools`（`eng` 仅服务器本机模式）。

## 配置项

| 键 | 类型 | 默认 | 环境变量 | 命令行 | 说明 |
|---|---|---|---|---|---|
| `upstream` | 字符串 | `http://127.0.0.1:8080` | `BASALT_UPSTREAM` | `--upstream` | 引擎地址，含端口 |
| `api_key` | 字符串 | 空 | `BASALT_API_KEY` | `--api-key` | 引擎开启鉴权时填；留空则不带 `Authorization` 头 |
| `lang` | `zh` / `en` | `zh` | `BASALT_LANG` | `--lang` | 界面语言（只有浅色主题） |
| `slots` | 整数 1–64 | `3` | `BASALT_SLOTS` | `--slots` | 期望的并发槽位数，见下文「槽位数」 |
| `models` | 字符串数组 | `[]` | — | — | 引擎 `/v1/models` 列不出来的模型 ID，界面上可直接加载 |
| `engine_cmd` | 字符串 | 空 | `BASALT_ENGINE_CMD` | — | 启动引擎的命令；填了才出现启停按钮 |
| `engine_cwd` | 字符串 | 空 | `BASALT_ENGINE_CWD` | — | `engine_cmd` 的工作目录 |
| `engine_stop_cmd` | 字符串 | 空 | `BASALT_ENGINE_STOP_CMD` | — | 停止引擎的命令；留空则结束启动器拉起的进程 |
| `engine_config` | 字符串 | 空 | `BASALT_ENGINE_CONFIG` | — | `basalt_config.json` 路径；留空自动探测 |
| `models_dir` | 字符串 | 空 | `BASALT_MODELS_DIR` | — | 模型目录；留空扫配置同目录与 `models/` |
| `watchdog_stop_cmd` | 字符串 | 空 | `BASALT_WATCHDOG_STOP_CMD` | — | 停掉自动拉起引擎的守护脚本（改配置前必须） |
| `watchdog_start_cmd` | 字符串 | 空 | `BASALT_WATCHDOG_START_CMD` | — | 恢复守护脚本 |
| `close_action` | `ask` / `exit` / `hide` | `ask` | — | — | 点窗口关闭按钮时的行为；引擎由外部启动时不生效 |
| `bench` | 对象 | `null` | — | — | 上次基准结果，由程序自动写入，不用手改 |

### 优先级

**命令行 > 环境变量 > 配置文件 > 内置默认**。命令行参数只有真的传了才生效，不会意外盖掉配置文件。

### 配置文件位置

按顺序找第一个存在的：`--config` 指定路径 → 程序目录下的 `basalt-launcher.json`（exe 同目录）→ `~/.basalt-launcher.json`。

界面里改语言、槽位数、手工补充模型时，会写回**当前读到的那个文件**；一个都没有时写到 `~/.basalt-launcher.json`。写入是原子的（先写 `.tmp` 再 `os.replace`）。引擎配置保存前会先备份为 `.bak`。

### 密钥安全

- 仓库里只放 `config.example.json`，`api_key` 是空字符串；真实配置已在 `.gitignore` 里，**不要提交**。
- 界面从不显示明文密钥；「工具 → 导出诊断」只写 `api_key: set / not set`。
- 更省事：`api_key` 留空，用环境变量 `BASALT_API_KEY` 传。

## 引擎页（服务器本机）

「引擎」页只在服务器本机模式出现，一屏分成四块：

1. **运行状态**：守护脚本状态、引擎进程 PID、端口占用进程、监听地址、启动方式。
2. **配置文件**：自动探测 `basalt_config.json`，也可「浏览」手动选；文本区直接编辑 JSON（支持 `//` 注释），保存前自动备份 `.bak`。
3. **模型文件**：扫描配置同目录与 `models_dir` 下的 `.basalt` 文件，列出相对路径与大小；可把文件加入配置，也可删除文件（带确认）。
4. **进程控制**：启动 / 停止 / 重启引擎，停止 / 恢复守护脚本。

关键流程：

- **改完配置重启**：弹窗确认 → 若配了 `watchdog_stop_cmd` 先停守护 → 结束引擎（Windows 用 `taskkill /T /F` 连同子进程）→ 按配置推导启动命令 → 拉起引擎 → 恢复守护。任何一步失败都会在页面顶部显示原因。
- **守护脚本必须停掉再改配置**，否则旧参数会立刻把引擎拉回去。
- **端口探测**：通过监听 8080 的进程反查 PID，避免只杀自己拉起的那个 shell 而留下孤儿引擎。
- 引擎输出进日志页（来源筛选选「进程」）。

**关闭窗口时引擎怎么办**：引擎若由本启动器拉起，点窗口关闭按钮会弹出选择——「退出并停止引擎」或「仅关闭窗口，引擎继续运行」，可勾选记住。选后者时窗口隐藏、引擎与轮询继续，从任务栏恢复即可。引擎若是外部启动的，关闭窗口不会影响它，也不弹提示。该偏好在「工具 → Engine actions → 关闭窗口时」随时更改。

**引擎版本检测**：连上引擎后读取它上报的版本，与上游最新发行版比对。有新版本时概览页出现一条提示，附发行说明链接；已是最新或查询失败时该提示不出现。同一结果缓存 24 小时，不会反复联网。版本比较取前三位数字，因此 `v0.7.10` 正确判为高于 `v0.7.9`，`-rc` 之类后缀不参与比较。

升级引擎需先停止引擎进程，卸载旧目录并替换后重新启动。

`scripts/start-basalt.bat` / `scripts/start-basalt.sh` 是启动脚本模板；当前实现会从 `basalt_config.json` 自动推导命令，脚本只在需要自定义时兜底。密钥不要写进脚本再提交。

## 模型库与下载

「模型库」页从引擎自带文档 `models/index.md` 解析模型清单（名称、架构、上下文、标签），并从 `Packs` 单元格拼出 Hugging Face 下载命令，例如：

```bash
hf download <repo> <pack.basalt> --local-dir models
```

下载命令可一键复制。抓文档在后台线程执行，通过队列回到主线程刷新 UI；抓不到时页面会明确提示，不影响其他页。

## 槽位数

引擎实际槽位数由**服务端启动参数** `--max-running`（配置里 `max-running`）决定，取值 1–64，还受模型自身 `max_slots` 上限约束。**启动器没有 API 可以改它**。

所以 `slots` 是「你期望的槽位数」：

- 槽位页顶部随时改：3 / 6 预设，或自定义任意 1–64 的数。
- 按 `max(配置值, 引擎报告值, 实际收到的槽位数)` 画卡片，多出的位置画成「未创建」占位卡。
- 不一致时槽位页顶部明确提示该去服务端改哪个参数；概览页一级指标区同时显示引擎实际值与配置值。

## 模型与切换

模型页是三层视图：引擎 `/v1/models` 返回的模型、配置里手工补充的 ID、当前状态（已加载 / 加载中 / 启动中 / 休眠 / 未加载 / 切换中）。每个模型显示能力胶囊（图像输入、上下文长度、推理档位）与加载 / 卸载 / 移除按钮。

引擎同一时刻只加载一个模型。切换时引擎会结束当前进程再起下一个，或走 park（模型留在内存、引擎 sleep），所以界面会显示「切换中」并最多等 180 秒，超时自动解除中间态。切换后对话页的推理强度档位按新模型的 `reasoning.supported_efforts` 重建。

想换模型不用改代码：让引擎列出，或把 ID 写进配置的 `models` 数组，例如 `{ "models": ["qwen3-30b-a3b", "my-finetune-v2"] }`。

## 十三页总览

客户端模式 12 页；服务器本机模式 13 页（多「引擎」）：

| 页 | 内容 |
|---|---|
| **概览** | 三级信息层级：① **运行状态**（状态胶囊 + 模型 + 解码 / 预填充 / 上下文 / 槽位四个一级指标，解码用蓝色强调并带迷你进度条）；② **性能趋势**（解码 / 预填充双折线）+ **专家去向**（四层分布条 + **576 格专家热力图**）；③ **引擎详情**（运行参数 12 项 + 累计统计，弱化呈现） |
| **槽位** | 槽位数设置条；每槽独立卡片：上下文占用条、专家查表分布、草稿接受率、按草稿位置的接受率柱、首字延迟 |
| **硬件** | 显卡三个环形表、显存三段构成、PCIe 流量、60 秒利用率折线；CPU 与内存环形表；磁盘读取柱状图 |
| **模型** | 模型列表、来源与能力胶囊、状态、加载 / 卸载 / 切换、手工补充模型、刷新 |
| **模型库** | 从引擎文档解析模型清单，拼出 `hf download` 命令，一键复制 |
| **引擎** | （仅服务器本机）进程与守护状态、配置编辑与备份、模型文件扫描与管理、启动 / 停止 / 重启 |
| **服务** | 服务状态与运行时、读取提示词进度、**今日 API 统计**（请求数 / 成功率 / 输入输出 token / 失败 / 平均速度 / 首字 p50）、**接入指南**（OpenAI / Anthropic / Responses 的 base URL 一键复制、API key 状态、示例 curl）、引擎进程状态 |
| **请求** | **记录**（`/api/monitor` 完整请求，可读提示词 / 思考 / 回答 / 工具 / 原始请求与响应）与**指标**（state 流里的复用率、首字、专家命中率、草稿接受率） |
| **日志** | SSE 实时流，可按级别与来源过滤（含启动器拉起的引擎进程输出） |
| **对话** | 流式输出、文本 / 图片附件、导出 Markdown、真实 Stop（关闭流式响应）、采样参数抽屉（temperature / top_p / top_k / min_p / max_tokens / seed，自动带出 `/props` 默认值）、推理强度多档、Salty 助手（三个工具，最多 6 轮） |
| **基准** | 与引擎控制台同一套四个固定用例，顺序固定，结果存本地 |
| **文档** | 搜索引擎自带文档并阅读整页或单节 |
| **工具** | 分词 / 反分词、端点查看、唤醒、重置总计、专家缓存保留显存、定价、模型加载与卸载、**导出诊断** |

顶栏：状态指示灯、模型状态、语言切换、原生控制台入口；服务器本机模式另有引擎启停。

**引擎未运行时**顶栏下方会出现一条橙色提示，说明各页为何是空的以及下一步怎么做；「启动引擎」可用，「停止引擎」仅在引擎在运行或配置了停止命令时可用（配了停止命令时点它可执行清理 / 停守护）。端口探测只把进程名像 `basalt` / `basalt-server` 的识别为引擎，占用端口的其他进程（如 `svchost.exe`）只提示、绝不结束，避免误杀系统服务。

## 诊断

「工具 → 导出诊断」生成 `basalt-diagnostics.txt`（写在配置文件同目录）并复制到剪贴板。内容：Python / 平台 / DPI / 是否装 Pillow、生效配置路径、`upstream` 及来源、`api_key` 是否设置（不写明文）、语言与槽位数、引擎版本 / 模型 / 槽位 / 上下文、GPU、模型列表、state 流键、连接状态、最近 60 行日志。连不上时贴到 issue 里基本够定位。

## 高分屏与界面设计

进程声明 Per-Monitor DPI Aware，按实际 DPI 渲染（150% 缩放下是原生像素，不是拉伸位图）。几何量按 96 dpi 逻辑像素书写，字体用 point 由 Tk 随 DPI 放大。

按 Apple HIG 令牌自建控件，不依赖 ttk 主题外观，**只有浅色主题**：

| 维度 | 取值 |
|---|---|
| 背景 | `#F2F2F7` 整页 / `#FFFFFF` 卡片 / `#EFEFF1` 轨道 |
| 文字 | `#1C1C1E` / `#6E6E73` / `#8E8E93`（仅占位与装饰）/ 分隔线 `#E5E5EA` |
| 系统色 | 蓝 `#007AFF`、绿 `#34C759`、橙 `#FF9500`、红 `#FF3B30`、紫 `#AF52DE`、青 `#30B0C7`、靛 `#5856D6` |
| 字号 | 34（一级指标）/ 17（卡片标题）/ 15（正文）/ 13（次要）/ 12（脚注） |
| 字体 | Windows：`Segoe UI Variable Display`（≥20px）+ `Segoe UI Variable Text`，等宽 `Cascadia Mono`；其他平台按系统实际存在的字体挑 |
| 栅格 | 页边距 20、卡片间距 16、卡片内边距 16、圆角 14（卡片）/ 8（控件） |

Tk Canvas 没有抗锯齿，圆角 / 圆弧 / 圆点用 Pillow 4 倍超采样 + LANCZOS 下采样成带 alpha 的 PNG 缓存后贴回 Canvas；没装 Pillow 时自动回退到 Tk 原生画法，功能一致只是边缘有锯齿。贴图按「尺寸 + 圆角 + 颜色」缓存，上限 360 张 FIFO 淘汰。

圆角一律整块超采样后缩放。曾用「四角贴片 + 中央矩形」的九宫格拼法节省开销，但贴片裁切边自带半透明像素，与中央矩形硬接会在圆角内侧露出一圈比填充色更亮的细线，无法通过调整定位消除。页面按需构建——启动时只建当前页，切到某页时才构建它，13 页全建原本要 1.3 秒。

## 数据链路

```
后台线程  --SSE-->  api/state/stream , api/logs/stream
          --轮询-->  api/monitor（请求页）/ v1/status + health（服务页）/ 引擎文档（模型库页）
主线程    --queue-->  tkinter Canvas 自绘（折线 / 环形 / 柱状 / 进度条 / 热力图）
```

后台线程不直接碰 Tk 控件，统一通过 `queue.Queue` 回到主线程。API key 由程序注入请求头，界面不显示也不外传。

## 从源码运行

```bash
pip install pillow      # 可选，装了才有抗锯齿
python gui.py           # Windows / macOS
python3 gui.py          # Linux（需 tkinter，Debian/Ubuntu: sudo apt install python3-tk）
```

Python ≥ 3.9，除 Pillow 外只用标准库。Linux / macOS 不是主线：无显示器的服务器开不了窗口，这类场景请用「本机客户端」方式连过去。

## FAQ

**顶栏一直显示「无法连接」。**
先确认引擎在跑：`curl http://<引擎地址>/health`。检查 `upstream` 是否写成 `https`、端口与防火墙。导出诊断贴出来更快。

**服务器本机怎么看「引擎」页？**
把 `upstream` 设为 `127.0.0.1:8080`，或填 `engine_config` / `engine_cmd`；客户端填远程 IP 时该页自动隐藏。

**改了配置重启后又变回旧参数。**
守护脚本把引擎拉回来了。配 `watchdog_stop_cmd` 并在改配置前先停守护，改完再恢复。引擎页的「保存并重启」已按这个顺序处理并弹窗确认。

**仓库里为什么没有 exe？**
exe 是构建产物，挂在 [Releases](../../releases)；`dist/` 被 `.gitignore` 忽略。推 tag 时 GitHub Actions 自动打包上传。

**配置了 6 个槽位，界面还是 3 个。**
槽位数只能由引擎的 `--max-running` 决定。界面会提示不一致；配置值只影响展示和占位卡片。

**模型页里没有我的模型。**
用「手工补充」或写进配置的 `models` 数组。模型库页只提供下载指引，下载后还要在引擎配置里加入该模型。

**点了加载，界面卡在「切换中」。**
引擎切换要结束当前进程再起下一个，大模型可能几十秒。最多等 180 秒，超时自动解除；真卡住去看日志页。

## 实现约束

改 `gui.py` 时容易踩的几点：

- 自定义控件不要定义名为 `_w` 的方法（`tk.Misc._w()` 返回控件路径名，会被覆盖；文本宽度计算因此叫 `_tw`）；
- `RCard.inner` 必须用 `grid`，只用 `place` 时卡片高度会塌成 1px；
- 页面里的 `tk.Canvas` 要显式 `width=1, height=1`，否则按内容包围盒申报尺寸把窗口撑高；
- `aa_*` 内部已乘缩放系数，传给 `SC.create_image` 的必须是逻辑坐标，不能再乘一次；
- PIL 的 `ImageDraw.arc` 永远从 `start` 顺时针画到 `end`，逆时针弧要传 `start=-90-360*p, end=-90`；
- 同名实例属性会跨页覆盖（模型页容器曾被工具页同名属性盖掉）。新增页面给容器起带页面前缀的名字；
- `build()` 会销毁全部控件重建，而页面按需构建——缓存的控件引用（`chattext` / `docs_tv` / `mon_text` / `lib_tv` 等）在重建后是失效的 Tcl 命令。所有回写控件的地方先用 `_alive(w)`（`winfo_exists()`）判活，否则切换语言必崩；
- API 路径统一由 `Upstream._req` 补前导斜杠。调用方曾混用 `"v1/load"` 与 `"/v1/status"`，前者会拼成 `http://hostv1/load` 导致模型加载 / 卸载静默失效；
- 流式对话收到 `data: [DONE]` 要 `break`，不能 `continue`——有些引擎发完 DONE 不关 HTTP/1.1 连接，继续迭代会阻塞到超时，界面永远「生成中」；
- `watchdog_start_cmd` 多为常驻脚本，`subprocess.run` 无超时会把「启动引擎」永久卡住。用 `_run_cmd_sync(..., timeout=8, allow_timeout=True)`，并把引擎启停按钮都放到后台线程调用。
- 后台线程不能直接 `root.after` 或操作控件，用 `queue.Queue` 回主线程 `_pump()`；
- Windows 起子进程别无脑 `shell=True`：`terminate()` 只杀得掉 `cmd.exe`，引擎会变孤儿。只有 `.bat` / `.cmd` 过 shell，其余拆参数列表；结束时 `taskkill /T /F` 连同子进程清掉；
- `subprocess` 用 `text=True` 默认按 UTF-8 解码，`taskkill` 在中文系统输出 GBK 会抛 `UnicodeDecodeError`，不需要输出就直接丢 `DEVNULL`；
- 停止引擎的退出码不算错误（本来就是要杀掉它），别误报 warn。

## 重新打包

```bash
python -m PyInstaller basalt-gui.spec --noconfirm --clean
```

产物 `dist\basalt-launcher.exe`，含 Tcl/Tk 运行时、Pillow 与图标 `basalt.ico`。

Anaconda 环境的坑 spec 里已处理：Tcl/Tk 脚本库映射到 `_tcl_data` / `_tk_data` 并在导入 tkinter 前设 `TCL_LIBRARY` / `TK_LIBRARY`；`ctypes` 依赖的 `ffi*.dll` 要一起打包；Pillow 必须列为 hiddenimport 且不放进 `excludes`；图标用 `icon=` 写入 exe。

打包环境根目录默认取当前解释器所在环境，需要时用 `BASALT_CONDA` 指定：

```bash
set BASALT_CONDA=D:\Program Files\Anaconda\envs\tcnatt
python -m PyInstaller basalt-gui.spec --noconfirm --clean
```

### 自动打包（GitHub Actions）

`.github/workflows/build.yml` 在 Windows runner 上装 Pillow + PyInstaller 并打包：推 `main` 产出 artifact；推 `v*` tag 自动把 exe 挂到对应 Release。

```bash
git tag v1.1.0 && git push origin v1.1.0
```

## 仓库结构

```
basalt-launcher/
├── gui.py                  主程序（单文件，Tkinter + Canvas 自绘）
├── basalt_gateway.py       多 key 网关，仅标准库；给不同的人发不同的 key
├── logo.py                 图标生成脚本（SDF 绘制，改颜色/比例只改它）
├── regress.py              静态回归检查（i18n 键、名称收敛、适配档位等）
├── check_argv.py           引擎启动命令自检，不启动 GUI
├── config.example.json     配置模板
├── basalt-gui.spec         PyInstaller 打包配置
├── scripts/                引擎启停脚本模板（bat 与 sh）
├── docs/                   文档图片
├── GATEWAY.md              网关使用说明
```

以 `_` 开头的文件、`build/`、`dist/`、`_shots/`、`_dev/`、`_probe/` 都是开发期产物，已 gitignore，不进仓库。

## 隐私

本仓库不含任何密钥、账号、内网地址或本地绝对路径：

- 真实密钥只存在于本地 `basalt-launcher.json` 与网关的 `keys.json`，两者都已 gitignore；
- 示例与文档里出现的一律是 `你的引擎key`、`<服务器IP>`、`<仓库路径>` 这类占位符；
- 提交记录的作者邮箱为 GitHub 的 noreply 地址。

如果你 fork 后要提交，请先确认 `git status` 里没有 `basalt-launcher.json` / `keys.json` / `usage.json`。

## 许可

MIT。
