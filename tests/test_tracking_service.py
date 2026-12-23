
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from comets.services.tracking_service import TrackingService


class TrackingServiceTests(unittest.TestCase):

    @staticmethod
    def make_frame(object_x, texture):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        frame[190:250, object_x:object_x + 60] = texture

        return frame

    @staticmethod
    def make_lost_service():
        service = TrackingService()
        service.tracking = True
        service.tracker = Mock()
        service.tracker.update.return_value = (False, None)
        service.target_template = np.ones((20, 20), dtype=np.uint8)
        service.last_good_box = (100, 100, 20, 20)
        service.lost_since = 100.0
        service.tracking_confidence = 0.6
        return service

    def test_select_track_and_stop_target(self):
        rng = np.random.default_rng(42)

        texture = rng.integers(
            30,
            240,
            size=(60, 60, 3),
            dtype=np.uint8
        )

        service = TrackingService()
        service.set_box_size_mode("MEDIUM")

        first_frame = self.make_frame(100, texture)

        service.process_frame(first_frame)

        self.assertTrue(
            service.start_tracking(130, 220),
            "Target selection should succeed."
        )

        self.assertTrue(service.result.active)
        self.assertIsNotNone(service.result.box)

        # Move the target gradually across successive frames.
        for object_x in (104, 108, 112, 116, 120):
            frame = self.make_frame(object_x, texture)
            result = service.process_frame(frame)

        self.assertTrue(
            result.active,
            "Tracking should remain active."
        )

        self.assertIsNotNone(result.box)

        tracked_x, tracked_y, tracked_w, tracked_h = result.box

        tracked_center_x = tracked_x + tracked_w // 2
        tracked_center_y = tracked_y + tracked_h // 2

        self.assertLess(
            abs(tracked_center_x - 150),
            20,
            "Tracker should follow the moving object's horizontal position."
        )

        self.assertLess(
            abs(tracked_center_y - 220),
            20,
            "Tracker should remain near the object's vertical position."
        )

        self.assertGreaterEqual(result.confidence, 0.0)
        self.assertIsNotNone(service.target_template)

        service.stop_tracking()

        self.assertFalse(service.tracking)
        self.assertIsNone(service.target_template)
        self.assertIsNone(service.last_good_box)

    def test_temporary_target_loss_keeps_tracking_in_search_mode(self):
        service = self.make_lost_service()
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        with patch(
            "comets.services.tracking_service.time.monotonic",
            return_value=101.5
        ), patch.object(
            service, "_attempt_reacquire", return_value=(False, None, 0.25)
        ):
            result = service._update_tracking(frame)

        self.assertTrue(service.tracking)
        self.assertTrue(result.active)
        self.assertFalse(result.lost)
        self.assertEqual(result.status, "Searching for target")
        self.assertEqual(result.box, service.last_good_box)
        self.assertAlmostEqual(result.recovery_score, 0.25)

    def test_recovery_timeout_stops_tracking_and_reports_target_lost(self):
        service = self.make_lost_service()
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        with patch(
            "comets.services.tracking_service.time.monotonic",
            return_value=103.1
        ), patch.object(
            service, "_attempt_reacquire", return_value=(False, None, 0.10)
        ):
            result = service._update_tracking(frame)

        self.assertFalse(service.tracking)
        self.assertIsNone(service.tracker)
        self.assertIsNone(service.target_template)
        self.assertIsNone(service.last_good_box)
        self.assertFalse(result.active)
        self.assertTrue(result.lost)
        self.assertEqual(result.status, "Target lost")


if __name__ == "__main__":
    unittest.main()
