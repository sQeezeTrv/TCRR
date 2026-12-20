"""Корутина запуска бота + BotRunner для работы в отдельном процессе."""

from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import queue
import signal
import sys
import threading
import time
from dataclasses import replace

import asqlite

from .auth import BOT_SCOPES, report_auth_status
from .bot import Bot
from .config import STOP_GRACE_SEC, ConfigError, Settings, load_env_values, save_env_values
from .database import setup_database
from .helix import ensure_resolved_settings
from .setup import (
    QueueLogHandler, _gui_log, attach_log_handler, detach_log_handler,
    init_ipc, log_queue, make_file_handler,
)
from .paths import DB_PATH
from .public_auth import device_code_login, validate_access_token, resolve_user_id

LOGGER = logging.getLogger("ChatRecorder")


# ==========================================
# RUN (корутина бота)
# ==========================================

async def run_bot(settings: Settings, on_bot=None):
    """Run either the shared public client (DCF/WebSocket) or a personal app."""
    if settings.app_mode == "custom":
        settings = await ensure_resolved_settings(settings)
    problems = list(settings.missing())
    if problems:
        raise ConfigError("Не хватает настроек в .env: " + ", ".join(problems))
    async with asqlite.create_pool(str(DB_PATH)) as pool:
        tokens, _legacy_subscriptions = await setup_database(pool, settings)
        token_rows = {str(uid): (token, refresh) for uid, token, refresh in tokens}
        if settings.app_mode == "shared":
            configured_bot = str(settings.bot_id or "")
            configured_login = settings.bot_login or (configured_bot.lower() if configured_bot and not configured_bot.isdigit() else "")
            bot_pair = token_rows.get(configured_bot) if configured_bot.isdigit() else None
            identity = None
            if bot_pair:
                try: identity = await validate_access_token(settings.client_id, bot_pair[0])
                except Exception as exc:
                    LOGGER.warning("Сохранённый токен бота недействителен (%s); потребуется повторный вход.", exc)
                    bot_pair = None
            if bot_pair is None:
                LOGGER.info("Для общего приложения требуется авторизация аккаунта бота через Twitch.")
                auth_data = await device_code_login(settings.client_id, BOT_SCOPES, "бота")
                identity = auth_data
                bot_id = str(auth_data["user_id"])
                if configured_bot.isdigit() and configured_bot != bot_id:
                    raise ConfigError(f"Авторизован другой аккаунт бота: ожидался ID {configured_bot}, получен {bot_id}.")
                bot_pair = (auth_data["access_token"], auth_data["refresh_token"])
            bot_id = str(identity["user_id"])
            if configured_login and str(identity.get("login", "")).lower() != configured_login.lower():
                raise ConfigError("Авторизован не тот аккаунт, который указан в поле «Аккаунт бота».")
            owner_id = str(settings.owner_id or "")
            owner_login = settings.owner_login
            if owner_id and not owner_id.isdigit():
                owner_login = owner_login or owner_id
                owner_id = ""
            if not owner_id and owner_login:
                owner_id = await resolve_user_id(settings.client_id, bot_pair[0], owner_login) or ""
                if not owner_id: raise ConfigError(f"Не удалось найти канал Twitch «{owner_login}».")
            settings = replace(settings, bot_id=bot_id, owner_id=owner_id)
            if settings.auto_save_ids:
                values = load_env_values(include_environ=False)
                values["TWITCH_BOT_ID"] = bot_id
                values["TWITCH_OWNER_ID"] = owner_id
                values["TWITCH_BOT_LOGIN"] = str(identity.get("login") or settings.bot_login)
                values["TWITCH_OWNER_LOGIN"] = owner_login
                save_env_values(values)
            bot = Bot(token_database=pool, settings=settings)
            accepted = set()
            for uid, token, refresh in tokens:
                try:
                    await bot.add_token(token, refresh)
                    accepted.add(str(uid))
                except Exception as exc:
                    LOGGER.warning("Токен пользователя %s не принят (%s); нужна повторная авторизация.",uid,exc)
            if bot_id not in accepted:
                await bot.add_token(*bot_pair)
                accepted.add(bot_id)
            if on_bot is not None: on_bot(bot)
            report_auth_status(settings, accepted)
            try:
                await bot.start(token=bot_pair[0],with_adapter=False,load_tokens=False,save_tokens=False)
            finally:
                if bot.recorder is not None: await bot.recorder.close_all()
            return
        bot = Bot(token_database=pool, settings=settings)
        accepted = set()
        for uid, token, refresh in tokens:
            try:
                await bot.add_token(token, refresh)
                accepted.add(str(uid))
            except Exception as exc:
                LOGGER.error("Токен пользователя %s не принят Twitch (%s: %s). Нужна повторная авторизация.",
                             uid,type(exc).__name__,exc)
        report_auth_status(settings, accepted)
        if on_bot is not None: on_bot(bot)
        try:
            await bot.start(load_tokens=False)
        finally:
            if bot.recorder is not None: await bot.recorder.close_all()


