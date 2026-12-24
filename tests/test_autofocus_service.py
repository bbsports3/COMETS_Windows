import unittest

import numpy as np
from PySide6.QtGui import QImage

from comets.services.autofocus_service import focus_sharpness


class AutofocusMetricTests(unittest.TestCase):
    @staticmethod
    def _image(array):
        height, width = array.shape
        image = QImage(
            array.data,
            width,
            height,
            width,
            QImage.Format.Format_Grayscale8,
        )
        return image.copy()

    def test_flat_image_has_no_focus_detail(self):
        image = self._image(np.zeros((120, 160), dtype=np.uint8))
        self.assertEqual(focus_sharpness(image), 0.0)

    def test_detailed_image_has_positive_sharpness(self):
        pattern = np.indices((120, 160)).sum(axis=0) % 2
        image = self._image((pattern * 255).astype(np.uint8))
        self.assertGreater(focus_sharpness(image), 1.0)

    def test_null_image_is_rejected(self):
        self.assertEqual(focus_sharpness(QImage()), 0.0)


if __name__ == "__main__":
    unittest.main()
