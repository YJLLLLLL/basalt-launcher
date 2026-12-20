# -*- coding: utf-8 -*-
"""Toolkit: local analysis helpers ported from the reference design.

Pure-Python, standard library only (ctypes on Windows).  Nothing in here
touches Tk or does network I/O on import; callers run heavy calls on a
worker thread.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import sys
from pathlib import Path

GiB = 1024 ** 3
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------- 数据目录
# 启动器自己的所有状态（配置 / 价格表 / 按日用量 / 诊断 / uv 私有安装）都放在
# 程序旁边的 basalt-launcher-data\ 里，而不是散在 %USERPROFILE% 下的
# ~/.basalt-prices.json、~/.basalt-usage-daily.json、~/.basalt-launcher\ 等。
# · exe 目录可写      → <exe 目录>\basalt-launcher-data\
# · exe 目录不可写    → <用户目录>\.basalt-launcher-data\（便携盘 / Program Files）
# · 源码运行          → <脚本目录>\basalt-launcher-data\（测试用 BASALT_DATA_DIR 覆盖）
# 环境变量 BASALT_DATA_DIR / BASALT_THEME 等一样：命令行 > 环境变量 > 配置文件 > 默认。
_DATA_DIR = Path()


def data_dir():
    """启动器数据目录（Path）。"""
    return _DATA_DIR


def _pick_data_dir():
    """定下数据目录：程序旁可写就用程序旁，否则退回用户目录；最后兜底临时目录。"""
    global _DATA_DIR
    env = os.environ.get("BASALT_DATA_DIR", "").strip()
    if env:
        try:
            p = Path(env).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            _DATA_DIR = p
            return
        except Exception:
            pass
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        base = Path(sys.executable).resolve().parent
        cands = [base / "basalt-launcher-data", Path.home() / ".basalt-launcher-data"]
    else:
        cands = [Path(__file__).resolve().parent / "basalt-launcher-data"]
    for cand in cands:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write-probe"
            probe.write_text("x", encoding="utf-8")
            probe.unlink()
            _DATA_DIR = cand
            return
        except Exception:
            continue
    try:
        import tempfile
        _DATA_DIR = Path(tempfile.gettempdir()) / "basalt-launcher-data"
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        _DATA_DIR = Path.cwd() / "basalt-launcher-data"


_pick_data_dir()


def _run(args, timeout=8.0, cwd=None, env=None):
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="mbcs",
                              errors="replace", timeout=timeout, cwd=cwd, env=env,
                              creationflags=CREATE_NO_WINDOW)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 1, ""


# ---------------------------------------------------------------- packinfo
MAGIC = b"BASALTMF"
HEADER = struct.Struct("<8sIIQ40s")
ENTRY = struct.Struct("<64sQQ32s16s")
HEADER_BYTES = 64 << 10

FIXED_PARTS = ("dense", "dense_i8", "head_i8", "hc_fp8", "dflash2",
               "mtp/dense", "mtp/experts")
TINY_PARTS = ("dense.index", "mtp/dense.index", "mtp/draft_vocab", "experts.layout",
              "tokenizer/merges.txt", "tokenizer/token_type.json",
              "tokenizer/tokenizer.json", "tokenizer/vocab.json")

_PACK_CACHE = {}
_PACK_LOCK = threading.Lock()

KV_FACTOR = {"fp16": 2.0, "int8": 1.0625, "nvfp4": 0.5625, "q4_0": 0.5625,
             "k8v4": 0.7969, "k8v5": 0.7070, "fp8": 0.6}


def _read_head(path):
    with open(path, "rb") as fh:
        head = fh.read(HEADER_BYTES)
    if len(head) < HEADER.size:
        raise ValueError("file too short")
    magic, version, count, total, _res = HEADER.unpack_from(head, 0)
    if magic != MAGIC:
        raise ValueError("not a .basalt archive")
    sections = []
    for i in range(min(count, 511)):
        off = HEADER.size + i * ENTRY.size
        if off + ENTRY.size > len(head):
            break
        name_b, soff, size, _digest, _extra = ENTRY.unpack_from(head, off)
        name = name_b.split(b"\0", 1)[0].decode("utf-8", "replace")
        if name:
            sections.append({"name": name, "offset": soff, "size": size})
    return {"version": version, "total": total, "sections": sections}


def _read_meta(path, section):
    try:
        with open(path, "rb") as fh:
            fh.seek(section["offset"])
            raw = fh.read(section["size"])
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def pack_load(path):
    """Parse a .basalt archive. Returns ok=False + error on failure."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError as exc:
        return {"ok": False, "error": "cannot read: %s" % exc}
    key = str(p).lower()
    stamp = (st.st_mtime_ns, st.st_size)
    with _PACK_LOCK:
        hit = _PACK_CACHE.get(key)
        if hit and hit["stamp"] == stamp:
            return hit["data"]
    try:
        head = _read_head(p)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    sections = {s["name"]: s for s in head["sections"]}
    meta = _read_meta(p, sections["meta"]) if "meta" in sections else {}
    kv = meta.get("gguf_kv") or {}

    def gib(name):
        sec = sections.get(name)
        return sec["size"] / GiB if sec else 0.0

    fixed = sum(gib(n) for n in FIXED_PARTS) + sum(gib(n) for n in TINY_PARTS)
    experts = gib("experts")
    gguf = gib("gguf")
    arch = {
        "layers": kv.get("qwen4exp.block_count") or kv.get("general.block_count") or 0,
        "experts": kv.get("qwen4exp.expert_count") or 0,
        "experts_used": kv.get("qwen4exp.expert_used_count") or 0,
        "embedding": kv.get("qwen4exp.embedding_length") or 0,
        "expert_ff": kv.get("qwen4exp.expert_feed_forward_length") or 0,
        "kv_heads": kv.get("qwen4exp.attention.head_count_kv") or 0,
        "value_len": kv.get("qwen4exp.attention.value_length") or 0,
        "recurrent": kv.get("qwen4exp.attention.recurrent_layers") or [],
        "arch": kv.get("general.architecture") or "",
    }
    arch["attention_layers"] = sum(1 for v in arch["recurrent"] if v is False) or arch["layers"]
    data = {
        "ok": True,
        "path": str(p),
        "name": p.stem,
        "size_gib": round(head["total"] / GiB, 2),
        "version": head["version"],
        "fixed_gib": round(fixed, 3),
        "experts_gib": round(experts, 3),
        "file_gib": round(gguf, 3),
        "per_expert_mib": round(experts * 1024 / arch["experts"], 2) if arch["experts"] else 0,
        "arch": arch,
        "sections": [{"name": s["name"], "gib": round(s["size"] / GiB, 3)}
                     for s in head["sections"]],
        "meta": {
            "format": meta.get("format", ""),
            "name": meta.get("name", ""),
            "expert_format": ((meta.get("checkpoint") or {}).get("experts") or {}).get("format", ""),
        },
    }
    with _PACK_LOCK:
        _PACK_CACHE[key] = {"stamp": stamp, "data": data}
    return data


def kv_gib(arch, ctx, kv_type="int8"):
    """KV bytes for ctx tokens, full-attention layers only."""
    layers = arch.get("attention_layers") or arch.get("layers") or 0
    kv_heads = arch.get("kv_heads") or 0
    vlen = arch.get("value_len") or 0
    if not (layers and kv_heads and vlen):
        return 0.0
    per_value = KV_FACTOR.get(str(kv_type), 1.0625)
    tokens = max(int(ctx or 0), 1)
    return tokens * layers * kv_heads * vlen * 2 * per_value / GiB


