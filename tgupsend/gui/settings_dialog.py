"""
Settings and configuration dialog for tgupsend desktop application.
Provides credential management, path selection, and performance tuning.
"""

from __future__ import annotations

import os
from threading import Thread
from typing import Dict, Any, Optional

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QWidget,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QPushButton,
    QFileDialog,
    QLabel,
    QMessageBox,
    QCheckBox,
    QDialogButtonBox,
)
from telethon.sessions import MemorySession

from tgupsend.core.config import DEFAULT_CONFIG, get_configured_watch_folders, register_log_secrets, validate_config
from tgupsend.core.client import TelegramMTProtoBot
from tgupsend.core.autostart import set_autostart, is_autostart_enabled


class SettingsDialog(QDialog):
    """Configuration management dialog with connection test capability."""

    config_saved = Signal(dict)
    _connection_test_finished = Signal(bool)

    def __init__(
        self,
        current_config: Dict[str, Any],
        parent: Optional[QWidget] = None,
        *,
        profile_dir: Optional[str] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("tgupsend — Settings")
        self.resize(560, 480)
        self.setMinimumSize(480, 420)
        self.profile_dir = profile_dir if profile_dir is not None else os.getcwd()

        self.cfg = dict(DEFAULT_CONFIG)
        if "watch_folder" in current_config and "watch_folders" not in current_config:
            self.cfg.pop("watch_folders", None)
        self.cfg.update(current_config)

        self._init_ui()
        self._load_values()
        self._connection_test_finished.connect(self._on_connection_test_finished)

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)

        self.tabs = QTabWidget(self)
        main_layout.addWidget(self.tabs)

        # Tab 1: Telegram Credentials
        self.tab_telegram = QWidget()
        self._setup_telegram_tab()
        self.tabs.addTab(self.tab_telegram, "Telegram")

        # Tab 2: Folders & Storage
        self.tab_storage = QWidget()
        self._setup_storage_tab()
        self.tabs.addTab(self.tab_storage, "Folders & Storage")

        # Tab 3: Performance & Compression
        self.tab_performance = QWidget()
        self._setup_performance_tab()
        self.tabs.addTab(self.tab_performance, "Performance")

        # Dialog buttons (Save / Cancel)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel,
            Qt.Horizontal,
            self,
        )
        self.button_box.accepted.connect(self._on_save)
        self.button_box.rejected.connect(self.reject)
        main_layout.addWidget(self.button_box)

    def _setup_telegram_tab(self) -> None:
        layout = QFormLayout(self.tab_telegram)
        layout.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)

        self.input_bot_token = QLineEdit()
        self.input_bot_token.setEchoMode(QLineEdit.Password)
        self.btn_toggle_token = QPushButton("Show")
        self.btn_toggle_token.setFixedWidth(60)
        self.btn_toggle_token.clicked.connect(self._toggle_token_visibility)

        token_row = QHBoxLayout()
        token_row.addWidget(self.input_bot_token)
        token_row.addWidget(self.btn_toggle_token)
        layout.addRow("Bot Token:", token_row)

        self.input_chat_id = QLineEdit()
        self.input_chat_id.setPlaceholderText("-1001234567890")
        layout.addRow("Chat / Channel ID:", self.input_chat_id)

        self.input_api_id = QLineEdit()
        self.input_api_id.setPlaceholderText("Numeric API ID from my.telegram.org")
        layout.addRow("Telegram API ID:", self.input_api_id)

        self.input_api_hash = QLineEdit()
        self.input_api_hash.setPlaceholderText("Alphanumeric API Hash")
        layout.addRow("Telegram API Hash:", self.input_api_hash)

        self.input_session_name = QLineEdit()
        self.input_session_name.setPlaceholderText("telegram_uploader")
        layout.addRow("Session Name:", self.input_session_name)

        # Connection test row
        test_row = QHBoxLayout()
        self.btn_test_conn = QPushButton("Test Telegram Connection")
        self.btn_test_conn.clicked.connect(self._on_test_connection)
        self.lbl_conn_result = QLabel("")
        test_row.addWidget(self.btn_test_conn)
        test_row.addWidget(self.lbl_conn_result)
        test_row.addStretch()
        layout.addRow("", test_row)

    def _setup_storage_tab(self) -> None:
        layout = QFormLayout(self.tab_storage)

        folder_row = QHBoxLayout()
        self.input_watch_folder = QLineEdit()
        self.input_watch_folder.setPlaceholderText("folder1; folder2 (relative to the config file)")
        self.btn_browse_folder = QPushButton("Add Folder...")
        self.btn_browse_folder.clicked.connect(self._on_browse_folder)
        folder_row.addWidget(self.input_watch_folder)
        folder_row.addWidget(self.btn_browse_folder)
        layout.addRow("Monitored Folders:", folder_row)

        self.input_db_file = QLineEdit()
        layout.addRow("SQLite Database File:", self.input_db_file)

        self.input_ignored_folders = QLineEdit()
        self.input_ignored_folders.setPlaceholderText("Screens, temp, .git, previews (comma-separated)")
        layout.addRow("Ignored Folder Names:", self.input_ignored_folders)

    def _setup_performance_tab(self) -> None:
        layout = QFormLayout(self.tab_performance)

        self.combo_encoder = QComboBox()
        self.combo_encoder.addItems(["auto", "nvenc", "amf", "qsv", "cpu"])
        layout.addRow("Video Encoder:", self.combo_encoder)

        self.spin_max_mb = QSpinBox()
        self.spin_max_mb.setRange(500, 4000)
        self.spin_max_mb.setSuffix(" MB")
        layout.addRow("Max Video Size (Trigger Compression):", self.spin_max_mb)

        self.spin_target_mb = QSpinBox()
        self.spin_target_mb.setRange(400, 3900)
        self.spin_target_mb.setSuffix(" MB")
        layout.addRow("Compression Target Size:", self.spin_target_mb)

        self.chk_split_oversize = QCheckBox("Split into playable parts if compression cannot fit")
        self.chk_split_oversize.setToolTip("Off by default; allows multiple messages for one oversized video.")
        layout.addRow("Oversized Videos:", self.chk_split_oversize)

        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 16)
        layout.addRow("Upload Parallel Workers:", self.spin_workers)

        self.spin_delay = QDoubleSpinBox()
        self.spin_delay.setRange(0.0, 30.0)
        self.spin_delay.setSingleStep(0.5)
        self.spin_delay.setSuffix(" s")
        layout.addRow("Delay Between Uploads:", self.spin_delay)

        self.spin_stable_secs = QDoubleSpinBox()
        self.spin_stable_secs.setRange(1.0, 300.0)
        self.spin_stable_secs.setSuffix(" s")
        layout.addRow("File Stability Threshold:", self.spin_stable_secs)

        self.spin_stable_checks = QSpinBox()
        self.spin_stable_checks.setRange(1, 10)
        layout.addRow("File Stability Checks:", self.spin_stable_checks)

        self.spin_idle_secs = QDoubleSpinBox()
        self.spin_idle_secs.setRange(0.0, 300.0)
        self.spin_idle_secs.setSuffix(" s")
        layout.addRow("Folder Idle Duration:", self.spin_idle_secs)

        self.chk_notifications = QCheckBox("Enable Desktop Toast Notifications")
        layout.addRow("Notifications:", self.chk_notifications)

        self.chk_autostart = QCheckBox("Start automatically on system login")
        layout.addRow("System Autostart:", self.chk_autostart)

        self.chk_start_minimized = QCheckBox("Start minimized to system tray")
        layout.addRow("Tray Behavior:", self.chk_start_minimized)

    def _load_values(self) -> None:
        self.input_bot_token.setText(str(self.cfg.get("bot_token", "")))
        self.input_chat_id.setText(str(self.cfg.get("chat_id", "")))
        self.input_api_id.setText(str(self.cfg.get("telegram_api_id", "")))
        self.input_api_hash.setText(str(self.cfg.get("telegram_api_hash", "")))
        self.input_session_name.setText(str(self.cfg.get("telegram_session_name", "telegram_uploader")))

        watch_folders = get_configured_watch_folders(self.cfg)
        self.input_watch_folder.setText("; ".join(watch_folders))
        self.input_db_file.setText(str(self.cfg.get("db_file", "sent_files.db")))
        raw_ignored = self.cfg.get("ignored_folders", ["Screens"])
        if isinstance(raw_ignored, (list, tuple)):
            self.input_ignored_folders.setText(", ".join(raw_ignored))
        else:
            self.input_ignored_folders.setText(str(raw_ignored))

        encoder_idx = self.combo_encoder.findText(str(self.cfg.get("encoder", "auto")))
        if encoder_idx >= 0:
            self.combo_encoder.setCurrentIndex(encoder_idx)

        self.spin_max_mb.setValue(int(float(self.cfg.get("max_file_size_mb", 2000))))
        self.spin_target_mb.setValue(int(float(self.cfg.get("target_size_mb", 1900))))
        self.chk_split_oversize.setChecked(bool(self.cfg.get("split_oversize", False)))
        self.spin_workers.setValue(int(self.cfg.get("upload_workers", 4)))
        self.spin_delay.setValue(float(self.cfg.get("delay_between_uploads", 1.0)))
        self.spin_stable_secs.setValue(float(self.cfg.get("file_stable_seconds", 10.0)))
        self.spin_stable_checks.setValue(int(self.cfg.get("file_stable_checks", 3)))
        self.spin_idle_secs.setValue(float(self.cfg.get("folder_idle_seconds", 0.0)))
        self.chk_notifications.setChecked(bool(self.cfg.get("enable_notifications", True)))
        self.chk_autostart.setChecked(bool(self.cfg.get("autostart_on_boot", is_autostart_enabled())))
        self.chk_start_minimized.setChecked(bool(self.cfg.get("start_minimized", False)))

    def get_config_dict(self) -> Dict[str, Any]:
        """Collects current dialog values into a dictionary."""
        folders = [p.strip() for p in self.input_watch_folder.text().split(";") if p.strip()] or ["./monitorar"]
        return {
            **self.cfg,
            "bot_token": self.input_bot_token.text().strip(),
            "chat_id": self.input_chat_id.text().strip(),
            "telegram_api_id": self.input_api_id.text().strip(),
            "telegram_api_hash": self.input_api_hash.text().strip(),
            "telegram_session_name": self.input_session_name.text().strip() or "telegram_uploader",
            "watch_folder": folders[0],
            "watch_folders": folders,
            "db_file": self.input_db_file.text().strip() or "sent_files.db",
            "ignored_folders": [f.strip() for f in self.input_ignored_folders.text().split(",") if f.strip()] or ["Screens"],
            "encoder": self.combo_encoder.currentText(),
            "max_file_size_mb": float(self.spin_max_mb.value()),
            "target_size_mb": float(self.spin_target_mb.value()),
            "split_oversize": self.chk_split_oversize.isChecked(),
            "upload_workers": int(self.spin_workers.value()),
            "delay_between_uploads": float(self.spin_delay.value()),
            "file_stable_seconds": float(self.spin_stable_secs.value()),
            "file_stable_checks": int(self.spin_stable_checks.value()),
            "folder_idle_seconds": float(self.spin_idle_secs.value()),
            "enable_notifications": self.chk_notifications.isChecked(),
            "autostart_on_boot": self.chk_autostart.isChecked(),
            "start_minimized": self.chk_start_minimized.isChecked(),
        }

    def _toggle_token_visibility(self) -> None:
        if self.input_bot_token.echoMode() == QLineEdit.Password:
            self.input_bot_token.setEchoMode(QLineEdit.Normal)
            self.btn_toggle_token.setText("Hide")
        else:
            self.input_bot_token.setEchoMode(QLineEdit.Password)
            self.btn_toggle_token.setText("Show")

    def _on_browse_folder(self) -> None:
        existing = [p.strip() for p in self.input_watch_folder.text().split(";") if p.strip()]
        paths = [os.path.normcase(os.path.abspath(os.path.join(self.profile_dir, path))) for path in existing]
        start_dir = paths[0] if paths and os.path.isdir(paths[0]) else self.profile_dir
        selected = QFileDialog.getExistingDirectory(self, "Select Folder to Monitor", start_dir)
        if selected:
            absolute = os.path.abspath(selected)
            if os.path.normcase(absolute) not in paths:
                existing.append(absolute)
                self.input_watch_folder.setText("; ".join(existing))

    def _on_test_connection(self) -> None:
        data = self.get_config_dict()
        errors = validate_config(data)
        if errors:
            self.lbl_conn_result.setText("Invalid configuration")
            QMessageBox.warning(self, "Invalid Configuration", "\n".join(errors))
            return

        self.lbl_conn_result.setText("Connecting...")
        self.btn_test_conn.setEnabled(False)
        register_log_secrets(data)

        Thread(target=self._test_connection, args=(data,), daemon=True).start()

    def _test_connection(self, data: Dict[str, Any]) -> None:
        success = False
        try:
            bot = TelegramMTProtoBot(
                token=data["bot_token"],
                chat_id=data["chat_id"],
                api_id=data["telegram_api_id"],
                api_hash=data["telegram_api_hash"],
                session_name=MemorySession(),
            )
            try:
                success = bot.check_connection()
            finally:
                bot.close()
        except Exception:
            success = False
        try:
            self._connection_test_finished.emit(success)
        except RuntimeError:
            # The dialog can be closed while the isolated test finishes.
            pass

    @Slot(bool)
    def _on_connection_test_finished(self, success: bool) -> None:
        self.lbl_conn_result.setText("Connected successfully." if success else "Connection failed.")
        self.btn_test_conn.setEnabled(True)

    def _on_save(self) -> None:
        cfg = self.get_config_dict()
        errors = validate_config(cfg)
        if errors:
            QMessageBox.warning(
                self,
                "Incomplete Configuration",
                "Please fix the following items:\n\n" + "\n".join(f"• {e}" for e in errors),
            )
            return

        set_autostart(cfg.get("autostart_on_boot", False))
        self.config_saved.emit(cfg)
        self.accept()
