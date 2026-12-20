"""Subprocess adapter for the Rust bot, compatible with core.BotRunner's GUI API.

Enable experimentally with TCRR_USE_RUST=1. The default Python runner remains
unchanged until Rust packaging and live Twitch tests pass.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import core

_REC_START = re.compile(r"Запись начата: (.+?)\s*$")
_REC_DONE = re.compile(
    r"(?:Запись остановлена|Автостоп записи \(эфир завершён\)|Запись закрыта при остановке): "
    r"(.+?)(?: \| SHA256: [0-9a-f]{64} \| MD5: [0-9a-f]{32})?"
    r"(?: \| ошибка хэша: .+)?\s*$"
)


def find_rust_binary() -> Path | None:
    """Find an explicitly configured or locally built TCRR executable."""
    configured = os.environ.get("TCRR_RUST_BINARY", "").strip()
    candidates = [Path(configured)] if configured else []
    root = Path(__file__).resolve().parent / "rust"
    executable = "tcrr.exe" if os.name == "nt" else "tcrr"
    candidates.extend(
        [
            root / "target" / "release" / executable,
            root / "target" / "debug" / executable,
            Path(__file__).resolve().parent / "bin" / executable,
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    found = shutil.which("tcrr")
    return Path(found).resolve() if found else None


class RustBotRunner:
    """Drop-in process adapter exposing the attributes used by BotService and GUI."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._stopping = False
        self._forced = False
        self._started_mono = 0.0
        self._active_recordings: set[str] = set()
        self._runtime_status = "stopped"
        self.last_exit_code: int | None = None
        self.last_exit_requested = False
        self.last_run_seconds = 0.0

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def state(self) -> str:
        if not self.is_running:
            return "stopped"
        return "stopping" if self._stopping else "running"

    @property
    def recording_count(self) -> int:
        return len(self._active_recordings) if self.is_running else 0

    @property
    def runtime_status(self) -> str:
        return self._runtime_status if self.is_running else "stopped"

    def start(self, settings) -> bool:
        if self.is_running:
            return False
        self._cleanup_finished()
        binary = find_rust_binary()
        if binary is None:
            core._gui_log(
                logging.ERROR,
                "Rust-ядро не найдено. Соберите core/rust или задайте TCRR_RUST_BINARY.",
            )
            return False

        self._stopping = False
        self._forced = False
        self._active_recordings.clear()
        self._runtime_status = "stopped"
        self._runtime_status = "starting"
        core._gui_log(logging.INFO, f"Запуск Rust-ядра: {binary}")
        try:
            proc = subprocess.Popen(
                [str(binary), "run-bot"],
                cwd=str(core.BASE_DIR),
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env={**os.environ, "TCRR_BASE_DIR": str(core.BASE_DIR)},
            )
        except OSError as exc:
            core._gui_log(logging.ERROR, f"Не удалось запустить Rust-ядро: {exc}")
            return False

        self._proc = proc
        self._started_mono = time.monotonic()
        self._reader = threading.Thread(
            target=self._read_output,
            args=(proc,),
            name="RustBotLogReader",
            daemon=True,
        )
        self._reader.start()
        return True

    def _handle_runtime_event(self, message: str) -> bool:
        """Consume structured Rust lifecycle events without exposing them to GUI logs."""
        prefix = "TCRR_EVENT:"
        if not message.startswith(prefix):
            return False
        try:
            event = json.loads(message[len(prefix):])
            event_type = event["type"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return False
        if event_type == "runtime_status":
            status = event.get("status")
            if not isinstance(status, str) or status not in {"starting", "connecting", "connected", "reconnecting"}:
                return False
            self._runtime_status = status
            return True
        if event_type in {"recording_started", "recording_stopped"}:
            try:
                filename = str(event["filename"])
            except (KeyError, TypeError, ValueError):
                return False
            if event_type == "recording_started":
                self._active_recordings.add(filename)
            else:
                self._active_recordings.discard(filename)
            return True
        return False

    def _read_output(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in stream:
                message = raw.rstrip("\r\n")
                if not message:
                    continue
                if self._handle_runtime_event(message):
                    continue
                lowered = message.lower()
                level = logging.INFO
                if any(word in lowered for word in ("ошибка", "не удалось", "error:", "failed")):
                    level = logging.ERROR
                elif any(word in lowered for word in ("предупреждение", "недоступна", "warning")):
                    level = logging.WARNING

                started = _REC_START.search(message)
                if started:
                    self._active_recordings.add(started.group(1))
                finished = _REC_DONE.search(message)
                if finished:
                    self._active_recordings.discard(finished.group(1))
                core.log_queue.put_nowait((level, message))
        except (OSError, ValueError):
            core._gui_log(logging.ERROR, "Ошибка чтения вывода Rust-ядра.")
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def stop(self) -> None:
        if not self.is_running or self._stopping:
            return
        self._stopping = True
        core._gui_log(logging.INFO, "Остановка Rust-ядра...")
        try:
            core.send_control_command("shutdown")
        except OSError as exc:
            core._gui_log(logging.ERROR, f"Не удалось отправить shutdown Rust-ядру: {exc}")
        threading.Thread(target=self._stop_watchdog, daemon=True, name="RustStopWatchdog").start()

    def _stop_watchdog(self) -> None:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if not self.is_running:
                return
            time.sleep(0.2)
        if self.is_running:
            core._gui_log(logging.WARNING, "Rust-ядро не остановилось за 10 сек — завершаю принудительно.")
            self.force_stop()

    def force_stop(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        self._forced = True
        self._stopping = True
        try:
            proc.terminate()
        except OSError:
            pass

    def join(self, timeout=None) -> None:
        proc = self._proc
        if proc is not None:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                return
        self._cleanup_finished()

    def reap(self) -> None:
        self._cleanup_finished()

    def _cleanup_finished(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is None:
            return
        if self._reader is not None:
            self._reader.join(timeout=1.0)
        code = proc.returncode
        self.last_exit_code = code
        self.last_exit_requested = bool(self._stopping or self._forced)
        self.last_run_seconds = time.monotonic() - self._started_mono if self._started_mono else 0.0
        if self._forced:
            core._gui_log(logging.WARNING, "Rust-ядро остановлено принудительно.")
        elif self._stopping or code == 0:
            core._gui_log(logging.INFO, "Rust-ядро остановлено.")
        else:
            core._gui_log(
                logging.ERROR,
                f"Rust-процесс завершился самостоятельно (код {code}). Подробности выше в логе.",
            )
        self._proc = None
        self._reader = None
        self._stopping = False
        self._forced = False
        self._active_recordings.clear()
