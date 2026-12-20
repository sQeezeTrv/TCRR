"""Interactive terminal interface for Twitch Chat Recorder.

Run with: python -m tui
"""
from __future__ import annotations

try:
    import curses
except ImportError:  # stock Windows Python
    curses = None
import logging
import multiprocessing as mp
import os
import sys
import time
import textwrap
from collections import deque
from pathlib import Path

import core
from core.service import BotService, InstanceLock, prepare_process

APP_TITLE = "Twitch Chat Recorder — TUI"
MAX_LOG_LINES = 500


def _format_uptime(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}ч {minutes:02}м {secs:02}с"
    if minutes:
        return f"{minutes}м {secs:02}с"
    return f"{secs}с"


def _recording_files(directory: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in directory.glob("*.txt") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []


class TerminalApp:
    def __init__(self, stdscr, service: BotService):
        self.stdscr = stdscr
        self.service = service
        self.logs: deque[tuple[int, str]] = deque(maxlen=MAX_LOG_LINES)
        self.started_at: float | None = None
        self.view = "dashboard"
        self.scroll = 0
        self.message = "F1 — помощь  |  S — запуск/остановка  |  R — запись  |  Q — выход"
        self.settings = core.Settings.from_values(core.load_env_values())
        self._archive_scanned_at = 0.0
        self._archive_summary = {"files": 0, "bytes": 0, "latest": None, "latest_size": 0}
        self._configure_terminal()

    def _configure_terminal(self) -> None:
        self.stdscr.keypad(True)
        self.stdscr.timeout(250)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if curses.has_colors():
            try:
                curses.start_color()
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_GREEN, -1)
                curses.init_pair(2, curses.COLOR_YELLOW, -1)
                curses.init_pair(3, curses.COLOR_RED, -1)
                curses.init_pair(4, curses.COLOR_CYAN, -1)
                curses.init_pair(5, curses.COLOR_MAGENTA, -1)
            except curses.error:
                pass

    def run(self) -> None:
        while True:
            self.service.reap()
            self._collect_logs()
            self._draw()
            key = self.stdscr.getch()
            if self.view == "settings":
                self._handle_settings_key(key)
                continue
            if key in (ord("q"), ord("Q")):
                break
            if key in (ord("s"), ord("S")):
                self._toggle_bot()
            elif key in (ord("r"), ord("R")):
                self._send_recording_command("start")
            elif key in (ord("t"), ord("T")):
                self._send_recording_command("stop")
            elif key in (ord("l"), ord("L")):
                self.view = "logs" if self.view != "logs" else "dashboard"
                self.scroll = 0
            elif key in (ord("f"), ord("F"), curses.KEY_F1):
                self.view = "help" if self.view != "help" else "dashboard"
            elif key in (ord("d"), ord("D")):
                self.view = "recordings" if self.view != "recordings" else "dashboard"
                self.scroll = 0
            elif key == curses.KEY_UP:
                self.scroll = max(0, self.scroll - 1)
            elif key == curses.KEY_DOWN:
                self.scroll += 1
            elif key in (ord("c"), ord("C")) and self.view == "logs":
                self.logs.clear()
                self.message = "Локальный список сообщений очищен."
            elif key in (ord("c"), ord("C")) and self.view == "dashboard":
                self._open_settings()
            elif key in (ord("c"), ord("C")) and self.view == "settings":
                self._open_settings()
            elif key in (ord("h"), ord("H")):
                self.view = "dashboard"
                self.scroll = 0
            elif key in (ord("a"), ord("A")):
                self.service.auto_restart = not self.service.auto_restart
                if not self.service.auto_restart:
                    self.service.cancel_restart()
                state = "включён" if self.service.auto_restart else "выключен"
                self.message = f"Автоперезапуск {state} на время этой сессии."
            elif key in (ord("e"), ord("E")):
                if self.service.is_running:
                    self.message = "Настройки перечитываются только после остановки бота."
                else:
                    self.settings = core.Settings.from_values(core.load_env_values())
                    self._archive_scanned_at = 0
                    self.message = "Настройки перечитаны из .env."

    def _collect_logs(self) -> None:
        while True:
            try:
                level, message = core.log_queue.get_nowait()
            except Exception:
                break
            self.logs.append((level, message))

    def _toggle_bot(self) -> None:
        if self.service.is_running:
            self.service.stop()
            self.message = "Запрошена мягкая остановка бота…"
            return
        self.settings = core.Settings.from_values(core.load_env_values())
        missing = self.settings.missing()
        if missing:
            self.message = "Не хватает настроек: " + ", ".join(missing)
            return
        if self.service.start(self.settings):
            self.started_at = time.monotonic()
            self.message = "Запуск бота…"
        else:
            self.message = "Не удалось запустить процесс. Проверьте лог."

    def _send_recording_command(self, command: str) -> None:
        if not self.service.is_running:
            self.message = "Сначала запустите бота."
            return
        # The same file-based command channel is used by the GUI.
        try:
            core.send_control_command(command)
        except OSError as exc:
            self.message = f"Не удалось отправить команду записи: {exc}"
            return
        self.message = "Команда начала записи отправлена." if command == "start" else "Команда остановки записи отправлена."

    def _draw(self) -> None:
        self.stdscr.erase()
        height, width = self.stdscr.getmaxyx()
        if height < 24 or width < 72:
            self._put(0, 0, "Увеличьте терминал хотя бы до 72×24 — панели TUI станут читабельнее.", self._color(2))
            self.stdscr.refresh()
            return

        mode = "ОБЩЕЕ ПРИЛОЖЕНИЕ" if self.settings.app_mode == "shared" else "СВОЁ ПРИЛОЖЕНИЕ"
        self._put(0, 2, "◆  TWITCH CHAT RECORDER", self._color(4) | curses.A_BOLD)
        self._put(0, max(2, width - len(mode) - 4), mode, self._color(5) | curses.A_BOLD)
        self._put(1, 2, "=" * (width - 4), self._color(4))
        if self.view == "logs":
            self._draw_logs(height, width)
        elif self.view == "recordings":
            self._draw_recordings(height, width)
        elif self.view == "help":
            self._draw_help(height, width)
        elif self.view == "settings":
            self._draw_settings(height, width)
        else:
            self._draw_dashboard(height, width)
        self._put(height - 2, 2, "› " + self.message, self._color(2) | curses.A_BOLD)
        footer = ("↑↓ ВЫБОР  ENTER ИЗМЕНИТЬ  W СОХРАНИТЬ  X ОТМЕНА  Q НАЗАД"
                  if self.view == "settings" else
                  "F1 HELP  C НАСТР  D ФАЙЛЫ  L ЛОГ  S БОТ  R/T REC  A AUTO  Q ВЫХОД")
        self._put(height - 1, 2, footer, self._color(4))
        self.stdscr.refresh()

    def _open_settings(self) -> None:
        if self.service.is_running:
            self.message = "Сначала останови бота: как и в GUI, настройки меняются только в остановленном состоянии."
            return
        self._settings_values = core.load_env_values()
        mode = self._settings_values.get("TWITCH_APP_MODE", "custom")
        if mode == "custom":
            self._settings_values["TWITCH_CUSTOM_CLIENT_ID"] = (
                self._settings_values.get("TWITCH_CLIENT_ID", "")
            )
        self._settings_original = dict(self._settings_values)
        self._settings_cursor = 0
        self.view = "settings"
        self.message = "Настройки загружены из .env. Поля с секретом не отображаются."

    def _settings_dirty(self) -> bool:
        return self._settings_values != self._settings_original

    def _handle_settings_key(self, key: int) -> None:
        fields = self._settings_fields()
        if key in (curses.KEY_UP, ord("k")):
            self._settings_cursor = max(0, self._settings_cursor - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self._settings_cursor = min(len(fields) - 1, self._settings_cursor + 1)
        elif key in (10, 13, curses.KEY_ENTER, ord(" ")):
            self._edit_setting(fields[self._settings_cursor][0])
        elif key in (ord("w"), ord("W")):
            self._save_settings()
        elif key in (ord("x"), ord("X")):
            self._settings_values = dict(self._settings_original)
            self.view = "dashboard"
            self.message = "Изменения настроек отменены."
        elif key in (ord("q"), ord("Q"), 27):
            if self._settings_dirty():
                self.message = "Есть несохранённые изменения. Нажми W для сохранения или X для отмены."
            else:
                self.view = "dashboard"
                self.message = "Возврат на главный экран."

    @staticmethod
    def _settings_fields() -> list[tuple[str, str]]:
        return [
            ("TWITCH_APP_MODE", "Тип приложения"),
            ("TWITCH_CLIENT_ID", "Client ID"),
            ("TWITCH_CLIENT_SECRET", "Client Secret"),
            ("TWITCH_BOT_ID", "Аккаунт бота: логин или ID"),
            ("TWITCH_OWNER_ID", "Канал: логин или ID"),
            ("TWITCH_AUTO_SAVE_IDS", "Сохранять найденные ID"),
            ("TWITCH_AUTO_RECORD", "Автозапись вместе с эфиром"),
            ("TWITCH_STREAM_POLL_SEC", "Интервал проверки эфира, сек"),
            ("TWITCH_MAX_LOG_AGE_DAYS", "Хранить записи, дней (0 = всегда)"),
            ("TWITCH_RECORDINGS_DIR", "Папка записей"),
            ("TWITCH_AUTH_BASE", "OAuth-адрес для личного приложения"),
            ("TWITCH_LOG_FILE", "Файл журнала (off = выключен)"),
        ]

    def _setting_display_value(self, key: str) -> str:
        values = self._settings_values
        if key == "TWITCH_APP_MODE":
            return "Общее приложение проекта" if values.get(key) == "shared" else "Собственное приложение"
        if key == "TWITCH_CLIENT_ID" and values.get("TWITCH_APP_MODE") == "shared":
            return core.PUBLIC_CLIENT_ID + " (общий)"
        if key == "TWITCH_CLIENT_SECRET":
            return "******** (задан)" if values.get(key) else "не задан"
        if key in {"TWITCH_AUTO_SAVE_IDS", "TWITCH_AUTO_RECORD"}:
            return "ВКЛ" if core.parse_bool(values.get(key, "")) else "ВЫКЛ"
        if key == "TWITCH_CLIENT_ID" and not values.get(key):
            return "не задан"
        if key == "TWITCH_RECORDINGS_DIR":
            return str(core.Settings.from_values(values).recordings_dir)
        return values.get(key, "") or "не задано"

    def _draw_settings(self, height: int, width: int) -> None:
        fields = self._settings_fields()
        self._panel(3, 2, height - 7, width - 4, "НАСТРОЙКИ TWITCH И ЗАПИСИ", self._color(4))
        self._put(4, 5, "Выбери пункт — пояснение появится ниже. Enter/пробел — изменить.", self._color(2))
        for i, (key, label) in enumerate(fields):
            y = 6 + i
            if y >= height - 4:
                break
            selected = i == self._settings_cursor
            attr = self._color(2) | curses.A_BOLD if selected else 0
            marker = ">" if selected else " "
            self._put(y, 5, marker + " " + label, attr)
            value = self._setting_display_value(key)
            self._put(y, max(43, width // 2), value, attr)
        if self._settings_dirty():
            self._put(height - 6, 5, "● Есть несохранённые изменения", self._color(2) | curses.A_BOLD)
        key = fields[self._settings_cursor][0]
        help_text = self._setting_help(key)
        wrapped = textwrap.wrap(help_text, width=max(36, width - 10)) or [help_text]
        for line_no, line in enumerate(wrapped[:2]):
            self._put(height - 4 + line_no, 5, line, self._color(4))

    def _setting_help(self, key: str) -> str:
        descriptions = {
            "TWITCH_APP_MODE": (
                "Общий режим использует приложение проекта и вход по коду Twitch. Свой режим — Client ID и Secret из Twitch Developer Console."
            ),
            "TWITCH_CLIENT_ID": (
                "Идентификатор приложения Twitch. В общем режиме он задан проектом; в своём берётся в Developer Console."
            ),
            "TWITCH_CLIENT_SECRET": (
                "Секрет своего приложения для OAuth и обновления токенов. Нужен только в личном режиме; ввод скрыт."
            ),
            "TWITCH_BOT_ID": (
                "Аккаунт, который подключается к чату и выполняет команды бота. Можно указать Twitch-логин или числовой ID."
            ),
            "TWITCH_OWNER_ID": (
                "Канал, чей чат записывается и чей эфир отслеживается. Можно указать логин или ID; аккаунт может совпадать с ботом."
            ),
            "TWITCH_AUTO_SAVE_IDS": (
                "Сохраняет найденный числовой ID рядом с логином в .env, чтобы при следующих запусках не искать его снова."
            ),
            "TWITCH_AUTO_RECORD": (
                "Автоматически начинает запись при выходе канала в эфир и останавливает её после подтверждённого завершения."
            ),
            "TWITCH_STREAM_POLL_SEC": (
                "Как часто проверять, начался ли эфир. Меньшее значение быстрее реагирует, но чаще обращается к Twitch API."
            ),
            "TWITCH_MAX_LOG_AGE_DAYS": (
                "Удаляет текстовые записи старше указанного срока вместе с файлами метаданных. 0 отключает автоудаление."
            ),
            "TWITCH_RECORDINGS_DIR": (
                "Папка, куда сохраняются новые чаты и метаданные. Изменение не перемещает уже созданные записи."
            ),
            "TWITCH_AUTH_BASE": (
                "Адрес локального OAuth для своего приложения. Он должен совпадать с Redirect URL в настройках Twitch."
            ),
            "TWITCH_LOG_FILE": (
                "Файл журнала для диагностики ошибок и событий. Укажи путь или off, чтобы отключить запись журнала в файл."
            ),
        }
        if key == "TWITCH_CLIENT_ID" and self._settings_values.get("TWITCH_APP_MODE") == "shared":
            return "В общем режиме используется публичный Client ID проекта. Он фиксирован; переключись на своё приложение, чтобы задать свой."
        if key == "TWITCH_CLIENT_SECRET" and self._settings_values.get("TWITCH_APP_MODE") == "shared":
            return "Общий режим не использует Client Secret. Сохранённое значение останется скрытым и пригодится при переключении на своё приложение."
        return descriptions[key]

    def _edit_setting(self, key: str) -> None:
        values = self._settings_values
        if key == "TWITCH_APP_MODE":
            if values.get(key) == "shared":
                values[key] = "custom"
                values["TWITCH_CLIENT_ID"] = values.get("TWITCH_CUSTOM_CLIENT_ID", "")
            else:
                values["TWITCH_CUSTOM_CLIENT_ID"] = values.get("TWITCH_CLIENT_ID", "")
                values[key] = "shared"
                values["TWITCH_CLIENT_ID"] = core.PUBLIC_CLIENT_ID
            self.message = "Режим приложения переключён. Секрет личного приложения сохранён локально."
            return
        if key == "TWITCH_CLIENT_ID" and values.get("TWITCH_APP_MODE") == "shared":
            self.message = "Client ID общего приложения фиксирован. Переключись на собственное приложение, чтобы изменить его."
            return
        if key in {"TWITCH_AUTO_SAVE_IDS", "TWITCH_AUTO_RECORD"}:
            values[key] = "false" if core.parse_bool(values.get(key, "")) else "true"
            labels = {field_key: label for field_key, label in self._settings_fields()}
            self.message = f"{labels[key]}: {self._setting_display_value(key)}"
            return

        secret = key == "TWITCH_CLIENT_SECRET"
        initial = values.get(key, "")
        labels = {field_key: label for field_key, label in self._settings_fields()}
        prompt = "Client Secret (ввод скрыт, пусто — очистить): " if secret else f"Новое значение для {labels[key]}: "
        result = self._read_line(prompt, initial, secret=secret)
        if result is None:
            self.message = "Изменение отменено."
            return
        if key in {"TWITCH_STREAM_POLL_SEC", "TWITCH_MAX_LOG_AGE_DAYS"}:
            try:
                number = int(result or "0")
            except ValueError:
                self.message = "Нужно ввести целое число."
                return
            if key == "TWITCH_STREAM_POLL_SEC":
                number = min(3600, max(10, number))
            else:
                number = min(3650, max(0, number))
            result = str(number)
        values[key] = result
        if key == "TWITCH_CLIENT_ID" and values.get("TWITCH_APP_MODE") == "custom":
            values["TWITCH_CUSTOM_CLIENT_ID"] = result
        self.message = "Изменение внесено. Нажми W, чтобы сохранить в .env."

    def _read_line(self, prompt: str, initial: str = "", *, secret: bool = False) -> str | None:
        height, width = self.stdscr.getmaxyx()
        y, x = height - 2, 2
        self.stdscr.move(y, x)
        self.stdscr.clrtoeol()
        shown_prompt = prompt + ("[текущее значение заполнено] " if secret and initial else (initial + " " if initial else ""))
        self.stdscr.addnstr(y, x, shown_prompt, max(1, width - x - 2))
        input_x = min(width - 2, x + len(shown_prompt))
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        if secret:
            curses.noecho()
        else:
            curses.echo()
        self.stdscr.timeout(-1)
        self.stdscr.refresh()
        try:
            raw = self.stdscr.getstr(y, input_x, max(1, width - input_x - 2))
        except curses.error:
            raw = None
        finally:
            curses.noecho()
            self.stdscr.timeout(250)
            try:
                curses.curs_set(0)
            except curses.error:
                pass
        if raw is None:
            return None
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return raw.decode(errors="replace").strip()

    def _save_settings(self) -> None:
        if self.service.is_running:
            self.message = "Останови бота перед сохранением настроек."
            return
        values = dict(self._settings_values)
        mode = values.get("TWITCH_APP_MODE", "custom")
        if mode == "shared":
            values["TWITCH_CUSTOM_CLIENT_ID"] = values.get("TWITCH_CUSTOM_CLIENT_ID", "")
            values["TWITCH_CLIENT_ID"] = core.PUBLIC_CLIENT_ID
        else:
            values["TWITCH_CUSTOM_CLIENT_ID"] = values.get("TWITCH_CLIENT_ID", "")
        for id_key, login_key in (("TWITCH_BOT_ID", "TWITCH_BOT_LOGIN"),
                                  ("TWITCH_OWNER_ID", "TWITCH_OWNER_LOGIN")):
            identity = values.get(id_key, "").strip()
            if identity.isdigit():
                values[login_key] = "" if identity != self._settings_original.get(id_key, "") else values.get(login_key, "")
            elif identity:
                values[login_key] = core.normalize_login(identity)
                values[id_key] = ""
            else:
                values[login_key] = ""
        try:
            core.save_env_values(values)
        except OSError as exc:
            self.message = f"Не удалось сохранить .env: {exc}"
            return
        self._settings_values = values
        self._settings_original = dict(values)
        self.settings = core.Settings.from_values(values)
        self._archive_scanned_at = 0
        missing = self.settings.missing()
        self.message = "Настройки сохранены." + (" Не заполнено: " + ", ".join(missing) if missing else "")

    def _draw_dashboard(self, height: int, width: int) -> None:
        running = self.service.is_running
        recording_count = self.service.recording_count
        state = "БОТ РАБОТАЕТ" if running else ("ПЕРЕЗАПУСК" if self.service.restart_pending else "БОТ ОСТАНОВЛЕН")
        state_color = 1 if running else (2 if self.service.restart_pending else 3)
        self._panel(3, 2, 5, width - 4, "СОСТОЯНИЕ СЕРВИСА", self._color(state_color))
        self._put(4, 5, state, self._color(state_color) | curses.A_BOLD)
        self._put(4, max(36, width // 2), f"Процесс: {'активен' if running else 'не запущен'}")
        self._put(5, 5, f"Активных записей: {recording_count}", self._color(1) | curses.A_BOLD if recording_count else 0)
        started = getattr(self.service.runner, "_started_mono", 0.0)
        uptime = _format_uptime(time.monotonic() - started) if running and started else "—"
        self._put(5, max(36, width // 2), f"Время работы: {uptime}")
        if self.service.restart_pending:
            self._put(6, 5, f"Следующий перезапуск через {self.service.restart_in} сек", self._color(2))
        else:
            self._put(6, 5, f"Автоперезапуск: {'включён' if self.service.auto_restart else 'выключен'}  ·  всего перезапусков: {self.service.restarts_total}")

        left_x = 2
        left_w = max(30, (width - 6) // 2)
        right_x = left_x + left_w + 2
        right_w = width - right_x - 2
        self._panel(9, left_x, 7, left_w, "КАНАЛ И НАСТРОЙКИ", self._color(4))
        self._panel(9, right_x, 7, right_w, "ЛОКАЛЬНЫЙ АРХИВ", self._color(5))
        channel = self.settings.owner_login or self.settings.owner_id or "не указан"
        bot = self.settings.bot_login or self.settings.bot_id or "не указан"
        self._put(10, left_x + 3, f"Канал      {channel}")
        self._put(11, left_x + 3, f"Аккаунт    {bot}")
        self._put(12, left_x + 3, f"Автозапись {'включена' if self.settings.auto_record else 'выключена'}")
        self._put(13, left_x + 3, f"Проверка эфира: {self.settings.stream_poll_sec} сек")
        retention = "без лимита" if not self.settings.max_log_age_days else f"{self.settings.max_log_age_days} дн."
        self._put(14, left_x + 3, f"Хранение записей: {retention}")

        archive = self._get_archive_summary()
        self._put(10, right_x + 3, f"Файлов: {archive['files']}  ·  объём: {self._human_size(archive['bytes'])}")
        self._put(11, right_x + 3, f"Каталог: {self.settings.recordings_dir}")
        latest = archive["latest"].name if archive["latest"] else "пока нет записей"
        self._put(12, right_x + 3, "Последняя запись:")
        self._put(13, right_x + 5, latest, self._color(4))
        if archive["latest"]:
            try:
                stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(archive["latest"].stat().st_mtime))
            except OSError:
                stamp = "время недоступно"
            self._put(14, right_x + 3, f"{stamp}  ·  {self._human_size(archive['latest_size'])}")

        bottom_y = 17
        bottom_h = height - bottom_y - 4
        self._panel(bottom_y, 2, bottom_h, width - 4, "ПОСЛЕДНИЕ СОБЫТИЯ", self._color(4))
        recent = list(self.logs)[-max(1, bottom_h - 2):]
        for i, (level, message) in enumerate(recent):
            self._put(bottom_y + 1 + i, 5, message, self._level_color(level))

    def _panel(self, y: int, x: int, h: int, w: int, title: str, attr: int = 0) -> None:
        if h < 2 or w < 4:
            return
        self._put(y, x, "+" + "-" * (w - 2) + "+", attr)
        self._put(y + h - 1, x, "+" + "-" * (w - 2) + "+", attr)
        for row in range(y + 1, y + h - 1):
            self._put(row, x, "|", attr)
            self._put(row, x + w - 1, "|", attr)
        self._put(y, x + 2, f" {title} ", attr | curses.A_BOLD)

    def _get_archive_summary(self) -> dict:
        now = time.monotonic()
        if now - self._archive_scanned_at >= 5:
            files = _recording_files(self.settings.recordings_dir)
            total = 0
            for path in files:
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
            latest = files[0] if files else None
            try:
                latest_size = latest.stat().st_size if latest else 0
            except OSError:
                latest_size = 0
            self._archive_summary = {"files": len(files), "bytes": total,
                                     "latest": latest, "latest_size": latest_size}
            self._archive_scanned_at = now
        return self._archive_summary

    @staticmethod
    def _human_size(size: int) -> str:
        value = float(max(0, size))
        for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
            if value < 1024 or unit == "ТБ":
                return f"{int(value)} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
            value /= 1024

    def _draw_logs(self, height: int, width: int) -> None:
        self._put(3, 3, f"Журнал событий — {len(self.logs)} строк (C — очистить)", self._color(4) | curses.A_BOLD)
        rows = list(self.logs)
        available = height - 6
        start = max(0, len(rows) - available - self.scroll)
        visible = rows[start:start + available]
        for i, (level, message) in enumerate(visible):
            self._put(4 + i, 3, message, self._level_color(level))

    def _draw_recordings(self, height: int, width: int) -> None:
        files = _recording_files(self.settings.recordings_dir)
        self._put(3, 3, f"Последние записи: {self.settings.recordings_dir}", self._color(4) | curses.A_BOLD)
        available = height - 6
        visible = files[self.scroll:self.scroll + available]
        if not files:
            self._put(5, 5, "Файлов записей пока нет.")
        for i, path in enumerate(visible):
            try:
                size = path.stat().st_size
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
                self._put(5 + i, 3, f"{stamp}  {size:>9,} Б  {path.name}")
            except OSError:
                continue

    def _draw_help(self, height: int, width: int) -> None:
        lines = [
            "УПРАВЛЕНИЕ",
            "",
            "S       Запустить или мягко остановить бота.",
            "R       Начать запись канала.",
            "T       Остановить запись канала.",
            "D       Просмотр последних файлов записей.",
            "L       Журнал событий; стрелки вверх/вниз — прокрутка.",
            "C       Настройки на главном экране; очистить список в разделе лога.",
            "A       Переключить автоперезапуск до выхода из TUI.",
            "E       Перечитать настройки из .env (когда бот остановлен).",
            "F1      Эта справка.",
            "Q       Корректно закрыть TUI и остановить запущенный бот.",
            "",
            "TUI использует тот же BotService и канал команд, что и GUI.",
            "Сводка архива показывает количество, общий объём и последний файл.",
            "Настройки читаются из .env. Для их изменения используйте GUI или .env.",
        ]
        self._panel(3, 2, height - 7, width - 4, "СПРАВКА И УПРАВЛЕНИЕ", self._color(4))
        for i, line in enumerate(lines[:height - 9]):
            self._put(5 + i, 5, line, self._color(4) | curses.A_BOLD if i == 0 else 0)

    @staticmethod
    def _color(index: int) -> int:
        if curses.has_colors():
            return curses.color_pair(index)
        return curses.A_NORMAL

    @staticmethod
    def _level_color(level: int) -> int:
        if level >= logging.ERROR:
            return curses.color_pair(3) if curses.has_colors() else curses.A_NORMAL
        if level >= logging.WARNING:
            return curses.color_pair(2) if curses.has_colors() else curses.A_NORMAL
        return curses.A_NORMAL

    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        height, width = self.stdscr.getmaxyx()
        if y < 0 or y >= height or x >= width:
            return
        safe = str(text).replace("\x00", "")
        try:
            self.stdscr.addnstr(y, x, safe, max(0, width - x - 2), attr)
        except curses.error:
            pass


def _run_plain(service: BotService) -> int:
    """Fallback for terminals where curses is unavailable (notably stock Windows Python)."""
    settings = core.Settings.from_values(core.load_env_values())
    print(APP_TITLE)
    print("Команды: s — запуск/остановка, r — начать запись, t — остановить запись, l — показать лог, q — выход")
    try:
        while True:
            service.reap()
            try:
                level, message = core.log_queue.get_nowait()
                print(message)
            except Exception:
                pass
            command = input("> ").strip().lower()
            if command == "q":
                break
            if command == "s":
                if service.is_running:
                    service.stop()
                else:
                    settings = core.Settings.from_values(core.load_env_values())
                    missing = settings.missing()
                    if missing:
                        print("Не хватает настроек: " + ", ".join(missing))
                    else:
                        service.start(settings)
            elif command in ("r", "t") and service.is_running:
                core.send_control_command("start" if command == "r" else "stop")
            elif command == "l":
                while True:
                    try:
                        _, line = core.log_queue.get_nowait()
                        print(line)
                    except Exception:
                        break
    except (EOFError, KeyboardInterrupt):
        pass
    return 0


def main() -> int:
    mp.freeze_support()
    prepare_process()
    lock = InstanceLock()
    if not lock.acquire():
        print("Программа уже запущена из этой папки.", file=sys.stderr)
        return 3

    service = BotService()
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            print("TUI требует интерактивный терминал.", file=sys.stderr)
            return 2
        if curses is None:
            return _run_plain(service)
        try:
            curses.wrapper(lambda screen: TerminalApp(screen, service).run())
        except curses.error:
            return _run_plain(service)
        return 0
    finally:
        service.shutdown()
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
