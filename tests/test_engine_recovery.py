"""Exercise the real scheduler and SQLite queue without a Telegram session or FFmpeg."""

import os
import sqlite3
import struct
import tempfile
import time
import unittest
import zlib
from contextlib import closing
from pathlib import Path
from threading import Condition, Event
from unittest.mock import Mock, patch

from tgupsend.core.client import DeliveryError, TelegramMTProtoBot
from tgupsend.core.compressor import CompressionError, CompressionLimitError, VideoCompressor
from tgupsend.core.db import read_recovery_history, read_recovery_page
from tgupsend.core.engine import UploaderEngine
from tgupsend.core.events import EventEmitter, EventType


DEADLINE = 10
MIB = 1024**2


def pixel_png(red, *, padding=0):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + (chunk(b"tEXt", b"Comment\x00" + b"x" * padding) if padding else b"")
        + chunk(b"IDAT", zlib.compress(bytes((0, red, 0, 0))))
        + chunk(b"IEND", b"")
    )


class EngineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.watch = self.root / "watch"
        self.watch.mkdir()
        self.cfg = {
            "watch_folders": [str(self.watch)],
            "db_file": str(self.root / "queue.db"),
            "telegram_session_name": str(self.root / "offline"),
            "bot_token": "0:offline",
            "chat_id": "0",
            "telegram_api_id": 0,
            "telegram_api_hash": "offline",
            "file_stable_seconds": 0.1,
            "file_stable_checks": 1,
            "delay_between_uploads": 0,
        }
        self.deliver = Mock(side_effect=self.receipt)
        self.reconcile = Mock(return_value=None)
        self.enterContext(patch.object(TelegramMTProtoBot, "__init__", return_value=None))
        self.enterContext(patch.object(TelegramMTProtoBot, "check_connection", return_value=True))
        self.enterContext(patch.object(TelegramMTProtoBot, "close", return_value=None))
        for method in ("send_photo", "send_document", "send_video"):
            self.enterContext(patch.object(TelegramMTProtoBot, method, self.deliver))
        self.enterContext(patch.object(TelegramMTProtoBot, "reconcile", self.reconcile))

    @staticmethod
    def receipt(path, *, before_commit, **kwargs):
        before_commit()
        return 73

    def engine(self, **overrides):
        events = EventEmitter()
        condition = Condition()
        received = []

        def record(event):
            with condition:
                received.append(event)
                condition.notify_all()

        def await_event(event_type, **fields):
            cursor = 0
            found = None

            def match():
                nonlocal cursor, found
                while cursor < len(received):
                    event = received[cursor]
                    cursor += 1
                    if event.type == event_type and all(event.get(k) == v for k, v in fields.items()):
                        found = event
                        return True
                return False

            with condition:
                self.assertTrue(condition.wait_for(match, DEADLINE), f"Missing {event_type}: {fields}")
            return found

        events.subscribe(record)
        engine = UploaderEngine(self.cfg | overrides, events)
        self.addCleanup(engine.stop)
        return engine, await_event, received

    def media(self, relative, contents):
        path = self.watch / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        timestamp = time.time() - 2
        os.utime(path, (timestamp, timestamp))
        return str(path)

    def stage(self, engine, *paths):
        self.assertTrue(engine.connect())
        self.assertEqual(engine.notify_many(list(paths)), len(paths))
        engine.start()

    def test_mixed_folder_is_partial_not_completed(self):
        good = self.media("mixed/good.png", pixel_png(1))
        failing = self.media("mixed/oversize.png", pixel_png(2, padding=1024))
        unrelated = self.media("other/another.png", pixel_png(3))
        engine, await_event, events = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        self.stage(engine, good, failing, unrelated)

        await_event(EventType.JOB_CHANGED, path=good, state="sent")
        await_event(EventType.JOB_CHANGED, path=failing, state="permanent_failure")
        mixed = str(Path(good).parent)
        await_event(EventType.FOLDER_STATUS, folder=mixed, status="partial",
                    counts={"sent": 1, "permanent_failure": 1})
        await_event(EventType.FOLDER_STATUS, folder=str(Path(unrelated).parent), status="completed",
                    counts={"sent": 1})
        await_event(EventType.QUEUE_STATUS, counts={"sent": 2, "permanent_failure": 1})
        engine.stop()
        self.assertFalse(any(
            e.get("folder") == mixed
            and (e.type == EventType.FOLDER_FINISHED
                 or (e.type == EventType.FOLDER_STATUS and e.get("status") == "completed"))
            for e in events
        ))
        self.assertCountEqual([call.args[0] for call in self.deliver.call_args_list], [good, unrelated])

    def test_delayed_retry_does_not_block_another_job(self):
        unstable = self.media("retry.png", pixel_png(4))

        def send(path, **kwargs):
            if path == unstable:
                raise DeliveryError("retry", "Temporary transport failure before dispatch")
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        self.enterContext(patch("tgupsend.core.engine.random.uniform", return_value=60))
        engine, await_event, _ = self.engine(upload_order="priority")
        self.stage(engine, unstable)

        retry = await_event(EventType.JOB_CHANGED, path=unstable, state="retry")
        good = self.media("other/good.png", pixel_png(5))
        engine.notify_many([good])
        sent = await_event(EventType.JOB_CHANGED, path=good, state="sent")
        self.assertLess(sent.timestamp, retry.get("next_attempt"))
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [unstable, good])
        self.assertFalse(engine.db.is_sent(unstable))
        self.assertTrue(engine.db.is_sent(good))

    def test_cancel_before_dispatch_and_resume_waiting_job_after_restart(self):
        cancelled = self.media("cancel.png", pixel_png(6))
        waiting = self.media("waiting.png", pixel_png(7))
        entered = Event()
        transport_cancelled = Event()

        def send(path, *, stop_event, **kwargs):
            if path == cancelled:
                entered.set()
                if not stop_event.wait(DEADLINE):
                    raise TimeoutError("The transport did not receive cancellation")
                transport_cancelled.set()
                raise InterruptedError
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        first, await_first, _ = self.engine(upload_order="folder")
        self.stage(first, cancelled, waiting)
        self.assertTrue(entered.wait(DEADLINE))
        pending = next(job for job in first.list_jobs() if job.path == waiting)
        self.assertEqual(pending.state, "waiting")
        active = await_first(EventType.JOB_CHANGED, path=cancelled, state="ready")
        first.pause()
        self.assertTrue(first.cancel_job(active.get("id")))
        self.assertTrue(transport_cancelled.wait(DEADLINE))
        await_first(EventType.JOB_CHANGED, path=cancelled, state="cancelled")
        first.stop()

        second, await_second, _ = self.engine()
        second.start()
        await_second(EventType.JOB_CHANGED, path=waiting, id=pending.id, state="waiting")
        await_second(EventType.DELIVERY_STATUS, reason="queue_paused")
        self.deliver.assert_called_once()
        second.resume()
        await_second(EventType.JOB_CHANGED, path=waiting, id=pending.id, state="sent")
        await_second(EventType.JOB_CHANGED, path=cancelled, id=active.get("id"), state="cancelled")
        second.stop()
        self.assertFalse(second.db.is_sent(cancelled))
        self.assertTrue(Path(cancelled).is_file())
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [cancelled, waiting])

    def test_crash_checkpoint_requires_positive_reconciliation_without_resend(self):
        original = self.media("pending.png", pixel_png(8))
        checkpoint = Event()
        queried = Event()

        def send(path, *, before_commit, stop_event, **kwargs):
            before_commit()
            if path != original:
                return 74
            checkpoint.set()
            if not stop_event.wait(DEADLINE):
                raise TimeoutError("The simulated in-flight RPC was not stopped")
            raise InterruptedError

        def no_receipt(operation_id):
            queried.set()
            return None

        self.deliver.side_effect = send
        self.reconcile.side_effect = no_receipt
        first, await_first, _ = self.engine(upload_order="priority")
        self.stage(first, original)
        self.assertTrue(checkpoint.wait(DEADLINE))
        uploading = await_first(EventType.JOB_CHANGED, path=original, state="uploading")
        operation_id = uploading.get("id")
        self.assertFalse(first.db.is_sent(original))
        self.assertFalse(first.cancel_job(operation_id))

        # A normal stop can record ambiguity itself; restart from a crash-consistent copy
        # captured during the RPC so startup must recover the durable checkpoint.
        snapshot = str(self.root / "crash.db")
        with closing(sqlite3.connect(first.db_path)) as live, closing(sqlite3.connect(snapshot)) as copy:
            live.backup(copy)
        first.stop()
        second, await_second, _ = self.engine(db_file=snapshot, upload_order="priority")
        second.start()
        await_second(EventType.JOB_CHANGED, path=original, id=operation_id, state="ambiguous")
        self.assertTrue(queried.wait(DEADLINE))
        good = self.media("independent.png", pixel_png(9))
        second.notify_many([good])
        await_second(EventType.JOB_CHANGED, path=good, state="sent")
        self.reconcile.assert_called_once_with(operation_id)
        self.assertEqual(second.db.job(operation_id).state, "ambiguous")
        self.assertFalse(second.db.is_sent(original))
        self.assertFalse(second.retry_job(operation_id))

        self.reconcile.side_effect = None
        self.reconcile.return_value = 29
        self.assertTrue(second.request_reconciliation(operation_id))
        await_second(EventType.UPLOAD_FINISHED, path=original, message_id=29)
        second.stop()
        self.assertTrue(second.db.is_sent(original))
        self.assertEqual(second.db.job(operation_id).message_id, 29)
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [original, good])

    def test_split_restart_dispatches_only_unconfirmed_pending_part(self):
        original = self.media("movie.mp4", b"input" * 300)
        self.enterContext(patch.object(
            VideoCompressor, "compress", side_effect=CompressionLimitError("limit", can_split=True)
        ))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))

        def split(path, *, work_root, **kwargs):
            work = Path(work_root)
            parts = [work / f"part-{i}.mp4" for i in range(3)]
            for i, part in enumerate(parts):
                part.write_bytes(bytes((i,)) * 100)
            return [str(part) for part in parts]

        def send(path, *, before_commit, **kwargs):
            before_commit()
            part = int(Path(path).stem.rpartition("-")[2])
            if part == 1:
                raise DeliveryError("ambiguous", "RPC outcome unknown")
            return 100 + part

        self.enterContext(patch.object(VideoCompressor, "split", side_effect=split))
        self.deliver.side_effect = send
        options = {"max_file_size_mb": 1024 / MIB, "split_oversize": True}
        first, await_first, _ = self.engine(**options)
        self.stage(first, original)
        ambiguous = await_first(EventType.JOB_CHANGED, path=original, state="ambiguous")
        first.stop()
        self.assertFalse(first.db.is_sent(original))
        unknown_part = self.deliver.call_args.kwargs["operation_id"]

        self.reconcile.return_value = 101
        second, await_second, _ = self.engine(**options)
        second.start()
        await_second(EventType.UPLOAD_FINISHED, path=original, message_id=102)
        second.stop()
        self.reconcile.assert_called_once_with(unknown_part)
        self.assertEqual(second.db.job(ambiguous.get("id")).message_id, 102)
        self.assertEqual([Path(call.args[0]).name for call in self.deliver.call_args_list],
                         ["part-0.mp4", "part-1.mp4", "part-2.mp4"])

    def test_productive_mode_uses_deterministic_due_order_across_folders(self):
        first = self.media("a/first.png", pixel_png(26))
        second = self.media("b/second.png", pixel_png(27))
        third = self.media("a/third.png", pixel_png(28))
        engine, await_event, _ = self.engine(upload_order="productive")
        self.stage(engine, first, second, third)
        await_event(EventType.UPLOAD_FINISHED, path=third)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [first, second, third])

    def test_live_mode_change_and_folder_pause_apply_after_current_upload(self):
        first = self.media("a/first.png", pixel_png(26))
        newer = self.media("a/newer.png", pixel_png(27))
        other = self.media("b/other.png", pixel_png(28))
        entered = Event()
        release = Event()

        def send(path, **kwargs):
            if path == first:
                entered.set()
                self.assertTrue(release.wait(DEADLINE))
                self.assertFalse(kwargs["stop_event"].is_set())
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        engine, await_event, _ = self.engine(upload_order="folder")
        self.addCleanup(release.set)
        self.stage(engine, first, newer, other)
        self.assertTrue(entered.wait(DEADLINE))
        self.assertTrue(engine.set_folder_paused(str(Path(first).parent), True))
        self.assertTrue(engine.set_upload_order("productive"))
        self.deliver.assert_called_once()
        release.set()
        await_event(EventType.UPLOAD_FINISHED, path=other)
        await_event(EventType.DELIVERY_STATUS, reason="folder_paused", path=newer)
        self.assertTrue(engine.set_folder_paused(str(Path(first).parent), False))
        await_event(EventType.UPLOAD_FINISHED, path=newer)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [first, other, newer])

    def test_priority_folder_uses_ready_work_and_returns_when_encoding_finishes(self):
        video = self.media("a/large.mp4", b"input" * 300)
        same = self.media("a/same.png", pixel_png(41))
        other = self.media("b/other.png", pixel_png(42))
        later = self.media("c/later.png", pixel_png(43))
        encoding, finish, uploading, finish_upload = (Event() for _ in range(4))

        def compress(_path, *, work_root, **kwargs):
            encoding.set()
            self.assertTrue(finish.wait(DEADLINE))
            output = Path(work_root) / "encoded.mp4"
            output.write_bytes(b"encoded")
            return str(output)

        def send(path, **kwargs):
            if path == other:
                uploading.set()
                self.assertTrue(finish_upload.wait(DEADLINE))
            return self.receipt(path, **kwargs)

        self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        self.enterContext(patch.object(VideoCompressor, "create_thumbnail", return_value=None))
        self.deliver.side_effect = send
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        self.addCleanup(finish.set)
        self.addCleanup(finish_upload.set)
        self.stage(engine, video, same, other, later)
        self.assertTrue(encoding.wait(DEADLINE))
        await_event(EventType.UPLOAD_FINISHED, path=same)
        self.assertTrue(uploading.wait(DEADLINE))
        await_event(EventType.DELIVERY_STATUS, reason="uploading", path=other, fallback=True)
        finish.set()
        await_event(EventType.COMPRESSION_FINISHED, path=video)
        finish_upload.set()
        await_event(EventType.UPLOAD_FINISHED, path=later)
        engine.stop()
        self.assertEqual([Path(call.args[0]).name for call in self.deliver.call_args_list],
                         ["same.png", "other.png", "encoded.mp4", "later.png"])

    def test_flood_wait_blocks_delivery_and_recovers_after_temporary_disconnect(self):
        a = self.media("a.png", pixel_png(44))
        b = self.media("b.png", pixel_png(45))
        global_wait = 0.5

        def send(path, **kwargs):
            if self.deliver.call_count == 1:
                raise DeliveryError("retry", "Flood wait", retry_after=global_wait)
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        self.enterContext(patch("tgupsend.core.engine.random.uniform", return_value=0))
        engine, await_event, _ = self.engine(upload_order="productive")
        self.stage(engine, a, b)
        wait = await_event(EventType.DELIVERY_STATUS, reason="flood")
        self.assertAlmostEqual(engine.db.flood_until(engine.destination), wait.get("deadline"), places=3)
        self.deliver.assert_called_once()
        await_event(EventType.DELIVERY_STATUS, reason="reconnecting")
        sent = await_event(EventType.UPLOAD_FINISHED, path=b)
        self.assertGreaterEqual(sent.timestamp, wait.get("deadline"))
        await_event(EventType.UPLOAD_FINISHED, path=a)
        engine.stop()

    def test_preview_exclusion_holds_existing_jobs_without_deleting_sources(self):
        included = self.media("yes/upload.png", pixel_png(46))
        excluded = self.media("no/keep.png", pixel_png(47))
        first, _, _ = self.engine()
        self.assertTrue(first.connect())
        self.assertEqual(first.notify_many([excluded, included]), 2)
        first.stop()
        second, await_event, _ = self.engine(excluded_paths=[str(Path(excluded).parent)])
        second.start()
        await_event(EventType.UPLOAD_FINISHED, path=included)
        await_event(EventType.QUEUE_STATUS, paused=1)
        second.stop()
        self.assertTrue(Path(excluded).is_file())
        self.deliver.assert_called_once()

    def test_sequential_finishes_current_folder_in_queue_order_before_next_folder(self):
        first = self.media("a/z.png", pixel_png(21))
        other = self.media("b/next.png", pixel_png(22))
        second = self.media("a/a.png", pixel_png(23))
        engine, await_event, _ = self.engine(upload_order="folder")
        self.stage(engine, first, other, second)

        await_event(EventType.UPLOAD_FINISHED, path=other)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [first, second, other])

    def test_sequential_waits_for_retry_before_advancing_to_next_folder(self):
        first = self.media("a/retry.png", pixel_png(24))
        other = self.media("b/next.png", pixel_png(25))

        def send(path, *, before_commit, **kwargs):
            if path == first and self.deliver.call_count == 1:
                raise DeliveryError("retry", "Temporary transport failure")
            return self.receipt(path, before_commit=before_commit)

        self.deliver.side_effect = send
        self.enterContext(patch("tgupsend.core.engine.random.uniform", return_value=60))
        engine, await_event, _ = self.engine(upload_order="folder")
        self.stage(engine, first, other)

        retry = await_event(EventType.JOB_CHANGED, path=first, state="retry")
        await_event(EventType.QUEUE_STATUS, counts={"retry": 1, "waiting": 1})
        self.assertTrue(engine.retry_job(retry.get("id")))
        await_event(EventType.UPLOAD_FINISHED, path=other)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [first, first, other])

    def test_startup_queues_all_encodes_and_stages_them_without_telegram(self):
        sources = [self.media(f"{i}/large.mp4", bytes([i]) * 1500) for i in range(3)]
        photo = self.media("photo.png", pixel_png(29))
        engine, await_event, events = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        attempts = []

        def compress(path, *, work_root, **kwargs):
            scan = [event for event in events if event.type == EventType.SCAN_FINISHED]
            self.assertEqual([event.get("pending") for event in scan], [4])
            attempts.append(path)
            if len(attempts) == 1:
                self.assertEqual(len(engine.list_jobs()), 4)
                raise CompressionLimitError("Invalid source")
            output = Path(work_root) / f"encoded-{Path(path).parent.name}.mp4"
            output.write_bytes(b"encoded")
            return str(output)

        encode = self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        self.enterContext(patch.object(VideoCompressor, "create_thumbnail", return_value=None))
        with patch.object(TelegramMTProtoBot, "check_connection", return_value=False):
            engine.start()
            await_event(EventType.QUEUE_STATUS, encoding_pending=0, upload_pending=3,
                        counts={"waiting": 3, "permanent_failure": 1})
            engine.stop()
        self.deliver.assert_not_called()
        self.assertCountEqual(attempts, sources)
        failed, *prepared = attempts
        self.assertEqual({job.path: job.state for job in engine.list_jobs()}[failed], "permanent_failure")

        restarted, await_restarted, _ = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        restarted.start()
        for path in [*prepared, photo]:
            await_restarted(EventType.UPLOAD_FINISHED, path=path)
        restarted.stop()
        self.assertEqual(encode.call_count, 3)
        self.assertCountEqual([Path(call.args[0]).name for call in self.deliver.call_args_list],
                              [*(f"encoded-{Path(path).parent.name}.mp4" for path in prepared), "photo.png"])

    def test_encoder_advances_while_sequential_delivery_is_busy(self):
        first = self.media("one/first.mp4", b"a" * 1500)
        second = self.media("one/second.mp4", b"c" * 1500)
        next_video = self.media("two/next.mp4", b"b" * 1500)
        photo = self.media("one/photo.png", pixel_png(30))
        unblock_first_encode, unblock_upload = Event(), Event()
        encoded_order: list[str] = []

        def compress(path, *, work_root, **kwargs):
            encoded_order.append(path)
            if path == first:
                self.assertTrue(unblock_first_encode.wait(DEADLINE))
            elif path == second:
                await_event(EventType.UPLOAD_STARTED, path=first)
            output = Path(work_root) / f"encoded-{Path(path).name}"
            output.write_bytes(b"encoded")
            return str(output)

        def send(path, *, before_commit, **kwargs):
            if Path(path).name == "encoded-first.mp4":
                self.assertTrue(unblock_upload.wait(DEADLINE))
            return self.receipt(path, before_commit=before_commit)

        self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        self.enterContext(patch.object(VideoCompressor, "create_thumbnail", return_value=None))
        self.deliver.side_effect = send
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB, upload_order="folder")
        self.addCleanup(unblock_first_encode.set)
        self.addCleanup(unblock_upload.set)
        self.stage(engine, first, second, next_video, photo)

        # Direct photo in folder "one" is delivered first while one/first.mp4 encodes in parallel.
        await_event(EventType.COMPRESSION_STARTED, path=first)
        await_event(EventType.UPLOAD_FINISHED, path=photo)
        self.assertEqual([Path(call.args[0]).name for call in self.deliver.call_args_list], ["photo.png"])
        self.assertNotIn(next_video, encoded_order)

        # Once one/first.mp4 starts uploading, encoder advances within folder "one" to one/second.mp4
        # and still never touches two/next.mp4.
        unblock_first_encode.set()
        await_event(EventType.COMPRESSION_FINISHED, path=second)
        jobs_mid = {job.path: job for job in engine.list_jobs()}
        self.assertEqual(jobs_mid[second].encoding, "staged")
        self.assertEqual(jobs_mid[next_video].encoding, "pending")
        self.assertNotIn(next_video, encoded_order)

        # After folder "one" finishes completely, engine immediately encodes and delivers two/next.mp4.
        unblock_upload.set()
        await_event(EventType.UPLOAD_FINISHED, path=next_video)
        engine.stop()
        self.assertEqual(encoded_order, [first, second, next_video])
        self.assertEqual([Path(call.args[0]).name for call in self.deliver.call_args_list],
                         ["photo.png", "encoded-first.mp4", "encoded-second.mp4", "encoded-next.mp4"])

    def test_small_file_is_sent_while_first_video_encodes_and_second_video_waits(self):
        first = self.media("first.mp4", b"a" * 1500)
        finish_first = Event()

        def compress(path, *, work_root, **kwargs):
            if path == first:
                self.assertTrue(finish_first.wait(DEADLINE))
            output = Path(work_root) / f"encoded-{Path(path).name}"
            output.write_bytes(b"encoded")
            return str(output)

        encode = self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        self.enterContext(patch.object(VideoCompressor, "create_thumbnail", return_value=None))
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        self.addCleanup(finish_first.set)
        self.stage(engine, first)

        await_event(EventType.COMPRESSION_STARTED, path=first)
        second = self.media("second.mp4", b"b" * 1500)
        photo = self.media("other/photo.png", pixel_png(11))
        engine.notify_many([second, photo])
        await_event(EventType.UPLOAD_FINISHED, path=photo)
        jobs = {job.path: job for job in engine.list_jobs()}
        self.assertEqual(jobs[first].state, "compressing")
        self.assertEqual(jobs[second].state, "waiting")
        self.deliver.assert_called_once()

        finish_first.set()
        await_event(EventType.UPLOAD_FINISHED, path=first)
        await_event(EventType.UPLOAD_FINISHED, path=second)
        engine.stop()
        self.assertEqual([call.args[0] for call in encode.call_args_list], [first, second])
        self.assertEqual([Path(call.args[0]).name for call in self.deliver.call_args_list],
                         ["photo.png", "encoded-first.mp4", "encoded-second.mp4"])
        self.assertTrue(all(job.state == "sent" and job.attempts == 1 for job in engine.list_jobs()))

    def test_cancelling_encode_does_not_cancel_concurrent_upload(self):
        movie = self.media("cancel.mp4", b"video" * 300)
        cancelled_encode = Event()
        finish_upload = Event()

        def compress(path, *, stop_event, **kwargs):
            self.assertTrue(stop_event.wait(DEADLINE))
            cancelled_encode.set()
            return None

        def send(path, *, before_commit, stop_event, **kwargs):
            self.assertTrue(finish_upload.wait(DEADLINE))
            self.assertFalse(stop_event.is_set())
            return self.receipt(path, before_commit=before_commit)

        self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.deliver.side_effect = send
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB, upload_order="priority")
        self.addCleanup(finish_upload.set)
        self.stage(engine, movie)

        job = await_event(EventType.JOB_CHANGED, path=movie, state="compressing")
        photo = self.media("other/upload.png", pixel_png(12))
        engine.notify_many([photo])
        await_event(EventType.UPLOAD_STARTED, path=photo)
        self.assertTrue(engine.cancel_job(job.get("id")))
        self.assertTrue(cancelled_encode.wait(DEADLINE))
        finish_upload.set()
        await_event(EventType.UPLOAD_FINISHED, path=photo)
        engine.stop()
        self.assertEqual(engine.db.job(job.get("id")).state, "cancelled")
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [photo])

    def test_oversize_compression_output_never_reaches_transport(self):
        original = self.media("source.mp4", b"input" * 300)

        def compress(path, *, work_root, **kwargs):
            output = Path(work_root) / "oversize.mp4"
            output.write_bytes(b"x" * 1025)
            return str(output)

        self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB)
        self.stage(engine, original)

        await_event(EventType.JOB_CHANGED, path=original, state="compressing")
        await_event(EventType.JOB_CHANGED, path=original, state="permanent_failure")
        engine.stop()
        self.deliver.assert_not_called()
        self.assertFalse(engine.db.is_sent(original))
        self.assertEqual(Path(original).read_bytes(), b"input" * 300)

    def test_reencoding_preserves_failure_history_and_records_the_receipt(self):
        original = self.media("recover.mp4", b"source" * 300)

        def compress(path, *, work_root, **kwargs):
            if encode.call_count == 1:
                raise CompressionLimitError("Cannot fit the current target")
            output = Path(work_root) / "encoded.mp4"
            output.write_bytes(b"valid staged contents")
            return str(output)

        encode = self.enterContext(patch.object(VideoCompressor, "compress", side_effect=compress))
        self.enterContext(patch.object(VideoCompressor, "get_video_metadata", return_value=None))
        self.enterContext(patch.object(VideoCompressor, "create_thumbnail", return_value=None))
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB)
        self.stage(engine, original)
        failure = await_event(EventType.JOB_CHANGED, path=original, state="permanent_failure")
        job_id = failure.get("id")
        pending, counts, _ = read_recovery_page(engine.db_path, engine.destination, "limit", 0, False)
        self.assertEqual(counts, {"limit": 1})
        self.assertEqual((pending[0]["stage"], pending[0]["error_type"]), ("encoding", "CompressionLimitError"))
        engine.stop()
        engine.start()
        self.assertEqual(engine.retry_failed_batch((job_id,), "reencode"), (job_id,))
        await_event(EventType.UPLOAD_FINISHED, path=original)
        engine.stop()

        self.assertEqual(Path(original).read_bytes(), b"source" * 300)
        self.assertEqual([e["kind"] for e in read_recovery_history(engine.db_path, engine.destination, job_id)],
                         ["failure", "reencode", "sent"])
        self.assertEqual(read_recovery_page(engine.db_path, engine.destination, "", 0, False)[0], [])
        self.assertEqual(read_recovery_page(engine.db_path, engine.destination, "", 0, True)[0][0]["attempts"], 2)

    def test_missing_scan_root_is_recoverable_without_blocking_another_root(self):
        missing = self.root / "restored"
        good = self.media("existing.png", pixel_png(31))
        engine, await_event, _ = self.engine(watch_folders=[str(missing), str(self.watch)], upload_order="folder")
        engine.start()
        await_event(EventType.UPLOAD_FINISHED, path=good)
        issues, _, _ = read_recovery_page(engine.db_path, engine.destination, "access", 0, False)
        issue, = issues
        self.assertEqual((issue["stage"], issue["path"]), ("scan", str(missing)))
        missing.mkdir()
        recovered = missing / "recovered.png"
        recovered.write_bytes(pixel_png(32))
        self.assertEqual(engine.retry_failed_batch((issue["id"],), "retry"), (issue["id"],))
        await_event(EventType.UPLOAD_FINISHED, path=str(recovered))
        engine.stop()
        self.assertEqual([e["kind"] for e in read_recovery_history(engine.db_path, engine.destination, issue["id"])],
                         ["failure", "retry", "resolved"])

    def test_automatic_encoding_retries_stop_and_preserve_every_failure(self):
        original = self.media("limited.mp4", b"source" * 300)
        encode = self.enterContext(patch.object(
            VideoCompressor, "compress", side_effect=CompressionError("Temporary FFmpeg failure", recoverable=True),
        ))
        self.enterContext(patch("tgupsend.core.engine.random.uniform", return_value=0))
        engine, await_event, _ = self.engine(max_file_size_mb=1024 / MIB)
        self.stage(engine, original)
        failure = await_event(EventType.JOB_CHANGED, path=original, state="recoverable_failure")
        engine.stop()
        self.assertEqual(encode.call_count, 8)
        history = read_recovery_history(engine.db_path, engine.destination, failure.get("id"))
        self.assertEqual([row["attempt"] for row in history], list(range(1, 9)))
        self.assertEqual({row["category"] for row in history}, {"encoder"})

    def test_initial_scan_persists_a_thousand_waiting_files(self):
        image = pixel_png(10)
        expected = {self.media(f"day-{i // 250}/photo-{i}.png", image) for i in range(1000)}
        self.media("day-0/Screens/ignored.png", image)
        self.media("day-0/notes.txt", b"unsupported")
        # Keep the jobs in their discovery quiet period without waiting for it to elapse.
        engine, await_event, _ = self.engine(file_stable_seconds=60)
        engine.start()
        await_event(EventType.SCAN_FINISHED, total=1000, skipped=0, pending=1000)
        await_event(EventType.QUEUE_STATUS, counts={"waiting": 1000})
        engine.stop()
        self.assertEqual({job.path for job in engine.list_jobs()}, expected)
        self.deliver.assert_not_called()

    def test_incomplete_sparse_and_empty_files_are_ignored_until_complete(self):
        empty = self.watch / "downloading-empty.mp4"
        empty.write_bytes(b"")
        sparse = self.watch / "downloading-sparse.mp4"
        with sparse.open("wb") as stream:
            stream.truncate(1024 * 1024)
            stream.seek(0)
            stream.write(b"partial-header")
        engine, await_event, _ = self.engine(file_stable_seconds=0.1)
        engine.start()
        await_event(EventType.SCAN_FINISHED)
        # Empty and sparse files must not be enqueued or marked permanent_failure.
        self.assertEqual(engine.list_jobs(), [])
        self.deliver.assert_not_called()

        # Once the download finishes (full non-sparse bytes), notifying discovers and uploads it.
        sparse.write_bytes(pixel_png(16))
        with patch.object(VideoCompressor, "validate_for_upload", return_value=True), \
             patch.object(VideoCompressor, "get_video_metadata", return_value=None), \
             patch.object(VideoCompressor, "create_thumbnail", return_value=None):
            engine.notify_many([str(sparse)])
            await_event(EventType.UPLOAD_FINISHED, path=str(sparse))
        engine.stop()
        self.assertEqual({job.state for job in engine.list_jobs()}, {"sent"})

    def test_already_queued_sparse_file_defers_to_waiting_without_failure(self):
        path = self.watch / "prequeued-sparse.mp4"
        with path.open("wb") as stream:
            stream.truncate(1024 * 1024)
            stream.seek(0)
            stream.write(b"partial")
        old = time.time() - 30
        os.utime(path, (old, old))
        engine, await_event, _ = self.engine(file_stable_seconds=0.1)
        engine._open()
        jobs = engine.db.enqueue_jobs([str(path)], engine.destination, stable_for=0)
        self.assertEqual(len(jobs), 1)
        engine.start()
        deferred = await_event(EventType.JOB_CHANGED, path=str(path), state="waiting")
        engine.stop()
        self.assertIsNone(deferred.get("error"))
        pending, counts, _ = read_recovery_page(engine.db_path, engine.destination, "all", 0, False)
        self.assertEqual(pending, [])
        self.assertEqual(counts, {})

    def test_rescan_unlocks_sequential_queue_blocked_on_deleted_folder(self):
        doomed = self.media("deleted_folder/first.png", pixel_png(51))
        other = self.media("next_folder/second.png", pixel_png(52))
        doomed_dir = str(Path(doomed).parent)

        engine, await_event, _ = self.engine(upload_order="folder")
        self.assertTrue(engine.connect())
        self.assertEqual(engine.notify_many([doomed, other]), 2)
        # Put the first folder in a blocked state (paused + failed) as happens before deletion.
        doomed_job = next(job for job in engine.list_jobs() if job.path == doomed)
        engine.db.set_folder_paused(engine.destination, doomed_dir, True)
        engine.db.prioritize_folder(engine.destination, doomed_dir)
        engine.start()
        await_event(EventType.DELIVERY_STATUS, reason="folder_paused", path=doomed)
        self.deliver.assert_not_called()

        # Delete the locked folder and trigger an explicit folder recheck.
        Path(doomed).unlink()
        Path(doomed_dir).rmdir()
        self.assertTrue(engine.rescan_folders())

        await_event(EventType.JOB_CHANGED, id=doomed_job.id, state="cancelled")
        await_event(EventType.FOLDER_STATUS, folder=doomed_dir, removed=True)
        await_event(EventType.UPLOAD_FINISHED, path=other)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [other])

    def test_file_deleted_mid_queue_cancels_immediately_without_retrying_or_blocking(self):
        vanished = self.media("album/vanished.png", pixel_png(53))
        remaining = self.media("album/remaining.png", pixel_png(54))
        album = str(Path(vanished).parent)
        engine, await_event, _ = self.engine(upload_order="folder")
        self.assertTrue(engine.connect())
        self.assertEqual(engine.notify_many([vanished, remaining]), 2)
        # Remove the first file before the engine starts processing it.
        Path(vanished).unlink()
        engine.start()
        await_event(EventType.JOB_CHANGED, path=vanished, state="cancelled")
        await_event(EventType.UPLOAD_FINISHED, path=remaining)
        await_event(EventType.FOLDER_STATUS, folder=album, status="completed", counts={"sent": 1})
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [remaining])

    def test_file_deleted_right_before_open_cancels_instead_of_retrying(self):
        first = self.media("race/first.png", pixel_png(55))
        vanished = self.media("race/vanished.png", pixel_png(56))
        final = self.media("race/final.png", pixel_png(57))

        def send(path, **kwargs):
            if path == first and Path(vanished).exists():
                Path(vanished).unlink()
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        engine, await_event, _ = self.engine(upload_order="folder")
        self.stage(engine, first, vanished, final)
        await_event(EventType.JOB_CHANGED, path=vanished, state="cancelled")
        await_event(EventType.UPLOAD_FINISHED, path=final)
        engine.stop()
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], [first, final])

    def test_upload_captions_include_main_folder_name(self):
        nested = self.media("author_a/VIDS & PPVs/clip.png", pixel_png(60))
        direct = self.media("author_b/photo.png", pixel_png(61))
        root_file = self.media("standalone.png", pixel_png(62))
        engine, await_event, _ = self.engine(upload_order="productive")
        self.stage(engine, nested, direct, root_file)
        for path in (nested, direct, root_file):
            await_event(EventType.UPLOAD_FINISHED, path=path)
        engine.stop()

        captions = {call.args[0]: call.kwargs["caption"] for call in self.deliver.call_args_list}
        self.assertEqual(captions[nested], "📁 author_a\nclip.png")
        self.assertEqual(captions[direct], "📁 author_b\nphoto.png")
        self.assertEqual(captions[root_file], f"📁 {self.watch.name}\nstandalone.png")
