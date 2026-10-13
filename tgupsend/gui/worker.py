"""
Qt Worker managing UploaderEngine lifecycle in background threads.
Ensures UI responsiveness and thread-safe control.
"""

from __future__ import annotations

import logging
from typing import Dict, Any, Optional

from PySide6.QtCore import QObject, QThread, Signal

from tgupsend.core.events import EventEmitter, EventType
from tgupsend.core.config import setup_logging
from tgupsend.core.engine import UploaderEngine
from tgupsend.gui.signals import EngineSignals, QtEventBridge

logger = logging.getLogger("TelegramUploader")


class EngineWorker(QObject):
    """
    Controller that interfaces Qt UI actions with the core UploaderEngine.
    Safe to invoke from UI main thread.
    """

    engine_started = Signal()
    engine_stopped = Signal()
    engine_paused = Signal()
    engine_resumed = Signal()

    def __init__(self, cfg: Dict[str, Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.cfg = dict(cfg)
        self.emitter = EventEmitter()
        setup_logging("uploader.log", emitter=self.emitter)
        self.signals = EngineSignals(self)
        self.bridge = QtEventBridge(self.emitter, self.signals)
        self.engine = UploaderEngine(self.cfg, emitter=self.emitter)
        self._thread: Optional[QThread] = None

    def connect_telegram(self) -> bool:
        """Attempts connection to Telegram MTProto."""
        return self.engine.connect()

    def start(self) -> None:
        """Starts monitoring and upload engine."""
        if not self.engine.is_running():
            self.engine.start()
            self.engine_started.emit()

    def pause(self) -> None:
        """Pauses processing."""
        if self.engine.is_running() and not self.engine.is_paused():
            self.engine.pause()
            self.engine_paused.emit()

    def resume(self) -> None:
        """Resumes processing."""
        if self.engine.is_running() and self.engine.is_paused():
            self.engine.resume()
            self.engine_resumed.emit()

    def stop(self) -> None:
        """Stops engine cleanly."""
        if self.engine.is_running():
            self.engine.stop()
            self.engine_stopped.emit()

    def is_running(self) -> bool:
        return self.engine.is_running()

    def is_paused(self) -> bool:
        return self.engine.is_paused()

    def reload_config(self, new_cfg: Dict[str, Any]) -> None:
        """Stops current engine, updates configuration, and re-initializes engine."""
        was_running = self.engine.is_running()
        if was_running:
            self.stop()

        self.cfg = dict(new_cfg)
        self.engine = UploaderEngine(self.cfg, emitter=self.emitter)

        if was_running:
            self.start()
