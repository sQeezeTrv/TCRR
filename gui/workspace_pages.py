"""Local archive search, participant analytics, reports, and integrity checks."""
from __future__ import annotations

import hashlib
import heapq
import re
from datetime import datetime
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, Signal, QObject, QRunnable, QThreadPool
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QPalette
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QPlainTextEdit, QFrame, QAbstractItemView, QSpinBox
)


CHAT_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\] ([^:]+?): ?(.*)$")


@dataclass
class Message:
    stamp: datetime
    user: str
    text: str


def iter_messages(path: Path):
    """Stream parsed messages without loading an entire recording into memory."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = CHAT_RE.match(line.rstrip("\r\n"))
                if not match:
                    continue
                try:
                    stamp = datetime.strptime(match.group(1) + " " + match.group(2), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                yield Message(stamp, match.group(3).strip(), match.group(4))
    except OSError:
        return


def read_messages(path: Path, limit: int | None = None) -> list[Message]:
    messages = []
    for message in iter_messages(path):
        messages.append(message)
        if limit and len(messages) >= limit:
            break
    return messages


def archive_files(directory: Path) -> list[Path]:
    try:
        return sorted((p for p in directory.glob("*.txt") if p.is_file()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def human_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} Б"
        value /= 1024
    return f"{value:.1f} ТБ"


def card(title: str, value: str = "—", hint: str = "") -> tuple[QFrame, QLabel, QLabel]:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 12, 15, 12)
    layout.setSpacing(5)
    caption = QLabel(title.upper())
    caption.setStyleSheet("font-size: 8pt; font-weight: 700; letter-spacing: 1px; color: palette(mid);")
    number = QLabel(value)
    number.setStyleSheet("font-size: 20pt; font-weight: 750;")
    detail = QLabel(hint)
    detail.setWordWrap(True)
    detail.setStyleSheet("color: palette(mid);")
    layout.addWidget(caption)
    layout.addWidget(number)
    layout.addWidget(detail)
    return frame, number, detail


class Page(QWidget):
    def __init__(self, title: str, description: str, parent=None):
        super().__init__(parent)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(22, 20, 22, 18)
        self.root.setSpacing(14)
        header = QVBoxLayout()
        eyebrow = QLabel("TWITCH CHAT RECORDER  /  WORKSPACE")
        eyebrow.setStyleSheet("color: palette(highlight); font-size: 8pt; font-weight: 750; letter-spacing: 2px;")
        heading = QLabel(title)
        heading.setObjectName("DashboardTitle")
        sub = QLabel(description)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: palette(mid);")
        header.addWidget(eyebrow)
        header.addWidget(heading)
        header.addWidget(sub)
        self.root.addLayout(header)

    def refresh(self):
        pass


class TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class TaskRunner(QRunnable):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.signals = TaskSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.callback())
        except Exception as exc:
            self.signals.failed.emit(str(exc))


def scan_participants(directory: Path) -> dict[str, dict]:
    """Aggregate participant activity across every readable chat archive."""
    profiles: dict[str, dict] = {}
    for path in archive_files(directory):
        for message in iter_messages(path):
            key = message.user.casefold()
            profile = profiles.get(key)
            if profile is None:
                profile = {"user": message.user, "messages": 0, "streams": set(),
                           "first": message.stamp, "last": message.stamp}
                profiles[key] = profile
            profile["messages"] += 1
            profile["streams"].add(path.name)
            if message.stamp < profile["first"]:
                profile["first"] = message.stamp
            if message.stamp > profile["last"]:
                profile["last"] = message.stamp
    return profiles


class ParticipantsPage(Page):
    """Offline participant profiles aggregated across the local archive."""
    def __init__(self, owner):
        super().__init__("Участники архива", "История активности каждого автора во всех сохранённых стримах.")
        self.owner = owner
        self.profiles: dict[str, dict] = {}
        self._selected_user = None
        self._scan_generation = 0
        self._messages_generation = 0
        bar = QHBoxLayout()
        self.filter = QLineEdit(placeholderText="Найти участника…")
        self.filter.setClearButtonEnabled(True)
        self.refresh_btn = QPushButton("Пересканировать архив")
        self.refresh_btn.setProperty("kind", "primary")
        bar.addWidget(self.filter, 1)
        bar.addWidget(self.refresh_btn)
        self.root.addLayout(bar)
        self.status = QLabel("Статистика строится локально по сохранённым чатам.")
        self.status.setStyleSheet("color: palette(mid);")
        self.root.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Участник", "Сообщения", "Стримы", "Первое появление", "Последнее появление"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.root.addWidget(self.table, 3)
        self.detail_title = QLabel("Сообщения участника")
        self.root.addWidget(self.detail_title)
        self.messages = QTableWidget(0, 3)
        self.messages.setHorizontalHeaderLabels(["Время", "Сообщение", "Запись"])
        self.messages.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.messages.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.messages.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.messages.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.messages.cellDoubleClicked.connect(self.open_message)
        self.root.addWidget(self.messages, 2)
        self.filter.textChanged.connect(self.render_profiles)
        self.refresh_btn.clicked.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.select_profile)
        self.refresh()

    def refresh(self):
        self._scan_generation += 1
        self._messages_generation += 1
        generation = self._scan_generation
        self._selected_user = None
        self.messages.setRowCount(0)
        self.refresh_btn.setEnabled(False)
        self.status.setText("Сканирование архива…")
        directory = self.owner._recordings_dir()
        self._scan_task = TaskRunner(lambda: scan_participants(directory))
        self._scan_task.signals.finished.connect(lambda result, g=generation: self._scan_done(g, result))
        self._scan_task.signals.failed.connect(lambda error, g=generation: self._scan_failed(g, error))
        QThreadPool.globalInstance().start(self._scan_task)

    def _scan_done(self, generation, profiles):
        if generation != self._scan_generation:
            return
        self.profiles = profiles
        self._scan_task = None
        self.refresh_btn.setEnabled(True)
        total_messages = sum(item["messages"] for item in profiles.values())
        self.status.setText(
            f"Участников: {len(profiles):,} · сообщений: {total_messages:,} · данные не покидают компьютер."
            .replace(",", " ")
        )
        self.render_profiles()

    def _scan_failed(self, generation, error):
        if generation != self._scan_generation:
            return
        self._scan_task = None
        self.refresh_btn.setEnabled(True)
        self.status.setText(f"Не удалось просканировать архив: {error}")

    def render_profiles(self, *_):
        needle = self.filter.text().strip().casefold()
        rows = [item for item in self.profiles.values() if needle in item["user"].casefold()]
        rows.sort(key=lambda item: (-item["messages"], item["user"].casefold()))
        self.table.setRowCount(0)
        for profile in rows[:5000]:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (profile["user"], str(profile["messages"]), str(len(profile["streams"])),
                      profile["first"].strftime("%Y-%m-%d %H:%M:%S"),
                      profile["last"].strftime("%Y-%m-%d %H:%M:%S"))
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        if len(rows) > 5000:
            self.status.setText(self.status.text() + " · показаны первые 5000 совпадений")

    def select_profile(self):
        selected = self.table.selectedItems()
        if not selected:
            self._messages_generation += 1
            self._selected_user = None
            return
        user = selected[0].text()
        if user == self._selected_user:
            return
        self._selected_user = user
        self._messages_generation += 1
        generation = self._messages_generation
        self.detail_title.setText(f"Последние сообщения: {user}")
        self.messages.setRowCount(0)
        self.status.setText(f"Загружаю сообщения участника {user}…")
        directory = self.owner._recordings_dir()

        def load_recent():
            paths = archive_files(directory)
            matches = (
                (message.stamp, message.text, path.name, str(path))
                for path in paths
                for message in iter_messages(path)
                if message.user.casefold() == user.casefold()
            )
            return user, heapq.nlargest(500, matches, key=lambda item: item[0])

        self._messages_task = TaskRunner(load_recent)
        self._messages_task.signals.finished.connect(lambda result, g=generation: self._messages_done(g, result))
        self._messages_task.signals.failed.connect(lambda error, g=generation: self._messages_failed(g, error))
        QThreadPool.globalInstance().start(self._messages_task)

    def _messages_done(self, generation, result):
        if generation != self._messages_generation:
            return
        user, rows = result
        self._messages_task = None
        if user != self._selected_user:
            return
        self.messages.setRowCount(0)
        for stamp, message, filename, path in sorted(rows, key=lambda item: item[0]):
            row = self.messages.rowCount()
            self.messages.insertRow(row)
            for column, value in enumerate((stamp.strftime("%Y-%m-%d %H:%M:%S"), message, filename)):
                item = QTableWidgetItem(value)
                if column == 2:
                    item.setData(Qt.ItemDataRole.UserRole, path)
                self.messages.setItem(row, column, item)
        self.status.setText(f"Показаны последние {len(rows)} сообщений участника {user}.")

    def _messages_failed(self, generation, error):
        if generation != self._messages_generation:
            return
        self._messages_task = None
        self.status.setText(f"Не удалось загрузить сообщения: {error}")

    def open_message(self, row, _column):
        item = self.messages.item(row, 2)
        if item:
            self.owner.open_workspace_recording(Path(item.data(Qt.ItemDataRole.UserRole)))


class SearchPage(Page):
    def __init__(self, owner):
        super().__init__("Поиск по архиву", "Найди сообщение, автора или фразу сразу во всех сохранённых чатах.")
        self.owner = owner
        bar = QHBoxLayout()
        self.query = QLineEdit(placeholderText="Например: gg, спасибо, username…")
        self.query.setClearButtonEnabled(True)
        self.scope = QComboBox()
        self.scope.addItems(["Сообщения и авторы", "Только сообщения", "Только авторы"])
        self.limit = QSpinBox()
        self.limit.setRange(100, 10000)
        self.limit.setValue(2000)
        self.limit.setSuffix(" результатов")
        self.search_btn = QPushButton("Найти")
        self.search_btn.setProperty("kind", "primary")
        bar.addWidget(self.query, 1)
        bar.addWidget(self.scope)
        bar.addWidget(self.limit)
        bar.addWidget(self.search_btn)
        self.root.addLayout(bar)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Время", "Автор", "Сообщение", "Запись"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.open_result)
        self.root.addWidget(self.table, 1)
        self.status = QLabel("Поиск выполняется локально по файлам записей. Ничего не отправляется в сеть.")
        self.status.setStyleSheet("color: palette(mid);")
        self.root.addWidget(self.status)
        self.search_btn.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        self._search_generation = 0

    def search(self):
        needle = self.query.text().strip().casefold()
        if not needle:
            self.status.setText("Введи текст для поиска.")
            return
        self._search_generation += 1
        generation = self._search_generation
        self.search_btn.setEnabled(False)
        self.status.setText("Идёт поиск по архиву…")
        self.table.setRowCount(0)
        scope = self.scope.currentIndex()
        limit = self.limit.value()
        directory = self.owner._recordings_dir()

        def scan():
            found = []
            scanned = 0
            for path in archive_files(directory):
                scanned += 1
                for message in iter_messages(path):
                    user_hit = needle in message.user.casefold()
                    text_hit = needle in message.text.casefold()
                    if (scope == 0 and (user_hit or text_hit)) or (scope == 1 and text_hit) or (scope == 2 and user_hit):
                        found.append((message, path))
                        if len(found) >= limit:
                            break
                if len(found) >= limit:
                    break
            return found, scanned

        self._task = TaskRunner(scan)
        self._task.signals.finished.connect(lambda result, g=generation: self._search_done(g, result))
        self._task.signals.failed.connect(lambda error, g=generation: self._search_failed(g, error))
        QThreadPool.globalInstance().start(self._task)

    def _search_done(self, generation, result):
        if generation != self._search_generation:
            return
        found, scanned = result
        for message, path in found:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [message.stamp.strftime("%Y-%m-%d %H:%M:%S"), message.user, message.text, path.name]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 3:
                    item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.table.setItem(row, col, item)
        self.status.setText(f"Найдено: {len(found):,} · просмотрено файлов: {scanned:,}".replace(",", " "))
        self.search_btn.setEnabled(True)
        self._task = None

    def _search_failed(self, generation, error):
        if generation != self._search_generation:
            return
        self.status.setText(f"Ошибка поиска: {error}")
        self.search_btn.setEnabled(True)
        self._task = None

    def open_result(self, row, _column):
        item = self.table.item(row, 3)
        if item:
            self.owner.open_workspace_recording(Path(item.data(Qt.ItemDataRole.UserRole)))


class BarChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.values: list[tuple[str, int]] = []
        self.setMinimumHeight(170)

    def set_values(self, values):
        self.values = list(values)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(12, 12, -12, -28)
        if not self.values:
            painter.setPen(self.palette().color(QPalette.ColorRole.Mid))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Пока нет данных для графика")
            return
        maximum = max(1, max(v for _, v in self.values))
        gap = 5
        width = max(3, (rect.width() - gap * (len(self.values) - 1)) / len(self.values))
        for index, (label, value) in enumerate(self.values):
            height = max(2, (rect.height() - 24) * value / maximum)
            x = rect.left() + index * (width + gap)
            y = rect.bottom() - height
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().color(QPalette.ColorRole.Highlight))
            painter.drawRoundedRect(QRectF(x, y, width, height), 4, 4)
            painter.setPen(self.palette().color(self.palette().ColorRole.Mid))
            painter.drawText(QRectF(x - 4, rect.bottom() + 4, width + 8, 18),
                             Qt.AlignmentFlag.AlignHCenter, label)
        painter.end()


class ReportsPage(Page):
    def __init__(self, owner):
        super().__init__("Отчёты", "Сводка по отдельному стриму: объём чата, активные участники и ритм общения.")
        self.owner = owner
        self._analysis_generation = 0
        row = QHBoxLayout()
        self.file = QComboBox()
        self.refresh_btn = QPushButton("Обновить")
        self.refresh_btn.setProperty("kind", "primary")
        row.addWidget(QLabel("Запись"))
        row.addWidget(self.file, 1)
        row.addWidget(self.refresh_btn)
        self.root.addLayout(row)
        metrics = QGridLayout()
        self.metric_widgets = []
        for i, title in enumerate(("Сообщения", "Участники", "Период", "Средний темп")):
            frame, value, hint = card(title)
            metrics.addWidget(frame, 0, i)
            self.metric_widgets.append((value, hint))
        self.root.addLayout(metrics)
        self.chart = BarChart()
        chart_frame = QFrame()
        chart_frame.setObjectName("Card")
        chart_layout = QVBoxLayout(chart_frame)
        chart_layout.addWidget(QLabel("АКТИВНОСТЬ ПО ЧАСАМ"))
        chart_layout.addWidget(self.chart)
        self.root.addWidget(chart_frame, 1)
        self.top = QTableWidget(0, 2)
        self.top.setHorizontalHeaderLabels(["Участник", "Сообщения"])
        self.top.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.top.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.root.addWidget(self.top, 1)
        self.refresh_btn.clicked.connect(self.refresh)
        self.file.currentIndexChanged.connect(lambda *_: self.refresh())
        self.refresh()

    def refresh(self):
        current = self.file.currentData()
        self.file.blockSignals(True)
        self.file.clear()
        for path in archive_files(self.owner._recordings_dir()):
            self.file.addItem(path.name, str(path))
        index = self.file.findData(current) if current else 0
        self.file.setCurrentIndex(max(0, index))
        self.file.blockSignals(False)
        self.analyze()

    def analyze(self):
        path = Path(self.file.currentData()) if self.file.currentData() else None
        self._analysis_generation += 1
        generation = self._analysis_generation
        if path is None or not path.is_file():
            self.refresh_btn.setEnabled(True)
            self._render_analysis({"count": 0})
            return

        self.refresh_btn.setEnabled(False)
        for value, hint in self.metric_widgets:
            value.setText("…")
            hint.setText("Считаю в фоне")

        def calculate():
            count = 0
            users = Counter()
            hours = Counter()
            first = last = None
            for message in iter_messages(path):
                count += 1
                users[message.user] += 1
                hours[message.stamp.strftime("%H")] += 1
                if first is None:
                    first = message.stamp
                last = message.stamp
            return {"count": count, "users": users, "hours": hours,
                    "first": first, "last": last, "path": path}

        self._analysis_task = TaskRunner(calculate)
        self._analysis_task.signals.finished.connect(
            lambda result, g=generation: self._analysis_done(g, result)
        )
        self._analysis_task.signals.failed.connect(
            lambda error, g=generation: self._analysis_failed(g, error)
        )
        QThreadPool.globalInstance().start(self._analysis_task)

    def _analysis_done(self, generation, result):
        if generation != self._analysis_generation:
            return
        self._analysis_task = None
        self.refresh_btn.setEnabled(True)
        self._render_analysis(result)

    def _analysis_failed(self, generation, error):
        if generation != self._analysis_generation:
            return
        self._analysis_task = None
        self.refresh_btn.setEnabled(True)
        for value, hint in self.metric_widgets:
            value.setText("—")
            hint.setText("Не удалось прочитать запись")
        self.chart.set_values([])
        self.top.setRowCount(0)

    def _render_analysis(self, result):
        count = result.get("count", 0)
        users = result.get("users", Counter())
        hours = result.get("hours", Counter())
        if count:
            first, last = result["first"], result["last"]
            path = result["path"]
            duration = max(1, int((last - first).total_seconds()))
            minutes = duration / 60
            period = f"{minutes:.0f} мин"
            rate = f"{count / max(1, duration / 60):.1f} / мин"
            self.metric_widgets[0][0].setText(f"{count:,}".replace(",", " "))
            self.metric_widgets[1][0].setText(str(len(users)))
            self.metric_widgets[2][0].setText(period)
            self.metric_widgets[3][0].setText(rate)
            self.metric_widgets[0][1].setText(path.name)
            self.metric_widgets[1][1].setText("Уникальных авторов")
            self.metric_widgets[2][1].setText(first.strftime("%H:%M") + " — " + last.strftime("%H:%M"))
            self.metric_widgets[3][1].setText("Сообщений в минуту")
        else:
            for value, hint in self.metric_widgets:
                value.setText("—")
                hint.setText("Нет данных")
        self.chart.set_values([(f"{h}:00", hours.get(h, 0)) for h in [f"{i:02d}" for i in range(24)]])
        self.top.setRowCount(0)
        for user, count in users.most_common(12):
            row = self.top.rowCount()
            self.top.insertRow(row)
            self.top.setItem(row, 0, QTableWidgetItem(user))
            self.top.setItem(row, 1, QTableWidgetItem(str(count)))


class ArchivePage(Page):
    def __init__(self, owner):
        super().__init__("Архив и здоровье данных", "Контроль размера, целостности и состояния локальных записей.")
        self.owner = owner
        row = QHBoxLayout()
        self.folder = QLabel("Папка записей")
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.check_btn = QPushButton("Проверить целостность")
        self.check_btn.setProperty("kind", "primary")
        self.open_btn = QPushButton("Открыть папку")
        row.addWidget(self.folder, 1)
        row.addWidget(self.open_btn)
        row.addWidget(self.check_btn)
        self.root.addLayout(row)
        grid = QGridLayout()
        self.metrics = []
        for i, title in enumerate(("Файлы", "Общий размер", "Сообщения", "Пустые файлы")):
            frame, value, hint = card(title)
            grid.addWidget(frame, 0, i)
            self.metrics.append((value, hint))
        self.root.addLayout(grid)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("Результаты проверки появятся здесь.")
        self.root.addWidget(self.result, 1)
        self.check_btn.clicked.connect(self.check)
        self.open_btn.clicked.connect(self.open_folder)
        self.refresh()

    def refresh(self):
        directory = self.owner._recordings_dir()
        self.folder.setText(str(directory))
        files = archive_files(directory)
        total = 0
        empty = 0
        messages = 0
        for path in files:
            try:
                size = path.stat().st_size
                total += size
                empty += size == 0

            except OSError:
                continue
        values = (str(len(files)), human_size(total), "—", str(empty))
        hints = ("Текстовых записей", "На диске", "Посчитается при проверке", "Требуют внимания" if empty else "Нет пустых файлов")
        for (value, hint), v, h in zip(self.metrics, values, hints):
            value.setText(v)
            hint.setText(h)

    def open_folder(self):
        directory = self.owner._recordings_dir()
        directory.mkdir(parents=True, exist_ok=True)
        from .helpers import open_path
        open_path(directory)

    def check(self):
        files = archive_files(self.owner._recordings_dir())
        self.check_btn.setEnabled(False)
        self.result.setPlainText(f"Проверка {len(files)} файлов в фоновом режиме…")

        def inspect():
            lines = []
            issues = 0
            messages_total = 0
            for path in files:
                try:
                    digest = hashlib.sha256()
                    with path.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    parsed = sum(1 for _ in iter_messages(path))
                    messages_total += parsed
                    size = path.stat().st_size
                    if not size or not parsed:
                        issues += 1
                        lines.append(f"⚠ {path.name}: размер {size} Б, распознано сообщений: {parsed}")
                    else:
                        lines.append(f"✓ {path.name}: SHA256 {digest.hexdigest()[:16]}… · {parsed} сообщений")
                except OSError as exc:
                    issues += 1
                    lines.append(f"✕ {path.name}: {exc}")
            return lines, issues, messages_total

        self._check_task = TaskRunner(inspect)
        self._check_task.signals.finished.connect(self._check_done)
        self._check_task.signals.failed.connect(self._check_failed)
        QThreadPool.globalInstance().start(self._check_task)

    def _check_done(self, result):
        lines, issues, messages_total = result
        self.result.setPlainText("\n".join(lines) + f"\n\nГотово. Сообщений: {messages_total:,}. Проблемных файлов: {issues}. Файлы не изменялись.".replace(",", " "))
        self.metrics[2][0].setText(f"{messages_total:,}".replace(",", " "))
        self.metrics[2][1].setText("Распознанных сообщений")
        self.check_btn.setEnabled(True)
        self._check_task = None

    def _check_failed(self, error):
        self.result.setPlainText(f"Проверка не завершена: {error}")
        self.check_btn.setEnabled(True)
        self._check_task = None


class WorkspacePages:
    """Owns the standalone archive and analysis pages."""
    def __init__(self, owner):
        self.pages = {
            "participants": ParticipantsPage(owner),
            "search": SearchPage(owner),
            "reports": ReportsPage(owner),
            "archive": ArchivePage(owner),
        }

    def refresh(self, key: str):
        page = self.pages.get(key)
        if page is not None:
            page.refresh()
