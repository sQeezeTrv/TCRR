import tempfile
import unittest
from pathlib import Path

from tui import _format_uptime, _recording_files


class TUITests(unittest.TestCase):
    def test_format_uptime(self):
        self.assertEqual(_format_uptime(7), "7с")
        self.assertEqual(_format_uptime(65), "1м 05с")
        self.assertEqual(_format_uptime(3661), "1ч 01м 01с")

    def test_format_uptime_clamps_negative_values(self):
        self.assertEqual(_format_uptime(-10), "0с")

    def test_recording_files_returns_only_txt_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chat = root / "channel_2026-12-18_12-00-00.txt"
            meta = root / "channel_2026-12-18_12-00-00.txt.meta.jsonl"
            other = root / "notes.log"
            chat.write_text("chat", encoding="utf-8")
            meta.write_text("{}", encoding="utf-8")
            other.write_text("log", encoding="utf-8")
            self.assertEqual(_recording_files(root), [chat])

    def test_recording_files_missing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_recording_files(Path(tmp) / "missing"), [])


if __name__ == "__main__":
    unittest.main()
