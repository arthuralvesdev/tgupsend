"""
System tray integration and native OS notifications for tgupsend.
Supports Windows, macOS, and Linux system trays.
"""

from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal, QPoint
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QPolygon
from PySide6.QtWidgets import (
    QSystemTrayIcon,
    QMenu,
    QWidget,
)

from tgupsend.core.i18n import tr


def create_default_app_icon(size: int = 64) -> QIcon:
    """Generates a standalone crisp Telegram-blue icon programmatically, using assets/icon.png if present."""
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    asset_icon = os.path.join(repo_root, "assets", "icon.png")
    if os.path.isfile(asset_icon):
        icon = QIcon(asset_icon)
        if not icon.isNull():
            return icon

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    # Blue circle
    painter.setBrush(QColor("#2481CC"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, size - 4, size - 4)

    # White paper plane icon
    painter.setBrush(QColor("#FFFFFF"))
    # Coordinates normalized for 64x64
    poly = QPolygon([
        QPoint(int(size * 0.22), int(size * 0.48)),
        QPoint(int(size * 0.78), int(size * 0.26)),
        QPoint(int(size * 0.46), int(size * 0.74)),
        QPoint(int(size * 0.42), int(size * 0.54)),
    ])
    painter.drawPolygon(poly)
    painter.end()

    return QIcon(pixmap)


class AppTrayIcon(QSystemTrayIcon):
    """System tray icon with context menu and native toast notifications."""

    request_show_window = Signal()
    request_toggle_pause = Signal()
    request_open_settings = Signal()
    request_quit = Signal()

    def __init__(self, parent: Optional[QWidget] = None, notifications_enabled: bool = True):
        super().__init__(create_default_app_icon(), parent)
        self.notifications_enabled = bool(notifications_enabled)
        self._is_running: Optional[bool] = None
        self._is_paused: bool = False
        self.setToolTip(tr("tray.tooltip"))

        self.menu = QMenu(parent)
        self._init_menu()
        self.setContextMenu(self.menu)

        self.activated.connect(self._on_activated)

    def _init_menu(self) -> None:
        self.action_show = self.menu.addAction(tr("tray.open_dashboard"))
        self.action_show.triggered.connect(self.request_show_window.emit)

        self.action_status = self.menu.addAction(tr("tray.status_idle"))
        self.action_status.setEnabled(False)

        self.menu.addSeparator()

        self.action_pause = self.menu.addAction(tr("tray.pause_uploads"))
        self.action_pause.triggered.connect(self.request_toggle_pause.emit)

        self.action_settings = self.menu.addAction(tr("tray.settings"))
        self.action_settings.triggered.connect(self.request_open_settings.emit)

        self.menu.addSeparator()

        self.action_quit = self.menu.addAction(tr("tray.quit"))
        self.action_quit.triggered.connect(self.request_quit.emit)

    def retranslate_ui(self) -> None:
        """Refresh tray tooltip and menu labels for the active language."""
        self.setToolTip(tr("tray.tooltip"))
        self.action_show.setText(tr("tray.open_dashboard"))
        self.action_settings.setText(tr("tray.settings"))
        self.action_quit.setText(tr("tray.quit"))
        if self._is_running is None:
            self.action_status.setText(tr("tray.status_idle"))
            self.action_pause.setText(tr("tray.pause_uploads"))
        else:
            self.set_engine_state(self._is_running, self._is_paused)

    def set_engine_state(self, is_running: bool, is_paused: bool) -> None:
        """Updates tray menu labels according to engine status."""
        self._is_running = bool(is_running)
        self._is_paused = bool(is_paused)
        if not is_running:
            self.action_status.setText(tr("tray.status_stopped"))
            self.action_pause.setEnabled(False)
            self.action_pause.setText(tr("tray.pause_uploads"))
        elif is_paused:
            self.action_status.setText(tr("tray.status_paused"))
            self.action_pause.setEnabled(True)
            self.action_pause.setText(tr("tray.resume_uploads"))
        else:
            self.action_status.setText(tr("tray.status_running"))
            self.action_pause.setEnabled(True)
            self.action_pause.setText(tr("tray.pause_uploads"))

    def set_notifications_enabled(self, enabled: bool) -> None:
        self.notifications_enabled = bool(enabled)

    def notify(self, title: str, message: str, icon: QSystemTrayIcon.MessageIcon = QSystemTrayIcon.Information) -> None:
        """Dispatches native desktop toast notification."""
        if not self.notifications_enabled:
            return
        if self.supportsMessages():
            self.showMessage(title, message, icon, 4000)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.request_show_window.emit()
