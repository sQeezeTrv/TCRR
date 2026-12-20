"""Regression tests for shared/public Twitch application mode.

All network calls are mocked; these tests never contact Twitch or use real credentials.
Run with: python -m unittest discover -v
"""
from __future__ import annotations

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from core.helix import HelixClient, HelixError
from core import public_auth


class PublicAuthTests(unittest.TestCase):
    def test_auth_request_rejects_unknown_role(self):
        with self.assertRaises(ValueError):
            public_auth.send_public_auth_request("admin")

    def test_auth_request_writes_role_to_control_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(public_auth, "AUTH_CONTROL_DIR", Path(folder)):
                public_auth.send_public_auth_request("owner")
            files = list(Path(folder).glob("*.auth"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_text(encoding="utf-8"), "owner")
            self.assertTrue(files[0].name.endswith("_owner.auth"))

    def test_saved_token_returns_valid_token_without_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "tokens.sqlite"
            with sqlite3.connect(db) as connection:
                connection.execute(
                    "CREATE TABLE tokens (user_id TEXT PRIMARY KEY, token TEXT, refresh TEXT)"
                )
                connection.execute(
                    "INSERT INTO tokens VALUES (?, ?, ?)", ("200", "valid-access", "refresh")
                )
            with patch.object(public_auth, "DB_PATH", db), patch.object(
                public_auth, "validate_access_token",
                new=AsyncMock(return_value={"user_id": "200", "client_id": "public"}),
            ) as validate:
                token = asyncio.run(public_auth.get_saved_access_token("public", "200"))
            self.assertEqual(token, "valid-access")
            validate.assert_awaited_once_with("public", "valid-access")
            with sqlite3.connect(db) as connection:
                row = connection.execute(
                    "SELECT token, refresh FROM tokens WHERE user_id='200'"
                ).fetchone()
            self.assertEqual(row, ("valid-access", "refresh"))

    def test_auth_control_directory_uses_state_storage(self):
        from core.paths import AUTH_CONTROL_DIR, STATE_DIR
        self.assertEqual(AUTH_CONTROL_DIR, STATE_DIR / "auth_control")

    def test_transient_validation_error_does_not_trigger_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "tokens.sqlite"
            with sqlite3.connect(db) as connection:
                connection.execute(
                    "CREATE TABLE tokens (user_id TEXT PRIMARY KEY, token TEXT, refresh TEXT)"
                )
                connection.execute(
                    "INSERT INTO tokens VALUES (?, ?, ?)",
                    ("200", "saved-access", "saved-refresh"),
                )
            with patch.object(public_auth, "DB_PATH", db), patch.object(
                public_auth, "validate_access_token",
                new=AsyncMock(side_effect=RuntimeError("Twitch token validation failed (HTTP 503).")),
            ) as validate, patch.object(
                public_auth.aiohttp, "ClientSession"
            ) as session:
                with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                    asyncio.run(public_auth.get_saved_access_token("public", "200"))
            validate.assert_awaited_once_with("public", "saved-access")
            session.assert_not_called()

    def test_rotated_token_pair_is_saved_together(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "tokens.sqlite"
            with sqlite3.connect(db) as connection:
                connection.execute(
                    "CREATE TABLE tokens (user_id TEXT PRIMARY KEY, token TEXT, refresh TEXT)"
                )
                connection.execute(
                    "INSERT INTO tokens VALUES (?, ?, ?)",
                    ("200", "old-access", "old-refresh"),
                )
            with patch.object(public_auth, "DB_PATH", db):
                public_auth._save_rotated_token("200", "new-access", "new-refresh")
            with sqlite3.connect(db) as connection:
                row = connection.execute(
                    "SELECT token, refresh FROM tokens WHERE user_id='200'"
                ).fetchone()
            self.assertEqual(row, ("new-access", "new-refresh"))

    def test_saved_token_rejects_missing_account_token(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "tokens.sqlite"
            with sqlite3.connect(db) as connection:
                connection.execute(
                    "CREATE TABLE tokens (user_id TEXT PRIMARY KEY, token TEXT, refresh TEXT)"
                )
            with patch.object(public_auth, "DB_PATH", db):
                with self.assertRaisesRegex(RuntimeError, "Нет токена владельца"):
                    asyncio.run(public_auth.get_saved_access_token("public", "200"))

    def test_saved_token_rejects_missing_database(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "missing.sqlite"
            with patch.object(public_auth, "DB_PATH", db):
                with self.assertRaisesRegex(RuntimeError, "не найден"):
                    asyncio.run(public_auth.get_saved_access_token("public", "200"))


class PublicHelixTests(unittest.TestCase):
    def test_user_token_provider_without_secret(self):
        provider = AsyncMock(return_value="user-access")
        client = HelixClient("public-id", "", token_provider=provider)
        self.assertEqual(asyncio.run(client._ensure_token()), "user-access")
        provider.assert_awaited_once()

    def test_empty_user_token_provider_fails_clearly(self):
        client = HelixClient("public-id", "", token_provider=AsyncMock(return_value=""))
        with self.assertRaisesRegex(HelixError, "пользовательский Twitch-токен"):
            asyncio.run(client._ensure_token())

    def test_user_access_token_does_not_need_secret(self):
        client = HelixClient("public-id", "", access_token="saved-token")
        self.assertEqual(asyncio.run(client._ensure_token()), "saved-token")

    def test_stream_info_maps_live_stream_fields(self):
        client = HelixClient("public-id", "", access_token="token")
        client._get = AsyncMock(return_value={"data": [{
            "id": "stream-1", "started_at": "2026-12-18T10:00:00Z",
            "viewer_count": 42, "title": "Test stream",
            "game_id": "99", "game_name": "Game",
        }]})
        result = asyncio.run(client.stream_info("200"))
        self.assertEqual(result, {
            "stream_id": "stream-1",
            "started_at": "2026-12-18T10:00:00Z",
            "viewer_count": 42,
            "title": "Test stream",
            "game_id": "99",
            "game_name": "Game",
        })
        client._get.assert_awaited_once_with("/streams", [("user_id", "200")])

    def test_stream_info_returns_none_when_offline(self):
        client = HelixClient("public-id", "", access_token="token")
        client._get = AsyncMock(return_value={"data": []})
        self.assertIsNone(asyncio.run(client.stream_info("channelname")))
        client._get.assert_awaited_once_with("/streams", [("user_login", "channelname")])

    def test_live_user_ids_filters_non_live_streams(self):
        client = HelixClient("public-id", "", access_token="token")
        client._get = AsyncMock(return_value={"data": [
            {"user_id": "200", "type": "live"},
            {"user_id": "201", "type": "rerun"},
            {"user_id": "202"},
        ]})
        result = asyncio.run(client.live_user_ids(["200", "201", "202"]))
        self.assertEqual(result, {"200", "202"})

    def test_chat_badges_uses_fallback_image_and_groups_versions(self):
        client = HelixClient("public-id", "", access_token="token")
        client._get = AsyncMock(return_value={"data": [{
            "set_id": "subscriber",
            "versions": [
                {"id": "1", "image_url_1x": "one.png", "title": "Subscriber"},
                {"id": "2", "image_url_2x": "two.png"},
            ],
        }]})
        result = asyncio.run(client.chat_badges("200"))
        self.assertEqual(result["subscriber"]["1"]["url"], "one.png")
        self.assertEqual(result["subscriber"]["1"]["title"], "Subscriber")
        self.assertEqual(result["subscriber"]["2"]["url"], "two.png")

    def test_user_profile_normalizes_login_and_handles_missing_user(self):
        client = HelixClient("public-id", "", access_token="token")
        client._get = AsyncMock(return_value={"data": []})
        self.assertIsNone(asyncio.run(client.user_profile(" @Unknown ")))
        client._get.assert_awaited_once_with("/users", [("login", "unknown")])


class SharedWorkerTests(unittest.TestCase):
    def test_shared_stream_worker_uses_saved_user_token(self):
        with patch("gui.workers.core.get_saved_access_token",
                   new=AsyncMock(return_value="owner-token")) as get_token, patch(
            "gui.workers.core.fetch_stream_info",
            new=AsyncMock(return_value={"viewer_count": 12}),
        ) as fetch:
            from gui.workers import _fetch_stream_info_async
            result = asyncio.run(_fetch_stream_info_async("public-id", "", "200"))
        self.assertEqual(result, {"viewer_count": 12})
        get_token.assert_awaited_once_with("public-id", "200")
        fetch.assert_awaited_once_with(
            "public-id", "", "200", access_token="owner-token"
        )

    def test_custom_stream_worker_keeps_client_secret_path(self):
        with patch("gui.workers.core.get_saved_access_token",
                   new=AsyncMock()) as get_token, patch(
            "gui.workers.core.fetch_stream_info",
            new=AsyncMock(return_value=None),
        ) as fetch:
            from gui.workers import _fetch_stream_info_async
            result = asyncio.run(_fetch_stream_info_async("custom-id", "secret", "200"))
        self.assertIsNone(result)
        get_token.assert_not_awaited()
        fetch.assert_awaited_once_with(
            "custom-id", "secret", "200", access_token=None
        )

    def test_shared_login_lookup_uses_owner_token_and_closes_client(self):
        client = MagicMock()
        client.resolve_logins = AsyncMock(return_value={"viewer": "300"})
        client.close = AsyncMock()
        with patch("gui.workers.core.get_saved_access_token",
                   new=AsyncMock(return_value="owner-token")), patch(
            "gui.workers.core.HelixClient", return_value=client) as factory:
            from gui.workers import _resolve_logins_async
            result = asyncio.run(_resolve_logins_async("public-id", "", ["viewer"], "200"))
        self.assertEqual(result, {"viewer": "300"})
        factory.assert_called_once_with("public-id", "", access_token="owner-token")
        client.resolve_logins.assert_awaited_once_with(["viewer"])
        client.close.assert_awaited_once()

    def test_shared_profile_lookup_requires_owner_id(self):
        from gui.workers import _fetch_profile_async
        with self.assertRaisesRegex(RuntimeError, "авторизуй владельца"):
            asyncio.run(_fetch_profile_async("public-id", "", "viewer", ""))


if __name__ == "__main__":
    unittest.main()
