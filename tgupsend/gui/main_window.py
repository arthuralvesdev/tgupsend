"""
Main application dashboard window for tgupsend.
Provides real-time upload telemetry, video compression progress, history, and live logs.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Dict, Any, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCursor, QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPlainTextEdit,
    QGroupBox,
    QStatusBar,
    QMessageBox,
    QSystemTrayIcon,
)

from tgupsend.core.config import load_config, save_config, get_watch_folders
from tgupsend.core.db import SentFilesDB
from tgupsend.gui.worker import EngineWorker
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon

class MainWindow(QMainWindow):
    """Main desktop window for monitoring and controlling tgupsend."""

    def __init__(self, config_path: str = "config.json", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.config_path = config_path
        self.cfg = load_config(self.config_path)

        self.setWindowTitle("tgupsend — Telegram Media Uploader")
        self.resize(920, 680)
        self.setMinimumSize(780, 540)

        self.worker = EngineWorker(self.cfg, parent=self)
        self.db = SentFilesDB(self.cfg.get("db_file", "sent_files.db"))
        self.tray: Optional[AppTrayIcon] = None
        self._allow_close = False

        self.setWindowIcon(create_default_app_icon())
        self._init_ui()
        self._connect_signals()
        self._refresh_history_table()
        self._update_status_display("idle", "Not started")

    def _get_folder_info_text(self) -> str:
        folders = get_watch_folders(self.cfg)
        if len(folders) == 1:
            return f"Folder: {folders[0]}"
        return f"Folders ({len(folders)}): {', '.join(os.path.basename(f) or f for f in folders)}"
    def _init_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setSpacing(12)
        root_layout.setContentsMargins(14, 14, 14, 14)

        # 1. Top Control & Status Bar
        top_bar = QHBoxLayout()

        self.lbl_status_badge = QLabel("● IDLE")
        self.lbl_status_badge.setStyleSheet(
            "font-weight: bold; font-size: 14px; color: #888888; padding: 4px 8px;"
        )
        top_bar.addWidget(self.lbl_status_badge)

        self.lbl_folder_info = QLabel(self._get_folder_info_text())
        self.lbl_folder_info.setStyleSheet("color: #555555; font-size: 12px;")
        top_bar.addWidget(self.lbl_folder_info)

        top_bar.addStretch()

        self.btn_start = QPushButton("Start")
        self.btn_start.setFixedWidth(85)
        self.btn_start.setStyleSheet("font-weight: bold;")
        self.btn_start.clicked.connect(self._on_start_clicked)
        top_bar.addWidget(self.btn_start)

        self.btn_pause = QPushButton("Pause")
        self.btn_pause.setFixedWidth(85)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._on_pause_clicked)
        top_bar.addWidget(self.btn_pause)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setFixedWidth(85)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop_clicked)
        top_bar.addWidget(self.btn_stop)

        self.btn_settings = QPushButton("Settings")
        self.btn_settings.setFixedWidth(90)
        self.btn_settings.clicked.connect(self._on_settings_clicked)
        top_bar.addWidget(self.btn_settings)

        root_layout.addLayout(top_bar)

        # 2. Real-time Telemetry Section
        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(12)

        # Upload Card
        self.box_upload = QGroupBox("Active Upload")
        upload_layout = QVBoxLayout(self.box_upload)

        self.lbl_upload_file = QLabel("No active upload")
        self.lbl_upload_file.setStyleSheet("font-weight: bold;")
        upload_layout.addWidget(self.lbl_upload_file)

        self.bar_upload = QProgressBar()
        self.bar_upload.setRange(0, 100)
        self.bar_upload.setValue(0)
        self.bar_upload.setTextVisible(True)
        upload_layout.addWidget(self.bar_upload)

        self.lbl_upload_stats = QLabel("Idle")
        self.lbl_upload_stats.setStyleSheet("color: #666666; font-size: 11px;")
        upload_layout.addWidget(self.lbl_upload_stats)

        cards_layout.addWidget(self.box_upload, 1)

        # Compression Card
        self.box_compression = QGroupBox("Video Compression (FFmpeg)")
        comp_layout = QVBoxLayout(self.box_compression)

        self.lbl_comp_file = QLabel("No compression active")
        self.lbl_comp_file.setStyleSheet("font-weight: bold;")
        comp_layout.addWidget(self.lbl_comp_file)

        self.bar_compression = QProgressBar()
        self.bar_compression.setRange(0, 100)
        self.bar_compression.setValue(0)
        self.bar_compression.setTextVisible(True)
        comp_layout.addWidget(self.bar_compression)

        self.lbl_comp_stats = QLabel("Idle")
        self.lbl_comp_stats.setStyleSheet("color: #666666; font-size: 11px;")
        comp_layout.addWidget(self.lbl_comp_stats)

        cards_layout.addWidget(self.box_compression, 1)

        root_layout.addLayout(cards_layout)

        # 3. Bottom Tabs (Logs & Sent History)
        self.tabs = QTabWidget(self)
        root_layout.addWidget(self.tabs, 1)

        # Tab: Live Logs
        tab_logs = QWidget()
        logs_layout = QVBoxLayout(tab_logs)
        logs_layout.setContentsMargins(6, 6, 6, 6)

        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(1000)
        self.log_viewer.setStyleSheet(
            "font-family: monospace; font-size: 12px; background-color: #1e1e1e; color: #d4d4d4;"
        )
        logs_layout.addWidget(self.log_viewer)

        log_actions = QHBoxLayout()
        btn_clear_logs = QPushButton("Clear Logs")
        btn_clear_logs.clicked.connect(self.log_viewer.clear)
        log_actions.addWidget(btn_clear_logs)
        log_actions.addStretch()
        logs_layout.addLayout(log_actions)

        self.tabs.addTab(tab_logs, "Live Logs")

        # Tab: Sent History
        tab_history = QWidget()
        hist_layout = QVBoxLayout(tab_history)
        hist_layout.setContentsMargins(6, 6, 6, 6)

        self.table_history = QTableWidget()
        self.table_history.setColumnCount(3)
        self.table_history.setHorizontalHeaderLabels(["Sent At", "Filename", "Full Path"])
        self.table_history.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table_history.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table_history.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        hist_layout.addWidget(self.table_history)

        hist_actions = QHBoxLayout()
        btn_refresh_hist = QPushButton("Refresh History")
        btn_refresh_hist.clicked.connect(self._refresh_history_table)
        hist_actions.addWidget(btn_refresh_hist)

        btn_clear_hist = QPushButton("Clear History")
        btn_clear_hist.clicked.connect(self._on_clear_history_clicked)
        hist_actions.addWidget(btn_clear_hist)
        hist_actions.addStretch()
        hist_layout.addLayout(hist_actions)

        self.tabs.addTab(tab_history, "Sent History")

        # Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.lbl_sb_sent_count = QLabel("0 files sent")
        self.status_bar.addPermanentWidget(self.lbl_sb_sent_count)

    def _connect_signals(self) -> None:
        sig = self.worker.signals

        # Status & lifecycle
        sig.status_changed.connect(self._on_status_changed)
        sig.log_received.connect(self._on_log_received)
        sig.error_occurred.connect(self._on_error_occurred)

        # Scans & folders
        sig.scan_started.connect(lambda f: self._append_log(f"Scan started on {f}", "INFO"))
        sig.scan_finished.connect(
            lambda t, s, p: self._append_log(f"Scan finished: {t} total, {s} sent, {p} pending.", "INFO")
        )
        sig.folder_started.connect(
            lambda f, n, p, s: self._append_log(f"Folder started: {n} ({p} pending)", "INFO")
        )
        sig.folder_finished.connect(
            lambda f, n: self._append_log(f"Folder completed: {n}", "INFO")
        )

        # Upload events
        sig.upload_started.connect(self._on_upload_started)
        sig.upload_progress.connect(self._on_upload_progress)
        sig.upload_finished.connect(self._on_upload_finished)
        sig.upload_failed.connect(self._on_upload_failed)

        # Compression events
        sig.compression_started.connect(self._on_compression_started)
        sig.compression_progress.connect(self._on_compression_progress)
        sig.compression_finished.connect(self._on_compression_finished)

    def _on_start_clicked(self) -> None:
        self.btn_start.setEnabled(False)
        self.btn_start.setText("Connecting...")

        # Test/establish connection
        QTimer.singleShot(50, self._do_start)

    def _do_start(self) -> None:
        if not self.worker.connect_telegram():
            QMessageBox.critical(
                self,
                "Connection Failed",
                "Could not connect to Telegram. Please check credentials in Settings.",
            )
            self._update_status_display("disconnected", "Connection failed")
            self.btn_start.setText("Start")
            self.btn_start.setEnabled(True)
            return

        self.worker.start()
        self._update_status_display("running", "Running")

    def _on_pause_clicked(self) -> None:
        if self.worker.is_paused():
            self.worker.resume()
            self._update_status_display("running", "Running")
        else:
            self.worker.pause()
            self._update_status_display("paused", "Paused")

    def _on_stop_clicked(self) -> None:
        self.worker.stop()
        self._update_status_display("stopped", "Stopped")

    def _on_settings_clicked(self) -> None:
        dialog = SettingsDialog(self.cfg, parent=self)
        dialog.config_saved.connect(self._on_config_updated)
        dialog.exec()

    def _on_config_updated(self, new_cfg: Dict[str, Any]) -> None:
        self.cfg = new_cfg
        save_config(self.cfg, self.config_path)
        self.lbl_folder_info.setText(self._get_folder_info_text())
        self.worker.reload_config(self.cfg)
        self.db = SentFilesDB(self.cfg.get("db_file", "sent_files.db"))
        if self.tray is not None:
            self.tray.set_notifications_enabled(self.cfg.get("enable_notifications", True))
        self._refresh_history_table()

    def _update_status_display(self, status: str, text: str) -> None:
        color_map = {
            "running": "#4CAF50",
            "paused": "#FF9800",
            "stopped": "#F44336",
            "connected": "#2196F3",
            "disconnected": "#F44336",
            "idle": "#888888",
        }
        color = color_map.get(status.lower(), "#888888")
        self.lbl_status_badge.setText(f"● {text.upper()}")
        self.lbl_status_badge.setStyleSheet(
            f"font-weight: bold; font-size: 14px; color: {color}; padding: 4px 8px;"
        )

        is_running = self.worker.is_running()
        is_paused = self.worker.is_paused()

        self.btn_start.setEnabled(not is_running)
        self.btn_start.setText("Start")
        self.btn_pause.setEnabled(is_running)
        self.btn_pause.setText("Resume" if is_paused else "Pause")
        self.btn_stop.setEnabled(is_running)

        if self.tray is not None:
            self.tray.set_engine_state(is_running, is_paused)
    def _on_status_changed(self, status: str, data: dict) -> None:
        self._update_status_display(status, status.capitalize())

    def _on_upload_started(self, path: str, filename: str, ftype: str, size: int) -> None:
        mb = size / (1024 ** 2)
        self.lbl_upload_file.setText(f"{filename} ({mb:.1f} MB)")
        self.bar_upload.setValue(0)
        self.lbl_upload_stats.setText(f"Starting {ftype} upload...")

    def _on_upload_progress(
        self, path: str, filename: str, sent: int, total: int, speed: float, pct: int, bar: str
    ) -> None:
        self.bar_upload.setValue(pct)
        sent_mb = sent / (1024 ** 2)
        tot_mb = total / (1024 ** 2)
        self.lbl_upload_stats.setText(f"{sent_mb:.1f} / {tot_mb:.1f} MB  •  {speed:.1f} MB/s")

    def _on_upload_finished(self, path: str, filename: str, size: int) -> None:
        self.bar_upload.setValue(100)
        self.lbl_upload_stats.setText("Completed")
        self._refresh_history_table()
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Upload Complete", f"{filename} uploaded successfully.")

    def _on_upload_failed(self, path: str, filename: str) -> None:
        self.lbl_upload_stats.setText("<font color='red'>Upload failed</font>")
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Upload Failed", f"Failed to upload {filename}", QSystemTrayIcon.Warning)

    def _on_compression_started(self, path: str, filename: str, size_mb: float, target_mb: float) -> None:
        self.lbl_comp_file.setText(f"{filename} ({size_mb:.0f} MB -> target {target_mb:.0f} MB)")
        self.bar_compression.setValue(0)
        self.lbl_comp_stats.setText("Compressing...")

    def _on_compression_progress(
        self, path: str, filename: str, pct: int, speed: str, eta: str, bar: str
    ) -> None:
        self.bar_compression.setValue(pct)
        self.lbl_comp_stats.setText(f"{speed}x {eta}")

    def _on_compression_finished(
        self, path: str, filename: str, comp_path: str, final_mb: float
    ) -> None:
        self.bar_compression.setValue(100)
        self.lbl_comp_stats.setText(f"Finished: {final_mb:.1f} MB")

    def _on_log_received(self, level: str, message: str, ts: float) -> None:
        self._append_log(message, level)

    def _on_error_occurred(self, message: str) -> None:
        self._append_log(f"ERROR: {message}", "ERROR")

    def _append_log(self, text: str, level: str = "INFO") -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        self.log_viewer.appendPlainText(f"[{time_str}] {level:<7} {text}")
        self.log_viewer.moveCursor(QTextCursor.End)

    def _refresh_history_table(self) -> None:
        records = self.db.list_recent(limit=100)
        self.table_history.setRowCount(len(records))
        for row, rec in enumerate(records):
            self.table_history.setItem(row, 0, QTableWidgetItem(rec.get("sent_at", "")))
            self.table_history.setItem(row, 1, QTableWidgetItem(rec.get("filename", "")))
            self.table_history.setItem(row, 2, QTableWidgetItem(rec.get("file_path", "")))

        count = self.db.count()
        self.lbl_sb_sent_count.setText(f"{count} file(s) sent")

    def _on_clear_history_clicked(self) -> None:
        reply = QMessageBox.question(
            self,
            "Reset History",
            "Are you sure you want to clear upload history? This will allow previously sent files to be uploaded again.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.db.clear()
            self._refresh_history_table()
    def set_tray_icon(self, tray: AppTrayIcon) -> None:
        self.tray = tray
        self.tray.set_notifications_enabled(self.cfg.get("enable_notifications", True))
        self.tray.request_show_window.connect(self._restore_from_tray)
        self.tray.request_toggle_pause.connect(self._on_pause_clicked)
        self.tray.request_open_settings.connect(self._on_settings_clicked)
        self.tray.request_quit.connect(self.force_quit)

    def _restore_from_tray(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.activateWindow()
        self.raise_()

    def force_quit(self) -> None:
        self._allow_close = True
        self.worker.stop()
        if self.tray is not None:
            self.tray.hide()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._allow_close and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            self.tray.notify(
                "tgupsend Running in Background",
                "The uploader is running minimized in the system tray. Use the tray menu to open or quit.",
            )
        else:
            self.worker.stop()
            event.accept()
