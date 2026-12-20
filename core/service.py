"""Фоновая работа бота - отдельно от окна.

Что здесь есть:
    BotService      - обёртка над core.BotRunner: тот же интерфейс + автоперезапуск
                      после сбоя (с нарастающей паузой) и корректная остановка при выходе.
    InstanceLock    - один экземпляр программы на папку (lock-файл, без Qt).
    InstanceChannel - «второй запуск показывает окно первого» (QLocalServer, нужен Qt).
    Autostart       - запуск вместе с системой: Windows - реестр HKCU\\...\\Run,
                      Linux - ~/.config/autostart/*.desktop.
    prepare_process / install_excepthook / install_signal_handlers - живучесть в EXE/ELF.
    run_headless    - режим без окна (для systemd, планировщика задач, сервера без GUI).

Модуль не зависит от окна: GUI только создаёт BotService вместо BotRunner.
Без окна:  python bot_service.py   (или  программа.exe --headless)
"""

from __future__ import annotations

import os
import sys
import time
import queue
import signal
import getpass
import hashlib
import logging
import tempfile
import threading
import traceback
import subprocess
import multiprocessing as mp
from pathlib import Path

import core
from .rust_runner import RustBotRunner

LOGGER = logging.getLogger("ChatRecorder.service")
APP_ID = "TwitchChatRecorder"
IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
FROZEN = bool(getattr(sys, "frozen", False))


def _log(level: int, message: str) -> None:
    """Сообщение и в окно (если оно есть), и в обычный logging."""
    core._gui_log(level, message)


# ==========================================
# ПОДГОТОВКА ПРОЦЕССА (EXE / ELF)
# ==========================================

_ORIG_LD_PATH: str | None = None


def prepare_process() -> None:
    """Вызывать первой строкой main(), до создания QApplication."""
    core.ensure_std_streams()

    # PyInstaller (onefile, Linux) подменяет LD_LIBRARY_PATH на папку с распакованными
    # библиотеками. Браузер / xdg-open, запущенные из программы, унаследуют её и могут
    # упасть на чужих .so. Возвращаем исходное значение для внешних программ.
    # Сам дочерний процесс бота - это снова наш ELF, его загрузчик всё настроит заново.
    global _ORIG_LD_PATH
    if FROZEN and IS_LINUX:
        for var in ("LD_LIBRARY_PATH",):
            orig = os.environ.get(var + "_ORIG")
            _ORIG_LD_PATH = os.environ.get(var)
            if orig is not None:
                os.environ[var] = orig
            else:
                os.environ.pop(var, None)


def install_excepthook(crash_file: Path | None = None) -> None:
    """Необработанная ошибка в окне не должна молча убивать программу (и бота вместе с ней).
    PySide6 после хука продолжает работу; текст ошибки - в лог и в crash.log."""

    def write(text: str) -> None:
        try:
            _log(logging.ERROR, "Ошибка в программе (окно продолжает работать):\n" + text.rstrip())
        except Exception:
            pass
        if crash_file is not None:
            try:
                with open(crash_file, "a", encoding="utf-8") as f:
                    f.write(time.strftime("\n=== %Y-%m-%d %H:%M:%S ===\n") + text)
            except OSError:
                pass

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        write("".join(traceback.format_exception(exc_type, exc, tb)))

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        write(f"[поток {getattr(args.thread, 'name', '?')}]\n"
              + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

    sys.excepthook = hook
    threading.excepthook = thread_hook


def install_signal_handlers(callback) -> None:
    """SIGTERM / SIGINT / SIGHUP (kill, Ctrl+C, закрытие терминала, systemctl stop)
    -> callback() - мягкая остановка бота и выход. callback вызывается из главного потока;
    в Qt-программе нужен любой периодический QTimer, чтобы Python успел обработать сигнал."""
    names = ["SIGINT", "SIGTERM"] + (["SIGHUP"] if not IS_WINDOWS else ["SIGBREAK"])
    for name in names:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, lambda *_: callback())
        except (ValueError, OSError):  # не главный поток / не поддерживается
            pass


