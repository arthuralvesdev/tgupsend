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

    def test_queue_groups_legacy_failures_and_keeps_delivery_recovery_per_item(self):
        window = self.window
        window._running = True
        folder = os.path.join(self.tmpdir.name, "batch")
        for index in range(2):
            filename = f"sample-{index}.webp"
            window.worker.signals.job_changed.emit({
                "id": str(index), "path": os.path.join(folder, filename), "folder": folder,
                "filename": filename, "state": "permanent_failure", "issue": "exif",
                "folder_available": False,
            })
        window.worker.signals.job_changed.emit({
            "id": "ambiguous", "path": os.path.join(folder, "sample.png"), "folder": folder,
            "filename": "sample.png", "state": "ambiguous", "issue": "ambiguous",
            "folder_available": False,
        })
        window._refresh_attention()
        self.assertEqual(window.attention_tree.topLevelItemCount(), 2)
        ambiguous = window.attention_tree.topLevelItem(0)
        exif = window.attention_tree.topLevelItem(1)
        self.assertEqual(exif.childCount(), 2)
        self.assertIn("unavailable", exif.text(2))
        window.attention_tree.setCurrentItem(exif)
        self.assertTrue(window.btn_attention_recheck.isEnabled())
        self.assertFalse(window.btn_attention_document.isEnabled())
        window.attention_tree.setCurrentItem(ambiguous)
        self.assertFalse(window.btn_attention_recheck.isEnabled())
        self.assertFalse(window.btn_retry_unconfirmed.isEnabled())
        window._open_attention_job(ambiguous.child(0))
        self.assertTrue(window.btn_job_reconcile.isEnabled())
        self.assertTrue(window.btn_retry_unconfirmed.isEnabled())

    def test_transfer_and_acknowledgement_have_distinct_labels(self):
        window = self.window
        path = os.path.join(self.tmpdir.name, "sample.png")
        values = {"id": "sample", "path": path, "filename": "sample.png"}
        window.worker.signals.job_changed.emit(values | {"state": "transferring"})
        self.assertEqual(window.table_jobs.item(0, 1).text(), "Uploading")
        window.worker.signals.upload_started.emit(path, "sample.png", "image", 10)
        window.worker.signals.upload_progress.emit(path, "sample.png", 10, 10, 1., 100, "")
        self.assertIn("Uploading", window.lbl_upload_stats.text())
        window.worker.signals.job_changed.emit(values | {"state": "uploading"})
        self.assertEqual(window.table_jobs.item(0, 1).text(), "Waiting for Telegram")
        self.assertEqual(window.lbl_upload_stats.text(), "Waiting for Telegram")
        window.worker.signals.upload_finished.emit(path, "sample.png", 10)
        self.assertEqual(window.lbl_upload_stats.text(), "Delivered")

    def test_log_stream_updates_viewer(self):
        self.window.worker.signals.log_received.emit("INFO", "Smoke test log message", 123456789.0)
        content = self.window.log_viewer.toPlainText()
        self.assertIn("Smoke test log message", content)


if __name__ == "__main__":
    unittest.main()
