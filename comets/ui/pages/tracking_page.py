
import math
import time

import cv2
import numpy as np

from PySide6.QtCore import Qt, QTimer, Signal, QPointF, QRectF, QThread
from comets.services.tracking_worker import TrackingWorker
from PySide6.QtGui import (
    QPixmap,
    QImage,
    QPainter,
    QColor,
    QPen,
    QBrush,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QGridLayout,
    QComboBox,
    QButtonGroup,
)

from comets.config.settings import AppSettings
from comets.core.models import ConnectionState
from comets.services.camera_service import CameraService
from comets.services.telescope_service import TelescopeService
from comets.services.tracking_service import TrackingService
from comets.services.recording_service import RecordingService
from comets.services.auto_center_service import AutoCenterService
from comets.services.connection_manager import (
    ConnectionMode,
    ConnectionSettings,
    resolve_connection,
)

from comets.services.mosaic_service import (
    H_FOV,
    V_FOV,
    TELE_H_FOV,
    TELE_V_FOV,
)


class VideoLabel(QLabel):
    clicked = Signal(int, int)
    dragged = Signal(int, int)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._press_position = None
        self._last_position = None
        self._dragging = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_position = event.position()
            self._last_position = event.position()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press_position is not None
                and event.buttons() & Qt.MouseButton.LeftButton):
            position = event.position()
            if not self._dragging:
                distance = (position - self._press_position).manhattanLength()
                if distance >= 8:
                    self._dragging = True
            if self._dragging:
                delta = position - self._last_position
                self.dragged.emit(int(delta.x()), int(delta.y()))
                self._last_position = position
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._press_position is not None and not self._dragging:
                self.clicked.emit(
                    int(event.position().x()),
                    int(event.position().y()),
                )
            self._press_position = None
            self._last_position = None
            self._dragging = False
        super().mouseReleaseEvent(event)


