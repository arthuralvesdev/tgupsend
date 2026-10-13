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
if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
    repo_dir = os.path.dirname(os.path.abspath(__file__))
    venv_python = os.path.join(repo_dir, ".venv", "bin", "python")
    if os.path.isfile(venv_python) and os.access(venv_python, os.X_OK):
        try:
            import telethon  # noqa: F401
            import watchdog  # noqa: F401
        except ImportError:
            os.execv(venv_python, [venv_python] + sys.argv)
import time
import logging
from threading import Thread

from watchdog.observers import Observer

from tgupsend.core import (
    load_config,
    validate_config,
    setup_logging,
    get_watch_folders,
    MediaUploader,
    FolderTracker,
    FolderEventHandler,
    is_ignored_path,
)
from tgupsend.core.engine import run_initial_scan


logger = setup_logging("uploader.log")


def main():
    logger.info("=" * 60)
    logger.info("  Telegram Media Uploader v3.3")
    logger.info("=" * 60)

    config_file = "config.json"
    for arg in sys.argv[1:]:
        if not arg.startswith("--"):
            config_file = arg
            break

    if not os.path.exists(config_file):
        load_config(config_file, create_default_if_missing=True)
        logger.warning(f"'{config_file}' created. Please fill in credentials and run again.")
        sys.exit(0)

    cfg = load_config(config_file)
    errors = validate_config(cfg)
    if errors:
        for err in errors:
            logger.error(err)
        sys.exit(1)

    watch_folders = get_watch_folders(cfg)
    for folder in watch_folders:
        os.makedirs(folder, exist_ok=True)

    logger.info(f"Monitored folder(s): {', '.join(watch_folders)}")
    logger.info(f"Chat ID            : {cfg['chat_id']}")
    uploader = MediaUploader(cfg)

    if not uploader.bot.check_connection():
        logger.error("No Telegram connection.")
        sys.exit(1)

    n_sent = uploader.db.count()
    logger.info(f"Database: {n_sent} file(s) recorded. Upload resumes where it left off.")

    tracker = FolderTracker(
        uploader=uploader,
        watch_root=watch_folders,
        idle_secs=float(cfg.get("folder_idle_seconds", 0)),
        stable_secs=float(cfg.get("file_stable_seconds", 10)),
    )

    Thread(target=run_initial_scan, args=(uploader, watch_folders, tracker), daemon=True).start()

    handler = FolderEventHandler(tracker)
    observer = Observer()
    for folder in watch_folders:
        if os.path.isdir(folder):
            observer.schedule(handler, folder, recursive=True)
    observer.start()

    logger.info("Monitoring active. Press Ctrl+C to exit.")

    try:
        while True:
            tracker.tick()
            time.sleep(1)
            if not observer.is_alive():
                logger.warning("Observer stopped. Restarting...")
                try:
                    observer = Observer()
                    for folder in watch_folders:
                        if os.path.isdir(folder):
                            observer.schedule(handler, folder, recursive=True)
                    observer.start()
                except Exception as e:
                    logger.error(f"Failed to restart observer: {e}")
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        observer.stop()
        observer.join()
        uploader.bot.close()
        logger.info("Stopped.")


if __name__ == "__main__":
    main()
