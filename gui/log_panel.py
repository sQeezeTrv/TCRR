from ._common import *
from .theme import THEMES
from .helpers import muted_label

# ==========================================
# ПАНЕЛЬ ЛОГА
# ==========================================

class LogPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: deque = deque(maxlen=MAX_LOG_LINES)
        self._warn = self._err = 0
        self._t = THEMES["light"]

        self.search = QLineEdit(placeholderText="Поиск по логу  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.level = QComboBox()
        self.level.addItems(["Все сообщения", "Предупреждения и ошибки", "Только ошибки"])
        self.autoscroll = QCheckBox("Автопрокрутка")
        self.autoscroll.setChecked(True)
        copy_btn = QPushButton("Копировать")
        save_btn = QPushButton("Сохранить…")
        self.clear_btn = QPushButton("Очистить")

        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.level)
        top.addWidget(self.autoscroll)

        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setUndoRedoEnabled(False)
        self.view.document().setMaximumBlockCount(MAX_LOG_LINES)
        self.view.anchorClicked.connect(QDesktopServices.openUrl)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)

        self.counter = muted_label()
        self.counter.setWordWrap(False)
        bottom = QHBoxLayout()
        bottom.addWidget(self.counter, 1)
        for b in (copy_btn, save_btn, self.clear_btn):
            bottom.addWidget(b)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addLayout(top)
        layout.addWidget(self.view, 1)
        layout.addLayout(bottom)

        self._render_timer = QTimer(self, interval=0)
        self._render_timer.timeout.connect(self._render_batch)
        self._render_pending = []
        self._render_index = 0
        self._render_cursor = None
        self._theme_dirty = False

        self._search_timer = QTimer(self, singleShot=True, interval=200)
        self._search_timer.timeout.connect(self.rerender)
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        self.level.currentIndexChanged.connect(lambda *_: self.rerender())
        copy_btn.clicked.connect(self.copy_visible)
        save_btn.clicked.connect(self.save_to_file)
        self.clear_btn.clicked.connect(self.clear)
        self._update_counter()

    # ---- данные ----

    def append(self, level: int, text: str) -> None:
        self._entries.append((level, text))
        if level >= logging.ERROR:
            self._err += 1
        elif level >= logging.WARNING:
            self._warn += 1
        self._update_counter()
        if self._render_timer.isActive():
            self._render_pending.append((level, text))
            return
        if not self._matches(level, text):
            return

        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        doc = self.view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not doc.isEmpty():
            cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.insertHtml(self._line_html(level, text))
        if self.autoscroll.isChecked() and at_bottom:
            bar.setValue(bar.maximum())

    def clear(self) -> None:
        self._entries.clear()
        self._warn = self._err = 0
        self._render_timer.stop()
        self._render_pending = []
        self._render_cursor = None
        self.view.clear()
        self._update_counter()

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        # Hidden pages can wait until first display; visible logs are rebuilt
        # incrementally so theme changes do not monopolize the GUI thread.
        self._theme_dirty = True
        if self.isVisible():
            self._theme_dirty = False
            self.rerender()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._theme_dirty:
            self._theme_dirty = False
            self.rerender()

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    # ---- отображение ----

    def _matches(self, level: int, text: str) -> bool:
        threshold = (0, logging.WARNING, logging.ERROR)[self.level.currentIndex()]
        if level < threshold:
            return False
        needle = self.search.text().strip().lower()
        return not needle or needle in text.lower()

    def _line_html(self, level: int, text: str) -> str:
        t = self._t
        color = t["danger"] if level >= logging.ERROR else t["warning"] if level >= logging.WARNING else t["text"]
        prefix = ""
        match = TIME_PREFIX_RE.match(text)
        if match:  # время делаем приглушённым, чтобы глаз цеплялся за сообщение
            prefix = f'<span style="color:{t["muted"]}">{match.group(1)}</span>'
            text = text[match.end():]
        parts, pos = [], 0
        for m in URL_RE.finditer(text):
            url = m.group().rstrip(".,;)")
            parts.append(html.escape(text[pos:m.start()]))
            parts.append(
                f'<a href="{html.escape(url, quote=True)}" '
                f'style="color:{t["link"]}">{html.escape(url)}</a>'
            )
            pos = m.start() + len(url)
        parts.append(html.escape(text[pos:]))
        body = "".join(parts).replace("\n", "<br>")  # трейсбеки многострочные
        weight = "font-weight:600;" if level >= logging.ERROR else ""
        return f'{prefix}<span style="color:{color};{weight}white-space:pre-wrap">{body}</span>'

    def rerender(self) -> None:
        self._theme_dirty = False
        self._render_timer.stop()
        self._render_pending = list(self._entries)
        self._render_index = 0
        self.view.clear()
        self._render_cursor = QTextCursor(self.view.document())
        self._render_timer.start()

    def _render_batch(self) -> None:
        """Append a bounded number of log rows per event-loop iteration."""
        stop = min(self._render_index + 120, len(self._render_pending))
        while self._render_index < stop:
            level, text = self._render_pending[self._render_index]
            self._render_index += 1
            if not self._matches(level, text):
                continue
            if not self.view.document().isEmpty():
                self._render_cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
            self._render_cursor.insertHtml(self._line_html(level, text))
        if self._render_index >= len(self._render_pending):
            self._render_timer.stop()
            self._render_pending = []
            self._render_cursor = None
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _update_counter(self) -> None:
        text = f"Строк: {len(self._entries)}"
        if self._warn:
            text += f"   ·   предупреждений: {self._warn}"
        if self._err:
            text += f"   ·   ошибок: {self._err}"
        self.counter.setText(text)

    def _context_menu(self, pos) -> None:
        menu = self.view.createStandardContextMenu(pos)
        menu.addSeparator()
        menu.addAction("Очистить лог", self.clear)
        menu.exec(self.view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def copy_visible(self) -> None:
        QGuiApplication.clipboard().setText(self.view.toPlainText())

    def save_to_file(self) -> None:
        default = str(core.BASE_DIR / time.strftime("bot_log_%Y-%m-%d_%H-%M.txt"))
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить лог", default, "Текст (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text("\n".join(text for _, text in self._entries) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить лог:\n{exc}")


