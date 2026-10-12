"""
Unit tests for PySide6 signal bridge and engine worker.
"""

import sys
import unittest
from PySide6.QtCore import QCoreApplication

from tgupsend.core.events import EventEmitter, EventType
from tgupsend.gui.signals import EngineSignals, QtEventBridge


# Ensure QCoreApplication exists for Qt Signals in headless test environment
app = QCoreApplication.instance() or QCoreApplication(sys.argv)


class TestQtBridge(unittest.TestCase):

    def test_signal_bridge_upload_progress(self):
        emitter = EventEmitter()
        signals = EngineSignals()
        bridge = QtEventBridge(emitter, signals)

        received = []

        def on_upload_progress(path, filename, sent, total, speed, pct, bar):
            received.append({
                "path": path,
                "filename": filename,
                "sent": sent,
                "total": total,
                "speed": speed,
                "pct": pct,
                "bar": bar,
            })

        signals.upload_progress.connect(on_upload_progress)

        emitter.emit(
            EventType.UPLOAD_PROGRESS,
            path="/tmp/video.mp4",
            filename="video.mp4",
            sent_bytes=500,
            total_bytes=1000,
            speed_mb=12.5,
            pct=50,
            bar="[#####-----]",
        )

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["filename"], "video.mp4")
        self.assertEqual(received[0]["pct"], 50)
        self.assertEqual(received[0]["speed"], 12.5)

    def test_signal_bridge_status_and_logs(self):
        emitter = EventEmitter()
        signals = EngineSignals()
        bridge = QtEventBridge(emitter, signals)

        statuses = []
        logs = []

        signals.status_changed.connect(lambda s, d: statuses.append((s, d)))
        signals.log_received.connect(lambda lvl, msg, ts: logs.append((lvl, msg)))

        emitter.emit(EventType.STATUS_CHANGED, status="running", foo="bar")
        emitter.emit(EventType.LOG, level="INFO", message="Test log message")

        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0][0], "running")
        self.assertEqual(statuses[0][1].get("foo"), "bar")

        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0][0], "INFO")
        self.assertEqual(logs[0][1], "Test log message")


if __name__ == "__main__":
    unittest.main()
