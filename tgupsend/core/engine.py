"""Persistent ingestion and delivery orchestration shared by the desktop and CLI."""
from __future__ import annotations

import hashlib
import errno
import logging
import os
import random
import shutil
import stat
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from itertools import islice
from pathlib import Path
from threading import Event as ThreadEvent, Lock, Thread, current_thread

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from tgupsend.core.client import DeliveryError, TelegramMTProtoBot
from tgupsend.core.compressor import CompressionError, VideoCompressor
from tgupsend.core.config import (
    UPLOAD_ORDERS, PathExclusions, get_ignored_folders, get_watch_folders, is_within_schedule,
    normalize_upload_order, parse_topic_id, redact_log_text, register_log_secrets,
    render_caption_template, resolve_folder_route, seconds_until_schedule_start,
)
from tgupsend.core.db import DeliveryChoice, InstallationLock, Job, SentFilesDB, destination_key, read_rate_samples
from tgupsend.core.events import EventEmitter, EventType
from tgupsend.core.queue_eta import QueueEstimator
from tgupsend.core.recovery import operation_context

logger = logging.getLogger("TelegramUploader")
SUPPORTED = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS
MIB = 1024**2
_ACTIVE = {"validating", "compressing", "validating_compression", "ready", "uploading"}
_FAILED = {"recoverable_failure", "permanent_failure", "ambiguous", "cancelled"}


def is_ignored_path(path: str, ignored_folders: set[str] | None = None) -> bool:
    ignored = ignored_folders if ignored_folders is not None else {"screens"}
    return any(part.casefold() in ignored for part in Path(path).parts)


def _under(path: str, root: str) -> bool:
    try:
        return os.path.normcase(os.path.commonpath((path, root))) == os.path.normcase(root)
    except ValueError:
        return False


def _aggregate(counts: dict[str, int]) -> str:
    present = {state for state, count in counts.items() if count}
    if present == {"sent"}:
        return "completed"
    if present & _ACTIVE:
        return "processing"
    if "retry" in present:
        return "retry"
    if "waiting" in present:
        return "waiting"
    if "paused" in present:
        return "paused"
    if present & _FAILED:
        return "partial" if "sent" in present else "failed"
    return "waiting"


class FileIssue(Exception):
    def __init__(self, message: str, *, retry: bool = True, category: str = "access"):
        super().__init__(message)
        self.retry = retry
        self.category = category


class IncompleteFile(Exception):
    """Raised when a file is still being written (e.g. sparse download or empty) and should wait quietly."""


def _has_sparse_holes(fd: int, size: int) -> bool:
    """Return True if a regular file has unwritten sparse holes (e.g. active BitTorrent/download)."""
    if size <= 0:
        return True
    seek_hole = getattr(os, "SEEK_HOLE", None)
    if seek_hole is None:
        return False
    try:
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        hole = os.lseek(fd, 0, seek_hole)
        os.lseek(fd, pos, os.SEEK_SET)
        return hole < size
    except OSError:
        return False


