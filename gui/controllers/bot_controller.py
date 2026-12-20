"""Bot lifecycle and recording controls used by MainWindow.

This mixin deliberately preserves the existing method names and UI callbacks.
It expects the state/widgets/services initialized by MainWindow.__init__.
"""
from .._common import *
from ..theme import repolish


class BotControlMixin:
    def _on_start(self, interactive: bool = True) -> None:
        if self.runner.state != "stopped":
            return
        values = self._form_values()
        settings = core.Settings.from_values(values)
        missing = settings.missing()
        self._highlight_missing(missing)
        if missing:
            if interactive:
                QMessageBox.warning(self, "Не хватает настроек", "Заполните:\n• " + "\n• ".join(missing))
            else:
                core._gui_log(logging.WARNING, "Автостарт бота пропущен - не хватает настроек: "
                                                   + ", ".join(missing))
                self._notify("Бот не запущен", "Не хватает настроек - откройте окно программы.",
                             QSystemTrayIcon.MessageIcon.Warning)
            return
        if not self._save_env(values):
            return
        self._stop_requested = False
        if self.runner.start(settings):
            self.tabs.setCurrentWidget(self.log_panel)
            self._poll_status()

    def _on_stop(self) -> None:
        if self.runner.cancel_restart():
            self._poll_status()
            return
        if self.runner.state == "running":
            self._stop_requested = True
            self.runner.stop()
            self._poll_status()

    def _on_force_stop(self) -> None:
        if not self.runner.is_running:
            return
        answer = QMessageBox.warning(
            self, "Принудительная остановка",
            "Процесс бота будет завершён сразу. Открытые файлы записей могут не закрыться штатно "
            "и их хэши не попадут в лог. Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._stop_requested = True
            self.runner.force_stop()

    def _send_rec_command(self, command: str) -> None:
        """Кнопки «Запись» / «Стоп записи»: команда уходит боту через папку control."""
        if self.runner.state != "running":
            return
        try:
            core.send_control_command(command)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось отправить команду боту:\n{exc}")
            return
        self.statusBar().showMessage(
            "Команда «начать запись» отправлена боту…" if command == "start"
            else "Команда «остановить запись» отправлена боту…", 3000)

    def _update_rec_buttons(self) -> None:
        running = self.runner.state == "running"
        for w in (self.rec_start_btn, self.act_rec_start):
            w.setEnabled(running)
        for w in (self.rec_stop_btn, self.act_rec_stop):
            w.setEnabled(running and self._last_rec > 0)

    def _open_auth(self, scopes: str) -> None:
        if self.runner.state != "running":
            return
        settings = core.Settings.from_values(self._form_values())
        if settings.app_mode == "shared":
            role = "bot" if scopes == core.BOT_SCOPES else "owner"
            try:
                core.send_public_auth_request(role)
            except OSError as exc:
                QMessageBox.critical(self, "Авторизация Twitch", f"Не удалось отправить запрос:\n{exc}")
                return
            core._gui_log(
                logging.INFO,
                "Запрос авторизации %s отправлен боту. Следуй инструкции и коду в логе Twitch."
                % ("бота" if role == "bot" else "владельца"),
            )
            return
        base = settings.auth_base
        QDesktopServices.openUrl(QUrl(f"{base}?scopes={quote(scopes, safe=':')}&force_verify=true"))

    # ---------- периодические обновления ----------

    def _drain_logs(self) -> None:
        for _ in range(300):  # не больше N строк за один тик, чтобы окно не подвисало
            try:
                level, text = core.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_panel.append(level, text)
            self._track_recording(text)

    def _track_recording(self, text: str) -> None:
        m = REC_START_RE.search(text)
        if m:
            self.rec_panel.mark_active(Path(m.group(1)))
            return
        m = REC_DONE_RE.search(text)
        if m:
            self.rec_panel.mark_finished(Path(m.group(1)), m.group(2), m.group(3))

    def _poll_status(self) -> None:
        self.runner.reap()  # подчищает завершившийся процесс и пишет итог в лог
        state = self.runner.state
        if state != self._last_state:
            prev, self._last_state = self._last_state, state
            self._apply_state(prev, state)

        count = self.runner.recording_count if state == "running" else 0
        if count != self._last_rec:
            prev_count, self._last_rec = self._last_rec, count
            self._apply_rec(prev_count, count)

        pending = self.runner.restart_in if self.runner.restart_pending else -1
        if pending != self._last_pending:
            was_pending, self._last_pending = self._last_pending >= 0, pending
            if pending >= 0:
                self.state_pill.setText(f"● Перезапуск через {pending} с")
                self.state_pill.setProperty("state", "waiting")
                repolish(self.state_pill)
            elif was_pending:  # перезапуск отменён - вернуть обычную подпись состояния
                self.state_pill.setText(STATE_TEXT[state])
                self.state_pill.setProperty("state", state)
                repolish(self.state_pill)
            self.stop_btn.setEnabled(state == "running" or pending >= 0)
            self.act_stop.setEnabled(state == "running" or pending >= 0)
            self.stop_btn.setText("■  Отменить перезапуск" if pending >= 0 else "■  Остановить")

        if pending < 0:
            self._update_runtime_status(state)

        if state == "running" and self._started_at is not None:
            up = int(time.monotonic() - self._started_at)
            h, rem = divmod(up, 3600)
            self.uptime_label.setText(f"в работе {h:02d}:{rem // 60:02d}:{rem % 60:02d}")
        else:
            self.uptime_label.setText("")
        self._update_tray_tooltip()

    def _update_runtime_status(self, state: str) -> None:
        """Show Twitch connectivity when the active runner exposes it."""
        if state != "running":
            return
        status = getattr(self.runner, "runtime_status", None)
        labels = {
            "starting": "● Запуск Rust-ядра…",
            "connecting": "● Подключение к Twitch…",
            "connected": "● Twitch подключён",
            "reconnecting": "● Переподключение к Twitch…",
        }
        label = labels.get(status, STATE_TEXT[state])
        self.state_pill.setText(label)
        self.state_pill.setProperty(
            "state", "running" if status in (None, "connected") else "waiting"
        )
        repolish(self.state_pill)

    def _apply_state(self, prev: str | None, state: str) -> None:
        idle = state == "stopped"
        running = state == "running"
        for w in self._inputs:
            w.setEnabled(idle)
        self.act_save.setEnabled(idle)
        self.act_reload.setEnabled(idle)
        self.start_btn.setEnabled(idle)
        self.act_start.setEnabled(idle)
        self.stop_btn.setEnabled(running)
        self.stop_btn.setText("■  Остановить")
        self.act_stop.setEnabled(running)
        self.act_force.setEnabled(not idle)
        for w in (self.auth_bot_btn, self.auth_owner_btn, self.act_auth_bot, self.act_auth_owner):
            w.setEnabled(running)
        self._update_rec_buttons()

        self.state_pill.setText(STATE_TEXT[state])
        self.state_pill.setProperty("state", state)
        repolish(self.state_pill)

        if running and prev != "running":
            self._started_at = time.monotonic()
        if idle:
            self._started_at = None
            if prev is not None:
                if not self._stop_requested and not self._closing:
                    extra = (f" Автоперезапуск через {self.runner.restart_in} с."
                             if self.runner.restart_pending else "")
                    self._notify("Бот остановился", "Процесс бота завершился сам - подробности в логе." + extra,
                                 QSystemTrayIcon.MessageIcon.Warning)
                self._stop_requested = False
                self.rec_panel.clear_active()
                # Подтягиваем в поля ID, которые бот мог автоопределить и записать в .env
                if core.ENV_PATH.exists():
                    self._load_form()
        self._last_pending = -1  # пересчитать подпись «перезапуск через…» на следующем тике
        self._update_tray_tooltip()
        self._update_title()

    def _apply_rec(self, prev: int, count: int) -> None:
        self.rec_pill.setVisible(count > 0)
        self.rec_pill.setText("● REC" if count == 1 else f"● REC × {count}")
        self._update_rec_buttons()
        icon = self._icon_rec if count else self._icon_idle
        self.setWindowIcon(icon)
        self.header_logo.setPixmap(icon.pixmap(30, 30))
        if self.tray:
            self.tray.setIcon(icon)
        if count > prev:
            self._notify("Запись чата началась", "Сообщения чата сохраняются в файл.")
        elif count < prev and self.runner.state == "running":
            self._notify("Запись чата остановлена", "Файл закрыт, хэши записаны в лог.")
        self.rec_panel.refresh()
        self._update_title()

    def _update_title(self) -> None:
        title = APP_NAME
        if self._last_rec:
            title = "● REC - " + title
        if self._dirty:
            title += "  •  не сохранено"
        self.setWindowTitle(title)

    # ---------- трей и закрытие ----------
