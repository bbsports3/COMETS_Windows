from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage


def focus_sharpness(image: QImage) -> float:
    """Measure scene-wide detail while reducing domination by one foreground object."""
    if image is None or image.isNull():
        return 0.0

    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width = gray.width()
    height = gray.height()
    if width < 48 or height < 48:
        return 0.0

    stride = gray.bytesPerLine()
    pixels = np.frombuffer(bytes(gray.constBits()), dtype=np.uint8)
    pixels = pixels.reshape(height, stride)[:, :width]

    # Ignore edge artifacts, then score a 3x3 grid independently. Taking the
    # median makes one very sharp foreground object less influential than
    # detail distributed across the broader scene (for example, the background).
    x0, x1 = int(width * 0.15), int(width * 0.85)
    y0, y1 = int(height * 0.15), int(height * 0.85)
    roi = pixels[y0:y1, x0:x1]
    if roi.size == 0:
        return 0.0

    region_scores = []
    for row in range(3):
        for column in range(3):
            xa = int(column * roi.shape[1] / 3)
            xb = int((column + 1) * roi.shape[1] / 3)
            ya = int(row * roi.shape[0] / 3)
            yb = int((row + 1) * roi.shape[0] / 3)
            region = roi[ya:yb, xa:xb]
            if region.shape[0] >= 8 and region.shape[1] >= 8:
                region_scores.append(
                    float(cv2.Laplacian(region, cv2.CV_64F).var())
                )

    if not region_scores:
        return 0.0
    return float(np.median(region_scores))

