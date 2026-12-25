import asyncio
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from telethon import errors
from telethon.tl import functions, types

from tgupsend.core.client import DeliveryError, TelegramMTProtoBot
from tgupsend.core.db import SentFilesDB


class FakeTelegram:
    def __init__(self):
        self.account = SimpleNamespace(id=12345, bot=True)
        self.connected = False
        self.connect_error = None
        self.destination = types.InputPeerChannel(42, 222)
        self.trace = []
        self.uploads = []
        self.big_parts = []
        self.part_handler = None
        self.staged = []
        self.sent = []
        self.history = []
        self.history_error = None
        self.stage_error = None
        self.send_response = lambda req: types.UpdateShort(types.UpdateMessageID(75, req.random_id), date=None)
        self.hang_upload = False
        self.hang_send = False
        self.hang_disconnect = False
        self.upload_started = threading.Event()
        self.upload_cancelled = threading.Event()
        self.disconnect_cancelled = threading.Event()

    def is_connected(self):
        return self.connected

    async def connect(self):
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    async def disconnect(self):
        if self.hang_disconnect:
            try:
                await asyncio.Event().wait()
            finally:
                self.disconnect_cancelled.set()
        self.connected = False

    async def get_me(self):
        return self.account

    async def get_input_entity(self, chat_id):
        return self.destination

    async def upload_file(self, source, *, part_size_kb, file_size=None, file_name=None, progress_callback=None):
        self.trace.append("upload")
        self.upload_started.set()
        if self.hang_upload:
            try:
                await asyncio.Event().wait()
            finally:
                self.upload_cancelled.set()
        data = source.read() if hasattr(source, "read") else Path(source).read_bytes()
        self.uploads.append((data, file_size, part_size_kb))
        if progress_callback is not None:
            progress_callback(len(data), len(data))
        return types.InputFile(len(self.uploads), 1, file_name or "thumb.jpg", "")

    async def __call__(self, request):
        if isinstance(request, functions.upload.SaveBigFilePartRequest):
            self.big_parts.append((request.file_id, request.file_part, request.file_total_parts, request.bytes))
            if self.part_handler is not None:
                return await self.part_handler(request)
            return True
        if isinstance(request, functions.messages.UploadMediaRequest):
            self.trace.append("stage")
            self.staged.append(request)
            if self.stage_error is not None:
                raise self.stage_error(request)
            if isinstance(request.media, types.InputMediaUploadedPhoto):
                return types.MessageMediaPhoto(photo=types.Photo(15, 16, b"photo-ref", None, [], 1))
            return types.MessageMediaDocument(document=types.Document(
                15, 16, b"video-ref", None, request.media.mime_type, 7, 1, request.media.attributes,
            ))
        if not isinstance(request, functions.messages.SendMediaRequest):
            raise AssertionError(f"Unexpected fake request: {type(request).__name__}")
        self.trace.append("send")
        self.sent.append(request)
        if self.hang_send:
            await asyncio.Event().wait()
        return self.send_response(request)

    async def iter_messages(self, peer, *, limit):
        if peer is not self.destination:
            raise AssertionError("History queried outside the destination")
        if self.history_error is not None:
            raise self.history_error
        for message in self.history[:limit]:
            yield message

    async def get_messages(self, peer, *, ids):
        if peer is not self.destination:
            raise AssertionError("Receipt queried outside the destination")
        return next((message for message in self.history if message.id == ids), None)


