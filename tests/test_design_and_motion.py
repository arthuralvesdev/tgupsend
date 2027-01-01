"""Tests for Studio design tokens/themes, motion primitives, animated folder recheck, and Error Center UI."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton, QWidget

from tgupsend.core.config import DEFAULT_CONFIG, save_config
from tgupsend.core.events import EventType
from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.main_window import MainWindow
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.motion import (
    ProgressAnimator,
    RotatingIconController,
    fade_in_widget,
    prefers_reduced_motion,
    set_reduced_motion_override,
)
from tgupsend.gui.studio import (
    CORAL,
    GREEN,
    IOSToggleSwitch,
    PRIMARY,
    SquircleIconBadge,
    apply_theme,
    icon,
    theme_color,
)


app = QApplication.instance() or QApplication(sys.argv)


class TestStudioThemesAndTokens(TestCase):
    def tearDown(self):
        apply_theme(app, "dark")

    def test_theme_tokens_and_oled_true_black(self):
        apply_theme(app, "dark_oled")
        self.assertEqual(theme_color("canvas").name(), "#000000")
        self.assertEqual(app.palette().color(QPalette.Window).name(), "#000000")
        self.assertEqual(theme_color("surface").name(), "#141416")
        self.assertEqual(theme_color("text").name(), "#ffffff")
        self.assertEqual(theme_color("primary").name(), "#0a84ff")
        self.assertEqual(theme_color("green").name(), "#30d158")

        apply_theme(app, "dark")
        self.assertEqual(theme_color("canvas").name(), "#0e0e10")
        self.assertEqual(theme_color("surface").name(), "#1c1c1e")

        apply_theme(app, "light")
        self.assertEqual(theme_color("canvas").name(), "#f2f2f7")
        self.assertEqual(theme_color("surface").name(), "#ffffff")
        self.assertEqual(theme_color("text").name(), "#000000")
        self.assertEqual(theme_color("primary").name(), "#007aff")
        self.assertEqual(theme_color("green").name(), "#34c759")

        qss = app.styleSheet()
        self.assertIn("QTabBar {", qss)
        self.assertIn("border-radius: 16px;", qss)
        self.assertIn("border-radius: 14px;", qss)
        self.assertIn("QFrame#studioIconBadge", qss)
        self.assertIn('rescanning="true"', qss)
        self.assertIn('newFolder="true"', qss)

    def test_ios_toggle_switch_behavior_and_reduced_motion(self):
        self.addCleanup(set_reduced_motion_override, None)
        toggle = IOSToggleSwitch("Notifications")
        self.addCleanup(toggle.deleteLater)
        self.assertFalse(toggle.isChecked())
        self.assertEqual(toggle.thumb_position, 0.0)

        set_reduced_motion_override(True)
        toggle.show()
        toggle.setChecked(True)
        self.assertTrue(toggle.isChecked())
        self.assertEqual(toggle.thumb_position, 1.0)

        toggle.click()
        self.assertFalse(toggle.isChecked())
        self.assertEqual(toggle.thumb_position, 0.0)

        dialog = SettingsDialog(DEFAULT_CONFIG)
        self.addCleanup(dialog.close)
        for widget in (
            dialog.chk_split_oversize,
            dialog.chk_notifications,
            dialog.chk_autostart,
            dialog.chk_start_minimized,
        ):
            self.assertIsInstance(widget, IOSToggleSwitch)

        badge = SquircleIconBadge("upload", PRIMARY)
        self.addCleanup(badge.deleteLater)
        self.assertEqual(badge.objectName(), "studioIconBadge")
        self.assertEqual(badge.property("tone"), PRIMARY)

    def test_unified_vector_icons_render_across_themes(self):
        for theme in ("dark", "dark_oled", "light"):
            apply_theme(app, theme)
            for kind in ("refresh", "play", "pause", "stop", "alert", "folder", "settings", "check"):
                pm = icon(kind, PRIMARY).pixmap(16, 16)
                self.assertFalse(pm.isNull(), f"Icon {kind} failed to render in {theme}")


class TestMotionPrimitives(TestCase):
    def tearDown(self):
        set_reduced_motion_override(None)

    def test_reduced_motion_env_and_override(self):
        with patch.dict(os.environ, {"TGUPSEND_REDUCED_MOTION": "1"}):
            set_reduced_motion_override(None)
            self.assertTrue(prefers_reduced_motion())
            set_reduced_motion_override(False)
            self.assertFalse(prefers_reduced_motion())
        with patch.dict(os.environ, {"TGUPSEND_REDUCED_MOTION": "0"}):
            set_reduced_motion_override(None)
            self.assertFalse(prefers_reduced_motion())
            set_reduced_motion_override(True)
            self.assertTrue(prefers_reduced_motion())

    def test_rotating_icon_controller_lifecycle_and_reduced_motion(self):
        btn = QPushButton("Recheck")
        lbl = QLabel()
        set_reduced_motion_override(False)
        controller = RotatingIconController(
            (btn, lbl),
            lambda: icon("refresh", PRIMARY),
            size=16,
            step_ms=25,
            angle_step=30,
        )
        self.addCleanup(controller.stop)

        controller.start()
        self.assertTrue(controller.is_running)
        self.assertFalse(controller.reduced_motion_active)
        self.assertEqual(controller.angle, 0)
        self.assertEqual(controller.frame_count, 0)

        controller.tick()
        controller.tick()
        self.assertEqual(controller.angle, 60)
        self.assertEqual(controller.frame_count, 2)
        self.assertFalse(lbl.pixmap().isNull())

        controller.stop()
        self.assertFalse(controller.is_running)
        self.assertEqual(controller.angle, 0)
        self.assertFalse(controller._timer.isActive())

        set_reduced_motion_override(True)
        controller.start()
        self.assertTrue(controller.is_running)
        self.assertTrue(controller.reduced_motion_active)
        self.assertFalse(controller._timer.isActive())
        controller.tick()
        self.assertEqual(controller.angle, 0)
        self.assertEqual(controller.frame_count, 0)
        controller.stop()

    def test_progress_animator_and_fade_in_respect_reduced_motion(self):
        bar = QProgressBar()
        bar.setRange(0, 100)
        animator = ProgressAnimator(bar, duration_ms=120)
        self.addCleanup(animator.stop)

        set_reduced_motion_override(True)
        animator.set_value(65)
        self.assertEqual(bar.value(), 65)
        animator.set_value(0)
        self.assertEqual(bar.value(), 0)

        widget = QWidget()
        self.addCleanup(widget.deleteLater)
        anim = fade_in_widget(widget, duration_ms=100)
        self.assertIsNone(anim)
        self.assertIsNone(widget.graphicsEffect())


class TestRescanAnimationAndRecoveryUI(TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        self.addCleanup(set_reduced_motion_override, None)
        set_reduced_motion_override(False)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        profile = self.root / "config.json"
        save_config(DEFAULT_CONFIG | {"language": "en", "watch_folders": [str(self.root)]}, profile)
        self.window = MainWindow(config_path=str(profile))
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.force_quit()
        self.window.worker.shutdown(wait=True)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _wait_for(self, predicate, timeout_s=3.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            QCoreApplication.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return predicate()

    def test_rescan_animation_concurrent_click_guard_and_error_reset(self):
        with patch.object(self.window.worker, "rescan_folders") as mock_rescan:
            self.window.btn_rescan.click()
            mock_rescan.assert_called_once()
            self.assertTrue(self.window._rescan_pending)
            self.assertTrue(self.window._rescan_animator.is_running)
            self.assertFalse(self.window.btn_rescan.isEnabled())
            self.assertFalse(self.window.btn_folders_rescan.isEnabled())
            self.assertEqual(self.window.btn_rescan.text(), "Rechecking…")
            self.assertEqual(self.window.btn_folders_rescan.text(), "Rechecking…")
            self.assertTrue(self.window.btn_rescan.property("rescanning"))
            self.assertFalse(self.window.folders_rescan_banner.isHidden())
            self.assertIn("Rechecking", self.window.lbl_rescan_status.text())

            # Advance frames and verify concurrent clicks are ignored
            self.window._rescan_animator.tick()
            self.assertGreater(self.window._rescan_animator.angle, 0)
            self.assertEqual(self.window._rescan_animator.frame_count, 1)
            self.window.btn_rescan.click()
            self.window.btn_folders_rescan.click()
            self.window._on_rescan_clicked()
            mock_rescan.assert_called_once()

        # Error completion stops animation and resets state cleanly
        self.window.worker.rescan_finished.emit(False, 0, "Disk offline")
        self.assertFalse(self.window._rescan_pending)
        self.assertFalse(self.window._rescan_animator.is_running)
        self.assertEqual(self.window._rescan_animator.angle, 0)
        self.assertTrue(self.window.btn_rescan.isEnabled())
        self.assertTrue(self.window.btn_folders_rescan.isEnabled())
        self.assertEqual(self.window.btn_rescan.text(), "Recheck folders")
        self.assertFalse(self.window.btn_rescan.property("rescanning"))
        self.assertEqual(self.window.lbl_rescan_status.text(), "Disk offline")
        self.assertEqual(self.window.folders_rescan_banner.property("tone"), CORAL)

    def test_rescan_stopped_mode_detects_new_folders_then_reports_no_new_folders(self):
        tray = MagicMock()
        tray.isVisible.return_value = True
        self.window.tray = tray

        new_album = self.root / "new_album"
        new_album.mkdir()
        (new_album / "shot.jpg").write_bytes(b"img")

        finished = []
        self.window.worker.rescan_finished.connect(lambda *args: finished.append(args))
        self.window.btn_folders_rescan.click()
        self.assertTrue(self._wait_for(lambda: len(finished) == 1))

        key = os.path.normcase(str(new_album))
        self.assertIn(key, self.window._folder_cards)
        card = self.window._folder_cards[key]
        self.assertFalse(card.new_badge.isHidden())
        self.assertEqual(card.new_badge.text(), "New")
        self.assertTrue(card.frame.property("newFolder"))
        self.assertIn("1 new folder found", self.window.lbl_rescan_status.text())
        self.assertEqual(self.window.folders_rescan_banner.property("tone"), GREEN)
        self.assertFalse(self.window._rescan_animator.is_running)
        tray.notify.assert_not_called()

        # Dynamic language switch translates banner and new badge
        self.window._save_language("pt_BR")
        self.assertIn("1 nova pasta encontrada", self.window.lbl_rescan_status.text())
        self.assertEqual(card.new_badge.text(), "Nova")

        # Second rescan with no new folders clears old highlight and explicitly states none found
        self.window.btn_rescan.click()
        self.assertTrue(self._wait_for(lambda: len(finished) == 2))
        self.assertTrue(card.new_badge.isHidden())
        self.assertFalse(card.frame.property("newFolder"))
        self.assertIn("Nenhuma pasta nova encontrada", self.window.lbl_rescan_status.text())
        tray.notify.assert_not_called()

    def test_rescan_live_mode_waits_for_scan_finished_and_highlights_new_folder(self):
        emitter = self.window.worker.emitter
        emitter.emit(EventType.STATUS_CHANGED, status="running")

        with patch.object(self.window.worker, "rescan_folders"):
            self.window.btn_rescan.click()
        self.window.worker.rescan_finished.emit(True, 0, "")
        self.assertTrue(self.window._rescan_pending)
        self.assertTrue(self.window._rescan_animator.is_running)

        live_folder = str(self.root / "live_album")
        emitter.emit(EventType.FOLDER_STATUS, folder=live_folder, status="waiting", counts={"waiting": 2})
        emitter.emit(EventType.SCAN_FINISHED, total=2, skipped=0, pending=2)

        self.assertFalse(self.window._rescan_pending)
        self.assertFalse(self.window._rescan_animator.is_running)
        self.assertEqual(self.window._rescan_animator.angle, 0)
        self.assertIn("1 new folder found", self.window.lbl_rescan_status.text())
        self.assertIn("2 pending", self.window.lbl_rescan_status.text())
        key = os.path.normcase(live_folder)
        self.assertTrue(self.window._folder_cards[key].frame.property("newFolder"))

        # Subsequent live rescan with no new folders
        with patch.object(self.window.worker, "rescan_folders"):
            self.window.btn_rescan.click()
        self.window.worker.rescan_finished.emit(True, 0, "")
        emitter.emit(EventType.SCAN_FINISHED, total=2, skipped=2, pending=0)
        self.assertIn("No new folders found", self.window.lbl_rescan_status.text())
        self.assertFalse(self.window._folder_cards[key].frame.property("newFolder"))

    def test_recovery_panel_header_alignment_and_action_hierarchy(self):
        panel = self.window.recovery_panel
        self.assertIsInstance(panel.archive, IOSToggleSwitch)
        self.assertEqual(
            panel.table.horizontalHeader().defaultAlignment(),
            Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.assertTrue(panel.buttons["retry"].property("primary"))
        self.assertTrue(panel.buttons["ignore"].property("danger"))
        self.assertTrue(panel.feedback.isHidden())
        panel._finished(1, 1, "")
        self.assertFalse(panel.feedback.isHidden())
        self.assertEqual(panel.feedback.property("tone"), GREEN)

    def test_recovery_panel_falls_back_safely_for_unknown_diagnosis_code(self):
        panel = self.window.recovery_panel
        row = {
            "id": "job-unknown-diag",
            "path": "/library/album/clip.mp4",
            "folder": "album",
            "stage": "upload",
            "diagnosis": "unrecognized_future_code",
            "created": 1700000000.0,
            "state": "recoverable_failure",
            "attempts": 2,
            "error_type": "CustomError",
            "message": "Unexpected error",
            "error": "Unexpected error",
            "next_attempt": None,
            "committed_parts": 0,
            "options": ("retry", "ignore"),
        }
        panel._show_page(panel._token, [row], {}, 1, "")
        self.assertEqual(panel.table.rowCount(), 1)
        self.assertTrue(panel.table.item(0, 3).text())
        panel.table.selectRow(0)
        panel._show_detail(panel._detail_token, [], [])
        self.assertIn("job-unknown-diag", panel.detail.toPlainText())

    def test_apple_sidebar_navigation_contextual_visibility_and_i18n(self):
        self.window.show()
        QCoreApplication.processEvents()

        self.assertEqual(self.window.sidebar.objectName(), "studioSidebar")
        self.assertTrue(self.window.tabs.tabBar().isHidden())
        self.assertEqual(self.window.lbl_nav_operation.text(), "OPERATION")
        self.assertEqual(self.window.lbl_nav_activity.text(), "ACTIVITY")
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.assertTrue(self.window._nav_buttons[0].property("active"))
        self.assertEqual(self.window.lbl_page_title.text(), "Queue")
        self.assertTrue(self.window.box_upload.isVisible())
        self.assertTrue(self.window.box_compression.isVisible())
        self.assertTrue(self.window.ops_strip.isVisible())
        self.assertTrue(self.window.btn_rescan.isVisible())

        # Navigate to Folders via sidebar: telemetry cards hidden, rescan button visible
        self.window._nav_buttons[1].click()
        QCoreApplication.processEvents()
        self.assertEqual(self.window.tabs.currentIndex(), 1)
        self.assertTrue(self.window._nav_buttons[1].property("active"))
        self.assertFalse(self.window._nav_buttons[0].property("active"))
        self.assertEqual(self.window.lbl_page_title.text(), "Folders")
        self.assertFalse(self.window.box_upload.isVisible())
        self.assertFalse(self.window.box_compression.isVisible())
        self.assertFalse(self.window.ops_strip.isVisible())
        self.assertTrue(self.window.btn_rescan.isVisible())

        # Navigate to Error Center and Health: telemetry cards and rescan button hidden
        self.window._nav_buttons[5].click()
        QCoreApplication.processEvents()
        self.assertEqual(self.window.tabs.currentIndex(), 5)
        self.assertEqual(self.window.lbl_page_title.text(), "Error Center")
        self.assertFalse(self.window.box_upload.isVisible())
        self.assertFalse(self.window.btn_rescan.isVisible())

        self.window._nav_buttons[4].click()
        QCoreApplication.processEvents()
        self.assertEqual(self.window.tabs.currentIndex(), 4)
        self.assertEqual(self.window.lbl_page_title.text(), "Health")
        self.assertFalse(self.window.box_upload.isVisible())
        self.assertFalse(self.window.btn_rescan.isVisible())

        # Badges update from queue status payload
        self.window.worker.emitter.emit(
            EventType.QUEUE_STATUS,
            counts={"waiting": 4, "permanent_failure": 2},
            total=6,
            sent=0,
            failed=2,
            paused=0,
        )
        QCoreApplication.processEvents()
        self.assertEqual(self.window._nav_badges[0].text(), "6")
        self.assertEqual(self.window._nav_badges[5].text(), "2")

        # Dynamic language switch updates sidebar groups, nav labels, and page title
        self.window._save_language("pt_BR")
        self.assertEqual(self.window.lbl_nav_operation.text(), "OPERAÇÃO")
        self.assertEqual(self.window.lbl_nav_activity.text(), "ACOMPANHAMENTO")
        self.assertEqual(self.window._nav_buttons[0].text(), "Fila")
        self.assertEqual(self.window._nav_buttons[1].text(), "Pastas")
        self.assertEqual(self.window.lbl_page_title.text(), "Saúde")

