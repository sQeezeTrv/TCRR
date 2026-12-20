"""Локальные маркеры интересных моментов, привязанные к файлам записи."""
from ._common import *
from .helpers import muted_label


class MomentsPanel(QWidget):
    def __init__(self, current_path, open_recording, parent=None):
        super().__init__(parent)
        self._current_path = current_path
        self._open_recording = open_recording
        self._store = QSettings(ORG_NAME, "moments")
        self._items = self._store.value("items", [], type=list)
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        title = QLabel("Моменты эфира")
        title.setObjectName("DashboardSection")
        root.addWidget(title)
        hint = muted_label("Ставь отметки во время эфира или при просмотре архива. F7 — быстрая отметка.")
        hint.setWordWrap(True)
        root.addWidget(hint)
        row = QHBoxLayout()
        self.note = QLineEdit(placeholderText="Короткая заметка: смешной момент, идея для клипа…")
        self.add_btn = QPushButton("◆ Добавить момент")
        self.add_btn.setProperty("kind", "primary")
        row.addWidget(self.note, 1)
        row.addWidget(self.add_btn)
        root.addLayout(row)
        self.status = muted_label("")
        root.addWidget(self.status)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Дата и время", "Запись", "Заметка"])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tree, 1)
        self.add_btn.clicked.connect(self.add_marker)
        self.note.returnPressed.connect(self.add_marker)
        self.tree.itemDoubleClicked.connect(self._open_selected)
        self.refresh()

    def add_marker(self):
        path = self._current_path()
        if not path:
            self.status.setText("Пока нет записей. Начни запись чата, чтобы поставить маркер.")
            return
        note = self.note.text().strip() or "Момент без заметки"
        item = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "path": str(path),
            "note": note[:240],
        }
        self._items.insert(0, item)
        self._items = self._items[:2000]
        self._store.setValue("items", self._items)
        self.note.clear()
        self.status.setText("Маркер сохранён локально.")
        self.refresh()

    def refresh(self):
        self.tree.clear()
        for item in self._items:
            path = str(item.get("path") or "")
            self.tree.addTopLevelItem(QTreeWidgetItem([
                str(item.get("at") or ""),
                Path(path).name if path else "—",
                str(item.get("note") or ""),
            ]))
        self.status.setText(f"Сохранено маркеров: {len(self._items)}")

    def _open_selected(self, item, _column):
        index = self.tree.indexOfTopLevelItem(item)
        if 0 <= index < len(self._items):
            path = str(self._items[index].get("path") or "")
            if path:
                self._open_recording(path)
