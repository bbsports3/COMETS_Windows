# DWARF MINI COMETS for Windows

**COMETS** is a Windows desktop control and imaging application for the **DWARF Mini** smart telescope. It brings the Mini's wide-angle and telephoto camera feeds, telescope movement, target selection and tracking, dual-camera recording, and multi-frame mosaic capture/stitching into one touch-friendly desktop interface.

> **Project status:** COMETS is an actively developed, hardware-dependent application. It is intended for the DWARF Mini; it is not a generic ASCOM telescope controller and is not documented as compatible with DWARF 3, Dwarf II, or other models. Use the current `main` branch and read the setup notes before connecting hardware. Back up important captures and settings.

## What COMETS does

- **Live dual-camera view:** displays the Mini's wide view with a telephoto picture-in-picture preview.
- **Manual telescope movement:** use the on-screen directional joystick to move the telescope.
- **Target selection and tracking:** select an object in the wide image and let COMETS track it.
- **Auto Center:** automatically recenters the selected target using the telescope motors.
- **Video recording:** record the wide feed, telephoto feed, or both together.
- **Mosaic imaging:** select a sky/scene area, capture overlapping tiles, and stitch them into a panorama.
- **Camera setup:** adjust telephoto focus, filter, gain and exposure, and configure the telephoto-to-wide alignment.
- **Persistent preferences:** network, camera and imaging preferences are saved in the current Windows user's application settings.

## Interface overview

The left navigation contains five pages:

| Page | Purpose |
| --- | --- |
| **HOME** | Connect to or disconnect from the DWARF Mini and jump to the other pages. |
| **TRACK** | Live wide/telephoto viewing, telescope movement, target selection/tracking, Auto Center and recording. |
| **MOSAIC** | Plan a field, capture a tile sequence, and stitch the captured images into a panorama. |
| **CAMERA** | Telephoto focus and camera controls, camera alignment, and tracking/mosaic preferences. |
| **SETTINGS** | Configure the Mini's network addresses and preferred connection method. |

A connection/status strip at the bottom reports telescope connection state and available device information such as battery and camera settings.

## Before you start

### Hardware and network

- A **DWARF Mini** telescope and its power supply/battery.
- A Windows 10/11 PC connected to the same Wi-Fi network as the Mini, or connected directly to the Mini's Wi-Fi hotspot.
- The Mini must be powered on and reachable over its RTSP network service.
- Close the official DWARF app before using COMETS. If you used the DWARF app, connect to the Mini, enter Live View, disconnect fully, and close the app before launching COMETS. Do not leave the official app holding the camera/SDK connection.

COMETS currently uses these default network addresses:

| Connection | Default address | Meaning |
| --- | --- | --- |
| Home Wi-Fi (STA) | `192.168.1.181` | Mini connected to your normal Wi-Fi network. |
| Mini hotspot (AP) | `192.168.88.1` | PC connected directly to the Mini's Wi-Fi hotspot. |

Your Mini's addresses may differ. Change them on **SETTINGS** if needed. Automatic detection checks the Home Wi-Fi address first and then the Mini hotspot address. It checks the RTSP service on TCP port 554; a successful network test is not, by itself, proof that every camera or motor function is ready.

### Software

- 64-bit Windows.
- Python **3.13** (the working development environment has used Python 3.13.2).
- Node.js with npm (the working SDK bridge environment has used Node.js 26).
- Git, to clone the repository.
- A working internet connection for the initial dependency installation.

## Installation

These instructions install the application from source. They are intended for users comfortable running commands in Windows PowerShell.

### 1. Install prerequisites

Install Git for Windows, Python 3.13, and Node.js (including npm). During Python installation, enable the option to add Python to PATH if offered.

Open PowerShell and confirm the tools are available:

```powershell
git --version
py -3.13 --version
node --version
npm --version
```

### 2. Clone the repository

Choose a folder where you want COMETS installed:

```powershell
git clone https://github.com/bbsports3/COMETS_Windows.git
cd COMETS_Windows
```

