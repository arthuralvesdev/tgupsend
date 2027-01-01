"""Unit tests for CLI/GUI entrypoint flag validation, config error handling, and signals."""

from __future__ import annotations

import io
import os
import signal
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import MagicMock, patch

import gui_uploader
import telegram_uploader
from tgupsend.core.config import DEFAULT_CONFIG, save_config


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

    @unittest.skipUnless(hasattr(signal, "SIGTERM"), "SIGTERM not available on this platform")
    def test_cli_sigterm_triggers_clean_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch = root / "watch"
            watch.mkdir()
            cfg_path = root / "config.json"
            save_config(
                DEFAULT_CONFIG | {
                    "bot_token": "123456:SAMPLE",
                    "chat_id": "-100123456789",
                    "telegram_api_id": "987654",
                    "telegram_api_hash": "abcdef",
                    "watch_folder": str(watch),
                    "watch_folders": [str(watch)],
                    "db_file": str(root / "sent.db"),
                    "log_file": str(root / "uploader.log"),
                },
                cfg_path,
            )

            registered = {}
            fake_engine = MagicMock()
            fake_engine.is_running.return_value = True

            def fake_signal(sig, handler):
                prev = registered.get(sig, signal.SIG_DFL)
                registered[sig] = handler
                return prev

            def trigger_sigterm():
                handler = registered[signal.SIGTERM]
                handler(signal.SIGTERM, None)

            fake_engine.start.side_effect = trigger_sigterm

            with (
                patch("sys.argv", ["telegram_uploader.py", str(cfg_path)]),
                patch("telegram_uploader.signal.signal", side_effect=fake_signal),
                patch("telegram_uploader.UploaderEngine", return_value=fake_engine),
            ):
                telegram_uploader.main()

            fake_engine.start.assert_called_once()
            fake_engine.stop.assert_called_once()
            self.assertEqual(registered[signal.SIGTERM], signal.SIG_DFL)


if __name__ == "__main__":
    unittest.main()
