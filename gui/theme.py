from ._common import *

# ==========================================
# ПЕРЕКЛЮЧАТЕЛЬ ТЕМЫ
# ==========================================

class ThemeSwitch(QCheckBox):
    """Компактный переключатель с плавным движением бегунка и сменой цвета."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._progress = 1.0 if self.isChecked() else 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(300)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._set_progress)
        self.toggled.connect(self._animate_to_state)

    def sizeHint(self) -> QSize:
        return QSize(48 + self.fontMetrics().horizontalAdvance(self.text()) + 8, 26)

    def _set_progress(self, value) -> None:
        self._progress = float(value)
        self.update()

    def _animate_to_state(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def setCheckedAnimated(self, checked: bool) -> None:
        """Меняет состояние без сигнала toggled, но с визуальной анимацией."""
        self.blockSignals(True)
        super().setChecked(checked)
        self.blockSignals(False)
        self._animate_to_state(checked)

    @staticmethod
    def _mix_color(first: QColor, second: QColor, amount: float) -> QColor:
        a = first.getRgbF()
        b = second.getRgbF()
        return QColor.fromRgbF(*(a[i] + (b[i] - a[i]) * amount for i in range(4)))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        track = QRectF(0, 3, 38, 20)
        off_color = self.palette().color(QPalette.ColorRole.Mid)
        on_color = self.palette().color(QPalette.ColorRole.Highlight)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._mix_color(off_color, on_color, self._progress))
        painter.drawRoundedRect(track, 10, 10)

        thumb_x = 2.0 + 18.0 * self._progress
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(thumb_x, 5, 16, 16))

        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(
            QRectF(48, 0, max(0, self.width() - 48), 26),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.text(),
        )
        painter.end()


# ==========================================
# ТЕМЫ
# ==========================================

THEMES = {
    "light": dict(
        bg="#f3f6fb", surface="#ffffff", surface_alt="#eaf0f8", border="#d5deeb",
        border_strong="#b8c7dc", text="#172338", muted="#58677d", accent="#2563eb",
        accent_hover="#1d4ed8", accent_text="#ffffff", accent_soft="#dbeafe",
        danger="#d92d20", danger_soft="#fee4e2", success="#087f5b", success_soft="#d8f5e7",
        warning="#a65b00", warning_soft="#fff0cc", link="#1d4ed8", selection="#93c5fd",
        log_bg="#fbfbfc",
    ),
    "dark": dict(
        bg="#0e1014", surface="#16191f", surface_alt="#1d2129", border="#2a2f38",
        border_strong="#3a404b", text="#e4e7ec", muted="#98a2b3", accent="#9f7aea",
        accent_hover="#b794f4", accent_text="#0e1014", accent_soft="#2a2140",
        danger="#f97066", danger_soft="#3b1a1a", success="#47cd89", success_soft="#163626",
        warning="#fdb022", warning_soft="#3a2c10", link="#c4a7ff", selection="#4c3a7a",
        log_bg="#111318",
    ),
}

QSS = Template("""
QWidget { color: $text; font-family: "$font_family"; font-size: $font_size pt; }
QMainWindow { background: $bg; }
#Header { background: $surface; border-bottom: 1px solid $border; }
#AppTitle { font-size: 13pt; font-weight: 600; }
#DashboardTitle { font-size: 20pt; font-weight: 700; }
#DashboardSection { font-size: 12pt; font-weight: 650; padding-left: 2px; }
#DashboardHero {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $surface, stop:0.58 $surface_alt, stop:1 $accent_soft);
    border: 1px solid $border_strong; border-radius: 16px;
}
#DashboardEyebrow { color: $accent; font-size: 8pt; font-weight: 750; letter-spacing: 2px; }
#DashboardHeroTitle { font-size: 19pt; font-weight: 700; }
#DashboardHeroDescription { color: $muted; font-size: 10pt; }
#DashboardStatusCaption { color: $muted; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
#DashboardStatus { font-size: 12pt; font-weight: 700; padding: 7px 12px; border-radius: 9px; }
#DashboardStatus[state="running"] { color: $success; background: $success_soft; }
#DashboardStatus[state="stopping"], #DashboardStatus[state="waiting"] { color: $warning; background: $warning_soft; }
#DashboardStatus[state="stopped"] { color: $muted; background: $surface; }
#DashboardHint { font-size: 9pt; }
#SettingsPageTitle { font-size: 16pt; font-weight: 650; }
QLabel#DashboardValue { font-size: 16pt; font-weight: 650; padding-top: 4px; }
QLabel#DashboardRecent { color: $muted; }
QLabel[muted="true"] { color: $muted; }
QFrame#Card { background: $surface; border: 1px solid $border; border-radius: 13px; }
QFrame#Card:hover { border-color: $border_strong; background: $surface_alt; }
QLabel#CardTitle { font-weight: 600; font-size: 10.5pt; }

