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


if __name__ == "__main__":
    unittest.main()
