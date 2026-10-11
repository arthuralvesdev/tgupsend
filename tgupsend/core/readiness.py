"""
File readiness and integrity verification.
Ensures media files are fully written and complete before processing or uploading.
"""

from __future__ import annotations

import os
import time
import json
import logging
import subprocess
from pathlib import Path
from typing import Optional, Callable, Set
from threading import Event


logger = logging.getLogger("TelegramUploader")


class FileReadinessChecker:
    """
    Ensures that a file is completely written before processing or uploading.

    Sequential checks:
      1. Size remains stable across N readings
      2. mtime is not too recent
      3. ffprobe successfully reads the container (detects missing 'moov' atom in video)
    """

    FFPROBE = "ffprobe"
    SUPPORTED_VIDEO: Set[str] = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}

    def __init__(self, stable_secs: float = 10, checks: int = 3):
        self.stable_secs = stable_secs
        self.checks = max(checks, 1)

    def is_ready(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        if not self._size_stable(path):
            return False
        if not self._mtime_stable(path):
            return False
        if Path(path).suffix.lower() in self.SUPPORTED_VIDEO:
            if not self._ffprobe_ok(path):
                return False
        return True

    def wait_until_ready(
        self,
        path: str,
        max_wait_minutes: int = 120,
        stop_event: Optional[Event] = None,
        on_check: Optional[Callable[[str, int, float], None]] = None,
    ) -> bool:
        """
        Polls until the file passes readiness checks or timeout occurs.
        Respects cooperative cancellation via stop_event.
        """
        deadline = time.time() + (max_wait_minutes * 60)
        attempt = 0

        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                logger.info(f"Readiness check cancelled: {Path(path).name}")
                return False

            attempt += 1
            if self.is_ready(path):
                if attempt > 1:
                    logger.info(f"File ready after {attempt} checks: {Path(path).name}")
                return True

            size_mb = os.path.getsize(path) / 1024 / 1024 if os.path.exists(path) else 0.0
            logger.info(f"Waiting [{attempt}]: {Path(path).name} ({size_mb:.0f} MB) ...")

            if on_check is not None:
                try:
                    on_check(path, attempt, size_mb)
                except Exception:
                    pass

            # Sleep in small slices if stop_event provided
            sleep_duration = self.stable_secs
            if stop_event is not None:
                if stop_event.wait(timeout=sleep_duration):
                    return False
            else:
                time.sleep(sleep_duration)

        logger.error(f"Timeout waiting for file: {Path(path).name}")
        return False

    def _size_stable(self, path: str) -> bool:
        try:
            prev = os.path.getsize(path)
            if prev == 0:
                return False
            interval = self.stable_secs / max(self.checks, 1)
            for _ in range(self.checks - 1):
                time.sleep(interval)
                curr = os.path.getsize(path)
                if curr != prev:
                    return False
                prev = curr
            return True
        except OSError:
            return False

    def _mtime_stable(self, path: str) -> bool:
        try:
            return (time.time() - os.path.getmtime(path)) >= self.stable_secs
        except OSError:
            return False

    def _ffprobe_ok(self, path: str) -> bool:
        try:
            r = subprocess.run(
                [
                    self.FFPROBE,
                    "-v", "error",
                    "-select_streams", "v:0",
                    "-show_entries", "stream=codec_name",
                    "-of", "json",
                    path,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if r.returncode != 0:
                return False
            data = json.loads(r.stdout or "{}")
            return len(data.get("streams", [])) > 0
        except Exception:
            return False
