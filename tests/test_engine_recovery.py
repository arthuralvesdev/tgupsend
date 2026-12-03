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
from tgupsend.core.compressor import CompressionLimitError, VideoCompressor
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
        engine, await_event, events = self.engine(max_file_size_mb=1024 / MIB)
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
        good = self.media("other/good.png", pixel_png(5))

        def send(path, **kwargs):
            if path == unstable:
                raise DeliveryError("retry", "Temporary transport failure before dispatch")
            return self.receipt(path, **kwargs)

        self.deliver.side_effect = send
        self.enterContext(patch("tgupsend.core.engine.random.uniform", return_value=60))
        engine, await_event, _ = self.engine()
        self.stage(engine, unstable, good)

        retry = await_event(EventType.JOB_CHANGED, path=unstable, state="retry")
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
        first, await_first, _ = self.engine()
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
        first, await_first, _ = self.engine()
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
        second, await_second, _ = self.engine(db_file=snapshot)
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
