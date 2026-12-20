"""Публичный профиль Twitch и локальная история сообщений пользователя."""
from ._common import *
from .helpers import muted_label
from .workers import run_in_thread, fetch_user_profile, search_recorded_user_messages, fetch_follower_info


class ViewerLookupPanel(QWidget):
    def __init__(self, recordings_dir, credentials, parent=None):
        super().__init__(parent)
        self._recordings_dir = recordings_dir
        self._credentials = credentials
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        heading = QLabel("Профиль зрителя")
        heading.setObjectName("DashboardSection")
        root.addWidget(heading)
        hint = muted_label("Публичные данные Twitch и сообщения, которые уже есть в твоих локальных записях.")
        hint.setWordWrap(True)
        root.addWidget(hint)
        row = QHBoxLayout()
        self.login = QLineEdit(placeholderText="Логин Twitch")
        self.login.setClearButtonEnabled(True)
        self.search_btn = QPushButton("Найти")
        self.search_btn.setProperty("kind", "primary")
        row.addWidget(self.login, 1)
        row.addWidget(self.search_btn)
        root.addLayout(row)

        profile = QHBoxLayout()
        self.avatar = QLabel("Twitch")
        self.avatar.setFixedSize(88, 88)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        profile.addWidget(self.avatar)
        info = QVBoxLayout()
        self.name = QLabel("Пользователь не выбран")
        self.name.setObjectName("DashboardValue")
        self.bio = QLabel("Биография появится после поиска.")
        self.bio.setWordWrap(True)
        self.created = muted_label("")
        self.follow = muted_label("Подписка на канал: не проверена")
        info.addWidget(self.name)
        info.addWidget(self.bio)
        info.addWidget(self.created)
        info.addWidget(self.follow)
        profile.addLayout(info, 1)
        root.addLayout(profile)

        self.result_label = muted_label("История сообщений из архива")
        root.addWidget(self.result_label)
        self._all_messages = []
        self._page = 0
        self.PAGE_SIZE = 500
        self._request_id = 0
        self.messages = QTreeWidget()
        self.messages.setHeaderLabels(["Время", "Файл записи", "Сообщение"])
        self.messages.setRootIsDecorated(False)
        self.messages.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.messages.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.messages.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.messages, 1)
        pager = QHBoxLayout()
        self.prev_page = QPushButton("← Новее")
        self.page_label = muted_label("Страница 0 / 0")
        self.next_page = QPushButton("Старее →")
        pager.addWidget(self.prev_page)
        pager.addStretch(1)
        pager.addWidget(self.page_label)
        pager.addStretch(1)
        pager.addWidget(self.next_page)
        root.addLayout(pager)
        self.prev_page.clicked.connect(lambda: self._show_message_page(self._page - 1))
        self.next_page.clicked.connect(lambda: self._show_message_page(self._page + 1))
        self.search_btn.clicked.connect(self.search)
        self.login.returnPressed.connect(self.search)

    def search(self):
        login = core.normalize_login(self.login.text())
        if not login:
            return
        self._request_id += 1
        request_id = self._request_id
        client_id, secret, owner_id = self._credentials()
        self._client_id, self._client_secret, self._owner_id = client_id, secret, owner_id
        self._current_login = login
        self.search_btn.setEnabled(False)
        self.search_btn.setText("Ищу…")
        self.avatar.setPixmap(QPixmap())
        self.avatar.setText("Загрузка…")
        self.messages.clear()
        self._all_messages = []
        self._page = 0
        self.page_label.setText("Страница 0 / 0")
        self.name.setText("Загружаю публичный профиль…")
        self.result_label.setText("Ищу сообщения в локальных записях…")
        run_in_thread(fetch_user_profile, client_id, secret, login, owner_id,
                      on_done=lambda result, r=request_id: self._profile_done(r, result),
                      on_fail=lambda error, r=request_id: self._profile_failed(r, error))
        run_in_thread(search_recorded_user_messages, str(self._recordings_dir()), login,
                      on_done=lambda result, r=request_id: self._messages_done(r, result),
                      on_fail=lambda error, r=request_id: self._messages_failed(r, error))
        if not owner_id or not str(owner_id).isdigit():
            self.follow.setText("Подписка на канал: укажи ID канала в настройках.")

    def _profile_done(self, request_id, profile):
        if request_id != self._request_id:
            return
        self.search_btn.setEnabled(True)
        self.search_btn.setText("Найти")
        if not profile:
            self.name.setText("Пользователь не найден")
            self.bio.setText("")
            self.created.setText("")
            return
        self.name.setText(f'{profile["display_name"]}  (@{profile["login"]})')
        self.bio.setText(profile.get("description") or "Биография не указана.")
        self.created.setText("Аккаунт Twitch создан: " + (profile.get("created_at") or "—"))
        if self._owner_id and str(self._owner_id).isdigit() and profile.get("id"):
            self.follow.setText("Проверяю подписку на канал…")
            run_in_thread(
                fetch_follower_info, self._client_id, self._owner_id, profile["id"],
                on_done=lambda result, r=request_id: self._follow_done(r, result),
                on_fail=lambda error, r=request_id: self._follow_failed(r, error),
            )
        else:
            self.follow.setText("Подписка на канал: укажи ID канала в настройках.")
        raw = profile.get("avatar_bytes")
        if raw:
            pixmap = QPixmap()
            if pixmap.loadFromData(raw):
                self.avatar.setPixmap(pixmap.scaled(
                    88, 88, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                ))
        else:
            self.avatar.setText("Аватар недоступен")

    def _profile_failed(self, request_id, error):
        if request_id != self._request_id:
            return
        self.search_btn.setEnabled(True)
        self.search_btn.setText("Найти")
        self.name.setText("Не удалось загрузить профиль")
        self.bio.setText(error)

    def _follow_done(self, request_id, result):
        if request_id != self._request_id:
            return
        if result.get("is_following"):
            self.follow.setText("Подписан на канал с " + (result.get("followed_at") or "дата неизвестна"))
        else:
            self.follow.setText("Не подписан на канал (по данным Twitch на момент проверки).")

    def _follow_failed(self, request_id, error):
        if request_id != self._request_id:
            return
        self.follow.setText("Статус подписки недоступен: " + error)

    def _messages_done(self, request_id, messages):
        if request_id != self._request_id:
            return
        self._all_messages = messages
        self._page = 0
        self.result_label.setText(f"Найдено сообщений: {len(messages)}")
        self._show_message_page(0)

    def _show_message_page(self, page: int):
        total_pages = max(1, (len(self._all_messages) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page = max(0, min(int(page), total_pages - 1))
        start = self._page * self.PAGE_SIZE
        self.messages.clear()
        for timestamp, filename, message in self._all_messages[start:start + self.PAGE_SIZE]:
            self.messages.addTopLevelItem(QTreeWidgetItem([timestamp, filename, message]))
        self.page_label.setText(f"Страница {self._page + 1} / {total_pages}")
        self.prev_page.setEnabled(self._page > 0)
        self.next_page.setEnabled(self._page + 1 < total_pages)

    def _messages_failed(self, request_id, error):
        if request_id != self._request_id:
            return
        self.result_label.setText("Ошибка поиска: " + error)
