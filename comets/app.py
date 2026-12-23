import os
import sys

import cv2
from PySide6.QtWidgets import QApplication

from comets.config.settings import load_settings
from comets.services.service_manager import ServiceManager
from comets.ui.main_window import MainWindow


def configure_media_runtime() -> None:
    """Apply the proven low-latency OpenCV/RTSP settings before streams open.

    Keep OpenCV's internal worker pool bounded so camera decoding, tracking,
    and the GUI do not oversubscribe the CPU. FFmpeg recording is separate:
    it reads the original RTSP URLs and does not use OpenCV frames.
    """
    os.environ.setdefault(
        "OPENCV_FFMPEG_CAPTURE_OPTIONS",
        "rtsp_transport;tcp|"
        "fflags;nobuffer|"
        "flags;low_delay|"
        "max_delay;500000|"
        "reorder_queue_size;0",
    )
    cv2.setNumThreads(2)


def run() -> int:
    configure_media_runtime()
    app = QApplication(sys.argv)
    app.setApplicationName("DWARF MINI COMETS")
    settings = load_settings()
    window = MainWindow(settings, ServiceManager(settings))
    window.show()
    return app.exec()
