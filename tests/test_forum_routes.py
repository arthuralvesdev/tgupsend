"""Unit tests for Telegram forum topics (topic_id) and per-folder routing (folder_routes)."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from telethon import functions, types

from tgupsend.core.client import TelegramMTProtoBot
from tgupsend.core.config import (
    DEFAULT_CONFIG,
    parse_topic_id,
    resolve_folder_route,
    validate_config,
)
from tgupsend.core.db import destination_key
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestForumTopicsAndFolderRoutes(unittest.TestCase):
    def _base_cfg(self) -> dict:
        return {
            **DEFAULT_CONFIG,
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100111111111",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": "/tmp/watch",
        }

    def test_topic_id_and_folder_routes_validation(self):
        cfg = self._base_cfg()
        self.assertEqual(validate_config(cfg), [])
        self.assertEqual(validate_config(cfg | {"topic_id": 42}), [])
        self.assertEqual(validate_config(cfg | {"topic_id": "77"}), [])
        self.assertTrue(any("topic_id" in err for err in validate_config(cfg | {"topic_id": 0})))
        self.assertTrue(any("topic_id" in err for err in validate_config(cfg | {"topic_id": -5})))
        self.assertTrue(any("topic_id" in err for err in validate_config(cfg | {"topic_id": "abc"})))
        self.assertTrue(any("topic_id" in err for err in validate_config(cfg | {"topic_id": True})))

        valid_routes = {"album_a": {"chat_id": "-100222222222", "topic_id": 99}}
        self.assertEqual(validate_config(cfg | {"folder_routes": valid_routes}), [])
        self.assertTrue(any("folder_routes" in err for err in validate_config(cfg | {"folder_routes": ["bad"]})))
        bad_topic_route = {"album_a": {"topic_id": -1}}
        self.assertTrue(any("topic_id" in err for err in validate_config(cfg | {"folder_routes": bad_topic_route})))

    def test_resolve_folder_route_matches_path_and_name_with_global_fallback(self):
        cfg = self._base_cfg() | {
            "topic_id": 10,
            "folder_routes": {
                "/tmp/watch/special": {"chat_id": "-100999999999", "topic_id": 55},
                "photos": {"topic_id": 88},
                "general_only": {"topic_id": None},
            },
        }
        self.assertEqual(resolve_folder_route(cfg, "/tmp/watch/other/clip.mp4"), ("-100111111111", 10))
        self.assertEqual(resolve_folder_route(cfg, "/tmp/watch/special/sub/a.jpg"), ("-100999999999", 55))
        self.assertEqual(resolve_folder_route(cfg, "/tmp/watch/photos/b.jpg"), ("-100111111111", 88))
        self.assertEqual(resolve_folder_route(cfg, "/tmp/watch/general_only/c.jpg"), ("-100111111111", None))

    def test_destination_key_is_backward_compatible_and_distinct_per_topic_and_chat(self):
        cfg = self._base_cfg()
        legacy_hash = hashlib.sha256(b"123456/-100111111111").hexdigest()
        self.assertEqual(destination_key(cfg), legacy_hash)
        self.assertEqual(destination_key(cfg | {"topic_id": None}), legacy_hash)

        key_topic_42 = destination_key(cfg | {"topic_id": 42})
        key_topic_99 = destination_key(cfg | {"topic_id": 99})
        key_other_chat = destination_key(cfg, chat_id="-100222222222", topic_id=42)
        self.assertNotEqual(key_topic_42, legacy_hash)
        self.assertNotEqual(key_topic_42, key_topic_99)
        self.assertNotEqual(key_topic_42, key_other_chat)

    def test_client_send_passes_input_reply_to_message_when_topic_id_set(self):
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
                return types.InputFile(id=1, parts=1, name="img.jpg", md5_checksum="")

            async def __call__(self, request):
                sent_requests.append(request)
                if isinstance(request, functions.messages.UploadMediaRequest):
                    return types.MessageMediaDocument(document=types.Document(
                        id=1, access_hash=1, file_reference=b"", date=None,
                        mime_type="image/jpeg", size=4, dc_id=1, attributes=[],
                    ))
                return types.UpdateShortSentMessage(id=777, pts=1, pts_count=1, date=None)

            async def disconnect(self):
                self.connected = False

        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "img.jpg"
            media.write_bytes(b"data")
            with patch("tgupsend.core.client.TelegramClient", return_value=FakeClient()):
                bot = TelegramMTProtoBot(
                    token="123456:SAMPLE",
                    chat_id="-100111111111",
                    api_id=987654,
                    api_hash="abcdef",
                    topic_id=42,
                )
                self.addCleanup(bot.close)
                msg_id = bot.send_document(str(media), "cap", operation_id="op-1", before_commit=lambda: None)
                self.assertEqual(msg_id, 777)
                # Override chat_id and topic_id per call
                msg_id2 = bot.send_document(
                    str(media), "cap2", operation_id="op-2", before_commit=lambda: None,
                    chat_id="-100222222222", topic_id=99,
                )
                self.assertEqual(msg_id2, 777)

        send_reqs = [req for req in sent_requests if isinstance(req, functions.messages.SendMediaRequest)]
        self.assertEqual(len(send_reqs), 2)
        self.assertIsInstance(send_reqs[0].reply_to, types.InputReplyToMessage)
        self.assertEqual(send_reqs[0].reply_to.reply_to_msg_id, 42)
        self.assertEqual(send_reqs[0].peer.channel_id, 100111111111)
        self.assertEqual(send_reqs[1].reply_to.reply_to_msg_id, 99)
        self.assertEqual(send_reqs[1].peer.channel_id, 100222222222)

    def test_settings_dialog_loads_and_persists_topic_id_and_folder_routes(self):
        cfg = self._base_cfg() | {
            "topic_id": 42,
            "folder_routes": {"album_a": {"chat_id": "-100222222222", "topic_id": 99}},
        }
        dialog = SettingsDialog(cfg)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.input_topic_id.text(), "42")
        self.assertEqual(dialog.table_folder_routes.rowCount(), 1)

        dialog.input_topic_id.setText("77")
        dialog.add_folder_route_row("album_b", "-100333333333", "105")
        data = dialog.get_config_dict()
        self.assertEqual(data["topic_id"], 77)
        self.assertEqual(
            data["folder_routes"],
            {
                "album_a": {"chat_id": "-100222222222", "topic_id": 99},
                "album_b": {"chat_id": "-100333333333", "topic_id": 105},
            },
        )
        self.assertEqual(parse_topic_id("77"), 77)


if __name__ == "__main__":
    unittest.main()
