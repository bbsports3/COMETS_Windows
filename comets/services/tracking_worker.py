
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from comets.services.tracking_service import TrackingService


class TrackingWorker(QObject):
    result_ready = Signal(object)
    selection_finished = Signal(bool)
    stopped = Signal()

    def __init__(self, tracking: TrackingService):
        super().__init__()

        self.tracking = tracking
        self._lock = threading.Lock()
        self._latest_frame = None
        self._latest_display_image = None
        self._frame_number = 0
        self._processed_frame_number = -1
        self._timer = None
        self._stats_started = time.monotonic()
        self._stats_processed = 0
        self._stats_processing_seconds = 0.0

    def submit_frame(self, frame, display_image=None):
        """Called by the GUI thread; retain only the newest frame."""

        if frame is None:
            return

        with self._lock:
            # The caller supplies a newly allocated frame and never mutates it;
            # retain its reference rather than duplicating a full HD image.
            self._latest_frame = frame
            self._latest_display_image = display_image
            self._frame_number += 1

    @Slot()
    def start(self):
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._process_latest_frame)
        self._timer.start()

    @Slot()
    def _process_latest_frame(self):
        with self._lock:
            if self._latest_frame is None:
                return

            if self._frame_number == self._processed_frame_number:
                return

            frame = self._latest_frame
            display_image = self._latest_display_image
            frame_number = self._frame_number

        self._processed_frame_number = frame_number

        started = time.monotonic()
        result = self.tracking.process_frame(frame)
        result.display_image = display_image
        self._stats_processed += 1
        self._stats_processing_seconds += time.monotonic() - started
        elapsed = time.monotonic() - self._stats_started
        if elapsed >= 5.0:
            avg_ms = 1000.0 * self._stats_processing_seconds / max(1, self._stats_processed)
            print(f"TRACKING PIPELINE | processed_fps={self._stats_processed / elapsed:.1f} | avg_process_ms={avg_ms:.1f}")
            self._stats_started = time.monotonic()
            self._stats_processed = 0
            self._stats_processing_seconds = 0.0
        self.result_ready.emit(result)

    @Slot(int, int)
    def select_target(self, x, y):
        with self._lock:
            frame = self._latest_frame
            display_image = self._latest_display_image

        if frame is None:
            self.selection_finished.emit(False)
            return

        # Ensure the tracking service has the newest available frame.
        self.tracking.process_frame(frame)

        selected = self.tracking.start_tracking(x, y)

        self.selection_finished.emit(selected)
        self.tracking.result.display_image = display_image
        self.result_ready.emit(self.tracking.result)

    @Slot()
    def stop_tracking(self):
        self.tracking.stop_tracking()
        self.result_ready.emit(self.tracking.result)
        self.stopped.emit()
