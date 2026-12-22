
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QGridLayout,
)

from comets.config.settings import AppSettings
from comets.services.camera_service import CameraService
from comets.services.connection_manager import (
    ConnectionMode,
    ConnectionSettings,
    resolve_connection,
)


class TrackingPage(QWidget):
    def __init__(self, settings: AppSettings, camera: CameraService):
        super().__init__()
        self.settings = settings
        self.camera = camera

        self._wide_image = None
        self._tele_image = None

        layout = QVBoxLayout(self)

        title = QLabel("TRACKING")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        # Main video area with telephoto picture-in-picture overlay.
        self.video_container = QWidget()
        self.video_container.setMinimumHeight(360)
        self.video_container.setMinimumWidth(480)

        video_layout = QGridLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(0)

        self.view = QLabel(
            "WIDE CAMERA\n\nPress START LIVE to connect"
        )
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumHeight(360)
        self.view.setMinimumWidth(480)
        self.view.setObjectName("VideoPlaceholder")
        self.view.setScaledContents(False)

        video_layout.addWidget(self.view, 0, 0)

        self.tele_view = QLabel("TELEPHOTO\nWaiting for feed...")
        self.tele_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tele_view.setFixedSize(280, 158)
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

        layout.addWidget(self.video_container, 1)

        self.stream_status = QLabel("Camera idle")
        self.stream_status.setWordWrap(True)
        layout.addWidget(self.stream_status)

        row = QHBoxLayout()

        self.start_button = QPushButton("START LIVE")
        self.start_button.setMinimumHeight(52)
        self.start_button.setObjectName("ActionButton")
        self.start_button.clicked.connect(self.start_camera)
        row.addWidget(self.start_button)

        self.stop_button = QPushButton("STOP CAMERA")
        self.stop_button.setMinimumHeight(52)
        self.stop_button.clicked.connect(self.stop_camera)
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)

        for name in ("SELECT TARGET", "AUTO CENTER", "RECORD"):
            button = QPushButton(name)
            button.setMinimumHeight(52)
            button.setObjectName("ActionButton")
            button.setEnabled(False)
            row.addWidget(button)

        layout.addLayout(row)

        layout.addWidget(
            QLabel(
                "Tracking, centering, and recording will be enabled "
                "after the existing tracker engine is integrated."
            )
        )

        self.camera.frame_ready.connect(self.show_frame)
        self.camera.tele_frame_ready.connect(self.show_tele_frame)
        self.camera.status_changed.connect(self.set_stream_status)

    def start_camera(self):
        self.start_button.setEnabled(False)
        self.stream_status.setText("Checking DWARF Mini connection...")

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }

        preferred = mode_map.get(self.settings.active_network)

        if preferred is None:
            self.set_stream_status(
                "Invalid preferred connection setting."
            )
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
            self.set_stream_status(
                f"Connection check failed: {exc}"
            )
            self.start_button.setEnabled(True)
            return

        if not result.connected or not result.wide_rtsp_url:
            self.set_stream_status(result.message)
            self.start_button.setEnabled(True)
            return

        self._wide_image = None
        self._tele_image = None

        self.view.setText("Connecting to wide camera...")
        self.view.setPixmap(QPixmap())

        self.tele_view.setText("TELEPHOTO\nConnecting...")
        self.tele_view.setPixmap(QPixmap())
        self.tele_view.show()

        self.stream_status.setText(
            f"{result.message} Opening wide and telephoto cameras..."
        )

        started = self.camera.start(
            result.wide_rtsp_url,
            result.tele_rtsp_url,
        )

        if started:
            self.stop_button.setEnabled(True)
        else:
            self.set_stream_status(
                "Camera service is already running or could not be started."
            )
            self.start_button.setEnabled(True)
            self.tele_view.hide()

    def stop_camera(self):
        self.stop_button.setEnabled(False)
        self.camera.stop()

        self._wide_image = None
        self._tele_image = None

        self.view.setPixmap(QPixmap())
        self.view.setText(
            "WIDE CAMERA\n\nPress START LIVE to connect"
        )

        self.tele_view.setPixmap(QPixmap())
        self.tele_view.setText("TELEPHOTO\nWaiting for feed...")
        self.tele_view.hide()

        self.start_button.setEnabled(True)

    def set_stream_status(self, message: str):
        self.stream_status.setText(message)

        if message == "Camera stopped":
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)

    def show_frame(self, image: QImage):
        self._wide_image = image
        self._update_wide_display()

    def show_tele_frame(self, image: QImage):
        self._tele_image = image
        self._update_tele_display()

    def _update_wide_display(self):
        if self._wide_image is None:
            return

        pixmap = QPixmap.fromImage(self._wide_image)

        self.view.setPixmap(
            pixmap.scaled(
                self.view.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _update_tele_display(self):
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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_wide_display()
        self._update_tele_display()
