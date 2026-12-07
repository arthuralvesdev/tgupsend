"""Regression tests for queue telemetry in the desktop dashboard."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from tgupsend.core.config import DEFAULT_CONFIG, save_config
from tgupsend.core.events import EventType
from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.main_window import MainWindow


app = QApplication.instance() or QApplication(sys.argv)


class TestDesktopQueue(TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        profile = root / "config.json"
        save_config(DEFAULT_CONFIG | {"language": "en", "watch_folders": [str(root)]}, profile)
        self.window = MainWindow(config_path=str(profile))
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.force_quit()
        self.window.worker.shutdown(wait=True)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_delivery_wait_uses_absolute_deadline_then_reports_encoding_progress(self):
        emitter = self.window.worker.emitter
        path = "/library/Featured/episode.mp4"
        with patch("tgupsend.gui.main_window.time", return_value=100) as clock:
            emitter.emit(EventType.DELIVERY_STATUS, reason="retry", next_path=path, deadline=162)
            self.assertIn("Waiting to retry", self.window.lbl_delivery.text())
            self.assertIn("episode.mp4", self.window.lbl_delivery.text())
            self.assertTrue(self.window.lbl_delivery.text().endswith("1:02"))
            clock.return_value = 163
            self.window._delivery_timer.timeout.emit()
            self.assertTrue(self.window.lbl_delivery.text().endswith("0:00"))

        emitter.emit(EventType.DELIVERY_STATUS, reason="encoding", path=path)
        emitter.emit(EventType.COMPRESSION_STARTED, path=path, filename="episode.mp4")
        emitter.emit(EventType.COMPRESSION_PROGRESS, path=path, pct=41)
        self.assertIn("Encoding: 41%", self.window.lbl_delivery.text())
        self.assertNotIn("Waiting to retry", self.window.lbl_delivery.text())

    def test_loading_a_page_does_not_replace_live_queue_metrics(self):
        emitter = self.window.worker.emitter
        emitter.emit(EventType.STATUS_CHANGED, status="running")
        emitter.emit(EventType.QUEUE_STATUS, total=3, sent=1, ready=2, upload_avg_mbps=2.5, total_eta=90)
        self.window.worker.queue_page_ready.emit(0, [], 0, {"total": 3, "sent": 1, "ready": 2}, "")

        self.assertIn("1/3 sent", self.window.lbl_queue_progress.text())
        self.assertIn("2.50 MiB/s", self.window.lbl_upload_queue.text())
        self.assertIn("total 1:30", self.window.lbl_queue_eta.text())

    def test_folder_paging_keeps_remote_pause_state_and_renders_only_one_page(self):
        self.window.tabs.setCurrentIndex(1)
        emitter = self.window.worker.emitter
        for index in range(60):
            emitter.emit(EventType.FOLDER_STATUS, folder=f"/library/part-{index}", status="waiting",
                         counts={"waiting": index + 1}, paused=index == 59)
        self.assertEqual(self.window._folder_grid.count(), 48)
        self.assertTrue(self.window.btn_folders_next.isEnabled())

        self.window.btn_folders_next.click()
        self.assertIn("61", self.window.lbl_folders_page.text())
        self.assertEqual(self.window._folder_cards["/library/part-59"].status.text(), "Paused")
        self.assertFalse(self.window.btn_folders_next.isEnabled())

        self.window.btn_folders_previous.click()
        self.assertEqual(self.window._folder_grid.count(), 48)
        self.assertNotIn("/library/part-59", self.window._folder_cards)