QLineEdit, QSpinBox, QComboBox {
    background: $surface_alt; border: 1px solid $border; border-radius: 6px;
    padding: 5px 8px; selection-background-color: $selection;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid $accent; }
QLineEdit:disabled, QSpinBox:disabled { color: $muted; }
QLineEdit[invalid="true"] { border: 1px solid $danger; }
QSpinBox { padding-right: 24px; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border; width: 22px; border: none; background: transparent;
}
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 6px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 6px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $border; }
QSpinBox::up-arrow { image: url("$arrow_up"); width: 10px; height: 10px; }
QSpinBox::down-arrow { image: url("$arrow_down"); width: 10px; height: 10px; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }
QComboBox::down-arrow { image: url("$arrow_down"); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: $surface; border: 1px solid $border; outline: 0;
    selection-background-color: $accent_soft; selection-color: $text;
}

QPushButton, QToolButton {
    background: $surface_alt; border: 1px solid $border; border-radius: 8px; padding: 7px 13px;
}
QPushButton:hover, QToolButton:hover { border-color: $accent; background: $accent_soft; }
QPushButton:pressed, QToolButton:pressed { background: $surface_alt; }
QPushButton:disabled, QToolButton:disabled { color: $muted; background: $surface_alt; border-color: $border; }
QPushButton[kind="primary"] { background: $accent; color: $accent_text; border-color: $accent; font-weight: 600; }
QPushButton[kind="primary"]:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton[kind="danger"] { background: transparent; color: $danger; border-color: $danger; }
QPushButton[kind="danger"]:hover { background: $danger_soft; }
QPushButton[kind="primary"]:disabled, QPushButton[kind="danger"]:disabled {
    background: $surface_alt; color: $muted; border-color: $border;
}
QPushButton[dirty="true"] { border-color: $accent; color: $accent; font-weight: 600; }

QLabel[pill="true"] { border-radius: 11px; padding: 3px 10px; font-weight: 600; }
QLabel[state="running"] { background: $success_soft; color: $success; }
QLabel[state="stopping"], QLabel[state="waiting"] { background: $warning_soft; color: $warning; }
QLabel[state="stopped"] { background: $surface_alt; color: $muted; }
QLabel[state="rec"] { background: $danger_soft; color: $danger; }

QTabWidget::pane { border: 1px solid $border; border-radius: 10px; background: $surface; top: -1px; }
QTabBar::base { border: none; }
QTabBar::tab {
    background: transparent; color: $muted; border: 1px solid transparent;
    border-radius: 8px; padding: 8px 15px; margin: 2px 3px;
}
QTabBar::tab:selected {
    color: $accent; background: $accent_soft; border-color: transparent;
    border-bottom: 2px solid $accent; font-weight: 600;
}
QTabBar::tab:hover:!selected { color: $text; background: $surface_alt; }

