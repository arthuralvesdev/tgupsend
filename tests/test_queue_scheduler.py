"""Queue policy, restart and indexed dispatch regressions against SQLite."""

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from tgupsend.core.config import PathExclusions
from tgupsend.core.db import SentFilesDB

DESTINATION = "dest"


class QueueSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = SentFilesDB(self.root / "queue.db")

    def add(self, folder, *names):
        directory = self.root / folder
        directory.mkdir(exist_ok=True)
        paths = [directory / name for name in names]
        for path in paths:
            path.write_bytes(b"source")
        return self.db.enqueue_jobs(paths, DESTINATION, needs_encoding=lambda path, _: path.endswith(".mp4"))

    def delivery(self, mode):
        return self.db.claim_delivery(DESTINATION, mode)

    def finish(self, job):
        self.assertTrue(self.db.update(job.id, "ready"))
        self.assertTrue(self.db.update(job.id, "uploading"))
        self.assertTrue(self.db.confirm(job.id, int(job.id[:6], 16) + 1))

    def test_strict_folder_head_and_order_survive_reopen(self):
        first, = self.add("a", "one.jpg")
        other, = self.add("b", "other.jpg")
        video, later = self.add("a", "two.mp4", "three.jpg")
        self.assertEqual(self.delivery("folder").job.id, first.id)
        self.finish(first)
        self.assertTrue(self.db.set_job_priority(DESTINATION, other.id, 10))
        self.db = SentFilesDB(self.db.db_file)
        # Direct files in the active folder go before compression items even when discovered later.
        self.assertEqual(self.delivery("folder").job.id, later.id)
        self.finish(later)
        waiting = self.delivery("folder")
        self.assertEqual((waiting.reason, waiting.path), ("encoding", video.path))
        claim = self.db.claim(DESTINATION, encoding=True, mode="folder")
        self.assertEqual(claim.id, video.id)
        self.assertTrue(self.db.set_parts(video.id, [(video.path, video.size)]))
        self.assertEqual(self.delivery("folder").job.id, video.id)
        self.assertTrue(self.db.update(video.id, "ready"))
        self.assertTrue(self.db.start_part(video.id, 0))
        self.assertTrue(self.db.confirm_part(video.id, 0, 15))
        self.assertEqual(self.delivery("folder").job.id, other.id)

    def test_strict_folder_sends_direct_first_compression_last_and_isolates_encoding(self):
        # Folder A has a compression video enqueued BEFORE direct photos; Folder B has both direct and video.
        vid_a, photo_a1, photo_a2 = self.add("a", "01_big.mp4", "02_img.jpg", "03_img.jpg")
        photo_b, vid_b = self.add("b", "01_b.jpg", "02_b.mp4")

        # Parallel encoding inside active folder A is allowed while direct files of A are delivered.
        enc_a = self.db.claim(DESTINATION, encoding=True, mode="folder")
        self.assertEqual(enc_a.id, vid_a.id)
        # Encoder must NEVER claim Folder B's video while Folder A is still open.
        self.assertIsNone(self.db.claim(DESTINATION, encoding=True, mode="folder"))
        self.assertIsNone(self.db.next_encoding_due(DESTINATION, mode="folder"))

        # Even if vid_a finishes compressing (staged) while direct files remain in A, direct files of A go first.
        self.assertTrue(self.db.set_parts(vid_a.id, [(vid_a.path, vid_a.size)]))
        self.assertEqual(self.delivery("folder").job.id, photo_a1.id)
        self.finish(photo_a1)
        self.assertEqual(self.delivery("folder").job.id, photo_a2.id)
        self.finish(photo_a2)

        # Now only vid_a remains in Folder A; delivery sends vid_a and STILL never touches Folder B.
        self.assertIsNone(self.db.claim(DESTINATION, encoding=True, mode="folder"))
        self.assertEqual(self.delivery("folder").job.id, vid_a.id)
        self.assertTrue(self.db.update(vid_a.id, "ready"))
        self.assertTrue(self.db.start_part(vid_a.id, 0))
        self.assertTrue(self.db.confirm_part(vid_a.id, 0, 21))

        # As soon as Folder A completes, both delivery and encoding immediately advance to Folder B.
        self.assertIsNotNone(self.db.next_encoding_due(DESTINATION, mode="folder"))
        enc_b = self.db.claim(DESTINATION, encoding=True, mode="folder")
        self.assertEqual(enc_b.id, vid_b.id)
        self.assertEqual(self.delivery("folder").job.id, photo_b.id)
        self.finish(photo_b)
        self.assertEqual((self.delivery("folder").reason, self.delivery("folder").path), ("encoding", vid_b.path))
        self.assertTrue(self.db.set_parts(vid_b.id, [(vid_b.path, vid_b.size)]))
        self.assertEqual(self.delivery("folder").job.id, vid_b.id)

    def test_strict_folder_skips_delayed_item_only_within_same_folder(self):
        # Folder A has a direct photo delayed on retry, another ready direct photo, and a ready compressed video.
        delayed_a, ready_direct_a, vid_a = self.add("a", "01_retry.jpg", "02_ready.jpg", "03_big.mp4")
        other_b, = self.add("b", "01_other.jpg")

        # Claim delayed_a and move it to retry far in the future; mark vid_a as compressed & staged.
        self.assertEqual(self.delivery("folder").job.id, delayed_a.id)
        self.assertTrue(self.db.update(delayed_a.id, "ready"))
        self.assertTrue(self.db.update(delayed_a.id, "uploading"))
        self.assertTrue(self.db.update(delayed_a.id, "retry", error="temp", next_attempt=time.time() + 120))
        # Claim vid_a for encoding (parallel with direct uploads in A) and stage it.
        enc_a = self.db.claim(DESTINATION, encoding=True, mode="folder")
        self.assertEqual(enc_a.id, vid_a.id)
        self.assertTrue(self.db.set_parts(vid_a.id, [(vid_a.path, vid_a.size)]))

        # Ready direct photo in A dispatches immediately (does not stall on delayed_a).
        self.assertEqual(self.delivery("folder").job.id, ready_direct_a.id)
        self.finish(ready_direct_a)

        # Ready compressed video in A dispatches next (does not stall on delayed_a).
        self.assertEqual(self.delivery("folder").job.id, vid_a.id)
        self.assertTrue(self.db.update(vid_a.id, "ready"))
        self.assertTrue(self.db.start_part(vid_a.id, 0))
        self.assertTrue(self.db.confirm_part(vid_a.id, 0, 31))

        # Only delayed_a remains in A -> must WAIT for retry and NEVER cross into Folder B!
        wait = self.delivery("folder")
        self.assertIsNone(wait.job)
        self.assertEqual((wait.reason, wait.path), ("retry", delayed_a.path))

        # Once delayed_a becomes eligible and completes, Folder B starts.
        self.assertTrue(self.db.retry_job(delayed_a.id))
        self.assertEqual(self.delivery("folder").job.id, delayed_a.id)
        self.finish(delayed_a)
        self.assertEqual(self.delivery("folder").job.id, other_b.id)

    def test_strict_folder_direct_only_and_compression_only_and_paused_folder_isolation(self):
        direct_a1, direct_a2 = self.add("direct_only", "a1.jpg", "a2.jpg")
        comp_b, = self.add("compression_only", "b1.mp4")
        comp_c, = self.add("next_comp", "c1.mp4")

        # While direct_only is active, encoder must not touch compression_only or next_comp.
        self.assertIsNone(self.db.claim(DESTINATION, encoding=True, mode="folder"))
        self.assertIsNone(self.db.next_encoding_due(DESTINATION, mode="folder"))
        for job in (direct_a1, direct_a2):
            self.assertEqual(self.delivery("folder").job.id, job.id)
            self.finish(job)

        # Now compression_only is active; pausing it blocks both delivery and encoding from jumping to next_comp.
        self.assertEqual(self.delivery("folder").reason, "encoding")
        self.db.set_folder_paused(DESTINATION, comp_b.folder, True)
        self.assertEqual(self.delivery("folder").reason, "folder_paused")
        self.assertIsNone(self.db.claim(DESTINATION, encoding=True, mode="folder"))
        self.db.set_folder_paused(DESTINATION, comp_b.folder, False)

        # Unpaused: only comp_b is claimed for encoding, never comp_c.
        self.assertEqual(self.db.claim(DESTINATION, encoding=True, mode="folder").id, comp_b.id)
        self.assertIsNone(self.db.claim(DESTINATION, encoding=True, mode="folder"))
        self.assertTrue(self.db.set_parts(comp_b.id, [(comp_b.path, comp_b.size)]))
        self.assertEqual(self.delivery("folder").job.id, comp_b.id)
        self.assertTrue(self.db.update(comp_b.id, "ready"))
        self.assertTrue(self.db.start_part(comp_b.id, 0))
        self.assertTrue(self.db.confirm_part(comp_b.id, 0, 31))

        # After compression_only finishes, next_comp is immediately eligible for encoding.
        self.assertEqual(self.db.claim(DESTINATION, encoding=True, mode="folder").id, comp_c.id)

    def test_send_next_preserves_conversion_eligibility_and_does_not_override_pause(self):
        first, pending = self.add("a", "first.jpg", "pending.mp4")
        next_video, = self.add("b", "soon.mp4")
        self.assertTrue(self.db.set_job_priority(DESTINATION, next_video.id, 10))
        self.db.set_folder_paused(DESTINATION, next_video.folder, True)
        self.db = SentFilesDB(self.db.db_file)
        self.assertEqual(self.db.claim(DESTINATION, encoding=True).id, pending.id)
        self.assertEqual(self.delivery("productive").job.id, first.id)
        self.finish(first)
        self.db.set_folder_paused(DESTINATION, next_video.folder, False)
        self.assertEqual(self.db.claim(DESTINATION, encoding=True).id, next_video.id)
        self.assertTrue(self.db.set_parts(next_video.id, [(next_video.path, next_video.size)]))
        self.assertEqual(self.delivery("productive").job.id, next_video.id)
        self.assertEqual(self.db.job(next_video.id).priority, 0)

    def test_concurrent_conversion_handoffs_are_claimed_exactly_once(self):
        videos = self.add("a", "one.mp4", "two.mp4")
        gate = Barrier(len(videos))

        def stage(_: int):
            database = SentFilesDB(self.db.db_file)
            job = database.claim(DESTINATION, encoding=True)
            gate.wait(timeout=4)
            return database.set_parts(job.id, [(job.path, job.size)])

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(stage, range(2))), [True, True])
            claimed = list(pool.map(self.delivery, ["priority", "productive", "priority", "productive"]))
        self.assertCountEqual([result.job.id for result in claimed if result.job], [job.id for job in videos])

    def test_fairness_survives_reopen_and_explicit_next_is_one_shot(self):
        old, manual = self.add("old", "old.jpg", "manual.jpg")
        preferred = self.add("preferred", *(f"photo-{i}.jpg" for i in range(9)))
        self.db.prioritize_folder(DESTINATION, preferred[0].folder)
        for expected in preferred[:7]:
            self.assertEqual(self.delivery("priority").job.id, expected.id)
            self.finish(expected)
        self.db = SentFilesDB(self.db.db_file)
        self.assertTrue(self.db.set_job_priority(DESTINATION, manual.id, 10))
        self.assertEqual(self.delivery("priority").job.id, manual.id)
        self.finish(manual)
        self.assertEqual(self.delivery("priority").job.id, old.id)
        self.finish(old)
        self.assertEqual(self.delivery("priority").job.id, preferred[7].id)

    def test_restart_recovers_pauses_exclusions_and_flood_deadline(self):
        first, = self.add("one", "no.jpg")
        second, = self.add("two", "yes.jpg")
        self.db.set_queue_paused(DESTINATION, True)
        self.db.prepare_selection(DESTINATION, PathExclusions([first.folder]))
        deadline = time.time() + 42
        self.db.defer_destination(DESTINATION, deadline)
        self.db = SentFilesDB(self.db.db_file)
        self.assertEqual(self.delivery("productive").reason, "queue_paused")
        self.assertEqual(self.db.flood_until(DESTINATION), deadline)
        self.db.set_queue_paused(DESTINATION, False)
        self.assertEqual(self.delivery("productive").job.id, second.id)
        self.finish(second)
        self.assertIsNone(self.delivery("productive").job)
        self.db.prepare_selection(DESTINATION, PathExclusions())
        self.assertEqual(self.delivery("productive").job.id, first.id)

    def test_indexed_dispatch_and_paging_at_required_queue_sizes(self):
        from tgupsend.core.db import QUEUE_PAGE_SIZE, read_queue_page

        due = time.time() - 1
        for size in (1_000, 10_000, 50_000):
            with self.subTest(size=size):
                target = f"load-{size}"
                with self.db._connect(write=True) as conn:
                    conn.executemany("""INSERT INTO jobs(id,destination,path,folder,state,next_attempt,size,mtime_ns,encoding)
                        VALUES (?,?,?,?,'waiting',?,2000,1,?)""", (
                        (f"{target}-{i}", target, f"/folder-{i % 16}/{i}.mp4", f"/folder-{i % 16}", due,
                         "pending" if i % 2 == 0 else "direct") for i in range(size)
                    ))
                page, count, metrics = read_queue_page(self.db.db_file, target, 50, "", "", "")
                self.assertEqual((len(page), count, metrics["ready"], metrics["encoding_waiting"]),
                                 (QUEUE_PAGE_SIZE, size, size // 2, size // 2))
                served = [self.db.claim_delivery(target, "productive").job.id for _ in range(32)]
                self.assertEqual(served, [f"{target}-{i}" for i in range(1, 64, 2)])

    def test_continuous_work_cycles_do_not_starve_old_files_or_repeat_receipts(self):
        pending = self.add("archive", *(f"{i}.jpg" for i in range(24)))
        priority = self.root / "active"
        self.db.prioritize_folder(DESTINATION, str(priority))
        seen = set()
        for i in range(24 * 8):
            self.add("active", f"new-{i}.jpg")
            job = self.delivery("priority").job
            self.assertNotIn(job.id, seen)
            seen.add(job.id)
            self.finish(job)
        self.assertTrue({job.id for job in pending} <= seen)
        self.assertEqual(self.db.queue_snapshot(DESTINATION)["sent"], 24 * 8)

    def test_prune_missing_releases_deleted_folder_locks_and_allows_restoration(self):
        gone_a, gone_b = self.add("deleted_album", "one.jpg", "two.jpg")
        kept, = self.add("existing_album", "keep.jpg")
        # Simulate strict folder lock + failure + manual pin + folder pause on deleted_album.
        self.assertEqual(self.delivery("folder").job.id, gone_a.id)
        self.assertTrue(self.db.update(gone_a.id, "recoverable_failure", error="No such file"))
        self.db.prioritize_folder(DESTINATION, gone_a.folder)
        self.db.set_folder_paused(DESTINATION, gone_a.folder, True)
        self.assertEqual(self.delivery("folder").reason, "folder_paused")

        # Delete the entire folder from disk (saving bytes + mtime to test restoration later).
        saved_bytes = Path(gone_b.path).read_bytes()
        saved_stat = Path(gone_b.path).stat()
        for path in (gone_a.path, gone_b.path):
            Path(path).unlink()
        Path(gone_a.folder).rmdir()

        cancelled, affected = self.db.prune_missing(DESTINATION, [str(self.root)])
        self.assertCountEqual(cancelled, [gone_a.id, gone_b.id])
        self.assertIn(gone_a.folder, affected)
        self.assertEqual(self.db.job(gone_a.id).state, "cancelled")
        self.assertEqual(self.db.job(gone_b.id).state, "cancelled")
        self.assertEqual(self.db.folder_status(DESTINATION, gone_a.folder), {})
        self.assertEqual(self.db.folder_policy(DESTINATION, gone_a.folder, "priority"), (False, False, False))

        # Sequential delivery immediately unlocks and advances to existing_album.
        next_choice = self.delivery("folder")
        self.assertIsNotNone(next_choice.job)
        self.assertEqual(next_choice.job.id, kept.id)
        self.finish(kept)

        # If the deleted folder/file is restored with the exact same metadata, enqueue_jobs resurrects it.
        Path(gone_b.folder).mkdir()
        Path(gone_b.path).write_bytes(saved_bytes)
        import os
        os.utime(gone_b.path, ns=(saved_stat.st_atime_ns, saved_stat.st_mtime_ns))
        resurrected = self.db.enqueue_jobs([gone_b.path], DESTINATION)
        self.assertEqual([job.id for job in resurrected], [gone_b.id])
        self.assertEqual(self.db.job(gone_b.id).state, "waiting")

    def test_prune_missing_preserves_ambiguous_and_manual_cancellations(self):
        uncertain, manual = self.add("vanished", "uncertain.jpg", "manual.jpg")
        self.assertEqual(self.delivery("productive").job.id, uncertain.id)
        self.assertTrue(self.db.update(uncertain.id, "ready"))
        self.assertTrue(self.db.update(uncertain.id, "uploading"))
        self.assertTrue(self.db.update(uncertain.id, "ambiguous"))
        self.assertTrue(self.db.cancel_job(manual.id))
        saved_bytes = Path(manual.path).read_bytes()
        saved_stat = Path(manual.path).stat()
        for path in (uncertain.path, manual.path):
            Path(path).unlink()
        Path(uncertain.folder).rmdir()

        cancelled, _ = self.db.prune_missing(DESTINATION, [str(self.root)])
        self.assertEqual(cancelled, ())
        self.assertEqual(self.db.job(uncertain.id).state, "ambiguous")
        self.assertEqual(self.db.job(manual.id).state, "cancelled")

        # Manually cancelled files must never be resurrected if recreated with the same metadata.
        Path(manual.folder).mkdir()
        Path(manual.path).write_bytes(saved_bytes)
        import os
        os.utime(manual.path, ns=(saved_stat.st_atime_ns, saved_stat.st_mtime_ns))
        self.assertEqual(self.db.enqueue_jobs([manual.path], DESTINATION), [])
        self.assertEqual(self.db.job(manual.id).state, "cancelled")
