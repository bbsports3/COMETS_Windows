from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from comets.services.autofocus_service import focus_sharpness


class FocusCheckService(QObject):
    """Quickly test whether the current focus is clearly off a local sharpness peak."""

    status_changed = Signal(str)
    finished = Signal(bool, str)

    NEAR = 1
    FAR = 0
    PROBE_STEPS = 2
    FRAME_SETTLE_COUNT = 2
    POSITION_TIMEOUT_MS = 3000
    FRAME_TIMEOUT_MS = 3000
    STEP_INTERVAL_MS = 100
    SHARPNESS_IMPROVEMENT = 0.20
    MIN_SHARPNESS = 0.05

    def __init__(self, telescope, camera, parent=None):
        super().__init__(parent)
        self.telescope = telescope
        self.camera = camera
        self._running = False
        self._phase = "idle"
        self._position = None
        self._start_position = None
        self._position_before_step = None
        self._last_direction = None
        self._near_step_delta = None
        self._restoring = False
        self._restore_steps = 0
        self._steps_remaining = 0
        self._frames_remaining = 0
        self._scores = {}
        self.last_diagnostics = {}
        self._latest_image = None
        self._after_sample = None

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._pace_timer = QTimer(self)
        self._pace_timer.setSingleShot(True)
        self._pace_timer.timeout.connect(self._send_next_step)

        self.camera.tele_frame_ready.connect(self._on_frame)
        self.telescope.focus_position_changed.connect(self._on_focus_position)

    @property
    def is_running(self) -> bool:
        return self._running

    @classmethod
    def should_refocus(cls, baseline: float, near: float, far: float) -> bool:
        """Require one direction to improve while the opposite direction worsens.

        A genuine focus shift should produce a directional response around the
        current position: one probe gets sharper and the other gets softer.
        Requiring a 20% gain in the improving direction helps reject noise.
        """
        if baseline < cls.MIN_SHARPNESS:
            return False

        threshold = baseline * (1.0 + cls.SHARPNESS_IMPROVEMENT)
        near_improves = near >= cls.MIN_SHARPNESS and near > threshold
        far_improves = far >= cls.MIN_SHARPNESS and far > threshold

        return (
            (near_improves and far < baseline)
            or (far_improves and near < baseline)
        )

    def start(self) -> bool:
        if self._running or not self.telescope.is_connected():
            return False
        position = self.telescope.latest_focus_position
        if position is None or self._latest_image is None or self._latest_image.isNull():
            self.status_changed.emit(
                "Quick focus check unavailable; keeping current focus."
            )
            return False

        self._running = True
        self._phase = "baseline"
        self._position = position
        self._start_position = position
        self._scores = {}
        self.last_diagnostics = {
            "starting_focus_position": int(position),
            "current_sharpness": None,
            "near_sharpness": None,
            "far_sharpness": None,
            "decision": "pending",
            "reason": "Quick focus check in progress.",
        }
        self._near_step_delta = None
        self._restoring = False
        self._restore_steps = 0
        self._frames_remaining = self.FRAME_SETTLE_COUNT
        self.status_changed.emit("Checking focus around the current position…")
        self._timer.start(self.FRAME_TIMEOUT_MS)
        return True

    def cancel(self) -> None:
        if not self._running:
            return
        self._timer.stop()
        self._pace_timer.stop()
        if self._position != self._start_position:
            self._restore_to_start("Quick focus check cancelled.")
        else:
            self._finish(False, "Quick focus check cancelled.")

    def _on_frame(self, image) -> None:
        if image.isNull():
            return
        self._latest_image = image
        if not self._running or self._phase not in (
            "baseline", "near_sample", "far_sample"
        ):
            return
        self._frames_remaining -= 1
        if self._frames_remaining <= 0:
            self._timer.stop()
            self._evaluate_sample()

    def _evaluate_sample(self) -> None:
        score = focus_sharpness(self._latest_image)
        if self._phase == "baseline":
            self._scores["baseline"] = score
            self.status_changed.emit("Checking a nearby NEAR focus position…")
            self._begin_steps(self.NEAR, self.PROBE_STEPS, "near_sample")
        elif self._phase == "near_sample":
            self._scores["near"] = score
            self.status_changed.emit("Checking a nearby FAR focus position…")
            self._begin_steps(self.FAR, self.PROBE_STEPS, "near_return")
        elif self._phase == "far_sample":
            self._scores["far"] = score
            self._begin_steps(self.NEAR, self.PROBE_STEPS, "finish")

    def _begin_steps(self, direction: int, count: int, after: str) -> None:
        self._last_direction = direction
        self._steps_remaining = count
        self._after_sample = after
        self._phase = "stepping"
        self._send_next_step()

    def _send_next_step(self) -> None:
        if not self._running:
            return
        if self._steps_remaining <= 0:
            self._after_steps()
            return
        self._position_before_step = self._position
        if not self.telescope.camera_focus_step(self._last_direction):
            self._stop_with_restore(
                "Quick focus check could not move the focus motor."
            )
            return
        self._phase = "step_wait"
        self._timer.start(self.POSITION_TIMEOUT_MS)

    def _on_focus_position(self, position: int) -> None:
        if not self._running or self._phase not in ("step_wait", "restore_wait"):
            return
        if position == self._position_before_step:
            return
        self._timer.stop()
        previous_position = self._position
        self._position = position

        if self._phase == "restore_wait":
            if self._position == self._start_position:
                self._finish(False, "Quick focus check stopped; original focus restored.")
            else:
                self._send_restore_step()
            return

        if self._last_direction == self.NEAR and self._near_step_delta is None:
            self._near_step_delta = position - previous_position
        self._steps_remaining -= 1
        if self._steps_remaining > 0:
            self._pace_timer.start(self.STEP_INTERVAL_MS)
        else:
            self._after_steps()

    def _after_steps(self) -> None:
        if self._after_sample == "near_sample":
            self._begin_sample("near_sample")
        elif self._after_sample == "near_return":
            if self._position != self._start_position:
                self._stop_with_restore(
                    "Quick focus check could not return to its starting position."
                )
                return
            self.status_changed.emit("Checking a nearby FAR focus position…")
            self._begin_steps(self.FAR, self.PROBE_STEPS, "far_sample")
        elif self._after_sample == "far_sample":
            self._begin_sample("far_sample")
        elif self._after_sample == "finish":
            if self._position != self._start_position:
                self._stop_with_restore(
                    "Quick focus check could not restore the starting position."
                )
                return
            baseline = self._scores.get("baseline", 0.0)
            near = self._scores.get("near", 0.0)
            far = self._scores.get("far", 0.0)
            needs_refocus = self.should_refocus(baseline, near, far)
            reason = (
                "One direction improved by at least 20% while the opposite "
                "direction became less sharp."
                if needs_refocus
                else (
                    "Insufficient image detail for a reliable measurement."
                    if baseline < self.MIN_SHARPNESS
                    else "No direction showed the required 20% improvement "
                    "with a decrease in the opposite direction."
                )
            )
            self.last_diagnostics = {
                "starting_focus_position": int(self._start_position),
                "current_sharpness": round(float(baseline), 4),
                "near_sharpness": round(float(near), 4),
                "far_sharpness": round(float(far), 4),
                "decision": "run_full_autofocus" if needs_refocus else "skip",
                "reason": reason,
            }
            if needs_refocus:
                self._finish(
                    True,
                    "A neighboring position is at least 20% sharper and clearly "
                    "outperforms the opposite probe; running full autofocus.",
                )
            elif baseline < self.MIN_SHARPNESS:
                self._finish(
                    False,
                    "Not enough image detail for a reliable quick focus check; "
                    "keeping current focus.",
                )
            else:
                self._finish(
                    False,
                    "Quick focus check found no strong, directional evidence of "
                    "a focus change; keeping current focus.",
                )

    def _begin_sample(self, phase: str) -> None:
        self._phase = phase
        self._frames_remaining = self.FRAME_SETTLE_COUNT
        self._timer.start(self.FRAME_TIMEOUT_MS)

    def _on_timeout(self) -> None:
        if not self._running:
            return
        if self._phase == "restore_wait":
            self._finish(
                False,
                "Quick focus check stopped; could not confirm restoration "
                "to the original focus position.",
            )
            return
        if self._position != self._start_position and self._near_step_delta:
            self._restore_to_start(
                "Quick focus check timed out; restoring the original focus position."
            )
            return
        self._finish(
            False,
            "Quick focus check timed out; no further focus commands were sent.",
        )

    def _stop_with_restore(self, reason: str) -> None:
        if self._position != self._start_position and self._near_step_delta:
            self._restore_to_start(reason)
        else:
            self._finish(False, reason)

    def _restore_to_start(self, reason: str) -> None:
        self._timer.stop()
        self._pace_timer.stop()
        self._restoring = True
        self._restore_reason = reason
        self._restore_steps = 0
        self.status_changed.emit("Restoring the original focus position…")
        self._send_restore_step()

    def _send_restore_step(self) -> None:
        if not self._running:
            return
        if self._position == self._start_position:
            self._finish(False, self._restore_reason)
            return
        if self._restore_steps >= 8 or not self._near_step_delta:
            self._finish(
                False,
                "Quick focus check stopped; unable to confirm restoration "
                "to the original focus position.",
            )
            return
        toward_start = (
            self._start_position - self._position
        ) * self._near_step_delta
        direction = self.NEAR if toward_start > 0 else self.FAR
        self._position_before_step = self._position
        if not self.telescope.camera_focus_step(direction):
            self._finish(
                False,
                "Quick focus check stopped; restoration command failed.",
            )
            return
        self._restore_steps += 1
        self._phase = "restore_wait"
        self._timer.start(self.POSITION_TIMEOUT_MS)

    def _finish(self, needs_refocus: bool, message: str) -> None:
        if self.last_diagnostics.get("decision") == "pending":
            self.last_diagnostics.update({
                "current_sharpness": (
                    round(float(self._scores["baseline"]), 4)
                    if "baseline" in self._scores else None
                ),
                "near_sharpness": (
                    round(float(self._scores["near"]), 4)
                    if "near" in self._scores else None
                ),
                "far_sharpness": (
                    round(float(self._scores["far"]), 4)
                    if "far" in self._scores else None
                ),
                "decision": "inconclusive",
                "reason": message,
            })
        self._timer.stop()
        self._pace_timer.stop()
        self._running = False
        self._phase = "idle"
        self._restoring = False
        self.finished.emit(needs_refocus, message)
