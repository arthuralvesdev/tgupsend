"""
Video compression and thumbnail extraction engine.
Supports hardware acceleration via NVIDIA NVENC, AMD AMF, Intel QuickSync, with CPU fallback.
"""

from __future__ import annotations

import os
import re
import time
import json
import logging
import subprocess
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable
from threading import Event


logger = logging.getLogger("TelegramUploader")

NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
SUBPROCESS_EXTRA: Dict[str, Any] = {"creationflags": NO_WINDOW_FLAG} if os.name == "nt" else {}

def _ensure_ffmpeg_path() -> None:
    if os.name == "nt":
        winget_links = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links")
        if os.path.isdir(winget_links) and winget_links not in os.environ.get("PATH", ""):
            os.environ["PATH"] += os.pathsep + winget_links

_ensure_ffmpeg_path()



def format_bar(current: float, total: float, width: int = 20) -> str:
    """Renders a simple text progress bar: [####----] 40.0%"""
    ratio = max(0.0, min(float(current) / max(float(total), 1), 1.0))
    filled = int(round(ratio * width))
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {ratio * 100:5.1f}%"


class VideoCompressor:
    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"
    TEMP_DIR = "temp_compressed"

    GPU_ENCODERS: Dict[str, Dict[str, Any]] = {
        "nvenc": {
            "codec": "h264_nvenc",
            "extra_before": ["-rc", "vbr"],
            "preset_flag": "-preset",
            "preset_val": "p4",
            "label": "NVIDIA NVENC",
        },
        "amf": {
            "codec": "h264_amf",
            "extra_before": [],
            "preset_flag": "-quality",
            "preset_val": "speed",
            "label": "AMD AMF",
        },
        "qsv": {
            "codec": "h264_qsv",
            "extra_before": [],
            "preset_flag": "-preset",
            "preset_val": "veryfast",
            "label": "Intel QuickSync",
        },
    }

    @staticmethod
    def is_available() -> bool:
        try:
            subprocess.run([VideoCompressor.FFMPEG, "-version"], capture_output=True, check=True, **SUBPROCESS_EXTRA)
            return True
        except (FileNotFoundError, subprocess.CalledProcessError):
            return False

    @staticmethod
    def detect_gpu_encoder(preferred: str = "auto") -> Optional[str]:
        if preferred == "cpu":
            return None
        try:
            r = subprocess.run(
                [VideoCompressor.FFMPEG, "-encoders"],
                capture_output=True,
                text=True,
                timeout=10,
                **SUBPROCESS_EXTRA,
            )
            available = r.stdout + r.stderr
        except Exception:
            available = ""

        candidates = [preferred] if preferred in VideoCompressor.GPU_ENCODERS else ["nvenc", "amf", "qsv"]
        for key in candidates:
            enc = VideoCompressor.GPU_ENCODERS[key]
            if enc["codec"] in available:
                logger.info(f"GPU selected: {enc['label']} ({enc['codec']})")
                return key

        logger.info("No GPU available. Using CPU (libx264).")
        return None

    @staticmethod
    def get_duration(path: str) -> Optional[float]:
        try:
            r = subprocess.run(
                [
                    VideoCompressor.FFPROBE,
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "json",
                    path,
                ],
                capture_output=True,
                text=True,
                timeout=60,
                **SUBPROCESS_EXTRA,
            )
            return float(json.loads(r.stdout)["format"]["duration"])
        except Exception:
            return None

    @staticmethod
    def get_video_metadata(path: str) -> Optional[Dict[str, Any]]:
        """Extracts stream metadata width, height, and duration."""
        try:
            r = subprocess.run(
                [
                    VideoCompressor.FFPROBE,
                    "-v", "error",
                    "-select_streams", "v:0",
                    "-show_entries", "stream=width,height:format=duration",
                    "-of", "json",
                    path,
                ],
                capture_output=True,
                text=True,
                timeout=60,
                **SUBPROCESS_EXTRA,
            )
            data = json.loads(r.stdout)
            streams = data.get("streams") or []
            if not streams:
                return None
            stream = streams[0]
            dur = float(data.get("format", {}).get("duration", 0) or 0)
            w = int(stream.get("width") or 0)
            h = int(stream.get("height") or 0)
            if dur <= 0 or w <= 0 or h <= 0:
                return None
            return {"duration": dur, "width": w, "height": h}
        except Exception as e:
            logger.debug(f"ffprobe metadata extraction failed: {e}")
            return None

    @classmethod
    def create_thumbnail(cls, input_path: str, output_dir: Optional[str] = None) -> Optional[str]:
        if not cls.is_available():
            return None
        out_dir = output_dir or cls.TEMP_DIR
        os.makedirs(out_dir, exist_ok=True)
        thumb_path = os.path.join(out_dir, f"{Path(input_path).stem}_thumb.jpg")
        duration = cls.get_duration(input_path) or 0
        capture_at = min(max(duration * 0.1, 1.0), 30.0)
        cmd = [
            cls.FFMPEG,
            "-y",
            "-ss", f"{capture_at:.2f}",
            "-i", input_path,
            "-frames:v", "1",
            "-vf", "scale=320:-2:force_original_aspect_ratio=decrease",
            "-q:v", "5",
            thumb_path,
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, **SUBPROCESS_EXTRA)
            return thumb_path if r.returncode == 0 and os.path.exists(thumb_path) else None
        except Exception:
            return None

    @staticmethod
    def _build_video_args(gpu_key: Optional[str], video_kbps: int) -> List[str]:
        if gpu_key:
            enc = VideoCompressor.GPU_ENCODERS[gpu_key]
            return (
                enc["extra_before"]
                + [
                    "-c:v", enc["codec"],
                    enc["preset_flag"], enc["preset_val"],
                    "-b:v", f"{video_kbps}k",
                    "-maxrate", f"{video_kbps * 2}k",
                    "-bufsize", f"{video_kbps * 4}k",
                ]
            )
        return [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-threads", "0",
            "-b:v", f"{video_kbps}k",
            "-maxrate", f"{video_kbps * 2}k",
            "-bufsize", f"{video_kbps * 4}k",
        ]

    @staticmethod
    def _run_ffmpeg(
        cmd: List[str],
        duration_secs: Optional[float] = None,
        on_progress: Optional[Callable[[int, str, str, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> bool:
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **SUBPROCESS_EXTRA,
            )
            last_log = time.time()
            last_pct = -1
            err_lines: List[str] = []
            speed_re = re.compile(
                r"frame=\s*(\d+).*?fps=\s*([\d.]+).*?time=([\d:.]+).*?speed=\s*([\d.]+)x"
            )

            assert proc.stderr is not None
            for line in proc.stderr:
                if stop_event is not None and stop_event.is_set():
                    proc.kill()
                    logger.info("FFmpeg process killed due to stop event.")
                    return False

                line = line.rstrip()
                err_lines.append(line)
                if len(err_lines) > 50:
                    err_lines.pop(0)

                m = speed_re.search(line)
                if m:
                    ts, speed = m.group(3), m.group(4)
                    now = time.time()
                    pct = 0
                    eta_str = ""
                    if duration_secs:
                        parts = ts.split(":")
                        try:
                            elapsed = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
                            pct = min(int((elapsed / duration_secs) * 100), 100)
                            remaining = (duration_secs - elapsed) / max(float(speed), 0.01)
                            mm, ss = divmod(int(remaining), 60)
                            eta_str = f" | ETA: {mm}m{ss:02d}s"
                        except Exception:
                            pass

                    bar = format_bar(pct, 100)
                    if on_progress is not None:
                        try:
                            on_progress(pct, speed, eta_str, bar)
                        except Exception:
                            pass

                    # Logs every 10% or 30s
                    if pct >= last_pct + 10 or (now - last_log) >= 30:
                        logger.info(f"FFmpeg: {bar} {speed}x{eta_str}")
                        last_log = now
                        last_pct = pct

            proc.wait(timeout=10_800)
            if proc.returncode != 0:
                logger.error("FFmpeg error:\n" + "\n".join(err_lines[-20:]))
                return False
            return True
        except subprocess.TimeoutExpired:
            proc.kill()
            logger.error("Compression timeout (>3h).")
        except Exception as e:
            logger.error(f"FFmpeg error: {e}")
        return False

    @classmethod
    def compress(
        cls,
        input_path: str,
        target_mb: float = 1900,
        output_dir: Optional[str] = None,
        encoder: str = "auto",
        on_progress: Optional[Callable[[int, str, str, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> Optional[str]:
        if not cls.is_available():
            logger.error("FFmpeg not found.")
            return None

        os.makedirs(cls.TEMP_DIR, exist_ok=True)
        out_dir = output_dir or cls.TEMP_DIR
        output_path = os.path.join(out_dir, f"{Path(input_path).stem}_compressed.mp4")
        size_mb = os.path.getsize(input_path) / (1024 ** 2)

        logger.info(f"Compressing: {size_mb:.0f} MB -> target {target_mb:.0f} MB")

        gpu_key = cls.detect_gpu_encoder(encoder)
        duration = cls.get_duration(input_path)

        if duration and duration > 0:
            target_bits = target_mb * 8 * (1024 ** 2)
            video_kbps = max(400, int(((target_bits / duration) - 128_000) / 1000))
            logger.info(f"Duration: {duration:.0f}s | Bitrate: {video_kbps} kbps")
        else:
            video_kbps = 1500
            logger.warning("Unknown duration. Default bitrate: 1500 kbps")

        cmd = (
            [cls.FFMPEG, "-y", "-i", input_path]
            + cls._build_video_args(gpu_key, video_kbps)
            + ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", output_path]
        )
        success = cls._run_ffmpeg(cmd, duration_secs=duration, on_progress=on_progress, stop_event=stop_event)

        if not success and gpu_key:
            logger.warning("GPU encoding failed. Retrying with CPU...")
            cmd = (
                [cls.FFMPEG, "-y", "-i", input_path]
                + cls._build_video_args(None, video_kbps)
                + ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", output_path]
            )
            success = cls._run_ffmpeg(cmd, duration_secs=duration, on_progress=on_progress, stop_event=stop_event)

        if not success:
            return None

        out_mb = os.path.getsize(output_path) / (1024 ** 2)
        logger.info(f"Compression completed: {out_mb:.0f} MB")

        if out_mb >= target_mb:
            logger.warning("Still above limit. Applying aggressive compression (720p)...")
            return cls._compress_aggressive(
                output_path, out_dir, target_mb, gpu_key, on_progress=on_progress, stop_event=stop_event
            )

        return output_path

    @classmethod
    def _compress_aggressive(
        cls,
        input_path: str,
        out_dir: str,
        target_mb: float,
        gpu_key: Optional[str] = None,
        on_progress: Optional[Callable[[int, str, str, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> Optional[str]:
        stem = Path(input_path).stem.replace("_compressed", "")
        output_path = os.path.join(out_dir, f"{stem}_compressed_v2.mp4")
        duration = cls.get_duration(input_path)
        if duration and duration > 0:
            target_bits = target_mb * 8 * (1024 ** 2)
            video_kbps = max(300, int(((target_bits / duration) - 96_000) / 1000))
        else:
            video_kbps = 800

        cmd = (
            [cls.FFMPEG, "-y", "-i", input_path, "-vf", "scale=1280:-2"]
            + cls._build_video_args(gpu_key, video_kbps)
            + ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", output_path]
        )
        if cls._run_ffmpeg(cmd, duration_secs=duration, on_progress=on_progress, stop_event=stop_event):
            out_mb = os.path.getsize(output_path) / (1024 ** 2)
            logger.info(f"Aggressive compression completed: {out_mb:.0f} MB")
            return output_path
        return None
