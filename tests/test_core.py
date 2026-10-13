"""
Unit tests and smoke validation for tgupsend core modules.
"""

import os
import tempfile
import unittest
from pathlib import Path

from tgupsend.core.events import EventEmitter, EventType, Event
from tgupsend.core.config import validate_config, load_config, save_config, DEFAULT_CONFIG, get_watch_folders
from tgupsend.core.db import SentFilesDB
from tgupsend.core.readiness import FileReadinessChecker
from tgupsend.core.compressor import format_bar
from tgupsend.core.engine import is_ignored_path
from tgupsend.core.autostart import (
    is_autostart_supported,
    is_autostart_enabled,
    set_autostart,
    get_launch_command,
)

class TestCoreModules(unittest.TestCase):

    def test_event_emitter(self):
        emitter = EventEmitter()
        received = []

        def on_event(ev: Event):
            received.append(ev)

        emitter.subscribe(on_event, EventType.UPLOAD_STARTED)
        emitter.emit(EventType.UPLOAD_STARTED, filename="photo.jpg")
        emitter.emit(EventType.UPLOAD_FINISHED, filename="photo.jpg")

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].type, EventType.UPLOAD_STARTED)
        self.assertEqual(received[0].get("filename"), "photo.jpg")

        # Wildcard subscriber
        wildcard_events = []
        emitter.subscribe(lambda ev: wildcard_events.append(ev), None)
        emitter.emit(EventType.STATUS_CHANGED, status="running")
        self.assertEqual(len(wildcard_events), 1)
        self.assertEqual(wildcard_events[0].get("status"), "running")

    def test_sent_files_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test.db")
            db = SentFilesDB(db_path)

            test_file = os.path.join(tmpdir, "sample.mp4")
            Path(test_file).touch()

            self.assertFalse(db.is_sent(test_file))
            self.assertEqual(db.count(), 0)

            db.mark_sent(test_file)
            self.assertTrue(db.is_sent(test_file))
            self.assertEqual(db.count(), 1)

            recent = db.list_recent(limit=10)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]["filename"], "sample.mp4")

            db.clear()
            self.assertFalse(db.is_sent(test_file))
            self.assertEqual(db.count(), 0)

    def test_config_validation(self):
        # Default placeholder config should report errors
        errors = validate_config(DEFAULT_CONFIG)
        self.assertTrue(len(errors) > 0)

        # Valid config
        valid_cfg = {
            "bot_token": "123456:ABC-DEF",
            "chat_id": "-100123456",
            "telegram_api_id": 999999,
            "telegram_api_hash": "abcdef123456",
            "watch_folder": "/valid/path",
        }
        self.assertEqual(len(validate_config(valid_cfg)), 0)

    def test_ignored_path_rule(self):
        self.assertTrue(is_ignored_path("watch/Screens/img.png"))
        self.assertTrue(is_ignored_path("watch/screens/subfolder/vid.mp4"))
        self.assertTrue(is_ignored_path("watch/SCREENS"))
        self.assertFalse(is_ignored_path("watch/Vacation/img.png"))
        self.assertFalse(is_ignored_path("watch/MyScreenshots/img.png"))

        # Test custom ignored_folders
        custom_ignored = {"temp", "previews", ".git"}
        self.assertTrue(is_ignored_path("watch/temp/vid.mp4", custom_ignored))
        self.assertTrue(is_ignored_path("watch/Previews/clip.mov", custom_ignored))
        self.assertTrue(is_ignored_path("watch/.git/config", custom_ignored))
        self.assertFalse(is_ignored_path("watch/Screens/img.png", custom_ignored))
    def test_readiness_checker(self):
        checker = FileReadinessChecker(stable_secs=0.01, checks=2)
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"content")
            fname = f.name

        try:
            self.assertTrue(checker._size_stable(fname))
        finally:
            if os.path.exists(fname):
                os.remove(fname)

    def test_ffprobe_availability_flag(self):
        # Should return boolean without throwing
        available = FileReadinessChecker.is_ffprobe_available()
        self.assertIsInstance(available, bool)
    def test_format_bar(self):
        bar_0 = format_bar(0, 100, width=10)
        self.assertIn("0.0%", bar_0)
        bar_100 = format_bar(100, 100, width=10)
        self.assertIn("100.0%", bar_100)


    def test_autostart_support_and_command(self):
        self.assertTrue(is_autostart_supported())
        cmd = get_launch_command()
        self.assertTrue(len(cmd) > 0)
        initial = is_autostart_enabled()
        try:
            ok = set_autostart(True)
            self.assertTrue(ok)
            self.assertTrue(is_autostart_enabled())
        finally:
            set_autostart(initial)

    def test_multi_watch_folders(self):
        cfg_single = {"watch_folder": "/path/one"}
        self.assertEqual(get_watch_folders(cfg_single), [os.path.abspath("/path/one")])

        cfg_multi_list = {"watch_folders": ["/path/one", "/path/two"]}
        self.assertEqual(
            get_watch_folders(cfg_multi_list),
            [os.path.abspath("/path/one"), os.path.abspath("/path/two")],
        )

        cfg_multi_str = {"watch_folders": "/path/one; /path/two"}
        self.assertEqual(
            get_watch_folders(cfg_multi_str),
            [os.path.abspath("/path/one"), os.path.abspath("/path/two")],
        )

if __name__ == "__main__":
    unittest.main()
