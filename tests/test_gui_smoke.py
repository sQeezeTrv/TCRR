"""Smoke tests for the modular GUI entry points.

Run with: python -m unittest discover -v
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

import core
from gui.helpers import muted_label
from gui.main_window import MainWindow
from gui.controllers.bot_controller import BotControlMixin
from gui.controllers.tray_controller import TrayMixin
from gui.recordings_panel import RecordingsPanel


class GuiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_helper_is_importable_and_creates_label(self):
        label = muted_label("smoke test")
        self.assertEqual(label.text(), "smoke test")
        label.deleteLater()

    def test_recordings_panel_constructs(self):
        panel = RecordingsPanel()
        self.assertIsInstance(panel, QWidget)
        panel.close()
        panel.deleteLater()

    def test_main_window_and_core_import(self):
        self.assertTrue(callable(MainWindow))
        self.assertTrue(issubclass(MainWindow, BotControlMixin))
        self.assertTrue(issubclass(MainWindow, TrayMixin))
        self.assertTrue(hasattr(core, "Settings"))


if __name__ == "__main__":
    unittest.main()
