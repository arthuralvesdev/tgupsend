"""Unit tests for CLI/GUI entrypoint flag validation, config error handling, and signals."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import gui_uploader
import telegram_uploader


class TestEntrypointFlagsAndErrors(unittest.TestCase):
    def test_cli_rejects_unknown_short_and_long_flags_without_creating_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                for flag in ("-foo", "--unknown-flag"):
                    stderr = io.StringIO()
                    with patch("sys.argv", ["telegram_uploader.py", flag]), redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as ctx:
                            telegram_uploader.main()
                    self.assertEqual(ctx.exception.code, 2)
                    self.assertIn(flag, stderr.getvalue())
                    self.assertFalse((Path(tmp) / flag).exists())
            finally:
                os.chdir(old_cwd)

    def test_gui_entrypoint_rejects_unknown_short_and_long_flags(self):
        for flag in ("-foo", "--unknown-flag"):
            stderr = io.StringIO()
            with patch("sys.argv", ["gui_uploader.py", flag]), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as ctx:
                    gui_uploader.main()
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn(flag, stderr.getvalue())

    def test_cli_handles_invalid_json_config_cleanly_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_cfg = Path(tmp) / "bad_config.json"
            bad_cfg.write_text("{not valid json", encoding="utf-8")
            for argv, entry in (
                (["telegram_uploader.py", str(bad_cfg)], telegram_uploader.main),
                (["gui_uploader.py", "--cli", str(bad_cfg)], gui_uploader.main),
            ):
                stderr = io.StringIO()
                with patch("sys.argv", argv), redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as ctx:
                        entry()
                self.assertEqual(ctx.exception.code, 1)
                output = stderr.getvalue()
                self.assertIn("could not start", output.lower())
                self.assertNotIn("Traceback", output)


if __name__ == "__main__":
    unittest.main()
