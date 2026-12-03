"""FFmpeg video preparation with a hard byte limit."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
import json
import logging
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Event, Lock, Thread
import time
from typing import BinaryIO, Callable


logger = logging.getLogger("TelegramUploader")

NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
SUBPROCESS_EXTRA = {"creationflags": NO_WINDOW_FLAG} if os.name == "nt" else {}
MIB = 1024 ** 2
Progress = Callable[[int, str, str, str], None]
_SCRATCH_MARKER = ".tgupsend-media"
_SCRATCH_MAGIC = b"tgupsend-media-v1\n"
_SCRATCH_LEASES: dict[Path, BinaryIO] = {}
_SCRATCH_GUARD = Lock()


def _ensure_ffmpeg_path() -> None:
    if os.name == "nt":
        winget_links = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links")
        entries = os.environ.get("PATH", "").split(os.pathsep)
        if os.path.isdir(winget_links) and winget_links not in entries:
            os.environ["PATH"] = os.pathsep.join([*entries, winget_links])


_ensure_ffmpeg_path()


def _lock_marker(handle: BinaryIO) -> bool:
    # Lock outside the marker contents so cleanup can identify ownership on Windows.
    handle.seek(len(_SCRATCH_MAGIC))
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _release_scratch(work: Path) -> None:
    with _SCRATCH_GUARD:
        handle = _SCRATCH_LEASES.pop(work, None)
    if handle is None:
        return
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(len(_SCRATCH_MAGIC))
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        handle.close()


def format_bar(current: float, total: float, width: int = 20) -> str:
    """Renders a simple text progress bar: [####----] 40.0%"""
    ratio = max(0.0, min(float(current) / max(float(total), 1), 1.0))
    filled = int(round(ratio * width))
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {ratio * 100:5.1f}%"


class CompressionError(RuntimeError):
    def __init__(self, message: str, *, recoverable: bool = False, can_split: bool = False):
        super().__init__(message)
        self.recoverable = recoverable
        self.can_split = can_split


class CompressionLimitError(CompressionError):
    """The byte ceiling was not achievable within the configured quality and attempt bounds."""


class _Cancelled(Exception):
    pass


class _ProcessFailed(CompressionError):
    pass


class _InvalidMedia(CompressionError):
    pass


@dataclass(frozen=True)
class _Audio:
    duration: float | None
    kbps: int
    sample_rate: int


@dataclass(frozen=True)
class _Video:
    duration: float
    video_duration: float | None
    width: int
    height: int
    fps: float
    audio: tuple[_Audio, ...]

    @property
    def duration_tolerance(self) -> float:
        # A/V timebases, encoder delay, and the final frame can round differently.
        return max(0.25, 2 / self.fps + 0.1)

    def fixed_bytes(self, duration: float) -> int:
        # MP4 sample/chunk tables are in addition to the video and AAC payloads.
        video_seconds = min(duration, self.video_duration or self.duration)
        total = 16 * 1024 + video_seconds * self.fps * 24
        for track in self.audio:
            audio_seconds = min(duration, track.duration or self.duration)
            total += audio_seconds * (track.kbps * 1000 / 8 + track.sample_rate / 1024 * 16)
        return math.ceil(total)


def _stop_if_requested(stop_event: Event | None) -> None:
    if stop_event is not None and stop_event.is_set():
        raise _Cancelled


def _seconds(value: str | float | None) -> float | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _stream_duration(stream: dict) -> float | None:
    duration = _seconds(stream.get("duration"))
    if duration is not None:
        return duration
    # Matroska commonly reports per-track duration only in tags.
    tags = stream.get("tags", {})
    stamp = tags.get("DURATION") or tags.get("duration")
    if isinstance(stamp, str):
        try:
            hours, minutes, seconds = map(float, stamp.split(":"))
            end = hours * 3600 + minutes * 60 + seconds
            return _seconds(end - float(stream.get("start_time", 0)))
        except (TypeError, ValueError):
            pass
    return None


def _fps(stream: dict) -> float:
    for name in ("avg_frame_rate", "r_frame_rate"):
        try:
            value = _seconds(float(Fraction(stream[name])))
        except (KeyError, ValueError, TypeError, OverflowError, ZeroDivisionError):
            continue
        if value is not None:
            return value
    return 30.0


def _report_progress(callback: Progress | None, pct: int, speed: str, status: str) -> None:
    if callback is not None:
        try:
            callback(pct, speed, status, format_bar(pct, 100))
        except Exception:
            logger.debug("Compression progress callback failed", exc_info=True)


def _run_process(
    cmd: list[str],
    *,
    timeout: float,
    stop_event: Event | None = None,
    capture: bool = False,
    progress_duration: float | None = None,
    on_progress: Progress | None = None,
    progress_label: str = "",
    idle_timeout: float = 600,
) -> str:
    """Drain both pipes without waiting on FFmpeg to print before honoring stop/deadlines."""
    _stop_if_requested(stop_event)
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture or progress_duration is not None else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **SUBPROCESS_EXTRA,
        )
    except FileNotFoundError as exc:
        raise CompressionError(f"{cmd[0]} not found. Install FFmpeg (including ffprobe) and add it to PATH.") from exc
    except OSError as exc:
        raise CompressionError(f"Could not launch {cmd[0]}: {exc}", recoverable=True) from exc

    output: list[str] = []
    errors: deque[str] = deque(maxlen=24)
    latest: deque[tuple[float, str]] = deque(maxlen=1)
    readers: list[Thread] = []

    def read_stdout() -> None:
        assert proc.stdout is not None
        with proc.stdout:
            if capture:
                output.append(proc.stdout.read())
                return
            elapsed, speed = 0.0, ""
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if key == "out_time_us":
                    try:
                        elapsed = int(value) / 1_000_000
                    except ValueError:
                        pass
                elif key == "speed":
                    speed = value.removesuffix("x").strip()
                elif key == "progress":
                    latest.append((elapsed, speed))

    def read_stderr() -> None:
        assert proc.stderr is not None
        with proc.stderr:
            for line in proc.stderr:
                errors.append(line.strip())

    started = last_movement = time.monotonic()
    last_elapsed = -1.0
    last_pct = -1
    logged_pct, logged_at = 0, started

    def report(now: float) -> None:
        nonlocal last_elapsed, last_movement, last_pct, logged_pct, logged_at
        if not latest or progress_duration is None:
            return
        elapsed, speed = latest[-1]
        if elapsed > last_elapsed:
            last_elapsed, last_movement = elapsed, now
        pct = min(100, max(0, int(elapsed / progress_duration * 100)))
        if pct <= last_pct:
            return
        last_pct = pct
        eta = ""
        rate = _seconds(speed)
        if rate is not None and elapsed >= 0:
            minutes, seconds = divmod(int(max(0, progress_duration - elapsed) / rate), 60)
            eta = f" | ETA: {minutes}m{seconds:02d}s"
        _report_progress(on_progress, pct, speed, progress_label + eta)
        if progress_label and (pct >= logged_pct + 10 or now - logged_at >= 30):
            logger.info("FFmpeg %s %s%s", format_bar(pct, 100), f"{speed}x" if rate is not None else "", progress_label + eta)
            logged_pct, logged_at = pct, now

    try:
        for reader in (read_stderr, read_stdout) if proc.stdout is not None else (read_stderr,):
            thread = Thread(target=reader, daemon=True)
            thread.start()
            readers.append(thread)
        while proc.poll() is None:
            _stop_if_requested(stop_event)
            now = time.monotonic()
            report(now)
            if now - started >= timeout:
                raise _ProcessFailed(f"{cmd[0]} exceeded its {timeout:g}s deadline.", recoverable=True)
            if progress_duration is not None and now - last_movement >= idle_timeout:
                raise _ProcessFailed(f"{cmd[0]} made no media progress for {idle_timeout:g}s.", recoverable=True)
            if stop_event is None:
                time.sleep(0.1)
            else:
                stop_event.wait(0.1)
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        proc.wait()
        for thread in readers:
            thread.join()

    _stop_if_requested(stop_event)
    if proc.returncode:
        diagnostics = "\n".join(errors)[-4000:]
        raise _ProcessFailed(f"{cmd[0]} failed (exit {proc.returncode})" + (f": {diagnostics}" if diagnostics else "."))
    if errors:
        # Error-level stderr is not reliably reflected in every demuxer's exit status.
        raise _ProcessFailed(f"{cmd[0]} reported errors: " + "\n".join(errors)[-4000:])
    report(time.monotonic())
    return output[0] if output else ""


