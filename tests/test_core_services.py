"""Deterministic tests for the non-recording core services and Twitch API helpers."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from core.config import ConfigError, Settings, _parse_env_fallback, parse_bool
from core.helix import HelixClient
from core.service import BotService


def make_settings(**overrides):
    values = {
        "TWITCH_CLIENT_ID": "client",
        "TWITCH_CLIENT_SECRET": "secret",
        "TWITCH_BOT_ID": "100",
        "TWITCH_OWNER_ID": "200",
        "TWITCH_STREAM_POLL_SEC": "30",
        "TWITCH_MAX_LOG_AGE_DAYS": "0",
        "TWITCH_RECORDINGS_DIR": "chat_logs",
        "TWITCH_LOG_FILE": "off",
    }
    values.update(overrides)
    return Settings.from_values(values)


class ConfigTests(unittest.TestCase):
    def test_boolean_parser_accepts_common_values(self):
        for value in ("1", "true", "YES", "on", "да"):
            with self.subTest(value=value):
                self.assertTrue(parse_bool(value))
        for value in ("0", "false", "NO", "off", "нет"):
            with self.subTest(value=value):
                self.assertFalse(parse_bool(value))

    def test_boolean_parser_uses_default_for_unknown_value(self):
        self.assertTrue(parse_bool("perhaps", default=True))
        self.assertFalse(parse_bool("perhaps"))

    def test_settings_clamp_poll_interval_and_log_age(self):
        settings = make_settings(
            TWITCH_STREAM_POLL_SEC="1",
            TWITCH_MAX_LOG_AGE_DAYS="-20",
        )
        self.assertEqual(settings.stream_poll_sec, 10)
        self.assertEqual(settings.max_log_age_days, 0)
        self.assertIsNone(settings.log_file)

    def test_settings_normalize_logins_and_validate_required_values(self):
        settings = make_settings(
            TWITCH_BOT_LOGIN="@SomeBot",
            TWITCH_OWNER_LOGIN="ChannelName",
            TWITCH_BOT_ID="",
            TWITCH_OWNER_ID="",
        )
        self.assertEqual(settings.bot_login, "somebot")
        self.assertEqual(settings.owner_login, "channelname")
        self.assertEqual(settings.missing(), [])

        incomplete = make_settings(TWITCH_CLIENT_SECRET="", TWITCH_BOT_ID="", TWITCH_OWNER_ID="")
        self.assertGreaterEqual(len(incomplete.missing()), 3)

    def test_fallback_env_parser_handles_quotes_comments_and_export(self):
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                'export TWITCH_CLIENT_ID="abc def"\n'
                "TWITCH_OWNER_ID=200 # comment\n"
                'TWITCH_LOG_FILE="logs\\nlatest.log"\n',
                encoding="utf-8",
            )
            parsed = _parse_env_fallback(path)
        self.assertEqual(parsed["TWITCH_CLIENT_ID"], "abc def")
        self.assertEqual(parsed["TWITCH_OWNER_ID"], "200")
        self.assertEqual(parsed["TWITCH_LOG_FILE"], "logs\nlatest.log")


class HelixTests(unittest.TestCase):
    def test_user_access_token_works_without_client_secret(self):
        client = HelixClient("public-client", "", access_token="user-token")
        token = asyncio.run(client._ensure_token())
        self.assertEqual(token, "user-token")

    def test_user_token_provider_is_called_for_each_request(self):
        provider = AsyncMock(side_effect=["first-token", "rotated-token"])
        client = HelixClient("public-client", "", token_provider=provider)
        self.assertEqual(asyncio.run(client._ensure_token()), "first-token")
        self.assertEqual(asyncio.run(client._ensure_token()), "rotated-token")
        self.assertEqual(provider.await_count, 2)

    def test_shared_settings_do_not_require_client_secret(self):
        settings = make_settings(
            TWITCH_APP_MODE="shared",
            TWITCH_CLIENT_ID="",
            TWITCH_CLIENT_SECRET="",
            TWITCH_BOT_ID="",
            TWITCH_OWNER_ID="200",
        )
        self.assertEqual(settings.client_id, "o9mw0s6dcuf2t50fgqkbj51cgv7lm3")
        self.assertEqual(settings.client_secret, "")
        self.assertEqual(settings.missing(), [])

    def test_resolve_logins_normalizes_deduplicates_and_batches(self):
        client = HelixClient("id", "secret")
        client._get = AsyncMock(side_effect=[
            {"data": [{"login": f"user{i}", "id": str(i)} for i in range(100)]},
            {"data": [{"login": "user100", "id": "100"}]},
        ])
        names = [" @User0 ", "user0"] + [f"User{i}" for i in range(1, 101)] + ["", "123"]
        result = asyncio.run(client.resolve_logins(names))
        self.assertEqual(len(result), 101)
        self.assertEqual(result["user0"], "0")
        self.assertEqual(result["user100"], "100")
        self.assertEqual(client._get.await_count, 2)

    def test_resolve_ids_ignores_invalid_and_duplicate_ids(self):
        client = HelixClient("id", "secret")
        client._get = AsyncMock(return_value={
            "data": [{"id": "42", "login": "example"}]
        })
        result = asyncio.run(client.resolve_ids(["42", " 42 ", "not-an-id", ""]))
        self.assertEqual(result, {"42": "example"})
        client._get.assert_awaited_once()


class BotServiceTests(unittest.TestCase):
    def make_service(self):
        runner = type("Runner", (), {
            "is_running": False,
            "last_exit_requested": False,
            "last_exit_code": 1,
            "last_run_seconds": 10.0,
            "start": lambda self, settings: True,
            "stop": lambda self: None,
            "force_stop": lambda self: None,
            "join": lambda self, timeout=None: None,
            "reap": lambda self: None,
        })()
        with patch("core.BotRunner", return_value=runner):
            service = BotService(settings_loader=lambda: make_settings())
        return service

    def test_crash_schedules_increasing_restart_delay(self):
        service = self.make_service()
        service._was_running = True
        with patch("core.service.time.monotonic", return_value=100.0):
            service._check_exit()
        self.assertEqual(service._restart_at, 105.0)
        self.assertEqual(service._attempt, 1)

    def test_config_error_does_not_schedule_restart(self):
        service = self.make_service()
        service._was_running = True
        service.runner.last_exit_code = 2
        service._check_exit()
        self.assertFalse(service.restart_pending)
        self.assertEqual(service._attempt, 0)

    def test_stable_run_resets_backoff_before_next_crash(self):
        service = self.make_service()
        service._attempt = 4
        service._was_running = True
        service.runner.last_run_seconds = service.STABLE_RUN_SEC
        with patch("core.service.time.monotonic", return_value=200.0):
            service._check_exit()
        self.assertEqual(service._attempt, 1)
        self.assertEqual(service._restart_at, 205.0)

    def test_cancel_restart_resets_attempt_counter(self):
        service = self.make_service()
        service._attempt = 3
        service._restart_at = 500.0
        self.assertTrue(service.cancel_restart())
        self.assertFalse(service.restart_pending)
        self.assertEqual(service._attempt, 0)


if __name__ == "__main__":
    unittest.main()
