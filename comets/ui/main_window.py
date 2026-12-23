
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


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings, services: ServiceManager):
        super().__init__()

        self.settings = settings
        self.services = services
        self._connected_host = None
        self._closing = False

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
            ),
            "mosaic": MosaicPage(
                services.camera,
                services.telescope,
                services.mosaic,
            ),
            "settings": SettingsPage(settings),
        }

        for page in self.pages.values():
            self.stack.addWidget(page)

        body.addWidget(self.stack, 1)

        outer.addLayout(body, 1)
        outer.addWidget(self.status_strip)

        self.setCentralWidget(root)

        self.services.telescope.status_changed.connect(
            self.on_telescope_status
        )

        self.services.telescope.battery_changed.connect(
            self.status_strip.set_battery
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

    def connect_to_dwarf(self):
        current = self.services.telescope.status()

        if current.state == ConnectionState.CONNECTED:
            self.pages["home"].set_connection_message(
                "DWARF Mini is already connected."
            )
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

    def on_telescope_status(self, status):
        self.status_strip.set_connection_status(status)

        self.pages["home"].set_connection_message(
            status.message
        )

        if status.state in (
            ConnectionState.CONNECTED,
            ConnectionState.ERROR,
            ConnectionState.OFFLINE,
        ):
            self.pages["home"].connect_button.setEnabled(True)

        if (
            self._closing
            and status.state == ConnectionState.OFFLINE
        ):
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return

        event.ignore()
        self._closing = True

        self.pages["tracking"].shutdown()
        self.pages["mosaic"].shutdown()
        self.services.camera.stop()
        self.services.telescope.disconnect()

