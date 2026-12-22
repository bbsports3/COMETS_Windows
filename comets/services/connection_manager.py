"""Network selection and RTSP reachability checks for DWARF MINI COMETS.

This module does not connect to the SDK, open cameras, or move the telescope.
It only selects the configured DWARF Mini address by checking TCP port 554.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import socket
from typing import Callable


class ConnectionMode(str, Enum):
    AUTO = "AUTO"
    STA = "STA"
    AP = "AP"


@dataclass(frozen=True)
class ConnectionSettings:
    home_wifi_ip: str = "192.168.1.181"
    hotspot_ip: str = "192.168.88.1"
    preferred_connection: ConnectionMode | str = ConnectionMode.AUTO
    timeout_seconds: float = 1.5


@dataclass(frozen=True)
class ConnectionResult:
    connected: bool
    host: str | None
    mode: ConnectionMode | None
    message: str
    checked: tuple[tuple[str, bool], ...]

    @property
    def wide_rtsp_url(self) -> str | None:
        return f"rtsp://{self.host}/ch1/stream0" if self.host else None

    @property
    def tele_rtsp_url(self) -> str | None:
        return f"rtsp://{self.host}/ch0/stream0" if self.host else None


Probe = Callable[[str, int, float], bool]


def _tcp_probe(host: str, port: int, timeout_seconds: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_seconds):
            return True
    except (OSError, TimeoutError):
        return False


def _normalize_mode(value: ConnectionMode | str) -> ConnectionMode:
    try:
        return value if isinstance(value, ConnectionMode) else ConnectionMode(str(value).strip().upper())
    except ValueError as exc:
        raise ValueError("preferred_connection must be Auto, STA, or AP") from exc


def resolve_connection(settings: ConnectionSettings, probe: Probe = _tcp_probe) -> ConnectionResult:
    """Select the first configured Mini IP whose RTSP TCP port is reachable.

    AUTO checks STA/home Wi-Fi first, then AP/hotspot. STA and AP each check
    only their corresponding address. No fallback to another mode occurs for
    an explicit STA/AP selection.
    """
    mode = _normalize_mode(settings.preferred_connection)
    if settings.timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be greater than zero")

    if mode is ConnectionMode.STA:
        candidates = ((settings.home_wifi_ip, ConnectionMode.STA),)
    elif mode is ConnectionMode.AP:
        candidates = ((settings.hotspot_ip, ConnectionMode.AP),)
    else:
        candidates = (
            (settings.home_wifi_ip, ConnectionMode.STA),
            (settings.hotspot_ip, ConnectionMode.AP),
        )

    checked: list[tuple[str, bool]] = []
    for host, actual_mode in candidates:
        reachable = bool(probe(host, 554, settings.timeout_seconds))
        checked.append((host, reachable))
        if reachable:
            label = "Home Wi-Fi / STA" if actual_mode is ConnectionMode.STA else "Mini hotspot / AP"
            return ConnectionResult(
                connected=True,
                host=host,
                mode=actual_mode,
                message=f"DWARF Mini RTSP service reachable at {host} ({label}).",
                checked=tuple(checked),
            )

    checked_text = ", ".join(host for host, _ in checked)
    return ConnectionResult(
        connected=False,
        host=None,
        mode=None,
        message=(
            f"DWARF Mini RTSP service not reachable on port 554 at: {checked_text}. "
            "Check the PC Wi-Fi connection, Mini IP, and required DWARFLAB app handoff."
        ),
        checked=tuple(checked),
    )
