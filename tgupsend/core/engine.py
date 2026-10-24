"""
Orchestration engine for tgupsend.
Connects Watchdog listeners, FileReadinessChecker, VideoCompressor,
TelegramMTProtoBot, and SQLite tracking via an event-driven lifecycle.
"""

from __future__ import annotations

import os
import time
import logging
from pathlib import Path
from threading import Thread, Lock, Event as ThreadEvent
from typing import Dict, Any, List, Optional, Union, Set

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from tgupsend.core.events import EventEmitter, EventType
from tgupsend.core.config import get_ignored_folders, get_watch_folders
from tgupsend.core.db import SentFilesDB
from tgupsend.core.readiness import FileReadinessChecker
from tgupsend.core.compressor import VideoCompressor
from tgupsend.core.client import TelegramMTProtoBot


logger = logging.getLogger("TelegramUploader")


def is_ignored_path(path: str, ignored_folders: Optional[Set[str]] = None) -> bool:
    """Returns True if the folder itself or any parent directory is in ignored_folders."""
    ignored = ignored_folders if ignored_folders is not None else {"screens"}
    return any(part.lower() in ignored for part in Path(path).parts)


class MediaUploader:
    def __init__(
        self,
        cfg: Dict[str, Any],
        emitter: Optional[EventEmitter] = None,
        stop_event: Optional[ThreadEvent] = None,
        pause_event: Optional[ThreadEvent] = None,
    ):
        self.cfg = cfg
        self.emitter = emitter or EventEmitter()
        self.stop_event = stop_event or ThreadEvent()
        self.pause_event = pause_event or ThreadEvent()
        self.ignored_folders = get_ignored_folders(cfg)

        self.bot = TelegramMTProtoBot(
            token=cfg["bot_token"],
            chat_id=cfg["chat_id"],
            api_id=cfg["telegram_api_id"],
            api_hash=cfg["telegram_api_hash"],
            session_name=cfg.get("telegram_session_name", "telegram_uploader"),
            upload_workers=int(cfg.get("upload_workers", 4)),
        )
        self.db = SentFilesDB(cfg.get("db_file", "sent_files.db"))
        self.checker = FileReadinessChecker(
            stable_secs=float(cfg.get("file_stable_seconds", 10)),
            checks=int(cfg.get("file_stable_checks", 3)),
        )
        self.delay = float(cfg.get("delay_between_uploads", 1))
        self.max_mb = float(cfg.get("max_file_size_mb", 2000))
        self.target_mb = float(cfg.get("target_size_mb", 1900))
        self.encoder = cfg.get("encoder", "auto")

    def upload_folder(self, folder_path: str, relative_name: Optional[str] = None) -> None:
        if self.stop_event.is_set():
            return

        if is_ignored_path(folder_path, self.ignored_folders):
            logger.info(f"Skipping folder '{folder_path}' (ignored by exclusion rule).")
            return

        name = relative_name or os.path.basename(folder_path)
        files = self._list_media(folder_path)
        pending = [f for f in files if not self.db.is_sent(f)]

        if not pending:
            logger.info(f"Folder '{name}': all files already sent, skipping.")
            return

        n_done = len(files) - len(pending)
        logger.info(
            f"=== Folder '{name}' | {len(pending)} pending"
            + (f" | {n_done} already sent" if n_done else "")
            + " ==="
        )

        self.emitter.emit(
            EventType.FOLDER_STARTED,
            folder=folder_path,
            name=name,
            pending_count=len(pending),
            already_sent_count=n_done,
        )

        self.bot.send_message(
            f"📁 Uploading: {name}\n"
            f"📊 {len(pending)} file(s)"
            + (f" ({n_done} already sent)" if n_done else "")
        )
        self._sleep_with_stop(self.delay)

        for fp in pending:
            if self.stop_event.is_set():
                break

            self._wait_if_paused()

            if self.db.is_sent(fp):
                logger.debug(f"Already sent (double-check): {os.path.basename(fp)}")
                continue

            self.upload_file(fp)
            self._sleep_with_stop(self.delay)

        logger.info(f"=== Folder '{name}' completed ===")
        self.bot.send_message(f"✅ Completed: {name}")
        self.emitter.emit(EventType.FOLDER_FINISHED, folder=folder_path, name=name)

    def upload_file(self, path: str) -> bool:
        if self.stop_event.is_set():
            return False

        self._wait_if_paused()

        if is_ignored_path(path, self.ignored_folders):
            logger.debug(f"Skipping file '{path}' (inside ignored folder rule).")
            return False

        if self.db.is_sent(path):
            logger.debug(f"Already sent: {os.path.basename(path)}")
            return True

        ftype = self.bot.file_type(path)
        if ftype == "unknown":
            return False

        filename = os.path.basename(path)
        logger.info(f"Checking integrity: {filename}")
        self.emitter.emit(EventType.FILE_CHECKING, path=path, filename=filename)

        def on_readiness_check(checked_path: str, attempt: int, size_mb: float):
            self.emitter.emit(
                EventType.FILE_CHECKING,
                path=checked_path,
                filename=os.path.basename(checked_path),
                attempt=attempt,
                size_mb=size_mb,
            )

        if not self.checker.wait_until_ready(
            path,
            max_wait_minutes=120,
            stop_event=self.stop_event,
            on_check=on_readiness_check,
        ):
            logger.error(f"File never stabilized: {filename}")
            return False

        self.emitter.emit(EventType.FILE_STABLE, path=path, filename=filename)
        logger.info(f"Uploading {ftype}: {filename}")

        success = (
            self._send_image(path, filename)
            if ftype == "image"
            else self._send_video(path, filename)
        )

        if success:
            self.db.mark_sent(path)
            logger.info(f"Sent: {filename}")
            self.emitter.emit(
                EventType.UPLOAD_FINISHED,
                path=path,
                filename=filename,
                size_bytes=os.path.getsize(path),
            )
        else:
            logger.error(f"Failed: {filename}")
            self.emitter.emit(EventType.UPLOAD_FAILED, path=path, filename=filename)

        return success

    def _send_image(self, path: str, caption: str) -> bool:
        filename = os.path.basename(path)
        self.emitter.emit(
            EventType.UPLOAD_STARTED,
            path=path,
            filename=filename,
            file_type="image",
            size_bytes=os.path.getsize(path),
        )
        if os.path.getsize(path) > self.bot.MAX_PHOTO_BYTES:
            return self.bot.send_document(
                path,
                caption=caption,
                stop_event=self.stop_event,
            )
        return self.bot.send_photo(path, caption=caption)

    def _send_video(self, path: str, caption: str) -> bool:
        size_mb = os.path.getsize(path) / (1024 ** 2)
        actual_path = path
        temp_file = None
        thumb_file = None
        filename = os.path.basename(path)

        if size_mb >= self.max_mb:
            logger.warning(f"Large file: {size_mb:.0f} MB >= {self.max_mb:.0f} MB. Compressing...")
            self.emitter.emit(
                EventType.COMPRESSION_STARTED,
                path=path,
                filename=filename,
                size_mb=size_mb,
                target_mb=self.target_mb,
            )

            def on_compression_progress(pct: int, speed: str, eta_str: str, bar_str: str):
                self.emitter.emit(
                    EventType.COMPRESSION_PROGRESS,
                    path=path,
                    filename=filename,
                    pct=pct,
                    speed=speed,
                    eta=eta_str,
                    bar=bar_str,
                )

            compressed = VideoCompressor.compress(
                path,
                target_mb=self.target_mb,
                encoder=self.encoder,
                on_progress=on_compression_progress,
                stop_event=self.stop_event,
            )
            if compressed:
                actual_path = compressed
                temp_file = compressed
                self.emitter.emit(
                    EventType.COMPRESSION_FINISHED,
                    path=path,
                    filename=filename,
                    compressed_path=compressed,
                    final_mb=os.path.getsize(compressed) / (1024 ** 2),
                )
            else:
                logger.error(f"Compression failed: {filename}")
                return False

        final_mb = os.path.getsize(actual_path) / (1024 ** 2)
        if final_mb >= self.max_mb:
            logger.error(f"Still too large after compression: {final_mb:.0f} MB. Not sent.")
            return False

        video_meta = VideoCompressor.get_video_metadata(actual_path)
        thumb_file = VideoCompressor.create_thumbnail(actual_path, VideoCompressor.TEMP_DIR)

        def on_upload_progress(sent: int, total: int, speed: float, pct: int, bar: str):
            self.emitter.emit(
                EventType.UPLOAD_PROGRESS,
                path=path,
                filename=filename,
                sent_bytes=sent,
                total_bytes=total,
                speed_mb=speed,
                pct=pct,
                bar=bar,
            )

        self.emitter.emit(
            EventType.UPLOAD_STARTED,
            path=path,
            filename=filename,
            file_type="video",
            size_bytes=os.path.getsize(actual_path),
        )

        result = self.bot.send_video(
            actual_path,
            caption=caption,
            thumb_path=thumb_file,
            video_meta=video_meta,
            on_progress=on_upload_progress,
            stop_event=self.stop_event,
        )
        if not result and not self.stop_event.is_set():
            logger.info("send_video failed. Trying send_document...")
            result = self.bot.send_document(
                actual_path,
                caption=caption,
                on_progress=on_upload_progress,
                stop_event=self.stop_event,
            )

        for tmp in (temp_file, thumb_file):
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
        return result

    def _list_media(self, folder: str) -> List[str]:
        supported = self.bot.SUPPORTED_IMAGES | self.bot.SUPPORTED_VIDEOS
        files = []
        try:
            for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
                if entry.is_file() and Path(entry.name).suffix.lower() in supported:
                    if entry.stat().st_size == 0:
                        logger.warning(f"Empty file, ignored: {entry.name}")
                        continue
                    files.append(entry.path)
        except PermissionError as e:
            logger.error(f"Permission denied: {folder}: {e}")
        return files

    def _sleep_with_stop(self, duration: float) -> None:
        step = 0.2
        elapsed = 0.0
        while elapsed < duration and not self.stop_event.is_set():
            time.sleep(min(step, duration - elapsed))
            elapsed += step

    def _wait_if_paused(self) -> None:
        while self.pause_event.is_set() and not self.stop_event.is_set():
            time.sleep(0.5)


