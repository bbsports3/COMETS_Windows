DWARF MINI COMETS - WIDE CAMERA UPDATE

Copy the included files into your existing COMETS_Windows folder,
preserving the directory structure and replacing the matching files.

Files:
- comets/services/camera_service.py
- comets/ui/pages/tracking_page.py
- comets/ui/main_window.py
- requirements.txt

Then, from the COMETS_Windows folder with .venv activated, run:

    python -m pip install -r requirements.txt
    python -m py_compile .\comets\services\camera_service.py .\comets\ui\pages\tracking_page.py .\comets\ui\main_window.py
    python main.py

Open TRACK and press START LIVE. The app checks the configured Mini IP,
then opens the wide RTSP stream. STOP CAMERA ends the stream.

This update does not send motor commands or integrate the tracking engine.
