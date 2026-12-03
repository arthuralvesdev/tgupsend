"""Serial controller for desktop engine and database operations."""

from __future__ import annotations

import os
import logging
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from tgupsend.core.config import close_logging, setup_logging
from tgupsend.core.db import (
    InstallationLock, SentFilesDB, destination_key, read_queue_page, read_queue_timing,
)
from tgupsend.core.engine import UploaderEngine
from tgupsend.core.events import EventEmitter
from tgupsend.gui.signals import EngineSignals, QtEventBridge
from tgupsend.gui.health import collect_health
from tgupsend.gui.history import read_history_page

logger = logging.getLogger("TelegramUploader")


class EngineWorker(QObject):
    """Submit controls on the GUI thread; run them serially off that thread."""

    lifecycle_finished = Signal(str, bool, bool)  # command, running, paused
    shutdown_finished = Signal()
    view_reset = Signal()
    job_control_finished = Signal(object, str, bool)  # id, action, applied
    history_updated = Signal(int, list, int, int, int, str)
    queue_page_ready = Signal(int, list, int, dict, str)
    batch_retry_finished = Signal(int, int, str)
    health_ready = Signal(dict)
    logs_ready = Signal()

    def __init__(self, cfg: dict[str, Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.cfg = dict(cfg)
        self.emitter = EventEmitter()
        self.signals = EngineSignals(self)
        self._logs: deque[tuple[str, str, float]] = deque(maxlen=1000)
        self._log_lock = Lock()
        self.bridge = QtEventBridge(self.emitter, self.signals, log_sink=self._buffer_log)
        setup_logging(cfg.get("log_file", "uploader.log"), emitter=self.emitter, config=cfg)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tgupsend-desktop")
        self._diagnostics = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tgupsend-health")
        self._closed = False
        self._engine: Optional[UploaderEngine] = None

    def _submit(self, fn: Callable, *args: Any) -> None:
        if not self._closed:
            self._executor.submit(fn, *args)

    def _buffer_log(self, level: str, message: str, created: float) -> None:
        with self._log_lock:
            notify = not self._logs
            self._logs.append((level, message[:4000], created))
        if notify:
            self.logs_ready.emit()

    def drain_logs(self) -> list[tuple[str, str, float]]:
        with self._log_lock:
            entries = list(self._logs)
            self._logs.clear()
        return entries

    def _run_lifecycle(self, command: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception:
            logger.exception("Desktop could not %s the engine", command)
        finally:
            running = self._engine is not None and self._engine.is_running()
            paused = running and self._engine.is_paused()
            self.lifecycle_finished.emit(command, running, paused)

    def start(self) -> None:
        self._submit(self._run_lifecycle, "start", self._start)

    def _start(self) -> None:
        self.view_reset.emit()
        if self._engine is None:
            self._engine = UploaderEngine(self.cfg, emitter=self.emitter)
        self._engine.start()

    def stop(self) -> None:
        self._submit(self._run_lifecycle, "stop", self._stop)

    def _stop(self) -> None:
        if self._engine is not None:
            self._engine.stop()

    def set_paused(self, paused: bool) -> None:
        def update() -> None:
            if self._engine is not None and self._engine.is_running():
                if paused:
                    self._engine.pause()
                else:
                    self._engine.resume()

        self._submit(self._run_lifecycle, "pause" if paused else "resume", update)

    def reload_config(self, cfg: dict[str, Any]) -> None:
        self._submit(self._run_lifecycle, "reload", lambda: self._reload(dict(cfg)))

    def _reload(self, cfg: dict[str, Any]) -> None:
        was_running = self._engine is not None and self._engine.is_running()
        was_paused = was_running and self._engine.is_paused()
        self._stop()
        self._engine = None
        self.cfg = cfg
        setup_logging(cfg.get("log_file", "uploader.log"), emitter=self.emitter, config=cfg)
        if not was_running:
            self.view_reset.emit()
        # The GUI requests views after the lifecycle result, using the new profile.
        if was_running:
            self._start()
            if was_paused:
                self._engine.pause()

    def control_job(self, job_id: str, action: str, message_id: Optional[int] = None) -> None:
        self._submit(self._control_job, job_id, action, message_id)

    def _control_job(self, job_id: str, action: str, message_id: Optional[int]) -> None:
        applied = False
        try:
            if self._engine is not None:
                if action == "retry":
                    applied = self._engine.retry_job(job_id)
                elif action in ("pause", "resume"):
                    applied = self._engine.set_job_paused(job_id, action == "pause")
                elif action == "cancel":
                    applied = self._engine.cancel_job(job_id)
                elif action == "reconcile":
                    applied = self._engine.request_reconciliation(job_id, message_id)
        except Exception:
            logger.exception("Desktop could not %s job %s", action, job_id)
        finally:
            self.job_control_finished.emit(job_id, action, applied)

    def refresh_queue(self, token: int, offset: int, text: str, folder: str, state: str) -> None:
        self._submit(self._read_queue, token, offset, text, folder, state)

    def _read_queue(self, token, offset, text, folder, state) -> None:
        try:
            records, total, counts = read_queue_page(
                self.cfg["db_file"], destination_key(self.cfg), offset, text, folder, state,
            )
            rows = [
                dict(id=job.id, path=job.path, state=job.state, attempts=job.attempts,
                     size_bytes=job.size, error=job.error, next_attempt=job.next_attempt)
                for job in records
            ]
            self.queue_page_ready.emit(token, rows, total, counts, "")
        except Exception:
            logger.exception("Desktop could not read the queue page")
            self.queue_page_ready.emit(token, [], 0, {}, "Could not read the queue. See Live Logs.")

    def retry_selected(self, job_ids: tuple[str, ...]) -> None:
        self._submit(self._retry_selected, job_ids)

    def _retry_selected(self, job_ids: tuple[str, ...]) -> None:
        try:
            if self._engine is not None and self._engine.is_running():
                applied = self._engine.retry_failed_batch(job_ids)
            else:
                path = self.cfg["db_file"]
                if not os.path.isfile(path):
                    applied = ()
                else:
                    with InstallationLock(path, self.cfg["telegram_session_name"]):
                        applied = SentFilesDB(path).retry_failed_batch(destination_key(self.cfg), job_ids)
            self.batch_retry_finished.emit(len(applied), len(job_ids), "")
        except Exception:
            logger.exception("Desktop could not retry selected jobs")
            self.batch_retry_finished.emit(0, len(job_ids), "Could not retry jobs. Check profile ownership and Live Logs.")

    def refresh_history(self, token: int, offset: int, text: str, folder: str, start: str, end: str) -> None:
        self._submit(self._read_history, token, offset, text, folder, start, end)

    def clear_history(self, token: int, offset: int, text: str, folder: str, start: str, end: str) -> None:
        self._submit(self._read_history, token, offset, text, folder, start, end, True)

    def _read_history(self, token, offset, text, folder, start, end, clear=False) -> None:
        path = self.cfg["db_file"]
        try:
            if clear and os.path.isfile(path):
                if self._engine is not None and self._engine.is_running():
                    raise RuntimeError("Stop monitoring before clearing history")
                with InstallationLock(path, self.cfg["telegram_session_name"]):
                    SentFilesDB(path).clear()
            records, total, count = read_history_page(path, self.cfg, offset, text, folder, start, end)
            self.history_updated.emit(token, records, total, count, offset, "")
        except Exception:
            logger.exception("Desktop could not update sent history")
            self.history_updated.emit(token, [], 0, -1, offset, "Could not read or update history. See Live Logs.")

    def refresh_health(self, live: dict) -> None:
        if not self._closed:
            self._diagnostics.submit(self._read_health, dict(self.cfg), live)

    def _read_health(self, cfg: dict, live: dict) -> None:
        try:
            live["flood_until"], live["next_due"] = read_queue_timing(cfg["db_file"], destination_key(cfg))
        except Exception:
            logger.exception("Desktop could not read queue timing")
        try:
            self.health_ready.emit(collect_health(cfg, live))
        except Exception:
            logger.exception("Desktop could not collect health diagnostics")
            self.health_ready.emit({})

    def shutdown(self, *, wait: bool = False) -> None:
        """Stop asynchronously; wait only after the Qt loop has exited."""
        if not self._closed:
            self._closed = True
            self._executor.submit(self._shutdown)
        self._executor.shutdown(wait=wait)
        self._diagnostics.shutdown(wait=wait, cancel_futures=True)

    def _shutdown(self) -> None:
        try:
            self._stop()
        except Exception:
            logger.exception("Desktop could not stop the engine during shutdown")
        finally:
            close_logging(emitter=self.emitter)
            self.emitter.clear()
            self.shutdown_finished.emit()
