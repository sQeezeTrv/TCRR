"""Команды запущенному боту через папку control (кнопки «Запись»/«Стоп» в окне)."""

from __future__ import annotations

import os
import time

from .paths import CONTROL_DIR

CONTROL_POLL_SEC = 0.5
CONTROL_COMMANDS = ("start", "stop", "shutdown")
_PROCESS_START_NS = time.time_ns()


def send_control_command(command: str) -> None:
    """Отправляет команду start / stop записи или shutdown для остановки Rust-ядра."""
    if command not in CONTROL_COMMANDS:
        raise ValueError(f"неизвестная команда: {command}")
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns()}_{command}"
    tmp = CONTROL_DIR / (name + ".tmp")
    tmp.write_text(command, encoding="utf-8")
    os.replace(tmp, CONTROL_DIR / (name + ".cmd"))