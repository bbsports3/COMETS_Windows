
import sys

from PySide6.QtCore import QCoreApplication, QTimer
from comets.config.settings import AppSettings
from comets.services.telescope_service import TelescopeService
from comets.core.models import ConnectionState

app = QCoreApplication(sys.argv)
service = TelescopeService(AppSettings())

disconnecting = False

def on_status(status):
    global disconnecting

    print(f"{status.state.value}: {status.message}", flush=True)

    if status.state == ConnectionState.CONNECTED and not disconnecting:
        disconnecting = True
        print("Connection confirmed. Testing graceful shutdown...", flush=True)
        QTimer.singleShot(2000, service.disconnect)

    elif status.state == ConnectionState.OFFLINE and disconnecting:
        print("Graceful shutdown confirmed.", flush=True)
        app.quit()

def on_log(message):
    print(f"LOG: {message}", flush=True)

service.status_changed.connect(on_status)
service.log_message.connect(on_log)

def timeout():
    global disconnecting

    print("Test timed out.", flush=True)

    if not disconnecting:
        disconnecting = True
        service.disconnect()
        QTimer.singleShot(4000, app.quit)
    else:
        app.quit()

timer = QTimer()
timer.setSingleShot(True)
timer.timeout.connect(timeout)
timer.start(20000)

print("Starting SDK service test...", flush=True)
service.connect("192.168.1.181")

app.exec()
