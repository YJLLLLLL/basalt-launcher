<div align="center">

<h1>
  <img src="logo-512.png" width="52" align="top" alt="Basalt Launcher Logo" />
  &nbsp;Basalt Launcher
</h1>

<h3>
  专为 Basalt 本地大模型推理引擎打造的轻量级原生桌面控制台
  <br/>
  <sub>Rust + Tauri v2 · Apple HIG 双主题 · 液态流光 & 光学晶格 MoE 专家控制台</sub>
</h3>

<p>
  <strong>简体中文</strong> &nbsp;·&nbsp; <a href="README_EN.md">English</a>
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
    <img src="https://img.shields.io/badge/下载_Windows_绿色便携版_(~3_MB)-0062CC?style=for-the-badge&logo=windows11&logoColor=white" alt="Download Portable Windows Zip" />
  </a>
  &nbsp;
  <a href="https://github.com/jesdga95/basalt">
    <img src="https://img.shields.io/badge/Basalt_推理引擎上游-1E293B?style=for-the-badge&logo=github&logoColor=white" alt="Basalt Engine Upstream" />
  </a>
</p>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/overview-light.png" />
  <img src="docs/screenshots/overview-light.png" width="100%" alt="Basalt Launcher 一屏 Bento 运行概览与液态流光 MoE 专家分布" />
</picture>

<sub><i>预览图自动跟随 GitHub 浅色 / 深色主题切换</i></sub>

</div>

---

## 项目简介

