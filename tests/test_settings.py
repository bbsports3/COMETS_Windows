import tempfile
import unittest
from pathlib import Path
from comets.config.settings import AppSettings, load_settings, save_settings

class SettingsTests(unittest.TestCase):
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(AppSettings(home_dwarf_ip="192.168.0.50", active_network="home"), path)
            loaded = load_settings(path)
            self.assertEqual(loaded.home_dwarf_ip, "192.168.0.50")
            self.assertEqual(loaded.active_network, "home")
