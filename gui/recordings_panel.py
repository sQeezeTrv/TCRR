from ._common import *
from .theme import THEMES
from .animations import AnimatedStack
from .workers import run_in_thread
from .helpers import human_size, muted_label, open_path, path_key, reveal_in_explorer
from .chat_viewer import ChatReader, ChatReaderWindow, open_with_dialog

# ==========================================
# ПАНЕЛЬ ЗАПИСЕЙ
# ==========================================

class RecordingsPanel(QWidget):
    message = Signal(str)
    show_requested = Signal()
    user_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dir: Path | None = None
        self._active: set[str] = set()
        self._hashes: dict[str, tuple[str, str]] = {}
        self._all_files: list[Path] = []
        self._windows: list[ChatReaderWindow] = []
        self._t = THEMES["light"]
        self._prefs = QSettings(ORG_NAME, "recordings")
        self._favorites = set(self._prefs.value("favorites", [], type=list))

        # ---- страница списка ----
        self.filter = QLineEdit(placeholderText="Фильтр по имени файла")
        self.filter.setClearButtonEnabled(True)
        self.favorites_only = QCheckBox("★ Избранное")
        refresh_btn = QPushButton("Обновить")
        folder_btn = QPushButton("Открыть папку")
        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        top.addWidget(self.favorites_only)
        top.addWidget(refresh_btn)
        top.addWidget(folder_btn)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Файл", "Размер", "Изменён", "SHA256"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda *_: self.open_menu.exec(QCursor.pos()))
        self.tree.itemSelectionChanged.connect(self._update_buttons)

        # Выбор способа открытия: читать в программе или отдать другому приложению.
        self.open_menu = QMenu(self)
        self.open_menu.addAction("Прочитать", self.read_selected)
        self.open_menu.addAction("Прочитать в отдельном окне", self.read_selected_in_window)
        self.open_menu.addSeparator()
        self.open_menu.addAction("Открыть с помощью…", self.open_with_selected)

        self.summary = muted_label()
        self.summary.setWordWrap(False)
        self.open_btn = QPushButton("Открыть")
        self.open_btn.setObjectName("MenuButton")
        self.open_btn.setMenu(self.open_menu)
        self.reveal_btn = QPushButton("Показать в папке")
        self.hash_btn = QPushButton("Посчитать хэши")
        self.delete_btn = QPushButton("Удалить")
        self.delete_btn.setProperty("kind", "danger")
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addSpacing(8)
        for b in (self.open_btn, self.reveal_btn, self.hash_btn, self.delete_btn):
            bottom.addWidget(b)
        self.summary.setMinimumWidth(0)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        list_page = QWidget()
        list_lay = QVBoxLayout(list_page)
        list_lay.setContentsMargins(0, 0, 0, 0)
        list_lay.addLayout(top)
        list_lay.addWidget(self.tree, 1)
        list_lay.addLayout(bottom)

        # ---- страница чтения ----
        self.reader = ChatReader(self.is_active)
        self.reader.user_selected.connect(self.user_selected.emit)
        self.reader.back_requested.connect(self.show_list)
        self.reader.detach_requested.connect(self._detach)

        self.stack = AnimatedStack()
        self.stack.addWidget(list_page)
        self.stack.addWidget(self.reader)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addWidget(self.stack)

        self.watcher = QFileSystemWatcher(self)
        self._debounce = QTimer(self, singleShot=True, interval=400)
        self._debounce.timeout.connect(self.refresh)
        self.watcher.directoryChanged.connect(lambda *_: self._debounce.start())
        # Размер активного файла растёт без событий папки - обновляем по таймеру.
        self._live_timer = QTimer(self, interval=4000)
        self._live_timer.timeout.connect(lambda: self._active and self.refresh())
        self._live_timer.start()

        self.filter.textChanged.connect(lambda *_: self.refresh())
        self.favorites_only.toggled.connect(lambda *_: self.refresh())
        refresh_btn.clicked.connect(lambda: self.refresh())
        folder_btn.clicked.connect(self.open_folder)
        self.reveal_btn.clicked.connect(self.reveal_selected)
        self.hash_btn.clicked.connect(self.compute_hashes)
        self.delete_btn.clicked.connect(self.delete_selected)
        self._update_buttons()

    # ---- состояние ----

    def is_active(self, path) -> bool:
        return path_key(path) in self._active

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        self.reader.set_tokens(tokens)
        for window in self._windows:
            window.reader.set_tokens(tokens)
        # A palette change does not change the archive. In particular, do not
        # rescan the directory and rebuild up to 2000 tree rows here.
        danger = QColor(tokens["danger"])
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            path = item.data(0, Qt.ItemDataRole.UserRole)
            if path and path_key(path) in self._active:
                item.setForeground(0, danger)

    def set_dir(self, path: Path) -> None:
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self._dir = path
        self.refresh()

    def mark_active(self, path: Path) -> None:
        self._active.add(path_key(path))
        self.refresh()

    def mark_finished(self, path: Path, sha256: str, md5: str) -> None:
        key = path_key(path)
        self._active.discard(key)
        self._hashes[key] = (sha256, md5)
        self.refresh()

    def clear_active(self) -> None:
        if self._active:
            self._active.clear()
            self.refresh()

    # ---- чтение ----

    def read_path(self, path: Path) -> None:
        self.reader.set_files(self._all_files)
        self.reader.load(path)
        self.stack.setCurrentWidget(self.reader)

    def show_list(self) -> None:
        self.reader.stop()
        self.stack.setCurrentIndex(0)
        self.refresh()

    def open_window(self, path: Path) -> None:
        window = ChatReaderWindow(self.is_active)
        window.reader.set_tokens(self._t)
        window.reader.user_selected.connect(self.user_selected.emit)
        window.reader.set_files(self._all_files)
        window.reader.load(path)
        window.reader.attach_requested.connect(lambda p, w=window: self._attach(w, p))
        window.closed.connect(lambda w=window: w in self._windows and self._windows.remove(w))
        self._windows.append(window)
        window.show()

    def close_windows(self) -> None:
        for window in list(self._windows):
            window.close()

    def _detach(self, path: Path) -> None:
        self.show_list()
        self.open_window(path)

    def _attach(self, window: ChatReaderWindow, path: Path) -> None:
        window.close()
        self.read_path(path)
        self.show_requested.emit()

    def read_selected(self) -> None:
        path = self.selected_path()
        if path:
            self.read_path(path)

    def read_selected_in_window(self) -> None:
        path = self.selected_path()
        if path:
            self.open_window(path)

    def open_with_selected(self) -> None:
        path = self.selected_path()
        if path:
            open_with_dialog(self, path)

    # ---- список ----

    def selected_path(self) -> Path | None:
        items = self.tree.selectedItems()
        return Path(items[0].data(0, Qt.ItemDataRole.UserRole)) if items else None

    def refresh(self) -> None:
        selected = self.selected_path()
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        try:
            if self._dir is None or not self._dir.is_dir():
                self._all_files = []
                self.summary.setText("Папка записей пока не создана - она появится с первой записью.")
                return
            if not self.watcher.directories():
                self.watcher.addPath(str(self._dir))

            files = []
            for item in self._dir.glob("*.txt"):
                try:
                    st = item.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, item))
            files.sort(key=lambda f: f[0], reverse=True)
            self._all_files = [f[2] for f in files]

            needle = self.filter.text().strip().lower()
            if needle:
                files = [f for f in files if needle in f[2].name.lower()]
            if self.favorites_only.isChecked():
                files = [f for f in files if path_key(f[2]) in self._favorites]

            danger = QColor(self._t["danger"])
            restore = None
            for mtime, size, path in files[:2000]:
                key = path_key(path)
                active = key in self._active
                sha = self._hashes.get(key, ("", ""))[0]
                item = QTreeWidgetItem([
                    ("● " if active else "") + ("★ " if key in self._favorites else "") + path.name,
                    human_size(size),
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
                    (sha[:16] + "…") if sha else "",
                ])
                item.setData(0, Qt.ItemDataRole.UserRole, str(path))
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if sha:
                    item.setToolTip(3, sha)
                if active:
                    item.setForeground(0, danger)
                    item.setToolTip(0, "Идёт запись")
                self.tree.addTopLevelItem(item)
                if selected is not None and path_key(selected) == key:
                    restore = item

            total = sum(f[1] for f in files)
            text = f"Файлов: {len(files)}  ·  {human_size(total)}"
            if self._active:
                text += f"  ·  REC: {len(self._active)}"
            self.summary.setText(text)
            self.summary.setToolTip(text)
            if restore is not None:
                self.tree.setCurrentItem(restore)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._update_buttons()
            self.reader.set_files(self._all_files)
            for window in self._windows:
                window.reader.set_files(self._all_files)

    def _update_buttons(self) -> None:
        path = self.selected_path()
        has = path is not None
        active = has and path_key(path) in self._active
        self.open_btn.setEnabled(has)
        self.reveal_btn.setEnabled(has)
        self.hash_btn.setEnabled(has and not active)
        self.delete_btn.setEnabled(has and not active)

    # ---- действия ----

    def open_folder(self) -> None:
        if self._dir is None:
            return
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось создать папку:\n{self._dir}\n\n{exc}")
            return
        self.refresh()
        if not open_path(self._dir):
            QMessageBox.warning(self, "Ошибка", f"Не удалось открыть папку:\n{self._dir}")

    def reveal_selected(self) -> None:
        path = self.selected_path()
        if path:
            reveal_in_explorer(path)

    def copy_path(self) -> None:
        path = self.selected_path()
        if path:
            QGuiApplication.clipboard().setText(str(path))
            self.message.emit("Путь скопирован")

    def compute_hashes(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        self.hash_btn.setEnabled(False)
        self.message.emit(f"Считаю хэши {path.name}…")
        run_in_thread(
            core.file_hashes, path,
            on_done=lambda res, p=path: self._hashes_ready(p, res),
            on_fail=lambda err, p=path: self._hashes_failed(p, err),
        )

    def _hashes_ready(self, path: Path, result) -> None:
        sha256, md5 = result
        self._hashes[path_key(path)] = (sha256, md5)
        self.refresh()
        QGuiApplication.clipboard().setText(f"{path.name}\nSHA256: {sha256}\nMD5: {md5}")
        box = QMessageBox(QMessageBox.Icon.Information, "Хэши файла",
                          f"<b>{html.escape(path.name)}</b><br><br>SHA256:<br><code>{sha256}</code>"
                          f"<br><br>MD5:<br><code>{md5}</code><br><br>Скопировано в буфер обмена.",
                          parent=self)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.exec()

    def _hashes_failed(self, path: Path, error: str) -> None:
        self._update_buttons()
        QMessageBox.critical(self, "Ошибка", f"Не удалось посчитать хэши {path.name}:\n{error}")

    def delete_selected(self) -> None:
        path = self.selected_path()
        if path is None or path_key(path) in self._active:
            return
        answer = QMessageBox.question(
            self, "Удалить запись",
            f"Удалить файл без возможности восстановления?\n\n{path.name}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            path.unlink()
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось удалить файл:\n{exc}")
            return
        try:
            core.meta_path_for(path).unlink()  # спутник с цветами и значками
        except OSError:
            pass
        key = path_key(path)
        self._hashes.pop(key, None)
        self._favorites.discard(key)
        self._prefs.setValue("favorites", sorted(self._favorites))
        self.message.emit(f"Удалён: {path.name}")
        self.refresh()

    def _toggle_favorite(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        key = path_key(path)
        if key in self._favorites:
            self._favorites.remove(key)
            message = f"Убрано из избранного: {path.name}"
        else:
            self._favorites.add(key)
            message = f"Добавлено в избранное: {path.name}"
        self._prefs.setValue("favorites", sorted(self._favorites))
        self.message.emit(message)
        self.refresh()

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        path = self.selected_path()
        key = path_key(path)
        active = key in self._active
        menu = QMenu(self)
        menu.addAction("Прочитать", self.read_selected)
        menu.addAction("Прочитать в отдельном окне", self.read_selected_in_window)
        menu.addAction("Открыть с помощью…", self.open_with_selected)
        menu.addSeparator()
        menu.addAction("Показать в папке", self.reveal_selected)
        menu.addAction("Копировать путь", self.copy_path)
        menu.addAction(
            "Убрать из избранного" if key in self._favorites else "Добавить в избранное",
            self._toggle_favorite,
        )
        if key in self._hashes:
            sha = self._hashes[key][0]
            menu.addAction("Копировать SHA256", lambda: QGuiApplication.clipboard().setText(sha))
        menu.addSeparator()
        menu.addAction("Посчитать хэши", self.compute_hashes).setEnabled(not active)
        menu.addAction("Удалить…", self.delete_selected).setEnabled(not active)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()


# ==========================================
# ГЛАВНОЕ ОКНО
# ==========================================