class AutofocusService(QObject):
    """Bounded, cancellable contrast autofocus using discrete focus steps."""

    status_changed = Signal(str)
    running_changed = Signal(bool)
    finished = Signal(str)

    NEAR = 1
    FAR = 0
    STEPS_PER_SAMPLE = 20
    FINE_SCAN_STEPS = 12
    # Search the complete focus travel instead of limiting each direction
    # to an arbitrary number of commands. The total remains hard-bounded.
    MAX_STEPS_PER_DIRECTION = 1600
    MAX_TOTAL_STEPS = 1600
    MAX_RETURN_STEPS = 160
    FRAME_SETTLE_COUNT = 2
    POSITION_TIMEOUT_MS = 3000
    FRAME_TIMEOUT_MS = 3000
    STEP_INTERVAL_MS = 100
    SHARPNESS_IMPROVEMENT = 0.01
    SHARPNESS_DECLINE = 0.015
    STOP_AFTER_DECLINES = 3
    PEAK_CONFIRMATION_SAMPLES = 4
    MIN_SHARPNESS = 0.05

    def __init__(self, telescope, camera, parent=None):
        super().__init__(parent)
        self.telescope = telescope
        self.camera = camera
        self._running = False
        self._phase = "idle"
        self._direction = self.NEAR
        self._position = None
        self._best_position = None
        self._best_score = 0.0
        self._start_score = 0.0
        self._declines = 0
        self._peak_confirmation_remaining = None
        self._steps_total = 0
        self._steps_this_direction = 0
        self._batch_remaining = 0
        self._frames_remaining = 0
        self._latest_image = None
        self._position_before_step = None
        self._returning = False
        self._fine_scanning = False
        self._fine_steps_remaining = 0
        self._near_position_delta = None
        self._return_steps = 0
        self._start_position = None
        self._return_target = None
        self._after_return = None
        self._fine_prep_remaining = 0
        self._fine_prep_active = False
        self._far_limit_timeouts = 0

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

    def start(self) -> bool:
        if self._running or not self.telescope.is_connected():
            return False
        position = self.telescope.latest_focus_position
        if self._latest_image is None or self._latest_image.isNull():
            self.status_changed.emit("Waiting for the live telephoto image.")
            return False

        self._running = True
        self.running_changed.emit(True)
        self._phase = "baseline" if position is not None else "initializing"
        # Focus position 0 is the Mini's NEAR travel limit. Starting a
        # NEAR sweep there cannot produce a position update, so search FAR
        # first instead of timing out before autofocus has actually moved.
        self._direction = self.FAR if position is not None and position <= 0 else self.NEAR
        self._position = position
        self._start_position = position
        self._best_position = position
        self._best_score = 0.0
        self._start_score = 0.0
        self._declines = 0
        self._peak_confirmation_remaining = None
        self._steps_total = 0
        self._steps_this_direction = 0
        self._returning = False
        self._fine_scanning = False
        self._fine_steps_remaining = 0
        self._near_position_delta = None
        self._return_steps = 0
        self._frames_remaining = self.FRAME_SETTLE_COUNT
        if position is None:
            self.status_changed.emit("Initializing focus position with one NEAR step…")
            self._position_before_step = None
            self._last_command_direction = self.NEAR
            if not self.telescope.camera_focus_step(self.NEAR):
                self._finish("Autofocus stopped: could not initialize the focus position.")
                return False
            self._timer.start(self.POSITION_TIMEOUT_MS)
        else:
            self.status_changed.emit("Measuring starting focus…")
            self._timer.start(self.FRAME_TIMEOUT_MS)
        return True

    def cancel(self) -> None:
        if not self._running:
            return
        self._timer.stop()
        self._pace_timer.stop()
        self._finish("Autofocus cancelled. Focus remains at its current position.")

    def _on_frame(self, image: QImage) -> None:
        if image.isNull():
            return
        self._latest_image = image
        if not self._running or self._phase not in ("baseline", "settling"):
            return
        self._frames_remaining -= 1
        if self._frames_remaining <= 0:
            self._timer.stop()
            self._evaluate_image()

    def _on_focus_position(self, position: int) -> None:
        if not self._running:
            return
        if self._phase == "initializing":
            self._timer.stop()
            self._position = position
            self._start_position = position
            self._best_position = position
            self._steps_total += 1
            self._phase = "baseline"
            self._frames_remaining = self.FRAME_SETTLE_COUNT
            self.status_changed.emit(
                f"Focus position initialized at {position:,}. Measuring starting focus…"
            )
            self._timer.start(self.FRAME_TIMEOUT_MS)
            return
        if self._phase != "step_wait" or position == self._position_before_step:
            return

        previous_position = self._position_before_step
        self._timer.stop()
        self._position = position
        self._steps_total += 1
        self._far_limit_timeouts = 0

        if self._position_before_step is not None:
            delta = position - previous_position
            if delta:
                # Store the position change produced by a NEAR step. If the
                # first observed movement is FAR, invert it to infer NEAR.
                self._near_position_delta = (
                    delta if self._last_command_direction == self.NEAR else -delta
                )

        if self._returning:
            if self._position == self._return_target:
                self._on_return_complete()
            else:
                self._pace_timer.start(self.STEP_INTERVAL_MS)
            return

        if self._fine_prep_active:
            self._fine_prep_remaining -= 1
            if self._fine_prep_remaining <= 0:
                self._fine_prep_active = False
                self._fine_scanning = True
                self._fine_steps_remaining = self.FINE_SCAN_STEPS
                self._phase = "settling"
                self._frames_remaining = self.FRAME_SETTLE_COUNT
                self._timer.start(self.FRAME_TIMEOUT_MS)
                self.status_changed.emit(f"Fine focus check at position {self._position:,}…")
            else:
                self._phase = "fine_prep"
                self._pace_timer.start(self.STEP_INTERVAL_MS)
            return

        if self._fine_scanning:
            self._phase = "settling"
            self._frames_remaining = self.FRAME_SETTLE_COUNT
            self._timer.start(self.FRAME_TIMEOUT_MS)
            self.status_changed.emit(
                f"Fine focus check at position {self._position:,}…"
            )
            return

        self._steps_this_direction += 1
        self._batch_remaining -= 1
        if self._batch_remaining > 0:
            self._pace_timer.start(self.STEP_INTERVAL_MS)
        else:
            self._phase = "settling"
            self._frames_remaining = self.FRAME_SETTLE_COUNT
            self._timer.start(self.FRAME_TIMEOUT_MS)
            self.status_changed.emit(
                f"Checking focus at position {self._position:,}…"
            )

    def _evaluate_image(self) -> None:
        score = focus_sharpness(self._latest_image)
        if score < self.MIN_SHARPNESS:
            self._finish(
                "Autofocus stopped: the image has too little detail for a reliable focus measurement."
            )
            return

        if self._phase == "baseline":
            self._best_score = score
            self._start_score = score
            self._best_position = self._position
            self._begin_batch()
            return

        if self._fine_scanning:
            if score > self._best_score:
                self._best_score = score
                self._best_position = self._position
            self._fine_steps_remaining -= 1
            if self._fine_steps_remaining <= 0:
                self._begin_return_to_best()
            else:
                self._pace_timer.start(self.STEP_INTERVAL_MS)
            return

        # A few declining samples can be a noisy local peak. Confirm a
        # provisional peak with a short, bounded FAR look-ahead rather than
        # sweeping the entire mechanical range. If a better score appears,
        # keep it and restart the confirmation window.
        improved = score > self._best_score
        if improved:
            self._best_score = score
            self._best_position = self._position
            if self._peak_confirmation_remaining is not None:
                self._peak_confirmation_remaining = self.PEAK_CONFIRMATION_SAMPLES

        if self._peak_confirmation_remaining is not None:
            if not improved:
                self._peak_confirmation_remaining -= 1
            self.status_changed.emit(
                f"Focus sample at {self._position:,}: sharpness {score:.1f}; "
                f"best {self._best_score:.1f} at {self._best_position:,}; "
                f"peak confirmation "
                f"{self.PEAK_CONFIRMATION_SAMPLES - self._peak_confirmation_remaining}/"
                f"{self.PEAK_CONFIRMATION_SAMPLES}."
            )
            if self._peak_confirmation_remaining <= 0:
                self.status_changed.emit(
                    f"Focus peak confirmed near {self._best_position:,}; "
                    "returning for fine focus…"
                )
                self._begin_return(self._best_position, "fine")
                return
        else:
            if score < self._best_score * (1.0 - self.SHARPNESS_DECLINE):
                self._declines += 1
            else:
                self._declines = 0

            self.status_changed.emit(
                f"Focus sample at {self._position:,}: sharpness {score:.1f}; "
                f"best {self._best_score:.1f} at {self._best_position:,}; "
                f"declines {self._declines}/{self.STOP_AFTER_DECLINES}."
            )

            if self._declines >= self.STOP_AFTER_DECLINES:
                if self._direction == self.NEAR:
                    self._direction = self.FAR
                    self._steps_this_direction = 0
                    self._declines = 0
                    self.status_changed.emit(
                        "No sharper focus found on the NEAR side; reversing to search FAR…"
                    )
                    self._begin_batch()
                    return

                # Begin a 12-sample look-ahead (normally 96 focus positions).
                # This is long enough to pass a nearby false peak without
                # paying the cost of a full-range sweep.
                self._peak_confirmation_remaining = self.PEAK_CONFIRMATION_SAMPLES

        if self._steps_total >= self.MAX_TOTAL_STEPS:
            self.status_changed.emit(
                "Search safety limit reached; returning to the best focus position…"
            )
            self._begin_return(self._best_position, "fine")
            return

        self._begin_batch()

    def _begin_batch(self) -> None:
        remaining = min(
            self.STEPS_PER_SAMPLE,
            self.MAX_STEPS_PER_DIRECTION - self._steps_this_direction,
            self.MAX_TOTAL_STEPS - self._steps_total,
        )
        if remaining <= 0:
            self._begin_return(self._best_position, "fine")
            return
        self._batch_remaining = remaining
        self.status_changed.emit(
            f"Autofocusing: {'NEAR' if self._direction == self.NEAR else 'FAR'} "
            f"coarse search · position {self._position:,}"
        )
        self._send_next_step()

    def _begin_fine_scan(self) -> None:
        # Called only after the FAR sweep has returned to the best coarse
        # position. Move six NEAR steps, then sample every position while
        # stepping twelve times FAR, centering the refinement around the peak.
        self._fine_scanning = False
        near_delta = abs(self._near_position_delta or 1)
        near_travel_available = max(0, int(abs(self._best_position or 0) / near_delta))
        self._fine_prep_remaining = min(
            self.FINE_SCAN_STEPS // 2,
            near_travel_available,
        )
        self._direction = self.NEAR
        if self._fine_prep_remaining <= 0:
            self._fine_scanning = True
            self._fine_steps_remaining = self.FINE_SCAN_STEPS
            self._phase = "settling"
            self._frames_remaining = self.FRAME_SETTLE_COUNT
            self._timer.start(self.FRAME_TIMEOUT_MS)
            self.status_changed.emit("Fine focus: checking positions from the best measured point…")
            return
        self._fine_prep_active = True
        self._phase = "fine_prep"
        self.status_changed.emit("Fine focus: moving to the near side of the best region…")
        self._send_next_step()

    def _send_next_step(self) -> None:
        if not self._running:
            return
        if self._returning:
            if self._position == self._return_target:
                self._on_return_complete()
                return
            if self._return_steps >= self.MAX_RETURN_STEPS:
                self._finish("Autofocus stopped: the requested focus position could not be reached within the safe return-step limit.")
                return
            if self._near_position_delta is None:
                self._finish("Autofocus stopped: could not determine the focus-position direction.")
                return
            toward_target = (self._return_target - self._position) * self._near_position_delta
            direction = self.NEAR if toward_target > 0 else self.FAR
        elif self._phase == "fine_prep" or self._fine_prep_active:
            direction = self.NEAR
        elif self._fine_scanning:
            direction = self.FAR
        else:
            direction = self._direction

        self._position_before_step = self._position
        self._last_command_direction = direction
        self._fine_prep_active = self._phase == "fine_prep" or self._fine_prep_active
        if not self.telescope.camera_focus_step(direction):
            self._finish("Autofocus stopped: could not send a single focus step.")
            return
        if self._returning:
            self._return_steps += 1
        self._phase = "step_wait"
        self._timer.start(self.POSITION_TIMEOUT_MS)

    def _begin_return(self, target: int, after: str) -> None:
        self._returning = True
        self._return_target = target
        self._after_return = after
        self._phase = "returning"
        self._return_steps = 0
        self.status_changed.emit(f"Returning to focus position {target:,}…")
        if self._position == target:
            self._on_return_complete()
        else:
            self._send_next_step()

    def _on_return_complete(self) -> None:
        self._returning = False
        self._phase = "idle"
        after = self._after_return
        self._after_return = None
        if after == "start":
            self._direction = self.FAR
            self._steps_this_direction = 0
            self._declines = 0
            self._far_limit_timeouts = 0
            self.status_changed.emit("Starting FAR coarse sweep…")
            self._begin_batch()
        elif after == "fine":
            # At the hard NEAR limit, the normal NEAR-then-FAR fine scan
            # cannot run. Keep the best measured position instead.
            if self._best_position is not None and self._best_position <= 0:
                self._finish_success()
            else:
                self._begin_fine_scan()
        else:
            self._finish_success()

    def _begin_return_to_best(self) -> None:
        self._begin_return(self._best_position, "finish")

    def _on_timeout(self) -> None:
        if not self._running:
            return
        if self._phase == "step_wait":
            # The NEAR endpoint is explicitly observable as position zero.
            # Reverse immediately there and sweep continuously through the
            # remaining range; returning to the starting position would waste
            # travel and could leave the actual focus peak undiscovered.
            if (
                not self._returning
                and not self._fine_scanning
                and self._last_command_direction == self.NEAR
                and self._position is not None
                and self._position <= 0
                and self._near_position_delta is not None
            ):
                self._timer.stop()
                self._direction = self.FAR
                self._steps_this_direction = 0
                self._declines = 0
                self.status_changed.emit("NEAR focus limit reached; reversing and continuing the full-range search…")
                self._begin_batch()
                return

            # FAR has no documented numeric endpoint. Require two consecutive
            # no-position-update attempts before treating it as a travel limit;
            # a single missed notification is more likely a transient delay.
            if (
                not self._returning
                and not self._fine_scanning
                and self._last_command_direction == self.FAR
            ):
                self._timer.stop()
                self._far_limit_timeouts += 1
                if self._far_limit_timeouts < 2:
                    self.status_changed.emit("No FAR position update; checking the endpoint once more…")
                    self._send_next_step()
                    return
                self.status_changed.emit("FAR focus limit reached; returning to the sharpest measured position…")
                self._begin_return(self._best_position, "fine")
                return

            self._finish(
                "Autofocus stopped: the Mini did not report the focus-position change. "
                "No further focus commands were sent."
            )
        elif self._phase in ("baseline", "settling"):
            self._finish(
                "Autofocus stopped: the telephoto stream did not provide the required "
                "focus-measurement frames in time. Focus was left at its current position."
            )

    def _finish_success(self) -> None:
        if hasattr(self.telescope, "record_autofocus_reference"):
            self.telescope.record_autofocus_reference()
        self._finish(
            f"Autofocus complete. Best focus position: {self._best_position:,} "
            f"(sharpness {self._best_score:.1f})."
        )

    def _finish(self, message: str) -> None:
        self._timer.stop()
        self._pace_timer.stop()
        self._running = False
        self._phase = "idle"
        self._returning = False
        self._fine_scanning = False
        self.running_changed.emit(False)
        self.status_changed.emit(message)
        self.finished.emit(message)
