#!/usr/bin/env python3
"""
Telegram Media Uploader v3.3 (CLI Entrypoint)
==============================================
Monitors a folder and uploads media files to Telegram via MTProto.
This CLI runner wraps the modular tgupsend.core engine.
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
            import telethon  # noqa: F401
            import watchdog  # noqa: F401
        except ImportError:
            os.execv(venv_python, [venv_python] + sys.argv)
from threading import Event

from tgupsend import __version__
from tgupsend.core import UploaderEngine, load_config, setup_logging, validate_config
from tgupsend.core.config import resolve_config_path, resolve_profile_paths
from tgupsend.core.db import InstallationBusyError



def main():
    config_file = resolve_config_path()
    for arg in sys.argv[1:]:
        if not arg.startswith("--"):
            config_file = resolve_config_path(arg)
            break

    existed = os.path.isfile(config_file)
    cfg = resolve_profile_paths(config_file, load_config(config_file))
    logger = setup_logging(cfg["log_file"], config=cfg)
    logger.info("Telegram Media Uploader %s", __version__)
    if not existed:
        logger.warning("Configuration created. Set the credentials and restart.")
        return
    errors = validate_config(cfg)
    if errors:
        for error in errors:
            logger.error("%s", error)
        sys.exit(1)

    engine = UploaderEngine(cfg)
    try:
        engine.start()
        logger.info("Monitoring active. Press Ctrl+C to exit.")
        wait = Event()
        while engine.is_running():
            wait.wait(0.5)
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except InstallationBusyError:
        logger.error("This database or Telegram session is already in use.")
        sys.exit(1)
    finally:
        engine.stop()


if __name__ == "__main__":
    main()
