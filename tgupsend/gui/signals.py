"""
PySide6 Signal bridge connecting core EventEmitter to Qt GUI threads.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from tgupsend.core.events import EventEmitter, EventType, Event


logger = logging.getLogger("TelegramUploader")


class EngineSignals(QObject):
    """Qt Signals mapped to all tgupsend core lifecycle events."""

    # Status & Log
    status_changed = Signal(str, dict)  # status, extra_info
    log_received = Signal(str, str, float)  # level, message, created_timestamp
    error_occurred = Signal(str)  # error_message

    # Scan events
    scan_started = Signal(str)  # watch_folder
    scan_finished = Signal(int, int, int)  # total, skipped, pending

    # Folder events
    folder_started = Signal(str, str, int, int)  # folder_path, name, pending, sent
    folder_finished = Signal(str, str)  # folder_path, name

    # Durable queue snapshots
    job_changed = Signal(dict)
    folder_status = Signal(dict)
    queue_status = Signal(dict)

    # File lifecycle
    file_detected = Signal(str, str)  # path, filename
    file_checking = Signal(str, str, int, float)  # path, filename, attempt, size_mb
    file_stable = Signal(str, str)  # path, filename
    file_skipped = Signal(str, str, str)  # path, filename, reason

    # Compression
    compression_started = Signal(str, str, float, float)  # path, filename, size_mb, target_mb
    compression_progress = Signal(str, str, int, str, str, str)  # path, filename, pct, speed, eta, bar
    compression_finished = Signal(str, str, str, float)  # path, filename, compressed_path, final_mb
    compression_encoder = Signal(str, str)  # path, encoder

    # Upload
    upload_started = Signal(str, str, str, object)  # path, filename, file_type, size_bytes
    upload_progress = Signal(str, str, object, object, float, int, str)  # path, filename, sent, total, speed_mb, pct, bar
    upload_finished = Signal(str, str, object)  # path, filename, size_bytes
    upload_failed = Signal(str, str)  # path, filename
    flood_wait = Signal(int)  # wait_seconds


class QtEventBridge:
    """
    Subscribes to the thread-safe core EventEmitter and relays
    each incoming event to the Qt Signals object.
    """

    def __init__(
        self,
        emitter: EventEmitter,
        signals: Optional[EngineSignals] = None,
        log_sink: Optional[Callable[[str, str, float], None]] = None,
    ):
        self.emitter = emitter
        self.signals = signals or EngineSignals()
        self._log_sink = log_sink or self.signals.log_received.emit
        self._subscribe_all()

    def _subscribe_all(self) -> None:
        self.emitter.subscribe(self._handle_event, None)

    def _handle_event(self, event: Event) -> None:
        t = event.type
        d = event.data

        try:
            if t == EventType.STATUS_CHANGED:
                self.signals.status_changed.emit(d.get("status", ""), d)
            elif t == EventType.LOG:
                self._log_sink(
                    d.get("level", "INFO"),
                    d.get("message", ""),
                    d.get("created", event.timestamp),
                )
            elif t == EventType.ERROR:
                self.signals.error_occurred.emit(d.get("message", "Unknown error"))
            elif t == EventType.SCAN_STARTED:
                self.signals.scan_started.emit(d.get("watch_folder", ""))
            elif t == EventType.SCAN_FINISHED:
                self.signals.scan_finished.emit(
                    d.get("total", 0),
                    d.get("skipped", 0),
                    d.get("pending", 0),
                )
            elif t == EventType.FOLDER_STARTED:
                self.signals.folder_started.emit(
                    d.get("folder", ""),
                    d.get("name", ""),
                    d.get("pending_count", 0),
                    d.get("already_sent_count", 0),
                )
            elif t == EventType.FOLDER_FINISHED:
                self.signals.folder_finished.emit(
                    d.get("folder", ""),
                    d.get("name", ""),
                )
            elif t == EventType.FILE_DETECTED:
                self.signals.file_detected.emit(d.get("path", ""), d.get("filename", ""))
            elif t == EventType.FILE_CHECKING:
                self.signals.file_checking.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("attempt", 1),
                    d.get("size_mb", 0.0),
                )
            elif t == EventType.FILE_STABLE:
                self.signals.file_stable.emit(d.get("path", ""), d.get("filename", ""))
            elif t == EventType.FILE_SKIPPED:
                self.signals.file_skipped.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("reason", ""),
                )
            elif t == EventType.COMPRESSION_STARTED:
                self.signals.compression_started.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("size_mb", 0.0),
                    d.get("target_mb", 0.0),
                )
                if d.get("encoder"):
                    self.signals.compression_encoder.emit(d.get("path", ""), d["encoder"])
            elif t == EventType.COMPRESSION_PROGRESS:
                self.signals.compression_progress.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("pct", 0),
                    d.get("speed", ""),
                    d.get("eta", ""),
                    d.get("bar", ""),
                )
                if d.get("encoder"):
                    self.signals.compression_encoder.emit(d.get("path", ""), d["encoder"])
            elif t == EventType.COMPRESSION_FINISHED:
                self.signals.compression_finished.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("compressed_path", ""),
                    d.get("final_mb", 0.0),
                )
            elif t == EventType.UPLOAD_STARTED:
                self.signals.upload_started.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("file_type", "file"),
                    d.get("size_bytes", 0),
                )
            elif t == EventType.UPLOAD_PROGRESS:
                self.signals.upload_progress.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("sent_bytes", 0),
                    d.get("total_bytes", 0),
                    d.get("speed_mb", 0.0),
                    d.get("pct", 0),
                    d.get("bar", ""),
                )
            elif t == EventType.UPLOAD_FINISHED:
                self.signals.upload_finished.emit(
                    d.get("path", ""),
                    d.get("filename", ""),
                    d.get("size_bytes", 0),
                )
            elif t == EventType.UPLOAD_FAILED:
                self.signals.upload_failed.emit(d.get("path", ""), d.get("filename", ""))
            elif t == EventType.FLOOD_WAIT:
                self.signals.flood_wait.emit(d.get("seconds", 0))
            elif t == EventType.JOB_CHANGED:
                self.signals.job_changed.emit(d)
            elif t == EventType.FOLDER_STATUS:
                self.signals.folder_status.emit(d)
            elif t == EventType.QUEUE_STATUS:
                self.signals.queue_status.emit(d)
        except Exception as e:
            logger.debug(f"QtEventBridge emit failed: {e}")
