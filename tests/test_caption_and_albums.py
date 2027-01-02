"""Unit tests for safe caption templates, UTF-16 marker truncation, and photo album sending."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from telethon import functions, types

from tgupsend.core.client import TelegramMTProtoBot, truncate_caption_with_marker
from tgupsend.core.config import DEFAULT_CONFIG, render_caption_template, validate_config
from tgupsend.core.db import SentFilesDB, destination_key
from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestCaptionTemplatesAndAlbums(unittest.TestCase):
    def _base_cfg(self) -> dict:
        return {
            **DEFAULT_CONFIG,
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100111111111",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": "/tmp/watch",
        }

    def test_safe_caption_template_placeholders_and_unknown_literals(self):
        rendered = render_caption_template(
            "[{date}] {main_folder}/{subfolder} - {stem} ({size_mb} MB) {unknown} {{literal}}",
            main_folder="Trips",
            subfolder="2026",
            filename="sunset.jpg",
            stem="sunset",
            size_mb=12.34,
            date="2026-12-31",
        )
        self.assertEqual(rendered, "[2026-12-31] Trips/2026 - sunset (12.3 MB) {unknown} {{literal}}")
        self.assertEqual(validate_config(self._base_cfg() | {"caption_template": "{filename}", "group_photos_as_album": True}), [])

    def test_utf16_truncation_preserves_marker_with_astral_emojis(self):
        marker = "[tgupsend:abcdef123456]"
        long_emoji_caption = "🎬" * 700  # Each astral emoji is 2 UTF-16 code units (1400 units total)
        result = truncate_caption_with_marker(long_emoji_caption, marker, max_utf16_units=1024)
        self.assertTrue(result.endswith(marker))
        utf16_units = len(result.encode("utf-16-le")) // 2
        self.assertLessEqual(utf16_units, 1024)

    def test_send_photo_album_sends_multi_media_and_records_individual_receipts(self):
        sent_requests = []

        class FakeClient:
            def __init__(self):
                self.connected = True

            def is_connected(self):
                return self.connected

            async def connect(self):
                self.connected = True

            async def get_me(self):
                return types.User(id=123456, bot=True)

            async def get_input_entity(self, target):
                return types.InputPeerChannel(channel_id=abs(int(target)), access_hash=1)

            async def upload_file(self, source, *args, **kwargs):
                if hasattr(source, "read"):
                    source.read()
                return types.InputFile(id=1, parts=1, name="p.jpg", md5_checksum="")

            async def __call__(self, request):
                sent_requests.append(request)
                if isinstance(request, functions.messages.UploadMediaRequest):
                    return types.MessageMediaPhoto(photo=types.Photo(
                        id=1, access_hash=1, file_reference=b"", date=None, sizes=[], dc_id=1,
                    ))
                if isinstance(request, functions.messages.SendMultiMediaRequest):
                    updates = [
                        types.UpdateMessageID(id=100 + idx, random_id=entry.random_id)
                        for idx, entry in enumerate(request.multi_media)
                    ]
                    return types.Updates(updates=updates, users=[], chats=[], date=None, seq=0)
                raise AssertionError(f"Unexpected request: {request}")

            async def disconnect(self):
                self.connected = False

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = SentFilesDB(root / "sent.db")
            dest = destination_key(self._base_cfg())
            photos = []
            for idx in range(3):
                p = root / f"photo_{idx}.jpg"
                p.write_bytes(b"\xff\xd8\xff\xd9")
                photos.append(p)
            jobs = db.enqueue_jobs(photos, dest)
            claimed = [db.claim(dest) for _ in jobs]
            for job in claimed:
                self.assertIsNotNone(job)
                self.assertTrue(db.update(job.id, "ready"))
                self.assertTrue(db.update(job.id, "uploading"))

            album_items = [
                {
                    "path": job.path,
                    "caption": f"Photo {i}",
                    "operation_id": job.id,
                    "before_commit": lambda: None,
                }
                for i, job in enumerate(jobs)
            ]
            with patch("tgupsend.core.client.TelegramClient", return_value=FakeClient()):
                bot = TelegramMTProtoBot("123456:SAMPLE", "-100111111111", 987654, "abcdef")
                self.addCleanup(bot.close)
                receipts = bot.send_photo_album(album_items, chat_id="-100111111111", topic_id=42)

            self.assertEqual(len(receipts), 3)
            for job in jobs:
                self.assertIn(job.id, receipts)
                self.assertTrue(db.confirm(job.id, receipts[job.id]))
                self.assertEqual(db.job(job.id).state, "sent")
            multi_reqs = [r for r in sent_requests if isinstance(r, functions.messages.SendMultiMediaRequest)]
            self.assertEqual(len(multi_reqs), 1)
            self.assertEqual(len(multi_reqs[0].multi_media), 3)
            self.assertIsNotNone(multi_reqs[0].reply_to)
            self.assertEqual(multi_reqs[0].reply_to.reply_to_msg_id, 42)

    def test_settings_dialog_loads_and_persists_caption_and_album_options(self):
        self.addCleanup(set_language, get_language())
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._base_cfg() | {
                "watch_folder": tmp,
                "caption_template": "{main_folder} - {filename}",
                "group_photos_as_album": True,
                "language": "en",
            }
            dialog = SettingsDialog(cfg)
            self.addCleanup(dialog.close)
            self.assertEqual(dialog.input_caption_template.text(), "{main_folder} - {filename}")
            self.assertTrue(dialog.chk_group_album.isChecked())

            dialog.input_caption_template.setText("{stem} ({size_mb} MB)")
            dialog.chk_group_album.setChecked(False)
            data = dialog.get_config_dict()
            self.assertEqual(data["caption_template"], "{stem} ({size_mb} MB)")
            self.assertFalse(data["group_photos_as_album"])


if __name__ == "__main__":
    unittest.main()
