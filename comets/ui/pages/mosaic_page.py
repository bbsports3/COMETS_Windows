from pathlib import Path

import numpy as np
import cv2

from comets.services.stitch_service import StitchService
from comets.services.autofocus_service import AutofocusService
from comets.services.focus_check_service import FocusCheckService
from comets.services.mosaic_service import (
    H_FOV,
    V_FOV,
    TELE_H_FOV,
    TELE_V_FOV,
)

from PySide6.QtCore import Qt, QRectF, Signal, QEvent, QThread
from PySide6.QtGui import QImage, QPainter, QPen, QColor, QFont, QPixmap
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QFileDialog,
    QMessageBox,
    QDialog,
    QGraphicsView,
    QGraphicsScene,
)


class StitchWorker(QThread):
    result_ready = Signal(bool, str, object)
    progress = Signal(str)

    def __init__(self, stitch_service, folder, parent=None):
        super().__init__(parent)
        self.stitch_service = stitch_service
        self.folder = folder

    def run(self):
        try:
            self.stitch_service.progress_callback = self.progress.emit
            result = self.stitch_service.stitch_folder(self.folder)
            self.result_ready.emit(*result)
        except Exception as exc:
            self.result_ready.emit(
                False,
                f"Unexpected stitching error: {exc}",
                None,
            )
        finally:
            self.stitch_service.progress_callback = None

