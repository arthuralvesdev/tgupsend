"""Privacy-safe application health collection and presentation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QIODevice, QSaveFile, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from tgupsend.core.config import get_watch_folders
from tgupsend.core.compressor import SUBPROCESS_EXTRA
from tgupsend.core.i18n import STRINGS, tr
from tgupsend.gui.studio import PRIMARY, icon


_HEALTH_FIELDS = (
    "connection", "state", "flood_wait_seconds", "next_retry_seconds",
    "monitor_folders", "disk_available", "ffmpeg", "ffprobe",
    "nvenc_listed", "nvenc_functional", "checked_at",
)

_LIVE_VALUES = {
    "connection": {"not connected", "connected", "disconnected", "connecting", "reconnecting"},
    "state": {"idle", "running", "paused", "stopped"},
}


def _version(executable: str) -> bool:
    """Return whether a media tool responds within a strict time and output bound."""
    path = shutil.which(executable)
    if not path:
        return False
    try:
        result = subprocess.run(
            [path, "-version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=3, check=False, close_fds=True, **SUBPROCESS_EXTRA,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _nvenc_status() -> tuple[bool, bool]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False, False
    try:
        listing = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
            timeout=3, check=False, close_fds=True, **SUBPROCESS_EXTRA,
        )
        if listing.returncode != 0:
            return False, False
        listed = b"h264_nvenc" in listing.stdout
        if not listed:
            return False, False
        try:
            test = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 "color=c=black:s=320x180:d=0.1", "-frames:v", "1", "-c:v", "h264_nvenc",
                 "-f", "null", "-"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False, close_fds=True, **SUBPROCESS_EXTRA,
            )
            return True, test.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return True, False
    except (OSError, subprocess.TimeoutExpired):
        return False, False


def collect_health(cfg: dict, live: dict) -> dict:
    """Collect bounded local health data; safe to call away from the GUI thread."""
    folders = get_watch_folders(cfg)
    unavailable = []
    for folder in folders:
        try:
            with os.scandir(folder):
                pass
        except OSError:
            unavailable.append(folder)
    try:
        free_bytes = shutil.disk_usage(os.path.dirname(os.path.abspath(cfg.get("db_file", "sent_files.db")))).free
    except OSError:
        free_bytes = None
    now = datetime.now(timezone.utc)
    flood_until = live.get("flood_until")
    next_due = live.get("next_due")

    def remaining(value: Any) -> int | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return max(0, int(value - now.timestamp()))
        return None

    nvenc_listed, nvenc_functional = _nvenc_status()
    return {
        **{key: live.get(key) if live.get(key) in allowed else "unknown" for key, allowed in _LIVE_VALUES.items()},
        "flood_wait_seconds": remaining(flood_until),
        "next_retry_seconds": remaining(next_due),
        "monitor_folders": {"configured": len(folders), "available": len(folders) - len(unavailable)},
        "unavailable_local": unavailable,
        "disk_available": free_bytes,
        "ffmpeg": _version("ffmpeg"),
        "ffprobe": _version("ffprobe"),
        "nvenc_listed": nvenc_listed,
        "nvenc_functional": nvenc_functional,
        "checked_at": now.isoformat(),
    }


class HealthPanel(QWidget):
    """Health view that accepts snapshots collected outside the GUI thread."""

    request_refresh = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        card = QFrame()
        card.setObjectName("studioCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(12)
        self._form = QFormLayout()
        self._form.setSpacing(10)
        card_layout.addLayout(self._form)
        self._values: dict[str, QLabel] = {}
        self._row_labels: dict[str, QLabel] = {}
        for key in _HEALTH_FIELDS:
            value = QLabel("—")
            value.setTextFormat(Qt.PlainText)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self._form.addRow(tr(f"health.row.{key}"), value)
            self._values[key] = value
            row_label = self._form.labelForField(value)
            if isinstance(row_label, QLabel):
                row_label.setObjectName("studioMuted")
                self._row_labels[key] = row_label
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.refresh_button = QPushButton(tr("common.refresh"))
        self.refresh_button.setCursor(Qt.PointingHandCursor)
        self.refresh_button.setIcon(icon("refresh", PRIMARY))
        self.refresh_button.clicked.connect(self.request_refresh.emit)
        actions.addWidget(self.refresh_button)
        self.export_button = QPushButton(tr("health.export_json"))
        self.export_button.setCursor(Qt.PointingHandCursor)
        self.export_button.clicked.connect(self._export)
        self.export_button.setEnabled(False)
        actions.addWidget(self.export_button)
        actions.addStretch()
        card_layout.addLayout(actions)
        layout.addWidget(card)
        layout.addStretch(1)
        self._snapshot: dict[str, Any] = {}
        self._raw_snapshot: dict[str, Any] = {}

    def retranslate_ui(self) -> None:
        """Refresh form labels, buttons, and rendered snapshot values for the active language."""
        for key, label in self._row_labels.items():
            label.setText(tr(f"health.row.{key}"))
        self.refresh_button.setText(tr("common.refresh"))
        self.export_button.setText(tr("health.export_json"))
        if self._raw_snapshot:
            self.set_snapshot(self._raw_snapshot)

    def set_snapshot(self, snapshot: dict) -> None:
        self._raw_snapshot = dict(snapshot)
        safe_snapshot: dict[str, Any] = {}
        for key in _HEALTH_FIELDS:
            value = snapshot.get(key)
            if key in _LIVE_VALUES and isinstance(value, str) and value in _LIVE_VALUES[key] | {"unknown"}:
                safe_snapshot[key] = value
            elif key == "checked_at" and isinstance(value, str):
                try:
                    safe_snapshot[key] = datetime.fromisoformat(value).isoformat()
                except ValueError:
                    pass
            elif key in ("flood_wait_seconds", "next_retry_seconds", "disk_available"):
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    safe_snapshot[key] = value
            elif key in ("ffmpeg", "ffprobe", "nvenc_listed", "nvenc_functional") and isinstance(value, bool):
                safe_snapshot[key] = value
            elif key == "monitor_folders" and isinstance(value, dict):
                safe_snapshot[key] = {
                    field: value[field]
                    for field in ("configured", "available")
                    if isinstance(value.get(field), int) and not isinstance(value.get(field), bool) and value[field] >= 0
                }
        self._snapshot = safe_snapshot
        self.export_button.setEnabled(bool(safe_snapshot))
        for key, label in self._values.items():
            value = self._snapshot.get(key)
            if key == "monitor_folders" and isinstance(value, dict):
                text = tr(
                    "health.folders_value",
                    available=value.get("available", 0),
                    configured=value.get("configured", 0),
                )
                paths = snapshot.get("unavailable_local") or []
                if paths:
                    text += tr("health.folders_unavailable_suffix", count=len(paths))
                label.setToolTip("\n".join(paths))
            elif key == "disk_available" and isinstance(value, int):
                text = f"{value / (1024 ** 3):.1f} GiB"
            elif value is None:
                text = "—"
            elif key in ("connection", "state"):
                text = tr(f"state.{value}") if f"state.{value}" in STRINGS else str(value)
            elif key == "flood_wait_seconds":
                text = tr("health.flood_remaining", seconds=value) if value else tr("health.flood_none")
            elif key == "next_retry_seconds":
                text = tr("health.retry_in", seconds=value) if value else tr("health.retry_due")
            elif isinstance(value, bool):
                text = tr("common.available") if value else tr("common.unavailable")
            else:
                text = str(value)
            label.setText(text)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("health.export_dialog_title"), "health-report.json", tr("health.export_dialog_filter"),
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if path:
            output = QSaveFile(path)
            data = (json.dumps(self._snapshot, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data) or not output.commit():
                output.cancelWriting()
                QMessageBox.warning(self, tr("health.export_failed_title"), tr("health.export_failed_body"))
