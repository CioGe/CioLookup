# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：单文件、免安装、双击即用。

用法（在项目根目录）：
    python -m PyInstaller --noconfirm --clean build/CioLookup.spec
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH 由 PyInstaller 注入)
ICON = ROOT / "assets" / "logo.ico"

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "index.html"), "."),
        (str(ROOT / "web"), "web"),
        (str(ROOT / "assets"), "assets"),
        (str(ROOT / "samples"), "samples"),
    ],
    hiddenimports=[
        "xlrd",
        "webview",
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "openpyxl",  # xlsx 已改为纯标准库实现；显式排除，避免把 numpy 一起拖进来
        "numpy",
        "pandas",
        "matplotlib",
        "scipy",
        "PIL",
        "pytest",
        "setuptools",
        "pip",
        "test",
        "tests",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CioLookup",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # 无黑框；如需排查启动问题改 True
    disable_windowed_traceback=False,
    icon=str(ICON) if ICON.exists() and sys.platform == "win32" else None,
)
