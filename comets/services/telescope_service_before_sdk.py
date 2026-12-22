from comets.config.settings import AppSettings
from comets.core.models import ConnectionState, ServiceStatus

class TelescopeService:
    # Hardware/SDK implementation will be connected after source inventory.
    def __init__(self, settings: AppSettings):
        self.settings = settings
        self._state = ConnectionState.OFFLINE
        self._message = "Offline demo — no telescope connection"

    def connect(self) -> bool:
        self._message = "Demo only: no telescope connection is attempted"
        return False

    def disconnect(self) -> None:
        self._state = ConnectionState.OFFLINE
        self._message = "Offline"

    def status(self) -> ServiceStatus:
        return ServiceStatus(self._state, self._message)
