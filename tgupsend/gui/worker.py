"""Serial controller for desktop engine and database operations."""

from __future__ import annotations

import os
import logging
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from tgupsend.core.config import (
    PathExclusions, close_logging, get_ignored_folders, get_watch_folders, read_operation_logs, setup_logging,
)
from tgupsend.core.db import (
    InstallationLock, SentFilesDB, destination_key, read_queue_page, read_queue_timing,
    read_recovery_history, read_recovery_page,
)
from tgupsend.core.engine import SUPPORTED, UploaderEngine, is_ignored_path
from tgupsend.core.events import EventEmitter
from tgupsend.core.i18n import tr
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
    folder_control_finished = Signal(str, str, bool)  # folder, action, applied
    rescan_report = Signal(dict)
    rescan_finished = Signal(bool, int, str)  # live_running, removed_count, error
    upload_order_finished = Signal(str, bool)
    history_updated = Signal(int, list, int, int, int, str)
    queue_page_ready = Signal(int, list, int, dict, str)
    batch_retry_finished = Signal(int, int, str)
    recovery_page_ready = Signal(int, list, dict, int, str)
    recovery_detail_ready = Signal(int, list, list)
    recovery_finished = Signal(int, int, str)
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

    def set_upload_order(self, mode: str) -> None:
        self._submit(self._set_upload_order, mode)

    def _set_upload_order(self, mode: str) -> None:
        applied = False
        try:
            if self._engine is None or self._engine.set_upload_order(mode):
                self.cfg["upload_order"] = mode
                applied = True
        except Exception:
            logger.exception("Desktop could not change the upload order")
        finally:
            self.upload_order_finished.emit(mode, applied)

    def control_folder(self, folder: str, action: str) -> None:
        self._submit(self._control_folder, folder, action)

    def rescan_folders(self) -> None:
        self._submit(self._rescan_folders)

    def _rescan_folders(self) -> None:
        try:
            if self._engine is not None and self._engine.is_running():
                self._engine.rescan_folders()
                self.rescan_finished.emit(True, 0, "")
                return
            path = self.cfg["db_file"]
            dest = destination_key(self.cfg)
            watch_folders = [os.path.abspath(root) for root in get_watch_folders(self.cfg)]
            removed = 0
            db: Optional[SentFilesDB] = None
            if os.path.isfile(path):
                with InstallationLock(path, self.cfg["telegram_session_name"]):
                    db = SentFilesDB(path)
                    cancelled, _ = db.prune_missing(dest, watch_folders)
                    removed = len(cancelled)
                    for job_id in cancelled:
                        db.delete_job_upload_checkpoints(job_id)
            report = self._scan_stopped_folders(watch_folders, db, dest)
            report["removed"] = removed
            self.rescan_report.emit(report)
            self.rescan_finished.emit(False, removed, "")
        except Exception:
            logger.exception("Desktop could not recheck folders")
            self.rescan_finished.emit(False, 0, tr("worker.rescan_error"))

    def _scan_stopped_folders(
        self,
        watch_folders: list[str],
        db: Optional[SentFilesDB],
        dest: str,
    ) -> dict[str, Any]:
        ignored = get_ignored_folders(self.cfg)
        excluded = PathExclusions(self.cfg.get("excluded_paths"))
        root_keys = {os.path.normcase(root) for root in watch_folders}
        discovered: dict[str, dict[str, Any]] = {
            os.path.normcase(root): {"folder": root, "status": "watch_root", "counts": {}}
            for root in watch_folders
        }
        total_files = 0
        new_files = 0
        for root in watch_folders:
            if not os.path.isdir(root) or is_ignored_path(root, ignored) or root in excluded:
                continue
            for directory, dirs, files in os.walk(root):
                dirs[:] = [
                    name for name in dirs
                    if name.casefold() not in ignored and os.path.join(directory, name) not in excluded
                ]
                eligible = []
                for name in files:
                    if Path(name).suffix.lower() not in SUPPORTED:
                        continue
                    file_path = os.path.join(directory, name)
                    if file_path in excluded or os.path.islink(file_path):
                        continue
                    eligible.append(file_path)
                if not eligible:
                    continue
                total_files += len(eligible)
                key = os.path.normcase(directory)
                counts = db.folder_status(dest, directory) if db is not None else {}
                tracked_count = sum(counts.values())
                untracked = max(0, len(eligible) - tracked_count)
                new_files += untracked
                display_counts = dict(counts)
                if untracked:
                    display_counts["waiting"] = display_counts.get("waiting", 0) + untracked
                if display_counts.get("waiting") or display_counts.get("retry"):
                    status = "waiting"
                elif display_counts.get("sent"):
                    status = "completed"
                elif key in root_keys:
                    status = "watch_root"
                else:
                    status = "waiting"
                discovered[key] = {
                    "folder": directory,
                    "status": status,
                    "counts": display_counts,
                }
        return {
            "folders": discovered,
            "total_files": total_files,
            "new_files": new_files,
        }

    def _control_folder(self, folder: str, action: str) -> None:
        applied = False
        try:
            if self._engine is not None:
                if action in ("pause", "resume"):
                    applied = self._engine.set_folder_paused(folder, action == "pause")
                elif action == "prioritize":
                    applied = self._engine.prioritize_folder(folder)
                elif action == "reset":
                    applied = self._engine.reset_folder_priority()
        except Exception:
            logger.exception("Desktop could not %s folder %s", action, folder)
        finally:
            self.folder_control_finished.emit(folder, action, applied)

    def reload_config(self, cfg: dict[str, Any]) -> None:
        self._submit(self._run_lifecycle, "reload", lambda: self._reload(dict(cfg)))

    def _reload(self, cfg: dict[str, Any]) -> None:
        was_running = self._engine is not None and self._engine.is_running()
        self._stop()
        self._engine = None
        self.cfg = cfg
        setup_logging(cfg.get("log_file", "uploader.log"), emitter=self.emitter, config=cfg)
        if not was_running:
            self.view_reset.emit()
        # The GUI requests views after the lifecycle result, using the new profile.
        if was_running:
            self._start()

    def control_job(self, job_id: str, action: str, value: Optional[int] = None) -> None:
        self._submit(self._control_job, job_id, action, value)

    def _control_job(self, job_id: str, action: str, value: Optional[int]) -> None:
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
                    applied = self._engine.request_reconciliation(job_id, value)
                elif action == "priority":
                    applied = self._engine.set_job_priority(job_id, value)
        except Exception:
            logger.exception("Desktop could not %s job %s", action, job_id)
        finally:
            self.job_control_finished.emit(job_id, action, applied)

    def refresh_queue(self, token: int, offset: int, text: str, folder: str, state: str) -> None:
        self._submit(self._read_queue, token, offset, text, folder, state)

    def _read_queue(self, token, offset, text, folder, state) -> None:
        try:
            records, total, snapshot = read_queue_page(
                self.cfg["db_file"], destination_key(self.cfg), offset, text, folder, state,
                include_snapshot=self._engine is None or not self._engine.is_running(),
            )
            rows = [
                dict(id=job.id, path=job.path, state=job.state, encoding=job.encoding, attempts=job.attempts,
                     size_bytes=job.size, error=job.error, next_attempt=job.next_attempt,
                     folder=job.folder, priority=job.priority)
                for job in records
            ]
            self.queue_page_ready.emit(token, rows, total, snapshot, "")
        except Exception:
            logger.exception("Desktop could not read the queue page")
            self.queue_page_ready.emit(token, [], 0, {}, tr("worker.queue_read_error"))

    def refresh_recovery(self, token: int, category: str, offset: int, archive: bool) -> None:
        self._submit(self._read_recovery, token, category, offset, archive)

    def _read_recovery(self, token, category, offset, archive) -> None:
        try:
            rows, counts, total = read_recovery_page(
                self.cfg["db_file"], destination_key(self.cfg), category, offset, archive,
            )
            self.recovery_page_ready.emit(token, rows, counts, total, "")
        except Exception:
            logger.exception("Desktop could not read recovery issues")
            self.recovery_page_ready.emit(token, [], {}, 0, tr("worker.recovery_read_error"))

    def recovery_detail(self, token: int, job_id: str) -> None:
        if not self._closed:
            self._diagnostics.submit(self._read_recovery_detail, token, job_id, self.cfg)

    def _read_recovery_detail(self, token, job_id, cfg) -> None:
        try:
            history = read_recovery_history(cfg["db_file"], destination_key(cfg), job_id)
            logs = read_operation_logs(cfg["log_file"], job_id)
        except Exception:
            logger.exception("Desktop could not read recovery details")
            history, logs = [], [tr("worker.recovery_detail_error")]
        self.recovery_detail_ready.emit(token, history, logs)

    def recover_selected(self, action: str, job_ids: tuple[str, ...], message_id: int | None = None) -> None:
        self._submit(self._recover_selected, action, job_ids, message_id)

    def _recover_selected(self, action, job_ids, message_id) -> None:
        running = self._engine is not None and self._engine.is_running()
        try:
            if action == "reconcile":
                if not running:
                    self.recovery_finished.emit(0, len(job_ids), tr("worker.start_before_reconcile"))
                    return
                applied = sum(self._engine.request_reconciliation(job_id, message_id) for job_id in job_ids)
            else:
                applied = len(self._apply_recovery(action, job_ids, running))
            self.recovery_finished.emit(applied, len(job_ids), "")
        except Exception:
            logger.exception("Desktop could not recover selected jobs")
            self.recovery_finished.emit(0, len(job_ids), tr("worker.recovery_action_error"))

    def _apply_recovery(self, action, job_ids, running):
        if running:
            return self._engine.retry_failed_batch(job_ids, action)
        path = self.cfg["db_file"]
        if not os.path.isfile(path):
            return ()
        with InstallationLock(path, self.cfg["telegram_session_name"]):
            return SentFilesDB(path).retry_failed_batch(destination_key(self.cfg), job_ids, action)

    def retry_selected(self, job_ids: tuple[str, ...]) -> None:
        self._submit(self._retry_selected, job_ids)

    def _retry_selected(self, job_ids: tuple[str, ...]) -> None:
        try:
            applied = self._apply_recovery("retry", job_ids, self._engine is not None and self._engine.is_running())
            self.batch_retry_finished.emit(len(applied), len(job_ids), "")
        except Exception:
            logger.exception("Desktop could not retry selected jobs")
            self.batch_retry_finished.emit(0, len(job_ids), tr("worker.batch_retry_error"))

    def refresh_history(self, token: int, offset: int, text: str, folder: str, start: str, end: str) -> None:
        self._submit(self._read_history, token, offset, text, folder, start, end)

    def clear_history(self, token: int, offset: int, text: str, folder: str, start: str, end: str) -> None:
        self._submit(self._read_history, token, offset, text, folder, start, end, True)

    def _read_history(self, token, offset, text, folder, start, end, clear=False) -> None:
        path = self.cfg["db_file"]
        try:
            if clear and os.path.isfile(path):
                if self._engine is not None and self._engine.is_running():
                    raise RuntimeError(tr("worker.stop_before_clear_history"))
                with InstallationLock(path, self.cfg["telegram_session_name"]):
                    SentFilesDB(path).clear()
            records, total, count = read_history_page(path, self.cfg, offset, text, folder, start, end)
            self.history_updated.emit(token, records, total, count, offset, "")
        except Exception:
            logger.exception("Desktop could not update sent history")
            self.history_updated.emit(token, [], 0, -1, offset, tr("worker.history_error"))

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
