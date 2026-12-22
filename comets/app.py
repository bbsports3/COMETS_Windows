import sys
from PySide6.QtWidgets import QApplication
from comets.config.settings import load_settings
from comets.services.service_manager import ServiceManager
from comets.ui.main_window import MainWindow

def run() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DWARF MINI COMETS")
    settings = load_settings()
    window = MainWindow(settings, ServiceManager(settings))
    window.show()
    return app.exec()
