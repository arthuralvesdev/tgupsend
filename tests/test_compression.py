import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Timer
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tgupsend.core import compressor
from tgupsend.core.compressor import CompressionError, CompressionLimitError, VideoCompressor


MIB = 1024 ** 2


class TestCompression(unittest.TestCase):
    def setUp(self):
        sandbox = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = sandbox / "original.mp4"
        self.source.write_bytes(b"source")
        self.scratch = sandbox / "scratch"
        self.enterContext(patch.object(VideoCompressor, "TEMP_DIR", str(self.scratch)))
        self.enterContext(patch.object(VideoCompressor, "_file_size", side_effect=self.measure))
        self.enterContext(patch.object(compressor, "_run_process", side_effect=self.run_media_process))
        self.enterContext(patch.object(compressor.shutil, "disk_usage", return_value=SimpleNamespace(free=64 * 1024 * MIB)))
        self.outputs = iter([1999])
        self.encodes = []
        self.decoded = []
        self.fail_hardware = False
        self.fail_decode = False
        self.output_audio = 2
        self.output_video_duration = 2400

    def measure(self, path):
        return 5019 * MIB if path == self.source else int(path.read_text(encoding="ascii")) * MIB

    def run_media_process(self, cmd, **_kwargs):
        if cmd[0] == VideoCompressor.FFPROBE:
            original = Path(cmd[-1]) == self.source
            return json.dumps({
                "format": {"duration": "2400"},
                "streams": [
                    {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30/1",
                     "duration": "2400" if original else str(self.output_video_duration)},
                    *({"codec_type": "audio", "channels": index + 1, "sample_rate": "48000", "duration": "2400"}
                      for index in range(2 if original else self.output_audio)),
                ],
            })
        if "-encoders" in cmd:
            return " V....D h264_nvenc NVIDIA NVENC H.264 encoder\n"
        if "-c:v" in cmd:
            self.encodes.append(cmd)
            if self.fail_hardware and cmd[cmd.index("-c:v") + 1] == "h264_nvenc":
                raise compressor._ProcessFailed("Cannot initialize NVIDIA device")
            if cmd[-1].endswith(".mp4"):
                Path(cmd[-1]).write_text(str(next(self.outputs)), encoding="ascii")
            return ""
        self.decoded.append(self.measure(Path(cmd[cmd.index("-i") + 1])))
        if self.fail_decode:
            raise compressor._ProcessFailed("Error while decoding frame")
        return ""

    def compress(self, **kwargs):
        return VideoCompressor.compress(str(self.source), target_mb=1900, max_bytes=2000 * MIB, **kwargs)

    def test_5019_mib_source_never_accepts_2181_or_2009_mib_attempt(self):
        self.outputs = iter([2181, 2009, 1999])
        output = Path(self.compress(encoder="cpu"))
        self.addCleanup(VideoCompressor.cleanup_output, str(output))
        self.assertEqual(self.measure(output), 1999 * MIB)
        attempts = [cmd for cmd in self.encodes if cmd[-1].endswith(".mp4")]
        self.assertEqual(len(attempts), 3)
        rates = [int(cmd[cmd.index("-b:v") + 1].removesuffix("k")) for cmd in attempts]
        self.assertGreater(rates[0], rates[1])
        self.assertGreater(rates[1], rates[2])
        self.assertTrue(all(Path(cmd[cmd.index("-i") + 1]) == self.source for cmd in self.encodes))
        self.assertTrue(all("-vf" not in cmd for cmd in attempts))
        self.assertEqual(self.decoded, [1999 * MIB])
        VideoCompressor.cleanup_output(str(output))
        self.assertFalse(output.parent.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"source")

    def test_bounded_oversized_candidates_are_not_returned(self):
        self.outputs = iter([2181, 2009, 2001, 2001, 2001])
        with self.assertRaises(CompressionLimitError) as failure:
            self.compress(encoder="cpu")
        self.assertTrue(failure.exception.can_split)
        self.assertEqual(len([cmd for cmd in self.encodes if cmd[-1].endswith(".mp4")]), 5)
        self.assertEqual(self.decoded, [])
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_exact_hard_cap_is_accepted(self):
        self.outputs = iter([2000])
        output = self.compress(encoder="cpu")
        self.addCleanup(VideoCompressor.cleanup_output, output)
        self.assertEqual(self.measure(Path(output)), 2000 * MIB)

    def test_invalid_original_is_not_marked_eligible_to_split(self):
        self.fail_decode = True
        with self.assertRaises(CompressionError) as failure:
            VideoCompressor.compress(str(self.source), target_mb=0.015, encoder="cpu")
        self.assertFalse(failure.exception.can_split)
        self.assertEqual(self.encodes, [])

    def test_advertised_hardware_failure_restarts_on_cpu(self):
        self.fail_hardware = True
        labels = []
        output = self.compress(encoder="nvenc", on_progress=lambda _pct, _speed, label, _bar: labels.append(label))
        self.addCleanup(VideoCompressor.cleanup_output, output)
        self.assertEqual([cmd[cmd.index("-c:v") + 1] for cmd in self.encodes], ["h264_nvenc", "libx264", "libx264"])
        self.assertEqual([cmd[cmd.index("-pass") + 1] for cmd in self.encodes[1:]], ["1", "2"])
        self.assertEqual(self.measure(Path(output)), 1999 * MIB)
        self.assertTrue(any("NVIDIA NVENC" in label for label in labels))
        self.assertTrue(any("CPU (libx264)" in label for label in labels))

    def test_audio_loss_rejected_even_below_cap(self):
        self.output_audio = 1
        with self.assertRaisesRegex(CompressionError, "audio tracks") as failure:
            self.compress(encoder="cpu")
        self.assertFalse(failure.exception.can_split)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_shortened_video_rejected_even_with_full_audio_and_container_duration(self):
        self.output_video_duration = 2300
        with self.assertRaisesRegex(CompressionError, "video duration changed"):
            self.compress(encoder="cpu")
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_decoder_error_rejected_even_when_metadata_matches(self):
        self.fail_decode = True
        with self.assertRaisesRegex(CompressionError, "Strict decode failed") as failure:
            self.compress(encoder="cpu")
        self.assertFalse(failure.exception.can_split)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_insufficient_disk_is_recoverable_and_never_encoded(self):
        with patch.object(compressor.shutil, "disk_usage", return_value=SimpleNamespace(free=1024)):
            with self.assertRaisesRegex(CompressionError, "Not enough scratch space") as failure:
                self.compress(encoder="cpu")
        self.assertTrue(failure.exception.recoverable)
        self.assertFalse(failure.exception.can_split)
        self.assertEqual(self.encodes, [])
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_persistent_result_stays_on_requested_volume_and_preserves_unowned_files(self):
        root = self.source.parent / "job"
        root.mkdir()
        legacy = root / "legacy.mp4"
        legacy.touch()
        output = Path(self.compress(encoder="cpu", work_root=root))
        self.addCleanup(VideoCompressor.cleanup_output, str(output), work_root=root)
        self.assertEqual(output.parent.parent, root)
        VideoCompressor.cleanup_output(str(output))
        self.assertTrue(output.is_file())
        VideoCompressor.cleanup_output(str(output), work_root=root)
        self.assertEqual(list(root.iterdir()), [legacy])

    def test_orphan_cleanup_never_deletes_a_live_lease_or_legacy_paths(self):
        live = Path(self.compress(encoder="cpu"))
        self.addCleanup(VideoCompressor.cleanup_output, str(live))
        stale = VideoCompressor._new_scratch(None)
        compressor._release_scratch(stale)
        unowned = self.scratch / "video-legacy"
        unowned.mkdir()
        legacy = unowned / "compressed.mp4"
        legacy.touch()
        with patch.object(compressor.time, "time", return_value=time.time() + 8 * 24 * 3600):
            self.assertEqual(VideoCompressor.cleanup_orphans(), 1)
        self.assertTrue(live.is_file())
        self.assertTrue(legacy.is_file())
        self.assertFalse(stale.exists())

    def test_frame_sync_args_uses_vfr_for_modern_legacy_and_fallback_ffmpeg(self):
        self.addCleanup(compressor._frame_sync_args.cache_clear)

        compressor._frame_sync_args.cache_clear()
        with patch.object(compressor.subprocess, "run", return_value=SimpleNamespace(stdout=b"  -fps_mode  set\n")):
            self.assertEqual(compressor._frame_sync_args("ffmpeg-modern"), ("-fps_mode", "vfr"))

        compressor._frame_sync_args.cache_clear()
        with patch.object(compressor.subprocess, "run", return_value=SimpleNamespace(stdout=b"  -vsync  method\n")):
            self.assertEqual(compressor._frame_sync_args("ffmpeg-legacy"), ("-vsync", "2"))

        compressor._frame_sync_args.cache_clear()
        with patch.object(compressor.subprocess, "run", side_effect=OSError("missing")):
            self.assertEqual(compressor._frame_sync_args("ffmpeg-missing"), ("-fps_mode", "vfr"))

    def test_video_args_and_decode_use_vfr_while_split_uses_cfr(self):
        with patch.object(compressor, "_frame_sync_args", return_value=("-fps_mode", "vfr")):
            normal_args, _ = VideoCompressor._video_args(None, 1000, "", split=False)
            split_args, _ = VideoCompressor._video_args(None, 1000, "", split=True)
            self.assertEqual(normal_args[normal_args.index("-fps_mode"):normal_args.index("-fps_mode") + 2], ["-fps_mode", "vfr"])
            self.assertEqual(split_args[split_args.index("-fps_mode"):split_args.index("-fps_mode") + 2], ["-fps_mode", "cfr"])
            captured = []
            with patch.object(compressor, "_run_process", side_effect=lambda cmd, **_kw: captured.append(cmd) or ""):
                VideoCompressor._decode(self.source, None, None)
            self.assertEqual(captured[0][captured[0].index("-fps_mode"):captured[0].index("-fps_mode") + 2], ["-fps_mode", "vfr"])

        with patch.object(compressor, "_frame_sync_args", return_value=("-vsync", "2")):
            legacy_normal, _ = VideoCompressor._video_args(None, 1000, "", split=False)
            legacy_split, _ = VideoCompressor._video_args(None, 1000, "", split=True)
            self.assertEqual(legacy_normal[legacy_normal.index("-vsync"):legacy_normal.index("-vsync") + 2], ["-vsync", "2"])
            self.assertEqual(legacy_split[legacy_split.index("-vsync"):legacy_split.index("-vsync") + 2], ["-vsync", "1"])


