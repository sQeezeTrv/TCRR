"""Проверка авторизации: список scope и вывод ссылок для OAuth в лог."""

from __future__ import annotations

import logging
from urllib.parse import quote

from .config import Settings

LOGGER = logging.getLogger("ChatRecorder")

# Разрешения, нужные только для чтения чата и ответов бота.
BOT_SCOPES = "user:read:chat user:write:chat user:bot"
OWNER_SCOPES = "channel:bot moderator:read:followers"


def report_auth_status(settings: Settings, accepted_ids: set[str]) -> None:
    """Проверяет, есть ли рабочие токены бота и владельца, и печатает
    ссылки для авторизации, если чего-то не хватает."""
    problems = False
    if settings.app_mode == "shared":
        if settings.bot_id not in accepted_ids:
            LOGGER.warning("Нет рабочего токена бота. При запуске потребуется авторизация Twitch.")
        if settings.owner_id and settings.owner_id not in accepted_ids:
            LOGGER.warning("Нет токена владельца. Его можно получить кнопкой «Войти как владелец».")
        return

    if settings.bot_id not in accepted_ids:
        problems = True
        LOGGER.warning(
            "НЕТ рабочего токена БОТА. Откройте в браузере (залогиньтесь аккаунтом бота): "
            "%s?scopes=%s&force_verify=true",
            settings.auth_base, quote(BOT_SCOPES, safe=":"),
        )

    if settings.owner_id not in accepted_ids:
        problems = True
        LOGGER.warning(
            "НЕТ рабочего токена ВЛАДЕЛЬЦА. Откройте в браузере (залогиньтесь аккаунтом "
            "владельца канала): %s?scopes=%s&force_verify=true",
            settings.auth_base, quote(OWNER_SCOPES, safe=":"),
        )

    if problems:
        LOGGER.info(
            "Если Twitch ругается на redirect_uri, добавьте в консоли разработчика в "
            "OAuth Redirect URLs адрес %s/callback", settings.auth_base,
        )

    if not settings.client_secret:
        problems = True
        LOGGER.warning(
            "CLIENT_SECRET пустой: токены не смогут обновляться автоматически "
            "и будут умирать примерно через 4 часа, а автозапись и поиск ID по нику работать не будут."
        )

    if not problems:
        LOGGER.info("Токены бота и владельца найдены.")