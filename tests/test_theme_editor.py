from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame

from gui.theme import THEMES
from gui.theme_manager import BUILTIN_PRESETS
from gui.theme_editor import ThemeEditorPage


class ThemeEditorOwner:
    def __init__(self):
        self._tokens = dict(THEMES["dark"])
        self._theme_preferences = {
            "font_family": "", "font_size": 10,
            "corner_radius": 12, "density": 6,
            "background_image": "", "background_opacity": 45,
        }
        self.previews = []
        self._theme_mode = "dark"
        self._theme_selections = {"dark": "Midnight Purple", "light": "Clean Light"}

    def _effective_mode(self):
        return self._theme_mode

    def _effective_theme(self):
        return self._theme_selections[self._theme_mode]

    def preview_theme_editor(self, tokens, preferences, animate=False, preset_name=None):
        self.previews.append((dict(tokens), dict(preferences), animate, preset_name))


class ThemeEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_builds_two_settings_style_subtabs(self):
        owner = ThemeEditorOwner()
        page = ThemeEditorPage(owner)
        self.assertEqual(page.tabs.count(), 2)
        self.assertEqual(page.tabs.tabText(0), "Готовые темы")
        self.assertEqual(page.tabs.tabText(1), "Полный редактор")
        self.assertGreaterEqual(page.profile_combo.count(), 1)
        self.assertEqual(page._preview_timer.interval(), 160)
        self.assertGreaterEqual(len(page.findChildren(QFrame)), 1)
        self.assertFalse(hasattr(page, "glass_enabled"))
        self.assertNotIn("glass", page._read_preferences())
        self.assertNotIn("glass_opacity", page._read_preferences())
        page.close()

    def test_editor_swatches_follow_active_theme_mode(self):
        owner = ThemeEditorOwner()
        page = ThemeEditorPage(owner)

        owner._tokens = dict(BUILTIN_PRESETS["Emerald"])
        owner._theme_selections["dark"] = "Emerald"
        page.sync_theme_from_owner()
        self.assertEqual(page.theme_tokens, BUILTIN_PRESETS["Emerald"])
        self.assertEqual(page._active_preset_name, "Emerald")

        owner._theme_mode = "light"
        owner._tokens = dict(BUILTIN_PRESETS["Violet Light"])
        owner._theme_selections["light"] = "Violet Light"
        page.sync_theme_from_owner()
        self.assertEqual(page.theme_tokens, BUILTIN_PRESETS["Violet Light"])
        self.assertEqual(page._active_preset_name, "Violet Light")

        owner._theme_mode = "dark"
        owner._tokens = dict(BUILTIN_PRESETS["Emerald"])
        page.sync_theme_from_owner()
        self.assertEqual(page.theme_tokens, BUILTIN_PRESETS["Emerald"])
        page.close()

    def test_rainbow_preset_updates_live_preview(self):
        owner = ThemeEditorOwner()
        page = ThemeEditorPage(owner)
        page._select_preset("Blue")
        self.assertNotEqual(page.theme_tokens["bg"], THEMES["dark"]["bg"])
        self.assertNotEqual(page.theme_tokens["surface"], THEMES["dark"]["surface"])
        self.assertFalse(owner.previews, "live preview should be coalesced until the short debounce expires")
        page._flush_preview()
        self.assertTrue(owner.previews)
        self.assertEqual(owner.previews[-1][0], page.theme_tokens)
        self.assertTrue(owner.previews[-1][2], "palette changes should request a crossfade")
        self.assertEqual(owner.previews[-1][3], "Blue")
        page.close()


if __name__ == "__main__":
    unittest.main()
