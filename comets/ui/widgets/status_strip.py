from PySide6.QtWidgets import QFrame, QLabel, QHBoxLayout


class StatusStrip(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("StatusStrip")

        layout = QHBoxLayout(self)

        self.connection = QLabel("OFFLINE")
        self.network = QLabel("DWARF: not connected")
        self.battery = QLabel("BATTERY: --")
        self.filter = QLabel("FILTER: UNAVAILABLE")
        self.gain = QLabel("GAIN: --")
        self.exposure = QLabel("EXPOSURE: --")

        layout.addWidget(self.connection)
        layout.addStretch(1)
        for widget in (
            self.network,
            self.battery,
            self.filter,
            self.gain,
            self.exposure,
        ):
            layout.addWidget(widget)
            layout.addSpacing(14)

    def set_connection_status(self, status):
        self.connection.setText(status.state.value.upper())

    def set_network(self, host, mode):
        if mode == "STA":
            label = "HOME WI-FI"
        elif mode == "AP":
            label = "MINI HOTSPOT"
        else:
            label = "UNKNOWN"

        self.network.setText(f"DWARF: {host} ({label})")

    def set_filter(self, value):
        labels = {1: "ASTRO", 2: "DUO-BAND"}
        label = labels.get(value, "UNAVAILABLE")
        self.filter.setText(f"FILTER: {label}")

    def set_camera_parameters(self, parameters):
        self.set_filter(parameters.get("filterValue"))

        gain = parameters.get("gain")
        if isinstance(gain, (int, float)) and 0 <= gain <= 240:
            self.gain.setText(f"GAIN: {int(round(gain))}")
        else:
            self.gain.setText("GAIN: UNAVAILABLE")

        exposure = parameters.get("exposure")
        if isinstance(exposure, (int, float)) and exposure > 0:
            self.exposure.setText(f"EXPOSURE: {float(exposure) / 1000.0:.3f} s")
        else:
            self.exposure.setText("EXPOSURE: UNAVAILABLE")

    def set_gain_exposure(self, gain, exposure_ms):
        if isinstance(gain, (int, float)) and 0 <= gain <= 240:
            self.gain.setText(f"GAIN: {int(round(gain))}")
        if isinstance(exposure_ms, (int, float)) and exposure_ms > 0:
            self.exposure.setText(f"EXPOSURE: {float(exposure_ms) / 1000.0:.3f} s")

    def set_battery(self, level):
        self.battery.setText(f"BATTERY: {level}%")
