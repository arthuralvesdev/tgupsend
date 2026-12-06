"""Exact-path upload history, durable jobs and uploader ownership."""

from __future__ import annotations

import errno
import hashlib
import os
import sqlite3
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from uuid import uuid4

from tgupsend.core.recovery import recovery_options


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
    encoding: str = "direct"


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
    """Return one page, filter total, and the queue snapshot."""
    with _read_existing(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")} if conn is not None else set()
        if not columns:
            return [], 0, {"counts": {}, "encoding_pending": 0, "upload_pending": 0}
        encoding = "encoding" if "encoding" in columns else "'direct'"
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
            f"SELECT {_JOB_COLUMNS}, {encoding} FROM jobs WHERE {clause} ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (*args, QUEUE_PAGE_SIZE, max(0, offset)),
        )
        return [Job(*row) for row in jobs], total, _queue_snapshot(conn, destination, encoding)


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


def read_recovery_page(path: str, destination: str, category: str, offset: int, archive: bool):
    with _read_existing(path) as conn:
        if conn is None or not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'jobs'").fetchone():
            return [], {}, 0
        conn.row_factory = sqlite3.Row
        has_events = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'recovery_events'").fetchone()
        join = """LEFT JOIN recovery_events AS e ON e.id = (
                      SELECT id FROM recovery_events WHERE job_id = j.id AND kind = 'failure' ORDER BY id DESC LIMIT 1
                  )""" if has_events else ""
        fields = ("e.id AS failure_id, e.created, e.stage, e.category, e.error_type, e.message, j.encoding, "
                  "(SELECT max(id) FROM recovery_events WHERE job_id = j.id) AS history_id"
                  if has_events else
                  "NULL AS failure_id, NULL AS created, NULL AS stage, NULL AS category, "
                  "NULL AS error_type, NULL AS message, 'direct' AS encoding, NULL AS history_id")
        active = "state IN ('retry', 'recoverable_failure', 'permanent_failure', 'ambiguous')"
        failed = f"({active} AND (error IS NOT NULL OR state = 'ambiguous'))"
        condition = f"({failed} OR e.id IS NOT NULL)" if has_events else failed
        if not archive:
            condition += f" AND {active}"
        cte = f"""WITH issues AS (
            SELECT j.id, j.path, j.folder, j.state, j.attempts, j.next_attempt, j.committed_parts,
                   {fields}, j.error
            FROM jobs AS j {join} WHERE j.destination = ? AND {condition}
        )"""
        cat = "CASE WHEN state = 'ambiguous' THEN 'unconfirmed' ELSE coalesce(category, 'unknown') END"
        counts = dict(conn.execute(f"{cte} SELECT {cat}, count(*) FROM issues GROUP BY 1", (destination,)))
        rows = [dict(row) for row in conn.execute(
            f"""{cte} SELECT *, {cat} AS diagnosis FROM issues
                WHERE (? = '' OR {cat} = ?) ORDER BY created DESC, path LIMIT ? OFFSET ?""",
            (destination, category, category, QUEUE_PAGE_SIZE, offset),
        )]
        for row in rows:
            state = "" if row["state"] == "retry" and row["error"] is None else row["state"]
            row["options"] = recovery_options(state, row["stage"], row["diagnosis"],
                                              row["encoding"], row["committed_parts"])
        return rows, counts, counts.get(category, 0) if category else sum(counts.values())


def read_recovery_history(path: str, destination: str, job_id: str) -> list[dict]:
    with _read_existing(path) as conn:
        if conn is None or not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'recovery_events'").fetchone():
            return []
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(
            """SELECT e.* FROM recovery_events AS e JOIN jobs AS j ON j.id = e.job_id
               WHERE j.destination = ? AND e.job_id = ? ORDER BY e.id""", (destination, job_id),
        )]