**Basalt Launcher** 是面向高性能本地大模型推理引擎 [Basalt](https://github.com/jesdga95/basalt) 的原生桌面控制台。它本身不加载模型权重，也不占用显存进行推理计算，而是通过异步 HTTP/SSE 实时观测推理吞吐与 MoE 专家分层状态，统一管理引擎环境、本地权重、在线模型下载与 API 接入，并内置流式多模态对话与基准评测工作台。

基于 **Rust + Tauri v2 + Edge WebView2** 构建，压缩包仅约 **3 MB**，解压即用。同一份可执行文件会根据连接目标自动切换运行角色：

- **本机服务模式**：当 `upstream` 指向本机回环地址或已配置引擎目录时，自动启用完整的 **引擎管理** 功能（进程启停、端口探测、多版本管理、更新提醒与环境自动修复、`basalt_config.json` 可视化编辑及环境自检）。
- **远程客户端模式**：当 `upstream` 指向局域网或远程主机时，自动隐藏本机进程操作，作为纯净的实时监控、模型调度与对话终端运行。

---

## 核心亮点

| 核心特性 | 说明 |
| :--- | :--- |
| **原生高性能与全站保活** | Rust + Tokio 全异步 SSE 拉流与硬件采样，页面切换零闪屏；对话流式生成、本地模型列表与模型库搜索状态跨页保持；支持 **90%–125%** WebView2 原生硬件缩放、系统托盘常驻与关闭确认提示 |
| **一屏 Bento 概览与 6 态顶栏流光** | 4 张核心 KPI 卡片内嵌 60 秒趋势折线与 7 日省钱柱状图，一屏尽览无需滚动；**6 态顶栏液态极光胶囊**将「正在生成 / 读取中」状态前置并渲染无缝左→右极光流与底部能量光轨，点击即可呼出毛玻璃快速切模型 |
| **双视图 MoE 专家分布** | 内置 **`液态流光`**（硬件自适应探测显存 / 对卡 / 内存 / 固态盘活跃层，持久化 60fps 光子粒子流 + 顶部层序光栅 + 实时升格飞弧）与 **`专家晶格`**（高分屏离屏缓存圆角光学玻璃六边形晶阵，双层透光区分待命与热点，智能齐边排布、平滑聚类形变、零串色单层聚焦） |
| **智能引擎管理与永久省钱账本** | 自动探测引擎目录（含嵌套子目录、运行进程与 `PATH`），**引擎新版本主动弹窗提醒**（含更新日志预览）；多源测速选路与断点续传模型库；`今日 / 近 7 日 / 全部累计` 永久归档省钱账本与多协议 API 地址一键复制 |

---

## 特色界面一览

### 1. 双视图 MoE 专家分布 & 顶栏快速切模型

围绕万级 MoE 专家在 **显存（VRAM · 翠绿）· 对卡（Peer · 宝蓝）· 内存（RAM · 琥珀）· 固态盘（SSD · 紫晶）** 四层间的驻留与实时迁移提供两种原生高分屏视图：

- **`液态流光`（默认，见顶部首图）**：自动探测活跃硬件层级并自适应宽度（无双卡/未溢出层不占空位），顶部光学层序光栅实时响应 60fps 持久化光子粒子流，专家从固态盘/内存升格至显存时以平滑飞弧直观呈现。
- **`专家晶格`**：采用高分屏离屏预渲染的圆角微倒角光学玻璃六边形，常驻待命格低饱和通透、路由热点晶莹亮起；支持智能齐边排布、`按层聚类`平滑形变、鼠标周围 `92px` 边缘微光感应、`1.14×` 悬浮透镜与 `Rxx/Cxx` 坐标准星，以及纯净零串色的单层聚焦透视。点击顶栏状态胶囊即可随时呼出毛玻璃 **「快速切换模型」** 菜单一键热切或卸载模型。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hex-lattice-dark.png" alt="暗色模式专家晶格：48x12 齐边圆角光学玻璃与 45 度激光扫光" />
      <br/><sub><b>暗色「专家晶格」</b> · 48×12 齐边圆角光学玻璃与本色激光扫光</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/quick-switcher.png" alt="浅色模式专家晶格与顶栏毛玻璃快速切换模型菜单" />
      <br/><sub><b>浅色「专家晶格」& 快速切换模型</b> · 顶栏胶囊一键呼出毛玻璃菜单</sub>
    </td>
  </tr>
</table>

<br/>

### 2. 在线模型库（Model Hub）与智能断点续传

内置聚合搜索与筛选工作台，整合 **魔搭 ModelScope、HF 国内镜像与 Hugging Face 官方源**，通过统一线路菜单一键测速并自动优选最快节点；下载前根据本机显存与内存动态估算部署适配度；底部可折叠下载队列支持即时暂停、继续、**单任务独立换源**、清理断点文件，并在下载完成后自动校验并登记至 `basalt_config.json`。

<p align="center">
  <img src="docs/screenshots/model-hub.png" width="94%" alt="在线模型库（Model Hub）聚合搜索、线路测速与断点续传下载队列" />
</p>

<br/>

### 3. 永久省钱账本 & 引擎全自动管理

- **服务与省钱统计**：按可定制单价表（可视化表单 + 高级 JSON 双向切换，区分缓存命中与未命中）持续追踪本地推理节省成本，随时在 **`今日 / 近 7 日 / 全部累计`** 间切换；7 日柱状图支持悬停查看当日节省金额、请求数与输入/输出 Token。
- **引擎管理**：集中管理多版本引擎目录、可视化编辑 `basalt_config.json` 与全宽两栏 **运行环境体检（`basalt doctor`）**，支持**新版本主动弹窗提醒（含更新日志预览）**以及 `.venv` / CUDA 13 `cuBLAS` 一键自动修复。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/service-savings.png" alt="服务与省钱统计：今日 / 近 7 日 / 全部累计永久账本与 API 接入" />
      <br/><sub><b>永久省钱账本 & 多协议接入</b> · 支持三档切换与可视化单价表</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/engine-manage.png" alt="引擎管理：多版本切换、config 编辑器与全宽两栏运行环境体检" />
      <br/><sub><b>引擎管理 & 环境体检</b> · 全局缓存零闪屏 + 全宽两栏自检</sub>
    </td>
  </tr>
</table>

---

## 完整功能矩阵

### 实时监控与遥测

| 模块 | 核心能力 |
| :--- | :--- |
| **运行概览** | 一屏 Bento 布局（4 张 KPI 卡片内嵌 60 秒生成/预填曲线与 7 日省钱柱状图，无需滚动）；6 态顶栏液态极光状态胶囊；`液态流光`（持久化 60fps 粒子流、光学光栅与升格飞弧）+ `专家晶格`（圆角光学玻璃六边形、智能齐边排布、聚类形变与零串色聚焦）双视图 MoE 专家分布 |
| **并发槽位** | 自适应双栏卡片网格，逐槽位展示上下文占比、专家分层命中率（VRAM / Peer / CPU）、投机采样接受率、TTFT 与解码速度；活跃槽位配备呼吸描边、跳动指示器与液态流光进度条 |
| **硬件状态** | 独立后台异步采集 `nvidia-smi` 与系统传感器（不依赖引擎连接），呈现 GPU 显存 / 利用率 / 温度 / 功耗 4 枚矢量环表、PCIe 链路、CPU / 内存 / 磁盘容量与 60 秒趋势曲线 |

### 引擎与模型管理

| 模块 | 核心能力 |
| :--- | :--- |
| **引擎管理** | 智能自动探测引擎安装目录、运行进程与 `PATH`；本机进程启停与端口探测；多版本共存与快速切换；上游更新说明预览；`.venv` 与 CUDA 13 `cuBLAS` 一键自动修复；`basalt_config.json` 可视化编辑与 `.bak` 自动备份；全宽两栏环境体检与 `basalt doctor` 自检 |
| **本地模型** | 自动扫描 `.basalt` 权重文件并校验二进制头，支持一键热切模型、设置默认启动模型、显存预检、写入配置与安全删除（统一玻璃确认框） |
| **在线模型库** | 多源聚合搜索与标签筛选、统一测速选路浮层、下载前硬件适配估算条、可折叠断点续传队列、单任务即时暂停 / 继续 / 换源 / 删除及下载完成自动入库配置 |

### 工作台与系统工具

| 模块 | 核心能力 |
| :--- | :--- |
| **流式对话** | 全局保活不断流（切换页面不中断生成、不丢记录）；内置 4 组快捷测试提问、Markdown 标题 / 列表 / 代码块渲染、思考过程折叠、视觉图片附件、采样参数调节、气泡底部一键复制与实时中止生成 |
| **评测、文档与工具** | 4 套可复现吞吐基准评测套件、内置离线引擎文档阅读器、Tokenizer / Detokenizer 分词工具、HTTP API 端点调试器、引擎运行时临时计数工具及一键导出诊断包 JSON |
| **服务、日志与设置** | `今日 / 近 7 日 / 全部累计` 永久归档省钱账本、可视化单价表（含高级 JSON 模式）、OpenAI / Anthropic / Responses / 局域网地址一键复制、请求明细与 `/metrics`、可过滤运行日志、浅 / 深双主题、中英文切换、90%–125% 原生缩放、托盘行为与开机自启、默认折叠的「高级与开发者选项」（Watchdog 守护脚本命令）以及带校验与回滚保护的应用内自更新 |

---

## 快速开始

> [!NOTE]
> **运行环境**：Windows 10 / 11（x64），依赖系统内置的 **Microsoft Edge WebView2 Runtime**（Windows 11 与常规更新的 Windows 10 已默认预装；精简版或 LTSC 系统如缺失可从微软官网安装 Evergreen Runtime）。

### 方式一：绿色便携版（推荐）

1. 前往 [GitHub Releases](https://github.com/YJLLLLLL/basalt-launcher/releases/latest) 下载 `basalt-launcher.zip`；
2. **解压到固定目录**（请勿直接在压缩软件预览临时目录内运行，以免配置无法持久保存）；
3. 双击 `basalt-launcher.exe` 即可使用。所有设置、自定义单价表与历史累计省钱账本均收敛保存于同级 `basalt-launcher-data/` 目录中，后续版本可直接在应用内一键更新。

### 方式二：环境变量覆盖（可选）

适合多实例或脚本化启动场景，环境变量优先级高于本地配置文件 `basalt-launcher-data/basalt-launcher.json`：

```powershell
$env:BASALT_UPSTREAM="http://192.168.1.10:8080"
$env:BASALT_API_KEY="sk-your-key"
$env:BASALT_LANG="zh"
.\basalt-launcher.exe
```

支持变量：`BASALT_UPSTREAM`、`BASALT_API_KEY`、`BASALT_LANG`（`zh` / `en`）、`BASALT_SLOTS`、`BASALT_ENGINE_CONFIG`、`BASALT_MODELS_DIR`。

### 方式三：从源码构建

前置依赖：Node.js 22+、Rust stable 工具链（Windows 需 MSVC Build Tools）。

```bash
# 安装前端依赖并启动开发调试
npm install
npm run tauri dev

# 构建前端并打包单文件 Windows 可执行程序
npm run build
npx tauri build --no-bundle
```

---

## 技术栈与致谢

- **架构**：[Tauri v2](https://v2.tauri.app/) · [Rust](https://www.rust-lang.org/)（Tokio / Reqwest / Sysinfo） · [React 19](https://react.dev/) · TypeScript · Vanilla CSS（Apple HIG Tokens）
- **上游推理引擎**：感谢 [jesdga95/basalt](https://github.com/jesdga95/basalt) 提供的高性能本地大模型与 MoE 分层推理引擎。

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
