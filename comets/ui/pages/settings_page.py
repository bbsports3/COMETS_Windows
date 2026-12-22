
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QComboBox,
    QMessageBox,
)

from comets.config.settings import AppSettings, save_settings
from comets.services.connection_manager import (
    ConnectionMode,
    ConnectionSettings,
    resolve_connection,
)


class SettingsPage(QWidget):
    def __init__(self, settings: AppSettings):
        super().__init__()
        self.settings = settings

        layout = QVBoxLayout(self)

        title = QLabel("SETTINGS")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        form = QFormLayout()

        self.home_ip = QLineEdit(settings.home_dwarf_ip)
        self.hotspot_ip = QLineEdit(settings.hotspot_dwarf_ip)

        self.network = QComboBox()
        self.network.addItem("Automatic detection", "auto")
        self.network.addItem("Home Wi-Fi (STA)", "home")
        self.network.addItem("DWARF hotspot (AP)", "hotspot")
        self.network.setCurrentIndex(
            max(0, self.network.findData(settings.active_network))
        )

        form.addRow("Home Wi-Fi DWARF IP", self.home_ip)
        form.addRow("DWARF hotspot IP", self.hotspot_ip)
        form.addRow("Preferred connection", self.network)

        layout.addLayout(form)

        save = QPushButton("SAVE SETTINGS")
        save.clicked.connect(self.save)
        layout.addWidget(save)

        self.test_button = QPushButton("TEST CONNECTION")
        self.test_button.clicked.connect(self.test_connection)
        layout.addWidget(self.test_button)

        self.connection_status = QLabel(
            "Connection has not been tested."
        )
        self.connection_status.setWordWrap(True)
        layout.addWidget(self.connection_status)

        layout.addStretch(1)

    def save(self):
        self.settings.home_dwarf_ip = self.home_ip.text().strip()
        self.settings.hotspot_dwarf_ip = self.hotspot_ip.text().strip()
        self.settings.active_network = self.network.currentData()

        save_settings(self.settings)
        self.connection_status.setText("Settings saved.")

    def test_connection(self):
        # Save the current values before testing.
        self.save()

        mode_map = {
            "auto": ConnectionMode.AUTO,
            "home": ConnectionMode.STA,
            "hotspot": ConnectionMode.AP,
        }

        preferred_mode = mode_map.get(self.settings.active_network)

        if preferred_mode is None:
            QMessageBox.warning(
                self,
                "Invalid Connection Mode",
                "Please select Auto, Home Wi-Fi, or DWARF hotspot.",
            )
            return

        self.test_button.setEnabled(False)
        self.test_button.setText("TESTING...")
        self.connection_status.setText(
            "Checking the DWARF Mini RTSP service..."
        )

        try:
            connection_settings = ConnectionSettings(
                home_wifi_ip=self.settings.home_dwarf_ip,
                hotspot_ip=self.settings.hotspot_dwarf_ip,
                preferred_connection=preferred_mode,
                timeout_seconds=1.5,
            )

            result = resolve_connection(connection_settings)

            self.connection_status.setText(result.message)

            if result.connected:
                QMessageBox.information(
                    self,
                    "DWARF Mini Found",
                    result.message
                    + "\n\nWide camera: "
                    + result.wide_rtsp_url
                    + "\nTele camera: "
                    + result.tele_rtsp_url,
                )
            else:
                QMessageBox.warning(
                    self,
                    "DWARF Mini Not Found",
                    result.message,
                )

        except (ValueError, OSError) as exc:
            self.connection_status.setText(
                f"Connection test error: {exc}"
            )
            QMessageBox.warning(
                self,
                "Connection Test Error",
                str(exc),
            )

        finally:
            self.test_button.setEnabled(True)
            self.test_button.setText("TEST CONNECTION")
