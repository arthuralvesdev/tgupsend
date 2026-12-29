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

    def test_removed_folder_status_clears_card_and_pinned_state(self):
        self.window.tabs.setCurrentIndex(1)
        emitter = self.window.worker.emitter
        folder = "/library/deleted-album"
        emitter.emit(EventType.FOLDER_STATUS, folder=folder, status="waiting",
                     counts={"waiting": 2}, paused=False, preferred=True, manual_preferred=True)
        self.assertIn(folder, self.window._folder_cards)
        self.assertEqual(self.window._pinned_folder, folder)

        emitter.emit(EventType.FOLDER_STATUS, folder=folder, status="removed",
                     counts={}, paused=False, preferred=False, manual_preferred=False, removed=True)
        self.assertNotIn(folder, self.window._folder_cards)
        self.assertNotIn(folder, self.window._folder_payloads)
        self.assertIsNone(self.window._pinned_folder)

    def test_rescan_button_prunes_missing_jobs_when_stopped(self):
        from tgupsend.core.db import SentFilesDB, destination_key

        watch = Path(self.window._runtime_cfg["watch_folder"])
        deleted_dir = watch / "gone"
        deleted_dir.mkdir()
        media = deleted_dir / "clip.jpg"
        media.write_bytes(b"img")
        db = SentFilesDB(self.window._runtime_cfg["db_file"])
        dest = destination_key(self.window._runtime_cfg)
        job, = db.enqueue_jobs([str(media)], dest)
        media.unlink()
        deleted_dir.rmdir()

        finished = []
        self.window.worker.rescan_finished.connect(lambda *args: finished.append(args))
        self.window.btn_rescan.click()
        for _ in range(100):
            QCoreApplication.processEvents()
            if finished:
                break
            import time
            time.sleep(0.02)

        self.assertEqual(finished, [(False, 1, "")])
        self.assertEqual(db.job(job.id).state, "cancelled")
        self.assertTrue(self.window.btn_rescan.isEnabled())
        self.assertTrue(self.window.btn_folders_rescan.isEnabled())

    def test_upload_finished_does_not_emit_tray_notification(self):
        from unittest.mock import MagicMock

        tray = MagicMock()
        tray.isVisible.return_value = True
        self.window.tray = tray
        self.window.worker.signals.upload_finished.emit("/library/clip.mp4", "clip.mp4", 1024)
        tray.notify.assert_not_called()

    def test_upload_failed_shows_folder_diagnosis_reason_and_retry_timing(self):
        from unittest.mock import MagicMock
        from PySide6.QtWidgets import QSystemTrayIcon

        tray = MagicMock()
        tray.isVisible.return_value = True
        self.window.tray = tray
        emitter = self.window.worker.emitter
        path = "/library/author_a/clip.mp4"
        emitter.emit(EventType.UPLOAD_STARTED, path=path, filename="clip.mp4", file_type="video", size_bytes=2048)

        with patch("tgupsend.gui.main_window.time", return_value=100):
            emitter.emit(
                EventType.UPLOAD_FAILED,
                path=path,
                filename="clip.mp4",
                folder="author_a",
                error="Connection reset",
                next_attempt=145,
                state="retry",
                category="connection",
            )
        self.assertEqual(self.window.lbl_upload_context.text(), "Upload Failed — Retrying")
        self.assertIn("Connection: Connection reset", self.window.lbl_upload_stats.text())
        self.assertIn("Retrying in 0:45", self.window.lbl_upload_stats.text())
        title, body, icon_type = tray.notify.call_args.args
        self.assertEqual(title, "Upload Failed — Retrying")
        self.assertIn("📁 author_a · clip.mp4", body)
        self.assertIn("Connection: Connection reset", body)
        self.assertIn("Retrying in 0:45", body)
        self.assertEqual(icon_type, QSystemTrayIcon.Warning)

        tray.notify.reset_mock()
        emitter.emit(
            EventType.UPLOAD_FAILED,
            path=path,
            filename="clip.mp4",
            folder="author_a",
            error="RPC outcome unknown",
            state="ambiguous",
            category="unconfirmed",
        )
        title, body, _ = tray.notify.call_args.args
        self.assertEqual(title, "Upload Not Confirmed")
        self.assertIn("Verify delivery in Error Center", body)
