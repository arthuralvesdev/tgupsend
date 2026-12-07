import hashlib
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from tgupsend.core.db import SentFilesDB, destination_key
from tgupsend.core.preview import PAGE_SIZE, open_preview


class TestLibraryPreview(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.library = root / "library"
        self.library.mkdir()
        self.db_path = root / "existing history.sqlite"
        self.cfg = {"watch_folder": str(self.library), "db_file": str(self.db_path), "chat_id": "-10011111"}

    def media(self, relative, payload=b"not decoded by the preview"):
        path = self.library / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        os.utime(path, (1_600_000_000, 1_600_000_000))
        return path

    def test_inventory_size_access_issues_and_scratch_without_a_history_database(self):
        ready = self.media("ready.jpg")
        recent = self.media("active.mp4")
        future = time.time() + 600
        os.utime(recent, (future, future))
        empty = self.media("empty.mp4", b"")
        unsupported = self.media("readme.txt")
        denied = self.media("denied.mp4")
        self.media("Screens/ignored.jpg")
        large_video, large_image = (self.media(path) for path in ("large.mp4", "large.jpg"))
        for path in (large_video, large_image):
            with path.open("r+b") as file:
                file.truncate(2 * 1024**2)
            os.utime(path, (1_600_000_000, 1_600_000_000))
        cfg = self.cfg | {"max_file_size_mb": 1, "target_size_mb": 0.75,
                          "watch_folders": [str(self.library), str(self.library / "missing")]}
        original_open = os.open

        def open_with_denial(path, *args, **kwargs):
            if path == str(denied):
                raise PermissionError(path)
            return original_open(path, *args, **kwargs)

        with patch("tgupsend.core.preview.os.open", side_effect=open_with_denial), open_preview(cfg, Event()) as preview:
            preview.scan()
            page = preview.page(folders=False)
            self.assertEqual({Path(row.path): row.status for row in page.rows}, {
                ready: "ready", recent: "recent", empty: "empty", unsupported: "unsupported",
                denied: "inaccessible", large_video: "encoding", large_image: "oversize",
            })
            self.assertEqual(page.summary.inaccessible_folders, 1)
            self.assertGreater(page.scratch_bytes, large_video.stat().st_size)
            self.assertIsNone(page.eta_seconds)
            preview.set_included(str(large_video), folder=False, included=False)
            self.assertIsNone(preview.page(folders=False).scratch_bytes)
        self.assertFalse(self.db_path.exists())

    def test_paged_selection_stays_exact_across_overlapping_roots_and_folder_prefixes(self):
        for number in range(PAGE_SIZE + 3):
            self.media(f"trip/clip-{number:03}.mp4")
        sibling = self.media("trip-longer/clip.mp4")
        actual = self.library / "trip"
        outside = self.library.parent / "not scanned"
        cfg = self.cfg | {"watch_folders": [str(self.library), str(actual)],
                          "excluded_paths": [str(actual), str(outside)]}
        with open_preview(cfg, Event()) as preview:
            preview.scan()
            first = preview.page(folders=False, folder=str(actual))
            second = preview.page(folders=False, folder=str(actual), offset=PAGE_SIZE)
            self.assertEqual(first.row_count, PAGE_SIZE + 3)
            self.assertEqual(first.summary.files, PAGE_SIZE + 4)
            self.assertEqual(first.folder_summary.included, 0)
            self.assertEqual([Path(row.path).name for row in second.rows],
                             [f"clip-{n:03}.mp4" for n in range(PAGE_SIZE, PAGE_SIZE + 3)])
            file = second.rows[0].path
            preview.set_included(file, folder=False, included=True)
            self.assertEqual(set(preview.excluded_paths()), {str(actual), str(outside)})
            preview.set_included(str(actual), folder=True, included=True)
            preview.set_included(file, folder=False, included=False)
            self.assertEqual(set(preview.excluded_paths()), {file, str(outside)})
            self.assertEqual(preview.page(folders=False, folder=str(actual)).folder_summary.included, PAGE_SIZE + 2)
            self.assertTrue(preview.page(folders=False, folder=str(sibling.parent)).rows[0].included)
            preview.set_included(str(actual), folder=True, included=False)
            self.assertEqual(set(preview.excluded_paths()), {str(actual), str(outside)})

    def test_exact_digest_and_delivery_history_do_not_guess_from_names_sizes_or_other_chats(self):
        sent = self.media("sent.mp4", b"the original bytes")
        known = self.media("known.mp4", sent.read_bytes())
        unknown = self.media("unknown.mp4", sent.read_bytes())
        db = SentFilesDB(self.db_path)
        destination = destination_key(self.cfg)
        digest = hashlib.sha256(sent.read_bytes()).hexdigest()
        db.enqueue(sent, destination)
        sent_job = db.claim(destination)
        self.assertEqual(sent_job.path, str(sent))
        db.update(sent_job.id, "ready", digest=digest)
        db.update(sent_job.id, "uploading")
        self.assertTrue(db.confirm(sent_job.id, 5))
        db.enqueue(known, destination)
        known_job = db.claim(destination)
        self.assertEqual(known_job.path, str(known))
        self.assertTrue(db.update(known_job.id, "ready", digest=digest))
        before = self.db_path.read_bytes()

        def inventory(cfg):
            with open_preview(cfg, Event()) as preview:
                preview.scan()
                return {Path(row.path): row.status for row in preview.page(folders=False).rows}

        self.assertEqual(inventory(self.cfg), {sent: "sent", known: "history_duplicate", unknown: "ready"})
        self.assertEqual(set(inventory(self.cfg | {"chat_id": "-10022222"}).values()), {"ready"})
        known.write_bytes(b"new generation")
        os.utime(known, (1_600_000_001, 1_600_000_001))
        self.assertEqual(inventory(self.cfg)[known], "ready")
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_hard_links_are_detected_without_content_hashes(self):
        source = self.media("recording.mp4")
        alias = self.library / "alias.mp4"
        try:
            os.link(source, alias)
        except (AttributeError, OSError) as exc:
            self.skipTest(f"Hard links unavailable: {exc}")
        copy = self.media("copy.mp4", source.read_bytes())
        with open_preview(self.cfg, Event()) as preview:
            preview.scan()
            rows = {Path(row.path): row.duplicate for row in preview.page(folders=False).rows}
            self.assertEqual(rows, {source: "alias", alias: "alias", copy: None})

    def test_legacy_path_history_is_a_hint_not_a_confirmed_generation(self):
        old = self.media("old.mp4")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("CREATE TABLE sent_files (file_path TEXT, sent_at TEXT)")
            conn.execute("INSERT INTO sent_files VALUES (?, '2021-01-01')", (str(old),))
        before = self.db_path.read_bytes()
        with open_preview(self.cfg, Event()) as preview:
            preview.scan()
            row, = preview.page(folders=False).rows
            self.assertTrue(row.legacy)
            self.assertEqual(row.status, "ready")
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_recorded_eta_updates_with_selection_and_does_not_use_other_chats(self):
        first = self.media("first.mp4", b"x" * 200)
        self.media("second.mp4", b"x" * 100)
        db = SentFilesDB(self.db_path)
        db.record_rates(destination_key(self.cfg), [("upload", 100, 100, 2.0)])
        with open_preview(self.cfg | {"delay_between_uploads": 5}, Event()) as preview:
            preview.scan()
            self.assertEqual(preview.page(folders=False).eta_seconds, 11)
            preview.set_included(str(first), folder=False, included=False)
            self.assertEqual(preview.page(folders=False).eta_seconds, 2)
        with open_preview(self.cfg | {"chat_id": "-10033333"}, Event()) as preview:
            preview.scan()
            self.assertIsNone(preview.page(folders=False).eta_seconds)

    def test_cancellation_interrupts_inventory_from_inside_a_folder(self):
        for number in range(20):
            self.media(f"{number}.mp4")
        cancel = Event()
        with open_preview(self.cfg, cancel) as preview:
            with self.assertRaises(InterruptedError):
                preview.scan(lambda *_: cancel.set())

    def test_dialog_returns_updated_exclusions_after_async_preview(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QTableWidget

        from tgupsend.core.i18n import get_language, set_language
        from tgupsend.gui.preview import LibraryPreviewDialog

        app = QApplication.instance() or QApplication([])
        self.addCleanup(app.processEvents)
        old_language = get_language()
        self.addCleanup(set_language, old_language)
        set_language("pt_BR")
        skip = self.media("skip.mp4")
        keep = self.media("keep.mp4")
        dialog = LibraryPreviewDialog(self.cfg | {"excluded_paths": [str(keep)]})
        self.addCleanup(dialog.reject)
        dialog.show()
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        apply = buttons["Aplicar seleção"]
        all_files = buttons["Todos os arquivos"]
        table = dialog.findChild(QTableWidget)

        def wait_for(predicate):
            deadline = time.monotonic() + 2
            while not predicate() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(predicate())

        wait_for(all_files.isEnabled)
        all_files.click()
        wait_for(lambda: table.rowCount() == 2 and apply.isEnabled())
        paths = {table.item(row, 1).text(): row for row in range(2)}
        item = table.item(paths[str(keep)], 0)
        self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
        item.setCheckState(Qt.CheckState.Checked)
        wait_for(apply.isEnabled)
        table.item(paths[str(skip)], 0).setCheckState(Qt.CheckState.Unchecked)
        wait_for(apply.isEnabled)
        apply.click()
        wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.excluded_paths, [str(skip)])
