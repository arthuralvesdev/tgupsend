"""
Main application dashboard window for tgupsend.
Provides real-time upload telemetry, video compression progress, history, and live logs.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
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
    QStatusBar,
    QInputDialog,
    QMessageBox,
    QSystemTrayIcon,
)

from tgupsend.core.config import (
    get_watch_folders,
    load_config,
    redact_log_text,
    resolve_config_path,
    resolve_profile_paths,
    save_config,
)
from tgupsend.core.db import BULK_RETRY_STATES, QUEUE_PAGE_SIZE, QUEUE_STATES
from tgupsend.gui.health import HealthPanel
from tgupsend.gui.history import HistoryPanel
from tgupsend.gui.recovery import RecoveryPanel
from tgupsend.gui.worker import EngineWorker
from tgupsend.gui.settings_dialog import UPLOAD_ORDER_LABELS, SettingsDialog
from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon
from tgupsend.gui.studio import (
    AMBER, CORAL, GREEN, MUTED, OUTLINE, PRIMARY, ElidedLabel, IconLabel as _symbol, apply_theme,
    icon, set_tone, theme_color, ui_font,
)


_PAUSABLE = {"waiting", "retry"}
_CANCELLABLE = _PAUSABLE | {"paused"}
_RETRYABLE = {"retry", "recoverable_failure", "permanent_failure", "cancelled"}
_ACTIVE = {"validating", "compressing", "validating_compression", "ready", "transferring", "uploading"}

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


_STATE_LABELS = {
    "idle": "ocioso",
    "running": "em execução",
    "paused": "pausado",
    "stopped": "parado",
    "waiting": "aguardando",
    "validating": "validando",
    "compressing": "comprimindo",
    "validating_compression": "validando compressão",
    "ready": "pronto",
    "transferring": "transferindo",
    "uploading": "enviando",
    "sent": "enviado",
    "cancelled": "cancelado",
    "retry": "tentar novamente",
    "recoverable_failure": "falha recuperável",
    "permanent_failure": "falha permanente",
    "ambiguous": "incerto",
    "partial": "parcial",
    "failed": "falhou",
    "connected": "conectado",
    "disconnected": "desconectado",
    "connecting": "conectando",
    "reconnecting": "reconectando",
    "not connected": "desconectado",
    "watch_root": "monitorada",
    "scanning": "escaneando",
    "active": "ativo",
    "completed": "concluído",
}


def _status_text(state: str) -> str:
    return _STATE_LABELS.get(state, state.replace("_", " ")).capitalize()


def _job_status_text(job: dict) -> str:
    state = job["state"]
    encoding = job.get("encoding")
    if state == "waiting":
        return {"pending": "Aguardando encoding", "staged": "Encodado · aguardando envio"}.get(encoding, "Aguardando envio")
    if state == "validating":
        return "Verificando para encoding" if encoding == "pending" else "Preparando envio"
    if state == "compressing":
        return "Encodando"
    if state == "ready":
        return "Enviando"
    if state in {"retry", "recoverable_failure", "permanent_failure"}:
        stage = "Encoding" if encoding == "pending" else "Envio"
        return f"{stage}: {'nova tentativa' if state == 'retry' else 'erro'}"
    return _status_text(state)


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
        self._folder_cards: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        self._folder_columns = 2
        self._upload_path = ""
        self._compression_path = ""
        self._compression_encoder_text = ""
        self._compression_stats = ""
        self._readiness_path = ""

        self.setWindowTitle("tgupsend — Enviador de Mídia para o Telegram")
        self.resize(1220, 840)
        self.setMinimumSize(640, 500)

        self.worker = EngineWorker(self._runtime_cfg, parent=self)

        self.setWindowIcon(create_default_app_icon())
        self._init_ui()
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
        self._refresh_controls()
        self._refresh_history_table()
        self._refresh_queue_table()

    def _get_folder_info_text(self) -> str:
        folders = get_watch_folders(self._runtime_cfg)
        if len(folders) == 1:
            return f"Pasta: {folders[0]}"
        return f"Pastas ({len(folders)}): {', '.join(os.path.basename(f) or f for f in folders)}"

    def _init_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("studioCanvas")
        self.setCentralWidget(central)
        shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self._header = QFrame()
        self._header.setObjectName("studioHeader")
        self._header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._header)
        self._header_layout.setContentsMargins(20, 12, 20, 12)
        self._header_layout.setSpacing(8)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)
        mark = _symbol("send", size=20)
        mark.setFixedSize(32, 32)
        mark.setObjectName("studioMark")
        brand_row.addWidget(mark)
        brand = QVBoxLayout()
        brand.setSpacing(1)
        brand.addWidget(_label("tgupsend", "studioBrand"))
        brand.addWidget(_label("Enviador de Mídia para o Telegram", "studioMuted"))
        brand_row.addLayout(brand)
        line = QFrame()
        line.setObjectName("studioDivider")
        line.setFixedSize(1, 24)
        brand_row.addWidget(line)
        self.lbl_status_badge = _label("● OCIOSO", "studioStatus")
        self.lbl_status_badge.setFont(ui_font(11))
        brand_row.addWidget(self.lbl_status_badge)
        brand_row.addWidget(_symbol("folder", OUTLINE, 16))
        self.lbl_folder_info = ElidedLabel(self._get_folder_info_text())
        self.lbl_folder_info.setFont(ui_font(11))
        self.lbl_folder_info.setMinimumWidth(105)
        brand_row.addWidget(self.lbl_folder_info, 1)
        self._header_layout.addLayout(brand_row)

        controls = QHBoxLayout()
        self.btn_start = self._button("Iniciar", self._on_start_clicked, QStyle.SP_MediaPlay, primary=True)
        self.btn_pause = self._button("Pausar", self._on_pause_clicked, QStyle.SP_MediaPause)
        self.btn_stop = self._button("Parar", self._on_stop_clicked, QStyle.SP_MediaStop, danger=True)
        self.btn_settings = self._button("Configurações", self._on_settings_clicked)
        self.btn_settings.setIcon(icon("settings", MUTED))
        for button in (self.btn_start, self.btn_pause, self.btn_stop, self.btn_settings):
            controls.addWidget(button)
        self._header_layout.addLayout(controls)
        shell.addWidget(self._header)

        workspace = QWidget()
        root = QVBoxLayout(workspace)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(16)
        self._pipeline_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._pipeline_layout.setSpacing(16)
        (self.box_upload, self.lbl_upload_file, self.bar_upload, self.lbl_upload_stats,
         self.lbl_upload_metric, self.lbl_upload_context) = self._telemetry_card("Envio Ativo", "upload", PRIMARY, "Nenhum envio ativo")
        (self.box_compression, self.lbl_comp_file, self.bar_compression, self.lbl_comp_stats,
         self.lbl_comp_metric, self.lbl_comp_context) = self._telemetry_card("Compressão de Vídeo (FFmpeg)", "movie", GREEN, "Nenhuma compressão ativa")
        self.bar_compression.setObjectName("studioEncodeProgress")
        self._pipeline_layout.addWidget(self.box_upload, 1)
        self._pipeline_layout.addWidget(self.box_compression, 1)
        root.addLayout(self._pipeline_layout)

        readiness = QFrame()
        readiness.setObjectName("studioCard")
        strip = QHBoxLayout(readiness)
        strip.setContentsMargins(12, 8, 12, 8)
        strip.addWidget(_symbol("check", GREEN))
        self.lbl_readiness = ElidedLabel("Prontidão dos arquivos: ocioso")
        strip.addWidget(self.lbl_readiness, 1)
        self.lbl_queue_total = _label("0 itens na fila", "studioMuted")
        self.lbl_queue_total.setFont(ui_font(11))
        strip.addWidget(self.lbl_queue_total)
        root.addWidget(readiness)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        root.addWidget(self.tabs, 1)
        self._init_queue_tab()
        self._init_folders_tab()

        tab_logs = QWidget()
        logs = QVBoxLayout(tab_logs)
        logs.setContentsMargins(0, 12, 0, 0)
        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(1000)
        self.log_viewer.setFont(ui_font(11))
        logs.addWidget(self.log_viewer)
        logs.addWidget(self._button("Limpar Logs", self.log_viewer.clear), alignment=Qt.AlignLeft)
        self.tabs.addTab(tab_logs, icon("logs", MUTED), "Logs ao Vivo")

        self.history_panel = HistoryPanel()
        self.btn_refresh_hist = self.history_panel.refresh_button
        self.btn_clear_hist = self.history_panel.clear_button
        self.history_panel.refresh_requested.connect(self._refresh_history_table)
        self.history_panel.clear_requested.connect(self._on_clear_history_clicked)
        self.history_panel.page_requested.connect(self._history_page_requested)
        self.tabs.addTab(self.history_panel, icon("history", MUTED), "Histórico de Envios")
        self.health_panel = HealthPanel()
        self.health_panel.request_refresh.connect(self._refresh_health)
        self.tabs.addTab(self.health_panel, icon("info", MUTED), "Saúde")
        self.recovery_panel = RecoveryPanel(self.worker)
        self.tabs.addTab(self.recovery_panel, icon("info", AMBER), "Central de Erros")

        body = QScrollArea()
        body.setWidgetResizable(True)
        body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.setWidget(workspace)
        shell.addWidget(body, 1)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.setSizeGripEnabled(False)
        self.lbl_connection = _label("● Telegram: desconectado")
        self.status_bar.addWidget(self.lbl_connection)
        self.lbl_upload_order = _label("")
        self._refresh_upload_order()
        self.status_bar.addWidget(self.lbl_upload_order)
        self.lbl_sb_sent_count = _label("0 arquivos enviados")
        self.lbl_sb_sent_count.setFont(ui_font(11))
        self.status_bar.addPermanentWidget(self.lbl_sb_sent_count)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_pipeline_layout"):
            self._pipeline_layout.setDirection(QBoxLayout.TopToBottom if self.width() < 900 else QBoxLayout.LeftToRight)
            compact = self.width() < 830
            self._header_layout.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
            self._header.setMinimumHeight(self._header_layout.sizeHint().height())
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
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(_symbol(symbol, accent, 20))
        header.addWidget(_label(title, "studioTitle"))
        header.addStretch()
        percentage = _label("0%")
        percentage.setFont(ui_font())
        set_tone(percentage, accent)
        header.addWidget(percentage)
        layout.addLayout(header)
        detail = QHBoxLayout()
        name = ElidedLabel(empty)
        name.setFont(ui_font())
        metric = _label("", "studioMuted")
        metric.setFont(ui_font(11))
        detail.addWidget(name, 1)
        detail.addWidget(metric)
        layout.addLayout(detail)
        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.setValue(0)
        progress.setTextVisible(False)
        progress.setAccessibleName(title)
        progress.valueChanged.connect(lambda value: percentage.setText(f"{value}%"))
        layout.addWidget(progress)
        bottom = QHBoxLayout()
        context = _label("", "studioMuted")
        stats = ElidedLabel("Ocioso")
        stats.setFont(ui_font(11))
        stats.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bottom.addWidget(context)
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
        table.verticalHeader().setDefaultSectionSize(max(41, table.fontMetrics().height() + 12))
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _init_queue_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        filters = QHBoxLayout()
        self.queue_search = QLineEdit()
        self.queue_search.setPlaceholderText("Buscar nome do arquivo")
        self.queue_search.setAccessibleName("Buscar fila por nome do arquivo")
        self.queue_folder = QLineEdit()
        self.queue_folder.setPlaceholderText("Filtrar por pasta")
        self.queue_folder.setAccessibleName("Filtrar fila por pasta")
        self.queue_state = QComboBox()
        self.queue_state.setAccessibleName("Filtrar fila por estado")
        self.queue_state.addItem("Em aberto", "")
        for state in QUEUE_STATES:
            self.queue_state.addItem(_status_text(state), state)
        filters.addWidget(self.queue_search, 1)
        filters.addWidget(self.queue_folder, 1)
        filters.addWidget(self.queue_state)
        layout.addLayout(filters)
        self.queue_search.textChanged.connect(self._queue_filter_changed)
        self.queue_folder.textChanged.connect(self._queue_filter_changed)
        self.queue_state.currentIndexChanged.connect(self._queue_filter_changed)
        self.lbl_queue_counts = ElidedLabel("Lendo fila salva…")
        self.lbl_queue_counts.setObjectName("studioMuted")
        self.lbl_encoding_queue = _label("Fila de encoding: 0 pendentes", "studioMuted")
        self.lbl_upload_queue = _label("Fila de envio: 0 pendentes", "studioMuted")
        layout.addWidget(self.lbl_encoding_queue)
        layout.addWidget(self.lbl_upload_queue)
        self.table_jobs = self._table(["ARQUIVO", "ESTADO", "TENTATIVAS", "TAMANHO", "PRÓXIMA TENTATIVA"])
        self.table_jobs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table_jobs.setMinimumHeight(166)
        self.table_jobs.setWordWrap(False)
        self._job_video_icon = icon("movie", PRIMARY)
        header = self.table_jobs.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(86)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table_jobs.setItemDelegateForColumn(1, _StateBadge(self.table_jobs))
        for column in (2, 3, 4):
            self.table_jobs.horizontalHeaderItem(column).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table_jobs.setColumnWidth(1, 205)
        self.table_jobs.setColumnWidth(2, 100)
        self.table_jobs.setColumnWidth(3, 112)
        self.table_jobs.setColumnWidth(4, 171)
        self.table_jobs.itemSelectionChanged.connect(self._refresh_job_selection)
        layout.addWidget(self.table_jobs, 1)
        layout.addWidget(self.lbl_queue_counts)
        paging = QHBoxLayout()
        self.btn_queue_previous = self._button("Anterior", lambda: self._turn_queue_page(-1))
        self.btn_queue_next = self._button("Próxima", lambda: self._turn_queue_page(1))
        self.btn_queue_previous.setEnabled(False)
        self.btn_queue_next.setEnabled(False)
        self.lbl_queue_page = _label("Lendo fila salva…", "studioMuted")
        self.btn_batch_retry = self._button("Tentar Selecionados", self._retry_selected_jobs)
        self.btn_batch_retry.setToolTip("Tenta novamente apenas falhas elegíveis com o arquivo original presente. Nunca reenvia entregas incertas.")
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
        heading.addWidget(_label("Detalhes do Item", "studioTitle"))
        heading.addStretch()
        panel.addLayout(heading)
        self.lbl_job_name = ElidedLabel("Nenhum item selecionado")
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
        source.addWidget(_label("CAMINHO DE ORIGEM / ATIVIDADE", "studioLabel"))

        self.job_details = QPlainTextEdit()
        self.job_details.setObjectName("studioJobActivity")
        self.job_details.setFont(ui_font(11))
        self.job_details.setReadOnly(True)
        self.job_details.setFixedHeight(max(48, 2 * self.job_details.fontMetrics().lineSpacing() + 8))
        source.addWidget(self.job_details)
        details.addLayout(source, 1)
        state = QVBoxLayout()
        state.setSpacing(3)
        state.addWidget(_label("ESTADO ATUAL", "studioLabel"))
        self.lbl_job_state = _label("—")
        self.lbl_job_state.setFont(ui_font(11))
        state.addWidget(self.lbl_job_state)
        state.addStretch()
        details.addLayout(state)
        panel.addWidget(inset)

        actions = QHBoxLayout()
        self.btn_job_pause = self._button("Pausar Item", self._toggle_job_pause, QStyle.SP_MediaPause)
        self.btn_job_cancel = self._button("Cancelar Item", lambda: self._submit_job_control("cancel"), danger=True)
        self.btn_job_retry = self._button("Tentar Novamente", lambda: self._submit_job_control("retry"), QStyle.SP_BrowserReload)
        for button in (self.btn_job_pause, self.btn_job_cancel, self.btn_job_retry):
            actions.addWidget(button)
        actions.addStretch()
        self.btn_job_reconcile = self._button("Verificar Entrega…", self._diagnose_delivery)
        self.btn_job_reconcile.setIcon(icon("info"))
        self.btn_job_reconcile.setToolTip("Verifica no Telegram uma entrega incerta sem reenviar.")
        actions.addWidget(self.btn_job_reconcile)
        panel.addLayout(actions)
        layout.addWidget(inspector)
        self.tabs.addTab(tab, icon("queue", PRIMARY), "Fila")

    def _init_folders_tab(self) -> None:
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content = QWidget()
        self._folder_grid = QGridLayout(content)
        self._folder_grid.setContentsMargins(0, 12, 0, 0)
        self._folder_grid.setSpacing(12)
        self._folder_grid.setAlignment(Qt.AlignTop)
        tab.setWidget(content)
        self.tabs.addTab(tab, icon("folder", MUTED), "Pastas")

    def _arrange_folders(self) -> None:
        columns = 1 if self.width() < 900 else 2
        if columns != self._folder_columns:
            self._folder_columns = columns
            for index, (card, _, _) in enumerate(self._folder_cards.values()):
                self._folder_grid.addWidget(card, *divmod(index, columns))

    def _connect_signals(self) -> None:
        sig = self.worker.signals
        sig.status_changed.connect(self._on_status_changed)
        sig.job_changed.connect(self._on_job_changed)
        sig.folder_status.connect(self._on_folder_status)
        sig.queue_status.connect(self._on_queue_status)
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

    def _refresh_upload_order(self) -> None:
        mode = UPLOAD_ORDER_LABELS.get(self.cfg["upload_order"], UPLOAD_ORDER_LABELS["random"])
        self.lbl_upload_order.setText(f"Ordem de envio: {mode}")

    def _on_settings_clicked(self) -> None:
        if not self.btn_settings.isEnabled():
            return
        dialog = SettingsDialog(self.cfg, parent=self, profile_dir=os.path.dirname(self.config_path),
                                upload_order_locked=self._running)
        dialog.config_saved.connect(self._on_config_updated)
        dialog.theme_changed.connect(lambda theme: dialog.set_saved_theme(self._save_theme(theme)))
        dialog.exec()
        dialog.deleteLater()

    def _save_theme(self, theme: str) -> str:
        if theme != self.cfg["theme"]:
            cfg = self.cfg | {"theme": theme}
            try:
                save_config(cfg, self.config_path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Tema não salvo", redact_log_text(str(exc)))
            else:
                self.cfg = cfg
                self._runtime_cfg["theme"] = theme
                apply_theme(QApplication.instance(), theme)
        return self.cfg["theme"]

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
            QMessageBox.warning(self, "Configurações não salvas", redact_log_text(str(exc)))
            return
        self.cfg = new_cfg
        self._runtime_cfg = runtime_cfg
        self.lbl_folder_info.setText(self._get_folder_info_text())
        self._refresh_upload_order()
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
            self.lbl_readiness.setText("Prontidão dos arquivos: ocioso")
            if command == "start":
                self.status_bar.showMessage("Não foi possível iniciar o monitoramento. Veja os Logs ao Vivo.", 7000)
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
                self._set_connection("not connected")
            self._refresh_controls()

    def _set_connection(self, status: str, detail: str = "") -> None:
        self._connection = status
        self.lbl_connection.setText(f"● Telegram: {_status_text(status).lower()}")
        set_tone(self.lbl_connection, _tone(status))
        self.lbl_connection.setToolTip(detail)

    def _refresh_controls(self) -> None:
        available = not self._closing and not self._engine_command
        text = {
            "start": "Iniciando",
            "pause": "Pausando",
            "resume": "Retomando",
            "stop": "Parando",
            "reload": "Aplicando configurações",
        }.get(self._engine_command, "Monitorando" if self._engine_status == "running" else _status_text(self._engine_status))
        if self._closing:
            text = "Encerrando"
        color = AMBER if self._closing or self._engine_command else _tone(self._engine_status)
        self.lbl_status_badge.setText(f"● {text.upper()}")
        set_tone(self.lbl_status_badge, color)
        self.btn_start.setEnabled(available and not self._running)
        self.btn_pause.setEnabled(available and self._running)
        self.btn_pause.setText("Retomar" if self._paused else "Pausar")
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
        self._queue_offset = 0
        self._queue_token += 1
        self._schedule_queue_refresh()
        self._jobs.clear()
        self._job_rows.clear()
        self._job_by_path.clear()
        self._job_activity.clear()
        self._pending_job_controls.clear()
        self.table_jobs.setRowCount(0)
        self._on_queue_status({})
        self.lbl_queue_counts.setText("Aguardando leitura da fila.")
        self._reset_folders()
        self._set_connection("not connected")
        self._upload_path = self._compression_path = self._readiness_path = ""
        self.lbl_upload_file.setText("Nenhum envio ativo")
        self.lbl_upload_stats.setText("Ocioso")
        self.bar_upload.setValue(0)
        self.lbl_comp_file.setText("Nenhuma compressão ativa")
        self.lbl_comp_stats.setText("Ocioso")
        self.bar_compression.setValue(0)
        for label in (self.lbl_upload_metric, self.lbl_upload_context, self.lbl_comp_metric, self.lbl_comp_context):
            label.clear()
        self.lbl_readiness.setText("Prontidão dos arquivos: ocioso")
        self._refresh_job_selection()

    def _reset_folders(self) -> None:
        for card, _, _ in self._folder_cards.values():
            self._folder_grid.removeWidget(card)
            card.deleteLater()
        self._folder_cards.clear()
        self.tabs.setTabText(1, "Pastas")
        for folder in get_watch_folders(self._runtime_cfg):
            self._on_folder_status({"folder": folder, "status": "watch_root"})

    @Slot(dict)
    def _on_folder_status(self, payload: dict) -> None:
        path = payload.get("folder")
        if not path:
            return
        key = os.path.normcase(path)
        if key not in self._folder_cards:
            card = QFrame()
            card.setObjectName("studioCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(16, 14, 16, 14)
            heading = QHBoxLayout()
            heading.addWidget(_symbol("folder"))
            name = ElidedLabel(os.path.basename(os.path.normpath(path)) or path)
            name.setObjectName("studioTitle")
            heading.addWidget(name, 1)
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
            self._folder_grid.addWidget(card, *divmod(len(self._folder_cards), self._folder_columns))
            self._folder_cards[key] = card, status_label, counts_label
            self.tabs.setTabText(1, f"Pastas · {len(self._folder_cards)}")
        _, status_label, counts_label = self._folder_cards[key]
        state = payload.get("status") or ""
        status_label.setText(_status_text(state))
        set_tone(status_label, _tone(state))
        counts_label.setText(_counts_text(payload.get("counts") or {}) or "Nenhum item na fila")

    @Slot(dict)
    def _on_queue_status(self, payload: dict) -> None:
        counts = payload.get("counts", {})
        self.lbl_encoding_queue.setText(f"Fila de encoding: {payload.get('encoding_pending', 0)} pendentes")
        self.lbl_upload_queue.setText(f"Fila de envio: {payload.get('upload_pending', 0)} pendentes")
        pending = sum(count for state, count in counts.items() if state not in {"sent", "cancelled"})
        self.lbl_queue_counts.setText(_counts_text(counts) or "A fila está vazia.")
        self.lbl_queue_total.setText(f"{pending} {'item' if pending == 1 else 'itens'} na fila")
        self.tabs.setTabText(0, f"Fila · {pending}" if pending else "Fila")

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
                self.lbl_readiness.setText("Prontidão dos arquivos: ocioso")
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
        for column, value in enumerate(
            (_job_status_text(job), str(job.get("attempts", 0)), _size_text(job.get("size_bytes")),
             _retry_time(job.get("next_attempt"))), 1
        ):
            cell = self.table_jobs.item(row, column)
            if cell is None:
                cell = QTableWidgetItem(value)
                cell.setFont(ui_font(11))
                if column >= 2:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table_jobs.setItem(row, column, cell)
            elif cell.text() != value:
                cell.setText(value)
            if column == 1:
                cell.setData(Qt.UserRole, state)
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
                self._on_queue_status(snapshot)
                lo = self._queue_offset + 1 if records else 0
                hi = self._queue_offset + len(records)
                self.lbl_queue_page.setText(f"{lo}–{hi} de {total}")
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
        if QMessageBox.question(self, "Tentar novamente os selecionados",
                                f"Reenfileirar até {len(ids)} falhas selecionadas? Arquivos ausentes, alterados ou incertos serão ignorados."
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
        self.status_bar.showMessage(error or f"Reenfileirados {applied} de {requested} itens selecionados.", 8000)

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
        self.btn_job_pause.setText("Retomar Item" if state == "paused" else "Pausar Item")
        encoding = job and job.get("encoding") == "pending" and state in {
            "validating", "compressing", "validating_compression",
        }
        self.btn_job_cancel.setEnabled(available and (state in _CANCELLABLE or bool(encoding)))
        self.btn_job_retry.setEnabled(available and state in _RETRYABLE)
        self.btn_job_reconcile.setEnabled(available and state == "ambiguous")
        if job:
            self.lbl_job_name.setText(job.get("filename") or os.path.basename(job["path"]))
            target = self.cfg.get("chat_id")
            self.lbl_job_target.setText(f"Destino: {target}" if target else "Nenhum destino do Telegram configurado")
            self.lbl_job_state.setText(_job_status_text(job))
            set_tone(self.lbl_job_state, _tone(state))
            details = [job["path"]]
            if error := job.get("error"):
                details.append(redact_log_text(error))
            if activity := self._job_activity.get(job["id"]):
                details.append(activity)
            if state == "ambiguous":
                details.append("O Telegram pode ter aceitado este envio. Verifique a entrega sem reenviar.")
            text = "\n".join(details)
        else:
            self.lbl_job_name.setText("Nenhum item selecionado")
            self.lbl_job_target.setText("")
            self.lbl_job_state.setText("—")
            set_tone(self.lbl_job_state, None)
            text = "Selecione um item para ver os detalhes."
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
            "Verificar Entrega",
            "ID da mensagem no Telegram (opcional; deixe vazio para verificação automática):",
        )
        if not accepted:
            return
        value = value.strip()
        message_id = None
        if value:
            if not (len(value) <= 10 and value.isascii() and value.isdecimal() and 0 < int(value) <= 2**31 - 1):
                QMessageBox.warning(self, "ID de Mensagem Inválido", "Informe um ID de mensagem positivo do Telegram.")
                return
            message_id = int(value)
        if (selected := self._selected_job()) and selected["id"] == job["id"]:
            self._submit_job_control("reconcile", message_id)

    def _submit_job_control(self, action: str, message_id: Optional[int] = None) -> None:
        button = {
            "pause": self.btn_job_pause, "resume": self.btn_job_pause,
            "cancel": self.btn_job_cancel, "retry": self.btn_job_retry, "reconcile": self.btn_job_reconcile,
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
        self._refresh_job_selection()
        if not applied:
            self.status_bar.showMessage("Não foi possível aplicar a ação. Verifique o estado atual ou os Logs ao Vivo.", 6500)
        elif action == "reconcile":
            self.status_bar.showMessage("Verificação de entrega solicitada; nada foi reenviado.", 6500)

    @Slot(str, str, int, float)
    def _on_file_checking(self, path: str, filename: str, attempt: int, size_mb: float) -> None:
        self._readiness_path = path
        details = f"Verificando {filename} (tentativa {attempt}"
        details += f", {size_mb:.1f} MB)" if size_mb else ")"
        self.lbl_readiness.setText(f"Prontidão dos arquivos: {details}")
        self._set_job_activity(path, details)

    @Slot(str, str)
    def _on_file_stable(self, path: str, filename: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(f"Prontidão dos arquivos: {filename} está estável")
        self._set_job_activity(path, "Arquivo de origem estável")

    @Slot(str, str, str)
    def _on_file_skipped(self, path: str, filename: str, reason: str) -> None:
        if path == self._readiness_path:
            self.lbl_readiness.setText(f"Prontidão dos arquivos: {filename} ignorado ({reason})")

    @Slot(str, str, str, object)
    def _on_upload_started(self, path: str, filename: str, ftype: str, size: int) -> None:
        self._upload_path = path
        self.lbl_upload_file.setText(filename)
        self.lbl_upload_context.setText("Preparando transferência")
        self.lbl_upload_metric.setText(f"{_size_text(0)} / {_size_text(size)}")
        self.bar_upload.setValue(0)
        text = f"Iniciando envio ({ftype})"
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
            self.bar_upload.setValue(pct)
            self.lbl_upload_metric.setText(transfer)
            self.lbl_upload_context.setText("Transferindo")
            self.lbl_upload_stats.setText(text)
        self._set_job_activity(path, f"Transferência: {pct}% · {transfer} · {text}")

    @Slot(str, str, object)
    def _on_upload_finished(self, path: str, filename: str, size: int) -> None:
        if path == self._upload_path:
            self.bar_upload.setValue(100)
            self.lbl_upload_metric.setText(_size_text(size))
            self.lbl_upload_context.setText("Confirmado pelo Telegram")
            self.lbl_upload_stats.setText("Concluído")
        if not self._history_timer.isActive():
            self._history_timer.start()
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Envio Concluído", f"{filename} enviado com sucesso.")

    @Slot(str, str)
    def _on_upload_failed(self, path: str, filename: str) -> None:
        if path == self._upload_path:
            self.lbl_upload_context.setText("Requer atenção")
            self.lbl_upload_stats.setText("Envio não confirmado; veja a Fila")
        if self.tray is not None and self.tray.isVisible():
            self.tray.notify("Envio Não Confirmado", filename, QSystemTrayIcon.Warning)

    @Slot(str, str, float, float)
    def _on_compression_started(self, path: str, filename: str, size_mb: float, target_mb: float) -> None:
        self._compression_path = path
        self._compression_encoder_text = str(self.cfg.get("encoder", "auto"))
        self.lbl_comp_file.setText(filename)
        self.lbl_comp_metric.setText(f"{size_mb:.0f} → {target_mb:.0f} MiB")
        self.lbl_comp_context.setText("Encodando")
        self.bar_compression.setValue(0)
        self._set_compression_stats("Comprimindo")

    @Slot(str, str)
    def _on_compression_encoder(self, path: str, encoder: str) -> None:
        if path == self._compression_path and encoder != self._compression_encoder_text:
            self._compression_encoder_text = encoder
            self._set_compression_stats(self._compression_stats)

    def _set_compression_stats(self, text: str) -> None:
        self._compression_stats = text
        text = f"{text} · Codificador: {self._compression_encoder_text}"
        self.lbl_comp_stats.setText(text)
        self._set_job_activity(self._compression_path, f"Compressão: {self.bar_compression.value()}% · {text}")

    @Slot(str, str, int, str, str, str)
    def _on_compression_progress(
        self, path: str, filename: str, pct: int, speed: str, eta: str, bar: str
    ) -> None:
        if path == self._compression_path:
            self.bar_compression.setValue(pct)
            self._set_compression_stats(f"{speed.removesuffix('x')}x {eta}".strip() if speed else eta or "Comprimindo")

    @Slot(str, str, str, float)
    def _on_compression_finished(self, path: str, filename: str, comp_path: str, final_mb: float) -> None:
        if path == self._compression_path:
            self.bar_compression.setValue(100)
            self.lbl_comp_context.setText("Encoding concluído")
            self._set_compression_stats(f"Concluído: {final_mb:.1f} MB")

    @Slot(int)
    def _on_flood_wait(self, seconds: int) -> None:
        self.status_bar.showMessage(f"O Telegram solicitou espera de {seconds}s.", 5000)

    @Slot(str)
    def _on_scan_started(self, path: str) -> None:
        self._append_log(f"Escaneamento iniciado em {path}")

    @Slot(int, int, int)
    def _on_scan_finished(self, total: int, skipped: int, pending: int) -> None:
        self._append_log(f"Escaneamento concluído: {total} no total, {skipped} já enviados, {pending} pendentes.")

    @Slot(str, str, int, int)
    def _on_folder_started(self, path: str, name: str, pending: int, sent: int) -> None:
        self._append_log(f"Pasta iniciada: {name} ({pending} pendentes)")

    @Slot(str, str)
    def _on_folder_finished(self, path: str, name: str) -> None:
        self._append_log(f"Pasta concluída: {name}")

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

    def _workspace_changed(self, _index: int) -> None:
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
                self.lbl_sb_sent_count.setText(f"{count} {'arquivo enviado' if count == 1 else 'arquivos enviados'}")
        if self._history_dirty and not self._closing:
            self._history_dirty = False
            self._history_timer.start()
        self._refresh_controls()

    def _on_clear_history_clicked(self) -> None:
        reply = QMessageBox.question(
            self, "Limpar Histórico de Envios",
            "Limpar a lista do histórico de envios? Entradas antigas sem recibo registrado podem se tornar "
            "elegíveis para envio novamente. Entregas confirmadas da fila não serão reenviadas.",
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
                "tgupsend em Execução em Segundo Plano",
                "Abra ou encerre o aplicativo pela bandeja do sistema.",
            )
            return
        if not self._closing:
            self._closing = True
            self._history_timer.stop()
            self._queue_timer.stop()
            self._health_timer.stop()
            if self.tray is not None:
                self.tray.hide()
            self._refresh_controls()
            self.worker.shutdown()
