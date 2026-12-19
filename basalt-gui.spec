# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：原生窗口版，无控制台。

Anaconda 环境下 tkinter 的运行时不在默认搜索路径，需显式打包：
  Library/bin/tcl86t.dll、tk86t.dll      -> 二进制
  Library/lib/tcl8.6、tk8.6（脚本库）      -> 数据，置于 _tcl_data / _tk_data

版本号来自 gui.py 的 APP_VERSION（**唯一来源**）。这里读出来生成 Windows
版本资源，exe 右键 → 属性 → 详细信息里就能看到版本，而不是一片空白。
"""

import os
import re
import sys

SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))


def read_version():
    """从 gui.py 里读 APP_VERSION。

    不 import gui（那会连带 import tkinter 并初始化窗口相关的环境），只用正则扫一行，
    这样打包机不需要装 tkinter 也能读到版本号。
    """
    path = os.path.join(SPEC_DIR, "gui.py")
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = re.match(r'^APP_VERSION\s*=\s*["\']([0-9][0-9A-Za-z.\-]*)["\']', line.strip())
            if m:
                return m.group(1)
    raise SystemExit("basalt-gui.spec: gui.py 里找不到 APP_VERSION")


VERSION = read_version()
# Windows 版本资源要求四段数字，不足补 0（例：1.2.3 → (1, 2, 3, 0)）。
# 版本号已改回语义化的 1.1.0 系列：1.0.9 之后就是 1.1.0，不再出现 1.1.10/1.1.11。
_parts = [int(p) for p in re.findall(r"\d+", VERSION)[:4]]
while len(_parts) < 4:
    _parts.append(0)
VERSION_TUPLE = tuple(_parts)

# 打包环境根目录：默认取当前解释器所在环境（conda / venv 都适用，sys.prefix 即环境根），
# 需要时用环境变量 BASALT_CONDA 手动指定，例如 D:\Program Files\Anaconda\envs\tcnatt
CONDA = os.environ.get("BASALT_CONDA") or sys.prefix
TCL_DLL = os.path.join(CONDA, "Library", "bin", "tcl86t.dll")
TK_DLL = os.path.join(CONDA, "Library", "bin", "tk86t.dll")
TCL_LIB = os.path.join(CONDA, "Library", "lib", "tcl8.6")
TK_LIB = os.path.join(CONDA, "Library", "lib", "tk8.6")
# ctypes（高分屏 DPI 感知要用）依赖 libffi，Anaconda 下同样不在默认搜索路径
FFI_DLLS = [os.path.join(CONDA, "Library", "bin", n) for n in ("ffi.dll", "ffi-7.dll", "ffi-8.dll")]

binaries = []
datas = []
for dll in [TCL_DLL, TK_DLL] + FFI_DLLS:
    if os.path.exists(dll):
        binaries.append((dll, "."))
for lib, dest in ((TCL_LIB, "_tcl_data"), (TK_LIB, "_tk_data")):
    if os.path.isdir(lib):
        datas.append((lib, dest))

ICO = os.path.join(SPEC_DIR, "basalt.ico")
if os.path.exists(ICO):
    datas.append((ICO, "."))

# Windows 版本资源（PyInstaller 的 EXE(version=...) 需要一个 VSVersionInfo 文本文件）
version_file = os.path.join(SPEC_DIR, "_version_info.txt")
with open(version_file, "w", encoding="utf-8") as _f:
    _f.write(
        "# 由 basalt-gui.spec 自动生成，请勿手改；改版本号请改 gui.py 的 APP_VERSION\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        "    filevers=%r,\n"
        "    prodvers=%r,\n"
        "    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable(\n"
        "        u'080404b0',\n"
        "        [StringStruct(u'FileDescription', u'Basalt 启动器'),\n"
        "         StringStruct(u'FileVersion', u'%s'),\n"
        "         StringStruct(u'InternalName', u'basalt-launcher'),\n"
        "         StringStruct(u'OriginalFilename', u'basalt-launcher.exe'),\n"
        "         StringStruct(u'ProductName', u'Basalt Launcher'),\n"
        "         StringStruct(u'ProductVersion', u'%s'),\n"
        "         StringStruct(u'LegalCopyright', u'MIT License')]\n"
        "      )\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct(u'Translation', [2052, 1200])])\n"
        "  ]\n"
        ")\n" % (VERSION_TUPLE, VERSION_TUPLE, VERSION, VERSION)
    )

a = Analysis(
    ['gui.py'],
    pathex=[SPEC_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=['tkinter', 'tkinter.ttk', 'tkinter.messagebox', 'tkinter.filedialog',
                   # 功能后端（占用预估 / 引擎版本 / 榜单 / 自检），纯标准库单文件
                   'toolkit',
                   # 单实例守卫（命名互斥量 + 唤回已有窗口）
                   'single_instance',
                   # 抗锯齿渲染层（圆角 / 圆环 / 圆点）依赖 Pillow；缺失时 gui.py 自动回退 Tk 原生画法
                   'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageTk'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'numpy', 'pandas', 'pytest', 'scipy', 'IPython'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='basalt-launcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICO if os.path.exists(ICO) else None,
    version=version_file,
)
