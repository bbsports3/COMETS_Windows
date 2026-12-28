from datetime import datetime
import json
from pathlib import Path
import math
import time

import cv2
import numpy as np

from comets.config.settings import AppSettings


H_FOV = 42.65
V_FOV = 24.45
TELE_H_FOV = 2.14
TELE_V_FOV = 1.20


PANORAMA_OVERLAP = 0.45
PANORAMA_SLEW_STRENGTH = 0.080
PANORAMA_SLEW_PULSE_SECONDS = 0.090
PANORAMA_SLEW_SETTLE_SECONDS = 0.32
PANORAMA_FINAL_SETTLE_SECONDS = 0.85
PANORAMA_SLEW_DEADBAND_PX = 18.0
PANORAMA_SLEW_MAX_PULSES = 1000

class MosaicService:
    def __init__(self, telescope, settings=None):
        self.telescope = telescope
        self.settings = settings or AppSettings()
        self.output_dir = None
        self.active = False
        self.tiles = []
        self.grid_size = (0, 0)
        self.selection = None
        self.captured_tiles = []
        self.alignment_state = "IDLE"
        self.alignment_message = ""

        self.master_rect = None
        self.scene_transform = np.eye(3, dtype=np.float64)
        self.slew_start_rect = None
        self.slew_target = None
        self.slew_transform = np.eye(3, dtype=np.float64)

        self.slew_start_gray = None
        self.flow_previous_gray = None
        self.slew_start_points = None
        self.slew_track_points = None

        self.slew_pulse_until = 0.0
        self.slew_settle_until = 0.0
        self.slew_final_settle_until = 0.0
        self.slew_final_settle_start_transform = None

        self.slew_pulse_count = 0
        self.slew_no_flow_count = 0
        self.tile_index = 0

    @staticmethod
    
    def _gray(frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return cv2.resize(
            gray,
            None,
            fx=0.5,
            fy=0.5,
            interpolation=cv2.INTER_AREA,
        )
    
    @staticmethod
    def _track_fixed_reference(
        start_gray,
        previous_gray,
        current_gray,
        start_points,
        previous_points,
        max_step=45.0,
    ):
        if (
            start_gray is None
            or previous_gray is None
            or current_gray is None
            or start_points is None
            or previous_points is None
            or len(previous_points) < 16
        ):
            return None, start_points, previous_points, 0, None

        next_points, status, _ = cv2.calcOpticalFlowPyrLK(
            previous_gray,
            current_gray,
            previous_points.reshape(-1, 1, 2),
            None,
            winSize=(31, 31),
            maxLevel=4,
            criteria=(
                cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
                30,
                0.02,
            ),
        )

        if next_points is None or status is None:
            return None, start_points[:0], previous_points[:0], 0, None

        next_points = next_points.reshape(-1, 2)
        old_points = previous_points.reshape(-1, 2)
        origin_points = start_points.reshape(-1, 2)

        good = status.reshape(-1).astype(bool)
        step = np.linalg.norm((next_points - old_points) * 2.0, axis=1)
        good &= np.isfinite(next_points).all(axis=1)
        good &= step <= float(max_step)

        origin_points = origin_points[good]
        next_points = next_points[good]

        if len(origin_points) < 20:
            return None, origin_points, next_points, int(len(origin_points)), None

        origin_full = origin_points * 2.0
        current_full = next_points * 2.0

        _, mask = cv2.findHomography(
            origin_full.reshape(-1, 1, 2),
            current_full.reshape(-1, 1, 2),
            cv2.RANSAC,
            3.0,
            maxIters=3000,
            confidence=0.995,
        )

        if mask is None:
            return None, origin_points, next_points, 0, None

        inliers = mask.reshape(-1).astype(bool)
        count = int(np.count_nonzero(inliers))

        if count < 20 or count / float(len(origin_full)) < 0.45:
            return None, origin_points, next_points, count, None

        inlier_xy = origin_full[inliers]
        span_x = float(np.ptp(inlier_xy[:, 0]))
        span_y = float(np.ptp(inlier_xy[:, 1]))

        image_h, image_w = start_gray.shape[:2]

        if span_x < image_w * 0.18 or span_y < image_h * 0.12:
            return None, origin_points, next_points, count, None

        deltas = current_full[inliers] - origin_full[inliers]
        dx, dy = np.median(deltas, axis=0)

        projected = origin_full[inliers] + np.array([dx, dy])
        residuals = np.linalg.norm(
            projected - current_full[inliers],
            axis=1,
        )
        median_residual = (
            float(np.median(residuals)) if len(residuals) else 999.0
        )

        if median_residual > 12.0:
            return None, origin_points, next_points, count, median_residual

        transform = np.array(
            [
                [1.0, 0.0, float(dx)],
                [0.0, 1.0, float(dy)],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

        return transform, origin_points, next_points, count, median_residual
    
    @staticmethod
    def _transform_point(transform, x, y):
        point = np.array([[[float(x), float(y)]]], dtype=np.float32)
        result = cv2.perspectiveTransform(point, transform)
        return float(result[0, 0, 0]), float(result[0, 0, 1])

    @staticmethod
    def _transform_rect(rect, transform):
        x1, y1, x2, y2 = rect
        corners = np.array(
            [[
                [x1, y1],
                [x2, y1],
                [x2, y2],
                [x1, y2],
            ]],
            dtype=np.float32,
        )
        result = cv2.perspectiveTransform(corners, transform)[0]
        return (
            int(round(float(result[:, 0].min()))),
            int(round(float(result[:, 1].min()))),
            int(round(float(result[:, 0].max()))),
            int(round(float(result[:, 1].max()))),
        )
    
    def begin_alignment(self, frame, tile_index=0) -> bool:
        if not self.active or not self.tiles or not self.selection:
            self.alignment_message = "No active tile plan"
            return False

        if frame is None or frame.size == 0:
            self.alignment_message = "No camera frame"
            return False

        if tile_index < 0 or tile_index >= len(self.tiles):
            self.alignment_message = "Invalid tile index"
            return False

        tile = self.tiles[tile_index]

        gray = self._gray(frame)
        points = cv2.goodFeaturesToTrack(
            gray,
            maxCorners=700,
            qualityLevel=0.008,
            minDistance=6,
            blockSize=7,
        )

        if points is None or len(points) < 20:
            self.alignment_state = "FAILED"
            self.alignment_message = "Not enough scene features for alignment"
            return False

        if self.master_rect is None:
            self.master_rect = tuple(self.selection)

        self.slew_start_rect = self._transform_rect(
            self.master_rect,
            self.scene_transform,
        )
        self.slew_target = self._transform_point(
            self.scene_transform,
            float(tile[5]),
            float(tile[6]),
        )
        self.slew_transform = np.eye(3, dtype=np.float64)

        self.slew_start_gray = gray.copy()
        self.flow_previous_gray = gray.copy()
        self.slew_start_points = points.copy()
        self.slew_track_points = points.copy()

        self.slew_pulse_until = 0.0
        self.slew_settle_until = 0.0
        self.slew_final_settle_until = 0.0
        self.slew_final_settle_start_transform = None

        self.slew_pulse_count = 0
        self.slew_no_flow_count = 0
        self.tile_index = tile_index

        self.alignment_state = "SLEW"
        self.alignment_message = f"Aligning tile {tile[0]:02d}"
        return True
    
    def update_alignment(self, frame):
        if self.alignment_state != "SLEW":
            return self.alignment_state

        if frame is None or frame.size == 0:
            return self.alignment_state

        now = time.monotonic()
        current_gray = self._gray(frame)

        transform, start_points, track_points, inliers, residual = (
            self._track_fixed_reference(
                self.slew_start_gray,
                self.flow_previous_gray,
                current_gray,
                self.slew_start_points,
                self.slew_track_points,
                max_step=45.0,
            )
        )

        self.flow_previous_gray = current_gray
        self.slew_start_points = start_points
        self.slew_track_points = track_points

        if transform is None:
            self.slew_no_flow_count += 1

            if self.slew_no_flow_count >= 8:
                self.telescope.stop_motor()
                self.alignment_state = "FAILED"
                self.alignment_message = "Scene tracking lost - alignment stopped"

            return self.alignment_state

        self.slew_no_flow_count = 0
        self.slew_transform = transform

        target_x, target_y = self._transform_point(
            self.slew_transform,
            self.slew_target[0],
            self.slew_target[1],
        )

        height, width = frame.shape[:2]
        error_x = target_x - width / 2.0
        error_y = target_y - height / 2.0

        if self.slew_final_settle_until > 0.0:
            if (
                abs(error_x) > PANORAMA_SLEW_DEADBAND_PX
                or abs(error_y) > PANORAMA_SLEW_DEADBAND_PX
            ):
                self.slew_final_settle_until = 0.0
                self.slew_final_settle_start_transform = None
            elif now < self.slew_final_settle_until:
                return self.alignment_state
            else:
                start_transform = self.slew_final_settle_start_transform
                post_stop_delta = np.linalg.norm(
                    self.slew_transform[:2, 2]
                    - start_transform[:2, 2]
                )

                if post_stop_delta > 12.0:
                    self.slew_final_settle_until = (
                        now + PANORAMA_FINAL_SETTLE_SECONDS
                    )
                    self.slew_final_settle_start_transform = (
                        self.slew_transform.copy()
                    )
                    return self.alignment_state

                self.telescope.stop_motor()
                self.scene_transform = (
                    self.slew_transform @ self.scene_transform
                )
                self.selection = self._transform_rect(
                    self.master_rect,
                    self.scene_transform,
                )
                self.alignment_state = "MANUAL_READY"
                self.alignment_message = "Tile aligned"
                return self.alignment_state

        if now < self.slew_pulse_until:
            return self.alignment_state

        if self.slew_pulse_until > 0.0:
            self.telescope.stop_motor()
            self.slew_pulse_until = 0.0
            self.slew_settle_until = now + PANORAMA_SLEW_SETTLE_SECONDS
            return self.alignment_state

        if now < self.slew_settle_until:
            return self.alignment_state

        if (
            abs(error_x) <= PANORAMA_SLEW_DEADBAND_PX
            and abs(error_y) <= PANORAMA_SLEW_DEADBAND_PX
        ):
            self.telescope.stop_motor()
            self.slew_final_settle_until = (
                now + PANORAMA_FINAL_SETTLE_SECONDS
            )
            self.slew_final_settle_start_transform = (
                self.slew_transform.copy()
            )
            self.alignment_message = "Final settling..."
            return self.alignment_state

        if self.slew_pulse_count >= PANORAMA_SLEW_MAX_PULSES:
            self.telescope.stop_motor()
            self.alignment_state = "FAILED"
            self.alignment_message = "Alignment pulse limit reached"
            return self.alignment_state

        direction_x = "right" if error_x > 0 else "left"
        direction_y = "down" if error_y > 0 else "up"

        if abs(error_x) <= PANORAMA_SLEW_DEADBAND_PX:
            direction = direction_y
        elif abs(error_y) <= PANORAMA_SLEW_DEADBAND_PX:
            direction = direction_x
        else:
            direction = f"{direction_y}_{direction_x}"

        if not self.telescope.move(
            direction,
            strength=PANORAMA_SLEW_STRENGTH,
        ):
            self.telescope.stop_motor()
            self.alignment_state = "FAILED"
            self.alignment_message = "Telescope movement command failed"
            return self.alignment_state

        self.slew_pulse_count += 1
        self.slew_pulse_until = now + PANORAMA_SLEW_PULSE_SECONDS

        return self.alignment_state
    
    def start_planning(self) -> bool:
        if self.active:
            return False

        base_dir = Path(__file__).resolve().parents[2] / "Panoramas"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = base_dir / f"Panorama_{timestamp}"

        try:
            output_dir.mkdir(parents=True, exist_ok=False)
        except OSError:
            return False

        self.output_dir = output_dir
        self.active = True
        self.tiles = []
        self.grid_size = (0, 0)
        self.selection = None
        self.master_rect = None
        self.scene_transform = np.eye(3, dtype=np.float64)
        self.alignment_state = "IDLE"
        self.alignment_message = ""
        return True

    def plan_tiles(self, rect, frame_shape):
        if not rect:
            return [], (0, 0)

        h, w = frame_shape[:2]
        x1, y1, x2, y2 = rect

        tile_w = max(2.0, w * TELE_H_FOV / H_FOV)
        tile_h = max(2.0, h * TELE_V_FOV / V_FOV)

        overlap_percent = max(10, min(70, int(self.settings.mosaic_overlap_percent)))
        overlap = overlap_percent / 100.0
        step_x = tile_w * (1.0 - overlap)
        step_y = tile_h * (1.0 - overlap)

        def centers(lo, hi, tile, step):
            extent = max(1.0, hi - lo)
            if extent <= tile:
                return [(lo + hi) / 2.0]

            count = int(math.ceil((extent - tile) / step)) + 1
            first = lo + tile / 2.0
            last = hi - tile / 2.0

            if count <= 1:
                return [(lo + hi) / 2.0]

            return [
                first + i * (last - first) / (count - 1)
                for i in range(count)
            ]

        xs = centers(x1, x2, tile_w, step_x)
        ys = centers(y1, y2, tile_h, step_y)

        tiles = []

        for row, cy in enumerate(ys):
            col_order = (
                range(len(xs))
                if row % 2 == 0
                else range(len(xs) - 1, -1, -1)
            )

            for col in col_order:
                cx = xs[col]
                pointing_x = cx - self.settings.tele_boresight_offset_x
                pointing_y = cy - self.settings.tele_boresight_offset_y

                tile_number = len(tiles) + 1

                tiles.append((
                    tile_number,
                    cx,
                    cy,
                    tile_w,
                    tile_h,
                    pointing_x,
                    pointing_y,
                ))

        self.tiles = tiles
        self.grid_size = (len(xs), len(ys))
        self.selection = rect
        self.captured_tiles = []
        self.write_manifest()

        return tiles, self.grid_size

    def validate_plan(self, rect, frame_shape, tiles):
        h, w = frame_shape[:2]

        if not rect or not tiles:
            return False, False, "No tile plan"

        x1, y1, x2, y2 = rect

        left = min(cx - tw / 2 for _, cx, cy, tw, th, px, py in tiles)
        top = min(cy - th / 2 for _, cx, cy, tw, th, px, py in tiles)
        right = max(cx + tw / 2 for _, cx, cy, tw, th, px, py in tiles)
        bottom = max(cy + th / 2 for _, cx, cy, tw, th, px, py in tiles)

        covered = (
            left <= x1 + 0.01
            and top <= y1 + 0.01
            and right >= x2 - 0.01
            and bottom >= y2 - 0.01
        )

        within_frame = (
            left >= 0
            and top >= 0
            and right <= w
            and bottom <= h
        )

        if not covered:
            message = "WARNING: selected area is NOT fully covered"
        elif not within_frame:
            message = "WARNING: some planned tiles extend beyond the wide frame"
        else:
            message = "Coverage check PASSED: selected area fully covered"

        return covered, within_frame, message

    def save_manifest(self, completed_tiles=None, complete=False):
        if not self.output_dir:
            return False

        if completed_tiles is not None:
            self.captured_tiles = list(completed_tiles)

        if not self.grid_size[0] or not self.grid_size[1]:
            return False

        columns, rows = self.grid_size
        manifest = {
            "version": 1,
            "columns": columns,
            "rows": rows,
            "total_tiles": len(self.tiles),
            "complete": bool(complete),
            "tiles": self.captured_tiles,
        }

        destination = self.output_dir / "mosaic_manifest.json"
        temporary = destination.with_suffix(".json.tmp")

        try:
            temporary.write_text(
                json.dumps(manifest, indent=2),
                encoding="utf-8",
            )
            temporary.replace(destination)
            return True
        except OSError as exc:
            print(f"Could not save mosaic manifest: {exc}")
            return False

    def cancel(self) -> None:
        if self.alignment_state == "SLEW":
            self.telescope.stop_motor()

        self.alignment_state = "IDLE"
        self.alignment_message = "Mosaic cancelled"

        self.slew_pulse_until = 0.0
        self.slew_settle_until = 0.0
        self.slew_final_settle_until = 0.0

        self.active = False
        self.output_dir = None
        self.tiles = []
        self.grid_size = (0, 0)
        self.selection = None
        self.captured_tiles = []

    def write_manifest(self, complete=False) -> None:
        self.save_manifest(complete=complete)

    def record_captured_tile(
        self,
        path,
        tile_index: int,
        focus_position=None,
        focus_action=None,
        focus_diagnostics=None,
    ) -> None:
        columns, rows = self.grid_size

        if columns <= 0 or rows <= 0 or not 0 <= tile_index < len(self.tiles):
            raise ValueError("Invalid mosaic tile index or grid.")

        row = tile_index // columns
        position_in_row = tile_index % columns
        column = (
            position_in_row
            if row % 2 == 0
            else columns - 1 - position_in_row
        )

        entry = {
            "number": tile_index + 1,
            "row": row,
            "column": column,
            "filename": Path(path).name,
            "focus_position": (
                int(focus_position) if focus_position is not None else None
            ),
            "focus_action": focus_action or "not_recorded",
            "focus_check": dict(focus_diagnostics or {}),
        }

        self.captured_tiles = [
            item for item in self.captured_tiles
            if item["number"] != tile_index + 1
        ]
        self.captured_tiles.append(entry)
        self.captured_tiles.sort(key=lambda item: item["number"])
        self.write_manifest()
