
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

    def __init__(self, settings: AppSettings):
        super().__init__()

        self.settings = settings
        self._state = ConnectionState.OFFLINE
        self._message = "Offline"
        self._host: str | None = None
        self._stopping = False
        self._stdout_buffer = ""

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
        self._stopping = False
        self._stdout_buffer = ""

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

        self._stopping = True
        self._set_status(
            ConnectionState.CONNECTING,
            "Disconnecting from DWARF Mini...",
        )

        self._process.write(b"shutdown\n")
        self._process.waitForBytesWritten(500)

        self._stop_timer.start(3000)

    def status(self) -> ServiceStatus:
        return ServiceStatus(self._state, self._message)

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
            self.log_message.emit(line)
            return

        event = message.get("event")

        if event == "connecting":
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
                self._set_status(
                    ConnectionState.CONNECTING,
                    "SDK connection interrupted; reconnecting...",
                )

        elif event == "battery":
            level = message.get("level")

            if isinstance(level, int) and 0 <= level <= 100:
                self.battery_changed.emit(level)

        elif event == "disconnecting":
            self.log_message.emit("SDK bridge is disconnecting.")

        else:
            self.log_message.emit(line)

    def _read_stderr(self) -> None:
        data = bytes(self._process.readAllStandardError())
        message = data.decode("utf-8", errors="replace").strip()

        if message:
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
