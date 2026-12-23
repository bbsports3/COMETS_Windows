import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from comets.services.camera_service import _StreamWorker


class CameraStreamWorkerTests(unittest.TestCase):

    def run_until_retry_stops(self, worker):
        worker._wait_before_retry = Mock(side_effect=lambda _seconds: worker.stop())
        statuses = []
        worker.status_changed.connect(statuses.append)
        worker.run()
        return statuses

    def test_read_exceptions_release_capture_and_retry_without_crashing(self):
        errors = (
            RuntimeError("simulated RTSP read failure"),
            cv2.error("simulated OpenCV read failure"),
        )

        for error in errors:
            with self.subTest(error=type(error).__name__):
                capture = Mock()
                capture.isOpened.return_value = True
                capture.read.side_effect = error

                worker = _StreamWorker("rtsp://camera", "wide")

                with patch(
                    "comets.services.camera_service.cv2.VideoCapture",
                    return_value=capture,
                ):
                    statuses = self.run_until_retry_stops(worker)

                capture.release.assert_called_once_with()
                self.assertTrue(
                    any("camera error" in status for status in statuses)
                )
                self.assertEqual(
                    statuses[-1],
                    "Wide camera stopped",
                )

    def test_frame_conversion_exceptions_release_capture_and_retry(self):
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.return_value = (
            True,
            np.zeros((8, 8, 3), dtype=np.uint8),
        )

        worker = _StreamWorker("rtsp://camera", "telephoto")

        with patch(
            "comets.services.camera_service.cv2.VideoCapture",
            return_value=capture,
        ), patch(
            "comets.services.camera_service.cv2.cvtColor",
            side_effect=cv2.error("simulated frame conversion failure"),
        ):
            statuses = self.run_until_retry_stops(worker)

        capture.release.assert_called_once_with()
        self.assertTrue(
            any("simulated frame conversion failure" in status
                for status in statuses)
        )
        self.assertEqual(statuses[-1], "Telephoto camera stopped")

    def test_video_capture_open_exception_does_not_terminate_worker(self):
        worker = _StreamWorker("rtsp://camera", "wide")

        with patch(
            "comets.services.camera_service.cv2.VideoCapture",
            side_effect=RuntimeError("simulated camera open failure"),
        ):
            statuses = self.run_until_retry_stops(worker)

        self.assertTrue(
            any("simulated camera open failure" in status
                for status in statuses)
        )
        self.assertEqual(statuses[-1], "Wide camera stopped")

    def test_unopened_camera_releases_and_retries(self):
        capture = Mock()
        capture.isOpened.return_value = False
        worker = _StreamWorker("rtsp://camera", "wide")

        with patch(
            "comets.services.camera_service.cv2.VideoCapture",
            return_value=capture,
        ):
            statuses = self.run_until_retry_stops(worker)

        capture.release.assert_called_once_with()
        self.assertIn(
            "Wide camera unavailable. Retrying...",
            statuses,
        )
        self.assertEqual(statuses[-1], "Wide camera stopped")


if __name__ == "__main__":
    unittest.main()
