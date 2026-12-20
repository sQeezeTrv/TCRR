"""Full-page theme browser and visual customization controls."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QColorDialog, QFileDialog, QFontComboBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea,
    QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget, QInputDialog, QComboBox,
)

from ._common import *
from .theme_manager import BUILTIN_PRESETS, COLOR_KEYS, theme_contrast_report, validate_theme


LABELS = {
    "bg": "Фон окна", "surface": "Карточки", "surface_alt": "Вторичный фон",
    "border": "Границы", "border_strong": "Выделенные границы", "text": "Основной текст",
    "muted": "Вторичный текст", "accent": "Акцент", "accent_hover": "Акцент при наведении",
    "accent_text": "Текст на акценте", "accent_soft": "Мягкий акцент",
    "danger": "Ошибка", "danger_soft": "Фон ошибки", "success": "Успех",
    "success_soft": "Фон успеха", "warning": "Предупреждение",
    "warning_soft": "Фон предупреждения", "link": "Ссылки",
    "selection": "Выделение", "log_bg": "Фон журнала",
}


class ThemeEditorPage(QWidget):
    """A persistent, live-preview visual editor hosted as a first-class app page."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.settings = QSettings(ORG_NAME, "gui")
        self.theme_tokens = validate_theme(owner._tokens)
        self.preferences = dict(owner._theme_preferences)
        self._color_buttons = {}
        self._last_preview_tokens = dict(self.theme_tokens)
        self._active_preset_name = None
        self._theme_context = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(160)
        self._preview_timer.timeout.connect(self._apply_preview)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        title = QLabel("Оформление")
        title.setObjectName("SettingsPageTitle")
        subtitle = QLabel("Полностью настрой внешний вид приложения. Предпросмотр применяется сразу.")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("SettingsTabs")
        root.addWidget(self.tabs, 1)
        self._build_presets_tab()
        self._build_editor_tab()

    def sync_theme_from_owner(self):
        """Refresh editor swatches when the active app theme changes externally."""
        mode = self.owner._effective_mode()
        name = self.owner._effective_theme()
        context = (mode, name)
        if context == self._theme_context:
            return
        self._theme_context = context
        self.theme_tokens = validate_theme(self.owner._tokens)
        self._last_preview_tokens = dict(self.theme_tokens)
        self._active_preset_name = name if name in BUILTIN_PRESETS else None
        self._refresh_colors()

    def _build_presets_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)
        intro = QLabel("Готовые цветовые схемы. Выбор темы сразу меняет оформление всего приложения.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.profile_combo = QComboBox()
        self._refresh_profiles()
        self.profile_combo.currentTextChanged.connect(self._load_profile)
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("Мои темы"))
        profile_row.addWidget(self.profile_combo, 1)
        save_profile = QPushButton("Сохранить текущую как профиль")
        delete_profile = QPushButton("Удалить профиль")
        save_profile.clicked.connect(self._save_profile)
        delete_profile.clicked.connect(self._delete_profile)
        profile_row.addWidget(save_profile)
        profile_row.addWidget(delete_profile)
        layout.addLayout(profile_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        for index, (name, tokens) in enumerate(BUILTIN_PRESETS.items()):
            card = QFrame()
            card.setObjectName("ThemePreviewCard")
            card.setStyleSheet(
                f"QFrame#ThemePreviewCard {{ background: {tokens['surface']}; "
                f"border: 1px solid {tokens['border']}; border-radius: 13px; }}"
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 10, 10, 10)
            card_layout.setSpacing(8)
            heading = QHBoxLayout()
            title = QLabel(name)
            title.setStyleSheet(f"color: {tokens['text']}; font-weight: 700; border: none;")
            mode = QLabel("Светлая" if "Light" in name or name == "Clean Light" else "Тёмная")
            mode.setStyleSheet(f"color: {tokens['muted']}; border: none;")
            heading.addWidget(title)
            heading.addStretch(1)
            heading.addWidget(mode)
            card_layout.addLayout(heading)

            sample = QFrame()
            sample.setFixedHeight(76)
            sample.setStyleSheet(
                f"QFrame {{ background: {tokens['bg']}; border: 1px solid {tokens['border']}; border-radius: 8px; }}"
            )
            sample_layout = QHBoxLayout(sample)
            sample_layout.setContentsMargins(6, 6, 6, 6)
            sample_layout.setSpacing(6)
            rail = QLabel("≡\n⌂\n▤")
            rail.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rail.setFixedWidth(28)
            rail.setStyleSheet(f"background: {tokens['surface_alt']}; color: {tokens['accent']}; border-radius: 5px;")
            preview_body = QVBoxLayout()
            preview_body.setContentsMargins(0, 0, 0, 0)
            preview_body.setSpacing(4)
            header_sample = QLabel("Twitch Chat Recorder")
            header_sample.setStyleSheet(f"color: {tokens['muted']}; font-size: 8pt; border: none;")
            panel_sample = QFrame()
            panel_sample.setStyleSheet(f"background: {tokens['surface_alt']}; border: 1px solid {tokens['border_strong']}; border-radius: 5px;")
            panel_row = QHBoxLayout(panel_sample)
            panel_row.setContentsMargins(6, 4, 6, 4)
            panel_label = QLabel("Карточка  ·  Текст")
            panel_label.setStyleSheet(f"color: {tokens['text']}; font-size: 8pt; border: none;")
            accent_label = QLabel("Акцент")
            accent_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            accent_label.setStyleSheet(f"background: {tokens['accent']}; color: {tokens['accent_text']}; border-radius: 4px; padding: 3px 7px; font-size: 8pt;")
            panel_row.addWidget(panel_label, 1)
            panel_row.addWidget(accent_label)
            preview_body.addWidget(header_sample)
            preview_body.addWidget(panel_sample, 1)
            sample_layout.addWidget(rail)
            sample_layout.addLayout(preview_body, 1)
            card_layout.addWidget(sample)
            apply_btn = QPushButton("Применить тему")
            apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            apply_btn.setStyleSheet(
                f"QPushButton {{ background: {tokens['accent']}; color: {tokens['accent_text']}; "
                f"border: 1px solid {tokens['accent']}; border-radius: 7px; padding: 6px; font-weight: 650; }}"
            )
            apply_btn.clicked.connect(lambda checked=False, key=name: self._select_preset(key))
            card_layout.addWidget(apply_btn)
            grid.addWidget(card, index // 3, index % 3)
        scroll.setWidget(host)
        layout.addWidget(scroll, 1)
        self.tabs.addTab(page, "Готовые темы")

    def _build_editor_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(4, 12, 4, 4)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setSpacing(14)

        colors_frame = QFrame()
        colors_frame.setObjectName("Card")
        colors_layout = QVBoxLayout(colors_frame)
        colors_layout.addWidget(QLabel("ЦВЕТА И ЭЛЕМЕНТЫ"))
        colors_form = QFormLayout()
        for key in COLOR_KEYS:
            button = QPushButton()
            button.setMinimumWidth(150)
            button.clicked.connect(lambda checked=False, token=key: self._choose_color(token))
            self._color_buttons[key] = button
            colors_form.addRow(LABELS.get(key, key), button)
        colors_layout.addLayout(colors_form)
        layout.addWidget(colors_frame)

        font_frame = QFrame()
        font_frame.setObjectName("Card")
        font_layout = QFormLayout(font_frame)
        self.font_family = QFontComboBox()
        current_family = self.preferences.get("font_family", "")
        if current_family:
            self.font_family.setCurrentFont(QFont(current_family))
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 24)
        self.font_size.setSuffix(" pt")
        self.font_size.setValue(int(self.preferences.get("font_size", 10)))
        font_layout.addRow("Шрифт всего приложения", self.font_family)
        font_layout.addRow("Размер текста", self.font_size)
        layout.addWidget(font_frame)

        layout_frame = QFrame()
        layout_frame.setObjectName("Card")
        layout_form = QFormLayout(layout_frame)
        self.corner_radius = self._slider(0, 28, int(self.preferences.get("corner_radius", 12)))
        self.density = self._slider(0, 12, int(self.preferences.get("density", 6)))
        layout_form.addRow("Скругление углов", self.corner_radius)
        layout_form.addRow("Плотность интерфейса", self.density)
        layout.addWidget(layout_frame)

        background_frame = QFrame()
        background_frame.setObjectName("Card")
        background_form = QFormLayout(background_frame)
        self.background_path = QLabel(self.preferences.get("background_image", "") or "Фоновое изображение не выбрано")
        self.background_path.setWordWrap(True)
        choose_bg = QPushButton("Выбрать изображение…")
        clear_bg = QPushButton("Убрать изображение")
        bg_buttons = QHBoxLayout()
        bg_buttons.addWidget(choose_bg)
        bg_buttons.addWidget(clear_bg)
        bg_buttons.addStretch(1)
        self.background_opacity = self._slider(0, 100, int(self.preferences.get("background_opacity", 45)))
        background_form.addRow("Изображение", self.background_path)
        background_form.addRow(bg_buttons)
        background_form.addRow("Видимость изображения", self.background_opacity)
        choose_bg.clicked.connect(self._choose_background)
        clear_bg.clicked.connect(self._clear_background)
        layout.addWidget(background_frame)

        actions = QHBoxLayout()
        import_btn = QPushButton("Импорт темы JSON")
        export_btn = QPushButton("Экспорт темы JSON")
        save_btn = QPushButton("Сохранить оформление")
        save_btn.setProperty("kind", "primary")
        reset_btn = QPushButton("Сбросить всё к исходному виду")
        reset_btn.setProperty("kind", "danger")
        import_btn.clicked.connect(self._import_json)
        export_btn.clicked.connect(self._export_json)
        save_btn.clicked.connect(self._save)
        reset_btn.clicked.connect(self._reset_factory)
        actions.addWidget(import_btn)
        actions.addWidget(export_btn)
        actions.addStretch(1)
        actions.addWidget(reset_btn)
        actions.addWidget(save_btn)
        layout.addLayout(actions)

        self.contrast_label = QLabel()
        self.contrast_label.setWordWrap(True)
        layout.addWidget(self.contrast_label)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)
        self.tabs.addTab(page, "Полный редактор")

        for control in (self.font_family, self.font_size, self.corner_radius,
                        self.density, self.background_opacity):
            signal = getattr(control, "currentFontChanged", None) or getattr(control, "valueChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(self._preferences_changed)
        self._refresh_colors()

    @staticmethod
    def _slider(minimum, maximum, value):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(max(minimum, min(maximum, value)))
        slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        slider.setTickInterval(max(1, (maximum - minimum) // 5))
        return slider

    def _read_preferences(self):
        return {
            "font_family": self.font_family.currentFont().family(),
            "font_size": self.font_size.value(),
            "corner_radius": self.corner_radius.value(),
            "density": self.density.value(),
            "background_image": str(self.preferences.get("background_image", "")),
            "background_opacity": self.background_opacity.value(),
        }

    def _preview(self):
        self.preferences = self._read_preferences()
        # Slider signals can fire dozens of times per second. Keep only the latest
        # state and rebuild the global Qt stylesheet after the drag settles briefly.
        self._preview_timer.start()

    def _apply_preview(self):
        animate = self.theme_tokens != self._last_preview_tokens
        self._last_preview_tokens = dict(self.theme_tokens)
        self.owner.preview_theme_editor(
            self.theme_tokens, self.preferences, animate=animate,
            preset_name=self._active_preset_name,
        )

    def _flush_preview(self):
        if self._preview_timer.isActive():
            self._preview_timer.stop()
            self._apply_preview()

    def _preferences_changed(self, *_):
        self._preview()

    def _select_preset(self, name):
        self.theme_tokens = dict(BUILTIN_PRESETS[name])
        self._active_preset_name = name
        self._refresh_colors()
        self._preview()

    def _choose_color(self, key):
        color = QColorDialog.getColor(QColor(self.theme_tokens[key]), self, LABELS.get(key, key))
        if color.isValid():
            self.theme_tokens[key] = color.name().lower()
            self._active_preset_name = None
            self._refresh_colors()
            self._preview()

    def _refresh_colors(self):
        for key, button in self._color_buttons.items():
            color = self.theme_tokens[key]
            button.setText(color.upper())
            foreground = "#ffffff" if QColor(color).lightness() < 135 else "#111111"
            button.setStyleSheet(f"background-color: {color}; color: {foreground};")
        report = theme_contrast_report(self.theme_tokens)
        warnings = []
        for label, key in (("основной текст", "text"), ("вторичный текст", "muted"), ("текст на акценте", "accent")):
            if report[key] < 4.5:
                warnings.append(label)
        suffix = (" Низкий контраст: " + ", ".join(warnings) + ".") if warnings else " Контраст основных элементов соответствует ориентиру WCAG AA."
        self.contrast_label.setText(
            f"Контраст: текст {report['text']:.2f}:1 · вторичный {report['muted']:.2f}:1 · "
            f"текст на акценте {report['accent']:.2f}:1." + suffix
        )

    def _choose_background(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Фоновое изображение", "", "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if path:
            self.preferences["background_image"] = path
            self.background_path.setText(path)
            self._preview()

    def _clear_background(self):
        self.preferences["background_image"] = ""
        self.background_path.setText("Фоновое изображение не выбрано")
        self._preview()

    def _refresh_profiles(self, selected=""):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem("Выбери сохранённую тему")
        raw = self.settings.value("theme_profiles", "{}")
        try:
            profiles = json.loads(str(raw)) if raw else {}
        except (ValueError, TypeError):
            profiles = {}
        if isinstance(profiles, dict):
            for name in sorted(str(item) for item in profiles):
                self.profile_combo.addItem(name)
        if selected:
            self.profile_combo.setCurrentText(selected)
        self.profile_combo.blockSignals(False)

    def _load_profile(self, name):
        if not name or name == "Выбери сохранённую тему":
            return
        try:
            raw = json.loads(str(self.settings.value("theme_profiles", "{}")))
            self.theme_tokens = validate_theme(raw[name])
            self._active_preset_name = None
        except (KeyError, ValueError, TypeError):
            return
        self._refresh_colors()
        self._preview()

    def _save_profile(self):
        name, accepted = QInputDialog.getText(self, "Сохранить профиль", "Название темы:")
        name = name.strip()
        if not accepted or not name:
            return
        if name in BUILTIN_PRESETS:
            QMessageBox.information(self, "Название занято", "Это имя зарезервировано для встроенной темы.")
            return
        try:
            profiles = json.loads(str(self.settings.value("theme_profiles", "{}")) or "{}")
        except (ValueError, TypeError):
            profiles = {}
        if not isinstance(profiles, dict):
            profiles = {}
        profiles[name] = validate_theme(self.theme_tokens)
        self.settings.setValue("theme_profiles", json.dumps(profiles, ensure_ascii=False))
        self._refresh_profiles(name)

    def _delete_profile(self):
        name = self.profile_combo.currentText()
        if name == "Выбери сохранённую тему":
            return
        try:
            profiles = json.loads(str(self.settings.value("theme_profiles", "{}")) or "{}")
        except (ValueError, TypeError):
            profiles = {}
        if not isinstance(profiles, dict):
            profiles = {}
        profiles.pop(name, None)
        self.settings.setValue("theme_profiles", json.dumps(profiles, ensure_ascii=False))
        self._refresh_profiles()

    def _import_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "Импорт темы", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as stream:
                self.theme_tokens = validate_theme(json.load(stream))
                self._active_preset_name = None
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Импорт темы", str(exc))
            return
        self._refresh_colors()
        self._preview()

    def _export_json(self):
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт темы", "my-theme.json", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(self.theme_tokens, stream, ensure_ascii=False, indent=2)
        except OSError as exc:
            QMessageBox.warning(self, "Экспорт темы", str(exc))

    def _save(self):
        self.preferences = self._read_preferences()
        self._preview_timer.stop()
        self.owner.save_theme_editor(
            self.theme_tokens, self.preferences, preset_name=self._active_preset_name,
        )
        self.owner.statusBar().showMessage("Оформление сохранено", 4000)

    def _reset_factory(self):
        answer = QMessageBox.question(
            self, "Сброс оформления",
            "Вернуть все визуальные настройки к исходным? Пользовательские профили тем тоже будут удалены.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.owner.reset_theme_factory()
        self.theme_tokens = dict(self.owner._tokens)
        self.preferences = dict(self.owner._theme_preferences)
        controls = (
            self.font_family, self.font_size, self.corner_radius,
            self.density, self.background_opacity,
        )
        for control in controls:
            control.blockSignals(True)
        self.font_family.setCurrentFont(QFont(self.preferences.get("font_family") or QApplication.font().family()))
        self.font_size.setValue(int(self.preferences.get("font_size", 10)))
        self.corner_radius.setValue(int(self.preferences.get("corner_radius", 12)))
        self.density.setValue(int(self.preferences.get("density", 6)))
        self.background_opacity.setValue(int(self.preferences.get("background_opacity", 45)))
        for control in controls:
            control.blockSignals(False)
        self.background_path.setText("Фоновое изображение не выбрано")
        self._refresh_profiles()
        self._refresh_colors()
