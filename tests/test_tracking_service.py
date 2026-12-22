
import unittest

import cv2
import numpy as np

from comets.services.tracking_service import TrackingService


class TrackingServiceTests(unittest.TestCase):

    @staticmethod
    def make_frame(object_x, texture):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        frame[190:250, object_x:object_x + 60] = texture

        return frame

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


if __name__ == "__main__":
    unittest.main()