class FolderTracker:
    def __init__(
        self,
        uploader: MediaUploader,
        watch_root: Union[str, List[str]],
        idle_secs: float = 0,
        stable_secs: float = 10,
    ):
        self.uploader = uploader
        if isinstance(watch_root, (list, tuple, set)):
            self.watch_roots = [os.path.abspath(r) for r in watch_root if r]
        else:
            self.watch_roots = [os.path.abspath(watch_root)] if watch_root else []
        self.watch_root = self.watch_roots[0] if self.watch_roots else os.path.abspath("./monitorar")
        self.idle_secs = idle_secs
        self.stable_secs = stable_secs
        self.ignored_folders = get_ignored_folders(uploader.cfg)
        self._lock = Lock()
        self._pending: Dict[str, float] = {}

    def notify(self, path: str) -> None:
        if is_ignored_path(path, self.ignored_folders):
            return
        folder = os.path.dirname(path)
        with self._lock:
            self._pending[folder] = time.time()

    def tick(self) -> None:
        now = time.time()
        ready = []
        with self._lock:
            for folder, ts in list(self._pending.items()):
                if now - ts >= self.idle_secs:
                    if self._files_stable(folder):
                        ready.append(folder)
                        del self._pending[folder]
                    else:
                        self._pending[folder] = now

        for folder in ready:
            if not os.path.isdir(folder) or is_ignored_path(folder, self.ignored_folders):
                continue
            rel = None
            for root in self.watch_roots:
                try:
                    diff = os.path.relpath(folder, root)
                    if not diff.startswith(".."):
                        rel = diff if diff != "." else os.path.basename(folder)
                        break
                except ValueError:
                    pass
            if not rel:
                rel = os.path.basename(folder)
            logger.info(f"Folder ready: '{rel}'")
            self.uploader.upload_folder(folder, relative_name=rel)

    def _files_stable(self, folder: str) -> bool:
        supported = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS
        cutoff = time.time() - self.stable_secs
        try:
            for entry in os.scandir(folder):
                if entry.is_file() and Path(entry.name).suffix.lower() in supported:
                    st = entry.stat()
                    if st.st_size == 0 or st.st_mtime > cutoff:
                        return False
        except OSError:
            pass
        return True


