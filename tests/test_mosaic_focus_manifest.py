import json
import tempfile
import unittest
from pathlib import Path

from comets.services.mosaic_service import MosaicService


class MosaicFocusManifestTests(unittest.TestCase):
    def test_records_per_tile_focus_check_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            service = MosaicService(object(), settings=object())
            service.output_dir = Path(folder)
            service.grid_size = (1, 1)
            service.tiles = [(1, 100.0, 100.0, 50.0, 50.0, 100.0, 100.0)]

            diagnostics = {
                "starting_focus_position": 287,
                "current_sharpness": 100.0,
                "near_sharpness": 125.0,
                "far_sharpness": 94.0,
                "decision": "run_full_autofocus",
                "reason": "NEAR improved while FAR became less sharp.",
            }

            service.record_captured_tile(
                "tile_01.jpg",
                0,
                focus_position=287,
                focus_action="quick_check_triggered_full_autofocus",
                focus_diagnostics=diagnostics,
            )

            manifest = json.loads(
                (Path(folder) / "mosaic_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            tile = manifest["tiles"][0]

            self.assertEqual(tile["focus_position"], 287)
            self.assertEqual(
                tile["focus_action"],
                "quick_check_triggered_full_autofocus",
            )
            self.assertEqual(tile["focus_check"], diagnostics)

    def test_manifest_keeps_empty_diagnostics_for_older_callers(self):
        with tempfile.TemporaryDirectory() as folder:
            service = MosaicService(object(), settings=object())
            service.output_dir = Path(folder)
            service.grid_size = (1, 1)
            service.tiles = [(1, 100.0, 100.0, 50.0, 50.0, 100.0, 100.0)]

            service.record_captured_tile("tile_01.jpg", 0)

            manifest = json.loads(
                (Path(folder) / "mosaic_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(manifest["tiles"][0]["focus_check"], {})


if __name__ == "__main__":
    unittest.main()