@lru_cache(maxsize=4)
def _frame_sync_args(ffmpeg: str) -> tuple[str, str]:
    """Use the flag supported by this FFmpeg build (4.x through 9.x)."""
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-h", "full"], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=10, check=False, **SUBPROCESS_EXTRA,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "-fps_mode", "passthrough"
    if b"-fps_mode " in result.stdout or b"-vsync " not in result.stdout:
        return "-fps_mode", "passthrough"
    return "-vsync", "0"


class VideoCompressor:
    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"
    TEMP_DIR = str(Path(tempfile.gettempdir()).resolve() / (f"tgupsend-media-{os.getuid()}" if os.name != "nt" else "tgupsend-media"))
    _SCRATCH_PREFIX = "video-"
    _OUTPUT = "compressed.mp4"
    _ATTEMPTS = 5
    _SPLIT_ATTEMPTS = 3
    _MAX_PARTS = 64
    _MIN_VIDEO_KBPS = 120
    # H.264 quality-floor estimate in bits per pixel per frame, not a target CRF.
    _QUALITY_FLOOR = 0.035
    _ENCODE_TIMEOUT = 10_800

    GPU_ENCODERS = {
        "nvenc": ("h264_nvenc", "NVIDIA NVENC", ("-preset", "p4", "-rc", "vbr")),
        "amf": ("h264_amf", "AMD AMF", ("-quality", "speed")),
        "qsv": ("h264_qsv", "Intel QuickSync", ("-preset", "veryfast")),
    }

    @classmethod
    def is_available(cls) -> bool:
        return shutil.which(cls.FFMPEG) is not None

    @classmethod
    def detect_gpu_encoder(cls, preferred: str = "auto", *, stop_event: Event | None = None) -> str | None:
        if preferred == "cpu":
            return None
        try:
            output = _run_process([cls.FFMPEG, "-hide_banner", "-encoders"], timeout=10, capture=True, stop_event=stop_event)
        except CompressionError:
            return None
        advertised = set()
        for line in output.splitlines():
            columns = line.split(maxsplit=2)
            if len(columns) >= 2 and columns[0].startswith("V"):
                advertised.add(columns[1])
        candidates = [preferred] if preferred in cls.GPU_ENCODERS else cls.GPU_ENCODERS
        return next((key for key in candidates if cls.GPU_ENCODERS[key][0] in advertised), None)

    @classmethod
    def _probe(cls, path: Path, stop_event: Event | None) -> _Video:
        entries = (
            "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate,"
            "duration,start_time,channels,sample_rate:stream_disposition=attached_pic:stream_tags=DURATION,duration"
        )
        cmd = [cls.FFPROBE, "-v", "error", "-show_entries", entries, "-of", "json", str(path)]
        try:
            data = json.loads(_run_process(cmd, timeout=60, capture=True, stop_event=stop_event))
            streams = data["streams"]
            video = next(s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic"))
            duration = _seconds(data["format"].get("duration"))
            width, height = int(video["width"]), int(video["height"])
            if duration is None or width < 1 or height < 1:
                raise ValueError("missing positive duration or video dimensions")
            audio = tuple(
                _Audio(
                    _stream_duration(s),
                    min(320, 64 * max(1, int(s.get("channels") or 2))),
                    int(s.get("sample_rate") or 48_000),
                )
                for s in streams if s.get("codec_type") == "audio"
            )
            return _Video(duration, _stream_duration(video), width, height, _fps(video), audio)
        except _ProcessFailed as exc:
            if exc.recoverable:
                raise
            raise _InvalidMedia(f"Could not probe {path.name}: {exc}") from exc
        except (KeyError, StopIteration, TypeError, ValueError) as exc:
            raise _InvalidMedia(f"Could not read a playable video with known duration from {path.name}.") from exc

    @classmethod
    def get_duration(cls, path: str) -> float | None:
        metadata = cls.get_video_metadata(path)
        return metadata["duration"] if metadata is not None else None

    @classmethod
    def get_video_metadata(cls, path: str, *, stop_event: Event | None = None) -> dict[str, int | float] | None:
        """Return width, height, and duration of the first non-cover video stream."""
        try:
            info = cls._probe(Path(path).absolute(), stop_event)
            return {"duration": info.duration, "width": info.width, "height": info.height}
        except (CompressionError, _Cancelled) as exc:
            logger.debug("Video metadata unavailable for %s: %s", path, exc)
            return None

    @classmethod
    def create_thumbnail(
        cls, input_path: str, output_dir: str | None = None, *, stop_event: Event | None = None,
    ) -> str | None:
        if not cls.is_available():
            return None
        out_dir = Path(output_dir or cls.TEMP_DIR).absolute()
        thumb: Path | None = None
        success = False
        try:
            _stop_if_requested(stop_event)
            out_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix="thumb-", suffix=".jpg", dir=out_dir, delete=False) as handle:
                thumb = Path(handle.name)
            metadata = cls.get_video_metadata(input_path, stop_event=stop_event)
            duration = float(metadata["duration"]) if metadata else 0.0
            capture_at = min(duration * 0.1, 30.0)
            cmd = [
                cls.FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-y", "-ss", f"{capture_at:.3f}",
                "-i", str(Path(input_path).absolute()), "-map", "0:V:0", "-frames:v", "1",
                "-vf", "scale=min(iw\\,320):-2", "-q:v", "5", str(thumb),
            ]
            _run_process(cmd, timeout=120, stop_event=stop_event)
            success = thumb.stat().st_size > 0
            return str(thumb) if success else None
        except (OSError, CompressionError, _Cancelled) as exc:
            logger.debug("Thumbnail creation failed for %s: %s", input_path, exc)
            return None
        finally:
            if thumb is not None and not success:
                try:
                    thumb.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not remove failed thumbnail %s: %s", thumb, exc)

    @staticmethod
    def _file_size(path: Path) -> int:
        return path.stat().st_size

    @classmethod
    def _limits(cls, target_mb: float, max_bytes: int | None) -> tuple[int, int]:
        try:
            target_bytes = int(target_mb * MIB)
        except (ValueError, TypeError, OverflowError) as exc:
            raise CompressionError("Compression target must be a finite positive size in MiB.") from exc
        cap = target_bytes if max_bytes is None else max_bytes
        if target_bytes <= 0 or not isinstance(cap, int) or cap <= 0:
            raise CompressionError("Compression target and hard byte limit must be positive.")
        return min(target_bytes, cap), cap

    @classmethod
    def _new_scratch(cls, work_root: str | Path | None) -> Path:
        root = Path(cls.TEMP_DIR if work_root is None else work_root).absolute()
        resolved = root.resolve()
        if work_root is None and resolved != root:
            raise OSError(f"Default compression scratch cannot be a symlink: {root}")
        root = resolved
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=cls._SCRATCH_PREFIX, dir=root))
        marker = None
        try:
            marker = (work / _SCRATCH_MARKER).open("x+b")
            marker.write(_SCRATCH_MAGIC)
            marker.flush()
            if not _lock_marker(marker):
                raise OSError(f"Could not acquire the compression scratch lease in {work}")
            with _SCRATCH_GUARD:
                _SCRATCH_LEASES[work] = marker
            return work
        except BaseException:
            if marker is not None:
                marker.close()
            cls._remove_scratch(work)
            raise

    @staticmethod
    def _remove_scratch(work: Path) -> None:
        _release_scratch(work)
        try:
            shutil.rmtree(work)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Could not remove compression scratch %s: %s", work, exc)

    @classmethod
    def cleanup_output(cls, output_path: str, *, work_root: str | Path | None = None) -> None:
        """Remove one accepted result and its private directory once empty."""
        path = cls._owned_output(output_path, work_root)
        if path is None:
            return
        parent = path.parent
        try:
            marker = parent / _SCRATCH_MARKER
            if marker.is_symlink() or not marker.is_file():
                return
            # Read only the marker bytes: Windows rejects a read whose requested
            # range touches the byte reserved for the live lease, even at EOF.
            with marker.open("rb", buffering=0) as handle:
                if os.fstat(handle.fileno()).st_size != len(_SCRATCH_MAGIC) or handle.read(len(_SCRATCH_MAGIC)) != _SCRATCH_MAGIC:
                    return
            path.unlink(missing_ok=True)
            if all(child == marker for child in parent.iterdir()):
                _release_scratch(parent)
                marker.unlink()
                parent.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Could not remove compression output %s: %s", path, exc)

    @classmethod
    def release_output(cls, output_path: str, *, work_root: str | Path | None = None) -> None:
        """Release the scratch lease after persisting a manifest, without removing any bytes."""
        path = cls._owned_output(output_path, work_root)
        if path is not None:
            _release_scratch(path.parent)

    @classmethod
    def _owned_output(cls, output_path: str, work_root: str | Path | None) -> Path | None:
        path = Path(output_path).absolute()
        if path.name != cls._OUTPUT and not (path.name.startswith("part-") and path.suffix == ".mp4"):
            return None
        try:
            root = Path(cls.TEMP_DIR if work_root is None else work_root).resolve()
            return path if cls._owns_scratch(path.parent, root) else None
        except OSError as exc:
            logger.warning("Could not locate compression output %s: %s", path, exc)
            return None

    @classmethod
    def _owns_scratch(cls, work: Path, root: Path) -> bool:
        return work.name.startswith(cls._SCRATCH_PREFIX) and work.parent == root and work.resolve() == work

    @classmethod
    def cleanup_orphans(cls) -> int:
        """Remove old owned OS-temp directories that aren't leased by a live job."""
        root = Path(cls.TEMP_DIR).absolute()
        cutoff = time.time() - 7 * 24 * 60 * 60
        removed = 0
        try:
            if root != root.resolve():
                return 0
            children = list(root.iterdir())
        except FileNotFoundError:
            return 0
        except OSError as exc:
            logger.warning("Could not list compression scratch %s: %s", root, exc)
            return 0
        for work in children:
            marker = work / _SCRATCH_MARKER
            try:
                if not work.is_dir() or not cls._owns_scratch(work, root) or marker.is_symlink() or not marker.is_file():
                    continue
                if marker.stat().st_mtime >= cutoff:
                    continue
                with _SCRATCH_GUARD:
                    if work in _SCRATCH_LEASES:
                        continue
                with marker.open("r+b", buffering=0) as handle:
                    if not _lock_marker(handle):
                        continue
                    handle.seek(0)
                    if os.fstat(handle.fileno()).st_size != len(_SCRATCH_MAGIC) or handle.read(len(_SCRATCH_MAGIC)) != _SCRATCH_MAGIC:
                        continue
                # A closed marker can be removed on Windows. No producer reacquires
                # an existing directory; racing scavengers may only remove it twice.
                cls._remove_scratch(work)
                removed += int(not work.exists())
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning("Could not examine compression scratch %s: %s", work, exc)
        return removed

    @staticmethod
    def _check_disk(work: Path, cap: int, *, passes: int, video: _Video, width: int, height: int) -> None:
        # x264's first-pass stats and MB-tree records can be much larger than its text log.
        pass_stats = 0
        if passes == 2:
            macroblocks = math.ceil(width / 16) * math.ceil(height / 16)
            pass_stats = math.ceil(video.duration * video.fps * (1024 + 2 * macroblocks))
        required = cap + max(64 * MIB, cap // 4) + pass_stats
        free = shutil.disk_usage(work).free
        if free < required:
            raise CompressionError(
                f"Not enough scratch space in {work.parent}: {free:,} bytes free; need about {required:,}. "
                "Free disk space or place compression scratch on a larger drive.",
                recoverable=True,
            )

    @classmethod
    def _geometry(cls, video: _Video, kbps: int) -> tuple[str, int, int]:
        floor = video.width * video.height * video.fps * cls._QUALITY_FLOOR / 1000
        if kbps >= floor:
            width, height = (video.width + 1) // 2 * 2, (video.height + 1) // 2 * 2
            return f"pad=ceil(iw/2)*2:ceil(ih/2)*2" if width != video.width or height != video.height else "", width, height
        scale = math.sqrt(kbps / floor)
        width = max(2, int(video.width * scale) // 2 * 2)
        height = max(2, int(video.height * scale) // 2 * 2)
        # Use the post-autorotation filter dimensions for portrait/rotation-tagged inputs.
        vf = f"scale=max(2\\,trunc(iw*{scale:.9f}/2)*2):max(2\\,trunc(ih*{scale:.9f}/2)*2)"
        return vf, width, height

    @classmethod
    def _ffmpeg(cls) -> list[str]:
        return [cls.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-nostats", "-progress", "pipe:1"]

    @classmethod
    def _video_args(cls, gpu: str | None, kbps: int, vf: str, *, split: bool) -> tuple[list[str], str]:
        codec, label, extras = cls.GPU_ENCODERS[gpu] if gpu else ("libx264", "CPU (libx264)", ("-preset", "veryfast"))
        max_rate = kbps if split else kbps * 2
        sync, mode = _frame_sync_args(cls.FFMPEG)
        if split:
            # Legacy segment muxers cannot rescale some irregular input timestamps
            # without producing duplicate DTS. Use a regular cadence for segments.
            mode = "cfr" if sync == "-fps_mode" else "1"
        args = [
            "-c:v", codec, *extras, "-pix_fmt", "yuv420p", sync, mode, "-b:v", f"{kbps}k",
            "-maxrate", f"{max_rate}k", "-bufsize", f"{max_rate * 2}k",
        ]
        if vf:
            args += ["-vf", vf]
        return args, label

    @staticmethod
    def _audio_args(video: _Video) -> list[str]:
        if not video.audio:
            return []
        args = ["-map", "0:a?", "-c:a", "aac"]
        for index, track in enumerate(video.audio):
            args += [f"-b:a:{index}", f"{track.kbps}k"]
        return args

    @classmethod
    def _encode(
        cls,
        source: Path,
        work: Path,
        video: _Video,
        cap: int,
        kbps: int,
        gpu: str | None,
        on_progress: Progress | None,
        stop_event: Event | None,
        *,
        part_count: int = 1,
    ) -> None:
        split = part_count > 1
        passes = 1 if gpu or split else 2
        vf, width, height = cls._geometry(video, kbps)
        _stop_if_requested(stop_event)
        cls._check_disk(work, cap * part_count, passes=passes, video=video, width=width, height=height)
        args, label = cls._video_args(gpu, kbps, vf, split=split)
        logger.info("Encoding %s via %s at %s kbps (%sx%s, %s pass%s)", source.name, label, kbps, width, height, passes, "es" if passes == 2 else "")
        command = cls._ffmpeg() + [
            "-y", "-abort_on", "empty_output_stream", "-err_detect", "explode",
            "-i", str(source), "-map", "0:V:0", *args,
        ]
        if passes == 2:
            command += ["-passlogfile", str(work / "x264")]
        for index in range(1, passes + 1):
            stage = f" | {label}"
            suffix = []
            if passes == 2:
                stage += f" pass {index}/{passes}"
                suffix = ["-pass", str(index)]
            if index < passes:
                suffix += ["-an", "-f", "null", os.devnull]
            else:
                suffix += cls._audio_args(video)
                if split:
                    boundaries = ",".join(f"{video.duration * index / part_count:.9f}" for index in range(1, part_count))
                    suffix += [
                        "-force_key_frames", boundaries, "-f", "segment",
                        "-segment_times", boundaries, "-segment_time_delta", f"{0.5 / video.fps:.9f}",
                        "-reset_timestamps", "1", "-segment_format", "mp4", "-segment_format_options", "movflags=+faststart",
                        str(work / "part-%04d.mp4"),
                    ]
                else:
                    suffix += ["-movflags", "+faststart", str(work / cls._OUTPUT)]
            _report_progress(on_progress, 0, "0.0", stage)
            _run_process(
                command + suffix, timeout=cls._ENCODE_TIMEOUT, stop_event=stop_event,
                progress_duration=video.duration, on_progress=on_progress, progress_label=stage,
            )

    @classmethod
    def _decode(cls, path: Path, video: _Video | None, stop_event: Event | None) -> None:
        command = cls._ffmpeg() + [
            "-err_detect", "explode", "-i", str(path), "-map", "0:V:0", "-map", "0:a?",
            "-abort_on", "empty_output_stream", *_frame_sync_args(cls.FFMPEG), "-f", "null", "-",
        ]
        try:
            _run_process(command, timeout=cls._ENCODE_TIMEOUT, stop_event=stop_event,
                         progress_duration=video.duration if video is not None else None)
        except _ProcessFailed as exc:
            if exc.recoverable:
                raise
            raise _InvalidMedia(f"Strict decode failed for {path.name}: {exc}") from exc

    @classmethod
    def _validate(
        cls, paths: list[Path], original: _Video, stop_event: Event | None,
    ) -> None:
        probes = [cls._probe(path, stop_event) for path in paths]
        if any(len(result.audio) != len(original.audio) for result in probes):
            raise _InvalidMedia(f"Encoded output did not preserve all {len(original.audio)} audio tracks.")
        tolerance = original.duration_tolerance * len(probes)
        durations = [(original.duration, [p.duration for p in probes], "container duration"),
                     (original.video_duration, [p.video_duration for p in probes], "video duration")]
        for index, track in enumerate(original.audio):
            durations.append((track.duration, [p.audio[index].duration for p in probes], f"audio track {index + 1} duration"))
        for duration, observed, label in durations:
            if duration is None:
                continue
            if any(value is None for value in observed):
                raise _InvalidMedia(f"Encoded output is missing {label}.")
            actual = sum(value for value in observed if value is not None)
            if abs(duration - actual) > tolerance:
                raise _InvalidMedia(f"Encoded {label} changed from {duration:.3f}s to {actual:.3f}s.")
        for path, info in zip(paths, probes):
            cls._decode(path, info, stop_event)

    @classmethod
    def _check_upload_size(cls, source: Path, max_bytes: int | None) -> None:
        size = cls._file_size(source)
        if size <= 0:
            raise _InvalidMedia(f"Cannot upload an empty media file: {source.name}.")
        if max_bytes is not None and size > max_bytes:
            raise CompressionLimitError(f"{source.name} is {size:,} bytes, above the {max_bytes:,}-byte upload limit.")

    @classmethod
    def validate_for_upload(cls, path: str, *, stop_event: Event | None = None, max_bytes: int | None = None) -> bool:
        """Check that an original is nonempty, within the byte ceiling and decodes end to end."""
        source = Path(path).absolute()
        try:
            _stop_if_requested(stop_event)
            cls._check_upload_size(source, max_bytes)
            cls._decode(source, cls._probe(source, stop_event), stop_event)
            _stop_if_requested(stop_event)
            return True
        except _Cancelled:
            return False
        except OSError as exc:
            raise CompressionError(f"Cannot read {source}: {exc}", recoverable=True) from exc

    @classmethod
    def validate_image(cls, path: str, *, stop_event: Event | None = None, max_bytes: int | None = None) -> bool:
        """Check that a supported image or animation decodes without errors."""
        source = Path(path).absolute()
        formats = {"jpeg_pipe", "png_pipe", "bmp_pipe", "webp_pipe", "gif", "apng", "image2", "mjpeg"}
        codecs = {"mjpeg", "png", "bmp", "webp", "gif", "apng"}
        command = [
            cls.FFPROBE, "-v", "error", "-show_entries",
            "format=format_name:stream=codec_type,codec_name,width,height", "-of", "json", str(source),
        ]
        try:
            _stop_if_requested(stop_event)
            cls._check_upload_size(source, max_bytes)
            data = json.loads(_run_process(command, timeout=60, capture=True, stop_event=stop_event))
            stream, = data["streams"]
            if (
                data["format"]["format_name"] not in formats
                or stream.get("codec_type") != "video"
                or stream.get("codec_name") not in codecs
                or int(stream.get("width") or 0) <= 0
                or int(stream.get("height") or 0) <= 0
            ):
                raise _InvalidMedia(f"Unsupported or invalid image payload in {source.name}.")
            cls._decode(source, None, stop_event)
            return True
        except _Cancelled:
            return False
        except _ProcessFailed as exc:
            if exc.recoverable:
                raise
            raise _InvalidMedia(f"Could not probe image {source.name}: {exc}") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise _InvalidMedia(f"Could not read an image from {source.name}.") from exc
        except OSError as exc:
            raise CompressionError(f"Cannot read {source}: {exc}", recoverable=True) from exc

    @classmethod
    def validate_webp_without_exif(
        cls, source, *, stop_event: Event | None = None, max_bytes: int | None = None,
    ) -> bool:
        """Strictly decode a temporary WebP with only a malformed EXIF chunk removed."""
        source.seek(0)
        header = source.read(12)
        size = os.fstat(source.fileno()).st_size
        if (len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WEBP"
                or int.from_bytes(header[4:8], "little") + 8 != size):
            return False
        with tempfile.TemporaryDirectory(prefix="tgupsend-webp-") as directory:
            path = Path(directory) / "image.webp"
            with path.open("wb") as copy:
                copy.write(header)
                found_exif = False
                first = True
                while source.tell() < size:
                    if stop_event is not None and stop_event.is_set():
                        raise InterruptedError
                    chunk = source.read(8)
                    length = int.from_bytes(chunk[4:], "little")
                    padded = length + (length & 1)
                    if len(chunk) != 8 or source.tell() + padded > size:
                        return False
                    if first:
                        if chunk[:4] != b"VP8X" or length != 10:
                            return False
                        extension = source.read(length)
                        if (len(extension) != 10 or not extension[0] & 0x08
                                or extension[0] & 0xC1 or any(extension[1:4])):
                            return False
                        copy.write(chunk + bytes([extension[0] & ~0x08]) + extension[1:])
                        first = False
                    elif chunk[:4] == b"EXIF":
                        if found_exif:
                            return False
                        start = source.tell()
                        tiff = source.read(min(length, 14)).removeprefix(b"Exif\x00\x00")
                        if len(tiff) >= 8 and tiff[:4] in (b"II*\x00", b"MM\x00*"):
                            return False
                        source.seek(start + length)
                        if length & 1 and source.read(1) != b"\x00":
                            return False
                        found_exif = True
                    else:
                        copy.write(chunk)
                        for block_size in range(0, padded, 1024**2):
                            if stop_event is not None and stop_event.is_set():
                                raise InterruptedError
                            count = min(1024**2, padded - block_size)
                            block = source.read(count)
                            if len(block) != count:
                                return False
                            copy.write(block)
                if not found_exif:
                    return False
                end = copy.tell()
                copy.seek(4)
                copy.write((end - 8).to_bytes(4, "little"))
            return cls.validate_image(str(path), stop_event=stop_event, max_bytes=max_bytes)

    @classmethod
    def _budget_rate(cls, bytes_budget: int, video: _Video, duration: float) -> int:
        # Average video bitrate applies to the video track's duration, not a longer audio tail.
        seconds = min(duration, video.video_duration or video.duration)
        return math.floor((bytes_budget - video.fixed_bytes(duration)) * 8 / (1000 * seconds))

    @classmethod
    def compress(
        cls,
        input_path: str,
        *,
        target_mb: float = 1900,
        encoder: str = "auto",
        on_progress: Progress | None = None,
        stop_event: Event | None = None,
        max_bytes: int | None = None,
        work_root: str | Path | None = None,
    ) -> str | None:
        """Encode from the original until a fully validated MP4 fits the hard byte ceiling."""
        target, cap = cls._limits(target_mb, max_bytes)
        source = Path(input_path).absolute()
        work = None
        accepted = False
        try:
            _stop_if_requested(stop_event)
            video = cls._probe(source, stop_event)
            margin = max(1, target // 100)
            kbps = cls._budget_rate(target - margin, video, video.duration)
            fixed = video.fixed_bytes(video.duration)
            gpu = cls.detect_gpu_encoder(encoder, stop_event=stop_event)
            work = cls._new_scratch(work_root)
            logger.info("Preparing %s (%s bytes) for a %s-byte target and %s-byte hard limit", source.name, cls._file_size(source), target, cap)
            smallest: int | None = None
            gpu_misses = 0
            for attempt in range(1, cls._ATTEMPTS + 1):
                _stop_if_requested(stop_event)
                if kbps < cls._MIN_VIDEO_KBPS:
                    break
                with tempfile.TemporaryDirectory(prefix="attempt-", dir=work) as name:
                    scratch = Path(name)
                    candidate = scratch / cls._OUTPUT
                    try:
                        cls._encode(source, scratch, video, cap, kbps, gpu, on_progress, stop_event)
                        size = cls._file_size(candidate) if candidate.is_file() else 0
                        if size <= 0:
                            raise _InvalidMedia("FFmpeg did not produce a nonempty MP4.")
                        smallest = size if smallest is None else min(smallest, size)
                        logger.info("Compression attempt %s/%s produced %s bytes (cap %s)", attempt, cls._ATTEMPTS, size, cap)
                        if size <= cap:
                            cls._validate([candidate], video, stop_event)
                            _stop_if_requested(stop_event)
                            if cls._file_size(candidate) != size:
                                raise _InvalidMedia("Encoded output changed during validation.")
                            candidate.replace(work / cls._OUTPUT)
                    except (_ProcessFailed, _InvalidMedia) as exc:
                        if gpu is None:
                            raise
                        logger.warning("%s failed; retrying from the original using CPU (libx264): %s", cls.GPU_ENCODERS[gpu][1], exc)
                        gpu = None
                        continue
                    if size > cap:
                        # Use measured total minus estimated fixed costs, with a wider reserve after a miss.
                        margin = min(target // 8, max(margin * 2, (size - cap) // 4))
                        wanted_video = max(0, target - fixed - margin)
                        observed_video = max(1, size - fixed)
                        adjusted = min(kbps - 1, kbps * wanted_video // observed_video)
                        if gpu is not None:
                            gpu_misses += 1
                            if gpu_misses == 2 or adjusted < cls._MIN_VIDEO_KBPS:
                                logger.warning("%s could not meet the byte limit; using two-pass CPU encoding", cls.GPU_ENCODERS[gpu][1])
                                gpu = None
                                adjusted = max(adjusted, cls._MIN_VIDEO_KBPS)
                        kbps = adjusted
                        continue
                accepted = True
                return str(work / cls._OUTPUT)
            if smallest is None:
                cls._decode(source, video, stop_event)
            best = f" Smallest attempt: {smallest:,} bytes." if smallest is not None else " Audio and overhead leave too little room for usable video."
            raise CompressionLimitError(f"Could not fit {source.name} within the {cap:,}-byte limit.{best}", can_split=True)
        except _Cancelled:
            return None
        except OSError as exc:
            raise CompressionError(f"Compression storage error for {source.name}: {exc}", recoverable=True) from exc
        finally:
            if work is not None and not accepted:
                cls._remove_scratch(work)

    @classmethod
    def split(
        cls,
        input_path: str,
        *,
        target_mb: float = 1900,
        encoder: str = "auto",
        on_progress: Progress | None = None,
        stop_event: Event | None = None,
        max_bytes: int | None = None,
        work_root: str | Path | None = None,
    ) -> list[str] | None:
        """Encode a bounded set of independently playable MP4 parts from the original."""
        target, cap = cls._limits(target_mb, max_bytes)
        source = Path(input_path).absolute()
        work = None
        accepted = False
        try:
            _stop_if_requested(stop_event)
            video = cls._probe(source, stop_event)
            gpu = cls.detect_gpu_encoder(encoder, stop_event=stop_event)
            budget = target * 9 // 10
            if not budget:
                raise CompressionLimitError("The byte limit is too small for MP4 parts.")
            # Increase the part count rather than downscaling if the source geometry would
            # otherwise exceed the bitrate floor. Keep the overall part count bounded.
            floor_kbps = max(cls._MIN_VIDEO_KBPS, math.ceil(video.width * video.height * video.fps * cls._QUALITY_FLOOR / 1000))
            floor_bytes = video.fixed_bytes(video.duration) + math.ceil(floor_kbps * 1000 * (video.video_duration or video.duration) / 8)
            frame_count = max(1, math.floor(video.duration * video.fps))
            maximum = min(cls._MAX_PARTS, frame_count)
            parts = max(2, math.ceil(max(cls._file_size(source), floor_bytes) / budget))
            parts = min(maximum, parts)
            work = cls._new_scratch(work_root)
            for attempt in range(1, cls._SPLIT_ATTEMPTS + 1):
                _stop_if_requested(stop_event)
                if parts < 2 or parts > maximum:
                    break
                kbps = cls._budget_rate(budget, video, video.duration / parts)
                if kbps < cls._MIN_VIDEO_KBPS:
                    break
                with tempfile.TemporaryDirectory(prefix="attempt-", dir=work) as name:
                    scratch = Path(name)
                    try:
                        cls._encode(source, scratch, video, cap, kbps, gpu, on_progress, stop_event, part_count=parts)
                        children = sorted(scratch.glob("part-*.mp4"))
                        if not 2 <= len(children) <= cls._MAX_PARTS:
                            raise _InvalidMedia(f"Requested {parts} parts, got {len(children)} playable candidates.")
                        sizes = [cls._file_size(child) for child in children]
                        if min(sizes) <= 0:
                            raise _InvalidMedia("FFmpeg produced an empty MP4 part.")
                        largest = max(sizes)
                        logger.info("Split attempt %s/%s produced %s parts (largest %s bytes, cap %s)", attempt, cls._SPLIT_ATTEMPTS, len(children), largest, cap)
                        if largest <= cap:
                            cls._validate(children, video, stop_event)
                            _stop_if_requested(stop_event)
                            if any(cls._file_size(child) != size for child, size in zip(children, sizes)):
                                raise _InvalidMedia("A split part changed during validation.")
                            outputs = [str(child.replace(work / child.name)) for child in children]
                    except (_ProcessFailed, _InvalidMedia) as exc:
                        if gpu is None:
                            raise
                        logger.warning("%s split failed; retrying from the original on CPU (libx264): %s", cls.GPU_ENCODERS[gpu][1], exc)
                        gpu = None
                        continue
                    if largest > cap:
                        budget = budget * (target * 9 // 10) // largest
                        parts = max(parts + 1, math.ceil(parts * largest / cap))
                        continue
                accepted = True
                return outputs
            raise CompressionLimitError(f"Could not split {source.name} into independently playable parts within the {cap:,}-byte limit.")
        except _Cancelled:
            return None
        except OSError as exc:
            raise CompressionError(f"Split storage error for {source.name}: {exc}", recoverable=True) from exc
        finally:
            if work is not None and not accepted:
                cls._remove_scratch(work)
