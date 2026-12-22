# COMETS v0.2 — Migration Sequence

## Stage 1 — Windows shell and settings
- Launch a native-feeling PySide6 application.
- Navigation: Capture, Optical Alignment, Mosaic, Enhancement, Tracking, System.
- Persist Home Wi-Fi IP and AP-mode IP in the user's application settings.
- Provide normal and Troubleshooting presentation modes.
- Ensure every essential action has an on-screen control.

## Stage 2 — Device connection lifecycle
- Start the Node bridge as a managed child process.
- Show startup, connected, disconnected, and error states.
- Stop motors and shut down the bridge safely when the application exits.
- Surface bridge output in Troubleshooting mode and a log file.
- Keep the existing DWARF SDK implementation initially.

## Stage 3 — Camera display
- Open the existing wide and tele RTSP streams.
- Display wide view first, with optional telephoto PiP.
- Handle stream failure and reconnection without freezing the UI.
- Keep camera workers separate from the UI thread.

## Stage 4 — Tracking and motor control
- Migrate target selection and the proven tracking/auto-centering logic.
- Add on-screen directional controls, stop, zoom, follow, and tracker controls.
- Preserve existing motor command values and watchdog behavior.
- Validate against the existing Python application before retiring any old path.

## Stage 5 — Recording
- Integrate FFmpeg process lifecycle and recording status.
- Preserve BOTH / WIDE / NARROW selection and existing output behavior.
- Make FFmpeg missing/error states visible and actionable.

## Stage 6 — Mosaic
- Migrate selection, grid generation, tile alignment, final settling, capture, stitching, recovery, and crop review.
- Preserve original tile files and current successful stitch behavior.
- Add clear progress, remaining tile count, and completion/failure status.

## Stage 7 — Finish Windows before Android
- Complete normal-mode workflows and troubleshooting diagnostics.
- Test with the actual DWARF Mini.
- Only after Windows is complete, define the Android implementation against the same user-facing behavior and service contracts.
