"""Settings panel construction for the main window.

The window remains the controller for now; this builder keeps the existing
callbacks and widget attributes intact while isolating the layout code.
"""
from ._common import *
from .helpers import make_card, make_form, muted_label
from PySide6.QtWidgets import QGridLayout


def build_settings_panel(window) -> QWidget:
    """Build the settings form and attach its widgets to the owning window."""
    self = window
    self.edits: dict[str, QLineEdit] = {}
    self.spins: dict[str, QSpinBox] = {}
    self._inputs: list[QWidget] = []

    def line(key, placeholder="", secret=False):
        edit = QLineEdit(placeholderText=placeholder)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.textChanged.connect(self._on_field_changed)
        edit.textChanged.connect(lambda *_, e=edit: self._set_invalid(e, False))
        self.edits[key] = edit
        self._inputs.append(edit)
        return edit

    def spin(key, lo, hi, suffix, special=None):
        box = QSpinBox()
        box.setRange(lo, hi)
        box.setSuffix(suffix)
        if special:
            box.setSpecialValueText(special)
        box.setMinimumWidth(140)
        box.valueChanged.connect(self._on_field_changed)
        self.spins[key] = box
        self._inputs.append(box)
        return box

    def with_button(widget, button):
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(widget, 1)
        lay.addWidget(button)
        return row

    # --- приложение Twitch ---
    app_card, app_lay = make_card("Приложение Twitch")
    form = make_form()
    self.app_mode_combo = QComboBox()
    self.app_mode_combo.addItem("Общее приложение проекта", "shared")
    self.app_mode_combo.addItem("Собственное приложение", "custom")
    self.app_mode_combo.currentIndexChanged.connect(self._on_field_changed)
    self._inputs.append(self.app_mode_combo)
    form.addRow("Тип приложения", self.app_mode_combo)
    client_id_edit = line("TWITCH_CLIENT_ID", "из dev.twitch.tv/console")
    client_id_label = QLabel("Client ID")
    form.addRow(client_id_label, client_id_edit)
    self._custom_client_id = ""
    secret = line("TWITCH_CLIENT_SECRET", "обязателен", secret=True)
    eye = QToolButton(text="Показать", checkable=True)
    eye.toggled.connect(lambda on: (
        secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
        eye.setText("Скрыть" if on else "Показать"),
    ))
    form.addRow("Client Secret", with_button(secret, eye))
    form.addRow("OAuth-адрес", line("TWITCH_AUTH_BASE", "http://localhost:4343/oauth"))
    def update_app_mode(*_):
        shared = self.app_mode_combo.currentData() == "shared"
        current_id = client_id_edit.text().strip()
        if shared:
            if current_id and current_id != core.PUBLIC_CLIENT_ID:
                self._custom_client_id = current_id
            if current_id != core.PUBLIC_CLIENT_ID:
                client_id_edit.setText(core.PUBLIC_CLIENT_ID)
        else:
            if current_id == core.PUBLIC_CLIENT_ID or not current_id:
                client_id_edit.setText(self._custom_client_id)
            self._custom_client_id = client_id_edit.text().strip()
        client_id_label.setVisible(not shared)
        client_id_edit.setVisible(not shared)
        client_id_edit.setReadOnly(False)
        secret.setEnabled(not shared)
        eye.setEnabled(not shared)
    self.app_mode_combo.currentIndexChanged.connect(update_app_mode)
    update_app_mode()
    app_lay.addLayout(form)

    # --- аккаунты ---
    acc_card, acc_lay = make_card("Аккаунты")
    identity_grid = QGridLayout()
    identity_grid.setSpacing(10)
    bot_card, bot_lay = make_card("Аккаунт бота")
    bot_form = make_form()
    bot_form.addRow("Логин или ID", line("TWITCH_BOT_ID", "логин или числовой ID"))
    bot_lay.addLayout(bot_form)
    bot_lay.addWidget(muted_label("Управляет подключением и командами бота."))
    owner_card, owner_lay = make_card("Владелец канала")
    owner_form = make_form()
    owner_form.addRow("Логин или ID", line("TWITCH_OWNER_ID", "логин или числовой ID"))
    owner_lay.addLayout(owner_form)
    owner_lay.addWidget(muted_label("Канал, сообщения которого нужно записывать."))
    identity_grid.addWidget(bot_card, 0, 0)
    identity_grid.addWidget(owner_card, 0, 1)
    identity_grid.setColumnStretch(0, 1)
    identity_grid.setColumnStretch(1, 1)
    acc_lay.addLayout(identity_grid)
    self.auto_ids_chk = QCheckBox("Сохранять найденные по нику ID в .env")
    self.auto_ids_chk.toggled.connect(self._on_field_changed)
    self._inputs.append(self.auto_ids_chk)
    acc_lay.addWidget(self.auto_ids_chk)
    self.lookup_btn = QPushButton("Проверить ники на Twitch")
    self.lookup_btn.clicked.connect(self._on_lookup)
    self._inputs.append(self.lookup_btn)
    self.lookup_result = muted_label()
    self.lookup_result.setTextFormat(Qt.TextFormat.RichText)
    self.lookup_result.hide()
    self.edits["TWITCH_CLIENT_ID"].textChanged.connect(lambda *_: self.lookup_result.hide())
    self.edits["TWITCH_CLIENT_SECRET"].textChanged.connect(lambda *_: self.lookup_result.hide())
    acc_lay.addWidget(self.lookup_btn)
    acc_lay.addWidget(self.lookup_result)

    # --- запись ---
    rec_card, rec_lay = make_card("Запись чата")
    rec_grid = QGridLayout()
    rec_grid.setSpacing(10)
    folder_card, folder_lay = make_card("Расположение файлов")
    folder_form = make_form()
    rec_dir = line("TWITCH_RECORDINGS_DIR", "chat_logs")
    rec_dir.editingFinished.connect(lambda: self.rec_panel.set_dir(self._recordings_dir()))
    browse = QPushButton("Обзор…")
    browse.clicked.connect(self._on_browse_dir)
    self._inputs.append(browse)
    folder_form.addRow("Папка", with_button(rec_dir, browse))
    folder_lay.addLayout(folder_form)
    folder_lay.addWidget(muted_label("Каталог, в котором будут создаваться новые записи."))
    options_card, options_lay = make_card("Параметры записи")
    options_form = make_form()
    options_form.addRow("Опрос эфира", spin("TWITCH_STREAM_POLL_SEC", 10, 3600, " сек"))
    options_form.addRow("Хранить логи", spin("TWITCH_MAX_LOG_AGE_DAYS", 0, 3650, " дн.", special="всегда"))
    options_lay.addLayout(options_form)
    self.auto_rec_chk = QCheckBox("Автозапись: старт и стоп вместе с эфиром")
    self.auto_rec_chk.toggled.connect(self._on_field_changed)
    self._inputs.append(self.auto_rec_chk)
    options_lay.addWidget(self.auto_rec_chk)
    rec_grid.addWidget(folder_card, 0, 0)
    rec_grid.addWidget(options_card, 0, 1)
    rec_grid.setColumnStretch(0, 1)
    rec_grid.setColumnStretch(1, 1)
    rec_lay.addLayout(rec_grid)

    # --- авторизация ---
    auth_card, auth_lay = make_card("Авторизация")
    auth_lay.addWidget(muted_label(
        "В общем режиме используется Twitch Device Code, в личном — OAuth приложения. Для начала авторизации бот должен быть запущен."
    ))
    auth_grid = QGridLayout()
    auth_grid.setSpacing(10)
    bot_auth_card, bot_auth_lay = make_card("Токен бота")
    bot_auth_lay.addWidget(muted_label("Авторизация от имени аккаунта, который подключается к чату."))
    self.auth_bot_btn = QPushButton("Войти как бот")
    self.auth_bot_btn.clicked.connect(lambda: self._open_auth(core.BOT_SCOPES))
    bot_auth_lay.addWidget(self.auth_bot_btn)
    owner_auth_card, owner_auth_lay = make_card("Токен владельца")
    owner_auth_lay.addWidget(muted_label("Авторизация от имени владельца канала для функций, которым нужны его права."))
    self.auth_owner_btn = QPushButton("Войти как владелец")
    self.auth_owner_btn.clicked.connect(lambda: self._open_auth(core.OWNER_SCOPES))
    owner_auth_lay.addWidget(self.auth_owner_btn)
    auth_grid.addWidget(bot_auth_card, 0, 0)
    auth_grid.addWidget(owner_auth_card, 0, 1)
    auth_grid.setColumnStretch(0, 1)
    auth_grid.setColumnStretch(1, 1)
    auth_lay.addLayout(auth_grid)

    window.settings_cards = {
        "app": app_card,
        "accounts": acc_card,
        "recording": rec_card,
        "auth": auth_card,
    }
    window.settings_pages = {}
    settings_stack = QTabWidget()
    settings_stack.setObjectName("SettingsTabs")
    settings_stack.setDocumentMode(True)
    settings_stack.tabBar().setDrawBase(False)
    settings_stack.setMovable(False)
    window.settings_stack = settings_stack

    page_titles = {
        "app": "Приложение Twitch", "accounts": "Аккаунты",
        "recording": "Запись чата", "auth": "Авторизация",
    }
    descriptions = {
        "app": "Данные приложения из Twitch Developer Console.",
        "accounts": "Укажи аккаунт бота и канал, сообщения которого нужно записывать.",
        "recording": "Папка, параметры опроса эфира и автоматическая запись.",
        "auth": "Подключение бота и владельца канала через Twitch OAuth.",
    }
    tab_labels = {
        "app": "Приложение", "accounts": "Аккаунты",
        "recording": "Запись", "auth": "Авторизация",
    }
    info_content = {
        "app": (
            "О приложении Twitch",
            "Client ID и Client Secret берутся в Twitch Developer Console. "
            "OAuth-адрес должен совпадать с локальным адресом сервера приложения.",
            "Адрес перенаправления",
            "В Twitch Developer Console укажи OAuth-адрес с окончанием /callback."
        ),
        "accounts": (
            "Участники записи",
            "Бот используется для подключения и выполнения команд. Владелец — канал, "
            "сообщения которого сохраняются. Можно указать логины: приложение найдёт ID.",
            "Проверка аккаунтов",
            "Кнопка проверки ников обращается к Twitch API. Найденные ID можно автоматически сохранять в .env."
        ),
        "recording": (
            "Хранение записей",
            "Файлы чата сохраняются локально. Папку можно изменить в любой момент; "
            "новые записи будут создаваться в выбранном каталоге.",
            "Текущая папка",
            "Путь обновляется при изменении поля и после выбора каталога."
        ),
        "auth": (
            "Безопасность подключения",
            "В общем режиме используется Twitch Device Code, в личном — OAuth-сервер приложения. "
            "Токены хранятся локально и используются отдельно для бота и владельца.",
            "Необходимые разрешения",
            "Набор разрешений зависит от роли аккаунта и включённых функций приложения."
        ),
    }

    for key, card in window.settings_cards.items():
        page_content = QWidget()
        page_layout = QVBoxLayout(page_content)
        page_layout.setContentsMargins(10, 10, 10, 10)
        page_layout.setSpacing(10)
        page_title = QLabel(page_titles[key])
        page_title.setObjectName("SettingsPageTitle")
        page_description = muted_label(descriptions[key])
        page_layout.addWidget(page_title)
        page_layout.addWidget(page_description)

        info_title, info_text, detail_title, detail_text = info_content[key]
        info_card, info_layout = make_card(info_title)
        info_layout.addWidget(muted_label(info_text))
        info_layout.addSpacing(4)
        detail_heading = QLabel(detail_title)
        detail_heading.setObjectName("CardTitle")
        info_layout.addWidget(detail_heading)
        detail_label = muted_label(detail_text)
        info_layout.addWidget(detail_label)

        if key == "recording":
            path_value = muted_label(rec_dir.text() or "Папка не выбрана")
            path_value.setObjectName("SettingsPathPreview")
            path_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rec_dir.textChanged.connect(
                lambda value, label=path_value: label.setText(value or "Папка не выбрана")
            )
            info_layout.addWidget(path_value)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.addWidget(card, 0, 0)
        grid.addWidget(info_card, 0, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        grid.setRowStretch(1, 1)
        page_layout.addLayout(grid, 1)

        page_content.setObjectName("SettingsPage")
        page_content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        settings_stack.addTab(page_content, tab_labels[key])
        window.settings_pages[key] = page_content

    # --- кнопки действий (всегда видны внизу) ---
    self.save_btn = QPushButton("Сохранить")
    self.save_btn.clicked.connect(self._on_save)
    self._inputs.append(self.save_btn)
    self.start_btn = QPushButton("▶  Запустить")
    self.start_btn.setProperty("kind", "primary")
    self.start_btn.clicked.connect(self._on_start)
    self.stop_btn = QPushButton("■  Остановить")
    self.stop_btn.setProperty("kind", "danger")
    self.stop_btn.clicked.connect(self._on_stop)
    actions = QHBoxLayout()
    actions.addWidget(self.save_btn)
    actions.addStretch(1)
    actions.addWidget(self.start_btn)
    actions.addWidget(self.stop_btn)

    panel = QWidget()
    panel.setMinimumWidth(320)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    lay.addWidget(settings_stack, 1)
    lay.addLayout(actions)
    return panel
