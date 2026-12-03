"""Persistent ingestion and delivery orchestration shared by the desktop and CLI."""
from __future__ import annotations

import hashlib
import logging
import os
import random
import stat
import tempfile
import time
import shutil
from contextlib import contextmanager
from pathlib import Path
from threading import Event as ThreadEvent, Lock, Thread, current_thread

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from tgupsend.core.attention import (
    LOCAL_FAILURES, SOURCE_CHANGED, SOURCE_UNAVAILABLE, WEBP_EXIF, is_webp_exif, issue_cause,
)
from tgupsend.core.client import DeliveryError, TelegramMTProtoBot
from tgupsend.core.compressor import CompressionError, VideoCompressor
from tgupsend.core.config import get_ignored_folders, get_watch_folders, register_log_secrets
from tgupsend.core.db import InstallationLock, Job, SentFilesDB
from tgupsend.core.events import EventEmitter, EventType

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
    def __init__(self, message: str, *, retry: bool = True):
        super().__init__(message)
        self.retry = retry


def _stamp(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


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

    def on_modified(self, event):
        if not event.is_directory:
            self.notify(event.src_path)


def run_initial_scan(uploader, watch_folder, tracker, stop_event=None) -> None:
    """Walk each watched directory once, recording eligible files in bounded batches."""
    roots = [os.path.abspath(root) for root in ([watch_folder] if isinstance(watch_folder, str) else watch_folder)]
    uploader.emitter.emit(EventType.SCAN_STARTED, watch_folder=roots[0] if len(roots) == 1 else roots)
    batch: list[str] = []
    total = pending = 0
    batch_notify = getattr(tracker, "notify_many", None)
    for root in roots:
        if not os.path.isdir(root) or is_ignored_path(root, uploader.ignored_folders):
            continue
        for directory, dirs, files in os.walk(root, onerror=lambda exc: logger.warning("Watch scan error: %s", type(exc).__name__)):
            if stop_event is not None and stop_event.is_set():
                return
            dirs[:] = [name for name in dirs if name.casefold() not in uploader.ignored_folders]
            for name in files:
                if Path(name).suffix.lower() not in SUPPORTED:
                    continue
                path = os.path.join(directory, name)
                if os.path.islink(path):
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
    uploader.emitter.emit(EventType.SCAN_FINISHED, total=total, skipped=total - pending, pending=pending)


class UploaderEngine:
    def __init__(self, cfg: dict, emitter: EventEmitter | None = None):
        self.cfg = cfg
        self.emitter = emitter or EventEmitter()
        self.stop_event = ThreadEvent()
        self.pause_event = ThreadEvent()
        self._wake = ThreadEvent()
        self._scan_wake = ThreadEvent()
        register_log_secrets(cfg)
        self._full_scan = ThreadEvent()
        self._sync = Lock()
        self._lifecycle = Lock()
        self._delivery_recovery = Lock()
        self._pending: dict[str, float] = {}
        self._reconcile_requested: dict[str, int | None] = {}
        self._active: tuple[str, ThreadEvent] | None = None
        self._worker: Thread | None = None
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
        token_id = str(cfg.get("bot_token", "")).partition(":")[0]
        destination = str(cfg.get("chat_id", "")).strip()
        self.destination = hashlib.sha256(f"{token_id}/{destination.casefold()}".encode()).hexdigest()
        self.max_bytes = min(int(float(cfg.get("max_file_size_mb", 2000)) * MIB), TelegramMTProtoBot.MAX_VIDEO_BYTES)
        self.target_mb = float(cfg.get("target_size_mb", 1900))
        self.quiet = max(0.1, float(cfg.get("file_stable_seconds", 10)))
        self.checks = max(1, int(cfg.get("file_stable_checks", 3)))
        self.idle = max(self.quiet, float(cfg.get("folder_idle_seconds", 0)))
        self.interval = max(15, float(cfg.get("reconciliation_interval_seconds", 120)))
        self.delay = max(0.0, float(cfg.get("delay_between_uploads", 1)))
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
            self.bot = TelegramMTProtoBot(
                token=self.cfg["bot_token"], chat_id=self.cfg["chat_id"],
                api_id=self.cfg["telegram_api_id"], api_hash=self.cfg["telegram_api_hash"],
                session_name=self.session, upload_workers=int(self.cfg.get("upload_workers", 4)),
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
                self._flood_until = self.db.flood_until(self.destination)
            except BaseException:
                self._close()
                raise
            self._connection = None
            self._full_scan.set()
            self._discovery = Thread(target=self._discover, name="tgupsend-discovery")
            self._worker = Thread(target=self._run, name="tgupsend-delivery")
            try:
                self._discovery.start()
                self._worker.start()
            except BaseException:
                self.stop_event.set()
                self._scan_wake.set()
                # Do not drop the lock while discovery can still access the database.
                if self._discovery.is_alive():
                    self._discovery.join()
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
        if Path(path).suffix.lower() not in SUPPORTED or is_ignored_path(path, self.ignored_folders):
            return
        with self._sync:
            if len(self._pending) < 4096:
                self._pending[path] = time.monotonic() + self.idle
            else:
                self._full_scan.set()
        self._scan_wake.set()

    def notify_many(self, paths: list[str]) -> int:
        superseded = []
        jobs = self.db.enqueue_jobs(paths, self.destination, delay=self.quiet, superseded=superseded)
        if jobs:
            for job in superseded + jobs:
                self._job_event(job)
            for folder in {job.folder for job in jobs}:
                self._publish_folder(folder)
            self._wake.set()
        return len(jobs)

    def _discover(self) -> None:
        next_scan = 0.0
        try:
            while not self.stop_event.is_set():
                self._scan_wake.clear()
                now = time.monotonic()
                try:
                    if now >= next_scan or self._full_scan.is_set():
                        self._full_scan.clear()
                        next_scan = now + self.interval
                        self._restart_observer()
                        run_initial_scan(self, self.watch_folders, self, self.stop_event)
                    with self._sync:
                        due = [path for path, deadline in self._pending.items() if now >= deadline]
                        for path in due:
                            del self._pending[path]
                    if due:
                        self.notify_many(due)
                except Exception as exc:
                    logger.error("Discovery failed; will rescan (%s)", type(exc).__name__)
                    next_scan = time.monotonic() + min(30, self.interval)
                self._scan_wake.wait(1)
        finally:
            if self.observer is not None:
                self.observer.stop()
                self.observer.join()
                self.observer = None

    def _job_event(self, job: Job, *, state: str | None = None, delivery_check: str | None = None) -> None:
        state = state or job.state
        issue = issue_cause(job.path, state, job.error)
        self.emitter.emit(EventType.JOB_CHANGED, id=job.id, path=job.path, filename=Path(job.path).name,
                          state=state, attempts=job.attempts, size_bytes=job.size,
                          error=job.error, next_attempt=job.next_attempt,
                          issue=issue, folder=job.folder,
                          folder_available=os.path.isdir(job.folder) if issue else None,
                          message_id=job.message_id, delivery_check=delivery_check,
                          delivery_revision=job.delivery_revision, committed_parts=job.committed_parts)

    def _publish(self, job_id: str) -> None:
        job = self.db.job(job_id)
        if job is None:
            return
        self._job_event(job)
        self._publish_folder(job.folder)

    def _publish_folder(self, folder: str) -> None:
        counts = self.db.folder_status(self.destination, folder)
        status = _aggregate(counts)
        if status == "completed":
            # A folder can be only partially enumerated during discovery. Check
            # the actual directory before publishing a terminal success.
            try:
                with os.scandir(folder) as entries:
                    eligible = (entry.path for entry in entries if entry.is_file(follow_symlinks=False)
                                and Path(entry.name).suffix.lower() in SUPPORTED)
                    if not self.db.all_folder_sent(self.destination, eligible):
                        status = "waiting"
            except OSError:
                status = "waiting"
        self.emitter.emit(EventType.FOLDER_STATUS, folder=folder, name=Path(folder).name, status=status, counts=counts)
        if status == "completed":
            self.emitter.emit(EventType.FOLDER_FINISHED, folder=folder, name=Path(folder).name)

    def _state(self, job: Job, state: str, **kwargs) -> None:
        if not self.db.update(job.id, state, **kwargs):
            raise InterruptedError("Job state changed before the transition")
        logger.info("Queue transition", extra={"operation_id": job.id, "state": state, "attempt": job.attempts,
                                               "size_bytes": job.size, "error": kwargs.get("error")})
        self._publish(job.id)

    def _confirm(self, job: Job, message_id: int) -> None:
        if not self.db.confirm(job.id, message_id):
            raise RuntimeError("Telegram receipt could not be committed")
        self._publish(job.id)
        self.emitter.emit(EventType.UPLOAD_FINISHED, path=job.path, filename=Path(job.path).name,
                          size_bytes=job.size, message_id=message_id)

    def _check_source(self, job: Job, source, cancel: ThreadEvent):
        snapshot = os.fstat(source.fileno())
        if not stat.S_ISREG(snapshot.st_mode):
            raise FileIssue("Source is not a regular file", retry=False)
        self._guard(job, source, snapshot)
        if snapshot.st_size <= 0 or time.time_ns() - snapshot.st_mtime_ns < self.quiet * 1e9:
            raise FileIssue("Source is empty or still changing; check the producer if this persists")
        for _ in range(self.checks - 1):
            if cancel.wait(min(0.25, self.quiet / self.checks)):
                raise InterruptedError
            self._guard(job, source, snapshot)
        return snapshot

    def _guard(self, job: Job, source, snapshot) -> None:
        if (os.path.islink(job.path) or _stamp(os.stat(job.path)) != _stamp(snapshot)
                or _stamp(os.fstat(source.fileno())) != _stamp(snapshot)
                or (snapshot.st_size, snapshot.st_mtime_ns) != (job.size, job.mtime_ns)):
            raise FileIssue("Source changed; monitoring will discover its new revision")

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

    def _send(self, job: Job, path: str, kind: str, cancel: ThreadEvent, operation_id: str, before_commit,
              caption_suffix: str = "") -> int:
        size = os.path.getsize(path)
        if not 0 < size <= self.max_bytes:
            raise FileIssue(f"File size {size} B exceeds the configured {self.max_bytes} B limit or is empty", retry=False)
        current = self.db.job(job.id)
        if current.state != "ready":
            raise InterruptedError
        self._job_event(current, state="transferring")
        self.emitter.emit(EventType.UPLOAD_STARTED, path=job.path, filename=Path(job.path).name,
                          file_type=kind, size_bytes=size)
        progress = self._progress(EventType.UPLOAD_PROGRESS, job)
        args = dict(caption=Path(job.path).name + caption_suffix, operation_id=operation_id, before_commit=before_commit,
                    stop_event=cancel, on_progress=lambda sent, total, speed, pct, bar: progress(
                        sent_bytes=sent, total_bytes=total, speed_mb=speed, pct=pct, bar=bar,
                        eta=(total - sent) / (speed * MIB) if speed > 0 else None))
        if kind != "video":
            send = self.bot.send_photo if kind == "image" and size <= self.bot.MAX_PHOTO_BYTES else self.bot.send_document
            return send(path, **args)
        meta = VideoCompressor.get_video_metadata(path)
        with tempfile.TemporaryDirectory(prefix="tgupsend-thumb-") as thumb_dir:
            thumb = VideoCompressor.create_thumbnail(path, thumb_dir, stop_event=cancel)
            return self.bot.send_video(path, video_meta=meta, thumb_path=thumb, **args)

    def _parts_directory(self, job: Job) -> Path:
        return self._parts_root / job.id

    def _work_directory(self, job: Job) -> Path:
        work = self._parts_directory(job)
        if any(path.is_symlink() or getattr(path, "is_junction", lambda: False)()
               for path in (work, work.parent, work.parent.parent)):
            raise FileIssue("Refusing a linked media workspace", retry=False)
        try:
            work.mkdir(parents=True)
        except FileExistsError:
            if not (work / ".tgupsend-owned").is_file():
                raise FileIssue("Existing media workspace has no ownership marker", retry=False) from None
        else:
            (work / ".tgupsend-owned").touch(exist_ok=False)
        return work

    def _save_artifacts(self, job: Job, work: Path, paths: list[str]) -> None:
        manifest = []
        for part in paths:
            actual = Path(part).resolve(strict=True)
            size = actual.stat().st_size
            if not actual.is_relative_to(work.resolve()) or not 0 < size <= self.max_bytes:
                raise FileIssue("Generated media is outside its owned workspace or size limit", retry=False)
            with actual.open("r+b") as stream:
                os.fsync(stream.fileno())
            manifest.append((str(actual), size))
        if not self.db.set_parts(job.id, manifest):
            raise InterruptedError

    def _send_parts(self, job: Job, verify, cancel: ThreadEvent) -> None:
        self._state(job, "ready")
        parts = self.db.parts(job.id)
        for index, path, size, state, _ in parts:
            if state == "sent":
                continue
            if state != "pending":
                raise DeliveryError("ambiguous", "Segment outcome needs reconciliation; no resend attempted")
            expected = self._parts_directory(job).resolve()
            original = Path(path)
            if original.is_symlink() or not original.resolve().is_relative_to(expected):
                raise FileIssue("Segment is outside its owned workspace", retry=False)
            if original.stat().st_size != size:
                raise FileIssue("Staged segment changed; preserve the original and inspect the manifest", retry=False)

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

    def _process(self, job: Job, cancel: ThreadEvent) -> None:
        work = None
        artifacts = None
        committed = False
        try:
            if not self._watches_source(job.path):
                raise FileIssue("Source no longer belongs to a watched folder", retry=False)
            if self.db.parts(job.id):
                def verify_staged():
                    if self.stop_event.is_set() or cancel.is_set():
                        raise InterruptedError
                self._send_parts(job, verify_staged, cancel)
                return
            if self.stop_event.is_set() or cancel.is_set():
                raise InterruptedError
            self.emitter.emit(EventType.FILE_CHECKING, path=job.path, filename=Path(job.path).name,
                              attempt=job.attempts, size_mb=job.size / MIB)
            with _open_source(job.path) as source:
                snapshot = self._check_source(job, source, cancel)
                self.emitter.emit(EventType.FILE_STABLE, path=job.path, filename=Path(job.path).name)
                kind = self.bot.file_type(job.path)
                if kind == "image" and job.size > self.max_bytes:
                    raise FileIssue(f"Image is above the {self.max_bytes} B upload limit", retry=False)
                digest = self._digest(source, cancel)
                self._guard(job, source, snapshot)
                if job.digest is not None and job.digest != digest:
                    raise FileIssue(SOURCE_CHANGED, retry=False)
                self._state(job, "validating", digest=digest)
                duplicate = self.db.find_duplicate(self.destination, digest, job.id)
                if duplicate is not None:
                    self._confirm(job, duplicate[1])
                    return
                if self.db.has_unsettled_copy(self.destination, digest, job.id):
                    raise FileIssue("An identical file has an unconfirmed delivery; reconcile that operation first")

                def verify():
                    if cancel.is_set() or self.stop_event.is_set():
                        raise InterruptedError
                    self._guard(job, source, snapshot)

                def before_commit():
                    nonlocal committed
                    verify()
                    self._state(job, "uploading")
                    committed = True

                if kind == "video":
                    if job.size > self.max_bytes:
                        self._state(job, "compressing")
                        encoder = self.cfg.get("encoder", "auto")
                        self.emitter.emit(EventType.COMPRESSION_STARTED, path=job.path, filename=Path(job.path).name,
                                          size_mb=job.size / MIB, target_mb=self.target_mb, encoder=encoder)
                        progress = self._progress(EventType.COMPRESSION_PROGRESS, job)
                        work = self._work_directory(job)
                        try:
                            output = VideoCompressor.compress(
                                job.path, target_mb=self.target_mb, max_bytes=self.max_bytes, encoder=encoder, work_root=work,
                                stop_event=cancel, on_progress=lambda pct, speed, eta, bar, **fields: progress(
                                    pct=pct, speed=speed, eta=eta, bar=bar, **fields))
                        except CompressionError as exc:
                            if not self.cfg.get("split_oversize", False) or not getattr(exc, "can_split", False):
                                raise
                            artifacts = VideoCompressor.split(job.path, target_mb=self.target_mb,
                                                             max_bytes=self.max_bytes, encoder=encoder,
                                                             stop_event=cancel, on_progress=None, work_root=work)
                        else:
                            artifacts = [output] if output else None
                        if not artifacts:
                            raise InterruptedError
                        self._state(job, "validating_compression")
                        self.emitter.emit(EventType.COMPRESSION_FINISHED, path=job.path, filename=Path(job.path).name,
                                          compressed_path=artifacts[0],
                                          final_mb=sum(os.path.getsize(p) for p in artifacts) / MIB)
                        verify()
                        self._save_artifacts(job, work, artifacts)
                        for artifact in artifacts:
                            VideoCompressor.release_output(artifact, work_root=work)
                        artifacts = None
                        self._send_parts(job, verify, cancel)
                        return
                    elif not VideoCompressor.validate_for_upload(job.path, stop_event=cancel, max_bytes=self.max_bytes):
                        raise InterruptedError
                elif kind == "image":
                    try:
                        if not VideoCompressor.validate_image(job.path, stop_event=cancel, max_bytes=self.max_bytes):
                            raise InterruptedError
                    except CompressionError as exc:
                        if not is_webp_exif(job.path, str(exc)):
                            raise
                        if job.document_digest != digest:
                            raise FileIssue(WEBP_EXIF, retry=False) from exc
                        try:
                            verified = VideoCompressor.validate_webp_without_exif(
                                source, stop_event=cancel, max_bytes=self.max_bytes,
                            )
                        except CompressionError as failure:
                            if failure.recoverable:
                                raise
                            verified = False
                        verify()
                        if not verified:
                            raise FileIssue("Unsupported or invalid image payload after removing malformed EXIF",
                                            retry=False) from exc
                        kind = "document"
                else:
                    raise FileIssue("Unsupported media type", retry=False)
                verify()
                self._state(job, "ready")
                message_id = self._send(job, job.path, kind, cancel, job.id, before_commit)
                self._confirm(job, message_id)
                self._set_connection("connected")
        except DeliveryError as exc:
            if exc.kind in {"auth", "retry"}:
                self._set_connection("disconnected")
            self._defer_destination(exc.retry_after)
            self._fail(job, str(exc), exc.kind, exc.retry_after)
        except InterruptedError:
            current = self.db.job(job.id)
            if current.state not in {"cancelled", "paused", "sent", "superseded"}:
                kind = "ambiguous" if committed or current.state == "uploading" else "cancelled"
                self._fail(job, "Operation interrupted; original retained", kind)
        except CompressionError as exc:
            self._fail(job, str(exc), "retry" if exc.recoverable else "permanent")
        except FileIssue as exc:
            self._fail(job, str(exc), "retry" if exc.retry else "permanent")
        except OSError as exc:
            current = self.db.job(job.id)
            uncertain = committed or current.state == "uploading"
            if not uncertain and not self.db.parts(job.id) and not os.path.isfile(job.path):
                self._fail(job, SOURCE_UNAVAILABLE, "retry")
            else:
                self._fail(job, f"Source or working disk unavailable ({type(exc).__name__}); check locks and free space",
                           "ambiguous" if uncertain else "retry")
        except Exception as exc:
            logger.error("Job processing raised %s", type(exc).__name__, extra={"operation_id": job.id})
            current = self.db.job(job.id)
            self._fail(job, f"Unexpected processing failure ({type(exc).__name__}); consult diagnostics",
                       "ambiguous" if committed or current.state == "uploading" else "unexpected")
        finally:
            if artifacts:
                for artifact in artifacts:
                    VideoCompressor.release_output(artifact, work_root=work)
            if work is not None and not self.db.parts(job.id):
                self._clear_workspace(work)

    def _fail(self, job: Job, error: str, kind: str, retry_after: float | None = None) -> None:
        if kind == "ambiguous":
            state, due = "ambiguous", None
        elif kind in {"permanent", "auth"}:
            state, due = "permanent_failure", None
        elif kind == "cancelled":
            state, due = "retry", time.time()
        elif job.attempts >= 8 and kind == "unexpected":
            state, due = "recoverable_failure", None
        else:
            state = "retry"
            delay = min(1800, 5 * 2 ** min(job.attempts - 1, 9))
            due = time.time() + max(retry_after or 0, random.uniform(delay / 2, delay))
        if not self.db.update(job.id, state, error=error, next_attempt=due):
            return  # The job was cancelled or superseded before dispatch.
        log = logger.warning if state in {"permanent_failure", "recoverable_failure", "ambiguous"} else logger.info
        log("Queue delivery outcome: %s", state, extra={"operation_id": job.id, "state": state,
            "error": error, "attempt": job.attempts, "next_attempt": due, "size_bytes": job.size})
        self._publish(job.id)
        self.emitter.emit(EventType.UPLOAD_FAILED, path=job.path, filename=Path(job.path).name,
                          error=error, next_attempt=due, state=state)

    def _reconcile(self, job: Job, message_id: int | None = None, *, requested: bool = False) -> None:
        with self._delivery_recovery:
            current = self.db.job(job.id, destination=self.destination)
            if current is None or current.state != "ambiguous" or current.delivery_revision != job.delivery_revision:
                return
            if not self._find_receipt(current, message_id) and requested:
                self._job_event(current, delivery_check=(
                    "Telegram could not verify a match. Open the destination and check the attachment or part. "
                    "If you find it, enter its message ID to verify it. Retry only after you verify it is missing."
                ))

    def _find_receipt(self, job: Job, message_id: int | None) -> bool:
        def receipt(operation_id):
            return self.bot.reconcile(operation_id) if message_id is None else self.bot.reconcile(operation_id, message_id)
        try:
            parts = self.db.parts(job.id)
            for index, _, _, state, _ in parts:
                if state in {"uploading", "ambiguous"}:
                    msg = receipt(f"{job.id}-{index}")
                    if msg and self.db.confirm_part(job.id, index, msg):
                        self._publish(job.id)
                        if self.db.job(job.id).state == "sent":
                            self._finish_parts(job)
                        return True
                    return False
            if parts:
                return False
            msg = receipt(job.id)
            if msg:
                self._confirm(job, msg)
                return True
        except DeliveryError as exc:
            self._defer_destination(exc.retry_after)
            logger.warning("Delivery remains unconfirmed (%s)", exc.kind, extra={"operation_id": job.id})
        return False

    def _defer_destination(self, retry_after: float | None) -> None:
        if retry_after:
            self._flood_until = max(self._flood_until, time.time() + retry_after)
            self.db.defer_destination(self.destination, self._flood_until)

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
            obsolete = job is None or job.state == "sent"
            if obsolete or (work.stat().st_mtime < cutoff and not self.db.parts(work.name)):
                self._clear_workspace(work)

    def _run(self) -> None:
        next_counts = next_reconcile = next_connect = 0.0
        try:
            self.emitter.emit(EventType.STATUS_CHANGED, status="running")
            VideoCompressor.cleanup_orphans()
            self._clean_workspaces()
            jobs = {job.id: job for job in self.list_jobs()}
            for job in self.db.list_jobs(self.destination, limit=-1, states=(*LOCAL_FAILURES, "ambiguous")):
                jobs[job.id] = job
            for job in jobs.values():
                self._job_event(job)
            for folder in {job.folder for job in jobs.values()}:
                self._publish_folder(folder)
            reconcile_offset = 0
            while not self.stop_event.is_set():
                self._wake.clear()
                now = time.monotonic()
                try:
                    if now >= next_counts:
                        counts = self.db.queue_counts(self.destination)
                        self.emitter.emit(EventType.QUEUE_STATUS, counts=counts)
                        next_counts = now + 1
                    if not self.pause_event.is_set() and time.time() >= self._flood_until:
                        if now >= next_connect:
                            connected = self.bot.check_connection(stop_event=self.stop_event)
                            problem = getattr(self.bot, "connection_error", None)
                            self._set_connection("connected" if connected else "disconnected",
                                                 str(problem) if problem else "")
                            if problem:
                                self._defer_destination(problem.retry_after)
                            next_connect = now + (300 if connected or (problem and problem.kind in {"auth", "permanent"}) else 30)
                        if self._connection != "connected":
                            self._wake.wait(1)
                            continue
                        with self._sync:
                            requested = self._reconcile_requested.copy()
                            self._reconcile_requested.clear()
                        if requested or now >= next_reconcile:
                            if requested:
                                candidates = [(self.db.job(job_id), msg) for job_id, msg in requested.items()]
                            else:
                                jobs = self.db.list_jobs(self.destination, limit=1, offset=reconcile_offset,
                                                         states=("ambiguous",))
                                reconcile_offset = reconcile_offset + 1 if jobs else 0
                                candidates = [(job, None) for job in jobs]
                            for job, message_id in candidates:
                                if job is None or job.state != "ambiguous":
                                    continue
                                if self.stop_event.is_set() or self.pause_event.is_set() or time.time() < self._flood_until:
                                    if requested:
                                        with self._sync:
                                            self._reconcile_requested.setdefault(job.id, message_id)
                                    continue
                                self._reconcile(job, message_id, requested=bool(requested))
                            next_reconcile = now + self.interval
                        if not (self.stop_event.is_set() or self.pause_event.is_set()) and time.time() >= self._flood_until:
                            job = self.db.claim(self.destination)
                            if job:
                                cancel = ThreadEvent()
                                with self._sync:
                                    self._active = (job.id, cancel)
                                try:
                                    self._publish(job.id)
                                    self._process(job, cancel)
                                finally:
                                    with self._sync:
                                        self._active = None
                                if self._connection != "connected":
                                    next_connect = min(next_connect, time.monotonic() + 1)
                                self.stop_event.wait(self.delay)
                                continue
                except Exception as exc:
                    logger.error("Delivery loop recovered from %s", type(exc).__name__)
                    if not self.stop_event.is_set():
                        self.db.recover(self.destination)
                    self.stop_event.wait(2)
                self._wake.wait(1)
        finally:
            self.stop_event.set()
            self._scan_wake.set()
            if self._discovery is not None:
                self._discovery.join()
            self._close()
            self.emitter.emit(EventType.STATUS_CHANGED, status="stopped")

    def list_jobs(self):
        return self.db.list_jobs(self.destination, limit=1000) if self.db is not None else []

    def retry_job(self, job_id: str) -> bool:
        return self._control(self.db.retry_job, job_id) if self.db else False

    def retry_unconfirmed(self, job_id: str, revision: int) -> bool:
        if not self.db or type(revision) is not int or revision < 0:
            return False
        with self._delivery_recovery:
            applied = self.db.retry_unconfirmed(job_id, self.destination, revision)
            if applied:
                with self._sync:
                    self._reconcile_requested.pop(job_id, None)
                self._publish(job_id)
                self._wake.set()
            return applied

    def _watches_source(self, path: str) -> bool:
        resolved = os.path.realpath(path)
        return not is_ignored_path(path, self.ignored_folders) and any(
            _under(path, root) and _under(resolved, os.path.realpath(root)) for root in self.watch_folders
        )

    def recheck_sources(self, job_ids: list[str], *, as_document: bool = False) -> bool:
        """Recheck local failures only; the sender still validates every queued file."""
        if self.db is None:
            return False
        applied = False
        for job_id in job_ids:
            job = self.db.job(job_id, destination=self.destination)
            if (job is None or job.state not in LOCAL_FAILURES or self.db.parts(job_id)
                    or not self._watches_source(job.path)):
                continue
            if as_document and not is_webp_exif(job.path, job.error or ""):
                continue
            applied |= self._recheck_source(job, as_document)
        if applied:
            self._wake.set()
        return applied

    def _recheck_source(self, job: Job, as_document: bool) -> bool:
        if not os.path.isdir(job.folder):
            self._job_event(self.db.job(job.id))
            return False
        error = None
        digest = None
        try:
            if os.path.islink(job.path) or not os.path.isfile(job.path):
                raise OSError
            with _open_source(job.path) as source:
                snapshot = os.fstat(source.fileno())
                if (snapshot.st_size, snapshot.st_mtime_ns) != (job.size, job.mtime_ns):
                    # A replacement is discovered under its own identity and never inherits approval.
                    if not as_document:
                        self.notify_many([job.path])
                    return not as_document and self.db.job(job.id).state == "cancelled"
                digest = self._digest(source, self.stop_event) if job.digest or as_document else None
                self._guard(job, source, snapshot)
                if job.digest and digest != job.digest:
                    error = SOURCE_CHANGED
        except InterruptedError:
            return False
        except OSError:
            error = SOURCE_UNAVAILABLE
        except FileIssue as exc:
            error = str(exc)
        if self.db.recheck_source(job, error=error, document_digest=digest if as_document and not error else None):
            self._publish(job.id)
            return error is None
        return False

    def set_job_paused(self, job_id: str, paused: bool) -> bool:
        return self._control(self.db.set_job_paused, job_id, paused) if self.db else False

    def cancel_job(self, job_id: str) -> bool:
        if self.db is None or not self._control(self.db.cancel_job, job_id):
            return False
        with self._sync:
            if self._active and self._active[0] == job_id:
                self._active[1].set()
        return True

    def _control(self, action, job_id: str, *args) -> bool:
        job = self.db.job(job_id)
        if job is None or not action(job_id, *args):
            return False
        self._publish(job_id)
        self._wake.set()
        return True

    def request_reconciliation(self, job_id: str, message_id: int | None = None) -> bool:
        if message_id is not None and (type(message_id) is not int or message_id <= 0):
            return False
        job = self.db.job(job_id, destination=self.destination) if self.db else None
        if job is None or job.state != "ambiguous":
            return False
        with self._sync:
            self._reconcile_requested[job_id] = message_id
        self._wake.set()
        return True

    def pause(self) -> None:
        self.pause_event.set()
        self.emitter.emit(EventType.STATUS_CHANGED, status="paused")

    def resume(self) -> None:
        self.pause_event.clear()
        self._wake.set()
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
            if self._active:
                self._active[1].set()
        self._scan_wake.set()
        self._wake.set()
        if self._worker is not None and self._worker is not current_thread() and self._worker.ident is not None:
            self._worker.join()
        elif self._worker is None or self._worker.ident is None:
            self._close()

    def is_running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def is_paused(self) -> bool:
        return self.pause_event.is_set()
