"""Privacy-safe application health collection and presentation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QIODevice, QSaveFile, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QFormLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from tgupsend.core.config import get_watch_folders
from tgupsend.core.compressor import SUBPROCESS_EXTRA


_HEALTH_FIELDS = (
    "connection", "state", "flood_wait_seconds", "next_retry_seconds",
    "monitor_folders", "disk_available", "ffmpeg", "ffprobe",
    "nvenc_listed", "nvenc_functional", "checked_at",
)

_LIVE_VALUES = {
    "connection": {"not connected", "connected", "disconnected", "connecting", "reconnecting"},
    "state": {"idle", "running", "paused", "stopped"},
}
_CONNECTION_PT = {
    "not connected": "desconectado",
    "connected": "conectado",
    "disconnected": "desconectado",
    "connecting": "conectando",
    "reconnecting": "reconectando",
    "unknown": "desconhecido",
}
_STATE_PT = {
    "idle": "ocioso",
    "running": "em execução",
    "paused": "pausado",
    "stopped": "parado",
    "unknown": "desconhecido",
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
        self._form = QFormLayout()
        layout.addLayout(self._form)
        self._values: dict[str, QLabel] = {}
        for key, title in (
            ("connection", "Conexão"), ("state", "Estado"),
            ("flood_wait_seconds", "Limite de taxa do Telegram"),
            ("next_retry_seconds", "Próxima tentativa"),
            ("monitor_folders", "Pastas monitoradas"), ("disk_available", "Espaço livre no disco"),
            ("ffmpeg", "FFmpeg"), ("ffprobe", "FFprobe"),
            ("nvenc_listed", "Suporte a NVENC listado"),
            ("nvenc_functional", "NVENC funcional"), ("checked_at", "Verificado em (UTC)"),
        ):
            value = QLabel("—")
            value.setTextFormat(Qt.PlainText)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self._form.addRow(title, value)
            self._values[key] = value
        self.refresh_button = QPushButton("Atualizar")
        self.refresh_button.clicked.connect(self.request_refresh.emit)
        layout.addWidget(self.refresh_button)
        self.export_button = QPushButton("Exportar JSON sem dados sensíveis")
        self.export_button.clicked.connect(self._export)
        self.export_button.setEnabled(False)
        layout.addWidget(self.export_button)
        layout.addStretch(1)
        self._snapshot: dict[str, Any] = {}

    def set_snapshot(self, snapshot: dict) -> None:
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
                text = f"{value.get('available', 0)} disponíveis / {value.get('configured', 0)} configuradas"
                paths = snapshot.get("unavailable_local") or []
                if paths:
                    text += f" · {len(paths)} indisponíveis (passe o mouse)"
                label.setToolTip("\n".join(paths))
            elif key == "disk_available" and isinstance(value, int):
                text = f"{value / (1024 ** 3):.1f} GiB"
            elif value is None:
                text = "—"
            elif key == "connection":
                text = _CONNECTION_PT.get(str(value), str(value))
            elif key == "state":
                text = _STATE_PT.get(str(value), str(value))
            elif key == "flood_wait_seconds":
                text = f"{value} s restantes" if value else "Sem limite ativo"
            elif key == "next_retry_seconds":
                text = f"Em {value} s" if value else "Pronta agora (sujeita ao monitoramento e conexão)"
            elif isinstance(value, bool):
                text = "Disponível" if value else "Indisponível"
            else:
                text = str(value)
            label.setText(text)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar diagnóstico de saúde", "health-report.json", "JSON (*.json)",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if path:
            output = QSaveFile(path)
            data = (json.dumps(self._snapshot, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data) or not output.commit():
                output.cancelWriting()
                QMessageBox.warning(self, "Relatório não salvo", "Verifique as permissões de escrita e o espaço em disco.")
