# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-file build for the desktop and headless entrypoint."""

import sys
from pathlib import Path
from runpy import run_path

root = Path(SPECPATH)
assets = root / "assets"
windows = sys.platform == "win32"
version_info = None
if windows:
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    version = run_path(str(root / "tgupsend" / "__init__.py"))["__version__"]
    version_tuple = tuple(map(int, version.split("."))) + (0,)
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version_tuple, prodvers=version_tuple),
        kids=[
            StringFileInfo([
                StringTable("040904B0", [
                    StringStruct("FileDescription", "Telegram Media Uploader"),
                    StringStruct("FileVersion", version),
                    StringStruct("OriginalFilename", "tgupsend.exe"),
                    StringStruct("ProductName", "tgupsend"),
                    StringStruct("ProductVersion", version),
                ]),
            ]),
            VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
        ],
    )

# Only public, tracked assets. Live configs, sessions, queue files and FFmpeg are external.
a = Analysis(
    [str(root / "gui_uploader.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "config.example.json"), "."),
        (str(assets / "icon.png"), "assets"),
    ],
    # Telethon loads the optional native acceleration module at runtime.
    hiddenimports=["cryptg"],
    excludes=["tkinter", "matplotlib", "scipy", "numpy", "pandas", "pytest", "unittest", "test"],
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="tgupsend",
    upx=False,
    console=not windows,
    icon=str(assets / "icon.ico") if windows else None,
    version=version_info,
)
