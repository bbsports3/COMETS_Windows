from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal


class RecordingService(QObject):
    """Record untouched DWARF RTSP streams in independent FFmpeg processes.

    FFmpeg reads directly from the camera RTSP endpoints. It never consumes
    frames from CameraService, the tracking worker, or the Qt display path.
    """

    state_changed = Signal(str)
    error_occurred = Signal(str)
    log_message = Signal(str)

    SOURCES = ("WIDE", "NARROW", "BOTH")

    def __init__(self, ffmpeg_path: str | None = None,
                 recordings_dir: str | Path | None = None, parent=None):
        super().__init__(parent)
        self.ffmpeg_path = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"
        self.recordings_dir = Path(recordings_dir) if recordings_dir else (
            Path(__file__).resolve().parents[2] / "Recordings"
        )
        self._lock = threading.Lock()
        self._state = "IDLE"
        self._started_at = None
        self._worker = None
        self._stop_event = threading.Event()
        self._processes = []
        self._files = []
        self._last_error = None

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_busy(self) -> bool:
        return self.state in ("STARTING", "RECORDING", "STOPPING")

    @property
    def is_recording(self) -> bool:
        return self.state == "RECORDING"

    @property
    def started_at(self):
        with self._lock:
            return self._started_at

    @property
    def output_files(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._files)

    @property
    def last_error(self):
        with self._lock:
            return self._last_error

    def build_commands(self, source: str, wide_url: str, narrow_url: str,
                       timestamp: str | None = None):
        source = source.upper()
        if source not in self.SOURCES:
            raise ValueError("Recording source must be WIDE, NARROW, or BOTH.")
        selected = []
        if source in ("WIDE", "BOTH"):
            if not wide_url:
                raise ValueError("Wide-camera RTSP URL is unavailable.")
            selected.append(("WIDE", wide_url))
        if source in ("NARROW", "BOTH"):
            if not narrow_url:
                raise ValueError("Telephoto-camera RTSP URL is unavailable.")
            selected.append(("NARROW", narrow_url))

        if self.ffmpeg_path == "ffmpeg" and not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg was not found on PATH.")

        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        timestamp = timestamp or datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        jobs = []
        for label, url in selected:
            output = self.recordings_dir / f"{timestamp}_{label}.mp4"
            command = [
                self.ffmpeg_path,
                "-hide_banner", "-loglevel", "warning", "-y",
                "-rtsp_transport", "tcp",
                "-i", url,
                "-map", "0:v:0",
                "-c:v", "copy",
                "-an",
                "-movflags", "+faststart",
                str(output),
            ]
            jobs.append((command, str(output)))
        return jobs

    def start(self, source: str = "BOTH", wide_url: str = "",
              narrow_url: str = "") -> bool:
        with self._lock:
            if self._state != "IDLE":
                return False
            self._state = "STARTING"
            self._started_at = None
            self._last_error = None
            self._files = []
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._run_recording,
                args=(source, wide_url, narrow_url),
                name="COMETS-FFmpeg-Recording",
                daemon=True,
            )
            worker = self._worker
        self.state_changed.emit("STARTING")
        worker.start()
        return True

    def stop(self) -> bool:
        with self._lock:
            if self._state == "IDLE":
                return False
            if self._state != "STOPPING":
                self._state = "STOPPING"
                self._stop_event.set()
        self.state_changed.emit("STOPPING")
        return True

    def wait(self, timeout: float | None = None) -> bool:
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout)
        return not self.is_busy

    def _set_state(self, state: str, started_at=None, error=None):
        with self._lock:
            self._state = state
            if started_at is not None:
                self._started_at = started_at
            if error is not None:
                self._last_error = error
        self.state_changed.emit(state)

    def _finish_process(self, process, send_quit=True):
        if process.poll() is not None:
            return
        try:
            if send_quit and process.stdin:
                process.stdin.write(b"q\n")
                process.stdin.flush()
            process.wait(timeout=15)
        except Exception:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                process.kill()
                try:
                    process.wait(timeout=2)
                except Exception:
                    pass

    def _run_recording(self, source, wide_url, narrow_url):
        launched = []
        outputs = []
        try:
            jobs = self.build_commands(source, wide_url, narrow_url)
            self.log_message.emit(f"Starting independent FFmpeg recording: {source.upper()}")
            for command, output in jobs:
                self.log_message.emit("FFmpeg command: " + subprocess.list2cmdline(command))
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=None,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                launched.append(process)
                outputs.append(output)

            # Check startup away from the GUI and launch both inputs before
            # checking either, minimizing the start-time difference.
            time.sleep(0.8)
            failed = [process for process in launched if process.poll() is not None]
            if failed:
                codes = [process.returncode for process in failed]
                raise RuntimeError(
                    f"FFmpeg exited during startup (code(s) {codes}). "
                    "Check the COMETS console output."
                )

            with self._lock:
                self._processes = launched
                self._files = outputs
                self._started_at = time.monotonic()
                stopping = self._stop_event.is_set()
                if not stopping:
                    self._state = "RECORDING"
            if not stopping:
                self.state_changed.emit("RECORDING")
                self.log_message.emit("Recording started: " + ", ".join(outputs))

            while not self._stop_event.wait(0.2):
                failed = [process for process in launched if process.poll() is not None]
                if failed:
                    codes = [process.returncode for process in failed]
                    raise RuntimeError(
                        f"FFmpeg recording process exited unexpectedly "
                        f"(code(s) {codes})."
                    )

        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            self.error_occurred.emit(str(exc))
            self.log_message.emit("Recording error: " + str(exc))
        finally:
            if launched:
                self.log_message.emit("Stopping recording and finalizing MP4 file(s)...")
                for process in launched:
                    if process.poll() is None and process.stdin:
                        try:
                            process.stdin.write(b"q\n")
                            process.stdin.flush()
                        except (BrokenPipeError, OSError):
                            pass
                for process in launched:
                    self._finish_process(process, send_quit=False)

            for output in outputs:
                if os.path.exists(output):
                    self.log_message.emit(
                        f"Saved recording: {output} "
                        f"({os.path.getsize(output) / (1024 * 1024):.1f} MB)"
                    )
                else:
                    self.log_message.emit("WARNING: recording output not found: " + output)

            with self._lock:
                self._processes = []
                self._started_at = None
                self._worker = None
                error = self._last_error
                self._state = "IDLE"
            self.state_changed.emit("IDLE")
            if error is None:
                self.log_message.emit("Recording stopped and finalized.")
