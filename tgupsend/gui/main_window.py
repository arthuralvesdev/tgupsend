"""
Main application dashboard window for tgupsend.
Provides real-time upload telemetry, video compression progress, history, and live logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import islice
from math import ceil
from time import time
from typing import Any, Optional

from PySide6.QtCore import Qt, QRect, QTimer, Slot
from PySide6.QtGui import QColor, QPainter, QTextCursor, QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QMainWindow,
    QWidget,
    QBoxLayout,
    QFrame,
    QGridLayout,
    QComboBox,
    QLineEdit,
    QScrollArea,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QStyle,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPlainTextEdit,
    QDialog,
    QMenu,
    QStatusBar,
    QInputDialog,
    QMessageBox,
    QSystemTrayIcon,
)

from tgupsend.core.config import (
    UPLOAD_ORDERS,
    get_watch_folders,
    load_config,
    redact_log_text,
    resolve_config_path,
    resolve_profile_paths,
    save_config,
)
from tgupsend.core.db import BULK_RETRY_STATES, QUEUE_PAGE_SIZE, QUEUE_STATES
from tgupsend.core.i18n import STRINGS, get_diagnoses, set_language, tr
from tgupsend.gui.health import HealthPanel
from tgupsend.gui.history import HistoryPanel
from tgupsend.gui.recovery import RecoveryPanel
from tgupsend.gui.worker import EngineWorker
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.preview import LibraryPreviewDialog
from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon
from tgupsend.gui.motion import ProgressAnimator, RotatingIconController, fade_in_widget
from tgupsend.gui.studio import (
    AMBER, CORAL, GREEN, MUTED, OUTLINE, PRIMARY, ElidedLabel, IconLabel as _symbol, SquircleIconBadge,
    apply_theme, icon, set_dynamic_property, set_tone, theme_color, ui_font,
)


_PAUSABLE = {"waiting", "retry"}
_CANCELLABLE = _PAUSABLE | {"paused"}
_RETRYABLE = {"retry", "recoverable_failure", "permanent_failure", "cancelled"}
_ACTIVE = {"validating", "compressing", "validating_compression", "ready", "transferring", "uploading"}
_PRIORITIZABLE = {"waiting", "retry", "ready", "paused"}
_SEND_NEXT = 10
_QUEUE_COLUMNS = ("file", "state", "attempts", "size", "next_retry", "folder", "priority")
_FOLDER_PAGE_SIZE = 48


@dataclass
class _FolderCard:
    frame: QFrame
    status: QLabel
    new_badge: QLabel
    counts: QLabel
    pause: QPushButton
    prioritize: QPushButton
    payload: dict

def _tone(state: str) -> str:
    if state in {"compressing", "validating_compression", "sent", "completed", "connected", "running"}:
        return GREEN
    if state in {"uploading", "transferring", "ready", "validating"}:
        return PRIMARY
    if state in {"retry", "paused", "ambiguous", "partial", "recoverable_failure"}:
        return AMBER
    if state in {"permanent_failure", "failed", "disconnected"}:
        return CORAL
    return OUTLINE


class _StateBadge(QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        text, cell.text = cell.text, ""
        cell.widget.style().drawControl(QStyle.CE_ItemViewItem, cell, painter, cell.widget)
        if not text:
            return
        color = theme_color(_tone(index.data(Qt.UserRole)))
        rect = QRect(cell.rect.x() + 14, cell.rect.center().y() - 10, cell.fontMetrics.horizontalAdvance(text) + 27, 21)
        painter.save()
        painter.setClipRect(cell.rect, Qt.IntersectClip)
        painter.setRenderHint(QPainter.Antialiasing)
        tint = QColor(color)
        tint.setAlpha(42)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(rect, 4, 4)
        painter.setBrush(color)
        painter.drawEllipse(rect.x() + 7, rect.center().y() - 2, 5, 5)
        painter.setPen(color)
        painter.setFont(cell.font)
        painter.drawText(rect.adjusted(17, 0, -4, 0), Qt.AlignVCenter, text)
        painter.restore()


def _label(text: str, role: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(role)
    return label


def _status_text(state: str) -> str:
    key = f"state.{state}"
    label = tr(key) if key in STRINGS else state.replace("_", " ")
    return label.capitalize()


def _job_status_text(job: dict) -> str:
    state = job["state"]
    encoding = job.get("encoding")
    if state == "waiting":
        return {
            "pending": tr("main.stage.awaiting_encoding"),
            "staged": tr("main.stage.encoded_awaiting_upload"),
        }.get(encoding, tr("main.stage.awaiting_upload"))
    if state == "validating":
        return tr("main.stage.checking_encoding") if encoding == "pending" else tr("main.stage.preparing_upload")
    if state == "compressing":
        return tr("main.stage.encoding")
    if state == "ready":
        return tr("main.stage.sending")
    if state in {"retry", "recoverable_failure", "permanent_failure"}:
        stage = tr("main.stage.error_encoding") if encoding == "pending" else tr("main.stage.error_upload")
        return tr("main.stage.error_retry" if state == "retry" else "main.stage.error_fail", stage=stage)
    return _status_text(state)


def _counts_text(counts: dict) -> str:
    return "  ·  ".join(f"{_status_text(state)}: {n}" for state, n in sorted(counts.items()) if n)


def _retry_time(value: Optional[float]) -> str:
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S") if value else "—"


def _size_text(size: Optional[int]) -> str:
    return f"{size / 1024 ** 2:,.1f} MB" if size is not None else "—"


def _duration_text(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    hours, remainder = divmod(max(0, ceil(seconds)), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _rate_text(rate: float | None) -> str:
    return "—" if rate is None else f"{rate:,.2f} MiB/s"


def _priority_text(priority: int) -> str:
    return tr("main.job.next_priority") if priority == _SEND_NEXT else f"{priority:+d}" if priority else "0"



class MainWindow(QMainWindow):
    """Main desktop window for monitoring and controlling tgupsend."""

    def __init__(self, config_path: Optional[str] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.config_path = resolve_config_path(config_path)
        self.cfg = load_config(self.config_path)
        set_language(self.cfg.get("language"))
        apply_theme(QApplication.instance(), self.cfg["theme"])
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
        self._history_token = 0
        self._history_query = (0, "", "", "", "")
        self._queue_token = 0
        self._queue_offset = 0
        self._queue_pending = False
        self._queue_dirty = False
        self._batch_pending = False
        self._health_pending = False
        self._connection = "not connected"
        self._jobs: dict[str, dict] = {}
        self._job_rows: dict[str, QTableWidgetItem] = {}
        self._job_by_path: dict[str, str] = {}
        self._job_activity: dict[str, str] = {}
        self._pending_job_controls: set[str] = set()
        self._pending_folder_controls: set[str] = set()
        self._rescan_pending = False
        self._rescan_known_folders: set[str] = set()
        self._rescan_added_folders: set[str] = set()
        self._rescan_removed_folders: set[str] = set()
        self._rescan_new_folders: set[str] = set()
        self._rescan_feedback: dict[str, Any] | None = None
        self._pending_rescan_report: dict[str, Any] | None = None
        self._previous_order: str | None = None
        self._folder_cards: dict[str, _FolderCard] = {}
        self._folder_payloads: dict[str, dict] = {}
        self._folder_offset = 0
        self._pinned_folder: str | None = None
        self._folder_columns = 2
        self._upload_path = ""
        self._compression_path = ""
        self._compression_encoder_text = ""
        self._compression_stats = ""
        self._readiness_path = ""
        self._last_queue_payload: dict[str, Any] = {}
        self._has_live_queue_payload = False
        self._delivery_payload: dict[str, Any] = {}
        self._last_sent_count: int = 0

        self.setWindowTitle(tr("main.window_title"))
        self.resize(1220, 840)
        self.setMinimumSize(640, 500)

        self.worker = EngineWorker(self._runtime_cfg, parent=self)
        self._delivery_timer = QTimer(self, interval=1000)
        self._delivery_timer.timeout.connect(self._refresh_delivery_status)

        self.setWindowIcon(create_default_app_icon())
        self._init_ui()
        self._rescan_animator = RotatingIconController(
            (self.btn_rescan, self.btn_folders_rescan, self.lbl_rescan_icon),
            self._rescan_icon,
            size=16,
            parent=self,
        )
        self._upload_bar_animator = ProgressAnimator(self.bar_upload, parent=self)
        self._compression_bar_animator = ProgressAnimator(self.bar_compression, parent=self)
        self._connect_signals()
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(300)
        self._history_timer.timeout.connect(self._refresh_history_table)
        self._queue_timer = QTimer(self, singleShot=True, interval=200)
        self._queue_timer.timeout.connect(self._refresh_queue_table)
        self._health_timer = QTimer(self, interval=30000)
        self._health_timer.timeout.connect(self._refresh_health)
        self.tabs.currentChanged.connect(self._workspace_changed)
        self._reset_folders()
        self._workspace_changed(self.tabs.currentIndex())
        self._refresh_controls()
        self._refresh_history_table()
        self._refresh_queue_table()

    def _get_folder_info_text(self) -> str:
        folders = get_watch_folders(self._runtime_cfg)
        if len(folders) == 1:
            return tr("main.folder_single", folder=folders[0])
        return tr("main.folders_multi", count=len(folders), names=", ".join(os.path.basename(f) or f for f in folders))

    def _add_nav_item(self, tab_index: int, icon_kind: str, label_key: str, badge_tone: str = MUTED) -> QPushButton:
        button = QPushButton(tr(label_key))
        button.setObjectName("studioNavItem")
        button.setCursor(Qt.PointingHandCursor)
        button.setIcon(icon(icon_kind, MUTED))
        button.clicked.connect(lambda _checked=False, idx=tab_index: self.tabs.setCurrentIndex(idx))
        row = QHBoxLayout(button)
        row.setContentsMargins(0, 0, 8, 0)
        row.addStretch()
        badge = _label("", "studioNavBadge")
        set_tone(badge, badge_tone)
        badge.setFixedHeight(20)
        badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        badge.setVisible(False)
        row.addWidget(badge, 0, Qt.AlignVCenter)
        self._nav_buttons[tab_index] = button
        self._nav_badges[tab_index] = badge
        self._nav_meta[tab_index] = (icon_kind, label_key)
        return button

    def _update_nav_badge(self, tab_index: int, count: int) -> None:
        badge = self._nav_badges.get(tab_index)
        if badge is None:
            return
        badge.setText(str(count) if count > 0 else "")
        badge.setVisible(count > 0)

    def _update_page_header(self) -> None:
        index = self.tabs.currentIndex()
        meta = self._nav_meta.get(index)
        if meta is not None:
            self.lbl_page_title.setText(tr(meta[1]))
        show_folder_context = index in (0, 1)
        self.lbl_folder_info.setVisible(show_folder_context)
        self.btn_rescan.setVisible(show_folder_context)

    def _init_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("studioCanvas")
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Left Apple HIG Sidebar (iPadOS / macOS Split View)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("studioSidebar")
        self.sidebar.setFixedWidth(232)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(14, 16, 14, 14)
        side.setSpacing(10)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_row.addWidget(SquircleIconBadge("send", PRIMARY, box_size=36, icon_size=20))
        brand = QVBoxLayout()
        brand.setSpacing(1)
        brand.addWidget(_label("tgupsend", "studioBrand"))
        self.lbl_subtitle = _label(tr("main.subtitle"), "studioMuted")
        self.lbl_subtitle.setFont(ui_font(11))
        brand.addWidget(self.lbl_subtitle)
        brand_row.addLayout(brand, 1)
        side.addLayout(brand_row)

        self.lbl_status_badge = _label(f"● {_status_text('idle').upper()}", "studioStatus")
        self.lbl_status_badge.setFont(ui_font(11))
        self.lbl_status_badge.setAlignment(Qt.AlignCenter)
        side.addWidget(self.lbl_status_badge)

        self.btn_start = self._button(tr("main.btn.start"), self._on_start_clicked, primary=True)
        self.btn_start.setIcon(icon("play", "on_primary"))
        side.addWidget(self.btn_start)
        secondary_controls = QHBoxLayout()
        secondary_controls.setSpacing(8)
        self.btn_pause = self._button(tr("main.btn.pause"), self._on_pause_clicked)
        self.btn_pause.setIcon(icon("pause", MUTED))
        self.btn_stop = self._button(tr("main.btn.stop"), self._on_stop_clicked, danger=True)
        self.btn_stop.setIcon(icon("stop", CORAL))
        secondary_controls.addWidget(self.btn_pause, 1)
        secondary_controls.addWidget(self.btn_stop, 1)
        side.addLayout(secondary_controls)

        top_div = QFrame()
        top_div.setObjectName("studioDivider")
        top_div.setFixedHeight(1)
        side.addWidget(top_div)

        self._nav_buttons: dict[int, QPushButton] = {}
        self._nav_badges: dict[int, QLabel] = {}
        self._nav_meta: dict[int, tuple[str, str]] = {}

        self.lbl_nav_operation = _label(tr("main.sidebar.operation"), "studioSectionHeader")
        side.addWidget(self.lbl_nav_operation)
        nav_ops = QVBoxLayout()
        nav_ops.setSpacing(3)
        nav_ops.addWidget(self._add_nav_item(0, "queue", "main.tab.queue", PRIMARY))
        nav_ops.addWidget(self._add_nav_item(1, "folder", "main.tab.folders", MUTED))
        nav_ops.addWidget(self._add_nav_item(5, "alert", "recovery.title", CORAL))
        side.addLayout(nav_ops)

        side.addSpacing(6)
        self.lbl_nav_activity = _label(tr("main.sidebar.activity"), "studioSectionHeader")
        side.addWidget(self.lbl_nav_activity)
        nav_act = QVBoxLayout()
        nav_act.setSpacing(3)
        nav_act.addWidget(self._add_nav_item(3, "history", "main.tab.history", MUTED))
        nav_act.addWidget(self._add_nav_item(2, "logs", "main.tab.logs", MUTED))
        nav_act.addWidget(self._add_nav_item(4, "info", "main.tab.health", MUTED))
        side.addLayout(nav_act)

        side.addStretch(1)

        bottom_div = QFrame()
        bottom_div.setObjectName("studioDivider")
        bottom_div.setFixedHeight(1)
        side.addWidget(bottom_div)

        footer_nav = QVBoxLayout()
        footer_nav.setSpacing(3)
        self.btn_preview = self._button(tr("main.btn.preview"), self._on_preview_clicked)
        self.btn_preview.setObjectName("studioSidebarAction")
        self.btn_preview.setIcon(icon("folder", MUTED))
        self.btn_settings = self._button(tr("main.btn.settings"), self._on_settings_clicked)
        self.btn_settings.setObjectName("studioSidebarAction")
        self.btn_settings.setIcon(icon("settings", MUTED))
        footer_nav.addWidget(self.btn_preview)
        footer_nav.addWidget(self.btn_settings)
        side.addLayout(footer_nav)

        self.lbl_connection = ElidedLabel(tr("main.sb.connection", status=_status_text("not connected").lower()))
        self.lbl_connection.setFont(ui_font(11))
        side.addWidget(self.lbl_connection)
        shell.addWidget(self.sidebar)

        # Right Split View Workspace
        workspace = QWidget()
        root = QVBoxLayout(workspace)
        root.setContentsMargins(22, 16, 22, 14)
        root.setSpacing(12)

        self._page_header = QFrame()
        self._page_header.setObjectName("studioPageHeader")
        header_row = QHBoxLayout(self._page_header)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_page_title = _label(tr("main.tab.queue"), "studioPageTitle")
        title_col.addWidget(self.lbl_page_title)
        self.lbl_folder_info = ElidedLabel(self._get_folder_info_text())
        self.lbl_folder_info.setObjectName("studioMuted")
        self.lbl_folder_info.setFont(ui_font(11))
        title_col.addWidget(self.lbl_folder_info)
        header_row.addLayout(title_col, 1)

        self.btn_rescan = self._button(tr("main.btn.rescan"), self._on_rescan_clicked)
        self.btn_rescan.setIcon(self._rescan_icon())
        self.btn_rescan.setToolTip(tr("main.btn.rescan_tip"))
        header_row.addWidget(self.btn_rescan, alignment=Qt.AlignVCenter)
        root.addWidget(self._page_header)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        self.tabs.tabBar().hide()
        root.addWidget(self.tabs, 1)
        self._init_queue_tab()
        self._init_folders_tab()

        tab_logs = QWidget()
        logs = QVBoxLayout(tab_logs)
        logs.setContentsMargins(0, 0, 0, 0)
        logs.setSpacing(10)
        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(1000)
        self.log_viewer.setFont(ui_font(11))
        logs.addWidget(self.log_viewer)
        self.btn_clear_logs = self._button(tr("main.btn.clear_logs"), self.log_viewer.clear)
        logs.addWidget(self.btn_clear_logs, alignment=Qt.AlignLeft)
        self.tabs.addTab(tab_logs, icon("logs", MUTED), tr("main.tab.logs"))

        self.history_panel = HistoryPanel()
        self.btn_refresh_hist = self.history_panel.refresh_button
        self.btn_clear_hist = self.history_panel.clear_button
        self.history_panel.refresh_requested.connect(self._refresh_history_table)
        self.history_panel.clear_requested.connect(self._on_clear_history_clicked)
        self.history_panel.page_requested.connect(self._history_page_requested)
        self.tabs.addTab(self.history_panel, icon("history", MUTED), tr("main.tab.history"))
        self.health_panel = HealthPanel()
        self.health_panel.request_refresh.connect(self._refresh_health)
        self.tabs.addTab(self.health_panel, icon("info", MUTED), tr("main.tab.health"))
        self.recovery_panel = RecoveryPanel(self.worker)
        self.tabs.addTab(self.recovery_panel, icon("alert", AMBER), tr("recovery.title"))

        shell.addWidget(workspace, 1)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.setSizeGripEnabled(False)
        self.lbl_sb_sent_count = _label(tr("main.sb.sent_count_plural", count=0), "studioMuted")
        self.lbl_sb_sent_count.setFont(ui_font(11))
        self.status_bar.addPermanentWidget(self.lbl_sb_sent_count)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_pipeline_layout"):
            self._pipeline_layout.setDirection(QBoxLayout.TopToBottom if self.width() < 980 else QBoxLayout.LeftToRight)
            compact = self.width() < 1100
            header = self.table_jobs.horizontalHeader()
            mode = QHeaderView.Fixed if compact else QHeaderView.Stretch
            if header.sectionResizeMode(0) != mode:
                header.setSectionResizeMode(0, mode)
                if compact:
                    self.table_jobs.setColumnWidth(0, 230)
            self._arrange_folders()

    def _button(self, text, callback, symbol=None, **properties) -> QPushButton:
        button = QPushButton(text)
        button.setCursor(Qt.PointingHandCursor)
        for key, value in properties.items():
            button.setProperty(key, value)
        if symbol is not None:
            button.setIcon(self.style().standardIcon(symbol))
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _telemetry_card(title: str, symbol: str, accent: str, empty: str):
        view = QFrame()
        view.setObjectName("studioCard")
        layout = QVBoxLayout(view)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(SquircleIconBadge(symbol, accent, box_size=36, icon_size=18))
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_label = _label(title, "studioTitle")
        title_col.addWidget(title_label)
        view.title_label = title_label
        name = ElidedLabel(empty)
        name.setObjectName("studioMuted")
        name.setFont(ui_font(12))
        title_col.addWidget(name)
        header.addLayout(title_col, 1)
        percentage = _label("0%", "studioMetricHero")
        percentage.setFont(ui_font(20))
        set_tone(percentage, accent)
        header.addWidget(percentage)
        layout.addLayout(header)
        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.setValue(0)
        progress.setTextVisible(False)
        progress.setAccessibleName(title)
        progress.valueChanged.connect(lambda value: percentage.setText(f"{value}%"))
        layout.addWidget(progress)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        context = _label("", "studioMuted")
        metric = _label("", "studioMuted")
        metric.setFont(ui_font(11))
        stats = ElidedLabel(_status_text("idle"))
        stats.setObjectName("studioMuted")
        stats.setFont(ui_font(11))
        stats.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bottom.addWidget(context)
        bottom.addWidget(metric)
        bottom.addWidget(stats, 1)
        layout.addLayout(bottom)
        return view, name, progress, stats, metric, context

    @staticmethod
    def _table(columns: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setShowGrid(False)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.verticalHeader().setDefaultSectionSize(max(42, table.fontMetrics().height() + 16))
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _init_queue_tab(self) -> None:
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        tab.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        tab.setWidget(content)

        self._pipeline_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._pipeline_layout.setSpacing(12)
        (self.box_upload, self.lbl_upload_file, self.bar_upload, self.lbl_upload_stats,
         self.lbl_upload_metric, self.lbl_upload_context) = self._telemetry_card(
            tr("main.card.upload_title"), "upload", PRIMARY, tr("main.card.upload_empty"),
        )
        (self.box_compression, self.lbl_comp_file, self.bar_compression, self.lbl_comp_stats,
         self.lbl_comp_metric, self.lbl_comp_context) = self._telemetry_card(
            tr("main.card.comp_title"), "movie", GREEN, tr("main.card.comp_empty"),
        )
        self.bar_compression.setObjectName("studioEncodeProgress")
        self._pipeline_layout.addWidget(self.box_upload, 1)
        self._pipeline_layout.addWidget(self.box_compression, 1)
        layout.addLayout(self._pipeline_layout)

        self.ops_strip = QFrame()
        self.ops_strip.setObjectName("studioCard")
        ops_layout = QVBoxLayout(self.ops_strip)
        ops_layout.setContentsMargins(14, 8, 14, 8)
        ops_layout.setSpacing(6)
        delivery_row = QHBoxLayout()
        delivery_row.setSpacing(8)
        delivery_row.addWidget(_symbol("send", PRIMARY, 16))
        self.lbl_delivery = ElidedLabel()
        delivery_row.addWidget(self.lbl_delivery, 1)
        self.combo_upload_order = QComboBox()
        self.lbl_delivery_order = _label("", "studioMuted")
        self.lbl_delivery_order.setBuddy(self.combo_upload_order)
        delivery_row.addWidget(self.lbl_delivery_order)
        for mode in UPLOAD_ORDERS:
            self.combo_upload_order.addItem("", mode)
        self._render_upload_order_choices()
        self.combo_upload_order.activated.connect(self._on_upload_order_activated)
        delivery_row.addWidget(self.combo_upload_order)
        ops_layout.addLayout(delivery_row)
        self._refresh_delivery_status()

        ops_divider = QFrame()
        ops_divider.setObjectName("studioDivider")
        ops_divider.setFixedHeight(1)
        ops_layout.addWidget(ops_divider)

        strip = QHBoxLayout()
        strip.setSpacing(8)
        strip.addWidget(_symbol("check", GREEN, 16))
        self.lbl_readiness = ElidedLabel(tr("main.readiness.idle"))
        strip.addWidget(self.lbl_readiness, 1)
        self.lbl_queue_total = _label(tr("main.queue_total", count=0, noun=tr("main.job_plural")), "studioMuted")
        self.lbl_queue_total.setFont(ui_font(11))
        strip.addWidget(self.lbl_queue_total)
        ops_layout.addLayout(strip)
        layout.addWidget(self.ops_strip)

        filters = QHBoxLayout()
        self.queue_search = QLineEdit()
        self.queue_search.setPlaceholderText(tr("main.queue.search_placeholder"))
        self.queue_search.setAccessibleName(tr("main.queue.search_a11y"))
        self.queue_folder = QLineEdit()
        self.queue_folder.setPlaceholderText(tr("main.queue.folder_placeholder"))
        self.queue_folder.setAccessibleName(tr("main.queue.folder_a11y"))
        self.queue_state = QComboBox()
        self.queue_state.setAccessibleName(tr("main.queue.state_a11y"))
        self.queue_state.addItem(tr("main.queue.state_open"), "")
        for state in QUEUE_STATES:
            self.queue_state.addItem(_status_text(state), state)
        filters.addWidget(self.queue_search, 1)
        filters.addWidget(self.queue_folder, 1)
        filters.addWidget(self.queue_state)
        layout.addLayout(filters)
        self.queue_search.textChanged.connect(self._queue_filter_changed)
        self.queue_folder.textChanged.connect(self._queue_filter_changed)
        self.queue_state.currentIndexChanged.connect(self._queue_filter_changed)
        self.lbl_queue_counts = ElidedLabel(tr("main.queue.reading"))
        self.lbl_queue_counts.setObjectName("studioMuted")
        self.lbl_encoding_queue = _label("", "studioMuted")
        self.lbl_upload_queue = _label("", "studioMuted")
        self.lbl_queue_progress = _label("", "studioMuted")
        self.lbl_queue_bytes = _label("", "studioMuted")
        self.lbl_queue_eta = _label("", "studioMuted")
        metrics_strip = QFrame()
        metrics_strip.setObjectName("studioMetricStrip")
        metrics_grid = QGridLayout(metrics_strip)
        metrics_grid.setContentsMargins(10, 6, 10, 6)
        metrics_grid.setHorizontalSpacing(16)
        metrics_grid.setVerticalSpacing(4)
        metrics_grid.addWidget(self.lbl_queue_progress, 0, 0)
        metrics_grid.addWidget(self.lbl_queue_bytes, 0, 1)
        metrics_grid.addWidget(self.lbl_queue_eta, 0, 2)
        metrics_grid.addWidget(self.lbl_encoding_queue, 1, 0)
        metrics_grid.addWidget(self.lbl_upload_queue, 1, 1, 1, 2)
        for col in range(3):
            metrics_grid.setColumnStretch(col, 1)
        for label in (self.lbl_encoding_queue, self.lbl_upload_queue, self.lbl_queue_progress,
                      self.lbl_queue_bytes, self.lbl_queue_eta):
            label.setFont(ui_font(11))
            label.setWordWrap(True)
        layout.addWidget(metrics_strip)
        self.table_jobs = self._table([tr(f"main.queue.col.{column}") for column in _QUEUE_COLUMNS])
        self.table_jobs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table_jobs.setMinimumHeight(166)
        self.table_jobs.setWordWrap(False)
        self._job_video_icon = icon("movie", PRIMARY)
        header = self.table_jobs.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(86)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table_jobs.setItemDelegateForColumn(1, _StateBadge(self.table_jobs))
        for column in (2, 3, 4, 6):
            self.table_jobs.horizontalHeaderItem(column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for column, width in enumerate((180, 91, 104, 155, 149, 91), 1):
            self.table_jobs.setColumnWidth(column, width)
        self.table_jobs.itemSelectionChanged.connect(self._refresh_job_selection)
        layout.addWidget(self.table_jobs, 1)
        layout.addWidget(self.lbl_queue_counts)
        paging = QHBoxLayout()
        self.btn_queue_previous = self._button(tr("common.previous"), lambda: self._turn_queue_page(-1))
        self.btn_queue_next = self._button(tr("common.next"), lambda: self._turn_queue_page(1))
        self.btn_queue_previous.setEnabled(False)
        self.btn_queue_next.setEnabled(False)
        self.lbl_queue_page = _label(tr("main.queue.reading"), "studioMuted")
        self.btn_batch_retry = self._button(tr("main.queue.retry_selected"), self._retry_selected_jobs)
        self.btn_batch_retry.setToolTip(tr("main.queue.retry_selected_tip"))
        paging.addWidget(self.btn_queue_previous)
        paging.addWidget(self.btn_queue_next)
        paging.addWidget(self.lbl_queue_page, 1)
        paging.addWidget(self.btn_batch_retry)
        layout.addLayout(paging)

        inspector = QFrame()
        inspector.setObjectName("studioCard")
        panel = QVBoxLayout(inspector)
        panel.setContentsMargins(16, 14, 16, 14)
        panel.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(_symbol("info"))
        self.lbl_job_details_title = _label(tr("main.job.details_title"), "studioTitle")
        heading.addWidget(self.lbl_job_details_title)
        heading.addStretch()
        panel.addLayout(heading)
        self.lbl_job_name = ElidedLabel(tr("main.job.none_selected"))
        self.lbl_job_name.setFont(ui_font(14))
        panel.addWidget(self.lbl_job_name)
        self.lbl_job_target = ElidedLabel()
        self.lbl_job_target.setObjectName("studioMuted")
        panel.addWidget(self.lbl_job_target)

        inset = QFrame()
        inset.setObjectName("studioInset")
        details = QHBoxLayout(inset)
        details.setContentsMargins(12, 8, 12, 8)
        source = QVBoxLayout()
        source.setSpacing(3)
        self.lbl_job_source_title = _label(tr("main.job.source_label"), "studioLabel")
        source.addWidget(self.lbl_job_source_title)

        self.job_details = QPlainTextEdit()
        self.job_details.setObjectName("studioJobActivity")
        self.job_details.setFont(ui_font(11))
        self.job_details.setReadOnly(True)
        self.job_details.setFixedHeight(max(48, 2 * self.job_details.fontMetrics().lineSpacing() + 8))
        source.addWidget(self.job_details)
        details.addLayout(source, 1)
        state = QVBoxLayout()
        state.setSpacing(3)
        self.lbl_job_state_title = _label(tr("main.job.state_label"), "studioLabel")
        state.addWidget(self.lbl_job_state_title)
        self.lbl_job_state = _label("—")
        self.lbl_job_state.setFont(ui_font(11))
        state.addWidget(self.lbl_job_state)
        state.addStretch()
        details.addLayout(state)
        panel.addWidget(inset)

        actions = QHBoxLayout()
        self.btn_job_pause = self._button(tr("main.job.pause"), self._toggle_job_pause)
        self.btn_job_pause.setIcon(icon("pause", MUTED))
        self.btn_job_cancel = self._button(tr("main.job.cancel"), lambda: self._submit_job_control("cancel"), danger=True)
        self.btn_job_retry = self._button(tr("main.job.retry"), lambda: self._submit_job_control("retry"))
        self.btn_job_retry.setIcon(icon("refresh", PRIMARY))
        self.btn_job_priority = QPushButton(tr("main.job.priority"))
        self.btn_job_priority.setCursor(Qt.PointingHandCursor)
        priority_menu = QMenu(self.btn_job_priority)
        self.action_job_priority = priority_menu.addAction(tr("main.job.set_priority"), self._edit_job_priority)
        self.action_job_next = priority_menu.addAction(
            tr("main.job.send_next"), lambda: self._submit_job_control("priority", _SEND_NEXT),
        )
        self.action_job_reset = priority_menu.addAction(
            tr("main.job.reset_priority"), lambda: self._submit_job_control("priority", 0),
        )
        self.btn_job_priority.setMenu(priority_menu)
        for button in (self.btn_job_pause, self.btn_job_cancel, self.btn_job_retry, self.btn_job_priority):
            actions.addWidget(button)
        actions.addStretch()
        self.btn_job_reconcile = self._button(tr("main.job.diagnose"), self._diagnose_delivery)
        self.btn_job_reconcile.setIcon(icon("info"))
        self.btn_job_reconcile.setToolTip(tr("main.job.diagnose_tip"))
        actions.addWidget(self.btn_job_reconcile)
        panel.addLayout(actions)
        layout.addWidget(inspector)
        self.tabs.addTab(tab, icon("queue", PRIMARY), tr("main.tab.queue"))

    def _init_folders_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.folders_rescan_banner = QFrame()
        self.folders_rescan_banner.setObjectName("studioRescanBanner")
        banner_row = QHBoxLayout(self.folders_rescan_banner)
        banner_row.setContentsMargins(12, 8, 12, 8)
        banner_row.setSpacing(8)
        self.lbl_rescan_icon = QLabel()
        self.lbl_rescan_icon.setFixedSize(16, 16)
        self.lbl_rescan_icon.setAlignment(Qt.AlignCenter)
        banner_row.addWidget(self.lbl_rescan_icon)
        self.lbl_rescan_status = _label("", "studioMuted")
        self.lbl_rescan_status.setWordWrap(True)
        banner_row.addWidget(self.lbl_rescan_status, 1)
        self.folders_rescan_banner.setVisible(False)
        layout.addWidget(self.folders_rescan_banner)
        self._folder_scroll = QScrollArea()
        self._folder_scroll.setWidgetResizable(True)
        content = QWidget()
        self._folder_grid = QGridLayout(content)
        self._folder_grid.setContentsMargins(0, 0, 0, 0)
        self._folder_grid.setSpacing(12)
        self._folder_grid.setAlignment(Qt.AlignTop)
        self._folder_scroll.setWidget(content)
        layout.addWidget(self._folder_scroll, 1)
        paging = QHBoxLayout()
        self.btn_folders_previous = self._button(tr("common.previous"), lambda: self._turn_folder_page(-1))
        self.btn_folders_next = self._button(tr("common.next"), lambda: self._turn_folder_page(1))
        self.lbl_folders_page = _label("", "studioMuted")
        self.btn_folders_rescan = self._button(tr("main.btn.rescan"), self._on_rescan_clicked)
        self.btn_folders_rescan.setIcon(self._rescan_icon())
        self.btn_folders_rescan.setToolTip(tr("main.btn.rescan_tip"))
        self.btn_reset_folder_priority = self._button(tr("main.folders.reset_priority"), self._reset_folder_priority)
        for widget in (self.btn_folders_previous, self.btn_folders_next, self.lbl_folders_page):
            paging.addWidget(widget)
        paging.addStretch()
        paging.addWidget(self.btn_folders_rescan)
        paging.addWidget(self.btn_reset_folder_priority)
        layout.addLayout(paging)
        self.tabs.addTab(tab, icon("folder", MUTED), tr("main.tab.folders"))

    def _turn_folder_page(self, direction: int) -> None:
        self._folder_offset += direction * _FOLDER_PAGE_SIZE
        self._show_folder_page()

    def _show_folder_page(self) -> None:
        for card in self._folder_cards.values():
            self._folder_grid.removeWidget(card.frame)
            card.frame.hide()
            card.frame.deleteLater()
        self._folder_cards.clear()
        for key, payload in islice(self._folder_payloads.items(), self._folder_offset,
                                   self._folder_offset + _FOLDER_PAGE_SIZE):
            self._add_folder_card(key, payload)
        self._folder_scroll.verticalScrollBar().setValue(0)
        self._refresh_folder_page()
        self._refresh_folder_reset()

    def _refresh_folder_page(self) -> None:
        total = len(self._folder_payloads)
        end = min(total, self._folder_offset + _FOLDER_PAGE_SIZE)
        start = self._folder_offset + 1 if total else 0
        self.lbl_folders_page.setText(tr("main.folders.page_range", lo=start, hi=end, total=total))
        self.btn_folders_previous.setEnabled(self._folder_offset > 0)
        self.btn_folders_next.setEnabled(end < total)
        self.tabs.setTabText(1, tr("main.tab.folders_count", count=total) if total else tr("main.tab.folders"))
        self._update_nav_badge(1, total)

    def _arrange_folders(self) -> None:
        columns = 1 if self.width() < 980 else 2
        if columns != self._folder_columns:
            self._folder_columns = columns
            for index, card in enumerate(self._folder_cards.values()):
                self._folder_grid.addWidget(card.frame, *divmod(index, columns))

    def _connect_signals(self) -> None:
        sig = self.worker.signals
        sig.status_changed.connect(self._on_status_changed)
        sig.job_changed.connect(self._on_job_changed)
        sig.folder_status.connect(self._on_folder_status)
        sig.queue_status.connect(self._on_queue_status)
        sig.delivery_status.connect(self._on_delivery_status)
        sig.queue_status.connect(self.recovery_panel.refresh)
        sig.job_changed.connect(self.recovery_panel.refresh)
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
        self.worker.folder_control_finished.connect(self._on_folder_control_finished)
        self.worker.rescan_report.connect(self._on_rescan_report)
        self.worker.rescan_finished.connect(self._on_rescan_finished)
        self.worker.upload_order_finished.connect(self._on_upload_order_finished)
        self.worker.history_updated.connect(self._show_history)
        self.worker.queue_page_ready.connect(self._show_queue_page)
        self.worker.batch_retry_finished.connect(self._batch_retry_finished)
        self.worker.batch_retry_finished.connect(self.recovery_panel.refresh)
        self.worker.health_ready.connect(self._show_health)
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

    def _on_preview_clicked(self) -> None:
        if not self.btn_preview.isEnabled():
            return
        dialog = LibraryPreviewDialog(self._runtime_cfg, parent=self)
        if dialog.exec() == QDialog.Accepted and dialog.excluded_paths != self.cfg.get("excluded_paths", []):
            self._on_config_updated(self.cfg | {"excluded_paths": dialog.excluded_paths})
        dialog.deleteLater()

    @staticmethod
    def _rescan_icon():
        return icon("refresh", PRIMARY)

    def _sync_rescan_buttons(self) -> None:
        label = tr("main.btn.rescanning") if self._rescan_pending else tr("main.btn.rescan")
        tip = tr("main.btn.rescan_tip")
        for button in (self.btn_rescan, self.btn_folders_rescan):
            button.setText(label)
            button.setToolTip(tip)
            set_dynamic_property(button, "rescanning", self._rescan_pending)

    def _set_rescan_pending(self, pending: bool) -> None:
        self._rescan_pending = pending
        if pending:
            self._rescan_animator.start()
        else:
            self._rescan_animator.stop()
        self._sync_rescan_buttons()

    def _clear_new_folder_highlights(self) -> None:
        if not self._rescan_new_folders:
            return
        previous = set(self._rescan_new_folders)
        self._rescan_new_folders.clear()
        for key in previous:
            if (card := self._folder_cards.get(key)) is not None:
                self._render_folder_card(card)

    def _format_rescan_summary(self, feedback: dict[str, Any]) -> str:
        state = feedback.get("state")
        if state == "running":
            return tr("main.rescan.started")
        if state == "error":
            return feedback.get("error") or tr("worker.rescan_error")
        new_folders = int(feedback.get("new_folders", 0))
        if new_folders == 1:
            headline = tr("main.rescan.new_folders_single")
        elif new_folders > 1:
            headline = tr("main.rescan.new_folders_plural", count=new_folders)
        else:
            headline = tr("main.rescan.no_new_folders")
        parts = [headline]
        new_files = int(feedback.get("new_files", 0))
        pending = int(feedback.get("pending", 0))
        removed = int(feedback.get("removed", 0))
        removed_folders = int(feedback.get("removed_folders", 0))
        if new_files == 1:
            parts.append(tr("main.rescan.detail.new_files_single"))
        elif new_files > 1:
            parts.append(tr("main.rescan.detail.new_files_plural", count=new_files))
        elif pending == 1:
            parts.append(tr("main.rescan.detail.pending_single"))
        elif pending > 1:
            parts.append(tr("main.rescan.detail.pending_plural", count=pending))
        if removed == 1:
            parts.append(tr("main.rescan.detail.removed_single"))
        elif removed > 1:
            parts.append(tr("main.rescan.detail.removed_plural", count=removed))
        if removed_folders == 1:
            parts.append(tr("main.rescan.detail.removed_folders_single"))
        elif removed_folders > 1:
            parts.append(tr("main.rescan.detail.removed_folders_plural", count=removed_folders))
        return "  ·  ".join(parts)

    def _render_rescan_feedback(self, *, animate: bool = False) -> None:
        feedback = self._rescan_feedback
        if not feedback:
            self.folders_rescan_banner.setVisible(False)
            return
        state = feedback.get("state")
        text = self._format_rescan_summary(feedback)
        self.lbl_rescan_status.setText(text)
        if state == "running":
            tone = PRIMARY
        elif state == "error":
            tone = CORAL
            self.lbl_rescan_icon.setPixmap(icon("alert", CORAL).pixmap(16, 16))
        elif int(feedback.get("new_folders", 0)) > 0:
            tone = GREEN
            self.lbl_rescan_icon.setPixmap(icon("check", GREEN).pixmap(16, 16))
        else:
            tone = PRIMARY if int(feedback.get("new_files", 0)) > 0 or int(feedback.get("pending", 0)) > 0 else MUTED
            self.lbl_rescan_icon.setPixmap(icon("info", tone).pixmap(16, 16))
        set_tone(self.folders_rescan_banner, tone)
        set_tone(self.lbl_rescan_status, tone)
        was_visible = self.folders_rescan_banner.isVisible()
        if animate and not was_visible:
            fade_in_widget(self.folders_rescan_banner)
        else:
            self.folders_rescan_banner.setVisible(True)

    def _complete_rescan_feedback(
        self,
        *,
        new_keys: set[str],
        new_files: int = 0,
        pending: int = 0,
        removed: int = 0,
        removed_folders: int = 0,
        total: int = 0,
    ) -> None:
        self._rescan_new_folders = set(new_keys)
        for key in self._rescan_new_folders:
            if (card := self._folder_cards.get(key)) is not None:
                self._render_folder_card(card)
        self._rescan_feedback = {
            "state": "found" if self._rescan_new_folders else "none",
            "new_folders": len(self._rescan_new_folders),
            "new_files": new_files,
            "pending": pending,
            "removed": removed,
            "removed_folders": removed_folders,
            "total": total,
        }
        self._render_rescan_feedback()
        self.status_bar.showMessage(self._format_rescan_summary(self._rescan_feedback), 7000)

    def _on_rescan_clicked(self) -> None:
        if not self.btn_rescan.isEnabled() or self._rescan_pending:
            return
        self._rescan_known_folders = set(self._folder_payloads.keys())
        self._rescan_added_folders.clear()
        self._rescan_removed_folders.clear()
        self._pending_rescan_report = None
        self._clear_new_folder_highlights()
        self._rescan_feedback = {"state": "running"}
        self._set_rescan_pending(True)
        self._render_rescan_feedback(animate=True)
        self._refresh_controls()
        self.status_bar.showMessage(tr("main.rescan.started"), 5000)
        self.worker.rescan_folders()

    @Slot(dict)
    def _on_rescan_report(self, report: dict) -> None:
        self._pending_rescan_report = report
        discovered = report.get("folders") or {}
        if not isinstance(discovered, dict):
            return
        watch_roots = {os.path.normcase(os.path.abspath(f)) for f in get_watch_folders(self._runtime_cfg)}
        removed_keys = [key for key in list(self._folder_payloads) if key not in discovered and key not in watch_roots]
        for key in removed_keys:
            payload = self._folder_payloads.get(key)
            if payload is not None:
                self._on_folder_status({"folder": payload["folder"], "removed": True})
        for payload in discovered.values():
            if isinstance(payload, dict) and payload.get("folder"):
                self._on_folder_status(payload)

    @Slot(bool, int, str)
    def _on_rescan_finished(self, live_running: bool, removed: int, error: str) -> None:
        if error:
            self._pending_rescan_report = None
            self._set_rescan_pending(False)
            self._rescan_feedback = {"state": "error", "error": error}
            self._render_rescan_feedback()
            self._refresh_controls()
            self.status_bar.showMessage(error, 7000)
            return
        if live_running:
            return
        report = self._pending_rescan_report or {}
        self._pending_rescan_report = None
        new_keys = (set(self._folder_payloads) - self._rescan_known_folders) | (
            self._rescan_added_folders & set(self._folder_payloads)
        )
        self._set_rescan_pending(False)
        self._complete_rescan_feedback(
            new_keys=new_keys,
            new_files=int(report.get("new_files", 0)),
            removed=removed,
            removed_folders=len(self._rescan_removed_folders),
            total=int(report.get("total_files", 0)),
        )
        self._refresh_controls()
        self._schedule_queue_refresh()
        self.recovery_panel.refresh()

    def _refresh_upload_order(self) -> None:
        with self._block_signals(self.combo_upload_order):
            self.combo_upload_order.setCurrentIndex(self.combo_upload_order.findData(self.cfg["upload_order"]))

    def _render_upload_order_choices(self) -> None:
        combo = self.combo_upload_order
        with self._block_signals(combo):
            for index, mode in enumerate(UPLOAD_ORDERS):
                combo.setItemText(index, tr(f"upload_order.{mode}"))
        combo.setAccessibleName(tr("main.upload_order.a11y"))
        combo.setToolTip(tr("settings.order_help"))
        self._refresh_upload_order()
        self.lbl_delivery_order.setText(tr("main.upload_order.a11y"))

    @Slot(int)
    def _on_upload_order_activated(self, index: int) -> None:
        mode = self.combo_upload_order.itemData(index)
        if mode != self.cfg["upload_order"]:
            self._on_config_updated(self.cfg | {"upload_order": mode})

    @Slot(str, bool)
    def _on_upload_order_finished(self, mode: str, applied: bool) -> None:
        self._engine_command = ""
        if not applied:
            previous = self._previous_order
            self.cfg["upload_order"] = self._runtime_cfg["upload_order"] = previous
            try:
                save_config(self.cfg, self.config_path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("main.settings_not_saved"), redact_log_text(str(exc)))
            self._refresh_upload_order()
            self.status_bar.showMessage(tr("main.upload_order.failed", mode=tr(f"upload_order.{mode}")), 6500)
        self._previous_order = None
        for card in self._folder_cards.values():
            self._render_folder_card(card)
        self._refresh_delivery_status()
        self._refresh_controls()
        self._schedule_queue_refresh()

    def _on_settings_clicked(self) -> None:
        if not self.btn_settings.isEnabled():
            return
        dialog = SettingsDialog(self.cfg, parent=self, profile_dir=os.path.dirname(self.config_path))
        dialog.config_saved.connect(self._on_config_updated)
        dialog.theme_changed.connect(lambda theme: dialog.set_saved_theme(self._save_theme(theme)))
        dialog.language_changed.connect(lambda language: dialog.set_saved_language(self._save_language(language)))
        dialog.exec()
        dialog.deleteLater()

    def _save_theme(self, theme: str) -> str:
        if theme != self.cfg["theme"]:
            cfg = self.cfg | {"theme": theme}
            try:
                save_config(cfg, self.config_path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("main.theme_not_saved"), redact_log_text(str(exc)))
            else:
                self.cfg = cfg
                self._runtime_cfg["theme"] = theme
                apply_theme(QApplication.instance(), theme)
        return self.cfg["theme"]

    def _save_language(self, language: str) -> str:
        if language != self.cfg.get("language"):
            cfg = self.cfg | {"language": language}
            try:
                save_config(cfg, self.config_path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("main.language_not_saved"), redact_log_text(str(exc)))
            else:
                self.cfg = cfg
                self._runtime_cfg["language"] = language
                set_language(language)
                self.retranslate_ui()
        return self.cfg.get("language", "pt_BR")

    def retranslate_ui(self) -> None:
        """Refresh all dashboard, tab, status bar, and panel labels for the active language."""
        self.setWindowTitle(tr("main.window_title"))
        self.lbl_subtitle.setText(tr("main.subtitle"))
        self.lbl_folder_info.setText(self._get_folder_info_text())
        self.btn_start.setText(tr("main.btn.start"))
        self.btn_preview.setText(tr("main.btn.preview"))
        self._sync_rescan_buttons()
        self.btn_stop.setText(tr("main.btn.stop"))
        self.btn_settings.setText(tr("main.btn.settings"))
        self.box_upload.title_label.setText(tr("main.card.upload_title"))
        self.bar_upload.setAccessibleName(tr("main.card.upload_title"))
        self.box_compression.title_label.setText(tr("main.card.comp_title"))
        self.bar_compression.setAccessibleName(tr("main.card.comp_title"))
        if not self._upload_path:
            self.lbl_upload_file.setText(tr("main.card.upload_empty"))
            self.lbl_upload_stats.setText(_status_text("idle"))
        if not self._compression_path:
            self.lbl_comp_file.setText(tr("main.card.comp_empty"))
            self.lbl_comp_stats.setText(_status_text("idle"))
        if not self._readiness_path:
            self.lbl_readiness.setText(tr("main.readiness.idle"))

        self._refresh_folder_page()
        self.btn_folders_previous.setText(tr("common.previous"))
        self.btn_folders_next.setText(tr("common.next"))
        self._render_rescan_feedback()
        self.btn_reset_folder_priority.setText(tr("main.folders.reset_priority"))
        self.lbl_nav_operation.setText(tr("main.sidebar.operation"))
        self.lbl_nav_activity.setText(tr("main.sidebar.activity"))
        for idx, (_icon_kind, label_key) in self._nav_meta.items():
            self._nav_buttons[idx].setText(tr(label_key))
        self.tabs.setTabText(2, tr("main.tab.logs"))
        self.tabs.setTabText(3, tr("main.tab.history"))
        self.tabs.setTabText(4, tr("main.tab.health"))
        self.tabs.setTabText(5, tr("recovery.title"))
        self._update_page_header()
        self.btn_clear_logs.setText(tr("main.btn.clear_logs"))

        self.queue_search.setPlaceholderText(tr("main.queue.search_placeholder"))
        self.queue_search.setAccessibleName(tr("main.queue.search_a11y"))
        self.queue_folder.setPlaceholderText(tr("main.queue.folder_placeholder"))
        self.queue_folder.setAccessibleName(tr("main.queue.folder_a11y"))
        self.queue_state.setAccessibleName(tr("main.queue.state_a11y"))
        with self._block_signals(self.queue_state):
            self.queue_state.setItemText(0, tr("main.queue.state_open"))
            for index in range(1, self.queue_state.count()):
                state = self.queue_state.itemData(index)
                self.queue_state.setItemText(index, _status_text(state))
        self.table_jobs.setHorizontalHeaderLabels([tr(f"main.queue.col.{column}") for column in _QUEUE_COLUMNS])
        self.btn_queue_previous.setText(tr("common.previous"))
        self.btn_queue_next.setText(tr("common.next"))
        self.btn_batch_retry.setText(tr("main.queue.retry_selected"))
        self.btn_batch_retry.setToolTip(tr("main.queue.retry_selected_tip"))
        self.lbl_job_details_title.setText(tr("main.job.details_title"))
        self.lbl_job_source_title.setText(tr("main.job.source_label"))
        self.lbl_job_state_title.setText(tr("main.job.state_label"))
        self.btn_job_cancel.setText(tr("main.job.cancel"))
        self.btn_job_retry.setText(tr("main.job.retry"))
        self.btn_job_reconcile.setText(tr("main.job.diagnose"))
        self.btn_job_reconcile.setToolTip(tr("main.job.diagnose_tip"))
        self.btn_job_priority.setText(tr("main.job.priority"))
        self.action_job_priority.setText(tr("main.job.set_priority"))
        self.action_job_reset.setText(tr("main.job.reset_priority"))

        self._render_queue_status(self._last_queue_payload)
        self._render_upload_order_choices()
        self._refresh_delivery_status()
        for card in self._folder_cards.values():
            self._render_folder_card(card)
        self._set_connection(self._connection)
        self._set_sent_count_label(self._last_sent_count)
        self._refresh_controls()
        for job in list(self._jobs.values()):
            if job.get("id") in self._job_rows:
                self._render_queue_job(job)
        self._schedule_queue_refresh()
        self.history_panel.retranslate_ui()
        self.health_panel.retranslate_ui()
        self.recovery_panel.retranslate_ui()
        if self.tray is not None:
            self.tray.retranslate_ui()

    @staticmethod
    def _block_signals(widget):
        from PySide6.QtCore import QSignalBlocker
        return QSignalBlocker(widget)

    def _set_sent_count_label(self, count: int) -> None:
        self._last_sent_count = count
        key = "main.sb.sent_count_single" if count == 1 else "main.sb.sent_count_plural"
        self.lbl_sb_sent_count.setText(tr(key, count=count))

    @Slot(dict)
    def _on_config_updated(self, new_cfg: dict) -> None:
        changed = {key for key in self.cfg.keys() | new_cfg.keys() if self.cfg.get(key) != new_cfg.get(key)}
        if not changed:
            return
        order_only = changed == {"upload_order"}
        if not self._begin_command("order" if order_only else "reload"):
            self._refresh_upload_order()
            return
        try:
            runtime_cfg = resolve_profile_paths(self.config_path, new_cfg)
            save_config(new_cfg, self.config_path)
        except (OSError, ValueError) as exc:
            self._engine_command = ""
            self._refresh_controls()
            self._refresh_upload_order()
            QMessageBox.warning(self, tr("main.settings_not_saved"), redact_log_text(str(exc)))
            return
        previous_order = self.cfg["upload_order"]
        self.cfg = new_cfg
        self._runtime_cfg = runtime_cfg
        if order_only:
            self._previous_order = previous_order
            self._refresh_upload_order()
            self.worker.set_upload_order(new_cfg["upload_order"])
            return
        set_language(self.cfg.get("language"))
        self.retranslate_ui()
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
            if self._rescan_pending:
                self._set_rescan_pending(False)
                if self._rescan_feedback and self._rescan_feedback.get("state") == "running":
                    self._rescan_feedback = None
                    self._render_rescan_feedback()
            self._set_connection("not connected")
            self.lbl_readiness.setText(tr("main.readiness.idle"))
            if command == "start" and not self._delivery_payload:
                self._refresh_delivery_status()
            if command == "start":
                self.status_bar.showMessage(tr("main.start_failed_msg"), 7000)
        self._refresh_controls()
        self._schedule_queue_refresh()
        if command == "reload":
            self._history_token += 1
            self._refresh_history_table()
            if self.tabs.currentWidget() is self.health_panel:
                self._refresh_health()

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
                if self._rescan_pending:
                    self._set_rescan_pending(False)
                    if self._rescan_feedback and self._rescan_feedback.get("state") == "running":
                        self._rescan_feedback = None
                        self._render_rescan_feedback()
                self._set_connection("not connected")
            self._refresh_controls()

    def _set_connection(self, status: str, detail: str = "") -> None:
        self._connection = status
        self.lbl_connection.setText(tr("main.sb.connection", status=_status_text(status).lower()))
        set_tone(self.lbl_connection, _tone(status))
        self.lbl_connection.setToolTip(detail)

    def _refresh_controls(self) -> None:
        available = not self._closing and not self._engine_command
        text = {
            "start": tr("main.cmd.start"),
            "pause": tr("main.cmd.pause"),
            "resume": tr("main.cmd.resume"),
            "stop": tr("main.cmd.stop"),
            "reload": tr("main.cmd.reload"),
            "order": tr("main.cmd.order"),
        }.get(self._engine_command, tr("main.cmd.monitoring") if self._engine_status == "running" else _status_text(self._engine_status))
        if self._closing:
            text = tr("main.cmd.shutting_down")
        color = AMBER if self._closing or self._engine_command else _tone(self._engine_status)
        self.lbl_status_badge.setText(f"● {text.upper()}")
        set_tone(self.lbl_status_badge, color)
        self.btn_start.setEnabled(available and not self._running)
        self.btn_preview.setEnabled(available and not self._running)
        self.btn_rescan.setEnabled(available and not self._rescan_pending)
        self.btn_folders_rescan.setEnabled(available and not self._rescan_pending)
        self.combo_upload_order.setEnabled(available)
        self.btn_pause.setEnabled(available and self._running)
        self.btn_pause.setText(tr("main.btn.resume") if self._paused else tr("main.btn.pause"))
        self.btn_pause.setIcon(icon("play", PRIMARY) if self._paused else icon("pause", MUTED))
        self.btn_stop.setEnabled(available and self._running)
        self.btn_settings.setEnabled(available)
        self.btn_refresh_hist.setEnabled(available and not self._history_pending)
        self.btn_clear_hist.setEnabled(available and not self._running and not self._history_pending)
        self._refresh_job_selection()
        for key, card in self._folder_cards.items():
            self._refresh_folder_controls(key, card)
        self._refresh_folder_reset()
        if self.tray is not None:
            self.tray.set_engine_state(self._running, self._paused)
            self.tray.action_pause.setEnabled(available and self._running)
            self.tray.action_settings.setEnabled(available)

    @Slot()
    def _reset_queue_view(self) -> None:
        self._queue_offset = 0
        self._queue_token += 1
        self._schedule_queue_refresh()
        self._jobs.clear()
        self._job_rows.clear()
        self._job_by_path.clear()
        self._job_activity.clear()
        self._pending_job_controls.clear()
        self._pending_folder_controls.clear()
        self._set_rescan_pending(False)
        self._rescan_known_folders.clear()
        self._rescan_added_folders.clear()
        self._rescan_removed_folders.clear()
        self._rescan_new_folders.clear()
        self._pending_rescan_report = None
        self._rescan_feedback = None
        self._render_rescan_feedback()
        self._delivery_payload = {}
        self._refresh_delivery_status()
        self.table_jobs.setRowCount(0)
        self._has_live_queue_payload = False
        self._render_queue_status({})
        self.lbl_queue_counts.setText(tr("main.queue.waiting_snapshot"))
        self._reset_folders()
        self._set_connection("not connected")
        self._upload_path = self._compression_path = self._readiness_path = ""
        self.lbl_upload_file.setText(tr("main.card.upload_empty"))
        self.lbl_upload_stats.setText(_status_text("idle"))
        self._upload_bar_animator.set_value(0)
        self.lbl_comp_file.setText(tr("main.card.comp_empty"))
        self.lbl_comp_stats.setText(_status_text("idle"))
        self._compression_bar_animator.set_value(0)
        for label in (self.lbl_upload_metric, self.lbl_upload_context, self.lbl_comp_metric, self.lbl_comp_context):
            label.clear()
        self.lbl_readiness.setText(tr("main.readiness.idle"))
        self._refresh_job_selection()

    def _reset_folders(self) -> None:
        self._folder_payloads = {
            os.path.normcase(folder): {"folder": folder, "status": "watch_root"}
            for folder in get_watch_folders(self._runtime_cfg)
        }
        self._pinned_folder = None
        self._folder_offset = 0
        self._show_folder_page()

    @Slot(dict)
    def _on_folder_status(self, payload: dict) -> None:
        path = payload.get("folder")
        if not path:
            return
        key = os.path.normcase(path)
        if payload.get("removed"):
            if key not in self._folder_payloads:
                return
            del self._folder_payloads[key]
            self._pending_folder_controls.discard(key)
            self._rescan_new_folders.discard(key)
            if self._rescan_pending:
                self._rescan_removed_folders.add(key)
            if self._pinned_folder == key:
                self._pinned_folder = None
            total = len(self._folder_payloads)
            if self._folder_offset and self._folder_offset >= total:
                self._folder_offset = max(0, ((total - 1) // _FOLDER_PAGE_SIZE) * _FOLDER_PAGE_SIZE)
            self._show_folder_page()
            return
        is_new = key not in self._folder_payloads
        if is_new and self._rescan_pending:
            self._rescan_added_folders.add(key)
        self._folder_payloads[key] = payload
        previous_pin = self._pinned_folder
        if payload.get("manual_preferred"):
            self._pinned_folder = key
        elif self._pinned_folder == key:
            self._pinned_folder = None
        if is_new:
            index = len(self._folder_payloads) - 1
            if self._folder_offset <= index < self._folder_offset + _FOLDER_PAGE_SIZE:
                self._add_folder_card(key, payload)
            self._refresh_folder_page()
        elif (card := self._folder_cards.get(key)) is not None:
            card.payload = payload
            self._render_folder_card(card)
            self._refresh_folder_controls(key, card)
        if self._pinned_folder != previous_pin:
            self._refresh_folder_reset()

    def _add_folder_card(self, key: str, payload: dict) -> None:
        path = payload["folder"]
        frame = QFrame()
        frame.setObjectName("studioCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.setSpacing(10)
        heading.addWidget(SquircleIconBadge("folder", PRIMARY, box_size=34, icon_size=17))
        name = ElidedLabel(os.path.basename(os.path.normpath(path)) or path)
        name.setObjectName("studioTitle")
        heading.addWidget(name, 1)
        new_badge = _label(tr("main.folders.new_badge"), "studioNewBadge")
        new_badge.setVisible(False)
        heading.addWidget(new_badge)
        status_label = _label("")
        status_label.setFont(ui_font(11))
        heading.addWidget(status_label)
        layout.addLayout(heading)
        location = ElidedLabel(path)
        location.setFont(ui_font(11))
        layout.addWidget(location)
        counts_label = ElidedLabel()
        counts_label.setObjectName("studioMuted")
        layout.addWidget(counts_label)
        actions = QHBoxLayout()
        pause = self._button("", lambda: self._submit_folder_control(key, "pause"))
        prioritize = self._button("", lambda: self._submit_folder_control(key, "prioritize"))
        actions.addWidget(pause)
        actions.addWidget(prioritize)
        actions.addStretch()
        layout.addLayout(actions)
        self._folder_grid.addWidget(frame, *divmod(len(self._folder_cards), self._folder_columns))
        card = self._folder_cards[key] = _FolderCard(frame, status_label, new_badge, counts_label, pause, prioritize, payload)
        self._render_folder_card(card)
        self._refresh_folder_controls(key, card)

    def _render_folder_card(self, card: _FolderCard) -> None:
        payload = card.payload
        key = os.path.normcase(payload["folder"])
        is_new_folder = key in self._rescan_new_folders
        card.new_badge.setText(tr("main.folders.new_badge"))
        card.new_badge.setVisible(is_new_folder)
        set_dynamic_property(card.frame, "newFolder", is_new_folder)
        state = "paused" if payload.get("paused") else payload.get("status") or ""
        status = _status_text(state)
        strict = self.cfg["upload_order"] == "folder"
        if payload.get("manual_preferred") and not strict:
            status = tr("main.folders.pinned_status", status=status)
        elif payload.get("preferred"):
            status = tr("main.folders.current_status" if strict else "main.folders.preferred_status", status=status)
        card.status.setText(status)
        set_tone(card.status, _tone(state))
        card.counts.setText(_counts_text(payload.get("counts") or {}) or tr("main.folders.no_jobs"))

    def _refresh_folder_controls(self, key: str, card: _FolderCard) -> None:
        available = self._running and not self._closing and not self._engine_command
        pinned = card.payload.get("manual_preferred")
        strict = self.cfg["upload_order"] == "folder"
        card.pause.setText(tr("main.folders.resume" if card.payload.get("paused") else "main.folders.pause"))
        card.pause.setEnabled(available and key not in self._pending_folder_controls)
        card.prioritize.setText(tr("main.folders.reset_priority" if pinned else "main.folders.prioritize"))
        card.prioritize.setEnabled(available and not self._pending_folder_controls and (pinned or not strict))
        card.prioritize.setToolTip(tr("main.upload_order.strict_tip") if strict and not pinned else "")

    def _refresh_folder_reset(self) -> None:
        key = self._pinned_folder
        button = self.btn_reset_folder_priority
        visible = key is not None and key not in self._folder_cards
        button.setVisible(visible)
        button.setEnabled(visible and self._running and not self._closing and
                          not self._engine_command and not self._pending_folder_controls)
        button.setToolTip(self._folder_payloads[key]["folder"] if visible else "")

    def _reset_folder_priority(self) -> None:
        if self.btn_reset_folder_priority.isEnabled() and self._pinned_folder is not None:
            self._queue_folder_control(self._pinned_folder, "reset")

    def _submit_folder_control(self, key: str, control: str) -> None:
        card = self._folder_cards[key]
        if control == "pause" and card.pause.isEnabled():
            action = "resume" if card.payload.get("paused") else "pause"
        elif control == "prioritize" and card.prioritize.isEnabled():
            action = "reset" if card.payload.get("manual_preferred") else "prioritize"
        else:
            return
        self._queue_folder_control(key, action)

    def _queue_folder_control(self, key: str, action: str) -> None:
        self._pending_folder_controls.add(key)
        for folder, view in self._folder_cards.items():
            self._refresh_folder_controls(folder, view)
        self._refresh_folder_reset()
        self.worker.control_folder(self._folder_payloads[key]["folder"], action)

    @Slot(str, str, bool)
    def _on_folder_control_finished(self, folder: str, _action: str, applied: bool) -> None:
        self._pending_folder_controls.discard(os.path.normcase(folder))
        for key, card in self._folder_cards.items():
            self._refresh_folder_controls(key, card)
        self._refresh_folder_reset()
        if not applied:
            self.status_bar.showMessage(tr("main.folders.action_failed"), 6500)

    @Slot(dict)
    def _on_delivery_status(self, payload: dict) -> None:
        self._delivery_payload = payload
        self._refresh_delivery_status()

    def _refresh_delivery_status(self) -> None:
        payload = self._delivery_payload
        reason = payload.get("reason")
        key = f"main.delivery.{reason}"
        path = payload.get("path")
        if reason == "availability" and not path:
            key = "main.delivery.delay"
        text = tr(key) if key in STRINGS else tr("main.delivery.stopped" if self._engine_status == "stopped" else "main.delivery.idle")
        if path:
            text += f" · {os.path.basename(os.path.normpath(path)) or path}"
        next_path = payload.get("next_path")
        if next_path and next_path != path:
            text += " · " + tr("main.delivery.next", name=os.path.basename(next_path) or next_path)
        folder = payload.get("preferred_folder")
        if folder:
            marker = "fallback" if payload.get("fallback") else "preferred"
            text += " · " + tr(f"main.delivery.{marker}", name=os.path.basename(os.path.normpath(folder)) or folder)
        if reason == "encoding" and (candidate := path or next_path) and candidate == self._compression_path:
            text += " · " + tr("main.delivery.encoding_progress", percent=self.bar_compression.value())
        deadline = payload.get("deadline")
        remaining = deadline - time() if deadline is not None else None
        if remaining is not None:
            text += f" · {_duration_text(remaining)}"
        self.lbl_delivery.setText(text)
        self.lbl_delivery.setToolTip("\n".join(dict.fromkeys(part for part in (text, path, next_path, folder) if part)))
        if not self._closing and remaining is not None and remaining > 0:
            if not self._delivery_timer.isActive():
                self._delivery_timer.start()
        else:
            self._delivery_timer.stop()

    @Slot(dict)
    def _on_queue_status(self, payload: dict) -> None:
        self._has_live_queue_payload = True
        self._render_queue_status(payload)
        if payload.get("new_jobs"):
            self._schedule_queue_refresh()

    def _render_queue_status(self, payload: dict) -> None:
        self._last_queue_payload = payload
        counts = payload.get("counts", {})
        self.lbl_encoding_queue.setText(tr(
            "main.queue.encoding_metrics", waiting=payload.get("encoding_waiting", 0),
            active=payload.get("encoding_active", 0), rate=_rate_text(payload.get("encode_avg_mbps")),
        ))
        self.lbl_upload_queue.setText(tr(
            "main.queue.upload_metrics", ready=payload.get("ready", 0), rate=_rate_text(payload.get("upload_avg_mbps")),
        ))
        pending = sum(count for state, count in counts.items() if state not in {"sent", "cancelled"})
        self.lbl_queue_progress.setText(tr(
            "main.queue.progress", sent=payload.get("sent", 0), total=payload.get("total", 0),
            failed=payload.get("failed", 0), paused=payload.get("paused", 0),
        ))
        self.lbl_queue_bytes.setText(tr(
            "main.queue.bytes", sent=_size_text(payload.get("sent_bytes", 0)),
            total=_size_text(payload.get("total_bytes", 0)), remaining=_size_text(payload.get("remaining_bytes", 0)),
        ))
        self.lbl_queue_eta.setText(tr(
            "main.queue.eta", encoding=_duration_text(payload.get("encode_eta")),
            upload=_duration_text(payload.get("upload_eta")), total=_duration_text(payload.get("total_eta")),
        ))
        self.lbl_queue_counts.setText(_counts_text(counts) or tr("main.queue.empty"))
        noun = tr("main.job_singular") if pending == 1 else tr("main.job_plural")
        self.lbl_queue_total.setText(tr("main.queue_total", count=pending, noun=noun))
        self.tabs.setTabText(0, tr("main.tab.queue_count", count=pending) if pending else tr("main.tab.queue"))
        self._update_nav_badge(0, pending)
        self._update_nav_badge(5, int(payload.get("failed", 0)))

    @Slot(dict)
    def _on_job_changed(self, job: dict) -> None:
        job_id = job.get("id")
        if job_id is None:
            return
        state = job.get("state") or ""
        path = job.get("path") or ""
        if state in _ACTIVE:
            self._job_by_path[path] = job_id
        else:
            self._job_activity.pop(job_id, None)
            if self._job_by_path.get(path) == job_id:
                del self._job_by_path[path]
            if self._readiness_path == path:
                self._readiness_path = ""
                self.lbl_readiness.setText(tr("main.readiness.idle"))
            if self._compression_path == path and self.bar_compression.value() < 100:
                self.lbl_comp_stats.setText(_status_text(state))
        if job_id in self._job_rows and (self.queue_state.currentData() == state or
                                         (not self.queue_state.currentData() and state not in {"sent", "cancelled"})):
            self._render_queue_job(job)
        self._schedule_queue_refresh()

    def _render_queue_job(self, job: dict) -> None:
        job_id = job["id"]
        state = job["state"]
        path = job["path"]

        self._jobs[job_id] = job
        item = self._job_rows.get(job_id)
        if item is None:
            row = self.table_jobs.rowCount()
            self.table_jobs.insertRow(row)
            item = QTableWidgetItem(job.get("filename") or os.path.basename(path))
            item.setFont(ui_font(12))
            item.setIcon(self._job_video_icon)
            item.setData(Qt.UserRole, job_id)
            item.setToolTip(path)
            self.table_jobs.setItem(row, 0, item)
            self._job_rows[job_id] = item
        row = item.row()
        folder = job.get("folder") or ""
        for column, value in enumerate(
            (_job_status_text(job), str(job.get("attempts", 0)), _size_text(job.get("size_bytes")),
             _retry_time(job.get("next_attempt")), os.path.basename(os.path.normpath(folder)) if folder else "—",
             _priority_text(job.get("priority", 0))), 1
        ):
            cell = self.table_jobs.item(row, column)
            if cell is None:
                cell = QTableWidgetItem(value)
                cell.setFont(ui_font(11))
                if column in (2, 3, 4, 6):
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table_jobs.setItem(row, column, cell)
            elif cell.text() != value:
                cell.setText(value)
            if column == 1:
                cell.setData(Qt.UserRole, state)
            elif column == 5:
                cell.setToolTip(folder)
        if self.table_jobs.currentRow() == row:
            self._refresh_job_selection()

    def _queue_filter_changed(self, *_ignored) -> None:
        self._queue_offset = 0
        self._queue_token += 1
        self._schedule_queue_refresh()

    def _turn_queue_page(self, direction: int) -> None:
        self._queue_offset = max(0, self._queue_offset + direction * QUEUE_PAGE_SIZE)
        self._queue_token += 1
        self.btn_queue_previous.setEnabled(False)
        self.btn_queue_next.setEnabled(False)
        self._schedule_queue_refresh()

    def _schedule_queue_refresh(self) -> None:
        self._queue_dirty = True
        if not self._closing and not self._queue_pending and not self._queue_timer.isActive():
            self._queue_timer.start()

    def _refresh_queue_table(self) -> None:
        if self._closing or self._queue_pending:
            return
        self._queue_dirty = False
        self._queue_pending = True
        self.worker.refresh_queue(self._queue_token, self._queue_offset, self.queue_search.text().strip(),
                                  self.queue_folder.text().strip(), self.queue_state.currentData())

    @Slot(int, list, int, dict, str)
    def _show_queue_page(self, token: int, records: list, total: int, snapshot: dict, error: str) -> None:
        self._queue_pending = False
        if self._closing:
            return
        if token == self._queue_token:
            if error:
                self.lbl_queue_page.setText(error)
                self.btn_queue_previous.setEnabled(False)
                self.btn_queue_next.setEnabled(False)
            elif self._queue_offset and self._queue_offset >= total:
                self._queue_offset = max(0, ((total - 1) // QUEUE_PAGE_SIZE) * QUEUE_PAGE_SIZE)
                self._schedule_queue_refresh()
            else:
                selected = {item.data(Qt.UserRole) for item in self.table_jobs.selectedItems() if item.column() == 0}
                previous = self.table_jobs.blockSignals(True)
                try:
                    if list(self._job_rows) != [job["id"] for job in records]:
                        self._jobs.clear()
                        self._job_rows.clear()
                        self.table_jobs.setRowCount(0)
                    for job in records:
                        self._render_queue_job(job)
                    selection = self.table_jobs.selectionModel()
                    for job_id in selected:
                        if (item := self._job_rows.get(job_id)) is not None and not item.isSelected():
                            selection.select(self.table_jobs.model().index(item.row(), 0),
                                             selection.SelectionFlag.Select | selection.SelectionFlag.Rows)
                finally:
                    self.table_jobs.blockSignals(previous)
                if not self._running or not self._has_live_queue_payload:
                    self._render_queue_status(snapshot)
                lo = self._queue_offset + 1 if records else 0
                hi = self._queue_offset + len(records)
                self.lbl_queue_page.setText(tr("main.queue.page_range", lo=lo, hi=hi, total=total))
                self.btn_queue_previous.setEnabled(self._queue_offset > 0)
                self.btn_queue_next.setEnabled(hi < total)
                self._refresh_job_selection()
        if self._queue_dirty:
            self._schedule_queue_refresh()

    def _batch_candidates(self) -> tuple[str, ...]:
        return tuple(item.data(Qt.UserRole) for item in self.table_jobs.selectedItems()
                     if item.column() == 0 and self._jobs[item.data(Qt.UserRole)]["state"] in BULK_RETRY_STATES)

    def _retry_selected_jobs(self) -> None:
        ids = self._batch_candidates()
        if not self.btn_batch_retry.isEnabled() or not ids:
            return
        if QMessageBox.question(self, tr("main.retry_batch.title"),
                                tr("main.retry_batch.prompt", count=len(ids))
                                ) != QMessageBox.Yes:
            return
        self._batch_pending = True
        self._refresh_job_selection()
        self.worker.retry_selected(ids)

    @Slot(int, int, str)
    def _batch_retry_finished(self, applied: int, requested: int, error: str) -> None:
        self._batch_pending = False
        self._refresh_job_selection()
        self._schedule_queue_refresh()
        self.status_bar.showMessage(error or tr("main.retry_batch.result", applied=applied, requested=requested), 8000)

    def _selected_job(self) -> Optional[dict]:
        selected = self.table_jobs.selectionModel().selectedRows()
        if not selected:
            return None
        row = self.table_jobs.currentRow()
        item = self.table_jobs.item(row, 0)
        if item is None or not item.isSelected():
            item = self.table_jobs.item(selected[0].row(), 0)
        return self._jobs.get(item.data(Qt.UserRole)) if item is not None else None

    @Slot()
    def _refresh_job_selection(self) -> None:
        job = self._selected_job()
        self.btn_batch_retry.setEnabled(not self._batch_pending and not self._closing and not self._engine_command
                                       and bool(self._batch_candidates()))
        state = job.get("state", "") if job else ""
        available = bool(
            job and self._running and not self._closing and not self._engine_command
            and job["id"] not in self._pending_job_controls
        )
        self.btn_job_pause.setEnabled(available and (state in _PAUSABLE or state == "paused"))
        self.btn_job_pause.setText(tr("main.job.resume") if state == "paused" else tr("main.job.pause"))
        encoding = job and job.get("encoding") == "pending" and state in {
            "validating", "compressing", "validating_compression",
        }
        self.btn_job_cancel.setEnabled(available and (state in _CANCELLABLE or bool(encoding)))
        self.btn_job_retry.setEnabled(available and state in _RETRYABLE)
        self.btn_job_reconcile.setEnabled(available and state == "ambiguous")
        # Strict mode follows folder order and never honors a manual override.
        priority_available = available and state in _PRIORITIZABLE
        strict = self.cfg["upload_order"] == "folder"
        self.btn_job_priority.setEnabled(priority_available and (not strict or bool(job.get("priority"))))
        self.btn_job_priority.setToolTip(tr("main.upload_order.strict_tip") if strict else "")
        self.action_job_priority.setEnabled(priority_available and not strict)
        self.action_job_next.setEnabled(priority_available and not strict and state != "paused")
        self.action_job_next.setText(tr(
            "main.job.encode_next" if job and job.get("encoding") == "pending" else "main.job.send_next"
        ))
        self.action_job_reset.setEnabled(priority_available and bool(job.get("priority")))
        if job:
            self.lbl_job_name.setText(job.get("filename") or os.path.basename(job["path"]))
            target = self.cfg.get("chat_id")
            self.lbl_job_target.setText(tr("main.job.destination", target=target) if target else tr("main.job.no_destination"))
            self.lbl_job_state.setText(_job_status_text(job))
            set_tone(self.lbl_job_state, _tone(state))
            details = [job["path"]]
            if error := job.get("error"):
                details.append(redact_log_text(error))
            if activity := self._job_activity.get(job["id"]):
                details.append(activity)
            if state == "ambiguous":
                details.append(tr("main.job.ambiguous_hint"))
            text = "\n".join(details)
        else:
            self.lbl_job_name.setText(tr("main.job.none_selected"))
            self.lbl_job_target.setText("")
            self.lbl_job_state.setText("—")
            set_tone(self.lbl_job_state, None)
            text = tr("main.job.select_prompt")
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
            tr("main.job.diagnose").rstrip("…"),
            tr("main.job.diagnose_prompt"),
        )
        if not accepted:
            return
        value = value.strip()
        message_id = None
        if value:
            if not (len(value) <= 10 and value.isascii() and value.isdecimal() and 0 < int(value) <= 2**31 - 1):
                QMessageBox.warning(self, tr("main.job.invalid_id_title"), tr("main.job.invalid_id_body"))
                return
            message_id = int(value)
        if (selected := self._selected_job()) and selected["id"] == job["id"]:
            self._submit_job_control("reconcile", message_id)

    def _edit_job_priority(self) -> None:
        job = self._selected_job()
        if not job or not self.action_job_priority.isEnabled():
            return
        priority = job.get("priority", 0)
        value, accepted = QInputDialog.getInt(
            self, tr("main.job.set_priority").rstrip("…"), tr("main.job.priority_prompt"),
            0 if priority == _SEND_NEXT else priority, -1, 9,
        )
        if accepted and (selected := self._selected_job()) and selected["id"] == job["id"]:
            self._submit_job_control("priority", value)

    def _submit_job_control(self, action: str, value: Optional[int] = None) -> None:
        button = {
            "pause": self.btn_job_pause, "resume": self.btn_job_pause,
            "cancel": self.btn_job_cancel, "retry": self.btn_job_retry, "reconcile": self.btn_job_reconcile,
            "priority": self.btn_job_priority,
        }[action]
        if not button.isEnabled() or (job := self._selected_job()) is None:
            return
        job_id = job["id"]
        self._pending_job_controls.add(job_id)
        self._refresh_job_selection()
        self.worker.control_job(job_id, action, value)

    @Slot(object, str, bool)
    def _on_job_control_finished(self, job_id: str, action: str, applied: bool) -> None:
        self._pending_job_controls.discard(job_id)
        if action == "priority" and applied:
            self._schedule_queue_refresh()
        self._refresh_job_selection()
        if not applied:
            self.status_bar.showMessage(tr("main.job.action_failed"), 6500)
        elif action == "reconcile":
            self.status_bar.showMessage(tr("main.job.diagnose_requested"), 6500)

    @Slot(str, str, int, float)
    def _on_file_checking(self, path: str, filename: str, attempt: int, size_mb: float) -> None:
        self._readiness_path = path
        details = tr("main.readiness.checking", filename=filename, attempt=attempt)
        details += f", {size_mb:.1f} MB)" if size_mb else ")"
        self.lbl_readiness.setText(tr("main.readiness.details", details=details))
        self._set_job_activity(path, details)

    @Slot(str, str)
    def _on_file_stable(self, path: str, filename: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(tr("main.readiness.stable", filename=filename))
        self._set_job_activity(path, tr("main.job.source_stable"))

    @Slot(str, str, str)
    def _on_file_skipped(self, path: str, filename: str, reason: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(tr("main.readiness.skipped", filename=filename, reason=reason))

    @Slot(str, str, str, object)
    def _on_upload_started(self, path: str, filename: str, ftype: str, size: int) -> None:
        self._upload_path = path
        self.lbl_upload_file.setText(filename)
        self.lbl_upload_context.setText(tr("main.upload.preparing"))
        self.lbl_upload_metric.setText(f"{_size_text(0)} / {_size_text(size)}")
        self._upload_bar_animator.set_value(0)
        text = tr("main.upload.starting", ftype=ftype)
        self.lbl_upload_stats.setText(text)
        self._set_job_activity(path, text)

    @Slot(str, str, object, object, float, int, str)
    def _on_upload_progress(
        self, path: str, filename: str, sent: int, total: int, speed: float, pct: int, bar: str
    ) -> None:
        eta = timedelta(seconds=round((total - sent) / (speed * 1024 ** 2))) if speed > 0 and total > sent else None
        transfer = f"{_size_text(sent)} / {_size_text(total)}"
        text = f"{speed:.1f} MB/s"
        if eta is not None:
            text += f" · ETA {eta}"
        if path == self._upload_path:
            self._upload_bar_animator.set_value(pct)
            self.lbl_upload_metric.setText(transfer)
            self.lbl_upload_context.setText(tr("main.upload.transferring"))
            self.lbl_upload_stats.setText(text)
        self._set_job_activity(path, tr("main.upload.transfer_activity", pct=pct, transfer=transfer, text=text))

    @Slot(str, str, object)
    def _on_upload_finished(self, path: str, filename: str, size: int) -> None:
        if path == self._upload_path:
            self._upload_bar_animator.set_value(100)
            self.lbl_upload_metric.setText(_size_text(size))
            self.lbl_upload_context.setText(tr("main.upload.confirmed"))
            self.lbl_upload_stats.setText(tr("main.upload.completed"))
        if not self._history_timer.isActive():
            self._history_timer.start()

    @Slot(str, str, dict)
    def _on_upload_failed(self, path: str, filename: str, details: dict) -> None:
        state = details.get("state") or ""
        category = details.get("category") or ""
        folder = details.get("folder") or ""
        error = redact_log_text(str(details.get("error") or "")).strip()
        next_attempt = details.get("next_attempt")

        if state == "ambiguous":
            title = tr("main.upload.not_confirmed_title")
        elif state == "retry":
            title = tr("main.upload.retrying_title")
        else:
            title = tr("main.upload.failed_title")

        diag = get_diagnoses().get(category) if category and category != "unknown" else None
        label = diag[0] if diag else ""
        if label and error:
            reason = f"{label}: {error}"
        elif error:
            reason = error
        elif label:
            reason = label
        else:
            reason = tr("main.upload.not_confirmed_stats")

        parts = [reason]
        if state == "retry" and isinstance(next_attempt, (int, float)):
            remaining = next_attempt - time()
            if remaining > 0:
                parts.append(tr("main.upload.retry_in", duration=_duration_text(remaining)))
        elif state == "ambiguous":
            parts.append(tr("main.upload.verify_hint"))
        summary = " · ".join(parts)

        if path == self._upload_path:
            self.lbl_upload_context.setText(title)
            self.lbl_upload_stats.setText(summary)
        self._set_job_activity(path, summary)
        header = f"📁 {folder} · {filename}" if folder else filename
        self.status_bar.showMessage(f"{title} — {header}: {summary}", 8000)
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify(title, f"{header}\n{summary}", QSystemTrayIcon.Warning)

    @Slot(str, str, float, float)
    def _on_compression_started(self, path: str, filename: str, size_mb: float, target_mb: float) -> None:
        self._compression_path = path
        self._compression_encoder_text = str(self.cfg.get("encoder", "auto"))
        self.lbl_comp_file.setText(filename)
        self.lbl_comp_metric.setText(f"{size_mb:.0f} → {target_mb:.0f} MiB")
        self.lbl_comp_context.setText(tr("main.comp.encoding"))
        self._compression_bar_animator.set_value(0)
        self._set_compression_stats(tr("main.comp.compressing"))

    @Slot(str, str)
    def _on_compression_encoder(self, path: str, encoder: str) -> None:
        if path == self._compression_path and encoder != self._compression_encoder_text:
            self._compression_encoder_text = encoder
            self._set_compression_stats(self._compression_stats)

    def _set_compression_stats(self, text: str) -> None:
        self._compression_stats = text
        text = tr("main.comp.encoder_suffix", text=text, encoder=self._compression_encoder_text)
        self.lbl_comp_stats.setText(text)
        self._set_job_activity(self._compression_path, tr("main.comp.activity", pct=self.bar_compression.value(), text=text))
        if self._delivery_payload.get("reason") == "encoding":
            self._refresh_delivery_status()

    @Slot(str, str, int, str, str, str)
    def _on_compression_progress(
        self, path: str, filename: str, pct: int, speed: str, eta: str, bar: str
    ) -> None:
        if path == self._compression_path:
            self._compression_bar_animator.set_value(pct)
            self._set_compression_stats(f"{speed.removesuffix('x')}x {eta}".strip() if speed else eta or tr("main.comp.compressing"))

    @Slot(str, str, str, float)
    def _on_compression_finished(self, path: str, filename: str, comp_path: str, final_mb: float) -> None:
        if path == self._compression_path:
            self._compression_bar_animator.set_value(100)
            self.lbl_comp_context.setText(tr("main.comp.finished"))
            self._set_compression_stats(tr("main.comp.finished_stats", mb=final_mb))

    @Slot(int)
    def _on_flood_wait(self, seconds: int) -> None:
        self.status_bar.showMessage(tr("main.flood_wait", seconds=seconds), 5000)

    @Slot(str)
    def _on_scan_started(self, path: str) -> None:
        self._append_log(tr("main.log.scan_started", path=path))

    @Slot(int, int, int)
    def _on_scan_finished(self, total: int, skipped: int, pending: int) -> None:
        self._append_log(tr("main.log.scan_finished", total=total, skipped=skipped, pending=pending))
        if self._rescan_pending:
            new_keys = (set(self._folder_payloads) - self._rescan_known_folders) | (
                self._rescan_added_folders & set(self._folder_payloads)
            )
            self._set_rescan_pending(False)
            self._complete_rescan_feedback(
                new_keys=new_keys,
                pending=pending,
                removed_folders=len(self._rescan_removed_folders),
                total=total,
            )
            self._refresh_controls()
            self._schedule_queue_refresh()
            self.recovery_panel.refresh()

    @Slot(str, str, int, int)
    def _on_folder_started(self, path: str, name: str, pending: int, sent: int) -> None:
        self._append_log(tr("main.log.folder_started", name=name, pending=pending))

    @Slot(str, str)
    def _on_folder_finished(self, path: str, name: str) -> None:
        self._append_log(tr("main.log.folder_completed", name=name))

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

    def _workspace_changed(self, index: int) -> None:
        for tab_idx, button in self._nav_buttons.items():
            active = tab_idx == index
            set_dynamic_property(button, "active", active)
            icon_kind = self._nav_meta[tab_idx][0]
            button.setIcon(icon(icon_kind, PRIMARY if active else MUTED))
        self._update_page_header()
        if self.tabs.currentWidget() is self.health_panel:
            self._refresh_health()
            self._health_timer.start()
        else:
            self._health_timer.stop()

    def _refresh_health(self) -> None:
        if not self._closing and not self._health_pending:
            self._health_pending = True
            self.worker.refresh_health({"connection": self._connection, "state": self._engine_status})

    @Slot(dict)
    def _show_health(self, snapshot: dict) -> None:
        self._health_pending = False
        if not self._closing:
            self.health_panel.set_snapshot(snapshot)

    @Slot(int, str, str, str, str)
    def _history_page_requested(self, offset: int, text: str, folder: str, start: str, end: str) -> None:
        self._history_query = (offset, text, folder, start, end)
        self._history_token += 1
        self._refresh_history_table()

    def _refresh_history_table(self) -> None:
        if self._closing:
            return
        if self._history_pending:
            self._history_dirty = True
            return
        self._history_pending = True
        self._refresh_controls()
        self.worker.refresh_history(self._history_token, *self._history_query)

    @Slot(int, list, int, int, int, str)
    def _show_history(self, token: int, records: list, total: int, count: int, offset: int, error: str) -> None:
        self._history_pending = False
        if token == self._history_token and not self._closing:
            if not error and offset and offset >= total:
                self._history_query = (0, *self._history_query[1:])
                self._history_dirty = True
            else:
                self.history_panel.show_page(records, total, count, offset, error)
            if count >= 0:
                self._set_sent_count_label(count)
        if self._history_dirty and not self._closing:
            self._history_dirty = False
            self._history_timer.start()
        self._refresh_controls()

    def _on_clear_history_clicked(self) -> None:
        reply = QMessageBox.question(
            self, tr("main.history_clear.title"),
            tr("main.history_clear.prompt"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply == QMessageBox.Yes and self.btn_clear_hist.isEnabled():
            self._history_pending = True
            self._refresh_controls()
            self.worker.clear_history(self._history_token, *self._history_query)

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
                tr("main.tray_minimized.title"),
                tr("main.tray_minimized.body"),
            )
            return
        if not self._closing:
            self._closing = True
            self._set_rescan_pending(False)
            self._upload_bar_animator.stop()
            self._compression_bar_animator.stop()
            self._history_timer.stop()
            self._queue_timer.stop()
            self._health_timer.stop()
            self._delivery_timer.stop()
            if self.tray is not None:
                self.tray.hide()
            self._refresh_controls()
            self.worker.shutdown()
