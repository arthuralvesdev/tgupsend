"""Paged diagnosis and recovery for the desktop queue."""
import os
from datetime import datetime

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, QTimer, Slot
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QGridLayout, QHeaderView, QHBoxLayout,
    QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QStyledItemDelegate, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from tgupsend.core.config import redact_log_text
from tgupsend.core.db import QUEUE_PAGE_SIZE
from tgupsend.core.recovery import DIAGNOSES
from tgupsend.gui.studio import AMBER, CORAL, GREEN, set_tone, theme_color

_ACTIONS = {"retry": "Tentar novamente", "reencode": "Reencodar", "reprocess": "Reprocessar",
            "ignore": "Ignorar", "reconcile": "Verificar entrega"}
_STAGES = {"scan": "Scan", "validation": "Validação", "encoding": "Encoding", "upload": "Envio"}
_STATUS = {"retry": "Nova tentativa", "recoverable_failure": "Intervenção necessária",
           "permanent_failure": "Falha permanente", "ambiguous": "Entrega incerta", "cancelled": "Encerrado",
           "sent": "Enviado", "waiting": "Na fila"}
_EVENT_NAMES = {"failure": "Falha", "retry": "Nova tentativa", "reencode": "Reencodar", "reprocess": "Reprocessar",
                "ignore": "Ignorado", "resolved": "Resolvido no scan", "sent": "Enviado", "reconcile": "Verificação",
                "skipped": "Ação não aplicada"}
_STATUS_TONE = {"retry": AMBER, "recoverable_failure": AMBER, "permanent_failure": CORAL,
                "ambiguous": CORAL, "sent": GREEN}


class _StatusDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if role := _STATUS_TONE.get(index.data(Qt.UserRole)):
            color = theme_color(role)
            option.palette.setColor(QPalette.Text, color)
            option.palette.setColor(QPalette.HighlightedText, color)
            option.text = "● " + option.text


def _stamp(value):
    return datetime.fromtimestamp(value).strftime("%d/%m/%Y %H:%M:%S") if value else "Não registrado"


