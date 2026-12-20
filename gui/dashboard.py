"""Главная панель: быстрый обзор и управление Twitch Chat Recorder."""
from ._common import *
from .helpers import make_card, muted_label
from PySide6.QtWidgets import QGridLayout


class AccentLine(QWidget):
    """Тонкая анимированная линия-акцент под шапкой панели."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(3)
        self._progress = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(2600)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._animation.setLoopCount(-1)
        self._animation.valueChanged.connect(self._set_progress)
        self._animation.start()

    def _set_progress(self, value):
        self._progress = float(value)
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QLinearGradient
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = self.rect()
        base = self.palette().color(QPalette.ColorRole.Highlight)
        base.setAlpha(55)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base)
        painter.drawRoundedRect(bounds, 1.5, 1.5)
        width = max(24, bounds.width() * 0.22)
        left = (bounds.width() + width) * self._progress - width
        gradient = QLinearGradient(left, 0, left + width, 0)
        glow = self.palette().color(QPalette.ColorRole.Highlight)
        edge = QColor(glow)
        edge.setAlpha(0)
        gradient.setColorAt(0.0, edge)
        gradient.setColorAt(0.5, glow)
        gradient.setColorAt(1.0, edge)
        painter.setBrush(gradient)
        painter.drawRoundedRect(bounds, 1.5, 1.5)
        painter.end()


class Dashboard(QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._tokens = None

        page = QVBoxLayout(self)
        page.setContentsMargins(14, 12, 14, 12)
        page.setSpacing(10)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        heading = QLabel("Панель управления")
        heading.setObjectName("DashboardTitle")
        subtitle = muted_label("Состояние бота, эфира и локальных записей — в одном месте")
        title_box.addWidget(heading)
        title_box.addWidget(subtitle)
        top.addLayout(title_box)
        top.addStretch(1)
        page.addLayout(top)
        self.accent_line = AccentLine(self)
        page.addWidget(self.accent_line)

        # A wide status hero gives the dashboard a clear visual starting point.
        self.hero = QFrame()
        self.hero.setObjectName("DashboardHero")
        hero_layout = QHBoxLayout(self.hero)
        self.hero_layout = hero_layout
        hero_layout.setContentsMargins(16, 12, 16, 12)
        hero_layout.setSpacing(12)

        hero_copy = QVBoxLayout()
        hero_copy.setSpacing(5)
        eyebrow = QLabel("TWITCH CHAT RECORDER")
        eyebrow.setObjectName("DashboardEyebrow")
        hero_title = QLabel("Управление эфиром")
        hero_title.setObjectName("DashboardHeroTitle")
        hero_description = QLabel("Запускай бота, следи за подключением и проверяй записи.")
        hero_description.setObjectName("DashboardHeroDescription")
        hero_description.setWordWrap(True)
        hero_copy.addWidget(eyebrow)
        hero_copy.addWidget(hero_title)
        hero_copy.addWidget(hero_description)
        hero_layout.addLayout(hero_copy, 1)

        status_box = QVBoxLayout()
        status_box.setSpacing(5)
        status_caption = QLabel("ТЕКУЩИЙ СТАТУС")
        status_caption.setObjectName("DashboardStatusCaption")
        self.status_value = QLabel("● Остановлен")
        self.status_value.setObjectName("DashboardStatus")
        self.status_value.setProperty("state", "stopped")
        status_box.addWidget(status_caption, 0, Qt.AlignmentFlag.AlignRight)
        status_box.addWidget(self.status_value, 0, Qt.AlignmentFlag.AlignRight)
        hero_layout.addLayout(status_box)
        page.addWidget(self.hero)

        section = QLabel("Обзор")
        section.setObjectName("DashboardSection")
        page.addWidget(section)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.cards = {}
        self._dashboard_cards = []
        definitions = [
            ("uptime", "Время работы", "—", "С момента запуска бота"),
            ("viewers", "Зрители на канале", "—", "Текущий статус Twitch-эфира"),
            ("files", "Файлы записей", "0", "Найдено в папке записей"),
            ("account", "Канал", "Не указан", "Аккаунт владельца"),
        ]
        for index, (key, title, value, hint) in enumerate(definitions):
            card, layout = make_card(title)
            card.setProperty("dashboardCard", True)
            card.setMinimumSize(220, 112)
            value_label = QLabel(value)
            value_label.setMinimumHeight(30)
            value_label.setObjectName("DashboardValue")
            value_label.setWordWrap(True)
            hint_label = muted_label(hint)
            hint_label.setMinimumHeight(20)
            hint_label.setObjectName("DashboardHint")
            layout.addWidget(value_label)
            layout.addWidget(hint_label)
            layout.addStretch(1)
            self.cards[key] = value_label
            self._dashboard_cards.append(card)
            grid.addWidget(card, 0, index)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        self._overview_grid = grid
        page.addLayout(grid)

        lower = QHBoxLayout()
        self.lower_layout = lower
        lower.setSpacing(8)

        quick_card, quick_layout = make_card("Быстрые действия")
        quick_card.setMinimumSize(360, 190)
        self.auth_status = muted_label("Авторизация: проверяем…")
        self.auth_status.setObjectName("DashboardAuth")
        quick_layout.addWidget(self.auth_status)
        actions = QGridLayout()
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        self.start_button = QPushButton("▶  Запустить бота")
        self.start_button.setProperty("kind", "primary")
        self.start_button.clicked.connect(lambda: self.window._on_start())
        self.stop_button = QPushButton("■  Остановить")
        self.stop_button.setProperty("kind", "danger")
        self.stop_button.clicked.connect(self.window._on_stop)
        self.open_logs_button = QPushButton("Открыть журнал")
        self.open_logs_button.clicked.connect(self.window.show_log)
        self.open_records_button = QPushButton("Открыть записи")
        self.open_records_button.clicked.connect(self.window.show_recordings)
        actions.addWidget(self.start_button, 0, 0)
        actions.addWidget(self.stop_button, 0, 1)
        actions.addWidget(self.open_logs_button, 1, 0)
        actions.addWidget(self.open_records_button, 1, 1)
        quick_layout.addLayout(actions)
        lower.addWidget(quick_card, 3)

        recent_card, recent_layout = make_card("Последние события")
        recent_card.setMinimumSize(300, 190)
        self.recent = QLabel("Пока нет сообщений")
        self.recent.setObjectName("DashboardRecent")
        self.recent.setWordWrap(True)
        recent_layout.addWidget(self.recent)
        lower.addWidget(recent_card, 2)
        self._lower_layout = lower
        page.addLayout(lower)
        page.addStretch(1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Reflow only when crossing a breakpoint; avoid rebuilding layouts on
        # every pixel while the user drags the window edge.
        compact = self.width() < 900
        if compact != getattr(self, "_compact_overview", None):
            self._compact_overview = compact
            columns = 2 if compact else 4
            for index, card in enumerate(self._dashboard_cards):
                self._overview_grid.removeWidget(card)
                self._overview_grid.addWidget(card, index // columns, index % columns)
            for column in range(4):
                self._overview_grid.setColumnStretch(column, 1 if column < columns else 0)

        narrow = self.width() < 720
        direction = (
            QBoxLayout.Direction.TopToBottom if narrow
            else QBoxLayout.Direction.LeftToRight
        )
        if self._lower_layout.direction() != direction:
            self._lower_layout.setDirection(direction)

    def set_tokens(self, tokens: dict) -> None:
        self._tokens = tokens

    @staticmethod
    def _compact_event(message: str) -> str:
        """Keep only the event headline; detailed diagnostics stay in the log."""
        message = str(message).strip()
        message = TIME_PREFIX_RE.sub("", message, count=1)
        message = message.splitlines()[0].strip() if message else ""
        known = (
            (r"^Файл \.env не найден", "Файл .env не найден"),
            (r"^Подключение к Twitch успешно установлено", "Подключение к Twitch установлено"),
            (r"^Настройки сохранены", "Настройки сохранены"),
            (r"^Запись начата:", "Запись чата запущена"),
            (r"^Запись остановлена", "Запись чата остановлена"),
        )
        for pattern, headline in known:
            if re.search(pattern, message, re.IGNORECASE):
                return headline
        message = re.split(r"(?<=[.!?])\s+", message, maxsplit=1)[0].strip()
        return message.rstrip(" .")[:84].rstrip()

    def update_data(self, *, state: str, uptime: str, recording_count: int,
                    files_count: int, setup_ready: bool, account: str,
                    auth_text: str, viewer_text: str, recent: list,
                    runtime_status: str | None = None) -> None:
        labels = {"running": "● Запущен", "stopping": "● Останавливается…",
                  "stopped": "● Остановлен"}
        runtime_labels = {
            "starting": "● Запуск Rust-ядра…",
            "connecting": "● Подключение к Twitch…",
            "connected": "● Twitch подключён",
            "reconnecting": "● Переподключение к Twitch…",
        }
        self.status_value.setText(runtime_labels.get(runtime_status, labels.get(state, state)))
        self.status_value.setProperty(
            "state", "running" if runtime_status in (None, "connected")
            else "waiting" if runtime_status in runtime_labels else state
        )
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        self.cards["uptime"].setText(uptime)
        self.cards["viewers"].setText(viewer_text)
        self.cards["files"].setText(str(files_count))
        self.cards["account"].setText(account)
        self.auth_status.setText("Авторизация: " + auth_text)
        self.start_button.setEnabled(state == "stopped" and setup_ready)
        self.stop_button.setEnabled(state == "running")
        recent_lines = []
        for _level, message in reversed(recent):
            headline = self._compact_event(message)
            if headline:
                recent_lines.append(headline)
        self.recent.setText("\n".join(recent_lines) if recent_lines else "Пока нет сообщений")
