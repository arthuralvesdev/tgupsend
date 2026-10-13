"""
Configuration management and logging setup for tgupsend.
"""

from __future__ import annotations

import os
import json
import logging
from typing import Dict, List, Any, Optional, Set

from tgupsend.core.events import EventEmitter, EventType


DEFAULT_CONFIG: Dict[str, Any] = {
    "bot_token": "YOUR_BOT_TOKEN_HERE",
    "chat_id": "YOUR_CHAT_ID_HERE",
    "telegram_api_id": "YOUR_API_ID",
    "telegram_api_hash": "YOUR_API_HASH",
    "telegram_session_name": "telegram_uploader",
    "watch_folder": "./monitorar",
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "upload_workers": 4,
    "enable_notifications": True,
    "ignored_folders": ["Screens"],
    "autostart_on_boot": False,
    "start_minimized": False,
}


def get_watch_folders(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """Returns a list of normalized absolute paths for all configured watch folders."""
    if not cfg:
        return [os.path.abspath("./monitorar")]
    folders: List[str] = []
    raw_multi = cfg.get("watch_folders")
    if raw_multi:
        if isinstance(raw_multi, (list, tuple, set)):
            folders = [os.path.abspath(str(p).strip()) for p in raw_multi if str(p).strip()]
        elif isinstance(raw_multi, str):
            folders = [os.path.abspath(p.strip()) for p in raw_multi.split(";") if p.strip()]
    if not folders:
        raw_single = cfg.get("watch_folder")
        if raw_single:
            if isinstance(raw_single, (list, tuple, set)):
                folders = [os.path.abspath(str(p).strip()) for p in raw_single if str(p).strip()]
            elif isinstance(raw_single, str):
                folders = [os.path.abspath(p.strip()) for p in raw_single.split(";") if p.strip()]
    return folders if folders else [os.path.abspath("./monitorar")]


def get_ignored_folders(cfg: Optional[Dict[str, Any]] = None) -> Set[str]:
    """Returns normalized lowercase set of ignored folder names from config."""
    if not cfg:
        return {"screens"}
    raw = cfg.get("ignored_folders", ["Screens"])
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        items = ["screens"]
    return {x.lower() for x in items} if items else {"screens"}

REQUIRED_CONFIG_KEYS = (
    "bot_token",
    "chat_id",
    "telegram_api_id",
    "telegram_api_hash",
    "watch_folder",
)


def validate_config(cfg: Dict[str, Any]) -> List[str]:
    """
    Validates configuration values.
    Returns a list of error descriptions (empty list means valid).
    """
    errors: List[str] = []
    for key in REQUIRED_CONFIG_KEYS:
        val = str(cfg.get(key, "")).strip()
        if not val or val.startswith("YOUR_") or val.startswith("SEU_"):
            errors.append(f"Required parameter not configured: '{key}'")

    if "telegram_api_id" in cfg:
        try:
            int(str(cfg["telegram_api_id"]).strip())
        except ValueError:
            errors.append("Parameter 'telegram_api_id' must be an integer.")

    return errors


def load_config(path: str = "config.json", create_default_if_missing: bool = True) -> Dict[str, Any]:
    """Loads JSON configuration from file, or creates default if missing."""
    if not os.path.exists(path):
        if create_default_if_missing:
            save_config(DEFAULT_CONFIG, path)
        return dict(DEFAULT_CONFIG)

    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    # Merge with defaults for any missing optional keys
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg)
    return merged


def save_config(cfg: Dict[str, Any], path: str = "config.json") -> None:
    """Saves configuration dict to JSON file formatted nicely."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)


class EventEmitterLogHandler(logging.Handler):
    """Bridges standard logging records into the EventEmitter."""

    def __init__(self, emitter: EventEmitter):
        super().__init__()
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.emitter.emit(
                EventType.LOG,
                level=record.levelname,
                message=msg,
                created=record.created,
            )
        except Exception:
            self.handleError(record)


def setup_logging(
    log_file: str = "uploader.log",
    emitter: Optional[EventEmitter] = None,
    level: int = logging.DEBUG,
) -> logging.Logger:
    """Configures root logger for tgupsend."""
    logger = logging.getLogger("TelegramUploader")
    logger.setLevel(level)

    # Avoid adding duplicate handlers if already configured
    if not logger.handlers:
        fmt = logging.Formatter(
            "[%(asctime)s] %(levelname)-8s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # Console handler
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        ch.setFormatter(fmt)
        logger.addHandler(ch)

        # File handler
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    if emitter is not None:
        # Check if emitter handler already attached
        has_emitter = any(isinstance(h, EventEmitterLogHandler) for h in logger.handlers)
        if not has_emitter:
            eh = EventEmitterLogHandler(emitter)
            eh.setLevel(logging.INFO)
            fmt = logging.Formatter(
                "[%(asctime)s] %(levelname)-8s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            eh.setFormatter(fmt)
            logger.addHandler(eh)

    return logger
