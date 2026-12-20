import os
import queue
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core import log_queue
from core.rust_runner import RustBotRunner


class RustBotRunnerTests(unittest.TestCase):
    def test_reads_rust_logs_and_tracks_recording_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fake-tcrr"
            binary.write_text(
                "#!/usr/bin/env python3\n"
                "import time\n"
                "print('Запись начата: sample.txt', flush=True)\n"
                "time.sleep(0.35)\n"
                "print('Запись остановлена: sample.txt | SHA256: " + "a" * 64
                + " | MD5: " + "b" * 32 + "', flush=True)\n",
                encoding="utf-8",
            )
            binary.chmod(0o755)
            runner = RustBotRunner()
            with patch("core.rust_runner.find_rust_binary", return_value=binary):
                self.assertTrue(runner.start(None))
                deadline = time.monotonic() + 2.0
                while runner.recording_count == 0 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(runner.recording_count, 1)
                while runner.is_running and time.monotonic() < deadline:
                    time.sleep(0.02)
                runner.reap()

            self.assertEqual(runner.last_exit_code, 0)
            self.assertEqual(runner.recording_count, 0)
            received = []
            while True:
                try:
                    received.append(log_queue.get_nowait()[1])
                except queue.Empty:
                    break
            self.assertTrue(any("Запись начата: sample.txt" in line for line in received))
            self.assertTrue(any("SHA256:" in line for line in received))


if __name__ == "__main__":
    unittest.main()
