"""Cancellable, read-only library inspection backed by a private SQLite index."""

from __future__ import annotations

import math
import os
import shutil
import sqlite3
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from tgupsend.core.client import TelegramMTProtoBot
from tgupsend.core.compressor import VideoCompressor
from tgupsend.core.config import DEFAULT_CONFIG, PathExclusions, get_ignored_folders, get_watch_folders
from tgupsend.core.db import destination_key, read_rate_samples
from tgupsend.core.queue_eta import QueueEstimator

PAGE_SIZE = 100
_MIB = 1024 ** 2
_SEPARATOR = os.fsencode(os.sep)
_VIDEOS = TelegramMTProtoBot.SUPPORTED_VIDEOS
_SUPPORTED = _VIDEOS | TelegramMTProtoBot.SUPPORTED_IMAGES
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


def _key(path: str) -> bytes:
    return os.fsencode(os.path.normcase(path))


def _descendants(key: bytes) -> tuple[bytes, bytes]:
    prefix = key if key.endswith(_SEPARATOR) else key + _SEPARATOR
    return prefix, prefix[:-1] + bytes((_SEPARATOR[0] + 1,))


def _scope(path: str | None) -> tuple[str, tuple[bytes, ...]]:
    return ("key >= ? AND key < ?", _descendants(_key(path))) if path else ("1", ())


def _cancelled(cancel: Event) -> None:
    if cancel.is_set():
        raise InterruptedError


@dataclass(frozen=True, slots=True)
class PreviewRow:
    path: str
    size: int | None
    status: str
    included: bool
    can_include: bool
    partial: bool = False
    duplicate: str | None = None
    legacy: bool = False


@dataclass(frozen=True, slots=True)
class PreviewSummary:
    files: int
    included: int
    size: int
    counts: dict[str, int]
    duplicates: int
    inaccessible_folders: int
    largest_encode: int
    ready_count: int
    ready_bytes: int
    encoding_count: int
    encoding_bytes: int


@dataclass(frozen=True, slots=True)
class PreviewPage:
    rows: list[PreviewRow]
    row_count: int
    offset: int
    summary: PreviewSummary
    folder_summary: PreviewSummary | None
    history_available: bool
    scratch_bytes: int | None
    scratch_free: int | None
    eta_seconds: float | None
    has_work: bool


class _History:
    """Destination-scoped generations and hashes; older path-only history is just a hint."""

    def __init__(self, conn: sqlite3.Connection | None, destination: str, *, available: bool = True):
        self.conn = conn
        self.destination = destination
        self.available = available
        self.jobs = False
        self.hashes = False
        self.legacy = False
        self.bound_legacy = False
        if conn is None:
            return
        try:
            jobs = self._columns("jobs")
            self.jobs = {"destination", "path", "size", "mtime_ns", "state"} <= jobs
            self.hashes = self.jobs and {"digest", "message_id"} <= jobs
            sent = self._columns("sent_files")
            self.legacy = "file_path" in sent
            self.only_legacy = "AND is_legacy = 1" if "is_legacy" in sent else ""
            if self._columns("queue_legacy_owner"):
                owner = conn.execute("SELECT destination FROM queue_legacy_owner WHERE singleton = 1").fetchone()
                self.legacy = self.legacy and (owner is None or owner[0] == destination)
                self.bound_legacy = (owner is not None and owner[0] == destination
                                     and bool(self._columns("queue_legacy_generations")))
        except sqlite3.Error:
            self.available = False

    def _columns(self, table: str) -> set[str]:
        return {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}

    def file(self, path: str, info: os.stat_result) -> tuple[str | None, str | None, bool]:
        if not self.available or self.conn is None:
            return None, None, False
        conn = self.conn
        size, mtime = info.st_size, info.st_mtime_ns
        try:
            digest = None
            if self.jobs:
                select_digest = "digest" if self.hashes else "NULL"
                row = conn.execute(
                    f"""SELECT state, {select_digest} FROM jobs
                        WHERE destination = ? AND path = ? AND size = ? AND mtime_ns = ?""",
                    (self.destination, path, size, mtime),
                ).fetchone()
                if row:
                    state, digest = row
                    if not (isinstance(digest, str) and len(digest) == 64
                            and all(char in "0123456789abcdef" for char in digest)):
                        digest = None
                    if state == "sent":
                        return "sent", digest, False
                    if digest and conn.execute(
                        """SELECT 1 FROM jobs WHERE destination = ? AND state = 'sent'
                           AND message_id IS NOT NULL AND digest = ? LIMIT 1""",
                        (self.destination, digest),
                    ).fetchone():
                        return "history_duplicate", digest, False
            if self.bound_legacy and conn.execute(
                "SELECT 1 FROM queue_legacy_generations WHERE path = ? AND size = ? AND mtime_ns = ?",
                (path, size, mtime),
            ).fetchone():
                return "sent", digest, True
            legacy = self.legacy and conn.execute(
                f"SELECT 1 FROM sent_files WHERE file_path COLLATE BINARY = ? {self.only_legacy} LIMIT 1", (path,),
            ).fetchone() is not None
            return None, digest, legacy
        except UnicodeEncodeError:
            return None, None, False  # The queue stores history in SQLite TEXT.
        except sqlite3.Error:
            self.available = False
            return None, None, False


