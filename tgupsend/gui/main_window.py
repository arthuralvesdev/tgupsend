"""
Main application dashboard window for tgupsend.
Provides real-time upload telemetry, video compression progress, history, and live logs.
"""

from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Optional

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QTextCursor, QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QPlainTextEdit,
    QGroupBox,
    QStatusBar,
    QInputDialog,
    QMessageBox,
    QSystemTrayIcon,
)

from tgupsend.core.attention import issue_reason
from tgupsend.core.config import (
    get_watch_folders,
    load_config,
    redact_log_text,
    resolve_config_path,
    resolve_profile_paths,
    save_config,
)
from tgupsend.gui.worker import EngineWorker
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon


_PAUSABLE = {"waiting", "retry"}
_CANCELLABLE = _PAUSABLE | {"paused"}
_RETRYABLE = {"retry", "recoverable_failure", "permanent_failure", "cancelled"}
_ACTIVE = {"validating", "compressing", "validating_compression", "ready", "transferring", "uploading"}


def _status_text(state: str) -> str:
    stages = {"transferring": "Uploading", "uploading": "Waiting for Telegram", "sent": "Delivered"}
    return stages.get(state, state.replace("_", " ").capitalize())


def _counts_text(counts: dict) -> str:
    return "  ·  ".join(f"{_status_text(state)}: {n}" for state, n in sorted(counts.items()) if n)


def _retry_time(value: Optional[float]) -> str:
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S") if value else "—"


def _size_text(size: Optional[int]) -> str:
    return f"{size / 1024 ** 2:,.1f} MB" if size is not None else "—"