If the repository is private, GitHub access must be granted to you before cloning. Making the repository public is a separate owner decision; the README does not change repository visibility.

### 3. Create the Python environment

Run these commands from the repository folder:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use the Python environment's executable directly or adjust your PowerShell execution policy according to your organization's Windows security guidance. Do not run unknown scripts as Administrator just to activate a virtual environment.

### 4. Install the DWARF SDK bridge dependencies

The telescope SDK bridge is a separate Node.js component:

```powershell
npm ci --prefix .\sdk_bridge
```

This installs the exact Node packages recorded in `sdk_bridge/package-lock.json`, including `@alikh/dwarflab-sdk` and `ws`.

### 5. Start COMETS

With the `.venv` environment active, run:

```powershell
python -c "from comets.app import run; raise SystemExit(run())"
```

The COMETS window should open. Keep the PowerShell window available while the application is running so you can see startup errors if a connection or dependency fails.

## First connection

1. Power on the DWARF Mini and wait for it to finish starting.
2. Connect the PC to the same home Wi-Fi network as the Mini, or connect the PC to the Mini hotspot.
3. Make sure the official DWARF app is fully disconnected and closed.
4. Start COMETS.
5. Open **SETTINGS** and confirm the network addresses and preferred connection mode.
6. Return to **HOME** and press **CONNECT TO DWARF MINI**.
7. Wait for the connection status to report that the Mini is connected.
8. Open **TRACK** and press **START LIVE** to display both camera feeds.

**Mosaic note:** opening the MOSAIC page checks the configured network and can connect the telescope SDK and start the camera feeds automatically. If the feeds are already running, COMETS reuses them.

**Camera note:** the CAMERA page starts the telephoto preview when the telescope is connected and the camera streams are not already running.

## Using the pages

### HOME

HOME is the launch and connection page.

- **CONNECT TO DWARF MINI** checks the configured network address and starts the DWARF SDK connection.
- While connecting, the button changes to **CONNECTING...**.
- When connected, the button changes to **DISCONNECT FROM DWARF MINI**.
- The page buttons open TRACK, MOSAIC, CAMERA, and SETTINGS.

Disconnecting stops live camera/tracking activity and disconnects the telescope SDK. Stop an active recording or mosaic before disconnecting.

### TRACK — live view, movement and tracking

TRACK is the main live observing page. The wide-angle camera is the primary view; the telephoto camera appears as a picture-in-picture inset.

**Live camera controls**

| Control | What it does |
| --- | --- |
| **START LIVE** | Opens the wide and telephoto camera streams. |
| **STOP CAMERA** | Stops the camera streams. |
| **1× / 2× / 4×** | Changes the digital magnification of the wide display. This changes the displayed image, not the telescope's optical zoom. |
| Drag the wide image | Pans the displayed image when using a magnified view. At 1×, the full image is shown. |

**Telescope movement**

The circular **TELESCOPE MOVEMENT** joystick sends directional movement commands while pressed. It supports eight directions: up, down, left, right, and the four diagonals. Release the joystick to stop the movement command. Movement controls are enabled when the camera is live and the telescope is connected.

**Target selection and tracking**

1. Start the live camera.
2. Tap the object in the wide image that you want to follow.
3. COMETS selects the target and starts the tracking process. The target selection is shown on the image/status display.
4. Use **SELECT TARGET** / **REMOVE TARGET** to select or clear the target.
5. Use **AUTO CENTER** to enable or disable motorized recentering of the tracked target. Auto Center requires a connected telescope. Manual joystick movement disables Auto Center so manual movement does not fight the correction.

If target-selection magnification is enabled in CAMERA, the first tap magnifies the selected region to 4× and the next tap confirms the target. Otherwise, a tap selects the target directly.

**Recording**

Recording is available while live video is running.