def _record(conn, job_id, kind, attempt, message, stage=None, category=None, error_type=None):
    conn.execute(
        """INSERT INTO recovery_events(job_id, kind, created, attempt, message, stage, category, error_type)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (job_id, kind, time.time(), attempt, message, stage, category, error_type),
    )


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
_UNFINISHED = "state NOT IN ('sent', 'cancelled')"
_PROTECTED = "(state IN ('uploading', 'ambiguous') OR (committed_parts > 0 AND state <> 'sent'))"
_CLAIMABLE = f"""
    jobs.{_PENDING} AND jobs.size >= 0 AND NOT EXISTS (
        SELECT 1 FROM jobs AS older
        WHERE older.destination = jobs.destination AND older.path = jobs.path AND older.rowid < jobs.rowid
          AND (older.state IN ('uploading', 'ambiguous') OR (older.committed_parts > 0 AND older.state <> 'sent'))
    )
"""


def _queue_snapshot(conn, destination, encoding="encoding"):
    counts: dict[str, int] = {}
    encoding_pending = upload_pending = 0
    for state, phase, count in conn.execute(
        f"""SELECT state, CASE WHEN size < 0 THEN 'scan' ELSE {encoding} END AS phase, count(*)
            FROM jobs WHERE destination = ? GROUP BY state, phase""",
        (destination,),
    ):
        counts[state] = counts.get(state, 0) + count
        if phase != "scan" and state in {"waiting", "retry", "paused"}:
            if phase == "pending":
                encoding_pending += count
            else:
                upload_pending += count
    return {"counts": counts, "encoding_pending": encoding_pending, "upload_pending": upload_pending}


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
                        encoding TEXT NOT NULL DEFAULT 'direct',
                        UNIQUE (destination, path, size, mtime_ns)
                    )""",
                f"""CREATE INDEX IF NOT EXISTS jobs_due ON jobs(destination, next_attempt) WHERE {_PENDING}""",
                "CREATE INDEX IF NOT EXISTS jobs_by_state ON jobs(destination, state)",
                "CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(destination)",
                "CREATE INDEX IF NOT EXISTS jobs_by_folder ON jobs(destination, folder, state)",
                f"""CREATE INDEX IF NOT EXISTS jobs_unfinished ON jobs(destination) WHERE {_UNFINISHED}""",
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
                """CREATE TABLE IF NOT EXISTS recovery_events (
                       id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                       kind TEXT NOT NULL, created REAL NOT NULL, attempt INTEGER NOT NULL,
                       message TEXT NOT NULL, stage TEXT, category TEXT, error_type TEXT
                   )""",
                "CREATE INDEX IF NOT EXISTS recovery_timeline ON recovery_events(job_id, id)",
                """CREATE INDEX IF NOT EXISTS recovery_failures ON recovery_events(job_id, id)
                   WHERE kind = 'failure'""",
            ):
                conn.execute(statement)
            if not any(row[1] == "encoding" for row in conn.execute("PRAGMA table_info(jobs)")):
                conn.execute("ALTER TABLE jobs ADD COLUMN encoding TEXT NOT NULL DEFAULT 'direct'")
                conn.execute("UPDATE jobs SET encoding = 'staged' WHERE id IN (SELECT job_id FROM job_parts)")
            conn.execute(f"""CREATE INDEX IF NOT EXISTS jobs_encoding_due
                              ON jobs(destination, encoding, next_attempt) WHERE {_PENDING}""")
            conn.execute("""CREATE TRIGGER IF NOT EXISTS recovery_confirmed AFTER UPDATE OF state ON jobs
                WHEN new.state = 'sent' AND old.state <> 'sent'
                     AND EXISTS (SELECT 1 FROM recovery_events WHERE job_id = new.id)
                BEGIN
                    INSERT INTO recovery_events(job_id, kind, created, attempt, message)
                    VALUES (new.id, 'sent', (julianday('now') - 2440587.5) * 86400, new.attempts,
                            'Telegram receipt ' || new.message_id || ' confirmed.');
                END""")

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
        needs_encoding: Callable[[str, int], bool] | None = None, stable_for: float = 0,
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
                    except OSError as exc:
                        self._scan_failure(conn, destination, path, exc)
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    self._resolve_scan(conn, destination, path)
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
                    due = max(now + delay, info.st_mtime + stable_for)
                    encoding = "pending" if needs_encoding is not None and needs_encoding(path, size) else "direct"
                    inserted = conn.execute(
                        """INSERT INTO jobs(id, destination, path, folder, state, next_attempt, size, mtime_ns, encoding)
                           VALUES (?, ?, ?, ?, 'waiting', ?, ?, ?, ?)
                           ON CONFLICT(destination, path, size, mtime_ns) DO NOTHING""",
                        (job_id, destination, path, folder, due, size, mtime_ns, encoding),
                    )
                    if inserted.rowcount:
                        inserted_jobs.append(Job(job_id, path, folder, "waiting", 0, due, None, size, mtime_ns,
                                                 None, None, encoding))
                        conn.execute(
                            f"""UPDATE jobs SET state = 'cancelled', error = 'Superseded by a newer file generation'
                                WHERE destination = ? AND path = ? AND rowid < ?
                                  AND state NOT IN ('sent', 'cancelled') AND NOT {_PROTECTED}""",
                            (destination, path, inserted.lastrowid),
                        )
        return inserted_jobs

    @staticmethod
    def _scan_failure(conn, destination: str, path: str, exc: OSError) -> None:
        error_type = type(exc).__name__
        message = exc.strerror or error_type
        job = conn.execute(
            "SELECT id, state, attempts, error FROM jobs WHERE destination=? AND path=? AND size=-1 AND mtime_ns=0",
            (destination, path),
        ).fetchone()
        if job is None:
            job_id, attempt = uuid4().hex, 1
            conn.execute(
                """INSERT INTO jobs(id,destination,path,folder,state,attempts,next_attempt,error,size,mtime_ns)
                   VALUES(?,?,?,?,'permanent_failure',1,?,?,-1,0)""",
                (job_id, destination, path, os.path.dirname(path), time.time(), message),
            )
        else:
            if job["error"] == "Ignored by operator" or (job["state"] == "permanent_failure" and job["error"] == message):
                return
            job_id, attempt = job["id"], job["attempts"] + 1
            conn.execute(
                "UPDATE jobs SET state='permanent_failure',attempts=?,error=? WHERE id=?",
                (attempt, message, job_id),
            )
        _record(conn, job_id, "failure", attempt, message, "scan", "access", error_type)

    def record_scan_failure(self, destination: str, path: str, exc: OSError) -> None:
        with self._connect(write=True) as conn:
            self._scan_failure(conn, destination, path, exc)

    @staticmethod
    def _resolve_scan(conn, destination: str, path: str) -> None:
        row = conn.execute(
            """UPDATE jobs SET state='cancelled',error=NULL
               WHERE destination=? AND path=? AND size=-1 AND state <> 'cancelled' RETURNING id,attempts""",
            (destination, path),
        ).fetchone()
        if row is not None:
            _record(conn, row["id"], "resolved", row["attempts"] + 1, "Source accessible to the scanner.")

    def scan_incidents(self, destination: str, *, retry_only: bool = False) -> set[str]:
        with self._connect() as conn:
            state = "state = 'retry'" if retry_only else "state <> 'cancelled'"
            return {row[0] for row in conn.execute(
                f"SELECT path FROM jobs WHERE destination=? AND size=-1 AND {state}", (destination,),
            )}

    def resolve_scan_incident(self, destination: str, path: str) -> None:
        with self._connect(write=True) as conn:
            self._resolve_scan(conn, destination, path)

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

    def next_upload_folder(self, destination: str, current: str | None) -> str | None:
        """Keep the current folder until every queued file is confirmed or cancelled."""
        with self._connect() as conn:
            if current is not None and conn.execute(
                f"SELECT 1 FROM jobs WHERE destination = ? AND folder = ? AND size >= 0 AND {_UNFINISHED} LIMIT 1",
                (destination, current),
            ).fetchone():
                return current
            row = conn.execute(
                f"SELECT folder FROM jobs WHERE destination = ? AND size >= 0 AND {_UNFINISHED} ORDER BY rowid LIMIT 1",
                (destination,),
            ).fetchone()
            return None if row is None else row[0]

    def classify_encoding(self, destination: str, needs_encoding: Callable[[str, int], bool]) -> None:
        """Reclassify saved, unstaged jobs once at startup using persisted source metadata."""
        with self._connect() as conn:
            conn.create_function("needs_encoding", 2, needs_encoding, deterministic=True)
            conn.execute(
                """UPDATE jobs SET encoding = CASE encoding WHEN 'pending' THEN 'direct' ELSE 'pending' END
                   WHERE destination = ? AND encoding <> 'staged' AND state NOT IN ('sent', 'uploading', 'ambiguous')
                     AND needs_encoding(path, size) <> (encoding = 'pending')""",
                (destination,),
            )

    def claim(
        self, destination: str, *, encoding: bool = False, folder: str | None = None, shuffle: bool = False,
    ) -> Job | None:
        params = [destination, time.time()]
        claimable = f"({_CLAIMABLE})"
        filters = " AND encoding = 'pending'" if encoding else " AND encoding <> 'pending'"
        handoff = ""
        if folder is not None:
            # Rank the actual head of this folder, even if the encoder owns it.
            claimable += " OR (encoding = 'pending' AND state IN ('validating', 'compressing', 'validating_compression'))"
            filters = " AND folder = ?"
            handoff = " AND encoding <> 'pending'"
            params.append(folder)
        order = "random()" if shuffle else "next_attempt, rowid"
        with self._connect() as conn:
            row = conn.execute(
                f"""UPDATE jobs SET state = 'validating',
                        attempts = attempts + CASE WHEN encoding = 'staged' AND state = 'waiting'
                                                    AND attempts > 0 THEN 0 ELSE 1 END
                    WHERE rowid = (
                        SELECT rowid FROM jobs WHERE destination = ? AND next_attempt <= ? AND size >= 0
                            AND ({claimable}){filters}
                        ORDER BY {order} LIMIT 1
                    ){handoff} RETURNING {_JOB_COLUMNS}, encoding""",
                params,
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
        diagnosis: tuple[str, str, str] | None = None,
    ) -> bool:
        if state not in _STATES:
            raise ValueError(f"Unknown job state: {state}")
        with self._connect(write=True) as conn:
            row = conn.execute("SELECT state, attempts FROM jobs WHERE id = ?", (job_id,)).fetchone()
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
            if error is not None and state in (*BULK_RETRY_STATES, "ambiguous"):
                stage, category, error_type = diagnosis or ("unknown", "unknown", "Unclassified")
                _record(conn, job_id, "failure", row["attempts"], error, stage, category, error_type)
            self._cancel_if_superseded(conn, job_id)
            return True

    def _commit_receipt(self, conn: sqlite3.Connection, job: sqlite3.Row, message_id: int) -> None:
        conn.execute("UPDATE jobs SET state = 'sent', error = NULL, message_id = ? WHERE id = ?", (message_id, job["id"]))
        self._record_history(conn, job["path"], legacy=False)

    def confirm(self, job_id: str, message_id: int) -> bool:
        if type(message_id) is not int or message_id <= 0:
            return False
        with self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT id, destination, path, state, digest, message_id, committed_parts FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return False
            if row["state"] == "sent":
                return row["message_id"] == message_id
            if row["state"] in {"uploading", "ambiguous"}:
                if conn.execute("SELECT 1 FROM job_parts WHERE job_id = ? LIMIT 1", (job_id,)).fetchone():
                    return False
            else:
                if row["committed_parts"] or row["state"] not in {"validating", "ready"} or not conn.execute(
                    """SELECT 1 FROM jobs WHERE destination = ? AND digest = ? AND state = 'sent'
                       AND message_id = ? LIMIT 1""",
                    (row["destination"], row["digest"], message_id),
                ).fetchone():
                    return False
            self._commit_receipt(conn, row, message_id)
            return True

    def recover(self, destination: str, *, job_id: str | None = None) -> int:
        """Recover interrupted work without moving the due time of an existing retry."""
        selected = "" if job_id is None else " AND id = ?"
        params = (destination,) if job_id is None else (destination, job_id)
        with self._connect(write=True) as conn:
            uncertain = conn.execute(
                f"SELECT id,attempts FROM jobs WHERE destination=? AND state='uploading'{selected}", params,
            ).fetchall()
            for job in uncertain:
                _record(conn, job["id"], "failure", job["attempts"], "Interrupted after the Telegram send checkpoint.",
                        "upload", "unconfirmed", "InterruptedDelivery")
            return conn.execute(
                f"""UPDATE jobs SET state = CASE state WHEN 'uploading' THEN 'ambiguous' ELSE 'waiting' END
                    WHERE destination = ? AND state IN {(*_ACTIVE, 'uploading')!r}{selected}""",
                params,
            ).rowcount

    def job(self, job_id: str) -> Job | None:
        with self._connect() as conn:
            row = conn.execute(f"SELECT {_JOB_COLUMNS}, encoding FROM jobs WHERE id = ?", (job_id,)).fetchone()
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
                f"""SELECT {_JOB_COLUMNS}, encoding FROM jobs WHERE destination = ?{where}
                    ORDER BY rowid DESC LIMIT ? OFFSET ?""",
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

    def queue_snapshot(self, destination: str) -> dict:
        with self._connect() as conn:
            return _queue_snapshot(conn, destination)

    def retry_job(self, job_id: str) -> bool:
        with self._connect(write=True) as conn:
            row = conn.execute(
                """UPDATE jobs SET state = 'retry', next_attempt = CASE
                       WHEN EXISTS (SELECT 1 FROM recovery_events AS e WHERE e.id = (
                           SELECT id FROM recovery_events WHERE job_id=jobs.id AND kind='failure' ORDER BY id DESC LIMIT 1
                       ) AND e.category='rate_limit') THEN max(next_attempt, ?) ELSE ? END,
                       error = NULL
                   WHERE id = ? AND state IN ('retry', 'recoverable_failure', 'permanent_failure', 'cancelled')
                   AND NOT EXISTS (
                       SELECT 1 FROM jobs AS newer WHERE newer.destination = jobs.destination
                       AND newer.path = jobs.path AND newer.rowid > jobs.rowid AND newer.size >= 0
                   ) RETURNING attempts""",
                (time.time(), time.time(), job_id),
            ).fetchone()
            if row is None:
                return False
            _record(conn, job_id, "retry", row["attempts"], "Queued again from the main queue.")
            return True

    def retry_failed_batch(
        self, destination: str, job_ids: Iterable[str], action: str = "retry",
        needs_encoding: Callable[[str, int], bool] | None = None, *, excluded: set[str] | None = None,
    ) -> tuple[str, ...]:
        """Validate recovery against the current revision and update its lane atomically."""
        applied = []
        for portion in batched(dict.fromkeys(job_ids), QUEUE_PAGE_SIZE):
            with self._connect(write=True) as conn:
                jobs = conn.execute(
                    f"""SELECT j.*, e.stage, e.category, EXISTS (
                            SELECT 1 FROM jobs AS other WHERE other.destination=j.destination AND other.path=j.path
                            AND other.size >= 0 AND (other.rowid > j.rowid OR
                                (other.rowid < j.rowid AND
                                 (other.state IN ('uploading','ambiguous') OR
                                  (other.committed_parts > 0 AND other.state <> 'sent'))))
                        ) AS blocked
                        FROM jobs AS j LEFT JOIN recovery_events AS e ON e.id=(
                            SELECT id FROM recovery_events WHERE job_id=j.id AND kind='failure' ORDER BY id DESC LIMIT 1
                        ) WHERE j.destination=? AND j.id IN ({','.join('?' for _ in portion)})""",
                    (destination, *portion),
                ).fetchall()
                for job in jobs:
                    job_id, attempt = job["id"], job["attempts"]
                    stage = job["stage"] or ("scan" if job["size"] == -1 else "unknown")
                    state = "" if job["state"] == "retry" and job["error"] is None else job["state"]
                    options = recovery_options(state, stage, job["category"], job["encoding"], job["committed_parts"])
                    if action not in options or action == "reconcile" or job["blocked"] or (excluded and job_id in excluded):
                        _record(conn, job_id, "skipped", attempt, f"{action}: no longer eligible or in progress.")
                        continue
                    if action != "ignore" and job["size"] >= 0 and not job["committed_parts"]:
                        try:
                            info = os.stat(job["path"], follow_symlinks=False)
                            present = stat.S_ISREG(info.st_mode) and (info.st_size, info.st_mtime_ns) == (job["size"], job["mtime_ns"])
                        except OSError:
                            present = False
                        if not present and not (action == "retry" and job["encoding"] == "staged"
                                                and not os.path.lexists(job["path"])):
                            _record(conn, job_id, "skipped", attempt, f"{action}: original missing or changed.")
                            continue
                    lane = job["encoding"]
                    if action in {"reencode", "reprocess"}:
                        compress = needs_encoding(job["path"], job["size"]) if needs_encoding else lane != "direct"
                        lane = "pending" if action == "reencode" or compress else "direct"
                        conn.execute("DELETE FROM job_parts WHERE job_id=?", (job_id,))
                        conn.execute("UPDATE jobs SET digest=NULL WHERE id=?", (job_id,))
                    state = "cancelled" if action == "ignore" else "retry"
                    now = time.time()
                    due = max(now, job["next_attempt"]) if job["category"] == "rate_limit" else now
                    conn.execute("UPDATE jobs SET state=?,encoding=?,next_attempt=?,error=? WHERE id=?",
                                 (state, lane, due, "Ignored by operator" if action == "ignore" else None, job_id))
                    _record(conn, job_id, action, attempt, "Ignored without deleting the original." if action == "ignore"
                            else "Queued for scan." if stage == "scan" else f"Queued for {lane} processing.")
                    applied.append(job_id)
        return tuple(applied)

    def record_recovery_check(self, job: Job, message: str) -> None:
        with self._connect(write=True) as conn:
            _record(conn, job.id, "reconcile", job.attempts, message, "upload")

    def recent_failures(self, job_id: str) -> int:
        with self._connect() as conn:
            return conn.execute(
                """SELECT count(*) FROM recovery_events WHERE job_id=? AND kind='failure' AND id > coalesce((
                       SELECT max(id) FROM recovery_events WHERE job_id=? AND kind IN ('retry','reencode','reprocess')
                   ), 0)""", (job_id, job_id),
            ).fetchone()[0]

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
            conn.execute(
                """UPDATE jobs SET state = CASE encoding WHEN 'pending' THEN 'waiting' ELSE state END,
                                   encoding = 'staged', error = NULL WHERE id = ?""",
                (job_id,),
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
