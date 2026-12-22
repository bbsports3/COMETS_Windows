# COMETS v0.2 — Current Source Map

This document maps the existing DWARF Mini software supplied for the COMETS Windows migration.
It is a planning reference, not a claim that the telescope is connected or hardware-tested.

## Existing source files

| Existing file | Current responsibility | Migration treatment |
|---|---|---|
| `tracker_integrated.py` | Main OpenCV application; wide/tele streams; target selection and tracking; auto-centering; recording; panorama workflow and review | Preserve algorithms and behavior. Move behind application services in small, testable steps. |
| `motor_control_diagonal_integrated.js` | DWARF SDK connection; motor commands/watchdog; battery forwarding; filter switching; autofocus; panorama still capture | Keep as the initial hardware bridge. Add controlled start/stop and status reporting from the Windows app. |
| `panorama_capture_worker.mjs` | Native telephoto still capture worker | Retain only if the current main bridge does not already provide the required capture path; verify before consolidating. |
| `panorama_seam_compensation.py` | Panorama seam/exposure support | Preserve and call from the mosaic pipeline where currently used. |
| `capture_tele_rtsp_test.py` | Telephoto stream test utility | Keep as a diagnostic/test tool, not a normal user workflow. |
| `capture_tele_still_test.mjs` | Native still-capture test utility | Keep as a diagnostic/test tool. |
| `tracker_integrated_9x15Works_BetterStitchingSeams.py` | Historical tracker/stitching reference | Reference only; do not replace the current baseline with this older file. |

## Existing dependencies observed

- Python 3.13 environment supplied with the project
- PySide6 for the new Windows UI shell
- OpenCV and NumPy for image processing
- Node.js and `@alikh/dwarflab-sdk` for device communication
- `ws` for the SDK WebSocket dependency
- FFmpeg for video recording

The existing `.venv` and `node_modules` folders are development environments/dependencies, not source code to embed in the new application. They can be recreated from manifests once the exact dependency versions and runtime requirements are confirmed.

## Important preservation rules

1. Treat the supplied `tracker_integrated.py` as the current baseline.
2. Do not replace known-good motor behavior with a new implementation merely for architectural neatness.
3. Keep the Node SDK bridge until the Windows app has an equivalent tested device-control path.
4. Preserve the existing panorama capture, final-settle alignment, stitcher, partial recovery, crop review, and seam compensation behavior.
5. Do not change camera URLs, IP defaults, motor strength, watchdog, or boresight calibration without a specific reason and a test plan.
6. Keep terminal diagnostics available in Troubleshooting mode and in a diagnostic log.
7. The Windows app must be fully operable with on-screen controls; keyboard shortcuts may remain as optional conveniences.

## Not yet implemented

The starter is still an offline Windows UI scaffold. It does not yet connect to the DWARF Mini, start the Node bridge, display live camera streams, or execute tracking/mosaic operations.