| Setting / button | What it does |
| --- | --- |
| **RECORD SOURCE: BOTH** | Records wide and telephoto video. |
| **RECORD SOURCE: WIDE** | Records only the wide camera. |
| **RECORD SOURCE: NARROW** | Records only the telephoto camera. |
| **RECORD** | Starts recording. The button changes to **STOP** while recording. |
| **STOP** | Stops and finalizes the recording file(s). |

Wait for the recording status to report that finalization is complete before closing COMETS or disconnecting the Mini. Recording files are saved by the recording service in the application's recording output location; check the status message for the resulting file path.

### MOSAIC — capture a larger field

MOSAIC captures a selected region as multiple overlapping images and combines the tiles into a panorama. It uses the wide camera for the live scene and shows the telephoto field-of-view overlay when available.

**Capture workflow**

1. Open **MOSAIC**. COMETS checks the Mini connection and starts the camera streams if required.
2. Press **NEW MOSAIC**.
3. Drag across the live wide image to draw a rectangle around the area to capture.
4. Review the displayed selection size, tile grid, tile count and coverage message. Adjust the selection if it is not suitable.
5. Press **ALIGN TILE 01**. COMETS moves the telescope to align the first tile with the selected scene.
6. When alignment is complete, press **CAPTURE**. COMETS captures the first tile and proceeds through the planned tile sequence, aligning and capturing each tile.
7. When capture is complete, press **STITCH MOSAIC**.
8. Wait for stitching to finish. COMETS opens a panorama preview when successful.

Captured tiles and a `mosaic_manifest.json` are saved in a timestamped folder under `Panoramas` in the working directory. The manifest records tile information used by the stitching workflow. Keep the entire capture folder together if you intend to stitch it later.

**MOSAIC controls**

| Control | What it does |
| --- | --- |
| **NEW MOSAIC** | Starts a new mosaic plan and enables drawing a selection on the live image. |
| Drag on the image | Defines the rectangular sky/scene area to capture. |
| **ALIGN TILE 01** | Starts alignment for the first planned tile. |
| **CAPTURE** | Captures the aligned tile and, during a sequence, advances through the remaining tiles. |
| **STITCH MOSAIC** | Stitches the captured tile folder into a panorama. If there is no just-completed capture, you can choose an existing tile folder. |
| **CANCEL** | Cancels the current planning/capture sequence. |
| **ZOOM IN / ZOOM OUT / FIT IMAGE** | Controls the stitched panorama preview. |
| **CLOSE** | Closes the panorama preview. |

If scene tracking is lost during tile alignment, COMETS stops the motors and reports an alignment failure. Do not capture that tile. Press **CANCEL**, start **NEW MOSAIC**, and draw the selection again.

For best results, use a stable mount and scene, avoid moving the telescope or changing the composition during a sequence, and choose a region with enough visual detail for alignment and stitching. Keep the original tiles even after a panorama has been created.

### CAMERA — focus, camera parameters and alignment

CAMERA is a scrollable setup page. Connect to the Mini before using device controls. The live telephoto preview helps you judge focus and camera changes.

**FOCUS**

| Control | What it does |
| --- | --- |
| Live telephoto preview | Shows the telephoto camera image for judging focus. |
| **Focus position** | Displays the focus position reported by the Mini when available. |
| **FAR −** | Tap for one focus step farther away; press and hold for continuous movement. |
| **NEAR +** | Tap for one focus step nearer; press and hold for continuous movement. |
| **AUTOFOCUS** | Runs the automatic focus routine. While it is running, the button changes to **CANCEL AUTOFOCUS**. |

Tap a focus button for a single step. Press and hold for continuous focus movement; release to stop. Wait for the reported position to update before judging a step.

**CAMERA PARAMETERS**

| Setting / control | What it does |
| --- | --- |
| **Telephoto filter: Astro** | Selects the Mini's Astro filter mode. |
| **Telephoto filter: Duo-Band** | Selects the Mini's Duo-Band filter mode. |
| **Gain (0–240)** | Sets telephoto sensor gain. Higher gain brightens the image but can also make noise more visible. |
| **Shutter speed (seconds)** | Sets the manual exposure/shutter duration in seconds. |
| **AUTO EXPOSURE** | Requests automatic exposure from the Mini. |
| **READ CURRENT MINI SETTINGS** | Reads the filter, gain and exposure currently reported by the telescope and updates the controls. |

