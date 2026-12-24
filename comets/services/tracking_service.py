
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np


# Original DWARF Mini tracker settings
BOX_SIZE = 50
AUTO_BOX_SEARCH_SIZE = 180
AUTO_BOX_MIN_AREA = 18
AUTO_BOX_MAX_SIZE = 150
AUTO_BOX_PADDING = 0.18

RECOVERY_TIMEOUT = 3.0
RECOVERY_SEARCH_SCALE = 5.0
RECOVERY_MIN_SEARCH = 250
RECOVERY_MATCH_THRESHOLD = 0.72

APPEARANCE_MATCH_THRESHOLD = 0.38
APPEARANCE_FAILURE_FRAMES = 4

PREDICTION_HORIZON = 0.20
PREDICTION_MAX_SPEED = 600.0
PREDICTION_MAX_OFFSET = 120.0

BOX_SIZE_MODES = ["AUTO", "SMALL", "MEDIUM", "LARGE"]
BOX_SIZE_VALUES = {
    "SMALL": 24,
    "MEDIUM": 50,
    "LARGE": 90,
}


@dataclass
class TrackingResult:
    active: bool = False
    status: str = "No target selected"
    box: Optional[tuple] = None
    confidence: float = 0.0
    appearance_score: float = 0.0
    recovery_score: float = 0.0
    lost: bool = False
    recovered: bool = False
    frame: Optional[np.ndarray] = field(default=None, repr=False, compare=False)
    display_image: object = field(default=None, repr=False, compare=False)


