"""Twitch Helix API: app-токен, поиск ID по логину, статус эфира, значки чата."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace

import aiohttp

from .config import (
    ENV_PATH, Settings, load_env_values, normalize_login, save_env_values,
)

LOGGER = logging.getLogger("ChatRecorder")

HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10)


class HelixError(Exception):
    """Ошибка обращения к Twitch API (сеть, токен, HTTP-статус)."""


class HelixClient:
    """Минимальный клиент Helix: одна HTTP-сессия и кэш app-токена до его истечения."""

    TOKEN_URL = "https://id.twitch.tv/oauth2/token"
    API_URL = "https://api.twitch.tv/helix"

    def __init__(self, client_id: str, client_secret: str, *,
                 access_token: str | None = None, token_provider=None):
        self.client_id = client_id
        self.client_secret = client_secret
        self._access_token = access_token
        self._token_provider = token_provider
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._expires_at = 0.0
        self._token_lock = asyncio.Lock()

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _ensure_token(self, force: bool = False) -> str:
        if not self.client_id:
            raise HelixError("не задан CLIENT_ID")
        if self._token_provider is not None:
            token = await self._token_provider()
            if not token:
                raise HelixError("не найден действующий пользовательский Twitch-токен")
            return token
        if self._access_token:
            return self._access_token
        if not self.client_secret:
            raise HelixError("не заданы CLIENT_ID / CLIENT_SECRET и пользовательский токен")
        async with self._token_lock:
            if not force and self._token and time.monotonic() < self._expires_at:
                return self._token
            self._token = None
            try:
                async with self._get_session().post(
                    self.TOKEN_URL,
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "grant_type": "client_credentials",
                    },
                ) as resp:
                    if resp.status != 200:
                        body = (await resp.text())[:200]
                        raise HelixError(f"app token: HTTP {resp.status} {body}")
                    data = await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise HelixError(f"app token: {exc}") from exc

            token = data.get("access_token")
            if not token:
                raise HelixError("app token: в ответе нет access_token")
            expires_in = float(data.get("expires_in") or 3600)
            self._token = token
            self._expires_at = time.monotonic() + max(60.0, expires_in - 300.0)
            return token

    async def _get(self, path: str, params: list[tuple[str, str]]) -> dict:
        for attempt in (1, 2):
            token = await self._ensure_token(force=attempt == 2)
            headers = {"Client-Id": self.client_id, "Authorization": f"Bearer {token}"}
            try:
                async with self._get_session().get(
                    f"{self.API_URL}{path}", headers=headers, params=params
                ) as resp:
                    if resp.status == 401 and attempt == 1:
                        continue
                    if resp.status != 200:
                        raise HelixError(f"{path}: HTTP {resp.status}")
                    return await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise HelixError(f"{path}: {exc}") from exc
        raise HelixError(f"{path}: токен отклонён (HTTP 401)")

    async def resolve_logins(self, logins: list[str]) -> dict[str, str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in logins:
            name = normalize_login(item)
            if name and not name.isdigit() and name not in seen:
                seen.add(name)
                cleaned.append(name)

        result: dict[str, str] = {}
        for i in range(0, len(cleaned), 100):
            batch = cleaned[i : i + 100]
            payload = await self._get("/users", [("login", n) for n in batch])
            for user in payload.get("data", []):
                u_login = (user.get("login") or "").lower()
                u_id = str(user.get("id") or "")
                if u_login and u_id:
                    result[u_login] = u_id
        return result

    async def resolve_ids(self, user_ids: list[str]) -> dict[str, str]:
        ids: list[str] = []
        for item in user_ids:
            uid = str(item).strip()
            if uid.isdigit() and uid not in ids:
                ids.append(uid)
        result: dict[str, str] = {}
        for i in range(0, len(ids), 100):
            payload = await self._get("/users", [("id", u) for u in ids[i : i + 100]])
            for user in payload.get("data", []):
                u_login = (user.get("login") or "").lower()
                u_id = str(user.get("id") or "")
                if u_login and u_id:
                    result[u_id] = u_login
        return result

    async def chat_badges(self, broadcaster_id: str | None = None) -> dict:
        if broadcaster_id:
            payload = await self._get("/chat/badges", [("broadcaster_id", str(broadcaster_id))])
        else:
            payload = await self._get("/chat/badges/global", [])
        sets: dict = {}
        for badge_set in payload.get("data", []):
            set_id = str(badge_set.get("set_id") or "")
            for ver in badge_set.get("versions") or []:
                url = ver.get("image_url_2x") or ver.get("image_url_1x") or ver.get("image_url_4x")
                if set_id and url:
                    sets.setdefault(set_id, {})[str(ver.get("id"))] = {
                        "url": url, "title": ver.get("title") or set_id,
                    }
        return sets

    async def stream_info(self, user_id: str) -> dict | None:
        """Возвращает краткую информацию об эфире канала или None, если он не в эфире."""
        uid = str(user_id).strip()
        if not uid:
            raise HelixError("не указан ID или логин канала")
        parameter = "user_id" if uid.isdigit() else "user_login"
        payload = await self._get("/streams", [(parameter, uid.lower())])
        streams = payload.get("data") or []
        if not streams:
            return None
        stream = streams[0]
        return {
            "stream_id": str(stream.get("id") or ""),
            "started_at": str(stream.get("started_at") or ""),
            "viewer_count": max(0, int(stream.get("viewer_count") or 0)),
            "title": str(stream.get("title") or ""),
            "game_id": str(stream.get("game_id") or ""),
            "game_name": str(stream.get("game_name") or ""),
        }

    async def user_profile(self, login: str) -> dict | None:
        """Публичная карточка Twitch-пользователя."""
        name = normalize_login(login)
        if not name:
            raise HelixError("не указан логин зрителя")
        payload = await self._get("/users", [("login", name)])
        users = payload.get("data") or []
        if not users:
            return None
        user = users[0]
        return {
            "id": str(user.get("id") or ""),
            "login": str(user.get("login") or name),
            "display_name": str(user.get("display_name") or name),
            "description": str(user.get("description") or ""),
            "profile_image_url": str(user.get("profile_image_url") or ""),
            "created_at": str(user.get("created_at") or ""),
            "broadcaster_type": str(user.get("broadcaster_type") or ""),
        }

    async def live_user_ids(self, user_ids: list[str]) -> set[str]:
        ids = [str(u).strip() for u in user_ids if str(u).strip()]
        live: set[str] = set()
        for i in range(0, len(ids), 100):
            batch = ids[i : i + 100]
            payload = await self._get("/streams", [("user_id", u) for u in batch])
            for stream in payload.get("data", []):
                uid = str(stream.get("user_id") or "")
                if uid and stream.get("type", "live") == "live":
                    live.add(uid)
        return live


async def resolve_logins_to_ids(client_id: str, client_secret: str, logins: list[str]) -> dict[str, str]:
    helix = HelixClient(client_id, client_secret)
    try:
        return await helix.resolve_logins(logins)
    finally:
        await helix.close()


async def ensure_resolved_settings(settings: Settings) -> Settings:
    """Подтягивает недостающие bot_id / owner_id по никам и при необходимости сохраняет в .env."""
    bot_id = settings.bot_id.strip()
    owner_id = settings.owner_id.strip()
    bot_login = normalize_login(settings.bot_login)
    owner_login = normalize_login(settings.owner_login)

    if bot_id and not bot_id.isdigit():
        bot_login = bot_login or normalize_login(bot_id)
        bot_id = ""
    if owner_id and not owner_id.isdigit():
        owner_login = owner_login or normalize_login(owner_id)
        owner_id = ""

    to_resolve = []
    if not bot_id and bot_login:
        to_resolve.append(bot_login)
    if not owner_id and owner_login:
        to_resolve.append(owner_login)

    resolved: dict[str, str] = {}
    if to_resolve and settings.client_id and settings.client_secret:
        try:
            resolved = await resolve_logins_to_ids(
                settings.client_id, settings.client_secret, to_resolve
            )
        except HelixError as exc:
            LOGGER.error("Не удалось определить ID по логину: %s", exc)

    updated = False
    if not bot_id and bot_login:
        if bot_login in resolved:
            bot_id = resolved[bot_login]
            updated = True
            LOGGER.info("Автоопределён TWITCH_BOT_ID для '%s': %s", bot_login, bot_id)
        elif resolved:
            LOGGER.error("Пользователь '%s' (бот) не найден на Twitch.", bot_login)
    if not owner_id and owner_login:
        if owner_login in resolved:
            owner_id = resolved[owner_login]
            updated = True
            LOGGER.info("Автоопределён TWITCH_OWNER_ID для '%s': %s", owner_login, owner_id)
        elif resolved:
            LOGGER.error("Пользователь '%s' (владелец) не найден на Twitch.", owner_login)

    if updated and settings.auto_save_ids:
        try:
            env_vals = load_env_values(include_environ=False)
            env_vals["TWITCH_BOT_ID"] = bot_id
            env_vals["TWITCH_OWNER_ID"] = owner_id
            env_vals["TWITCH_BOT_LOGIN"] = bot_login
            env_vals["TWITCH_OWNER_LOGIN"] = owner_login
            save_env_values(env_vals)
            LOGGER.info("Обновлённые ID записаны в %s", ENV_PATH)
        except OSError as exc:
            LOGGER.warning("Не удалось сохранить ID в .env: %s", exc)

    return replace(
        settings,
        bot_id=bot_id,
        owner_id=owner_id,
        bot_login=bot_login,
        owner_login=owner_login,
    )

async def fetch_stream_info(client_id: str, client_secret: str, user_id: str,
                            access_token: str | None = None) -> dict | None:
    helix = HelixClient(client_id, client_secret, access_token=access_token)
    try:
        return await helix.stream_info(user_id)
    finally:
        await helix.close()
