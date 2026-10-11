#!/usr/bin/env python3
"""
Telegram Media Uploader (tgupsend) — Desktop GUI Entrypoint
===========================================================
Launches the native cross-platform PySide6 graphical interface.
"""

import sys
from tgupsend.gui.app import run_gui


def main():
    config_file = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    sys.exit(run_gui(config_path=config_file))


if __name__ == "__main__":
    main()
