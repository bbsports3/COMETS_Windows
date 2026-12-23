import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication

from comets.services.recording_service import RecordingService


class RecordingServiceTests(unittest.TestCase):
    def test_builds_independent_stream_copy_commands_for_both_cameras(self):
        with tempfile.TemporaryDirectory() as folder:
            service = RecordingService(
                ffmpeg_path="ffmpeg-test",
                recordings_dir=folder,
            )
            jobs = service.build_commands(
                "BOTH",
                "rtsp://dwarf/ch1/stream0",
                "rtsp://dwarf/ch0/stream0",
                timestamp="2026-12-23_12-00-00",
            )

            self.assertEqual(len(jobs), 2)
            self.assertTrue(jobs[0][1].endswith("_WIDE.mp4"))
            self.assertTrue(jobs[1][1].endswith("_NARROW.mp4"))
            for command, _output in jobs:
                self.assertIn("-rtsp_transport", command)
                self.assertIn("tcp", command)
                self.assertIn("-c:v", command)
                self.assertIn("copy", command)
                self.assertIn("-movflags", command)
                self.assertIn("+faststart", command)
                self.assertNotIn("libx264", command)

    def test_builds_only_requested_camera(self):
        with tempfile.TemporaryDirectory() as folder:
            service = RecordingService("ffmpeg-test", folder)
            wide = service.build_commands(
                "WIDE", "rtsp://wide", "rtsp://narrow", "stamp"
            )
            narrow = service.build_commands(
                "NARROW", "rtsp://wide", "rtsp://narrow", "stamp"
            )
            self.assertEqual(len(wide), 1)
            self.assertTrue(wide[0][1].endswith("_WIDE.mp4"))
            self.assertEqual(len(narrow), 1)
            self.assertTrue(narrow[0][1].endswith("_NARROW.mp4"))

    def test_rejects_invalid_source_and_missing_selected_url(self):
        with tempfile.TemporaryDirectory() as folder:
            service = RecordingService("ffmpeg-test", folder)
            with self.assertRaises(ValueError):
                service.build_commands("TELE", "rtsp://wide", "rtsp://narrow")
            with self.assertRaises(ValueError):
                service.build_commands("BOTH", "rtsp://wide", "")

    def test_start_and_stop_run_ffmpeg_outside_calling_thread(self):
        class FakeProcess:
            def __init__(self, command, **kwargs):
                self.command = command
                self.stdin = io.BytesIO()
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def terminate(self):
                self.returncode = 0

            def kill(self):
                self.returncode = -9

        with tempfile.TemporaryDirectory() as folder:
            service = RecordingService("ffmpeg-test", folder)
            created = []

            def popen(command, **kwargs):
                process = FakeProcess(command, **kwargs)
                created.append(process)
                return process

            with patch(
                "comets.services.recording_service.subprocess.Popen",
                side_effect=popen,
            ):
                self.assertTrue(service.start(
                    "BOTH", "rtsp://wide", "rtsp://narrow"
                ))
                deadline = time.monotonic() + 3
                while service.state == "STARTING" and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(service.state, "RECORDING")
                self.assertEqual(len(created), 2)
                self.assertTrue(service.stop())
                self.assertTrue(service.wait(3))

            self.assertEqual(service.state, "IDLE")
            self.assertEqual(len(created), 2)
            self.assertTrue(all(b"q\n" in p.stdin.getvalue() for p in created))

    def test_startup_failure_returns_to_idle_and_reports_error(self):
        class ExitedProcess:
            stdin = io.BytesIO()
            returncode = 2

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                return self.returncode

        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as folder:
            service = RecordingService("ffmpeg-test", folder)
            errors = []
            service.error_occurred.connect(errors.append)

            with patch(
                "comets.services.recording_service.subprocess.Popen",
                return_value=ExitedProcess(),
            ):
                self.assertTrue(service.start(
                    "WIDE", "rtsp://wide", "rtsp://narrow"
                ))
                self.assertTrue(service.wait(3))
                app.processEvents()

            self.assertEqual(service.state, "IDLE")
            self.assertTrue(errors)
            self.assertIn("exited during startup", errors[0])


if __name__ == "__main__":
    unittest.main()
