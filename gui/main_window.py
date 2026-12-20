from ._common import *
from PySide6.QtWidgets import QDialog
import sqlite3
from .theme import THEMES, QSS, ThemeSwitch, make_palette, palette_is_dark, system_is_dark, repolish, make_app_icon, arrow_images
from .theme_editor import ThemeEditorPage
from .theme_manager import BUILTIN_PRESETS, DEFAULT_THEME_BY_MODE, PRESET_MODE, validate_theme
from .animations import AnimatedStack, animate_widget_snapshot
from .ambient_background import AmbientBackground
from .workers import run_in_thread, lookup_logins, fetch_stream_info, scan_chat_statistics, fetch_follower_info
from .helpers import open_path, reveal_in_explorer, muted_label
from .log_panel import LogPanel
from .recordings_panel import RecordingsPanel
from .settings_panel import build_settings_panel
from .dashboard import Dashboard
from .stream_stats import StreamStatsPanel
from .viewer_lookup import ViewerLookupPanel
from .moments import MomentsPanel
from .workspace_pages import WorkspacePages
from .controllers.bot_controller import BotControlMixin
from .controllers.tray_controller import TrayMixin

# ==========================================
# ГЛАВНОЕ ОКНО
# ==========================================

class MainWindow(BotControlMixin, TrayMixin, QMainWindow):
    def __init__(self, system_dark_fallback: bool):
        super().__init__()
        self._resize_apply_timer = QTimer(self, singleShot=True, interval=120)
        self._resize_apply_timer.timeout.connect(self._apply_responsive_layout)
        self.qs = QSettings(ORG_NAME, "gui")
        self.runner = service.BotService()  # бот живёт, пока живёт процесс, а не окно
        self.autostart = service.Autostart(APP_NAME)
        self._system_dark_fallback = system_dark_fallback
        self._theme_mode = str(self.qs.value("theme", "system"))
        if self._theme_mode == "custom":
            # Migrate the previous single custom theme into the dark slot.
            self._theme_mode = "dark"
        if self._theme_mode not in ("dark", "light", "system"):
            self._theme_mode = "system"
        self._theme_selections = {
            mode: str(self.qs.value(f"theme_{mode}_name", default))
            for mode, default in DEFAULT_THEME_BY_MODE.items()
        }
        self._theme_custom_tokens = {"dark": None, "light": None}
        import json
        for mode in ("dark", "light"):
            stored = self.qs.value(f"theme_{mode}_tokens", "")
            if stored:
                try:
                    self._theme_custom_tokens[mode] = validate_theme(json.loads(str(stored)))
                    self._theme_selections[mode] = "custom"
                except (ValueError, TypeError):
                    self._theme_custom_tokens[mode] = None
        for mode in ("dark", "light"):
            selected = self._theme_selections[mode]
            if selected not in BUILTIN_PRESETS and selected != "custom":
                self._theme_selections[mode] = DEFAULT_THEME_BY_MODE[mode]
            if selected == "custom" and self._theme_custom_tokens[mode] is None:
                self._theme_selections[mode] = DEFAULT_THEME_BY_MODE[mode]
        legacy_custom = self.qs.value("custom_theme_tokens", "")
        if legacy_custom and not self._theme_custom_tokens[self._theme_mode if self._theme_mode in ("dark", "light") else "dark"]:
            try:
                self._theme_custom_tokens["dark"] = validate_theme(json.loads(str(legacy_custom)))
                self._theme_selections["dark"] = "custom"
            except (ValueError, TypeError):
                pass
        self._tokens = THEMES["light"]
        self._theme_preferences = {
            "font_family": str(self.qs.value("theme_font_family", "")),
            "font_size": int(self.qs.value("theme_font_size", 10)),
            "corner_radius": int(self.qs.value("theme_corner_radius", 12)),
            "density": int(self.qs.value("theme_density", 6)),
            "background_image": str(self.qs.value("theme_background_image", "")),
            "background_opacity": int(self.qs.value("theme_background_opacity", 45)),
        }
        self._icon_idle = make_app_icon()
        self._icon_rec = make_app_icon(rec=True)

        self._last_state: str | None = None
        self._last_rec = 0
        self._started_at: float | None = None
        self._stop_requested = False
        self._closing = False
        self._close_deadline = 0.0
        self._quit_requested = False
        self._force_exit = False
        self._tray_hint_shown = bool(self.qs.value("tray_hint_shown", False, type=bool))
        self._tray_attempts = 0
        self._last_pending = -1
        self._session_ending = False
        self._pending_hide = False
        self._last_tip = None
        self._loading = False
        self._dirty = False

        self.setWindowIcon(self._icon_idle)
        self.resize(1280, 860)
        # Keep enough room for fixed cards and page controls.
        self.setMinimumSize(1180, 820)

        self._build_ui()
        self._build_menu()
        self._build_tray()
        self._load_form()
        self.apply_theme()
        # The editor is built before the initial theme is applied; sync its swatches
        # now so it reflects a previously saved custom/system theme.
        self.theme_editor_page.theme_tokens = dict(self._tokens)
        self.theme_editor_page._refresh_colors()
        self._restore_window_state()

        self._log_timer = QTimer(self, interval=100)
        self._log_timer.timeout.connect(self._drain_logs)
        self._log_timer.start()
        self._status_timer = QTimer(self, interval=300)
        self._status_timer.timeout.connect(self._poll_status)
        self._status_timer.start()
        self._dashboard_timer = QTimer(self, interval=1000)
        self._dashboard_timer.timeout.connect(self._refresh_dashboard)
        self._dashboard_timer.start()
        self._viewer_timer = QTimer(self, interval=60000)
        self._viewer_timer.timeout.connect(self._request_viewer_count)
        self._viewer_pending = False
        self._followers_pending = False
        self._followers_checked_at = 0.0
        self._chat_stats_path = ""
        self._chat_stats_offset = 0
        self._chat_stats_messages = 0
        self._chat_stats_users = set()
        self._viewer_info = None
        self._viewer_error = ""
        self._viewer_checked = False
        self._auth_status_cache = "Проверяем…"
        self._auth_status_checked_at = 0.0
        self._viewer_timer.start()
        self._poll_status()
        self._request_viewer_count()

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda *_: self._theme_mode == "system" and self.apply_theme())

        if not core.ENV_PATH.exists():
            core._gui_log(
                logging.INFO,
                f"Файл .env не найден. Откройте разделы настроек в боковой панели и нажмите «Сохранить» ({core.ENV_PATH}).",
            )

    # ---------- построение интерфейса ----------

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("AppBody")
        body.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(10, 10, 10, 10)
        body_layout.setSpacing(10)

        self.tabs = QTabWidget()
        self.log_panel = LogPanel()
        self.rec_panel = RecordingsPanel()
        self.rec_panel.message.connect(lambda msg: self.statusBar().showMessage(msg, 4000))
        self.tabs.addTab(self.log_panel, "Лог")
        self.tabs.addTab(self.rec_panel, "Записи чата")

        self.settings_panel = self._build_settings_panel()
        self.content_stack = AnimatedStack()
        self.dashboard = Dashboard(self)
        self.stats_panel = StreamStatsPanel()
        self.viewer_panel = ViewerLookupPanel(
            self._recordings_dir,
            lambda: (
                core.Settings.from_values(self._form_values()).client_id,
                core.Settings.from_values(self._form_values()).client_secret,
                core.Settings.from_values(self._form_values()).owner_id,
            ),
        )
        self.moments_panel = MomentsPanel(self._current_recording_path, self._open_moment_recording)
        self.content_stack.addWidget(self.dashboard)
        self.content_stack.addWidget(self.tabs)
        self.content_stack.addWidget(self.stats_panel)
        self.content_stack.addWidget(self.viewer_panel)
        self.content_stack.addWidget(self.moments_panel)
        self.workspace = WorkspacePages(self)
        for page in self.workspace.pages.values():
            self.content_stack.addWidget(page)
        self.theme_editor_page = ThemeEditorPage(self)
        self.content_stack.addWidget(self.theme_editor_page)
        self.content_stack.addWidget(self.settings_panel)
        self.content_stack.setCurrentWidget(self.dashboard)

        self.sidebar = self._build_sidebar()
        body_layout.addWidget(self.sidebar)

        # Pages keep their native widget sizes; the window minimum prevents clipping.
        self.content_stack.setMinimumSize(1000, 700)
        body_layout.addWidget(self.content_stack, 1)

        # Ambient layer sits behind the actual widgets, so it never blocks input.
        self._ambient_host = body
        self.ambient_background = AmbientBackground(body)
        self.ambient_background.setGeometry(body.rect())
        self.ambient_background.lower()
        body.installEventFilter(self)

        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self.rec_panel.show_requested.connect(
            lambda: (self.show_recordings(), self._show_window())
        )
        self.rec_panel.user_selected.connect(self.open_viewer)

    def _build_sidebar(self) -> QWidget:
        rail = QFrame()
        rail.setObjectName("NavRail")
        rail.setMinimumWidth(58)
        rail.setMaximumWidth(58)
        rail.installEventFilter(self)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(6)
        self._nav_items = []

        def nav_button(glyph: str, label: str, tooltip: str, callback):
            button = QToolButton()
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setText(f"{glyph}  {label}")
            button.setToolTip(tooltip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setMinimumHeight(42)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.installEventFilter(self)
            button.clicked.connect(callback)
            layout.addWidget(button)
            self._nav_items.append((button, glyph, label))
            return button

        self.home_btn = nav_button("⌂", "Главная", "Обзор состояния приложения", self.show_dashboard)
        self.log_btn = nav_button("≡", "Лог", "Открыть журнал событий", self.show_log)
        self.stats_btn = nav_button("▥", "Статистика", "Статистика Twitch-эфиров", self.show_statistics)
        self.viewer_btn = nav_button("◎", "Зрители", "Публичный поиск информации о зрителе Twitch", self.show_viewers)
        self.participants_btn = nav_button("♙", "Участники", "Профили и статистика участников по всему архиву", lambda: self.show_workspace("participants"))
        self.moments_btn = nav_button("◆", "Моменты", "Личные маркеры интересных моментов", self.show_moments)
        self.search_btn = nav_button("⌕", "Поиск", "Поиск по всему архиву", lambda: self.show_workspace("search"))
        self.reports_btn = nav_button("▤", "Отчёты", "Аналитика отдельных записей", lambda: self.show_workspace("reports"))
        self.archive_btn = nav_button("▣", "Архив", "Размер и целостность записей", lambda: self.show_workspace("archive"))
        self.theme_btn = nav_button("✦", "Оформление", "Темы, цвета, шрифты, стекло и фон приложения", self.show_theme_editor)
        self.settings_btn = nav_button(
            "⚙", "Настройки", "Записи чата, приложение Twitch, аккаунты и авторизация",
            lambda: self.show_settings_section("app"),
        )
        layout.addStretch(1)
        self._sidebar_expanded = False
        self._sidebar_animation = None
        self._sidebar_collapse_timer = QTimer(self, singleShot=True, interval=220)
        self._sidebar_collapse_timer.timeout.connect(self._collapse_sidebar_if_outside)
        self.home_btn.setChecked(True)
        self._update_sidebar_labels()
        return rail

    def eventFilter(self, watched, event) -> bool:
        # Qt may deliver events while __init__ is still building the sidebar,
        # and again while QObject wrappers are being torn down at application exit.
        if getattr(self, "_closing", True):
            return super().eventFilter(watched, event)

        central = getattr(self, "_central_surface", None)
        if watched is central and event.type() == QEvent.Type.Resize:
            background = getattr(self, "ambient_background", None)
            if background is not None:
                background.setGeometry(central.rect())

        ambient_host = getattr(self, "_ambient_host", None)
        if watched is ambient_host and event.type() == QEvent.Type.Resize:
            background = getattr(self, "ambient_background", None)
            if background is not None:
                background.setGeometry(ambient_host.rect())
                background.set_motion_enabled(False)

        sidebar = getattr(self, "sidebar", None)
        nav_items = getattr(self, "_nav_items", ())
        if watched is sidebar or any(watched is item[0] for item in nav_items):
            timer = getattr(self, "_sidebar_collapse_timer", None)
            if timer is None:
                return super().eventFilter(watched, event)
            try:
                if event.type() == QEvent.Type.Enter:
                    timer.stop()
                    self._set_sidebar_expanded(True)
                elif event.type() == QEvent.Type.Leave:
                    timer.start()
            except RuntimeError:
                # The underlying C++ QObject may already have been deleted by Qt.
                pass
        return super().eventFilter(watched, event)

    def _collapse_sidebar_if_outside(self) -> None:
        point = self.sidebar.mapFromGlobal(QCursor.pos())
        if not self.sidebar.rect().contains(point):
            self._set_sidebar_expanded(False)

    def _update_sidebar_labels(self) -> None:
        for button, glyph, label in self._nav_items:
            button.setText(f"{glyph}  {label}" if self._sidebar_expanded else glyph)
            button.setProperty("compact", not self._sidebar_expanded)
            repolish(button)

    def _set_sidebar_expanded(self, expanded: bool) -> None:
        if self._sidebar_expanded == expanded:
            return
        self._sidebar_expanded = expanded
        if expanded:
            self._update_sidebar_labels()
        animation = self._sidebar_animation
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        # Start from the currently rendered width so interrupted transitions
        # reverse smoothly instead of jumping to the previous target width.
        current_width = self.sidebar.width()
        self.sidebar.setMaximumWidth(current_width)
        animation = QPropertyAnimation(self.sidebar, b"maximumWidth", self)
        animation.setDuration(460)
        animation.setStartValue(current_width)
        animation.setEndValue(184 if expanded else 58)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sidebar_animation = animation
        def cleanup():
            if self._sidebar_animation is animation:
                self._sidebar_animation = None
                if not expanded:
                    self._update_sidebar_labels()
            animation.deleteLater()
        animation.finished.connect(cleanup)
        animation.start()

    def show_dashboard(self) -> None:
        self.home_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.dashboard)
        self._refresh_dashboard()

    def show_log(self) -> None:
        self.log_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.log_panel)

    def show_recordings(self) -> None:
        self.log_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.rec_panel)
        self.rec_panel.refresh()

    def show_statistics(self) -> None:
        self.stats_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.stats_panel)
        self.stats_panel.update_stream(self._viewer_info)

    def show_viewers(self) -> None:
        self.viewer_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.viewer_panel)

    def open_viewer(self, login: str) -> None:
        self.viewer_panel.login.setText(login)
        self.show_viewers()
        self._show_window()
        self.viewer_panel.search()

    def show_moments(self) -> None:
        self.moments_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.moments_panel)
        self.moments_panel.refresh()

    def _current_recording_path(self):
        active = next(iter(self.rec_panel._active), None)
        if active:
            return active
        if self.rec_panel._all_files:
            return str(self.rec_panel._all_files[0])
        return None

    def _open_moment_recording(self, path: str) -> None:
        target = Path(path)
        if target.is_file():
            self.rec_panel.read_path(target)
            self.show_recordings()
            self._show_window()

    def show_workspace(self, key: str) -> None:
        button = getattr(self, f"{key}_btn", None)
        if button is not None:
            button.setChecked(True)
        page = self.workspace.pages.get(key)
        if page is not None:
            self.content_stack.setCurrentWidget(page)
            self.workspace.refresh(key)

    def open_workspace_recording(self, path: Path) -> None:
        if path.is_file():
            self.rec_panel.read_path(path)
            self.show_recordings()
            self._show_window()

    def show_theme_editor(self) -> None:
        self.theme_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.theme_editor_page)

    def show_settings_section(self, key: str) -> None:
        page = self.settings_pages.get(key)
        if page is None:
            return
        self.settings_btn.setChecked(True)
        self.content_stack.setCurrentWidget(self.settings_panel)
        self.settings_stack.setCurrentWidget(page)

    def _refresh_dashboard(self) -> None:
        if not hasattr(self, "dashboard"):
            return
        settings = core.Settings.from_values(self._form_values())
        missing = settings.missing()
        state = self.runner.state
        uptime = "—"
        if state == "running" and self._started_at is not None:
            seconds = max(0, int(time.monotonic() - self._started_at))
            hours, rem = divmod(seconds, 3600)
            uptime = f"{hours:02d}:{rem // 60:02d}:{rem % 60:02d}"
        self.dashboard.update_data(
            state=state, uptime=uptime, recording_count=self._last_rec,
            files_count=len(self.rec_panel._all_files), setup_ready=not missing,
            account=settings.owner_login or settings.owner_id or "Не указан",
            auth_text=self._auth_status_text(settings),
            viewer_text=self._viewer_display_text(),
            recent=list(self.log_panel._entries)[-5:],
            runtime_status=getattr(self.runner, "runtime_status", None),
        )

    def _auth_status_text(self, settings) -> str:
        if time.monotonic() - self._auth_status_checked_at < 5:
            return self._auth_status_cache
        if not settings.bot_id.isdigit() or not settings.owner_id.isdigit():
            self._auth_status_cache = "Укажи ID бота и канала"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        if not core.DB_PATH.exists():
            self._auth_status_cache = "Токены ещё не сохранены"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        try:
            uri = core.DB_PATH.as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=0.2) as connection:
                rows = connection.execute("SELECT user_id FROM tokens").fetchall()
            token_ids = {str(row[0]) for row in rows}
        except (sqlite3.Error, OSError):
            self._auth_status_cache = "База токенов недоступна"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        bot_ok = settings.bot_id in token_ids
        owner_ok = settings.owner_id in token_ids
        if bot_ok and owner_ok:
            result = "Бот и владелец подключены"
        elif bot_ok:
            result = "Бот подключён · владелец не авторизован"
        elif owner_ok:
            result = "Владелец подключён · бот не авторизован"
        else:
            result = "Токены не найдены"
        self._auth_status_cache = result
        self._auth_status_checked_at = time.monotonic()
        return result

    def _viewer_display_text(self) -> str:
        settings = core.Settings.from_values(self._form_values())
        if not settings.client_id or (settings.app_mode == "custom" and not settings.client_secret):
            return "Настрой Client ID и Secret"
        if not settings.owner_id:
            return "Укажи ID или логин канала"
        if self._viewer_info is not None:
            return f'{self._viewer_info["viewer_count"]:,}'.replace(",", " ")
        if self._viewer_checked:
            return "Не в эфире"
        if self._viewer_error:
            return "Нет данных"
        return "Загрузка…" if self._viewer_pending else "Ожидание…"

    def _request_viewer_count(self) -> None:
        if self._viewer_pending:
            return
        settings = core.Settings.from_values(self._form_values())
        if not settings.client_id or (settings.app_mode == "custom" and not settings.client_secret) or not settings.owner_id:
            self._viewer_info = None
            self._viewer_error = ""
            self._refresh_dashboard()
            return
        self._viewer_pending = True
        self._viewer_checked = False
        self._viewer_info = None
        self._viewer_error = ""
        self._refresh_dashboard()
        run_in_thread(
            fetch_stream_info, settings.client_id, settings.client_secret, settings.owner_id,
            on_done=self._viewer_count_done, on_fail=self._viewer_count_failed,
        )

    def _viewer_count_done(self, info) -> None:
        self._viewer_pending = False
        self._viewer_info = info
        self._viewer_error = ""
        self._viewer_checked = True
        self.stats_panel.update_stream(info)
        self._request_follower_count()
        active_path = next(iter(self.rec_panel._active), None)
        if active_path:
            if active_path != self._chat_stats_path:
                self._chat_stats_path = active_path
                self._chat_stats_offset = 0
                self._chat_stats_messages = 0
                self._chat_stats_users.clear()
                self.stats_panel.update_chat_stats(0, 0)
            run_in_thread(
                scan_chat_statistics, active_path, self._chat_stats_offset,
                on_done=lambda result, path=active_path: self._chat_stats_done(path, result),
            )
        self._refresh_dashboard()

    def _chat_stats_done(self, path: str, result) -> None:
        if path != self._chat_stats_path:
            return
        offset, message_count, users = result
        self._chat_stats_offset = max(self._chat_stats_offset, int(offset))
        self._chat_stats_messages += int(message_count)
        self._chat_stats_users.update(users)
        self.stats_panel.update_chat_stats(
            self._chat_stats_messages, len(self._chat_stats_users)
        )

    def _request_follower_count(self) -> None:
        if self._followers_pending or time.monotonic() - self._followers_checked_at < 300:
            return
        settings = core.Settings.from_values(self._form_values())
        if not settings.client_id or not settings.owner_id.isdigit():
            return
        self._followers_pending = True
        run_in_thread(
            fetch_follower_info, settings.client_id, settings.owner_id, "",
            on_done=self._follower_count_done, on_fail=self._follower_count_failed,
        )

    def _follower_count_done(self, result) -> None:
        self._followers_pending = False
        self._followers_checked_at = time.monotonic()
        self.stats_panel.update_follower_count(result.get("total_followers", 0))

    def _follower_count_failed(self, error: str) -> None:
        self._followers_pending = False
        self._followers_checked_at = time.monotonic()
        self.stats_panel.set_followers_unavailable(error)

    def _viewer_count_failed(self, error: str) -> None:
        self._viewer_pending = False
        self._viewer_info = None
        self._viewer_error = error
        self._viewer_checked = False
        # A network/API failure is not evidence that the stream ended.
        self._refresh_dashboard()

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        h = QHBoxLayout(header)
        h.setContentsMargins(16, 10, 12, 10)
        h.setSpacing(10)

        logo = QLabel()
        logo.setPixmap(self._icon_idle.pixmap(30, 30))
        self.header_logo = logo
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        h.addWidget(logo)
        h.addWidget(title)
        self.header_tagline = muted_label("запись чата, !rec и !up")
        h.addWidget(self.header_tagline)
        h.addStretch(1)

        # Ручной старт/стоп записи (то же, что !rec в чате): работает, пока бот запущен.
        self.rec_start_btn = QPushButton("● Запись")
        self.rec_start_btn.setToolTip("Начать запись чата канала владельца (F6)")
        self.rec_start_btn.clicked.connect(lambda: self._send_rec_command("start"))
        self.rec_stop_btn = QPushButton("■ Стоп записи")
        self.rec_stop_btn.setProperty("kind", "danger")
        self.rec_stop_btn.setToolTip("Остановить запись и посчитать хэши (Shift+F6)")
        self.rec_stop_btn.clicked.connect(lambda: self._send_rec_command("stop"))
        for b in (self.rec_start_btn, self.rec_stop_btn):
            b.setEnabled(False)
            h.addWidget(b)
        h.addSpacing(6)

        self.state_pill = QLabel()
        self.state_pill.setProperty("pill", True)
        self.rec_pill = QLabel()
        self.rec_pill.setProperty("pill", True)
        self.rec_pill.setProperty("state", "rec")
        self.rec_pill.hide()
        self.uptime_label = muted_label()
        self.uptime_label.setWordWrap(False)
        for w in (self.state_pill, self.rec_pill, self.uptime_label):
            h.addWidget(w)

        self.theme_switch = ThemeSwitch("Тёмная тема")
        self.theme_switch.setObjectName("ThemeSwitch")
        self.theme_switch.setToolTip("Переключить светлую и тёмную тему")
        self.theme_switch.toggled.connect(
            lambda enabled: self.set_theme_mode("dark" if enabled else "light")
        )
        h.addSpacing(8)
        h.addWidget(self.theme_switch)
        self._header_layout = h
        return header

    def _build_settings_panel(self) -> QWidget:
        return build_settings_panel(self)

    def _build_menu(self) -> None:
        mb = self.menuBar()

        def action(menu, text, slot, shortcut=None, checkable=False):
            act = QAction(text, self, checkable=checkable)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(slot)
            menu.addAction(act)
            return act

        m = mb.addMenu("Файл")
        self.act_save = action(m, "Сохранить настройки", self._on_save, "Ctrl+S")
        self.act_reload = action(m, "Перечитать .env", self._reload_form, "Ctrl+R")
        m.addSeparator()
        action(m, "Открыть .env в редакторе", self._open_env)
        action(m, "Папка программы", lambda: open_path(core.BASE_DIR))
        action(m, "Папка записей", self.rec_panel.open_folder)
        m.addSeparator()
        action(m, "Выход", self.quit_app, "Ctrl+Q")

        m = mb.addMenu("Бот")
        self.act_start = action(m, "Запустить", self._on_start, "F5")
        self.act_stop = action(m, "Остановить", self._on_stop, "Shift+F5")
        self.act_force = action(m, "Остановить принудительно", self._on_force_stop)
        m.addSeparator()
        self.act_rec_start = action(m, "Начать запись чата", lambda: self._send_rec_command("start"), "F6")
        self.act_rec_stop = action(m, "Остановить запись чата", lambda: self._send_rec_command("stop"), "Shift+F6")
        self.act_rec_start.setEnabled(False)
        self.act_rec_stop.setEnabled(False)
        m.addSeparator()
        action(m, "Поставить маркер момента", self.moments_panel.add_marker, "F7")
        m.addSeparator()
        self.act_auth_bot = action(m, "Авторизовать бота…", lambda: self._open_auth(core.BOT_SCOPES))
        self.act_auth_owner = action(m, "Авторизовать владельца…", lambda: self._open_auth(core.OWNER_SCOPES))

        m = mb.addMenu("Вид")
        action(m, "Следовать теме системы", self.use_system_theme)
        action(m, "Переключить тему", self.toggle_theme, "Ctrl+T")
        m.addSeparator()
        action(m, "Редактор темы…", self.show_theme_editor)
        m.addSeparator()
        action(m, "Поиск по логу", self._focus_log_search, "Ctrl+F")
        action(m, "Очистить лог", self.log_panel.clear, "Ctrl+L")
        action(m, "Открыть файл лога (bot.log)", self._open_log_file)

        m = mb.addMenu("Фон")
        self.act_tray = action(m, "Работать в фоне при закрытии окна", self._save_prefs, checkable=True)
        self.act_notify = action(m, "Уведомления в трее", self._save_prefs, checkable=True)
        m.addSeparator()
        self.act_autorestart = action(m, "Перезапускать бота после сбоя", self._save_prefs, checkable=True)
        self.act_autostart_bot = action(m, "Запускать бота при старте программы", self._save_prefs, checkable=True)
        self.act_autostart_os = action(m, "Запускать программу вместе с системой", self._toggle_autostart,
                                       checkable=True)
        m.addSeparator()
        self.act_hide = action(m, "Свернуть в фон", self._hide_to_background, "Ctrl+H")

        m = mb.addMenu("Справка")
        action(m, "Twitch Developer Console", lambda: QDesktopServices.openUrl(QUrl("https://dev.twitch.tv/console/apps")))
        action(m, "О программе", self._about)

    # ---------- тема ----------

    def _effective_mode(self) -> str:
        if self._theme_mode in ("dark", "light"):
            return self._theme_mode
        return "dark" if system_is_dark(self._system_dark_fallback) else "light"

    def _effective_theme(self) -> str:
        mode = self._effective_mode()
        return self._theme_selections[mode]

    def _apply_scaled_stylesheet(self, theme_name: str | None = None) -> None:
        """Apply the theme without scaling fonts, cards, or layout metrics to the window."""
        name = theme_name or self._effective_theme()
        preferences = getattr(self, "_theme_preferences", {})
        font_family = str(preferences.get("font_family") or QApplication.font().family())
        font_family = font_family.replace("\\", "").replace('"', "")
        font_size = max(8, min(24, int(preferences.get("font_size", 10))))
        radius = max(0, min(28, int(preferences.get("corner_radius", 12))))
        density = max(0, min(12, int(preferences.get("density", 6))))
        signature = (
            tuple(sorted(self._tokens.items())), font_family, font_size, radius, density,
        )
        if getattr(self, "_last_style_signature", None) == signature:
            return
        stylesheet = QSS.substitute(
            self._tokens, **arrow_images(self._tokens["muted"]),
            font_family=font_family, font_size=font_size,
        )
        # Scale every explicit QSS font size as well as the root widget font.
        font_scale = font_size / 10.0
        stylesheet = re.sub(
            r"(font-size:\s*)([0-9]+(?:\.[0-9]+)?)(pt)",
            lambda match: f"{match.group(1)}{float(match.group(2)) * font_scale:.2f}{match.group(3)}",
            stylesheet,
        )
        pad_y = 4 + density // 3
        pad_x = 8 + density // 2
        stylesheet += (
            f"\\nQFrame#Card, QFrame#StatsMetric, QFrame#StatsSurface, QFrame#StatsHero "
            f"{{ border-radius: {radius}px; }}"
            f"\\nQPushButton, QToolButton {{ padding: {pad_y}px {pad_x}px; }}"
        )
        QApplication.instance().setStyleSheet(stylesheet)
        self._last_style_signature = signature

    def _apply_responsive_layout(self) -> None:
        if getattr(self, "_closing", True):
            return
        self._apply_scaled_stylesheet()
        if not hasattr(self, "header_tagline"):
            return
        width = self.width()
        self.header_tagline.setVisible(width >= 930)
        self.uptime_label.setVisible(width >= 880)
        if width < 820:
            self.rec_start_btn.setText("● REC")
            self.rec_stop_btn.setText("■ Стоп")
        else:
            self.rec_start_btn.setText("● Запись")
            self.rec_stop_btn.setText("■ Стоп записи")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not getattr(self, "_closing", True):
            # Coalesce resize events and re-polish the app only after resizing pauses.
            timer = getattr(self, "_resize_apply_timer", None)
            if timer is not None:
                timer.start()

    def apply_theme(self, animate: bool = False) -> None:
        name = self._effective_theme()
        # Capture the old appearance before the stylesheet changes; the overlay
        # fades while large text views finish their incremental theme redraw.
        snapshot = self.grab() if animate and self.isVisible() else None
        mode = self._effective_mode()
        if name == "custom":
            new_tokens = dict(self._theme_custom_tokens[mode] or THEMES[mode])
        else:
            new_tokens = dict(BUILTIN_PRESETS.get(name, THEMES.get(name, THEMES[mode])))
        tokens_changed = new_tokens != self._tokens
        self._tokens = new_tokens
        app = QApplication.instance()
        if tokens_changed:
            app.setPalette(make_palette(self._tokens))
        self._apply_scaled_stylesheet(name)
        if tokens_changed:
            self.log_panel.set_tokens(self._tokens)
            self.rec_panel.set_tokens(self._tokens)
            self.dashboard.set_tokens(self._tokens)
        self.ambient_background.set_background_image(
            self._theme_preferences.get("background_image", ""),
            self._theme_preferences.get("background_opacity", 45),
        )
        self.ambient_background.update()
        theme_is_dark = mode == "dark"
        self.theme_switch.setCheckedAnimated(theme_is_dark)
        self.theme_switch.setToolTip(
            "Тёмная тема включена" if theme_is_dark else "Светлая тема включена"
        )
        self._applied_theme = name
        editor = getattr(self, "theme_editor_page", None)
        if editor is not None:
            editor.sync_theme_from_owner()
        if snapshot is not None:
            animate_widget_snapshot(self, snapshot, 520)

    def set_theme_mode(self, mode: str) -> None:
        if mode not in ("dark", "light", "system"):
            return
        self._theme_mode = mode
        self.qs.setValue("theme", mode)
        self.apply_theme(animate=True)

    def _preview_theme_tokens(self, tokens: dict) -> None:
        """Apply temporary editor colors without persisting them."""
        try:
            self._tokens = validate_theme(tokens)
        except ValueError:
            return
        app = QApplication.instance()
        app.setPalette(make_palette(self._tokens))
        self._apply_scaled_stylesheet("preview")
        self.log_panel.set_tokens(self._tokens)
        self.rec_panel.set_tokens(self._tokens)
        self.dashboard.set_tokens(self._tokens)
        self.ambient_background.set_background_image(
            self._theme_preferences.get("background_image", ""),
            self._theme_preferences.get("background_opacity", 45),
        )
        self.ambient_background.update()

    def preview_theme_editor(
        self, tokens: dict, preferences: dict, animate: bool = False,
        preset_name: str | None = None,
    ) -> None:
        """Preview a preset or a custom palette for the currently selected mode."""
        mode = self._effective_mode()
        clean_tokens = validate_theme(tokens)
        if preset_name in BUILTIN_PRESETS:
            mode = PRESET_MODE[preset_name]
            self._theme_mode = mode
            self.qs.setValue("theme", mode)
            self._theme_selections[mode] = preset_name
            self._theme_custom_tokens[mode] = None
            self.qs.setValue(f"theme_{mode}_name", preset_name)
            self.qs.remove(f"theme_{mode}_tokens")
        else:
            self._theme_selections[mode] = "custom"
            self._theme_custom_tokens[mode] = clean_tokens
        self._theme_preferences = dict(preferences)
        self.apply_theme(animate=animate)

    def save_theme_editor(
        self, tokens: dict, preferences: dict, preset_name: str | None = None,
    ) -> None:
        import json
        self.preview_theme_editor(tokens, preferences, preset_name=preset_name)
        mode = self._effective_mode()
        self.qs.setValue("theme", self._theme_mode)
        self.qs.setValue(f"theme_{mode}_name", self._theme_selections[mode])
        if self._theme_selections[mode] == "custom":
            self.qs.setValue(
                f"theme_{mode}_tokens",
                json.dumps(self._theme_custom_tokens[mode]),
            )
        else:
            self.qs.remove(f"theme_{mode}_tokens")
        for key, setting in (
            ("font_family", "theme_font_family"), ("font_size", "theme_font_size"),
            ("corner_radius", "theme_corner_radius"), ("density", "theme_density"),
            ("background_image", "theme_background_image"),
            ("background_opacity", "theme_background_opacity"),
        ):
            self.qs.setValue(setting, self._theme_preferences[key])

    def reset_theme_factory(self) -> None:
        """Restore the same clean system-following appearance used on first launch."""
        for key in (
            "custom_theme_tokens", "theme_profiles", "theme_font_family", "theme_font_size",
            "theme_corner_radius", "theme_density", "theme_dark_name", "theme_light_name",
            "theme_dark_tokens", "theme_light_tokens",
            "theme_background_image", "theme_background_opacity",
        ):
            self.qs.remove(key)
        self._theme_mode = "system"
        self.qs.setValue("theme", "system")
        self._theme_selections = dict(DEFAULT_THEME_BY_MODE)
        self._theme_custom_tokens = {"dark": None, "light": None}
        self._theme_preferences = {
            "font_family": "", "font_size": 10,
            "corner_radius": 12, "density": 6, "background_image": "", "background_opacity": 45,
        }
        self.apply_theme(animate=True)

    def toggle_theme(self) -> None:
        self.set_theme_mode("light" if self._effective_mode() == "dark" else "dark")

    def use_system_theme(self) -> None:
        """Вернуться к автоматическому следованию цветовой схеме ОС."""
        self.set_theme_mode("system")

    # ---------- форма / .env ----------

    def _load_form(self) -> None:
        self._loading = True
        try:
            values = core.load_env_values()
            stored_mode = values.get("TWITCH_APP_MODE", "custom")
            self._custom_client_id = (
                values.get("TWITCH_CUSTOM_CLIENT_ID", "")
                or (values.get("TWITCH_CLIENT_ID", "") if stored_mode == "custom" else "")
            )
            mode_index = self.app_mode_combo.findData(stored_mode)
            self.app_mode_combo.setCurrentIndex(max(0, mode_index))
            for key, edit in self.edits.items():
                val = values.get(key, "")
                # Если числовой ID ещё не заполнен, подставляем сохранённый логин
                if key == "TWITCH_BOT_ID" and not val:
                    val = values.get("TWITCH_BOT_LOGIN", "")
                elif key == "TWITCH_OWNER_ID" and not val:
                    val = values.get("TWITCH_OWNER_LOGIN", "")
                edit.setText(val)
            for key, box in self.spins.items():
                try:
                    box.setValue(int(values.get(key) or core.ENV_DEFAULTS[key]))
                except ValueError:
                    box.setValue(int(core.ENV_DEFAULTS[key]))
            self.auto_rec_chk.setChecked(core.parse_bool(values.get("TWITCH_AUTO_RECORD", "false"), False))
            self.auto_ids_chk.setChecked(core.parse_bool(values.get("TWITCH_AUTO_SAVE_IDS", "true"), True))
            if self.app_mode_combo.currentData() == "shared":
                self.edits["TWITCH_CLIENT_ID"].setText(core.PUBLIC_CLIENT_ID)
            else:
                self.edits["TWITCH_CLIENT_ID"].setText(
                    values.get("TWITCH_CLIENT_ID") or self._custom_client_id
                )
        finally:
            self._loading = False
        self._set_dirty(False)
        self.rec_panel.set_dir(self._recordings_dir())

    def _reload_form(self) -> None:
        if self._dirty and QMessageBox.question(
            self, "Перечитать .env", "Несохранённые изменения будут потеряны. Продолжить?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._load_form()
        self.statusBar().showMessage("Настройки перечитаны из .env", 3000)

    @staticmethod
    def _sync_identity(merged, stored, id_key, login_key) -> None:
        """Приводит пару ID/логин к согласованному виду по тому, что введено в поле."""
        value = merged.get(id_key, "").strip()
        if not value:
            # Поле очистили - забываем и старый логин, иначе бот молча вернулся бы к нему.
            merged[id_key] = ""
            merged[login_key] = ""
        elif value.isdigit():
            merged[id_key] = value
            if value != stored.get(id_key, ""):
                merged[login_key] = ""  # ID сменили, прежний логин к нему уже не относится
        else:
            merged[login_key] = core.normalize_login(value)
            merged[id_key] = ""

    def _form_values(self) -> dict:
        merged = core.load_env_values()  # чтобы не затереть поля, которых нет в окне
        merged["TWITCH_APP_MODE"] = str(self.app_mode_combo.currentData() or "custom")
        stored = dict(merged)
        for key, edit in self.edits.items():
            merged[key] = edit.text().strip()
        for key, box in self.spins.items():
            merged[key] = str(box.value())
        if merged["TWITCH_APP_MODE"] == "shared":
            custom_id = (
                self._custom_client_id
                or stored.get("TWITCH_CUSTOM_CLIENT_ID", "")
                or (stored.get("TWITCH_CLIENT_ID", "") if stored.get("TWITCH_APP_MODE") == "custom" else "")
            )
            merged["TWITCH_CUSTOM_CLIENT_ID"] = custom_id
            merged["TWITCH_CLIENT_ID"] = core.PUBLIC_CLIENT_ID
            merged["TWITCH_CLIENT_SECRET"] = ""
        else:
            merged["TWITCH_CUSTOM_CLIENT_ID"] = merged["TWITCH_CLIENT_ID"]
            self._custom_client_id = merged["TWITCH_CLIENT_ID"]
        self._sync_identity(merged, stored, "TWITCH_BOT_ID", "TWITCH_BOT_LOGIN")
        self._sync_identity(merged, stored, "TWITCH_OWNER_ID", "TWITCH_OWNER_LOGIN")
        merged["TWITCH_AUTO_RECORD"] = "true" if self.auto_rec_chk.isChecked() else "false"
        merged["TWITCH_AUTO_SAVE_IDS"] = "true" if self.auto_ids_chk.isChecked() else "false"
        return merged

    def _recordings_dir(self) -> Path:
        return core.Settings.from_values(self._form_values()).recordings_dir

    def _on_field_changed(self, *_args) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        # Поля формы подключают сигналы ещё во время построения панели;
        # кнопка сохранения создаётся в конце build_settings_panel().
        save_btn = getattr(self, "save_btn", None)
        if save_btn is None:
            return
        save_btn.setProperty("dirty", dirty)
        save_btn.setText("Сохранить •" if dirty else "Сохранить")
        repolish(save_btn)
        self._update_title()

    def _set_invalid(self, edit: QLineEdit, invalid: bool) -> None:
        if bool(edit.property("invalid")) != invalid:
            edit.setProperty("invalid", invalid)
            repolish(edit)

    def _highlight_missing(self, missing: list) -> None:
        for key in ("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET", "TWITCH_BOT_ID", "TWITCH_OWNER_ID"):
            self._set_invalid(self.edits[key], any(m.startswith(key) for m in missing))

    def _save_env(self, values: dict) -> bool:
        try:
            core.save_env_values(values)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить .env:\n{exc}")
            return False
        self._set_dirty(False)
        return True

    def _on_save(self) -> None:
        if self.runner.state != "stopped":
            return
        if self._save_env(self._form_values()):
            self.statusBar().showMessage("Настройки сохранены", 4000)
            core._gui_log(logging.INFO, f"Настройки сохранены: {core.ENV_PATH}")
            self.rec_panel.set_dir(self._recordings_dir())
            self._request_viewer_count()

    def _on_browse_dir(self) -> None:
        current = self._recordings_dir()
        initial = str(current if current.is_dir() else core.BASE_DIR)
        chosen = QFileDialog.getExistingDirectory(self, "Папка для логов чата", initial)
        if chosen:
            self.edits["TWITCH_RECORDINGS_DIR"].setText(chosen)
            self.rec_panel.set_dir(self._recordings_dir())

    def _open_env(self) -> None:
        if not core.ENV_PATH.exists():
            QMessageBox.information(self, ".env", "Файла .env ещё нет - сначала сохраните настройки.")
            return
        if not open_path(core.ENV_PATH):
            reveal_in_explorer(core.ENV_PATH)

    # ---------- поиск ID по нику ----------

    def _on_lookup(self) -> None:
        values = self._form_values()
        cid, secret = values["TWITCH_CLIENT_ID"], values["TWITCH_CLIENT_SECRET"]
        mode = values.get("TWITCH_APP_MODE", "custom")
        owner_id = values.get("TWITCH_OWNER_ID", "").strip()
        if not cid or (not secret and mode != "shared"):
            QMessageBox.information(
                self, "Проверка ников",
                "Для личного приложения нужны Client ID и Client Secret. "
                "В общем режиме сначала авторизуй владельца канала."
            )
            return
        roles = [("Бот", self.edits["TWITCH_BOT_ID"].text().strip()),
                 ("Владелец", self.edits["TWITCH_OWNER_ID"].text().strip())]
        logins = [core.normalize_login(v) for _, v in roles if v and not v.isdigit()]
        if not logins:
            self._show_lookup("В обоих полях уже числовые ID - проверять нечего.")
            return
        self.lookup_btn.setEnabled(False)
        self.lookup_btn.setText("Проверяю…")
        run_in_thread(
            lookup_logins, cid, secret, logins, owner_id,
            on_done=lambda res, r=roles: self._lookup_done(r, res),
            on_fail=self._lookup_failed,
        )

    def _lookup_done(self, roles, result: dict) -> None:
        self._lookup_finished()
        t = self._tokens
        lines = []
        for role, value in roles:
            if not value:
                lines.append(f"{role}: <span style='color:{t['muted']}'>не указан</span>")
            elif value.isdigit():
                lines.append(f"{role}: ID {value}")
            else:
                login = core.normalize_login(value)
                if login in result:
                    lines.append(f"{role}: {html.escape(login)} → ID {result[login]} "
                                 f"<span style='color:{t['success']}'>✓</span>")
                else:
                    lines.append(f"{role}: <span style='color:{t['danger']}'>«{html.escape(login)}» не найден</span>")
        self._show_lookup("<br>".join(lines))

    def _lookup_failed(self, error: str) -> None:
        self._lookup_finished()
        self._show_lookup(f"<span style='color:{self._tokens['danger']}'>Ошибка: {html.escape(error)}</span>")

    def _lookup_finished(self) -> None:
        self.lookup_btn.setText("Проверить ники на Twitch")
        self.lookup_btn.setEnabled(self.runner.state == "stopped")

    def _show_lookup(self, text: str) -> None:
        self.lookup_result.setText(text)
        self.lookup_result.show()

    # ---------- запуск / остановка ----------

    def _open_log_file(self) -> None:
        log_file = core.Settings.from_values(self._form_values()).log_file
        if log_file is None:
            QMessageBox.information(self, "Лог", "Запись лога в файл выключена (TWITCH_LOG_FILE=off).")
        elif not log_file.exists():
            QMessageBox.information(self, "Лог", f"Файла лога ещё нет:\n{log_file}")
        elif not open_path(log_file):
            reveal_in_explorer(log_file)

    def on_instance_message(self, message: str) -> None:
        """Программу запустили ещё раз - показываем уже открытое окно."""
        if message.startswith("show"):
            self._show_window()
        if "--start" in message.split():
            self._on_start(interactive=False)

    def on_session_end(self, *_args) -> None:
        """Выход из системы / выключение: успеть закрыть файлы записей и посчитать хэши."""
        if self._session_ending:
            return
        self._session_ending = True
        self._quit_requested = True
        self._stop_requested = True
        self._persist_window_state()
        self.runner.shutdown(timeout=8.0)  # Windows даёт ~5-20 с, Linux-сеансы - похоже

    def request_quit(self) -> None:
        """Выход без вопросов (сигнал ОС, Ctrl+C в терминале)."""
        self._session_ending = True
        self.quit_app()

    def _focus_log_search(self) -> None:
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.log_panel)
        self.log_panel.focus_search()

    def _restore_window_state(self) -> None:
        geometry = self.qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def _persist_window_state(self) -> None:
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("sidebar_expanded", self._sidebar_expanded)
        self._save_prefs()

    def quit_app(self) -> None:
        if self.runner.is_running and not self._session_ending and not self._closing:
            rec = f"\n\nСейчас идёт запись чата ({self._last_rec}) - файлы будут закрыты." if self._last_rec else ""
            if not self._window_shown():
                self._show_window()
            answer = QMessageBox.question(
                self, "Выход",
                "Бот работает. Остановить бота и выйти из программы?" + rec
                + ("\n\nЧтобы бот продолжил работу, просто закройте окно." if self.act_tray.isChecked() else ""),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._quit_requested = True
        self.runner.cancel_restart()
        self.close()

    def closeEvent(self, event) -> None:
        app = QGuiApplication.instance()
        saving_session = bool(app and app.isSavingSession())
        if self.act_tray.isChecked() and not self._quit_requested and not saving_session:
            event.ignore()
            self._hide_to_background()
            return

        if self.runner.is_running and not self._force_exit:
            event.ignore()
            if not self._closing:
                self._closing = True
                self._quit_requested = True
                self._stop_requested = True
                self.setWindowTitle("Останавливаю бота…")
                self.runner.stop()
                self._close_deadline = time.monotonic() + core.STOP_GRACE_SEC + 5
                QTimer.singleShot(200, self._wait_and_close)
            return

        self._persist_window_state()
        self.rec_panel.close_windows()
        if self.tray:
            self.tray.hide()
        self.runner.cancel_restart()
        event.accept()
        QApplication.quit()

    def _wait_and_close(self) -> None:
        if not self.runner.is_running:
            self.runner.reap()
            self.close()
        elif time.monotonic() > self._close_deadline:
            # Не даём окну «зависнуть» навсегда: добиваем процесс и выходим.
            self.runner.force_stop()
            self.runner.join(2.0)
            self._force_exit = True
            self.close()
        else:
            QTimer.singleShot(200, self._wait_and_close)

    def _about(self) -> None:
        QMessageBox.about(
            self, "О программе",
            f"<b>{APP_NAME}</b><br><br>Записывает чат Twitch в текстовые файлы с хэшами SHA256/MD5.<br>"
            "Команды в чате: <code>!rec</code> - старт/стоп записи, <code>!up</code> - аптайм бота.<br><br>"
            f"Папка программы:<br>{html.escape(str(core.BASE_DIR))}",
        )


