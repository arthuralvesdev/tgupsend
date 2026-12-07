import math
import unittest

from tgupsend.core.queue_eta import QueueEstimator

MIB = 1024**2


class TestQueueEstimator(unittest.TestCase):
    def test_needs_samples_for_nonempty_stages_but_not_an_empty_queue(self):
        estimator = QueueEstimator()
        self.assertEqual(estimator.estimate({}, flood_seconds=30, delay=5), {
            "upload_avg_mbps": None,
            "encode_avg_mbps": None,
            "encode_eta": 0.0,
            "upload_eta": 0.0,
            "total_eta": 0.0,
        })
        pending = {"ready": 1, "ready_bytes": MIB, "encoding_waiting": 1, "encoding_bytes": MIB}
        result = estimator.estimate(pending)
        self.assertIsNone(result["encode_eta"])
        self.assertIsNone(result["upload_eta"])
        self.assertIsNone(result["total_eta"])

        estimator.record_encoding(MIB, MIB // 2, 4)
        result = estimator.estimate(pending)
        self.assertEqual(result["encode_eta"], 4)
        self.assertIsNone(result["upload_eta"])
        self.assertIsNone(result["total_eta"])

    def test_projected_output_size_allows_upload_eta_without_encoder_sample(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 1)
        result = estimator.estimate({"encoding_waiting": 2, "encoding_output_bytes": 3 * MIB}, delay=1)
        self.assertIsNone(result["encode_eta"])
        self.assertEqual(result["upload_eta"], 4)
        self.assertIsNone(result["total_eta"])
        self.assertIsNone(estimator.estimate({"ready": 1})["upload_eta"])

    def test_rates_in_mib_and_eta_keep_fractional_precision(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 0.8)
        estimator.record_encoding(3 * MIB, MIB, 2)
        result = estimator.estimate({"ready": 1, "ready_bytes": 123_456}, delay=4)
        self.assertEqual(result["upload_avg_mbps"], 1.25)
        self.assertEqual(result["encode_avg_mbps"], 1.5)
        self.assertAlmostEqual(result["total_eta"], 123_456 / (1.25 * MIB), places=12)

    def test_ready_uploads_hide_encoding_and_windows_hide_each_other(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 1)
        estimator.record_encoding(2 * MIB, MIB, 2)
        pending = {
            "ready": 2, "ready_bytes": 10 * MIB, "encoding_waiting": 1,
            "encoding_active": 1, "encoding_bytes": 4 * MIB, "upload_delay_remaining": 5,
        }
        result = estimator.estimate(pending, flood_seconds=3, delay=2)
        self.assertEqual(result["encode_eta"], 4)
        self.assertEqual(result["upload_eta"], 23)
        self.assertEqual(result["total_eta"], 23)

    def test_encoding_and_transfer_overlap_but_each_output_requires_its_encode(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 1)
        estimator.record_encoding(MIB, 2 * MIB, 6)
        pending = {"encoding_waiting": 2, "encoding_bytes": 2 * MIB}
        result = estimator.estimate(pending, delay=1)
        self.assertEqual(result["encode_eta"], 12)
        self.assertEqual(result["upload_eta"], 5)
        self.assertEqual(result["total_eta"], 14)
        # A single output cannot begin transferring until encoding finishes.
        result = estimator.estimate({"encoding_active": 1, "encoding_bytes": MIB}, delay=9)
        self.assertEqual(result["total_eta"], 8)

    def test_first_encoded_release_can_limit_a_slower_uploader(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 4)
        estimator.record_encoding(MIB, 2 * MIB, 2)
        pending = {"encoding_waiting": 2, "encoding_bytes": 2 * MIB}
        self.assertEqual(estimator.estimate(pending, delay=1)["total_eta"], 19)
        # A short flood window expires during the first encode; a long one
        # delays delivery but not encoding.
        self.assertEqual(estimator.estimate(pending, flood_seconds=1, delay=1)["total_eta"], 19)
        self.assertEqual(estimator.estimate(pending, flood_seconds=10, delay=1)["total_eta"], 27)

    def test_optional_progress_only_adjusts_encode_work_not_output_size(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 1)
        estimator.record_encoding(8 * MIB, 2 * MIB, 4, media_seconds=12)
        pending = {"encoding_active": 1, "encoding_bytes": 8 * MIB, "encoding_remaining_bytes": 2 * MIB}
        result = estimator.estimate(pending)
        self.assertEqual(result["encode_eta"], 1)
        self.assertEqual(result["upload_eta"], 2)
        self.assertEqual(result["total_eta"], 3)
        result = estimator.estimate(dict(pending, encoding_media_seconds=6, encoding_output_bytes=MIB))
        self.assertEqual(result["encode_eta"], 2)
        self.assertEqual(result["upload_eta"], 1)
        self.assertEqual(result["total_eta"], 3)

    def test_stalls_hide_etas_but_keep_measured_rates(self):
        estimator = QueueEstimator()
        estimator.record_upload(2 * MIB, 1)
        estimator.record_encoding(4 * MIB, MIB, 1)
        # A blocked job may not be in either runnable lane yet.
        for snapshot in ({}, {"ready": 1, "ready_bytes": MIB}):
            with self.subTest(snapshot=snapshot):
                result = estimator.estimate(snapshot, stalled=True)
                self.assertEqual(result["upload_avg_mbps"], 2)
                self.assertEqual(result["encode_avg_mbps"], 4)
                for field in ("encode_eta", "upload_eta", "total_eta"):
                    self.assertIsNone(result[field])

    def test_invalid_samples_are_ignored_and_outliers_do_not_erase_history(self):
        estimator = QueueEstimator()
        estimator.record_upload(MIB, 1)
        estimator.record_encoding(MIB, MIB // 2, 1)
        pending = {"encoding_active": 1, "encoding_bytes": MIB}
        for elapsed in (0, -1, math.nan, math.inf):
            estimator.record_upload(10 * MIB, elapsed)
            estimator.record_encoding(10 * MIB, 8 * MIB, elapsed)
        estimator.record_upload(0, 1)
        estimator.record_encoding(0, 8 * MIB, 1)
        result = estimator.estimate(pending)
        self.assertEqual(result["upload_avg_mbps"], 1)
        self.assertEqual(result["upload_eta"], 0.5)
        self.assertEqual(result["encode_eta"], 1)

        estimator.record_upload(MIB, 0.00001)
        estimator.record_encoding(MIB, 1, 10_000)
        result = estimator.estimate(pending)
        self.assertLess(result["upload_avg_mbps"], 1.5)
        self.assertGreater(result["encode_avg_mbps"], 0.7)
        self.assertGreater(result["total_eta"], 1)

    def test_sustained_throughput_change_updates_estimate(self):
        estimator = QueueEstimator()
        estimator.record_upload(4 * MIB, 1)
        for _ in range(20):
            estimator.record_upload(MIB, 2)
        result = estimator.estimate({"ready": 1, "ready_bytes": MIB})
        self.assertAlmostEqual(result["upload_avg_mbps"], 0.5, delta=0.01)
        self.assertAlmostEqual(result["total_eta"], 2, delta=0.02)
