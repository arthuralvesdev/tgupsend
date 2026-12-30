"""Interactive, offline library preview."""

from __future__ import annotations

import logging
import math
import sqlite3
from queue import Empty, SimpleQueue
from threading import Event, Thread

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHeaderView, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from tgupsend.core.i18n import get_language, tr
from tgupsend.core.preview import PAGE_SIZE, PreviewPage, PreviewRow, PreviewSummary, open_preview


_TEXT = {
    "title": ("Library preview", "Prévia da biblioteca"),
    "folders": ("Folders", "Pastas"),
    "all_files": ("All files", "Todos os arquivos"),
    "open_folder": ("View files in folder", "Ver arquivos da pasta"),
    "apply": ("Apply selection", "Aplicar seleção"),
    "cancel": ("Cancel", "Cancelar"),
    "close": ("Close", "Fechar"),
    "include": ("Include", "Incluir"),
    "path": ("Path", "Caminho"),
    "size": ("Size", "Tamanho"),
    "status": ("Status", "Estado"),
    "folder": ("Folder", "Pasta"),
    "folder_scope": ("Folder: {path}", "Pasta: {path}"),
    "loading": ("Scanning folders without connecting to Telegram…", "Analisando pastas sem conectar ao Telegram…"),
    "progress": ("Scanned {files} files and visited {folders} folders…", "{files} arquivos analisados e {folders} pastas visitadas…"),
    "working": ("Updating preview…", "Atualizando a prévia…"),
    "failed": ("Could not complete the preview. Check access to the library and free space for temporary files.",
               "Não foi possível concluir a prévia. Verifique o acesso à biblioteca e o espaço para arquivos temporários."),
    "history_unavailable": ("Could not read upload history; previous deliveries may be missing from this preview.",
                            "Não foi possível ler o histórico; envios anteriores podem não aparecer na prévia."),
    "limits": (
        "This is a snapshot, not a media validation. The uploader still checks stability and playable media. "
        "Duplicate checks use known hashes for the current file revision and hard links; other copies can go undetected. "
        "Symbolic links are not followed. Folder selections apply to all descendants, including future files.",
        "Este é um retrato da biblioteca, não uma validação de mídia. O aplicativo ainda verifica a estabilidade e a reprodução. "
        "A busca de duplicatas usa hashes conhecidos da versão atual e links físicos; outras cópias podem passar despercebidas. "
        "Links simbólicos não são seguidos. A seleção de pastas vale para todo o seu conteúdo, inclusive arquivos futuros.",
    ),
    "inherited": ("Include the excluded parent folder first.", "Inclua primeiro a pasta superior excluída."),
    "ready": ("Direct upload candidate", "Candidato a envio direto"),
    "recent": ("Recent or changed", "Recente ou alterado"),
    "encoding": ("Needs encoding", "Precisa de codificação"),
    "oversize": ("Over size limit", "Acima do limite de tamanho"),
    "empty": ("Empty file", "Arquivo vazio"),
    "unsupported": ("Unsupported type or link", "Tipo ou link não aceito"),
    "inaccessible": ("Inaccessible", "Inacessível"),
    "ignored": ("Ignored by folder settings", "Ignorada pelas configurações de pasta"),
    "sent": ("Already sent", "Já enviado"),
    "history_duplicate": ("Identical to a previous upload", "Idêntico a um envio anterior"),
    "hash": ("Known identical content", "Conteúdo idêntico conhecido"),
    "alias": ("Same file (hard link)", "Mesmo arquivo (link físico)"),
    "legacy": ("Legacy history by path", "Histórico antigo pelo caminho"),
    "summary": ("{files} files · {included} selected · {size}", "{files} arquivos · {included} selecionados · {size}"),
    "total": ("Total: {summary}", "Total: {summary}"),
    "folder_total": ("This folder and its subfolders: {summary}", "Esta pasta e suas subpastas: {summary}"),
    "inaccessible_folders": ("Inaccessible folders", "Pastas inacessíveis"),
    "duplicates": ("Paths with known duplicates", "Caminhos com duplicatas conhecidas"),
    "page": ("{first}–{last} of {total}", "{first}–{last} de {total}"),
    "eta": ("Initial processing and upload estimate: ~{duration} (historical rates; excludes waits and deduplication).",
            "Estimativa inicial de processamento e envio: ~{duration} (taxas anteriores; sem esperas ou deduplicação)."),
    "eta_unknown": ("Initial estimate unavailable: not enough measured processing or upload data.",
                    "Estimativa inicial indisponível: faltam dados medidos de processamento ou envio."),
    "eta_no_work": ("No upload candidates in the selection.", "Nenhum candidato a envio na seleção."),
    "hours": ("{hours} h {minutes} min", "{hours} h {minutes} min"),
    "minutes": ("{minutes} min", "{minutes} min"),
    "seconds": ("{seconds} s", "{seconds} s"),
    "scratch": ("Estimated working space for one video: {required}. Encoder statistics and staged files can need extra space.",
                "Espaço de trabalho estimado para um vídeo: {required}. Estatísticas da codificação e arquivos preparados podem exigir mais espaço."),
    "scratch_free": ("Free on the staging drive: {free}.", "Livre na unidade de preparação: {free}."),
    "scratch_low": ("Free space may be insufficient.", "O espaço livre pode ser insuficiente."),
}


