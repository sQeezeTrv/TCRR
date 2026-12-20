"""System-tray, background preferences and window visibility behavior.

This mixin is kept separate from QMainWindow so tray behavior can be maintained
without changing the application's existing lifecycle contract.
"""
from .._common import *


class TrayMixin:
    def _build_tray(self) -> None:
        self.tray = None
        # Выходом управляем сами: закрытие окна != выход из программы.
        QApplication.instance().setQuitOnLastWindowClosed(False)

        self.act_tray.setChecked(self.qs.value("run_in_background", True, type=bool))
        self.act_notify.setChecked(self.qs.value("notify", True, type=bool))
        self.act_autorestart.setChecked(self.qs.value("auto_restart", True, type=bool))
        self.act_autostart_bot.setChecked(self.qs.value("autostart_bot", False, type=bool))
        self.runner.auto_restart = self.act_autorestart.isChecked()
        if self.autostart.supported:
            self.act_autostart_os.setChecked(self.autostart.is_enabled())
            self.autostart.refresh()  # программу могли перенести - обновим путь
        else:
            self.act_autostart_os.setEnabled(False)

        self._try_create_tray()

    def _try_create_tray(self) -> None:
        """В Linux панель с треем при автозапуске может подняться позже программы -
        пробуем ещё минуту. Пока трея нет, окно при закрытии сворачивается в панель задач."""
        if self.tray is not None:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_attempts += 1
            if self._tray_attempts == 1:
                core._gui_log(logging.INFO, "Системный трей пока недоступен - при закрытии окно "
                                                "свернётся в панель задач. (GNOME: нужно расширение AppIndicator.)")
            if self._tray_attempts <= 30:
                QTimer.singleShot(2000, self._try_create_tray)
            return

        self.tray = QSystemTrayIcon(self._icon_rec if self._last_rec else self._icon_idle, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu(self)
        self.tray_status = menu.addAction(APP_NAME)
        self.tray_status.setEnabled(False)
        menu.addSeparator()
        self.tray_toggle = menu.addAction("Показать окно", self._toggle_window)
        menu.addSeparator()
        menu.addAction(self.act_start)
        menu.addAction(self.act_stop)
        menu.addSeparator()
        menu.addAction(self.act_rec_start)
        menu.addAction(self.act_rec_stop)
        menu.addSeparator()
        menu.addAction("Папка записей", self.rec_panel.open_folder)
        menu.addAction("Файл лога", self._open_log_file)
        menu.addAction(self.act_autorestart)
        menu.addSeparator()
        menu.addAction("Выход", self.quit_app)
        menu.aboutToShow.connect(self._update_tray_menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._show_window)
        self.tray.show()
        self._update_tray_tooltip()
        if self._tray_attempts:
            core._gui_log(logging.INFO, "Системный трей появился - значок программы добавлен.")
        if self._pending_hide and self.isMinimized():
            self._pending_hide = False
            self.hide()

    def _notify(self, title: str, text: str, icon=QSystemTrayIcon.MessageIcon.Information) -> None:
        if self.tray and self.act_notify.isChecked():
            self.tray.showMessage(title, text, icon, 5000)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._toggle_window()

    def _window_shown(self) -> bool:
        return self.isVisible() and not self.isMinimized()

    def _toggle_window(self) -> None:
        if self._window_shown():
            self._hide_to_background()
        else:
            self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_to_background(self) -> None:
        """Убрать окно, оставив бота работать: в трей, а если трея нет - в панель задач."""
        self._persist_window_state()
        if self.tray is not None and self.tray.isVisible():
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.qs.setValue("tray_hint_shown", True)
                self._notify(APP_NAME, "Программа работает в фоне. Окно - по клику на значок, "
                                       "выход - через меню значка.")
        else:
            self._pending_hide = True  # трей появится позже - тогда уберём и из панели задач
            self.showMinimized()
            self.statusBar().showMessage("Трей недоступен - окно свёрнуто, бот продолжает работать.", 6000)

    def _update_tray_menu(self) -> None:
        if self.tray is None:
            return
        self.tray_toggle.setText("Скрыть окно" if self._window_shown() else "Показать окно")
        self.tray_status.setText(self._status_line())

    def _status_line(self) -> str:
        state = self.runner.state
        if state == "stopped" and self.runner.restart_pending:
            text = f"Перезапуск через {self.runner.restart_in} с"
        else:
            text = STATE_TEXT[state][2:]
        if state == "running" and self._started_at is not None:
            up = int(time.monotonic() - self._started_at)
            text += f" · {up // 3600:02d}:{up % 3600 // 60:02d}"
        if self._last_rec:
            text += f" · REC × {self._last_rec}" if self._last_rec > 1 else " · REC"
        return text

    def _update_tray_tooltip(self) -> None:
        if self.tray is None:
            return
        tip = f"{APP_NAME}\n{self._status_line()}"
        if tip != self._last_tip:
            self._last_tip = tip
            self.tray.setToolTip(tip)

    def _save_prefs(self) -> None:
        self.qs.setValue("run_in_background", self.act_tray.isChecked())
        self.qs.setValue("notify", self.act_notify.isChecked())
        self.qs.setValue("auto_restart", self.act_autorestart.isChecked())
        self.qs.setValue("autostart_bot", self.act_autostart_bot.isChecked())
        self.runner.auto_restart = self.act_autorestart.isChecked()
        if not self.runner.auto_restart:
            self.runner.cancel_restart()

    def _toggle_autostart(self) -> None:
        want = self.act_autostart_os.isChecked()
        try:
            self.autostart.set_enabled(want)
        except OSError as exc:
            self.act_autostart_os.setChecked(not want)
            QMessageBox.warning(self, "Автозапуск", f"Не удалось изменить автозапуск:\n{exc}")
            return
        if want:
            core._gui_log(logging.INFO, "Автозапуск включён: " + " ".join(self.autostart.command()))
            if not self.act_autostart_bot.isChecked():
                answer = QMessageBox.question(
                    self, "Автозапуск",
                    "Программа будет запускаться свёрнутой в трей при входе в систему.\n\n"
                    "Сразу запускать и бота?",
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.act_autostart_bot.setChecked(True)
                    self._save_prefs()
        else:
            core._gui_log(logging.INFO, "Автозапуск выключен.")
