from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from gui.workspace_pages import WorkspacePages, read_messages, scan_participants


class WorkspacePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.sample = self.folder / "channel_2026-12-19_20-00-00.txt"
        self.sample.write_text(
            "[2026-12-19 20:00:00] alpha: hello world\n"
            "[2026-12-19 20:00:03] beta: gg\n"
            "[2026-12-19 20:00:08] alpha: nice stream\n",
            encoding="utf-8",
        )
        self.owner = SimpleNamespace(
            _recordings_dir=lambda: self.folder,
            runner=SimpleNamespace(state="stopped"),
            rec_panel=SimpleNamespace(_active=set(), _all_files=[self.sample]),
            log_panel=SimpleNamespace(_entries=[]),
            open_workspace_recording=lambda path: None,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_parser_reads_timestamp_user_and_message(self):
        messages = read_messages(self.sample)
        self.assertEqual(len(messages), 3)
        self.assertEqual(messages[0].user, "alpha")
        self.assertEqual(messages[1].text, "gg")
        self.assertEqual(messages[2].stamp.second, 8)

    def test_parser_ignores_malformed_lines(self):
        self.sample.write_text(
            "[2026-12-19 20:00:00] alpha: valid\nnot a chat line\n"
            "[invalid timestamp] beta: invalid\n",
            encoding="utf-8",
        )
        self.assertEqual(len(read_messages(self.sample)), 1)

    def test_participant_profiles_aggregate_all_streams(self):
        second = self.folder / "another_stream.txt"
        second.write_text(
            "[2026-12-20 21:00:00] alpha: another day\n"
            "[2026-12-20 21:00:04] gamma: welcome\n",
            encoding="utf-8",
        )
        profiles = scan_participants(self.folder)
        alpha = profiles["alpha"]
        self.assertEqual(alpha["messages"], 3)
        self.assertEqual(len(alpha["streams"]), 2)
        self.assertEqual(alpha["first"].strftime("%Y-%m-%d"), "2026-12-19")
        self.assertEqual(alpha["last"].strftime("%Y-%m-%d"), "2026-12-20")

    def test_all_workspace_pages_construct(self):
        pages = WorkspacePages(self.owner)
        self.assertEqual(
            set(pages.pages),
            {"participants", "search", "reports", "archive"},
        )
        pages.refresh("reports")
        pages.refresh("archive")
        pages.refresh("search")
        pages.refresh("participants")
        self.assertEqual(pages.pages["reports"].file.count(), 1)
        self.assertEqual(pages.pages["archive"].metrics[0][0].text(), "1")
        for page in pages.pages.values():
            page.deleteLater()


if __name__ == "__main__":
    unittest.main()
