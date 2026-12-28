import tempfile
import unittest
from pathlib import Path
from comets.config.settings import AppSettings, load_settings, save_settings

class SettingsTests(unittest.TestCase):
    def test_camera_preferences_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings(
                camera_filter="duo-band",
                camera_gain=63,
                camera_configured=True,
                tele_boresight_offset_x=62,
                tele_boresight_offset_y=-13,
                target_selection_magnification_enabled=True,
                mosaic_per_tile_autofocus_enabled=True,
                mosaic_overlap_percent=55,
            )
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertEqual(loaded.camera_filter, "duo-band")
            self.assertEqual(loaded.camera_gain, 63)
            self.assertTrue(loaded.camera_configured)
            self.assertEqual(loaded.tele_boresight_offset_x, 62)
            self.assertEqual(loaded.tele_boresight_offset_y, -13)
            self.assertTrue(loaded.target_selection_magnification_enabled)
            self.assertTrue(loaded.mosaic_per_tile_autofocus_enabled)
            self.assertEqual(loaded.mosaic_overlap_percent, 55)

    def test_mosaic_per_tile_autofocus_defaults_to_disabled(self):
        self.assertFalse(AppSettings().mosaic_per_tile_autofocus_enabled)

    def test_mosaic_overlap_defaults_to_recommended_45_percent(self):
        self.assertEqual(AppSettings().mosaic_overlap_percent, 45)

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(AppSettings(home_dwarf_ip="192.168.0.50", active_network="home"), path)
            loaded = load_settings(path)
            self.assertEqual(loaded.home_dwarf_ip, "192.168.0.50")
            self.assertEqual(loaded.active_network, "home")