def _tr(key: str, **kwargs: object) -> str:
    return _TEXT[key][get_language() == "pt_BR"].format(**kwargs)


def _size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        size /= 1024
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"


def _duration(seconds: float) -> str:
    if seconds < 60:
        return _tr("seconds", seconds=math.ceil(seconds))
    hours, minutes = divmod(math.ceil(seconds / 60), 60)
    return _tr("hours", hours=hours, minutes=minutes) if hours else _tr("minutes", minutes=minutes)


def _summary_text(summary: PreviewSummary) -> str:
    head = _tr("summary", files=summary.files, included=summary.included, size=_size(summary.size))
    details = [f"{_tr(status)}: {count}" for status, count in summary.counts.items()]
    if summary.duplicates:
        details.append(f"{_tr('duplicates')}: {summary.duplicates}")
    if summary.inaccessible_folders:
        details.append(f"{_tr('inaccessible_folders')}: {summary.inaccessible_folders}")
    return f"{head}\n{' · '.join(details)}" if details else head


class _PreviewSession:
    """Owns the worker lifetime without references to widgets or blocking Qt shutdown."""

    def __init__(self, cfg: dict):
        self.cancel = Event()
        self.requests = SimpleQueue()
        self.results = SimpleQueue()
        self.progress = (0, 0)
        Thread(target=self._run, args=(cfg.copy(),), daemon=True, name="tgupsend-library-preview").start()

    def stop(self, *_args) -> None:
        self.cancel.set()
        self.requests.put(None)

    def _report_progress(self, files: int, folders: int) -> None:
        self.progress = (files, folders)

    def _run(self, cfg: dict) -> None:
        try:
            with open_preview(cfg, self.cancel) as index:
                index.scan(self._report_progress)
                self.results.put(("page", index.page(folders=True)))
                while not self.cancel.is_set():
                    request = self.requests.get()
                    if request is None or self.cancel.is_set():
                        return
                    operation, scope, change = request
                    if operation == "apply":
                        self.results.put(("apply", index.excluded_paths()))
                        return
                    if change is not None:
                        path, folder, included = change
                        index.set_included(path, folder=folder, included=included)
                    self.results.put(("page", index.page(**scope)))
        except (OSError, ValueError, sqlite3.Error):
            if not self.cancel.is_set():
                logging.getLogger("TelegramUploader").exception("Could not preview library")
                self.results.put(("error", None))