**Important:** editing the controls does not apply the new filter, gain and manual shutter speed to the telescope immediately. Press **APPLY & REMEMBER SETTINGS** to save the preferences and send those camera settings to the Mini. The app then requests a readback. The separate **AUTO EXPOSURE** button enables automatic exposure. On connection, COMETS reads the Mini's current camera settings and leaves them unchanged; it does not silently send the saved gain/exposure values at startup.

**CAMERA CALIBRATION**

| Setting | What it does |
| --- | --- |
| **Telephoto boresight X (px)** | Horizontal offset of the telephoto field center relative to the wide-image center. Positive values move the overlay right. |
| **Telephoto boresight Y (px)** | Vertical offset of the telephoto field center relative to the wide-image center. Positive values move the overlay down. |

These are alignment offsets in image pixels, not motor movement commands. They affect where COMETS draws/uses the telephoto field-of-view relative to the wide image. Change them only when you have a reliable alignment reference.

**TRACKING preferences**

- **Enable target-selection magnification:** when enabled, the first tap on the wide image magnifies the chosen region to 4×; a second tap confirms the target. When disabled, one tap selects the target directly. This preference is saved immediately.

**MOSAIC SETTINGS**

- **Mosaic tile overlap (10–70%):** controls how much neighboring tiles overlap. The default is 45%, which is the recommended starting point. More overlap gives the stitcher more shared image detail, but increases the number of tiles needed to cover the same area. This preference is saved immediately.
- **Enable intelligent per-tile autofocus:** when enabled, COMETS establishes focus on the first tile (unless a recent valid focus can be reused), then checks focus on subsequent tiles and runs a full autofocus again when the check indicates that focus has changed. When disabled, the mosaic sequence captures using the current focus. This preference is saved immediately.

**APPLY & REMEMBER SETTINGS** saves the camera filter, gain, manual shutter speed, boresight offsets and the current tracking/mosaic preferences. It sends filter, gain and manual exposure commands to the Mini. Mosaic overlap and the checkboxes also save immediately when changed, so they do not depend on this button.

### SETTINGS — network configuration

SETTINGS controls how COMETS finds the Mini.

| Field / control | What it does |
| --- | --- |
| **Home Wi-Fi DWARF IP** | IP address of the Mini when it is connected to your normal Wi-Fi network (STA mode). |
| **DWARF hotspot IP** | IP address of the Mini when the PC is connected directly to the Mini hotspot (AP mode). |
| **Preferred connection: Automatic detection** | Checks the Home Wi-Fi address first, then the Mini hotspot address. |
| **Preferred connection: Home Wi-Fi (STA)** | Checks only the Home Wi-Fi address. |
| **Preferred connection: DWARF hotspot (AP)** | Checks only the hotspot address. |
| **SAVE SETTINGS** | Saves the entered network addresses and preferred mode. |
| **TEST CONNECTION** | Saves the current values and checks whether the Mini's RTSP service is reachable. |

The test checks TCP port 554 at the selected address. If the test fails, confirm that the PC is on the intended Wi-Fi network, the Mini is powered on, the IP address is correct, and the official DWARF app has released the connection.

## Where settings and captures are stored

