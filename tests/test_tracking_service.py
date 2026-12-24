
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


    @staticmethod
    def make_appearance_service():
        service = TrackingService()
        service.tracking = True
        service.tracker = Mock()
        service.tracker.update.return_value = (True, (110, 100, 20, 20))
        service.target_template = np.ones((20, 20), dtype=np.uint8)
        service.last_good_box = (100, 100, 20, 20)
        service.tracking_confidence = 0.8
        return service

    def test_three_weak_appearance_matches_keep_tracking_before_recovery(self):
        service = self.make_appearance_service()
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        with patch.object(
            service, "_check_target_appearance", return_value=0.10
        ), patch.object(
            service, "_attempt_reacquire", return_value=(False, None, 0.20)
        ) as reacquire:
            for failure_count in range(1, 4):
                with patch(
                    "comets.services.tracking_service.time.monotonic",
                    return_value=100.0 + failure_count
                ):
                    result = service._update_tracking(frame)

                self.assertTrue(service.tracking)
                self.assertTrue(result.active)
                self.assertEqual(result.status, "Tracking")
                self.assertEqual(service.appearance_failures, failure_count)

            self.assertEqual(reacquire.call_count, 0)

            with patch(
                "comets.services.tracking_service.time.monotonic",
                return_value=104.0
            ):
                result = service._update_tracking(frame)

        self.assertTrue(service.tracking)
        self.assertTrue(result.active)
        self.assertEqual(result.status, "Searching for target")
        self.assertEqual(service.appearance_failures, 4)
        reacquire.assert_called_once_with(frame)

    def test_good_appearance_match_resets_consecutive_failure_count(self):
        service = self.make_appearance_service()
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        with patch.object(
            service, "_check_target_appearance",
            side_effect=(0.10, 0.10, 0.90, 0.10)
        ), patch.object(
            service, "_attempt_reacquire", return_value=(False, None, 0.20)
        ) as reacquire:
            for now in (101.0, 102.0, 103.0, 104.0):
                with patch(
                    "comets.services.tracking_service.time.monotonic",
                    return_value=now
                ):
                    result = service._update_tracking(frame)

        self.assertTrue(service.tracking)
        self.assertTrue(result.active)
        self.assertEqual(result.status, "Tracking")
        self.assertEqual(service.appearance_failures, 1)
        reacquire.assert_not_called()



    def test_invalid_tracker_boxes_trigger_recovery_without_replacing_last_good_box(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)

        invalid_boxes = (
            (-1, 100, 20, 20),
            (630, 100, 20, 20),
            (100, 470, 20, 20),
            (100, 100, 0, 20),
            (float("nan"), 100, 20, 20),
            (float("inf"), 100, 20, 20),
            (100, 100, float("nan"), 20),
            (100, 100, 20),
            None,
        )

        for invalid_box in invalid_boxes:
            with self.subTest(box=invalid_box):
                service = self.make_appearance_service()
                service.tracker.update.return_value = (True, invalid_box)
                original_box = service.last_good_box

                with patch.object(
                    service, "_check_target_appearance", return_value=0.90
                ) as appearance, patch.object(
                    service, "_attempt_reacquire",
                    return_value=(False, None, 0.20)
                ) as reacquire, patch(
                    "comets.services.tracking_service.time.monotonic",
                    return_value=101.0
                ):
                    result = service._update_tracking(frame)

                appearance.assert_not_called()
                reacquire.assert_called_once_with(frame)
                self.assertTrue(result.active)
                self.assertEqual(result.status, "Searching for target")
                self.assertEqual(service.last_good_box, original_box)
                self.assertEqual(result.box, original_box)


    def test_tracker_update_exceptions_trigger_recovery_without_crashing(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        update_errors = (
            cv2.error("simulated OpenCV tracker failure"),
            RuntimeError("simulated tracker runtime failure"),
        )

        for error in update_errors:
            with self.subTest(error=type(error).__name__):
                service = self.make_appearance_service()
                original_box = service.last_good_box
                service.tracker.update.side_effect = error

                with patch.object(
                    service, "_attempt_reacquire",
                    return_value=(False, None, 0.20)
                ) as reacquire, patch(
                    "comets.services.tracking_service.time.monotonic",
                    return_value=101.0
                ):
                    result = service._update_tracking(frame)

                reacquire.assert_called_once_with(frame)
                self.assertTrue(service.tracking)
                self.assertTrue(result.active)
                self.assertEqual(result.status, "Searching for target")
                self.assertEqual(service.last_good_box, original_box)
                self.assertEqual(result.box, original_box)


    def test_reacquisition_search_expands_until_full_frame(self):
        service = self.make_lost_service()
        frame = np.zeros((2000, 2000, 3), dtype=np.uint8)
        search_shapes = []

        def record_search(search, template, method):
            search_shapes.append(search.shape[:2])
            return np.array([[0.10]], dtype=np.float32)

        with patch(
            "comets.services.tracking_service.cv2.matchTemplate",
            side_effect=record_search
        ), patch(
            "comets.services.tracking_service.time.monotonic",
            side_effect=(100.0, 101.5, 103.0)
        ):
            for _ in range(3):
                recovered, _, _ = service._attempt_reacquire(frame)
                self.assertFalse(recovered)

        self.assertLess(search_shapes[0][0], search_shapes[1][0])
        self.assertLess(search_shapes[1][0], search_shapes[2][0])
        self.assertLess(search_shapes[0][1], search_shapes[1][1])
        self.assertLess(search_shapes[1][1], search_shapes[2][1])
        self.assertEqual(search_shapes[2], (2000, 2000))


    def test_reacquisition_is_rejected_when_new_tracker_initialization_fails(self):
        service = self.make_lost_service()
        original_tracker = service.tracker
        candidate_tracker = Mock()
        candidate_tracker.init.return_value = False
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        original_box = service.last_good_box

        with patch.object(
            service, "create_tracker", return_value=candidate_tracker
        ), patch(
            "comets.services.tracking_service.cv2.matchTemplate",
            return_value=np.array([[0.95]], dtype=np.float32)
        ):
            recovered, new_box, score = service._attempt_reacquire(frame)

        self.assertFalse(recovered)
        self.assertIsNone(new_box)
        self.assertAlmostEqual(score, 0.95)
        self.assertIs(service.tracker, original_tracker)
        self.assertEqual(service.last_good_box, original_box)
        candidate_tracker.init.assert_called_once_with(
            frame, (0, 0, 20, 20)
        )



if __name__ == "__main__":
    unittest.main()
