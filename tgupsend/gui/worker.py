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
from tgupsend.core.db import InstallationLock, SentFilesDB
from tgupsend.core.engine import UploaderEngine
from tgupsend.core.events import EventEmitter
from tgupsend.gui.signals import EngineSignals, QtEventBridge

logger = logging.getLogger("TelegramUploader")


class EngineWorker(QObject):
    """Submit controls on the GUI thread; run them serially off that thread."""

    lifecycle_finished = Signal(str, bool, bool)  # command, running, paused
    shutdown_finished = Signal()
    view_reset = Signal()
    job_control_finished = Signal(object, str, bool)  # id, action, applied
    history_updated = Signal(list, int)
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
        self._read_history()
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
                elif action == "retry_unconfirmed":
                    applied = self._engine.retry_unconfirmed(job_id, message_id)
        except Exception:
            logger.exception("Desktop could not %s job %s", action, job_id)
        finally:
            self.job_control_finished.emit(job_id, action, applied)

    def recheck_sources(self, job_ids: list[str], *, as_document: bool = False) -> None:
        self._submit(self._recheck_sources, job_ids, as_document)

    def _recheck_sources(self, job_ids: list[str], as_document: bool) -> None:
        applied = False
        try:
            if self._engine is not None:
                applied = self._engine.recheck_sources(job_ids, as_document=as_document)
        except Exception:
            logger.exception("Desktop source recheck failed")
        finally:
            action = "document" if as_document else "recheck_sources"
            self.job_control_finished.emit(None, action, applied)

    def refresh_history(self) -> None:
        self._submit(self._read_history)

    def clear_history(self) -> None:
        self._submit(self._read_history, True)

    def _read_history(self, clear: bool = False) -> None:
        db_path = self.cfg.get("db_file", "sent_files.db")
        try:
            if self._engine is not None and self._engine.is_running():
                if clear:
                    raise RuntimeError("Stop monitoring before clearing history")
                db = self._engine.db
                self.history_updated.emit(db.list_recent(limit=100), db.count())
            elif not os.path.isfile(db_path):
                self.history_updated.emit([], 0)
            else:
                session = self.cfg.get("telegram_session_name", "telegram_uploader")
                with InstallationLock(db_path, session):
                    db = SentFilesDB(db_path)
                    if clear:
                        db.clear()
                    records, count = db.list_recent(limit=100), db.count()
                self.history_updated.emit(records, count)
        except Exception:
            logger.exception("Desktop could not update sent history")
            self.history_updated.emit([], -1)

    def shutdown(self, *, wait: bool = False) -> None:
        """Stop asynchronously; wait only after the Qt loop has exited."""
        if not self._closed:
            self._closed = True
            self._executor.submit(self._shutdown)
        self._executor.shutdown(wait=wait)

    def _shutdown(self) -> None:
        try:
            self._stop()
        except Exception:
            logger.exception("Desktop could not stop the engine during shutdown")
        finally:
            close_logging(emitter=self.emitter)
            self.emitter.clear()
            self.shutdown_finished.emit()
