import unittest

import numpy as np

from comets.services.auto_center_service import AutoCenterService


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeTelescope:
    def __init__(self):
        self.connected = True
        self.moves = []
        self.stops = 0

    def is_connected(self):
        return self.connected

    def move(self, direction, strength=0.30):
        if not self.connected:
            return False
        self.moves.append((direction, strength))
        return True

    def stop_motor(self):
        self.stops += 1
        return self.connected


class AutoCenterServiceTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.telescope = FakeTelescope()
        self.logs = []
        self.service = AutoCenterService(
            self.telescope, clock=self.clock, logger=self.logs.append
        )

    def test_enable_requires_connected_telescope(self):
        self.telescope.connected = False
        self.assertFalse(self.service.enable())
        self.assertFalse(self.service.enabled)
        self.assertEqual(self.telescope.moves, [])

    def test_large_stationary_offset_commands_correct_direction(self):
        self.assertTrue(self.service.enable())
        self.service.follow_probe_completed = True
        self.service.update(80, 0)
        self.assertTrue(self.telescope.moves)
        direction, strength = self.telescope.moves[-1]
        self.assertEqual(direction, "right")
        self.assertGreaterEqual(strength, 0.045)
        self.assertLessEqual(strength, 0.18)

    def test_diagonal_offset_uses_diagonal_motor_command(self):
        self.service.enable()
        self.service.follow_probe_completed = True
        self.service.update(90, -70)
        self.assertEqual(self.telescope.moves[-1][0], "up_right")

    def test_near_center_starts_motion_probe_without_motor_command(self):
        self.service.enable()
        self.service.update(0, 0)
        self.assertGreater(self.service.follow_probe_until, self.clock())
        self.assertEqual(self.telescope.moves, [])

    def test_disable_stops_active_motor_and_clears_enabled_state(self):
        self.service.enable()
        self.service.follow_probe_completed = True
        self.service.update(80, 0)
        self.assertTrue(self.service.motor_active)
        stops_before = self.telescope.stops
        self.service.disable()
        self.assertFalse(self.service.enabled)
        self.assertFalse(self.service.motor_active)
        self.assertGreater(self.telescope.stops, stops_before)

    def test_disconnect_disarms_controller(self):
        self.service.enable()
        self.telescope.connected = False
        self.service.update(80, 0)
        self.assertFalse(self.service.enabled)
        self.assertFalse(self.service.motor_active)

    def test_search_pause_keeps_controller_armed_but_stops_motion(self):
        self.service.enable()
        self.service.update(80, 0)
        self.service.pause_for_search()
        self.assertTrue(self.service.enabled)
        self.assertFalse(self.service.motor_active)
        self.assertIsNone(self.service.active_direction)

    def test_search_pause_clears_stale_follow_state_but_keeps_auto_center_armed(self):
        self.service.enable()
        self.service.update(80, 0)
        self.service.follow_active = True
        self.service.target_velocity = (35.0, -12.0)
        self.service.follow_previous_error = {"x": 40.0, "y": -15.0}
        self.service.follow_integral = {"x": 90.0, "y": -30.0}
        self.service.idle_motion_samples.append((self.clock(), 10.0, 20.0))

        self.service.pause_for_search()

        self.assertTrue(self.service.enabled)
        self.assertFalse(self.service.motor_active)
        self.assertFalse(self.service.follow_active)
        self.assertFalse(self.service.follow_probe_completed)
        self.assertEqual(self.service.target_velocity, (0.0, 0.0))
        self.assertEqual(self.service.follow_previous_error, {"x": None, "y": None})
        self.assertEqual(self.service.follow_integral, {"x": 0.0, "y": 0.0})
        self.assertEqual(len(self.service.idle_motion_samples), 0)

    def test_reacquisition_reset_stops_motor_and_clears_motion_history(self):
        self.service.enable()
        self.service.follow_probe_completed = True
        self.service.update(80, 0)
        self.service.follow_active = True
        self.service.target_velocity = (28.0, 8.0)
        self.service.follow_previous_error = {"x": 32.0, "y": 9.0}
        self.service.follow_integral = {"x": 60.0, "y": 20.0}
        stops_before = self.telescope.stops

        self.service.reset_motion_state()

        self.assertGreater(self.telescope.stops, stops_before)
        self.assertFalse(self.service.motor_active)
        self.assertFalse(self.service.follow_active)
        self.assertEqual(self.service.target_velocity, (0.0, 0.0))
        self.assertEqual(self.service.follow_previous_error, {"x": None, "y": None})
        self.assertEqual(self.service.follow_integral, {"x": 0.0, "y": 0.0})
        self.assertEqual(self.service.follow_previous_time, 0.0)

    def test_optical_flow_estimator_accepts_clean_frames(self):
        rng = np.random.default_rng(7)
        frame = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)
        shifted = np.roll(frame, 2, axis=1)
        self.service._estimate_background_motion(frame, (140, 100, 40, 40))
        motion, points = self.service._estimate_background_motion(
            shifted, (142, 100, 40, 40)
        )
        self.assertIsNotNone(motion)
        self.assertGreaterEqual(points, self.service.AUTO_FOLLOW_BACKGROUND_MIN_POINTS)
        self.assertAlmostEqual(motion[0], 2.0, delta=1.0)


    def test_optical_flow_estimator_normalizes_motion_for_zoom(self):
        rng = np.random.default_rng(17)
        frame = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)

        for zoom in (1, 2, 4):
            with self.subTest(zoom=zoom):
                shift = 4 * zoom
                shifted = np.roll(frame, shift, axis=1)

                self.service.previous_gray = None
                self.service.previous_box = None

                self.service._estimate_background_motion(
                    frame, (140, 100, 40, 40), zoom=zoom
                )
                motion, points = self.service._estimate_background_motion(
                    shifted, (140 + shift, 100, 40, 40), zoom=zoom
                )

                self.assertIsNotNone(motion)
                self.assertGreaterEqual(
                    points, self.service.AUTO_FOLLOW_BACKGROUND_MIN_POINTS
                )
                self.assertAlmostEqual(motion[0], 4.0, delta=1.0)

    def test_update_forwards_zoom_to_follow_estimator(self):
        from unittest.mock import patch

        self.service.enable()
        self.service.follow_active = True
        self.service.follow_probe_completed = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 0.0}
        self.service.target_velocity = (20.0, 0.0)

        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        target_box = (140, 100, 40, 40)

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((0.0, 0.0), 20),
        ) as estimator:
            self.clock.advance(0.05)
            self.service.update(21, 0, frame, target_box, zoom=4)

        estimator.assert_called_once_with(frame, target_box, 4)


    def test_follow_estimator_subtracts_camera_motion_from_target_velocity(self):
        from unittest.mock import patch

        self.service.follow_active = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 0.0}
        self.service.target_velocity = (20.0, 0.0)

        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        target_box = (140, 100, 40, 40)

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((10.0, 0.0), 20),
        ) as estimator:
            self.clock.advance(0.05)
            self.service._update_follow(
                30, 0, frame, target_box, self.clock(), zoom=1
            )

        estimator.assert_called_once_with(frame, target_box, 1)
        # The 10px background shift accounts for the full 10px error change.
        # The measured target velocity should therefore adapt toward zero,
        # rather than treating camera motion as target motion.
        self.assertAlmostEqual(self.service.target_velocity[0], 18.4, places=6)

    def test_single_noisy_velocity_reversal_is_ignored(self):
        from unittest.mock import patch

        self.service.enable()
        self.service.follow_active = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 0.0}
        self.service.target_velocity = (40.0, 0.0)
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        target_box = (140, 100, 40, 40)

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((0.0, 0.0), 20),
        ):
            self.clock.advance(0.1)
            self.service._update_follow(
                18, 0, frame, target_box, self.clock(), zoom=1
            )
            self.assertEqual(self.service.follow_reversal_count["x"], 1)
            self.assertAlmostEqual(self.service.target_velocity[0], 40.0)

            # A positive-rate sample breaks the reversal sequence.
            self.clock.advance(0.1)
            self.service._update_follow(
                20, 0, frame, target_box, self.clock(), zoom=1
            )

        self.assertEqual(self.service.follow_reversal_count["x"], 0)
        self.assertEqual(self.service.follow_reversal_candidate["x"], 0)
        self.assertGreater(self.service.target_velocity[0], 0.0)

    def test_sustained_velocity_reversal_is_accepted_after_confirmation(self):
        from unittest.mock import patch

        self.service.enable()
        self.service.follow_active = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 0.0}
        self.service.target_velocity = (40.0, 0.0)
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        target_box = (140, 100, 40, 40)

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((0.0, 0.0), 20),
        ):
            self.clock.advance(0.1)
            self.service._update_follow(
                18, 0, frame, target_box, self.clock(), zoom=1
            )
            self.assertEqual(self.service.follow_reversal_count["x"], 1)
            self.assertAlmostEqual(self.service.target_velocity[0], 40.0)

            self.clock.advance(0.1)
            self.service._update_follow(
                16, 0, frame, target_box, self.clock(), zoom=1
            )

        self.assertEqual(
            self.service.follow_reversal_count["x"],
            self.service.AUTO_FOLLOW_REVERSAL_CONFIRMATIONS,
        )
        self.assertLess(self.service.target_velocity[0], 40.0)
        self.assertAlmostEqual(self.service.target_velocity[0], 35.2, places=6)

    def test_motor_direction_reversal_requires_three_confirmations(self):
        self.service.enable()
        self.service.follow_active = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 0.0, "y": 0.0}
        self.service.target_velocity = (-100.0, 0.0)
        self.service.follow_command_sign["x"] = 1

        expected_directions = ("right", "right", "left")
        for expected in expected_directions:
            self.clock.advance(0.05)
            self.service._update_follow(
                0, 0, None, None, self.clock(), zoom=1
            )
            self.assertEqual(self.telescope.moves[-1][0], expected)

        self.assertEqual(self.service.follow_command_sign["x"], -1)
        self.assertEqual(self.service.follow_command_count["x"], 0)
        self.assertEqual(self.service.follow_command_candidate["x"], 0)

    def test_proportional_centering_uses_continuous_motion_near_center(self):
        self.service.enable()
        self.service.follow_probe_completed = True

        self.service.update(25, 0)

        self.assertTrue(self.service.motor_active)
        self.assertTrue(self.service.continuous_active)
        self.assertFalse(self.service.precision_active)
        self.assertEqual(self.telescope.moves[-1][0], "right")
        self.assertEqual(self.service.pulse_until, 0.0)
        self.assertGreaterEqual(self.telescope.moves[-1][1], 0.045)
        self.assertLessEqual(self.telescope.moves[-1][1], self.service.AUTO_MAX_STRENGTH)

    def test_proportional_strength_decreases_as_target_approaches_center(self):
        self.service.enable()
        self.service.follow_probe_completed = True

        self.service.update(80, 0)
        far_strength = self.telescope.moves[-1][1]

        self.clock.advance(self.service.MOTOR_KEEPALIVE)
        self.service.update(25, 0)
        near_strength = self.telescope.moves[-1][1]

        self.assertGreater(far_strength, near_strength)
        self.assertLessEqual(far_strength, self.service.AUTO_MAX_STRENGTH)
        self.assertGreaterEqual(near_strength, 0.045)

    def test_restart_deadband_holds_without_moving(self):
        self.service.enable()
        self.service.follow_probe_completed = True

        self.service.update(16, -16)

        self.assertEqual(self.telescope.moves, [])
        self.assertFalse(self.service.motor_active)

    def test_centering_stops_inside_deadband_without_precision_lockout(self):
        self.service.enable()
        self.service.follow_probe_completed = True

        self.service.update(80, 0)
        self.assertTrue(self.service.motor_active)

        self.service.update(10, 0)

        self.assertFalse(self.service.motor_active)
        self.assertFalse(self.service.precision_active)
        self.assertIsNone(self.service.precision_blocked["x"])
        self.assertEqual(self.telescope.stops, 1)

    def test_off_center_target_uses_stationary_centering_without_running_optical_flow(self):
        from unittest.mock import patch

        self.service.enable()
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        box = (140, 100, 40, 40)

        with patch.object(
            self.service, "_estimate_uncontrolled_target_motion"
        ) as estimator:
            self.service.update(240, -20, frame, box)

        estimator.assert_not_called()
        self.assertTrue(self.service.motor_active)
        self.assertFalse(self.service.follow_active)
        self.assertEqual(self.telescope.moves[-1][0], "up_right")

    def test_background_flow_downscales_large_frames_and_restores_pixel_units(self):
        rng = np.random.default_rng(27)
        frame = rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
        shifted = np.roll(frame, 9, axis=1)

        self.service._estimate_background_motion(
            frame, (840, 500, 120, 120)
        )
        motion, points = self.service._estimate_background_motion(
            shifted, (849, 500, 120, 120)
        )

        self.assertIsNotNone(motion)
        self.assertGreaterEqual(
            points, self.service.AUTO_FOLLOW_BACKGROUND_MIN_POINTS
        )
        self.assertAlmostEqual(motion[0], 9.0, delta=2.0)

    def test_active_centering_detects_target_motion_after_camera_motion_compensation(self):
        from unittest.mock import patch

        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        box = (140, 100, 40, 40)
        self.service.enable()

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((0.0, 0.0), 20),
        ):
            self.service._estimate_uncontrolled_target_motion(0, 0, frame, box, self.clock())
            for sample in range(1, 7):
                self.clock.advance(0.1)
                self.service._estimate_uncontrolled_target_motion(
                    sample * 2, 0, frame, box, self.clock()
                )

        self.assertTrue(self.service.follow_active)
        self.assertAlmostEqual(self.service.target_velocity[0], 20.0, delta=0.1)
        self.assertTrue(any("compensated motion" in message.lower() for message in self.logs))

    def test_active_centering_rejects_camera_motion_as_target_motion(self):
        from unittest.mock import patch

        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        box = (140, 100, 40, 40)
        self.service.enable()

        with patch.object(
            self.service,
            "_estimate_background_motion",
            return_value=((3.0, 0.0), 20),
        ):
            self.service._estimate_uncontrolled_target_motion(0, 0, frame, box, self.clock())
            for sample in range(1, 7):
                self.clock.advance(0.1)
                # The apparent target offset changes by 3px as the camera moves.
                self.service._estimate_uncontrolled_target_motion(
                    sample * 3, 0, frame, box, self.clock()
                )

        self.assertFalse(self.service.follow_active)
        self.assertLess(abs(self.service.target_velocity[0]), 1.0)

    def test_motion_probe_detects_sustained_target_motion(self):
        self.service.enable()
        self.service.update(0, 0)
        self.clock.advance(self.service.AUTO_FOLLOW_IDLE_SETTLE)

        for sample in range(12):
            dx = 15 + sample * 2
            self.service.update(dx, 0)
            if sample < 11:
                self.clock.advance(0.1)

        self.assertTrue(self.service.follow_active)
        self.assertAlmostEqual(self.service.target_velocity[0], 20.0, places=6)
        self.assertTrue(self.telescope.moves)
        self.assertEqual(self.telescope.moves[-1][0], "right")

    def test_large_follow_error_clears_follow_history_and_hands_off_to_centering(self):
        self.service.enable()
        self.service.follow_active = True
        self.service.follow_probe_completed = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 5.0}
        self.service.follow_filtered_rate = {"x": 12.0, "y": -4.0}
        self.service.follow_integral = {"x": 80.0, "y": -30.0}
        self.service.follow_reversal_candidate = {"x": -1, "y": 1}
        self.service.follow_reversal_count = {"x": 1, "y": 1}
        self.service.follow_command_sign = {"x": -1, "y": 1}
        self.service.follow_command_candidate = {"x": 1, "y": -1}
        self.service.follow_command_count = {"x": 2, "y": 2}
        self.service.target_velocity = (40.0, -15.0)

        self.service.update(200, 0)

        self.assertFalse(self.service.follow_active)
        self.assertEqual(self.service.follow_previous_time, 0.0)
        self.assertEqual(self.service.follow_previous_error, {"x": None, "y": None})
        self.assertEqual(self.service.follow_filtered_rate, {"x": 0.0, "y": 0.0})
        self.assertEqual(self.service.follow_integral, {"x": 0.0, "y": 0.0})
        self.assertEqual(self.service.follow_reversal_candidate, {"x": 0, "y": 0})
        self.assertEqual(self.service.follow_reversal_count, {"x": 0, "y": 0})
        self.assertEqual(self.service.follow_command_sign, {"x": 0, "y": 0})
        self.assertEqual(self.service.follow_command_candidate, {"x": 0, "y": 0})
        self.assertEqual(self.service.follow_command_count, {"x": 0, "y": 0})
        self.assertTrue(self.service.motor_active)
        self.assertEqual(self.telescope.moves[-1][0], "right")
        self.assertTrue(
            any("handing back to centering" in message.lower()
                for message in self.logs)
        )

    def test_follow_can_be_reestablished_after_large_error_recovery(self):
        self.service.enable()
        self.service.follow_active = True
        self.service.follow_probe_completed = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 20.0, "y": 0.0}
        self.service.target_velocity = (30.0, 0.0)

        # A tracking jump exits follow mode and hands control to centering.
        self.service.update(200, 0)
        self.assertFalse(self.service.follow_active)
        self.assertTrue(self.service.motor_active)

        # Returning to center stops stationary correction; the next frame
        # starts a fresh motion probe rather than reusing stale follow history.
        self.service.update(0, 0)
        self.assertFalse(self.service.motor_active)
        self.service.update(0, 0)
        self.assertGreater(self.service.follow_probe_until, self.clock())
        self.assertEqual(self.service.target_velocity, (0.0, 0.0))

        self.clock.advance(self.service.AUTO_FOLLOW_IDLE_SETTLE)
        for sample in range(12):
            self.service.update(15 + sample * 2, 0)
            if sample < 11:
                self.clock.advance(0.1)

        self.assertTrue(self.service.follow_active)
        self.assertAlmostEqual(self.service.target_velocity[0], 20.0, places=6)
        self.assertTrue(
            any("moving-target follow detected" in message.lower()
                for message in self.logs)
        )

    def test_follow_returns_to_stationary_mode_after_target_quiets(self):
        self.service.enable()
        self.service.follow_active = True
        self.service.follow_probe_completed = True
        self.service.follow_previous_time = self.clock()
        self.service.follow_previous_error = {"x": 35.0, "y": 0.0}
        self.service.target_velocity = (0.0, 0.0)

        for _ in range(9):
            self.clock.advance(0.1)
            self.service.update(35, 0)

        self.assertFalse(self.service.follow_active)
        self.assertTrue(
            any("returning to stationary centering" in message.lower()
                for message in self.logs)
        )


if __name__ == "__main__":
    unittest.main()