def model_file_info(path):
    """Light validation for a .basalt file (version 2 expected)."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError as exc:
        return {"valid": False, "error": "not found: %s" % exc, "size": 0, "version": 0}
    try:
        head = _read_head(p)
    except Exception as exc:
        return {"valid": False, "error": str(exc), "size": st.st_size, "version": 0}
    if head["version"] < 2:
        return {"valid": False, "error": "version %s too old" % head["version"],
                "size": st.st_size, "version": head["version"]}
    return {"valid": True, "error": "", "size": st.st_size, "version": head["version"]}


# ---------------------------------------------------------------- planner
_GRAPH_MIB = 1536      # CUDA graph / scratch / head room, measured ~1.5 GiB
_VRAM_OTHER_FLOOR = 700


def _mem_info():
    """Physical memory via GlobalMemoryStatusEx; no psutil."""
    total = avail = 0
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            total = st.ullTotalPhys
            avail = st.ullAvailPhys
    except Exception:
        pass
    return total, avail


def _gpu_vram():
    """(total_mib, used_mib) from nvidia-smi, -1 when unavailable."""
    code, out = _run(["nvidia-smi", "--query-gpu=memory.total,memory.used",
                      "--format=csv,noheader,nounits"], timeout=6)
    if code != 0 or not out.strip():
        return -1, -1
    try:
        parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
        return int(float(parts[0])), int(float(parts[1]))
    except Exception:
        return -1, -1


def _engine_ram_gib():
    """RSS of all basalt.exe processes, GiB (psutil optional)."""
    try:
        import psutil
        total = 0
        for proc in psutil.process_iter(["name", "memory_info"]):
            if (proc.info.get("name") or "").lower() == "basalt.exe":
                info = proc.info.get("memory_info")
                if info:
                    total += info.rss
        return total / GiB
    except Exception:
        return 0.0


def plan(model_path, opts=None):
    """Layered memory plan: fixed weights + experts split over VRAM / RAM / SSD.

    opts keys: ctx, kv, max_running, vram_reserve_mib, ram_reserve_mib,
    expert_cache, kv_resident, engine_vram_mib, engine_running, same_model.
    Returns {"ok": True, "tiers": [...], "verdict": {...}, "model": {...}}.
    """
    info = pack_load(model_path)
    if not info.get("ok"):
        return {"ok": False, "error": info.get("error", "cannot read model file")}
    o = opts or {}

    def pick(key, default):
        value = o.get(key)
        return default if value in (None, "") else value

    ctx = int(pick("ctx", 8192))
    kv_type = str(pick("kv", "int8"))
    vram_reserve = int(pick("vram_reserve_mib", 700))
    ram_reserve = int(pick("ram_reserve_mib", 2048))
    expert_cache_raw = str(pick("expert_cache", "auto"))
    kv_resident = int(pick("kv_resident", 0) or 0)

    arch = info["arch"]
    n_experts = max(int(arch.get("experts") or 0), 1)
    per_expert_gib = info["experts_gib"] / n_experts
    fixed_gib = info["fixed_gib"]
    kv_total = kv_gib(arch, ctx, kv_type)
    resident_cells = min(max(kv_resident, 0), ctx) if kv_resident else 0
    kv_vram = kv_gib(arch, resident_cells, kv_type) if resident_cells else kv_total
    kv_ram = max(kv_total - kv_vram, 0.0)

    vram_total_mib, vram_used_mib = _gpu_vram()
    engine_mib = int(o.get("engine_vram_mib") or 0)
    same_model = bool(o.get("same_model"))
    other_mib = max(vram_used_mib - engine_mib, _VRAM_OTHER_FLOOR) \
        if vram_total_mib > 0 else _VRAM_OTHER_FLOOR
    vram_total = vram_total_mib / 1024 if vram_total_mib > 0 else 0.0
    vram_budget = max(vram_total - other_mib / 1024 - vram_reserve / 1024 - _GRAPH_MIB / 1024, 0)

    ram_total, ram_avail = _mem_info()
    eng_ram = _engine_ram_gib() if same_model else 0.0
    ram_avail_gib = ram_avail / GiB + eng_ram
    ram_budget = max(ram_avail_gib - ram_reserve / 1024 - 1.0 - kv_ram, 0)

    room = vram_budget - fixed_gib - kv_vram
    experts_gpu = 0 if room <= 0 else min(n_experts, int(room // per_expert_gib))
    requested_cache = None
    if str(expert_cache_raw).lower() not in ("auto", "", "none"):
        try:
            requested_cache = int(expert_cache_raw)
        except ValueError:
            requested_cache = None
        if requested_cache is not None:
            experts_gpu = min(experts_gpu, max(requested_cache, 0))

    remaining = n_experts - experts_gpu
    experts_ram = min(remaining, int(ram_budget // per_expert_gib)) if per_expert_gib else remaining
    experts_ram = max(experts_ram, 0)
    experts_file = n_experts - experts_gpu - experts_ram

    gpu_used = fixed_gib + experts_gpu * per_expert_gib + kv_vram
    ram_used = experts_ram * per_expert_gib + ram_reserve / 1024
    file_used = experts_file * per_expert_gib
    ple_gib = info["file_gib"]

    tips = []
    level = "ok"
    if experts_gpu == 0 and fixed_gib + kv_vram > vram_budget:
        level = "fail"
        title = "VRAM cannot fit fixed weights after restart"
        message = ("need %.1f GiB (weights %.1f + KV %.1f), only %.1f GiB free"
                   % (fixed_gib + kv_vram, fixed_gib, kv_vram, vram_budget))
        tips.append("lower context or switch KV to int8/nvfp4")
        tips.append("close programs holding VRAM (browsers, other servers)")
    elif experts_file > 0:
        level = "warn"
        title = "%d experts left to read from file" % experts_file
        message = ("VRAM holds %d, RAM holds %d, %d (%.1f GiB) only fit on disk"
                   % (experts_gpu, experts_ram, experts_file, file_used))
        tips.append("close programs using RAM/VRAM, or lower RAM reserve (now %d MiB)" % ram_reserve)
        tips.append("lower context (now %s) to free VRAM for more experts" % f"{ctx:,}")
    else:
        title = "all experts fit in VRAM + RAM"
        message = "VRAM %d, RAM %d, no expert file reads at run time" % (experts_gpu, experts_ram)
    if requested_cache is not None and requested_cache > experts_gpu:
        tips.append("expert cache %d exceeds VRAM capacity %d; using %d"
                    % (requested_cache, experts_gpu, experts_gpu))

    return {
        "ok": True,
        "model": {
            "path": info["path"], "name": info["name"], "size_gib": info["size_gib"],
            "fixed_gib": round(fixed_gib, 2), "experts_gib": round(info["experts_gib"], 2),
            "expert_count": n_experts, "per_expert_mib": round(per_expert_gib * 1024, 1),
            "layers": arch.get("layers"), "attention_layers": arch.get("attention_layers"),
            "ple_gib": round(ple_gib, 2),
            "expert_format": info["meta"].get("expert_format", ""),
        },
        "knobs": {"ctx": ctx, "kv": kv_type, "max_running": int(pick("max_running", 1)),
                  "vram_reserve_mib": vram_reserve, "ram_reserve_mib": ram_reserve,
                  "expert_cache": expert_cache_raw, "kv_resident": kv_resident},
        "hw": {"vram_total_mib": vram_total_mib, "vram_other_mib": other_mib,
               "ram_total_gib": round(ram_total / GiB, 1),
               "ram_available_gib": round(ram_avail_gib, 1),
               "engine_running": bool(o.get("engine_running")),
               "engine_model_match": same_model},
        "tiers": [
            {"key": "gpu", "label": "GPU", "total_gib": round(vram_total, 1),
             "used_gib": round(gpu_used, 2),
             "parts": [
                 {"label": "fixed weights", "gib": round(fixed_gib, 2)},
                 {"label": "expert cache · %d" % experts_gpu,
                  "gib": round(experts_gpu * per_expert_gib, 2)},
                 {"label": "KV (%s · %s ctx)" % (kv_type, f"{ctx:,}"), "gib": round(kv_vram, 3)},
                 {"label": "other programs / graph",
                  "gib": round((other_mib + _GRAPH_MIB) / 1024, 2)},
             ]},
            {"key": "ram", "label": "RAM", "total_gib": round(ram_total / GiB, 1),
             "used_gib": round(ram_used, 2),
             "parts": [
                 {"label": "resident experts · %d" % experts_ram,
                  "gib": round(experts_ram * per_expert_gib, 2)},
                 *([{"label": "KV streaming", "gib": round(kv_ram, 3)}] if kv_ram > 0.01 else []),
                 {"label": "system reserve", "gib": round(ram_reserve / 1024, 2)},
                 {"label": "other programs",
                  "gib": round(max((ram_total - ram_avail) / GiB - eng_ram, 0), 2)},
             ]},
            {"key": "disk", "label": "Disk · on demand", "total_gib": info["size_gib"],
             "used_gib": round(file_used + ple_gib, 2),
             "parts": [
                 {"label": "experts on disk · %d" % experts_file, "gib": round(file_used, 2)},
                 {"label": "n-gram table (PLE)", "gib": round(ple_gib, 2)},
             ]},
        ],
        "verdict": {"level": level, "title": title, "message": message, "tips": tips[:3]},
    }


# ---------------------------------------------------------------- recommend
PRESETS = [{
    "id": "qwen4-35b-a3b-16gb",
    "label": "Qwen4-35B-A3B · 16 GB GPU",
    "match": ("qwen4-35b-a3b",),
    "vram_gib": (13.0, 20.5),
    "min_ram_gib": 28.0,
    "ple_ram_avail_gib": 19.0,
    "settings": {"kv": "nvfp4", "kv_resident": 0, "ple_io": "direct", "max_running": 1,
                 "max_context": 262144, "vram_reserve_mib": 512, "ram_reserve_mib": 1024,
                 "spec": 4, "expert_cache": "auto", "vision": "dynamic"},
    "measured": {"decode_tps": 183.3, "prompt_tps": 861.0, "ttft_ms": 227.4,
                 "baseline_decode_tps": 171.1, "baseline_prompt_tps": 834.9,
                 "baseline_ttft_ms": 236.1},
    "note": "16 GB GPU measured: decode 183 tok/s, prompt 861 tok/s",
}]


def recommend_suggest(model_name, vram_gib, ram_gib, ram_avail_gib=None):
    name = (model_name or "").lower()
    for preset in PRESETS:
        if not any(k in name for k in preset["match"]):
            continue
        lo, hi = preset["vram_gib"]
        if not (lo <= vram_gib <= hi):
            continue
        settings = dict(preset["settings"])
        note = preset["note"]
        avail = ram_gib if ram_avail_gib is None else ram_avail_gib
        if settings.get("ple_io") == "ram" and (ram_gib < preset["min_ram_gib"]
                                                or avail < preset["ple_ram_avail_gib"]):
            settings["ple_io"] = "direct"
        return {"id": preset["id"], "label": preset["label"], "settings": settings,
                "measured": preset["measured"], "note": note}
    return None


# ---------------------------------------------------------------- engines
ENGINE_REPO = "jesdga95/basalt"
_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def version_tuple(text):
    m = _VERSION_RE.search(str(text or ""))
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def _dir_size(path):
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def engine_probe(path):
    """Inspect an engine folder: valid flag, version, size_mb, error."""
    p = Path(path)
    info = {"path": str(p), "name": p.name, "valid": False, "version": "",
            "size_mb": 0, "error": ""}
    if not p.is_dir():
        info["error"] = "dir missing"
        return info
    exe = p / "bin" / ("basalt.exe" if os.name == "nt" else "basalt")
    if not exe.exists():
        # allow repo root: resolve to the newest basalt* child with bin/basalt.exe
        try:
            children = [c for c in p.glob("basalt*") if (c / "bin" / "basalt.exe").is_file()]
            if children:
                children.sort(key=lambda c: version_tuple(c.name), reverse=True)
                p = children[0]
                info["path"] = str(p)
                info["name"] = p.name
                exe = p / "bin" / "basalt.exe"
        except OSError:
            pass
    if not exe.exists():
        info["error"] = "missing bin/basalt.exe"
        return info
    info["size_mb"] = round(_dir_size(p) / (1024 * 1024))
    ver = _engine_version(p, exe)
    if ver:
        info["valid"] = True
        info["version"] = ver
    else:
        info["error"] = "cannot determine version"
    # 能否直接启动：serve 需要自己的 .venv 和 CUDA 13 cuBLAS DLL。
    # 缺任何一个，切过去点「启动」都会立刻失败 —— 在列表里就把这个事实
    # 标出来（pymissing / cublasmissing），不让用户切完才在报错里发现。
    info["pymissing"] = not (p / ".venv" / "Scripts" / "python.exe").is_file() and \
        not (p / ".venv" / "bin" / "python").is_file()
    info["cublasmissing"] = (not cublas_available(p)) if os.name == "nt" else False
    return info


_CUBLAS_LOCAL = ("cublasLt64_13.dll", "cublas64_13.dll", "libcublasLt.so.13", "libcublasLt.so")
_CUBLAS_DLL = ("cublas64_13.dll", "cublasLt64_13.dll")


def cublas_available(engine_dir):
    """引擎能不能找到 CUDA 13 cuBLAS。

    引擎在运行时加载 cuBLAS：先看 exe 同目录（引擎的 bin\\），找不到就走系统
    搜索路径（PATH / 已装的 CUDA 工具包）。只查引擎自己的 bin\\ 会把「装了
    CUDA 13 工具包」的机器误报成缺件 —— 本机实测 `basalt doctor` 报的是
    C:\\Program Files\\NVIDIA GPU Computing Toolkit\\CUDA\\v13.5\\bin\\x64\\cublas64_13.dll。
    """
    p = Path(engine_dir)
    try:
        if any((p / "bin" / n).is_file() for n in _CUBLAS_LOCAL):
            return True
    except OSError:
        pass
    if os.name != "nt":
        return False
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        try:
            if any((Path(d) / n).is_file() for n in _CUBLAS_DLL):
                return True
        except OSError:
            continue
    for root in (r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA",
                 r"C:\Program Files (x86)\NVIDIA GPU Computing Toolkit\CUDA",
                 os.environ.get("CUDA_PATH", ""), os.environ.get("CUDA_HOME", "")):
        if not root:
            continue
        try:
            for d in sorted(Path(root).glob("v*"), reverse=True):
                for sub in (d / "bin" / "x64", d / "bin"):
                    if any((sub / n).is_file() for n in _CUBLAS_DLL):
                        return True
            # CUDA_PATH / CUDA_HOME 直接指向版本目录时没有 v* 这一层
            for sub in (Path(root) / "bin" / "x64", Path(root) / "bin"):
                if any((sub / n).is_file() for n in _CUBLAS_DLL):
                    return True
        except OSError:
            continue
    return False


def engine_doctor(path, timeout=25.0):
    """跑引擎自带的自检（`basalt doctor --json`），返回解析后的结果。

    引擎自己的诊断最权威：一行一个缺失项并直接给修法。返回原样的 JSON dict
    （ok / python / cuda / checks[...]）；跑不起来时返回 {"error": ...} ——
    Windows 上缺 VC++ 运行库会让 exe 静默退出（0xC0000135），这时也要说清楚。
    """
    p = Path(path)
    exe = p / "bin" / ("basalt.exe" if os.name == "nt" else "basalt")
    if not exe.is_file():
        return {"error": "missing bin/basalt.exe"}
    code, out = _run([str(exe), "doctor", "--json"], timeout=timeout)
    txt = (out or "").strip()
    i = txt.find("{")
    if i < 0:
        return {"error": "timeout" if code == 124 else "exit %s, no JSON output" % code}
    try:
        d, _ = json.JSONDecoder().raw_decode(txt[i:])
    except Exception as e:
        return {"error": "unparsable output: %s" % e}
    if not isinstance(d, dict):
        return {"error": "unexpected output"}
    d["_exit"] = code
    return d


# ---------------------------------------------------------------- 自动修复
UV_HOME = os.path.join(str(data_dir()), "uv")
# 自动装 uv 时的索引顺序：官方源不行就换国内镜像（国内机器直连 pypi 常超时）
UV_INDEXES = (None, "https://pypi.tuna.tsinghua.edu.cn/simple",
              "https://mirrors.aliyun.com/pypi/simple/")


def _uv_exe_in(prefix):
    for sub in ("Scripts", "bin"):
        p = os.path.join(prefix, sub, "uv.exe" if os.name == "nt" else "uv")
        if os.path.isfile(p):
            return p
    return None


def uv_candidates():
    """uv 的候选命令前缀（只做路径查找，不起子进程）。"""
    out = []
    u = shutil.which("uv")
    if u:
        out.append([u])
    exe = _uv_exe_in(UV_HOME)          # 之前自动装到私有目录的那份
    if exe:
        out.append([exe])
    for py in ("python", "py"):
        p = shutil.which(py)
        if p:
            out.append([p, "-m", "uv"])
    return out


def uv_usable(timeout=15.0):
    """真跑一次 `uv --version` 确认可用；返回可用的命令前缀或 None。

    只查 PATH 会把「有 python 但没装 uv 模块」的机器误判成有 uv，修复跑到
    一半才报错。调用方必须在后台线程里用它（要起子进程）。
    """
    for argv in uv_candidates():
        code, _out = _run(argv + ["--version"], timeout=timeout)
        if code == 0:
            return argv
    return None


def ensure_uv(timeout=900.0):
    """拿到能用的 uv；本机没有就自动装到用户目录（不动系统环境）。

    修复不能把「先去装 uv」甩给用户 —— 装 uv 只是手段，装到数据目录的
    uv 子目录私有前缀里，不写 PATH、不动系统 Python。
    """
    argv = uv_usable()
    if argv:
        return argv
    py = shutil.which("python") or shutil.which("py") or shutil.which("python3")
    if not py:
        return None
    try:
        os.makedirs(UV_HOME, exist_ok=True)
    except OSError:
        return None
    for idx in UV_INDEXES:
        args = [py, "-m", "pip", "install", "--prefix", UV_HOME, "--disable-pip-version-check",
                "--no-warn-script-location", "uv"]
        if idx:
            args += ["-i", idx]
        code, _out = _run(args, timeout=timeout)
        exe = _uv_exe_in(UV_HOME)
        if exe and code == 0 and _run([exe, "--version"], timeout=30)[0] == 0:
            return [exe]
    return None


def engine_fix_venv(path, uv=None, timeout=1800.0):
    """在引擎目录跑 `uv sync`，按 uv.lock 建 .venv。返回 (ok, 文本)。

    官方源拉不动就换国内镜像重试 —— 装依赖失败绝大多数是网络问题，
    不该把「你换个源再试」甩给用户。
    """
    if not path or not os.path.isdir(path):
        return False, "dir missing"
    argv = uv or ensure_uv()
    if not argv:
        return False, "uv not found"
    made = os.path.isfile(os.path.join(path, ".venv", "Scripts", "python.exe")) or \
        os.path.isfile(os.path.join(path, ".venv", "bin", "python"))
    txt = ""
    for idx in UV_INDEXES:
        env = None
        if idx:
            env = dict(os.environ, UV_INDEX_URL=idx, UV_DEFAULT_INDEX=idx)
        code, out = _run(argv + ["sync"], timeout=timeout, cwd=path, env=env)
        txt = (out or "").strip()[-1500:]
        if code == 0 and (made or os.path.isfile(os.path.join(path, ".venv", "Scripts",
                                                             "python.exe")) or
                          os.path.isfile(os.path.join(path, ".venv", "bin", "python"))):
            return True, txt
    return False, txt or "uv sync failed"


_CUBLAS_REDIST = "https://developer.download.nvidia.com/compute/cuda/redist/libcublas/"


def _cublas_arch(engine_dir):
    return "windows-arm64" if "arm64" in str(engine_dir).lower() else "windows-x86_64"


def engine_fix_cublas(path, sources=(), stop=None, progress=None, timeout=60.0):
    """把 CUDA 13 cuBLAS DLL 补进引擎的 bin\\。

    先从本机其它已装引擎复制（离线、最快）；都没有再去 NVIDIA 官方 redist
    下载对应架构的 libcublas 包，只取 cublas64_13.dll 与 cublasLt64_13.dll。
    只补缺的，不覆盖已有文件。返回 (ok, 文本)。
    """
    if os.name != "nt":
        return False, "only supported on Windows"
    if not path or not os.path.isdir(path):
        return False, "dir missing"
    bindir = Path(path) / "bin"
    try:
        bindir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return False, str(e)[:160]
    need = [n for n in _CUBLAS_DLL if not (bindir / n).is_file()]
    if not need:
        return True, "already present"
    # 1) 本机其它已装引擎里现成的 DLL
    for src in sources or ():
        if not src or os.path.normcase(os.path.realpath(src)) == \
                os.path.normcase(os.path.realpath(path)):
            continue
        sbin = Path(src) / "bin"
        got = []
        for n in list(need):
            f = sbin / n
            try:
                if f.is_file():
                    shutil.copy2(str(f), str(bindir / n))
                    got.append(n)
                    need.remove(n)
            except OSError:
                continue
        if got and not need:
            return True, "copied from %s" % os.path.basename(str(src).rstrip("\\/"))
    if not need:
        return True, "copied"
    # 2) NVIDIA 官方 redist
    arch = _cublas_arch(path)
    url = _CUBLAS_REDIST + arch + "/"
    try:
        with _NO_PROXY.open(urllib.request.Request(url, headers={"User-Agent": "basalt-launcher"}),
                            timeout=timeout) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:
        return False, "cannot read %s (%s)" % (url, str(e)[:120])
    pat = re.compile(r"libcublas-%s-(\d+)\.(\d+)\.(\d+)\.(\d+)-archive\.zip" % re.escape(arch))
    hits = pat.findall(html)
    if not hits:
        return False, "no libcublas archive listed at %s" % url
    ver = max(hits, key=lambda t: tuple(int(x) for x in t))
    name = "libcublas-%s-%s-archive.zip" % (arch, ".".join(ver))
    try:
        free = shutil.disk_usage(tempfile.gettempdir()).free
    except OSError:
        free = 0
    if free and free < 1.6 * (1 << 30):
        return False, "not enough free space for %s" % name
    out = os.path.join(tempfile.gettempdir(), name)
    ok, err = _ms_download(url + name, out, stop=stop, progress=progress, timeout=timeout)
    if not ok:
        return False, err or "download failed"
    sub = "arm64" if arch.endswith("arm64") else "x64"
    try:
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            for n in list(need):
                want = None
                for cand in ("bin/%s/%s" % (sub, n), "bin/%s" % n, n):
                    for m in names:
                        if m.replace("\\", "/").endswith(cand):
                            want = m
                            break
                    if want:
                        break
                if not want:
                    continue
                with z.open(want) as src_f, open(str(bindir / n), "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f, 1 << 20)
                need.remove(n)
    except Exception as e:
        return False, "extract failed: %s" % str(e)[:160]
    finally:
        try:
            os.remove(out)
        except OSError:
            pass
    if need:
        return False, "still missing: %s" % ", ".join(need)
    return True, "downloaded %s" % name


def _engine_version(p, exe):
    """Version from VERSION file, folder name, or exe --version (in that order)."""
    for rel in ("VERSION", os.path.join("bin", "VERSION")):
        f = p / rel
        try:
            if f.is_file():
                t = f.read_text(encoding="utf-8", errors="replace").strip()
                if t:
                    return t.lstrip("v")
        except OSError:
            pass
    m = _VERSION_RE.search(p.name)
    if m:
        return m.group(0).lstrip("v")
    code, out = _run([str(exe), "--version"], timeout=4)
    if code == 0:
        m = _VERSION_RE.search(out)
        if m:
            return m.group(0).lstrip("v")
    return ""


def engine_scan(parents, active=None, registry=None):
    """Scan parent dirs for basalt* folders containing bin/.

    Returns list sorted newest first with active/newest flags.
    """
    seen = {}
    for base in parents:
        try:
            if not base or not os.path.isdir(base):
                continue
            for name in os.listdir(base):
                child = os.path.join(base, name)
                if name.lower().startswith("basalt") and os.path.isdir(os.path.join(child, "bin")):
                    seen[os.path.normcase(os.path.realpath(child))] = child
        except OSError:
            continue
    for extra in (registry or []):
        if extra and os.path.isdir(extra) and os.path.isdir(os.path.join(extra, "bin")):
            seen.setdefault(os.path.normcase(os.path.realpath(extra)), extra)
    out = []
    active_norm = os.path.normcase(os.path.realpath(active)) if active else ""
    for path in seen.values():
        info = engine_probe(path)
        if not info["valid"]:
            continue
        info["active"] = os.path.normcase(os.path.realpath(info["path"])) == active_norm
        info["newest"] = False
        out.append(info)
    out.sort(key=lambda x: version_tuple(x.get("version")), reverse=True)
    if out:
        out[0]["newest"] = True
    return out


# ---------------------------------------------------------------- hub 榜单
MS_API = "https://www.modelscope.cn/api/v1/models"
MS_SITE = "https://www.modelscope.cn/models"
# 国内可直连的镜像放第一，官方放第二；两者都不通（离线）时调用方给出明确文案。
HF_APIS = ("https://hf-mirror.com", "https://huggingface.co")
HF_SITE = "https://huggingface.co"
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_hub_cache = {}

# ---------------------------------------------------------------- 下载源（自动探测 + 多源回退）
# 顺序有意义：国内可直连的 hf-mirror 排第一，官方 huggingface 其次，
# ModelScope 两个入口（HF 风格 resolve 与 api/v1 直链）兜底。
# 每次下载前先对每个源做一次轻量探测（1 字节 Range、短超时），只对
# 真正可达的源发起传输 —— 否则本机访问 huggingface.co 会卡 2×timeout
# 才失败，用户看到的就是「一直不动然后报错」。
# ModelScope 直链（api/v1/models/.../repo?FilePath=）放第一：本机实测 0.5s 内应答、
# 支持 Range、约 1 MB/s；hf-mirror 在高峰要 9~26s 才出首字节。其余源作为回退。
SOURCES = (
    {"key": "msapi", "label": "ModelScope 直链", "label_en": "ModelScope direct", "kind": "msapi", "base": MS_API},
    {"key": "ms", "label": "ModelScope 镜像", "label_en": "ModelScope mirror", "kind": "ms", "base": MS_SITE},
    {"key": "hf-mirror", "label": "HF 镜像", "label_en": "HF mirror", "kind": "hf", "base": "https://hf-mirror.com"},
    {"key": "hf", "label": "Hugging Face", "label_en": "Hugging Face", "kind": "hf", "base": "https://huggingface.co"},
)
_SRC_BY_KEY = {s["key"]: s for s in SOURCES}
_SRC_PROBE_TTL = 120.0
_src_probe_cache = {}     # key -> (ts, ok, err)
_src_pref = {"key": ""}   # 上一次下载成功的源，优先尝试


def _probe_once(src, repo, name, timeout):
    """发一次 1 字节 Range 请求；只有明确拿到 200/206 才算可达。
    任何异常（超时/SSL 抖动/HTTP 错误）都返回 (False, reason)，绝不抛出。"""
    s = src if isinstance(src, dict) else _SRC_BY_KEY.get(str(src or ""))
    if s is None:
        return False, "unknown source"
    try:
        if repo and name:
            u = source_url(s, repo, name)
            hdrs = {"User-Agent": "basalt-launcher", "Range": "bytes=0-0", "Accept-Encoding": "identity"}
            req = urllib.request.Request(u, headers=hdrs)
            with _NO_PROXY.open(req, timeout=timeout) as r:
                status = getattr(r, "status", 200)
                if status in (200, 206):
                    # 把 1 字节响应体读掉并关连接，避免服务端半开连接占着连接池
                    try:
                        r.read(1)
                    except Exception:
                        pass
                    return True, ""
                return False, "HTTP %s" % status
        else:
            _hub_get("%s/" % s["base"], timeout=timeout)
            return True, ""
    except Exception as exc:
        return False, str(exc)[:100]


def probe_all(repo, name, timeout=4.0, force=False):
    """并发探测所有源（结果写缓存）。返回 {key: (ok, err)}。总耗时 ≈ 最慢的那个源。"""
    now = time.time()
    res = {}
    todo = []
    for s in SOURCES:
        k = s["key"]
        c = None if force else _src_probe_cache.get(k)
        if c and now - c[0] < _SRC_PROBE_TTL:
            res[k] = (c[1], c[2])
        else:
            todo.append(s)
    if todo:
        out = [None] * len(todo)

        def _w(i, s):
            out[i] = (s["key"],) + _probe_once(s, repo, name, timeout)

        ths = [threading.Thread(target=_w, args=(i, s), daemon=True) for i, s in enumerate(todo)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        for k, ok, err in out:
            _src_probe_cache[k] = (time.time(), ok, err)
            res[k] = (ok, err)
    return res


def ordered_sources(src_key="", repo="", name="", timeout=4.0, force=False):
    """返回按「可达优先 → 上次成功源 → 首选项」排序的 [(key, label), ...]。
    没有文件名时不发任何网络探测（探测对象是具体文件；对仓库名探测没有意义，
    而且会白等超时），只按上次成功源/注册表顺序排。"""
    pr = probe_all(repo, name, timeout=timeout, force=force) if (repo and name) else {}
    pref = _src_pref.get("key") or ""
    keys = [s["key"] for s in SOURCES]
    def rank(k):
        ok = pr.get(k, (False, ""))[0] if pr else True
        return (0 if ok else 1, 0 if k == pref else 1, 0 if k == src_key else 1, keys.index(k))
    ordered = sorted(keys, key=rank)
    return [(k, _SRC_BY_KEY[k]["label"]) for k in ordered]


def source_by_key(key):
    return _SRC_BY_KEY.get(str(key or ""))


def source_probe(src, repo="", name="", timeout=6.0, force=False):
    """探测一个源此刻能否取到某个文件。返回 (ok, err)。结果缓存 120 秒。"""
    key = src.get("key") if isinstance(src, dict) else str(src or "")
    now = time.time()
    c = None if force else _src_probe_cache.get(key)
    if c and now - c[0] < _SRC_PROBE_TTL:
        return c[1], c[2]
    ok, err = _probe_once(key, repo, name, timeout)
    _src_probe_cache[key] = (now, ok, err)
    return ok, err


def source_probe_reset():
    _src_probe_cache.clear()


def source_url(src, repo, name):
    """按源拼出某个仓库里某个文件的直链。"""
    s = src if isinstance(src, dict) else (_SRC_BY_KEY.get(str(src or "")) or {})
    kind = s.get("kind") or "hf"
    base = (s.get("base") or "").rstrip("/")
    repo = str(repo or "").strip().strip("/")
    name = str(name or "").strip().lstrip("/")
    if kind == "ms":
        # ModelScope 的 HF 风格 resolve：实测支持 Range（206）且「www.modelscope.cn」
        # 站点首页本身 16s 超时不代表 resolve 不可用 —— 探测固定打 resolve 路径。
        return "%s/%s/resolve/master/%s" % (base, repo, urllib.parse.quote(name))
    if kind == "msapi":
        return "%s/%s/repo?Revision=master&FilePath=%s" % (base, urllib.parse.quote(repo), urllib.parse.quote(name))
    return "%s/%s/resolve/main/%s" % (base, repo, urllib.parse.quote(name))


def source_candidates(repo, name, sources=None, prefer_ok=True):
    """返回按优先级排好的 [(src, url, ok, err), ...]。

    prefer_ok=True：先对每个源探测（带缓存），可达的排在前面、不可达的垫底
    （不可达的仍保留，作为探测误判时的兜底）。
    """
    lst = list(sources or SOURCES)
    pk = _src_pref.get("key")
    if pk:
        lst.sort(key=lambda s: 0 if s.get("key") == pk else 1)
    out = []
    for s in lst:
        u = source_url(s, repo, name)
        if prefer_ok:
            ok, err = source_probe(s, repo, name)
        else:
            ok, err = True, ""
        out.append((s, u, ok, err))
    out.sort(key=lambda x: 0 if x[2] else 1)
    return out


def source_mark_ok(key):
    s = _SRC_BY_KEY.get(str(key or ""))
    if s is not None:
        _src_pref["key"] = s["key"]
        _src_probe_cache[s["key"]] = (time.time(), True, "")


def hub_repo_files(repo, timeout=8.0, per_source=6.0):
    """列出一个 HF/ModelScope 仓库里可下载的 .basalt 文件（含体积）。
    返回 (ok, files, error)。files 里每项 {name, size, url, source, source_key, mirrors}。

    按「此刻可达的源」顺序并发探测（见 SOURCES），对可达源的清单接口逐个尝试：
      · kind=hf   → <base>/api/models/<repo>?blobs=true
      · kind=ms   → ModelScope 的 HF 风格 api（不可用就跳过）
      · kind=msapi→ <base>/<repo>/repo/files?Revision=master&Recursive=true
    单个源用短超时（per_source，默认 6s），不通的源 120 秒内不重试 ——
    以前每次都要对 huggingface.co 干等 2×timeout 才是「下载总是失败」的主因。
    """
    if not repo or "/" not in repo:
        return False, [], "bad repo"
    order = [k for k, _l in ordered_sources("", repo, "", timeout=min(5.0, per_source))]
    last = ""
    for key in order:
        s = _SRC_BY_KEY[key]
        try:
            if s["kind"] == "hf":
                url = "%s/api/models/%s?blobs=true" % (s["base"], urllib.parse.quote(repo))
                raw = _hub_get(url, per_source)
                info = json.loads(raw.decode("utf-8", "replace"))
                sib = info.get("siblings") or []
                files = []
                for it in sib:
                    if not isinstance(it, dict):
                        continue
                    nm = str(it.get("rfilename") or "")
                    if not nm.lower().endswith(".basalt"):
                        continue
                    files.append({"name": nm, "size": int(it.get("size") or 0),
                                  "url": "%s/%s/resolve/main/%s" % (s["base"], repo, urllib.parse.quote(nm)),
                                  "source": key, "source_key": key,
                                  "mirrors": {key: "%s/%s/resolve/main/%s" % (s["base"], repo, urllib.parse.quote(nm))}})
            elif s["kind"] == "msapi":
                ok, files, _e = ms_repo_files(repo, timeout=per_source)
                if not ok:
                    last = _e or "no basalt file"
                    continue
                for f in files:
                    f["source"] = key; f["source_key"] = key
                files = _attach_mirrors(files, repo)
            else:
                # kind=ms：ModelScope 的 HF 风格 api 实测拿不到清单，直接跳过
                # （它仍留在 SOURCES 里作为下载回退源）
                continue
            if files:
                if not any(isinstance(f.get("mirrors"), dict) and len(f.get("mirrors") or {}) > 1 for f in files):
                    files = _attach_mirrors(files, repo)
                return True, files, ""
            last = "no basalt file"
        except Exception as exc:
            last = "%s: %s" % (s["base"], str(exc)[:80])
    return False, [], last or "unreachable"


def _attach_mirrors(files, repo):
    """给清单里每个文件补 mirrors：各源按 source_url 拼出的直链。

    ModelScope 上是否存在该文件由下载时的探测/回退决定 —— 直链可以先拼出来，
    探测时 404/超时自然会被跳过，不影响首选源。
    """
    try:
        for f in files:
            nm = f.get("name") or ""
            ms = f.get("mirrors")
            if not isinstance(ms, dict):
                ms = {}
                f["mirrors"] = ms
            for s in SOURCES:
                ms.setdefault(s["key"], source_url(s, repo, nm))
    except Exception:
        pass
    return files


def mirror_list(src_key, repo, name, probe=True):
    """给一次下载产出有序的 [(源 key, 源 label, 直链), ...]：可达的源优先，
    其次上次成功的源，再其次清单给的源。probe=False 时不用探测结果（全按注册表顺序）。"""
    if probe:
        order = ordered_sources(src_key, repo, name, timeout=4.0)
    else:
        order = [(s["key"], s["label"]) for s in SOURCES]
        pk = str(src_key or "")
        pref = _src_pref.get("key") or ""
        def r(i_kv):
            k = i_kv[1][0]
            return (0 if (pref and k == pref) else 1, 0 if k == pk else 1, i_kv[0])
        order = [kv for _, kv in sorted(enumerate(order), key=r)]
    return [(k, label, source_url(_SRC_BY_KEY[k], repo, name)) for k, label in order]



def _hub_get(url, timeout=8.0):
    req = urllib.request.Request(url, headers={"User-Agent": "basalt-launcher",
                                               "Accept": "application/json"})
    with _NO_PROXY.open(req, timeout=timeout) as resp:
        return resp.read()


def _parse_ctx(text):
    """把 "512K" / "1M" / "262144" 归一成整数；拿不到返回 0。"""
    t = str(text or "").strip().upper()
    m = re.search(r"(\d+(?:\.\d+)?)\s*([KM])?", t)
    if not m:
        return 0
    v = float(m.group(1))
    if m.group(2) == "M":
        v *= 1_048_576
    elif m.group(2) == "K":
        v *= 1024
    return int(v)


def hub_huggingface(limit=10):
    err = ""
    for base in HF_APIS:
        try:
            data = json.loads(_hub_get(f"{base}/api/models?search=basalt&sort=downloads&direction=-1&limit=40", 8).decode("utf-8", "replace"))
        except Exception as exc:
            err = "%s: %s" % (base, str(exc)[:90])
            continue
        if not isinstance(data, list):
            continue
        items = []
        for it in data:
            if not isinstance(it, dict):
                continue
            ident = str(it.get("id") or "")
            if not ident:
                continue
            namespace, _, name = ident.partition("/")
            if not name:
                namespace, name = "", ident
            if "basalt" not in (namespace + " " + name).lower():
                continue
            items.append({"id": ident, "name": name, "namespace": namespace,
                          "downloads": int(it.get("downloads") or 0),
                          "stars": int(it.get("likes") or 0),
                          "lib": str(it.get("library_name") or ""),
                          "url": "%s/%s" % (HF_SITE, ident), "base": base})
        items.sort(key=lambda x: (x["downloads"], x["stars"]), reverse=True)
        return {"ok": True, "items": items[:limit], "source": "huggingface"}
    return {"ok": False, "items": [], "source": "huggingface", "error": err or "HuggingFace unavailable"}


def hub_modelscope(token, limit=10):
    payload = {"PageSize": 30, "PageNumber": 1, "SortBy": "Default",
               "Target": "", "SingleCriterion": [], "Name": "basalt"}
    try:
        req = urllib.request.Request(
            MS_API, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": "Bearer " + token, "User-Agent": "basalt-launcher"},
            method="POST")
        with _NO_PROXY.open(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:
        return {"ok": False, "items": [], "source": "modelscope", "error": str(exc)[:160]}

    def find(node):
        if isinstance(node, list):
            if node and isinstance(node[0], dict) and ("Name" in node[0] or "ModelName" in node[0]):
                return node
            for x in node:
                r = find(x)
                if r is not None:
                    return r
        elif isinstance(node, dict):
            for x in node.values():
                r = find(x)
                if r is not None:
                    return r
        return None

    models = find(data) or []
    items = []
    for m in models:
        if not isinstance(m, dict):
            continue
        name = m.get("Name") or m.get("ModelName") or ""
        ns = m.get("Path") or ""
        if not ns:
            org = m.get("Organization") or {}
            ns = org.get("Name") or org.get("Path") or ""
        ident = "%s/%s" % (ns, name) if ns else name
        if not name:
            continue
        items.append({"id": ident, "name": name, "namespace": ns,
                      "downloads": int(m.get("Downloads") or 0),
                      "stars": int(m.get("Stars") or 0),
                      "lib": "basalt",
                      "url": "%s/%s" % (MS_SITE, ident), "base": "https://www.modelscope.cn"})
    bl = [x for x in items if "basalt" in (x["id"]).lower()]
    if bl:
        items = bl
    items.sort(key=lambda x: (x["downloads"], x["stars"]), reverse=True)
    return {"ok": True, "items": items[:limit], "source": "modelscope"}


def hub_search(token="", kw="", limit=20):
    """按关键词搜 HuggingFace + ModelScope，**不加 basalt 过滤**。

    榜单只列带 basalt 关键词的仓库（那些能直接跑），但用户想找的模型未必带这个
    词 —— 没有搜索就只会得到一句"没检测到"。
    """
    kw = str(kw or "").strip()
    if not kw:
        return {"ok": False, "items": [], "source": "search", "error": "empty keyword"}
    items, err = [], ""

    def find(node):
        if isinstance(node, list):
            if node and isinstance(node[0], dict) and ("Name" in node[0] or "ModelName" in node[0]):
                return node
            for x in node:
                r = find(x)
                if r is not None:
                    return r
        elif isinstance(node, dict):
            for x in node.values():
                r = find(x)
                if r is not None:
                    return r
        return None

    q = urllib.parse.quote(kw)

    def _fmt(lib, ident):
        """这个仓库是不是 basalt 格式：True/False/None(看不出来)。"""
        s = str(lib or "").lower()
        low = str(ident or "").lower()
        if s == "basalt" or "basalt" in low:
            return True
        if s in ("gguf", "transformers", "safetensors", "mlx", "onnx", "pytorch"):
            return False
        if "gguf" in low or "awq" in low or "gptq" in low:
            return False
        return None

    for base in HF_APIS:
        try:
            data = json.loads(_hub_get(
                "%s/api/models?search=%s&sort=downloads&direction=-1&limit=40" % (base, q),
                10).decode("utf-8", "replace"))
        except Exception as exc:
            err = "%s: %s" % (base, str(exc)[:90])
            continue
        if isinstance(data, list):
            for it in data:
                if not isinstance(it, dict):
                    continue
                ident = str(it.get("id") or "")
                if not ident:
                    continue
                ns, _, name = ident.partition("/")
                if not name:
                    ns, name = "", ident
                items.append({"id": ident, "name": name, "namespace": ns,
                              "downloads": int(it.get("downloads") or 0),
                              "stars": int(it.get("likes") or 0),
                              "lib": str(it.get("library_name") or ""),
                              "basalt": _fmt(it.get("library_name"), ident),
                              "url": "%s/%s" % (HF_SITE, ident), "base": base})
            break
    try:
        payload = {"PageSize": 30, "PageNumber": 1, "SortBy": "Default",
                   "Target": "", "SingleCriterion": [], "Name": kw}
        req = urllib.request.Request(
            MS_API, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": "Bearer " + (token or ""), "User-Agent": "basalt-launcher"},
            method="POST")
        with _NO_PROXY.open(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        for m in (find(data) or []):
            if not isinstance(m, dict):
                continue
            name = m.get("Name") or m.get("ModelName") or ""
            ns = m.get("Path") or ""
            if not ns:
                org = m.get("Organization") or {}
                ns = org.get("Name") or org.get("Path") or ""
            if not name:
                continue
            ident = "%s/%s" % (ns, name) if ns else name
            items.append({"id": ident, "name": name, "namespace": ns,
                          "downloads": int(m.get("Downloads") or 0),
                          "stars": int(m.get("Stars") or 0), "lib": "",
                          "basalt": _fmt("", ident),
                          "url": "%s/%s" % (MS_SITE, ident),
                          "base": "https://www.modelscope.cn"})
    except Exception as exc:
        err = err or ("modelscope: %s" % str(exc)[:90])

    seen, out = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        out.append(it)
    out.sort(key=lambda x: (x["downloads"], x["stars"]), reverse=True)
    return {"ok": bool(out), "items": out[:limit], "source": "search",
            "error": "" if out else err}


def hub_hot(token="", source="huggingface", limit=10, force=False):
    """抓社区榜单。只认真正声明了 basalt 库的仓库（basalt 权重）；旧条目没有
    library_name 时仍按名称过滤。网络不可达时返回 ok=False 与明确 error。
    结果缓存 10 分钟（force=True 强制刷新）。"""
    now = time.time()
    ck = (source, token[:8] if token else "", limit)
    if not force and ck in _hub_cache and now - _hub_cache[ck][0] < 600:
        c = dict(_hub_cache[ck][1]); c["cached"] = True
        return c
    order = ["modelscope", "huggingface"] if source == "modelscope" else ["huggingface", "modelscope"]
    note = ""
    for cand in order:
        if cand == "modelscope":
            if not token:
                note = note or "ModelScope needs a token"
                continue
            res = hub_modelscope(token, limit)
        else:
            res = hub_huggingface(limit)
        if res.get("ok") and res.get("items"):
            # 只保留 basalt 权重：库名声明了 basalt，或名字里带 basalt 且不是其它库
            lib_ok = [x for x in res["items"]
                      if str(x.get("lib") or "").lower() == "basalt"
                      or "basalt" in x["id"].lower()]
            res["items"] = (lib_ok or res["items"])[:limit]
            _hub_cache[ck] = (now, dict(res))
            return res
        note = note or res.get("error") or "no result"
    return {"ok": False, "items": [], "source": source, "error": note or "no source available"}


def disk_free_gb(path):
    """目标目录所在盘的剩余空间（GiB）；取不到返回 0。目录不存在时向上找最近的祖先。"""
    try:
        p = os.path.abspath(path or ".")
        while p and not os.path.exists(p):
            np = os.path.dirname(p)
            if np == p:
                break
            p = np
        import shutil as _sh
        return round(_sh.disk_usage(p).free / float(GiB), 1)
    except Exception:
        return 0.0


def hub_download(url, out_path, total=0, have=0, stop=None, progress=None, timeout=30.0):
    """HTTP Range 断点续传下载。返回 (ok, message)。
    progress(have, total) 每隔约 1 MiB 调一次；stop 是 threading.Event，置位则中止。
    先写 .part 临时文件，完成后原子改名，避免半截文件被当成完整 .basalt。"""
    _lk = _dl_lock(os.path.abspath(out_path))
    _lk.acquire()
    try:
        return _hub_download_locked(url, out_path, total, have, stop, progress, timeout)
    finally:
        _lk.release()


def _hub_download_locked(url, out_path, total, have, stop, progress, timeout):
    part = out_path + ".part"

    def _finish_rename():
        """把写满的 .part 改名成成品。Windows 上 .part 可能还被瞬时占用（上一段连接/
        刚关掉的句柄、杀毒扫描），短重试而不是直接把 WinError 32 报给用户。"""
        last = None
        for _i in range(60):
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
                os.replace(part, out_path)
                return ""
            except PermissionError as exc:
                last = exc
                time.sleep(0.05)
            except Exception as exc:
                return str(exc)[:160]
        return str(last)[:160] if last is not None else "rename failed"
    if os.path.exists(part):
        have = max(have, os.path.getsize(part))
    elif os.path.exists(out_path):
        try:
            have = max(have, os.path.getsize(out_path))
        except OSError:
            pass
    hdrs = {"User-Agent": "basalt-launcher"}
    if have:
        hdrs["Range"] = "bytes=%d-" % have
    # 记住底层 socket，停止时 shutdown 一下：r.close() 在 keep-alive 连接上只是
    # 把连接放回 urllib 的连接池、并不真关，服务端线程/句柄还挂着，随后删 .part
    # 会碰到 WinError 32，而且服务端可能还会继续把数据灌进已关闭的文件里。
    sock = None
    r = None
    try:
        req = urllib.request.Request(url, headers=hdrs)
        r = _NO_PROXY.open(req, timeout=timeout)
        status = getattr(r, "status", 200)
        cl = r.headers.get("Content-Length")
        if status == 206:
            mode = "ab"
        else:
            mode = "wb"
            have = 0
            if total <= 0 and cl:
                total = int(cl)
        sock = getattr(getattr(r, "fp", None), "raw", None)
        sock = getattr(sock, "_sock", None)
        stopped = False
        with _open_retry(part, mode) as fh:
            acc = 0
            while True:
                if stop is not None and stop.is_set():
                    # 跳出循环让 with 关掉 .part 与响应流，再走到底部的 "stopped" 返回。
                    # Windows 上只要句柄没关就 os.remove(.part) 会报 WinError 32。
                    stopped = True
                    break
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                fh.write(chunk)
                have += len(chunk)
                acc += len(chunk)
                if progress and acc >= (1 << 20):
                    acc = 0
                    progress(have, total)
        if stopped:
            try:
                if sock is not None:
                    sock.shutdown(2)
            except OSError:
                pass
            return False, "stopped"
    except Exception as exc:
        return False, str(exc)[:200]
    finally:
        try:
            if r is not None:
                r.close()
        except Exception:
            pass
    if total and have < total:
        return False, "incomplete %d/%d" % (have, total)
    err = _finish_rename()
    if err:
        return False, err
    if progress:
        progress(have, total or have)
    return True, ""


def _open_retry(path, mode, tries=40, delay=0.05):
    """在 Windows 上打开文件可能撞上别的线程刚关、句柄尚未释放的一瞬间（WinError 32）。
    短暂重试而不是直接把「另一个程序正在使用此文件」甩到界面上。"""
    last = None
    for i in range(max(1, tries)):
        try:
            return open(path, mode)
        except PermissionError as exc:
            last = exc
            time.sleep(delay)
    raise last


# 同一个输出文件同时只允许一个下载在写：后到的等前一个彻底退出（正常退出或 stop 后收尾），
# 否则旧线程还会读 socket 写 .part，新线程却在计数/改名，必然出错。
_DL_LOCKS = {}
_DL_LOCKS_GUARD = threading.Lock()


def _dl_lock(out_path):
    with _DL_LOCKS_GUARD:
        lk = _DL_LOCKS.get(out_path)
        if lk is None:
            lk = threading.Lock()
            _DL_LOCKS[out_path] = lk
        return lk



def multi_download(repo, name, out_path, total=0, src_key="hf-mirror", stop=None,
                   progress=None, timeout=30.0, connect_timeout=8.0):
    """多源下载：在工作线程里把同一个文件从「此刻可达的源」逐个尝试，直到成功/取消。

    与 hub_download 的区别：不再「选定一个链接一直下到死」，而是
      1. 先 probe 每个源（1 字节 Range，短超时）—— 不可达的源直接跳过，
         不会因为某域名超时让进度条长时间停着；
      2. 对可达源按顺序发真正的 Range 续传请求，失败（连接被重置、非 2xx、
         中途断开）就换下一个源、接着同一个 .part 续传；
      3. 所有可达源都失败才算失败，错误文案带上每个源各自的原因。
    progress(have, total) 与 hub_download 同口径；stop 置位时尽快返回 (False, "stopped")。
    """
    out_path = os.path.abspath(out_path)
    _lk = _dl_lock(out_path)
    _lk.acquire()
    try:
        return _multi_download_locked(repo, name, out_path, total, src_key, stop,
                                      progress, timeout, connect_timeout)
    finally:
        _lk.release()


def _multi_download_locked(repo, name, out_path, total, src_key, stop, progress, timeout, connect_timeout):
    """逐源尝试下载：每个源最多试 2 次（首次先等首字节，失败后退避 0.4s 再试；
    仍失败换下一个源）。每次换源都从当前 .part 大小 Range 续传，不浪费已下字节。"""
    part = out_path + ".part"
    name = str(name or "").strip().lstrip("/")
    if not repo or not name:
        return False, "bad repo/file"
    if os.path.exists(out_path) and not os.path.exists(part):
        try:
            if total and os.path.getsize(out_path) == total:
                return True, ""
        except OSError:
            pass

    def _have():
        try:
            return os.path.getsize(part) if os.path.isfile(part) else 0
        except OSError:
            return 0

    def _finish():
        last = None
        for _i in range(60):
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
                os.replace(part, out_path)
                return ""
            except PermissionError as exc:
                last = exc
                time.sleep(0.05)
            except Exception as exc:
                return str(exc)[:160]
        return str(last)[:160] if last is not None else "rename failed"

    # 1) 并发探测所有源（缓存 2 分钟）：可达的排前，其次上次成功的源，再其次首选源。
    pr = probe_all(repo, name, timeout=min(6.0, connect_timeout), force=True)
    pref = _src_pref.get("key") or ""
    keys = [s["key"] for s in SOURCES]
    def _rank(k):
        ok = pr.get(k, (False, ""))[0]
        return (0 if ok else 1, 0 if k == pref else 1, 0 if k == src_key else 1, keys.index(k))
    order = sorted(keys, key=_rank)
    reachable = [k for k in order if pr.get(k, (False, ""))[0]]
    unreachable = [k for k in order if not pr.get(k, (False, ""))[0]]
    # 可达源按序全试；若一个可达都没有，把首选源也试一遍（探测可能误判）
    # 只有「一个可达源都没有」时才拿不可达源去碰运气 —— 可达源都试过且失败后，
    # 不再对已确认不可达的源白等一遍 connect_timeout。
    attempt_order = reachable if reachable else unreachable[:2]
    errs = []
    for k in attempt_order:
        label = _SRC_BY_KEY[k]["label"]
        url = source_url(_SRC_BY_KEY[k], repo, name)
        for attempt in range(2):
            if stop is not None and stop.is_set():
                return False, "stopped"
            have = _have()
            hdrs = {"User-Agent": "basalt-launcher", "Accept-Encoding": "identity"}
            if have:
                hdrs["Range"] = "bytes=%d-" % have
            sock = None
            r = None
            ok_this = False
            try:
                req = urllib.request.Request(url, headers=hdrs)
                r = _NO_PROXY.open(req, timeout=connect_timeout)
                status = getattr(r, "status", 200)
                if status not in (200, 206):
                    errs.append("%s: HTTP %s" % (label, status))
                    break
                cl = r.headers.get("Content-Length")
                if status == 206:
                    mode = "ab"
                else:
                    mode = "wb"
                    have = 0
                    if total <= 0 and cl:
                        total = int(cl)
                sock = getattr(getattr(r, "fp", None), "raw", None)
                sock = getattr(sock, "_sock", None)
                stopped = False
                with _open_retry(part, mode) as fh:
                    acc = 0
                    while True:
                        if stop is not None and stop.is_set():
                            stopped = True
                            break
                        chunk = r.read(1 << 18)
                        if not chunk:
                            break
                        fh.write(chunk)
                        have += len(chunk)
                        acc += len(chunk)
                        if progress and acc >= (1 << 20):
                            acc = 0
                            progress(have, total)
                if stopped:
                    try:
                        if sock is not None:
                            sock.shutdown(2)
                    except OSError:
                        pass
                    return False, "stopped"
                ok_this = True
            except Exception as exc:
                if stop is not None and stop.is_set():
                    return False, "stopped"
                errs.append("%s: %s" % (label, str(exc)[:90]))
            finally:
                try:
                    if r is not None:
                        r.close()
                except Exception:
                    pass
            if ok_this and total and have < total:
                errs.append("%s: incomplete %d/%d" % (label, have, total))
                ok_this = False
            if ok_this:
                err = _finish()
                if err:
                    return False, err
                if progress:
                    progress(have, total or have)
                source_mark_ok(k)
                return True, ""
            # 这个源这一次失败：稍等再试一次（等的是抖动恢复），之后换源
            if attempt == 0 and stop is not None and stop.wait(0.4):
                return False, "stopped"
    return False, ("; ".join(errs[-3:])[:300] if errs else "all sources failed")



def hub_repo_files_q(repo, timeout=8.0, force=False):
    """带缓存与多源回退的仓库文件清单。

    HF 镜像（hf-mirror.com）的仓库信息接口对部分仓库拿不到文件列表，
    官方 huggingface.co 一般可以。hub_repo_files 遇到前者时会继续试下一个源。
    返回 (ok, files, error)；files 每项 {name, size, url}。
    """
    now = time.time()
    ck = repo
    if not force and ck in _hub_cache and now - _hub_cache[ck][0] < 300:
        return _hub_cache[ck][1]
    res = hub_repo_files(repo, timeout=timeout)
    if res[0]:
        _hub_cache[ck] = (now, res)
    return res


def _ms_api_json(url, timeout=8.0):
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                               "User-Agent": "basalt-launcher"})
    with _NO_PROXY.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def ms_repo_files(repo, timeout=8.0):
    """ModelScope 仓库里的 .basalt 文件列表。返回 (ok, files, error)。
    每项 {name, size, url}（url 为官方直链，下载时需用 Range 头续传）。"""
    try:
        d = _ms_api_json(
            "%s/%s/repo/files?Revision=master&Recursive=true" % (MS_API, urllib.parse.quote(repo)),
            timeout)
    except Exception as exc:
        return False, [], str(exc)[:120]
    files = []
    for it in ((d.get("Data") or {}).get("Files") or []):
        nm = it.get("Path") or it.get("Name") or ""
        if not nm.lower().endswith(".basalt"):
            continue
        size = int(it.get("Size") or 0)
        files.append({"name": nm, "size": size,
                      "url": "%s/%s/repo?Revision=master&FilePath=%s"
                             % (MS_API, urllib.parse.quote(repo), urllib.parse.quote(nm))})
    if not files:
        return False, [], "no basalt file"
    return True, files, ""


def _ms_download(url, out_path, total=0, stop=None, progress=None, timeout=60.0):
    """ModelScope 直链下载。只认 HTTP Range 头（查询参数会被忽略）。"""
    _lk = _dl_lock(os.path.abspath(out_path))
    _lk.acquire()
    try:
        return _ms_download_locked(url, out_path, total, stop, progress, timeout)
    finally:
        _lk.release()


def _ms_download_locked(url, out_path, total, stop, progress, timeout):
    part = out_path + ".part"

    def _finish_rename():
        last = None
        for _i in range(60):
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
                os.replace(part, out_path)
                return ""
            except PermissionError as exc:
                last = exc
                time.sleep(0.05)
            except Exception as exc:
                return str(exc)[:160]
        return str(last)[:160] if last is not None else "rename failed"

    have = os.path.getsize(part) if os.path.exists(part) else 0
    if total and have >= total:
        err = _finish_rename()
        if err:
            return False, err
        return True, ""
    sock = None
    r = None
    try:
        hdrs = {"User-Agent": "basalt-launcher"}
        if have:
            hdrs["Range"] = "bytes=%d-" % have
        req = urllib.request.Request(url, headers=hdrs)
        r = _NO_PROXY.open(req, timeout=timeout)
        status = getattr(r, "status", 200)
        if status == 206:
            mode = "ab"
        else:
            mode = "wb"
            have = 0
        # 同 hub_download：拿到底层 socket，停止时 shutdown 一下把连接真正断掉
        sock = getattr(getattr(r, "fp", None), "raw", None)
        sock = getattr(sock, "_sock", None)
        stopped = False
        with _open_retry(part, mode) as fh:
            acc = 0
            while True:
                if stop is not None and stop.is_set():
                    # 跳出循环让 with 关掉 .part 与响应流，再走到底部的 "stopped" 返回。
                    # Windows 上只要句柄没关就 os.remove(.part) 会报 WinError 32。
                    stopped = True
                    break
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                fh.write(chunk)
                have += len(chunk)
                acc += len(chunk)
                if progress and acc >= (1 << 20):
                    acc = 0
                    progress(have, total)
        if stopped:
            try:
                if sock is not None:
                    sock.shutdown(2)
            except OSError:
                pass
            return False, "stopped"
    except Exception as exc:
        return False, str(exc)[:200]
    finally:
        try:
            if r is not None:
                r.close()
        except Exception:
            pass
    if total and have < total:
        return False, "incomplete %d/%d" % (have, total)
    err = _finish_rename()
    if err:
        return False, err
    return True, ""




# ---------------------------------------------------------------- probe / 自检
def _port_free(port):
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.8)
        return s.connect_ex(("127.0.0.1", int(port))) != 0
    except Exception:
        return True
    finally:
        try:
            s.close()
        except Exception:
            pass


def _http_json(url, timeout=1.5):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "basalt-launcher"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return {}


def check_env(settings, model_path=""):
    """Environment checklist. Each item: key/title/status(ok|warn|fail|info)/detail/hint.

    status 只有四档；"可修复"的项额外带 fix 字段（fix = "python"|"cuda"|"engine"）。
    """
    items = []
    gpus = []
    code, out = _run(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,"
                      "memory.total,driver_version", "--format=csv,noheader,nounits"], timeout=6)
    if code == 0 and out.strip():
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 6:
                try:
                    gpus.append({"name": parts[1], "total_mib": int(float(parts[2])),
                                 "used_mib": int(float(parts[3])), "driver": parts[5]})
                except ValueError:
                    pass
    ram_total, ram_avail = _mem_info()

    # 1 引擎
    engine_dir = str(settings.get("engine_dir") or settings.get("engine_cwd") or "")
    exe = os.path.join(engine_dir, "bin", "basalt.exe") if engine_dir else ""
    if exe and os.path.isfile(exe):
        items.append({"key": "engine", "title": "推理引擎", "status": "ok",
                      "detail": exe, "hint": ""})
    else:
        items.append({"key": "engine", "title": "推理引擎", "status": "fail",
                      "detail": exe or "未配置引擎目录",
                      "hint": "在「引擎」页安装或指向 basalt-v*-windows-x64 目录"})

    # 2 Python（引擎的 .venv）
    py = ""
    for cand in ("venv/Scripts/python.exe", ".venv/Scripts/python.exe"):
        p = os.path.join(engine_dir, cand) if engine_dir else ""
        if p and os.path.isfile(p):
            py = p
            break
    if not py:
        code2, out2 = _run(["python", "--version"], timeout=5)
        py = "python" if code2 == 0 else ""
    if py:
        items.append({"key": "python", "title": "引擎依赖 · Python", "status": "ok",
                      "detail": py, "hint": ""})
    else:
        items.append({"key": "python", "title": "引擎依赖 · Python", "status": "fail",
                      "detail": "找不到可用的 Python", "hint": "安装 Python 3.12+ 并装好引擎依赖"})

    # 3 显卡
    if gpus:
        g = gpus[0]
        ok = True
        items.append({"key": "gpu", "title": "显卡", "status": "ok" if ok else "warn",
                      "detail": "%s · 显存 %d MiB · 驱动 %s" % (g["name"], g["total_mib"], g["driver"]),
                      "hint": ""})
    else:
        items.append({"key": "gpu", "title": "显卡", "status": "fail",
                      "detail": "nvidia-smi 不可用或没有 NVIDIA 显卡", "hint": ""})

    # 4 显存 / 内存与模型体积
    vram_total = sum(x["total_mib"] for x in gpus) * 1024 * 1024
    vram_used = sum(x["used_mib"] for x in gpus) * 1024 * 1024
    vram_free = max(vram_total - vram_used, 0)
    # 判据：能不能跑看内存（KV + 运行时），跑多快才看显存驻留 —— 显存小只降速，
    # 不构成「不能跑」（8 GiB 显存跑 32 GB 模型实测可用）。所以这里用 plan() 的结论，
    # 而不是拿模型文件大小和 显存+内存 硬比。
    if model_path and os.path.isfile(model_path):
        try:
            pl = plan(model_path, {"ctx": int(settings.get("max_context") or 262144),
                                   "kv": str(settings.get("kv") or "int8")})
            if pl.get("ok"):
                vd = pl.get("verdict") or {}
                lvl = vd.get("level") or "ok"
                st = "ok" if lvl == "ok" else ("warn" if lvl == "warn" else "fail")
                items.append({"key": "memory", "title": "显存 + 内存", "status": st,
                              "detail": vd.get("message") or "", "hint": "  ".join(vd.get("tips") or [])})
            else:
                items.append({"key": "memory", "title": "显存 + 内存", "status": "info",
                              "detail": "显存空闲 %.1f GiB · 内存可用 %.1f GiB"
                                        % (vram_free / GiB, ram_avail / GiB), "hint": ""})
        except Exception:
            items.append({"key": "memory", "title": "显存 + 内存", "status": "info",
                          "detail": "显存空闲 %.1f GiB · 内存可用 %.1f GiB"
                                    % (vram_free / GiB, ram_avail / GiB), "hint": ""})
    else:
        items.append({"key": "memory", "title": "显存 + 内存", "status": "info",
                      "detail": "显存空闲 %.1f GiB · 内存可用 %.1f GiB" % (vram_free / GiB, ram_avail / GiB),
                      "hint": ""})

    # 5 端口
    port = int(settings.get("port") or 8080)
    if _port_free(port):
        items.append({"key": "port", "title": "服务端口", "status": "ok",
                      "detail": "%d 空闲" % port, "hint": ""})
    else:
        h = _http_json("http://127.0.0.1:%d/health" % port)
        if str(h.get("service") or "").lower() == "basalt":
            items.append({"key": "port", "title": "服务端口", "status": "ok",
                          "detail": "%d 由 Basalt 占用（%s）" % (port, h.get("model") or "–"),
                          "hint": ""})
        else:
            items.append({"key": "port", "title": "服务端口", "status": "fail",
                          "detail": "%d 被别的程序占用" % port, "hint": "在启动参数里换一个端口"})

    good = sum(1 for i in items if i["status"] == "ok")
    return {"items": items, "summary": {"ok": good, "total": len(items)},
            "machine": {"ram_total": ram_total, "ram_avail": ram_avail, "gpus": gpus}}


# ---------------------------------------------------------------- 省钱统计（本地定价）
# 价格表存在数据目录的 basalt-prices.json（见上方 data_dir()），单位：元 / 百万 token，
# 数值取自各官方定价页快照（2026-12 查证）。模型名做大小写无关的子串匹配，
# 匹配不到时回退到 default 档（deepseek-flash）。
DEFAULT_PRICES = {
    "_note": "元/百万 token，2026-12 官方定价快照；可在省钱统计里改",
    "default": {"in": 1.0, "out": 4.0, "cache_hit": 0.02},
    "models": {
        "deepseek-flash": {"in": 1.0, "out": 4.0, "cache_hit": 0.02},
        "deepseek-v4-pro": {"in": 4.5, "out": 13.5, "cache_hit": 0.15},
        "deepseek-v4-flash": {"in": 0.22, "out": 0.66, "cache_hit": 0.007},
        "claude-sonnet": {"in": 21.0, "out": 105.0, "cache_hit": 2.1},
        "claude-opus": {"in": 105.0, "out": 525.0, "cache_hit": 10.5},
        "gpt-5": {"in": 9.0, "out": 72.0, "cache_hit": 0.9},
        "glm-5": {"in": 0.5, "out": 2.0, "cache_hit": 0.1},
        "kimi-k2": {"in": 1.0, "out": 4.0, "cache_hit": 0.1},
        "minimax": {"in": 1.0, "out": 4.0, "cache_hit": 0.1},
    },
}


def prices_path():
    return str(data_dir() / "basalt-prices.json")


def load_prices(path=None):
    p = Path(path or prices_path())
    try:
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("models"), dict):
                return data
    except Exception:
        pass
    return json.loads(json.dumps(DEFAULT_PRICES))


def save_prices(data, path=None):
    p = Path(path or prices_path())
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def price_for(model, prices=None):
    """按模型名找单价（子串匹配，长名优先），找不到用 default。"""
    px = prices or load_prices()
    name = (model or "").lower()
    models = px.get("models") or {}
    best = None
    for key, val in models.items():
        if key.lower() in name and isinstance(val, dict):
            if best is None or len(key) > len(best[0]):
                best = (key, val)
    if best is None:
        return dict(px.get("default") or {"in": 1.0, "out": 4.0, "cache_hit": 0.02})
    return best[1]


def _usage_nums(u):
    return (int(u.get("prompt_tokens") or u.get("input_tokens") or 0),
            int(u.get("completion_tokens") or u.get("output_tokens") or 0))


def request_cost(row, prices=None):
    """单条请求的「若走官方 API 要花多少钱」（元）。"""
    u = row.get("usage") or {}
    pin, pout = _usage_nums(u)
    hit = int((u.get("prompt_tokens_details") or {}).get("cached_tokens")
              or row.get("reused") or 0)
    hit = max(0, min(hit, pin))
    miss = pin - hit
    px = price_for(row.get("model") or "", prices)
    return (miss * px.get("in", 0) + hit * px.get("cache_hit", 0)
            + pout * px.get("out", 0)) / 1e6


def usage_daily_path():
    """按日用量历史的本地文件（跨重启保留「昨天/前天用了多少」）。"""
    return str(data_dir() / "basalt-usage-daily.json")


def _req_day(ts):
    """时间戳 → 本地自然日 'YYYY-MM-DD'；非法时间戳返回 None。"""
    try:
        return time.strftime("%Y-%m-%d", time.localtime(float(ts)))
    except Exception:
        return None


def _usage_agg(rows, px):
    """把请求记录按本地自然日聚合（日期 → {day, money, tokens, reqs}）。

    started_at 是 epoch 秒（/api/monitor 的记录）；老格式可能给 time。
    没有 started_at 的记录直接跳过，不能默默塞进今天。"""
    by = {}
    for r in (rows or []):
        if not isinstance(r, dict):
            continue
        ts = r.get("started_at")
        if ts is None:
            ts = r.get("time")
        d = _req_day(ts) if ts else None
        if not d:
            continue
        b = by.setdefault(d, {"day": d, "money": 0.0, "tokens": 0, "reqs": 0})
        b["money"] += request_cost(r, px)
        u = r.get("usage") or {}
        pin, pout = _usage_nums(u)
        b["tokens"] += pin + pout
        b["reqs"] += 1
    return by


def usage_daily_load(path=None):
    """读本地按日历史（{day: {day, money, tokens, reqs}}）；文件不存在/坏了返回 {}。"""
    p = Path(path or usage_daily_path())
    try:
        if not p.is_file():
            return {}
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("days"), dict):
        raw = raw["days"]
    out = {}
    for d, v in raw.items():
        if not isinstance(v, dict):
            continue
        try:
            out[str(d)] = {"day": str(v.get("day") or d),
                           "money": float(v.get("money") or 0.0),
                           "tokens": int(v.get("tokens") or 0),
                           "reqs": int(v.get("reqs") or 0)}
        except Exception:
            continue
    return out


def usage_daily_save(by, path=None):
    """写本地按日历史（只保留最近 60 天，避免文件无限长）；失败静默返回 False。"""
    p = Path(path or usage_daily_path())
    try:
        keep = dict(sorted(by.items(), key=lambda kv: kv[0])[-60:])
        tmp = str(p) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"days": keep}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def usage_daily_merge(rows, prices=None, path=None, persist=True):
    """当前内存记录聚合结果 与 本地历史 合并后落盘（按「最大」合并）。

    为什么用 max 而不是累加：monitor 的 100 条/模型 内存队列会随新请求滚出
    旧记录，同一自然日的聚合值只会「变少」。max(历史, 当前) 保证今天只会越
    记越全；历史日期保留（哪怕引擎重启后 monitor 已经把它清空了）。
    返回合并后的 {day: agg}。"""
    px = prices if prices is not None else load_prices()
    hist = usage_daily_load(path)
    cur = _usage_agg(rows, px)
    changed = False
    for d, v in cur.items():
        old = hist.get(d)
        if old is None:
            hist[d] = dict(v)
            changed = True
        else:
            merged = {"day": d,
                      "money": max(float(old.get("money") or 0), float(v.get("money") or 0)),
                      "tokens": max(int(old.get("tokens") or 0), int(v.get("tokens") or 0)),
                      "reqs": max(int(old.get("reqs") or 0), int(v.get("reqs") or 0))}
            if merged != old:
                hist[d] = merged
                changed = True
    if persist and changed:
        usage_daily_save(hist, path)
    return hist


def savings_daily(rows, prices=None, days=7, history=None, hist_path=None):
    """按自然日聚合：每天省多少、多少 token、多少请求。返回 dict。

    history 非空时（{day: agg}，来自 usage_daily_merge / usage_daily_load）：
    把本地历史并进按日结果，并标记 missing_history=False；否则（没有历史、
    只有内存里那 100 条/模型）只算内存记录，并在结果里标记
    in_memory_days=有记录的天数，供界面说明「不是 0，是引擎没保存」。"""
    px = prices if prices is not None else load_prices()
    today = time.strftime("%Y-%m-%d")
    cur = _usage_agg(rows, px)
    hist = dict(history or {})
    # 历史与当前内存记录按「最大」合并（见 usage_daily_merge 注释）
    by = {}
    for d, v in hist.items():
        if isinstance(v, dict):
            by[d] = {"day": d, "money": float(v.get("money") or 0.0),
                     "tokens": int(v.get("tokens") or 0), "reqs": int(v.get("reqs") or 0)}
    for d, v in cur.items():
        old = by.get(d)
        if old is None:
            by[d] = dict(v)
        else:
            old["money"] = max(old["money"], float(v.get("money") or 0))
            old["tokens"] = max(old["tokens"], int(v.get("tokens") or 0))
            old["reqs"] = max(old["reqs"], int(v.get("reqs") or 0))
    have = dict(by)
    out = sorted(have.values(), key=lambda x: x["day"])
    # 补齐最近 days 天（含今天），保证图表有连续刻度
    t = time.time()
    for i in range(days - 1, -1, -1):
        d = time.strftime("%Y-%m-%d", time.localtime(t - i * 86400))
        if d not in have:
            out.append({"day": d, "money": 0.0, "tokens": 0, "reqs": 0})
    out.sort(key=lambda x: x["day"])
    days_map = {x["day"]: x for x in out}
    return {"today": days_map.get(today, {"day": today, "money": 0.0, "tokens": 0, "reqs": 0}),
            "total_money": sum(x["money"] for x in out),
            "days": out[-days:] if days else out,
            "in_memory_days": len(cur)}
