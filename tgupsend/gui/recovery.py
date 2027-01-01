"""Paged diagnosis and recovery for the desktop queue."""
import os
from datetime import datetime

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, QTimer, Slot
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFrame, QHeaderView, QHBoxLayout,
    QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QStyledItemDelegate, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from tgupsend.core.config import redact_log_text
from tgupsend.core.db import QUEUE_PAGE_SIZE
from tgupsend.core.i18n import get_diagnoses, tr
from tgupsend.gui.studio import AMBER, CORAL, GREEN, IOSToggleSwitch, MUTED, PRIMARY, icon, set_tone, theme_color, ui_mono_font

_ACTION_KEYS = ("retry", "reencode", "reprocess", "ignore", "reconcile")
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
    return datetime.fromtimestamp(value).strftime("%d/%m/%Y %H:%M:%S") if value else tr("common.not_recorded")


def _stage_label(stage: str, default_key: str = "recovery.stage.unrecorded") -> str:
    return tr(f"recovery.stage.{stage}") if stage in ("scan", "validation", "encoding", "upload") else tr(default_key)


def _status_label(state: str) -> str:
    return (
        tr(f"recovery.status.{state}")
        if state in ("retry", "recoverable_failure", "permanent_failure", "ambiguous", "cancelled", "sent", "waiting")
        else state
    )


def _event_label(kind: str) -> str:
    return (
        tr(f"recovery.event.{kind}")
        if kind in ("failure", "retry", "reencode", "reprocess", "ignore", "resolved", "sent", "reconcile", "skipped")
        else kind
    )


