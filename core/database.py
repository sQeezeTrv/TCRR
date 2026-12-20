"""SQLite-хранилище OAuth-токенов (бот + владелец канала)."""

from __future__ import annotations

import logging
import os

from twitchio import eventsub

from .config import Settings
from .paths import DB_PATH

LOGGER = logging.getLogger("ChatRecorder")


async def setup_database(pool, settings: Settings):
    async with pool.acquire() as connection:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tokens (
                user_id TEXT PRIMARY KEY,
                token TEXT NOT NULL,
                refresh TEXT NOT NULL
            )
            """
        )

        cursor = await connection.execute(
            "SELECT user_id, token, refresh FROM tokens"
        )
        rows = await cursor.fetchall()

    try:
        os.chmod(DB_PATH, 0o600)
    except OSError as exc:
        LOGGER.warning(
            "Не удалось установить права 0600 на %s: %s (токены доступны другим пользователям).",
            DB_PATH, exc,
        )

    tokens = []
    subscriptions = []

    for row in rows:
        user_id = str(row["user_id"])
        tokens.append((user_id, row["token"], row["refresh"]))
        # AutoBot/Conduit subscriptions are no longer used. Keep this legacy
        # list valid for callers that still inspect it, but only when a numeric
        # bot ID is already configured.
        if settings.bot_id and str(settings.bot_id).isdigit() and user_id != settings.bot_id:
            subscriptions.append(
                eventsub.ChatMessageSubscription(
                    broadcaster_user_id=user_id,
                    user_id=settings.bot_id,
                )
            )

    if tokens:
        LOGGER.info("Загружено токенов из %s: %d", DB_PATH.name, len(tokens))

    return tokens, subscriptions
