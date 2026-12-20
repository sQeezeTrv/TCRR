import json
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



    def test_tracks_recording_lifecycle_from_structured_events(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fake-tcrr"
            started = json.dumps({"type": "recording_started", "filename": "structured.txt"})
            stopped = json.dumps({"type": "recording_stopped", "filename": "structured.txt"})
            binary.write_text(
                "#!/usr/bin/env python3\n"
                "import time\n"
                f"print('TCRR_EVENT:{started}', flush=True)\n"
                "time.sleep(0.2)\n"
                f"print('TCRR_EVENT:{stopped}', flush=True)\n"
                "time.sleep(0.4)\n",
                encoding="utf-8",
            )
            binary.chmod(0o755)
            runner = RustBotRunner()
            with patch("core.rust_runner.find_rust_binary", return_value=binary):
                self.assertTrue(runner.start(None))
                deadline = time.monotonic() + 2.0
                while runner.recording_count == 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(runner.recording_count, 1)
                while runner.recording_count != 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(runner.recording_count, 0)
                runner.join(timeout=2.0)
            self.assertEqual(runner.last_exit_code, 0)

    def test_tracks_runtime_status_from_structured_events(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fake-tcrr"
            events = [
                json.dumps({"type": "runtime_status", "status": "connecting"}),
                json.dumps({"type": "runtime_status", "status": "connected"}),
                json.dumps({"type": "runtime_status", "status": "reconnecting"}),
            ]
            binary.write_text(
                "#!/usr/bin/env python3\\n"
                "import time\\n"
                + "".join(
                    f"print('TCRR_EVENT:{event}', flush=True)\\ntime.sleep(0.25)\\n"
                    for event in events
                ),
                encoding="utf-8",
            )
            binary.chmod(0o755)
            runner = RustBotRunner()
            with patch("core.rust_runner.find_rust_binary", return_value=binary):
                self.assertTrue(runner.start(None))
                deadline = time.monotonic() + 2.0
                for expected in ("connecting", "connected", "reconnecting"):
                    while runner.runtime_status != expected and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(runner.runtime_status, expected)
                runner.join(timeout=2.0)
            self.assertEqual(runner.runtime_status, "stopped")
            self.assertEqual(runner.last_exit_code, 0)

    def test_tracks_recording_stop_when_hashing_fails(self):
        while True:
            try:
                log_queue.get_nowait()
            except queue.Empty:
                break

        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fake-tcrr"
            binary.write_text(
                "#!/usr/bin/env python3\n"
                "import time\n"
                "print('Запись начата: sample.txt', flush=True)\n"
                "time.sleep(0.2)\n"
                "print('Запись остановлена: sample.txt | ошибка хэша: permission denied', flush=True)\n"
                "time.sleep(0.5)\n",
                encoding="utf-8",
            )
            binary.chmod(0o755)
            runner = RustBotRunner()
            with patch("core.rust_runner.find_rust_binary", return_value=binary):
                self.assertTrue(runner.start(None))
                deadline = time.monotonic() + 2.0
                received = []
                while time.monotonic() < deadline:
                    try:
                        line = log_queue.get(timeout=0.05)[1]
                        received.append(line)
                    except queue.Empty:
                        pass
                    if any("ошибка хэша" in line for line in received):
                        break

                self.assertTrue(any("ошибка хэша" in line for line in received))
                self.assertEqual(runner.recording_count, 0)
                self.assertTrue(runner.is_running)
                runner.join(timeout=2.0)

            self.assertEqual(runner.last_exit_code, 0)


if __name__ == "__main__":
    unittest.main()
