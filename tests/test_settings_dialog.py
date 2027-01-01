"""
Unit tests for SettingsDialog.
"""

import sys
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication

from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestSettingsDialog(unittest.TestCase):

    def setUp(self):
        self.addCleanup(set_language, get_language())
        self.sample_cfg = {
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100123456789",
            "telegram_api_id": 987654,
            "telegram_api_hash": "abcdef",
            "telegram_session_name": "uploader_test",
            "watch_folder": "/tmp/monitor",
            "encoder": "nvenc",
            "upload_workers": 8,
            "max_file_size_mb": 1950,
        }
        self.dialog = SettingsDialog(self.sample_cfg)

    def tearDown(self):
        self.dialog.close()

    def test_dialog_loads_config(self):
        data = self.dialog.get_config_dict()
        self.assertEqual(data["bot_token"], "123456:SAMPLE")
        self.assertEqual(data["chat_id"], "-100123456789")
        self.assertEqual(data["telegram_api_id"], "987654")
        self.assertEqual(data["telegram_api_hash"], "abcdef")
        self.assertEqual(data["watch_folder"], "/tmp/monitor")
        self.assertEqual(data["watch_folders"], ["/tmp/monitor"])
        self.assertEqual(data["encoder"], "nvenc")
        self.assertEqual(data["upload_workers"], 8)
        self.assertEqual(data["max_file_size_mb"], 1950)
        self.assertEqual(self.dialog.spin_max_mb.value(), 1950)
        self.assertFalse(hasattr(self.dialog, "spin_workers"))
        self.assertTrue(data["enable_notifications"])
        self.assertEqual(data["ignored_folders"], ["Screens"])
        self.assertFalse(data["autostart_on_boot"])
        self.assertFalse(data["start_minimized"])

    def test_upload_order_round_trips_across_languages_by_id(self):
        self.dialog.combo_upload_order.setCurrentIndex(self.dialog.combo_upload_order.findData("productive"))
        saved = []
        self.dialog.config_saved.connect(saved.append)
        with patch("tgupsend.gui.settings_dialog.set_autostart"):
            self.dialog.btn_save.click()
        self.assertEqual(saved[0]["upload_order"], "productive")
        reopened = SettingsDialog(saved[0] | {"language": "en"})
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.combo_upload_order.currentData(), "productive")
        self.assertEqual(reopened.combo_upload_order.currentText(), "Productive")
        self.assertTrue(reopened.combo_upload_order.isEnabled())

    def test_legacy_random_maps_to_productive(self):
        dialog = SettingsDialog(self.sample_cfg | {"upload_order": "random"})
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.get_config_dict()["upload_order"], "productive")

    def test_dialog_field_mutation(self):
        self.dialog.input_watch_folder.setText("/tmp/new_folder")
        self.dialog.combo_encoder.setCurrentText("cpu")

        data = self.dialog.get_config_dict()
        self.assertEqual(data["watch_folder"], "/tmp/new_folder")
        self.assertEqual(data["watch_folders"], ["/tmp/new_folder"])
        self.dialog.input_watch_folder.setText("/tmp/folder_a; /tmp/folder_b")
        self.assertEqual(self.dialog.get_config_dict()["watch_folders"], ["/tmp/folder_a", "/tmp/folder_b"])
        self.assertEqual(self.dialog.get_config_dict()["watch_folder"], "/tmp/folder_a")
        self.assertEqual(data["upload_workers"], 8)
        self.assertEqual(data["encoder"], "cpu")
        self.dialog.chk_notifications.setChecked(False)
        self.assertFalse(self.dialog.get_config_dict()["enable_notifications"])
        self.dialog.input_ignored_folders.setText("temp, previews, .cache")
        self.assertEqual(self.dialog.get_config_dict()["ignored_folders"], ["temp", "previews", ".cache"])
        self.dialog.chk_autostart.setChecked(True)
        self.assertTrue(self.dialog.get_config_dict()["autostart_on_boot"])
        self.dialog.chk_start_minimized.setChecked(True)
        self.assertTrue(self.dialog.get_config_dict()["start_minimized"])

    def test_connection_result_label_retranslates_on_language_switch(self):
        set_language("en")
        self.dialog.retranslate_ui()
        self.dialog._on_connection_test_finished(True)
        en_ok = self.dialog.lbl_conn_result.text()
        self.assertTrue(en_ok)

        set_language("pt_BR")
        self.dialog.retranslate_ui()
        pt_ok = self.dialog.lbl_conn_result.text()
        self.assertNotEqual(pt_ok, en_ok)

        self.dialog._on_connection_test_finished(False)
        pt_fail = self.dialog.lbl_conn_result.text()
        set_language("en")
        self.dialog.retranslate_ui()
        self.assertNotEqual(self.dialog.lbl_conn_result.text(), pt_fail)

if __name__ == "__main__":
    unittest.main()
