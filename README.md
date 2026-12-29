<div align="center">

<h1>
  <img src="logo-512.png" width="52" align="top" alt="Basalt Launcher Logo" />
  &nbsp;Basalt Launcher
</h1>

<h3>
  专为 Basalt 本地大模型引擎打造的原生桌面控制台
  <br/>
  <sub>Rust + Tauri v2 · Apple HIG 双主题 · 液态玻璃 MoE 专家矩阵</sub>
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
    <img src="https://img.shields.io/badge/下载_Windows_绿色便携版_(~2.8_MB)-0062CC?style=for-the-badge&logo=windows11&logoColor=white" alt="Download Portable Windows Zip" />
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
  <img src="docs/screenshots/overview-light.png" width="100%" alt="Basalt Launcher v2.0 运行概览与液态玻璃 MoE 专家分布图" />
</picture>

<sub><i>截图会自动跟随你的 GitHub 浅色 / 深色主题切换预览</i></sub>

</div>

---

## 这是什么？

**Basalt Launcher** 是面向本地大模型推理引擎 [Basalt](https://github.com/jesdga95/basalt) 的轻量级原生桌面控制台。它本身不加载权重也不做推理计算，而是通过异步 HTTP/SSE 实时观测引擎状态、可视化 MoE 专家分层驻留、管理模型与环境配置，并内置流式多模态对话与基准评测。

v2.0 从旧版 Python/Tkinter 彻底重写为 **Rust + Tauri v2 + Edge WebView2**，单文件压缩包仅约 **2.8 MB**，同一份程序自动适配两种角色：

- **本机服务模式**：当 `upstream` 指向本机回环地址或已配置引擎路径时，自动启用完整 **引擎管理** 页（进程启停、配置编辑、版本更新、环境修复与显存规划）。
- **远程客户端模式**：当 `upstream` 指向局域网或远程服务器时，自动隐藏本机引擎操作，作为纯净的实时监控与对话终端运行。

---

## 为什么升级到 v2.0？

| 核心特色 | 体验提升 |
| :--- | :--- |
| **Rust 原生零卡顿架构** | 后台 Tokio 全异步 SSE 拉流与硬件采集，彻底消除切页卡顿；支持 **90%–125%** WebView2 原生硬件无损缩放 |
| **Apple 液态玻璃 MoE 矩阵** | 原生高分屏 `Path2D` 纯矢量直绘，彻底告别发虚；浅色「清透冰玻」与深色「烟熏水晶」双主题原生融合 |
| **引擎更新预览 + 自动修环境** | 下载上游新引擎前先看更新说明；自动配置 `uv` / `.venv`（国内镜像切换）与 CUDA 13 `cuBLAS`，再跑 `basalt doctor` 复检 |
| **绿色便携 + 旧版无损迁移** | 全部配置、定价表与省钱账本收敛于 `basalt-launcher-data/`，v1.3.x 用户覆盖 exe 即可自动继承历史数据 |

---

## 核心特色一览

### 1. Apple 液态玻璃 MoE 专家分布矩阵

针对万级 MoE 专家在 **显存（VRAM）· 对卡（Peer）· 主机内存（RAM）· 固态盘（SSD）** 四层间的真实驻留与溢出，打造全宽纯矢量光学矩阵。即使在 95% 专家溢出至 SSD 的大模型场景下，清透冰玻 / 烟熏水晶单元依然粒粒分明、毫无糊感；支持 **悬停十字准星定位** 与 **点击层级一键透视聚焦**。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/moe-spotlight-light.png" alt="浅色模式：点击内存层级一键高亮透视" />
      <br/><sub><b>浅色液态冰玻</b> · 点击「内存 RAM」一键透视溢出分布</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/moe-crosshair-dark.png" alt="深色模式：悬停十字准星与实时坐标读数" />
      <br/><sub><b>深色烟熏水晶</b> · 悬停十字准星定位 + 实时单元坐标读数</sub>
    </td>
  </tr>
</table>

<br/>

### 2. 引擎更新预览 & 一键自动修复运行环境

过去更新上游 Basalt 引擎常遇到“不知道改了什么”“解压后缺 `.venv` 或 CUDA 13 `cuBLAS` 导致启动失败”。v2.0 在下载前提供格式化 Release Notes 预览，并内置 **4 步全自动升级流水线**（镜像下载 → 解压标记 → 自动准备独立 `uv` 并执行国内镜像 `uv sync` + 补齐 CUDA 13 `cuBLAS` → `basalt doctor` 自检切换）；若本机已存在残缺的新版目录，也能一键原地修复。

<p align="center">
  <img src="docs/screenshots/engine-update-modal.png" width="92%" alt="Basalt 引擎更新说明预览与 4 步自动修复流程" />
</p>

<br/>

### 3. 独立硬件遥测 & 官方 API 省钱账本

- **硬件状态**：Rust 后台直接读取 `nvidia-smi` 与系统接口，不依赖引擎是否启动；展示 GPU 显存/利用率/温度/功耗 4 枚矢量环表与 60 秒趋势曲线。
- **服务与省钱统计**：按可编辑的官方 API 百万 Token 单价表自动折算本地推理累计节省金额（区分缓存命中与未命中），内置近 7 日柱状图及 OpenAI / Anthropic / Responses / 局域网一键复制接入地址。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hardware-dark.png" alt="独立硬件遥测与 60 秒实时曲线" />
      <br/><sub><b>独立硬件遥测</b> · 4 枚 SVG 仪表盘 + 60 秒实时曲线</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/service-light.png" alt="官方 API 折算省钱统计与局域网接入" />
      <br/><sub><b>服务与省钱统计</b> · 7 日节省趋势 + 多协议 API 接入</sub>
    </td>
  </tr>
</table>

---

## 完整功能矩阵

### 实时监控与遥测

| 模块 | 核心能力 |
| :--- | :--- |
| **运行概览** | 实时生成 / 预填速度与历史峰值、弹性 KV 上下文上限、今日节省金额、液态玻璃 MoE 专家分布图与 60 秒速度曲线 |
| **并发槽位** | 逐槽位上下文占比、专家命中率（VRAM / Peer / CPU）、投机采样接受率、TTFT 与解码速度 |
| **硬件状态** | GPU 显存 / 利用率 / 温度 / 功耗 / PCIe 链路、CPU / 内存占用、磁盘剩余空间与 60 秒趋势图 |

### 引擎与模型管理

| 模块 | 核心能力 |
| :--- | :--- |
| **引擎管理** | 本机进程启停与端口探测、多版本管理与更新预览、`.venv` / CUDA 13 `cuBLAS` 自动修复、`basalt_config.json` 可视化编辑与显存/内存规划器 |
| **本地模型** | 自动扫描 `.basalt` 权重文件、解析二进制头校验、一键切换模型、设置启动默认模型与显存预检 |
| **模型下载中心** | 自动测速并切换 ModelScope 直连 / 镜像 / HF-Mirror / Hugging Face，支持断点续传与下载完成后自动写入配置 |

### 工作台与系统服务

| 模块 | 核心能力 |
| :--- | :--- |
| **流式对话** | 支持推理思考链折叠、图片多模态输入、采样参数调节与实时中止生成 |
| **基准评测 & 工具** | 4 套可复现吞吐评测套件、本地离线引擎文档阅读器、Tokenizer 分词查看、API 端点调试与一键导出诊断包 |
| **服务、日志与设置** | 7 日省钱账本与可编辑单价表、请求明细与 `/metrics`、分级日志控制台、浅/深双主题、中英文切换、90%–125% 原生缩放、开机自启与自更新进度条/回滚保护 |

---

## 安装与升级指南

> [!NOTE]
> **运行环境**：Windows 10 / 11（x64），依赖系统内置的 **Microsoft Edge WebView2 Runtime**（Windows 11 与常规更新的 Windows 10 已默认预装；精简版或 LTSC 系统如未安装可从微软官网补装 Evergreen Runtime）。

> [!TIP]
> **从 v1.3.x 旧版无损升级**：由于旧版 `v1.3.2–v1.3.6` 的重启替换脚本存在缺陷，升级至 v2.0 请直接下载最新 `basalt-launcher.zip`，用新版 `basalt-launcher.exe` 覆盖旧版可执行文件并**保留原有的 `basalt-launcher-data/` 目录**——你的全部连接配置、自定义定价表与历史按日省钱账本都会自动兼容继承。

### 方式一：绿色便携版（推荐）

1. 前往 [GitHub Releases](https://github.com/YJLLLLLL/basalt-launcher/releases/latest) 下载 `basalt-launcher.zip`；
2. **解压到固定目录**（请勿直接在压缩软件预览临时目录中运行，以免配置无法持久保存）；
3. 双击 `basalt-launcher.exe` 即可使用，所有状态均保存在同级 `basalt-launcher-data/` 文件夹内。

### 方式二：环境变量覆盖（可选）

适合多实例或脚本化启动场景，环境变量优先级高于 `basalt-launcher-data/basalt-launcher.json`：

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