# ==========================================
# CHILD PROCESS ENTRYPOINT
# ==========================================

def _child_bot_entry(settings: Settings, ipc_log_queue, ipc_rec_count, stop_event=None) -> None:
    """Точка входа в дочернем процессе: здесь свой main thread и свой event loop."""
    init_ipc(ipc_log_queue, ipc_rec_count)

    handlers: list[logging.Handler] = [QueueLogHandler(ipc_log_queue)]
    file_handler = make_file_handler(settings)
    if file_handler is not None:
        handlers.append(file_handler)
    for handler in handlers:
        attach_log_handler(handler)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main_task = loop.create_task(run_bot(settings))
    exit_code = 0

    def _request_stop(*_args):
        try:
            if not main_task.done():
                loop.call_soon_threadsafe(main_task.cancel)
        except RuntimeError:
            pass

    signal_names = ["SIGINT", "SIGTERM", "SIGBREAK"]  # SIGBREAK — на Windows (Ctrl+Break)
    for name in signal_names:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError):
            # не главный поток / сигнал не поддерживается — не критично
            pass

    if stop_event is not None:
        def _watch_stop_event():
            stop_event.wait()
            _request_stop()

        threading.Thread(target=_watch_stop_event, name="StopWatcher", daemon=True).start()

    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError:
        pass
    except ConfigError as exc:
        LOGGER.error("%s", exc)
        exit_code = 2
    except Exception:
        LOGGER.exception("Бот завершился с ошибкой")
        exit_code = 1
    finally:
        try:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            if hasattr(loop, "shutdown_default_executor"):
                loop.run_until_complete(loop.shutdown_default_executor())
        except Exception:
            pass
        loop.close()
        for handler in handlers:
            detach_log_handler(handler)
        if file_handler is not None:
            file_handler.close()

    if exit_code:
        sys.exit(exit_code)


# ==========================================
# RUNNER (бот в отдельном процессе + мост логов в GUI)
# ==========================================