class RecoveryPanel(QWidget):
    def __init__(self, worker, parent=None):
        super().__init__(parent)
        self.worker = worker
        self._rows = []
        self._offset = self._total = self._token = self._detail_token = 0
        self._reading = self._working = False
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._read)

        layout = QVBoxLayout(self)
        self.summary = QLabel("Central de Erros")
        self.summary.setObjectName("studioTitle")
        layout.addWidget(self.summary)
        filter_row = QHBoxLayout()
        self.category = QComboBox()
        self.category.setAccessibleName("Categoria da falha")
        self.category.addItem("Todas as categorias", "")
        self.archive = QCheckBox("Incluir histórico")
        self.select_all = QPushButton("Selecionar página")
        filter_row.addWidget(self.category, 1)
        filter_row.addWidget(self.archive)
        filter_row.addWidget(self.select_all)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, 6)
        self.table.setItemDelegateForColumn(5, _StatusDelegate(self.table))
        self.table.setHorizontalHeaderLabels(["Arquivo", "Pasta", "Etapa", "Categoria", "Falha em", "Status"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(150)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for index, width in enumerate((180, 90, 155, 180, 155), 1):
            self.table.setColumnWidth(index, width)
        layout.addWidget(self.table, 1)
        paging = QHBoxLayout()
        self.previous = QPushButton("Anterior")
        self.next = QPushButton("Próxima")
        self.page = QLabel()
        paging.addWidget(self.previous)
        paging.addWidget(self.next)
        paging.addWidget(self.page)
        paging.addStretch()
        layout.addLayout(paging)

        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setAccessibleName("Detalhes e histórico da falha")
        self.detail.setPlaceholderText("Selecione um arquivo para ver diagnóstico, histórico e logs.")
        self.detail.setMinimumHeight(125)
        actions = QGridLayout()
        self.buttons = {}
        for index, (action, label) in enumerate(_ACTIONS.items()):
            button = QPushButton(label)
            button.clicked.connect(lambda _, selected=action: self._recover(selected))
            self.buttons[action] = button
            actions.addWidget(button, *divmod(index, 3))
        layout.addLayout(actions)
        self.copy = QPushButton("Copiar detalhes")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.detail.toPlainText()))
        actions.addWidget(self.copy, 1, 2)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        layout.addWidget(self.detail, 1)

        self.category.currentIndexChanged.connect(self._filter)
        self.archive.toggled.connect(self._filter)
        self.select_all.clicked.connect(self.table.selectAll)
        self.table.itemSelectionChanged.connect(self._selection)
        self.previous.clicked.connect(lambda: self._move(-QUEUE_PAGE_SIZE))
        self.next.clicked.connect(lambda: self._move(QUEUE_PAGE_SIZE))
        worker.recovery_page_ready.connect(self._show_page)
        worker.recovery_detail_ready.connect(self._show_detail)
        worker.recovery_finished.connect(self._finished)
        self._controls()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    @Slot()
    def refresh(self):
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def _filter(self):
        self._offset = 0
        self._token += 1
        self.refresh()

    def _move(self, amount):
        self._offset = max(0, self._offset + amount)
        self._token += 1
        self.refresh()

    def _read(self):
        if not self._reading and self.isVisible():
            self._reading = True
            self.worker.refresh_recovery(self._token, self.category.currentData(), self._offset, self.archive.isChecked())

    @Slot(int, list, dict, int, str)
    def _show_page(self, token, rows, counts, total, error):
        self._reading = False
        if token != self._token:
            self.refresh()
            return
        if error:
            self.feedback.setText(error)
            return
        if self._offset and self._offset >= total:
            self._offset = max(0, (total - 1) // QUEUE_PAGE_SIZE * QUEUE_PAGE_SIZE)
            self.refresh()
            return
        self._total = total
        self.summary.setText(f"Central de Erros · {sum(counts.values())} arquivo(s)")
        with QSignalBlocker(self.category):
            category = self.category.currentData()
            self.category.clear()
            self.category.addItem(f"Todas as categorias ({sum(counts.values())})", "")
            for key in DIAGNOSES:
                if key in counts or key == category:
                    self.category.addItem(f"{DIAGNOSES[key][0]} ({counts.get(key, 0)})", key)
            self.category.setCurrentIndex(max(0, self.category.findData(category)))
        self.page.setText(f"{self._offset + 1 if rows else 0}–{self._offset + len(rows)} de {total}")
        if rows != self._rows:
            ids = {item["id"] for item in self._selected()}
            self._rows = rows
            with QSignalBlocker(self.table):
                self.table.clearSelection()
                self.table.setRowCount(len(rows))
                for index, row in enumerate(rows):
                    values = (os.path.basename(row["path"]) or row["path"], row["folder"],
                              _STAGES.get(row["stage"], "Não registrada"), DIAGNOSES[row["diagnosis"]][0],
                              _stamp(row["created"]), _STATUS.get(row["state"], row["state"]))
                    for col, value in enumerate(values):
                        cell = QTableWidgetItem(value)
                        cell.setToolTip(value)
                        if col == 5:
                            cell.setData(Qt.UserRole, row["state"])
                        self.table.setItem(index, col, cell)
                    if row["id"] in ids:
                        self.table.selectionModel().select(self.table.model().index(index, 0),
                                                           QItemSelectionModel.Select | QItemSelectionModel.Rows)
            self._selection()
        self._controls()

    def _selected(self):
        return [self._rows[index.row()] for index in self.table.selectionModel().selectedRows()]

    def _controls(self):
        selected = self._selected()
        for action, button in self.buttons.items():
            eligible = sum(action in row["options"] for row in selected)
            button.setEnabled(not self._working and bool(eligible) and (action != "reconcile" or len(selected) == 1))
            button.setToolTip(f"{eligible} de {len(selected)} selecionado(s) compatíveis")
        self.previous.setEnabled(self._offset > 0)
        self.next.setEnabled(self._offset + QUEUE_PAGE_SIZE < self._total)
        self.copy.setEnabled(bool(self.detail.toPlainText()))

    def _selection(self):
        self._detail_token += 1
        rows = self._selected()
        self.detail.clear()
        if len(rows) == 1:
            row = rows[0]
            self._show_detail(self._detail_token, [], [])
            self.worker.recovery_detail(self._detail_token, row["id"])
        self._controls()

    @Slot(int, list, list)
    def _show_detail(self, token, history, logs):
        rows = self._selected()
        if token != self._detail_token or len(rows) != 1:
            return
        row = rows[0]
        label, advice = DIAGNOSES[row["diagnosis"]]
        text = [row["path"], f"Operação: {row['id']} · Tentativas: {row['attempts']}",
                f"{_STAGES.get(row['stage'], 'Etapa não registrada')} · {label} · {row['error_type'] or 'Tipo não registrado'}",
                f"{_stamp(row['created'])} · {_STATUS.get(row['state'], row['state'])}",
                row["message"] or row["error"] or "Não há recibo confirmado.", f"\nSugestão: {advice}"]
        if (row["state"] == "retry" or row["diagnosis"] == "rate_limit") and row["next_attempt"]:
            text.append(f"Próxima tentativa: {_stamp(row['next_attempt'])}")
        if row["committed_parts"]:
            text.append(f"Partes confirmadas: {row['committed_parts']}. O manifesto não pode ser descartado.")
        text.append("\nHistórico de falhas e ações:")
        text.extend(f"{_stamp(item['created'])} · tentativa {item['attempt']} · {_EVENT_NAMES.get(item['kind'], item['kind'])} · "
                    f"{_STAGES.get(item['stage'], '—')} · {item['error_type'] or '—'} · {item['message']}" for item in history)
        if not history:
            text.append("Nenhum evento histórico disponível.")
        text.append("\nLogs correlacionados disponíveis:")
        text.extend(logs or ["Nenhuma entrada encontrada nos logs retidos."])
        self.detail.setPlainText(redact_log_text("\n".join(text)))
        self._controls()

    def _recover(self, action):
        selected = self._selected()
        ids = tuple(row["id"] for row in selected)
        if not ids or not self.buttons[action].isEnabled():
            return
        message_id = None
        if action == "ignore":
            if QMessageBox.question(self, "Ignorar arquivos", "Ignorar as falhas compatíveis sem apagar os originais?") != QMessageBox.Yes:
                return
        elif action == "reconcile":
            value, ok = QInputDialog.getText(self, "Verificar entrega", "ID da mensagem (opcional):")
            if not ok:
                return
            if value.strip():
                value = value.strip()
                if len(value) > 10 or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**31:
                    QMessageBox.warning(self, "ID inválido", "Informe um ID positivo de mensagem do Telegram.")
                    return
                message_id = int(value)
        self._working = True
        self._controls()
        self.worker.recover_selected(action, ids, message_id)

    @Slot(int, int, str)
    def _finished(self, applied, requested, error):
        self._working = False
        self.feedback.setText(error or f"Ação registrada para {applied} de {requested} arquivo(s).")
        set_tone(self.feedback, CORAL if error else GREEN if applied == requested else AMBER)
        self._controls()
        self._selection()
        self.refresh()
