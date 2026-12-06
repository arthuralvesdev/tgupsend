"""
PySide6 desktop graphical interface for tgupsend.
"""

from tgupsend.gui.signals import EngineSignals, QtEventBridge
from tgupsend.gui.worker import EngineWorker
from tgupsend.gui.settings_dialog import SettingsDialog
from tgupsend.gui.main_window import MainWindow
from tgupsend.gui.tray import AppTrayIcon, create_default_app_icon
from tgupsend.gui.app import run_gui
from tgupsend.gui.studio import apply_theme

__all__ = [
    "EngineSignals",
    "QtEventBridge",
    "EngineWorker",
    "SettingsDialog",
    "MainWindow",
    "AppTrayIcon",
    "create_default_app_icon",
    "run_gui",
    "apply_theme",
]
