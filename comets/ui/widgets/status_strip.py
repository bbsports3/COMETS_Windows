
from PySide6.QtWidgets import QFrame, QLabel, QHBoxLayout


class StatusStrip(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("StatusStrip")

        layout = QHBoxLayout(self)

        self.connection = QLabel("OFFLINE")
        self.network = QLabel("DWARF: not connected")
        self.battery = QLabel("BATTERY: --")
        self.activity = QLabel("READY")

        layout.addWidget(self.connection)
        layout.addStretch(1)
        layout.addWidget(self.network)
        layout.addSpacing(14)
        layout.addWidget(self.battery)
        layout.addSpacing(18)
        layout.addWidget(self.activity)

    def set_connection_status(self, status):
        self.connection.setText(status.state.value.upper())
        self.activity.setText(status.message)

    def set_network(self, host, mode):
        if mode == "STA":
            label = "HOME WI-FI"
        elif mode == "AP":
            label = "MINI HOTSPOT"
        else:
            label = "UNKNOWN"

        self.network.setText(f"DWARF: {host} ({label})")

    def set_battery(self, level):
        self.battery.setText(f"BATTERY: {level}%")
