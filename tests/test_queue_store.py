import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from tgupsend.core.db import QUEUE_PAGE_SIZE, InstallationBusyError, InstallationLock, SentFilesDB, read_queue_page


class TestQueueStore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "sent.db"
        self.db = SentFilesDB(self.db_path)

    def media(self, name, data=b"media"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def claim_file(self, path, destination="chat-a"):
        self.assertTrue(self.db.enqueue(path, destination))
        job = self.db.claim(destination)
        self.assertEqual(job.path, str(path))
        return job

    def begin_send(self, job, digest="content-digest"):
        self.assertTrue(self.db.update(job.id, "ready", digest=digest))
        self.assertTrue(self.db.update(job.id, "uploading"))

    def test_legacy_history_matches_exact_paths_only_and_stays_destination_scoped(self):
        exact = self.media("watch/clip_50%.mp4")
        other = self.media("copy/clip_50%.mp4")
        foreign_only = self.media("watch/video_50%.mp4")
        foreign = r"Z:\old\watch\videoX50Y.mp4"
        legacy = self.root / "legacy.db"
        with closing(sqlite3.connect(legacy)) as conn, conn:
            conn.execute("CREATE TABLE sent_files(file_hash TEXT PRIMARY KEY, file_path TEXT, sent_at TEXT)")
            conn.executemany("INSERT INTO sent_files VALUES (?, ?, ?)", [
                ("original", str(exact), "2021-07-04 12:00:00"),
                ("foreign", foreign, "2021-07-03 11:00:00"),
            ])
        db = SentFilesDB(legacy)

        self.assertEqual(db.enqueue_many([exact, other, foreign_only, other], "chat-a"), 2)
        self.assertEqual({job.path for job in db.list_jobs("chat-a")}, {str(other), str(foreign_only)})
        self.assertTrue(db.is_sent(exact, "chat-a"))
        self.assertTrue(db.all_folder_sent("chat-a", [exact] * 256))
        self.assertFalse(db.all_folder_sent("chat-a", [exact] * 256 + [foreign_only]))
        self.assertEqual(db.list_sent_paths(), [str(exact), foreign])
        self.assertEqual(db.list_recent()[0]["sent_at"], "2021-07-04 12:00:00")

        db = SentFilesDB(legacy)
        self.assertTrue(db.enqueue(exact, "chat-b"))
        self.assertFalse(db.is_sent(exact, "chat-b"))
        exact.write_bytes(b"a different generation")
        self.assertTrue(db.enqueue(exact, "chat-a"))
        self.assertFalse(db.is_sent(exact, "chat-a"))
        self.assertEqual(db.count(), 2)

    def test_older_history_without_hash_keeps_original_rows(self):
        path = self.media("older.mp4")
        legacy = self.root / "path-only.db"
        issued = "2004-03-02 01:00:00"
        with closing(sqlite3.connect(legacy)) as conn, conn:
            conn.execute("CREATE TABLE sent_files(file_path TEXT, sent_at TEXT, old_payload BLOB)")
            conn.execute("INSERT INTO sent_files VALUES (?, ?, ?)", (str(path), issued, b"\x00audit"))

        db = SentFilesDB(legacy)
        self.assertEqual(db.list_recent()[0]["sent_at"], issued)
        self.assertFalse(db.enqueue(path, "chat-a"))
        with closing(sqlite3.connect(legacy)) as conn:
            original = conn.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' AND sql LIKE '%old_payload%'",
            ).fetchone()
            self.assertIsNotNone(original)
            table = original[0].replace('"', '""')
            self.assertEqual(conn.execute(f'SELECT * FROM "{table}"').fetchall(), [(str(path), issued, b"\x00audit")])

    def test_populating_new_history_does_not_make_another_chat_skip_upload(self):
        path = self.media("photo.jpg")
        first = self.claim_file(path)
        self.begin_send(first)
        self.assertTrue(self.db.confirm(first.id, 17))
        self.assertTrue(self.db.is_sent(path, "chat-a"))
        self.assertFalse(self.db.enqueue(path, "chat-a"))
        self.assertTrue(self.db.enqueue(path, "chat-b"))
        self.assertFalse(self.db.is_sent(path, "chat-b"))
        self.assertIsNone(self.db.find_duplicate("chat-b", "content-digest", "different-job"))

    def test_claim_is_atomic_across_connections(self):
        path = self.media("video.mp4")
        self.assertTrue(self.db.enqueue(path, "chat-a"))
        peer = SentFilesDB(self.db_path)
        ready = Barrier(2)

        def compete(db):
            ready.wait(timeout=5)
            return db.claim("chat-a")

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = [pool.submit(compete, db) for db in (self.db, peer)]
            winners = [job for result in claims if (job := result.result(timeout=10)) is not None]
        self.assertEqual([(job.path, job.state, job.attempts) for job in winners], [(str(path), "validating", 1)])

    def test_retry_due_and_flood_wait_survive_pause_and_reopen(self):
        first = self.claim_file(self.media("retry.jpg"))
        later = time.time() + 600
        self.assertTrue(self.db.update(first.id, "retry", error="temporary", next_attempt=later))
        self.assertTrue(self.db.set_job_paused(first.id, True))
        self.assertIsNone(self.db.next_due("chat-a"))
        self.db.defer_destination("chat-a", later)
        self.db.defer_destination("chat-a", later - 30)

        db = SentFilesDB(self.db_path)
        db.recover("chat-a")
        self.assertEqual(db.flood_until("chat-a"), later)
        self.assertEqual(db.flood_until("chat-b"), 0.0)
        self.assertTrue(db.set_job_paused(first.id, False))
        self.assertEqual(db.next_due("chat-a"), later)
        self.assertEqual(db.job(first.id).error, "temporary")
        self.assertIsNone(db.claim("chat-a"))
        self.assertTrue(db.retry_job(first.id))
        self.assertEqual(db.claim("chat-a").attempts, 2)

    def test_new_generation_supersedes_precommit_work_not_ambiguous_delivery(self):
        path = self.media("video.mp4", b"first")
        obsolete = self.claim_file(path)
        self.assertTrue(self.db.update(obsolete.id, "compressing"))
        path.write_bytes(b"second generation")
        self.assertTrue(self.db.enqueue(path, "chat-a"))
        self.assertFalse(self.db.update(obsolete.id, "ready"))
        self.assertEqual(self.db.job(obsolete.id).state, "cancelled")

        uncertain = self.db.claim("chat-a")
        self.begin_send(uncertain)
        path.write_bytes(b"third generation replaces the bytes")
        self.assertTrue(self.db.enqueue(path, "chat-a"))
        self.db.recover("chat-a")
        self.assertEqual(self.db.job(uncertain.id).state, "ambiguous")
        self.assertFalse(self.db.retry_job(uncertain.id))
        self.assertFalse(self.db.cancel_job(uncertain.id))
        self.assertIsNone(self.db.next_due("chat-a"))
        self.assertIsNone(self.db.claim("chat-a"))
        self.assertTrue(self.db.confirm(uncertain.id, 31))
        self.assertFalse(self.db.is_sent(path, "chat-a"))
        latest = self.db.claim("chat-a")
        self.assertEqual(latest.size, path.stat().st_size)
        self.begin_send(latest)
        self.assertTrue(self.db.confirm(latest.id, 32))
        self.assertTrue(self.db.is_sent(path, "chat-a"))
        self.assertFalse(self.db.enqueue(path, "chat-a"))
        self.assertEqual(self.db.folder_status("chat-a", path.parent), {"sent": 1})
        self.assertEqual(self.db.queue_counts("chat-a"), {"cancelled": 1, "sent": 2})

    def test_confirmation_rolls_back_if_history_cannot_be_written(self):
        path = self.media("photo.jpg")
        job = self.claim_file(path)
        self.assertFalse(self.db.confirm(job.id, 22))
        self.begin_send(job)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("""CREATE TRIGGER refuse_history BEFORE INSERT ON sent_files
                            BEGIN SELECT RAISE(ABORT, 'history write refused'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.confirm(job.id, 22)
        self.assertFalse(self.db.is_sent(path))
        self.assertEqual(self.db.job(job.id).state, "uploading")
        self.assertIsNone(self.db.job(job.id).message_id)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DROP TRIGGER refuse_history")
        self.assertTrue(self.db.confirm(job.id, 22))
        self.assertTrue(self.db.confirm(job.id, 22))
        self.assertFalse(self.db.confirm(job.id, 23))
        self.assertEqual(self.db.find_duplicate("chat-a", "content-digest", "other-job"), (job.id, 22))

    def test_content_dedup_reuses_only_confirmed_matching_receipts(self):
        first = self.claim_file(self.media("original.jpg"))
        self.begin_send(first, digest="same-content")
        self.assertIsNone(self.db.find_duplicate("chat-a", "same-content", "unrelated-job"))
        self.assertTrue(self.db.confirm(first.id, 45))

        copy = self.claim_file(self.media("copy.jpg"))
        self.assertTrue(self.db.update(copy.id, "validating", digest="same-content"))
        self.assertFalse(self.db.confirm(copy.id, 46))
        self.assertEqual(self.db.find_duplicate("chat-a", "same-content", copy.id), (first.id, 45))
        self.assertTrue(self.db.confirm(copy.id, 45))
        self.assertTrue(self.db.is_sent(copy.path, "chat-a"))

    def test_split_manifest_survives_restart_without_resending_committed_parts(self):
        source = self.media("large.mp4")
        first = self.media("scratch/part-1.mp4", b"first part")
        second = self.media("scratch/part-2.mp4", b"another part")
        manifest = [(str(part), part.stat().st_size) for part in (first, second)]
        job = self.claim_file(source)
        with self.assertRaises(ValueError):
            self.db.set_parts(job.id, [(str(first), 1), manifest[1]])
        self.assertTrue(self.db.set_parts(job.id, manifest))
        with self.assertRaises(ValueError):
            self.db.set_parts(job.id, manifest[::-1])

        self.assertTrue(self.db.update(job.id, "ready", digest="source-content"))
        self.assertFalse(self.db.start_part(job.id, 1))
        self.assertFalse(self.db.reset_part(job.id, 0))
        self.assertTrue(self.db.start_part(job.id, 0))
        self.assertFalse(self.db.cancel_job(job.id))
        self.db.recover("chat-a")
        self.assertEqual(self.db.job(job.id).state, "ambiguous")
        self.assertTrue(self.db.confirm_part(job.id, 0, 51))
        self.assertFalse(self.db.is_sent(source))
        self.assertFalse(self.db.cancel_job(job.id))
        self.assertEqual(self.db.claim("chat-a").id, job.id)
        self.assertTrue(self.db.update(job.id, "ready"))
        self.assertFalse(self.db.start_part(job.id, 0))

        db = SentFilesDB(self.db_path)
        db.recover("chat-a")  # Crash after a receipt, before the next part starts.
        self.assertEqual(db.claim("chat-a").id, job.id)
        self.assertTrue(db.update(job.id, "ready"))
        self.assertTrue(db.start_part(job.id, 1))
        self.assertTrue(db.reset_part(job.id, 1))  # Transport verified nonacceptance.
        self.assertFalse(db.reset_part(job.id, 1))
        self.assertTrue(db.update(job.id, "permanent_failure", error="Telegram rejected part 2",
                                  diagnosis=("upload", "rejected", "DeliveryError")))
        self.assertEqual(db.retry_failed_batch("chat-a", [job.id], "reprocess"), ())
        self.assertEqual(db.retry_failed_batch("chat-a", [job.id]), (job.id,))
        self.assertEqual(db.claim("chat-a").id, job.id)
        self.assertTrue(db.update(job.id, "ready"))
        self.assertFalse(db.start_part(job.id, 0))
        self.assertTrue(db.start_part(job.id, 1))
        self.assertTrue(db.confirm_part(job.id, 1, 52))
        self.assertEqual(db.parts(job.id), [(0, *manifest[0], "sent", 51), (1, *manifest[1], "sent", 52)])
        self.assertEqual(db.job(job.id).message_id, 52)
        self.assertTrue(db.is_sent(source, "chat-a"))

    def test_read_only_queue_pages_can_find_old_failures_and_filter_literal_names(self):
        older = self.claim_file(self.media("Álbum/Clip_100%.webp"))
        self.db.update(older.id, "permanent_failure", error="Invalid image")
        paths = [self.media(f"other/{i}.png") for i in range(QUEUE_PAGE_SIZE + 2)]
        self.db.enqueue_many(paths, "chat-a")
        self.db.enqueue(self.media("unrelated.png"), "chat-b")
        page, total, snapshot = read_queue_page(str(self.db_path), "chat-a", 0, "", "", "")
        self.assertEqual(len(page), QUEUE_PAGE_SIZE)
        self.assertEqual(total, QUEUE_PAGE_SIZE + 3)
        self.assertEqual(snapshot["counts"]["permanent_failure"], 1)
        page, total, _ = read_queue_page(str(self.db_path), "chat-a", QUEUE_PAGE_SIZE, "", "", "")
        self.assertEqual((len(page), page[-1].id, total), (3, older.id, QUEUE_PAGE_SIZE + 3))
        page, total, _ = read_queue_page(str(self.db_path), "chat-a", 0, "CLIP_100%", "ÁLBUM", "permanent_failure")
        self.assertEqual(([job.id for job in page], total), ([older.id], 1))

    def test_batch_retry_only_requeues_present_uncommitted_current_failure(self):
        missing = self.media("missing.webp")
        changed = self.media("changed.webp")
        eligible = self.claim_file(self.media("eligible.webp"))
        self.db.update(eligible.id, "permanent_failure", error="Invalid image")
        missing_job = self.claim_file(missing)
        self.db.update(missing_job.id, "permanent_failure", error="Invalid image")
        missing.unlink()
        changed_job = self.claim_file(changed)
        self.db.update(changed_job.id, "permanent_failure", error="Invalid image")
        changed.write_bytes(b"new generation")
        uncertain = self.claim_file(self.media("ambiguous.webp"))
        self.begin_send(uncertain)
        self.db.update(uncertain.id, "ambiguous")
        foreign = self.claim_file(self.media("foreign.webp"), "chat-b")
        self.db.update(foreign.id, "permanent_failure")
        applied = self.db.retry_failed_batch(
            "chat-a", (missing_job.id, changed_job.id, eligible.id, uncertain.id, foreign.id, eligible.id),
        )
        self.assertEqual(applied, (eligible.id,))
        self.assertEqual(self.db.claim("chat-a").id, eligible.id)
        self.assertEqual(self.db.job(uncertain.id).state, "ambiguous")
        self.assertEqual(self.db.job(foreign.id).state, "permanent_failure")
        self.assertEqual(self.db.job(missing_job.id).state, "permanent_failure")
        self.assertEqual(self.db.job(changed_job.id).state, "permanent_failure")

    def test_recovery_batch_preserves_uncertain_delivery_and_can_ignore_without_deleting(self):
        unsafe = self.claim_file(self.media("uncertain.png"))
        self.begin_send(unsafe)
        self.assertTrue(self.db.update(unsafe.id, "ambiguous", error="No Telegram receipt",
                                       diagnosis=("upload", "unconfirmed", "DeliveryError")))
        bad = self.claim_file(self.media("corrupt.png"))
        self.assertTrue(self.db.update(bad.id, "permanent_failure", error="Cannot decode",
                                       diagnosis=("validation", "media", "InvalidMedia")))
        self.assertEqual(self.db.retry_failed_batch("chat-a", [unsafe.id, bad.id], "ignore"), (bad.id,))
        self.assertEqual(self.db.job(unsafe.id).state, "ambiguous")
        self.assertEqual(self.db.job(bad.id).state, "cancelled")
        self.assertTrue(Path(bad.path).is_file())
        self.assertIsNone(self.db.claim("chat-a"))

    def test_reprocess_clears_staging_and_digest_but_retry_preserves_them(self):
        first = self.claim_file(self.media("encoded.mp4"))
        part = self.media("parts/output.mp4", b"staged")
        self.assertTrue(self.db.update(first.id, "validating", digest="initial-digest"))
        self.assertTrue(self.db.set_parts(first.id, [(str(part), 6)]))
        self.assertTrue(self.db.update(first.id, "permanent_failure", error="Bad staging",
                                       diagnosis=("upload", "staging", "FileIssue")))
        self.assertEqual(self.db.retry_failed_batch("chat-a", [first.id]), (first.id,))
        self.assertEqual(self.db.claim("chat-a").id, first.id)
        self.assertEqual(self.db.job(first.id).digest, "initial-digest")
        self.assertTrue(self.db.parts(first.id))
        self.assertTrue(self.db.update(first.id, "permanent_failure", error="Bad staging again",
                                       diagnosis=("upload", "staging", "FileIssue")))
        self.assertEqual(self.db.retry_failed_batch("chat-a", [first.id], "reprocess", lambda *_: False), (first.id,))
        self.assertIsNone(self.db.job(first.id).digest)
        self.assertEqual(self.db.parts(first.id), [])
        self.assertTrue(Path(first.path).is_file())

    def test_lock_excludes_shared_database_or_session_across_processes(self):
        session = self.root / "sender"
        other_db = self.root / "different.db"
        other_session = self.root / "other.session"
        contender = """
import sys
from tgupsend.core.db import InstallationBusyError, InstallationLock
try:
    with InstallationLock(*sys.argv[1:]):
        pass
except InstallationBusyError:
    sys.exit(73)
"""

        def child(db, session_name):
            result = subprocess.run(
                [sys.executable, "-c", contender, str(db), str(session_name)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertIn(result.returncode, (0, 73), result.stderr)
            return result.returncode

        with InstallationLock(self.db_path, session):
            self.assertEqual(child(self.db_path, other_session), 73)
            self.assertEqual(child(other_db, session.with_suffix(".session")), 73)
            self.assertEqual(child(other_db, other_session), 0)
            with self.assertRaises(InstallationBusyError):
                InstallationLock(self.db_path, session).acquire()
        self.assertEqual(child(self.db_path, session), 0)

    def test_upload_checkpoint_lifecycle_validation_and_pruning(self):
        media = self.media("video.mp4", b"a" * 4096)
        stat_info = media.stat()
        now = time.time()
        bits = bytearray([0b00000101])
        self.db.save_upload_checkpoint(
            "op-1", str(media), stat_info.st_size, stat_info.st_mtime_ns,
            987654321, 1024, 4, bits, now,
        )
        loaded = self.db.load_upload_checkpoint(
            "op-1", str(media), stat_info.st_size, stat_info.st_mtime_ns,
            1024, 4, ttl=3600,
        )
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded[0], 987654321)
        self.assertEqual(bytes(loaded[1]), bytes(bits))

        # Size or mtime mismatch invalidates and deletes the checkpoint.
        self.assertIsNone(
            self.db.load_upload_checkpoint(
                "op-1", str(media), stat_info.st_size + 1, stat_info.st_mtime_ns,
                1024, 4, ttl=3600,
            )
        )
        self.assertIsNone(
            self.db.load_upload_checkpoint(
                "op-1", str(media), stat_info.st_size, stat_info.st_mtime_ns,
                1024, 4, ttl=3600,
            )
        )

        # Expired checkpoints are pruned and split-part checkpoints are cleared with the job.
        self.db.save_upload_checkpoint(
            "op-old", str(media), stat_info.st_size, stat_info.st_mtime_ns,
            111, 1024, 4, bits, now - 7200,
        )
        self.db.save_upload_checkpoint(
            "job-42", str(media), stat_info.st_size, stat_info.st_mtime_ns,
            222, 1024, 4, bits, now,
        )
        self.db.save_upload_checkpoint(
            "job-42-0", str(media), stat_info.st_size, stat_info.st_mtime_ns,
            333, 1024, 4, bits, now,
        )
        self.assertEqual(self.db.prune_upload_checkpoints(ttl=3600), 1)
        self.db.delete_job_upload_checkpoints("job-42")
        self.assertIsNone(
            self.db.load_upload_checkpoint("job-42", str(media), stat_info.st_size, stat_info.st_mtime_ns, 1024, 4, ttl=3600)
        )
        self.assertIsNone(
            self.db.load_upload_checkpoint("job-42-0", str(media), stat_info.st_size, stat_info.st_mtime_ns, 1024, 4, ttl=3600)
        )
