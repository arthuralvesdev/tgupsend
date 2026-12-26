"""Unit tests for bilingual (pt_BR / en) configuration, catalog parity, and live UI switching."""

from __future__ import annotations

import os
import string
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from tgupsend.core.config import DEFAULT_CONFIG, LANGUAGES, load_config, save_config, validate_config
from tgupsend.core.i18n import DIAGNOSES_TEXT, STRINGS, SUPPORTED_LANGUAGES, get_language, set_language, tr
from tgupsend.gui.main_window import MainWindow
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.tray import AppTrayIcon

app = QApplication.instance() or QApplication(sys.argv)


def _placeholders(template: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(template) if field is not None}


class TestI18nCatalog(unittest.TestCase):
    def tearDown(self):
        set_language("pt_BR")

    def test_all_keys_have_both_languages_and_matching_placeholders(self):
        for key, entry in STRINGS.items():
            for lang in SUPPORTED_LANGUAGES:
                self.assertIn(lang, entry, f"Missing {lang} for key {key}")
                self.assertTrue(entry[lang], f"Empty {lang} translation for key {key}")
            self.assertEqual(
                _placeholders(entry["pt_BR"]),
                _placeholders(entry["en"]),
                f"Placeholder mismatch for key {key}",
            )

    def test_diagnoses_have_parity(self):
        self.assertEqual(set(DIAGNOSES_TEXT["pt_BR"]), set(DIAGNOSES_TEXT["en"]))
        for key in DIAGNOSES_TEXT["pt_BR"]:
            for lang in SUPPORTED_LANGUAGES:
                label, advice = DIAGNOSES_TEXT[lang][key]
                self.assertTrue(label)
                self.assertTrue(advice)

    def test_language_config_validation(self):
        self.assertEqual(DEFAULT_CONFIG["language"], "pt_BR")
        self.assertEqual(set(LANGUAGES), {"pt_BR", "en"})
        base = {
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100123456789",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": "/tmp/watch",
        }
        for lang in ("pt_BR", "en"):
            self.assertEqual(validate_config(base | {"language": lang}), [])
        errors = validate_config(base | {"language": "fr"})
        self.assertTrue(any("language" in err for err in errors))


class TestLanguageSwitchingUI(unittest.TestCase):
    def tearDown(self):
        set_language("pt_BR")

    def _base_cfg(self, root: Path, language: str = "pt_BR") -> dict:
        watch = root / "watch"
        watch.mkdir(exist_ok=True)
        return {
            **DEFAULT_CONFIG,
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100123456789",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": str(watch),
            "watch_folders": [str(watch)],
            "db_file": str(root / "sent_files.db"),
            "log_file": str(root / "uploader.log"),
            "language": language,
        }

    def test_settings_dialog_retranslates_and_saves_language(self):
        dialog = SettingsDialog({"language": "pt_BR"})
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.btn_save.text(), "Salvar Configurações")
        self.assertEqual(dialog.combo_language.currentData(), "pt_BR")

        emitted = []
        dialog.language_changed.connect(emitted.append)
        dialog.combo_language.setCurrentIndex(dialog.combo_language.findData("en"))
        self.assertEqual(emitted, ["en"])

        set_language("en")
        dialog.set_saved_language("en")
        self.assertEqual(get_language(), "en")
        self.assertEqual(dialog.btn_save.text(), "Save Configuration")
        self.assertEqual(dialog.windowTitle(), "tgupsend — Settings")
        self.assertEqual(dialog.get_config_dict()["language"], "en")

    def test_main_window_live_language_switch_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            save_config(self._base_cfg(root, "en"), str(cfg_path))

            window = MainWindow(config_path=str(cfg_path))
            tray = AppTrayIcon(parent=window)
            window.set_tray_icon(tray)
            self.addCleanup(window.close)
            self.addCleanup(lambda: window.worker.shutdown(wait=True))

            self.assertEqual(window.btn_start.text(), "Start")
            self.assertEqual(window.btn_rescan.text(), "Recheck folders")
            self.assertEqual(window.btn_folders_rescan.text(), "Recheck folders")
            self.assertEqual(window.tabs.tabText(0), "Queue")
            self.assertEqual(window.tabs.tabText(5), "Error Center")
            self.assertEqual(window.history_panel.clear_button.text(), "Clear History")
            self.assertEqual(window.health_panel.refresh_button.text(), "Refresh")
            self.assertEqual(window.recovery_panel.copy.text(), "Copy details")
            self.assertEqual(tray.action_show.text(), "Open Dashboard")

            saved = window._save_language("pt_BR")
            self.assertEqual(saved, "pt_BR")
            self.assertEqual(load_config(str(cfg_path))["language"], "pt_BR")
            self.assertEqual(window.btn_start.text(), "Iniciar")
            self.assertEqual(window.btn_rescan.text(), "Reverificar pastas")
            self.assertEqual(window.btn_folders_rescan.text(), "Reverificar pastas")
            self.assertEqual(window.tabs.tabText(0), "Fila")
            self.assertEqual(window.tabs.tabText(5), "Central de Erros")
            self.assertEqual(window.history_panel.clear_button.text(), "Limpar Histórico")
            self.assertEqual(window.health_panel.refresh_button.text(), "Atualizar")
            self.assertEqual(window.recovery_panel.copy.text(), "Copiar detalhes")
            self.assertEqual(tray.action_show.text(), "Abrir Painel")


if __name__ == "__main__":
    unittest.main()
