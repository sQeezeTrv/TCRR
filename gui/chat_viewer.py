from ._common import *
from .animations import animate_scrollbar
from .theme import THEMES, make_app_icon
from .helpers import ElidedLabel
from .badges import *
from .chat_metadata import ChatMeta
from .external_editors import open_with_dialog


class ChatView(QTextBrowser):
    """QTextBrowser, который берёт картинки значков из BadgeStore (src="badge:<ключ>/...")."""

    def minimumSizeHint(self) -> QSize:
        return QSize(1, 1)  # иначе окно чата не сделать совсем маленьким

    def loadResource(self, rtype, url):
        if url.scheme() == "badge":
            img = badges().get(url.path().split("/", 1)[0])
            if img is not None:
                return img
        return super().loadResource(rtype, url)


class ChatReader(QWidget):
    """Просмотр записи чата с подсветкой и дочитыванием новых строк в реальном времени."""

    back_requested = Signal()
    detach_requested = Signal(object)
    attach_requested = Signal(object)
    title_changed = Signal(str)
    user_selected = Signal(str)

    def __init__(self, is_active, detached: bool = False, parent=None):
        super().__init__(parent)
        self._is_active = is_active
        self._detached = detached
        self._t = THEMES["light"]
        self._path: Path | None = None
        self._offset = 0
        self._partial = b""
        self._lines: deque = deque(maxlen=READER_MAX_LINES)
        self._dropped = 0
        self._messages = 0
        self._nicks: set[str] = set()
        self._render_date: str | None = None
        self._placeholder = False
        self._missing = False
        self._last_update = ""
        self._files_sig = None
        self._meta = ChatMeta()
        self._badge_tips: dict[str, str] = {}
        self._badges_missing = False

        self._compact = False
        self.back_btn = QPushButton("← Все записи")
        self.file_combo = QComboBox()
        self.file_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.file_combo.setMinimumContentsLength(18)
        self.file_combo.setMinimumWidth(0)
        self.file_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.live_pill = QLabel("● LIVE")
        self.live_pill.setProperty("pill", True)
        self.live_pill.setProperty("state", "rec")
        self.live_pill.setToolTip("В этот файл сейчас идёт запись")
        self.live_pill.hide()
        self.detach_btn = QPushButton("Во вкладку" if detached else "⧉  В отдельное окно")
        self._top_bar = QWidget(self)
        top = QHBoxLayout(self._top_bar)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.back_btn)
        top.addWidget(self.file_combo, 1)
        top.addWidget(self.live_pill)
        top.addWidget(self.detach_btn)
        self.back_btn.setVisible(not detached)

        self.filter = QLineEdit(placeholderText="Фильтр: ник или текст сообщения")
        self.filter.setClearButtonEnabled(True)
        self.live_chk = QCheckBox("Обновлять в реальном времени")
        self.live_chk.setChecked(True)
        self._row_bar = QWidget(self)
        row = QHBoxLayout(self._row_bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.filter, 1)
        row.addWidget(self.live_chk)

        self.view = ChatView()
        self.view.setObjectName("ChatView")
        self.view.viewport().installEventFilter(self)  # подсказки при наведении на значок
        self.view.setOpenLinks(False)
        self.view.setUndoRedoEnabled(False)
        self.view.document().setMaximumBlockCount(READER_MAX_LINES + 500)
        self.view.anchorClicked.connect(self._handle_anchor)

        self.stats = ElidedLabel()  # длинная подпись обрезается и не распирает окно
        end_btn = QPushButton("↓ В конец")
        with_btn = QPushButton("Открыть с помощью…")
        self._bottom_bar = QWidget(self)
        bottom = QHBoxLayout(self._bottom_bar)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.addWidget(self.stats, 1)
        bottom.addWidget(end_btn)
        bottom.addWidget(with_btn)

        self._layout = layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._top_bar)
        layout.addWidget(self._row_bar)
        layout.addWidget(self.view, 1)
        layout.addWidget(self._bottom_bar)
        self._spacing = layout.spacing()
        self.setMinimumSize(1, 1)  # размер задаёт окно/пользователь, а не содержимое

        self._timer = QTimer(self, interval=READER_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._filter_timer = QTimer(self, singleShot=True, interval=200)
        self._filter_timer.timeout.connect(self.rerender)
        self._badge_timer = QTimer(self, singleShot=True, interval=300)
        self._badge_timer.timeout.connect(lambda: self.rerender(keep_scroll=True))
        self._rerender_timer = QTimer(self, interval=0)
        self._rerender_timer.timeout.connect(self._render_batch)
        self._rerender_pending = []
        self._rerender_index = 0
        self._rerender_cursor = None
        self._rerender_has_rows = False
        self._rerender_keep_scroll = False
        self._rerender_saved_scroll = 0
        self._rerender_at_bottom = True
        self._theme_dirty = False
        badges().changed.connect(self._on_badges_loaded)

        self.back_btn.clicked.connect(lambda: self.back_requested.emit())
        self.detach_btn.clicked.connect(self._on_detach_clicked)
        self.file_combo.activated.connect(self._on_combo)
        self.filter.textChanged.connect(lambda *_: self._filter_timer.start())
        self.live_chk.toggled.connect(lambda on: on and self._poll())
        end_btn.clicked.connect(self._animate_scroll_to_end)
        with_btn.clicked.connect(lambda: self._path and open_with_dialog(self, self._path))

    # ---- публичное ----

    @property
    def path(self) -> Path | None:
        return self._path

    def load(self, path) -> None:
        path = Path(path)
        self._path = path
        self._offset = 0
        self._partial = b""
        self._lines.clear()
        self._dropped = self._messages = 0
        self._nicks.clear()
        self._missing = False
        self._last_update = ""
        self._meta.reset(path)
        self._meta.poll()
        self.title_changed.emit(path.name)
        self._select_in_combo(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            self._missing = True
            self.view.setHtml(f'<span style="color:{self._t["danger"]}">Не удалось прочитать файл: '
                              f'{html.escape(str(exc))}</span>')
            self._placeholder = True
        else:
            self._offset = len(data)
            self._ingest(data)
            self.rerender()
        self._update_live()
        self._update_status()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._path = None

    def set_compact(self, on: bool) -> None:
        """Совсем маленькое окно: оставляем только сам чат, без кнопок и подписей."""
        if on == self._compact:
            return
        self._compact = on
        for bar in (self._top_bar, self._row_bar, self._bottom_bar):
            bar.setVisible(not on)
        self._layout.setSpacing(0 if on else self._spacing)

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        self._theme_dirty = self._path is not None
        if self._theme_dirty and self.isVisible():
            self._theme_dirty = False
            self.rerender()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._theme_dirty and self._path is not None:
            self._theme_dirty = False
            self.rerender()

    def set_files(self, paths: list) -> None:
        """Список записей для быстрого переключения (перестраивается, только если он поменялся)."""
        items = [(str(p), ("● " if self._is_active(p) else "") + p.name) for p in paths]
        if items == self._files_sig:
            return
        self._files_sig = items
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        for data, label in items:
            self.file_combo.addItem(label, data)
        self.file_combo.blockSignals(False)
        if self._path is not None:
            self._select_in_combo(self._path)

    # ---- чтение файла ----

    def _ingest(self, data: bytes) -> list:
        """Добавляет байты к буферу и возвращает новые полные строки (хвост без \\n ждёт следующего чтения)."""
        data = self._partial + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._partial = data
            return []
        self._partial = data[cut + 1:]
        lines = data[:cut].decode("utf-8", errors="replace").splitlines()
        for line in lines:
            if len(self._lines) == self._lines.maxlen:
                self._dropped += 1
            self._lines.append(line)
            m = CHAT_LINE_RE.match(line)
            if m:
                self._messages += 1
                self._nicks.add(m.group(3).lower())
        return lines

    def _poll(self) -> None:
        path = self._path
        if path is None:
            return
        self._update_live()
        if not self.live_chk.isChecked():
            return
        try:
            size = path.stat().st_size
        except OSError:
            if not self._missing:
                self._missing = True
                self._update_status()
            return
        if self._missing or size < self._offset:  # файл вернулся или был перезаписан - читаем заново
            self.load(path)
            return
        # Сначала спутник: бот пишет его раньше строки чата.
        if self._meta.poll() and self._badges_missing:
            self._badge_timer.start()  # например, список значков канала пришёл позже первых сообщений
        if size == self._offset:
            return
        try:
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read(size - self._offset)
        except OSError:
            return
        self._offset += len(data)
        new_lines = self._ingest(data)
        if new_lines:
            self._last_update = time.strftime("%H:%M:%S")
            self._append_lines(new_lines)
            self._update_status()

    def _handle_anchor(self, url: QUrl) -> None:
        if url.scheme() == "viewer":
            self.user_selected.emit(url.host() or url.path().lstrip("/"))
        else:
            QDesktopServices.openUrl(url)

    # ---- отображение ----

    def _matches(self, line: str) -> bool:
        needle = self.filter.text().strip().lower()
        return not needle or needle in line.lower()

    def _message_html(self, msg: str) -> str:
        t = self._t
        parts, pos = [], 0
        for m in CHAT_TOKEN_RE.finditer(msg):
            parts.append(html.escape(msg[pos:m.start()]))
            if m.group(1):
                url = m.group(1).rstrip(".,;:!?)")
                parts.append(f'<a href="{html.escape(url, quote=True)}" style="color:{t["link"]}">'
                             f'{html.escape(url)}</a>')
                pos = m.start() + len(url)
            else:
                parts.append(f'<span style="color:{t["accent"]};font-weight:600">{html.escape(m.group(2))}</span>')
                pos = m.end()
        parts.append(html.escape(msg[pos:]))
        color = t["accent"] if msg.startswith("!") else t["text"]  # команды бота выделяем
        return f'<span style="color:{color}">{"".join(parts)}</span>'

    def _render(self, line: str) -> list:
        """HTML для строки: [(html, по_центру)]. При смене даты добавляет разделитель."""
        t = self._t
        m = CHAT_LINE_RE.match(line)
        if not m:
            return [(f'<span style="color:{t["muted"]}">{html.escape(line)}</span>', False)]
        date, clock, nick, msg = m.groups()
        out = []
        if date != self._render_date:
            self._render_date = date
            out.append((f'<span style="color:{t["muted"]}">— {date} —</span>', True))
        info = self._meta.users.get(nick.lower())
        login = (info or {}).get("login") or nick_login(nick)
        raw_color = (info or {}).get("color") or twitch_default_color(login)
        color = readable_color(raw_color, t["log_bg"], self._t is THEMES["dark"])
        out.append((
            f'<span style="color:{t["muted"]}">{clock}</span>&nbsp;&nbsp;'
            f'{self._badges_html(info)}'
            f'<a href="viewer://{html.escape(login, quote=True)}" style="color:{color};font-weight:600;text-decoration:none">{html.escape(nick)}</a>'
            f'<span style="color:{t["muted"]}">:</span> {self._message_html(msg)}',
            False,
        ))
        return out

    def _badges_html(self, info: dict | None) -> str:
        """Значки перед ником - в том порядке, в каком их прислал Twitch."""
        if not info or not info.get("badges"):
            return ""
        store = badges()
        parts = []
        for badge in info["badges"]:
            if not isinstance(badge, list) or len(badge) < 2:
                continue
            set_id, ver_id = str(badge[0]), str(badge[1])
            extra = str(badge[2]) if len(badge) > 2 else ""
            ver = self._meta.sets.get(set_id, {}).get(ver_id)
            if not ver or not ver.get("url"):
                if not self._meta.sets:
                    self._badges_missing = True  # список значков ещё не записан ботом
                continue
            if store.image(ver["url"]) is None:
                self._badges_missing = True
                continue
            key = store.key(ver["url"])
            src = f"badge:{key}/{quote(extra)}" if extra else f"badge:{key}"
            tip = ver.get("title") or set_id
            if extra and set_id in ("subscriber", "founder"):
                tip += f" · {extra} мес."
            self._badge_tips[src] = tip
            parts.append(f'<img src="{src}" width="{BADGE_SIZE}" height="{BADGE_SIZE}" align="middle">&#8202;')
        return "".join(parts) + ("&nbsp;" if parts else "")

    def _on_badges_loaded(self) -> None:
        if self._path is not None and self._badges_missing:
            self._badge_timer.start()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.view.viewport() and event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            cursor = self.view.cursorForPosition(pos)
            for delta in (0, 1):
                c = QTextCursor(cursor)
                if delta:
                    c.movePosition(QTextCursor.MoveOperation.NextCharacter)
                fmt = c.charFormat()  # формат символа ПЕРЕД курсором
                if not fmt.isImageFormat():
                    continue
                rect = self.view.cursorRect(c)  # картинка занимает BADGE_SIZE px левее курсора
                if rect.x() - BADGE_SIZE - 2 <= pos.x() <= rect.x() + 2 and \
                        rect.top() - 4 <= pos.y() <= rect.bottom() + 4:
                    tip = self._badge_tips.get(fmt.toImageFormat().name())
                    if tip:
                        QToolTip.showText(event.globalPos(), tip, self.view)
                        return True
            QToolTip.hideText()
            return False
        return super().eventFilter(obj, event)

    def rerender(self, keep_scroll: bool = False) -> None:
        """Rebuild the visible chat in bounded batches to keep the UI responsive."""
        self._rerender_timer.stop()
        self._theme_dirty = False
        self._render_date = None
        self._badges_missing = False
        bar = self.view.verticalScrollBar()
        self._rerender_saved_scroll = bar.value()
        self._rerender_at_bottom = bar.value() >= bar.maximum() - 4
        self._rerender_keep_scroll = keep_scroll
        self._rerender_pending = list(self._lines)
        self._rerender_index = 0
        self._rerender_has_rows = False
        self.view.clear()
        self._rerender_cursor = QTextCursor(self.view.document())
        self._rerender_timer.start()

    def _render_batch(self) -> None:
        """Render at most 100 source lines per event-loop iteration."""
        stop = min(self._rerender_index + 100, len(self._rerender_pending))
        doc = self.view.document()
        cursor = self._rerender_cursor
        while self._rerender_index < stop:
            line = self._rerender_pending[self._rerender_index]
            self._rerender_index += 1
            if not self._matches(line):
                continue
            for chunk, center in self._render(line):
                fmt = QTextBlockFormat()
                if center:
                    fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                    fmt.setTopMargin(6)
                    fmt.setBottomMargin(6)
                if doc.isEmpty():
                    cursor.setBlockFormat(fmt)
                else:
                    cursor.insertBlock(fmt, QTextCharFormat())
                cursor.insertHtml(chunk)
                self._rerender_has_rows = True

        if self._rerender_index < len(self._rerender_pending):
            return

        self._rerender_timer.stop()
        self._rerender_pending = []
        self._rerender_cursor = None
        self._placeholder = not self._rerender_has_rows
        if self._placeholder:
            text = (
                "Ничего не найдено." if self.filter.text().strip()
                else "Сообщений пока нет - новые появятся здесь автоматически."
            )
            self.view.setHtml(
                f'<p align="center" style="color:{self._t["muted"]};margin:24px 0">{text}</p>'
            )
        bar = self.view.verticalScrollBar()
        if self._rerender_keep_scroll and not self._rerender_at_bottom:
            bar.setValue(self._rerender_saved_scroll)
        else:
            self._scroll_to_end()

    def _append_lines(self, lines: list) -> None:
        if self._rerender_timer.isActive():
            # Keep new live messages in order behind the batch currently rendering.
            self._rerender_pending.extend(lines)
            return
        if self._placeholder:
            self.view.clear()
            self._placeholder = False
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        doc = self.view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for line in lines:
            if not self._matches(line):
                continue
            for chunk, center in self._render(line):
                fmt = QTextBlockFormat()
                if center:
                    fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                    fmt.setTopMargin(6)
                    fmt.setBottomMargin(6)
                if doc.isEmpty():
                    cursor.setBlockFormat(fmt)
                else:
                    cursor.insertBlock(fmt, QTextCharFormat())
                cursor.insertHtml(chunk)
        if at_bottom:  # следим за чатом, только если пользователь не листает историю
            bar.setValue(bar.maximum())

    def _scroll_to_end(self) -> None:
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _animate_scroll_to_end(self) -> None:
        animate_scrollbar(self.view.verticalScrollBar(), self.view.verticalScrollBar().maximum(), self)

    def _update_live(self) -> None:
        active = self._path is not None and self._is_active(self._path)
        self.live_pill.setVisible(active and self.live_chk.isChecked())

    def _update_status(self) -> None:
        if self._missing:
            self.stats.setText("Файл удалён или недоступен")
            return
        text = f"Сообщений: {self._messages}  ·  чатеров: {len(self._nicks)}"
        if self._dropped:
            text += f"  ·  показаны последние {READER_MAX_LINES} строк"
        if self._last_update:
            text += f"  ·  обновлено в {self._last_update}"
        self.stats.setText(text)

    def _select_in_combo(self, path: Path) -> None:
        idx = self.file_combo.findData(str(path))
        if idx < 0:
            self.file_combo.addItem(path.name, str(path))
            idx = self.file_combo.count() - 1
        self.file_combo.setCurrentIndex(idx)

    def _on_combo(self, index: int) -> None:
        data = self.file_combo.itemData(index)
        if data and Path(data) != self._path:
            self.load(data)

    def _on_detach_clicked(self) -> None:
        if self._path is None:
            return
        (self.attach_requested if self._detached else self.detach_requested).emit(self._path)


class ChatReaderWindow(QWidget):
    """Отдельное окно для чтения записи (можно держать рядом со стримом).
    Размер задаёт пользователь (запоминается), содержимое окно не растягивает.
    Меньше COMPACT_W x COMPACT_H остаётся только чат - так окно можно сделать совсем тонким."""

    closed = Signal()
    MIN_SIZE = 50
    COMPACT_W = 430
    COMPACT_H = 240

    def __init__(self, is_active):
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowIcon(make_app_icon())
        self.setMinimumSize(self.MIN_SIZE, self.MIN_SIZE)
        self.resize(760, 680)
        self._qs = QSettings(ORG_NAME, "gui")
        geometry = self._qs.value("reader_geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        self.reader = ChatReader(is_active, detached=True)
        self.reader.title_changed.connect(lambda name: self.setWindowTitle(f"{name} - чтение чата"))
        self._layout = QVBoxLayout(self)
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)  # окно не подгоняется под содержимое
        self._layout.addWidget(self.reader)
        self._apply_size_mode()

    def _apply_size_mode(self) -> None:
        compact = self.width() < self.COMPACT_W or self.height() < self.COMPACT_H
        self.reader.set_compact(compact)
        margin = 2 if compact else 12
        self._layout.setContentsMargins(margin, margin, margin, margin)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_size_mode()

    def closeEvent(self, event) -> None:
        self._qs.setValue("reader_geometry", self.saveGeometry())
        self.reader.stop()
        self.closed.emit()
        super().closeEvent(event)


