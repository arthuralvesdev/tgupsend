#!/usr/bin/env python3
"""
Telegram Media Uploader (tgupsend) — Desktop GUI Entrypoint
===========================================================
Launches the native cross-platform PySide6 graphical interface.
"""

import os
import sys

# Auto-reexec inside local virtualenv if running outside one and dependencies are missing
if not getattr(sys, "frozen", False) and sys.prefix == getattr(sys, "base_prefix", sys.prefix):
    repo_dir = os.path.dirname(os.path.abspath(__file__))
    venv_path = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
    venv_python = os.path.join(repo_dir, ".venv", *venv_path)
    if os.path.isfile(venv_python) and os.access(venv_python, os.X_OK):
        try:
            import PySide6   # noqa: F401
            import telethon  # noqa: F401
        except ImportError:
            os.execv(venv_python, [venv_python] + sys.argv)


_GUI_FLAGS = frozenset({"--version", "--help", "-h", "--cli", "--minimized", "-m"})


def main():
    args = sys.argv[1:]
    for arg in args:
        if arg.startswith("-") and arg not in _GUI_FLAGS:
            print(f"Error: unknown option '{arg}'", file=sys.stderr)
            sys.exit(2)

    if "--version" in args:
        from tgupsend import __version__
        print(__version__)
        return
    if "--help" in args or "-h" in args:
        print("Telegram Media Uploader (tgupsend)")
        print("Usage:")
        print("  tgupsend [CONFIG_PATH]          Launch desktop GUI (default)")
        print("  tgupsend --cli [CONFIG_PATH]    Run in headless CLI monitoring mode")
        print("  tgupsend --minimized            Start directly minimized into system tray")
        print("  tgupsend --help                 Show this help message")
        sys.exit(0)

    if "--cli" in args:
        from telegram_uploader import main as cli_main
        cli_main()
    else:
        from tgupsend.gui.app import run_gui
        config_file = os.path.join(
            os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd(),
            "config.json",
        )
        for arg in args:
            if not arg.startswith("-"):
                config_file = arg
                break
        start_min = True if ("--minimized" in args or "-m" in args) else None
        sys.exit(run_gui(config_path=config_file, start_minimized=start_min))


if __name__ == "__main__":
    main()
