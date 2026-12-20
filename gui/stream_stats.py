"""Локальная статистика эфиров, собранная из периодических снимков Twitch Helix."""
from ._common import *
from .helpers import muted_label
from PySide6.QtGui import QPainterPath, QLinearGradient, QFont


def _duration(seconds):
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ViewerChart(QWidget):
    """Лёгкий график онлайна на QPainter без дополнительных зависимостей."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._samples = []
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_samples(self, samples):
        self._samples = [
            (int(row.get("at", 0)), max(0, int(row.get("viewers", 0))))
            for row in samples if isinstance(row, dict)
        ]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(42, 14, -12, -28)
        if rect.width() < 20 or rect.height() < 20:
            painter.end()
            return
        muted = self.palette().color(QPalette.ColorRole.PlaceholderText)
        accent = self.palette().color(QPalette.ColorRole.Highlight)
        grid = self.palette().color(QPalette.ColorRole.Mid)
        grid.setAlpha(75)
        painter.setFont(QFont(self.font().family(), 8))
        samples = self._samples
        if not samples:
            painter.setPen(muted)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                             "График появится после первых замеров онлайна")
            painter.end()
            return
        limit = max(2, int(rect.width()))
        if len(samples) > limit:
            step = (len(samples) - 1) / (limit - 1)
            samples = [samples[round(i * step)] for i in range(limit)]
        peak = max((value for _, value in samples), default=0)
        upper = max(4, ((peak + 3) // 4) * 4)
        for i in range(5):
            y = rect.bottom() - rect.height() * i / 4
            painter.setPen(QPen(grid, 1, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(muted)
            painter.drawText(QRectF(0, y - 9, 34, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(round(upper * i / 4)))
        path = QPainterPath()
        for i, (_, value) in enumerate(samples):
            x = rect.left() + rect.width() * i / max(1, len(samples) - 1)
            y = rect.bottom() - rect.height() * value / upper
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        fill = QPainterPath(path)
        fill.lineTo(rect.right(), rect.bottom())
        fill.lineTo(rect.left(), rect.bottom())
        fill.closeSubpath()
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint = QColor(accent)
        tint.setAlpha(75)
        gradient.setColorAt(0, tint)
        tint = QColor(accent)
        tint.setAlpha(2)
        gradient.setColorAt(1, tint)
        painter.fillPath(fill, gradient)
        painter.setPen(QPen(accent, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        if samples[0][0]:
            from datetime import datetime
            painter.setPen(muted)
            left = datetime.fromtimestamp(samples[0][0]).strftime("%H:%M")
            right = datetime.fromtimestamp(samples[-1][0]).strftime("%H:%M")
            painter.drawText(QRectF(rect.left(), rect.bottom() + 5, 65, 18),
                             Qt.AlignmentFlag.AlignLeft, left)
            painter.drawText(QRectF(rect.right() - 65, rect.bottom() + 5, 65, 18),
                             Qt.AlignmentFlag.AlignRight, right)
        painter.end()


class StreamStatsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._store = QSettings(ORG_NAME, "stream-stats")
        self._sessions = self._store.value("sessions", [], type=list)
        self._current = None
        self._current_id = ""
        self._last_sample = 0
        self._last_game = ""
        self._game_since = 0
        self._metric_labels = {}
        self.metrics = {}
        self._build()

    def _register_metric(self, key, label):
        self._metric_labels.setdefault(key, []).append(label)
        self.metrics.setdefault(key, label)

    def _set_metric(self, key, value):
        for label in self._metric_labels.get(key, ()):
            label.setText(str(value))

    def _metric_card(self, key, caption):
        card = QFrame()
        card.setObjectName("StatsMetric")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(15, 12, 15, 13)
        layout.setSpacing(5)
        caption_label = QLabel(caption.upper())
        caption_label.setObjectName("StatsMetricCaption")
        value = QLabel("—")
        value.setObjectName("StatsMetricValue")
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(caption_label)
        layout.addWidget(value)
        self._register_metric(key, value)
        return card

    def _chart_card(self, title, chart):
        card = QFrame()
        card.setObjectName("StatsSurface")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        heading = QLabel(title)
        heading.setObjectName("StatsSectionTitle")
        layout.addWidget(heading)
        layout.addWidget(chart, 1)
        return card

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        hero = QFrame()
        hero.setObjectName("StatsHero")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(20, 14, 20, 14)
        hero_layout.setSpacing(4)
        eyebrow = QLabel("STREAM INSIGHTS")
        eyebrow.setObjectName("StatsEyebrow")
        title = QLabel("Статистика эфира")
        title.setObjectName("StatsTitle")
        self.subtitle = muted_label(
            "Локальная аналитика трансляций. Первые показатели появятся после замеров."
        )
        self.subtitle.setWordWrap(True)
        hero_layout.addWidget(eyebrow)
        hero_layout.addWidget(title)
        hero_layout.addWidget(self.subtitle)
        root.addWidget(hero)

        self.sections = QTabWidget()
        self.sections.setObjectName("StatsTabs")
        self.sections.setDocumentMode(True)
        self.sections.tabBar().setDrawBase(False)
        self.sections.setMovable(False)
        root.addWidget(self.sections, 1)

        overview = QWidget()
        layout = QVBoxLayout(overview)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(9)
        for column, (key, caption) in enumerate((
            ("viewers", "Сейчас зрителей"), ("peak", "Пиковый онлайн"),
            ("average", "Средний онлайн"), ("duration", "Длительность эфира"),
        )):
            grid.addWidget(self._metric_card(key, caption), 0, column)
        layout.addLayout(grid)
        self.chart = ViewerChart()
        layout.addWidget(self._chart_card("Динамика зрителей", self.chart), 2)
        self.games = QTreeWidget()
        self.games.setObjectName("StatsTable")
        self.games.setHeaderLabels(["Категория", "Наблюдаемое время"])
        self.games.setRootIsDecorated(False)
        self.games.setAlternatingRowColors(True)
        self.games.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.games.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(QLabel("История категорий"))
        layout.addWidget(self.games, 1)
        self.sections.addTab(overview, "Обзор")

        viewers_page = QWidget()
        viewers_layout = QVBoxLayout(viewers_page)
        viewers_layout.setContentsMargins(4, 12, 4, 4)
        viewers_layout.setSpacing(10)
        follower_grid = QGridLayout()
        follower_grid.setSpacing(9)
        follower_grid.addWidget(self._metric_card("followers", "Фолловеры канала"), 0, 0)
        follower_grid.addWidget(
            self._metric_card("new_followers", "Изменение с первого замера"), 0, 1
        )
        viewers_layout.addLayout(follower_grid)
        self.viewer_detail_chart = ViewerChart()
        viewers_layout.addWidget(
            self._chart_card("Онлайн на протяжении трансляции", self.viewer_detail_chart), 1
        )
        self.viewer_note = muted_label(
            "Онлайн берётся из периодических снимков Twitch. Кратковременные изменения "
            "между замерами могут не попасть в график."
        )
        self.viewer_note.setWordWrap(True)
        viewers_layout.addWidget(self.viewer_note)
        self.sections.addTab(viewers_page, "Зрители")

        chat_page = QWidget()
        chat_layout = QVBoxLayout(chat_page)
        chat_layout.setContentsMargins(4, 12, 4, 4)
        chat_layout.setSpacing(10)
        chat_grid = QGridLayout()
        chat_grid.setSpacing(9)
        chat_grid.addWidget(self._metric_card("messages", "Сообщений в записи"), 0, 0)
        chat_grid.addWidget(
            self._metric_card("chatters", "Уникальных авторов сообщений"), 0, 1
        )
        chat_layout.addLayout(chat_grid)
        info = QFrame()
        info.setObjectName("StatsSurface")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(16, 14, 16, 14)
        info_title = QLabel("Как читать эти показатели")
        info_title.setObjectName("StatsSectionTitle")
        info_layout.addWidget(info_title)
        self.notes = muted_label(
            "Участники чата — уникальные авторы сообщений в записи, а не все зрители эфира. "
            "Счётчики чата строятся по активной записи."
        )
        self.notes.setWordWrap(True)
        info_layout.addWidget(self.notes)
        chat_layout.addWidget(info)
        chat_layout.addStretch(1)
        self.sections.addTab(chat_page, "Чат")

        history_page = QWidget()
        history_layout = QVBoxLayout(history_page)
        history_layout.setContentsMargins(4, 12, 4, 4)
        history_layout.setSpacing(9)
        history_heading = QLabel("Последние трансляции")
        history_heading.setObjectName("StatsSectionTitle")
        history_layout.addWidget(history_heading)
        self.history = QTreeWidget()
        self.history.setObjectName("StatsTable")
        self.history.setHeaderLabels(["Трансляция", "Пик", "Средний", "Сообщения"])
        self.history.setRootIsDecorated(False)
        self.history.setAlternatingRowColors(True)
        self.history.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            self.history.header().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        history_layout.addWidget(self.history, 2)
        self.history_chart = ViewerChart()
        history_layout.addWidget(self._chart_card("График выбранной трансляции", self.history_chart), 2)
        self.history_games = QTreeWidget()
        self.history_games.setObjectName("StatsTable")
        self.history_games.setHeaderLabels(["Категория", "Время"])
        self.history_games.setRootIsDecorated(False)
        self.history_games.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.history_games.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        history_layout.addWidget(self.history_games, 1)
        self.history.itemSelectionChanged.connect(self._history_selection_changed)
        self.sections.addTab(history_page, "История")

        self._set_metric("followers", self._store.value("followers_last", "—"))
        self._render_history()

    def update_stream(self, info):
        now = int(time.time())
        if not info:
            if self._current is not None:
                self._finish(now)
            self.subtitle.setText("Канал не в эфире. Последняя статистика сохранена.")
            self._render_saved()
            self._render_history()
            return
        stream_id = str(info.get("stream_id") or "")
        if self._current is None or (stream_id and stream_id != self._current_id):
            if self._current is not None:
                self._finish(now)
            self._current_id = stream_id or str(now)
            self._current = {
                "stream_id": self._current_id,
                "started_at": str(info.get("started_at") or ""),
                "title": str(info.get("title") or ""),
                "samples": [],
                "games": [],
            }
            self._last_game = ""
            self._game_since = now
            self._last_sample = 0
            self._set_metric("messages", "—")
            self._set_metric("chatters", "—")
        viewers = max(0, int(info.get("viewer_count") or 0))
        if not self._current["samples"] or now - self._last_sample >= 30:
            self._current["samples"].append({"at": now, "viewers": viewers})
            self._current["samples"] = self._current["samples"][-5000:]
            self._last_sample = now
        game = str(info.get("game_name") or "Без категории")
        if game != self._last_game:
            if self._last_game:
                self._current["games"].append({
                    "name": self._last_game, "seconds": max(0, now - self._game_since)
                })
            self._last_game = game
            self._game_since = now
        self._current["title"] = str(info.get("title") or self._current.get("title", ""))
        self._current["last_seen"] = now
        self._persist()
        self.subtitle.setText(self._current["title"] or "Эфир в прямом эфире")
        self._render_current(viewers, now)
        self._render_history()

    def update_follower_count(self, total: int):
        self._store.setValue("followers_last", int(total))
        self._set_metric("followers", int(total))
        if self._current is None:
            return
        baseline = self._current.setdefault("followers_baseline", int(total))
        self._current["followers_current"] = int(total)
        self._persist()
        self._set_metric("new_followers", f"{int(total) - int(baseline):+d}")
        self._render_history()

    def set_followers_unavailable(self, reason: str):
        self._set_metric("followers", "Недоступно")
        self._set_metric("new_followers", "—")
        self.viewer_note.setText("Статистика фолловеров недоступна: " + str(reason))

    def update_chat_stats(self, messages: int, chatters: int):
        if self._current is not None:
            self._current["messages"] = int(messages)
            self._current["chatters"] = int(chatters)
            self._persist()
        self._set_metric("messages", messages)
        self._set_metric("chatters", chatters)
        self._render_history()

    def _finish(self, now):
        if self._last_game:
            self._current["games"].append({
                "name": self._last_game, "seconds": max(0, now - self._game_since)
            })
        self._sessions = [
            item for item in self._sessions
            if item.get("stream_id") != self._current_id
        ]
        self._sessions.insert(0, self._current)
        self._sessions = self._sessions[:50]
        self._store.setValue("sessions", self._sessions)
        self._current = None
        self._current_id = ""
        self._last_game = ""

    def _persist(self):
        snapshot = dict(self._current)
        snapshot["games"] = list(self._current["games"])
        if self._last_game:
            snapshot["games"].append({
                "name": self._last_game,
                "seconds": max(0, int(time.time()) - self._game_since),
            })
        sessions = [
            item for item in self._sessions
            if item.get("stream_id") != self._current_id
        ]
        sessions.insert(0, snapshot)
        self._store.setValue("sessions", sessions[:50])

    def _render_current(self, viewers, now):
        samples = self._current["samples"]
        peak = max((sample["viewers"] for sample in samples), default=viewers)
        average = round(sum(sample["viewers"] for sample in samples) / len(samples)) if samples else viewers
        self._set_metric("viewers", viewers)
        self._set_metric("peak", peak)
        self._set_metric("average", average)
        self.chart.set_samples(samples)
        self.viewer_detail_chart.set_samples(samples)
        if self._current.get("followers_current") is not None:
            total = int(self._current["followers_current"])
            baseline = int(self._current.get("followers_baseline", total))
            self._set_metric("followers", total)
            self._set_metric("new_followers", f"{total - baseline:+d}")
        try:
            from datetime import datetime
            started = datetime.fromisoformat(
                self._current["started_at"].replace("Z", "+00:00")
            ).timestamp()
            self._set_metric("duration", _duration(now - started))
        except (ValueError, TypeError):
            self._set_metric("duration", "—")
        self._render_games(now)

    def _render_games(self, now):
        self.games.clear()
        entries = list(self._current["games"]) if self._current else []
        if self._current and self._last_game:
            entries.append({
                "name": self._last_game,
                "seconds": max(0, now - self._game_since),
            })
        for item in entries:
            self.games.addTopLevelItem(
                QTreeWidgetItem([item["name"], _duration(item["seconds"])])
            )

    def _history_items(self):
        sessions = list(self._sessions)
        if self._current:
            current = dict(self._current)
            current["games"] = list(self._current.get("games", []))
            if self._last_game:
                current["games"].append({
                    "name": self._last_game,
                    "seconds": max(0, int(time.time()) - self._game_since),
                })
            sessions = [current] + [
                item for item in sessions
                if item.get("stream_id") != self._current_id
            ]
        return sessions[:50]

    def _render_history(self):
        selected_id = None
        selected_item = self.history.currentItem()
        if selected_item is not None:
            data = selected_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(data, dict):
                selected_id = data.get("stream_id")
        self.history.clear()
        for session in self._history_items():
            samples = session.get("samples", [])
            values = [int(row.get("viewers", 0)) for row in samples]
            peak = max(values, default=0)
            average = round(sum(values) / len(values)) if values else 0
            title = session.get("title") or "Без названия"
            started = session.get("started_at", "")
            try:
                from datetime import datetime
                label = datetime.fromisoformat(started.replace("Z", "+00:00")).astimezone().strftime("%d.%m.%Y %H:%M")
            except (ValueError, TypeError):
                label = title
            item = QTreeWidgetItem([
                label + " · " + title, str(peak) if values else "—",
                str(average) if values else "—", str(session.get("messages", "—")),
            ])
            item.setData(0, Qt.ItemDataRole.UserRole, session)
            self.history.addTopLevelItem(item)
            if selected_id and session.get("stream_id") == selected_id:
                self.history.setCurrentItem(item)
        if self.history.topLevelItemCount() and self.history.currentItem() is None:
            self.history.setCurrentItem(self.history.topLevelItem(0))
        elif not self.history.topLevelItemCount():
            self.history_chart.set_samples([])
            self.history_games.clear()

    def _history_selection_changed(self):
        item = self.history.currentItem()
        if item is None:
            return
        session = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(session, dict):
            return
        self.history_chart.set_samples(session.get("samples", []))
        self.history_games.clear()
        for game in session.get("games", []):
            self.history_games.addTopLevelItem(QTreeWidgetItem([
                str(game.get("name", "—")), _duration(game.get("seconds", 0))
            ]))

    def _render_saved(self):
        data = self._current or (self._sessions[0] if self._sessions else None)
        if not data:
            for key in self._metric_labels:
                self._set_metric(key, "—")
            self.games.clear()
            self.chart.set_samples([])
            self.viewer_detail_chart.set_samples([])
            return
        samples = data.get("samples", [])
        values = [int(row.get("viewers", 0)) for row in samples]
        self._set_metric("viewers", "—")
        self._set_metric("peak", str(max(values)) if values else "—")
        self._set_metric("average", str(round(sum(values) / len(values))) if values else "—")
        self._set_metric("messages", data.get("messages", "—"))
        self._set_metric("chatters", data.get("chatters", "—"))
        self._set_metric(
            "followers", data.get("followers_current", self._store.value("followers_last", "—"))
        )
        baseline = int(data.get("followers_baseline", data.get("followers_current") or 0))
        total = data.get("followers_current")
        self._set_metric("new_followers", f"{int(total) - baseline:+d}" if total is not None else "—")
        try:
            from datetime import datetime
            start = datetime.fromisoformat(data.get("started_at", "").replace("Z", "+00:00")).timestamp()
            end = int(data.get("last_seen") or time.time())
            self._set_metric("duration", _duration(end - start))
        except (ValueError, TypeError):
            self._set_metric("duration", "—")
        self.chart.set_samples(samples)
        self.viewer_detail_chart.set_samples(samples)
        self.games.clear()
        for game in data.get("games", []):
            self.games.addTopLevelItem(QTreeWidgetItem([
                game.get("name", "—"), _duration(game.get("seconds", 0))
            ]))
