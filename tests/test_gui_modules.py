"""Small deterministic tests for extracted GUI utility modules."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

from gui.external_editors import _desktop_argv, _desktop_entry
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget, QTreeWidget
from gui.log_panel import LogPanel
from gui.recordings_panel import RecordingsPanel
from gui.theme import THEMES

from gui.chat_metadata import ChatMeta
from gui.settings_panel import build_settings_panel
from gui.dashboard import Dashboard
from gui.stream_stats import StreamStatsPanel
from gui.main_window import MainWindow
from gui.controllers.bot_controller import BotControlMixin
from gui.controllers.tray_controller import TrayMixin


class ExternalEditorTests(unittest.TestCase):
    def test_desktop_argv_replaces_file_field(self):
        path = Path("/tmp/chat log.txt")
        self.assertEqual(_desktop_argv("kate --new %f", path), ["kate", "--new", str(path)])

    def test_desktop_argv_appends_path_when_no_field_is_present(self):
        path = Path("/tmp/chat.txt")
        self.assertEqual(_desktop_argv("code --reuse-window", path), ["code", "--reuse-window", str(path)])

    def test_desktop_entry_reads_application_section(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "editor.desktop"
            path.write_text("[Desktop Entry]\nType=Application\nName=Example Editor\nExec=example %f\n",
                            encoding="utf-8")
            data = _desktop_entry(path)
        self.assertEqual(data["Name"], "Example Editor")
        self.assertEqual(data["Exec"], "example %f")

    def test_chat_meta_reads_sidecar_records(self):
        with tempfile.TemporaryDirectory() as folder:
            sidecar = Path(folder) / "recording.meta.jsonl"
            sidecar.write_text(
                json.dumps({"t": "user", "nick": "Tester", "color": "#123456"}) + "\n"
                + json.dumps({"t": "badges", "sets": {"subscriber": {"1": "badge.png"}}}) + "\n",
                encoding="utf-8",
            )
            with patch("gui.chat_metadata.core.meta_path_for", return_value=sidecar):
                meta = ChatMeta()
                meta.reset(Path(folder) / "recording.txt")
                self.assertTrue(meta.poll())
        self.assertIn("tester", meta.users)
        self.assertEqual(meta.sets["subscriber"]["1"], "badge.png")



class _SettingsOwner:
    def __init__(self):
        self.rec_panel = QWidget()

    def _on_field_changed(self, *_): pass
    def _set_invalid(self, *_): pass
    def _on_lookup(self, *_): pass
    def _recordings_dir(self): return Path("chat_logs")
    def _on_browse_dir(self, *_): pass
    def _open_auth(self, *_): pass
    def _on_save(self, *_): pass
    def _on_start(self, *_): pass
    def _on_stop(self, *_): pass


class GuiStructureTests(unittest.TestCase):
    def test_moments_feature_is_removed(self):
        gui_dir = Path(__file__).resolve().parents[1] / "gui"
        self.assertFalse((gui_dir / "moments.py").exists())
        source = (gui_dir / "main_window.py").read_text(encoding="utf-8").lower()
        self.assertNotIn("moments", source)
        self.assertNotIn("момент", source)

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_panel_builder_constructs_widget(self):
        owner = _SettingsOwner()
        panel = build_settings_panel(owner)
        self.assertIsInstance(panel, QWidget)
        self.assertIn("TWITCH_CLIENT_ID", owner.edits)
        self.assertIn("TWITCH_OWNER_ID", owner.edits)
        self.assertIn("TWITCH_STREAM_POLL_SEC", owner.spins)
        self.assertEqual(set(owner.settings_cards), {"app", "accounts", "recording", "auth"})
        self.assertEqual(set(owner.settings_pages), {"app", "accounts", "recording", "auth"})
        self.assertIsInstance(owner.settings_stack, QTabWidget)
        self.assertEqual(owner.settings_stack.count(), 4)
        self.assertEqual([owner.settings_stack.tabText(i) for i in range(4)],
                         ["Приложение", "Аккаунты", "Запись", "Авторизация"])
        self.assertTrue(all(owner.settings_cards[key].maximumWidth() > 900
                            for key in ("app", "accounts", "recording", "auth")))
        for index, key in enumerate(("app", "accounts", "recording", "auth")):
            self.assertIsInstance(owner.settings_pages[key], QWidget)
            self.assertIs(owner.settings_stack.widget(index), owner.settings_pages[key])
        panel.deleteLater()

    def test_client_id_row_hides_for_shared_and_restores_custom_value(self):
        owner = _SettingsOwner()
        panel = build_settings_panel(owner)
        client_id = owner.edits["TWITCH_CLIENT_ID"]
        owner.app_mode_combo.setCurrentIndex(owner.app_mode_combo.findData("custom"))
        client_id.setText("my-private-client-id")
        owner.app_mode_combo.setCurrentIndex(owner.app_mode_combo.findData("shared"))
        self.assertTrue(client_id.isHidden())
        self.assertEqual(client_id.text(), "o9mw0s6dcuf2t50fgqkbj51cgv7lm3")
        owner.app_mode_combo.setCurrentIndex(owner.app_mode_combo.findData("custom"))
        self.assertFalse(client_id.isHidden())
        self.assertEqual(client_id.text(), "my-private-client-id")
        panel.deleteLater()

    def test_dashboard_constructs_and_updates(self):
        owner = SimpleNamespace(
            _on_start=lambda: None, _on_stop=lambda: None,
            show_log=lambda: None, show_recordings=lambda: None,
        )
        dashboard = Dashboard(owner)
        dashboard.update_data(
            state="running", uptime="00:01:02", recording_count=1,
            files_count=3, setup_ready=True, account="channel",
            auth_text="Бот и владелец подключены", viewer_text="42",
            recent=[(20, "Описание события " + "подробности " * 20)],
        )
        self.assertEqual(dashboard.cards["viewers"].text(), "42")
        self.assertEqual(dashboard.cards["files"].text(), "3")
        dashboard.update_data(
            state="running", uptime="00:01:03", recording_count=1,
            files_count=3, setup_ready=True, account="channel",
            auth_text="Авторизован", viewer_text="42",
            recent=[(20, "Описание события " + "подробности " * 20)],
            runtime_status="connecting",
        )
        self.assertEqual(dashboard.status_value.text(), "● Подключение к Twitch…")
        self.assertEqual(dashboard.status_value.property("state"), "waiting")
        dashboard.update_data(
            state="running", uptime="00:01:04", recording_count=1,
            files_count=3, setup_ready=True, account="channel",
            auth_text="Авторизован", viewer_text="42",
            recent=[(20, "Описание события " + "подробности " * 20)],
            runtime_status="connected",
        )
        self.assertEqual(dashboard.status_value.text(), "● Twitch подключён")
        self.assertEqual(dashboard.status_value.property("state"), "running")
        self.assertTrue(dashboard.recent.text().startswith("Описание события"))
        self.assertLessEqual(len(dashboard.recent.text()), 84)
        self.assertNotIn("…", dashboard.recent.text())
        self.assertEqual(
            Dashboard._compact_event("Файл .env не найден. Откройте настройки и нажмите «Сохранить»."),
            "Файл .env не найден",
        )
        self.assertEqual(
            Dashboard._compact_event("Подключение к Twitch успешно установлено. Дополнительные сведения."),
            "Подключение к Twitch установлено",
        )
        dashboard.deleteLater()

    def test_stream_stats_has_sections_and_chart(self):
        panel = StreamStatsPanel()
        self.assertEqual(panel.sections.count(), 4)
        self.assertEqual(
            [panel.sections.tabText(i) for i in range(4)],
            ["Обзор", "Зрители", "Чат", "История"],
        )
        panel.chart.set_samples([
            {"at": 100, "viewers": 4},
            {"at": 130, "viewers": 9},
            {"at": 160, "viewers": 6},
        ])
        self.assertEqual(len(panel.chart._samples), 3)
        self.assertEqual(panel.chart._samples[1][1], 9)
        panel.deleteLater()

    def test_log_theme_rerender_is_batched(self):
        panel = LogPanel()
        panel.show()
        for index in range(260):
            panel.append(20, f"message {index}")
        panel.set_tokens(THEMES["dark"])
        self.assertTrue(panel._render_timer.isActive())
        self.assertEqual(panel.view.toPlainText(), "")
        while panel._render_timer.isActive():
            panel._render_batch()
        rendered = panel.view.toPlainText()
        self.assertIn("message 0", rendered)
        self.assertIn("message 259", rendered)
        panel.deleteLater()

    def test_recordings_theme_update_does_not_rescan_archive(self):
        owner = SimpleNamespace(
            _t={}, reader=SimpleNamespace(set_tokens=lambda tokens: None),
            _windows=[], tree=QTreeWidget(), _active=set(),
        )
        with patch.object(RecordingsPanel, "refresh") as refresh:
            RecordingsPanel.set_tokens(owner, THEMES["dark"])
        refresh.assert_not_called()
        owner.tree.deleteLater()

    def test_main_window_uses_control_mixins(self):
        self.assertTrue(issubclass(MainWindow, BotControlMixin))
        self.assertTrue(issubclass(MainWindow, TrayMixin))


if __name__ == "__main__":
    unittest.main()
