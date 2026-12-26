import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from comets.services.camera_service import CameraService, _StreamWorker


class CameraStreamWorkerTests(unittest.TestCase):

    def run_until_retry_stops(self, worker):
        worker._wait_before_retry = Mock(side_effect=lambda _seconds: worker.stop())
        statuses = []
        worker.status_changed.connect(statuses.append)
        worker.run()
        return statuses


    def test_wide_camera_frame_delivery_is_rate_limited(self):
        worker = _StreamWorker("rtsp://camera", "wide")

        self.assertTrue(worker._should_emit_frame(now=1.0))
        self.assertFalse(worker._should_emit_frame(now=1.02))
        self.assertTrue(worker._should_emit_frame(now=1.09))

    def test_telephoto_preview_emits_every_decoded_frame(self):
        wide = _StreamWorker("rtsp://wide", "wide")
        tele = _StreamWorker("rtsp://tele", "telephoto")

        self.assertAlmostEqual(wide._frame_interval, 1.0 / 12)
        self.assertEqual(tele._frame_interval, 0.0)
        self.assertTrue(tele._should_emit_frame(now=1.0))
        self.assertTrue(tele._should_emit_frame(now=1.01))

    def test_service_stop_waits_for_workers_and_clears_stopped_references(self):
        service = CameraService()
        wide = Mock()
        tele = Mock()
        wide.isRunning.return_value = True
        tele.isRunning.return_value = True
        wide.wait.return_value = True
        tele.wait.return_value = True
        service._wide_worker = wide
        service._tele_worker = tele
        statuses = []
        service.status_changed.connect(statuses.append)

        self.assertTrue(service.stop())

        wide.stop.assert_called_once_with()
        tele.stop.assert_called_once_with()
        wide.wait.assert_called_once_with(7000)
        tele.wait.assert_called_once_with(7000)
        self.assertIsNone(service._wide_worker)
        self.assertIsNone(service._tele_worker)
        self.assertEqual(statuses[-1], "Camera stopped")

    def test_service_stop_retains_worker_that_times_out(self):
        service = CameraService()
        wide = Mock()
        wide.isRunning.side_effect = [True, True, True]
        wide.wait.return_value = False
        service._wide_worker = wide
        statuses = []
        service.status_changed.connect(statuses.append)

        self.assertFalse(service.stop())

        wide.stop.assert_called_once_with()
        wide.wait.assert_called_once_with(7000)
        self.assertIs(service._wide_worker, wide)
        self.assertIn("shutdown timed out", statuses[-1].lower())

    def test_request_stop_signals_both_workers_without_waiting(self):
        service = CameraService()
        wide = Mock()
        tele = Mock()
        wide.isRunning.return_value = True
        tele.isRunning.return_value = True
        service._wide_worker = wide
        service._tele_worker = tele

        service.request_stop()

        wide.stop.assert_called_once_with()
        tele.stop.assert_called_once_with()
        wide.wait.assert_not_called()
        tele.wait.assert_not_called()

    def test_is_stopped_clears_references_only_after_workers_exit(self):
        service = CameraService()
        wide = Mock()
        tele = Mock()
        wide.isRunning.side_effect = [True, False]
        tele.isRunning.side_effect = [False]
        service._wide_worker = wide
        service._tele_worker = tele

        self.assertFalse(service.is_stopped())
        self.assertIs(service._wide_worker, wide)
        self.assertIsNone(service._tele_worker)

        self.assertTrue(service.is_stopped())
        self.assertIsNone(service._wide_worker)
        self.assertIsNone(service._tele_worker)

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
        ) as video_capture:
            statuses = self.run_until_retry_stops(worker)

        video_capture.assert_called_once_with(
            "rtsp://camera",
            cv2.CAP_FFMPEG,
            [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 3000,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, 1000,
            ],
        )
        capture.release.assert_called_once_with()
        self.assertIn(
            "Wide camera unavailable. Retrying...",
            statuses,
        )
        self.assertEqual(statuses[-1], "Wide camera stopped")


if __name__ == "__main__":
    unittest.main()
