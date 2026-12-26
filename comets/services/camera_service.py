from __future__ import annotations

import time

import cv2
from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QImage


class _StreamWorker(QThread):
    frame_ready = Signal(QImage)
    status_changed = Signal(str)

    def __init__(self, url: str, camera_name: str, parent=None):
        super().__init__(parent)
        self.url = url
        self.camera_name = camera_name
        self._stop_requested = False
        # The wide feed is rate-limited to keep tracking/UI work bounded.
        # Telephoto already arrives at only about 6 FPS; applying another
        # 6 FPS limiter drops alternating frames due to timing jitter.
        self._frame_interval = 1.0 / 12 if camera_name == "wide" else 0.0
        self._last_frame_emit = 0.0
        self._stats_started = time.monotonic()
        self._decoded_frames = 0
        self._emitted_frames = 0

    def stop(self):
        self._stop_requested = True

    def _should_emit_frame(self, now=None):
        now = time.monotonic() if now is None else now
        if self._frame_interval > 0 and now - self._last_frame_emit < self._frame_interval:
            return False
        self._last_frame_emit = now
        return True

    def run(self):
        retry_delay = 1.0
        camera_label = self.camera_name.capitalize()

        while not self._stop_requested:
            capture = None
            opened = False
            stream_error = None

            self.status_changed.emit(
                f"Connecting to {self.camera_name} camera..."
            )

            try:
                # Bound FFmpeg connection/read waits so shutdown can interrupt
                # unavailable or stalled RTSP streams promptly.
                capture = cv2.VideoCapture(
                    self.url,
                    cv2.CAP_FFMPEG,
                    [
                        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 3000,
                        cv2.CAP_PROP_READ_TIMEOUT_MSEC, 1000,
                    ],
                )
                opened = capture.isOpened()

                if not opened:
                    self.status_changed.emit(
                        f"{camera_label} camera unavailable. Retrying..."
                    )
                else:
                    self.status_changed.emit(
                        f"{camera_label} camera live"
                    )

                    while not self._stop_requested:
                        ok, frame = capture.read()

                        if not ok or frame is None:
                            break

                        self._decoded_frames += 1
                        if not self._should_emit_frame():
                            continue

                        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        height, width, channels = rgb.shape

                        image = QImage(
                            rgb.data,
                            width,
                            height,
                            channels * width,
                            QImage.Format.Format_RGB888,
                        ).copy()

                        self.frame_ready.emit(image)
                        self._emitted_frames += 1
                        elapsed = time.monotonic() - self._stats_started
                        if elapsed >= 5.0:
                            print(
                                f"{camera_label.upper()} STREAM | "
                                f"decoded_fps={self._decoded_frames / elapsed:.1f} "
                                f"| emitted_fps={self._emitted_frames / elapsed:.1f}"
                            )
                            self._stats_started = time.monotonic()
                            self._decoded_frames = 0
                            self._emitted_frames = 0

            except Exception as exc:
                stream_error = exc

            finally:
                if capture is not None:
                    try:
                        capture.release()
                    except Exception as exc:
                        print(
                            f"{camera_label} CAMERA RELEASE ERROR: "
                            f"{type(exc).__name__}: {exc}"
                        )

            if self._stop_requested:
                break

            if stream_error is not None:
                self.status_changed.emit(
                    f"{camera_label} camera error "
                    f"({type(stream_error).__name__}: {stream_error}). "
                    "Reconnecting..."
                )
            elif opened:
                self.status_changed.emit(
                    f"{camera_label} stream interrupted. Reconnecting..."
                )

            self._wait_before_retry(retry_delay)

        self.status_changed.emit(
            f"{camera_label} camera stopped"
        )

    def _wait_before_retry(self, seconds: float):
        deadline = time.monotonic() + seconds

        while not self._stop_requested and time.monotonic() < deadline:
            time.sleep(0.1)


class CameraService(QObject):
    # Existing wide-camera signal retained for compatibility.
    frame_ready = Signal(QImage)

    # New independent telephoto signal.
    tele_frame_ready = Signal(QImage)

    status_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wide_worker: _StreamWorker | None = None
        self._tele_worker: _StreamWorker | None = None

    def start(self, wide_url: str, tele_url: str | None = None) -> bool:
        if (
            self._wide_worker is not None
            and self._wide_worker.isRunning()
        ):
            return False

        if not wide_url:
            self.status_changed.emit("No wide camera URL supplied")
            return False

        self._wide_worker = _StreamWorker(
            wide_url,
            "wide",
            self,
        )
        self._wide_worker.frame_ready.connect(self.frame_ready)
        self._wide_worker.status_changed.connect(self.status_changed)
        self._wide_worker.start()

        if tele_url:
            self._tele_worker = _StreamWorker(
                tele_url,
                "telephoto",
                self,
            )
            self._tele_worker.frame_ready.connect(self.tele_frame_ready)
            self._tele_worker.status_changed.connect(self.status_changed)
            self._tele_worker.start()

        return True

    def request_stop(self) -> None:
        """Ask both stream workers to exit without blocking the GUI thread."""
        for worker in (self._wide_worker, self._tele_worker):
            if worker is not None and worker.isRunning():
                worker.stop()

    def is_stopped(self) -> bool:
        """Return whether both workers have exited, releasing stopped refs."""
        if (
            self._wide_worker is not None
            and not self._wide_worker.isRunning()
        ):
            self._wide_worker = None

        if (
            self._tele_worker is not None
            and not self._tele_worker.isRunning()
        ):
            self._tele_worker = None

        return self._wide_worker is None and self._tele_worker is None

    def stop(self) -> bool:
        # Preserve the blocking service API for existing callers and tests.
        self.request_stop()

        workers = (
            ("wide", self._wide_worker),
            ("telephoto", self._tele_worker),
        )

        still_running = []
        for name, worker in workers:
            if worker is None:
                continue

            if worker.isRunning() and not worker.wait(7000):
                still_running.append((name, worker))

        self._wide_worker = next(
            (worker for name, worker in still_running if name == "wide"),
            None,
        )
        self._tele_worker = next(
            (worker for name, worker in still_running if name == "telephoto"),
            None,
        )

        if still_running:
            names = ", ".join(name for name, _worker in still_running)
            self.status_changed.emit(
                f"Camera shutdown timed out; still waiting for {names} stream"
            )
            return False

        self.status_changed.emit("Camera stopped")
        return True
