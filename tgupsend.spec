# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller specification for tgupsend.
Packages the cross-platform PySide6 GUI uploader into a standalone Windows executable.
"""

import sys
from pathlib import Path

block_cipher = None

assets_dir = Path("assets")
datas = [
    ("config.example.json", "."),
]

if assets_dir.exists():
    datas.append(("assets", "assets"))

hidden_imports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "telethon",
    "telethon.sync",
    "telethon.tl.types",
    "telethon.errors",
    "telethon.crypto",
    "cryptg",
    "watchdog",
    "watchdog.observers",
    "watchdog.events",
    "sqlite3",
    "hashlib",
    "tgupsend",
    "tgupsend.core",
    "tgupsend.gui",
]

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "numpy",
    "pandas",
    "pytest",
    "unittest",
    "test",
]

a = Analysis(
    ["gui_uploader.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="tgupsend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # Windowed GUI application (no CMD prompt window)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/icon.ico" if sys.platform.startswith("win") and Path("assets/icon.ico").exists() else None,
)
