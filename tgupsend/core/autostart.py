"""
Cross-platform autostart management (Linux XDG Autostart & Windows Run Registry).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_launch_command() -> str:
    """Returns the appropriate launch command for the current executable."""
    if getattr(sys, "frozen", False):
        return f'"{os.path.abspath(sys.executable)}"'

    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    gui_script = os.path.join(repo_root, "gui_uploader.py")
    return f'"{sys.executable}" "{gui_script}"'


def is_autostart_supported() -> bool:
    """Returns True if autostart registration is supported on current OS."""
    return sys.platform.startswith("linux") or sys.platform.startswith("win")


def is_autostart_enabled() -> bool:
    """Checks whether tgupsend is currently registered to launch on boot/login."""
    if sys.platform.startswith("win"):
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as key:
                val, _ = winreg.QueryValueEx(key, "tgupsend")
                return bool(val)
        except Exception:
            return False
    elif sys.platform.startswith("linux"):
        desktop_file = Path.home() / ".config" / "autostart" / "tgupsend.desktop"
        return desktop_file.is_file()
    return False


def set_autostart(enabled: bool) -> bool:
    """Enables or disables system autostart. Returns True if operation succeeded."""
    if sys.platform.startswith("win"):
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, "tgupsend", 0, winreg.REG_SZ, get_launch_command())
                else:
                    try:
                        winreg.DeleteValue(key, "tgupsend")
                    except FileNotFoundError:
                        pass
            return True
        except Exception:
            return False
    elif sys.platform.startswith("linux"):
        autostart_dir = Path.home() / ".config" / "autostart"
        desktop_file = autostart_dir / "tgupsend.desktop"
        if enabled:
            try:
                autostart_dir.mkdir(parents=True, exist_ok=True)
                cmd = get_launch_command()
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=Telegram Media Uploader\n"
                    "Comment=Start tgupsend automatically on login\n"
                    f"Exec={cmd}\n"
                    "Icon=tgupsend\n"
                    "Terminal=false\n"
                    "Categories=Network;Utility;\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                desktop_file.write_text(content, encoding="utf-8")
                return True
            except OSError:
                return False
        else:
            try:
                if desktop_file.exists():
                    desktop_file.unlink()
                return True
            except OSError:
                return False
    return False
