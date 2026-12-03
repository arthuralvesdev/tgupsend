"""Exact-path upload history, durable jobs and uploader ownership."""

from __future__ import annotations

import errno
import hashlib
import os
import sqlite3
import stat
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class Job:
    id: str
    path: str
    folder: str
    state: str
    attempts: int
    next_attempt: float
    error: str | None
    size: int
    mtime_ns: int
    digest: str | None
    message_id: int | None


QUEUE_PAGE_SIZE = 100
QUEUE_STATES = (
    "waiting", "validating", "compressing", "validating_compression", "ready", "uploading",
    "retry", "paused", "sent", "recoverable_failure", "permanent_failure", "ambiguous", "cancelled",
)
BULK_RETRY_STATES = frozenset(("retry", "recoverable_failure", "permanent_failure"))


def destination_key(cfg: dict) -> str:
    token_id = str(cfg.get("bot_token", "")).partition(":")[0]
    chat = str(cfg.get("chat_id", "")).strip().casefold()
    return hashlib.sha256(f"{token_id}/{chat}".encode()).hexdigest()


@contextmanager
def _read_existing(path: str) -> Iterator[sqlite3.Connection | None]:
    database = Path(path).absolute()
    if not database.is_file():
        yield None
        return
    conn = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        conn.execute("BEGIN")
        yield conn
    finally:
        conn.close()


def read_queue_page(path: str, destination: str, offset: int, text: str, folder: str, state: str):
    """Return one page, filter total, and unfiltered counts in one read snapshot."""
    with _read_existing(path) as conn:
        if conn is None or not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'jobs'").fetchone():
            return [], 0, {}
        where = ["destination = ?"]
        args: list[str] = [destination]
        if state:
            where.append("state = ?")
            args.append(state)
        else:
            where.append("state NOT IN ('sent', 'cancelled')")
        if text:
            conn.create_function("filename_fold", 1, lambda value: os.path.basename(value).casefold(), deterministic=True)
            where.append("instr(filename_fold(path), ?) > 0")
            args.append(text.casefold())
        if folder:
            conn.create_function("fold", 1, str.casefold, deterministic=True)
            where.append("instr(fold(folder), ?) > 0")
            args.append(folder.casefold())
        clause = " AND ".join(where)
        total = conn.execute(f"SELECT count(*) FROM jobs WHERE {clause}", args).fetchone()[0]
        jobs = conn.execute(
            f"SELECT {_JOB_COLUMNS} FROM jobs WHERE {clause} ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (*args, QUEUE_PAGE_SIZE, max(0, offset)),
        )
        counts = dict(conn.execute("SELECT state, count(*) FROM jobs WHERE destination = ? GROUP BY state", (destination,)))
        return [Job(*row) for row in jobs], total, counts


def read_queue_timing(path: str, destination: str) -> tuple[float, float | None]:
    """Read the persisted flood deadline and next claimable retry without opening Telegram."""
    with _read_existing(path) as conn:
        if conn is None or not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'queue_meta'").fetchone():
            return 0.0, None
        flood = conn.execute("SELECT flood_until FROM queue_meta WHERE destination = ?", (destination,)).fetchone()
        retry = conn.execute(
            f"""SELECT min(next_attempt) FROM jobs WHERE destination = ? AND {_CLAIMABLE}
                AND state = 'retry'""",
            (destination,),
        ).fetchone()
        return (flood[0] if flood else 0.0), retry[0]


