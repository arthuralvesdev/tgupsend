import io
import json
import logging
import os
from contextlib import redirect_stderr
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tgupsend.core import config
from tgupsend.core.events import EventEmitter, EventType


def _records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestConfig(unittest.TestCase):
    def test_old_file_keeps_custom_values_and_gets_new_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"target_size_mb": "1980", "max_file_size_mb": 2000, "other": "keep"}', encoding="utf-8")
            loaded = config.load_config(path)

        self.assertEqual(loaded["other"], "keep")
        self.assertEqual(float(loaded["target_size_mb"]), 1980)
        self.assertFalse(loaded["split_oversize"])
        self.assertEqual(loaded["reconciliation_interval_seconds"], 120)
        self.assertEqual(loaded["theme"], "dark")

    def test_invalid_json_errors_identify_location_without_source_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{\n"bot_token": "example-credential",\n}', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"config\.json.*line \d+, column \d+") as failure:
                config.load_config(path)
            self.assertNotIn("example-credential", str(failure.exception))

            path.write_text('[{"bot_token": "example-credential"}]', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"config\.json.*JSON object") as failure:
                config.load_config(path)
            self.assertNotIn("example-credential", str(failure.exception))

    def test_rejects_unusable_limits_at_load_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"max_file_size_mb": 4000, "target_size_mb": 1900}', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"max_file_size_mb.*Telegram limit"):
                config.load_config(path)

            path.write_text('{"max_file_size_mb": 4000, "target_size_mb": 2000}', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"target_size_mb.*Telegram limit"):
                config.load_config(path)

            path.write_text('{"max_file_size_mb": 100, "target_size_mb": 100}', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"target_size_mb.*max_file_size_mb"):
                config.load_config(path)

            path.write_text('{"upload_workers": 0, "reconciliation_interval_seconds": "NaN"}', encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, r"upload_workers.*reconciliation_interval_seconds"):
                config.load_config(path)

    def test_rejects_invalid_appearance_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for value in ('"unknown"', "[]"):
                with self.subTest(value=value):
                    path.write_text(f'{{"theme": {value}}}', encoding="utf-8")
                    with self.assertRaisesRegex(config.ConfigError, "Parameter 'theme'"):
                        config.load_config(path)

    def test_failed_save_preserves_previous_config_and_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            config.save_config({"watch_folder": "original"}, path)
            original = path.read_bytes()
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)

            with self.assertRaises(config.ConfigError):
                config.save_config({"watch_folder": "replacement", "unserializable": object()}, path)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_portable_defaults_and_custom_profile_data_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(sys, "frozen", False, create=True):
                self.assertEqual(config.resolve_config_path(), str(Path.cwd() / "config.json"))
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(root / "app.exe")):
                self.assertEqual(config.resolve_config_path(), str(root / "config.json"))

            profile = root / "profile" / "config.json"
            raw = {"watch_folders": ["incoming", str(root / "shared")], "db_file": "queue.sqlite3"}
            runtime = config.resolve_profile_paths(profile, raw)
            self.assertEqual(config.get_watch_folders(runtime), [str(profile.parent / "incoming"), str(root / "shared")])
            self.assertEqual(runtime["db_file"], str(profile.parent / "queue.sqlite3"))
            self.assertEqual(runtime["telegram_session_name"], str(profile.parent / "telegram_uploader"))
            self.assertEqual(runtime["log_file"], str(profile.parent / "uploader.log"))
            self.assertEqual(raw["watch_folders"][0], "incoming")
            self.assertEqual(raw["db_file"], "queue.sqlite3")

    def test_get_ignored_folders_allows_explicit_empty_and_defaults_when_missing_or_invalid(self):
        self.assertEqual(config.get_ignored_folders(None), {"screens"})
        self.assertEqual(config.get_ignored_folders({}), {"screens"})
        self.assertEqual(config.get_ignored_folders({"ignored_folders": None}), {"screens"})
        self.assertEqual(config.get_ignored_folders({"ignored_folders": 123}), {"screens"})
        self.assertEqual(config.get_ignored_folders({"ignored_folders": []}), set())
        self.assertEqual(config.get_ignored_folders({"ignored_folders": ""}), set())
        self.assertEqual(config.get_ignored_folders({"ignored_folders": " , "}), set())
        self.assertEqual(config.get_ignored_folders({"ignored_folders": ["Temp", "Previews"]}), {"temp", "previews"})
        self.assertEqual(config.get_ignored_folders({"ignored_folders": "Temp, Previews"}), {"temp", "previews"})

    def test_env_vars_override_config_file_and_do_not_leak_on_save_or_logs(self):
        env_token = "999888777:ENV_SECRET_TOKEN_XYZ123456789"
        env_hash = "env_secret_api_hash_9876543210"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps({
                    "bot_token": "",
                    "chat_id": "-100123456789",
                    "telegram_api_id": "",
                    "telegram_api_hash": "",
                    "watch_folder": tmp,
                }),
                encoding="utf-8",
            )
            if os.name == "posix":
                os.chmod(path, 0o644)

            with patch.dict(
                os.environ,
                {
                    "TGUPSEND_BOT_TOKEN": env_token,
                    "TGUPSEND_API_ID": "424242",
                    "TGUPSEND_API_HASH": env_hash,
                },
                clear=False,
            ):
                loaded = config.load_config(path)
                self.assertEqual(loaded["bot_token"], env_token)
                self.assertEqual(loaded["telegram_api_id"], "424242")
                self.assertEqual(loaded["telegram_api_hash"], env_hash)
                self.assertEqual(config.validate_config(loaded), [])

                # Secrets from env vars are automatically redacted
                redacted = config.redact_log_text(f"token={env_token} hash={env_hash} id=424242")
                self.assertNotIn(env_token, redacted)
                self.assertNotIn(env_hash, redacted)

                # POSIX permissions hardened on load
                if os.name == "posix":
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

                # Saving non-credential changes must not persist env-injected secrets to disk
                config.save_config(loaded | {"theme": "light"}, path)
                on_disk = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(on_disk["theme"], "light")
                self.assertEqual(on_disk["bot_token"], "")
                self.assertEqual(on_disk["telegram_api_hash"], "")
                if os.name == "posix":
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_invalid_env_api_id_raises_clean_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"chat_id": "-100123", "watch_folder": "/tmp"}', encoding="utf-8")
            with patch.dict(os.environ, {"TGUPSEND_API_ID": "not-a-number"}, clear=False):
                with self.assertRaisesRegex(config.ConfigError, r"TGUPSEND_API_ID"):
                    config.load_config(path)