/* Внутренняя навигация аналитики */
QFrame#StatsHero {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $surface, stop:0.62 $surface_alt, stop:1 $accent_soft);
    border: 1px solid $border_strong; border-radius: 15px;
}
QLabel#StatsEyebrow { color: $accent; font-size: 8pt; font-weight: 750; letter-spacing: 2px; }
QLabel#StatsTitle { font-size: 19pt; font-weight: 700; }
QLabel#StatsSectionTitle { font-size: 11pt; font-weight: 650; }
QFrame#StatsMetric { background: $surface; border: 1px solid $border; border-radius: 12px; }
QFrame#StatsMetric:hover { background: $surface_alt; border-color: $accent; }
QLabel#StatsMetricCaption { color: $muted; font-size: 8pt; font-weight: 700; letter-spacing: 0.6px; }
QLabel#StatsMetricValue { font-size: 21pt; font-weight: 700; }
QFrame#StatsSurface { background: $surface; border: 1px solid $border; border-radius: 13px; }
QTabWidget#StatsTabs::pane, QTabWidget#SettingsTabs::pane {
    border: none; background: transparent; top: 0;
}
QTabWidget#StatsTabs QTabBar::tab, QTabWidget#SettingsTabs QTabBar::tab {
    padding: 8px 16px; margin: 2px 4px; border-radius: 8px;
    border: 1px solid transparent; border-bottom: 2px solid transparent;
    font-weight: 550;
}
QTabWidget#StatsTabs QTabBar::tab:selected, QTabWidget#SettingsTabs QTabBar::tab:selected {
    color: $accent; background: $accent_soft; border-color: transparent;
    border-bottom: 2px solid $accent; font-weight: 650;
}
QTabWidget#StatsTabs QTabBar::tab:hover:!selected, QTabWidget#SettingsTabs QTabBar::tab:hover:!selected {
    color: $text; background: $surface_alt;
}
QTreeWidget#StatsTable { background: $log_bg; border: 1px solid $border; border-radius: 9px; }

QTextBrowser, QTreeWidget {
    background: $log_bg; border: 1px solid $border; border-radius: 8px;
    selection-background-color: $selection; selection-color: $text;
}
QTextBrowser {
    font-family: "Cascadia Mono", "Consolas", "JetBrains Mono", "Menlo", "DejaVu Sans Mono", monospace;
}
QTextBrowser#ChatView {
    font-family: "Segoe UI", "Inter", "Noto Sans", "Helvetica Neue", Arial, sans-serif; font-size: 10.5pt;
}
QPushButton#MenuButton { padding-right: 26px; }
QPushButton::menu-indicator {
    image: url("$arrow_down"); subcontrol-position: center right;
    width: 10px; height: 10px; subcontrol-origin: border; right: 9px;
}
QTreeWidget::item { padding: 4px 2px; }
QHeaderView::section {
    background: $surface_alt; color: $muted; border: none;
    border-bottom: 1px solid $border; padding: 6px 8px;
}

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QScrollArea { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
#NavRail {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $surface, stop:1 $surface_alt);
    border: 1px solid $border; border-radius: 14px;
}
QToolButton#NavButton {
    background: transparent; border: 1px solid transparent; border-radius: 9px;
    padding: 10px 11px; text-align: left; font-weight: 550;
}
QToolButton#NavButton[compact="true"] { text-align: center; padding: 10px 4px; }
QToolButton#NavButton:hover { background: $surface_alt; border-color: $border; }
QToolButton#NavButton:pressed, QToolButton#NavButton:checked {
    background: $accent_soft; border-color: $accent; color: $accent; font-weight: 650;
}
QToolButton#NavButton::menu-indicator { image: none; width: 0; }

QMenuBar { background: $surface; }
QMenuBar::item { padding: 4px 10px; background: transparent; }
QMenuBar::item:selected { background: $surface_alt; border-radius: 4px; }
QMenu { background: $surface; border: 1px solid $border; padding: 4px; }
QMenu::item { padding: 6px 24px 6px 20px; border-radius: 4px; }
QMenu::item:selected { background: $accent_soft; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background: $border; margin: 4px 6px; }
QStatusBar { background: $surface; border-top: 1px solid $border; color: $muted; }
QToolTip { background: $surface; color: $text; border: 1px solid $border; padding: 6px 9px; border-radius: 7px; }

