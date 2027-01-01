"""
Settings and configuration dialog for tgupsend desktop application.
Provides credential management, path selection, and performance tuning.
"""

from __future__ import annotations

import os
from threading import Thread
from typing import Dict, Any, Optional

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QBoxLayout,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
    QFrame,
    QWidget,
    QFormLayout,
    QGridLayout,
    QLineEdit,
    QListWidget,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QPushButton,
    QFileDialog,
    QLabel,
    QMessageBox,
    QCheckBox,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
)
from telethon.sessions import MemorySession

from tgupsend.core.config import (
    DEFAULT_CONFIG, DEFAULT_PROXY, LANGUAGES, PROXY_SCHEMES, THEMES, UPLOAD_ORDERS,
    get_configured_watch_folders, normalize_upload_order, parse_topic_id, register_log_secrets,
    validate_config,
)
from tgupsend.core.client import TelegramMTProtoBot
from tgupsend.core.autostart import set_autostart, is_autostart_enabled
from tgupsend.core.i18n import set_language, tr
from tgupsend.gui.studio import CORAL, GREEN, IOSToggleSwitch, PRIMARY, SquircleIconBadge, set_tone, ui_font


class SettingsDialog(QDialog):
    """Configuration management dialog with connection test capability."""

    config_saved = Signal(dict)
    theme_changed = Signal(str)
    language_changed = Signal(str)
    _connection_test_finished = Signal(bool)

    def __init__(
        self,
        current_config: Dict[str, Any],
        parent: Optional[QWidget] = None,
        *,
        profile_dir: Optional[str] = None,
    ):
        super().__init__(parent)
        self.resize(1060, 760)
        self.setMinimumSize(540, 480)
        self.profile_dir = profile_dir if profile_dir is not None else os.getcwd()

        self.cfg = dict(DEFAULT_CONFIG)
        if "watch_folder" in current_config and "watch_folders" not in current_config:
            self.cfg.pop("watch_folders", None)
        self.cfg.update(current_config)
        self.cfg["upload_order"] = normalize_upload_order(self.cfg["upload_order"])
        set_language(self.cfg.get("language"))

        self._initial_cfg = dict(self.cfg)
        self._text_bindings: list[tuple[Any, str]] = []
        self._conn_status_key: Optional[str] = None
        self._folders_feedback_key: Optional[str] = None
        self._init_ui()
        self._load_values()
        self._loaded_values = self.get_config_dict()
        self.retranslate_ui()
        self._connection_test_finished.connect(self._on_connection_test_finished)
        self.combo_theme.currentIndexChanged.connect(lambda: self.theme_changed.emit(self.combo_theme.currentData()))
        self.combo_language.currentIndexChanged.connect(lambda: self.language_changed.emit(self.combo_language.currentData()))

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 16, 20, 12)
        main_layout.setSpacing(14)

        title_column = QVBoxLayout()
        title_column.setSpacing(2)
        self.lbl_heading = QLabel()
        self.lbl_heading.setObjectName("studioHeading")
        self.lbl_caption = QLabel()
        self.lbl_caption.setObjectName("studioMuted")
        self.lbl_caption.setWordWrap(True)
        title_column.addWidget(self.lbl_heading)
        title_column.addWidget(self.lbl_caption)
        self._page_header = QBoxLayout(QBoxLayout.LeftToRight)
        self._page_header.addLayout(title_column, 1)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.btn_back = QPushButton()
        self.btn_back.setCursor(Qt.PointingHandCursor)
        self.btn_back.clicked.connect(self.reject)
        header.addWidget(self.btn_back)
        header.addStretch()
        self.btn_discard = QPushButton()
        self.btn_discard.setCursor(Qt.PointingHandCursor)
        self.btn_discard.clicked.connect(self._discard_changes)
        header.addWidget(self.btn_discard)
        self.btn_save = QPushButton()
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setProperty("primary", True)
        self.btn_save.clicked.connect(self._on_save)
        header.addWidget(self.btn_save)
        self._page_header.addLayout(header)
        main_layout.addLayout(self._page_header)
        divider = QFrame()
        divider.setObjectName("studioDivider")
        divider.setFixedHeight(1)
        main_layout.addWidget(divider)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        cards = QVBoxLayout(content)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(14)
        self.tab_appearance = self._make_card("settings.appearance.title", "settings.appearance.subtitle", "settings")
        self.combo_theme = QComboBox()
        for key in THEMES:
            self.combo_theme.addItem(tr(f"theme.{key}"), key)
        self._add_form_row(self.tab_appearance.form, "settings.appearance.theme", self.combo_theme)
        self.combo_language = QComboBox()
        for key, label in LANGUAGES.items():
            self.combo_language.addItem(label, key)
        self._add_form_row(self.tab_appearance.form, "settings.appearance.language", self.combo_language)
        cards.addWidget(self.tab_appearance)

        self.tab_telegram = self._make_card("settings.telegram.title", "settings.telegram.subtitle", "send")
        self._setup_telegram_tab()
        cards.addWidget(self.tab_telegram)

        self._policy_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self._policy_layout.setSpacing(14)
        self.tab_performance = self._make_card("settings.performance.title", "settings.performance.subtitle", "movie", GREEN)
        self._setup_performance_tab()
        self._policy_layout.addWidget(self.tab_performance, 1)
        self.tab_upload = self._make_card("settings.upload.title", "settings.upload.subtitle", "upload")
        self._setup_upload_tab()
        self._policy_layout.addWidget(self.tab_upload, 1)
        cards.addLayout(self._policy_layout)
        self.tab_storage = self._make_card("settings.storage.title", "settings.storage.subtitle", "folder")
        self._setup_storage_tab()
        self._setup_maintenance_tab()
        cards.addWidget(self.tab_storage)
        cards.addStretch(1)
        scroll.setWidget(content)
        main_layout.addWidget(scroll, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_policy_layout"):
            self._policy_layout.setDirection(QBoxLayout.TopToBottom if self.width() < 960 else QBoxLayout.LeftToRight)
            self._page_header.setDirection(QBoxLayout.TopToBottom if self.width() < 880 else QBoxLayout.LeftToRight)

    def _make_card(self, title_key: str, caption_key: str, symbol: str, color: str = PRIMARY) -> QWidget:
        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 0)
        section_layout.setSpacing(6)
        section_header = QLabel()
        section_header.setObjectName("studioSectionHeader")
        self._text_bindings.append((section_header, title_key))
        header_row = QHBoxLayout()
        header_row.setContentsMargins(10, 0, 10, 0)
        header_row.addWidget(section_header)
        header_row.addStretch()
        section_layout.addLayout(header_row)

        card = QFrame()
        card.setObjectName("studioCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        title_row.addWidget(SquircleIconBadge(symbol, color, box_size=34, icon_size=17))
        muted = QLabel()
        muted.setObjectName("studioMuted")
        muted.setWordWrap(True)
        self._text_bindings.append((muted, caption_key))
        title_row.addWidget(muted, 1)
        layout.addLayout(title_row)
        divider = QFrame()
        divider.setObjectName("studioDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        layout.addLayout(form)
        section_layout.addWidget(card)
        section.form = form
        return section

    def _add_form_row(self, form: QFormLayout, label_key: str, field: Any) -> None:
        label = QLabel()
        self._text_bindings.append((label, label_key))
        form.addRow(label, field)

    def _setup_telegram_tab(self) -> None:
        form = QGridLayout()
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        self.tab_telegram.form.addRow(form)

        def field(row, column, label_key, editor, layout=None, literal=False):
            label = QLabel(label_key if literal else "")
            if not literal:
                self._text_bindings.append((label, label_key))
            label.setObjectName("studioLabel")
            label.setBuddy(editor)
            form.addWidget(label, row * 2, column)
            if layout is None:
                form.addWidget(editor, row * 2 + 1, column)
            else:
                form.addLayout(layout, row * 2 + 1, column)
        self.input_bot_token = QLineEdit()
        self.input_bot_token.setEchoMode(QLineEdit.Password)
        self.btn_toggle_token = QPushButton()
        self.btn_toggle_token.setFixedWidth(72)
        self.btn_toggle_token.clicked.connect(self._toggle_token_visibility)
        token_row = QHBoxLayout()
        token_row.addWidget(self.input_bot_token)
        token_row.addWidget(self.btn_toggle_token)
        field(1, 0, "settings.bot_token", self.input_bot_token, token_row)
        self.input_chat_id = QLineEdit()
        self.input_chat_id.setPlaceholderText("-1001234567890")
        self.input_chat_id.setFont(ui_font())
        field(1, 1, "settings.chat_id", self.input_chat_id)
        self.input_api_id = QLineEdit()
        self.input_api_id.setFont(ui_font())
        field(0, 0, "API ID", self.input_api_id, literal=True)
        self.input_api_hash = QLineEdit()
        self.input_api_hash.setEchoMode(QLineEdit.Password)
        self.input_api_hash.setFont(ui_font())
        field(0, 1, "API HASH", self.input_api_hash, literal=True)
        self.input_session_name = QLineEdit()
        self.input_session_name.setPlaceholderText("telegram_uploader")
        field(2, 0, "settings.session_name", self.input_session_name)
        self.input_topic_id = QLineEdit()
        self.input_topic_id.setFont(ui_font())
        field(2, 1, "settings.topic_id", self.input_topic_id)
        test_row = QHBoxLayout()
        self.btn_test_conn = QPushButton()
        self.btn_test_conn.setCursor(Qt.PointingHandCursor)
        self.btn_test_conn.clicked.connect(self._on_test_connection)
        self.lbl_conn_result = QLabel("")
        test_row.addWidget(self.btn_test_conn)
        test_row.addWidget(self.lbl_conn_result)
        test_row.addStretch()
        form.addLayout(test_row, 6, 0, 1, 2)

        routes_box = QVBoxLayout()
        routes_box.setSpacing(6)
        self.table_folder_routes = QTableWidget(0, 3)
        self.table_folder_routes.setShowGrid(False)
        self.table_folder_routes.verticalHeader().hide()
        self.table_folder_routes.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table_folder_routes.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table_folder_routes.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table_folder_routes.setColumnWidth(2, 100)
        self.table_folder_routes.setFixedHeight(104)
        self.table_folder_routes.itemSelectionChanged.connect(self._update_route_buttons)
        routes_box.addWidget(self.table_folder_routes)
        route_actions = QHBoxLayout()
        route_actions.setSpacing(8)
        self.btn_add_route = QPushButton()
        self.btn_add_route.setCursor(Qt.PointingHandCursor)
        self.btn_add_route.clicked.connect(self._on_add_route)
        self.btn_remove_route = QPushButton()
        self.btn_remove_route.setCursor(Qt.PointingHandCursor)
        self.btn_remove_route.setProperty("danger", True)
        self.btn_remove_route.setEnabled(False)
        self.btn_remove_route.clicked.connect(self._on_remove_route)
        route_actions.addWidget(self.btn_add_route)
        route_actions.addWidget(self.btn_remove_route)
        route_actions.addStretch()
        routes_box.addLayout(route_actions)
        self._add_form_row(self.tab_telegram.form, "settings.folder_routes", routes_box)

        self.chk_proxy_enabled = IOSToggleSwitch()
        self.chk_proxy_enabled.toggled.connect(self._update_proxy_inputs)
        self._add_form_row(self.tab_telegram.form, "settings.proxy_row", self.chk_proxy_enabled)
        proxy_endpoint = QHBoxLayout()
        proxy_endpoint.setSpacing(8)
        self.combo_proxy_scheme = QComboBox()
        for scheme in PROXY_SCHEMES:
            self.combo_proxy_scheme.addItem(scheme.upper(), scheme)
        self.input_proxy_host = QLineEdit()
        self.spin_proxy_port = QSpinBox()
        self.spin_proxy_port.setRange(1, 65535)
        self.spin_proxy_port.setValue(1080)
        proxy_endpoint.addWidget(self.combo_proxy_scheme)
        proxy_endpoint.addWidget(self.input_proxy_host, 1)
        proxy_endpoint.addWidget(self.spin_proxy_port)
        self._add_form_row(self.tab_telegram.form, "settings.proxy_endpoint_row", proxy_endpoint)
        proxy_auth = QHBoxLayout()
        proxy_auth.setSpacing(8)
        self.input_proxy_user = QLineEdit()
        self.input_proxy_pass = QLineEdit()
        self.input_proxy_pass.setEchoMode(QLineEdit.Password)
        proxy_auth.addWidget(self.input_proxy_user, 1)
        proxy_auth.addWidget(self.input_proxy_pass, 1)
        self._add_form_row(self.tab_telegram.form, "settings.proxy_auth_row", proxy_auth)

    def _setup_storage_tab(self) -> None:
        layout = self.tab_storage.form
        folders_box = QVBoxLayout()
        folders_box.setSpacing(6)
        self.list_watch_folders = QListWidget()
        self.list_watch_folders.setSelectionMode(QListWidget.SingleSelection)
        self.list_watch_folders.setFixedHeight(96)
        self.list_watch_folders.itemSelectionChanged.connect(self._update_folder_buttons)
        folders_box.addWidget(self.list_watch_folders)
        folder_actions = QHBoxLayout()
        folder_actions.setSpacing(8)
        self.btn_browse_folder = QPushButton()
        self.btn_browse_folder.setCursor(Qt.PointingHandCursor)
        self.btn_browse_folder.clicked.connect(self._on_browse_folder)
        self.btn_remove_folder = QPushButton()
        self.btn_remove_folder.setCursor(Qt.PointingHandCursor)
        self.btn_remove_folder.setProperty("danger", True)
        self.btn_remove_folder.setEnabled(False)
        self.btn_remove_folder.clicked.connect(self._on_remove_folder)
        folder_actions.addWidget(self.btn_browse_folder)
        folder_actions.addWidget(self.btn_remove_folder)
        folder_actions.addStretch()
        folders_box.addLayout(folder_actions)
        self.lbl_folders_feedback = QLabel("")
        self.lbl_folders_feedback.setObjectName("studioMuted")
        self.lbl_folders_feedback.setWordWrap(True)
        self.lbl_folders_feedback.setVisible(False)
        folders_box.addWidget(self.lbl_folders_feedback)
        self._add_form_row(layout, "settings.monitored_folders", folders_box)
        self.input_db_file = QLineEdit()
        self._add_form_row(layout, "settings.db_file", self.input_db_file)
        self.input_ignored_folders = QLineEdit()
        self._add_form_row(layout, "settings.ignored_folders", self.input_ignored_folders)

    def _setup_performance_tab(self) -> None:
        layout = self.tab_performance.form
        self.combo_encoder = QComboBox()
        self.combo_encoder.addItems(["auto", "nvenc", "amf", "qsv", "cpu"])
        self._add_form_row(layout, "settings.encoder", self.combo_encoder)
        self.spin_max_mb = QSpinBox()
        self.spin_max_mb.setRange(1, 4000)
        self.spin_max_mb.setSuffix(" MiB")
        self._add_form_row(layout, "settings.max_mb", self.spin_max_mb)
        self.lbl_size_limit = QLabel()
        self.lbl_size_limit.setWordWrap(True)
        self.lbl_size_limit.setObjectName("studioMuted")
        layout.addRow(self.lbl_size_limit)
        self.spin_target_mb = QSpinBox()
        self.spin_target_mb.setRange(1, 3999)
        self.spin_target_mb.setSuffix(" MiB")
        self._add_form_row(layout, "settings.target_mb", self.spin_target_mb)
        self.spin_max_mb.valueChanged.connect(self._update_size_hint)
        self.spin_target_mb.valueChanged.connect(self._update_size_hint)
        self._update_size_hint()
        self.chk_split_oversize = IOSToggleSwitch()
        self._add_form_row(layout, "settings.oversized_videos", self.chk_split_oversize)

    def _update_size_hint(self, *_ignored) -> None:
        telegram_cap = TelegramMTProtoBot.MAX_VIDEO_BYTES // 1024**2
        cap = min(self.spin_max_mb.value(), telegram_cap)
        valid = self.spin_target_mb.value() < cap
        self.lbl_size_limit.setText(tr("settings.cap_note", cap=cap, telegram_cap=telegram_cap))
        set_tone(self.lbl_size_limit, None if valid else CORAL)

    def _setup_upload_tab(self) -> None:
        layout = self.tab_upload.form
        self.combo_upload_order = QComboBox()
        for mode in UPLOAD_ORDERS:
            self.combo_upload_order.addItem(tr(f"upload_order.{mode}"), mode)
        self._add_form_row(layout, "settings.upload_order", self.combo_upload_order)
        self.lbl_order_help = QLabel()
        self.lbl_order_help.setWordWrap(True)
        self.lbl_order_help.setObjectName("studioMuted")
        layout.addRow(self.lbl_order_help)
        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 16)
        self._add_form_row(layout, "settings.upload_workers", self.spin_workers)
        self.input_caption_template = QLineEdit()
        self._add_form_row(layout, "settings.caption_template", self.input_caption_template)
        self.chk_group_album = IOSToggleSwitch()
        self._add_form_row(layout, "settings.group_album_row", self.chk_group_album)
        self.spin_max_kbps = QSpinBox()
        self.spin_max_kbps.setRange(0, 1_000_000)
        self.spin_max_kbps.setSuffix(" KB/s")
        self._add_form_row(layout, "settings.max_upload_kbps", self.spin_max_kbps)
        self.chk_schedule_enabled = IOSToggleSwitch()
        self.chk_schedule_enabled.toggled.connect(self._update_schedule_inputs)
        self._add_form_row(layout, "settings.schedule_row", self.chk_schedule_enabled)
        sched_row = QHBoxLayout()
        sched_row.setSpacing(8)
        self.input_schedule_start = QLineEdit()
        self.input_schedule_start.setPlaceholderText("00:00")
        self.input_schedule_start.setMaxLength(5)
        self.lbl_schedule_to = QLabel()
        self.lbl_schedule_to.setObjectName("studioMuted")
        self.input_schedule_end = QLineEdit()
        self.input_schedule_end.setPlaceholderText("23:59")
        self.input_schedule_end.setMaxLength(5)
        sched_row.addWidget(self.input_schedule_start)
        sched_row.addWidget(self.lbl_schedule_to)
        sched_row.addWidget(self.input_schedule_end)
        self._add_form_row(layout, "settings.schedule_window_row", sched_row)
        self.spin_delay = QDoubleSpinBox()
        self.spin_delay.setRange(0.0, 30.0)
        self.spin_delay.setSingleStep(0.5)
        self.spin_delay.setSuffix(" s")
        self._add_form_row(layout, "settings.delay", self.spin_delay)
        self.spin_stable_secs = QDoubleSpinBox()
        self.spin_stable_secs.setRange(1.0, 300.0)
        self.spin_stable_secs.setSuffix(" s")
        self._add_form_row(layout, "settings.stable_secs", self.spin_stable_secs)
        self.spin_stable_checks = QSpinBox()
        self.spin_stable_checks.setRange(1, 10)
        self._add_form_row(layout, "settings.stable_checks", self.spin_stable_checks)
        self.spin_idle_secs = QDoubleSpinBox()
        self.spin_idle_secs.setRange(0.0, 300.0)
        self.spin_idle_secs.setSuffix(" s")
        self._add_form_row(layout, "settings.idle_secs", self.spin_idle_secs)

    def _setup_maintenance_tab(self) -> None:
        layout = self.tab_storage.form
        self.chk_notifications = IOSToggleSwitch()
        self._add_form_row(layout, "settings.notifications_row", self.chk_notifications)
        self.chk_autostart = IOSToggleSwitch()
        self._add_form_row(layout, "settings.autostart_row", self.chk_autostart)
        self.chk_start_minimized = IOSToggleSwitch()
        self._add_form_row(layout, "settings.start_minimized_row", self.chk_start_minimized)

    def retranslate_ui(self) -> None:
        """Refresh all dialog labels, buttons, placeholders, and combo labels for the active language."""
        self.setWindowTitle(tr("settings.window_title"))
        self.lbl_heading.setText(tr("settings.heading"))
        self.lbl_caption.setText(tr("settings.caption"))
        self.btn_back.setText(tr("settings.back_to_queue"))
        self.btn_discard.setText(tr("settings.discard"))
        self.btn_save.setText(tr("settings.save"))
        for widget, key in self._text_bindings:
            text = tr(key)
            widget.setText(text.upper() if widget.objectName() == "studioSectionHeader" else text)
        with QSignalBlocker(self.combo_theme):
            for idx in range(self.combo_theme.count()):
                key = self.combo_theme.itemData(idx)
                self.combo_theme.setItemText(idx, tr(f"theme.{key}"))
        with QSignalBlocker(self.combo_upload_order):
            for idx in range(self.combo_upload_order.count()):
                mode = self.combo_upload_order.itemData(idx)
                self.combo_upload_order.setItemText(idx, tr(f"upload_order.{mode}"))
        self.combo_upload_order.setAccessibleName(tr("main.upload_order.a11y"))
        self.btn_toggle_token.setText(
            tr("settings.hide") if self.input_bot_token.echoMode() == QLineEdit.Normal else tr("settings.show")
        )
        self.input_api_id.setPlaceholderText(tr("settings.api_id_placeholder"))
        self.input_api_hash.setPlaceholderText(tr("settings.api_hash_placeholder"))
        self.input_topic_id.setPlaceholderText(tr("settings.topic_id_placeholder"))
        self.table_folder_routes.setHorizontalHeaderLabels([
            tr("settings.route_col_folder"),
            tr("settings.route_col_chat"),
            tr("settings.route_col_topic"),
        ])
        self.btn_add_route.setText(tr("settings.add_route"))
        self.btn_remove_route.setText(tr("settings.remove_route"))
        self.btn_test_conn.setText(tr("settings.test_conn"))
        self.chk_proxy_enabled.setText(tr("settings.proxy_enabled_chk"))
        self.input_proxy_host.setPlaceholderText(tr("settings.proxy_host_placeholder"))
        self.input_proxy_user.setPlaceholderText(tr("settings.proxy_user_placeholder"))
        self.input_proxy_pass.setPlaceholderText(tr("settings.proxy_pass_placeholder"))
        self.btn_browse_folder.setText(tr("settings.add_folder"))
        self.btn_remove_folder.setText(tr("settings.remove_folder"))
        self.spin_workers.setToolTip(tr("settings.upload_workers_tip"))
        self.input_caption_template.setPlaceholderText(tr("settings.caption_template_placeholder"))
        self.input_caption_template.setToolTip(tr("settings.caption_template_tip"))
        self.chk_group_album.setText(tr("settings.group_album_chk"))
        self.spin_max_kbps.setSpecialValueText(tr("settings.max_upload_kbps_unlimited"))
        self.spin_max_kbps.setToolTip(tr("settings.max_upload_kbps_tip"))
        self.chk_schedule_enabled.setText(tr("settings.schedule_enabled_chk"))
        self.lbl_schedule_to.setText(tr("settings.schedule_to"))
        if self._folders_feedback_key:
            self.lbl_folders_feedback.setText(tr(self._folders_feedback_key))
        self.input_ignored_folders.setPlaceholderText(tr("settings.ignored_placeholder"))
        self.chk_split_oversize.setText(tr("settings.split_oversize"))
        self.chk_split_oversize.setToolTip(tr("settings.split_oversize_tip"))
        self.lbl_order_help.setText(tr("settings.order_help"))
        self.chk_notifications.setText(tr("settings.notifications_chk"))
        self.chk_autostart.setText(tr("settings.autostart_chk"))
        self.chk_start_minimized.setText(tr("settings.start_minimized_chk"))
        if self._conn_status_key:
            self.lbl_conn_result.setText(tr(self._conn_status_key))
        self._update_size_hint()

    def set_saved_theme(self, theme: str) -> None:
        self.cfg["theme"] = self._initial_cfg["theme"] = theme
        with QSignalBlocker(self.combo_theme):
            self.combo_theme.setCurrentIndex(self.combo_theme.findData(theme))

    def set_saved_language(self, language: str) -> None:
        self.cfg["language"] = self._initial_cfg["language"] = language
        with QSignalBlocker(self.combo_language):
            self.combo_language.setCurrentIndex(self.combo_language.findData(language))
        self.retranslate_ui()

    def _discard_changes(self) -> None:
        self.cfg = dict(self._initial_cfg)
        self._load_values()

    def _load_values(self) -> None:
        with QSignalBlocker(self.combo_theme):
            self.combo_theme.setCurrentIndex(self.combo_theme.findData(self.cfg["theme"]))
        with QSignalBlocker(self.combo_language):
            idx = self.combo_language.findData(self.cfg.get("language", DEFAULT_CONFIG["language"]))
            self.combo_language.setCurrentIndex(max(0, idx))
        self.input_bot_token.setText(str(self.cfg.get("bot_token", "")))
        self.input_chat_id.setText(str(self.cfg.get("chat_id", "")))
        self.input_api_id.setText(str(self.cfg.get("telegram_api_id", "")))
        self.input_api_hash.setText(str(self.cfg.get("telegram_api_hash", "")))
        self.input_session_name.setText(str(self.cfg.get("telegram_session_name", "telegram_uploader")))
        proxy_cfg = {**DEFAULT_PROXY, **(self.cfg.get("proxy") if isinstance(self.cfg.get("proxy"), dict) else {})}
        self.chk_proxy_enabled.setChecked(bool(proxy_cfg.get("enabled", False)))
        scheme_idx = self.combo_proxy_scheme.findData(str(proxy_cfg.get("scheme", "socks5")).strip().lower())
        self.combo_proxy_scheme.setCurrentIndex(max(0, scheme_idx))
        self.input_proxy_host.setText(str(proxy_cfg.get("host", "")))
        port_val = proxy_cfg.get("port", 1080)
        self.spin_proxy_port.setValue(int(port_val) if isinstance(port_val, int) and 1 <= port_val <= 65535 else 1080)
        self.input_proxy_user.setText(str(proxy_cfg.get("username", "")))
        self.input_proxy_pass.setText(str(proxy_cfg.get("password", "")))
        self._update_proxy_inputs()
        raw_topic = self.cfg.get("topic_id")
        self.input_topic_id.setText("" if raw_topic in (None, "") else str(raw_topic))
        self.table_folder_routes.setRowCount(0)
        routes = self.cfg.get("folder_routes")
        if isinstance(routes, dict):
            for folder_key, route in routes.items():
                if not isinstance(route, dict):
                    continue
                chat_val = "" if route.get("chat_id") in (None, "") else str(route.get("chat_id"))
                topic_val = "" if route.get("topic_id") in (None, "") else str(route.get("topic_id"))
                self.add_folder_route_row(str(folder_key), chat_val, topic_val)
        self._update_route_buttons()

        watch_folders = get_configured_watch_folders(self.cfg)
        self.list_watch_folders.clear()
        for folder in watch_folders:
            self.list_watch_folders.addItem(folder)
        self._set_folders_feedback(None)
        self._update_folder_buttons()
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
        order_index = self.combo_upload_order.findData(self.cfg["upload_order"])
        if order_index < 0:
            order_index = self.combo_upload_order.findData(DEFAULT_CONFIG["upload_order"])
        self.combo_upload_order.setCurrentIndex(order_index)
        workers_val = int(self.cfg.get("upload_workers", DEFAULT_CONFIG["upload_workers"]))
        self.spin_workers.setValue(max(1, min(16, workers_val)))
        self.input_caption_template.setText(str(self.cfg.get("caption_template", "")))
        self.chk_group_album.setChecked(bool(self.cfg.get("group_photos_as_album", False)))
        self.spin_max_kbps.setValue(max(0, int(self.cfg.get("max_upload_kbps", 0))))
        self.chk_schedule_enabled.setChecked(bool(self.cfg.get("schedule_enabled", False)))
        self.input_schedule_start.setText(str(self.cfg.get("schedule_start", DEFAULT_CONFIG["schedule_start"])))
        self.input_schedule_end.setText(str(self.cfg.get("schedule_end", DEFAULT_CONFIG["schedule_end"])))
        self._update_schedule_inputs()
        self.spin_delay.setValue(float(self.cfg.get("delay_between_uploads", 1.0)))
        self.spin_stable_secs.setValue(float(self.cfg.get("file_stable_seconds", 10.0)))
        self.spin_stable_checks.setValue(int(self.cfg.get("file_stable_checks", 3)))
        self.spin_idle_secs.setValue(float(self.cfg.get("folder_idle_seconds", 0.0)))
        self.chk_notifications.setChecked(bool(self.cfg.get("enable_notifications", True)))
        self.chk_autostart.setChecked(bool(self.cfg.get("autostart_on_boot", is_autostart_enabled())))
        self.chk_start_minimized.setChecked(bool(self.cfg.get("start_minimized", False)))

    def _update_proxy_inputs(self) -> None:
        enabled = self.chk_proxy_enabled.isChecked()
        for widget in (
            self.combo_proxy_scheme,
            self.input_proxy_host,
            self.spin_proxy_port,
            self.input_proxy_user,
            self.input_proxy_pass,
        ):
            widget.setEnabled(enabled)

    def _update_schedule_inputs(self) -> None:
        enabled = self.chk_schedule_enabled.isChecked()
        self.input_schedule_start.setEnabled(enabled)
        self.input_schedule_end.setEnabled(enabled)

    def _update_route_buttons(self) -> None:
        self.btn_remove_route.setEnabled(self.table_folder_routes.currentRow() >= 0)

    def add_folder_route_row(self, folder: str = "", chat_id: str = "", topic_id: str = "") -> int:
        row = self.table_folder_routes.rowCount()
        self.table_folder_routes.insertRow(row)
        self.table_folder_routes.setItem(row, 0, QTableWidgetItem(folder))
        self.table_folder_routes.setItem(row, 1, QTableWidgetItem(chat_id))
        self.table_folder_routes.setItem(row, 2, QTableWidgetItem(topic_id))
        return row

    def _on_add_route(self) -> None:
        row = self.add_folder_route_row()
        self.table_folder_routes.setCurrentCell(row, 0)
        self._update_route_buttons()

    def _on_remove_route(self) -> None:
        row = self.table_folder_routes.currentRow()
        if row >= 0:
            self.table_folder_routes.removeRow(row)
            self._update_route_buttons()

    def _collect_folder_routes(self) -> Dict[str, Dict[str, Any]]:
        routes: Dict[str, Dict[str, Any]] = {}
        for row in range(self.table_folder_routes.rowCount()):
            folder_item = self.table_folder_routes.item(row, 0)
            chat_item = self.table_folder_routes.item(row, 1)
            topic_item = self.table_folder_routes.item(row, 2)
            folder = folder_item.text().strip() if folder_item else ""
            if not folder:
                continue
            entry: Dict[str, Any] = {}
            chat_text = chat_item.text().strip() if chat_item else ""
            if chat_text:
                entry["chat_id"] = chat_text
            topic_text = topic_item.text().strip() if topic_item else ""
            if topic_text:
                try:
                    entry["topic_id"] = parse_topic_id(topic_text)
                except ValueError:
                    entry["topic_id"] = topic_text
            routes[folder] = entry
        return routes

    def _watch_folder_items(self) -> list[str]:
        return [
            self.list_watch_folders.item(i).text().strip()
            for i in range(self.list_watch_folders.count())
            if self.list_watch_folders.item(i).text().strip()
        ]

    def _normalized_folder(self, path: str) -> str:
        return os.path.normcase(os.path.abspath(os.path.join(self.profile_dir, path)))

    def _set_folders_feedback(self, key: Optional[str]) -> None:
        self._folders_feedback_key = key
        if key:
            self.lbl_folders_feedback.setText(tr(key))
            set_tone(self.lbl_folders_feedback, CORAL)
            self.lbl_folders_feedback.setVisible(True)
        else:
            self.lbl_folders_feedback.clear()
            self.lbl_folders_feedback.setVisible(False)

    def _update_folder_buttons(self) -> None:
        self.btn_remove_folder.setEnabled(self.list_watch_folders.currentRow() >= 0)

    def add_watch_folder(self, path: str, *, validate_exists: bool = True) -> bool:
        cleaned = path.strip()
        if not cleaned:
            self._set_folders_feedback("settings.folder_missing")
            return False
        resolved = os.path.abspath(os.path.join(self.profile_dir, cleaned))
        norm = os.path.normcase(resolved)
        existing_norms = {self._normalized_folder(item) for item in self._watch_folder_items()}
        if norm in existing_norms:
            self._set_folders_feedback("settings.folder_duplicate")
            return False
        if validate_exists and not os.path.isdir(resolved):
            self._set_folders_feedback("settings.folder_missing")
            return False
        self.list_watch_folders.addItem(cleaned)
        self._set_folders_feedback(None)
        self._update_folder_buttons()
        return True

    def _on_remove_folder(self) -> None:
        row = self.list_watch_folders.currentRow()
        if row >= 0:
            self.list_watch_folders.takeItem(row)
            self._set_folders_feedback(None)
            self._update_folder_buttons()

    def get_config_dict(self) -> Dict[str, Any]:
        """Collects current dialog values into a dictionary."""
        folders = self._watch_folder_items() or ["./monitorar"]
        topic_text = self.input_topic_id.text().strip()
        if not topic_text:
            topic_value: Any = None
        else:
            try:
                topic_value = parse_topic_id(topic_text)
            except ValueError:
                topic_value = topic_text
        return {
            **self.cfg,
            "bot_token": self.input_bot_token.text().strip(),
            "chat_id": self.input_chat_id.text().strip(),
            "topic_id": topic_value,
            "folder_routes": self._collect_folder_routes(),
            "telegram_api_id": self.input_api_id.text().strip(),
            "telegram_api_hash": self.input_api_hash.text().strip(),
            "telegram_session_name": self.input_session_name.text().strip() or "telegram_uploader",
            "proxy": {
                "enabled": self.chk_proxy_enabled.isChecked(),
                "scheme": self.combo_proxy_scheme.currentData() or "socks5",
                "host": self.input_proxy_host.text().strip(),
                "port": int(self.spin_proxy_port.value()),
                "username": self.input_proxy_user.text().strip(),
                "password": self.input_proxy_pass.text(),
            },
            "watch_folder": folders[0],
            "watch_folders": folders,
            "db_file": self.input_db_file.text().strip() or "sent_files.db",
            "ignored_folders": [f.strip() for f in self.input_ignored_folders.text().split(",") if f.strip()] or ["Screens"],
            "encoder": self.combo_encoder.currentText(),
            "max_file_size_mb": float(self.spin_max_mb.value()),
            "target_size_mb": float(self.spin_target_mb.value()),
            "split_oversize": self.chk_split_oversize.isChecked(),
            "upload_order": self.combo_upload_order.currentData(),
            "upload_workers": int(self.spin_workers.value()),
            "caption_template": self.input_caption_template.text().strip(),
            "group_photos_as_album": self.chk_group_album.isChecked(),
            "max_upload_kbps": int(self.spin_max_kbps.value()),
            "schedule_enabled": self.chk_schedule_enabled.isChecked(),
            "schedule_start": self.input_schedule_start.text().strip() or DEFAULT_CONFIG["schedule_start"],
            "schedule_end": self.input_schedule_end.text().strip() or DEFAULT_CONFIG["schedule_end"],
            "delay_between_uploads": float(self.spin_delay.value()),
            "file_stable_seconds": float(self.spin_stable_secs.value()),
            "file_stable_checks": int(self.spin_stable_checks.value()),
            "folder_idle_seconds": float(self.spin_idle_secs.value()),
            "enable_notifications": self.chk_notifications.isChecked(),
            "autostart_on_boot": self.chk_autostart.isChecked(),
            "start_minimized": self.chk_start_minimized.isChecked(),
            "language": self.combo_language.currentData() or DEFAULT_CONFIG["language"],
        }

    def _toggle_token_visibility(self) -> None:
        if self.input_bot_token.echoMode() == QLineEdit.Password:
            self.input_bot_token.setEchoMode(QLineEdit.Normal)
            self.btn_toggle_token.setText(tr("settings.hide"))
        else:
            self.input_bot_token.setEchoMode(QLineEdit.Password)
            self.btn_toggle_token.setText(tr("settings.show"))

    def _on_browse_folder(self) -> None:
        existing = self._watch_folder_items()
        paths = [os.path.abspath(os.path.join(self.profile_dir, path)) for path in existing]
        start_dir = paths[0] if paths and os.path.isdir(paths[0]) else self.profile_dir
        selected = QFileDialog.getExistingDirectory(
            self, tr("settings.browse_title"), start_dir,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontUseNativeDialog,
        )
        if selected:
            self.add_watch_folder(os.path.abspath(selected))

    def _on_test_connection(self) -> None:
        data = self.get_config_dict()
        errors = validate_config(data)
        if errors:
            self._conn_status_key = "settings.invalid_config"
            self.lbl_conn_result.setText(tr(self._conn_status_key))
            QMessageBox.warning(self, tr("settings.invalid_config_title"), "\n".join(errors))
            return

        self._conn_status_key = "settings.connecting"
        self.lbl_conn_result.setText(tr(self._conn_status_key))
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
                proxy=data.get("proxy"),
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
        self._conn_status_key = "settings.conn_success" if success else "settings.conn_failed"
        self.lbl_conn_result.setText(tr(self._conn_status_key))
        set_tone(self.lbl_conn_result, GREEN if success else CORAL)
        self.btn_test_conn.setEnabled(True)

    def _on_save(self) -> None:
        folder_items = self._watch_folder_items()
        if not folder_items:
            self._set_folders_feedback("settings.folder_empty")
            QMessageBox.warning(self, tr("settings.invalid_config_title"), tr("settings.folder_empty"))
            return
        seen_norms: set[str] = set()
        for folder in folder_items:
            resolved = os.path.abspath(os.path.join(self.profile_dir, folder))
            norm = os.path.normcase(resolved)
            if norm in seen_norms:
                self._set_folders_feedback("settings.folder_duplicate")
                QMessageBox.warning(self, tr("settings.invalid_config_title"), tr("settings.folder_duplicate"))
                return
            seen_norms.add(norm)
            if not os.path.isdir(resolved):
                self._set_folders_feedback("settings.folder_missing")
                QMessageBox.warning(self, tr("settings.invalid_config_title"), tr("settings.folder_missing"))
                return
        self._set_folders_feedback(None)
        values = self.get_config_dict()
        # Keep untouched values as loaded so a mode-only edit need not restart monitoring.
        cfg = self.cfg | {key: value for key, value in values.items() if value != self._loaded_values[key]}
        errors = validate_config(cfg)
        if errors:
            QMessageBox.warning(
                self,
                tr("settings.incomplete_title"),
                tr("settings.incomplete_body", items="\n".join(f"• {e}" for e in errors)),
            )
            return

        set_autostart(cfg.get("autostart_on_boot", False))
        self.config_saved.emit(cfg)
        self.accept()
