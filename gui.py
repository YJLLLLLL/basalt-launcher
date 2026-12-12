#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Basalt 启动器：原生桌面窗口，图形化展示并操作远程 Basalt 推理引擎。

不启动 HTTP 服务，不跳浏览器。数据由后台线程从引擎 SSE 流读取，
主线程用 tkinter Canvas 自绘图表（折线、环形、柱状、进度条、专家热力图）。

用法：
    python gui.py                                   # 用配置或默认 127.0.0.1:8080
    python gui.py --upstream http://127.0.0.1:8080  # 在引擎本机运行
    python gui.py --api-key XXX
    python gui.py --lang en
    python gui.py --slots 6                         # 期望的并发槽位数
    python gui.py --config .\basalt-launcher.json   # 指定配置文件
"""
import argparse
import ctypes
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

# PyInstaller 打包后 Tcl/Tk 脚本库被放到 _tcl_data / _tk_data，需在导入 tkinter 前指路
if getattr(sys, "frozen", False):
    _base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    _tcl = os.path.join(_base, "_tcl_data")
    _tk = os.path.join(_base, "_tk_data")
    if os.path.isdir(_tcl):
        os.environ["TCL_LIBRARY"] = _tcl
    if os.path.isdir(_tk):
        os.environ["TK_LIBRARY"] = _tk

import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont
import tkinter.messagebox as mb


# ---------------------------------------------------------------- DPI
def _enable_dpi_awareness():
    """声明 Per-Monitor DPI Aware。

    进程若不声明，Windows 会把窗口当位图整体放大（150% 缩放下放大 1.5 倍），
    文字和线条全部发虚——界面"像从网页截图弄过来的"就是这个原因。
    必须在创建 Tk 根窗口之前调用。
    """
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_enable_dpi_awareness()

S = 1.0   # 逻辑像素（按 96 dpi 设计）→ 物理像素的系数，main() 里按实际 DPI 赋值


def P(v):
    """逻辑像素 → 物理像素整数。"""
    return int(round(v * S))


# ---------------------------------------------------------------- 配置
# 优先级：命令行 > 环境变量 > 配置文件 > 内置默认。
# 配置文件按顺序查找：程序所在目录的 basalt-launcher.json → ~/.basalt-launcher.json
# 仓库里只放 config.example.json；真实配置（含密钥）不要提交。
APP_HOME = os.path.dirname(sys.executable if getattr(sys, "frozen", False)
                           else os.path.abspath(__file__))
CFG_LOCAL = os.path.join(APP_HOME, "basalt-launcher.json")
CFG_USER = os.path.join(os.path.expanduser("~"), ".basalt-launcher.json")

DEFAULTS = {
    "upstream": "http://127.0.0.1:8080",   # 引擎地址，本机默认端口 8080
    "api_key": "",                          # 引擎若开启鉴权才需要
    "lang": "zh",                           # zh / en
    "slots": 3,                             # 期望的并发槽位数（引擎 --max-running）
    "models": [],                           # 手工补充的模型 ID（引擎 /v1/models 之外的）
    "bench": None,                          # 上次基准结果
    # 引擎启停（可选）。只有引擎和启动器跑在同一台机器时才有意义；
    # 留空则启动器只做客户端，不碰引擎进程。
    "engine_cmd": "",                       # 启动引擎的命令，例如 bash /opt/basalt/start.sh
    "engine_cwd": "",                       # 命令的工作目录，留空用当前目录
    "engine_stop_cmd": "",                  # 停止命令；留空则直接结束启动器拉起的进程
    "engine_config": "",                    # basalt_config.json 路径；留空则自动探测
    "models_dir": "",                       # 模型文件目录；留空则扫配置同目录与 models/
    "watchdog_stop_cmd": "",                # 停掉自动拉起引擎的守护脚本（改配置重启前必须先停）
    "watchdog_start_cmd": "",               # 恢复守护脚本
}
ENV_KEYS = {
    "upstream": "BASALT_UPSTREAM",
    "api_key": "BASALT_API_KEY",
    "lang": "BASALT_LANG",
    "slots": "BASALT_SLOTS",
    "engine_cmd": "BASALT_ENGINE_CMD",
    "engine_cwd": "BASALT_ENGINE_CWD",
    "engine_stop_cmd": "BASALT_ENGINE_STOP_CMD",
    "engine_config": "BASALT_ENGINE_CONFIG",
    "models_dir": "BASALT_MODELS_DIR",
    "watchdog_stop_cmd": "BASALT_WATCHDOG_STOP_CMD",
    "watchdog_start_cmd": "BASALT_WATCHDOG_START_CMD",
}
SLOTS_MIN, SLOTS_MAX = 1, 64                # 引擎 --max-running 的取值范围

LANG = "zh"
_CFG = {}                                   # 当前生效的配置文件内容
_CFG_PATH = None                            # 实际读到的配置文件路径


def load_cfg(path=None):
    """读配置文件，返回 (内容, 路径)。找不到或损坏时返回 ({}, None)。"""
    for p in ([path] if path else [CFG_LOCAL, CFG_USER]):
        if p and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return d, p
            except Exception:
                continue
    return {}, None


def save_cfg(d, path=None):
    """原子写入配置文件，成功返回 True。"""
    global _CFG, _CFG_PATH
    path = path or _CFG_PATH or CFG_USER
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        _CFG, _CFG_PATH = d, path
        return True
    except Exception:
        return False


def clamp_slots(v, default=DEFAULTS["slots"]):
    """槽位数收敛到引擎允许的范围。"""
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return default
    return max(SLOTS_MIN, min(SLOTS_MAX, n))


def resolve_settings(cli, config_path=None):
    """合并四层来源，返回 (设置, 来源)。cli 为 dict（argparse 的 vars()）。"""
    global _CFG, _CFG_PATH
    _CFG, _CFG_PATH = load_cfg(config_path)
    out, src = {}, {}
    for key, default in DEFAULTS.items():
        val = cli.get(key)
        env = os.environ.get(ENV_KEYS.get(key, ""), "").strip()
        if val not in (None, ""):
            out[key], src[key] = val, "cli"
        elif env:
            out[key], src[key] = env, "env"
        elif key in _CFG and _CFG[key] not in (None, ""):
            out[key], src[key] = _CFG[key], "config"
        else:
            out[key], src[key] = default, "default"
    out["slots"] = clamp_slots(out["slots"])
    if out["lang"] not in ("zh", "en"):
        out["lang"] = "zh"
    if not isinstance(out.get("models"), list):
        out["models"] = []
    return out, src


# ---------------------------------------------------------------- 文案（中 / 英）
# 术语尽量沿用引擎自带控制台 i18n 的官方译法
STR = {
    "app.title": ("Basalt 启动器", "Basalt Launcher"),
    "top.connecting": ("连接中…", "Connecting…"),
    "top.unreachable": ("无法连接 {url}", "Cannot reach {url}"),
    "top.ready": ("就绪", "Ready"),
    "top.loading": ("加载中", "Loading"),
    "top.unloaded": ("未加载", "Not loaded"),
    "top.nomodel": ("无模型", "No model"),
    "top.reading": ("读取中", "Reading"),
    "top.generating": ("生成中", "Generating"),
    "top.queued": ("排队 {n}", "{n} queued"),
    "banner.off": ("引擎未运行 · 下面显示的是上次连接的数据或空状态。点「引擎」页启动引擎，或检查 upstream 地址。",
                   "Engine is not running · data below is stale or empty. Start it on the Engine tab, or check the upstream address."),
    "banner.localOff": ("引擎未运行 · 本机可到「引擎」页启动；其他页面要等引擎起来才有数据。",
                        "Engine is not running · start it on the Engine tab; other pages will fill in once it is up."),
    "btn.console": ("原生控制台", "Web console"),
    "btn.load": ("加载模型", "Load model"),
    "btn.unload": ("卸载模型", "Unload model"),
    "btn.lang": ("English", "中文"),
    "dlg.unload": ("卸载模型", "Unload model"),
    "dlg.unloadAsk": ("卸载会中断正在进行的请求，确定吗？", "Unloading interrupts running requests. Continue?"),
    "dlg.pickModel": ("选择要加载的模型", "Pick a model to load"),
    "dlg.noModels": ("模型列表为空", "The model list is empty"),

    "nav.monitor": ("监控", "Monitor"),
    "nav.engine": ("引擎与模型", "Engine & models"),
    "nav.tools": ("工具", "Tools"),
    "tab.ov": ("概览", "Overview"),
    "tab.slots": ("槽位", "Slots"),
    "tab.hw": ("硬件", "Hardware"),
    "tab.models": ("模型", "Models"),
    "tab.lib": ("模型库", "Library"),
    "lib.hint": ("从引擎自带文档读取模型清单与下载命令；下载在服务器上执行。", "Model list and download commands come from the engine's own docs."),
    "lib.refresh": ("刷新", "Refresh"),
    "lib.updated": ("上次更新 {t}", "Updated {t}"),
    "lib.none": ("没读到模型下载信息", "No download information found"),
    "lib.copy": ("复制命令", "Copy command"),
    "lib.run": ("在服务器下载", "Download on server"),
    "lib.runAsk": ("在服务器上执行：\n{cmd}\n\n下载会占用磁盘并需要联网，确定继续？", "Run on the server:\n{cmd}\n\nThis needs disk space and network. Continue?"),
    "lib.started": ("已启动下载，输出见日志页「进程」", "Download started; see Logs → Process"),
    "lib.openDoc": ("查看文档", "Open doc"),
    "tab.svc": ("服务", "Service"),
    "tab.eng": ("引擎", "Engine"),
    "eng.proc": ("引擎进程", "Engine process"),
    "eng.cfg": ("配置文件", "Configuration file"),
    "eng.cfgSub": ("basalt_config.json · 保存会重写文件并留一份 .bak", "basalt_config.json · saving rewrites it and keeps a .bak"),
    "eng.files": ("模型文件", "Model files"),
    "eng.start": ("启动", "Start"),
    "eng.stop": ("停止", "Stop"),
    "eng.restart": ("重启", "Restart"),
    "eng.refresh": ("刷新", "Refresh"),
    "eng.browse": ("浏览…", "Browse…"),
    "eng.reload": ("重新读取", "Reload"),
    "eng.addModel": ("添加模型条目", "Add model entry"),
    "eng.save": ("保存", "Save"),
    "eng.saveRestart": ("保存并重启引擎", "Save and restart"),
    "eng.alias": ("别名", "Alias"),
    "eng.host": ("监听地址", "Listen address"),
    "eng.port": ("端口", "Port"),
    "eng.inCfg": ("已在配置", "In config"),
    "eng.loaded": ("当前加载", "Loaded"),
    "eng.use": ("加入配置", "Add to config"),
    "eng.delete": ("删除", "Delete"),
    "eng.deleteAsk": ("确定删除模型文件 {n}？此操作不可撤销。", "Delete model file {n}? This cannot be undone."),
    "eng.deleted": ("已删除模型文件 {n}", "Deleted model file {n}"),
    "eng.deleteErr": ("删除失败：{e}", "Delete failed: {e}"),
    "eng.noFiles": ("没有扫描到 .basalt 文件", "No .basalt files found"),
    "eng.cfgMissing": ("没找到 basalt_config.json，点「浏览…」选一次", "basalt_config.json not found; use Browse…"),
    "eng.cfgBad": ("配置文件读不出来", "Cannot read the config file"),
    "eng.cfgSaved": ("已保存配置 {p}（原文件备份为 .bak）", "Saved {p} (previous file kept as .bak)"),
    "eng.cfgSaveErr": ("保存配置失败：{e}", "Saving config failed: {e}"),
    "eng.notRunning": ("本机没有检测到引擎进程", "No engine process found on this machine"),
    "eng.startedByUs": ("由启动器拉起", "Started by the launcher"),
    "eng.foundOnPort": ("端口 {port} 上有引擎在监听", "An engine is listening on port {port}"),
    "eng.otherOnPort": ("端口 {port} 被其他进程占用：PID {pid} {name}（不会结束它）",
                        "Port {port} is used by another process: PID {pid} {name} (not touching it)"),
    "eng.refuseKill": ("PID {pid} ({name}) 不是 Basalt 引擎，为安全起见不会结束它。请先停掉占用端口 {port} 的程序。",
                       "PID {pid} ({name}) is not a Basalt engine; refusing to kill it. "
                       "Stop whatever is using port {port} first."),
    "eng.startCmd": ("启动命令", "Start command"),
    "eng.autoCmd": ("（自动：basalt serve --config 配置文件）", "(auto: basalt serve --config <file>)"),
    "eng.watchdog": ("守护脚本", "Watchdog"),
    "eng.watchdogStop": ("停守护脚本", "Stopping watchdog"),
    "eng.watchdogStart": ("恢复守护脚本", "Resuming watchdog"),
    "eng.killPid": ("结束进程 PID {pid} ({name})", "Killing PID {pid} ({name})"),
    "eng.noStartCmd": ("没有可用的启动命令：既没配 engine_cmd，也没找到 basalt.exe", "No start command: neither engine_cmd nor basalt.exe found"),
    "eng.restarting": ("正在重启引擎…", "Restarting engine…"),
    "eng.restartAsk": ("配置已保存。重启引擎会中断正在进行的请求，确定继续？", "Config saved. Restarting interrupts running requests. Continue?"),
    "eng.busyWarn": ("当前有请求正在处理！", "A request is being processed right now!"),
    "svc.status": ("服务状态", "Service status"),
    "svc.runtime": ("运行时", "Runtime"),
    "svc.today": ("今日 API", "Today's API"),
    "svc.connect": ("接入指南", "Connect your tools"),
    "svc.engine": ("引擎进程", "Engine process"),
    "svc.loading": ("加载中 {p}%", "Loading {p}%"),
    "svc.reading": ("读取提示词", "Reading prompt"),
    "svc.ready": ("就绪", "Ready"),
    "svc.asleep": ("休眠", "Asleep"),
    "svc.unloaded": ("未加载模型", "No model loaded"),
    "svc.uptime": ("已运行 {t}", "Up {t}"),
    "svc.requests": ("请求", "Requests"),
    "svc.success": ("成功率", "Success"),
    "svc.tokensIn": ("输入 token", "Input tokens"),
    "svc.tokensOut": ("输出 token", "Output tokens"),
    "svc.failed": ("失败", "Failed"),
    "svc.avgSpeed": ("平均生成", "Avg speed"),
    "svc.ttft": ("首字 p50", "TTFT p50"),
    "svc.noData": ("暂无数据", "No data yet"),
    "svc.copy": ("复制", "Copy"),
    "svc.copied": ("已复制", "Copied"),
    "svc.apiKeySet": ("已设置（界面不显示明文）", "Set (never shown)"),
    "svc.apiKeyUnset": ("未设置", "Not set"),
    "svc.example": ("示例", "Example"),
    "svc.localOnly": ("引擎在远程服务器上：启动器只能启停本机引擎。远程启停请在服务器上操作，或等待 SSH 控制通道。",
                      "The engine runs on a remote server: the launcher can only start/stop a local engine."),
    "svc.noCmd": ("未配置 engine_cmd，顶栏不会出现启停按钮。", "engine_cmd is not configured."),
    "svc.k.conc": ("并发", "Concurrency"),
    "svc.k.ctx": ("上下文", "Context"),
    "svc.k.elastic": ("弹性 KV 上限", "Elastic KV"),
    "svc.k.vision": ("图像输入", "Vision"),
    "svc.k.struct": ("结构化输出", "Structured output"),
    "svc.k.dialects": ("协议", "Dialects"),
    "svc.k.cache": ("缓存上限", "Cache max"),
    "svc.k.last": ("上次计时", "Last timings"),
    "svc.k.draft": ("草稿接受率", "Draft accept"),
    "svc.queued": ("排队", "queued"),
    "svc.preempted": ("抢占", "preempted"),
    "svc.enabled": ("已启用", "Enabled"),
    "svc.disabled": ("未启用", "Disabled"),
    "svc.available": ("可用", "available"),
    "svc.constrained": ("约束解码", "constrained"),
    "svc.read": ("读", "read"),
    "svc.write": ("写", "write"),
    "svc.state": ("状态", "State"),
    "svc.st.idle": ("未运行", "Not running"),
    "svc.st.starting": ("启动中", "Starting"),
    "svc.st.running": ("运行中", "Running"),
    "svc.st.stopping": ("停止中", "Stopping"),
    "svc.st.failed": ("启动失败", "Failed"),
    "btn.models": ("模型", "Models"),
    "btn.engineStart": ("启动引擎", "Start engine"),
    "btn.engineStop": ("停止引擎", "Stop engine"),
    "eng.starting": ("启动引擎：{cmd}", "Starting engine: {cmd}"),
    "eng.startFailed": ("启动引擎失败：{err}", "Failed to start engine: {err}"),
    "eng.exited": ("引擎进程已退出，退出码 {code}", "Engine process exited with code {code}"),
    "eng.stopping": ("执行停止命令：{cmd}", "Running stop command: {cmd}"),
    "eng.stoppingProc": ("正在结束引擎进程…", "Terminating engine process…"),
    "eng.stopDone": ("停止命令已执行，退出码 {code}", "Stop command finished with code {code}"),
    "eng.stopFailed": ("停止命令失败：{err}", "Stop command failed: {err}"),
    "models.current": ("当前：{id}", "Current: {id}"),
    "models.none": ("引擎没有返回模型列表", "The engine returned no models"),
    "models.hint": ("同一引擎同时只加载一个模型；切换会结束当前引擎并启动目标模型。",
                    "One model is loaded at a time; switching ends the current engine and starts the target."),
    "models.refresh": ("刷新", "Refresh"),
    "models.updated": ("上次刷新 {t}", "Updated {t}"),
    "models.load": ("加载", "Load"),
    "models.unload": ("卸载", "Unload"),
    "models.switching": ("切换中…", "Switching…"),
    "models.manual": ("手工添加", "Manual"),
    "models.unknown": ("引擎未列出", "Not listed"),
    "models.remove": ("移除", "Remove"),
    "models.add": ("补充模型", "Add model"),
    "models.addHint": ("引擎 /v1/models 里没有的模型，填 ID 后添加",
                       "For models missing from /v1/models, type the ID"),
    "models.addBtn": ("添加", "Add"),
    "models.vision": ("图像", "Vision"),
    "models.ctx": ("上下文 {n}", "Context {n}"),
    "models.reasoning": ("推理 {n} 档", "{n} reasoning levels"),
    "models.status.loaded": ("已加载", "Loaded"),
    "models.status.loading": ("加载中", "Loading"),
    "models.status.starting": ("启动中", "Starting"),
    "models.status.asleep": ("休眠", "Asleep"),
    "models.status.unloaded": ("未加载", "Unloaded"),
    "tab.req": ("请求", "Requests"),
    "tab.logs": ("日志", "Logs"),
    "tab.chat": ("对话", "Chat"),
    "tab.bench": ("基准", "Benchmark"),
    "tab.docs": ("文档", "Docs"),
    "tab.tools": ("工具", "Tools"),

    "ov.decode": ("解码", "Decode"),
    "ov.decodeSub": ("每秒生成 token 数", "Tokens generated per second"),
    "ov.prefill": ("预填充", "Prefill"),
    "ov.prefillSub": ("每秒读取提示 token 数", "Prompt tokens read per second"),
    "ov.best": ("最佳 {v} tok/s · {n} tok", "Best {v} tok/s · {n} tok"),
    "ov.last": ("上次 {n} tok / {s} s · {p}% 缓存", "Last {n} tok / {s} s · {p}% cached"),
    "ov.wait": ("等待数据", "Waiting for data"),
    "ov.experts": ("专家", "Experts"),
    "ov.expertsSub": ("上次请求的专家查找去向", "Where the last request's expert lookups were served"),
    "ov.tier.vram": ("显存", "VRAM"),
    "ov.tier.peer": ("对卡", "Peer card"),
    "ov.tier.ram": ("内存", "RAM"),
    "ov.tier.ssd": ("固态盘", "SSD"),
    "ov.allResident": ("全部 {n} 个专家常驻显存", "All {n} experts resident in VRAM"),
    "ov.spill": ("{a}/{b} 专家在固态盘（{g}）", "{a}/{b} experts on SSD ({g})"),
    "ov.mapTitle": ("每格 {per} 个专家，按层顺序排列；颜色越深表示该格被路由得越多",
                    "Each cell is {per} experts in layer order; darker = routed more"),
    "ov.mapWeights": ("每格 {per} 个专家，按层顺序排列；颜色表示权重所在位置（暂无最近的路由数据）",
                      "Each cell is {per} experts in layer order; tinted by where the weights live "
                      "(no recent routing data)"),
    "ov.mapNone": ("暂无请求", "no request yet"),
    "ov.engine": ("引擎", "Engine"),
    "ov.totals": ("累计", "Totals"),
    "ov.totalsSub": ("自引擎启动以来", "Since the engine started"),
    "ov.k.model": ("模型", "Model"),
    "ov.k.version": ("版本", "Version"),
    "ov.k.quant": ("量化", "Quant"),
    "ov.k.context": ("上下文", "Context"),
    "ov.k.slots": ("槽位", "Slots"),
    "ov.k.spec": ("投机解码", "Speculative"),
    "ov.k.kv": ("KV 格式", "KV format"),
    "ov.k.expertCache": ("专家缓存", "Expert cache"),
    "ov.k.ramExperts": ("内存专家", "RAM experts"),
    "ov.k.spill": ("溢出", "Spill"),
    "ov.k.vramFree": ("空闲显存", "Free VRAM"),
    "ov.k.upstream": ("上游", "Upstream"),
    "ov.v.slots": ("{n} 槽 · 活跃 {a}", "{n} slots · {a} busy"),
    "ov.v.spec": ("{n} 步 · MTP {m}", "{n} steps · MTP {m}"),
    "ov.v.off": ("关", "off"),
    "ov.v.resident": ("常驻", "resident"),
    "ov.v.none": ("无", "none"),
    "ov.v.cacheSlots": ("{m}（{n} 槽）", "{m} ({n} slots)"),
    "ov.t.requests": ("请求数", "Requests"),
    "ov.t.prompt": ("提示词", "Prompt"),
    "ov.t.reuse": ("缓存复用", "Cache reuse"),
    "ov.t.cost": ("成本", "Cost"),
    "ov.t.parked": ("停放会话", "Parked chats"),
    "ov.t.restored": ("恢复", "Restored"),
    "ov.t.parkedV": ("{n} 个 · {m} MiB", "{n} · {m} MiB"),
    "ov.t.restoredV": ("{n} 次 · {ms} ms", "{n} × · {ms} ms"),

    "slots.slot": ("槽位 {n}", "Slot {n}"),
    "slots.busy": ("运行中", "Busy"),
    "slots.idle": ("空闲", "Idle"),
    "slots.context": ("上下文", "Context"),
    "slots.lookups": ("专家查找", "Expert lookups"),
    "slots.drafts": ("草稿", "Drafts"),
    "slots.output": ("生成", "Output"),
    "slots.accept": ("按草稿位置的接受率", "Acceptance by draft position"),
    "slots.accepted": ("接受 {p}%", "accept {p}%"),
    "slots.avgWindow": ("平均窗口 {n}", "avg window {n}"),
    "slots.ttft": ("首字 {n}s", "TTFT {n}s"),
    "slots.read": ("读取 {n} ms", "read {n} ms"),
    "slots.none": ("无槽位数据", "No slot data"),
    "slots.count": ("槽位数量", "Slots"),
    "slots.custom": ("自定义", "Custom"),
    "slots.apply": ("应用", "Apply"),
    "slots.noteOk": ("引擎实际 {n} 个槽位", "Engine runs {n} slots"),
    "slots.noteDiff": ("引擎实际 {n} 个槽位（由服务端 --max-running 决定）· 配置 {m}，多出的按「未创建」显示",
                       "Engine runs {n} slots (server --max-running) · configured {m}, extras shown as not created"),
    "slots.absent": ("未创建", "Not created"),
    "slots.absentHint": ("引擎当前没有这个槽位；槽位数由服务端 --max-running 决定。",
                         "The engine has no such slot; the count comes from the server's --max-running."),
    "ov.v.slotsCfg": ("配置 {m}", "configured {m}"),
    # 概览信息层级：一级「运行状态」→ 二级「性能趋势 / 专家去向」→ 三级「引擎详情」
    "ov.hero": ("运行状态", "At a glance"),
    "ov.trend": ("性能趋势", "Performance trend"),
    "ov.trendSub": ("最近请求的速度变化", "Speed across recent requests"),
    "ov.detail": ("引擎详情", "Engine details"),
    "ov.sec.runtime": ("运行参数", "Runtime"),
    "ov.sec.totals": ("累计", "Since start"),
    "ov.m.ctx": ("上下文", "Context"),
    "ov.m.slots": ("槽位", "Slots"),
    "ov.m.queued": ("排队", "Queued"),

    "hw.vram": ("显存", "VRAM"),
    "hw.util": ("利用率", "Utilization"),
    "hw.temp": ("温度", "Temp"),
    "hw.vramParts": ("显存构成", "VRAM breakdown"),
    "hw.experts": ("专家", "Experts"),
    "hw.kv": ("KV", "KV"),
    "hw.other": ("其他", "Other"),
    "hw.pcie": ("PCIe {g}/{gm} x{w} · 收 {r} MB · 发 {t} MB",
                "PCIe {g}/{gm} x{w} · in {r} MB · out {t} MB"),
    "hw.throttle": ("降频：{v}", "Throttling: {v}"),
    "hw.noGpu": ("无显卡数据", "No GPU readings"),
    "hw.cpuRam": ("处理器与内存", "CPU and memory"),
    "hw.cpu": ("处理器占用", "CPU load"),
    "hw.ram": ("内存 ", "RAM "),
    "hw.disk": ("磁盘读取 {v} MB/s · 空闲显存 {f}", "Disk read {v} MB/s · free VRAM {f}"),
    "hw.disk60": ("最近 60 秒读取速率", "Read rate, last 60 s"),
    "hw.util60": ("利用率 · 最近 60 秒", "Utilization · last 60 s"),
    "hw.h2d": ("主机 → 显卡 {v} GB/s", "Host → GPU {v} GB/s"),

    "req.records": ("记录", "Transcripts"),
    "req.metrics": ("指标", "Metrics"),
    "req.all": ("全部", "All"),
    "req.active": ("活动", "Active"),
    "req.errors": ("错误", "Errors"),
    "req.search": ("按 id、路径或模型过滤", "Filter by id, path or model"),
    "req.clear": ("清除记录", "Clear all"),
    "req.clearAsk": ("清除服务器上保存的请求记录，确定吗？", "Clear the request records kept on the server?"),
    "req.none": ("暂无请求", "No requests yet"),
    "req.noMatch": ("无匹配请求", "No request matches"),
    "req.pick": ("选一条请求以阅读提示词、思考与回答", "Pick a request to read its prompt, thinking and answer"),
    "req.read": ("读取", "Read"),
    "req.tools": ("工具", "Tools"),
    "req.request": ("请求", "Request"),
    "req.response": ("响应", "Response"),
    "req.th.time": ("时间", "Time"),
    "req.th.path": ("路径", "Path"),
    "req.th.state": ("状态", "State"),
    "req.th.prompt": ("提示", "Prompt"),
    "req.th.cached": ("缓存", "Cached"),
    "req.th.out": ("输出", "Output"),
    "req.th.rate": ("速率", "Rate"),
    "req.th.ttft": ("首字", "TTFT"),
    "req.th.dur": ("时长", "Duration"),
    "req.th.slot": ("槽", "Slot"),
    "req.th.reuse": ("复用", "Reuse"),
    "req.th.dec": ("解码", "Decode"),
    "req.th.hit": ("命中", "Hit"),
    "req.th.draft": ("草稿", "Draft"),
    "req.th.fin": ("结束", "Finish"),
    "req.streamed": ("流式：回复以事件形式发出，没有单一主体。文本见「读取」。",
                     "Streamed: the reply went out as events and has no single body. See Read."),
    "req.trunc": ("（此视图已截断）", "(cut short in this view)"),
    "req.cutShort": ("请求主体被截断，无法作为对话阅读；原文见「请求」页。",
                     "The request body was cut short, so it can't be read as a conversation; see Request."),
    "req.noTools": ("此请求未提供工具。", "This request offered no tools."),
    "req.noToolCalls": ("没有工具调用。", "No tool calls."),
    "req.prompt": ("提示词", "Prompt"),
    "req.thinking": ("思考", "Thinking"),
    "req.answer": ("回答", "Answer"),
    "req.foot": ("{n} / {cap} 条记录保留在服务器内存中", "{n} of {cap} records kept on the server"),

    "logs.live": ("实时 · {n} 行", "Live · {n} lines"),
    "logs.connecting": ("连接中", "Connecting"),
    "logs.all": ("全部", "All"),
    "logs.warn": ("警告及以上", "Warnings"),
    "logs.eng": ("引擎", "Engine"),
    "logs.srv": ("服务", "Server"),
    "logs.proc": ("进程", "Process"),
    "logs.clear": ("清空", "Clear"),

    "chat.salty": ("Salty 助手（可读本机状态与文档）", "Salty (reads live state and docs)"),
    "chat.think": ("思考", "Thinking"),
    "chat.effort": ("推理强度", "Reasoning effort"),
    "chat.send": ("发送", "Send"),
    "chat.stop": ("停止", "Stop"),
    "chat.new": ("新对话", "New chat"),
    "chat.hint": ("Ctrl+Enter", "Ctrl+Enter"),
    "chat.attach": ("附件", "Attach"),
    "chat.clearAttach": ("清空附件", "Clear files"),
    "chat.export": ("导出", "Export"),
    "chat.params": ("参数", "Params"),
    "chat.sampling": ("采样参数（当前生效值取自 /props，留空则用引擎默认）", "Sampling (defaults shown by /props)"),
    "chat.exported": ("已导出 {p}", "Exported {p}"),
    "chat.attachTooBig": ("图片超过 20 MB，引擎一般不接受：{n}", "Image over 20 MB: {n}"),
    "chat.attachOnly": ("（见附件）", "(see attachments)"),
    "chat.you": ("你", "You"),
    "chat.model": ("模型", "Model"),
    "chat.thinking": ("思考：", "Thinking: "),
    "chat.failed": ("失败：{e}", "Request failed: {e}"),
    "chat.streamErr": ("流中断：{e}", "Stream interrupted: {e}"),
    "chat.toolState": ("查看实时状态", "Checking live state"),
    "chat.toolSearch": ("搜索文档：{q}", "Searching docs: {q}"),
    "chat.toolRead": ("读取文档：{p}", "Reading doc: {p}"),
    "chat.toolErr": ("工具失败：{e}", "Tool failed: {e}"),
    "chat.budget": ("工具预算已用完，按现有结果作答。", "Tool budget used up; answering from what we have."),
    "chat.noModel": ("未加载模型", "No model loaded"),
    "chat.empty": ("发送一条消息，试用已加载的模型。", "Send a message to try the loaded model."),
    "chat.stat": ("{rate} tok/s · {n} tok · TTFT {ttft} ms", "{rate} tok/s · {n} tok · TTFT {ttft} ms"),

    "bench.title": ("基准测试", "Benchmark"),
    "bench.intro": ("对已加载的模型运行一次四个固定提示。已关闭思考。顺序固定，不可只跑其中一项。",
                    "Runs four fixed prompts against the loaded model, once. Thinking is off. The order is fixed."),
    "bench.model": ("模型", "Model"),
    "bench.gpu": ("GPU", "GPU"),
    "bench.run": ("运行", "Run"),
    "bench.cancel": ("取消", "Cancel"),
    "bench.again": ("再次运行", "Run again"),
    "bench.pending": ("等待", "Pending"),
    "bench.running": ("运行中", "Running"),
    "bench.done": ("完成", "Done"),
    "bench.failed": ("失败：{msg}", "Failed: {msg}"),
    "bench.cancelled": ("已取消", "Cancelled"),
    "bench.noModel": ("没有已加载的模型。", "No model is loaded."),
    "bench.waitIdle": ("请等待服务器空闲", "Wait for the server to be idle"),
    "bench.measuring": ("测量中", "Measuring"),
    "bench.conv": ("对话", "Conversation"),
    "bench.struct": ("结构化 JSON", "Structured JSON"),
    "bench.prose": ("散文", "Prose"),
    "bench.prefill": ("预填充 (16K)", "Prefill (16K)"),
    "bench.acc": ("接受率 {v}%", "acceptance {v}%"),
    "bench.len": ("每步 {v} token", "{v} tok / step"),
    "bench.est": ("服务器未返回计时：速度按墙钟时间计算。",
                  "The server sent no timings: rates here come from the wall clock."),
    "bench.last": ("上次结果 · {t}", "Last run · {t}"),

    "docs.search": ("搜索", "Search"),
    "docs.placeholder": ("输入关键词，例如 experts、kv、slots", "Words to search for, e.g. experts, kv, slots"),
    "docs.none": ("没有结果", "No results"),
    "docs.results": ("{n} 条结果", "{n} results"),
    "docs.read": ("读取", "Read"),
    "docs.failed": ("失败：{e}", "Failed: {e}"),
    "docs.pick": ("选一条结果以阅读该页", "Pick a result to read the page"),
    "docs.th.doc": ("文档", "Page"),
    "docs.th.head": ("章节", "Section"),

    "tools.tokenize": ("分词", "Tokenize"),
    "tools.detokenize": ("反分词", "Detokenize"),
    "tools.tokIn": ("文本", "Text"),
    "tools.tokOut": ("token", "Tokens"),
    "tools.tokHint": ("输入文本，点「分词」", "Type text, then Tokenize"),
    "tools.detokHint": ("输入 token id，用空格或逗号分隔", "Token ids, separated by spaces or commas"),
    "tools.endpoints": ("端点查看", "Endpoint inspector"),
    "tools.engine": ("引擎操作", "Engine actions"),
    "tools.wake": ("唤醒", "Wake"),
    "tools.resetTotals": ("重置总计", "Reset totals"),
    "tools.resetAsk": ("重置累计统计（当前值会另存为 .prev.json），确定吗？",
                       "Reset the totals (the current ones are kept in .prev.json). Continue?"),
    "tools.vram": ("专家缓存保留显存", "Expert cache reserve"),
    "tools.vramHint": ("MiB，留空表示不限制", "MiB, empty for none"),
    "tools.apply": ("应用", "Apply"),
    "tools.vramAsk": ("这会改变引擎的显存预算，可能影响正在运行的请求。确定吗？",
                      "This changes the engine's VRAM budget and may affect running requests. Continue?"),
    "tools.pricing": ("定价（每百万 token 美元）", "Pricing (USD per million tokens)"),
    "tools.pIn": ("输入", "Input"),
    "tools.pOut": ("输出", "Output"),
    "tools.pCw": ("缓存写入", "Cache write"),
    "tools.pCh": ("缓存命中", "Cache hit"),
    "tools.save": ("保存", "Save"),
    "tools.models": ("模型", "Models"),
    "tools.diag": ("诊断", "Diagnostics"),
    "tools.diagBtn": ("导出诊断信息", "Export diagnostics"),
    "tools.diagDone": ("已复制到剪贴板，并保存到 {p}", "Copied to clipboard and saved to {p}"),
    "tools.sent": ("已发送：{p}", "Sent: {p}"),
    "tools.failed": ("失败：{e}", "Failed: {e}"),
    "tools.ok": ("完成", "Done"),
}


def tr(key, **kw):
    pair = STR.get(key)
    if not pair:
        return key
    s = pair[0] if LANG == "zh" else pair[1]
    if kw:
        try:
            return s.format(**kw)
        except Exception:
            return s
    return s


# ---------------------------------------------------------------- 设计令牌（Apple HIG 语义色，浅色）
class C:
    # 背景三级：整页 / 卡片 / 卡片内再分组
    BG = "#F2F2F7"        # systemGroupedBackground
    CARD = "#FFFFFF"      # secondaryGroupedBackground
    # 前景文字：label / secondaryLabel / tertiaryLabel
    # 次要与三级文字按 WCAG AA 取值（≤17px 文字需 4.5:1），不直接用 60% 不透明度的合成值
    TEXT = "#1C1C1E"
    TEXT2 = "#6E6E73"
    TEXT3 = "#8E8E93"     # 仅用于占位符与装饰性文字
    # 分隔线
    SEP = "#E5E5EA"       # 卡片内发丝线
    SEP2 = "#C6C6C8"      # opaqueSeparator
    # 填充（systemFill 系列在白底上的合成值）
    FILL = "#EFEFF1"      # tertiaryFill，轨道背景
    FILL2 = "#E4E4E8"     # systemFill，悬停
    HOVER = "#DCDCE1"
    # 系统色
    BLUE = "#007AFF"
    BLUE_D = "#0062CC"
    GREEN = "#34C759"
    ORANGE = "#FF9500"
    RED = "#FF3B30"
    PURPLE = "#AF52DE"
    TEAL = "#30B0C7"
    INDIGO = "#5856D6"
    GRAY = "#8E8E93"
    # 卡片投影：Canvas 不能模糊，用两层极浅的偏移圆角矩形近似
    SH1 = "#E9E9EE"
    SH2 = "#F0F0F4"


# 间距与圆角（逻辑像素，按 96 dpi 设计）
class G:
    PAGE = 20      # 页面左右边距
    GAP = 16       # 卡片间距
    PAD = 16       # 卡片内边距
    S1, S2, S3, S4, S5 = 4, 8, 12, 16, 24
    R_CARD = 14
    R_CTRL = 8
    R_PILL = 999


# 字体：Windows 11 的 Segoe UI Variable 对应 SF Pro，Display 用于大字号，Text 用于正文。
# 非 Windows 平台没有这些字体，按平台候选列表挑第一个系统里真实存在的，避免回退成难看的默认字体。
_FAM = None
_FAM_CANDIDATES = {
    "win32": (["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"],
              ["Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI"],
              ["Cascadia Mono", "Consolas", "Courier New"]),
    "darwin": (["SF Pro Text", "Helvetica Neue", "PingFang SC"],
               ["SF Pro Display", "Helvetica Neue", "PingFang SC"],
               ["SF Mono", "Menlo", "Monaco"]),
    "linux": (["Inter", "Noto Sans CJK SC", "Noto Sans", "DejaVu Sans", "Cantarell"],
              ["Inter Display", "Inter", "Noto Sans CJK SC", "Noto Sans", "DejaVu Sans"],
              ["JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono", "Monospace"]),
}


def _families():
    """返回 (正文, 大字, 等宽) 三个字体族名。首次调用时才查系统字体列表。"""
    global _FAM
    if _FAM is not None:
        return _FAM
    key = sys.platform if sys.platform in _FAM_CANDIDATES else "linux"
    text, disp, mono = _FAM_CANDIDATES[key]
    try:
        have = set(tkfont.families())
    except Exception:
        have = set()

    def pick(cands):
        for c in cands:
            if c in have:
                return c
        return cands[-1]

    _FAM = (pick(text), pick(disp), pick(mono))
    return _FAM


def F(size_px, weight="normal", mono=False):
    pt = max(7, round(size_px / 1.333))
    bold = weight == "bold"
    if sys.platform == "win32":
        # Windows 保持原有的 Semibold 字族，视觉不动
        if mono:
            return ("Cascadia Mono", pt, "bold" if bold else "normal")
        if size_px >= 20:
            fam = "Segoe UI Variable Display Semibold" if bold else "Segoe UI Variable Display"
        else:
            fam = "Segoe UI Variable Text Semibold" if bold else "Segoe UI Variable Text"
        return (fam, pt, "normal")
    text, disp, mono_fam = _families()
    if mono:
        return (mono_fam, pt, "bold" if bold else "normal")
    return ((disp if size_px >= 20 else text), pt, "bold" if bold else "normal")


def mix(c1, c2, f):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02X%02X%02X" % tuple(int(round(a[i] + (b[i] - a[i]) * f)) for i in range(3))


# ---------------------------------------------------------------- 上游
class Upstream:
    def __init__(self, base, api_key):
        self.base = base.rstrip("/")
        self.key = api_key
        # 绕过系统代理：局域网地址不能走 HTTP_PROXY
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _req(self, path, data=None, method=None, accept=None):
        # 调用方有的写 "v1/load"、有的写 "/v1/status"，统一补前导斜杠，
        # 否则 base.rstrip("/") + "v1/load" 会拼成 http://hostv1/load（无效 URL）。
        if not path.startswith("/"):
            path = "/" + path
        req = urllib.request.Request(self.base + path, data=data,
                                     method=method or ("POST" if data else "GET"))
        req.add_header("Authorization", "Bearer " + self.key)
        if data:
            req.add_header("Content-Type", "application/json")
        if accept:
            req.add_header("Accept", accept)
        return req

    def get(self, path, timeout=30.0):
        with self.opener.open(self._req(path), timeout=timeout) as r:
            return r.read()

    def get_json(self, path, timeout=30.0):
        return json.loads(self.get(path, timeout).decode("utf-8", "replace"))

    def post(self, path, body=None, timeout=120.0):
        data = json.dumps(body or {}).encode("utf-8")
        with self.opener.open(self._req(path, data=data, method="POST"), timeout=timeout) as r:
            return r.read()

    def post_json(self, path, body=None, timeout=120.0):
        return json.loads(self.post(path, body, timeout).decode("utf-8", "replace"))

    def stream(self, path, timeout=120.0):
        return self.opener.open(self._req(path, accept="text/event-stream"), timeout=timeout)


# ---------------------------------------------------------------- 数值格式化
def req_list(M):
    """状态流里的 requests 字段：正常是请求记录列表；某些引擎版本会给计数数字。

    统一收敛成列表，避免 draw_ov / draw_req_metrics 对整数取下标崩溃。
    """
    v = (M or {}).get("requests")
    return v if isinstance(v, list) else []


def num(v, d=0):
    return "–" if not isinstance(v, (int, float)) else f"{v:.{d}f}"


def kt(n):
    if n is None:
        return "–"
    if n >= 1048576:
        return f"{n/1048576:.1f}M"
    if n >= 1024:
        return f"{round(n/1024)}k"
    return str(n)


def gib(b):
    return "–" if b is None else f"{b/1073741824:.1f} GiB"


def mib(m):
    if m is None:
        return "–"
    return f"{m/1024:.1f} GiB" if m >= 1024 else f"{m} MiB"


def hms(t):
    d = time.localtime(t)
    return f"{d.tm_hour:02d}:{d.tm_min:02d}:{d.tm_sec:02d}"


def dur(seconds):
    """时长 → 「3 天 4 小时」「12 分 5 秒」这样的可读写法。"""
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return "–"
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d} 天 {h} 小时"
    if h:
        return f"{h} 小时 {m} 分"
    if m:
        return f"{m} 分 {s} 秒"
    return f"{s} 秒"


def state_reading(live):
    return live.get("state") == "reading"


# ---------------------------------------------------------------- 缩放画布
class SC:
    """Canvas 包装：所有坐标按 96 dpi 的逻辑像素书写，内部乘以 S。

    字体用 point，tk 会随 DPI 自动放大；只有几何量需要手动缩放。
    """

    def __init__(self, cv):
        self.cv = cv

    @staticmethod
    def _kw(kw):
        if kw.get("width") is not None:
            kw["width"] = max(1, round(kw["width"] * S))
        return kw

    def create_rectangle(self, x1, y1, x2, y2, **kw):
        return self.cv.create_rectangle(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_oval(self, x1, y1, x2, y2, **kw):
        return self.cv.create_oval(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_arc(self, x1, y1, x2, y2, **kw):
        return self.cv.create_arc(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_line(self, *coords, **kw):
        pts = []
        for v in coordinates_flatten(coords):
            pts.append(v * S)
        return self.cv.create_line(*pts, **self._kw(kw))

    def create_polygon(self, *coordinates, **kw):
        pts = [v * S for v in coordinates_flatten(coordinates)]
        return self.cv.create_polygon(*pts, **kw)

    def create_text(self, x, y, **kw):
        return self.cv.create_text(x * S, y * S, **kw)

    def create_image(self, x, y, **kw):
        return self.cv.create_image(x * S, y * S, **kw)

    def delete(self, *a):
        return self.cv.delete(*a)

    def configure(self, **kw):
        if "scrollregion" in kw and kw["scrollregion"]:
            kw["scrollregion"] = tuple(v * S for v in kw["scrollregion"])
        return self.cv.configure(**kw)

    def __getattr__(self, name):
        return getattr(self.cv, name)


def coordinates_flatten(args):
    out = []
    for a in args:
        if isinstance(a, (list, tuple)):
            out.extend(coordinates_flatten(a))
        else:
            out.append(a)
    return out


# ---------------------------------------------------------------- 抗锯齿渲染（可选 Pillow）
# Tk 的 Canvas 没有任何抗锯齿：圆角、圆弧、圆点都是硬边锯齿。
# 这里用 Pillow 以 4 倍超采样作画再 LANCZOS 缩小，生成带 alpha 的贴图缓存后贴到 Canvas 上。
# 没装 Pillow 时自动回退到下面的 Tk 原生画法，功能不受影响，只是边缘有锯齿。
try:
    from PIL import Image, ImageDraw, ImageTk
    HAVE_PIL = True
except Exception:                                    # pragma: no cover - 取决于运行环境
    HAVE_PIL = False

AA_SS = 4                                            # 超采样倍数
_AA_CACHE = {}
_AA_ORDER = []
_AA_MAX = 360                                        # 贴图缓存上限（张）


def _rgba(c, a=255):
    c = c.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)


def _aa_photo(key, wpx, hpx, painter):
    """按 key 缓存贴图。painter(draw, ss) 在超采样画布上作画。"""
    ph = _AA_CACHE.get(key)
    if ph is not None:
        return ph
    im = Image.new("RGBA", (max(1, wpx * AA_SS), max(1, hpx * AA_SS)), (0, 0, 0, 0))
    painter(ImageDraw.Draw(im), AA_SS)
    ph = ImageTk.PhotoImage(im.resize((max(1, wpx), max(1, hpx)), Image.LANCZOS))
    _AA_CACHE[key] = ph
    _AA_ORDER.append(key)
    if len(_AA_ORDER) > _AA_MAX:
        _AA_CACHE.pop(_AA_ORDER.pop(0), None)
    return ph


def _aa_corner_tiles(rpx, fill):
    """生成四块 r×r 圆角角块（左上/右上/左下/右下），来自同一张 2r×2r 圆角图。

    大卡片若整块 4 倍超采样，1500×500 要 ~190ms；四个小角块只要 ~1ms。
    """
    key = ("corner", round(rpx, 1), fill)
    tiles = _AA_CACHE.get(key)
    if tiles is not None:
        return tiles
    D = max(2, round(2 * rpx))
    im = Image.new("RGBA", (D * AA_SS, D * AA_SS), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle(
        [0, 0, D * AA_SS - 1, D * AA_SS - 1], radius=rpx * AA_SS, fill=_rgba(fill))
    small = im.resize((D, D), Image.LANCZOS)
    h = max(1, round(rpx))
    tiles = (
        ImageTk.PhotoImage(small.crop((0, 0, h, h))),
        ImageTk.PhotoImage(small.crop((D - h, 0, D, h))),
        ImageTk.PhotoImage(small.crop((0, D - h, h, D))),
        ImageTk.PhotoImage(small.crop((D - h, D - h, D, D))),
    )
    _AA_CACHE[key] = tiles
    _AA_ORDER.append(key)
    if len(_AA_ORDER) > _AA_MAX:
        _AA_CACHE.pop(_AA_ORDER.pop(0), None)
    return tiles


def aa_rrect(cv, x, y, w, h, r, fill=None, outline=None, ow=1):
    """抗锯齿圆角矩形（可只描边）。坐标与尺寸为逻辑像素。

    大面积纯填充走九宫格（四角贴片 + 中部原生矩形），避免整块超采样拖慢首帧；
    小尺寸或带描边的仍走整块超采样，保证边缘与描边精确。
    """
    wpx, hpx = max(1, round(w * S)), max(1, round(h * S))
    rpx = max(0.0, min(r * S, wpx / 2, hpx / 2))
    if (HAVE_PIL and fill and not outline and rpx >= 2
            and (wpx > 8 * rpx or hpx > 8 * rpx)):
        tiles = _aa_corner_tiles(rpx, fill)
        rr = rpx / S
        # 中间两条带（直边不需要抗锯齿，原生矩形零成本）
        cv.create_rectangle(x + rr, y, x + w - rr, y + h, fill=fill, outline="")
        cv.create_rectangle(x, y + rr, x + w, y + h - rr, fill=fill, outline="")
        cv.create_image(x, y, image=tiles[0], anchor="nw")
        cv.create_image(x + w - rr, y, image=tiles[1], anchor="nw")
        cv.create_image(x, y + h - rr, image=tiles[2], anchor="nw")
        cv.create_image(x + w - rr, y + h - rr, image=tiles[3], anchor="nw")
        return
    key = ("rr", wpx, hpx, round(rpx, 1), fill, outline, ow)

    def paint(d, ss):
        d.rounded_rectangle([0, 0, wpx * ss - 1, hpx * ss - 1], radius=rpx * ss,
                            fill=_rgba(fill) if fill else None,
                            outline=_rgba(outline) if outline else None,
                            width=max(1, round(ow * S * ss)) if outline else 0)

    cv.create_image(x, y, image=_aa_photo(key, wpx, hpx, paint), anchor="nw")


def aa_dot(cv, cx, cy, r, fill):
    """抗锯齿实心圆。"""
    spx = max(2, round(2 * r * S))
    key = ("dot", spx, fill)

    def paint(d, ss):
        d.ellipse([0, 0, spx * ss - 1, spx * ss - 1], fill=_rgba(fill))

    cv.create_image(cx - r, cy - r, image=_aa_photo(key, spx, spx, paint), anchor="nw")


def aa_ring(cv, cx, cy, r, pct, color, width=10, track=C.FILL):
    """抗锯齿环形表，圆头端点。"""
    size = 2 * r + width
    spx = max(4, round(size * S))
    wd = max(1.0, width * S)
    key = ("ring", spx, round(wd, 1), round(min(max(pct, 0), 1), 4), color, track)

    def paint(d, ss):
        W = spx * ss
        w2 = wd * ss
        box = [w2 / 2, w2 / 2, W - w2 / 2, W - w2 / 2]
        d.ellipse(box, outline=_rgba(track), width=round(w2))
        p = min(max(pct, 0), 1)
        if p <= 0:
            return
        # PIL 的 arc 总是从 start 顺时针画到 end，所以把起点放在逆时针 p 圈处
        start = -90 - 360 * p
        d.arc(box, start=start, end=-90, fill=_rgba(color), width=round(w2))
        R = (W - w2) / 2
        c0 = W / 2
        for ang in (start, -90):
            px = c0 + R * math.cos(math.radians(ang))
            py = c0 + R * math.sin(math.radians(ang))
            d.ellipse([px - w2 / 2, py - w2 / 2, px + w2 / 2, py + w2 / 2], fill=_rgba(color))

    cv.create_image(cx - size / 2, cy - size / 2,
                    image=_aa_photo(key, spx, spx, paint), anchor="nw")


# ---------------------------------------------------------------- Canvas 绘图基元（逻辑像素）
def round_rect(cv, x1, y1, x2, y2, r, fill, outline=""):
    if HAVE_PIL and (x2 - x1) >= 2 and (y2 - y1) >= 2:
        aa_rrect(cv, x1, y1, x2 - x1, y2 - y1, r, fill, outline or None)
        return
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    if r <= 0:
        cv.create_rectangle(x1, y1, x2, y2, fill=fill, outline=outline)
        return
    cv.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline=outline)
    cv.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline=outline)
    for cx, cy, st in ((x1 + r, y1 + r, 90), (x2 - r, y1 + r, 0),
                       (x2 - r, y2 - r, 270), (x1 + r, y2 - r, 180)):
        cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=st, extent=90,
                      fill=fill, outline=outline, style="pieslice")


def pill(cv, x, y, w, h, fill):
    """胶囊条：两端全圆角。"""
    round_rect(cv, x, y, x + w, y + h, h / 2, fill)


def round_outline(cv, x1, y1, x2, y2, r, color, width=1):
    """圆角描边，只画轮廓。"""
    if HAVE_PIL and (x2 - x1) >= 2 and (y2 - y1) >= 2:
        aa_rrect(cv, x1, y1, x2 - x1, y2 - y1, r, None, color, width)
        return
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    if r <= 0:
        cv.create_rectangle(x1, y1, x2, y2, outline=color, width=width)
        return
    cv.create_line(x1 + r, y1, x2 - r, y1, fill=color, width=width)
    cv.create_line(x1 + r, y2, x2 - r, y2, fill=color, width=width)
    cv.create_line(x1, y1 + r, x1, y2 - r, fill=color, width=width)
    cv.create_line(x2, y1 + r, x2, y2 - r, fill=color, width=width)
    for cx, cy, st in ((x1 + r, y1 + r, 90), (x2 - r, y1 + r, 0),
                       (x2 - r, y2 - r, 270), (x1 + r, y2 - r, 180)):
        cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=st, extent=90,
                      style="arc", outline=color, width=width)


def seg_bar(cv, x, y, w, h, segs, track=C.FILL2):
    """多段横向条：整体是胶囊，只有最外两端收圆角。segs = [(占比, 颜色), ...]"""
    pill(cv, x, y, w, h, track)
    vis = [(min(f, 1.0), c) for f, c in segs if f > 0]
    if not vis:
        return
    cx = x
    for i, (frac, col) in enumerate(vis):
        ww = min(w * frac, x + w - cx)
        if ww <= 0:
            continue
        x2 = cx + ww
        last = (i == len(vis) - 1) or (x2 >= x + w - 0.5)
        if i == 0 and last:
            round_rect(cv, cx, y, x2, y + h, h / 2, col)
        else:
            cv.create_rectangle(cx, y, x2, y + h, fill=col, outline="")
            if i == 0:
                cv.create_arc(cx, y, cx + h, y + h, start=90, extent=180,
                              fill=col, outline="", style="pieslice")
            if last:
                cv.create_arc(x2 - h, y, x2, y + h, start=270, extent=180,
                              fill=col, outline="", style="pieslice")
        cx = x2


def card(cv, x, y, w, h, title=None, sub=None, right=None):
    """卡片：两层极浅投影 + 圆角白底 + 标题区发丝线。返回内容区起始 y。"""
    round_rect(cv, x, y + 2, x + w, y + h + 2, G.R_CARD, C.SH1)
    round_rect(cv, x, y + 1, x + w, y + h + 1, G.R_CARD, C.SH2)
    round_rect(cv, x, y, x + w, y + h, G.R_CARD, C.CARD)
    ty = y + G.PAD + 4
    if title:
        cv.create_text(x + G.PAD, ty, text=title, anchor="w", font=F(17, "bold"), fill=C.TEXT)
        if right:
            cv.create_text(x + w - G.PAD, ty, text=right, anchor="e", font=F(13), fill=C.TEXT2)
        ty += 22
    if sub:
        cv.create_text(x + G.PAD, ty, text=sub, anchor="w", font=F(13), fill=C.TEXT2)
        ty += 18
    if title or sub:
        cv.create_line(x + G.PAD, ty + 4, x + w - G.PAD, ty + 4, fill=C.SEP, width=1)
        ty += 4
    return ty + G.S3


def ring(cv, cx, cy, r, pct, color, width=10):
    """环形表：圆头端点。"""
    if HAVE_PIL:
        aa_ring(cv, cx, cy, r, pct, color, width)
        return
    cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=C.FILL, width=width)
    pct = min(max(pct, 0), 1)
    if pct <= 0:
        return
    ext = -360 * pct
    cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=90, extent=ext,
                  style="arc", outline=color, width=width)
    if pct < 1:
        for ang in (math.radians(90), math.radians(90 + ext)):
            px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
            cv.create_oval(px - width / 2, py - width / 2, px + width / 2, py + width / 2,
                           fill=color, outline="")


def sparkline(cv, x, y, w, h, data, color, ymax=None):
    if not data or len(data) < 2:
        cv.create_text(x + w / 2, y + h / 2, text=tr("ov.wait"), font=F(13), fill=C.TEXT3)
        return
    mx = ymax or max(max(data), 1e-9)
    pts = []
    n = len(data)
    for i, v in enumerate(data):
        px = x + w * i / (n - 1)
        py = y + h - h * min(max(v / mx, 0), 1)
        pts += [px, py]
    area = [x, y + h] + pts + [x + w, y + h]
    cv.create_polygon(area, fill=mix(C.CARD, color, 0.13), outline="")
    cv.create_line(pts, fill=color, width=2, smooth=True)
    cv.create_line(x, y + h, x + w, y + h, fill=C.SEP, width=1)
    # 末端圆点，标出当前值位置
    ex, ey = pts[-2], pts[-1]
    if HAVE_PIL:
        aa_dot(cv, ex, ey, 4, C.CARD)
        aa_dot(cv, ex, ey, 2.5, color)
    else:
        cv.create_oval(ex - 4, ey - 4, ex + 4, ey + 4, fill=C.CARD, outline="")
        cv.create_oval(ex - 2.5, ey - 2.5, ex + 2.5, ey + 2.5, fill=color, outline="")


def bars(cv, x, y, w, h, data, color):
    if not data:
        return
    mx = max(max(data), 1e-9)
    n = len(data)
    bw = max(1.0, w / n)
    for i, v in enumerate(data):
        bh = h * min(max(v / mx, 0), 1)
        if bh < 1:
            continue
        if bw >= 6:
            round_rect(cv, x + i * bw, y + h - bh, x + (i + 1) * bw - 2, y + h, min(bw / 2 - 1, 3), color)
        else:
            cv.create_rectangle(x + i * bw, y + h - bh, x + (i + 1) * bw - 1, y + h,
                                fill=color, outline="")


def hbar(cv, x, y, w, h, segs):
    seg_bar(cv, x, y, w, h, segs)


def meter(cv, x, y, w, pct, color=C.BLUE, h=6):
    pill(cv, x, y, w, h, C.FILL2)
    ww = w * min(max(pct, 0), 1)
    if ww > 0:
        pill(cv, x, y, max(ww, h), h, color)


def kv(cv, x, y, k, v, kw_=96, size=13):
    """左标签右值的一行，标签用次要色。"""
    cv.create_text(x, y, text=k, anchor="w", font=F(size), fill=C.TEXT2)
    cv.create_text(x + kw_, y, text=str(v), anchor="w", font=F(size), fill=C.TEXT)


def tw(text, size=13, weight="normal", mono=False):
    """文本宽度（逻辑像素）。"""
    return _text_w(str(text), F(size, weight, mono)) / S


def big(cv, x, y, val, unit=None, color=C.TEXT, size=34):
    """大号数值 + 次要色单位，返回右边界 x。"""
    cv.create_text(x, y, text=val, anchor="w", font=F(size, "bold"), fill=color)
    rx = x + tw(val, size, "bold")
    if unit:
        cv.create_text(rx + 6, y + size * 0.28, text=unit, anchor="w", font=F(13), fill=C.TEXT2)
        rx += 6 + tw(unit, 13)
    return rx


def fit_text(text, maxw, size=12):
    """按像素宽度截断，避免长文本压到相邻元素。"""
    s = str(text)
    if tw(s, size) <= maxw:
        return s
    while s and tw(s + "…", size) > maxw:
        s = s[:-1]
    return s + "…"


def group_head(cv, x, y, label):
    """卡片内分组小标题：细色条 + 弱化小字。返回下一行 y。"""
    round_rect(cv, x, y + 3, x + 3, y + 15, 1.5, C.BLUE)
    cv.create_text(x + 11, y + 9, text=label, anchor="w", font=F(12, "bold"), fill=C.TEXT2)
    return y + 26


def metric_cell(cv, x, y, label, val, unit=None, sub=None, color=C.TEXT, size=28):
    """概览一级指标：小标签 / 大数值 / 弱化副行。"""
    cv.create_text(x, y, text=label, anchor="w", font=F(12), fill=C.TEXT2)
    big(cv, x, y + 26, str(val), unit, color=color, size=size)
    if sub:
        cv.create_text(x, y + 56, text=sub, anchor="w", font=F(11), fill=C.TEXT3)


def chip(cv, x, y, text, color, size=12, padx=9, h=20, anchor="w"):
    """状态胶囊：同色浅底 + 加深同色文字。anchor="e" 时 x 为右边界。返回左边界 x。"""
    w = tw(text, size, "bold") + padx * 2
    if anchor == "e":
        x -= w
    pill(cv, x, y, w, h, mix("#FFFFFF", color, 0.16))
    cv.create_text(x + w / 2, y + h / 2, text=text, font=F(size, "bold"),
                   fill=mix(color, C.TEXT, 0.32))
    return x


def legend(cv, x, y, items, size=12, gap=22, dot=8):
    """圆点图例：items = [(文字, 颜色), ...]，返回右边界 x。"""
    for text, col in items:
        if HAVE_PIL:
            aa_dot(cv, x + dot / 2, y, dot / 2, col)
        else:
            cv.create_oval(x, y - dot / 2, x + dot, y + dot / 2, fill=col, outline="")
        cv.create_text(x + dot + 6, y, text=text, anchor="w", font=F(size), fill=C.TEXT2)
        x += dot + 6 + tw(text, size) + gap
    return x - gap


# ---------------------------------------------------------------- 控件（Canvas 自绘，贴合 HIG）
def _bg_of(parent):
    try:
        return parent.cget("bg")
    except Exception:
        return C.BG


_FONT_CACHE = {}


def _text_w(text, font):
    key = tuple(font)
    f = _FONT_CACHE.get(key)
    if f is None:
        f = tkfont.Font(font=font)
        _FONT_CACHE[key] = f
    return f.measure(text)


class Btn(tk.Canvas):
    """胶囊按钮。primary 蓝底白字，secondary 灰底，plain 无底，danger 红字。"""

    KINDS = {
        "primary": (C.BLUE, "#FFFFFF", C.BLUE_D, C.BLUE_D),
        "secondary": (C.FILL2, C.TEXT, C.HOVER, C.HOVER),
        "plain": (C.BG, C.BLUE, C.FILL, C.FILL2),
        "danger": (C.FILL2, C.RED, C.HOVER, C.HOVER),
    }

    def __init__(self, parent, text, cmd, kind="secondary", h=30, padx=14, font=None):
        self.kind = kind
        self.cmd = cmd
        self.text = text
        self.h = h
        self.padx = padx
        self.font = font or F(13, "bold")
        self._hover = False
        self._press = False
        self._enabled = True
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         cursor="hand2", height=P(h), width=P(self._tw()))
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, press=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(press=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _tw(self):
        return _text_w(self.text, self.font) + self.padx * 2

    def _set(self, hover=None, press=None):
        if hover is not None:
            self._hover = hover
        if press is not None:
            self._press = press
        self._draw()

    def _release(self, e):
        was = self._press
        self._press = False
        self._draw()
        if was and self._enabled and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.cmd()

    def set_text(self, text):
        self.text = text
        self.configure(width=P(self._tw()))
        self._draw()

    def set_enabled(self, on):
        self._enabled = on
        self.configure(cursor="hand2" if on else "arrow")
        self._draw()

    def _draw(self):
        self.delete("all")
        base, fg, hover, press = self.KINDS.get(self.kind, self.KINDS["secondary"])
        if not self._enabled:
            fill, fg = C.FILL, C.TEXT3
        elif self._press:
            fill = press
        elif self._hover:
            fill = hover
        else:
            fill = base
        w = self.winfo_width() / S
        if w <= 1:
            w = self._tw()
        h = self.winfo_height() / S
        if h <= 1:
            h = self.h
        cv = SC(self)
        round_rect(cv, 0, 0, w, h, h / 2, fill)
        cv.create_text(w / 2, h / 2, text=self.text, font=self.font, fill=fg)


class Switch(tk.Canvas):
    """iOS 风格开关，绑定 BooleanVar。"""

    def __init__(self, parent, var, cmd=None, w=44, h=26):
        self.var = var
        self.cmd = cmd
        self.w, self.h = w, h
        self._pos = 1.0 if var.get() else 0.0
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         width=P(w), height=P(h), cursor="hand2")
        self.bind("<Button-1>", self._toggle)
        self._draw()

    def _toggle(self, _e=None):
        self.var.set(not self.var.get())
        if self.cmd:
            self.cmd()
        self._animate()

    def _animate(self, dur=0.18):
        """开关滑动：ease-out 缓动，60fps 连续插值。"""
        target = 1.0 if self.var.get() else 0.0
        start = self._pos
        t0 = time.time()
        self._anim_id = getattr(self, "_anim_id", 0) + 1
        mine = self._anim_id

        def step():
            if mine != self._anim_id:
                return
            k = min(1.0, (time.time() - t0) / dur)
            e = 1 - (1 - k) ** 3
            self._pos = start + (target - start) * e
            try:
                self._draw()
            except tk.TclError:
                return
            if k < 1:
                self.after(16, step)

        step()

    def _draw(self):
        self.delete("all")
        cv = SC(self)
        pill(cv, 0, 0, self.w, self.h, mix(C.FILL2, C.GREEN, self._pos))
        r = (self.h - 4) / 2
        cx = 2 + r + (self.w - 4 - 2 * r) * self._pos
        if HAVE_PIL:
            aa_dot(cv, cx, 2 + r, r, "#FFFFFF")
        else:
            cv.create_oval(cx - r, 2, cx + r, self.h - 2, fill="#FFFFFF", outline="")


class Seg(tk.Canvas):
    """分段控件：灰轨 + 白色选中胶囊。options = [(key, label), ...]"""

    def __init__(self, parent, options, value=None, cmd=None, h=30, padx=14, font=None):
        self.options = list(options)
        self.value = value if value is not None else options[0][0]
        self.cmd = cmd
        self.h = h
        self.font = font or F(13)
        self._hover = None
        self._anim_id = 0
        self.widths = [_text_w(lbl, self.font) + padx * 2 for _, lbl in self.options]
        total = sum(self.widths) + 4
        self._sel_i = self._index_of(self.value)
        self._sel_x = self._x_of(self._sel_i)
        self._sel_w = self.widths[self._sel_i]
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         height=P(h), width=P(total), cursor="hand2")
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: (setattr(self, "_hover", None), self._draw()))
        self.bind("<Button-1>", self._click)
        self._draw()

    def _index_of(self, key):
        for i, (k, _) in enumerate(self.options):
            if k == key:
                return i
        return 0

    def _x_of(self, i):
        return 2 + sum(self.widths[:i])

    def _hit(self, x):
        x = x / S
        acc = 2
        for i, w in enumerate(self.widths):
            if acc <= x < acc + w:
                return i
            acc += w
        return None

    def _motion(self, e):
        i = self._hit(e.x)
        if i != self._hover:
            self._hover = i
            self._draw()

    def _click(self, e):
        i = self._hit(e.x)
        if i is None:
            return
        key = self.options[i][0]
        if key != self.value:
            self.value = key
            self._animate_to(i)
            if self.cmd:
                self.cmd(key)

    def set_value(self, key):
        """程序设置：不做滑动动画。"""
        self.value = key
        self._anim_id += 1
        self._sel_i = self._index_of(key)
        self._sel_x = self._x_of(self._sel_i)
        self._sel_w = self.widths[self._sel_i]
        self._draw()

    def _animate_to(self, idx, dur=0.16):
        """选中胶囊从旧位置滑到新位置，宽度同步过渡。"""
        x0, w0 = self._sel_x, self._sel_w
        x1, w1 = self._x_of(idx), self.widths[idx]
        self._sel_i = idx
        self._anim_id += 1
        mine = self._anim_id
        t0 = time.time()

        def step():
            if mine != self._anim_id:
                return
            k = min(1.0, (time.time() - t0) / dur)
            e = 1 - (1 - k) ** 3
            self._sel_x = x0 + (x1 - x0) * e
            self._sel_w = w0 + (w1 - w0) * e
            try:
                self._draw()
            except tk.TclError:
                return
            if k < 1:
                self.after(16, step)

        step()

    def _draw(self):
        self.delete("all")
        total = sum(self.widths) + 4
        cv = SC(self)
        round_rect(cv, 0, 0, total, self.h, G.R_CTRL, C.FILL)
        if self._hover is not None and self._hover != self._sel_i:
            hx = self._x_of(self._hover)
            round_rect(cv, hx, 2, hx + self.widths[self._hover], self.h - 2,
                       (self.h - 4) / 2, C.FILL2)
        sx, sw = self._sel_x, self._sel_w
        round_rect(cv, sx - 0.5, 1.5, sx + sw + 0.5, self.h - 1.5, (self.h - 3) / 2, C.SEP)
        round_rect(cv, sx, 2, sx + sw, self.h - 2, (self.h - 4) / 2, C.CARD)
        for i, (key, label) in enumerate(self.options):
            x = self._x_of(i)
            cv.create_text(x + self.widths[i] / 2, self.h / 2, text=label, font=self.font,
                           fill=C.TEXT if key == self.value else C.TEXT2)


class RCard(tk.Frame):
    """圆角卡片容器：背景由 Canvas 自绘，内部放真实控件。

    inner 用 grid 管理，这样卡片会向父容器申报内容的自然高度；
    只用 place 的话卡片没有几何管理子控件，pack(fill="x") 时高度会塌成 1。
    """

    def __init__(self, parent, pad=G.PAD, fill=C.CARD, radius=G.R_CARD, outline=None, **kw):
        super().__init__(parent, bg=_bg_of(parent), **kw)
        self._fill = fill
        self._radius = radius
        self._outline = outline
        self._cv = tk.Canvas(self, bg=_bg_of(parent), highlightthickness=0, bd=0)
        self._cv.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=fill)
        self.inner.grid(row=0, column=0, sticky="nsew", padx=P(pad), pady=P(pad))
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.bind("<Configure>", lambda e: self._redraw())
        self._redraw()

    def _redraw(self):
        w = self.winfo_width() / S
        h = self.winfo_height() / S
        if w <= 1 or h <= 1:
            return
        cv = SC(self._cv)
        cv.delete("all")
        round_rect(cv, 0, 2, w, h + 2, self._radius, C.SH1)
        round_rect(cv, 0, 1, w, h + 1, self._radius, C.SH2)
        round_rect(cv, 0, 0, w, h, self._radius, self._fill)
        if self._outline:
            round_outline(cv, 0.5, 0.5, w - 0.5, h - 0.5, self._radius, self._outline)


class Chip(tk.Canvas):
    """状态/能力胶囊控件：同色浅底 + 加深同色文字。"""

    def __init__(self, parent, text, color, size=12, padx=9, h=20):
        w = tw(text, size, "bold") + padx * 2
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         width=P(w), height=P(h))
        chip(SC(self), 0, 0, text, color, size=size, padx=padx, h=h)


TIER_COLOR = {0: C.GREEN, 1: C.PURPLE, 2: C.ORANGE, 3: C.RED}


# ---------------------------------------------------------------- 侧栏（macOS 设置.app 风格）
def draw_nav_icon(cv, key, x, y, color, size=20):
    """在 Canvas 上画一枚线性图标，左上角 (x, y)，逻辑尺寸 size。"""
    s = size / 20.0
    def pt(*pairs):
        # pairs 是 20x20 逻辑坐标里的折线点；先按图标尺寸缩放，再平移到 (x, y)。
        # 缺了平移会让所有用 line 画的图标挤在 Canvas 左上角。
        return [(v * s + (x if i % 2 == 0 else y)) for i, v in enumerate(pairs)]
    def line(*pairs):
        cv.create_line(*pt(*pairs), fill=color, width=max(1, round(1.5 * s)),
                       capstyle="round", joinstyle="round")
    def rect(x1, y1, x2, y2, r=3):
        round_rect(cv, x + x1 * s, y + y1 * s, x + x2 * s, y + y2 * s,
                   r * s, "", color)
    kind = (NAV_ICONS.get(key) or ("rect",))[0]
    if kind == "rect":
        rect(2, 3, 18, 17, 3)
        line(2, 7, 18, 7)
    elif kind == "columns":
        rect(2, 4, 8, 16, 2); rect(12, 4, 18, 16, 2)
    elif kind == "chip":
        rect(5, 5, 15, 15, 2)
        for p in ((8, 2, 8, 5), (12, 2, 12, 5), (8, 15, 8, 18), (12, 15, 12, 18),
                  (2, 8, 5, 8), (2, 12, 5, 12), (15, 8, 18, 8), (15, 12, 18, 12)):
            line(*p)
    elif kind == "wave":
        line(2, 12, 5, 12, 7, 7, 10, 15, 13, 9, 15, 12, 18, 12)
    elif kind == "gear":
        rect(6, 6, 14, 14, 2)
        for a in range(0, 360, 45):
            import math
            r = math.radians(a)
            line(10 + 6 * math.cos(r), 10 + 6 * math.sin(r),
                 10 + 8 * math.cos(r), 10 + 8 * math.sin(r))
    elif kind == "cube":
        line(10, 2, 18, 6, 18, 14, 10, 18, 2, 14, 2, 6, 10, 2)
        line(2, 6, 10, 10, 18, 6); line(10, 10, 10, 18)
    elif kind == "stack":
        for dy in (0, 4, 8):
            line(3, 5 + dy, 10, 2 + dy, 17, 5 + dy, 10, 8 + dy, 3, 5 + dy)
    elif kind == "list":
        for dy in (0, 6, 12):
            cv.create_oval(x + 2.5 * s, y + (3 + dy) * s, x + 4.5 * s, y + (5 + dy) * s, fill=color)
            line(8, 4 + dy, 18, 4 + dy)
    elif kind == "lines":
        line(3, 5, 17, 5); line(3, 10, 17, 10); line(3, 15, 12, 15)
    elif kind == "bubble":
        round_rect(cv, x + 2 * s, y + 3 * s, x + 18 * s, y + 15 * s, 5 * s, "", color)
        line(6, 15, 4, 18, 4, 14)
    elif kind == "gauge":
        import math
        cv.create_arc(x + 2 * s, y + 3 * s, x + 18 * s, y + 19 * s,
                      start=0, extent=180, style="arc", outline=color, width=max(1, round(1.5 * s)))
        line(10, 11, 15, 7)
    elif kind == "doc":
        line(5, 2, 13, 2, 16, 5, 16, 18, 5, 18, 5, 2)
        line(13, 2, 13, 5, 16, 5); line(8, 10, 13, 10); line(8, 14, 13, 14)
    elif kind == "wrench":
        line(15, 3, 10, 8); line(7, 7, 4, 10, 6, 12, 8, 10, 13, 15, 11, 17, 6, 12)
        cv.create_oval(x + 13 * s, y + 2 * s, x + 17 * s, y + 6 * s, outline=color,
                       width=max(1, round(1.5 * s)))


class NavItem(tk.Canvas):
    """侧栏一行：图标 + 标题。选中态为填充胶囊，悬停为浅底。"""

    def __init__(self, parent, key, label, selected, cmd, w):
        self.key = key
        self.label = label
        self.cmd = cmd
        self.hover = False
        self.selected = selected
        # 不要用 self._w / self._h：Tkinter 内部把 _w 用作控件路径名（字符串）
        self._nav_w, self._nav_h = w, 34
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         width=P(w), height=P(self._nav_h), cursor="hand2")
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", lambda _e: self.cmd(self.key))
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _set_hover(self, on):
        if self.hover != on:
            self.hover = on
            self._draw()

    def set_selected(self, on):
        if self.selected != on:
            self.selected = on
            self._draw()

    def _draw(self):
        self.delete("all")
        # Canvas 的 width/height 以物理像素返回；除以 S 还原成逻辑像素，
        # 后续交给 SC 统一缩放。若直接用 P() 再画会二次放大。
        w = self.winfo_width() / S if self.winfo_width() > 1 else self._nav_w
        h = self.winfo_height() / S if self.winfo_height() > 1 else self._nav_h
        fill = C.BLUE if self.selected else (C.FILL2 if self.hover else "")
        cv = SC(self)
        if fill:
            round_rect(cv, 0, 0, w, h, 8, fill, "")
        fg = "#FFFFFF" if self.selected else C.TEXT
        draw_nav_icon(cv, self.key, 14, (h - 20) / 2, fg)
        cv.create_text(46, h / 2, text=self.label, anchor="w",
                       fill=fg, font=F(14, "bold" if self.selected else "normal"))


# ---------------------------------------------------------------- Salty（与引擎控制台一致）
SALTY_PROMPT = "\n\n".join([
    "You are Salty, the assistant built into Basalt's web console. Basalt is an LLM inference server.",
    "Use your tools. Call live_state before answering anything about this server, its model or its speed. "
    "Call search_docs and read_doc before explaining a feature or suggesting configuration, and do not "
    "answer those from memory.",
    "Suggest config changes as a JSON snippet of the model entry, using only keys you saw in the docs or "
    "in the live config.",
    "If the tools do not show it, say you do not know.",
    "You get at most 6 rounds of tool calls per question. Plan them: call several tools in one round when "
    "you can. When the budget runs out you will be told, and then you answer from what you have.",
    "Keep answers short."])
SALTY_TOOLS = [
    {"type": "function", "function": {"name": "live_state",
     "description": "The live state of this server: version, loaded model and quant, GPUs and VRAM, context, "
                    "slots, recent and best decode and prefill speed, the last prompt and its cache hit, "
                    "expert tier shares, the model's config entry and the last Benchmark.",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "search_docs",
     "description": "Search Basalt's documentation. Returns the top sections as path#heading with a short snippet.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "Words to search for"}},
                    "required": ["query"]}}},
    {"type": "function", "function": {"name": "read_doc",
     "description": "Read one documentation page, or only the section under a heading.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Page path relative to docs/, for example configuration/gpus.md"},
         "section": {"type": "string", "description": "Heading text of one section"}},
         "required": ["path"]}}},
]
SALTY_MAX_ROUNDS = 6
SALTY_LAST_ROUND = ("Tool budget used up. Answer the question now from the tool results above, without calling "
                    "any tools. If something is still unknown, say so.")


def salty_live_state(M, cfg, bench):
    """把状态对象压成一段 Salty 能读的文本（对应控制台的 chatLiveState）。"""
    if not M:
        return "No state available."
    eng = M.get("engine") or {}
    live = M.get("live") or {}
    best = M.get("best") or {}
    hw = M.get("hardware") or {}
    st = M.get("hardware_static") or {}
    reqs = req_list(M)
    r0 = reqs[0] if reqs else {}
    L = []
    L.append(f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    if eng.get("version"):
        L.append(f"Basalt {eng['version']}" + (f" ({eng['commit']})" if eng.get("commit") else ""))
    if eng.get("model"):
        L.append(f"Loaded model: {eng['model']} · quant {eng.get('quant')} · context {eng.get('context')} "
                 f"of {eng.get('max_context')} · slots {eng.get('batch_slots')}")
    if eng.get("spill"):
        sp = eng["spill"]
        L.append(f"Experts on SSD: {sp.get('experts')}/{sp.get('total')} ({gib(sp.get('bytes'))})")
    elif eng.get("expert_total"):
        L.append(f"Experts: {eng.get('expert_slots')}/{eng.get('expert_total')} held in VRAM")
    gpus = hw.get("gpus") or []
    names = [g.get("name") for g in (st.get("gpus") or [])]
    for i, g in enumerate(gpus):
        nm = names[i] if i < len(names) and names[i] else f"GPU {g.get('index')}"
        L.append(f"{nm}: {gib(g.get('mem_used'))} / {gib(g.get('mem_total'))} VRAM · util {g.get('util')}% "
                 f"· {g.get('temp')}°C · {num(g.get('power'), 0)} W")
    if hw.get("ram_total"):
        L.append(f"RAM: {gib(hw.get('ram_used'))} / {gib(hw.get('ram_total'))}")
    if r0.get("decode_tok_s"):
        L.append(f"Last request: {r0.get('path')} · decode {num(r0.get('decode_tok_s'), 1)} tok/s "
                 f"· {kt(r0.get('output_tokens'))} out · TTFT {num(r0.get('ttft_s'), 2)} s")
    if r0.get("prompt_tokens"):
        reused = r0.get("reused") or 0
        L.append(f"Last prompt: {kt(r0['prompt_tokens'])} tok · cache hit "
                 f"{round(reused / r0['prompt_tokens'] * 100)}%")
    if isinstance(r0.get("hit_rate"), (int, float)):
        L.append(f"Expert lookups: vram {round(r0['hit_rate']*100)}% · pcie "
                 f"{round((r0.get('pcie_share') or 0)*100)}%")
    if (best.get("decode") or {}).get("tok_s"):
        L.append(f"Best decode: {num(best['decode']['tok_s'], 1)} tok/s")
    if (best.get("prefill") or {}).get("tok_s"):
        L.append(f"Best prefill: {num(best['prefill']['tok_s'], 1)} tok/s")
    if cfg and cfg.get("entry"):
        L.append("Model config entry: " + json.dumps(cfg["entry"], ensure_ascii=False))
    if bench and bench.get("rows"):
        parts = [f"{k} {num(v.get('tps'), 1)} tok/s" for k, v in bench["rows"].items() if v]
        if parts:
            L.append("Last Bench (thinking off): " + ", ".join(parts))
    if live.get("state"):
        L.append(f"Engine state: {live['state']} · queued {live.get('queued', 0)}")
    return "\n".join(L)


# ---------------------------------------------------------------- 基准（照搬控制台 bench.js 的四个固定用例）
BENCH_ORDER = ["conv", "struct", "prose", "prefill"]
BENCH_PROMPTS = {
    "conv": "Explain how a B-tree differs from an LSM tree, with a worked example of each. About 600 words.",
    "struct": 'Output a JSON array of 200 objects, no prose, no fence. Keys in order: "id" (1..200), '
              '"name" ("item_"+id), "category" (cycle alpha,beta,gamma,delta), "value" (id*7), '
              '"active" (true if id even), "tags" (["t1","t2"]). Start with [ end with ].',
    "prose": "Write an essay on the Odyssey.",
}
BENCH_PARAMS = {"conv": (1200, 0.6), "struct": (8192, 0), "prose": (1200, 0.6)}
BENCH_FILLER_CHARS = 32700   # 约 16.7k token，与 bench.sh 读取的 /etc/services 同量级
_M32 = 0xFFFFFFFF


def bench_filler(chars=BENCH_FILLER_CHARS):
    """带种子的替身文本：同一台机器每次生成完全一致，结果可复现。"""
    state = [20260910]

    def rnd():
        a = (state[0] + 0x6D2B79F5) & _M32
        state[0] = a
        t = ((a ^ (a >> 15)) * ((1 | a) & _M32)) & _M32
        t = (((t + (((t ^ (t >> 7)) * ((61 | t) & _M32)) & _M32)) & _M32) ^ t) & _M32
        return ((t ^ (t >> 14)) & _M32) / 4294967296.0

    syl = ["ba", "ko", "ne", "tri", "su", "mx", "dh", "ra", "qu", "li", "vo", "ze", "pro", "net", "sync",
           "dat", "mon", "gw", "ssl", "rpc", "ftp", "smt", "ldap", "ntp", "x11"]
    words = ["service", "gateway", "remote", "control", "protocol", "server", "agent", "daemon", "transfer",
             "session", "monitor", "relay", "name", "mail", "port", "bridge", "access", "message",
             "registry", "channel"]

    def pick(lst):
        return lst[int(rnd() * len(lst))]

    out = []
    total = 0
    while total < chars:
        name = "".join(pick(syl) for _ in range(3 + int(rnd() * 3)))
        port = 1 + int(rnd() * 65535)
        proto = "tcp" if rnd() < 0.5 else "udp"
        comment = pick(words) + ((" " + pick(words)) if rnd() < 0.5 else "")
        line = f"{name}\t\t{port}/{proto}\t\t# {comment}\n"
        out.append(line)
        total += len(line)
    return "".join(out)[:chars]


def bench_body(fid, model, nonce):
    if fid == "prefill":
        return {"model": model,
                "messages": [{"role": "user",
                              "content": f"Document {nonce}:\n" + bench_filler() +
                                         "\n\nIn one sentence, what is this document?"}],
                "max_tokens": 32, "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False}}
    mx, temp = BENCH_PARAMS[fid]
    return {"model": model, "messages": [{"role": "user", "content": BENCH_PROMPTS[fid]}],
            "max_tokens": mx, "temperature": temp,
            "chat_template_kwargs": {"enable_thinking": False}}


def _ok(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v > 0


def bench_spec(n, draft_n, accepted):
    if not (draft_n > 0) or not (n > accepted):
        return None
    return {"acc": 100.0 * accepted / draft_n, "len": n / (n - accepted)}


def bench_timings(resp, wall_ms):
    t = (resp or {}).get("timings") or {}
    u = (resp or {}).get("usage") or {}
    s = wall_ms / 1000.0
    est = False

    def take(v, fb):
        nonlocal est
        if _ok(v):
            return v
        est = True
        return fb

    n = t.get("predicted_n") if _ok(t.get("predicted_n")) else (u.get("completion_tokens") if _ok(u.get("completion_tokens")) else 0)
    prompt_n = t.get("prompt_n") if _ok(t.get("prompt_n")) else (u.get("prompt_tokens") if _ok(u.get("prompt_tokens")) else 0)
    if not n and not prompt_n:
        return None
    tps = take(t.get("predicted_per_second"), (n / s) if n and s > 0 else 0)
    prompt_tps = take(t.get("prompt_per_second"), (prompt_n / s) if prompt_n and s > 0 else 0)
    dn = t.get("draft_n") if _ok(t.get("draft_n")) else 0
    da = t.get("draft_n_accepted") if isinstance(t.get("draft_n_accepted"), (int, float)) else 0
    return {"n": n, "tps": tps, "promptN": prompt_n, "promptTps": prompt_tps,
            "draftN": dn, "accepted": da, "spec": bench_spec(n, dn, da),
            "est": est or not resp.get("timings")}


def bench_row(fid, T):
    if fid == "prefill":
        return {"tps": T["promptTps"], "n": T["promptN"], "est": T["est"]}
    sp = T["spec"]
    return {"tps": T["tps"], "n": T["n"], "acc": sp["acc"] if sp else None,
            "len": sp["len"] if sp else None, "est": T["est"]}


TAB_KEYS = ("ov", "slots", "hw", "models", "lib", "svc", "req", "logs", "chat", "bench", "docs", "tools")
# 「引擎」页只在能管到引擎进程与配置时出现（引擎在本机，或配置了 engine_cmd / engine_config）
TAB_ENGINE = "eng"
TAB_KEYS_ALL = TAB_KEYS[:5] + (TAB_ENGINE,) + TAB_KEYS[5:]

# macOS 设置.app 式侧栏分组。顺序即显示顺序；eng 仅本机模式出现。
NAV_GROUPS = (
    ("nav.monitor", ("ov", "slots", "hw", "svc")),
    ("nav.engine",  ("eng", "models", "lib")),
    ("nav.tools",   ("req", "logs", "chat", "bench", "docs", "tools")),
)

# 侧栏图标：每个键一组 SVG 风格的路径点（在 20x20 的逻辑坐标里），用 Canvas 画线。
# 全部为线性图标，1.5px 描边，和 SF Symbols 的视觉重量一致。
NAV_ICONS = {
    "ov":     ("rect",),
    "slots":  ("columns",),
    "hw":     ("chip",),
    "svc":    ("wave",),
    "eng":    ("gear",),
    "models": ("cube",),
    "lib":    ("stack",),
    "req":    ("list",),
    "logs":   ("lines",),
    "chat":   ("bubble",),
    "bench":  ("gauge",),
    "docs":   ("doc",),
    "tools":  ("wrench",),
}


def _is_loopback(url):
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.startswith("127.")


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self, root, up: Upstream, tab=None, settings=None, sources=None):
        self.root = root
        self.up = up
        self.M = None
        self.logs = []
        self.log_filter = "all"
        self.q = queue.Queue()
        self.lq = queue.Queue()
        self.mq = queue.Queue()
        self.dq = queue.Queue()
        self.sq = queue.Queue()          # /v1/status 与 /health
        self.lbq = queue.Queue()         # 模型库抓取结果
        self.S_status = None
        self.S_health = None
        self.P_data = None
        self.stop = threading.Event()
        self.tab = tab if tab in TAB_KEYS_ALL else "ov"
        self.last_draw = 0
        self.connected = False
        self.ui = None

        # 请求页
        self.req_view = "rec"
        self.mon = []
        self.mon_cap = 0
        self.mon_sel = None
        self.mon_detail = None
        self.mon_detail_at = 0
        self.mon_fetching = False
        self.mon_sig = None
        self.mon_filter = "all"
        self.mon_view = "read"

        # 对话
        self.chat_log = []
        self.chat_abort = threading.Event()
        self.chat_busy = False
        self.chat_resp = None
        self.chat_attach = []          # 附件：{name, kind, text/data}

        # 基准
        self.bench = None
        # 配置：来源已在 main() 里解析好；直接构造 App 时（如脚本调用）就地解析
        if settings is None:
            settings, sources = resolve_settings({})
        self.settings = settings
        self.sources = sources or {}
        self.cfg_path = _CFG_PATH
        self.slots = clamp_slots(settings.get("slots"))
        self.custom_models = [str(m) for m in (settings.get("models") or []) if str(m).strip()]
        self.switching = None          # 正在切换的模型 ID
        self.bench_last = _CFG.get("bench") or settings.get("bench")

        # 引擎进程（可选）：配置了 engine_cmd 才会出现启停按钮
        self.engine_cmd = str(settings.get("engine_cmd") or "").strip()
        self.engine_cwd = str(settings.get("engine_cwd") or "").strip()
        self.engine_stop_cmd = str(settings.get("engine_stop_cmd") or "").strip()
        self.engine_config = str(settings.get("engine_config") or "").strip()
        self.models_dir = str(settings.get("models_dir") or "").strip()
        # 守护脚本（自动拉起引擎的那个）：不停掉它，引擎会被旧参数拉回去
        self.watchdog_stop_cmd = str(settings.get("watchdog_stop_cmd") or "").strip()
        self.watchdog_start_cmd = str(settings.get("watchdog_start_cmd") or "").strip()
        self.engine_proc = None
        self.engine_tree = False     # Windows 下经 shell 启动（.bat/.cmd）时为 True
        self.engine_state = "idle"     # idle / starting / running / stopping / failed
        self.eng_cfg = None           # 读到的 basalt_config.json
        self.eng_cfg_path = None
        self.eng_cfg_err = ""
        self.eng_files = []           # 扫描到的 .basalt 文件
        self.eng_port_info = None     # 按端口探测到的引擎进程
        # 能不能管到引擎：引擎在本机，或明确配置了启动命令 / 配置文件
        self.local = (_is_loopback(settings.get("upstream") or "")
                      or bool(self.engine_cmd or self.engine_config))
        self.tab_keys = TAB_KEYS_ALL if self.local else TAB_KEYS

        # 模型库
        self.lib_rows = []
        self.lib_at = 0
        self.lib_fetching = False

        # 文档
        self.docs_results = []
        self.docs_text = ""

        # 工具
        self.tool_out = ""

        root.title(tr("app.title"))
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        w = int(min(1120 * S, max(900 * S, sw - 120 * S)))
        h = int(min(780 * S, max(600 * S, sh - 160 * S)))
        root.geometry(f"{w}x{h}+{max(20, (sw - w) // 2)}+{max(20, (sh - h) // 3)}")
        root.minsize(P(880), P(600))
        root.configure(bg=C.BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build()

        threading.Thread(target=self._state_reader, daemon=True).start()
        threading.Thread(target=self._log_reader, daemon=True).start()
        threading.Thread(target=self._mon_loop, daemon=True).start()
        threading.Thread(target=self._svc_loop, daemon=True).start()
        self.root.after(120, self._pump)
        self.root.after(1000, self._watchdog)

    # ---------- 构建 / 重建（切换语言时整体重建） ----------
    def build(self):
        if self.ui is not None:
            self.ui.destroy()
        self.ui = tk.Frame(self.root, bg=C.BG)
        self.ui.pack(fill="both", expand=True)
        self._style()
        self._topbar()
        self._shell()
        self._pages()
        self.show(self.tab if self.tab in self.tab_keys else "ov")
        # 重建后把缓存的文本放回去
        self._restore_texts()

    def _shell(self):
        """macOS 设置.app 式双栏：左侧固定分组导航，右侧内容区。"""
        self.shell = tk.Frame(self.ui, bg=C.BG)
        self.shell.pack(fill="both", expand=True)

        nav_w = 190
        nav = tk.Frame(self.shell, bg=mix(C.BG, C.SEP, 0.35), width=P(nav_w))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)

        self.content = tk.Frame(self.shell, bg=C.BG)
        self.content.pack(side="left", fill="both", expand=True)

        self.nav_items = {}
        for gi, (label_key, keys) in enumerate(NAV_GROUPS):
            keys = tuple(k for k in keys if k in self.tab_keys)
            if not keys:
                continue
            head = tk.Frame(nav, bg=mix(C.BG, C.SEP, 0.35))
            head.pack(fill="x", pady=(P(G.S4 if gi == 0 else G.S5), P(G.S2)))
            tk.Label(head, text=tr(label_key), bg=head.cget("bg"), fg=C.TEXT3,
                     font=F(11, "bold"), anchor="w").pack(fill="x", padx=P(G.PAGE))
            for key in keys:
                item = NavItem(nav, key, tr("tab." + key),
                               key == self.tab, self.show, nav_w - 2 * G.S2)
                item.pack(fill="x", padx=P(G.S2), pady=1)
                self.nav_items[key] = item

    def _sync_nav(self):
        for key, item in getattr(self, "nav_items", {}).items():
            item.set_selected(key == self.tab)

    @staticmethod
    def _alive(w):
        """控件是否仍有效。build() 会销毁全部控件，缓存引用会变成失效的 Tcl 命令。"""
        try:
            return w is not None and bool(w.winfo_exists())
        except Exception:
            return False

    def _restore_texts(self, page=None):
        """把缓存的文本放回控件。page 给定时只恢复该页（按需构建用）。

        语言切换 / build() 全量重建后，只有当前页会被 _ensure_page 重新构建；
        其余页的控件引用都是已销毁的旧对象，必须先判活，否则 TclError。
        """
        if page is None or page == "chat":
            w = getattr(self, "chattext", None)
            if self.chat_log and self._alive(w):
                w.configure(state="normal")
                for tag, text in self.chat_log:
                    w.insert("end", text, tag)
                w.configure(state="disabled")
                w.see("end")
        if page is None or page == "docs":
            w = getattr(self, "docs_text_widget", None)
            if self.docs_text and self._alive(w):
                w.configure(state="normal")
                w.delete("1.0", "end")
                w.insert("end", self.docs_text)
                w.configure(state="disabled")
            if self.docs_results and self._alive(getattr(self, "docs_tv", None)):
                self._docs_fill()
        if page is None or page == "tools":
            w = getattr(self, "tool_text", None)
            if self.tool_out and self._alive(w):
                w.configure(state="normal")
                w.delete("1.0", "end")
                w.insert("end", self.tool_out)
                w.configure(state="disabled")

    def _save(self, patch):
        """把改动写回配置文件（原子写入）。"""
        cfg = dict(_CFG)
        cfg.update(patch)
        ok = save_cfg(cfg, self.cfg_path)
        self.cfg_path = _CFG_PATH or self.cfg_path
        return ok

    def set_lang(self, lang):
        global LANG
        if lang == LANG:
            return
        LANG = lang
        self.settings["lang"] = lang
        self._save({"lang": lang})
        self.root.title(tr("app.title"))
        self.build()

    # ---------- 样式 ----------
    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure(".", background=C.BG, foreground=C.TEXT, font=F(15))
        s.configure("Treeview", background=C.CARD, fieldbackground=C.CARD, foreground=C.TEXT,
                    font=F(13), rowheight=P(30), borderwidth=0, relief="flat",
                    bordercolor=C.CARD, lightcolor=C.CARD, darkcolor=C.CARD)
        s.configure("Treeview.Heading", background=C.CARD, foreground=C.TEXT2,
                    font=F(12, "bold"), relief="solid", borderwidth=1, bordercolor=C.SEP,
                    lightcolor=C.SEP, darkcolor=C.SEP, padding=(P(8), P(8)))
        s.map("Treeview", background=[("selected", "#E8F1FF")], foreground=[("selected", C.TEXT)])
        s.map("Treeview.Heading", background=[("active", C.CARD)])
        for sb in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            s.configure(sb, background=C.FILL2, troughcolor=C.BG, bordercolor=C.BG,
                        arrowcolor=C.TEXT3, darkcolor=C.FILL2, lightcolor=C.FILL2,
                        arrowsize=0, width=P(7), relief="flat")

    def btn(self, parent, text, cmd, kind="secondary"):
        return Btn(parent, text, cmd, kind=kind)

    def field(self, parent, placeholder=None, width=None, pad=10):
        """圆角输入框：白底 + 发丝描边 + 原生 Entry。

        pad 可调小，用于表格里需要精确控制列宽的场合（RCard 默认 pad=16 会把
        Entry 撑到自然宽度，导致设了 width 也不生效）。
        """
        box = RCard(parent, pad=pad, fill=C.CARD, radius=8, outline=C.SEP2)
        e = tk.Entry(box.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat", bd=0,
                     insertbackground=C.TEXT, highlightthickness=0, width=1)
        e.pack(fill="both", expand=True)
        if width:
            # 固定宽度 + 固定高度，并关掉几何传播：否则 grid 会按 Entry 的
            # 自然尺寸(width=1)把卡片压成 19×1，表格整行塌陷。
            box.configure(width=P(width), height=P(30))
            box.grid_propagate(False)
            box.grid_rowconfigure(0, minsize=P(30 - 2 * pad))
            box.grid_columnconfigure(0, minsize=P(width - 2 * pad))
        if placeholder:
            e.insert(0, placeholder)
            e.configure(fg=C.TEXT3)
            e.bind("<FocusIn>", lambda _e: (e.delete(0, "end"), e.configure(fg=C.TEXT)))
        box.entry = e
        return box

    # ---------- 顶栏 ----------
    def _topbar(self):
        bar = tk.Frame(self.ui, bg=C.CARD, height=P(56))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        tk.Frame(self.ui, bg=C.SEP, height=1).pack(fill="x")
        # 引擎未运行时统一提示：告诉用户为何各页是空的，以及下一步怎么做
        self.offline_bar = tk.Frame(self.ui, bg=mix("#FFFFFF", C.ORANGE, 0.12), height=P(34))
        self.offline_lbl = tk.Label(
            self.offline_bar, text="", bg=mix("#FFFFFF", C.ORANGE, 0.12),
            fg=mix(C.ORANGE, C.TEXT, 0.45), font=F(12), anchor="w", padx=P(G.PAGE))
        self.offline_lbl.pack(fill="both", expand=True, pady=P(G.S2))
        self.offline_bar.pack_propagate(False)
        self.offline_shown = False

        self.dot = tk.Canvas(bar, width=P(10), height=P(10), bg=C.CARD, highlightthickness=0)
        self.dot.pack(side="left", padx=(P(G.PAGE), P(10)))
        self._dot("gray")
        tk.Label(bar, text="Basalt", bg=C.CARD, fg=C.TEXT, font=F(20, "bold")).pack(side="left")

        # 顶栏只留语言切换与控制台入口；模型加载/引擎启停已移到各功能页，
        # 避免小窗口下按钮堆叠溢出（Apple HIG：顶栏保持轻量，操作就近放置）。
        # 必须先 pack 右侧按钮再 pack expand 的状态文字：Tk 的 pack 按先后顺序分配空间，
        # 若 expand 的 stline 先占满，后 pack 的按钮会被挤出窗口外看不见。
        self.b_lang = Btn(bar, tr("btn.lang"),
                          lambda: self.set_lang("en" if LANG == "zh" else "zh"), kind="secondary")
        self.b_lang.pack(side="right", padx=(0, P(G.PAGE)))
        self.b_console = Btn(bar, tr("btn.console"), self.open_console, kind="secondary")
        self.b_console.pack(side="right", padx=(0, P(G.S2)))

        self.stline = tk.Label(bar, text=tr("top.connecting"), bg=C.CARD, fg=C.TEXT2, font=F(13),
                               anchor="w")
        self.stline.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)

    def _dot(self, col):
        m = {"gray": C.GRAY, "on": C.GREEN, "warn": C.ORANGE, "err": C.RED}[col]
        self.dot.delete("all")
        self.dot.create_oval(0, 0, P(10), P(10), fill=m, outline="")

    def show(self, key):
        if key not in self.tab_keys:
            key = "ov"
        self._ensure_page(key)
        self.tab = key
        self._sync_nav()
        for k, p in self.pages.items():
            p.pack_forget()
        self.pages[key].pack(fill="both", expand=True, padx=P(G.PAGE),
                             pady=(P(G.S3), P(G.PAGE)))
        self.redraw(force=True)
        if key in ("ov", "slots", "hw"):
            # 切页时回到顶部，不要沿用上一页的滚动位置
            try:
                getattr(self, "cv_" + key).yview_moveto(0)
            except Exception:
                pass
        if key == "models":
            self._models_sig = None
            self._models_draw()
        elif key == "lib":
            if not self.lib_rows and not self.lib_fetching:
                self.lib_refresh()
        elif key == "svc":
            self._svc_refresh()
        elif key == "eng":
            self.eng_refresh()
        elif key == "req":
            self._mon_draw_list()
        elif key == "bench":
            self._bench_draw()
        elif key == "tools":
            self._tools_models()

    # ---------- 页面骨架 ----------
    # 页面按需构建：启动时只建首页，切到某页时才构建它。
    # 13 页全建要 ~1.3s，而多数页用户一次都不打开。
    PAGE_BUILDERS = {
        "ov": "_page_canvas", "slots": "_page_slots", "hw": "_page_canvas",
        "models": "_page_models", "lib": "_page_lib", "svc": "_page_svc",
        "eng": "_page_eng", "req": "_page_req", "logs": "_page_logs",
        "chat": "_page_chat", "bench": "_page_bench", "docs": "_page_docs",
        "tools": "_page_tools",
    }

    def _pages(self):
        self.pages = {}
        self._built_pages = set()
        for key in self.tab_keys:
            self.pages[key] = tk.Frame(self.content, bg=C.BG)

    def _ensure_page(self, key):
        """首次切到某页时构建它的控件；重复调用无副作用。"""
        if key in self._built_pages:
            return
        builder = getattr(self, self.PAGE_BUILDERS.get(key, "_page_canvas"), None)
        if builder is None:
            return
        self._built_pages.add(key)
        builder(key) if key in ("ov", "hw") else builder()
        self._restore_texts(key)

    def _page_canvas(self, key):
        self._make_canvas(self.pages[key], key)

    def _make_canvas(self, f, key):
        """在给定容器里放一个可滚动的自绘画布，并挂到 self.cv_<key>。"""
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        cv.bind("<MouseWheel>", lambda e, c=cv: c.yview_scroll(-int(e.delta / 40), "units"))
        cv.bind("<Configure>", lambda e: self.redraw(force=True))
        setattr(self, "cv_" + key, SC(cv))

    def _page_slots(self):
        """槽位页：顶部是槽位数量设置条，下面是每槽一张卡片。"""
        f = self.pages["slots"]
        bar = tk.Frame(f, bg=C.BG)
        bar.pack(fill="x", pady=(0, P(G.S3)))
        tk.Label(bar, text=tr("slots.count"), bg=C.BG, fg=C.TEXT2,
                 font=F(13)).pack(side="left")
        self.slots_seg = Seg(bar, [("3", "3"), ("6", "6"), ("custom", tr("slots.custom"))],
                             value=str(self.slots) if str(self.slots) in ("3", "6") else "custom",
                             cmd=self.set_slots_preset, h=30)
        self.slots_seg.pack(side="left", padx=(P(G.S2), P(G.S2)))
        self.slots_in = self.field(bar, width=46)
        self.slots_in.pack(side="left", padx=(0, P(G.S2)))
        self.slots_in.entry.insert(0, str(self.slots))
        self.slots_in.entry.bind("<Return>", lambda _e: self.apply_slots())
        self.btn(bar, tr("slots.apply"), self.apply_slots, "primary").pack(side="left")
        self.slots_note = tk.Label(bar, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w")
        self.slots_note.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)
        self._make_canvas(f, "slots")

    # ---------- 槽位数量 ----------
    def set_slots_preset(self, key):
        if key in ("3", "6"):
            self.slots_in.entry.delete(0, "end")
            self.slots_in.entry.insert(0, key)
            self.apply_slots()
        else:
            self.slots_in.entry.focus_set()
            self.slots_in.entry.selection_range(0, "end")

    def apply_slots(self):
        n = clamp_slots(self.slots_in.entry.get(), self.slots)
        self.slots = n
        self.settings["slots"] = n
        self._save({"slots": n})
        self.slots_in.entry.delete(0, "end")
        self.slots_in.entry.insert(0, str(n))
        self.slots_seg.set_value(str(n) if str(n) in ("3", "6") else "custom")
        self.redraw(force=True)

    def _slots_note(self, eng_total):
        if not hasattr(self, "slots_note"):
            return
        if eng_total == self.slots:
            txt = tr("slots.noteOk", n=eng_total)
        else:
            txt = tr("slots.noteDiff", n=eng_total, m=self.slots)
        if txt != getattr(self, "_slots_note_txt", None):
            self._slots_note_txt = txt
            self.slots_note.configure(text=txt)

    # ---------- 模型页 ----------
    def _page_models(self):
        f = self.pages["models"]
        head = tk.Frame(f, bg=C.BG)
        head.pack(fill="x", pady=(0, P(G.S2)))
        tk.Label(head, text=tr("tab.models"), bg=C.BG, fg=C.TEXT,
                 font=F(22, "bold")).pack(side="left")
        self.models_cur = tk.Label(head, text="", bg=C.BG, fg=C.TEXT2, font=F(13))
        self.models_cur.pack(side="left", padx=(P(G.S3), 0))
        self.btn(head, tr("models.refresh"), self.models_refresh, "secondary").pack(side="right")
        self.models_at = tk.Label(head, text="", bg=C.BG, fg=C.TEXT3, font=F(12))
        self.models_at.pack(side="right", padx=(0, P(G.S3)))

        tk.Label(f, text=tr("models.hint"), bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w",
                 justify="left", wraplength=P(920)).pack(fill="x", pady=(0, P(G.S3)))

        box = RCard(f)
        box.pack(fill="both", expand=True)
        self.models_box = box.inner

        add = RCard(f)
        add.pack(fill="x", pady=(P(G.S3), 0))
        row = add.inner
        tk.Label(row, text=tr("models.add"), bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        self.models_in = self.field(row, placeholder=tr("models.addHint"))
        self.models_in.pack(side="left", fill="x", expand=True, padx=(P(G.S3), P(G.S2)))
        self.models_in.entry.bind("<Return>", lambda _e: self.model_add_manual())
        self.btn(row, tr("models.addBtn"), self.model_add_manual, "primary").pack(side="left")
        self._models_sig = None
        self._models_draw()

    def _models_draw(self):
        """重建模型列表。签名不变就不重建，避免每 250ms 刷一次。"""
        if not hasattr(self, "models_box"):
            return
        M = self.M or {}
        eng_models = M.get("models") or []
        sig = json.dumps([(m.get("id"), (m.get("status") or {}).get("value"),
                           bool(m.get("asleep")), m.get("source")) for m in eng_models]
                         + [self.switching, self.custom_models], ensure_ascii=False)
        loaded = next((m for m in eng_models if (m.get("status") or {}).get("value") == "loaded"), None)
        cur = tr("models.current", id=loaded.get("id")) if loaded else ""
        if cur != getattr(self, "_models_cur_txt", None):
            self._models_cur_txt = cur
            self.models_cur.configure(text=cur)
        if sig == self._models_sig:
            return
        self._models_sig = sig
        for w in self.models_box.winfo_children():
            w.destroy()
        if not eng_models and not self.custom_models:
            tk.Label(self.models_box, text=tr("models.none"), bg=C.CARD, fg=C.TEXT3,
                     font=F(15)).pack(pady=P(G.S4))
            self._models_flush()
            return
        seen, rows = set(), []
        for m in eng_models:
            seen.add(m.get("id"))
            rows.append((m.get("id"), m, False))
        for mid in self.custom_models:
            if mid not in seen:
                rows.append((mid, None, True))
        for i, (mid, m, manual) in enumerate(rows):
            if i:
                tk.Frame(self.models_box, bg=C.SEP, height=1).pack(fill="x")
            self._model_row(mid, m, manual)
        self._models_flush()

    def _models_flush(self):
        """重建后强制刷新卡片区域：Tk 销毁子控件后偶尔会留下残影。"""
        try:
            self.models_box.update_idletasks()
            card = self.models_box.master
            if hasattr(card, "_redraw"):
                card._redraw()
            self.models_box.update_idletasks()
        except Exception:
            pass

    def _model_row(self, mid, m, manual):
        row = tk.Frame(self.models_box, bg=C.CARD)
        row.pack(fill="x", pady=P(G.S2))
        left = tk.Frame(row, bg=C.CARD)
        left.pack(side="left", fill="x", expand=True)
        top = tk.Frame(left, bg=C.CARD)
        top.pack(fill="x")
        tk.Label(top, text=mid or "–", bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        src = tr("models.manual") if manual else ((m or {}).get("source") or "")
        if src:
            tk.Label(top, text=src, bg=C.CARD, fg=C.ORANGE if manual else C.TEXT3,
                     font=F(12)).pack(side="left", padx=(P(G.S2), 0))
        meta = []
        if m:
            arch = m.get("architecture") or {}
            if "image" in (arch.get("input_modalities") or []):
                meta.append((tr("models.vision"), C.TEAL))
            ctx = m.get("context_length") or (m.get("meta") or {}).get("n_ctx")
            if ctx:
                meta.append((tr("models.ctx", n=kt(ctx)), C.INDIGO))
            eff = (m.get("reasoning") or {}).get("supported_efforts") or []
            if eff:
                meta.append((tr("models.reasoning", n=len(eff)), C.PURPLE))
        if meta:
            chips = tk.Frame(left, bg=C.CARD)
            chips.pack(fill="x", pady=(P(G.S1), 0))
            for txt, col in meta:
                Chip(chips, txt, col).pack(side="left", padx=(0, P(G.S2)))

        right = tk.Frame(row, bg=C.CARD)
        right.pack(side="right")
        st = ((m or {}).get("status") or {}).get("value")
        if manual:
            st_txt, st_col = tr("models.unknown"), C.GRAY
        elif m and m.get("asleep"):
            st_txt, st_col = tr("models.status.asleep"), C.INDIGO
        elif st == "loaded":
            st_txt, st_col = tr("models.status.loaded"), C.GREEN
        elif st == "starting":
            st_txt, st_col = tr("models.status.starting"), C.ORANGE
        elif st == "loading":
            st_txt, st_col = tr("models.status.loading"), C.ORANGE
        else:
            st_txt, st_col = tr("models.status.unloaded"), C.GRAY
        Chip(right, st_txt, st_col).pack(side="left", padx=(0, P(G.S3)))

        busy = bool(self.switching)
        if st == "loaded" and not manual:
            b = self.btn(right, tr("models.unload"), lambda x=mid: self.model_unload(x), "danger")
        else:
            txt = tr("models.switching") if self.switching == mid else tr("models.load")
            b = self.btn(right, txt, lambda x=mid: self.model_load(x), "primary")
        b.set_enabled(not busy and st not in ("loading", "starting"))
        b.pack(side="left")
        if manual:
            self.btn(right, tr("models.remove"),
                     lambda x=mid: self.model_remove_manual(x), "plain").pack(
                         side="left", padx=(P(G.S2), 0))

    # ---------- 模型操作 ----------
    def model_load(self, mid):
        if self.switching or not mid:
            return
        self.switching = mid
        self.switch_at = time.time()
        self._models_sig = None
        self._models_draw()
        threading.Thread(target=self._model_post, args=("v1/load", mid), daemon=True).start()

    def model_unload(self, mid):
        if self.switching or not mid:
            return
        if not mb.askyesno(tr("dlg.unload"), tr("dlg.unloadAsk")):
            return
        self.switching = mid + ":unload"
        self.switch_at = time.time()
        self._models_sig = None
        self._models_draw()
        threading.Thread(target=self._model_post, args=("v1/unload", mid), daemon=True).start()

    def _model_post(self, path, mid):
        try:
            self.up.post(path, {"model": mid}, timeout=60)
        except urllib.error.HTTPError as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} {mid} failed: HTTP {e.code}"}]))
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} {mid} failed: {e}"}]))

    def _check_switch(self):
        """切换完成或超时后解除中间态。"""
        if not self.switching:
            return
        mid, _, kind = self.switching.partition(":")
        models = (self.M or {}).get("models") or []
        m = next((x for x in models if x.get("id") == mid), None)
        st = ((m or {}).get("status") or {}).get("value")
        done = (st != "loaded") if kind == "unload" else (st == "loaded")
        if done or time.time() - getattr(self, "switch_at", 0) > 180:
            self.switching = None
            self._models_sig = None
            self._sync_effort()
            if self.tab == "models":
                self._models_draw()

    def model_add_manual(self):
        mid = self.models_in.entry.get().strip()
        if not mid or mid in self.custom_models:
            return
        self.custom_models.append(mid)
        self.settings["models"] = list(self.custom_models)
        self._save({"models": list(self.custom_models)})
        self.models_in.entry.delete(0, "end")
        self._models_sig = None
        self._models_draw()

    def model_remove_manual(self, mid):
        if mid in self.custom_models:
            self.custom_models.remove(mid)
            self.settings["models"] = list(self.custom_models)
            self._save({"models": list(self.custom_models)})
            self._models_sig = None
            self._models_draw()

    def models_refresh(self):
        """主动拉一次 /v1/models（state 流没推模型列表时用）。"""
        def work():
            try:
                d = self.up.get_json("/v1/models", timeout=15)
                lst = d.get("models") or d.get("data") or []
                if lst:
                    self.M = dict(self.M or {})
                    self.M["models"] = lst
                    self.models_at_txt = time.time()
            except Exception as e:
                self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "warn",
                                        "msg": f"/v1/models failed: {e}"}]))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(400, self._models_after_refresh)

    def _models_after_refresh(self):
        t = getattr(self, "models_at_txt", None)
        if t and hasattr(self, "models_at"):
            self.models_at.configure(text=tr("models.updated", t=hms(t)))
        self._models_sig = None
        self._models_draw()

    def _sync_effort(self):
        """按当前模型支持的推理档位重建对话页的推理强度选项。"""
        if not hasattr(self, "effort_seg"):
            return
        m = next((x for x in ((self.M or {}).get("models") or [])
                  if (x.get("status") or {}).get("value") == "loaded"), None)
        eff = ((m or {}).get("reasoning") or {}).get("supported_efforts") or []
        opts = [(e, e) for e in eff] or [(e, e) for e in
                                         ("none", "low", "medium", "high", "xhigh", "max")]
        keys = [k for k, _ in opts]
        if [k for k, _ in self.effort_seg.options] == keys:
            return
        parent = self.effort_seg.master
        self.effort_seg.destroy()
        val = self.v_effort.get()
        if val not in keys:
            val = "medium" if "medium" in keys else keys[0]
        self.v_effort.set(val)
        self.effort_seg = Seg(parent, opts, value=val, cmd=lambda k: self.v_effort.set(k),
                              h=28, padx=10, font=F(12))
        self.effort_seg.pack(side="left", padx=(P(G.S2), 0))

    # ---------- 模型库 ----------
    def _page_lib(self):
        f = self.pages["lib"]
        top = tk.Frame(f, bg=C.BG)
        top.pack(fill="x", pady=(0, P(G.S3)))
        tk.Label(top, text=tr("lib.hint"), bg=C.BG, fg=C.TEXT2, font=F(13),
                 anchor="w").pack(side="left")
        self.lib_stat = tk.Label(top, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="e")
        self.lib_stat.pack(side="right")
        self.btn(top, tr("lib.refresh"), self.lib_refresh, "secondary").pack(
            side="right", padx=(0, P(G.S2)))

        wrap = RCard(f, pad=8)
        wrap.pack(fill="both", expand=True)
        cols = ("model", "arch", "ctx", "cmd")
        self.lib_tv = ttk.Treeview(wrap.inner, columns=cols, show="headings", height=14,
                                   selectmode="browse")
        for c, label, w in (("model", "模型", 150), ("arch", "架构", 110),
                            ("ctx", "上下文", 90), ("cmd", "下载命令", 560)):
            self.lib_tv.heading(c, text=label)
            self.lib_tv.column(c, width=P(w), anchor="w", stretch=(c == "cmd"))
        sb = ttk.Scrollbar(wrap.inner, orient="vertical", command=self.lib_tv.yview)
        self.lib_tv.configure(yscrollcommand=sb.set)
        self.lib_tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.lib_tv.bind("<<TreeviewSelect>>", self._lib_select)
        bar = tk.Frame(f, bg=C.BG)
        bar.pack(fill="x", pady=(P(G.S2), 0))
        self.lib_cmd = tk.Label(bar, text="", bg=C.BG, fg=C.TEXT2, font=F(12, mono=True),
                                anchor="w", wraplength=P(900))
        self.lib_cmd.pack(side="left", fill="x", expand=True)
        self.lib_b_copy = self.btn(bar, tr("lib.copy"), self.lib_copy, "secondary")
        self.lib_b_copy.pack(side="left", padx=(P(G.S2), 0))
        self.lib_b_run = self.btn(bar, tr("lib.run"), self.lib_run, "primary")
        self.lib_b_run.pack(side="left", padx=(P(G.S2), 0))
        self.lib_b_doc = self.btn(bar, tr("lib.openDoc"), self.lib_open_doc, "plain")
        self.lib_b_doc.pack(side="left", padx=(P(G.S2), 0))
        self._lib_fill()

    def lib_refresh(self):
        if self.lib_fetching:
            return
        self.lib_fetching = True
        threading.Thread(target=self._lib_fetch, daemon=True).start()

    def _lib_fetch(self):
        """从引擎文档的 models/index.md 与各模型页抓 HF 下载命令。"""
        rows = []
        try:
            idx = self.up.get_json("/api/docs/read?path=models/index.md", timeout=25).get("content") or ""
            lines = [l.strip() for l in idx.splitlines()]
            header = None
            arch_row, ctx_row, pack_row = {}, {}, {}
            for l in lines:
                if not l.startswith("|"):
                    continue
                cells = [c.strip().strip("`") for c in l.strip("|").split("|")]
                if cells and cells[0] == "Architecture id":
                    arch_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
                    if header is None:
                        header = cells
                elif cells and cells[0] == "Context":
                    ctx_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
                    if header is None:
                        header = cells
                elif cells and cells[0] == "Packs":
                    pack_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
                    if header is None:
                        header = cells
                elif header is None and not cells[0].lower().startswith(("---", ":")):
                    header = cells
            if header:
                names = header[1:]
                for i, name in enumerate(names, 1):
                    if not name or name.startswith("---"):
                        continue
                    key = name.lower().replace(" ", "-").replace(".", "")
                    page = "models/" + key + ".md"
                    cmd = ""
                    try:
                        c = self.up.get_json("/api/docs/read?path=" + urllib.parse.quote(page),
                                             timeout=20).get("content") or ""
                        m = re.search(r"(hf download [^\n`]+)", c)
                        if m:
                            cmd = m.group(1).strip()
                    except Exception:
                        pass
                    if not cmd:
                        # 索引里的 Packs 单元格有默认包名与 HF 仓库，拼出一条规范下载命令
                        pack = pack_row.get(i, "")
                        mm = re.search(r"`([^`]+)`", pack)
                        hf = re.search(r"huggingface\.co/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", pack)
                        if mm and hf:
                            pack_name = mm.group(1).strip()
                            if not pack_name.lower().endswith(".basalt"):
                                pack_name += ".basalt"
                            cmd = f"hf download {hf.group(1)} {pack_name} --local-dir models"
                    rows.append({"model": name, "arch": arch_row.get(i, ""),
                                 "ctx": ctx_row.get(i, "").split(";")[0][:28],
                                 "cmd": cmd, "doc": page})
        except Exception as e:
            rows = [{"model": tr("models.failed", e=str(e)), "arch": "", "ctx": "",
                     "cmd": "", "doc": ""}]
        self.lbq.put(rows)

    def _lib_done(self, rows):
        self.lib_fetching = False
        self.lib_rows = rows
        self.lib_at = time.time()
        self._lib_fill()

    def _lib_fill(self):
        if not hasattr(self, "lib_tv"):
            return
        for i in self.lib_tv.get_children():
            self.lib_tv.delete(i)
        for i, r in enumerate(self.lib_rows):
            self.lib_tv.insert("", "end", iid=str(i),
                               values=(r.get("model", ""), r.get("arch", ""),
                                       r.get("ctx", ""), r.get("cmd", "")))
        self.lib_stat.configure(text=tr("lib.updated", t=hms(self.lib_at)) if self.lib_at else "")
        self._lib_select()

    def _lib_select(self, _e=None):
        sel = self.lib_tv.selection()
        r = self.lib_rows[int(sel[0])] if sel and int(sel[0]) < len(self.lib_rows) else {}
        self.lib_cur = r
        self.lib_cmd.configure(text=r.get("cmd") or tr("lib.none"))
        try:
            self.lib_b_copy.pack_configure()
            self.lib_b_run.pack_configure()
        except Exception:
            pass

    def lib_copy(self):
        cmd = (getattr(self, "lib_cur", {}) or {}).get("cmd") or ""
        if cmd:
            self._copy(cmd)

    def lib_run(self):
        cmd = (getattr(self, "lib_cur", {}) or {}).get("cmd") or ""
        if not cmd:
            return
        if not mb.askyesno(tr("lib.run"), tr("lib.runAsk", cmd=cmd)):
            return
        self._eng_log(tr("lib.runAsk", cmd=cmd))
        def go():
            try:
                r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                   errors="replace", cwd=self.eng_engine_dir or None)
                for line in (r.stdout or "").splitlines()[-200:]:
                    self._eng_log(line)
                if r.returncode:
                    self._eng_log(f"hf download exit {r.returncode}", "warn")
            except Exception as e:
                self._eng_log(f"hf download failed: {e}", "error")
        threading.Thread(target=go, daemon=True).start()
        self.stline.configure(text=tr("lib.started"))

    def lib_open_doc(self):
        doc = (getattr(self, "lib_cur", {}) or {}).get("doc") or ""
        if not doc:
            return
        self.show("docs")
        if hasattr(self, "docs_in"):
            self.docs_in.entry.delete(0, "end")
            self.docs_in.entry.insert(0, doc)
        try:
            self.docs_search()
        except Exception:
            pass

    # ---------- 服务页 ----------
    def _svc_loop(self):
        """轮询 /v1/status 与 /health：服务状态、并发、上下文、加载进度。"""
        while not self.stop.is_set():
            for kind, path in (("status", "/v1/status"), ("health", "/health"),
                               ("props", "/props")):
                try:
                    self.sq.put((kind, self.up.get_json(path, timeout=12)))
                except Exception as e:
                    self.sq.put((kind, {"__error__": str(e)}))
            self.stop.wait(3.0)

    def _page_svc(self):
        f = self.pages["svc"]
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=C.BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-int(e.delta / 40), "units"))

        def section(title, sub=None):
            box = RCard(inner)
            box.pack(fill="x", pady=(0, P(G.S3)))
            head = tk.Frame(box.inner, bg=C.CARD)
            head.pack(fill="x", pady=(0, P(G.S2)))
            tk.Label(head, text=title, bg=C.CARD, fg=C.TEXT, font=F(17, "bold"),
                     anchor="w").pack(side="left")
            if sub:
                tk.Label(head, text=sub, bg=C.CARD, fg=C.TEXT3, font=F(12),
                         anchor="w").pack(side="left", padx=(P(G.S2), 0))
            tk.Frame(box.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S3)))
            return box.inner

        def kv_grid(parent, cols=2):
            grid = tk.Frame(parent, bg=C.CARD)
            grid.pack(fill="x")
            for c in range(cols):
                grid.grid_columnconfigure(c, weight=1, uniform="kv")
            return grid

        def kv(parent, r, c, key):
            cell = tk.Frame(parent, bg=C.CARD)
            cell.grid(row=r, column=c, sticky="w", padx=(0, P(G.S3)), pady=(0, P(G.S2)))
            tk.Label(cell, text=key, bg=C.CARD, fg=C.TEXT2, font=F(12), anchor="w").pack(anchor="w")
            val = tk.Label(cell, text="–", bg=C.CARD, fg=C.TEXT, font=F(14), anchor="w")
            val.pack(anchor="w")
            return val

        # 1) 服务状态
        s1 = section(tr("svc.status"))
        row = tk.Frame(s1, bg=C.CARD)
        row.pack(fill="x", pady=(0, P(G.S2)))
        self.svc_chip_box = tk.Frame(row, bg=C.CARD)
        self.svc_chip_box.pack(side="left")
        self.svc_head = tk.Label(row, text="–", bg=C.CARD, fg=C.TEXT, font=F(20, "bold"), anchor="w")
        self.svc_head.pack(side="left", padx=(P(G.S2), 0))
        self.svc_up = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.svc_up.pack(side="left", padx=(P(G.S3), 0))
        self.svc_prog = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.svc_prog.pack(fill="x")

        # 2) 运行时
        s2 = section(tr("svc.runtime"))
        g2 = kv_grid(s2, 3)
        self.svc_kv = {
            "conc": kv(g2, 0, 0, tr("svc.k.conc")),
            "ctx": kv(g2, 0, 1, tr("svc.k.ctx")),
            "elastic": kv(g2, 0, 2, tr("svc.k.elastic")),
            "vision": kv(g2, 1, 0, tr("svc.k.vision")),
            "struct": kv(g2, 1, 1, tr("svc.k.struct")),
            "dialects": kv(g2, 1, 2, tr("svc.k.dialects")),
            "cache": kv(g2, 2, 0, tr("svc.k.cache")),
            "last": kv(g2, 2, 1, tr("svc.k.last")),
            "draft": kv(g2, 2, 2, tr("svc.k.draft")),
        }

        # 3) 今日 API
        s3 = section(tr("svc.today"))
        g3 = kv_grid(s3, 3)
        self.svc_today = {
            "requests": kv(g3, 0, 0, tr("svc.requests")),
            "success": kv(g3, 0, 1, tr("svc.success")),
            "failed": kv(g3, 0, 2, tr("svc.failed")),
            "in": kv(g3, 1, 0, tr("svc.tokensIn")),
            "out": kv(g3, 1, 1, tr("svc.tokensOut")),
            "speed": kv(g3, 1, 2, tr("svc.avgSpeed")),
        }
        self.svc_today_note = tk.Label(s3, text="", bg=C.CARD, fg=C.TEXT3, font=F(12), anchor="w")
        self.svc_today_note.pack(fill="x", pady=(P(G.S2), 0))

        # 4) 接入指南
        s4 = section(tr("svc.connect"))
        self.svc_urls = {}
        for name, path in (("OpenAI", "/v1"), ("Anthropic", "/v1/messages"),
                           ("Responses", "/v1/responses")):
            r = tk.Frame(s4, bg=C.CARD)
            r.pack(fill="x", pady=(0, P(G.S2)))
            tk.Label(r, text=name, bg=C.CARD, fg=C.TEXT2, font=F(13), width=11,
                     anchor="w").pack(side="left")
            val = tk.Label(r, text="", bg=C.CARD, fg=C.TEXT, font=F(13, mono=True), anchor="w")
            val.pack(side="left", fill="x", expand=True)
            self.btn(r, tr("svc.copy"),
                     lambda p=path: self._copy(self.up.base + p), "plain").pack(side="right")
            self.svc_urls[name] = val
        keyrow = tk.Frame(s4, bg=C.CARD)
        keyrow.pack(fill="x", pady=(P(G.S2), 0))
        tk.Label(keyrow, text="API key", bg=C.CARD, fg=C.TEXT2, font=F(13), width=11,
                 anchor="w").pack(side="left")
        self.svc_key = tk.Label(keyrow, text="–", bg=C.CARD, fg=C.TEXT, font=F(13), anchor="w")
        self.svc_key.pack(side="left")
        self.svc_curl = tk.Label(s4, text="", bg=C.CARD, fg=C.TEXT3, font=F(12, mono=True),
                                 anchor="w", justify="left", wraplength=P(820))
        self.svc_curl.pack(fill="x", pady=(P(G.S2), 0))

        # 5) 引擎进程
        s5 = section(tr("svc.engine"))
        self.svc_eng = tk.Label(s5, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                                justify="left", wraplength=P(820))
        self.svc_eng.pack(fill="x")
        erow = tk.Frame(s5, bg=C.CARD)
        erow.pack(fill="x", pady=(P(G.S2), 0))
        if self.engine_cmd:
            self.btn(erow, tr("btn.engineStart"), self.engine_start, "secondary").pack(side="left")
            self.btn(erow, tr("btn.engineStop"), self.engine_stop, "danger").pack(
                side="left", padx=(P(G.S2), 0))
        self._svc_refresh()

    def _copy(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.stline.configure(text=tr("svc.copied") + " · " + text)
        except Exception:
            pass

    def _svc_today_stats(self):
        """从 monitor 记录聚合今日（本地零点起）统计。"""
        lt = time.localtime()
        midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        rows = [r for r in (self.mon or []) if (r.get("started_at") or 0) >= midnight]
        if not rows:
            return None
        ok = [r for r in rows if not r.get("error")
              and (r.get("http_status") or 200) < 400
              and r.get("state") in ("completed", "done", "finished")]
        bad = [r for r in rows if r.get("error") or (r.get("http_status") or 0) >= 400]
        tin = sum(((r.get("usage") or {}).get("prompt_tokens") or 0) for r in rows)
        tout = sum(((r.get("usage") or {}).get("completion_tokens") or 0) for r in rows)
        speeds = [((r.get("timings") or {}).get("predicted_per_second") or 0) for r in ok]
        speeds = [s for s in speeds if s > 0]
        ttfts = sorted((r.get("first_token_s") or 0) for r in ok if r.get("first_token_s"))
        p50 = ttfts[len(ttfts) // 2] if ttfts else 0
        return {
            "n": len(rows), "ok": len(ok), "bad": len(bad),
            "rate": (len(ok) / len(rows) * 100) if rows else 0,
            "in": tin, "out": tout,
            "speed": (sum(speeds) / len(speeds)) if speeds else 0,
            "ttft": p50,
        }

    def _svc_refresh(self):
        if not hasattr(self, "svc_head"):
            return
        st, hl = self.S_status or {}, self.S_health or {}
        live = ((self.M or {}).get("live") or {})
        loaded = st.get("loaded", hl.get("loaded"))
        loading = st.get("loading", hl.get("loading"))
        asleep = st.get("asleep")
        pct = hl.get("percent")

        # 状态胶囊
        for w in self.svc_chip_box.winfo_children():
            w.destroy()
        if loading:
            col, word = C.ORANGE, tr("top.loading")
        elif asleep:
            col, word = C.PURPLE, tr("svc.asleep")
        elif loaded:
            col, word = C.GREEN, tr("svc.ready")
        else:
            col, word = C.GRAY, tr("svc.unloaded")
        Chip(self.svc_chip_box, word, col).pack(side="left")

        model = st.get("model") or hl.get("model") or tr("top.nomodel")
        self.svc_head.configure(text=f"{model}  ·  {st.get('engine') or '–'}")
        up_s = st.get("uptime_s")
        self.svc_up.configure(text=tr("svc.uptime", t=dur(up_s)) if up_s else "")

        # 进度：加载百分比，或读取提示词的实时进度
        if loading and pct is not None:
            self.svc_prog.configure(text=tr("svc.loading", p=round(pct)))
        elif live.get("state") == "reading" or live.get("phase") == "prefill":
            pt = live.get("prompt_tokens") or 0
            ctx = st.get("cache_max_tokens") or hl.get("max_context") or 0
            pct2 = (pt / ctx * 100) if ctx else 0
            self.svc_prog.configure(
                text=f"{tr('svc.reading')}  {kt(pt)}" + (f" / {kt(ctx)}  ({pct2:.0f}%)" if ctx else ""))
        elif live.get("state") == "generating":
            self.svc_prog.configure(
                text=f"{tr('top.generating')}  {num(live.get('tok_s'), 1)} tok/s  ·  "
                     f"{kt(live.get('generated') or 0)} tok  ·  {num(live.get('elapsed_s'), 1)} s")
        else:
            self.svc_prog.configure(text="")

        con = st.get("concurrency") or {}
        self.svc_kv["conc"].configure(
            text=f"{con.get('running', 0)} / {con.get('serving', '–')}  ·  "
                 f"{tr('svc.queued')} {con.get('queued', 0)}  ·  "
                 f"{tr('svc.preempted')} {con.get('preempted', 0)}")
        ctx = st.get("context") or {}
        self.svc_kv["ctx"].configure(text=f"{kt(ctx.get('native') or 0)}  (max {kt(ctx.get('max_positions') or 0)})")
        self.svc_kv["elastic"].configure(text=kt(ctx.get("elastic_kv_ceiling") or 0))
        vis = st.get("vision") or {}
        self.svc_kv["vision"].configure(
            text=(tr("svc.enabled") if vis.get("enabled") else tr("svc.disabled")) +
                 (f"（{tr('svc.available')}）" if vis.get("available") else ""))
        so = st.get("structured_output") or {}
        self.svc_kv["struct"].configure(
            text=f"{so.get('method') or '–'}" +
                 (f"  ·  {tr('svc.constrained')}" if so.get("constrained_decoding") else ""))
        self.svc_kv["dialects"].configure(text="  ".join(st.get("dialects") or []) or "–")
        self.svc_kv["cache"].configure(text=kt(st.get("cache_max_tokens") or 0))
        lt = st.get("last_timings") or {}
        self.svc_kv["last"].configure(
            text=f"{tr('svc.read')} {num(lt.get('prompt_per_second'), 0)} tok/s  ·  "
                 f"{tr('svc.write')} {num(lt.get('predicted_per_second'), 1)} tok/s")
        dn, da = lt.get("draft_n") or 0, lt.get("draft_n_accepted") or 0
        self.svc_kv["draft"].configure(text=f"{round(da / dn * 100)}%  ({da}/{dn})" if dn else "–")

        # 今日统计
        t = self._svc_today_stats()
        if t:
            self.svc_today["requests"].configure(text=str(t["n"]))
            self.svc_today["success"].configure(text=f"{t['rate']:.0f}%")
            self.svc_today["failed"].configure(text=str(t["bad"]))
            self.svc_today["in"].configure(text=kt(t["in"]))
            self.svc_today["out"].configure(text=kt(t["out"]))
            self.svc_today["speed"].configure(text=f"{t['speed']:.1f} tok/s")
            self.svc_today_note.configure(text=f"{tr('svc.ttft')}  {t['ttft']:.2f} s")
        else:
            for k in self.svc_today:
                self.svc_today[k].configure(text="–")
            self.svc_today_note.configure(text=tr("svc.noData"))

        # 接入指南
        for name, path in (("OpenAI", "/v1"), ("Anthropic", "/v1/messages"),
                           ("Responses", "/v1/responses")):
            self.svc_urls[name].configure(text=self.up.base + path)
        has_key = bool(self.settings.get("api_key")) or bool(hl.get("api_key"))
        self.svc_key.configure(text=tr("svc.apiKeySet") if has_key else tr("svc.apiKeyUnset"))
        self.svc_curl.configure(
            text=f"{tr('svc.example')}:  curl {self.up.base}/v1/chat/completions "
                 f"-H 'Content-Type: application/json' -d '{{\"model\":\"{model}\",\"messages\":[{{\"role\":\"user\",\"content\":\"hi\"}}]}}'")

        # 引擎进程
        if self.engine_cmd:
            state = tr("svc.st." + (self.engine_state if self.engine_state in
                                    ("idle", "starting", "running", "stopping", "failed")
                                    else "idle"))
            self.svc_eng.configure(text=f"{self.engine_cmd}\n{tr('svc.state')}：{state}"
                                        + (f"  ·  PID {self.engine_proc.pid}" if self.engine_alive() else ""))
        else:
            self.svc_eng.configure(text=tr("svc.noCmd") + "\n" + tr("svc.localOnly"))

    # ---------- 引擎页（仅本机/服务器模式） ----------
    @staticmethod
    def _strip_json_comments(text):
        """basalt_config.json 允许 // 注释，json.loads 不认，先剥掉。"""
        out, i, n = [], 0, len(text)
        in_str = False
        while i < n:
            c = text[i]
            if in_str:
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                if c == '"':
                    in_str = False
                i += 1
                continue
            if c == '"':
                in_str = True
                out.append(c)
                i += 1
                continue
            if c == "/" and i + 1 < n and text[i + 1] == "/":
                while i < n and text[i] != "\n":
                    i += 1
                continue
            out.append(c)
            i += 1
        return "".join(out)

    def eng_detect(self):
        """找配置文件与引擎可执行文件。返回 (cfg_path, engine_dir, exe_path)。"""
        cands = []
        for base in (self.engine_cwd, os.path.dirname(self.engine_config) if self.engine_config else "",
                     APP_HOME, os.getcwd()):
            if base and base not in cands:
                cands.append(base)
        cfg = self.engine_config if self.engine_config and os.path.isfile(self.engine_config) else None
        if not cfg:
            for base in cands:
                for name in ("basalt_config.json", "config.json"):
                    p = os.path.join(base, name)
                    if os.path.isfile(p):
                        cfg = p
                        break
                if cfg:
                    break
        engine_dir = os.path.dirname(cfg) if cfg else (self.engine_cwd or APP_HOME)
        exe = None
        for rel in (os.path.join("bin", "basalt.exe"), "basalt.exe",
                    os.path.join("bin", "basalt")):
            p = os.path.join(engine_dir, rel)
            if os.path.isfile(p):
                exe = p
                break
        return cfg, engine_dir, exe

    def eng_load(self):
        """读配置文件到 self.eng_cfg。"""
        cfg, engine_dir, exe = self.eng_detect()
        self.eng_cfg_path = cfg
        self.eng_engine_dir = engine_dir
        self.eng_exe = exe
        self.eng_cfg_err = ""
        if not cfg:
            self.eng_cfg = None
            self.eng_cfg_err = tr("eng.cfgMissing")
            return
        try:
            with open(cfg, encoding="utf-8") as f:
                raw = f.read()
            self.eng_cfg = json.loads(self._strip_json_comments(raw))
            if not isinstance(self.eng_cfg, dict):
                raise ValueError("not an object")
        except Exception as e:
            self.eng_cfg = None
            self.eng_cfg_err = f"{tr('eng.cfgBad')}: {e}"

    def eng_save(self):
        """原子写入配置文件，并留一份 .bak。"""
        if not self.eng_cfg_path or self.eng_cfg is None:
            return False
        try:
            if os.path.isfile(self.eng_cfg_path):
                with open(self.eng_cfg_path, "rb") as f:
                    with open(self.eng_cfg_path + ".bak", "wb") as g:
                        g.write(f.read())
            tmp = self.eng_cfg_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.eng_cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.eng_cfg_path)
            self._eng_log(tr("eng.cfgSaved", p=self.eng_cfg_path))
            return True
        except Exception as e:
            self._eng_log(tr("eng.cfgSaveErr", e=str(e)), "error")
            return False

    def eng_scan_models(self):
        """扫描配置文件目录与 models/ 下的 .basalt 文件。"""
        files = []
        base = self.eng_engine_dir or ""
        if not base:
            self.eng_files = []
            return
        dirs = [base, os.path.join(base, "models")]
        if self.models_dir:
            dirs.insert(0, self.models_dir)
        seen = set()
        for d in dirs:
            if not os.path.isdir(d):
                continue
            try:
                for name in os.listdir(d):
                    if not name.lower().endswith(".basalt"):
                        continue
                    p = os.path.join(d, name)
                    if p in seen or not os.path.isfile(p):
                        continue
                    seen.add(p)
                    files.append({"path": p, "name": name,
                                  "size": os.path.getsize(p),
                                  "rel": os.path.relpath(p, base).replace("\\", "/")})
            except Exception:
                pass
        self.eng_files = sorted(files, key=lambda x: x["name"].lower())

    # 只有这些名字才允许被「停止引擎」结束。占端口的可能是任意系统服务
    # （例如 svchost.exe），误杀会让整台服务器出问题。
    _ENGINE_PROC_NAMES = ("basalt", "basalt-server", "basalt-server.exe")

    @classmethod
    def _looks_like_engine(cls, name):
        n = (name or "").strip().strip('"').lower()
        if not n:
            return False
        base = os.path.splitext(os.path.basename(n))[0]
        return any(base == k.lower() or base.startswith(k.lower() + "-")
                   for k in cls._ENGINE_PROC_NAMES)

    def eng_port_pid(self):
        """按监听端口找进程（Windows 用 netstat）。

        返回 dict 含 pid / name / port / is_engine。端口必须精确匹配，
        不用子串（":1" 会误匹配 ":18080"）。非引擎进程也会返回，但
        is_engine=False，界面只提示、不会结束它。
        """
        if sys.platform != "win32":
            return None
        try:
            port = urllib.parse.urlparse(self.up.base).port or 8080
        except Exception:
            port = 8080
        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                                 errors="replace", timeout=10).stdout
        except Exception:
            return None
        now = time.time()
        cached = getattr(self, "_port_pid_cache", None)
        if cached and cached[0] == port and now - cached[1] < 2.0:
            return cached[2]
        needle = f":{port}"
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5 or "LISTENING" not in line.upper():
                continue
            # netstat -ano: Proto / Local Address / Foreign / State / PID
            local = parts[1]
            if not local.endswith(needle):
                continue
            if not parts[-1].isdigit():
                continue
            pid = int(parts[-1])
            name = ""
            try:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                   capture_output=True, text=True, errors="replace", timeout=8)
                name = (r.stdout or "").strip().split(",")[0].strip('"')
            except Exception:
                pass
            result = {"pid": pid, "name": name, "port": port,
                      "is_engine": self._looks_like_engine(name)}
            self._port_pid_cache = (port, now, result)
            return result
        self._port_pid_cache = (port, now, None)
        return None

    def _eng_log(self, msg, lvl="info"):
        self.lq.put(("lines", [{"t": time.time(), "src": "proc", "lvl": lvl, "msg": msg}]))

    def eng_kill_port_pid(self):
        info = self.eng_port_pid()
        if not info:
            return False
        if not info.get("is_engine"):
            # 端口被别的进程占用时绝不 taskkill（可能是 svchost / 系统服务）
            self._eng_log(tr("eng.refuseKill", pid=info["pid"],
                             name=info["name"] or "?", port=info["port"]), "warn")
            return False
        self._eng_log(tr("eng.killPid", pid=info["pid"], name=info["name"] or "?"))
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.kill(info["pid"], 15)
        except Exception as e:
            self._eng_log(tr("eng.stopFailed", err=str(e)), "error")
            return False
        return True

    def _run_cmd_sync(self, cmd, what):
        if not cmd:
            return True
        self._eng_log(f"{what}: {cmd}")
        try:
            if sys.platform == "win32":
                r = subprocess.run(cmd, shell=True, capture_output=True, text=True, errors="replace")
            else:
                import shlex
                r = subprocess.run(shlex.split(cmd), capture_output=True, text=True, errors="replace")
            if (r.stdout or "").strip():
                self._eng_log((r.stdout or "").strip()[:1500])
            return r.returncode == 0
        except Exception as e:
            self._eng_log(f"{what} failed: {e}", "error")
            return False

    def eng_stop_all(self):
        """停守护 → 停引擎。"""
        if self.watchdog_stop_cmd:
            self._run_cmd_sync(self.watchdog_stop_cmd, tr("eng.watchdogStop"))
            time.sleep(1.0)
        if self.engine_stop_cmd:
            self._run_cmd_sync(self.engine_stop_cmd, tr("eng.stop"))
        elif self.engine_alive():
            self.engine_stop()
        else:
            self.eng_kill_port_pid()
        for _ in range(20):
            if not self.eng_port_pid() and not self.engine_alive():
                break
            time.sleep(0.3)

    def eng_start_all(self):
        """起引擎（必要时先起守护）。"""
        cmd = self.engine_cmd
        if not cmd and self.eng_exe and self.eng_cfg_path:
            cmd = f'"{self.eng_exe}" serve --config "{self.eng_cfg_path}"'
        if not cmd:
            self._eng_log(tr("eng.noStartCmd"), "error")
            return False
        self.engine_cmd = cmd
        self.engine_start()
        if self.watchdog_start_cmd:
            time.sleep(2.0)
            self._run_cmd_sync(self.watchdog_start_cmd, tr("eng.watchdogStart"))
        return True

    def eng_restart(self):
        threading.Thread(target=self._eng_restart, daemon=True).start()

    def _eng_restart(self):
        self._eng_log(tr("eng.restarting"))
        self.eng_stop_all()
        time.sleep(1.0)
        self.eng_start_all()

    # ---------- 引擎页界面 ----------
    def _page_eng(self):
        f = self.pages["eng"]
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=C.BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-int(e.delta / 40), "units"))
        self.eng_inner = inner

        def section(title, sub=None):
            box = RCard(inner)
            box.pack(fill="x", pady=(0, P(G.S3)))
            head = tk.Frame(box.inner, bg=C.CARD)
            head.pack(fill="x", pady=(0, P(G.S2)))
            tk.Label(head, text=title, bg=C.CARD, fg=C.TEXT, font=F(17, "bold"),
                     anchor="w").pack(side="left")
            if sub:
                tk.Label(head, text=sub, bg=C.CARD, fg=C.TEXT3, font=F(12),
                         anchor="w").pack(side="left", padx=(P(G.S2), 0))
            tk.Frame(box.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S3)))
            return box.inner

        # 1) 进程
        s1 = section(tr("eng.proc"))
        self.eng_proc_lbl = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                                     justify="left", wraplength=P(860))
        self.eng_proc_lbl.pack(fill="x")
        r1 = tk.Frame(s1, bg=C.CARD)
        r1.pack(fill="x", pady=(P(G.S2), 0))
        self.b_eng_start = self.btn(r1, tr("eng.start"), self.eng_start_all, "primary")
        self.b_eng_start.pack(side="left")
        self.b_eng_stop = self.btn(r1, tr("eng.stop"), lambda: threading.Thread(
            target=self.eng_stop_all, daemon=True).start(), "danger")
        self.b_eng_stop.pack(side="left", padx=(P(G.S2), 0))
        self.btn(r1, tr("eng.restart"), self.eng_restart, "secondary").pack(
            side="left", padx=(P(G.S2), 0))
        self.btn(r1, tr("eng.refresh"), self.eng_refresh, "plain").pack(side="right")

        # 2) 配置文件
        s2 = section(tr("eng.cfg"), tr("eng.cfgSub"))
        r2 = tk.Frame(s2, bg=C.CARD)
        r2.pack(fill="x", pady=(0, P(G.S2)))
        self.eng_cfg_lbl = tk.Label(r2, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.eng_cfg_lbl.pack(side="left", fill="x", expand=True)
        self.btn(r2, tr("eng.browse"), self.eng_browse, "secondary").pack(side="right")
        self.btn(r2, tr("eng.reload"), self.eng_reload, "plain").pack(side="right",
                                                                      padx=(0, P(G.S2)))
        self.eng_models_box = tk.Frame(s2, bg=C.CARD)
        self.eng_models_box.pack(fill="x", pady=(P(G.S2), 0))
        self.eng_server_box = tk.Frame(s2, bg=C.CARD)
        self.eng_server_box.pack(fill="x", pady=(P(G.S2), 0))
        r3 = tk.Frame(s2, bg=C.CARD)
        r3.pack(fill="x", pady=(P(G.S3), 0))
        self.btn(r3, tr("eng.addModel"), self.eng_add_model, "secondary").pack(side="left")
        self.btn(r3, tr("eng.save"), self.eng_save_click, "primary").pack(side="right")
        self.btn(r3, tr("eng.saveRestart"), self.eng_save_restart_click, "danger").pack(
            side="right", padx=(0, P(G.S2)))

        # 3) 模型文件
        s3 = section(tr("eng.files"))
        self.eng_files_box = tk.Frame(s3, bg=C.CARD)
        self.eng_files_box.pack(fill="x")

        self.eng_load()
        self.eng_scan_models()
        self.eng_refresh()

    def eng_browse(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(
            title=tr("eng.browse"),
            filetypes=[("Basalt 配置", "*.json"), ("所有文件", "*.*")])
        if not p:
            return
        self.engine_config = p
        self._save({"engine_config": p})
        self.eng_reload()

    def eng_reload(self):
        self.eng_load()
        self.eng_scan_models()
        self.eng_refresh()

    def eng_refresh(self):
        if not hasattr(self, "eng_proc_lbl"):
            return
        info = self.eng_port_pid()
        self.eng_port_pid_info = info
        lines = []
        if self.engine_alive():
            lines.append(f"{tr('eng.startedByUs')}  PID {self.engine_proc.pid}")
        elif info and info.get("is_engine"):
            lines.append(f"{tr('eng.foundOnPort', port=info['port'])}  PID {info['pid']}  "
                         f"{info['name'] or ''}")
        elif info:
            lines.append(tr("eng.otherOnPort", port=info["port"], pid=info["pid"],
                            name=info["name"] or "?"))
        else:
            lines.append(tr("eng.notRunning"))
        lines.append(f"{tr('eng.startCmd')}: {self.engine_cmd or tr('eng.autoCmd')}")
        if self.watchdog_stop_cmd:
            lines.append(f"{tr('eng.watchdog')}: {self.watchdog_stop_cmd}")
        self.eng_proc_lbl.configure(text="\n".join(lines))

        # 配置
        if self.eng_cfg_path:
            self.eng_cfg_lbl.configure(text=self.eng_cfg_path)
        else:
            self.eng_cfg_lbl.configure(text=self.eng_cfg_err or tr("eng.cfgMissing"))
        self._eng_build_models()
        self._eng_build_server()
        self._eng_build_files()

    # 模型条目表格的列定义：(配置键, 表头, 逻辑像素宽度)。
    # 表头与输入框共用这一份宽度，避免 Label 的字符宽度与 Entry 的像素宽度混用导致错位。
    ENG_MODEL_COLS = (
        ("alias",       "eng.alias", 108),
        ("model",       "model",     224),
        ("max-running", "max-running", 84),
        ("max-context", "max-context", 92),
        ("kv",          "kv",        64),
        ("vision",      "vision",    68),
    )
    ENG_DEL_COL_W = 34          # 删除按钮预留列宽（逻辑像素）

    def _eng_build_models(self):
        for w in self.eng_models_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        models = cfg.get("models") or []
        cols = self.ENG_MODEL_COLS

        hdr = tk.Frame(self.eng_models_box, bg=C.CARD)
        hdr.pack(fill="x", pady=(0, P(4)))
        for _key, label_key, px in cols:
            text = tr(label_key) if label_key.startswith("eng.") else label_key
            cell = tk.Frame(hdr, bg=C.CARD, width=P(px), height=P(20))
            cell.pack(side="left", padx=(0, P(6)))
            cell.pack_propagate(False)
            tk.Label(cell, text=text, bg=C.CARD, fg=C.TEXT3, font=F(11),
                     anchor="w").pack(side="left")
        # 删除列的表头留空，但占位，保证与数据行对齐
        tk.Frame(hdr, bg=C.CARD, width=P(self.ENG_DEL_COL_W), height=P(20)).pack(side="left")

        self.eng_model_rows = []
        for i, m in enumerate(models):
            row = tk.Frame(self.eng_models_box, bg=C.CARD)
            row.pack(fill="x", pady=(0, P(6)))
            entries = {}
            for key, _label_key, px in cols:
                box = self.field(row, width=px, pad=4)
                box.pack(side="left", padx=(0, P(6)))
                e = box.entry
                v = m.get(key)
                if v is not None:
                    e.insert(0, str(v))
                entries[key] = e
            # 删除按钮放进固定宽度的列里，pack(side="right") 改成按列顺序 pack，
            # 避免总宽超出容器时被挤到可视区外。
            del_cell = tk.Frame(row, bg=C.CARD, width=P(self.ENG_DEL_COL_W), height=P(30))
            del_cell.pack(side="left")
            del_cell.pack_propagate(False)
            self.btn(del_cell, "×", lambda idx=i: self.eng_del_model(idx),
                     "plain").pack(side="left")
            self.eng_model_rows.append(entries)

    def _eng_build_server(self):
        for w in self.eng_server_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        srv = cfg.get("server") or {}
        eng = cfg.get("engine") or {}
        self.eng_srv_entries = {}
        row = tk.Frame(self.eng_server_box, bg=C.CARD)
        row.pack(fill="x")
        for label, src, key, w in ((tr("eng.host"), srv, "host", 14),
                                   (tr("eng.port"), srv, "port", 8),
                                   ("idle-sleep", eng, "idle-sleep", 9),
                                   ("conversation-cache-mib", eng, "conversation-cache-mib", 14),
                                   ("model-cache-mib", srv, "model-cache-mib", 12)):
            cell = tk.Frame(row, bg=C.CARD)
            cell.pack(side="left", padx=(0, P(G.S2)))
            tk.Label(cell, text=label, bg=C.CARD, fg=C.TEXT3, font=F(11), anchor="w").pack(anchor="w")
            box = self.field(cell)
            box.configure(width=P(w * 7.2))
            box.pack()
            v = src.get(key)
            if v is not None:
                box.entry.insert(0, str(v))
            self.eng_srv_entries[(key, label)] = (src, key, box.entry)

    def _eng_build_files(self):
        for w in self.eng_files_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        in_cfg = {str(m.get("model") or "") for m in (cfg.get("models") or [])}
        loaded = None
        for m in ((self.M or {}).get("models") or []):
            if (m.get("status") or {}).get("value") == "loaded":
                loaded = m.get("id")
        if not self.eng_files:
            tk.Label(self.eng_files_box, text=tr("eng.noFiles"), bg=C.CARD, fg=C.TEXT3,
                     font=F(13), anchor="w").pack(fill="x")
            return
        for fobj in self.eng_files:
            row = tk.Frame(self.eng_files_box, bg=C.CARD)
            row.pack(fill="x", pady=(0, P(6)))
            used = fobj["rel"] in in_cfg or fobj["name"] in in_cfg
            tk.Label(row, text=fobj["rel"], bg=C.CARD, fg=C.TEXT, font=F(13, mono=True),
                     anchor="w").pack(side="left")
            tk.Label(row, text=gib(fobj["size"]), bg=C.CARD, fg=C.TEXT2, font=F(12),
                     anchor="w").pack(side="left", padx=(P(G.S2), 0))
            if used:
                Chip(row, tr("eng.inCfg"), C.GREEN).pack(side="left", padx=(P(G.S2), 0))
            if loaded and (fobj["name"] == loaded or loaded in fobj["name"]):
                Chip(row, tr("eng.loaded"), C.BLUE).pack(side="left", padx=(P(G.S2), 0))
            self.btn(row, tr("eng.use"), lambda r=fobj["rel"]: self.eng_use_file(r),
                     "plain").pack(side="right")
            self.btn(row, tr("eng.delete"), lambda p=fobj["path"], n=fobj["name"]:
                     self.eng_del_file(p, n), "danger").pack(side="right", padx=(0, P(G.S2)))

    # ---------- 引擎页动作 ----------
    def _eng_collect(self):
        """把界面上的输入写回 self.eng_cfg。"""
        if self.eng_cfg is None:
            return False
        models = self.eng_cfg.get("models") or []
        for i, entries in enumerate(getattr(self, "eng_model_rows", [])):
            if i >= len(models):
                continue
            for key, e in entries.items():
                val = e.get().strip()
                if val == "":
                    models[i].pop(key, None)
                elif key in ("max-running", "max-context"):
                    try:
                        models[i][key] = int(val)
                    except ValueError:
                        models[i][key] = val
                else:
                    models[i][key] = val
        for (key, _label), (src, k, e) in getattr(self, "eng_srv_entries", {}).items():
            val = e.get().strip()
            if val == "":
                src.pop(k, None)
            elif k == "port":
                try:
                    src[k] = int(val)
                except ValueError:
                    src[k] = val
            else:
                src[k] = val
        return True

    def eng_add_model(self):
        if self.eng_cfg is None:
            return
        self._eng_collect()
        self.eng_cfg.setdefault("models", []).append({"alias": "new-model", "model": ""})
        self._eng_build_models()

    def eng_del_model(self, idx):
        if self.eng_cfg is None:
            return
        self._eng_collect()
        models = self.eng_cfg.get("models") or []
        if 0 <= idx < len(models):
            models.pop(idx)
        self._eng_build_models()

    def eng_use_file(self, rel):
        """把扫描到的模型文件加进配置（没有条目就新建）。"""
        if self.eng_cfg is None:
            return
        self._eng_collect()
        models = self.eng_cfg.setdefault("models", [])
        if any(str(m.get("model")) == rel for m in models):
            return
        models.append({"alias": os.path.splitext(os.path.basename(rel))[0], "model": rel})
        self._eng_build_models()

    def eng_del_file(self, path, name):
        if not mb.askyesno(tr("eng.delete"), tr("eng.deleteAsk", n=name)):
            return
        try:
            os.remove(path)
            self._eng_log(tr("eng.deleted", n=name))
        except Exception as e:
            self._eng_log(tr("eng.deleteErr", e=str(e)), "error")
        self.eng_scan_models()
        self._eng_build_files()

    def _eng_changed(self):
        """粗略判断配置是否有改动（用于重启确认）。"""
        return True

    def eng_save_click(self):
        if not self._eng_collect():
            return
        if self.eng_save():
            self.eng_refresh()

    def eng_save_restart_click(self):
        if not self._eng_collect():
            return
        busy = ((self.M or {}).get("live") or {}).get("state") in ("reading", "generating")
        msg = tr("eng.restartAsk") + ("\n\n" + tr("eng.busyWarn") if busy else "")
        if not mb.askyesno(tr("eng.saveRestart"), msg):
            return
        if not self.eng_save():
            return
        self.eng_restart()

    # ---------- 请求页 ----------
    def _page_req(self):
        f = self.pages["req"]
        top = tk.Frame(f, bg=C.BG)
        top.pack(fill="x", pady=(0, P(G.S3)))
        self.req_seg = Seg(top, [("rec", tr("req.records")), ("met", tr("req.metrics"))],
                           value=self.req_view, cmd=self.set_req_view, h=30)
        self.req_seg.pack(side="left")

        self.req_tools = tk.Frame(top, bg=C.BG)
        self.req_tools.pack(side="left", padx=(P(G.S3), 0))
        self.mon_seg = Seg(self.req_tools, [("all", tr("req.all")), ("active", tr("req.active")),
                                            ("errors", tr("req.errors"))],
                           value=self.mon_filter, cmd=self.set_mon_filter, h=30)
        self.mon_seg.pack(side="left")
        self.req_search = self.field(self.req_tools, placeholder=tr("req.search"), width=230)
        self.req_search.pack(side="left", padx=(P(G.S2), 0))
        self.req_search.entry.bind("<KeyRelease>", lambda e: self._mon_draw_list())
        self.btn(top, tr("req.clear"), self.mon_clear, "danger").pack(side="right")

        # 记录视图
        self.req_rec = tk.Frame(f, bg=C.BG)
        body = tk.Frame(self.req_rec, bg=C.BG)
        body.pack(fill="both", expand=True)

        left = RCard(body)
        left.pack(side="left", fill="both", expand=False)
        cols = ("t", "path", "state", "prompt", "cached", "out", "rate", "ttft", "dur")
        heads = (tr("req.th.time"), tr("req.th.path"), tr("req.th.state"), tr("req.th.prompt"),
                 tr("req.th.cached"), tr("req.th.out"), tr("req.th.rate"), tr("req.th.ttft"),
                 tr("req.th.dur"))
        self.mon_tv = ttk.Treeview(left.inner, columns=cols, show="headings", height=16)
        widths = (78, 148, 78, 70, 70, 62, 66, 62, 66)
        for c, h, w_ in zip(cols, heads, widths):
            self.mon_tv.heading(c, text=h, anchor="w")
            self.mon_tv.column(c, width=P(w_), anchor="w", stretch=False)
        self._stripe(self.mon_tv)
        sb = ttk.Scrollbar(left.inner, orient="vertical", command=self.mon_tv.yview)
        self.mon_tv.configure(yscrollcommand=sb.set)
        self.mon_tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.mon_tv.bind("<<TreeviewSelect>>", self._mon_select)

        right = RCard(body)
        right.pack(side="left", fill="both", expand=True, padx=(P(G.S3), 0))
        vbar = tk.Frame(right.inner, bg=C.CARD)
        vbar.pack(fill="x", pady=(0, P(G.S1)))
        self.mon_vseg = Seg(vbar, [("read", tr("req.read")), ("tools", tr("req.tools")),
                                   ("input", tr("req.request")), ("response", tr("req.response"))],
                            value=self.mon_view, cmd=self.set_mon_view, h=28, padx=10,
                            font=F(12))
        self.mon_vseg.pack(side="left")
        self.mon_foot = tk.Label(right.inner, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                 anchor="e")
        self.mon_foot.pack(fill="x", pady=(0, P(G.S2)))
        self.mon_text = tk.Text(right.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat",
                                height=10, padx=P(4), pady=P(4), wrap="word", state="disabled",
                                spacing3=P(4))
        sb2 = ttk.Scrollbar(right.inner, orient="vertical", command=self.mon_text.yview)
        self.mon_text.configure(yscrollcommand=sb2.set)
        self.mon_text.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        self.mon_text.tag_configure("h", foreground=C.TEXT2, font=F(12, "bold"))
        self.mon_text.tag_configure("role", foreground=C.BLUE, font=F(13, "bold"))
        self.mon_text.tag_configure("think", foreground=C.TEXT2, font=F(12))
        self.mon_text.tag_configure("tool", foreground=C.TEAL, font=F(12, mono=True))
        self.mon_text.tag_configure("err", foreground=C.RED)
        self.mon_text.tag_configure("dim", foreground=C.TEXT3, font=F(12))

        # 指标视图（来自 state 流）
        self.req_met = RCard(f)
        cols = ("t", "path", "slot", "dur", "pt", "reuse", "out", "dec", "ttft", "hit", "acc", "fin")
        heads = (tr("req.th.time"), tr("req.th.path"), tr("req.th.slot"), tr("req.th.dur"),
                 tr("req.th.prompt"), tr("req.th.reuse"), tr("req.th.out"), tr("req.th.dec"),
                 tr("req.th.ttft"), tr("req.th.hit"), tr("req.th.draft"), tr("req.th.fin"))
        self.tv = ttk.Treeview(self.req_met.inner, columns=cols, show="headings", height=18)
        for c, h in zip(cols, heads):
            self.tv.heading(c, text=h, anchor="w")
            self.tv.column(c, width=P(74), anchor="w", stretch=False)
        self.tv.column("path", width=P(120))
        self.tv.column("t", width=P(78))
        self._stripe(self.tv)
        sb3 = ttk.Scrollbar(self.req_met.inner, orient="vertical", command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb3.set)
        self.tv.pack(side="left", fill="both", expand=True)
        sb3.pack(side="right", fill="y")
        self.set_req_view(self.req_view)
        self._mon_draw_detail()

    def _stripe(self, tv):
        tv.tag_configure("odd", background="#F7F7FA")
        tv.tag_configure("even", background=C.CARD)

    def set_req_view(self, key):
        self.req_view = key
        self.req_seg.set_value(key)
        if key == "rec":
            self.req_met.pack_forget()
            self.req_rec.pack(fill="both", expand=True)
            self.req_tools.pack(side="left", padx=(P(G.S3), 0))
        else:
            self.req_rec.pack_forget()
            self.req_met.pack(fill="both", expand=True)
            self.req_tools.pack_forget()
            self.draw_req_metrics()

    def set_mon_filter(self, key):
        self.mon_filter = key
        self.mon_seg.set_value(key)
        self._mon_draw_list()

    def set_mon_view(self, key):
        self.mon_view = key
        self.mon_vseg.set_value(key)
        self._mon_draw_detail()

    def mon_clear(self):
        if not mb.askyesno(tr("req.clear"), tr("req.clearAsk")):
            return
        threading.Thread(target=self._safe_post, args=("api/monitor/clear",), daemon=True).start()
        self.mon = []
        self.mon_sig = None
        self.mon_sel = None
        self.mon_detail = None
        self._mon_draw_list()
        self._mon_draw_detail()

    def _mon_loop(self):
        while not self.stop.is_set():
            if (self.tab == "req" and self.req_view == "rec") or self.tab == "svc":
                try:
                    self.mq.put(self.up.get_json("/api/monitor", timeout=20))
                except Exception as e:
                    self.mq.put({"error": str(e)})
            self.stop.wait(2.5)

    def _mon_select(self, _e=None):
        sel = self.mon_tv.selection()
        if not sel:
            return
        rid = sel[0]
        if rid == self.mon_sel:
            return
        self.mon_sel = rid
        self.mon_detail = None
        self.mon_detail_at = 0
        self._mon_draw_detail()
        threading.Thread(target=self._mon_fetch, args=(rid,), daemon=True).start()

    def _mon_fetch(self, rid):
        if self.mon_fetching:
            return
        self.mon_fetching = True
        try:
            self.dq.put(("ok", rid, self.up.get_json("/api/monitor?id=" + urllib.parse.quote(rid),
                                                     timeout=25)))
        except Exception as e:
            self.dq.put(("err", rid, str(e)))
        finally:
            self.mon_fetching = False

    def _mon_rows(self):
        q = self.req_search.entry.get().strip().lower()
        placeholder = tr("req.search").lower()
        if q == placeholder:
            q = ""
        out = []
        for r in self.mon:
            hay = f"{r.get('id')} {r.get('path')} {r.get('model')}".lower()
            if q and q not in hay:
                continue
            if self.mon_filter == "active" and r.get("state") not in ("running", "queued", "reading"):
                continue
            if self.mon_filter == "errors" and r.get("state") != "error":
                continue
            out.append(r)
        return out

    def _mon_draw_list(self):
        if not hasattr(self, "mon_tv"):
            return
        rows = self._mon_rows()
        sig = json.dumps([(r.get("id"), r.get("state"), r.get("finished_at")) for r in rows])
        if sig == self.mon_sig:
            return
        self.mon_sig = sig
        keep = self.mon_tv.selection()
        for i in self.mon_tv.get_children():
            self.mon_tv.delete(i)
        for i, r in enumerate(rows):
            u = r.get("usage") or {}
            t = r.get("timings") or {}
            prompt = u.get("prompt_tokens") or u.get("input_tokens")
            cached = t.get("cache_n") or (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            out_tok = u.get("completion_tokens") or u.get("output_tokens")
            rate = t.get("predicted_per_second")
            ttft = r.get("first_token_s")
            wall = r.get("wallclock_s")
            self.mon_tv.insert("", "end", iid=str(r.get("id")),
                               tags=("odd" if i % 2 else "even",), values=(
                hms(r.get("started_at", 0)),
                (r.get("path") or "").replace("/v1/", ""),
                r.get("state") or "",
                kt(prompt),
                kt(cached) if cached else "–",
                kt(out_tok),
                num(rate, 1) if isinstance(rate, (int, float)) else "–",
                f"{num(ttft, 2)}s" if isinstance(ttft, (int, float)) else "–",
                f"{num(wall, 1)}s" if isinstance(wall, (int, float)) else "–",
            ))
        if keep and self.mon_tv.exists(keep[0]):
            self.mon_tv.selection_set(keep[0])
        elif not self.mon_sel and rows:
            # 首次进入自动选中第一条，方便直接阅读
            first = str(rows[0].get("id"))
            self.mon_tv.selection_set(first)
            self.root.after(0, self._mon_select)
        self.mon_foot.configure(text=tr("req.foot", n=len(self.mon), cap=self.mon_cap))

    def _mon_draw_detail(self):
        if not hasattr(self, "mon_text"):
            return
        d = self.mon_detail
        t = self.mon_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not d:
            t.insert("end", tr("req.none") if not self.mon else tr("req.pick"), "dim")
            t.configure(state="disabled")
            return
        if d.get("_err"):
            t.insert("end", tr("tools.failed", e=d["_err"]), "err")
            t.configure(state="disabled")
            return
        view = self.mon_view
        if view == "read":
            self._mon_read_view(t, d)
        elif view == "tools":
            self._mon_tools_view(t, d)
        elif view == "input":
            t.insert("end", tr("req.request") + "\n", "h")
            body = d.get("input") or ""
            t.insert("end", body + ("\n" + tr("req.trunc") if d.get("input_truncated") else ""), "")
        else:
            t.insert("end", tr("req.response") + "\n", "h")
            if d.get("stream") and not d.get("response"):
                t.insert("end", tr("req.streamed"), "dim")
            else:
                t.insert("end", (d.get("response") or "") +
                         ("\n" + tr("req.trunc") if d.get("response_truncated") else ""), "")
        t.configure(state="disabled")

    def _mon_read_view(self, t, d):
        raw = d.get("input") or ""
        body = None
        try:
            body = json.loads(raw)
        except Exception:
            body = None
        if isinstance(body, dict) and isinstance(body.get("messages"), list):
            for m in body["messages"]:
                role = m.get("role") or "?"
                content = m.get("content")
                if isinstance(content, list):
                    parts = []
                    for c in content:
                        if isinstance(c, dict):
                            parts.append(str(c.get("text") or c.get("type") or ""))
                    content = " ".join(p for p in parts if p)
                t.insert("end", f"{role}\n", "role")
                t.insert("end", (str(content) if content is not None else "") + "\n\n", "")
        else:
            t.insert("end", tr("req.prompt") + "\n", "h")
            t.insert("end", raw + "\n\n", "")
            if d.get("input_truncated"):
                t.insert("end", tr("req.cutShort") + "\n\n", "dim")
        if d.get("input_truncated"):
            t.insert("end", tr("req.trunc") + "\n\n", "dim")
        if d.get("reasoning"):
            t.insert("end", tr("req.thinking") + "\n", "h")
            t.insert("end", d["reasoning"] + "\n\n", "think")
        if d.get("output"):
            t.insert("end", tr("req.answer") + "\n", "h")
            t.insert("end", d["output"] + "\n", "")
        if d.get("error"):
            t.insert("end", "\n" + str(d["error"]), "err")
        if d.get("tool_calls"):
            t.insert("end", "\n" + tr("req.tools") + "\n", "h")
            t.insert("end", json.dumps(d["tool_calls"], ensure_ascii=False, indent=1), "tool")

    def _mon_tools_view(self, t, d):
        tools = d.get("tools") or []
        if not tools:
            t.insert("end", tr("req.noTools"), "dim")
        for tool in tools:
            fn = tool.get("function") or tool
            t.insert("end", str(fn.get("name")) + "\n", "role")
            t.insert("end", str(fn.get("description") or "") + "\n\n", "dim")
        calls = d.get("tool_calls") or []
        if not calls:
            t.insert("end", tr("req.noToolCalls"), "dim")
        else:
            t.insert("end", "\n", "")
            t.insert("end", json.dumps(calls, ensure_ascii=False, indent=1), "tool")

    def draw_req_metrics(self):
        M = self.M or {}
        reqs = req_list(M)
        for i in self.tv.get_children():
            self.tv.delete(i)
        for i, r in enumerate(reqs):
            pt = r.get("prompt_tokens") or 0
            do = r.get("drafts_offered") or 0
            self.tv.insert("", "end", tags=("odd" if i % 2 else "even",), values=(
                hms(r.get("time", 0)),
                (r.get("path") or "").replace("/v1/", ""),
                r.get("slot", "–"),
                f"{num(r.get('duration_s'), 1)}s",
                kt(pt),
                f"{round((r.get('reused') or 0)/pt*100)}%" if pt else "–",
                kt(r.get("output_tokens")),
                num(r.get("decode_tok_s"), 1),
                f"{num(r.get('ttft_s'), 2)}s" if r.get("ttft_s") is not None else "–",
                f"{round(r['hit_rate']*100)}%" if isinstance(r.get("hit_rate"), (int, float)) else "–",
                f"{round((r.get('drafts_accepted') or 0)/do*100)}%" if do else "–",
                r.get("finish") or "",
            ))

    # ---------- 日志页 ----------
    def _page_logs(self):
        f = self.pages["logs"]
        top = tk.Frame(f, bg=C.BG)
        top.pack(fill="x", pady=(0, P(8)))
        self.logstat = tk.Label(top, text=tr("logs.connecting"), bg=C.BG, fg=C.TEXT2, font=F(13))
        self.logstat.pack(side="left")
        self.log_seg = Seg(top, [("all", tr("logs.all")), ("warn", tr("logs.warn")),
                                 ("eng", tr("logs.eng")), ("srv", tr("logs.srv")),
                                 ("proc", tr("logs.proc"))],
                           value=self.log_filter, cmd=self.set_log_filter, h=30)
        self.log_seg.pack(side="left", padx=(P(G.S3), 0))
        self.btn(top, tr("logs.clear"), lambda: (self.logs.clear(), self.draw_logs())).pack(side="right")

        wrap = RCard(f)
        wrap.pack(fill="both", expand=True)
        self.logtext = tk.Text(wrap.inner, bg=C.CARD, fg=C.TEXT, font=F(12, mono=True),
                               height=10, relief="flat", padx=P(4), pady=P(4), wrap="none",
                               state="disabled", spacing1=1, spacing3=1)
        sb = ttk.Scrollbar(wrap.inner, orient="vertical", command=self.logtext.yview)
        self.logtext.configure(yscrollcommand=sb.set)
        self.logtext.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.logtext.tag_configure("t", foreground=C.TEXT3)
        self.logtext.tag_configure("src", foreground=C.INDIGO)
        self.logtext.tag_configure("msg", foreground=C.TEXT)
        self.logtext.tag_configure("warn", foreground=C.ORANGE)
        self.logtext.tag_configure("error", foreground=C.RED)

    def set_log_filter(self, key):
        self.log_filter = key
        self.log_seg.set_value(key)
        self.draw_logs()

    def draw_logs(self):
        lines = self.logs
        f = self.log_filter
        if f == "warn":
            lines = [l for l in lines if l.get("lvl") in ("warn", "error")]
        elif f != "all":
            lines = [l for l in lines if l.get("src") == f]
        self.logstat.configure(text=tr("logs.live", n=len(lines)))
        self.logtext.configure(state="normal")
        near = self.logtext.yview()[1] > 0.98
        self.logtext.delete("1.0", "end")
        for l in lines[-800:]:
            d = time.localtime(l.get("t", 0))
            ts = f"{d.tm_mon:02d}-{d.tm_mday:02d} {d.tm_hour:02d}:{d.tm_min:02d}:{d.tm_sec:02d}"
            lvl = l.get("lvl", "info")
            self.logtext.insert("end", ts + "  ", "t")
            self.logtext.insert("end", f"{l.get('src', ''):<4}", "src" if lvl == "info" else lvl)
            self.logtext.insert("end", l.get("msg", "") + "\n", "msg" if lvl == "info" else lvl)
        self.logtext.configure(state="disabled")
        if near:
            self.logtext.see("end")

    # ---------- 对话页 ----------
    def _page_chat(self):
        f = self.pages["chat"]
        opt = tk.Frame(f, bg=C.BG)
        opt.pack(fill="x", pady=(0, P(G.S3)))
        self.v_salty = tk.BooleanVar(value=False)
        self.v_think = tk.BooleanVar(value=True)
        for var, txt in ((self.v_salty, tr("chat.salty")), (self.v_think, tr("chat.think"))):
            tk.Label(opt, text=txt, bg=C.BG, fg=C.TEXT, font=F(13)).pack(side="left")
            Switch(opt, var).pack(side="left", padx=(P(8), P(G.S4)))
        tk.Label(opt, text=tr("chat.effort"), bg=C.BG, fg=C.TEXT2, font=F(13)).pack(side="left")
        self.v_effort = tk.StringVar(value="medium")
        self.effort_seg = Seg(opt, [(e, e) for e in ("none", "low", "medium", "high", "xhigh", "max")],
                              value="medium", cmd=lambda k: self.v_effort.set(k), h=28, padx=10,
                              font=F(12))
        self.effort_seg.pack(side="left", padx=(P(G.S2), 0))
        actions = tk.Frame(f, bg=C.BG)
        actions.pack(fill="x", pady=(0, P(G.S3)))
        self.btn(actions, tr("chat.export"), self.chat_export, "plain").pack(side="right",
                                                                              padx=(0, P(G.S2)))
        self.btn(actions, tr("chat.params"), self.chat_toggle_params, "plain").pack(
            side="right", padx=(0, P(G.S2)))
        self.btn(actions, tr("chat.new"), self.chat_new).pack(side="right", padx=(0, P(G.S2)))
        self.b_stop = self.btn(actions, tr("chat.stop"), self.chat_stop, "danger")
        self.b_stop.pack(side="right", padx=(0, P(G.S2)))

        # 采样参数抽屉
        self.params_frame = tk.Frame(f, bg=C.CARD)
        self.params_frame.pack(fill="x", pady=(0, P(G.S2)))
        self.params_frame.pack_forget()
        self.chat_vars = {}
        prows = tk.Frame(self.params_frame, bg=C.CARD)
        prows.pack(fill="x", padx=P(G.S3), pady=P(G.S3))
        for i, (key, w) in enumerate((("temperature", 10), ("top_p", 9), ("top_k", 8),
                                      ("min_p", 8), ("max_tokens", 10), ("seed", 12))):
            cell = tk.Frame(prows, bg=C.CARD)
            cell.grid(row=0, column=i, padx=(0, P(G.S2)))
            tk.Label(cell, text=key, bg=C.CARD, fg=C.TEXT3, font=F(11), anchor="w").pack(anchor="w")
            v = tk.StringVar()
            e = tk.Entry(cell, textvariable=v, bg=C.CARD, fg=C.TEXT, font=F(13),
                         relief="flat", bd=0, width=P(w))
            e.pack()
            self.chat_vars[key] = v
        tk.Label(self.params_frame, text=tr("chat.sampling"), bg=C.CARD, fg=C.TEXT3,
                 font=F(11), anchor="w").pack(fill="x", padx=P(G.S3), pady=(0, P(G.S3)))

        wrap = RCard(f)
        wrap.pack(fill="both", expand=True)
        self.chat_wrap = wrap
        self.chattext = tk.Text(wrap.inner, bg=C.CARD, fg=C.TEXT, font=F(15), relief="flat",
                                height=10, padx=P(4), pady=P(4), wrap="word", state="disabled",
                                spacing3=P(6))
        sb = ttk.Scrollbar(wrap.inner, orient="vertical", command=self.chattext.yview)
        self.chattext.configure(yscrollcommand=sb.set)
        self.chattext.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.chattext.tag_configure("u", foreground=C.BLUE, font=F(15, "bold"))
        self.chattext.tag_configure("a", foreground=C.TEXT)
        self.chattext.tag_configure("think", foreground=C.TEXT2, font=F(13))
        self.chattext.tag_configure("tool", foreground=C.TEAL, font=F(12, mono=True))
        self.chattext.tag_configure("err", foreground=C.RED)
        self.chattext.tag_configure("meta", foreground=C.TEXT3, font=F(11, mono=True))
        self.chattext.tag_configure("dim", foreground=C.TEXT3, font=F(13))
        if not self.chat_log:
            self.chattext.configure(state="normal")
            self.chattext.insert("end", tr("chat.empty"), "dim")
            self.chattext.configure(state="disabled")

        self.chat_stat = tk.Label(f, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w")
        self.chat_stat.pack(fill="x", pady=(P(G.S2), 0))

        bar = tk.Frame(f, bg=C.BG)
        bar.pack(fill="x", pady=(P(G.S2), 0))
        att = tk.Frame(f, bg=C.BG)
        att.pack(fill="x")
        self.attach_lbl = tk.Label(att, text="", bg=C.BG, fg=C.TEXT2, font=F(12), anchor="w")
        self.attach_lbl.pack(side="left", fill="x", expand=True)
        self.btn(att, tr("chat.clearAttach"), self.chat_clear_attach, "plain").pack(side="right")
        self.btn(att, tr("chat.attach"), self.chat_attach_files, "secondary").pack(
            side="right", padx=(0, P(G.S2)))
        box = RCard(bar, pad=12, fill=C.CARD, radius=14, outline=C.SEP2)
        box.pack(side="left", fill="x", expand=True, padx=(0, P(G.S3)))
        self.chat_in = tk.Text(box.inner, height=3, bg=C.CARD, fg=C.TEXT, font=F(15),
                               relief="flat", padx=0, pady=0, wrap="word")
        self.chat_in.pack(fill="both", expand=True)
        self.chat_in.bind("<Control-Return>", lambda e: self.chat_send())
        col = tk.Frame(bar, bg=C.BG)
        col.pack(side="right")
        self.b_send = Btn(col, tr("chat.send"), self.chat_send, kind="primary", h=38, padx=20,
                          font=F(15, "bold"))
        self.b_send.pack()
        tk.Label(col, text=tr("chat.hint"), bg=C.BG, fg=C.TEXT3, font=F(11)).pack(pady=(P(4), 0))

    def chat_toggle_params(self):
        if self.params_frame.winfo_ismapped():
            self.params_frame.pack_forget()
        else:
            self.params_frame.pack(fill="x", pady=(0, P(G.S2)), before=self.chat_wrap)

    def chat_export(self):
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(defaultextension=".md",
                                        filetypes=[("Markdown", "*.md")],
                                        initialfile="basalt-chat.md")
        if not p:
            return
        try:
            lines = ["# Basalt 对话", ""]
            for tag, text in self.chat_log:
                lines.append(("\n" if tag in ("u", "a") else "") + text.rstrip())
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            self.stline.configure(text=tr("chat.exported", p=p))
        except Exception as e:
            self.stline.configure(text=str(e))

    def chat_attach_files(self):
        from tkinter import filedialog
        paths = filedialog.askopenfiles(multiple=True, filetypes=[
            ("文本或图片", "*.txt *.md *.py *.json *.csv *.log *.png *.jpg *.jpeg *.gif *.webp"),
            ("所有文件", "*.*")])
        import base64
        for fh in paths:
            p = fh.name
            name = os.path.basename(p)
            try:
                if os.path.getsize(p) > 20 * 1024 * 1024:
                    self._chat_append("err", tr("chat.attachTooBig", n=name) + "\n")
                    continue
                if p.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                    ext = p.rsplit(".", 1)[-1].lower()
                    mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                    with open(p, "rb") as f:
                        data = base64.b64encode(f.read()).decode("ascii")
                    self.chat_attach.append({"name": name, "kind": "image", "mime": mime, "data": data})
                else:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        txt = f.read()
                    self.chat_attach.append({"name": name, "kind": "text", "text": txt})
            except Exception as e:
                self._chat_append("err", f"{name}: {e}\n")
        self._chat_attach_label()

    def chat_clear_attach(self):
        self.chat_attach = []
        self._chat_attach_label()

    def _chat_attach_label(self):
        if not hasattr(self, "attach_lbl"):
            return
        self.attach_lbl.configure(text=(" · ".join(a["name"] for a in self.chat_attach)
                                        if self.chat_attach else ""))

    def _chat_content(self, text):
        """把文本与附件合成 OpenAI 的 content（纯文本或 content 数组）。"""
        if not self.chat_attach:
            return text
        parts = []
        extra = ""
        for a in self.chat_attach:
            if a["kind"] == "text":
                extra += f"\n\n--- 附件：{a['name']} ---\n{a['text']}\n--- 附件结束 ---"
            else:
                parts.append({"type": "image_url",
                              "image_url": {"url": f"data:{a['mime']};base64,{a['data']}"}})
        if not parts:
            return text + extra
        parts.insert(0, {"type": "text", "text": text + extra})
        return parts

    def chat_new(self):
        self.chat_log = []
        self.chattext.configure(state="normal")
        self.chattext.delete("1.0", "end")
        self.chattext.insert("end", tr("chat.empty"), "dim")
        self.chattext.configure(state="disabled")
        self.chat_stat.configure(text="")

    def chat_stop(self):
        self.chat_abort.set()
        # 真正断开 HTTP 流，引擎才会释放推理；只置标志位不够。
        resp = self.chat_resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def _chat_sampling(self):
        body = {}
        for key, var in getattr(self, "chat_vars", {}).items():
            val = var.get().strip()
            if not val:
                continue
            try:
                body[key] = float(val) if key in ("temperature", "top_p", "min_p") else int(val)
            except ValueError:
                continue
        return body

    def chat_send(self):
        if self.chat_busy:
            return
        text = self.chat_in.get("1.0", "end").strip()
        if not text and not self.chat_attach:
            return
        if not text:
            text = tr("chat.attachOnly")
        content = self._chat_content(text)
        self.chat_in.delete("1.0", "end")
        self._chat_append("u", tr("chat.you") + "\n")
        self._chat_append("a", text + (f"  [{len(self.chat_attach)} 附件]" if self.chat_attach else "") + "\n\n")
        self._chat_append("u", tr("chat.model") + "\n")
        self.chat_attach = []
        self._chat_attach_label()
        self.chat_busy = True
        self.chat_abort.clear()
        self.b_send.set_enabled(False)
        threading.Thread(target=self._chat_run, args=(content,), daemon=True).start()

    def _chat_append(self, tag, text):
        if not text:
            return
        self.chat_log.append((tag, text))
        self.chattext.configure(state="normal")
        self.chattext.insert("end", text, tag)
        self.chattext.configure(state="disabled")
        self.chattext.see("end")

    def _chat_model(self):
        M = self.M or {}
        models = M.get("models") or []
        m = next((x for x in models if (x.get("status") or {}).get("value") == "loaded"
                  and not x.get("asleep")), None)
        return (m or {}).get("id") or (M.get("engine") or {}).get("model") or ""

    def _chat_run(self, content):
        salty = self.v_salty.get()
        msgs = ([{"role": "system", "content": SALTY_PROMPT}] if salty else []) + \
               [{"role": "user", "content": content}]
        rounds = 0
        usage = None
        t0 = time.time()
        ttft = None
        try:
            while True:
                body = {"model": self._chat_model(), "messages": msgs, "stream": True,
                        "temperature": 0.7,
                        "reasoning_effort": self.v_effort.get() if self.v_think.get() else "none"}
                body.update(self._chat_sampling())
                offer_tools = salty and rounds < SALTY_MAX_ROUNDS
                if offer_tools:
                    body["tools"] = SALTY_TOOLS
                    body["tool_choice"] = "auto"
                res = self._chat_stream(body)
                usage = res.get("usage") or usage
                if ttft is None and res.get("ttft") is not None:
                    ttft = res["ttft"]
                if self.chat_abort.is_set():
                    self.root.after(0, self._chat_append, "err", "\n" + tr("chat.stop"))
                    break
                calls = res.get("tool_calls") or []
                if not calls or not offer_tools:
                    break
                msgs.append({"role": "assistant", "content": res.get("content") or None,
                             "tool_calls": calls})
                for c in calls:
                    fn = (c.get("function") or {})
                    name = fn.get("name")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        args = None
                    if args is None:
                        out = "Error: the arguments were not valid JSON"
                    else:
                        try:
                            out = self._run_tool(name, args)
                        except Exception as e:
                            out = f"Error: {e}"
                            self.root.after(0, self._chat_append, "err",
                                            tr("chat.toolErr", e=e) + "\n")
                    msgs.append({"role": "tool", "tool_call_id": c.get("id"), "content": out})
                rounds += 1
                if rounds >= SALTY_MAX_ROUNDS:
                    self.root.after(0, self._chat_append, "dim", "\n" + tr("chat.budget") + "\n")
                    msgs.append({"role": "user", "content": SALTY_LAST_ROUND})
        except Exception as e:
            self.root.after(0, self._chat_append, "err", tr("chat.failed", e=e) + "\n")
        finally:
            meta = ""
            if usage:
                meta = f"\n\n[{usage.get('prompt_tokens','?')} in / {usage.get('completion_tokens','?')} out]"
            self.root.after(0, self._chat_append, "meta", meta + "\n")
            if usage:
                rate = usage.get("completion_tokens", 0) / max(time.time() - t0, 1e-6)
                self.root.after(0, lambda: self.chat_stat.configure(
                    text=tr("chat.stat", rate=num(rate, 1), n=usage.get("completion_tokens", 0),
                            ttft=num((ttft or 0) * 1000, 0))))
            self.chat_busy = False
            self.root.after(0, lambda: self.b_send.set_enabled(True))

    def _chat_stream(self, body):
        """一次流式请求；返回 {content, reasoning, tool_calls, usage, ttft}。"""
        req = urllib.request.Request(self.up.base + "/v1/chat/completions",
                                     data=json.dumps(body).encode("utf-8"), method="POST")
        req.add_header("Authorization", "Bearer " + self.up.key)
        req.add_header("Content-Type", "application/json")
        resp = self.up.opener.open(req, timeout=600)
        self.chat_resp = resp
        content, reasoning = "", ""
        calls = {}
        usage = None
        ttft = None
        think_open = False
        t0 = time.time()
        try:
            for raw in resp:
                if self.chat_abort.is_set():
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data: "):
                    continue
                pay = line[6:].strip()
                if pay == "[DONE]":
                    continue
                try:
                    d = json.loads(pay)
                except json.JSONDecodeError:
                    continue
                if d.get("usage"):
                    usage = d["usage"]
                ch = (d.get("choices") or [{}])[0]
                dl = ch.get("delta") or {}
                rc = dl.get("reasoning_content") or dl.get("reasoning") or ""
                if rc:
                    if not think_open:
                        self.root.after(0, self._chat_append, "think", tr("chat.thinking"))
                        think_open = True
                    self.root.after(0, self._chat_append, "think", rc)
                    reasoning += rc
                if dl.get("content"):
                    if ttft is None:
                        ttft = time.time() - t0
                    if think_open:
                        self.root.after(0, self._chat_append, "think", "\n\n")
                        think_open = False
                    self.root.after(0, self._chat_append, "a", dl["content"])
                    content += dl["content"]
                for tc in dl.get("tool_calls") or []:
                    i = tc.get("index", 0)
                    cur = calls.setdefault(i, {"id": None, "type": "function",
                                               "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        cur["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        cur["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        cur["function"]["arguments"] += fn["arguments"]
        finally:
            try:
                resp.close()
            except Exception:
                pass
            self.chat_resp = None
        return {"content": content, "reasoning": reasoning,
                "tool_calls": [calls[k] for k in sorted(calls)], "usage": usage, "ttft": ttft}

    def _run_tool(self, name, args):
        if name == "live_state":
            self.root.after(0, self._chat_append, "tool", tr("chat.toolState") + "\n")
            try:
                cfg = self.up.get_json("/api/salty/config", timeout=20)
            except Exception as e:
                cfg = {"error": str(e)}
            return salty_live_state(self.M, cfg, self.bench_last)
        if name == "search_docs":
            q = str(args.get("query") or "")
            self.root.after(0, self._chat_append, "tool", tr("chat.toolSearch", q=q) + "\n")
            j = self.up.get_json("/api/docs/search?q=" + urllib.parse.quote(q), timeout=25)
            res = j.get("results") or []
            if not res:
                return "No results."
            return "\n\n".join(f"{r.get('path')}#{r.get('heading')}\n{r.get('snippet')}" for r in res[:8])
        if name == "read_doc":
            p = str(args.get("path") or "")
            sec = args.get("section")
            self.root.after(0, self._chat_append, "tool", tr("chat.toolRead", p=p) + "\n")
            url = "/api/docs/read?path=" + urllib.parse.quote(p)
            if sec:
                url += "&section=" + urllib.parse.quote(str(sec))
            return self.up.get_json(url, timeout=25).get("content") or ""
        return f"Error: unknown tool {name}"

    # ---------- 基准页 ----------
    def _page_bench(self):
        f = self.pages["bench"]
        head = tk.Frame(f, bg=C.BG)
        head.pack(fill="x")
        tk.Label(head, text=tr("bench.title"), bg=C.BG, fg=C.TEXT, font=F(22, "bold")).pack(side="left")
        self.bench_btn = self.btn(head, tr("bench.run"), self.bench_toggle, "primary")
        self.bench_btn.pack(side="right")

        card = RCard(f)
        card.pack(fill="x", pady=(P(G.S3), 0))
        self.bench_info = tk.Label(card.inner, text="", bg=C.CARD, fg=C.TEXT2, font=F(13),
                                   justify="left", anchor="w")
        self.bench_info.pack(fill="x", pady=(0, P(G.S2)))
        tk.Label(card.inner, text=tr("bench.intro"), bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                 justify="left", wraplength=P(880)).pack(fill="x", pady=(0, P(G.S3)))

        rows = RCard(f)
        rows.pack(fill="x", pady=(P(G.S3), 0))
        self.bench_rows = {}
        for i, fid in enumerate(BENCH_ORDER):
            r = tk.Frame(rows.inner, bg=C.CARD)
            r.pack(fill="x", pady=P(G.S2))
            if i:
                tk.Frame(rows.inner, bg=C.SEP, height=1).pack(fill="x", before=r)
            tk.Label(r, text=tr("bench." + fid), bg=C.CARD, fg=C.TEXT, font=F(15, "bold"),
                     width=20, anchor="w").pack(side="left")
            val = tk.Label(r, text=tr("bench.pending"), bg=C.CARD, fg=C.TEXT3, font=F(15), anchor="w")
            val.pack(side="left")
            self.bench_rows[fid] = val
        self.bench_msg = tk.Label(f, text="", bg=C.BG, fg=C.TEXT2, font=F(13), anchor="w")
        self.bench_msg.pack(fill="x", pady=(P(G.S3), 0))
        self.bench_last_lbl = tk.Label(f, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w",
                                       justify="left")
        self.bench_last_lbl.pack(fill="x", pady=(P(G.S2), 0))

    def bench_toggle(self):
        if self.bench and self.bench.get("active"):
            self.bench["active"] = False
            if self.bench.get("ctl"):
                self.bench["ctl"].set()
            self.bench["msg"] = tr("bench.cancelled")
            for fid in BENCH_ORDER:
                self.bench["rows"][fid] = {"state": "pending"}
            self._bench_draw()
            return
        model = self._chat_model()
        if not model:
            self.bench = {"active": False, "rows": {}, "msg": tr("bench.noModel")}
            self._bench_draw()
            return
        live = (self.M or {}).get("live") or {}
        if live.get("state") in ("reading", "generating") or (live.get("queued") or 0) > 0:
            self.bench = {"active": False, "rows": {f: {"state": "pending"} for f in BENCH_ORDER},
                          "msg": tr("bench.waitIdle")}
            self._bench_draw()
            return
        self.bench = {"active": True, "ctl": threading.Event(),
                      "rows": {f: {"state": "pending"} for f in BENCH_ORDER}, "msg": ""}
        threading.Thread(target=self._bench_run, args=(model,), daemon=True).start()

    def _bench_run(self, model):
        me = self.bench
        results = {}
        try:
            for fid in BENCH_ORDER:
                if not me["active"] or me["ctl"].is_set():
                    return
                me["rows"][fid] = {"state": "running", "t0": time.time()}
                self.root.after(0, self._bench_draw)
                t0 = time.time()
                j = self.up.post_json("/v1/chat/completions", bench_body(fid, model, int(t0 * 1000)),
                                      timeout=900)
                T = bench_timings(j, (time.time() - t0) * 1000)
                if not T:
                    raise RuntimeError("empty response")
                r = bench_row(fid, T)
                me["rows"][fid] = {"state": "done", "r": r}
                results[fid] = r
        except Exception as e:
            if self.bench is not me:
                return
            me["active"] = False
            for fid in BENCH_ORDER:
                me["rows"][fid] = {"state": "pending"}
            me["msg"] = tr("bench.failed", msg=e)
            self.root.after(0, self._bench_draw)
            return
        me["active"] = False
        st = (self.M or {}).get("hardware_static") or {}
        eng = (self.M or {}).get("engine") or {}
        result = {"model": model,
                  "gpu": " + ".join((g.get("name") or "").replace("NVIDIA ", "").replace("GeForce ", "")
                                    for g in (st.get("gpus") or [])),
                  "cpu": (st.get("cpu_name") or "").split("(")[0].strip(),
                  "build": f"{eng.get('version')} · {eng.get('commit')}",
                  "rows": results, "at": time.time()}
        self.bench_last = result
        self._save({"bench": result})
        self.root.after(0, self._bench_draw)

    def _bench_draw(self):
        if not hasattr(self, "bench_rows"):
            return
        M = self.M or {}
        eng = M.get("engine") or {}
        st = M.get("hardware_static") or {}
        gpus = " + ".join((g.get("name") or "").replace("NVIDIA ", "").replace("GeForce ", "")
                          for g in (st.get("gpus") or []))
        self.bench_info.configure(text=f"{tr('bench.model')}: {eng.get('model') or '–'}"
                                       f"      {tr('bench.gpu')}: {gpus or '–'}")
        b = self.bench
        active = bool(b and b.get("active"))
        self.bench_btn.set_text(tr("bench.cancel") if active else
                                (tr("bench.again") if self.bench_last else tr("bench.run")))
        if b:
            for fid in BENCH_ORDER:
                s = b["rows"].get(fid) or {"state": "pending"}
                lbl = self.bench_rows[fid]
                if s["state"] == "running":
                    lbl.configure(text=f"{time.time() - s['t0']:.1f} s", fg=C.BLUE)
                elif s["state"] == "done" and s.get("r"):
                    r = s["r"]
                    txt = f"{num(r['tps'], 0 if fid == 'prefill' else 1)} tok/s"
                    extra = []
                    if r.get("acc") is not None:
                        extra.append(tr("bench.acc", v=num(r["acc"], 0)))
                    if r.get("len") is not None:
                        extra.append(tr("bench.len", v=num(r["len"], 2)))
                    if extra:
                        txt += "    " + " · ".join(extra)
                    lbl.configure(text=txt, fg=C.TEXT)
                else:
                    lbl.configure(text=tr("bench." + s["state"]), fg=C.TEXT3)
            self.bench_msg.configure(text=b.get("msg") or (tr("bench.measuring") if active else ""))
        else:
            for fid in BENCH_ORDER:
                self.bench_rows[fid].configure(text=tr("bench.pending"), fg=C.TEXT3)
            self.bench_msg.configure(text=tr("bench.noModel") if not eng.get("model") else "")
        if self.bench_last:
            last = self.bench_last
            parts = [f"{tr('bench.' + k)} {num(v.get('tps'), 0 if k == 'prefill' else 1)} tok/s"
                     for k, v in (last.get("rows") or {}).items()]
            self.bench_last_lbl.configure(
                text=tr("bench.last", t=time.strftime("%Y-%m-%d %H:%M", time.localtime(last.get("at", 0))))
                     + "\n" + " · ".join(parts))
            if any((v or {}).get("est") for v in (last.get("rows") or {}).values()):
                self.bench_last_lbl.configure(text=self.bench_last_lbl.cget("text") + "\n" + tr("bench.est"))
        else:
            self.bench_last_lbl.configure(text="")

    # ---------- 文档页 ----------
    def _page_docs(self):
        f = self.pages["docs"]
        top = tk.Frame(f, bg=C.BG)
        top.pack(fill="x", pady=(0, P(G.S3)))
        self.docs_in = self.field(top, placeholder=tr("docs.placeholder"))
        self.docs_in.pack(side="left", fill="x", expand=True, padx=(0, P(G.S2)))
        self.docs_in.entry.bind("<Return>", lambda e: self.docs_search())
        self.btn(top, tr("docs.search"), self.docs_search, "primary").pack(side="left")
        self.docs_stat = tk.Label(top, text="", bg=C.BG, fg=C.TEXT2, font=F(13))
        self.docs_stat.pack(side="left", padx=(P(G.S3), 0))

        body = tk.Frame(f, bg=C.BG)
        body.pack(fill="both", expand=True)
        left = RCard(body)
        left.pack(side="left", fill="y")
        self.docs_tv = ttk.Treeview(left.inner, columns=("doc", "head"), show="headings", height=16)
        self.docs_tv.heading("doc", text=tr("docs.th.doc"), anchor="w")
        self.docs_tv.heading("head", text=tr("docs.th.head"), anchor="w")
        self.docs_tv.column("doc", width=P(210), anchor="w", stretch=False)
        self.docs_tv.column("head", width=P(190), anchor="w", stretch=False)
        self._stripe(self.docs_tv)
        sb = ttk.Scrollbar(left.inner, orient="vertical", command=self.docs_tv.yview)
        self.docs_tv.configure(yscrollcommand=sb.set)
        self.docs_tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.docs_tv.bind("<<TreeviewSelect>>", self._docs_select)

        right = RCard(body)
        right.pack(side="left", fill="both", expand=True, padx=(P(G.S3), 0))
        self.docs_text_widget = tk.Text(right.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat",
                                        height=10, padx=P(4), pady=P(4), wrap="word",
                                        state="disabled", spacing3=P(4))
        sb2 = ttk.Scrollbar(right.inner, orient="vertical", command=self.docs_text_widget.yview)
        self.docs_text_widget.configure(yscrollcommand=sb2.set)
        self.docs_text_widget.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        if not self.docs_text:
            self.docs_text_widget.configure(state="normal")
            self.docs_text_widget.insert("end", tr("docs.pick"))
            self.docs_text_widget.configure(state="disabled")

    def docs_search(self):
        q = self.docs_in.entry.get().strip()
        if not q or q == tr("docs.placeholder"):
            return
        self.docs_stat.configure(text="…")
        threading.Thread(target=self._docs_run, args=(q,), daemon=True).start()

    def _docs_run(self, q):
        try:
            j = self.up.get_json("/api/docs/search?q=" + urllib.parse.quote(q), timeout=25)
            self.root.after(0, lambda: self._docs_set(j.get("results") or []))
        except Exception as e:
            self.root.after(0, lambda: self.docs_stat.configure(text=tr("docs.failed", e=e)))

    def _docs_set(self, res):
        self.docs_results = res
        self._docs_fill()
        self.docs_stat.configure(text=tr("docs.results", n=len(res)) if res else tr("docs.none"))

    def _docs_fill(self):
        for i in self.docs_tv.get_children():
            self.docs_tv.delete(i)
        for k, r in enumerate(self.docs_results):
            self.docs_tv.insert("", "end", iid=str(k), values=(r.get("path"), r.get("heading")))

    def _docs_select(self, _e=None):
        sel = self.docs_tv.selection()
        if not sel:
            return
        r = self.docs_results[int(sel[0])]
        threading.Thread(target=self._docs_read, args=(r,), daemon=True).start()

    def _docs_read(self, r):
        url = "/api/docs/read?path=" + urllib.parse.quote(r.get("path") or "")
        if r.get("heading"):
            url += "&section=" + urllib.parse.quote(r["heading"])
        try:
            j = self.up.get_json(url, timeout=25)
            text = j.get("content") or ""
        except Exception as e:
            text = tr("docs.failed", e=e)
        self.root.after(0, lambda: self._docs_show(text))

    def _docs_show(self, text):
        self.docs_text = text
        w = self.docs_text_widget
        w.configure(state="normal")
        w.delete("1.0", "end")
        w.insert("end", text)
        w.configure(state="disabled")

    # ---------- 工具页 ----------
    def _page_tools(self):
        f = self.pages["tools"]
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=C.BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-int(e.delta / 40), "units"))

        def section(title):
            box = RCard(inner)
            box.pack(fill="x", pady=(0, P(G.S3)))
            tk.Label(box.inner, text=title, bg=C.CARD, fg=C.TEXT, font=F(17, "bold"),
                     anchor="w").pack(fill="x", pady=(0, P(G.S2)))
            tk.Frame(box.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S3)))
            return box.inner

        # 分词 / 反分词
        s1 = section(tr("tools.tokenize") + " / " + tr("tools.detokenize"))
        tok_box = RCard(s1, pad=10, fill=C.CARD, radius=8, outline=C.SEP2)
        tok_box.pack(fill="x", pady=(0, P(G.S2)))
        self.tok_in = tk.Text(tok_box.inner, height=3, bg=C.CARD, fg=C.TEXT, font=F(13),
                              relief="flat", padx=0, pady=0, wrap="word")
        self.tok_in.pack(fill="both", expand=True)
        self.tok_in.insert("end", tr("tools.tokHint"))
        row = tk.Frame(s1, bg=C.CARD)
        row.pack(fill="x")
        self.btn(row, tr("tools.tokenize"), self.tools_tokenize, "primary").pack(side="left")
        self.tok_out = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT2, font=F(12, mono=True),
                                anchor="w", justify="left", wraplength=P(700))
        self.tok_out.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)
        row2 = tk.Frame(s1, bg=C.CARD)
        row2.pack(fill="x", pady=(P(G.S3), 0))
        self.detok_in = self.field(row2, placeholder=tr("tools.detokHint"))
        self.detok_in.pack(side="left", fill="x", expand=True, padx=(0, P(G.S2)))
        self.btn(row2, tr("tools.detokenize"), self.tools_detokenize).pack(side="left")
        self.detok_out = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                                  justify="left", wraplength=P(700))
        self.detok_out.pack(fill="x", pady=(P(G.S2), 0))

        # 端点查看
        s2 = section(tr("tools.endpoints"))
        row = tk.Frame(s2, bg=C.CARD)
        row.pack(fill="x")
        for p in ("/props", "/health", "/metrics", "/v1/models", "/api/salty/config"):
            self.btn(row, p, lambda path=p: self.tools_get(path)).pack(side="left", padx=(0, P(G.S2)))
        out_box = RCard(s2, pad=10, fill=C.CARD, radius=8, outline=C.SEP2)
        out_box.pack(fill="x", pady=(P(G.S3), 0))
        self.tool_text = tk.Text(out_box.inner, height=12, bg=C.CARD, fg=C.TEXT,
                                 font=F(12, mono=True), relief="flat", padx=0, pady=0,
                                 wrap="none", state="disabled")
        self.tool_text.pack(fill="both", expand=True)

        # 引擎操作
        s3 = section(tr("tools.engine"))
        row = tk.Frame(s3, bg=C.CARD)
        row.pack(fill="x")
        self.btn(row, tr("tools.wake"), self.tools_wake).pack(side="left", padx=(0, P(G.S2)))
        self.btn(row, tr("tools.resetTotals"), self.tools_reset, "danger").pack(side="left")
        row = tk.Frame(s3, bg=C.CARD)
        row.pack(fill="x", pady=(P(G.S3), 0))
        tk.Label(row, text=tr("tools.vram"), bg=C.CARD, fg=C.TEXT2, font=F(13)).pack(side="left")
        self.vram_in = self.field(row, width=110)
        self.vram_in.pack(side="left", padx=(P(G.S2), P(G.S2)))
        self.btn(row, tr("tools.apply"), self.tools_vram).pack(side="left")
        tk.Label(row, text=tr("tools.vramHint"), bg=C.CARD, fg=C.TEXT3, font=F(12)).pack(
            side="left", padx=(P(G.S3), 0))
        self.tool_msg = tk.Label(s3, text="", bg=C.CARD, fg=C.TEXT2, font=F(12), anchor="w")
        self.tool_msg.pack(fill="x", pady=(P(G.S2), 0))

        # 定价
        s4 = section(tr("tools.pricing"))
        row = tk.Frame(s4, bg=C.CARD)
        row.pack(fill="x")
        self.price_in = {}
        tt = (self.M or {}).get("totals") or {}
        for key, label, field in (("in", tr("tools.pIn"), "cost_input_per_million"),
                                  ("out", tr("tools.pOut"), "cost_output_per_million"),
                                  ("cw", tr("tools.pCw"), "cost_cache_write_per_million"),
                                  ("ch", tr("tools.pCh"), "cost_cache_hit_per_million")):
            tk.Label(row, text=label, bg=C.CARD, fg=C.TEXT2, font=F(13)).pack(side="left")
            e = self.field(row, width=84)
            e.pack(side="left", padx=(P(G.S1), P(G.S3)))
            v = tt.get(field)
            if isinstance(v, (int, float)):
                e.entry.insert(0, f"{v:g}")
            self.price_in[key] = (e.entry, field)
        self.btn(row, tr("tools.save"), self.tools_pricing, "primary").pack(side="left")

        # 模型
        s5 = section(tr("tools.models"))
        self.tools_models_box = tk.Frame(s5, bg=C.CARD)
        self.tools_models_box.pack(fill="x")
        self.models_sig = None
        self._tools_models()

        # 诊断
        s6 = section(tr("tools.diag"))
        row = tk.Frame(s6, bg=C.CARD)
        row.pack(fill="x")
        self.btn(row, tr("tools.diagBtn"), self.tools_diag, "secondary").pack(side="left")
        self.diag_msg = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT3, font=F(12), anchor="w")
        self.diag_msg.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)

    def tools_diag(self):
        """导出诊断信息：配置来源、连接状态、模型与槽位、最近日志。密钥只写「已设置/未设置」。"""
        M = self.M or {}
        eng = M.get("engine") or {}
        st = M.get("hardware_static") or {}
        gpus = ", ".join((g.get("name") or "?") for g in (st.get("gpus") or [])) or "–"
        models = ", ".join(f"{m.get('id')}({(m.get('status') or {}).get('value')})"
                           for m in (M.get("models") or [])) or "–"
        lines = [
            f"# Basalt 启动器诊断信息  {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"python={sys.version.split()[0]} platform={sys.platform} dpi_scale={S:.2f} "
            f"pillow={'yes' if HAVE_PIL else 'no'}",
            f"config_file={self.cfg_path or '(none)'}",
            f"upstream={self.settings.get('upstream')} (source={self.sources.get('upstream')})",
            f"api_key={'set' if self.settings.get('api_key') else 'not set'} "
            f"(source={self.sources.get('api_key')})",
            f"lang={LANG} slots_configured={self.slots} (source={self.sources.get('slots')})",
            f"engine_version={eng.get('version')} commit={eng.get('commit')} model={eng.get('model')}",
            f"engine_slots={eng.get('batch_slots')} context={eng.get('context')}/{eng.get('max_context')}",
            f"gpu={gpus}",
            f"models={models}",
            f"state_keys={','.join(sorted(M.keys()))}",
            f"connected={self.connected}",
            f"engine_cmd={self.engine_cmd or '(not configured)'} "
            f"(source={self.sources.get('engine_cmd')})",
            f"engine_cwd={self.engine_cwd or '(default)'}",
            f"engine_stop_cmd={self.engine_stop_cmd or '(terminate)'}",
            f"engine_proc={'alive pid=%s' % self.engine_proc.pid if self.engine_alive() else 'not running'} "
            f"state={self.engine_state}",
            f"fonts={_families()}",
            "",
            "## 最近日志",
        ]
        for it in self.logs[-60:]:
            lines.append(f"[{hms(it.get('t', 0))}] {it.get('lvl', '')} {it.get('src', '')} "
                         f"{it.get('msg', '')}")
        text = "\n".join(lines)
        path = os.path.join(os.path.dirname(self.cfg_path or CFG_USER), "basalt-diagnostics.txt")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            path = None
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception:
            pass
        if hasattr(self, "diag_msg"):
            self.diag_msg.configure(text=tr("tools.diagDone", p=path or "–"))

    def _tools_models(self):
        if not hasattr(self, "tools_models_box"):
            return
        models = (self.M or {}).get("models") or []
        sig = json.dumps([(m.get("id"), (m.get("status") or {}).get("value"), m.get("asleep"))
                          for m in models], ensure_ascii=False)
        if sig == self.models_sig:
            return
        self.models_sig = sig
        for w in self.tools_models_box.winfo_children():
            w.destroy()
        if not models:
            tk.Label(self.tools_models_box, text=tr("dlg.noModels"), bg=C.CARD, fg=C.TEXT3,
                     font=F(13)).pack(anchor="w", pady=P(6))
            return
        for m in models:
            r = tk.Frame(self.tools_models_box, bg=C.CARD)
            r.pack(fill="x", pady=P(4))
            st = (m.get("status") or {}).get("value")
            tk.Label(r, text=m.get("id") or "?", bg=C.CARD, fg=C.TEXT, font=F(14, "bold"),
                     width=26, anchor="w").pack(side="left")
            tk.Label(r, text=st + (" · " + tr("top.ready") if m.get("asleep") else ""),
                     bg=C.CARD, fg=C.TEXT2, font=F(13), width=14, anchor="w").pack(side="left")
            if st == "loaded":
                self.btn(r, tr("btn.unload"), lambda i=m.get("id"): self._post_model("v1/unload", i),
                         "danger").pack(side="right")
            else:
                self.btn(r, tr("btn.load"), lambda i=m.get("id"): self._post_model("v1/load", i),
                         "primary").pack(side="right")

    def _tool_set(self, text):
        self.tool_out = text
        self.tool_text.configure(state="normal")
        self.tool_text.delete("1.0", "end")
        self.tool_text.insert("end", text)
        self.tool_text.configure(state="disabled")

    def tools_get(self, path):
        def run():
            try:
                j = self.up.get_json(path, timeout=25)
                text = json.dumps(j, ensure_ascii=False, indent=1)
            except Exception as e:
                text = tr("tools.failed", e=e)
            self.root.after(0, lambda: self._tool_set(f"GET {path}\n\n{text}"))
        threading.Thread(target=run, daemon=True).start()

    def tools_tokenize(self):
        text = self.tok_in.get("1.0", "end").strip()
        if not text or text == tr("tools.tokHint"):
            return

        def run():
            try:
                j = self.up.post_json("/tokenize", {"content": text}, timeout=30)
                toks = j.get("tokens") or []
                out = f"{len(toks)} tokens: " + " ".join(str(t) for t in toks[:400])
            except Exception as e:
                out = tr("tools.failed", e=e)
            self.root.after(0, lambda: self.tok_out.configure(text=out))
        threading.Thread(target=run, daemon=True).start()

    def tools_detokenize(self):
        raw = self.detok_in.entry.get().strip()
        if not raw or raw == tr("tools.detokHint"):
            return
        try:
            toks = [int(x) for x in raw.replace(",", " ").split()]
        except ValueError:
            self.detok_out.configure(text=tr("tools.failed", e="bad token ids"))
            return

        def run():
            try:
                j = self.up.post_json("/detokenize", {"tokens": toks}, timeout=30)
                out = j.get("content") or ""
            except Exception as e:
                out = tr("tools.failed", e=e)
            self.root.after(0, lambda: self.detok_out.configure(text=out))
        threading.Thread(target=run, daemon=True).start()

    def tools_wake(self):
        self._tool_call("/wake", {}, "tools.wake")

    def tools_reset(self):
        if not mb.askyesno(tr("tools.resetTotals"), tr("tools.resetAsk")):
            return
        self._tool_call("/api/totals-reset", {}, "tools.resetTotals")

    def tools_vram(self):
        raw = self.vram_in.entry.get().strip()
        body = {}
        if raw:
            try:
                body["reserve_mib"] = int(raw)
            except ValueError:
                self.tool_msg.configure(text=tr("tools.failed", e="bad MiB"))
                return
            if not mb.askyesno(tr("tools.vram"), tr("tools.vramAsk")):
                return
        self._tool_call("/v1/vram", body, "tools.vram")

    def tools_pricing(self):
        body = {}
        for key, (e, field) in self.price_in.items():
            v = e.get().strip()
            if v == "":
                body[field] = None
            else:
                try:
                    body[field] = float(v)
                except ValueError:
                    self.tool_msg.configure(text=tr("tools.failed", e=field))
                    return
        self._tool_call("/api/pricing", body, "tools.pricing")

    def _tool_call(self, path, body, label):
        def run():
            try:
                j = self.up.post_json(path, body, timeout=60)
                msg = tr("tools.sent", p=path) + "  " + json.dumps(j, ensure_ascii=False)[:200]
            except Exception as e:
                msg = tr("tools.failed", e=e)
            self.root.after(0, lambda: self.tool_msg.configure(text=msg))
        threading.Thread(target=run, daemon=True).start()

    # ---------- 后台读取 ----------
    def _state_reader(self):
        while not self.stop.is_set():
            try:
                resp = self.up.stream("/api/state/stream", timeout=180)
                self.connected = True
                for raw in resp:
                    if self.stop.is_set():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data: "):
                        continue
                    try:
                        self.q.put(json.loads(line[6:]))
                    except json.JSONDecodeError:
                        pass
            except Exception:
                self.connected = False
                time.sleep(2)

    def _log_reader(self):
        last, inst = None, None
        while not self.stop.is_set():
            try:
                path = "/api/logs/stream" + ("" if last is None else
                                             f"?after={last}&instance={inst or ''}")
                resp = self.up.stream(path, timeout=180)
                for raw in resp:
                    if self.stop.is_set():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data: "):
                        continue
                    try:
                        d = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    if d.get("reset") or (inst is not None and inst != d.get("instance_id")):
                        self.lq.put(("reset", None))
                        last = None
                    inst = d.get("instance_id")
                    self.lq.put(("lines", d.get("lines") or []))
                    last = d.get("next")
            except Exception:
                time.sleep(2)

    def _watchdog(self):
        offline = not self.connected and self.M is None
        if offline:
            self.stline.configure(text=tr("top.unreachable", url=self.up.base))
            self._dot("err")
        self._sync_engine_btns()
        # 未运行提示条：只在状态变化时 pack/unpack，避免每 1.5 秒重排屏幕。
        # 导航已从 Seg 标签栏换成侧栏，提示条插在顶栏与 shell 之间。
        if offline != self.offline_shown and hasattr(self, "shell"):
            self.offline_shown = offline
            if offline:
                key = "banner.localOff" if self.local else "banner.off"
                self.offline_lbl.configure(text=tr(key))
                self.offline_bar.pack(fill="x", before=self.shell)
            else:
                self.offline_bar.pack_forget()
        self.root.after(1500, self._watchdog)

    def _pump(self):
        got = False
        try:
            while True:
                self.M = self.q.get_nowait()
                got = True
        except queue.Empty:
            pass
        try:
            while True:
                kind, val = self.lq.get_nowait()
                if kind == "reset":
                    self.logs = []
                else:
                    self.logs.extend(val)
                    if len(self.logs) > 4000:
                        self.logs = self.logs[-2500:]
        except queue.Empty:
            pass
        try:
            while True:
                m = self.mq.get_nowait()
                if "error" in m and "requests" not in m:
                    self.mon = []
                else:
                    self.mon = req_list(m)
                    self.mon_cap = m.get("capacity") or 0
        except queue.Empty:
            pass
        detail_changed = False
        try:
            while True:
                kind, rid, val = self.dq.get_nowait()
                if rid == self.mon_sel:
                    self.mon_detail = val if kind == "ok" else {"_err": val}
                    self.mon_detail_at = time.time()
                    detail_changed = True
        except queue.Empty:
            pass
        try:
            while True:
                self.lib_rows = self.lbq.get_nowait()
                self.lib_fetching = False
                self.lib_at = time.time()
                self._lib_fill()
        except queue.Empty:
            pass
        try:
            while True:
                kind, val = self.sq.get_nowait()
                if kind == "status":
                    self.S_status = None if "__error__" in val else val
                elif kind == "health":
                    self.S_health = None if "__error__" in val else val
                elif kind == "props":
                    self.P_data = None if "__error__" in val else val
        except queue.Empty:
            pass
        if self.tab == "chat" and self.P_data and not getattr(self, "chat_params_filled", False):
            params = ((self.P_data.get("default_generation_settings") or {}).get("params") or {})
            for key, v in self.chat_vars.items():
                if key in params and params[key] is not None:
                    v.set(str(params[key]))
            self.chat_params_filled = True

        if detail_changed and self.tab == "req" and self.req_view == "rec":
            self._mon_draw_detail()

        if got:
            self.redraw()
        if self.switching:
            self._check_switch()
        if self.tab == "models":
            self._models_draw()
        if self.tab == "svc":
            self._svc_refresh()
        if self.tab == "logs":
            self.draw_logs()
        elif self.tab == "req":
            if self.req_view == "rec":
                self._mon_draw_list()
                if (self.mon_sel and not self.mon_fetching
                        and (self.mon_detail is None or time.time() - self.mon_detail_at > 5)):
                    threading.Thread(target=self._mon_fetch, args=(self.mon_sel,),
                                     daemon=True).start()
            else:
                self.draw_req_metrics()
        elif self.tab == "bench":
            self._bench_draw()
        elif self.tab == "tools":
            self._tools_models()
        self.root.after(250, self._pump)

    # ---------- 动作 ----------
    def do_load(self):
        models = (self.M or {}).get("models") or []
        ids = [m.get("id") for m in models if (m.get("status") or {}).get("value") != "loaded"]
        if not ids:
            return
        if len(ids) == 1:
            self._post_model("v1/load", ids[0])
            return
        menu = tk.Menu(self.root, tearoff=0)
        for i in ids:
            menu.add_command(label=i, command=lambda x=i: self._post_model("v1/load", x))
        try:
            x = self.root.winfo_pointerx()
            y = self.root.winfo_pointery()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def do_unload(self):
        if not mb.askyesno(tr("dlg.unload"), tr("dlg.unloadAsk")):
            return
        models = (self.M or {}).get("models") or []
        m = next((x for x in models if (x.get("status") or {}).get("value") == "loaded"), None)
        self._post_model("v1/unload", (m or {}).get("id"))

    def _post_model(self, path, mid):
        threading.Thread(target=self._safe_post, args=(path, {"model": mid}), daemon=True).start()

    # ---------- 引擎进程（可选，仅当配置了 engine_cmd） ----------
    def engine_alive(self):
        p = self.engine_proc
        return bool(p and p.poll() is None)

    def engine_start(self):
        if not self.engine_cmd or self.engine_alive():
            return
        self._port_pid_cache = None
        self.engine_state = "starting"
        self._eng_log(tr("eng.starting", cmd=self.engine_cmd))
        try:
            popen_kw = dict(cwd=self.engine_cwd or None,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, text=True,
                            errors="replace", bufsize=1)
            cmd = self.engine_cmd
            if sys.platform == "win32":
                # .bat/.cmd 必须过 shell；其余情况拆成参数列表直接起进程，
                # 否则 terminate() 只会杀掉 cmd.exe，真正的引擎会变成孤儿进程。
                low = cmd.strip().lower()
                if low.endswith(".bat") or low.endswith(".cmd"):
                    self.engine_proc = subprocess.Popen(cmd, shell=True, **popen_kw)
                    self.engine_tree = True
                else:
                    self.engine_proc = subprocess.Popen(self._split_win(cmd), **popen_kw)
                    self.engine_tree = False
            else:
                import shlex
                self.engine_proc = subprocess.Popen(shlex.split(cmd), **popen_kw)
                self.engine_tree = False
        except Exception as e:
            self.engine_state = "failed"
            self._eng_log(tr("eng.startFailed", err=str(e)), "error")
            return
        self.engine_state = "running"
        threading.Thread(target=self._engine_reader, daemon=True).start()

    @staticmethod
    def _split_win(cmd):
        """Windows 下把命令行拆成参数列表（保留引号内的空格）。"""
        import shlex
        return [a.strip('"') for a in shlex.split(cmd, posix=False)]

    def _engine_reader(self):
        p = self.engine_proc
        try:
            for line in (p.stdout or []):
                if self.stop.is_set():
                    break
                line = line.rstrip("\n")
                if line:
                    self._eng_log(line)
        except Exception:
            pass
        code = p.wait()
        stopped = self.engine_state == "stopping"
        self.engine_state = "idle" if (code == 0 or stopped) else "failed"
        self._eng_log(tr("eng.exited", code=code),
                      "info" if (code == 0 or stopped) else "warn")

    def engine_stop(self):
        self._port_pid_cache = None
        if self.engine_stop_cmd:
            self._eng_log(tr("eng.stopping", cmd=self.engine_stop_cmd))
            threading.Thread(target=self._run_stop_cmd, daemon=True).start()
            return
        p = self.engine_proc
        if not p or p.poll() is not None:
            return
        self.engine_state = "stopping"
        self._eng_log(tr("eng.stoppingProc"))
        try:
            if sys.platform == "win32":
                # 连同子进程一起结束，避免引擎变成孤儿。
                # taskkill 输出是 OEM 代码页（中文系统是 GBK），不要解码，直接丢弃。
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                p.terminate()
        except Exception:
            pass

        def reap():
            try:
                p.wait(timeout=15)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            self.engine_state = "idle"
        threading.Thread(target=reap, daemon=True).start()

    def _run_stop_cmd(self):
        try:
            if sys.platform == "win32":
                r = subprocess.run(self.engine_stop_cmd, shell=True, capture_output=True,
                                   text=True, errors="replace")
            else:
                import shlex
                r = subprocess.run(shlex.split(self.engine_stop_cmd), capture_output=True,
                                   text=True, errors="replace")
            out = (r.stdout or "").strip()
            if out:
                self._eng_log(out)
            self._eng_log(tr("eng.stopDone", code=r.returncode),
                          "info" if r.returncode == 0 else "warn")
        except Exception as e:
            self._eng_log(tr("eng.stopFailed", err=str(e)), "error")
        self.engine_state = "idle"

    def _sync_engine_btns(self):
        # 引擎启停按钮已迁到「引擎」页（按需构建）；这里只同步已存在的实例。
        # 顶栏不再持有 b_eng_start/b_eng_stop，未打开引擎页时无需同步。
        start = getattr(self, "b_eng_start", None)
        stop = getattr(self, "b_eng_stop", None)
        if start is None and stop is None:
            return
        # 自动推导的命令也算可用（引擎页会显示推导结果）
        can_start = bool(self.engine_cmd or (getattr(self, "eng_exe", "")
                                             and self.eng_cfg_path))
        alive = self.engine_alive() or bool(
            (self.eng_port_pid() or {}).get("is_engine"))
        try:
            if start is not None:
                start.set_enabled(can_start and not alive)
            if stop is not None:
                stop.set_enabled(alive or bool(self.engine_stop_cmd))
        except Exception:
            pass

    def _safe_post(self, path, body=None):
        try:
            self.up.post(path, body or {})
        except urllib.error.HTTPError as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} failed: HTTP {e.code}"}]))
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} failed: {e}"}]))

    def open_console(self):
        webbrowser.open(self.up.base)

    # ---------- 渲染 ----------
    def redraw(self, force=False):
        now = time.time()
        if not force and now - self.last_draw < 0.5:
            return
        self.last_draw = now
        self.draw_top()
        if self.tab in ("ov", "slots", "hw"):
            # 先记下可见顶部的画布坐标，重绘后再按绝对位置还原。
            # 只保存比例的话，内容变高时视口会一点点往下漂。
            cv = getattr(self, "cv_" + self.tab)
            top = self._scroll_top(cv)
            {"ov": self.draw_ov, "slots": self.draw_slots, "hw": self.draw_hw}[self.tab]()
            self._scroll_restore(cv, top)

    def _scroll_top(self, cv):
        try:
            return float(cv.canvasy(0))
        except Exception:
            return 0.0

    def _scroll_restore(self, cv, top):
        try:
            parts = [float(v) for v in str(cv.cget("scrollregion")).split()]
            total = parts[3] if len(parts) == 4 else 0.0
            if total > 0:
                cv.yview_moveto(max(0.0, min(1.0, top / total)))
        except Exception:
            pass

    def draw_top(self):
        M = self.M
        if not M:
            return
        eng = M.get("engine") or {}
        live = M.get("live") or {}
        models = M.get("models") or []
        loaded = next((m for m in models if (m.get("status") or {}).get("value") == "loaded"), None)
        loading = next((m for m in models if (m.get("status") or {}).get("value") in ("loading", "starting")), None)
        state = live.get("state", "idle")
        busy = state in ("reading", "generating")
        self._dot("warn" if (loading or busy) else ("on" if loaded else "err"))
        word = tr("top.loading") if loading else (tr("top.ready") if loaded else tr("top.unloaded"))
        txt = word + " · " + (eng.get("model") or tr("top.nomodel"))
        if busy:
            txt += " · " + (tr("top.reading") if state == "reading" else tr("top.generating"))
        if live.get("queued"):
            txt += " · " + tr("top.queued", n=live["queued"])
        txt += f"   {self.up.base}"
        # Label 不会裁剪文字，长状态会压到右侧按钮；按可用宽度省略
        avail = self.stline.winfo_width()
        if avail > 40:
            txt = fit_text(txt, avail / S - 10, 13)
        self.stline.configure(text=txt)

    def _canvas_size(self, cv):
        cv.update_idletasks()
        # 用画布自身的物理宽度换算逻辑宽度：侧栏占掉一栏后，内容区比窗口窄，
        # 若按 root 宽度画，卡片会超出可视区被裁掉（右边的 Context / Prefill 就是这么丢的）。
        w = cv.winfo_width() / S
        if w < 400:
            w = (self.root.winfo_width() - (2 * G.PAGE + 12) * S) / S
        return max(w, 400), max(cv.winfo_height() / S, 300)

    # ---------- 概览 ----------
    def draw_ov(self):
        """概览：一级「运行状态」→ 二级「性能趋势 / 专家去向」→ 三级「引擎详情」。

        旧版把四个平级大卡片堆在一起，关键数字散落在标题下面的小字里。
        这里把“此刻引擎在做什么、有多快”收敛到顶部一条指标带，
        趋势和专家降为二级，参数与累计统一收进弱化的详情卡片。
        """
        cv = self.cv_ov
        W, H = self._canvas_size(cv)
        cv.delete("all")
        M = self.M or {}
        eng = M.get("engine") or {}
        live = M.get("live") or {}
        best = M.get("best") or {}
        reqs = req_list(M)
        r0 = reqs[0] if reqs else None
        tt = M.get("totals") or {}
        cv_ = M.get("conversation") or {}
        h = M.get("history") or {}
        dec_h = h.get("tok_s") or []
        pre_h = h.get("prefill_tok_s_mean") or []
        P_ = G.PAD

        # ---------------- 一级：运行状态 ----------------
        models = M.get("models") or []
        loaded = next((m for m in models
                       if (m.get("status") or {}).get("value") == "loaded"), None)
        loading = next((m for m in models
                        if (m.get("status") or {}).get("value") in ("loading", "starting")), None)
        state = live.get("state", "idle")
        busy = state in ("reading", "generating")
        if loading:
            s_txt, s_col = tr("top.loading"), C.ORANGE
        elif busy:
            s_txt = tr("top.reading") if state == "reading" else tr("top.generating")
            s_col = C.BLUE
        elif loaded:
            s_txt, s_col = tr("top.ready"), C.GREEN
        else:
            s_txt, s_col = tr("top.unloaded"), C.GRAY

        hero_h = 156
        card(cv, 0, 0, W, hero_h)
        chip(cv, P_, 16, s_txt, s_col, h=22)
        chip_w = tw(s_txt, 12, "bold") + 18
        mdl = eng.get("model") or tr("top.nomodel")
        addr = self.up.base
        room = W - 2 * P_ - chip_w - 12 - tw(addr, 12) - 18
        if room > 40:
            mdl = fit_text(mdl, room, 17)
        else:
            mdl = fit_text(mdl, W - 2 * P_ - chip_w - 12, 17)
        cv.create_text(P_ + chip_w + 12, 27, text=mdl, anchor="w",
                       font=F(17, "bold"), fill=C.TEXT)
        cv.create_text(W - P_, 27, text=addr, anchor="e", font=F(12), fill=C.TEXT3)
        cv.create_line(P_, 50, W - P_, 50, fill=C.SEP)

        sl = live.get("slots") or {}
        dec = live.get("tok_s") if (live.get("tok_s") or 0) > 0 else (
            r0.get("decode_tok_s") if r0 and (r0.get("decode_tok_s") or 0) > 0 else None)
        real = [x for x in reqs if x.get("prompt_ms", 0) > 0
                and (x.get("prompt_tokens") or 0) - (x.get("reused") or 0) >= 512]
        pre = live.get("prefill_tok_s_mean") if state_reading(live) else None
        if not pre and real:
            pre = (real[0]["prompt_tokens"] - (real[0].get("reused") or 0)) / (real[0]["prompt_ms"] / 1000)
        ctx_used, ctx_max = eng.get("context"), eng.get("max_context")
        ctx_pct = (ctx_used / ctx_max) if (ctx_used and ctx_max) else 0
        act = sl.get("active", eng.get("running", 0)) or 0
        tot = sl.get("total") or eng.get("batch_slots") or self.slots
        queued = live.get("queued") or 0
        bd = best.get("decode") or {}
        bsub = tr("ov.best", v=num(bd.get("tok_s"), 1), n=kt(bd.get("output_tokens"))) \
            if best.get("decode") else ""
        lsub = ""
        if r0 and r0.get("prompt_tokens"):
            lsub = tr("ov.last", n=kt(r0["prompt_tokens"]),
                      s=num((r0.get("prompt_ms") or 0) / 1000, 2),
                      p=round((r0.get("reused") or 0) / r0["prompt_tokens"] * 100))
        ssub = tr("top.queued", n=queued) if queued else tr("ov.v.slotsCfg", m=self.slots)

        cw = (W - 2 * P_) / 4
        metrics = (
            (tr("ov.decode"), num(dec, 1), "tok/s", bsub, C.BLUE, 34),
            (tr("ov.prefill"), num(pre, 0), "tok/s", lsub, C.TEXT, 28),
            (tr("ov.m.ctx"), kt(ctx_used), f"/ {kt(ctx_max)} tok" if ctx_max else "", "", C.TEXT, 28),
            (tr("ov.m.slots"), f"{act}/{tot}", "", ssub, C.TEXT, 28),
        )
        for i, (lbl, val, unit, sub, col, sz) in enumerate(metrics):
            cx = P_ + i * cw
            metric_cell(cv, cx, 68, lbl, val, unit,
                        fit_text(sub, cw - 14, 11) if sub else "", col, sz)
            if i < 3:
                cv.create_line(cx + cw - 8, 70, cx + cw - 8, 140, fill=C.SEP)
        if ctx_pct:
            meter(cv, P_ + 2 * cw, 128, cw - 22, ctx_pct,
                  C.BLUE if ctx_pct < 0.8 else C.ORANGE, 5)

        # ---------------- 二级：性能趋势 ----------------
        y = hero_h + G.GAP
        trend_h = 158
        y0 = card(cv, 0, y, W, trend_h, tr("ov.trend"), tr("ov.trendSub"))
        pw = (W - 2 * P_ - G.GAP) / 2
        panels = (
            (tr("ov.decode"), dec_h, C.BLUE, num(dec, 1)),
            (tr("ov.prefill"), pre_h, C.GREEN, num(pre, 0)),
        )
        for i, (lbl, dat, col, now) in enumerate(panels):
            px = P_ + i * (pw + G.GAP)
            round_rect(cv, px, y0, px + pw, y0 + 62, G.R_CTRL, C.BG)
            cv.create_text(px + 12, y0 + 12, text=lbl, anchor="w",
                           font=F(12, "bold"), fill=C.TEXT2)
            cv.create_text(px + pw - 12, y0 + 12, text=now, anchor="e",
                           font=F(13, "bold"), fill=col)
            sparkline(cv, px + 12, y0 + 24, pw - 24, 30, dat, col)

        # ---------------- 二级：专家去向 ----------------
        y += trend_h + G.GAP
        em = M.get("experts_map") or {}
        tier = em.get("tier") or []
        routed = em.get("routed") or []
        cols_n, rows_n = 32, 18
        has_map = len(tier) == cols_n * rows_n
        cell_h, cell_gap = 10, 2
        map_h = rows_n * (cell_h + cell_gap)
        expert_h = 76 + (66 + map_h if has_map else 46) + G.PAD

        resident = not eng.get("spill") and (eng.get("expert_slots") or 0) > 0 \
            and (eng.get("expert_slots") or 0) >= (eng.get("expert_total") or 0)
        v = peer = cpu = ssd = 0.0
        if resident:
            v = 1.0
        elif r0 and isinstance(r0.get("hit_rate"), (int, float)):
            p = r0.get("pcie_share") or 0
            s = (r0.get("ssd_share") or 0) if eng.get("spill") else 0
            v = r0["hit_rate"] * (1 - p)
            peer = p
            ssd = s
            cpu = max(0.0, (1 - r0["hit_rate"]) * (1 - p) - s)
        if resident:
            note = tr("ov.allResident", n=eng.get("expert_total"))
        elif eng.get("spill"):
            sp = eng["spill"]
            note = tr("ov.spill", a=sp.get("experts"), b=sp.get("total"), g=gib(sp.get("bytes")))
        else:
            note = None
        y0 = card(cv, 0, y, W, expert_h, tr("ov.experts"), tr("ov.expertsSub"), right=note)
        seg_bar(cv, P_, y0, W - 2 * P_, 10,
                [(v, C.GREEN), (peer, C.BLUE), (cpu, C.ORANGE), (ssd, C.RED)])
        legend(cv, P_, y0 + 32,
               [(f"{name} {num(val * 100, 0)}%", col)
                for name, val, col in ((tr("ov.tier.vram"), v, C.GREEN), (tr("ov.tier.peer"), peer, C.BLUE),
                                       (tr("ov.tier.ram"), cpu, C.ORANGE), (tr("ov.tier.ssd"), ssd, C.RED))])
        if has_map:
            total = em.get("total") or 0
            per = round(total / len(tier), 1) if total else 0
            mx = max(routed) if routed else 0
            cv.create_text(P_, y0 + 58, anchor="w", font=F(12), fill=C.TEXT3,
                           text=tr("ov.mapTitle" if mx > 0 else "ov.mapWeights", per=per))
            if mx <= 0:
                cv.create_text(W - P_, y0 + 58, anchor="e", font=F(12), fill=C.TEXT3,
                               text=tr("ov.mapNone"))
            cell_w = (W - 2 * P_) / cols_n
            ymap = y0 + 76
            for i in range(len(tier)):
                rr, cc = divmod(i, cols_n)
                base = TIER_COLOR.get(tier[i], C.GRAY)
                if mx > 0:
                    f = min(1.0, (routed[i] or 0) / mx)
                    col = mix("#FFFFFF", base, 0.25 + 0.75 * f)
                else:
                    col = mix("#FFFFFF", base, 0.45)
                x = P_ + cc * cell_w
                yy = ymap + rr * (cell_h + cell_gap)
                cv.create_rectangle(x, yy, x + cell_w - cell_gap, yy + cell_h,
                                    fill=col, outline="")

        # ---------------- 三级：引擎详情（参数 + 累计合并，弱化呈现） ----------------
        y += expert_h + G.GAP
        rows = [
            (tr("ov.k.model"), eng.get("model") or "–"),
            (tr("ov.k.version"), (eng.get("version") or "?") +
             (f" · {eng['commit']}" if eng.get("commit") else "")),
            (tr("ov.k.quant"), eng.get("quant") or "–"),
            (tr("ov.k.context"), f"{kt(eng.get('context'))} / {kt(eng.get('max_context'))} tok"),
            (tr("ov.k.slots"), tr("ov.v.slots",
                                  n=sl.get("total") or eng.get("batch_slots") or "?",
                                  a=sl.get("active", eng.get("running", 0)))
             + f" · {tr('ov.v.slotsCfg', m=self.slots)}"),
            (tr("ov.k.spec"), tr("ov.v.spec", n=eng.get("spec"), m=eng.get("mtp_max", 0))
             if eng.get("spec") else tr("ov.v.off")),
            (tr("ov.k.kv"), (eng.get("kv") or "?") +
             (" · " + tr("ov.v.resident") if eng.get("kv_resident") else "")),
            (tr("ov.k.expertCache"), tr("ov.v.cacheSlots", m=mib(eng.get("expert_cache_mib")),
                                        n=eng.get("expert_slots", 0))),
            (tr("ov.k.ramExperts"), mib(eng.get("ram_experts_mib"))),
            (tr("ov.k.spill"), (f"{eng['spill'].get('experts')}/{eng['spill'].get('total')} · "
                                f"{gib(eng['spill'].get('bytes'))}") if eng.get("spill") else tr("ov.v.none")),
            (tr("ov.k.vramFree"), mib(eng.get("vram_free_mib"))),
            (tr("ov.k.upstream"), self.up.base),
        ]
        trows = [
            (tr("ov.t.requests"), tt.get("requests", "–")),
            (tr("ov.t.prompt"), f"{kt(tt.get('prompt'))} tok" if tt.get("prompt") is not None else "–"),
            (tr("ov.t.reuse"), f"{round((tt.get('reused') or 0) / tt['prompt'] * 100)}%"
             if tt.get("prompt") else "–"),
            (tr("ov.t.cost"), f"${num(tt.get('cost_usd'), 4)}" if tt.get("cost_usd") is not None else "–"),
            (tr("ov.t.parked"), tr("ov.t.parkedV", n=cv_.get("parked", 0),
                                   m=f"{(cv_.get('bytes') or 0) / 1048576:.0f}")),
            (tr("ov.t.restored"), tr("ov.t.restoredV", n=cv_.get("restored", 0),
                                     ms=num(cv_.get("restored_ms"), 0))),
        ]
        cols = 3 if W > 820 else (2 if W > 600 else 1)
        rh = 26
        en = (len(rows) + cols - 1) // cols
        tn = (len(trows) + cols - 1) // cols
        det_h = 58 + 26 + en * rh + 24 + 26 + tn * rh + 16
        y0 = card(cv, 0, y, W, det_h, tr("ov.detail"))
        gw = (W - 2 * P_) / cols
        kwid = min(104, gw * 0.36)
        ry = group_head(cv, P_, y0, tr("ov.sec.runtime"))
        for i, (k, val_) in enumerate(rows):
            cx = P_ + (i % cols) * gw
            cy = ry + (i // cols) * rh
            kv(cv, cx, cy, k, fit_text(val_, gw - kwid - 10, 13), kw_=kwid)
            if (i // cols) < en - 1:
                cv.create_line(cx, cy + rh / 2, cx + gw - P_, cy + rh / 2, fill=C.SEP)
        sep_y = ry + en * rh + 4
        cv.create_line(P_, sep_y, W - P_, sep_y, fill=C.SEP)
        ry = group_head(cv, P_, sep_y + 8, tr("ov.sec.totals"))
        for i, (k, val_) in enumerate(trows):
            cx = P_ + (i % cols) * gw
            cy = ry + (i // cols) * rh
            kv(cv, cx, cy, k, fit_text(val_, gw - kwid - 10, 13), kw_=kwid)
            if (i // cols) < tn - 1:
                cv.create_line(cx, cy + rh / 2, cx + gw - P_, cy + rh / 2, fill=C.SEP)

        cv.configure(scrollregion=(0, 0, W, y + det_h + 4))

    # ---------- 槽位 ----------
    def draw_slots(self):
        cv = self.cv_slots
        W, H = self._canvas_size(cv)
        cv.delete("all")
        M = self.M or {}
        live = M.get("live") or {}
        eng = M.get("engine") or {}
        slots = M.get("slots") or []
        eng_total = (live.get("slots") or {}).get("total") or eng.get("batch_slots") or len(slots)
        want = max(self.slots, eng_total, len(slots))
        self._slots_note(eng_total)
        if want <= 0:
            cv.create_text(W / 2, 140, text=tr("slots.none"), font=F(15), fill=C.TEXT3)
            cv.configure(scrollregion=(0, 0, W, 280))
            return
        P_ = G.PAD
        KW = 110
        y = 0
        for i in range(want):
            s = slots[i] if i < len(slots) else None
            if s is None:
                # 配置的槽位比引擎实际多出来：画一张占位卡，说明它还没被引擎创建
                hh = 58 + 40 + G.PAD
                card(cv, 0, y, W, hh, tr("slots.slot", n=i))
                chip(cv, W - P_, y + 10, tr("slots.absent"), C.GRAY, anchor="e")
                cv.create_text(P_, y + 58 + 12, text=tr("slots.absentHint"), anchor="w",
                               font=F(13), fill=C.TEXT3)
                y += hh + G.GAP
                continue
            ap = s.get("accept_pos") or []
            busy = bool(s.get("is_processing"))
            hh = 58 + 116 + (78 if ap else 0) + G.PAD
            card(cv, 0, y, W, hh, tr("slots.slot", n=s.get("id")))
            y0 = y + 58

            rx = chip(cv, W - P_, y + 10, tr("slots.busy") if busy else tr("slots.idle"),
                      C.GREEN if busy else C.GRAY, anchor="e")
            if (s.get("tok_s") or 0) > 0:
                t = f"{num(s['tok_s'], 1)} tok/s"
                cv.create_text(rx - 12, y + 20, text=t, anchor="e", font=F(13, "bold"), fill=C.TEXT)
                rx -= 12 + tw(t, 13, "bold")
            if s.get("path"):
                cv.create_text(rx - 12, y + 20, text=str(s["path"]).replace("/v1/", ""),
                               anchor="e", font=F(12, mono=True), fill=C.BLUE)

            nctx = s.get("n_ctx") or 1
            used = s.get("ctx_used") or 0
            kv(cv, P_, y0 + 10, tr("slots.context"),
               f"{kt(used)} / {kt(nctx)} · {round(used / nctx * 100)}%", kw_=KW)
            meter(cv, P_, y0 + 24, W - 2 * P_, used / nctx, C.BLUE)

            hgt = s.get("hit") or {}
            v, p, c = hgt.get("vram") or 0, hgt.get("peer") or 0, hgt.get("cpu") or 0
            kv(cv, P_, y0 + 48, tr("slots.lookups"),
               f"{tr('ov.tier.vram')} {num(v * 100, 0)}% · {tr('ov.tier.peer')} {num(p * 100, 0)}%"
               f" · {tr('ov.tier.ram')} {num(c * 100, 0)}%"
               + (f" · {hgt['lookups_s']}/s" if hgt.get("lookups_s") else ""), kw_=KW)
            seg_bar(cv, P_, y0 + 62, W - 2 * P_, 8, [(v, C.GREEN), (p, C.BLUE), (c, C.ORANGE)])

            do, da = s.get("drafts_offered") or 0, s.get("drafts_accepted") or 0
            kv(cv, P_, y0 + 86, tr("slots.drafts"),
               f"{da} / {do}" + (f" · {tr('slots.accepted', p=round(da / do * 100))}" if do else "")
               + (f" · {tr('slots.avgWindow', n=num(s['draft_len'], 1))}" if s.get("draft_len") else ""),
               kw_=KW)
            kv(cv, P_, y0 + 112, tr("slots.output"),
               f"{kt(s.get('generated'))} tok"
               + (f" · {tr('slots.ttft', n=num(s['ttft_s'], 2))}" if s.get("ttft_s") is not None else "")
               + (f" · {tr('slots.read', n=num(s['prompt_ms'], 0))}" if s.get("prompt_ms") is not None else ""),
               kw_=KW)

            if ap:
                cv.create_text(P_, y0 + 142, text=tr("slots.accept"), anchor="w", font=F(13),
                               fill=C.TEXT2)
                bw, bgap, base_y = 40, 8, y0 + 196
                for j, a in enumerate(ap):
                    bh = 34 * min(max(a, 0), 1)
                    x = P_ + KW + j * (bw + bgap)
                    if bh >= 6:
                        round_rect(cv, x, base_y - bh, x + bw, base_y, 4, C.TEAL)
                    else:
                        cv.create_rectangle(x, base_y - max(bh, 1), x + bw, base_y,
                                            fill=C.TEAL, outline="")
                    cv.create_text(x + bw / 2, base_y + 10, text=str(j + 1), font=F(11),
                                   fill=C.TEXT3)
                    if a > 0:
                        cv.create_text(x + bw / 2, base_y - bh - 9, text=f"{round(a * 100)}",
                                       font=F(11), fill=C.TEXT2)
            y += hh + G.GAP
        cv.configure(scrollregion=(0, 0, W, y - G.GAP + 4))

    # ---------- 硬件 ----------
    def draw_hw(self):
        cv = self.cv_hw
        W, H = self._canvas_size(cv)
        cv.delete("all")
        M = self.M or {}
        hw = M.get("hardware") or {}
        st = M.get("hardware_static") or {}
        eng = M.get("engine") or {}
        gpus = hw.get("gpus") or []
        names = [g.get("name") for g in (st.get("gpus") or [])]
        ghist = (M.get("history") or {}).get("gpus") or []
        P_ = G.PAD
        HG = 296
        y = 0
        for i, g in enumerate(gpus):
            used, tot = g.get("mem_used") or 0, g.get("mem_total") or 1
            title = names[i] if i < len(names) and names[i] else f"GPU {g.get('index')}"
            right = (f"{g.get('temp')}°C · {num(g.get('power'), 0)}/{num(g.get('power_limit'), 0)} W"
                     f" · SM {g.get('sm_clock')} MHz")
            card(cv, 0, y, W, HG, title, right=right)
            y0 = y + 58

            span = max(120, min(160, W * 0.1))
            metrics = [(tr("hw.vram"), used / tot, gib(used) + " / " + gib(tot), C.GREEN),
                       (tr("hw.util"), (g.get("util") or 0) / 100, f"{g.get('util')}%", C.BLUE),
                       (tr("hw.temp"), (g.get("temp") or 0) / 100, f"{g.get('temp')}°C", C.ORANGE)]
            for j, (name, frac, val, col) in enumerate(metrics):
                cx = P_ + 50 + j * span
                ring(cv, cx, y0 + 52, 42, frac, col)
                cv.create_text(cx, y0 + 52, text=num(frac * 100, 0) + "%", font=F(17, "bold"),
                               fill=C.TEXT)
                cv.create_text(cx, y0 + 112, text=name, font=F(12), fill=C.TEXT2)
                cv.create_text(cx, y0 + 130, text=val, font=F(11), fill=C.TEXT3)

            rx = P_ + 50 + 3 * span + 28
            rw = W - P_ - rx
            vp = g.get("vram_parts") or {}
            cv.create_text(rx, y0 + 10, text=tr("hw.vramParts"), anchor="w", font=F(13, "bold"),
                           fill=C.TEXT)
            seg_bar(cv, rx, y0 + 26, rw, 10,
                    [((vp.get("experts") or 0) / tot, C.GREEN), ((vp.get("kv") or 0) / tot, C.BLUE),
                     ((vp.get("other") or 0) / tot, C.GRAY)])
            legend(cv, rx, y0 + 52,
                   [(f"{name} {gib(val)}", col)
                    for name, val, col in ((tr("hw.experts"), vp.get("experts"), C.GREEN),
                                           (tr("hw.kv"), vp.get("kv"), C.BLUE),
                                           (tr("hw.other"), vp.get("other"), C.GRAY))])
            cv.create_text(rx, y0 + 80, anchor="w", font=F(12), fill=C.TEXT2,
                           text=tr("hw.pcie", g=g.get("pcie_gen"), gm=g.get("pcie_gen_max"),
                                   w=g.get("pcie_width"), r=num(g.get("pcie_rx_mb"), 0),
                                   t=num(g.get("pcie_tx_mb"), 0)))
            if g.get("throttle"):
                cv.create_text(rx, y0 + 100, text=tr("hw.throttle", v=g["throttle"]), anchor="w",
                               font=F(12, "bold"), fill=C.ORANGE)
            if g.get("h2d_gbps"):
                cv.create_text(rx, y0 + 120, text=tr("hw.h2d", v=num(g.get("h2d_gbps"), 1)),
                               anchor="w", font=F(12), fill=C.TEXT2)

            hist = next((x for x in ghist if x.get("index") == g.get("index")), None)
            if hist and hist.get("util"):
                cv.create_text(P_, y0 + 152, text=tr("hw.util60"), anchor="w", font=F(12),
                               fill=C.TEXT3)
                sparkline(cv, P_, y0 + 164, W - 2 * P_, 38, hist["util"], C.BLUE, ymax=100)
            y += HG + G.GAP

        if not gpus:
            cv.create_text(W / 2, 100, text=tr("hw.noGpu"), font=F(15), fill=C.TEXT3)
            y = 140

        H2 = 76 + 136 + G.PAD
        card(cv, 0, y, W, H2, tr("hw.cpuRam"),
             f"{st.get('cpu_name') or ''} · {st.get('cores')} / {st.get('threads')}"
             f" · {st.get('driver')} · CUDA {st.get('cuda')}")
        y0 = y + 76
        ring(cv, P_ + 50, y0 + 52, 40, (hw.get("cpu") or 0) / 100, C.PURPLE)
        cv.create_text(P_ + 50, y0 + 52, text=num(hw.get("cpu"), 0) + "%", font=F(17, "bold"),
                       fill=C.TEXT)
        cv.create_text(P_ + 50, y0 + 112, text=tr("hw.cpu"), font=F(12), fill=C.TEXT2)

        ru, rt = hw.get("ram_used") or 0, hw.get("ram_total") or 1
        cx = P_ + 50 + 160
        ring(cv, cx, y0 + 52, 40, ru / rt, C.TEAL)
        cv.create_text(cx, y0 + 52, text=num(ru / rt * 100, 0) + "%", font=F(17, "bold"), fill=C.TEXT)
        cv.create_text(cx, y0 + 112, text=tr("hw.ram") + gib(ru) + " / " + gib(rt),
                       font=F(12), fill=C.TEXT2)

        dx = cx + 110
        dw = W - P_ - dx
        cv.create_text(dx, y0 + 10, anchor="w", font=F(13, "bold"), fill=C.TEXT,
                       text=tr("hw.disk", v=num(hw.get("disk_read_mb"), 1),
                               f=mib(eng.get("vram_free_mib"))))
        bars(cv, dx, y0 + 30, dw, 70, hw.get("disk_hist") or [], C.ORANGE)
        cv.create_text(dx, y0 + 112, text=tr("hw.disk60"), anchor="w", font=F(11), fill=C.TEXT3)
        cv.configure(scrollregion=(0, 0, W, y + H2 + 4))

    def on_close(self):
        self.stop.set()
        self.chat_abort.set()
        self.root.destroy()


# ---------------------------------------------------------------- 入口
def main():
    global S, LANG
    ap = argparse.ArgumentParser(description="Basalt 启动器（原生窗口）")
    ap.add_argument("--upstream", default=None, help="引擎地址，例如 http://127.0.0.1:8080")
    ap.add_argument("--api-key", default=None, help="引擎 API Key（引擎开启鉴权时需要）")
    ap.add_argument("--lang", choices=("zh", "en"), default=None, help="界面语言")
    ap.add_argument("--slots", default=None, help=f"期望的并发槽位数 {SLOTS_MIN}-{SLOTS_MAX}")
    ap.add_argument("--config", default=None, help="指定配置文件路径")
    ap.add_argument("--tab", choices=TAB_KEYS_ALL, default=None, help="启动后直接打开的标签页")
    args = ap.parse_args()

    settings, sources = resolve_settings(vars(args), args.config)
    LANG = settings["lang"]

    up = Upstream(settings["upstream"], settings["api_key"])
    try:
        root = tk.Tk()
    except tk.TclError as e:
        # 最常见于无图形界面的服务器：没有 DISPLAY / 没有装 tkinter
        msg = (f"无法创建图形窗口：{e}\n\n"
               "这个启动器是桌面窗口程序，需要图形环境。\n"
               "· Windows / macOS：直接运行即可\n"
               "· Linux 桌面：确认已安装 tkinter（Debian/Ubuntu: sudo apt install python3-tk）\n"
               "· 无显示器的服务器：用 ssh -X 转发，或 Xvfb + VNC；\n"
               "  也可以把启动器装在自己的电脑上，用 --upstream 指向服务器上的引擎。\n")
        sys.stderr.write(msg)
        raise SystemExit(1)
    try:
        dpi = float(root.winfo_fpixels("1i"))
        S = max(1.0, dpi / 96.0)
    except tk.TclError:
        S = 1.0
    # 窗口图标：打包后放在 _MEIPASS，源码运行时在脚本同目录
    try:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(base, "basalt.ico")
        if os.path.exists(ico):
            root.iconbitmap(default=ico)
    except Exception:
        pass
    App(root, up, args.tab, settings, sources)
    root.mainloop()


if __name__ == "__main__":
    main()