class MosaicView(QWidget):
    selection_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.image = None
        self.tele_image = None
        self.tele_fov = None
        self.active = False
        self.drag_start = None
        self.drag_end = None
        self.selection = None
        self.tiles = []
        self.overlay_transform = np.eye(3, dtype=np.float64)

        self.setMinimumHeight(330)
        self.setObjectName("VideoPlaceholder")
        self.setMouseTracking(True)

    def set_image(self, image):
        self.image = image
        self.update()

    def set_tele_image(self, image):
        self.tele_image = image
        self.update()

    def set_tele_fov(self, rect):
        self.tele_fov = rect
        self.update()

    def set_overlay_transform(self, transform):
        self.overlay_transform = transform.copy()
        self.update()

    @staticmethod
    def mosaic_transform_point(transform, x, y):
        point = np.array([[[float(x), float(y)]]], dtype=np.float32)
        result = cv2.perspectiveTransform(point, transform)
        return float(result[0, 0, 0]), float(result[0, 0, 1])

    @classmethod
    def mosaic_transform_rect(cls, rect, transform):
        x1, y1, x2, y2 = rect
        corners = [
            cls.mosaic_transform_point(transform, x1, y1),
            cls.mosaic_transform_point(transform, x2, y1),
            cls.mosaic_transform_point(transform, x2, y2),
            cls.mosaic_transform_point(transform, x1, y2),
        ]
        xs = [point[0] for point in corners]
        ys = [point[1] for point in corners]
        return (
            int(round(min(xs))),
            int(round(min(ys))),
            int(round(max(xs))),
            int(round(max(ys))),
        )

    def clear_selection(self):
        self.selection = None
        self.tiles = []
        self.drag_start = None
        self.drag_end = None
        self.update()

    def image_rect(self):
        if self.image is None or self.image.isNull():
            return QRectF()

        scale = min(
            self.width() / self.image.width(),
            self.height() / self.image.height(),
        )

        width = self.image.width() * scale
        height = self.image.height() * scale

        return QRectF(
            (self.width() - width) / 2,
            (self.height() - height) / 2,
            width,
            height,
        )

    def map_to_image(self, position):
        rect = self.image_rect()

        if rect.isEmpty() or not rect.contains(position):
            return None

        x = (position.x() - rect.left()) / rect.width()
        y = (position.y() - rect.top()) / rect.height()

        return (
            max(0, min(self.image.width() - 1, round(x * self.image.width()))),
            max(0, min(self.image.height() - 1, round(y * self.image.height()))),
        )

    def mousePressEvent(self, event):
        if not self.active or event.button() != Qt.MouseButton.LeftButton:
            return

        point = self.map_to_image(event.position())
        if point is None:
            return

        self.drag_start = point
        self.drag_end = point
        self.update()

    def mouseMoveEvent(self, event):
        if self.drag_start is None:
            return

        point = self.map_to_image(event.position())
        if point is not None:
            self.drag_end = point

            x1 = min(self.drag_start[0], point[0])
            y1 = min(self.drag_start[1], point[1])
            x2 = max(self.drag_start[0], point[0])
            y2 = max(self.drag_start[1], point[1])

            self.selection_changed.emit((x1, y1, x2, y2))
            self.update()

    def mouseReleaseEvent(self, event):
        if (
            not self.active
            or event.button() != Qt.MouseButton.LeftButton
            or self.drag_start is None
        ):
            return

        point = self.map_to_image(event.position())
        if point is not None:
            self.drag_end = point

        x1 = min(self.drag_start[0], self.drag_end[0])
        y1 = min(self.drag_start[1], self.drag_end[1])
        x2 = max(self.drag_start[0], self.drag_end[0])
        y2 = max(self.drag_start[1], self.drag_end[1])

        self.drag_start = None
        self.drag_end = None

        if x2 - x1 >= 35 and y2 - y1 >= 35:
            self.selection = (x1, y1, x2, y2)
            self.selection_changed.emit(self.selection)

        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(20, 20, 20))

        if self.image is None or self.image.isNull():
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Waiting for the live wide-camera feed...",
            )
            return

        display_rect = self.image_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(display_rect, self.image)
        if self.tele_image is not None and not self.tele_image.isNull():
            pip_width = min(280, int(display_rect.width() * 0.30))
            pip_height = int(pip_width * 9 / 16)
            pip_rect = QRectF(
                display_rect.right() - pip_width - 12,
                display_rect.top() + 12,
                pip_width,
                pip_height,
            )

            painter.fillRect(pip_rect, QColor(20, 20, 20))
            painter.drawImage(pip_rect, self.tele_image)
            painter.setPen(QPen(QColor(0, 255, 255), 2))
            painter.drawRect(pip_rect)

        selection = self.selection
        display_tiles = self.tiles

        if self.overlay_transform is not None:
            if selection is not None:
                selection = self.mosaic_transform_rect(
                    selection,
                    self.overlay_transform,
                )

            display_tiles = [
                (
                    number,
                    *self.mosaic_transform_point(
                        self.overlay_transform, cx, cy
                    ),
                    tw,
                    th,
                    *self.mosaic_transform_point(
                        self.overlay_transform, px, py
                    ),
                )
                for number, cx, cy, tw, th, px, py in self.tiles
            ]

        if self.drag_start is not None and self.drag_end is not None:
            x1 = min(self.drag_start[0], self.drag_end[0])
            y1 = min(self.drag_start[1], self.drag_end[1])
            x2 = max(self.drag_start[0], self.drag_end[0])
            y2 = max(self.drag_start[1], self.drag_end[1])
            selection = (x1, y1, x2, y2)

        sx = display_rect.width() / self.image.width()
        sy = display_rect.height() / self.image.height()

        def screen_point(x, y):
            return (
                display_rect.left() + x * sx,
                display_rect.top() + y * sy,
            )

        if selection:
            x1, y1, x2, y2 = selection
            left, top = screen_point(x1, y1)
            right, bottom = screen_point(x2, y2)

            painter.setPen(QPen(QColor(0, 255, 255), 2))
            painter.drawRect(QRectF(left, top, right - left, bottom - top))

        for number, cx, cy, tw, th, px, py in display_tiles:
            tile_left, tile_top = screen_point(cx - tw / 2, cy - th / 2)
            tile_right, tile_bottom = screen_point(cx + tw / 2, cy + th / 2)

            painter.setPen(QPen(QColor(255, 180, 0), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(
                QRectF(
                    tile_left,
                    tile_top,
                    tile_right - tile_left,
                    tile_bottom - tile_top,
                )
            )

            center_x, center_y = screen_point(cx, cy)
            painter.setPen(QPen(QColor(255, 0, 0), 2))
            painter.setBrush(QColor(255, 0, 0))
            painter.drawEllipse(
                int(center_x - 4), int(center_y - 4), 8, 8
            )

            painter.setFont(QFont("Arial", 9, QFont.Weight.Bold))
            painter.setPen(QColor(255, 255, 255))
            painter.fillRect(
                QRectF(tile_left + 3, tile_top + 3, 25, 17),
                QColor(25, 25, 25),
            )
            painter.drawText(
                QRectF(tile_left + 3, tile_top + 3, 25, 17),
                Qt.AlignmentFlag.AlignCenter,
                f"{number:02d}",
            )
        if self.tele_fov is not None:
            x1, y1, x2, y2 = self.tele_fov
            left, top = screen_point(x1, y1)
            right, bottom = screen_point(x2, y2)

            painter.setPen(QPen(QColor(0, 255, 255), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(
                QRectF(left, top, right - left, bottom - top)
            )


class MosaicPage(QWidget):
    def __init__(self, camera, telescope, mosaic):
        super().__init__()

        self.camera = camera
        self.telescope = telescope
        self.mosaic = mosaic
        self.capture_in_progress = False
        self.sequence_active = False
        self.next_tile_index = 0
        self.completed_output_dir = None
        self.stitch_service = StitchService()
        self.stitch_worker = None
        self.autofocus = AutofocusService(telescope, camera, self)
        self.focus_check = FocusCheckService(telescope, camera, self)
        self._tile_autofocus_active = False
        self._next_tile_autofocus_warning = ""
        self._next_tile_focus_action = "not_recorded"
        self._next_tile_focus_diagnostics = {}

        layout = QVBoxLayout(self)

        title = QLabel("MOSAIC")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        self.view = MosaicView()
        layout.addWidget(self.view, 1)

        self.status = QLabel("Start a new mosaic, then drag over the wide view.")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(42)
        layout.addWidget(self.status)

        row = QHBoxLayout()

        self.new_button = QPushButton("NEW MOSAIC")
        self.align_button = QPushButton("ALIGN TILE 01")
        self.capture_button = QPushButton("CAPTURE")
        self.stitch_button = QPushButton("STITCH MOSAIC")
        self.cancel_button = QPushButton("CANCEL")

        self.buttons = [
            self.new_button,
            self.align_button,
            self.capture_button,
            self.stitch_button,
            self.cancel_button,
        ]

        for button in self.buttons:
            button.setMinimumHeight(50)
            button.setObjectName("ActionButton")
            row.addWidget(button)

        self.new_button.clicked.connect(self.start_mosaic)
        self.cancel_button.clicked.connect(self.cancel_mosaic)
        self.align_button.clicked.connect(self.align_tile)
        self.capture_button.clicked.connect(self.capture_current_tile)
        self.stitch_button.clicked.connect(self.stitch_mosaic)

        self.align_button.setEnabled(False)
        self.capture_button.setEnabled(False)
        self.cancel_button.setEnabled(False)

        layout.addLayout(row)

        self.camera.frame_ready.connect(self.show_frame)
        self.camera.tele_frame_ready.connect(self.view.set_tele_image)
        self.view.selection_changed.connect(self.plan_selection)
        self.camera.status_changed.connect(self.handle_camera_status)
        self.telescope.photo_captured.connect(self.handle_photo_captured)
        self.telescope.photo_capture_failed.connect(self.handle_photo_capture_failed)
        self.autofocus.status_changed.connect(self._on_tile_autofocus_status)
        self.autofocus.finished.connect(self._on_tile_autofocus_finished)
        self.focus_check.status_changed.connect(self._on_tile_focus_check_status)
        self.focus_check.finished.connect(self._on_tile_focus_check_finished)
        self.telescope.status_changed.connect(self._on_telescope_status)

    def stitch_mosaic(self):
        if self.capture_in_progress or self.sequence_active:
            self.status.setText("Wait for mosaic capture to finish before stitching.")
            return

        if self.stitch_worker is not None:
            self.status.setText("A stitching operation is already running.")
            return

        folder = self.completed_output_dir

        if folder is None or not Path(folder).is_dir():
            folder = QFileDialog.getExistingDirectory(
                self,
                "Select a folder containing captured mosaic tiles",
                str(Path("Panoramas").resolve()),
            )

            if not folder:
                self.status.setText("Stitching cancelled. Select a capture folder when ready.")
                return

        self.stitch_button.setEnabled(False)
        self.status.setText(
            "STITCHING MOSAIC\nPlease do not close COMETS or interrupt the process."
        )

        worker = StitchWorker(self.stitch_service, folder, self)
        self.stitch_worker = worker
        worker.progress.connect(self.handle_stitch_progress)
        worker.result_ready.connect(self.handle_stitch_result)
        worker.finished.connect(self.handle_stitch_worker_finished)
        worker.start()

    def handle_stitch_progress(self, message):
        self.status.setText(
            f"STITCHING MOSAIC\n{message}\nPlease wait..."
        )

    def handle_stitch_result(self, success, message, output_path):
        self.stitch_button.setEnabled(True)

        if success:
            self.status.setText(f"MOSAIC STITCHED! Saved: {output_path}")
            try:
                preview = PanoramaPreview(output_path, self)
                preview.exec()
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "Panorama preview failed",
                    "The panorama was stitched successfully, but the preview "
                    f"could not be opened:\n{exc}",
                )
        else:
            self.status.setText(f"Stitching failed: {message}")
            QMessageBox.warning(self, "Mosaic stitching failed", message)

    def handle_stitch_worker_finished(self):
        worker = self.stitch_worker
        self.stitch_worker = None
        if worker is not None:
            worker.deleteLater()
    def set_connection_status(self, message):
        self.status.setText(message)

    def _show_alignment_failure(self, reason):
        heading = (
            "SCENE TRACKING LOST — ALIGNMENT FAILED"
            if "tracking lost" in reason.lower()
            else "ALIGNMENT FAILED"
        )
        self.status.setText(
            f"{heading}\n"
            f"{reason}\n"
            "MOTORS STOPPED. DO NOT CAPTURE. Press CANCEL, then NEW MOSAIC "
            "and redraw the selection."
        )
        self.status.setStyleSheet(
            "QLabel { background-color: #7a1717; color: white; "
            "font-weight: bold; padding: 8px; border: 2px solid #ff5555; }"
        )

    def _on_telescope_status(self, status):
        if self.telescope.is_connected() or not (
            self.autofocus.is_running or self.focus_check.is_running
        ):
            return
        self._tile_autofocus_active = False
        self.autofocus.cancel()
        self.focus_check.cancel()
        self.sequence_active = False
        self.capture_in_progress = False
        self.status.setText(
            "Mosaic stopped: DWARF Mini disconnected during tile autofocus."
        )

    def _set_tile_progress(self, message):
        position = self.telescope.latest_focus_position
        focus_text = (
            f"Focus position: {position}"
            if position is not None
            else "Focus position: unavailable"
        )
        self.status.setText(f"{message}\n{focus_text}")

    def _on_tile_focus_check_status(self, message):
        if not self._tile_autofocus_active or not self.sequence_active:
            return
        tile_number = self.next_tile_index + 1
        self._set_tile_progress(
            f"Tile {tile_number:02d} focus check: {message}"
        )

    def _on_tile_focus_check_finished(self, needs_refocus, message):
        if not self._tile_autofocus_active or not self.sequence_active:
            return
        tile_number = self.next_tile_index + 1
        self._next_tile_focus_diagnostics = dict(
            getattr(self.focus_check, "last_diagnostics", {}) or {}
        )
        if needs_refocus:
            self._next_tile_focus_action = "quick_check_triggered_full_autofocus"
            self._next_tile_focus_diagnostics["decision"] = "run_full_autofocus"
            self._set_tile_progress(
                f"Tile {tile_number:02d}: focus changed. Running full autofocus..."
            )
            if self.autofocus.start():
                return
            self._next_tile_focus_action = "quick_check_refocus_unavailable"
            self._next_tile_focus_diagnostics["decision"] = "full_autofocus_unavailable"
            self._next_tile_focus_diagnostics["reason"] = (
                "Quick check requested autofocus, but full autofocus could not start."
            )
            self._next_tile_autofocus_warning = (
                "Full autofocus unavailable; using current focus. "
            )
        else:
            inconclusive = any(
                marker in message.lower()
                for marker in ("not enough image detail", "timed out", "could not")
            )
            self._next_tile_focus_action = (
                "quick_check_inconclusive"
                if inconclusive
                else "quick_check_kept_focus"
            )
            if self._next_tile_focus_diagnostics.get("decision") == "pending":
                self._next_tile_focus_diagnostics["decision"] = (
                    "inconclusive" if inconclusive else "skip"
                )
                self._next_tile_focus_diagnostics["reason"] = message
            self._set_tile_progress(f"Tile {tile_number:02d}: {message}")
        self._tile_autofocus_active = False
        self.request_tile_photo()

    def _on_tile_autofocus_status(self, message):
        if not self._tile_autofocus_active or not self.sequence_active:
            return
        tile_number = self.next_tile_index + 1
        self._set_tile_progress(f"Tile {tile_number:02d} autofocus: {message}")

    def _on_tile_autofocus_finished(self, message):
        if not self._tile_autofocus_active:
            return
        self._tile_autofocus_active = False
        if not self.sequence_active:
            return

        tile_number = self.next_tile_index + 1
        if self._next_tile_focus_diagnostics.get("starting_focus_position") is None:
            initialized_position = getattr(self.autofocus, "_start_position", None)
            if initialized_position is not None:
                self._next_tile_focus_diagnostics["starting_focus_position"] = int(
                    initialized_position
                )
        if message.startswith("Autofocus complete."):
            self._set_tile_progress(
                f"Tile {tile_number:02d} autofocus complete. Capturing photo..."
            )
        else:
            self._next_tile_focus_action = "autofocus_incomplete"
            self._next_tile_focus_diagnostics["decision"] = "autofocus_incomplete"
            self._next_tile_focus_diagnostics["reason"] = message
            self._next_tile_autofocus_warning = (
                "Autofocus did not complete; using current focus. "
            )
        self.request_tile_photo()

    def _prepare_tile_capture(self):
        if not self.sequence_active or self.capture_in_progress:
            return

        if self.autofocus.is_running or self._tile_autofocus_active:
            return

        tile_number = self.next_tile_index + 1
        self._next_tile_focus_diagnostics = {
            "starting_focus_position": self.telescope.latest_focus_position,
            "current_sharpness": None,
            "near_sharpness": None,
            "far_sharpness": None,
            "decision": "pending",
            "reason": "",
        }
        if not self.mosaic.settings.mosaic_per_tile_autofocus_enabled:
            self._next_tile_focus_action = "disabled"
            self._next_tile_focus_diagnostics["decision"] = "disabled"
            self._next_tile_focus_diagnostics["reason"] = (
                "Per-tile autofocus is disabled in Mosaic settings."
            )
            self.request_tile_photo()
            return

        self._tile_autofocus_active = True

        if self.next_tile_index == 0:
            if (
                hasattr(self.telescope, "has_unchanged_autofocus_reference")
                and self.telescope.has_unchanged_autofocus_reference()
            ):
                self._next_tile_focus_action = "initial_autofocus_reused"
                self._next_tile_focus_diagnostics["decision"] = "reuse_recent_autofocus"
                self._next_tile_focus_diagnostics["reason"] = (
                    "Reused recent autofocus because the telescope had not moved."
                )
                self._tile_autofocus_active = False
                self.status.setText(
                    f"Reusing recent autofocus; telescope has not moved. "
                    f"Capturing tile {tile_number:02d}..."
                )
                self.request_tile_photo()
                return
            self._next_tile_focus_action = "initial_full_autofocus"
            self._next_tile_focus_diagnostics["decision"] = "run_initial_autofocus"
            self._next_tile_focus_diagnostics["reason"] = (
                "Initial focus established for this mosaic."
            )
            self.status.setText(
                f"Establishing initial focus for tile {tile_number:02d}..."
            )
            started = self.autofocus.start()
            unavailable_message = "Initial autofocus unavailable; using current focus. "
        else:
            self._next_tile_focus_action = "quick_check_started"
            self.status.setText(
                f"Checking focus before tile {tile_number:02d}..."
            )
            started = self.focus_check.start()
            unavailable_message = "Quick focus check unavailable; using current focus. "

        if not started:
            self._tile_autofocus_active = False
            self._next_tile_focus_diagnostics["decision"] = "not_run"
            self._next_tile_focus_diagnostics["reason"] = unavailable_message.strip()
            self._next_tile_focus_action = (
                "initial_autofocus_unavailable"
                if self.next_tile_index == 0
                else "quick_check_unavailable"
            )
            self._next_tile_autofocus_warning = unavailable_message
            self.request_tile_photo()

    def handle_camera_status(self, message):
        if self.mosaic.alignment_state == "SLEW" and (
            message.startswith("Wide camera unavailable")
            or message.startswith("Wide stream interrupted")
            or message.startswith("Wide camera stopped")
        ):
            self.telescope.stop_motor()
            self.sequence_active = False
            self.mosaic.alignment_state = "FAILED"
            self.mosaic.alignment_message = "Wide camera lost - alignment stopped"
            self._show_alignment_failure(self.mosaic.alignment_message)
            self.align_button.setEnabled(False)
            self.capture_button.setEnabled(False)
            return

        if message.startswith((
            "Connecting to wide camera",
            "Wide camera live",
            "Wide camera unavailable",
            "Wide stream interrupted",
            "Wide camera stopped",
        )):
            self.status.setText(message)
    
    def handle_photo_captured(self, path):
        self.capture_in_progress = False
        self._tile_autofocus_active = False

        if not self.sequence_active:
            self.status.setText(f"Photo saved: {path}")
            return

        self.mosaic.record_captured_tile(
            path,
            self.next_tile_index,
            focus_position=self.telescope.latest_focus_position,
            focus_action=self._next_tile_focus_action,
            focus_diagnostics=self._next_tile_focus_diagnostics,
        )

        self.next_tile_index += 1

        if self.next_tile_index >= len(self.mosaic.tiles):
            self.sequence_active = False
            self.mosaic.write_manifest(complete=True)
            self.completed_output_dir = self.mosaic.output_dir
            tile_records = self.mosaic.captured_tiles
            autofocus_runs = sum(
                item.get("focus_action") in (
                    "initial_full_autofocus",
                    "quick_check_triggered_full_autofocus",
                    "autofocus_incomplete",
                )
                for item in tile_records
            )
            skipped = sum(
                item.get("focus_action") == "quick_check_kept_focus"
                for item in tile_records
            )
            inconclusive = sum(
                item.get("focus_action") == "quick_check_inconclusive"
                for item in tile_records
            )
            reused = sum(
                item.get("focus_action") == "initial_autofocus_reused"
                for item in tile_records
            )
            disabled = sum(
                item.get("focus_action") == "disabled"
                for item in tile_records
            )
            unavailable = sum(
                item.get("focus_action") in (
                    "quick_check_unavailable",
                    "initial_autofocus_unavailable",
                    "quick_check_refocus_unavailable",
                )
                for item in tile_records
            )
            start_position = (
                tile_records[0].get("focus_check", {}).get(
                    "starting_focus_position"
                )
                if tile_records else None
            )
            end_position = self.telescope.latest_focus_position
            position_summary = (
                f"Focus position: {start_position} → {end_position}"
                if start_position is not None and end_position is not None
                else "Focus position: unavailable"
            )
            self.status.setText(
                f"MOSAIC CAPTURE COMPLETE! {len(self.mosaic.tiles)} tiles saved.\n"
                f"Full autofocus runs: {autofocus_runs} | Skipped: {skipped} | "
                f"Inconclusive: {inconclusive} | Reused: {reused} | "
                f"Unavailable: {unavailable} | Disabled: {disabled}\n"
                f"{position_summary}\n"
                "Click STITCH MOSAIC to create your panorama."
            )
            self.new_button.setEnabled(True)
            self.stitch_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            return

        self.begin_tile_alignment(self.next_tile_index)

    def handle_photo_capture_failed(self, message):
        self.capture_in_progress = False
        self.sequence_active = False
        self._tile_autofocus_active = False
        if self.autofocus.is_running:
            self.autofocus.cancel()
        if self.focus_check.is_running:
            self.focus_check.cancel()
        self.stitch_button.setEnabled(True)
        self.status.setText(f"Capture failed: {message}")
    
    def begin_tile_alignment(self, tile_index):
        if tile_index >= len(self.mosaic.tiles):
            self.sequence_active = False
            self.status.setText("Invalid tile index.")
            return

        frame = getattr(self, "cv_frame", None)

        if frame is None:
            self.sequence_active = False
            self.status.setText("Alignment stopped: no camera frame.")
            return

        if not self.mosaic.begin_alignment(frame, tile_index=tile_index):
            self.sequence_active = False
            self.status.setText(
                f"Tile {tile_index + 1:02d} alignment failed: "
                f"{self.mosaic.alignment_message}"
            )
            return

        self.align_button.setEnabled(False)
        self.capture_button.setEnabled(False)
        self._set_tile_progress(f"Aligning tile {tile_index + 1:02d}...")
    
    def align_tile(self):
        frame = getattr(self, "cv_frame", None)

        if frame is None:
            self.status.setText("Waiting for live camera frame.")
            return

        if not self.mosaic.begin_alignment(frame, tile_index=0):
            self.status.setText(self.mosaic.alignment_message)
            return

        self.align_button.setEnabled(False)
        self.status.setText(self.mosaic.alignment_message)

    def request_tile_photo(self):
        if self.capture_in_progress:
            return

        self.capture_in_progress = True
        tile_number = self.next_tile_index + 1

        self.capture_button.setEnabled(False)
        warning = self._next_tile_autofocus_warning
        self._next_tile_autofocus_warning = ""
        self._set_tile_progress(
            f"{warning}Capturing tile {tile_number:02d}..."
        )

        if not self.telescope.capture_photo(self.mosaic.output_dir):
            self.capture_in_progress = False
            self.sequence_active = False
            self.status.setText(
                f"Could not start capture of tile {tile_number:02d}."
            )
    
    def capture_current_tile(self):
        if self.capture_in_progress:
            return

        if self.mosaic.alignment_state != "MANUAL_READY":
            self.status.setText("Align the tile before capturing.")
            return

        if not self.mosaic.output_dir or not self.mosaic.tiles:
            self.status.setText("No active mosaic to capture.")
            return

        self.sequence_active = True
        self.next_tile_index = 0
        self.mosaic.captured_tiles = []
        self.mosaic.write_manifest(complete=False)
        self.capture_in_progress = False
        self.stitch_button.setEnabled(False)

        self.capture_button.setEnabled(False)
        self._prepare_tile_capture()
    
    def start_mosaic(self):
        self._tile_autofocus_active = False
        self.completed_output_dir = None

        if not self.mosaic.start_planning():
            self.status.setText("Could not start mosaic session.")
            return

        self.view.active = True
        self.view.clear_selection()
        self.status.setStyleSheet("")

        self.new_button.setEnabled(False)
        self.align_button.setEnabled(False)
        self.capture_button.setEnabled(False)
        self.cancel_button.setEnabled(True)

        self.status.setText(
            f"Drag to select the mosaic area. Saving to: {self.mosaic.output_dir}"
        )

    def cancel_mosaic(self):
        self.sequence_active = False
        self.capture_in_progress = False
        self._tile_autofocus_active = False
        if self.autofocus.is_running:
            self.autofocus.cancel()
        if self.focus_check.is_running:
            self.focus_check.cancel()
        self.mosaic.cancel()
        self.view.active = False
        self.view.clear_selection()

        self.new_button.setEnabled(True)
        self.align_button.setEnabled(False)
        self.capture_button.setEnabled(False)
        self.cancel_button.setEnabled(False)

        self.status.setStyleSheet("")
        self.status.setText("Mosaic cancelled.")

    def show_frame(self, image):
        if image.isNull():
            return

        self.view.set_image(image)

        rgb_image = image.convertToFormat(QImage.Format.Format_RGB888)
        width = rgb_image.width()
        height = rgb_image.height()
        bytes_per_line = rgb_image.bytesPerLine()

        pixels = np.frombuffer(
            rgb_image.bits(),
            dtype=np.uint8,
            count=height * bytes_per_line,
        ).reshape(height, bytes_per_line)

        rgb = pixels[:, :width * 3].reshape(height, width, 3)
        self.cv_frame = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        if self.mosaic.alignment_state == "SLEW":
            state = self.mosaic.update_alignment(self.cv_frame)

            if state in ("SLEW", "FAILED"):
                # On failure, freeze the last measured overlay position instead
                # of snapping back to the previous confirmed scene transform.
                display_transform = (
                    self.mosaic.slew_transform @ self.mosaic.scene_transform
                )
            else:
                display_transform = self.mosaic.scene_transform

            self.view.set_overlay_transform(display_transform)

            if state == "MANUAL_READY":
                tile_number = self.next_tile_index + 1
                self.align_button.setEnabled(False)

                if self.sequence_active:
                    self._prepare_tile_capture()
                else:
                    self.status.setText(
                        f"Tile {tile_number:02d} aligned. Ready to capture."
                    )
                    self.capture_button.setEnabled(True)

            elif state == "FAILED":
                self.sequence_active = False
                self.capture_in_progress = False
                self._show_alignment_failure(self.mosaic.alignment_message)
                self.align_button.setEnabled(False)
                self.capture_button.setEnabled(False)
        else:
            if self.mosaic.alignment_state == "FAILED":
                display_transform = (
                    self.mosaic.slew_transform @ self.mosaic.scene_transform
                )
            else:
                display_transform = self.mosaic.scene_transform
            self.view.set_overlay_transform(display_transform)

        # The telephoto camera's FOV is fixed relative to the wide camera.
        # Draw it on every live frame, independently of mosaic tile planning.
        frame_width = self.cv_frame.shape[1]
        frame_height = self.cv_frame.shape[0]
        tele_width = frame_width * TELE_H_FOV / H_FOV
        tele_height = frame_height * TELE_V_FOV / V_FOV

        tele_center_x = (
            frame_width / 2 + self.mosaic.settings.tele_boresight_offset_x
        )
        tele_center_y = (
            frame_height / 2 + self.mosaic.settings.tele_boresight_offset_y
        )

        fov_rect = (
            tele_center_x - tele_width / 2,
            tele_center_y - tele_height / 2,
            tele_center_x + tele_width / 2,
            tele_center_y + tele_height / 2,
        )
        self.view.set_tele_fov(fov_rect)

    def plan_selection(self, rect):
        if self.view.image is None:
            return

        frame_shape = (
            self.view.image.height(),
            self.view.image.width(),
            3,
        )

        tiles, grid = self.mosaic.plan_tiles(rect, frame_shape)
        covered, within_frame, message = self.mosaic.validate_plan(
            rect, frame_shape, tiles
        )

        self.view.tiles = tiles
        self.view.update()
        self.status.setStyleSheet("")

        self.align_button.setEnabled(covered and within_frame and bool(tiles))

        self.status.setText(
            f"Selection: {rect[2] - rect[0]} × {rect[3] - rect[1]} px"
            f" | Grid: {grid[0]} × {grid[1]}"
            f" | Tiles: {len(tiles)}"
            f" | {message}"
        )


    def shutdown(self) -> bool:
        """Report whether the stitch worker has finished without blocking UI."""
        worker = self.stitch_worker
        return worker is None or not worker.isRunning()

class PanoramaGraphicsView(QGraphicsView):
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.grabGesture(Qt.GestureType.PinchGesture)
        self.viewport().setAttribute(
            Qt.WidgetAttribute.WA_AcceptTouchEvents, True
        )

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)

    def event(self, event):
        if event.type() == QEvent.Type.Gesture:
            pinch = event.gesture(Qt.GestureType.PinchGesture)
            if pinch is not None:
                factor = pinch.scaleFactor()
                self.scale(factor, factor)
                event.accept(pinch)
                return True
        return super().event(event)


class PanoramaPreview(QDialog):
    def __init__(self, image_path, parent=None):
        super().__init__(parent)

        self.setWindowTitle("MOSAIC PREVIEW")
        self.resize(1100, 750)
        self.setMinimumSize(600, 400)

        layout = QVBoxLayout(self)

        self.scene = QGraphicsScene(self)
        self.view = PanoramaGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )

        preview_bgr = cv2.imread(
            str(image_path),
            cv2.IMREAD_REDUCED_COLOR_4,
        )

        if preview_bgr is None:
            raise RuntimeError("Could not load the stitched panorama.")

        preview_rgb = cv2.cvtColor(preview_bgr, cv2.COLOR_BGR2RGB)
        height, width = preview_rgb.shape[:2]

        preview_image = QImage(
            preview_rgb.data,
            width,
            height,
            int(preview_rgb.strides[0]),
            QImage.Format.Format_RGB888,
        ).copy()

        pixmap = QPixmap.fromImage(preview_image)

        if pixmap.isNull():
            raise RuntimeError("Could not create the panorama preview.")

        self.scene.addPixmap(pixmap)
        self.view.setSceneRect(pixmap.rect())
        layout.addWidget(self.view, 1)

        controls = QHBoxLayout()

        zoom_out = QPushButton("ZOOM OUT")
        zoom_in = QPushButton("ZOOM IN")
        fit_button = QPushButton("FIT IMAGE")
        close_button = QPushButton("CLOSE")

        for button in (zoom_out, zoom_in, fit_button, close_button):
            button.setMinimumHeight(45)
            button.setObjectName("ActionButton")
            controls.addWidget(button)

        zoom_out.clicked.connect(lambda: self.view.scale(0.8, 0.8))
        zoom_in.clicked.connect(lambda: self.view.scale(1.25, 1.25))
        fit_button.clicked.connect(self.fit_image)
        close_button.clicked.connect(self.accept)

        layout.addLayout(controls)
        self.fit_image()
        self.setWindowState(
            self.windowState() | Qt.WindowState.WindowMaximized
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "scene") and self.scene.sceneRect().isValid():
            self.fit_image()

    def fit_image(self):
        self.view.resetTransform()
        self.view.fitInView(
            self.scene.sceneRect(),
            Qt.AspectRatioMode.KeepAspectRatio,
        )









