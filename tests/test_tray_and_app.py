"""
Unit tests for AppTrayIcon and Desktop Application launcher.
"""

import sys
import unittest
from PySide6.QtWidgets import QApplication

from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon


app = QApplication.instance() or QApplication(sys.argv)


class TestTrayAndApp(unittest.TestCase):

    def test_default_app_icon_creation(self):
        icon = create_default_app_icon(32)
        self.assertFalse(icon.isNull())

    def test_tray_icon_menu_actions(self):
        tray = AppTrayIcon()
        self.assertIsNotNone(tray.menu)

        actions = [a.text() for a in tray.menu.actions() if a.text()]
        self.assertIn("Open Dashboard", actions)
        self.assertIn("Settings...", actions)
        self.assertIn("Quit tgupsend", actions)

    def test_tray_state_updates(self):
        tray = AppTrayIcon()

        tray.set_engine_state(is_running=False, is_paused=False)
        self.assertEqual(tray.action_status.text(), "Status: Stopped")
        self.assertFalse(tray.action_pause.isEnabled())

        tray.set_engine_state(is_running=True, is_paused=False)
        self.assertEqual(tray.action_status.text(), "Status: Running")
        self.assertTrue(tray.action_pause.isEnabled())
        self.assertEqual(tray.action_pause.text(), "Pause Uploads")

        tray.set_engine_state(is_running=True, is_paused=True)
        self.assertEqual(tray.action_status.text(), "Status: Paused")
        self.assertEqual(tray.action_pause.text(), "Resume Uploads")


if __name__ == "__main__":
    unittest.main()
