"""Запись чата в файл + команды !up / !rec + автозапись по эфиру."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from pathlib import Path

import twitchio
from twitchio.ext import commands

from .config import normalize_login
from .control import CONTROL_COMMANDS, CONTROL_DIR, CONTROL_POLL_SEC, _PROCESS_START_NS
from .helix import HelixClient
from .setup import _sync_rec_count

LOGGER = logging.getLogger("ChatRecorder")

# Сколько опросов подряд канал должен быть «не в эфире», чтобы автозапись остановилась.
OFFLINE_CONFIRM_POLLS = 2
# Пауза между ответами на !up в одном канале.
UP_COOLDOWN_SEC = 5
BADGE_CACHE_SEC = 3600

# Имя файла записи: <канал>_<ГГГГ-ММ-ДД>_<ЧЧ-ММ-СС>[_N].txt
_LOG_NAME_RE = re.compile(r".+_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d+)?\.txt$")


def file_hashes(path):
    sha256 = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            sha256.update(block)
            md5.update(block)
    return sha256.hexdigest(), md5.hexdigest()


def meta_path_for(path) -> Path:
    path = Path(path)
    return path.with_name(path.stem + ".meta.jsonl")


class ChatMetaWriter:
    def __init__(self, path: Path):
        self.path = path
        self.file = open(path, "a", encoding="utf-8")
        self._users: dict[str, tuple] = {}

    def write(self, obj: dict) -> None:
        if self.file.closed:
            return
        try:
            self.file.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.file.flush()
        except Exception:
            LOGGER.debug("Не удалось записать %s", self.path, exc_info=True)

    def user(self, nick: str, login: str, color: str, badges: list) -> None:
        sig = (color, tuple(tuple(b) for b in badges))
        key = nick.lower()
        if self._users.get(key) != sig:
            self._users[key] = sig
            self.write({"t": "user", "nick": nick, "login": login, "color": color, "badges": badges})

    def close(self) -> None:
        try:
            self.file.close()
        except Exception:
            pass


def chatter_nick(chatter) -> str:
    login = str(getattr(chatter, "name", "") or "")
    display = str(getattr(chatter, "display_name", "") or "").strip() or login
    display = display.replace(":", "").replace("\n", " ")
    if login and display.lower() != login.lower():
        return f"{display} ({login})"
    return display or login


class RecorderCommands(commands.Component):

    def __init__(self, bot):
        self.bot = bot
        self.recordings = {}
        self._lock = asyncio.Lock()
        self._poll_task: asyncio.Task | None = None
        self._control_task: asyncio.Task | None = None
        self._login_cache: dict[str, str] = {}
        self._was_live = False
        self._offline_polls = 0
        self._auto_started_ids: set[str] = set()
        self._up_last: dict[str, float] = {}
        self._meta: dict[str, ChatMetaWriter] = {}
        self._badge_cache: dict[str, tuple[float, dict]] = {}
        self._badge_error_logged = False
        self._helix: HelixClient | None = None
        self._bg_tasks: set = set()
        _sync_rec_count(0)

    # --------------------------------------
    # AUTO RECORD
    # --------------------------------------

    async def start_auto_record_loop(self):
        settings = self.bot.settings
        if not (settings.client_id and settings.client_secret):
            LOGGER.warning("Автозапись отключена: для опроса эфира нужен TWITCH_CLIENT_SECRET.")
            return
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(self._stream_poll_loop())
            LOGGER.info("Автозапись по эфиру включена (интервал %s сек).", settings.stream_poll_sec)

    async def _stream_poll_loop(self):
        settings = self.bot.settings
        owner_id = str(settings.owner_id).strip()
        if not owner_id:
            return

        helix = HelixClient(settings.client_id, settings.client_secret)
        last_error: str | None = None
        try:
            while True:
                try:
                    live_ids = await helix.live_user_ids([owner_id])
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    if message != last_error:
                        LOGGER.warning(
                            "Автозапись: не удалось проверить статус эфира (%s)", message
                        )
                        last_error = message
                else:
                    if last_error is not None:
                        LOGGER.info("Автозапись: связь с Twitch API восстановлена.")
                        last_error = None
                    try:
                        await self._handle_live_state(owner_id, owner_id in live_ids)
                    except Exception:
                        LOGGER.exception("Автозапись: ошибка обработки статуса эфира")

                await asyncio.sleep(settings.stream_poll_sec)
        finally:
            await helix.close()

    async def _handle_live_state(self, owner_id: str, is_live: bool):
        stopped_path: Path | None = None

        channel_name = ""
        if is_live and not self._was_live and owner_id not in self.recordings:
            channel_name = await self._channel_login(owner_id, self.bot.settings.owner_login)

        async with self._lock:
            if is_live:
                self._offline_polls = 0
                if not self._was_live and owner_id not in self.recordings:
                    channel_name = channel_name or owner_id
                    try:
                        self._open_recording_locked(owner_id, channel_name)
                    except OSError:
                        LOGGER.exception("Автостарт записи не удался (повторю при следующем опросе)")
                        return
                    self._auto_started_ids.add(owner_id)
                    LOGGER.info("Автостарт записи: канал %s ушёл в эфир.", channel_name)
                self._was_live = True
            elif self._was_live:
                self._offline_polls += 1
                if self._offline_polls >= OFFLINE_CONFIRM_POLLS:
                    self._was_live = False
                    self._offline_polls = 0
                    if owner_id in self._auto_started_ids:
                        self._auto_started_ids.discard(owner_id)
                        if owner_id in self.recordings:
                            _, stopped_path, _ = self._close_recording_locked(owner_id)

        if stopped_path is not None:
            await self._finalize_file(stopped_path, "Автостоп записи (эфир завершён)")

    # --------------------------------------
    # НИК КАНАЛА ПО ID
    # --------------------------------------

    def _helix_client(self) -> HelixClient | None:
        settings = self.bot.settings
        if not (settings.client_id and settings.client_secret):
            return None
        if self._helix is None:
            self._helix = HelixClient(settings.client_id, settings.client_secret)
        return self._helix

    async def _channel_login(self, broadcaster_id: str, fallback: str = "") -> str:
        cached = self._login_cache.get(broadcaster_id)
        if cached:
            return cached
        helix = self._helix_client()
        if helix is not None:
            try:
                login = (await helix.resolve_ids([broadcaster_id])).get(broadcaster_id)
            except Exception as exc:
                LOGGER.warning(
                    "Не удалось узнать ник канала %s по ID (%s) - имя файла возьму из настроек.",
                    broadcaster_id, exc,
                )
            else:
                if login:
                    self._login_cache[broadcaster_id] = login
                    return login
        fallback = normalize_login(fallback)
        return fallback if fallback and not fallback.isdigit() else broadcaster_id

    # --------------------------------------
    # КОМАНДЫ ИЗ ОКНА
    # --------------------------------------

    async def start_control_loop(self):
        if self._control_task is None or self._control_task.done():
            self._control_task = asyncio.create_task(self._control_loop())

    async def _control_loop(self):
        try:
            CONTROL_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            LOGGER.warning("Кнопки записи в окне не будут работать: нет доступа к %s", CONTROL_DIR)
            return
        while True:
            try:
                for item in sorted(CONTROL_DIR.glob("*.cmd")):
                    stamp, _, command = item.stem.partition("_")
                    try:
                        item.unlink()
                    except OSError:
                        continue
                    try:
                        stale = int(stamp) < _PROCESS_START_NS
                    except ValueError:
                        stale = True
                    if stale or command not in CONTROL_COMMANDS:
                        continue
                    if command == "start":
                        await self._control_start()
                    else:
                        await self._control_stop()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Ошибка обработки команды из окна")
            await asyncio.sleep(CONTROL_POLL_SEC)

    async def _control_start(self):
        owner_id = str(self.bot.settings.owner_id).strip()
        if not owner_id:
            LOGGER.warning("Старт записи из окна: не задан владелец канала.")
            return
        if owner_id in self.recordings:
            LOGGER.info("Старт записи из окна: запись канала уже идёт.")
            return
        channel_name = await self._channel_login(owner_id, self.bot.settings.owner_login)
        async with self._lock:
            if owner_id in self.recordings:
                return
            try:
                self._open_recording_locked(owner_id, channel_name)
            except OSError:
                LOGGER.exception("Не удалось начать запись по кнопке из окна")
                return
        LOGGER.info("Запись канала %s запущена кнопкой из окна.", channel_name)

    async def _control_stop(self):
        stopped: list[Path] = []
        async with self._lock:
            for broadcaster_id in list(self.recordings):
                self._auto_started_ids.discard(broadcaster_id)
                _, path, _ = self._close_recording_locked(broadcaster_id)
                stopped.append(path)
        if not stopped:
            LOGGER.info("Остановка записи из окна: активных записей нет.")
            return
        for path in stopped:
            await self._finalize_file(path, "Запись остановлена")

    # --------------------------------------
    # CHAT RECORDING (listener)
    # --------------------------------------

    @commands.Component.listener()
    async def event_message(self, payload: twitchio.ChatMessage):
        broadcaster_id = str(getattr(getattr(payload, "broadcaster", None), "id", "") or "")
        rec = self.recordings.get(broadcaster_id)
        if rec is None:
            return

        chatter = getattr(payload, "chatter", None)
        if chatter is None:
            return  # анонимные/системные сообщения пропускаем

        nick = chatter_nick(chatter)
        meta = self._meta.get(broadcaster_id)
        if meta is not None:
            try:
                colour = getattr(chatter, "colour", None)
                badges = [
                    [b.set_id, b.id] + ([b.info] if getattr(b, "info", None) else [])
                    for b in (getattr(chatter, "badges", None) or [])
                ]
                meta.user(nick, str(chatter.name), colour.html if colour else "", badges)
            except Exception:
                LOGGER.debug("Не удалось записать данные чатера", exc_info=True)

        try:
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            text = str(getattr(payload, "text", "") or "").replace("\r", " ").replace("\n", " ")
            file = rec[0]
            file.write(f"[{timestamp}] {nick}: {text}\n")
            file.flush()
        except Exception:
            LOGGER.exception("Не удалось записать сообщение в файл записи")

    def _cleanup_old_logs(self, recordings_dir: Path):
        max_days = self.bot.settings.max_log_age_days
        if max_days <= 0 or not recordings_dir.exists():
            return
        cutoff = time.time() - max_days * 86400
        active = {rec[1] for rec in self.recordings.values()}
        for item in recordings_dir.glob("*.txt"):
            try:
                if (
                    item not in active
                    and _LOG_NAME_RE.match(item.name)
                    and item.is_file()
                    and item.stat().st_mtime < cutoff
                ):
                    item.unlink()
                    try:
                        meta_path_for(item).unlink()
                    except OSError:
                        pass
                    LOGGER.info("Удалён старый лог чата: %s", item.name)
            except Exception:
                LOGGER.debug("Не удалось удалить старый лог %s", item, exc_info=True)

    def _open_recording_locked(self, broadcaster_id: str, channel_name: str) -> Path:
        recordings_dir = self.bot.settings.recordings_dir
        recordings_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_old_logs(recordings_dir)

        safe_channel = "".join(
            c if c.isalnum() or c in ("-", "_") else "_" for c in channel_name
        ) or broadcaster_id
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")

        file = path = None
        for n in range(100):
            suffix = "" if n == 0 else f"_{n}"
            path = recordings_dir / f"{safe_channel}_{stamp}{suffix}.txt"
            try:
                file = open(path, "x", encoding="utf-8")
                break
            except FileExistsError:
                continue
        if file is None:
            raise OSError(f"Не удалось подобрать свободное имя файла для {safe_channel}_{stamp}")

        self.recordings[broadcaster_id] = (file, path, safe_channel)
        _sync_rec_count(len(self.recordings))
        try:
            meta = ChatMetaWriter(meta_path_for(path))
            self._meta[broadcaster_id] = meta
            task = asyncio.get_running_loop().create_task(self._write_badges(broadcaster_id, meta))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        except Exception:
            LOGGER.warning("Не удалось создать файл значков/цветов для %s", path, exc_info=True)
        LOGGER.info("Запись начата: %s", path)
        return path

    def _close_recording_locked(self, broadcaster_id: str):
        file, path, channel_name = self.recordings.pop(broadcaster_id)
        meta = self._meta.pop(broadcaster_id, None)
        if meta is not None:
            meta.close()
        _sync_rec_count(len(self.recordings))
        try:
            file.close()
        except Exception:
            pass
        return file, path, channel_name

    async def _finalize_file(self, path: Path, title: str):
        try:
            sha256_hex, md5_hex = await asyncio.to_thread(file_hashes, path)
        except Exception:
            LOGGER.exception("Не удалось посчитать хэши файла %s", path)
            return None
        LOGGER.info("%s: %s | SHA256: %s | MD5: %s", title, path, sha256_hex, md5_hex)
        return sha256_hex, md5_hex

    async def close_all(self):
        paths = []
        for broadcaster_id in list(self.recordings):
            file, path, _ = self.recordings.pop(broadcaster_id)
            try:
                file.close()
            except Exception:
                pass
            paths.append(path)
        for meta in self._meta.values():
            meta.close()
        self._meta.clear()
        self._auto_started_ids.clear()
        _sync_rec_count(len(self.recordings))
        for path in paths:
            try:
                sha256_hex, md5_hex = await asyncio.to_thread(file_hashes, path)
                LOGGER.info(
                    "Запись закрыта при остановке: %s | SHA256: %s | MD5: %s",
                    path, sha256_hex, md5_hex,
                )
            except Exception:
                LOGGER.exception("Не удалось посчитать хэши файла %s", path)

    async def _badge_sets(self, broadcaster_id: str) -> dict:
        cached = self._badge_cache.get(broadcaster_id)
        if cached and time.monotonic() - cached[0] < BADGE_CACHE_SEC:
            return cached[1]
        helix = self._helix_client()
        if helix is None:
            return {}
        sets: dict = {}
        try:
            sets = await helix.chat_badges()
        except Exception:
            LOGGER.debug("Не удалось получить глобальные значки", exc_info=True)
        try:
            for set_id, versions in (await helix.chat_badges(broadcaster_id)).items():
                sets.setdefault(set_id, {}).update(versions)
        except Exception:
            LOGGER.debug("Не удалось получить значки канала %s", broadcaster_id, exc_info=True)
        if sets:
            self._badge_cache[broadcaster_id] = (time.monotonic(), sets)
        return sets

    async def _write_badges(self, broadcaster_id: str, meta: ChatMetaWriter) -> None:
        try:
            sets = await self._badge_sets(broadcaster_id)
        except Exception as exc:
            if not self._badge_error_logged:
                self._badge_error_logged = True
                LOGGER.warning(
                    "Не удалось получить значки чата (%s) - ники будут без значков.", exc
                )
            return
        self._badge_error_logged = False
        if sets:
            meta.write({"t": "badges", "sets": sets})

    async def component_teardown(self):
        tasks = list(self._bg_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                pass
        self._bg_tasks.clear()

        if self._helix is not None:
            await self._helix.close()
            self._helix = None
        for task in (self._poll_task, self._control_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await self.close_all()

    # --------------------------------------
    # HELPERS
    # --------------------------------------

    async def can_record(self, ctx):
        chatter_id = str(ctx.chatter.id)
        return (
            chatter_id == str(self.bot.settings.owner_id)
            or chatter_id == str(ctx.broadcaster.id)
            or bool(ctx.chatter.moderator)
        )

    # --------------------------------------
    # !up
    # --------------------------------------

    @commands.command(name="up")
    async def up(self, ctx: commands.Context):
        broadcaster_id = str(ctx.broadcaster.id)
        now = time.monotonic()
        if now - self._up_last.get(broadcaster_id, -1e9) < UP_COOLDOWN_SEC:
            return
        self._up_last[broadcaster_id] = now

        uptime = int(now - self.bot.start_time)
        hours, remainder = divmod(uptime, 3600)
        minutes, seconds = divmod(remainder, 60)
        text = f"BOT UP {hours}H {minutes}M {seconds}S"
        if broadcaster_id in self.recordings:
            text += " | REC ON"
        await ctx.reply(text)

    # --------------------------------------
    # !rec
    # --------------------------------------

    @commands.command(name="rec")
    async def rec(self, ctx: commands.Context):
        if not await self.can_record(ctx):
            await ctx.reply("Команда доступна только владельцу канала и модераторам.")
            return

        broadcaster_id = str(ctx.broadcaster.id)
        was_recording = broadcaster_id in self.recordings
        stopped_path: Path | None = None
        started_path: Path | None = None
        start_error: Exception | None = None

        async with self._lock:
            if was_recording:
                self._auto_started_ids.discard(broadcaster_id)
                _, stopped_path, _ = self._close_recording_locked(broadcaster_id)
            else:
                channel_name = getattr(ctx.broadcaster, "name", None) or broadcaster_id
                if channel_name != broadcaster_id:
                    self._login_cache[broadcaster_id] = normalize_login(channel_name)
                try:
                    started_path = self._open_recording_locked(broadcaster_id, channel_name)
                except OSError as exc:
                    start_error = exc

        if not was_recording:
            if start_error is not None:
                await ctx.reply(f"Не удалось начать запись: {start_error}")
            else:
                await ctx.reply(f"REC ON: {started_path.name}")
            return

        hashes = await self._finalize_file(stopped_path, "Запись остановлена")
        if hashes is None:
            await ctx.reply("REC OFF. Файл сохранён, но хэши посчитать не удалось.")
            return

        sha256_hex, md5_hex = hashes
        await ctx.reply(
            f"REC OFF: {stopped_path.name} | "
            f"SHA256: {sha256_hex} | MD5: {md5_hex}"
        )