class TestMediaProcesses(unittest.TestCase):
    def test_stop_interrupts_a_subprocess_that_writes_no_progress(self):
        stop = Event()
        timer = Timer(0.15, stop.set)
        timer.start()
        try:
            with self.assertRaises(compressor._Cancelled):
                compressor._run_process(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    timeout=3, stop_event=stop, progress_duration=30,
                )
        finally:
            timer.cancel()
            timer.join()

    @unittest.skipUnless(shutil.which(VideoCompressor.FFMPEG) and shutil.which(VideoCompressor.FFPROBE), "FFmpeg required")
    def test_split_keeps_two_audio_tracks_and_independent_playability(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        listing = subprocess.run(
            [VideoCompressor.FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, check=True, timeout=10,
        ).stdout
        if "libx264" not in listing:
            self.skipTest("libx264 required")
        source = root / "original.mkv"
        subprocess.run([
            VideoCompressor.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=400:sample_rate=48000", "-f", "lavfi", "-i", "sine=frequency=700:sample_rate=48000",
            "-t", "5", "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-c:v", "mpeg4", "-q:v", "4", "-c:a", "aac", str(source),
        ], check=True, capture_output=True, timeout=30)
        cap = MIB // 2
        work_root = root / "parts"
        result = VideoCompressor.split(str(source), target_mb=0.5, max_bytes=cap, encoder="cpu", work_root=work_root)
        self.assertGreaterEqual(len(result), 2)
        duration = 0.0
        for path in result:
            self.assertLessEqual(Path(path).stat().st_size, cap)
            self.assertTrue(VideoCompressor.validate_for_upload(path, max_bytes=cap))
            meta = VideoCompressor.get_video_metadata(path)
            self.assertEqual((meta["width"], meta["height"]), (320, 180))
            duration += meta["duration"]
            tracks = subprocess.run([
                VideoCompressor.FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "json", path,
            ], check=True, capture_output=True, text=True, timeout=10)
            self.assertEqual(len(json.loads(tracks.stdout)["streams"]), 2)
            VideoCompressor.cleanup_output(path, work_root=work_root)
        self.assertAlmostEqual(duration, VideoCompressor.get_video_metadata(str(source))["duration"], delta=0.5)
        self.assertEqual(list(work_root.iterdir()), [])

    @unittest.skipUnless(shutil.which(VideoCompressor.FFMPEG) and shutil.which(VideoCompressor.FFPROBE), "FFmpeg required")
    def test_static_webp_validates_and_truncation_is_reported(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        static = root / "static.webp"
        self._write_webp(static, "libwebp", 1)
        self.assertTrue(VideoCompressor.validate_image(str(static)))
        truncated = root / "truncated.webp"
        truncated.write_bytes(static.read_bytes()[:-2])
        with self.assertRaisesRegex(CompressionError, "Truncated WebP"):
            VideoCompressor.validate_image(str(truncated))
        unrelated = root / "misnamed.webp"
        unrelated.write_bytes(b"not a WebP")
        with self.assertRaisesRegex(CompressionError, "no RIFF/WebP header"):
            VideoCompressor.validate_image(str(unrelated))
        with self.assertRaises(CompressionError) as error:
            VideoCompressor.validate_image(str(root / "missing.webp"))
        self.assertTrue(error.exception.recoverable)

    @unittest.skipUnless(shutil.which(VideoCompressor.FFMPEG) and shutil.which(VideoCompressor.FFPROBE), "FFmpeg required")
    def test_animated_webp_validates_or_identifies_the_missing_demuxer(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        animated = root / "animated.webp"
        self._write_webp(animated, "libwebp_anim", 4)
        formats = subprocess.check_output([VideoCompressor.FFPROBE, "-v", "error", "-demuxers"], timeout=10)
        if b"webp_anim" in formats:
            self.assertTrue(VideoCompressor.validate_image(str(animated)))
        else:
            with self.assertRaisesRegex(CompressionError, "webp_anim demuxer"):
                VideoCompressor.validate_image(str(animated))

    @unittest.skipUnless(shutil.which(VideoCompressor.FFMPEG) and shutil.which(VideoCompressor.FFPROBE), "FFmpeg required")
    def test_vfr_video_with_short_leading_frames_passes_strict_decode(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        listing = subprocess.run(
            [VideoCompressor.FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, check=True, timeout=10,
        ).stdout
        if "libx264" not in listing:
            self.skipTest("libx264 required")
        source = root / "vfr.mp4"
        expr = r"if(lt(N\,2)\,N*2655\,5310+(N-2)*3750)"
        subprocess.run([
            VideoCompressor.FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=24",
            "-vf", f"settb=1/90000,setpts={expr}",
            "-frames:v", "60", *compressor._frame_sync_args(VideoCompressor.FFMPEG),
            "-enc_time_base", "1/90000", "-video_track_timescale", "90000",
            "-c:v", "libx264", "-preset", "ultrafast", str(source),
        ], check=True, capture_output=True, timeout=30)
        self.assertTrue(VideoCompressor.validate_for_upload(str(source)))

    def _write_webp(self, target: Path, encoder: str, frames: int) -> None:
        available = subprocess.check_output([VideoCompressor.FFMPEG, "-v", "error", "-encoders"], timeout=10)
        if encoder.encode() not in available.split():
            self.skipTest(f"FFmpeg encoder {encoder} unavailable")
        subprocess.run([
            VideoCompressor.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=4",
            "-frames:v", str(frames), "-c:v", encoder, str(target),
        ], check=True, timeout=10)
