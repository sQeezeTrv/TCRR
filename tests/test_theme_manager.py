from __future__ import annotations

import os
import unittest

from gui.theme import THEMES
from gui.theme_manager import BUILTIN_PRESETS, COLOR_KEYS, contrast_ratio, theme_contrast_report, validate_theme


class ThemeManagerTests(unittest.TestCase):
    def test_builtin_presets_have_all_valid_tokens(self):
        self.assertEqual(set(COLOR_KEYS), set(THEMES["dark"]))
        for name, preset in BUILTIN_PRESETS.items():
            with self.subTest(name=name):
                clean = validate_theme(preset)
                self.assertEqual(set(clean), set(COLOR_KEYS))
                self.assertTrue(all(value.startswith("#") and len(value) == 7 for value in clean.values()))

    def test_validate_theme_rejects_missing_and_invalid_colors(self):
        with self.assertRaises(ValueError):
            validate_theme({"bg": "#000000"})
        invalid = dict(THEMES["dark"])
        invalid["accent"] = "purple"
        with self.assertRaises(ValueError):
            validate_theme(invalid)

    def test_validate_theme_returns_independent_normalized_copy(self):
        source = dict(THEMES["dark"])
        source["accent"] = "#ABCDEF"
        result = validate_theme(source)
        self.assertEqual(result["accent"], "#abcdef")
        result["accent"] = "#000000"
        self.assertEqual(source["accent"], "#ABCDEF")

    def test_contrast_ratio_and_report(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=2)
        report = theme_contrast_report(THEMES["dark"])
        self.assertEqual(set(report), {"text", "muted", "accent"})
        self.assertTrue(all(value > 1 for value in report.values()))

    def test_rainbow_presets_are_available_and_valid(self):
        expected = {"Red", "Orange", "Yellow", "Blue", "Indigo", "Violet"}
        self.assertTrue(expected.issubset(BUILTIN_PRESETS))
        self.assertIn("Emerald", BUILTIN_PRESETS)
        self.assertEqual(set(validate_theme(BUILTIN_PRESETS["Emerald"])), set(COLOR_KEYS))
        self.assertNotIn("Green", BUILTIN_PRESETS)
        self.assertIn("Green Light", BUILTIN_PRESETS)
        self.assertIn("Midnight Purple Light", BUILTIN_PRESETS)
        self.assertEqual(set(validate_theme(BUILTIN_PRESETS["Midnight Purple Light"])), set(COLOR_KEYS))
        violet_light = BUILTIN_PRESETS["Violet Light"]["accent"]
        violet_rgb = tuple(int(violet_light[index:index + 2], 16) for index in (1, 3, 5))
        self.assertGreater(violet_rgb[0], violet_rgb[2], "Violet Light should lean pink, not blue-purple")
        self.assertNotEqual(violet_light, BUILTIN_PRESETS["Midnight Purple Light"]["accent"])
        names = list(BUILTIN_PRESETS)
        first_light = next(i for i, name in enumerate(names) if name == "Clean Light")
        self.assertTrue(all("Light" not in name and name != "Clean Light" for name in names[:first_light]))
        self.assertTrue(all("Light" in name or name == "Clean Light" for name in names[first_light:]))
        for name in expected:
            with self.subTest(name=name):
                self.assertEqual(set(validate_theme(BUILTIN_PRESETS[name])), set(COLOR_KEYS))
                self.assertIn(f"{name} Light", BUILTIN_PRESETS)
                self.assertEqual(set(validate_theme(BUILTIN_PRESETS[f"{name} Light"])), set(COLOR_KEYS))
                self.assertNotEqual(BUILTIN_PRESETS[name]["bg"], THEMES["dark"]["bg"])
                self.assertNotEqual(BUILTIN_PRESETS[name]["surface"], THEMES["dark"]["surface"])
                self.assertNotEqual(BUILTIN_PRESETS[name]["bg"], BUILTIN_PRESETS[f"{name} Light"]["bg"])
                self.assertGreaterEqual(theme_contrast_report(BUILTIN_PRESETS[f"{name} Light"])["accent"], 4.5)
                self.assertGreaterEqual(theme_contrast_report(BUILTIN_PRESETS[f"{name} Light"])["muted"], 4.5)


if __name__ == "__main__":
    unittest.main()