# ==========================================
# СЕРВИС БОТА (автоперезапуск)
# ==========================================

class BotService:
    """Совместим с core.BotRunner по интерфейсу (start/stop/force_stop/join/reap,
    state/is_running/recording_count) - окно можно переключить одной строкой.

    reap() нужно вызывать периодически (в окне это уже делает таймер раз в 300 мс):
    там же проверяется, не пора ли перезапустить упавшего бота."""

    RESTART_DELAYS = (5, 15, 30, 60, 120, 300)  # сек; дальше - каждые 5 минут
    STABLE_RUN_SEC = 120  # проработал дольше - счётчик неудачных попыток сбрасывается
    CONFIG_ERROR_CODE = 2  # ConfigError в core: перезапуск не поможет

    def __init__(self, settings_loader=None):
        # Keep Python as the safe default until Rust packaging/live tests pass.
        self.runner = RustBotRunner() if os.environ.get("TCRR_USE_RUST") == "1" else core.BotRunner()
        self.auto_restart = True
        self._loader = settings_loader or (
            lambda: core.Settings.from_values(core.load_env_values())
        )
        self._was_running = False
        self._attempt = 0
        self._restart_at: float | None = None
        self.restarts_total = 0

    # ---- состояние ----

    @property
    def is_running(self) -> bool:
        return self.runner.is_running

    @property
    def state(self) -> str:
        return self.runner.state

    @property
    def runtime_status(self) -> str | None:
        """Detailed engine status when provided by the active runner."""
        return getattr(self.runner, "runtime_status", None)

    @property
    def recording_count(self) -> int:
        return self.runner.recording_count

    @property
    def restart_pending(self) -> bool:
        return self._restart_at is not None

    @property
    def restart_in(self) -> int:
        if self._restart_at is None:
            return 0
        return max(0, int(self._restart_at - time.monotonic() + 0.999))

    # ---- управление ----

    def start(self, settings) -> bool:
        self._restart_at = None
        ok = self.runner.start(settings)
        self._was_running = self._was_running or ok
        return ok

    def stop(self) -> None:
        self.cancel_restart()
        self.runner.stop()

    def force_stop(self) -> None:
        self.cancel_restart()
        self.runner.force_stop()

    def cancel_restart(self) -> bool:
        if self._restart_at is None:
            return False
        self._restart_at = None
        self._attempt = 0
        _log(logging.INFO, "Автоперезапуск отменён.")
        return True

    def join(self, timeout=None) -> None:
        self.runner.join(timeout)
        self._check_exit()

    def reap(self) -> None:
        self.runner.reap()
        self._check_exit()
        if self._restart_at is not None and time.monotonic() >= self._restart_at:
            self._restart_at = None
            self._restart()

    def shutdown(self, timeout: float = core.STOP_GRACE_SEC) -> None:
        """Блокирующая остановка: выход из программы, завершение сеанса Windows/Linux."""
        self.cancel_restart()
        self.auto_restart = False
        if not self.runner.is_running:
            return
        self.runner.stop()
        self.runner.join(timeout)
        if self.runner.is_running:
            self.runner.force_stop()
            self.runner.join(3.0)

    # ---- внутреннее ----

    def _check_exit(self) -> None:
        if not self._was_running or self.runner.is_running:
            return
        self._was_running = False
        r = self.runner
        if r.last_exit_requested or not self.auto_restart:
            self._attempt = 0
            return
        if r.last_exit_code == self.CONFIG_ERROR_CODE:
            _log(logging.WARNING, "Автоперезапуск пропущен: ошибка в настройках - исправьте и запустите вручную.")
            return
        if r.last_run_seconds >= self.STABLE_RUN_SEC:
            self._attempt = 0
        delay = self.RESTART_DELAYS[min(self._attempt, len(self.RESTART_DELAYS) - 1)]
        self._attempt += 1
        self._restart_at = time.monotonic() + delay
        _log(logging.WARNING, f"Бот упал (код {r.last_exit_code}). Автоперезапуск через {delay} сек "
                              f"(попытка {self._attempt}).")

    def _restart(self) -> None:
        try:
            settings = self._loader()
        except Exception as exc:
            _log(logging.ERROR, f"Автоперезапуск: не удалось прочитать настройки: {exc}")
            return
        missing = settings.missing()
        if missing:
            _log(logging.ERROR, "Автоперезапуск: не хватает настроек: " + ", ".join(missing))
            return
        _log(logging.INFO, f"Автоперезапуск бота (попытка {self._attempt})…")
        if self.runner.start(settings):
            self._was_running = True
            self.restarts_total += 1


