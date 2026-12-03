"""
Unit tests for MainWindow GUI dashboard.
"""

import os
import sys
import tempfile
import unittest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from tgupsend.core.config import save_config, DEFAULT_CONFIG
from tgupsend.gui.main_window import MainWindow


app = QApplication.instance() or QApplication(sys.argv)


class TestMainWindow(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.config_file = os.path.join(self.tmpdir.name, "test_config.json")
        self.db_file = os.path.join(self.tmpdir.name, "test_sent.db")

        cfg = dict(DEFAULT_CONFIG)
        cfg["db_file"] = self.db_file
        cfg["watch_folder"] = self.tmpdir.name
        save_config(cfg, self.config_file)

        self.window = MainWindow(config_path=self.config_file)

    def tearDown(self):
        self.window.force_quit()
        self.window.worker.shutdown(wait=True)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.tmpdir.cleanup()

    def test_window_initialization(self):
        self.assertIn("tgupsend", self.window.windowTitle())
        self.assertEqual(self.window.bar_upload.value(), 0)
        self.assertEqual(self.window.bar_compression.value(), 0)
        self.assertTrue(self.window.btn_start.isEnabled())

    def test_telemetry_signals_update_ui(self):
        # Test upload progress signal updates UI bar
        self.window.worker.signals.upload_started.emit("/path/vid.mp4", "vid.mp4", "video", 1024 * 1024 * 100)
        self.assertIn("vid.mp4", self.window.lbl_upload_file.text())

        self.window.worker.signals.upload_progress.emit(
            "/path/vid.mp4", "vid.mp4", 50 * 1024 * 1024, 100 * 1024 * 1024, 25.0, 50, "[###---]"
        )
        self.assertEqual(self.window.bar_upload.value(), 50)
        self.assertIn("25.0 MB/s", self.window.lbl_upload_stats.text())

        # Test compression progress signal updates UI bar
        self.window.worker.signals.compression_started.emit("/path/large.mp4", "large.mp4", 2500.0, 1900.0)
        self.assertIn("large.mp4", self.window.lbl_comp_file.text())

        self.window.worker.signals.compression_progress.emit(
            "/path/large.mp4", "large.mp4", 75, "2.4", "ETA: 01m20s", "[#######---]"
        )
        self.assertEqual(self.window.bar_compression.value(), 75)
        self.assertIn("2.4x", self.window.lbl_comp_stats.text())

    def test_log_stream_updates_viewer(self):
        self.window.worker.signals.log_received.emit("INFO", "Smoke test log message", 123456789.0)
        content = self.window.log_viewer.toPlainText()
        self.assertIn("Smoke test log message", content)


if __name__ == "__main__":
    unittest.main()
