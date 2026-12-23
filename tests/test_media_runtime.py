import os
import unittest
from unittest.mock import patch

from comets.app import configure_media_runtime


class MediaRuntimeTests(unittest.TestCase):
    def test_configures_low_latency_rtsp_and_limits_opencv_threads(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "comets.app.cv2.setNumThreads"
        ) as set_threads:
            configure_media_runtime()

            self.assertEqual(
                os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"],
                "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay|"
                "max_delay;500000|reorder_queue_size;0",
            )
            set_threads.assert_called_once_with(2)

    def test_preserves_explicit_rtsp_capture_options(self):
        custom = "rtsp_transport;udp"
        with patch.dict(
            os.environ,
            {"OPENCV_FFMPEG_CAPTURE_OPTIONS": custom},
        ), patch("comets.app.cv2.setNumThreads") as set_threads:
            configure_media_runtime()

            self.assertEqual(
                os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"], custom
            )
            set_threads.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
