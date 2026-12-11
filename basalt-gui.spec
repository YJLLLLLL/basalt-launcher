# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：原生窗口版，无控制台。

Anaconda 环境下 tkinter 的运行时不在默认搜索路径，需显式打包：
  Library/bin/tcl86t.dll、tk86t.dll      -> 二进制
  Library/lib/tcl8.6、tk8.6（脚本库）      -> 数据，置于 _tcl_data / _tk_data
"""

import os
import sys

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

ICO = os.path.join(os.path.dirname(os.path.abspath(SPEC)), 'basalt.ico')
if os.path.exists(ICO):
    datas.append((ICO, "."))

a = Analysis(
    ['gui.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['tkinter', 'tkinter.ttk', 'tkinter.messagebox', 'tkinter.filedialog',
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
)
