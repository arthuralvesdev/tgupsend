"""
Desktop application launcher and runtime lifecycle management.
Configures Qt application, dark styling, system tray, and main window.
"""

from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from tgupsend.core.config import ConfigError, redact_log_text
from tgupsend.gui.tray import create_default_app_icon, AppTrayIcon
from tgupsend.gui.main_window import MainWindow
from tgupsend.gui.studio import apply_theme


def apply_dark_theme(app: QApplication) -> None:
    apply_theme(app)


def run_gui(config_path: Optional[str] = None, start_minimized: Optional[bool] = None) -> int:
    """Initializes Qt runtime and starts main GUI loop."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app.setApplicationName("tgupsend")
    app.setApplicationDisplayName("Telegram Media Uploader")
    app.setOrganizationName("tgupsend")
    app.setWindowIcon(create_default_app_icon())

    apply_dark_theme(app)

    try:
        window = MainWindow(config_path=config_path)
    except (ConfigError, OSError) as exc:
        message = QMessageBox(QMessageBox.Critical, "tgupsend could not start", redact_log_text(str(exc)))
        message.exec()
        return 1
    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    if tray_available:
        notifications_on = window.cfg.get("enable_notifications", True)
        tray = AppTrayIcon(parent=window, notifications_enabled=notifications_on)
        tray.show()
        window.set_tray_icon(tray)

    minimized = start_minimized if start_minimized is not None else bool(window.cfg.get("start_minimized", False))
    if not minimized:
        window.show()
        window.raise_()
        window.activateWindow()
    elif not tray_available:
        window.showMinimized()
    else:
        window.hide()
    try:
        return app.exec()
    finally:
        # Normal close waits for the worker via Qt. This covers external app.quit().
        window.worker.shutdown(wait=True)