# ==========================================
# ОДИН ЭКЗЕМПЛЯР
# ==========================================

def instance_key() -> str:
    """Уникально для пользователя + папки программы: две копии в разных папках
    (с разными .env и tokens.db) могут работать одновременно, одна и та же - нет."""
    try:
        user = getpass.getuser()
    except Exception:
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    # AppImage mounts into a fresh temporary directory on each launch;
    # use the original image path so duplicate launches still share one instance lock.
    base = os.path.normcase(os.environ.get("APPIMAGE") or str(core.BASE_DIR))
    digest = hashlib.sha1(f"{user}|{base}".encode("utf-8", "replace")).hexdigest()[:16]
    return f"tcr-{digest}"  # коротко: путь unix-сокета ограничен ~108 символами


class InstanceLock:
    """Lock-файл во временной папке. Освобождается ОС автоматически, даже если процесс
    убит (Windows: msvcrt.locking, Linux: fcntl.flock) - «застрявших» блокировок нет."""

    def __init__(self, key: str | None = None):
        self.path = Path(tempfile.gettempdir()) / f"{key or instance_key()}.lock"
        self._fh = None

    def acquire(self) -> bool:
        try:
            fh = open(self.path, "a+b")
        except OSError:
            return True  # не можем создать файл - не мешаем запуску
        try:
            if IS_WINDOWS:
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


class InstanceChannel:
    """Канал между экземплярами на QLocalServer (Windows: named pipe, Linux: unix-сокет)."""

    def __init__(self, key: str | None = None):
        self.name = key or instance_key()
        self._server = None
        self._clients: list = []

    def send(self, message: str = "show", timeout_ms: int = 1000) -> bool:
        from PySide6.QtNetwork import QLocalSocket

        sock = QLocalSocket()
        sock.connectToServer(self.name)
        if not sock.waitForConnected(timeout_ms):
            return False
        sock.write(message.encode("utf-8") + b"\n")
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
        return True

    def listen(self, on_message) -> bool:
        from PySide6.QtNetwork import QLocalServer

        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self.name):
            # Остался сокет от упавшего экземпляра (Linux) - lock уже наш, значит он ничей.
            QLocalServer.removeServer(self.name)
            if not server.listen(self.name):
                LOGGER.warning("Не удалось открыть канал экземпляра: %s", server.errorString())
                return False

        def on_new():
            while server.hasPendingConnections():
                sock = server.nextPendingConnection()
                self._clients.append(sock)

                def on_ready(s=sock):
                    for raw in bytes(s.readAll()).decode("utf-8", "replace").splitlines():
                        if raw.strip():
                            on_message(raw.strip())

                def on_gone(s=sock):
                    if s in self._clients:
                        self._clients.remove(s)
                    s.deleteLater()

                sock.readyRead.connect(on_ready)
                sock.disconnected.connect(on_gone)

        server.newConnection.connect(on_new)
        self._server = server
        return True

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None


# ==========================================
# АВТОЗАПУСК С СИСТЕМОЙ
# ==========================================

