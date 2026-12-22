# DWARF MINI COMETS — Windows Architecture Starter

Version 0.1 — architecture scaffold only.

This is the beginning of a structured Windows desktop application. It is deliberately an offline/demo shell: it does not connect to the telescope, stream cameras, move motors, track targets, record video, or capture mosaics.

## Technology
- Python 3.13
- PySide6 / Qt for the Windows interface
- OpenCV and NumPy when camera/tracking/mosaic engines are integrated
- Existing Node.js DWARF SDK bridge retained initially where required

## Run
```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python .\main.py
```

## Architecture
- `ui/`: windows, pages and controls only
- `services/`: telescope, camera, tracking, mosaic and recording boundaries
- `core/`: shared states and interfaces
- `config/`: user settings stored outside the source tree
- `tests/`: hardware-independent tests

## Integration plan
1. Inventory the exact latest working tracker and matching Node.js bridge.
2. Wrap the current SDK/network connection in `TelescopeService`.
3. Integrate camera streams in `CameraService`.
4. Connect the existing tracking engine to `TrackingService`.
5. Connect mosaic planning, capture, stitching and crop review to `MosaicService`.
6. Integrate recording, diagnostics and packaging.
7. Test with simulators before enabling hardware.

**Important:** buttons that would control the telescope are disabled or demo-only. This is not a telescope-ready release. Do not mix files from different COMETS builds.


## v0.2 project-specific notes

This starter has now been reviewed against the supplied DWARF Mini source backup.
See `docs/CURRENT_SOURCE_MAP.md` and `docs/MIGRATION_SEQUENCE.md`.

**Important:** this remains an offline UI/architecture starter. It does not yet control the telescope. The next implementation work is to connect the existing Node SDK bridge and camera streams without changing the proven tracking or panorama algorithms.
