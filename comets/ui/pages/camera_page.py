from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QSpinBox,
    QGroupBox,
)

from comets.config.settings import AppSettings, save_settings
from comets.core.models import ConnectionState
from comets.services.camera_service import CameraService
from comets.services.telescope_service import TelescopeService


class CameraPage(QWidget):
    """Dedicated telephoto camera setup with a live focus preview."""

    def __init__(
        self,
        settings: AppSettings,
        telescope: TelescopeService,
        camera: CameraService,
    ):
        super().__init__()
        self.settings = settings
        self.telescope = telescope
        self.camera = camera
        self._tele_image = None

        layout = QVBoxLayout(self)
        title = QLabel("CAMERA")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        subtitle = QLabel(
            "Configure the telephoto camera here. Your saved filter and gain "
            "are reapplied when the DWARF Mini reconnects."
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("Subtitle")
        layout.addWidget(subtitle)

        self.connection_status = QLabel("Connect to the DWARF Mini to use camera controls.")
        self.connection_status.setWordWrap(True)
        layout.addWidget(self.connection_status)

        preview_group = QGroupBox("LIVE TELEPHOTO PREVIEW")
        preview_layout = QVBoxLayout(preview_group)
        self.preview = QLabel("TELEPHOTO CAMERA\n\nWaiting for live video...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(240)
        self.preview.setMaximumHeight(360)
        self.preview.setMinimumWidth(420)
        self.preview.setObjectName("VideoPlaceholder")
        self.preview.setScaledContents(False)
        preview_layout.addWidget(self.preview)
        preview_hint = QLabel("Use this image to judge focus changes in real time.")
        preview_hint.setObjectName("Subtitle")
        preview_layout.addWidget(preview_hint)
        layout.addWidget(preview_group, 1)

        focus_group = QGroupBox("TELEPHOTO FOCUS")
        focus_layout = QVBoxLayout(focus_group)
        focus_hint = QLabel(
            "Press and hold FAR or NEAR for continuous manual focus. "
            "Release to stop."
        )
        focus_hint.setWordWrap(True)
        focus_layout.addWidget(focus_hint)

        focus_buttons = QHBoxLayout()
        self.far_button = QPushButton("FAR  −")
        self.near_button = QPushButton("NEAR  +")
        for button in (self.far_button, self.near_button):
            button.setMinimumHeight(64)
            button.setMinimumWidth(130)
            button.setEnabled(False)
        self.far_button.pressed.connect(lambda: self._start_manual_focus(0))
        self.near_button.pressed.connect(lambda: self._start_manual_focus(1))
        self.far_button.released.connect(self._stop_manual_focus)
        self.near_button.released.connect(self._stop_manual_focus)
        focus_buttons.addWidget(self.far_button)
        focus_buttons.addWidget(self.near_button)
        focus_layout.addLayout(focus_buttons)

        self.autofocus_button = QPushButton("AUTOFOCUS")
        self.autofocus_button.setObjectName("ActionButton")
        self.autofocus_button.setMinimumHeight(56)
        self.autofocus_button.setEnabled(False)
        self.autofocus_button.clicked.connect(self._autofocus)
        focus_layout.addWidget(self.autofocus_button)
        layout.addWidget(focus_group)

        setup_group = QGroupBox("CAMERA SETUP")
        setup_layout = QGridLayout(setup_group)

        setup_layout.addWidget(QLabel("Telephoto filter"), 0, 0)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Astro", "astro")
        self.filter_combo.addItem("Duo-Band", "duo-band")
        index = self.filter_combo.findData(self.settings.camera_filter)
        if index >= 0:
            self.filter_combo.setCurrentIndex(index)
        setup_layout.addWidget(self.filter_combo, 0, 1)

        setup_layout.addWidget(QLabel("Gain (0–100)"), 1, 0)
        self.gain_spin = QSpinBox()
        self.gain_spin.setRange(0, 100)
        self.gain_spin.setValue(max(0, min(100, int(self.settings.camera_gain))))
        self.gain_spin.setSuffix(" %")
        setup_layout.addWidget(self.gain_spin, 1, 1)

        self.apply_button = QPushButton("APPLY & REMEMBER CAMERA SETUP")
        self.apply_button.setObjectName("ActionButton")
        self.apply_button.setMinimumHeight(56)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._apply_and_remember)
        setup_layout.addWidget(self.apply_button, 2, 0, 1, 2)
        layout.addWidget(setup_group)

        self.operation_status = QLabel(
            "Choose your filter and gain, then apply the setup."
        )
        self.operation_status.setWordWrap(True)
        layout.addWidget(self.operation_status)

        self.telescope.status_changed.connect(self._on_connection_status)
        self.telescope.camera_command_result.connect(self._on_camera_command_result)
        self.camera.tele_frame_ready.connect(self.show_tele_frame)
        self._on_connection_status(self.telescope.status())

    def show_tele_frame(self, image: QImage):
        if image.isNull():
            return
        self._tele_image = image
        self._refresh_preview()

    def _refresh_preview(self):
        if self._tele_image is None:
            return
        pixmap = QPixmap.fromImage(self._tele_image)
        self.preview.setPixmap(
            pixmap.scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_preview()

    def set_preview_status(self, message: str):
        if self._tele_image is None:
            self.preview.setText(message)

    def _connected(self) -> bool:
        return self.telescope.is_connected()

    def _on_connection_status(self, status):
        connected = status.state == ConnectionState.CONNECTED
        for control in (
            self.far_button,
            self.near_button,
            self.autofocus_button,
            self.apply_button,
        ):
            control.setEnabled(connected)
        self.connection_status.setText(
            "DWARF Mini connected. Camera controls are ready."
            if connected
            else status.message
        )
        if not connected:
            self._tele_image = None
            self.preview.setPixmap(QPixmap())
            self.preview.setText("TELEPHOTO CAMERA\n\nConnect to the DWARF Mini to start preview.")

    def _start_manual_focus(self, direction: int):
        if not self._connected():
            return
        if not self.telescope.camera_focus_start(direction):
            self.operation_status.setText("Could not start manual focus.")

    def _stop_manual_focus(self):
        if self._connected():
            self.telescope.camera_focus_stop()

    def _autofocus(self):
        if not self._connected():
            return
        self.operation_status.setText("Autofocus command sent...")
        if not self.telescope.camera_autofocus():
            self.operation_status.setText("Could not send autofocus command.")

    def _apply_and_remember(self):
        if not self._connected():
            return
        self.settings.camera_filter = self.filter_combo.currentData()
        self.settings.camera_gain = self.gain_spin.value()
        self.settings.camera_configured = True
        save_settings(self.settings)
        self.operation_status.setText("Applying filter and gain...")
        filter_sent = self.telescope.set_camera_filter(self.settings.camera_filter)
        gain_sent = self.telescope.set_camera_gain(self.settings.camera_gain)
        if not filter_sent or not gain_sent:
            self.operation_status.setText(
                "One or more camera settings could not be sent. Check the connection."
            )

    def apply_saved_settings(self) -> bool:
        """Reapply a previously saved setup once after each SDK connection."""
        if not self.settings.camera_configured or not self._connected():
            return False
        filter_sent = self.telescope.set_camera_filter(self.settings.camera_filter)
        gain_sent = self.telescope.set_camera_gain(self.settings.camera_gain)
        self.operation_status.setText(
            "Reapplying saved camera setup..."
            if filter_sent and gain_sent
            else "Could not reapply all saved camera settings."
        )
        return filter_sent and gain_sent

    def _on_camera_command_result(self, action: str, success: bool, message: str):
        self.operation_status.setText(message)