class Autostart:
    """Запуск при входе пользователя в систему (без прав администратора)."""

    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def __init__(self, app_name: str, args: tuple[str, ...] = ("--minimized",)):
        self.app_name = app_name
        self.args = args

    @property
    def supported(self) -> bool:
        return IS_WINDOWS or IS_LINUX

    def command(self) -> list[str]:
        """Как запустить именно эту копию программы."""
        if FROZEN:
            # AppImage: sys.executable указывает во временную точку монтирования.
            exe = os.environ.get("APPIMAGE") or sys.executable
            return [str(Path(exe).resolve()), *self.args]
        main_mod = sys.modules.get("__main__")
        script = getattr(main_mod, "__file__", None) or sys.argv[0]
        python = Path(sys.executable)
        if IS_WINDOWS:
            pythonw = python.with_name("pythonw.exe")  # без чёрного окна консоли
            if pythonw.exists():
                python = pythonw
        return [str(python), str(Path(script).resolve()), *self.args]

    # ---- Linux ----

    @property
    def _desktop_path(self) -> Path:
        cfg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(cfg) / "autostart" / f"{APP_ID.lower()}.desktop"

    @staticmethod
    def _desktop_exec(cmd: list[str]) -> str:
        """Экранирование по Desktop Entry Spec (кавычки, $, `, \\ и %)."""
        out = []
        for arg in cmd:
            q = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
            q = q.replace("\\", "\\\\")  # второй слой: правило экранирования строк .desktop
            out.append(f'"{q}"'.replace("%", "%%"))
        return " ".join(out)

    def _desktop_text(self) -> str:
        cmd = self.command()
        return (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={self.app_name}\n"
            "Comment=Twitch chat recorder bot\n"
            f"Exec={self._desktop_exec(cmd)}\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
            # Небольшая задержка: панель с треем к этому моменту обычно уже поднялась.
            "X-GNOME-Autostart-Delay=10\n"
            "X-KDE-autostart-after=panel\n"
        )

    # ---- API ----

    def is_enabled(self) -> bool:
        try:
            if IS_WINDOWS:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY) as key:
                    winreg.QueryValueEx(key, APP_ID)
                return True
            if IS_LINUX:
                return self._desktop_path.exists()
        except OSError:
            pass
        return False

    def set_enabled(self, enabled: bool) -> None:
        """Бросает OSError при неудаче."""
        if IS_WINDOWS:
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, subprocess.list2cmdline(self.command()))
                else:
                    try:
                        winreg.DeleteValue(key, APP_ID)
                    except FileNotFoundError:
                        pass
        elif IS_LINUX:
            path = self._desktop_path
            if enabled:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(self._desktop_text(), encoding="utf-8")
            else:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
        else:
            raise OSError("автозапуск поддерживается только в Windows и Linux")

    def refresh(self) -> None:
        """Программу перенесли в другую папку - обновим путь в уже включённом автозапуске."""
        if self.is_enabled():
            try:
                self.set_enabled(True)
            except OSError as exc:
                LOGGER.warning("Не удалось обновить автозапуск: %s", exc)


# ==========================================
# РЕЖИМ БЕЗ ОКНА
# ==========================================

def run_headless() -> int:
    """Бот + автоперезапуск без GUI. Ctrl+C / SIGTERM - мягкая остановка."""
    prepare_process()
    lock = InstanceLock()
    if not lock.acquire():
        print("Программа уже запущена из этой папки.", file=sys.stderr)
        return 3

    settings = core.Settings.from_values(core.load_env_values())
    missing = settings.missing()
    if missing:
        print("Заполните в .env: " + ", ".join(missing), file=sys.stderr)
        return 2

    stop = threading.Event()
    install_signal_handlers(stop.set)
    service = BotService()
    if not service.start(settings):
        return 1

    def flush_logs():
        while True:
            try:
                _level, text = core.log_queue.get_nowait()
            except queue.Empty:
                return
            try:
                print(text, flush=True)
            except Exception:
                pass

    try:
        while not stop.is_set():
            service.reap()
            flush_logs()
            if not service.is_running and not service.restart_pending:
                break  # упал с ошибкой настроек или автоперезапуск выключен
            stop.wait(0.5)
    except KeyboardInterrupt:
        pass
    service.shutdown()
    flush_logs()
    lock.release()
    code = service.runner.last_exit_code
    return 0 if stop.is_set() else (code or 0)


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(run_headless())
