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
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QPushButton,
    QFileDialog,
    QLabel,
    QMessageBox,
    QCheckBox,
)
from telethon.sessions import MemorySession

from tgupsend.core.config import DEFAULT_CONFIG, THEMES, get_configured_watch_folders, register_log_secrets, validate_config
from tgupsend.core.client import TelegramMTProtoBot
from tgupsend.core.autostart import set_autostart, is_autostart_enabled
from tgupsend.gui.studio import CORAL, GREEN, PRIMARY, IconLabel, set_tone, ui_font

UPLOAD_ORDER_LABELS = {"folder": "Sequencial por pasta", "random": "Aleatória"}
THEME_LABELS = {"light": "Claro", "dark": "Escuro", "dark_oled": "Escuro OLED"}


class SettingsDialog(QDialog):
    """Configuration management dialog with connection test capability."""

    config_saved = Signal(dict)
    theme_changed = Signal(str)
    _connection_test_finished = Signal(bool)

    def __init__(
        self,
        current_config: Dict[str, Any],
        parent: Optional[QWidget] = None,
        *,
        profile_dir: Optional[str] = None,
        upload_order_locked: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle("tgupsend — Configurações")
        self.resize(1060, 760)
        self.setMinimumSize(540, 480)
        self.profile_dir = profile_dir if profile_dir is not None else os.getcwd()

        self.cfg = dict(DEFAULT_CONFIG)
        if "watch_folder" in current_config and "watch_folders" not in current_config:
            self.cfg.pop("watch_folders", None)
        self.cfg.update(current_config)

        self._initial_cfg = dict(self.cfg)
        self._init_ui()
        self._load_values()
        if upload_order_locked:
            self.combo_upload_order.setEnabled(False)
            self.combo_upload_order.setToolTip("Pare o monitoramento antes de alterar a ordem de envio.")
        self._connection_test_finished.connect(self._on_connection_test_finished)
        self.combo_theme.currentIndexChanged.connect(lambda: self.theme_changed.emit(self.combo_theme.currentData()))

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 16, 20, 12)
        main_layout.setSpacing(14)

        title_column = QVBoxLayout()
        title_column.setSpacing(2)
        heading = QLabel("Configurações")
        heading.setObjectName("studioHeading")
        caption = QLabel("Configure o Telegram MTProto, FFmpeg e as regras de envio.")
        caption.setObjectName("studioMuted")
        caption.setWordWrap(True)
        title_column.addWidget(heading)
        title_column.addWidget(caption)
        self._page_header = QBoxLayout(QBoxLayout.LeftToRight)
        self._page_header.addLayout(title_column, 1)
        header = QHBoxLayout()
        self.btn_back = QPushButton("←  Voltar para a Fila")
        self.btn_back.clicked.connect(self.reject)
        header.addWidget(self.btn_back)
        header.addStretch()
        self.btn_discard = QPushButton("Descartar")
        self.btn_discard.clicked.connect(self._discard_changes)
        header.addWidget(self.btn_discard)
        self.btn_save = QPushButton("Salvar Configurações")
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
        appearance = self._make_card("Aparência", "As alterações de tema são aplicadas na hora e salvas neste perfil.", "settings")
        self.combo_theme = QComboBox()
        for key, label in THEMES.items():
            self.combo_theme.addItem(THEME_LABELS.get(key, label), key)
        appearance.form.addRow("Tema:", self.combo_theme)
        cards.addWidget(appearance)


        self.tab_telegram = self._make_card("Sessão Telegram MTProto", "Credenciais do bot e destino padrão de envio.", "send")
        self._setup_telegram_tab()
        cards.addWidget(self.tab_telegram)

        self._policy_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self._policy_layout.setSpacing(14)
        self.tab_performance = self._make_card("Compressão de Vídeo (FFmpeg)", "Regras de transcodificação aplicadas antes do envio.", "movie", GREEN)
        self._setup_performance_tab()
        self._policy_layout.addWidget(self.tab_performance, 1)
        self.tab_upload = self._make_card("Política de Envio e Tentativas", "Ordem de envio e estabilidade dos arquivos de origem.", "upload")
        self._setup_upload_tab()
        self._policy_layout.addWidget(self.tab_upload, 1)
        cards.addLayout(self._policy_layout)
        self.tab_storage = self._make_card("Dados e Manutenção", "Pastas monitoradas, armazenamento local e comportamento na bandeja.", "folder")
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

    def _make_card(self, title: str, caption: str, symbol: str, color: str = PRIMARY) -> QFrame:
        card = QFrame()
        card.setObjectName("studioCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.addWidget(IconLabel(symbol, color, 20))
        heading = QLabel(title)
        heading.setObjectName("studioTitle")
        title_row.addWidget(heading, 1)
        layout.addLayout(title_row)
        muted = QLabel(caption)
        muted.setObjectName("studioMuted")
        muted.setWordWrap(True)
        layout.addWidget(muted)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        layout.addLayout(form)
        card.form = form
        return card

    def _setup_telegram_tab(self) -> None:
        form = QGridLayout()
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        self.tab_telegram.form.addRow(form)

        def field(row, column, text, editor, layout=None):
            label = QLabel(text)
            label.setObjectName("studioLabel")
            label.setBuddy(editor)
            form.addWidget(label, row * 2, column)
            if layout is None:
                form.addWidget(editor, row * 2 + 1, column)
            else:
                form.addLayout(layout, row * 2 + 1, column)
        self.input_bot_token = QLineEdit()
        self.input_bot_token.setEchoMode(QLineEdit.Password)
        self.btn_toggle_token = QPushButton("Mostrar")
        self.btn_toggle_token.setFixedWidth(72)
        self.btn_toggle_token.clicked.connect(self._toggle_token_visibility)
        token_row = QHBoxLayout()
        token_row.addWidget(self.input_bot_token)
        token_row.addWidget(self.btn_toggle_token)
        field(1, 0, "TOKEN DO BOT", self.input_bot_token, token_row)
        self.input_chat_id = QLineEdit()
        self.input_chat_id.setPlaceholderText("-1001234567890")
        self.input_chat_id.setFont(ui_font())
        field(1, 1, "CHAT / CANAL PADRÃO", self.input_chat_id)
        self.input_api_id = QLineEdit()
        self.input_api_id.setPlaceholderText("API ID numérico de my.telegram.org")
        self.input_api_id.setFont(ui_font())
        field(0, 0, "API ID", self.input_api_id)
        self.input_api_hash = QLineEdit()
        self.input_api_hash.setPlaceholderText("API Hash alfanumérico")
        self.input_api_hash.setEchoMode(QLineEdit.Password)
        self.input_api_hash.setFont(ui_font())
        field(0, 1, "API HASH", self.input_api_hash)
        self.input_session_name = QLineEdit()
        self.input_session_name.setPlaceholderText("telegram_uploader")
        field(2, 0, "NOME DA SESSÃO", self.input_session_name)
        test_row = QHBoxLayout()
        self.btn_test_conn = QPushButton("Testar Conexão com o Telegram")
        self.btn_test_conn.clicked.connect(self._on_test_connection)
        self.lbl_conn_result = QLabel("")
        test_row.addWidget(self.btn_test_conn)
        test_row.addWidget(self.lbl_conn_result)
        test_row.addStretch()
        form.addLayout(test_row, 5, 1)

    def _setup_storage_tab(self) -> None:
        layout = self.tab_storage.form
        folder_row = QHBoxLayout()
        self.input_watch_folder = QLineEdit()
        self.input_watch_folder.setPlaceholderText("pasta1; pasta2 (relativas ao arquivo de configuração)")
        self.btn_browse_folder = QPushButton("Adicionar Pasta...")
        self.btn_browse_folder.clicked.connect(self._on_browse_folder)
        folder_row.addWidget(self.input_watch_folder)
        folder_row.addWidget(self.btn_browse_folder)
        layout.addRow("Pastas Monitoradas:", folder_row)
        self.input_db_file = QLineEdit()
        layout.addRow("Banco de Dados SQLite:", self.input_db_file)
        self.input_ignored_folders = QLineEdit()
        self.input_ignored_folders.setPlaceholderText("Screens, temp, .git, previews (separadas por vírgula)")
        layout.addRow("Pastas Ignoradas:", self.input_ignored_folders)

    def _setup_performance_tab(self) -> None:
        layout = self.tab_performance.form
        self.combo_encoder = QComboBox()
        self.combo_encoder.addItems(["auto", "nvenc", "amf", "qsv", "cpu"])
        layout.addRow("Codificador de Vídeo:", self.combo_encoder)
        self.spin_max_mb = QSpinBox()
        self.spin_max_mb.setRange(1, 4000)
        self.spin_max_mb.setSuffix(" MiB")
        layout.addRow("Limite Configurado (Inicia Compressão):", self.spin_max_mb)
        self.lbl_size_limit = QLabel()
        self.lbl_size_limit.setWordWrap(True)
        self.lbl_size_limit.setObjectName("studioMuted")
        layout.addRow(self.lbl_size_limit)
        self.spin_target_mb = QSpinBox()
        self.spin_target_mb.setRange(1, 3999)
        self.spin_target_mb.setSuffix(" MiB")
        layout.addRow("Tamanho Alvo da Compressão:", self.spin_target_mb)
        self.spin_max_mb.valueChanged.connect(self._update_size_hint)
        self.spin_target_mb.valueChanged.connect(self._update_size_hint)
        self._update_size_hint()
        self.chk_split_oversize = QCheckBox("Dividir em partes reproduzíveis se a compressão não couber")
        self.chk_split_oversize.setToolTip("Desativado por padrão; permite enviar múltiplas mensagens para um vídeo grande.")
        layout.addRow("Vídeos Acima do Limite:", self.chk_split_oversize)

    def _update_size_hint(self, *_ignored) -> None:
        telegram_cap = TelegramMTProtoBot.MAX_VIDEO_BYTES // 1024**2
        cap = min(self.spin_max_mb.value(), telegram_cap)
        valid = self.spin_target_mb.value() < cap
        self.lbl_size_limit.setText(
            f"Limite efetivo de envio: {cap} MiB (máximo do Telegram: {telegram_cap} MiB). "
            "Vídeos acima do limite efetivo são comprimidos; o alvo deve ser menor que o limite."
        )
        set_tone(self.lbl_size_limit, None if valid else CORAL)

    def _setup_upload_tab(self) -> None:
        layout = self.tab_upload.form
        self.combo_upload_order = QComboBox()
        for mode, label in UPLOAD_ORDER_LABELS.items():
            self.combo_upload_order.addItem(label, mode)
        layout.addRow("Ordem de Envio:", self.combo_upload_order)
        order_help = QLabel("Sequencial: conclui uma pasta antes da próxima. Aleatória: escolhe entre todos os arquivos prontos.")
        order_help.setWordWrap(True)
        order_help.setObjectName("studioMuted")
        layout.addRow(order_help)
        self.spin_delay = QDoubleSpinBox()
        self.spin_delay.setRange(0.0, 30.0)
        self.spin_delay.setSingleStep(0.5)
        self.spin_delay.setSuffix(" s")
        layout.addRow("Intervalo Entre Envios:", self.spin_delay)
        self.spin_stable_secs = QDoubleSpinBox()
        self.spin_stable_secs.setRange(1.0, 300.0)
        self.spin_stable_secs.setSuffix(" s")
        layout.addRow("Tempo de Estabilidade do Arquivo:", self.spin_stable_secs)
        self.spin_stable_checks = QSpinBox()
        self.spin_stable_checks.setRange(1, 10)
        layout.addRow("Verificações de Estabilidade:", self.spin_stable_checks)
        self.spin_idle_secs = QDoubleSpinBox()
        self.spin_idle_secs.setRange(0.0, 300.0)
        self.spin_idle_secs.setSuffix(" s")
        layout.addRow("Tempo Ocioso da Pasta:", self.spin_idle_secs)

    def _setup_maintenance_tab(self) -> None:
        layout = self.tab_storage.form
        self.chk_notifications = QCheckBox("Ativar notificações na área de trabalho")
        layout.addRow("Notificações:", self.chk_notifications)
        self.chk_autostart = QCheckBox("Iniciar automaticamente com o sistema")
        layout.addRow("Inicialização Automática:", self.chk_autostart)
        self.chk_start_minimized = QCheckBox("Iniciar minimizado na bandeja do sistema")
        layout.addRow("Bandeja do Sistema:", self.chk_start_minimized)

    def set_saved_theme(self, theme: str) -> None:
        self.cfg["theme"] = self._initial_cfg["theme"] = theme
        with QSignalBlocker(self.combo_theme):
            self.combo_theme.setCurrentIndex(self.combo_theme.findData(theme))

    def _discard_changes(self) -> None:
        self.cfg = dict(self._initial_cfg)
        self._load_values()

    def _load_values(self) -> None:
        self.combo_theme.setCurrentIndex(self.combo_theme.findData(self.cfg["theme"]))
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
        order_index = self.combo_upload_order.findData(self.cfg["upload_order"])
        if order_index < 0:
            order_index = self.combo_upload_order.findData(DEFAULT_CONFIG["upload_order"])
        self.combo_upload_order.setCurrentIndex(order_index)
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
            "upload_order": self.combo_upload_order.currentData(),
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
            self.btn_toggle_token.setText("Ocultar")
        else:
            self.input_bot_token.setEchoMode(QLineEdit.Password)
            self.btn_toggle_token.setText("Mostrar")

    def _on_browse_folder(self) -> None:
        existing = [p.strip() for p in self.input_watch_folder.text().split(";") if p.strip()]
        paths = [os.path.normcase(os.path.abspath(os.path.join(self.profile_dir, path))) for path in existing]
        start_dir = paths[0] if paths and os.path.isdir(paths[0]) else self.profile_dir
        selected = QFileDialog.getExistingDirectory(
            self, "Selecionar Pasta para Monitorar", start_dir,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontUseNativeDialog,
        )
        if selected:
            absolute = os.path.abspath(selected)
            if os.path.normcase(absolute) not in paths:
                existing.append(absolute)
                self.input_watch_folder.setText("; ".join(existing))

    def _on_test_connection(self) -> None:
        data = self.get_config_dict()
        errors = validate_config(data)
        if errors:
            self.lbl_conn_result.setText("Configuração inválida")
            QMessageBox.warning(self, "Configuração Inválida", "\n".join(errors))
            return

        self.lbl_conn_result.setText("Conectando...")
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
        self.lbl_conn_result.setText("Conectado com sucesso." if success else "Falha na conexão.")
        set_tone(self.lbl_conn_result, GREEN if success else CORAL)
        self.btn_test_conn.setEnabled(True)

    def _on_save(self) -> None:
        cfg = self.get_config_dict()
        errors = validate_config(cfg)
        if errors:
            QMessageBox.warning(
                self,
                "Configuração Incompleta",
                "Corrija os seguintes itens:\n\n" + "\n".join(f"• {e}" for e in errors),
            )
            return

        set_autostart(cfg.get("autostart_on_boot", False))
        self.config_saved.emit(cfg)
        self.accept()
