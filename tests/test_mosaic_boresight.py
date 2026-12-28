import tempfile
import unittest
from pathlib import Path

from comets.config.settings import AppSettings
from comets.services.mosaic_service import MosaicService


class MosaicBoresightTests(unittest.TestCase):
    def test_tile_pointing_uses_configured_boresight_offsets(self):
        settings = AppSettings(
            tele_boresight_offset_x=62,
            tele_boresight_offset_y=-13,
        )
        service = MosaicService(telescope=None, settings=settings)

        with tempfile.TemporaryDirectory() as folder:
            service.output_dir = Path(folder)
            tiles, _ = service.plan_tiles((0, 0, 640, 360), (360, 640, 3))

        self.assertTrue(tiles)
        for tile in tiles:
            _, center_x, center_y, _, _, pointing_x, pointing_y = tile
            self.assertAlmostEqual(pointing_x, center_x - 62)
            self.assertAlmostEqual(pointing_y, center_y + 13)


    def test_tile_spacing_uses_configured_overlap_percentage(self):
        import tempfile

        counts = {}
        for overlap in (20, 45):
            service = MosaicService(
                telescope=None,
                settings=AppSettings(mosaic_overlap_percent=overlap),
            )
            with tempfile.TemporaryDirectory() as folder:
                service.output_dir = Path(folder)
                tiles, _ = service.plan_tiles((0, 0, 200, 100), (360, 640, 3))
                counts[overlap] = len(tiles)

        self.assertGreater(counts[45], counts[20])

    def test_manifest_records_focus_position_for_each_tile(self):
        import json

        service = MosaicService(telescope=None)
        with tempfile.TemporaryDirectory() as folder:
            service.output_dir = Path(folder)
            service.grid_size = (1, 1)
            service.tiles = [(1, 0, 0, 10, 10, 0, 0)]

            service.record_captured_tile(
                Path(folder) / "tile_01.jpg",
                0,
                focus_position=307,
                focus_action="initial_full_autofocus",
            )

            manifest = json.loads(
                (Path(folder) / "mosaic_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
        self.assertEqual(manifest["tiles"][0]["focus_position"], 307)
        self.assertEqual(manifest["tiles"][0]["focus_action"], "initial_full_autofocus")


if __name__ == "__main__":
    unittest.main()