class RecoveryPanel(QWidget):
    def __init__(self, worker, parent=None):
        super().__init__(parent)
        self.worker = worker
        self._rows = []
        self._counts = {}
        self._last_detail = None
        self._offset = self._total = self._token = self._detail_token = 0
        self._reading = self._working = False
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._read)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        self.summary = QLabel(tr("recovery.title"))
        self.summary.setObjectName("studioTitle")
        layout.addWidget(self.summary)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        self.category = QComboBox()
        self.category.addItem(tr("recovery.all_categories"), "")
        self.archive = IOSToggleSwitch()
        self.select_all = QPushButton()
        self.select_all.setCursor(Qt.PointingHandCursor)
        filter_row.addWidget(self.category, 1)
        filter_row.addWidget(self.archive)
        filter_row.addWidget(self.select_all)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, 6)
        self.table.setItemDelegateForColumn(5, _StatusDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(150)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(max(42, self.table.fontMetrics().height() + 16))
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for index, width in enumerate((180, 90, 155, 180, 155), 1):
            self.table.setColumnWidth(index, width)
        layout.addWidget(self.table, 1)
        paging = QHBoxLayout()
        self.previous = QPushButton()
        self.previous.setCursor(Qt.PointingHandCursor)
        self.next = QPushButton()
        self.next.setCursor(Qt.PointingHandCursor)
        self.page = QLabel()
        self.page.setObjectName("studioMuted")
        paging.addWidget(self.previous)
        paging.addWidget(self.next)
        paging.addWidget(self.page)
        paging.addStretch()
        layout.addLayout(paging)

        detail_card = QFrame()
        detail_card.setObjectName("studioCard")
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(12, 10, 12, 10)
        detail_layout.setSpacing(8)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.buttons = {}
        for action in _ACTION_KEYS:
            button = QPushButton()
            button.setCursor(Qt.PointingHandCursor)
            if action == "retry":
                button.setProperty("primary", True)
                button.setIcon(icon("refresh", "on_primary"))
            elif action == "ignore":
                button.setProperty("danger", True)
            button.clicked.connect(lambda _, selected=action: self._recover(selected))
            self.buttons[action] = button
        for action in ("retry", "reencode", "reprocess", "reconcile"):
            actions.addWidget(self.buttons[action])
        actions.addStretch()
        self.copy = QPushButton()
        self.copy.setCursor(Qt.PointingHandCursor)
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.detail.toPlainText()))
        actions.addWidget(self.copy)
        actions.addWidget(self.buttons["ignore"])
        detail_layout.addLayout(actions)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setVisible(False)
        detail_layout.addWidget(self.feedback)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setFont(ui_mono_font(11))
        self.detail.setMinimumHeight(115)
        detail_layout.addWidget(self.detail, 1)
        layout.addWidget(detail_card, 1)

        self.category.currentIndexChanged.connect(self._filter)
        self.archive.toggled.connect(self._filter)
        self.select_all.clicked.connect(self.table.selectAll)
        self.table.itemSelectionChanged.connect(self._selection)
        self.previous.clicked.connect(lambda: self._move(-QUEUE_PAGE_SIZE))
        self.next.clicked.connect(lambda: self._move(QUEUE_PAGE_SIZE))
        worker.recovery_page_ready.connect(self._show_page)
        worker.recovery_detail_ready.connect(self._show_detail)
        worker.recovery_finished.connect(self._finished)
        self.retranslate_ui()
        self._controls()

    def retranslate_ui(self):
        """Refresh headings, table headers, filters, buttons, and visible rows for the active language."""
        self.category.setAccessibleName(tr("recovery.category_a11y"))
        self.archive.setText(tr("recovery.include_archive"))
        self.select_all.setText(tr("recovery.select_page"))
        self.table.setHorizontalHeaderLabels([
            tr("recovery.col.file"), tr("recovery.col.folder"), tr("recovery.col.stage"),
            tr("recovery.col.category"), tr("recovery.col.failed_at"), tr("recovery.col.status"),
        ])
        self.previous.setText(tr("common.previous"))
        self.next.setText(tr("common.next"))
        self.detail.setAccessibleName(tr("recovery.detail_a11y"))
        self.detail.setPlaceholderText(tr("recovery.detail_placeholder"))
        for action, button in self.buttons.items():
            button.setText(tr(f"recovery.action.{action}"))
        self.copy.setText(tr("recovery.copy_details"))
        self._populate_categories()
        self._render_rows()
        if self._last_detail is not None:
            self._show_detail(*self._last_detail)
        self._controls()

    def _populate_categories(self):
        diagnoses = get_diagnoses()
        total_count = sum(self._counts.values())
        self.summary.setText(tr("recovery.summary", count=total_count) if self._counts or self._rows else tr("recovery.title"))
        with QSignalBlocker(self.category):
            category = self.category.currentData() or ""
            self.category.clear()
            if self._counts:
                self.category.addItem(tr("recovery.all_categories_count", count=total_count), "")
                for key, (label, _) in diagnoses.items():
                    if key in self._counts or key == category:
                        self.category.addItem(f"{label} ({self._counts.get(key, 0)})", key)
            else:
                self.category.addItem(tr("recovery.all_categories"), "")
            self.category.setCurrentIndex(max(0, self.category.findData(category)))

    def _render_rows(self):
        diagnoses = get_diagnoses()
        if self._rows or self._total:
            self.page.setText(tr(
                "recovery.page_range",
                lo=self._offset + 1 if self._rows else 0,
                hi=self._offset + len(self._rows),
                total=self._total,
            ))
        ids = {item["id"] for item in self._selected()}
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setRowCount(len(self._rows))
            for index, row in enumerate(self._rows):
                values = (os.path.basename(row["path"]) or row["path"], row["folder"],
                          _stage_label(row["stage"]), diagnoses.get(row["diagnosis"], diagnoses["unknown"])[0],
                          _stamp(row["created"]), _status_label(row["state"]))
                for col, value in enumerate(values):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(value)
                    if col == 5:
                        cell.setData(Qt.UserRole, row["state"])
                    self.table.setItem(index, col, cell)
                if row["id"] in ids:
                    self.table.selectionModel().select(self.table.model().index(index, 0),
                                                       QItemSelectionModel.Select | QItemSelectionModel.Rows)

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
            self.feedback.setVisible(True)
            set_tone(self.feedback, CORAL)
            return
        if self._offset and self._offset >= total:
            self._offset = max(0, (total - 1) // QUEUE_PAGE_SIZE * QUEUE_PAGE_SIZE)
            self.refresh()
            return
        self._total = total
        self._counts = counts
        self._populate_categories()
        self.page.setText(tr(
            "recovery.page_range",
            lo=self._offset + 1 if rows else 0,
            hi=self._offset + len(rows),
            total=total,
        ))
        if rows != self._rows:
            self._rows = rows
            self._render_rows()
            self._selection()
        self._controls()

    def _selected(self):
        return [self._rows[index.row()] for index in self.table.selectionModel().selectedRows()]

    def _controls(self):
        selected = self._selected()
        for action, button in self.buttons.items():
            eligible = sum(action in row["options"] for row in selected)
            button.setEnabled(not self._working and bool(eligible) and (action != "reconcile" or len(selected) == 1))
            button.setToolTip(tr("recovery.eligible_tooltip", eligible=eligible, total=len(selected)))
        self.previous.setEnabled(self._offset > 0)
        self.next.setEnabled(self._offset + QUEUE_PAGE_SIZE < self._total)
        self.copy.setEnabled(bool(self.detail.toPlainText()))

    def _selection(self):
        self._detail_token += 1
        rows = self._selected()
        self._last_detail = None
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
        self._last_detail = (token, history, logs)
        row = rows[0]
        diagnoses = get_diagnoses()
        label, advice = diagnoses.get(row["diagnosis"], diagnoses["unknown"])
        text = [
            row["path"],
            tr("recovery.detail.operation", id=row["id"], attempts=row["attempts"]),
            f"{_stage_label(row['stage'], 'recovery.stage.unrecorded_long')} · {label} · {row['error_type'] or tr('recovery.detail.type_unrecorded')}",
            f"{_stamp(row['created'])} · {_status_label(row['state'])}",
            row["message"] or row["error"] or tr("recovery.detail.no_receipt"),
            tr("recovery.detail.suggestion", advice=advice),
        ]
        if (row["state"] == "retry" or row["diagnosis"] == "rate_limit") and row["next_attempt"]:
            text.append(tr("recovery.detail.next_attempt", stamp=_stamp(row["next_attempt"])))
        if row["committed_parts"]:
            text.append(tr("recovery.detail.committed_parts", parts=row["committed_parts"]))
        text.append(tr("recovery.detail.history_header"))
        text.extend(
            tr(
                "recovery.detail.history_line",
                stamp=_stamp(item["created"]),
                attempt=item["attempt"],
                event=_event_label(item["kind"]),
                stage=_stage_label(item["stage"]) if item["stage"] else "—",
                error_type=item["error_type"] or "—",
                message=item["message"],
            )
            for item in history
        )
        if not history:
            text.append(tr("recovery.detail.no_history"))
        text.append(tr("recovery.detail.logs_header"))
        text.extend(logs or [tr("recovery.detail.no_logs")])
        self.detail.setPlainText(redact_log_text("\n".join(text)))
        self._controls()

    def _recover(self, action):
        selected = self._selected()
        ids = tuple(row["id"] for row in selected)
        if not ids or not self.buttons[action].isEnabled():
            return
        message_id = None
        if action == "ignore":
            if QMessageBox.question(self, tr("recovery.ignore_title"), tr("recovery.ignore_prompt")) != QMessageBox.Yes:
                return
        elif action == "reconcile":
            value, ok = QInputDialog.getText(self, tr("recovery.reconcile_title"), tr("recovery.reconcile_prompt"))
            if not ok:
                return
            if value.strip():
                value = value.strip()
                if len(value) > 10 or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**31:
                    QMessageBox.warning(self, tr("recovery.invalid_id_title"), tr("recovery.invalid_id_message"))
                    return
                message_id = int(value)
        self._working = True
        self._controls()
        self.worker.recover_selected(action, ids, message_id)

    @Slot(int, int, str)
    def _finished(self, applied, requested, error):
        self._working = False
        self.feedback.setText(error or tr("recovery.action_recorded", applied=applied, requested=requested))
        self.feedback.setVisible(True)
        set_tone(self.feedback, CORAL if error else GREEN if applied == requested else AMBER)
        self._controls()
        self._selection()
        self.refresh()