_JOB_COLUMNS = "id, path, folder, state, attempts, next_attempt, error, size, mtime_ns, digest, message_id"
_STATES = QUEUE_STATES
_ACTIVE = ("validating", "compressing", "validating_compression", "ready")
_PRECOMMIT_FAILURE = {"waiting", "retry", "recoverable_failure", "permanent_failure"}
_TRANSITIONS = {
    "validating": {"validating", "compressing", "ready"} | _PRECOMMIT_FAILURE,
    "compressing": {"compressing", "validating_compression", "ready"} | _PRECOMMIT_FAILURE,
    "validating_compression": {"validating_compression", "ready"} | _PRECOMMIT_FAILURE,
    "ready": {"ready", "uploading"} | _PRECOMMIT_FAILURE,
    # Leaving uploading/ambiguous without a receipt requires verified nonacceptance.
    "uploading": {"ambiguous", "retry", "recoverable_failure", "permanent_failure"},
    "ambiguous": set(),
}
_PENDING = "state IN ('waiting', 'retry')"
_PROTECTED = "(state IN ('uploading', 'ambiguous') OR (committed_parts > 0 AND state <> 'sent'))"
_CLAIMABLE = f"""
    jobs.{_PENDING} AND NOT EXISTS (
        SELECT 1 FROM jobs AS older
        WHERE older.destination = jobs.destination AND older.path = jobs.path AND older.rowid < jobs.rowid
          AND (older.state IN ('uploading', 'ambiguous') OR (older.committed_parts > 0 AND older.state <> 'sent'))
    )
"""


class InstallationBusyError(RuntimeError):
    """Another uploader owns the database or Telegram session."""


