#!/usr/bin/env python3
"""
Telegram Media Uploader v3.3 (CLI Entrypoint)
==============================================
Monitors a folder and uploads media files to Telegram via MTProto.
This CLI runner wraps the modular tgupsend.core engine.
"""

import os
import signal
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
from tgupsend.core.config import ConfigError, redact_log_text, resolve_config_path, resolve_profile_paths
from tgupsend.core.db import InstallationBusyError

_CLI_FLAGS = frozenset({"--cli", "--help", "-h", "--version"})


def _parse_cli_args(argv):
    config_arg = None
    for arg in argv:
        if arg.startswith("-"):
            if arg not in _CLI_FLAGS:
                print(f"Error: unknown option '{arg}'", file=sys.stderr)
                sys.exit(2)
            if arg == "--version":
                print(__version__)
                sys.exit(0)
            if arg in ("--help", "-h"):
                print("Telegram Media Uploader (tgupsend) — CLI")
                print("Usage: telegram_uploader.py [CONFIG_PATH]")
                sys.exit(0)
        elif config_arg is None:
            config_arg = arg
    return resolve_config_path(config_arg)


def main():
    config_file = _parse_cli_args(sys.argv[1:])

    existed = os.path.isfile(config_file)
    try:
        cfg = resolve_profile_paths(config_file, load_config(config_file))
    except (ConfigError, OSError) as exc:
        print(f"tgupsend could not start: {redact_log_text(str(exc))}", file=sys.stderr)
        sys.exit(1)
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
    wait = Event()
    previous_sigterm = None
    has_sigterm = hasattr(signal, "SIGTERM")
    if has_sigterm:
        def _handle_sigterm(_signum, _frame):
            wait.set()

        previous_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        engine.start()
        logger.info("Monitoring active. Press Ctrl+C to exit.")
        while not wait.is_set() and engine.is_running():
            wait.wait(0.5)
        if wait.is_set():
            logger.info("Shutting down...")
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except InstallationBusyError:
        logger.error("This database or Telegram session is already in use.")
        sys.exit(1)
    finally:
        if has_sigterm and previous_sigterm is not None:
            signal.signal(signal.SIGTERM, previous_sigterm)
        engine.stop()


if __name__ == "__main__":
    main()
