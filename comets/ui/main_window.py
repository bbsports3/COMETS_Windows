
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QPushButton,
    QStackedWidget,
    QLabel
)

from comets.config.settings import AppSettings
from comets.core.models import ConnectionState
from comets.services.service_manager import ServiceManager
from comets.services.connection_manager import (
    ConnectionMode,
    ConnectionSettings,
    resolve_connection,
)
from comets.ui.widgets.status_strip import StatusStrip
from comets.ui.pages.home_page import HomePage
from comets.ui.pages.tracking_page import TrackingPage
from comets.ui.pages.mosaic_page import MosaicPage
from comets.ui.pages.settings_page import SettingsPage
from comets.ui.pages.camera_page import CameraPage


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings, services: ServiceManager):
        super().__init__()

        self.settings = settings
        self.services = services
        self._connected_host = None
        self._mosaic_pending_connection = None
        self._mosaic_auto_start_pending = False
        self._closing = False
        self._shutdown_complete = False
        self._camera_preferences_applied = False
        self._camera_readback_pending = False

        self.setWindowTitle("DWARF MINI COMETS")
        self.resize(1180, 760)
        self.setMinimumSize(900, 600)

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(14, 12, 14, 12)

        header = QHBoxLayout()

        brand = QLabel("COMETS")
        brand.setObjectName("Brand")

        header.addWidget(brand)
        header.addWidget(
            QLabel("DWARF MINI CONTROL & IMAGING")
        )
        header.addStretch(1)

        outer.addLayout(header)

        body = QHBoxLayout()
        nav = QVBoxLayout()

        for label, page in [
            ("HOME", "home"),
            ("TRACK", "tracking"),
            ("MOSAIC", "mosaic"),
            ("CAMERA", "camera"),
            ("SETTINGS", "settings"),
        ]:
            button = QPushButton(label)
            button.setObjectName("NavButton")
            button.setMinimumWidth(145)
            button.setMinimumHeight(54)
            button.clicked.connect(
                lambda checked=False, p=page: self.show_page(p)
            )
            nav.addWidget(button)

        nav.addStretch(1)
        body.addLayout(nav)

        self.stack = QStackedWidget()

        self.status_strip = StatusStrip()
        self.shutdown_notice = QLabel("")
        self.shutdown_notice.setWordWrap(True)
        self.shutdown_notice.hide()

        self.pages = {
            "home": HomePage(
                self.connect_to_dwarf,
                self.show_page,
            ),
            "tracking": TrackingPage(
                settings,
                services.camera,
                services.telescope,
                services.tracking,
                services.recording,
            ),
            "mosaic": MosaicPage(
                services.camera,
                services.telescope,
                services.mosaic,
            ),
            "settings": SettingsPage(settings),
            "camera": CameraPage(settings, services.telescope, services.camera),
        }

        for page in self.pages.values():
            self.stack.addWidget(page)

        body.addWidget(self.stack, 1)

        outer.addLayout(body, 1)
        outer.addWidget(self.shutdown_notice)
        outer.addWidget(self.status_strip)

        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(100)
        self._shutdown_timer.timeout.connect(self._poll_shutdown)

        self.setCentralWidget(root)

        self.services.telescope.status_changed.connect(
            self.on_telescope_status
        )
        self.services.telescope.camera_parameters_changed.connect(
            self._on_startup_camera_parameters
        )
        self.services.telescope.camera_parameters_changed.connect(
            self.status_strip.set_camera_parameters
        )
        self.services.telescope.camera_command_result.connect(
            self._on_startup_camera_command_result
        )

        self.services.telescope.battery_changed.connect(
            self.status_strip.set_battery
        )
        self.services.telescope.camera_filter_changed.connect(
            self.status_strip.set_filter
        )

        self.setStyleSheet(
            "QMainWindow,QWidget{background:#101722;color:#E8EEF7;"
            "font-family:'Segoe UI';font-size:10pt}"
            " QLabel#Brand{font-size:24pt;font-weight:700;color:#F4F7FB}"
            " QLabel#PageTitle{font-size:20pt;font-weight:650;color:#F4F7FB}"
            " QLabel#Notice{background:#26374B;border:1px solid #46627F;"
            "border-radius:12px;padding:22px;color:#DCEBFA;font-size:11pt}"
            " QLabel#VideoPlaceholder{background:#080D14;border:1px solid "
            "#35465A;border-radius:12px;color:#90A5BB;font-size:13pt}"
            " QLabel#Subtitle{color:#9EADBF}"
            " QFrame#StatusStrip{background:#1B2735;border:1px solid "
            "#2C3D50;border-radius:8px}"
            " QPushButton{background:#24364B;border:1px solid #3C5874;"
            "border-radius:9px;padding:10px 14px;color:#F0F5FA;font-weight:600}"
            " QPushButton:hover{background:#304A66}"
            " QPushButton:disabled{color:#728297;background:#1A2532;"
            "border-color:#293747}"
            " QPushButton#ActionButton{background:#234D70;font-size:11pt}"
            " QPushButton#NavButton{text-align:left;padding-left:18px}"
            " QLineEdit,QComboBox{background:#172331;border:1px solid #40556B;"
            "border-radius:6px;padding:8px;color:#F0F5FA;min-width:240px}"
        )

        self.show_page("home")

    def show_page(self, name: str):
        self.stack.setCurrentWidget(self.pages[name])
        if name == "mosaic":
            self._ensure_mosaic_live()
        elif name == "camera":
            self._ensure_camera_preview()

    def _ensure_camera_preview(self):
        """Start the shared camera streams when Camera is opened, if needed."""
        camera_page = self.pages["camera"]
        camera = self.services.camera
        tele_worker = camera._tele_worker
        if tele_worker is not None and tele_worker.isRunning():
            camera_page.set_preview_status("Telephoto preview is starting...")
            return

        wide_worker = camera._wide_worker
        if wide_worker is not None and wide_worker.isRunning():
            camera_page.set_preview_status(
                "Camera stream is already running, but telephoto feed is unavailable. "
                "Stop the camera from Tracking and start it again to open both feeds."
            )
            return

        if self.services.telescope.status().state != ConnectionState.CONNECTED:
            camera_page.set_preview_status(
                "Connect to the DWARF Mini to start the telephoto preview."
            )
            return

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }
        preferred = mode_map.get(self.settings.active_network)
        if preferred is None:
            camera_page.set_preview_status("Invalid network setting. Check SETTINGS.")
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
            camera_page.set_preview_status(f"Camera preview connection check failed: {exc}")
            return

        if not result.connected or not result.host:
            camera_page.set_preview_status(result.message)
            return

        camera_page.set_preview_status("Opening telephoto preview...")
        if not camera.start(result.wide_rtsp_url, result.tele_rtsp_url):
            camera_page.set_preview_status("Could not start the camera preview.")

    def _ensure_mosaic_live(self):
        """Connect the Mini and start both camera streams when Mosaic is opened."""
        if self._mosaic_auto_start_pending:
            self.pages["mosaic"].set_connection_status(
                "Connecting to DWARF Mini and starting cameras..."
            )
            return

        camera = self.services.camera
        wide_worker = camera._wide_worker
        if wide_worker is not None and wide_worker.isRunning():
            self.pages["mosaic"].set_connection_status(
                "Live camera already running."
            )
            return

        self.pages["mosaic"].set_connection_status(
            "Checking DWARF Mini network connection..."
        )

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }
        preferred = mode_map.get(self.settings.active_network)
        if preferred is None:
            self.pages["mosaic"].set_connection_status(
                "Invalid preferred network setting. Check SETTINGS."
            )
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
            self.pages["mosaic"].set_connection_status(
                f"Connection check failed: {exc}"
            )
            return

        if not result.connected or not result.host:
            self.pages["mosaic"].set_connection_status(result.message)
            return

        self._connected_host = result.host
        self._mosaic_pending_connection = result
        self._mosaic_auto_start_pending = True
        self.status_strip.set_network(result.host, result.mode.value)

        telescope_status = self.services.telescope.status()
        if telescope_status.state == ConnectionState.CONNECTED:
            self._start_mosaic_camera()
            return

        if telescope_status.state == ConnectionState.CONNECTING:
            self.pages["mosaic"].set_connection_status(
                "Waiting for the DWARF Mini SDK connection..."
            )
            return

        self.pages["mosaic"].set_connection_status(
            f"{result.message} Connecting to telescope SDK..."
        )
        if not self.services.telescope.connect(result.host):
            self._mosaic_auto_start_pending = False
            self._mosaic_pending_connection = None
            self.pages["mosaic"].set_connection_status(
                "Could not start the telescope SDK connection."
            )

    def _start_mosaic_camera(self):
        if not self._mosaic_auto_start_pending:
            return

        result = self._mosaic_pending_connection
        if result is None:
            self._mosaic_auto_start_pending = False
            self.pages["mosaic"].set_connection_status(
                "Camera startup cancelled: connection details unavailable."
            )
            return

        camera = self.services.camera
        wide_worker = camera._wide_worker
        if wide_worker is not None and wide_worker.isRunning():
            self._mosaic_auto_start_pending = False
            self.pages["mosaic"].set_connection_status(
                "Live camera already running."
            )
            return

        self.pages["mosaic"].set_connection_status(
            "SDK connected. Opening wide and telephoto cameras..."
        )
        if camera.start(result.wide_rtsp_url, result.tele_rtsp_url):
            self._mosaic_auto_start_pending = False
        else:
            self._mosaic_auto_start_pending = False
            self.pages["mosaic"].set_connection_status(
                "Camera service could not be started."
            )

    def connect_to_dwarf(self):
        current = self.services.telescope.status()

        if current.state == ConnectionState.CONNECTED:
            self.disconnect_from_dwarf()
            return

        if current.state == ConnectionState.CONNECTING:
            self.pages["home"].set_connection_message(
                "Connection attempt already in progress..."
            )
            return

        self.pages["home"].connect_button.setEnabled(False)
        self.pages["home"].set_connection_message(
            "Checking the DWARF Mini network connection..."
        )

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }

        preferred = mode_map.get(self.settings.active_network)

        if preferred is None:
            self.pages["home"].set_connection_message(
                "Invalid preferred network setting. Check SETTINGS."
            )
            self.pages["home"].connect_button.setEnabled(True)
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
            self.pages["home"].set_connection_message(
                f"Network check failed: {exc}"
            )
            self.pages["home"].connect_button.setEnabled(True)
            return

        if not result.connected or not result.host:
            self.pages["home"].set_connection_message(
                result.message
            )
            self.pages["home"].connect_button.setEnabled(True)
            return

        self._connected_host = result.host

        self.status_strip.set_network(
            result.host,
            result.mode.value,
        )

        self.pages["home"].set_connection_message(
            f"{result.message} Starting SDK connection..."
        )

        started = self.services.telescope.connect(result.host)

        if not started:
            self.pages["home"].set_connection_message(
                "Could not start the SDK connection."
            )
            self.pages["home"].connect_button.setEnabled(True)

    def disconnect_from_dwarf(self):
        """Stop live camera/tracking activity and disconnect the telescope SDK."""
        self._mosaic_auto_start_pending = False
        self._mosaic_pending_connection = None

        self.pages["tracking"].stop_camera()
        self.services.camera.request_stop()

        self.pages["home"].set_connection_state("connecting")
        self.pages["home"].set_connection_message(
            "Disconnecting from DWARF Mini..."
        )
        self.services.telescope.disconnect()

    def on_telescope_status(self, status):
        self.status_strip.set_connection_status(status)

        if status.state != ConnectionState.CONNECTED:
            self._camera_preferences_applied = False
            self._camera_readback_pending = False
        elif not self._camera_preferences_applied and not self._camera_readback_pending:
            # Read the Mini before sending any saved filter/gain preferences.
            # The bridge opens the tele camera without changing its settings.
            self._camera_readback_pending = True
            if not self.services.telescope.read_camera_parameters():
                self._finish_camera_startup_readback(success=False)

        self.pages["home"].set_connection_message(
            status.message
        )
        if status.state == ConnectionState.CONNECTED:
            self.pages["home"].set_connection_state("connected")
        elif status.state == ConnectionState.CONNECTING:
            self.pages["home"].set_connection_state("connecting")
        else:
            self.pages["home"].set_connection_state("offline")

        if self._mosaic_auto_start_pending:
            if status.state == ConnectionState.CONNECTED:
                self._start_mosaic_camera()
            elif status.state in (
                ConnectionState.ERROR,
                ConnectionState.OFFLINE,
            ):
                self._mosaic_auto_start_pending = False
                self._mosaic_pending_connection = None
                self.pages["mosaic"].set_connection_status(
                    f"SDK connection failed: {status.message}"
                )

        if self._closing:
            QTimer.singleShot(0, self._poll_shutdown)

    def _on_startup_camera_parameters(self, parameters):
        if not self._camera_readback_pending:
            return
        self._finish_camera_startup_readback(success=True)

    def _on_startup_camera_command_result(self, action, success, message):
        if action == "read_parameters" and self._camera_readback_pending and not success:
            self._finish_camera_startup_readback(success=False)

        if success and action in ("camera_set_gain", "camera_set_exposure"):
            camera_page = self.pages["camera"]
            self.status_strip.set_gain_exposure(
                camera_page.gain_spin.value(),
                round(camera_page.exposure_spin.value() * 1000),
            )

    def _finish_camera_startup_readback(self, success: bool):
        self._camera_readback_pending = False
        self._camera_preferences_applied = True
        camera_page = self.pages["camera"]
        if success:
            camera_page.operation_status.setText(
                "Mini settings read. Startup left all camera settings unchanged."
            )
        else:
            camera_page.operation_status.setText(
                "Could not read Mini settings. Startup left camera settings unchanged; "
                "use READ CURRENT MINI SETTINGS to retry."
            )

    def closeEvent(self, event):
        if self._shutdown_complete:
            event.accept()
            return

        event.ignore()

        if self._closing:
            return

        self._closing = True
        self.shutdown_notice.setText(
            "Shutting down COMETS safely. Waiting for camera, tracking, "
            "mosaic, and DWARF Mini services to stop..."
        )
        self.shutdown_notice.show()
        self.setWindowTitle("DWARF MINI COMETS — Shutting down")

        self.pages["tracking"].shutdown()
        self.pages["mosaic"].shutdown()
        self.services.recording.stop()
        self.services.camera.request_stop()
        self.services.telescope.disconnect()

        self._shutdown_timer.start()
        self._poll_shutdown()

    def _poll_shutdown(self):
        if not self._closing or self._shutdown_complete:
            return

        tracking_stopped = self.pages["tracking"].shutdown()
        mosaic_stopped = self.pages["mosaic"].shutdown()
        cameras_stopped = self.services.camera.is_stopped()
        recording_stopped = not self.services.recording.is_busy
        telescope_stopped = (
            self.services.telescope.status().state == ConnectionState.OFFLINE
        )

        waiting_for = []
        if not tracking_stopped:
            waiting_for.append("tracking worker")
        if not mosaic_stopped:
            waiting_for.append("mosaic stitching")
        if not cameras_stopped:
            waiting_for.append("camera streams")
        if not recording_stopped:
            waiting_for.append("recording finalization")
        if not telescope_stopped:
            waiting_for.append("DWARF Mini connection")

        if waiting_for:
            self.shutdown_notice.setText(
                "Shutting down safely. Still waiting for: "
                + ", ".join(waiting_for)
                + ". The window will close automatically when everything stops."
            )
            return

        self._shutdown_complete = True
        self._shutdown_timer.stop()
        self.shutdown_notice.setText("All services stopped. Closing COMETS...")
        QTimer.singleShot(0, self.close)

