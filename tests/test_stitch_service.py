import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from comets.services.stitch_service import StitchService


class StitchServiceTests(unittest.TestCase):

    def test_stitches_serpentine_2x2_capture(self):
        rng = np.random.default_rng(42)

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            # Create one textured scene, then extract four overlapping tiles.
            scene = rng.integers(
                20, 230, size=(600, 800, 3), dtype=np.uint8
            )

            for i in range(100):
                center = (
                    int(rng.integers(10, 790)),
                    int(rng.integers(10, 590)),
                )
                cv2.circle(
                    scene, center, int(rng.integers(3, 18)),
                    (int(rng.integers(20, 255)),
                     int(rng.integers(20, 255)),
                     int(rng.integers(20, 255))),
                    -1,
                )

            # Capture order is serpentine:
            # 01 top-left, 02 top-right, 03 bottom-right, 04 bottom-left.
            tile_specs = [
                (1, 0, 0, "tile_1001.jpg"),
                (2, 0, 250, "tile_1002.jpg"),
                (3, 200, 250, "tile_1003.jpg"),
                (4, 200, 0, "tile_1004.jpg"),
            ]

            records = []

            for number, y, x, filename in tile_specs:
                tile = scene[y:y + 400, x:x + 500]
                self.assertTrue(
                    cv2.imwrite(
                        str(folder / filename),
                        tile,
                        [cv2.IMWRITE_JPEG_QUALITY, 98],
                    )
                )
                records.append({
                    "number": number,
                    "row": (number - 1) // 2,
                    "column": (number - 1) % 2,
                    "filename": filename,
                })

            manifest = {
                "version": 1,
                "columns": 2,
                "rows": 2,
                "total_tiles": 4,
                "complete": True,
                "tiles": records,
            }

            (folder / "mosaic_manifest.json").write_text(
                json.dumps(manifest, indent=2),
                encoding="utf-8",
            )

            service = StitchService()
            success, message, output_path = service.stitch_folder(folder)

            self.assertTrue(success, message)
            self.assertIsNotNone(output_path)
            self.assertTrue(Path(output_path).is_file())
            self.assertTrue((folder / "panorama_stitched.jpg").is_file())

            # All four original captured tiles must remain.
            for _, _, _, filename in tile_specs:
                self.assertTrue((folder / filename).is_file())

            cropped = cv2.imread(str(output_path))
            uncropped = cv2.imread(str(folder / "panorama_stitched.jpg"))

            self.assertIsNotNone(cropped)
            self.assertIsNotNone(uncropped)
            self.assertGreater(cropped.shape[1], 500)
            self.assertGreater(cropped.shape[0], 400)


    def test_stitches_partial_capture_when_one_tile_is_missing(self):
        rng = np.random.default_rng(43)

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            scene = rng.integers(
                20, 230, size=(600, 800, 3), dtype=np.uint8
            )

            for i in range(100):
                center = (
                    int(rng.integers(10, 790)),
                    int(rng.integers(10, 590)),
                )
                cv2.circle(
                    scene, center, int(rng.integers(3, 18)),
                    (int(rng.integers(20, 255)),
                     int(rng.integers(20, 255)),
                     int(rng.integers(20, 255))),
                    -1,
                )

            tile_specs = [
                (1, 0, 0, "tile_2001.jpg"),
                (2, 0, 250, "tile_2002.jpg"),
                (3, 200, 250, "tile_2003.jpg"),
            ]

            records = []
            for number, y, x, filename in tile_specs:
                tile = scene[y:y + 400, x:x + 500]
                self.assertTrue(cv2.imwrite(str(folder / filename), tile))
                records.append({
                    "number": number,
                    "row": (number - 1) // 2,
                    "column": (number - 1) % 2,
                    "filename": filename,
                })

            manifest = {
                "version": 1,
                "columns": 2,
                "rows": 2,
                "total_tiles": 4,
                "complete": False,
                "tiles": records,
            }
            (folder / "mosaic_manifest.json").write_text(
                json.dumps(manifest, indent=2),
                encoding="utf-8",
            )

            success, message, output_path = StitchService().stitch_folder(folder)

            self.assertTrue(success, message)
            self.assertIn("Partial", message)
            self.assertIn("3/4", message)
            self.assertTrue(Path(output_path).is_file())
            self.assertTrue((folder / "panorama_stitched.jpg").is_file())

            for _, _, _, filename in tile_specs:
                self.assertTrue((folder / filename).is_file())


    def test_rejects_folder_without_manifest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            success, message, output = StitchService().stitch_folder(temp_dir)

            self.assertFalse(success)
            self.assertIn("mosaic_manifest.json", message)
            self.assertIsNone(output)

    def test_rejects_capture_with_only_one_readable_tile(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            image = np.full((400, 500, 3), 100, dtype=np.uint8)
            self.assertTrue(cv2.imwrite(str(folder / "tile.jpg"), image))

            manifest = {
                "columns": 2,
                "rows": 1,
                "total_tiles": 2,
                "tiles": [
                    {"number": 1, "filename": "tile.jpg"},
                    {"number": 2, "filename": "missing.jpg"},
                ],
            }
            (folder / "mosaic_manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            success, message, output = StitchService().stitch_folder(folder)

            self.assertFalse(success)
            self.assertIn("two readable", message)
            self.assertIsNone(output)

    def test_rejects_tiles_without_reliable_overlap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            rng = np.random.default_rng(99)

            records = []
            for number in (1, 2):
                image = rng.integers(
                    0, 256, (400, 500, 3), dtype=np.uint8
                )
                filename = f"unrelated_{number}.jpg"
                self.assertTrue(
                    cv2.imwrite(str(folder / filename), image)
                )
                records.append({
                    "number": number,
                    "filename": filename,
                })

            manifest = {
                "columns": 2,
                "rows": 1,
                "total_tiles": 2,
                "tiles": records,
            }
            (folder / "mosaic_manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            success, message, output = StitchService().stitch_folder(folder)

            self.assertFalse(success)
            self.assertIn("overlapping tile pairs", message)
            self.assertIsNone(output)
            self.assertTrue((folder / "unrelated_1.jpg").is_file())
            self.assertTrue((folder / "unrelated_2.jpg").is_file())


if __name__ == "__main__":
    unittest.main()