/* Визуальная система: чёткие контуры, более спокойные поверхности и ясная иерархия. */
QFrame#Card[dashboardCard="true"] {
    background: $surface;
    border: 1px solid $border;
    border-top: 2px solid $accent;
    border-radius: 13px;
}
QFrame#Card[dashboardCard="true"]:hover {
    background: $surface_alt;
    border: 1px solid $accent;
    border-top: 2px solid $accent;
}
QFrame#DashboardHero { border-radius: 18px; }
QLabel#DashboardTitle { letter-spacing: -0.4px; }
QLabel#DashboardValue { font-size: 19pt; font-weight: 750; }
QLabel#DashboardHint { color: $muted; }
QLabel#DashboardAuth { padding: 7px 9px; background: $surface_alt; border: 1px solid $border; border-radius: 8px; }
QLabel#DashboardRecent { padding: 8px 10px; background: $log_bg; border: 1px solid $border; border-radius: 9px; }
QPushButton { min-height: 18px; }
QPushButton[kind="primary"] { border-radius: 9px; }
QPushButton[kind="danger"] { border-radius: 9px; }
QToolButton#NavButton { min-height: 20px; }
QTreeWidget::item:selected { background: $accent_soft; color: $text; }
QTreeWidget::item:hover { background: $surface_alt; }
QLineEdit, QSpinBox, QComboBox { min-height: 22px; border-radius: 8px; }
QTabBar::tab { padding: 8px 15px; }
QStatusBar { padding: 3px 8px; }
""")


def arrow_images(color: str) -> dict:
    """QSS не умеет рисовать стрелки сам, поэтому кладём крошечные SVG во временную папку."""
    folder = Path(tempfile.gettempdir()) / "twitch_chat_recorder_qss"
    result = {}
    try:
        folder.mkdir(exist_ok=True)
        for name, points in (("up", "2,7.5 6,3.5 10,7.5"), ("down", "2,4.5 6,8.5 10,4.5")):
            path = folder / f"{name}_{color.lstrip('#')}.svg"
            if not path.exists():
                path.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
                    f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.6" '
                    'stroke-linecap="round" stroke-linejoin="round"/></svg>',
                    encoding="utf-8",
                )
            result[f"arrow_{name}"] = path.as_posix()
    except OSError:
        result = {"arrow_up": "", "arrow_down": ""}
    return result


def make_palette(t: dict) -> QPalette:
    """Палитра для Fusion: по ней рисуются диалоги, галочки и всё, что не покрыто QSS."""
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: t["bg"], QPalette.ColorRole.WindowText: t["text"],
        QPalette.ColorRole.Base: t["surface_alt"], QPalette.ColorRole.AlternateBase: t["surface"],
        QPalette.ColorRole.Text: t["text"], QPalette.ColorRole.Button: t["surface_alt"],
        QPalette.ColorRole.ButtonText: t["text"], QPalette.ColorRole.Highlight: t["accent"],
        QPalette.ColorRole.HighlightedText: t["accent_text"], QPalette.ColorRole.ToolTipBase: t["surface"],
        QPalette.ColorRole.ToolTipText: t["text"], QPalette.ColorRole.PlaceholderText: t["muted"],
        QPalette.ColorRole.Link: t["link"], QPalette.ColorRole.BrightText: t["danger"],
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["muted"]))
    return p


def palette_is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.ColorRole.Window).lightness() < 128


def system_is_dark(fallback: bool) -> bool:
    """Тема ОС: Qt 6.5+ отдаёт её напрямую, на старых версиях - по исходной палитре."""
    hints = QGuiApplication.styleHints()
    getter = getattr(hints, "colorScheme", None)
    if getter is not None:
        scheme = getter()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    return fallback


def repolish(widget: QWidget) -> None:
    """Перечитать QSS после смены динамического свойства (kind/state/invalid...)."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def make_app_icon(rec: bool = False) -> QIcon:
    """Иконка рисуется кодом, чтобы не таскать файлы рядом со скриптом."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#9146ff"))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(13, 15, 38, 25), 6, 6)
    p.drawPolygon(QPolygonF([QPointF(21, 38), QPointF(21, 49), QPointF(32, 38)]))
    p.setBrush(QColor("#9146ff"))
    for x in (23, 32, 41):
        p.drawEllipse(QPointF(x, 27.5), 2.8, 2.8)
    if rec:
        p.setPen(QPen(QColor("#ffffff"), 3))
        p.setBrush(QColor("#ef4444"))
        p.drawEllipse(QPointF(50, 14), 10, 10)
    p.end()
    return QIcon(pm)