class FolderEventHandler(FileSystemEventHandler):
    SUPPORTED = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS

    def __init__(self, tracker: FolderTracker):
        super().__init__()
        self.tracker = tracker

    def on_created(self, event):
        if not event.is_directory:
            self._handle(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self._handle(event.dest_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._handle(event.src_path)

    def _handle(self, path: str):
        if is_ignored_path(path, self.tracker.ignored_folders):
            return
        if Path(path).suffix.lower() in self.SUPPORTED:
            self.tracker.notify(path)


def run_initial_scan(
    uploader: MediaUploader,
    watch_folder: Union[str, List[str]],
    tracker: FolderTracker,
    stop_event: Optional[ThreadEvent] = None,
) -> None:
    """Recursively walks watch folders to identify un-uploaded media."""
    roots = [os.path.abspath(r) for r in ([watch_folder] if isinstance(watch_folder, str) else watch_folder)]
    logger.info(f"Starting initial scan across {len(roots)} folder(s)...")
    uploader.emitter.emit(EventType.SCAN_STARTED, watch_folder=roots[0] if len(roots) == 1 else roots)

    supported = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS
    total = skipped = 0
    ignored = uploader.ignored_folders
    for root_dir in roots:
        if stop_event is not None and stop_event.is_set():
            logger.info("Initial scan cancelled by user stop.")
            return
        if not os.path.isdir(root_dir) or is_ignored_path(root_dir, ignored):
            continue

        for root, dirs, files in os.walk(root_dir):
            if stop_event is not None and stop_event.is_set():
                logger.info("Initial scan cancelled by user stop.")
                return

            dirs[:] = [d for d in dirs if d.lower() not in ignored]
            if is_ignored_path(root, ignored):
                continue
            dirs.sort()

            for fname in sorted(files):
                if Path(fname).suffix.lower() in supported:
                    full = os.path.join(root, fname)
                    total += 1
                    if uploader.db.is_sent(full):
                        skipped += 1
                    else:
                        tracker.notify(full)

    pending = total - skipped
    logger.info(f"Scan: {total} found | {skipped} already sent | {pending} pending.")
    uploader.emitter.emit(
        EventType.SCAN_FINISHED,
        total=total,
        skipped=skipped,
        pending=pending,
    )


class UploaderEngine:
    """
    High-level engine controller managing the lifecycle of tgupsend.
    Provides start(), stop(), pause(), and resume() operations.
    """

    def __init__(self, cfg: Dict[str, Any], emitter: Optional[EventEmitter] = None):
        self.cfg = cfg
        self.emitter = emitter or EventEmitter()
        self.stop_event = ThreadEvent()
        self.pause_event = ThreadEvent()

        self.uploader = MediaUploader(
            cfg=self.cfg,
            emitter=self.emitter,
            stop_event=self.stop_event,
            pause_event=self.pause_event,
        )

        self.watch_folders = get_watch_folders(self.cfg)
        self.watch_folder = self.watch_folders[0] if self.watch_folders else os.path.abspath("./monitorar")
        for folder in self.watch_folders:
            os.makedirs(folder, exist_ok=True)

        self.tracker = FolderTracker(
            uploader=self.uploader,
            watch_root=self.watch_folders,
            idle_secs=float(self.cfg.get("folder_idle_seconds", 0)),
            stable_secs=float(self.cfg.get("file_stable_seconds", 10)),
        )

        self.observer = Observer()
        self._worker_thread: Optional[Thread] = None
        self._running = False

    def connect(self) -> bool:
        """Connects Telegram MTProto client."""
        connected = self.uploader.bot.check_connection()
        if connected:
            self.emitter.emit(
                EventType.STATUS_CHANGED,
                status="connected",
                db_count=self.uploader.db.count(),
            )
        else:
            self.emitter.emit(
                EventType.STATUS_CHANGED,
                status="disconnected",
                error="Could not connect to Telegram",
            )
        return connected

    def start(self) -> None:
        """Starts monitoring and upload processing loop in background thread."""
        if self._running:
            return

        self.stop_event.clear()
        self.pause_event.clear()
        self._running = True

        handler = FolderEventHandler(self.tracker)
        self.observer = Observer()
        for folder in self.watch_folders:
            if os.path.isdir(folder):
                self.observer.schedule(handler, folder, recursive=True)
        self.observer.start()

        # Start initial scan in daemon thread
        Thread(
            target=run_initial_scan,
            args=(self.uploader, self.watch_folders, self.tracker, self.stop_event),
            daemon=True,
        ).start()

        self._worker_thread = Thread(target=self._loop, daemon=True)
        self._worker_thread.start()
        self.emitter.emit(EventType.STATUS_CHANGED, status="running")

    def _loop(self) -> None:
        logger.info("Engine loop started.")
        while not self.stop_event.is_set():
            if not self.pause_event.is_set():
                self.tracker.tick()
            time.sleep(1)
            if not self.observer.is_alive() and not self.stop_event.is_set():
                logger.warning("Observer stopped unexpectedly. Restarting...")
                try:
                    handler = FolderEventHandler(self.tracker)
                    self.observer = Observer()
                    for folder in self.watch_folders:
                        if os.path.isdir(folder):
                            self.observer.schedule(handler, folder, recursive=True)
                    self.observer.start()
                except Exception as e:
                    logger.error(f"Failed to restart observer: {e}")
        logger.info("Engine loop exited.")

    def pause(self) -> None:
        self.pause_event.set()
        self.emitter.emit(EventType.STATUS_CHANGED, status="paused")

    def resume(self) -> None:
        self.pause_event.clear()
        self.emitter.emit(EventType.STATUS_CHANGED, status="running")

    def stop(self) -> None:
        """Gracefully terminates observer, loop, and MTProto connections."""
        if not self._running:
            return

        self._running = False
        self.stop_event.set()

        try:
            self.observer.stop()
            self.observer.join(timeout=5)
        except Exception:
            pass

        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=5)

        self.uploader.bot.close()
        self.emitter.emit(EventType.STATUS_CHANGED, status="stopped")

    def is_running(self) -> bool:
        return self._running

    def is_paused(self) -> bool:
        return self.pause_event.is_set()
