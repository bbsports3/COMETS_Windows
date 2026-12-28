from dataclasses import dataclass, asdict
import json
from pathlib import Path

SETTINGS_FILE = Path.home() / "AppData" / "Roaming" / "DwarfMiniCOMETS" / "settings.json"

@dataclass
class AppSettings:
    home_dwarf_ip: str = "192.168.1.181"
    hotspot_dwarf_ip: str = "192.168.88.1"
    active_network: str = "auto"
    camera_filter: str = "astro"
    camera_gain: int = 110
    camera_exposure_ms: int = 166
    camera_auto_exposure: bool = True
    camera_configured: bool = False
    tele_boresight_offset_x: int = 45
    tele_boresight_offset_y: int = 0
    target_selection_magnification_enabled: bool = False
    mosaic_per_tile_autofocus_enabled: bool = False
    mosaic_overlap_percent: int = 45

def load_settings(path: Path = SETTINGS_FILE) -> AppSettings:
    if not path.exists():
        return AppSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        allowed = AppSettings.__dataclass_fields__.keys()
        return AppSettings(**{k: v for k, v in data.items() if k in allowed})
    except (OSError, ValueError, TypeError):
        return AppSettings()

def save_settings(settings: AppSettings, path: Path = SETTINGS_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
