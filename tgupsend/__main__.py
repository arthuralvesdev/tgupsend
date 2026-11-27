"""
Entrypoint for `python -m tgupsend`.
Launches Desktop GUI by default, or CLI mode if `--cli` is provided.
"""

from gui_uploader import main


if __name__ == "__main__":
    main()
