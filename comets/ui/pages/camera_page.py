from PySide6.QtCore import Qt, QTimer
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
    QDoubleSpinBox,
    QCheckBox,
    QGroupBox,
    QScrollArea,
    QSizePolicy,
    QPlainTextEdit,
)

from comets.config.settings import AppSettings, save_settings
from comets.core.models import ConnectionState
from comets.services.autofocus_service import AutofocusService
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
        self.autofocus = AutofocusService(telescope, camera, self)
        self._tele_image = None
        self._autofocus_log_active = False
        self._focus_hold_direction = None
        self._focus_hold_timer = QTimer(self)
        self._focus_hold_timer.setSingleShot(True)
        self._focus_hold_timer.setInterval(250)
        self._focus_hold_timer.timeout.connect(self._begin_continuous_focus)

        page_layout = QVBoxLayout(self)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        page_layout.addWidget(self.scroll_area)
        content = QWidget()
        self.scroll_area.setWidget(content)
        layout = QVBoxLayout(content)

        title = QLabel("CAMERA")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        subtitle = QLabel(
            "COMETS reapplies your saved filter and gain when it connects. "
            "Shutter speed is left unchanged for now."
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("Subtitle")
        layout.addWidget(subtitle)

        self.connection_status = QLabel("Connect to the DWARF Mini to use camera controls.")
        self.connection_status.setWordWrap(True)
        layout.addWidget(self.connection_status)

        # Focus section: live image and all manual/automatic focus controls.
        focus_group = QGroupBox("FOCUS")
        focus_layout = QVBoxLayout(focus_group)

        preview_group = QGroupBox("LIVE TELEPHOTO PREVIEW")
        preview_layout = QVBoxLayout(preview_group)
        self.preview = QLabel("TELEPHOTO CAMERA\n\nWaiting for live video...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Keep the preview viewport fixed-height; only its pixmap is scaled
        # to the available space. This prevents video frames changing layout size.
        self.preview.setFixedHeight(300)
        self.preview.setMinimumWidth(0)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.preview.setObjectName("VideoPlaceholder")
        self.preview.setScaledContents(False)
        preview_layout.addWidget(self.preview)
        preview_hint = QLabel("Use this image to judge focus changes in real time.")
        preview_hint.setObjectName("Subtitle")
        preview_layout.addWidget(preview_hint)
        focus_layout.addWidget(preview_group)

        self.focus_position = QLabel("Focus position: —")
        self.focus_position.setObjectName("FocusPosition")
        self.focus_position.setAlignment(Qt.AlignmentFlag.AlignCenter)
        focus_layout.addWidget(self.focus_position)
        focus_hint = QLabel(
            "Tap for one precise step. Press and hold for continuous focus; release to stop."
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
        self.far_button.pressed.connect(lambda: self._focus_pressed(0))
        self.near_button.pressed.connect(lambda: self._focus_pressed(1))
        self.far_button.released.connect(self._focus_released)
        self.near_button.released.connect(self._focus_released)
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

        # Camera parameters are operational settings sent to the DWARF Mini.
        params_group = QGroupBox("CAMERA PARAMETERS")
        params_group.setStyleSheet(
            "QGroupBox { font-size: 15px; font-weight: 700; }"
        )
        params_layout = QGridLayout(params_group)

        params_layout.addWidget(QLabel("Telephoto filter"), 0, 0)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Astro", "astro")
        self.filter_combo.addItem("Duo-Band", "duo-band")
        index = self.filter_combo.findData(self.settings.camera_filter)
        if index >= 0:
            self.filter_combo.setCurrentIndex(index)
        params_layout.addWidget(self.filter_combo, 0, 1)

        params_layout.addWidget(QLabel("Gain (0–240)"), 1, 0)
        self.gain_spin = QSpinBox()
        self.gain_spin.setRange(0, 240)
        self.gain_spin.setValue(max(0, min(240, int(self.settings.camera_gain))))
        self.gain_spin.setSuffix("")
        params_layout.addWidget(self.gain_spin, 1, 1)

        params_layout.addWidget(QLabel("Shutter speed (seconds)"), 2, 0)
        self.exposure_spin = QDoubleSpinBox()
        self.exposure_spin.setRange(0.001, 90.0)
        self.exposure_spin.setDecimals(3)
        self.exposure_spin.setSingleStep(0.001)
        self.exposure_spin.setSuffix(" s")
        self.exposure_spin.setValue(
            max(1, min(90000, int(self.settings.camera_exposure_ms))) / 1000.0
        )
        params_layout.addWidget(self.exposure_spin, 2, 1)

        self.read_camera_button = QPushButton("READ CURRENT MINI SETTINGS")
        self.read_camera_button.setMinimumHeight(44)
        self.read_camera_button.clicked.connect(self._read_camera_parameters)
        params_layout.addWidget(self.read_camera_button, 4, 0, 1, 2)

        self.readback_status = QLabel("Device readback: not yet requested.")
        self.readback_status.setWordWrap(True)
        self.readback_status.setObjectName("Subtitle")
        params_layout.addWidget(self.readback_status, 5, 0, 1, 2)

        self.auto_exposure_button = QPushButton("AUTO EXPOSURE")
        self.auto_exposure_button.setMinimumHeight(48)
        self.auto_exposure_button.clicked.connect(self._auto_exposure)
        params_layout.addWidget(self.auto_exposure_button, 3, 0, 1, 2)
        layout.addWidget(params_group)

        # Calibration offsets are local alignment settings, not camera commands.
        calibration_group = QGroupBox("CAMERA CALIBRATION")
        calibration_group.setStyleSheet(
            "QGroupBox { font-size: 15px; font-weight: 700; }"
        )
        calibration_layout = QGridLayout(calibration_group)

        calibration_layout.addWidget(QLabel("Telephoto boresight X (px)"), 0, 0)
        self.boresight_x_spin = QSpinBox()
        self.boresight_x_spin.setRange(-1000, 1000)
        self.boresight_x_spin.setValue(max(-1000, min(1000, int(self.settings.tele_boresight_offset_x))))
        calibration_layout.addWidget(self.boresight_x_spin, 0, 1)

        calibration_layout.addWidget(QLabel("Telephoto boresight Y (px)"), 1, 0)
        self.boresight_y_spin = QSpinBox()
        self.boresight_y_spin.setRange(-1000, 1000)
        self.boresight_y_spin.setValue(max(-1000, min(1000, int(self.settings.tele_boresight_offset_y))))
        calibration_layout.addWidget(self.boresight_y_spin, 1, 1)

        boresight_hint = QLabel(
            "Offsets are measured from the wide-image center. Positive X is right; positive Y is down."
        )
        boresight_hint.setWordWrap(True)
        boresight_hint.setObjectName("Subtitle")
        calibration_layout.addWidget(boresight_hint, 2, 0, 1, 2)
        layout.addWidget(calibration_group)

        # Tracking preferences affect target acquisition in the Tracking tab.
        tracking_group = QGroupBox("TRACKING")
        tracking_group.setStyleSheet(
            "QGroupBox { font-size: 15px; font-weight: 700; }"
        )
        tracking_layout = QVBoxLayout(tracking_group)
        self.target_selection_magnification_check = QCheckBox(
            "Enable target-selection magnification"
        )
        self.target_selection_magnification_check.setMinimumHeight(42)
        self.target_selection_magnification_check.setChecked(
            bool(self.settings.target_selection_magnification_enabled)
        )
        self.target_selection_magnification_check.toggled.connect(
            self._save_tracking_preference
        )
        tracking_layout.addWidget(self.target_selection_magnification_check)
        tracking_hint = QLabel(
            "When enabled, the first tap magnifies the selected area to 4×; "
            "the second tap confirms the target."
        )
        tracking_hint.setWordWrap(True)
        tracking_hint.setObjectName("Subtitle")
        tracking_layout.addWidget(tracking_hint)
        layout.addWidget(tracking_group)

        # Mosaic capture preferences are independent of the camera Apply button.
        mosaic_group = QGroupBox("MOSAIC SETTINGS")
        mosaic_group.setStyleSheet(
            "QGroupBox { font-size: 15px; font-weight: 700; }"
        )
        mosaic_layout = QVBoxLayout(mosaic_group)
        self.mosaic_per_tile_autofocus_check = QCheckBox(
            "Enable intelligent per-tile autofocus"
        )
        self.mosaic_per_tile_autofocus_check.setMinimumHeight(42)
        self.mosaic_per_tile_autofocus_check.setChecked(
            bool(self.settings.mosaic_per_tile_autofocus_enabled)
        )
        self.mosaic_per_tile_autofocus_check.toggled.connect(
            self._save_mosaic_preference
        )
        mosaic_layout.addWidget(self.mosaic_per_tile_autofocus_check)

        overlap_row = QHBoxLayout()
        overlap_row.addWidget(QLabel("Mosaic tile overlap"))
        self.mosaic_overlap_spin = QSpinBox()
        self.mosaic_overlap_spin.setRange(10, 70)
        self.mosaic_overlap_spin.setSingleStep(5)
        self.mosaic_overlap_spin.setSuffix("%")
        self.mosaic_overlap_spin.setValue(
            max(10, min(70, int(self.settings.mosaic_overlap_percent)))
        )
        self.mosaic_overlap_spin.setToolTip(
            "Percentage of each tile that overlaps its neighboring tile. Recommended: 45%."
        )
        self.mosaic_overlap_spin.valueChanged.connect(self._save_mosaic_overlap)
        overlap_row.addWidget(self.mosaic_overlap_spin)
        overlap_row.addStretch(1)
        mosaic_layout.addLayout(overlap_row)

        mosaic_hint = QLabel(
            "COMETS fully autofocuses the first tile, then quickly checks "
            "nearby focus positions on later tiles. Full autofocus runs again "
            "only when the check finds a noticeably sharper position."
        )
        mosaic_hint.setWordWrap(True)
        mosaic_hint.setObjectName("Subtitle")
        mosaic_layout.addWidget(mosaic_hint)
        layout.addWidget(mosaic_group)

        self.apply_button = QPushButton("APPLY & REMEMBER SETTINGS")
        self.apply_button.setObjectName("ActionButton")
        self.apply_button.setMinimumHeight(56)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._apply_and_remember)
        layout.addWidget(self.apply_button)

        self.operation_status = QLabel(
            "Adjust camera parameters or calibration, then apply and remember settings."
        )
        self.operation_status.setWordWrap(True)
        layout.addWidget(self.operation_status)

        # Keep diagnostics at the bottom; they are mainly for troubleshooting.
        diagnostics_group = QGroupBox("AUTOFOCUS DIAGNOSTICS")
        diagnostics_layout = QVBoxLayout(diagnostics_group)
        self.autofocus_log = QPlainTextEdit()
        self.autofocus_log.setReadOnly(True)
        self.autofocus_log.setPlaceholderText(
            "Autofocus measurements will appear here and remain available after the run."
        )
        self.autofocus_log.setMaximumBlockCount(500)
        self.autofocus_log.setMinimumHeight(110)
        self.autofocus_log.setMaximumHeight(180)
        diagnostics_layout.addWidget(self.autofocus_log)
        self.copy_autofocus_log_button = QPushButton("COPY AUTOFOCUS LOG")
        self.copy_autofocus_log_button.clicked.connect(self._copy_autofocus_log)
        diagnostics_layout.addWidget(self.copy_autofocus_log_button)
        layout.addWidget(diagnostics_group)

        self.telescope.status_changed.connect(self._on_connection_status)
        self.telescope.camera_command_result.connect(self._on_camera_command_result)
        self.telescope.camera_parameters_changed.connect(self._on_camera_parameters)
        self.telescope.focus_position_changed.connect(self._on_focus_position)
        self.autofocus.status_changed.connect(self._on_autofocus_status)
        self.autofocus.finished.connect(self._on_autofocus_finished)
        self.autofocus.running_changed.connect(self._on_autofocus_running_changed)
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
        if not connected:
            self.autofocus.cancel()
            self._focus_hold_timer.stop()
            self._focus_hold_direction = None
            self.focus_position.setText("Focus position: —")
            self._tele_image = None
            self.preview.setPixmap(QPixmap())
            self.preview.setText("TELEPHOTO CAMERA\n\nConnect to the DWARF Mini to start preview.")
            self.readback_status.setText("Device readback: connect to the Mini to read settings.")
        self.connection_status.setText(
            "DWARF Mini connected. Camera controls are ready."
            if connected
            else status.message
        )
        self._on_autofocus_running_changed(self.autofocus.is_running)

    def _on_autofocus_running_changed(self, running: bool):
        connected = self._connected()
        self.far_button.setEnabled(connected and not running)
        self.near_button.setEnabled(connected and not running)
        self.apply_button.setEnabled(connected and not running)
        self.filter_combo.setEnabled(connected and not running)
        self.gain_spin.setEnabled(connected and not running)
        self.exposure_spin.setEnabled(connected and not running)
        self.auto_exposure_button.setEnabled(connected and not running)
        self.read_camera_button.setEnabled(connected and not running)
        self.autofocus_button.setEnabled(connected)
        self.autofocus_button.setText(
            "CANCEL AUTOFOCUS" if running else "AUTOFOCUS"
        )

    def _focus_pressed(self, direction: int):
        if not self._connected():
            return
        self._focus_hold_direction = direction
        self._focus_hold_timer.start()

    def _begin_continuous_focus(self):
        direction = self._focus_hold_direction
        if direction is None or not self._connected():
            return
        if not self.telescope.camera_focus_start(direction):
            self.operation_status.setText("Could not start continuous focus.")

    def _focus_released(self):
        if self._focus_hold_timer.isActive():
            self._focus_hold_timer.stop()
            direction = self._focus_hold_direction
            if direction is not None and self._connected():
                if not self.telescope.camera_focus_step(direction):
                    self.operation_status.setText("Could not send focus step.")
        else:
            self._stop_manual_focus()
        self._focus_hold_direction = None

    def _stop_manual_focus(self):
        if self._connected():
            self.telescope.camera_focus_stop()

    def _on_focus_position(self, position: int):
        self.focus_position.setText(f"Focus position: {position:,}")

    def _read_camera_parameters(self):
        if not self._connected():
            return
        self.read_camera_button.setEnabled(False)
        self.readback_status.setText("Reading current settings from the DWARF Mini...")
        if not self.telescope.read_camera_parameters():
            self.read_camera_button.setEnabled(True)
            self.readback_status.setText("Could not request camera settings. Check the connection.")

    def _on_camera_parameters(self, parameters):
        filter_value = parameters.get("filterValue")
        if filter_value == 1:
            self.filter_combo.setCurrentIndex(self.filter_combo.findData("astro"))
            filter_text = "Astro"
        elif filter_value == 2:
            self.filter_combo.setCurrentIndex(self.filter_combo.findData("duo-band"))
            filter_text = "Duo-Band"
        elif filter_value is None:
            filter_text = "Unavailable"
        else:
            filter_text = f"Unknown ({filter_value})"

        gain = parameters.get("gain")
        if isinstance(gain, (int, float)) and 0 <= gain <= 240:
            self.gain_spin.setValue(int(round(gain)))
            gain_text = str(int(round(gain)))
        else:
            gain_text = f"Unavailable ({gain})"

        exposure = parameters.get("exposure")
        if isinstance(exposure, (int, float)) and exposure > 0:
            self.exposure_spin.setValue(max(0.001, min(90.0, float(exposure) / 1000.0)))
            exposure_text = f"{float(exposure) / 1000.0:.3f} s"
        else:
            exposure_text = f"Unavailable ({exposure})"

        self.readback_status.setText(
            f"Read from Mini — Filter: {filter_text} | Exposure: {exposure_text} | Gain: {gain_text}"
        )
        self.read_camera_button.setEnabled(self._connected() and not self.autofocus.is_running)

    def _auto_exposure(self):
        if not self._connected():
            return
        if self.telescope.set_camera_auto_exposure():
            self.settings.camera_auto_exposure = True
            self.settings.camera_configured = True
            save_settings(self.settings)
            self.operation_status.setText("Automatic exposure enabled.")
        else:
            self.operation_status.setText("Could not enable automatic exposure.")

    def _autofocus(self):
        if self.autofocus.is_running:
            self.autofocus.cancel()
            return
        if not self._connected():
            return
        self.autofocus_log.clear()
        self._autofocus_log_active = True
        self.autofocus_log.appendPlainText("Autofocus run started.")
        if not self.autofocus.start():
            self._autofocus_log_active = False

    def _on_autofocus_status(self, message: str):
        self.operation_status.setText(message)
        if self._autofocus_log_active:
            self.autofocus_log.appendPlainText(message)

    def _on_autofocus_finished(self, message: str):
        if self._autofocus_log_active:
            self.autofocus_log.appendPlainText(f"Run finished: {message}")
        self._autofocus_log_active = False

    def _copy_autofocus_log(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.autofocus_log.toPlainText())
        self.operation_status.setText("Autofocus diagnostic log copied to clipboard.")

    def _save_tracking_preference(self, enabled: bool):
        self.settings.target_selection_magnification_enabled = bool(enabled)
        save_settings(self.settings)
        if hasattr(self, "operation_status"):
            self.operation_status.setText(
                "Target-selection magnification enabled."
                if enabled
                else "Target-selection magnification disabled."
            )

    def _save_mosaic_preference(self, enabled: bool):
        self.settings.mosaic_per_tile_autofocus_enabled = bool(enabled)
        save_settings(self.settings)
        if hasattr(self, "operation_status"):
            self.operation_status.setText(
                "Per-tile Mosaic autofocus enabled."
                if enabled
                else "Per-tile Mosaic autofocus disabled."
            )

    def _save_mosaic_overlap(self, value: int):
        self.settings.mosaic_overlap_percent = max(10, min(70, int(value)))
        save_settings(self.settings)
        if hasattr(self, "operation_status"):
            self.operation_status.setText(
                f"Mosaic tile overlap set to {self.settings.mosaic_overlap_percent}%."
            )

    def _apply_and_remember(self):
        if not self._connected():
            return
        self.settings.camera_filter = self.filter_combo.currentData()
        self.settings.camera_gain = self.gain_spin.value()
        self.settings.camera_exposure_ms = round(self.exposure_spin.value() * 1000)
        self.settings.camera_auto_exposure = False
        self.settings.tele_boresight_offset_x = self.boresight_x_spin.value()
        self.settings.tele_boresight_offset_y = self.boresight_y_spin.value()
        self.settings.target_selection_magnification_enabled = (
            self.target_selection_magnification_check.isChecked()
        )
        self.settings.mosaic_per_tile_autofocus_enabled = (
            self.mosaic_per_tile_autofocus_check.isChecked()
        )
        self.settings.mosaic_overlap_percent = self.mosaic_overlap_spin.value()
        self.settings.camera_configured = True
        save_settings(self.settings)
        self._camera_command_error = None
        self._apply_pending_actions = {"filter", "gain", "exposure"}
        self.operation_status.setText(
            "Applying filter, gain, and manual shutter speed..."
        )
        filter_sent = self.telescope.set_camera_filter(self.settings.camera_filter)
        gain_sent = self.telescope.set_camera_gain(self.settings.camera_gain)
        exposure_sent = self.telescope.set_camera_exposure(
            self.settings.camera_exposure_ms
        )
        if not filter_sent or not gain_sent or not exposure_sent:
            self._apply_pending_actions.clear()
            self.operation_status.setText(
                "One or more camera settings could not be sent. Check the connection."
            )

    def _on_camera_command_result(self, action: str, success: bool, message: str):
        # Apply queues filter, gain, and exposure separately. Keep the first
        # failure visible instead of allowing a later success to hide it.
        if action in getattr(self, "_apply_pending_actions", set()):
            self._apply_pending_actions.discard(action)
            if not success:
                self._camera_command_error = f"{action}: {message}"
                self.operation_status.setText(self._camera_command_error)
            elif not self._camera_command_error:
                self.operation_status.setText(message)

            if (
                not self._apply_pending_actions
                and not self._camera_command_error
            ):
                self.operation_status.setText(
                    "Settings applied. Reading them back from the Mini..."
                )
                self._read_camera_parameters()
            return

        if not success:
            self._camera_command_error = f"{action}: {message}"
            self.operation_status.setText(self._camera_command_error)
        elif not getattr(self, "_camera_command_error", None):
            self.operation_status.setText(message)
        if action == "read_parameters":
            self.read_camera_button.setEnabled(
                self._connected() and not self.autofocus.is_running
            )
            if not success:
                self.readback_status.setText(
                    f"Could not read camera settings: {message}"
                )