class MainWindow(QMainWindow):
    """Main desktop window for monitoring and controlling tgupsend."""

    def __init__(self, config_path: Optional[str] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.config_path = resolve_config_path(config_path)
        self.cfg = load_config(self.config_path)
        self._runtime_cfg = resolve_profile_paths(self.config_path, self.cfg)
        self.tray: Optional[AppTrayIcon] = None
        self._exit_application = False
        self._closing = False
        self._shutdown_complete = False
        self._running = False
        self._paused = False
        self._engine_command = ""
        self._engine_status = "idle"
        self._history_pending = False
        self._history_dirty = False
        self._jobs: dict[str, dict] = {}
        self._job_rows: dict[str, QTableWidgetItem] = {}
        self._job_by_path: dict[str, str] = {}
        self._job_activity: dict[str, str] = {}
        self._pending_job_controls: set[str] = set()
        self._attention_busy = False
        self._folder_rows: dict[str, QTableWidgetItem] = {}
        self._upload_path = ""
        self._compression_path = ""
        self._compression_encoder_text = ""
        self._compression_stats = ""
        self._readiness_path = ""

        self.setWindowTitle("tgupsend — Telegram Media Uploader")
        self.resize(920, 680)
        self.setMinimumSize(780, 540)

        self.worker = EngineWorker(self._runtime_cfg, parent=self)

        self.setWindowIcon(create_default_app_icon())
        self._init_ui()
        self._connect_signals()
        self._attention_timer = QTimer(self)
        self._attention_timer.setSingleShot(True)
        self._attention_timer.setInterval(80)
        self._attention_timer.timeout.connect(self._refresh_attention)
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(300)
        self._history_timer.timeout.connect(self._refresh_history_table)
        self._reset_folders()
        self._refresh_controls()
        self._refresh_history_table()

    def _get_folder_info_text(self) -> str:
        folders = get_watch_folders(self._runtime_cfg)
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
        self.lbl_folder_info.setTextFormat(Qt.PlainText)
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
        self.lbl_upload_file.setTextFormat(Qt.PlainText)
        self.lbl_upload_file.setWordWrap(True)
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
        self.lbl_comp_file.setTextFormat(Qt.PlainText)
        self.lbl_comp_file.setWordWrap(True)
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
        self.lbl_readiness = QLabel("File readiness: idle")
        self.lbl_readiness.setTextFormat(Qt.PlainText)
        self.lbl_readiness.setWordWrap(True)
        root_layout.addWidget(self.lbl_readiness)

        # Queue, folder aggregates, and bounded operational history.
        self.tabs = QTabWidget(self)
        root_layout.addWidget(self.tabs, 1)
        self._init_queue_tab()
        self._init_folders_tab()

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

        self.table_history = self._table(["Sent At", "Filename", "Full Path"])
        hist_layout.addWidget(self.table_history)

        hist_actions = QHBoxLayout()
        self.btn_refresh_hist = QPushButton("Refresh History")
        self.btn_refresh_hist.clicked.connect(self._refresh_history_table)
        hist_actions.addWidget(self.btn_refresh_hist)

        self.btn_clear_hist = QPushButton("Clear History")
        self.btn_clear_hist.clicked.connect(self._on_clear_history_clicked)
        hist_actions.addWidget(self.btn_clear_hist)
        hist_actions.addStretch()
        hist_layout.addLayout(hist_actions)

        self.tabs.addTab(tab_history, "Sent History")

        # Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.lbl_connection = QLabel("Telegram: not connected")
        self.status_bar.addPermanentWidget(self.lbl_connection)
        self.lbl_sb_sent_count = QLabel("0 files sent")
        self.status_bar.addPermanentWidget(self.lbl_sb_sent_count)

    @staticmethod
    def _table(columns: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _init_queue_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.lbl_queue_counts = QLabel("Start monitoring to load the queue.")
        self.lbl_queue_counts.setTextFormat(Qt.PlainText)
        self.lbl_queue_counts.setWordWrap(True)
        layout.addWidget(self.lbl_queue_counts)

        attention = QGroupBox("Needs attention")
        attention_layout = QVBoxLayout(attention)
        self.attention_summary = QLabel("Start monitoring to check for issues.")
        attention_layout.addWidget(self.attention_summary)
        self.attention_tree = QTreeWidget()
        self.attention_tree.setHeaderLabels(["Issue", "Jobs", "Source folder"])
        self.attention_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.attention_tree.setColumnWidth(1, 60)
        self.attention_tree.setMinimumHeight(52)
        self.attention_tree.setMaximumHeight(125)
        self.attention_tree.itemSelectionChanged.connect(self._refresh_attention_controls)
        self.attention_tree.itemActivated.connect(self._open_attention_job)
        attention_layout.addWidget(self.attention_tree)
        attention_actions = QHBoxLayout()
        self.btn_attention_recheck = QPushButton("Recheck Sources")
        self.btn_attention_recheck.clicked.connect(lambda: self._recheck_attention(False))
        attention_actions.addWidget(self.btn_attention_recheck)
        self.btn_attention_document = QPushButton("Upload WebP as Document…")
        self.btn_attention_document.clicked.connect(lambda: self._recheck_attention(True))
        attention_actions.addWidget(self.btn_attention_document)
        self.btn_attention_open = QPushButton("Open Job")
        self.btn_attention_open.clicked.connect(
            lambda: self._open_attention_job(self.attention_tree.currentItem())
        )
        attention_actions.addWidget(self.btn_attention_open)
        attention_actions.addStretch()
        attention_layout.addLayout(attention_actions)
        layout.addWidget(attention)

        self.table_jobs = self._table(["File", "State", "Attempts", "Size", "Next Retry"])
        header = self.table_jobs.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table_jobs.setColumnWidth(1, 145)
        self.table_jobs.setColumnWidth(2, 70)
        self.table_jobs.setColumnWidth(4, 155)
        self.table_jobs.itemSelectionChanged.connect(self._refresh_job_selection)
        layout.addWidget(self.table_jobs, 1)

        self.job_details = QPlainTextEdit()
        self.job_details.setReadOnly(True)
        self.job_details.setFixedHeight(77)
        layout.addWidget(self.job_details)

        actions = QHBoxLayout()
        self.btn_job_pause = QPushButton("Pause Job")
        self.btn_job_pause.clicked.connect(self._toggle_job_pause)
        actions.addWidget(self.btn_job_pause)
        self.btn_job_cancel = QPushButton("Cancel Job")
        self.btn_job_cancel.clicked.connect(lambda: self._submit_job_control("cancel"))
        actions.addWidget(self.btn_job_cancel)
        self.btn_job_retry = QPushButton("Retry Job")
        self.btn_job_retry.clicked.connect(lambda: self._submit_job_control("retry"))
        actions.addWidget(self.btn_job_retry)
        self.btn_job_reconcile = QPushButton("Check Delivery…")
        self.btn_job_reconcile.setToolTip("Check Telegram for an unconfirmed delivery without resending.")
        self.btn_job_reconcile.clicked.connect(self._diagnose_delivery)
        actions.addWidget(self.btn_job_reconcile)
        self.btn_retry_unconfirmed = QPushButton("Retry Unconfirmed…")
        self.btn_retry_unconfirmed.clicked.connect(self._retry_unconfirmed)
        actions.addWidget(self.btn_retry_unconfirmed)
        actions.addStretch()
        layout.addLayout(actions)
        self.tabs.addTab(tab, "Queue")

    def _init_folders_tab(self) -> None:
        self.table_folders = self._table(["Folder", "Status", "Jobs by State"])
        self.table_folders.setColumnWidth(0, 285)
        self.table_folders.setColumnWidth(1, 140)
        self.tabs.addTab(self.table_folders, "Folders")

    def _connect_signals(self) -> None:
        sig = self.worker.signals
        sig.status_changed.connect(self._on_status_changed)
        sig.job_changed.connect(self._on_job_changed)
        sig.folder_status.connect(self._on_folder_status)
        sig.queue_status.connect(self._on_queue_status)
        sig.log_received.connect(self._on_log_received)
        sig.error_occurred.connect(self._on_error_occurred)
        sig.scan_started.connect(self._on_scan_started)
        sig.scan_finished.connect(self._on_scan_finished)
        sig.folder_started.connect(self._on_folder_started)
        sig.folder_finished.connect(self._on_folder_finished)
        sig.file_checking.connect(self._on_file_checking)
        sig.file_stable.connect(self._on_file_stable)
        sig.file_skipped.connect(self._on_file_skipped)
        sig.upload_started.connect(self._on_upload_started)
        sig.upload_progress.connect(self._on_upload_progress)
        sig.upload_finished.connect(self._on_upload_finished)
        sig.upload_failed.connect(self._on_upload_failed)
        sig.compression_started.connect(self._on_compression_started)
        sig.compression_progress.connect(self._on_compression_progress)
        sig.compression_encoder.connect(self._on_compression_encoder)
        sig.compression_finished.connect(self._on_compression_finished)
        sig.flood_wait.connect(self._on_flood_wait)
        self.worker.lifecycle_finished.connect(self._on_lifecycle_finished)
        self.worker.view_reset.connect(self._reset_queue_view)
        self.worker.job_control_finished.connect(self._on_job_control_finished)
        self.worker.history_updated.connect(self._show_history)
        self.worker.logs_ready.connect(self._on_logs_ready, Qt.QueuedConnection)
        self.worker.shutdown_finished.connect(self._on_shutdown_finished)

    def _begin_command(self, command: str) -> bool:
        if self._closing or self._engine_command:
            return False
        self._engine_command = command
        self._refresh_controls()
        return True

    def _on_start_clicked(self) -> None:
        if not self._running and self._begin_command("start"):
            self.worker.start()

    def _on_pause_clicked(self) -> None:
        command = "resume" if self._paused else "pause"
        if self._running and self._begin_command(command):
            self.worker.set_paused(command == "pause")

    def _on_stop_clicked(self) -> None:
        if self._running and self._begin_command("stop"):
            self.worker.stop()

    def _on_settings_clicked(self) -> None:
        if not self.btn_settings.isEnabled():
            return
        dialog = SettingsDialog(self.cfg, parent=self, profile_dir=os.path.dirname(self.config_path))
        dialog.config_saved.connect(self._on_config_updated)
        dialog.exec()
        dialog.deleteLater()

    @Slot(dict)
    def _on_config_updated(self, new_cfg: dict) -> None:
        if not self._begin_command("reload"):
            return
        try:
            runtime_cfg = resolve_profile_paths(self.config_path, new_cfg)
            save_config(new_cfg, self.config_path)
        except (OSError, ValueError) as exc:
            self._engine_command = ""
            self._refresh_controls()
            QMessageBox.warning(self, "Settings not saved", redact_log_text(str(exc)))
            return
        self.cfg = new_cfg
        self._runtime_cfg = runtime_cfg
        self.lbl_folder_info.setText(self._get_folder_info_text())
        if self.tray is not None:
            self.tray.set_notifications_enabled(self.cfg.get("enable_notifications", True))
        self.worker.reload_config(runtime_cfg)

    @Slot(str, bool, bool)
    def _on_lifecycle_finished(self, command: str, running: bool, paused: bool) -> None:
        self._engine_command = ""
        self._running = running
        self._paused = paused
        self._engine_status = "paused" if paused else "running" if running else "stopped"
        if not running:
            self._set_connection("not connected")
            self.lbl_readiness.setText("File readiness: idle")
            if command == "start":
                self.status_bar.showMessage("Monitoring could not start. See Live Logs.", 7000)
        self._refresh_controls()

    @Slot(str, dict)
    def _on_status_changed(self, status: str, data: dict) -> None:
        connection = data.get("connection")
        if connection or status in {"connected", "disconnected", "connecting", "reconnecting"}:
            self._set_connection(connection or status, data.get("error") or "")
        elif status in {"running", "paused", "stopped"}:
            self._engine_status = status
            self._running = status != "stopped"
            self._paused = status == "paused"
            if not self._running:
                self._set_connection("not connected")
            self._refresh_controls()

    def _set_connection(self, status: str, detail: str = "") -> None:
        self.lbl_connection.setText(f"Telegram: {_status_text(status).lower()}")
        self.lbl_connection.setToolTip(detail)

    def _refresh_controls(self) -> None:
        available = not self._closing and not self._engine_command
        text = {
            "start": "Starting",
            "pause": "Pausing",
            "resume": "Resuming",
            "stop": "Stopping",
            "reload": "Applying settings",
        }.get(self._engine_command, _status_text(self._engine_status))
        if self._closing:
            text = "Shutting down"
        color = {"running": "#4CAF50", "paused": "#FF9800"}.get(self._engine_status, "#888888")
        self.lbl_status_badge.setText(f"● {text.upper()}")
        self.lbl_status_badge.setStyleSheet(
            f"font-weight: bold; font-size: 14px; color: {color}; padding: 4px 8px;"
        )
        self.btn_start.setEnabled(available and not self._running)
        self.btn_pause.setEnabled(available and self._running)
        self.btn_pause.setText("Resume" if self._paused else "Pause")
        self.btn_stop.setEnabled(available and self._running)
        self.btn_settings.setEnabled(available)
        self.btn_refresh_hist.setEnabled(available and not self._history_pending)
        self.btn_clear_hist.setEnabled(available and not self._running and not self._history_pending)
        self._refresh_job_selection()
        if self.tray is not None:
            self.tray.set_engine_state(self._running, self._paused)
            self.tray.action_pause.setEnabled(available and self._running)
            self.tray.action_settings.setEnabled(available)

    @Slot()
    def _reset_queue_view(self) -> None:
        self._jobs.clear()
        self._job_rows.clear()
        self._job_by_path.clear()
        self._job_activity.clear()
        self._pending_job_controls.clear()
        self._attention_busy = False
        self.attention_tree.clear()
        self.attention_summary.setText("Waiting for the queue snapshot.")
        self.table_jobs.setRowCount(0)
        self.lbl_queue_counts.setText("Waiting for the queue snapshot.")
        self._reset_folders()
        self._set_connection("not connected")
        self._upload_path = self._compression_path = self._readiness_path = ""
        self.lbl_upload_file.setText("No active upload")
        self.lbl_upload_stats.setText("Idle")
        self.bar_upload.setValue(0)
        self.lbl_comp_file.setText("No compression active")
        self.lbl_comp_stats.setText("Idle")
        self.bar_compression.setValue(0)
        self.lbl_readiness.setText("File readiness: idle")
        self._refresh_job_selection()

    def _reset_folders(self) -> None:
        self._folder_rows.clear()
        self.table_folders.setRowCount(0)
        for folder in get_watch_folders(self._runtime_cfg):
            self._on_folder_status({"folder": folder, "status": "watch_root"})

    @Slot(dict)
    def _on_folder_status(self, payload: dict) -> None:
        path = payload.get("folder")
        if not path:
            return
        key = os.path.normcase(path)
        item = self._folder_rows.get(key)
        if item is None:
            row = self.table_folders.rowCount()
            self.table_folders.insertRow(row)
            item = QTableWidgetItem(path)
            item.setToolTip(path)
            self.table_folders.setItem(row, 0, item)
            self._folder_rows[key] = item
        row = item.row()
        self.table_folders.setItem(row, 1, QTableWidgetItem(_status_text(payload.get("status", ""))))
        counts = _counts_text(payload.get("counts") or {}) or "—"
        summary = QTableWidgetItem(counts)
        summary.setToolTip(counts)
        self.table_folders.setItem(row, 2, summary)

    @Slot(dict)
    def _on_queue_status(self, payload: dict) -> None:
        self.lbl_queue_counts.setText(_counts_text(payload.get("counts", payload)) or "Queue is empty.")

    @Slot()
    def _refresh_attention(self) -> None:
        previous = self.attention_tree.currentItem()
        selected = previous.data(0, Qt.UserRole) if previous is not None else None
        expanded = {
            item.data(0, Qt.UserRole)
            for index in range(self.attention_tree.topLevelItemCount())
            if (item := self.attention_tree.topLevelItem(index)).isExpanded()
        }
        groups = defaultdict(list)
        for job in self._jobs.values():
            issue = job.get("issue")
            if issue:
                folder = job["folder"]
                groups[(issue, folder)].append(job)

        self.attention_tree.clear()
        for (issue, folder), jobs in sorted(groups.items()):
            key = (issue, folder)
            available = any(job["folder_available"] for job in jobs)
            status = "Available" if available else "Folder missing or unavailable"
            item = QTreeWidgetItem([issue_reason(issue), str(len(jobs)), f"{status} · {folder}"])
            item.setData(0, Qt.UserRole, key)
            item.setData(2, Qt.UserRole, available)
            item.setToolTip(2, folder)
            self.attention_tree.addTopLevelItem(item)
            for job in jobs:
                child = QTreeWidgetItem([job["filename"]])
                child.setData(0, Qt.UserRole, job["id"])
                child.setToolTip(0, job["path"])
                item.addChild(child)
                if selected == job["id"]:
                    self.attention_tree.setCurrentItem(child)
            item.setExpanded(key in expanded)
            if selected == key:
                self.attention_tree.setCurrentItem(item)
        self.attention_summary.setText(
            f"{sum(map(len, groups.values()))} job(s) in {len(groups)} issue(s). Expand an issue to see its jobs."
            if groups else "No issues need attention."
        )
        self._refresh_attention_controls()

    def _refresh_attention_controls(self) -> None:
        current = self.attention_tree.currentItem()
        group = None if current is None else (current.parent() or current)
        cause = group.data(0, Qt.UserRole)[0] if group is not None else None
        source_available = group is not None and group.data(2, Qt.UserRole)
        enabled = bool(group is not None and self._running and not self._closing and not self._engine_command
                       and not self._attention_busy)
        self.btn_attention_open.setEnabled(bool(current is not None and current.parent() is not None))
        self.btn_attention_recheck.setEnabled(
            enabled and cause != "ambiguous" and (not source_available or cause in {"source", "exif", "media"})
        )
        self.btn_attention_document.setEnabled(enabled and source_available and cause == "exif")

    def _open_attention_job(self, item: QTreeWidgetItem | None) -> None:
        if item is not None and item.parent() is not None:
            job = self._job_rows.get(item.data(0, Qt.UserRole))
            if job is not None:
                self.table_jobs.selectRow(job.row())
                self.table_jobs.setFocus()

    def _recheck_attention(self, as_document: bool) -> None:
        button = self.btn_attention_document if as_document else self.btn_attention_recheck
        if not button.isEnabled():
            return
        current = self.attention_tree.currentItem()
        items = [current] if current.parent() else [current.child(i) for i in range(current.childCount())]
        ids = [item.data(0, Qt.UserRole) for item in items]
        if as_document and QMessageBox.question(
            self, "Upload WebP as Document",
            f"Check {len(ids)} file(s) and upload verified images as documents? The original files will be preserved.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        self._attention_busy = True
        self._refresh_attention_controls()
        self.worker.recheck_sources(ids, as_document=as_document)

    @Slot(dict)
    def _on_job_changed(self, job: dict) -> None:
        job_id = job.get("id")
        if job_id is None:
            return
        state = job.get("state") or ""
        path = job.get("path") or ""
        if job.get("issue") or self._jobs.get(job_id, {}).get("issue"):
            if not self._attention_timer.isActive():
                self._attention_timer.start()
        if state == "uploading" and path == self._upload_path:
            self.lbl_upload_stats.setText("Waiting for Telegram")
        if state in _ACTIVE:
            self._job_by_path[path] = job_id
        else:
            self._job_activity.pop(job_id, None)
            if self._job_by_path.get(path) == job_id:
                del self._job_by_path[path]
            if self._readiness_path == path:
                self._readiness_path = ""
                self.lbl_readiness.setText("File readiness: idle")
            if self._compression_path == path and self.bar_compression.value() < 100:
                self.lbl_comp_stats.setText(_status_text(state))
        # Completed deliveries already have their own history tab.
        if state == "sent":
            item = self._job_rows.pop(job_id, None)
            self._jobs.pop(job_id, None)
            if item is not None:
                self.table_jobs.removeRow(item.row())
            return

        self._jobs[job_id] = job
        if job.get("delivery_check"):
            self.status_bar.showMessage("Telegram could not verify a match. See the job details.", 6500)
        item = self._job_rows.get(job_id)
        if item is None:
            row = self.table_jobs.rowCount()
            self.table_jobs.insertRow(row)
            item = QTableWidgetItem(job.get("filename") or os.path.basename(path))
            item.setData(Qt.UserRole, job_id)
            item.setToolTip(path)
            self.table_jobs.setItem(row, 0, item)
            self._job_rows[job_id] = item
        row = item.row()
        for column, value in enumerate(
            (_status_text(state), str(job.get("attempts", 0)), _size_text(job.get("size_bytes")),
             _retry_time(job.get("next_attempt"))), 1
        ):
            cell = self.table_jobs.item(row, column)
            if cell is None:
                self.table_jobs.setItem(row, column, QTableWidgetItem(value))
            elif cell.text() != value:
                cell.setText(value)
        if self.table_jobs.currentRow() == row:
            self._refresh_job_selection()

    def _selected_job(self) -> Optional[dict]:
        selected = self.table_jobs.selectionModel().selectedRows()
        if not selected:
            return None
        item = self.table_jobs.item(selected[0].row(), 0)
        return self._jobs.get(item.data(Qt.UserRole)) if item is not None else None

    @Slot()
    def _refresh_job_selection(self) -> None:
        job = self._selected_job()
        state = job.get("state", "") if job else ""
        available = bool(
            job and self._running and not self._closing and not self._engine_command
            and job["id"] not in self._pending_job_controls
        )
        self.btn_job_pause.setEnabled(available and (state in _PAUSABLE or state == "paused"))
        self.btn_job_pause.setText("Resume Job" if state == "paused" else "Pause Job")
        self.btn_job_cancel.setEnabled(available and state in _CANCELLABLE)
        self.btn_job_retry.setEnabled(available and state in _RETRYABLE)
        self.btn_job_reconcile.setEnabled(available and state == "ambiguous")
        self.btn_retry_unconfirmed.setEnabled(available and state == "ambiguous")
        self._refresh_attention_controls()
        if job:
            details = [job["path"]]
            if error := job.get("error"):
                details.append(redact_log_text(error))
            if activity := self._job_activity.get(job["id"]):
                details.append(activity)
            if state == "ambiguous":
                parts = job.get("committed_parts", 0)
                if parts:
                    details.append(f"Telegram confirmed {parts} earlier part(s). Check part {parts + 1}.")
                details.append(job.get("delivery_check") or
                               "Telegram may have accepted this upload. Check delivery before deciding whether to retry.")
            text = "\n".join(details)
        else:
            text = "Select a job to see details."
        if text != self.job_details.toPlainText():
            self.job_details.setPlainText(text)

    def _set_job_activity(self, path: str, text: str) -> None:
        if (job_id := self._job_by_path.get(path)) is None:
            return
        self._job_activity[job_id] = text
        item = self._job_rows.get(job_id)
        if item is not None and item.row() == self.table_jobs.currentRow():
            self._refresh_job_selection()

    def _toggle_job_pause(self) -> None:
        job = self._selected_job()
        if job:
            self._submit_job_control("resume" if job["state"] == "paused" else "pause")

    def _diagnose_delivery(self) -> None:
        job = self._selected_job()
        if not job or not self.btn_job_reconcile.isEnabled():
            return
        value, accepted = QInputDialog.getText(
            self,
            "Check Delivery",
            "Enter the Telegram message ID to verify a match, or leave it blank to check recent messages.",
        )
        if not accepted:
            return
        value = value.strip()
        message_id = None
        if value:
            if not (len(value) <= 10 and value.isascii() and value.isdecimal() and 0 < int(value) <= 2**31 - 1):
                QMessageBox.warning(self, "Invalid Message ID", "Enter a positive Telegram message ID.")
                return
            message_id = int(value)
        if (selected := self._selected_job()) and selected["id"] == job["id"]:
            self._submit_job_control("reconcile", message_id)

    def _retry_unconfirmed(self) -> None:
        job = self._selected_job()
        if not job or not self.btn_retry_unconfirmed.isEnabled():
            return
        label = job["filename"]
        if parts := job.get("committed_parts"):
            label += f" · part {parts + 1}"
        if QMessageBox.question(
            self, "Retry Unconfirmed Delivery",
            f"Have you verified that this attachment is missing from the Telegram destination?\n\n"
            f"{label}\n\nIf Telegram already accepted it, retrying could create a duplicate.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        selected = self._selected_job()
        revision = job.get("delivery_revision", 0)
        if selected and selected["id"] == job["id"] and selected.get("delivery_revision", 0) == revision:
            self._submit_job_control("retry_unconfirmed", revision)

    def _submit_job_control(self, action: str, message_id: Optional[int] = None) -> None:
        button = {
            "pause": self.btn_job_pause, "resume": self.btn_job_pause,
            "cancel": self.btn_job_cancel, "retry": self.btn_job_retry, "reconcile": self.btn_job_reconcile,
            "retry_unconfirmed": self.btn_retry_unconfirmed,
        }[action]
        if not button.isEnabled() or (job := self._selected_job()) is None:
            return
        job_id = job["id"]
        self._pending_job_controls.add(job_id)
        self._refresh_job_selection()
        self.worker.control_job(job_id, action, message_id)

    @Slot(object, str, bool)
    def _on_job_control_finished(self, job_id: str, action: str, applied: bool) -> None:
        self._pending_job_controls.discard(job_id)
        if action in {"recheck_sources", "document"}:
            self._attention_busy = False
            self._refresh_attention_controls()
            message = "Source recheck queued eligible files." if applied else "No files were ready to requeue. Check the source and job details."
            self.status_bar.showMessage(message, 6500)
            return
        self._refresh_job_selection()
        if not applied:
            self.status_bar.showMessage("Job action could not be applied. Check its current state or Live Logs.", 6500)
        elif action == "reconcile":
            self.status_bar.showMessage("Delivery check requested; nothing was resent.", 6500)

    @Slot(str, str, int, float)
    def _on_file_checking(self, path: str, filename: str, attempt: int, size_mb: float) -> None:
        self._readiness_path = path
        details = f"Checking {filename} (attempt {attempt}"
        details += f", {size_mb:.1f} MB)" if size_mb else ")"
        self.lbl_readiness.setText(f"File readiness: {details}")
        self._set_job_activity(path, details)

    @Slot(str, str)
    def _on_file_stable(self, path: str, filename: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(f"File readiness: {filename} is stable")
        self._set_job_activity(path, "Source file is stable")

    @Slot(str, str, str)
    def _on_file_skipped(self, path: str, filename: str, reason: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(f"File readiness: {filename} skipped ({reason})")

    @Slot(str, str, str, object)
    def _on_upload_started(self, path: str, filename: str, ftype: str, size: int) -> None:
        self._upload_path = path
        self.lbl_upload_file.setText(f"{filename} ({_size_text(size)})")
        self.bar_upload.setValue(0)
        text = "Uploading"
        self.lbl_upload_stats.setText(text)
        self._set_job_activity(path, text)

    @Slot(str, str, object, object, float, int, str)
    def _on_upload_progress(
        self, path: str, filename: str, sent: int, total: int, speed: float, pct: int, bar: str
    ) -> None:
        eta = timedelta(seconds=round((total - sent) / (speed * 1024 ** 2))) if speed > 0 and total > sent else None
        text = f"{_size_text(sent)} / {_size_text(total)} · {speed:.1f} MB/s"
        if eta is not None:
            text += f" · ETA {eta}"
        if path == self._upload_path:
            self.bar_upload.setValue(pct)
            self.lbl_upload_stats.setText(f"Uploading · {text}")
        self._set_job_activity(path, f"Transfer: {pct}% · {text}")

    @Slot(str, str, object)
    def _on_upload_finished(self, path: str, filename: str, size: int) -> None:
        if path == self._upload_path:
            self.bar_upload.setValue(100)
            self.lbl_upload_stats.setText("Delivered")
        if not self._history_timer.isActive():
            self._history_timer.start()
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Upload Complete", f"{filename} uploaded successfully.")

    @Slot(str, str)
    def _on_upload_failed(self, path: str, filename: str) -> None:
        if path == self._upload_path:
            self.lbl_upload_stats.setText("Upload not confirmed; see Queue")
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Upload Not Confirmed", filename, QSystemTrayIcon.Warning)

    @Slot(str, str, float, float)
    def _on_compression_started(self, path: str, filename: str, size_mb: float, target_mb: float) -> None:
        self._compression_path = path
        self._compression_encoder_text = str(self.cfg.get("encoder", "auto"))
        self.lbl_comp_file.setText(f"{filename} ({size_mb:.0f} MB → target {target_mb:.0f} MB)")
        self.bar_compression.setValue(0)
        self._set_compression_stats("Compressing")

    @Slot(str, str)
    def _on_compression_encoder(self, path: str, encoder: str) -> None:
        if path == self._compression_path and encoder != self._compression_encoder_text:
            self._compression_encoder_text = encoder
            self._set_compression_stats(self._compression_stats)

    def _set_compression_stats(self, text: str) -> None:
        self._compression_stats = text
        text = f"{text} · Encoder: {self._compression_encoder_text}"
        self.lbl_comp_stats.setText(text)
        self._set_job_activity(self._compression_path, f"Compression: {self.bar_compression.value()}% · {text}")

    @Slot(str, str, int, str, str, str)
    def _on_compression_progress(
        self, path: str, filename: str, pct: int, speed: str, eta: str, bar: str
    ) -> None:
        if path == self._compression_path:
            self.bar_compression.setValue(pct)
            self._set_compression_stats(f"{speed.removesuffix('x')}x {eta}".strip() if speed else eta or "Compressing")

    @Slot(str, str, str, float)
    def _on_compression_finished(self, path: str, filename: str, comp_path: str, final_mb: float) -> None:
        if path == self._compression_path:
            self.bar_compression.setValue(100)
            self._set_compression_stats(f"Finished: {final_mb:.1f} MB")

    @Slot(int)
    def _on_flood_wait(self, seconds: int) -> None:
        self.status_bar.showMessage(f"Telegram requested a {seconds}s wait.", 5000)

    @Slot(str)
    def _on_scan_started(self, path: str) -> None:
        self._append_log(f"Scan started on {path}")

    @Slot(int, int, int)
    def _on_scan_finished(self, total: int, skipped: int, pending: int) -> None:
        self._append_log(f"Scan finished: {total} total, {skipped} already sent, {pending} pending.")

    @Slot(str, str, int, int)
    def _on_folder_started(self, path: str, name: str, pending: int, sent: int) -> None:
        self._append_log(f"Folder started: {name} ({pending} pending)")

    @Slot(str, str)
    def _on_folder_finished(self, path: str, name: str) -> None:
        self._append_log(f"Folder completed: {name}")

    @Slot(str, str, float)
    def _on_log_received(self, level: str, message: str, ts: float) -> None:
        self._append_log(message, level, ts)

    @Slot()
    def _on_logs_ready(self) -> None:
        batch = self.worker.drain_logs()
        if batch:
            self.log_viewer.appendPlainText("\n".join(self._log_line(text, level, ts) for level, text, ts in batch))
            self.log_viewer.moveCursor(QTextCursor.End)

    @Slot(str)
    def _on_error_occurred(self, message: str) -> None:
        self._append_log(message, "ERROR")

    @staticmethod
    def _log_line(text: str, level: str, ts: Optional[float]) -> str:
        created = datetime.now() if ts is None else datetime.fromtimestamp(ts)
        return f"[{created:%H:%M:%S}] {level:<7} {text[:4000]}"

    def _append_log(self, text: str, level: str = "INFO", ts: Optional[float] = None) -> None:
        self.log_viewer.appendPlainText(self._log_line(text, level, ts))
        self.log_viewer.moveCursor(QTextCursor.End)

    @Slot()
    def _refresh_history_table(self) -> None:
        if self._closing:
            return
        if self._history_pending:
            self._history_dirty = True
            return
        self._history_pending = True
        self._refresh_controls()
        self.worker.refresh_history()

    @Slot(list, int)
    def _show_history(self, records: list[dict], count: int) -> None:
        self._history_pending = False
        if count >= 0:
            self.table_history.setRowCount(len(records))
            for row, rec in enumerate(records):
                for column, key in enumerate(("sent_at", "filename", "file_path")):
                    item = QTableWidgetItem(str(rec.get(key) or ""))
                    item.setToolTip(item.text())
                    self.table_history.setItem(row, column, item)
            self.lbl_sb_sent_count.setText(f"{count} file(s) sent")
        if self._history_dirty and not self._closing:
            self._history_dirty = False
            self._history_timer.start()
        self._refresh_controls()

    def _on_clear_history_clicked(self) -> None:
        reply = QMessageBox.question(
            self, "Clear Sent History",
            "Clear the sent-history list? Older entries without a recorded receipt may become "
            "eligible for upload again. Confirmed queue deliveries will not be resent.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply == QMessageBox.Yes and self.btn_clear_hist.isEnabled():
            self._history_pending = True
            self._refresh_controls()
            self.worker.clear_history()

    def set_tray_icon(self, tray: AppTrayIcon) -> None:
        self.tray = tray
        self.tray.set_notifications_enabled(self.cfg.get("enable_notifications", True))
        self.tray.request_show_window.connect(self._restore_from_tray)
        self.tray.request_toggle_pause.connect(self._on_pause_clicked)
        self.tray.request_open_settings.connect(self._on_settings_clicked)
        self.tray.request_quit.connect(self.force_quit)
        self._refresh_controls()

    def _restore_from_tray(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.activateWindow()
        self.raise_()

    def force_quit(self) -> None:
        self._exit_application = True
        self.close()

    @Slot()
    def _on_shutdown_finished(self) -> None:
        self._shutdown_complete = True
        self.close()
        if self._exit_application and (app := QApplication.instance()) is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._shutdown_complete:
            event.accept()
            return
        event.ignore()
        if not self._exit_application and self.tray is not None and self.tray.isVisible():
            self.hide()
            self.tray.notify(
                "tgupsend Running in Background",
                "Open or quit the uploader from the system tray.",
            )
            return
        if not self._closing:
            self._closing = True
            self._history_timer.stop()
            if self.tray is not None:
                self.tray.hide()
            self._refresh_controls()
            self.worker.shutdown()
