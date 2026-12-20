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
import base64
import ctypes
import ctypes.wintypes as wintypes
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess

# Windows 下起子进程一律不带控制台窗口：taskkill / shell 命令否则会闪一个黑框
# （用户点「停止引擎」时看到的那个）。
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

# 工具后端（引擎版本 / 自检 / 分层规划 / 模型解析 / 榜单），纯标准库模块，
# 随 gui.py 同目录发布；打包时由 spec 的 pathex 带上。
try:
    import toolkit as _tk_backend
except Exception:                     # 源码目录不在 sys.path 时兜底
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import toolkit as _tk_backend

# 单实例守卫（命名互斥量）。同样随 gui.py 同目录发布、由 spec 的 pathex 带入。
# 缺失时退回「允许多开」，不影响正常使用。
try:
    import single_instance
except Exception:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import single_instance
    except Exception:
        single_instance = None


def tk_plan(model_path, opts=None):
    """planner 入口：给 gui.py 用（延迟到调用时再解析，便于测试时替换）。"""
    return _tk_backend.plan(model_path, opts)


# 版本号的唯一来源。
# basalt-gui.spec 会从这个变量读出来注入 exe 的文件属性（右键 → 属性 → 详细信息），
# 界面顶栏也显示它。改版本只改这一处，别在别处再写死一个字符串。
APP_VERSION = "1.3.6"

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
# 后台→主线程回调队列：一次最多抽这么多条。条目里可能含「后台刚算完、要交主
# 线程的概览绘制帧」（那一刻画布还没重建，约 1.5ms 铺置），一帧几千个 item 都
# 是随后 _ov_pump 分帧贴的，不占这个数；这里只是防止某一轮把主线程拖住。
_DRAIN_BATCH = 256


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
UI_SCALE = 1.0   # 用户在设置里选的额外放大倍数（1.0 = 跟随系统）


def _fmt_gib(nbytes):
    """字节 → 给人看的下载量（GiB / MiB）。"""
    try:
        n = float(nbytes or 0)
    except Exception:
        return "0 MiB"
    if n >= 1073741824.0:
        return "%.2f GiB" % (n / 1073741824.0)
    if n >= 1048576.0:
        return "%.0f MiB" % (n / 1048576.0)
    return "%.0f KiB" % (n / 1024.0)


def _fmt_speed(bps):
    """字节/秒 → 「x.x MB/s」。"""
    try:
        v = float(bps or 0)
    except Exception:
        return "0 MB/s"
    if v >= 1048576.0:
        return "%.1f MB/s" % (v / 1048576.0)
    return "%.0f KB/s" % (v / 1024.0)


def _fmt_eta(sec):
    """剩余秒数 → 人话；0 / <1 秒显示「即将完成」。"""
    try:
        s = float(sec or 0)
    except Exception:
        s = 0.0
    if s <= 0.5:
        return "即将完成" if LANG == "zh" else "almost done"
    if s < 60:
        return "%d 秒" % round(s) if LANG == "zh" else "%ds" % round(s)
    if s < 3600:
        m, ss = divmod(round(s), 60)
        return ("%d 分 %d 秒" % (m, ss)) if LANG == "zh" else ("%dm %ds" % (m, ss))
    h, r = divmod(round(s), 3600)
    return ("%d 小时 %d 分" % (h, r // 60)) if LANG == "zh" else ("%dh %dm" % (h, r // 60))


def P(v):
    """逻辑像素 → 物理像素整数。"""
    return int(round(v * S))


def _dpi_of_window(hwnd):
    """窗口当前所在显示器的 DPI。取不到返回 96。

    进程声明了 Per-Monitor DPI Aware 后，winfo_fpixels("1i") 只反映**主屏**，
    窗口拖到另一块屏上不会变；而 16 寸 2K 这类高密度屏往往就是副屏。
    GetDpiForWindow（Win10 1607+）按窗口实际所在的显示器给值，才是准的。
    """
    try:
        u32 = ctypes.windll.user32
        u32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
        u32.GetDpiForWindow.restype = ctypes.c_uint
        d = int(u32.GetDpiForWindow(hwnd) or 0)
        if d > 0:
            return d
    except Exception:
        pass
    return 96


def apply_ui_scale(root, extra=1.0):
    """按"窗口所在显示器的 DPI × 用户放大倍数"重算 S 与 Tk 字号缩放。

    字体走的是 pt（见 F()），pt → px 由 tk scaling 决定；几何走 P() = v × S。
    两者必须同步：scaling = dpi/72、S = dpi/96 时，13px 的字正好画成 13×S 物理像素，
    版式才不会"字大了框没大"或反过来。extra 是用户在设置里选的额外倍数。
    """
    global S, UI_SCALE
    UI_SCALE = float(extra or 1.0)
    try:
        hwnd = ctypes.windll.user32.GetAncestor(root.winfo_id(), 2)
        dpi = _dpi_of_window(hwnd)
    except Exception:
        dpi = 96
    if dpi <= 0:
        dpi = 96
    S = max(0.75, (dpi / 96.0) * UI_SCALE)
    try:
        # 让 pt 字号与 S 同比例：13px 设计字号 → 13×S 物理像素
        root.tk.call("tk", "scaling", (dpi / 72.0) * UI_SCALE)
    except Exception:
        pass
    return S


# 滚动容器内层相对画布右侧留出的空隙（逻辑像素）。
# 8 够让卡片右边框、按钮右缘完整可见，又不会明显浪费横向空间。
_SCROLL_GUTTER = 8

# 各页面滚动容器的画布 → 页面 key。滚轮事件用「从指针下的控件一路往上找
# *同页* 的滚动容器」来定位（`_wheel_for`），这样卡片、标签、按钮上滚动都能生效。
_SCROLL_PARENT = {}


# ---------------------------------------------------------------- 配置
# 优先级：命令行 > 环境变量 > 配置文件 > 内置默认。
# 配置文件按顺序查找：数据目录（数据目录/basalt-launcher.json）→ 旧版 exe 同目录/上一级的 basalt-launcher.json → ~/.basalt-launcher.json
# 仓库里只放 config.example.json；真实配置（含密钥）不要提交。
#
# 数据目录（DATA_DIR）见 toolkit.data_dir()：exe 旁边的 basalt-launcher-data\（不可写时
# 退回 <用户目录>\.basalt-launcher-data\）。启动器自己的状态都放这里，旧版散在用户目录的
# ~/.basalt-launcher.json / .basalt-prices.json / .basalt-usage-daily.json 启动时迁移过来。
if getattr(sys, "frozen", False):
    _EXE_DIR = os.path.dirname(sys.executable)
    APP_HOME = _EXE_DIR
    _CFG_DIRS = [_EXE_DIR, os.path.dirname(_EXE_DIR)]
else:
    APP_HOME = os.path.dirname(os.path.abspath(__file__))
    _CFG_DIRS = [APP_HOME]
DATA_DIR = str(_tk_backend.data_dir())
CFG_CANDIDATES = [os.path.join(DATA_DIR, "basalt-launcher.json")] + \
                 [os.path.join(d, "basalt-launcher.json") for d in _CFG_DIRS]
CFG_LOCAL = CFG_CANDIDATES[0]
CFG_USER = os.path.join(os.path.expanduser("~"), ".basalt-launcher.json")
# 旧版散落文件的来源目录（~）。设了 BASALT_LEGACY_HOME 时改读它 —— 测试/便携
# 部署用，避免迁移逻辑碰到真实用户目录；默认就是当前用户主目录。
LEGACY_HOME = (os.environ.get("BASALT_LEGACY_HOME", "").strip()
               or os.path.expanduser("~"))

DEFAULTS = {
    "upstream": "http://127.0.0.1:8080",   # 引擎地址，本机默认端口 8080
    "api_key": "",                          # 引擎若开启鉴权才需要
    # 界面语言。默认英文：本软件随引擎发布，使用者不限语种，
    # 首次打开给英文更通用；中文可在顶栏切换，选择会写回配置。
    "lang": "en",
    "slots": 3,                             # 期望的并发槽位数（引擎 --max-running）
    "models": [],                           # 手工补充的模型 ID（引擎 /v1/models 之外的）
    "bench": None,                          # 上次基准结果
    # 引擎启停（可选）。只有引擎和启动器跑在同一台机器时才有意义；
    # 留空则启动器只做客户端，不碰引擎进程。
    "engine_cmd": "",                       # 启动引擎的命令，例如 bash /opt/basalt/start.sh
    "engine_cwd": "",                       # 命令的工作目录，留空用当前目录
    # 「引擎版本」卡里切换到的那个引擎根目录（含 bin\ 与 .venv\）。
    # 必须列在 DEFAULTS 里：resolve_settings 是按 DEFAULTS 的键逐项从配置文件里
    # 取的，没列在这里的键会被静默丢掉 —— 于是切换写入 engine_dir 后，启动时
    # settings 里永远拿不到它，切换等于没切（实测踩过）。
    "engine_dir": "",
    "engine_stop_cmd": "",                  # 停止命令；留空则直接结束启动器拉起的进程
    "engine_config": "",                    # basalt_config.json 路径；留空则自动探测
    "models_dir": "",                       # 模型文件目录；留空则扫配置同目录与 models/
    "watchdog_stop_cmd": "",                # 停掉自动拉起引擎的守护脚本（改配置重启前必须先停）
    "watchdog_start_cmd": "",               # 恢复守护脚本
    # 点窗口 × 时的行为。ask = 每次询问（默认）；exit = 退出并停掉本程序启动的引擎；
    # hide = 只隐藏窗口，引擎继续在后台跑。用户勾过"不再提示"后写这里。
    "close_action": "ask",
    # ---- 设置页（外观 / 窗口与启动）----
    "theme": "light",                 # light | dark
    # 界面缩放倍数。1.0 = 完全跟随系统 DPI；>1 额外放大（高密度屏上系统
    # 缩放设为 100% 时字会偏小，可在这里补回来）。
    "ui_scale": 1.0,
    "autostart": False,               # 开机自启（写入 HKCU Run）
    "auto_model": "",                 # 开机自启后自动运行的模型（别名），留空不自动
    # ---- 启动器自更新（未发版改动）----
    # 启动时检查一次 GitHub Releases 有没有新版启动器（结果缓存一天，不频繁联网）。
    "auto_check_update": True,
    # 用户在更新对话框里点过「忽略此版本」的版本号（例如 下一版号 ），该版本不再提示，
    # 但设置页「检查更新」手动检查仍会报出来。
    "skip_version": "",
    # 已下载好的新版本临时文件路径 + 对应版本号（重启后提示"可直接重启更新"）
    "pending_update": "",
    "pending_version": "",
}
ENV_KEYS = {
    "ui_scale": "BASALT_UI_SCALE",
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
def _autostart_apply(on, exe=None):
    """开机自启：写当前用户注册表 Run 键（HKCU，不需要管理员）。"""
    try:
        import winreg
        exe = exe or sys.executable
        if getattr(sys, "frozen", False):
            cmd = '"%s"' % exe
        else:
            cmd = '"%s" "%s"' % (exe, os.path.abspath(sys.argv[0]))
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_SET_VALUE)
        try:
            if on:
                winreg.SetValueEx(key, "BasaltLauncher", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "BasaltLauncher")
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


def _autostart_get():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_READ)
        try:
            v, _t = winreg.QueryValueEx(key, "BasaltLauncher")
            return bool(v)
        finally:
            winreg.CloseKey(key)
    except Exception:
        return False


SLOTS_MIN, SLOTS_MAX = 1, 64                # 引擎 --max-running 的取值范围

LANG = "en"
_CFG = {}                                   # 当前生效的配置文件内容
_CFG_PATH = None                            # 实际读到的配置文件路径


def load_cfg(path=None):
    """读配置文件，返回 (内容, 路径)。找不到或损坏时返回 ({}, None)。

    多份候选时按重要字段打分，取最完整的那份，而不是"先遇到就用"。
    原因：exe 可能把一个只含 {"slots":3} 的残缺文件留在 ~ 下，
    先命中的话 upstream/api_key 全丢，界面会恒报"无法连接"。
    """
    cands = [path] if path else (CFG_CANDIDATES + [CFG_USER, os.path.join(LEGACY_HOME, ".basalt-launcher.json")])
    best, best_path, best_score = {}, None, -1
    for p in cands:
        if not p or not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        score = sum(1 for k in ("upstream", "api_key", "engine_cwd", "engine_config")
                    if d.get(k) not in (None, ""))
        if score > best_score:
            best, best_path, best_score = d, p, score
    return best, best_path


def _migrate_legacy_data():
    """把旧版散在 %USERPROFILE% 下的状态迁进数据目录（只做一次，不丢数据）。

    · ~/.basalt-launcher.json     → 数据目录/basalt-launcher.json（数据目录没有时写一份）
    · ~/.basalt-prices.json       → 数据目录/basalt-prices.json
    · ~/.basalt-usage-daily.json  → 数据目录/basalt-usage-daily.json（旧文件保留）
    · ~/.basalt-launcher/uv       → 数据目录/uv
    旧文件改名 .bak_legacy 留着（不删除，万一迁移错了还能找回）。
    返回迁移的文件数。"""
    moved = 0
    try:
        dd = DATA_DIR
        os.makedirs(dd, exist_ok=True)
        # 1) 配置：只有数据目录还没有配置时才迁；用「最完整的那份」而不是第一份
        dst_cfg = os.path.join(dd, "basalt-launcher.json")
        if not os.path.isfile(dst_cfg):
            cands = [os.path.join(d, "basalt-launcher.json") for d in _CFG_DIRS] + \
                    [os.path.join(LEGACY_HOME, ".basalt-launcher.json")]
            best, best_path, best_score = {}, None, -1
            for p in cands:
                if not p or not os.path.isfile(p) or os.path.normcase(p) == os.path.normcase(dst_cfg):
                    continue
                try:
                    with open(p, encoding="utf-8") as f:
                        d = json.load(f)
                except Exception:
                    continue
                if not isinstance(d, dict):
                    continue
                score = sum(1 for k in ("upstream", "api_key", "engine_cwd", "engine_config")
                            if d.get(k) not in (None, ""))
                if score > best_score:
                    best, best_path, best_score = d, p, score
            if best_path and best:
                try:
                    tmp = dst_cfg + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(best, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, dst_cfg)
                    moved += 1
                    # 旧配置留个备份再删（只删显式的旧名文件）
                    try:
                        if os.path.isfile(best_path):
                            os.replace(best_path, best_path + ".bak_legacy")
                    except Exception:
                        pass
                except Exception:
                    pass
        # 2) 价格表 / 按日用量：数据目录没有才搬
        for old_name, new_name in ((".basalt-prices.json", "basalt-prices.json"),
                                   (".basalt-usage-daily.json", "basalt-usage-daily.json")):
            src = os.path.join(LEGACY_HOME, old_name)
            dst = os.path.join(dd, new_name)
            if os.path.isfile(src) and not os.path.isfile(dst):
                try:
                    with open(src, "rb") as f:
                        raw = f.read()
                    tmp = dst + ".tmp"
                    with open(tmp, "wb") as f:
                        f.write(raw)
                    os.replace(tmp, dst)
                    moved += 1
                    try:
                        os.replace(src, src + ".bak_legacy")
                    except Exception:
                        pass
                except Exception:
                    pass
        # 3) 旧 ~/.basalt-launcher/uv 整个目录（只搬 uv 子目录，别的不动）
        old_uv = os.path.join(LEGACY_HOME, ".basalt-launcher", "uv")
        new_uv = os.path.join(dd, "uv")
        if os.path.isdir(old_uv) and not os.path.exists(new_uv):
            try:
                shutil.copytree(old_uv, new_uv)
                moved += 1
            except Exception:
                pass
    except Exception:
        pass
    return moved


def _cleanup_old_exe():
    """清掉自更新留下的旧 exe 备份（basalt-launcher.exe.old）。失败无害。"""
    try:
        if not getattr(sys, "frozen", False):
            return
        exe = sys.executable
        old = exe + ".old"
        if os.path.isfile(old):
            try:
                os.remove(old)
            except Exception:
                pass
    except Exception:
        pass


def save_cfg(d, path=None):
    """原子写入配置文件，成功返回 True。"""
    global _CFG, _CFG_PATH
    path = path or _CFG_PATH or CFG_LOCAL
    try:
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        except Exception:
            pass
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


# ---- 进程探测（只读，无需管理员）------------------------------------------
class _PE32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


def _iter_pids():
    """枚举 (pid, exe) 列表。必须用 Process32NextW 步进，否则死循环。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            return []
        out = []
        try:
            pe = _PE32W()
            pe.dwSize = ctypes.sizeof(pe)
            first = k32.Process32FirstW
            first.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32W)]
            first.restype = wintypes.BOOL
            nxt = k32.Process32NextW
            nxt.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32W)]
            nxt.restype = wintypes.BOOL
            ok = first(snap, ctypes.byref(pe))
            guard = 0
            while ok and guard < 4000:
                guard += 1
                out.append((int(pe.th32ProcessID), pe.szExeFile))
                ok = nxt(snap, ctypes.byref(pe))
        except Exception:
            pass
        finally:
            k32.CloseHandle(snap)
        return out
    except Exception:
        return []


def _cmdline_of(pid):
    """读某 PID 命令行；失败返回空串。64 位系统走 PEB 兜底。"""
    try:
        ntdll = ctypes.WinDLL("ntdll")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_size_t,
                                          ctypes.POINTER(ctypes.c_size_t)]
        k32.ReadProcessMemory.restype = wintypes.BOOL
        h = k32.OpenProcess(0x1000 | 0x0010, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_string_buffer(16)
            ret = ctypes.c_ulong(0)
            st = ntdll.NtQueryInformationProcess(
                wintypes.HANDLE(h), 60, buf, 16, ctypes.byref(ret))
            if st == 0:
                ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents.value
                if ptr:
                    n = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint16))[0] // 2
                    return ctypes.wstring_at(ptr + 2, n)

            class _PBI(ctypes.Structure):
                _fields_ = [("Reserved1", ctypes.c_void_p),
                            ("PebBaseAddress", ctypes.c_void_p),
                            ("Reserved2", ctypes.c_void_p * 2),
                            ("UniqueProcessId", ctypes.c_void_p),
                            ("Reserved3", ctypes.c_void_p)]

            class _USD(ctypes.Structure):
                _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort),
                            ("Buffer", ctypes.c_void_p)]

            pbi = _PBI()
            if ntdll.NtQueryInformationProcess(
                    wintypes.HANDLE(h), 0, ctypes.byref(pbi),
                    ctypes.sizeof(pbi), ctypes.byref(ret)) != 0:
                return ""
            peb = pbi.PebBaseAddress
            if not peb:
                return ""

            def _rd(addr, size):
                out = ctypes.create_string_buffer(size)
                n = ctypes.c_size_t(0)
                ok = k32.ReadProcessMemory(wintypes.HANDLE(h), ctypes.c_void_p(addr),
                                           out, size, ctypes.byref(n))
                return out.raw if ok and n.value == size else None

            for off in (0x20, 0x10):
                raw = _rd(peb + off, ctypes.sizeof(ctypes.c_void_p))
                if not raw:
                    continue
                param = ctypes.c_void_p.from_buffer_copy(raw).value
                if not param:
                    continue
                raw2 = _rd(param + 0x70, ctypes.sizeof(_USD))
                if not raw2:
                    continue
                usd = _USD.from_buffer_copy(raw2)
                if not usd.Buffer or usd.Length == 0:
                    continue
                data = _rd(usd.Buffer, usd.Length)
                if data:
                    return data.decode("utf-16-le", "replace")
            return ""
        finally:
            k32.CloseHandle(h)
    except Exception:
        return ""


def _looks_like_wd(cmd):
    lc = (cmd or "").lower()
    if "keep_serve.py" not in lc:
        return False
    if "get-ciminstance" in lc or "sys.path" in lc or "ctypes" in lc:
        return False
    return ("keep_serve.py" in lc.replace("\\", "/"))


def _wd_pids():
    """返回正在跑的守护进程 PID 列表。"""
    me = os.getpid()
    out = []
    for pid, name in _iter_pids():
        if pid == me:
            continue
        if "python" not in (name or "").lower():
            continue
        try:
            if _looks_like_wd(_cmdline_of(pid)):
                out.append(pid)
        except Exception:
            continue
    return out


def _eng_pids():
    return [p for p, n in _iter_pids() if (n or "").lower() == "basalt.exe"]


def _kill_pid(pid):
    try:
        r = subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                           capture_output=True, timeout=20,
                           creationflags=_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


def footprint_estimate(M=None, settings=None):
    """返回 (vram_used, vram_total, ram_used, ram_total, disk_used, disk_total) 字节，
    全部缺失则返回 None。数据全来自本机读数与 /metrics，不联网、不起子进程。
    """
    hw = (M or {}).get("hardware") or {}
    eng = (M or {}).get("engine") or {}
    out = {}
    gpus = hw.get("gpus") or []
    if gpus:
        g = gpus[0]
        out["vram_used"] = g.get("mem_used") or 0
        out["vram_total"] = g.get("mem_total") or 0
    if hw.get("ram_total"):
        out["ram_used"] = hw.get("ram_used") or 0
        out["ram_total"] = hw.get("ram_total") or 0
    # 硬盘：模型目录所在盘的空闲
    d = (settings or {}).get("models_dir") or ""
    if not d:
        # 没配 models_dir 时退回到引擎配置所在盘（模型文件通常与它同盘）
        d = (settings or {}).get("engine_config") or (settings or {}).get("engine_cwd") or ""
    if d:
        try:
            import shutil as _sh
            _p = os.path.splitdrive(os.path.abspath(d))[0] or os.path.abspath(d)
            u = _sh.disk_usage(_p)
            out["disk_used"] = u.used
            out["disk_total"] = u.total
        except Exception:
            pass
    if not out:
        return None
    return out



def recommend_params(M=None, settings=None):
    """按本机硬件写推荐引擎参数。返回 dict（缺项为 None）。

    依据（来自既有 fit_verdict 的同一套锚点）：
      · 显存总量 - 2.5 GiB（KV 下限）= 可用于专家的显存
      · 内存总量 - 6 GiB（运行时下限）= 可用于专家常驻的内存
      · 预留：显存留 1 GiB（桌面+驱动），内存留 4 GiB（系统+其他程序）
      · 上下文：按显存能放下的 KV 给，上限 512k（引擎能接受的常见上限）
    """
    hw = (M or {}).get("hardware") or {}
    out = {"vram_reserve_mib": 1024, "ram_reserve_mib": 4096,
           "resident_gib": 4, "max_context": 524288}
    gpus = hw.get("gpus") or []
    if gpus:
        vt = (gpus[0].get("mem_total") or 0) / 1073741824.0
        if vt:
            # 预留 1 GiB，向上取整到 256 MiB 的倍数
            out["vram_reserve_mib"] = int(max(512, min(4096, round(vt * 0.08) * 1024 // 256 * 256)))
            # 显存能放专家的 GiB（扣掉 KV 下限 2.5 与预留）
            for_exp = max(0.0, vt - _VRAM_FLOOR["kv_min"] - (out["vram_reserve_mib"] / 1024.0))
            out["resident_gib"] = max(1, min(64, int(round(for_exp))))
    rt = hw.get("ram_total") or 0
    if rt:
        rgi = rt / 1073741824.0
        out["ram_reserve_mib"] = int(max(1024, min(16384, round(rgi * 0.12) * 1024 // 256 * 256)))
    # 上下文：显存够就 512k，否则按比例缩到 256k / 128k
    vt2 = 0.0
    if gpus:
        vt2 = (gpus[0].get("mem_total") or 0) / 1073741824.0
    if vt2 and vt2 < 8:
        out["max_context"] = 131072
    elif vt2 and vt2 < 11:
        out["max_context"] = 262144
    return out



def resolve_settings(cli, config_path=None):
    """合并四层来源，返回 (设置, 来源)。cli 为 dict（argparse 的 vars()）。"""
    global _CFG, _CFG_PATH
    # 先迁移旧版散落的文件（只做一次；旧文件改名 .bak_legacy 保留），再读配置
    try:
        _migrate_legacy_data()
    except Exception:
        pass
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
        out["lang"] = DEFAULTS["lang"]      # 非法值回落到默认语言，不写死
    if out.get("close_action") not in ("ask", "exit", "hide"):
        out["close_action"] = "ask"
    if out.get("theme") not in ("light", "dark"):
        out["theme"] = "light"
    try:
        out["ui_scale"] = max(0.75, min(3.0, float(out.get("ui_scale") or 1.0)))
    except (TypeError, ValueError):
        out["ui_scale"] = 1.0
    if not isinstance(out.get("models"), list):
        out["models"] = []
    return out, src


# ---------------------------------------------------------------- 文案（中 / 英）
# 术语尽量沿用引擎自带控制台 i18n 的官方译法
STR = {
    "app.title": ("Basalt 启动器", "Basalt Launcher"),
    # ---- 连接设置 ----
    "conn.title": ("连接设置", "Connection"),
    "conn.sub": ("此处配置启动器连接的引擎地址，并非「连接 / 断开」开关：启动器持续监测该地址，引擎运行时自动建立连接，停止后自动显示为未运行。填写本机地址（127.0.0.1）将启用「引擎」页，可直接启动与停止本机进程；填写远程地址则仅通过其 HTTP 接口访问。保存后立即生效，无需重启程序。",
                 "This field sets the engine address the launcher connects to; it is not a connect/disconnect switch. The launcher monitors this address continuously, connects automatically while the engine is running, and reports it as not running once it stops. A loopback address (127.0.0.1) enables the Engine page for starting and stopping the local process; a remote address is accessed over its HTTP API only. Changes take effect immediately after saving, without restarting the application."),
    "nav.modelsOnly": ("模型", "Models"),
    "conn.url": ("引擎地址", "Engine address"),
    "conn.key": ("API 密钥", "API key"),
    "conn.test": ("测试连接", "Test"),
    "conn.save": ("保存", "Save"),
    "conn.testing": ("正在连接…", "Connecting…"),
    "conn.testOk": ("连接成功。", "Connected."),
    "conn.testFail": ("无法连接：{e}", "Could not connect: {e}"),
    "conn.badUrl": ("请填写引擎地址。", "Enter an engine address."),
    "conn.badKey": ("API 密钥未通过验证，请与服务部署方确认", "The API key was rejected; verify it with the service operator"),
    "conn.nowOn": ("当前已连接", "currently connected"),
    "conn.nowOff": ("当前未连接", "currently not connected"),
    "conn.applied": ("已切换至 {u}", "Switched to {u}"),
    "conn.same": ("地址与密钥未发生变化", "Address and key unchanged"),
    "btn.conn": ("连接", "Connection"),
    "dlg.cancel": ("取消", "Cancel"),

    # ---- 关闭窗口 ----
    "close.title": ("关闭 Basalt 启动器", "Close Basalt Launcher"),
    "close.running": ("推理引擎仍在运行（PID {pid}），由本启动器启动。",
                      "The inference engine is still running (PID {pid}), started by this "
                      "launcher."),
    "close.q": ("关闭窗口时，如何处理引擎进程？", "What should happen to the engine process?"),
    "close.exit": ("退出并停止引擎", "Quit and stop the engine"),
    "close.hide": ("最小化到系统托盘，引擎继续运行", "Minimize to the system tray; the engine keeps running"),
    "close.remember": ("记住我的选择，不再询问", "Remember my choice and do not ask again"),
    "close.noEngQ": ("关闭窗口仅关闭界面，不影响引擎进程。",
                     "Closing the window only closes the interface; the engine process is unaffected."),
    "close.noEngHint": ("当前没有由本程序启动的引擎进程。", "No engine process was started by this launcher."),
    "close.hideTip": ("已最小化到系统托盘，引擎继续运行（PID {pid}）。双击托盘图标可恢复窗口。",
                      "Minimized to the system tray; the engine is still running (PID {pid}). Double-click the tray icon to restore the window."),
    "tray.show": ("显示窗口", "Show window"),
    "tray.quit": ("退出", "Quit"),
    "tray.stillRunning": ("已最小化到系统托盘，引擎仍在运行。双击托盘图标可恢复窗口。",
                          "Minimized to the system tray; the engine is still running. Double-click the tray icon to restore the window."),
    "close.restoreTip": ("窗口已恢复。", "Window restored."),
    "close.stopped": ("正在停止引擎…", "Stopping the engine…"),
    "close.cancel": ("取消", "Cancel"),
    "close.take.hide": ("最小化到系统托盘，引擎继续运行；双击托盘图标可恢复窗口。",
                        "Minimize to the system tray. The engine keeps running; double-click the tray icon to restore the window."),
    "close.take.exit": ("退出启动器，并停止由它启动的推理引擎。",
                        "Quits the launcher and stops the inference engine it started."),
    "close.take.ask": ("仅关闭窗口，不停止引擎，也不最小化到系统托盘。",
                       "Closes the window only; the engine is not stopped and the launcher does not minimize to the tray."),
    "top.connecting": ("连接中…", "Connecting…"),
    "top.unreachable": ("无法连接 {url}", "Cannot reach {url}"),
    "top.ready": ("就绪", "Ready"),
    "top.loading": ("加载中", "Loading"),
    "top.unloaded": ("未加载", "Not loaded"),
    "top.nomodel": ("无模型", "No model"),
    "top.reading": ("读取中", "Reading"),
    "top.generating": ("生成中", "Generating"),
    "top.queued": ("排队 {n}", "{n} queued"),
    "banner.off": ("引擎未运行 · 当前显示为上次连接的数据或空状态。可在「引擎」页启动引擎，或检查连接地址。",
                   "Engine is not running · the data below is from the last connection or empty. Start it on the Engine page, or verify the connection address."),
    "banner.localOff": ("引擎未运行 · 可在「引擎」页启动本机引擎；其余页面的数据将在引擎运行后显示。",
                        "Engine is not running · start it on the Engine page; other pages populate once the engine is running."),
    "banner.busy": ("引擎正在启动或停止 · 操作按钮暂时禁用，请等待当前过程完成。",
                    "The engine is starting or stopping · controls are temporarily disabled until the operation completes."),
    "banner.restarting": ("引擎正在重启（约 30 秒）· 完成后将自动恢复连接，无需重复操作。",
                          "Restarting the engine (~30 s) · the connection is restored automatically; no further action is needed."),
    "banner.stopped": ("引擎已停止 · 可在「引擎」页点击「启动」重新运行。",
                       "Engine stopped · select Start on the Engine page to run it again."),
    "btn.console": ("原生控制台", "Web console"),
    "btn.load": ("加载模型", "Load model"),
    "btn.unload": ("卸载模型", "Unload model"),
    "btn.lang": ("English", "中文"),
    "dlg.unload": ("卸载模型", "Unload model"),
    "dlg.unloadAsk": ("卸载模型将中断正在处理的请求，是否继续？", "Unloading interrupts requests in progress. Continue?"),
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
    "lib.hint": ("模型清单与下载命令取自引擎内置文档；下载在服务器端执行。", "Model list and download commands come from the engine's own docs."),
    "lib.refresh": ("刷新", "Refresh"),
    "lib.updated": ("上次更新 {t}", "Updated {t}"),
    "lib.none": ("未读取到模型下载信息", "No model download information found"),
    # 读文档失败时表格里那一行。之前这里引用的 key 在 STR 里**并不存在**
    # —— tr() 找不到 key 就直接 return key，于是界面上印出那个键名本身，
    # 还被当成模型名填进"模型"列、详情面板标题、右上角，一共四处。
    # 用户看到的是一个点号分隔的代码标识符，完全读不懂。
    "lib.failed": ("读取模型清单失败：{e}", "Could not read the model list: {e}"),
    "lib.copy": ("复制命令", "Copy command"),
    "lib.run": ("在服务器下载", "Download on server"),
    "lib.runAsk": ("将在服务器上执行：\n{cmd}\n\n下载将占用磁盘空间并需要网络连接，确认继续？", "Run on the server:\n{cmd}\n\nThis needs disk space and network. Continue?"),
    "lib.started": ("下载已启动，输出见「日志」页进程栏", "Download started; see Logs → Process"),
    "lib.openDoc": ("查看文档", "Open doc"),
    # 本机体检
    "lib.pickHint": ("选择一个模型以查看详情", "Select a model to view details"),
    "lib.pickSub": ("以下为本机实测结果", "Measured on this machine"),
    "lib.p.hostVram": ("{v} 可用显存", "{v} VRAM"),
    "lib.p.hostRam": ("{v} 可用内存", "{v} RAM"),
    "lib.p.hostModels": ("已安装 {n} 个模型", "{n} models installed"),
    "lib.p.hostFits": ("{n} 个可运行", "{n} can run here"),
    "lib.p.hostHint": ("选择左侧条目以查看详细参数与预计速度",
                       "Click a row on the left to see its details and expected speed"),
    "lib.p.installed": ("已安装", "Installed on this machine"),
    "lib.p.notInstalled": ("尚未下载", "Not downloaded yet"),
    "lib.p.inCfg": ("已加入引擎配置", "In the engine config"),
    "lib.p.inCfgNo": ("尚未加入引擎配置", "not in the engine config yet"),
    "lib.p.alias": ("引擎配置中的别名", "Alias in engine config"),
    "lib.p.arch": ("架构", "Architecture"),
    "lib.p.ctx": ("上下文", "Context"),
    # 模型库里这行来自上游文档表格的默认值，不是本机实际配置值。
    "lib.ctxFromDoc": ("{v}（模型文档默认值）", "{v} (model doc default)"),
    "lib.p.size": ("体积", "Size"),
    "lib.p.fit": ("本机适配", "Fits this machine"),
    "lib.col.model": ("模型", "Model"),
    "lib.col.local": ("本机", "Local"),
    "lib.col.size": ("体积 GiB", "Size GiB"),
    "lib.col.fit": ("适配", "Fit"),
    "lib.col.src": ("来源", "Source"),
    "lib.src.local": ("本机", "Local"),
    "lib.src.doc": ("引擎", "Engine"),
    "lib.src.hub": ("社区", "Hub"),
    "lib.col.speed": ("预计解码", "Est. decode"),
    "lib.col.arch": ("架构", "Arch"),
    "lib.col.ctx": ("上下文", "Context"),
    "lib.col.cmd": ("下载命令", "Download command"),
    "lib.fit.ok": ("✓ 可运行", "✓ Runs"),
    "lib.fit.tight": ("△ 可运行，较慢", "△ Runs, slower"),
    "lib.fit.slow": ("△ 可运行，很慢", "△ Runs, very slow"),
    "lib.fit.no": ("✗ 无法在本机运行", "✗ Cannot run here"),
    "lib.fit.noGpu": ("✗ 无显卡", "✗ No GPU"),
    "lib.fit.noRam": ("✗ 内存不足", "✗ Not enough memory"),
    "lib.fit.unknown": ("未知", "Unknown"),
    # 「体积」列缺数时用同一个词，不要一列写杠、一列写字。
    "lib.unknown": ("未知", "Unknown"),
    "lib.fit.detail": ("显存 {v} GB · 内存 {r} GB · 专家可驻留 {p}% · 预计 {s} tok/s",
                       "VRAM {v} GB · RAM {r} GB · {p}% experts resident · ~{s} tok/s"),
    "lib.local.yes": ("已安装", "Installed"),
    "lib.local.no": ("未安装", "Not installed"),
    "lib.pull": ("按仓库下载", "Download by repo"),
    "lib.pullHint": ("owner/repo；多包仓库写 owner/repo:文件名.basalt", "owner/repo, or owner/repo:file.basalt for multi-pack repos"),
    "lib.pullBtn": ("拉取", "Pull"),
    "lib.pullSources": ("下载时自动探测并回退：ModelScope 直链 → ModelScope 镜像 → HF 镜像 → Hugging Face；单源断开自动换源续传",
                        "Sources are probed and failed over automatically: ModelScope direct -> ModelScope mirror -> HF mirror -> Hugging Face. A dropped source is replaced and the download resumes."),
    "lib.srcFind": ("寻找可用下载源", "Find a working source"),
    "lib.srcFinding": ("正在探测 4 个下载源…", "Probing 4 download sources…"),
    "lib.srcFound": ("可达 {n}/{t}：{l}", "{n}/{t} reachable: {l}"),
    "lib.srcOk": ("{s} ✓", "{s} ok"),
    "lib.srcBad": ("{s} ✗", "{s} down"),
    "lib.srcRetry": ("重试下载", "Retry download"),
    # 三段筛选与「本机体检摘要 + 上次更新 + 刷新」挤在同一行：实测整行请求 980px、
    # 容器只有 907px，最后 pack 的分段控件被压掉 93px，「只看社区」整段被裁在画布外。
    # 标签收成两个字的短词（全部 / 已安装 / 社区）后整行降到 750px 左右。
    "lib.masks": ("全部", "All"),
    "lib.mask.installed": ("已安装", "Installed"),
    "lib.mask.community": ("社区", "Community"),
    "lib.mask.none": ("清除筛选", "Clear filter"),
    "lib.mask.on": ("筛选：{name}", "Filter: {name}"),
    "lib.mask.empty": ("无符合筛选条件的条目", "No entries match this filter"),
    # 社区榜单 / 一键下载
    "lib.hot": ("社区热门", "Popular on the hub"),
    "lib.hotSub": ("按下载量排序的 Basalt 仓库，可直接下载", "Basalt repos ranked by downloads; download in one click"),
    "lib.hotLoading": ("正在抓取社区榜单…", "Fetching the leaderboard…"),
    "lib.hotOff": ("榜单不可达：{e}", "Leaderboard unreachable: {e}"),
    "lib.hotEmpty": ("未发现 Basalt 仓库", "No Basalt repositories found"),
    "lib.hotDL": ("{n} 次下载", "{n} downloads"),
    "lib.hotLocal": ("已安装", "Installed"),
    "lib.dl": ("下载", "Download"),
    "lib.dlBusy": ("获取文件列表…", "Listing files…"),
    "lib.dlAsk": ("下载 {name}\n\n仓库：{repo}\n文件：{size} GiB\n目标：{dir}（剩余 {free} GiB）{fit}\n\n下载支持断点续传，可随时停止。",
                  "Download {name}\n\nRepo: {repo}\nFile: {size} GiB\nTarget: {dir} ({free} GiB free){fit}\n\nResumable; you can stop it at any time."),
    "lib.dlAskNoSpace": ("\n\n磁盘剩余空间不足。", "\n\nNot enough free disk space."),
    "lib.dlRunning": ("正在下载 {name}：{p}%", "Downloading {name}: {p}%"),
    "lib.dlPaused": ("已暂停 {name} · 点击「继续」将从断点续传", "Paused {name}; Resume continues from the breakpoint"),
    "lib.dlDone": ("下载完成：{name}", "Downloaded {name}"),
    "lib.dlFail": ("下载失败：{e}", "Download failed: {e}"),
    "lib.dlFailNoFile": ("仓库里没有 {f}（{repo}）", "{f} is not in {repo}"),
    "lib.startAuto": ("正在把新模型写入引擎配置…", "Adding the new model to the engine config…"),
    "lib.dlNeedRestart": ("引擎正在运行：下载完成后需要重启引擎，新模型才会被加载。", "The engine is running: restart it after the download so it loads the new model."),
    "lib.dlOverwriteAsk": ("目标位置已有同名文件：{name}（{dir}）\n\n继续下载会覆盖它，是否继续？", "A file with the same name already exists: {name} ({dir})\n\nDownloading again overwrites it. Continue?"),
    "lib.dlDoneInstalled": ("下载完成：{name}，已写入引擎配置", "Downloaded {name}; added to the engine config"),
    "lib.dlDoneNotAdded": ("下载完成：{name}，已在本机清单；写入引擎配置失败：{e}", "Downloaded {name}; added to local list, but not to the engine config: {e}"),
    "lib.dlDoneRestart": ("下载完成：{name}，已写入引擎配置；引擎正在运行，到「引擎」页点「重启」后生效", "Downloaded {name}; added to the engine config. The engine is already running: click Restart on the Engine page to load it."),
    "lib.dlDonePending": ("下载完成：{name}，已在本机清单；点「加入引擎配置」让引擎识别它", "Downloaded {name}; added to local list. Click Add to engine config so the engine picks it up"),
    "lib.dlStop": ("暂停", "Pause"),
    "lib.dlResume": ("继续", "Resume"),
    "lib.dlCancel": ("取消", "Cancel"),
    "lib.dlRunLine": ("正在下载 {name} · {pct}% · {have} / {total} · {spd} · 剩余 {eta}",
                      "Downloading {name} · {pct}% · {have} / {total} · {spd} · {eta} left"),
    "lib.dlRunNoTotal": ("正在下载 {name} · 已下载 {have} · {spd}",
                         "Downloading {name} · {have} received · {spd}"),
    "lib.dlPausedLine": ("已暂停 {name} · {pct}% · {have} / {total} · 点「继续」从断点续传",
                         "Paused {name} · {pct}% · {have} / {total} · Resume continues from here"),
    "lib.dlPausing": ("正在暂停…", "Pausing…"),
    "lib.dlCancelling": ("正在取消 {name}…", "Cancelling {name}…"),
    "lib.dlCancelled": ("已取消下载 {name}（未完成的 .part 已删除）", "Cancelled {name} (partial .part removed)"),
    "lib.dlPausedResumeAsk": ("「{name}」上次暂停在 {have} / {total}：\n\n继续会从断点续传；取消会删除已下载的部分。",
                              "{name} was paused at {have} / {total}:\n\nResume continues from here; Cancel deletes the partial file."),
    "lib.dlNoFile": ("该仓库中未找到 .basalt 文件", "No .basalt file found in this repository"),
    "lib.dlBadRepo": ("仓库标识格式应为 owner/repo", "Repo must look like owner/repo"),
    "lib.dlManyFiles": ("该仓库包含 {n} 个 .basalt 文件，将下载体积最大的一个；其余文件可通过下方仓库名输入框单独下载",
                        "This repository contains {n} .basalt files; the largest will be downloaded. Others can be downloaded individually via the repository field below"),
    "lib.dlPick": ("下载哪一个", "Which file"),
    "lib.pullRunning": ("拉取中… {p}%", "Pulling… {p}%"),
    "lib.pullDone": ("拉取完成：{n}", "Done: {n}"),
    "lib.pullFail": ("拉取失败：{e}", "Pull failed: {e}"),
    "lib.pullAsk": ("将下载 {repo} 至 {dir}。\n\n开始前会先获取仓库文件清单，确认体积。", "Will download {repo} into {dir}.\n\nListing files first to confirm size."),
    "lib.pullNoFile": ("该仓库没有 .basalt 文件", "No .basalt file in this repo"),
    "lib.scan": ("本机体检", "Rescan"),
    "lib.scanning": ("正在扫描本机模型…", "Scanning local models…"),
    "lib.hwLine": ("本机：显存 {v} GB · 内存 {r} GB · 已安装 {n} 个模型", "This machine: {v} GB VRAM · {r} GB RAM · {n} models installed"),
    "lib.delAskVerdict": ("该档位的含义：{v}\n\n是否仍要执行？", "Meaning: {v}\n\nProceed anyway?"),
    "lib.fit.ok.why": ("显存能常驻大部分专家，日常使用流畅", "Most experts stay in VRAM; smooth for daily use"),
    "lib.fit.tight.why": ("能运行，但专家需频繁自固态盘换入，生成速度明显下降",
                          "It runs, but experts are read from SSD often and generation is "
                          "noticeably slower"),
    "lib.fit.slow.why": ("可运行，但内存几乎无法缓存专家权重，生成速度将显著下降",
                         "It runs, but memory can barely cache expert weights, so generation will be significantly slower"),
    "lib.fit.no.why": ("内存不足以容纳运行时与 KV 缓存，无法在本机启动",
                       "Not enough memory for the runtime and KV cache; it cannot start here"),
    "lib.fit.noGpu.why": ("未检测到 NVIDIA 显卡，引擎无法在本机推理",
                          "No NVIDIA GPU detected; the engine cannot run inference here"),
    "lib.fit.noRam.why": ("内存不足以容纳运行时与 KV 缓存，无法在本机启动",
                          "Not enough memory for the runtime and KV cache; it cannot start here"),
    "lib.sizeEst": ("体积为按参数量估算，下载后以实际为准", "Size estimated from parameter count"),
    "tab.svc": ("服务", "Service"),
    "tab.eng": ("引擎", "Engine"),
    "eng.proc": ("引擎进程", "Engine process"),
    "eng.cfg": ("配置文件", "Configuration file"),
    "eng.cfgSub": ("basalt_config.json · 保存将重写该文件，原文件备份为 .bak", "basalt_config.json · saving rewrites the file and keeps a .bak backup"),
    "eng.files": ("模型文件", "Model files"),
    "eng.start": ("启动", "Start"),
    "eng.stop": ("停止", "Stop"),
    "eng.restart": ("重启", "Restart"),
    "eng.refresh": ("刷新", "Refresh"),
    "eng.browse": ("浏览…", "Browse…"),
    "eng.autofind": ("自动查找", "Find automatically"),
    "eng.autofindRun": ("正在查找本机 Basalt… {p}", "Looking for Basalt on this PC… {p}"),
    "eng.autofindOk": ("已找到：{e}", "Found: {e}"),
    "eng.autofindNone": ("未在本机常见位置找到 Basalt。请使用「浏览…」手动指定 basalt_config.json，或在下方「引擎版本」卡片中安装最新引擎。",
                         "No Basalt installation was found in the usual locations. Use Browse… to select basalt_config.json, or install the latest engine from the Engine versions card below."),
    "eng.autofindFound": ("已在本机找到 Basalt。", "Found a Basalt install on this machine."),
    "eng.reload": ("重新读取", "Reload"),
    "eng.addModel": ("添加模型条目", "Add model entry"),
    "eng.save": ("保存", "Save"),
    "eng.saveRestart": ("保存并重启引擎", "Save and restart"),
    "eng.alias": ("别名", "Alias"),
    "eng.modelFile": ("权重文件", "Weights file"),
    "eng.host": ("监听地址", "Listen address"),
    "eng.port": ("端口", "Port"),
    "eng.visOn": ("开", "On"),
    "eng.visOff": ("关", "Off"),
    "eng.grpBind": ("服务绑定", "Service binding"),
    "eng.grpRes": ("资源与缓存", "Resources and cache"),
    "eng.inCfg": ("已在配置", "In config"),
    "eng.loaded": ("当前加载", "Loaded"),
    "eng.use": ("加入配置", "Add to config"),
    "eng.remove": ("删除条目", "Remove"),
    "eng.pick": ("选择…", "Choose…"),
    "eng.modelN": ("模型 {n}", "Model {n}"),
    "eng.kvAuto": ("默认", "Auto"),
    "eng.allFiles": ("所有文件", "All files"),
    "eng.delete": ("删除", "Delete"),
    "eng.deleteAsk": ("确定删除模型文件 {n}？此操作不可撤销。", "Delete model file {n}? This cannot be undone."),
    "eng.deleted": ("已删除模型文件 {n}", "Deleted model file {n}"),
    "eng.deleteErr": ("删除失败：{e}", "Delete failed: {e}"),
    "eng.deleteLoaded": ("{n} 正被引擎加载，删不掉。\n先在「模型」页卸载它，或停止引擎。",
                         "{n} is loaded by the engine and cannot be deleted.\nUnload it on the Models page first, or stop the engine."),
    "eng.noFiles": ("未扫描到 .basalt 文件", "No .basalt files found"),
    # 写进日志页的启动器自述行。原来是写死的中文，切到英文界面后日志里仍是中文。
    "lg.switchFallback": ("引擎内切换失败（{w}），改为重启引擎加载 {m}",
                          "In-engine switch failed ({w}); restarting the engine to load {m}"),
    "lg.noRestart": ("无法重启引擎：cfg={c} exe={e} exists={x}",
                     "Cannot restart the engine: cfg={c} exe={e} exists={x}"),
    "lg.cfgReadErr": ("读配置失败：{e}", "Failed to read the configuration: {e}"),
    "lg.noAlias": ("配置里没有 alias={m} 的模型条目", "No model entry with alias={m} in the configuration"),
    "lg.tmpWriteErr": ("写临时配置失败：{e}", "Failed to write the temporary configuration: {e}"),
    "lg.portBusy": ("旧引擎未能停止，8080 端口仍被占用，已放弃切换",
                    "The old engine did not stop and port 8080 is still in use; switch aborted"),
    "lg.exitedAtOnce": ("引擎进程启动后立即退出（code={c}）",
                        "The engine process exited immediately after start (code={c})"),
    "lg.needModels": ('需要 {"models": {...}}', 'Expected {"models": {...}}'),
    "eng.reveal": ("定位", "Show"),
    "eng.modelNoFile": ("未填权重文件", "no weights file"),
    "eng.removeAsk": ("从配置中删除模型条目「{a}」？保存后引擎将不再加载它。",
                      "Remove model entry “{a}” from the configuration? Once saved, the engine will no longer load it."),
    "eng.alreadyInCfg": ("{n} 已在配置中，未重复添加", "{n} is already in the configuration"),
    "eng.deleteInCfgAsk": ("{n} 正被配置里的条目「{a}」使用。删除文件会连这些条目一起从配置中移除并保存，此操作不可撤销。确定继续？",
                           "{n} is used by configuration entries “{a}”. Deleting the file also removes those entries from the configuration and saves it. This cannot be undone. Continue?"),
    "eng.saveMissing": ("{n} 个模型条目的权重文件在本机找不到：{l}", "{n} model entries point to files that are not on this machine: {l}"),
    "eng.saveMissingAsk": ("有 {n} 个模型条目的权重文件在本机找不到：\n\n{l}\n\n引擎按这些路径加载会失败。仍然保存配置吗？",
                           "{n} model entries point to weights files that are not on this machine:\n\n{l}\n\nThe engine will fail to load them. Save the configuration anyway?"),
    "eng.unsaved": ("配置未保存", "Unsaved configuration"),
    "eng.unsavedAsk": ("引擎配置有未保存的改动。\n\n是：保存后关闭\n否：不保存直接关闭\n取消：留在窗口里",
                       "The engine configuration has unsaved changes.\n\nYes: save and close\nNo: close without saving\nCancel: stay"),
    "eng.cfgMissing": ("未找到 basalt_config.json，请使用「浏览…」指定路径", "basalt_config.json not found; use Browse… to set the path"),
    "eng.cfgBad": ("配置文件解析失败", "Failed to parse the configuration file"),
    "eng.cfgSaved": ("已保存配置 {p}（原文件备份为 .bak）", "Saved {p} (previous file kept as .bak)"),
    "eng.cfgSaveErr": ("保存配置失败：{e}", "Saving config failed: {e}"),
    "eng.notRunning": ("本机未检测到引擎进程", "No engine process found on this machine"),
    "eng.startedByUs": ("由启动器启动", "Started by the launcher"),
    "eng.foundOnPort": ("端口 {port} 上检测到引擎监听", "An engine is listening on port {port}"),
    "eng.otherOnPort": ("端口 {port} 已被其他进程占用：PID {pid} {name}（启动器不会终止该进程）",
                        "Port {port} is used by another process: PID {pid} {name} (the launcher will not terminate it)"),
    "eng.refuseKill": ("PID {pid}（{name}）不是 Basalt 引擎进程，出于安全考虑不予终止。请先停止占用端口 {port} 的程序。",
                       "PID {pid} ({name}) is not a Basalt engine process and will not be terminated for safety reasons. Stop the program using port {port} first."),
    "eng.startCmd": ("启动命令", "Start command"),
    "eng.autoCmd": ("（自动：basalt serve --config 配置文件）", "(auto: basalt serve --config <file>)"),
    "eng.watchdog": ("守护脚本", "Watchdog"),
    # 这行报的是"停掉守护"的命令（watchdog_stop_cmd）。原来写成"外部自动拉起
    # 引擎的脚本"，把 stop 命令描述成启动命令，语义正好反了 —— 用户看到
    # 一个叫 stop-watchdog.bat 的文件配着"自动拉起"的说明，只会更糊涂。
    "eng.watchdogHint": ("停止守护脚本的命令为 {p}（本机未启用守护，不影响此处的引擎启停）",
                         "{p} stops the watchdog (not enabled on this machine; engine start/stop here is unaffected)"),
    "eng.watchdogStop": ("停止守护脚本", "Stopping watchdog"),
    "eng.watchdogStart": ("恢复守护脚本", "Resuming watchdog"),
    "eng.killPid": ("结束进程 PID {pid} ({name})", "Killing PID {pid} ({name})"),
    "eng.noStartCmd": ("无可用的启动命令：未配置 engine_cmd，也未找到 basalt.exe", "No start command: neither engine_cmd nor basalt.exe found"),
    "eng.restarting": ("正在重启引擎…", "Restarting engine…"),
    "eng.restartAsk": ("配置已保存。重启引擎会中断正在进行的请求，确定继续？", "Config saved. Restarting interrupts running requests. Continue?"),
    "eng.busyWarn": ("当前有请求正在处理", "A request is currently being processed"),
    "svc.status": ("服务状态", "Service status"),
    "svc.runtime": ("运行时", "Runtime"),
    "svc.today": ("今日 API", "Today's API"),
    "svc.connect": ("接入指南", "Connect your tools"),
    "svc.endpoints": ("API 地址（给其他工具 / 程序调用）", "API endpoints (for other tools and apps)"),
    "svc.engineAddr": ("引擎地址", "Engine address"),
    "svc.keyEditable": ("API key（启动器与引擎共用）", "API key (launcher + engine)"),
    "svc.keySave": ("保存密钥", "Save key"),
    "svc.keyClear": ("清除密钥", "Clear key"),
    "svc.keyShow": ("显示", "Show"),
    "svc.keyTest": ("测试连接", "Test"),
    "svc.keySaved": ("已保存新密钥", "Key saved"),
    "svc.keySavedAddr": ("已保存：引擎地址已切换", "Saved: engine address switched"),
    "svc.keySavedClient": ("已保存：后续请求用这个密钥鉴权", "Saved: later requests use this key"),
    "svc.keySavedLocal": ("已保存：重启引擎后生效（引擎当前仍用旧密钥）", "Saved: takes effect after the engine is restarted (the running engine still uses the old key)"),
    "svc.keyClearedLocal": ("已清空：重启引擎后不再需要密钥", "Cleared: the engine will not require a key after restart"),
    "svc.keyClearedClient": ("已清空：后续请求不再带密钥", "Cleared: later requests no longer carry a key"),
    "svc.keyEmpty": ("请输入密钥", "Enter a key"),
    "svc.keyUrlBad": ("引擎地址格式不对", "Invalid engine address"),
    "svc.keyTestOk": ("连接成功，密钥可用", "Connected, the key works"),
    "svc.keyTestFail": ("无法连接：{e}", "Could not connect: {e}"),
    "svc.keyTesting": ("正在测试…", "Testing…"),
    "svc.lanTitle": ("局域网接入（同一网络的其他设备）", "LAN access (other devices on the same network)"),
    "svc.lanNote": ("引擎默认监听 0.0.0.0:{port}，同一 Wi-Fi / 局域网里的其他设备可直接访问。要用本机地址，先把上面的引擎地址保存为 http://{ip}:{port}。",
                    "The engine listens on 0.0.0.0:{port}, so devices on the same Wi-Fi / LAN can reach it. To use this address, save it above as the engine address first: http://{ip}:{port}"),
    "svc.lanNoIp": ("未检测到局域网地址（请确认已连接网络）", "No LAN address detected (check the network connection)"),
    "svc.lanUrl": ("局域网地址", "LAN address"),
    "svc.lanWin": ("如果别的设备打不开：在 Windows 防火墙里放行端口 {port}（入站 TCP）。",
                   "If other devices cannot connect: allow inbound TCP port {port} in Windows Firewall."),
    "svc.lanKeyNote": ("其他设备需要填写同样的 API key；未设置密钥时任何人都能访问，建议先设一个。",
                       "Other devices must use the same API key. With no key set, anyone on the network can use the engine — set one first."),
    "svc.lanWarn": ("不要把地址暴露到公网；路由器端口转发 + 空密钥非常危险。",
                    "Do not expose the address to the internet; router port-forwarding with an empty key is dangerous."),
    "svc.engineIf": ("引擎配置的 host 必须为 0.0.0.0（或留空）。", "The engine's host must be 0.0.0.0 (or empty)."),
    "svc.lanLabel": ("局域网", "LAN"),
    "svc.localLabel": ("本机", "Local"),
    "svc.engine": ("引擎进程", "Engine process"),
    "svc.loading": ("加载中 {p}%", "Loading {p}%"),
    "svc.reading": ("读取提示词", "Reading prompt"),
    "svc.ready": ("就绪", "Ready"),
    "svc.asleep": ("休眠", "Asleep"),
    "svc.unloaded": ("未加载模型", "No model loaded"),
    # 运行时/统计里的"引擎没在跑"占位：不能显示引擎上报的配置值，
    # 那些值卸载后依然存在（256k、3250 tok/s），会被读成"它在跑"。
    "svc.notLoaded": ("— 未加载", "— not loaded"),
    "svc.noDataUnloaded": ("引擎尚未加载模型，加载后开始统计。可在「模型」页加载模型。",
                           "No model is loaded yet, so no statistics are recorded. Load a model from the Models page."),
    "svc.uptime": ("已运行 {t}", "Up {t}"),
    "svc.requests": ("请求", "Requests"),
    "svc.success": ("成功率", "Success"),
    "svc.tokensIn": ("输入 token", "Input tokens"),
    "svc.tokensOut": ("输出 token", "Output tokens"),
    "svc.failed": ("失败", "Failed"),
    "svc.avgSpeed": ("平均生成", "Avg speed"),
    "svc.ttft": ("首字 p50", "TTFT p50"),
    # 「今日 API」是累计统计，模型卸载后照旧显示历史值；与上方「运行时」的
    # 一排「未加载」并排会被读成矛盾，所以加这一句划清语义。
    "svc.todayHist": ("以上为今日累计数据 · 模型当前未加载", "today's totals; no model is currently loaded"),
    "svc.noData": ("暂无数据", "No data yet"),
    "svc.noDataHint": ("引擎已就绪，今日尚无请求记录。通过「对话」页发送消息，或将下方地址配置到客户端后，统计数据将显示在此处。",
                       "The engine is ready but has served no requests today. Send a message on the Chat page, or configure your client with the address below; statistics will appear here."),
    "svc.copy": ("复制", "Copy"),
    "svc.copied": ("已复制", "Copied"),
    "svc.apiKeySet": ("已设置（界面不显示明文）", "Set (not displayed)"),
    "svc.apiKeyUnset": ("未设置", "Not set"),
    "svc.example": ("示例", "Example"),
    "svc.localOnly": ("引擎位于远程服务器：启动器仅支持本机引擎的启停控制。远程引擎请在服务器端操作，SSH 控制通道尚未接入。",
                      "The engine runs on a remote server: the launcher can only start and stop a local engine. Manage the remote engine on the server; SSH control is not yet available."),
    "svc.noCmd": ("未配置 engine_cmd，顶栏不显示启停按钮。", "engine_cmd is not configured."),
    "svc.k.conc": ("并发", "Concurrency"),
    "svc.concOnly": ("{n} 个处理中", "{n} running"),
    # 这一项报的是各槽位 KV 缓存里占着的上下文长度 / 每槽容量。
    # 空闲时不清零（缓存还在），所以要写明是缓存，否则会被读成"正在处理 X"。
    "svc.k.ctx": ("上下文占用（KV 缓存）", "Context in use (KV cache)"),
    # 引擎没上报容量时只报占用，不写成分数 —— 写 "109k / 0" 是个分母为零的分数
    "svc.ctxNoCap": ("{n}（引擎未上报容量）", "{n} (capacity not reported)"),
    "svc.k.elastic": ("弹性 KV 上限", "Elastic KV"),
    "svc.k.vision": ("图像输入", "Vision"),
    "svc.k.struct": ("结构化输出", "Structured output"),
    "svc.k.dialects": ("协议", "Dialects"),
    # 「缓存上限」报的是引擎可缓存的 KV 总量上限（cache_max_tokens），
    # 与上面「上下文占用（KV 缓存）」和「弹性 KV 上限」说的都是 KV，
    # 但三者不是同一件事：占用是**现在用了多少**，弹性上限是**单槽能涨到多少**，
    # 这个数是**所有槽加起来最多能缓存多少**。原来只写「缓存上限」，
    # 三个数值并排都带 256k，读者以为它们是重复显示的同一个参数。
    "svc.k.cache": ("KV 缓存总量上限", "KV cache total"),
    "svc.k.last": ("上次计时", "Last timings"),
    "svc.k.draft": ("草稿接受率", "Draft accept"),
    "svc.queued": ("排队", "queued"),
    "svc.preempted": ("抢占", "preempted"),
    "svc.enabled": ("已启用", "Enabled"),
    "svc.disabled": ("未启用", "Disabled"),
    "svc.available": ("可用", "available"),
    # 「已启用（可用）」里的括号写死成全角，英文界面会看到中文括号。
    "svc.availParen": ("（{v}）", " ({v})"),
    # 文件对话框的过滤器名与类型描述也显示在系统对话框里，必须随语言。
    "dlg.cfgFile": ("Basalt 配置", "Basalt config"),
    "dlg.allFiles": ("所有文件", "All files"),
    # 附件贴进消息正文时的分隔写法。英文一侧用破折号围出的块，与正文段落区分开。
    "chat.attachBlock": ("\n\n--- 附件：{n} ---\n{t}\n--- 附件结束 ---",
                         "\n\n--- attachment: {n} ---\n{t}\n--- end of attachment ---"),
    "chat.attachCount": ("  [{n} 附件]", "  [{n} attached]"),
    # PCIe 链路一行的收发速率。英文侧沿用 RX/TX，与 hw.pcie 那条保持一致。
    "hw.pcieRx": ("收 {v} MB/s", "RX {v} MB/s"),
    "hw.pcieTx": ("发 {v} MB/s", "TX {v} MB/s"),
    # 表格行首单元与其余单元之间的分隔（Markdown 表格在消息流里的紧凑写法）。
    "md.tblName": ("{n}：", "{n}:"),
    "dlg.textImage": ("文本或图片", "Text or image"),
    "svc.constrained": ("约束解码", "constrained"),
    "svc.read": ("读", "read"),
    "svc.write": ("写", "write"),
    "svc.state": ("状态", "State"),
    # 「状态：已就绪」这行的冒号必须跟语言走：全角「：」在英文界面里是中文标点。
    "svc.stateSep": ("状态：{v}", "State: {v}"),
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
    "eng.ready": ("引擎就绪：{m}（{sec} 秒）", "Engine ready: {m} ({sec}s)"),
    "top.engStarting": ("引擎启动中，正在加载权重… {sec} 秒", "Starting engine, loading weights… {sec}s"),
    "eng.errNoExe": ("未找到引擎可执行文件 basalt.exe（配置：{p}）。请确认 basalt-v*-windows-x64 目录与配置文件同级。",
                     "Engine binary basalt.exe not found (config: {p})."),
    "eng.errNoCfg": ("找不到配置文件：{p}", "Config file not found: {p}"),
    "eng.nowLoaded": ("当前加载：{m}（上下文 {ctx}）", "Loaded now: {m} (ctx {ctx})"),
    "eng.nowLoadedNone": ("当前加载：无（没有模型处于已加载状态）", "Loaded now: none"),
    # 加载是一条 ~20 秒的流水线，前端 /health 能分辨出四段互不相同的事实，
    # 但过去四段都渲染成同一句 "（没有模型处于 loaded 状态）" —— 那等于 16 秒里
    # 界面完全静止。下面四条按"用户此刻该知道的唯一一件事"分开写：
    #   1 端口还没监听     → 进程已起，正在初始化
    #   2 端口通了、无百分比 → 权重开始读盘，引擎未上报进度
    #   3 有百分比         → 真实加载进度
    #   4 99% 但 loading 还是 true → 收尾（校验/建索引），要说清"不是卡死"
    "eng.loadBoot": ("启动中：进程已创建（PID {pid}），端口 {port} 尚未监听 · 已 {sec} 秒",
                     "Starting: process up (PID {pid}), port {port} not listening yet · {sec}s"),
    "eng.loadBootNoPid": ("正在启动：端口 {port} 尚未监听 · 已 {sec} 秒",
                          "Starting: port {port} not listening yet · {sec}s"),
    "eng.loadScan": ("读取权重中：引擎已在线，暂未上报加载进度 · 已 {sec} 秒",
                     "Reading weights: engine online, no progress reported yet · {sec}s"),
    "eng.loadPct": ("正在读取权重：{p}% · 已 {sec} 秒", "Reading weights: {p}% · {sec}s"),
    "eng.loadTail": ("初始化中：权重读取完成，引擎正在初始化运行环境 · 已 {sec} 秒",
                     "Initializing: weights loaded, engine setting up the runtime · {sec}s"),
    "eng.loadPctSub": ("引擎在线，模型尚未载入显存；此期间收到的请求将排队等待",
                       "The engine is online but the model is not resident in VRAM yet; incoming requests will queue"),
    "eng.readyIn": ("已就绪 · 本次加载耗时 {sec} 秒", "Ready; this load took {sec}s"),
    "eng.exited": ("引擎进程已退出，退出码 {code}", "Engine process exited with code {code}"),
    # 启动失败时给用户的三句人话：分别对应三种最常见的「起不来」。
    "eng.failCublas": ("这个引擎版本缺少 CUDA 13 的 cuBLAS 库（cublasLt64_13.dll）。\n把 cublas64_13.dll 和 cublasLt64_13.dll 放到引擎的 bin 目录（{d}\\bin），或安装 CUDA 13 toolkit 后重试；也可以在上方「引擎版本」列表里切到自带这些 DLL 的旧版本。",
                          "This engine version is missing the CUDA 13 cuBLAS libraries (cublasLt64_13.dll).\nCopy cublas64_13.dll and cublasLt64_13.dll into the engine's bin folder ({d}\\bin), or install the CUDA 13 toolkit, then try again; you can also switch to an older version that ships these DLLs in the version list above."),
    "eng.failPython": ("这个引擎版本没有自己的 Python 环境（缺少 .venv，或里面的包不全）。\n在引擎目录（{d}）运行 `uv sync` 建好依赖后再启动；或者在上方「引擎版本」列表里切到自带 .venv 的旧版本。",
                          "This engine version has no Python environment of its own (no .venv, or its packages are incomplete).\nRun `uv sync` in the engine folder ({d}) and start again; or switch to an older version that ships a working .venv in the version list above."),
    "eng.failBoth": ("这个引擎版本同时缺两样东西：\n· CUDA 13 的 cuBLAS 库（cublas64_13.dll / cublasLt64_13.dll）—— 放到 {d}\\bin 或装 CUDA 13 toolkit\n· 自己的 Python 环境（.venv）—— 在 {d} 运行 `uv sync`\n也可以在上方「引擎版本」列表里切到自带这些的旧版本。",
                          "This engine version is missing two things://n· CUDA 13 cuBLAS libraries (cublas64_13.dll / cublasLt64_13.dll) — put them in {d}\\bin or install the CUDA 13 toolkit\n· its own Python environment (.venv) — run `uv sync` in {d}\nOr switch to an older version that ships both in the version list above."),
    "eng.failPort": ("引擎端口已被占用，无法启动。请先释放该端口。",
                        "The engine port is already in use. Free the port and try again."),
    "eng.failWhy": ("引擎启动失败：{why}", "Engine failed to start: {why}"),
    "eng.failCode": ("引擎启动失败（退出码 {code}）", "Engine failed to start (exit code {code})"),
    "eng.stopping": ("执行停止命令：{cmd}", "Running stop command: {cmd}"),
    "eng.stoppingProc": ("正在结束引擎进程…", "Terminating engine process…"),
    "eng.stoppingNow": ("正在停止引擎，等待端口释放…", "Stopping the engine, waiting for the port to be released…"),
    "eng.stopDone": ("停止命令已执行，退出码 {code}", "Stop command finished with code {code}"),
    "eng.stopFailed": ("停止命令失败：{err}", "Stop command failed: {err}"),
    "eng.stopTimeout": ("等待端口释放超时，引擎进程可能仍在运行", "Timed out waiting for the port to be released; the engine process may still be running"),
    "eng.startQueued": ("正在启动引擎…", "Starting the engine…"),
    "eng.stopQueued": ("正在停止引擎…", "Stopping the engine…"),
    "eng.restartQueued": ("正在重启引擎（约 25 秒）…", "Restarting the engine (~25s)…"),
    "top.engStopping": ("正在停止引擎…", "Stopping the engine…"),
    "top.engRestarting": ("正在重启引擎…", "Restarting the engine…"),
    "top.engStopped": ("引擎已停止 · 可在「引擎」页重新启动", "Engine stopped · restart it on the Engine page"),
    "models.current": ("当前：{id}", "Current: {id}"),
    # 标题会剥掉量化后缀（-NVFP4），引擎里的 id 不会。两者不同时必须给出原文，
    # 否则用户会以为是两个不同的模型。
    "models.rawId": ("id：{v}", "id: {v}"),
    # 空态分两种，说的是两件不同的事：
    #   models.none    引擎在线、但 /v1/models 一条也没回（引擎那边确实没有模型）
    #   models.noneOff 引擎未运行、本机也没扫到权重文件（真的什么都没有）
    # 以前两者共用一句「引擎未返回模型列表」，引擎离线时等于把「本机没扫描」
    # 错说成「引擎没给」，与实际状态不符。
    "models.none": ("引擎未返回模型列表", "The engine returned no model list"),
    "models.noneOff": ("本机未发现模型权重文件", "No model weights found on this machine"),
    "models.offEng": ("当前引擎运行中", "Engine running"),
    "models.offIdle": ("引擎未运行", "Engine stopped"),
    "models.offNote": ("以下为本机扫描到的模型权重文件 · 引擎启动后显示加载状态",
                       "Model weights found on this machine · load status appears once the engine runs"),
    "models.offNote2": ("还有 {n} 个权重文件没写进引擎配置，点该行的「加入引擎配置」把它们加进去。",
                        "{n} weights files are not in the engine config yet. Use “Add to engine config” on those rows."),
    "models.offUse": ("加入引擎配置", "Add to engine config"),
    "models.onMissTitle": ("还有 {n} 个本机权重文件没写进引擎配置（现在就能加，重启引擎后生效）",
                           "{n} local weights files are not in the engine config yet (you can add them now; they take effect after an engine restart)"),
    "models.offUsed": ("已加入引擎配置", "In engine config"),
    "models.offDone": ("已写入 {name}，下次启动引擎时生效", "{name} was added; it takes effect the next time the engine starts"),
    "models.offFail": ("写入引擎配置失败：{e}", "Could not write the engine config: {e}"),
    "models.offAdvice": ("引擎运行时方才可加载与切换模型。", "Models can be loaded and switched once the engine is running."),
    "models.offOpenEng": ("前往「引擎」页", "Go to Engine"),
    "models.offOther": ("另有 {n} 项", "{n} more"),
    # "19 秒" / "25 秒" 用不换行空格（\u00a0）把数字和单位绑住：
    # 这行在 920px 处硬换行，普通空格会被当成断点，实测断成了"（约 19" +
    # "秒，配置里…"—— 数字和单位分到两行，读起来像两个数。
    # 换行用 \n 手动控制，不靠 wraplength 自动折。
    # 自动折行会在任意空格处断开，实测断成"（约" + "19 秒" —— 数字被推到
    # 行首、括号留在行尾，读起来像两个不相干的片段。
    "models.hint": ("同一引擎同时仅加载一个模型。切换时由引擎直接更换权重（约 19 秒，配置两个模型时实测稳定）；\n若切换失败，启动器将重启引擎并仅加载目标模型（约 25 秒）。启动时加载的模型由引擎配置中 models 的首条决定，\n可通过行右侧的「设为启动模型」修改。",
                    "One model is loaded at a time. A switch swaps the weights in place (~19 s, stable with two models configured);\nif that fails, the launcher restarts the engine on the target model (~25 s). The model listed first in the engine config loads at startup —\nuse \"Set as startup\" on a row to change that order."),
    "models.hintOff": ("引擎未运行时，此页列出本机扫描到的模型权重文件；加载、切换等操作需在引擎运行后进行。",
                       "While the engine is stopped, this page lists the model weights found on this machine; loading and switching require a running engine."),
    "models.boot": ("设为启动模型", "Set as startup"),
    "models.bootTag": ("启动时加载", "Loads at startup"),
    "models.bootAsk": ("将 {m} 设为启动时加载的模型？\n\n将调整 {p} 中 models 的顺序（当前文件先备份为 .bak），下次启动引擎时生效。正在运行的引擎不受影响。",
                       "Make {m} the model loaded at startup?\n\nThis reorders models in {p} (the current file is backed up to .bak) and takes effect the next time the engine starts. The running engine is not affected."),
    "models.bootDone": ("已将 {m} 设为启动模型，下次启动引擎时生效", "{m} is now the startup model; it loads the next time the engine starts"),
    "models.bootFail": ("改写配置失败：{e}", "Could not rewrite the config: {e}"),
    "models.bootNoCfg": ("未找到 basalt_config.json，无法设置启动模型",
                         "basalt_config.json not found; cannot set the startup model"),
    "models.onlyOne": ("引擎配置中仅此一个模型，切换需修改配置并重启",
                       "Only one model is configured; switching back needs a config edit and restart"),
    "models.singleModelNote": ("引擎已按单模型配置重启（仅加载 {m}）。原配置共 {n} 个模型，在「模型」页选择其他模型即可切换。",
                               "The engine restarted on a single-model configuration ({m}). The original configuration had {n} models; select another model on the Models page to switch back."),
    "models.refresh": ("刷新", "Refresh"),
    "models.updated": ("上次刷新 {t}", "Updated {t}"),
    "models.load": ("加载", "Load"),
    "models.unload": ("卸载", "Unload"),
    "models.switching": ("切换中…", "Switching…"),
    "models.busyLoad": ("正在切换到 {m}　已等待 {s} 秒　冷启动约 20–25 秒，请勿关闭窗口",
                        "Switching to {m}, {s}s elapsed. Cold start takes 20–25s, keep this window open."),
    "models.busyUnload": ("正在卸载 {m}　已等待 {s} 秒", "Unloading {m}, {s}s elapsed"),
    "models.busyDone": ("已切换到 {m}", "Switched to {m}"),
    "models.busyNote": ("{note} · 已等待 {s} 秒", "{note} · {s}s elapsed"),
    "models.busySlow": ("切换耗时超出预期（已 {s} 秒），仍在等待引擎响应…",
                        "Taking longer than expected ({s}s); still waiting for the engine…"),
    "models.restarting": ("引擎内切换模型未成功，正在重启引擎并加载目标模型…",
                          "In-place swap did not succeed; restarting the engine on the target model…"),
    "models.switchFailed": ("切换到 {m} 失败：请在「引擎」页点击「重启」，或查看日志",
                            "Switch to {m} failed: restart the engine from the Engine page, or check the log"),
    # 显存装不下的几种说法（引擎原话 + 下一步）。中文里数字与单位用 \u00a0 绑住。
    "models.noVram": ("切换到 {m} 失败：模型文件约 {w} GiB，而这台机器能给它的大约只有 {a} GiB（显卡空闲 {f} GiB − 预留 {r} GiB − 工作区约 {k} GiB）。\n它装不进当前显卡，调小上下文也救不了；请换更小的模型，或关掉占显存的程序后重试。",
                      "Switch to {m} failed: the model file is about {w} GiB but only about {a} GiB of VRAM can be given to it (free {f} GiB − reserve {r} GiB − workspace ~{k} GiB).\nIt does not fit this GPU at any context; pick a smaller model, or close programs using VRAM and retry."),
    "models.noVramWeights": ("切换到 {m} 失败：模型权重需要 {w} GiB，这张卡只剩 {f} GiB 空闲显存。\n它是 dense 模型，权重整份都要放进显存、不能像 MoE 那样把专家放内存；请换更小的模型或更大显存的卡。",
                              "Switch to {m} failed: the weights need {w} GiB but only {f} GiB of VRAM is free.\nIt is a dense model — the whole weight set must live on the card (no expert offload to RAM like MoE). Use a smaller model or a bigger GPU."),
    "models.noVramCtx": ("切换到 {m} 失败：上下文 {c} 至少要 {w} GiB 显存，这张卡只剩 {f} GiB 可用。\n请在引擎配置里调低该模型的 max-context（或改用更省的 kv，如 int8 / nvfp4），再切一次。",
                         "Switch to {m} failed: context {c} needs at least {w} GiB of VRAM but only {f} GiB is available.\nLower this model's max-context in the engine config (or use a smaller kv such as int8 / nvfp4), then switch again."),
    "models.failPort": ("旧引擎未能停止，端口仍被占用，已放弃切换；请稍后重试",
                        "The old engine did not stop and the port is still in use; switch aborted — try again shortly"),
    "models.failedHint": ("该模型加载失败，重试前需先重启引擎进程",
                          "The engine failed to load this model; restart the engine before retrying"),
    # 切换失败的原因分两种：引擎内部 swap 报错，或换完没变成 loaded。
    # 这两句会直接显示在模型页的失败提示里，必须随语言。
    "models.failSwap": ("引擎内部权重切换（swap）失败", "The engine's internal weight swap failed"),
    "models.failNotLoaded": ("加载完成后未进入已加载状态", "Did not reach the loaded state after loading"),
    "models.manual": ("手工添加", "Manual"),
    "models.unknown": ("引擎未列出", "Not listed"),
    "models.remove": ("移除", "Remove"),
    "models.add": ("补充模型", "Add model"),
    "models.addHint": ("填写模型 ID，例如 qwen4-35b-a3b",
                       "Type a model ID, e.g. qwen4-35b-a3b"),
    "models.addBtn": ("添加", "Add"),
    "models.vision": ("图像", "Vision"),
    "models.ctx": ("上下文 {n}", "Context {n}"),
    "models.reasoning": ("推理 {n} 档", "{n} reasoning levels"),
    "models.status.loaded": ("已加载 · 当前", "Loaded · current"),
    "models.status.loading": ("加载中", "Loading"),
    "models.status.starting": ("启动中", "Starting"),
    "models.status.failed": ("加载失败", "Load failed"),
    "models.status.asleep": ("休眠", "Asleep"),
    "models.status.unloaded": ("未加载", "Unloaded"),
    "tab.req": ("请求", "Requests"),
    "tab.logs": ("日志", "Logs"),
    "tab.chat": ("对话", "Chat"),
    "tab.bench": ("基准", "Benchmark"),
    "tab.docs": ("文档", "Docs"),
    "tab.tools": ("工具", "Tools"),
    "tab.set": ("设置", "Settings"),
    "set.appearance": ("外观", "Appearance"),
    "set.appearanceSub": ("主题与界面语言。修改立即生效，选择保存在配置文件里。",
                          "Theme and interface language. Changes apply immediately and are saved."),
    "set.theme": ("主题", "Theme"),
    "set.themeHint": ("浅色或深色界面", "Light or dark interface"),
    "set.themeLight": ("浅色", "Light"),
    "set.themeDark": ("深色", "Dark"),
    "set.lang": ("界面语言", "Language"),
    "set.langHint": ("中文 / English", "Chinese / English"),
    "set.langZh": ("中文", "中文"),
    "set.langEn": ("English", "English"),
    "set.window": ("窗口与启动", "Window & startup"),
    "set.scale": ("界面缩放", "Interface scale"),
    "set.scaleHint": ("默认跟随系统缩放。字体偏小时可在此额外放大，立即生效。",
                      "Follows the system scale by default. Increase it if text looks too small; applies immediately."),
    "set.scaleAuto": ("跟随系统", "Follow system"),
    "set.windowSub": ("关闭窗口时的行为与开机自启。", "What closing the window does, and starting with Windows."),
    "set.close": ("关闭窗口时", "When closing the window"),
    "set.closeHint": ("决定关掉窗口后引擎是否继续运行", "Whether the engine keeps running after the window closes"),
    "set.closeAsk": ("每次询问", "Ask"),
    "set.closeHide": ("保留后台", "Keep running"),
    "set.closeExit": ("退出并停止", "Exit & stop"),
    "set.autostart": ("开机自启", "Start with Windows"),
    "set.autostartHint": ("登录后自动启动启动器（写入当前用户启动项，无需管理员）",
                          "Launch the launcher at sign-in (current-user startup entry, no admin)"),
    # 概览副行的「最佳记录」与模型库的体积/元数据说明（v1.2.9 加）
    "ov.lastDecode": ("上次 {n} tok · {s} s", "Last {n} tok · {s} s"),
    "ov.lastPrefill": ("上次读入 {n} tok · {s} s", "Last read {n} tok · {s} s"),
    "ov.noLast": ("尚无上次请求记录", "No previous request yet"),
    "ov.noBest": ("尚无最快记录", "No best record yet"),
    # 概览副行（未发版改动）：最快一次的速度 + 用时 + 那次的 token 数
    "ov.bestDecode": ("最快 {v} tok/s · {n} tok 用时 {s} s", "Best {v} tok/s · {n} tok in {s} s"),
    "ov.bestPrefill": ("最快 {v} tok/s · {n} tok 用时 {s} s", "Best {v} tok/s · {n} tok in {s} s"),
    "ov.bestSpeed": ("最快 {v} tok/s", "Best {v} tok/s"),
    "ov.noteDec": ("用时=该次生成耗时，不含首字等待", "time = generation time of that run"),
    "ov.notePre": ("用时=该次读入耗时，不含队列等待", "time = prompt read time of that run"),
    "lib.sizeRepo": ("体积取自仓库文件清单，以下载页为准", "Size from the repository file listing"),
    "lib.sizeDoc": ("体积取自模型文档所述", "Size stated in the model doc"),
    "lib.sizeFromHub": ("体积取自仓库文件清单", "Size from the repository file listing"),
    "lib.sizeChecking": ("正在查仓库文件清单…", "Checking the repository file listing…"),
    "lib.sizeNoRepo": ("体积未显示：模型文档没有给出这个包的体积，也没有给出对应的仓库", "No size shown: the model doc states no size for this pack and no repository"),
    "lib.sizeNoRepoShort": ("文档未给体积，也没有对应仓库", "no size in the doc, no repository"),
    "lib.sizePackMissing": ("文档写的默认包在仓库里没找到", "the default pack named in the doc is not in the repository"),
    "lib.sizeRepoFail": ("仓库查询失败", "repository lookup failed"),
    "lib.sizeNotFound": ("当前没有默认包（文档写明未发布），显示的是仓库里最大的 .basalt", "no default pack (doc says none is published); showing the largest .basalt in the repo"),
    "lib.sizeManyPacks": ("默认包 {pack} 未写入体积；仓库有 {n} 个包，可在「按仓库下载」里写 repo:文件名.basalt 下载其中一个", "the doc states no size for {pack}; the repo has {n} packs, download one via Download by repo with repo:file.basalt"),
    "lib.sizeSingle": ("文档未写体积；仓库里只有 {pack} 一个包，显示的是它的真实体积", "no size in the doc; the repo has a single pack {pack}, so its real size is shown"),
    "lib.ctxUnspec": ("文档未给出", "not stated in the doc"),
    "lib.near": ("读取量", "reads"),
    "set.conn": ("连接", "Connection"),
    "set.connSub": ("引擎地址与 API 密钥在「服务 → 接入指南」里设置。", "Engine address and API key are set under Service → Connect your tools."),
    "set.connGo": ("前往服务页设置连接…", "Open Service → connection settings…"),
    "set.upstream": ("引擎地址", "Engine address"),
    "set.upstreamHint": ("本机 127.0.0.1 时可直接管理引擎进程", "A loopback address also lets this app manage the engine"),
    "set.key": ("API 密钥", "API key"),
    "set.keyHint": ("仅显示首尾，完整内容在配置里", "Only the ends are shown; the full value is in the config"),
    "set.mode": ("使用方式", "Mode"),
    "set.modeLocal": ("本机部署", "Local engine"),
    "set.modeClient": ("远程客户端", "Remote client"),
    "set.connEdit": ("编辑连接…", "Edit connection…"),
    "set.engine": ("引擎与守护", "Engine & watchdog"),
    "set.engineSub": ("守护脚本（keep_serve.py）的运行状态，用于在引擎异常退出时自动重启。", "Status of the watchdog script (keep_serve.py), which restarts the engine if it exits unexpectedly."),
    "set.wd": ("守护进程", "Watchdog"),
    "set.wdHint": ("守护进程持续监测引擎健康状态，异常时自动重启", "The watchdog monitors engine health and restarts it on failure"),
    "set.wdOk": ("运行中", "Running"),
    "set.wdNa": ("未运行", "Not running"),
    "set.wdStop": ("停止守护", "Stop watchdog"),
    "set.wdStart": ("启动守护", "Start watchdog"),
    "set.wdStopping": ("正在停止守护…", "Stopping watchdog…"),
    "set.wdStarting": ("正在启动守护…", "Starting watchdog…"),
    "set.est": ("当前占用", "Current usage"),
    "set.estSub": ("本机显存、内存与模型所在盘此刻的实际占用", "Live VRAM, RAM and model-drive usage on this machine"),
    "set.estVram": ("显存", "VRAM"),
    "set.estRam": ("内存", "RAM"),
    # 这一行量的是模型所在那块盘整盘已用空间，不是模型文件加起来的大小 ——
    # 写成「模型文件」会让人以为 693 GiB 全是模型。
    "set.estDisk": ("硬盘（模型所在盘）", "Disk (model drive)"),
    "set.estVramHint": ("引擎会按可用显存自动缩减 KV 缓存与上下文；显存较小仅降低生成速度，不影响运行。",
                        "The engine shrinks KV cache and context to fit available VRAM; less VRAM only lowers speed, it does not prevent running."),
    "set.estNone": ("模型未加载，无法估算", "No model loaded; nothing to estimate"),
    "set.params": ("启动参数与推荐值", "Engine parameters & suggestions"),
    "set.paramsSub": ("这里列的是启动引擎时写进配置文件的两个数：左列是当前值，右列是按本机硬件算的推荐值。",
                      "These are the values written to the engine config at launch: current value on the left, recommended value computed from this machine on the right."),
    "set.reserveVram": ("显存预留", "VRAM reserve"),
    "set.reserveRam": ("内存预留", "RAM reserve"),
    "set.resident": ("专家常驻预算（MoE）", "Resident expert budget (MoE)"),
    "set.ctx": ("上下文（max-context）", "Context (max-context)"),
    "set.mib": ("MiB", "MiB"),
    "set.gib": ("GiB", "GiB"),
    "set.rec": ("推荐值", "Suggested"),
    "set.cur": ("当前值", "Current"),
    "set.recNotSet": ("未设置", "Not set"),
    "set.recBasis": ("推荐依据", "Based on"),
    "set.recBasisTxt": ("本机显存 {vg} GiB、内存 {rg} GiB，按“每个模型按当前配置的 max-context/KV 已分配这组预留”估算。",
                        "This machine has {vg} GiB VRAM and {rg} GiB RAM; the suggested values are sized against the max-context and KV precision in the config."),
    "set.recScope": ("以上推荐值针对：{m}", "Suggested values above are for: {m}"),
    "set.recScopeAll": ("多个模型的 max-context 分别看引擎页每个模型的 max-context 字段；上面的「应用推荐值」会写到每一个模型。",
                        "Each model has its own max-context (see the Engine page); “Apply recommended values” writes it into every model."),
    "set.recScopeNone": ("以上推荐值针对：当前配置里的第一个模型（{m}）", "Suggested values above are for: the first model in the config ({m})"),
    "set.recApply": ("把推荐值写进引擎配置（重启引擎后生效）", "Write recommended values to the engine config (takes effect after restart)"),
    "set.applyRec": ("应用推荐值", "Apply recommended values"),
    "set.noEngineCfg": ("未找到引擎配置文件，无法写入", "Engine config not found — cannot write"),
    "set.recApplied": ("已写入引擎配置（重启引擎后生效）", "Written to engine config (takes effect after restart)"),
    "set.recWhy": ("预留 = 留给桌面与其他程序的余量；预留越多，引擎能用的显存 / 内存越少。\n「专家常驻预算」只对 MoE 模型有意义：它决定多少专家常驻内存，dense（稠密）模型会忽略这一项。",
                   "Reserve is headroom for the desktop and other apps; more reserve leaves less for the engine.\nResident expert budget only matters for MoE models — dense models ignore it."),
    "set.autoModel": ("启动时自动运行", "Auto-load on start"),
    "set.autoModelHint": ("启动器连接引擎后自动加载所选模型（仅限已安装的模型）", "Load the selected model automatically once the engine is reachable (installed models only)"),
    "set.autoModelNone": ("不自动", "Off"),
    "set.autoModelDone": ("已自动加载 {m}", "Loaded {m} automatically"),
    "set.saved": ("已保存", "Saved"),
    "set.autostartFail": ("写入开机启动项失败", "Failed to write the startup entry"),
    "set.wdStopped": ("已停止 {n} 个守护进程", "Stopped {n} watchdog process(es)"),
    "set.wdNan": ("未检测到运行中的守护进程", "No running watchdog process detected"),
    "set.wdNoCmd": ("未配置守护启动命令（watchdog_start_cmd）", "No watchdog start command configured (watchdog_start_cmd)"),
    # ---------- 启动器自更新（未发版改动） ----------
    "set.upd": ("启动器更新", "Launcher updates"),
    "set.updSub": ("自动检查新版本：GitHub Releases。有新版时顶栏会出现「发现新版本」提示，可一键下载并重启更新。",
                   "Checks GitHub Releases automatically. When a newer version is out, the top bar shows an update notice: download, restart, done."),
    "set.updVer": ("当前版本", "Current version"),
    "set.updAuto": ("启动时自动检查更新", "Check for updates on startup"),
    "set.updAutoHint": ("每次启动后检查一次（结果缓存 24 小时，不频繁联网）", "Runs once per launch (result cached for 24 h)"),
    "set.updCheck": ("检查更新", "Check for updates"),
    "set.updChecking": ("正在检查…", "Checking…"),
    "set.updLatest": ("已是最新版本", "Up to date"),
    "set.updAvail": ("发现新版本 {v}（当前 {cur}）", "New version {v} available (current {cur})"),
    "set.updFail": ("检查失败（网络不可用或 GitHub 无法访问）", "Check failed (offline or GitHub unreachable)"),
    "set.updSource": ("源码运行中，无法自动替换 exe；请到发布页下载新版本。",
                      "Running from source — cannot replace the exe automatically; download the release manually."),
    "set.updDl": ("下载并更新", "Download & update"),
    "set.updDlBusy": ("正在下载新版本… {p}%", "Downloading update… {p}%"),
    "set.updDlFail": ("下载失败：{e}", "Download failed: {e}"),
    "set.updReady": ("新版本 {v} 已下载，重启即可完成更新。", "Version {v} is downloaded — restart to finish updating."),
    "set.updRestart": ("立即重启并更新", "Restart & update now"),
    "set.updRestarting": ("正在重启完成更新…", "Restarting to finish the update…"),
    "set.updRestartFail": ("无法启动更新程序：{e}", "Could not start the updater: {e}"),
    "set.updPage": ("打开发布页", "Open release page"),
    "set.updSkipped": ("此版本已忽略", "skipped"),
    "set.updToday": ("上次检查：今天", "Last checked: today"),
    "top.upd": ("发现新版本 {v}", "Update {v} available"),
    "top.updTip": ("点击查看：下载并更新到 {v}", "Click to view: download and update to {v}"),
    "top.updDismiss": ("忽略此版本", "Skip this version"),
    "upd.title": ("发现新版本", "Update available"),
    "upd.sub": ("当前 {cur} → 最新 {new}（发布于 {date}）", "Current {cur} → latest {new} (released {date})"),
    "upd.subNoDate": ("当前 {cur} → 最新 {new}", "Current {cur} → latest {new}"),
    "upd.notes": ("更新内容", "What's new"),
    "upd.notesMore": ("说明较长，仅显示前 14 行；完整内容见发布页。", "Long notes: showing the first 14 lines — see the release page for the rest."),
    "upd.size": ("安装包体积", "Download size"),
    "upd.sizeUnk": ("未知", "unknown"),
    "upd.dl": ("下载并更新", "Download & update"),
    "upd.later": ("稍后", "Later"),
    "upd.done": ("下载完成，点击「立即重启并更新」完成替换。", "Download finished. Click “Restart & update now” to swap the files."),
    "upd.dlFail": ("下载失败：{e}", "Download failed: {e}"),
    "upd.noAsset": ("该版本没有可用的 Windows 安装包，请到发布页手动下载。",
                    "This release has no Windows asset; download it from the release page."),
    "upd.psInBox": ("下载的安装包已校验（{name}，{size}）。\n更新程序会在启动器退出后把旧文件改名为 .old 并替换为新文件，随后自动重新打开启动器。",
                    "The downloaded package was verified ({name}, {size}).\nAfter the launcher exits, the updater renames the old file to .old, swaps in the new one, and reopens the launcher."),
    "upd.psInBoxSrc": ("源码运行中：无法自动替换 exe。可到发布页手动下载：", "Running from source: cannot replace the exe automatically. Download from the release page:"),
    "upd.close": ("关闭", "Close"),
    "upd.restart": ("立即重启并更新", "Restart & update now"),
    "upd.restarting": ("正在重启完成更新…", "Restarting to finish the update…"),
    "upd.restartFail": ("无法启动更新程序：{e}", "Could not start the updater: {e}"),
    "upd.dling": ("正在下载新版本… {p}%", "Downloading update… {p}%"),
    "upd.sizeFmt": ("{mb} MB", "{mb} MB"),
    "upd.dlBtn": ("后台下载", "Download in background"),
    "upd.bgHint": ("下载在后台进行，进度显示在顶栏按钮上；完成后会提示重启更新。",
                   "The download runs in the background — progress shows on the top-bar button, and you'll be prompted to restart when it finishes."),
    "upd.restartNeed": ("新版本 {v} 已下载，重启即可完成更新。", "Version {v} is downloaded — restart to finish updating."),
    "upd.versionFmt": ("v{v}", "v{v}"),
    "top.updDling": ("下载新版本 {v}… {p}%", "Downloading {v}… {p}%"),
    "top.updReady": ("新版本 {v} 已就绪 · 点击重启更新", "Update {v} ready · click to restart"),
    "top.updRestartTip": ("点击完成更新：重启并替换为新版本 {v}", "Click to finish: restart and switch to {v}"),
    "set.updRestartSrc": ("源码运行中：新版本已下载到 {p}，但无法自动替换当前 Python 进程。",
                          "Running from source: the new build was saved to {p}, but the running Python process cannot be replaced automatically."),
    "set.updRestartNow": ("重启更新", "Restart & update"),
    "set.note": ("这些设置保存在启动器数据目录（basalt-launcher-data）的 basalt-launcher.json 中。命令行参数与环境变量（如 --upstream、BASALT_*）优先于配置文件。",
                 "These settings are stored in basalt-launcher.json inside the launcher data folder (basalt-launcher-data). Command-line flags and BASALT_* environment variables take precedence."),

    "nav.system": ("系统", "System"),
    "nav.work": ("工作台", "Work"),

    # ---- 环境自检（check_env）----
    "chk.title": ("环境自检", "Environment check"),
    "chk.sub": ("引擎、依赖、显存与端口", "Engine, dependencies, VRAM and port"),
    "chk.rerun": ("重新检测", "Check again"),
    "chk.again": ("重新检测", "Re-check"),
    "chk.wait": ("正在检测…", "Checking…"),
    "chk.k.engine": ("推理引擎", "Inference engine"),
    "chk.k.python": ("引擎依赖 · Python", "Engine dependency · Python"),
    "chk.k.gpu": ("显卡", "GPU"),
    "chk.k.memory": ("显存 + 内存", "VRAM + RAM"),
    "chk.k.port": ("服务端口", "Service port"),
    "chk.d.noEngineDir": ("未配置引擎目录", "No engine directory configured"),
    "chk.h.installEngine": ("在「引擎」页安装或指向 basalt-v*-windows-x64 目录",
                            "Install one on the Engine page, or point at a basalt-v*-windows-x64 folder"),
    "chk.d.noPython": ("找不到可用的 Python", "No usable Python found"),
    "chk.h.installPython": ("安装 Python 3.12+ 并装好引擎依赖",
                            "Install Python 3.12+ and the engine dependencies"),
    "chk.d.noGpu": ("nvidia-smi 不可用或没有 NVIDIA 显卡",
                    "nvidia-smi is unavailable or there is no NVIDIA GPU"),
    "chk.d.gpuLine": ("{name} · 显存 {mib} MiB · 驱动 {drv}",
                      "{name} · VRAM {mib} MiB · driver {drv}"),
    "chk.d.freeMem": ("显存空闲 {v} GiB · 内存可用 {r} GiB",
                      "{v} GiB VRAM free · {r} GiB RAM available"),
    "chk.d.portFree": ("{p} 空闲", "{p} is free"),
    "chk.d.portBasalt": ("{p} 由 Basalt 占用（{m}）", "{p} is used by Basalt ({m})"),
    "chk.d.portBusy": ("{p} 被别的程序占用", "{p} is used by another program"),
    "chk.h.changePort": ("在启动参数里换一个端口", "Pick another port in the engine parameters"),

    # ---- 引擎版本（installed list + latest）----
    "ev.title": ("引擎版本", "Engine versions"),
    "ev.sub": ("已安装的引擎目录与最新发行版", "Installed engine folders and the latest release"),
    "ev.rescan": ("重新扫描", "Rescan"),
    "ev.none": ("未发现已安装的引擎目录", "No installed engine folder found"),
    "ev.scanning": ("正在扫描已安装的引擎版本…", "Scanning for installed engine versions…"),
    "ev.active": ("当前使用", "In use"),
    "ev.switchedBroken": ("已切到 {v}，但它缺：{miss} —— 点启动前请先补齐", "Switched to {v}, but it lacks: {miss} — fix this before starting"),
    "ev.switched": ("已切换到 {v}", "Switched to {v}"),
    "ev.newest": ("最新", "Newest"),
    "ev.missPy": ("缺少 .venv", "no .venv"),
    "ev.missCuBLAS": ("缺少 cuBLAS 13 DLL", "no cuBLAS 13 DLL"),
    "ev.missHint": ("切换后需先补齐：{miss}", "Fix after switching: {miss}"),
    "ev.use": ("设为当前", "Use this"),
    "ev.switchBtn": ("切换", "Switch"),
    "ev.del": ("卸载", "Uninstall"),
    "ev.delAsk": ("确定卸载 {n}？整个目录会被删除，此操作不可撤销。",
                  "Uninstall {n}? The whole folder is deleted and this cannot be undone."),
    "ev.delActive": ("{n} 是当前使用的版本，卸载前会自动切换到 {to}。",
                     "{n} is the version in use. The launcher will switch to {to} before uninstalling."),
    "ev.delOnly": ("{n} 是本机唯一已装的引擎，卸载后就没有引擎可用了。请先安装另一个版本。",
                   "{n} is the only engine installed on this machine. Install another version first."),
    "ev.delRunning": ("引擎正在运行（来自 {n}）。请先停止引擎再卸载。",
                      "The engine is running from {n}. Stop it before uninstalling."),
    "ev.deleted": ("已卸载 {n}", "Uninstalled {n}"),
    "ev.delErr": ("卸载 {n} 失败：{e}", "Uninstalling {n} failed: {e}"),
    "ev.startBroken": ("{v} 缺少 {miss}，启动会立刻失败。请先补齐运行依赖，或在「引擎版本」里切到带完整环境的版本。",
                       "{v} lacks {miss} and would fail to start. Fix the runtime dependencies first, or switch to a version with a complete runtime in “Engine versions”."),
    "ev.useTag": ("切换到此版本", "Switch to this version"),
    "ev.unknown": ("未知", "unknown"),
    "ev.install": ("安装 {v}", "Install {v}"),
    "ev.groupInstalled": ("已安装的版本", "Installed versions"),
    "ev.groupLatest": ("上游最新版本", "Latest release upstream"),
    "ev.upToDateSub": ("当前引擎已是最新", "Your engine is up to date"),
    "ev.newerLocalSub": ("本机已有此版本，可直接切换使用", "This version is already on this machine; switch to it directly"),
    "ev.cardLatest": ("上游最新：{v}", "Latest upstream: {v}"),
    "ev.cardLocal": ("当前：{cur}", "Current: {cur}"),
    "ev.switchUsable": ("先切到 v{v}", "Switch to v{v} instead"),
    "ev.switchUsableSub": ("本机还有带完整运行环境的旧版本，可先用它启动", "An older version with a complete runtime is available and can start now"),
    "ev.newerLocalBroken": ("上游最新 {v} 已在本机，但缺运行依赖，切过去起不来", "Latest {v} is on this machine but lacks runtime dependencies; it will not start"),
    "ev.newerLocalLine": ("上游最新 {v} 已在本机，可直接切换",
                          "Latest upstream release {v} is already on this machine; switch to it directly"),
    "ev.unknownLine": ("当前 {cur} · 暂未查到上游版本号", "Current {cur} · upstream version not available"),
    "ev.skippedHint": ("已暂缓，可稍后从上方重新检测", "Postponed; check again any time"),
    # ---- 缺件怎么修（引擎自检）----
    "ev.doctor": ("引擎自检", "Engine self-check"),
    "ev.fixTitle": ("这个版本现在起不来", "This version cannot start"),
    "ev.fixIntro": ("点「一键修复」，程序自己做完下面这些：",
                    "Press \"Fix automatically\" and the launcher does all of this:"),
    "ev.fixWillVenv": ("自动装好 uv，并按引擎自带的 uv.lock 建好 .venv",
                       "install uv and create .venv from the engine's uv.lock"),
    "ev.fixWillCublas": ("自动补齐 CUDA 13 cuBLAS 动态库（本机别的版本有就复制，没有就自动下载）",
                         "install the CUDA 13 cuBLAS libraries (copied from another local version, or downloaded)"),
    "ev.fixOpen": ("打开引擎目录", "Open engine folder"),
    "ev.fixDoctorBusy": ("正在运行引擎自检…", "Running the engine self-check…"),
    "ev.fixDoctorOk": ("引擎自检通过：当前环境可以启动。",
                       "Engine self-check passed: it can start in this environment."),
    "ev.fixDoctorPy": ("引擎自检：Python 环境不完整（{p}）。",
                       "Engine self-check: the Python environment is incomplete ({p})."),
    "ev.fixDoctorCublas": ("引擎自检：找不到 cuBLAS 13。",
                           "Engine self-check: cuBLAS 13 was not found."),
    "ev.fixDoctorFail": ("引擎自检没能运行：{e}",
                         "The engine self-check could not run: {e}"),
    "ev.fixDoctorOther": ("引擎自检：{m}", "Engine self-check: {m}"),
    "ev.fixAuto": ("一键修复", "Fix automatically"),
    "ev.fixBusy": ("修复正在进行中…", "A fix is already running…"),
    "ev.fixStepUv": ("正在自动安装 uv（装在用户目录，不动系统环境）",
                     "Installing uv automatically (user folder, system untouched)"),
    "ev.fixStepVenv": ("正在按 uv.lock 建 .venv，首次可能要几分钟",
                       "Creating .venv from uv.lock; the first run may take a few minutes"),
    "ev.fixStepCublas": ("正在补齐 cuBLAS 13 动态库",
                         "Installing the cuBLAS 13 libraries"),
    "ev.fixStepCheck": ("正在复检", "Re-checking"),
    "ev.fixDone": ("已修好，引擎自检通过，可以启动了",
                   "Fixed; the engine self-check passed and it can start"),
    "ev.fixDonePartial": ("修复做完了，但引擎自检还有没通过的项目",
                          "The fix ran, but the engine self-check still reports failures"),
    "ev.fixFail": ("修复失败：{e}", "Fix failed: {e}"),
    "ev.fixUvFail": ("自动安装 uv 失败：{e}", "Automatic uv installation failed: {e}"),
    "ev.fixNothing": ("没有可自动修复的项", "Nothing to fix automatically"),
    "lib.searchPh": ("搜模型名，例如 Muse Glimmer", "Search a model name, e.g. Muse Glimmer"),
    "lib.search": ("搜索", "Search"),
    "lib.searchClear": ("清除搜索", "Clear search"),
    "lib.searching": ("正在搜索「{k}」…", "Searching for \"{k}\"…"),
    "lib.searchGot": ("搜索「{k}」：{n} 条", "{n} results for \"{k}\""),
    "lib.searchNone": ("没搜到「{k}」，换个关键词试试", "Nothing found for \"{k}\" — try another keyword"),
    "lib.searchEmpty": ("先输入模型名再搜索", "Type a model name first"),
    "lib.fit.notBasalt": ("非 basalt 格式", "Not basalt format"),
    "lib.p.notBasalt": ("这个仓库不是 basalt 格式（{repo}），引擎跑不了，所以不给下载",
                        "This repo is not in basalt format ({repo}); the engine cannot run it, so no download is offered"),
    "ev.readyStart": ("引擎安装已就绪，请启动引擎",
                      "The engine is installed and ready — start it"),
    "ev.switchTo": ("切换到 {v}", "Switch to {v}"),
    "ev.readyRunning": ("引擎已在运行", "The engine is running"),
    # ---- 检测更新 / 更新预览 ----
    "ev.check": ("检测更新", "Check for updates"),
    "ev.checking": ("正在检查更新…", "Checking for updates…"),
    "ev.checkFail": ("无法连接版本服务器，请稍后重试", "Could not reach the release server; try again later"),
    "ev.latestLine": ("上游最新：{v} · 当前：{cur}", "Latest upstream: {v} · current: {cur}"),
    "ev.upToDateBroken": ("已是最新 {v}，但当前这份缺：{miss} —— 修好前启动会失败", "Up to date ({v}) but this copy lacks: {miss} — starting will fail until fixed"),
    "ev.upToDateLine": ("已是最新版本 {v}", "Up to date ({v})"),
    "ev.previewTitle": ("引擎更新预览", "Engine update preview"),
    "ev.p.ver": ("版本", "Version"),
    "ev.p.date": ("发布日期", "Published"),
    "ev.p.pkg": ("安装包", "Package"),
    "ev.p.dir": ("安装目录", "Install location"),
    "ev.p.unknown": ("未知", "Unknown"),
    "ev.p.notes": ("更新内容", "Release notes"),
    "ev.p.noNotes": ("上游未提供更新说明，可查看发行说明页了解详情。",
                     "No release notes were provided upstream; see the release page for details."),
    "ev.p.busy": ("引擎正在运行：更新将先停止引擎，安装完成后自动启动新版本。",
                  "The engine is running: the update stops it first and starts the new version automatically when done."),
    "ev.p.idle": ("引擎未运行：安装完成后新版本将设为当前版本。",
                  "The engine is not running: the new version will be set as current after installation."),
    "ev.p.keep": ("现有版本与配置均保留，可随时切回。",
                  "Existing versions and configuration are kept; you can switch back at any time."),
    "ev.update": ("立即更新", "Update now"),
    "ev.switchOnly": ("已安装 · 直接切换", "Installed · switch now"),
    "ev.installedTag": ("已安装", "Installed"),
    "ev.later": ("暂不更新", "Not now"),
    "ev.notesGo": ("查看完整发行说明", "Full release notes"),
    "ev.dl": ("正在下载更新包", "Downloading update"),
    "ev.dlNoTotal": ("已下载 {done}（总大小未知）", "{done} downloaded (total size unknown)"),
    "ev.dlRate": ("速度 {r}", "{r}"),
    "ev.unzip": ("正在解压安装", "Extracting"),
    "ev.switching": ("正在切换到新版本…", "Switching to the new version…"),
    "ev.done": ("已更新至 {v}", "Updated to {v}"),
    "ev.doneRestart": ("已更新至 {v}，引擎正在启动", "Updated to {v}; the engine is starting"),
    "ev.cancelled": ("更新已取消", "Update cancelled"),
    "ev.fail": ("更新失败：{e}", "Update failed: {e}"),
    "ev.failRetry": ("重试", "Retry"),

    # ---- 省钱统计（savings）----
    # ---- 省钱统计（三张指标卡 + 按日柱状图） ----
    "sav.title": ("今日省下", "Saved"),
    "sav.noToday": ("今日暂无请求", "No requests today"),
    "sav.reqCount": ("今天 {n} 次请求", "{n} request{s} today"),
    "sav.sub": ("按官方 API 定价折算 · 价格表保存在本地，可编辑",
                "Valued at official API prices; the price table is stored locally and can be edited."),
    "sav.ov": ("今日省下 ¥{v}", "Saved ¥{v} today"),
    "sav.money": ("估算花费", "Estimated spend"),
    "sav.reqs": ("API 请求", "Requests"),
    "sav.tokens": ("Tokens", "Tokens"),
    "sav.unit": ("元", "CNY"),
    "sav.unitReq": ("次", "requests"),
    "sav.total": ("近 7 天合计 {v}", "{v} over 7 days"),
    "sav.avg": ("日均 {v}", "{v} / day"),
    "sav.vs": ("比昨天 {v}", "{v} vs yesterday"),
    "sav.vsUp": ("比昨天 +{v}", "+{v} vs yesterday"),
    "sav.vsDown": ("比昨天 -{v}", "-{v} vs yesterday"),
    "sav.vsSame": ("与昨天持平", "Same as yesterday"),
    "sav.best": ("最高 {d} · {v}", "Best {d} · {v}"),
    "sav.chart": ("每日花费", "Daily spend"),
    "sav.edit": ("编辑价格", "Edit prices"),
    "sav.save": ("保存价格", "Save prices"),
    "sav.close": ("收起", "Close"),
    "sav.saved": ("价格已保存", "Prices saved"),
    "sav.bad": ("价格表格式有误：{e}", "Invalid price table: {e}"),
    "sav.note": ("价格表：{p}", "Price table: {p}"),
    "sav.tip": ("{d}  ·  ¥{v}  ·  {r} 次请求  ·  {t} tokens",
                "{d}  ·  ¥{v}  ·  {r} requests  ·  {t} tokens"),
    "sav.tipEmpty": ("{d}  ·  无请求", "{d}  ·  no requests"),
    "sav.today": ("今天", "Today"),
    "sav.range": ("最近 7 天", "Last 7 days"),
    "sav.chartTitle": ("今日统计", "Today at a glance"),
    "sav.reqsSub": ("近 7 天 {n} 次 · {d} 天有请求", "{n} in 7 days · {d} active days"),
    "sav.tokSub": ("近 7 天 {t} tokens", "{t} tokens in 7 days"),
    "sav.noData": ("暂无按日请求记录 · 产生请求后，此处将显示每日柱状图",
                   "No daily records yet; the daily chart appears once requests are served."),
    "sav.daysEmpty": ("近 7 天中有 {d} 天无记录（引擎重启会清空内存里的请求记录，历史用量已按天保存）",
                      "{d} of the last 7 days have no records (the engine clears its in-memory request list on restart; daily history is now saved)"),
    "sav.yestEmpty": ("昨天无记录，不与昨天比较",
                      "No records for yesterday, so no comparison"),
    "sav.memOnly": ("之前的日子显示为空，是因为引擎只在内存里保留最近 100 条请求（重启即清空）；启动器现已按天保存用量历史，之后每天都会保留。",
                    "Earlier days look empty because the engine keeps only the last 100 requests in memory (cleared on restart); the launcher now saves usage history per day, so future days are kept."),

    # ---- 热门榜单（hub_hot）----
    "hot.title": ("社区热门", "Popular in the community"),
    "hot.sub": ("按下载量排序的 Basalt 模型仓库", "Basalt model repos ranked by downloads"),
    "hot.refresh": ("刷新榜单", "Refresh"),
    "hot.loading": ("正在抓取榜单…", "Fetching leaderboard…"),
    "hot.none": ("暂无榜单数据", "No leaderboard data"),
    "hot.off": ("离线或源不可达", "Offline or source unreachable"),
    "hot.dl": ("下载", "downloads"),

    # ---- 推荐预设（实测指标条）----
    "set.presetNone": ("当前模型与显存档没有匹配的实测预设", "No measured preset for this model and VRAM tier"),
    "set.presetDecode": ("解码", "Decode"),
    "set.presetPrompt": ("预填充", "Prompt"),
    "set.presetTtft": ("首 token 延迟", "TTFT"),
    "set.presetBase": ("基线", "baseline"),

    # ---- 占用预估（planner）----
    "plan.title": ("占用预估", "Memory plan"),
    "plan.sub": ("按当前参数把权重与专家分到显存 / 内存 / 硬盘", "Weights and experts across VRAM / RAM / disk"),
    "plan.gpu": ("显卡", "GPU"),
    "plan.ram": ("内存", "RAM"),
    "plan.disk": ("硬盘 · 按需读取", "Disk · on demand"),
    "plan.used": ("已占", "used"),
    # toolkit.plan() 的英文原文按模板翻成中文，模板见 _PLAN_T。
    "plan.lbl.weights": ("固定权重", "fixed weights"),
    "plan.lbl.expertCache": ("专家缓存 · {n}", "expert cache · {n}"),
    "plan.lbl.kv": ("KV（{kv} · {ctx} 上下文）", "KV ({kv} · {ctx} ctx)"),
    "plan.lbl.otherGraph": ("其他程序 / 计算图", "other programs / graph"),
    "plan.lbl.resident": ("常驻专家 · {n}", "resident experts · {n}"),
    "plan.lbl.kvStream": ("KV 流式读取", "KV streaming"),
    "plan.lbl.reserve": ("系统预留", "system reserve"),
    "plan.lbl.other": ("其他程序", "other programs"),
    "plan.lbl.onDisk": ("硬盘上的专家 · {n}", "experts on disk · {n}"),
    "plan.lbl.ple": ("n-gram 表（PLE）", "n-gram table (PLE)"),
    "plan.v.failT": ("重启后显存装不下固定权重", "VRAM cannot fit fixed weights after restart"),
    "plan.v.warnT": ("还有 {n} 个专家要回读文件", "{n} experts left to read from file"),
    "plan.v.okT": ("全部专家都放得进显存 + 内存", "all experts fit in VRAM + RAM"),
    "plan.v.failM": ("需要 {need} GiB（权重 {w} + KV {kv}），只剩 {free} GiB",
                     "need {need} GiB (weights {w} + KV {kv}), only {free} GiB free"),
    "plan.v.warnM": ("显存放 {vg} 个、内存放 {rg} 个，另有 {dg} 个（{dgib} GiB）只能放硬盘",
                     "VRAM holds {vg}, RAM holds {rg}, {dg} ({dgib} GiB) only fit on disk"),
    "plan.v.okM": ("显存 {vg} 个、内存 {rg} 个，运行时不回读文件",
                   "VRAM {vg}, RAM {rg}, no expert file reads at run time"),
    "plan.t.lowerCtx": ("调小上下文，或把 KV 换成 int8 / nvfp4",
                        "lower context or switch KV to int8/nvfp4"),
    "plan.t.closeVram": ("关掉占显存的程序（浏览器、别的推理服务）",
                         "close programs holding VRAM (browsers, other servers)"),
    "plan.t.closeRam": ("关掉占内存 / 显存的程序，或调小内存预留（现在 {m} MiB）",
                        "close programs using RAM/VRAM, or lower RAM reserve (now {m} MiB)"),
    "plan.t.lowerCtx2": ("调小上下文（现在 {ctx}）给专家腾显存",
                         "lower context (now {ctx}) to free VRAM for more experts"),
    "plan.t.cacheCap": ("专家缓存想要 {want} 个，显存只容得下 {cap} 个，实际用 {use} 个",
                        "expert cache {want} exceeds VRAM capacity {cap}; using {use}"),
    "plan.ctxUnit": ("上下文（k tokens）", "ctx (k tokens)"),
    "plan.pick": ("选一个 .basalt 模型文件开始预估", "Pick a .basalt model file to estimate"),

    "ov.decode": ("解码", "Decode"),
    "ov.prefill": ("预填充", "Prefill"),
    "ov.staleNote": ("引擎已停止 · 显示上一轮的数据",
                     "Engine stopped · showing the last run"),
    "ov.last": ("上次 {n} tok / {s} s · {p}% 缓存", "Last {n} tok / {s} s · {p}% cached"),
    # 缓存命中很高时，真正送进模型算的只有**新增**那几个 token。
    # 这时拿总 prompt 做说明会和主值差两个数量级，换成新增量。
    # 概览页每格只有 ~200px（11 号字约 24 个汉字位），文案必须压到一行放得下：
    # 命中率已经由"新增 vs 总长"隐含表达，不再单列百分比。
    "ov.lastFresh": ("{s} s，新增 {n} tok",
                     "{s} s, {n} new tok"),
    # 命中缓存的样本里，副行只能讲**新增**量；超过 32k 的新增量再标「单次值」。
    "ov.freshOneShot": ("新增 {n} tok · 单次值", "{n} new tok · one-shot"),
    # 新增量太少（实测 4 tok / 4.8 ms）算出来的速率没有意义，主值留空。
    "ov.preTiny": ("新增仅 {n} tok · 样本过短", "only {n} new tok · sample too short"),    # 超长 prompt（>32k）的单次预填吞吐远高于日常，必须标出来源，
    # 否则用户会拿这个极限值去估"发一句话要等多久"。
    "ov.preLong": ("{n} tok 一次读完用 {s} s · 单次值", "{n} tok in one pass, {s} s · single shot"),
    "ov.preLongS": ("{n} tok 一次读完 · 单次值", "{n} tok in one pass · single shot"),
    "ov.bulk": ("{n} tok 一次读完 · 单次值", "{n} tok one pass · single shot"),
    "ov.bulkLong": ("{n} tok / {s} s，单次值", "{n} tok in {s} s, one-shot"),
    # "灌"字在小字号下和"漫"几乎分不清（实测截图里被读成"上次 3 s 漫 11k tok"，
    # 语义完全走偏）。改成不用生僻字的说法：直接讲"读了 N tok 用了 S 秒"。
    #
    # 措辞必须压在格子宽度内：这一格可用宽度只有 cw-14 ≈ 175px（13 号字），
    # 原来写"上次读了 11k tok 用 3 s · 首字 1.2 s"共 198px，被 fit_text 截成
    # 「上次读了 11k tok 用 3 s · 首…」—— 砍掉的正好是"首字几秒"这个唯一
    # 还能提供新信息的数（tok 数和总秒数在主值/趋势卡里都有）。
    # 现在把冗余的"上次"和"读了…用…s"压到最短，只保住首字。
    "ov.preNoFresh": ("{n} tok，首字 {t} s", "{n} tok, first {t} s"),
    "ov.win60": ("近 60 秒采样", "last 60 s"),
    # 趋势面板的空态：一行说明 + 一条极淡的基线（基线画在曲线本该落的
    # 位置上，空面板才不会读成"图坏了"）。
    # "近 60 秒无采样"这一种不能写成"没有生成" —— 右上角可能正挂着 70.6，
    # 句子一旦否认生成，与那个数就直接对撞。
    "ov.trendIdleNoHist": ("近 60 秒无采样 · 当前值见右上",
                           "no samples in the last 60 s · see the value at top right"),
    # 主值本身也是「–」时不能说"见右上"：那里根本没有数。实测预填充格
    # 在样本过短（58 tok）时就是这种状态，两句对撞过。
    "ov.trendIdleNoVal": ("近 60 秒无采样", "no samples in the last 60 s"),
    "ov.trendIdle": ("尚无请求 · 发送请求后显示 60 秒速度曲线",
                     "No requests yet · the 60 s speed curve appears after the first request"),
    "ov.trendNeedLoad": ("加载模型后开始记录速度",
                         "Speed is recorded once a model is loaded"),
    "ov.wait": ("等待数据", "Waiting for data"),
    # 引擎已加载但这一段时间没生成 token：曲线是一串真实的 0，
    # 不解释的话读起来像"图坏了"。
    "ov.idleZero": ("该时段无 token 生成", "no tokens generated in this window"),
    "ov.noReq": ("暂无请求", "no request yet"),
    "ov.idleNoReq": ("尚无请求 · 发送请求后显示", "No requests yet · send a request to populate"),
    "ov.needLoad": ("{w} · 无实测数据", "{w} · no live data"),
    "ov.experts": ("专家", "Experts"),
    "ov.expertsSub": ("权重当前分布在各存储层", "How the weights are distributed across storage tiers"),
    "ov.tier.vram": ("显存", "VRAM"),
    "ov.tier.peer": ("对卡", "Peer card"),
    "ov.tier.ram": ("内存", "RAM"),
    "ov.tier.ssd": ("固态盘", "SSD"),
    "ov.allResident": ("全部 {n} 个专家常驻显存", "All {n} experts resident in VRAM"),
    # 右上角这一行是整张卡片唯一说"多少专家在哪"的地方，所以先说**在显存里的数**
    # （用户真正关心的），再说溢出的量。只写"5949/10240 在固态盘"时，
    # 读者还得自己做减法才知道显存里装了多少。
    "ov.spill": ("显存 {a} 个 · 固态盘 {c} 个（{g}）",
                 "{a} in VRAM · {c} on SSD ({g})"),
    "ov.spillNoVram": ("固态盘 {c} 个（{g}）",
                       "{c} on SSD ({g})"),
    "ov.lastAgo": ("上次请求 {t}前", "last request {t} ago"),
    "ov.heroHint": ("尚未收到请求", "No requests yet"),
    "ov.heroBusy": ("当前请求进行中", "a request is running"),
    # ---- 专家卡：六边形点阵（与原版控制台同一形态） ----
    # 形态照原版保留，重点是**标注不能错**：
    #   · 图例的数字与右上角同一口径（都数专家，不数格）；
    #   · 说明行讲清"一格 = 多少专家"，读者才不会去数格子再对不上总数。
    "ov.mapCell": ("每格约 {per} 个专家 · 颜色为权重所在层",
                   "About {per} experts per cell · colour = the layer holding them"),
    "ov.tierZero": ("0 个", "0"),
    "ov.tierCount": ("{v} 个", "{v}"),
    "ov.mapTop": ("{tier}占比最高，约 {p}%", "Most stay in {tier}, about {p}%"),
    # 专家卡空态：不画空轨道、不列四个「–」，只用一句话说清为什么空。
    # 只有一句：分开写"加载后…" + "请求后…"两句会读成复读，
    # 而这两件事其实是同一条时间的先后（先加载、再发请求）。
    "ov.mapWaitLoad": ("加载模型并发送一次请求后，此处显示各存储层的权重分布",
                       "Once a model is loaded and a request is sent, the storage-tier distribution appears here"),
    "ov.mapWaitReq": ("模型已加载，等待首个请求 · 发送请求后此处显示各存储层的权重分布",
                      "Model loaded; waiting for the first request. The storage-tier distribution appears here after a request is sent"),
    "ov.splitHint": ("发送一次请求后显示分流构成", "Send a request to view the routing split"),
    "ov.k.model": ("模型", "Model"),
    "ov.k.version": ("版本", "Version"),
    "ov.k.quant": ("量化", "Quant"),
    "ov.k.context": ("上下文", "Context"),
    "ov.k.slots": ("槽位", "Slots"),
    "ov.k.spec": ("投机解码", "Speculative"),
    "ov.k.kv": ("KV 格式", "KV format"),
    "ov.k.expertCache": ("专家缓存", "Expert cache"),
    "ov.k.ramExperts": ("内存专家", "RAM experts"),
    # 这一行统计的是**真正落在盘上、且未被内存缓存**的专家数（引擎 spill.experts），
    # 与上面专家卡里按「权重块分配层」数出来的固态盘数**不是同一个量**，
    # 实测 5626 对 6880，差的是被页缓存住的那部分。标签必须说清是哪一种，
    # 否则同一屏两处"固态盘/盘上"数字不等，读者只会认为界面算错了。
    "ov.k.spill": ("盘上未缓存", "Uncached on SSD"),
    "ov.k.vramFree": ("空闲显存", "Free VRAM"),
    "ov.k.upstream": ("上游", "Upstream"),
    "ov.v.slots": ("{n} 槽 · 活跃 {a}", "{n} slots · {a} busy"),
    "ov.v.slots1": ("1 槽 · 活跃 {a}", "1 slot · {a} busy"),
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
    # 空闲但上下文/草稿还有数：那是上一轮留下的，必须说清来源，
    # 否则"空闲"配"上下文 15k"读起来像自相矛盾。
    "slots.kept": ("空闲 · 缓存保留至下轮", "Idle · cache kept"),
    "slots.context": ("上下文", "Context"),
    "slots.lookups": ("专家查找", "Expert lookups"),
    # 空闲槽位没有 hit 数据时不能印「显存 0% · 对卡 0% · 内存 0%」：
    # 三个 0 并排会被读成"每次查找全部落空"，真相是"这个槽位还没查过"。
    "slots.noLookup": ("该槽位暂无查找记录", "No lookups on this slot yet"),
    "slots.drafts": ("草稿", "Drafts"),
    # 同理，草稿 0 / 0 是分母为零的分数，读起来像算错了。
    "slots.noDraft": ("尚未生成草稿", "No drafts yet"),
    "slots.output": ("生成", "Output"),
    # 柱高是"在这几个值里谁高谁低"，不是"从 0 开始的百分比"——
    # 图注必须把读数依据（柱上数字）说出来，否则会被误读成绝对刻度。
    "slots.accept": ("按草稿位置的接受率（以数字为准，柱高仅表示相对高低）",
                     "Acceptance by draft position (values are exact; bar height shows relative rank)"),
    "slots.accepted": ("接受 {p}%", "accept {p}%"),
    "slots.avgWindow": ("平均窗口 {n}", "avg window {n}"),
    "slots.ttft": ("首字 {n}s", "TTFT {n}s"),
    "slots.read": ("读取 {n} ms", "read {n} ms"),
    "slots.none": ("无槽位数据", "No slot data"),
    "slots.count": ("槽位数量", "Slots"),
    "slots.custom": ("自定义", "Custom"),
    "slots.apply": ("应用", "Apply"),
    "slots.noteSame": ("当前 {n} 个 · 拖动滑块选择新数量后，点击「应用」",
                       "{n} currently. Drag the slider to a new count, then select Apply"),
    "slots.notePending": ("将从 {a} 调整为 {b} · 点击「应用」生效（将重启引擎，约 25 秒）",
                          "Will change {a} → {b}; select Apply to take effect (restarts the engine, ~25 s)"),
    "slots.applying": ("正在写入配置并重启引擎…", "Writing config and restarting the engine…"),
    "slots.applied": ("槽位已设为 {n} · 引擎正在重启（约 25 秒）",
                      "Slots set to {n}; the engine is restarting (~25 s)"),
    "slots.applySavedOnly": ("槽位配置已保存为 {n} · 引擎下次启动时生效",
                             "Slot count saved as {n}; takes effect the next time the engine starts"),
    "slots.applyNoCfg": ("找不到 basalt_config.json，无法写入槽位。请先在「引擎」页指定配置文件。",
                         "basalt_config.json not found; cannot write slots. Set the config file on the Engine page first."),
    "slots.applyErr": ("写入槽位失败：{e}", "Could not write slots: {e}"),
    "slots.applyBusy": ("引擎正在启动或停止，请待当前过程完成后再应用槽位", "The engine is starting or stopping; apply the slot change once it completes"),
    "slots.noteOk": ("引擎当前运行 {n} 个槽位", "Engine runs {n} slots"),
    # 英文单数要单独给一条："Engine runs 1 slots" 是明显的语法错误。
    # 引擎允许 --max-running 1，这个分支是真会走到的，不是理论情况。
    "slots.noteOk1": ("引擎当前运行 1 个槽位", "Engine runs 1 slot"),
    "slots.noteDiff": ("引擎当前运行 {n} 个槽位（由服务端 --max-running 决定）· 配置为 {m}，超出部分标记为「未创建」",
                       "Engine runs {n} slots (server --max-running) · configured {m}; extras are marked as not created"),
    "slots.noteDiff1": ("引擎当前运行 1 个槽位（由服务端 --max-running 决定）· 配置为 {m}，超出部分标记为「未创建」",
                        "Engine runs 1 slot (server --max-running) · configured {m}; extras are marked as not created"),
    "slots.absent": ("未创建", "Not created"),
    "slots.absentHint": ("引擎未创建该槽位 · 槽位数量由服务端 --max-running 参数决定。",
                         "The engine has not created this slot; the slot count is set by the server's --max-running parameter."),
    "ov.v.slotsCfg": ("配置 {m}", "configured {m}"),
    # 引擎未上报槽位总数时的写法：只报活跃数，不印 "?"（那是实现细节）。
    "ov.v.slotsActiveOnly": ("活跃 {a}", "{a} busy"),
    # 加载阶段实际槽位数会小于配置值（引擎先建 1 个，之后按需扩）。
    # 只说"配置 3"会和主值 0/1 打架，所以单独给一句把两个数都摆出来。
    "ov.v.slotsNow": ("现有 {n} · 配置 {m}", "{n} now · {m} configured"),
    # 上下文格：主值是每槽容量，副行给弹性上限（KV 能涨到的天花板）。
    "ov.ctxCeil": ("可弹性扩到 {v}", "expands to {v}"),
    # 弹性上限等于当前容量时（实测本机两个字段都是 262144），上面那句会变成
    # 「256k，可弹性扩到 256k」—— 同一个数在一格里说两遍。这时换一句。
    "ov.ctxAtCeil": ("已到弹性上限", "at the elastic ceiling"),
    # 概览信息层级：一级「运行状态」→ 二级「性能趋势 / 专家去向」→ 三级「引擎详情」
    "ov.status": ("运行状态", "Run status"),
    "ov.statusSub": ("引擎与吞吐的当前读数", "Current engine and throughput readings"),
    "ov.trend": ("性能趋势", "Performance trend"),
    "ov.trendSub": ("最近请求的速度变化", "Speed across recent requests"),
    "ov.detail": ("引擎详情", "Engine details"),
    "ov.sec.runtime": ("运行参数", "Runtime"),
    "ov.sec.totals": ("累计", "Since start"),
    "ov.m.ctx": ("上下文", "Context"),
    "ov.m.slots": ("槽位", "Slots"),
    "ov.m.engine": ("引擎", "Engine"),
    # 第一格：引擎进程（不是模型）的状态。与"未加载/就绪"是两个维度 ——
    # 引擎可以在跑而模型没装，这时用户的下一步是"加载"而不是"启动"。
    "ov.v.engUp": ("运行中", "Running"),
    "ov.v.engUpSub": ("进程在线", "process alive"),
    # 引擎进程活着但模型没加载：第一格说"运行中"、顶栏说"未加载"，
    # 同一屏两个结论并列会让人以为界面打架。副行把后半句补上。
    "ov.v.engUpUnloaded": ("进程在线 · 模型未加载", "process alive · no model loaded"),
    "ov.v.engUpLoading": ("进程在线 · 模型加载中", "process alive · model loading"),
    "ov.v.engStarting": ("启动中", "Starting"),
    "ov.v.engStartingSub": ("已用时 {s} 秒", "{s}s elapsed"),
    "ov.v.engStopping": ("停止中", "Stopping"),
    "ov.v.engDown": ("未启动", "Stopped"),
    "ov.v.engDownSub": ("可在「引擎」页启动", "Start it on the Engine page"),

    "hw.vram": ("显存", "VRAM"),
    "hw.util": ("利用率", "Utilization"),
    "hw.temp": ("温度", "Temp"),
    "hw.vramParts": ("显存构成", "VRAM breakdown"),
    "hw.experts": ("专家", "Experts"),
    "hw.kv": ("KV", "KV"),
    "hw.other": ("其他", "Other"),
    "hw.unaccounted": ("其他（含权重与工作区）", "Other (weights, workspace)"),
    "hw.vramSum": ("已用 {u} = 专家 {a} + KV {k} + 其他 {o}", "Used {u} = experts {a} + KV {k} + other {o}"),
    "hw.pcie": ("PCIe {g}/{gm} x{w} · 收 {r} MB · 发 {t} MB",
                "PCIe {g}/{gm} x{w} · RX {r} MB · TX {t} MB"),
    "hw.cores": ("{c} 核 / {t} 线程", "{c} cores / {t} threads"),
    "hw.throttle": ("降频：{v}", "Throttling: {v}"),
    "hw.noGpu": ("未检测到显卡", "No GPU detected"),
    # 三种"没数据"要分开讲，否则用户不知道是没卡、驱动没装，还是软件坏了。
    "hw.noGpuNoCard": ("本机没有 NVIDIA 显卡，或显卡未被系统识别。\n"
                       "Basalt 需要 CUDA 显卡；没有显卡的机器只能连接远端引擎使用。",
                       "This machine has no NVIDIA GPU, or the card is not recognised.\n"
                       "Basalt needs a CUDA GPU; without one, connect to a remote engine instead."),
    "hw.noGpuNoDriver": ("系统已识别显卡，但无法读取其状态 —— 通常为驱动未安装或版本过旧。\n请安装或更新 NVIDIA 驱动后重新打开本程序。",
                         "The card is present but its state could not be read — usually a missing or outdated driver.\nInstall or update the NVIDIA driver, then reopen this application."),
    "hw.srcLocal": ("本机读数", "Local readings"),









    "hw.cpuRam": ("处理器与内存", "CPU and memory"),
    "hw.cpu": ("处理器占用", "CPU load"),
    "hw.ram": ("内存 ", "RAM "),
    # 磁盘读取与空闲显存拆成两条：两项各自都可能缺失，拼成一句就会出现
    # "磁盘读取 12.3 MB/s · 空闲显存 –" 这种半截话。缺哪项就不写哪项。
    # 标"当前"：右边紧跟着一张 60 秒历史柱状图，两者时间尺度不同。
    # 原来只写"磁盘读取 0.0 MB/s"配一张有起伏的图，读者会以为
    # "明明是 0，图上怎么有柱子"—— 0.0 是这一刻的瞬时值，
    # 柱子是过去 60 秒的取速率，不标清楚就成了一处自相矛盾。
    "hw.diskRead": ("磁盘读取 {v} MB/s（实时）", "Disk read {v} MB/s (now)"),
    "hw.vramFree": ("空闲显存 {f}", "Free VRAM {f}"),
    "hw.power60": ("功耗 · 最近 60 秒", "Power · last 60 s"),
    "hw.temp60": ("温度 · 最近 60 秒", "Temperature · last 60 s"),
    "hw.mem60": ("显存 · 最近 60 秒", "VRAM · last 60 s"),
    "hw.miniAvg": ("峰值 {v} · 当前 {c}", "peak {v} · now {c}"),
    "hw.disk60": ("最近 60 秒读取速率", "Read rate, last 60 s"),
    "hw.util60": ("利用率 · 最近 60 秒", "Utilization · last 60 s"),
    # 纵轴自适应时必须把上限写出来，否则"曲线突然变陡"会被误读成负载升高。
    "hw.utilPeak": ("（峰值 {v}% · 纵轴 0–{m}%）", " (peak {v}% · axis 0–{m}%)"),
    "hw.h2d": ("主机 → 显卡 {v} GB/s", "Host → GPU {v} GB/s"),
    "hw.gpu": ("显卡", "GPU"),
    "hw.power": ("功耗", "Power"),
    "hw.clock": ("频率", "Clocks"),
    "hw.smClockL": ("SM 频率", "SM clock"),
    "hw.memClockL": ("显存频率", "Mem clock"),
    "hw.pcieBus": ("总线", "Bus"),
    "hw.pcieGen": ("PCIe {g} x{w}", "PCIe {g} x{w}"),
    "hw.pcieRate": ("收 {r} · 发 {t} MB/s", "RX {r} · TX {t} MB/s"),
    "hw.trend": ("实时趋势 · 最近 60 秒", "Live · last 60 s"),
    "hw.free": ("空闲 {v}", "Free {v}"),
    "hw.disk": ("磁盘", "Disk"),
    "hw.diskTitle": ("存储", "Storage"),
    "hw.diskSys": ("系统盘", "System disk"),
    "hw.diskModel": ("模型盘", "Models disk"),
    "hw.diskFree": ("空闲 {v}", "Free {v}"),
    "hw.diskReadNow": ("读取 {v} MB/s", "Read {v} MB/s"),
    "hw.vramFreeNow": ("空闲显存 {f}", "Free VRAM {f}"),
    "hw.vramBreak": ("显存构成", "VRAM breakdown"),
    "hw.cpuTitle": ("处理器", "CPU"),
    "hw.ramTitle": ("内存", "Memory"),
    "hw.vramTitle": ("显存", "VRAM"),
    "hw.tempTitle": ("温度", "Temperature"),
    "hw.load": ("{v}%", "{v}%"),
    "hw.usedOf": ("{u} / {t}", "{u} / {t}"),
    "hw.idleNow": ("当前空闲", "Idle now"),
    "hw.trendEmpty": ("数据采集中 · 稍后显示最近 60 秒趋势", "Collecting samples; the 60 s trend appears shortly"),

    "req.records": ("记录", "Transcripts"),
    "req.metrics": ("指标", "Metrics"),
    "req.all": ("全部", "All"),
    "req.active": ("活动", "Active"),
    "req.errors": ("错误", "Errors"),
    "req.search": ("按 id、路径或模型过滤", "Filter by id, path or model"),
    "req.clear": ("清除记录", "Clear all"),
    "req.clearAsk": ("清除服务器上保存的请求记录，是否继续？", "Clear the request records kept on the server?"),
    "req.none": ("暂无请求", "No requests yet"),
    "req.emptyTitle": ("暂无请求记录", "No requests yet"),
    "req.emptyHint": ("通过「对话」页或任意客户端发起请求后，\n记录将显示在此处。",
                      "Start a chat, or call the API from any client,\nand records will appear here."),
    "req.noMatch": ("无匹配请求", "No request matches"),
    "req.pick": ("选择一条记录以查看提示词、推理过程与回答", "Pick a request to read its prompt, thinking and answer"),
    "req.read": ("读取", "Read"),
    "req.tools": ("工具", "Tools"),
    "req.request": ("请求", "Request"),
    "req.response": ("响应", "Response"),
    "req.th.time": ("时间", "Time"),
    "req.th.path": ("路径", "Path"),
    "req.th.state": ("状态", "State"),
    "req.th.prompt": ("提示", "Prompt"),
    "req.th.cached": ("缓存", "Cached"),
    # 记录表的状态列。引擎发来的是英文枚举，必须翻过来 —— 列宽 78px，
    # 直接印 completed 还会被截成 "complete"。
    "req.st.done": ("已完成", "Done"),
    "req.st.running": ("生成中", "Running"),
    "req.st.queued": ("排队中", "Queued"),
    "req.st.reading": ("读取中", "Reading"),
    "req.st.error": ("失败", "Failed"),
    "req.st.cancelled": ("已取消", "Cancelled"),
    # 引擎把「没走完生成就结束」的请求也标成 completed（实测 16 条
    # usage 为空、时长 0.01–0.02 s、predicted_n=0）。界面上直接写
    # 「已完成」会与右侧空白的回答面板打架，改用这个更准确的词。
    "req.st.aborted": ("未产出", "No output"),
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
    "req.streamed": ("流式响应：回复以事件流形式返回，无单一响应体。文本内容见「读取」。",
                     "Streamed: the reply went out as events and has no single body. See Read."),
    "req.trunc": ("（此视图已截断）", "(cut short in this view)"),
    "req.cutShort": ("请求体已截断，不足以完整还原对话；完整内容见「请求」页。",
                     "The request body was cut short, so it can't be read as a conversation; see Request."),
    "req.noTools": ("此请求未提供工具。", "This request offered no tools."),
    "req.toolsN": ("已提供 {n} 个工具（见「工具」栏）",
                   "{n} tools offered (see the Tools tab)"),
    "req.noToolCalls": ("没有工具调用。", "No tool calls."),
    "req.prompt": ("提示词", "Prompt"),
    "req.thinking": ("思考", "Thinking"),
    "req.answer": ("回答", "Answer"),
    "req.foot": ("{n} / {cap} 条记录保留在服务器内存中", "{n} of {cap} records kept on the server"),
    "req.noStats": ("上游未上报这批请求的耗时与 token 统计，故各列为空。"
                    "请求本身已正常完成，详细内容可在右侧查看。",
                    "The upstream did not report timings or token counts for these "
                    "requests, so those columns are blank. The requests themselves "
                    "completed; open one on the right to read its content."),

    "logs.live": ("实时 · {n} 行", "Live · {n} lines"),
    # 权重分配逐块日志折叠后的替代行（一次加载几百条，全显示等于刷屏）
    "logs.loadNoise": ("权重逐块分配已折叠 · 共 {n} 条",
                       "Per-block weight allocation collapsed · {n} lines"),
    "logs.empty": ("（暂无日志：已被清空，或引擎启动后尚无输出）",
                   "(No log lines yet: cleared, or the engine just started)"),
    "logs.repeat": (" ×{n}", " ×{n}"),
    "logs.connecting": ("连接中", "Connecting"),
    "logs.all": ("全部", "All"),
    "logs.warn": ("警告及以上", "Warnings"),
    "logs.eng": ("引擎", "Engine"),
    "logs.srv": ("服务", "Server"),
    "logs.proc": ("进程", "Process"),
    "logs.clear": ("清空", "Clear"),
    "logs.wrapOn": ("自动换行", "Wrap"),
    "logs.wrapOff": ("自动换行", "Wrap"),
    "logs.wrapHintOn": ("长行自动折行。切换为单行以按列对齐", "Long lines wrap; click for single-line column view"),
    "logs.wrapHintOff": ("长行不折行，需横向滚动。切换为折行显示", "Long lines are single-line; scroll right, or click to wrap"),

    # 「可读取本机状态与文档」原来接在标签后面：整行请求 871px、容器只有 867px，
    # 最后 pack 的推理强度分段被压掉 94px，「xhigh / max」两段整段裁在画布外。
    # 标签收成「Salty 助手」，说明另起一行放在设置条下面。
    "chat.salty": ("Salty 助手", "Salty"),
    "chat.saltyHint": ("可读取本机状态与文档", "Reads live state and docs"),
    "chat.think": ("思考", "Thinking"),
    "chat.effort": ("推理强度", "Reasoning effort"),
    "chat.send": ("发送", "Send"),
    "chat.stop": ("停止", "Stop"),
    "chat.new": ("新对话", "New chat"),
    "chat.hint": ("Ctrl+Enter", "Ctrl+Enter"),
    "chat.ph": ("输入消息，Ctrl+Enter 发送", "Type a message, Ctrl+Enter to send"),
    "chat.attach": ("附件", "Attach"),
    "chat.clearAttach": ("清空附件", "Clear files"),
    "chat.export": ("导出", "Export"),
    "chat.exportTitle": ("Basalt 对话", "Basalt conversation"),
    "chat.params": ("参数", "Params"),
    "chat.paramsClose": ("收起参数", "Hide params"),
    "chat.sampling": ("采样参数（当前生效值取自 /props，留空则用引擎默认）", "Sampling (defaults shown by /props)"),
    "chat.exported": ("已导出 {p}", "Exported {p}"),
    "chat.attachTooBig": ("图片超过 20 MB，引擎通常不予接受：{n}", "Image over 20 MB: {n}"),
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
    "chat.budget": ("工具调用预算已用尽，将基于现有结果作答。", "Tool budget exhausted; answering from the results already gathered."),
    "chat.noModel": ("模型未加载，请先在「模型」页加载模型", "No model is loaded. Load one on the Models page first."),
    "chat.empty": ("发送消息即可与当前已加载的模型对话。", "Send a message to chat with the loaded model."),
    "chat.stat": ("{rate} tok/s · {n} tok · TTFT {ttft} ms", "{rate} tok/s · {n} tok · TTFT {ttft} ms"),

    "bench.title": ("基准测试", "Benchmark"),
    "bench.intro": ("对当前已加载模型依次执行四项固定测试。推理模式已关闭，执行顺序固定，不支持单项运行。整轮约 1–3 分钟（含 16K 预填充），期间模型无法响应其他请求。",
                    "Runs four fixed tests against the loaded model. Thinking is off and the order is fixed; individual tests cannot be run separately. About 1–3 min including the 16K prefill; the model cannot serve other requests meanwhile."),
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
    "bench.noModel": ("当前没有已加载的模型。", "No model is currently loaded."),
    "bench.waitIdle": ("请等待引擎空闲后再运行", "Wait for the engine to be idle"),
    "bench.measuring": ("测量中", "Measuring"),
    "bench.conv": ("对话", "Conversation"),
    "bench.struct": ("结构化 JSON", "Structured JSON"),
    "bench.prose": ("散文", "Prose"),
    "bench.prefill": ("预填充 (16K)", "Prefill (16K)"),
    # 每一项测什么、结果该看哪个数 —— 跑之前用户需要知道这一项为什么存在，
    # 否则四个名字只是四个词。同时这也把基准页下方那片空白填上。
    "bench.d.conv": ("单轮短问答，测常用场景的解码速度。指标为 tok/s，即稳定生成阶段每秒输出 token 数。",
                     "Single-turn short Q&A. Measures decode rate in tok/s over the steady-state "
                     "generation phase."),
    "bench.d.struct": ("要求严格输出 JSON，检验指令遵循的稳定性。指标为 JSON 合法性与解码速度。",
                       "Constrained JSON output. Measures format compliance and decode rate."),
    "bench.d.prose": ("长段落生成，检验长输出的速度衰减。指标为首字延迟与平均 tok/s。",
                      "Long-form generation. Measures throughput decay over an extended output, "
                      "reported as first-token latency and mean tok/s."),
    "bench.d.prefill": ("单次输入 16K 上下文，测量提示词处理速度。指标为「预填充 tok/s」，决定长文档输入所需的处理时间。",
                        "16K context in a single request. Measures the prefill rate, which determines how long a long document takes to ingest."),
    "bench.what": ("这四项各测什么", "What each test measures"),
    "bench.acc": ("接受率 {v}%", "acceptance {v}%"),
    "bench.len": ("每步 {v} token", "{v} tok / step"),
    "bench.est": ("服务器未返回计时：速度按墙钟时间计算。",
                  "The server sent no timings: rates here come from the wall clock."),
    "bench.last": ("上次结果 · {t}", "Last run · {t}"),

    "docs.search": ("搜索", "Search"),
    "docs.placeholder": ("输入关键词，例如 experts、kv、slots", "Words to search for, e.g. experts, kv, slots"),
    "docs.none": ("无匹配结果", "No results"),
    "docs.results": ("{n} 条结果", "{n} results"),
    "docs.read": ("读取", "Read"),
    "docs.failed": ("失败：{e}", "Failed: {e}"),
    "docs.pick": ("选择一条结果以阅读对应文档页", "Select a result to read the page"),
    "docs.loading": ("正在读取文档目录…", "Loading the docs index…"),
    "docs.toc": ("{n} 篇 · 全部文档", "{n} pages · all docs"),
    "docs.th.doc": ("文档", "Page"),
    "docs.th.head": ("章节", "Section"),

    "tools.tokenize": ("分词", "Tokenize"),
    "tools.detokenize": ("反分词", "Detokenize"),
    "tools.tokIn": ("文本", "Text"),
    "tools.tokOut": ("token", "Tokens"),
    "tools.tokHint": ("输入待分词文本；输入框获得焦点时自动清空示例内容", "Type text to tokenize; the sample clears when the field gains focus"),
    "tools.needText": ("请先在上方输入待分词的文本", "Enter the text to tokenize above first"),
    "tools.detokHint": ("输入 token id，用空格或逗号分隔", "Token ids, separated by spaces or commas"),
    "tools.endpoints": ("端点查看", "Endpoint inspector"),
    "tools.endpointHint": ("点击上方任一地址，此处将显示引擎返回的原始 JSON。\n/health 查看加载状态，/metrics 查看实时速度与显存占用，/props 查看模型能力。",
                           "Select an address above to view the engine's raw JSON.\n/health shows the load state, /metrics the live rates and VRAM usage, /props the model capabilities."),
    "tools.engine": ("引擎操作", "Engine actions"),
    "tools.wake": ("唤醒", "Wake"),
    "tools.wakeHint": ("将模型权重重新载入显存（用于空闲休眠后的唤醒）", "Reload the model weights into VRAM (after an idle sleep)"),
    "tools.resetTotals": ("重置总计", "Reset totals"),
    "tools.resetAsk": ("重置累计统计（当前数据将另存为 .prev.json），是否继续？",
                       "Reset the totals (current values are kept in .prev.json). Continue?"),
    "tools.vram": ("专家缓存保留显存", "Expert cache reserve"),
    "tools.vramHint": ("单位 MiB · 留空表示不限制", "MiB; leave empty for no limit"),
    # ---- 引擎版本检测 ----
    "eng.updateAvail": ("引擎有新版本 {v}（当前版本 {cur}）",
                        "Engine update available: {v} (current: {cur})"),
    "eng.upToDate": ("引擎已是最新版本 {v}", "Engine is up to date ({v})"),
    "eng.checking": ("正在检查引擎版本…", "Checking engine version…"),
    "eng.checkFail": ("无法连接版本服务器，本次未能检查更新",
                      "Could not reach the release server; the update check was skipped"),
    "eng.updateHint": ("升级引擎前应先停止引擎进程，卸载并替换程序目录后重新启动。",
                       "Stop the engine process before upgrading; replace the program "
                       "directory, then start it again."),
    "tools.closeTitle": ("关闭窗口时", "On window close"),
    "tools.closeAsk": ("每次询问", "Ask every time"),
    "tools.closeExit": ("退出并停止引擎", "Quit and stop the engine"),
    "tools.closeHide": ("仅关闭窗口，引擎继续运行", "Close the window; the engine keeps running"),
    "tools.closeHint": ("设置点击窗口关闭按钮时的行为。仅当引擎由本程序启动时生效。",
                        "Controls what the window close button does. Applies only when the engine was started by this launcher."),
    "tools.apply": ("应用", "Apply"),
    "tools.vramAsk": ("此操作将修改引擎的显存预算，可能影响正在处理的请求。是否继续？",
                      "This changes the engine's VRAM budget and may affect requests in progress. Continue?"),
    "tools.pricing": ("定价（每百万 token 美元）", "Pricing (USD per million tokens)"),
    "tools.pricingNote": ("引擎连接后才显示当前值；留空表示用引擎默认。",
                          "Values appear once the engine is connected; leave empty for engine defaults."),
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
        # 找不到 key 绝不能把 key 本身印到界面上 —— 实测踩过：
        # 模型库读文档失败时页面印出了那个键名本身（点号分隔的标识符），
        # 还被当成模型名填进表格、详情标题、右上角一共四处，像程序崩了。
        # 这里退回一个中性占位；开发期用 STRICT_I18N 环境变量把漏 key 暴露出来。
        if os.environ.get("STRICT_I18N"):
            raise KeyError(f"missing i18n key: {key}")
        return "–"
    s = pair[0] if LANG == "zh" else pair[1]
    if kw:
        try:
            return s.format(**kw)
        except Exception:
            return s
    return s


# toolkit.plan() 的返回值是英文的（toolkit 是命令行与界面共用的后端，
# 契约不变）。界面里按固定模板翻成当前语言，匹配不上就原样显示。
_PLAN_T = (
    (r"^fixed weights$", "plan.lbl.weights", ()),
    (r"^expert cache · (\d+)$", "plan.lbl.expertCache", ("n",)),
    (r"^KV \((.+) · (.+) ctx\)$", "plan.lbl.kv", ("kv", "ctx")),
    (r"^other programs / graph$", "plan.lbl.otherGraph", ()),
    (r"^resident experts · (\d+)$", "plan.lbl.resident", ("n",)),
    (r"^KV streaming$", "plan.lbl.kvStream", ()),
    (r"^system reserve$", "plan.lbl.reserve", ()),
    (r"^other programs$", "plan.lbl.other", ()),
    (r"^experts on disk · (\d+)$", "plan.lbl.onDisk", ("n",)),
    (r"^n-gram table \(PLE\)$", "plan.lbl.ple", ()),
    (r"^VRAM cannot fit fixed weights after restart$", "plan.v.failT", ()),
    (r"^(\d+) experts left to read from file$", "plan.v.warnT", ("n",)),
    (r"^all experts fit in VRAM \+ RAM$", "plan.v.okT", ()),
    (r"^need ([\d.]+) GiB \(weights ([\d.]+) \+ KV ([\d.]+)\), only ([\d.]+) GiB free$",
     "plan.v.failM", ("need", "w", "kv", "free")),
    (r"^VRAM holds (\d+), RAM holds (\d+), (\d+) \(([\d.]+) GiB\) only fit on disk$",
     "plan.v.warnM", ("vg", "rg", "dg", "dgib")),
    (r"^VRAM (\d+), RAM (\d+), no expert file reads at run time$",
     "plan.v.okM", ("vg", "rg")),
    (r"^lower context or switch KV to int8/nvfp4$", "plan.t.lowerCtx", ()),
    (r"^close programs holding VRAM \(browsers, other servers\)$", "plan.t.closeVram", ()),
    (r"^close programs using RAM/VRAM, or lower RAM reserve \(now (\d+) MiB\)$",
     "plan.t.closeRam", ("m",)),
    (r"^lower context \(now (.+)\) to free VRAM for more experts$",
     "plan.t.lowerCtx2", ("ctx",)),
    (r"^expert cache (\d+) exceeds VRAM capacity (\d+); using (\d+)$",
     "plan.t.cacheCap", ("want", "cap", "use")),
)


def tr_plan(s):
    """把 toolkit.plan() 的英文文案翻成当前语言。

    check_env 把多条建议用两个空格拼成一行传过来，所以先按两个空格拆开，
    逐条翻完再拼回去。
    """
    if not s or LANG == "en":
        return s
    if "  " in s:
        return "  ".join(tr_plan(x) for x in s.split("  "))
    for pat, key, names in _PLAN_T:
        m = re.match(pat, s)
        if m:
            kw = dict(zip(names, m.groups()))
            return tr(key, **kw) if kw else tr(key)
    return s


# toolkit.check_env() 的标题与说明是写死的中文（toolkit 与命令行共用）。
# 英文界面下按 key / 模板翻回去，匹配不上就原样显示。
_CHK_TITLE = {"engine": "chk.k.engine", "python": "chk.k.python", "gpu": "chk.k.gpu",
              "memory": "chk.k.memory", "port": "chk.k.port"}
_CHK_T = (
    (r"^未配置引擎目录$", "chk.d.noEngineDir", ()),
    (r"^在「引擎」页安装或指向 basalt-v\*-windows-x64 目录$", "chk.h.installEngine", ()),
    (r"^找不到可用的 Python$", "chk.d.noPython", ()),
    (r"^安装 Python 3\.12\+ 并装好引擎依赖$", "chk.h.installPython", ()),
    (r"^nvidia-smi 不可用或没有 NVIDIA 显卡$", "chk.d.noGpu", ()),
    (r"^(.+) · 显存 (\d+) MiB · 驱动 (.+)$", "chk.d.gpuLine", ("name", "mib", "drv")),
    (r"^显存空闲 ([\d.]+) GiB · 内存可用 ([\d.]+) GiB$", "chk.d.freeMem", ("v", "r")),
    (r"^(\d+) 空闲$", "chk.d.portFree", ("p",)),
    (r"^(\d+) 由 Basalt 占用（(.+)）$", "chk.d.portBasalt", ("p", "m")),
    (r"^(\d+) 被别的程序占用$", "chk.d.portBusy", ("p",)),
    (r"^在启动参数里换一个端口$", "chk.h.changePort", ()),
)


def tr_chk(s):
    """把 toolkit.check_env() 的中文文案翻成当前语言。"""
    if not s or LANG == "zh":
        return s
    for pat, key, names in _CHK_T:
        m = re.match(pat, s)
        if m:
            kw = dict(zip(names, m.groups()))
            return tr(key, **kw) if kw else tr(key)
    return s


# 引擎的日志体里自带一行开头的时间戳（"12-12 20:25:53 " 或 "2026-12-12 20:25:53.123 "）。
# 日志页左侧已经单独渲染了本地时间列，这里把消息体开头那份剥掉，
# 否则每行会看到两个时间，而且两个时间不一定相等（一个是本机接收时间，
# 一个是引擎打点时间），读起来容易误判。
_RE_LEAD_TS = re.compile(
    r"^\s*(?:\d{4}-)?\d{1,2}-\d{1,2}[ T]\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\s*")


def _strip_dup_ts(msg):
    if not msg:
        return msg
    return _RE_LEAD_TS.sub("", msg, count=1)


# ---------------------------------------------------------------- 设计令牌（Apple HIG 语义色，浅色）
class C:
    # 背景三级：整页 / 卡片 / 卡片内再分组
    BG = "#F2F2F7"        # systemGroupedBackground
    CARD = "#FFFFFF"      # secondaryGroupedBackground
    # 前景文字：label / secondaryLabel / tertiaryLabel
    # 三档都按 WCAG AA 取值（≤17px 文字需 4.5:1），在 BG / CARD / FILL 上实测：
    #   TEXT  13.4–17.0 · TEXT2 5.53–6.35 · TEXT3 4.62–5.71 —— 全部达标。
    # 之前 TEXT3 用系统 tertiaryLabel #8E8E93 在 BG 上只有 2.92:1，17 万像素的分析里
    # 大片说明文字与副标签都读不清，所以这里改为加深后的值；系统原值保留在 GRAY。
    TEXT = "#1C1C1E"
    TEXT2 = "#5F5F64"
    TEXT3 = "#6B6B70"
    # 分隔线
    SEP = "#E5E5EA"       # 卡片内发丝线
    SEP2 = "#C6C6C8"      # opaqueSeparator
    # 填充（systemFill 系列在白底上的合成值）
    FILL = "#EFEFF1"      # tertiaryFill，轨道背景
    FILL2 = "#E4E4E8"     # systemFill，悬停
    HOVER = "#DCDCE1"
    # 滚动条滑块：比 FILL2 再深一点，在 BG 上要能看出"这里可以拖"
    # （FILL2 在 BG 上只有 1.06:1，滑块会彻底融进背景）
    SCROLL_THUMB = "#A1A1A6"
    SCROLL_THUMB_H = "#8A8A8E"
    # 系统色：填充/描边用原值（色块不需要对比度），文字用 *_T 加深版
    # （原值 GREEN 2.22:1、ORANGE 2.20:1、TEAL 2.57:1，当文字完全读不出来）
    BLUE = "#007AFF"
    BLUE_D = "#0062CC"
    GREEN = "#34C759"
    ORANGE = "#FF9500"
    RED = "#FF3B30"
    PURPLE = "#AF52DE"
    TEAL = "#30B0C7"
    INDIGO = "#5856D6"
    GRAY = "#8E8E93"
    BLUE_T = "#0062CC"    # 4.85–5.57
    GREEN_T = "#0E7C34"   # 4.63–5.31
    ORANGE_T = "#A34700"  # 5.29–6.07
    RED_T = "#D70015"     # 4.25–5.38
    # 危险按钮：底色与文字分开取，浅色靠加深红字达标，暗色靠压暗底色达标。
    # 原来的做法是「FILL2 底 + RED 原色字」——浅色下 2.80:1、暗色下 2.67:1，
    # 两套都不够 4.5:1。
    DANGER_BG = "#E4E4E8"
    DANGER_BG_H = "#DCDCE1"
    DANGER_TXT = "#C4000F"   # 4.94:1 on DANGER_BG / 4.58:1 on hover
    # 主按钮底色：白字压在上面要过 4.5:1。系统蓝 #007AFF 只有 4.02:1，
    # 按钮文字是 10pt 粗体、算不上"大号文字"，所以用加深版。
    BTN_PRIMARY = "#0062CC"  # 白字 5.86:1
    BTN_PRIMARY_H = "#00509E"
    TEAL_T = "#0A6E8C"    # 5.05–5.80
    PURPLE_T = "#8E3BB0"  # 4.87–6.17
    GRAY_T = "#6B6B70"
    INDIGO_T = "#4B49C4"  # 6.17–6.89
    # 卡片投影：Canvas 不能模糊，用两层极浅的偏移圆角矩形近似
    SH1 = "#E9E9EE"
    SH2 = "#F0F0F4"
    # 表格选中行底色（浅色 systemBlue 8% 合成；暗色用深蓝，避免高亮成一片白）
    SEL = "#E8F1FF"
    SEL_PILL = "#FFFFFF"     # 分段控件选中胶囊（暗色下用浅灰，否则与轨道 FILL 分不开）
    # 选中胶囊的下沿暗边：白色胶囊压在 #EFEFF1 轨道上只有 1.07:1，
    # 不垫这一层边就看不出哪一段被选中。
    SEG_PILL_EDGE = "#C6C6C8"
    CARD_EDGE = ""           # RCard 描边：浅色无描边（靠投影），暗色用 1px 发丝线勾出卡片
    # 专家点阵板面配色（随主题换，避免暗色卡片里嵌一块浅色板）
    MAP_BG = "#F7F7FA"
    MAP_BG_EDGE = "#E6E6EB"
    MAP_CELL = "#CFCFD6"
    MAP_CELL_FILL = "#F2F2F7"
    MAP_OUTLINE = "#B9BCC6"
    MAP_OUTLINE_HOT = "#C08A3E"


# 浅色主题快照：夜间主题在它上面替换少量键；回到浅色时用它整体还原。
_C_LIGHT = dict(C.__dict__)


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

    def stream(self, path, timeout=120.0, connect_timeout=None):
        """打开 SSE 长连接。

        timeout 是**读**超时（两帧之间最长间隔），必须给大；但 urllib 把它
        同时用作 socket 超时，于是连一个不可达的地址时 TCP connect 也要等
        这么久 —— 实测填错远端地址后，换回本机要 15~21 秒才重连上，因为
        线程还卡在上一次的 connect 里。这里分两步：先用短超时把连接建起来
        （连不上就快速失败），成功后再把 socket 超时放宽到读超时。
        """
        req = self._req(path, accept="text/event-stream")
        ct = connect_timeout if connect_timeout is not None else min(8.0, timeout)
        resp = self.opener.open(req, timeout=ct)
        try:
            sock = getattr(getattr(resp, "fp", None), "raw", None)
            sock = getattr(sock, "_sock", None)
            if sock is not None:
                sock.settimeout(timeout)
        except Exception:
            pass
        return resp


# ---------------------------------------------------------------- 模型名称统一
# 同一个模型在三处出现过三种写法，必须收敛成一处：
#   alias（API 名，全小写）  qwen4-35b-a3b-abliterated
#   文档名（首字母大写）      Qwen4-35B-A3B-abliterated
#   文件名（含量化后缀）      Qwen4-35B-A3B-abliterated-NVFP4.basalt
# 后缀统一用 abliterated：与上游仓库、磁盘文件名完全一致，不再出现
# uncensored / 无审查版 / abliterated 三个词并存的情况。
# 规则：一个模型只有一个规范名。别名 → 规范名靠下面的表；
# 表里没有的（用户自加、引擎新增）就按"大写规范形"兜底生成，保证同样输入永远同样输出。
_MODEL_DISPLAY = {
    # alias: 规范显示名
    "qwen4-35b-a3b": "Qwen4-35B-A3B",
    "qwen4-35b-a3b-abliterated": "Qwen4-35B-A3B-abliterated",
    "qwen3.8-flash-next": "Qwen3.8-Flash-Next",
    "deepseek-v4.1-flash": "DeepSeek-V4.1-Flash",
    "qwen3.8-27b": "Qwen3.8-27B",
    "qwen3.6-35b-a3b": "Qwen3.6-35B-A3B",
    "hy4-flash": "Hy4-flash",
    "inkling2": "Inkling 2 Mini",
    "ernie55": "ERNIE-5.5-Flash",
    "gemma4": "Gemma 4",
    "glm5next": "GLM-5.3-Flash",
}

# 反向表：任何写法（alias / 文档名 / 文件名 stem）→ alias。用于从界面输入反查。
_MODEL_ALIAS = {v.lower(): k for k, v in _MODEL_DISPLAY.items()}
_MODEL_ALIAS.update({k.lower(): k for k in _MODEL_DISPLAY})
# 文件名里会出现文档名+修饰后缀（Qwen4-35B-A3B-abliterated-NVFP4），
# 这类"带修饰的写法"单独登记，否则归一不到同一行。
_MODEL_ALIAS["qwen4-35b-a3b-abliterated-nvfp4"] = "qwen4-35b-a3b-abliterated"
# 历史写法兼容：早期 alias 用过 uncensored，旧配置/旧截图/旧文档里还会出现，
# 统一映射到新的 abliterated，避免同一个模型在界面上占两行。
_MODEL_ALIAS["qwen4-35b-a3b-uncensored"] = "qwen4-35b-a3b-abliterated"
_MODEL_ALIAS["qwen4-35b-a3b（无审查版）"] = "qwen4-35b-a3b-abliterated"
# 文档清单里的写法不一定等于 alias（glm5next / hy4-flash / gemma4 这些混在一起），
# 所以把"文档里可能出现的各种写法"也登记进来，否则兜底美化会产出 Gemma-4 / Hy4-Flash
# 这类与正式名不一致的形状。
_MODEL_ALIAS.update({
    "glm-5.3-flash": "glm5next", "glm5.3-flash": "glm5next",
    "glm-5next": "glm5next", "glm5.3 flash": "glm5next",
    "hy4 flash": "hy4-flash", "hy4flash": "hy4-flash",
    "gemma-4": "gemma4", "gemma4-it": "gemma4", "gemma 4 it": "gemma4",
    "ernie-5.5-flash": "ernie55", "ernie 5.5 flash": "ernie55",
    "inkling-2-mini": "inkling2", "inkling 2 mini": "inkling2",
})



def _pretty_alias(alias):
    """兜底：把 alias 转成人看的形状，规则固定所以可逆、可复现。

    qwen4-35b-a3b → Qwen4-35B-A3B（厂商前缀首字母大写，末尾容量段整体大写）
    """
    if not alias:
        return ""
    out = []
    for seg in str(alias).split("-"):
        # 纯数字或数字+字母的容量段（35b / 27b / a3b / 4）整体大写
        if seg and (seg[0].isdigit() or (seg.rstrip("._").replace(".", "").isdigit())):
            out.append(seg.upper())
        else:
            out.append(seg[:1].upper() + seg[1:])
    return "-".join(out)


def model_display(alias_or_name):
    """统一的模型显示名。所有界面显示点都必须走这里，不要各自取字段。

    输入可以是 alias、文档名、文件名（含 .basalt 后缀）或任意大小写。
    输出永远是同一个字符串。
    """
    if not alias_or_name:
        return ""
    raw = str(alias_or_name).strip()
    # 文件名 → stem，再去掉量化/版权后缀（-NVFP4 / -abliterated / .basalt）
    if raw.lower().endswith(".basalt"):
        raw = raw[:-7]
    key = raw.lower()
    if key in _MODEL_ALIAS:
        return _MODEL_DISPLAY[_MODEL_ALIAS[key]]
    # 去掉量化后缀（-NVFP4 / -Q4_K_M 等）后再查一次。
    # 注意这里绝不能把 -abliterated 一起剥掉：剥了之后
    # Qwen4-35B-A3B-abliterated 会退化成 Qwen4-35B-A3B，被误认成原版。
    # abliterated 已经是规范名的一部分，必须保留。
    stripped = re.sub(r"-(nvfp4|int4|int8|q\d\w*|gguf)$", "", raw, flags=re.I)
    if stripped.lower() != key and stripped.lower() in _MODEL_ALIAS:
        return _MODEL_DISPLAY[_MODEL_ALIAS[stripped.lower()]]
    return _pretty_alias(raw)


def model_alias(display_or_name):
    """显示名 / 文件名 → 引擎 alias。用于"用户选了某个名字，要发给 API"的场合。"""
    if not display_or_name:
        return ""
    raw = str(display_or_name).strip()
    if raw.lower().endswith(".basalt"):
        raw = raw[:-7]
    key = raw.lower()
    return _MODEL_ALIAS.get(key, raw)


def _lib_doc_pack_info(content, name, pack_cell=""):
    """从模型文档页（与索引 Packs 单元格）里取三类可核信息。

    返回 (cmd, size_gib, pack_file)：
      · cmd       —— 默认包的下载命令 `hf download <repo> <file>.basalt --local-dir models`
      · size_gib  —— 默认包的体积（GiB）。只认文档里对默认包明确写出的体积；文档以十进制
                     GB 计的（"19.6 GB"）按 0.9313 换算成 GiB。找不到就是 None
                     —— 表里显示「–」，后台再去仓库清单查真实字节数。绝不按参数量猜。
      · pack_file —— 默认包的文件名（如 Qwen3.8-FN-NVFP4-DQ6_K.basalt）

    体积规则（按顺序命中即止）：
      1) 包名紧跟的括注 / 链接后的括注：
         `X.basalt` (19.6 GB, …) 或 `X.basalt` ([Hugging Face](…), 17.98 GiB)
         —— 括注里出现 without / no-vision / no drafter 的不算（那是精简版）
      2) Packs 单元格里对默认包直写体积（"default `X`, 122.6 GiB"）
      3) 文档「Pack」一节里的独立断言句：
         · 句首 "The pack is NN GiB …"        （Mistral 5）
         · 句首 "One `.basalt` file (NN GiB)" （Qwen3.6）
    其余（组件明细、加载占用、其它量化档、条件句）一律不认。文档写 "no published pack"
    的（GLM-5.3-Flash）直接给 None —— 查仓库也查不到，界面上就是「–」。
    """
    content = str(content or "")
    pack_cell = str(pack_cell or "")
    pack_re = re.compile(r"[A-Za-z0-9_.\-]+\.basalt")

    def _gb(v, unit):
        return round(float(v) * (0.9313 if str(unit).upper() == "GB" else 1.0), 1)

    def _size_in(txt):
        """txt 里第一个 GiB/GB 数字 → 换算后的 GiB。"""
        mg = re.search(r"(\d+(?:\.\d+)?)\s*(GiB|GB)\b", txt or "")
        return _gb(mg.group(1), mg.group(2)) if mg else None

    def _limited(txt):
        return bool(re.search(r"(without|no[- ]vision|no drafter|w/o)", txt or "", re.I))

    # ---- 默认包与仓库 ----
    cmd, repo, pack_file = "", "", ""
    # 文档页「Pack」一节（index.md 之类的索引页没有这一节 → 为空）
    i0 = content.find("## Pack")
    i1 = content.find("\n## ", i0 + 5) if i0 >= 0 else -1
    sec = content[i0:i1 if i1 >= 0 else len(content)] if i0 >= 0 else ""
    # 「没有已发布包」只看两处：Pack 节开头（"No published pack."）或索引 Packs 单元格里 ——
    # DeepSeek 文档里 "`-UD-Q2_K_XL` … has no published pack" 说的是另一个量化档，不是这个模型
    has_pub = not (re.search(r"\bno published pack\b", (pack_cell + "\n" + sec)[:260], re.I))
    # Packs 单元格：默认包名。
    cell_repo = ""
    if pack_cell:
        hf = re.search(r"huggingface\.co/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", pack_cell)
        if hf:
            cell_repo = hf.group(1)
        # 标记了 "default" 的包名最优先；否则第一个反引号名（"-IQ2_XXS" 这种缩略名、占位词 default 不算）
        md = re.search(r"default\s+`([^`]+)`", pack_cell)
        if md:
            pack_file = md.group(1).strip()
        else:
            flat = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", pack_cell)
            for mm in re.finditer(r"`([^`]+)`", flat):
                t = mm.group(1).strip()
                if t.startswith("-") or t.lower() == "default" or not re.search(r"[A-Za-z0-9]", t):
                    continue
                pack_file = t
                break
        if pack_file and not pack_file.lower().endswith(".basalt"):
            pack_file += ".basalt"
    # 文档里的下载命令 / 默认包名：
    #   · "default download is `X.basalt`"（Inkling）
    #   · "The default download is …"        —— 同上
    #   · `hf download <repo> <file>.basalt …`（不在 "Build / convert" 之类指令里）
    cmd, repo = "", ""
    if content:
        m1 = re.search(r"default(?: download)? is `?([A-Za-z0-9_.\-]+\.basalt)`?", content, re.I)
        if m1 and not pack_file:
            pack_file = m1.group(1)
        # hf download 扫描限于「Pack」节（有的话）—— 后面的 Build 段落里全是转换用命令
        scan = sec or content
        for m in re.finditer(r"hf download ([^\n`]+)", scan):
            c = m.group(1).strip()
            mm = pack_re.search(c)
            mr = re.match(r"([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", c)
            if not mr:
                continue
            if not mm:
                # 只下 `--local-dir ./X` 这种（源码下载），不是包
                continue
            fname = mm.group(0)
            line_start = scan.rfind("\n", 0, m.start()) + 1
            before = scan[line_start:m.start()]
            if re.search(r"\b(build|convert)\b", before, re.I):
                continue
            if not pack_file:
                pack_file, repo, cmd = fname, mr.group(1), c
                break
            if fname == pack_file:
                repo, cmd = mr.group(1), c
                break
    if not repo and cell_repo:
        repo = cell_repo
        # 文档里没有下载命令（如 DeepSeek 只给了仓库链接）：按索引里的库名拼出同样的命令 ——
        # 内置下载器的「镜像直链、断点续传」靠它工作
        if pack_file and has_pub:
            cmd = f"hf download {repo} {pack_file} --local-dir models"
    if not pack_file and content:
        # 文档正文里的第一个包文件（去掉表格行和代码块；Gemma 4 的表格里有三个包，不算）
        body = "\n".join(l for l in (sec or content).splitlines()
                         if not l.lstrip().startswith("|"))
        body = re.sub(r"```.*?```", "", body, flags=re.S)
        mf = pack_re.search(body.replace("`", " "))
        if mf:
            pack_file = mf.group(0)
    if not cmd and repo and pack_file and has_pub:
        cmd = f"hf download {repo} {pack_file} --local-dir models"
    # 索引 Packs 单元格里「整个仓库」只对应一个包时（"`Muse-...`, [Hugging Face](…)"）——
    # 文档里没给下载命令但索引给了包名：直接拼 hf download，内置下载器才有镜像直链可用
    if not cmd and pack_file and cell_repo and has_pub:
        cmd = f"hf download {cell_repo} {pack_file} --local-dir models"

    # ---- 体积 ----
    size = None
    if has_pub and pack_file:
        stem = re.sub(r"\.basalt$", "", pack_file, flags=re.I)
        needle = None
        probes = [re.escape(pack_file), re.escape("`" + stem + "`")]
        for pat in probes:
            needle = re.search(pat, content, re.I)
            if needle:
                break
        if needle:
            # 1) 包名紧跟的括注：`X.basalt` (19.6 GB, …)
            tail = content[needle.end():needle.end() + 160]
            m0 = re.match(r"`?\s*[\(（]([^\)）]{0,150})[\)）]", tail)
            if m0 and not _limited(m0.group(1)):
                size = _size_in(m0.group(1))
            # 1b) 包名后紧跟链接括注：（[Hugging Face](…), 17.98 GiB）
            if size is None and re.match(r"`?\s*\(\s*\[", tail):
                m1 = re.match(r"`?\s*\(\s*\[[^\]]*\]\([^)]*\)\s*,\s*(\d+(?:\.\d+)?)\s*(GiB|GB)\s*\)", tail)
                if m1:
                    size = _gb(m1.group(1), m1.group(2))
            # 2) 包名之后、同一句里写的体积：如 ERNIE "The ready-built pack `X.basalt` (`155.27 GiB` …)"
            if size is None and pack_file in (content[needle.start():needle.end()]):
                ls = content.rfind("\n", 0, needle.start()) + 1
                le = content.find("\n", needle.end())
                line = content[le + 1 if False else needle.end():le if le >= 0 else len(content)]
                # 只取同一句（到第一个句号 + 空格）
                sent = re.split(r"(?<=[.)])\s+(?=[A-Z])", line, 1)[0]
                # 句里有 without / no-vision 的限定语（如 "16.24 GiB without `--drafter`"）不算
                if not _limited(sent) and not re.search(r"\bwithout\b", sent, re.I):
                    size = _size_in(sent)
    if size is None and has_pub and sec:
        # 3) 「Pack」一节里的独立断言句
        for mg in re.finditer(r"(?:^|[.\n]\s*)(?:The pack is|One\s+`?\.basalt`?\s+file)\s*[\(（]?\s*"
                              r"(\d+(?:\.\d+)?)\s*(GiB|GB)\b", sec, re.I | re.M):
            after = sec[mg.end():mg.end() + 80]
            if re.search(r"(no[- ]vision|without|no drafter)", after.split("\n")[0], re.I):
                continue
            size = _gb(mg.group(1), mg.group(2))
            break
    if size is None and has_pub and pack_cell and pack_file and re.search(re.escape(pack_file), pack_cell, re.I):
        # 2b) Packs 单元格里对默认包直写体积（"default `X`, 122.6 GiB"）
        size = _size_in(pack_cell)
    return cmd, size, pack_file, repo


def _lib_doc_pack_unpub(content, pack_cell=""):
    """文档有没有明说「没有已发布的包」（index 的 Packs 单元格写 no published pack，
    或模型页 Pack 节开头写 No published pack）。GLM-5.3-Flash 就是这种：表里体积列
    显示「–」不是因为查不到，而是确实没有包。"""
    pack_cell = str(pack_cell or "")
    content = str(content or "")
    i0 = content.find("## Pack")
    i1 = content.find("\n## ", i0 + 5) if i0 >= 0 else -1
    sec = content[i0:i1 if i1 >= 0 else len(content)] if i0 >= 0 else ""
    return bool(re.search(r"\bno published pack\b", (pack_cell + "\n" + sec)[:260], re.I))


def _hub_direct_url(repo, name, base="https://hf-mirror.com"):
    """按 HF 仓库 + 文件名拼出镜像直链（与 hub_repo_files 给出的 url 同一格式）。
    用于“继续”已暂停的下载——暂停后不需要再列一次仓库才能拿到直链。"""
    repo = str(repo or "").strip().strip("/")
    name = str(name or "").strip().lstrip("/")
    if not repo or not name or "/" not in repo:
        return ""
    return "%s/%s/resolve/main/%s" % (base, repo, urllib.parse.quote(name))


# 体积列「没数」时的短徽标（进 Treeview 单元格，字体固定，不能太长）。
# 值取 i18n 的 key，或 zh/en 二元组。
_LIB_SIZE_BADGE = {
    "err:norepo": ("未发布", "no pack"),
    "err:nofile": ("仓库无此包", "not in repo"),
    "err:fail": ("仓库查询失败", "repo lookup failed"),
    "err:many": ("包名对不上", "name mismatch"),
    "err:hub": ("无 .basalt 包", "no .basalt"),
    "pending": ("查询中…", "checking…"),
}


def _lib_size_badge(st):
    """size_state → 体积列里的短徽标文字（按当前语言）。"""
    v = _LIB_SIZE_BADGE.get(st or "")
    if not v:
        return ""
    return v[1] if LANG == "en" else v[0]


# ---------------------------------------------------------------- 本机体检与适配判断
# 判断一个 .basalt 能否在本机跑，只需要三个数：文件大小、显存总量、内存总量。
# basalt 的做法是把专家（experts）留在 SSD、按需换入显存，所以判定不是"文件必须塞进显存"，
# 而是"内存够不够放 KV 与运行时（决定能不能启动）+ 显存能常驻多少专家（决定多快）"。
# 关键：**显存小只是慢，不构成"跑不了"**。早期版本把 KV/运行时当成固定 8.42 GiB，
# 把所有显存小于该值的机器判成"不可行"并劝人去连服务器 —— 那是错的，已修正。
FIT_OK, FIT_TIGHT, FIT_SLOW, FIT_NO = "fit.ok", "fit.tight", "fit.slow", "fit.no"

# 12GB 显存实测基准（开发机，Qwen4-35B-A3B 32GB 文件）：
#   显存 11.94 GB · 专家缓存仅 2.28 GB · 1286/10240 槽位（驻留 12.6%）· 解码 45~65 tok/s
# 关键：速度不跟"驻留比例"线性相关。MoE 的路由高度集中，少量热专家承担大部分命中，
# 所以即使只驻留 12%，命中率也能到 70% 以上。真正决定生死的是"内存够不够放下
# KV 缓存 + 运行时"，而不是"显存能装多少专家"。
_FIT_BASELINE = {"vram": 11.94, "ram": 33.9, "size": 32.0, "ratio": 0.126}
# 显存里留给 KV/运行时的**下限**（不是实测值）。引擎会按可用显存自己收缩上下文，
# 所以显存小于 8.42 GiB 照样能跑 —— 早期把实测值当固定门槛是错的。
_VRAM_FLOOR = {"kv_min": 2.5, "kv_runtime": 8.42, "desktop": 0.0}
# 内存里留给运行时与 KV 的部分。扣掉之后剩下的才能当页缓存。
_RAM_FLOOR = 6.0


# ---------------------------------------------------------------- 本机硬件探测
# 引擎不在时，界面上的显卡/处理器/内存不该是空的：这些信息启动器自己能读，
# 不需要引擎。首次安装的人连引擎都还没有，正是最需要先看清这台机器能跑什么
# 的时候 —— 全靠引擎上报的话，那一屏就只剩「–%」和「0.0 GiB」。
_LOCAL_HW = {"at": 0.0, "data": None}
_LOCAL_HW_TTL = 5.0          # 秒；实时读数（负载/显存占用）走这个周期
_LOCAL_HW_STATIC = {"data": None}   # 型号、总容量这类不变的东西，只读一次


def _run_quiet(cmd, timeout=6):
    """跑一条命令取 stdout；失败返回空串。不弹窗、不抛错。"""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           creationflags=(0x08000000 if sys.platform == "win32" else 0))
        raw = r.stdout or b""
        for enc in ("utf-8", "gbk"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
        return raw.decode("utf-8", "replace")
    except Exception:
        return ""


def local_gpus():
    """用 nvidia-smi 读显卡：型号、显存总量/占用、利用率、温度、驱动、CUDA。

    没有 NVIDIA 卡、没装驱动、或被静音的机器上一律返回 []，
    调用方据此显示「未检测到 NVIDIA 显卡」，而不是报错。
    """
    out = _run_quiet([
        "nvidia-smi",
        "--query-gpu=index,name,memory.total,memory.used,utilization.gpu,"
        "temperature.gpu,driver_version,power.draw,power.limit,"
        "pcie.link.gen.current,pcie.link.gen.max,pcie.link.width.current,"
        "clocks.sm,clocks.mem",
        "--format=csv,noheader,nounits",
    ])
    if not out.strip():
        # 扩展字段在老驱动上可能整体不被接受：退回基础查询，至少保住型号与显存
        out = _run_quiet([
            "nvidia-smi",
            "--query-gpu=index,name,memory.total,memory.used,utilization.gpu,"
            "temperature.gpu,driver_version",
            "--format=csv,noheader,nounits",
        ])
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            continue
        try:
            idx = int(parts[0])
        except ValueError:
            continue

        def _n(s):
            try:
                return float(s)
            except ValueError:
                return None

        def _i(s):
            v = _n(s)
            return int(v) if v is not None else None

        mt, mu = _n(parts[2]), _n(parts[3])
        g = {
            "index": idx,
            "name": parts[1],
            "mem_total": int(mt * 1048576) if mt is not None else None,
            "mem_used": int(mu * 1048576) if mu is not None else None,
            "util": _i(parts[4]),
            "temp": _i(parts[5]),
            "driver": parts[6] or None,
        }
        # 扩展字段（功耗 / PCIe / 频率）：老驱动或某些卡会返回 [N/A]，
        # 解析失败就留 None，界面按缺失整段省略。
        if len(parts) >= 14:
            g.update({
                "power": _n(parts[7]), "power_limit": _n(parts[8]),
                "pcie_gen": _i(parts[9]), "pcie_gen_max": _i(parts[10]),
                "pcie_width": _i(parts[11]),
                "sm_clock": _i(parts[12]), "mem_clock": _i(parts[13]),
            })
        gpus.append(g)
    return gpus


# ---- 不依赖引擎的硬件采样：nvidia-smi 实时读数 + 60 秒历史，供硬件页直接使用
_HW_BG = {"at": 0.0, "data": None, "hist": {}}      # hist: {gpu_index: {util: [], power: [], temp: [], mem: []}}
_HW_BG_TTL = 1.5
_HW_DISK = {"at": 0.0, "list": []}
_HW_DISK_TTL = 20.0


def hw_disks():
    """本机各盘容量（只查有盘符的可移动/固定盘）。20 s 缓存，**不要在 UI 线程直接调用**。"""
    now = time.time()
    if _HW_DISK["list"] and now - _HW_DISK["at"] < _HW_DISK_TTL:
        return _HW_DISK["list"]
    import string as _string
    out = []
    for l in _string.ascii_uppercase:
        p = l + ":\\"
        try:
            if not os.path.exists(p):
                continue
            u = os.statvfs(p) if hasattr(os, "statvfs") else None
            if u is not None:
                out.append({"letter": l + ":", "total": u.f_frsize * u.f_blocks,
                            "free": u.f_frsize * u.f_bavail})
            else:
                import shutil as _sh
                du = _sh.disk_usage(p)
                out.append({"letter": l + ":", "total": du.total, "free": du.free})
        except Exception:
            continue
    _HW_DISK["at"] = now
    _HW_DISK["list"] = out
    return out


def hw_sample_once(force=False):
    """采一次本机硬件（GPU nvidia-smi + CPU/内存系统接口）。返回 hardware 形状。

    带 1.5 s 缓存：多页绘制时不会重复起子进程。**不要在 UI 线程调用**。
    """
    now = time.time()
    if not force and _HW_BG["data"] and now - _HW_BG["at"] < _HW_BG_TTL:
        return _HW_BG["data"]
    try:
        g = local_gpus()
    except Exception:
        g = []
    live = local_cpu_ram() or {}
    try:
        _disks = hw_disks()
    except Exception:
        _disks = []
    data = {"gpus": g, "cpu": live.get("cpu"), "ram_used": live.get("ram_used"),
            "ram_total": live.get("ram_total"), "disk_read_mb": None,
            "disk_hist": [], "cpu_name": live.get("cpu_name"),
            "cores": live.get("cores"), "threads": live.get("threads"),
            "disks": _disks}
    _HW_BG["at"] = now
    _HW_BG["data"] = data
    hist = _HW_BG["hist"]
    # CPU / 内存历史（同 60 点上限），给硬件页的趋势线用
    h_cpu = hist.setdefault("_cpu", {"v": []})
    h_ram = hist.setdefault("_ram", {"v": []})
    if data.get("cpu") is not None:
        h_cpu["v"].append(round(float(data["cpu"]), 1))
        if len(h_cpu["v"]) > 60:
            del h_cpu["v"][:-60]
    if data.get("ram_used") and data.get("ram_total"):
        h_ram["v"].append(round(data["ram_used"] / float(data["ram_total"]), 4))
        if len(h_ram["v"]) > 60:
            del h_ram["v"][:-60]
    for gg in g:
        k = gg.get("index")
        h = hist.setdefault(k, {"util": [], "power": [], "temp": [], "mem": []})
        for key, src in (("util", "util"), ("power", "power"), ("temp", "temp"),
                         ("mem", "mem_used")):
            v = gg.get(src)
            if v is not None:
                h[key].append(v if key != "mem" else round(v / 1073741824.0, 2))
        for key in h:
            if len(h[key]) > 60:
                del h[key][:-60]
    return data


def hw_sample_other_hist():
    """CPU 占用与内存占用比例的 60 点历史（本机采样）。"""
    h = _HW_BG["hist"] or {}
    return {"cpu": list((h.get("_cpu") or {}).get("v") or []),
            "ram": list((h.get("_ram") or {}).get("v") or [])}


def hw_sample_hist():
    """当前 GPU 历史（与引擎 /api/state 的 history.gpus 同形）。"""
    out = []
    for k, h in (_HW_BG["hist"] or {}).items():
        if not isinstance(k, int):
            continue
        out.append({"index": k, "util": list(h.get("util") or []),
                    "power": list(h.get("power") or []),
                    "temp": list(h.get("temp") or []),
                    "mem_used": [round(v * 1073741824) for v in (h.get("mem") or [])]})
    return out


def _cpu_name():
    """处理器型号。优先读注册表，避开 wmic（Windows 11 24H2 已移除）。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            v, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            if v and str(v).strip():
                return str(v).strip()
    except Exception:
        pass
    out = _run_quiet(["wmic", "cpu", "get", "Name", "/format:csv"])
    for line in out.splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) >= 2 and cells[-1] and cells[-1].upper() != "NAME":
            return cells[-1]
    return os.environ.get("PROCESSOR_IDENTIFIER") or None


def _cpu_counts():
    """(物理核数, 逻辑核数)。

    GetLogicalProcessorInformation 返回变长记录数组，每条是
    SYSTEM_LOGICAL_PROCESSOR_INFORMATION：
        ULONG_PTR ProcessorMask;       // 指针宽（x64 为 8）
        LOGICAL_PROCESSOR_RELATIONSHIP Relationship;  // 4 字节
        <union>                        // 长度随关系类型变化
    用 ctypes 定义好 union 的最大尺寸后按 sizeof 步进即可正确遍历。
    之前按定长 16 硬解实测把 20 核算成 54，就是因为忽略了 union 尺寸差异。
    """
    threads = os.cpu_count() or None
    cores = None
    try:
        class _CacheDescriptor(ctypes.Structure):
            _fields_ = [("Level", ctypes.c_ubyte), ("Associativity", ctypes.c_ubyte),
                        ("LineSize", ctypes.c_ushort), ("CacheSize", ctypes.c_ulong),
                        ("Type", ctypes.c_ulong)]

        class _Union(ctypes.Union):
            _fields_ = [("ProcessorCore", ctypes.c_ubyte),
                        ("NumaNode", ctypes.c_ulong),
                        ("Cache", _CacheDescriptor),
                        ("Reserved", ctypes.c_ulonglong * 2)]

        class _SLPI(ctypes.Structure):
            _fields_ = [("ProcessorMask", ctypes.c_size_t),
                        ("Relationship", ctypes.c_ulong),
                        ("U", _Union)]

        buf_len = ctypes.c_ulong(0)
        ctypes.windll.kernel32.GetLogicalProcessorInformation(None, ctypes.byref(buf_len))
        if not buf_len.value:
            return cores, threads
        n = buf_len.value // ctypes.sizeof(_SLPI)
        arr = (_SLPI * n)()
        if not ctypes.windll.kernel32.GetLogicalProcessorInformation(
                ctypes.byref(arr), ctypes.byref(buf_len)):
            return cores, threads
        n_core = sum(1 for i in range(n) if arr[i].Relationship == 0)
        cores = n_core or None
    except Exception:
        cores = None
    if not cores:
        cores = threads
    return cores, threads


def local_cpu_ram():
    """处理器与内存。全部走 Windows 自身的接口，不依赖 psutil，也不起子进程。"""
    out = {"cpu_name": None, "cores": None, "threads": None,
           "cpu": None, "ram_total": None, "ram_used": None}
    out["cpu_name"] = _cpu_name()
    out["cores"], out["threads"] = _cpu_counts()
    # 内存：GlobalMemoryStatusEx 直接问内核，比 wmic 快且不受编码影响
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        ms = MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            out["ram_total"] = int(ms.ullTotalPhys)
            out["ram_used"] = int(ms.ullTotalPhys - ms.ullAvailPhys)
    except Exception:
        pass
    # CPU 占用：两次 GetSystemTimes 之差
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]

        def _ft():
            idle, kern, user = FILETIME(), FILETIME(), FILETIME()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern),
                                                  ctypes.byref(user))

            def v(f):
                return (f.hi << 32) | f.lo

            return v(idle), v(kern), v(user)

        i0, k0, u0 = _ft()
        time.sleep(0.12)
        i1, k1, u1 = _ft()
        tot = (k1 - k0) + (u1 - u0)
        if tot > 0:
            out["cpu"] = max(0, min(100, int(round(100 * (1 - (i1 - i0) / tot)))))
    except Exception:
        pass
    return out


def local_hw_static():
    """静态部分：型号、核数、显存总量、驱动。只探一次，之后常驻内存。

    绘制路径必须只看这份缓存。`local_hw()` 会起 nvidia-smi 子进程并等待，
    实测一次 340~400 ms；把它放进 draw_hw 里，首次进硬件页就会卡 0.4 秒。
    """
    if _LOCAL_HW_STATIC["data"] is None:
        base = local_cpu_ram()
        base["gpus"] = local_gpus()
        _LOCAL_HW_STATIC["data"] = base
    return _LOCAL_HW_STATIC["data"]


def local_hw(force=False):
    """本机硬件快照，形状与引擎上报的 hardware 一致，可直接喂给硬件页。

    引擎在线时仍以引擎数据为准（它能报 PCIe 速率、专家分布这些启动器看不到的
    东西）；这个函数只在引擎离线时兜底。

    注意：会起子进程（nvidia-smi），**不要在绘制回调里调用**。
    界面绘制用 local_hw_static()；需要实时值的场合由后台线程调用本函数。
    """
    now = time.time()
    if not force and _LOCAL_HW["data"] and now - _LOCAL_HW["at"] < _LOCAL_HW_TTL:
        return _LOCAL_HW["data"]
    if _LOCAL_HW_STATIC["data"] is None or force:
        base = local_cpu_ram()
        base["gpus"] = local_gpus()
        _LOCAL_HW_STATIC["data"] = base
    data = dict(local_hw_static())
    # 实时部分每次重读
    live = local_cpu_ram()
    for k in ("cpu", "ram_used", "ram_total"):
        if live.get(k) is not None:
            data[k] = live[k]
    g = local_gpus()
    if g:
        data["gpus"] = g
    _LOCAL_HW["at"], _LOCAL_HW["data"] = now, data
    return data


def local_vram_total_gib():
    """本机显存总量（GiB）。取最大那张卡；没有卡返回 0。"""
    g = local_gpus()
    if not g:
        return 0.0
    return max((x.get("mem_total") or 0) for x in g) / 1073741824.0


def local_ram_total_gib():
    h = _LOCAL_HW_STATIC["data"] or local_cpu_ram()
    return (h.get("ram_total") or 0) / 1073741824.0




def _discover_roots():
    """新用户首次启动时可能把引擎放在哪：启动器旁边、上级目录、常见安装盘根。只读目录名，很便宜。"""
    roots = []
    here = APP_HOME
    for r in (here, os.path.dirname(here), os.path.dirname(os.path.dirname(here))):
        if r and r not in roots:
            roots.append(r)
    for drive in ("D:", "E:", "C:", "F:"):
        for nm in ("Basalt", "basalt"):
            r = os.path.join(drive + os.sep, nm)
            if os.path.isdir(r) and r not in roots:
                roots.append(r)
    home = os.path.expanduser("~")
    for nm in ("Basalt", ".basalt", "basalt"):
        r = os.path.join(home, nm)
        if os.path.isdir(r) and r not in roots:
            roots.append(r)
    return roots


def _newest_engine_dir_in(parent):
    """在 parent 下找 basalt-v* 目录，返回 (版本字符串, 目录) 中版本最新的那个；找不到 ("", "")。"""
    best = ("", "")
    try:
        for nm in os.listdir(parent):
            p = os.path.join(parent, nm)
            if not (os.path.isdir(p) and nm.lower().startswith("basalt-v")):
                continue
            if not (os.path.isfile(os.path.join(p, "bin", "basalt.exe"))
                    or os.path.isfile(os.path.join(p, "basalt.exe"))):
                continue
            ver = nm[len("basalt-v"):].split("-")[0]
            if not best[0] or _ver_tuple(ver) > _ver_tuple(best[0]):
                best = (ver, p)
    except Exception:
        pass
    return best


def auto_discover_engine():
    """首次运行（没有任何引擎配置）时自动寻找本机 Basalt。
    返回 dict: {cwd, config, engine_dir, exe, models_dir}；找不到返回 {}。
    顺序：根目录的 basalt_config.json → basalt_config.json 里的 models 相对路径 → models/ 目录。
    只写磁盘路径，不改任何引擎文件。"""
    for parent in _discover_roots():
        eng_dir = ""
        cfg = ""
        for nm in ("basalt_config.json", "config.json"):
            c = os.path.join(parent, nm)
            if os.path.isfile(c):
                cfg = c
                break
        ver, sub = _newest_engine_dir_in(parent)
        if sub:
            eng_dir = sub
            if not cfg:
                for nm in ("basalt_config.json", "config.json"):
                    c = os.path.join(sub, nm)
                    if os.path.isfile(c):
                        cfg = c
                        break
        if not eng_dir and cfg:
            # 引擎就是 parent 本身（bin/basalt.exe 或 basalt.exe）
            if os.path.isfile(os.path.join(parent, "bin", "basalt.exe")):
                eng_dir = parent
            elif os.path.isfile(os.path.join(parent, "basalt.exe")):
                eng_dir = parent
        if not eng_dir and not cfg:
            continue
        # 模型目录：配置里的文件 → parent/models → eng_dir/models
        mdir = ""
        if cfg:
            try:
                with open(cfg, encoding="utf-8") as f:
                    raw = f.read()
                raw = re.sub(r"(?m)^\s*//.*$", "", raw)
                data = json.loads(raw)
                for m in (data.get("models") or []):
                    p = str(m.get("model") or m.get("path") or "")
                    if p:
                        mp = p if os.path.isabs(p) else os.path.join(os.path.dirname(cfg), p)
                        mp = os.path.dirname(mp)
                        if os.path.isdir(mp):
                            mdir = mp
                            break
            except Exception:
                pass
        for cand in (mdir, os.path.join(parent, "models"),
                     os.path.join(eng_dir or "", "models") if eng_dir else ""):
            if cand and os.path.isdir(cand):
                mdir = cand
                break
        if not mdir:
            mdir = ""
        exe = ""
        for e in (os.path.join(eng_dir, "bin", "basalt.exe") if eng_dir else "",
                  os.path.join(eng_dir, "basalt.exe") if eng_dir else "",
                  os.path.join(parent, "bin", "basalt.exe")):
            if e and os.path.isfile(e):
                exe = e
                break
        return {"cwd": parent, "config": cfg, "engine_dir": eng_dir, "exe": exe,
                "models_dir": mdir}
    return {}


def scan_disk_for_engine(extra_roots=None, max_depth=4, stop=None, progress=None):
    """在磁盘上找 Basalt 安装（引擎页「自动查找」按钮用）。只读目录名，常见目录优先，
    最多下探 max_depth 层，跳过 .venv / node_modules 这类大目录。
    返回 {engine_dir, exe, config, models_dir, candidates}。"""
    seen = set()
    roots = []
    for r in _discover_roots() + list(extra_roots or []):
        if r and os.path.isdir(r) and r not in seen:
            seen.add(r)
            roots.append(r)

    def _walk(root, depth):
        try:
            names = os.listdir(root)
        except Exception:
            return
        if progress:
            progress(root)
        for nm in names:
            if stop is not None and stop.is_set():
                return
            p = os.path.join(root, nm)
            if not os.path.isdir(p):
                continue
            low = nm.lower()
            if low in (".venv", "venv", "node_modules", "__pycache__", ".git", "windows", "program files",
                       "program files (x86)", "appdata", "system volume information", "$recycle.bin"):
                continue
            if low.startswith("basalt"):
                hits = _engine_hits(p)
                if hits:
                    yield hits
                continue
            if depth > 1:
                for x in _walk(p, depth - 1):
                    yield x

    found = []
    for root in roots:
        if stop is not None and stop.is_set():
            break
        for hits in _walk(root, max_depth) or ():
            found.append(hits)
    best = None
    for hits in found:
        if best is None:
            best = hits
            continue
        a = _ver_tuple(hits.get("version") or "")
        b = _ver_tuple(best.get("version") or "")
        if a > b:
            best = hits
    return best or {}


def _engine_hits(folder):
    """判断 folder 是不是引擎安装目录或它的容器。返回 dict 或 None。"""
    exe = ""
    for rel in ("bin\\basalt.exe", "basalt.exe"):
        c = os.path.join(folder, rel)
        if os.path.isfile(c):
            exe = c
            break
    if not exe:
        return None
    eng = folder if os.path.basename(exe).lower() == "basalt.exe" and os.path.dirname(exe) != folder else folder
    if os.path.dirname(exe) == folder:
        eng = folder          # 形如 basalt-v0.8.0-windows-x64\basalt.exe
    ver = ""
    nm = os.path.basename(eng)
    m = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", nm)
    if m:
        ver = m.group(1)
    cfg = ""
    for cand in (os.path.join(eng, "basalt_config.json"),
                 os.path.join(os.path.dirname(eng), "basalt_config.json"),
                 os.path.join(folder, "basalt_config.json")):
        if os.path.isfile(cand):
            cfg = cand
            break
    mdir = ""
    for cand in (os.path.join(os.path.dirname(eng), "models"),
                 os.path.join(eng, "models"),
                 os.path.join(os.path.dirname(os.path.dirname(eng)), "models")):
        if os.path.isdir(cand):
            mdir = cand
            break
    return {"engine_dir": eng, "exe": exe, "config": cfg, "models_dir": mdir,
            "version": ver, "cwd": os.path.dirname(eng)}


def fit_verdict(size_gib, vram_total_gib, ram_total_gib):
    """返回 (档位, 专家驻留比例, 说明键)。数据只来自本机硬件与文件大小，不联网。

    判据分两件事，**不能混为一谈**：
      · 能不能启动 —— 看内存。KV 缓存与页缓存要落在内存里，模型文件本身在固态盘上，
        所以显存再小也只是慢，不构成"跑不了"。
      · 跑多快 —— 看显存能常驻多少专家。

    早期版本把「KV + 运行时」当成从 11.94 GiB 那台机器反解出来的固定 8.42 GiB，
    于是任何显存小于 8.42 GiB 的机器都算得 0 驻留、被判成「不可行」，界面还劝人去连服务器。
    这是错的：8 GiB 显存跑 32 GB 模型完全能跑，只是更慢。显存不足只降速，不否决。
    """
    if not size_gib:
        return None, None, None
    if not vram_total_gib:
        # 没有显卡才是真的不能在本机推理（引擎需要 CUDA）
        return FIT_NO, 0.0, "fit.noGpu"

    # 显存里放不进专家的部分。引擎会按可用显存自己收缩 KV 与上下文，
    # 所以这里给一个下限而不是实测值：低于它也能跑，只是 KV 更小、上下文更短。
    floor = _VRAM_FLOOR["kv_min"]
    vram_for_experts = max(0.0, vram_total_gib - floor)
    ratio = min(1.0, vram_for_experts / size_gib) if size_gib else 0.0

    # 内存要能放下 KV 与运行时，外加一部分页缓存；这是启动的硬条件。
    ram_headroom = ram_total_gib - _RAM_FLOOR
    if ram_headroom <= 0:
        # 内存连运行时都放不下 —— 这才是真正的"跑不动"
        return FIT_NO, ratio, "fit.noRam"

    ref = _FIT_BASELINE["ratio"]
    # 基准机（约 12 GiB / 32 GB 模型）实测驻留 12.6% 对应 45~65 tok/s。
    # 用 kv_min 反解会让基准机自己算出 29.5% → 误报 55~75，所以按实测值锚定：
    # 显存达到基准水平即视为基准速度，超出部分才算更快。
    # 注意 vram 来自 nvidia-smi 的 MiB 整数，11.94 GiB 那张卡读出来是 12.0；
    # 先在函数入口取整到 0.1 GiB，跟界面显示的值保持一致 —— 否则界面写
    # "11.9 GiB"、判定却按 12.0 算，结论速度会凭空快一档。
    vram_shown = round(vram_total_gib, 1)
    base_shown = round(_FIT_BASELINE["vram"], 1)   # 11.94 → 11.9
    eff = min(ratio, ref) if vram_shown <= base_shown else ratio
    if eff >= ref * 0.6 and ram_headroom >= size_gib * 0.25:
        # 显存能给出接近基准的专家空间，且内存能缓存相当一部分溢出专家
        return FIT_OK, eff, "fit.ok"
    if ram_headroom >= size_gib * 0.12:
        # 跑得起来，只是专家大多要从固态盘换入，速度明显下降
        return FIT_TIGHT, eff, "fit.tight"
    # 内存太少、页缓存几乎为零：能启动但会慢到没有实用价值
    return FIT_SLOW, eff, "fit.slow"


def fit_speed_hint(ratio, vram_total_gib, ram_headroom_gib=None, size_gib=None):
    """按专家驻留比例给出解码速度区间。以本机实测（12.6% → 45~65 tok/s）为锚点外推。

    ratio 为 0（显存全被 KV/运行时占满）时仍有速度：引擎会收缩上下文继续跑，
    只是每一步都要从固态盘取专家。早期版本这里返回空串，界面就显示不出速度。

    给了 ram_headroom_gib 与 size_gib 时，内存不足也要压速度区间 ——
    页缓存太小意味着连"从固态盘换入"都频繁失效，这比显存小更伤。
    """
    ref = _FIT_BASELINE["ratio"]          # 0.126 对应 45~65
    k = (ratio or 0.0) / ref              # 相对基准的倍数
    if k >= 4.0:
        lo, hi = 90, 140
    elif k >= 2.4:
        lo, hi = 65, 95
    elif k >= 1.4:
        lo, hi = 55, 75
    elif k >= 0.85:
        lo, hi = 45, 65
    elif k >= 0.5:
        lo, hi = 20, 40
    elif k >= 0.25:
        lo, hi = 8, 18
    elif k > 0:
        lo, hi = 4, 8
    else:
        lo, hi = 1, 4

    # 内存扣掉运行时后，页缓存能覆盖模型的多大比例；覆盖不足要按比例压速度
    if ram_headroom_gib is not None and size_gib:
        cover = max(0.0, min(1.0, ram_headroom_gib / size_gib))
        if cover < 0.25:
            f = 0.25 + cover * 2.0       # 0 → 0.25，0.25 → 0.75
            lo, hi = max(1, int(lo * f)), max(2, int(hi * f))
    return "%d–%d" % (lo, hi)


def parse_size_gib(nbytes):
    return None if not nbytes else round(nbytes / 1073741824.0, 1)


# ---------------------------------------------------------------- 引擎安装
# 首次使用的人可能连引擎都还没有。启动器不该假设"引擎已经装好、正在运行"，
# 否则整个界面就是一屏空表 —— 而安装引擎与挑选模型恰恰是他打开软件的第一件事。
ENGINE_ASSET = "basalt-v{v}-windows-x64.zip"
# 直连 GitHub 实测极慢（60 秒只走了 160 KB），必须按顺序试镜像。
# 通道按实测可用性排序；前一个失败自动换下一个，全失败再给手动指引。
#
# 2026-12-21 实测：ghfast.top 和 gh.llkk.cc 已停止服务，返回的是域名停放
# 页（1.6 KB 的 Cloudflare parking HTML），已从列表里移除；目前只剩
# gh-proxy.com 稳定，最后直连兜底。
DL_MIRRORS = ("https://gh-proxy.com/{url}", "{url}")


def _engine_asset_url(tag, version):
    """从 tag 拼出 windows-x64 发行包地址。

    version 可能是 tag 字符串、`_ver_tuple()` 出来的元组，或空 —— 三种都要
    能拼。早先只认字符串，传元组进来直接 AttributeError，而调用方此时已经
    把界面切到"正在下载"，异常被后台线程吞掉，界面就永远停在下载中。
    """
    if isinstance(version, (tuple, list)):
        version = ".".join(str(x) for x in version) if version else ""
    v = str(version or tag or "").strip().lstrip("v")
    if not v:
        v = str(tag or "").strip().lstrip("v")
    return (f"https://github.com/{ENGINE_REPO}/releases/download/{tag}/"
            + ENGINE_ASSET.format(v=v))


def engine_install_dir():
    """引擎装到哪：应用同级目录优先，不可写时退回用户目录。

    判据必须排除 _MEIPASS。onefile 解包目录**是可写的**（临时目录），
    光看 _dir_writable 会判成「能装」；但那个目录随进程退出被删除，
    装进去的引擎下次启动就没了 —— 用户会看到"刚装好又要重装"。
    """
    mei = os.path.normcase(getattr(sys, "_MEIPASS", "") or "\0")
    cands = [APP_HOME, os.path.join(os.path.expanduser("~"), "Basalt")]
    for base in cands:
        if mei and os.path.normcase(base).startswith(mei):
            continue
        if _dir_writable(base):
            return os.path.join(base, "engine")
    # 两处都不可写：仍然给出用户目录，由下载流程在失败时报出确切原因
    return os.path.join(cands[-1], "engine")


def _dir_writable(d):
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".write-probe")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except Exception:
        return False


def download_engine(tag, version, dest_dir, progress=None, cancel=None):
    """下载并解压引擎发行包。

    progress(done_bytes, total_bytes, rate_bytes, stage) 可选。
      只给字节数，不给百分比：镜像站常把 Content-Length 抹掉（分块传输），
      拿不到总长时百分比无从算起，界面据此自己决定画确定条还是活动条。
      total 为 0 表示服务端没报总长；stage 是 "dl" / "unzip"。
      限流在这里做（每 200ms 至多一次），不把界面刷新的节奏交给网络。
    cancel 是一个 threading.Event，置位后尽快退出（关窗口、用户点取消）。
    返回 (ok, message, engine_root)。任何一步失败都把原因带回去，不静默返回。
    """
    import hashlib
    import zipfile
    import time as _t

    url = _engine_asset_url(tag, version)
    os.makedirs(dest_dir, exist_ok=True)
    zpath = os.path.join(dest_dir, os.path.basename(url))
    last_err = ""
    state = {"last": 0.0, "total": 0, "t0": 0.0, "d0": 0}

    def emit(done, total, stage):
        if not progress:
            return
        now = _t.time()
        if stage == "dl" and now - state["last"] < 0.2 and done < total:
            return                       # 限流，但最后一帧一定放出去
        rate = 0
        if stage == "dl" and state["t0"]:
            dt = max(0.001, now - state["t0"])
            rate = int(max(0, done - state["d0"]) / dt)
        state["last"] = now
        progress(done, total, rate, stage)

    # 下载：逐个镜像试；镜像站把大文件下载限速得很厉害，所以：
    #  1) 保留已下载的 .part，换镜像时带 Range 续传（上一轮已下 60MB 不白费）；
    #  2) 连接超时与读超时分设（连接 15s 内必须建立，读 60s 内必须来数据）；
    #  3) 每收到一块就报进度，界面不会「停在 0% 像卡死」。
    part = zpath + ".part"
    ok = False
    for tpl in DL_MIRRORS:
        target = tpl.format(url=url)
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        try:
            hdr = {"User-Agent": "basalt-launcher/" + APP_VERSION}
            if have:
                hdr["Range"] = "bytes=%d-" % have
            req = urllib.request.Request(target, headers=hdr)
            with urllib.request.urlopen(req, timeout=15) as r:
                clen = int(r.headers.get("Content-Length") or 0)
                cr = r.headers.get("Content-Range") or ""
                rng_hdr = r.headers.get("Range") or ""
                status = getattr(r, "status", 200) or 200
                # 失效镜像/停放页会返回 text/html 的 200（一两 KB），当 zip 存
                # 下来后面解压才报错；这里先拦掉，换下一个镜像。
                if (r.headers.get("Content-Type") or "").lower().startswith("text/html"):
                    raise RuntimeError("mirror returned html page")
                # 服务端若不支持 Range 而整包回 200：已下的数据作废，从头写，
                # 否则会把整包接在半截文件后面（文件翻倍、zip 解不开）。
                if have and status != 206:
                    have = 0
                    try:
                        os.remove(part)
                    except Exception:
                        pass
                total = 0
                if "/" in cr:
                    try:
                        total = int(cr.rsplit("/", 1)[1])
                    except Exception:
                        total = 0
                if total and have:
                    pass
                elif clen:
                    total = clen + have      # 续传时 Content-Length 只是剩余段
                state["total"] = total
                got = have
                state["t0"] = _t.time()
                state["d0"] = have
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise RuntimeError("cancelled")
                        chunk = r.read(262144)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        emit(got, total, "dl")
                emit(got, total if total else got, "dl")
                if total and got < total:
                    raise RuntimeError(f"incomplete: {got}/{total}")
            ok = True
            break
        except Exception as e:
            last_err = str(e)
            # 续传文件保留：换下一个镜像接着下；只有被取消/明确不可续
            # （服务端 416 之类）才清掉
            if cancel is not None and cancel.is_set():
                break
            continue
    if not ok:
        return False, last_err or "download failed", None
    try:
        os.replace(part, zpath)
    except Exception:
        pass

    # 解压：发行包里是 basalt-v<ver>-windows-x64/ 一层目录，去掉这层落到 dest。
    # 这里也报进度：解压 200MB 要十几秒，界面停在 100% 不动同样像卡死。
    try:
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            files = [n for n in names if n.strip() and not n.endswith("/")]
            un_total = sum(z.getinfo(n).file_size for n in files) or 1
            un_done = 0
            top = ""
            if names:
                first = names[0].split("/")[0]
                if all(n.startswith(first + "/") for n in names if n.strip()):
                    top = first + "/"
            for n in files:
                rel = n[len(top):] if top and n.startswith(top) else n
                out = os.path.join(dest_dir, rel)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(n) as src, open(out, "wb") as dst:
                    while True:
                        b = src.read(1048576)
                        if not b:
                            break
                        dst.write(b)
                        un_done += len(b)
                        emit(un_done, un_total, "unzip")
    except Exception as e:
        return False, "unzip: " + str(e), None

    exe = os.path.join(dest_dir, "bin", "basalt.exe")
    if not os.path.isfile(exe):
        # 有些包不带 bin\ 这一层，直接躺在根上
        alt = os.path.join(dest_dir, "basalt.exe")
        if os.path.isfile(alt):
            exe = alt
        else:
            return False, "basalt.exe not found after extraction", None
    # 记下版本。发行包里没有 VERSION 文件，exe 也不回显版本，不写这一步
    # 「引擎」页就永远显示不出已装的是哪个版本。
    try:
        with open(os.path.join(dest_dir, "VERSION"), "w", encoding="utf-8") as f:
            f.write(tag or version or "")
    except Exception:
        pass
    # 安装包本身已解压完，删掉 zip 省下 80 MB
    try:
        os.remove(zpath)
    except Exception:
        pass
    return True, "", dest_dir


def write_default_engine_config(engine_root, models_dir, api_key="", port=8080,
                               model_id="", max_context=65536):
    """在引擎根目录写一份能直接跑的 basalt_config.json。

    只写启动必需项，其余交给引擎默认值 —— 多写反而容易与被装版本不兼容。
    """
    cfg = {
        "version": 2,
        "port": port,
        "api_key": api_key or "",
        "max-context": int(max_context),
        "kv": "int8",
        "max-running": 1,
        "models": [{"id": model_id or "local", "path": models_dir}] if models_dir else [],
    }
    p = os.path.join(engine_root, "basalt_config.json")
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return p
    except Exception:
        return None


def engine_local_version(engine_root):
    """已装引擎的版本号。取不到返回 None（未安装）。

    发行包里**没有** VERSION 文件，`basalt.exe` 也不回显任何版本信息
    （实测 --version / --help / serve --help 均无输出），所以版本只能由
    安装方落盘：下载完成后写一个 VERSION 文件记下当时的 tag。
    目录名带版本的情况（手动解压得到 basalt-v0.7.3-windows-x64/）也认。
    """
    if not engine_root or not os.path.isdir(engine_root):
        return None
    for rel in ("VERSION", os.path.join("bin", "VERSION")):
        p = os.path.join(engine_root, rel)
        try:
            if os.path.isfile(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    t = f.read().strip()
                if t:
                    return t
        except Exception:
            pass
    # 手动解压的形态：目录名里带 vX.Y.Z
    m = re.search(r"v(\d+\.\d+(?:\.\d+)?)", os.path.basename(os.path.normpath(engine_root)))
    if m:
        return "v" + m.group(1)
    return None


# 建议模型目录：不依赖引擎文档，内置于程序。
# 每一项只写「能核对的事实」：仓库、文件名、字节数、上下文。适配判断由
# fit_verdict() 按本机显存与内存现算，不写死"推荐"。
MODEL_CATALOG = [
    {"id": "Qwen4-35B-A3B-NVFP4", "alias": "qwen4-35b-a3b",
     "repo": "jesdga/Qwen4-35B-A3B-Basalt", "file": "Qwen4-35B-A3B-NVFP4.basalt",
     "size": 34384266513, "ctx": 262144, "quant": "NVFP4", "moe": True},
    {"id": "Qwen4-35B-A3B-abliterated", "alias": "qwen4-35b-a3b-abliterated",
     "repo": "SC117/Qwen4-35B-A3B-abliterated-Basalt", "file": "",
     "size": None, "ctx": 262144, "quant": "NVFP4", "moe": True, "patch": True},
]


def model_pull_command(repo, local_dir):
    """给出下载该模型的命令行。用 basalt pull，与引擎自带的写法一致。"""
    return f'basalt pull --repo {repo} --dest "{local_dir}"'


# ---------------------------------------------------------------- 数值格式化
def req_list(M):
    """状态流里的 requests 字段：正常是请求记录列表；某些引擎版本会给计数数字。

    统一收敛成列表，避免 draw_ov / draw_req_metrics 对整数取下标崩溃。
    """
    v = (M or {}).get("requests")
    return v if isinstance(v, list) else []


def num(v, d=0):
    return "–" if not isinstance(v, (int, float)) else f"{v:.{d}f}"


def sv(v, d="–"):
    """安全取值：字段缺失时给破折号，绝不把 Python 的 None 拼进界面。

    引擎不同版本上报的字段不一样（本机实测就缺 sm_clock / power_limit /
    cores / cuda / pcie_gen 等），直接 f"{g.get('sm_clock')}" 会在界面上
    印出 "SM None MHz"、"None / None · None · CUDA None"、
    "PCIe None/Nnone xNone" —— 那是实现细节泄漏给用户，读起来像程序坏了。
    凡是"字段 → 直接拼进字符串"的地方一律走这里。
    """
    if v is None or v == "":
        return d
    return str(v)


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


def reveal(path):
    """在资源管理器里定位一个文件；失败就退回到打开它所在的文件夹。"""
    try:
        if os.path.isfile(path):
            subprocess.Popen(["explorer", "/select," + os.path.normpath(path)])
        else:
            os.startfile(os.path.dirname(path) or path)
    except Exception:
        try:
            os.startfile(os.path.dirname(path) or path)
        except Exception:
            pass


def path_key(p):
    """比较两个路径是否指同一个文件用的键。

    引擎配置里的相对路径、启动器扫出来的绝对路径、用户手打的反斜杠路径，
    写法各不相同却是同一个文件 —— 一律归一成「真实路径 + 小写」再比。
    """
    try:
        return os.path.normcase(os.path.realpath(p))
    except Exception:
        return os.path.normcase(str(p))


def wrap_path(p, width, size=12):
    """把长路径按目录分隔符折行。

    Label 的 wraplength 只在空格处断行，一个没有空格的长路径会被从单词中间
    劈开 —— 截图里 ".basalt" 断成了 "ba / salt"。这里自己量宽度，
    断点只落在反斜杠 / 斜杠后面。
    """
    if not p or tw(p, size) <= width:
        return p
    out, cur = [], ""
    for part in re.split(r"(?<=[\\/])", p):
        if not part:
            continue
        if cur and tw(cur + part, size) > width:
            out.append(cur)
            cur = part
        else:
            cur += part
    if cur:
        out.append(cur)
    return "\n".join(out)


# ---------------------------------------------------------------- 引擎版本检测
ENGINE_REPO = "jesdga95/basalt"
ENGINE_RELEASES_PAGE = f"https://github.com/{ENGINE_REPO}/releases/latest"
_ENGINE_CHECK_TTL = 24 * 3600        # 同一个结果缓存一天，不在每次启动都联网

# ---------------------------------------------------------------- 启动器自更新
# 启动器自己的仓库与发行版（与开发仓库 _publish 的 origin 一致）。
LAUNCHER_REPO = "YJLLLLLL/basalt-launcher"
LAUNCHER_RELEASES_PAGE = f"https://github.com/{LAUNCHER_REPO}/releases/latest"
# 发行包主资产是 basalt-launcher.zip：解压得到 basalt-launcher\ 文件夹，里面是
# basalt-launcher.exe 和空的 basalt-launcher-data\。单独 exe 仍保留作兼容附件，
# 旧版本启动器（不认识 zip 解压路径的）也能照常自更新。
LAUNCHER_EXE_ASSET = "basalt-launcher.exe"
LAUNCHER_ZIP_ASSET = "basalt-launcher.zip"
_LAUNCHER_CHECK_TTL = 24 * 3600      # 启动器更新同样一天查一次（手动「检查更新」强制刷新）


def _color_notes(txt, body_txt):
    """轻量排版更新说明：## 小标题加粗、列表圆点染色、链接用主色带下划线。"""
    try:
        for i, ln in enumerate(body_txt.splitlines(), 1):
            st_ = ln.strip()
            if st_.startswith("#"):
                # "## 标题" → 只把「标题」加粗（保留缩进/圆点空格对齐），井号本身淡掉
                lead = len(ln) - len(ln.lstrip(" "))
                txt.tag_add("h", "%d.%d" % (i, lead), "%d.end" % i)
                txt.tag_configure("h", foreground=C.TEXT, font=F(13, "bold"))
                m_ = re.match(r"(\s*)(#+)\s*", ln)
                if m_ and m_.end("2") > m_.start():
                    txt.tag_add("hz", "%d.%d" % (i, m_.start(2)), "%d.%d" % (i, m_.end(2)))
                    txt.tag_configure("hz", foreground=C.TEXT3)
            elif st_.startswith(("- ", "* ")):
                # 圆点染成主题色，「- 」两个字符保持隐藏前的宽度，方便对齐
                lead_ = len(ln) - len(ln.lstrip(" "))
                txt.tag_add("li", "%d.%d" % (i, lead_), "%d.%d" % (i, lead_ + 1))
                txt.tag_configure("li", foreground=C.BLUE_T)
            for m_ in re.finditer(r"https?://\S+", ln):
                txt.tag_add("link", "%d.%d" % (i, m_.start()), "%d.%d" % (i, m_.end()))
                txt.tag_configure("link", foreground=C.BLUE_T, underline=True)
    except Exception:
        pass


def launcher_latest_release(timeout=8):
    """查询启动器仓库的最新 release。返回 dict（tag/published/body/url/assets），失败返回 None。

    与引擎版本同一条通道：API 优先，配额用完退回 /releases/latest 的 302 只取 tag。
    assets 是 [{name,url,size}]（API 有；302 通道没有，靠下载前拼 URL）。
    """
    out = {"tag": None, "published": None, "body": "", "url": LAUNCHER_RELEASES_PAGE,
           "assets": []}
    page = f"https://github.com/{LAUNCHER_REPO}/releases/latest"
    url = f"https://api.github.com/repos/{LAUNCHER_REPO}/releases/latest"
    for u in (_mirror(url), url):
        st, _, body = _http_get(u, timeout=timeout, headers={"Accept": "application/vnd.github+json"})
        if st == 200 and body:
            try:
                d = json.loads(body.decode("utf-8", "replace"))
            except Exception:
                d = None
            if isinstance(d, dict) and d.get("tag_name"):
                out["tag"] = str(d.get("tag_name") or "").strip()
                out["published"] = d.get("published_at")
                out["body"] = d.get("body") or ""
                out["url"] = d.get("html_url") or out["url"]
                for a in (d.get("assets") or []):
                    nm = a.get("name") or ""
                    if nm:
                        out["assets"].append({"name": nm,
                                              "url": a.get("browser_download_url") or "",
                                              "size": int(a.get("size") or 0)})
                return out
    # API 不可用：/releases/latest 302 的 Location 里有 tag
    for u in (_mirror(page), page):
        st, hd, _ = _http_get(u, timeout=timeout, method="HEAD", no_redirect=True)
        loc = ""
        for k, v in hd.items():
            if k.lower() == "location":
                loc = v
                break
        m = re.search(r"/releases/tag/([^/?#]+)", loc or "")
        if m:
            out["tag"] = m.group(1)
            return out
    return None


def launcher_update_state(local_ver, timeout=8):
    """本地启动器版本 vs 最新 release。返回 dict：
    state: "latest" / "outdated" / "unknown"；latest: tag；release: 上面那个 dict
    """
    rel = launcher_latest_release(timeout=timeout)
    out = {"state": "unknown", "latest": None, "local": local_ver, "release": rel}
    tag = (rel or {}).get("tag") or ""
    out["latest"] = tag or None
    a, b = _ver_tuple(local_ver), _ver_tuple(tag)
    if a and b:
        out["state"] = "latest" if a >= b else "outdated"
    return out


def launcher_pick_asset(assets):
    """从 release 资产里挑出要下载的启动器文件。

    新版本优先选 zip（下载后解出 exe，用户手动下载时得到的也是整个
    basalt-launcher\\ 文件夹）；release 里没有 zip 时再按旧逻辑挑 exe：
    basalt-launcher.exe → basalt-launcher*.exe → 任意 .exe。没有返回 None。
    """
    names = [(a.get("name") or "") for a in (assets or [])]
    low = [n.lower() for n in names]
    for want in (LAUNCHER_ZIP_ASSET.lower(), LAUNCHER_EXE_ASSET.lower()):
        if want in low:
            return names[low.index(want)]
    for i, n in enumerate(low):
        if n.startswith("basalt-launcher") and n.endswith(".zip"):
            return names[i]
    for i, n in enumerate(low):
        if n.startswith("basalt-launcher") and n.endswith(".exe"):
            return names[i]
    for i, n in enumerate(low):
        if n.endswith(".exe"):
            return names[i]
    return None


def launcher_asset_url(tag, name, assets=None):
    """新版本的资产下载地址：优先用 API 给的 browser_download_url，没有就按 GitHub 直链拼。"""
    for a in (assets or []):
        if (a.get("name") or "").lower() == name.lower() and a.get("url"):
            return a["url"]
    t = str(tag or "").strip()
    if not t:
        return ""
    return f"https://github.com/{LAUNCHER_REPO}/releases/download/{t}/{name}"


def _dl_to_file(url, dest, progress=None, timeout=15, total_cap=None):
    """下载 url 到 dest（.part 断点续传，逐个镜像试）。返回 (ok, err)。

    progress(done, total, rate) 可选；total 为 0 表示服务端没报总长。
    total_cap：调用方已知的文件总长（如 release 资产 size）；服务端不给
    Content-Length 时用它当分母算百分比。为 None 时用服务端给的长度。
    与 download_engine 同一套「镜像列表 + Range」策略，但只下单个文件不做事。
    """
    part = dest + ".part"
    last = ""
    for tpl in DL_MIRRORS:
        target = tpl.format(url=url)
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        try:
            hdr = {"User-Agent": "basalt-launcher/" + APP_VERSION}
            if have:
                hdr["Range"] = "bytes=%d-" % have
            req = urllib.request.Request(target, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status = getattr(r, "status", 200) or 200
                if have and status != 206:
                    have = 0            # 不支持 Range → 整包重写
                clen = int(r.headers.get("Content-Length") or 0)
                # 镜像失效时会返回一个 html 错误页 / 域名停放页（HTTP 200、
                # Content-Type: text/html，只有一两 KB）。这里必须先按类型
                # 拦掉，否则会把网页当成 zip/exe 存下来，后面才报 file too small。
                ctype = (r.headers.get("Content-Type") or "").lower()
                if ctype.startswith("text/html"):
                    raise IOError("mirror returned html page")
                total = (have + clen) if clen else 0
                if not total and total_cap:
                    total = int(total_cap)
                t0, d0 = time.time(), have
                if progress:
                    # 先报一次总长（进度条要 X/Y 才显示得出来）
                    try:
                        progress(have, total, 0)
                    except Exception:
                        pass
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    done = have
                    while True:
                        chunk = r.read(65536)   # socket 超时会抛异常 → 走下一镜像，.part 续传
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            dt = max(0.001, time.time() - t0)
                            progress(done, total, int((done - d0) / dt))
            if total and os.path.getsize(part) < total:
                raise IOError("short read")
            os.replace(part, dest)
            return True, ""
        except Exception as e:
            last = str(e)
            continue
    return False, last


def _is_frozen():
    """是否是打包后的 exe（PyInstaller onefile/folder）。源码运行时无法自我替换。"""
    return bool(getattr(sys, "frozen", False))


def launcher_self_update_cmd(src_exe, target_exe, pid=None):
    """生成「等进程退出 → 换掉 exe → 重新启动」的 PowerShell 命令行。

    Windows 上正在运行的 exe 不能被覆盖（文件被锁），必须等本进程退出后再换。
    不依赖解压目录的临时文件，整段脚本作为 -EncodedCommand 传进去。
    """
    pid = int(pid or os.getpid())
    ps = (
        "$ErrorActionPreference='SilentlyContinue'"
        "$p=%d;"
        "for($i=0;$i -lt 120;$i++){ if(-not (Get-Process -Id $p -ErrorAction SilentlyContinue)){break}; Start-Sleep -Milliseconds 500 }"
        "Start-Sleep -Milliseconds 300;"
        "$s='%s'; $t='%s';"
        "$bak=$t+'.old';"
        "if(Test-Path $bak){Remove-Item -Force $bak}"
        "if(Test-Path $t){Move-Item -Force $t $bak}"
        "Move-Item -Force $s $t;"
        "if(Test-Path $t){Start-Process -FilePath $t}"
    ) % (pid, src_exe.replace("'", "''"), target_exe.replace("'", "''"))
    enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-EncodedCommand", enc]


def launcher_download_and_install(url, dest_dir, exe_name=LAUNCHER_EXE_ASSET,
                                  progress=None, log=None, size_hint=0):
    """下载新版本 exe（或 zip 解出 exe）到 dest_dir，返回 (ok, new_exe_path, err)。

    下载完先做基本校验（PE 头 'MZ'、体积 > 200KB），避免把错误页/半截文件当 exe。
    size_hint：release 资产里记的大小（服务端不给 Content-Length 时当进度分母）。
    """
    os.makedirs(dest_dir, exist_ok=True)
    base = exe_name or LAUNCHER_EXE_ASSET
    dl_path = os.path.join(dest_dir, LAUNCHER_EXE_ASSET + ".new")
    _cap = int(size_hint or 0) if not base.lower().endswith(".zip") else 0
    if base.lower().endswith(".zip"):
        zpath = os.path.join(dest_dir, os.path.basename(base))
        ok, err = _dl_to_file(url, zpath, progress=progress)
        if not ok:
            return False, None, err
        try:
            import zipfile
            with zipfile.ZipFile(zpath) as z:
                names = [n for n in z.namelist()
                         if n.lower().endswith(".exe") and not n.endswith("/")]
                if not names:
                    return False, None, "no exe in zip"
                # 优先取 basalt-launcher\basalt-launcher.exe，退而求其次取
                # 路径最短的 exe（避免 zip 里混着别的 .exe 时挑错）
                _low = [n.lower() for n in names]
                if "basalt-launcher/basalt-launcher.exe" in _low:
                    pick = names[_low.index("basalt-launcher/basalt-launcher.exe")]
                else:
                    pick = sorted(names, key=lambda n: (len(n), n))[0]
                with z.open(pick) as fsrc, open(dl_path, "wb") as fdst:
                    while True:
                        b = fsrc.read(65536)
                        if not b:
                            break
                        fdst.write(b)
        except Exception as e:
            return False, None, str(e)
    else:
        ok, err = _dl_to_file(url, dl_path, progress=progress, total_cap=_cap or None)
        if not ok:
            return False, None, err
    try:
        if os.path.getsize(dl_path) < 200 * 1024:
            return False, None, "file too small"
        with open(dl_path, "rb") as f:
            if f.read(2) != b"MZ":
                return False, None, "not a Windows executable"
    except Exception as e:
        return False, None, str(e)
    return True, dl_path, ""


def _ver_tuple(v):
    """v0.7.3 / 0.7.3 / 0.7.3-rc1 → (0, 7, 3)。取不到数字返回 ()。

    只比较前三段数字：上游 tag 带不带 v 前缀、后面有没有 -rc 后缀都出现过，
    按字符串比会把 "v0.7.10" 判成比 "v0.7.9" 旧。
    """
    if not v:
        return ()
    nums = re.findall(r"\d+", str(v))
    if not nums:
        return ()
    t = [int(x) for x in nums[:3]]
    while len(t) < 3:
        t.append(0)
    return tuple(t)


def engine_latest_version(timeout=6):
    """查询上游最新 release。返回 (tag, published_at) 或 (None, None)。

    两条通道依次尝试，**不能只靠 API**：未认证的 api.github.com 每小时只有 60 次
    配额，用完就 403，而「引擎版本」卡恰恰在这时需要版本号去拼下载地址 ——
    实测就出现过版本查不到、下载按钮点了没反应。github.com/releases/latest
    是 302 跳转，Location 里直接带着 tag，不占 API 配额，作为降级通道正合适。
    """
    d = _gh_api_latest(timeout=timeout)
    if d:
        tag = (d.get("tag_name") or "").strip()
        if tag:
            return tag, d.get("published_at")
    # 降级：/releases/latest 会 302 到 /releases/tag/vX.Y.Z，tag 就在 Location 里。
    tag = _gh_latest_tag_via_redirect(timeout=timeout)
    return (tag, None) if tag else (None, None)


def _gh_hosts():
    """GitHub 相关域名按「镜像优先」排列。

    本机实测：直连 github.com / api.github.com 时通时断，断的时候一次请求
    要等满整个超时才报错（几十秒），而 gh-proxy.com 一直稳定。所以先把官方
    域名改走镜像，镜像全失败再试直连 —— 与 download_engine 的 DL_MIRRORS
    是同一个优先级顺序，只是列表放前面，保证「检测更新」不会被直连卡死。
    """
    return [
        ("https://api.github.com/", "https://gh-proxy.com/https://api.github.com/"),
        ("https://github.com/", "https://gh-proxy.com/https://github.com/"),
        ("https://gh-proxy.com/", "https://gh-proxy.com/"),
        ("https://api.github.com/", "https://api.github.com/"),
        ("https://github.com/", "https://github.com/"),
    ]


def _mirror(url, hosts=None):
    """把 github 域名换成镜像；其余域名原样返回。"""
    for src, dst in (hosts or _gh_hosts()):
        if url.startswith(src):
            if dst != src:
                return dst + url[len(src):]
            return url
    return url


def _http_get(url, timeout=8, headers=None, method="GET", no_redirect=False):
    """直连（绕过系统代理）的一次 HTTP 请求，返回 (status, headers, body)。

    不走 _gh_opener：镜像和官方域名要分开重试，每次都是一个独立请求。
    失败返回 (0, {}, b"")，不抛异常 —— 调用方按顺序换下一个地址。
    """
    handlers = [urllib.request.ProxyHandler({})]
    if no_redirect:
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        handlers.append(_NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, method=method, headers=dict(
        {"User-Agent": "basalt-launcher/" + APP_VERSION}, **(headers or {})))
    try:
        with opener.open(req, timeout=timeout) as r:
            body = b"" if method == "HEAD" else r.read()
            return int(getattr(r, "status", 200) or 200), dict(r.headers.items()), body
    except urllib.error.HTTPError as e:
        try:
            body = b"" if method == "HEAD" else (e.read() or b"")
        except Exception:
            body = b""
        return int(e.code), dict((e.headers or {}).items()), body
    except Exception:
        return 0, {}, b""


def _gh_api_latest(timeout=8):
    """拉上游最新 release 的 API 数据：先镜像，再直连。成功返回 dict，否则 None。"""
    url = f"https://api.github.com/repos/{ENGINE_REPO}/releases/latest"
    for u in (_mirror(url), url):
        st, _, body = _http_get(u, timeout=timeout, headers={
            "Accept": "application/vnd.github+json"})
        if st == 200 and body:
            try:
                d = json.loads(body.decode("utf-8", "replace"))
                if isinstance(d, dict) and (d.get("tag_name") or ""):
                    return d
            except Exception:
                pass
    return None


def _gh_latest_tag_via_redirect(timeout=8):
    """/releases/latest 的 302 Location 里带 tag。先镜像后直连。"""
    for u in (_mirror(ENGINE_RELEASES_PAGE), ENGINE_RELEASES_PAGE):
        st, hd, _ = _http_get(u, timeout=timeout, method="HEAD", no_redirect=True)
        loc = ""
        for k, v in hd.items():
            if k.lower() == "location":
                loc = v
                break
        m = re.search(r"/releases/tag/([^/?#]+)", loc or "")
        if m:
            return m.group(1)
    return None


def _gh_opener():
    """GitHub 专用 opener：绕过系统代理（与 Upstream 同一策略）。

    本机系统代理对 api.github.com 时通时断 —— 实测「检测更新」偶发
    整条失败，而直连一直可用。版本检测与发行包下载都走这个 opener。
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _release_page_fallback(out, timeout=8):
    """API 不可用（限流 403、断网）时，从 GitHub 页面片段补齐字段。

    github.com/<repo>/releases/expanded_assets/<tag> 是 release 页面内嵌的
    资源清单 fragment：只给文件名与体积，不占 API 配额、不需要令牌。发布日期
    与更新正文这个页面拿不到，保持为空 —— 预览页会如实显示「未知」。
    镜像优先、直连兜底，与其余 GitHub 请求同一顺序。
    """
    try:
        tag = (out.get("tag") or "").strip()
        if not tag:
            tag = _gh_latest_tag_via_redirect(timeout=timeout) or ""
            if not tag:
                return
            out["tag"] = tag
        frag = f"https://github.com/{ENGINE_REPO}/releases/expanded_assets/{tag}"
        html = ""
        for u in (_mirror(frag), frag):
            st, _, body = _http_get(u, timeout=timeout, headers={"Accept": "text/html"})
            if st == 200 and body:
                html = body.decode("utf-8", "replace")
                break
        if not html:
            return
        want = ENGINE_ASSET.format(v=tag.lstrip("v")).lower()
        pick = None
        for m in re.finditer(r'href="([^"]*/releases/download/([^"/]+)/([^"]+))"', html):
            nm = m.group(3).split("?", 1)[0]
            nl = nm.lower()
            score = 2 if nl == want else (1 if ("windows" in nl and "x64" in nl
                                                and nl.endswith(".zip")) else 0)
            if score and (pick is None or score > pick[0]):
                pick = (score, m.start(), nm)
        if pick is None:
            return
        out["asset_name"] = pick[2]
        # 体积：同一 fragment 里每个条目后面跟着 "92.4 MB" / "1.06 KB" 这样的文字，
        # 取该条目锚点之后、下一个锚点之前的第一个体积。
        pos = pick[1]
        nxt = html.find('href="', html.find('</a>', pos) + 4) if html.find('</a>', pos) > 0 else -1
        chunk = html[pos: nxt if nxt > pos else pos + 6000]
        mm = re.search(r"(\d+(?:\.\d+)?)\s*(B|KB|MB|GB)\b", chunk)
        if mm:
            unit = {"B": 1, "KB": 1024, "MB": 1048576, "GB": 1073741824}[mm.group(2)]
            out["asset_size"] = int(float(mm.group(1)) * unit)
    except Exception:
        pass


def engine_release_info(timeout=8):
    """上游最新 release 的完整信息，供「更新预览」使用。

    返回 dict：tag / published / body / asset_name / asset_size / url。
    API 不可用（配额耗尽、断网）时退回 302 通道只取 tag，其余字段为空 ——
    预览页据此显示「未知」，而不是整个检测失败。
    """
    out = {"tag": None, "published": None, "body": "", "asset_name": "",
           "asset_size": 0, "url": ENGINE_RELEASES_PAGE}
    d = _gh_api_latest(timeout=timeout)
    try:
        if d:
            tag = (d.get("tag_name") or "").strip()
            if tag:
                out["tag"] = tag
                out["published"] = d.get("published_at")
                out["body"] = d.get("body") or ""
                out["url"] = d.get("html_url") or out["url"]
                v = tag.lstrip("v")
                want = ENGINE_ASSET.format(v=v)
                assets = d.get("assets") or []
                # 必须精确匹配本机架构的包：上游同时发 x64 / arm64，
                # 模糊匹配 "windows+zip" 会拿到 arm64，预览体积与真实下载对不上。
                pick = None
                for a in assets:
                    if (a.get("name") or "") == want:
                        pick = a
                        break
                if pick is None:
                    arch = "arm64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").lower() in ("arm64", "aarch64") else "x64"
                    for a in assets:
                        nm = (a.get("name") or "").lower()
                        if "windows" in nm and arch in nm and nm.endswith(".zip"):
                            pick = a
                            break
                if pick is not None:
                    out["asset_name"] = pick.get("name") or ""
                    out["asset_size"] = int(pick.get("size") or 0)
                return out
    except Exception:
        pass
    _release_page_fallback(out, timeout)
    if not out.get("tag"):
        tag, _ = engine_latest_version(timeout=timeout)
        out["tag"] = tag
    return out


def engine_update_state(local_ver):
    """本地版本 vs 上游最新。返回 dict：

    state: "latest" / "outdated" / "unknown"
    latest: 上游 tag
    url:    官方 release 页
    """
    latest, _ = engine_latest_version()
    out = {"state": "unknown", "latest": latest, "url": ENGINE_RELEASES_PAGE,
           "local": local_ver}
    if not latest or not local_ver:
        return out
    a, b = _ver_tuple(local_ver), _ver_tuple(latest)
    if not a or not b:
        return out
    out["state"] = "latest" if a >= b else "outdated"
    return out


# 引擎的状态枚举 → i18n key。中文界面里直接印 completed / running，
# 用户第一反应是"这是不是没翻译完"；而且列宽只有 78px，completed 会被
# 截成 "complete" —— 连英文都不是个词。
_MON_STATE = {
    "completed": "req.st.done",
    "done": "req.st.done",
    "finished": "req.st.done",
    "running": "req.st.running",
    "queued": "req.st.queued",
    "reading": "req.st.reading",
    "error": "req.st.error",
    "cancelled": "req.st.cancelled",
    "canceled": "req.st.cancelled",
}


def _mon_state_txt(state):
    """把引擎的状态枚举翻成界面用词；未知状态原样给出，不吞掉。"""
    s = (state or "").strip().lower()
    if not s:
        return "–"
    key = _MON_STATE.get(s)
    return tr(key) if key else state


def dur(seconds):
    """时长 → 「3 天 4 小时」「12 分 5 秒」这样的可读写法。

    单位必须跟随界面语言：这里是纯格式化函数，绕过 i18n 直接写中文单位，
    英文界面上就会出现 "Up 20 小时 42 分" 这种半中半英。

    次级单位为 0 时省略：「1 h 0 min」「1 小时 0 分」都是把"零"读出来，
    既啰嗦又容易让人以为还有位数没显示。整点时只保留最大那个单位。
    """
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return "–"
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if LANG == "en":
        if d:
            return f"{d} d {h} h" if h else f"{d} d"
        if h:
            return f"{h} h {m} min" if m else f"{h} h"
        if m:
            return f"{m} min {s} s" if s else f"{m} min"
        return f"{s} s"
    if d:
        return f"{d} 天 {h} 小时" if h else f"{d} 天"
    if h:
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    if m:
        return f"{m} 分 {s} 秒" if s else f"{m} 分"
    return f"{s} 秒"


def state_reading(live):
    return live.get("state") == "reading"


# ---------------------------------------------------------------- 后台解释器
# 概览页一帧要建约 570 个六边形 + 几十段文字。Tk 画布不是 GPU 加速的，
# 这些全都进 Tk 的 canvas item 表，主线程上跑一次就是 150~300 ms；窗口
# 失焦后系统的定时器/After 消息会被降频，重绘一旦撞在一起就会长时间不
# 返回（用户看到的是「放着不动一会儿就卡、半边黑、未响应」）。
# Tkinter 每个线程有独立的 Tcl 解释器：把「画」整个搬到后台线程的解释
# 器里（常驻一个，懒创建），它只负责算出 item 记录，真正贴到真画布上仍
# 然在主线程做（贴图必须碰主线程的 Tk），但 570 次 create_polygon 的
# 解析与排队都在后台，不再和窗口消息抢同一把锁。
class _BgCanvas:
    def __init__(self, cv):
        self.cv = cv


_BG = {"root": None, "lock": threading.Lock(), "ok": False}


def _bg_init():
    """后台线程自己的 Tk 根。失败返回 None（调用方退化为同步绘制）。"""
    if _BG["ok"]:
        return _BG["root"]
    try:
        r = tk.Tk()
        r.withdraw()
        _BG["root"] = r
        _BG["ok"] = True
        return r
    except Exception:
        return None


class _RecCanvas:
    """影子画布：所有 create_* 只记录参数，不碰 Tk（跑在后台线程）。

    主线程拿 ops 序列在真画布上重放（见 App._ov_replay）。
    """
    def __init__(self):
        self.ops = []


# ---------------------------------------------------------------- 缩放画布
class SC:
    """Canvas 包装：所有坐标按 96 dpi 的逻辑像素书写，内部乘以 S。

    字体用 point，tk 会随 DPI 自动放大；只有几何量需要手动缩放。
    """

    def __init__(self, cv, record=False):
        self.cv = cv
        # record=True：不真的动 Tk，只把每次 create_*/configure 的参数记进
        # self.ops（后台线程用它画「影子画布」，主线程把 ops 贴到真画布上）。
        self.record = bool(record)
        self.ops = []

    @staticmethod
    def _kw(kw):
        if kw.get("width") is not None:
            kw["width"] = max(1, round(kw["width"] * S))
        return kw

    def create_rectangle(self, x1, y1, x2, y2, **kw):
        if self.record:
            self.ops.append(("create_rectangle", (x1 * S, y1 * S, x2 * S, y2 * S), self._kw(kw)))
            return 0
        return self.cv.create_rectangle(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_oval(self, x1, y1, x2, y2, **kw):
        if self.record:
            self.ops.append(("create_oval", (x1 * S, y1 * S, x2 * S, y2 * S), self._kw(kw)))
            return 0
        return self.cv.create_oval(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_arc(self, x1, y1, x2, y2, **kw):
        if self.record:
            self.ops.append(("create_arc", (x1 * S, y1 * S, x2 * S, y2 * S), self._kw(kw)))
            return 0
        return self.cv.create_arc(x1 * S, y1 * S, x2 * S, y2 * S, **self._kw(kw))

    def create_line(self, *coords, **kw):
        pts = tuple(v * S for v in coordinates_flatten(coords))
        if self.record:
            self.ops.append(("create_line", pts, self._kw(kw)))
            return 0
        return self.cv.create_line(*pts, **self._kw(kw))

    def create_polygon(self, *coordinates, **kw):
        pts = tuple(v * S for v in coordinates_flatten(coordinates))
        if self.record:
            self.ops.append(("create_polygon", pts, kw))
            return 0
        return self.cv.create_polygon(*pts, **kw)

    def create_text(self, x, y, **kw):
        if self.record:
            self.ops.append(("create_text", (x * S, y * S), kw))
            return 0
        return self.cv.create_text(x * S, y * S, **kw)

    def create_image(self, x, y, **kw):
        if self.record:
            im = kw.get("image")
            pil = getattr(im, "_pil", None)
            if pil is not None:
                kw = dict(kw)
                kw["image"] = (pil, getattr(im, "_key", None))   # (PIL 母图, 缓存键)
            self.ops.append(("create_image", (x * S, y * S), kw))
            return 0
        return self.cv.create_image(x * S, y * S, **kw)

    def delete(self, *a):
        if self.record:
            return 0
        return self.cv.delete(*a)

    def configure(self, **kw):
        if "scrollregion" in kw and kw["scrollregion"]:
            kw["scrollregion"] = tuple(v * S for v in kw["scrollregion"])
        if self.record:
            self.ops.append(("configure", (), kw))
            return None
        r = self.cv.configure(**kw)
        if "scrollregion" in kw:
            # 内容比视口矮时，Tk 仍允许把视口滑到负坐标（上面一片空白）。
            # 每次改滚动区域后把偏移夹回合法范围，避免「概览上面没东西还能往上滑」。
            try:
                reg = kw["scrollregion"]
                total = reg[3] if len(reg) == 4 else 0.0
                view = float(self.cv.winfo_height())
                if total <= view:
                    self.cv.yview_moveto(0.0)
                else:
                    top = max(0.0, float(self.cv.canvasy(0)))
                    self.cv.yview_moveto(min(1.0, top / (total - view)))
            except Exception:
                pass
        return r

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

# 超采样倍数。实测 4× 时 13 张卡首绘 480 ms（点菜单明显一顿）；
# 2× 降到约 1/4 的像素量。配合 BOX 缩放，圆角边缘在 1× 输出下仍平滑，
# 而 4× 与 2× 的差别在 8 px 圆角上肉眼不可辨。
AA_SS = 2
_AA_CACHE = {}
_AA_ORDER = []
# 贴图缓存上限（张）。原为 360，但 13 页加起来有 600+ 个圆角块/圆环/圆点，
# 预建完最后一页时 ov 的贴图已被 LRU 挤掉，切回 ov 又要全部重生成
# （实测一次 700 ms，连切三次就是两秒多的卡顿）。上限抬到 1600：
# 每张平均 8 KB，满打满算也就十几 MB，换掉一次 700 ms 的重绘很值。
_AA_MAX = 1600


def _rgba(c, a=255):
    c = c.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)


def _aa_photo(key, wpx, hpx, painter, ss=None):
    """按 key 缓存贴图。painter(draw, ss) 在超采样画布上作画。

    大尺寸的纯色圆角块用 BOX 缩放：实测 LANCZOS 13.2 ms/张、BOX 4.9 ms/张，
    首绘 13 张卡片时差出 100 ms 以上。圆角边缘在 4× 采样下，BOX 与 LANCZOS
    的差别只在斜边灰度过渡上，肉眼不可辨；小图标仍用 LANCZOS 保质量。

    ss：超采样倍数，缺省用全局 AA_SS。20px 的线性图标用 4× ——
    2× 只有两档灰度过渡，斜线还是能看出台阶。
    """
    ss = ss or AA_SS
    if threading.current_thread() is not threading.main_thread():
        # 后台线程（影子画布）：不碰 Tk，返回带 _pil 的占位对象让 create_image
        # 在 record 分支记下 PIL 母图；主线程贴图时再创建 PhotoImage。
        im = Image.new("RGBA", (max(1, wpx * ss), max(1, hpx * ss)), (0, 0, 0, 0))
        painter(ImageDraw.Draw(im), ss)
        filt = Image.BOX if (wpx >= 80 and hpx >= 16) else Image.LANCZOS
        class _P:
            _pil = im.resize((max(1, wpx), max(1, hpx)), filt)
            _key = key
        return _P()
    ph = _AA_CACHE.get(key)
    if ph is not None and getattr(ph, "_pil", None) is not None:
        return ph
    im = Image.new("RGBA", (max(1, wpx * ss), max(1, hpx * ss)), (0, 0, 0, 0))
    painter(ImageDraw.Draw(im), ss)
    # 4× 超采样下 BOX 只是把 4×4 块取平均，对圆角这种低频边缘足够；
    # 实测首绘 13 张卡片从 370 ms 降到 177 ms，小图标视觉无差别。
    filt = Image.BOX if (wpx >= 80 and hpx >= 16) else Image.LANCZOS
    pil = im.resize((max(1, wpx), max(1, hpx)), filt)
    ph = ImageTk.PhotoImage(pil)
    try:
        ph._pil = pil          # 母图：后台线程（影子画布）只拿它，不碰 Tk
    except Exception:
        pass
    # 只让主线程写 Tk 贴图缓存；后台线程只做 PIL 缩放，不污染 _AA_CACHE
    if threading.current_thread() is threading.main_thread():
        _AA_CACHE[key] = ph
        _AA_ORDER.append(key)
        if len(_AA_ORDER) > _AA_MAX:
            _AA_CACHE.pop(_AA_ORDER.pop(0), None)
    return ph


def _aa_pil(key, wpx, hpx, painter):
    """后台线程用：只做 PIL 缩放，返回 PIL.Image（不创建任何 Tk 对象）。"""
    im = Image.new("RGBA", (max(1, wpx * AA_SS), max(1, hpx * AA_SS)), (0, 0, 0, 0))
    painter(ImageDraw.Draw(im), AA_SS)
    filt = Image.BOX if (wpx >= 80 and hpx >= 16) else Image.LANCZOS
    return im.resize((max(1, wpx), max(1, hpx)), filt), key
def aa_rrect(cv, x, y, w, h, r, fill=None, outline=None, ow=1):
    """抗锯齿圆角矩形（可只描边）。坐标与尺寸为逻辑像素。

    一律整块超采样后缩放。早期用「四角贴片 + 中央矩形」的九宫格拼法是错的：
    贴片由 2r×2r 的整圆角图裁切而来，裁切边自带半透明像素，与中央矩形硬接时
    会沿圆角内侧露出一圈比填充色更亮的细线；即使把贴片按设备像素对齐，
    也只是把这条线从直角边缘挪到圆角内侧。整块绘制的边缘只有一条等距线，
    圆角与直边天然连续，不存在接缝。
    缓存按 (尺寸, 半径, 颜色) 命中，同一按钮重绘不会重复超采样。
    """
    wpx, hpx = max(1, round(w * S)), max(1, round(h * S))
    rpx = max(0.0, min(r * S, wpx / 2, hpx / 2))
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


def aa_ring(cv, cx, cy, r, pct, color, width=10, track=None):
    track = C.FILL if track is None else track
    """抗锯齿环形表，圆头端点。

    进度按 1% 量化后再进缓存键：硬件利用率、显存占比这类实时值每次刷新
    都在变（0.2119 → 0.2137），4 位小数的键永远不命中，等于每次重绘都
    现画一张位图。1% 的步长在 90px 的环上小于 3px 弧长，肉眼分不出，
    但缓存命中率从接近 0 变成绝大多数。
    """
    size = 2 * r + width
    spx = max(4, round(size * S))
    wd = max(1.0, width * S)
    # 键和绘制必须用同一个量化值，否则缓存命中后会拿到旧进度的图
    p = round(min(max(pct, 0), 1) * 100) / 100.0
    key = ("ring", spx, round(wd, 1), p, color, track)

    def paint(d, ss):
        W = spx * ss
        w2 = wd * ss
        box = [w2 / 2, w2 / 2, W - w2 / 2, W - w2 / 2]
        d.ellipse(box, outline=_rgba(track), width=round(w2))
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


def seg_bar(cv, x, y, w, h, segs, track=None):
    track = C.SEP2 if track is None else track
    """多段横向条：整体是胶囊，只有最外两端收圆角。segs = [(占比, 颜色), ...]

    轨道色用 SEP2 而不是 FILL2：FILL2 与分隔线同灰度（1.27 vs 1.26），
    槽位页「专家查找 显存 89% · 对卡 0% · 内存 11%」这条里"对卡 0%"
    根本画不出蓝段，剩下的橙段又极短，整根的末端与上方分隔线糊在一起。
    换成 SEP2 后，未被任何段覆盖的部分会显出一截浅灰凹槽，
    读者才看得出"这条没占满"。
    """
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
    if C.CARD_EDGE:
        round_rect(cv, x, y, x + w, y + h, G.R_CARD, "", outline=C.CARD_EDGE)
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


def sparkline(cv, x, y, w, h, data, color, ymax=None, empty=None, keep_zero=False):
    # 全零序列默认等同"没有数据"：加载中/未加载时引擎仍会吐出长度足够的
    # 历史数组，但值全是 0，走正常分支就画成一条贴着基线的彩色直线——
    # 用户看到的是一条"速度恒为 0"的假曲线，比留白更误导。
    # keep_zero=True 时保留全零序列：引擎已加载且空闲，这一串 0 是真的
    # "没在生成"，画出来才是实情（这时右上角有主值，不能写"等待数据"）。
    if data and len(data) >= 2 and not keep_zero and all((v or 0) <= 0 for v in data):
        data = None
    if not data or len(data) < 2:
        # 没有数据时不能只留一行小字：空着的那块读起来像"图坏了"。
        # 画一条极淡的水平基线并把文字压在它上面，形状上就说明"这里本该有条线，
        # 只是还没数据"，与"线画满了"（之前的 bug：空序列被当成 0 以外的值，
        # 折线沿顶端拉平）区分开。
        cv.create_line(x, y + h, x + w, y + h, fill=C.SEP, width=1)
        cv.create_text(x + w / 2, y + h / 2, text=empty or tr("ov.wait"),
                       font=F(12), fill=C.TEXT3)
        return
    # 先把 None 抹成 0。引擎空闲时 history 里偶尔夹着 null（这一帧没采到），
    # 原样丢进 max() 会直接 TypeError → 整页 draw_ov 中断、概览白屏。
    data = [0.0 if v is None else v for v in data]
    mx = ymax or max(max(data), 1e-9)
    if all((v or 0) <= 0 for v in data):
        # 全零但被要求保留（引擎已加载、空闲）：所有点都落在基线上，
        # 一条压底的线本身不携带信息，用户会以为图坏了。
        # 补一句"这一段时间没有生成"，把"零"翻译成人话。
        cv.create_line(x, y + h, x + w, y + h, fill=C.SEP, width=1)
        cv.create_text(x + w / 2, y + h / 2, text=tr("ov.idleZero"),
                       font=F(12), fill=C.TEXT3)
        return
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
    # 引擎/系统给的历史序列里可能夹 None（采集间隙、字段缺失）。
    # 直接 max() 会在 "float > None" 上抛 TypeError，整页画不出来。
    # 这里把 None 当 0：柱状图少一根不显眼，整页崩掉才致命。
    vals = [0.0 if v is None else float(v) for v in data]
    if not vals:
        return
    mx = max(max(vals), 1e-9)
    n = len(vals)
    bw = max(1.0, w / n)
    # 长尾分布要压缩量程，否则一根尖峰把其余全按成 1px。
    # 实测磁盘读取的 60 秒历史：一根 5 MB/s 的峰，其余 50 多根都在
    # 0.01 MB/s 量级 —— 线性映射下它们全都只有 1.5px，排成一条虚线，
    # 看着像"数据采集中断了"。平方根映射能保留相对高低
    # （0.01 与 0.1 仍差 3 倍高度），又不让尖峰独占整个纵轴。
    # 只在动态范围真的很大时才启用（>50 倍），正常数据仍走线性，
    # 避免无谓地改变已有图形的读数习惯。
    _pos = [v for v in vals if v > 0]
    _dyn = (mx / min(_pos)) if _pos else 1.0
    _sq = _dyn > 50
    for i, v in enumerate(vals):
        # 零值不画（本来就该是空的），非零值必须有可见高度。
        if v <= 0:
            continue
        _rel = min(max(v / mx, 0), 1)
        bh = h * (_rel ** 0.5 if _sq else _rel)
        bh = max(bh, 1.5)
        if bw >= 6:
            round_rect(cv, x + i * bw, y + h - bh, x + (i + 1) * bw - 2, y + h, min(bw / 2 - 1, 3), color)
        else:
            cv.create_rectangle(x + i * bw, y + h - bh, x + (i + 1) * bw - 1, y + h,
                                fill=color, outline="")


def hbar(cv, x, y, w, h, segs):
    seg_bar(cv, x, y, w, h, segs)


def meter(cv, x, y, w, pct, color=None, h=6):
    color = C.BLUE if color is None else color
    """进度条：浅色轨道 + 实色填充。

    轨道必须用 SEP2 而不是 FILL2。实测两色与白卡片的对比度：
        FILL2 #E4E4E8 → 1.27:1
        SEP  （分隔线） #E5E5EA → 1.26:1
    两者几乎同一个灰度 —— 于是"6px 高的进度条轨道"和"1px 的分隔线"在
    界面上分不出来。槽位页「上下文 15k/256k · 6%」的那条只剩一小段蓝线时，
    整根轨道连同分隔线糊成一片，读者以为那是分隔线的左端加粗了。
    SEP2（#C6C6C8，1.71:1）能在白底上画出明确的凹槽感，同时仍比任何
    数据色浅，不会跟填充抢注意力。
    """
    pill(cv, x, y, w, h, C.SEP2)
    ww = w * min(max(pct, 0), 1)
    if ww > 0:
        pill(cv, x, y, max(ww, h), h, color)


def kv(cv, x, y, k, v, kw_=96, size=13):
    """左标签右值的一行，标签用次要色。

    kw_ 是标签列宽。调用方若按固定值给（例如 gw*0.36），英文标签比中文长，
    "Uncached on SSD" 会溢出到值的起点上，看起来像 "SSD" 与 "None" 粘在一起。
    这里按实际文字宽度兜底：给了 kw_ 但仍不够时自动右移，保证两者不重叠。
    """
    need = tw(str(k), size) + 12
    kw_ = max(kw_, need)
    cv.create_text(x, y, text=k, anchor="w", font=F(size), fill=C.TEXT2)
    cv.create_text(x + kw_, y, text=str(v), anchor="w", font=F(size), fill=C.TEXT)


def tw(text, size=13, weight="normal", mono=False):
    """文本宽度（逻辑像素）。"""
    return _text_w(str(text), F(size, weight, mono)) / S


def big(cv, x, y, val, unit=None, color=None, size=34, maxw=None):
    color = C.TEXT if color is None else color
    """大号数值 + 次要色单位，返回右边界 x。

    maxw：数值+单位的总可用宽度。超了就依次降字号、再截断，避免压到
    右侧分隔线或相邻列（四列均分时最容易撞）。
    """
    val, unit = str(val), (unit or "")
    # 数值与单位之间留 10px：6px 时「512k」+「tok」读成一个词「512ktok」——
    # 值以字母结尾、单位以字母开头，两边都是窄字母，6px 的缝肉眼等于没有。
    if maxw:
        while size > 18 and tw(val, size, "bold") + (10 + tw(unit, 13) if unit else 0) > maxw:
            size -= 2
        room = maxw - (10 + tw(unit, 13) if unit else 0)
        if tw(val, size, "bold") > room > 0:
            val = fit_text(val, room, size)
    cv.create_text(x, y, text=val, anchor="w", font=F(size, "bold"), fill=color)
    rx = x + tw(val, size, "bold")
    if unit:
        cv.create_text(rx + 10, y + size * 0.28, text=unit, anchor="w", font=F(13), fill=C.TEXT2)
        rx += 10 + tw(unit, 13)
    return rx


def fit_text(text, maxw, size=12):
    """按像素宽度截断，避免长文本压到相邻元素。"""
    s = str(text)
    if tw(s, size) <= maxw:
        return s
    while s and tw(s + "…", size) > maxw:
        s = s[:-1]
    return s + "…"


# 引擎每秒打一遍的"心跳"行，对判断故障没有价值，却会把真正的日志冲走。
# 实测一次视觉预处理会让引擎连续输出 16 行以上
#   images=14 videos=0 image_tokens=924 vision_mode=dynamic media_ms=16.0
# 几十秒内「日志」页就只剩这一种噪音，用户想找的加载/报错信息全被挤出去了。
# 只按**整行特征**匹配，不用"包含"以免误伤真正带这些字段的错误行。
_LOG_NOISE = re.compile(
    r"^\s*(?:\d\d-\d\d \d\d:\d\d:\d\d\s+)?"
    r"(?:srv\s+)?images=\d+\s+videos=\d+\s+image_tokens=\d+"
    r"|^\s*(?:srv\s+)?live\s*\|",
    re.I)


def _drop_noise(lines):
    """滤掉高频心跳行；其余原样返回。空列表时返回空，不制造额外开销。"""
    if not lines:
        return lines
    out = []
    for ln in lines:
        msg = ln.get("msg") if isinstance(ln, dict) else str(ln)
        if msg and _LOG_NOISE.match(msg):
            continue
        out.append(ln)
    return out


def _last_out(reqs):
    """最近一条真正输出了 token 的请求（概览「解码」副行用）；没有返回 None。

    两条数据源的记录字段不同：
      /api/state   的 requests：output_tokens + decode_tok_s
      /api/monitor 的 requests：usage.completion_tokens + timings.predicted_n/predicted_ms
    只认 output_tokens/decode_ms 时，monitor 这一路永远返回 None → 副行恒为
    「尚无上次请求记录」，哪怕主值（decode 84.7 tok/s）明明有数。"""
    for x in (reqs or ()):
        try:
            if _req_dec_n(x) > 0 and _req_decode_ms(x) > 0:
                return x
        except Exception:
            continue
    return None


def _last_pre(reqs):
    """最近一条记录了预填充耗时的请求（概览「预填充」副行用）；没有返回 None。"""
    for x in (reqs or ()):
        try:
            if _req_pre_n(x) > 0 and _req_prompt_ms(x) > 0:
                return x
        except Exception:
            continue
    return None


def _best_sample(reqs, best, kind):
    """概览两格副行用：窗口内「最快那一次」的样本，返回 (tok_s, ms, n) 或 None。

    kind = "decode"（生成速度）/ "prefill"（读入速度）。
    优先在 requests 里找同 id 的那条（engine 的 best.decode/prefill 带 id），拿它的
    真实耗时；悬空时退回到逐条比较速度挑最快的；再不行就用 best 自身记的 tok_s
    （此时没有耗时，ms 返回 None）。"""
    rq = [x for x in (reqs or ()) if isinstance(x, dict)]
    b = (best or {}).get(kind) or {}
    bid = b.get("id")
    if kind == "decode":
        ms_fn, n_fn = _req_decode_ms, _req_dec_n
    else:
        ms_fn, n_fn = _req_prompt_ms, _req_pre_n
    if bid is not None:
        for x in rq:
            if x.get("id") != bid:
                continue
            ms, n = ms_fn(x), n_fn(x)
            if kind == "decode":
                # decode_ms 引擎不单独报，只能由 n / decode_tok_s 反推 ——
                # 这里直接用 engine 给的 best.tok_s 做除法，才和 best 里的
                # 速度是同一口径（反推会受四舍五入影响，得出 74.6→74.6 却配
                # 20.4 s 这种看着对不上的组合）。n 也要按 best 记的 output_tokens。
                n2 = b.get("output_tokens") or n
                v = b.get("tok_s") or (n2 / (ms / 1000.0) if ms > 0 else 0)
                if v and v > 0 and n2 > 0:
                    return (v, n2 / v * 1000.0, n2)
            else:
                if ms > 0 and n > 0:
                    return (b.get("tok_s") or (n / (ms / 1000.0)), ms, n)
    # 没有 id（或那条已滚出列表）：从快照里挑速度最高的。
    # 解码速度优先用记录自带的 decode_tok_s（引擎口径），反推值只作兜底。
    top = None
    for x in rq:
        try:
            ms, n = ms_fn(x), n_fn(x)
            if ms <= 0 or n <= 0:
                continue
            # 预填充不算缓存命中（命中时只读新增的几个 token，速度虚高）
            if kind == "prefill" and (x.get("reused") or 0):
                continue
            v = x.get("decode_tok_s") if kind == "decode" else None
            if not (v and v > 0):
                v = n / (ms / 1000.0)
            if top is None or v > top[0]:
                top = (v, ms, n)
        except Exception:
            continue
    if top:
        return top
    # 逐条挑也没捞到（比如解码记录缺 decode_ms 只有 decode_tok_s）：
    # 直接信任引擎给的 best（它的速度本身有出处），两者都没有才算没数据。
    if b.get("tok_s"):
        return (b["tok_s"], None, b.get("output_tokens") if kind == "decode" else b.get("read_tokens"))
    return None
    if b.get("tok_s"):
        return (b["tok_s"], None, b.get("output_tokens") if kind == "decode" else b.get("read_tokens"))
    return None


def _bulk_sub(n, ms):
    """超长 prompt 单次灌入的副行。宽度必须压在 ~150px 内，
    否则会被 fit_text 截掉最关键的"单次值"三个字（实测截成「用 25.9…」）。"""
    if not ms:
        return ""
    if ms >= 10000:
        return tr("ov.bulkLong", n=n, s=num(ms / 1000, 0))
    return tr("ov.bulk", n=n, s=num(ms / 1000, 1))


def _req_dec_n(x):
    """一条请求「生成了多少个 token」：兼容两种记录格式。

    /api/state   的请求记录（概览用）：output_tokens
    /api/monitor 的请求记录：usage.completion_tokens（可能是空 {}），或 timings.predicted_n。
    三处字段名不同，只认一个的话另一路拿到的永远是 0。"""
    try:
        n = x.get("output_tokens")
        if n:
            return int(n)
        u = x.get("usage") or {}
        n = u.get("completion_tokens") or u.get("output_tokens") or 0
        if n:
            return int(n)
        return int((x.get("timings") or {}).get("predicted_n") or 0)
    except Exception:
        return 0


def _req_pre_n(x):
    """一条请求「读入了多少 token」（prompt 侧）。"""
    try:
        n = x.get("prompt_tokens")
        if n:
            return int(n)
        u = x.get("usage") or {}
        n = u.get("prompt_tokens") or u.get("input_tokens") or 0
        if n:
            return int(n)
        return int((x.get("timings") or {}).get("prompt_n") or 0)
    except Exception:
        return 0


def _req_decode_ms(x):
    """一条请求的解码耗时（毫秒）：decode_ms → timings.predicted_ms → 由 n/速度反推。"""
    try:
        if (x.get("decode_ms") or 0) > 0:
            return float(x["decode_ms"])
        t = x.get("timings") or {}
        if (t.get("predicted_ms") or 0) > 0:
            return float(t["predicted_ms"])
        n, w = _req_dec_n(x), (x.get("decode_tok_s") or t.get("predicted_per_second") or 0)
        if n > 0 and w > 0:
            return n / w * 1000.0
    except Exception:
        pass
    return 0.0


def _req_prompt_ms(x):
    """一条请求的预填充耗时（毫秒）：prompt_ms → timings.prompt_ms。"""
    try:
        if (x.get("prompt_ms") or 0) > 0:
            return float(x["prompt_ms"])
        t = x.get("timings") or {}
        if (t.get("prompt_ms") or 0) > 0:
            return float(t["prompt_ms"])
    except Exception:
        pass
    return 0.0


def group_head(cv, x, y, label, gap=38):
    """卡片内分组小标题：细色条 + 弱化小字。返回下一行 y。

    间距必须按**文字实际占位**算，不能按经验值给 26：
    标题是 12pt 粗体、居中画在 y+9 上，文字下缘到 y+19；
    下面 kv() 的 13pt 文字以基线居中，上探约 9px。
    返回 y+26 时，下一行文字视觉顶落在 y+17 —— **压进标题 2px**，
    实测 bbox 下缘 773 对上缘 769，卡上看着就是"标题贴着第一行"。

    现在默认 38：标题下缘 y+19、下一行文字顶 y+29，净距 10px，
    分组标题与内容之间有了明确的分隔感（HIG：分组标题必须与成组内容
    拉开，否则会被读成表格的第一行而不是标题）。
    """
    # 装饰条用中间灰而不是系统蓝：蓝在苹果 HIG 里是"可点"的语义，
    # 这里只是静态分组标签，蓝色会让用户以为它能点。
    round_rect(cv, x, y + 3, x + 3, y + 15, 1.5, C.SEP2)
    cv.create_text(x + 11, y + 9, text=label, anchor="w", font=F(12, "bold"), fill=C.TEXT2)
    return y + gap


def metric_cell(cv, x, y, label, val, unit=None, sub=None, color=None, size=28, maxw=None, note=None):
    color = C.TEXT if color is None else color
    """概览一级指标：小标签 / 大数值 / 弱化副行。

    sub 也必须过宽度约束：五格均分时每格只有 187px，而
    「未加载 · 无实测数据」实测 133px、从格内 x=241 起画到 374，
    直接压进下一格（第 2 格越界 22px，与第 3 格的同句文字叠成一团）。
    maxw 传进来就一并约束副行；超长时先降字号到 11，仍超再截断，
    不换行 —— 副行换行会把 26px 的行距撑破，压到上一行的大数值。
    """
    cv.create_text(x, y, text=label, anchor="w", font=F(12), fill=C.TEXT2)
    big(cv, x, y + 26, str(val), unit, color=color, size=size, maxw=maxw)
    if sub:
        s, sz = sub, 12
        if maxw:
            room = maxw - 4
            if tw(s, 12) > room and tw(s, 11) <= room:
                sz = 11
            if tw(s, sz) > room:
                s = fit_text(s, room, sz)
        cv.create_text(x, y + 56, text=s, anchor="w", font=F(sz), fill=C.TEXT3)
    # note：副行下面再多一行更弱的小字（用于说明副行里「时间是哪来的」）。
    # 11px、颜色 C.TEXT3，同样过宽度约束；不传就不画，不影响其它调用处。
    if note:
        s2, sz2 = note, 11
        if maxw:
            room2 = maxw - 4
            if tw(s2, sz2) > room2:
                s2 = fit_text(s2, room2, sz2)
        cv.create_text(x, y + 74, text=s2, anchor="w", font=F(sz2), fill=C.TEXT3)


def chip(cv, x, y, text, color, size=12, padx=9, h=20, anchor="w"):
    """状态胶囊：同色浅底 + 加深同色文字。anchor="e" 时 x 为右边界。返回左边界 x。

    color 传入的是"语义色"（原值，用于浅底与圆点）；文字一律换成对应的
    *_T 加深版 —— 原值当文字在浅底上只有 1.7–2.6:1，等于看不清。
    """
    w = tw(text, size, "bold") + padx * 2
    if anchor == "e":
        x -= w
    _dark = C.CARD == "#2C2C2E"
    # 浅色：白色 + 16% 语义色的浅底；暗色：卡片色 + 30% 语义色，否则浅底在暗页上像贴纸
    pill(cv, x, y, w, h, mix(C.CARD, color, 0.30 if _dark else 0.16))
    # 文字取加深/提亮版，再往正文色靠一档：暗色下语义亮色直接压在同色浅底上
    # 只有 3.4–4.4:1，往白提亮 30% 才过 4.5:1。
    fg = _text_color_of(color)
    cv.create_text(x + w / 2, y + h / 2, text=text, font=F(size, "bold"),
                   fill=mix(fg, "#FFFFFF", 0.30) if _dark else mix(fg, C.TEXT, 0.22))
    return x


# 语义原值 → 可读文字色（对比度实测见 C 类注释）。
#
# 必须按当前主题现取：早先写成导入时建好的字典，夜间主题把 C.*_T 覆盖成亮色
# 之后，字典里留的还是浅色那套深色值 —— 暗色页上「已在配置」这类胶囊就成了
# 暗绿字压暗绿底，等于看不见。
_TEXT_COLOR_NAMES = (("GREEN", "GREEN_T"), ("ORANGE", "ORANGE_T"), ("RED", "RED_T"),
                     ("BLUE", "BLUE_T"), ("TEAL", "TEAL_T"), ("PURPLE", "PURPLE_T"),
                     ("GRAY", "GRAY_T"), ("INDIGO", "INDIGO_T"))


def _text_color_of(color):
    for name, tname in _TEXT_COLOR_NAMES:
        if color == getattr(C, name, None):
            return getattr(C, tname, color)
    return color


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

# 后台线程（概览页的影子画布）没有 Tcl 解释器，不能调 tkfont.measure。
# 原来按比例估宽，实测系统性偏窄 12~20%，概览页所有"先量宽再定位"的地方
# 全算错：数值与单位之间 10px 的缝被吃成负数（「256k」和「tok」粘成一个词）、
# 胶囊底比字窄、fit_text 把本来放得下的字截掉。
#
# 改成主线程按字体逐字符实测建表，后台线程查表求和。逐字符求和与整串
# measure 完全一致（实测 0 误差：Tk 不做字距调整）。
_ADV = {}
_ADV_CHARS = None
_ADV_SCRIPT = ("set out {}; foreach c $_adv_chars "
               "{lappend out [font measure %s $c]}; return $out")
# 「中」是全角代表字：全角字符一律按它的宽度算（比假设 pt*1.333 准，
# 实测 Segoe UI Variable 的中文回退字宽是 pt*1.714）。
_ADV_EXTRA = "·—–…×≈¥•→←↑↓℃％“”‘’°±³√≠≤≥─┌┐└┘△▾●✓✗›−中"


def _adv_chars():
    """建表要量的字符：ASCII 全集 + 界面文案里出现的非全角符号。

    从 STR 现取，以后加了新符号不用再改这里。全角字不进表（数量太大），
    一律按「中」的宽度算。
    """
    global _ADV_CHARS
    if _ADV_CHARS is None:
        chars, seen = [], set()
        for ch in [chr(c) for c in range(32, 127)] + list(_ADV_EXTRA):
            if ch not in seen:
                seen.add(ch)
                chars.append(ch)
        for ch in str(STR):
            if 127 < ord(ch) <= 0x2E80 and ch not in seen:
                seen.add(ch)
                chars.append(ch)
        _ADV_CHARS = tuple(chars)
    return _ADV_CHARS


def _adv_build(f):
    """主线程：量出这个字体每个字符的真实宽度（设备像素）。返回 (表, 全角宽)。

    整表用一次 Tcl 循环量完：逐个 Python 调用要 230µs/字符，114 个字符就是
    26ms；放进 Tcl 里一次跑完只要 11ms。
    """
    chars = _adv_chars()
    tk = f._tk
    tk.call("set", "_adv_chars", chars)
    res = tk.splitlist(tk.eval(_ADV_SCRIPT % f.name))
    tbl = {ch: int(w) for ch, w in zip(chars, res)}
    return tbl, tbl["中"]


def _est_text_w(text, font):
    """没有宽度表时的兜底估算（偏窄 12~20%，只用于后台线程的首次绘制）。"""
    fam, pt, weight = (list(font) + [None, None, None])[:3] if isinstance(font, (list, tuple)) else (str(font), 10, "normal")
    try:
        pt = float(pt)
    except Exception:
        pt = 10.0
    px = max(6.0, pt * 1.333)
    bold = str(weight).lower() == "bold"
    mono = "mono" in str(fam).lower() or "consol" in str(fam).lower()
    w = 0.0
    for ch in str(text):
        o = ord(ch)
        if o > 0x2E80:              # 中日韩全角
            w += 1.0
        elif ch in "il.,:;'|!":
            w += 0.28
        elif ch in "mwMW":
            w += 0.85
        elif ch == " ":
            w += 0.30
        else:
            w += 0.55
    if bold:
        w *= 1.07
    if mono:
        w = w * 0.6
    return w * px


def _bg_text_w(text, font):
    """后台线程（影子画布）用的文本宽度：查主线程预建的逐字符宽度表。"""
    key = tuple(font) if isinstance(font, (list, tuple)) else (font,)
    ent = _ADV.get(key)
    if ent is None:
        return _est_text_w(text, font)
    tbl, em = ent
    w = 0
    for ch in str(text):
        v = tbl.get(ch)
        if v is None:
            v = em if ord(ch) > 0x2E80 else em * 0.55
        w += v
    return w


def _text_w(text, font):
    key = tuple(font) if isinstance(font, (list, tuple)) else (font,)
    if threading.current_thread() is not threading.main_thread():
        return _bg_text_w(text, font)
    f = _FONT_CACHE.get(key)
    if f is None:
        f = tkfont.Font(font=font)
        _FONT_CACHE[key] = f
    if key not in _ADV:
        # 主线程顺手把宽度表建了：后台线程能不能画准全靠这张表。
        try:
            _ADV[key] = _adv_build(f)
        except Exception:
            pass
    return f.measure(text)


class Btn(tk.Canvas):
    """胶囊按钮。primary 蓝底白字，secondary 灰底，plain 无底，danger 红字。"""

    @staticmethod
    def _kinds():
        """按当前主题取色。

        原来写成类属性，import 时就求值了 —— 切到深色后按钮仍是浅色那套底色，
        深色界面里一排浅灰按钮。必须每次画的时候现取。
        """
        return {
            "primary": (C.BTN_PRIMARY, "#FFFFFF", C.BTN_PRIMARY_H, C.BTN_PRIMARY_H),
            "secondary": (C.FILL2, C.TEXT, C.HOVER, C.HOVER),
            "plain": (C.BG, C.BLUE_T, C.FILL, C.FILL2),
            "danger": (C.DANGER_BG, C.DANGER_TXT, C.DANGER_BG_H, C.DANGER_BG_H),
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
        # _text_w 给的是设备像素，SC 按逻辑像素作画：这里必须除回 S，
        # 否则高缩放下按钮宽度被放大两遍（S=1.5 时宽 1.5 倍），侧栏里放不下。
        return _text_w(self.text, self.font) / S + self.padx * 2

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
        base, fg, hover, press = self._kinds().get(self.kind, self._kinds()["secondary"])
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


class DlBar(tk.Canvas):
    """下载进度条：圆角轨道 + 圆角填充。宽度随父容器拉伸（pack(fill="x")）。"""

    def __init__(self, parent, width=360, height=8):
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         height=P(height), width=P(width))
        self.bar_h = height
        self._frac = 0.0
        self.bind("<Configure>", lambda e: self._draw())

    def set_frac(self, frac):
        try:
            frac = max(0.0, min(1.0, float(frac)))
        except Exception:
            frac = 0.0
        if abs(frac - self._frac) < 1e-4:
            return
        self._frac = frac
        self._draw()

    def reset(self):
        if self._frac:
            self._frac = 0.0
            self._draw()

    def _draw(self):
        try:
            self.delete("all")
            cv = SC(self)
            w = self.winfo_width() / S
            if w <= 1:
                w = 360.0
            h = float(self.bar_h)
            round_rect(cv, 0, 0, w, h, h / 2, C.FILL)
            fw = w * self._frac
            if fw > 0.5:
                round_rect(cv, 0, 0, max(fw, h), h, h / 2, C.BTN_PRIMARY)
        except Exception:
            pass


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
        # _text_w 给的是设备像素，SC 按逻辑像素作画（_hit 也先除 S），
        # 这里必须除回 S，否则高缩放下分段器被放大两遍。
        self.widths = [_text_w(lbl, self.font) / S + padx * 2 for _, lbl in self.options]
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
        # 白色胶囊压在 #EFEFF1 轨道上只有 1.07:1 —— 原来的发丝边（SEP）同样太浅，
        # 不换掉就看不出哪一段被选中。垫一层深一档的边把胶囊"抬"起来。
        round_rect(cv, sx - 0.5, 2.5, sx + sw + 0.5, self.h - 0.5,
                   (self.h - 3) / 2, C.SEG_PILL_EDGE)
        round_rect(cv, sx, 2, sx + sw, self.h - 2, (self.h - 4) / 2, C.SEL_PILL)
        for i, (key, label) in enumerate(self.options):
            x = self._x_of(i)
            cv.create_text(x + self.widths[i] / 2, self.h / 2, text=label, font=self.font,
                           fill=C.TEXT if key == self.value else C.TEXT2)


class Slider(tk.Canvas):
    """连续滑块：圆角轨道 + 可拖动圆钮 + 刻度。

    为什么不用 ttk.Scale：它长得像 90 年代的控件，和这套自绘 UI 完全是两种语言，
    而且没法画刻度与常用值吸附。用户对槽位的诉求是"从 1 滑到 6 那种"，
    本质是"连续可拖、拖着就能看到数字变"，不是在一排按钮里挑一个。

    snap 是一组常用值：拖到附近 1.2 格内会吸过去（对齐 3 / 6 / 12 这类习惯值），
    但不强制 —— 用户仍然能停在 4 或 7 上。这样做是因为并发槽位常取 1/3/6/12，
    精确拖到这几个整数很烦，而完全自由拖动又滑不准。
    """

    def __init__(self, parent, lo, hi, value, cmd=None, snap=(), w=260, h=34):
        self.lo, self.hi = lo, hi
        self.snap = tuple(snap)
        self.cmd = cmd
        self.w, self.h = w, h
        self.pad = 12                       # 两端留出圆钮半径，避免拖到边上被裁
        self.value = self._clamp(value)
        self._drag = False
        self._hover = False
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         width=P(w), height=P(h), cursor="hand2")
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", lambda _e: (setattr(self, "_hover", True), self._draw()))
        self.bind("<Leave>", lambda _e: (setattr(self, "_hover", False), self._draw()))
        self._draw()

    # ---- 坐标换算
    def _clamp(self, v):
        try:
            v = int(round(float(v)))
        except (TypeError, ValueError):
            v = self.lo
        return max(self.lo, min(self.hi, v))

    def _x_of(self, v):
        """值 → 圆钮中心 x。

        不用线性映射：槽位范围是 1–64，而实际常用的是 1–8。
        线性映射下 3 落在 6.7% 处、6 落在 8% 处 —— 整个"常用区"挤在最左
        一小截里，根本滑不准（用户看到的"圆钮贴着左端"就是这个原因）。
        这里改用对数映射：1…64 八倍程等分整条轨道，1→3 与 3→6 各占一段，
        拖动时每一段的手感一样，这才叫"从 1 滑到 6"。
        """
        lo, hi = self.lo, max(self.lo + 1, self.hi)
        frac = math.log(max(v, lo) / lo) / math.log(hi / lo)
        return self.pad + frac * (self.w - 2 * self.pad)

    def _v_of(self, x):
        lo, hi = self.lo, max(self.lo + 1, self.hi)
        frac = (x - self.pad) / max(1.0, (self.w - 2 * self.pad))
        frac = max(0.0, min(1.0, frac))
        return lo * (hi / lo) ** frac

    def set_value(self, v, fire=False):
        v = self._clamp(v)
        if v == self.value:
            return
        self.value = v
        self._draw()
        if fire and self.cmd:
            self.cmd(v)

    # ---- 交互
    def _press(self, e):
        self._drag = True
        self._apply(e.x / S)

    def _motion(self, e):
        if self._drag:
            self._apply(e.x / S)

    def _release(self, _e):
        self._drag = False
        self._draw()

    def _apply(self, x):
        v = int(round(self._v_of(x)))
        # 吸附：拖到常用值附近时吸过去。
        # 阈值按"屏幕距离"判断而不是按数值差：对数是每段感觉一样，
        # 用数值差做阈值会让 3 附近的吸附范围远大于 48 附近。
        if self.snap:
            vx = self._x_of(v)
            cand = min(self.snap, key=lambda s: abs(self._x_of(s) - vx))
            if abs(self._x_of(cand) - vx) <= 7:      # 7 逻辑像素内吸附
                v = cand
        v = self._clamp(v)
        if v != self.value:
            self.value = v
            self._draw()
            if self.cmd:
                self.cmd(v)
        else:
            self._draw()

    # ---- 绘制
    def _draw(self):
        self.delete("all")
        cv = SC(self)
        # 纵向布局（h=42）：上 22px 放轨道与圆钮，下 16px 放数字。
        # 之前数字画在 h-1、轨道中心在 h/2-3，两者在 34px 高度里叠在一起，
        # 截图确认数字被圆钮压住一半。
        cy = 16
        ty = cy - 2
        # 轨道：已选段用主色，未选段用填充色
        round_rect(cv, self.pad, ty, self.w - self.pad, ty + 4, 2, C.FILL2)
        x = self._x_of(self.value)
        if x > self.pad + 1:
            round_rect(cv, self.pad, ty, x, ty + 4, 2, C.BLUE)
        # 刻度点：每个常用值一个，告诉用户"能停在哪"。
        # 对数刻度下这些点会自然散开，而不是全挤在左端。
        for v in (self.snap or (self.lo, self.hi)):
            if not (self.lo <= v <= self.hi):
                continue
            gx = self._x_of(v)
            on = v <= self.value
            cv.create_oval(gx - 1.5, ty + 0.5, gx + 1.5, ty + 3.5,
                           fill=C.BLUE if on else C.CARD,
                           outline=C.BLUE if on else C.SEP2, width=1)
        # 圆钮：白底 + 浅描边；悬停/拖动时描边加深并放大
        r = 9 if (self._hover or self._drag) else 8
        cv.create_oval(x - r, cy - r, x + r, cy + r, fill="#FFFFFF",
                       outline=C.SEP2 if not (self._hover or self._drag) else C.GRAY,
                       width=1)
        cv.create_oval(x - r + 3, cy - r + 3, x + r - 3, cy + r - 3,
                       fill=C.BLUE, outline="")
        # 数字跟着圆钮走（Mac 滑块的做法），并且单独占一条基线，压不到轨道
        cv.create_text(x, self.h - 6, text=str(self.value), font=F(12, "bold"),
                       fill=C.TEXT)


def _round_pts(x0, y0, x1, y1, r, n=4):
    """圆角矩形的采样点列，供 `create_polygon(smooth=1)` 使用。

    每角给 n 个点（避开正切点本身）：样条经过首末两点、在中间点附近弯曲，
    把每角展成一小段圆弧，相邻的直边段落自然是直线。
    直接给四个角点会得到椭圆角——被"吹圆"了，与贴图版的直角感不一致。
    """
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    if r <= 0:
        return [x0, y0, x1, y0, x1, y1, x0, y1]
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0),
                       (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for i in range(n + 1):
            a = math.radians(a0 + 90.0 * i / n)
            pts.append(cx + r * math.cos(a))
            pts.append(cy + r * math.sin(a))
    return pts


class RCard(tk.Frame):
    """圆角卡片容器：背景由 Canvas 自绘，内部放真实控件。

    inner 用 grid 管理，这样卡片会向父容器申报内容的自然高度；
    只用 place 的话卡片没有几何管理子控件，pack(fill="x") 时高度会塌成 1。

    背景走 Tk 自带的 `create_rectangle(smooth=1)`，不走 `_aa_photo` 贴图。
    原因不是视觉，是启动时间：贴图键里含宽高，卡片宽度要等父容器布局完才
    知道，于是「布局 → 尺寸确定 → 生成贴图」必然在布局回调里再跑一遍。
    14 张卡片 × 3 层圆角块 = 42 次 2× 超采样，实测把预建工具页那一次
    布局从 80 ms 推到 238 ms；服务页、引擎页同理。整块 42 ms 的耗时里
    有 160 ms 是 `_aa_photo`。
    `smooth=1` 是 Tk 8.6 自带的分段样条圆角，与贴图版的视觉差别只在阴影：
    本机实测最大通道差 7/255，非零像素占 0.9%，肉眼不可辨。
    """

    def __init__(self, parent, pad=G.PAD, fill=None, radius=G.R_CARD, outline=None, **kw):
        fill = C.CARD if fill is None else fill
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
        self._last = None
        self.bind("<Configure>", lambda e: self._redraw())
        self._redraw()

    def _redraw(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1 or h <= 1:
            return
        if (w, h) == self._last:
            return                       # 尺寸没变就不重画，<Configure> 会连发多次
        self._last = (w, h)
        cv = self._cv
        cv.delete("all")
        r = min(self._radius * S, w / 2, h / 2)
        for dy, col in ((2 * S, C.SH1), (1 * S, C.SH2), (0, self._fill)):
            cv.create_polygon(_round_pts(0, dy, w, h + dy, r),
                              fill=col, outline=col, smooth=1, splinesteps=10)
        if self._outline:
            self._stroke(cv, w, h, r, self._outline)
        elif C.CARD_EDGE:
            # 暗色：投影几乎看不见（SH1/SH2 与 BG 只差 2/255），改用 1px 发丝描边分层。
            self._stroke(cv, w, h, r, C.CARD_EDGE)

    @staticmethod
    def _stroke(cv, w, h, r, color):
        """圆角描边：四段直线 + 四个圆弧。

        不能用 smooth=1 的空心多边形 —— Tk 只对奇数个点做端点样条，
        这条闭合轮廓的直边会被拉成弧，每个输入框右下角就多出一个灰三角。
        """
        _w = max(1, round(S))
        x1, y1, x2, y2 = 0.5 * S, 0.5 * S, w - 0.5 * S, h - 0.5 * S
        rr = max(0.0, min(r - 0.5 * S, (x2 - x1) / 2, (y2 - y1) / 2))
        if rr <= 0:
            cv.create_rectangle(x1, y1, x2, y2, outline=color, width=_w)
            return
        cv.create_line(x1 + rr, y1, x2 - rr, y1, fill=color, width=_w)
        cv.create_line(x1 + rr, y2, x2 - rr, y2, fill=color, width=_w)
        cv.create_line(x1, y1 + rr, x1, y2 - rr, fill=color, width=_w)
        cv.create_line(x2, y1 + rr, x2, y2 - rr, fill=color, width=_w)
        for _cx, _cy, _st in ((x1 + rr, y1 + rr, 90), (x2 - rr, y1 + rr, 0),
                              (x2 - rr, y2 - rr, 270), (x1 + rr, y2 - rr, 180)):
            cv.create_arc(_cx - rr, _cy - rr, _cx + rr, _cy + rr, start=_st,
                          extent=90, style="arc", outline=color, width=_w)


class Chip(tk.Canvas):
    """状态/能力胶囊控件：同色浅底 + 加深同色文字。"""

    def __init__(self, parent, text, color, size=12, padx=9, h=20):
        w = tw(text, size, "bold") + padx * 2
        super().__init__(parent, bg=_bg_of(parent), highlightthickness=0, bd=0,
                         width=P(w), height=P(h))
        chip(SC(self), 0, 0, text, color, size=size, padx=padx, h=h)


# ---------------------------------------------------------------- 引擎更新预览
def _wrap_lines(text, maxw, size=12, weight="normal"):
    """按像素宽度折行（供 Canvas 预览使用）。

    中文没有词间空格，按字符逐个量宽；英文按词折，超宽的长词再按字符拆。
    返回行列表，调用方据此算画布高度。
    """
    out = []
    for para in str(text or "").split("\n"):
        if not para.strip():
            out.append("")
            continue
        if re.search(r"[\u4e00-\u9fff]", para):
            line = ""
            for ch in para:
                if line and tw(line + ch, size, weight) > maxw:
                    out.append(line)
                    line = ch
                else:
                    line += ch
            if line:
                out.append(line)
        else:
            line = ""
            for word in para.split(" "):
                cand = (line + " " + word) if line else word
                if tw(cand, size, weight) <= maxw:
                    line = cand
                    continue
                if line:
                    out.append(line)
                while tw(word, size, weight) > maxw and len(word) > 1:
                    k = len(word)
                    while k > 1 and tw(word[:k], size, weight) > maxw:
                        k -= 1
                    out.append(word[:k])
                    word = word[k:]
                line = word
            if line:
                out.append(line)
    return out


def _md_clean(text, max_lines=10):
    """把 GitHub release 正文压成可读的纯文本要点。

    去掉代码块、图片、链接地址与标题/列表记号；只保留前 max_lines 行，
    完整内容交给「查看完整发行说明」按钮（浏览器打开官方页）。
    """
    t = str(text or "").replace("\r\n", "\n")
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    lines = []
    for ln in t.split("\n"):
        s = ln.strip()
        if not s:
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^[-*+]\s+", "· ", s)
        s = re.sub(r"^\d+[.)]\s+", "· ", s)
        s = s.replace("**", "").replace("__", "").replace("`", "")
        s = re.sub(r"https?://\S+", "", s).strip()
        if s:
            lines.append(s)
        if len(lines) >= max_lines:
            break
    return lines


class EngineUpdateDialog(tk.Toplevel):
    """引擎更新预览：检测到的新版本信息 + 更新内容摘要 + 是否更新的选择。

    预览内容全部来自上游 release（版本号 / 发布日期 / 安装包体积 / 正文），
    取不到的字段如实标「未知」，不编造。更新动作本身在对话框内完成：
    下载（带进度条，可取消）→ 解压 → 设为当前版本 →（引擎原先在运行时）
    自动重启。现有版本目录与配置文件一律保留，可随时切回。
    """

    W = 600          # 对话框逻辑宽度
    PAD = 20         # 左右边距

    def __init__(self, master, app, info):
        super().__init__(master, bg=C.BG)
        self.app = app
        self.info = info or {}
        self.stage = "preview"       # preview / download / done / failed
        self.cancel_ev = threading.Event()
        self._dl = {"done": 0, "total": 0, "stage": "dl"}
        self._err = ""
        self.title(tr("ev.previewTitle"))
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = P(self.W)
        h = min(P(760), sh - P(80))
        self.geometry(f"{w}x{h}+{max(20, (sw - w) // 2)}+{max(20, (sh - h) // 3)}")
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._on_close())

        pad = tk.Frame(self, bg=C.BG)
        pad.pack(fill="both", expand=True, padx=P(self.PAD), pady=P(self.PAD))
        tk.Label(pad, text=tr("ev.previewTitle"), bg=C.BG, fg=C.TEXT,
                 font=F(19, "bold"), anchor="w").pack(fill="x")

        # 版本变更行：当前 → 新（大号，一眼看清这次更新改的是什么）
        cur = self.info.get("local") or tr("ev.p.unknown")
        new = self.info.get("tag") or "–"
        tk.Label(pad, text=f"{cur}  →  {new}", bg=C.BG, fg=C.BLUE_T,
                 font=F(24, "bold"), anchor="w").pack(fill="x", pady=(P(6), P(G.S2)))

        self.cv = tk.Canvas(pad, bg=C.BG, highlightthickness=0, width=P(self.W - 2 * self.PAD))
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self._paint())
        # 预览正文可能很长：滚轮滚动，底部按钮始终可见。
        # 走 App 的全局路由（同样支持在标题/说明文字上滚）；旧的自绑 _on_wheel
        # 只在画布自身生效，落在画布内 label 上滚不动。
        try:
            _SCROLL_PARENT[self.cv] = "evdlg"
        except Exception:
            pass

        self.bar = tk.Frame(pad, bg=C.BG)
        self.bar.pack(fill="x", pady=(P(G.S3), 0))
        self._build_bar()
        self._paint()

    # ---------- 底部按钮 ----------
    def _build_bar(self):
        for w in self.bar.winfo_children():
            w.destroy()
        if self.stage == "preview":
            self.up_b = Btn(self.bar, tr("ev.update"), self._start, kind="primary")
            self.up_b.pack(side="right")
            Btn(self.bar, tr("ev.later"), self._skip, kind="plain").pack(
                side="right", padx=(0, P(G.S2)))
            Btn(self.bar, tr("ev.notesGo"), self._open_notes, kind="plain").pack(side="left")
        elif self.stage == "download":
            Btn(self.bar, tr("dlg.cancel"), self._cancel, kind="secondary").pack(side="right")
        elif self.stage == "done":
            Btn(self.bar, tr("ev.later"), self._on_close, kind="primary").pack(side="right")
        elif self.stage == "failed":
            Btn(self.bar, tr("ev.failRetry"), self._start, kind="primary").pack(side="right")
            Btn(self.bar, tr("ev.later"), self._on_close, kind="plain").pack(
                side="right", padx=(0, P(G.S2)))

    def _open_notes(self):
        try:
            webbrowser.open(self.info.get("url") or ENGINE_RELEASES_PAGE)
        except Exception:
            pass

    def _skip(self):
        """「暂不更新」：记下这个版本号，卡片本页不再催同一条。"""
        try:
            cb = self.info.get("on_skip")
            if callable(cb):
                cb(self.info.get("tag") or "")
        except Exception:
            pass
        self._on_close()

    def _on_close(self):
        # 下载中关窗 = 取消下载；其余阶段直接关
        if self.stage == "download":
            self.cancel_ev.set()
        self.destroy()

    # ---------- 预览绘制 ----------
    def _paint(self):
        if not App._alive(self.cv):
            return
        self.cv.delete("all")
        W = max(self.cv.winfo_width() / S if self.cv.winfo_width() > 1 else self.W - 2 * self.PAD,
                360)
        g = SC(self.cv)
        x0, x1 = 2, W - 2
        y = 4
        info = self.info
        # 信息卡：发布日期 / 安装包 / 安装目录
        rows = []
        pub = info.get("published") or ""
        rows.append((tr("ev.p.date"), pub[:10] if pub else tr("ev.p.unknown")))
        size = info.get("asset_size") or 0
        pkg = info.get("asset_name") or ENGINE_ASSET.format(v=(info.get("tag") or "").lstrip("v"))
        rows.append((tr("ev.p.pkg"), pkg + (" · %.0f MB" % (size / 1048576) if size else "")))
        dest = os.path.join(engine_install_dir(), "basalt-" + (info.get("tag") or ""))
        rows.append((tr("ev.p.dir"), dest))
        card_h = 14 + len(rows) * 24 + 10
        round_rect(g, x0, y, x1, y + card_h, G.R_CARD, C.CARD)
        yy = y + 16
        for k, v in rows:
            g.create_text(x0 + 14, yy, text=k, anchor="w", fill=C.TEXT3, font=F(12))
            g.create_text(x0 + 96, yy, text=fit_text(v, W - 130, 12), anchor="w",
                          fill=C.TEXT2, font=F(12))
            yy += 24
        y += card_h + 14

        # 更新内容摘要
        g.create_text(x0, y, text=tr("ev.p.notes"), anchor="w", fill=C.TEXT, font=F(14, "bold"))
        y += 22
        notes = _md_clean(info.get("body"), max_lines=6)
        if not notes:
            notes = [tr("ev.p.noNotes")]
        drawn = 0
        for ln in notes:
            for wl in _wrap_lines(ln, W - 16, 12):
                g.create_text(x0 + 4, y, text=wl, anchor="w", fill=C.TEXT2, font=F(12))
                y += 19
                drawn += 1
                if drawn >= 14:
                    break
            y += 3
            if drawn >= 14:
                break
        y += 8

        # 更新行为说明（引擎当前状态决定文案）
        running = bool(self.app.connected or self.app.engine_alive())
        tip = tr("ev.p.busy") if running else tr("ev.p.idle")
        for wl in _wrap_lines(tip, W - 16, 12):
            g.create_text(x0 + 4, y, text=wl, anchor="w", fill=C.ORANGE_T, font=F(12))
            y += 19
        for wl in _wrap_lines(tr("ev.p.keep"), W - 16, 12):
            g.create_text(x0 + 4, y, text=wl, anchor="w", fill=C.TEXT3, font=F(12))
            y += 19
        y += 6

        # 下载进度区（仅下载阶段）
        if self.stage == "download":
            d = self._dl
            done, total, stg = d["done"], d["total"], d["stage"]
            label = tr("ev.dl") if stg == "dl" else tr("ev.unzip")
            g.create_text(x0, y, text=label, anchor="w", fill=C.TEXT, font=F(13, "bold"))
            y += 22
            round_rect(g, x0, y, x1, y + 8, 4, C.FILL)
            if total > 0:
                frac = min(1.0, done / total)
                if frac > 0.01:
                    round_rect(g, x0, y, x0 + max(8, (x1 - x0) * frac), y + 8, 4, C.BLUE)
                txt = "%.1f / %.1f MB · %d%%" % (done / 1048576, total / 1048576, round(frac * 100))
            else:
                # 总长未知：画一段往返活动的亮条，避免界面看起来卡死
                ph = (time.time() % 1.6) / 1.6
                seg = (x1 - x0) * 0.25
                sx = x0 + (x1 - x0 - seg) * (0.5 - 0.5 * math.cos(ph * 2 * math.pi))
                round_rect(g, sx, y, sx + seg, y + 8, 4, C.BLUE)
                txt = tr("ev.dlNoTotal", done="%.1f MB" % (done / 1048576))
            y += 16
            if stg == "dl" and d.get("rate", 0) > 0:
                txt += " · " + tr("ev.dlRate", r="%.0f KB/s" % (d["rate"] / 1024.0))
            g.create_text(x0, y, text=txt, anchor="w", fill=C.TEXT3, font=F(12))
            y += 22
        elif self.stage == "failed":
            for wl in _wrap_lines(tr("ev.fail", e=self._err[:160]), W - 16, 12):
                g.create_text(x0 + 4, y, text=wl, anchor="w", fill=C.RED_T, font=F(12))
                y += 19
            y += 6

        need = int(y + 8)
        self.cv.configure(height=P(max(need, 200)), scrollregion=(0, 0, W, need))
        if self.stage == "download" and self._dl["total"] <= 0:
            # 活动条需要持续重绘
            self.after(120, self._paint)

    # ---------- 更新流程 ----------
    def _start(self):
        if self.stage == "download":
            return
        self.stage = "download"
        # 每次开始都用新的事件对象：上一轮取消留下的置位标志不能带进新一轮，
        # 否则重试会在第一个下载块就被判成「已取消」。
        self.cancel_ev = threading.Event()
        self._dl = {"done": 0, "total": 0, "stage": "dl"}
        self._build_bar()
        self._paint()
        info = self.info
        tag = info.get("tag") or ""
        ver = tag.lstrip("v")
        dest = os.path.join(engine_install_dir(), "basalt-" + tag)
        # 引擎原先是否在运行：决定装完后是否自动重启（在 UI 线程先判定）
        self._was_running = bool(self.app.connected or self.app.engine_alive())
        app = self.app
        cancel = self.cancel_ev

        def prog(done, total, rate, stage):
            self._dl = {"done": done, "total": total, "stage": stage, "rate": rate}
            app._ui(self._paint)

        def work():
            try:
                if self._was_running:
                    app._eng_log(tr("ev.switching"))
                    app.eng_stop_all()
                ok, msg, root = download_engine(tag, ver, dest, progress=prog,
                                                cancel=cancel)
            except Exception as ex:
                ok, msg, root = False, str(ex), None
            app._ui(lambda: self._install_done(ok, msg, root, tag))

        threading.Thread(target=work, daemon=True).start()

    def _cancel(self):
        self.cancel_ev.set()

    def _install_done(self, ok, msg, root, tag):
        if not App._alive(self):
            return
        # 只处理「仍在下载中」的那一次完成：取消/失败后重试会再起一个线程，
        # 旧线程迟到的回调不能再改状态，更不能触发切换/重启。
        if self.stage != "download":
            return
        if self.cancel_ev.is_set():
            self.stage = "failed"
            self._err = tr("ev.cancelled")
            self._build_bar()
            self._paint()
            return
        if not ok:
            self.stage = "failed"
            self._err = (msg or "")[:160]
            self._build_bar()
            self._paint()
            return
        app = self.app
        # 设为当前版本：写 engine_dir / engine_cwd 并重新探测（UI 线程）
        try:
            app._ev_use(root)
        except Exception:
            pass
        self.stage = "done"
        self._build_bar()
        self._paint()
        if self._was_running:
            app._toast(tr("ev.doneRestart", v=tag), 3000)
            threading.Thread(target=app.eng_start_all, daemon=True).start()
        else:
            app._toast(tr("ev.done", v=tag), 3000)


# 专家分层的颜色语义。注意这是**点阵描边色**，不是告警色：
# 一台 12GB 卡跑 35B MoE，绝大多数专家必然在盘/内存上，
# 若用纯红(FF3B30)、纯橙去描 573 个格子，整块板会变成一片"报警墙"，
# 而实际上这是这台机器的正常形态，不是故障。
#
# 四层的"墨量"必须拉平 —— 这是这块板好不好读的关键。实测原配色里
# 固态盘（棕 #A0785A）描边在板面上是 3.69:1，而显存（绿）只有 2.08:1；
# 填充同样是棕最重（1.32 对 1.13）。结果**最该安静的常态层画得最重**，
# 整块板读成一片米黄，读者第一眼看到的是"盘上那一堆"而不是"显存里有多少"。
#
# 现在：
#   显存  绿  —— 最好的位置，也是占比最大的一层
#   对卡  紫  —— 需要跨卡取数，罕见；描边故意留重（3.86:1），出现即被看见
#   内存  橙  —— 次优
#   固态  灰  —— 常态。改中性灰：它不是故障，也不该抢戏；灰与绿在板面上
#                同为 2.0~2.1，读者可以直接比面积
#
# 填充色后来又压深了一档（#D6F0DF → #C4EAD3 一类）：描边拉平之后，灰格
# 的填充只比板面深 1.19:1 且**没有色度**，在浅色板上一眼读成"空格"——
# 3840 个专家（38%）看着像没画。压深后灰 1.31、绿 1.22（绿靠色度 0.15 补回来），
# 两层都读成"填满的格子"，只是绿有颜色、灰没有，层次仍然分得开。
TIER_NAME = {0: "vram", 1: "peer", 2: "ram", 3: "ssd"}
# (描边, 填充)。浅色/暗色各一套，暗色那套单独定值而不是按比例混：
# 暗色下"更亮的灰"反而更抢眼（实测按 0.32 混出来的灰 2.47:1，高于绿色 2.39:1）。
_TIER_STYLE = {
    False: {0: ("#34C759", "#C4EAD3"), 1: ("#AF52DE", "#D9C6F4"),
            2: ("#FF9500", "#FCD8AC"), 3: ("#AEAEB2", "#D9D9DF")},
    True:  {0: ("#34C759", "#2F6B42"), 1: ("#BF5AF2", "#6B447F"),
            2: ("#FF9500", "#7D5320"), 3: ("#7C7C82", "#56565B")},
}


def tier_style(t):
    """某层的 (描边色, 填充色)，跟随当前主题。点阵与图例共用这一份。"""
    return _TIER_STYLE[C.CARD == "#2C2C2E"].get(t, (C.GRAY, C.GRAY))


# 浅底 + 深描边的"实心"，而不是直接用饱和色实心：
# 576 个格里若有 295 个是饱和色实心，整块板会压成一片"糊墙"，
# 层与层之间反而看不出边界。浅底保住层次，深描边保住辨识度。
class _CProxy(str):
    """主题色的"活引用"：任何把它当字符串用的地方（填充、描边、mix、缓存键）
    在读取的那一刻都取到当前主题的值。

    早先用 dict 子类做代理，结果它被当成颜色字符串传给 aa_rrect →
    进了贴图缓存的 key → dict 不可哈希 → 一有专家地图就抛
    TypeError: unhashable type，整张概览白屏。这里继承 str 并覆写
    所有取值入口（str()/%/format/切片/拼接/哈希），保证行为像字符串，
    但值永远跟随 C。
    """
    __slots__ = ("_name",)

    def __new__(cls, name):
        return str.__new__(cls, name)

    def __init__(self, name):
        self._name = name

    def _v(self):
        v = getattr(C, self._name, None)
        if isinstance(v, str) and not isinstance(v, _CProxy):
            return v
        return str.__str__(self)

    def __str__(self):
        return self._v()

    def __repr__(self):
        return self._v()

    def __format__(self, spec):
        return format(self._v(), spec)

    def __hash__(self):
        return hash(self._v())

    def __eq__(self, other):
        return self._v() == (str(other) if isinstance(other, _CProxy) else other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __getitem__(self, k):
        return self._v()[k]

    def __len__(self):
        return len(self._v())

    def __iter__(self):
        return iter(self._v())

    def __contains__(self, x):
        return x in self._v()

    def __add__(self, o):
        return self._v() + o

    def __radd__(self, o):
        return o + self._v()

    def __mul__(self, n):
        return self._v() * n

    def __mod__(self, a):
        return self._v() % a

    def lower(self):
        return self._v().lower()

    def upper(self):
        return self._v().upper()

    def strip(self, *a):
        return self._v().strip(*a)

    def lstrip(self, *a):
        return self._v().lstrip(*a)

    def startswith(self, *a):
        return self._v().startswith(*a)

    def replace(self, *a):
        return self._v().replace(*a)

    def encode(self, *a):
        return self._v().encode(*a)


# 专家地图配色。不照搬原版的深色碳板 —— 那是暗色控制台的局部，
# 搬进这套浅色 macOS 界面会像贴上去的一块。这里让点阵成为卡片自己的主体面：
#   板面   浅一档的磨砂底（比卡片灰、比页面白），像仪表盘上凹进去的一块
#   休眠格 只有极淡的六边形轮廓 —— 576 个点本身构成"纹理"
#   非显存格 用这一层自己的语义色描边（与顶部图例一致）
#   被路由格 实心填充该语义色 —— 实心/空心是本质差别，比深浅变化好认
MAP_BG = _CProxy("MAP_BG")             # 板面：比卡片(白)深一档，比页面(#F2F2F7)浅一档
MAP_BG_EDGE = _CProxy("MAP_BG_EDGE")   # 板面内描边，制造"凹陷"感
# 显存层（t=0）的格子：本机 457/576 都落在这层，是整块点阵的"底纹"。
# 必须安静但不能消失 —— 板面是 #F7F7FA，若描边也用 #DCDCE1，
# 差 0.03 的亮度等于什么都看不见，一屏读起来像"点阵没画出来"。
MAP_CELL = _CProxy("MAP_CELL")
MAP_CELL_FILL = _CProxy("MAP_CELL_FILL")
# 热度色标两端：左端冷灰（刚被路由过一次），右端铜金（这一阵一直在用）。
# 这两个名字原来只有 HOT 有定义、MAP_OUTLINE 根本不存在，
# 而色标循环里两个都要用 —— 一走到"有热度"的分支就 NameError，
# 整页 draw_ov 抛异常、概览直接白屏（之前一直被 has_map 为假遮着）。
MAP_OUTLINE = _CProxy("MAP_OUTLINE")
MAP_OUTLINE_HOT = _CProxy("MAP_OUTLINE_HOT")


def hex_points(cx, cy, r):
    """尖角朝上的正六边形顶点（r 为外接圆半径）。

    选尖角朝上而不是平顶：行内水平间距 = √3·r、行间 1.5·r、奇数行错开半格，
    576 格能密铺成一块连续的点阵；矩形必须留缝才分得开，密了就连成一片。
    """
    pts = []
    for i in range(6):
        a = math.radians(60 * i - 90)      # -90° 起，第一个顶点在正上方
        pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts



# ---------------------------------------------------------------- 侧栏（macOS 设置.app 风格）
def _icon_ctx(d, ss, px, color, stroke=1.5):
    """给图标画手用的四个基本笔：折线、圆角矩形、圆、弧。

    坐标一律写在 20×20 的逻辑格里，由 k 换算到超采样像素。
    折线两端补一个小圆当圆头 —— PIL 的 line 只能画平头，
    和原来 Tk 版 capstyle=round 的观感对不上。
    """
    k = px * ss / 20.0
    w = max(1, round(stroke * S * ss))
    col = _rgba(color)
    h = w / 2.0          # PIL 的 outline 画在框**内侧**，line 画在路径**正中**。
                         # 不补这半个线宽，圆角矩形/圆/弧会比折线整整小一圈
                         # （实测 5..15 的框外沿落在 4.85，折线落在 4.1）。

    def line(*pairs):
        pts = [(pairs[i] * k, pairs[i + 1] * k) for i in range(0, len(pairs), 2)]
        try:
            d.line(pts, fill=col, width=w, joint="curve")
        except TypeError:
            d.line(pts, fill=col, width=w)
        r = w / 2.0
        for (px_, py_) in (pts[0], pts[-1]):
            d.ellipse([px_ - r, py_ - r, px_ + r, py_ + r], fill=col)

    def rrect(x1, y1, x2, y2, r=3):
        d.rounded_rectangle([x1 * k - h, y1 * k - h, x2 * k + h, y2 * k + h],
                            radius=r * k + h, outline=col, width=w)

    def circle(cx, cy, r, fill=False):
        if fill:
            d.ellipse([(cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k], fill=col)
        else:
            d.ellipse([(cx - r) * k - h, (cy - r) * k - h,
                       (cx + r) * k + h, (cy + r) * k + h], outline=col, width=w)

    def arc(x1, y1, x2, y2, a0, a1):
        d.arc([x1 * k - h, y1 * k - h, x2 * k + h, y2 * k + h], a0, a1, fill=col, width=w)

    return line, rrect, circle, arc


def _ic_rect(c):
    line, rrect, _, _ = c
    rrect(2.5, 3, 17.5, 17, 3)
    line(2.5, 7.5, 17.5, 7.5)


def _ic_columns(c):
    _, rrect, _, _ = c
    rrect(2.5, 3, 8.5, 17, 2)
    rrect(11.5, 3, 17.5, 17, 2)


def _ic_chip(c):
    line, rrect, _, _ = c
    rrect(5.5, 5.5, 14.5, 14.5, 2)
    for p in ((8, 2.5, 8, 5.5), (12, 2.5, 12, 5.5), (8, 14.5, 8, 17.5),
              (12, 14.5, 12, 17.5), (2.5, 8, 5.5, 8), (2.5, 12, 5.5, 12),
              (14.5, 8, 17.5, 8), (14.5, 12, 17.5, 12)):
        line(*p)


def _ic_wave(c):
    line, _, _, _ = c
    line(2.5, 10, 5.5, 10, 7.5, 4, 10.5, 16, 13.5, 6, 15.5, 10, 17.5, 10)


def _ic_gear(c):
    """齿轮 = 8 颗齿**长在**外轮廓上 + 中心孔。
    原来画的是「圆 + 8 根短辐条」，辐条和圆之间留了缝 —— 太阳和齿轮的差别
    就在这道缝：有缝是光芒，没缝、轮廓本身是锯齿状的才是齿轮。"""
    line, _, circle, _ = c
    r_root, r_tip, hole = 5.4, 7.6, 2.2
    pts = []
    for i in range(8):
        a = math.radians(i * 45.0)
        for da, r in ((-12.5, r_root), (-8.0, r_tip), (8.0, r_tip), (12.5, r_root)):
            t = a + math.radians(da)
            pts += [10 + r * math.cos(t), 10 + r * math.sin(t)]
    pts += pts[:2]
    line(*pts)
    circle(10, 10, hole)


def _ic_cube(c):
    line, _, _, _ = c
    line(10, 2.5, 17.5, 6.5, 17.5, 14, 10, 17.5, 2.5, 14, 2.5, 6.5, 10, 2.5)
    line(2.5, 6.5, 10, 10.5, 17.5, 6.5)
    line(10, 10.5, 10, 17.5)


def _ic_stack(c):
    line, _, _, _ = c
    # 顶面画完整菱形，下面两层只画露出来的前缘 V —— 三层全画成整菱形时
    # 中间叠成一团实心墨块（墨量 1930，是别的图标的两倍），也看不出是"叠层"。
    line(3, 6, 10, 3, 17, 6, 10, 9, 3, 6)
    line(3, 10, 10, 13, 17, 10)
    line(3, 14, 10, 17, 17, 14)


def _ic_list(c):
    line, _, circle, _ = c
    for dy in (0, 6, 12):
        circle(3.5, 4 + dy, 1.0, fill=True)
        line(7.5, 4 + dy, 17, 4 + dy)


def _ic_lines(c):
    line, _, _, _ = c
    line(3, 4, 17, 4)
    line(3, 10, 17, 10)
    line(3, 16, 13, 16)


def _ic_bubble(c):
    line, rrect, _, _ = c
    rrect(2.5, 3, 17.5, 14, 4)
    line(6.5, 14, 6.5, 17.5, 10.5, 14)      # 尾巴贴在底边上，原来那根是断开的


def _ic_gauge(c):
    line, _, _, arc = c
    # 240° 表盘 + 指针。半圆表盘只有 7.5 格高，不居中就整枚飘在格子上半截
    # （实测重心偏上 2.8 格），跟旁边满格的图标不在一条线上。
    arc(2.5, 5, 17.5, 20, 150, 390)
    line(10, 12.5, 13.5, 8.5)


def _ic_doc(c):
    line, _, _, _ = c
    line(3.5, 2.5, 12.5, 2.5, 16.5, 6.5, 16.5, 17.5, 3.5, 17.5, 3.5, 2.5)
    line(12.5, 2.5, 12.5, 6.5, 16.5, 6.5)
    line(6.5, 10.5, 13.5, 10.5)
    line(6.5, 14, 13.5, 14)


def _ic_wrench(c):
    line, _, _, arc = c
    # 开口扳手：右上一个开口圆环 + 左下一根斜柄。原来那版（圆环 + 钩子）
    # 渲染出来像一支画笔，认不出是扳手。
    arc(9.5, 3.5, 16.5, 10.5, 20, 280)
    line(3.5, 16.5, 10.5, 9.5)


def _ic_play(c):
    line, _, _, _ = c
    # 三角形的重心在底边 1/3 处，按外框居中会整枚偏左（实测重心 -0.9 格），
    # 这里往右让 0.4 格，取外框居中与重心居中的折中。
    line(5.9, 3.5, 16.9, 10, 5.9, 16.5, 5.9, 3.5)


def _ic_sliders(c):
    line, _, circle, _ = c
    for yy, xx in ((5, 7), (10, 13), (15, 9)):
        line(3, yy, 17, yy)
        circle(xx, yy, 2)


_ICON_PAINTERS = {
    "rect": _ic_rect, "columns": _ic_columns, "chip": _ic_chip, "wave": _ic_wave,
    "gear": _ic_gear, "cube": _ic_cube, "stack": _ic_stack, "list": _ic_list,
    "lines": _ic_lines, "bubble": _ic_bubble, "gauge": _ic_gauge, "doc": _ic_doc,
    "wrench": _ic_wrench, "play": _ic_play, "sliders": _ic_sliders,
}


def aa_nav_icon(cv, key, x, y, color, size=20):
    """抗锯齿线性图标：整枚画成一张超采样贴图再缩放。

    侧栏图标原来是 Tk 原生折线 —— Tk 没有任何抗锯齿，立方体、播放三角、
    脉冲这些斜线在 96 dpi 下全是锯齿，而侧栏是唯一永远在屏幕上的那块。
    贴图按 (种类, 颜色, 像素尺寸) 缓存，侧栏重绘不会重复超采样。
    """
    kind = (NAV_ICONS.get(key) or ("rect",))[0]
    fn = _ICON_PAINTERS.get(kind) or _ic_rect
    px = max(1, round(size * S))
    ck = ("navicon", kind, color, px, 4)

    def paint(d, ss):
        fn(_icon_ctx(d, ss, px, color))

    cv.create_image(x, y, image=_aa_photo(ck, px, px, paint, ss=4), anchor="nw")


def draw_nav_icon(cv, key, x, y, color, size=20):
    """在 Canvas 上画一枚线性图标，左上角 (x, y)，逻辑尺寸 size。"""
    if HAVE_PIL:
        return aa_nav_icon(cv, key, x, y, color, size)
    # 没有 PIL 时用 Tk 原生图元重放同一份 _ICON_PAINTERS 几何。
    # 两套坐标各写一遍必然会走样（齿轮就曾经两边不一样），所以只留这一处实现。
    s = size / 20.0
    wd = max(1, round(1.5 * s))
    h = 0.75 * s     # 与 _icon_ctx 的 h 同义：Tk 描边压在框内侧，折线压在路径正中

    def line(*pairs):
        cv.create_line(*[(v * s + (x if i % 2 == 0 else y))
                         for i, v in enumerate(pairs)],
                       fill=color, width=wd, capstyle="round", joinstyle="round")

    def rrect(x1, y1, x2, y2, r=3):
        round_rect(cv, x + x1 * s - h, y + y1 * s - h,
                   x + x2 * s + h, y + y2 * s + h, r * s + h, "", color)

    def circle(cx, cy, r, fill=False):
        cv.create_oval(x + (cx - r) * s - (0 if fill else h),
                       y + (cy - r) * s - (0 if fill else h),
                       x + (cx + r) * s + (0 if fill else h),
                       y + (cy + r) * s + (0 if fill else h),
                       fill=color if fill else "",
                       outline="" if fill else color,
                       width=0 if fill else wd)

    def arc(x1, y1, x2, y2, a0, a1):
        # PIL 的角度从 3 点钟顺时针算，Tk 的 start/extent 逆时针，取反即可
        cv.create_arc(x + x1 * s - h, y + y1 * s - h,
                      x + x2 * s + h, y + y2 * s + h,
                      start=-a1, extent=a1 - a0, style="arc",
                      outline=color, width=wd)

    kind = (NAV_ICONS.get(key) or ("rect",))[0]
    (_ICON_PAINTERS.get(kind) or _ic_rect)((line, rrect, circle, arc))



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
        L.append(f"Loaded model: {model_display(eng['model'])} · quant {eng.get('quant')} · context {eng.get('context')} "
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


# 逻辑页（构建单元）：13 个内部 key 的构建逻辑保持不变，侧栏只露出 9 个主键。
TAB_KEYS = ("ov", "slots", "hw", "models", "lib", "svc", "req", "logs", "chat", "bench", "docs", "tools", "set")
# 「引擎」页只在能管到引擎进程与配置时出现（引擎在本机，或配置了 engine_cmd / engine_config）
TAB_ENGINE = "eng"
TAB_KEYS_ALL = TAB_KEYS[:5] + (TAB_ENGINE,) + TAB_KEYS[5:]

# 侧栏主键：用户可见的 9 个一级入口。功能按「看着像一件事」合并，
# 不重复出现：服务(svc→svc req logs)、引擎(eng)、模型(models lib)、运行(run→bench docs tools)、
# 对话(chat)、硬件(hw)、槽位(slots)、概览(ov)、设置(set)。
NAV_KEYS = ("ov", "slots", "hw", "eng", "models", "run", "chat", "svc", "set")
# 主键 → 该页底下的子段（沿用原有构建函数，子段标签嵌在页面顶部）。
NAV_TABS = {
    "slots": ("slots",),
    "hw": ("hw",),
    "eng": ("eng",),
    "models": ("models", "lib"),
    "run": ("bench", "docs", "tools"),
    "chat": ("chat",),
    "svc": ("svc", "req", "logs"),
    "set": ("set",),
}
# 客户端模式（连远端引擎）没有引擎页，其余不变。
NAV_KEYS_CLIENT = ("ov", "slots", "hw", "models", "run", "chat", "svc", "set")

# macOS 设置.app 式侧栏分组。顺序即显示顺序。
NAV_GROUPS = (
    ("nav.monitor", ("ov", "slots", "hw")),
    ("nav.engine",  ("eng", "models")),
    ("nav.work",    ("run", "chat")),
    ("nav.system",  ("svc", "set")),
)
NAV_GROUPS_CLIENT = (
    ("nav.monitor", ("ov", "slots", "hw")),
    ("nav.engine",  ("models",)),
    ("nav.work",    ("run", "chat")),
    ("nav.system",  ("svc", "set")),
)
# 主键标题（侧栏）。tab.* 仍给内部构建用；这里是一级入口的显示名。
NAV_TITLES = {
    "ov":     ("概览", "Overview"),
    "slots":  ("槽位", "Slots"),
    "hw":     ("硬件", "Hardware"),
    "eng":    ("引擎", "Engine"),
    "models": ("模型", "Models"),
    "run":    ("运行", "Run"),
    "chat":   ("对话", "Chat"),
    "svc":    ("服务", "Service"),
    "set":    ("设置", "Settings"),
}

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
    # 主键 run：播放三角，和 bench 的仪表盘区分
    "run":    ("play",),
    # 设置：齿轮外的圆环 + 三条横线（控件面板感）
    "set":    ("sliders",),
}


def nav_title(key):
    zh, en = NAV_TITLES.get(key, ("", ""))
    if not zh:
        return tr("tab." + key)
    return en if LANG == "en" else zh


def _is_loopback(url):
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.startswith("127.")


def _mode_is_local(url, engine_cmd="", engine_config=""):
    """本机模式（侧栏出现「引擎」页、可启停进程）的唯一判据。

    以**地址**为准：只有回环地址才谈得上"这台机器上的进程归我管"。
    旧判据是 `回环 or 配了 engine_cmd/engine_config`，于是只要配置里留着
    一份本机 basalt_config.json，把地址改到别的机器后身份仍是"本机部署"，
    侧栏继续挂着「引擎」页 —— 那一页启停的是本地进程，显示的却是远端数据，
    语义直接打架。地址为空（还没填）时才回落到"配了引擎路径就算本机"。
    """
    if url:
        return _is_loopback(url)
    return bool(engine_cmd or engine_config)


def work_area():
    """屏幕可用区域 (x, y, w, h)：去掉任务栏。取不到就返回 None。

    winfo_screenheight 给的是整屏高度，含任务栏。按它算窗口高度，1366×768
    这类小屏在 125% 缩放下窗口底边会掉到屏幕外。
    """
    if sys.platform != "win32":
        return None
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    except Exception:
        pass
    return None


def taskbar_show(root):
    """强制主窗口在 Windows 任务栏里占一个按钮。

    Tk 在 Windows 上建的主窗口默认不带 WS_EX_APPWINDOW。只要同一进程里
    还有别的顶层窗口（连接设置就是个 Toplevel），Windows 就会把任务栏
    按钮合并过去，或者干脆不给主窗口建按钮。这时选「保留后台」最小化，
    窗口在任务栏里找不到 —— 用户的原话是"右下角任务栏里看不到"。

    WS_EX_APPWINDOW 的语义就是"强制放进任务栏"，加上即可。其它平台没有
    这个扩展样式，直接跳过；失败也不能影响启动（Tk 的 hwnd 在某些主题下
    取不到，取不到就维持原样）。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
        u32.GetAncestor.restype = wt.HWND
        u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
        u32.SetWindowLongW.restype = ctypes.c_long
        root.update_idletasks()
        # winfo_id() 给的是子窗口，要沿父链取真正的顶层窗口
        top = u32.GetAncestor(root.winfo_id(), 2)      # GA_ROOT
        if not top:
            return False
        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        ex = u32.GetWindowLongW(top, GWL_EXSTYLE)
        # 带 TOOLWINDOW 的窗口被排除在任务栏之外，必须去掉，否则加 APPWINDOW 无效
        ex = (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        u32.SetWindowLongW(top, GWL_EXSTYLE, ex)
        return bool(u32.GetWindowLongW(top, GWL_EXSTYLE) & WS_EX_APPWINDOW)
    except Exception:
        return False


class TrayIcon:
    """右下角通知区（托盘）常驻图标。

    用户点「保留后台」时期望的是像微信那样缩到右下角，而不是留在任务栏
    中间 —— 那里只能看到任务栏按钮，还要占一格。走 Shell_NotifyIcon，
    带一个右键菜单：显示窗口 / 退出并停止引擎。

    实现要点：
      · 需要一个**隐藏的宿主窗口**来接收托盘消息（WM_TRAY 回调）。
        用 Tk 自己的 hwnd 也行，但 Tk 的消息循环会吞掉我们关心的回调，
        所以另建一个只带 WndProc 的隐藏窗口，消息在 WndProc 里直接处理。
      · 图标直接取主窗口的 HICON，不额外读 ico 文件，避免打包后路径问题。
      · 退出时必须 NIM_DELETE，否则图标会残留在托盘里直到鼠标划过。
    """

    WM_TRAY = 0x0400 + 20      # WM_USER + 20
    WM_WAKE = 0x0400 + 21      # 第二个实例唤回本窗口（托盘隐藏时）
    WM_FIND = 0x0400 + 22      # 第二个实例探活（FindWindow 命中这个隐藏窗口）
    # 隐藏宿主窗口的类名固定（不掺 PID）：第二个实例要能按类名找到它并探活。
    # 同一台机器只允许一个实例，类名唯一不会冲突；多实例模式见 main()。
    CLS = "BasaltTrayWnd"
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
    WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
    TPM_LEFTALIGN, TPM_RETURNCMD = 0x0000, 0x0100
    ID_SHOW, ID_QUIT = 1001, 1002

    def __init__(self, root, tip, on_show, on_quit):
        self.ok = False
        self.root = root
        self.on_show = on_show
        self.on_quit = on_quit
        self.tip = tip
        self._hwnd = None
        self._added = False
        self._menu_show = tip
        self._menu_quit = tip
        if sys.platform != "win32":
            return
        try:
            self._build(tip)
            self.ok = True
        except Exception:
            self.ok = False

    def set_menu_text(self, show_text, quit_text):
        """语言切换时更新右键菜单文案。"""
        self._menu_show = show_text
        self._menu_quit = quit_text
        if self.ok:
            try:
                self.set_tip(self.tip)
            except Exception:
                pass

    # ---------- 内部 ----------
    def _build(self, tip):
        import ctypes
        import ctypes.wintypes as wt
        self.ct = ctypes
        self.wt = wt
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.shell = ctypes.WinDLL("shell32", use_last_error=True)

        u32 = self.u32
        u32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
        u32.GetAncestor.restype = wt.HWND
        u32.SendMessageW.argtypes = [wt.HWND, ctypes.c_uint,
                                     wt.WPARAM, wt.LPARAM]
        u32.SendMessageW.restype = wt.LPARAM
        u32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
        u32.LoadIconW.restype = wt.HANDLE
        u32.CreatePopupMenu.restype = wt.HANDLE
        u32.AppendMenuW.argtypes = [wt.HANDLE, ctypes.c_uint,
                                    ctypes.c_size_t, wt.LPCWSTR]
        u32.DestroyMenu.argtypes = [wt.HANDLE]
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
        u32.TrackPopupMenu.argtypes = [wt.HANDLE, ctypes.c_uint, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wt.HWND,
                                       ctypes.c_void_p]
        u32.TrackPopupMenu.restype = ctypes.c_int
        u32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint,
                                     wt.WPARAM, wt.LPARAM]

        # 图标三级取用，全部取不到才退回系统通用图标：
        #   1) 主窗口 WM_GETICON（窗口设过图标时最省事）
        #   2) 直接从 basalt.ico 读 32px（主窗口没设上时托盘仍是我们的 logo）
        #   3) IDI_APPLICATION —— 兜底，表现为一个通用图标（用户反馈的"后台没 logo"）
        main = u32.GetAncestor(self.root.winfo_id(), 2)
        self._main_hwnd = main
        WM_GETICON, ICON_SMALL2, ICON_SMALL, ICON_BIG = 0x007F, 2, 0, 1
        hicon = 0
        for kind in (ICON_SMALL2, ICON_SMALL, ICON_BIG):
            h = u32.SendMessageW(main, WM_GETICON, kind, 0)
            if h:
                hicon = h
                break
        if not hicon:
            try:
                base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
                ico = os.path.join(base, "basalt.ico")
                if os.path.isfile(ico):
                    u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                                               ctypes.c_int, ctypes.c_int, wt.UINT]
                    u32.LoadImageW.restype = wt.HANDLE
                    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x0010
                    hicon = u32.LoadImageW(None, ico, IMAGE_ICON, 32, 32, LR_LOADFROMFILE) or 0
            except Exception:
                hicon = 0
        if not hicon:
            hicon = u32.LoadIconW(None, ctypes.cast(32512, wt.LPCWSTR))
        self._hicon = hicon

        class NOTIFYICONDATA(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND),
                        ("uID", ctypes.c_uint), ("uFlags", ctypes.c_uint),
                        ("uCallbackMessage", ctypes.c_uint),
                        ("hIcon", wt.HANDLE), ("szTip", wt.WCHAR * 128),
                        ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                        ("szInfo", wt.WCHAR * 256),
                        ("uTimeoutOrVersion", ctypes.c_uint),
                        ("szInfoTitle", wt.WCHAR * 64),
                        ("dwInfoFlags", wt.DWORD)]

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wt.HINSTANCE), ("hIcon", wt.HANDLE),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HANDLE),
                        ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]

        WC = ctypes.WINFUNCTYPE(wt.LPARAM, wt.HWND, ctypes.c_uint,
                                wt.WPARAM, wt.LPARAM)
        u32.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint,
                                       wt.WPARAM, wt.LPARAM]
        u32.DefWindowProcW.restype = wt.LPARAM
        u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
        u32.RegisterClassW.restype = wt.ATOM
        u32.CreateWindowExW.argtypes = [
            wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
            wt.HINSTANCE, ctypes.c_void_p]
        u32.CreateWindowExW.restype = wt.HWND
        u32.DestroyWindow.argtypes = [wt.HWND]

        _self = self

        def proc(hwnd, msg, wp, lp):
            if msg == _self.WM_TRAY:
                ev = lp & 0xFFFF
                if ev in (_self.WM_LBUTTONUP, _self.WM_LBUTTONDBLCLK):
                    _self._safe(_self.on_show)
                elif ev == _self.WM_RBUTTONUP:
                    _self._popup(hwnd)
                return 0
            return u32.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WC(proc)         # 必须留引用，否则被 GC 后回调失效

        clsname = "BasaltTrayWnd_%d" % os.getpid()
        wc = WNDCLASS()
        wc.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p)
        wc.hInstance = self.k32.GetModuleHandleW(None)
        wc.lpszClassName = clsname
        u32.RegisterClassW(ctypes.byref(wc))
        # 隐藏宿主窗口：没有它就没有消息循环去接托盘回调
        self._hwnd = u32.CreateWindowExW(0, clsname, "basalt-tray", 0,
                                         0, 0, 0, 0, 0, 0,
                                         wc.hInstance, None)
        if not self._hwnd:
            raise RuntimeError("CreateWindowEx failed")

        nid = NOTIFYICONDATA()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = (self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP)
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = hicon
        nid.szTip = (tip or "Basalt Launcher")[:127]
        self._nid = nid
        self.shell.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid))
        self._added = True

    def _safe(self, fn):
        try:
            fn()
        except Exception:
            pass

    def _popup(self, hwnd):
        u32 = self.u32
        wt = self.wt
        ct = self.ct
        u32.PostMessageW(hwnd, 0x0000, 0, 0)      # WM_NULL：让菜单能正常关掉
        menu = u32.CreatePopupMenu()
        u32.AppendMenuW(menu, 0, self.ID_SHOW, self._menu_show)
        u32.AppendMenuW(menu, 0x00000800, 0, None)   # MF_SEPARATOR
        u32.AppendMenuW(menu, 0, self.ID_QUIT, self._menu_quit)
        pt = wt.POINT()
        u32.GetCursorPos(ct.byref(pt))
        u32.SetForegroundWindow(hwnd)
        cmd = u32.TrackPopupMenu(menu, self.TPM_LEFTALIGN | self.TPM_RETURNCMD,
                                 pt.x, pt.y, 0, hwnd, None)
        u32.DestroyMenu(menu)
        if cmd == self.ID_SHOW:
            self._safe(self.on_show)
        elif cmd == self.ID_QUIT:
            self._safe(self.on_quit)

    # ---------- 对外 ----------
    def set_tip(self, tip):
        self.tip = tip
        if not self.ok:
            return
        try:
            self._nid.szTip = (tip or "Basalt Launcher")[:127]
            self.shell.Shell_NotifyIconW(self.NIM_MODIFY,
                                         self.ct.byref(self._nid))
        except Exception:
            pass

    def remove(self):
        """从托盘移除。退出时必须调用，否则图标会残留到鼠标划过为止。"""
        if not self.ok or not self._added:
            return
        try:
            self.shell.Shell_NotifyIconW(self.NIM_DELETE,
                                         self.ct.byref(self._nid))
        except Exception:
            pass
        self._added = False
        try:
            if self._hwnd:
                self.u32.DestroyWindow(self._hwnd)
                self._hwnd = None
        except Exception:
            pass


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self, root, up: Upstream, tab=None, settings=None, sources=None):
        self.root = root
        # 缩放：字体（pt → px 由 tk scaling 决定）与几何（P() = v × S）必须同比例，
        # 否则高 DPI 屏上会出现"框变大、字不涨"，字显得小 —— 16 寸 2K 屏上最明显。
        # apply_ui_scale 统一按"窗口所在显示器的 DPI × 用户倍数"同时设置两者：
        # scaling = dpi/72、S = dpi/96 时，13px 设计字号正好画成 13×S 物理像素。
        # （旧实现把 scaling 钉死在 96/72，字号物理像素不随 DPI 变。）
        try:
            apply_ui_scale(root, (settings or {}).get("ui_scale") or 1.0)
        except Exception:
            try:
                root.tk.call("tk", "scaling", 96.0 / 72.0)
            except Exception:
                pass
        self.up = up
        self.M = None
        self.logs = []
        self.log_filter = "all"
        self.q = queue.Queue()
        self.lq = queue.Queue()
        self.mq = queue.Queue()
        self.dq = queue.Queue()
        self.sq = queue.Queue()          # /v1/status 与 /health
        self.hwq = queue.Queue()         # 本机硬件采样（不依赖引擎）
        self.hw_live = None              # {"data":…, "hist":[…]}
        self.lbq = queue.Queue()         # 模型库抓取结果
        # 后台线程 → UI 线程的通用回调队列（见 _ui / _drain_ui）
        self._uiq = queue.Queue()
        self.S_status = None
        self.S_health = None
        self.P_data = None
        self.stop = threading.Event()
        # 换连接目标时唤醒所有正在退避的轮询线程（见 _wait）
        self._retry = threading.Event()
        self.tab = tab if tab in TAB_KEYS_ALL else "ov"
        self.last_draw = 0
        self.connected = False
        # 是否曾经连上过引擎。没连上过就不主动发轮询请求 —— 对着关着的端口
        # 发请求在 Windows 上每次要等 1.5 s，会连带拖住界面响应。
        self._ever_connected = False
        # 两条 SSE 流的句柄：换连接目标时要主动关掉它们（见 apply_upstream）
        self._state_resp = None
        self._log_resp = None
        self.svc_idle = True
        self.ui = None

        # 右下角托盘图标（懒建：只在用户真的选「保留后台」时才建）
        self._tray = None
        self._tray_hidden_tops = []
        self._tray_tipped = False

        # 启动器自更新：最近一次检查结果、检查时刻、下载任务状态（见 _lupd_* / _upd_*）
        self._lupd = None            # {"state","latest","local","release"} 或 None
        self._lupd_skip_reset = False   # 手动检查后，即使版本在「忽略」清单里也要报出来
        self._lupd_at = 0.0          # 检查时刻（缓存 24h；手动「检查更新」强制刷新）
        self._lupd_busy = False
        self._upd_dl = None          # 当前下载任务：{"ver":…, "pct":…, "new_exe":…, "err":…, "run":bool}
        self._upd_dlg = None         # 更新对话框（Toplevel；非模态，可边下边关）
        self._upd_stat = None        # 设置页状态文字（Label）
        self._upd_dl_btn = None      # 设置页「下载并更新」按钮（仅在可下时建）
        # 待写入配置的更新相关字段：延迟合并写一次，避免下载/刷新期间每个小变化都整份重写配置文件
        self._upd_pending_patch = {}
        self._upd_pending_at = 0.0

        # 让主窗口在任务栏里占一个按钮。连接设置是 Toplevel，它一出现，
        # Windows 就可能把任务栏按钮归并到对话框上；主窗口再最小化，用户在
        # 任务栏里就找不到自己的窗口了（"保留后台"看起来像关掉了）。
        try:
            taskbar_show(root)
        except Exception:
            pass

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
        self.cfg_path = _CFG_PATH or CFG_LOCAL
        # 按配置应用主题（首次构建界面之前生效）。
        # 必须在 self.settings 赋值之后 —— 之前写在它前面，self.settings 还不存在，
        # 异常被 except 吞掉，保存的暗色主题在启动时永远不生效。
        try:
            self._apply_theme(self._theme())
        except Exception:
            pass
        self.slots = clamp_slots(settings.get("slots"))
        # 滑块上"待应用"的值：用户拖动只改它，点「应用」才写进 self.slots
        self.slots_pending = self.slots
        self.custom_models = [str(m) for m in (settings.get("models") or []) if str(m).strip()]
        self.switching = None          # 正在切换的模型 ID
        self.bench_last = _CFG.get("bench") or settings.get("bench")

        # 引擎进程（可选）：配置了 engine_cmd 才会出现启停按钮
        self.engine_cmd = str(settings.get("engine_cmd") or "").strip()
        self.engine_cwd = str(settings.get("engine_cwd") or "").strip()
        self.engine_stop_cmd = str(settings.get("engine_stop_cmd") or "").strip()
        self.engine_config = str(settings.get("engine_config") or "").strip()
        self.models_dir = str(settings.get("models_dir") or "").strip()
        # 新用户开箱：没有任何引擎配置时先走一遍自动发现（只读目录名，不扫盘）。
        # 找到就写进启动器自己的配置，引擎页/自检/模型库立刻有东西可用；
        # 不碰引擎目录里的任何文件。找不到也不打扰，留给引擎页的「自动查找」。
        self._auto_found = None
        if not (self.engine_cwd or self.engine_config or self.models_dir):
            try:
                _auto = auto_discover_engine()
                if _auto:
                    self._auto_found = _auto
                    if _auto.get("cwd"):
                        self.engine_cwd = _auto["cwd"]
                    if _auto.get("config"):
                        self.engine_config = _auto["config"]
                    if _auto.get("models_dir"):
                        self.models_dir = _auto["models_dir"]
                    self._save({"engine_cwd": self.engine_cwd,
                                "engine_config": self.engine_config,
                                "models_dir": self.models_dir})
            except Exception:
                self._auto_found = None
        # 守护脚本（自动拉起引擎的那个）：不停掉它，引擎会被旧参数拉回去
        self.watchdog_stop_cmd = str(settings.get("watchdog_stop_cmd") or "").strip()
        self.watchdog_start_cmd = str(settings.get("watchdog_start_cmd") or "").strip()
        self.engine_proc = None
        self.engine_tree = False     # Windows 下经 shell 启动（.bat/.cmd）时为 True
        # 用户是否主动要求停止（engine_stop 置位、engine_start 清除）。
        # 「进程退出了」这件事有两条路径会观察到：_engine_reader 的 p.wait()
        # 和 engine_stop 里 reap 线程的 p.wait()。两者返回顺序不定，
        # 用这个独立标志判「是不是被停的」，不去读 engine_state 的瞬时值。
        self.engine_stop_req = threading.Event()
        # 重启途中（停净到再起之间那 1~2 秒空窗）：状态机会短暂落到 idle，
        # 靠这个标志让顶栏/提示条/按钮继续按"正在重启"显示，不说"已停止"。
        self._restarting = False
        # idle / starting / running / ready / stopping / failed
        self.engine_state = "idle"
        self.engine_started_at = 0.0  # 本次启动的起始时间，用于「启动中 12s」秒表
        self.engine_ready_s = 0.0     # 上次启动到就绪用了多久
        self._ready_at = 0.0          # 就绪落地时刻（按钮宽限期用）
        self.engine_last_cmd = ""     # 最近一次实际执行的启动命令（已遮 api-key）
        self._eng_last_err = ""       # 上次启动失败的可见原因（状态卡显示用）
        self._cfg_override = None     # 切换模型时临时指向「单模型配置」
        self.eng_exe = ""             # 引擎二进制路径，eng_detect() 填入
        self.eng_engine_dir = ""      # 引擎根目录（含 bin\ 与 .venv\）
        self.eng_cfg = None           # 读到的 basalt_config.json
        self.eng_cfg_path = None
        self.eng_cfg_err = ""
        self.eng_files = []           # 扫描到的 .basalt 文件
        self.eng_port_info = None     # 按端口探测到的引擎进程
        # 能不能管到引擎：以地址为准（见 _mode_is_local 的说明）
        self.local = _mode_is_local(settings.get("upstream") or "",
                                    self.engine_cmd, self.engine_config)
        # 逻辑页（构建单元）：本机含引擎页
        self.tab_keys = TAB_KEYS_ALL if self.local else TAB_KEYS
        # 一级入口（侧栏）：9 个，客户端模式少引擎
        self.nav_keys = NAV_KEYS if self.local else NAV_KEYS_CLIENT
        # 当前所在主键（初值）与子段标签（主键下的二级切页，如「模型」下的 本机/模型库）
        self.nav_key = tab if tab in self.nav_keys else "ov"
        self.sub_tab = None

        # 模型库
        self.lib_rows = []
        self.lib_local = []          # 本机已装（体检结果）
        self.lib_merged = []         # 文档清单 + 本机已装 合并后的表
        self.lib_hot = []            # 社区榜单条目（已探测文件大小）
        self.lib_at = 0
        self.lib_fetching = False
        self.lib_hot_at = 0
        self.lib_hot_busy = False
        self.lib_hot_error = ""
        self.lib_filter = None       # None / "installed" / "community"
        self.lib_pulling = False
        self.lib_dl_stop = None      # 当前下载的停止事件
        self.lib_dl_name = ""
        self.lib_dl_cancel = False   # 旧字段：取消标记（现在由 lib_dl_ctx["cancel"] 承担）
        self.lib_dl_ctx = None       # 当前/暂停中的下载上下文：repo/name/url/fit/dest/total/stop/cancel/seq
        self.lib_dl_seq = 0          # 下载序号：每次「开始/继续」+1，界面只认当前序号的消息
        self.lib_dl_phase = "idle"   # idle / listing / downloading / pausing / pausing_cancel / paused
        self.lib_dl_pct = 0
        self.lib_dl_have = 0
        self.lib_dl_total = 0
        self.lib_dl_t0 = 0.0
        self.lib_dl_t0h = 0
        self._lib_dl_draw_t = 0.0
        self._lib_dl_last_put = 0.0
        self._lib_dl_done_pending = False   # 下载线程已报完成，等 pulldone 收尾
        self._lib_rf_err = {}        # repo -> {"err": 原因, "at": 时刻, "n": 包数/None}（后台体积查询结果）
        self.lib_dl_done = set()     # 已下载完成的文件（避免重复下载同名文件）
        self._lib_pending_add = ""   # 刚下载完、等本机重扫回来再写进引擎配置的文件路径
        self._lib_just_done = ""     # 刚下载完成的文件名（合并表里给它挂「刚下载」标记）

        # 文档
        self.docs_results = []
        self.docs_text = ""
        self.docs_default_done = False

        # 工具
        self.tool_out = ""

        root.title(tr("app.title") + " " + APP_VERSION)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        # 可用区域（去掉任务栏）。取不到就退回整屏。
        wa = work_area()
        ax, ay, aw, ah = wa if wa else (0, 0, sw, sh)
        # geometry 给的是客户区尺寸，外框还要加标题栏与边框；按可用区域算高度时
        # 必须把这截留出来，否则窗口底边（含标题栏）会掉到屏幕外。
        chrome = int(38 * S)
        # 默认宽度按"侧栏 216 + 内容区 900"给足，否则模型库这类表格页右侧会被裁。
        # 下限 1000 而不是 880：实测把窗口缩到 880 时，模型库筛选分段、推理强度
        # 分段、占用预估的 kv 分段、设置页的界面缩放分段和两个按钮都被挤到画布
        # 外（文字整段裁掉）；1000 起全部完整。
        w = int(min(1220 * S, max(1000 * S, aw - 60 * S)))
        w = min(w, aw)
        h = int(min(780 * S, max(520 * S, ah - chrome - 40 * S)))
        h = min(h, max(200, ah - chrome))
        root.geometry(f"{w}x{h}+{ax + max(0, (aw - w) // 2)}"
                      f"+{ay + max(0, (ah - chrome - h) // 2)}")
        # 最小尺寸不能超过可用区域：150% 缩放下 P(600)=900 比 768 的屏幕还高，
        # 窗口永远放不下，用户只能看到半截。
        root.minsize(min(P(1000), aw), min(P(600), max(200, ah - chrome)))
        root.configure(bg=C.BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build()

        threading.Thread(target=self._state_reader, daemon=True).start()
        # 硬件静态信息（nvidia-smi / 注册表）在后台先探一次并缓存住。
        # 绘制硬件页时只读缓存，否则首次进那一页要等 nvidia-smi 返回。
        threading.Thread(target=lambda: local_hw_static(), daemon=True).start()
        threading.Thread(target=self._log_reader, daemon=True).start()
        threading.Thread(target=self._mon_loop, daemon=True).start()
        threading.Thread(target=self._svc_loop, daemon=True).start()
        threading.Thread(target=self._hw_loop, daemon=True).start()
        self.root.after(120, self._pump)
        self.root.after(1000, self._watchdog)
        # 启动器自更新：启动后 2 秒在后台查一次 GitHub Releases（不阻塞界面）。
        # 上一轮已经下好新版本的话，顶栏直接显示「已就绪」提示，不用再查。
        try:
            if self._upd_pending_ok():
                self._lupd = {"state": "outdated", "latest": self.settings.get("pending_version"),
                              "local": APP_VERSION, "release": None}
                self._lupd_at = time.time()
                try:
                    self._upd_refresh_btn()
                except Exception:
                    pass
            self.root.after(2000, self._lupd_startup)
        except Exception:
            pass

    # ---------- 构建 / 重建（切换语言时整体重建） ----------
    def build(self):
        # 每次重建都按「当前显示器 DPI × 用户倍数」重算 S 与 tk scaling：
        # 窗口被拖到另一块屏（比如 16 寸 2K）后重建一次就适配到那块屏，
        # 不必重启程序。apply_ui_scale 内部只读 GetDpiForWindow，开销极小。
        try:
            apply_ui_scale(self.root, self.settings.get("ui_scale") or 1.0)
        except Exception:
            pass
        if self.ui is not None:
            self.ui.destroy()
        self.ui = tk.Frame(self.root, bg=C.BG)
        self.ui.pack(fill="both", expand=True)
        # 语言切了/整体重建后，模型页的控件引用全是新对象，签名也得作废
        self._models_sig = None
        self._models_hint_txt = None
        self._models_dirty = True
        self._style()
        self._topbar()
        self._shell()
        self._pages()
        # 全局滚轮分发（窗口级只绑一次；之后 build() 重建控件树不再重绑，避免同一事件被处理多次）
        if not getattr(self, "_wheel_bound", False):
            self.root.bind_all("<MouseWheel>", self._on_any_wheel)
            self._wheel_bound = True
        # 启动时显示：记忆的主键 + 子段（self.tab 是逻辑页 key）
        self.show(self.tab if self.tab in self.tab_keys else "ov")
        # 重建后把缓存的文本放回去
        self._restore_texts()
        # 其余页面在空闲时逐页预建。切页本身已经降到 8ms，但**第一次**进
        # 某页仍要现建控件：实测服务页 1.1 秒、工具页 1.05 秒、引擎页 0.6 秒。
        # 用 after_idle 逐页建，主界面先出、每建完一页让出一次事件循环，
        # 用户点得比预建快也不会卡（没建好的页当场建）。
        self._prebuild_rest()
        # 没有首次设置向导：知道 Basalt 才会来找启动器，先问"本机还是远程"是多余的。
        # 装引擎在「引擎」页的「引擎版本」卡里一键完成，连远端在顶栏「连接」里填。

    def _prebuild_rest(self):
        """空闲时把其余页面的**控件**建好（不切换、不绘制）。

        只建控件就能消掉首次进页的构建成本（建模页 42 ms、引擎页 46 ms）。
        早先的版本还会顺便把每页切过去预绘一次，那是错的：13 个页面
        place 在同一位置，每多建好一页，Tk 就要把所有已 place 的重叠子控件
        重排一遍（实测建到 tools 时单次布局 347 ms），累计两秒多，正好
        卡在窗口刚出现那一刻 —— 用户看到的就是"打开了但点不动"。

        绘制成本改由各页首次进入时承担：ov 134 ms、hw 59 ms，秒开级别。
        """
        pending = [k for k in self.tab_keys
                   if k not in self._built_pages and k != self.tab]

        def step(i=0):
            if i >= len(pending) or self.stop.is_set():
                return
            key = pending[i]
            try:
                if key not in self._built_pages:
                    self._ensure_page(key)
                    # 建完后立刻让 Tk 把新控件的几何算完。不在这里算，Tk 会
                    # 把这一批攒到最后一次性布局，实测攒成单次 1016 ms 的长
                    # 阻塞，正好压在窗口刚出现的时刻。逐个结算后最大阻塞
                    # 403 ms，且切页仍是毫秒级。
                    self.root.update_idletasks()
            except Exception:
                pass          # 预建失败不该影响主流程，进页时会再试
            self.root.after(40, step, i + 1)

        self.root.after(400, step)

    def _shell(self):
        """macOS 设置.app 式双栏：左侧固定分组导航，右侧内容区。"""
        self.shell = tk.Frame(self.ui, bg=C.BG)
        self.shell.pack(fill="both", expand=True)

        nav_w = 190
        nav = tk.Frame(self.shell, bg=mix(C.BG, C.SEP, 0.35), width=P(nav_w))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)

        # 右栏分上下：子页分段器（subbar）+ 内容区。子页条只对多段主键显示。
        self.main = tk.Frame(self.shell, bg=C.BG)
        self.main.pack(side="left", fill="both", expand=True)
        self.subbar = tk.Frame(self.main, bg=C.BG)
        self._subbar_key = None
        self._subbar_sig = None
        self.content = tk.Frame(self.main, bg=C.BG)
        self.content.pack(fill="both", expand=True)

        self.nav_items = {}
        for gi, (label_key, keys) in enumerate(NAV_GROUPS if self.local else NAV_GROUPS_CLIENT):
            keys = tuple(k for k in keys if k in self.nav_keys)
            if not keys:
                continue
            # 客户端模式下这一组只剩「模型」，叫「引擎与模型」会让人以为
            # 能在这里启停引擎。按实际内容改名。
            if label_key == "nav.engine" and not self.local:
                label_key = "nav.modelsOnly"
            head = tk.Frame(nav, bg=mix(C.BG, C.SEP, 0.35))
            head.pack(fill="x", pady=(P(G.S4 if gi == 0 else G.S5), P(G.S2)))
            tk.Label(head, text=tr(label_key), bg=head.cget("bg"), fg=C.TEXT3,
                     font=F(12, "bold"), anchor="w").pack(fill="x", padx=P(G.PAGE))
            for key in keys:
                item = NavItem(nav, key, nav_title(key),
                               key == self.nav_key, self.show, nav_w - 2 * G.S2)
                item.pack(fill="x", padx=P(G.S2), pady=1)
                self.nav_items[key] = item

        # 侧栏底部：语言 / 主题快捷开关（参考对方侧栏的 q-locale / q-theme 下拉）。
        self._nav_footer(nav)

    def _nav_footer(self, nav):
        """侧栏底部快捷区：语言在左、主题在右，两枚分段胶囊并排一行。

        1.1.6 时竖着排两行满宽胶囊，在小窗口里和导航项挤在一起，且语言在顶栏
        还有一个按钮，同功能重复。现在：顶栏语言按钮已撤，这一行是语言的唯一
        快捷入口；两枚胶囊并排并各自按内容宽度收窄，不再拉伸占满整栏。
        状态与「设置」页里的同一项共用（LANG / settings['theme']）。
        """
        foot = tk.Frame(nav, bg=mix(C.BG, C.SEP, 0.35))
        foot.pack(side="bottom", fill="x", pady=(P(G.S2), P(G.S3)), padx=P(G.S2))
        theme = self._theme()
        # 三段小按钮：中/EN | 浅/深 —— 语言与主题各自独立分段（首段要能同时选中，
        # 所以不能用一个 Seg 装两种维度）。“浅/深”用图标化的单字+色点更省位：
        # 这里直接短词，两枚并排一行仍放得下 190 宽的侧栏。
        row = tk.Frame(foot, bg=foot.cget("bg"))
        row.pack(fill="x")
        self.nav_lang = Seg(row, [("zh", "中文"), ("en", "EN")],
                            value=("en" if LANG == "en" else "zh"),
                            cmd=lambda k: self.set_lang(k), h=28, padx=8, font=F(12))
        self.nav_lang.pack(side="left")
        self.nav_theme = Seg(row, [("light", "浅色" if LANG == "zh" else "Light"),
                                   ("dark", "深色" if LANG == "zh" else "Dark")],
                             value=("dark" if theme == "dark" else "light"),
                             cmd=lambda k: self._set_theme(k), h=28, padx=8, font=F(12))
        self.nav_theme.pack(side="right")

    def _sync_nav(self):
        for key, item in getattr(self, "nav_items", {}).items():
            # hover 状态可能与画出来的不一致（切页时被清掉过），
            # 强制重画一次，保证视觉与 self.hover 同步。
            item.hover = False
            item.set_selected(key == self.nav_key)
            item._draw()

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
                # 走同一个渲染函数。之前这里是裸 insert，切走再切回来
                # 文档会从"渲染过的"变回"一整坨 markdown 源码"。
                self._docs_render(w, self.docs_text)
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
            elif self._alive(w):
                # 没查过任何端点。切回来时不要把提示语弄丢（重新建页面时
                # 提示是插进去的，切页恢复时若不补，框会变成一片空白）。
                self._tool_set(tr("tools.endpointHint"))

    def _save(self, patch):
        """把改动写回配置文件（原子写入）。

        目标文件优先用"本次真正读到的那份"；本次没读到任何文件时，
        写成 CFG_LOCAL（程序目录），而不是 ~/.basalt-launcher.json ——
        后者往往是旧的残缺文件，一份 {theme,lang} 会把 engine_cwd 等冲掉。
        """
        global _CFG
        if not self.cfg_path:
            self.cfg_path = CFG_LOCAL
        cfg = dict(_CFG)
        cfg.update(patch)
        ok = save_cfg(cfg, self.cfg_path)
        return ok

    def _save_old_unused(self, patch):
        """旧实现保留备查。

        关键：写回的是"本次启动时真正读到的那份配置"，不是在用的默认值。
        曾经出现过这样的事故 —— exe 先从 ~/.basalt-launcher.json 读到
        {"slots":3}，用户一切页就 _save({"lang":...})，save_cfg 用
        dict(_CFG) 拼出 {"slots":3,"lang":"zh"} 覆盖回去，仓库里那份真正的
        配置（api_key、engine_cwd…）被抹掉，界面从此恒报"无法连接"。
        """
        cfg = dict(_CFG)
        cfg.update(patch)
        ok = save_cfg(cfg, self.cfg_path)
        self.cfg_path = _CFG_PATH or self.cfg_path
        return ok

    def _goto_service(self):
        """「连接」入口的唯一动作：跳到服务页（接入指南在那里），并滚到那张卡。"""
        # 客户端模式侧栏没有「引擎」，但服务页始终在（NAV_KEYS_CLIENT 含 svc）
        self.show("svc")
        self.root.after(80, self._goto_service_scroll)

    def _goto_service_scroll(self):
        """把服务页滚到「接入指南」卡片，并把焦点放进引擎地址框。"""
        try:
            cv = getattr(self, "cv_svc", None)
            box = getattr(self, "svc_connect_box", None)
            e = getattr(self, "svc_url_entry", None)
            if cv is not None and box is not None and box.winfo_exists():
                self.root.update_idletasks()
                bbox = cv.bbox("all")
                if bbox and bbox[3] > 0:
                    # 卡片在画布坐标系里的 top（box 是 inner 的直接子控件）
                    _inner, _win = self._scroll_frames.get(cv, (None, None))
                    top = box.winfo_rooty() - cv.winfo_rooty() + cv.canvasy(0)
                    cv.yview_moveto(max(0.0, (top - P(12)) / float(bbox[3])))
                if e is not None and e.winfo_exists():
                    e.focus_set()
                    e.icursor("end")
            if e is not None and e.winfo_exists():
                e.focus_set()
        except Exception:
            pass

    def set_lang(self, lang):
        global LANG
        if lang == LANG:
            return
        LANG = lang
        self.settings["lang"] = lang
        self._save({"lang": lang})
        self.root.title(tr("app.title") + " " + APP_VERSION)
        # 托盘图标的提示与右键菜单是 Windows 原生控件，不走 Tk 的文案重建，
        # 必须单独刷一次，否则切成英文后托盘里还是中文。
        try:
            if self._tray is not None:
                tip = "%s %s" % (tr("app.title"), APP_VERSION)
                self._tray.set_menu_text(tr("tray.show"), tr("tray.quit"))
                self._tray.set_tip(tip)
        except Exception:
            pass
        self.build()

    def apply_upstream(self, url, key):
        """换连接目标并**立刻生效**（「连接」对话框保存时调用，UI 线程）。

        为什么不需要重启程序：所有轮询线程每轮都现读 self.up，换掉这个对象
        下一轮就打到新地址；界面侧只要把属于旧引擎的读数清掉、身份变了就
        重建导航即可。旧实现只写配置 + 弹一句"重启后完全生效"，用户改完地址
        看不到任何变化，会以为这个框根本没用。

        身份（本机 / 客户端）决定侧栏有没有「引擎」页：本机地址才谈得上启停
        进程，远程机器只能用它的 HTTP 接口。身份变了必须 build()，没变就只
        重绘 + 刷设置页，避免无谓地销毁重建全部控件。
        """
        url = (url or "").strip().rstrip("/")
        old_local = self.local
        same = (url == (self.up.base or "") and key == (self.up.key or ""))
        # 先掐断旧连接：SSE 流是长连接，光换 self.up 对象不会让正在读的那条
        # 流停下来（它手里握着旧 opener）。不主动关，旧引擎的帧会继续灌进
        # self.q，概览于是挂着旧模型名而顶栏写着新地址。
        for _r in (getattr(self, "_state_resp", None), getattr(self, "_log_resp", None)):
            try:
                if _r is not None:
                    _r.close()
            except Exception:
                pass
        self._state_resp = None
        self._log_resp = None
        # 唤醒所有正在退避等待的轮询线程，让它们立刻打到新地址
        self._retry.set()
        self.up = Upstream(url, key)
        self.settings["upstream"] = url
        self.settings["api_key"] = key
        # 身份重算：与 __init__ 同一套判据，避免两处漂移
        self.local = _mode_is_local(url, self.engine_cmd, self.engine_config)
        self.tab_keys = TAB_KEYS_ALL if self.local else TAB_KEYS
        self.nav_keys = NAV_KEYS if self.local else NAV_KEYS_CLIENT
        # 旧引擎的一切读数都作废：状态快照、请求记录、端口探测缓存、
        # "曾经连上过"的退避标志。不清的话新地址还没连上，界面就已经挂着
        # 上一台机器的模型名和今日统计。
        self._ever_connected = False
        self._off_at = 0
        self._port_pid_cache = None
        self.mon = []
        self.mon_cap = 0
        self.mon_sel = None
        self.mon_detail = None
        self.mon_sig = None
        self._models_sig = None
        for _q in (self.mq, self.dq):
            try:
                while True:
                    _q.get_nowait()
            except Exception:
                pass
        # 换目标不等于停引擎：本机那个进程可能还活着，交给用户自己在引擎页处置。
        # 但状态机里"上一轮启动/停止"的中间态必须落回 idle，否则按钮会一直灰着。
        if self.engine_state in ("starting", "stopping"):
            self.engine_state = "idle"
        self._eng_paint_offline()
        if self.local != old_local or self.nav_key not in self.nav_keys:
            self.build()
        else:
            self._refresh_set()
            try:
                self.redraw(force=True)
            except Exception:
                pass
        self._toast(tr("conn.same") if same else tr("conn.applied", u=url), 2600)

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
                    lightcolor=C.SEP, darkcolor=C.SEP, padding=(P(5), P(8)))
        # 横向内边距给 5 不是 8：像素实测（_dbg_reqhead.py）表头文字左右各占
        # 约 13px，其中 10px 是这里的 padding、3px 是边框加主题元素自带的。
        # 按 8 给的时候请求页九列要 793px 才装得下，卡片只有 761 —— 英文表头
        # Prompt / Cached / Output / Duration 会被裁掉最后一个字母。收到 5 之后
        # 九列只要 756，剩下的留给「路径」列拉伸。
        s.map("Treeview", background=[("selected", C.SEL)], foreground=[("selected", C.TEXT)])
        s.map("Treeview.Heading", background=[("active", C.CARD)])
        # 服务页接入指南里的引擎地址 / API key 输入框：扁平、浅色底、同字体，
        # 与设置页其余输入框一致。
        try:
            s.configure("Svc.TEntry", fieldbackground=C.FILL, background=C.FILL,
                        foreground=C.TEXT, insertcolor=C.TEXT, bordercolor=C.FILL,
                        lightcolor=C.FILL, darkcolor=C.FILL, relief="flat",
                        borderwidth=0, padding=(P(6), P(4)))
        except Exception:
            pass
        # 滚动条：clam 主题下滚动条的宽度是由 arrowsize 推出来的，
        # arrowsize=0 会让它退回最小值 —— 实测只有 4px，等于看不见。
        # 用户反馈"上下滑动的都没，下面的内容我怎么看到"就是这一条。
        # 现在：arrowsize 保留（但把箭头染成轨道色，视觉上不可见），
        # 宽度由 arrowsize 决定。滑块用比背景深两档的灰，
        # #C7C7CC 在 #F2F2F7 上对比度只有 1.35:1，远看还是一道白，
        # #A1A1A6 才够"一眼看到有一条竖线在右边"。
        for sb, orient in (("Vertical.TScrollbar", "vertical"),
                           ("Horizontal.TScrollbar", "horizontal")):
            s.configure(sb, background=C.SCROLL_THUMB, troughcolor=C.BG,
                        bordercolor=C.BG, arrowcolor=C.BG,
                        darkcolor=C.SCROLL_THUMB, lightcolor=C.SCROLL_THUMB,
                        arrowsize=15, width=15, relief="flat", gripcount=0,
                        borderwidth=0)
            s.map(sb, background=[("pressed", C.SCROLL_THUMB_H),
                                  ("active", C.SCROLL_THUMB_H)])
            # 关键：clam 默认 layout 里 thumb 上下各有一个 arrow 元素，
            # 即使 arrowcolor 染成背景色，那两块仍占住滑块两端、并把
            # "滑块本身"的可视段压短。实测截图上滑块看起来只有一点点高、
            # 和轨道分不开。把 layout 换成"只有 trough + thumb"，
            # 滑块的绘制面积就等于真正的可滚动比例。
            try:
                s.layout(sb, [
                    (f"{orient}.Scrollbar.trough", {"sticky": "nswe", "children": [
                        (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                    ]}),
                ])
            except tk.TclError:
                pass
        # 「空闲」变体：内容不足一屏时把滑块染成轨道色（见 _auto_scrollbar）。
        # layout 要单独再给一份 —— ttk 按样式名逐级回退，不会继承
        # "Vertical.TScrollbar" 那一套只有 trough+thumb 的排布。
        try:
            s.configure("Idle.Vertical.TScrollbar", background=C.BG,
                        troughcolor=C.BG, bordercolor=C.BG, arrowcolor=C.BG,
                        darkcolor=C.BG, lightcolor=C.BG, arrowsize=15, width=15,
                        relief="flat", gripcount=0, borderwidth=0)
            s.layout("Idle.Vertical.TScrollbar", [
                ("Vertical.Scrollbar.trough", {"sticky": "nswe", "children": [
                    ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                ]}),
            ])
        except tk.TclError:
            pass
        # 下拉框：引擎页「占用预估」用它。原来没配过样式，深色下是一个
        # 白底浅字的方块。readonly 状态下底色由 fieldbackground 决定。
        s.configure("TCombobox", fieldbackground=C.CARD, background=C.CARD,
                    foreground=C.TEXT, bordercolor=C.SEP2, lightcolor=C.SEP2,
                    darkcolor=C.SEP2, arrowcolor=C.TEXT2, arrowsize=14,
                    selectbackground=C.CARD, selectforeground=C.TEXT,
                    borderwidth=1, relief="flat", padding=(P(8), P(5)))
        s.map("TCombobox",
              fieldbackground=[("readonly", C.CARD), ("disabled", C.BG)],
              background=[("readonly", C.CARD), ("active", C.HOVER)],
              foreground=[("readonly", C.TEXT), ("disabled", C.TEXT3)],
              bordercolor=[("focus", C.BLUE), ("hover", C.SEP2)],
              arrowcolor=[("disabled", C.TEXT3)])
        # 下拉列表本身是一个独立的 Listbox，不吃 ttk 样式，得走 option 数据库。
        try:
            for pat, val in (("*TCombobox*Listbox.background", C.CARD),
                             ("*TCombobox*Listbox.foreground", C.TEXT),
                             ("*TCombobox*Listbox.selectBackground", C.SEL),
                             ("*TCombobox*Listbox.selectForeground", C.TEXT),
                             ("*TCombobox*Listbox.borderWidth", "0")):
                self.root.option_add(pat, val)
        except Exception:
            pass

    def btn(self, parent, text, cmd, kind="secondary"):
        return Btn(parent, text, cmd, kind=kind)

    def fld(self, parent, value, width, h=32, placeholder=None):
        """表单用的圆角输入框：field() 的固定尺寸变体。

        配置卡里每个字段都要标题在上、输入框在下，且同组的输入框高度 /
        宽度必须一致（1.1.6 的 field(pad=4) 让两段输入框高矮不同）。
        """
        box = self.field(parent, placeholder=placeholder, width=width, pad=6, h=h)
        if value is not None and str(value) != placeholder:
            box.entry.delete(0, "end")
            box.entry.insert(0, str(value))
        return box

    def field(self, parent, placeholder=None, width=None, pad=10, h=30):
        """圆角输入框：白底 + 发丝描边 + 原生 Entry。

        pad 可调小，用于表格里需要精确控制列宽的场合（RCard 默认 pad=16 会把
        Entry 撑到自然宽度，导致设了 width 也不生效）。
        h 默认 30（表格/表单里的标准行高，与 btn 的实际渲染高度一致）。
        需要与更高的按钮并排时才传更大的值。
        """
        box = RCard(parent, pad=pad, fill=C.CARD, radius=8, outline=C.SEP2)
        e = tk.Entry(box.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat", bd=0,
                     insertbackground=C.TEXT, highlightthickness=0, width=1)
        e.pack(fill="both", expand=True)
        if width:
            # 固定宽度 + 固定高度，并关掉几何传播：否则 grid 会按 Entry 的
            # 自然尺寸(width=1)把卡片压成 19×1，表格整行塌陷。
            #
            # 高度不能再写死 30 再减去 2*pad：调用方传 pad=10 时内腔只剩 10px，
            # 13 号字（约 20px）会被垂直裁掉一半 —— 实测「反分词」输入框里的
            # 占位文字只露出上半截。
            # 正确做法：卡片总高固定为 h，**压缩 pad** 让内腔至少 22px；
            # 不能反过来加高卡片，否则表格行高会被顶开。
            _pad = min(pad, max(0, (h - 22) // 2))
            inner_h = h - 2 * _pad
            box.configure(width=P(width), height=P(h))
            box.grid_propagate(False)
            box.grid_rowconfigure(0, minsize=P(inner_h))
            box.grid_columnconfigure(0, minsize=P(width - 2 * _pad))
            if _pad != pad:
                box.inner.grid_configure(padx=P(_pad), pady=P(_pad))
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
        _obar_bg = mix(C.CARD, C.ORANGE, 0.28 if C.CARD == "#2C2C2E" else 0.12)
        _obar_fg = mix(C.ORANGE, C.TEXT, 0.30 if C.CARD == "#2C2C2E" else 0.45)
        self.offline_bar = tk.Frame(self.ui, bg=_obar_bg, height=P(34))
        self.offline_lbl = tk.Label(
            self.offline_bar, text="", bg=_obar_bg,
            fg=_obar_fg, font=F(12), anchor="w", padx=P(G.PAGE))
        self.offline_lbl.pack(fill="both", expand=True, pady=P(G.S2))
        self.offline_bar.pack_propagate(False)
        self.offline_shown = False
        self._banner_key = ""      # 提示条上一次用的文案 key（变了才重写）

        self.dot = tk.Canvas(bar, width=P(10), height=P(10), bg=C.CARD, highlightthickness=0)
        self.dot.pack(side="left", padx=(P(G.PAGE), P(10)))
        self._dot("gray")
        tk.Label(bar, text="Basalt", bg=C.CARD, fg=C.TEXT, font=F(20, "bold")).pack(side="left")

        # 顶栏只留「连接」「原生控制台」两个入口；模型加载/引擎启停已移到各功能页，
        # 避免小窗口下按钮堆叠溢出（Apple HIG：顶栏保持轻量，操作就近放置）。
        # 语言切换从顶栏撤掉：侧栏底部已有「中文 / EN」分段控件，同一个功能出现在两处
        # 既重复又拥挤（用户截图指出的问题），只保留侧栏那一处。
        # 必须先 pack 右侧按钮再 pack expand 的状态文字：Tk 的 pack 按先后顺序分配空间，
        # 若 expand 的 stline 先占满，后 pack 的按钮会被挤出窗口外看不见。
        self.b_console = Btn(bar, tr("btn.console"), self.open_console, kind="secondary")
        self.b_console.pack(side="right", padx=(0, P(G.PAGE)))
        # 「连接」不在顶栏再开一个对话框：地址 / 密钥统一在「服务」页的接入指南里
        # 改（用户要求的「应该在服务中」）。顶栏这颗按钮只跳过去，不重复实现。
        self.b_conn = Btn(bar, tr("btn.conn"), self._goto_service, kind="secondary")
        self.b_conn.pack(side="right", padx=(0, P(G.S2)))
        # 启动器更新提示：平时不占位，发现新版才 pack 出来（primary 胶囊，最显眼）。
        # 点它打开更新对话框（更新内容 / 体积 / 下载并更新 / 稍后 / 忽略此版本）。
        # 位置固定在「连接」左边（先 pack 的在最右），下载进度/已就绪状态也复用这颗钮，
        # 不额外加控件。
        self.b_upd = Btn(bar, tr("top.upd", v="…"), self._upd_on_btn, kind="primary")
        self.b_upd.bind("<Enter>", lambda _e: self._upd_tip_show(), add="+")
        self.b_upd.bind("<Leave>", lambda _e: self._upd_tip_hide(), add="+")
        self._upd_btn_shown = False
        self._upd_tip = None
        self._upd_txt = None

        self.stline = tk.Label(bar, text=tr("top.connecting"), bg=C.CARD, fg=C.TEXT2, font=F(13),
                               anchor="w")
        self.stline.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)
        # 构建期间 / 重建（切语言、主题）时，如果有已经查到的更新状态，把提示按钮补回来
        self._upd_refresh_btn()

    def _dot(self, col):
        m = {"gray": C.GRAY, "on": C.GREEN, "warn": C.ORANGE, "err": C.RED}[col]
        self.dot.delete("all")
        self.dot.create_oval(0, 0, P(10), P(10), fill=m, outline="")

    # ---------- 启动器自更新：检查 / 提示 / 下载 / 重启替换（未发版改动） ----------
    # 流程：启动 2 秒后（或设置页手动点「检查更新」）后台查 GitHub Releases
    #   api.github.com/repos/YJLLLLLL/basalt-launcher/releases/latest
    # → 用 tag 与 APP_VERSION 比大小：有新版 → 顶栏出 primary 胶囊「发现新版本 vX」；
    # → 点开对话框看更新内容 / 体积 → 下载 basalt-launcher.exe 到本目录 *.new（校验 MZ 头）
    # → 「立即重启并更新」：拉起一段 PowerShell 等本进程退出 → 旧 exe 改名 .old →
    #   新 exe 换上去 → 重新启动。源码运行时无法自替换,只提示去发布页下载。

    def _upd_should_show(self, st=None):
        """是否该在顶栏显示更新提示。"""
        st = st or self._lupd
        if not st or st.get("state") != "outdated" or not st.get("latest"):
            return False
        # 注意：不能用 st["local"] == APP_VERSION 做保护 —— exe 自更新重启后，
        # APP_VERSION 才是新的，而配置里「上次检查结果」是旧版本查出来的
        # （local 是旧版本号）。真正的「过期缓存」由 _on_launcher_update 里
        # st["local"] != APP_VERSION 的检查把关（那是新查的结果）。
        if str(self.settings.get("skip_version") or "") == str(st.get("latest")):
            return False
        return True

    def _upd_refresh_btn(self):
        """按当前状态刷新顶栏更新胶囊：隐藏 / 发现新版 / 下载中 / 已就绪。"""
        b = getattr(self, "b_upd", None)
        if b is None or not App._alive(b):
            return
        want = False
        text, tip = "", ""
        dl = self._upd_dl or {}
        if dl.get("run"):
            st = self._lupd or {}
            v = str(dl.get("ver") or st.get("latest") or "")
            pct = int(dl.get("pct") or 0)
            text = tr("top.updDling", v=v, p=pct)
            tip = tr("top.updTip", v=v)
            want = True
        elif self._upd_should_show():
            st = self._lupd or {}
            v = str(st.get("latest") or "")
            if self._upd_ready_now():
                text = tr("top.updReady", v=v)
                tip = tr("top.updRestartTip", v=v)
            else:
                text = tr("top.upd", v=v)
                tip = tr("top.updTip", v=v)
            want = True
        if not want and dl.get("new_exe") and dl.get("ver") and dl.get("ver") == (self._lupd or {}).get("latest"):
            # 下载成功后发现「已被忽略/不该显示」：清掉下载标记，避免下次再弹出「已就绪」
            self._upd_dl = None
            self._upd_sync_dl_btn()
            if getattr(self, "_upd_dlg", None) is not None:
                self._upd_dlg_sync(self._lupd)
        try:
            if want:
                if text != getattr(self, "_upd_txt", None):
                    # 下载进度每几百毫秒变一次：文本真的变了才重排按钮宽度
                    self._upd_txt = text
                    b.set_text(text)
                if not self._upd_btn_shown:
                    b.pack(side="right", padx=(0, P(G.S2)), before=self.b_conn)
                    self._upd_btn_shown = True
                b._upd_tip_txt = tip
            elif self._upd_btn_shown:
                self._upd_tip_hide()
                b.pack_forget()
                self._upd_btn_shown = False
                self._upd_txt = None
        except Exception:
            pass

    def _upd_on_btn(self):
        """点击顶栏更新胶囊：
        下载中 → 只显示提示（不打断）；已下载就绪（frozen）→ 直接重启更新；
        否则打开更新对话框。"""
        dl = self._upd_dl or {}
        if dl.get("run"):
            return
        st = self._lupd or {}
        v = st.get("latest")
        if _is_frozen() and self._upd_ready_now():
            self._upd_restart_now()
            return
        self._upd_open_dialog()

    def _upd_tip_show(self):
        """鼠标停在顶栏更新胶囊上：在它下方浮一条说明。"""
        b = getattr(self, "b_upd", None)
        txt = getattr(b, "_upd_tip_txt", "") if b is not None else ""
        if not txt or not getattr(self, "_upd_btn_shown", False):
            return
        try:
            if self._upd_tip is not None and self._upd_tip.winfo_exists():
                self._upd_tip.destroy()
        except Exception:
            pass
        try:
            top = tk.Toplevel(self.root)
            top.withdraw()
            top.overrideredirect(True)
            top.configure(bg=C.CARD)
            tk.Frame(top, bg=C.CARD, highlightbackground=C.SEP2, highlightthickness=1).pack(fill="both", expand=True)
            lb = tk.Label(top, text=txt, bg=C.CARD, fg=C.TEXT, font=F(12))
            lb.pack(padx=P(10), pady=P(5))
            top.update_idletasks()
            tw, th = top.winfo_reqwidth(), top.winfo_reqheight()

            def _place():
                try:
                    if not top.winfo_exists() or not App._alive(b):
                        return
                    x = b.winfo_rootx() + (b.winfo_width() - tw) // 2
                    y = b.winfo_rooty() + b.winfo_height() + P(6)
                    x = max(0, min(x, self.root.winfo_screenwidth() - tw))
                    top.geometry("+%d+%d" % (x, y))
                    top.deiconify()
                    top.lift()
                except Exception:
                    pass

            self.root.after(380, _place)
            self._upd_tip = top
        except Exception:
            self._upd_tip = None

    def _upd_tip_hide(self):
        t = getattr(self, "_upd_tip", None)
        self._upd_tip = None
        if t is not None:
            try:
                t.destroy()
            except Exception:
                pass

    def _upd_ready_now(self):
        """当前版本的新 exe 是否已经就绪可换（这一轮下载好的，或上一轮存在配置里的）。"""
        st = self._lupd or {}
        v = str(st.get("latest") or "")
        if not v:
            return False
        dl = self._upd_dl or {}
        if dl.get("new_exe") and dl.get("ver") == v:
            try:
                if os.path.isfile(str(dl.get("new_exe"))):
                    return True
            except Exception:
                pass
        return self._upd_pending_ok() and str(self.settings.get("pending_version") or "") == v

    def _upd_pending_ok(self):
        """上一轮是否已经把新版本下载好（重启后可直接替换）。"""
        p = str(self.settings.get("pending_update") or "")
        v = str(self.settings.get("pending_version") or "")
        try:
            return bool(p and os.path.isfile(p) and v and _ver_tuple(v) > _ver_tuple(APP_VERSION))
        except Exception:
            return False

    def _upd_queue_save(self, patch, delay=2.0):
        """把一个/几个更新相关字段排进延迟合并写入（delay 秒内的多次变化合成一次写盘）。"""
        self._upd_pending_patch.update(patch)
        self._upd_pending_at = max(self._upd_pending_at, time.time() + delay)

    def _upd_flush_save(self):
        """立刻把排队的更新字段写回配置（退出 / 重启更新前必须调一次）。"""
        patch = getattr(self, "_upd_pending_patch", None) or {}
        if not patch:
            return
        self._upd_pending_patch = {}
        self._upd_pending_at = 0.0
        try:
            self._save(patch)
        except Exception:
            pass

    def _upd_clear_pending(self):
        """清掉「待替换」标记（正常退出 / 重启失败 / 文件已不在时用）。"""
        if self._upd_pending_ok() and getattr(self, "_upd_relaunching", False):
            return
        try:
            if self.settings.get("pending_update") or self.settings.get("pending_version"):
                self.settings["pending_update"] = ""
                self.settings["pending_version"] = ""
                self._upd_queue_save({"pending_update": "", "pending_version": ""}, delay=0.5)
        except Exception:
            pass

    def _lupd_startup(self):
        """启动后的第一次自动检查（2 秒后）。"""
        if self._lupd and self._upd_ready_now():
            # 已就绪（上一轮下好的或这轮重启前的）：只刷按钮，不查网络
            self._upd_refresh_btn()
            return
        if not self.settings.get("auto_check_update", True):
            return
        if self._lupd_busy:
            return
        self._lupd_check(manual=False)

    def _lupd_check(self, manual=False):
        """后台查最新版本。manual=True 时忽略缓存、并在失败时明确提示。

        结果经 self._ui 回主线程（_drain_ui 每 120ms 抽一次）。
        """
        if self._lupd_busy:
            if manual:
                self._upd_set_stat(tr("set.updChecking"), fg=C.TEXT2)
            return
        now = time.time()
        if not manual and self._lupd and now - self._lupd_at < _LAUNCHER_CHECK_TTL:
            self._upd_refresh_btn()
            self._upd_set_stat_from_state(self._lupd)
            return
        self._lupd_busy = True
        if manual:
            self._upd_set_stat(tr("set.updChecking"), fg=C.TEXT2)
            if self._upd_dl_btn is not None and App._alive(self._upd_dl_btn):
                self._upd_dl_btn.set_enabled(False)
        old_ver = APP_VERSION

        def work():
            try:
                st = launcher_update_state(old_ver)
            except Exception:
                st = {"state": "unknown", "latest": None, "local": old_ver, "release": None}
            self._ui(self._on_launcher_update, st, manual)

        threading.Thread(target=work, daemon=True, name="launcher-update-check").start()

    def _on_launcher_update(self, st, manual=False):
        self._lupd_busy = False
        if self.stop.is_set():
            return
        if st.get("local") != APP_VERSION:
            # 启动检查期间已升过版（理论上不会发生），作废
            return
        self._lupd = st
        self._lupd_at = time.time()
        if manual and str(self.settings.get("skip_version") or "") == str(st.get("latest") or ""):
            # 手动检查仍要报出来（用户明确点的「检查更新」）——状态行显示，顶栏不打扰；
            # 若用户再点一次「检查更新」，把 skip 清掉让顶栏也重新出来
            if getattr(self, "_lupd_skip_reset", False):
                self.settings["skip_version"] = ""
                self._upd_queue_save({"skip_version": ""}, delay=0.3)
            self._lupd_skip_reset = True
        else:
            self._lupd_skip_reset = False
        # 之前忽略过的版本又出新版：skip_version 自然失配，提示重新出现
        self._upd_refresh_btn()
        self._upd_set_stat_from_state(st)
        self._upd_dlg_sync(st)
        if manual and st.get("state") == "unknown":
            self._toast(tr("set.updFail"), 2600, kind="err")
        elif manual and st.get("state") == "latest":
            self._toast(tr("set.updLatest"), 2200)
        elif manual and st.get("state") == "outdated":
            self._toast(tr("set.updAvail", v=st.get("latest"), cur=st.get("local") or "–"), 2600)

    def _upd_set_stat(self, text, fg=None):
        """设置页「启动器更新」卡里的状态文字（页未建 / 已重建时控件引用会失效）。"""
        lb = getattr(self, "_upd_stat", None)
        if lb is not None and App._alive(lb):
            try:
                lb.configure(text=text, fg=(fg or C.TEXT2))
            except Exception:
                pass

    def _upd_set_stat_from_state(self, st):
        """把检查结果写进设置页状态行 + 「下载并更新」按钮。"""
        if st.get("state") == "latest":
            self._upd_set_stat(tr("set.updLatest"), fg=C.GREEN_T)
        elif st.get("state") == "outdated":
            _txt = tr("set.updAvail", v=st.get("latest"), cur=st.get("local") or "–")
            if (not getattr(self, "_lupd_skip_reset", False)
                    and str(self.settings.get("skip_version") or "") == str(st.get("latest") or "")):
                _txt += "  ·  " + tr("set.updSkipped")
            self._upd_set_stat(_txt, fg=C.BLUE_T)
        elif st.get("state") == "unknown" and st.get("local"):
            self._upd_set_stat(tr("set.updFail"), fg=C.ORANGE_T)
        self._upd_sync_dl_btn()

    def _upd_sync_dl_btn(self):
        """设置页「启动器更新」卡里的按钮行跟随状态：
        有新版且已下载 → （frozen）「重启更新」/（源码）「打开发布页」；
        有新版且未下载 → 「下载并更新」；否则隐藏。"""
        box = getattr(self, "_upd_btn_box", None)
        if box is None or not App._alive(box):
            return
        st = self._lupd or {}
        dl = self._upd_dl or {}
        outdated = st.get("state") == "outdated" and bool(st.get("latest"))
        ready = outdated and self._upd_ready_now()
        want = ("none", "")
        if outdated:
            if ready and _is_frozen():
                want = ("restart", tr("set.updRestartNow"))
            elif ready:
                want = ("page", tr("set.updPage") + "  ↗")
            elif not dl.get("run"):
                want = ("dl", tr("set.updDl"))
        # 用「想要的按钮」做键：同一组按钮只建一次，不反复销毁重建
        if getattr(self, "_upd_btn_key", None) == want:
            return
        self._upd_btn_key = want
        try:
            for w in list(box.winfo_children()):
                w.destroy()
            if want[0] == "restart":
                self.btn(box, want[1], self._upd_restart_now, "primary").pack(side="left")
            elif want[0] == "page":
                self.btn(box, want[1], self._upd_open_release, "secondary").pack(side="left")
            elif want[0] == "dl":
                self.btn(box, want[1], lambda: self._upd_start_download(mode="set"),
                         "primary").pack(side="left")
        except Exception:
            pass

    # ---------- 更新对话框 ----------
    def _upd_open_dialog(self):
        """顶栏更新胶囊 / 设置页「查看更新」：打开非模态更新对话框。"""
        st = self._lupd
        if not st or st.get("state") != "outdated" or not st.get("latest"):
            return
        top = getattr(self, "_upd_dlg", None)
        if top is not None and App._alive(top):
            try:
                top.deiconify()
                top.lift()
                top.focus_force()
            except Exception:
                pass
            return
        self._upd_tip_hide()
        rel = st.get("release") or {}
        title = tr("upd.title") + "  ·  " + str(st.get("latest") or "")
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.title(title)
        top.transient(self.root)
        top.resizable(False, False)
        top.configure(bg=C.BG)
        self._upd_dlg = top

        # 宽度：跟着主窗口走但不超过 560 逻辑像素
        try:
            rw = self.root.winfo_width() / S
            w = int(max(420, min(560, rw - 40)))
        except Exception:
            w = 520
        pad = P(G.S4)
        inner_w = P(w) - 2 * pad
        f_title = F(19, "bold")
        f_sub = F(13)
        f_sec = F(12, "bold")
        f_body = F(13)
        f_small = F(12)
        f_dot = F(11)
        _fm = {}
        try:
            _fm["h"] = tkfont.Font(font=F(13, "bold")).metrics("linespace")
        except Exception:
            _fm["h"] = int(P(18))

        # 顶：标题 + 说明（当前 → 最新，发布日期）
        hd = tk.Frame(top, bg=C.BG)
        hd.pack(fill="x", padx=pad, pady=(pad, P(G.S3)))
        tk.Label(hd, text=tr("upd.title") + "  " + str(st.get("latest") or ""), bg=C.BG,
                 fg=C.TEXT, font=f_title, anchor="w").pack(fill="x")
        pub = rel.get("published") or ""
        date_txt = ""
        if pub:
            try:
                # 2026-01-01T12:00:00Z → 2026-01-01
                date_txt = str(pub)[:10]
            except Exception:
                date_txt = ""
        cur = st.get("local") or APP_VERSION
        if date_txt:
            sub_txt = tr("upd.sub", cur=cur, new=st.get("latest"), date=date_txt)
        else:
            sub_txt = tr("upd.subNoDate", cur=cur, new=st.get("latest"))
        tk.Label(hd, text=sub_txt, bg=C.BG, fg=C.TEXT2, font=f_sub, anchor="w",
                 wraplength=inner_w).pack(fill="x", pady=(P(4), 0))

        card = RCard(top, pad=P(G.S4))
        card.pack(fill="x", padx=pad, pady=(0, P(G.S3)))
        # ---- 更新内容
        tk.Label(card.inner, text=tr("upd.notes"), bg=C.CARD, fg=C.TEXT3, font=f_sec,
                 anchor="w").pack(fill="x", pady=(0, P(6)))
        body = str(rel.get("body") or "").strip()
        # 取前 14 行 / 1400 字，避免一版说明很长把对话框撑爆；完整内容给发布页
        if body:
            lines = body.splitlines()
            show_lines = lines[:14]
            if len(lines) > 14:
                show_lines.append("…")
            body_txt = "\n".join(show_lines)[:1400]
        else:
            body_txt = "—"
        # 宽度给个估算值：width=1 时 count("displaylines") 会把每一行折成 1 字宽 → 行数爆炸
        try:
            _inner_px = max(200, inner_w - P(G.S4) * 2)
            _cw = max(20, int(_inner_px / S / 11))
        except Exception:
            _cw = 60
        nb = tk.Text(card.inner, bg=C.CARD, fg=C.TEXT, font=f_body, relief="flat", bd=0,
                     highlightthickness=0, wrap="word", width=_cw, cursor="arrow",
                     state="normal", spacing1=1, spacing3=3, padx=2, pady=2, height=1)
        nb.insert("1.0", body_txt)
        _color_notes(nb, body_txt)
        nb.pack(fill="both", expand=False)
        # 对话框此时还没显示（withdraw 状态），update_idletasks 不等布局：先映射再量，
        # 否则 Text 尺寸还是 1×1，count("displaylines") 按 1 字宽折行算出 138 行这种离谱值。
        try:
            top.deiconify()
            top.update()          # 全量 update（不是 idletasks）才会真正映射并完成布局
        except Exception:
            pass
        nb.update_idletasks()
        try:
            c = nb.count("1.0", "end-1c", "displaylines")
            vis = int(c[0]) if c else 0
        except Exception:
            vis = 0
        if vis <= 0:
            # 老 Tk 没有 displaylines：滚到底看末尾 y 坐标估算；都没有就按行数兜底
            try:
                nb.see("end")
                nb.update_idletasks()
                di = nb.dlineinfo("end-2c")
                vis = (int(di[1] / max(1, _fm["h"])) + 1) if di else (body_txt.count("\n") + 1)
            except Exception:
                vis = body_txt.count("\n") + 1
        vis = max(1, vis)
        clipped = vis > 14
        rows = max(3, min(14, vis))
        nb.configure(height=rows, state="disabled")
        if clipped:
            tk.Label(card.inner, text=tr("upd.notesMore"), bg=C.CARD, fg=C.TEXT3,
                     font=F(11), anchor="w").pack(fill="x", pady=(P(4), 0))

        # ---- 体积
        assets = rel.get("assets") or []
        asset_name = launcher_pick_asset(assets) or LAUNCHER_EXE_ASSET
        exe_url = launcher_asset_url(st.get("latest"), asset_name, assets)
        size = 0
        for a in assets:
            if (a.get("name") or "").lower() == asset_name.lower():
                size = int(a.get("size") or 0)
                break
        sz_txt = (tr("upd.sizeFmt", mb="%.1f" % (size / 1048576.0)) if size else tr("upd.sizeUnk"))
        row = tk.Frame(top, bg=C.BG)
        row.pack(fill="x", padx=pad, pady=(0, P(G.S3)))
        tk.Label(row, text=tr("upd.size"), bg=C.BG, fg=C.TEXT3, font=f_small).pack(side="left")
        tk.Label(row, text=sz_txt, bg=C.BG, fg=C.TEXT2, font=f_small).pack(side="right")
        tk.Label(row, text=tr("upd.size"), bg=C.BG, fg=C.TEXT3, font=f_small)

        # ---- 状态 / 提示行
        msg = tk.Label(top, text="", bg=C.BG, fg=C.TEXT2, font=f_small, anchor="w",
                       justify="left", wraplength=inner_w)
        msg.pack(fill="x", padx=pad, pady=(0, P(G.S2)))
        self._upd_dlg_msg = msg

        # ---- 按钮行
        brow = tk.Frame(top, bg=C.BG)
        brow.pack(fill="x", padx=pad, pady=(0, pad))
        state = {"dl_btn": None}
        b_dl = Btn(brow, tr("upd.dl"), lambda: self._upd_start_download(), kind="primary")
        b_later = Btn(brow, tr("upd.later"), self._upd_close_dialog, kind="secondary")
        b_skip = Btn(brow, tr("top.updDismiss"), lambda: self._upd_dismiss(), kind="plain")
        for w_ in (b_skip, b_later, b_dl):
            w_.pack(side="right", padx=(P(G.S2), 0))
        self._upd_dlg_btn = b_dl
        self._upd_dlg_later = b_later
        self._upd_dlg_skip = b_skip

        top.protocol("WM_DELETE_WINDOW", self._upd_close_dialog)
        top.bind("<Escape>", lambda _e: self._upd_close_dialog())

        # 居中显示
        try:
            self.root.update_idletasks()
            top.update_idletasks()
            wpx, hpx = top.winfo_reqwidth(), top.winfo_reqheight()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw_, rh_ = self.root.winfo_width(), self.root.winfo_height()
            x = rx + max(0, (rw_ - wpx) // 2)
            y = ry + max(0, (rh_ - hpx) // 2)
            top.geometry("+%d+%d" % (x, y))
        except Exception:
            pass
        top.deiconify()
        top.lift()
        try:
            top.focus_force()
        except Exception:
            pass
        self._upd_dlg_sync(self._lupd)

    def _upd_dlg_sync(self, st=None):
        """把「下载进度 / 已下载可重启 / 源码模式」写进更新对话框。"""
        top = getattr(self, "_upd_dlg", None)
        if top is None or not App._alive(top):
            return
        st = st or self._lupd or {}
        dl = self._upd_dl or {}
        msg = getattr(self, "_upd_dlg_msg", None)
        b_dl = getattr(self, "_upd_dlg_btn", None)
        b_later = getattr(self, "_upd_dlg_later", None)
        b_skip = getattr(self, "_upd_dlg_skip", None)
        frozen = _is_frozen()
        if dl.get("run"):
            if App._alive(msg):
                msg.configure(text=tr("upd.dling", p=int(dl.get("pct") or 0)), fg=C.GREEN_T)
            if App._alive(b_dl):
                b_dl.set_enabled(False)
                b_dl.set_text(tr("upd.dling", p=int(dl.get("pct") or 0)))
            return
        if dl.get("err"):
            if App._alive(msg):
                msg.configure(text=tr("upd.dlFail", e=dl.get("err")), fg=C.RED_T)
            if App._alive(b_dl):
                b_dl.set_enabled(True)
                b_dl.set_text(tr("upd.dl"))
                b_dl.cmd = lambda: self._upd_start_download()
            return
        if dl.get("new_exe") and os.path.isfile(str(dl.get("new_exe"))) and dl.get("ver") == st.get("latest"):
            if frozen:
                if App._alive(msg):
                    msg.configure(text="", fg=C.TEXT2)
                if App._alive(b_dl):
                    b_dl.set_text(tr("upd.restart"))
                    b_dl.cmd = self._upd_restart_now
                    b_dl.set_enabled(True)
            else:
                if App._alive(msg):
                    msg.configure(text=tr("upd.psInBoxSrc", p=dl.get("new_exe")), fg=C.ORANGE_T)
                if App._alive(b_dl):
                    b_dl.set_text(tr("set.updPage") + "  ↗")
                    b_dl.cmd = self._upd_open_release
            if App._alive(b_skip):
                b_skip.pack_forget()
            return
        if self._upd_pending_ok() and st.get("state") == "outdated":
            # 上一轮已下好（重启后可直接替换）
            if frozen:
                if App._alive(msg):
                    msg.configure(text="", fg=C.TEXT2)
                if App._alive(b_dl):
                    b_dl.set_text(tr("upd.restart"))
                    b_dl.cmd = self._upd_restart_now
                    b_dl.set_enabled(True)
            else:
                if App._alive(msg):
                    msg.configure(text=tr("upd.psInBoxSrc", p=self.settings.get("pending_update")), fg=C.ORANGE_T)
                if App._alive(b_dl):
                    b_dl.set_text(tr("set.updPage") + "  ↗")
                    b_dl.cmd = self._upd_open_release
            return
        # 初始状态：可以下载（源码模式下也能下，只是不能自动替换，见 _on_upd_done）
        if App._alive(msg):
            if frozen:
                msg.configure(text="", fg=C.TEXT2)
            else:
                msg.configure(text=tr("upd.psInBoxSrc") + " " + str(LAUNCHER_RELEASES_PAGE),
                              fg=C.ORANGE_T)
        if App._alive(b_dl):
            b_dl.set_text(tr("upd.dl"))
            b_dl.cmd = lambda: self._upd_start_download(mode="dialog")
            b_dl.set_enabled(True)

    def _upd_open_release(self):
        """打开发布页（源码模式 / 无可用资产时手动下载）。"""
        rel = (self._lupd or {}).get("release") or {}
        url = rel.get("url") or LAUNCHER_RELEASES_PAGE
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def _upd_close_dialog(self):
        top = getattr(self, "_upd_dlg", None)
        self._upd_dlg = None
        if top is not None:
            try:
                top.destroy()
            except Exception:
                pass
        # 关掉对话框后，下载仍在后台跑；顶栏胶囊继续显示进度
        self._upd_refresh_btn()

    def _upd_dismiss(self):
        """忽略此版本：写 skip_version 并隐藏顶栏提示（设置页仍可手动检查到）。"""
        st = self._lupd or {}
        v = st.get("latest") or ""
        if v:
            self.settings["skip_version"] = v
            self._upd_queue_save({"skip_version": v}, delay=0.3)
        self._upd_close_dialog()
        self._upd_refresh_btn()
        self._toast(tr("top.updDismiss") + "  " + str(v), 2000)

    # ---------- 下载与重启 ----------
    def _upd_dest_dir(self):
        if _is_frozen():
            try:
                return os.path.dirname(os.path.abspath(sys.executable))
            except Exception:
                pass
        try:
            import tempfile
            d = os.path.join(tempfile.gettempdir(), "basalt-update")
            os.makedirs(d, exist_ok=True)
            return d
        except Exception:
            return ""

    def _upd_start_download(self, mode="auto"):
        """后台下载新版 exe 到程序目录（校验 MZ 头/体积），完成后提示重启。"""
        st = self._lupd or {}
        if st.get("state") != "outdated" or not st.get("latest"):
            return
        dl = self._upd_dl or {}
        if dl.get("run"):
            return
        ver = st.get("latest")
        rel = st.get("release") or {}
        assets = rel.get("assets") or []
        asset_name = launcher_pick_asset(assets) or LAUNCHER_EXE_ASSET
        url = launcher_asset_url(ver, asset_name, assets)
        if not url:
            self._upd_set_stat(tr("upd.noAsset"), fg=C.ORANGE_T)
            return
        dest_dir = self._upd_dest_dir()
        if not dest_dir:
            self._upd_set_stat(tr("upd.dlFail", e="no destination"), fg=C.RED_T)
            return
        self._upd_dl = {"ver": ver, "pct": 0, "new_exe": None, "err": None, "run": True}
        self._upd_refresh_btn()
        self._upd_set_stat(tr("set.updDlBusy", p=0), fg=C.TEXT2)
        self._upd_dlg_sync(st)
        self._upd_sync_dl_btn()

        def prog(done, total, rate):
            pct = int(done * 100 / total) if total else 0
            pct = max(0, min(100, pct))
            cur = self._upd_dl or {}
            if cur.get("ver") == ver and not cur.get("err"):
                cur["pct"] = pct
                # 进度回调每 64KB 一次（平均 20 次/秒）：限频到 ~6 次/秒再投递 UI，
                # 每次都是 0 或 100 也照发（状态切换要用）
                now = time.time()
                if pct in (0, 100) or now - cur.get("t_ui", 0.0) >= 0.15:
                    cur["t_ui"] = now
                    self._ui(self._on_upd_progress, ver, pct)

        _sz = 0
        for a in assets:
            if (a.get("name") or "").lower() == asset_name.lower():
                _sz = int(a.get("size") or 0)
                break

        def work():
            try:
                ok, path, err = launcher_download_and_install(url, dest_dir, exe_name=asset_name,
                                                             progress=prog, size_hint=_sz)
            except Exception as e:
                ok, path, err = False, None, str(e)
            self._ui(self._on_upd_done, ver, ok, path, err)

        threading.Thread(target=work, daemon=True, name="launcher-update-download").start()

    def _on_upd_progress(self, ver, pct):
        cur = self._upd_dl or {}
        if cur.get("ver") != ver or not cur.get("run"):
            return
        self._upd_refresh_btn()
        self._upd_set_stat(tr("set.updDlBusy", p=pct), fg=C.TEXT2)
        self._upd_dlg_sync(self._lupd)

    def _on_upd_done(self, ver, ok, path, err):
        cur = self._upd_dl or {}
        if cur.get("ver") != ver:
            return
        cur["run"] = False
        if not ok:
            cur["err"] = err or "failed"
            self._upd_refresh_btn()
            self._upd_set_stat(tr("set.updDlFail", e=cur["err"]), fg=C.RED_T)
            self._upd_dlg_sync(self._lupd)
            self._upd_sync_dl_btn()
            return
        cur["new_exe"] = path
        cur["pct"] = 100
        if _is_frozen():
            # 记进配置：就算用户不立刻重启、选了退出，下次启动还能接着重启更新
            self.settings["pending_update"] = path
            self.settings["pending_version"] = ver
            self._upd_queue_save({"pending_update": path, "pending_version": ver}, delay=1.0)
        self._upd_refresh_btn()
        self._upd_set_stat(tr("set.updReady", v=ver), fg=C.GREEN_T)
        self._upd_dlg_sync(self._lupd)
        self._upd_sync_dl_btn()
        if not _is_frozen():
            self._toast(tr("set.updRestartSrc", p=path), 3600)
        else:
            self._toast(tr("set.updReady", v=ver), 2600)

    def _upd_restart_now(self):
        """「立即重启并更新」：拉起更新脚本（等本进程退出→换文件→重启），然后退出。

        注意：重启用的是 _do_close("exit") —— 会停掉本程序拉起的引擎；
        外部引擎（非本程序启动）不受影响。
        """
        if not _is_frozen():
            p = (self._upd_dl or {}).get("new_exe") or self.settings.get("pending_update") or ""
            self._toast(tr("set.updRestartSrc", p=p), 3600)
            return
        new_exe = (self._upd_dl or {}).get("new_exe") or ""
        if not new_exe or not os.path.isfile(new_exe):
            self._toast(tr("upd.dlFail", e="missing file"), 2600, kind="err")
            return
        ver = (self._upd_dl or {}).get("ver") or (self._lupd or {}).get("latest") or ""
        if ver and self.settings.get("pending_version") != ver:
            self.settings["pending_update"] = new_exe
            self.settings["pending_version"] = ver
            self._upd_queue_save({"pending_update": new_exe, "pending_version": ver}, delay=1.0)
        self._upd_flush_save()
        self._upd_relaunching = True
        try:
            cmd = launcher_self_update_cmd(new_exe, os.path.abspath(sys.executable), os.getpid())
            kw = {}
            try:
                # 隐藏窗口，但不 detach：更新脚本必须和本进程同处一个进程组，
                # 这样资源管理器 / taskkill 结束时它也会跟着收掉（不会僵在后台）。
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            except Exception:
                pass
            subprocess.Popen(cmd, close_fds=True, **kw)
        except Exception as e:
            self._upd_relaunching = False
            self._upd_restart_err = traceback.format_exc()
            self._toast(tr("upd.restartFail", e=e), 3200, kind="err")
            self._upd_set_stat(tr("upd.restartFail", e=e), fg=C.RED_T)
            self._upd_dlg_sync(self._lupd)
            return
        # 立即收尾退出：等本进程结束后，PowerShell 会把 exe 换掉并重新打开
        self._upd_close_dialog()
        self._do_close("exit")

    def show(self, key, sub=None):
        """切到某个页面。key 可以是主键（9 个入口）或逻辑页键（13 个单元）。

        - 主键（ov/slots/hw/eng/models/run/chat/svc/set）→ 显示该主键的子页；
          子页由 sub 指定默认段（如 models 下：models / lib；run 下：bench / docs / tools）。
        - 逻辑页键（lib/req/logs/bench/docs/tools）→ 直接显示它所在的主键及其子页。
        """
        # 逻辑键 → 所属主键 + 子段
        owner = {"lib": ("models", "lib"), "req": ("svc", "req"), "logs": ("svc", "logs"),
                 "bench": ("run", "bench"), "docs": ("run", "docs"), "tools": ("run", "tools")}
        if key in owner:
            nk, default_sub = owner[key]
            key, sub = nk, (sub or default_sub)
        elif key not in self.nav_keys:
            key, sub = "ov", None
        # 默认子段：该主键下的第一段
        subs = NAV_TABS.get(key, (key,))
        if not sub or sub not in subs:
            sub = subs[0]
        if sub not in self.tab_keys:
            sub = subs[0]
        self.nav_key = key
        self.sub_tab = sub
        self._ensure_page(sub)
        self.tab = sub
        # 滚轮滚动或窗口失焦时收不到 <Leave>，灰色 hover 块会残留在上一次
        # 划过的项上（看起来像选中了两项）。切页时统一清掉。
        for it in getattr(self, "nav_items", {}).values():
            it.hover = False
        self._sync_nav()
        # 页面切换用 place + lift，不用 pack/pack_forget。
        # 13 个页面都挂在同一个 content 里，pack_forget 一次会让父容器把
        # 剩下的子控件重新分配一遍空间；切到 tools 实测要 1.18 秒，体感就是
        # "点了没反应"。place 把每页固定在 (0,0) 铺满，切页只改 z 序，
        # 不触发重排 —— 同一批页面实测全部降到 8ms 以内。
        self._place_page(sub)
        self.pages[sub].lift()
        # 子页条：多段主键在页面顶部显示分段器
        self._subbar_paint(key, sub)
        self.redraw(force=True)
        if sub in ("ov", "slots", "hw", "eng"):
            # 切页时回到顶部，不要沿用上一页的滚动位置
            try:
                getattr(self, "cv_" + sub).yview_moveto(0)
            except Exception:
                pass
        if sub == "models":
            self._models_sig = None
            self._models_draw()
        elif sub == "lib":
            if not self.lib_rows and not self.lib_fetching:
                self.lib_refresh()
        elif sub == "svc":
            self._svc_refresh()
        elif sub == "eng":
            self.eng_refresh()
        elif sub == "req":
            self._mon_draw_list()
        elif sub == "bench":
            self._bench_draw()
        elif sub == "tools":
            self._tools_models()
        elif sub == "chat":
            self._chat_sync_send()
        elif sub == "logs":
            self._logs_sync_clear()

    def _chat_has_model(self):
        """引擎已加载可用模型（或至少报过当前模型）时才有东西可聊。"""
        M = self.M or {}
        if any((x.get("status") or {}).get("value") == "loaded" for x in (M.get("models") or [])):
            return True
        return bool((M.get("engine") or {}).get("model"))

    def _chat_sync_send(self):
        """发送按钮的可用性：聊天中 / 没有可用模型 / 没有输入 → 置灰。

        之前只有"正在生成"才灰；引擎没加载模型时按钮是亮的，点下去才报错，
        属于"不该能点的按钮"。输入框为空的判断交给 chat_send 的既有守卫。
        """
        b = getattr(self, "b_send", None)
        if b is None or not App._alive(b):
            return
        try:
            busy = bool(getattr(self, "chat_busy", False))
            b.set_enabled((not busy) and self._chat_has_model())
        except Exception:
            pass

    def _subbar_paint(self, key, sub):
        """主键下多段时，在内容区顶部画一条分段器（macOS 偏好设置习惯）。"""
        bar = getattr(self, "subbar", None)
        if bar is None:
            return
        subs = NAV_TABS.get(key, (key,))
        if len(subs) <= 1:
            bar.pack_forget()
            self._subbar_key = None
            return
        seg = getattr(self, "subbar_seg", None)
        labels = [("models", "本机模型" if LANG == "zh" else "Local"),
                  ("lib", "模型库" if LANG == "zh" else "Library"),
                  ("bench", "基准" if LANG == "zh" else "Benchmark"),
                  ("docs", "文档" if LANG == "zh" else "Docs"),
                  ("tools", "工具" if LANG == "zh" else "Tools"),
                  ("svc", "服务" if LANG == "zh" else "Service"),
                  ("req", "请求" if LANG == "zh" else "Requests"),
                  ("logs", "日志" if LANG == "zh" else "Logs")]
        want = tuple(k for k, _ in labels if k in subs)
        want_lbl = tuple(lbl for k, lbl in labels if k in subs)
        sig = (want, want_lbl)
        if getattr(self, "_subbar_sig", None) != sig:
            if seg is not None:
                seg.destroy()
            self.subbar_seg = Seg(bar, list(zip(want, want_lbl)), value=sub,
                                  cmd=lambda k: self.show(self.nav_key, k), h=28, padx=12)
            self.subbar_seg.pack(side="left")
            self._subbar_sig = sig
        elif seg is not None and seg.value != sub:
            seg.set_value(sub)
        if not bar.winfo_ismapped():
            # 在 main 里排在 content 之前；content 也是 pack，按 before 锚点插入
            bar.pack(fill="x", padx=(P(G.PAGE), P(G.PAGE)), pady=(P(G.S3), 0),
                     before=self.content)
        # 分段器与页面左对齐：条内左侧留白由 padx 处理

    # ---------- 页面骨架 ----------
    # 页面按需构建：启动时只建首页，切到某页时才构建它。
    # 13 页全建要 ~1.3s，而多数页用户一次都不打开。
    PAGE_BUILDERS = {
        "ov": "_page_canvas", "slots": "_page_slots", "hw": "_page_canvas",
        "models": "_page_models", "lib": "_page_lib", "svc": "_page_svc",
        "eng": "_page_eng", "req": "_page_req", "logs": "_page_logs",
        "chat": "_page_chat", "bench": "_page_bench", "docs": "_page_docs",
        "tools": "_page_tools",
        "set": "_page_set",
    }

    def _pages(self):
        self.pages = {}
        self._built_pages = set()
        # 每页铺满内容区，靠 z 序切换（见 show()）。内边距做在页面内部的
        # 第一层 Frame 上，因为 place 没有 padx/pady。
        for key in self.tab_keys:
            outer = tk.Frame(self.content, bg=C.BG)
            # 不在这一轮 place：13 个页面全叠在同一个位置，每建好一页都要让
            # 父容器把所有已 place 的子控件重排一次（实测建到 tools 时单次
            # 布局 347 ms，累计两秒多）。改成"谁被显示/预建，谁才 place"。
            self.pages[key] = outer

    def _place_page(self, key):
        """把某页放进内容区（幂等）。place 与 lift 分开，避免重复布局。"""
        outer = self.pages.get(key)
        if outer is None or outer.winfo_manager() == "place":
            return
        outer.place(x=P(G.PAGE), y=P(G.S3), relwidth=1.0, relheight=1.0,
                    width=-2 * P(G.PAGE), height=-(P(G.S3) + P(G.PAGE)))

    def _ensure_page(self, key):
        """首次切到某页时构建它的控件；重复调用无副作用。"""
        if key in self._built_pages:
            return
        # 有些一级入口没有独立构建器：直接复用其内容构建器（它们只是主键的壳）
        builder = getattr(self, self.PAGE_BUILDERS.get(key, "_page_canvas"), None)
        if builder is None:
            return
        self._built_pages.add(key)
        builder(key) if key in ("ov", "hw") else builder()
        self._restore_texts(key)

    def _page_canvas(self, key):
        self._make_canvas(self.pages[key], key)

    def _wheel(self, cv, e):
        """统一的滚轮处理：内容不足一屏时直接吃掉事件，不允许滑进负坐标。

        Tk 的 yview_scroll 不检查边界：内容比视口矮时向上滚会把视口推到
        负的 canvasy，于是「概览上面明明没有东西，却还能往上滑出一片空白」。
        """
        try:
            parts = [float(v) for v in str(cv.cget("scrollregion")).split()]
            total = parts[3] if len(parts) == 4 else 0.0
            view = float(cv.winfo_height())
            if total <= view:
                if float(cv.canvasy(0)) != 0.0:
                    cv.yview_moveto(0.0)
                return "break"
            # 有滚动余量时也先夹一次：上一版留下的负偏移要在这里被纠正
            top = float(cv.canvasy(0))
            if top < 0:
                cv.yview_moveto(0.0)
                return "break"
            if e.delta < 0 and top >= total - view - 0.5:
                return "break"
            if e.delta > 0 and top <= 0.5:
                return "break"
        except Exception:
            return "break"
        # 一次滚动的像素量：Windows 每格 delta=120 → 约 3 行（~110px）；
        # 触控板/高精度滚轮会给 ±40 这种小 delta，原样按比例走。用 canvasy
        # 直接设偏移，比 yview_scroll("units") 的默认步长（随画布尺寸变化，
        # 125% 缩放下一次跳了 214px）更好预测。
        #
        # 坑：yview_moveto 的分数是相对**当前 scrollregion 归一化后**的
        # bbox 算的 —— 一旦画布被 moveto(0) 过（把 scrollregion 重置成
        # (0,0,W,view)），total 变量还是旧值、bbox 已经变了，再按
        # total-view 算出来的比值会把画面按比例缩小（125% 缩放下 110px
        # 实际只走 40px）。所以用「总长 / (总长 - 视口)」里当前视口
        # 真正可见的高度来换算，并在滚动后主动刷新 scrollregion。
        try:
            step = (-e.delta / 120.0) * 110.0
            if abs(step) < 1:
                step = -1 if e.delta > 0 else 1
            new_top = max(0.0, min(total - view, top + step))
            # Tk 的 yview_moveto(f) 等价于 yview moveto：它把 f 当作「相对当前
            # bbox 的占比」来设偏移。之前只要滚动过一次、bbox 被重置成归一化值，
            # 再拿绝对分数当比例就会错 —— 先显式把 scrollregion 还原成完整
            # 范围（原地不动），再按 (new_top / total) 设。
            cv.configure(scrollregion=(0, 0, cv.cget("width"), total))
            cv.yview_moveto(new_top / total if total > 0 else 0.0)
            return "break"
        except Exception:
            pass
        cv.yview_scroll(-int(e.delta / 40), "units")
        return "break"

    def _register_scroll(self, cv, key):
        """把某页的滚动画布登记进全局滚轮路由表（旧名，等价于 _bind_scroll）。"""
        self._bind_scroll(cv, key)

    def _tk_parent(self, w):
        try:
            par = w.winfo_parent()
            return self.root.nametowidget(par) if par else None
        except Exception:
            return None

    def _on_any_wheel(self, e):
        """全局滚轮分发：不管指针停在页面哪个控件上（卡片、标签、按钮、
        自绘圈），都让*当前页*的滚动容器跟着滚；表格 / 多行文本这类
        自带滚动条的控件优先自己滚；下拉框保持静默不改值。"""
        w = e.widget
        win = self.root
        # 1) 指针在另一个顶层窗口里（更新对话框、对话框）：用同一个向上
        #    查找逻辑在那个窗口里找滚动容器（对话框的画布也登记在表里）。
        try:
            in_main = w.winfo_toplevel() is win
        except Exception:
            in_main = True
        # 2) 下拉框：滚轮不改变选项（否则在页面上滚一下就把表单值改了）
        try:
            if w.winfo_class() in ("TCombobox", "TSpinbox"):
                return "break"
        except Exception:
            pass
        # 3) 从指针下的控件往上找：先找自带滚动条的列表/表格/文本框（它们自己滚），
        #    再找页面的滚动容器；遇到 content 容器说明已经出了当前页，停。
        cur = w
        page_scroll = None
        while cur is not None:
            if in_main:
                try:
                    if cur is self.content:
                        break
                except Exception:
                    pass
            if isinstance(cur, (ttk.Treeview, tk.Text, tk.Listbox)):
                # 表格/多行文本自带滚动条：能滚就自己滚；内容不足一屏时不滚，
                # 继续往外找页面滚动容器（让页面跟着滚，而不是卡死）。
                try:
                    first, last = cur.yview()
                    if first > 0.0 or last < 1.0:
                        step = -3 if e.delta > 0 else 3
                        cur.yview_scroll(step, "units")
                        return "break"
                except Exception:
                    pass
                cur = self._tk_parent(cur)
                continue
            if cur in _SCROLL_PARENT:
                page_scroll = cur
                break
            cur = self._tk_parent(cur)
        if page_scroll is None:
            return None
        # 滚动容器被隐藏（不是当前页）时不动作
        try:
            if not page_scroll.winfo_ismapped():
                return None
        except Exception:
            pass
        return self._wheel(page_scroll, e)

    def _auto_scrollbar(self, cv, sb):
        """内容不足一屏时把滑块染成轨道色（等于看不见），够滚了再显示。

        ttk 滚动条不会自己消失：内容比视口矮时它照样画一条**满高**的滑块，
        读者看到右边那道竖线会以为下面还有内容。隐藏只能换样式、不能
        pack_forget —— 收起滚动条会让画布变宽，而概览页的板高是按宽度算的，
        变宽后内容可能又高出一屏，于是收起/展开来回抖。
        """
        def _sync(first, last):
            sb.set(first, last)
            idle = float(first) <= 0.0 and float(last) >= 1.0
            want = "Idle.Vertical.TScrollbar" if idle else "Vertical.TScrollbar"
            if getattr(sb, "_st_name", None) != want:
                sb._st_name = want
                try:
                    sb.configure(style=want)
                except tk.TclError:
                    pass
        cv.configure(yscrollcommand=_sync)

    def _make_canvas(self, f, key):
        """在给定容器里放一个可滚动的自绘画布，并挂到 self.cv_<key>。"""
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        self._auto_scrollbar(cv, sb)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        cv.bind("<Configure>", lambda e: self.redraw(force=True))
        setattr(self, "cv_" + key, SC(cv))
        self._register_scroll(cv, key)

    def _bind_scroll(self, cv, key, gum=0):
        """登记一页的滚动容器，并给它挂一个窗口级滚轮兜底（见 _on_any_wheel）。

        `gum` 是自定义栏距（页面容器时内层预留的右边距，逻辑像素）；缺省
        沿用 _SCROLL_GUTTER。这里只做登记，滚轮事件由全局 bind_all 转发。
        """
        _SCROLL_PARENT[cv] = key
        setattr(self, "cv_" + key, cv)

    def _wrap_scroll_page(self, f, key):
        """给整页套一个纵向滚动容器（与 _scroll_host 同一套骨架），返回内层 Frame。

        模型 / 聊天 / 基准 / 文档这四页原来不滚：内容比窗口高时底部直接
        被裁掉、没有滚动条，滚轮也没反应。统一收进这个容器后，滚轮走
        _on_any_wheel，滚动条自己画。
        """
        cv = tk.Canvas(f, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(f, orient="vertical", command=cv.yview)
        self._auto_scrollbar(cv, sb)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=C.BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")

        def _fit_height(c=cv, i=win, fr=inner):
            """内容比视口矮时把内层撑到视口高度。

            画布里的窗口默认只有内容那么高，于是页内写 fill+expand 的地方
            （聊天页的消息区）分不到剩余空间，窗口下半截是一片空底色。
            """
            try:
                h = c.winfo_height()
                if h < 2:
                    return
                want = max(fr.winfo_reqheight(), h)
                if abs(want - fr.winfo_height()) > 1:
                    c.itemconfigure(i, height=want)
            except Exception:
                pass

        inner.bind("<Configure>", lambda e: (cv.configure(scrollregion=cv.bbox("all")),
                                             _fit_height()))

        def _resize(e, c=cv, i=win):
            c.itemconfigure(i, width=max(1, e.width - P(_SCROLL_GUTTER)))
            bbox = c.bbox("all")
            if bbox and bbox[3] <= e.height:
                c.yview_moveto(0)
            _fit_height()
        cv.bind("<Configure>", _resize)
        self._bind_scroll(cv, key)
        fr = getattr(self, "_scroll_frames", None)
        if fr is None:
            fr = self._scroll_frames = {}
        fr[cv] = (inner, win)
        return inner

    def _scroll_host(self, parent, key):
        """给普通控件页套一个纵向滚动容器，返回可以往里 pack 的内层 Frame。

        和 _make_canvas 的区别：那个是"引擎自己往画布上画"，这个用于"Tk 控件自己排版"的页面
        （模型库这类表格 + 表单混排），内容和滚动条都要留在原生控件体系里。
        """
        host = tk.Frame(parent, bg=C.BG)
        host.pack(fill="both", expand=True)
        cv = tk.Canvas(host, bg=C.BG, highlightthickness=0, width=1, height=1)
        sb = ttk.Scrollbar(host, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        inner = tk.Frame(cv, bg=C.BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: cv.configure(scrollregion=cv.bbox("all")))
        # 画布宽度变化时把内层拉成同宽，否则内容会缩成一条；
        # 同时保证内容不足一屏时停在顶部（否则画布会沿用上次的视口偏移）。
        # 内层要比画布略窄：卡片自身有内边距，若严丝合缝对齐到画布右缘，
        # 卡片右边框会被画布的 1px 裁剪吃掉，底部按钮行也会紧贴滚动条。
        def _resize(e, c=cv, i=win):
            c.itemconfigure(i, width=max(1, e.width - P(_SCROLL_GUTTER)))
            bbox = c.bbox("all")
            if bbox and bbox[3] <= e.height:
                c.yview_moveto(0)
        cv.bind("<Configure>", _resize)
        # 鼠标在内层控件上时也能滚：靠窗口级 bind_all 的全局处理函数转发
        # （Tk 的滚轮事件不冒泡到父画布，只在绑定的那个控件上触发一次）。
        setattr(self, "cv_" + key, cv)
        self._register_scroll(cv, key)
        fr = getattr(self, "_scroll_frames", None)
        if fr is None:
            fr = self._scroll_frames = {}
        fr[cv] = (inner, win)
        return inner

    def _page_slots(self):
        """槽位页：顶部是槽位数量设置条，下面是每槽一张卡片。"""
        f = self.pages["slots"]
        bar = tk.Frame(f, bg=C.BG)
        bar.pack(fill="x", pady=(0, P(G.S3)))
        tk.Label(bar, text=tr("slots.count"), bg=C.BG, fg=C.TEXT2,
                 font=F(13)).pack(side="left", padx=(0, P(G.S2)))
        # 1–64 连续滑块（引擎 --max-running 的合法范围），吸附到 3 / 6 / 12 这类常用值。
        # 原来是 [3] [6] [自定义] 三段 + 旁边一个输入框：既要点两下才能改，
        # 又看不出"槽位到底能设多少"，用户要的是"从 1 滑到 6 那种"。
        self.slots_slider = Slider(bar, SLOTS_MIN, SLOTS_MAX, self.slots,
                                   cmd=self.set_slots_from_slider,
                                   snap=(1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64),
                                   w=320, h=42)
        self.slots_slider.pack(side="left", padx=(0, P(G.S3)))
        # 必须留下句柄：应用过程中要把它禁掉，避免用户连点两下触发两次重启。
        self.slots_apply_b = self.btn(bar, tr("slots.apply"), self.apply_slots, "primary")
        self.slots_apply_b.pack(side="left")
        self.slots_note = tk.Label(bar, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w")
        self.slots_note.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)
        self._make_canvas(f, "slots")

    # ---------- 槽位数量 ----------
    def set_slots_from_slider(self, n):
        """拖动时只更新待应用值，不立刻打引擎 —— 拖动过程中每像素都发请求会卡。"""
        self.slots_pending = int(n)
        self._slots_note_pending()

    def _slots_note_pending(self):
        cur = self.slots
        pend = getattr(self, "slots_pending", cur)
        if pend == cur:
            self.slots_note.configure(
                text=tr("slots.noteSame", n=cur), fg=C.TEXT3)
        else:
            self.slots_note.configure(
                text=tr("slots.notePending", a=cur, b=pend), fg=C.ORANGE_T)

    def apply_slots(self):
        """把滑块上的值真正下发给引擎：写 basalt_config.json 的 max-running 并重启。

        早先这里只把数字存进启动器自己的配置就返回，界面写着"会重启引擎"
        却什么都没发生 —— 用户点了「应用」看到的就是"没有响应"。
        槽位数的唯一真相是引擎配置里每个模型的 `max-running`，所以：
          1. 读（必要时探测）basalt_config.json；
          2. 把所有模型的 max-running 改成新值，原子写回（留 .bak）；
          3. 引擎在跑就重启，让它按新值重建槽位；没在跑就只写配置。
        写文件与重启都放后台线程，UI 只负责给出即时反馈。
        """
        n = clamp_slots(getattr(self, "slots_pending", self.slots), self.slots)
        if self.eng_busy():
            self._toast(tr("slots.applyBusy"))
            return
        btn = getattr(self, "slots_apply_b", None)
        if btn is not None:
            btn.set_enabled(False)
        # 这段时间里 draw_slots 还会按引擎上报的槽位数刷新提示，
        # 不加锁就会把"正在写入配置…"冲掉，用户又看到"没有响应"。
        self._slots_busy_until = time.time() + 120
        self._slots_note_txt = None
        self.slots_note.configure(text=tr("slots.applying"), fg=C.TEXT2)

        def work():
            err = ""
            try:
                if not getattr(self, "eng_cfg", None) or not getattr(self, "eng_cfg_path", None):
                    self.eng_load()
                if not self.eng_cfg_path or self.eng_cfg is None:
                    err = tr("slots.applyNoCfg")
                else:
                    models = self.eng_cfg.get("models") or []
                    if not models:
                        err = tr("slots.applyNoCfg")
                    else:
                        miss = self._eng_missing_models()
                        if miss:
                            err = tr("eng.saveMissing", n=len(miss), l="; ".join(miss))
                        else:
                            for m in models:
                                m["max-running"] = n
                            if not self.eng_save():
                                err = tr("slots.applyErr", e=self.eng_cfg_err or "?")
            except Exception as e:
                err = tr("slots.applyErr", e=str(e))
            if err:
                self._ui(self._slots_apply_done, n, err, False)
                return
            # 引擎在跑（含别处启动的）才重启；否则只写配置，下次启动生效
            alive = self.engine_alive() or bool((self.eng_port_pid() or {}).get("pid"))
            if alive:
                self._eng_restart()
            self._ui(self._slots_apply_done, n, "", alive)

        threading.Thread(target=work, daemon=True).start()

    def _slots_apply_done(self, n, err, restarted):
        """应用槽位的收尾（主线程）：落盘启动器配置、恢复按钮、给结论。"""
        btn = getattr(self, "slots_apply_b", None)
        if btn is not None:
            btn.set_enabled(True)
        self._slots_note_txt = None
        if err:
            self._slots_busy_until = 0
            self.slots_note.configure(text=err, fg=C.RED_T)
            self._toast(err, 3200)
            return
        self.slots = n
        self.slots_pending = n
        self.settings["slots"] = n
        self._save({"slots": n})
        try:
            self.slots_slider.set_value(n)
        except Exception:
            pass
        msg = tr("slots.applied", n=n) if restarted else tr("slots.applySavedOnly", n=n)
        # 结论要在提示条上停留一会儿：重启要 25 秒，这段时间引擎还没上报新槽位数，
        # 若立刻交还给 _slots_note，它会按旧值写"引擎当前 3 个、你设了 6 个"，
        # 看起来就像没生效。8 秒后引擎通常已经回来，再交还自动同步。
        self._slots_busy_until = time.time() + (9.0 if restarted else 5.0)
        self.slots_note.configure(text=msg, fg=C.GREEN_T)
        self._toast(msg, 2600)
        self.redraw(force=True)

    def _slots_note(self, eng_total):
        if not hasattr(self, "slots_note"):
            return
        # 「正在应用 / 刚应用完」的提示优先，别让定时重绘把它冲掉
        if time.time() < getattr(self, "_slots_busy_until", 0):
            return
        # 英文单数单独走一条文案，见 slots.noteOk1 的说明
        _n = int(eng_total or 0)
        if eng_total == self.slots:
            txt = tr("slots.noteOk1" if _n == 1 else "slots.noteOk", n=eng_total)
        else:
            txt = tr("slots.noteDiff1" if _n == 1 else "slots.noteDiff",
                     n=eng_total, m=self.slots)
        if txt != getattr(self, "_slots_note_txt", None):
            self._slots_note_txt = txt
            self.slots_note.configure(text=txt)

    # ---------- 模型页 ----------
    def _page_models(self):
        f = self._wrap_scroll_page(self.pages["models"], "models")
        head = tk.Frame(f, bg=C.BG)
        head.pack(fill="x", pady=(0, P(G.S2)))
        tk.Label(head, text=tr("tab.models"), bg=C.BG, fg=C.TEXT,
                 font=F(22, "bold")).pack(side="left")
        self.models_cur = tk.Label(head, text="", bg=C.BG, fg=C.TEXT2, font=F(13))
        self.models_cur.pack(side="left", padx=(P(G.S3), 0))
        self.btn(head, tr("models.refresh"), self.models_refresh, "secondary").pack(side="right")
        self.models_at = tk.Label(head, text="", bg=C.BG, fg=C.TEXT3, font=F(12))
        self.models_at.pack(side="right", padx=(0, P(G.S3)))

        self.models_hint = tk.Label(f, text=tr("models.hint"), bg=C.BG, fg=C.TEXT3, font=F(12),
                                    anchor="w", justify="left", wraplength=P(920))
        self.models_hint.pack(fill="x", pady=(0, P(G.S3)))

        # 切换进度横幅：/v1/load 是同步阻塞接口，实测冷切换要 20-22 秒。
        # 这段时间里如果不给任何反馈，用户看到的就只是"点了一下，什么都没发生"。
        # 放在列表上方而不是行内，是因为行内会被 _models_draw 重建掉。
        self.models_busy = tk.Label(f, text="", bg=C.FILL, fg=C.TEXT2, font=F(13),
                                    anchor="w", justify="left", wraplength=P(900),
                                    padx=P(12), pady=P(9))
        self.models_busy_vis = False

        # 列表卡片按内容高度，不 expand。原来 fill="both", expand=True 会让它在
        # 只有两个模型时也被拉到窗口底，卡片下方留下 350px 纯白 ——
        # 用户直接问过"这一大片空白你怎么想的"。
        box = RCard(f)
        box.pack(fill="x")
        self.models_box = box.inner

        add = RCard(f)
        add.pack(fill="x", pady=(P(G.S3), 0))
        row = add.inner
        tk.Label(row, text=tr("models.add"), bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        # 模型 ID 最长也就四十几字符，输入框拉满整行既难看、也让"添加"按钮
        # 离得老远。用 field 自带的固定宽度（内部会关掉几何传播），
        # 不能在 pack 之后改 width —— RCard 的 grid 会把 Entry 重新压成 1 字符。
        # 400 是实测"qwen4-35b-a3b-abliterated"（26 字符）加余量的宽度，
        # 320 时占位提示会被截成"填模型 ID，如 qwen4-35b-a…"。
        self.models_in = self.field(row, placeholder=tr("models.addHint"), width=400)
        self.models_in.pack(side="left", padx=(P(G.S3), P(G.S2)))
        self.models_in.entry.bind("<Return>", lambda _e: self.model_add_manual())
        self.btn(row, tr("models.addBtn"), self.model_add_manual, "primary").pack(side="left")
        self._models_sig = None
        self._models_draw()

    def _models_engine_off(self):
        """模型页"引擎是否离线"的判据，与顶栏提示条同一口径。"""
        busy = self.engine_state in ("starting", "running", "stopping") \
            or getattr(self, "_restarting", False)
        return (not self.connected and self.M is None) or (busy and not self.connected)

    def _models_local_scan(self, force_dirs=False, refresh_cfg=False):
        """离线模型列表的数据源：只读磁盘，不发任何请求。

        `eng_scan_models()` 只在引擎页打开过（eng_engine_dir 非空）时才会扫；
        而用户一上来通常直接进模型页，没进过引擎页 —— 所以这里按同一组
        候选目录自己扫一遍：models_dir、引擎配置目录及其 models/、引擎根目录
        及其 models/。返回 [{"name","path","size","rel","in_cfg","alias","cfg_file"}]，
        并记在实例上供签名比对（不重复 stat）。
        """
        cfg = getattr(self, "eng_cfg", None)
        if refresh_cfg or cfg is None:
            self.eng_load()
            cfg = getattr(self, "eng_cfg", None)
        models_cfg = (cfg or {}).get("models") or []
        in_cfg = {}
        for m in models_cfg:
            if not isinstance(m, dict):
                continue
            mf = str(m.get("model") or "").strip()
            if mf:
                in_cfg.setdefault(path_key(self._model_abs(mf)), m)
        dirs = []
        base = self.eng_engine_dir or ""
        cwd = self.engine_cwd or ""
        cfg_dir = os.path.dirname(self.eng_cfg_path) if getattr(self, "eng_cfg_path", "") else ""
        for d in (self.models_dir, cfg_dir, cwd,
                  os.path.join(base, "models") if base else "",
                  os.path.join(cwd, "models") if cwd else "",
                  os.path.join(cfg_dir, "models") if cfg_dir else ""):
            if d and os.path.isdir(d) and d not in dirs:
                dirs.append(d)
        out, seen = [], set()
        for d in dirs:
            try:
                for name in os.listdir(d):
                    if not name.lower().endswith(".basalt"):
                        continue
                    p = os.path.realpath(os.path.join(d, name))
                    if p in seen or not os.path.isfile(p):
                        continue
                    seen.add(p)
                    rel = self._model_rel(p)
                    ent = in_cfg.get(path_key(p))
                    out.append({"name": name, "path": p, "rel": rel,
                                "size": os.path.getsize(p),
                                "in_cfg": ent is not None,
                                "alias": str((ent or {}).get("alias") or "") if ent else ""})
            except Exception:
                pass
        out.sort(key=lambda x: x["name"].lower())
        self._models_local = out
        return out

    def _models_off_add(self, rel):
        """把本机扫描到、但还没写进引擎配置的权重文件加进 basalt_config.json。

        写盘口径与引擎页「加入配置」完全一致（`eng_use_file`）：先重读配置
        再追加、留 .bak、原子替换，写前先确认当前配置能读出来 —— 读不出来的
        配置绝不覆盖，免得把用户手写的其它字段冲掉。

        直接在主线程跑：读写的只是一个几十行的 JSON，耗时可以忽略；而保存时
        可能弹「权重文件找不到」的确认框，后台线程弹框会卡死界面。
        """
        self.eng_load()
        if self.eng_cfg is None:
            self._toast(tr("models.offFail", e=self.eng_cfg_err or tr("eng.cfgMissing")), 3200)
            return
        try:
            models = self.eng_cfg.setdefault("models", [])
            target = path_key(self._model_abs(rel))
            if not any(m.get("model") and path_key(self._model_abs(m.get("model"))) == target
                       for m in models):
                alias = os.path.splitext(os.path.basename(rel))[0]
                models.append({"alias": alias, "model": rel})
                if not self.eng_save(ask=True):
                    return
            name = os.path.basename(self.eng_cfg_path or rel)
            self._models_dirty = True
            self._models_after_off_add(name)
        except Exception as e:
            self._toast(tr("models.offFail", e=e), 3200)

    def _models_after_off_add(self, name):
        """「加入引擎配置」后台线程写完后的 UI 回执：提示 + 重扫列表。"""
        self._toast(tr("models.offDone", name=name), 3200)
        self._models_local_scan(refresh_cfg=True)
        self._models_sig = None
        if self.tab == "models":
            self._models_draw()
        try:
            if hasattr(self, "eng_models_box"):
                self.eng_scan_models()
                self.eng_refresh(collect=False)
        except Exception:
            pass

    def _models_draw_off(self, local):
        """引擎离线时的模型卡片内容：本机权重文件 + 说明 + 指路。"""
        box = self.models_box
        if not local:
            tk.Label(box, text=tr("models.noneOff"), bg=C.CARD, fg=C.TEXT3,
                     font=F(15), anchor="w").pack(fill="x", pady=P(G.S4))
        else:
            head = tk.Frame(box, bg=C.CARD)
            head.pack(fill="x", pady=(0, P(G.S2)))
            tk.Label(head, text=tr("models.offIdle"), bg=C.CARD, fg=C.TEXT2,
                     font=F(13, "bold")).pack(side="left")
            tk.Label(head, text=tr("models.offNote"), bg=C.CARD, fg=C.TEXT3,
                     font=F(12)).pack(side="left", padx=(P(G.S2), 0))
            tk.Frame(box, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S2)))
            for i, it in enumerate(local):
                if i:
                    tk.Frame(box, bg=C.SEP, height=1).pack(fill="x")
                self._models_off_row(it, len(local))
            miss = [x for x in local if not x.get("in_cfg")]
            if miss:
                tk.Label(box, text=tr("models.offNote2", n=len(miss)), bg=C.CARD, fg=C.TEXT3,
                         font=F(12), anchor="w", justify="left",
                         wraplength=P(820)).pack(fill="x", pady=(P(G.S2), 0))
        bar = tk.Frame(box, bg=C.CARD)
        bar.pack(fill="x", pady=(P(G.S2), 0))
        tk.Label(bar, text=tr("models.offAdvice"), bg=C.CARD, fg=C.TEXT3,
                 font=F(12)).pack(side="left")
        self.btn(bar, tr("models.offOpenEng"), lambda: self.show("eng"),
                 "plain").pack(side="right")

    def _models_off_row(self, it, n_total):
        """引擎离线时的一行：名称 / 原始文件名 / 体积 / 是否已配置 + 「加入引擎配置」。"""
        row = tk.Frame(self.models_box, bg=C.CARD)
        row.pack(fill="x", pady=P(G.S2))
        left = tk.Frame(row, bg=C.CARD)
        left.pack(side="left", fill="x", expand=True)
        stem = os.path.splitext(it["name"])[0]
        disp = model_display(it.get("alias") or it["name"])
        top = tk.Frame(left, bg=C.CARD)
        top.pack(fill="x")
        tk.Label(top, text=disp or stem, bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        if it.get("alias") and it["alias"] != disp:
            tk.Label(top, text=it["alias"], bg=C.CARD, fg=C.TEXT3,
                     font=F(12, mono=True)).pack(side="left", padx=(P(G.S2), 0))
        tk.Label(left, text=it["name"], bg=C.CARD, fg=C.TEXT3, font=F(11, mono=True),
                 anchor="w").pack(fill="x", pady=(P(2), 0))
        meta = tk.Frame(left, bg=C.CARD)
        meta.pack(fill="x", pady=(P(G.S1), 0))
        Chip(meta, gib(it.get("size")), C.TEXT3).pack(side="left", padx=(0, P(G.S2)))
        if it.get("in_cfg"):
            Chip(meta, tr("models.offUsed"), C.GREEN_T).pack(side="left", padx=(0, P(G.S2)))
        right = tk.Frame(row, bg=C.CARD)
        right.pack(side="right")
        if not it.get("in_cfg"):
            # 还没写进配置：主动作是把路径加进 basalt_config.json
            b = self.btn(right, tr("models.offUse"),
                         lambda r=it["rel"]: self._models_off_add(r), "primary")
            b.pack(side="left", padx=(0, P(G.S2)))
        self.btn(right, tr("eng.reveal"), lambda p=it["path"]: reveal(p),
                 "plain").pack(side="left", padx=(0, P(G.S2)))
        self.btn(right, tr("eng.delete"),
                 lambda p=it["path"], n=it["name"]: self._models_off_del(p, n),
                 "danger").pack(side="left")

    def _models_off_del(self, path, name):
        """模型页（引擎离线）里删权重文件：与引擎页同一套口径。"""
        self.eng_del_file(path, name)
        self._models_dirty = True
        self._models_sig = None
        if self.tab == "models":
            self._models_draw()

    def _models_draw(self):
        """重建模型列表。签名不变就不重建，避免每 250ms 刷一次。

        两种状态两套内容：
          * 引擎在线 → 引擎的 /v1/models 列表（加载/卸载/设为启动）；
          * 引擎离线 → 本机扫描到的 .basalt 权重文件（名称/体积/是否已配置），
            不显示"引擎未返回模型列表"那种像是引擎把模型弄丢了的空话。
        """
        if not hasattr(self, "models_box"):
            return
        M = self.M or {}
        eng_models = M.get("models") or []
        off = self._models_engine_off()
        # 引擎在线时也要扫本机权重文件：新下载的模型得能在引擎跑着的时候加进配置。
        # 扫目录不便宜，在线时每 5 秒最多扫一次，或在配置被改动后立刻扫。
        now = time.time()
        if off:
            local = self._models_local_scan(refresh_cfg=getattr(self, "_models_dirty", True))
            self._models_dirty = False
            self._models_scan_at = now
        elif (getattr(self, "_models_dirty", False)
              or now - getattr(self, "_models_scan_at", 0) > 5):
            local = self._models_local_scan(refresh_cfg=getattr(self, "_models_dirty", False))
            self._models_dirty = False
            self._models_scan_at = now
        else:
            local = getattr(self, "_models_local", []) or []
        sig = json.dumps([off,
                          [(m.get("id"), (m.get("status") or {}).get("value"),
                            bool(m.get("asleep")), m.get("source")) for m in eng_models],
                          [(x["name"], x["size"], x["in_cfg"], x.get("alias")) for x in local],
                          self.switching, self.custom_models],
                         ensure_ascii=False)
        loaded = next((m for m in eng_models if (m.get("status") or {}).get("value") == "loaded"), None)
        if not self._weights_in():
            loaded = None       # 与顶栏/概览页同一判定，避免三处对"现在跑的是谁"给出不同答案
        cur = tr("models.current", id=model_display(loaded.get("id"))) if loaded else ""
        if cur != getattr(self, "_models_cur_txt", None):
            self._models_cur_txt = cur
            self.models_cur.configure(text=cur)
        hint = tr("models.hintOff") if (off and self.M is None) else tr("models.hint")
        if hint != getattr(self, "_models_hint_txt", None):
            self._models_hint_txt = hint
            try:
                self.models_hint.configure(text=hint)
            except Exception:
                pass
        # 横幅每帧都刷（不受 sig 门控）：它显示的是"已等待 N 秒"，必须持续走字，
        # 否则又变成"点了没反应"。
        self._models_busy_paint()
        if sig == self._models_sig:
            return
        self._models_sig = sig
        for w in self.models_box.winfo_children():
            w.destroy()
        if off and not eng_models:
            self._models_draw_off(local)
            self._models_flush()
            return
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
            self._model_row(mid, m, manual, len(eng_models))
        # 引擎在线时也把"还没写进配置的权重文件"摆出来：原来只有引擎离线才看得见
        # 本机文件，用户下载完模型、引擎又在跑，就完全没有入口把它加进配置。
        miss = [x for x in local if not x.get("in_cfg")]
        if miss:
            tk.Frame(self.models_box, bg=C.SEP, height=1).pack(fill="x", pady=(P(G.S3), 0))
            tk.Label(self.models_box, text=tr("models.onMissTitle", n=len(miss)),
                     bg=C.CARD, fg=C.TEXT3, font=F(12, "bold"), anchor="w").pack(
                         fill="x", pady=(P(G.S3), P(G.S2)))
            for it in miss:
                row = tk.Frame(self.models_box, bg=C.CARD)
                row.pack(fill="x", pady=P(G.S1))
                tk.Label(row, text=it["name"], bg=C.CARD, fg=C.TEXT2, font=F(12, mono=True),
                         anchor="w").pack(side="left")
                tk.Label(row, text=gib(it.get("size")), bg=C.CARD, fg=C.TEXT3, font=F(12),
                         anchor="w").pack(side="left", padx=(P(G.S2), 0))
                self.btn(row, tr("models.offUse"), lambda r=it["rel"]: self._models_off_add(r),
                         "secondary").pack(side="right")
                # 和离线时同一行给删除：下载完发现不好用，引擎又在跑，
                # 用户不该为了删一个文件再翻去引擎页。
                self.btn(row, tr("eng.delete"),
                         lambda p=it["path"], n=it["name"]: self._models_off_del(p, n),
                         "danger").pack(side="right", padx=(0, P(G.S2)))
        self._models_flush()

    def _models_busy_paint(self):
        """切换进度横幅：显示目标模型与已等待秒数，完成后停留一小会儿再收起。"""
        bl = getattr(self, "models_busy", None)
        if bl is None:
            return
        sw = getattr(self, "switching", None)
        if sw:
            mid, _, kind = sw.partition(":")
            waited = int(time.time() - getattr(self, "switch_at", 0))
            name = model_display(mid) or mid
            # 重启阶段有专门的说法（用户得知道"为什么不只是慢，是要重启引擎"），
            # 这时优先显示它，而不是通用的"已等待 N 秒"
            note = getattr(self, "_switch_note", "")
            if note:
                # 拼接处也要按语言走：「{note}　已等待 12 秒」在英文界面上会把
                # 半句英文和半句中文拼在一起。分隔符用半角，全角空格在英文
                # 字体下会撑成异常宽的空档。
                txt = tr("models.busyNote", note=note, s=waited)
            elif waited > 60:
                txt = tr("models.busySlow", s=waited)
            elif kind == "unload":
                txt = tr("models.busyUnload", m=name, s=waited)
            else:
                txt = tr("models.busyLoad", m=name, s=waited)
            bl.configure(text=txt, fg=C.TEXT2)
            if not self.models_busy_vis:
                bl.pack(fill="x", pady=(0, P(G.S2)), before=self.models_box.master)
                self.models_busy_vis = True
            return
        # 刚完成：把"已切换到 X"留住 2 秒，否则按钮突然又可用、横幅突然消失，
        # 用户无法确认这次切换到底成功没有。
        done_at = getattr(self, "_switch_done_at", 0)
        if done_at and time.time() - done_at < 2.0:
            bl.configure(text=tr("models.busyDone", m=self._switch_done_name), fg=C.GREEN_T)
            if not self.models_busy_vis:
                bl.pack(fill="x", pady=(0, P(G.S2)), before=self.models_box.master)
                self.models_busy_vis = True
            return
        # 失败：红字留 10 秒。切换失败是必须让用户看见的，不能一闪而过。
        fail = getattr(self, "_switch_fail", "")
        if fail:
            if time.time() - getattr(self, "_switch_fail_at", 0) > 10:
                self._switch_fail = ""
            else:
                bl.configure(text="✗ " + fail, fg=C.RED)
                if not self.models_busy_vis:
                    bl.pack(fill="x", pady=(0, P(G.S2)), before=self.models_box.master)
                    self.models_busy_vis = True
                return
        if self.models_busy_vis:
            bl.pack_forget()
            self.models_busy_vis = False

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

    def _model_row(self, mid, m, manual, n_eng=1):
        row = tk.Frame(self.models_box, bg=C.CARD)
        row.pack(fill="x", pady=P(G.S2))
        left = tk.Frame(row, bg=C.CARD)
        left.pack(side="left", fill="x", expand=True)
        top = tk.Frame(left, bg=C.CARD)
        top.pack(fill="x")
        tk.Label(top, text=model_display(mid) or "–", bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        src = tr("models.manual") if manual else ((m or {}).get("source") or "")
        if src:
            tk.Label(top, text=src, bg=C.CARD, fg=C.ORANGE_T if manual else C.TEXT3,
                     font=F(12)).pack(side="left", padx=(P(G.S2), 0))
        meta = []
        # 标题走 model_display，会剥掉 -NVFP4 之类的量化后缀；而引擎的原始 id /
        # 文件名是带后缀的。界面上「标题 Qwen4-35B-A3B」与「引擎里 Qwen4-35B-A3B-NVFP4」
        # 并列出现时，用户会以为是两个东西。这里在标题下补一行原始 id，
        # 只在两者确实不同时出现，说明"这是同一个模型的两种写法"。
        if not manual and mid and mid != model_display(mid):
            tk.Label(left, text=tr("models.rawId", v=mid), bg=C.CARD, fg=C.TEXT3,
                     font=F(11, mono=True), anchor="w").pack(fill="x", pady=(P(2), 0))
        if m:
            arch = m.get("architecture") or {}
            if "image" in (arch.get("input_modalities") or []):
                meta.append((tr("models.vision"), C.TEAL_T))
            ctx = m.get("context_length") or (m.get("meta") or {}).get("n_ctx")
            if ctx:
                meta.append((tr("models.ctx", n=kt(ctx)), C.INDIGO))
            eff = (m.get("reasoning") or {}).get("supported_efforts") or []
            if eff:
                meta.append((tr("models.reasoning", n=len(eff)), C.PURPLE_T))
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
            # 「已加载」= 此刻正在跑的模型。同一行右侧还有个「● 启动时加载」，
            # 两者读起来像同一个意思，实测容易被当成"已经设过了"。
            # 这里补一个"当前"限定，把两者分开：
            #   已加载·当前  →  现在跑的就是它
            #   ● 启动时加载  →  下次开机自动跑它
            st_txt, st_col = tr("models.status.loaded"), C.GREEN_T
        elif st == "starting":
            st_txt, st_col = tr("models.status.starting"), C.ORANGE_T
        elif st == "loading":
            st_txt, st_col = tr("models.status.loading"), C.ORANGE_T
        elif st == "failed":
            # 引擎把某一模型标 failed 是个需要用户看见的状态：
            # 它既不是"未加载"（可以点加载就好），也不是"加载中"（等着就好），
            # 而是"这次加载已经失败，重试前得先处理"。混进"未加载"会让人反复点。
            st_txt, st_col = tr("models.status.failed"), C.RED
        else:
            st_txt, st_col = tr("models.status.unloaded"), C.GRAY
        Chip(right, st_txt, st_col).pack(side="left", padx=(0, P(G.S3)))

        busy = bool(self.switching)
        if st == "loaded" and not manual:
            b = self.btn(right, tr("models.unload"), lambda x=mid: self.model_unload(x), "danger")
        else:
            txt = tr("models.switching") if self.switching == mid else tr("models.load")
            b = self.btn(right, txt, lambda x=mid: self.model_load(x), "primary")
        b.set_enabled(not busy)
        b.pack(side="left")
        if manual:
            self.btn(right, tr("models.remove"),
                     lambda x=mid: self.model_remove_manual(x), "plain").pack(
                         side="left", padx=(P(G.S2), 0))
            return
        # 开机加载哪个模型由配置里 models 的第一条决定，此前只能手改 JSON。
        # 两个模型以上才给按钮：只有一个时"设为启动"没有意义。
        if self._boot_model() == mid:
            # 用带前置圆点的说明徽标，而不是 Chip：Chip 的视觉语言在本界面里
            # 一直是"状态"（已加载/未加载），而"启动时加载"说的是这台机器的设置
            # 而非当前状态。混用会让用户以为它和"已加载"是同一类东西，
            # 甚至把它当成一个能点的按钮 —— 实测第一次就点错了。
            self._boot_badge(right).pack(side="left", padx=(P(G.S3), 0))
        elif n_eng > 1:
            self.btn(right, tr("models.boot"), lambda x=mid: self.model_set_boot(x),
                     "plain").pack(side="left", padx=(P(G.S2), 0))
        elif st != "loaded":
            # 引擎配置里只有这一个模型：点"加载"虽然能成，但之后换不回来
            # （引擎只认得配置里写着的模型，404 就是 404）。把话说在按钮旁边。
            tk.Label(right, text=tr("models.onlyOne"), bg=C.CARD, fg=C.TEXT3,
                     font=F(12)).pack(side="left", padx=(P(G.S2), 0))

    # ---------- 启动模型 ----------
    def _boot_badge(self, parent):
        """「启动时加载」徽标：浅灰底 + 实心小圆点，明确表示"这是设置不是状态"。"""
        txt = tr("models.bootTag")
        # 圆点从 x=9 起、文字从 x=20 起，右侧留同样 9px —— 两边等宽才像一枚徽标。
        w = tw(txt, 12, "bold") + 29
        cv = tk.Canvas(parent, bg=C.CARD, highlightthickness=0, bd=0,
                       width=P(w), height=P(24))
        hm = P(24) / 2
        # 底板必须传**逻辑**像素：aa_rrect 自己会乘 S。这里是原生 tk.Canvas，
        # 坐标不经 SC 换算，早先传 P(w)/P(20) 等于被乘了两次 S —— 125% 缩放下
        # 底板画成 140px 塞进 112px 的画布，右圆角被裁平、文字贴边。
        aa_rrect(cv, 0, 0, w, 24, 12, C.FILL2)
        cv.create_oval(P(9), hm - P(3), P(9) + P(6), hm + P(3),
                       fill=C.INDIGO, outline="")
        cv.create_text(P(20), hm, text=txt, anchor="w", font=F(12, "bold"), fill=C.TEXT2)
        return cv

    def _boot_model(self):
        """返回配置文件里 models[0] 的 alias；读不到返回 ""。"""
        p = self._cfg_file_path()
        if not p or not os.path.isfile(p):
            return ""
        try:
            with open(p, encoding="utf-8-sig") as fh:
                models = (json.loads(self._strip_json_comments(fh.read())).get("models") or [])
        except Exception:
            return ""
        return str((models[0] or {}).get("alias") or "") if models else ""

    def _cfg_file_path(self):
        return (getattr(self, "eng_cfg_path", None)
                or (getattr(self, "settings", None) or {}).get("engine_config")
                or "")

    def model_set_boot(self, mid):
        """把 mid 在 models[] 里提到第一位 —— 引擎启动时加载第一条。

        只改顺序，不动任何参数；写盘前留 .bak。运行中的引擎不受影响，
        因为启动模型只在进程起来那一刻被读取。
        """
        p = self._cfg_file_path()
        if not p or not os.path.isfile(p):
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("models.bootNoCfg")}]))
            return
        name = model_display(mid) or mid
        if not mb.askyesno(tr("models.boot"), tr("models.bootAsk", m=name, p=p)):
            return
        try:
            with open(p, encoding="utf-8-sig") as fh:
                raw = fh.read()
            cfg = json.loads(self._strip_json_comments(raw))
            models = cfg.get("models") or []
            idx = next((i for i, x in enumerate(models) if str(x.get("alias")) == mid), None)
            if idx is None:
                raise ValueError(f"no entry with alias={mid}")
            if idx != 0:
                models.insert(0, models.pop(idx))
                cfg["models"] = models
                with open(p + ".bak", "wb") as g:
                    g.write(raw.encode("utf-8"))
                tmp = p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(cfg, fh, ensure_ascii=False, indent=2)
                os.replace(tmp, p)
            # eng_cfg 是引擎页的编辑缓存，磁盘变了要同步，否则引擎页一保存
            # 就会用旧顺序把磁盘覆盖回去。
            if getattr(self, "eng_cfg_path", "") == p:
                self.eng_cfg = cfg
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "ok",
                                    "msg": tr("models.bootDone", m=name)}]))
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("models.bootFail", e=str(e))}]))
            return
        self._models_sig = None
        self._models_draw()

    # ---------- 模型操作 ----------
    def model_load(self, mid):
        if self.switching or not mid:
            return
        self.switching = mid
        self.switch_at = time.time()
        self._switch_note = ""      # 清掉上一次切换留下的"正在重启引擎…"
        self._switch_fail = ""      # 清掉上次的失败提示
        self._models_sig = None
        # 先做显存预检：装不下的模型直接说清原因（缺多少 GiB），
        # 不要停掉引擎、重启一遍再失败 —— 那样用户只会看到"又失败了"。
        pre_ok, pre_msg = self._model_vram_precheck(mid)
        if not pre_ok:
            self.switching = None
            self._switch_fail = pre_msg
            self._switch_fail_at = time.time()
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": pre_msg}]))
            self._models_sig = None
            self._models_draw()
            return
        self._models_draw()
        threading.Thread(target=self._model_switch, args=(mid,), daemon=True).start()

    # 引擎「装不下」的两种报错（都来自引擎自己的规划/日志）：
    #   A) "--max-context 262144 needs 5604 MiB, 0 MiB available; lower --max-context"
    #      —— KV 缓存没地方，通常还能靠调低 max-context / 改 kv 解决；
    #   B) "out of device memory for 18985 MiB of weights, 11035 MiB are free"
    #      —— 连权重都放不进显存（dense 模型整体在卡上，不能像 MoE 那样把专家放到内存），
    #         任何上下文都救不了，只能换更小的模型/更大显存的卡。
    @staticmethod
    def _parse_vram_need(err):
        """从引擎报错里解析显存装不下的信息；不是这类错误返回 None。

        返回里的 need_mib / free_mib 是引擎原样的 MiB 数（量级），
        need_gib / free_gib 是展示用（向上取整到 GiB，1 位小数），别用来算账。
        """
        s = str(err or "")
        m = re.search(r"out of device memory for\s+(\d+)\s*MiB of weights,\s*(\d+)\s*MiB are free", s)
        if m:
            n, f = int(m.group(1)), int(m.group(2))
            return {"kind": "weights", "need_mib": n, "free_mib": f,
                    "need_gib": round((n + 1023) // 1024), "free_gib": round((f + 1023) // 1024)}
        m = re.search(r"--max-context\s+(\d+)\s+needs\s+(\d+)\s+MiB,\s*(\d+)\s*MiB available", s)
        if m:
            n, f = int(m.group(2)), int(m.group(3))
            return {"kind": "context", "ctx": int(m.group(1)), "need_mib": n, "free_mib": f,
                    "need_gib": round((n + 1023) // 1024), "free_gib": round((f + 1023) // 1024)}
        return None

    @staticmethod
    def _gpu_free_vram_mib():
        """当前主卡的空闲显存（MiB）；读不到返回 None。只用 nvidia-smi，失败就静默放弃。"""
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free",
                                "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=6,
                               creationflags=0x08000000 if sys.platform == "win32" else 0)
            if r.returncode != 0:
                return None
            m = re.search(r"(\d+)", r.stdout or "")
            return int(m.group(1)) if m else None
        except Exception:
            return None

    def _model_vram_precheck(self, mid):
        """切换/加载前的显存体检：大概率装不下就别把引擎停掉白白重启。

        最小化推理：取「卡上空闲显存 - 目标模型的 vram 预留 - 约 1.2 GiB 工作区」
        当做权重能用的额度，和权重文件体积（.basalt 基本就是权重本体）比较。
        宁可漏报（放行让引擎自己判）也不误报：只有 权重 > 可用 时才拦。
        返回 (ok, 原因文案)；ok=False 表示明确装不下。
        """
        path = ""
        try:
            p = self._cfg_file_path()
            if p and os.path.isfile(p):
                with open(p, encoding="utf-8-sig") as fh:
                    cfg = json.loads(self._strip_json_comments(fh.read()))
                for m in cfg.get("models") or []:
                    if str(m.get("alias")) == mid and m.get("model"):
                        path = self._model_abs(m.get("model"))
                        break
        except Exception:
            path = ""
        if not path or not os.path.isfile(path):
            return True, ""
        try:
            wbytes = os.path.getsize(path)
        except Exception:
            return True, ""
        mib = 1024 * 1024
        need_mib = wbytes // mib
        free = self._gpu_free_vram_mib()
        reserve = 1024
        try:
            p = self._cfg_file_path()
            if p and os.path.isfile(p):
                with open(p, encoding="utf-8-sig") as fh:
                    cfg = json.loads(self._strip_json_comments(fh.read()))
                reserve = int((cfg.get("engine") or {}).get("vram-reserve-mib") or 1024)
        except Exception:
            pass
        # 工作区 / CUDA 运行时 / 批次缓冲：留 1.2 GiB 余量（实测 Muse 约 0.85 GiB + 预留）
        WORK_MIB = 1229
        budget = (free - reserve - WORK_MIB) if free is not None else None
        if budget is None:
            return True, ""
        if need_mib > budget:
            avail = max(budget, 0)
            # 向上取整：两处都按整 GiB 报，免得「11 − 1 − 1」和「9」对不上
            def _up(v):
                return (int(v) + 1023) // 1024
            msg = tr("models.noVram", m=model_display(mid) or mid,
                     w=_up(need_mib), f=_up(free), r=_up(reserve),
                     a=_up(avail), k=round(WORK_MIB / 1024))
            return False, msg
        return True, ""

    def _model_switch(self, mid):
        """切换模型：先试引擎自带的 swap，不行就重启引擎换配置。

        为什么不能只靠 /v1/load：
        实测（basalt 0.7.3，12GB 显存 / 32GB 内存的开发机）——引擎一旦做过
        一次 unload 或 swap，子进程就再也起不来了（日志停在
        "exited before it was ready"，之后任何 /v1/load 都是 503），
        必须重启宿主进程才能恢复。而"全新进程只加载一个模型"是可靠的
        （实测 17-22 秒 ready，能正常推理）。

        所以这里做成两级：先给引擎一次机会（有些部署/版本 swap 是好的），
        503 或超时未成，就按"重启 + 单模型配置"走，并明确告知用户。
        """
        ok, why, err_text = self._try_api_load(mid)
        if ok:
            return
        self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "warn",
                                "msg": tr("lg.switchFallback", w=why, m=mid)}]))
        # 引擎内 swap 报的是「显存装不下」：重启也改不了这个事实（除非配置里把上下文调小），
        # 直接把引擎给的原因摆出来，别把引擎停掉再试一遍。
        info = self._parse_vram_need(err_text)
        if info:
            self.lq.put(("swfail", self._vram_fail_msg(mid, info)))
            return
        self.lq.put(("swmsg", tr("models.restarting")))
        self._wait_engine_quiet()
        fine, why2 = self._restart_with_model(mid)
        if not fine:
            self.lq.put(("swfail", why2 or tr("models.switchFailed",
                                                m=model_display(mid) or mid)))
    def _try_api_load(self, mid):
        """走引擎自己的 /v1/load。返回 (是否成功, 失败原因, 引擎原始报错)。

        引擎失败时两条通道都能拿到原因：
          - HTTP 503 的响应体 {"error":{"message":"... did not load: --max-context ... needs ..."}}
          - /v1/models 里该模型 status = {"value":"failed","error":"--max-context ..."}
        以前只看状态值、把原因丢了，用户只看到一句"切换失败"；现在把原始原因带出来。
        """
        http_err = ""
        try:
            self.up.post("v1/load", {"model": mid}, timeout=120)
            # 接口回 200 不代表真跑起来了：引擎有时先应答再失败。
            # 必须看到目标模型真的到了 loaded 才认账。
            for _ in range(20):
                time.sleep(1.5)
                d = self.up.get_json("/v1/models", timeout=5)
                for x in (d.get("data") or d.get("models") or []):
                    if str(x.get("id")) == mid:
                        st = (x.get("status") or {}).get("value")
                        if st == "loaded":
                            return True, "", ""
                        if st == "failed":
                            e = str((x.get("status") or {}).get("error") or "")
                            return False, tr("models.failSwap"), e
            return False, tr("models.failNotLoaded"), http_err
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                body = ""
            m = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', body or "")
            if m:
                http_err = m.group(1).replace('\\"', '"').replace("\\n", " ")
            return False, f"HTTP {e.code}", http_err
        except Exception as e:
            return False, str(e)[:80], http_err

    def _vram_fail_msg(self, mid, info):
        """把引擎的显存装不下翻译成用户能看懂的一句（并给出下一步）。"""
        name = model_display(mid) or mid
        need = info.get("need_gib", 0)
        free = info.get("free_gib", 0)
        if info.get("kind") == "weights":
            return tr("models.noVramWeights", m=name, w=need, f=free)
        return tr("models.noVramCtx", m=name, w=need, f=free,
                  c=info.get("ctx", 0))

    def _wait_engine_quiet(self, limit=40):
        """等引擎不再处于 loading/starting。

        失败后引擎自身还有 2 次、每次间隔 15 秒的重试。这时就去做重启，
        会和新引擎抢同一个端口/显存，结果是两边都起不来（实测表现为
        "restart 返回 False 但单独调用又能成功"）。等它静下来再动，
        重启才稳。
        """
        deadline = time.time() + limit
        while time.time() < deadline:
            try:
                d = self.up.get_json("/v1/models", timeout=4)
                busy = any((x.get("status") or {}).get("value") in ("loading", "starting")
                           for x in (d.get("data") or d.get("models") or []))
                if not busy:
                    return True
            except Exception:
                return True      # 已经连不上了，说明它可以被重开
            time.sleep(2.0)
        return False

    def _engine_exe_from_cfg(self, cfg_path):
        """找不到 basalt.exe 时的兜底探测：读 .bat 内容 + 按目录结构找。

        顺序：
          1. engine_cmd 是 .bat/.cmd 时，读它内容里出现的 basalt*.exe；
          2. engine_cwd / 配置所在目录下的 bin\\basalt.exe；
          3. 同级 basalt-v*-windows-x64\\bin\\basalt.exe（官方解压形态）。
        """
        cands = []

        cmd_txt = self.engine_cmd or ""
        low = cmd_txt.strip().strip('"').lower()
        if low.endswith(".bat") or low.endswith(".cmd"):
            bat = cmd_txt.strip().strip('"')
            if not os.path.isabs(bat) and self.engine_cwd:
                bat = os.path.join(self.engine_cwd, bat)
            try:
                with open(bat, "r", encoding="utf-8-sig", errors="replace") as fh:
                    txt = fh.read()
                for m in re.finditer(r'([A-Za-z]:[^"\r\n]*?basalt[^"\r\n]*?\.exe)', txt, re.I):
                    cands.append(m.group(1).strip())
            except Exception:
                pass

        roots = [self.engine_cwd,
                 os.path.dirname(cfg_path or ""),
                 os.path.dirname(os.path.dirname(cfg_path or ""))]
        for r in roots:
            if not r:
                continue
            cands.append(os.path.join(r, "bin", "basalt.exe"))
            try:
                # 同目录可能同时躺了 v0.7.2 和 v0.7.3 两版，必须取版本号最大的
                # 那个（用户升级后旧目录通常不会删），否则会用旧引擎重启。
                vers = [d for d in os.listdir(r) if d.lower().startswith("basalt-v")]
                vers.sort(key=lambda s: [int(x) if x.isdigit() else 0
                                         for x in re.findall(r"\d+", s)], reverse=True)
                for d in vers:
                    cands.append(os.path.join(r, d, "bin", "basalt.exe"))
            except Exception:
                pass

        for c in cands:
            if c and os.path.isfile(c):
                return c
        return ""

    def _restart_with_model(self, mid):
        """重启引擎，配置里只保留目标模型。

        写临时配置文件而不是改用户的 basalt_config.json —— 切换是运行时动作，
        不该在用户不知情时改掉他手写的配置。重启完把临时文件留着（方便排错），
        但启动器下次仍读原配置。
        """
        cfg_path = self.eng_cfg_path
        # eng_cfg_path 是"引擎页当前加载的配置"，首次进入引擎页之前还是 None；
        # 而切换模型时就可能需要它，所以退回用设置里的 engine_config。
        if not cfg_path:
            cfg_path = (getattr(self, "settings", None) or {}).get("engine_config")
        if not cfg_path:
            cfg_path = os.path.join(os.path.dirname(os.path.dirname(
                getattr(self, "eng_exe", "") or "")), "basalt_config.json")
        # exe 可能来自自动探测的 eng_exe，也可能只在 engine_cmd 里。
        # engine_cmd 有三种常见写法，都要认：
        #   1. "C:\Basalt\bin\basalt.exe" serve --config ...   （带引号）
        #   2. C:\Basalt\bin\basalt.exe serve --config ...     （不带引号，路径无空格）
        #   3. C:\Basalt\start-basalt.bat                      （包了一层 bat）
        # 第 3 种最容易被漏掉：正则只找带引号的 .exe 时会直接判"没有 exe"，
        # 于是切换永远在 0 秒内返回失败，用户看到的是"点了没反应"。
        exe = getattr(self, "eng_exe", "") or ""
        if not exe:
            cmd_txt = self.engine_cmd or ""
            m = re.search(r'"?([A-Za-z]:[^"]*?[\\/]basalt[^"]*?\.exe)"?', cmd_txt, re.I)
            if m:
                exe = m.group(1).strip()
        if not exe:
            exe = self._engine_exe_from_cfg(cfg_path)
        if not (cfg_path and exe and os.path.isfile(cfg_path)):
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("lg.noRestart", c=cfg_path, e=exe,
                                              x=os.path.isfile(cfg_path or ""))}]))
            return False, ""
        try:
            with open(cfg_path, "r", encoding="utf-8-sig") as fh:
                cfg = json.load(fh)
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("lg.cfgReadErr", e=e)}]))
            return False, ""
        models = cfg.get("models") or []
        keep = [m for m in models if str(m.get("alias")) == mid]
        if not keep:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("lg.noAlias", m=mid)}]))
            return False, ""
        cfg["models"] = keep
        tmp = os.path.join(os.path.dirname(cfg_path) or ".", "_switch_model.json")
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=1)
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("lg.tmpWriteErr", e=e)}]))
            return False, ""

        # 启动命令统一由 engine_argv() 拼（含 exe / venv python / api-key），
        # 这里只负责提供"只含目标模型"的临时配置路径。

        if not self.eng_stop_all():
            # 端口没能让出来：不要硬起新进程，否则它 bind 失败后立刻退出，
            # 用户只会看到"又失败了一次"而不知道原因是旧引擎没停掉。
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": tr("lg.portBusy")}]))
            return False, tr("models.failPort")
        time.sleep(1.0)
        # 切换时让引擎读「只含目标模型」的临时配置：靠 overrides 传给
        # engine_argv()，而不是去改 engine_cmd 这种字符串状态。
        # engine_cwd 保持不动——配置里 models/ 是相对 cwd 解析的。
        prev = getattr(self, "_cfg_override", None)
        self._cfg_override = tmp
        try:
            self.engine_start()
        finally:
            self._cfg_override = prev
        # 冷启动时间：引擎进程 ~1s 起来，权重 12 秒 loaded，之后还要内部
        # 预热两次 3841/3969 token 的提示词（约 7 秒）才真正可服务。
        # 实测从点到可用约 20-25 秒，机器忙时更久。给 180 秒，
        # 中间靠横幅秒表反馈进度；同时一旦发现进程已经退出就立刻失败，
        # 不必空等满 180 秒。
        ok = False
        why = ""
        for _ in range(180):
            time.sleep(1.0)
            # 进程已退出 = 起不来（端口被占 / 配置错），立即收手
            p = getattr(self, "engine_proc", None)
            if p is not None and p.poll() is not None:
                self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                        "msg": tr("lg.exitedAtOnce", c=p.returncode)}]))
                # 起不来的真正原因在子进程输出里（_eng_last_err 由 _engine_reader 写好）：
                # 显存装不下 → 翻成人话；其它 → 原样带出。
                last = getattr(self, "_eng_last_err", "") or ""
                info = self._parse_vram_need(last)
                if info:
                    why = self._vram_fail_msg(mid, info)
                elif last:
                    why = last
                else:
                    why = tr("lg.exitedAtOnce", c=p.returncode)
                break
            try:
                d = self.up.get_json("/v1/models", timeout=4)
                lst = d.get("data") or d.get("models") or []
                for x in lst:
                    if str(x.get("id")) != mid:
                        continue
                    st = (x.get("status") or {}).get("value")
                    if st == "loaded":
                        ok = True
                        break
                    if st == "failed":
                        info = self._parse_vram_need((x.get("status") or {}).get("error") or "")
                        why = self._vram_fail_msg(mid, info) if info else \
                            tr("models.switchFailed", m=model_display(mid) or mid)
                        break
            except Exception:
                continue
            if ok or why:
                break
        # 无论成败都要还原，否则下次在引擎页点"重启"会继续用只含一个模型的
        # 临时配置，另一个模型就永远回不来了。
        self._cfg_override = prev
        if ok:
            self.lq.put(("swdone", model_display(mid) or mid))
            # 走到这里说明引擎现在只认这一个模型：原来的配置里有几个、现在只剩一个，
            # 必须告诉用户"再切回去要改配置重启"，否则他会以为按钮坏了。
            try:
                with open(cfg_path, "r", encoding="utf-8-sig") as fh:
                    n_total = len((json.load(fh).get("models") or []))
            except Exception:
                n_total = 0
            if n_total > 1:
                self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "warn",
                                        "msg": tr("models.singleModelNote",
                                                  m=model_display(mid) or mid, n=n_total)}]))
        if not ok and not why:
            why = tr("models.switchFailed", m=model_display(mid) or mid)
        return ok, why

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
            # /v1/load 是同步阻塞接口：实测冷切换 21.6 秒才返回。60 秒对大模型不够，
            # 超时后线程被掐断但引擎仍在加载，界面会误报失败。给到 300 秒，
            # 真正的进度反馈由 _models_busy_paint 的分秒计时承担。
            self.up.post(path, {"model": mid}, timeout=300)
        except urllib.error.HTTPError as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} {mid} failed: HTTP {e.code}"}]))
        except Exception as e:
            self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "error",
                                    "msg": f"{path} {mid} failed: {e}"}]))

    def _check_switch(self):
        """卸载完成后解除中间态。

        加载/切换不在这里收尾：那条路径由 _model_switch 自己发 swdone/swfail，
        因为它可能在"引擎原地 swap 失败 → 重启进程"之间来回走，
        中间必然会出现目标模型短暂 unloaded 的窗口，这里如果也判"完成"，
        会把正在重启的切换提前判成功。
        """
        if not self.switching:
            return
        mid, _, kind = self.switching.partition(":")
        if kind != "unload":
            return
        models = (self.M or {}).get("models") or []
        m = next((x for x in models if x.get("id") == mid), None)
        st = ((m or {}).get("status") or {}).get("value")
        done = st != "loaded"
        if done or time.time() - getattr(self, "switch_at", 0) > 180:
            timed_out = not done
            self.switching = None
            self._models_sig = None
            if not timed_out:
                # 留一条成功回执给横幅（2 秒后自动消失）
                self._switch_done_at = time.time()
                self._switch_done_name = model_display(mid) or mid
            self._sync_effort()
            if self.tab == "models":
                self._models_draw()
            # 切换后引擎有时把"已卸载的那个"留在 loading，主动拉一次模型列表收敛状态
            threading.Thread(target=self._models_settle, daemon=True).start()

    def _models_settle(self):
        """切换后补拉一次 /v1/models，把过渡态刷成终态。"""
        for delay in (1.0, 2.5):
            time.sleep(delay)
            try:
                d = self.up.get_json("/v1/models", timeout=15)
                lst = d.get("data") or d.get("models") or []
                if not lst:
                    continue
                vals = [(x.get("status") or {}).get("value") for x in lst]
                settled = all(v in ("loaded", "unloaded", "asleep") for v in vals)
                self.M = dict(self.M or {})
                self.M["models"] = lst
                self.models_at_txt = time.time()
                if settled:
                    break
            except Exception:
                pass
        if self.tab == "models":
            self._models_sig = None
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
        outer = self.pages["lib"]
        # 这一页内容总量（表 + 详情 + 按钮行 + 拉取区）会超过窗口高度，
        # 所以套一层可滚动容器；否则底部拉取区永远被表格挤出可视区。
        f = self._scroll_host(outer, "lib")
        # ---- 顶部：本机体检摘要 + 刷新 + 筛选
        top = tk.Frame(f, bg=C.BG)
        top.pack(fill="x", pady=(0, P(G.S3)))
        self.lib_hw = tk.Label(top, text=tr("lib.hwLine", v="–", r="–", n=0),
                               bg=C.BG, fg=C.TEXT2, font=F(13), anchor="w")
        self.lib_hw.pack(side="left")
        self.lib_stat = tk.Label(top, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="e")
        self.lib_stat.pack(side="right")
        self.lib_b_refresh = self.btn(top, tr("lib.refresh"), self.lib_refresh, "secondary")
        self.lib_b_refresh.pack(side="right", padx=(0, P(G.S2)))
        # 筛选：全部 / 已安装 / 社区（图标胶囊，不占一行）
        self.lib_mask = Seg(top, [("all", tr("lib.masks")),
                                  ("installed", tr("lib.mask.installed")),
                                  ("community", tr("lib.mask.community"))],
                            value="all", cmd=self._lib_set_filter, h=28, padx=10)
        self.lib_mask.pack(side="right", padx=(P(G.S2), 0))

        # ---- 搜索：默认榜单只列 basalt 格式的仓库（那些能直接跑）。想找别的模型
        # 就得能自己搜 —— 否则用户只会得到一句"没检测到"，还得去网页找。
        srow = tk.Frame(f, bg=C.BG)
        srow.pack(fill="x", pady=(0, P(G.S2)))
        self.lib_kw = self.field(srow, placeholder=tr("lib.searchPh"))
        self.lib_kw.pack(side="left", fill="x", expand=True, padx=(0, P(G.S2)))
        self.lib_kw.entry.bind("<Return>", lambda e: self._lib_search())
        self.btn(srow, tr("lib.search"), self._lib_search, "primary").pack(side="left")
        self.btn(srow, tr("lib.searchClear"), self._lib_search_clear, "secondary").pack(
            side="left", padx=(P(G.S2), 0))

        # ---- 列表 + 右侧详情：左右分栏
        # 原来表格只占左边约 560px，右边 400 多像素是一片纯白，用户直接问
        # "你实在想不到有用的东西来放了吗"。那里的空间正好放选中模型的详情
        # （别名/架构/上下文/体积/适配结论），把原本挤在表格下方、把页面撑长的那段
        # 一并搬过去 —— 表格下方只留命令与动作按钮。
        split = tk.Frame(f, bg=C.BG)
        split.pack(fill="x")
        left_w, right_w = 620, 300
        self._lib_stack = False

        def _lib_relayout(_e=None):
            """窄窗口下把详情面板挪到表格下面。

            左右并排至少要 620+300+间距 ≈ 936px。最小窗口 880 宽时内容区只剩
            六百多，右侧面板整块被挤到可视区外面，用户看不到也点不到。
            """
            w = split.winfo_width()
            if w <= 1:
                return
            stack = w < P(left_w + right_w + G.S3 + 8)
            if stack == self._lib_stack:
                return
            self._lib_stack = stack
            if stack:
                split.grid_columnconfigure(0, minsize=0, weight=1)
                split.grid_columnconfigure(1, minsize=0, weight=1)
                wrap.grid(row=0, column=0, sticky="nsew")
                self.lib_panel.grid(row=1, column=0, sticky="ew", pady=(P(G.S3), 0))
            else:
                split.grid_columnconfigure(0, minsize=P(left_w), weight=1)
                split.grid_columnconfigure(1, minsize=P(right_w), weight=0)
                # sticky="new"：横向铺满这一栏，让模型列把剩余宽度吃掉。sticky="n"
                # 时卡片只按内容定宽，模型列停在初始的 150，名字被截得比原来还短。
                wrap.grid(row=0, column=0, sticky="new", padx=(0, P(G.S3)))
                self.lib_panel.grid(row=0, column=1, sticky="n")

        split.bind("<Configure>", _lib_relayout)

        wrap = RCard(split, pad=8)
        # sticky="n"，不是 "nsew"：左右两栏内容高度本来就不一样（表格 11 行、
        # 详情面板七八个字段），nsew 会让两栏互相拉齐到较高者的高度，
        # 矮的那栏就把差额摊成自己的空白 —— 实测表格被拉到 499px，
        # 多出的 125px 全在最后一行下面，看着像没加载完。
        # 顶对齐后各栏按自己的内容高度画，短的那栏下方直接是页面背景。
        wrap.grid(row=0, column=0, sticky="n", padx=(0, P(G.S3)))
        cols = ("model", "local", "src", "size", "fit", "speed")
        self.lib_tv = ttk.Treeview(wrap.inner, columns=cols, show="headings", height=11,
                                   selectmode="browse")
        # 列宽：模型列弹性填充剩余空间，其余固定。不要用 <Configure> 回调去重算——
        # 那个回调在控件尚未完成布局时会拿到错误宽度，把表格压塌。
        # 「预计解码」给 96 而不是 82：内容是 "~45-65 t/s" 这种十来个字符，
        # 82 时实测被切成了 "~45-65 t/"，末尾的 s 掉到格子外面 ——
        # 一个单位被切掉半边比整列省略号更难看，也更难猜。
        # 「适配」给 74：中文表头"适配"两个字加上对勾图标正好到边。
        # 「本机」给 88：英文 "Not installed" 实测 97px，70 时被切成 "Not install"。
        # 模型列的初始宽度故意给小（150）：表格请求的宽度一旦超过左边卡片，pack
        # 不会把子控件压到请求宽度以下，整列就被裁到卡片外 —— 初始值小、靠 stretch
        # 撑开，请求值就永远留有余量。
        for c, k, w, anchor, stretch in (("model", "lib.col.model", 150, "w", True),
                                         ("local", "lib.col.local", 88, "center", False),
                                         ("src", "lib.col.src", 56, "center", False),
                                         ("size", "lib.col.size", 80, "e", False),
                                         ("fit", "lib.col.fit", 118, "center", False),
                                         ("speed", "lib.col.speed", 84, "center", False)):
            self.lib_tv.heading(c, text=tr(k), anchor=anchor)
            # 只有模型列允许被压窄（窄窗口下它先让位），其余列保住可读宽度。
            self.lib_tv.column(c, width=P(w), minwidth=P(110 if stretch else w),
                               anchor=anchor, stretch=stretch)
        # 表格高度由 height（行数）决定，wrap 卡是 sticky="n" 顶对齐的，内腔高度
        # 永远等于表格请求高度，所以 fill="both" 不会把表格拉高（早先那版是
        # sticky="nsew"，两栏互相拉齐才多出 125px 白边）。
        # 滚动条按需出现：社区榜 13 行正好一屏，滑块占满整条轨道时看着就像
        # 「下面还有很多」，筛到两三条时更是纯噪声。
        self._auto_bars(self.lib_tv, wrap.inner)
        self.lib_tv.bind("<<TreeviewSelect>>", self._lib_select)
        # 列是弹性的：窗口拉宽后模型名要按新列宽重新截断，否则还留着旧省略号。
        self.lib_tv.bind("<Configure>", lambda e: self._lib_fit_names())
        # 滚轮：交给窗口级 _on_any_wheel 统一分发 —— 表格自己有纵向滚动条时
        # 由表格自己滚（行多时），行少时滚动不了也不会把整页卡住。
        # Treeview 的 tag 只能整行着色，无法只染一个单元格。
        # 所以不用前景色区分档位（整行变绿反而让人以为整行都是"可运行"），
        # 改为：只有"不可行"用红字警示（这是需要用户停下看的），其余保持正文色。
        self.lib_tv.tag_configure(FIT_NO, foreground=C.RED_T)
        # 已安装只做极浅底色区分，不用 FILL（比卡片深，会压掉前景色的可读性）
        self.lib_tv.tag_configure("installed", background=C.FILL)

        # ---- 右侧详情面板（同样顶对齐，理由见左栏 wrap.grid 处的注释）
        self.lib_panel = RCard(split)
        self.lib_panel.grid(row=0, column=1, sticky="n")
        pi = self.lib_panel.inner
        self.lib_p_name = tk.Label(pi, text=tr("lib.pickHint"), bg=C.CARD, fg=C.TEXT3,
                                   font=F(15, "bold"), anchor="w", justify="left",
                                   wraplength=P(right_w - 60))
        self.lib_p_name.pack(fill="x")
        self.lib_p_sub = tk.Label(pi, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                  anchor="w", justify="left", wraplength=P(right_w - 60))
        self.lib_p_sub.pack(fill="x", pady=(P(2), 0))
        tk.Frame(pi, bg=C.SEP, height=1).pack(fill="x", pady=(P(G.S2), P(G.S2)))
        self.lib_p_rows = {}
        for key in ("alias", "arch", "ctx", "size", "fit"):
            cell = tk.Frame(pi, bg=C.CARD)
            cell.pack(fill="x", pady=(0, P(G.S2)))
            tk.Label(cell, text=tr("lib.p." + key), bg=C.CARD, fg=C.TEXT3,
                     font=F(12), anchor="w").pack(anchor="w")
            v = tk.Label(cell, text="–", bg=C.CARD, fg=C.TEXT, font=F(13),
                         anchor="w", justify="left", wraplength=P(right_w - 60))
            v.pack(anchor="w", fill="x")
            self.lib_p_rows[key] = v
        self.lib_p_metric = tk.Label(pi, text="", bg=C.CARD, fg=C.TEXT2, font=F(12),
                                     anchor="w", justify="left", wraplength=P(right_w - 60))
        self.lib_p_metric.pack(fill="x", pady=(P(G.S1), 0))
        self.lib_p_note = tk.Label(pi, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                   anchor="w", justify="left", wraplength=P(right_w - 60))
        self.lib_p_note.pack(fill="x")
        # 面板底部：社区条目给「下载」主按钮；本地条目给提示（补一个斜杠路径）。
        self.lib_p_hint = tk.Label(pi, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                   anchor="w", justify="left", wraplength=P(right_w - 60))
        self.lib_p_hint.pack(fill="x", pady=(P(G.S2), 0))
        self.lib_p_dl = Btn(pi, tr("lib.dl") + "  ↓", self._lib_dl_cur, "primary", h=32)
        self.lib_p_dl.pack(anchor="w", pady=(P(G.S1), 0))
        # 「自动寻找可下载的源」：对选中的仓库并发探测 4 个源，按可达性排序显示在右侧。
        self.lib_p_src = tk.Label(pi, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                  anchor="w", justify="left", wraplength=P(right_w - 60))
        self.lib_p_src.pack(anchor="w", pady=(P(G.S1), 0))
        self.lib_p_find = Btn(pi, tr("lib.srcFind"), self._lib_src_find, "secondary", h=28)
        self.lib_p_find.pack(anchor="w", pady=(P(G.S1), 0))
        self.lib_p_dl.pack_forget()
        self.lib_p_src.pack_forget()
        self.lib_p_find.pack_forget()
        # 已安装的条目原来一个动作都没有：既不能加进引擎配置，也不能删文件、
        # 不能打开所在文件夹 —— 下载完就卡在这里。现在给齐三个动作。
        self.lib_p_act = tk.Frame(pi, bg=C.CARD)
        self.lib_p_act.pack(fill="x", pady=(P(G.S1), 0))
        # 主按钮单独一行、两个次要动作并排一行。三颗横排时英文标签
        # （Add to engine config + Show + Delete）请求 342px，比 right_w 宽 42px，
        # grid 会把左边表格那一栏压到低于它的最小宽度，最后一列整列裁到卡片外。
        self.lib_p_use = Btn(self.lib_p_act, tr("models.offUse"), self._lib_use_cur,
                             "primary", h=32)
        self.lib_p_use.pack(anchor="w", pady=(0, P(G.S2)))
        self.lib_p_act2 = tk.Frame(self.lib_p_act, bg=C.CARD)
        self.lib_p_act2.pack(anchor="w")
        self.lib_p_reveal = Btn(self.lib_p_act2, tr("eng.reveal"), self._lib_reveal_cur,
                                "secondary", h=32)
        self.lib_p_del = Btn(self.lib_p_act2, tr("eng.delete"), self._lib_del_cur,
                             "danger", h=32)
        self.lib_p_reveal.pack(side="left", padx=(0, P(G.S2)))
        self.lib_p_del.pack(side="left")
        self.lib_p_act.pack_forget()

        # ---- 选中详情（表格下方，只留一句结论，其余在右侧面板）
        self.lib_detail = tk.Label(f, text="", bg=C.BG, fg=C.TEXT2, font=F(12),
                                   anchor="w", justify="left", wraplength=P(900))
        self.lib_detail.pack(fill="x", pady=(P(G.S2), 0))

        bar = tk.Frame(f, bg=C.BG)
        bar.pack(fill="x", pady=(P(G.S2), 0))
        self.lib_bar = bar
        # 命令文本在上、按钮在下：窗口较窄时若排成一行，按钮会被挤出右边界，
        # 且命令本身很长（basalt pull --repo ...），挨着按钮也读不全。
        self.lib_cmd = tk.Label(bar, text="", bg=C.BG, fg=C.TEXT2, font=F(12, mono=True),
                                anchor="w", justify="left", wraplength=P(900))
        self.lib_cmd.pack(fill="x")
        # 按钮行不占位：没选中/没命令时整行 pack_forget，避免表格下面挂一条空带
        bl = tk.Frame(bar, bg=C.BG)
        bl.pack(fill="x", pady=(P(G.S1), 0))
        self.lib_brow = bl
        # 三个按钮是同一组并列操作（复制命令 / 在服务器下载 / 查看文档），
        # 视觉权重必须一致。原来分别是 secondary / primary / plain ——
        # 三种样式并排，读者会以为只有蓝色那个"是该点的"，而另外两个
        # 一个像普通按钮、一个像纯文字链接，语义完全乱掉。
        # 统一成 secondary：这一页的主操作是上面的「刷新」与列表本身，
        # 底部这行只是选中某个模型后可以做的事，不该抢焦点。
        self.lib_b_copy = self.btn(bl, tr("lib.copy"), self.lib_copy, "secondary")
        self.lib_b_copy.pack(side="left")
        self.lib_b_run = self.btn(bl, tr("lib.run"), self.lib_run, "secondary")
        self.lib_b_run.pack(side="left", padx=(P(G.S2), 0))
        self.lib_b_doc = self.btn(bl, tr("lib.openDoc"), self.lib_open_doc, "secondary")
        self.lib_b_doc.pack(side="left", padx=(P(G.S2), 0))

        # ---- 按仓库下载：知道 owner/repo 时精确下载（HF 镜像 → HF → ModelScope 依次试）
        pull = RCard(f)
        pull.pack(fill="x", pady=(P(G.S3), 0))
        prow = tk.Frame(pull.inner, bg=C.CARD)
        prow.pack(fill="x")
        tk.Label(prow, text=tr("lib.pull"), bg=C.CARD, fg=C.TEXT,
                 font=F(15, "bold")).pack(side="left")
        self.lib_pull_in = self.field(prow, placeholder=tr("lib.pullHint"))
        self.lib_pull_in.pack(side="left", fill="x", expand=True, padx=(P(G.S3), P(G.S2)))
        self.lib_pull_in.entry.bind("<Return>", lambda _e: self.lib_pull())
        self.lib_pull_b = self.btn(prow, tr("lib.pullBtn"), self.lib_pull, "primary")
        self.lib_pull_b.pack(side="left")
        # ---- 下载进度区（只在有下载 / 暂停中显示，空闲时整块不占位）
        self.lib_dl_box = tk.Frame(pull.inner, bg=C.CARD)
        self.lib_dl_bar = DlBar(self.lib_dl_box, width=520, height=8)
        self.lib_dl_bar.pack(fill="x", pady=(P(G.S2), P(4)))
        self.lib_dl_row = tk.Frame(self.lib_dl_box, bg=C.CARD)
        self.lib_dl_row.pack(fill="x")
        # 暂停/继续/取消 三颗按钮：暂停（下载中）/ 继续·取消（暂停中）
        self.lib_dl_pause_b = Btn(self.lib_dl_row, tr("lib.dlStop"), self._lib_dl_pause,
                                  "secondary", h=28)
        self.lib_dl_pause_b.pack(side="left")
        self.lib_dl_cancel_b = Btn(self.lib_dl_row, tr("lib.dlCancel"), self._lib_dl_cancel,
                                   "danger", h=28)
        self.lib_dl_cancel_b.pack(side="left", padx=(P(G.S2), 0))
        self.lib_pull_st = tk.Label(self.lib_dl_row, text="", bg=C.CARD, fg=C.TEXT3,
                                    font=F(12), anchor="w")
        self.lib_pull_st.pack(side="left", fill="x", expand=True, padx=(P(G.S2), 0))
        self.lib_dl_box.pack_forget()
        # 空闲时的说明行（下载区隐藏后仍要告诉用户数据源）
        self.lib_pull_hint = tk.Label(pull.inner, text=tr("lib.pullSources"), bg=C.CARD,
                                      fg=C.TEXT3, font=F(12), anchor="w")
        self.lib_pull_hint.pack(fill="x", pady=(P(G.S1), 0))

        # 社区榜单不再单独画条形榜：条目已经并进上面那张表（来源列写「社区」）。
        self.hot_data = None

        self._lib_fill()
        self.lib_scan_local()
        self._lib_hot_refresh()

    def _lib_root(self):
        """下载目标的基准目录：优先配置的 models_dir，其次引擎目录下的 models。"""
        d = (self.models_dir or "").strip()
        if d:
            return d
        base = getattr(self, "eng_engine_dir", None) or ""
        return os.path.join(base, "models") if base else "models"

    def _lib_target_dir(self):
        """models_dir 的绝对路径（下载目标）。相对路径按引擎目录解析。"""
        d = self._lib_root()
        if os.path.isabs(d):
            return d
        base = getattr(self, "eng_engine_dir", None) or self.engine_cwd or ""
        return os.path.join(base, d) if base else os.path.abspath(d)

    def _lib_fetch(self):
        """从引擎自带文档 models/index.md 与各模型页抓下载信息（引擎离线时返回空表）。

        docs/ 目录在引擎安装目录里，引擎没起也能读（v1.2.9 起优先直接读本地文件，
        不再依赖 /api/docs/read —— 那条路要求引擎在跑且带 API 密钥，引擎一停，
        整个模型库就只剩社区榜单，表里全是「Unknown」）。
        """
        rows = []
        try:
            idx = self._lib_doc_text("docs/models/index.md") or ""
            lines = [l.strip() for l in idx.splitlines()]
            header = None
            header_rows_found = False
            arch_row, ctx_row, pack_row, guide_row = {}, {}, {}, {}
            for l in lines:
                if not l.startswith("|"):
                    continue
                # 第一个单元格里的反引号要保留（`--kv` 之类），否则 strip("`") 会把
                # 配对反引号吃掉；其余单元格照旧去掉反引号。
                # 只按「两侧带空格的竖线」切：单元格里可能有 `a` | `b` 这种枚举（如 Reasoning effort 行），
                # 直接 split("|") 会把单元格数切多、后面所有列错位。
                cells = [c.strip() for c in re.split(r"\s\|\s", l.strip().strip("|"))]
                # 表头行是唯一「首格为空（反引号除外）且后面还有内容」的行，必须在
                # 各属性行之前先认出来 —— 旧代码把头一个属性行（Architecture id）
                # 当成了表头，模型名全变成 qwen4exp / deepseek41 这种架构 id。
                key0 = cells[0].strip().strip("`").strip() if cells else ""
                if header is None and cells and not key0 and any(c.strip() for c in cells[1:]):
                    # 表头行：整行去掉反引号（单元格里的模型名不会被当成代码样式）
                    header = [c.strip("`") for c in cells]
                    header_rows_found = bool([h for h in header[1:] if h and not h.startswith("---")])
                elif key0 == "Architecture id":
                    arch_row = {i: c.strip("`") for i, c in enumerate(cells) if i > 0}
                elif key0 == "Context":
                    ctx_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
                elif key0 == "Packs":
                    # Packs 单元格保留原样（反引号用来区分包名；只去首尾空白）
                    pack_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
                elif key0 == "Guide":
                    guide_row = {i: c.strip() for i, c in enumerate(cells) if i > 0}
            if header:
                names = header[1:] if header[0] == "" else header
                offset = 1 if header[0] == "" else 0
                for j, name in enumerate(names):
                    i = j + offset
                    if not name or name.startswith("---"):
                        continue
                    key = name.lower().replace(" ", "-").replace(".", "")
                    page = "models/" + key + ".md"
                    # 页面文件名不一定等于名字：优先用索引里 Guide 列给出的链接
                    gm = re.search(r"\(([^)#]+\.md)", guide_row.get(i, ""))
                    if gm:
                        page = "models/" + gm.group(1)
                    c = self._lib_doc_text("docs/" + page)
                    cmd, size, pack_f, repo_f = _lib_doc_pack_info(c, name, pack_row.get(i, ""))
                    rows.append({"model": name, "arch": arch_row.get(i, ""),
                                 "ctx": ctx_row.get(i, "").split(";")[0][:120],
                                 "cmd": cmd, "doc": page if c else "",
                                 "size": size, "pack_file": pack_f,
                                 "repo": repo_f,
                                 "unpub": _lib_doc_pack_unpub(c, pack_row.get(i, ""))})
            if not header_rows_found:
                # 索引文件读不到或格式不符（引擎目录还没探到、正在更新……）：
                # 不报 0 行 —— 否则 lib_rows=[] 会被当成「文档清单为空」，
                # 切回模型库页时 60 秒内不会重试，表里只剩本机已装。
                self.lbq.put(("rows_fail", True))
                return
        except Exception:
            self.lbq.put(("rows_fail", True))
            return
        self.lbq.put(("rows", rows))

    def _lib_doc_text(self, rel):
        """读一份引擎文档：先直接读本地 docs/（不需要引擎在线），读不到再走引擎接口。"""
        rel = str(rel or "").lstrip("/")
        root = ""
        try:
            root = self.eng_engine_root() or ""
        except Exception:
            root = ""
        if root:
            p = os.path.join(root, *rel.split("/"))
            if os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8", errors="replace") as f:
                        return f.read()
                except Exception:
                    pass
        # 接口用的相对路径不带 "docs/" 前缀（引擎只认 models/… 形式）
        api_rel = rel[5:] if rel.startswith("docs/") else rel
        try:
            return (self.up.get_json("/api/docs/read?path=" + urllib.parse.quote(api_rel),
                                     timeout=15).get("content") or "")
        except Exception:
            return ""

    def _lib_host_res(self):
        """显存与内存总量（GiB）：优先引擎状态，引擎不在时用启动器自己的本机探测。

        以前只读 self.M —— 引擎没连上时两者都是 None，fit_verdict 于是把每一条
        都判成「无法在本机运行」（没有显卡 / 内存不足），连本机已装好的 32 GiB 模型
        也标红。硬件不该依赖引擎在线，所以这里补上 local_hw_static() 的兜底。
        """
        hw = (self.M or {}).get("hardware") or {}
        gpus = hw.get("gpus") or []
        vram = sum((g.get("mem_total") or 0) for g in gpus) / 1073741824.0
        ram = (hw.get("ram_total") or 0) / 1073741824.0
        if not vram or not ram:
            try:
                loc = local_hw_static() or {}
                if not vram:
                    vram = sum((g.get("mem_total") or 0)
                               for g in (loc.get("gpus") or [])) / 1073741824.0
                if not ram:
                    ram = (loc.get("ram_total") or 0) / 1073741824.0
            except Exception:
                pass
        return (round(vram, 1) or None), (round(ram, 1) or None)

    def _lib_scan_dirs(self):
        """体检要扫的目录：models_dir（若配置）、引擎目录下的 models、引擎目录本身。"""
        dirs = []
        root = self._lib_target_dir()
        base = getattr(self, "eng_engine_dir", None) or ""
        for d in (root, os.path.join(base, "models") if base else "", base):
            if d and d not in dirs:
                dirs.append(d)
        return dirs

    def lib_scan_local(self):
        """本机体检：扫描本机模型目录下的 .basalt，记录体积与是否在引擎配置里。

        只扫 .basalt 文件（体积从 stat 取，不读文件内容），在后台线程跑。
        """
        def work():
            rows, seen = [], set()
            dirs = self._lib_scan_dirs()
            for d in dirs:
                try:
                    if not os.path.isdir(d):
                        continue
                    for name in sorted(os.listdir(d)):
                        if not name.lower().endswith(".basalt"):
                            continue
                        p = os.path.join(d, name)
                        if p in seen or not os.path.isfile(p):
                            continue
                        try:
                            stt = os.stat(p)
                        except OSError:
                            continue
                        seen.add(p)
                        rows.append({"file": name, "path": p, "size": stt.st_size,
                                     "alias": model_alias(name)})
                except Exception as e:
                    self.lq.put(("lines", [{"t": time.time(), "src": "gui", "lvl": "warn",
                                            "msg": f"scan models failed: {e}"}]))
            self.lbq.put(("local", rows))
        threading.Thread(target=work, daemon=True).start()

    def _lib_merge(self):
        """把本机已装、引擎文档清单、社区榜单合成一张表。

        同名条目合并成一行，标签取最具体的那个：
          · 本机有文件 → 已安装（来源写「本机」）
          · 文档清单里有 → 来源写「引擎」，可复制命令 / 在服务器下载
          · 只有社区仓库 → 来源写「社区」，可在右侧一键下载
        文档里有的按文档名；本机有但文档没提的（自己下的、改名的）也要出现在表里，
        否则用户看不到自己装了什么东西 —— 这是"体检"的意义。
        """
        vram, ram = self._lib_host_res()
        local = {model_display(r["file"]): r for r in self.lib_local}
        out, seen = [], set()

        def push(row):
            # 去重规则：本机已装永远优先 —— 同名（或同别名）的「未安装」行被本机行取代，
            # 被取代的文档/榜单行里的仓库与默认包名补到本机行上（方便查看来源）。
            if row["local"]:
                for k, ex in enumerate(out):
                    if (not ex["local"]) and (
                            model_display(row["model"]) == ex["model"]
                            or model_alias(row["model"]) == model_alias(ex["model"])):
                        row["model"] = ex["model"]
                        for kk in ("repo", "cmd", "pack_file", "doc", "arch", "ctx"):
                            if not row.get(kk) and ex.get(kk):
                                row[kk] = ex[kk]
                        out[k] = row
                        seen.add(row["model"])
                        return
                out.append(row)
                seen.add(row["model"])
                return
            if row["model"] in seen:
                # 未安装的同名行：保留先来的（文档清单优先于榜单）
                return
            out.append(row)
            seen.add(row["model"])

        def mk(name, local_row, src, size=None, est=False, extra=None):
            size = parse_size_gib(local_row["size"]) if local_row else size
            est = bool(size) and not local_row and bool(est)
            verdict, ratio, _ = fit_verdict(size, vram, ram)
            r = {"model": name, "local": bool(local_row), "src": src,
                 "path": (local_row or {}).get("path") or "",
                 "alias": (local_row or {}).get("alias") or model_alias(name),
                 "size": size, "est": est, "fit": verdict, "ratio": ratio,
                 "arch": "", "ctx": "", "cmd": "", "doc": "",
                 "repo": "", "hot": False, "downloads": 0, "stars": 0,
                 "repo_files": [], "size_known": False, "size_src": "",
                 "pack_file": "", "size_state": "", "size_packs": 0,
                 "unpub": False}
            if extra:
                r.update(extra)
            return r

        # 1) 引擎文档清单（离线也能读：_lib_fetch 直接读本地 docs/）
        for r in self.lib_rows:
            if r.get("_err"):
                continue
            name = model_display(r.get("model", ""))
            if name in seen:
                continue
            loc = local.get(name)
            cmd = r.get("cmd", "")
            # 从下载命令里取仓库 owner/repo：右侧「下载」按钮（内置下载器，镜像直链、
            # 断点续传）就是靠它工作的；以前文档行的 repo 永远为空，于是文档清单里的
            # 每一项都只能"复制命令 / 在服务器下载"，不能用内置下载器。
            mrepo = re.search(r"hf download\s+([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", cmd)
            repo = mrepo.group(1) if mrepo else (r.get("repo") or "")
            push(mk(name, loc, "local" if loc else "doc",
                    size=r.get("size"), est=False,
                    extra={"arch": r.get("arch", ""), "ctx": r.get("ctx", ""),
                           "cmd": cmd, "doc": r.get("doc", ""), "repo": repo,
                           "pack_file": r.get("pack_file", ""),
                           "unpub": bool(r.get("unpub")),
                           "size_src": "doc" if r.get("size") else ""}))
        # 2) 社区榜单（已探测到文件大小）
        for it in (self.lib_hot or []):
            ident = str(it.get("id") or "")
            name = it.get("name") or ident.partition("/")[2] or ident
            disp = model_display(name)
            # 同名合并：社区榜单里的库通常就是文档那一行的仓库，合并成一行（不重复列出）。
            # 两种别名都试：模型库显示名（model_display）或别名（model_alias）——
            # 如 "Qwen3.8-Flash-Next-Basalt" 的 display 是 "Qwen3.8-Flash-Next"（文档名）。
            _clean = disp[:-7] if disp.lower().endswith("-basalt") else disp
            _hit = next((x for x in out
                         if (x["model"] == disp
                             or x["model"] == _clean
                             or model_display(x["model"].removesuffix("-Basalt")) == _clean
                             or model_alias(x["model"]) == model_alias(name))), None)
            if _hit is not None or ident in seen or disp in seen:
                # 文档里已有同名：把仓库信息补上去，便于下载
                if _hit is not None and not _hit.get("local"):
                    x = _hit
                    if not x.get("repo"):
                        x["repo"] = ident
                        # 顺手把内置下载器的命令补齐：文档行原先只有「复制命令」
                        if not x.get("cmd") and x.get("pack_file"):
                            x["cmd"] = f"hf download {ident} {x['pack_file']} --local-dir models"
                    x["hot"] = True
                    x["downloads"] = int(it.get("downloads") or 0)
                    x["stars"] = int(it.get("stars") or 0)
                    # 合并文档行的体积/仓库后重新算「能否运行」，不沿用构造时的旧结论
                    if x.get("size"):
                        verdict, ratio, _ = fit_verdict(x["size"], vram, ram)
                        x["fit"], x["ratio"] = verdict, ratio
                    elif x.get("src") == "hub" and (it.get("size_gib") or 0) > 0:
                        x["size"] = float(it["size_gib"])
                        x["size_known"] = True
                        verdict, ratio, _ = fit_verdict(x["size"], vram, ram)
                        x["fit"], x["ratio"] = verdict, ratio
                    # 文档没给出体积的，「源」仍写引擎（文档清单），体积不拿榜单的近似值兜底：
                    # 榜单大小是仓库里最大的文件（Qwen3.8-Flash-Next 的 Q8_0 179 GiB，默认包
                    # NVFP4-DQ6_K 只有 122.6 GiB），拿它算适配/速度会错一整档。
                    # 体积交给后台仓库清单按「默认包文件名」查真实字节数。
                continue
            loc = local.get(disp)
            size = it.get("size_gib") or None
            push(mk(disp, loc, "local" if loc else "hub", size=size,
                    est=False, extra={"repo": ident, "hot": True,
                                      "downloads": int(it.get("downloads") or 0),
                                      "stars": int(it.get("stars") or 0),
                                      "size_known": bool(size),
                                      "size_src": "hub" if size else "",
                                      "basalt": it.get("basalt"),
                                      "from_search": it.get("from_search"),
                                      "arch": "", "ctx": "",
                                      "cmd": "", "doc": ""}))
        # 3) 本机有、前面没提的
        for name, loc in local.items():
            if name in seen:
                continue
            push(mk(name, loc, "local"))
        # 只有真有体积的行才参与「能否运行」排序；体积未知的排在能运行的后面，
        # 不能像以前那样一律按「可运行」的位置排进去。
        order = {(True, FIT_OK): 0, (True, FIT_TIGHT): 1, (True, FIT_SLOW): 2,
                 (True, FIT_NO): 3,
                 (False, FIT_OK): 4, (False, FIT_TIGHT): 5, (False, FIT_SLOW): 6,
                 (False, FIT_NO): 7}
        # 本机行是否已经写进引擎配置（读当前 eng_cfg，只读不写）
        try:
            _cfg = getattr(self, "eng_cfg", None)
            if _cfg is None:
                _cfg = {}
            _cfg_models = [m for m in ((_cfg or {}).get("models") or [])
                           if isinstance(m, dict) and m.get("model")]
            _cfg_keys = set()
            for m in _cfg_models:
                try:
                    _cfg_keys.add(path_key(self._model_abs(m.get("model"))))
                except Exception:
                    pass
        except Exception:
            _cfg_keys = set()
        for _r in out:
            if _r.get("local") and _r.get("path"):
                try:
                    _r["in_cfg"] = path_key(_r["path"]) in _cfg_keys
                except Exception:
                    _r["in_cfg"] = None
            else:
                _r["in_cfg"] = None
        out.sort(key=lambda x: (0 if x["local"] else 1,
                                order.get((x["local"], x["fit"]), 8 if not x.get("fit") else 6),
                                -int(x.get("downloads") or 0), x["model"]))
        self.lib_merged = out
        if hasattr(self, "lib_hw"):
            self.lib_hw.configure(text=tr("lib.hwLine", v=vram or "–", r=ram or "–",
                                          n=len(self.lib_local)))

    def _lib_size_state(self, r):
        """体积列显示「–」时，这一行到底卡在哪一环（返回 size_state 字符串；体积已知返回 ""）。

        每个「–」都必须有解释，不能什么都不提示：
          err:norepo      文档没给体积，也没有给出仓库（如 GLM-5.3-Flash，文档还明说没有已发布包）
          err:nofile      文档给了仓库和包名，但仓库里没有这个包
          err:fail        仓库查询失败（网络不通 / 401 / 空仓库）
          err:many        文档写了默认包且仓库里没有它，仓库却有多个 .basalt（不知道该显示哪个）
          err:hub         只有社区榜单行，仓库里没有可用的 .basalt
          pending         还在查仓库文件清单（查询中）
        """
        if r.get("local"):
            return ""
        repo = r.get("repo") or ""
        info = (getattr(self, "_lib_rf_err", None) or {}).get(repo)
        if r.get("size"):
            # 体积已知：只对「不是文档默认包」的来源给出说明状态
            if r.get("size_src") != "hub":
                return ""
            if info is not None and info.get("err") == "ok" and info.get("src") in ("single", "max"):
                return info["src"]
            return ""
        if not repo:
            return "err:norepo"
        if info is not None:
            err = info.get("err") or ""
            if err == "nofile":
                return "err:nofile"
            if err == "many":
                return "err:many"
            if err in ("hub", "notbasalt"):
                return "err:hub"
            if err == "ok":
                return "pending"
            return "err:fail"
        if getattr(self, "_lib_rf_busy", False):
            return "pending"
        if getattr(self, "_lib_rf_done_at", 0):
            return "err:fail"
        return ""

    def _lib_repo_fill(self, force=False):
        """后台补齐"体积未知但有仓库"的行：列仓库文件清单 → 找对应 .basalt 的真实字节数。

        文档没写体积的（如 Qwen3.8-Flash-Next 只给了包名，没说多大）、或社区榜单
        里没探到体积的，都靠自己这一步补。补到之后立刻重排表格（不重新 Merge，
        只更新 size/size_src 并重画列表），所以用户把页面开着就能眼看着「–」变成数。
        用 force=False 时同一仓库 5 分钟内不重复请求（hub_repo_files_q 自带缓存）。
        任何一项失败都静默跳过，不制造假数据 —— 但会把「查过了、没查到」的原因
        记进 _lib_rf_err（repofill 消息的 err 字段），界面据此把「–」解释清楚。
        """
        if getattr(self, "_lib_rf_busy", False) and not force:
            return
        todo = [r for r in (getattr(self, "lib_merged", None) or [])
                if r.get("repo") and not r.get("size") and not r.get("local")]
        if not todo:
            return
        self._lib_rf_busy = True
        seen_repo = {}

        def work():
            done_out = set()
            try:
                for r in todo:
                    repo = r.get("repo") or ""
                    if not repo:
                        continue
                    if repo not in seen_repo:
                        try:
                            ok, files, _err = _tk_backend.hub_repo_files_q(
                                repo, timeout=9.0, force=force)
                        except Exception:
                            ok, files = False, []
                        seen_repo[repo] = (ok, files or [])
                    ok, files = seen_repo[repo]
                    out = []
                    want = str(r.get("pack_file") or "").lower()
                    pick, fname, src = None, "", ""
                    if want:
                        for f in files:
                            if str(f.get("name", "")).lower() == want:
                                pick, fname, src = f, str(f.get("name", "")), "doc"
                                break
                    if pick is None and files:
                        # 仓库里只有一种 .basalt 包时直接用它（包名对不上时的兜底）；
                        # 有多个（如 Qwen4 的 NVFP4 与 MXFP8）不能瞎挑最大的 —— 界面上
                        # 点的「下载」会变成另一个量化档，体积也对不上。
                        bas = [f for f in files
                               if str(f.get("name", "")).lower().endswith(".basalt")
                               and int(f.get("size") or 0) > 0]
                        if len(bas) == 1:
                            pick, fname, src = bas[0], str(bas[0].get("name", "")), "single"
                        elif not want and len(bas) > 1 and r.get("src") == "hub":
                            # 社区榜单行：文档没给默认包，原来显示的是「仓库里最大的文件」。
                            # 这里沿用同一口径（最大）才和榜单一致，并注明是 max。
                            mx = max(bas, key=lambda f: int(f.get("size") or 0))
                            pick, fname, src = mx, str(mx.get("name", "")), "max"
                    if pick is not None and int(pick.get("size") or 0) > 0:
                        out.append((fname, int(pick["size"]), src))
                    bas_n = sum(1 for f in files
                                if str(f.get("name", "")).lower().endswith(".basalt")
                                and int(f.get("size") or 0) > 0)
                    key = (repo, want)
                    if out:
                        ok_err = "ok"
                    elif not ok:
                        ok_err = "fail"
                    elif bas_n == 0:
                        ok_err = "nofile" if want else "hub"
                    else:
                        # 仓库里有 .basalt，但都不是文档写的默认包（或不止一个说不清该取哪个）
                        ok_err = "many" if want else "hub"
                    if ok_err != "ok":
                        # 同一个仓库的失败只报一次（首次遇到 want 为空/非空各报一次即可）
                        if key not in done_out:
                            self.lbq.put(("repofill", (repo, "", 0, ok_err, bas_n)))
                            done_out.add(key)
                    elif key not in done_out:
                        for (fn, sz, srcc) in out:
                            self.lbq.put(("repofill", (repo, fn, sz, srcc, bas_n)))
                        done_out.add(key)
            finally:
                self._lib_rf_busy = False
                self.lbq.put(("repofill", ("", "", 0, "__done__", 0)))

        threading.Thread(target=work, daemon=True).start()

    def _lib_repo_filled(self, data):
        """lbq 的 "repofill"：把探测到的真实体积写回 lib_merged 并刷新。

        data = (repo, fname, nbytes, src_or_err, npacks)
          · src_or_err："doc"/"single"/"max" 是取到体积；"nofile"/"fail"/"many"/"hub"
            是没取到的原因（由 _lib_size_state 变成界面上的解释文案）；
            "__done__" 表示这一轮后台查询全部结束。
        """
        if not isinstance(data, (tuple, list)) or len(data) < 3:
            return
        repo, fname, nbytes = str(data[0] or ""), data[1], int(data[2] or 0)
        src = str(data[3] if len(data) > 3 else "doc")
        npacks = int(data[4] if len(data) > 4 else 0)
        if src == "__done__" or not repo:
            self._lib_rf_done_at = time.time()
            try:
                self._lib_fill()
            except Exception:
                pass
            return
        rfe = getattr(self, "_lib_rf_err", None)
        if rfe is None:
            rfe = self._lib_rf_err = {}
        size = parse_size_gib(nbytes)
        vram, ram = self._lib_host_res()
        hit = False
        if size:
            for r in (self.lib_merged or []):
                if r.get("repo") != repo or r.get("local") or r.get("size"):
                    continue
                if src == "max" and r.get("src") != "hub":
                    continue          # 社区榜单行才按「最大的文件」口径补
                if src == "single" and r.get("pack_file") \
                        and str(r.get("pack_file")).lower() != str(fname or "").lower():
                    continue          # 文档写了默认包，仓库里唯一的包却是别的：不拿它冒充
                r["size"] = size
                r["size_src"] = "hub"
                r["size_known"] = True
                r["est"] = False
                r["size_state"] = src
                r["size_packs"] = npacks
                if src != "max" and fname:
                    r["pack_file"] = fname
                verdict, ratio, _ = fit_verdict(size, vram, ram)
                r["fit"], r["ratio"] = verdict, ratio
                hit = True
        if hit:
            rfe[repo] = {"err": "ok", "src": src, "at": time.time(), "n": npacks,
                         "pack": fname}
            # 只重画，不重新 Merge（否则会把刚补到的 size 覆盖回 None）
            self._lib_fill()
        else:
            # 取到了体积但没能写回任何一行：文档写的默认包在仓库里没能对应上
            # （仓库里只有别的包 → nofile；多个包不知取哪个 → many）。
            # 记成明确原因，界面把那行的「–」换成解释，而不是停留在「失败」。
            why_err = {"single": "nofile", "max": "hub"}.get(src, src)
            rfe[repo] = {"err": why_err, "src": "", "at": time.time(), "n": npacks}
            try:
                self._lib_fill()
            except Exception:
                pass

    def _lib_doc_size(self, r):
        """文档行里没有体积信息 → 返回 None。

        以前这里按「参数量 B × 0.62」猜一个数（Qwen4-35B-A3B → 21.7 GiB，实际 32.0 GiB），
        而文档表格的 Context 列里又常带 "default 8,192; ... up to 1,048,576" —— 那个正则
        找的是数字后面跟 "GB" 的体积写法，找不到 "GB"，于是几乎所有模型都落到"猜"的分支；再拿这个编出来的
        数去算「本机适配 / 预计解码」就等于瞎猜。v1.2.9 起体积只取两个可核来源：
        仓库文件清单（hub_repo_files，真实字节数）与模型文档正文里明确写的包体积
        （由 _lib_merge 从 doc 页面读取）。都没有就是 None，表里显示「–」。
        """
        return None

    def lib_refresh(self):
        """刷新：重新扫本机 + 重抓引擎文档清单 + 重拉社区榜单（强制刷新）。"""
        try:
            local_hw_static()          # 预热硬件缓存，避免在线程里起子进程
        except Exception:
            pass
        # 刷新时把上次的体积查询失败记录清掉，让「–」行重新查一遍
        self._lib_rf_err = {}
        self._lib_rf_done_at = 0
        self.lib_scan_local()
        if not self.lib_fetching:
            self.lib_fetching = True
            threading.Thread(target=self._lib_fetch, daemon=True).start()
        self._lib_hot_refresh(force=True)
        self._lib_repo_fill(force=True)

    def _lib_set_filter(self, key):
        """筛选胶囊：all / installed / community。"""
        self.lib_filter = None if key in ("all", None, "") else key
        self._lib_fill()

    def _lib_done(self, rows):
        self.lib_fetching = False
        self.lib_rows = rows
        self.lib_at = time.time()
        self._lib_fill()
        self._lib_repo_fill()

    def _lib_fill(self):
        if not hasattr(self, "lib_tv"):
            return
        self._lib_merge()
        for i in self.lib_tv.get_children():
            self.lib_tv.delete(i)
        fit_txt = {FIT_OK: tr("lib.fit.ok"), FIT_TIGHT: tr("lib.fit.tight"),
                   FIT_SLOW: tr("lib.fit.slow"), FIT_NO: tr("lib.fit.no")}
        src_txt = {"local": tr("lib.src.local"), "doc": tr("lib.src.doc"),
                   "hub": tr("lib.src.hub")}
        # 速度区间要按内存余量下调； ram 在 _lib_merge 里是局部变量，这里取一次
        _vram_host, _ram_host = self._lib_host_res()
        rows = []
        kw_on = bool(getattr(self, "lib_search_kw", ""))
        for r in self.lib_merged:
            if kw_on and not r.get("from_search"):
                continue          # 搜索时只给搜到的结果，别把本机其它模型混进来
            if self.lib_filter == "installed" and not r.get("local"):
                continue
            if self.lib_filter == "community" and r.get("src") != "hub":
                continue
            rows.append(r)
        self.lib_shown = rows
        for i, r in enumerate(rows):
            tags = []
            # 重画前先按最新查询记录重算体积状态（后台结果可能刚回来）
            if not r.get("size") and not r.get("local"):
                r["size_state"] = self._lib_size_state(r)
            # 只有"不可行"挂红字；其余档位靠文字说明，不整行染色
            if r.get("fit") == FIT_NO or r.get("basalt") is False:
                tags.append(FIT_NO)
            if r.get("local"):
                tags.append("installed")
            # 速度：已装模型按真身体积推算；未装的只在体积已知时才估，且带 ~。
            speed = (fit_speed_hint(r.get("ratio"), None,
                                    (_ram_host - _RAM_FLOOR) if _ram_host else None,
                                    r.get("size")) if r.get("size") else "")
            speed_txt = (("~" if (speed and not r.get("local")) else "")
                         + f"{speed} t/s") if speed else "–"
            if r.get("basalt") is False:
                speed_txt = "–"           # 不是 basalt 格式，谈不上跑多快
            # 体积列：本机实测（精确）、仓库文件清单/文档实数（带 *）、都没有 →「–」。
            # 不再显示「未知」或按参数量猜的数 —— 两者都会让用户不知道这个数能不能信。
            # 单位写 GiB：文件里是 34,384,266,513 字节，按 1024³ 除得 32.0，
            # 按 1000³ 除得 34.4 —— 只写 "GB" 会让人以为数字算错了。
            if r.get("size"):
                if r.get("local"):
                    sz = f"{r['size']:.1f} GiB"
                elif r.get("size_src") in ("doc", "hub"):
                    sz = f"{r['size']:.1f} GiB*"
                else:
                    sz = f"~{r['size']:.1f} GiB"
            else:
                # 不再只放一个「–」什么都不说：把原因写进单元格（短文案）
                _st = self._lib_size_state(r)
                r["size_state"] = _st or r.get("size_state") or ""
                sz = _lib_size_badge(_st)
                if not sz:
                    if r.get("basalt") is False:
                        sz = tr("lib.fit.notBasalt")
                    elif not r.get("repo"):
                        sz = tr("lib.sizeNoRepoShort") if r.get("src") in ("doc", "local") else "–"
                    else:
                        sz = tr("lib.sizeChecking")
                r["size_badge"] = sz
            if r.get("size"):
                r["size_badge"] = ""
            fit_t = (tr("lib.fit.notBasalt") if r.get("basalt") is False
                     else fit_txt.get(r.get("fit"), "–"))
            self.lib_tv.insert("", "end", iid=str(i), tags=tuple(tags), values=(
                r["model"],
                tr("lib.local.yes") if r.get("local") else tr("lib.local.no"),
                src_txt.get(r.get("src"), r.get("src") or "–"),
                sz,
                fit_t,
                speed_txt))
        self.lib_stat.configure(text=tr("lib.updated", t=hms(self.lib_at)) if self.lib_at else "")
        self._lib_name_w = None
        self._lib_fit_names()
        # 表格高度按行数收：写死 height=11 时只有 9 个模型就空出两行白，
        # 卡片底下像被截断了一块。上下限控制在 3…14 行，太少显得空、
        # 太多会把下面的命令与按钮挤出可视区。
        try:
            _n = max(3, min(14, max(len(rows), 1)))
            if int(self.lib_tv.cget("height")) != _n:
                self.lib_tv.configure(height=_n)
        except Exception:
            pass
        # 默认选中第一行。之前不选，右侧面板就整片显示"—"，用户看到的
        # 是"一大片空白"—— 明明有内容，只是没被触发。
        if rows and not self.lib_tv.selection():
            try:
                self.lib_tv.selection_set("0")
                self.lib_tv.focus("0")
            except Exception:
                pass
        self._lib_select()
        # 表格为空时在 lib_detail 给一句原因（筛选空 / 榜单不可达 / 榜单在抓）
        if not rows and hasattr(self, "lib_detail"):
            if self.lib_filter:
                msg = tr("lib.mask.empty")
            elif getattr(self, "lib_hot_busy", False):
                msg = tr("lib.hotLoading")
            elif getattr(self, "lib_hot_error", ""):
                msg = tr("lib.hotOff", e=self.lib_hot_error[:90])
            else:
                msg = ""
            if msg:
                self.lib_detail.configure(text=msg)
                if not self.lib_detail.winfo_manager():
                    self.lib_detail.pack(fill="x", pady=(P(G.S2), 0), before=self.lib_bar)
            else:
                self.lib_detail.pack_forget()

    def _lib_fit_names(self, _e=None):
        """模型名列按当前列宽截断并补省略号。

        Treeview 只会把超宽的文字裁掉，不加省略号 —— 「Qwen4-35B-A3B-Abliterated-Bas」
        看上去像一个完整的名字，用户想不到右边还藏着半截。列是弹性的，窗口一拉宽
        就得重算，所以按列宽变化重排；只改单元格文字、不重建行，重建会丢选中项。

        可用宽度从表格控件的实际宽度减去其余各列算出，不读模型列自己的 width：
        那一列是 stretch 的，控件刚拿到尺寸时它还停在初始值，读出来会把名字
        按一个还没生效的窄宽度截断。
        """
        if not hasattr(self, "lib_tv"):
            return
        tv = self.lib_tv
        try:
            W = int(tv.winfo_width())
        except Exception:
            return
        if W <= 1 or W == getattr(self, "_lib_name_w", None):
            return
        try:
            others = sum(int(tv.column(c, "width"))
                         for c in ("local", "src", "size", "fit", "speed"))
        except Exception:
            return
        self._lib_name_w = W
        room = max(60.0, (W - others - P(18)) / S)
        for i, r in enumerate(getattr(self, "lib_shown", None) or ()):
            iid = str(i)
            try:
                if tv.exists(iid):
                    tv.set(iid, "model", fit_text(r["model"], room, 13))
            except Exception:
                pass

    def _lib_select(self, _e=None):
        sel = self.lib_tv.selection()
        shown = getattr(self, "lib_shown", None) or getattr(self, "lib_merged", [])
        r = shown[int(sel[0])] if sel and int(sel[0]) < len(shown) else {}
        self.lib_cur = r
        self._lib_panel(r)
        # 命令在下方单行显示（表格里不放，省宽度）；社区条目没有命令，写仓库名
        if r.get("cmd"):
            self.lib_cmd.configure(text=r["cmd"])
        elif r.get("repo"):
            self.lib_cmd.configure(text="repo  " + r["repo"])
        else:
            self.lib_cmd.configure(text=tr("lib.none") if r else "")
        # 表格下方只留一句"这对你意味着什么"；明细都在右侧面板里
        parts = []
        if r.get("fit"):
            parts.append(f"{tr('lib.' + r['fit'])} — {tr('lib.' + r['fit'] + '.why')}")
        if r.get("est"):
            parts.append(tr("lib.sizeEst"))
        elif r.get("size_src") == "hub" and not r.get("local"):
            parts.append(tr("lib.sizeFromHub"))
        elif r.get("size_src") == "doc" and not r.get("local"):
            parts.append(tr("lib.sizeDoc"))
        _why = self._lib_size_why(r)
        if _why:
            parts.append(_why)
        # 只在有内容时占位：空标签压在表格下面会留一条无解释的空白
        if parts:
            self.lib_detail.configure(text=" \u00b7 ".join(parts))
            self.lib_detail.pack(fill="x", pady=(P(G.S2), 0), before=self.lib_bar)
        else:
            self.lib_detail.pack_forget()
        has_cmd = bool(r.get("cmd"))
        has_repo = bool(r.get("repo"))
        for w, on in ((self.lib_b_copy, has_cmd), (self.lib_b_run, bool(has_cmd or has_repo)),
                      (self.lib_b_doc, bool(r.get("doc")))):
            try:
                w.set_enabled(on)
            except Exception:
                pass
        try:
            self.lib_b_run.set_text(tr("lib.dl") if (has_repo and not has_cmd) else tr("lib.run"))
        except Exception:
            pass
        # 按钮行整行收起：没有可执行动作时，三个灰按钮只是噪音
        if has_cmd or r.get("doc") or has_repo:
            if not self.lib_brow.winfo_manager():
                self.lib_brow.pack(fill="x", pady=(P(G.S1), 0))
        else:
            self.lib_brow.pack_forget()

    def _lib_size_why(self, r):
        """体积显示「–」或不是文档默认值时，给一句完整解释（表格下方与右侧面板共用）。"""
        if not r or r.get("local"):
            return ""
        stt = self._lib_size_state(r) or r.get("size_state") or ""
        if r.get("size"):
            if stt == "max":
                return tr("lib.sizeNotFound")
            if stt == "single" and r.get("size_src") == "hub" and r.get("pack_file"):
                return tr("lib.sizeSingle", pack=r.get("pack_file"))
            return ""
        if r.get("basalt") is False:
            return ""
        return {
            "err:norepo": tr("lib.sizeNoRepo"),
            "err:nofile": tr("lib.sizePackMissing"),
            "err:fail": tr("lib.sizeRepoFail"),
            "err:many": tr("lib.sizeManyPacks", pack=r.get("pack_file") or "?",
                            n=self._lib_rf_n(r)),
            "err:hub": tr("lib.sizeNotFound"),
            "pending": tr("lib.sizeChecking"),
        }.get(stt, "")

    def _lib_rf_n(self, r):
        """该行仓库里的 .basalt 包数（查过才有；没有就写「多」）。"""
        info = (getattr(self, "_lib_rf_err", None) or {}).get(r.get("repo") or "")
        n = int((info or {}).get("n") or r.get("size_packs") or 0)
        return str(n) if n else ("多" if LANG == "zh" else "several")

    def _lib_panel(self, r):
        """右侧详情面板：把选中模型的可核事实摊开。

        这些字段本来就都在 self.lib_merged 里（别名、架构、上下文、体积、适配比例），
        只是原来挤在表格下方一行里、把页面撑长。放右侧既填了那片空白，
        也让"表格是什么"和"选中项是什么"一左一右各就各位。
        """
        if not r:
            # 空状态不摆一排"—"。把本机实测能力填进去：
            # 这是本页面唯一能给出的、与"选哪个模型"直接相关的硬数据。
            self.lib_p_name.configure(text=tr("lib.pickHint"), fg=C.TEXT3)
            self.lib_p_sub.configure(text=tr("lib.pickSub"))
            vram, ram = self._lib_host_res()
            rows = self.lib_p_rows
            rows["alias"].configure(text=tr("lib.p.hostVram", v=f"{vram:.1f} GiB" if vram else "–"))
            rows["arch"].configure(text=tr("lib.p.hostRam", v=f"{ram:.1f} GiB" if ram else "–"))
            n_local = sum(1 for x in (getattr(self, "lib_merged", []) or []) if x.get("local"))
            rows["ctx"].configure(text=tr("lib.p.hostModels", n=n_local))
            ok = sum(1 for x in (getattr(self, "lib_merged", []) or []) if x.get("fit") == FIT_OK)
            rows["size"].configure(text=tr("lib.p.hostFits", n=ok))
            rows["fit"].configure(text="–")
            self.lib_p_metric.configure(text=tr("lib.p.hostHint"))
            self.lib_p_note.configure(text="")
            self.lib_p_hint.configure(text="")
            self.lib_p_dl.pack_forget()
            self.lib_p_act.pack_forget()
            for _w in ("lib_p_src", "lib_p_find"):
                try:
                    getattr(self, _w).pack_forget()
                except Exception:
                    pass
            return
        self.lib_p_name.configure(text=r.get("model") or "–", fg=C.TEXT)
        if r.get("local"):
            if r.get("in_cfg") is False:
                self.lib_p_sub.configure(text=tr("lib.p.installed") + "  ·  " + tr("lib.p.inCfgNo"))
            else:
                self.lib_p_sub.configure(text=tr("lib.p.installed") + "  ·  " + tr("lib.p.inCfg"))
        else:
            self.lib_p_sub.configure(text=tr("lib.p.notInstalled"))
        rows = self.lib_p_rows
        rows["alias"].configure(text=r.get("alias") or "–")
        rows["arch"].configure(text=r.get("arch") or "–")
        # 这一行的 ctx 是从上游模型文档的表格里原样抄的（如「default 8,192」），
        # 说的是**该模型文档给的默认值**，不等于本机配置里实际跑的值
        # （顶栏可能写着 ctx 262144）。不说明会被当成同一个数。
        # 文档没写（或只有「the pack's own context_length」这种空话）→ 写「文档未给出」，
        # 不再把英文半句话原样丢给用户。
        _ctx = r.get("ctx") or ""
        if not _ctx or not re.search(r"\d", _ctx):
            if r.get("src") in ("doc", "local") and r.get("doc"):
                rows["ctx"].configure(text=tr("lib.ctxUnspec"))
            else:
                rows["ctx"].configure(text="–")
        else:
            rows["ctx"].configure(text=tr("lib.ctxFromDoc", v=_ctx))
        # 体积：本机实测 / 仓库实数（带 *，下方注明来源）/ 都没有 →「–」
        sz = "–"
        if r.get("size"):
            if r.get("local"):
                sz = f"{r['size']:.1f} GiB"
            elif r.get("size_src") in ("doc", "hub"):
                sz = f"{r['size']:.1f} GiB*"
            else:
                sz = ("~" if r.get("est") else "") + f"{r['size']:.1f} GiB"
        rows["size"].configure(text=sz)
        if r.get("basalt") is False:
            rows["fit"].configure(text=tr("lib.fit.notBasalt"))
            self.lib_p_metric.configure(text="")
        else:
            rows["fit"].configure(
                text={FIT_OK: tr("lib.fit.ok"), FIT_TIGHT: tr("lib.fit.tight"),
                      FIT_SLOW: tr("lib.fit.slow"), FIT_NO: tr("lib.fit.no")}.get(
                          r.get("fit"), "–"))
        # 适配一行给具体数字：显存能占多少比例、预计多少 tok/s
        vram, ram = self._lib_host_res()
        if r.get("fit"):
            pct = round((r.get("ratio") or 0) * 100)
            self.lib_p_metric.configure(
                text=tr("lib.fit.detail", v=vram or "–", r=ram or "–", p=pct,
                        s=fit_speed_hint(r.get("ratio"), None,
                                         (ram - _RAM_FLOOR) if ram else None,
                                         r.get("size"))))
        else:
            self.lib_p_metric.configure(text="")
        note = []

        if r.get("size_src") == "hub" and not r.get("local"):
            note.append(tr("lib.sizeFromHub"))
        elif r.get("size_src") == "doc" and not r.get("local"):
            note.append(tr("lib.sizeDoc"))
        if r.get("est"):
            note.append(tr("lib.sizeEst"))
        _why = self._lib_size_why(r)
        if _why:
            note.append(_why)
        if r.get("downloads"):
            # 社区榜单接口给的这个数实际是「读取量 / 下载量合计」（API 字段 downloadCount 是读文件次数，
            # 作者自己第一次上传就能把它顶到上万），所以标「读取量」而不是「下载」。
            note.append(tr("lib.near") + " " + num(r["downloads"]))
        self.lib_p_note.configure(text=" \u00b7 ".join(note))
        # 社区条目：右侧给下载主按钮；本机已装的条目给「加入引擎配置 / 定位 / 删除」
        if r.get("repo") and not r.get("local"):
            if r.get("basalt") is False:
                # GGUF / transformers 之类的仓库：拉下来引擎也跑不了。与其让人
                # 花几十分钟下几十 GB 再发现用不了，不如现在就说清楚、不给按钮。
                self.lib_p_hint.configure(text=tr("lib.p.notBasalt", repo=r["repo"]),
                                          fg=C.ORANGE_T)
                self.lib_p_dl.pack_forget()
                self.lib_p_act.pack_forget()
                return
            self.lib_p_hint.configure(text=tr("lib.p.notInstalled") + "  ·  " + r["repo"],
                                      fg=C.TEXT3)
            self.lib_p_dl.pack(anchor="w", pady=(P(G.S1), 0))
            self.lib_p_src.pack(anchor="w", pady=(P(G.S1), 0))
            self.lib_p_find.pack(anchor="w", pady=(P(G.S1), 0))
            self.lib_p_act.pack_forget()
            self._lib_src_paint()
        elif r.get("path"):
            # 240 = 详情面板的文字宽度（wraplength=P(right_w - 60)）
            self.lib_p_hint.configure(text=wrap_path(r["path"], 240, 12), fg=C.TEXT3)
            self.lib_p_dl.pack_forget()
            for _w in ("lib_p_src", "lib_p_find"):
                try:
                    getattr(self, _w).pack_forget()
                except Exception:
                    pass
            if r.get("in_cfg") is False:
                self.lib_p_use.set_text(tr("models.offUse"))
                self.lib_p_use.set_enabled(True)
            else:
                self.lib_p_use.set_text(tr("models.offUsed"))
                self.lib_p_use.set_enabled(False)
            self.lib_p_act.pack(fill="x", pady=(P(G.S1), 0))
        else:
            self.lib_p_hint.configure(text="")
            self.lib_p_dl.pack_forget()
            for _w in ("lib_p_src", "lib_p_find"):
                try:
                    getattr(self, _w).pack_forget()
                except Exception:
                    pass
            self.lib_p_act.pack_forget()

    def _lib_cur_path(self):
        r = getattr(self, "lib_cur", {}) or {}
        return r.get("path") or ""

    def _engine_running_for_dl(self):
        """引擎当前是否在跑（用于在确认框/完成提示里说明“需要重启才生效”）。"""
        try:
            st = getattr(self, "engine_state", "") or ""
            if st in ("running", "starting"):
                return True
            M = getattr(self, "M", None)
            return bool(M and (M.get("live") or M.get("models")))
        except Exception:
            return False

    def _lib_install_downloaded(self, path):
        """下载完成后自动「安装」：把新权重写进引擎配置，并在表格里把它选中。

        此前下载完成只重扫本机，新文件虽然出现在「已安装」里，但引擎
        配置里没有它 —— 用户还要自己选中、再点「加入引擎配置」才认得。
        这一步把它合成一个动作：下载即安装。写配置不弹任何阻塞框；写不进去
        就把原因写进状态行，绝不悄悄吞掉。
        """
        path = str(path or "")
        if not path or not os.path.isfile(path):
            return
        self._lib_pull_msg(tr("lib.startAuto"))
        ok, _msg = self._lib_auto_add_cfg(path)
        if ok:
            # 让这张表立刻反映「已安装」：把该文件并入 lib_local（下一次本机重扫会覆盖成同样内容）
            try:
                if not any(path_key(r.get("path", "")) == path_key(path) for r in self.lib_local):
                    self.lib_local.append({
                        "file": os.path.basename(path), "path": path,
                        "size": os.path.getsize(path),
                        "alias": model_alias(os.path.basename(path))})
            except Exception:
                pass
            try:
                self._lib_merge()
                if hasattr(self, "lib_tv"):
                    self._lib_fill()
            except Exception:
                pass
            self._lib_select_model(os.path.splitext(os.path.basename(path))[0])

    def _lib_select_model(self, key):
        """把合并表里 model 名含 key 的那一行选中（表格重建后选中会丢）。"""
        key = str(key or "").lower()
        try:
            shown = getattr(self, "lib_shown", None) or []
            for i, r in enumerate(shown):
                if key and key in str(r.get("model") or "").lower():
                    self.lib_tv.selection_set(str(i))
                    self.lib_tv.focus(str(i))
                    self.lib_tv.see(str(i))
                    self._lib_select()
                    break
        except Exception:
            pass

    def _lib_auto_add_cfg(self, path):
        """把 path 对应的权重条目写进引擎配置，返回 (ok, err)。

        与「加入引擎配置」按钮（_models_off_add）同一套写盘口径：先重读配置，
        追加不重复的条目，留 .bak，原子替换；区别是这条路径上不弹确认框。
        失败时把配置恢复原样，不留下半截改动。
        """
        name = os.path.basename(path)
        try:
            self.eng_load()
            if getattr(self, "eng_cfg", None) is None:
                e = getattr(self, "eng_cfg_err", "") or tr("eng.cfgMissing")
                msg = tr("lib.dlDoneNotAdded", name=name, e=e[:80])
                self._lib_pull_msg(msg, C.ORANGE_T)
                return False, msg
            cfg = self.eng_cfg
            models = cfg.setdefault("models", [])
            rel = self._model_rel(path)
            target = path_key(self._model_abs(rel))
            hit = next((m for m in models if isinstance(m, dict) and m.get("model")
                        and path_key(self._model_abs(m.get("model"))) == target), None)
            if hit is not None:
                # 已经在配置里：不重复追加，直接算已安装
                self._lib_pull_msg(tr("lib.dlDoneInstalled", name=name), C.GREEN_T)
                self._lib_refresh_after_add()
                return True, ""
            entry = {"alias": os.path.splitext(name)[0], "model": rel}
            models.append(entry)
            ok = False
            try:
                ok = bool(self.eng_save(ask=False))
            finally:
                if not ok:
                    try:
                        models.remove(entry)
                    except ValueError:
                        pass
            if not ok:
                # 写盘被拒（如其它条目指向不存在的文件时 eng_save 会拒绝保存）
                msg = tr("lib.dlDonePending", name=name)
                self._lib_pull_msg(msg, C.ORANGE_T)
                self._toast(msg, 3600)
                return False, msg
            self._models_dirty = True
            if self._engine_running_for_dl():
                self._lib_pull_msg(tr("lib.dlDoneRestart", name=name), C.ORANGE_T)
                try:
                    self._toast(tr("lib.dlDoneRestart", name=name), 4200)
                except Exception:
                    pass
            else:
                self._lib_pull_msg(tr("lib.dlDoneInstalled", name=name), C.GREEN_T)
                self._toast(tr("models.offDone", name=name), 3200)
            self._lib_refresh_after_add()
            return True, ""
        except Exception as e:
            msg = tr("lib.dlDoneNotAdded", name=name, e=str(e)[:80])
            self._lib_pull_msg(msg, C.ORANGE_T)
            return False, msg

    def _lib_refresh_after_add(self):
        """配置写完后的界面回执：模型页 / 引擎页的数据也顺手刷新一下。"""
        fn = getattr(self, "_models_after_off_add", None)
        if callable(fn):
            try:
                fn(os.path.basename(getattr(self, "eng_cfg_path", "") or ""))
            except Exception:
                pass
        try:
            if hasattr(self, "eng_refresh"):
                self.eng_scan_models()
                self.eng_refresh(collect=False)
        except Exception:
            pass
        try:
            if hasattr(self, "lib_tv"):
                self._lib_merge()
                self._lib_fill()
        except Exception:
            pass

    def _lib_use_cur(self):
        """把选中的本机权重文件写进引擎配置。"""
        p = self._lib_cur_path()
        if p:
            self._models_off_add(self._model_rel(p))
            self.lib_scan_local()

    def _lib_reveal_cur(self):
        p = self._lib_cur_path()
        if p:
            reveal(p)

    def _lib_del_cur(self):
        p = self._lib_cur_path()
        if not p:
            return
        self.eng_del_file(p, os.path.basename(p))
        self.lib_scan_local()

    def lib_copy(self):
        cmd = (getattr(self, "lib_cur", {}) or {}).get("cmd") or ""
        if cmd:
            self._copy(cmd)

    def lib_run(self):
        cmd = (getattr(self, "lib_cur", {}) or {}).get("cmd") or ""
        cur = getattr(self, "lib_cur", {}) or {}
        if not cmd:
            # 只有社区仓库没有文档命令：走内置下载器（镜像直链、断点续传）
            if cur.get("repo"):
                self._lib_dl_start(cur["repo"], None, cur.get("fit"))
            return
        # 下载前把适配结论摆出来：装了跑不动，不如先知道
        ask = tr("lib.runAsk", cmd=cmd)
        _why = {FIT_NO: "lib.fit.no.why", FIT_TIGHT: "lib.fit.tight.why",
                FIT_SLOW: "lib.fit.slow.why"}.get(cur.get("fit"))
        if _why:
            ask = tr("lib.delAskVerdict", v=tr(_why)) + "\n\n" + ask
        if not mb.askyesno(tr("lib.run"), ask):
            return
        self._eng_log(tr("lib.runAsk", cmd=cmd))
        self.lib_pull_st.configure(text=tr("lib.started"), fg=C.TEXT3)

        def go():
            try:
                r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                   errors="replace", creationflags=_NO_WINDOW,
                                   cwd=getattr(self, "eng_engine_dir", None) or None)
                for line in (r.stdout or "").splitlines()[-200:]:
                    self._eng_log(line)
                if r.returncode:
                    self._eng_log(f"hf download exit {r.returncode}", "warn")
                    self.lbq.put(("pullmsg", tr("lib.pullFail", e=f"exit {r.returncode}")))
                else:
                    self.lbq.put(("pullmsg", tr("lib.started")))
            except Exception as e:
                self._eng_log(f"hf download failed: {e}", "error")
                self.lbq.put(("pullmsg", tr("lib.pullFail", e=str(e))))
        threading.Thread(target=go, daemon=True).start()

    # ---------- 下载：社区仓库 / 手填仓库名 ----------
    def _lib_pull_msg(self, text, color=None):
        try:
            self.lib_pull_st.configure(text=text, fg=color or C.TEXT3)
            self._lib_pull_msg_last = (text, color)
        except Exception:
            pass
        # 下载区收起时（空闲 / 完成 / 失败），把提示写回上方那行常驻说明，
        # 否则文字落在隐藏的框里用户看不到（如「下载完成，已写入引擎配置」）。
        try:
            hint = getattr(self, "lib_pull_hint", None)
            if hint is not None and hasattr(self, "lib_dl_box") \
                    and not self.lib_dl_box.winfo_manager() and text:
                hint.configure(text=text, fg=color or C.TEXT3)
        except Exception:
            pass

    def _lib_post_done(self, name, dest, total):
        """下载收尾（在 UI 线程）：核对文件大小 → 记下刚下载的文件名 → 让表格重扫。

        放在这里而不是下载线程里做，是因为「加入引擎配置」必须等本机重扫
        把新文件列出来之后才能选中它；两条消息走同一个队列，顺序才可控。
        """
        p = os.path.join(dest, name)
        try:
            got = os.path.getsize(p)
        except OSError:
            got = -1
        if total and got != total:
            self._lib_pull_msg(tr("lib.dlFail", e=f"size mismatch {got} != {total}"), C.ORANGE_T)
            self._lib_just_done = ""
            return
        self._lib_just_done = name
        self._lib_pending_add = p
        self.lib_scan_local()

    def _lib_dl_ui(self, kind, data):
        """lbq 里与下载/体检相关的消息统一在这里落到界面。

        每条消息都带一个「出处」标记 who（本次下载的序号 lib_dl_seq，0 表示与本次无关的
        老消息）：不是当前这一次的消息一律丢弃 —— 否则「暂停→继续→取消」这种连续操作里，
        旧线程留在队列里的「已暂停」「已完成」会把新状态盖掉。
        """
        who = 0
        _has_who = False          # 这条消息末尾到底有没有带序号
        if kind in ("pullmsg", "pullpct", "pullreset", "pulldone"):
            if isinstance(data, (tuple, list)) and data:
                last = data[-1]
                if isinstance(last, bool) or not isinstance(last, (int, float)):
                    who = 0
                else:
                    who = int(last)
                    _has_who = True
            elif isinstance(data, dict):
                who = int(data.get("who") or 0)
                _has_who = True
        cur = int(getattr(self, "lib_dl_seq", 0) or 0)
        # 带序号的：不是当前这一次就直接丢（防止旧线程的「已暂停」「已完成」盖掉新状态）。
        # 不带序号的（旧格式 / 拉取阶段的失败提示）：照常处理，否则「仓库查询失败」之类的
        # 提示会被误当成过期消息吃掉，用户什么也看不到。
        if kind in ("pullmsg", "pullpct", "pullreset", "pulldone") and _has_who and who != cur:
            return

        if kind == "pullmsg":
            col = C.TEXT2
            tag = ""
            _txt = ""
            if isinstance(data, (tuple, list)):
                _txt = data[0]
                col = data[1] if len(data) > 1 else C.TEXT2
                tag = str(data[2]) if len(data) > 2 else ""
            else:
                _txt = data
            if tag.startswith("paused:"):
                self._lib_pull_msg(str(_txt), col)
                self.lib_pulling = False
                self.lib_dl_phase = "paused"
                self.lib_dl_stop = None
                try:
                    self.lib_dl_have = int(tag.split(":", 1)[1] or 0)
                except Exception:
                    pass
                _ctx = getattr(self, "lib_dl_ctx", None)
                if isinstance(_ctx, dict):
                    _ctx["paused"] = True
                self._lib_dl_busy_btn(False)
                self._lib_dl_ui_refresh()
                self._lib_dl_draw(force=True)
                return
            self._lib_pull_msg(str(_txt), col)
            self.lib_pulling = False
            if tag == "done:ok":
                # 下载线程刚报完成：保持「完成」字样，等 pulldone → 本机重扫 → 写配置 的
                # 回执来覆盖状态行（这段空窗期里别把状态行清成空白）
                self.lib_dl_phase = "done"
                self._lib_dl_done_pending = True
                self._lib_dl_busy_btn(False)
                self.lib_dl_stop = None
            elif tag.startswith("cancel:"):
                self.lib_dl_phase = "idle"
                self.lib_dl_ctx = None
                self.lib_dl_stop = None
                self.lib_dl_cancel = False
                self.lib_dl_have = 0
                self.lib_dl_pct = 0
                self._lib_dl_ui_refresh()
            else:
                self.lib_dl_phase = "idle"
                self.lib_dl_ctx = None
                self.lib_dl_stop = None
                self._lib_dl_ui_refresh()
            self._lib_busy_set(False)
        elif kind == "pullpct":
            # data = (have, total, pct, who)；老格式只有一个百分数时兼容
            if isinstance(data, (tuple, list)):
                have = int(data[0] or 0) if len(data) > 0 else 0
                tot = int(data[1] or 0) if len(data) > 1 else 0
                pct = int(data[2] if len(data) > 2 else (have * 100 / tot if tot else 0))
            else:
                pct, have, tot = int(data or 0), 0, 0
            _ph = getattr(self, "lib_dl_phase", "idle")
            if _ph not in ("downloading", "pausing"):
                # 只认当前这一次下载的进度：paused / pausing_cancel / idle 时迟到的进度
                # 一律丢弃，不能把暂停/取消状态盖掉。
                return
            # 先记数、后绘制：_lib_dl_draw 有 0.12 s 节流，被节流时不会重绘，但这里的
            # have/total/pct 必须留下 —— 点「暂停」的那一刻要靠它们给出已下字节。
            # pausing 态（刚点暂停）也收：线程还会把在路上的一块读完并回调一次。
            self.lib_dl_have = have
            self.lib_dl_total = tot
            self.lib_dl_pct = pct
            if _ph == "downloading":
                self._lib_dl_draw(now=time.time())
        elif kind == "pullask":
            # 只负责把「列目录」阶段收尾并弹确认框：真正起下载线程在 _lib_pull_confirm
            # 里做（它自己会 +1 序号）。这里若先起一次再等确认，会连下两次 —— 所以
            # 只有确认框返回后由 _lib_pull_confirm 起，且它内部会写 lib_dl_phase。
            repo, target, fit, nfiles = data[:4]
            self.lib_pulling = False
            self._lib_busy_set(False)
            self.lib_dl_phase = "idle"
            self._lib_pull_confirm(repo, target, fit, nfiles)
        elif kind == "pullreset":
            self.lib_pulling = False
            # 只有确实空闲（idle）才把拉取按钮放回来；暂停态/收尾态由 _lib_dl_ui_refresh 决定
            self._lib_busy_set(self.lib_dl_phase != "idle")
            if self.lib_dl_phase == "idle":
                self.lib_dl_stop = None
            self._lib_dl_ui_refresh()
        elif kind == "scanlocal":
            self.lib_scan_local()
            if hasattr(self, "lib_tv"):
                self._lib_fill()
        elif kind == "pulldone":
            # 下载完成：核对大小 → 本机重扫 → 重扫结果回来（local）后自动写进引擎配置
            self._lib_dl_done_pending = False
            self.lib_dl_phase = "idle"
            self.lib_dl_ctx = None
            self._lib_dl_ui_refresh()
            self._lib_post_done(*data[:3])
        elif kind == "local":
            self.lib_local = data or []
            if hasattr(self, "lib_tv"):
                self._lib_fill()
                self._lib_repo_fill()
            _pend = getattr(self, "_lib_pending_add", "")
            if _pend:
                self._lib_pending_add = ""
                self._lib_install_downloaded(_pend)
        elif kind == "srcfound":
            self._lib_src_paint()
        elif kind == "repofill":
            self._lib_repo_filled(data)

    # ---------- 下载进度 / 暂停 / 继续 / 取消 ----------
    def _lib_dl_busy_btn(self, on):
        """下载进行中：禁用「拉取」按钮，暂停/取消按钮可用。"""
        try:
            self.lib_pull_b.set_enabled(not on)
        except Exception:
            pass
        try:
            if hasattr(self, "lib_p_dl"):
                self.lib_p_dl.set_enabled(not on)
        except Exception:
            pass

    def _lib_dl_ui_refresh(self):
        """按 lib_dl_phase 重新摆下载区的控件：显示/隐藏、按钮文字与可用性。"""
        if not hasattr(self, "lib_dl_box"):
            return
        ph = getattr(self, "lib_dl_phase", "idle")
        visible = ph in ("downloading", "pausing", "pausing_cancel", "paused")
        try:
            if visible:
                if not self.lib_dl_box.winfo_manager():
                    self.lib_dl_box.pack(fill="x", pady=(P(G.S2), 0))
                if getattr(self, "lib_pull_hint", None) is not None and self.lib_pull_hint.winfo_manager():
                    self.lib_pull_hint.pack_forget()
                if ph == "downloading":
                    self.lib_dl_pause_b.configure(width=0)
                    self.lib_dl_pause_b.set_text(tr("lib.dlStop"))
                    self.lib_dl_pause_b.cmd = self._lib_dl_pause
                    self.lib_dl_pause_b.set_enabled(True)
                    self.lib_dl_cancel_b.set_enabled(True)
                elif ph in ("pausing", "pausing_cancel"):
                    self.lib_dl_pause_b.cmd = self._lib_dl_pause
                    if ph == "pausing_cancel":
                        self.lib_dl_pause_b.set_text(tr("lib.dlCancelling", name=getattr(self, "lib_dl_name", "") or ""))
                    else:
                        self.lib_dl_pause_b.set_text(tr("lib.dlPausing"))
                    self.lib_dl_pause_b.set_enabled(False)
                    self.lib_dl_cancel_b.set_enabled(False)
                elif ph == "paused":
                    self.lib_dl_pause_b.cmd = self._lib_dl_resume
                    self.lib_dl_pause_b.set_text(tr("lib.dlResume"))
                    self.lib_dl_pause_b.set_enabled(True)
                    self.lib_dl_cancel_b.set_enabled(True)
                try:
                    self.lib_dl_bar.pack_configure(pady=(P(G.S2), P(4)))
                except Exception:
                    pass
            else:
                self.lib_dl_box.pack_forget()
                self.lib_dl_bar.reset()
                self._lib_dl_draw_t = 0.0
                if getattr(self, "lib_pull_hint", None) is not None and not self.lib_pull_hint.winfo_manager():
                    self.lib_pull_hint.pack(fill="x", pady=(P(G.S1), 0))
                    try:
                        self.lib_pull_hint.configure(text=tr("lib.pullSources"), fg=C.TEXT3)
                    except Exception:
                        pass
        except Exception:
            pass

    def _lib_dl_draw(self, now=None, force=False):
        """画一帧进度：进度条 + 一行文字（已下/总量/速度/剩余）。

        速度按「本次下载的平均速率」算（本次新增字节 / 本次已用时间），一次
        进度点就能给出速度；暂停/继续后以续传起点重新起算，不把暂停时间算进去。
        """
        if not hasattr(self, "lib_dl_bar"):
            return
        now = time.time() if now is None else now
        if not force and now - self._lib_dl_draw_t < 0.12:
            return
        self._lib_dl_draw_t = now
        have = int(getattr(self, "lib_dl_have", 0) or 0)
        tot = int(getattr(self, "lib_dl_total", 0) or 0)
        ph = getattr(self, "lib_dl_phase", "idle")
        name = getattr(self, "lib_dl_name", "") or ""
        t0 = getattr(self, "lib_dl_t0", 0.0) or 0.0
        h0 = int(getattr(self, "lib_dl_t0h", 0) or 0)
        el = max(0.0, now - t0) if t0 else 0.0
        spd = (have - h0) / el if (el > 0.2 and have > h0) else 0.0
        frac = (have / tot) if tot else 0.0
        self.lib_dl_bar.set_frac(frac)
        pct = int(frac * 100) if tot else 0
        if ph == "downloading":
            if tot:
                eta = ((tot - have) / spd) if spd > 1.0 else 0.0
                txt = tr("lib.dlRunLine", name=name, pct=pct,
                         have=_fmt_gib(have), total=_fmt_gib(tot),
                         spd=_fmt_speed(spd), eta=_fmt_eta(eta))
            else:
                txt = tr("lib.dlRunNoTotal", name=name, have=_fmt_gib(have),
                         spd=_fmt_speed(spd))
        elif ph == "pausing":
            txt = tr("lib.dlPausing")
        elif ph == "pausing_cancel":
            txt = tr("lib.dlCancelling", name=name)
        elif ph == "paused":
            txt = tr("lib.dlPausedLine", name=name, pct=pct, have=_fmt_gib(have),
                     total=_fmt_gib(tot))
        else:
            txt = ""
        if txt:
            self._lib_pull_msg(txt, C.TEXT2)
        self.lib_dl_pct = pct

    def _lib_dl_ctx(self):
        """取当前这次下载的上下文 dict（暂停后仍保留）；没有就建一个空壳。"""
        ctx = getattr(self, "lib_dl_ctx", None)
        if not isinstance(ctx, dict):
            ctx = {"stop": threading.Event()}
            self.lib_dl_ctx = ctx
        if ctx.get("stop") is None:
            ctx["stop"] = threading.Event()
        ctx.setdefault("cancel", False)
        ctx.setdefault("paused", False)
        return ctx

    def _lib_dl_pause(self):
        """暂停：置 stop 事件，下载线程读完后保留 .part，状态变「已暂停」。"""
        if getattr(self, "lib_dl_phase", "") != "downloading":
            return
        ctx = self._lib_dl_ctx()
        ctx["cancel"] = False
        try:
            ctx["stop"].set()
        except Exception:
            pass
        self.lib_dl_cancel = False
        self.lib_dl_phase = "pausing"
        self._lib_dl_ui_refresh()
        self._lib_dl_draw(force=True)

    def _lib_dl_cancel(self):
        """取消：置 stop 事件并标记 cancel，下载线程退出时删 .part，回到空闲。"""
        ph = getattr(self, "lib_dl_phase", "")
        if ph not in ("downloading", "pausing", "paused"):
            return
        self.lib_dl_cancel = True
        ctx = self._lib_dl_ctx()
        ctx["cancel"] = True
        try:
            ctx["stop"].set()
        except Exception:
            pass
        if ph == "paused":
            # 暂停态取消：线程已经退出，直接在本线程删掉 .part
            name = os.path.basename(str(ctx.get("name") or "").replace("\\", "/"))
            dest = ctx.get("dest") or self._lib_target_dir()
            part = os.path.join(dest, name) + ".part"
            err = ""
            try:
                if os.path.isfile(part):
                    os.remove(part)
                err = ""
            except Exception as e:
                err = str(e)[:120]
            if err:
                self._lib_pull_msg(tr("lib.dlFail", e=err), C.ORANGE_T)
            else:
                self._lib_pull_msg(tr("lib.dlCancelled", name=name), C.TEXT3)
                self._lib_pull_msg_last = None
            self.lib_dl_phase = "idle"
            self.lib_dl_ctx = None
            self.lib_dl_stop = None
            self.lib_dl_cancel = False
            self.lib_dl_have = 0
            self.lib_dl_pct = 0
            self._lib_busy_set(False)
            self._lib_dl_ui_refresh()
            return
        self.lib_dl_phase = "pausing_cancel"
        self._lib_dl_ui_refresh()
        self._lib_dl_draw(force=True)

    def _lib_dl_resume(self):
        """继续：用记下的直链从 .part 断点续传（不重新列仓库）。"""
        if getattr(self, "lib_dl_phase", "") != "paused":
            return
        ctx = getattr(self, "lib_dl_ctx", None)
        if not isinstance(ctx, dict) or not ctx.get("name"):
            self._lib_pull_msg(tr("lib.pullSources"))
            self.lib_dl_phase = "idle"
            self._lib_dl_ui_refresh()
            return
        url = ctx.get("url") or ""
        # 注意：ctx["name"] 保存的是仓库里的相对名字（可能带 owner/ 前缀），
        # 落盘文件名一律取 basename（与 _lib_pull_confirm / _lib_dl_run 一致）
        name = os.path.basename(ctx.get("name") or "")
        if not url or not name:
            url = _hub_direct_url(ctx.get("repo", ""), name or ctx.get("name") or "")
        dest = ctx.get("dest") or self._lib_target_dir()
        out = os.path.join(dest, name)
        try:
            have = os.path.getsize(out + ".part") if os.path.isfile(out + ".part") else 0
        except OSError:
            have = 0
        total = int(ctx.get("total") or 0)
        # 新一次下载 = 新序号 + 新 stop；旧线程（若还有残留消息）会被序号过滤掉
        self.lib_dl_seq = int(getattr(self, "lib_dl_seq", 0) or 0) + 1
        stop = threading.Event()
        # target 直接就是 ctx 本身（同一个 dict）：取消要改的 ctx["cancel"] 与线程读的
        # target.get("cancel") 必须是同一份，否则取消标记传不到线程里。
        target = ctx
        target.update({"name": name, "size": total, "url": url, "stop": stop,
                       "seq": self.lib_dl_seq, "cancel": False, "paused": False,
                       "fit": ctx.get("fit") or ""})
        self.lib_dl_ctx = target
        self.lib_dl_stop = stop
        self.lib_dl_cancel = False
        self.lib_dl_name = name
        self.lib_dl_phase = "downloading"
        self.lib_dl_have = have
        self.lib_dl_total = total
        self.lib_dl_pct = int(have * 100 / total) if (total and have) else 0
        self.lib_dl_t0 = time.time()
        self.lib_dl_t0h = have
        self._lib_dl_done_pending = False
        self._lib_dl_busy_btn(True)
        self._lib_dl_ui_refresh()
        self._lib_dl_draw(now=time.time(), force=True)
        threading.Thread(target=self._lib_dl_run, args=(target, dest), daemon=True).start()

    # ---------- 自动寻找可下载的源 ----------
    def _lib_src_find(self):
        """并发探测 4 个源（ModelScope 直链 / ModelScope 镜像 / HF 镜像 / Hugging Face），
        按「此刻可达」排序显示，并记住首选源供下载用。"""
        r = getattr(self, "lib_cur", {}) or {}
        repo = r.get("repo") or ""
        if not repo:
            return
        name = r.get("pack_file") or ""
        if not name:
            # 没指定包名：用仓库名探测（只验证清单/首页可达）
            name = ""
        if getattr(self, "lib_src_busy", False):
            return
        self.lib_src_busy = True
        self._lib_src_res = {"repo": repo, "name": name, "items": None, "busy": True}
        self._lib_src_paint()
        threading.Thread(target=self._lib_src_work, args=(repo, name), daemon=True).start()

    def _lib_src_work(self, repo, name):
        try:
            res = _tk_backend.probe_all(repo, name, timeout=5.0, force=True)
            order = _tk_backend.ordered_sources("", repo, name, timeout=5.0)
            order = [(k, (_tk_backend.source_by_key(k) or {}).get("label") or k) for k, _l in order]
        except Exception as e:
            res, order = {}, []
        self._lib_src_res = {"repo": repo, "name": name, "items": res, "order": order,
                             "busy": False}
        self.lib_src_busy = False
        self.lbq.put(("srcfound", (repo, name)))

    def _lib_src_paint(self):
        try:
            lab = getattr(self, "lib_p_src", None)
            if lab is None:
                return
            res = getattr(self, "_lib_src_res", None) or {}
            r = getattr(self, "lib_cur", {}) or {}
            if res.get("repo") != (r.get("repo") or ""):
                lab.configure(text="")
                return
            if res.get("busy"):
                lab.configure(text=tr("lib.srcFinding"), fg=C.TEXT3)
                return
            items = res.get("items") or {}
            if not items:
                lab.configure(text="", fg=C.TEXT3)
                return
            ok_n = sum(1 for v in items.values() if v[0])
            parts = []
            for k, label in (res.get("order") or []):
                ok, err = items.get(k, (False, ""))
                _src = _tk_backend.source_by_key(k) or {}
                _lbl = (_src.get("label_en") or _src.get("label") or label) if LANG == "en" else label
                if ok:
                    parts.append(tr("lib.srcOk", s=_lbl))
                else:
                    parts.append(tr("lib.srcBad", s=_lbl))
            lab.configure(text=tr("lib.srcFound", n=ok_n, t=len(items), l=" · ".join(parts)),
                          fg=C.GREEN_T if ok_n else C.ORANGE_T)
        except Exception:
            pass

    def _lib_dl_cur(self):
        """右侧面板的「下载」按钮：下载当前选中的条目（有默认包名就只下那一个包）。"""
        r = getattr(self, "lib_cur", {}) or {}
        if r.get("repo"):
            self._lib_dl_start(r["repo"], r.get("pack_file") or None, r.get("fit"))

    def lib_pull(self):
        """按仓库名下载：owner/repo。依次试 HF 镜像、HF 官方、ModelScope。"""
        repo = self.lib_pull_in.entry.get().strip().strip("/")
        want = None
        if ":" in repo and repo.count("/") == 1:
            # owner/repo:文件名.basalt —— 仓库里有多个包时精确指定
            _r, _, _f = repo.partition(":")
            if _f.strip().lower().endswith(".basalt"):
                repo, want = _r.strip(), _f.strip()
        if not repo or "/" not in repo:
            self._lib_pull_msg(tr("lib.dlBadRepo"), C.ORANGE_T)
            return
        self._lib_dl_start(repo, want, None)

    def _lib_dl_start(self, repo, want_name=None, fit=None):
        """发起一次下载：列出仓库 .basalt 文件 → 确认（体积/适配/盘剩余）→ 后台下载。"""
        if getattr(self, "lib_dl_phase", "idle") == "downloading":
            self._toast(tr("lib.dlRunLine", name=self.lib_dl_name, pct=self.lib_dl_pct,
                           have=_fmt_gib(self.lib_dl_have), total=_fmt_gib(self.lib_dl_total),
                           spd="…", eta="…"))
            return
        if getattr(self, "lib_pulling", False):
            return
        self.lib_pulling = True
        self.lib_dl_phase = "listing"
        self.lib_dl_cancel = False
        self._lib_pull_msg(tr("lib.dlBusy"))
        self._lib_busy_set(True)
        self._lib_dl_ui_refresh()
        threading.Thread(target=self._lib_dl_work, args=(repo, want_name, fit), daemon=True).start()

    def _lib_dl_work(self, repo, want_name, fit):
        try:
            # 列仓库文件清单：每次强制刷新（force=True）。旧实现走 5 分钟缓存，
            # 上一次查询失败（比如当时 hf-mirror 正好抖了一下）会把「失败」缓存住，
            # 用户随后点「重试」还是同一个失败结果 —— 这正是「下载总是失败」的
            # 原因之一。现在每次点下载/重试都重新查一次，单个源短超时（6s）。
            ok, files, err = _tk_backend.hub_repo_files_q(repo, force=True)
            if not ok:
                # HF 清单拿不到：再试 ModelScope 的 api/v1 清单（可能只挂在 ModelScope 上）
                ok2, files2, err2 = _tk_backend.ms_repo_files(repo)
                if ok2:
                    ok, files, err = ok2, files2, ""
                    for f in files:
                        f.setdefault("source", "msapi")
                        f.setdefault("source_key", "msapi")
                if not ok:
                    # 列表阶段失败：给一句可读原因，并把原因记进体积查询结果，界面显示「仓库查询失败」
                    rfe = getattr(self, "_lib_rf_err", None)
                    if rfe is None:
                        rfe = self._lib_rf_err = {}
                    rfe[repo] = {"err": "fail", "at": time.time(), "n": 0}
                    self.lbq.put(("pullmsg", (tr("lib.dlFail", e=(err or err2 or "no file")[:120]), C.ORANGE_T, "fail")))
                    return
            if want_name:
                _hit = [f for f in files if os.path.basename(f["name"]).lower() == want_name.lower()]
                if not _hit:
                    # 指定的包不在仓库里：宁可报错也不能悄悄换成别的量化档
                    self.lbq.put(("pullmsg", (tr("lib.dlFailNoFile", f=want_name, repo=repo),
                                              C.ORANGE_T, "fail")))
                    return
                files = _hit
            files.sort(key=lambda f: int(f.get("size") or 0), reverse=True)
            target = files[0]
            self.lbq.put(("pullask", (repo, target, fit, len(files))))
        except Exception as e:
            self.lbq.put(("pullmsg", (tr("lib.dlFail", e=str(e)[:160]), C.ORANGE_T, "fail")))
        finally:
            self.lbq.put(("pullreset", None))

    def _lib_busy_set(self, on):
        try:
            self.lib_pull_b.set_enabled(not on)
        except Exception:
            pass
        try:
            if hasattr(self, "lib_p_dl"):
                self.lib_p_dl.set_enabled(not on)
        except Exception:
            pass
        try:
            if hasattr(self, "lib_p_find"):
                self.lib_p_find.set_enabled(not on)
        except Exception:
            pass

    def _lib_pull_confirm(self, repo, target, fit, nfiles=1):
        """在 UI 线程弹确认：体积、适配结论、目标目录与盘剩余一次说清。"""
        dest_dir = self._lib_target_dir()
        dest = os.path.abspath(dest_dir)
        size_gib = parse_size_gib(target.get("size") or 0)
        free_gb = _tk_backend.disk_free_gb(dest)
        vram, ram = self._lib_host_res()
        verdict, ratio, _ = fit_verdict(size_gib, vram, ram)
        _why = {FIT_NO: "lib.fit.no.why", FIT_TIGHT: "lib.fit.tight.why",
                FIT_SLOW: "lib.fit.slow.why"}.get(verdict)
        fit_txt = ("\n\n" + tr(_why)) if _why else ""
        ask = tr("lib.dlAsk", name=os.path.basename(target["name"]), repo=repo,
                 size=f"{size_gib:.1f}" if size_gib else "?", dir=dest, free=f"{free_gb:.0f}",
                 fit=fit_txt)
        if free_gb and size_gib and free_gb < size_gib:
            ask += tr("lib.dlAskNoSpace")
        if nfiles > 1:
            ask += "\n\n" + tr("lib.dlManyFiles", n=nfiles)
        if self._engine_running_for_dl():
            ask += "\n\n" + tr("lib.dlNeedRestart")
        if not mb.askyesno(tr("lib.dl"), ask):
            self._lib_pull_msg(tr("lib.pullSources"))
            self.lib_dl_phase = "idle"
            self._lib_dl_ui_refresh()
            return
        # 同一个文件已经在本机：询问是否覆盖（少一个重复下载，也避免把已装模型无提示换掉）
        if os.path.isfile(os.path.join(dest, os.path.basename(target["name"]))):
            if not mb.askyesno(tr("lib.dl"),
                               tr("lib.dlOverwriteAsk", name=os.path.basename(target["name"]), dir=dest),
                               default="no"):
                self._lib_pull_msg(tr("lib.pullSources"))
                self.lib_dl_phase = "idle"
                self._lib_dl_ui_refresh()
                return
        # target["name"] 是仓库里的相对名（可能带 owner/ 前缀），落盘/显示一律取 basename
        name = os.path.basename(str(target["name"]).replace("\\", "/"))
        out = os.path.join(dest, name)
        total = int(target.get("size") or 0)
        # 已有 .part：说明之前暂停过或中断过，从断点继续
        try:
            have = os.path.getsize(out + ".part") if os.path.isfile(out + ".part") else 0
        except OSError:
            have = 0
        self.lib_dl_seq = int(getattr(self, "lib_dl_seq", 0) or 0) + 1
        stop = threading.Event()
        self.lib_dl_stop = stop
        self.lib_dl_cancel = False
        self.lib_dl_name = name
        # ctx 与 target 必须是同一个 dict：取消时界面侧改 ctx["cancel"]=True，下载线程
        # 读的是 target.get("cancel") —— 两份 dict 的话取消标记永远传不到线程里。
        target = dict(target)
        target.update({"name": name, "stop": stop, "seq": self.lib_dl_seq, "cancel": False})
        # 下载不再依赖单一 URL：repo + 文件名 + 首选源 就足以让 multi_download 自己
        # 探测各源、自动选路与换源续传。url 仅作记录/兜底。
        _src0 = str(target.get("source") or target.get("source_key") or "msapi")
        ctx = {"repo": repo, "name": name, "url": target.get("url") or "",
               "source": _src0, "mirrors": target.get("mirrors") or {},
               "dest": dest, "total": total, "fit": fit, "paused": False}
        ctx.update(target)
        target = ctx
        self.lib_dl_ctx = target
        self.lib_dl_phase = "downloading"
        self.lib_dl_pct = int(have * 100 / total) if (total and have) else 0
        self.lib_dl_have = have
        self.lib_dl_total = total
        self.lib_dl_t0 = time.time()
        self.lib_dl_t0h = have
        self._lib_dl_last_put = 0.0
        self._lib_dl_draw_t = 0.0
        self._lib_dl_done_pending = False
        self._lib_dl_busy_btn(True)
        self._lib_dl_ui_refresh()
        self._lib_dl_draw(now=time.time(), force=True)
        threading.Thread(target=self._lib_dl_run, args=(target, dest), daemon=True).start()

    def _lib_dl_run(self, target, dest):
        """后台下载：按文件名判断走镜像直链还是 ModelScope 直链。

        所有回传给界面的消息都带本次下载的序号 seq（界面上只认当前那一次），
        且「取消/暂停」的判断以 target 自带的 cancel/stop 为准 —— 每个任务各管各的，
        不会因为下一次「继续/取消」改了共享字段而串线。
        """
        name = os.path.basename(str(target["name"]).replace("\\", "/"))
        seq = int(target.get("seq") or getattr(self, "lib_dl_seq", 0) or 0)
        stop = target.get("stop")

        def _put(kind, data):
            self.lbq.put((kind, data))

        # 序号判定：只有「当前这一次」下载才有资格碰 .part / 写回消息。
        # 用户暂停后又立刻点了「继续」时，上一个线程可能还在收尾（关文件句柄），
        # 这时它必须立刻收手：否则它会把刚续上的 .part 改名成成品、发出过期的
        # 「已暂停」「已完成」，与新线程的 .part 删除/改名撞出 WinError 32。
        def _stale():
            # 暂停后用户点了「继续/取消」→ 序号变了，本次已作废，不许再碰 .part/写消息。
            # 只用序号判断，不看 lib_dl_phase：序号只有「继续/取消/重新开始」才会变，
            # 旧线程自己发完「已暂停」后界面把 phase 改成 paused，那不算作废。
            return seq != int(getattr(self, "lib_dl_seq", 0) or 0)

        try:
            os.makedirs(dest, exist_ok=True)
        except Exception as e:
            if not _stale():
                _put("pullmsg", (tr("lib.dlFail", e=str(e)[:120]), C.ORANGE_T, "fail", seq))
            return
        out = os.path.join(dest, name)
        total = int(target.get("size") or 0)
        url = target.get("url") or ""
        is_ms = "modelscope" in url.lower()
        last_put = [0.0]

        def prog(have, tot):
            tot = int(tot or total or 0)
            now = time.time()
            # 进度消息节流：最多每 0.15 s 一条（下载回调本身每 ~0.5 MiB 一次）
            if now - last_put[0] < 0.15:
                return
            last_put[0] = now
            pct = int(have * 100 / tot) if tot else 0
            _put("pullpct", (int(have), tot, pct, seq))

        try:
            # v1.3.1：多源自动选路 —— 先并发探测所有源（ModelScope 直链 / ModelScope 镜像 /
            # HF 镜像 / Hugging Face），可达的按优先级逐个尝试；某源连接重置或断开时
            # 自动换下一个源、从同一个 .part 续传。以前只认单一链接，镜像一抖就整单失败。
            ok, msg = _tk_backend.multi_download(
                target.get("repo") or "", name, out, total=total,
                src_key=target.get("source") or "msapi",
                stop=stop, progress=prog, timeout=30.0, connect_timeout=8.0)
            if not ok and msg != "stopped" and stop is not None and stop.is_set():
                # 这一路是被叫停（暂停/取消）时碰巧撞上的传输错误（例如连接被 reset）：
                # 按「已停止」处理 —— 暂停就保留 .part、取消就删 .part，不要把
                # 「已暂停/已取消」显示成一次失败。
                ok, msg = False, "stopped"
        except Exception as e:
            ok, msg = False, str(e)[:160]
            if stop is not None and stop.is_set():
                ok, msg = False, "stopped"
        # 过期线程（用户已点「继续」/「取消」，序号变了）到此为止：不改名、不删文件、不发消息。
        # 它唯一还要做的事就是等自己的 .part 句柄关干净（Windows 上 close 后文件可能还
        # 被占用一小会儿），免得下一个线程打开同一个 .part 撞 WinError 32。
        if _stale():
            if not ok and msg == "stopped":
                _part = out + ".part"
                for _i in range(80):
                    try:
                        with open(_part, "r+b"):
                            pass
                        break
                    except Exception:
                        time.sleep(0.02)
            return
        if not ok and msg != "stopped":
            # 失败的另一条路：传输中途被重置/超时。把 .part 里已落盘的部分记下来，
            # 让状态行说「已下载 X / 总量 Y，可重试续传」而不是只说失败。
            try:
                _hv = os.path.getsize(out + ".part") if os.path.isfile(out + ".part") else 0
            except OSError:
                _hv = 0
            if _hv > 0:
                msg = "%s · %s / %s" % (str(msg)[:120], _fmt_gib(_hv),
                                        _fmt_gib(total) if total else "?")
        if ok:
            # 写完的字节数必须和仓库清单一致；不一致就是坏文件，宁可报错也不让引擎去加载
            try:
                got = os.path.getsize(out)
            except OSError:
                got = -1
            if total and got != total:
                _put("pullmsg", (tr("lib.dlFail", e=f"size mismatch {got} != {total}"), C.ORANGE_T, "fail", seq))
                _put("pullreset", (None, None, 0, seq))
                return
            _put("pullmsg", (tr("lib.dlDone", name=name), C.GREEN_T, "done:ok", seq))
            _put("pulldone", (name, dest, total, seq))
            _put("pullreset", (None, None, 0, seq))
        elif msg == "stopped":
            if target.get("cancel"):
                # 取消：删掉未完成的 .part，回到空闲
                try:
                    part = out + ".part"
                    if os.path.isfile(part):
                        os.remove(part)
                    err = ""
                except Exception as e:
                    # Windows 上响应流/服务端连接可能还占着 .part 一小会儿（句柄释放有延迟），
                    # 重试约 3 秒再放弃。
                    err = str(e)[:120]
                    for _i in range(60):
                        time.sleep(0.05)
                        try:
                            if os.path.isfile(part):
                                os.remove(part)
                            err = ""
                            break
                        except Exception as e2:
                            err = str(e2)[:120]
                if err:
                    _put("pullmsg", (tr("lib.dlFail", e=err), C.ORANGE_T, "fail", seq))
                else:
                    _put("pullmsg", (tr("lib.dlCancelled", name=name), C.TEXT3, "cancel:ok", seq))
                _put("pullreset", (None, None, 0, seq))
            else:
                # 暂停：.part 留着，状态行显示 已暂停 + 已下/总量，等用户点「继续」
                try:
                    have = os.path.getsize(out + ".part")
                except OSError:
                    have = 0
                _put("pullmsg", (tr("lib.dlPaused", name=name), C.TEXT2, f"paused:{have}", seq))
        else:
            try:
                have = os.path.getsize(out + ".part")
            except OSError:
                have = 0
            # 失败信息后面附上「已试过哪些源」：multi_download 返回的是各源原因拼接，
            # 界面文案保持简洁，先给原因。
            _put("pullmsg", (tr("lib.dlFail", e=str(msg)[:160]), C.ORANGE_T, f"fail:{have}", seq))

    # ---------- 社区榜单（并进模型库表格） ----------
    def _lib_hot_refresh(self, force=False):
        """抓社区榜单（HF 镜像）。已配置时 10 分钟内走缓存，force=True 强制刷新。"""
        if getattr(self, "lib_hot_busy", False) and not force:
            return
        self.lib_hot_busy = True

        def work():
            try:
                res = _tk_backend.hub_hot("", "huggingface", 12, force=force)
            except Exception as ex:
                res = {"ok": False, "items": [], "error": str(ex)}
            items = res.get("items") or []
            if not items:
                self.lbq.put(("hot", (res, [])))
                return
            # 懒探测每个仓库的 .basalt 文件大小（只列清单，不下载）；逐个回传，界面立刻出
            out = []
            for it in items:
                repo = it.get("id") or ""
                entry = dict(it)
                entry["size_gib"] = 0.0
                entry["files"] = []
                if repo:
                    try:
                        ok, files, _err = _tk_backend.hub_repo_files_q(repo, timeout=6.0)
                        if ok and files:
                            files = sorted(files, key=lambda f: int(f.get("size") or 0), reverse=True)
                            entry["files"] = [{"name": f["name"], "size": f.get("size") or 0} for f in files]
                            entry["size_gib"] = parse_size_gib(files[0].get("size") or 0)
                    except Exception:
                        pass
                out.append(entry)
                self.lbq.put(("hot", (res, list(out))))
            self.lbq.put(("hot", (res, out)))

        threading.Thread(target=work, daemon=True).start()

    def _hot_done(self, res):
        """lbq 的 "hot" 消息：res=(raw result, items)。"""
        self.lib_hot_busy = False
        raw, items = res
        self.hot_data = raw or {}
        if items:
            self._lib_hot_default = list(items)
            self.lib_hot_error = ""
        else:
            self.lib_hot_error = str((raw or {}).get("error") or "")
        if getattr(self, "lib_search_kw", ""):
            return                      # 正在看搜索结果，别把榜单盖回来
        if items:
            self.lib_hot = list(items)
        if hasattr(self, "lib_tv"):
            self._lib_fill()
            self._lib_repo_fill()

    # ---- 搜索：榜单只认 basalt 关键词，搜索按用户输入的词查两个源 ----
    def _lib_search(self):
        kw = ""
        try:
            kw = (self.lib_kw.entry.get() or "").strip()
            ph = tr("lib.searchPh")
            if ph and kw.startswith(ph):
                kw = kw[len(ph):].strip()      # 占位文字没被 FocusIn 清掉时兜底
        except Exception:
            pass
        if not kw:
            self._toast(tr("lib.searchEmpty"), 2200)
            return
        if getattr(self, "lib_search_busy", False):
            return
        self.lib_search_busy = True
        self.lib_stat.configure(text=tr("lib.searching", k=kw))

        def work():
            try:
                res = _tk_backend.hub_search("", kw, 20)
            except Exception as ex:
                res = {"ok": False, "items": [], "error": str(ex)[:160]}
            out = []
            for it in (res.get("items") or []):
                e = dict(it)
                e.setdefault("size_gib", 0.0)
                e.setdefault("files", [])
                e["from_search"] = True
                out.append(e)
            # 先把结果摆出来：搜索本身就要几秒，再等体积探测就变成"点了没反应"。
            self._ui(lambda r=res, o=list(out), k=kw: self._lib_search_done(r, o, k, False))
            for e in out:
                if e.get("basalt") is False:
                    continue          # 已知不是 basalt 格式，探体积没意义
                repo = e.get("id") or ""
                if not repo:
                    continue
                try:
                    ok, files, _err = _tk_backend.hub_repo_files_q(repo, timeout=5.0)
                    if ok and files:
                        files = sorted(files, key=lambda f: int(f.get("size") or 0),
                                       reverse=True)
                        e["files"] = [{"name": f["name"], "size": f.get("size") or 0}
                                      for f in files]
                        e["size_gib"] = parse_size_gib(files[0].get("size") or 0)
                        e["basalt"] = any(str(f.get("name", "")).lower().endswith(".basalt")
                                          for f in e["files"])
                except Exception:
                    pass
                self._ui(lambda r=res, o=list(out), k=kw:
                         self._lib_search_done(r, o, k, False))
            self._ui(lambda r=res, o=out, k=kw: self._lib_search_done(r, o, k, True))

        threading.Thread(target=work, daemon=True).start()

    def _lib_search_done(self, res, items, kw, final=True):
        self.lib_search_busy = not final
        self.lib_search_kw = kw if items else ""
        self.lib_hot = list(items or [])
        self.lib_filter = None
        try:
            self.lib_mask.set_value("all")
        except Exception:
            pass
        if hasattr(self, "lib_tv"):
            self._lib_fill()
        if items:
            self.lib_stat.configure(text=tr("lib.searchGot", k=kw, n=len(items)))
        else:
            self.lib_stat.configure(text=tr("lib.searchNone", k=kw))

    def _lib_search_clear(self):
        self.lib_search_kw = ""
        self.lib_search_busy = False
        try:
            self.lib_kw.entry.delete(0, "end")
        except Exception:
            pass
        self.lib_hot = list(getattr(self, "_lib_hot_default", None) or self.lib_hot or [])
        self.lib_filter = None
        try:
            self.lib_mask.set_value("all")
        except Exception:
            pass
        if hasattr(self, "lib_tv"):
            self._lib_fill()
        self.lib_stat.configure(text=tr("lib.updated", t=hms(self.lib_at)) if self.lib_at else "")

    def _lib_hot_clear_filter(self):
        self.lib_filter = None
        try:
            self.lib_mask.set_value("all")
        except Exception:
            pass
        self._lib_fill()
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
    def _hw_loop(self):
        """本机硬件采样：nvidia-smi + 系统接口，**不依赖引擎**。

        硬件页的温度、利用率、显存占用、功耗、扇区历史本来就该由启动器自己读，
        引擎在不在都能看。只有「显存构成（专家/KV/其他）」这类引擎内部信息
        才来自 /api/state 的 hardware。间隔按页切换：停在硬件/概览时要实时（1 s），
        其他页放慢到 5 s。
        """
        while not self.stop.is_set():
            try:
                d = hw_sample_once(force=True)
                try:
                    self._hw_disks = hw_disks()
                    d["disks"] = self._hw_disks
                except Exception:
                    pass
                self.hwq.put({"data": d, "hist": hw_sample_hist(),
                              "other": hw_sample_other_hist()})
            except Exception:
                pass
            fast = self.tab in ("hw", "ov")
            self._wait(1.0 if fast else 5.0)

    def _svc_loop(self):
        """轮询 /v1/status 与 /health：服务状态、并发、上下文、加载进度。"""
        fails = 0
        while not self.stop.is_set():
            # 引擎明确没在跑时不要发请求。对着一个没监听的 127.0.0.1:8080
            # 连接，Windows 上实测每次要 1.5 s 才失败；三个接口一轮就是 4.5 s，
            # 而这几个等待都发生在持有 GIL 的 socket 调用附近，主线程的 after
            # 会被一起拖住 —— 表现就是"刚打开窗口点不动，等几秒才恢复"。
            if not self._eng_should_poll():
                self.svc_idle = True
                self._wait(1.5)
                continue
            self.svc_idle = False
            for kind, path in (("status", "/v1/status"), ("health", "/health"),
                               ("props", "/props")):
                try:
                    self.sq.put((kind, self.up.get_json(path, timeout=12)))
                    fails = 0
                except Exception as e:
                    self.sq.put((kind, {"__error__": str(e)}))
                    fails += 1
            hl = self.S_health or {}
            busy = (bool(hl.get("loading")) or self.eng_busy()
                    or (self.engine_state == "running" and not self.engine_ready_s))
            # 连续失败就退避，别把网络故障变成 CPU/GIL 占用
            if fails >= 3:
                self._wait(min(15.0, 2.0 * fails))
            else:
                self._wait(1.0 if busy else 3.0)

    def _wait(self, sec):
        """轮询线程的等待：退出信号或"目标换了"都能立刻唤醒。

        原来一律 self.stop.wait(sec)：连一个不可达的远端地址失败后，线程会
        睡在 2~15 秒的退避里，用户这时把地址改回本机，界面还要等它睡醒才
        重连（实测 18.7 秒）。换目标时 set 一下这个事件，所有等待立刻返回。
        """
        if self.stop.is_set():
            return
        self._retry.wait(sec)
        if self._retry.is_set():
            self._retry.clear()

    def _eng_should_poll(self):
        """该不该向引擎发请求。

        这道闸只用来挡**已知关着**的本机引擎：Windows 上连一个没在监听的
        本地端口，SYN 要等 1.5 s 才返回"拒绝"，这些调用会把 after 队列拖住。
        它**不能**用来判断"远端地址值不值得连" —— 客户端模式（引擎在别的
        机器上）根本没有 engine_proc、engine_state 永远是 idle，早期版本
        在这里直接 return False，于是所有轮询线程一起沉睡，界面上就是
        "地址填了、保存了、然后永远连不上"，明明对方引擎是好的。
        """
        if self._engine_mine():
            return True
        up = (self.up.base or "").lower()
        if not _is_loopback(up):
            return True          # 远端/局域网：直接试
        # 本机地址：只有「用户亲手点过停止」或「启动器拉起的进程已退出」才停手。
        # 1.1.6 及以前的判据是 engine_state in (idle, failed, stopped) 且没连上过
        # 就不轮询 —— 但本机引擎常常是用户自己另开的（或系统服务），启动器从没
        # 拉起过它，engine_state 恒为 idle，于是永远不连，界面上一直是「无法连接」，
        # 哪怕 127.0.0.1:8080 上引擎活得好好的。现在只在 engine_state == "stopped"
        # （明确点过停止）时停手；进程退出的情况由 watchdog 把状态改成 failed 并
        # 置 _ever_connected 为 False 后短暂退避（见 _watchdog）。
        if self.engine_state == "stopped":
            return False
        return True

    def _page_svc(self):
        f = self.pages["svc"]
        inner = self._wrap_scroll_page(f, "svc")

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
            cell.grid(row=r, column=c, sticky="ew", padx=(0, P(G.S3)), pady=(0, P(G.S2)))
            tk.Label(cell, text=key, bg=C.CARD, fg=C.TEXT2, font=F(12), anchor="w").pack(anchor="w")
            # 值一律左对齐并允许换行：像"协议"这种 `/v1/chat/completions …`
            # 的长串如果不给 wraplength，Tk 会按整串的请求宽度把这一列撑宽，
            # 结果溢出卡片右边界被切掉（sticky="w" 时列宽仍会被子控件撑开）。
            val = tk.Label(cell, text="–", bg=C.CARD, fg=C.TEXT, font=F(14),
                           anchor="w", justify="left")
            val.pack(anchor="w", fill="x")
            return val

        # 1) 服务状态
        s1 = section(tr("svc.status"))
        row = tk.Frame(s1, bg=C.CARD)
        row.pack(fill="x")
        self.svc_chip_box = tk.Frame(row, bg=C.CARD)
        self.svc_chip_box.pack(side="left")
        self.svc_head = tk.Label(row, text="–", bg=C.CARD, fg=C.TEXT, font=F(20, "bold"), anchor="w")
        self.svc_head.pack(side="left", padx=(P(G.S2), 0))
        self.svc_up = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.svc_up.pack(side="left", padx=(P(G.S3), 0))
        # 进度行只在**有内容时**才 pack。
        # 这一行平时是空的（服务就绪、没有加载进度），但仍占着 pady 与行高，
        # 于是「服务状态」这张只有一行字的卡片底部空出约 55px ——
        # 看着像内容没加载完。与基准页两张卡片之间那处空档同一个成因。
        self.svc_prog = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.svc_prog_packed = False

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
        # 三列等宽的格子，每格的可用宽度 = (卡片内宽 - 两处列间距) / 3。
        # 值 Label 的 wraplength 跟着这个宽度走，长串换行而不是撑宽列。
        # 注意：改 wraplength 会让 Label 重新计算请求尺寸，进而再触发一次
        # <Configure>。必须记住上次的宽度，只有真变了才动手，否则死循环、
        # 窗口永远出不来。
        _svc_wrap_last = {"w": -1}

        def _svc_wrap(_e=None):
            try:
                w = max(g2.winfo_width(), 240)
            except Exception:
                return
            if w == _svc_wrap_last["w"]:
                return
            _svc_wrap_last["w"] = w
            per = max(int((w - 2 * P(G.S3)) / 3) - 4, 90)
            for lb in self.svc_kv.values():
                lb.configure(wraplength=per)
        g2.bind("<Configure>", _svc_wrap)

        # 3) 今日统计（原「今日 API」六格已并入这里：请求数、输入/输出 token、
        #    成功率/平均生成/首字 p50、估算花费 → 不再同一屏重复两遍）。
        # 3b) 今日统计：三张指标卡（消费金额 / API 请求次数 / Tokens）
        #     + 近 7 天每日花费柱状图（带纵轴刻度、悬停提示）+ 价格表编辑。
        #     结构照用户给的参考图（三卡在上、柱状图在下），但加了：金额相对昨天的
        #     涨跌胶囊、悬停看当日明细、今天那根柱用主色标出、全零时画的是空态说明
        #     而不是一排灰柱。
        s3b = section(tr("sav.chartTitle"), tr("sav.sub"))
        # 三张指标卡：各自独立浅灰圆角底，与参考图一致（卡片浮在白卡上，
        # 不是三列裸文字）；右上角是「编辑价格」。
        sav_row = tk.Frame(s3b, bg=C.CARD)
        sav_row.pack(fill="x")
        self.sav_stat = {}
        for ci, (key, label) in enumerate((("money", tr("sav.money")),
                                           ("reqs", tr("sav.reqs")),
                                           ("tokens", tr("sav.tokens")))):
            tile = tk.Frame(sav_row, bg=C.FILL)
            tile.grid(row=0, column=ci, sticky="nsew",
                      padx=(0, P(G.S2)) if ci < 2 else 0)
            sav_row.grid_columnconfigure(ci, weight=1, uniform="savc")
            tk.Label(tile, text=label, bg=C.FILL, fg=C.TEXT2, font=F(12),
                     anchor="w").pack(fill="x", padx=P(G.S3), pady=(P(G.S2), 0))
            big = tk.Label(tile, text="–", bg=C.FILL, fg=C.TEXT, font=F(26, "bold"),
                           anchor="w")
            big.pack(fill="x", padx=P(G.S3), pady=(P(2), 0))
            sub = tk.Label(tile, text="", bg=C.FILL, fg=C.TEXT3, font=F(11), anchor="w")
            sub.pack(fill="x", padx=P(G.S3), pady=(0, P(G.S2)))
            self.sav_stat[key] = (big, sub)
        self.sav_edit_btn = self.btn(s3b, tr("sav.edit"), self._sav_edit, "plain")
        self.sav_edit_btn.pack(anchor="e", pady=(P(G.S2), 0))
        self.sav_cv = tk.Canvas(s3b, bg=C.CARD, highlightthickness=0, height=P(206), width=1)
        self.sav_cv.pack(fill="x", pady=(P(G.S1), 0))
        self.sav_cv.bind("<Configure>", lambda e: self._sav_paint())
        self.sav_hover = None
        self.sav_cv.bind("<Motion>", self._sav_on_motion)
        self.sav_cv.bind("<Leave>", lambda e: self._sav_set_hover(None))
        # 柱状图下方的一句说明（空日志/历史原因/无记录的日期数），由 _sav_note 维护
        self.sav_note = tk.Label(s3b, text="", bg=C.CARD, fg=C.TEXT3, font=F(11),
                                 anchor="w", justify="left", wraplength=P(680))
        self.sav_note.pack(fill="x", pady=(P(G.S1), P(G.S2)))
        self.sav_edit_box = tk.Frame(s3b, bg=C.CARD)
        self.sav_edit_vis = False
        self.sav_edit_in = tk.Text(s3b, height=9, width=1, bg=C.FILL, fg=C.TEXT,
                                   font=F(11, mono=True), relief="flat", bd=0,
                                   highlightthickness=0)
        # 今日明细（并入原「今日 API」六格）：成功率/失败/平均生成/首字 p50/输入·输出 token
        g3 = kv_grid(s3b, 3)
        self.svc_today = {
            "success": kv(g3, 0, 0, tr("svc.success")),
            "failed": kv(g3, 0, 1, tr("svc.failed")),
            "speed": kv(g3, 0, 2, tr("svc.avgSpeed")),
            "in": kv(g3, 1, 0, tr("svc.tokensIn")),
            "out": kv(g3, 1, 1, tr("svc.tokensOut")),
            "ttft": kv(g3, 1, 2, tr("svc.ttft")),
        }
        self.svc_today_note = tk.Label(s3b, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                       anchor="w")
        self.svc_today_note.pack(fill="x", pady=(P(G.S1), 0))
        tk.Label(s3b, text=tr("sav.note", p=_tk_backend.prices_path()), bg=C.CARD,
                 fg=C.TEXT3, font=F(11), anchor="w").pack(fill="x", pady=(P(G.S2), 0))
        self._sav_recalc()

        # 4) 接入指南 —— 全应用唯一处理「引擎地址 + API key」的地方
        #    （设置页原先那张只读的「连接」卡已删，顶栏漏斗按钮只是跳到这页）。
        #    这里能改地址、能设密钥、能测连接，还给出局域网接入地址与提示。
        self.svc_connect_box = s4 = section(tr("svc.connect"))
        tk.Label(s4, text=tr("svc.endpoints"), bg=C.CARD, fg=C.TEXT2, font=F(12),
                 anchor="w").pack(fill="x", pady=(0, P(G.S1)))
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

        # 引擎地址（可改）+ 测试连接
        arow = tk.Frame(s4, bg=C.CARD)
        arow.pack(fill="x", pady=(P(G.S2), 0))
        tk.Label(arow, text=tr("svc.engineAddr"), bg=C.CARD, fg=C.TEXT2, font=F(13), width=11,
                 anchor="w").pack(side="left")
        self._svc_url_var = tk.StringVar(value=(self.up.base or "http://127.0.0.1:8080"))
        self.svc_url_entry = ttk.Entry(arow, textvariable=self._svc_url_var, style="Svc.TEntry",
                                       font=F(13, mono=True))
        self.svc_url_entry.pack(side="left", fill="x", expand=True, padx=(P(G.S1), 0))
        self.btn(arow, tr("svc.keyTest"), self._svc_key_test, "plain").pack(side="right",
                                                                             padx=(P(G.S2), 0))

        # API key：可编辑（默认掩码，可点「显示」看/复制 —— 英文长标签曾把输入框挤到
        # 只剩 ~450px，标签改短 + 不固定 width，输入框自适应剩余宽度）
        krow = tk.Frame(s4, bg=C.CARD)
        krow.pack(fill="x", pady=(P(G.S2), 0))
        tk.Label(krow, text=tr("svc.keyEditable"), bg=C.CARD, fg=C.TEXT2, font=F(13),
                 anchor="w").pack(side="left")
        self._svc_key_var = tk.StringVar(value=getattr(self.up, "key", "") or "")
        self.svc_key_entry = ttk.Entry(krow, textvariable=self._svc_key_var, style="Svc.TEntry",
                                       font=F(13, mono=True), show="•")
        self.svc_key_entry.pack(side="left", fill="x", expand=True, padx=(P(G.S1), 0))
        self._svc_key_show = tk.BooleanVar(value=False)
        self.svc_key_eye = tk.Checkbutton(
            krow, text=tr("svc.keyShow"), variable=self._svc_key_show, bg=C.CARD, fg=C.TEXT2,
            activebackground=C.CARD, activeforeground=C.TEXT, selectcolor=C.CARD,
            font=F(11), bd=0, highlightthickness=0, cursor="hand2",
            command=self._svc_toggle_key)
        self.svc_key_eye.pack(side="left", padx=(P(G.S1), 0))
        self.btn(krow, tr("svc.keySave"), self._svc_key_save, "primary").pack(side="left",
                                                                               padx=(P(G.S1), 0))
        self.btn(krow, tr("svc.keyClear"), self._svc_key_clear, "plain").pack(side="left",
                                                                               padx=(P(G.S1), 0))
        self.svc_key_msg = tk.Label(s4, text="", bg=C.CARD, fg=C.TEXT3, font=F(12), anchor="w",
                                    justify="left", wraplength=P(820))
        self.svc_key_msg.pack(fill="x", pady=(P(G.S1), 0))

        # 局域网接入
        lbox = tk.Frame(s4, bg=C.CARD)
        lbox.pack(fill="x", pady=(P(G.S3), 0))
        tk.Label(lbox, text=tr("svc.lanTitle"), bg=C.CARD, fg=C.TEXT, font=F(14, "bold"),
                 anchor="w").pack(fill="x", pady=(0, P(G.S1)))
        self._svc_lan_ip = self._lan_ip()
        _port = self._port_of(self.up.base)
        if self._svc_lan_ip:
            lr = tk.Frame(lbox, bg=C.CARD)
            lr.pack(fill="x", pady=(0, P(G.S1)))
            tk.Label(lr, text=tr("svc.lanUrl"), bg=C.CARD, fg=C.TEXT2, font=F(12), width=11,
                     anchor="w").pack(side="left")
            self.svc_lan_lbl = tk.Label(lr, text=f"http://{self._svc_lan_ip}:{_port}",
                                        bg=C.CARD, fg=C.INDIGO_T, font=F(13, "bold", mono=True),
                                        anchor="w")
            self.svc_lan_lbl.pack(side="left", fill="x", expand=True)
            self.btn(lr, tr("svc.copy"),
                     lambda: self._copy(self.svc_lan_lbl.cget("text")),
                     "plain").pack(side="right")
            tk.Label(lbox, text=tr("svc.lanNote", ip=self._svc_lan_ip, port=_port), bg=C.CARD,
                     fg=C.TEXT2, font=F(12), anchor="w", justify="left",
                     wraplength=P(820)).pack(fill="x", pady=(0, P(G.S1)))
        else:
            tk.Label(lbox, text=tr("svc.lanNoIp"), bg=C.CARD, fg=C.TEXT2, font=F(12),
                     anchor="w").pack(fill="x", pady=(0, P(G.S1)))
        for _k in ("svc.lanWin", "svc.lanKeyNote", "svc.lanWarn", "svc.engineIf"):
            tk.Label(lbox, text=tr(_k, port=_port), bg=C.CARD, fg=C.TEXT3, font=F(11),
                     anchor="w", justify="left", wraplength=P(820)).pack(fill="x", pady=(P(1), 0))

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

    # ---------- 服务页：引擎地址 / API key / 局域网 ----------
    def _svc_toggle_key(self):
        try:
            self.svc_key_entry.configure(show="" if self._svc_key_show.get() else "•")
        except Exception:
            pass

    def _svc_key_save(self):
        """保存服务页里填的地址 + 密钥：改 self.up、写配置、重建地址行。

        本机引擎是把密钥放进启动命令的（engine_argv 的 --api-key），运行中的
        引擎不会被改到 —— 所以说清楚要重启引擎才生效；客户端模式下一次请求就生效。
        """
        if not hasattr(self, "svc_key_entry"):
            return
        try:
            url = (self._svc_url_var.get() or "").strip().rstrip("/")
            key = (self._svc_key_var.get() or "").strip()
            if not url.startswith(("http://", "https://")):
                url = "http://" + url
            old = (self.up.base or "").rstrip("/")
            if not url:
                self.svc_key_msg.configure(text=tr("svc.keyUrlBad"), fg=C.RED)
                return
            if not key:
                self.svc_key_msg.configure(text=tr("svc.keyEmpty"), fg=C.RED)
                return
            same_url = (url == old)
            self._save({"upstream": url, "api_key": key})
            if same_url:
                # 只换了密钥：不必清掉连接状态，换掉 Upstream 对象即可
                self.up = Upstream(url, key)
                self.settings["upstream"] = url
                self.settings["api_key"] = key
                self._svc_refresh()
                self.svc_key_msg.configure(
                    text=(tr("svc.keySavedLocal") if self.local else tr("svc.keySavedClient")),
                    fg=C.GREEN_T)
                self._toast(tr("svc.keySaved"), 2400)
                return
            # 地址变了：重算本机 / 客户端身份、必要时重建导航。
            # 注意 apply_upstream 可能在身份变化时 build() 重建整棵树，
            # 这里的 self.svc_key_msg 等控件会失效，所以写提示放在它之后重新取。
            self.apply_upstream(url, key)
            try:
                msg = getattr(self, "svc_key_msg", None)
                if msg is not None and msg.winfo_exists():
                    msg.configure(text=tr("svc.keySavedAddr"), fg=C.GREEN_T)
            except Exception:
                pass
        except Exception as e:
            self.svc_key_msg.configure(text=str(e), fg=C.RED)

    def _svc_key_clear(self):
        if not hasattr(self, "svc_key_entry"):
            return
        # 清空密钥：只清配置 + 内存；运行中的引擎仍带旧 --api-key 直到重启
        self._svc_key_var.set("")
        self._save({"api_key": ""})
        self.up = Upstream(self.up.base, "")
        self.settings["api_key"] = ""
        self._svc_refresh()
        self.svc_key_msg.configure(
            text=(tr("svc.keyClearedLocal") if self.local else tr("svc.keyClearedClient")),
            fg=C.TEXT3)

    def _svc_key_test(self):
        if not hasattr(self, "svc_key_entry"):
            return
        try:
            url = (self._svc_url_var.get() or "").strip().rstrip("/")
            key = (self._svc_key_var.get() or "").strip()
            if not url.startswith(("http://", "https://")):
                url = "http://" + url
        except Exception:
            return
        self.svc_key_msg.configure(text=tr("svc.keyTesting"), fg=C.TEXT3)

        def work():
            ok, detail = False, ""
            try:
                up = Upstream(url, key)
                d = up.get_json("/v1/models", timeout=6)
                ok = isinstance(d, dict)
            except urllib.error.HTTPError as e:
                detail = "HTTP %d" % e.code + (" · " + tr("conn.badKey") if e.code in (401, 403) else "")
            except Exception as e:
                detail = str(e)

            def done():
                if not hasattr(self, "svc_key_msg"):
                    return
                try:
                    self.svc_key_msg.configure(
                        text=(tr("svc.keyTestOk") if ok else tr("svc.keyTestFail", e=detail)),
                        fg=(C.GREEN_T if ok else C.RED))
                except Exception:
                    pass

            self._ui(done)

        threading.Thread(target=work, daemon=True).start()

    def _svc_has_any(self):
        """启动器是否记录过任何请求（不限今天）。用来区分"今天还没有请求"
        与"一次都还没发过请求"，两者的下一步完全不同。"""
        return bool(self.mon)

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
        # /health 与启动器缓存都可能滞后（实测卸载后仍报 loaded=true）。
        # 全 App 关于"权重在不在"只有一个判定：_weights_in()。
        loaded = self._weights_in()
        loading = st.get("loading", hl.get("loading"))
        asleep = st.get("asleep")
        pct = hl.get("percent")

        # 状态胶囊
        for w in self.svc_chip_box.winfo_children():
            w.destroy()
        if loading:
            col, word = C.ORANGE_T, tr("top.loading")
        elif asleep:
            col, word = C.PURPLE_T, tr("svc.asleep")
        elif loaded:
            col, word = C.GREEN_T, tr("svc.ready")
        else:
            col, word = C.GRAY, tr("svc.unloaded")
        Chip(self.svc_chip_box, word, col).pack(side="left")

        model = model_display(st.get("model") or hl.get("model")) or tr("top.nomodel")
        self.svc_head.configure(text=f"{model}  ·  {st.get('engine') or '–'}")
        up_s = st.get("uptime_s")
        self.svc_up.configure(text=tr("svc.uptime", t=dur(up_s)) if up_s else "")

        # 进度：加载百分比，或读取提示词的实时进度。
        # 空字符串时把这一行拆掉（pack_forget），不要留一条空高度 ——
        # 详见 _page_svc 里 svc_prog_packed 的说明。
        _prog_txt = ""
        if loading and pct is not None:
            _prog_txt = tr("svc.loading", p=round(pct))
        elif live.get("state") == "reading" or live.get("phase") == "prefill":
            pt = live.get("prompt_tokens") or 0
            ctx = st.get("cache_max_tokens") or hl.get("max_context") or 0
            pct2 = (pt / ctx * 100) if ctx else 0
            _prog_txt = (f"{tr('svc.reading')}  {kt(pt)}"
                         + (f" / {kt(ctx)}  ({pct2:.0f}%)" if ctx else ""))
        elif live.get("state") == "generating":
            _prog_txt = (f"{tr('top.generating')}  {num(live.get('tok_s'), 1)} tok/s  ·  "
                         f"{kt(live.get('generated') or 0)} tok  ·  {num(live.get('elapsed_s'), 1)} s")
        self.svc_prog.configure(text=_prog_txt)
        if _prog_txt and not self.svc_prog_packed:
            self.svc_prog.pack(fill="x", pady=(P(G.S2), 0))
            self.svc_prog_packed = True
        elif not _prog_txt and self.svc_prog_packed:
            self.svc_prog.pack_forget()
            self.svc_prog_packed = False

        con = st.get("concurrency") or {}
        # serving 缺失时原本会印出 "0 / –" —— 一个带破折号的分母。
        # 分母未知就只报"在跑几个"，不硬凑成分数形式。
        _srv = con.get("serving")
        self.svc_kv["conc"].configure(
            text=((f"{con.get('running', 0)} / {_srv}" if _srv
                   else tr("svc.concOnly", n=con.get("running", 0)))
                  + f"  ·  {tr('svc.queued')} {con.get('queued', 0)}"
                  + f"  ·  {tr('svc.preempted')} {con.get('preempted', 0)}"))
        # "运行时"这一组的语义是"此刻引擎在怎么跑"，所以必须先有引擎在跑。
        # 之前直接取 /health 的 context/last_timings —— 那两个字段在卸载后
        # 依旧是配置值（256k、3250 tok/s），于是页面上同时出现
        # 「未加载模型」和「读 3250 tok/s」，读起来像在撒谎。
        ND = tr("svc.notLoaded")
        ctx = st.get("context") or {}
        # 「上下文」这一项原来写 native / max_positions，而引擎这两个字段
        # 都是 262144 —— 那是**容量**，不是"现在用了多少"。屏幕上读成
        # 「256k（max 256k）」，等于什么信息都没给。
        # 现在报 per-slot 的 ctx_used 合计 / 每槽容量。
        # 注意 ctx_used 的语义：它是**KV 缓存里还占着的上下文长度**，
        # 空闲槽位不清零（实测 idle 状态下仍是 111446）。所以这个数
        # 读作"缓存占用"而不是"正在处理多少 token"，标签也照此写。
        _slots = (self.M or {}).get("slots") or []
        _used = sum((s.get("ctx_used") or 0) for s in _slots) if _slots else None
        if _used is None:
            _used = ((self.M or {}).get("live") or {}).get("prompt_tokens")
        # 分母必须能兜住"引擎没上报容量"：之前直接取 st["context"]["native"]，
        # 引擎这一版没有 st.context 时它等于 0，页面就印出 "109k / 0" ——
        # 一个分母为零的分数，读起来像程序算错了。
        # 取不到容量时只报占用、不写分数（"109k（容量未上报）"）。
        _cap = ctx.get("native") or st.get("cache_max_tokens") or hl.get("max_context") or 0
        if not loaded:
            _ctx_txt = ND
        elif _used and _cap:
            _ctx_txt = f"{kt(_used)} / {kt(_cap)} · {round(_used / _cap * 100)}%"
        elif _used:
            _ctx_txt = tr("svc.ctxNoCap", n=kt(_used))
        elif _cap:
            _ctx_txt = f"— / {kt(_cap)}"
        else:
            _ctx_txt = "–"
        self.svc_kv["ctx"].configure(text=_ctx_txt)
        # 这两项同理：字段缺失时报 "–"，不报 0 —— 0 是一个具体的数值，
        # 会让人以为"上限被设成了 0"，而实际只是引擎没给这一项。
        _el = ctx.get("elastic_kv_ceiling")
        self.svc_kv["elastic"].configure(
            text=(kt(_el) if (loaded and _el) else ("–" if loaded else ND)))
        vis = st.get("vision") or {}
        self.svc_kv["vision"].configure(
            text=(tr("svc.enabled") if vis.get("enabled") else tr("svc.disabled")) +
                 (tr("svc.availParen", v=tr("svc.available"))
                  if vis.get("available") else ""))
        so = st.get("structured_output") or {}
        self.svc_kv["struct"].configure(
            text=f"{so.get('method') or '–'}" +
                 (f"  ·  {tr('svc.constrained')}" if so.get("constrained_decoding") else ""))
        self.svc_kv["dialects"].configure(text="  ".join(st.get("dialects") or []) or "–")
        _cm = st.get("cache_max_tokens")
        self.svc_kv["cache"].configure(
            text=(kt(_cm) if (loaded and _cm) else ("–" if loaded else ND)))
        lt = st.get("last_timings") or {}
        self.svc_kv["last"].configure(
            text=(f"{tr('svc.read')} {num(lt.get('prompt_per_second'), 0)} tok/s  ·  "
                  f"{tr('svc.write')} {num(lt.get('predicted_per_second'), 1)} tok/s")
            if loaded else ND)
        dn, da = lt.get("draft_n") or 0, lt.get("draft_n_accepted") or 0
        self.svc_kv["draft"].configure(
            text=(f"{round(da / dn * 100)}%  ({da}/{dn})" if (loaded and dn) else ("–" if loaded else ND)))

        # 省钱统计（今日/7 天，依赖 self.mon）。_svc_refresh 每轮轮询都调（~2.5s），
        # 而 _sav_recalc 要读价格表 → 合并历史 → 写历史文件 → 重画 Canvas。
        # 数据没变就别重算/重写盘：以「请求记录条数 + 最后一条 id」做签名。
        _sig = (len(self.mon or []),
                (self.mon[0].get("id") if self.mon else None))
        if getattr(self, "_sav_sig", None) != _sig:
            self._sav_sig = _sig
            self._sav_recalc()

        # 今日统计明细（成功/失败/均速/token/首字）—— 今日请求数在指标卡，
        # 这里只放补充信息，不再重复同一件事。
        t = self._svc_today_stats()
        if t:
            self.svc_today["success"].configure(text=f"{t['rate']:.0f}%")
            self.svc_today["failed"].configure(text=str(t["bad"]))
            self.svc_today["in"].configure(text=kt(t["in"]))
            self.svc_today["out"].configure(text=kt(t["out"]))
            self.svc_today["speed"].configure(text=f"{t['speed']:.1f} tok/s")
            self.svc_today["ttft"].configure(text=f"{t['ttft']:.2f} s")
            self.svc_today_note.configure(
                text="" if loaded else tr("svc.todayHist"))
        else:
            # 六个格子全是 "–" 会让人以为是坏了。说清楚是"暂无请求记录"，
            # 并给出下一步该干什么 —— 空状态必须带出路。
            for k in self.svc_today:
                self.svc_today[k].configure(text="–")
            # 空状态的引导语必须跟着**真实状态**走：未加载时说"引擎已就绪"
            # 会让用户直接去对话页发消息，然后收到 503。
            if not loaded:
                self.svc_today_note.configure(text=tr("svc.noDataUnloaded"))
            else:
                self.svc_today_note.configure(
                    text=tr("svc.noDataHint") if not self._svc_has_any() else tr("svc.noData"))

        # 接入指南（地址行 + 局域网地址随 self.up.base 变；密钥输入框不在这里覆盖，
        # 免得用户敲到一半的输入被轮询刷掉）
        for name, path in (("OpenAI", "/v1"), ("Anthropic", "/v1/messages"),
                           ("Responses", "/v1/responses")):
            self.svc_urls[name].configure(text=self.up.base + path)
        _auth = ' -H "Authorization: Bearer $KEY"' if (getattr(self.up, "key", "") or "") else ""
        self.svc_curl.configure(
            text=f"{tr('svc.example')}:  curl {self.up.base}/v1/chat/completions{_auth} "
                 f"-H 'Content-Type: application/json' -d '{{\"model\":\"{model}\",\"messages\":[{{\"role\":\"user\",\"content\":\"hi\"}}]}}'")
        try:
            # 引擎地址 / API key 的输入框是用户正在改的，不跟 self.up 同步
            if hasattr(self, "svc_lan_lbl") and self._svc_lan_ip:
                self.svc_lan_lbl.configure(
                    text=f"http://{self._svc_lan_ip}:{self._port_of(self.up.base)}")
        except Exception:
            pass

        # 引擎进程
        state = tr("svc.st." + (self.engine_state if self.engine_state in
                                ("idle", "starting", "running", "stopping", "failed")
                                else "idle"))
        if not self.local:
            self.svc_eng.configure(text=tr("svc.localOnly"))
        else:
            # 本机引擎没配 engine_cmd 时，启动器会用「basalt serve --config 配置文件」
            # 自动拼出启动命令，启停按钮照常可用。原来这里一律写「未配置 engine_cmd，
            # 顶栏不显示启停按钮」+「引擎位于远程服务器」，与同屏能点的启动/停止按钮
            # 直接打架。
            cmd = self.engine_cmd or tr("eng.autoCmd")
            self.svc_eng.configure(text=f"{cmd}\n{tr('svc.stateSep', v=state)}"
                                        + (f"  ·  PID {self.engine_proc.pid}" if self.engine_alive() else ""))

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

    @staticmethod
    def _newest_engine_bin(root):
        """在 root 下找 basalt-v<ver>-*/bin/basalt.exe，取版本号最大的那个。

        同一台机器升级后旧版本目录通常不会删，随便挑一个会让引擎跑成旧版。
        """
        try:
            vers = [d for d in os.listdir(root)
                    if d.lower().startswith("basalt-v")
                    and os.path.isdir(os.path.join(root, d))]
        except Exception:
            return ""
        vers.sort(key=lambda s: [int(x) if x.isdigit() else 0
                                 for x in re.findall(r"\d+", s)], reverse=True)
        for d in vers:
            p = os.path.join(root, d, "bin", "basalt.exe")
            if os.path.isfile(p):
                return p
        return ""

    def eng_engine_root(self):
        """引擎根目录（含 docs/、serve/、bin/、.venv/ 的那一层）。找不到返回 ""。

        引擎页可能一次都没打开过，eng_engine_dir 还是空的 —— 此时用 eng_detect()
        现场探一遍（只是几次 isdir，很便宜），否则文档页会永远读不到目录、
        一直停在"正在读取文档目录…"。
        """
        for cand in (getattr(self, "eng_engine_dir", "") or "",
                     self.engine_cwd or ""):
            if cand and os.path.isdir(os.path.join(cand, "docs")):
                return cand
        try:
            _, d, _ = self.eng_detect()
        except Exception:
            return ""
        if d and os.path.isdir(os.path.join(d, "docs")):
            self.eng_engine_dir = d      # 记下来，下次不再探
            return d
        return ""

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
        cfg_dir = os.path.dirname(cfg) if cfg else (self.engine_cwd or APP_HOME)
        # 用户/版本卡显式设过的 engine_dir 是最高优先：切换版本 = 改写这个字段，
        # 若 eng_detect 仍按「配置目录里最新的那个 basalt-v*」挑，切换后一重载
        # 又被挑回新版 —— 「切换旧引擎无效」就是这个原因。
        # （engine_argv 早就会优先读它；这里把 eng_detect 也对齐。）
        pref = str(((getattr(self, "settings", None) or {}).get("engine_dir")
                    or getattr(self, "engine_cwd", "") or "")).strip()
        if pref and os.path.isdir(pref):
            pex = os.path.join(pref, "bin", "basalt.exe")
            if not os.path.isfile(pex):
                pex = os.path.join(pref, "basalt.exe")
            if os.path.isfile(pex):
                # engine_dir 语义就是「含 bin/ 的那层」，直接用
                return cfg, pref, pex
        # 引擎二进制有三种常见落位，必须按顺序全试：
        #   1. 配置同目录的 bin\basalt.exe（配置就放在引擎根里）
        #   2. 配置同目录的 basalt-v<ver>-windows-x64\bin\basalt.exe
        #      ——开发机上就是这种：配置在引擎根目录，二进制在 basalt-v0.7.x-windows-x64\
        #      旧代码只试第 1、3 种，所以 eng_exe 恒为 None，自动推导的启动命令
        #      也就恒不存在，只能靠 engine_cmd 指向的 bat，而那个 bat 是坏的。
        #   3. 配置同目录直接放 basalt.exe
        exe = ""
        for p in (os.path.join(cfg_dir, "bin", "basalt.exe"),
                  self._newest_engine_bin(cfg_dir),
                  os.path.join(cfg_dir, "basalt.exe"),
                  os.path.join(cfg_dir, "bin", "basalt")):
            if p and os.path.isfile(p):
                exe = p
                break
        # engine_dir 语义是「引擎根目录」（含 bin\ 与 .venv\ 的那层），
        # 不是配置所在目录。venv python 与模型相对路径都靠它推。
        engine_dir = os.path.dirname(os.path.dirname(exe)) if exe else cfg_dir
        return cfg, engine_dir, exe

    def eng_load(self):
        """读配置文件到 self.eng_cfg。"""
        cfg, engine_dir, exe = self.eng_detect()
        self.eng_cfg_path = cfg
        self.eng_engine_dir = engine_dir
        self.eng_exe = exe
        self.eng_cfg_err = ""
        self._eng_clean = None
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
            self._eng_clean = self._eng_dump(self.eng_cfg)
        except Exception as e:
            self.eng_cfg = None
            self.eng_cfg_err = f"{tr('eng.cfgBad')}: {e}"

    @staticmethod
    def _eng_dump(cfg):
        """配置的可比较快照：用来判断界面上有没有没保存的改动。"""
        try:
            return json.dumps(cfg, sort_keys=True, ensure_ascii=False)
        except Exception:
            return ""

    def _eng_missing_models(self):
        """配置里指向本机找不到的权重文件的条目。"""
        miss = []
        for m in ((self.eng_cfg or {}).get("models") or []):
            alias = str(m.get("alias") or "?").strip() or "?"
            rel = str(m.get("model") or "").strip()
            if not rel:
                miss.append("%s — %s" % (alias, tr("eng.modelNoFile")))
                continue
            p = self._model_abs(rel)
            if not os.path.isfile(p):
                miss.append("%s → %s" % (alias, p))
        return miss

    def eng_save(self, ask=False):
        """原子写入配置文件，并留一份 .bak。

        写盘前检查每条 models[].model 按引擎的规则能不能找到文件。ask=True
        （用户在界面上主动点保存）时弹窗问一句、默认不写；ask=False（后台线程
        调用）一律不弹窗，只记一行错误日志并放弃 —— 后台线程弹窗会卡死界面。
        """
        if not self.eng_cfg_path or self.eng_cfg is None:
            return False
        miss = self._eng_missing_models()
        if miss:
            self._eng_log(tr("eng.saveMissing", n=len(miss), l="; ".join(miss)), "error")
            if not ask:
                return False
            if not mb.askyesno(tr("eng.save"),
                               tr("eng.saveMissingAsk", n=len(miss), l="\n".join(miss)),
                               default="no"):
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
            self._eng_clean = self._eng_dump(self.eng_cfg)
            self._eng_log(tr("eng.cfgSaved", p=self.eng_cfg_path))
            return True
        except Exception as e:
            self._eng_log(tr("eng.cfgSaveErr", e=str(e)), "error")
            return False

    def _cfg_base(self):
        """引擎解析模型相对路径的基准目录。

        引擎把 models[].model 当成「相对配置文件所在目录」的路径，
        所以启动器写进配置的任何相对路径都必须以这里为基准。
        早先用 eng_engine_dir 当基准，写出去的是 ../models/x.basalt，
        引擎会去找 D:/models/x.basalt —— 下载完加进配置就报找不到文件。
        """
        p = self.eng_cfg_path or ""
        return os.path.dirname(p) if p else (self.eng_engine_dir or "")

    def _model_rel(self, path):
        """把绝对路径写成引擎认的相对路径（相对配置文件所在目录）。"""
        base = self._cfg_base()
        if not base:
            return path.replace("\\", "/")
        try:
            return os.path.relpath(path, base).replace("\\", "/")
        except ValueError:          # 跨盘符时 relpath 直接抛错
            return path.replace("\\", "/")

    def _model_abs(self, rel):
        """把配置里的 model 字段还原成绝对路径（引擎的解析规则）。"""
        rel = str(rel or "").strip()
        if not rel:
            return ""
        if os.path.isabs(rel):
            return rel
        return os.path.normpath(os.path.join(self._cfg_base(), rel))

    @staticmethod
    def _lan_ip():
        """本机局域网 IPv4（无则空串）。往 8.8.8.8 发一个 UDP 包只取路由出口地址，
        不真的发包、不发 DNS。"""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
            finally:
                s.close()
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                return ip
        except Exception:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                    return ip
        except Exception:
            pass
        return ""

    @staticmethod
    def _port_of(base, default=8080):
        try:
            from urllib.parse import urlsplit
            p = urlsplit(base if "://" in (base or "") else "http://" + (base or ""))
            return p.port or default
        except Exception:
            return default

    def eng_scan_models(self):
        """扫描配置文件目录与 models/ 下的 .basalt 文件。

        候选目录与模型页离线列表（_models_local_scan）是同一组：models_dir、
        引擎配置所在目录、engine_cwd、引擎根目录及其 models/、配置目录的
        models/。engine_dir 没探测到（刚装引擎 / 改了路径）时也要用配置目录
        和 models_dir 扫，不能直接清空 —— 否则「权重文件」列表会和模型页对不上。
        """
        files = []
        base = self.eng_engine_dir or ""
        cfg_dir = os.path.dirname(self.eng_cfg_path) if getattr(self, "eng_cfg_path", "") else ""
        cwd = self.engine_cwd or ""
        dirs = []
        for d in (self.models_dir, cfg_dir, cwd,
                  base, os.path.join(base, "models") if base else "",
                  os.path.join(cwd, "models") if cwd else "",
                  os.path.join(cfg_dir, "models") if cfg_dir else "",
                  self._cfg_base()):
            if d:
                dirs.append(d)
        # 同一块目录可能被写成两种样子（models_dir 用正斜杠、配置目录拼出来是
        # 反斜杠），按字符串去重会漏，同一个文件就在列表里出现两遍。
        uniq, _dk = [], set()
        for d in dirs:
            if not d or path_key(d) in _dk:
                continue
            _dk.add(path_key(d))
            uniq.append(d)
        seen = set()
        for d in uniq:
            if not os.path.isdir(d):
                continue
            try:
                for name in os.listdir(d):
                    if not name.lower().endswith(".basalt"):
                        continue
                    p = os.path.realpath(os.path.join(d, name))
                    if path_key(p) in seen or not os.path.isfile(p):
                        continue
                    seen.add(path_key(p))
                    files.append({"path": p, "name": name,
                                  "size": os.path.getsize(p),
                                  "rel": self._model_rel(p)})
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

    def _listen_pid_by_port(self, port):
        """用 iphlpapi 的 GetExtendedTcpTable 直接查监听 PID，不调外部命令。

        为什么不用 netstat：PyInstaller 的 windowed 包里，子进程的 stdout
        管道偶尔拿不到内容（同一份代码在源码运行时正常、打包后就解析不到），
        表现成"引擎明明在跑却说没检测到"。直接问 Windows 要 TCP 表最稳，
        不依赖控制台、不依赖代码页、也不受 subprocess 环境影响。
        """
        try:
            import socket as _s
            AF_INET, AF_INET6 = 2, 23
            TCP_TABLE_OWNER_PID_LISTENER = 3
            rows = {}
            for af in (AF_INET, AF_INET6):
                size = ctypes.c_ulong(0)
                # 先拿所需缓冲区大小
                ctypes.windll.iphlpapi.GetExtendedTcpTable(
                    None, ctypes.byref(size), False, af,
                    TCP_TABLE_OWNER_PID_LISTENER, 0)
                if size.value == 0:
                    continue
                buf = ctypes.create_string_buffer(size.value)
                ret = ctypes.windll.iphlpapi.GetExtendedTcpTable(
                    buf, ctypes.byref(size), False, af,
                    TCP_TABLE_OWNER_PID_LISTENER, 0)
                if ret != 0:
                    continue
                n = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ulong))[0]
                # 每个 MIB_TCPROW_OWNER_PID 是 6 个 DWORD（24 字节），
                # IPv6 版本是 7 个 DWORD（28 字节）
                stride = 24 if af == AF_INET else 28
                base = ctypes.addressof(buf) + 4
                for i in range(n):
                    off = base + i * stride
                    if af == AF_INET:
                        # dwLocalAddr(4) dwLocalPort(4) dwRemoteAddr(4)
                        # dwRemotePort(4) dwState(4) dwOwningPid(4)
                        lport = ctypes.cast(off + 8, ctypes.POINTER(ctypes.c_ulong))[0]
                        pid = ctypes.cast(off + 20, ctypes.POINTER(ctypes.c_ulong))[0]
                    else:
                        # dwLocalAddr(16) dwLocalScopeId(4) dwLocalPort(4) ...
                        lport = ctypes.cast(off + 20, ctypes.POINTER(ctypes.c_ulong))[0]
                        pid = ctypes.cast(off + 24, ctypes.POINTER(ctypes.c_ulong))[0]
                    # 端口是网络字节序，取低 16 位后反字节序
                    p = _s.ntohs(lport & 0xFFFF)
                    if p == port and pid:
                        rows[pid] = p
            return next(iter(rows), None)
        except Exception:
            return None

    def _proc_name_by_pid(self, pid):
        """按 PID 取进程名（tasklist 失败时的兜底，用 Win32 API 直查）。"""
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.c_ulong(1024)
                if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                        h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value)
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            pass
        return ""

    def eng_port_pid(self, fresh=False):
        """按监听端口找进程（Windows 用 netstat）。

        返回 dict 含 pid / name / port / is_engine。端口必须精确匹配，
        不用子串（":1" 会误匹配 ":18080"）。非引擎进程也会返回，但
        is_engine=False，界面只提示、不会结束它。

        fresh=True：跳过缓存。界面刷新必须用，否则「停止引擎 → 立刻
        重新探测」会读到停止前的旧结果，看起来像引擎还在。
        """
        if sys.platform != "win32":
            return None
        try:
            port = urllib.parse.urlparse(self.up.base).port or 8080
        except Exception:
            port = 8080
        now = time.time()
        cached = getattr(self, "_port_pid_cache", None)
        if not fresh and cached and cached[0] == port and now - cached[1] < 2.0:
            return cached[2]
        needle = f":{port}"

        # 首选：直接问 Windows 要监听 PID（不依赖 netstat 子进程）
        api_pid = self._listen_pid_by_port(port)
        if api_pid:
            name = ""
            try:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {api_pid}", "/FO", "CSV", "/NH"],
                                   capture_output=True, timeout=8,
                                   creationflags=(0x08000000 if sys.platform == "win32" else 0))
                raw = r.stdout
                txt = raw.decode("gbk", "replace") if isinstance(raw, bytes) else (raw or "")
                name = txt.strip().split(",")[0].strip('"')
            except Exception:
                pass
            if not name:
                name = self._proc_name_by_pid(api_pid)
            result = {"pid": api_pid, "name": name, "port": port,
                      "is_engine": self._port_confirms_engine(port, name)}
            self._port_pid_cache = (port, now, result)
            return result

        try:
            # 兜底：netstat。显式给 encoding，避免 windowed 包下默认编码退化。
            raw = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=10,
                                 creationflags=(0x08000000 if sys.platform == "win32" else 0)).stdout
            out = raw.decode("gbk", "replace") if isinstance(raw, bytes) else (raw or "")
        except Exception:
            self._port_pid_cache = (port, now, None)
            return None
        # 探活是否给足超时：只有在后台线程里才等得起 3 秒。
        # 界面线程上探活必须极短，否则切页面会卡（网络慢时尤其明显）。
        sync_probe = threading.current_thread() is not threading.main_thread()
        for line in out.splitlines():
            parts = line.split()
            up = line.upper()
            if len(parts) < 5:
                continue
            # netstat -ano: Proto / Local Address / Foreign Address / State / PID
            local = parts[1]
            if not local.endswith(needle):
                continue
            if not parts[-1].isdigit():
                continue
            # 判断"在监听"：优先看 LISTENING 字样；若状态列被本地化/编码弄坏，
            # 退而看对端地址是否为通配 0.0.0.0:0 / [::]:0 —— 只有监听态没有
            # 对端，ESTABLISHED 一定带着具体对端端口。
            foreign = parts[2]
            is_listen = ("LISTENING" in up
                         or foreign in ("0.0.0.0:0", "[::]:0", "*:*"))
            if not is_listen:
                continue
            pid = int(parts[-1])
            name = ""
            try:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                   capture_output=True, timeout=8,
                                   creationflags=(0x08000000 if sys.platform == "win32" else 0))
                raw = r.stdout
                txt = raw.decode("gbk", "replace") if isinstance(raw, bytes) else (raw or "")
                name = txt.strip().split(",")[0].strip('"')
            except Exception:
                pass
            result = {"pid": pid, "name": name, "port": port,
                      "is_engine": self._port_confirms_engine(port, name, sync=sync_probe)}
            self._port_pid_cache = (port, now, result)
            return result
        self._port_pid_cache = (port, now, None)
        return None

    def _port_confirms_engine(self, port, name, sync=True):
        """端口归属判定：进程名像引擎，或该端口确实在讲 basalt 的协议。

        为什么不能只看进程名：本机部署里 8080 实际由 .venv 的 python.exe 持有
        （basalt.exe 只是宿主进程，推理跑在 python 子进程里），只认 basalt*
        会让界面在引擎正常服务时显示"没有检测到引擎进程"。

        为什么也不能只看 python：把通用解释器一律当引擎，点「停止」就会杀掉
        用户自己的其他 Python 程序。所以 python 必须再过一道端口探活 ——
        只有该端口回出 basalt 的健康检查，才认定它是引擎。

        sync=False：探活用较短超时。界面切换页面时会调这个方法，不能为了
        判进程名把整个界面卡住 3 秒；但也不能太短——首次连接要建 TCP、
        读 URL，0.6 秒在机器忙（加载模型时 CPU 全占）会直接超时，
        结果就是"引擎明明在跑却说没检测到"。
        """
        if self._looks_like_engine(name):
            return True
        base = os.path.splitext(os.path.basename((name or "").strip('"')))[0].lower()
        if base not in ("python", "python3", "pythonw"):
            return False
        try:
            d = self.up.get_json("/health", timeout=(3 if sync else 1.5))
        except urllib.error.HTTPError as e:
            # 401/403：端口后面确实有个要鉴权的 HTTP 服务（引擎开了 --api-key
            # 而这里 key 没配/配错时就是这样）。这也算"是引擎"，否则会误报
            # "没有检测到引擎进程"，让用户去点「启动」撞端口。
            return e.code in (401, 403)
        except Exception:
            return False
        # basalt 的 /health 回 {"status": ...}；别的 python 服务即使占了 8080
        # 也极难恰好回出这个结构
        return isinstance(d, dict) and ("status" in d or "service" in d)

    def _eng_log(self, msg, lvl="info"):
        self.lq.put(("lines", [{"t": time.time(), "src": "proc", "lvl": lvl, "msg": msg}]))

    def _engine_root_pid(self, pid, max_up=5):
        """从监听 8080 的进程往上爬，返回最外层的引擎根进程 PID。

        判断"还是引擎"用名字：basalt*.exe 与 python*.exe（venv 里的解释器）。
        爬到一个不是引擎的进程（比如 explorer.exe、启动器自己）就停，
        避免误把别人的父进程拖进 taskkill 的树里。
        """
        if sys.platform != "win32" or not pid:
            return pid
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process | "
                 "Select-Object ProcessId,ParentProcessId,Name | "
                 "ConvertTo-Csv -NoTypeInformation"],
                capture_output=True, text=True, errors="replace", timeout=15).stdout
        except Exception:
            return pid
        parent, name = {}, {}
        for line in (out or "").splitlines()[1:]:
            cols = [c.strip('"') for c in line.split(",")]
            if len(cols) < 3 or not cols[0].isdigit():
                continue
            try:
                name[int(cols[0])] = cols[2].lower()
                parent[int(cols[0])] = int(cols[1]) if cols[1].isdigit() else 0
            except ValueError:
                continue

        def is_engine_pid(p):
            n = name.get(p, "")
            b = os.path.splitext(n)[0]
            return b.startswith("basalt") or b in ("python", "python3", "pythonw")

        root = pid
        cur = pid
        for _ in range(max_up):
            up = parent.get(cur, 0)
            if not up or not is_engine_pid(up):
                break
            root, cur = up, up
        return root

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
                # taskkill /T 只往下杀子进程。basalt 的进程链是
                #   basalt.exe → python(-m serve.server) → python(监听 8080) → basalt.exe
                # 监听者通常是倒数第二个，它 parent 的上面还有两层。
                # 只杀监听者会留下父进程，父进程仍持有显卡上下文与日志管道，
                # 下次启动容易出现"端口已释放但显存被占"的怪状。
                # 所以先向上找到祖先链，把最外层 basalt 进程连同子树一起收掉。
                root = self._engine_root_pid(info["pid"])
                subprocess.run(["taskkill", "/PID", str(root), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=_NO_WINDOW)
                if root != info["pid"]:
                    subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=_NO_WINDOW)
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
                r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                   errors="replace", creationflags=_NO_WINDOW)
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
        """停守护 → 停引擎 → 确保端口真的空出来。

        端口不空就起新进程，新进程 bind 不上 8080，会立刻退出，
        表现成"引擎重启失败"，而日志看起来一切正常。

        全过程把状态机置为 stopping：顶栏要显示「正在停止…」而不是继续
        挂着上一轮的「就绪 · 模型名」，三颗按钮也要一起灰掉。
        """
        self.engine_stop_req.set()
        self.engine_state = "stopping"
        self._ui(self._eng_paint_offline)
        if self.watchdog_stop_cmd:
            self._run_cmd_sync(self.watchdog_stop_cmd, tr("eng.watchdogStop"))
            time.sleep(0.8)
        self._port_pid_cache = None
        if self.engine_stop_cmd:
            self._run_cmd_sync(self.engine_stop_cmd, tr("eng.stop"))
        elif self.engine_alive():
            self.engine_stop()
        else:
            self.eng_kill_port_pid()
        # 等端口释放：每轮都清缓存，否则 2 秒缓存会让这个循环白跑
        ok = False
        for _ in range(60):
            self._port_pid_cache = None
            if not self.eng_port_pid() and not self.engine_alive():
                ok = True
                break
            time.sleep(0.5)
        if not ok:
            # 还没让出来：按端口持有者强杀（eng_kill_port_pid 内部会再判一次归属，
            # 不是引擎就不会动它，避免误杀别人的服务）
            self._port_pid_cache = None
            if self.eng_port_pid():
                self.eng_kill_port_pid()
                for _ in range(20):
                    self._port_pid_cache = None
                    if not self.eng_port_pid():
                        ok = True
                        break
                    time.sleep(0.5)
            else:
                ok = True
        # 停成功了就把状态落到 idle，并清掉上一轮的"就绪耗时"。
        # 不清 engine_ready_s，下一次启动会被 watchdog 当成"早就 ready 了"，
        # 顶栏秒表不出现，用户以为点了没反应。
        if ok:
            self.engine_state = "idle"
            self.engine_ready_s = 0.0
            self._ready_at = 0.0
            self._ui(self._eng_paint_offline)
        else:
            self._eng_log(tr("eng.stopTimeout"), "warn")
        return ok

    def _eng_paint_offline(self):
        """引擎停了/正在停：把界面上属于"上一轮引擎"的读数清掉。

        self.M 是状态流的最后一帧快照，引擎停了它也不会自己消失。
        不清的话概览会一直挂着「就绪 · 旧模型名」和上一次的速率，
        而顶栏已经写着「引擎未运行」—— 一屏之内自相矛盾。
        """
        if self.M:
            self._M_last = dict(self.M)      # 留给概览画"上一轮"的趋势与专家分布
        self.M = None
        self.S_health = None
        self.S_status = None
        self.connected = False
        # 端口缓存也要作废：引擎刚被杀，缓存里还留着 2 秒前的 PID，
        # 按钮同步会据此把「停止」判成可点（实测停止后仍写着可点）。
        self._port_pid_cache = None
        self.eng_port_pid_info = None
        # 队列里可能还压着断线前收到的帧，不清就会在下一帧被重新灌回 self.M
        for _q in (getattr(self, "q", None), getattr(self, "sq", None)):
            if _q is None:
                continue
            try:
                while True:
                    _q.get_nowait()
            except Exception:
                pass
        try:
            self.redraw(force=True)
        except Exception:
            pass
        try:
            self._sync_engine_btns()
        except Exception:
            pass
        try:
            self._banner_sync()
        except Exception:
            pass
        try:
            self._eng_refresh_status()
        except Exception:
            pass

    def eng_start_all(self):
        """起引擎（必要时先起守护）。在后台线程里跑（engine_start 会起子进程）。"""
        argv, cwd, err = self.engine_argv()
        if not argv:
            self._eng_log(err or tr("eng.noStartCmd"), "error")
            self._ui(lambda: self._toast(tr("eng.noStartCmd"), 3000))
            return False
        self.engine_start()
        if self.watchdog_start_cmd:
            time.sleep(2.0)
            self._run_cmd_sync(self.watchdog_start_cmd, tr("eng.watchdogStart"))
        return True

    def eng_start_click(self):
        """「启动」按钮：立刻给反馈，真正的活交后台线程。

        之前直接把 eng_start_all 挂在按钮上，它在主线程里 Popen + 探路径，
        点下去界面要顿一下，而且没有任何"我收到了"的提示。
        """
        if self.eng_busy():
            return
        self._toast(tr("eng.startQueued"), 2000)
        # 同理：状态先在主线程落到 starting，界面立刻跟上，不等后台线程。
        self.engine_state = "starting"
        self.engine_started_at = time.time()
        self._sync_engine_btns()
        self._banner_sync()
        self.draw_top()
        threading.Thread(target=self.eng_start_all, daemon=True).start()

    def eng_restart(self):
        if self.eng_busy():
            return
        self._toast(tr("eng.restartQueued"), 2000)
        # 标志在**主线程**先置位并立刻刷界面：等后台线程去置位，中间那一帧
        # 顶栏与提示条还写着上一轮状态，用户会以为没点上。
        self._restarting = True
        self._sync_engine_btns()
        self._banner_sync()
        self.draw_top()
        threading.Thread(target=self._eng_restart, daemon=True).start()

    def eng_stop_click(self):
        if self.eng_busy():
            return
        self._toast(tr("eng.stopQueued"), 2000)
        self.engine_stop_req.set()
        self.engine_state = "stopping"
        self._sync_engine_btns()
        self._banner_sync()
        self.draw_top()
        threading.Thread(target=self.eng_stop_all, daemon=True).start()

    def _eng_restart(self):
        # 重启 = 停净 + 再起，中间有 1~2 秒空窗（eng_stop_all 把状态落到 idle、
        # 这里还要 sleep 1 秒）。不打这个标志，那两秒里顶栏会写「引擎已停止 ·
        # 到引擎页可重新启动」、提示条也这么说，而用户明明点的是重启 ——
        # 看起来像重启失败停在半路。标志期间一律按"正在重启"显示。
        self._restarting = True
        try:
            self._eng_log(tr("eng.restarting"))
            self.eng_stop_all()
            time.sleep(1.0)
            self.eng_start_all()
        finally:
            self._restarting = False

    # ---------- 引擎页界面 ----------
    def _page_eng(self):
        f = self.pages["eng"]
        inner = self._wrap_scroll_page(f, "eng")
        self.eng_inner = inner

        def section(title, sub=None):
            """卡片骨架。返回 (内容容器, 头部容器)。

            头部容器单独返回，是为了把「刷新」「重新读取」这类**次要但常用**的
            动作放到标题行右端 —— 之前刷新被 pack(side="right") 甩到底部操作行
            的最右边，与「启动/停止/重启」隔着整行空白，视觉上像飘在那儿；
            而 macOS 惯例是把这类工具动作收在标题行，与正文操作分层。
            """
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
            return box.inner, head

        def sec(title, sub=None):
            """只要内容容器时的简写。"""
            return section(title, sub)[0]

        # 0) 引擎版本提示条。默认不占位：查完确实是新版才 pack 进来，
        #    已是最新或查询失败时整条不存在，避免每次打开都看到一句"无更新"。
        _ubar_bg = mix(C.CARD, C.ORANGE, 0.28 if C.CARD == "#2C2C2E" else 0.12)
        _ubar_fg = mix(C.ORANGE, C.TEXT, 0.30 if C.CARD == "#2C2C2E" else 0.45)
        self.eng_update_bar = tk.Frame(inner, bg=_ubar_bg)
        self.eng_update_lbl = tk.Label(
            self.eng_update_bar, text="", bg=_ubar_bg,
            fg=_ubar_fg, font=F(13), anchor="w", justify="left",
            wraplength=P(760))
        self.eng_update_lbl.pack(side="left", fill="x", expand=True,
                                 padx=(P(G.PAGE), P(G.S2)), pady=P(G.S2))
        self.eng_update_btn = Btn(self.eng_update_bar, tr("ev.previewTitle"),
                                  self._ev_open_latest, kind="plain", h=26)
        self.eng_update_btn.pack(side="right", padx=(0, P(G.PAGE)))
        self.eng_update_shown = False

        # 1) 进程
        s1, h1 = section(tr("eng.proc"))
        self.eng_proc_lbl = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                                     justify="left", wraplength=P(860))
        self.eng_proc_lbl.pack(fill="x")
        # 上次启动失败的原因（默认不显示；失败后在 _eng_paint_status 里 pack 出来）
        self.eng_err_lbl = tk.Label(s1, text="", bg=C.CARD, fg=C.RED_T, font=F(13), anchor="w",
                                    justify="left", wraplength=P(860))
        # 完整启动命令：11 号等宽、TEXT3 灰。它不是给人"读"的，是给人"核对"的
        # （--config 指到哪、--python 用的哪个解释器），所以缩到最小字号、压成灰色，
        # 与上面那句人话正文形成明确的主次。
        self.eng_cmd_lbl = tk.Label(s1, text="", bg=C.CARD, fg=C.TEXT3, font=F(11, mono=True),
                                    anchor="w", justify="left", wraplength=P(860))
        self.eng_cmd_lbl.pack(fill="x", pady=(P(G.S1), 0))
        r1 = tk.Frame(s1, bg=C.CARD)
        r1.pack(fill="x", pady=(P(G.S2), 0))
        self.b_eng_start = self.btn(r1, tr("eng.start"), self.eng_start_click, "primary")
        self.b_eng_start.pack(side="left")
        self.b_eng_stop = self.btn(r1, tr("eng.stop"), self.eng_stop_click, "danger")
        self.b_eng_stop.pack(side="left", padx=(P(G.S2), 0))
        self.b_eng_restart = self.btn(r1, tr("eng.restart"), self.eng_restart, "secondary")
        self.b_eng_restart.pack(side="left", padx=(P(G.S2), 0))
        # 「设置向导」已移除：用户明确要求不要首次设置。装引擎这件事本页
        # 第 6 张卡「引擎版本」已经能一键完成（扫描已装目录 + 安装最新版 +
        # 设为当前），不需要再走一遍问答式向导。
        self.btn(h1, tr("eng.refresh"), self.eng_refresh, "plain").pack(side="right")
        # 服务页的地址 / 密钥编辑区：如果正在编辑中（切走再回来）保留未保存的输入
        try:
            if hasattr(self, "_svc_url_var"):
                self._svc_url_var.set(self.up.base or "")
                self._svc_key_var.set(getattr(self.up, "key", "") or "")
        except Exception:
            pass

        # 2) 配置文件
        s2, h2 = section(tr("eng.cfg"), tr("eng.cfgSub"))
        r2 = tk.Frame(s2, bg=C.CARD)
        r2.pack(fill="x", pady=(0, P(G.S2)))
        self.eng_cfg_lbl = tk.Label(r2, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w")
        self.eng_cfg_lbl.pack(side="left", fill="x", expand=True)
        self.btn(r2, tr("eng.browse"), self.eng_browse, "secondary").pack(side="right")
        self.eng_autofind_b = self.btn(r2, tr("eng.autofind"), self.eng_autofind, "secondary")
        self.eng_autofind_b.pack(side="right", padx=(0, P(G.S2)))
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
        # 不用 danger：重启会打断请求，但不丢数据。红色留给真正会删东西的按钮，
        # 否则满屏红字会让人对"删除"失去警觉。
        self.btn(r3, tr("eng.saveRestart"), self.eng_save_restart_click, "secondary").pack(
            side="right", padx=(0, P(G.S2)))

        # 3) 模型文件
        s3 = sec(tr("eng.files"))
        self.eng_files_box = tk.Frame(s3, bg=C.CARD)
        self.eng_files_box.pack(fill="x")

        # 4) 占用预估（planner）：选一个 .basalt，按当前参数算三层预算。
        #    图形化：三层横向堆叠条 + 每段图例 + 结论色带 + 两个可调旋钮。
        sp, hp = section(tr("plan.title"), tr("plan.sub"))
        self.plan_cv = tk.Canvas(sp, bg=C.CARD, highlightthickness=0, height=P(190), width=1)
        self.plan_cv.pack(fill="x")
        self.plan_cv.bind("<Configure>", lambda e: self._plan_paint())
        pr = tk.Frame(sp, bg=C.CARD)
        pr.pack(fill="x", pady=(P(G.S2), 0))
        # 这一行原请求 1039px、容器只有 972px，最后 pack 的 kv 分段被压掉 67px，
        # 「fp16」整段裁在画布外。模型下拉收 8 个字符、上下文滑块收 30px 即可腾出。
        self.plan_model = tk.StringVar(value="")
        self.plan_model_box = ttk.Combobox(pr, textvariable=self.plan_model, state="readonly",
                                           font=F(13), width=36)
        self.plan_model_box.pack(side="left")
        self.plan_model_box.bind("<<ComboboxSelected>>", lambda e: self._plan_recalc())
        self.plan_ctx = Slider(pr, 2, 512, 256, cmd=lambda v: self._plan_recalc(), w=200, h=42)
        self.plan_ctx.pack(side="left", padx=(P(G.S3), 0))
        self.plan_kv = Seg(pr, [("nvfp4", "nvfp4"), ("int8", "int8"), ("fp16", "fp16")],
                           value="int8", cmd=lambda k: self._plan_recalc(), h=28, padx=10)
        self.plan_kv.pack(side="left", padx=(P(G.S3), 0))
        self.plan_note = tk.Label(pr, text=tr("plan.ctxUnit"), bg=C.CARD, fg=C.TEXT3, font=F(12))
        self.plan_note.pack(side="left", padx=(P(G.S2), 0))
        self.plan_verdict = tk.Label(sp, text="", bg=C.CARD, fg=C.TEXT2, font=F(13),
                                     anchor="w", justify="left", wraplength=P(860))
        self.plan_verdict.pack(fill="x", pady=(P(G.S2), 0))
        self.plan_result = None
        self._plan_sig = None

        # 5) 环境自检：图形化清单（状态点 + 标题 + 细项 + 提示），后台跑 check_env
        sc, hc = section(tr("chk.title"), tr("chk.sub"))
        self.chk_cv = tk.Canvas(sc, bg=C.CARD, highlightthickness=0, height=P(60), width=1)
        self.chk_cv.pack(fill="x")
        self.chk_cv.bind("<Configure>", lambda e: self._chk_paint())
        self.chk_res = None
        self.btn(hc, tr("chk.rerun"), self._chk_rerun, "plain").pack(side="right")
        self._chk_rerun()

        self.eng_load()
        self.eng_scan_models()
        self.eng_refresh(collect=False)
        self._plan_refresh_models()
        # 自检卡建得比 _plan_refresh_models 早：选好模型后补看一次显存/内存
        # 与模型体积的匹配（用实选的模型路径），否则 memory 项停在 info
        path = self._plan_path()
        if path:
            self._chk_rerun()

        # 6) 引擎版本：一行结论 + 一行动作 + 已装版本列表。
        #
        #    结论只说一句（见 _ev_refresh_conclusion）：当前 vX 已是最新 / 发现新版
        #    vY / 新版 vY 已在本机（可直接切换） / 未检测到已安装版本。
        #    动作行只有一个主按钮，且随结论走（装新版 / 切到已装的新版 / 无）。
        #    列表行只画「v0.7.3  basalt-v0.7.3-windows-x64  800 MB  [当前使用]」
        #    这类事实，切换按钮统一放在列表下方的 ev_btn_box 里，不再把版本号
        #    写进按钮文字 —— 「设为当前 · 0.7.3」这种写法读起来像在问"0.7.3 是
        #    什么"，其实版本号已经在同一行的行首。
        sv, hv = section(tr("ev.title"), tr("ev.sub"))
        self.ev_check_btn = self.btn(hv, tr("ev.check"), self._ev_check, "plain")
        self.ev_check_btn.pack(side="right")
        self.btn(hv, tr("ev.rescan"), self._ev_rescan, "plain").pack(side="right", padx=(0, P(G.S2)))
        self.btn(hv, tr("ev.doctor"), self._ev_doctor_click, "plain").pack(
            side="right", padx=(0, P(G.S2)))
        self.ev_head_lbl = tk.Label(sv, text="", bg=C.CARD, fg=C.TEXT2, font=F(13),
                                    anchor="w", justify="left", wraplength=P(860))
        self.ev_head_lbl.pack(fill="x", pady=(0, P(G.S2)))
        self.ev_btn_box = tk.Frame(sv, bg=C.CARD)
        self.ev_btn_box.pack(fill="x", pady=(0, P(G.S3)))
        # 缺件时的「怎么修」块：缺什么 → 在哪修 → 跑什么命令。默认不占位，
        # 只有当前版本起不来时才 pack 进来。
        self.ev_fix = tk.Frame(sv, bg=C.CARD)
        self._ev_doctor = {}                  # 引擎目录 -> basalt doctor 的结果
        self._ev_doctor_busy = set()
        self._ev_fixing = False               # 一键修复进行中
        self._ev_fix_note = ""                # 当前修复步骤（给界面看）
        self.ev_cv = tk.Canvas(sv, bg=C.CARD, highlightthickness=0, height=P(56), width=1)
        self.ev_cv.pack(fill="x")
        self.ev_cv.bind("<Configure>", lambda e: self._ev_paint())
        self.ev_cv.bind("<Button-1>", self._ev_row_click)
        self.ev_cv.bind("<Motion>", self._ev_row_hover)
        self.ev_ver = None                   # {"latest": "v0.9.0", "ver": "0.9.0"}
        self.ev_inst = None                  # 已装列表（toolkit.engine_scan 的结果）
        self.ev_busy = False
        self.ev_skipped = ""                 # 用户刚点过「暂不更新」的 tag，本页不再催
        self.ev_info = None                  # 最近一次检测到的 release 完整信息
        self._ev_rescan()

    # ---------- 占用预估（planner 图形化） ----------
    # ---------- 环境自检（check_env 图形化） ----------
    _CHK_COLORS = {"ok": None, "warn": None, "fail": None, "info": None}

    def _chk_rerun(self):
        """在后台线程跑 check_env；完成后回主线程重画。"""
        cv = getattr(self, "chk_cv", None)
        if cv is None or not App._alive(cv):
            return
        # 自检卡建得比 eng_load 早，先探一次引擎目录（只读磁盘，很快）
        if not self.eng_engine_dir:
            try:
                self.eng_load()
            except Exception:
                pass
        self._chk_paint()
        settings = dict(self.settings or {})
        settings.setdefault("port", self.settings.get("port") or 8080)
        path = self._plan_path()
        engine_dir = self.eng_engine_dir or ""
        self._chk_busy = True

        def work():
            # 后台线程只做纯计算：绝不读 tk 变量（_plan_path 走 self.eng_files 可以，
            # 但 _plan_model.get() 在非主线程会抛 main thread is not in main loop）
            ed = engine_dir
            if not ed:
                try:
                    _, ed, _ = self.eng_detect()
                except Exception:
                    ed = ""
            s = dict(settings)
            if ed:
                s["engine_dir"] = ed
            try:
                res = _tk_backend.check_env(s, path)
            except Exception as ex:
                res = {"items": [], "summary": {"ok": 0, "total": 0}, "error": str(ex)}
            self._ui(lambda: self._chk_done(res))

        threading.Thread(target=work, daemon=True).start()

    def _chk_done(self, res):
        self._chk_busy = False
        self.chk_res = res
        # 自检卡在版本卡上面：它的高度一变，下面的内容整块跟着动。版本列表
        # 此刻在视口里就把视口拉回原位（不在视口就不动滚动条）。
        st = self._anchor_begin()
        try:
            self._chk_paint()
        finally:
            self._anchor_end(st)

    def _chk_paint(self):
        cv = getattr(self, "chk_cv", None)
        if cv is None or not App._alive(cv):
            return
        cv.delete("all")
        W = max(cv.winfo_width() / S if cv.winfo_width() > 1 else 760, 420)
        g = SC(cv)
        x0, x1 = 12, W - 12
        res = self.chk_res
        if not res:
            cv.configure(height=P(44))
            g.create_text(x0, 20, text=tr("chk.wait"), anchor="w", fill=C.TEXT3, font=F(13))
            return
        items = res.get("items") or []
        if not items:
            cv.configure(height=P(44))
            g.create_text(x0, 20, text=(res.get("error") or tr("chk.wait")),
                          anchor="w", fill=C.TEXT3, font=F(13))
            return
        st_color = {"ok": C.GREEN, "warn": C.ORANGE, "fail": C.RED, "info": C.TEXT3}
        st_text = {"ok": C.GREEN_T, "warn": C.ORANGE_T, "fail": C.RED, "info": C.TEXT2}
        # 右上角：通过数 / 总数 + 比例条
        okc = sum(1 for i in items if i.get("status") == "ok")
        total = len(items)
        g.create_text(x1, 14, text="%d / %d" % (okc, total), anchor="e",
                      fill=(C.GREEN_T if okc == total else C.ORANGE_T), font=F(12, "bold"))
        y = 30
        for it in items:
            st = it.get("status") or "info"
            col = st_color.get(st, C.TEXT3)
            # 状态点（用 smooth 圆）
            g.create_oval(x0, y + 3, x0 + 8, y + 11, fill=col, outline="")
            title = tr(_CHK_TITLE.get(it.get("key") or "", "")) if it.get("key") in _CHK_TITLE \
                else (it.get("title") or "")
            g.create_text(x0 + 16, y + 6, text=title, anchor="w",
                          fill=C.TEXT, font=F(13, "bold"))
            rtitle = tw(title, 13, "bold")
            g.create_text(x0 + 16 + rtitle + 12, y + 6, text=tr_chk(tr_plan(it.get("detail") or "")),
                          anchor="w", fill=st_text.get(st, C.TEXT2), font=F(12))
            y += 22
            hint = it.get("hint") or ""
            if hint:
                g.create_text(x0 + 24, y + 4, text=tr_chk(tr_plan(hint)), anchor="w",
                              fill=C.ORANGE_T, font=F(12))
                y += 20
        need = int(y + 6)
        cv.configure(height=P(need), scrollregion=(0, 0, W, need))

    # ---------- 引擎版本（已装列表 + 上游最新） ----------
    def _ev_local_ver(self):
        """启动器认定的「当前引擎」版本号（不带 v 前缀）。

        取用顺序：扫描结果里标了 active 的那一项 → 当前引擎目录的 VERSION →
        运行中进程上报的版本。返回值与 _ver_tuple 的入参形式一致（"0.8.0"），
        否则 "v0.8.0" 与 "0.7.3" 比较会错判。
        """
        for it in (getattr(self, "ev_inst", None) or []):
            if it.get("active"):
                v = str(it.get("version") or "").lstrip("v")
                if v:
                    return v
        try:
            cur = str(engine_local_version(self.eng_engine_dir or "") or "").lstrip("v")
            if cur:
                return cur
        except Exception:
            pass
        try:
            return str((self.S_status or {}).get("version") or "").lstrip("v") or ""
        except Exception:
            return ""

    def _ev_rescan(self):
        """后台同时做两件事：扫描已装引擎目录 + 查上游最新版本。"""
        cv = getattr(self, "ev_cv", None)
        if cv is None or not App._alive(cv):
            return
        self._ev_scanning = True
        try:
            self._ev_top = float(cv.canvasy(0))
        except Exception:
            self._ev_top = 0.0
        active = getattr(self, "eng_engine_dir", "") or ""
        parents = []
        try:
            parents.append(os.path.dirname(active.rstrip("\\/")))
        except Exception:
            pass
        for p in (os.path.join(APP_HOME, "engine"), os.path.join(os.path.expanduser("~"), "Basalt"),
                  os.path.join(os.path.dirname(active), "engine"),
                  os.path.join(APP_HOME, "..", "Basalt", "basalt-launcher", "engine"),
                  # 引擎常装在 <盘>/Basalt/ 或 <盘>/Basalt/basalt-launcher/ 下
                  # （如 D://Basalt//basalt-v0.8.0-windows-x64）：当 active 指向
                  # basalt-launcher\engine\... 时，active 的父目录只是那个 engine 目录，
                  # 扫不到同盘 Basalt 下的其它版本。补上两级祖先。
                  os.path.dirname(os.path.dirname(os.path.dirname(active.rstrip("\\/"))))):
            if p and p not in parents:
                parents.append(p)
        # 已装版本里也要包含上一次/其它配置记得的引擎目录的父目录：
        # 用户当前指着 v0.8.0 时，v0.10.0 装在 basalt-launcher/engine/ 下，
        # 只按 active 的父目录（D://Basalt）会扫不到它 —— 版本列表就少了
        # 一个明明装着的版本，也就没法在列表里切回去。
        try:
            saved = [str((self.settings or {}).get("engine_dir") or ""),
                     str(getattr(self, "eng_engine_dir", "") or "")]
            for sv in saved:
                par = os.path.dirname(sv.rstrip("\\/")) if sv else ""
                if par and par not in parents:
                    parents.append(par)
        except Exception:
            pass
        # 本次会话里见过的每一个引擎目录都要留在扫描范围里。切版本会把
        # settings.engine_dir / eng_engine_dir 一起改掉，只按它们推父目录的
        # 话，刚切走的那一份会立刻从列表里消失（实测切到 v0.8.0 后 v0.10.0
        # 整行不见，既切不回去也卸载不了，页面还跟着少一行）。
        known = set(getattr(self, "_ev_known", None) or ())
        try:
            for it in (getattr(self, "ev_inst", None) or []):
                kp = str(it.get("path") or "")
                if kp:
                    known.add(kp)
        except Exception:
            pass
        self._ev_known = known
        for kp in known:
            par = os.path.dirname(kp.rstrip("\\/"))
            if par and par not in parents:
                parents.append(par)
        # 引擎常装在 <根>/basalt-launcher/engine/ 下（发布器自己就在那个目录里），
        # 只扫 <根> 扫不到它 —— 补上这两个固定子目录，重启后也不靠「当前版本
        # 恰好指向它」才看得见。
        for p in list(parents):
            for sub in (os.path.join("basalt-launcher", "engine"), "engine"):
                q = os.path.join(p, sub)
                if q not in parents and os.path.isdir(q):
                    parents.append(q)
        parents = [p for p in parents if p and os.path.isdir(p)]

        def work():
            # 先只做本地扫描并立刻回填界面：版本列表不依赖网络，
            # 联网查上游是 1~10 秒的量级（网络抖动时更久）。旧实现把两件事
            # 绑在一个 work 里，网慢时列表会一直停在「正在扫描」。
            try:
                found = _tk_backend.engine_scan(parents, active=active,
                                                registry=sorted(known))
            except Exception:
                found = []
            self._ui(lambda: self._ev_done(found, None, None, local_only=True))
            # 上游版本每次扫描都刷新；联网失败时退回上一次的缓存，
            # 不让卡片停在「查不到」上。
            info = None
            try:
                info = engine_release_info()
            except Exception:
                info = None
            if not (info or {}).get("tag"):
                old = getattr(self, "ev_info", None)
                if old and old.get("tag"):
                    info = old
            tag = (info or {}).get("tag")
            self._ui(lambda: self._ev_done(found, tag, info))

        threading.Thread(target=work, daemon=True).start()

    def _ev_done(self, found, tag, info=None, local_only=False):
        self._ev_scanning = False
        self.ev_inst = found or []
        try:
            kn = set(getattr(self, "_ev_known", None) or ())
            for it in (found or []):
                kp = str(it.get("path") or "")
                if kp:
                    kn.add(kp)
            self._ev_known = kn
        except Exception:
            pass
        if local_only:
            # 本地扫描先回填：版本号沿用上一轮的缓存（ev_ver），
            # 联网结果回来后再走一次 _ev_done 更新「上游最新」。
            if not getattr(self, "ev_ver", None):
                self.ev_ver = {"latest": "", "ver": ""}
        else:
            self.ev_ver = {"latest": tag or "", "ver": (tag or "").lstrip("v")}
        if info:
            self.ev_info = info
        # 重画前后把版本列表钉在屏幕原位：结论行/动作行重建成别的按钮、列表
        # 少一行，页面高度都会变，滚动偏移不动的话整块内容就上下跳。
        st = self._anchor_begin()
        try:
            self._ev_paint()
            self._ev_refresh_conclusion()
            self._ev_paint_fix()
        finally:
            self._anchor_end(st)
        # 重画后按绝对位置还原视口：只靠比例的话，列表从 3 行变 2 行、画布
        # 变矮，同一比例会落到更上面，用户看到的就是「界面往上抬了一下」。
        try:
            cv = getattr(self, "ev_cv", None)
            if cv is not None and App._alive(cv):
                self._scroll_restore(cv, getattr(self, "_ev_top", 0.0))
        except Exception:
            pass
        # 当前版本起不来时，让引擎自己说缺什么、怎么修（basalt doctor）。
        try:
            it = self._ev_active_item()
            if it is not None and (it.get("pymissing") or it.get("cublasmissing")):
                self._ev_doctor_run(str(it.get("path") or ""))
        except Exception:
            pass

    # ---- 结论行 / 动作行：卡片里唯一一处说「现在该怎么办」的地方 ----
    def _ev_verdict(self):
        """把已装列表 + 上游最新 + 当前目录 归并成一句结论。

        返回 kind 字符串，用来决定动作行放什么按钮：
          up_to_date  → 当前已是最新，无按钮
          newer_local → 上游最新版本机已经装了，按钮「切换到此版本」
          outdated    → 有新版但本机没有，按钮「安装 vX.Y.Z」（走预览）
          unknown     → 上游没查到，无按钮（列表本身还能看）
          none        → 一个已装版本都没扫到
        """
        inst = getattr(self, "ev_inst", None) or []
        cur = self._ev_local_ver()
        latest = str((self.ev_ver or {}).get("latest") or "")
        if not inst:
            return {"kind": "none", "cur": cur or "–", "latest": latest}
        if not latest:
            return {"kind": "unknown", "cur": cur or "–", "latest": ""}
        try:
            same = bool(cur) and _ver_tuple(cur) >= _ver_tuple(latest.lstrip("v"))
        except Exception:
            same = False
        if same:
            return {"kind": "up_to_date", "cur": cur or "–", "latest": latest}
        hit = None
        for it in inst:
            try:
                if _ver_tuple(it.get("version") or "") == _ver_tuple(latest):
                    hit = it
                    break
            except Exception:
                continue
        if hit is not None:
            return {"kind": "newer_local", "cur": cur or "–", "latest": latest}
        return {"kind": "outdated", "cur": cur or "–", "latest": latest}

    def _ev_refresh_conclusion(self):
        """画结论行 + 动作行。每行只说一件事，不再把版本号塞进按钮文字里。"""
        lbl = getattr(self, "ev_head_lbl", None)
        box = getattr(self, "ev_btn_box", None)
        if lbl is None or not App._alive(lbl):
            return
        v = self._ev_verdict()
        if box is not None and App._alive(box):
            for w in box.winfo_children():
                w.destroy()
        if getattr(self, "ev_inst", None) is None:
            # 首扫还没回来：不能断言「没装」，先给扫描中的状态
            lbl.configure(text=tr("ev.scanning"), fg=C.TEXT3)
            return
        kind = v["kind"]
        if kind == "up_to_date":
            # 版本号确实最新，但当前这份若缺 .venv / cuBLAS，绿色「已是最新」
            # 是在骗人（点启动必然失败）。这时改成橙色提示缺什么。
            cur_hit = None
            for it in (getattr(self, "ev_inst", None) or []):
                if it.get("active"):
                    cur_hit = it
                    break
            _m2 = []
            if cur_hit is not None:
                if cur_hit.get("pymissing"):
                    _m2.append(tr("ev.missPy"))
                if cur_hit.get("cublasmissing"):
                    _m2.append(tr("ev.missCuBLAS"))
            if _m2:
                lbl.configure(text=tr("ev.upToDateBroken", v=v["latest"],
                                      miss="、".join(_m2)),
                              fg=C.ORANGE_T)
            else:
                lbl.configure(text=tr("ev.upToDateLine", v=v["latest"]), fg=C.GREEN_T)
        elif kind == "newer_local":
            # 命中版本缺 .venv / cuBLAS 时，别写「可直接切换」——切过去起不来。
            hit0 = None
            for it in (getattr(self, "ev_inst", None) or []):
                try:
                    if _ver_tuple(it.get("version") or "") == _ver_tuple(v["latest"]):
                        hit0 = it
                        break
                except Exception:
                    continue
            if hit0 is not None and (hit0.get("pymissing") or hit0.get("cublasmissing")):
                lbl.configure(text=tr("ev.newerLocalBroken", v=v["latest"], cur=v["cur"]),
                              fg=C.ORANGE_T)
            else:
                lbl.configure(text=tr("ev.newerLocalLine", v=v["latest"]),
                              fg=C.BLUE_T)
        elif kind == "outdated":
            lbl.configure(text=tr("ev.latestLine", v=v["latest"], cur=v["cur"]), fg=C.TEXT2)
        elif kind == "unknown":
            lbl.configure(text=tr("ev.unknownLine", cur=v["cur"]), fg=C.TEXT3)
        else:
            lbl.configure(text=tr("ev.none"), fg=C.TEXT3)
        if box is None or not App._alive(box):
            return
        active_bad = self._ev_active_bad()
        if not active_bad and kind in ("up_to_date", "outdated", "newer_local"):
            # 当前版本能起：直接把「下一步该干什么」说出来。别再让「先切到旧版」
            # 那种按钮在压根没问题的时候也杵在卡片上 —— 用户会以为哪里不对。
            running = str(getattr(self, "engine_state", "")) in ("running", "ready")
            tk.Label(box, text=tr("ev.readyRunning" if running else "ev.readyStart"),
                     bg=C.CARD, fg=C.GREEN_T, font=F(12, "bold"), anchor="w",
                     justify="left").pack(side="left", padx=(0, P(G.S2)))
        if kind == "up_to_date" and active_bad:
            # 当前这份缺 .venv/cuBLAS：给出「切到可用的旧版」的可点路径，
            # 而不是让用户自己去列表里逐行看。
            _usable = None
            try:
                for it in (getattr(self, "ev_inst", None) or []):
                    if it.get("active"):
                        continue
                    if it.get("pymissing") or it.get("cublasmissing"):
                        continue
                    if it.get("version"):
                        _usable = it
                        break
            except Exception:
                _usable = None
            if _usable is not None:
                _ok = _usable
                Btn(box, tr("ev.switchUsable", v=_ok.get("version")),
                    lambda p=_ok.get("path") or "": self._ev_use(p),
                    "primary", h=28).pack(side="left")
                tk.Label(box, text=tr("ev.switchUsableSub"), bg=C.CARD, fg=C.TEXT3,
                         font=F(12)).pack(side="left", padx=(P(G.S2), 0))
        if kind == "outdated" and v["latest"]:
            b = Btn(box, tr("ev.install", v=v["latest"]), self._ev_install,
                    "primary", h=28)
            b.pack(side="left")
            if self.ev_skipped == v["latest"]:
                tk.Label(box, text=tr("ev.skippedHint"), bg=C.CARD, fg=C.TEXT3,
                         font=F(12)).pack(side="left", padx=(P(G.S2), 0))
        elif kind == "newer_local" and v["latest"]:
            hit = None
            for it in (self.ev_inst or []):
                try:
                    if _ver_tuple(it.get("version") or "") == _ver_tuple(v["latest"]):
                        hit = it
                        break
                except Exception:
                    continue
            _miss = []
            if hit is not None:
                if hit.get("pymissing"):
                    _miss.append(tr("ev.missPy"))
                if hit.get("cublasmissing"):
                    _miss.append(tr("ev.missCuBLAS"))
            if hit is not None:
                if _miss:
                    # 上游最新已装在本机，但缺 .venv / cuBLAS：切过去也起不来。
                    # 不给「直接切换」主按钮 —— 那会让人以为点一下就能用，
                    # 结果换来一句"Python 环境缺少依赖包"。改为说明必须先补什么。
                    tk.Label(box, text=tr("ev.missHint", miss="、".join(_miss)),
                             bg=C.CARD, fg=C.ORANGE_T, font=F(12, "bold"),
                             justify="left", anchor="w").pack(side="left")
                    b = Btn(box, tr("ev.useTag"), lambda p=hit.get("path") or "": self._ev_use(p),
                            "secondary", h=28)
                    b.pack(side="left", padx=(P(G.S2), 0))
                else:
                    # 当前版本已经能起时，主线是「去启动」，切新版只是可选升级：
                    # 按钮写清切到哪个版本，并降为次按钮，别和就绪提醒抢主次。
                    b = Btn(box, tr("ev.switchTo", v=v["latest"]),
                            lambda p=hit.get("path") or "": self._ev_use(p),
                            "secondary" if not active_bad else "primary", h=28)
                    b.pack(side="left")
                    tk.Label(box, text=tr("ev.newerLocalSub"), bg=C.CARD, fg=C.TEXT3,
                             font=F(12)).pack(side="left", padx=(P(G.S2), 0))
        try:
            # 按钮行重建后把视口钉在原来的位置；idle 回调里再量一次，等布局结算完
            if box is not None and App._alive(box):
                self.root.update_idletasks()
            cv0 = getattr(self, "ev_cv", None)
            if cv0 is not None and App._alive(cv0):
                self._scroll_restore(cv0, getattr(self, "_ev_top", 0.0))
        except Exception:
            pass

    # ---- 缺件怎么修：引擎自带的 basalt doctor 是最权威的诊断 ----
    def _ev_active_item(self):
        for it in (getattr(self, "ev_inst", None) or []):
            if it.get("active"):
                return it
        return None

    def _ev_active_bad(self):
        """当前版本是不是起不来：静态探测和引擎自检任一说了算。"""
        it = self._ev_active_item()
        if it is None:
            return False
        if it.get("pymissing") or it.get("cublasmissing"):
            return True
        doc = (getattr(self, "_ev_doctor", None) or {}).get(str(it.get("path") or "")) or {}
        if doc and not doc.get("error") and not doc.get("ok", True):
            return True
        return False

    def _ev_open_dir(self, path):
        try:
            os.startfile(path)
        except Exception:
            pass

    def _ev_doctor_click(self):
        it = self._ev_active_item()
        if it is None:
            return
        self._ev_doctor_run(str(it.get("path") or ""), force=True)

    def _ev_doctor_run(self, path, force=False):
        """后台跑 `basalt doctor --json`（1~2 秒量级，绝不能放主线程）。"""
        if not path or not os.path.isdir(path):
            return
        cache = getattr(self, "_ev_doctor", None)
        if cache is None:
            cache = self._ev_doctor = {}
        busy = getattr(self, "_ev_doctor_busy", None)
        if busy is None:
            busy = self._ev_doctor_busy = set()
        if path in busy or (not force and path in cache):
            return
        busy.add(path)
        st = self._anchor_begin()
        try:
            self._ev_paint_fix()
        finally:
            self._anchor_end(st)

        def work():
            try:
                res = _tk_backend.engine_doctor(path)
            except Exception as ex:
                res = {"error": str(ex)}
            self._ui(lambda: self._ev_doctor_done(path, res))

        threading.Thread(target=work, daemon=True).start()

    def _ev_doctor_done(self, path, res):
        cache = getattr(self, "_ev_doctor", None)
        if cache is None:
            cache = self._ev_doctor = {}
        cache[path] = res or {}
        busy = getattr(self, "_ev_doctor_busy", None)
        if busy is not None:
            busy.discard(path)
        if getattr(self, "_ev_fix_wait", False):
            # 一键修复跑完后的最终结论：以复检结果为准，不提前报喜。
            self._ev_fix_wait = False
            self._ev_fix_note = ""
            ok = bool(res) and not (res or {}).get("error") and bool((res or {}).get("ok"))
            self._toast(tr("ev.fixDone") if ok else tr("ev.fixDonePartial"), 3800,
                        kind="info" if ok else "warn")
        st = self._anchor_begin()
        try:
            self._ev_paint_fix()
        finally:
            self._anchor_end(st)

    def _ev_paint_fix(self):
        """当前版本起不来时，把「缺什么、在哪修、跑什么命令」直接写进版本卡。

        静态探测只说缺什么；引擎自己的 doctor 说缺什么 + 怎么修。两边都放，
        以 doctor 为准 —— 它说能启动，就不再吓唬人。
        """
        box = getattr(self, "ev_fix", None)
        if box is None or not App._alive(box):
            return
        for w in box.winfo_children():
            w.destroy()
        it = self._ev_active_item()
        if it is None:
            if box.winfo_manager():
                box.pack_forget()
            return
        path = str(it.get("path") or "")
        doc = (getattr(self, "_ev_doctor", None) or {}).get(path) or {}
        busy = path in (getattr(self, "_ev_doctor_busy", None) or ())
        probe_bad = bool(it.get("pymissing") or it.get("cublasmissing"))
        doc_ran = bool(doc) and not doc.get("error")
        doc_ok = doc_ran and bool(doc.get("ok"))
        if not probe_bad and not (doc_ran and not doc_ok):
            if box.winfo_manager():
                box.pack_forget()
            return
        tk.Label(box, text=tr("ev.fixTitle"), bg=C.CARD, fg=C.TEXT, font=F(13, "bold"),
                 anchor="w").pack(fill="x", pady=(0, P(G.S1)))
        if doc_ok:
            tk.Label(box, text=tr("ev.fixDoctorOk"), bg=C.CARD, fg=C.GREEN_T, font=F(13),
                     anchor="w", justify="left", wraplength=P(860)).pack(fill="x")
        else:
            # 不给「你去装 uv / 你去下载 DLL」这类手工步骤：用户只需要点一下按钮，
            # 剩下的由 _ev_fix_click 在后台做完。
            tk.Label(box, text=tr("ev.fixIntro"), bg=C.CARD, fg=C.TEXT2, font=F(13),
                     anchor="w", justify="left", wraplength=P(860)).pack(fill="x")
            if it.get("pymissing"):
                tk.Label(box, text="· " + tr("ev.fixWillVenv"), bg=C.CARD, fg=C.TEXT,
                         font=F(13), anchor="w", justify="left",
                         wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
            if self._ev_cublas_bad(it, doc):
                tk.Label(box, text="· " + tr("ev.fixWillCublas"), bg=C.CARD, fg=C.TEXT,
                         font=F(13), anchor="w", justify="left",
                         wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
        if busy:
            tk.Label(box, text=tr("ev.fixDoctorBusy"), bg=C.CARD, fg=C.TEXT3, font=F(12),
                     anchor="w").pack(fill="x", pady=(P(G.S1), 0))
        elif doc.get("error"):
            tk.Label(box, text=tr("ev.fixDoctorFail", e=str(doc.get("error"))), bg=C.CARD,
                     fg=C.ORANGE_T, font=F(12), anchor="w", justify="left",
                     wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
        elif doc_ran:
            py = (doc.get("python") or {}).get("executable") or ""
            for ck in (doc.get("checks") or []):
                if (ck.get("status") or "") == "ok":
                    continue
                cid = str(ck.get("id") or "")
                if cid == "python":
                    tk.Label(box, text=tr("ev.fixDoctorPy", p=py or "–"), bg=C.CARD,
                             fg=C.ORANGE_T, font=F(12), anchor="w", justify="left",
                             wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
                elif cid == "cublas":
                    tk.Label(box, text=tr("ev.fixDoctorCublas"), bg=C.CARD, fg=C.ORANGE_T,
                             font=F(12), anchor="w", justify="left",
                             wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
                else:
                    tk.Label(box, text=tr("ev.fixDoctorOther",
                                          m=str(ck.get("message") or cid or "–")),
                             bg=C.CARD, fg=C.ORANGE_T, font=F(12), anchor="w",
                             justify="left", wraplength=P(860)).pack(
                                 fill="x", pady=(P(G.S1), 0))
        fixing = bool(getattr(self, "_ev_fixing", False))
        waiting = bool(getattr(self, "_ev_fix_wait", False))
        note = getattr(self, "_ev_fix_note", "") or (tr("ev.fixBusy") if fixing else "")
        if note:
            tk.Label(box, text=note, bg=C.CARD, fg=C.TEXT2, font=F(12), anchor="w",
                     justify="left", wraplength=P(860)).pack(fill="x", pady=(P(G.S1), 0))
        row = tk.Frame(box, bg=C.CARD)
        row.pack(fill="x", pady=(P(G.S2), 0))
        bfix = Btn(row, tr("ev.fixAuto"), self._ev_fix_click, "primary", h=28)
        bfix.pack(side="left")
        if fixing or waiting:
            bfix.set_enabled(False)
        Btn(row, tr("ev.fixOpen"), lambda p=path: self._ev_open_dir(p), "secondary",
            h=28).pack(side="left", padx=(P(G.S2), 0))
        Btn(row, tr("ev.doctor"), self._ev_doctor_click, "plain", h=28).pack(
            side="left", padx=(P(G.S2), 0))
        if not box.winfo_manager():
            box.pack(fill="x", pady=(0, P(G.S3)), before=getattr(self, "ev_cv", None))

    # ---- 一键修复：用户只点一下，装 uv / 建 .venv / 补 DLL 全在后台做完 ----
    def _ev_cublas_bad(self, it, doc):
        if it.get("cublasmissing"):
            return True
        for c in ((doc or {}).get("checks") or []):
            if str(c.get("id") or "") == "cublas" and str(c.get("status") or "") != "ok":
                return True
        return False

    def _ev_fix_click(self):
        it = self._ev_active_item()
        if it is None:
            return
        if getattr(self, "_ev_fixing", False):
            self._toast(tr("ev.fixBusy"), 2400)
            return
        path = str(it.get("path") or "")
        if not path or not os.path.isdir(path):
            return
        doc = (getattr(self, "_ev_doctor", None) or {}).get(path) or {}
        steps = []
        if it.get("pymissing"):
            steps.append("venv")
        if self._ev_cublas_bad(it, doc):
            steps.append("cublas")
        if not steps:
            self._toast(tr("ev.fixNothing"), 2400)
            return
        srcs = [str(x.get("path") or "") for x in (getattr(self, "ev_inst", None) or [])
                if x.get("path")]
        self._ev_fixing = True
        self._ev_fix_note = ""
        self._ev_paint_fix()

        def work():
            notes = []
            for st in steps:
                try:
                    if st == "venv":
                        uv = _tk_backend.uv_usable()
                        if not uv:
                            # 没装 uv 就自己装到用户目录，不把「先去装 uv」甩给用户。
                            self._ui(lambda: self._ev_fix_note_set("uv"))
                            uv = _tk_backend.ensure_uv()
                        if not uv:
                            notes.append((st, False, "uv install failed"))
                            continue
                        self._ui(lambda: self._ev_fix_note_set("venv"))
                        good, txt = _tk_backend.engine_fix_venv(path, uv=uv)
                    else:
                        self._ui(lambda: self._ev_fix_note_set("cublas"))
                        good, txt = _tk_backend.engine_fix_cublas(path, sources=srcs)
                except Exception as ex:
                    good, txt = False, str(ex)[:200]
                notes.append((st, good, txt))
            # 一步失败也不打断另一步：能修的先修掉，最后一起报。
            self._ui(lambda: self._ev_fix_done(path, notes))

        threading.Thread(target=work, daemon=True).start()

    def _ev_fix_note_set(self, step):
        key = {"uv": "ev.fixStepUv", "venv": "ev.fixStepVenv",
               "cublas": "ev.fixStepCublas", "check": "ev.fixStepCheck"}.get(step)
        self._ev_fix_note = tr(key) if key else ""
        self._ev_paint_fix()

    def _ev_fix_done(self, path, notes):
        self._ev_fixing = False
        self._ev_fix_note = ""
        cache = getattr(self, "_ev_doctor", None)
        if cache is not None:
            cache.pop(path, None)          # 修完必须重新自检，不能沿用旧结论
        bad = ""
        uv_fail = False
        for _st, good, txt in (notes or []):
            if good:
                continue
            t = (txt or "").strip()
            if t.startswith("uv install failed"):
                uv_fail = True
                continue
            lines = t.splitlines()
            bad = bad or ((lines[-1] if lines else "")[:200])
        if uv_fail:
            self._toast(tr("ev.fixUvFail", e="pip"), 5200, kind="warn")
        elif bad:
            self._toast(tr("ev.fixFail", e=bad), 5200, kind="warn")
        else:
            # 修完先不报喜：等复检结果出来，由 _ev_doctor_done 给最终结论。
            self._ev_fix_wait = True
            self._ev_fix_note = tr("ev.fixStepCheck")
        self._ev_doctor_run(path, force=True)
        self._ev_rescan()                  # 列表与缺件标记按修完的状态重算
        self._ev_paint_fix()

    def _ev_check(self):
        """「检测更新」：显式联网查上游 release，给出结果反馈。

        有新版 → 打开更新预览（版本 / 日期 / 包体积 / 更新内容 + 是否更新）；
        已是最新 / 查询失败 → 在卡片内给一行明确结论，不静默。
        """
        if getattr(self, "_ev_checking", False):
            return
        self._ev_checking = True
        cb = getattr(self, "ev_check_btn", None)
        if cb is not None and App._alive(cb):
            cb.set_text(tr("ev.checking"))
            cb.set_enabled(False)
        lbl = getattr(self, "ev_head_lbl", None)
        if lbl is not None and App._alive(lbl):
            lbl.configure(text=tr("ev.checking"), fg=C.TEXT3)

        def work():
            try:
                info = engine_release_info()
            except Exception:
                info = {"tag": None}
            self._ui(lambda: self._ev_check_done(info))

        threading.Thread(target=work, daemon=True).start()

    def _ev_check_done(self, info):
        self._ev_checking = False
        cb = getattr(self, "ev_check_btn", None)
        if cb is not None and App._alive(cb):
            cb.set_enabled(True)
            cb.set_text(tr("ev.check"))
        info = info or {}
        tag = info.get("tag")
        lbl = getattr(self, "ev_head_lbl", None)
        if not tag:
            if lbl is not None and App._alive(lbl):
                lbl.configure(text=tr("ev.checkFail"), fg=C.ORANGE_T)
            return
        self.ev_info = info
        self.ev_skipped = ""
        self.ev_ver = {"latest": tag, "ver": (tag or "").lstrip("v")}
        self._ev_refresh_conclusion()
        v = self._ev_verdict()
        if v["kind"] == "up_to_date":
            self._toast(tr("ev.upToDateLine", v=tag), 2400)
            return
        if v["kind"] == "newer_local":
            # 本机已经装了：不需要再下载，直接指给用户「切换到此版本」按钮
            self._toast(tr("ev.newerLocalLine", v=tag), 2600)
            return
        # 有新版且本机没有：打开更新预览
        self._ev_open_preview(info)

    def _ev_use(self, path):
        """把某个已装引擎设为当前（写 engine_dir 设置并重建检测）。"""
        if not path or not os.path.isdir(path):
            return
        self.eng_engine_dir = path
        self.engine_cwd = path
        self._save({"engine_dir": path, "engine_cwd": path})
        self.settings["engine_dir"] = path
        self.settings["engine_cwd"] = path
        self.eng_exe = ""          # 置空让 engine_argv 从新的 engine_dir 重新取 exe
        # 上一次启动失败的原因是上一个版本报的（比如 v0.10.0 缺依赖）；
        # 留在状态卡上会让人以为新切的版本也有同样问题。清掉。
        self._eng_last_err = ""
        if self.engine_state == "failed":
            self.engine_state = "idle"
        self.eng_reload()
        self._ev_rescan()
        self._chk_rerun()
        self._sync_engine_btns()
        nm = os.path.basename(path.rstrip("\\/"))
        # 切到的版本缺 .venv / cuBLAS 时，toast 不能说「已切换」就完事 ——
        # 用户下一步点启动必然失败。这里直接把缺什么讲清楚。
        miss = []
        try:
            _pr = _tk_backend.engine_probe(path)
            if _pr.get("pymissing"):
                miss.append(tr("ev.missPy"))
            if _pr.get("cublasmissing"):
                miss.append(tr("ev.missCuBLAS"))
        except Exception:
            pass
        if miss:
            self._toast(tr("ev.switchedBroken", v=nm, miss="、".join(miss)), 5200, kind="warn")
        else:
            self._toast(tr("ev.switched", v=nm), 2600)

    def _ev_delete(self, path):
        """卸载一个已装引擎目录。

        当前正在用的那一份也允许删：先自动切到另一个已装版本再删；
        本机只剩这一份时不让删 —— 删完就没有引擎可用了。
        """
        if not path or not os.path.isdir(path):
            return
        cur = path_key(path)
        inst = [x for x in (getattr(self, "ev_inst", None) or []) if x.get("path")]
        others = [x for x in inst if path_key(x["path"]) != cur]
        active = path_key(self.eng_engine_dir or "") == cur or \
            any(x.get("active") and path_key(x["path"]) == cur for x in inst)
        nm = os.path.basename(path.rstrip("\\/"))
        if active and not others:
            mb.showwarning(tr("ev.del"), tr("ev.delOnly", n=nm))
            return
        if active and (self.engine_alive() or (self.eng_port_pid() or {}).get("pid")):
            mb.showwarning(tr("ev.del"), tr("ev.delRunning", n=nm))
            return
        msg = tr("ev.delAsk", n=nm)
        if active:
            msg += "\n\n" + tr("ev.delActive", n=nm,
                               to=os.path.basename(others[0]["path"].rstrip("\\/")))
        if not mb.askyesno(tr("ev.del"), msg, default="no"):
            return
        if active:
            self._ev_use(others[0]["path"])
        try:
            shutil.rmtree(path)
        except Exception as e:
            self._eng_log(tr("ev.delErr", n=nm, e=str(e)), "error")
            mb.showerror(tr("ev.del"), tr("ev.delErr", n=nm, e=str(e)))
            self._ev_rescan()
            return
        self._eng_log(tr("ev.deleted", n=nm))
        self._toast(tr("ev.deleted", n=nm), 2600)
        self._ev_rescan()

    def _ev_install(self):
        """安装上游最新引擎：先给更新预览，由用户决定是否更新。

        与「检测更新」共用同一个预览对话框；信息未缓存时先联网取一次。
        """
        if getattr(self, "ev_busy", False) or getattr(self, "_ev_checking", False):
            return
        tag = ((self.ev_ver or {}).get("latest") or "").strip()
        if not tag:
            return
        info = getattr(self, "ev_info", None)
        if info and info.get("tag") == tag:
            self._ev_open_preview(info)
            return
        self._ev_checking = True
        cb = getattr(self, "ev_check_btn", None)
        if cb is not None and App._alive(cb):
            cb.set_text(tr("ev.checking"))
            cb.set_enabled(False)

        def work():
            try:
                inf = engine_release_info()
            except Exception:
                inf = {"tag": tag}
            self._ui(lambda: self._ev_install_info(inf))

        threading.Thread(target=work, daemon=True).start()

    def _ev_install_info(self, info):
        self._ev_checking = False
        cb = getattr(self, "ev_check_btn", None)
        if cb is not None and App._alive(cb):
            cb.set_enabled(True)
            cb.set_text(tr("ev.check"))
        info = info or {}
        if info.get("tag"):
            self.ev_info = info
        self._ev_open_preview(info if info.get("tag") else {"tag": (self.ev_ver or {}).get("latest")})

    def _ev_open_preview(self, info):
        cur = ""
        try:
            cur = engine_local_version(self.eng_engine_dir or "") or ""
        except Exception:
            cur = ""
        info = dict(info or {})
        info["local"] = cur
        info["on_skip"] = self._ev_mark_skipped
        # 不吞异常：对话框建不起来时界面必须给出可见反馈，而不是点了没反应
        EngineUpdateDialog(self.root, self, info)

    def _ev_mark_skipped(self, tag):
        """用户在预览里点了「暂不更新」：本次会话内不再用同一个版本号催。"""
        self.ev_skipped = tag or ""
        if self.tab == "eng":
            self._ev_refresh_conclusion()

    def _ev_open_latest(self):
        """顶栏更新提示条的入口：有缓存信息直接开预览，否则先检测。"""
        info = getattr(self, "ev_info", None)
        if info and info.get("tag"):
            self._ev_open_preview(info)
        else:
            self._ev_check()

    def _ev_paint(self):
        """画已装引擎列表：版本 / 目录名 / 体积 / 「当前使用」「最新」标记。

        只画事实，不画动作：切换按钮统一在上面的 _ev_refresh_conclusion 里，
        一行一动作，不再出现「设为当前 · 0.7.3」这类把版本号塞进按钮的写法。
        """
        cv = getattr(self, "ev_cv", None)
        if cv is None or not App._alive(cv):
            return
        cv.delete("all")
        W = max(cv.winfo_width() / S if cv.winfo_width() > 1 else 760, 420)
        g = SC(cv)
        x0, x1 = 12, W - 12
        inst = getattr(self, "ev_inst", None) or []
        if not inst:
            cv.configure(height=P(36))
            g.create_text(x0, 16, text=tr("ev.none"), anchor="w", fill=C.TEXT3, font=F(13))
            return
        g.create_text(x0, 6, text=tr("ev.groupInstalled"), anchor="w",
                      fill=C.TEXT3, font=F(12, "bold"))
        y = 26
        # 每行都是一条可点的切换入口：旧版页面上「已安装的版本」只是死列表，
        # 用户想用本机已装的老版本（比如 0.8.0 有 .venv 能跑）时只能去上层
        # 结论行碰运气 —— 上游最新装上了、本机又装了旧版时，结论行只给
        # 「已安装·直接切换」到*最新*，老版本永远点不到。现在行本身可点：
        # 非当前版本的行右端挂「切换」按钮，点整行或按钮都会切过去。
        for it in inst:
            ver = it.get("version") or "–"
            name = it.get("name") or ""
            size_mb = it.get("size_mb") or 0
            path = it.get("path") or ""
            active = bool(it.get("active"))
            tag = "evrow_" + str(ver)
            # 行底：当前使用行淡绿底；其它行 hover 时由绑定换底
            cv.create_rectangle(x0 * S, (y - 8) * S, x1 * S, (y + 16) * S,
                                fill=(mix(C.GREEN, C.CARD, 0.86) if active else C.CARD),
                                outline="", tags=(tag, "evrow"))
            if not active and path:
                # 整行都可点：透明矩形只在事件上生效
                cv.create_rectangle(x0 * S, (y - 8) * S, x1 * S, (y + 16) * S,
                                    fill="", outline="",
                                    tags=(tag, "evrow", "evclick"))
            g.create_text(x0, y + 4, text="v" + str(ver), anchor="w",
                          fill=C.TEXT, font=F(14, "bold"), tags=(tag, "evrow"))
            g.create_text(x0 + 64, y + 4, text=name, anchor="w", fill=C.TEXT3, font=F(12),
                          tags=(tag, "evrow"))
            tx = x0 + 64 + tw(name, 12) + 12
            if active:
                g.create_text(tx, y + 4, text="● " + tr("ev.active"), anchor="w",
                              fill=C.GREEN_T, font=F(12, "bold"), tags=(tag, "evrow"))
            elif it.get("newest"):
                g.create_text(tx, y + 4, text=tr("ev.newest"), anchor="w",
                              fill=C.BLUE_T, font=F(12), tags=(tag, "evrow"))
            # 缺件提示：这个版本连 serve 都起不来（缺 .venv / cuBLAS），
            # 必须在列表里就看见，否则用户切过去点启动才被报错打脸。
            miss = []
            if it.get("pymissing"):
                miss.append(tr("ev.missPy"))
            if it.get("cublasmissing"):
                miss.append(tr("ev.missCuBLAS"))
            if miss and it.get("valid"):
                mx = tx + (tw("● " + tr("ev.active"), 12, "bold") + 12 if active
                           else (tw(tr("ev.newest"), 12) + 12 if it.get("newest") else 0))
                g.create_text(mx, y + 4, text=" · ".join(miss), anchor="w",
                              fill=C.ORANGE_T, font=F(12), tags=(tag, "evrow"))
            if size_mb:
                # 右侧固定挂「卸载」和「切换」两个胶囊，体积往左让位
                bx = x1 - (124 if path else 4)
                g.create_text(bx, y + 4, text="%.0f MB" % size_mb, anchor="e",
                              fill=C.TEXT3, font=F(12), tags=(tag, "evrow"))
            if path:
                # 「卸载」小胶囊：每个版本都要有。装了一堆引擎却一个都删不掉，
                # 是最常见的抱怨。点它只走删除，不触发整行的切换。
                dx1, dx2 = x1 - 112, x1 - 64
                cv.create_rectangle(dx1 * S, (y - 4) * S, dx2 * S, (y + 12) * S,
                                    fill=C.FILL2, outline="", tags=(tag, "evrow", "evdel"))
                g.create_text((dx1 + dx2) / 2, y + 4, text=tr("ev.del"), anchor="center",
                              fill=C.RED_T, font=F(12, "bold"),
                              tags=(tag, "evrow", "evdel"))
            if path and not active:
                # 「切换」小胶囊：只作视觉提示，点击由整行 evclick 统一处理。
                # 缺 .venv/cuBLAS 的行不写「设为当前」——它设成当前也起不来，
                # 写「设为当前」会让人以为点完就能用。统一用中性的「切换」。
                bx1, bx2 = x1 - 56, x1 - 4
                cv.create_rectangle(bx1 * S, (y - 4) * S, bx2 * S, (y + 12) * S,
                                    fill=C.FILL2, outline="", tags=(tag, "evrow", "evclick"))
                g.create_text((bx1 + bx2) / 2, y + 4, text=tr("ev.switchBtn"), anchor="center",
                              fill=C.BLUE_T, font=F(12, "bold"),
                              tags=(tag, "evrow", "evclick"))
            y += 30
        need = int(y + 4)
        cv.configure(height=P(need), scrollregion=(0, 0, W, need))

    def _ev_row_click(self, e):
        """点「已安装的版本」列表里的某一行 → 切到这个版本（_ev_use）。

        整行是一个点击区：画布上被点中的 item 有 evrow_<ver> tag，
        再按版本号回查 ev_inst 拿到路径。
        """
        cv = getattr(self, "ev_cv", None)
        if cv is None or not App._alive(cv):
            return
        try:
            x = cv.canvasx(e.x)
            y = cv.canvasy(e.y)
        except Exception:
            return
        hit = None
        del_hit = False
        items = cv.find_overlapping(x - 1, y - 1, x + 1, y + 1) or ()
        for it in items:
            if "evdel" in (cv.gettags(it) or ()):
                hit, del_hit = it, True
                break
        if hit is None:
            for it in items:
                if "evclick" in (cv.gettags(it) or ()):
                    hit = it
                    break
        if hit is None:
            return
        ver = ""
        for t in (cv.gettags(hit) or ()):
            if str(t).startswith("evrow_"):
                ver = str(t)[len("evrow_"):]
                break
        if not ver:
            return
        for it in (getattr(self, "ev_inst", None) or []):
            if str(it.get("version") or "") == ver:
                p = it.get("path") or ""
                if p:
                    # 切换会重建上面的卡片并重画列表，页面高度跟着变；把被点的
                    # 这一块钉在屏幕原位，点了才不会整页上下跳。
                    st = self._anchor_begin()
                    try:
                        self._ev_delete(p) if del_hit else self._ev_use(p)
                    finally:
                        self._anchor_end(st)
                return

    def _ev_row_hover(self, e):
        """已装列表 hover：把光标换成手型，提示整行可点。"""
        cv = getattr(self, "ev_cv", None)
        if cv is None or not App._alive(cv):
            return
        try:
            x = cv.canvasx(e.x)
            y = cv.canvasy(e.y)
            over = False
            for it in (cv.find_overlapping(x - 1, y - 1, x + 1, y + 1) or ()):
                if "evclick" in (cv.gettags(it) or ()):
                    over = True
                    break
            want = "hand2" if over else ""
            if str(cv.cget("cursor") or "") != want:
                cv.configure(cursor=want)
        except Exception:
            pass

    def _ev_paint_buttons(self, inst):
        """兼容旧调用：切换入口已并入 _ev_refresh_conclusion，这里不再单独放按钮。"""
        return

    def _plan_refresh_models(self):
        """把扫到的 .basalt 填进下拉框。"""
        box = getattr(self, "plan_model_box", None)
        if box is None or not self._alive(box):
            return
        # eng_scan_models 跑在后台线程，界面线程这里只读一次缓存
        names = []
        for f in (self.eng_files or []):
            names.append(f.get("name") or "")
        names = [n for n in names if n]
        if not names:
            # 还没扫完：用配置里已登记的模型路径兜底
            try:
                for m in ((self.eng_cfg or {}).get("models") or []):
                    n = os.path.basename(str(m.get("model") or ""))
                    if n.lower().endswith(".basalt"):
                        names.append(n)
            except Exception:
                pass
        if names and tuple(box.cget("values")) != tuple(names):
            box.configure(values=names)
        cur = self.plan_model.get()
        if (not cur or cur not in names) and names:
            self.plan_model.set(names[0])
            self._plan_recalc()

    def _plan_path(self):
        name = (self.plan_model.get() or "").strip()
        if not name:
            return ""
        for f in (self.eng_files or []):
            if (f.get("name") or "").lower() == name.lower():
                return f.get("path") or ""
        base = self.eng_engine_dir or ""
        cand = os.path.join(base, "models", name)
        return cand if os.path.isfile(cand) else ""

    def _plan_recalc(self):
        """参数（上下文 / KV 精度）变化 → 后台重算 planner，结果回主线程重画。

        重算走线程：plan() 会读 nvidia-smi 与内存状态，不能在 UI 线程做。
        """
        path = self._plan_path()
        if not path:
            self.plan_result = None
            self._plan_sig = None
            self._plan_paint()
            return
        ctx = int(self.plan_ctx.value) * 1024
        kv = self.plan_kv.value
        sig = (path, ctx, kv)
        if sig == self._plan_sig:
            return
        self._plan_sig = sig
        eng_cfg = self.eng_cfg or {}
        e = eng_cfg.get("engine") or {}
        opts = {
            "ctx": ctx, "kv": kv,
            "max_running": 1,
            "vram_reserve_mib": int(e.get("vram-reserve-mib") or 1024),
            "ram_reserve_mib": int(e.get("ram-reserve-mib") or 4096),
            "expert_cache": "auto",
            "engine_running": bool(self.engine_alive()),
        }

        def work():
            try:
                res = tk_plan(path, opts)
            except Exception as ex:
                res = {"ok": False, "error": str(ex)}
            self._ui(lambda: self._plan_done(sig, res))

        threading.Thread(target=work, daemon=True).start()

    def _plan_done(self, sig, res):
        if sig != getattr(self, "_plan_sig", None):
            return                    # 用户已经又拖了滑块，丢弃过期结果
        self.plan_result = res
        self._plan_paint()

    def _plan_paint(self):
        """画三层堆叠条（GPU / RAM / 磁盘）+ 图例 + 结论文字。"""
        cv = getattr(self, "plan_cv", None)
        if cv is None or not App._alive(cv):
            return
        cv.delete("all")
        res = self.plan_result
        if not res or not res.get("ok"):
            cv.configure(height=P(56))
            g0 = SC(cv)
            g0.create_text(12, 22, text=tr("plan.pick"), anchor="w", fill=C.TEXT3, font=F(13))
            self.plan_verdict.configure(text="")
            return
        W = max(cv.winfo_width() / S if cv.winfo_width() > 1 else 760, 420)
        g = SC(cv)
        x0, x1 = 12, W - 12
        y = 10
        colors = {
            "gpu":  [C.BLUE, C.TEAL, C.INDIGO, C.SEP2],
            "ram":  [C.BLUE, C.TEAL, C.INDIGO, C.SEP2],
            "disk": [C.ORANGE, C.TEAL],
        }
        # 每层（显卡 / 内存 / 硬盘）的纵向排版必须**逐层推进**：
        # 旧代码三层共用「y += 30」，而图例最多会折成两行（ly 又 +18），
        # 于是下一层的标题会直接压在上一层的图例行上 —— 用户截图里
        # 「内存」砸在「fixed weights 3.0」上、就是这条规则没落实到每一层。
        # 现在：标题行 22px → 条 12px → 图例逐行 18px，画完再 +14 间隔。
        HEAD_H = 22          # 标题/副标题行高
        BAR_H = 12           # 堆叠条高
        BAR_GAP = 8          # 标题行底到条顶
        LEG_TOP = 6          # 条底到第一行图例
        LEG_H = 18           # 每行图例高
        SEC_GAP = 12         # 层与层之间
        for t in (res.get("tiers") or []):
            key = t.get("key")
            label = {"gpu": tr("plan.gpu"), "ram": tr("plan.ram"),
                     "disk": tr("plan.disk")}.get(key, t.get("label"))
            total = float(t.get("total_gib") or 0)
            parts = t.get("parts") or []
            # 注意：标题/用量行必须走 g（SC 包装，坐标乘 S），
            # 与下面的堆叠条/图例保持同一坐标系；否则 125% 缩放下标题落在
            # 逻辑坐标（未乘 S）、图例落在物理坐标（已乘 S）→ 文字互相叠压。
            g.create_text(x0, y + 9, text=label, anchor="w", fill=C.TEXT, font=F(13, "bold"))
            g.create_text(x1, y + 9, anchor="e", fill=C.TEXT2, font=F(12),
                          text="%s / %s GiB  ·  %s" % (num(t.get("used_gib"), 1), num(total, 1),
                                                      tr("plan.used")))
            by = y + HEAD_H + BAR_GAP
            bar_w = x1 - x0
            g.create_rectangle(x0, by, x1, by + BAR_H, fill=C.FILL2, outline="")
            cx = x0
            denom = total if total > 0 else max(float(t.get("used_gib") or 0), 0.01)
            seg_colors = colors.get(key, [C.BLUE])
            for pi, p in enumerate(parts):
                v = float(p.get("gib") or 0)
                if v <= 0:
                    continue
                w = bar_w * min(v / denom, 1.0 - max(0.0, (cx - x0) / bar_w))
                if w <= 0.5:
                    continue
                col = seg_colors[pi % len(seg_colors)]
                g.create_rectangle(cx, by, cx + w - 1, by + BAR_H, fill=col, outline="")
                cx += w
            # 图例（换行排列）：每行都按实际的 ly 递增，层高由最后一行决定
            ly = by + BAR_H + LEG_TOP
            lx = x0
            for pi, p in enumerate(parts):
                col = seg_colors[pi % len(seg_colors)]
                txt = "%s %.1f" % (tr_plan(p.get("label") or ""), float(p.get("gib") or 0))
                item_w = 13 + tw(txt, 12) + 22
                if lx > x0 and lx + item_w - 22 > x1:
                    lx = x0
                    ly += LEG_H
                g.create_rectangle(lx, ly + 2, lx + 8, ly + 10, fill=col, outline="")
                g.create_text(lx + 13, ly + 6, text=txt, anchor="w", fill=C.TEXT2, font=F(12))
                lx += item_w
            y = ly + LEG_H + SEC_GAP
        need = int(y + 8)
        cv.configure(height=P(need), scrollregion=(0, 0, W, need))
        v = res.get("verdict") or {}
        lvl = v.get("level") or "ok"
        col = {"ok": C.GREEN_T, "warn": C.ORANGE_T, "fail": C.RED}[lvl]
        tips = "  ·  ".join(tr_plan(t) for t in (v.get("tips") or []))
        txt = (tr_plan(v.get("title") or "") + " — " + tr_plan(v.get("message") or "")
               + ("\n" + tips if tips else ""))
        self.plan_verdict.configure(text=txt, fg=col)

    def eng_autofind(self):
        """自动查找本机 Basalt：先看常见位置，再有限深度扫一遍常见根目录。
        完成后把找到的配置文件/模型目录写进启动器配置（只写启动器自己的 json）。"""
        if getattr(self, "_autofind_busy", False):
            return
        self._autofind_busy = True
        try:
            self.eng_autofind_b.set_enabled(False)
        except Exception:
            pass
        self.eng_autofind_lbl = getattr(self, "eng_autofind_lbl", None)
        if hasattr(self, "eng_cfg_lbl"):
            self.eng_cfg_lbl.configure(text=tr("eng.autofindRun", p="…"))
        stop = threading.Event()
        beat = {"t": 0.0}

        def prog(p):
            # 进度回传太密会把 UI 队列刷爆：限到每 0.15 秒一条
            now = time.time()
            if now - beat["t"] < 0.15:
                return
            beat["t"] = now
            name = os.path.basename(p) or p
            self._ui(lambda: (self.eng_cfg_lbl.configure(text=tr("eng.autofindRun", p=name[:28]))
                              if hasattr(self, "eng_cfg_lbl") else None))

        def work():
            hits = {}
            try:
                hits = auto_discover_engine() or {}
                if not hits:
                    hits = scan_disk_for_engine(stop=stop, progress=prog) or {}
            except Exception:
                hits = {}

            def done():
                self._autofind_busy = False
                try:
                    self.eng_autofind_b.set_enabled(True)
                except Exception:
                    pass
                if not hits:
                    self.eng_cfg_lbl.configure(text=tr("eng.autofindNone"))
                    return
                changed = {}
                cfg = hits.get("config") or ""
                if cfg:
                    self.engine_config = cfg
                    changed["engine_config"] = cfg
                if hits.get("cwd") and not self.engine_cwd:
                    self.engine_cwd = hits["cwd"]
                    changed["engine_cwd"] = hits["cwd"]
                if hits.get("models_dir") and not self.models_dir:
                    self.models_dir = hits["models_dir"]
                    changed["models_dir"] = hits["models_dir"]
                if hits.get("engine_dir"):
                    self.engine_cwd = self.engine_cwd or hits["engine_dir"]
                if changed:
                    self._save(changed)
                self.eng_load()
                self.eng_scan_models()
                self.eng_refresh(collect=False)
                try:
                    self.eng_cfg_lbl.configure(text=self.eng_cfg_path or tr("eng.autofindOk", e=hits.get("engine_dir") or cfg))
                except Exception:
                    pass
                # 模型库也刷新一次，把自动找到的 models_dir 立即扫出来
                try:
                    self.lib_scan_local()
                except Exception:
                    pass

            self._ui(done)

        threading.Thread(target=work, daemon=True).start()

    def eng_browse(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(
            title=tr("eng.browse"),
            filetypes=[(tr("dlg.cfgFile"), "*.json"), (tr("dlg.allFiles"), "*.*")])
        if not p:
            return
        self.engine_config = p
        self._save({"engine_config": p})
        self.eng_reload()

    def eng_reload(self):
        self.eng_load()
        self.eng_scan_models()
        self.eng_refresh(collect=False)

    def eng_refresh(self, collect=True):
        """重建引擎页。

        collect=True 时先把输入框里的东西收进配置再重建，否则用户刚敲的
        内容会在切页/点刷新时凭空消失。刚 eng_load 过的调用点必须传 False：
        那时输入框里还是上一份配置的内容，收回来会把新读到的配置覆盖掉。
        """
        if not hasattr(self, "eng_proc_lbl"):
            return
        if collect:
            self._eng_collect()
        # 每次刷新都重扫磁盘：模型页（_models_local_scan）每次都读盘，引擎页却只
        # 在开页 / 手动重载时扫过一次 —— 之后下载完的新模型、别处删掉的文件
        # 都不会出现在「权重文件」里，两页就对不上。扫描只是 listdir + stat，
        # 几十毫秒都不到；目录列表为空时 eng_scan_models 自己也什么都不做。
        self.eng_scan_models()
        self._eng_refresh_status()
        # 配置
        if self.eng_cfg_path:
            self.eng_cfg_lbl.configure(text=self.eng_cfg_path)
        else:
            self.eng_cfg_lbl.configure(text=self.eng_cfg_err or tr("eng.cfgMissing"))
        self._eng_build_models()
        self._eng_build_server()
        self._eng_build_files()

    def _eng_refresh_status(self):
        """只刷「引擎进程」卡片里的几行文字，不动配置表格。

        单独抽出来是因为它需要定时调用（引擎在别处被拉起/加载完成时，
        这一页要自己跟上），而表格重建会打断用户正在编辑的输入框。
        """
        if not hasattr(self, "eng_proc_lbl"):
            return
        # 这里**不能**同步 fresh 探测：eng_port_pid(fresh=True) 会起一个
        # tasklist 子进程（超时 8 秒）并同步等它返回，而本函数是在主线程里
        # 由切页触发的 —— 实测"一点引擎页就卡一下"正是这里。
        # 改成两步：先用缓存值把界面立刻画出来，再丢到后台线程真探测，
        # 探测完走 _ui() 回主线程重画。用户看到的是"先出内容、随后数字刷新"，
        # 而不是"点了没反应"。
        #
        # 注意 fresh=False 在**缓存为空**时仍会走完整的 netstat/tasklist 路径，
        # 所以首次进页面时它也阻塞（实测 65 ms，占了 eng 页首绘的绝大部分）。
        # 首次只读缓存、没有就先按未知画，真实探测交给下面的后台线程。
        info = self._port_pid_snapshot()
        self._eng_paint_status(info)
        if getattr(self, "_eng_probe_busy", False):
            return
        self._eng_probe_busy = True

        def work():
            try:
                got = self.eng_port_pid(fresh=True)
            except Exception:
                got = None
            def done():
                self._eng_probe_busy = False
                self.eng_port_pid_info = got
                # 探测期间用户可能切了语言（整棵树重建）：旧的 eng_proc_lbl
                # 已被销毁，重画会抛 TclError；新树的值等下次进页再刷。
                try:
                    if not self.eng_proc_lbl.winfo_exists():
                        return
                except Exception:
                    return
                self._eng_paint_status(got)
            self._ui(done)

        threading.Thread(target=work, daemon=True).start()

    def _port_pid_snapshot(self):
        """只读端口 PID 缓存，绝不发起探测。

        切页是主线程动作，Netstat/tasklist 一次几十毫秒、超时还能到 8 秒，
        不能在这条路径上跑。缓存没有就返回 None，界面先按"未知"画，
        真实结果由后台线程回来后重画。
        """
        c = getattr(self, "_port_pid_cache", None)
        return c[2] if c else None

    def _port_cache_for_page(self):
        """页面首次进入时即使缓存过期也先用旧值顶上（总比空白强）。"""
        return True

    def _eng_paint_status(self, info):
        """把「引擎进程」卡片里的几行文字按 info 重画。只碰文字，不碰表格。"""
        if not hasattr(self, "eng_proc_lbl"):
            return
        lines = []
        if self.engine_state == "stopping":
            # 正在停：端口缓存里还留着上一轮的 PID，照它画会写出
            # 「端口 8080 上有引擎在监听 PID xxx」，与顶栏「正在停止引擎…」
            # 直接矛盾。这一句只说正在发生什么，不报可能已经死掉的 PID。
            lines.append(tr("eng.stoppingNow"))
        elif self.engine_alive():
            lines.append(f"{tr('eng.startedByUs')}  PID {self.engine_proc.pid}")
        elif info and info.get("is_engine"):
            lines.append(f"{tr('eng.foundOnPort', port=info['port'])}  PID {info['pid']}  "
                         f"{info['name'] or ''}")
        elif info:
            # 端口上确实有进程，只是没确认它是引擎（探活没回/回的形状不对）。
            # 不能说"没有检测到引擎进程"——那会让用户在引擎明明活着时
            # 去点「启动」，结果是端口冲突。
            #
            # 这里**不能**在主线程发 /health：这函数由切页和定时器调用，
            # 引擎加载权重期间一次请求能挂满 2 秒超时，实测就是"停在引擎页
            # 一直卡"。is_engine 已由 eng_port_pid 在后台线程判定过，直接用它。
            if info.get("is_engine"):
                lines.append(tr("eng.foundOnPort", port=info["port"]) +
                             f"  PID {info['pid']}  {info['name'] or ''}")
            else:
                lines.append(tr("eng.otherOnPort", port=info["port"], pid=info["pid"],
                                name=info["name"] or "?"))
        else:
            # 进程由我们拉起但还在加载权重（端口尚未监听）：要说清楚是"在启动"，
            # 不能说"没有检测到引擎进程"——那和顶栏的启动秒表直接矛盾。
            if self.engine_state in ("starting", "running"):
                sec = int(time.time() - (self.engine_started_at or time.time()))
                pid = 0
                try:
                    if self.engine_proc is not None and self.engine_proc.poll() is None:
                        pid = self.engine_proc.pid
                except Exception:
                    pid = 0
                port = 8080
                try:
                    port = (self.eng_cfg or {}).get("server", {}).get("port") or 8080
                except Exception:
                    pass
                lines.append(tr("eng.loadBoot", pid=pid, port=port, sec=sec) if pid
                             else tr("eng.loadBootNoPid", port=port, sec=sec))
            else:
                lines.append(tr("eng.notRunning"))
        # 启动命令：显示真正会执行的那条（而不是 "auto" 这种让人无从核对的字样）。
        # 用户最常问的两句就是「引擎到底能不能起来」和「起来的是哪个模型」，
        # 这两条必须在引擎页第一屏读出来，不能让他去翻日志猜。
        #
        # 但整条命令带着 --python、--api-key，用 13 号正文折成 3 行，
        # 首屏一半被路径占掉，真正该看的"起没起""是哪个模型"反被压低。
        # 拆两层：上面一句说人话（程序名 + 配置文件），下面用 11 号等宽灰字
        # 给完整命令供核对 —— 需要的人看得见，不需要的人自然略过。
        argv, _cwd, err = self.engine_argv()
        self.eng_cmd_full = ""
        if argv:
            full = " ".join(f'"{a}"' if " " in a else a for a in argv)
            full = re.sub(r"(--api-key\s+)\S+", r"\1******", full)
            self.eng_cmd_full = full
            brief = " ".join(f'"{a}"' if " " in a else a for a in argv[:4])
            brief = re.sub(r"(--api-key\s+)\S+", r"\1******", brief)
            lines.append(f"{tr('eng.startCmd')}: {brief}"
                         + (" …" if len(argv) > 4 else ""))
        else:
            lines.append(f"{tr('eng.startCmd')}: {err or tr('eng.noStartCmd')}")
        # 当前实际加载的模型：读后台轮询线程已经拿到的快照，不在 UI 线程发请求。
        #
        # 这一行原来是 self.up.get_json("/v1/models", timeout=3)，实测代价极大：
        # 引擎在加载权重时 CPU 全占，一次请求能挂满 3 秒超时；而 _watchdog 每 2 秒
        # 又会调一次本方法 —— 结果是"停在引擎页就一直卡"，点进这一页也要等 4.5~6.6 秒
        # （cProfile: 6.6s 里 5.99s 在 urllib.request.open）。
        # 模型列表本来就是 _poll 线程每 1.5 秒刷一次写进 self.M 的，这里直接读它，
        # 既不丢信息，也不阻塞界面。
        lst = ((self.M or {}).get("models") or [])
        lod = next((x for x in lst if (x.get("status") or {}).get("value") == "loaded"), None)
        # 加载中都算"这一段还要不要继续"的唯一依据。原来这里只看 lod：
        # 只要还没有 loaded 的模型，就一律写 "（没有模型处于 loaded 状态）"。
        # 实测这 20 秒里健康接口给出的东西完全不同（见 /health 采样）：
        #   0–3.0s  HTTPError（端口没通）      → 由上面 else 分支的 loadBoot 说
        #   3.0–9.1s loading=true, pct=None    → 权重在读盘，引擎不报进度
        #   9.1–12.1s pct=15→99                 → 真实进度
        #   12.8–20.0s pct=99 但 loading 仍 true → 收尾，还没 ready
        # 把这四种都渲染成同一句话，等于"点完启动后界面 16 秒一动不动"，
        # 用户只能怀疑是不是没点上。这里按段各给一句，并且每段都带秒表。
        hl = self.S_health or {}
        loading = bool(hl.get("loading")) or bool(
            next((x for x in lst
                  if (x.get("status") or {}).get("value") in ("loading", "starting")), None))
        # 状态机已经判定 ready 时，别再按 hl 的旧值说"正在收尾"。
        # 实测 ready 落地的下一秒 hl 里还留着 loading=true（轮询没跟上），
        # 卡片就写出了"引擎在收尾、其实已经能用"的矛盾。engine_ready_s 是
        # _engine_watch 亲自探到 /v1/models 里出现 loaded 才置位的，最可信。
        if self.engine_ready_s and lod is None and self.engine_state == "ready":
            loading = False
        pct = hl.get("percent")
        if self.engine_state == "stopping":
            # 正在停：不要再报"当前加载 X · ctx N"，那是上一轮引擎的读数。
            pass
        elif lod:
            ctx = lod.get("context_length") or (lod.get("meta") or {}).get("n_ctx") or 0
            lines.append(tr("eng.nowLoaded",
                            m=model_display(lod.get("id")) or lod.get("id"),
                            ctx=f"{int(ctx):,}" if ctx else "?"))
            if self.engine_ready_s:
                lines.append(tr("eng.readyIn", sec=int(self.engine_ready_s)))
        elif self.engine_state == "ready" and self.engine_ready_s:
            # ready 已落地、但 M 里那条模型的 status 还没刷新过来（下一轮 1.5 秒）。
            # 这一段最容易写出自相矛盾的话："没有模型处于 loaded 状态" —— 明明能用。
            # 只说就绪和耗时，模型名下一帧补上。
            lines.append(tr("eng.readyIn", sec=int(self.engine_ready_s)))
        elif loading:
            sec = int(time.time() - (self.engine_started_at or time.time())) \
                if self.engine_started_at else 0
            if pct is not None and 0 <= pct < 99:
                lines.append(tr("eng.loadPct", p=round(pct), sec=sec))
            elif pct is not None:
                lines.append(tr("eng.loadTail", sec=sec))
            else:
                lines.append(tr("eng.loadScan", sec=sec))
            lines.append(tr("eng.loadPctSub"))
        elif self.M:
            # 快照拿到了但里面没有 loaded 的模型：这是真实状态（全部未加载），
            # 可以说。快照本身还没有（引擎刚起来）时不要下结论，留空让别处去说。
            lines.append(tr("eng.nowLoadedNone"))
        if self.watchdog_stop_cmd:
            # 只说"守护脚本: 路径"看不出这行是干嘛的，也看不出它现在是否在工作。
            # 写清楚：这是"外部自动拉起引擎的脚本"，以及"本机没启用"。
            lines.append(f"{tr('eng.watchdog')}: {tr('eng.watchdogHint', p=self.watchdog_stop_cmd)}")
        self.eng_proc_lbl.configure(text="\n".join(x for x in lines if x))
        if hasattr(self, "eng_cmd_lbl"):
            self.eng_cmd_lbl.configure(text=getattr(self, "eng_cmd_full", "") or "")
        # 上次启动失败的原因：一直挂在状态卡下，直到下一次启动成功
        el = getattr(self, "eng_err_lbl", None)
        if el is not None and App._alive(el):
            msg = getattr(self, "_eng_last_err", "") or ""
            if msg and self.engine_state in ("failed", "idle") and not self.engine_alive():
                el.configure(text=msg, fg=C.RED_T)
                el.pack(fill="x", pady=(P(4), 0))
            else:
                el.pack_forget()

    # 模型条目表格的列定义：(配置键, 表头, 逻辑像素宽度)，按顺序分两行排。
    # 第一行是"身份"（别名 + 文件），第二行是"参数"。挤一行放不下：
    # alias 最长得容下 qwen4-35b-a3b-abliterated、model 最长得容下
    # models/Qwen4-35B-A3B-abliterated-NVFP4.basalt，两者就占了 580px，
    # 再并上 4 个参数列必然出界；而出界后 alias 后半截被裁，
    # 两行看起来一模一样，用户会以为配置重复了。
    #
    # 宽度必须按**实际最长内容**量，不能凭感觉给。上一版 alias 给 196、
    # model 给 330，实测两者都被切：屏幕上显示成
    #   qwen4-35b-a3b-abliteral        （少了个 d）
    #   models/Qwen4-35B-A3B-abliterated-NVFF  （NVFP4 被切）
    # 用户会以为配置里写的就是这个错名字。
    # 下面这组数是 **tkfont.measure 实测**的 13 号字宽（本机 96 DPI）：
    #   qwen4-35b-a3b-abliterated                    209 px
    #   models/Qwen4-35B-A3B-abliterated-NVFP4.basalt 383 px
    #   "max-running"（表头比数值宽，按表头算）       99 px
    #   "max-context"                                 96 px
    # 再各加 8~12 px 给 Entry 光标与内边距，就是下面的列宽。
    # 表头也不许窄于文字本身，否则会被裁成 "max-runni"，看着像错别字。
    ENG_MODEL_COLS = (
        ("alias",       "eng.alias", 220),
        # 「别名」下面那个字段是模型权重文件路径，不是参数名，
        # 表头用中文与「别名」成对；max-running / kv / vision 是引擎参数名，保留原文。
        ("model",       "eng.modelFile", 396),
        ("max-running", "max-running", 108),
        ("max-context", "max-context", 106),
        ("kv",          "kv",        64),
        ("vision",      "vision",    78),
    )
    # 可以吃掉富余宽度的列（窗口变宽时优先给这两列，它们才有长内容）
    ENG_MODEL_FLEX = ("model",)
    # 第一行放这两列，其余落到第二行
    ENG_MODEL_ROW1 = ("alias", "model")
    ENG_DEL_COL_W = 34          # 删除按钮预留列宽（逻辑像素）

    def _eng_build_models(self):
        """模型条目表单。

        1.1.6 的问题是"别名+文件"和"max-running…"两段分别用了一套列宽：
        上段表头与输入框错开、两段输入框一高一矮、删除按钮是裸的 ×、
        kv/vision 是手打字符串（打错一个字引擎就起不来）、条目之间只有
        一条发丝线。现在改成明确的卡片式表单：
          * 每条: 标题行（编号 + 删除）→ 两列身份字段（别名 / 权重文件）
            → 四列参数（max-running / max-context / kv / vision），
            表头与输入框共用同一套 grid 列；
          * 输入框统一 fld(h=32)、统一左对齐；
          * kv 用 Seg（nvfp4/int8/fp16），vision 用 Switch —— 能选就不手打；
          * 文件路径后面加「选择…」直接挑 .basalt 文件（免手打路径）。
        """
        for w in self.eng_models_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        models = cfg.get("models") or []
        self.eng_model_rows = []
        self.eng_model_kv = []
        self.eng_model_vis = []

        def hdr(parent, col, text):
            tk.Label(parent, text=text, bg=C.CARD, fg=C.TEXT3, font=F(12),
                     anchor="w").grid(row=0, column=col, sticky="w",
                                      padx=(0, P(8)), pady=(0, P(5)))

        for i, m in enumerate(models):
            entries = {}
            if i:
                tk.Frame(self.eng_models_box, bg=C.SEP, height=1).pack(
                    fill="x", pady=(P(12), P(10)))
            # ---- 标题行：模型名（取自别名，空则「模型 N」）+ 删除
            head = tk.Frame(self.eng_models_box, bg=C.CARD)
            head.pack(fill="x", pady=(0, P(8)))
            nm = str(m.get("alias") or "").strip() or (tr("eng.modelN", n=i + 1))
            tk.Label(head, text=nm, bg=C.CARD, fg=C.TEXT2, font=F(13, "bold"),
                     anchor="w").pack(side="left")
            self.btn(head, tr("eng.remove"), lambda idx=i: self.eng_del_model(idx),
                     "plain").pack(side="right")

            # ---- 第一行：别名 | 权重文件 | 选择…
            g = tk.Frame(self.eng_models_box, bg=C.CARD)
            g.pack(fill="x")
            g.grid_columnconfigure(1, weight=1)
            hdr(g, 0, tr("eng.alias"))
            hdr(g, 1, tr("eng.modelFile"))
            box_alias = self.fld(g, m.get("alias"), 196)
            box_alias.grid(row=1, column=0, sticky="w", padx=(0, P(10)))
            entries["alias"] = box_alias.entry
            # 文件框：列宽撑满剩余空间，不给固定像素（窗口宽度会变）
            mf = tk.Frame(g, bg=C.CARD)
            mf.grid(row=1, column=1, sticky="ew", padx=(0, P(10)))
            wfile = self.fld(mf, m.get("model"), 320)
            wfile.pack(side="left", fill="x", expand=True)
            entries["model"] = wfile.entry
            self.btn(mf, tr("eng.pick"), lambda e=wfile.entry: self.eng_pick_file(e),
                     "secondary").pack(side="left", padx=(P(8), 0))

            # ---- 第二行：四个参数，同一套列
            g2 = tk.Frame(self.eng_models_box, bg=C.CARD)
            g2.pack(fill="x", pady=(P(12), 0))
            params = (("max-running", "max-running", 112),
                      ("max-context", "max-context", 128),
                      ("kv", "kv", 172),
                      ("vision", "vision", 96))
            for c, (key, label, px) in enumerate(params):
                g2.grid_columnconfigure(c, minsize=P(px), weight=0)
                hdr(g2, c, label)
                if key == "kv":
                    cur = str(m.get("kv") or "int8").lower()
                    if cur not in ("nvfp4", "int8", "fp16"):
                        cur = "int8"
                    # "auto"/空 在界面里按默认 int8 显示（引擎默认就是 int8）
                    seg = Seg(g2, [("nvfp4", "nvfp4"), ("int8", "int8"),
                                   ("fp16", "fp16")],
                              value=cur,
                              cmd=lambda k, idx=i: self.eng_set_kv(idx, k),
                              h=32, padx=6, font=F(11))
                    seg.grid(row=1, column=c, sticky="w", padx=(0, P(8)))
                    self.eng_model_kv.append(seg)
                elif key == "vision":
                    val = str(m.get("vision") or "dynamic").strip().lower()
                    var = tk.BooleanVar(value=(val not in ("", "off", "none", "false", "disabled")))
                    sw = Switch(g2, var, cmd=lambda idx=i, v=var: self.eng_set_vis(idx, bool(v.get())))
                    sw.grid(row=1, column=c, sticky="w", padx=(0, P(2)), pady=(4, 0))
                    # 开关旁写「开/关」，否则单看一个绿点不知道它在管什么
                    vl = tk.Label(g2, text=tr("eng.visOn") if var.get() else tr("eng.visOff"),
                                  bg=C.CARD, fg=C.TEXT2, font=F(11), anchor="w")
                    vl.grid(row=1, column=c, sticky="w", padx=(P(52), 0), pady=(6, 0))
                    self.eng_model_vis.append((var, vl))
                else:
                    box = self.fld(g2, m.get(key), px, h=32)
                    box.grid(row=1, column=c, sticky="w", padx=(0, P(8)))
                    entries[key] = box.entry
            self.eng_model_rows.append(entries)

    def _eng_build_server(self):
        for w in self.eng_server_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        srv = cfg.get("server") or {}
        eng = cfg.get("engine") or {}
        self.eng_srv_entries = {}

        def group(title, items):
            """一组字段：标题在上、输入框在下，列宽一致。"""
            wrap = tk.Frame(self.eng_server_box, bg=C.CARD)
            wrap.pack(fill="x", pady=(0, P(G.S3)))
            tk.Label(wrap, text=title, bg=C.CARD, fg=C.TEXT3, font=F(12, "bold"),
                     anchor="w").pack(anchor="w", pady=(0, P(6)))
            grid = tk.Frame(wrap, bg=C.CARD)
            grid.pack(fill="x")
            for c, (label, px) in enumerate(items):
                grid.grid_columnconfigure(c, minsize=P(px * 7.6) + P(10), weight=0)
                cell = tk.Frame(grid, bg=C.CARD)
                cell.grid(row=0, column=c, sticky="w", padx=(0, P(8)))
                tk.Label(cell, text=label, bg=C.CARD, fg=C.TEXT2, font=F(12),
                         anchor="w").pack(anchor="w", pady=(0, P(4)))
                box = self.fld(cell, None, px * 7.6)
                box.pack(anchor="w")
            return grid

        def put(grid, c, label, src, key, px):
            cell = grid.grid_slaves(row=0, column=c)[0]
            box = cell.winfo_children()[-1]
            v = src.get(key)
            if v is not None:
                box.entry.insert(0, str(v))
            self.eng_srv_entries[(key, label)] = (src, key, box.entry)

        g1 = group(tr("eng.grpBind"), [(tr("eng.host"), 16), (tr("eng.port"), 8)])
        put(g1, 0, tr("eng.host"), srv, "host", 16)
        put(g1, 1, tr("eng.port"), srv, "port", 8)

        g2 = group(tr("eng.grpRes"), [("idle-sleep", 12), ("conversation-cache-mib", 20),
                                      ("model-cache-mib", 16)])
        put(g2, 0, "idle-sleep", eng, "idle-sleep", 12)
        put(g2, 1, "conversation-cache-mib", eng, "conversation-cache-mib", 20)
        put(g2, 2, "model-cache-mib", srv, "model-cache-mib", 16)

    def _eng_build_files(self):
        for w in self.eng_files_box.winfo_children():
            w.destroy()
        cfg = self.eng_cfg or {}
        # 「已在配置」必须比绝对路径，不能比字符串：配置里写的可能是
        # models/x.basalt、../models/x.basalt 或直接写绝对路径，扫描结果里
        # 存的是另一种写法，比字符串就永远对不上，标签一次都不出现。
        in_cfg = set()
        for m in (cfg.get("models") or []):
            if m.get("model"):
                in_cfg.add(path_key(self._model_abs(m.get("model"))))
        loaded_ids = set()
        for m in ((self.M or {}).get("models") or []):
            if (m.get("status") or {}).get("value") == "loaded":
                loaded_ids.add(str(m.get("id") or "").strip().lower())
        if not self.eng_files:
            tk.Label(self.eng_files_box, text=tr("eng.noFiles"), bg=C.CARD, fg=C.TEXT3,
                     font=F(13), anchor="w").pack(fill="x")
            return
        for fobj in self.eng_files:
            row = tk.Frame(self.eng_files_box, bg=C.CARD)
            row.pack(fill="x", pady=(0, P(6)))
            used = path_key(fobj["path"]) in in_cfg
            stem = os.path.splitext(fobj["name"])[0].lower()
            is_loaded = bool(loaded_ids & {fobj["name"].lower(), stem})
            # 文件名用靛蓝加粗，与灰色的容量 / 说明拉开层次（普通黑字一眼扫过去
            # 三个文件长得一模一样，分不出哪行是哪行）。
            tk.Label(row, text=fobj["rel"], bg=C.CARD, fg=C.INDIGO_T, font=F(13, "bold", mono=True),
                     anchor="w").pack(side="left")
            tk.Label(row, text=gib(fobj["size"]), bg=C.CARD, fg=C.TEXT2, font=F(12),
                     anchor="w").pack(side="left", padx=(P(G.S2), 0))
            if used:
                Chip(row, tr("eng.inCfg"), C.GREEN).pack(side="left", padx=(P(G.S2), 0))
            if is_loaded:
                Chip(row, tr("eng.loaded"), C.BLUE).pack(side="left", padx=(P(G.S2), 0))
            if not used:
                self.btn(row, tr("eng.use"), lambda r=fobj["rel"]: self.eng_use_file(r),
                         "plain").pack(side="right")
            self.btn(row, tr("eng.delete"), lambda p=fobj["path"], n=fobj["name"]:
                     self.eng_del_file(p, n), "danger").pack(side="right", padx=(0, P(G.S2)))
            self.btn(row, tr("eng.reveal"), lambda p=fobj["path"]: reveal(p),
                     "plain").pack(side="right", padx=(0, P(G.S2)))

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
                # kv / vision 由 Seg / Switch 直接写进 self.eng_cfg，这里只管输入框
                if key in ("kv", "vision"):
                    continue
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

    def eng_set_kv(self, idx, k):
        """kv 分段控件：写回 self.eng_cfg。"""
        models = (self.eng_cfg or {}).get("models") or []
        if not (0 <= idx < len(models)):
            return
        models[idx]["kv"] = k
        self._eng_collect()

    def eng_set_vis(self, idx, on):
        """vision 开关：开 = dynamic（本机默认），关 = 不写键（引擎关闭视觉）。"""
        models = (self.eng_cfg or {}).get("models") or []
        if not (0 <= idx < len(models)):
            return
        if on:
            models[idx]["vision"] = "dynamic"
        else:
            models[idx].pop("vision", None)
        self._eng_collect()
        # 同步旁边的「开/关」文字
        vis = getattr(self, "eng_model_vis", [])
        if 0 <= idx < len(vis):
            var, lbl = vis[idx]
            try:
                lbl.configure(text=tr("eng.visOn") if var.get() else tr("eng.visOff"))
            except Exception:
                pass

    def eng_pick_file(self, entry):
        """给某个模型行的权重文件框挑一个 .basalt 文件。"""
        init = ""
        try:
            cur = (entry.get() or "").strip()
            if cur:
                init = os.path.dirname(self._model_abs(cur))
                if not os.path.isdir(init):
                    init = self.models_dir or ""
        except Exception:
            init = self.models_dir or ""
        from tkinter import filedialog          # 未发版: 原来漏了这行 import，点它直接 NameError
        path = filedialog.askopenfilename(
            title=tr("eng.modelFile"), initialdir=init or None,
            filetypes=[("Basalt model", "*.basalt"), (tr("eng.allFiles"), "*.*")])
        if not path:
            return
        entry.delete(0, "end")
        entry.insert(0, self._model_rel(path))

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
        if not (0 <= idx < len(models)):
            return
        alias = str(models[idx].get("alias") or "").strip() or tr("eng.modelN", n=idx + 1)
        if not mb.askyesno(tr("eng.remove"), tr("eng.removeAsk", a=alias), default="no"):
            return
        models.pop(idx)
        self._eng_build_models()

    def eng_use_file(self, rel):
        """把扫描到的模型文件加进配置并写盘。

        原来只改内存不写盘：用户点完「加入配置」切走页面，磁盘上的
        basalt_config.json 里根本没有这一条，引擎照旧加载不到。
        """
        if self.eng_cfg is None:
            return
        self._eng_collect()
        models = self.eng_cfg.setdefault("models", [])
        target = path_key(self._model_abs(rel))
        if any(m.get("model") and path_key(self._model_abs(m.get("model"))) == target
               for m in models):
            self._eng_log(tr("eng.alreadyInCfg", n=os.path.basename(rel)))
            return
        models.append({"alias": os.path.splitext(os.path.basename(rel))[0], "model": rel})
        self._eng_build_models()
        if self.eng_save(ask=True):
            # 写完盘后模型页（离线列表 / 已在配置标记）也要同步，刷新里会重扫
            self._models_dirty = True
            self._models_sig = None
            if hasattr(self, "models_box"):
                try:
                    self._models_local_scan(refresh_cfg=True)
                    if self.tab == "models":
                        self._models_draw()
                except Exception:
                    pass
            self.eng_refresh(collect=False)

    def eng_del_file(self, path, name):
        cfg = self.eng_cfg or {}
        target = path_key(path)
        # 引擎正加载着这个文件时删不掉：Windows 会锁住它，用户只会看到一串
        # WinError。这里先说清楚原因并拦下。
        stem = os.path.splitext(name)[0].lower()
        for m in ((self.M or {}).get("models") or []):
            if (m.get("status") or {}).get("value") != "loaded":
                continue
            if str(m.get("id") or "").strip().lower() in (name.lower(), stem):
                mb.showwarning(tr("eng.delete"), tr("eng.deleteLoaded", n=name))
                return
        hit = [m for m in (cfg.get("models") or [])
               if m.get("model") and path_key(self._model_abs(m.get("model"))) == target]
        if hit:
            aliases = "、".join(str(m.get("alias") or "?") for m in hit)
            msg = tr("eng.deleteInCfgAsk", n=name, a=aliases)
        else:
            msg = tr("eng.deleteAsk", n=name)
        if not mb.askyesno(tr("eng.delete"), msg, default="no"):
            return
        try:
            os.remove(path)
            self._eng_log(tr("eng.deleted", n=name))
        except Exception as e:
            self._eng_log(tr("eng.deleteErr", e=str(e)), "error")
            return
        if hit:
            # 文件没了，配置里指向它的条目留着就是一条死引用：引擎起不来，
            # 保存时还会被拦。这里连条目一起删掉并写盘，用户确认过的就是这一件事。
            self._eng_collect()
            models = self.eng_cfg.get("models") or []
            for m in hit:
                if m in models:
                    models.remove(m)
            self.eng_save(ask=True)
        self.eng_scan_models()
        self._eng_build_files()
        self._eng_build_models()

    def _eng_changed(self):
        """界面上有没有没保存的配置改动（关窗前要问）。"""
        if self.eng_cfg is None:
            return False
        clean = getattr(self, "_eng_clean", None)
        if not clean:
            return False
        if not self._eng_collect():
            return False
        return self._eng_dump(self.eng_cfg) != clean

    def eng_save_click(self):
        if not self._eng_collect():
            return
        if self.eng_save(ask=True):
            self.eng_refresh()

    def eng_save_restart_click(self):
        if not self._eng_collect():
            return
        busy = ((self.M or {}).get("live") or {}).get("state") in ("reading", "generating")
        msg = tr("eng.restartAsk") + ("\n\n" + tr("eng.busyWarn") if busy else "")
        if not mb.askyesno(tr("eng.saveRestart"), msg):
            return
        if not self.eng_save(ask=True):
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
        # 「清除记录」原来用 danger 红按钮单独吊在右上角：它和左边的筛选/搜索
        # 是两套语义，隔着整行空白，视觉上像页面的"危险角"。按 HIG，破坏性操作
        # 应当**靠近它所作用的对象**并保持**低视觉权重**，确认后再变红。
        # 这里改为次要按钮，紧跟在搜索框后面，用一条竖线与筛选组分开。
        tk.Frame(self.req_tools, bg=C.SEP2, width=1).pack(side="left", fill="y",
                                                         padx=P(G.S3), pady=P(5))
        self.req_clear_btn = self.btn(self.req_tools, tr("req.clear"), self.mon_clear, "plain")
        self.req_clear_btn.pack(side="left")

        # 记录视图
        self.req_rec = tk.Frame(f, bg=C.BG)
        body = tk.Frame(self.req_rec, bg=C.BG)
        body.pack(fill="both", expand=True)

        left = RCard(body)
        # 左侧列表卡片只占自身宽度，高度必须由 body 撑满：
        # 原来 expand=False，卡片高度就只按"表头+16 行"算出来，
        # 窗口再大也只到 470px，下面整片空着 —— 表格反而是最该跟着窗口长的东西。
        # 光 fill="y" 不够：纵向伸不伸由**父容器的空间分配**决定，右侧卡片
        # 带 expand=True 会把剩余高度全吃掉，左侧仍停在自然高度。
        #
        # 宽度用 place 按比例给，**不用 pack(expand=True)**。
        # pack 的 expand 是"把剩余空间平均分给所有 expand 的兄弟"，
        # 但它先要满足每个兄弟的**自然宽度**：左边表格 9 列合计 730px、
        # 它就先拿走 730，右栏只剩 990-730-pack 间距 ≈ 200px。
        # 实测右栏 195px 宽，一句中文五六个字就折，模型名照样被劈开。
        # 左 66% / 右 34%（1237 宽下约 816 / 421）：九列按实测需要的宽度给足，
        # 全部落在卡片里，不用横向滚动。右栏 337 逻辑宽，实测每行约 19 个汉字。
        # 再窄（314 时）一句话要折三行，右侧面板就没法看了。
        left.place(x=0, y=0, relwidth=0.66, relheight=1.0)
        cols = ("t", "path", "state", "prompt", "cached", "out", "rate", "ttft", "dur")
        heads = (tr("req.th.time"), tr("req.th.path"), tr("req.th.state"), tr("req.th.prompt"),
                 tr("req.th.cached"), tr("req.th.out"), tr("req.th.rate"), tr("req.th.ttft"),
                 tr("req.th.dur"))
        # 表格与两条滚动条都建在 left.inner 里（父控件必须一次定死：
        # tk 控件的 master 建完就改不了，`pack(in_=...)` 只能换**管理器**
        # 不能换父控件 —— 一旦把子控件 pack 到别的 Frame 里，
        # Tk 会弃用原来的几何信息，整个控件不再绘制，
        # 表现为"左栏一片空白，连表头都没有"，而 winfo_width 仍返回旧值。
        _twrap = tk.Frame(left.inner, bg=C.CARD)
        self.mon_tv = ttk.Treeview(_twrap, columns=cols, show="headings", height=16)
        # 列宽按**实测像素**给，不是估的。125% 缩放下用控件真实字体量过
        # （_dbg_reqcols.py）：表头 9pt Semibold、正文 13 号，Treeview.Heading
        # 的 padding 是 (P(8),P(8))，所以列宽 = max(表头宽, 正文宽) + 20。
        #   时间 82   路径 153   状态 84   提示 71   缓存 70
        #   输出 69   速率 66   首字 65   时长 81        合计 745
        # 中文表头两字只要 52，英文表头才是瓶颈（Prompt 71 / Cached 70 /
        # Duration 81），所以按英文给，中文下略有富余。
        #
        # 六列曾按"内容只有两三个字符"压到 46，结果**表头被裁**：
        # 「提示」显示成「提」、「缓存」显示成「缓」—— 表头是固定文本、
        # 内容才是变长的，列宽该由表头兜底。
        #
        # 只有「路径」设 stretch：窗口再窄时它先让位，窗口宽时它吃掉富余，
        # 其余八列是定死的数字列，跟着抖没有意义。minwidth 挡住它被压到
        # 连 "chat/completions" 都放不下 —— 那时宁可出横向滚动条。
        widths = (67, 124, 69, 58, 57, 56, 54, 53, 66)
        for c, h, w_ in zip(cols, heads, widths):
            self.mon_tv.heading(c, text=h, anchor="w")
            if c == "path":
                self.mon_tv.column(c, width=P(w_), minwidth=P(124), anchor="w",
                                   stretch=True)
            else:
                self.mon_tv.column(c, width=P(w_), anchor="w", stretch=False)
        self._stripe(self.mon_tv)
        _, self.mon_hsb = self._auto_bars(self.mon_tv, _twrap)
        self.mon_tv.bind("<<TreeviewSelect>>", self._mon_select)
        # 记录数脚注先 pack，且带 side="bottom"：
        # 后 pack 的 widget 只能分到先 pack 的剩下的空间，所以它必须
        # 先占住底部那条，表格再 fill="both" 占中间 —— 顺序反过来
        # 脚注会被挤出卡片。
        self.mon_foot = tk.Label(left.inner, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                 anchor="w")
        self.mon_foot.pack(side="bottom", fill="x", pady=(P(G.S2), 0))
        # 上游把统计字段全给成 null 时，表里会有五个破折号并排 ——
        # 读者分不清是"没数据"还是"界面坏了"。这行说明默认不显示，
        # 只有整张表**每一条**都没统计时才出现。
        self.mon_note = tk.Label(left.inner, text=tr("req.noStats"), bg=C.CARD,
                                 fg=C.TEXT3, font=F(12), anchor="w", justify="left",
                                 wraplength=P(560))
        self.mon_note_shown = False
        _twrap.pack(side="top", fill="both", expand=True)
        # 空状态：表头下面是一大片空白时，用户不知道是"坏了"还是"还没请求"。
        # 叠一层居中提示，有数据就藏起来。
        self.mon_empty = tk.Frame(left.inner, bg=C.CARD)
        tk.Label(self.mon_empty, text=tr("req.emptyTitle"), bg=C.CARD, fg=C.TEXT2,
                 font=F(15, "bold")).pack()
        tk.Label(self.mon_empty, text=tr("req.emptyHint"), bg=C.CARD, fg=C.TEXT3,
                 font=F(12), justify="center").pack(pady=(P(6), 0))
        self.mon_empty_shown = False

        right = RCard(body)
        # 与 left.place 同一套比例：从 66% 起，接到右边缘。
        right.place(x=P(G.S3), y=0, relx=0.66, relwidth=0.34, relheight=1.0)
        vbar = tk.Frame(right.inner, bg=C.CARD)
        vbar.pack(fill="x", pady=(0, P(G.S1)))
        self.mon_vseg = Seg(vbar, [("read", tr("req.read")), ("tools", tr("req.tools")),
                                   ("input", tr("req.request")), ("response", tr("req.response"))],
                            value=self.mon_view, cmd=self.set_mon_view, h=28, padx=10,
                            font=F(12))
        self.mon_vseg.pack(side="left")
        self.mon_text = tk.Text(right.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat",
                                # width=1 是必须的，不是随手写的。
                                # tk.Text 默认 width=80 字符，会向父容器申报
                                # 80×字宽 ≈ 730px 的**自然宽度**；RCard.inner
                                # 用 grid + sticky="nsew"，会把子控件的自然宽度
                                # 一路往上传，于是右栏 RCard 的 reqwidth 涨到 792。
                                # 而 body 里两张卡都 pack(expand=True) 平分宽度，
                                # 左栏按自己的需求宽 751 先拿走，右栏只剩 227 ——
                                # 实测 panel 只有 195px 宽，长句每行五六个字就折，
                                # 模型名照样被劈开，横向滚动条也一直挂着。
                                # width=1 让申报宽度贴近 0，右栏就能和左栏平分。
                                width=1, height=10, padx=P(4), pady=P(4), wrap="word",
                                state="disabled", spacing3=P(4))
        # 报文里出现超宽长串时（见下面 "nw" tag 的说明），折不了的部分
        # 只能靠横向滚动看到。两条都按需出现 —— 一进这一页就先摆一根横条，
        # 读者会以为"右边还有东西"。
        _, self.mon_hb = self._auto_bars(self.mon_text, right.inner)
        # 模型名、路径、Base64 图片块这类不加空格的长串，在 word 模式下
        # 若比整行还宽，Tk 会从中间切断（实测提示词 JSON 里
        # `"model": "qwen4-35b-a3b-abliterated"` 被拆成
        # `qwen4-35b-a3b-abl` + 换行 + `iterated`）。
        # 这一页显示的是**原始报文**，缩进与换行都是数据本身的一部分，
        # 不能用"重新排版"去修 —— 那样报文就与真实内容不一致了。
        # 所以给长串单独配一个不折行的 tag（超宽时横向滚动），
        # 其余正文仍按 word 折。
        self.mon_text.tag_configure("nw", wrap="none")
        self.mon_text.tag_configure("h", foreground=C.TEXT2, font=F(12, "bold"))
        self.mon_text.tag_configure("role", foreground=C.BLUE_T, font=F(13, "bold"))
        self.mon_text.tag_configure("think", foreground=C.TEXT2, font=F(12))
        self.mon_text.tag_configure("tool", foreground=C.TEAL_T, font=F(12, mono=True))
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
        # 十二列定死 1168px，窗口收到最窄（1000 逻辑宽）时表格只剩 907，
        # 草稿、结束两列直接被裁掉，而且 Treeview 裁文字不加省略号 ——
        # 看上去就是「这一列本来就空」。横条由 _auto_bars 按需给出。
        _, self.met_hsb = self._auto_bars(self.tv, self.req_met.inner)
        # 指标视图的空状态：记录视图有，指标视图没有 —— 切过去只看到一行表头和
        # 一大片空白，分不清是"引擎没连上"还是"这一列本来就空"。
        self.met_empty = tk.Frame(self.req_met.inner, bg=C.CARD)
        tk.Label(self.met_empty, text=tr("req.emptyTitle"), bg=C.CARD, fg=C.TEXT2,
                 font=F(15, "bold")).pack()
        tk.Label(self.met_empty, text=tr("req.emptyHint"), bg=C.CARD, fg=C.TEXT3,
                 font=F(12), justify="center").pack(pady=(P(6), 0))
        self.met_empty_shown = False
        self.set_req_view(self.req_view)
        self._mon_draw_detail()

    def _stripe(self, tv):
        tv.tag_configure("odd", background=C.FILL if C.CARD == "#2C2C2E" else "#F7F7FA")
        tv.tag_configure("even", background=C.CARD)

    def _auto_bars(self, w, master):
        """给可滚动控件配两条按需出现的滚动条，返回 (纵向条, 横向条)。

        两条都只在真的滚得动时才出现 —— 没有数据时挂一条空轨，读者会以为
        内容被截了。pack 顺序统一在这里管：条必须排在控件**前面**才抢得到边，
        排在后面只能拿到 1px（指标表那根纵向条就是这么坏的，一直只剩一条竖线）。
        回调里必须自己调 set()，否则滑块永远不动。
        """
        vsb = ttk.Scrollbar(master, orient="vertical", command=w.yview)
        hsb = ttk.Scrollbar(master, orient="horizontal", command=w.xview)
        st = {"v": False, "h": False}

        def _sync(bar, side, first, last, key):
            bar.set(first, last)
            try:
                over = float(first) > 0.0 or float(last) < 1.0
            except (TypeError, ValueError):
                over = False
            if over and not st[key]:
                bar.pack(side=side, fill="y" if key == "v" else "x", before=w)
                st[key] = True
            elif not over and st[key]:
                bar.pack_forget()
                st[key] = False

        # 先 pack 再接回调：列宽是在这之前配好的，回调一旦在控件还没被 pack 时
        # 触发，before=w 会因为 w 不受 pack 管理而报错。
        w.pack(side="left", fill="both", expand=True)
        w.configure(yscrollcommand=lambda f, l: _sync(vsb, "right", f, l, "v"),
                    xscrollcommand=lambda f, l: _sync(hsb, "bottom", f, l, "h"))
        return vsb, hsb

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
        self._req_sync_clear()

    def _req_sync_clear(self):
        """请求页「清除记录」在没有记录时置灰（没东西可清）。"""
        b = getattr(self, "req_clear_btn", None)
        if b is None or not App._alive(b):
            return
        try:
            b.set_enabled(bool(self.mon))
        except Exception:
            pass

    def _mon_loop(self):
        while not self.stop.is_set():
            # 概览/引擎/模型库也要看今日 token 与省钱（都从 /api/monitor 的 usage 算），
            # 所以不只请求页与服务页才拉；其余页仍按 4 秒节奏。
            if (self.tab == "req" and self.req_view == "rec") or self.tab in ("svc", "ov"):
                try:
                    self.mq.put(self.up.get_json("/api/monitor", timeout=20))
                except Exception as e:
                    self.mq.put({"error": str(e)})
            self._wait(2.5)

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

    def _mon_sync_empty(self, rows):
        """按行数显示/隐藏空状态覆盖层。只在状态变化时动几何，避免抖动。"""
        if not hasattr(self, "mon_empty"):
            return
        empty = not rows
        if empty == getattr(self, "mon_empty_shown", False):
            return
        self.mon_empty_shown = empty
        if empty:
            self.mon_empty.place(relx=0.5, rely=0.55, anchor="center")
            self.mon_empty.lift()
        else:
            self.mon_empty.place_forget()

    def _mon_no_stats(self, rows):
        """整张表里是不是**每一条**都拿不到任何统计数字。

        引擎实测（/api/monitor 返回 17 条全部 state=completed）会把
        duration_s / prompt_tokens / generated / first_token_s 全给成 None。
        此时九列里有六列并排印着五个破折号，看上去像"这一页坏了"或者
        "启动器没解析出来"，实际是上游没上报。
        判据要**看全体**：只要有一条带数字，破折号就是正常的缺值表达，
        不该把它换成一句全局提示（那会盖掉真实的逐行差异）。
        """
        if not rows:
            return False
        for r in rows:
            u = r.get("usage") or {}
            t = r.get("timings") or {}
            if any(isinstance(x, (int, float)) for x in (
                    u.get("prompt_tokens"), u.get("input_tokens"),
                    u.get("completion_tokens"), u.get("output_tokens"),
                    t.get("predicted_per_second"), r.get("first_token_s"),
                    r.get("wallclock_s"))):
                return False
        return True

    def _mon_sync_note(self, on):
        """「上游未上报统计」这行说明，只在真的全缺时出现。"""
        if not hasattr(self, "mon_note"):
            return
        if on and not self.mon_note_shown:
            self.mon_note.pack(fill="x", pady=(0, P(G.S2)))
            self.mon_note_shown = True
        elif not on and self.mon_note_shown:
            self.mon_note.pack_forget()
            self.mon_note_shown = False

    def _mon_draw_list(self):
        if not hasattr(self, "mon_tv"):
            return
        self._req_sync_clear()
        rows = self._mon_rows()
        self._mon_sync_empty(rows)
        self._mon_sync_note(self._mon_no_stats(rows))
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
            # 统计字段有三个来源，优先级从高到低：
            #   1. usage.*        —— 引擎回给客户端的用量（最权威）
            #   2. timings.*      —— 引擎自己的计时（**常常比 usage 更全**）
            #   3. wallclock_s / first_token_s —— 请求壳上的墙钟
            # 实测引擎：`usage` 只对**真正走完生成**的请求填充，
            # 其余（比如被用户中途取消的）给 `{}`，但 `timings` 里
            # prompt_n / predicted_n / predicted_per_second 照样齐全 ——
            # 于是只看 usage 的话这些行整片破折号，明明有数却不显示。
            prompt = (u.get("prompt_tokens") or u.get("input_tokens")
                      or t.get("prompt_n"))
            cached = (t.get("cache_n")
                      or (u.get("prompt_tokens_details") or {}).get("cached_tokens"))
            out_tok = (u.get("completion_tokens") or u.get("output_tokens")
                       or t.get("predicted_n"))
            rate = t.get("predicted_per_second")
            ttft = r.get("first_token_s")
            wall = r.get("wallclock_s")
            # 状态列：引擎把「没走完生成」的请求也报成 completed。
            # 判据是 **usage 与 timings 两个都给不出 token 数** + 时长极短。
            # 只看 usage 会误伤：实测那 16 条 usage 虽然是 {}，但 timings
            # 里 prompt_n=11404 / predicted_n=3885 / 速率 113.4 全都齐 ——
            # 那是**同一个请求重复记账**（同一起止时间反复入库），数字本身
            # 是真实的，只是时长被记成 0.01 s。那种情况保持「已完成」。
            # 只有两个来源都空，才是真的没产出任何 token。
            wall = r.get("wallclock_s")
            _has_tok = bool(u) or bool(t.get("predicted_n") or t.get("prompt_n"))
            state_txt = _mon_state_txt(r.get("state"))
            if (r.get("state") == "completed" and not _has_tok
                    and isinstance(wall, (int, float)) and wall < 0.5):
                state_txt = tr("req.st.aborted")
            self.mon_tv.insert("", "end", iid=str(r.get("id")),
                               tags=("odd" if i % 2 else "even",), values=(
                hms(r.get("started_at", 0)),
                (r.get("path") or "").replace("/v1/", ""),
                # 状态必须本地化：引擎报的是 completed / running 这类英文枚举，
                # 直接印出来在中文界面里就是一个陌生的英文单词（还被列宽截成
                # "complete"，连词都不是了）。
                state_txt,
                kt(prompt),
                # 缓存 0 也要显示 0，不能显示破折号：这一条确实命中了 0 个
                # 缓存 token，那是个**确定的数**，不是"没有数据"。
                # 破折号只留给真的取不到（prompt 缺失）的情形。
                (kt(cached) if isinstance(cached, (int, float)) and prompt else "–"),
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
            self._mon_insert_long(t, body)
            if d.get("input_truncated"):
                t.insert("end", "\n" + tr("req.trunc"), "dim")
        else:
            t.insert("end", tr("req.response") + "\n", "h")
            if d.get("stream") and not d.get("response"):
                t.insert("end", tr("req.streamed"), "dim")
            else:
                self._mon_insert_long(t, d.get("response") or "")
                if d.get("response_truncated"):
                    t.insert("end", "\n" + tr("req.trunc"), "dim")
        t.configure(state="disabled")

    _MON_LONGTOK = re.compile(r"\S{18,}")

    def _mon_insert_long(self, t, body):
        """插入原始报文，把其中的长 token（模型名、路径、Base64）打上
        不折行的 "nw" tag。

        为什么要单独处理模型名这类**并不算特别长**的串：
        报文是带缩进的 JSON，`"model": "qwen4-35b-a3b-abliterated"` 这一行
        在缩进之后只剩约 30 个半角字符的可用宽度，而模型名本身有 26 个。
        word 模式下 Tk 找不到可折的空格，就从中间切 —— 实测被切成
        `qwen4-35b-a3b-abl` + `iterated`，第二行还带着原缩进，
        读起来像 JSON 结构坏了。
        阈值取 18 而不是 28：上面这串模型名只有 26 个字符，
        用 28 会漏掉它（这一条就是实测漏网的那次）。18 个字符的普通英文
        单词极少见，不会把正常散文误标成不折行。
        """
        if body is None:
            return
        pos = 0
        for m in self._MON_LONGTOK.finditer(body):
            if m.start() > pos:
                t.insert("end", body[pos:m.start()])
            t.insert("end", m.group(0), "nw")
            pos = m.end()
        if pos < len(body):
            t.insert("end", body[pos:])

    def _mon_read_view(self, t, d):
        raw = d.get("input") or ""
        body = None
        try:
            body = json.loads(raw)
        except Exception:
            body = None
        if isinstance(body, dict):
            # 报文本身是完整 JSON 时，逐条列出每条消息，比摊开一整块
            # 带缩进和转义换行的原始字符串好读得多。
            #
            # 原来的条件是 body.get("messages") 必须是 list —— 但引擎实测
            # 收的就是 `{"model": ..., "messages": [...]}`，能解析；真正
            # 让它掉进原始报文分支的是**报文被截断**（input_truncated=True，
            # 输入被切到 128 KB，JSON 尾巴没了）而解析失败。
            # 截断时 d["input"] 仍是头 128 KB 的合法前缀，json.loads 抛异常，
            # 于是把整块原文连缩进带 \n 转义铺出来 —— 模型名就会被
            # word 折行从中间劈开，长行也难读。
            self._mon_render_messages(t, body, raw, d)
            return
        t.insert("end", tr("req.prompt") + "\n", "h")
        self._mon_insert_long(t, raw + "\n\n")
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

    def _mon_render_messages(self, t, body, raw, d):
        """把解析成功的报文按「role → 内容」逐条铺开。"""
        msgs = body.get("messages")
        if isinstance(msgs, list) and msgs:
            # 参数（模型名、温度等）放在最前面，一行一个，用弱化色 ——
            # 它们是这份请求的"抬头"，不是对话内容，不该与消息混在一起。
            #
            # `tools` 要单独处理：它的值是一整个函数定义数组（实测这条
            # 请求的 tools 有 4 个函数、合计数千字符），原样铺开会在
            # 提示词之前先糊一大段 JSON，把真正的对话正文挤到屏幕外，
            # 读者以为"这个面板显示的是 JSON 不是消息"。
            # 这是「工具」那一栏的职责，这里只报个数并指向那一栏。
            tools = body.get("tools")
            for k, v in body.items():
                if k in ("messages", "tools"):
                    continue
                vs = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                t.insert("end", f"{k}\n", "dim")
                self._mon_insert_long(t, "  " + vs + "\n")
            if isinstance(tools, list) and tools:
                t.insert("end", tr("req.toolsN", n=len(tools)) + "\n", "dim")
            t.insert("end", "\n")
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                role = m.get("role") or "?"
                content = m.get("content")
                if isinstance(content, list):
                    parts = []
                    for c in content:
                        if isinstance(c, dict):
                            parts.append(str(c.get("text") or c.get("type") or ""))
                    content = " ".join(p for p in parts if p)
                t.insert("end", f"{role}\n", "role")
                self._mon_insert_long(t, (str(content) if content is not None else "") + "\n\n")
        else:
            # 解析成功但不是对话格式（比如 /v1/completions 的 prompt 字段），
            # 原样铺开也比丢掉好。
            t.insert("end", tr("req.prompt") + "\n", "h")
            self._mon_insert_long(t, raw + "\n\n")
        if d.get("input_truncated"):
            t.insert("end", tr("req.trunc") + "\n\n", "dim")
        if d.get("reasoning"):
            t.insert("end", tr("req.thinking") + "\n", "h")
            self._mon_insert_long(t, d["reasoning"] + "\n\n")
        if d.get("output"):
            t.insert("end", tr("req.answer") + "\n", "h")
            self._mon_insert_long(t, d["output"] + "\n")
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
        empty = not reqs
        if empty != self.met_empty_shown:
            self.met_empty_shown = empty
            if empty:
                self.met_empty.place(relx=0.5, rely=0.55, anchor="center")
                self.met_empty.lift()
            else:
                self.met_empty.place_forget()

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
        self.log_clear_btn = self.btn(top, tr("logs.clear"), self._logs_clear)
        self.log_clear_btn.pack(side="right")
        # 长行显示方式：折行 / 单行。
        #
        # 引擎的单行日志能到 300+ 字符，视口一次只放得下 119 字符（实测
        # xview=(0.0, 0.717)）。原来只有 wrap="none" + 横向滚动条，而滚动条
        # 拇指一开始就占满 71.7%，看着像"已经到底了"，用户根本想不到还能往右拖，
        # 于是看到的永远是断在半个单词上的日志（`…in the start's pa`）。
        # 折行是读日志的默认需求；单行的价值是"按列对齐"（比如逐块打印的
        # 分配表），所以留成可切换，而不是二选一。
        self.log_wrap = tk.BooleanVar(value=True)
        self.b_log_wrap = self.btn(top, tr("logs.wrapOn"), self._toggle_log_wrap, "plain")
        self.b_log_wrap.pack(side="right", padx=(0, P(G.S2)))

        wrap = RCard(f)
        wrap.pack(fill="both", expand=True)
        # pady 给够一行的高度：Text 视口是整块矩形，最后一行如果正好压在
        # 下边界上会被切掉半截（日志页实测如此）。12pt 等宽字一行约 17px，
        # 底部留 20px 保证最后一行永远完整。
        # 日志行普遍很长（引擎的单行日志能到 300+ 字符）。wrap="none" 下
        # 没有横向滚动条就会把尾巴直接裁掉，用户看到的是一句断在半个单词上的
        # 日志，等于不可读。这里配横竖两根滚动条：默认按原样单行显示（保留缩进
        # 对齐，方便按列读），要看全就往右拖。
        logwrap = tk.Frame(wrap.inner, bg=C.CARD)
        logwrap.pack(side="left", fill="both", expand=True, pady=(0, P(20)))
        self.logtext = tk.Text(logwrap, bg=C.CARD, fg=C.TEXT, font=F(12, mono=True),
                               height=10, relief="flat", padx=P(4), pady=P(4), wrap="none",
                               state="disabled", spacing1=1, spacing3=1)
        # 横竖两条都按需出现：折行模式下没有横向溢出，硬挂一条横轨等于告诉
        # 用户「右边还有东西」，实际拖不动；只有一行日志时那条纵向空轨同理。
        _, self.log_sbx = self._auto_bars(self.logtext, logwrap)
        self.logtext.tag_configure("t", foreground=C.TEXT3)
        self.logtext.tag_configure("src", foreground=C.INDIGO)
        self.logtext.tag_configure("msg", foreground=C.TEXT)
        self.logtext.tag_configure("warn", foreground=C.ORANGE_T)
        # ×N 重复计数用的弱化色。不配这个 tag 的话 insert(..., "dim") 会
        # 抛 TclError（未知 tag 名在 Text 上不会自动创建）。
        self.logtext.tag_configure("dim", foreground=C.TEXT3)
        self.logtext.tag_configure("ok", foreground=C.GREEN_T)
        self.logtext.tag_configure("error", foreground=C.RED)
        # 所有控件都建好之后按默认（折行）配一次，避免首帧按 wrap="none" 排版。
        self._apply_log_wrap()

    def _logs_clear(self):
        """清空本地显示缓冲（不影响引擎侧日志）；空着时按钮置灰。"""
        self.logs = []
        self.draw_logs()
        self._logs_sync_clear()

    def _logs_sync_clear(self):
        b = getattr(self, "log_clear_btn", None)
        if b is None or not App._alive(b):
            return
        try:
            b.set_enabled(bool(self.logs))
        except Exception:
            pass

    def _toggle_log_wrap(self):
        self.log_wrap.set(not self.log_wrap.get())
        self._apply_log_wrap()

    def _apply_log_wrap(self):
        """按 self.log_wrap 设置 Text 的折行方式，并同步按钮与提示。

        wrap 用 "word" 而不是 "char"。
        之前担心"路径、sha256、--config D:/... 这些不含空格的长串在 word
        下不折行会被裁"，所以用了 char —— 但实测 char 会把普通单词从中间
        劈开：`bytes` 变成 `byte` + 换行 + `s`、`pinned` 变成 `pinne` + `d`，
        日志里出现一整行只有 "s" 的残片，比原文还难读。
        而 word 模式对"单个词超过整行宽"的情况，Tk 会自己把它切断
        （不会溢出边界），这已经是两种方案里更可读的一种。
        """
        if not hasattr(self, "logtext"):
            return
        on = bool(self.log_wrap.get())
        self.logtext.configure(wrap="word" if on else "none")
        try:
            # Btn 是 Canvas 子类，没有 configure(text=...)；必须走 set_text
            self.b_log_wrap.set_text(tr("logs.wrapOn") + (" ✓" if on else ""))
        except Exception:
            pass

    def set_log_filter(self, key):
        self.log_filter = key
        self.log_seg.set_value(key)
        self.draw_logs()

    # 引擎加载权重时会逐块打印专家分配到哪张卡、多少字节。实测一次加载
    # 这类行有几百条，格式固定：
    #   load: share cuda0 4859541200 7057245296
    #   load: weights 5506054800 10506627888
    # 它们全部是 info 级，会把"全部"和"引擎"两个筛选灌满，用户翻到底也看不到
    # 真正有用的那一行（ready / error / 换了哪个模型）。
    # 处理方式：同一次加载里连续的这类行合并成一条计数，加载结束后用一行
    # "权重分配 312 条"替掉整段，而不是整段隐藏 —— 否则用户会怀疑日志丢了。
    # 引擎逐块打印的两组噪声：
    #   1) basalt load: weights <off> <total>      —— 每个专家权重块一条
    #   2) basalt load: share cuda0 <off> <total>  —— 每个显存共享段一条
    #      同族还有 share ram …，所以匹配 share 后面的任意位置名，不要只认 cuda0
    # 前缀是 "basalt load:"，不是 "load:" —— 原来只认后者，实测一条都匹配不上，
    # 折叠完全没生效，日志页仍被几百行刷满。
    _LOAD_NOISE = re.compile(r"^(?:basalt\s+)?load:\s+(?:weights\b|share\s+\w+)")

    def _squash_load_noise(self, lines):
        out = []
        i, n = 0, len(lines)
        while i < n:
            msg = _strip_dup_ts(lines[i].get("msg", ""))
            if self._LOAD_NOISE.match(msg):
                j = i
                while j < n and self._LOAD_NOISE.match(
                        _strip_dup_ts(lines[j].get("msg", ""))):
                    j += 1
                # 只有 1~2 条就照常显示，成段了才折叠
                if j - i >= 4:
                    out.append(dict(lines[i], lvl="dim",
                                    msg=tr("logs.loadNoise", n=j - i)))
                    i = j
                    continue
            out.append(lines[i])
            i += 1
        return out

    def _fold_repeats(self, lines):
        """把**紧邻的完全相同**的消息折叠成一条，末尾标 ×N。

        引擎会重复输出同一行（实测 `basalt verify: captured the 1-token
        window` 一口气写 4 遍、`prompt 11404 tokens = ...` 写 2 遍），
        这不是启动器的问题，但原样铺在界面上会让"到底发生了什么"变得
        极难筛读 —— 4 条一字不差的行并排，读者会先去怀疑界面渲染坏了。
        折叠时保留第一条的时间戳与等级，只在末尾加 ×N，
        不隐藏"发生过几次"这个事实。
        只折叠**紧邻**的：同样的行隔了几十条再出现，那是另一件事。
        """
        out = []
        for l in lines:
            key = _strip_dup_ts(l.get("msg", ""))
            if out and key:
                prev = out[-1]
                if prev.get("_repkey") == key:
                    prev["_rep"] = prev.get("_rep", 1) + 1
                    continue
            item = dict(l)
            item["_repkey"] = key
            item["_rep"] = 1
            out.append(item)
        return out

    def draw_logs(self):
        self._logs_sync_clear()
        lines = self.logs
        f = self.log_filter
        if f == "warn":
            lines = [l for l in lines if l.get("lvl") in ("warn", "error", "ok")]
        elif f != "all":
            lines = [l for l in lines if l.get("src") == f]
        lines = self._squash_load_noise(lines)
        lines = self._fold_repeats(lines)
        self.logstat.configure(text=tr("logs.live", n=len(lines)))
        self.logtext.configure(state="normal")
        near = self.logtext.yview()[1] > 0.98
        self.logtext.delete("1.0", "end")
        # 折行时给续行一个悬挂缩进：第一行从最左开始，折下来的那一段缩进到
        # 正文列（时间戳 + 来源共 18 个等宽字符宽）。
        # 不加缩进的话，折行后的续行顶格起，和下一行的时间戳挤在同一列，
        # 屏幕上看起来像"多出来一条没有时间戳的日志"，实测就是如此。
        hang = 0
        if bool(self.log_wrap.get()):
            try:
                _f = tkfont.Font(font=F(12, mono=True))
                # 悬挂缩进必须等于**真实前缀宽度**（"MM-DD HH:MM:SS" + 两空格
                # + 来源 4 字符），续行才会正好落在正文左缘。
                # 原来按 "0"*18 估：等宽字体下量得 162px，而实际前缀是 180px，
                # 差 18px —— 续行比正文左缘更靠左，读者会把它当成新的一条日志。
                # 直接用同样格式的样本文本量，不靠字符数推算。
                hang = _f.measure("00-00 00:00:00" + "  " + "M" * 4)
            except Exception:
                hang = 0
        else:
            hang = 0
        # 段落级属性必须**先配好 tag 再插文字**。lmargin1/lmargin2 作用于
        # "整段"（一个 \n 结尾的区间），事后 tag_add 只在插入时算过一次的
        # 段落缩进不会重排 —— 实测先插后加，续行仍然顶格。
        self.logtext.tag_configure("hang", lmargin1=0, lmargin2=hang)
        for l in lines[-800:]:
            d = time.localtime(l.get("t", 0))
            ts = f"{d.tm_mon:02d}-{d.tm_mday:02d} {d.tm_hour:02d}:{d.tm_min:02d}:{d.tm_sec:02d}"
            lvl = l.get("lvl", "info")
            start = self.logtext.index("end-1c")
            self.logtext.insert("end", ts + "  ", "t")
            self.logtext.insert("end", f"{l.get('src', ''):<4}", "src" if lvl == "info" else lvl)
            _rep = l.get("_rep") or 1
            self.logtext.insert("end", _strip_dup_ts(l.get("msg", "")),
                                "msg" if lvl == "info" else lvl)
            if _rep > 1:
                # ×N 用弱化色单独打，紧跟在消息末尾、换行之前。
                # 拼进 msg 会让它跟随正文等级色，重复次数看起来像正文的
                # 一部分；单独一个 tag 才像"注释"。
                self.logtext.insert("end", tr("logs.repeat", n=_rep), "dim")
            self.logtext.insert("end", "\n")
            if hang:
                self.logtext.tag_add("hang", start, self.logtext.index("end-1c"))
        if not lines:
            # 清空后是一片白，看不出"清空成功"还是"断了" —— 给一句说明。
            self.logtext.insert("end", tr("logs.empty") + "\n", "t")
        self.logtext.configure(state="disabled")
        if near:
            self.logtext.see("end")

    # ---------- 对话页 ----------
    def _page_chat(self):
        f = self._wrap_scroll_page(self.pages["chat"], "chat")
        # 这一条原来是一排裸标签 + 裸开关，直接铺在页面底色上：
        # 「Salty 助手」开关是开、紧挨着的「思考」开关是关，两个 26px 的胶囊
        # 颜色不同（绿 / 灰），读起来像"两个控件样式不统一"，而实际是
        # 两个开关各自处在不同状态 —— 这是最容易被误读成 bug 的形态。
        # 按 HIG：开关必须与它的标签构成一个可识别的整体，不同性质的设置
        # 用分隔线分开，整条设置条要有一个明确的容器。
        opt = RCard(f)
        opt.pack(fill="x", pady=(0, P(G.S3)))
        bar = tk.Frame(opt.inner, bg=C.CARD)
        bar.pack(fill="x")
        self.v_salty = tk.BooleanVar(value=False)
        self.v_think = tk.BooleanVar(value=True)
        for i, (var, txt) in enumerate(((self.v_salty, tr("chat.salty")),
                                        (self.v_think, tr("chat.think")))):
            if i:
                tk.Frame(bar, bg=C.SEP, width=1).pack(side="left", fill="y",
                                                      padx=P(G.S3), pady=P(4))
            tk.Label(bar, text=txt, bg=C.CARD, fg=C.TEXT, font=F(13)).pack(side="left")
            Switch(bar, var).pack(side="left", padx=(P(G.S2), 0))
        tk.Frame(bar, bg=C.SEP, width=1).pack(side="left", fill="y",
                                              padx=P(G.S3), pady=P(4))
        tk.Label(bar, text=tr("chat.effort"), bg=C.CARD, fg=C.TEXT, font=F(13)).pack(side="left")
        self.v_effort = tk.StringVar(value="medium")
        self.effort_seg = Seg(bar, [(e, e) for e in ("none", "low", "medium", "high", "xhigh", "max")],
                              value="medium", cmd=lambda k: self.v_effort.set(k), h=28, padx=10,
                              font=F(12))
        self.effort_seg.pack(side="left", padx=(P(G.S2), 0))
        # Salty 是三个开关里唯一"打开会多做事"的，说明必须留着，但放在标签后面
        # 会把这一行撑到装不下推理强度分段。挪到设置条下面单独一行。
        tk.Label(opt.inner, text=tr("chat.saltyHint"), bg=C.CARD, fg=C.TEXT3,
                 font=F(12), anchor="w").pack(fill="x", pady=(P(G.S2), 0))
        actions = tk.Frame(f, bg=C.BG)
        actions.pack(fill="x", pady=(0, P(G.S3)))
        self.btn(actions, tr("chat.export"), self.chat_export, "plain").pack(side="right",
                                                                              padx=(0, P(G.S2)))
        self.b_params = self.btn(actions, tr("chat.params"), self.chat_toggle_params, "plain")
        self.b_params.pack(side="right", padx=(0, P(G.S2)))
        self.btn(actions, tr("chat.new"), self.chat_new).pack(side="right", padx=(0, P(G.S2)))
        self.b_stop = self.btn(actions, tr("chat.stop"), self.chat_stop, "danger")
        self.b_stop.pack(side="right", padx=(0, P(G.S2)))
        # 没在生成时"停止"没有可停的东西 —— 灰掉，别给一个点了没反应的红按钮
        self.b_stop.set_enabled(False)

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
            tk.Label(cell, text=key, bg=C.CARD, fg=C.TEXT3, font=F(12), anchor="w").pack(anchor="w")
            v = tk.StringVar()
            e = tk.Entry(cell, textvariable=v, bg=C.CARD, fg=C.TEXT, font=F(13),
                         relief="flat", bd=0, width=P(w))
            e.pack()
            self.chat_vars[key] = v
        tk.Label(self.params_frame, text=tr("chat.sampling"), bg=C.CARD, fg=C.TEXT3,
                 font=F(12), anchor="w").pack(fill="x", padx=P(G.S3), pady=(0, P(G.S3)))

        # 聊天记录区：**必须在 foot 之前 pack**（见上面 foot 处的说明）。
        # 用 side="top" + expand=True 让它吃掉 foot 之外的全部高度；
        # foot 是 side="bottom"，Tk 会先给它分配固定高度，剩下的才归这里。
        # 顺序颠倒（先 bottom 后 top 也一样成立，但 top 先 pack 更直观）。
        wrap = RCard(f)
        wrap.pack(side="top", fill="both", expand=True)
        self.chat_wrap = wrap
        self.chattext = tk.Text(wrap.inner, bg=C.CARD, fg=C.TEXT, font=F(15), relief="flat",
                                height=10, padx=P(4), pady=P(4), wrap="word", state="disabled",
                                spacing3=P(6))
        # ttk 的垂直滚动条在 (0.0, 1.0) 时滑块会占满整条轨道 —— 一条从头到尾
        # 的灰色竖条，用户看到它第一反应是"下面还有很多内容"，实际一句
        # 「发送一条消息」就到底了。_auto_bars 只在真的有内容超出时才放出条。
        self.chat_sb, _ = self._auto_bars(self.chattext, wrap.inner)
        self.chattext.tag_configure("u", foreground=C.BLUE_T, font=F(15, "bold"))
        self.chattext.tag_configure("a", foreground=C.TEXT)
        self.chattext.tag_configure("think", foreground=C.TEXT2, font=F(13))
        self.chattext.tag_configure("tool", foreground=C.TEAL_T, font=F(12, mono=True))
        self.chattext.tag_configure("err", foreground=C.RED)
        self.chattext.tag_configure("meta", foreground=C.TEXT3, font=F(12, mono=True))
        self.chattext.tag_configure("dim", foreground=C.TEXT3, font=F(13))
        if not self.chat_log:
            self.chattext.configure(state="normal")
            self.chattext.insert("end", tr("chat.empty"), "dim")
            self.chattext.configure(state="disabled")

        # ---------------- 底部输入区 ----------------
        # 这里原来有四个兄弟元素各自 pack(fill="x")：状态行、输入条(bar)、
        # 附件行(att)、再一个框 —— 而 att 是在 bar 之后才 pack 的，Tk 会把它
        # 排在 bar **下面**。窗口高度不够时，最后打的包先被裁：实测
        # 「Ctrl+Enter」提示和「附件 / 清空附件」两个按钮只剩上半截露在窗口底边外。
        #
        # 按 HIG 的正确结构：底部输入区是**一个整体**，先给它留出确定的高度，
        # 再让上面的聊天记录区吃掉剩余空间。所以这里：
        #   1. 先建容器 foot，用 pack(side="bottom") 把它钉在底部（Tk 会先分配底部空间）；
        #   2. 容器内部从上到下 = 状态行 → 附件行 → 输入条；
        #   3. 聊天记录区最后 pack，expand=True 吃剩下的高度。
        # 这样无论窗口多矮，输入区都不会被裁。
        foot = tk.Frame(f, bg=C.BG)
        foot.pack(side="bottom", fill="x", pady=(0, P(12)))

        # 输入条：多行输入框 + 右侧操作列（发送 / Ctrl+Enter / 附件 / 清空附件）
        # 右列把"发出去"和"贴东西"放在一起，都是对这条输入的立即动作；
        # 之前附件行单独占一整行横条，右侧一大段空白，和输入框也对不齐。
        bar = tk.Frame(foot, bg=C.BG)
        bar.pack(fill="x", pady=(P(G.S2), 0))
        col = tk.Frame(bar, bg=C.BG)
        col.pack(side="right", padx=(P(G.S3), 0), fill="y")
        self.b_send = Btn(col, tr("chat.send"), self.chat_send, kind="primary", h=38, padx=20,
                          font=F(15, "bold"))
        self.b_send.pack(side="top", fill="x")
        tk.Label(col, text=tr("chat.hint"), bg=C.BG, fg=C.TEXT3, font=F(12)).pack(
            side="top", pady=(P(2), P(6)))
        attrow = tk.Frame(col, bg=C.BG)
        attrow.pack(side="top")
        self.btn(attrow, tr("chat.attach"), self.chat_attach_files, "secondary").pack(side="left")
        # 没有附件时「清空附件」要禁用：它原来一直是亮着的蓝色文字，
        # 点下去什么也不发生 —— 用户会以为界面没响应，而不是"本来就没有东西可清"。
        self.b_clearAtt = self.btn(attrow, tr("chat.clearAttach"),
                                   self.chat_clear_attach, "plain")
        self.b_clearAtt.pack(side="left", padx=(P(G.S2), 0))
        try:
            self.b_clearAtt.set_enabled(False)
        except Exception:
            pass
        box = RCard(bar, pad=12, fill=C.CARD, radius=14, outline=C.SEP2)
        box.pack(side="left", fill="both", expand=True)
        self.chat_in = tk.Text(box.inner, height=3, bg=C.CARD, fg=C.TEXT, font=F(15),
                               relief="flat", padx=0, pady=0, wrap="word")
        self.chat_in.pack(fill="both", expand=True)
        self.chat_in.bind("<Control-Return>", lambda e: self.chat_send())
        # 输入区给占位提示。空状态那句「发送一条消息，试用已加载的模型。」
        # 在上方的对话区里，而用户视线落在这个输入框上时那里是**一片空白**——
        # 不知道能输入什么、也不知道 Ctrl+Enter 能发。占位语放在框里，
        # 与「提示这条输入框干什么」就近对应，符合 HIG 的「操作与对象邻近」。
        self._chat_ph = True
        self.chat_in.insert("end", tr("chat.ph"))
        self.chat_in.configure(fg=C.TEXT3)

        def _chat_focus(_e=None):
            if self._chat_ph:
                self._chat_ph = False
                self.chat_in.delete("1.0", "end")
                self.chat_in.configure(fg=C.TEXT)

        def _chat_blur(_e=None):
            if not self.chat_in.get("1.0", "end").strip():
                self._chat_ph = True
                self.chat_in.delete("1.0", "end")
                self.chat_in.insert("end", tr("chat.ph"))
                self.chat_in.configure(fg=C.TEXT3)

        self.chat_in.bind("<FocusIn>", _chat_focus)
        self.chat_in.bind("<FocusOut>", _chat_blur)
        self._chat_focus = _chat_focus
        self._chat_blur = _chat_blur

        # 附件清单单独一行，只在真有附件时才占高（空时 pack_forget）——
        # 永远占位会在空态多出一条横线，看着像少了一块内容。
        self.att = tk.Frame(foot, bg=C.BG)
        self.attach_lbl = tk.Label(self.att, text="", bg=C.BG, fg=C.TEXT2, font=F(12), anchor="w")
        self.attach_lbl.pack(side="left", fill="x", expand=True)

        # 状态行钉在最底（一行 12 号字，空时不占高）
        self.chat_stat = tk.Label(foot, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w")
        self.chat_stat.pack(fill="x", pady=(P(4), 0))

    def chat_toggle_params(self):
        if self.params_frame.winfo_ismapped():
            self.params_frame.pack_forget()
            self.b_params.set_text(tr("chat.params"))
        else:
            # before=self.chat_wrap：抽屉插在记录区**上方**（记录区是 side="top"，
            # 排在它之前的兄弟会出现在它上面）。不能省 —— 省了会插到 foot 下面去。
            self.params_frame.pack(fill="x", pady=(0, P(G.S2)), before=self.chat_wrap)
            self.b_params.set_text(tr("chat.paramsClose"))

    def chat_export(self):
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(defaultextension=".md",
                                        filetypes=[("Markdown", "*.md")],
                                        initialfile="basalt-chat.md")
        if not p:
            return
        try:
            lines = ["# " + tr("chat.exportTitle"), ""]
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
            (tr("dlg.textImage"), "*.txt *.md *.py *.json *.csv *.log *.png *.jpg *.jpeg *.gif *.webp"),
            (tr("dlg.allFiles"), "*.*")])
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
        names = " · ".join(a["name"] for a in self.chat_attach)
        self.attach_lbl.configure(text=names)
        # 「清空附件」跟着有没有附件一起启用/禁用，否则它一直亮着却点了没反应
        if hasattr(self, "b_clearAtt"):
            try:
                self.b_clearAtt.set_enabled(bool(names))
            except Exception:
                pass
        # 没有附件时把整行收起来：常驻空行会在输入框下方多出一条横白，
        # 看着像"这里本该有内容却没加载出来"。
        try:
            if names:
                self.att.pack(fill="x", pady=(P(G.S2), 0))
            else:
                self.att.pack_forget()
        except Exception:
            pass

    def _chat_content(self, text):
        """把文本与附件合成 OpenAI 的 content（纯文本或 content 数组）。"""
        if not self.chat_attach:
            return text
        parts = []
        extra = ""
        for a in self.chat_attach:
            if a["kind"] == "text":
                extra += tr("chat.attachBlock", n=a["name"], t=a["text"])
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
        # 占位语不是用户输入，不能当消息发出去。
        # 输入框里的 "输入消息，Ctrl+Enter 发送" 只是提示，用户点「发送」
        # 时若没打字，这一整句会被当成 prompt 送给模型 —— 模型会一本正经地
        # 回答"我该怎么发送消息"，看起来像答非所问。
        if getattr(self, "_chat_ph", False):
            return
        text = self.chat_in.get("1.0", "end").strip()
        if not text and not self.chat_attach:
            return
        # 没加载模型：直接说明该去哪一步，不发请求
        if not self._chat_has_model():
            self._chat_append("err", tr("chat.noModel") + "\n\n")
            return
        if not text:
            text = tr("chat.attachOnly")
        content = self._chat_content(text)
        self.chat_in.delete("1.0", "end")
        # 发完把占位语放回去（输入框又空了，它该重新提示能输入什么）。
        # 不能只删不填：删完之后框里一片白，与第一次进来时的样子不一致。
        self._chat_ph = True
        self.chat_in.insert("end", tr("chat.ph"))
        self.chat_in.configure(fg=C.TEXT3)
        self._chat_append("u", tr("chat.you") + "\n")
        self._chat_append("a", text + (tr("chat.attachCount", n=len(self.chat_attach))
                                      if self.chat_attach else "") + "\n\n")
        self._chat_append("u", tr("chat.model") + "\n")
        self.chat_attach = []
        self._chat_attach_label()
        self.chat_busy = True
        self.chat_abort.clear()
        self.b_send.set_enabled(False)
        if hasattr(self, "b_stop"):
            self.b_stop.set_enabled(True)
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
                    self._ui(self._chat_append, "err", "\n" + tr("chat.stop"))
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
                            self._ui(self._chat_append, "err",
                                            tr("chat.toolErr", e=e) + "\n")
                    msgs.append({"role": "tool", "tool_call_id": c.get("id"), "content": out})
                rounds += 1
                if rounds >= SALTY_MAX_ROUNDS:
                    self._ui(self._chat_append, "dim", "\n" + tr("chat.budget") + "\n")
                    msgs.append({"role": "user", "content": SALTY_LAST_ROUND})
        except Exception as e:
            self._ui(self._chat_append, "err", tr("chat.failed", e=e) + "\n")
        finally:
            meta = ""
            if usage:
                meta = f"\n\n[{usage.get('prompt_tokens','?')} in / {usage.get('completion_tokens','?')} out]"
            self._ui(self._chat_append, "meta", meta + "\n")
            if usage:
                rate = usage.get("completion_tokens", 0) / max(time.time() - t0, 1e-6)
                self._ui(lambda: self.chat_stat.configure(
                    text=tr("chat.stat", rate=num(rate, 1), n=usage.get("completion_tokens", 0),
                            ttft=num((ttft or 0) * 1000, 0))))
            self.chat_busy = False
            self._ui(self._chat_sync_send)

            def _restore():
                # 恢复发送按钮的可用性跟着模型状态走（没有模型时保持灰）
                self._chat_sync_send()
                if hasattr(self, "b_stop"):
                    self.b_stop.set_enabled(False)
            self._ui(_restore)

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
                        self._ui(self._chat_append, "think", tr("chat.thinking"))
                        think_open = True
                    self._ui(self._chat_append, "think", rc)
                    reasoning += rc
                if dl.get("content"):
                    if ttft is None:
                        ttft = time.time() - t0
                    if think_open:
                        self._ui(self._chat_append, "think", "\n\n")
                        think_open = False
                    self._ui(self._chat_append, "a", dl["content"])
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
            self._ui(self._chat_append, "tool", tr("chat.toolState") + "\n")
            try:
                cfg = self.up.get_json("/api/salty/config", timeout=20)
            except Exception as e:
                cfg = {"error": str(e)}
            return salty_live_state(self.M, cfg, self.bench_last)
        if name == "search_docs":
            q = str(args.get("query") or "")
            self._ui(self._chat_append, "tool", tr("chat.toolSearch", q=q) + "\n")
            j = self.up.get_json("/api/docs/search?q=" + urllib.parse.quote(q), timeout=25)
            res = j.get("results") or []
            if not res:
                return "No results."
            return "\n\n".join(f"{r.get('path')}#{r.get('heading')}\n{r.get('snippet')}" for r in res[:8])
        if name == "read_doc":
            p = str(args.get("path") or "")
            sec = args.get("section")
            self._ui(self._chat_append, "tool", tr("chat.toolRead", p=p) + "\n")
            url = "/api/docs/read?path=" + urllib.parse.quote(p)
            if sec:
                url += "&section=" + urllib.parse.quote(str(sec))
            return self.up.get_json(url, timeout=25).get("content") or ""
        return f"Error: unknown tool {name}"

    # ---------- 基准页 ----------
    def _page_bench(self):
        f = self._wrap_scroll_page(self.pages["bench"], "bench")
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
            val = tk.Label(r, text=tr("bench.pending"), bg=C.CARD, fg=C.TEXT2, font=F(15), anchor="w")
            val.pack(side="left")
            self.bench_rows[fid] = val
        # 这两个标签平时是空的，但 pack 之后仍占着 pady 与行高 ——
        # 实测空状态下基准页两张卡片之间凭空多出 ~100px 空隙。
        # 改成有内容才 pack，空时彻底不占位。
        self.bench_msg = tk.Label(f, text="", bg=C.BG, fg=C.TEXT2, font=F(13), anchor="w")
        self._bench_msg_vis = False
        self.bench_last_lbl = tk.Label(f, text="", bg=C.BG, fg=C.TEXT3, font=F(12), anchor="w",
                                       justify="left")
        self._bench_last_vis = False

        # 四项说明卡片。原来这里往下就是 380px 纯背景 —— 窗口再大也不会长东西。
        # 放"每项测什么"是这一页唯一还缺的信息：跑之前用户得知道这四个名字
        # 分别对应什么，跑完才知道该看哪个数。
        what = RCard(f)
        what.pack(fill="x", pady=(P(G.S3), 0))
        self.bench_what_card = what       # 上面两行状态标签插在它之前
        tk.Label(what.inner, text=tr("bench.what"), bg=C.CARD, fg=C.TEXT, font=F(15, "bold"),
                 anchor="w").pack(fill="x", pady=(0, P(G.S2)))
        tk.Frame(what.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S2)))
        for i, fid in enumerate(BENCH_ORDER):
            r = tk.Frame(what.inner, bg=C.CARD)
            r.pack(fill="x", pady=(0, P(G.S2)) if i < len(BENCH_ORDER) - 1 else 0)
            tk.Label(r, text=tr("bench." + fid), bg=C.CARD, fg=C.TEXT2, font=F(13, "bold"),
                     width=20, anchor="nw").pack(side="left")
            tk.Label(r, text=tr("bench.d." + fid), bg=C.CARD, fg=C.TEXT3, font=F(12),
                     anchor="w", justify="left", wraplength=P(700)).pack(
                         side="left", fill="x", expand=True)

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
                self._ui(self._bench_draw)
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
            self._ui(self._bench_draw)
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
        self._ui(self._bench_draw)

    def _bench_draw(self):
        if not hasattr(self, "bench_rows"):
            return
        M = self.M or {}
        eng = M.get("engine") or {}
        st = M.get("hardware_static") or {}
        gpus = " + ".join((g.get("name") or "").replace("NVIDIA ", "").replace("GeForce ", "")
                          for g in (st.get("gpus") or []))
        # 用**真正加载中的那个模型**，不能用 eng.model。
        # eng.model 是配置里排第一的预设（qwen4-35b-a3b），而实际加载的可能是
        # 第二条（-abliterated）。基准页顶着"模型: Qwen4-35B-A3B"跑，
        # 结果却是 abliterated 的，测出来的数会挂到错名字上。
        _loaded = next(((m.get("id") for m in (M.get("models") or [])
                         if (m.get("status") or {}).get("value") == "loaded")), None)
        self.bench_info.configure(
            text=f"{tr('bench.model')}: "
                 f"{model_display(_loaded or eng.get('model')) or '–'}"
                 f"      {tr('bench.gpu')}: {gpus or '–'}")
        b = self.bench
        active = bool(b and b.get("active"))
        self.bench_btn.set_text(tr("bench.cancel") if active else
                                (tr("bench.again") if self.bench_last else tr("bench.run")))
        # 没加载模型时「运行」按钮置灰：点下去只会弹一句"没有已加载的模型"，
        # 灰掉比让人白点一次更清楚（有模型加载中时不灰，允许排队）。
        _any_model = bool((M.get("engine") or {}).get("model")) or any(
            (x.get("status") or {}).get("value") == "loaded" for x in (M.get("models") or []))
        try:
            self.bench_btn.set_enabled(active or _any_model)
        except Exception:
            pass
        if b:
            for fid in BENCH_ORDER:
                s = b["rows"].get(fid) or {"state": "pending"}
                lbl = self.bench_rows[fid]
                if s["state"] == "running":
                    lbl.configure(text=f"{time.time() - s['t0']:.1f} s", fg=C.BLUE_T)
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
            self._bench_set_msg(b.get("msg") or (tr("bench.measuring") if active else ""))
        else:
            for fid in BENCH_ORDER:
                self.bench_rows[fid].configure(text=tr("bench.pending"), fg=C.TEXT2)
            self._bench_set_msg(tr("bench.noModel") if not eng.get("model") else "")
        if self.bench_last:
            last = self.bench_last
            parts = [f"{tr('bench.' + k)} {num(v.get('tps'), 0 if k == 'prefill' else 1)} tok/s"
                     for k, v in (last.get("rows") or {}).items()]
            txt = (tr("bench.last", t=time.strftime("%Y-%m-%d %H:%M",
                                                    time.localtime(last.get("at", 0))))
                   + "\n" + " · ".join(parts))
            if any((v or {}).get("est") for v in (last.get("rows") or {}).values()):
                txt += "\n" + tr("bench.est")
            self.bench_last_lbl.configure(text=txt)
            if not self._bench_last_vis:
                self.bench_last_lbl.pack(fill="x", pady=(P(G.S2), 0),
                                         before=self.bench_what_card)
                self._bench_last_vis = True
        else:
            self.bench_last_lbl.configure(text="")
            if self._bench_last_vis:
                self.bench_last_lbl.pack_forget()
                self._bench_last_vis = False

    def _bench_set_msg(self, text):
        """状态行有内容才占位。空字符串时连 pady 一起收起来。"""
        self.bench_msg.configure(text=text or "")
        if text and not self._bench_msg_vis:
            self.bench_msg.pack(fill="x", pady=(P(G.S3), 0), before=self.bench_what_card)
            self._bench_msg_vis = True
        elif not text and self._bench_msg_vis:
            self.bench_msg.pack_forget()
            self._bench_msg_vis = False

    # ---------- 文档页 ----------
    def _page_docs(self):
        f = self._wrap_scroll_page(self.pages["docs"], "docs")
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
        # 左栏宽度必须**显式钉住**：pack(side="left", fill="y") 不含横向拉伸，
        # 卡片会按内部 Treeview 的请求宽度走，而 Treeview 的列宽又是固定值，
        # 两者一凑，表格右侧就留出一条对不齐的空白（截图里表头框只到 587、
        # 卡片却到 600）。给卡片固定宽度，再让表格 fill="both" 铺满内腔。
        # 不关 grid/pack 传播 —— 关了内部 Treeview 会塌成 1px。
        left.configure(width=P(460), height=P(420))
        left.pack(side="left", fill="y")
        left.grid_propagate(False)
        # 左侧列表：文档路径 + 命中章节。
        # 宽度要按**最长的真实路径**给。实测 docs/architecture/adding-a-model.md
        # 这类路径在 13 号字下需要 ~245px，原来只给 210，右边界把文件名切成
        # "docs/architecture/adding-›"，一串文档看起来一模一样，选都不知道选哪个。
        # 注意：只把列宽改大没用 —— 卡片宽度是由 pack 的 fill 决定的，
        # fill="y" 不含横向，卡片按内容宽度走，多出来的空间给不到这一列。
        # 所以路径列给足 340，并让卡片有一个不小于它的小宽度。
        # 左侧列表：只有"文档路径"一列。
        # 原来这里有第二列"命中章节"，但**全文浏览时它全是空值** —— 表格右侧
        # 于是出现一长条只有表头、没有内容的空白列（截图里那个像坏掉的白框），
        # 同时那一列还白占了 210px，把路径挤窄到必须横向滚动。
        # 只有"搜索结果"才需要章节列，所以两列改为**按需切换**（见 _docs_fill）。
        self.docs_tv = ttk.Treeview(left.inner, columns=("doc",), show="headings", height=16)
        self.docs_tv.heading("doc", text=tr("docs.th.doc"), anchor="w")
        # 列宽给 400（比内腔 428 逻辑宽小），stretch=True 会把它撑到刚好等于
        # 表格可见宽度。原来给 430 比可见宽度大 18px，表头框右边框被裁在纵向
        # 滚动条底下 —— 截图里「文档」那一格的右竖线是断的，看着像没画完。
        self.docs_tv.column("doc", width=P(400), anchor="w", stretch=True)
        self._stripe(self.docs_tv)
        # 文档路径最长会到 docs/architecture/platform-code-navigation.md 这种，
        # 任何固定列宽都放不下 —— 加宽只会把右侧正文挤窄。
        # 给表格配横、纵两条滚动条：路径完整可读，正文宽度不受影响。
        # pack 顺序很关键：先装右侧纵向条，再装底部横向条，最后表格填剩余区域，
        # 否则表格会把滚动条挤出去。
        # 路径列按可用宽度自适应拉伸，因此**不需要横向滚动条**。
        # 之前配了横条，实际从未需要过（列宽 400 已能放下最长路径），
        # 却白占 15px 高度，还在表格下方露出一条空轨 —— 看着像"内容被截了"。
        self._auto_bars(self.docs_tv, left.inner)
        self.docs_tv.bind("<<TreeviewSelect>>", self._docs_select)

        right = RCard(body)
        right.pack(side="left", fill="both", expand=True, padx=(P(G.S3), 0))
        self.docs_text_widget = tk.Text(right.inner, bg=C.CARD, fg=C.TEXT, font=F(13), relief="flat",
                                        # wrap="word"，不是 "char"。
                                        # 一度以为"被切断"是 word 不折长串导致的，改成 char ——
                                        # 实测（_wrap_probe.py，dlineinfo 读真实显示行）char 确实
                                        # 不再越界，但代价是把词从中间劈开：Qwen3.8-27B/QUASAR-NVFP4
                                        # 断成 "Qwen3.8-27B"+"QUASAR-NVFP4"，Hugging Face 断成
                                        # "Hugging Face"+"uilt"，Tencent's 断成 "Tencent'"+"s"。
                                        # word 模式下 Tk 只在"单个词本身就超过整行宽"时才切它，
                                        # 那是所有方案里最不难看的一种；实测六行右缘 502/403/514/
                                        # 490/500/484px，都落在 520px 内，没有真的丢字。
                                        height=10, padx=P(4), pady=P(4), wrap="word",
                                        state="disabled", spacing3=P(4))
        self._auto_bars(self.docs_text_widget, right.inner)
        if not self.docs_text:
            self.docs_text_widget.configure(state="normal")
            self.docs_text_widget.insert("end", tr("docs.loading"))
            self.docs_text_widget.configure(state="disabled")
        self.root.after(300, self.docs_default)
        # 扫描在 UI 线程里同步做（不慢），如果引擎根目录恰好很慢，先让这一帧
        # 把"正在读取"画出来，用户至少知道程序在干活。

    def docs_default(self):
        """进页面先摆出文档首页与目录，别让用户对着一片空白猜该输什么。

        引擎只提供 /api/docs/search 与 /api/docs/read，search 在 q 为空时
        直接 400，没有"列出全部"的接口 —— 所以目录从引擎自带的 docs/ 目录
        本地枚举（与 serve/docs_api.py 一致：跳过 community/img/assets）。
        """
        if self.docs_default_done:
            return
        self.docs_default_done = True
        # 目录遍历是纯 isdir/walk，很快；但取首页正文要走一次本地 HTTP。
        # 原来整段都在主线程里跑，引擎没启动时那一次 GET 会一直等到连不上
        # 为止（实测 6 秒），期间整个界面是死的 —— 首次打开窗口"等一会儿
        # 才能点"就是这个原因。现在只把本地遍历放主线程，取正文丢给后台。
        items = []
        self.docs_loading = True
        try:
            items = self._docs_scan_local()
        except Exception:
            items = []
        finally:
            self.docs_loading = False
        self._docs_default_done(items, "")

        def fetch():
            text = ""
            for cand in ("models/index.md", "README.md", "index.md"):
                try:
                    text = self.up.get_json(
                        "/api/docs/read?path=" + urllib.parse.quote(cand),
                        timeout=8).get("content") or ""
                    if text:
                        break
                except Exception:
                    continue
            if text:
                self._ui(lambda: self._docs_default_done(items, text))

        threading.Thread(target=fetch, daemon=True).start()

    def _docs_default_run(self):
        """保留给后台调用（如定时刷新）；内部同样全程兜住。"""
        items, text = [], ""
        try:
            items, text = self._docs_default_scan()
        except Exception:
            items, text = [], ""
        try:
            self._ui(lambda: self._docs_default_done(items, text))
        except Exception:
            pass          # 退出过程中 root 已销毁，属正常

    def _docs_default_scan(self):
        """完整扫描：本地目录 + 首页正文。后台线程专用。"""
        items = self._docs_scan_local()
        text = ""
        for cand in ("models/index.md", "README.md", "index.md"):
            if text:
                break
            try:
                text = self.up.get_json(
                    "/api/docs/read?path=" + urllib.parse.quote(cand),
                    timeout=20).get("content") or ""
                if items and not any(x["path"] == cand for x in items):
                    items.insert(0, {"path": cand, "heading": ""})
            except Exception:
                continue
        return items, text

    def _docs_scan_local(self):
        """只遍历本地磁盘上的 .md，不发任何网络请求。返回条目列表。"""
        items = []
        root = self.eng_engine_root()
        if root:
            skip = {"community", "img", "assets"}
            for dirpath, dirs, files in os.walk(root):
                # .venv / site-packages 里躺着 numpy、pip 自带的几百个 .md，
                # 不剪掉就会把引擎文档冲得看不见。
                dirs[:] = [d for d in dirs
                           if d.lower() not in (".venv", "venv", "node_modules",
                                                "site-packages", "__pycache__", ".git")]
                for fn in sorted(files):
                    if not fn.endswith(".md"):
                        continue
                    rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
                    if rel.split("/")[0] in skip and "/" in rel:
                        continue
                    items.append({"path": rel, "heading": ""})
            # 引擎自己的文档（models/、configuration/、docs/…）排前面，
            # 其次是根目录的 README，其余按路径排。
            items.sort(key=lambda x: (0 if x["path"] in ("models/index.md", "README.md") else
                                      (1 if "/" in x["path"] else 2), x["path"]))
            # docs/changelog/*.md 有几十个版本号文件，列表第一屏全是版本号，
            # 真正要查的 models/、configuration/ 被挤到下面看不见。折叠掉。
            logs = [x for x in items if re.match(r"docs/changelog/", x["path"])]
            if len(logs) > 3:
                keep = [x for x in items if x not in logs]
                items = keep + [{"path": x["path"], "heading": "", "dim": True} for x in logs]
        return items

    def _ui(self, fn, *a, **kw):
        """从后台线程把一次界面更新交回 UI 线程。

        直接 `self.root.after(0, ...)` 在某些时序下会抛
        `RuntimeError: main thread is not in main loop`
        （tkinter 往 Tcl 注册命令时需要主线程在 loop 里，注册竞争就会中招）。
        打包成 exe 后这个异常只进 stderr，界面就永远等不到结果。
        这里改成"入队 + 主线程定时抽取"：入队是纯 Python 操作，绝不会失败。
        """
        self._uiq.put((fn, a, kw))

    def _drain_ui(self, _from_timer=True):
        """主线程每帧抽一次队列（启动时挂一次，自己排下一帧）。

        _pump 之前每 250ms 也会调一次它 —— 那样会重复挂出多条 after 链。
        现在只在启动时排一次；另外 _pump 每次顺手检查「距离下次排程超过
        7.5s」就补挂一次：窗口失焦后 after 回调被降频得很厉害时，链可能
        断在路上，这里能把它拉回来。
        """
        try:
            for _ in range(_DRAIN_BATCH):
                try:
                    fn, a, kw = self._uiq.get_nowait()
                except Exception:
                    break
                try:
                    fn(*a, **kw)
                except Exception:
                    pass          # 单个回调出错不能影响后续队列
        finally:
            try:
                gap = 16 if not self._uiq.empty() else 120
                self.root.after(gap, self._drain_ui)
                self._drain_due = time.time() + gap / 1000.0
            except Exception:
                self._drain_due = 0.0

    def _docs_default_done(self, items, text):
        # 文档页还没建过（用户没进过这一页）时，树和正文框都不存在。
        # 这时候直接放弃 —— 等真正进入文档页时 docs_default() 会重跑。
        if not getattr(self, "docs_tv", None) or not getattr(self, "docs_text_widget", None):
            self.docs_default_done = False
            return
        if items and not self.docs_results:
            self.docs_results = items
            self._docs_fill()
            self.docs_stat.configure(text=tr("docs.toc", n=len(items)))
        if text and not self.docs_text:
            self._docs_show(text)
        elif not text and not self.docs_text:
            self._docs_show(tr("docs.pick"))

    def docs_search(self):
        q = self.docs_in.entry.get().strip()
        if not q or q == tr("docs.placeholder"):
            return
        self.docs_stat.configure(text="…")
        threading.Thread(target=self._docs_run, args=(q,), daemon=True).start()

    def _docs_run(self, q):
        try:
            j = self.up.get_json("/api/docs/search?q=" + urllib.parse.quote(q), timeout=25)
            self._ui(lambda: self._docs_set(j.get("results") or []))
        except Exception as e:
            self._ui(lambda: self.docs_stat.configure(text=tr("docs.failed", e=e)))

    def _docs_set(self, res):
        self.docs_results = res
        self._docs_fill()
        self.docs_stat.configure(text=tr("docs.results", n=len(res)) if res else tr("docs.none"))

    def _docs_fill(self):
        for i in self.docs_tv.get_children():
            self.docs_tv.delete(i)
        # 「章节」列只有在**搜索命中**时才有值；目录浏览时整列为空，却仍占着
        # 210px，把真正要看的路径列挤窄到必须横向滚动，还会在表格右侧留下
        # 一条只有表头、没有内容的空白列（看着像坏掉的白框）。
        # 因此这一列**按需创建**：有 heading 才临时加进来，没有就干脆不存在。
        has_head = any((r.get("heading") or "").strip() for r in self.docs_results)
        cols = ("doc", "head") if has_head else ("doc",)
        if tuple(self.docs_tv["columns"]) != cols:
            self.docs_tv.configure(columns=cols, displaycolumns=cols)
            self.docs_tv.heading("doc", text=tr("docs.th.doc"), anchor="w")
            self.docs_tv.column("doc", width=P(430 if not has_head else 340),
                                anchor="w", stretch=True)
            if has_head:
                self.docs_tv.heading("head", text=tr("docs.th.head"), anchor="w")
                self.docs_tv.column("head", width=P(210), anchor="w", stretch=True)
        for k, r in enumerate(self.docs_results):
            vals = ((r.get("path"), r.get("heading")) if has_head
                    else (r.get("path"),))
            self.docs_tv.insert("", "end", iid=str(k), values=vals)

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
        self._ui(lambda: self._docs_show(text))

    # Markdown 轻量渲染用的 tag。文档是引擎自带的 .md，原样贴进 Text 会把
    # `# Models`、`| Qwen3.8 | ... |`、反引号一起露出来 —— 用户看到的是一坨
    # 源码而不是文档。这里只用 Text 自带的 tag 做最小渲染：
    #   # ~ ###      标题        变大 + 加重
    #   ``` 围栏      代码块      等宽 + 浅底
    #   `行内`        行内代码    等宽
    #   | a | b |     表格        等宽 + 灰，占位对齐而不是真的画格子
    #   - + * 列表    列表        保留（原文缩进已经够读）
    # 不做 HTML/富文本：过度渲染反而让"这是什么文件"变得看不出来。
    _MD_FENCE = re.compile(r"^\s*```")
    _MD_HEAD = re.compile(r"^(#{1,6})\s+(.*)$")
    _MD_TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
    _MD_INLINE = re.compile(r"`([^`]+)`")
    # [文字](链接)：渲染成"文字"，链接本身不显示。
    # 实测原文里有 [Hugging Face](https://huggingface.co/jesdga/...) 这种，
    # 不处理的话整段 URL 直接把行撑爆并换行切断，读起来是
    #   [Hugging
    #   Face](https://huggingface.co/...)
    # 比不渲染还糟。
    _MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
    # 列表项：行首缩进 + (- + *) 或 1. / 1) 加一个空格。
    # 列表项是独立的块，不能和相邻正文拼成一段 —— 拼接会把两条 bullet
    # 粘成一句话（"- 甲乙 - 丙丁"），比原样保留还糟。
    _MD_LIST = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")

    def _docs_render(self, w, text):
        """把 markdown 文本按块写进 Text widget（w 已处于 normal 态）。"""
        # 宽表表头缓存：每次渲染前清掉，否则切换文档后会把上一份的列名
        # 带过来，把新文档的表格按错误的列数拆分。
        self._md_tbl_hdr = None
        w.tag_configure("h1", font=F(20, "bold"), spacing1=P(10), spacing3=P(6))
        w.tag_configure("h2", font=F(17, "bold"), spacing1=P(9), spacing3=P(5))
        w.tag_configure("h3", font=F(15, "bold"), spacing1=P(7), spacing3=P(4))
        _codebg = C.FILL if C.CARD == "#2C2C2E" else "#F5F5F7"
        w.tag_configure("code", font=F(12, mono=True), background=_codebg)
        w.tag_configure("pre", font=F(12, mono=True), background=_codebg,
                        lmargin1=P(10), lmargin2=P(10))
        w.tag_configure("dim", foreground=C.TEXT3)
        w.tag_configure("tbl", font=F(12, mono=True), foreground=C.TEXT2)

        # 正文段落先攒着，遇到块的边界再一次性输出。
        # 引擎自带的 .md 里有大量**句子中间硬换行**（源文件按 80 列排版，
        # 例如 "…reads the architecture from the\nfile and picks the chat
        # format…"）。原样保留的话，短行参差不齐，读者会以为文档本身断句了。
        # Markdown 语义上单个换行只是软换行，同一个段落要拼回一行再交给
        # Text 的 wrap 去折 —— 这样折出来的行是满的，右缘也对齐。
        para = []

        def flush_para():
            """把攒下的正文段落输出：拼成一行 + 行内代码着色。"""
            if not para:
                return
            joined = " ".join(x.strip() for x in para if x.strip())
            para.clear()
            if not joined:
                return
            # 先处理链接（否则链接里的目标会被行内代码规则误伤）
            joined = self._MD_LINK.sub(r"\1", joined)
            pos = 0
            for im in self._MD_INLINE.finditer(joined):
                if im.start() > pos:
                    w.insert("end", joined[pos:im.start()])
                w.insert("end", im.group(1), "code")
                pos = im.end()
            w.insert("end", joined[pos:] + "\n")

        in_fence = False
        for line in text.split("\n"):
            if self._MD_FENCE.match(line):
                flush_para()
                in_fence = not in_fence
                continue                       # 围栏本身不显示
            if in_fence:
                # 代码块里的换行是有意义的，绝不能拼
                w.insert("end", line + "\n", "pre")
                continue
            if self._MD_TABLE_SEP.match(line):
                flush_para()
                continue                       # |---|---| 分隔行没有信息量
            m = self._MD_HEAD.match(line)
            if m:
                flush_para()
                lvl = min(len(m.group(1)), 3)
                w.insert("end", m.group(2) + "\n", "h%d" % lvl)
                continue
            if line.lstrip().startswith("|"):
                flush_para()
                # 表格行：把 | 收成两个空格，读起来是一张对齐的表，而不是一堵竖线。
                # 单元格里的行内代码反引号必须先去掉：这一段走的是纯文本
                # insert，不过 _MD_INLINE，反引号会原样留在界面上，
                # 看上去像"渲染没做完"（实测 'qwen4exp' 就是这么来的）。
                cells = [self._MD_INLINE.sub(r"\1", self._MD_LINK.sub(r"\1", c.strip()))
                         for c in line.strip().strip("|").split("|")]
                # 宽表必须换成"每列一行"，不能整行平铺。
                # 实测 docs/models/index.md 是一张 11 列的对比表，平铺成
                # "  ".join 之后每行三四百个字符，换行后行列关系完全丢失 ——
                # 读者看到的是一大坨模型名和参数名，根本对不上是哪个模型的。
                # 超过 5 列时改成"列名：值1 · 值2 …"竖排：每一行都能读，

                # 代价是变高，但总比读不出来强。
                if len(cells) > 5:
                    if self._md_tbl_hdr is None:
                        # 第一行是表头：列名存起来，本身也印一遍（横着读一遍
                        # 就知道这张表有哪几列）
                        self._md_tbl_hdr = cells
                        _hdr = "  ".join(c for c in cells if c)
                        if _hdr:
                            w.insert("end", _hdr + "\n", "tbl")
                        continue
                    _h = self._md_tbl_hdr
                    name = cells[0] or ""
                    vals = [c for c in cells[1:] if c]
                    w.insert("end", ((tr("md.tblName", n=name)) if name else ""), "tbl")
                    w.insert("end", " · ".join(vals) + "\n", "tbl")
                    continue
                w.insert("end", "  ".join(cells) + "\n", "tbl")
                continue
            # 空行 = 段落结束。这是唯一能让 flush 的地方：
            # 相邻两个非空正文行属于同一段，必须拼起来。
            if not line.strip():
                flush_para()
                w.insert("end", "\n")
                continue
            # 列表项（- + * 或 1.）也是独立的块，各自一行，不跟前后合并
            if self._MD_LIST.match(line):
                flush_para()
                para.append(line)
                flush_para()
                continue
            para.append(line)

        # 文档末尾没有空行时，最后一段还在缓冲区里
        flush_para()


    def _docs_show(self, text):
        self.docs_text = text
        w = self.docs_text_widget
        w.configure(state="normal")
        w.delete("1.0", "end")
        self._docs_render(w, text)
        w.configure(state="disabled")

    # ---------- 工具页 ----------
    def _page_tools(self):
        f = self.pages["tools"]
        inner = self._wrap_scroll_page(f, "tools")

        def section(title):
            box = RCard(inner)
            box.pack(fill="x", pady=(0, P(G.S3)))
            tk.Label(box.inner, text=title, bg=C.CARD, fg=C.TEXT, font=F(17, "bold"),
                     anchor="w").pack(fill="x", pady=(0, P(G.S2)))
            tk.Frame(box.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S3)))
            return box.inner

        # 分词 / 反分词
        s1 = section(tr("tools.tokenize") + " / " + tr("tools.detokenize"))
        # 两个输入框的左边缘必须同一条竖线。
        # 原来上面那个用 RCard(pad=10) 包、下面那个用 field()，
        # 内腔左边分别缩进 10px 和 1px，实测 tok_in 在 x=915、
        # detok_in 在 x=905 —— 差 10px，上下两个框看起来"不在一个表格里"。
        # 统一成：外层 RCard(pad=10) 提供一致的 10px 内缩，
        # 里面直接放控件，两边都不用再叠一层。
        tok_box = RCard(s1, pad=10, fill=C.CARD, radius=8, outline=C.SEP2)
        tok_box.pack(fill="x", pady=(0, P(G.S2)))
        self.tok_in = tk.Text(tok_box.inner, height=3, bg=C.CARD, fg=C.TEXT, font=F(13),
                              relief="flat", padx=0, pady=0, wrap="word")
        self.tok_in.pack(fill="both", expand=True)
        self.tok_in.insert("end", tr("tools.tokHint"))
        # 提示语当正文写在输入框里，就会出现"这段字到底是内容还是提示"的问题：
        # 输入时得先自己删掉。改成占位符语义，获得焦点即清空、空着失焦再填回。
        self._tok_ph = True

        def tok_in(_e=None):
            if self._tok_ph:
                self._tok_ph = False
                self.tok_in.delete("1.0", "end")
                self.tok_in.configure(fg=C.TEXT)

        def tok_out(_e=None):
            if not self.tok_in.get("1.0", "end").strip():
                self._tok_ph = True
                self.tok_in.delete("1.0", "end")
                self.tok_in.insert("end", tr("tools.tokHint"))
                self.tok_in.configure(fg=C.TEXT3)

        self.tok_in.bind("<FocusIn>", tok_in)
        self.tok_in.bind("<FocusOut>", tok_out)
        self.tok_in.configure(fg=C.TEXT3)
        # 两行的排法统一为：输入框占满一行，**按钮在输入框下方靠左**，
        # 输出结果在按钮右侧。这样「分词」「反分词」两个按钮落在同一条竖线上，
        # 一对互逆操作在同一个位置，不用来回找。
        # 之前「分词」在输入框上方、「反分词」在输入框右边，两种布局混用。
        row = tk.Frame(s1, bg=C.CARD)
        row.pack(fill="x")
        # 「分词」与「反分词」是一对互逆操作，视觉权重必须一致。
        # 原来前者 primary（蓝底白字）、后者 secondary（灰底黑字），
        # 同一件事的两个方向被画成了"主操作 + 次要操作"——用户会以为
        # 只有蓝色那个值得点。实测宽度也跟着不一致：64px vs 82px。
        # 两个都用 secondary：这一页没有唯一的主操作（还有端点查看、
        # 引擎操作两组），不该在第一步就立一个蓝色焦点。
        self.btn(row, tr("tools.tokenize"), self.tools_tokenize).pack(side="left")
        self.tok_out = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT2, font=F(12, mono=True),
                                anchor="w", justify="left", wraplength=P(620))
        self.tok_out.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)
        row2 = tk.Frame(s1, bg=C.CARD)
        row2.pack(fill="x", pady=(P(G.S2), 0))
        # 外面套一层与 tok_box 相同的 10px 内缩壳，两个输入框的左边缘才会对齐。
        # field() 自己带 1px 描边内缩，若直接放进 s1（无内缩），
        # 它会比 tok_box 里的 Text 靠左 10px。
        _fbox = RCard(row2, pad=10, fill=C.CARD, radius=8, outline=C.SEP2)
        _fbox.pack(fill="x")
        # 不传 width：field(width=) 内部是 grid + grid_propagate(False) 的固定尺寸盒，
        # 外面再 pack(fill="x") 两者会打架（固定宽 vs 拉伸）。
        # 这里要的是"随卡片宽度自适应"，所以交给 pack 决定宽度。
        self.detok_in = self.field(_fbox.inner, placeholder=tr("tools.detokHint"))
        self.detok_in.pack(fill="x")
        row3 = tk.Frame(s1, bg=C.CARD)
        row3.pack(fill="x")
        self.btn(row3, tr("tools.detokenize"), self.tools_detokenize).pack(side="left")
        self.detok_out = tk.Label(row3, text="", bg=C.CARD, fg=C.TEXT2, font=F(13), anchor="w",
                                  justify="left", wraplength=P(620))
        self.detok_out.pack(side="left", padx=(P(G.S3), 0), fill="x", expand=True)

        # 端点查看
        s2 = section(tr("tools.endpoints"))
        row = tk.Frame(s2, bg=C.CARD)
        row.pack(fill="x")
        for p in ("/props", "/health", "/metrics", "/v1/models", "/api/salty/config"):
            self.btn(row, p, lambda path=p: self.tools_get(path)).pack(side="left", padx=(0, P(G.S2)))
        out_box = RCard(s2, pad=10, fill=C.CARD, radius=8, outline=C.SEP2)
        out_box.pack(fill="x", pady=(P(G.S3), 0))
        # 初始高度只放得下一行提示语。原来固定 height=9（约 200px），
        # 没点过任何端点时就是一个大空框，把整页往下顶，看起来像"多了一块留白"。
        # 有内容时再按行数长到 9 行，并允许滚动。
        self.tool_text = tk.Text(out_box.inner, height=1, bg=C.CARD, fg=C.TEXT,
                                 font=F(12, mono=True), relief="flat", padx=0, pady=0,
                                 # 提示语是两行，若沿用默认行距，两行小字会紧贴成
                                 # 一坨；给一点段后距让两行读得开，同时保持它比
                                 # JSON 正文（行距 0）松、看就知道这是说明不是数据。
                                 spacing3=P(3),
                                 wrap="none", state="disabled")
        self.tool_text.pack(fill="both", expand=True)
        # 一进来就是个空框，谁都不知道该干什么 —— 先放一句提示。
        # 高度按提示的行数给：固定 height=1 装两行时下半行会被裁掉一半，
        # 看着像"行距不对"。有内容时 tools_show 会按实际行数重设高度。
        self.tool_text.configure(state="normal")
        self.tool_text.insert("end", tr("tools.endpointHint"))
        _hint_lines = tr("tools.endpointHint").count("\n") + 1
        self.tool_text.configure(height=_hint_lines, state="disabled")

        # 引擎操作
        s3 = section(tr("tools.engine"))
        row = tk.Frame(s3, bg=C.CARD)
        row.pack(fill="x")
        self.btn(row, tr("tools.wake"), self.tools_wake).pack(side="left", padx=(0, P(G.S2)))
        self.btn(row, tr("tools.resetTotals"), self.tools_reset, "danger").pack(side="left")
        tk.Label(row, text=tr("tools.wakeHint"), bg=C.CARD, fg=C.TEXT3, font=F(12),
                 anchor="w").pack(side="left", padx=(P(G.S3), 0))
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
        # 定价只在引擎连上时才拿得到（M.totals）；直连时四个框是空的，
        # 不写一句说明会让人以为"填不了 / 坏了"。
        tk.Label(s4, text=tr("tools.pricingNote"), bg=C.CARD, fg=C.TEXT3, font=F(12),
                 anchor="w", justify="left", wraplength=P(820)).pack(
            fill="x", pady=(P(G.S2), 0))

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
            f"version={APP_VERSION}",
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
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
        except Exception:
            pass
        path = os.path.join(DATA_DIR, "basalt-diagnostics.txt")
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
            tk.Label(r, text=model_display(m.get("id")) or "?", bg=C.CARD, fg=C.TEXT, font=F(14, "bold"),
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
        # 高度跟着内容走：1~9 行之间自适应。空内容（或只有一句提示）保持 1 行，
        # 有数据时最多长到 9 行，超出交给滚动条。
        n = text.count("\n") + 1
        self.tool_text.configure(height=max(1, min(9, n)))

    def tools_get(self, path):
        def run():
            try:
                j = self.up.get_json(path, timeout=25)
                text = json.dumps(j, ensure_ascii=False, indent=1)
            except Exception as e:
                text = tr("tools.failed", e=e)
            self._ui(lambda: self._tool_set(f"GET {path}\n\n{text}"))
        threading.Thread(target=run, daemon=True).start()

    def tools_tokenize(self):
        text = self.tok_in.get("1.0", "end").strip()
        # 占位符状态下点按钮不给结果也就算了，容易让人以为坏了 —— 明说一句
        if not text or getattr(self, "_tok_ph", False) or text == tr("tools.tokHint"):
            self.tok_out.configure(text=tr("tools.needText"), fg=C.TEXT2)
            return

        def run():
            try:
                j = self.up.post_json("/tokenize", {"content": text}, timeout=30)
                toks = j.get("tokens") or []
                out = f"{len(toks)} tokens: " + " ".join(str(t) for t in toks[:400])
            except Exception as e:
                out = tr("tools.failed", e=e)
            self._ui(lambda: self.tok_out.configure(text=out))
        threading.Thread(target=run, daemon=True).start()

    def tools_detokenize(self):
        raw = self.detok_in.entry.get().strip()
        if not raw or raw == tr("tools.detokHint"):
            self.detok_out.configure(text=tr("tools.needText"), fg=C.TEXT2)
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
            self._ui(lambda: self.detok_out.configure(text=out))
        threading.Thread(target=run, daemon=True).start()

    def tools_wake(self):
        # 没加载模型时 /wake 没意义（引擎会报错）→ 先提示该做什么
        if not self._chat_has_model():
            self.tool_msg.configure(text=tr("chat.noModel"), fg=C.ORANGE_T)
            return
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
            self._ui(lambda: self.tool_msg.configure(text=msg))
        threading.Thread(target=run, daemon=True).start()

    # ---------- 后台读取 ----------
    def _state_reader(self):
        while not self.stop.is_set():
            # 引擎没在跑就别连。连一个关着的本地端口，Windows 上 SYN 要等
            # 1.5 s 才返回到"拒绝"，这段时间 socket 调用会拖住主线程的
            # after 队列 —— 首次打开窗口卡住几秒就是这个原因。
            if not self._eng_should_poll():
                if self.connected:
                    self.connected = False
                self._wait(1.5)
                continue
            try:
                # 把本轮用的对象固定住：用户可能在流开着的时候改了地址，
                # 循环里再读 self.up 就会把"旧引擎的帧"和"新地址"混在一起。
                up = self.up
                resp = up.stream("/api/state/stream", timeout=180)
                self._state_resp = resp
                self.connected = True
                self._ever_connected = True
                for raw in resp:
                    if self.stop.is_set():
                        break
                    if up is not self.up:
                        # 目标已经换了：这条流上的数据属于上一台引擎，丢掉，
                        # 立刻退出重连新地址。不清的话概览会挂着旧模型名，
                        # 而顶栏写着新地址 —— 实测切到远端后仍显示"就绪 · 旧模型"。
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data: "):
                        continue
                    try:
                        self.q.put(json.loads(line[6:]))
                    except json.JSONDecodeError:
                        pass
                # 流正常结束（引擎关闭了连接）也要立刻标断线，否则要等下一次
                # 连接失败才更新，中间那两秒界面还挂着旧读数。
                self.connected = False
                try:
                    resp.close()
                except Exception:
                    pass
            except Exception:
                self.connected = False
                self._wait(2.0)

    def _log_reader(self):
        last, inst = None, None
        while not self.stop.is_set():
            if not self._eng_should_poll():
                self._wait(1.5)
                continue
            try:
                up = self.up
                path = "/api/logs/stream" + ("" if last is None else
                                             f"?after={last}&instance={inst or ''}")
                resp = up.stream(path, timeout=180)
                self._log_resp = resp
                for raw in resp:
                    if self.stop.is_set():
                        break
                    if up is not self.up:
                        # 换了目标：旧引擎的日志不要混进新目标的日志页
                        last, inst = None, None
                        self.lq.put(("reset", None))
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
                try:
                    resp.close()
                except Exception:
                    pass
            except Exception:
                self._wait(2.0)

    def _watchdog(self):
        offline = not self.connected and self.M is None
        starting = self.engine_state in ("starting", "running") and not self.engine_ready_s
        # 顶栏与提示条的「离线判据」不能只看快照有没有：点了停止/重启之后
        # self.M 会被清掉，但 connected 要等状态流那边超时才落，中间这几秒
        # 如果按 offline=False 处理，提示条就会挂着上一轮的「引擎已停止」，
        # 而引擎其实正在起来。状态机处于中间态时一律按"还没有数据"处理。
        busy_state = self.engine_state in ("starting", "running", "stopping") \
            or getattr(self, "_restarting", False)
        show_off = offline or (busy_state and not self.connected)
        if offline or busy_state:
            # 引擎进程已经起来、只是权重还在加载：不要说"无法连接"，
            # 那会让用户以为启动失败。改成明确的启动进度。
            if getattr(self, "_restarting", False):
                self.stline.configure(text=tr("top.engRestarting"))
                self._dot("warn")
            elif starting:
                sec = int(time.time() - (self.engine_started_at or time.time()))
                self.stline.configure(text=tr("top.engStarting", sec=sec))
                self._dot("warn")
            elif self.engine_state == "stopping":
                self.stline.configure(text=tr("top.engStopping"))
                self._dot("warn")
            elif self.engine_stop_req.is_set() and self.local:
                # 用户亲手停的：说"已停止"并指路，而不是"无法连接 {url}"——
                # 后者读起来像出了故障，实际是他自己刚点的停止。
                self.stline.configure(text=tr("top.engStopped"))
                self._dot("gray")
            else:
                self.stline.configure(text=tr("top.unreachable", url=self.up.base))
                self._dot("err")
        self._sync_engine_btns()
        # 断线超过 3 秒就把上一轮的快照清掉：引擎被别处停掉时没人调
        # eng_stop_all，self.M 会永远留着最后一帧，概览于是一直显示
        # 「就绪 · 旧模型」+ 旧速率，而顶栏写着连不上。
        if not self.connected:
            if not getattr(self, "_off_at", 0):
                self._off_at = time.time()
            elif self.M is not None and time.time() - self._off_at > 3.0:
                self._eng_paint_offline()
        else:
            self._off_at = 0
        # 引擎页停在这一页时定时重刷。否则「引擎进程」卡片会一直停留在
        # 进页那一刻的快照：启动成功了却还写着"没有检测到引擎进程"、
        # "当前加载：没有模型"，和顶栏显示互相矛盾。
        if self.tab == "eng" and hasattr(self, "eng_proc_lbl"):
            try:
                # 加载中每 0.8 秒重刷，空闲时 2 秒。
                # 原来一律 2 秒：而 S_health 是 3 秒一轮，两者叠起来界面最多
                # 滞后 5 秒 —— 实测 percent 已经 44 了，界面还写着"尚未上报加载
                # 进度"，恰好抵消掉这次新加的进度显示。加载是这 20 秒里用户
                # 唯一盯着的东西，值得给它更快的刷新。
                hl = self.S_health or {}
                # "忙"的三种情形：健康接口说在加载、状态机在启动/停止、
                # 或进程已起但还没 ready（starting 到 running 切换极快，仅靠
                # eng_busy() 抓不到这段，恰恰是进度最该刷新的时段）。
                hot = (bool(hl.get("loading")) or self.eng_busy()
                       or (self.engine_state == "running" and not self.engine_ready_s))
                # 加载中不节流：watchdog 本来就是 1.5 秒一跳，直接每跳重画一次。
                # 留 0.8 秒的节流会让"percent 已经 17、界面还写着尚未上报"
                # 这种自相矛盾多存在一帧。这支方法只 configure 一个 Label 的
                # text，成本远小于一次页面重排。
                gap = 0.0 if hot else 2.0
                if time.time() - getattr(self, "_eng_status_at", 0) > gap:
                    self._eng_status_at = time.time()
                    self._eng_refresh_status()
            except Exception:
                pass
        # 未运行提示条：只在状态变化时 pack/unpack，避免每 1.5 秒重排屏幕。
        # 导航已从 Seg 标签栏换成侧栏，提示条插在顶栏与 shell 之间。
        # 文案也要跟着状态机走：同一条提示条在"正在重启"和"已停止"两种情形下
        # 必须说不同的话，所以记住上一次用的是哪条 key，变了就重写。
        if show_off != self.offline_shown or (show_off and self._banner_key != self._banner_want()):
            self.offline_shown = show_off
            if show_off:
                key = self._banner_want()
                self._banner_key = key
                self.offline_lbl.configure(text=tr(key))
                self.offline_bar.pack(fill="x", before=self.shell)
            else:
                self._banner_key = ""
                self.offline_bar.pack_forget()
        self.root.after(1500, self._watchdog)

    def _banner_want(self):
        """此刻提示条该说哪句话。状态机中间态优先，其次才是"用户停的/没起来"。"""
        if getattr(self, "_restarting", False):
            return "banner.restarting"
        if self.engine_state in ("starting", "running", "stopping"):
            return "banner.busy"
        if self.engine_stop_req.is_set() and self.local:
            return "banner.stopped"
        return "banner.localOff" if self.local else "banner.off"

    def _banner_sync(self):
        """立刻把提示条同步到当前状态（点击启停/重启后调用，UI 线程）。

        提示条原本只由 watchdog 每 1.5 秒刷一次，于是点「重启」后的头一秒
        里它还挂着上一轮的「引擎已停止」，与顶栏「正在重启引擎…」自相矛盾。
        状态变化的那一刻就同步，别等定时器。
        """
        if not hasattr(self, "shell") or not App._alive(getattr(self, "shell", None)):
            return
        busy = self.engine_state in ("starting", "running", "stopping") \
            or getattr(self, "_restarting", False)
        show = (not self.connected and self.M is None) or (busy and not self.connected)
        try:
            if show:
                key = self._banner_want()
                if key != self._banner_key or not self.offline_shown:
                    self._banner_key = key
                    self.offline_lbl.configure(text=tr(key))
                    self.offline_bar.pack(fill="x", before=self.shell)
                self.offline_shown = True
            elif self.offline_shown:
                self.offline_shown = False
                self._banner_key = ""
                self.offline_bar.pack_forget()
        except Exception:
            pass

    def _pump(self):
        try:
            now = time.time()
            due = getattr(self, "_drain_due", 0.0)
            if not due or now - due > 7.5:
                # 自检重挂：把到期时间先推后（防 _pump 每 250ms 重复挂）；
                # 补挂的那一条 7.5s 内会让 _drain_ui 自己续上并把时间刷新。
                self._drain_due = now + 7.5
                self.root.after(1, self._drain_ui)   # 补挂（原来那条被降频/丢了）
            self._pump_once()
        except Exception:
            # 任何一页的绘制抛错，都不能让 after(250) 的链条断掉 ——
            # 一旦断掉，整个界面就定格在断掉前的样子（曾出现"只画了顶栏、
            # 下面全空且再也不刷新"）。这里吞掉并记一笔，保证下一帧还在。
            try:
                import traceback
                self._pump_err = traceback.format_exc()[-2000:]
            except Exception:
                pass
        finally:
            self.root.after(250, self._pump)

    def _pump_once(self):
        # 页面内容随时会被重建（切版本、重扫、自检回来），滚动容器的高度必须
        # 跟着内容走 —— 否则内容被挤扁或页面底部留空白。放这里每 250ms 兜一次，
        # 只量当前页一个画布，开销可以忽略。
        try:
            self._sync_scroll_page()
        except Exception:
            pass
        try:
            if self._upd_pending_at and time.time() >= self._upd_pending_at:
                self._upd_flush_save()
        except Exception:
            pass
        got = False
        try:
            while True:
                self.M = self.q.get_nowait()
                got = True
        except queue.Empty:
            pass
        if got:
            # 模型清单 / 加载状态变化后，依赖它的按钮可用性要跟着刷新
            if self.tab == "chat":
                self._chat_sync_send()
            elif self.tab == "bench":
                self._bench_draw()
        try:
            while True:
                kind, val = self.lq.get_nowait()
                if kind == "reset":
                    self.logs = []
                elif kind == "swmsg":
                    # 切换进度消息单独走这里，不进日志列表（它不是日志）
                    self._switch_note = str(val)
                elif kind == "swdone":
                    self.switching = None
                    self._switch_done_at = time.time()
                    self._switch_done_name = str(val)
                    self._models_sig = None
                elif kind == "swfail":
                    self.switching = None
                    self._switch_fail = str(val)
                    self._switch_fail_at = time.time()
                    self._models_sig = None
                else:
                    self.logs.extend(_drop_noise(val))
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
                item = self.lbq.get_nowait()
                # lbq 现在承载两类消息：清单（旧格式直接是列表）与拉取/体检事件（带 kind 的元组）
                if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
                    kind, val = item
                    if kind == "rows":
                        self.lib_rows = val or []
                        self.lib_fetching = False
                        self.lib_at = time.time()
                        self._lib_fill()
                        self._lib_repo_fill()
                    elif kind == "rows_fail":
                        # 文档索引没读到（不是"空了"）：只清 fetching，保留已有行
                        self.lib_fetching = False
                    elif kind == "hot":
                        self._hot_done(val)
                    else:
                        self._lib_dl_ui(kind, val)
                else:
                    self.lib_rows = item
                    self.lib_fetching = False
                    self.lib_at = time.time()
                    self._lib_fill()
        except queue.Empty:
            pass
        try:
            while True:
                self.hw_live = self.hwq.get_nowait()
                if self.tab == "hw":
                    self.draw_hw()
        except queue.Empty:
            pass
        # 硬件页：后台线程还没吐新帧时，用 1.5 s 缓存补一帧本机读数（只是读缓存/调系统接口，
        # 不联网、不起子进程），保证不出现空白或只有半截数据。
        if self.tab == "hw" and not self.hw_live:
            try:
                _d = hw_sample_once()
                if _d:
                    self.hw_live = {"data": _d, "hist": hw_sample_hist(),
                                    "other": hw_sample_other_hist()}
                    self.draw_hw()
            except Exception:
                pass
        try:
            while True:
                kind, val = self.sq.get_nowait()
                if kind == "status":
                    self.S_status = None if "__error__" in val else val
                    # 拿到引擎版本后查一次上游是否有新版。只在首次拿到版本时发起，
                    # 之后靠 _ENGINE_CHECK_TTL 缓存，不会反复联网。
                    _v = (val or {}).get("version") if "__error__" not in val else None
                    if _v and _v != getattr(self, "_eng_ver_seen", None):
                        self._eng_ver_seen = _v
                        self._check_engine_update(_v)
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

        # 自动运行指定模型：连上引擎后若该模型没加载，就发一次 /v1/load。
        # 只做一次（_auto_tried），避免引擎拒绝时反复重试。
        try:
            if got and not getattr(self, "_auto_tried", False):
                mid = (self.settings.get("auto_model") or "").strip()
                if mid:
                    ms = (self.M or {}).get("models") or []
                    cur = next((m for m in ms if m.get("id") == mid), None)
                    if cur and (cur.get("status") or {}).get("value") != "loaded":
                        self._auto_tried = True
                        self._post_model("v1/load", mid)
                        self._toast(tr("set.autoModelDone").format(m=mid))
                    elif cur:
                        self._auto_tried = True
        except Exception:
            pass

        if got and not getattr(self, "_prebuilding", False):
            # 预建期间 self.tab 被临时改成了别的页，此时重画会用错的 tab 去
            # 取 draw_ov/draw_slots/draw_hw，等于白画一遍当前页。等预建结束
            # 那一帧的 force redraw 已经把该页画好了，这里跳过即可。
            self.redraw()
        elif self.engine_state in ("starting", "running", "stopping"):
            # 启动/停止期间没有状态帧进来（引擎还没接上），got 恒为 False。
            # 不在这里补一次重绘，顶栏秒表就只能等 watchdog 的 1.5 秒一跳，
            # 实测 30 秒的加载过程里只采到 2 次「0 秒」—— 用户看着像卡死。
            # draw_top 只 configure 一个 Label，成本远小于整页重排。
            self.draw_top()
        if self.switching:
            self._check_switch()
        if self.tab == "models":
            self._models_draw()
            # 切换结束后的"已切换到 X"回执也要靠这一轮轮询来收起
            if not self.switching:
                self._models_busy_paint()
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

    # ---------- 引擎进程 ----------
    def engine_argv(self):
        """把引擎启动命令拼成参数列表。这是启动器唯一的启动真相来源。

        为什么不再用 engine_cmd 指向 .bat：
          - bat 的编码/换行只要有一点不对，cmd 就会在执行前解析崩掉；
          - bat 还要自己判断 API key 从哪来，启动器设定的 key 传不进去；
          - 出了问题启动器看不到也说不清，用户只能面对一句乱码。
        直接把 exe / 配置 / venv python / api-key 拼成 argv，每一段都在启动器
        掌控内，出错也能精确报出是哪一段。

        返回 (argv, cwd, error)。error 非空表示缺关键件，argv 为 None。
        """
        exe = getattr(self, "eng_exe", "") or ""
        cfg = (getattr(self, "_cfg_override", None)
               or getattr(self, "eng_cfg_path", None)
               or (getattr(self, "settings", None) or {}).get("engine_config") or "")
        pref = str(((getattr(self, "settings", None) or {}).get("engine_dir")
                    or getattr(self, "eng_engine_dir", "") or "")).strip()
        if pref and os.path.isdir(pref):
            # 用户显式切换的版本优先：exe / venv python / 根目录全部从这一个根取。
            # 之后再按「同根覆盖 exe」时 exe 与 engine_dir 的语义就对齐了。
            pex = os.path.join(pref, "bin", "basalt.exe")
            if not os.path.isfile(pex):
                pex = os.path.join(pref, "basalt.exe")
            if os.path.isfile(pex):
                exe = pex
        if not exe:
            # exe 还没探测到（没进过引擎页）时现场探一次
            try:
                _c, _d, exe = self.eng_detect()
                self.eng_exe = exe
            except Exception:
                exe = ""
        if not exe or not os.path.isfile(exe):
            return None, None, tr("eng.errNoExe", p=(cfg or "?"))
        if not cfg or not os.path.isfile(cfg):
            return None, None, tr("eng.errNoCfg", p=(cfg or "?"))
        # 「引擎版本」卡里显式设为当前的版本优先于自动探测的「目录里最新的那个」：
        # 用户切回旧版排查问题时，_newest_engine_bin 会固执地挑新版，切换等于无效。
        # 仅当显式目录与当前配置同根、且其中确有可执行文件时才采用。
        # 配置里的 models/ 是相对 cwd 解析的，工作目录必须是配置所在目录，
        # 不能改成 exe 所在目录，否则新进程找不到模型而秒退。
        # 若显式 engine_dir 与配置同根（引擎目录里就放着 basalt_config.json），
        # 用 engine_dir 作为 cwd：与该根下 exe 的预期布局一致。
        cwd = self.engine_cwd or os.path.dirname(cfg) or None
        try:
            if pref and os.path.isdir(pref) and cfg and os.path.isfile(cfg):
                cfg_root = os.path.normcase(os.path.realpath(os.path.dirname(cfg)))
                pref_norm = os.path.normcase(os.path.realpath(pref))
                if pref_norm == cfg_root or pref_norm.startswith(cfg_root + os.sep):
                    cwd = pref
        except Exception:
            pass

        argv = [exe, "serve", "--config", cfg]
        # 缺 .venv 或 CUDA 13 cuBLAS 的版本点了启动必然立刻失败（见 toolkit.engine_probe
        # 的说明），而失败发生在引擎进程起来之后，报错埋在引擎自己的日志里。这里用几次
        # stat 提前拦住并说清缺什么 —— 不调 engine_probe，它会遍历整个目录算体积，
        # 放在每次启动前太慢。
        exe_dir = os.path.dirname(exe)
        root = os.path.dirname(exe_dir) if os.path.basename(exe_dir).lower() == "bin" else exe_dir
        miss = []
        if not (os.path.isfile(os.path.join(root, ".venv", "Scripts", "python.exe"))
                or os.path.isfile(os.path.join(root, ".venv", "bin", "python"))):
            miss.append(tr("ev.missPy"))
        if os.name == "nt" and not _tk_backend.cublas_available(root):
            miss.append(tr("ev.missCuBLAS"))
        if miss:
            return None, None, tr("ev.startBroken", v=os.path.basename(root.rstrip("\\/")),
                                  miss="、".join(miss))
        # venv python：<engine root>\.venv\Scripts\python.exe
        # 引擎的推理子进程跑在这个解释器里，缺了它会自己去找系统 python 然后缺包。
        venv_py = os.path.join(os.path.dirname(os.path.dirname(exe)),
                               ".venv", "Scripts", "python.exe")
        if not os.path.isfile(venv_py):
            venv_py = os.path.join(os.path.dirname(os.path.dirname(exe)),
                                   ".venv", "bin", "python")
        if os.path.isfile(venv_py):
            argv += ["--python", venv_py]

        api_key = getattr(getattr(self, "up", None), "key", "") or ""
        if api_key:
            argv += ["--api-key", api_key]
        return argv, cwd, ""

    def engine_alive(self):
        p = self.engine_proc
        return bool(p and p.poll() is None)

    def engine_start(self):
        if self.engine_alive():
            return
        argv, cwd, err = self.engine_argv()
        if not argv:
            self.engine_state = "failed"
            self._eng_log(err or tr("eng.noStartCmd"), "error")
            return
        self._port_pid_cache = None
        self.engine_stop_req.clear()     # 新一轮启动，清除上一轮的停止意图
        self.engine_state = "starting"
        self.engine_started_at = time.time()
        # 日志里把 api-key 遮掉：用户会把它截图发出来
        shown = " ".join(f'"{a}"' if " " in a else a for a in argv)
        shown = re.sub(r"(--api-key\s+)\S+", r"\1******", shown)
        self._eng_log(tr("eng.starting", cmd=shown))
        self.engine_last_cmd = shown
        try:
            popen_kw = dict(cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, errors="replace", bufsize=1)
            if sys.platform == "win32":
                # CREATE_NO_WINDOW(0x08000000) 而不是 DETACHED_PROCESS：
                #
                # DETACHED_PROCESS(0x8) 的问题是，控制台程序的 stdout 只要"没有有效的
                # 标准句柄"，Windows 就会给这个子进程新开一个控制台窗口 —— 也就是用户
                # 看到的那个黑框（里面滚着引擎日志）。它和"输出走管道"是冲突的：
                # 要么新开窗口，要么输出丢掉，没有第三种。
                #
                # CREATE_NO_WINDOW 给的是"有标准句柄、但没有窗口"的控制台，
                # 输出能正常进 PIPE（日志页因此有内容），屏幕上不出现黑框。
                # 同时保留 CREATE_NEW_PROCESS_GROUP，关掉启动器时引擎不跟着退出。
                popen_kw["creationflags"] = 0x00000200 | 0x08000000
            # 一律直接起 exe，不过 shell：
            #   - 没有 cmd.exe 这层，避免 bat 编码问题；
            #   - terminate/taskkill 能精确命中引擎本身。
            self.engine_proc = subprocess.Popen(argv, **popen_kw)
            self.engine_tree = False
        except Exception as e:
            self.engine_state = "failed"
            self._eng_last_err = tr("eng.startFailed", err=str(e))
            self._eng_log(tr("eng.startFailed", err=str(e)), "error")
            return
        self.engine_state = "running"
        self._eng_last_err = ""
        try:
            self._eng_start_dir = os.path.dirname(os.path.dirname(argv[0]))
        except Exception:
            self._eng_start_dir = ""
        threading.Thread(target=self._engine_reader, daemon=True).start()
        threading.Thread(target=self._engine_watch, args=(self.engine_proc,),
                         daemon=True).start()

    def _engine_watch(self, p):
        """等端口真正可用，把「启动中」变成「已就绪」，并记下首个可用耗时。

        引擎进程 0.6 秒就打印 ready，但权重要到 ~20 秒才 loaded。
        只看进程活着会把"还在加载权重"错报成"已就绪"。
        """
        t0 = time.time()
        while time.time() - t0 < 240:
            if p.poll() is not None or self.stop.is_set():
                return
            try:
                d = self.up.get_json("/v1/models", timeout=3)
                lst = d.get("data") or d.get("models") or []
                lod = next((x for x in lst
                            if (x.get("status") or {}).get("value") == "loaded"), None)
                if lod:
                    self.engine_ready_s = round(time.time() - t0, 1)
                    self.engine_state = "ready"
                    self._ready_at = time.time()
                    self._eng_log(tr("eng.ready", sec=self.engine_ready_s,
                                     m=model_display(lod.get("id")) or lod.get("id")))
                    return
            except Exception:
                pass
            time.sleep(1.0)

    @staticmethod
    def _split_win(cmd):
        """Windows 下把命令行拆成参数列表（保留引号内的空格）。"""
        import shlex
        return [a.strip('"') for a in shlex.split(cmd, posix=False)]

    def _engine_reader(self):
        p = self.engine_proc
        last_line = ""
        err_lines = []          # 子进程打印过的所有 "error:" 行（一次可能有多条）
        try:
            for line in (p.stdout or []):
                if self.stop.is_set():
                    break
                line = line.rstrip("\n")
                if line:
                    self._eng_log(line)
                    last_line = line.strip()
                    if "error" in line.lower():
                        err_lines.append(line.strip())
                        if len(err_lines) > 20:
                            err_lines = err_lines[-20:]
        except Exception:
            pass
        code = p.wait()
        # 判「这次退出是不是用户主动停的」，不能用 engine_state == "stopping" 去猜。
        # engine_stop() 里除本线程外还起了一个 reap() 线程同样 p.wait()，
        # 两者谁先返回谁先写 engine_state：reap 先跑就先写成 idle，
        # 本线程再读就是 "idle" ≠ "stopping" → 误判成崩溃，界面显示"已失败"。
        # 用户点了停止却看到"失败"并弹橙色告警，就是这个竞态造成的。
        # 改为读 engine_stop() 一开始就置位的停止意图标志，与谁先抢到无关。
        stopped = self.engine_stop_req.is_set() or self.engine_state == "stopping"
        self.engine_state = "idle" if (code == 0 or stopped) else "failed"
        edir = getattr(self, "_eng_start_dir", "") or getattr(self, "eng_engine_dir", "") or ""
        if not (code == 0 or stopped):
            self._eng_last_err = self._engine_exit_hint(last_line, code, edir,
                                                        err_lines=err_lines)
        else:
            self._eng_last_err = ""
        self._eng_log(tr("eng.exited", code=code),
                      "info" if (code == 0 or stopped) else "warn")
        # 引擎起不来（缺 cuBLAS DLL / 缺 Python 依赖 / 端口被占）时，子进程
        # 打印一行 "basalt serve: error: ..." 就退出。以前这条只落在日志页里，
        # 用户点「启动」后界面只闪一句"正在启动"、然后什么都没发生 —— 看起来
        # 就是"点启动没响应"。这里把最后那条错误行捞出来弹给用户看。
        if not (code == 0 or stopped):
            msg = self._eng_last_err or self._engine_exit_hint(last_line, code, edir,
                                                               err_lines=err_lines)
            if msg:
                # toast 保留 5 秒并把窗口提到最显眼处；同时 _eng_last_err 已经
                # 记下，状态卡里会一直显示原因直到下次启动
                self._ui(lambda m=msg: self._toast(m, 5200, kind="warn"))

    def _engine_exit_hint(self, last_line, code, engine_dir=None, err_lines=None):
        """把子进程最后一行翻成人话；没有可用信息时返回通用失败句。

        两种「缺东西」的提示都要带上可执行步骤：引擎的 `basalt serve` 在
        真正启动前会先跑一遍 doctor，缺啥会打印 `error: ...` 一行。
        v0.10.0 同时缺 cuBLAS 和 Python 环境时会打两行 error —— 只看 last_line
        只知道后一行（Python），漏掉 cuBLAS，用户照提示修完 Python 再点启动
        还是失败。所以这里把整段 err_lines 一起看，两类都命中就用 failBoth。
        """
        pool = list(err_lines or [])
        if last_line:
            pool.append(last_line)
        low = "\n".join(pool).lower()
        # 缺 cuBLAS / 缺 Python 环境是同一次检查里的两个 error 行，
        # 末尾那行不一定是用户在意的那个：两类都命中时两条都带上。
        has_cublas = "cublas" in low
        has_py = ("python environment" in low) or ("lacks " in low)
        if has_cublas and has_py:
            return tr("eng.failBoth", d=(engine_dir or tr("ev.p.unknown")))
        if has_cublas:
            return tr("eng.failCublas", d=(engine_dir or tr("ev.p.unknown")))
        if has_py:
            return tr("eng.failPython", d=(engine_dir or tr("ev.p.unknown")))
        if "address" in low and "use" in low:
            return tr("eng.failPort")
        ln = (last_line or "").strip()
        if ln.startswith("basalt serve: error:"):
            ln = ln.split("error:", 1)[1].strip()
        if ln:
            return tr("eng.failWhy", why=ln[:180])
        return tr("eng.failCode", code=code)

    def engine_stop(self):
        self._port_pid_cache = None
        if self.engine_stop_cmd:
            self.engine_stop_req.set()
            self._eng_log(tr("eng.stopping", cmd=self.engine_stop_cmd))
            threading.Thread(target=self._run_stop_cmd, daemon=True).start()
            return
        p = self.engine_proc
        if not p or p.poll() is not None:
            return
        # 先置停止意图，再改状态：_engine_reader 那边可能在同一刻被唤醒，
        # 只要意图标志已置位，它就不会把这次退出当成崩溃。
        self.engine_stop_req.set()
        self.engine_state = "stopping"
        self._eng_log(tr("eng.stoppingProc"))
        try:
            if sys.platform == "win32":
                # 连同子进程一起结束，避免引擎变成孤儿。
                # taskkill 输出是 OEM 代码页（中文系统是 GBK），不要解码，直接丢弃。
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=_NO_WINDOW)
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
                                   text=True, errors="replace",
                                   creationflags=_NO_WINDOW)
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

    def eng_busy(self):
        """引擎是否处在"正在启动/正在停止"的中间态（按钮该全灰）。

        running 且还没探到 loaded 也算忙：进程 0.6 秒就起来了，权重要 30 秒
        才进显存，这 30 秒里点「停止/重启」只会让两轮启动互相踩。旧判据漏了
        这一段，实测点启动后「停止」「重启」仍是可点的。
        重启途中的那 1~2 秒空窗（状态已落 idle、新进程还没起）同样算忙。
        """
        if getattr(self, "_restarting", False):
            return True
        if self.engine_state in ("starting", "stopping"):
            return True
        return self.engine_state == "running" and not self.engine_ready_s

    def _sync_engine_btns(self):
        # 引擎启停按钮已迁到「引擎」页（按需构建）；这里只同步已存在的实例。
        # 顶栏不再持有 b_eng_start/b_eng_stop，未打开引擎页时无需同步。
        start = getattr(self, "b_eng_start", None)
        stop = getattr(self, "b_eng_stop", None)
        restart = getattr(self, "b_eng_restart", None)
        if start is None and stop is None and restart is None:
            return
        # 中间态先判：正在启动/正在停止时三颗全灰，且**不再去探端口**。
        # 旧实现先算 can_start（内部要探路径）再在最后覆盖成灰，中间那几十
        # 毫秒里按钮是可点的；实测点「停止」后 0.6 秒三颗按钮仍写着可点，
        # 用户连点两下就会触发两次重启。
        if self.eng_busy():
            for b in (start, stop, restart):
                if b is not None:
                    b.set_enabled(False)
            return
        # 「刚就绪」的宽限期：_engine_watch 探到 loaded 就把状态置 ready，
        # 但状态流重连、self.M 重新填上要再等 1~3 秒。这几秒里按钮若立刻
        # 恢复可点，用户点「重启」会撞上还没接稳的引擎。实测重启完成那一刻
        # connected 仍是 False，正是这个窗口。
        if self.engine_state == "ready" and not self.connected:
            if time.time() - getattr(self, "_ready_at", 0) < 6.0:
                for b in (start, stop, restart):
                    if b is not None:
                        b.set_enabled(False)
                return
        # 能不能点「启动」，直接问 engine_argv()：它会把 exe / 配置 / venv
        # 全部现场探一遍。旧判断依赖 self.eng_exe，而这个属性只在进过引擎页
        # 之后才有值，导致刚开应用时按钮是灰的、点了没反应。
        can_start = bool(self.engine_argv()[0])
        alive = self.engine_alive() or bool(
            (self.eng_port_pid() or {}).get("is_engine"))
        try:
            if start is not None:
                start.set_enabled(can_start and not alive)
            if stop is not None:
                # 外部启动的引擎要能停：alive 已包含"按端口认出来的引擎进程"，
                # 这里再兜住"端口上明明有人、但没认出来"的情形，否则会出现
                # 「启动」灰着、「停止」也灰着，两个都点不了。
                port_busy = bool((self.eng_port_pid() or {}).get("pid"))
                stop.set_enabled(alive or port_busy or bool(self.engine_stop_cmd))
            if restart is not None:
                # 重启的本质是"停掉 + 起回来"，两者任一可做就该可点
                port_busy = bool((self.eng_port_pid() or {}).get("pid"))
                restart.set_enabled(can_start and (alive or port_busy))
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
    def _weights_in(self):
        """"引擎到底装没装权重"—— 全 App 只此一处判定。

        只能看这两处：
            models[].status  == loaded / loading / unloaded
            live.state       == unloaded / ready / reading / generating
        绝不能看 engine.* 的配置字段：实测**卸载之后**引擎仍然原样上报
            model='qwen4-35b-a3b'  quant='NVFP4'  max_context=262144
            expert_slots=2544  spill={experts:5210,...}
        这些是模型配置，不是"权重现在在哪"。之前拿它们当依据，结果卸载后
        顶栏写「未加载」、主体卡片却写「就绪」+ 旧速率 + 旧的分流构成，
        一屏之内自相矛盾。凡是要回答"现在"的地方都必须走这里。
        """
        M = self.M or {}
        models = M.get("models") or []
        live = M.get("live") or {}
        st = {(m.get("status") or {}).get("value") for m in models}
        if "loaded" in st:
            return True
        if st & {"loading", "starting"}:
            return False
        if st:
            return False                  # 明确写了 unloaded
        # models 还没拉到时才看 live.state；两者都拿不到就是"没有"
        return (live.get("state") or "") in ("ready", "reading", "generating")


    # ======================================================================
    #  设置页：外观 / 窗口与启动 / 服务连接 / 引擎与守护
    # ======================================================================
    def _page_set(self):
        f = self.pages["set"]
        inner = self._wrap_scroll_page(f, "set")

        def section(title, sub=None):
            box = RCard(inner)
            box.pack(fill="x", pady=(0, P(G.S3)))
            tk.Label(box.inner, text=title, bg=C.CARD, fg=C.TEXT, font=F(17, "bold"),
                     anchor="w").pack(fill="x", pady=(0, P(G.S2)))
            if sub:
                tk.Label(box.inner, text=sub, bg=C.CARD, fg=C.TEXT3, font=F(12),
                         anchor="w", justify="left", wraplength=P(640)).pack(fill="x", pady=(0, P(G.S2)))
            tk.Frame(box.inner, bg=C.SEP, height=1).pack(fill="x", pady=(0, P(G.S3)))
            return box.inner

        def row(parent, label, hint=None):
            """一行设置项：左侧文字，右侧控件容器。"""
            r = tk.Frame(parent, bg=C.CARD)
            r.pack(fill="x", pady=(0, P(G.S3)))
            col = tk.Frame(r, bg=C.CARD)
            col.pack(side="left", fill="x", expand=True)
            tk.Label(col, text=label, bg=C.CARD, fg=C.TEXT, font=F(13), anchor="w").pack(anchor="w")
            if hint:
                tk.Label(col, text=hint, bg=C.CARD, fg=C.TEXT3, font=F(11),
                         anchor="w", justify="left", wraplength=P(380)).pack(anchor="w")
            ctl = tk.Frame(r, bg=C.CARD)
            ctl.pack(side="right")
            return r, ctl

        # ---------------- 外观：主题 / 语言入口只在侧栏底部（_nav_footer）一处，
        # 设置页不再重复放同样的两枚 Seg（1.1.6 两处并存，改这里和改侧栏是两套状态） ----------------

        # ---------------- 窗口与启动 ----------------
        s2 = section(tr("set.window"), tr("set.windowSub"))

        r, ctl = row(s2, tr("set.close"), tr("set.closeHint"))
        Seg(ctl, [("ask", tr("set.closeAsk")),
                  ("hide", tr("set.closeHide")),
                  ("exit", tr("set.closeExit"))],
            value=(self.settings.get("close_action") or "ask"),
            cmd=self._set_close_action, h=30).pack(side="right")

        r, ctl = row(s2, tr("set.scale"), tr("set.scaleHint"))
        _cur_scale = float(self.settings.get("ui_scale") or 1.0)
        # 1.0 就是"跟系统缩放走"，不是"100%"；小屏机器需要能比系统更小。
        _scale_opts = [(0.85, "85%"), (1.0, tr("set.scaleAuto")),
                       (1.15, "115%"), (1.3, "130%"), (1.5, "150%")]
        # 当前值不在预设里（比如手改过配置）就把它插进去，避免 Seg 显示成未选中
        if all(abs(_cur_scale - v) > 0.01 for v, _ in _scale_opts):
            _scale_opts.append((_cur_scale, "%d%%" % round(_cur_scale * 100)))
        _sel = [v for v, _ in _scale_opts if abs(_cur_scale - v) <= 0.01][0]
        Seg(ctl, _scale_opts, value=_sel, cmd=self._set_ui_scale, h=30).pack(side="right")

        r, ctl = row(s2, tr("set.autostart"), tr("set.autostartHint"))
        self._sw_auto = tk.BooleanVar(value=bool(self.settings.get("autostart")))
        Switch(ctl, self._sw_auto,
               cmd=lambda: self._set_autostart(self._sw_auto.get())).pack(side="right")

        # 自动运行指定模型：下拉列出引擎上报的模型
        r, ctl = row(s2, tr("set.autoModel"), tr("set.autoModelHint"))
        _cur = (self.settings.get("auto_model") or "")
        _opts = [""] + [m.get("id") for m in ((self.M or {}).get("models") or [])
                        if m.get("id") and m.get("id") != _cur]
        _shown = _cur or tr("set.autoModelNone")
        # 原先是个裸 Menubutton：没有底色、没有箭头，看起来不像能点的东西。
        # 换成和全站一致的胶囊按钮，文字后面跟一个下拉箭头。
        _menu = tk.Menu(self.root, tearoff=0, bg=C.CARD, fg=C.TEXT,
                        activebackground=C.SEL, activeforeground=C.TEXT,
                        borderwidth=0, font=F(13))
        _menu.add_command(label=tr("set.autoModelNone"),
                          command=lambda: self._set_auto_model(""))
        for _mid in _opts:
            if _mid:
                _menu.add_command(label=_mid, command=lambda v=_mid: self._set_auto_model(v))
        _disp = _shown if len(_shown) <= 24 else _shown[:23] + "…"
        _dd = Btn(ctl, _disp + "  ▾", lambda: None, "secondary", h=30, padx=12, font=F(13))

        def _open_menu():
            try:
                _menu.tk_popup(_dd.winfo_rootx(), _dd.winfo_rooty() + _dd.winfo_height())
            finally:
                _menu.grab_release()

        _dd.cmd = _open_menu
        _dd.pack(side="right")

        # ---------------- 连接 ----------------
        # 连接设置只在「服务」页的接入指南里改（地址 / API key / 局域网）。
        # 设置页原先这张只读卡片与顶栏「连接」对话框已删掉 —— 同一件事三处入口，
        # 用户点名要「放到服务中」。这里只留一个指路的入口。
        s3 = section(tr("set.conn"), tr("set.connSub"))
        r, ctl = row(s3, tr("set.mode"), None)
        tk.Label(ctl, text=(tr("set.modeLocal") if self.local else tr("set.modeClient")),
                 bg=C.CARD, fg=C.TEXT2, font=F(12), anchor="e").pack(side="right")
        rr = tk.Frame(s3, bg=C.CARD)
        rr.pack(fill="x")
        self.btn(rr, tr("set.connGo"), self._goto_service, "secondary").pack(side="left")

        # ---------------- 引擎与守护 ----------------
        s4 = section(tr("set.engine"), tr("set.engineSub"))
        r, ctl = row(s4, tr("set.wd"), tr("set.wdHint"))
        wd = _wd_pids()
        wd_txt = ("%s · PID %d" % (tr("set.wdOk"), wd[0])) if wd else tr("set.wdNa")
        tk.Label(ctl, text=wd_txt, bg=C.CARD,
                 fg=(C.GREEN_T if wd else C.TEXT2), font=F(12),
                 anchor="e").pack(side="right")
        rr = tk.Frame(s4, bg=C.CARD)
        rr.pack(fill="x")
        self.btn(rr, tr("set.wdStop"), self._set_stop_wd, "secondary").pack(side="left")
        self.btn(rr, tr("set.wdStart"), self._set_start_wd, "secondary").pack(side="left", padx=(P(G.S2), 0))

        # ---------------- 占用预估 ----------------
        s5 = section(tr("set.est"), tr("set.estSub"))
        _est = footprint_estimate(getattr(self, "M", None), self.settings)
        # 引擎还没上报硬件时（刚启动 / 离线），用本机系统接口补齐 ——
        # 只读缓存，不在这里起 nvidia-smi 子进程。
        # 只有硬盘一项不算"有预估"：硬盘迟早能算出来，显存 / 内存 才要本机读数补
        if not _est or not _est.get("vram_total") or not _est.get("ram_total"):
            try:
                _lh = local_hw()
                _m2 = {"hardware": _lh}
                _est2 = footprint_estimate(_m2, self.settings) or {}
                if _est2:
                    _est = _est2
            except Exception:
                pass
        if not _est:
            tk.Label(s5, text=tr("set.estNone"), bg=C.CARD, fg=C.TEXT3,
                     font=F(12), anchor="w").pack(fill="x")
        else:
            _rows = (("set.estVram", "vram_used", "vram_total", C.GREEN),
                     ("set.estRam", "ram_used", "ram_total", C.TEAL),
                     ("set.estDisk", "disk_used", "disk_total", C.ORANGE))
            for _k, _uk, _tk, _col in _rows:
                _u = _est.get(_uk) or 0
                _t = _est.get(_tk) or 0
                if not _t:
                    continue
                rr2, ctl2 = row(s5, tr(_k), None)
                # 迷你进度条 + 数字
                _bar = tk.Canvas(ctl2, width=P(160), height=P(10), bg=C.FILL,
                                 highlightthickness=0, bd=0)
                _bar.pack(side="right", padx=(P(G.S2), 0))
                _frac = max(0.0, min(1.0, _u / _t))
                _bar.create_rectangle(0, 0, P(160) * _frac, P(10), fill=_col, outline="")
                tk.Label(ctl2, text="%s / %s" % (gib(_u), gib(_t)), bg=C.CARD,
                         fg=C.TEXT2, font=F(12), anchor="e").pack(side="right")
            tk.Label(s5, text=tr("set.estVramHint"), bg=C.CARD, fg=C.TEXT3,
                     font=F(11), anchor="w", justify="left",
                     wraplength=P(640)).pack(fill="x", pady=(P(G.S1), 0))

        # ---------------- 启动参数与推荐值 ----------------
        s6 = section(tr("set.params"), tr("set.paramsSub"))
        _hw = None
        try:
            _hw = (getattr(self, "M", None) or {}).get("hardware") or {}
        except Exception:
            _hw = None
        if not (_hw and _hw.get("gpus")):
            try:
                _hw = local_hw()
            except Exception:
                _hw = {}
        _rec = recommend_params({"hardware": _hw}, self.settings)
        _ecfg = None
        try:
            _ep = self.eng_cfg_path or (self.settings.get("engine_config") or "")
            if _ep and os.path.isfile(_ep):
                with open(_ep, encoding="utf-8") as _f:
                    _ecfg = json.loads(self._strip_json_comments(_f.read()))
        except Exception:
            _ecfg = None
        _cur_eng = ((_ecfg or {}).get("engine") or {}) if _ecfg else {}
        _cur_models = (_ecfg or {}).get("models") or [] if _ecfg else []
        _cur_model = _cur_models[0] if _cur_models else {}
        _mname_cur = str(_cur_model.get("alias") or "").strip() or os.path.basename(
            str(_cur_model.get("model") or "").strip()) or "—"
        # 当前加载的模型若在配置里，以它为准（否则看第一个）
        try:
            _live_model = str(((self.M or {}).get("live") or {}).get("model") or "")
            if _live_model:
                for _cm in _cur_models:
                    if isinstance(_cm, dict) and (_live_model.lower().find(
                            str(_cm.get("alias") or "").lower()) >= 0):
                        _cur_model = _cm
                        _mname_cur = str(_cm.get("alias") or "").strip() or _mname_cur
                        break
        except Exception:
            pass
        # 一行一个参数，三列：参数名 | 当前值 | 推荐值。
        # 旧版把当前值和推荐值挤在一行「当前 → 推荐」里，还带一个没有表头的
        # 小字「推荐」，用户看不懂两边各是什么。这里两列各自有表头、颜色不同
        # （当前值黑字，推荐值绿字加粗）。
        _row = tk.Frame(s6, bg=C.CARD)
        _row.pack(fill="x", pady=(0, P(G.S1)))
        tk.Label(_row, text="", bg=C.CARD, fg=C.TEXT3, font=F(11)).pack(side="left", fill="x", expand=True)
        # 右对齐的两列：先 推荐值，再 当前值（pack side=right 先放的在最右）
        tk.Label(_row, text=tr("set.rec"), bg=C.CARD, fg=C.TEXT3, font=F(11),
                 width=12, anchor="e").pack(side="right")
        tk.Label(_row, text=tr("set.cur"), bg=C.CARD, fg=C.TEXT3, font=F(11),
                 width=12, anchor="e").pack(side="right")
        _prow = (("set.reserveVram", _cur_eng.get("vram-reserve-mib"), _rec["vram_reserve_mib"], tr("set.mib")),
                 ("set.reserveRam", _cur_eng.get("ram-reserve-mib"), _rec["ram_reserve_mib"], tr("set.mib")),
                 ("set.resident", _cur_eng.get("resident-budget-gib"), _rec["resident_gib"], tr("set.gib")),
                 ("set.ctx", _cur_model.get("max-context"), _rec["max_context"], ""))
        for _k, _cur, _rc, _unit in _prow:
            rr3, ctl3 = row(s6, tr(_k), None)
            _cur_txt = ((str(_cur) if _cur is not None else tr("set.recNotSet")) + (" " + _unit if _unit else ""))
            _rc_txt = (str(_rc) if _rc is not None else "–") + (" " + _unit if _unit else "")
            # 两列：当前值（黑字） | 推荐值（绿字加粗）
            _vcell = tk.Frame(ctl3, bg=C.CARD)
            _vcell.pack(side="right")
            tk.Label(_vcell, text=_cur_txt, bg=C.CARD, fg=C.TEXT, font=F(13, mono=True),
                     width=12, anchor="e").pack(side="left")
            tk.Label(_vcell, text=_rc_txt, bg=C.CARD, fg=C.GREEN_T, font=F(13, "bold"),
                     width=12, anchor="e").pack(side="left")
        # 推荐依据（一行的数据来源，以及它针对的模型）
        _vg, _rg = 0.0, 0.0
        try:
            _gp0 = (_hw or {}).get("gpus") or []
            _vg = sum((g.get("mem_total") or 0) for g in _gp0) / 1073741824.0
            _rg = float((_hw or {}).get("ram_total") or 0) / 1073741824.0
        except Exception:
            pass
        if _vg or _rg:
            tk.Label(s6, text=tr("set.recBasis") + "：" + tr("set.recBasisTxt", vg="%.0f" % _vg, rg="%.0f" % _rg),
                     bg=C.CARD, fg=C.TEXT3, font=F(11), anchor="w", justify="left",
                     wraplength=P(640)).pack(fill="x", pady=(P(G.S1), 0))
        tk.Label(s6, text=tr("set.recScopeNone", m=_mname_cur) + ("\n" + tr("set.recScopeAll") if len(_cur_models) > 1 else ""),
                 bg=C.CARD, fg=C.TEXT3, font=F(11),
                 anchor="w", justify="left", wraplength=P(640)).pack(fill="x", pady=(P(2), 0))
        # 推荐预设：匹配「模型 × 显存档」的实测预设（toolkit.recommend_suggest）。
        # 图形化：标准值 / 实测值并排横条 + 一句预设说明；可以一键写进引擎配置。
        _mname = str(_cur_model.get("model") or "")
        if not _mname:
            try:
                _mname = os.path.basename(self._plan_path() or "")
            except Exception:
                pass
        _sgp = _tk_backend.recommend_suggest(_mname, _vg, _rg)
        _srec = {}
        if _sgp:
            _srec = dict(_sgp)
            _st = _sgp.get("settings") or {}
            if "max_context" in _st:
                _srec["max_context"] = _st["max_context"]
            if "vram_reserve_mib" in _st:
                _srec["vram_reserve_mib"] = _st["vram_reserve_mib"]
            if "ram_reserve_mib" in _st:
                _srec["ram_reserve_mib"] = _st["ram_reserve_mib"]
        _pr = tk.Frame(s6, bg=C.CARD)
        _pr.pack(fill="x", pady=(P(G.S2), 0))
        self.btn(_pr, tr("set.applyRec"), lambda: self._apply_rec_params(_srec or _rec),
                 "primary").pack(side="left")
        tk.Label(_pr, text=tr("set.recApply"), bg=C.CARD, fg=C.TEXT3, font=F(11),
                 anchor="w").pack(side="left", padx=(P(G.S2), 0))
        self.preset_cv = tk.Canvas(s6, bg=C.CARD, highlightthickness=0, height=P(64), width=1)
        self.preset_cv.pack(fill="x", pady=(P(G.S2), 0))
        self.preset_data = _sgp
        self.preset_cv.bind("<Configure>", lambda e: self._preset_paint())
        self._preset_paint()
        tk.Label(s6, text=tr("set.recWhy"), bg=C.CARD, fg=C.TEXT3, font=F(11),
                 anchor="w", justify="left", wraplength=P(640)).pack(fill="x", pady=(P(G.S1), 0))

        # ---------------- 启动器更新（未发版改动） ----------------
        s7 = section(tr("set.upd"), tr("set.updSub"))
        r, ctl = row(s7, tr("set.updVer"), None)
        tk.Label(ctl, text="v" + APP_VERSION, bg=C.CARD, fg=C.TEXT, font=F(13, mono=True),
                 anchor="e").pack(side="right")
        r, ctl = row(s7, tr("set.updAuto"), tr("set.updAutoHint"))
        self._sw_upd = tk.BooleanVar(value=bool(self.settings.get("auto_check_update", True)))
        Switch(ctl, self._sw_upd,
               cmd=lambda: self._set_auto_update(self._sw_upd.get())).pack(side="right")
        # 状态行 + 操作按钮
        _ur = tk.Frame(s7, bg=C.CARD)
        _ur.pack(fill="x", pady=(0, P(G.S2)))
        self._upd_stat = tk.Label(_ur, text="", bg=C.CARD, fg=C.TEXT2, font=F(12),
                                 anchor="w", justify="left", wraplength=P(420))
        self._upd_stat.pack(side="left", fill="x", expand=True)
        self._upd_btn_box = tk.Frame(_ur, bg=C.CARD)
        self._upd_btn_box.pack(side="right")
        self._upd_btn_key = None          # 新页的按钮行还没建过
        self.btn(_ur, tr("set.updCheck"), lambda: self._lupd_check(manual=True),
                 "secondary").pack(side="right", padx=(P(G.S2), 0))
        _ub = tk.Frame(s7, bg=C.CARD)
        _ub.pack(fill="x")
        self.btn(_ub, tr("set.updPage") + "  ↗", self._upd_open_release,
                 "plain").pack(side="left")
        # 进页时把已有结果写回（检查结果在后台可能早于设置页构建完成）
        try:
            self._upd_set_stat_from_state(self._lupd)
            self._upd_sync_dl_btn()
        except Exception:
            pass

        # 底部说明
        tk.Label(inner, text=tr("set.note"), bg=C.BG, fg=C.TEXT3, font=F(11),
                 anchor="w", justify="left", wraplength=P(680)).pack(fill="x", pady=(0, P(G.S4)))

    # ---- 设置页动作 ----
    def _theme(self):
        return self.settings.get("theme") or "light"

    def _set_ui_scale(self, v):
        """界面缩放倍数：写配置 + 立即重算 S/scaling + 重建界面。

        重建是必须的：P() 的结果在控件创建时就算定死了，只改 S 不重建的话
        已建好的页面仍是旧尺寸。
        """
        try:
            val = max(0.75, min(3.0, float(v)))
        except (TypeError, ValueError):
            val = 1.0
        if abs(val - float(self.settings.get("ui_scale") or 1.0)) < 0.005:
            return
        self.settings["ui_scale"] = val
        self._save({"ui_scale": val})
        try:
            apply_ui_scale(self.root, val)
        except Exception:
            pass
        self._rebuild_settings()

    def _rebuild_settings(self):
        """设置变更后重建页面，让当前页立即生效。"""
        try:
            self._style()          # ttk 的表格/滚动条/下拉框不跟 C 走，必须重配一次
        except Exception:
            pass
        try:
            self._built_pages.discard("set")
            if self.tab == "set":
                for w in list(self.pages["set"].winfo_children()):
                    w.destroy()
        except Exception:
            pass
        self.build()

    def _set_theme(self, v):
        # 侧栏传 "dark"/"light"，设置页传 "theme_dark"/"theme_light"，两种都要认。
        val = "dark" if str(v) in ("theme_dark", "dark") else "light"
        if val == self._theme():
            return
        self.settings["theme"] = val
        self._save({"theme": val})
        self._apply_theme(val)
        self._rebuild_settings()

    def _apply_theme(self, name):
        """白天 / 夜间：整体换 C 类颜色表（浅色为源，夜间把背景与文字反转）。

        注意 C.__dict__ 是 mappingproxy（只读视图），不能用 update() 改类属性，
        必须逐项 setattr。之前写 C.__dict__.update(d) 抛 AttributeError 被
        except 吞掉，夜间主题等于从未生效过 —— 界面一直是浅色。
        """
        try:
            for k, v in _C_LIGHT.items():
                if not k.startswith("__"):
                    setattr(C, k, v)
            if name != "dark":
                return
            d = dict(_C_LIGHT)
            d.update({
                "BG": "#1C1C1E", "CARD": "#2C2C2E", "TEXT": "#F2F2F7",
                "TEXT2": "#AEAEB2", "TEXT3": "#B0B0B6",
                "SEP": "#3A3A3C", "SEP2": "#48484A",
                "FILL": "#3A3A3C", "FILL2": "#48484A", "HOVER": "#5A5A5E",
                "SH1": "#1E1E20", "SH2": "#202022",
                "BLUE_T": "#5AC8FA", "GREEN_T": "#30D158", "ORANGE_T": "#FF9F0A",
                "RED_T": "#FF6257", "TEAL_T": "#5AC8FA", "PURPLE_T": "#C77DFF",
                "GRAY_T": "#AEAEB2", "INDIGO_T": "#A5A3FF",
                "DANGER_BG": "#3A2020", "DANGER_BG_H": "#4A2A2A", "DANGER_TXT": "#FF6B60",
                "SEL": "#28415E", "SEL_PILL": "#5A5A5E", "CARD_EDGE": "#3A3A3C",
                "SEG_PILL_EDGE": "#6E6E73",
                "MAP_BG": "#232325", "MAP_BG_EDGE": "#3A3A3C",
                "MAP_CELL": "#5A5A5E", "MAP_CELL_FILL": "#2A2A2C",
                "MAP_OUTLINE": "#6E6E73", "MAP_OUTLINE_HOT": "#D9A24A",
                # 滑块不跟主题走的话，夜间是 #A1A1A6 压在 #1C1C1E 上（6:1），
                # 右边那道亮杠比正文还抢眼。换成与浅色同权重的 2.4:1。
                "SCROLL_THUMB": "#5A5A5E", "SCROLL_THUMB_H": "#7C7C82",
            })
            for k, v in d.items():
                if not k.startswith("__"):
                    setattr(C, k, v)
        except Exception:
            pass

    def _set_lang(self, v):
        self.set_lang("zh" if v == "lang_zh" else "en")

    def _set_auto_update(self, on):
        on = bool(on)
        self.settings["auto_check_update"] = on
        self._save({"auto_check_update": on})
        self._toast(tr("set.saved"))
        if on:
            # 打开开关后立刻查一次（有缓存则直接复用）
            self._lupd_check(manual=False)

    def _set_autostart(self, on):
        on = bool(on)
        self.settings["autostart"] = on
        self._save({"autostart": on})
        ok = _autostart_apply(on)
        self._toast(tr("set.saved") if ok else tr("set.autostartFail"))

    def _set_stop_wd(self):
        pids = _wd_pids()
        if not pids:
            self._toast(tr("set.wdNan"))
            return
        done = [p for p in pids if _kill_pid(p)]
        self._toast(tr("set.wdStopped").format(n=len(done)))
        self._refresh_set()

    def _wd_default_cmd(self):
        """没配置 watchdog_start_cmd 时，退回到引擎目录旁的 keep_serve.py。"""
        cwd = (self.settings.get("engine_cwd") or "").strip()
        if not cwd:
            return ""
        py = os.path.join(cwd, ".venv", "Scripts", "python.exe")
        if not os.path.isfile(py):
            py = sys.executable
        script = os.path.join(cwd, "keep_serve.py")
        if not os.path.isfile(script):
            return ""
        return '"%s" "%s"' % (py, script)

    def _set_start_wd(self):
        cmd = (self.watchdog_start_cmd or "").strip() or self._wd_default_cmd()
        if not cmd:
            self._toast(tr("set.wdNoCmd"))
            return
        self._run_cmd_sync(cmd, tr("set.wdStarting"))
        self.root.after(3000, self._refresh_set)

    def _apply_rec_params(self, rec):
        """把推荐值写回引擎配置。

        显存预留 / 内存预留 / 常驻预算写在 engine 段；max-context 是**每个模型的
        独立字段**（不是全局引擎参数），所以逐个模型写进去 —— 旧版只写第一个
        模型，其余模型仍用旧上下文，用户看到「推荐 262144、模型实际 65536」时
        会以为没生效。同时把备份写成 .bak。
        """
        ep = self.eng_cfg_path or (self.settings.get("engine_config") or "")
        if not ep or not os.path.isfile(ep):
            self._toast(tr("set.noEngineCfg"))
            return
        try:
            with open(ep, encoding="utf-8") as f:
                cfg = json.loads(self._strip_json_comments(f.read()))
        except Exception:
            self._toast(tr("set.noEngineCfg"))
            return
        if not isinstance(cfg, dict):
            self._toast(tr("set.noEngineCfg"))
            return
        eng = cfg.setdefault("engine", {})
        eng["vram-reserve-mib"] = int(rec.get("vram_reserve_mib") or 1024)
        eng["ram-reserve-mib"] = int(rec.get("ram_reserve_mib") or 4096)
        eng["resident-budget-gib"] = int(rec.get("resident_gib") or 4)
        ms = cfg.get("models") or []
        for m in ms:
            if isinstance(m, dict):
                m["max-context"] = int(rec.get("max_context") or 524288)
        try:
            with open(ep + ".bak", "wb") as g:
                with open(ep, "rb") as f:
                    g.write(f.read())
            tmp = ep + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, ep)
            self.eng_cfg = cfg
            self._toast(tr("set.recApplied"))
        except Exception as e:
            self._toast(str(e))
        self._refresh_set()

    def _set_auto_model(self, mid):
        mid = (mid or "").strip()
        self.settings["auto_model"] = mid
        self._save({"auto_model": mid})
        self._toast(tr("set.saved"))
        self._refresh_set()

    def _refresh_set(self):
        """只重建设置页内容，保留滚动位置。"""
        try:
            if self.tab != "set":
                return
            self._built_pages.discard("set")
            for w in list(self.pages["set"].winfo_children()):
                w.destroy()
            self._ensure_page("set")
            self.pages["set"].lift()
        except Exception:
            pass

    # ---------- 省钱统计（本地价格表 → 今日/7 天折成钱） ----------
    def _sav_recalc(self):
        """从 self.mon（请求记录）聚合；纯计算，直接画指标卡与柱状图。

        同时把聚合结果并入本地按日历史（<数据目录>/basalt-usage-daily.json）：
        引擎的 monitor 只在内存里留 100 条/模型、重启即清，不落盘的话
        「昨天/前天」的数据第二天必然归零（实测：今天 41 条全在 12-20，
        12-14~12-19 全是空柱）。历史与当前按「最大」合并（见
        toolkit.usage_daily_merge），今天只会越记越全。"""
        cv = getattr(self, "sav_cv", None)
        if cv is None or not App._alive(cv):
            return
        try:
            px = _tk_backend.load_prices()
            hist = _tk_backend.usage_daily_merge(self.mon or [], px)
            res = _tk_backend.savings_daily(self.mon or [], px, 7, history=hist)
            self.sav_hist = hist
        except Exception:
            res = {"today": {"money": 0.0, "tokens": 0, "reqs": 0}, "days": [],
                   "total_money": 0.0, "in_memory_days": 0}
            hist = {}
        self.sav_data = res
        days = res.get("days") or []
        today = res.get("today") or {}
        yest = days[-2] if len(days) >= 2 else {}
        yest_m = float((yest or {}).get("money") or 0)
        today_m = float(today.get("money") or 0)
        st = getattr(self, "sav_stat", {}) or {}
        if st.get("money") and App._alive(st["money"][0]):
            big, sub = st["money"]
            big.configure(text=("¥%.2f" % today_m) if (today_m or today.get("reqs")) else "¥0.00")
            # 昨天那格没有数据（yest.reqs == 0）时不能写「比昨天 +¥0.51」—— 那是
            # 拿今天跟 0 比，读起来像「昨天也在用、只是少一点」。改成说明昨天为什么空。
            yest_has = bool((yest or {}).get("reqs"))
            if yest_has and (yest_m > 0 or today_m > 0):
                if abs(today_m - yest_m) < 0.005:
                    sub.configure(text=tr("sav.vsSame"), fg=C.TEXT3)
                elif today_m > yest_m:
                    sub.configure(text=tr("sav.vsUp", v="¥%.2f" % (today_m - yest_m)),
                                  fg=C.GREEN_T)
                else:
                    sub.configure(text=tr("sav.vsDown", v="¥%.2f" % (yest_m - today_m)),
                                  fg=C.TEXT3)
            elif today_m > 0 and not yest_has:
                # 今天花了钱、昨天没记录：说清昨天为什么空（不比较）
                sub.configure(text=tr("sav.yestEmpty"), fg=C.TEXT3)
            else:
                sub.configure(text=tr("sav.total", v="¥%.2f" % float(res.get("total_money") or 0)),
                              fg=C.TEXT3)
        if st.get("reqs") and App._alive(st["reqs"][0]):
            big, sub = st["reqs"]
            r = int(today.get("reqs") or 0)
            big.configure(text=("{:,}".format(r)) if r else "0")
            nz = sum(1 for d in days if d.get("reqs"))
            sub.configure(text=tr("sav.reqsSub",
                                  n=sum(int(d.get("reqs") or 0) for d in days), d=nz)
                          if nz else "")
        if st.get("tokens") and App._alive(st["tokens"][0]):
            big, sub = st["tokens"]
            t = int(today.get("tokens") or 0)
            big.configure(text=kt(t) if t else "0")
            tot_t = sum(int(d.get("tokens") or 0) for d in days)
            sub.configure(text=tr("sav.tokSub", t=kt(tot_t)) if tot_t else "")
        self._sav_note()
        self._sav_paint()

    def _sav_note(self):
        """柱状图下方的一句说明：没有记录的日期为什么是空的。

        引擎的 monitor 只在内存里留最近 100 条/模型，重启即清 → 昨天/前天
        在内存里根本不存在。启动器现在会把每天的量存进数据目录的 basalt-usage-daily.json
        （从本版本开始），所以：
          · 历史文件还不存在（升级后第一个版本）→ 说明之前的日子为什么空；
          · 近 7 天里有 ≥1 天「空」（reqs=0）→ 标一句「N 天无记录」；
          · 有历史且 7 天都有记录 → 正常，不写提示。
        说明挂在 sav_note 这个 Label 上（没有就跳过），不画进 Canvas ——
        Canvas 里的字会被柱区顶部的悬停胶囊压住。"""
        lb = getattr(self, "sav_note", None)
        if lb is None or not App._alive(lb):
            return
        res = getattr(self, "sav_data", None) or {}
        days = res.get("days") or []
        empty = sum(1 for d in days if not d.get("reqs"))
        hist = getattr(self, "sav_hist", None) or {}
        if not hist:
            lb.configure(text=tr("sav.memOnly"))
        elif empty:
            lb.configure(text=tr("sav.daysEmpty", d=empty))
        else:
            lb.configure(text="")

    def _sav_geom(self):
        """柱状图几何：返回 (W, x0, x1, base_y, top_y, slot, bars, top_val)。"""
        cv = getattr(self, "sav_cv", None)
        W = max(cv.winfo_width() / S if cv.winfo_width() > 1 else 640, 360)
        g = SC(cv)
        res = getattr(self, "sav_data", None) or {}
        days = res.get("days") or []
        x0, x1 = 44, W - 8
        # 柱区高度调高些（159 → 176）：让 0.01 量级的差异也看得出高低
        base_y, top_y = 160, 40
        slot = (x1 - x0) / max(len(days), 1)
        top_val = max((float(d.get("money") or 0) for d in days), default=0.0)
        return W, g, x0, x1, base_y, top_y, slot, days, top_val

    def _sav_paint(self):
        """近 7 天柱状图：纵轴三条刻度线、圆顶柱、今天高亮、值标签、悬停高亮。

        柱子用圆角矩形（aa_rrect，抗锯齿）而不是"矩形+椭圆拼"，拼出来的顶部
        会有台阶。悬停提示画在最上层的一块深色小胶囊里，显示日期/金额/请求数/tokens。
        """
        cv = getattr(self, "sav_cv", None)
        if cv is None or not App._alive(cv):
            return
        cv.delete("all")
        W, g, x0, x1, base_y, top_y, slot, days, top_val = self._sav_geom()
        if not days:
            g.create_text(12, 20, anchor="nw", fill=C.TEXT3, font=F(12), text=tr("sav.noData"))
            return
        any_m = any((d.get("money") or 0) > 0 for d in days)
        if not any_m:
            g.create_text(12, 20, anchor="nw", fill=C.TEXT3, font=F(12), text=tr("sav.noData"))
            for i, d in enumerate(days):
                cx = x0 + slot * i + slot / 2
                lab = tr("sav.today") if i == len(days) - 1 else str(d.get("day") or "")[5:]
                g.create_text(cx, base_y + 12, text=lab, anchor="n",
                              fill=C.TEXT3, font=F(10))
            return
        ymax = top_val if top_val > 0 else 1.0
        fmt = (lambda v: ("%.2f" % v) if ymax < 1 else ("%.1f" % v) if ymax < 10 else ("%.0f" % v))
        for frac, lab in ((0.0, "0"), (0.5, fmt(ymax / 2.0)), (1.0, fmt(ymax))):
            yy = base_y - (base_y - top_y) * frac
            g.create_line(x0, yy, W - 8, yy, fill=C.SEP if frac else C.SEP2)
            g.create_text(x0 - 8, yy, text=lab, anchor="e", fill=C.TEXT3, font=F(10))
        hover = getattr(self, "sav_hover", None)
        g.create_text(W - 8, 2, text=tr("sav.range"), anchor="ne",
                      fill=C.TEXT3, font=F(10))
        for i, d in enumerate(days):
            cx = x0 + slot * i + slot / 2
            m = float(d.get("money") or 0)
            bw = min(30, slot * 0.48)
            is_today = i == len(days) - 1
            if m > 0:
                # 高度按真值算；给一个最小可见高度（4px）只对极小值生效，
                # 这样"只差一点点"的两天不会看起来一样高（旧代码 max(h,6) 会抹平 0.01 的差）
                h = max((base_y - top_y) * (m / ymax), 1.0)
                col = C.BLUE if is_today else C.GREEN
                if hover == i:
                    aa_rrect(g, cx - bw / 2 - 3, base_y - max(h, 4) - 3,
                             bw + 6, max(h, 4) + 3, 6, fill=mix(C.CARD, col, 0.16))
                hh = max(h, 4)
                aa_rrect(g, cx - bw / 2, base_y - hh, bw, hh, bw / 2, fill=col)
                # 底部裁平：柱底贴着基线是直的，只有顶是圆的
                g.create_rectangle(cx - bw / 2, base_y - min(hh, bw / 2), cx + bw / 2,
                                   base_y - 1, fill=col, outline="")
                if hover == i or m == top_val:
                    g.create_text(cx, base_y - hh - 8, text="¥%.2f" % m, anchor="s",
                                  fill=C.BLUE_T if is_today else C.GREEN_T,
                                  font=F(10, "bold"))
            else:
                g.create_rectangle(cx - bw / 2, base_y - 3, cx + bw / 2, base_y - 1,
                                   fill=C.FILL2, outline="")
            lab = tr("sav.today") if is_today else str(d.get("day") or "")[5:]
            g.create_text(cx, base_y + 12, text=lab, anchor="n",
                          fill=C.TEXT if is_today else C.TEXT3,
                          font=F(10, "bold" if is_today else "normal"))
        if hover is not None and 0 <= hover < len(days):
            d = days[hover]
            m = float(d.get("money") or 0)
            day = str(d.get("day") or "")[5:]
            txt = (tr("sav.tip", d=(tr("sav.today") + " " + day),
                      v="%.2f" % m, r=int(d.get("reqs") or 0), t=kt(int(d.get("tokens") or 0)))
                   if m else tr("sav.tipEmpty", d=day))
            tw = _text_w(txt, F(11)) / S + 20
            tx = x0 + slot * hover + slot / 2
            tx = max(x0 + tw / 2, min(tx, W - 8 - tw / 2))
            aa_rrect(g, tx - tw / 2, top_y - 8, tw, 26, 13, fill=C.TEXT)
            g.create_text(tx, top_y + 5, text=txt, fill=C.CARD, font=F(11))

    def _sav_set_hover(self, i):
        if getattr(self, "sav_hover", None) == i:
            return
        self.sav_hover = i
        self._sav_paint()

    def _sav_on_motion(self, e):
        cv = getattr(self, "sav_cv", None)
        if cv is None or not App._alive(cv):
            return
        W, g, x0, x1, base_y, top_y, slot, days, top_val = self._sav_geom()
        if not days or slot <= 0:
            return
        x = e.x / S
        if x < x0 or x > x1 or e.y / S > base_y + 20:
            self._sav_set_hover(None)
            return
        self._sav_set_hover(max(0, min(len(days) - 1, int((x - x0) // slot))))

    def _sav_edit(self):
        """在服务页里就地展开价格表编辑器（JSON，直接改）。"""
        box = getattr(self, "sav_edit_box", None)
        if box is None or not App._alive(box):
            return
        vis = getattr(self, "sav_edit_vis", False)
        btn = getattr(self, "sav_edit_btn", None)
        if vis:
            # 编辑框是**两个**控件：文本框直接挂在 s3b 上，按钮行挂在 box 里。
            # 只收起 box 的话，文本框还留在页面上 —— 实测点完「收起」，那个
            # JSON 框原封不动杵在下面，再点一次「编辑价格」也不会收走。
            box.pack_forget()
            if App._alive(self.sav_edit_in):
                self.sav_edit_in.pack_forget()
            self.sav_edit_vis = False
            if btn is not None and App._alive(btn):
                btn.set_text(tr("sav.edit"))
            return
        for w in box.winfo_children():
            w.destroy()
        try:
            data = json.dumps(_tk_backend.load_prices(), ensure_ascii=False, indent=2)
        except Exception:
            data = "{}"
        self.sav_edit_in.delete("1.0", "end")
        self.sav_edit_in.insert("1.0", data)
        self.sav_edit_in.pack(fill="x")
        row = tk.Frame(box, bg=C.CARD)
        row.pack(fill="x", pady=(P(G.S2), 0))
        self.btn(row, tr("sav.save"), self._sav_save, "primary").pack(side="left")
        self.sav_edit_msg = tk.Label(row, text="", bg=C.CARD, fg=C.TEXT3, font=F(12),
                                     anchor="w")
        self.sav_edit_msg.pack(side="left", padx=(P(G.S2), 0))
        box.pack(fill="x", pady=(P(G.S2), 0))
        self.sav_edit_vis = True
        if btn is not None and App._alive(btn):
            btn.set_text(tr("sav.close"))

    def _sav_save(self):
        """读编辑器里的 JSON 写回价格表并重算。"""
        try:
            txt = self.sav_edit_in.get("1.0", "end")
            data = json.loads(txt)
            if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
                raise ValueError(tr("lg.needModels"))
        except Exception as e:
            try:
                self.sav_edit_msg.configure(text=tr("sav.bad", e=str(e)[:80]), fg=C.RED)
            except Exception:
                pass
            return
        _tk_backend.save_prices(data)
        try:
            self.sav_edit_msg.configure(text=tr("sav.saved"), fg=C.GREEN_T)
        except Exception:
            pass
        self._sav_recalc()

    def _preset_paint(self):
        """推荐预设的实测指标条（decode / prompt / ttft 对比基线）。"""
        cv = getattr(self, "preset_cv", None)
        if cv is None or not App._alive(cv):
            return
        cv.delete("all")
        W = max(cv.winfo_width() / S if cv.winfo_width() > 1 else 640, 360)
        g = SC(cv)
        data = getattr(self, "preset_data", None)
        if not data:
            cv.configure(height=P(34))
            g.create_text(12, 14, text=tr("set.presetNone"), anchor="w",
                          fill=C.TEXT3, font=F(12))
            return
        meas = data.get("measured") or {}
        base = data.get("measured") or {}
        pairs = (("decode_tps", "baseline_decode_tps", "set.presetDecode", " tok/s"),
                 ("prompt_tps", "baseline_prompt_tps", "set.presetPrompt", " tok/s"),
                 ("ttft_ms", "baseline_ttft_ms", "set.presetTtft", " ms"))
        g.create_text(12, 8, text=data.get("label") or "", anchor="w",
                      fill=C.TEXT, font=F(13, "bold"))
        g.create_text(12, 8 + 18, text=(data.get("note") or ""), anchor="w",
                      fill=C.TEXT3, font=F(11))
        y = 52
        for curk, basek, trk, unit in pairs:
            v = float(meas.get(curk) or 0)
            bv = float(base.get(basek) or 0)
            vmax = max(v, bv, 1e-9)
            bar_w = W - 190
            x0 = 150
            g.create_text(12, y + 8, text=tr(trk), anchor="w", fill=C.TEXT2, font=F(12))
            # 基线条（灰）在上，实测条（蓝）在下
            g.create_rectangle(x0, y + 1, x0 + bar_w, y + 8, fill=C.FILL2, outline="")
            if bv:
                g.create_rectangle(x0, y + 1, x0 + bar_w * (bv / vmax), y + 8,
                                   fill=C.SEP2, outline="")
            g.create_rectangle(x0, y + 11, x0 + bar_w * (v / vmax), y + 20,
                               fill=C.BLUE, outline="")
            g.create_text(W - 12, y + 5, anchor="e", fill=C.TEXT2, font=F(11),
                          text="%s%s  ·  %s %s%s" % (num(v, 0), unit, tr("set.presetBase"),
                                                    num(bv, 0), unit))
            y += 26
        need = int(y + 6)
        cv.configure(height=P(need), scrollregion=(0, 0, W, need))

    def _toast(self, msg, ms=2200, kind="info"):
        """轻提示：底部浮一层，定时自动消失。

        旧实现是「浅底(FILL #EFEFF1) + 深字」，页面底色也是浅灰 #F2F2F7，
        框本身几乎融进背景，又是 12pt，用户反馈「弹出来了字看不清」。
        现在统一用深底白字（#3A3A3C / #FFFFFF），浅色与暗色主题下都保证对比度。
        同一条消息只留最新一条：连点几次不会叠一摞标签互相遮挡。
        """
        try:
            old = getattr(self, "_toast_lab", None)
            if old is not None:
                try:
                    if old.winfo_exists():
                        old.destroy()
                except Exception:
                    pass
                self._toast_lab = None
            bg = "#3A3A3C" if kind != "warn" else "#B3261E"
            lab = tk.Label(self.root, text=msg, bg=bg, fg="#FFFFFF", font=F(13),
                           padx=P(16), pady=P(9), justify="left",
                           wraplength=P(520))
            lab.place(relx=0.5, rely=1.0, anchor="s", y=-P(28))
            lab.lift()
            self._toast_lab = lab
            # 切语言会 build() 销毁整棵树，定时器到点时这个 Label 可能已经
            # 被父容器一起销毁了，直接 lab.destroy 会抛 TclError。
            def _gone(w=lab):
                try:
                    if w.winfo_exists():
                        w.destroy()
                    if getattr(self, "_toast_lab", None) is w:
                        self._toast_lab = None
                except Exception:
                    pass
            self.root.after(ms, _gone)
        except Exception:
            pass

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

    # ---------- 概览页后台预绘制 ----------
    # 概览页一帧要往画布上塞 ~570 个六边形 + 几十段文字/线条（Tk 画布不是 GPU
    # 加速的，这些都会集进 Tk 的 canvas item 表）。直接在主线程画，窗口失焦
    # 后系统可能很久才回调一次 After 消息；这时一旦排进了重绘 + 全量重画 +
    # 末尾的 yview_moveto（会触发一次同步的滚动重排 + 50ms 防抖的 redraw），
    # 主线程就按分钟级卡住 —— 用户描述为「放着不动一会儿就卡、半边黑、
    # 未响应」。解决：把绘制拆到后台线程（它有自己的 Tcl 解释器），主线程
    # 只做「把画好的数据贴上去」，几千个 item 的建/删都不再进主线程。
    def _draw_ov_data(self):
        """把概览画布需要的所有数据一次快照好（全是拷贝，线程间只读）。"""
        M = self.M or {}
        stale = False
        if not M:
            # 引擎停了 M 就被清空；趋势/专家上一轮的数据留在 _M_last 里，照旧画
            # 出来（卡片上标明是上一轮的），引擎再起来就实时更新。
            _last = getattr(self, "_M_last", None)
            if _last:
                M = _last
                stale = True
        eng = M.get("engine") or {}
        live = M.get("live") or {}
        best = M.get("best") or {}
        reqs = req_list(M)
        tt = M.get("totals") or {}
        cv_ = M.get("conversation") or {}
        h = M.get("history") or {}
        models = M.get("models") or []
        em = M.get("experts_map") or {}
        return {
            "eng": dict(eng), "live": dict(live), "best": dict(best),
            "reqs": [dict(x) for x in reqs],
            "r0": dict(reqs[0]) if reqs else None,
            "totals": dict(tt), "conv": dict(cv_), "hist": dict(h),
            "dec_h": list(h.get("tok_s") or []),
            "pre_h": list(h.get("prefill_tok_s_mean") or []),
            "models": [dict(m) for m in models],
            "tier": list(em.get("tier") or []),
            "routed": list(em.get("routed") or []),
            "total": em.get("total"),
            "weights_in": bool(self._weights_in()),
            "connected": bool(self.connected),
            "engine_state": getattr(self, "engine_state", "") or "",
            "started_at": self.engine_started_at or 0,
            "slots": self.slots,
            "mon": list(self.mon or []),
            "engine_ready_s": getattr(self, "engine_ready_s", None),
            "now": time.time(),
            "stale": stale,
        }

    # ---------- 概览页后台重绘：提交 / 后台计算 / 主线程贴图 ----------
    def _ov_submit(self, W, H, D):
        """提交一次概览重绘。返回 True 表示已走后台路径（调用方直接返回）。

        后台不可用（Tk 根建不出来）时返回 False，调用方退化为同步绘制。
        """
        if not _BG["ok"]:
            try:
                r = tk.Tk()
                r.withdraw()
                _BG["root"] = r
                _BG["ok"] = True
            except Exception:
                return False
        # 第一帧强制同步画。后台线程量不了字宽（没有 Tcl），只能查主线程预建
        # 的逐字符宽度表；同步画一遍才会把概览用到的字体全部建表，之后的后台
        # 绘制才是精确的。代价是启动时主线程多画一帧（实测冷绘 ~140ms），
        # 发生在窗口刚出现的那一刻，看不见。
        if not getattr(self, "_ov_fonts_ready", False):
            self._ov_fonts_ready = True
            return False
        self._ov_seq = getattr(self, "_ov_seq", 0) + 1
        seq = self._ov_seq
        # _ov_scroll_top 不在这里记：此处还没开始画，画布可能还没布局（高度 1），
        # 要等后台结果回来、_ov_on_ready 在主线程时再取（那时画布已定型）。
        self._ov_wh = (W, H)
        app = self

        def work():
            try:
                with _BG["lock"]:
                    if seq != app._ov_seq:
                        return                      # 已被更新的请求取代
                    painter = SC(None, record=True)
                    app._draw_ov_body(None, W, H, D, _ov_painter=painter)
                app._ui(app._ov_on_ready, seq, painter.ops, W, H)
            except Exception:
                app._ui(app._ov_fallback_sync, seq, D)

        try:
            threading.Thread(target=work, daemon=True).start()
            return True
        except Exception:
            return False

    def _ov_fallback_sync(self, seq, D):
        if seq != getattr(self, "_ov_seq", 0):
            return
        # 同步路径直接画在真画布上，没有"记录 + id"的对应关系：禁用增量更新。
        # 同时作废仍在续贴的旧帧批次（_ov_ops 置 None 后 _ov_pump 的 is 检查会中止它），
        # 否则它会把旧 item 续贴到刚全量重画好的画布上，接着 find_all 覆盖 _ov_cur_ids。
        self._ov_prev_ops = None
        self._ov_prev_ids = None
        self._ov_cur_ids = None
        self._ov_ops = None
        self._ov_pumping = False
        try:
            cv, W, H = self.cv_ov, self._ov_wh[0], self._ov_wh[1]
            self._draw_ov_body(SC(cv), W, H, D, None)
        except Exception:
            pass

    def _ov_paint_async(self, seq, ops, W, H):
        """主线程：把后台算好的 item 记录贴到真画布（分帧续贴）。

        关键：**不先 delete("all")**。旧帧留在画布上，新帧的分批 item 画在
        越上层（同一批内按顺序，全部在旧 item 之上）；全部贴完再统一删掉旧帧。
        这样即使续贴被降频的事件循环拖成几帧，画布上始终是「完整的上一帧」
        而不是一块被挖空的半边黑花屏（用户截图里的症状）。
        """
        if seq != getattr(self, "_ov_seq", 0):
            return                      # 已有更新的重绘排着，这份作废
        if not App._alive(self.cv_ov):
            return
        try:
            cv = self.cv_ov
            self._ov_wh = (W, H)
            # 形状没变（类型序列一致）就只换真正变了的 item：数字在跳时不必
            # 整页 ~650 个 item 全删全建 —— 那正是"概览一直在刷新"的观感来源。
            prev_ops = getattr(self, "_ov_prev_ops", None)
            prev_ids = getattr(self, "_ov_prev_ids", None)
            if (prev_ops is not None and prev_ids is not None
                    and not getattr(self, "_ov_pumping", False)
                    and len(prev_ids) == len(prev_ops) and prev_ops and ops):
                if self._ov_apply_diff(ops, prev_ops, prev_ids):
                    return
            # 旧 item 集合：贴完一轮后把本帧 id 记在 self._ov_cur_ids，下轮直接
            # 复用；第一次（还没有记录）才查一次画布。
            cur = getattr(self, "_ov_cur_ids", None)
            if cur is not None:
                self._ov_old = tuple(cur)
            else:
                try:
                    self._ov_old = tuple(cv.find_all()) if hasattr(cv, "find_all") else ()
                except Exception:
                    self._ov_old = ()
            self._ov_ops = ops
            self._ov_i = 0
            self._ov_ids = []              # 与 ops 逐条对齐的 item id（configure 等无 id）
            self._ov_pump(ops)
        except Exception:
            pass

    def _ov_apply_diff(self, ops, prev_ops, prev_ids):
        """增量更新：只动真正变了的 item。

        · 形状没变（条数与类型序列一致）：原地改 coords + itemconfigure，z 序不变；
        · 形状变了（某个区块多/少几条）：按公共前后缀切出"变化段"，只删建那一段；
        · 变化段里若有底板类图形（原地重建会盖住文字）：返回 False 交给全量重画。
        """
        cv = self.cv_ov
        n_old, n_new = len(prev_ops), len(ops)
        same_shape = (n_old == n_new
                      and [o[0] for o in prev_ops] == [o[0] for o in ops])
        new_ids = [None] * n_new
        changed = 0
        if same_shape:
            for i, (kind, args, kw) in enumerate(ops):
                if not kind.startswith("create_"):
                    if prev_ops[i] != (kind, args, kw):
                        return False
                    new_ids[i] = prev_ids[i]
                    continue
                if prev_ops[i] == (kind, args, kw):
                    new_ids[i] = prev_ids[i]
                    continue
                oid = prev_ids[i]
                if oid is None:
                    return False
                if prev_ops[i][0] == kind and kind != "create_image":
                    try:
                        if kind == "create_text":
                            cv.coords(oid, args[0], args[1])
                        else:
                            cv.coords(oid, *args)
                        cv.itemconfigure(oid, **kw)
                        new_ids[i] = oid
                        changed += 1
                        continue
                    except Exception:
                        pass                # 原地改不了（只读选项等）：删了重建
                try:
                    cv.delete(oid)
                except Exception:
                    pass
                try:
                    new_ids[i] = self._ov_create_one(cv, kind, args, kw)
                except Exception:
                    new_ids[i] = None
                changed += 1
        else:
            p = 0
            while p < n_old and p < n_new and prev_ops[p] == ops[p]:
                p += 1
            s = 0
            while (s < n_old - p and s < n_new - p
                   and prev_ops[n_old - 1 - s] == ops[n_new - 1 - s]):
                s += 1
            for i in list(range(p, n_old - s)) + list(range(p, n_new - s)):
                src = prev_ops[i] if i < n_old else ops[i]
                k = src[0]
                if k.startswith("create_") and k not in ("create_text", "create_line"):
                    return False            # 底板类图形：整页重画更稳
            for i in range(p):
                new_ids[i] = prev_ids[i]
            for j in range(s):
                new_ids[n_new - 1 - j] = prev_ids[n_old - 1 - j]
            for i in range(p, n_old - s):
                try:
                    if prev_ids[i] is not None:
                        cv.delete(prev_ids[i])
                except Exception:
                    pass
                changed += 1
            for i in range(p, n_new - s):
                kind, args, kw = ops[i]
                try:
                    new_ids[i] = self._ov_create_one(cv, kind, args, kw)
                except Exception:
                    new_ids[i] = None
                changed += 1
        self._ov_diff_last = changed
        bad = any(new_ids[i] is None and ops[i][0].startswith("create_")
                  for i in range(n_new))
        if bad:
            self._ov_prev_ops = None          # 有 item 没建成：下一帧老实全量重画
            self._ov_prev_ids = None
        else:
            self._ov_prev_ops = ops
            self._ov_prev_ids = tuple(new_ids)
            self._ov_cur_ids = tuple(x for x in new_ids if x is not None)
        try:
            top = self._scroll_top(cv)
            reg = None
            for _k, _a, _kw in reversed(ops):
                if _k == "configure" and _kw.get("scrollregion"):
                    reg = tuple(_kw["scrollregion"])
                    break
            # 写底层画布：SC.configure 会再乘一次 S，而记录已乘过（见 _ov_pump）
            raw = cv.cv if isinstance(cv, SC) else cv
            raw.configure(scrollregion=reg or (0, 0, self._ov_wh[0] * S, self._ov_wh[1] * S))
            self._scroll_restore(cv, top)
        except Exception:
            pass
        return True

    def _ov_create_one(self, cv, kind, args, kw):
        """按记录创建单个 item，返回它的 id（不认识的类型返回 None）。"""
        if kind == "create_text":
            return cv.create_text(args[0], args[1], **kw)
        if kind == "create_line":
            return cv.create_line(*args, **kw)
        if kind == "create_polygon":
            return cv.create_polygon(*args, **kw)
        if kind == "create_rectangle":
            return cv.create_rectangle(*args, **kw)
        if kind == "create_oval":
            return cv.create_oval(*args, **kw)
        if kind == "create_arc":
            return cv.create_arc(*args, **kw)
        if kind == "create_image":
            im = kw.get("image")
            if isinstance(im, tuple) and len(im) == 2 and hasattr(im[0], "convert"):
                pil, key = im
                cache = self.__dict__.setdefault("_ov_img_cache", {})
                ph = None
                if key is not None:
                    ph = _AA_CACHE.get(key)
                    if ph is not None and getattr(ph, "_pil", None) is not pil:
                        ph = None
                if ph is None:
                    ph = ImageTk.PhotoImage(pil)
                    try:
                        ph._pil = pil
                    except Exception:
                        pass
                    if key is not None:
                        _AA_CACHE[key] = ph
                        _AA_ORDER.append(key)
                        if len(_AA_ORDER) > _AA_MAX:
                            _AA_CACHE.pop(_AA_ORDER.pop(0), None)
                cache[str(ph)] = ph
                return cv.create_image(args[0], args[1], **dict(kw, image=ph))
            return cv.create_image(args[0], args[1], **kw)
        return None

    def _ov_pump(self, ops):
        """贴一批（≤12ms）。贴完统一设 scrollregion。"""
        if getattr(self, "_ov_ops", None) is not ops:
            return                      # 已被新帧接管：这条续贴作废，别往新帧里塞 id
        cv = self.cv_ov
        ids = self._ov_ids              # 本帧专属的 id 列表（按 ops 顺序对齐）
        i = self._ov_i
        n = len(ops)
        t0 = time.time()
        self._ov_pumping = True
        while i < n:
            kind, args, kw = ops[i]
            try:
                ids.append(self._ov_create_one(cv, kind, args, kw))
            except Exception:
                ids.append(None)
            i += 1
            if (i & 7) == 0 and (time.time() - t0) > 0.012:
                break
        self._ov_i = i
        # 新一轮重绘开始（_ov_paint_async 把 self._ov_ops 换成新列表）时，
        # 旧批次的续贴必须中止，否则会把旧图贴到新画布上。
        if self._ov_ops is not ops:
            # 旧批次被新帧接管：id 与记录已经对不齐，禁用下一轮的增量更新。
            self._ov_pumping = False
            self._ov_prev_ops = None
            self._ov_prev_ids = None
            return
        if i < n:
            try:
                cv.after(1, lambda: self._ov_pump(ops))
            except Exception:
                pass
        else:
            try:
                old = getattr(self, "_ov_old", ())
                if old:
                    try:
                        cv.delete(*old)
                    except Exception:
                        pass
                # 记录本帧新建的 id：贴完后 find_all 一次即可（旧 item 已删，
                # 剩下的都是这一帧的；数量与 ops 相近）。下次直接复用，不再扫描。
                try:
                    self._ov_cur_ids = tuple(cv.find_all()) if hasattr(cv, "find_all") else ()
                except Exception:
                    self._ov_cur_ids = None
                self._ov_old = ()
                # 记下这一帧的记录与逐条对齐的 id：下一帧只有数字变化时走增量更新，
                # 不再整页 ~650 个 item 全删全建（那看着就是"一直在刷新"）。
                self._ov_prev_ops = ops
                self._ov_prev_ids = tuple(self._ov_ids)
                self._ov_pumping = False
                # 滚动位置要在换滚动区域**之前**取：旧帧完整留在画布上，
                # canvasy(0) 就是用户正看着的那一屏；换完区域再取读到的是
                # 被新区域夹过的值，用户滚到一半的位置就丢了。
                top = self._scroll_top(cv)
                # 滚动区域必须用这一帧**内容**的高度（_draw_ov_body 结尾记下的
                # configure 记录），不能用视口高。原来写成 (0,0,W,H)：内容比视口
                # 高时 yview 仍是 (0,1)，概览页就再也滚不动了 —— 专家分布那张卡
                # 被截在窗口外，读者既看不到也滚不到。
                reg = None
                for _k, _a, _kw in reversed(ops):
                    if _k == "configure" and _kw.get("scrollregion"):
                        reg = tuple(_kw["scrollregion"])     # 记录里已乘过 S
                        break
                # 这里必须写到底层 Tk 画布：cv 可能是 SC 包装，它的 configure
                # 会把 scrollregion 再乘一次 S，而记录里的坐标已经乘过 —— 变成 S²
                # （125% 缩放下滚动区域被放大 1.56 倍，下面留出大片空白、滚不到位）；
                # 也可能是裸 Canvas（_scroll_host 注册的页），裸的才能直接 configure。
                raw = cv.cv if isinstance(cv, SC) else cv
                raw.configure(scrollregion=reg or (0, 0, self._ov_wh[0] * S, self._ov_wh[1] * S))
                self._scroll_restore(cv, top)
            except Exception:
                pass

    def _ov_on_ready(self, seq, ops, W, H):
        """后台线程完成一次概览计算后回调入口（在主线程执行）。"""
        if seq != getattr(self, "_ov_seq", 0):
            return
        # 无论旧帧是没开始贴、贴到一半、还是已贴完：这一帧都直接接管。
        # 旧帧（若在画布上）会一直保留到新帧全部贴完才删（见 _ov_paint_async），
        # 所以不会出现空画布。旧帧若贴了一半，它的续贴因 _ov_ops 已被换掉
        # 会自己中止（见 _ov_pump 里的 `self._ov_ops is not ops`）。
        self._ov_paint_async(seq, ops, W, H)

    def _scroll_top(self, cv):
        try:
            return max(0.0, float(cv.canvasy(0)))
        except Exception:
            return 0.0

    def _scroll_restore(self, cv, top):
        """重绘后还原滚动位置。内容不足一屏时一律回到顶部。

        之前直接用 top/total 做 yview_moveto：当画布内容比视口矮时，
        Tk 允许负偏移（yview_moveto 传 0 也可能落在负坐标上），于是
        「概览顶部一片空白、还能往上滑」——滚到负区就再也回不到内容。
        这里把偏移夹在 [0, max(0, total - 视口高)] 内，短内容直接归零。
        """
        try:
            parts = [float(v) for v in str(cv.cget("scrollregion")).split()]
            total = parts[3] if len(parts) == 4 else 0.0
            view = float(cv.winfo_height())
            limit = max(0.0, total - view)
            if limit <= 0:
                cv.yview_moveto(0.0)
                return
            cv.yview_moveto(max(0.0, min(1.0, float(top) / limit)))
        except Exception:
            pass

    def _scroll_set(self, cv, top):
        """把滚动容器定位到绝对偏移 top（canvas 坐标）。

        Tk 的 yview moveto(f) 把 f 当作「占 scrollregion 总高的比例」：
        实测 total=1000、视口 200 时 moveto(0.25) → canvasy(0)=248，
        也就是 top = f * total（到末尾时再被夹到 total - 视口）。
        """
        try:
            parts = [float(v) for v in str(cv.cget("scrollregion")).split()]
            total = parts[3] if len(parts) == 4 else 0.0
            view = float(cv.winfo_height())
            if total <= 0 or view <= 0:
                return
            top = max(0.0, min(max(0.0, total - view), float(top)))
            cv.yview_moveto(top / total)
            got = float(cv.canvasy(0))
            if abs(got - top) > 1.5:
                cv.yview_moveto(max(0.0, min(1.0, (got + (top - got)) / total)))
        except Exception:
            pass

    def _sync_scroll_page(self, cv=None):
        """把滚动容器的 window item 高度对齐到内容高度。

        页面内容是动态重建的（切版本、重扫、自检回来），而 inner 的 <Configure>
        只在它自己的尺寸变化时才触发 —— 高度被 item 钉住时永远不触发，于是
        item 停在视口高、内容被挤扁（实测：引擎页的版本列表画布高度变成 1，
        整块不显示），内容变矮时 scrollregion 又不更新，页面底部留一截空白。
        """
        try:
            c = cv if cv is not None else getattr(self, "cv_" + str(self.tab), None)
            ent = (getattr(self, "_scroll_frames", None) or {}).get(c)
            if not ent:
                return
            fr, win = ent
            h = int(c.winfo_height())
            if h < 2:
                return
            want = max(int(fr.winfo_reqheight()), h)
            try:
                cur = int(c.itemcget(win, "height") or 0)
            except Exception:
                cur = -1
            if cur != want:
                c.itemconfigure(win, height=want)
            bbox = c.bbox("all")
            if bbox:
                c.configure(scrollregion=(0, 0, bbox[2], bbox[3]))
        except Exception:
            pass

    def _anchor_begin(self, w=None):
        """记下某个控件当前在屏幕上的位置，重排后用它把视口拉回原处。

        卡片高度一变（切版本会重建配置/模型文件卡、重画版本列表），下方的
        内容整块跟着上下移动，而滚动偏移不动 —— 用户看到的就是「点一下页面
        跳一下」。只有控件此刻在视口里才记，不在就不动滚动条。
        """
        try:
            w = w or getattr(self, "ev_cv", None)
            cv = getattr(self, "cv_" + str(self.tab), None)
            if w is None or cv is None or not App._alive(w):
                return None
            if not w.winfo_ismapped():
                return None
            top = int(cv.winfo_rooty())
            y = int(w.winfo_rooty())
            if y < top or y > top + int(cv.winfo_height()):
                return None
            return (cv, w, y)
        except Exception:
            return None

    def _anchor_end(self, st):
        if not st:
            return
        cv, w, y0 = st
        try:
            # 每一步都要先让几何结算完再量：window item 的高度是我们在
            # _sync_scroll_page 里改的，改完必须再走一次 idle，内层的 pack 才会
            # 把下方内容挪到位 —— 少这一拍量到的就是旧位置，补偿量算成 0。
            for _ in range(3):
                self.root.update_idletasks()
                self._sync_scroll_page(cv)
                self.root.update_idletasks()
                d = int(w.winfo_rooty()) - y0
                if abs(d) < 1:
                    break
                self._scroll_set(cv, float(cv.canvasy(0)) + d)
            self.root.update_idletasks()
        except Exception:
            pass

    def draw_top(self):
        # 状态机优先于快照：正在停 / 正在起 / 用户亲手停掉，这三种情形下
        # 即使 self.M 还留着上一帧（清队列与重绘之间有一帧间隙），也不能
        # 继续印「就绪 · 旧模型」。实测点「停止」后 0.6 秒顶栏仍写着就绪，
        # 用户看到的就是"点了没反应"。
        if getattr(self, "_restarting", False):
            self._dot("warn")
            self.stline.configure(text=tr("top.engRestarting"))
            return
        if self.engine_state == "stopping":
            self._dot("warn")
            self.stline.configure(text=tr("top.engStopping"))
            return
        if self.engine_state in ("starting", "running") and not self.engine_ready_s:
            sec = int(time.time() - (self.engine_started_at or time.time()))
            self._dot("warn")
            txt = tr("top.engStarting", sec=sec)
            if self.engine_last_cmd:
                txt += f"   {self.up.base}"
            self.stline.configure(text=txt)
            return
        M = self.M
        if not M:
            # 没有快照时也要把顶栏说清楚，不能留着上一次的文字。
            if self.engine_stop_req.is_set() and self.local:
                self._dot("gray")
                self.stline.configure(text=tr("top.engStopped"))
            elif not self.connected:
                self._dot("err")
                self.stline.configure(text=tr("top.unreachable", url=self.up.base))
            return
        eng = M.get("engine") or {}
        live = M.get("live") or {}
        models = M.get("models") or []
        loaded = next((m for m in models if (m.get("status") or {}).get("value") == "loaded"), None)
        loading = next((m for m in models if (m.get("status") or {}).get("value") in ("loading", "starting")), None)
        state = live.get("state", "idle")
        busy = state in ("reading", "generating")
        # 顶栏是用户第一眼看的，也是"未加载 / 就绪"这两个词唯一出现的地方。
        # 之前它只认 models[].status，而 /v1/models 在主循环里可能还没拉到 ——
        # 于是模型页已经显示"未加载"、顶栏却还在报旧模型名。统一走 _weights_in()。
        loaded = loaded if self._weights_in() else None
        self._dot("warn" if (loading or busy) else ("on" if loaded else "err"))
        if not loaded and not loading and self.engine_state in ("starting", "running"):
            # 引擎进程在，但引擎的 /v1/models 还没报 loaded：权重正在进显存/内存。
            # 这一步在本机要 18-20 秒，必须给出秒表，否则看起来像卡死。
            sec = int(time.time() - (self.engine_started_at or time.time()))
            txt = tr("top.engStarting", sec=sec)
            if self.engine_last_cmd:
                txt += f"   {self.up.base}"
        else:
            word = tr("top.loading") if loading else (tr("top.ready") if loaded else tr("top.unloaded"))
            # 模型名 + 上下文长度一起给：只说"就绪"用户不知道在跑哪一个、
            # 支持多长的上下文，这两个是他最需要一眼确认的信息。
            # 模型名以 /v1/models 里 status=loaded 的条目为准。
            # 启动器自己的 status 接口可能滞后，正是它造成"启动了也不知道跑的是哪个"。
            name = model_display((loaded or {}).get("id") or eng.get("model")) or tr("top.nomodel")
            # context_length 在模型条目上；engine 上可能没有，回落到已加载模型
            ctx = (eng.get("context_length") or eng.get("n_ctx")
                   or (loaded or {}).get("context_length")
                   or ((loaded or {}).get("meta") or {}).get("n_ctx"))
            if loaded and ctx:
                try:
                    name += f" · ctx {int(ctx):,}"
                except Exception:
                    pass
            txt = word + " · " + name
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
        # 只有第一次（画布还没被布局过）才需要 update_idletasks 逼出真实尺寸。
        # 每帧都调会触发整棵控件树重排：预建 13 页后切回概览，一次就是 280 ms，
        # 连切三次两秒多 —— 这就是"首次打开要等一会儿"的直接原因。
        w = cv.winfo_width()
        if w <= 1:
            try:
                cv.update_idletasks()
            except tk.TclError:
                pass
            w = cv.winfo_width()
        # 用画布自身的物理宽度换算逻辑宽度：侧栏占掉一栏后，内容区比窗口窄，
        # 若按 root 宽度画，卡片会超出可视区被裁掉（右边的 Context / Prefill 就是这么丢的）。
        w = w / S
        if w < 400:
            w = (self.root.winfo_width() - (2 * G.PAGE + 12) * S) / S
        # 再扣掉滚动容器的右侧留白：内层 Frame 是 e.width - _SCROLL_GUTTER，
        # 而画布里的卡片是按这里的 W 画的。不扣会出现"卡片比内层宽"，
        # 最右一列的小字（如「配置 3」）正好被裁掉半个字。
        w -= _SCROLL_GUTTER
        return max(w, 400), max(cv.winfo_height() / S, 300)

    # ---------- 概览 ----------
    def draw_ov(self):
        """概览：一级「运行状态」→ 二级「性能趋势 / 专家去向」。

        顶部一条指标带报"此刻引擎在做什么、有多快、今天省了多少"；
        趋势与专家去向降为二级卡片。模型/运行参数在「模型」「引擎」页，
        累计在「服务」页，概览不再重复 —— 原「引擎详情」整张卡已移除。

        重活拆出去：_draw_ov_body 整个函数在后台线程的「影子画布」上跑
        （只记录 item 参数，不碰真 Tk），主线程只把记录分批贴到真画布
        （每帧 ≤12ms）。主线程不再被 ~570 个六边形的建/删拖住。
        """
        cv = self.cv_ov
        W, H = self._canvas_size(cv)
        D = self._draw_ov_data()
        # 引擎一启动，live 数字每秒都在变；整页 ~570 个 item 全量重画只为一个数字，
        # 观感就是"概览一直在刷新"。数据没变就不画，有变化也最多 2 秒一帧
        # （切页 / 窗口变形走 force，不受这个限制）。
        sig = self._ov_sig(D, W, H)
        # 「必须立刻画」只有三种情况：刚切到概览、窗口变形、画布被重建（换语言/主题）。
        # 其余一律按数据变化 + 2 秒底线走 —— 后台轮询每次都 force 重画的话，
        # 概览就是"一直在刷新"。
        need = (getattr(self, "_ov_last_tab", None) != self.tab
                or getattr(self, "_ov_last_wh", None) != (W, H)
                or getattr(self, "_ov_last_cv", None) is not cv)
        last = getattr(self, "_ov_last_sig", None)
        if last is not None and not need:
            if sig == last:
                return                      # 一点没变，重画就是白刷
            if time.time() - getattr(self, "_ov_last_at", 0.0) < 2.0:
                return
        self._ov_last_sig = sig
        self._ov_last_at = time.time()
        self._ov_last_wh = (W, H)
        self._ov_last_tab = self.tab
        self._ov_last_cv = cv
        if need:
            # 画布换过 / 变形过：上一帧的 id 与记录不能再用，强制走一次全量。
            self._ov_prev_ops = None
            self._ov_prev_ids = None
            self._ov_cur_ids = None
        if self._ov_submit(W, H, D):
            return
        # 同步路径直接往真画布上画，坐标是逻辑像素，必须自己包 SC；
        # 后台路径用的是 _ov_paint_async 重放已乘过 S 的记录。
        self._draw_ov_body(SC(cv), W, H, D)

    def _ov_sig(self, D, W, H):
        """概览这一帧的数据签名（含画布尺寸：窗口变形必须重画）。

        故意不含 D["now"]：它是 time.time()，带上就等于"每帧都变"，节流直接失效。
        """
        try:
            d = {k: v for k, v in D.items() if k != "now"}
            return repr([W, H, d])
        except Exception:
            return repr(id(D))

    def _draw_ov_body(self, cv, W, H, D, _ov_painter=None):
        # painter 非空：在「影子画布」上跑（后台线程）——所有 create_* 只记录
        # 参数，不碰任何 Tk 对象（真画布由主线程 _ov_replay 按记录重放）。
        painter = _ov_painter
        rec = painter is not None
        if rec:
            cv = painter

        # ---------------- 一级：运行状态 ----------------
        models = D["models"]
        eng = D["eng"]
        live = D["live"]
        reqs = D["reqs"]
        r0 = D["r0"]
        tt = D["totals"]
        cv_ = D["conv"]
        h = D["hist"]
        dec_h = D["dec_h"]
        pre_h = D["pre_h"]
        P_ = G.PAD
        cv.delete("all")
        loaded = next((m for m in models
                       if (m.get("status") or {}).get("value") == "loaded"), None)
        loading = next((m for m in models
                        if (m.get("status") or {}).get("value") in ("loading", "starting")), None)
        # "引擎到底装没装权重"只能看这两处：
        #   models[].status  == loaded / loading / unloaded
        #   live.state       == loaded / unloaded / reading / generating
        # 不能看 engine.* 的配置字段 —— 实测**卸载之后**引擎仍然上报
        #   model='qwen4-35b-a3b'  quant='NVFP4'  max_context=262144  expert_slots=2544
        # 这些是模型配置值，不是"权重现在在哪"。之前拿它们当依据，
        # 结果卸载后顶栏写「未加载」、主体卡片却写「就绪」+ 显示旧速率，
        # 一屏之内自相矛盾（本轮巡查查出的 P0）。
        # "引擎到底装没装权重"统一走 _weights_in()：它把三种状态源
        # （state 流的 live.state、/v1/models 的 status、都没拿到）收敛成一个布尔。
        # 之前这里各写一遍，概览页和模型页的判定就分裂了。
        weights_in = D["weights_in"]
        state = live.get("state") or "idle"
        busy = state in ("reading", "generating")
        if loading:
            s_txt, s_col = tr("top.loading"), C.ORANGE_T
        elif busy:
            s_txt = tr("top.reading") if state == "reading" else tr("top.generating")
            s_col = C.BLUE
        elif weights_in:
            s_txt, s_col = tr("top.ready"), C.GREEN_T
        else:
            s_txt, s_col = tr("top.unloaded"), C.GRAY

        hero_h = 168
        # engine_state 是**启动器自己的进程管理状态**（idle/starting/running/failed），
        # 与 weights_in（权重装没装）是两个维度：引擎可以在跑而模型没加载，
        # 这时用户的下一步是"加载"而不是"启动"。
        eng_state = D["engine_state"]
        # 右上角写"距上次请求多久"——顶栏同一行已经有 http://127.0.0.1:8080，
        # 一屏之内读到两遍同一个 URL 没有意义；这才是用户在这一栏真正想知道、
        # 别处又看不到的信息。
        # 注意：serving 在下面十几行才算出来，这里不能用它 ——
        # 用 weights_in 判断"有没有在跑"，语义相同且此刻已有值。
        #
        # 有请求正在跑时不能写"上次请求 N 前"：顶栏此刻正写着「生成中」，
        # 而这一角说"上次请求 3 分 29 秒前"—— 两条并排读就是对撞。
        # （实测：一条 20 秒的生成跑着，右上角照样写 3 分 29 秒前。）
        if busy:
            _hero_right = tr("ov.heroBusy")
        elif weights_in and r0 and r0.get("time"):
            _hero_right = tr("ov.lastAgo", t=dur(D["now"] - r0["time"]))
        else:
            # 没发过请求就写清"为什么这一格是空的"。原来这里钉死"本机接入点 ·
            # 端口 8080"：用户把引擎改到别的端口后，这一角照样写 8080，
            # 跟顶栏的真实地址对着干。
            _hero_right = tr("ov.heroHint")
        hero_y0 = card(cv, 0, 0, W, hero_h, tr("ov.status"), tr("ov.statusSub"),
                       right=_hero_right)

        sl = live.get("slots") or {}
        # 只有引擎真的在服务时才允许显示速率。否则顶栏写着"未加载/加载中"，
        # 四格指标里却挂着上一次请求的 53.8 tok/s，用户没法判断这个数是
        # 现在测到的还是历史残留 —— 宁可不给数，也不能给错的数。
        serving = bool(weights_in) and not loading
        stale = bool(D.get("stale"))
        show = serving or stale      # 引擎停了也把上一轮的趋势/专家留着
        dec = pre = None
        pre_short = False
        # 未发版：pre_long 在 v1.2.9 的「上次请求」改版里被删了定义，但指标格里的
        # 「~」前缀还在引用它 —— `pre_short or pre_long` 会对**任何** serving 状态
        # 的后台重绘抛 NameError（预填充格取值那一刻）。异常被 _ov_submit 吞掉后
        # 那次重绘整个失败，走同步兜底在半空的旧画布上直接重画，观感就是「发问
        # 那一刻概览整个消失、再重新刷出来」。这里把定义补回来：预填充正在读入的
        # 是超长 prompt（>32k）时才加 ~。
        pre_long = False
        if serving:
            if pre is not None and (live.get("prompt_tokens") or 0) > 32768:
                pre_long = True
            # 解码回退：state 记录有 decode_tok_s；monitor 记录没有，只有 timings
            # 里的 predicted_per_second（同一口径：生成速度 tok/s）。只认前一个的话，
            # 某些记录形态下主值会空成 "–"，副行却有数 —— 同样读不通。
            _r0_dec = 0.0
            if r0:
                _r0_dec = (r0.get("decode_tok_s")
                           or (r0.get("timings") or {}).get("predicted_per_second") or 0)
            dec = live.get("tok_s") if (live.get("tok_s") or 0) > 0 else (_r0_dec if _r0_dec > 0 else None)
            pre = live.get("prefill_tok_s_mean") if state_reading(live) else None
            # 回退到历史请求时，必须报**这条请求的真实有效吞吐**：
            # 有效预填 = (prompt_tokens - reused) / prompt_ms。
            # 上一条 111179 tok 用 26474 ms 是本机把 111k 上下文一次性灌进去，
            # 算出来 4200 tok/s —— 那是超长 prompt 的批量吞吐，不是"当前速度"，
            # 挂在指标格里会让人以为日常预填有 4k tok/s。
            # 但也不能因此改成"reused 也算进去"（那会把命中缓存的 108 tok/s 算成
            # 24 tok/s）。正确做法是照算，同时用 ~ 标出"这是单次样本，不是稳态"。
            # 这一段原来会**无条件**把 pre 算成 (prompt − reused)/prompt_ms。
            # 它已被下面「分档」那一段取代（那段会先找命中缓存的样本、找不到才留空），
            # 但因为它的条件 `if not pre and reqs` 排在前面，会把留空的决定再推翻成
            # 4302 —— 分档逻辑等于从未生效。此处只保留 lsub 的前置计算。
        # 上下文这一格原来写 `context / max_context`，而引擎实测这两个字段
        # 分别是 262144 与 262144 —— `context` 是**每槽位的上下文容量**，
        # 不是"已经用了多少"。于是界面上出现 `256k / 256k` 且进度条满格，
        # 读起来像"上下文已经用满了"，而实际上一次请求才吃了 34 个 token。
        # 引擎目前不报"当前占用"这个量（live 里没有对应字段），所以这一格只能
        # 诚实地报**容量**：每槽 context × 槽位数，副行给弹性上限。
        # 占用情况交给「槽位」页按 slot 看，那里有 per-slot 的真实数据。
        # 注意：ctx_slot 等值依赖下面的 tot，务必放在 tot 算完之后再取值。
        no_data = tr("ov.noReq") if not serving else None
        act = sl.get("active", eng.get("running", 0)) or 0
        tot = sl.get("total") or eng.get("batch_slots") or D["slots"]
        # 上下文容量（每槽 × 槽数）与弹性上限，等 tot 定下来再取。
        ctx_slot = (eng.get("context") or eng.get("max_context")) if serving else None
        ctx_ceil = eng.get("elastic_kv_ceiling") if serving else None
        queued = live.get("queued") or 0
        # ---------------- 指标格副行 ----------------
        # 未发版：两格副行改为显示「最快那一次」的速度与用时（用户要求）：
        #   解码   → 最快 N tok/s，那一次输出 M tok、生成用了 S s
        #   预填充 → 最快 N tok/s，那一次读入 M tok、读入用了 S s
        # 时间是该次请求的「生成耗时 / 读入耗时」（引擎 decode_ms / prompt_ms），
        # 不是请求总时长（总时长还包含排队与首字延迟）。
        # v1.3.x 中间版本曾改成「上次 N tok · S s」，用户看不懂时间含义，已改回。
        # 预填充只算未命中缓存的样本（命中时只读新增几个 token，速度虚高）；
        # 数据来自 engine 的 best.decode / best.prefill，缺省时从 requests 里算。
        _best = D.get("best") or {}
        _bd = _best_sample(reqs, _best, "decode")
        _bp = _best_sample(reqs, _best, "prefill")
        bsub = lsub = ""
        if serving and _bd is not None:
            _v, _ms, _n = _bd
            bsub = (tr("ov.bestDecode", v=num(_v, 1), n=kt(_n), s=num(_ms / 1000.0, 1))
                    if _ms else tr("ov.bestSpeed", v=num(_v, 1)))
        if serving and _bp is not None:
            _v, _ms, _n = _bp
            lsub = (tr("ov.bestPrefill", v=num(_v, 0), n=kt(_n), s=num(_ms / 1000.0, 1))
                    if _ms else tr("ov.bestSpeed", v=num(_v, 0)))
        # 三种情形写清楚（留白分不清"没数据"和"界面坏了"）：
        #   1. 引擎没加载          → "未加载 · 无实测数据"
        #   2. 在跑但没发过请求    → "尚无请求，发一条即可看到"
        #   3. 有历史数据          → 上面两行
        if not serving:
            bsub = lsub = tr("ov.needLoad", w=s_txt)
        elif not r0:
            bsub = lsub = tr("ov.idleNoReq")
        elif _bd is None:
            bsub = tr("ov.noBest")
        elif _bp is None:
            lsub = tr("ov.noBest")

        # 第一格报引擎自身状态。此前这里是「未加载」徽标 + 模型名，
        # 而顶栏同一行已经是"未加载 · Qwen4-35B-A3B"——同一信息读两遍，
        # 真正该被回答的"引擎进程起没起"反而在整个页面上找不到。
        # 注意：engine_state 是**启动器自己的进程管理状态**
        # （idle/starting/running/stopping/failed），与 weights_in（权重装没装）
        # 是两个维度：引擎可以在跑而模型没加载，这时下一步是"加载"不是"启动"。
        # 引擎"起没起"必须看**端口通不通**，而不是看"是不是我拉起的"。
        # 用户完全可能用别的窗口/脚本先起了引擎，再打开启动器接管；
        # 这时 engine_state 仍是 idle，但引擎明明在跑。
        # 之前只看 engine_state，第一格就报"未启动"，而顶栏同时写着
        # "加载中"—— 一屏之内两处打架。
        reachable = bool(D["connected"])
        if reachable and eng_state in ("starting", "restarting"):
            c1_v = tr("ov.v.engStarting")
            sec = int(D["now"] - (D["started_at"] or D["now"]))
            c1_u, c1_s, c1_c = "", tr("ov.v.engStartingSub", s=sec), C.ORANGE_T
        elif reachable:
            # 引擎在跑不等于模型在跑。副行必须把后半句补上，否则第一格「运行中」
            # 与顶栏「未加载」并排像两个结论（实测切页第一眼就读成矛盾）。
            _sub = (tr("ov.v.engUpSub") if serving
                    else (tr("ov.v.engUpLoading") if loading
                          else tr("ov.v.engUpUnloaded")))
            c1_v, c1_u, c1_s, c1_c = tr("ov.v.engUp"), "", _sub, C.GREEN_T
        elif eng_state in ("starting", "restarting"):
            sec = int(D["now"] - (D["started_at"] or D["now"]))
            c1_v, c1_u, c1_s, c1_c = tr("ov.v.engStarting"), "", tr("ov.v.engStartingSub", s=sec), C.ORANGE_T
        elif eng_state == "stopping":
            c1_v, c1_u, c1_s, c1_c = tr("ov.v.engStopping"), "", "", C.ORANGE_T
        else:
            c1_v, c1_u, c1_s, c1_c = tr("ov.v.engDown"), "", tr("ov.v.engDownSub"), C.GRAY

        # 今日省下（与「服务」页同一份阈值：today.money + 本地价格表）
        _savv, _savs, _savc = "–", tr("sav.noToday"), C.TEXT3
        try:
            _sv = _tk_backend.savings_daily(D["mon"] or [], None, 1,
                                            history=_tk_backend.usage_daily_load())
            _td = _sv.get("today") or {}
            _m = float(_td.get("money") or 0)
            if _td.get("reqs"):
                _savv = "¥%.2f" % _m
                _savc = C.GREEN_T
                _rn = int(_td.get("reqs") or 0)
                _savs = tr("sav.reqCount", n=_rn, s="" if _rn == 1 else "s")
            else:
                _savs = tr("sav.noToday")
        except Exception:
            pass

        metrics = (
            (tr("ov.m.engine"), c1_v, c1_u, c1_s, c1_c, 28),
            # 解码用 BLUE_T 而不是 BLUE：#007AFF 压白卡只有 4.02:1、压 #F2F2F7
            # 只有 3.60:1。28px 粗体算"大号文字"能过 3:1，但趋势面板右上角那个
            # 13px 的同色数字就不够了（要 4.5:1）。规则统一成：曲线用语义原色，
            # 凡是要读的字一律用 *_T 加深版（与 chip() 同一套）。
            (tr("ov.decode"), num(dec, 1), "tok/s", bsub,
             C.BLUE_T if serving else C.TEXT3, 28),
            # 预填充样本太短（<512 token）时加 ~：短 prompt 的读数偏乐观，
            # 但比留一个「—」被误读成"引擎没处理过任何东西"要好。
            # 超长 prompt（>32k）的值同时加 ~ 并把副行换成来源说明，
            # 避免 4200 tok/s 被当成日常速度。
            # 预填充与解码在两处卡片里必须同色：趋势面板原来给预填充用绿、运行状态
            # 那格却用黑，同一个指标在同一屏上换颜色。青色（TEAL_T 5.10:1）在这里
            # 只表示"预填充"，把绿留给「状态正常 / 今日省下」。
            (tr("ov.prefill"),
             ("~" + num(pre, 0)) if (pre is not None and (pre_short or pre_long))
             else num(pre, 0), "tok/s", lsub, C.TEAL_T if serving else C.TEXT3, 28),
            # 报容量，不报"已用"：引擎没有这个量（见上面 ctx_slot 处的说明）。
            # 主值 = 每槽 context，单位行写 × 槽数，副行给弹性上限。
            # 副行只在**上限真的比当前容量高**时才写「可弹性扩到 X」：本机实测
            # 两个字段都是 262144，写出来就成了「256k，可弹性扩到 256k」——
            # 一句话里同一个数说两遍，读起来像程序出错了。这时改成说清
            # "已经到顶"，同样是一条信息。
            (tr("ov.m.ctx"), kt(ctx_slot),
             (f"× {tot}" if (ctx_slot and tot and tot > 1) else "tok") if ctx_slot else "",
             (tr("ov.ctxCeil", v=kt(ctx_ceil))
              if (ctx_ceil and ctx_slot and ctx_ceil > ctx_slot) else
              (tr("ov.ctxAtCeil") if (ctx_ceil and ctx_slot and serving) else
               ("" if serving else no_data))),
             C.TEXT if serving else C.TEXT3, 28),
            # 第 5 格 = 今日省下（替代原「槽位」格：槽位有专门的「槽位」页，不重复）。
            # 与「服务」页的省钱统计同源：同一份 self.mon + 本地价格表。
            # 没有请求时留「–」而不是 ¥0.00 —— 0 会被读成"今天确实只花了 0"，
            # 实际是还没有记录。
            (tr("sav.title"), _savv, "", _savs, _savc, 28),
        )

        # 均分。格数必须取自 metrics 自身：之前是"4 格时代"留下的常数 4，
        # 加了引擎那一格之后变成 5 格却仍按 4 分摊，第 5 格整个画到画布之外 ——
        # 表现为"槽位那一格凭空消失"。由数据自己决定格数就不会再犯。
        avail = W - 2 * P_
        cw = avail / len(metrics)
        for i, (lbl, val, unit, sub, col, sz) in enumerate(metrics):
            cx = P_ + i * cw
            # 数值+单位与副行都要过宽度约束，否则长上下文（如 262144 tok）
            # 或"未加载 · 无实测数据"会和下一格的分隔线叠在一起。
            # 注意：副行的截断必须与**实际绘制字号**一致 —— 之前调用处按 11pt
            # 截断、metric_cell 内部却用 12pt 画，11pt 算出的"安全长度"在 12pt
            # 下仍然越界 22px。现在统一交给 metric_cell 用同一个 maxw 处理。
            # 未发版：解码/预填充两格的副行改成「最快 N tok/s · M tok 用时 S s」，
            # 而 S 是那一次请求的生成/读入耗时（引擎 decode_ms / prompt_ms），
            # 不是整条请求的总时长。副行后面留不下解释，再补一行小注。
            _note = ""
            if i == 1 and serving and _bd is not None:
                _note = tr("ov.noteDec")
            elif i == 2 and serving and _bp is not None:
                _note = tr("ov.notePre")
            metric_cell(cv, cx, hero_y0, lbl, val, unit, sub, col, sz,
                        maxw=cw - 20, note=_note)
            # 分隔线放在每格左缘（第 0 格除外），不放在右缘：
            # 放右缘时第 4 格的线会正好压在卡片内边距上，而且"共 4 格就画 3 条线"
            # 需要额外判断 —— 用左缘就自然成立。
            if i:
                # 分隔线要覆盖**整格高度**（小标题 → 副行），不能只画数值那一段。
                # 原来从 y=70 画到 y=140：标题基线在 68、行盒上缘约 60，于是线
                # 从标题下方"半空插下来"，看着像一根悬空的短棍。
                # 现在从标题区上沿画到卡片内容底，与卡片内边距对齐。
                cv.create_line(cx - G.GAP / 2, hero_y0 - 12, cx - G.GAP / 2,
                               hero_y0 + 76, fill=C.SEP)
        # ---------------- 二级：性能趋势 ----------------
        y = hero_h + G.GAP
        # 176 = card 内容区 80（标题行）+ 面板 78 + 底部内边距 18。
        # 面板从 74 抬到 78 是为了给"近 60 秒采样"这句横轴说明留出**上下各 5~7px**：
        # 曲线末端圆点会向下探出 4px，贴着面板底边时这句字会被挤成一条贴边的小字。
        trend_h = 176
        y0 = card(cv, 0, y, W, trend_h, tr("ov.trend"),
                  tr("ov.trendSub") + (" · " + tr("ov.staleNote") if stale else ""))
        pw = (W - 2 * P_ - G.GAP) / 2
        panels = (
            (tr("ov.decode"), dec_h, C.BLUE, num(dec, 1), dec),
            (tr("ov.prefill"), pre_h, C.TEAL_T, num(pre, 0), pre),
        )
        for i, (lbl, dat, col, now, now_raw) in enumerate(panels):
            px = P_ + i * (pw + G.GAP)
            round_rect(cv, px, y0, px + pw, y0 + 78, G.R_CTRL, C.BG)
            cv.create_text(px + 12, y0 + 12, text=lbl, anchor="w",
                           font=F(12, "bold"), fill=C.TEXT2)
            cv.create_text(px + pw - 12, y0 + 12, text=now, anchor="e",
                           font=F(13, "bold"),
                           fill=_text_color_of(col) if serving else C.TEXT3)
            # 引擎空闲时 tok_s 历史是一串真实的 0（没在生成），不是"没数据"。
            # 这时右上角明明挂着 52.4，图里却写"等待数据"，一格里两种说法打架。
            # 判据改成"主值有没有数"：主值有数 → 全零曲线照画（它就是空转的真相）；
            # 主值也没有 → 才是真的没数据。
            #
            # 必须判**原始数值**而不是格式化后的字符串：num() 缺值时给的是
            # en dash「–」，而这里原来拿 em dash「—」去比，永远比不中 ——
            # 于是主值明明是「–」，图里却写「当前值见右上」，自己跟自己对撞。
            has_now = bool(show and isinstance(now_raw, (int, float)))
            # 历史里有非零点才画曲线。
            #
            # 不能只看 has_now：主值 70.6 与历史全 0 会同时成立（刚启动、
            # 或最近 60 秒确实没生成但上一轮留下了主值）。这时进 keep_zero
            # 分支，sparkline 会在图里写「这段时间没有生成」——
            # 与同一格右上角的 70.6 直接对撞，是全页最刺眼的一处矛盾。
            #
            # 现在把两种情况分开：
            #   有非零历史 → 画曲线（哪怕末端是 0，曲线本身就是真相）
            #   无历史     → 只写一行说明，且文案不否认右上角那个数
            hs = [v for v in (dat or []) if isinstance(v, (int, float)) and v > 0]
            has_hist = bool(show and len(dat or []) >= 2 and hs)
            if has_hist:
                sparkline(cv, px + 12, y0 + 24, pw - 24, 28, dat, col,
                          keep_zero=True)
                # 横轴：60 个采样点，每秒一个。不标时间的话，"峰值在中间偏左"
                # 这种最该被读出来的信息（上一轮请求发生在什么时候）就读不到。
                # 必须写在图**下面**而不是图里：原来钉在图内右下角，曲线一抬起来
                # 就从字上穿过去（实测预填充图的绿线正好压住这行字）。放在标签
                # 那一行也不成 —— tw() 是按比例估宽，中文粗体实测偏窄，
                # 「预填充」后面会直接贴上这行字。
                cv.create_text(px + pw - 12, y0 + 66, anchor="e", font=F(11),
                               fill=C.TEXT3, text=tr("ov.win60"))
            else:
                # 三种空态必须分清，混着写就是自相矛盾：
                #   有主值、无曲线   → 「近 60 秒无采样 · 当前值见右上」（右上确实有数）
                #   无主值、有过请求 → 「近 60 秒无采样」（不能说"见右上"，那里是「–」）
                #   从没发过请求     → 「尚无请求 · 发送请求后显示 60 秒速度曲线」
                #
                # 补一条极淡的基线：空着的 78px 面板只剩一行字，读起来像"图坏了"
                # 而不是"还没有数据"。有基线在，形状上就说明这里本该有曲线。
                cv.create_line(px + 12, y0 + 52, px + pw - 12, y0 + 52,
                               fill=C.SEP, width=1)
                cv.create_text(px + 12, y0 + 38, anchor="w", font=F(12),
                               fill=C.TEXT3,
                               text=(tr("ov.trendIdleNoHist") if has_now
                                     else (tr("ov.trendIdleNoVal") if (serving and r0)
                                           else (tr("ov.trendIdle") if serving
                                                 else tr("ov.trendNeedLoad")))))

        # ---------------- 二级：专家去向 ----------------
        y += trend_h + G.GAP
        em = {"tier": D["tier"], "routed": D["routed"], "total": D["total"]}
        tier = em.get("tier") or []
        routed = em.get("routed") or []
        # 576 格排成 48×12：与原版面板接近的横宽比，
        # 整块点阵一屏看得全，不用滚下去数格子。
        cols_n, rows_n = 48, 12
        # 只要引擎给了格点就画，不要求格数正好等于 列×行。
        # 之前写死 `== cols*rows`，改一次排布（576 → 56×10）整块点阵就消失了，
        # 属于把布局参数和数据耦合在一起。现在按实际格数排，末尾不足一行留空。
        #
        # 但"有格点"不等于"有权重分布"：未加载 / 加载中时引擎照样吐出 576 个
        # tier 值（全是残留配置），照画就是卡片正中横着一条灰板，什么信息都没有。
        # 这块板的语义是"权重此刻在各层怎么排"，所以必须 gate 在 serving 上。
        # 阈值按「48×12 的行列容量」放宽到 16 倍：真实数据 5440 格是 48×114 排布，
        # 原来写成 `len(tier) <= cols_n * rows_n`（576）会把整块点阵静默隐藏。
        has_map = bool(show) and bool(tier) and (len(tier) <= max(1, (cols_n * rows_n) * 16))
        # 不限制上限：tier 比容量大就多排几行（cols 会自动增大），上面 max() 只是防空。
        if has_map and len(tier) > (cols_n * rows_n) * 16:
            has_map = True
        cell_h, cell_gap = 10, 2

        # 几何只有一处定义，卡片高度由内容**逐段累加**得出，不能估。
        #
        # card() 返回的 y0 是**内容区起点**（卡片顶 + PAD16 + 4 + 标题22 + 副标题18 + 线4 + S3 16 = 顶 + 80）。
        # 内容区偏移**绝不能写负数** —— 早期 `_y_desc = -10` 让 12px 字（上探 8）
        # 的视觉顶落在 y0-2，而发丝线在 y0+4，于是文字被一条灰线穿过。
        #
        # 布局（全部相对 y0）：
        #   y0+26      说明行（12px，视觉顶 y0+18，与发丝线净距 14px）
        #   y0+46      板面顶（说明行下探到 y0+35，留 11px）
        #   板面内：点阵在右、图例在左。板高默认 186（48 列铺 576 格是 12 行），
        #   窗口够高时按剩余高度重排列数并撑高，见下。
        _y_desc = 26
        _board_top = 46
        head = 80
        # 几何必须在画卡片之前定死：card() 的高度要用 expert_h，expert_h 取决于
        # 板高，板高又取决于列数 —— 顺序一倒，板子就只会按旧尺寸画。
        leg_w = 150
        grid_x0 = P_ + leg_w + 14
        grid_x1 = W - P_ - 12
        grid_w = max(120, grid_x1 - grid_x0)
        # 板子默认 186 高；窗口够高就撑到剩余高度 —— 1080p 上首屏下半截会留
        # 一大片空白，整页像没画完。撑高必须同时重排列数：只把板子拉高而格子
        # 不变大，行与行之间会拉出大缝，比留白更难看。所以先按可用高度解出
        # 「格子恰好密铺」的列数（cols/rows = 0.866·宽/高），再由列数反推板高，
        # 最后让板子**贴着**点阵 —— 多出来的那截只是空白，不如留给页面当底边距。
        _room = (H - (y + head + _board_top + 10 + 4 + G.S2 + 4)) if H else 0
        cols = 48
        _board_h = 186
        if has_map and _room > 186:
            _n_cell = len(tier)
            _want = int(round(math.sqrt(_n_cell * 0.866 * grid_w
                                        / float(_room - 28))))
            _want = max(8, min(_want, _n_cell))
            cols = _want
            # 列数必须整除格数：否则最后一行只剩零星几格，整块点阵读起来像
            # "没画完"（实测 41 列铺 576 格，末行只剩 2 格）。在目标列数附近
            # 找最近的整除数；差得太多（>25%）就宁可用目标值，留一行残格。
            _best, _gap = 0, 1e9
            for _d in range(8, int(math.isqrt(_n_cell)) + 1):
                if _n_cell % _d:
                    continue
                for _c in (_d, _n_cell // _d):
                    if _c >= 8 and abs(_c - _want) < _gap:
                        _best, _gap = _c, abs(_c - _want)
            if _best and _gap <= _want * 0.25:
                cols = _best
            _rows = int(math.ceil(_n_cell / float(cols)))
            _sx = grid_w / float(cols)
            _sy = max(60, _room - 28) / float(_rows)
            _r = max(2.2, min(min(_sx / math.sqrt(3.0), _sy / 1.5) * 0.92,
                              24.0))
            _board_h = max(186, min(int(_rows * 1.5 * _r) + 28, int(_room)))
        rows = int(math.ceil(len(tier) / float(cols))) if tier else 1
        _board_bot = _board_top + _board_h
        _y_foot = _board_bot + 10
        if has_map:
            expert_h = head + _y_foot + 4
        else:
            # 空态只有一行说明（y0+24），24px 内容 + 24px 底边
            expert_h = head + 48
        expert_h += G.S2      # 与下一张卡的间距（卡片自身不含间距）

        # 这里的每一项都描述"权重此刻在哪里"，所以必须先满足 serving（权重在显存）。
        # 不 gate 的话，卸载之后引擎仍会带着 spill/expert_slots 这些**配置值**上报，
        # 卡片右上角就会定格在「5210/10240 专家在固态盘（8.6 GiB）」——
        # 而同一张卡的标题写着"未加载"，用户第一眼看到的就是自相矛盾。
        resident = serving and not eng.get("spill") and (eng.get("expert_slots") or 0) > 0 \
            and (eng.get("expert_slots") or 0) >= (eng.get("expert_total") or 0)
        v = peer = cpu = ssd = 0.0
        has_rate = False          # 这一条到底有没有实测的数据可画
        if resident:
            v = 1.0
            has_rate = True
        elif serving and r0 and isinstance(r0.get("hit_rate"), (int, float)):
            p = r0.get("pcie_share") or 0
            s = (r0.get("ssd_share") or 0) if eng.get("spill") else 0
            v = r0["hit_rate"] * (1 - p)
            peer = p
            ssd = s
            cpu = max(0.0, (1 - r0["hit_rate"]) * (1 - p) - s)
            has_rate = True
        # 专家总数与"每格代表多少"在这里先算好：右上角那句和点阵图例
        # 必须用**同一份**统计，否则同一张卡会出现两个"显存"。
        # 实测踩过：expert_slots 报 1821、tier[] 折算出 2382、spill.experts 报 5626，
        # 三个数字来源不同，怎么拼都会自相矛盾。
        # 唯一定义：以点阵的 tier[] 为准（那正是画在图上的东西）。
        _n_tier = len(tier) if has_map else 0
        _tot_e = em.get("total") or eng.get("expert_total") or 0
        _each = (_tot_e / _n_tier) if (_tot_e and _n_tier) else 1.0
        _cnt = {}
        for _t in tier:
            _cnt[_t] = _cnt.get(_t, 0) + 1

        if not serving:
            # 未加载：权重根本不在任何一层，任何"在固态盘 / 全在显存"的说法都是残留值。
            # 留空比写"未知"更干净 —— 标题已经说了"未加载"。
            note = None
        elif resident:
            note = tr("ov.allResident",
                      n=f"{int(eng.get('expert_total') or 0):,}")
        elif has_map and _cnt:
            # 用与点阵图例完全相同的统计：显存 = tier 0 的格数 × 每格专家数。
            in_vram = int(round(_cnt.get(0, 0) * _each))
            on_ssd = int(round(_cnt.get(3, 0) * _each))
            sp = eng.get("spill") or {}
            # 数字必须与正下方图例**同一写法**（都带千分位）：同一张卡里
            # 右上角写 5796、图例写 5,796，读起来像两个不同的数。
            note = tr("ov.spill", a=f"{in_vram:,}", c=f"{on_ssd:,}",
                      g=gib(sp.get("bytes")))
        elif eng.get("spill"):
            sp = eng["spill"]
            tot_e = sp.get("total") or eng.get("expert_total") or 0
            on_ssd = sp.get("experts") or 0
            in_vram = max(0, tot_e - on_ssd)
            note = (tr("ov.spill", a=f"{in_vram:,}", c=f"{on_ssd:,}",
                       g=gib(sp.get("bytes")))
                    if in_vram else
                    tr("ov.spillNoVram", c=f"{on_ssd:,}",
                       g=gib(sp.get("bytes"))))
        else:
            note = tr("ov.noReq")
        y0 = card(cv, 0, y, W, expert_h, tr("ov.experts"),
                  tr("ov.expertsSub") + (" · " + tr("ov.staleNote") if stale else ""),
                  right=note)
        if has_map:
            # ---- 专家点阵（六边形密铺，与原版控制台同一形态） ----
            #
            # 数据：console.expert_map()
            #   tier[i]   第 i 格代表的那批专家，权重落在哪一层
            #             0 显存 / 1 对卡 / 2 内存 / 3 固态盘
            #   total     专家总数（10240）
            #   每格代表 total/len(tier) ≈ 17.8 个专家，按层序从 0 排到 9xxx
            #
            # 这张卡要回答的问题只有一个：**权重主要住在哪一层**。
            # 点阵的使命不是让人数格子，是让人一眼看出哪种颜色铺满了整块板。
            # 所以标注必须做到两件事：
            #   1. 图例里的数字与右上角的数字**同口径**（都数专家，不数格）；
            #   2. 说明行讲清"一格=多少专家"，否则读者会去数格子再对不上 10240。
            #
            # 历史教训：图例数"格"（显存 533）、右上角数"专家"（显存 1821），
            # 同一张卡出现两个"显存"，读者必然以为其中一个写错了。
            # 现在 `_cnt` / `_each` / `_tot_e` 在卡片创建前就算好，两处共用同一份。
            n = _n_tier
            total = _tot_e
            expert_each = _each
            cnt = _cnt

            # 说明行：一格代表多少专家 + 颜色含义
            cv.create_text(P_, y0 + _y_desc, anchor="w", font=F(12), fill=C.TEXT3,
                           text=tr("ov.mapCell", per=num(expert_each, 1)))

            # 板面：比卡片白底深一档，做出「凹陷仪表盘」的层次
            bt = y0 + _board_top
            bb = bt + _board_h
            round_rect(cv, P_ - 10, bt, W - P_ + 10, bb, G.R_CARD - 4, MAP_BG)
            round_rect(cv, P_ - 10, bt, W - P_ + 10, bb, G.R_CARD - 4,
                       "", outline=MAP_BG_EDGE)

            # 图例放左侧（层名 + 专家数），点阵占右侧剩余宽度：
            # 这样图例是**挨着**点阵的，读者不用来回扫视。
            # （leg_w / grid_w / cols / rows 已在画卡片前定好，见上）
            grid_yt = bt + 14
            grid_yb = bb - 14
            grid_h = max(60, grid_yb - grid_yt)

            # 兜底：格子间距 < 7.5px 就看不出间隙，把列数调大。正常尺寸下不会
            # 走到这里（列数已按密铺解出），只有格子特别多或窗口极窄时才有。
            while cols < n and grid_h / rows < 7.5:
                cols += 4
                rows = int(math.ceil(n / float(cols)))

            # 水平方向：尖角朝上的六边形，行内水平间距 = √3·r，行间 1.5·r
            sx = grid_w / float(cols)          # 每列水平步长
            sy = grid_h / float(rows)          # 每行垂直步长
            r = min(sx / math.sqrt(3.0), sy / 1.5) * 0.92
            r = max(2.2, min(r, 24.0))

            gx = grid_x0 + (grid_w - cols * sx) / 2 + sx / 2
            gy = grid_yt + (grid_h - (rows - 0.5) * sy) / 2 + sy / 2

            for i, t in enumerate(tier[:cols * rows]):
                col_i = i % cols
                row_i = i // cols
                cx = gx + col_i * sx + (sx / 2 if row_i % 2 else 0)
                cy = gy + row_i * sy
                col, fill = tier_style(t)
                cv.create_polygon(hex_points(cx, cy, r), fill=fill,
                                  outline=col, width=max(1.0, r * 0.16))

            # ---- 图例：层名 + 专家数（个数与右上角同口径） ----
            # 四层恒列（哪怕某层为 0），否则"对卡 0 个"这个结论读不到。
            #
            # 纵向排布：四行 × 24 + 结论行，整块在板内垂直居中。
            # 之前结论行直接接在循环后（ly+2），而第四行文字视觉下探到 ly+9，
            # 两者叠在一起 —— 量测里 6,880 个 的 bbox 下缘 570 与结论上缘 570 相撞。
            # 现在显式算出图例总高，先居中再画，结论**另起一行**并留足 10px。
            #
            # 注意：bbox 相接（596 / 596）在数值上也"不重叠"，但 11sp 字视觉上探 7px，
            # 实际顶到 589 仍会压进上一条。所以间距要按 **bbox 下缘 + 10** 留，
            # 不能按 bbox 上缘去接。
            row_gap = 24
            leg_h = 4 * row_gap + 10 + 16      # 四行 + 间隙 + 结论行
            ly = bt + (bb - bt - leg_h) / 2 + 2
            for t in (0, 1, 2, 3):
                c_ = cnt.get(t, 0)
                ev = c_ * expert_each
                col, fill = tier_style(t)
                # 色块：与点阵**同形**（小六边形）。原来用 14×14 圆角方块，
                # 图例说的是"六边形点阵"，画的是方块，读者得自己在脑子里换算。
                cv.create_polygon(hex_points(P_ + 8, ly + 8, 8), fill=fill,
                                  outline=col, width=1.4)
                cv.create_text(P_ + 22, ly + 8, anchor="w", font=F(12), fill=C.TEXT2,
                               text=tr("ov.tier." + TIER_NAME[t]))
                cv.create_text(P_ + leg_w - 6, ly + 8, anchor="e", font=F(12),
                               fill=C.TEXT,
                               text=(tr("ov.tierCount", v=f"{int(round(ev)):,}") if c_
                                     else tr("ov.tierZero")))
                ly += row_gap

            # 结论行：占比最大的一层，一句话给结论，用户不必自己比四行数字
            if cnt:
                top_t = max(cnt, key=lambda k: cnt.get(k, 0))
                top_frac = cnt[top_t] / float(n) * 100 if n else 0
                cv.create_text(P_, ly + 10, anchor="w", font=F(11), fill=C.TEXT3,
                               text=tr("ov.mapTop",
                                       tier=tr("ov.tier." + TIER_NAME[top_t]),
                                       p=num(top_frac, 0)))
        elif has_rate:
            seg_bar(cv, P_, y0, W - 2 * P_, 10,
                    [(v, C.GREEN), (peer, C.BLUE), (cpu, C.ORANGE), (ssd, C.RED)])
            legend(cv, P_, y0 + 32,
                   [(f"{name} {num(val * 100, 0)}%", col)
                    for name, val, col in ((tr("ov.tier.vram"), v, C.GREEN), (tr("ov.tier.peer"), peer, C.BLUE),
                                           (tr("ov.tier.ram"), cpu, C.ORANGE), (tr("ov.tier.ssd"), ssd, C.RED))])
        else:
            # 没有数据时**不画空轨道、不列四个「–」**。
            #
            # 之前的写法是 seg_bar(空) 出一条 10px 粗灰杠，下面接
            # 「显存 – / 对卡 – / 内存 – / 固态盘 –」。那条灰杠在卡里长得
            # 像一根断掉的空心进度条，四个破折号排成一行更像表坏了 ——
            # 实测截图里这一块是全页最像"出故障"的地方。
            #
            # 这张卡在未加载时的正确表达是：**还没有可看的分布**，并说清
            # 什么时候会有。一句话 + 不给图形，比画四个占位符干净。
            _hint = (tr("ov.mapWaitLoad") if not serving
                     else tr("ov.mapWaitReq"))
            cv.create_text(P_, y0 + 24, anchor="w", font=F(13), fill=C.TEXT3,
                           text=_hint)

        # 三级「引擎详情」卡已移除：模型/运行参数在「模型」「引擎」页，累计在「服务」页，
        # 概览不再重复同一批数字。
        cv.configure(scrollregion=(0, 0, W, y + expert_h + 4))

    # ---------- 槽位 ----------
    def draw_slots(self):
        # _make_canvas 建好的 SC 包装会被 _bind_scroll 覆盖成裸画布（滚轮路由
        # 要的是裸画布），所以这里自己重新包一层：下面的坐标全是逻辑像素。
        cv = SC(self.cv_slots)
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
            # 卡高必须跟着内部节奏走：上面四行 + 两根条相对上一版整体下移了 12，
            # 柱状区也跟着下移，卡高同步 +12。写死一个数就会把末行顶到卡外。
            # 柱状区再 +14（图注与柱顶数字之间要留空），有柱状图时共 +26。
            hh = 58 + 128 + (92 if ap else 0) + G.PAD
            card(cv, 0, y, W, hh, tr("slots.slot", n=s.get("id")))
            y0 = y + 58

            # 槽位空着但上下文里还有 token、草稿还有统计 —— 那不是矛盾，
            # 是上一轮请求留下的状态（引擎只在下次请求时才重置）。只标「空闲」
            # 会让用户以为"上下文 15k 是这一轮正在用的"。空闲且留有数据时
            # 把来源说出来。
            _stale = (not busy) and bool(s.get("ctx_used") or s.get("drafts_offered")
                                         or s.get("generated"))
            _chip_txt = (tr("slots.busy") if busy
                         else (tr("slots.kept") if _stale else tr("slots.idle")))
            rx = chip(cv, W - P_, y + 10, _chip_txt,
                      C.GREEN_T if busy else C.TEXT3, anchor="e")
            if (s.get("tok_s") or 0) > 0:
                t = f"{num(s['tok_s'], 1)} tok/s"
                cv.create_text(rx - 12, y + 20, text=t, anchor="e", font=F(13, "bold"), fill=C.TEXT)
                rx -= 12 + tw(t, 13, "bold")
            if s.get("path"):
                cv.create_text(rx - 12, y + 20, text=str(s["path"]).replace("/v1/", ""),
                               anchor="e", font=F(12, mono=True), fill=C.BLUE_T)

            nctx = s.get("n_ctx") or 1
            used = s.get("ctx_used") or 0
            kv(cv, P_, y0 + 10, tr("slots.context"),
               f"{kt(used)} / {kt(nctx)} · {round(used / nctx * 100)}%", kw_=KW)
            # 条要离开字身：13 号字基线在 y0+10，下探约 6px，条放在 +30
            # 时有 13px 空隙，不会再被读成"给文字加了下划线"。
            # 高度 6 与下面两条一致：三条同为 6px 才像同一套控件；
            # 原来这里是 4px、下面两条 6px，细的那条更容易被误认成分隔线。
            meter(cv, P_, y0 + 30, W - 2 * P_, used / nctx, C.BLUE, 6)

            hgt = s.get("hit") or {}
            v, p, c = hgt.get("vram") or 0, hgt.get("peer") or 0, hgt.get("cpu") or 0
            # 引擎只给**用过的**槽位填 hit，其余槽位是 null。原来一律 `or 0`，
            # 于是空闲槽位印出「显存 0% · 对卡 0% · 内存 0%」—— 三根 0 摆在
            # 一起，读起来像"每次查找全部落空"，而真相是"还没查过"。
            if hgt:
                kv(cv, P_, y0 + 56, tr("slots.lookups"),
                   f"{tr('ov.tier.vram')} {num(v * 100, 0)}% · {tr('ov.tier.peer')} {num(p * 100, 0)}%"
                   f" · {tr('ov.tier.ram')} {num(c * 100, 0)}%"
                   + (f" · {hgt['lookups_s']}/s" if hgt.get("lookups_s") else ""), kw_=KW)
                # 条与上一行的间距要够：13 号字基线在 y0+56，字身下探 ~7，
                # 条放在 +76 时有 13px 空隙，和上面上下文那根条的位置节奏一致。
                seg_bar(cv, P_, y0 + 76, W - 2 * P_, 6, [(v, C.GREEN), (p, C.BLUE), (c, C.ORANGE)])
            else:
                kv(cv, P_, y0 + 56, tr("slots.lookups"), tr("slots.noLookup"), kw_=KW)
                meter(cv, P_, y0 + 76, W - 2 * P_, 0, C.FILL2, 6)

            do, da = s.get("drafts_offered") or 0, s.get("drafts_accepted") or 0
            # 草稿 0/0 同样不能印：分母为零的分数在中文里读作"零比零"，
            # 用户第一反应是算错了。没提过草稿就只说没提过。
            kv(cv, P_, y0 + 98, tr("slots.drafts"),
               (f"{da} / {do}"
                + (f" · {tr('slots.accepted', p=round(da / do * 100))}" if do else "")
                + (f" · {tr('slots.avgWindow', n=num(s['draft_len'], 1))}" if s.get("draft_len") else ""))
               if do else tr("slots.noDraft"), kw_=KW)
            kv(cv, P_, y0 + 124, tr("slots.output"),
               f"{kt(s.get('generated'))} tok"
               + (f" · {tr('slots.ttft', n=num(s['ttft_s'], 2))}" if s.get("ttft_s") is not None else "")
               + (f" · {tr('slots.read', n=num(s['prompt_ms'], 0))}" if s.get("prompt_ms") is not None else ""),
               kw_=KW)

            if ap:
                cv.create_text(P_, y0 + 150, text=tr("slots.accept"), anchor="w", font=F(13),
                               fill=C.TEXT2)
                # 柱顶数字在 base_y - bh - 9。base_y = y0+208、最高柱 bh=34，
                # 数字顶边约到 y0+165；图注放 y0+150 时字身下探到 y0+165，
                # 正好压在"70"上（实测截图里两个字叠在一起）。
                # 卡高 +14 把这些空间让出来。
                bw, bgap, base_y = 40, 8, y0 + 222
                # 柱高用**截断区间**映射，不用 0 起算。
                # 实测接受率落在 0.45–0.70：无论按 /1.0 还是按峰值归一，
                # 七根柱子的高度差都只有 34px 里的十来像素，肉眼读成"一样高"，
                # 而"第 1 位最高、往后递减"正是这张图要讲的事。
                # 做法：把 [min, max] 线性铺满 34px。柱子绝对高度因此不再代表
                # "从 0 开始的百分比"，所以**每根柱子上都必须有真实数字** ——
                # 数字是读数依据，高度只负责让人一眼看出形状。图注也写明这点。
                _av = [(a or 0) for a in ap]
                _amax = max(_av) if _av else 0
                _amin = min(_av) if _av else 0
                _lo = max(0.0, _amin - 0.06)          # 留 6 个百分点余量，底柱不贴地
                _hi = max(_lo + 0.02, _amax)
                for j, a in enumerate(ap):
                    _f = 0.0 if a is None else min(max(((a - _lo) / (_hi - _lo)), 0), 1)
                    bh = 12 + 22 * _f                  # 最矮也留 12px，看得出"有这根"
                    x = P_ + KW + j * (bw + bgap)
                    round_rect(cv, x, base_y - bh, x + bw, base_y, 4, C.TEAL)
                    cv.create_text(x + bw / 2, base_y + 10, text=str(j + 1), font=F(12),
                                   fill=C.TEXT3)
                    if a is not None and a > 0:
                        cv.create_text(x + bw / 2, base_y - bh - 9, text=f"{round(a * 100)}",
                                       font=F(12), fill=C.TEXT2)
            y += hh + G.GAP
        cv.configure(scrollregion=(0, 0, W, y - G.GAP + 4))

    # ---------- 硬件 ----------
    def draw_hw(self):
        """硬件页：一屏放下 GPU / CPU / 内存 / 显存构成，不依赖引擎。

        布局（W ≈ 990 时会一屏看全，不需要下滑）：
          ┌ GPU 卡：4 个环形表（显存/利用率/温度/功耗）+ 右侧读数行 ─────┐
          └──────────────────────────────────────────────────────────┘
          ┌ 处理器与内存：CPU 条 + 内存条 + 显存构成条 ────────────────┐
          └──────────────────────────────────────────────────────────┘

        数据源：本机采样（nvidia-smi + 系统接口，hw_sample_once）为主，
        引擎上报的 hardware 只用来补显存构成（专家/KV/其他）与 PCIe 收发。
        """
        cv = SC(self.cv_hw)
        W, H = self._canvas_size(cv)
        cv.delete("all")
        M = self.M or {}
        hw = M.get("hardware") or {}
        st = M.get("hardware_static") or {}
        eng = M.get("engine") or {}
        # --- 数据源合并：本机采样为主 ---
        _live = self.hw_live or {}
        _ld = _live.get("data") or {}
        if _ld.get("gpus"):
            _l = dict(_ld)
            _lg = _l.get("gpus") or []
            if not hw.get("gpus"):
                hw = dict(hw)
                hw["gpus"] = _lg
            # 本机采样里的 cpu / ram 是系统接口的实测值；引擎在线时优先保留引擎的
            for k in ("cpu", "ram_used", "ram_total"):
                if hw.get(k) is None and _l.get(k) is not None:
                    hw[k] = _l[k]
            if not st.get("cpu_name"):
                st = dict(st)
                st["cpu_name"] = _l.get("cpu_name")
                st["cores"] = _l.get("cores")
                st["threads"] = _l.get("threads")
                if _lg:
                    st["driver"] = next((g.get("driver") for g in _lg if g.get("driver")), None)
        if not hw.get("gpus") and not hw.get("ram_total"):
            try:
                _lh = dict(local_hw_static())
            except Exception:
                _lh = {}
            if _lh:
                hw = dict(_lh)
                if not st.get("gpus"):
                    st = {"gpus": [{"name": g.get("name")} for g in (_lh.get("gpus") or [])],
                          "cpu_name": _lh.get("cpu_name"), "cores": _lh.get("cores"),
                          "threads": _lh.get("threads"),
                          "driver": next((g.get("driver") for g in (_lh.get("gpus") or [])
                                          if g.get("driver")), None)}
        gpus = hw.get("gpus") or []
        P_ = G.PAD
        y = 0

        def _paint_bars(cv, x, y, w, rows, label_col=None):
            """三行水平条（CPU / 内存 / 显存）：标签 + 条 + 右侧读数。"""
            for _i, (_lbl, _frac, _val, _col) in enumerate(rows):
                _ry = y + _i * 38
                cv.create_text(x, _ry + 6, text=_lbl, anchor="w", font=F(14, "bold"),
                               fill=C.TEXT)
                cv.create_text(x + w, _ry + 6, text=_val, anchor="e", font=F(13),
                               fill=C.TEXT2)
                meter(cv, x, _ry + 19, w, _frac, _col, h=8)

        # ---------------------------------------------------------------- 卡 1：GPU
        if gpus:
            # 高度：标题 76 + 环表 166 + 内边距 16 = 258
            HG = 76 + 150 + G.PAD
            for gi, g in enumerate(gpus):
                if gi:
                    y += G.GAP
                    cv.create_line(P_, y - G.GAP / 2, W - P_, y - G.GAP / 2, fill=C.SEP, width=1)
                title = g.get("name") or f"GPU {g.get('index')}"
                card(cv, 0, y, W, HG, title)
                y0 = y + 76
                # 4 个环并排：显存 / 利用率 / 温度 / 功耗
                span = (W - 2 * P_) / 4.0
                used, tot = g.get("mem_used") or 0, g.get("mem_total") or 1
                util = g.get("util")
                temp = g.get("temp")
                rings = [(tr("hw.vram"), used / tot, num(used / tot * 100, 0) + "%",
                          gib(used) + " / " + gib(tot), C.GREEN),
                         (tr("hw.util"), (util or 0) / 100.0,
                          (num(util, 0) + "%") if util is not None else "–", "", C.BLUE),
                         (tr("hw.temp"), (temp or 0) / 105.0,
                          (num(temp, 0) + "°C") if temp is not None else "–", "", C.ORANGE)]
                if g.get("power") is not None and g.get("power_limit"):
                    pf = (g.get("power") or 0) / float(g.get("power_limit") or 1)
                    rings.append((tr("hw.power"),
                                  min(max(pf, 0.0), 1.0),
                                  num(pf * 100, 0) + "%",
                                  f"{num(g.get('power'), 0)} / {num(g.get('power_limit'), 0)} W",
                                  C.TEAL))
                for j, (name, frac, val, sub, col) in enumerate(rings):
                    cx = P_ + span * j + span / 2
                    ring(cv, cx, y0 + 52, 44, frac, col, width=10)
                    cv.create_text(cx, y0 + 52, text=val, font=F(18, "bold"), fill=C.TEXT)
                    cv.create_text(cx, y0 + 110, text=name, font=F(12), fill=C.TEXT2)
                    if sub:
                        cv.create_text(cx, y0 + 128, text=sub, font=F(11), fill=C.TEXT3)
                y += HG

        if not gpus:
            # 无 GPU：说明原因（三种情形分开讲）
            _sm = next((x for x in (st.get("gpus") or []) if x.get("name")), None)
            _why = (tr("hw.noGpuNoCard") if not _sm else tr("hw.noGpuNoDriver"))
            card(cv, 0, 0, W, 170, tr("hw.noGpu"), _why)
            y = 170

        # ---------------------------------------------------------------- 卡 2：CPU / 内存
        # 左边三条水平条（带实时值），右边两条 60 秒趋势线（CPU 与内存）。
        # 仍然是一屏内：卡高 76 + 3×42 + 40 + 16 ≈ 258。
        y += G.GAP
        _oh = _live.get("other") or {}
        _cpu_hist = _oh.get("cpu") or []
        _ram_hist = _oh.get("ram") or []
        _has_trend = len(_cpu_hist) >= 2 or len(_ram_hist) >= 2
        # 一屏内放下：历史点还少（趋势线画不出来）时不留趋势区，避免空白行把存储卡顶出去
        H2 = 76 + 3 * 38 + (54 if _has_trend else 0) + G.PAD
        _cbits = [x for x in (
            st.get("cpu_name"),
            (tr("hw.cores", c=st.get("cores"), t=st.get("threads"))
             if (st.get("cores") or st.get("threads")) else None),
        ) if x]
        card(cv, 0, y, W, H2, tr("hw.cpuRam"), " · ".join(_cbits) if _cbits else None,
             right=(tr("hw.srcLocal") if gpus else None))
        y0 = y + 76
        ru, rt = hw.get("ram_used") or 0, hw.get("ram_total") or 1
        _rows = [(tr("hw.cpu"), (hw.get("cpu") or 0) / 100.0,
                  (num(hw.get("cpu"), 0) + "%") if hw.get("cpu") is not None else "–", C.PURPLE),
                 (tr("hw.ramTitle"), ru / rt, gib(ru) + " / " + gib(rt), C.TEAL)]
        if gpus:
            g0 = gpus[0]
            ut, vt = g0.get("mem_used") or 0, g0.get("mem_total") or 1
            _rows.append((tr("hw.vramTitle"), ut / vt, gib(ut) + " / " + gib(vt), C.GREEN))
        _paint_bars(cv, P_, y0, W - 2 * P_, _rows)
        if _has_trend:
            # 两条趋势线：CPU（0–100%）与内存（0–100%），并排放在卡片底部
            _tw_ = (W - 2 * P_ - G.GAP) / 2
            _ty_ = y0 + 3 * 38 + 12
            _ram_pct = [v * 100.0 for v in _ram_hist]
            for _i, (_lbl_, _ds_, _col_) in enumerate(
                    ((tr("hw.cpu"), _cpu_hist, C.PURPLE),
                     (tr("hw.ramTitle"), _ram_pct, C.TEAL))):
                _lx_ = P_ + _i * (_tw_ + G.GAP)
                cv.create_text(_lx_, _ty_, anchor="w", font=F(11), fill=C.TEXT3,
                               text=_lbl_ + " · 60 s")
                sparkline(cv, _lx_, _ty_ + 8, _tw_, 26, _ds_, _col_, ymax=100.0,
                          keep_zero=True, empty=tr("hw.trendEmpty"))
        y += H2

        # ---------------------------------------------------------------- 卡 3：存储（各盘用量）
        # 本机采样（hw_disks）给出所有盘符：显示到 3 个盘，2 列排布控制在两行内。
        _disks = _ld.get("disks") or getattr(self, "_hw_disks", None) or _HW_DISK.get("list") or []
        try:
            _model_drv = os.path.splitdrive(os.path.abspath(self._lib_target_dir() or ""))[0].upper()[:1]
        except Exception:
            _model_drv = ""
        if not _disks:
            # 后台还没采到：用上一轮缓存的盘表（为空就整张不画，等下一次 _pump 补上）
            _disks = _HW_DISK.get("list") or []
        if _disks:
            # 一行放 3 个盘（模型盘排最前）：容量 + 占用条 + 空闲量，整卡只有一行高
            _shown = list(_disks[:3])
            _shown.sort(key=lambda dk: 0 if (dk.get("letter") or "").strip(":\\").upper()[:1] == _model_drv else 1)
            _n = len(_shown)
            H3 = 68 + 62 + G.PAD
            y += G.GAP
            card(cv, 0, y, W, H3, tr("hw.diskTitle"))
            _cw = (W - 2 * P_ - G.GAP * (_n - 1)) / _n
            for i, dk in enumerate(_shown):
                x0 = P_ + i * (_cw + G.GAP)
                ry = y + 68
                letter = (dk.get("letter") or "").strip(":\\").upper()
                tot = dk.get("total") or 1
                free = dk.get("free") or 0
                used = max(0, tot - free)
                tag = ""
                if letter and letter == _model_drv:
                    tag = "  " + tr("hw.diskModel")
                elif letter == "C":
                    tag = "  " + tr("hw.diskSys")
                cv.create_text(x0, ry + 6, text=f"{letter}:{tag}", anchor="w",
                               font=F(14, "bold"), fill=C.TEXT)
                cv.create_text(x0 + _cw, ry + 6,
                               text=f"{gib(used)} / {gib(tot)}", anchor="e",
                               font=F(12), fill=C.TEXT2)
                meter(cv, x0, ry + 22, _cw, used / tot, C.BLUE, h=8)
                cv.create_text(x0, ry + 38, text=tr("hw.diskFree", v=gib(free)),
                               anchor="w", font=F(11), fill=C.TEXT3)
            y += H3

        cv.configure(scrollregion=(0, 0, W, y + 4))

    # ---------------------------------------------------------------- 引擎更新提示条
    def _check_engine_update(self, local_ver):
        """后台查一次上游版本，结果回主线程决定是否显示提示条。

        只在 Engine 页已经是新版/正常时才会显示，所以这个函数本身不做任何
        用户可见的输出；查询失败静默返回。
        """
        if not local_ver or getattr(self, "_eng_upd_busy", False):
            return
        now = time.time()
        cached = getattr(self, "_eng_upd_cache", None)
        if cached and now - cached[0] < _ENGINE_CHECK_TTL:
            self._render_engine_update(cached[1])
            return
        self._eng_upd_busy = True

        def work():
            st = engine_update_state(local_ver)
            st["at"] = local_ver
            self._ui(lambda: self._on_engine_update(st))

        threading.Thread(target=work, daemon=True).start()

    def _on_engine_update(self, st):
        self._eng_upd_busy = False
        self._eng_upd_cache = (time.time(), st)
        self._render_engine_update(st)

    def _render_engine_update(self, st):
        """有新版才显示提示条。已是最新 / 未知一律隐藏。"""
        bar = getattr(self, "eng_update_bar", None)
        if bar is None or not self._alive(bar):
            return
        if st.get("state") == "outdated":
            self.eng_update_lbl.configure(text=tr("eng.updateAvail",
                                                  v=st.get("latest"),
                                                  cur=st.get("local") or "–"))
            if not self.eng_update_shown:
                # 定位锚点必须找"已 pack 的兄弟"。原来取 winfo_children()[0]，
                # 但那一项位于滚动画布内、本身没有 pack，Tk 会抛
                # "window ... isn't packed" —— 提示条于是永远出不来。
                anchor = None
                for sib in bar.master.winfo_children():
                    if sib is bar:
                        continue
                    if sib.winfo_manager() == "pack":
                        anchor = sib
                        break
                if anchor is not None:
                    bar.pack(fill="x", pady=(0, P(G.S3)), before=anchor)
                else:
                    bar.pack(fill="x", pady=(0, P(G.S3)))
                self.eng_update_shown = True
        else:
            if self.eng_update_shown:
                bar.pack_forget()
                self.eng_update_shown = False

    # ---------------------------------------------------------------- 关闭窗口
    def _set_close_action(self, key):
        """记住点 × 时的行为（ask / exit / hide），写进配置文件。"""
        if key not in ("ask", "exit", "hide"):
            return
        self.settings["close_action"] = key
        self._save({"close_action": key})

    def _engine_owned_alive(self):
        """引擎是否由本程序启动且仍在运行。返回 PID 或 None。

        原来只看 `self.engine_proc`，但引擎在别处（或上次会话）已经在跑、
        这次只是连上去时，engine_proc 是 None —— 于是点 × 完全没有任何提示，
        用户根本不知道引擎是关掉了还是留在后台。这里补一路：内存里没有进程对象
        但引擎确实在线，就按"外部引擎"处理（返回其 PID），让对话框至少把
        "这一下不会动它"讲清楚。
        """
        p = getattr(self, "engine_proc", None)
        if p is not None:
            try:
                if p.poll() is None:
                    return p.pid
            except Exception:
                pass
            return None
        # 没有本程序拉起的进程：看引擎是否在线
        try:
            eng = (self.M or {}).get("engine") or {}
            if eng.get("pid"):
                return int(eng["pid"])
            if self._eng_online():
                return -1                    # 在线但拿不到 PID，用 -1 表示"外部实例"
        except Exception:
            pass
        return None

    def _eng_online(self):
        """引擎是否可访问。只用作关闭提示的判断，异常一律当离线。"""
        try:
            eng = (self.M or {}).get("engine") or {}
            st = (eng.get("state") or "").lower()
            if st in ("ready", "loading", "running", "generating"):
                return True
            return bool(eng.get("version"))
        except Exception:
            return False

    def _engine_mine(self):
        """引擎进程是否归本程序管（决定 exit 时是否要停它）。"""
        p = getattr(self, "engine_proc", None)
        try:
            return p is not None and p.poll() is None
        except Exception:
            return False

    def _close_dialog(self, pid):
        """自绘的关闭确认框。返回 'exit' / 'hide' / None（取消）。

        pid 为 None 时（引擎不由本程序启动）也要给三选一：用户点 × 的那一刻
        必须能看懂"这一下会不会把引擎带走"。

        版式全部由文字实测尺寸推出，不再写死行距与宽度（1.1.7 前写死的
        body_h/行距/bx 会导致标题压住正文、按钮被右缘切掉、英文长句溢出）：
          标题 → 状态说明 → 问题 → 三个动作各自的说明（色点 + 折行小字）
          → 记住我的选择 → 按钮行（放不下就折成多行，不截断）
        """
        top = tk.Toplevel(self.root)
        top.title(tr("close.title"))
        top.transient(self.root)
        top.resizable(False, False)
        top.configure(bg=C.BG)
        try:
            top.grab_set()
        except tk.TclError:
            pass

        pad = P(30)
        f_title = F(16, "bold")
        f_body = F(13)
        f_small = F(12)
        f_btn = F(13, "bold")

        def f_obj(font):
            # 不走 _FONT_CACHE：那是全局缓存、以 font 元组为键，但在非主窗口
            # （Toplevel）里量出来的像素可能挂在别的 Tk 解释器/缩放上。对话框
            # 只在打开时量几次，单独新建一个字体对象安全。
            return tkfont.Font(font=font)

        def wrapped(txt, font, width):
            """按 width 把一段文本折成行列表。自己按词/字量，不交给 Canvas
            的 width：中英混排时断点不可控。"""
            fo = f_obj(font)
            out, cur = [], ""
            for piece in re.split(r"(\s+)", txt):
                if not piece:
                    continue
                if piece.isspace():
                    if cur:
                        cur += " "
                    continue
                if fo.measure(cur + piece) <= width:
                    cur += piece
                    continue
                if cur:
                    out.append(cur.rstrip())
                    cur = ""
                buf = ""
                for ch in piece:
                    if fo.measure(buf + ch) <= width:
                        buf += ch
                    else:
                        if buf:
                            out.append(buf)
                        buf = ch
                cur = buf
            if cur:
                out.append(cur.rstrip())
            return out or [""]

        # 三个按钮：(文案, 返回值, 样式, 该动作的说明, 色点)
        specs = ((tr("close.exit"), "exit", "secondary", "close.take.exit", C.RED),
                 (tr("close.hide"), "hide", "primary", "close.take.hide", C.GREEN),
                 (tr("close.cancel"), None, "plain", None, None))
        btn_padx = 14
        btn_specs = []
        _fo_btn = tkfont.Font(font=f_btn)
        for txt, val, kind, take_key, dot_col in specs:
            # 按钮实际宽度由 Btn._tw() 决定：tkfont 的 measure 已是物理像素、
            # 含 tk 缩放，Btn 构造时又把它乘了 S。所以这里用同一个 _tw() 算，
            # 别再自己推换算（1.5 倍屏上推错一次，三个按钮就会互相压住）。
            bw = int(_fo_btn.measure(txt) * S + btn_padx * 2 * S)
            btn_specs.append((txt, val, kind, take_key, dot_col, bw))
        row_gap = P(10)
        need_w = sum(b[5] for b in btn_specs) + row_gap * (len(btn_specs) - 1) + pad * 2
        max_w = int(self.root.winfo_screenwidth() * 0.92)
        stacked = need_w > max_w
        w = max(P(430), min(need_w, max_w))
        cw = w - pad * 2
        bh = P(34)

        top.geometry(f"{w}x{P(10)}")   # 先给个小窗，量完再改
        cv = tk.Canvas(top, bg=C.BG, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)

        def layout(draw, remember=None):
            """按当前内容算版式。draw=False 只算高度返回 y_end；
            draw=True 时在已定尺寸的窗口里画文字与复选框，返回 y_end。"""
            fo_t, fo_b, fo_s = f_obj(f_title), f_obj(f_body), f_obj(f_small)

            def block(txt, font, fo, x, y, fill, gap):
                for ln in wrapped(txt, font, cw if x == pad else cw - P(18)):
                    if draw:
                        cv.create_text(x, y, anchor="nw", text=ln, font=font, fill=fill)
                    y += fo.metrics("linespace")
                return y + P(gap)

            y = P(22)
            if pid is not None:
                y = block(tr("close.title"), f_title, fo_t, pad, y, C.TEXT, 6)
                y = block(tr("close.running", pid=pid), f_body, fo_b, pad, y, C.TEXT2, 4)
                y = block(tr("close.q"), f_body, fo_b, pad, y, C.TEXT2, 12)
                for _txt, _val, _kind, take_key, dot_col, _bw in btn_specs:
                    if take_key:
                        if draw:
                            cv.create_oval(pad, y + P(5), pad + P(8), y + P(13),
                                           fill=dot_col, outline="")
                        y = block(tr(take_key), f_small, fo_s, pad + P(18), y, C.TEXT2, 5)
                y += P(6)
                if draw:
                    # 复选框自己画在 Canvas 上：原生 Checkbutton 在 Windows 上
                    # 会带一块与卡片不同的灰底（activebackground），关不掉。
                    box = (pad, y + P(3), pad + P(16), y + P(19))

                    def _draw_chk():
                        cv.delete("chk")
                        if remember.get():
                            cv.create_rectangle(*box, fill=C.BLUE, outline=C.BLUE,
                                                width=1, tags="chk")
                            cv.create_line(box[0] + P(3), y + P(11),
                                           box[0] + P(7), y + P(15),
                                           box[0] + P(13), y + P(7),
                                           fill="#FFFFFF", width=max(2, P(2)),
                                           tags="chk")
                        else:
                            cv.create_rectangle(*box, fill=C.CARD, outline=C.SEP2,
                                                width=max(1, P(1)), tags="chk")

                    def _toggle_chk(_e=None):
                        remember.set(not remember.get())
                        _draw_chk()

                    cv.tag_bind("chk", "<Button-1>", _toggle_chk)
                    cv.tag_bind("chk", "<Enter>", lambda _e: cv.configure(cursor="hand2"))
                    cv.tag_bind("chk", "<Leave>", lambda _e: cv.configure(cursor=""))
                    _draw_chk()
                    cv.create_text(pad + P(24), y, anchor="nw", text=tr("close.remember"),
                                   font=f_small, fill=C.TEXT2, tags="chk")
                    cv.tag_bind("chk", "<Button-1>", _toggle_chk)
                y += P(28) + P(14)
            else:
                y = block(tr("close.title"), f_title, fo_t, pad, y, C.TEXT, 6)
                y = block(tr("close.noEngQ"), f_body, fo_b, pad, y, C.TEXT2, 4)
                y = block(tr("close.noEngHint"), f_small, fo_s, pad, y, C.TEXT3, 14)
            return y

        y_end = layout(False)
        btn_area_h = (len(btn_specs) * (bh + row_gap) - row_gap) if stacked else bh
        h = y_end + btn_area_h + P(22)
        r = self.root
        x = r.winfo_rootx() + (r.winfo_width() - w) // 2
        y0 = r.winfo_rooty() + (r.winfo_height() - h) // 3
        top.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y0)}")

        card(cv, P(8), P(8), (w - P(16)) / S, (h - P(16)) / S, "")
        # 卡片底画完后把文字盖在上面（同 canvas，后画的在上层，没问题）
        remember = tk.BooleanVar(value=False)
        layout(True, remember)

        result = {"v": None}

        def pick(v):
            result["v"] = v
            if pid is not None and remember.get():
                self._save({"close_action": v})
                self.settings["close_action"] = v
            top.destroy()

        by = y_end
        if stacked:
            for i, (txt, val, kind, _tk, _dc, _bw) in enumerate(btn_specs):
                Btn(top, txt, (lambda v=val: pick(v)), kind=kind, h=34).place(
                    x=pad, y=by + i * (bh + row_gap), width=w - pad * 2)
        else:
            bx = pad
            for txt, val, kind, _tk, _dc, bw in btn_specs:
                Btn(top, txt, (lambda v=val: pick(v)), kind=kind, h=34).place(x=bx, y=by)
                bx += bw + row_gap

        top.bind("<Escape>", lambda _e: pick(None))
        top.protocol("WM_DELETE_WINDOW", lambda: pick(None))
        self.root.wait_window(top)
        return result["v"]

    def _make_tray(self):
        """建托盘图标。失败就把 _tray 留成 None，调用方退回任务栏最小化。"""
        if self._tray is not None:
            return
        tooltip = "%s %s" % (tr("app.title"), APP_VERSION)
        try:
            self._tray = TrayIcon(self.root, tooltip, self._tray_show,
                                  self._tray_quit)
            self._tray.set_menu_text(tr("tray.show"), tr("tray.quit"))
            self._tray.set_tip(tooltip)
            if not self._tray.ok:
                self._tray = None
        except Exception:
            self._tray = None

    def _tray_tip_once(self):
        """第一次缩到托盘时说一句，否则用户会以为程序被关掉了。"""
        if getattr(self, "_tray_tipped", False):
            return
        self._tray_tipped = True
        try:
            if hasattr(self, "stline"):
                self.stline.configure(text=tr("tray.stillRunning"), fg=C.TEXT2)
        except Exception:
            pass

    def _tray_show(self):
        """托盘图标双击/左键：把窗口还原出来。"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass
        for w in getattr(self, "_tray_hidden_tops", []):
            try:
                if w.winfo_exists():
                    w.deiconify()
                    w.lift()
            except Exception:
                pass
        self._tray_hidden_tops = []

    def _tray_quit(self):
        """托盘菜单「退出」：与窗口 × 的退出同一条路径（会停自己的引擎）。"""
        self._tray_hidden_tops = []
        self._do_close("exit")

    def _do_close(self, action):
        """按 action 收尾：exit 停掉本程序拉起的引擎再销毁窗口；hide 缩到托盘。

        exit 只停**本程序启动的**引擎。外部已有引擎不动它 —— 用户的服务器
        不该因为关了一个客户端窗口就掉线。
        """
        # 自更新重启途中（_upd_relaunching）：更新脚本在等本进程退出后替换 exe。
        # 这里必须真的退出（不能缩到托盘/最小化），否则脚本一直等、换不了文件。
        if action == "hide" and getattr(self, "_upd_relaunching", False):
            action = "exit"
        if action == "hide":
            # 缩到右下角通知区（托盘），不是留在任务栏中间。
            # 用户的原话是"跟微信一样缩到右下角"：任务栏那一格要占用位置，
            # 而且点开还得再找一次；托盘图标双击就直接回到窗口。
            # 注意不能停 stop / chat_abort，否则恢复窗口后数据会僵在旧值上。
            #
            # 托盘建不起来（非 Windows / Shell_NotifyIcon 失败）时退回
            # 最小化到任务栏，不能什么都不做让窗口原地不动。
            if self._tray is None:
                self._make_tray()
            if self._tray is not None and self._tray.ok:
                # 隐藏而不是最小化：最小化的窗口仍占着任务栏一格，
                # 用户要的是"只剩右下角一个图标"。
                try:
                    for w in self.root.winfo_children():
                        if isinstance(w, tk.Toplevel) and w.winfo_ismapped():
                            self._tray_hidden_tops.append(w)
                            w.withdraw()
                except Exception:
                    pass
                try:
                    self.root.withdraw()
                except Exception:
                    pass
                self._tray_tip_once()
                return
            gone = []
            try:
                for w in self.root.winfo_children():
                    if isinstance(w, tk.Toplevel) and w.winfo_ismapped():
                        gone.append(w)
                        w.withdraw()
            except Exception:
                pass
            self.root.deiconify()
            # iconify 对"还没映射过"的窗口不生效（状态会停在 normal 或
            # withdrawn），必须先把这一帧的事件走完再最小化。
            try:
                self.root.update_idletasks()
                self.root.update()
            except Exception:
                pass
            self.root.iconify()
            # 从最小化恢复时把对话框还回来（主窗口 restore 后才安全）
            if gone and not getattr(self, "_restore_hooked", False):
                self._restore_hooked = True
                self._hidden_tops = gone

                def _on_map(ev=None):
                    if ev is not None and ev.widget is not self.root:
                        return
                    try:
                        if self.root.state() == "normal":
                            for w in getattr(self, "_hidden_tops", []):
                                try:
                                    if w.winfo_exists():
                                        w.deiconify()
                                        w.lift()
                                except Exception:
                                    pass
                            self._hidden_tops = []
                    except Exception:
                        pass

                try:
                    self.root.bind("<Map>", _on_map, add="+")
                except Exception:
                    pass
            return
        self.stop.set()
        self.chat_abort.set()
        # 自更新重启：由更新脚本（等本进程退出 → 换文件 → 再启动）接手。
        # 正常退出（含「停引擎并退出」）则清掉「待替换」标记，免得下次启动
        # 顶栏还挂着过期的「新版本已就绪」。
        if not getattr(self, "_upd_relaunching", False):
            self._upd_clear_pending()
        self._upd_flush_save()
        # 托盘图标必须先摘掉：晚于 root.destroy() 时句柄已失效，
        # 图标会一直留在右下角，直到鼠标划过去才消失。
        try:
            if self._tray is not None:
                self._tray.remove()
                self._tray = None
        except Exception:
            pass
        p = getattr(self, "engine_proc", None)
        if p is not None:
            # 停引擎要等进程真的退出（最多 8 秒），这期间界面不能是死的。
            # 顶栏改成"正在停止引擎…"并刷一次事件循环，用户才知道是在干活。
            try:
                if self._engine_mine():
                    if hasattr(self, "stline"):
                        self.stline.configure(text=tr("close.stopped"), fg=C.TEXT2)
                    self.root.update_idletasks()
                    self.root.update()
            except Exception:
                pass
        try:
            if self._engine_mine():
                self.engine_stop()
                if p is not None:
                    try:
                        p.wait(timeout=8)
                    except Exception:
                        try:
                            p.kill()
                            p.wait(timeout=3)
                        except Exception:
                            pass
        except Exception:
            pass
        self.root.destroy()

    def on_close(self):
        """点窗口 ×。**任何情况下都要先问清楚**，不存在"静默关掉"这条路。

        原来的实现有两处让用户看不懂：
          1. 引擎不是本程序拉起的（engine_proc 为 None）时，直接 destroy，
             一句提示都没有 —— 用户无法知道引擎是死了还是还在；
          2. 记住过选择后也不再问，于是下次点 × 直接执行，看起来像"没提示"。
        现在：没有可记住的显式选择时一律弹三选一；记住过就按记住的执行，
        但那个选择本身就是用户自己点过的"退出并停止"或"保留后台"。
        """
        pid = self._engine_owned_alive()
        action = self.settings.get("close_action") or "ask"
        try:
            if self._eng_changed():
                r = mb.askyesnocancel(tr("eng.unsaved"), tr("eng.unsavedAsk"))
                if r is None:
                    return
                if r and not self.eng_save(ask=True):
                    return
        except Exception:
            pass
        if action == "ask":
            action = self._close_dialog(pid)
            if action is None:
                return          # 用户取消，什么都不做
        if action == "hide":
            self._do_close("hide")
            return
        self._do_close("exit")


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
    ap.add_argument("--multi-instance", action="store_true",
                    help="跳过单实例检查（调试 / 自动化测试用）")
    ap.add_argument("--si-test", type=float, default=0.0,
                    help="测试用：拿到互斥量后等待 N 秒再退出（0=不启用）")
    args = ap.parse_args()
    if args.si_test > 0:
        g2 = single_instance.InstanceGuard() if single_instance is not None else None
        ok2 = g2.acquire() if g2 else True
        sys.stdout.write("SI_OK=%d\n" % (1 if ok2 else 0))
        sys.stdout.flush()
        import time as _t
        _t.sleep(args.si_test)
        if g2:
            g2.release()
        return

    settings, sources = resolve_settings(vars(args), args.config)
    LANG = settings["lang"]
    _cleanup_old_exe()

    # ---- 单实例：同一用户下只允许一个启动器 ----
    # 双击多少次 exe 都只会把已有窗口唤到前台，而不是再开一个。
    # 互斥量在内核里，进程被强杀也会自动释放，没有「陈旧锁」误判。
    guard = None
    if single_instance is not None and "--multi-instance" not in sys.argv:
        guard = single_instance.InstanceGuard()
        if not guard.acquire():
            # 已有实例在跑：把它的窗口拿到最前，本次进程退出。
            # 注意只在窗口确实存在时才激活：以前 find_running 用模糊子串匹配，
            # 会把「同名字的其他窗口（旧版本启动器、资源管理器文件夹窗口等）」
            # 也当成自己人拿去激活，然后本次进程直接 return —— 表现就是
            # 「双击新 exe 一闪就没了，什么也没发生」。所以这里要求精确标题。
            try:
                hwnd = single_instance.find_running(tr("app.title") + " " + APP_VERSION)
                if not hwnd:
                    # 主窗口可能正藏在托盘（withdrawn，不可见）：找隐藏宿主窗口，
                    # 发 WM_WAKE 让已有实例自己把窗口还原出来。
                    hwnd = single_instance.find_tray_window()
                    if hwnd:
                        single_instance.post_wake(hwnd)
                if hwnd:
                    single_instance.activate(hwnd, tr("app.title"))
            except Exception:
                pass
            return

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
        apply_ui_scale(root, settings.get("ui_scale") or 1.0)
    except Exception:
        S = 1.0
    # 窗口图标：打包后放在 _MEIPASS，源码运行时在脚本同目录。
    #
    # 必须两种都设：iconbitmap(default=) 只改**窗口类**图标，任务栏按钮与
    # Alt-Tab 读的是 WM_GETICON —— 实测只设 default 时 WM_GETICON 仍返回 0，
    # 后台/任务栏显示的是系统通用图标。iconbitmap(ico)（不带 default）才会
    # 发 WM_SETICON，两者都设才能覆盖窗口、任务栏、Alt-Tab 三处。
    try:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(base, "basalt.ico")
        if os.path.exists(ico):
            root.iconbitmap(default=ico)
            root.iconbitmap(ico)
    except Exception:
        pass
    try:
        App(root, up, args.tab, settings, sources)
        root.mainloop()
    finally:
        if guard is not None:
            guard.release()


if __name__ == "__main__":
    main()