class VirtualJoystick(QWidget):
    direction_changed = Signal(str)
    released = Signal()

    DIRECTIONS = (
        (0, "right"),
        (45, "up_right"),
        (90, "up"),
        (135, "up_left"),
        (180, "left"),
        (-135, "down_left"),
        (-90, "down"),
        (-45, "down_right"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setFixedSize(170, 170)
        self.setMouseTracking(True)
        self.setAttribute(
            Qt.WidgetAttribute.WA_AcceptTouchEvents,
            True,
        )

        self._pressed = False
        self._direction = None
        self._knob_position = QPointF(85, 85)

        self.setEnabled(False)

    def _direction_from_position(self, position):
        center = QPointF(85, 85)

        dx = position.x() - center.x()
        dy = center.y() - position.y()

        distance = math.hypot(dx, dy)

        if distance < 18:
            return None, center

        maximum_radius = 52

        if distance > maximum_radius:
            scale = maximum_radius / distance
            dx *= scale
            dy *= scale

        angle = math.degrees(math.atan2(dy, dx))

        nearest = min(
            self.DIRECTIONS,
            key=lambda item: abs(
                ((angle - item[0] + 180) % 360) - 180
            ),
        )

        direction = nearest[1]

        knob = QPointF(
            85 + dx,
            85 - dy,
        )

        return direction, knob

    def _update_position(self, position):
        if not self._pressed:
            return

        direction, knob = self._direction_from_position(position)

        self._knob_position = knob

        if direction != self._direction:
            self._direction = direction

            if direction is not None:
                self.direction_changed.emit(direction)
            else:
                self.released.emit()

        self.update()

    def mousePressEvent(self, event):
        if not self.isEnabled():
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._update_position(event.position())

    def mouseMoveEvent(self, event):
        if self._pressed:
            self._update_position(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.release_joystick()

    def release_joystick(self):
        was_active = self._pressed or self._direction is not None

        self._pressed = False
        self._direction = None
        self._knob_position = QPointF(85, 85)

        self.update()

        if was_active:
            self.released.emit()

    def focusOutEvent(self, event):
        self.release_joystick()
        super().focusOutEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        center = QPointF(85, 85)

        painter.setPen(QPen(QColor("#607080"), 2))
        painter.setBrush(QBrush(QColor("#18232d")))
        painter.drawEllipse(center, 78, 78)

        painter.setPen(QPen(QColor("#405361"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, 54, 54)

        painter.setPen(QPen(QColor("#526674"), 1))

        for angle in range(0, 360, 45):
            radians = math.radians(angle)

            x1 = 85 + math.cos(radians) * 60
            y1 = 85 - math.sin(radians) * 60

            x2 = 85 + math.cos(radians) * 69
            y2 = 85 - math.sin(radians) * 69

            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        knob_color = (
            QColor("#42c9e8")
            if self._pressed
            else QColor("#8295a3")
        )

        painter.setPen(QPen(QColor("#d9e7ee"), 2))
        painter.setBrush(QBrush(knob_color))
        painter.drawEllipse(self._knob_position, 21, 21)

        painter.end()


class TrackingPage(QWidget):
    select_target_requested = Signal(int, int)
    stop_tracking_requested = Signal()
    def __init__(
        self,
        settings: AppSettings,
        camera: CameraService,
        telescope: TelescopeService,
        tracking: TrackingService,
        recording: RecordingService,
    ):
        super().__init__()

        self.settings = settings
        self.camera = camera
        self.telescope = telescope
        self.tracking = tracking
        self.recording = recording
        self._tracking_result = None
        self._target_selected = False
        self._removing_target = False
        self._selection_magnification_pending = False
        self._selection_previous_view = None
        self.auto_center = AutoCenterService(telescope)
        # Keep stationary centering as the acquisition and fallback controller.
        # Enable the gated moving-target follow experiment after the latest flow optimizations.
        self.auto_center.moving_target_follow_enabled = True
        self._auto_search_paused = False
        self._shutdown_requested = False

        self._tracking_thread = QThread(self)
        self._tracking_worker = TrackingWorker(tracking)
        self._tracking_worker.moveToThread(self._tracking_thread)

        self._tracking_thread.started.connect(
            self._tracking_worker.start
        )

        self.select_target_requested.connect(
            self._tracking_worker.select_target
        )
        self.stop_tracking_requested.connect(
            self._tracking_worker.stop_tracking
        )

        self._tracking_worker.result_ready.connect(
            self._on_tracking_result
        )
        self._tracking_worker.selection_finished.connect(
            self._on_selection_finished
        )

        self._tracking_thread.start()

        self._wide_image = None
        self._tele_image = None
        self._wide_bgr = None
        self._wide_pan_x = None
        self._wide_pan_y = None
        self._pending_camera_start = False
        self._pending_host = None
        self._active_direction = None

        # Refresh both previews at 10 FPS; tracking runs independently.
        self._display_timer = QTimer(self)
        self._display_timer.setInterval(100)
        self._display_timer.timeout.connect(
            self._refresh_wide_display
        )
        self._display_timer.start()

        self._motor_timer = QTimer(self)
        self._motor_timer.setInterval(100)
        self._motor_timer.timeout.connect(self._repeat_motor_command)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(5)

        title = QLabel("TRACKING")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        zoom_row = QHBoxLayout()
        zoom_label = QLabel("WIDE VIEW  |  DRAG TO PAN WHEN ZOOMED")
        zoom_label.setStyleSheet("font-weight: bold;color: #aab8c2;")
        zoom_row.addWidget(zoom_label)

        self._wide_zoom = 1
        self._zoom_button_group = QButtonGroup(self)
        self._zoom_button_group.setExclusive(True)
        self._zoom_buttons = {}
        for zoom in (1, 2, 4):
            button = QPushButton(f"{zoom}×")
            button.setCheckable(True)
            button.setMinimumHeight(34)
            button.setMinimumWidth(56)
            button.clicked.connect(
                lambda checked=False, factor=zoom: self.set_wide_zoom(factor)
            )
            self._zoom_button_group.addButton(button, zoom)
            self._zoom_buttons[zoom] = button
            zoom_row.addWidget(button)
        self._zoom_buttons[1].setChecked(True)
        zoom_row.addStretch(1)
        layout.addLayout(zoom_row)

        self.video_container = QWidget()
        # Let the live image use the space left after controls; never force
        # the page taller than the available window and cause overlap.
        self.video_container.setMinimumHeight(0)
        self.video_container.setMinimumWidth(0)

        video_layout = QGridLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(0)

        self.view = VideoLabel(
            "WIDE CAMERA\n\nPress START LIVE to connect"
        )
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumHeight(0)
        self.view.setMinimumWidth(0)
        self.view.setObjectName("VideoPlaceholder")
        self.view.setScaledContents(False)
        self.view.clicked.connect(self.select_target_at_display_position)
        self.view.dragged.connect(self.pan_wide_display)

        video_layout.addWidget(self.view, 0, 0)

        self.tele_view = QLabel("TELEPHOTO\nWaiting for feed...")
        self.tele_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Size the PiP relative to the wide preview, not fixed pixels.
        self.tele_view.setFixedSize(1, 1)
        self.tele_view.setStyleSheet(
            "background-color: #101820;"
            "color: white;"
            "border: 2px solid #42c9e8;"
            "border-radius: 6px;"
            "font-weight: bold;"
        )
        self.tele_view.hide()

        video_layout.addWidget(
            self.tele_view,
            0,
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
        )

        # Keep the wide image as the dominant area and place manual movement
        # controls in a dedicated side panel rather than over the camera.
        content_row = QHBoxLayout()
        content_row.setSpacing(12)
        content_row.addWidget(self.video_container, 1)

        control_panel = QWidget()
        control_panel.setMinimumWidth(180)
        control_panel.setMaximumWidth(200)
        control_layout = QVBoxLayout(control_panel)
        control_layout.setContentsMargins(4, 4, 4, 4)
        control_layout.setSpacing(6)

        joystick_label = QLabel("TELESCOPE MOVEMENT")
        joystick_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        joystick_label.setWordWrap(True)
        joystick_label.setStyleSheet(
            "font-weight: bold;color: #aab8c2;"
        )
        control_layout.addWidget(joystick_label)

        self.joystick = VirtualJoystick()
        self.joystick.direction_changed.connect(
            self._on_joystick_direction
        )
        self.joystick.released.connect(self._on_joystick_released)

        joystick_holder = QHBoxLayout()
        joystick_holder.addStretch(1)
        joystick_holder.addWidget(self.joystick)
        joystick_holder.addStretch(1)
        control_layout.addLayout(joystick_holder)
        control_layout.addStretch(1)

        content_row.addWidget(control_panel)
        layout.addLayout(content_row, 1)

        self.stream_status = QLabel("Camera idle")
        self.stream_status.setWordWrap(True)
        layout.addWidget(self.stream_status)

        row = QHBoxLayout()

        self.start_button = QPushButton("START LIVE")
        self.start_button.setMinimumHeight(38)
        self.start_button.setObjectName("ActionButton")
        self.start_button.clicked.connect(self.start_camera)
        row.addWidget(self.start_button)

        self.stop_button = QPushButton("STOP CAMERA")
        self.stop_button.setMinimumHeight(38)
        self.stop_button.clicked.connect(self.stop_camera)
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)

        self.select_button = QPushButton("SELECT TARGET")
        self.select_button.setMinimumHeight(38)
        self.select_button.setObjectName("ActionButton")
        self.select_button.setEnabled(False)
        self.select_button.clicked.connect(self._on_select_remove_target)
        row.addWidget(self.select_button)

        self.auto_button = QPushButton("AUTO CENTER")
        self.auto_button.setMinimumHeight(38)
        self.auto_button.setObjectName("ActionButton")
        self.auto_button.setEnabled(False)
        self.auto_button.clicked.connect(self._toggle_auto_center)
        row.addWidget(self.auto_button)

        layout.addLayout(row)

        recording_row = QHBoxLayout()
        recording_label = QLabel("RECORD SOURCE")
        recording_label.setStyleSheet("font-weight: bold;color: #aab8c2;")
        recording_row.addWidget(recording_label)

        self.record_source = QComboBox()
        self.record_source.addItems(["BOTH", "WIDE", "NARROW"])
        self.record_source.setCurrentText("BOTH")
        self.record_source.setMinimumHeight(34)
        recording_row.addWidget(self.record_source)

        self.record_button = QPushButton("RECORD")
        self.record_button.setMinimumHeight(36)
        self.record_button.setObjectName("ActionButton")
        self.record_button.setEnabled(False)
        self.record_button.clicked.connect(self._toggle_recording)
        recording_row.addWidget(self.record_button)

        self.recording_status = QLabel("Ready to record when live video is running.")
        self.recording_status.setWordWrap(True)
        recording_row.addWidget(self.recording_status, 1)
        layout.addLayout(recording_row)

        self._recording_timer = QTimer(self)
        self._recording_timer.setInterval(500)
        self._recording_timer.timeout.connect(self._refresh_recording_status)
        self._recording_timer.start()

        self.recording.state_changed.connect(self._on_recording_state_changed)
        self.recording.error_occurred.connect(self._on_recording_error)
        self.recording.log_message.connect(print)

        self.tracking_status = QLabel(
            "Start the live camera, then click a target in the wide image."
        )
        self.tracking_status.setWordWrap(True)
        layout.addWidget(self.tracking_status)

        self.camera.frame_ready.connect(self.show_frame)
        self.camera.tele_frame_ready.connect(self.show_tele_frame)
        self.camera.status_changed.connect(self.set_stream_status)

        self.telescope.status_changed.connect(self._on_telescope_status)
        self._refresh_recording_controls()

    def _on_joystick_direction(self, direction):
        if not self.stop_button.isEnabled():
            self._on_joystick_released()
            return

        if not self.telescope.is_connected():
            self._on_joystick_released()
            return

        if self.auto_center.enabled:
            self.auto_center.disable()
            self._refresh_auto_button()

        self._active_direction = direction

        if self.telescope.move(direction):
            self._motor_timer.start()
        else:
            self._motor_timer.stop()
            self._active_direction = None

    def _repeat_motor_command(self):
        if self._active_direction is None:
            self._motor_timer.stop()
            return

        if not self.stop_button.isEnabled():
            self._on_joystick_released()
            return

        if not self.telescope.is_connected():
            self._on_joystick_released()
            return

        if not self.telescope.move(self._active_direction):
            self._on_joystick_released()

    def _on_joystick_released(self):
        self._motor_timer.stop()
        self._active_direction = None

        if self.telescope.is_connected():
            self.telescope.stop_motor()

    def showEvent(self, event):
        super().showEvent(event)
        self._adopt_running_camera_streams()

    def _adopt_running_camera_streams(self):
        """Attach the Tracking UI to camera streams started by another page."""
        wide_worker = self.camera._wide_worker
        tele_worker = self.camera._tele_worker
        wide_running = wide_worker is not None and wide_worker.isRunning()
        tele_running = tele_worker is not None and tele_worker.isRunning()

        if not wide_running:
            return False

        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.tele_view.show()
        if tele_running:
            self.tele_view.setText("TELEPHOTO\\nReceiving live feed...")
            self.stream_status.setText(
                "Live wide and telephoto cameras connected."
            )
        else:
            self.tele_view.setText("TELEPHOTO\\nFeed unavailable")
            self.stream_status.setText(
                "Wide camera live. Telephoto stream is not running."
            )

        self.joystick.setEnabled(self.telescope.is_connected())
        self._refresh_recording_controls()
        self._refresh_auto_button()
        return True

    def start_camera(self):
        if self._adopt_running_camera_streams():
            return

        self.start_button.setEnabled(False)
        self.stream_status.setText(
            "Checking DWARF Mini network connection..."
        )

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }

        preferred = mode_map.get(self.settings.active_network)

        if preferred is None:
            self.set_stream_status("Invalid preferred connection setting.")
            self.start_button.setEnabled(True)
            return

        try:
            result = resolve_connection(
                ConnectionSettings(
                    home_wifi_ip=self.settings.home_dwarf_ip,
                    hotspot_ip=self.settings.hotspot_dwarf_ip,
                    preferred_connection=preferred,
                    timeout_seconds=1.5,
                )
            )
        except (ValueError, OSError) as exc:
            self.set_stream_status(f"Connection check failed: {exc}")
            self.start_button.setEnabled(True)
            return

        if not result.connected or not result.host:
            self.set_stream_status(result.message)
            self.start_button.setEnabled(True)
            return

        self._pending_host = result.host
        self._pending_camera_start = True

        status = self.telescope.status()

        if status.state == ConnectionState.CONNECTED:
            self._start_camera_streams(result)
            return

        if status.state == ConnectionState.CONNECTING:
            self.stream_status.setText(
                "Waiting for the DWARF Mini SDK connection..."
            )
            return

        self.stream_status.setText(
            f"{result.message} Connecting to telescope SDK..."
        )

        if not self.telescope.connect(result.host):
            self._pending_camera_start = False
            self.start_button.setEnabled(True)
            self.set_stream_status(
                "Could not start the telescope SDK connection."
            )

    def _start_camera_streams(self, result=None):
        if not self._pending_camera_start:
            return

        if result is None:
            result = self._resolve_pending_connection()

        if result is None:
            self._pending_camera_start = False
            self.start_button.setEnabled(True)
            return

        self._pending_camera_start = False

        self._wide_image = None
        self._tele_image = None
        self._wide_bgr = None

        self.view.setText("Connecting to wide camera...")
        self.view.setPixmap(QPixmap())

        self.tele_view.setText("TELEPHOTO\nConnecting...")
        self.tele_view.setPixmap(QPixmap())
        self.tele_view.show()

        self.stream_status.setText(
            "SDK connected. Opening wide and telephoto cameras..."
        )

        started = self.camera.start(
            result.wide_rtsp_url,
            result.tele_rtsp_url,
        )

        if started:
            self.stop_button.setEnabled(True)
            self.joystick.setEnabled(True)
            self._refresh_recording_controls()
        else:
            self.set_stream_status(
                "Camera service could not be started."
            )
            self.start_button.setEnabled(True)
            self.tele_view.hide()
            self.joystick.setEnabled(False)

    def _resolve_pending_connection(self):
        if not self._pending_host:
            return None

        return type(
            "PendingConnection",
            (),
            {
                "connected": True,
                "host": self._pending_host,
                "wide_rtsp_url": (
                    f"rtsp://{self._pending_host}/ch1/stream0"
                ),
                "tele_rtsp_url": (
                    f"rtsp://{self._pending_host}/ch0/stream0"
                ),
            },
        )()

    def _on_telescope_status(self, status):
        if not self._pending_camera_start:
            if status.state != ConnectionState.CONNECTED:
                self.auto_center.disable()
                self._refresh_auto_button()
                self.joystick.setEnabled(False)
                self._on_joystick_released()
            return

        if status.state == ConnectionState.CONNECTED:
            self._start_camera_streams()

        elif status.state in (
            ConnectionState.ERROR,
            ConnectionState.OFFLINE,
        ):
            self._pending_camera_start = False
            self.start_button.setEnabled(True)
            self.set_stream_status(
                f"SDK connection failed: {status.message}"
            )

    def stop_camera(self):
        self._cancel_selection_magnification()
        if self.recording.is_busy:
            self.recording.stop()
        self._auto_search_paused = False
        self.auto_center.disable()
        self._refresh_auto_button()
        self._pending_camera_start = False
        self._pending_host = None

        self._on_joystick_released()
        self.joystick.setEnabled(False)

        self.stop_tracking_requested.emit()
        self._target_selected = False
        self._removing_target = False
        self.select_button.setText("SELECT TARGET")
        self.select_button.setEnabled(False)
        self.tracking_status.setText("Tracking stopped.")

        self.stop_button.setEnabled(False)
        self._refresh_auto_button()
        self.camera.stop()

        self._wide_image = None
        self._tele_image = None
        self._wide_bgr = None

        self.view.setPixmap(QPixmap())
        self.view.setText(
            "WIDE CAMERA\n\nPress START LIVE to connect"
        )

        self.tele_view.setPixmap(QPixmap())
        self.tele_view.setText("TELEPHOTO\nWaiting for feed...")
        self.tele_view.hide()

        self.start_button.setEnabled(True)
        self._refresh_recording_controls()

    def set_stream_status(self, message: str):
        self.stream_status.setText(message)
        self._refresh_recording_controls()

        if message == "Camera stopped":
            self._cancel_selection_magnification()
            self._auto_search_paused = False
            self.auto_center.disable()
            self._refresh_auto_button()
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self._refresh_auto_button()
            self.joystick.setEnabled(False)
            self._on_joystick_released()
            self.select_button.setEnabled(False)
            self._target_selected = False
            self._removing_target = False
            self.select_button.setText("SELECT TARGET")
            self.stop_tracking_requested.emit()
            self._refresh_recording_controls()

    def _toggle_recording(self):
        if self.recording.is_busy:
            self.recording.stop()
            self._refresh_recording_controls()
            return

        host = self._pending_host
        if not host or not self.stop_button.isEnabled():
            self.recording_status.setText("Start the live camera before recording.")
            return

        started = self.recording.start(
            self.record_source.currentText(),
            f"rtsp://{host}/ch1/stream0",
            f"rtsp://{host}/ch0/stream0",
        )
        if not started:
            self.recording_status.setText("Recording service is already busy.")
        self._refresh_recording_controls()

    def _on_recording_state_changed(self, _state: str):
        self._refresh_recording_controls()
        self._refresh_recording_status()

    def _on_recording_error(self, message: str):
        self.recording_status.setText(f"Recording error: {message}")
        self._refresh_recording_controls()

    def _refresh_recording_controls(self):
        state = self.recording.state
        live = self.stop_button.isEnabled()
        self.record_source.setEnabled(live and state == "IDLE")
        self.record_button.setEnabled(
            (live and state == "IDLE") or state in ("STARTING", "RECORDING")
        )
        if state == "STARTING":
            self.record_button.setText("STARTING...")
        elif state == "RECORDING":
            self.record_button.setText("STOP")
        elif state == "STOPPING":
            self.record_button.setText("FINALIZING...")
            self.record_button.setEnabled(False)
        else:
            self.record_button.setText("RECORD")

    def _refresh_recording_status(self):
        if self.recording.state == "RECORDING":
            started_at = self.recording.started_at
            elapsed = max(0, int(time.monotonic() - started_at)) if started_at else 0
            minutes, seconds = divmod(elapsed, 60)
            hours, minutes = divmod(minutes, 60)
            self.recording_status.setText(
                f"Recording {self.record_source.currentText()}  "
                f"{hours:02d}:{minutes:02d}:{seconds:02d}"
            )
        elif self.recording.state == "STARTING":
            self.recording_status.setText("Starting FFmpeg recording...")
        elif self.recording.state == "STOPPING":
            self.recording_status.setText("Finalizing MP4 file(s)...")
        elif self.recording.last_error:
            self.recording_status.setText(
                f"Recording error: {self.recording.last_error}"
            )
        else:
            self.recording_status.setText(
                "Ready to record when live video is running."
            )

    def show_frame(self, image: QImage):
        self._wide_image = image

        width = image.width()
        height = image.height()

        if width <= 0 or height <= 0:
            return

        image = image.convertToFormat(
            QImage.Format.Format_RGB888
        )

        ptr = image.bits()
        rgb = np.frombuffer(
            ptr,
            dtype=np.uint8,
            count=image.sizeInBytes(),
        ).reshape((height, image.bytesPerLine()))[:, :width * 3]

        self._wide_bgr = cv2.cvtColor(
            rgb.reshape((height, width, 3)),
            cv2.COLOR_RGB2BGR,
        )

        # Submit the newest frame to the tracking worker.
        self._tracking_worker.submit_frame(self._wide_bgr, image)

        if self.stop_button.isEnabled():
            self.select_button.setEnabled(True)

    def _refresh_auto_button(self):
        armed = self.auto_center.enabled
        self.auto_button.setText("AUTO CENTER: ON" if armed else "AUTO CENTER")
        result = self._tracking_result
        can_enable = (
            self.stop_button.isEnabled()
            and self.telescope.is_connected()
            and result is not None
            and result.active
            and result.box is not None
        )
        self.auto_button.setEnabled(armed or can_enable)

    def _toggle_auto_center(self):
        if self.auto_center.enabled:
            self.auto_center.disable()
            self._auto_search_paused = False
        else:
            result = self._tracking_result
            if (result is None or not result.active or result.box is None
                    or not self.stop_button.isEnabled()):
                return
            self._on_joystick_released()
            if not self.auto_center.enable():
                self.tracking_status.setText("AUTO CENTER requires a connected telescope.")
        self._refresh_auto_button()

    def _on_tracking_result(self, result):
        if self._removing_target:
            if result.status != "Tracking stopped":
                return
            self._removing_target = False

        self._tracking_result = result
        self._target_selected = bool(
            (result.active or result.lost) and result.box is not None
        )
        self.select_button.setText(
            "REMOVE TARGET" if self._target_selected else "SELECT TARGET"
        )

        if result.display_image is not None and (result.active or result.lost):
            self._tracking_image = result.display_image

        if result.status == "Searching for target":
            if self.auto_center.enabled and not self._auto_search_paused:
                self.auto_center.pause_for_search()
                self._auto_search_paused = True
        elif result.lost or result.status == "Tracking stopped":
            self.auto_center.disable()
            self._auto_search_paused = False
        elif result.active and result.box is not None and result.frame is not None:
            if result.recovered:
                self._auto_search_paused = False
            if result.recovered and self.auto_center.enabled:
                self.auto_center.reset_motion_state()
            if self.auto_center.enabled:
                x, y, width, height = result.box
                frame_height, frame_width = result.frame.shape[:2]
                # Auto-center on the calibrated telephoto optical axis,
                # not the geometric center of the wide-camera frame.
                dx = (
                    (x + width / 2.0)
                    - (frame_width / 2.0 + self.settings.tele_boresight_offset_x)
                )
                dy = (
                    (y + height / 2.0)
                    - (frame_height / 2.0 + self.settings.tele_boresight_offset_y)
                )
                self.auto_center.update(
                    dx,
                    dy,
                    frame=result.frame,
                    target_box=result.box,
                    zoom=1,
                )

        self._refresh_auto_button()

        if result.active:
            self.tracking_status.setText(
                f"{result.status} | Confidence: "
                f"{result.confidence:.0%}"
            )
        elif result.lost:
            self.tracking_status.setText(
                "Target lost. Select another target."
            )
        elif result.status == "Tracking stopped":
            self.tracking_status.setText("Tracking stopped.")

    def _refresh_wide_display(self):
        self._update_wide_display(self._tracking_result)
        self._update_tele_display()

    def _on_selection_finished(self, selected):
        if selected:
            self._target_selected = True
            self.select_button.setText("REMOVE TARGET")
            self.tracking_status.setText(
                "Target selected. Tracking..."
            )
        else:
            self._target_selected = bool(
                self._tracking_result is not None
                and (self._tracking_result.active or self._tracking_result.lost)
                and self._tracking_result.box is not None
            )
            self.select_button.setText(
                "REMOVE TARGET" if self._target_selected else "SELECT TARGET"
            )
            self.tracking_status.setText(
                "Target selection failed. Try another point."
            )

    def _on_select_remove_target(self):
        self._cancel_selection_magnification()
        if not self._target_selected:
            self._select_target_prompt()
            return

        self._removing_target = True
        self._target_selected = False
        self.auto_center.disable()
        self._auto_search_paused = False

        # Clear the overlay immediately while the worker stops asynchronously.
        self._tracking_result = None
        self._refresh_auto_button()
        self.stop_tracking_requested.emit()
        self.select_button.setText("SELECT TARGET")
        self.tracking_status.setText("Target removed.")
        self._update_wide_display(None)

    def show_tele_frame(self, image: QImage):
        # Store the newest preview; the display timer paints it at a bounded rate.
        self._tele_image = image

    def set_wide_zoom(self, zoom):
        """Set display-only digital zoom; tracking continues on full frames."""
        zoom = int(zoom)
        if zoom not in (1, 2, 4):
            return
        self._cancel_selection_magnification()
        self._wide_zoom = zoom
        for factor, button in self._zoom_buttons.items():
            button.setChecked(factor == zoom)
        self._update_wide_display(self._tracking_result)

    @staticmethod
    def _wide_crop_rect(
        frame_width, frame_height, zoom, center_x=None, center_y=None,
    ):
        """Return a bounded crop around a source-frame center."""
        zoom = max(1, int(zoom))
        crop_width = max(1, int(round(frame_width / zoom)))
        crop_height = max(1, int(round(frame_height / zoom)))
        crop_width = min(frame_width, crop_width)
        crop_height = min(frame_height, crop_height)
        center_x = frame_width / 2 if center_x is None else center_x
        center_y = frame_height / 2 if center_y is None else center_y
        crop_x = int(round(center_x - crop_width / 2))
        crop_y = int(round(center_y - crop_height / 2))
        crop_x = max(0, min(frame_width - crop_width, crop_x))
        crop_y = max(0, min(frame_height - crop_height, crop_y))
        return crop_x, crop_y, crop_width, crop_height

    @classmethod
    def _display_to_source_position(
        cls, display_x, display_y, label_width, label_height,
        frame_width, frame_height, zoom, center_x=None, center_y=None,
    ):
        """Map a tap/click on the zoomed preview back to full-frame pixels."""
        crop_x, crop_y, crop_width, crop_height = cls._wide_crop_rect(
            frame_width, frame_height, zoom, center_x, center_y
        )
        scale = min(
            label_width / crop_width,
            label_height / crop_height,
        )
        shown_width = crop_width * scale
        shown_height = crop_height * scale
        offset_x = (label_width - shown_width) / 2
        offset_y = (label_height - shown_height) / 2
        crop_frame_x = int((display_x - offset_x) / scale)
        crop_frame_y = int((display_y - offset_y) / scale)
        if not (0 <= crop_frame_x < crop_width
                and 0 <= crop_frame_y < crop_height):
            return None
        return crop_x + crop_frame_x, crop_y + crop_frame_y

    def pan_wide_display(self, delta_x, delta_y):
        """Pan the zoomed preview with mouse or touch drag; never move the mount."""
        if self._wide_zoom <= 1 or self._wide_image is None:
            return
        frame_width = self._wide_image.width()
        frame_height = self._wide_image.height()
        crop_x, crop_y, crop_width, crop_height = self._wide_crop_rect(
            frame_width, frame_height, self._wide_zoom,
            self._wide_pan_x, self._wide_pan_y,
        )
        scale = min(
            self.view.width() / crop_width,
            self.view.height() / crop_height,
        )
        if scale <= 0:
            return
        center_x = (
            frame_width / 2 if self._wide_pan_x is None else self._wide_pan_x
        )
        center_y = (
            frame_height / 2 if self._wide_pan_y is None else self._wide_pan_y
        )
        self._wide_pan_x = max(
            crop_width / 2,
            min(frame_width - crop_width / 2, center_x - delta_x / scale),
        )
        self._wide_pan_y = max(
            crop_height / 2,
            min(frame_height - crop_height / 2, center_y - delta_y / scale),
        )
        self._update_wide_display(self._tracking_result)

    def _update_wide_display(self, result=None):
        if self._wide_image is None:
            return

        source_image = self._wide_image
        if (result is not None and (result.active or result.lost)
                and getattr(result, "display_image", None) is not None):
            source_image = result.display_image

        frame_width = source_image.width()
        frame_height = source_image.height()
        crop_x, crop_y, crop_width, crop_height = self._wide_crop_rect(
            frame_width, frame_height, self._wide_zoom,
            self._wide_pan_x, self._wide_pan_y,
        )
        display_image = source_image.copy(
            crop_x, crop_y, crop_width, crop_height
        )

        tele_width = crop_width * TELE_H_FOV / H_FOV
        tele_height = crop_height * TELE_V_FOV / V_FOV

        tele_center_x = (
            frame_width / 2 + self.settings.tele_boresight_offset_x - crop_x
        )
        tele_center_y = (
            frame_height / 2 + self.settings.tele_boresight_offset_y - crop_y
        )

        painter = QPainter(display_image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(0, 255, 255), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(
            QRectF(
                tele_center_x - tele_width / 2,
                tele_center_y - tele_height / 2,
                tele_width,
                tele_height,
            )
        )
        painter.end()

        if (
            result is not None
            and result.box is not None
            and (result.active or result.lost)
        ):
            x, y, width, height = result.box
            display_image = self._draw_tracking_overlay(
                display_image,
                (x - crop_x, y - crop_y, width, height),
                result.status,
            )

        pixmap = QPixmap.fromImage(display_image)

        self.view.setPixmap(
            pixmap.scaled(
                self.view.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        )

    @staticmethod
    def _draw_tracking_overlay(image, box, status):
        result = image.copy()

        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        x, y, width, height = box

        pen_color = (
            QColor("#f4c542")
            if "Searching" in status
            else QColor("#42e89a")
        )

        painter.setPen(QPen(pen_color, 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.drawRect(
            QRectF(x, y, width, height)
        )

        painter.drawEllipse(
            QPointF(x + width / 2, y + height / 2),
            4,
            4,
        )

        painter.end()

        return result

    def _resize_tele_view(self):
        """Scale the telephoto PiP with the available wide-preview width."""
        preview_width = max(1, self.view.width())
        pip_width = max(1, round(preview_width * 0.30))
        pip_height = round(pip_width * 9 / 16)
        if self.tele_view.size().width() != pip_width:
            self.tele_view.setFixedSize(pip_width, pip_height)

    def _update_tele_display(self):
        self._resize_tele_view()
        if self._tele_image is None:
            return

        pixmap = QPixmap.fromImage(self._tele_image)

        self.tele_view.setPixmap(
            pixmap.scaled(
                self.tele_view.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def select_target_at_display_position(self, display_x, display_y):
        if self._wide_image is None or self._wide_bgr is None:
            return

        if not self.stop_button.isEnabled():
            return

        image_width = self._wide_image.width()
        image_height = self._wide_image.height()
        source_position = self._display_to_source_position(
            display_x,
            display_y,
            self.view.width(),
            self.view.height(),
            image_width,
            image_height,
            self._wide_zoom,
            self._wide_pan_x,
            self._wide_pan_y,
        )
        if source_position is None:
            return

        frame_x, frame_y = source_position
        if self.settings.target_selection_magnification_enabled:
            if not self._selection_magnification_pending:
                self._selection_previous_view = (
                    self._wide_zoom, self._wide_pan_x, self._wide_pan_y
                )
                self._selection_magnification_pending = True
                self._wide_zoom = 4
                self._wide_pan_x = frame_x
                self._wide_pan_y = frame_y
                for factor, button in self._zoom_buttons.items():
                    button.setChecked(factor == 4)
                self._update_wide_display(self._tracking_result)
                self.tracking_status.setText(
                    "Magnified 4×. Tap the target to confirm selection."
                )
                return
            self._cancel_selection_magnification()
        self.tracking_status.setText("Selecting target...")
        self.select_target_requested.emit(frame_x, frame_y)

    def _cancel_selection_magnification(self):
        if not self._selection_magnification_pending:
            return
        previous = self._selection_previous_view
        self._selection_magnification_pending = False
        self._selection_previous_view = None
        if previous is not None:
            self._wide_zoom, self._wide_pan_x, self._wide_pan_y = previous
        for factor, button in self._zoom_buttons.items():
            button.setChecked(factor == self._wide_zoom)
        self._update_wide_display(self._tracking_result)

    def _select_target_prompt(self):
        self.tracking_status.setText(
            "Tap near the target to magnify the area, then tap the target to select."
            if self.settings.target_selection_magnification_enabled
            else "Click directly on the target in the wide-camera image."
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_tele_view()
        self._update_wide_display(self._tracking_result)
        self._update_tele_display()

    def hideEvent(self, event):
        self._auto_search_paused = False
        self.auto_center.disable()
        self._refresh_auto_button()
        self._on_joystick_released()
        super().hideEvent(event)

    def shutdown(self) -> bool:
        """Request worker shutdown once and report whether it has exited."""
        if not self._shutdown_requested:
            self._shutdown_requested = True
            if self.recording.is_busy:
                self.recording.stop()
            self._auto_search_paused = False
            self.auto_center.disable()
            self._refresh_auto_button()

            if self._tracking_thread.isRunning():
                self._tracking_thread.quit()

        return not self._tracking_thread.isRunning()
