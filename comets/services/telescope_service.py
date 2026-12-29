from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from comets.config.settings import AppSettings
from comets.core.models import ConnectionState, ServiceStatus


class TelescopeService(QObject):
    status_changed = Signal(object)
    battery_changed = Signal(int)
    log_message = Signal(str)
    motor_status_changed = Signal(str)
    photo_captured = Signal(str)
    photo_capture_failed = Signal(str)
    camera_command_result = Signal(str, bool, str)
    camera_parameters_changed = Signal(object)
    camera_filter_changed = Signal(object)
    focus_position_changed = Signal(int)

    DIRECTIONS = {
        "right",
        "up",
        "left",
        "down",
        "up_right",
        "down_right",
        "up_left",
        "down_left",
    }

    MOTOR_STRENGTH = 0.30
    MAX_MOTOR_STRENGTH = 0.35

    def __init__(self, settings: AppSettings):
        super().__init__()

        self.settings = settings
        self._state = ConnectionState.OFFLINE
        self._message = "Offline"
        self._host: str | None = None
        self._stopping = False
        self._stdout_buffer = ""
        self._motor_direction: str | None = None
        self._latest_focus_position: int | None = None
        self._motion_revision = 0
        self._autofocus_reference_position: int | None = None
        self._autofocus_reference_revision: int | None = None

        self._project_root = Path(__file__).resolve().parents[2]
        self._bridge_script = (
            self._project_root / "sdk_bridge" / "dwarf_bridge.js"
        )
        self._bridge_directory = self._project_root / "sdk_bridge"

        self._process = QProcess(self)
        self._process.setWorkingDirectory(str(self._bridge_directory))
        self._process.setProcessChannelMode(
            QProcess.ProcessChannelMode.SeparateChannels
        )

        self._process.readyReadStandardOutput.connect(
            self._read_stdout
        )
        self._process.readyReadStandardError.connect(
            self._read_stderr
        )
        self._process.started.connect(self._on_started)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_process_error)

        self._stop_timer = QTimer(self)
        self._stop_timer.setSingleShot(True)
        self._stop_timer.timeout.connect(self._force_stop)

    def connect(self, host: str) -> bool:
        if self._process.state() != QProcess.ProcessState.NotRunning:
            return False

        host = host.strip()

        if not host:
            self._set_status(
                ConnectionState.ERROR,
                "No DWARF Mini IP address supplied.",
            )
            return False

        if not self._bridge_script.is_file():
            self._set_status(
                ConnectionState.ERROR,
                f"SDK bridge not found: {self._bridge_script}",
            )
            return False

        self._host = host
        self._latest_focus_position = None
        self._motion_revision = 0
        self._autofocus_reference_position = None
        self._autofocus_reference_revision = None
        self._stopping = False
        self._stdout_buffer = ""
        self._motor_direction = None

        self._set_status(
            ConnectionState.CONNECTING,
            f"Starting SDK connection to {host}...",
        )

        self._process.start(
            "node",
            [str(self._bridge_script), host],
        )

        return True

    def disconnect(self) -> None:
        if self._process.state() == QProcess.ProcessState.NotRunning:
            self._set_status(ConnectionState.OFFLINE, "Offline")
            return

        if self._stopping:
            return

        self._stopping = True
        self._motor_direction = None

        self._set_status(
            ConnectionState.CONNECTING,
            "Disconnecting from DWARF Mini...",
        )

        self._send_command({"action": "shutdown"})

        self._stop_timer.start(5000)

    def status(self) -> ServiceStatus:
        return ServiceStatus(self._state, self._message)

    def is_connected(self) -> bool:
        return (
            self._state == ConnectionState.CONNECTED
            and self._process.state()
            != QProcess.ProcessState.NotRunning
            and not self._stopping
        )

    @property
    def latest_focus_position(self) -> int | None:
        return self._latest_focus_position

    def record_autofocus_reference(self) -> None:
        """Remember the successful focus and telescope-motion state."""
        if self._latest_focus_position is None:
            self._autofocus_reference_position = None
            self._autofocus_reference_revision = None
            return
        self._autofocus_reference_position = self._latest_focus_position
        self._autofocus_reference_revision = self._motion_revision

    def has_unchanged_autofocus_reference(self) -> bool:
        """True only if focus and pointing have not moved since full autofocus."""
        return (
            self._autofocus_reference_position is not None
            and self._autofocus_reference_revision == self._motion_revision
            and self._latest_focus_position == self._autofocus_reference_position
        )

    def move(
        self,
        direction: str,
        strength: float = MOTOR_STRENGTH,
    ) -> bool:
        if not self.is_connected():
            self.log_message.emit(
                "Motor command rejected: telescope is not connected."
            )
            return False

        if direction not in self.DIRECTIONS:
            self.log_message.emit(
                f"Motor command rejected: invalid direction '{direction}'."
            )
            return False

        try:
            strength = float(strength)
        except (TypeError, ValueError):
            return False

        if not 0.02 <= strength <= self.MAX_MOTOR_STRENGTH:
            self.log_message.emit(
                "Motor strength must be between 0.02 and 0.35."
            )
            return False

        if not self._send_command({
            "action": "move",
            "direction": direction,
            "strength": strength,
        }):
            return False

        self._motor_direction = direction
        self._motion_revision += 1
        return True

    def stop_motor(self) -> bool:
        if not self.is_connected():
            self._motor_direction = None
            return False

        self._motor_direction = None

        return self._send_command({
            "action": "stop",
        })

    def capture_photo(self, output_dir: str | Path) -> bool:
        if not self.is_connected():
            self.log_message.emit(
                "Photo capture rejected: telescope is not connected."
            )
            return False

        folder = str(output_dir).strip()
        if not folder:
            return False

        return self._send_command({
            "action": "capture_photo",
            "outputDir": folder,
        })

    def camera_focus_start(self, direction: int) -> bool:
        if direction not in (0, 1) or not self.is_connected():
            return False
        sent = self._send_command({"action": "camera_focus_start", "direction": direction})
        if sent:
            self._motion_revision += 1
        return sent

    def camera_focus_step(self, direction: int) -> bool:
        if direction not in (0, 1) or not self.is_connected():
            return False
        sent = self._send_command({"action": "camera_focus_step", "direction": direction})
        if sent:
            self._motion_revision += 1
        return sent

    def camera_focus_stop(self) -> bool:
        if not self.is_connected():
            return False
        return self._send_command({"action": "camera_focus_stop"})

    def read_camera_parameters(self) -> bool:
        if not self.is_connected():
            return False
        return self._send_command({"action": "camera_read_parameters"})

    def set_camera_filter(self, camera_filter: str) -> bool:
        if camera_filter not in ("astro", "duo-band") or not self.is_connected():
            return False
        return self._send_command({"action": "camera_set_filter", "filter": camera_filter})

    def set_camera_gain(self, value: int) -> bool:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 240:
            return False
        if not self.is_connected():
            return False
        return self._send_command({"action": "camera_set_gain", "value": value})

    def set_camera_exposure(self, value_ms: int) -> bool:
        if (
            isinstance(value_ms, bool)
            or not isinstance(value_ms, int)
            or not 1 <= value_ms <= 90000
            or not self.is_connected()
        ):
            return False
        return self._send_command({
            "action": "camera_set_exposure",
            "value": value_ms,
        })

    def set_camera_auto_exposure(self) -> bool:
        if not self.is_connected():
            return False
        return self._send_command({"action": "camera_auto_exposure"})

    def _send_command(self, command: dict) -> bool:
        if self._process.state() != QProcess.ProcessState.Running:
            return False

        try:
            message = json.dumps(command) + "\n"
            written = self._process.write(message.encode("utf-8"))

            if written < 0:
                self.log_message.emit(
                    "Could not send command to SDK bridge."
                )
                return False

            return True

        except (TypeError, ValueError, RuntimeError) as error:
            self.log_message.emit(
                f"SDK command error: {error}"
            )
            return False

    def _set_status(
        self,
        state: ConnectionState,
        message: str,
    ) -> None:
        self._state = state
        self._message = message
        self.status_changed.emit(self.status())

    def _on_started(self) -> None:
        self.log_message.emit("SDK bridge process started.")

    def _read_stdout(self) -> None:
        data = bytes(self._process.readAllStandardOutput())
        self._stdout_buffer += data.decode("utf-8", errors="replace")

        while "\n" in self._stdout_buffer:
            line, self._stdout_buffer = self._stdout_buffer.split(
                "\n", 1
            )
            self._handle_bridge_line(line.strip())

    def _handle_bridge_line(self, line: str) -> None:
        if not line:
            return

        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            # Ignore routine SDK chatter; retain actionable error messages.
            if any(token in line.lower() for token in ('error', 'failed', 'exception')):
                self.log_message.emit(line)
            return

        event = message.get("event")

        if event == "tele_camera_ready":
            success = message.get("success") is True
            detail = message.get("message")
            if success:
                output = "TELEPHOTO SDK INITIALIZATION: SUCCESS"
            else:
                output = (
                    "TELEPHOTO SDK INITIALIZATION: FAILED"
                    + (f" — {detail}" if detail else "")
                )
            self.log_message.emit(output)

        elif event == "connecting":
            self._set_status(
                ConnectionState.CONNECTING,
                f"Connecting to DWARF Mini at {message.get('host', self._host)}...",
            )

        elif event == "connected":
            self._set_status(
                ConnectionState.CONNECTED,
                f"DWARF Mini connected at {message.get('host', self._host)}.",
            )

        elif event == "connection_state":
            connected = message.get("connected") is True

            if connected:
                self._set_status(
                    ConnectionState.CONNECTED,
                    f"DWARF Mini connected at {self._host}.",
                )
            elif not self._stopping:
                self._motor_direction = None
                self._set_status(
                    ConnectionState.CONNECTING,
                    "SDK connection interrupted; reconnecting...",
                )

        elif event == "battery":
            level = message.get("level")

            if isinstance(level, int) and 0 <= level <= 100:
                self.battery_changed.emit(level)

        elif event == "motor_moving":
            self.motor_status_changed.emit(
                message.get("direction", "moving")
            )

        elif event == "motor_stopped":
            self.motor_status_changed.emit("stopped")

        elif event == "focus_position":
            position = message.get("position")
            if isinstance(position, int) and not isinstance(position, bool):
                self._latest_focus_position = position
                self.focus_position_changed.emit(position)

        elif event == "camera_parameters":
            self.camera_parameters_changed.emit(message)

        elif event == "camera_filter_state":
            self.camera_filter_changed.emit(message.get("filterValue"))

        elif event == "camera_command_result":
            self.camera_command_result.emit(
                str(message.get("action", "camera")),
                message.get("success") is True,
                str(message.get("message", "Camera command completed.")),
            )

        elif event == "photo_captured":
            self.photo_captured.emit(message.get("path", ""))

        elif event == "photo_capture_failed":
            self.photo_capture_failed.emit(
                message.get("message", "Photo capture failed.")
            )

        elif event == "motor_error":
            self._motor_direction = None
            self.motor_status_changed.emit("error")
            self.log_message.emit(
                f"Motor error: {message.get('message', 'Unknown error')}"
            )

        elif event == "disconnecting":
            self.log_message.emit("SDK bridge is disconnecting.")

        elif event == "offline":
            self.log_message.emit("SDK bridge is offline.")

        else:
            self.log_message.emit(line)

    def _read_stderr(self) -> None:
        data = bytes(self._process.readAllStandardError())
        message = data.decode("utf-8", errors="replace").strip()

        if message:
            # Suppress routine SDK command/response tracing during movement.
            lowered = message.lower()
            if any(token in lowered for token in ('error', 'failed', 'exception', 'warning')):
                self.log_message.emit(message)

    def _on_process_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._set_status(
                ConnectionState.ERROR,
                f"Could not start Node SDK bridge: {self._process.errorString()}",
            )
            self.log_message.emit(self._process.errorString())

    def _on_finished(self, exit_code: int, exit_status) -> None:
        self._stop_timer.stop()
        self._motor_direction = None

        if self._stopping:
            self._set_status(ConnectionState.OFFLINE, "Offline")
            self._stopping = False
            return

        if exit_code == 0:
            self._set_status(
                ConnectionState.OFFLINE,
                "SDK bridge exited.",
            )
        else:
            self._set_status(
                ConnectionState.ERROR,
                f"SDK bridge stopped unexpectedly (exit code {exit_code}).",
            )

    def _force_stop(self) -> None:
        if self._process.state() != QProcess.ProcessState.NotRunning:
            self.log_message.emit(
                "SDK bridge did not stop in time; terminating it."
            )
            self._process.kill()
