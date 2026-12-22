from dataclasses import dataclass
from enum import Enum

class ConnectionState(str, Enum):
    OFFLINE = "Offline"
    CONNECTING = "Connecting"
    CONNECTED = "Connected"
    ERROR = "Error"

@dataclass(frozen=True)
class ServiceStatus:
    state: ConnectionState
    message: str
