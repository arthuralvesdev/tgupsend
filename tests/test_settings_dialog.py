"""
Unit tests for SettingsDialog.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication

from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestSettingsDialog(unittest.TestCase):

    def setUp(self):
        self.addCleanup(set_language, get_language())
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.watch_root = Path(self.tmpdir.name) / "monitor"
        self.watch_root.mkdir()
        self.sample_cfg = {
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100123456789",
            "telegram_api_id": 987654,
            "telegram_api_hash": "abcdef",
            "telegram_session_name": "uploader_test",
            "watch_folder": str(self.watch_root),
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
        self.assertEqual(data["watch_folder"], str(self.watch_root))
        self.assertEqual(data["watch_folders"], [str(self.watch_root)])
        self.assertEqual(data["encoder"], "nvenc")
        self.assertEqual(data["upload_workers"], 8)
        self.assertEqual(self.dialog.spin_workers.value(), 8)
        self.assertEqual((self.dialog.spin_workers.minimum(), self.dialog.spin_workers.maximum()), (1, 16))
        self.assertEqual(data["max_file_size_mb"], 1950)
        self.assertEqual(self.dialog.spin_max_mb.value(), 1950)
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

    def test_dialog_field_mutation_and_watch_folders_list(self):
        folder_a = Path(self.tmpdir.name) / "folder_a"
        folder_b = Path(self.tmpdir.name) / "folder_b"
        folder_a.mkdir()
        folder_b.mkdir()

        self.assertTrue(self.dialog.add_watch_folder(str(folder_a)))
        self.assertTrue(self.dialog.add_watch_folder(str(folder_b)))
        # Duplicate rejected with clear feedback
        self.assertFalse(self.dialog.add_watch_folder(str(folder_a)))
        self.assertFalse(self.dialog.lbl_folders_feedback.isHidden())
        # Nonexistent path rejected with clear feedback
        self.assertFalse(self.dialog.add_watch_folder(str(Path(self.tmpdir.name) / "does_not_exist")))
        self.assertFalse(self.dialog.lbl_folders_feedback.isHidden())

        # Remove initial folder
        self.dialog.list_watch_folders.setCurrentRow(0)
        self.assertTrue(self.dialog.btn_remove_folder.isEnabled())
        self.dialog.btn_remove_folder.click()
        self.assertEqual(self.dialog.get_config_dict()["watch_folders"], [str(folder_a), str(folder_b)])
        self.assertEqual(self.dialog.get_config_dict()["watch_folder"], str(folder_a))

        self.dialog.spin_workers.setValue(12)
        self.dialog.combo_encoder.setCurrentText("cpu")
        self.dialog.chk_notifications.setChecked(False)
        self.dialog.input_ignored_folders.setText("temp, previews, .cache")
        self.dialog.chk_autostart.setChecked(True)
        self.dialog.chk_start_minimized.setChecked(True)

        data = self.dialog.get_config_dict()
        self.assertEqual(data["upload_workers"], 12)
        self.assertEqual(data["encoder"], "cpu")
        self.assertFalse(data["enable_notifications"])
        self.assertEqual(data["ignored_folders"], ["temp", "previews", ".cache"])
        self.assertTrue(data["autostart_on_boot"])
        self.assertTrue(data["start_minimized"])

    def test_save_blocks_missing_watch_folder_and_retranslates_feedback(self):
        missing = Path(self.tmpdir.name) / "vanished"
        dialog = SettingsDialog(self.sample_cfg | {"watch_folder": str(missing), "language": "en"})
        self.addCleanup(dialog.close)
        saved = []
        dialog.config_saved.connect(saved.append)
        with patch("tgupsend.gui.settings_dialog.QMessageBox.warning") as warn:
            dialog.btn_save.click()
        self.assertEqual(saved, [])
        warn.assert_called_once()
        en_msg = dialog.lbl_folders_feedback.text()
        self.assertIn("does not exist", en_msg)

        set_language("pt_BR")
        dialog.retranslate_ui()
        self.assertNotEqual(dialog.lbl_folders_feedback.text(), en_msg)
        self.assertEqual(dialog.btn_remove_folder.text(), "Remover")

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