@contextmanager
def _read_history(path: Path, destination: str, cancel: Event) -> Iterator[_History]:
    try:
        path.stat()
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
    except FileNotFoundError:
        yield _History(None, destination)
    except (OSError, sqlite3.Error):
        yield _History(None, destination, available=False)
    else:
        with closing(conn):
            conn.set_progress_handler(cancel.is_set, 1000)
            yield _History(conn, destination)


class PreviewIndex:
    """One scan and its selection state, owned by the thread that opened it."""

    def __init__(self, conn: sqlite3.Connection, cfg: dict, cancel: Event, work: str):
        self._conn = conn
        self._cfg = cfg
        self._cancel = cancel
        self._scratch_parent = os.path.normcase(os.path.dirname(work))
        self._scratch_name = os.path.normcase(os.path.basename(work))
        self._estimator = QueueEstimator()
        self._db_path = Path(cfg.get("db_file", DEFAULT_CONFIG["db_file"])).absolute()
        self._history_available = True
        self._total: PreviewSummary | None = None
        self._folder_total: tuple[str, PreviewSummary] | None = None
        self._scratch_free: int | None = None
        self._max_bytes = min(int(float(cfg.get("max_file_size_mb", DEFAULT_CONFIG["max_file_size_mb"])) * _MIB),
                              TelegramMTProtoBot.MAX_FILE_BYTES)
        self._target_bytes = min(int(float(cfg.get("target_size_mb", DEFAULT_CONFIG["target_size_mb"])) * _MIB),
                                 self._max_bytes)
        conn.executescript("""
            CREATE TABLE folders (key BLOB UNIQUE, path BLOB, status TEXT NOT NULL DEFAULT 'folder');
            CREATE TABLE files (
                key BLOB PRIMARY KEY, path BLOB, size INTEGER, status TEXT,
                included INTEGER, needs_encoding INTEGER, digest TEXT, alias TEXT, legacy INTEGER,
                duplicate TEXT
            ) WITHOUT ROWID;
            CREATE TABLE exclusions (key BLOB PRIMARY KEY) WITHOUT ROWID;
        """)
        self._seed = PathExclusions(cfg.get("excluded_paths", []))
        conn.executemany("INSERT INTO exclusions VALUES (?)", ((_key(path),) for path in self._seed.paths))

    def _add_folder(self, path: str) -> None:
        self._conn.execute("INSERT OR IGNORE INTO folders (key, path) VALUES (?, ?)", (_key(path), os.fsencode(path)))

    def _folder_status(self, path: str, status: str) -> None:
        self._conn.execute("UPDATE folders SET status = ? WHERE key = ?", (status, _key(path)))

    def _inspect(self, entry: os.DirEntry, history: _History, cutoff: float) -> None:
        path = entry.path
        size = None
        digest = alias = None
        legacy = False
        needs_encoding = False
        try:
            info = entry.stat(follow_symlinks=False)
            ext = os.path.splitext(entry.name)[1].lower()
            if stat.S_ISREG(info.st_mode):
                size = info.st_size
            if size is None or ext not in _SUPPORTED:
                status = "unsupported"
            else:
                fd = os.open(path, _READ_FLAGS)
                try:
                    opened = os.fstat(fd)
                finally:
                    os.close(fd)
                if not stat.S_ISREG(opened.st_mode) or (
                    opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns
                ) != (info.st_dev, info.st_ino, size, info.st_mtime_ns):
                    status = "recent"
                    size = None
                elif not size:
                    status = "empty"
                else:
                    known_status, digest, legacy = history.file(path, info)
                    if info.st_nlink > 1 and info.st_ino:
                        alias = f"{info.st_dev}:{info.st_ino}:{size}:{info.st_mtime_ns}"
                    if known_status:
                        status = known_status
                    elif size > self._max_bytes and ext not in _VIDEOS:
                        status = "oversize"
                    else:
                        needs_encoding = size > self._max_bytes
                        status = ("recent" if info.st_mtime > cutoff else
                                  "encoding" if needs_encoding else "ready")
        except OSError:
            status = "inaccessible"
        self._conn.execute(
            "INSERT OR IGNORE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (_key(path), os.fsencode(path), size, status, path not in self._seed, needs_encoding, digest, alias, legacy),
        )

    def scan(self, progress: Callable[[int, int], None] | None = None) -> None:
        """Inventory regular files without decoding, hashing, or waiting for readiness."""
        ignored = get_ignored_folders(self._cfg) | {
            Path(VideoCompressor.TEMP_DIR).name.casefold(), ".tgupsend-parts", "temp_compressed",
        }
        for root in get_watch_folders(self._cfg):
            self._add_folder(root)
        conn = self._conn
        quiet = max(0.1, float(self._cfg.get("file_stable_seconds", DEFAULT_CONFIG["file_stable_seconds"])))
        cutoff = time.time() - quiet
        seen_files = seen_folders = after = 0
        report_at = 0.0
        destination = destination_key(self._cfg)
        with _read_history(self._db_path, destination, self._cancel) as history:
            while True:
                _cancelled(self._cancel)
                record = conn.execute(
                    "SELECT rowid, path FROM folders WHERE rowid > ? ORDER BY rowid LIMIT 1", (after,),
                ).fetchone()
                if record is None:
                    break
                after, raw = record
                folder = os.fsdecode(raw)
                seen_folders += 1
                if any(part.casefold() in ignored for part in Path(folder).parts):
                    self._folder_status(folder, "ignored")
                    continue
                contains_scratch = os.path.normcase(folder) == self._scratch_parent
                try:
                    mode = os.stat(folder, follow_symlinks=False).st_mode
                    if stat.S_ISLNK(mode) or os.path.isjunction(folder):
                        self._folder_status(folder, "unsupported")
                        continue
                    with os.scandir(folder) as entries:
                        for entry in entries:
                            _cancelled(self._cancel)
                            if entry.name.casefold() in ignored:
                                continue
                            if contains_scratch and os.path.normcase(entry.name) == self._scratch_name:
                                continue
                            try:
                                is_folder = entry.is_dir(follow_symlinks=False) and not entry.is_junction()
                            except OSError:
                                is_folder = False  # _inspect records an inaccessible entry if stat also fails.
                            if is_folder:
                                self._add_folder(entry.path)
                            else:
                                self._inspect(entry, history, cutoff)
                                seen_files += 1
                            if progress is not None and (now := time.monotonic()) >= report_at:
                                progress(seen_files, seen_folders)
                                report_at = now + 0.2
                except OSError:
                    _cancelled(self._cancel)
                    self._folder_status(folder, "inaccessible")
            self._history_available = history.available
        _cancelled(self._cancel)
        if progress is not None:
            progress(seen_files, seen_folders)
        conn.executescript("""
            CREATE INDEX files_digest ON files(digest) WHERE digest IS NOT NULL;
            CREATE INDEX files_alias ON files(alias) WHERE alias IS NOT NULL;
            UPDATE files AS file SET duplicate = CASE
                WHEN status = 'history_duplicate' THEN 'history'
                WHEN digest IS NOT NULL AND EXISTS (
                    SELECT 1 FROM files WHERE digest = file.digest AND key <> file.key
                ) THEN 'hash'
                WHEN alias IS NOT NULL AND EXISTS (
                    SELECT 1 FROM files WHERE alias = file.alias AND key <> file.key
                ) THEN 'alias'
                END
            WHERE digest IS NOT NULL OR alias IS NOT NULL;
        """)
        _cancelled(self._cancel)
        try:
            samples = read_rate_samples(str(self._db_path), destination)
        except sqlite3.Error:
            return
        for lane, source_bytes, payload_bytes, elapsed in samples:
            if lane == "upload":
                self._estimator.record_upload(payload_bytes, elapsed)
            elif lane == "encoding":
                self._estimator.record_encoding(source_bytes, payload_bytes, elapsed)

    def _read_scratch_free(self) -> None:
        for directory in self._db_path.parents:
            try:
                self._scratch_free = shutil.disk_usage(directory).free
            except FileNotFoundError:
                continue
            except OSError:
                break
            else:
                break

    def _ancestor_excluded(self, path: str) -> bool:
        for parent in Path(path).parents:
            if self._conn.execute("SELECT 1 FROM exclusions WHERE key = ?", (_key(str(parent)),)).fetchone():
                return True
        return False

    def _folder_row(self, path: str, key: bytes, status: str) -> PreviewRow:
        ancestor = self._ancestor_excluded(path)
        own = self._conn.execute("SELECT 1 FROM exclusions WHERE key = ?", (key,)).fetchone() is not None
        partial = not ancestor and not own and self._conn.execute(
            "SELECT 1 FROM exclusions WHERE key >= ? AND key < ? AND key <> ? LIMIT 1",
            (*_descendants(key), key),
        ).fetchone() is not None
        return PreviewRow(path, None, status, not (ancestor or own), not ancestor, partial)

    def _summary(self, folder: str | None) -> PreviewSummary:
        if folder is None and self._total is not None:
            return self._total
        if self._folder_total is not None and self._folder_total[0] == folder:
            return self._folder_total[1]
        scope, args = _scope(folder)
        counts = {}
        files = included = size = duplicates = largest_encode = 0
        ready_count = ready_bytes = encoding_count = encoding_bytes = 0
        for status, count, selected, bytes_, identical, largest, direct_count, direct_size, encode_count, encode_size in (
            self._conn.execute(
                f"""SELECT status, count(*), sum(included), coalesce(sum(size), 0), count(duplicate),
                      coalesce(max(size) FILTER (WHERE included AND needs_encoding), 0),
                      count(size) FILTER (WHERE included AND NOT needs_encoding),
                      coalesce(sum(size) FILTER (WHERE included AND NOT needs_encoding), 0),
                      count(size) FILTER (WHERE included AND needs_encoding),
                      coalesce(sum(size) FILTER (WHERE included AND needs_encoding), 0)
                    FROM files WHERE {scope} GROUP BY status""", args,
            )
        ):
            counts[status] = count
            files += count
            included += selected
            size += bytes_
            duplicates += identical
            largest_encode = max(largest_encode, largest)
            if status in {"ready", "recent", "encoding"}:
                ready_count += direct_count
                ready_bytes += direct_size
                encoding_count += encode_count
                encoding_bytes += encode_size
        inaccessible = self._conn.execute(
            f"SELECT count(*) FROM folders WHERE ({scope} OR key = ?) AND status = 'inaccessible'",
            (*args, _key(folder) if folder else None),
        ).fetchone()[0]
        summary = PreviewSummary(files, included, size, counts, duplicates, inaccessible, largest_encode,
                                 ready_count, ready_bytes, encoding_count, encoding_bytes)
        if folder is None:
            self._total = summary
        else:
            self._folder_total = folder, summary
        return summary

    def page(self, *, folders: bool, folder: str | None = None, offset: int = 0) -> PreviewPage:
        """A bounded page, and totals independent of the visible page."""
        scope, args = _scope(folder)
        summary = self._summary(None)
        folder_summary = self._summary(folder) if folder else None
        rows = []
        if folders:
            total = self._conn.execute("SELECT count(*) FROM folders").fetchone()[0]
        else:
            total = (folder_summary or summary).files
        offset = min(max(offset, 0), max(0, (total - 1) // PAGE_SIZE * PAGE_SIZE))
        if folders:
            for key, raw, status in self._conn.execute(
                "SELECT key, path, status FROM folders ORDER BY key LIMIT ? OFFSET ?", (PAGE_SIZE, offset),
            ):
                rows.append(self._folder_row(os.fsdecode(raw), key, status))
        else:
            for raw, size, status, included, duplicate, legacy in self._conn.execute(
                f"""SELECT path, size, status, included, duplicate, legacy FROM files WHERE {scope}
                    ORDER BY key LIMIT ? OFFSET ?""", (*args, PAGE_SIZE, offset),
            ):
                path = os.fsdecode(raw)
                rows.append(PreviewRow(path, size, status, bool(included), included or not self._ancestor_excluded(path),
                                       duplicate=duplicate, legacy=bool(legacy)))
        scratch = None
        if summary.largest_encode:
            cap = self._max_bytes
            if self._cfg.get("split_oversize") and self._target_bytes:
                parts = math.ceil(summary.largest_encode / (self._target_bytes * 0.9))
                cap *= min(VideoCompressor._MAX_PARTS, max(2, parts))
            scratch = cap + max(64 * _MIB, cap // 4)
            if self._scratch_free is None:
                self._read_scratch_free()
        has_work = bool(summary.ready_count or summary.encoding_count)
        eta = self._estimator.estimate(
            {"ready": summary.ready_count, "ready_bytes": summary.ready_bytes,
             "encoding_waiting": summary.encoding_count, "encoding_bytes": summary.encoding_bytes},
            delay=float(self._cfg.get("delay_between_uploads", DEFAULT_CONFIG["delay_between_uploads"])),
        )["total_eta"] if has_work else None
        return PreviewPage(rows, total, offset, summary, folder_summary, self._history_available,
                           scratch, self._scratch_free, eta, has_work)

    def set_included(self, path: str, *, folder: bool, included: bool) -> None:
        """Set an exact file or an entire subtree; parent exclusions take precedence."""
        if self._ancestor_excluded(path):
            return
        key = _key(path)
        if folder:
            scope, args = _scope(path)
            self._conn.execute(f"DELETE FROM exclusions WHERE key = ? OR ({scope})", (key, *args))
            self._conn.execute(f"UPDATE files SET included = ? WHERE {scope}", (included, *args))
        else:
            self._conn.execute("DELETE FROM exclusions WHERE key = ?", (key,))
            self._conn.execute("UPDATE files SET included = ? WHERE key = ?", (included, key))
        if not included:
            self._conn.execute("INSERT INTO exclusions VALUES (?)", (key,))
        self._conn.commit()
        self._total = self._folder_total = None

    def excluded_paths(self) -> list[str]:
        return [os.fsdecode(key) for key, in self._conn.execute("SELECT key FROM exclusions ORDER BY key")]


@contextmanager
def open_preview(cfg: dict, cancel: Event) -> Iterator[PreviewIndex]:
    """Own the scratch files for the entire interactive preview, even on cancellation."""
    with tempfile.TemporaryDirectory(prefix="tgupsend-preview-") as work:
        with closing(sqlite3.connect(Path(work) / "preview.sqlite3")) as conn:
            conn.execute("PRAGMA journal_mode = OFF")
            conn.execute("PRAGMA temp_store = FILE")
            conn.set_progress_handler(cancel.is_set, 1000)
            yield PreviewIndex(conn, cfg, cancel, work)
