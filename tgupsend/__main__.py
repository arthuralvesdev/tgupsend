"""
Entrypoint for `python -m tgupsend`.
Launches Desktop GUI by default, or CLI mode if `--cli` is provided.
"""

import sys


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
        sys.exit(run_gui(config_path=config_path))


if __name__ == "__main__":
    main()
