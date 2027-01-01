"""Unit tests for SOCKS5/HTTP proxy config validation, secret redaction, transport, and GUI."""

from __future__ import annotations

import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from tgupsend.core.client import DeliveryError, TelegramMTProtoBot, build_telethon_proxy
from tgupsend.core.config import DEFAULT_CONFIG, DEFAULT_PROXY, redact_log_text, register_log_secrets, validate_config
from tgupsend.core.i18n import get_language, set_language
from tgupsend.gui.settings_dialog import SettingsDialog


app = QApplication.instance() or QApplication(sys.argv)


class TestProxySupport(unittest.TestCase):
    def _base_cfg(self) -> dict:
        return {
            **DEFAULT_CONFIG,
            "bot_token": "123456:SAMPLE",
            "chat_id": "-100111111111",
            "telegram_api_id": "987654",
            "telegram_api_hash": "abcdef",
            "watch_folder": "/tmp/watch",
        }

    def test_proxy_config_validation_and_password_redaction(self):
        cfg = self._base_cfg()
        self.assertEqual(validate_config(cfg), [])
        valid_proxy = {
            **DEFAULT_PROXY,
            "enabled": True,
            "scheme": "socks5",
            "host": "127.0.0.1",
            "port": 1080,
            "username": "alice",
            "password": "super-secret-proxy-password",
        }
        self.assertEqual(validate_config(cfg | {"proxy": valid_proxy}), [])
        register_log_secrets(cfg | {"proxy": valid_proxy})
        self.assertNotIn("super-secret-proxy-password", redact_log_text("proxy auth super-secret-proxy-password failed"))

        self.assertTrue(any("proxy.host" in e for e in validate_config(cfg | {"proxy": {**valid_proxy, "host": ""}})))
        self.assertTrue(any("proxy.port" in e for e in validate_config(cfg | {"proxy": {**valid_proxy, "port": 70000}})))
        self.assertTrue(any("proxy.scheme" in e for e in validate_config(cfg | {"proxy": {**valid_proxy, "scheme": "ftp"}})))

    def test_build_telethon_proxy_passes_dict_and_handles_missing_socks_library(self):
        proxy_cfg = {
            "enabled": True,
            "scheme": "http",
            "host": "proxy.local",
            "port": 8080,
            "username": "user",
            "password": "pw",
        }
        self.assertIsNone(build_telethon_proxy({"enabled": False}))

        with patch("tgupsend.core.client.importlib.util.find_spec", return_value=None):
            with self.assertRaises(DeliveryError) as ctx:
                build_telethon_proxy(proxy_cfg)
            self.assertEqual(ctx.exception.kind, "auth")
            self.assertIn("python-socks", str(ctx.exception))

        with patch("tgupsend.core.client.importlib.util.find_spec", return_value=object()):
            built = build_telethon_proxy(proxy_cfg)
            self.assertEqual(
                built,
                {
                    "proxy_type": "http",
                    "addr": "proxy.local",
                    "port": 8080,
                    "rdns": True,
                    "username": "user",
                    "password": "pw",
                },
            )
            fake_client = MagicMock()
            with patch("tgupsend.core.client.TelegramClient", return_value=fake_client) as mock_tc:
                bot = TelegramMTProtoBot("123456:SAMPLE", "-100111111111", 987654, "abcdef", proxy=proxy_cfg)
                self.addCleanup(bot.close)
                self.assertEqual(mock_tc.call_args.kwargs["proxy"], built)

    def test_settings_dialog_proxy_persistence_and_connection_test_forwarding(self):
        self.addCleanup(set_language, get_language())
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._base_cfg() | {
                "watch_folder": tmp,
                "language": "en",
                "proxy": {
                    "enabled": True,
                    "scheme": "socks5",
                    "host": "127.0.0.1",
                    "port": 1081,
                    "username": "u1",
                    "password": "p1",
                },
            }
            dialog = SettingsDialog(cfg)
            self.addCleanup(dialog.close)
            self.assertTrue(dialog.chk_proxy_enabled.isChecked())
            self.assertEqual(dialog.input_proxy_host.text(), "127.0.0.1")
            self.assertEqual(dialog.spin_proxy_port.value(), 1081)
            self.assertTrue(dialog.input_proxy_host.isEnabled())

            data = dialog.get_config_dict()
            self.assertEqual(data["proxy"]["port"], 1081)
            self.assertEqual(data["proxy"]["password"], "p1")

            fake_bot = MagicMock()
            fake_bot.check_connection.return_value = True
            with patch("tgupsend.gui.settings_dialog.TelegramMTProtoBot", return_value=fake_bot) as mock_bot:
                dialog._test_connection(data)
                self.assertEqual(mock_bot.call_args.kwargs["proxy"], data["proxy"])

            dialog.chk_proxy_enabled.setChecked(False)
            self.assertFalse(dialog.input_proxy_host.isEnabled())


if __name__ == "__main__":
    unittest.main()