class TestTransport(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTelegram()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "media.jpg"
        self.file.write_bytes(b"payload")
        self.token = "12345:fake-secret-token"
        self.api_hash = "fake-api-secret"
        with patch("tgupsend.core.client.TelegramClient", return_value=self.fake):
            self.bot = TelegramMTProtoBot(self.token, -10042, 934, self.api_hash)
        self.addCleanup(self.bot.close)

    def checkpoint(self):
        self.fake.trace.append("checkpoint")

    def send(self, method="send_photo", **kwargs):
        return getattr(self.bot, method)(
            str(self.file), operation_id="one-stored-operation", before_commit=self.checkpoint, **kwargs,
        )

    def test_confirmed_rejection_preserves_operation_identity_until_retry(self):
        def flood_wait(req):
            raise errors.FloodWaitError(req, capture=63)

        self.fake.send_response = flood_wait
        caption = "📷" * 1024
        with self.assertRaises(DeliveryError) as raised:
            self.send(caption=caption)
        self.assertEqual((raised.exception.kind, raised.exception.retry_after), ("retry", 63))
        self.assertEqual(self.fake.trace, ["upload", "stage", "checkpoint", "send"])
        self.assertEqual(self.fake.uploads, [(b"payload", 7, 512)])
        first = self.fake.sent[0]
        self.assertIsInstance(first.media, types.InputMediaPhoto)
        self.assertLessEqual(len(first.message.encode("utf-16-le")) // 2, 1024)

        self.fake.send_response = lambda req: types.UpdateShortSentMessage(76, 1, 1, date=None)
        self.assertEqual(self.send(caption=caption), 76)
        second = self.fake.sent[1]
        self.assertNotEqual(first.random_id, 0)
        self.assertEqual(first.random_id, second.random_id)
        self.assertEqual(first.message, second.message)

    def test_never_falls_back_after_unknown_send_result(self):
        self.fake.send_response = lambda req: types.UpdatesTooLong()
        with self.assertRaises(DeliveryError) as raised:
            self.send()
        self.assertEqual(raised.exception.kind, "ambiguous")
        self.assertEqual(self.fake.trace, ["upload", "stage", "checkpoint", "send"])

    def test_confirmed_write_rejection_is_permanent(self):
        def forbidden(req):
            raise errors.ChatWriteForbiddenError(req)

        self.fake.send_response = forbidden
        with self.assertRaises(DeliveryError) as raised:
            self.send("send_document")
        self.assertEqual(raised.exception.kind, "permanent")
        self.assertEqual(self.fake.trace, ["upload", "checkpoint", "send"])

    def test_an_in_flight_send_deadline_is_ambiguous(self):
        self.fake.hang_send = True
        with patch.object(self.bot, "_RPC_TIMEOUT", 0.5), self.assertRaises(DeliveryError) as raised:
            self.send("send_document")
        self.assertEqual(raised.exception.kind, "ambiguous")
        self.assertEqual(self.fake.trace, ["upload", "checkpoint", "send"])

    def test_photo_fallback_is_staged_before_checkpoint_after_explicit_rejection(self):
        self.fake.stage_error = errors.PhotoInvalidDimensionsError
        self.assertEqual(self.send(), 75)
        self.assertEqual(self.fake.trace, ["upload", "stage", "checkpoint", "send"])
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertIsInstance(self.fake.sent[0].media, types.InputMediaUploadedDocument)
        self.assertIs(self.fake.sent[0].media.file, self.fake.staged[0].media.file)

    def test_video_keeps_streaming_attributes_and_thumb_during_staging(self):
        self.file = self.file.with_suffix(".mp4")
        self.file.write_bytes(b"video")
        thumb = self.file.with_suffix(".jpg")
        thumb.write_bytes(b"thumb")
        self.assertEqual(self.send("send_video", thumb_path=str(thumb), video_meta={
            "width": 640, "height": 480, "duration": 4.5,
        }), 75)
        self.assertEqual(self.fake.trace, ["upload", "upload", "stage", "checkpoint", "send"])
        self.assertIsInstance(self.fake.sent[0].media, types.InputMediaDocument)
        presented = self.fake.staged[0].media
        video = next(attr for attr in presented.attributes if isinstance(attr, types.DocumentAttributeVideo))
        self.assertEqual((video.w, video.h, video.duration, video.supports_streaming), (640, 480, 4.5, True))
        self.assertEqual(presented.thumb.name, "thumb.jpg")

    def test_exact_cap_rejects_all_routes_without_uploading_and_photo_threshold_is_separate(self):
        for method in ("send_photo", "send_video", "send_document"):
            with self.subTest(method=method), patch.object(self.bot, "MAX_FILE_BYTES", 6):
                with self.assertRaises(DeliveryError) as raised:
                    self.send(method)
                self.assertEqual(raised.exception.kind, "permanent")
        self.assertFalse(self.fake.trace)
        with patch.object(self.bot, "MAX_FILE_BYTES", 7), patch.object(self.bot, "MAX_PHOTO_BYTES", 6):
            self.assertEqual(self.send(), 75)
        self.assertEqual(self.fake.trace, ["upload", "checkpoint", "send"])
        self.assertIsInstance(self.fake.sent[0].media, types.InputMediaUploadedDocument)

    def test_checkpoint_failure_prevents_final_rpc_and_hides_exception_details(self):
        def fail_checkpoint():
            raise OSError("private disk path")

        with self.assertRaises(DeliveryError) as raised:
            self.bot.send_document(str(self.file), operation_id="one-stored-operation", before_commit=fail_checkpoint)
        self.assertEqual(raised.exception.kind, "retry")
        self.assertNotIn("private disk path", str(raised.exception))
        self.assertEqual(self.fake.trace, ["upload"])

    def test_stop_interrupts_an_upload_without_progress_callbacks(self):
        self.fake.hang_upload = True
        stop = threading.Event()
        with patch.object(self.bot, "_UPLOAD_TIMEOUT", 3), ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(self.send, "send_document", stop_event=stop)
            try:
                self.assertTrue(self.fake.upload_started.wait(2))
            finally:
                stop.set()
            with self.assertRaises(DeliveryError) as raised:
                result.result(timeout=2)
        self.assertEqual(raised.exception.kind, "cancelled")
        self.assertTrue(self.fake.upload_cancelled.wait(2))
        self.assertEqual(self.fake.trace, ["upload"])

    def test_precommit_stall_is_retryable_without_checkpoint(self):
        self.fake.hang_upload = True
        with (
            patch.object(self.bot, "_UPLOAD_IDLE_TIMEOUT", 0.1),
            patch.object(self.bot, "_UPLOAD_TIMEOUT", 3),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            result = executor.submit(self.send, "send_document")
            with self.assertRaises(DeliveryError) as raised:
                result.result(timeout=2)
        self.assertEqual(raised.exception.kind, "retry")
        self.assertTrue(self.fake.upload_cancelled.wait(2))
        self.assertEqual(self.fake.trace, ["upload"])

    def test_wrong_session_identity_blocks_media_and_does_not_log_secrets(self):
        for account in (SimpleNamespace(id=12345, bot=False), SimpleNamespace(id=99999, bot=True)):
            with self.subTest(account=account):
                self.fake.account = account
                with self.assertLogs("TelegramUploader", level="WARNING") as logs:
                    self.assertFalse(self.bot.check_connection())
                self.assertNotIn(self.token, "\n".join(logs.output))
                self.assertNotIn(self.api_hash, "\n".join(logs.output))
                with self.assertRaises(DeliveryError) as raised:
                    self.send("send_document")
                self.assertEqual(raised.exception.kind, "auth")
        self.assertFalse(self.fake.trace)

    def test_raw_connection_exception_is_not_logged(self):
        self.fake.connect_error = RuntimeError(f"failure with {self.token} and {self.api_hash}")
        with self.assertLogs("TelegramUploader", level="WARNING") as logs:
            self.assertFalse(self.bot.check_connection())
        self.assertNotIn(self.token, "\n".join(logs.output))
        self.assertNotIn(self.api_hash, "\n".join(logs.output))

    def test_reconcile_requires_the_exact_caption_marker_and_media(self):
        self.assertEqual(self.send(), 75)
        caption = self.fake.sent[0].message
        photo = types.MessageMediaPhoto(photo=types.Photo(15, 16, b"photo-ref", None, [], 1))
        self.fake.history = [
            types.Message(80, types.PeerChannel(42), None, f"{caption} extra", media=photo),
            types.Message(79, types.PeerChannel(42), None, caption),
            types.Message(75, types.PeerChannel(42), None, caption, media=photo),
        ]
        self.assertEqual(self.bot.reconcile("one-stored-operation"), 75)
        self.assertIsNone(self.bot.reconcile("unknown-operation"))
        self.fake.history_error = errors.BotMethodInvalidError(request=None)
        self.assertIsNone(self.bot.reconcile("one-stored-operation"))
        self.assertEqual(len(self.fake.sent), 1)

    def test_operator_receipt_must_match_exact_id_marker_and_destination(self):
        self.assertEqual(self.send(), 75)
        caption = self.fake.sent[0].message
        photo = types.MessageMediaPhoto(photo=types.Photo(15, 16, b"photo-ref", None, [], 1))
        self.fake.history_error = errors.BotMethodInvalidError(request=None)
        self.fake.history = [
            types.Message(77, types.PeerChannel(42), None, "different operation", media=photo),
            types.Message(76, types.PeerChannel(91), None, caption, media=photo),
            types.Message(75, types.PeerChannel(42), None, caption, media=photo),
        ]
        self.assertEqual(self.bot.reconcile("one-stored-operation", 75), 75)
        self.assertIsNone(self.bot.reconcile("one-stored-operation", 76))
        self.assertIsNone(self.bot.reconcile("one-stored-operation", 77))
        self.assertIsNone(self.bot.reconcile("one-stored-operation", 78))
        self.assertIsNone(self.bot.reconcile("one-stored-operation", 0))
        self.assertEqual(len(self.fake.sent), 1)

    def test_close_cancels_a_stalled_disconnect(self):
        self.fake.hang_disconnect = True
        with patch.object(self.bot, "_DISCONNECT_TIMEOUT", 0.1):
            self.bot.close()
        self.assertTrue(self.fake.disconnect_cancelled.is_set())
        self.assertFalse(self.bot._loop_thread.is_alive())
        with self.assertRaises(DeliveryError) as raised:
            self.send("send_document")
        self.assertEqual(raised.exception.kind, "cancelled")
        self.assertFalse(self.fake.trace)

    def test_big_file_uses_pipelined_workers_and_assembles_exact_parts(self):
        payload = b"".join(bytes([i % 251]) * 1024 for i in range(6)) + b"tail"
        self.file.write_bytes(payload)
        in_flight = 0
        max_in_flight = 0

        async def track_concurrency(req):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.02)
                return True
            finally:
                in_flight -= 1

        self.fake.part_handler = track_concurrency
        with (
            patch.object(self.bot, "_BIG_FILE_THRESHOLD", 2048),
            patch.object(self.bot, "PART_SIZE_BYTES", 1024),
        ):
            self.bot.upload_workers = 4
            self.assertEqual(self.send("send_document"), 75)

        self.assertGreaterEqual(max_in_flight, 2)
        self.assertEqual(len(self.fake.big_parts), 7)
        file_ids = {part[0] for part in self.fake.big_parts}
        self.assertEqual(len(file_ids), 1)
        assembled = b"".join(
            data for _, _, _, data in sorted(self.fake.big_parts, key=lambda item: item[1])
        )
        self.assertEqual(assembled, payload)
        uploaded = self.fake.sent[0].media.file
        self.assertIsInstance(uploaded, types.InputFileBig)
        self.assertEqual((uploaded.id, uploaded.parts, uploaded.name), (next(iter(file_ids)), 7, "media.jpg"))

    def test_big_file_resumes_from_checkpoint_and_clears_after_send(self):
        db = SentFilesDB(Path(self.temp.name) / "checkpoints.db")
        payload = b"".join(bytes([i + 1]) * 1024 for i in range(5))
        self.file.write_bytes(payload)
        fail_once = True

        async def drop_midway(req):
            nonlocal fail_once
            if fail_once and req.file_part == 2:
                fail_once = False
                raise ConnectionError("network drop")
            return True

        self.fake.part_handler = drop_midway
        self.bot.upload_workers = 1
        with (
            patch.object(self.bot, "_BIG_FILE_THRESHOLD", 2048),
            patch.object(self.bot, "PART_SIZE_BYTES", 1024),
        ):
            with self.assertRaises(DeliveryError) as raised:
                self.send("send_document", checkpoint_store=db)
            self.assertEqual(raised.exception.kind, "retry")
            first_file_id = self.fake.big_parts[0][0]
            self.assertEqual([p[1] for p in self.fake.big_parts], [0, 1, 2])

            self.fake.big_parts.clear()
            progress_events = []
            self.assertEqual(
                self.send(
                    "send_document",
                    checkpoint_store=db,
                    on_progress=lambda sent, total, speed, pct, bar: progress_events.append((sent, total, pct)),
                ),
                75,
            )
            # Parts 0 and 1 were already persisted; only parts 2, 3, 4 are uploaded on retry.
            self.assertEqual([p[1] for p in self.fake.big_parts], [2, 3, 4])
            self.assertTrue(all(p[0] == first_file_id for p in self.fake.big_parts))
            self.assertEqual(progress_events[0], (2048, 5120, 40))
            self.assertEqual(progress_events[-1], (5120, 5120, 100))

            # Checkpoint is removed once delivery succeeds.
            stat_info = self.file.stat()
            self.assertIsNone(
                db.load_upload_checkpoint(
                    "one-stored-operation", str(self.file), stat_info.st_size, stat_info.st_mtime_ns,
                    1024, 5, ttl=3600,
                )
            )

    def test_file_part_missing_invalidates_resumed_checkpoint(self):
        db = SentFilesDB(Path(self.temp.name) / "checkpoints.db")
        payload = b"x" * 4096
        self.file.write_bytes(payload)
        self.bot.upload_workers = 1
        fail_send = True

        def send_response(req):
            nonlocal fail_send
            if fail_send:
                fail_send = False
                raise errors.FilePartMissingError(req, capture=0)
            return types.UpdateShort(types.UpdateMessageID(75, req.random_id), date=None)

        self.fake.send_response = send_response
        with (
            patch.object(self.bot, "_BIG_FILE_THRESHOLD", 1024),
            patch.object(self.bot, "PART_SIZE_BYTES", 1024),
        ):
            with self.assertRaises(DeliveryError) as raised:
                self.send("send_document", checkpoint_store=db)
            self.assertEqual(raised.exception.kind, "retry")
            first_file_id = self.fake.big_parts[0][0]
            self.fake.big_parts.clear()

            # Retry must generate a fresh file_id and upload all 4 parts again.
            self.assertEqual(self.send("send_document", checkpoint_store=db), 75)
            self.assertEqual(len(self.fake.big_parts), 4)
            self.assertNotEqual(self.fake.big_parts[0][0], first_file_id)