class BotRunner:
    """Запускает бота в отдельном процессе и перекидывает логи в log_queue."""

    def __init__(self):
        self._ctx = mp.get_context("spawn")
        self._proc: mp.Process | None = None
        self._ipc_log_queue = None
        self._ipc_rec_count = None
        self._stop_event = None
        self._pump_stop: threading.Event | None = None
        self._pump_thread: threading.Thread | None = None
        self._stopping = False
        self._forced = False
        self._started_mono = 0.0
        self.last_exit_code: int | None = None
        self.last_exit_requested = False
        self.last_run_seconds = 0.0

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    @property
    def state(self) -> str:
        if not self.is_running:
            return "stopped"
        return "stopping" if self._stopping else "running"

    @property
    def recording_count(self) -> int:
        if not self.is_running or self._ipc_rec_count is None:
            return 0
        try:
            return int(self._ipc_rec_count.value)
        except Exception:
            return 0

    def start(self, settings: Settings) -> bool:
        if self.is_running:
            return False

        self._cleanup_finished()
        self._stopping = False
        self._forced = False

        ipc_log_queue = self._ctx.Queue()
        ipc_rec_count = self._ctx.Value("i", 0)
        stop_event = self._ctx.Event()

        proc = self._ctx.Process(
            target=_child_bot_entry,
            args=(settings, ipc_log_queue, ipc_rec_count, stop_event),
            name="TwitchBotProcess",
            daemon=True,
        )

        _gui_log(logging.INFO, "Запуск бота...")
        try:
            proc.start()
        except Exception as exc:
            _gui_log(logging.ERROR, f"Не удалось запустить процесс бота: {exc}")
            return False

        self._proc = proc
        self._started_mono = time.monotonic()
        self._ipc_log_queue = ipc_log_queue
        self._ipc_rec_count = ipc_rec_count
        self._stop_event = stop_event
        self._pump_stop = threading.Event()
        self._pump_thread = threading.Thread(
            target=self._pump_logs,
            args=(ipc_log_queue, self._pump_stop),
            name="BotLogPumpThread",
            daemon=True,
        )
        self._pump_thread.start()
        return True

    def stop(self) -> None:
        proc = self._proc
        if proc is None or not proc.is_alive() or self._stopping:
            return
        self._stopping = True
        _gui_log(logging.INFO, "Остановка бота...")
        try:
            self._stop_event.set()
        except Exception:
            pass
        threading.Thread(
            target=self._watchdog, args=(proc,), name="BotStopWatchdog", daemon=True
        ).start()

    def force_stop(self) -> None:
        proc = self._proc
        if proc is None or not proc.is_alive():
            return
        self._forced = True
        self._stopping = True
        try:
            proc.terminate()
        except Exception:
            pass

    def join(self, timeout=None) -> None:
        if self._proc is not None:
            self._proc.join(timeout)
        self._cleanup_finished()

    def reap(self) -> None:
        self._cleanup_finished()

    def _watchdog(self, proc) -> None:
        deadline = time.monotonic() + STOP_GRACE_SEC
        while time.monotonic() < deadline:
            if not proc.is_alive():
                return
            time.sleep(0.2)
        _gui_log(
            logging.WARNING,
            f"Бот не остановился за {STOP_GRACE_SEC:.0f} сек - завершаю принудительно.",
        )
        self.force_stop()
        time.sleep(3.0)
        if proc.is_alive():
            try:
                proc.kill()
            except Exception:
                pass

    @staticmethod
    def _pump_logs(src, stop: threading.Event) -> None:
        def drain():
            while True:
                try:
                    log_queue.put_nowait(src.get_nowait())
                except queue.Empty:
                    return
                except Exception:
                    return

        while not stop.is_set():
            try:
                item = src.get(timeout=0.2)
            except queue.Empty:
                continue
            except (EOFError, OSError, ValueError):
                break
            except Exception:
                time.sleep(0.2)
                continue
            log_queue.put_nowait(item)
        drain()

    def _cleanup_finished(self) -> None:
        proc = self._proc
        if proc is None or proc.is_alive():
            return
        try:
            proc.join(timeout=1.0)
        except Exception:
            pass

        if self._pump_stop is not None:
            self._pump_stop.set()
        if self._pump_thread is not None:
            self._pump_thread.join(timeout=2.0)

        code = proc.exitcode
        self.last_exit_code = code
        self.last_exit_requested = bool(self._stopping or self._forced)
        self.last_run_seconds = time.monotonic() - self._started_mono if self._started_mono else 0.0
        if self._forced:
            _gui_log(logging.WARNING, "Бот остановлен принудительно.")
        elif self._stopping or code == 0:
            _gui_log(logging.INFO, "Бот остановлен.")
        else:
            _gui_log(logging.ERROR, f"Процесс бота завершился сам (код {code}). Подробности выше в логе.")

        self._proc = None
        self._stopping = False
        self._forced = False
        self._pump_stop = None
        self._pump_thread = None
        self._ipc_log_queue = None
        self._ipc_rec_count = None
        self._stop_event = None
