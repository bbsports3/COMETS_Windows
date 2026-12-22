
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
from comets.core.models import ConnectionState
from comets.services.camera_service import CameraService
from comets.services.telescope_service import TelescopeService
from comets.services.connection_manager import (
    ConnectionMode,
    ConnectionSettings,
    resolve_connection,
)


class TrackingPage(QWidget):
    def __init__(
        self,
        settings: AppSettings,
        camera: CameraService,
        telescope: TelescopeService,
    ):
        super().__init__()

        self.settings = settings
        self.camera = camera
        self.telescope = telescope

        self._wide_image = None
        self._tele_image = None
        self._pending_camera_start = False
        self._pending_host = None

        layout = QVBoxLayout(self)

        title = QLabel("TRACKING")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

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

        self.telescope.status_changed.connect(
            self._on_telescope_status
        )

    def start_camera(self):
        if self.camera._wide_worker is not None and self.camera._wide_worker.isRunning():
            self.set_stream_status("Camera is already running.")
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
        else:
            self.set_stream_status(
                "Camera service could not be started."
            )
            self.start_button.setEnabled(True)
            self.tele_view.hide()

    def _resolve_pending_connection(self):
        if not self._pending_host:
            return None

        return type(
            "PendingConnection",
            (),
            {
                "connected": True,
                "host": self._pending_host,
                "wide_rtsp_url": f"rtsp://{self._pending_host}/ch1/stream0",
                "tele_rtsp_url": f"rtsp://{self._pending_host}/ch0/stream0",
            },
        )()

    def _on_telescope_status(self, status):
        if not self._pending_camera_start:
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
        self._pending_camera_start = False
        self._pending_host = None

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
