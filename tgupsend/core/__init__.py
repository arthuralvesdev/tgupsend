"""
Core engine modules for tgupsend.
"""

from tgupsend.core.events import EventEmitter, EventType, Event
from tgupsend.core.config import (
    DEFAULT_CONFIG,
    load_config,
    save_config,
    validate_config,
    setup_logging,
    get_watch_folders,
    get_ignored_folders,
)
from tgupsend.core.db import SentFilesDB
from tgupsend.core.readiness import FileReadinessChecker
from tgupsend.core.compressor import VideoCompressor, format_bar
from tgupsend.core.client import TelegramMTProtoBot, has_cryptg
from tgupsend.core.engine import (
    MediaUploader,
    FolderTracker,
    FolderEventHandler,
    UploaderEngine,
    is_ignored_path,
)

__all__ = [
    "EventEmitter",
    "EventType",
    "Event",
    "DEFAULT_CONFIG",
    "load_config",
    "save_config",
    "validate_config",
    "setup_logging",
    "get_watch_folders",
    "get_ignored_folders",
    "SentFilesDB",
    "FileReadinessChecker",
    "VideoCompressor",
    "format_bar",
    "TelegramMTProtoBot",
    "has_cryptg",
    "MediaUploader",
    "FolderTracker",
    "FolderEventHandler",
    "UploaderEngine",
    "is_ignored_path",
]