def _is_windows_sparse_incomplete(path: str, size: int) -> bool:
    if os.name != "nt" or size <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    long_path = os.path.abspath(path)
    if not long_path.startswith("\\\\?\\"):
        long_path = "\\\\?\\UNC\\" + long_path[2:] if long_path.startswith("\\\\") else "\\\\?\\" + long_path
    attrs = kernel.GetFileAttributesW(long_path)
    if attrs == 0xFFFFFFFF or not (attrs & 0x200):  # FILE_ATTRIBUTE_SPARSE_FILE
        return False
    high = wintypes.DWORD(0)
    low = kernel.GetCompressedFileSizeW(long_path, ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error() != 0:
        return False
    allocated = (high.value << 32) | low
    return allocated < size


def _is_file_incomplete(path: str) -> bool:
    """Best-effort O(1) check for files actively being downloaded (empty, sparse, or write-locked)."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_size <= 0:
        return True
    if os.name == "nt":
        if _is_windows_sparse_incomplete(path, info.st_size):
            return True
        try:
            with _open_source(path):
                return False
        except OSError as exc:
            return getattr(exc, "winerror", None) in (32, 33)
    if hasattr(os, "SEEK_HOLE"):
        try:
            with open(path, "rb") as source:
                return _has_sparse_holes(source.fileno(), info.st_size)
        except OSError:
            return False
    return False


def _stamp(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _open_source(path: str):
    """On Windows deny writers and renames while allowing FFmpeg/Telethon readers."""
    if os.name != "nt":
        with open(path, "rb") as source:
            yield source
        return

    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    long_path = os.path.abspath(path)
    if not long_path.startswith("\\\\?\\"):
        long_path = "\\\\?\\UNC\\" + long_path[2:] if long_path.startswith("\\\\") else "\\\\?\\" + long_path
    handle = create(long_path, 0x80000000, 1, None, 3, 0x80, None)  # read, share-read, open existing
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        close(handle)
        raise
    with os.fdopen(fd, "rb") as source:
        yield source


class FolderEventHandler(FileSystemEventHandler):
    def __init__(self, notify, rescan):
        self.notify = notify
        self.rescan = rescan

    def on_created(self, event):
        self.rescan() if event.is_directory else self.notify(event.src_path)

    def on_moved(self, event):
        if event.is_directory:
            self.rescan()
        else:
            self.notify(event.dest_path)
            if Path(event.src_path).suffix.lower() in SUPPORTED:
                self.rescan()

    def on_modified(self, event):
        if not event.is_directory:
            self.notify(event.src_path)

    def on_deleted(self, event):
        if event.is_directory or Path(event.src_path).suffix.lower() in SUPPORTED:
            self.rescan()


def run_initial_scan(uploader, watch_folder, tracker, stop_event=None) -> None:
    """Walk each watched directory once, recording eligible files in bounded batches."""
    roots = [os.path.abspath(root) for root in ([watch_folder] if isinstance(watch_folder, str) else watch_folder)]
    uploader.emitter.emit(EventType.SCAN_STARTED, watch_folder=roots[0] if len(roots) == 1 else roots)
    batch: list[str] = []
    total = pending = 0
    batch_notify = getattr(tracker, "notify_many", None)
    excluded = getattr(uploader, "excluded_paths", ())
    scan_error = getattr(uploader, "_scan_error", None)
    incidents = uploader.db.scan_incidents(uploader.destination) if scan_error is not None else set()

    def onerror(exc):
        logger.warning("Watch scan error (%s): %s", type(exc).__name__, exc.filename)
        if scan_error is not None and exc.filename:
            scan_error(str(exc.filename), exc)

    for root in roots:
        if is_ignored_path(root, uploader.ignored_folders) or root in excluded:
            continue
        for directory, dirs, files in os.walk(root, onerror=onerror):
            if stop_event is not None and stop_event.is_set():
                return
            if directory in incidents:
                uploader.db.resolve_scan_incident(uploader.destination, directory)
            dirs[:] = [name for name in dirs if name.casefold() not in uploader.ignored_folders
                       and os.path.join(directory, name) not in excluded]
            for name in files:
                if stop_event is not None and stop_event.is_set():
                    return
                if Path(name).suffix.lower() not in SUPPORTED:
                    continue
                path = os.path.join(directory, name)
                if path in excluded or os.path.islink(path):
                    continue
                total += 1
                if batch_notify is None:
                    if not uploader.db.is_sent(path):
                        tracker.notify(path)
                        pending += 1
                else:
                    batch.append(path)
                    if len(batch) == 256:
                        pending += batch_notify(batch)
                        batch.clear()
    if batch:
        pending += batch_notify(batch)
    flush_folders = getattr(uploader, "_flush_dirty_folders", None)
    if flush_folders is not None:
        flush_folders()
    uploader.emitter.emit(EventType.SCAN_FINISHED, total=total, skipped=total - pending, pending=pending)


class UploaderEngine:
    def __init__(self, cfg: dict, emitter: EventEmitter | None = None):
        self.cfg = cfg
        self.emitter = emitter or EventEmitter()
        self.stop_event = ThreadEvent()
        self.pause_event = ThreadEvent()
        self._wake = ThreadEvent()
        self._encode_wake = ThreadEvent()
        self._initial_scan_done = ThreadEvent()
        self._scan_wake = ThreadEvent()
        self._counts_dirty = ThreadEvent()
        self._metrics_lock = Lock()
        self._estimator = QueueEstimator()
        self._pending_rates = deque(maxlen=64)
        self._upload_remaining: tuple[int, int] | None = None
        self._delivery_choice = DeliveryChoice()
        self._delivery_view: tuple | None = None
        register_log_secrets(cfg)
        self._full_scan = ThreadEvent()
        self._sync = Lock()
        self._lifecycle = Lock()
        self._dirty_folders: dict[str, None] = {}
        self._new_jobs = False
        self._pending: dict[str, float] = {}
        self._reconcile_requested: dict[str, int | None] = {}
        self._active: set[tuple[str, ThreadEvent]] = set()
        self._worker: Thread | None = None
        self._encoding_thread: Thread | None = None
        self._discovery: Thread | None = None
        self._connection: str | None = None
        self._flood_until = 0.0
        self.ignored_folders = get_ignored_folders(cfg) | {
            Path(VideoCompressor.TEMP_DIR).name.casefold(), ".tgupsend-parts", "temp_compressed",
        }
        self.watch_folders = list(dict.fromkeys(get_watch_folders(cfg)))
        self.watch_folder = self.watch_folders[0]
        self.db_path = os.path.abspath(cfg.get("db_file", "sent_files.db"))
        self.session = os.path.abspath(cfg.get("telegram_session_name", "telegram_uploader"))
        profile_key = hashlib.sha256(os.path.normcase(os.path.basename(self.db_path)).encode()).hexdigest()[:16]
        self._parts_root = Path(self.db_path).parent / ".tgupsend-parts" / profile_key
        self.destination = destination_key(cfg)
        self.max_bytes = min(int(float(cfg.get("max_file_size_mb", 2000)) * MIB), TelegramMTProtoBot.MAX_VIDEO_BYTES)
        self.target_mb = float(cfg.get("target_size_mb", 1900))
        self.quiet = max(0.1, float(cfg.get("file_stable_seconds", 10)))
        self.checks = max(1, int(cfg.get("file_stable_checks", 3)))
        self.idle = max(self.quiet, float(cfg.get("folder_idle_seconds", 0)))
        self.interval = max(15, float(cfg.get("reconciliation_interval_seconds", 120)))
        self.delay = max(0.0, float(cfg.get("delay_between_uploads", 1)))
        self.upload_order = normalize_upload_order(cfg.get("upload_order", "priority"))
        self.excluded_paths = PathExclusions(cfg.get("excluded_paths", ()))
        self._install = InstallationLock(self.db_path, self.session)
        self.db: SentFilesDB | None = None
        self.bot: TelegramMTProtoBot | None = None
        self.observer: Observer | None = None
        # The existing history/connection surface uses engine.uploader.
        self.uploader = self

    def _open(self) -> None:
        if self.bot is not None:
            return
        self._install.acquire()
        try:
            self.db = SentFilesDB(self.db_path)
            try:
                default_topic = parse_topic_id(self.cfg.get("topic_id"))
            except ValueError:
                default_topic = None
            self.bot = TelegramMTProtoBot(
                token=self.cfg["bot_token"], chat_id=self.cfg["chat_id"],
                api_id=self.cfg["telegram_api_id"], api_hash=self.cfg["telegram_api_hash"],
                session_name=self.session, upload_workers=int(self.cfg.get("upload_workers", 4)),
                checkpoint_store=self.db, proxy=self.cfg.get("proxy"),
                max_upload_kbps=int(self.cfg.get("max_upload_kbps", 0)),
                topic_id=default_topic,
            )
        except BaseException:
            self._install.release()
            raise

    def _set_connection(self, status: str, error: str = "") -> None:
        if self._connection != status:
            self._connection = status
            self.emitter.emit(EventType.STATUS_CHANGED, status=status, connection=status, error=error)

    def connect(self) -> bool:
        if self.is_running():
            return self._connection == "connected"
        self._open()
        connected = self.bot.check_connection()
        self._set_connection("connected" if connected else "disconnected")
        return connected

    def start(self) -> None:
        with self._lifecycle:
            if self.is_running():
                return
            self._open()
            self.stop_event.clear()
            self.pause_event.clear()
            try:
                self.db.recover(self.destination)
                self.db.prune_upload_checkpoints(ttl=TelegramMTProtoBot.UPLOAD_CHECKPOINT_TTL)
                self.db.prepare_selection(self.destination, self.excluded_paths)
                if self.db.queue_paused(self.destination):
                    self.pause_event.set()
                self._estimator = QueueEstimator()
                for lane, source, payload, elapsed in read_rate_samples(self.db_path, self.destination):
                    self._record_rate(lane, source, payload, elapsed, persist=False)
                self._flood_until = self.db.flood_until(self.destination)
                self.db.classify_encoding(self.destination, self._needs_encoding)
                VideoCompressor.cleanup_orphans()
                self._clean_workspaces()
            except BaseException:
                self._close()
                raise
            self._connection = None
            self._initial_scan_done.clear()
            self._delivery_choice = DeliveryChoice()
            self._delivery_view = None
            self._counts_dirty.set()
            self._full_scan.set()
            self._discovery = Thread(target=self._discover, name="tgupsend-discovery")
            self._encoding_thread = Thread(target=self._run_encoder, name="tgupsend-encoding")
            self._worker = Thread(target=self._run, name="tgupsend-delivery")
            try:
                self._discovery.start()
                self._encoding_thread.start()
                self._worker.start()
            except BaseException:
                self.stop_event.set()
                self._wake_workers()
                self._scan_wake.set()
                for thread in (self._encoding_thread, self._discovery):
                    if thread.is_alive():
                        thread.join()
                self._close()
                raise

    def _restart_observer(self) -> None:
        roots = {root for root in self.watch_folders if os.path.isdir(root)}
        if self.observer is not None and self.observer.is_alive() and roots == self._observed_roots:
            return
        if self.observer is not None:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        if not roots:
            return
        observer = Observer()
        handler = FolderEventHandler(self.notify, self._request_scan)
        try:
            for root in roots:
                observer.schedule(handler, root, recursive=True)
            observer.start()
        except OSError as exc:
            observer.unschedule_all()
            logger.warning("Watchdog unavailable; periodic scan continues (%s)", type(exc).__name__)
            return
        self.observer = observer
        self._observed_roots = roots

    def _request_scan(self) -> None:
        self._full_scan.set()
        self._scan_wake.set()

    def notify(self, path: str) -> None:
        if (Path(path).suffix.lower() not in SUPPORTED or is_ignored_path(path, self.ignored_folders)
                or path in self.excluded_paths):
            return
        with self._sync:
            if len(self._pending) < 4096:
                self._pending[path] = time.monotonic() + self.idle
            else:
                self._full_scan.set()
        self._scan_wake.set()

    def _needs_encoding(self, path: str, size: int) -> bool:
        return size > self.max_bytes and Path(path).suffix.lower() in TelegramMTProtoBot.SUPPORTED_VIDEOS

    def _scan_error(self, path: str, exc: OSError) -> None:
        self.db.record_scan_failure(self.destination, path, exc)
        self._dirty_counts()

    def _retry_scan_sources(self) -> None:
        for path in self.db.scan_incidents(self.destination, retry_only=True):
            if self.stop_event.is_set():
                return
            if not any(_under(path, root) for root in self.watch_folders) or is_ignored_path(path, self.ignored_folders):
                self._scan_error(path, PermissionError(errno.EACCES, "Source is outside the monitored folders"))
                continue
            try:
                info = os.stat(path, follow_symlinks=False)
            except OSError as exc:
                self._scan_error(path, exc)
                continue
            if stat.S_ISREG(info.st_mode) and Path(path).suffix.lower() in SUPPORTED:
                self.notify_many([path])
            else:
                self._scan_error(path, OSError(errno.EIO, "Source could not be enumerated as supported media"))

    def _wake_workers(self) -> None:
        self._wake.set()
        self._encode_wake.set()

    def notify_many(self, paths: list[str]) -> int:
        if self.excluded_paths.paths:
            paths = [path for path in paths if path not in self.excluded_paths]
        ready_paths: list[str] = []
        for path in paths:
            if not os.path.lexists(path):
                continue
            if _is_file_incomplete(path):
                logger.debug("Skipping incomplete file until ready: %s", Path(path).name)
                continue
            ready_paths.append(path)
        if not ready_paths:
            return 0
        jobs = self.db.enqueue_jobs(ready_paths, self.destination, stable_for=self.quiet, needs_encoding=self._needs_encoding)
        if jobs:
            with self._sync:
                self._new_jobs = True
            self._mark_folders(job.folder for job in jobs)
            self._dirty_counts()
            self._wake_workers()
        return len(jobs)

    def _reconcile_missing_sources(self) -> tuple[int, int]:
        if self.db is None:
            return 0, 0
        with self._sync:
            stale_pending = [path for path in self._pending if not os.path.lexists(path)]
            for path in stale_pending:
                del self._pending[path]
        cancelled_ids, affected_folders = self.db.prune_missing(self.destination, self.watch_folders)
        if cancelled_ids:
            cancelled_set = set(cancelled_ids)
            with self._sync:
                for active_id, cancel in self._active:
                    if active_id in cancelled_set:
                        cancel.set()
            for job_id in cancelled_ids:
                self.db.delete_job_upload_checkpoints(job_id)
                self._clear_workspace(self._parts_root / job_id)
                self._publish(job_id)
            logger.info("Removed %d missing job(s) across %d folder(s) during folder recheck.",
                        len(cancelled_ids), len(affected_folders))
        if affected_folders:
            self._mark_folders(affected_folders)
            self._dirty_counts()
            self._wake_workers()
        return len(cancelled_ids), len(affected_folders)

    def rescan_folders(self) -> bool:
        """Trigger an immediate folder recheck to prune deleted folders/files and discover new media."""
        if not self.is_running():
            return False
        self._request_scan()
        return True

    def _discover(self) -> None:
        next_scan = 0.0
        next_counts = 0.0
        next_folders = 0.0
        try:
            while not self.stop_event.is_set():
                self._scan_wake.clear()
                now = time.monotonic()
                if self.stop_event.is_set():
                    break
                try:
                    if now >= next_scan or self._full_scan.is_set():
                        self._full_scan.clear()
                        next_scan = now + self.interval
                        self._restart_observer()
                        self._reconcile_missing_sources()
                        run_initial_scan(self, self.watch_folders, self, self.stop_event)
                        self._retry_scan_sources()
                        self._counts_dirty.set()
                        self._initial_scan_done.set()
                        self._wake_workers()
                    with self._sync:
                        due = [path for path, deadline in self._pending.items() if now >= deadline]
                        for path in due:
                            del self._pending[path]
                        notification_deadline = min(self._pending.values(), default=next_scan)
                    if due:
                        self.notify_many(due)
                    if self._counts_dirty.is_set() and now >= next_counts:
                        self._counts_dirty.clear()
                        self._flush_rates()
                        self._emit_queue_snapshot()
                        next_counts = time.monotonic() + 1
                    if now >= next_folders:
                        with self._sync:
                            folders = tuple(islice(self._dirty_folders, 128))
                            for folder in folders:
                                del self._dirty_folders[folder]
                        for folder in folders:
                            self._publish_folder(folder)
                        if folders:
                            next_folders = time.monotonic() + 0.5
                except Exception as exc:
                    logger.error("Discovery failed; will rescan (%s)", type(exc).__name__)
                    notification_deadline = next_scan = time.monotonic() + min(30, self.interval)
                deadline = min(next_scan, notification_deadline)
                if self._counts_dirty.is_set():
                    deadline = min(deadline, next_counts)
                with self._sync:
                    if self._dirty_folders:
                        deadline = min(deadline, next_folders)
                self._scan_wake.wait(max(0.0, deadline - time.monotonic()))
        finally:
            if self.observer is not None:
                self.observer.stop()
                self.observer.join()
                self.observer = None

    def _dirty_counts(self) -> None:
        self._counts_dirty.set()
        self._scan_wake.set()

    def _mark_folders(self, folders) -> None:
        with self._sync:
            self._dirty_folders.update(dict.fromkeys(folders))
        self._scan_wake.set()

    def _flush_dirty_folders(self) -> None:
        while True:
            with self._sync:
                folders = tuple(islice(self._dirty_folders, 128))
                for folder in folders:
                    del self._dirty_folders[folder]
            if not folders:
                break
            for folder in folders:
                self._publish_folder(folder)

    def _emit_queue_snapshot(self) -> None:
        with self._sync:
            new_jobs = self._new_jobs
            self._new_jobs = False
        snapshot = self.db.queue_snapshot(self.destination)
        reason = self._delivery_view[0] if self._delivery_view else None
        stalled = (self.pause_event.is_set() or reason in {"folder_paused", "blocked", "reconnecting", "connection"}
                   or snapshot["paused"] > 0 or snapshot["failed"] > 0 or snapshot["deferred_uploads"] > 0)
        with self._metrics_lock:
            work = snapshot | {"ready": snapshot["ready"] + snapshot["ready_active"]}
            if self._upload_remaining:
                sent, _ = self._upload_remaining
                work["ready_bytes"] = max(0, work["ready_bytes"] - sent)
                snapshot["sent_bytes"] += sent
                snapshot["remaining_bytes"] = max(0, snapshot["remaining_bytes"] - sent)
            estimates = self._estimator.estimate(
                work, flood_seconds=max(0, self._flood_until - time.time()), stalled=stalled, delay=self.delay,
            )
        self.emitter.emit(EventType.QUEUE_STATUS, **snapshot, **estimates, new_jobs=new_jobs)

    def _record_rate(self, lane, source, payload, elapsed, *, persist=True):
        with self._metrics_lock:
            if lane == "upload":
                self._estimator.record_upload(payload, elapsed)
            else:
                self._estimator.record_encoding(source, payload, elapsed)
            if persist and elapsed > 0:
                self._pending_rates.append((lane, source, payload, elapsed))
        self._dirty_counts()

    def _flush_rates(self) -> None:
        with self._metrics_lock:
            samples = tuple(self._pending_rates)
            self._pending_rates.clear()
        if samples:
            try:
                self.db.record_rates(self.destination, samples)
            except Exception as exc:
                logger.warning("Could not persist queue rates (%s)", type(exc).__name__)

    def _delivery_status(self, reason: str, path=None, deadline=None, *, next_path=None) -> None:
        choice = self._delivery_choice
        if next_path is None and reason in {"preparing", "uploading"} and self._delivery_view:
            next_path = self._delivery_view[-1]
        view = (reason, path, deadline, choice.preferred_folder, choice.fallback, next_path)
        if view == self._delivery_view:
            return
        self._delivery_view = view
        self.emitter.emit(EventType.DELIVERY_STATUS, reason=reason, path=path, deadline=deadline,
                          preferred_folder=choice.preferred_folder, fallback=choice.fallback, next_path=next_path)
        self._dirty_counts()

    def _job_event(self, job: Job) -> None:
        self.emitter.emit(EventType.JOB_CHANGED, id=job.id, path=job.path, filename=Path(job.path).name,
                          state=job.state, encoding=job.encoding, attempts=job.attempts, size_bytes=job.size,
                          error=job.error, next_attempt=job.next_attempt, folder=job.folder, priority=job.priority)

    def _publish(self, job_id: str) -> None:
        job = self.db.job(job_id)
        if job is None:
            return
        self._job_event(job)
        self._mark_folders((job.folder,))
        self._dirty_counts()

    def _publish_folder(self, folder: str) -> None:
        counts = self.db.folder_status(self.destination, folder)
        open_states = {state for state, count in counts.items() if count} - {"sent", "cancelled"}
        is_watch_root = any(os.path.normcase(folder) == os.path.normcase(root) for root in self.watch_folders)
        if not is_watch_root and not open_states and not os.path.isdir(folder):
            self.emitter.emit(
                EventType.FOLDER_STATUS, folder=folder, name=Path(folder).name,
                status="removed", counts={}, paused=False, preferred=False,
                manual_preferred=False, removed=True,
            )
            return
        status = _aggregate(counts)
        if status == "completed":
            # A folder can be only partially enumerated during discovery. Check
            # the actual directory before publishing a terminal success.
            try:
                with os.scandir(folder) as entries:
                    eligible = (entry.path for entry in entries if entry.is_file(follow_symlinks=False)
                                and Path(entry.name).suffix.lower() in SUPPORTED
                                and entry.path not in self.excluded_paths)
                    if not self.db.all_folder_sent(self.destination, eligible):
                        status = "waiting"
            except OSError:
                status = "waiting"
        paused, preferred, manual = self.db.folder_policy(self.destination, folder, self.upload_order)
        self.emitter.emit(EventType.FOLDER_STATUS, folder=folder, name=Path(folder).name,
                          status="paused" if paused else status, counts=counts, paused=paused,
                          preferred=preferred, manual_preferred=manual)
        if status == "completed" and not paused:
            self.emitter.emit(EventType.FOLDER_FINISHED, folder=folder, name=Path(folder).name)

    def _state(self, job: Job, state: str, **kwargs) -> None:
        if not self.db.update(job.id, state, **kwargs):
            raise InterruptedError("Job state changed before the transition")
        if job.encoding != "pending" and state == "ready":
            self._delivery_status("preparing", job.path)
        logger.info("Queue transition", extra={"operation_id": job.id, "state": state, "attempt": job.attempts,
                                               "size_bytes": job.size, "error": kwargs.get("error")})
        self._publish(job.id)

    def _confirm(self, job: Job, message_id: int) -> None:
        if not self.db.confirm(job.id, message_id):
            raise RuntimeError("Telegram receipt could not be committed")
        self.db.delete_job_upload_checkpoints(job.id)
        self._publish(job.id)
        self.emitter.emit(EventType.UPLOAD_FINISHED, path=job.path, filename=Path(job.path).name,
                          size_bytes=job.size, message_id=message_id)

    def _check_source(self, job: Job, source, cancel: ThreadEvent):
        snapshot = os.fstat(source.fileno())
        if not stat.S_ISREG(snapshot.st_mode):
            raise FileIssue("Source is not a regular file", retry=False)
        self._guard(job, source, snapshot)
        if (snapshot.st_size <= 0
                or _has_sparse_holes(source.fileno(), snapshot.st_size)
                or _is_windows_sparse_incomplete(job.path, snapshot.st_size)
                or time.time_ns() - snapshot.st_mtime_ns < self.quiet * 1e9):
            raise IncompleteFile("Source is incomplete or still being written")
        for _ in range(self.checks - 1):
            if cancel.wait(min(0.25, self.quiet / self.checks)):
                raise InterruptedError
            self._guard(job, source, snapshot)
        return snapshot

    def _guard(self, job: Job, source, snapshot) -> None:
        if (os.path.islink(job.path) or _stamp(os.stat(job.path)) != _stamp(snapshot)
                or _stamp(os.fstat(source.fileno())) != _stamp(snapshot)
                or (snapshot.st_size, snapshot.st_mtime_ns) != (job.size, job.mtime_ns)):
            raise FileIssue("Source changed; monitoring will discover its new revision", category="changed")

    @staticmethod
    def _digest(source, cancel: ThreadEvent) -> str:
        sha = hashlib.sha256()
        block = bytearray(1024**2)
        view = memoryview(block)
        while n := source.readinto(block):
            if cancel.is_set():
                raise InterruptedError
            sha.update(view[:n])
        return sha.hexdigest()

    def _progress(self, event_type, job: Job, min_period=0.25):
        last = 0.0

        def emit(**data):
            nonlocal last
            now = time.monotonic()
            if now - last >= min_period or data.get("pct") == 100:
                last = now
                self.emitter.emit(event_type, path=job.path, filename=Path(job.path).name, **data)
        return emit

    def _main_folder_name(self, path: str) -> str:
        matching = [root for root in self.watch_folders if _under(path, root)]
        if matching:
            root = max(matching, key=len)
            rel = Path(os.path.relpath(path, root))
            if len(rel.parts) > 1:
                return rel.parts[0]
            return Path(root).name
        return Path(path).parent.name

    def _caption(self, job: Job, caption_suffix: str = "") -> str:
        source = Path(job.path)
        filename = source.name + caption_suffix
        folder = self._main_folder_name(job.path)
        template = str(self.cfg.get("caption_template") or "").strip()
        if not template:
            return f"📁 {folder}\n{filename}" if folder else filename
        subfolder = source.parent.name if source.parent.name != folder else ""
        size_mb = (job.size / MIB) if job.size and job.size > 0 else 0.0
        return render_caption_template(
            template,
            main_folder=folder,
            subfolder=subfolder,
            filename=filename,
            stem=source.stem + caption_suffix,
            size_mb=size_mb,
            date=datetime.now().strftime("%Y-%m-%d"),
        )

    def _send(self, job: Job, path: str, kind: str, cancel: ThreadEvent, operation_id: str, before_commit,
              caption_suffix: str = "") -> int:
        size = os.path.getsize(path)
        if not 0 < size <= self.max_bytes:
            raise FileIssue(f"File size {size} B exceeds the configured {self.max_bytes} B limit or is empty",
                            retry=False, category="limit")
        progress = self._progress(EventType.UPLOAD_PROGRESS, job)
        plain_args = dict(caption=self._caption(job, caption_suffix), operation_id=operation_id,
                          before_commit=before_commit, stop_event=cancel)
        route_chat, route_topic = resolve_folder_route(self.cfg, job.folder or job.path)
        default_chat = str(self.cfg.get("chat_id", "")).strip()
        if route_chat != default_chat:
            plain_args["chat_id"] = route_chat
        if route_topic is not None or self.cfg.get("topic_id") is not None:
            plain_args["topic_id"] = route_topic

        def on_progress(sent, total, speed, pct, bar):
            with self._metrics_lock:
                self._upload_remaining = (sent, total)
            progress(sent_bytes=sent, total_bytes=total, speed_mb=speed, pct=pct, bar=bar,
                     eta=(total - sent) / (speed * MIB) if speed > 0 else None)
            self._dirty_counts()

        def transfer(send, **kwargs):
            self._delivery_status("uploading", job.path)
            self.emitter.emit(EventType.UPLOAD_STARTED, path=job.path, filename=Path(job.path).name,
                              file_type=kind, size_bytes=size)
            began = time.monotonic()
            try:
                receipt = send(path, on_progress=on_progress, **plain_args, **kwargs)
            finally:
                with self._metrics_lock:
                    self._upload_remaining = None
            self._record_rate("upload", size, size, time.monotonic() - began)
            return receipt

        if kind != "video":
            as_photo = size <= self.bot.MAX_PHOTO_BYTES and Path(path).suffix.casefold() != ".webp"
            return transfer(self.bot.send_photo if as_photo else self.bot.send_document)
        meta = VideoCompressor.get_video_metadata(path)
        with tempfile.TemporaryDirectory(prefix="tgupsend-thumb-") as thumb_dir:
            thumb = VideoCompressor.create_thumbnail(path, thumb_dir, stop_event=cancel)
            return transfer(self.bot.send_video, video_meta=meta, thumb_path=thumb)

    def _parts_directory(self, job: Job) -> Path:
        return self._parts_root / job.id

    def _work_directory(self, job: Job) -> Path:
        work = self._parts_directory(job)
        if any(path.is_symlink() or getattr(path, "is_junction", lambda: False)()
               for path in (work, work.parent, work.parent.parent)):
            raise FileIssue("Refusing a linked media workspace", retry=False, category="storage")
        try:
            work.mkdir(parents=True)
        except FileExistsError:
            if not (work / ".tgupsend-owned").is_file():
                raise FileIssue("Existing media workspace has no ownership marker", retry=False, category="storage") from None
        else:
            (work / ".tgupsend-owned").touch(exist_ok=False)
        return work

    def _save_artifacts(self, job: Job, work: Path, paths: list[str]) -> int:
        manifest = []
        root = work.resolve()
        for part in paths:
            actual = Path(part).resolve(strict=True)
            size = actual.stat().st_size
            if not actual.is_relative_to(root) or not 0 < size <= self.max_bytes:
                raise FileIssue("Generated media is outside its owned workspace or size limit", retry=False, category="limit")
            with actual.open("r+b") as stream:
                os.fsync(stream.fileno())
            manifest.append((str(actual), size))
            # Release scratch ownership before the sender can remove this workspace.
            VideoCompressor.release_output(part, work_root=work)
        if not self.db.set_parts(job.id, manifest):
            raise InterruptedError
        return sum(size for _, size in manifest)

    def _send_parts(self, job: Job, parts, verify, cancel: ThreadEvent) -> None:
        self._state(job, "ready")
        expected = self._parts_directory(job).resolve()
        for index, path, size, state, _ in parts:
            if state == "sent":
                continue
            if state != "pending":
                raise DeliveryError("ambiguous", "Segment outcome needs reconciliation; no resend attempted")
            original = Path(path)
            if original.is_symlink() or not original.resolve().is_relative_to(expected):
                raise FileIssue("Segment is outside its owned workspace", retry=False, category="staging")
            if original.stat().st_size != size:
                raise FileIssue("Staged segment changed; preserve the original and inspect the manifest",
                                retry=False, category="staging")

            def begin(index=index):
                verify()
                if not self.db.start_part(job.id, index):
                    raise InterruptedError
                self._publish(job.id)

            try:
                caption = f" · {index + 1}/{len(parts)}" if len(parts) > 1 else ""
                with _open_source(path):
                    msg = self._send(job, path, "video", cancel, f"{job.id}-{index}", begin, caption)
            except DeliveryError as exc:
                if exc.kind != "ambiguous":
                    self.db.reset_part(job.id, index)
                raise
            if not self.db.confirm_part(job.id, index, msg):
                raise DeliveryError("ambiguous", "Telegram receipt for segment could not be persisted")
            self._publish(job.id)
        if self.db.job(job.id).state == "sent":
            self._finish_parts(job)

    def _finish_parts(self, job: Job) -> None:
        self.emitter.emit(EventType.UPLOAD_FINISHED, path=job.path, filename=Path(job.path).name,
                          size_bytes=job.size, message_id=self.db.job(job.id).message_id)
        self._clear_workspace(self._parts_directory(job))

    def _clear_workspace(self, work: Path) -> None:
        if (work / ".tgupsend-owned").is_file() and not any(
            path.is_symlink() or getattr(path, "is_junction", lambda: False)()
            for path in (work, work.parent, work.parent.parent)
        ):
            try:
                shutil.rmtree(work)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning("Could not clean owned media workspace (%s)", type(exc).__name__,
                               extra={"operation_id": work.name})

    def _deduplicate(self, job: Job, digest: str, *, check_uncertain: bool = True) -> bool:
        duplicate = self.db.find_duplicate(self.destination, digest, job.id)
        if duplicate is not None:
            self._confirm(job, duplicate[1])
            return True
        if check_uncertain and self.db.has_unsettled_copy(self.destination, digest, job.id):
            raise FileIssue("An identical file has an unconfirmed delivery; reconcile that operation first",
                            category="unconfirmed")
        return False

    def _process(self, job: Job, cancel: ThreadEvent) -> tuple[str, int] | None:
        work = None
        artifacts = None
        committed = False
        staged = False
        stage = "validation"

        def check_cancelled():
            if self.stop_event.is_set() or cancel.is_set():
                raise InterruptedError

        try:
            if not any(_under(job.path, root) for root in self.watch_folders):
                raise FileIssue("Source no longer belongs to a watched folder", retry=False)
            check_cancelled()
            if job.encoding == "staged":
                stage = "upload"
                parts = self.db.parts(job.id)
                if not parts:
                    raise FileIssue("Staged media manifest is missing", retry=False, category="staging")
                uncommitted = parts and all(part[3] == "pending" for part in parts)

                def verify_staged():
                    check_cancelled()
                    # The manifest owns a validated snapshot. If the source still
                    # exists, don't send a revision replaced before the first part.
                    try:
                        info = os.stat(job.path, follow_symlinks=False)
                    except FileNotFoundError:
                        return
                    if not stat.S_ISREG(info.st_mode) or (info.st_size, info.st_mtime_ns) != (job.size, job.mtime_ns):
                        raise FileIssue("Source changed; monitoring will discover its new revision", category="changed")

                verify = verify_staged if uncommitted else check_cancelled
                verify()
                if uncommitted and job.digest and self._deduplicate(job, job.digest):
                    self._clear_workspace(self._parts_directory(job))
                    return None
                self._send_parts(job, parts, verify, cancel)
                return
            self.emitter.emit(EventType.FILE_CHECKING, path=job.path, filename=Path(job.path).name,
                              attempt=job.attempts, size_mb=job.size / MIB)
            with _open_source(job.path) as source:
                snapshot = self._check_source(job, source, cancel)
                self.emitter.emit(EventType.FILE_STABLE, path=job.path, filename=Path(job.path).name)
                encoding = job.encoding == "pending"
                kind = "video" if encoding else self.bot.file_type(job.path)
                if kind == "image" and job.size > self.max_bytes:
                    raise FileIssue(f"Image is above the {self.max_bytes} B upload limit", retry=False, category="limit")
                digest = job.digest or self._digest(source, cancel)
                self._state(job, "validating", digest=digest)
                if self._deduplicate(job, digest, check_uncertain=not encoding):
                    return

                def verify():
                    check_cancelled()
                    self._guard(job, source, snapshot)

                def before_commit():
                    nonlocal committed
                    verify()
                    self._state(job, "uploading")
                    committed = True

                if encoding:
                    stage = "encoding"
                    self._state(job, "compressing")
                    encoder = self.cfg.get("encoder", "auto")
                    self.emitter.emit(EventType.COMPRESSION_STARTED, path=job.path, filename=Path(job.path).name,
                                      size_mb=job.size / MIB, target_mb=self.target_mb, encoder=encoder)
                    progress = self._progress(EventType.COMPRESSION_PROGRESS, job)

                    def report(pct, speed, eta, bar, **fields):
                        progress(pct=pct, speed=speed, eta=eta, bar=bar, **fields)

                    self._clear_workspace(self._parts_directory(job))
                    work = self._work_directory(job)
                    try:
                        output = VideoCompressor.compress(
                            job.path, target_mb=self.target_mb, max_bytes=self.max_bytes, encoder=encoder, work_root=work,
                            stop_event=cancel, on_progress=report)
                    except CompressionError as exc:
                        if not self.cfg.get("split_oversize", False) or not getattr(exc, "can_split", False):
                            raise
                        artifacts = VideoCompressor.split(job.path, target_mb=self.target_mb,
                                                         max_bytes=self.max_bytes, encoder=encoder,
                                                         stop_event=cancel, on_progress=report, work_root=work)
                    else:
                        artifacts = [output] if output else None
                    if not artifacts:
                        raise InterruptedError
                    self._state(job, "validating_compression")
                    verify()
                    size = self._save_artifacts(job, work, artifacts)
                    staged = True
                    return artifacts[0], size
                if kind == "video":
                    if not VideoCompressor.validate_for_upload(job.path, stop_event=cancel, max_bytes=self.max_bytes):
                        raise InterruptedError
                elif kind == "image":
                    if not VideoCompressor.validate_image(job.path, stop_event=cancel, max_bytes=self.max_bytes):
                        raise InterruptedError
                else:
                    raise FileIssue("Unsupported media type", retry=False, category="format")
                verify()
                self._state(job, "ready")
                stage = "upload"
                message_id = self._send(job, job.path, kind, cancel, job.id, before_commit)
                self._confirm(job, message_id)
                self._set_connection("connected")
        except DeliveryError as exc:
            if exc.kind in {"auth", "retry"}:
                self._set_connection("disconnected")
            self._defer_destination(exc.retry_after)
            self._fail(job, str(exc), exc.kind, exc.retry_after, diagnosis=("upload", exc.category, type(exc).__name__))
        except InterruptedError:
            current = self.db.job(job.id)
            if current.state not in {"cancelled", "paused", "sent", "superseded"}:
                kind = "ambiguous" if committed or current.state == "uploading" else "cancelled"
                self._fail(job, "Operation interrupted; original retained", kind,
                           diagnosis=(stage, "interrupted", "InterruptedError"))
        except IncompleteFile as exc:
            self._defer_incomplete(job, str(exc))
        except CompressionError as exc:
            if not committed and not os.path.lexists(job.path):
                if self.db.cancel_missing_job(job.id):
                    self.db.delete_job_upload_checkpoints(job.id)
                    logger.info("Removed missing source from queue: %s", Path(job.path).name,
                                extra={"operation_id": job.id, "state": "cancelled"})
                    self._publish(job.id)
                    self._request_scan()
                return None
            self._fail(job, str(exc), "retry" if exc.recoverable else "permanent",
                       diagnosis=(stage, exc.category, type(exc).__name__))
        except FileIssue as exc:
            self._fail(job, str(exc), "retry" if exc.retry else "permanent",
                       diagnosis=(stage, exc.category, type(exc).__name__))
        except OSError as exc:
            current = self.db.job(job.id)
            if (exc.errno == errno.ENOENT and not committed
                    and current is not None and current.state != "uploading"
                    and job.encoding != "staged" and not os.path.lexists(job.path)):
                if self.db.cancel_missing_job(job.id):
                    self.db.delete_job_upload_checkpoints(job.id)
                    logger.info("Removed missing source from queue: %s", Path(job.path).name,
                                extra={"operation_id": job.id, "state": "cancelled"})
                    self._publish(job.id)
                    self._request_scan()
                return None
            category = ("storage" if exc.errno == errno.ENOSPC else
                        "staging" if job.encoding == "staged" else "access")
            self._fail(job, exc.strerror or type(exc).__name__,
                       "ambiguous" if committed or current.state == "uploading" else "retry",
                       diagnosis=(stage, category, type(exc).__name__))
        except Exception as exc:
            logger.error("Job processing raised %s", type(exc).__name__, extra={"operation_id": job.id})
            current = self.db.job(job.id)
            self._fail(job, f"Unexpected processing failure ({type(exc).__name__}); consult diagnostics",
                       "ambiguous" if committed or current.state == "uploading" else "unexpected",
                       diagnosis=(stage, "unknown", type(exc).__name__))
        finally:
            if not staged and work is not None:
                for artifact in artifacts or ():
                    VideoCompressor.release_output(artifact, work_root=work)
                self._clear_workspace(work)
        return None

    def _defer_incomplete(self, job: Job, reason: str) -> None:
        due = time.time() + max(self.quiet, 15.0)
        if not self.db.update(job.id, "waiting", error=None, next_attempt=due):
            return
        logger.info("Deferring incomplete file until ready: %s (%s)", Path(job.path).name, reason,
                    extra={"operation_id": job.id, "state": "waiting", "next_attempt": due, "size_bytes": job.size})
        self._publish(job.id)

    def _fail(self, job: Job, error: str, kind: str, retry_after: float | None = None, *, diagnosis) -> None:
        stage, category, error_type = diagnosis
        error = redact_log_text(error)
        if kind == "ambiguous":
            state, due = "ambiguous", None
            stage, category = "upload", "unconfirmed"
        elif kind in {"permanent", "auth"}:
            state, due = "permanent_failure", None
        elif kind == "cancelled":
            state, due = "retry", time.time()
        elif self.db.recent_failures(job.id) >= 7:
            state, due = "recoverable_failure", time.time() + retry_after if retry_after else None
        else:
            state = "retry"
            delay = min(1800, 5 * 2 ** min(job.attempts - 1, 9))
            due = time.time() + max(retry_after or 0, random.uniform(delay / 2, delay))
        if not self.db.update(job.id, state, error=error, next_attempt=due, diagnosis=(stage, category, error_type)):
            return  # The job was cancelled or superseded before dispatch.
        log = logger.warning if state in {"permanent_failure", "recoverable_failure", "ambiguous"} else logger.info
        log("Queue delivery outcome: %s", state, extra={"operation_id": job.id, "state": state,
            "error": error, "attempt": job.attempts, "next_attempt": due, "size_bytes": job.size})
        self._publish(job.id)
        if job.encoding != "pending":
            self.emitter.emit(EventType.UPLOAD_FAILED, path=job.path, filename=Path(job.path).name,
                              folder=self._main_folder_name(job.path), error=error,
                              next_attempt=due, state=state, category=category)

    def _reconcile(self, job: Job, message_id: int | None = None, *, manual: bool = False) -> None:
        result = "No matching receipt found. Delivery remains unconfirmed; nothing was resent."
        route_chat, _ = resolve_folder_route(self.cfg, job.folder or job.path)
        default_chat = str(self.cfg.get("chat_id", "")).strip()
        route_kwargs = {"chat_id": route_chat} if route_chat != default_chat else {}

        def receipt(operation_id):
            if message_id is None:
                return self.bot.reconcile(operation_id, **route_kwargs)
            return self.bot.reconcile(operation_id, message_id, **route_kwargs)
        try:
            for index, _, _, state, _ in self.db.parts(job.id):
                if state in {"uploading", "ambiguous"}:
                    msg = receipt(f"{job.id}-{index}")
                    if msg and self.db.confirm_part(job.id, index, msg):
                        result = f"Verified Telegram receipt {msg} for part {index + 1}."
                        self._publish(job.id)
                        if self.db.job(job.id).state == "sent":
                            self._finish_parts(job)
                    return
            msg = receipt(job.id)
            if msg:
                result = f"Verified Telegram receipt {msg}."
                self._confirm(job, msg)
        except DeliveryError as exc:
            self._defer_destination(exc.retry_after)
            result = redact_log_text(str(exc))
            logger.warning("Delivery remains unconfirmed (%s)", exc.kind, extra={"operation_id": job.id})
        finally:
            if manual:
                self.db.record_recovery_check(job, result)
                self._publish(job.id)

    def _defer_destination(self, retry_after: float | None) -> None:
        if retry_after:
            self._flood_until = max(self._flood_until, time.time() + retry_after)
            self.db.defer_destination(self.destination, self._flood_until)
            self.emitter.emit(EventType.FLOOD_WAIT, seconds=round(retry_after), deadline=self._flood_until)
            self._dirty_counts()

    def _clean_workspaces(self) -> None:
        if not self._parts_root.is_dir() or self._parts_root.is_symlink():
            return
        cutoff = time.time() - 7 * 86400
        for work in self._parts_root.iterdir():
            if self.stop_event.is_set():
                return
            if not (work / ".tgupsend-owned").is_file():
                continue
            job = self.db.job(work.name)
            obsolete = job is None or job.state in {"sent", "cancelled"}
            if obsolete or (work.stat().st_mtime < cutoff and not self.db.parts(work.name)):
                self._clear_workspace(work)

    def _activate(self, job: Job) -> ThreadEvent:
        cancel = ThreadEvent()
        with self._sync:
            self._active.add((job.id, cancel))
            if self.stop_event.is_set():
                cancel.set()
        return cancel

    def _run_job(self, job: Job) -> tuple[str, int] | None:
        cancel = self._activate(job)
        context = operation_context.set(job.id)
        try:
            self._publish(job.id)
            return self._process(job, cancel)
        except Exception as exc:
            logger.error("Queue worker recovered from %s", type(exc).__name__, extra={"operation_id": job.id})
            self.db.recover(self.destination, job_id=job.id)
            self.stop_event.wait(2)
            return None
        finally:
            operation_context.reset(context)
            with self._sync:
                self._active.remove((job.id, cancel))

    def _run_encoder(self) -> None:
        streak = 0
        while not self.stop_event.is_set():
            self._encode_wake.clear()
            if self.stop_event.is_set():
                break
            timeout = None
            if self._initial_scan_done.is_set() and not self.pause_event.is_set():
                try:
                    with self._sync:
                        mode = self.upload_order
                    job = self.db.claim(self.destination, encoding=True, oldest=streak == 7, mode=mode)
                    if job is not None:
                        streak = (streak + 1) % 8
                        self._wake.set()
                        began = time.monotonic()
                        output = self._run_job(job)
                        if output is not None:
                            self._publish(job.id)
                            path, size = output
                            self._record_rate("encoding", job.size, size, time.monotonic() - began)
                            self.emitter.emit(EventType.COMPRESSION_FINISHED, path=job.path,
                                              filename=Path(job.path).name, compressed_path=path, final_mb=size / MIB)
                        self._wake.set()
                        continue
                    deadline = self.db.next_encoding_due(self.destination, mode=mode)
                    if deadline is not None:
                        timeout = max(0, deadline - time.time())
                except Exception as exc:
                    logger.error("Encoding queue recovered from %s", type(exc).__name__)
                    timeout = 2
            self._encode_wake.wait(timeout)

    def _run(self) -> None:
        next_reconcile = next_connect = available = 0.0
        connection_failures = 0
        try:
            self.emitter.emit(EventType.STATUS_CHANGED, status="paused" if self.pause_event.is_set() else "running")
            jobs = self.list_jobs()
            for job in jobs:
                self._job_event(job)
            self._mark_folders(self.db.list_folders(self.destination))
            reconcile_offset = 0
            while not self.stop_event.is_set():
                self._wake.clear()
                if self.stop_event.is_set():
                    break
                now = time.monotonic()
                try:
                    if self.pause_event.is_set():
                        self._delivery_status("queue_paused")
                        self._wake.wait()
                        continue
                    if self._flood_until > time.time():
                        self._delivery_status("flood", deadline=self._flood_until)
                        self._wake.wait(max(0, self._flood_until - time.time()))
                        continue
                    if now >= next_connect:
                        if self._connection != "connected":
                            self._delivery_status("reconnecting" if self._connection else "connection")
                        connected = self.bot.check_connection(stop_event=self.stop_event)
                        problem = getattr(self.bot, "connection_error", None)
                        self._set_connection("connected" if connected else "disconnected", str(problem) if problem else "")
                        if problem:
                            self._defer_destination(problem.retry_after)
                            if self._flood_until > time.time():
                                continue
                        connection_failures = 0 if connected else connection_failures + 1
                        if connected or (problem and problem.kind in {"auth", "permanent"}):
                            reconnect_delay = 300
                        else:
                            cap = min(300, 2 ** min(connection_failures + 1, 9))
                            reconnect_delay = random.uniform(cap / 2, cap)
                        next_connect = time.monotonic() + reconnect_delay
                    if self._connection != "connected":
                        self._delivery_status("reconnecting", deadline=time.time() + max(0, next_connect - time.monotonic()))
                        self._wake.wait(max(0, next_connect - time.monotonic()))
                        continue
                    with self._sync:
                        requested = self._reconcile_requested.copy()
                        self._reconcile_requested.clear()
                    if requested or now >= next_reconcile:
                        if requested:
                            candidates = [(self.db.job(job_id), msg) for job_id, msg in requested.items()]
                        else:
                            jobs = self.db.list_jobs(self.destination, limit=1, offset=reconcile_offset, states=("ambiguous",))
                            reconcile_offset = reconcile_offset + 1 if jobs else 0
                            candidates = [(candidate, None) for candidate in jobs]
                        for candidate, message_id in candidates:
                            if candidate is None or candidate.state != "ambiguous":
                                continue
                            if self.stop_event.is_set() or self.pause_event.is_set() or time.time() < self._flood_until:
                                if candidate.id in requested:
                                    with self._sync:
                                        self._reconcile_requested.setdefault(candidate.id, message_id)
                                continue
                            self._delivery_status("checking", candidate.path)
                            self._reconcile(candidate, message_id, manual=bool(requested))
                        next_reconcile = now + self.interval
                    if self.stop_event.is_set() or self.pause_event.is_set() or time.time() < self._flood_until:
                        continue
                    deadline = min(next_connect, next_reconcile)
                    if not self._initial_scan_done.is_set():
                        self._delivery_status("scanning")
                    elif not is_within_schedule(self.cfg):
                        wait_secs = seconds_until_schedule_start(self.cfg)
                        self._delivery_status("schedule", deadline=time.time() + wait_secs)
                        deadline = min(deadline, time.monotonic() + max(1.0, min(60.0, wait_secs)))
                    elif time.monotonic() < available:
                        deadline = min(deadline, available)
                        self._delivery_status("availability", deadline=time.time() + max(0, available - time.monotonic()))
                    else:
                        with self._sync:
                            old_preference = self._delivery_choice.preferred_folder
                            self._delivery_choice = choice = self.db.claim_delivery(self.destination, self.upload_order)
                        if old_preference != choice.preferred_folder:
                            self._mark_folders(folder for folder in (old_preference, choice.preferred_folder) if folder)
                            self._encode_wake.set()
                        if job := choice.job:
                            forecast = self.db.claim_delivery(self.destination, self.upload_order, peek=True, excluding=job.id)
                            self._delivery_status("checking", job.path, next_path=forecast.path)
                            self._run_job(job)
                            self._encode_wake.set()
                            if self._connection != "connected":
                                next_connect = min(next_connect, time.monotonic() + 1)
                            available = time.monotonic() + self.delay
                            continue
                        self._delivery_status(choice.reason, choice.path, choice.deadline, next_path=choice.path)
                        if choice.deadline is not None:
                            deadline = min(deadline, time.monotonic() + max(0, choice.deadline - time.time()))
                    self._wake.wait(max(0, deadline - time.monotonic()))
                except Exception as exc:
                    logger.error("Delivery loop recovered from %s", type(exc).__name__)
                    self.stop_event.wait(2)
        finally:
            self.stop_event.set()
            with self._sync:
                for _, cancel in self._active:
                    cancel.set()
            self._encode_wake.set()
            self._scan_wake.set()
            self._encoding_thread.join()
            self._discovery.join()
            self._flush_rates()
            self._delivery_choice = DeliveryChoice()
            self._delivery_status("stopped")
            self._close()
            self.emitter.emit(EventType.STATUS_CHANGED, status="stopped")

    def list_jobs(self):
        return self.db.list_jobs(self.destination, limit=1000) if self.db is not None else []

    def retry_job(self, job_id: str) -> bool:
        if self.db is None:
            return False
        job = self.db.job(job_id)
        if job and job.size < 0:
            return bool(self.retry_failed_batch((job_id,)))
        return self._control(self.db.retry_job, job_id)

    def retry_failed_batch(self, job_ids: tuple[str, ...], action: str = "retry") -> tuple[str, ...]:
        if self.db is None:
            return ()
        with self._sync:
            excluded = {job_id for job_id, _ in self._active}
            applied = self.db.retry_failed_batch(self.destination, job_ids, action, self._needs_encoding, excluded=excluded)
        for job_id in applied:
            self._publish(job_id)
        if applied:
            if action == "retry" and self.db.scan_incidents(self.destination, retry_only=True):
                self._request_scan()
            self._wake_workers()
        return applied

    def set_job_paused(self, job_id: str, paused: bool) -> bool:
        return self._control(self.db.set_job_paused, job_id, paused) if self.db else False

    def cancel_job(self, job_id: str) -> bool:
        if self.db is None or not self._control(self.db.cancel_job, job_id):
            return False
        self.db.delete_job_upload_checkpoints(job_id)
        with self._sync:
            for active_id, cancel in self._active:
                if active_id == job_id:
                    cancel.set()
        return True

    def _control(self, action, job_id: str, *args) -> bool:
        job = self.db.job(job_id)
        if job is None or not action(job_id, *args):
            return False
        self._publish(job_id)
        self._wake_workers()
        return True

    def request_reconciliation(self, job_id: str, message_id: int | None = None) -> bool:
        if message_id is not None and (type(message_id) is not int or message_id <= 0):
            return False
        job = self.db.job(job_id) if self.db else None
        if job is None or job.state != "ambiguous":
            return False
        with self._sync:
            self._reconcile_requested[job_id] = message_id
        self._wake.set()
        return True

    def set_upload_order(self, mode: str) -> bool:
        if mode not in UPLOAD_ORDERS:
            return False
        with self._sync:
            self.upload_order = mode
        if self._delivery_choice.preferred_folder:
            self._mark_folders((self._delivery_choice.preferred_folder,))
        self._wake_workers()
        return True

    def set_job_priority(self, job_id: str, priority: int) -> bool:
        if self.db is None or type(priority) is not int or not -1 <= priority <= 10:
            return False
        if not self.db.set_job_priority(self.destination, job_id, priority):
            return False
        self._publish(job_id)
        self._wake_workers()
        return True

    def set_folder_paused(self, folder: str, paused: bool) -> bool:
        folder = os.path.abspath(folder)
        if self.db is None or not any(_under(folder, root) for root in self.watch_folders):
            return False
        self.db.set_folder_paused(self.destination, folder, paused)
        self._publish_folder(folder)
        self._dirty_counts()
        self._wake_workers()
        return True

    def prioritize_folder(self, folder: str) -> bool:
        folder = os.path.abspath(folder)
        if self.db is None or not any(_under(folder, root) for root in self.watch_folders):
            return False
        old = self.db.prioritize_folder(self.destination, folder)
        self._publish_folder(folder)
        if old and old != folder:
            self._publish_folder(old)
        self._wake_workers()
        return True

    def reset_folder_priority(self) -> bool:
        if self.db is None:
            return False
        old = self.db.prioritize_folder(self.destination, None)
        if old:
            self._publish_folder(old)
        self._wake_workers()
        return True

    def pause(self) -> None:
        if self.db:
            self.db.set_queue_paused(self.destination, True)
        self.pause_event.set()
        self._wake_workers()
        self._dirty_counts()
        self.emitter.emit(EventType.STATUS_CHANGED, status="paused")

    def resume(self) -> None:
        if self.db:
            self.db.set_queue_paused(self.destination, False)
        self.pause_event.clear()
        self._wake_workers()
        self._dirty_counts()
        self.emitter.emit(EventType.STATUS_CHANGED, status="running")

    def _close(self) -> None:
        try:
            if self.bot is not None:
                self.bot.close()
        finally:
            self.bot = None
            self._install.release()

    def stop(self) -> None:
        self.stop_event.set()
        with self._sync:
            for _, cancel in self._active:
                cancel.set()
        self._scan_wake.set()
        self._wake_workers()
        caller = current_thread()
        if (self._worker is not None and self._worker.ident is not None
                and caller not in (self._worker, self._encoding_thread, self._discovery)):
            self._worker.join()
        elif self._worker is None or self._worker.ident is None:
            self._close()

    def is_running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def is_paused(self) -> bool:
        return self.pause_event.is_set()