class TrackingService:

    def __init__(self):
        self.tracker = None
        self.target_template = None
        self.last_good_box = None
        self.latest_frame = None

        self.tracking = False
        self.lost_since = None
        self.appearance_failures = 0
        self.tracking_confidence = 0.0
        self.recovery_score = 0.0

        self.box_size_mode = "AUTO"

        self.predictive_enabled = False
        self.motion_samples = deque(maxlen=8)

        self.result = TrackingResult()

    @staticmethod
    def create_tracker():
        if hasattr(cv2, "TrackerCSRT_create"):
            return cv2.TrackerCSRT_create()
        return cv2.legacy.TrackerCSRT_create()

    def set_box_size_mode(self, mode: str) -> bool:
        mode = mode.upper()

        if mode not in BOX_SIZE_MODES:
            return False

        self.box_size_mode = mode
        return True

    def cycle_box_size_mode(self) -> str:
        index = BOX_SIZE_MODES.index(self.box_size_mode)
        index = (index + 1) % len(BOX_SIZE_MODES)
        self.box_size_mode = BOX_SIZE_MODES[index]
        return self.box_size_mode

    def process_frame(self, frame):
        """Cache the latest wide-camera frame and update tracking."""

        if frame is None or frame.size == 0:
            return self.result

        # Frames are immutable after submission; retain the reference to avoid
        # copying a full-resolution image on every tracking update.
        self.latest_frame = frame

        if not self.tracking:
            return self.result

        result = self._update_tracking(frame)
        result.frame = frame
        return result

    def start_tracking(self, x: int, y: int) -> bool:
        """Select a target using coordinates in the original camera frame."""

        if self.latest_frame is None:
            return False

        frame = self.latest_frame
        frame_h, frame_w = frame.shape[:2]

        x = max(0, min(frame_w - 1, int(x)))
        y = max(0, min(frame_h - 1, int(y)))

        automatic_box = self._estimate_object_box(frame, x, y)
        box = self._apply_box_size_mode(frame, x, y, automatic_box)

        left, top, width, height, method = box

        if width < 4 or height < 4:
            return False

        selected = frame[
            top:top + height,
            left:left + width
        ]

        if selected.size == 0:
            return False

        self.tracker = self.create_tracker()

        initialized = self.tracker.init(
            frame,
            (left, top, width, height)
        )

        if initialized is False:
            self.stop_tracking()
            return False

        self.target_template = cv2.cvtColor(
            selected,
            cv2.COLOR_BGR2GRAY
        ).copy()

        self.last_good_box = (
            left,
            top,
            width,
            height
        )

        self.tracking = True
        self.lost_since = None
        self.appearance_failures = 0
        self.tracking_confidence = 1.0
        self.recovery_score = 0.0

        self.motion_samples.clear()
        self.motion_samples.append(
            (
                time.monotonic(),
                left + width // 2,
                top + height // 2
            )
        )

        self.result = TrackingResult(
            active=True,
            status=f"Tracking ({method})",
            box=self.last_good_box,
            confidence=1.0,
            frame=frame
        )

        print(
            f"TARGET SELECTED: {method}, "
            f"box=({left}, {top}, {width}, {height})"
        )

        return True

    def stop_tracking(self) -> None:
        self.tracker = None
        self.target_template = None
        self.last_good_box = None

        self.tracking = False
        self.lost_since = None
        self.appearance_failures = 0
        self.tracking_confidence = 0.0
        self.recovery_score = 0.0

        self.motion_samples.clear()

        self.result = TrackingResult(
            active=False,
            status="Tracking stopped"
        )

    def _apply_box_size_mode(self, frame, center_x, center_y, automatic_box):
        if self.box_size_mode == "AUTO":
            return automatic_box

        size = BOX_SIZE_VALUES[self.box_size_mode]
        height, width = frame.shape[:2]

        left = max(0, min(width - size, int(center_x - size / 2)))
        top = max(0, min(height - size, int(center_y - size / 2)))

        actual_width = min(size, width - left)
        actual_height = min(size, height - top)

        return (
            left,
            top,
            actual_width,
            actual_height,
            f"{self.box_size_mode.lower()} {size}x{size}"
        )

    def _estimate_object_box(self, frame, center_x, center_y):
        frame_h, frame_w = frame.shape[:2]

        half_search = AUTO_BOX_SEARCH_SIZE // 2

        roi_left = max(0, center_x - half_search)
        roi_top = max(0, center_y - half_search)
        roi_right = min(frame_w, center_x + half_search + 1)
        roi_bottom = min(frame_h, center_y + half_search + 1)

        roi = frame[roi_top:roi_bottom, roi_left:roi_right]

        local_x = center_x - roi_left
        local_y = center_y - roi_top

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)

        median = float(cv2.medianBlur(gray, 5).mean())

        lower = int(max(15, 0.55 * median))
        upper = int(min(220, max(lower + 25, 1.35 * median)))

        edges = cv2.Canny(gray, lower, upper)

        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (3, 3)
        )

        edges = cv2.morphologyEx(
            edges,
            cv2.MORPH_CLOSE,
            kernel,
            iterations=2
        )

        contours, _ = cv2.findContours(
            edges,
            cv2.RETR_LIST,
            cv2.CHAIN_APPROX_SIMPLE
        )

        candidates = []

        for contour in contours:
            area = cv2.contourArea(contour)

            if area < AUTO_BOX_MIN_AREA:
                continue

            bx, by, bw, bh = cv2.boundingRect(contour)

            if bw < 5 or bh < 5:
                continue

            if bw > AUTO_BOX_MAX_SIZE or bh > AUTO_BOX_MAX_SIZE:
                continue

            if cv2.pointPolygonTest(
                contour,
                (float(local_x), float(local_y)),
                False
            ) < 0:
                continue

            candidates.append((area, bx, by, bw, bh))

        if candidates:
            candidates.sort(key=lambda item: item[0])

            _, bx, by, bw, bh = candidates[0]

            pad_x = max(4, int(bw * AUTO_BOX_PADDING))
            pad_y = max(4, int(bh * AUTO_BOX_PADDING))

            left = max(0, roi_left + bx - pad_x)
            top = max(0, roi_top + by - pad_y)

            right = min(
                frame_w,
                roi_left + bx + bw + pad_x
            )

            bottom = min(
                frame_h,
                roi_top + by + bh + pad_y
            )

            if right - left >= 12 and bottom - top >= 12:
                return (
                    left,
                    top,
                    right - left,
                    bottom - top,
                    "edge contour"
                )

        half = BOX_SIZE // 2

        left = max(0, center_x - half)
        top = max(0, center_y - half)

        right = min(frame_w, left + BOX_SIZE)
        bottom = min(frame_h, top + BOX_SIZE)

        left = max(0, right - BOX_SIZE)
        top = max(0, bottom - BOX_SIZE)

        return (
            left,
            top,
            right - left,
            bottom - top,
            "50x50 fallback"
        )

    def _check_target_appearance(self, frame, box):
        if self.target_template is None:
            return 1.0

        x, y, w, h = [int(v) for v in box]

        frame_h, frame_w = frame.shape[:2]

        left = max(0, x)
        top = max(0, y)
        right = min(frame_w, x + w)
        bottom = min(frame_h, y + h)

        if right - left < 4 or bottom - top < 4:
            return -1.0

        patch_gray = cv2.cvtColor(
            frame[top:bottom, left:right],
            cv2.COLOR_BGR2GRAY
        )

        template_h, template_w = self.target_template.shape[:2]

        patch_gray = cv2.resize(
            patch_gray,
            (template_w, template_h),
            interpolation=cv2.INTER_AREA
        )

        patch_gray = cv2.GaussianBlur(
            patch_gray,
            (3, 3),
            0
        )

        template_gray = cv2.GaussianBlur(
            self.target_template,
            (3, 3),
            0
        )

        if (
            float(patch_gray.std()) < 3.0
            or float(template_gray.std()) < 3.0
        ):
            return -1.0

        result = cv2.matchTemplate(
            patch_gray,
            template_gray,
            cv2.TM_CCOEFF_NORMED
        )

        return float(result[0, 0])

    def _predicted_target_center(self, now=None):
        if not self.predictive_enabled:
            return None

        if len(self.motion_samples) < 3:
            return None

        now = time.monotonic() if now is None else now

        t0, x0, y0 = self.motion_samples[0]
        t1, x1, y1 = self.motion_samples[-1]

        elapsed = t1 - t0

        if elapsed < 0.06 or elapsed > 0.8:
            return None

        vx = (x1 - x0) / elapsed
        vy = (y1 - y0) / elapsed

        speed = math.hypot(vx, vy)

        if speed > PREDICTION_MAX_SPEED:
            scale = PREDICTION_MAX_SPEED / speed
            vx *= scale
            vy *= scale

        age = max(0.0, min(0.25, now - t1))
        horizon = PREDICTION_HORIZON + age

        dx = max(
            -PREDICTION_MAX_OFFSET,
            min(PREDICTION_MAX_OFFSET, vx * horizon)
        )

        dy = max(
            -PREDICTION_MAX_OFFSET,
            min(PREDICTION_MAX_OFFSET, vy * horizon)
        )

        return (
            int(round(x1 + dx)),
            int(round(y1 + dy))
        )

    def _attempt_reacquire(self, frame):
        if self.target_template is None or self.last_good_box is None:
            return False, None, 0.0

        frame_h, frame_w = frame.shape[:2]

        x, y, w, h = self.last_good_box

        search_center = (
            self._predicted_target_center()
            if self.predictive_enabled
            else None
        )

        if search_center is None:
            search_cx = x + w // 2
            search_cy = y + h // 2
        else:
            search_cx, search_cy = search_center

        base_radius = max(
            RECOVERY_MIN_SEARCH,
            int(max(w, h) * RECOVERY_SEARCH_SCALE)
        )
        lost_duration = (
            0.0 if self.lost_since is None
            else max(0.0, time.monotonic() - self.lost_since)
        )
        frame_radius = max(frame_w, frame_h)
        expansion = min(1.0, lost_duration / RECOVERY_TIMEOUT)
        radius = int(round(
            base_radius + (frame_radius - base_radius) * expansion
        ))

        left = max(0, search_cx - radius)
        top = max(0, search_cy - radius)

        right = min(frame_w, search_cx + radius)
        bottom = min(frame_h, search_cy + radius)

        search = frame[top:bottom, left:right]

        th, tw = self.target_template.shape[:2]

        if search.shape[0] < th or search.shape[1] < tw:
            return False, None, 0.0

        search_gray = cv2.cvtColor(
            search,
            cv2.COLOR_BGR2GRAY
        )

        result = cv2.matchTemplate(
            search_gray,
            self.target_template,
            cv2.TM_CCOEFF_NORMED
        )

        _, max_score, _, max_location = cv2.minMaxLoc(result)

        if max_score < RECOVERY_MATCH_THRESHOLD:
            return False, None, float(max_score)

        new_x = left + max_location[0]
        new_y = top + max_location[1]

        new_box = (new_x, new_y, tw, th)

        candidate_tracker = self.create_tracker()
        initialized = candidate_tracker.init(frame, new_box)

        if initialized is False:
            print("TARGET REACQUISITION FAILED: tracker initialization failed.")
            return False, None, float(max_score)

        self.tracker = candidate_tracker
        self.last_good_box = new_box

        print(
            f"TARGET REACQUIRED: match score {max_score:.2f} "
            f"at ({new_x}, {new_y})."
        )

        return True, new_box, float(max_score)

    def _update_tracking(self, frame):
        now = time.monotonic()

        try:
            success, box = self.tracker.update(frame)
        except Exception as exc:
            print(
                "TRACKING UPDATE ERROR: "
                f"{type(exc).__name__}: {exc}"
            )
            success, box = False, None

        appearance_score = -1.0

        if success:
            try:
                x, y, w, h = [int(v) for v in box]
                frame_height, frame_width = frame.shape[:2]
                valid_box = (
                    w > 0
                    and h > 0
                    and x >= 0
                    and y >= 0
                    and x + w <= frame_width
                    and y + h <= frame_height
                )
            except (TypeError, ValueError, OverflowError):
                valid_box = False

            if not valid_box:
                print("TRACKING UPDATE REJECTED: invalid bounding box.")
                success = False
            else:
                box = (x, y, w, h)
                appearance_score = self._check_target_appearance(
                    frame,
                    box
                )

            raw_confidence = max(
                0.0,
                min(1.0, (appearance_score - 0.15) / 0.75)
            )

            self.tracking_confidence = (
                0.70 * self.tracking_confidence
                + 0.30 * raw_confidence
            )

            if appearance_score < APPEARANCE_MATCH_THRESHOLD:
                self.appearance_failures += 1
            else:
                self.appearance_failures = 0

            if self.appearance_failures >= APPEARANCE_FAILURE_FRAMES:
                success = False

        if success:
            x, y, w, h = [int(v) for v in box]

            self.last_good_box = (x, y, w, h)

            self.motion_samples.append(
                (now, x + w // 2, y + h // 2)
            )

            self.lost_since = None
            self.recovery_score = 0.0

            self.result = TrackingResult(
                active=True,
                status="Tracking",
                box=self.last_good_box,
                confidence=self.tracking_confidence,
                appearance_score=appearance_score
            )

            return self.result

        if self.lost_since is None:
            self.lost_since = now

        recovered, new_box, score = self._attempt_reacquire(frame)

        self.recovery_score = score

        if recovered:
            x, y, w, h = new_box

            self.motion_samples.clear()
            self.motion_samples.append(
                (now, x + w // 2, y + h // 2)
            )

            self.lost_since = None
            self.appearance_failures = 0
            self.tracking_confidence = max(
                self.tracking_confidence,
                score
            )

            self.result = TrackingResult(
                active=True,
                status="Target reacquired",
                box=new_box,
                confidence=self.tracking_confidence,
                recovery_score=score,
                recovered=True
            )

            return self.result

        if now - self.lost_since >= RECOVERY_TIMEOUT:
            print("TARGET LOST: recovery timed out.")
            self.stop_tracking()

            self.result.status = "Target lost"
            self.result.lost = True

            return self.result

        self.result = TrackingResult(
            active=True,
            status="Searching for target",
            box=self.last_good_box,
            confidence=self.tracking_confidence,
            appearance_score=appearance_score,
            recovery_score=score
        )

        return self.result
