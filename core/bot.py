"""Chat bot: Twitch EventSub WebSockets, token persistence and recorder commands."""
from __future__ import annotations
import asyncio, logging, time
from dataclasses import replace
from twitchio import eventsub
from twitchio.ext import commands
from .auth import BOT_SCOPES, OWNER_SCOPES
from .config import Settings, load_env_values, save_env_values
from .paths import AUTH_CONTROL_DIR
from .public_auth import device_code_login
from .helix import HelixClient
from .rec import RecorderCommands
LOGGER=logging.getLogger("ChatRecorder")

class Bot(commands.Bot):
    """Regular TwitchIO Bot; public clients use user-token WebSocket EventSub."""
    def __init__(self, token_database, subscriptions=None, settings: Settings | None=None):
        if settings is None: raise TypeError("settings is required")
        self.token_database=token_database
        self.settings=settings
        self.recorder=None
        self.start_time=time.monotonic()
        self._auth_task: asyncio.Task | None=None
        self._chat_subscription_active=False
        self._public_helix: HelixClient | None = None
        super().__init__(client_id=settings.client_id,client_secret=settings.client_secret or None,
            bot_id=settings.bot_id or None,owner_id=settings.owner_id or None,prefix="!")

    async def setup_hook(self):
        self.recorder=RecorderCommands(self)
        if self.settings.app_mode == "shared":
            # Keep core.rec.py untouched while routing its Helix calls through the
            # locally stored owner token instead of a Client Secret.
            self.recorder._helix_client = self._public_helix_client
            self.recorder._helix = self._public_helix_client()
            self.recorder.start_auto_record_loop = self._start_public_auto_record_loop
        await self.add_component(self.recorder)
        await self.recorder.start_control_loop()
        if self.settings.auto_record: await self.recorder.start_auto_record_loop()
        if self.settings.app_mode=="shared":
            self._auth_task=asyncio.create_task(self._auth_control_loop(),name="PublicOAuthControl")

    async def event_ready(self):
        LOGGER.info("Бот авторизован: bot_id=%s owner_id=%s",self.bot_id or "—",self.settings.owner_id or "—")
        await self._subscribe_chat()

    async def _owner_access_token(self) -> str:
        settings = self.settings
        preferred = [str(settings.owner_id or ""), str(settings.bot_id or "")]
        async with self.token_database.acquire() as connection:
            for user_id in preferred:
                if not user_id:
                    continue
                cursor = await connection.execute(
                    "SELECT token FROM tokens WHERE user_id = ?", (user_id,)
                )
                row = await cursor.fetchone()
                if row and row["token"]:
                    return str(row["token"])
        raise RuntimeError("Нет действующего локального токена для запросов Twitch Helix.")

    def _public_helix_client(self) -> HelixClient:
        if self._public_helix is None:
            self._public_helix = HelixClient(
                self.settings.client_id, "", token_provider=self._owner_access_token
            )
        return self._public_helix

    async def _start_public_auto_record_loop(self):
        if self.recorder._poll_task is None or self.recorder._poll_task.done():
            self.recorder._poll_task = asyncio.create_task(
                self._public_stream_poll_loop(), name="PublicStreamPoll"
            )
            LOGGER.info(
                "Автозапись по эфиру включена через пользовательский Twitch-токен (интервал %s сек).",
                self.settings.stream_poll_sec,
            )

    async def _public_stream_poll_loop(self):
        owner_id = str(self.settings.owner_id or "").strip()
        if not owner_id:
            LOGGER.warning("Автозапись отключена: не задан ID владельца канала.")
            return
        helix = self._public_helix_client()
        last_error = None
        while True:
            try:
                live_ids = await helix.live_user_ids([owner_id])
                if last_error is not None:
                    LOGGER.info("Автозапись: связь с Twitch API восстановлена.")
                    last_error = None
                await self.recorder._handle_live_state(owner_id, owner_id in live_ids)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                if message != last_error:
                    LOGGER.warning("Автозапись: не удалось проверить статус эфира (%s)", message)
                    last_error = message
            await asyncio.sleep(self.settings.stream_poll_sec)

    async def _subscribe_chat(self):
        bot_id=str(self.bot_id or "")
        owner_id=str(self.settings.owner_id or "")
        if not bot_id or not owner_id or bot_id not in self.tokens or self._chat_subscription_active: return
        try:
            await self.subscribe_websocket(eventsub.ChatMessageSubscription(
                broadcaster_user_id=owner_id,user_id=bot_id),as_bot=True,token_for=bot_id)
        except Exception:
            LOGGER.exception("Не удалось подписаться на чат канала %s через EventSub WebSocket.",owner_id)
            return
        self._chat_subscription_active=True
        LOGGER.info("EventSub WebSocket: подписка на чат канала %s оформлена.",owner_id)

    async def event_token_refreshed(self, payload):
        """Persist TwitchIO's rotated access/refresh token pair."""
        async with self.token_database.acquire() as connection:
            await connection.execute(
                "UPDATE tokens SET token = ?, refresh = ? WHERE user_id = ?",
                (payload.token, payload.refresh_token, str(payload.user_id)),
            )

    async def event_oauth_authorized(self,payload):
        try: result=await self.add_token(payload.access_token,payload.refresh_token)
        except Exception:
            LOGGER.exception("OAuth: не удалось добавить/сохранить токен")
            return
        user_id=str(getattr(result,"user_id","") or getattr(payload,"user_id","") or "")
        if user_id==str(self.bot_id or ""): await self._subscribe_chat()

    async def add_token(self,token,refresh):
        result=await super().add_token(token,refresh)
        user_id=getattr(result,"user_id",None) or getattr(result,"id",None)
        if not user_id:
            LOGGER.warning("add_token: TwitchIO не вернул user_id; токен не сохранён в БД.")
            return result
        async with self.token_database.acquire() as connection:
            await connection.execute("""
                INSERT INTO tokens (user_id, token, refresh) VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET token=excluded.token, refresh=excluded.refresh
            """,(str(user_id),token,refresh))
        return result

    async def _auth_control_loop(self):
        AUTH_CONTROL_DIR.mkdir(parents=True,exist_ok=True)
        while True:
            try:
                for request in sorted(AUTH_CONTROL_DIR.glob("*.auth")):
                    try:
                        role=request.read_text(encoding="utf-8").strip()
                        request.unlink(missing_ok=True)
                    except OSError: continue
                    if role not in {"bot","owner"}: continue
                    scopes=BOT_SCOPES if role=="bot" else OWNER_SCOPES
                    label="бота" if role=="bot" else "владельца канала"
                    try:
                        data=await device_code_login(self.settings.client_id,scopes,label)
                        uid=str(data["user_id"])
                        expected=str(self.bot_id or "") if role=="bot" else str(self.settings.owner_id or "")
                        if expected and uid!=expected:
                            LOGGER.error("Авторизация отклонена: ожидался ID %s, получен %s.",expected,uid)
                            continue
                        if role=="owner" and self.settings.owner_login and str(data.get("login","")).lower()!=self.settings.owner_login.lower():
                            LOGGER.error("Авторизация отклонена: выбран не тот аккаунт владельца.")
                            continue
                        await self.add_token(data["access_token"],data["refresh_token"])
                        if role=="owner" and not self.settings.owner_id:
                            self.settings=replace(self.settings,owner_id=uid)
                            self._owner_id=uid
                            values=load_env_values(include_environ=False)
                            values["TWITCH_OWNER_ID"]=uid
                            values["TWITCH_OWNER_LOGIN"]=str(data.get("login") or "")
                            save_env_values(values)
                        LOGGER.info("Токен %s успешно сохранён локально (ID %s).",label,uid)
                        await self._subscribe_chat()
                    except asyncio.CancelledError: raise
                    except Exception as exc: LOGGER.error("Авторизация %s не завершена: %s",label,exc)
            except asyncio.CancelledError: raise
            except Exception: LOGGER.exception("Ошибка очереди авторизации")
            await asyncio.sleep(0.5)

    async def close(self,**kwargs):
        if self._auth_task is not None and not self._auth_task.done():
            self._auth_task.cancel()
            try: await self._auth_task
            except asyncio.CancelledError: pass
        await super().close(**kwargs)