class LibraryPreviewDialog(QDialog):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.excluded_paths: list[str] = []
        self._folders = True
        self._folder: str | None = None
        self._page: PreviewPage | None = None
        self._busy = True
        self._failed = False
        self.setWindowTitle(_tr("title"))
        self.resize(930, 675)
        layout = QVBoxLayout(self)
        self._status = self._label(layout, _tr("loading"))
        self._total = self._label(layout)
        self._folder_summary = self._label(layout)
        self._estimate = self._label(layout)

        navigation = QHBoxLayout()
        self._folders_button = self._button(navigation, _tr("folders"), lambda: self._request(True))
        self._files_button = self._button(navigation, _tr("all_files"), lambda: self._request(False))
        self._open_button = self._button(navigation, _tr("open_folder"), lambda: self._open_folder())
        navigation.addStretch()
        layout.addLayout(navigation)
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels([_tr(key) for key in ("include", "path", "size", "status")])
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setWordWrap(False)
        self._table.verticalHeader().hide()
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(2, 95)
        self._table.setColumnWidth(3, 240)
        self._table.itemChanged.connect(self._item_changed)
        self._table.itemSelectionChanged.connect(self._set_controls)
        self._table.cellDoubleClicked.connect(lambda row, _col: self._open_folder(row))
        layout.addWidget(self._table, 1)

        footer = QHBoxLayout()
        self._previous = self._button(footer, tr("common.previous"), lambda: self._change_page(-PAGE_SIZE))
        self._next = self._button(footer, tr("common.next"), lambda: self._change_page(PAGE_SIZE))
        self._page_label = QLabel()
        footer.addWidget(self._page_label)
        footer.addStretch()
        self._cancel = self._button(footer, _tr("cancel"), self.reject)
        self._apply = self._button(footer, _tr("apply"), self.accept)
        self._apply.setProperty("primary", True)
        layout.addLayout(footer)
        self._label(layout, _tr("limits"))

        self._session = _PreviewSession(cfg)
        self.destroyed.connect(self._session.stop)
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self._receive)
        self._timer.start()
        self._set_controls()

    @staticmethod
    def _label(layout: QVBoxLayout, text: str = "") -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        label.setVisible(bool(text))
        return label

    @staticmethod
    def _button(layout: QHBoxLayout, text: str, callback) -> QPushButton:
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _set_controls(self) -> None:
        page = self._page
        enabled = page is not None and not self._busy and not self._failed
        self._table.setEnabled(enabled)
        self._apply.setEnabled(enabled)
        self._folders_button.setEnabled(enabled and not self._folders)
        self._files_button.setEnabled(enabled and (self._folders or self._folder is not None))
        self._open_button.setEnabled(enabled and self._folders and self._table.currentRow() >= 0)
        self._previous.setEnabled(enabled and page.offset > 0)
        self._next.setEnabled(enabled and page.offset + len(page.rows) < page.row_count)

    def _request(self, folders: bool, folder: str | None = None, offset: int = 0, *, change=None) -> None:
        if self._busy or self._failed:
            return
        self._folders, self._folder = folders, folder
        self._busy = True
        self._status.setText(_tr("working"))
        self._status.show()
        self._set_controls()
        self._session.requests.put(("page", dict(folders=folders, folder=folder, offset=offset), change))

    def _change_page(self, delta: int) -> None:
        self._request(self._folders, self._folder, self._page.offset + delta)

    def _open_folder(self, row: int | None = None) -> None:
        if not self._folders or self._busy or self._page is None:
            return
        row = self._table.currentRow() if row is None else row
        if 0 <= row < len(self._page.rows):
            self._request(False, self._page.rows[row].path)

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if not self._busy and self._page is not None and item.column() == 0:
            row = self._page.rows[item.row()]
            self._request(self._folders, self._folder, self._page.offset,
                          change=(row.path, self._folders, item.checkState() == Qt.CheckState.Checked))

    def _receive(self) -> None:
        while True:
            try:
                message, value = self._session.results.get_nowait()
            except Empty:
                if self._page is None and not self._failed:
                    files, folders = self._session.progress
                    if files or folders:
                        self._status.setText(_tr("progress", files=files, folders=folders))
                return
            if message == "page":
                self._show_page(value)
            elif message == "apply":
                self.excluded_paths = value
                self.done(QDialog.DialogCode.Accepted)
                return
            else:
                self._failed = True
                self._set_controls()
                self._cancel.setText(_tr("close"))
                self._status.setText(_tr("failed"))
                self._status.show()
                return

    @staticmethod
    def _row_status(row: PreviewRow) -> str:
        parts = [_tr(row.status)]
        if row.duplicate and row.duplicate != "history":
            parts.append(_tr(row.duplicate))
        if row.legacy:
            parts.append(_tr("legacy"))
        return " · ".join(parts)

    def _show_page(self, page: PreviewPage) -> None:
        self._page = page
        self._table.blockSignals(True)
        self._table.clearContents()
        self._table.clearSelection()
        self._table.setCurrentCell(-1, -1)
        self._table.setRowCount(len(page.rows))
        for index, row in enumerate(page.rows):
            include = QTableWidgetItem()
            if row.can_include:
                include.setFlags(include.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            else:
                include.setFlags(include.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                include.setToolTip(_tr("inherited"))
            state = Qt.CheckState.PartiallyChecked if row.partial else (
                Qt.CheckState.Checked if row.included else Qt.CheckState.Unchecked)
            include.setCheckState(state)
            self._table.setItem(index, 0, include)
            for column, text in ((1, row.path.encode("utf-8", "backslashreplace").decode("utf-8")),
                                 (2, "" if row.size is None else _size(row.size)),
                                 (3, self._row_status(row))):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self._table.setItem(index, column, cell)
        self._table.blockSignals(False)
        self._table.scrollToTop()
        self._page_label.setText(_tr("page", first=page.offset + 1 if page.rows else 0,
                                     last=page.offset + len(page.rows), total=page.row_count))
        status = []
        if not page.history_available:
            status.append(_tr("history_unavailable"))
        if self._folder:
            path = self._folder.encode("utf-8", "backslashreplace").decode("utf-8")
            status.append(_tr("folder_scope", path=path))
        self._status.setText("\n".join(status))
        self._status.setVisible(bool(status))
        self._total.setText(_tr("total", summary=_summary_text(page.summary)))
        self._total.show()
        self._folder_summary.setVisible(page.folder_summary is not None)
        if page.folder_summary is not None:
            self._folder_summary.setText(_tr("folder_total", summary=_summary_text(page.folder_summary)))
        self._show_estimate(page)
        self._busy = False
        self._set_controls()

    def _show_estimate(self, page: PreviewPage) -> None:
        if page.eta_seconds is not None:
            text = _tr("eta", duration=_duration(page.eta_seconds))
        else:
            text = _tr("eta_unknown" if page.has_work else "eta_no_work")
        if page.scratch_bytes is not None:
            text += "\n" + _tr("scratch", required=_size(page.scratch_bytes))
            if page.scratch_free is not None:
                text += " " + _tr("scratch_free", free=_size(page.scratch_free))
                if page.scratch_free < page.scratch_bytes:
                    text += " " + _tr("scratch_low")
        self._estimate.setText(text)
        self._estimate.show()

    def accept(self) -> None:
        if self._busy or self._failed:
            return
        self._busy = True
        self._set_controls()
        self._session.requests.put(("apply", None, None))

    def done(self, result: int) -> None:
        self._timer.stop()
        self._session.stop()
        super().done(result)
