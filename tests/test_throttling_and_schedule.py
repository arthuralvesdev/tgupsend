"""Unit tests for upload bandwidth throttling and time-window scheduling."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QApplication

from tgupsend.core.client import DeliveryError, _UploadRateLimiter
from tgupsend.core.config import (
    DEFAULT_CONFIG,
    is_within_schedule,
    parse_schedule_time,
    seconds_until_schedule_start,
    validate_config,
)
from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestThrottlingAndSchedule(unittest.TestCase):
    def _base_cfg(self) -> dict:
        return {
            **DEFAULT_CONFIG,
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100111111111",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": "/tmp/watch",
        }

    def test_schedule_validation_and_midnight_crossing_windows(self):
        cfg = self._base_cfg()
        self.assertEqual(validate_config(cfg | {"max_upload_kbps": 500, "schedule_enabled": True,
                                                "schedule_start": "22:00", "schedule_end": "06:00"}), [])
        self.assertTrue(any("max_upload_kbps" in e for e in validate_config(cfg | {"max_upload_kbps": -1})))
        self.assertTrue(any("schedule_start" in e for e in validate_config(cfg | {"schedule_start": "25:00"})))
        self.assertTrue(any("schedule_end" in e for e in validate_config(cfg | {"schedule_end": "bad"})))
        self.assertEqual(parse_schedule_time("22:30"), (22, 30))

        # Daytime window 09:00 -> 17:00
        day_cfg = {"schedule_enabled": True, "schedule_start": "09:00", "schedule_end": "17:00"}
        self.assertTrue(is_within_schedule(day_cfg, datetime(2026, 1, 1, 12, 0)))
        self.assertFalse(is_within_schedule(day_cfg, datetime(2026, 1, 1, 8, 30)))
        self.assertEqual(seconds_until_schedule_start(day_cfg, datetime(2026, 1, 1, 8, 30)), 1800.0)

        # Overnight window crossing midnight: 22:00 -> 06:00
        night_cfg = {"schedule_enabled": True, "schedule_start": "22:00", "schedule_end": "06:00"}
        self.assertTrue(is_within_schedule(night_cfg, datetime(2026, 1, 1, 23, 15)))
        self.assertTrue(is_within_schedule(night_cfg, datetime(2026, 1, 2, 2, 0)))
        self.assertTrue(is_within_schedule(night_cfg, datetime(2026, 1, 2, 6, 0)))
        self.assertFalse(is_within_schedule(night_cfg, datetime(2026, 1, 2, 12, 0)))
        self.assertEqual(seconds_until_schedule_start(night_cfg, datetime(2026, 1, 2, 21, 0)), 3600.0)

    def test_token_bucket_throttles_refreshes_heartbeat_and_respects_stop_event(self):
        limiter = _UploadRateLimiter(max_upload_kbps=512)  # 512 KiB/s, capacity 512 KiB
        waits = []

        async def run_throttle():
            # First 512 KiB consumes burst immediately
            await limiter.acquire(512 * 1024, on_wait=lambda: waits.append("beat"))
            t0 = time.monotonic()
            # Next 64 KiB requires ~0.125s wait and triggers heartbeat callback
            await limiter.acquire(64 * 1024, on_wait=lambda: waits.append("beat"))
            return time.monotonic() - t0

        elapsed = asyncio.run(run_throttle())
        self.assertGreaterEqual(elapsed, 0.08)
        self.assertGreaterEqual(len(waits), 1)

        # Stop event cancels waiting immediately
        stop = threading.Event()
        stop.set()
        with self.assertRaises(DeliveryError) as ctx:
            asyncio.run(limiter.acquire(64 * 1024, stop_event=stop))
        self.assertEqual(ctx.exception.kind, "cancelled")

    def test_settings_dialog_loads_and_persists_bandwidth_and_schedule(self):
        self.addCleanup(set_language, get_language())
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._base_cfg() | {
                "watch_folder": tmp,
                "max_upload_kbps": 1024,
                "schedule_enabled": True,
                "schedule_start": "22:00",
                "schedule_end": "06:00",
                "language": "en",
            }
            dialog = SettingsDialog(cfg)
            self.addCleanup(dialog.close)
            self.assertEqual(dialog.spin_max_kbps.value(), 1024)
            self.assertTrue(dialog.chk_schedule_enabled.isChecked())
            self.assertEqual(dialog.input_schedule_start.text(), "22:00")
            self.assertEqual(dialog.input_schedule_end.text(), "06:00")
            self.assertTrue(dialog.input_schedule_start.isEnabled())

            dialog.spin_max_kbps.setValue(0)
            dialog.chk_schedule_enabled.setChecked(False)
            self.assertFalse(dialog.input_schedule_start.isEnabled())
            data = dialog.get_config_dict()
            self.assertEqual(data["max_upload_kbps"], 0)
            self.assertFalse(data["schedule_enabled"])


if __name__ == "__main__":
    unittest.main()
