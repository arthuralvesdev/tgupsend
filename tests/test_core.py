"""
Unit tests and smoke validation for tgupsend core modules.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tgupsend.core.events import EventEmitter, EventType, Event
from tgupsend.core.config import validate_config, load_config, save_config, DEFAULT_CONFIG, get_watch_folders
from tgupsend.core.db import SentFilesDB
from tgupsend.core.readiness import FileReadinessChecker
from tgupsend.core.compressor import format_bar
from tgupsend.core.engine import is_ignored_path, run_initial_scan
from tgupsend.core.autostart import is_autostart_enabled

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


    def test_autostart_reports_registration_in_isolated_home(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            desktop_file = home / ".config" / "autostart" / "tgupsend.desktop"
            with patch("tgupsend.core.autostart.sys.platform", "linux"), patch(
                "tgupsend.core.autostart.Path.home", return_value=home
            ):
                self.assertFalse(is_autostart_enabled())
                desktop_file.parent.mkdir(parents=True)
                desktop_file.write_text("[Desktop Entry]\nType=Application\n", encoding="utf-8")
                self.assertTrue(is_autostart_enabled())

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
    def test_run_initial_scan_recursive_nested_subfolders(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root1 = os.path.join(tmpdir, "watch1")
            sub_a = os.path.join(root1, "sub_a")
            sub_b = os.path.join(root1, "sub_b", "nested")
            ignored_dir = os.path.join(root1, "Screens")
            os.makedirs(sub_a, exist_ok=True)
            os.makedirs(sub_b, exist_ok=True)
            os.makedirs(ignored_dir, exist_ok=True)

            f1 = os.path.join(root1, "root_video.mp4")
            f2 = os.path.join(sub_a, "photo_a.jpg")
            f3 = os.path.join(sub_b, "video_b.mkv")
            f4_ignored = os.path.join(ignored_dir, "ignored.jpg")
            f5_nonmedia = os.path.join(sub_a, "document.txt")
            for f in (f1, f2, f3, f4_ignored, f5_nonmedia):
                Path(f).touch()

            emitter = EventEmitter()
            events = []
            emitter.subscribe(lambda ev: events.append(ev))

            notified_files = []

            class DummyTracker:
                def notify(self, path: str):
                    notified_files.append(os.path.normpath(path))

            db_path = os.path.join(tmpdir, "sent.db")
            db = SentFilesDB(db_path)
            # Mark f2 as already sent
            db.mark_sent(f2)

            class DummyUploader:
                def __init__(self):
                    self.emitter = emitter
                    self.ignored_folders = {"screens"}
                    self.db = db

            uploader = DummyUploader()
            tracker = DummyTracker()

            run_initial_scan(uploader, root1, tracker)

            # Verify that all non-ignored, un-sent media across root and all subdirectories were notified
            self.assertIn(os.path.normpath(f1), notified_files)
            self.assertIn(os.path.normpath(f3), notified_files)
            # f2 was already marked sent
            self.assertNotIn(os.path.normpath(f2), notified_files)
            # f4 is in ignored directory
            self.assertNotIn(os.path.normpath(f4_ignored), notified_files)
            # f5 is not a supported media type
            self.assertNotIn(os.path.normpath(f5_nonmedia), notified_files)
            self.assertEqual(len(notified_files), 2)

            # Verify events
            finished_events = [ev for ev in events if ev.type == EventType.SCAN_FINISHED]
            self.assertEqual(len(finished_events), 1)
            # Total supported non-ignored media files = f1, f2, f3 (3 files)
            self.assertEqual(finished_events[0].get("total"), 3)
            self.assertEqual(finished_events[0].get("skipped"), 1)
            self.assertEqual(finished_events[0].get("pending"), 2)

if __name__ == "__main__":
    unittest.main()
