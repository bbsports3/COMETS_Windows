import cv2
import json
import socket
import time
from pathlib import Path

HOME_IP = "192.168.1.181"
HOTSPOT_IP = "192.168.88.1"
OUT_DIR = Path("Panorama_Test")
OUT_DIR.mkdir(exist_ok=True)

def can_reach(host, port=554, timeout=1.2):
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()

host = next((h for h in (HOME_IP, HOTSPOT_IP) if can_reach(h)), None)
if not host:
    raise SystemExit("Could not find the DWARF Mini at 192.168.1.181 or 192.168.88.1.")

url = f"rtsp://{host}/ch0/stream0"
print(f"Connecting to telephoto RTSP: {url}")

cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
if not cap.isOpened():
    raise SystemExit("Could not open the telephoto RTSP stream.")

# Let the stream settle, then save a fresh frame.
frame = None
for _ in range(40):
    ok, candidate = cap.read()
    if ok and candidate is not None:
        frame = candidate
    time.sleep(0.025)

cap.release()

if frame is None:
    raise SystemExit("Connected, but no telephoto frame was received.")

stamp = time.strftime("%Y%m%d_%H%M%S")
image_path = OUT_DIR / f"tele_rtsp_{stamp}.jpg"
ok = cv2.imwrite(str(image_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 98])
if not ok:
    raise SystemExit("OpenCV could not save the RTSP frame.")

h, w = frame.shape[:2]
info = {
    "host": host,
    "source": url,
    "width": w,
    "height": h,
    "saved_file": str(image_path.resolve()),
    "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")
}
(OUT_DIR / "rtsp_capture_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

print("\nRTSP frame saved:")
print(image_path.resolve())
print(f"Frame dimensions: {w} x {h}")
print("\nNext, run the Node.js still-photo test in the same folder.")
