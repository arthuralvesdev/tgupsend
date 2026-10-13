"""
Entrypoint for `python -m tgupsend`.
Launches Desktop GUI by default, or CLI mode if `--cli` is provided.
"""

import os
import sys

# Ensure repository root is in sys.path
repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

# Auto-reexec inside local virtualenv if running outside one and dependencies are missing
if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
    venv_python = os.path.join(repo_root, ".venv", "bin", "python")
    if os.path.isfile(venv_python) and os.access(venv_python, os.X_OK):
        try:
            import telethon  # noqa: F401
            if "--cli" not in sys.argv:
                import PySide6  # noqa: F401
        except ImportError:
            os.execv(venv_python, [venv_python] + sys.argv)
def main():
    if "--cli" in sys.argv:
        from telegram_uploader import main as cli_main
        cli_main()
    else:
        from tgupsend.gui.app import run_gui
        config_path = "config.json"
        for arg in sys.argv[1:]:
            if not arg.startswith("--"):
                config_path = arg
                break
        start_min = True if ("--minimized" in sys.argv or "-m" in sys.argv) else None
        sys.exit(run_gui(config_path=config_path, start_minimized=start_min))


if __name__ == "__main__":
    main()
