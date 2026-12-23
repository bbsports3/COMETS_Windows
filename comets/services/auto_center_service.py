"""Automatic centering controller ported from the original DWARFtracker.

The service is deliberately independent of Qt and the CSRT tracking worker so it
can be exercised with synthetic frames and a fake telescope.
"""
from collections import deque
import math
import time

import cv2
import numpy as np


class AutoCenterService:
    # Preserve the original DWARFtracker tuning baseline.
    AUTO_DEADBAND_X = 10
    AUTO_DEADBAND_Y = 18
    AUTO_RESTART_DEADBAND = 16
    AUTO_MIN_STRENGTH = 0.045
    AUTO_MAX_STRENGTH = 0.18
    AUTO_FULL_SPEED_ERROR = 140
    # Begin pulse-based precision correction before the target reaches the
    # telephoto center. The wider exit threshold prevents mode chatter.
    AUTO_CONTINUOUS_ERROR = 75
    AUTO_CONTINUOUS_EXIT_ERROR = 95
    AUTO_PRECISION_MIN_STRENGTH = 0.075
    AUTO_PRECISION_MAX_STRENGTH = 0.13
    AUTO_PRECISION_MIN_PULSE_MS = 55
    AUTO_PRECISION_MAX_PULSE_MS = 150
    AUTO_PRECISION_SETTLE_TIME = 0.05
    AUTO_FOLLOW_DETECT_SPEED = 11.0
    AUTO_FOLLOW_IDLE_SETTLE = 0.70
    AUTO_FOLLOW_PROBE_DURATION = 2.20
    AUTO_FOLLOW_PROBE_MIN_DISPLACEMENT = 10.0
    AUTO_FOLLOW_PROBE_MIN_HALF_SPEED = 5.5
    AUTO_FOLLOW_QUIET_SPEED = 6.0
    AUTO_FOLLOW_QUIET_DURATION = 0.75
    AUTO_FOLLOW_MIN_STRENGTH = 0.030
    AUTO_FOLLOW_MAX_STRENGTH = 0.250
    AUTO_FOLLOW_COMMAND_DEADBAND = 0.004
    AUTO_FOLLOW_SECONDARY_AXIS_RATIO = 0.18
    AUTO_FOLLOW_SECONDARY_AXIS_MIN = 0.0025
    AUTO_FOLLOW_KP = 0.00030
    AUTO_FOLLOW_CATCHUP_BOOST = 0.00030
    AUTO_FOLLOW_CATCHUP_START_PX = 25.0
    AUTO_FOLLOW_CATCHUP_FULL_PX = 85.0
    AUTO_FOLLOW_KI = 0.00002
    AUTO_FOLLOW_VELOCITY_GAIN = 0.00042
    AUTO_FOLLOW_VELOCITY_ADAPT_ALPHA = 0.08
    AUTO_FOLLOW_REVERSAL_MIN_SPEED = 14.0
    AUTO_FOLLOW_REVERSAL_MIN_OLD_SPEED = 8.0
    AUTO_FOLLOW_REVERSAL_CONFIRMATIONS = 2
    AUTO_FOLLOW_BACKGROUND_MIN_POINTS = 8
    AUTO_FOLLOW_CENTER_RESTRAINT_PX = 18.0
    AUTO_FOLLOW_CENTER_RESTRAINT_MIN = 0.45
    AUTO_FOLLOW_INTEGRAL_LIMIT = 200.0
    AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT = 0.005
    AUTO_FOLLOW_INTEGRAL_DEADBAND = 12.0
    AUTO_FOLLOW_DERIVATIVE_FILTER = 0.12
    AUTO_FOLLOW_COMMAND_REVERSAL_CONFIRMATIONS = 3
    MOTOR_KEEPALIVE = 0.15

    def __init__(self, telescope, clock=None, logger=print):
        self.telescope = telescope
        self._clock = clock or time.monotonic
        self._logger = logger
        self.enabled = False
        self.moving_target_follow_enabled = True
        self._reset_state()

    def _log(self, message):
        if self._logger:
            self._logger(message)

    def _reset_state(self):
        self.motor_active = False
        self.active_direction = None
        self.continuous_active = False
        self.precision_active = False
        self.x_was_moving = False
        self.y_was_moving = False
        self.last_motor_send = 0.0
        self.last_motor_stop = self._clock()
        self.pulse_until = 0.0
        self.next_correction = 0.0
        self.precision_pulse_start = None
        self.precision_no_progress = {"x": 0, "y": 0}
        self.precision_blocked = {"x": None, "y": None}
        self.idle_motion_samples = deque(maxlen=160)
        self.follow_active = False
        self.follow_probe_until = 0.0
        self.follow_probe_completed = False
        self.follow_slow_since = None
        self.target_velocity = (0.0, 0.0)
        self.follow_velocity_time = 0.0
        self.motion_previous_error = None
        self.motion_previous_time = 0.0
        self.motion_velocity_samples = deque(maxlen=7)
        self.follow_previous_time = 0.0
        self.follow_previous_error = {"x": None, "y": None}
        self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
        self.follow_reversal_candidate = {"x": 0, "y": 0}
        self.follow_reversal_count = {"x": 0, "y": 0}
        self.follow_command_sign = {"x": 0, "y": 0}
        self.follow_command_candidate = {"x": 0, "y": 0}
        self.follow_command_count = {"x": 0, "y": 0}
        self.follow_integral = {"x": 0.0, "y": 0.0}
        self.previous_gray = None
        self.previous_box = None
        self.last_console_status = 0.0

    def enable(self):
        if not self.telescope.is_connected():
            return False
        self._stop_motor()
        self._reset_state()
        self.enabled = True
        self._log("AUTO CENTER: enabled.")
        return True

    def disable(self):
        was_enabled = self.enabled
        self.enabled = False
        self._stop_motor()
        self._reset_state()
        if was_enabled:
            self._log("AUTO CENTER: disabled.")
        
    def stop(self):
        self.disable()

    def pause_for_search(self):
        """Stop all movement while retaining the user's armed AUTO CENTER choice."""
        self._stop_motor()
        self._reset_motion_state()
        self._log("AUTO CENTER: tracking interrupted; motor stopped while target search continues.")

    def reset_motion_state(self):
        """Clear velocity/probe history after target reacquisition."""
        self._stop_motor()
        self._reset_motion_state()

    def _reset_motion_state(self):
        now = self._clock()
        self.last_motor_stop = now
        self.pulse_until = 0.0
        self.next_correction = 0.0
        self.precision_pulse_start = None
        self.precision_no_progress = {"x": 0, "y": 0}
        self.precision_blocked = {"x": None, "y": None}
        self.idle_motion_samples.clear()
        self.follow_active = False
        self.follow_probe_until = 0.0
        self.follow_probe_completed = False
        self.follow_slow_since = None
        self.target_velocity = (0.0, 0.0)
        self.follow_velocity_time = 0.0
        self.motion_previous_error = None
        self.motion_previous_time = 0.0
        self.motion_velocity_samples.clear()
        self.follow_previous_time = 0.0
        self.follow_previous_error = {"x": None, "y": None}
        self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
        self.follow_reversal_candidate = {"x": 0, "y": 0}
        self.follow_reversal_count = {"x": 0, "y": 0}
        self.follow_command_sign = {"x": 0, "y": 0}
        self.follow_command_candidate = {"x": 0, "y": 0}
        self.follow_command_count = {"x": 0, "y": 0}
        self.follow_integral = {"x": 0.0, "y": 0.0}
        self.previous_gray = None
        self.previous_box = None
        self.x_was_moving = False
        self.y_was_moving = False
        self.continuous_active = False
        self.precision_active = False

    def _stop_motor(self):
        if self.motor_active and self.telescope.is_connected():
            self.telescope.stop_motor()
        self.motor_active = False
        self.active_direction = None
        self.last_motor_stop = self._clock()

    def _send_move(self, direction, strength, now):
        if not self.telescope.is_connected():
            self.disable()
            return False
        changed = direction != self.active_direction
        starting = not self.motor_active
        if starting or changed or now - self.last_motor_send >= self.MOTOR_KEEPALIVE:
            if not self.telescope.move(direction, max(0.02, min(0.35, float(strength)))):
                self.disable()
                return False
            self.active_direction = direction
            self.last_motor_send = now
        self.motor_active = True
        return True

    def _direction(self, dx, dy, move_x, move_y):
        horizontal = ("right" if dx > 0 else "left") if move_x else None
        vertical = ("down" if dy > 0 else "up") if move_y else None
        if horizontal and vertical:
            return f"{vertical}_{horizontal}"
        return vertical or horizontal

    def _estimate_background_motion(self, frame, target_box, zoom=1):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        previous_gray, previous_box = self.previous_gray, self.previous_box
        self.previous_gray = gray
        self.previous_box = tuple(target_box)
        if previous_gray is None or previous_box is None:
            return None, 0

        height, width = previous_gray.shape[:2]
        mask = np.full((height, width), 255, dtype=np.uint8)
        bx, by, bw, bh = previous_box
        margin = max(12, int(round(max(bw, bh) * 0.75)))
        x0, y0 = max(0, int(bx) - margin), max(0, int(by) - margin)
        x1 = min(width, int(bx + bw) + margin)
        y1 = min(height, int(by + bh) + margin)
        mask[y0:y1, x0:x1] = 0
        points = cv2.goodFeaturesToTrack(
            previous_gray, maxCorners=100, qualityLevel=0.01,
            minDistance=8, mask=mask, blockSize=7
        )
        if points is None or len(points) < self.AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
            return None, 0
        next_points, status, _ = cv2.calcOpticalFlowPyrLK(
            previous_gray, gray, points, None,
            winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03)
        )
        if next_points is None or status is None:
            return None, 0
        valid = status.reshape(-1) == 1
        old_xy = points.reshape(-1, 2)[valid]
        new_xy = next_points.reshape(-1, 2)[valid]
        if len(old_xy) < self.AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
            return None, int(len(old_xy))
        delta = new_xy - old_xy
        lengths = np.hypot(delta[:, 0], delta[:, 1])
        delta = delta[lengths < 35.0]
        if len(delta) < self.AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
            return None, int(len(delta))
        median = np.median(delta, axis=0)
        scale = max(1, int(zoom))
        return (
            float(median[0]) / scale,
            float(median[1]) / scale,
        ), int(len(delta))

    def _estimate_uncontrolled_target_motion(self, dx, dy, frame, target_box, now, zoom=1):
        """Estimate target motion while centering, subtracting camera motion."""
        if frame is None or target_box is None:
            self.motion_previous_error = (float(dx), float(dy))
            self.motion_previous_time = now
            return

        background, points = self._estimate_background_motion(frame, target_box, zoom)
        previous = self.motion_previous_error
        previous_time = self.motion_previous_time
        self.motion_previous_error = (float(dx), float(dy))
        self.motion_previous_time = now

        if background is None or points < self.AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
            return
        if previous is None or previous_time <= 0.0:
            return

        dt = now - previous_time
        if dt < 0.025 or dt > 0.35:
            self.motion_velocity_samples.clear()
            return

        vx = max(-600.0, min(600.0, ((float(dx) - previous[0]) - background[0]) / dt))
        vy = max(-600.0, min(600.0, ((float(dy) - previous[1]) - background[1]) / dt))
        self.motion_velocity_samples.append((now, vx, vy))

        samples = list(self.motion_velocity_samples)
        if len(samples) < 4 or samples[-1][0] - samples[0][0] < 0.20:
            return

        recent = samples[-5:]
        rates_x = [sample[1] for sample in recent]
        rates_y = [sample[2] for sample in recent]
        median_vx = float(np.median(rates_x))
        median_vy = float(np.median(rates_y))
        speed = math.hypot(median_vx, median_vy)
        axis_rates = rates_x if abs(median_vx) >= abs(median_vy) else rates_y
        dominant = median_vx if abs(median_vx) >= abs(median_vy) else median_vy
        agreeing = sum(1 for rate in axis_rates if rate * dominant > 0)
        if speed < self.AUTO_FOLLOW_DETECT_SPEED or agreeing < 3:
            return

        self.target_velocity = (median_vx, median_vy)
        self.follow_active = True
        self.follow_slow_since = None
        self.follow_probe_until = 0.0
        self.follow_probe_completed = False
        self.follow_integral = {"x": 0.0, "y": 0.0}
        self.follow_previous_error = {"x": float(dx), "y": float(dy)}
        self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
        self.follow_previous_time = now
        self.follow_velocity_time = now
        self._log(
            f"AUTO: Moving-target follow detected from compensated motion "
            f"(X:{median_vx:+.1f}, Y:{median_vy:+.1f}px/s; background points={points})."
        )

    def update(self, dx, dy, frame=None, target_box=None, zoom=1):
        if not self.enabled:
            return
        if not self.telescope.is_connected():
            self.disable()
            return

        dx, dy = int(round(dx)), int(round(dy))
        now = self._clock()
        if self.moving_target_follow_enabled and not self.follow_active:
            self._estimate_uncontrolled_target_motion(dx, dy, frame, target_box, now, zoom)
        center_limit = self.AUTO_CONTINUOUS_EXIT_ERROR
        if max(abs(dx), abs(dy)) > center_limit:
            self.follow_probe_completed = False

        if (self.moving_target_follow_enabled and not self.follow_active and not self.follow_probe_completed
                and not self.motor_active and self.follow_probe_until <= 0.0
                and abs(dx) <= center_limit and abs(dy) <= center_limit):
            self.idle_motion_samples.clear()
            self.target_velocity = (0.0, 0.0)
            self.follow_probe_until = now + self.AUTO_FOLLOW_PROBE_DURATION
            self._log("AUTO: Holding briefly to measure target motion after gimbal settling.")

        probing = self.moving_target_follow_enabled and self.follow_probe_until > 0.0
        if probing and not self.motor_active and now - self.last_motor_stop >= self.AUTO_FOLLOW_IDLE_SETTLE:
            self.idle_motion_samples.append((now, float(dx), float(dy)))
            samples = list(self.idle_motion_samples)
            if len(samples) >= 10:
                first_t, first_x, first_y = samples[0]
                last_t, last_x, last_y = samples[-1]
                elapsed = last_t - first_t
                if elapsed >= 1.0:
                    vx, vy = (last_x - first_x) / elapsed, (last_y - first_y) / elapsed
                    displacement = math.hypot(last_x - first_x, last_y - first_y)
                    mid_t, mid_x, mid_y = samples[len(samples) // 2]
                    half1 = ((mid_x-first_x)/(mid_t-first_t) if mid_t > first_t else 0.0,
                             (mid_y-first_y)/(mid_t-first_t) if mid_t > first_t else 0.0)
                    half2 = ((last_x-mid_x)/(last_t-mid_t) if last_t > mid_t else 0.0,
                             (last_y-mid_y)/(last_t-mid_t) if last_t > mid_t else 0.0)
                    axis = 0 if abs(vx) >= abs(vy) else 1
                    consistent = (half1[axis] * half2[axis] > 0
                                  and abs(half1[axis]) >= self.AUTO_FOLLOW_PROBE_MIN_HALF_SPEED
                                  and abs(half2[axis]) >= self.AUTO_FOLLOW_PROBE_MIN_HALF_SPEED)
                    self.target_velocity = (vx, vy)
                    self.follow_velocity_time = now
                    if (math.hypot(vx, vy) >= self.AUTO_FOLLOW_DETECT_SPEED
                            and displacement >= self.AUTO_FOLLOW_PROBE_MIN_DISPLACEMENT
                            and consistent):
                        self.follow_active = True
                        self.follow_slow_since = None
                        self.follow_probe_until = 0.0
                        self.follow_integral = {"x": 0.0, "y": 0.0}
                        self.follow_previous_error = {"x": float(dx), "y": float(dy)}
                        self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
                        self.follow_previous_time = now
                        self._log(f"AUTO: Moving-target follow detected (X:{vx:+.1f}, Y:{vy:+.1f}px/s).")

        if probing and not self.follow_active:
            if now < self.follow_probe_until:
                return
            self.follow_probe_until = 0.0
            self.idle_motion_samples.clear()
            self.follow_probe_completed = True
            self.target_velocity = (0.0, 0.0)
            self._log("AUTO: No sustained target motion detected; returning to stationary centering.")

        if now - self.last_console_status >= 1.0:
            mode = ("SUSTAINED FOLLOW" if self.follow_active else
                    "MEASURING MOTION" if self.follow_probe_until > now else
                    "PRECISION CORRECTION" if self.precision_active else
                    "CONTINUOUS CENTERING" if self.continuous_active else "CENTERING / HOLD")
            vx, vy = self.target_velocity
            self._log(f"AUTO STATUS | mode={mode} | motor={'MOVING' if self.motor_active else 'STOPPED'} "
                      f"| offset_x={dx:+d}px offset_y={dy:+d}px | target_vx={vx:+.1f}px/s target_vy={vy:+.1f}px/s")
            self.last_console_status = now

        if self.follow_active:
            self._update_follow(dx, dy, frame, target_box, now, zoom)
            if self.follow_active:
                return

        self._update_stationary(dx, dy, now)

    def _update_follow(self, dx, dy, frame, target_box, now, zoom=1):
        dt = max(0.005, min(0.12, now - self.follow_previous_time if self.follow_previous_time else 0.0))
        background, points = (None, 0)
        if frame is not None and target_box is not None:
            background, points = self._estimate_background_motion(
                frame, target_box, zoom
            )

        outputs = {}
        for axis, error in (("x", float(dx)), ("y", float(dy))):
            previous = self.follow_previous_error[axis]
            index = 0 if axis == "x" else 1
            if previous is not None:
                raw_rate = (error - previous) / dt
                old_rate = self.follow_filtered_rate[axis]
                self.follow_filtered_rate[axis] = ((1-self.AUTO_FOLLOW_DERIVATIVE_FILTER)*old_rate
                                                   + self.AUTO_FOLLOW_DERIVATIVE_FILTER*raw_rate)
                if background is not None and points >= self.AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
                    target_rate = max(-600.0, min(600.0, raw_rate - background[index] / dt))
                    old_velocity = self.target_velocity[index]
                    old_sign = 1 if old_velocity > 0.0 else -1 if old_velocity < 0.0 else 0
                    new_sign = 1 if target_rate > 0.0 else -1 if target_rate < 0.0 else 0
                    reversing = (
                        old_sign != 0
                        and abs(old_velocity) >= self.AUTO_FOLLOW_REVERSAL_MIN_OLD_SPEED
                        and new_sign != 0
                        and new_sign != old_sign
                        and abs(target_rate) >= self.AUTO_FOLLOW_REVERSAL_MIN_SPEED
                    )
                    accept_update = True
                    if reversing:
                        if self.follow_reversal_candidate[axis] == new_sign:
                            self.follow_reversal_count[axis] = min(
                                self.AUTO_FOLLOW_REVERSAL_CONFIRMATIONS,
                                self.follow_reversal_count[axis] + 1
                            )
                        else:
                            self.follow_reversal_candidate[axis] = new_sign
                            self.follow_reversal_count[axis] = 1
                        accept_update = (
                            self.follow_reversal_count[axis]
                            >= self.AUTO_FOLLOW_REVERSAL_CONFIRMATIONS
                        )
                    else:
                        self.follow_reversal_candidate[axis] = 0
                        self.follow_reversal_count[axis] = 0

                    if accept_update:
                        if reversing and self.follow_reversal_count[axis] == self.AUTO_FOLLOW_REVERSAL_CONFIRMATIONS:
                            self.follow_integral[axis] = 0.0
                        alpha = self.AUTO_FOLLOW_VELOCITY_ADAPT_ALPHA
                        adapted = (1-alpha)*old_velocity + alpha*target_rate
                        self.target_velocity = tuple(adapted if i == index else self.target_velocity[i] for i in (0, 1))
                else:
                    self.follow_reversal_candidate[axis] = 0
                    self.follow_reversal_count[axis] = 0
            else:
                self.follow_filtered_rate[axis] = 0.0
            self.follow_previous_error[axis] = error
            position_error = math.copysign(max(0.0, abs(error)-5.0), error)
            target_velocity = self.target_velocity[index]
            feedforward = self.AUTO_FOLLOW_VELOCITY_GAIN * target_velocity
            if abs(error) > self.AUTO_FOLLOW_INTEGRAL_DEADBAND:
                self.follow_integral[axis] = max(-self.AUTO_FOLLOW_INTEGRAL_LIMIT,
                                                 min(self.AUTO_FOLLOW_INTEGRAL_LIMIT,
                                                     self.follow_integral[axis] + error*dt))
            integral = max(-self.AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT,
                           min(self.AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT,
                               self.AUTO_FOLLOW_KI*self.follow_integral[axis]))
            ratio = min(1.0, abs(error)/self.AUTO_FOLLOW_CENTER_RESTRAINT_PX)
            center_scale = self.AUTO_FOLLOW_CENTER_RESTRAINT_MIN + (1-self.AUTO_FOLLOW_CENTER_RESTRAINT_MIN)*ratio
            catchup = min(1.0, max(0.0, (abs(error)-self.AUTO_FOLLOW_CATCHUP_START_PX)/
                                   (self.AUTO_FOLLOW_CATCHUP_FULL_PX-self.AUTO_FOLLOW_CATCHUP_START_PX)))
            gain = self.AUTO_FOLLOW_KP + self.AUTO_FOLLOW_CATCHUP_BOOST*catchup
            outputs[axis] = feedforward + gain*position_error*center_scale + integral

        self.follow_previous_time = now
        speed = math.hypot(*self.target_velocity)
        if speed < self.AUTO_FOLLOW_QUIET_SPEED:
            if self.follow_slow_since is None:
                self.follow_slow_since = now
            elif now - self.follow_slow_since >= self.AUTO_FOLLOW_QUIET_DURATION:
                self.follow_active = False
                self.follow_probe_completed = True
                self.follow_integral = {"x": 0.0, "y": 0.0}
                self.follow_previous_error = {"x": None, "y": None}
                self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
                self.follow_previous_time = 0.0
                self.follow_slow_since = None
                self.follow_command_sign = {"x": 0, "y": 0}
                self.follow_command_candidate = {"x": 0, "y": 0}
                self.follow_command_count = {"x": 0, "y": 0}
                self._stop_motor()
                self._log("AUTO: Target motion no longer sustained; returning to stationary centering.")
        else:
            self.follow_slow_since = None

        if max(abs(dx), abs(dy)) > 180:
            self.follow_active = False
            self.follow_integral = {"x": 0.0, "y": 0.0}
            self.follow_previous_error = {"x": None, "y": None}
            self.follow_filtered_rate = {"x": 0.0, "y": 0.0}
            self.follow_reversal_candidate = {"x": 0, "y": 0}
            self.follow_reversal_count = {"x": 0, "y": 0}
            self.follow_command_sign = {"x": 0, "y": 0}
            self.follow_command_candidate = {"x": 0, "y": 0}
            self.follow_command_count = {"x": 0, "y": 0}
            self.follow_previous_time = 0.0
            self._log("AUTO: Follow error exceeded 180px; handing back to centering.")
            return

        command = {"x": outputs["x"], "y": outputs["y"]}
        for axis in ("x", "y"):
            value = command[axis]
            sign = 1 if value > 0 else -1 if value < 0 else 0
            previous = self.follow_command_sign[axis]
            if sign == 0:
                self.follow_command_candidate[axis] = 0
                self.follow_command_count[axis] = 0
            elif previous == 0 or sign == previous:
                self.follow_command_sign[axis] = sign
                self.follow_command_candidate[axis] = 0
                self.follow_command_count[axis] = 0
            else:
                if self.follow_command_candidate[axis] == sign:
                    self.follow_command_count[axis] += 1
                else:
                    self.follow_command_candidate[axis] = sign
                    self.follow_command_count[axis] = 1
                if self.follow_command_count[axis] >= self.AUTO_FOLLOW_COMMAND_REVERSAL_CONFIRMATIONS:
                    self.follow_command_sign[axis] = sign
                    self.follow_command_candidate[axis] = 0
                    self.follow_command_count[axis] = 0
                else:
                    command[axis] = abs(value)*previous

        dominant = max(abs(command["x"]), abs(command["y"]))
        secondary = max(self.AUTO_FOLLOW_SECONDARY_AXIS_MIN, dominant*self.AUTO_FOLLOW_SECONDARY_AXIS_RATIO)
        vector_active = math.hypot(command["x"], command["y"]) >= self.AUTO_FOLLOW_COMMAND_DEADBAND
        move_x = vector_active and abs(command["x"]) >= secondary
        move_y = vector_active and abs(command["y"]) >= secondary
        if not move_x and not move_y:
            if self.motor_active:
                self._stop_motor()
            self.precision_active = False
            self.follow_command_sign = {"x": 0, "y": 0}
            self.follow_command_candidate = {"x": 0, "y": 0}
            self.follow_command_count = {"x": 0, "y": 0}
            self.follow_previous_time = now
            return
        direction = self._direction(command["x"], command["y"], move_x, move_y)
        demand = max(abs(command["x"]) if move_x else 0.0, abs(command["y"]) if move_y else 0.0)
        strength = self.AUTO_FOLLOW_MIN_STRENGTH + (self.AUTO_FOLLOW_MAX_STRENGTH-self.AUTO_FOLLOW_MIN_STRENGTH)*min(1.0, demand/0.12)
        if self._send_move(direction, strength, now):
            self.continuous_active = True
            self.precision_active = False
            self.x_was_moving, self.y_was_moving = move_x, move_y
            self.pulse_until = 0.0
            self.next_correction = 0.0

    def _update_stationary(self, dx, dy, now):
        threshold_x = self.AUTO_DEADBAND_X if self.x_was_moving else self.AUTO_RESTART_DEADBAND
        threshold_y = self.AUTO_DEADBAND_Y if self.y_was_moving else self.AUTO_RESTART_DEADBAND
        for axis, value in (("x", dx), ("y", dy)):
            blocked = self.precision_blocked[axis]
            if blocked is not None:
                sign, magnitude = blocked
                if (value == 0 or (1 if value > 0 else -1) != sign
                        or abs(value) <= magnitude-3 or abs(value) >= magnitude+4):
                    self.precision_blocked[axis] = None
                    self.precision_no_progress[axis] = 0
        move_x = abs(dx) > threshold_x and self.precision_blocked["x"] is None
        move_y = abs(dy) > threshold_y and self.precision_blocked["y"] is None
        if not move_x and not move_y:
            was_active = self.x_was_moving or self.y_was_moving or self.motor_active or self.precision_active
            if self.motor_active:
                self._stop_motor()
                self.idle_motion_samples.clear()
            self.continuous_active = False
            self.precision_active = False
            self.pulse_until = 0.0
            self.next_correction = 0.0
            self.x_was_moving = self.y_was_moving = False
            if was_active:
                self._log(f"AUTO: Centered within {self.AUTO_RESTART_DEADBAND}px restart deadband; holding.")
            return

        self.x_was_moving, self.y_was_moving = move_x, move_y
        direction = self._direction(dx, dy, move_x, move_y)
        error = max(abs(dx) if move_x else 0, abs(dy) if move_y else 0)
        if self.precision_active:
            if error > self.AUTO_CONTINUOUS_EXIT_ERROR:
                self.precision_active = False
                if self.motor_active:
                    self._stop_motor()
                self.pulse_until = self.next_correction = 0.0
        elif error <= self.AUTO_CONTINUOUS_ERROR:
            self.precision_active = True
            if self.motor_active and self.continuous_active:
                self._stop_motor()
            self.continuous_active = False
            self.pulse_until = self.next_correction = 0.0

        if not self.precision_active:
            progress = min(1.0, max(0.0, (error-self.AUTO_RESTART_DEADBAND)/
                                    (self.AUTO_FULL_SPEED_ERROR-self.AUTO_RESTART_DEADBAND)))
            strength = self.AUTO_MIN_STRENGTH + (self.AUTO_MAX_STRENGTH-self.AUTO_MIN_STRENGTH)*progress
            self._send_move(direction, strength, now)
            self.continuous_active = True
            self.pulse_until = self.next_correction = 0.0
            return

        self.continuous_active = False
        if self.motor_active:
            if now < self.pulse_until:
                return
            pulse = self.precision_pulse_start
            self._stop_motor()
            if pulse is not None:
                start_dx, start_dy, pulse_direction = pulse
                commanded_x = "left" in pulse_direction or "right" in pulse_direction
                commanded_y = "up" in pulse_direction or "down" in pulse_direction
                for axis, before, after, commanded in (
                    ("x", start_dx, dx, commanded_x), ("y", start_dy, dy, commanded_y)
                ):
                    if not commanded:
                        continue
                    if abs(after) >= abs(before)-1:
                        self.precision_no_progress[axis] += 1
                    else:
                        self.precision_no_progress[axis] = 0
                    if self.precision_no_progress[axis] >= 2:
                        self.precision_blocked[axis] = (1 if after > 0 else -1 if after < 0 else 0, abs(after))
                        self.precision_no_progress[axis] = 0
                        self._log(f"AUTO: Holding {axis.upper()} precision correction; two pulses made no measurable progress.")
            self.precision_pulse_start = None
            self.next_correction = now + self.AUTO_PRECISION_SETTLE_TIME
            return

        if now < self.next_correction:
            return
        ratio = min(1.0, max(0.0, (error-self.AUTO_RESTART_DEADBAND)/
                             (self.AUTO_CONTINUOUS_ERROR-self.AUTO_RESTART_DEADBAND)))
        strength = self.AUTO_PRECISION_MIN_STRENGTH + (self.AUTO_PRECISION_MAX_STRENGTH-self.AUTO_PRECISION_MIN_STRENGTH)*ratio
        pulse_ms = self.AUTO_PRECISION_MIN_PULSE_MS + (self.AUTO_PRECISION_MAX_PULSE_MS-self.AUTO_PRECISION_MIN_PULSE_MS)*ratio
        if self._send_move(direction, strength, now):
            self.precision_pulse_start = (dx, dy, direction)
            self.pulse_until = now + pulse_ms/1000.0
