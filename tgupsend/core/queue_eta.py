"""Sample-based ETA for the single encoder and single uploader."""

from math import isfinite
from threading import Lock

_MIB = 1024**2


def _smooth(current: float | None, sample: float) -> float | None:
    if not isfinite(sample) or sample <= 0:
        return current
    if current is None:
        return sample
    # EWMA in log space: one outlier moves the rate by at most sqrt(2),
    # in either direction, but sustained changes still move the average.
    step = min(4.0, max(0.25, sample / current))
    return current * step**0.25


def _seconds(work: float | None, rate: float | None) -> float | None:
    if work == 0:
        return 0.0
    if work is not None and work > 0 and rate is not None:
        seconds = work / rate
        if isfinite(seconds):
            return seconds
    return None


class QueueEstimator:
    """Smooth successful transfer/encode samples without counting queue waits."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._upload_rate: float | None = None
        self._encode_rate: float | None = None
        self._media_rate: float | None = None
        self._output_ratio: float | None = None

    def record_upload(self, size_bytes: int, elapsed_seconds: float) -> None:
        """Record bytes uploaded and transfer time, excluding waits between jobs."""
        if elapsed_seconds > 0 and isfinite(elapsed_seconds):
            with self._lock:
                self._upload_rate = _smooth(self._upload_rate, size_bytes / elapsed_seconds)

    def record_encoding(
        self, source_bytes: int, output_bytes: int, elapsed_seconds: float,
        *, media_seconds: float | None = None,
    ) -> None:
        """Record a completed encode, optionally including its source video duration."""
        if source_bytes <= 0 or elapsed_seconds <= 0 or not isfinite(elapsed_seconds):
            return
        with self._lock:
            self._encode_rate = _smooth(self._encode_rate, source_bytes / elapsed_seconds)
            self._output_ratio = _smooth(self._output_ratio, output_bytes / source_bytes)
            if media_seconds is not None:
                self._media_rate = _smooth(self._media_rate, media_seconds / elapsed_seconds)

    def estimate(
        self, snapshot: dict, *, flood_seconds: float = 0, stalled: bool = False, delay: float = 0,
    ) -> dict:
        """Return MiB/s rates and ETAs from a snapshot of all outstanding work.

        ``ready`` and ``ready_bytes`` include queued and active transfers; the
        byte total can subtract bytes already sent. ``encoding_waiting`` and
        ``encoding_active`` count encodes, and ``encoding_bytes`` is their full
        source size. Optional ``encoding_remaining_bytes`` overrides this size
        for timing only, not output-size projection. ``encoding_media_seconds``
        can specify the total remaining duration of source media when known for
        the entire encoding backlog. ``encoding_output_bytes`` can override
        projection by historical output/source ratio. Missing work sizes make
        the corresponding ETA unknown. Counts default to zero.

        ``delay`` is applied between transfers, never after the last one.
        ``upload_delay_remaining`` can supply a cooldown already in progress;
        it expires concurrently with the flood window. Upload ETA charges all
        pending transfer work as if ready now; total ETA also accounts for each
        encode's release. A stalled queue has unknown ETAs even if blocked work
        is not represented in the snapshot; sample rates remain available.
        """
        with self._lock:
            upload_rate = self._upload_rate
            encode_rate = self._encode_rate
            media_rate = self._media_rate
            output_ratio = self._output_ratio

        encode_eta = upload_eta = total_eta = None
        if not stalled:
            ready = snapshot.get("ready", 0)
            encoding = snapshot.get("encoding_waiting", 0) + snapshot.get("encoding_active", 0)
            transfers = ready + encoding

            encode_eta = 0.0
            encoded_transfer = 0.0
            if encoding:
                source_bytes = snapshot.get("encoding_bytes")
                media_seconds = snapshot.get("encoding_media_seconds")
                if media_seconds is not None and media_seconds > 0 and media_rate is not None:
                    encode_eta = _seconds(media_seconds, media_rate)
                else:
                    encode_eta = _seconds(snapshot.get("encoding_remaining_bytes", source_bytes), encode_rate)

                output_bytes = snapshot.get("encoding_output_bytes")
                if output_bytes is None and source_bytes is not None and output_ratio is not None:
                    output_bytes = source_bytes * output_ratio
                encoded_transfer = _seconds(output_bytes, upload_rate)

            ready_transfer = _seconds(snapshot.get("ready_bytes"), upload_rate) if ready else 0.0
            if not transfers:
                upload_eta = total_eta = 0.0
            elif ready_transfer is not None and encoded_transfer is not None:
                spacing = max(0.0, delay)
                start = max(0.0, flood_seconds, snapshot.get("upload_delay_remaining", 0.0))
                upload_eta = start + ready_transfer + encoded_transfer + (transfers - 1) * spacing
                if not encoding:
                    total_eta = upload_eta
                elif encode_eta is not None:
                    # With only aggregate work sizes, approximate uniform encode
                    # releases and output sizes, serving the ready backlog first.
                    # For each release, completion is bounded below by its time
                    # plus the remaining transfer train. That term is linear in
                    # the release index, so checking first and last is enough.
                    total_eta = max(
                        upload_eta,
                        encode_eta / encoding + encoded_transfer + (encoding - 1) * spacing,
                        encode_eta + encoded_transfer / encoding,
                    )

        return {
            "upload_avg_mbps": upload_rate / _MIB if upload_rate is not None else None,
            "encode_avg_mbps": encode_rate / _MIB if encode_rate is not None else None,
            "encode_eta": encode_eta,
            "upload_eta": upload_eta,
            "total_eta": total_eta,
        }
