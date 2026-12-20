"""Логи: очередь для окна, обработчики, файл с ротацией, IPC-счётчик записей."""

from __future__ import annotations

import logging
import queue
from logging.handlers import RotatingFileHandler

from .config import Settings

LOGGER = logging.getLogger("ChatRecorder")

log_queue: "queue.Queue[tuple[int, str]]" = queue.Queue()
_ipc_log_queue = None
_ipc_rec_count = None

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_gui_formatter = logging.Formatter(_LOG_FORMAT, "%H:%M:%S")

_LOGGER_NAMES = ("ChatRecorder", "twitchio")


class QueueLogHandler(logging.Handler):
    def __init__(self, q):
        super().__init__(level=logging.INFO)
        self.q = q
        self.setFormatter(_gui_formatter)

    def emit(self, record):
        try:
            self.q.put_nowait((record.levelno, self.format(record)))
        except Exception:
            self.handleError(record)


def _gui_log(level: int, message: str) -> None:
    """Кладёт сообщение прямо в очередь окна (из процесса GUI)."""
    record = LOGGER.makeRecord(LOGGER.name, level, __file__, 0, message, (), None)
    try:
        log_queue.put_nowait((level, _gui_formatter.format(record)))
    except Exception:
        pass


def attach_log_handler(handler: logging.Handler) -> None:
    for name in _LOGGER_NAMES:
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)


def detach_log_handler(handler: logging.Handler) -> None:
    for name in _LOGGER_NAMES:
        logging.getLogger(name).removeHandler(handler)


def make_file_handler(settings: Settings) -> logging.Handler | None:
    if settings.log_file is None:
        return None
    try:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            settings.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError as exc:
        LOGGER.warning("Не удалось открыть файл лога %s: %s", settings.log_file, exc)
        return None
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT, "%Y-%m-%d %H:%M:%S"))
    return handler


def _sync_rec_count(count: int) -> None:
    if _ipc_rec_count is not None:
        try:
            with _ipc_rec_count.get_lock():
                _ipc_rec_count.value = int(count)
        except Exception:
            pass


def init_ipc(ipc_log_queue, ipc_rec_count) -> None:
    """Вызывается в дочернем процессе бота: подключает IPC-очередь и счётчик записей."""
    global _ipc_log_queue, _ipc_rec_count
    _ipc_log_queue = ipc_log_queue
    _ipc_rec_count = ipc_rec_count
    _sync_rec_count(0)