- **Application settings:** `%APPDATA%\DwarfMiniCOMETS\settings.json` (typically `C:\Users\<you>\AppData\Roaming\DwarfMiniCOMETS\settings.json`). This file is created automatically and stores network, camera, alignment, tracking and mosaic preferences.
- **Mosaic captures:** timestamped folders under `Panoramas\` in the COMETS working directory, including tile images and `mosaic_manifest.json`.
- **Recordings:** the recording service reports the output path in the TRACK recording status. Keep both camera files when using BOTH.

Do not edit the settings JSON while COMETS is running. Close the application first and make a backup before manually changing it.

## Troubleshooting

| Symptom | Things to check |
| --- | --- |
| Mini not found | Confirm the PC's Wi-Fi connection, Mini power, both configured IP addresses, and the preferred connection mode. Use **TEST CONNECTION** in SETTINGS. |
| Connection works in the DWARF app but not COMETS | Fully disconnect and close the official DWARF app before starting COMETS. |
| TRACK says camera is not live | Connect to the Mini, then press **START LIVE**. Check the PowerShell output for RTSP errors. |
| Wide feed works but telephoto preview is blank | Confirm the Mini is disconnected from the official app, stop and restart the camera streams, and check the connection/SDK messages. |
| Camera controls are disabled | Connect to the DWARF Mini first. Camera commands require an active SDK connection. |
| Camera changes do not appear | Use **READ CURRENT MINI SETTINGS** to read the device. To apply changed filter/gain/manual shutter values, press **APPLY & REMEMBER SETTINGS**. |
| Mosaic alignment fails | Do not capture the failed tile. Cancel, create a new mosaic and redraw a selection with sufficient visual detail. |
| Stitching fails or the result looks incomplete | Keep the original tile folder and manifest. Confirm all tile files are present and use the complete capture folder when selecting a folder to stitch. |
| Application will not start | Activate `.venv`, reinstall Python requirements, run `npm ci --prefix .\sdk_bridge`, and inspect the PowerShell error output. |

## Development and tests

The application is structured into:
- `comets/ui/` — Qt pages and widgets.
- `comets/services/` — telescope, camera, tracking, recording, mosaic and stitching services.
- `comets/config/` — persistent application settings.
- `comets/core/` — shared models and interfaces.
- `sdk_bridge/` — Node.js DWARF SDK bridge.
- `tests/` — hardware-independent service and UI-support tests.

To run the test suite, install pytest into the active virtual environment if it is not already installed, then run:

```powershell
python -m pip install pytest
python -m pytest
```

Tests do not replace real DWARF Mini testing. Camera streams, SDK communication, motor movement, target tracking and mosaics should be verified with the actual telescope in a safe, stationary setup before relying on them outdoors.

## Screenshots

The following screenshots show the current Windows interface. Network addresses have been obscured before publication.

### HOME — connection and navigation

![COMETS Home page](docs/screenshots/home.webp)

### TRACK — live cameras, movement and recording

![COMETS Track page](docs/screenshots/track.webp)

### MOSAIC — selection grid and tile coverage

![COMETS Mosaic planning page](docs/screenshots/mosaic.webp)

This example shows a planned 10 × 11 grid (110 tiles) and a successful coverage check. The telephoto field-of-view is outlined in cyan.

### CAMERA — focus and camera parameters

![COMETS Camera focus and camera parameters](docs/screenshots/camera-focus.webp)

### CAMERA — calibration, tracking and mosaic preferences

![COMETS Camera calibration and preferences](docs/screenshots/camera-settings.webp)

### SETTINGS — network configuration

![COMETS network settings](docs/screenshots/settings.webp)

A separate screenshot of a completed stitched panorama will be added when one is available. Avoid publishing screenshots that expose Wi-Fi passwords, private network addresses, serial numbers or other personal information.

## Support and contributions

When reporting a problem, include:
- COMETS version/commit (or the branch you are using).
- Windows version, Python version and Node.js version.
- Which DWARF Mini network mode is in use (home Wi-Fi or hotspot).
- The page and exact action that produced the problem.
- The complete relevant error message from the PowerShell window.
- A screenshot with personal/network details hidden, where useful.

Do not include passwords, account tokens, private network credentials or unredacted personal information in an issue.

---

**COMETS is a community/development project for the DWARF Mini.** Always maintain a safe view of the telescope and its surroundings when using motorized movement, and stop movement if the telescope behaves unexpectedly.
