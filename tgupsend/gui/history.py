"""Paged, read-only view of delivery history."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QDateEdit, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
    QStyledItemDelegate, QTableWidgetItem, QVBoxLayout, QWidget,
)

from tgupsend.core.db import destination_key
from tgupsend.core.i18n import tr
from tgupsend.gui.studio import PRIMARY, icon


HISTORY_PAGE_SIZE = 100


def _db_uri(db_path: str | os.PathLike[str]) -> str:
    return "file:" + quote(os.path.abspath(os.fspath(db_path)).replace("\\", "/"), safe="/:") + "?mode=ro"


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    if conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone() is None:
        return set()
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _matching_chat(chat: str) -> tuple[str, str] | None:
    value = chat.strip()
    if value.startswith("@") and re.fullmatch(r"@[A-Za-z0-9_]{5,32}", value):
        return "username", value[1:].casefold()
    if re.fullmatch(r"-100\d+", value):
        return "private", value
    return None


def read_history_page(
    db_path: str | os.PathLike[str], cfg: dict, offset: int, text: str,
    folder: str, from_date: str, to_date: str,
) -> tuple[list[dict], int, int]:
    """Read a page from sent_files without creating or modifying database state."""
    offset = max(0, offset)
    if not os.path.isfile(db_path):
        return [], 0, 0
    dest = destination_key(cfg)
    chat = str(cfg.get("chat_id", "")).strip()
    conn = sqlite3.connect(_db_uri(db_path), uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.create_function("casefold", 1, lambda value: str(value or "").casefold())
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        history_columns = _columns(conn, "sent_files")
        if not {"file_path"} <= history_columns:
            return [], 0, 0
        sent_at = "history.sent_at" if "sent_at" in history_columns else "NULL"
        legacy = "history.is_legacy" if "is_legacy" in history_columns else "1"
        jobs_columns = _columns(conn, "jobs")
        join = ""
        if {"destination", "state", "path", "message_id"} <= jobs_columns:
            join = """
                LEFT JOIN (
                    SELECT path, message_id
                    FROM (
                        SELECT path, message_id,
                               row_number() OVER (PARTITION BY path ORDER BY rowid DESC) AS rn
                        FROM jobs
                        WHERE destination = ? AND state = 'sent'
                    ) WHERE rn = 1
                ) AS job ON job.path = history.file_path
            """
        where = ["1=1"]
        filter_params: list[object] = []
        needle = text.casefold().strip()
        if needle:
            where.append("instr(casefold(history.file_path), ?) > 0")
            filter_params.append(needle)
        if folder:
            normalized = os.path.normpath(folder).rstrip("/\\")
            where.append("(history.file_path = ? OR substr(history.file_path, 1, ?) = ?)")
            prefix = normalized + os.sep
            filter_params.extend((normalized, len(prefix), prefix))
        if from_date:
            where.append(f"substr({sent_at}, 1, 10) >= ?")
            filter_params.append(from_date)
        if to_date:
            where.append(f"substr({sent_at}, 1, 10) <= ?")
            filter_params.append(to_date)
        clause = " AND ".join(where)
        from_clause = f"FROM sent_files AS history {join}"
        history_total = conn.execute("SELECT count(*) FROM sent_files").fetchone()[0]
        total = conn.execute(
            f"SELECT count(*) FROM sent_files AS history WHERE {clause}", filter_params,
        ).fetchone()[0]
        projection = "job.message_id" if join else "NULL"
        selected_params = ([dest] if join else []) + filter_params
        result = conn.execute(
            f"""SELECT history.file_path, {sent_at} AS sent_at, {projection} AS message_id,
                       {legacy} AS is_legacy
                {from_clause}
                WHERE {clause}
                ORDER BY {sent_at} DESC, history.rowid DESC
                LIMIT ? OFFSET ?""",
            (*selected_params, HISTORY_PAGE_SIZE, offset),
        ).fetchall()
        link = _matching_chat(chat)
        records = []
        for row in result:
            path = row["file_path"] or ""
            mid = row["message_id"]
            mid = mid if type(mid) is int and mid > 0 else None
            status = ("legacy" if row["is_legacy"] else
                      "confirmed" if mid else "unmatched")
            record = {
                "path": path, "folder": str(Path(path).parent), "sent_at": row["sent_at"] or "",
                "status": status, "message_id": mid, "message_link": None,
            }
            if link and mid:
                kind, target = link
                record["message_link"] = (f"https://t.me/{target}/{mid}" if kind == "username"
                                          else f"https://t.me/c/{target[4:]}/{mid}")
            records.append(record)
        return records, total, history_total
    finally:
        conn.close()


class _MessageLink(QStyledItemDelegate):
    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        if index.data(Qt.UserRole):
            link = option.palette.color(QPalette.Link)
            option.palette.setColor(QPalette.Text, link)
            option.palette.setColor(QPalette.HighlightedText, link)


class HistoryPanel(QWidget):
    refresh_requested = Signal()
    clear_requested = Signal()
    page_requested = Signal(int, str, str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.offset = 0
        self._last_page: tuple[list, int, int, int, str] | None = None
        self.search = QLineEdit()
        self.folder = QLineEdit()
        self.from_date = QDateEdit()
        self.from_date.setCalendarPopup(True)
        self.from_date.setDisplayFormat("yyyy-MM-dd")
        self.to_date = QDateEdit()
        self.to_date.setCalendarPopup(True)
        self.to_date.setDisplayFormat("yyyy-MM-dd")
        self.from_date.setDate(self.from_date.minimumDate())
        self.to_date.setDate(self.to_date.minimumDate())
        self.table = QTableWidget(0, 5)
        self.table.setItemDelegateForColumn(4, _MessageLink(self.table))
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(max(38, self.table.fontMetrics().height() + 12))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        for column, width in ((0, 171), (1, 210), (3, 155), (4, 117)):
            self.table.setColumnWidth(column, width)
        self.refresh_button = QPushButton(tr("common.refresh"))
        self.refresh_button.setIcon(icon("refresh", PRIMARY))
        self.clear_button = QPushButton(tr("history.clear_button"))
        self.clear_button.setProperty("danger", True)
        self.previous_button = QPushButton(tr("common.previous"))
        self.next_button = QPushButton(tr("common.next"))
        for button in (self.refresh_button, self.clear_button, self.previous_button, self.next_button):
            button.setCursor(Qt.PointingHandCursor)
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.count_label = QLabel(tr("history.count_zero"))
        self.count_label.setObjectName("studioMuted")
        filters = QHBoxLayout()
        filters.setSpacing(8)
        for widget in (self.search, self.folder, self.from_date, self.to_date):
            filters.addWidget(widget)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for widget in (self.refresh_button, self.previous_button, self.next_button, self.count_label):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(filters)
        layout.addLayout(actions)
        layout.addWidget(self.table)
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.clear_button.clicked.connect(self.clear_requested)
        self.previous_button.clicked.connect(self._previous)
        self.next_button.clicked.connect(self._next)
        self.table.cellClicked.connect(self._open_message)
        for widget in (self.search, self.folder):
            widget.returnPressed.connect(self._request_page)
        self.from_date.dateChanged.connect(self._request_page)
        self.to_date.dateChanged.connect(self._request_page)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        """Refresh labels, headers, placeholders, and current page text for the active language."""
        self.search.setPlaceholderText(tr("history.search_placeholder"))
        self.folder.setPlaceholderText(tr("history.folder_placeholder"))
        self.from_date.setSpecialValueText(tr("history.from_date_special"))
        self.from_date.setAccessibleName(tr("history.from_date_a11y"))
        self.to_date.setSpecialValueText(tr("history.to_date_special"))
        self.to_date.setAccessibleName(tr("history.to_date_a11y"))
        self.table.setHorizontalHeaderLabels([
            tr("history.col.sent_at"), tr("history.col.file"), tr("history.col.full_path"),
            tr("history.col.status"), tr("history.col.message"),
        ])
        self.refresh_button.setText(tr("common.refresh"))
        self.clear_button.setText(tr("history.clear_button"))
        self.previous_button.setText(tr("common.previous"))
        self.next_button.setText(tr("common.next"))
        if self._last_page is not None:
            self.show_page(*self._last_page)
        else:
            self.count_label.setText(tr("history.count_zero"))

    def _date_text(self, widget: QDateEdit) -> str:
        return "" if widget.date() == widget.minimumDate() else widget.date().toString("yyyy-MM-dd")

    def _request_page(self, *_):
        self.offset = 0
        self.page_requested.emit(0, self.search.text(), self.folder.text(), self._date_text(self.from_date), self._date_text(self.to_date))

    def _previous(self):
        self.offset = max(0, self.offset - HISTORY_PAGE_SIZE)
        self.page_requested.emit(self.offset, self.search.text(), self.folder.text(),
                                 self._date_text(self.from_date), self._date_text(self.to_date))

    def _open_message(self, row: int, column: int) -> None:
        if column != 4:
            return
        item = self.table.item(row, column)
        url = item.data(Qt.UserRole) if item is not None else None
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _next(self):
        self.offset += HISTORY_PAGE_SIZE
        self.page_requested.emit(self.offset, self.search.text(), self.folder.text(), self._date_text(self.from_date), self._date_text(self.to_date))

    def show_page(self, records, total: int, history_total: int, offset: int, error: str = "") -> None:
        self._last_page = (records, total, history_total, offset, error)
        self.offset = max(0, offset)
        self.table.setRowCount(0)
        if error:
            self.count_label.setText(error)
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            return
        self.table.setRowCount(len(records))
        for row, record in enumerate(records):
            raw_status = record.get("status", "")
            status_text = (
                tr(f"history.status.{raw_status}")
                if raw_status in ("legacy", "confirmed", "unmatched")
                else str(raw_status)
            )
            values = (record.get("sent_at", ""), os.path.basename(record.get("path", "")), record.get("path", ""),
                      status_text, str(record.get("message_id") or ""))
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(item.text())
                if column == 4 and record.get("message_link"):
                    item.setData(Qt.UserRole, record["message_link"])
                    item.setToolTip(tr("history.open_telegram_tip"))
                self.table.setItem(row, column, item)
        self.count_label.setText(tr("history.count_page", total=total, history_total=history_total))
        self.previous_button.setEnabled(self.offset > 0)
        self.next_button.setEnabled(self.offset + len(records) < total)
