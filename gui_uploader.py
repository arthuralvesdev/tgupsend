#!/usr/bin/env python3
"""
Telegram Media Uploader (tgupsend) — Desktop GUI Entrypoint
===========================================================
Launches the native cross-platform PySide6 graphical interface.
"""

import os
import sys

# Auto-reexec inside local virtualenv if running outside one and dependencies are missing
if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
    repo_dir = os.path.dirname(os.path.abspath(__file__))
    venv_python = os.path.join(repo_dir, ".venv", "bin", "python")
    if os.path.isfile(venv_python) and os.access(venv_python, os.X_OK):
        try:
            import PySide6   # noqa: F401
            import telethon  # noqa: F401
        except ImportError:
            os.execv(venv_python, [venv_python] + sys.argv)
from tgupsend.gui.app import run_gui


def main():
    if "--help" in sys.argv or "-h" in sys.argv:
        print("Telegram Media Uploader (tgupsend)")
        print("Usage:")
        print("  tgupsend [CONFIG_PATH]          Launch desktop GUI (default)")
        print("  tgupsend --cli [CONFIG_PATH]    Run in headless CLI monitoring mode")
        print("  tgupsend --minimized            Start directly minimized into system tray")
        print("  tgupsend --help                 Show this help message")
        sys.exit(0)

    if "--cli" in sys.argv:
        from telegram_uploader import main as cli_main
        cli_main()
    else:
        config_file = "config.json"
        for arg in sys.argv[1:]:
            if not arg.startswith("--"):
                config_file = arg
                break
        start_min = True if ("--minimized" in sys.argv or "-m" in sys.argv) else None
        sys.exit(run_gui(config_path=config_file, start_minimized=start_min))


if __name__ == "__main__":
    main()
