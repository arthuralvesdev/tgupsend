"""
SQLite state tracking for sent media files.
"""

from __future__ import annotations

import os
import sqlite3
import hashlib
import logging
from threading import Lock
from typing import List, Dict, Any


logger = logging.getLogger("TelegramUploader")


class SentFilesDB:
    """
    Tracks sent files using SQLite.
    Key: SHA-1 of normalized absolute path — ensures previous upload history
    is recognized upon restarting.
    """

    def __init__(self, db_file: str = "sent_files.db"):
        self.db_file = db_file
        self._lock = Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sent_files (
                    file_hash TEXT PRIMARY KEY,
                    file_path TEXT,
                    sent_at   TEXT DEFAULT (datetime('now','localtime'))
                )
            """)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(sent_files)")}
            if "file_hash" not in cols:
                logger.warning("Legacy database detected. Recreating table...")
                conn.execute("DROP TABLE IF EXISTS sent_files")
                conn.execute("""
                    CREATE TABLE sent_files (
                        file_hash TEXT PRIMARY KEY,
                        file_path TEXT,
                        sent_at   TEXT DEFAULT (datetime('now','localtime'))
                    )
                """)

    def _hash(self, path: str) -> str:
        return hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()

    def is_sent(self, path: str) -> bool:
        with self._lock:
            with self._connect() as conn:
                return conn.execute(
                    "SELECT 1 FROM sent_files WHERE file_hash=?",
                    (self._hash(path),)
                ).fetchone() is not None

    def mark_sent(self, path: str) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO sent_files (file_hash, file_path) VALUES (?,?)",
                    (self._hash(path), os.path.abspath(path))
                )

    def count(self) -> int:
        """Returns the total number of files recorded as sent."""
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) FROM sent_files").fetchone()
                return int(row[0]) if row else 0

    def list_sent_paths(self) -> List[str]:
        """Lists all sent file paths (ordered by most recent first)."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT file_path FROM sent_files ORDER BY sent_at DESC"
                ).fetchall()
                return [r[0] for r in rows if r[0]]

    def list_recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns structured records of recently sent files for UI consumption."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT file_hash, file_path, sent_at FROM sent_files ORDER BY sent_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
                result = []
                for file_hash, file_path, sent_at in rows:
                    result.append({
                        "file_hash": file_hash,
                        "file_path": file_path,
                        "filename": os.path.basename(file_path),
                        "sent_at": sent_at,
                    })
                return result

    def clear(self) -> None:
        """Clears all records to reset tracking."""
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM sent_files")