class TestLogging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.logger = logging.getLogger("TelegramUploader")
        self.previous_handlers = tuple(self.logger.handlers)
        self.previous_level = self.logger.level
        self.previous_propagate = self.logger.propagate
        for handler in self.previous_handlers:
            self.logger.removeHandler(handler)
        self.addCleanup(self._restore_logger)
        for name, value in (("_registered_secrets", set()), ("_registered_pattern", None)):
            registry = patch.object(config, name, value)
            registry.start()
            self.addCleanup(registry.stop)

    def _restore_logger(self):
        for handler in tuple(self.logger.handlers):
            self.logger.removeHandler(handler)
            handler.close()
        for handler in self.previous_handlers:
            self.logger.addHandler(handler)
        self.logger.setLevel(self.previous_level)
        self.logger.propagate = self.previous_propagate

    def test_file_and_human_sinks_redact_messages_context_and_errors(self):
        log = self.directory / "uploader.log"
        console = io.StringIO()
        events = []
        emitter = EventEmitter()
        emitter.subscribe(events.append, EventType.LOG)
        known_hash = "mock-hash-known-even-when-unlabeled"
        known_id = "-100884442255"
        unknown_token = "987654:synthetic-shaped-value-not-a-credential"
        with redirect_stderr(console):
            logger = config.setup_logging(log, emitter, config={"telegram_api_hash": known_hash, "chat_id": known_id})
            try:
                raise RuntimeError(f"request included {known_hash}")
            except RuntimeError:
                logger.exception(
                    "Connection failed: destination %s via %s\nRetry later", known_id, unknown_token,
                    extra={"operation_id": "example-op", "state": "failed", "size_bytes": 2048, "duration_ms": 13.5,
                           "error": known_hash, "password": "not-in-allowlist"},
                )

        entry, = _records(log)
        self.assertEqual(entry["operation_id"], "example-op")
        self.assertEqual(entry["state"], "failed")
        self.assertEqual(entry["size_bytes"], 2048)
        self.assertEqual(entry["duration_ms"], 13.5)
        self.assertIn("RuntimeError", entry["exception"])
        self.assertNotIn("password", entry)
        event, = events
        for sink in (log.read_text(encoding="utf-8"), console.getvalue(), event.data["message"]):
            self.assertIn("Connection failed", sink)
            self.assertNotIn(known_hash, sink)
            self.assertNotIn(known_id, sink)
            self.assertNotIn(unknown_token, sink)
            self.assertNotIn("not-in-allowlist", sink)

    def test_reconfiguration_switches_file_and_ui_without_duplicate_output(self):
        old_file = self.directory / "first.log"
        new_file = self.directory / "second.log"
        first, second = EventEmitter(), EventEmitter()
        old_ui, new_ui = [], []
        first.subscribe(old_ui.append, EventType.LOG)
        second.subscribe(new_ui.append, EventType.LOG)
        console = io.StringIO()
        with redirect_stderr(console):
            config.setup_logging(old_file, first).info("first record")
            config.setup_logging(old_file, second).info("second record")
            config.setup_logging(new_file).info("third record")

        self.assertEqual([entry["message"] for entry in _records(old_file)], ["first record", "second record"])
        self.assertEqual([entry["message"] for entry in _records(new_file)], ["third record"])
        self.assertEqual(len(old_ui), 1)
        self.assertIn("first record", old_ui[0].data["message"])
        self.assertEqual(len(new_ui), 1)
        self.assertIn("second record", new_ui[0].data["message"])
        self.assertEqual(console.getvalue().count("second record"), 1)

    def test_stale_teardown_leaves_current_profile_open_and_active_teardown_releases_it(self):
        log = self.directory / "uploader.log"
        retired = self.directory / "retired.log"
        old, active = EventEmitter(), EventEmitter()
        events = []
        active.subscribe(events.append, EventType.LOG)
        with redirect_stderr(io.StringIO()):
            logger = config.setup_logging(log, old)
            config.setup_logging(log, active)
            config.close_logging(emitter=old)
            logger.info("current profile still open")
            config.close_logging(emitter=active)
            log.rename(retired)
            logger.info("console only")

        entry, = _records(retired)
        self.assertEqual(entry["message"], "current profile still open")
        self.assertFalse(log.exists())
        event, = events
        self.assertIn("current profile still open", event.data["message"])

    def test_legacy_records_roll_out_and_json_backups_are_bounded(self):
        log = self.directory / "uploader.log"
        legacy = "[2025-01-01 00:00:00] INFO     Legacy record\n"
        log.write_text(legacy, encoding="utf-8")
        with patch.object(config, "_LOG_MAX_BYTES", 400), patch.object(config, "_LOG_BACKUP_COUNT", 2):
            logger = config.setup_logging(log)
            self.assertEqual(log.with_suffix(".log.1").read_text(encoding="utf-8"), legacy)
            for index in range(5):
                logger.debug("Record %d: %s", index, "x" * 180)

        for backup, final_index in ((log, 4), (log.with_suffix(".log.1"), 3), (log.with_suffix(".log.2"), 2)):
            entry, = _records(backup)
            self.assertTrue(entry["message"].startswith(f"Record {final_index}: "))
        self.assertFalse(log.with_suffix(".log.3").exists())