class InstallationLock:
    """Hold independent OS locks for the queue and session across uploader lifetime."""

    def __init__(self, db_path: str | os.PathLike[str], session_name: str | os.PathLike[str]):
        session_path = os.fspath(session_name)
        if not session_path.endswith(".session"):
            session_path += ".session"
        self._resources = sorted({os.path.normcase(os.path.realpath(p)) for p in (db_path, session_path)})
        self._stack: ExitStack | None = None

    def acquire(self) -> None:
        if self._stack is not None:
            raise RuntimeError("Installation lock is already held")
        with ExitStack() as stack:
            for path in self._resources:
                # SQLite does not support hardlink aliases (different journal paths).
                try:
                    links = os.stat(path).st_nlink
                except FileNotFoundError:
                    links = 1
                if links > 1:
                    raise ValueError(f"Uploader state file cannot be a hardlink: {path}")
                handle = stack.enter_context(open(path + ".tgupsend.lock", "a+b", buffering=0))
                handle.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    raise InstallationBusyError(f"Uploader already owns {path}") from exc
            self._stack = stack.pop_all()

    def release(self) -> None:
        if self._stack is not None:
            self._stack.close()
            self._stack = None

    def __enter__(self) -> InstallationLock:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class SentFilesDB:
    def __init__(self, db_file: str | os.PathLike[str] = "sent_files.db"):
        self.db_file = os.path.abspath(db_file)
        self._init_db()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_file, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                conn.execute("PRAGMA synchronous=FULL")
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _path_hash(path: str) -> str:
        return hashlib.sha1(path.encode("utf-8", "surrogatepass")).hexdigest()

    @staticmethod
    def _create_history(conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE sent_files (
                file_hash TEXT PRIMARY KEY,
                file_path TEXT,
                sent_at TEXT DEFAULT (datetime('now','localtime')),
                is_legacy INTEGER NOT NULL DEFAULT 1
            )
        """)

    def _migrate_history(self, conn: sqlite3.Connection) -> None:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sent_files)")}
        if not columns:
            self._create_history(conn)
        elif not {"file_hash", "file_path", "sent_at"} <= columns:
            # Keep the original table verbatim. Only migrate known, exact path identities.
            archive = "sent_files_pre_queue"
            while conn.execute("SELECT 1 FROM sqlite_schema WHERE name = ?", (archive,)).fetchone():
                archive += "_"
            conn.execute(f"ALTER TABLE sent_files RENAME TO {archive}")
            self._create_history(conn)
            if "file_path" in columns:
                sent_at = "sent_at" if "sent_at" in columns else "NULL"
                rows = conn.execute(f"SELECT file_path, {sent_at} FROM {archive} WHERE typeof(file_path) = 'text'")
                conn.executemany(
                    """INSERT OR IGNORE INTO sent_files (file_hash, file_path, sent_at)
                       VALUES (?, ?, coalesce(?, datetime('now','localtime')))""",
                    ((self._path_hash(path), path, timestamp) for path, timestamp in rows if path),
                )
        elif "is_legacy" not in columns:
            conn.execute("ALTER TABLE sent_files ADD COLUMN is_legacy INTEGER NOT NULL DEFAULT 1")

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("BEGIN IMMEDIATE")
            self._migrate_history(conn)
            for statement in (
                "CREATE INDEX IF NOT EXISTS sent_exact_path ON sent_files(file_path COLLATE BINARY)",
                """CREATE TABLE IF NOT EXISTS queue_legacy_owner (
                       singleton INTEGER PRIMARY KEY CHECK (singleton = 1), destination TEXT NOT NULL
                   )""",
                """CREATE TABLE IF NOT EXISTS queue_legacy_generations (
                       path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL
                   )""",
                """CREATE TABLE IF NOT EXISTS queue_meta (
                       destination TEXT PRIMARY KEY, flood_until REAL NOT NULL
                   )""",
                f"""CREATE TABLE IF NOT EXISTS jobs (
                        id TEXT PRIMARY KEY, destination TEXT NOT NULL, path TEXT NOT NULL, folder TEXT NOT NULL,
                        state TEXT NOT NULL CHECK (state IN {_STATES!r}), attempts INTEGER NOT NULL DEFAULT 0,
                        next_attempt REAL NOT NULL, error TEXT, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
                        digest TEXT, message_id INTEGER, paused_from TEXT, committed_parts INTEGER NOT NULL DEFAULT 0,
                        UNIQUE (destination, path, size, mtime_ns)
                    )""",
                f"""CREATE INDEX IF NOT EXISTS jobs_due ON jobs(destination, next_attempt) WHERE {_PENDING}""",
                "CREATE INDEX IF NOT EXISTS jobs_by_state ON jobs(destination, state)",
                "CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(destination)",
                "CREATE INDEX IF NOT EXISTS jobs_by_folder ON jobs(destination, folder, state)",
                """CREATE INDEX IF NOT EXISTS jobs_confirmed_digest ON jobs(destination, digest, message_id)
                   WHERE state = 'sent' AND message_id IS NOT NULL""",
                """CREATE INDEX IF NOT EXISTS jobs_unsettled_digest ON jobs(destination, digest)
                   WHERE state IN ('uploading', 'ambiguous') OR (committed_parts > 0 AND state <> 'sent')""",
                """CREATE TABLE IF NOT EXISTS job_parts (
                       job_id TEXT NOT NULL REFERENCES jobs(id), part_index INTEGER NOT NULL,
                       path TEXT NOT NULL, size INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending'
                           CHECK (state IN ('pending', 'uploading', 'sent')), message_id INTEGER,
                       PRIMARY KEY (job_id, part_index)
                   ) WITHOUT ROWID""",
            ):
                conn.execute(statement)

    def is_sent(self, path: str | os.PathLike[str], destination: str | None = None) -> bool:
        """Check a generation for a chat, or the exact history path without a chat."""
        if destination is not None:
            return self.all_folder_sent(destination, (path,))
        with self._connect() as conn:
            return conn.execute(
                "SELECT 1 FROM sent_files WHERE file_path COLLATE BINARY = ?", (os.path.abspath(path),),
            ).fetchone() is not None

    def all_folder_sent(self, destination: str, paths: Iterable[str | os.PathLike[str]]) -> bool:
        """Check observed generations in one SQLite read snapshot."""
        with self._connect() as conn:
            conn.execute("BEGIN")
            takes_legacy = conn.execute(
                "SELECT 1 FROM queue_legacy_owner WHERE singleton = 1 AND destination = ?", (destination,),
            ).fetchone() is not None
            legacy = """AND NOT EXISTS (
                SELECT 1 FROM queue_legacy_generations AS known
                WHERE known.path = entry.path AND known.size = entry.size AND known.mtime_ns = entry.mtime_ns
            )""" if takes_legacy else ""
            for batch in batched(paths, 256):
                values = []
                for path in batch:
                    absolute = os.path.abspath(path)
                    try:
                        info = os.stat(absolute)
                    except (FileNotFoundError, NotADirectoryError):
                        return False
                    if not stat.S_ISREG(info.st_mode):
                        return False
                    values.extend((absolute, info.st_size, info.st_mtime_ns))
                params = ','.join(['(?, ?, ?)'] * len(batch))
                if conn.execute(
                    f"""WITH requested(path, size, mtime_ns) AS (VALUES {params})
                        SELECT 1 FROM requested AS entry
                        WHERE NOT EXISTS (
                            SELECT 1 FROM jobs WHERE destination = ? AND state = 'sent'
                                AND path = entry.path AND size = entry.size AND mtime_ns = entry.mtime_ns
                        ) {legacy} LIMIT 1""",
                    (*values, destination),
                ).fetchone():
                    return False
            return True

    def _record_history(self, conn: sqlite3.Connection, path: str, *, legacy: bool) -> None:
        conn.execute(
            """INSERT INTO sent_files(file_hash, file_path, is_legacy, sent_at)
               VALUES (?, ?, ?, datetime('now','localtime'))
               ON CONFLICT(file_hash) DO UPDATE SET sent_at = excluded.sent_at
               WHERE sent_files.is_legacy = 0""",
            (self._path_hash(path), path, legacy),
        )

    def mark_sent(self, path: str | os.PathLike[str]) -> None:
        with self._connect() as conn:
            self._record_history(conn, os.path.abspath(path), legacy=True)

    def count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT count(*) FROM sent_files").fetchone()[0]

    def list_sent_paths(self) -> list[str]:
        with self._connect() as conn:
            return [row[0] for row in conn.execute("SELECT file_path FROM sent_files ORDER BY sent_at DESC") if row[0]]

    def list_recent(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT file_hash, file_path, sent_at FROM sent_files ORDER BY sent_at DESC LIMIT ?", (limit,))
            return [dict(row, filename=os.path.basename(row["file_path"] or "")) for row in rows]

    def clear(self) -> None:
        """Clear history display; never discard queue receipts or ambiguous work."""
        with self._connect() as conn:
            conn.execute("DELETE FROM sent_files")
            conn.execute("DELETE FROM queue_legacy_generations")

    def enqueue(self, path: str | os.PathLike[str], destination: str, *, delay: float = 0) -> bool:
        return bool(self.enqueue_many((path,), destination, delay=delay))

    def enqueue_many(
        self, paths: Iterable[str | os.PathLike[str]], destination: str, *, delay: float = 0,
    ) -> int:
        return len(self.enqueue_jobs(paths, destination, delay=delay))

    def enqueue_jobs(
        self, paths: Iterable[str | os.PathLike[str]], destination: str, *, delay: float = 0,
    ) -> list[Job]:
        """Schedule new generations in bounded write transactions without a history scan."""
        inserted_jobs = []
        for batch in batched(paths, 256):
            now = time.time()
            with self._connect(write=True) as conn:
                # History predates destination identity. Bind it once; a config change
                # must never make the first chat's history suppress uploads to another chat.
                conn.execute("INSERT OR IGNORE INTO queue_legacy_owner VALUES (1, ?)", (destination,))
                legacy_owner = conn.execute("SELECT destination FROM queue_legacy_owner WHERE singleton = 1").fetchone()[0]
                for path in batch:
                    path = os.path.abspath(path)
                    # Observe generations in transaction order; a delayed scanner must
                    # not mark work for the current file as superseded by an old stat.
                    try:
                        info = os.stat(path)
                    except OSError:
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    size, mtime_ns = info.st_size, info.st_mtime_ns
                    if destination == legacy_owner:
                        conn.execute(
                            """INSERT OR IGNORE INTO queue_legacy_generations(path, size, mtime_ns)
                               SELECT ?, ?, ? WHERE EXISTS (
                                   SELECT 1 FROM sent_files WHERE file_path COLLATE BINARY = ? AND is_legacy = 1
                               )""",
                            (path, size, mtime_ns, path),
                        )
                        if conn.execute(
                            "SELECT 1 FROM queue_legacy_generations WHERE path = ? AND size = ? AND mtime_ns = ?",
                            (path, size, mtime_ns),
                        ).fetchone():
                            continue
                    job_id = uuid4().hex
                    folder = os.path.dirname(path)
                    due = now + delay
                    inserted = conn.execute(
                        """INSERT INTO jobs(id, destination, path, folder, state, next_attempt, size, mtime_ns)
                           VALUES (?, ?, ?, ?, 'waiting', ?, ?, ?)
                           ON CONFLICT(destination, path, size, mtime_ns) DO NOTHING""",
                        (job_id, destination, path, folder, due, size, mtime_ns),
                    )
                    if inserted.rowcount:
                        inserted_jobs.append(Job(job_id, path, folder, "waiting", 0, due, None, size, mtime_ns, None, None))
                        conn.execute(
                            f"""UPDATE jobs SET state = 'cancelled', error = 'Superseded by a newer file generation'
                                WHERE destination = ? AND path = ? AND rowid < ?
                                  AND state NOT IN ('sent', 'cancelled') AND NOT {_PROTECTED}""",
                            (destination, path, inserted.lastrowid),
                        )
        return inserted_jobs

    def flood_until(self, destination: str) -> float:
        with self._connect() as conn:
            row = conn.execute("SELECT flood_until FROM queue_meta WHERE destination = ?", (destination,)).fetchone()
            return 0.0 if row is None else row[0]

    def defer_destination(self, destination: str, until: float) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO queue_meta(destination, flood_until) VALUES (?, ?)
                   ON CONFLICT(destination) DO UPDATE SET flood_until = max(queue_meta.flood_until, excluded.flood_until)""",
                (destination, until),
            )

    def next_due(self, destination: str) -> float | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT next_attempt FROM jobs WHERE destination = ? AND {_CLAIMABLE} ORDER BY next_attempt LIMIT 1",
                (destination,),
            ).fetchone()
            return None if row is None else row[0]

    def claim(self, destination: str) -> Job | None:
        with self._connect() as conn:
            row = conn.execute(
                f"""UPDATE jobs SET state = 'validating', attempts = attempts + 1
                    WHERE rowid = (
                        SELECT rowid FROM jobs WHERE destination = ? AND {_CLAIMABLE} AND next_attempt <= ?
                        ORDER BY next_attempt, rowid LIMIT 1
                    ) RETURNING {_JOB_COLUMNS}""",
                (destination, time.time()),
            ).fetchone()
            return None if row is None else Job(*row)

    @staticmethod
    def _cancel_if_superseded(conn: sqlite3.Connection, job_id: str) -> None:
        conn.execute(
            f"""UPDATE jobs SET state = 'cancelled', error = 'Superseded by a newer file generation'
                WHERE id = ? AND state NOT IN ('sent', 'cancelled') AND NOT {_PROTECTED}
                  AND EXISTS (
                      SELECT 1 FROM jobs AS newer
                      WHERE newer.destination = jobs.destination AND newer.path = jobs.path AND newer.rowid > jobs.rowid
                  )""",
            (job_id,),
        )

    def update(
        self, job_id: str, state: str, *, error: str | None = None, next_attempt: float | None = None,
        digest: str | None = None, message_id: int | None = None,
    ) -> bool:
        if state not in _STATES:
            raise ValueError(f"Unknown job state: {state}")
        with self._connect(write=True) as conn:
            row = conn.execute("SELECT state FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row or state not in _TRANSITIONS.get(row[0], ()):
                return False
            if (state == "uploading" or (row[0] in {"uploading", "ambiguous"} and state != "ambiguous")) and conn.execute(
                "SELECT 1 FROM job_parts WHERE job_id = ? AND state = ? LIMIT 1",
                (job_id, "pending" if state == "uploading" else "uploading"),
            ).fetchone():
                # Split dispatch/verified nonacceptance uses start_part/reset_part instead.
                return False
            conn.execute(
                """UPDATE jobs SET state = ?, error = ?, next_attempt = coalesce(?, next_attempt),
                   digest = coalesce(?, digest), message_id = coalesce(?, message_id) WHERE id = ?""",
                (state, error, next_attempt, digest, message_id, job_id),
            )
            self._cancel_if_superseded(conn, job_id)
            return True

    def _commit_receipt(self, conn: sqlite3.Connection, job: sqlite3.Row, message_id: int) -> None:
        conn.execute("UPDATE jobs SET state = 'sent', error = NULL, message_id = ? WHERE id = ?", (message_id, job["id"]))
        self._record_history(conn, job["path"], legacy=False)

    def confirm(self, job_id: str, message_id: int) -> bool:
        if type(message_id) is not int or message_id <= 0:
            return False
        with self._connect(write=True) as conn:
            row = conn.execute("SELECT id, destination, path, state, digest, message_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return False
            if row["state"] == "sent":
                return row["message_id"] == message_id
            if conn.execute("SELECT 1 FROM job_parts WHERE job_id = ? LIMIT 1", (job_id,)).fetchone():
                return False
            if row["state"] not in {"uploading", "ambiguous"}:
                if row["state"] not in {"validating", "ready"} or not conn.execute(
                    """SELECT 1 FROM jobs WHERE destination = ? AND digest = ? AND state = 'sent'
                       AND message_id = ? LIMIT 1""",
                    (row["destination"], row["digest"], message_id),
                ).fetchone():
                    return False
            self._commit_receipt(conn, row, message_id)
            return True

    def recover(self, destination: str) -> int:
        """Recover interrupted work without moving the due time of an existing retry."""
        with self._connect() as conn:
            return conn.execute(
                f"""UPDATE jobs SET state = CASE state WHEN 'uploading' THEN 'ambiguous' ELSE 'waiting' END
                    WHERE destination = ? AND state IN {(*_ACTIVE, 'uploading')!r}""",
                (destination,),
            ).rowcount

    def job(self, job_id: str) -> Job | None:
        with self._connect() as conn:
            row = conn.execute(f"SELECT {_JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return None if row is None else Job(*row)

    def list_jobs(
        self, destination: str, limit: int = 100, states: Iterable[str] | None = None, *, offset: int = 0,
    ) -> list[Job]:
        selected = (states,) if isinstance(states, str) else () if states is None else tuple(states)
        if states is not None and not selected:
            return []
        where = f" AND state IN ({','.join('?' for _ in selected)})" if selected else ""
        with self._connect() as conn:
            return [Job(*row) for row in conn.execute(
                f"SELECT {_JOB_COLUMNS} FROM jobs WHERE destination = ?{where} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (destination, *selected, limit, offset),
            )]

    def folder_status(self, destination: str, folder: str | os.PathLike[str]) -> dict[str, int]:
        with self._connect() as conn:
            return dict(conn.execute(
                f"""SELECT state, count(*) FROM jobs WHERE destination = ? AND folder = ?
                   AND ({_PROTECTED} OR NOT EXISTS (
                       SELECT 1 FROM jobs AS newer WHERE newer.destination = jobs.destination
                       AND newer.path = jobs.path AND newer.rowid > jobs.rowid
                   )) GROUP BY state""",
                (destination, os.path.abspath(folder)),
            ).fetchall())

    def queue_counts(self, destination: str) -> dict[str, int]:
        with self._connect() as conn:
            return dict(conn.execute("SELECT state, count(*) FROM jobs WHERE destination = ? GROUP BY state", (destination,)).fetchall())

    def retry_job(self, job_id: str) -> bool:
        with self._connect() as conn:
            return bool(conn.execute(
                """UPDATE jobs SET state = 'retry', next_attempt = ?, error = NULL
                   WHERE id = ? AND state IN ('retry', 'recoverable_failure', 'permanent_failure', 'cancelled')
                   AND NOT EXISTS (
                       SELECT 1 FROM jobs AS newer WHERE newer.destination = jobs.destination
                       AND newer.path = jobs.path AND newer.rowid > jobs.rowid
                   )""",
                (time.time(), job_id),
            ).rowcount)

    def retry_failed_batch(self, destination: str, job_ids: Iterable[str]) -> tuple[str, ...]:
        """Requeue selected current, present, uncommitted failures without changing any other job."""
        ids = tuple(dict.fromkeys(job_ids))
        if not ids:
            return ()
        eligible = []
        with self._connect() as conn:
            for portion in batched(ids, QUEUE_PAGE_SIZE):
                rows = conn.execute(
                    f"""SELECT id, path, size, mtime_ns FROM jobs WHERE destination = ?
                        AND id IN ({','.join('?' for _ in portion)})
                        AND state IN ('retry', 'recoverable_failure', 'permanent_failure')
                        AND committed_parts = 0""",
                    (destination, *portion),
                )
                for job_id, path, size, mtime_ns in rows:
                    try:
                        info = os.stat(path, follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISREG(info.st_mode) and (info.st_size, info.st_mtime_ns) == (size, mtime_ns):
                        eligible.append(job_id)
        if not eligible:
            return ()
        applied = []
        with self._connect(write=True) as conn:
            for portion in batched(eligible, QUEUE_PAGE_SIZE):
                applied.extend(row[0] for row in conn.execute(
                    f"""UPDATE jobs SET state = 'retry', next_attempt = ?, error = NULL
                        WHERE destination = ? AND id IN ({','.join('?' for _ in portion)})
                        AND state IN ('retry', 'recoverable_failure', 'permanent_failure')
                        AND committed_parts = 0
                        AND NOT EXISTS (
                            SELECT 1 FROM jobs AS other WHERE other.destination = jobs.destination
                            AND other.path = jobs.path AND (other.rowid > jobs.rowid OR
                                (other.rowid < jobs.rowid AND (
                                    other.state IN ('uploading', 'ambiguous') OR
                                    (other.committed_parts > 0 AND other.state <> 'sent')
                                )))
                        ) RETURNING id""",
                    (time.time(), destination, *portion),
                ))
        return tuple(applied)

    def set_job_paused(self, job_id: str, paused: bool) -> bool:
        with self._connect() as conn:
            if paused:
                return bool(conn.execute(
                    f"UPDATE jobs SET paused_from = state, state = 'paused' WHERE id = ? AND {_PENDING}", (job_id,),
                ).rowcount)
            return bool(conn.execute(
                "UPDATE jobs SET state = paused_from, paused_from = NULL WHERE id = ? AND state = 'paused'", (job_id,),
            ).rowcount)

    def cancel_job(self, job_id: str) -> bool:
        with self._connect() as conn:
            return bool(conn.execute(
                f"""UPDATE jobs SET state = 'cancelled' WHERE id = ?
                    AND state NOT IN ('sent', 'cancelled') AND NOT {_PROTECTED}""",
                (job_id,),
            ).rowcount)

    def find_duplicate(self, destination: str, digest: str, job_id: str) -> tuple[str, int] | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT id, message_id FROM jobs WHERE destination = ? AND digest = ? AND id <> ?
                   AND state = 'sent' AND message_id IS NOT NULL ORDER BY rowid LIMIT 1""",
                (destination, digest, job_id),
            ).fetchone()
            return None if row is None else (row[0], row[1])

    def has_unsettled_copy(self, destination: str, digest: str, job_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute(
                f"SELECT 1 FROM jobs WHERE destination = ? AND digest = ? AND id <> ? AND {_PROTECTED} LIMIT 1",
                (destination, digest, job_id),
            ).fetchone() is not None

    def set_parts(self, job_id: str, manifest: Sequence[tuple[str, int]]) -> bool:
        """Persist one prepared file or an ordered split manifest before dispatch."""
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for path, size in manifest:
            if type(size) is not int or size <= 0:
                raise ValueError("Part size must be a positive integer byte count")
            resolved = os.path.abspath(path)
            key = os.path.normcase(os.path.realpath(resolved))
            if key in seen:
                raise ValueError("Split parts must have distinct paths")
            seen.add(key)
            normalized.append((resolved, size))
        if not normalized:
            raise ValueError("An artifact manifest may not be empty")
        with self._connect(write=True) as conn:
            job = conn.execute("SELECT state FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if job is None or job[0] not in _ACTIVE:
                return False
            stored = conn.execute("SELECT path, size FROM job_parts WHERE job_id = ? ORDER BY part_index", (job_id,)).fetchall()
            if stored:
                if [tuple(row) for row in stored] != normalized:
                    raise ValueError("Cannot replace a persisted split manifest")
                return True
            for path, size in normalized:
                info = os.stat(path)
                if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                    raise ValueError(f"Part does not match its byte size: {path}")
            conn.executemany(
                "INSERT INTO job_parts(job_id, part_index, path, size) VALUES (?, ?, ?, ?)",
                ((job_id, index, path, size) for index, (path, size) in enumerate(normalized)),
            )
            return True

    def parts(self, job_id: str) -> list[tuple[int, str, int, str, int | None]]:
        with self._connect() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT part_index, path, size, state, message_id FROM job_parts WHERE job_id = ? ORDER BY part_index",
                (job_id,),
            )]

    def start_part(self, job_id: str, index: int) -> bool:
        with self._connect(write=True) as conn:
            job = conn.execute("SELECT state, committed_parts FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if job is None or job[0] != "ready" or job[1] != index:
                return False
            if not conn.execute(
                "UPDATE job_parts SET state = 'uploading' WHERE job_id = ? AND part_index = ? AND state = 'pending'",
                (job_id, index),
            ).rowcount:
                return False
            conn.execute("UPDATE jobs SET state = 'uploading' WHERE id = ?", (job_id,))
            return True

    def confirm_part(self, job_id: str, index: int, message_id: int) -> bool:
        if type(message_id) is not int or message_id <= 0:
            return False
        with self._connect(write=True) as conn:
            part = conn.execute("SELECT state, message_id FROM job_parts WHERE job_id = ? AND part_index = ?", (job_id, index)).fetchone()
            if part is None:
                return False
            if part[0] == "sent":
                return part[1] == message_id
            job = conn.execute("SELECT id, path, state, committed_parts FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if part[0] != "uploading" or job["state"] not in {"uploading", "ambiguous"} or job["committed_parts"] != index:
                return False
            conn.execute("UPDATE job_parts SET state = 'sent', message_id = ? WHERE job_id = ? AND part_index = ?", (message_id, job_id, index))
            # An active sender immediately advances ready jobs; restart reconciliation
            # has no sender attached, so the next unsent part must be claimable again.
            state = "waiting" if job["state"] == "ambiguous" else "ready"
            conn.execute("UPDATE jobs SET committed_parts = committed_parts + 1, state = ?, error = NULL WHERE id = ?", (state, job_id))
            if not conn.execute("SELECT 1 FROM job_parts WHERE job_id = ? AND part_index = ?", (job_id, index + 1)).fetchone():
                self._commit_receipt(conn, job, message_id)
            return True

    def reset_part(self, job_id: str, index: int) -> bool:
        """Return an in-flight part to pending after verified nonacceptance."""
        with self._connect(write=True) as conn:
            job = conn.execute("SELECT state, committed_parts FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if job is None or job[0] not in {"uploading", "ambiguous"} or job[1] != index:
                return False
            if not conn.execute(
                "UPDATE job_parts SET state = 'pending' WHERE job_id = ? AND part_index = ? AND state = 'uploading'",
                (job_id, index),
            ).rowcount:
                return False
            state = "waiting" if job["state"] == "ambiguous" else "ready"
            conn.execute("UPDATE jobs SET state = ? WHERE id = ?", (state, job_id))
            self._cancel_if_superseded(conn, job_id)
            return True
