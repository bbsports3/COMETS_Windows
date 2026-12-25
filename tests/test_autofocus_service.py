import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QImage

from comets.services.autofocus_service import AutofocusService, focus_sharpness


class FakeCamera(QObject):
    tele_frame_ready = Signal(QImage)


class FakeTelescope(QObject):
    focus_position_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.position = 100
        self.commands = []

    def is_connected(self):
        return True

    @property
    def latest_focus_position(self):
        return self.position

    def camera_focus_step(self, direction):
        self.commands.append(direction)
        return True


class AutofocusMetricTests(unittest.TestCase):
    @staticmethod
    def _image(array):
        height, width = array.shape
        image = QImage(
            array.data,
            width,
            height,
            width,
            QImage.Format.Format_Grayscale8,
        )
        return image.copy()

    def test_flat_image_has_no_focus_detail(self):
        image = self._image(np.zeros((120, 160), dtype=np.uint8))
        self.assertEqual(focus_sharpness(image), 0.0)

    def test_detailed_image_has_positive_sharpness(self):
        pattern = np.indices((120, 160)).sum(axis=0) % 2
        image = self._image((pattern * 255).astype(np.uint8))
        self.assertGreater(focus_sharpness(image), 1.0)

    def test_null_image_is_rejected(self):
        self.assertEqual(focus_sharpness(QImage()), 0.0)

    def test_single_sharp_region_does_not_dominate_scene_focus_score(self):
        image = np.zeros((120, 160), dtype=np.uint8)
        pattern = (np.indices((24, 32)).sum(axis=0) % 2 * 255).astype(np.uint8)
        image[24:48, 32:64] = pattern
        score = focus_sharpness(self._image(image))
        self.assertLess(score, 1.0)

    def test_detail_across_scene_produces_positive_focus_score(self):
        pattern = (np.indices((120, 160)).sum(axis=0) % 2 * 255).astype(np.uint8)
        score = focus_sharpness(self._image(pattern))
        self.assertGreater(score, 1.0)


class AutofocusSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.telescope = FakeTelescope()
        self.camera = FakeCamera()
        self.service = AutofocusService(self.telescope, self.camera)
        self.service._running = True
        self.service._latest_image = QImage(64, 64, QImage.Format.Format_Grayscale8)

    def tearDown(self):
        self.service.cancel()

    def test_start_initializes_missing_focus_position_with_one_near_step(self):
        service = self.service
        service._running = False
        self.telescope.position = None

        self.assertTrue(service.start())
        self.assertEqual(service._phase, "initializing")
        self.assertEqual(self.telescope.commands, [service.NEAR])

        service._on_focus_position(226)

        self.assertEqual(service._phase, "baseline")
        self.assertEqual(service._position, 226)
        self.assertEqual(service._start_position, 226)
        self.assertEqual(service._best_position, 226)

    def test_coarse_sampling_uses_twenty_focus_steps_per_measurement(self):
        self.assertEqual(self.service.STEPS_PER_SAMPLE, 20)

    def test_starting_at_near_limit_zero_begins_with_far_sweep(self):
        service = self.service
        service._running = False
        self.telescope.position = 0

        self.assertTrue(service.start())
        self.assertEqual(service._direction, service.FAR)
        self.assertEqual(service._position, 0)
        self.assertEqual(self.telescope.commands, [])

    def test_far_step_infers_near_position_delta_for_return(self):
        service = self.service
        service._phase = "step_wait"
        service._position = 0
        service._position_before_step = 0
        service._last_command_direction = service.FAR

        service._on_focus_position(1)

        self.assertEqual(service._near_position_delta, -1)

    def test_near_limit_timeout_reverses_without_returning_to_start(self):
        service = self.service
        service._phase = "step_wait"
        service._position = 0
        service._position_before_step = 0
        service._last_command_direction = service.NEAR
        service._direction = service.NEAR
        service._start_position = 10
        service._near_position_delta = -1
        service._steps_this_direction = 10

        service._on_timeout()

        self.assertFalse(service._returning)
        self.assertEqual(service._direction, service.FAR)
        self.assertEqual(service._phase, "step_wait")
        self.assertEqual(self.telescope.commands[-1], service.FAR)

    def test_near_position_direction_is_inferred_and_used_for_return(self):
        service = self.service
        service._phase = "step_wait"
        service._position = 100
        service._position_before_step = 100
        service._last_command_direction = service.NEAR

        service._on_focus_position(101)

        self.assertEqual(service._near_position_delta, 1)
        service._returning = True
        service._best_position = 100
        service._return_target = 100
        service._phase = "returning"
        service._send_next_step()
        self.assertEqual(self.telescope.commands[-1], service.FAR)

    def test_far_limit_requires_two_consecutive_missing_position_updates(self):
        service = self.service
        service._phase = "step_wait"
        service._position = 999
        service._position_before_step = 998
        service._last_command_direction = service.FAR
        service._best_position = 275
        service._best_score = 100.0
        service._direction = service.FAR
        service._near_position_delta = -1

        service._on_timeout()

        self.assertEqual(service._far_limit_timeouts, 1)
        self.assertFalse(service._returning)
        self.assertEqual(self.telescope.commands[-1], service.FAR)

        service._phase = "step_wait"
        service._position_before_step = 999
        service._last_command_direction = service.FAR
        service._on_timeout()

        self.assertTrue(service._returning)
        self.assertEqual(service._return_target, 275)
        self.assertEqual(service._after_return, "fine")

    def test_fine_prep_is_clamped_to_available_near_travel(self):
        service = self.service
        service._best_position = 3
        service._near_position_delta = -1

        service._begin_fine_scan()

        self.assertEqual(service._fine_prep_remaining, 3)
        self.assertTrue(service._fine_prep_active)

    def test_near_search_reverses_after_three_declines_before_peak_confirmation(self):
        service = self.service
        service._phase = "settling"
        service._position = 120
        service._position_before_step = 120
        service._near_position_delta = -1
        service._direction = service.NEAR
        service._start_score = 100.0
        service._best_score = 120.0
        service._best_position = 90
        service._declines = service.STOP_AFTER_DECLINES - 1

        with patch("comets.services.autofocus_service.focus_sharpness", return_value=100.0):
            service._evaluate_image()

        self.assertFalse(service._returning)
        self.assertEqual(service._direction, service.FAR)
        self.assertEqual(service._peak_confirmation_remaining, None)
        self.assertEqual(self.telescope.commands[-1], service.FAR)

    def test_coarse_search_reverses_if_near_side_never_beats_baseline(self):
        service = self.service
        service._phase = "settling"
        service._position = 76
        service._near_position_delta = -1
        service._direction = service.NEAR
        service._start_score = 100.0
        service._best_score = 100.0
        service._best_position = 100
        service._declines = service.STOP_AFTER_DECLINES - 1

        with patch("comets.services.autofocus_service.focus_sharpness", return_value=80.0):
            service._evaluate_image()

        self.assertFalse(service._returning)
        self.assertEqual(service._direction, service.FAR)
        self.assertEqual(self.telescope.commands[-1], service.FAR)

    def test_far_search_does_not_stop_at_starting_position_without_a_real_peak(self):
        service = self.service
        service._phase = "settling"
        service._position = 80
        service._near_position_delta = -1
        service._direction = service.FAR
        service._start_score = 100.0
        service._best_score = 100.0
        service._best_position = 10
        service._declines = service.STOP_AFTER_DECLINES - 1

        with patch("comets.services.autofocus_service.focus_sharpness", return_value=80.0):
            service._evaluate_image()

        self.assertFalse(service._returning)
        self.assertEqual(service._direction, service.FAR)
        self.assertEqual(service._phase, "step_wait")
        self.assertEqual(self.telescope.commands[-1], service.FAR)

    def test_successful_autofocus_records_shared_telescope_reference(self):
        self.telescope.reference_recorded = False
        self.telescope.record_autofocus_reference = lambda: setattr(
            self.telescope, "reference_recorded", True
        )
        self.service._best_position = 100
        self.service._best_score = 123.4

        self.service._finish_success()

        self.assertTrue(self.telescope.reference_recorded)

    def test_fine_scan_keeps_the_sharpest_position_and_finishes_there(self):
        service = self.service
        service._phase = "settling"
        service._fine_scanning = True
        service._fine_steps_remaining = 1
        service._position = 99
        service._best_position = 100
        service._best_score = 100.0

        with patch("comets.services.autofocus_service.focus_sharpness", return_value=120.0):
            service._evaluate_image()

        self.assertEqual(service._best_position, 99)
        self.assertEqual(service._best_score, 120.0)
        self.assertFalse(service.is_running)

    def test_cancel_stops_search_without_sending_another_step(self):
        self.service._phase = "step_wait"
        self.service.cancel()
        self.assertFalse(self.service.is_running)
        self.assertEqual(self.telescope.commands, [])

    def test_camera_frame_timeout_stops_baseline_measurement(self):
        service = self.service
        service._phase = "baseline"
        service._frames_remaining = service.FRAME_SETTLE_COUNT

        service._on_timeout()

        self.assertFalse(service.is_running)
        self.assertEqual(service._phase, "idle")
        self.assertEqual(self.telescope.commands, [])

    def test_camera_frame_timeout_stops_settling_without_another_step(self):
        service = self.service
        service._phase = "settling"
        service._position = 104
        service._frames_remaining = service.FRAME_SETTLE_COUNT

        service._on_timeout()

        self.assertFalse(service.is_running)
        self.assertEqual(service._phase, "idle")
        self.assertEqual(self.telescope.commands, [])

    def test_return_to_best_has_a_hard_step_limit(self):
        service = self.service
        service._returning = True
        service._position = 500
        service._best_position = 100
        service._return_target = 100
        service._near_position_delta = 1
        service._return_steps = service.MAX_RETURN_STEPS

        service._send_next_step()

        self.assertFalse(service.is_running)
        self.assertEqual(self.telescope.commands, [])


if __name__ == "__main__":
    unittest.main()
