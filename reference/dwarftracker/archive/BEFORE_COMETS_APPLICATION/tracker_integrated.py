import cv2
import numpy as np
import time
import threading
import os
import math
import ctypes
import socket
import json
import subprocess
import shutil
from collections import deque
from datetime import datetime

# Known DWARF Mini network addresses. Set DWARF_IP in the environment to
# prefer a specific address; otherwise the tracker probes home, then hotspot.
HOME_DWARF_IP = "192.168.1.181"
HOTSPOT_DWARF_IP = "192.168.88.1"
DWARF_IP = None
RTSP_URL = None
TELE_RTSP_URL = None

BOX_SIZE = 50
AUTO_BOX_SEARCH_SIZE = 180
AUTO_BOX_MIN_AREA = 18
AUTO_BOX_MAX_SIZE = 150
AUTO_BOX_PADDING = 0.18

RECOVERY_TIMEOUT = 3.0
RECOVERY_SEARCH_SCALE = 5.0
RECOVERY_MIN_SEARCH = 250
RECOVERY_MATCH_THRESHOLD = 0.72
APPEARANCE_MATCH_THRESHOLD = 0.38
APPEARANCE_FAILURE_FRAMES = 4

H_FOV = 42.65
V_FOV = 24.45
TELE_H_FOV = 2.14
TELE_V_FOV = 1.20

# Initial telephoto-to-wide boresight correction, estimated from the
# outdoor reference screenshot. Positive X = right; negative Y = up.
# These are wide-image pixels at 1x zoom.
TELE_BORESIGHT_OFFSET_X = 45
TELE_BORESIGHT_OFFSET_Y = 0

MOTOR_HOST = "127.0.0.1"
MOTOR_PORT = 8765

# Panorama single-tile capture test: selection/alignment remains on the wide frame;
# press C after alignment to capture one native telephoto still.
PANORAMA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Panoramas")
PANORAMA_OVERLAP = 0.45  # 30% overlap between adjacent telephoto tiles
panorama_mode = False
panorama_dragging = False
panorama_start = None
panorama_mouse = None
panorama_rect = None
panorama_master_rect = None
panorama_scene_transform = np.eye(3, dtype=np.float64)
panorama_thread = None
panorama_done = threading.Event()
panorama_done.set()
panorama_error = None
panorama_output = None
panorama_status = "READY"
panorama_sequence_active = False
panorama_tile_index = 0
panorama_tile_total = 0
panorama_completed_tiles = 0
panorama_sequence_started_at = 0.0
panorama_session_dir = None
panorama_sequence_state = "IDLE"
panorama_stitch_thread = None
panorama_stitch_error = None
panorama_grid_cols = 1
panorama_grid_rows = 1
# Post-stitch review/cropping state. The stitched source remains untouched;
# the review screen writes a separate cropped copy alongside it.
panorama_review_image = None
panorama_crop_rect = None
panorama_crop_drag_start = None
panorama_crop_dragging = False
panorama_crop_display_scale = 1.0
panorama_crop_display_offset = (0, 0)
panorama_crop_display_size = (0, 0)
panorama_review_feedback = ""
panorama_review_feedback_until = 0.0
MOTOR_KEEPALIVE = 0.15

# Panorama alignment uses short, bounded pulses and robust wide-camera geometric
# registration. Persistent landmarks are tracked from a fixed pre-slew frame; a
# direct start-to-current homography prevents per-frame transform drift.
PANORAMA_SLEW_STRENGTH = 0.080
PANORAMA_SLEW_PULSE_SECONDS = 0.090
PANORAMA_SLEW_SETTLE_SECONDS = 0.32
# Verify the stopped scene before committing a tile, accounting for final coast/backlash.
PANORAMA_FINAL_SETTLE_SECONDS = 0.85
PANORAMA_SLEW_DEADBAND_PX = 18.0
PANORAMA_SLEW_MAX_PULSES = 1000
PANORAMA_MANUAL_SETTLE_SECONDS = 0.40
panorama_alignment_state = "SELECTING"
panorama_slew_target = None
panorama_slew_shift = np.array([0.0, 0.0], dtype=np.float32)
panorama_slew_transform = np.eye(3, dtype=np.float64)
panorama_flow_previous_gray = None
panorama_slew_start_gray = None
panorama_slew_start_points = None
panorama_slew_track_points = None
panorama_slew_pulse_until = 0.0
panorama_slew_settle_until = 0.0
panorama_slew_final_settle_until = 0.0
panorama_slew_final_settle_start_transform = None
panorama_slew_pulse_count = 0
panorama_slew_no_flow_count = 0
panorama_slew_previous_error = None
panorama_manual_baseline = None
panorama_manual_was_moving = False
panorama_manual_settle_until = 0.0
panorama_manual_shift_count = 0
panorama_grid_shift_remainder = np.array([0.0, 0.0], dtype=np.float32)
panorama_slew_start_rect = None  # immutable grid rectangle at the start of the current slew
panorama_alignment_message = "Draw an area, then press ENTER to slew to tile 01."

# Automatic centering retains the tested stationary controller. Moving-target
# follow adapts its feed-forward velocity using target motion minus robust
# background optical flow, compensating for the gimbal's own image movement.
# Keep horizontal precision at 10px and vertical precision at 18px.
AUTO_DEADBAND_X = 10
AUTO_DEADBAND_Y = 18
AUTO_RESTART_DEADBAND = 16
AUTO_MIN_STRENGTH = 0.045
# Slightly more authority during long moves to help keep up with moving targets.
AUTO_MAX_STRENGTH = 0.18
AUTO_FULL_SPEED_ERROR = 140
# Continuous mode begins outside 30px. Once in precision mode, remain there
# until the error grows beyond 45px (hysteresis prevents mode chatter).
AUTO_CONTINUOUS_ERROR = 30
AUTO_CONTINUOUS_EXIT_ERROR = 45
# Precision corrections retain the proven strength/pulse range, but use a
# shorter settling interval so the controller can reassess moving targets faster.
AUTO_PRECISION_MIN_STRENGTH = 0.075
AUTO_PRECISION_MAX_STRENGTH = 0.13
AUTO_PRECISION_MIN_PULSE_MS = 55
AUTO_PRECISION_MAX_PULSE_MS = 150
AUTO_PRECISION_SETTLE_TIME = 0.05
# Moving-target follow is detected during a short stationary probe, then
# controlled continuously from live image-position feedback (PI + damped rate).
# Unlike the previous implementation, follow never runs from a stale velocity
# estimate and does not expire after a fixed three-second window.
AUTO_FOLLOW_DETECT_SPEED = 11.0       # 1x-equivalent pixels per second; allow slow moving targets
AUTO_FOLLOW_IDLE_SETTLE = 0.70
AUTO_FOLLOW_PROBE_DURATION = 2.20
AUTO_FOLLOW_PROBE_MIN_DISPLACEMENT = 10.0
AUTO_FOLLOW_PROBE_MIN_HALF_SPEED = 5.5
AUTO_FOLLOW_QUIET_SPEED = 6.0
AUTO_FOLLOW_QUIET_DURATION = 0.75
AUTO_FOLLOW_MIN_STRENGTH = 0.030
AUTO_FOLLOW_MAX_STRENGTH = 0.250
AUTO_FOLLOW_COMMAND_DEADBAND = 0.004
AUTO_FOLLOW_SECONDARY_AXIS_RATIO = 0.18
AUTO_FOLLOW_SECONDARY_AXIS_MIN = 0.0025
AUTO_FOLLOW_KP = 0.00030
# Add proportional catch-up authority only when the target is well away
# from center; taper this boost out before entering the precision region.
AUTO_FOLLOW_CATCHUP_BOOST = 0.00030
AUTO_FOLLOW_CATCHUP_START_PX = 25.0
AUTO_FOLLOW_CATCHUP_FULL_PX = 85.0
AUTO_FOLLOW_KI = 0.00002
AUTO_FOLLOW_KD = 0.0
AUTO_FOLLOW_VELOCITY_GAIN = 0.00042
AUTO_FOLLOW_VELOCITY_ADAPT_ALPHA = 0.08
# Confirm real target reversals promptly while rejecting one-frame optical-flow noise.
AUTO_FOLLOW_REVERSAL_MIN_SPEED = 14.0
AUTO_FOLLOW_REVERSAL_MIN_OLD_SPEED = 8.0
AUTO_FOLLOW_REVERSAL_CONFIRMATIONS = 2
AUTO_FOLLOW_BACKGROUND_MIN_POINTS = 8
AUTO_FOLLOW_CENTER_RESTRAINT_PX = 18.0
AUTO_FOLLOW_CENTER_RESTRAINT_MIN = 0.45
AUTO_FOLLOW_INTEGRAL_LIMIT = 200.0
AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT = 0.005
AUTO_FOLLOW_INTEGRAL_DEADBAND = 12.0
AUTO_FOLLOW_DERIVATIVE_FILTER = 0.12
# Recording configuration. Files are saved beside this script, in Recordings.
RECORDINGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Recordings")
FFMPEG_PATH = shutil.which("ffmpeg") or "ffmpeg"

motor_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
BATTERY_HOST = "127.0.0.1"
BATTERY_PORT = 8766

battery_percentage = None
battery_lock = threading.Lock()

last_motor_send = 0
active_direction = None

auto_enabled = False
auto_pulse_until = 0
auto_next_correction = 0
auto_motor_active = False
auto_continuous_active = False
auto_precision_active = False
auto_x_was_moving = False
auto_y_was_moving = False
auto_x_hold_until = 0.0
auto_y_hold_until = 0.0
# Precision no-progress guard: after two same-axis pulses with no measurable
# improvement, suppress that axis until its offset materially changes.
auto_precision_pulse_start = None
auto_precision_no_progress = {"x": 0, "y": 0}
auto_precision_blocked = {"x": None, "y": None}
auto_idle_motion_samples = deque(maxlen=180)  # (monotonic timestamp, dx, dy)
auto_last_motor_stop = 0.0
auto_target_velocity = (0.0, 0.0)
auto_follow_reversal_candidate = {"x": 0, "y": 0}
auto_follow_reversal_count = {"x": 0, "y": 0}
# Require a short run of consistent follow-servo samples before reversing an active axis.
AUTO_FOLLOW_COMMAND_REVERSAL_CONFIRMATIONS = 3
auto_follow_command_sign = {"x": 0, "y": 0}
auto_follow_command_candidate = {"x": 0, "y": 0}
auto_follow_command_count = {"x": 0, "y": 0}
auto_follow_velocity_time = 0.0
auto_follow_active = False
auto_follow_slow_since = None
auto_follow_probe_until = 0.0
# Once a no-motion probe completes, do not immediately probe again every frame.
# Re-arm only after the target leaves the near-center region.
auto_follow_probe_completed = False
auto_follow_pi_integral = {"x": 0.0, "y": 0.0}
auto_follow_previous_error = {"x": None, "y": None}
auto_follow_filtered_rate = {"x": 0.0, "y": 0.0}
auto_follow_previous_time = 0.0
auto_follow_previous_gray = None
auto_follow_previous_box = None
auto_last_console_status = 0.0

user32 = ctypes.windll.user32

# Windows virtual-key codes for the four arrow keys.
KEYS = {
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down"
}

SCREEN_WIDTH = user32.GetSystemMetrics(0)
SCREEN_HEIGHT = user32.GetSystemMetrics(1)

os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
    "rtsp_transport;tcp|"
    "fflags;nobuffer|"
    "flags;low_delay|"
    "max_delay;500000|"
    "reorder_queue_size;0"
)

cv2.setNumThreads(2)

latest_frame = None
latest_frame_time = 0
latest_tele_frame = None
latest_tele_frame_time = 0
displayed_frame = None

frame_lock = threading.Lock()
tele_frame_lock = threading.Lock()
running = True

tracker = None
tracking = False
status = "CLICK AN OBJECT TO TRACK"

# Tracks the last filter command sent by this tracker; the Mini does not
# currently provide an independent physical filter-position readback here.
current_filter = "UNKNOWN"

target_template = None
last_good_box = None
lost_since = None
recovery_score = 0.0
appearance_failures = 0
tracking_confidence = None
tracking_history = deque(maxlen=40)

# Experimental motion prediction: OFF by default. It only guides recovery search
# and displays a short-horizon estimate; it never changes motor commands.
# Motion prediction for recovery display and automatic centering.
predictive_enabled = False
motion_samples = deque(maxlen=8)  # (monotonic timestamp, center_x, center_y)

PREDICTION_HORIZON = 0.20
PREDICTION_MAX_SPEED = 600.0
PREDICTION_MAX_OFFSET = 120.0

# Additional prediction used by automatic centering.
AUTO_PREDICTION_ENABLED = False
# Separate coast estimates: the supplied motion log shows less horizontal
# coast than vertical coast after a motor stop.
AUTO_PREDICTION_HORIZON_X = 0.40
AUTO_PREDICTION_HORIZON_Y = 0.75
AUTO_PREDICTION_MAX_OFFSET = 120.0
display_scale_x = 1.0
display_scale_y = 1.0
fullscreen = True

# Recording UI/state. The dropdown cycles Wide -> Narrow -> Both when clicked.
recording_choices = ["WIDE", "NARROW", "BOTH"]
recording_choice_index = recording_choices.index("BOTH")  # Default to recording both cameras.
recording_processes = []
recording_started_at = None
recording_files = []
recording_error = None
recording_starting = False
recording_start_thread = None
recording_ui_rects = {}

# Digital zoom is applied to the wide-camera processing/display frame only.
ZOOM_LEVELS = [1, 2, 4]
zoom_index = 0
pending_zoom_reinit = False
pending_zoom_old = 1
zoom_ui_rect = None
telephoto_ui_rect = None

# Automatic edge-based sizing remains the default. B cycles optional fixed sizes.
BOX_SIZE_MODES = ["AUTO", "SMALL", "MEDIUM", "LARGE"]
BOX_SIZE_VALUES = {"SMALL": 24, "MEDIUM": 50, "LARGE": 90}
box_size_mode_index = 0
box_size_ui_rect = None

# Brief magnified view shown after a target is selected.
selection_preview_frame = None
selection_preview_until = 0.0
selection_preview_rect = None


# Optional moving-object candidate finder. It is deliberately independent of
# CSRT tracking and automatic centering.
MOTION_DETECTION_ENABLED = False
MOTION_PERSISTENCE_FRAMES = 9
MOTION_HISTORY_LENGTH = 12
MOTION_MAX_VISIBLE_CANDIDATES = 10
MOTION_MIN_COMPONENT_AREA = 2
MOTION_MAX_COMPONENT_AREA = 2500
MOTION_MAX_COMPONENT_DIMENSION = 100
# Proximity grouping is applied only after the raw detections are capped.
MOTION_CLUSTER_GAP = 90
MOTION_CLUSTER_MAX_DIMENSION = 240
# Stabilize both candidate position and dimensions. Motion-difference blobs can
# change shape from frame to frame even when the physical object does not.
MOTION_BOX_POSITION_SMOOTHING = 0.18
MOTION_BOX_GROW_SMOOTHING = 0.14
MOTION_BOX_SHRINK_SMOOTHING = 0.035
MOTION_DIFF_THRESHOLD = 20
MOTION_CANDIDATE_RETENTION = 0.25
MOTION_GIMBAL_SETTLE_TIME = 0.35
motion_detection_enabled = MOTION_DETECTION_ENABLED
motion_previous_gray = None
motion_candidates = []
motion_next_candidate_id = 1
motion_candidate_ui_rects = []
motion_detection_ui_rect = None
motion_last_gimbal_motion = 0.0

def send_motor_message(action, direction=None, strength=None):
    message = {"action": action}

    if direction is not None:
        message["direction"] = direction

    if strength is not None:
        message["strength"] = float(strength)

    try:
        motor_socket.sendto(
            json.dumps(message).encode("utf-8"),
            (MOTOR_HOST, MOTOR_PORT)
        )
    except OSError as error:
        print("Motor communication error:", error)


def send_device_command(action, **parameters):
    """Send a non-motor DWARF command through the existing controller process."""
    message = {"action": action, **parameters}
    try:
        motor_socket.sendto(json.dumps(message).encode("utf-8"), (MOTOR_HOST, MOTOR_PORT))
        return True
    except OSError as error:
        print("DWARF device command communication error:", error)
        return False


def reset_auto_axis_state():
    """Clear per-axis motion, settling, and precision guard state."""
    global auto_x_was_moving, auto_y_was_moving
    global auto_x_hold_until, auto_y_hold_until
    global auto_precision_pulse_start, auto_last_motor_stop
    global auto_target_velocity, auto_follow_velocity_time
    global auto_follow_reversal_candidate, auto_follow_reversal_count
    global auto_follow_command_sign, auto_follow_command_candidate, auto_follow_command_count
    global auto_follow_active, auto_follow_slow_since, auto_follow_probe_until
    global auto_follow_probe_completed
    global auto_follow_pi_integral, auto_follow_previous_error
    global auto_follow_filtered_rate, auto_follow_previous_time
    global auto_follow_previous_gray, auto_follow_previous_box
    auto_x_was_moving = False
    auto_y_was_moving = False
    auto_x_hold_until = 0.0
    auto_y_hold_until = 0.0
    auto_precision_pulse_start = None
    auto_precision_no_progress["x"] = 0
    auto_precision_no_progress["y"] = 0
    auto_precision_blocked["x"] = None
    auto_precision_blocked["y"] = None
    auto_idle_motion_samples.clear()
    auto_last_motor_stop = time.monotonic()
    auto_target_velocity = (0.0, 0.0)
    auto_follow_reversal_candidate = {"x": 0, "y": 0}
    auto_follow_reversal_count = {"x": 0, "y": 0}
    auto_follow_command_sign = {"x": 0, "y": 0}
    auto_follow_command_candidate = {"x": 0, "y": 0}
    auto_follow_command_count = {"x": 0, "y": 0}
    auto_follow_velocity_time = 0.0
    auto_follow_active = False
    auto_follow_slow_since = None
    auto_follow_probe_until = 0.0
    auto_follow_probe_completed = False
    auto_follow_pi_integral = {"x": 0.0, "y": 0.0}
    auto_follow_previous_error = {"x": None, "y": None}
    auto_follow_filtered_rate = {"x": 0.0, "y": 0.0}
    auto_follow_previous_time = 0.0
    auto_follow_previous_gray = None
    auto_follow_previous_box = None


def stop_motor():
    global active_direction, auto_motor_active, auto_continuous_active
    global motion_last_gimbal_motion
    global auto_precision_active
    send_motor_message("stop")
    active_direction = None
    auto_motor_active = False
    auto_continuous_active = False
    auto_precision_active = False
    motion_last_gimbal_motion = time.monotonic()
    reset_auto_axis_state()


def update_motor_controls():
    global active_direction, last_motor_send, motion_last_gimbal_motion
    global auto_enabled, auto_pulse_until, auto_next_correction

    pressed = []
    for virtual_key, direction in KEYS.items():
        if user32.GetAsyncKeyState(virtual_key) & 0x8000:
            pressed.append(direction)

    horizontal = None
    vertical = None
    if "left" in pressed:
        horizontal = "left"
    elif "right" in pressed:
        horizontal = "right"
    if "up" in pressed:
        vertical = "up"
    elif "down" in pressed:
        vertical = "down"

    if horizontal and vertical:
        direction = f"{vertical}_{horizontal}"
    else:
        direction = vertical or horizontal

    if direction is None:
        if active_direction is not None and not auto_enabled:
            send_motor_message("stop")
            active_direction = None
            motion_last_gimbal_motion = time.monotonic()
        return

    if auto_enabled:
        auto_enabled = False
        auto_pulse_until = 0
        auto_next_correction = 0
        stop_motor()
        print("Automatic centering disabled for manual control.")

    now = time.time()
    motion_last_gimbal_motion = time.monotonic()
    if direction != active_direction:
        send_motor_message("move", direction)
        active_direction = direction
        last_motor_send = now
    elif now - last_motor_send >= MOTOR_KEEPALIVE:
        send_motor_message("move", direction)
        last_motor_send = now


def estimate_background_image_motion(frame, target_box, zoom=1):
    """Estimate camera-induced image shift from static background features.

    Returns median background displacement in 1x-equivalent pixels per frame,
    plus the number of valid feature tracks. The tracked target is masked out.
    """
    global auto_follow_previous_gray, auto_follow_previous_box
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    previous_gray = auto_follow_previous_gray
    previous_box = auto_follow_previous_box
    auto_follow_previous_gray = gray
    auto_follow_previous_box = target_box
    if previous_gray is None or previous_box is None:
        return None, 0

    ph, pw = previous_gray.shape[:2]
    mask = np.full((ph, pw), 255, dtype=np.uint8)
    bx, by, bw, bh = previous_box
    margin = max(12, int(round(max(bw, bh) * 0.75)))
    x0 = max(0, int(bx) - margin)
    y0 = max(0, int(by) - margin)
    x1 = min(pw, int(bx + bw) + margin)
    y1 = min(ph, int(by + bh) + margin)
    mask[y0:y1, x0:x1] = 0
    points = cv2.goodFeaturesToTrack(
        previous_gray, maxCorners=100, qualityLevel=0.01,
        minDistance=8, mask=mask, blockSize=7
    )
    if points is None or len(points) < AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
        return None, 0
    next_points, status, errors = cv2.calcOpticalFlowPyrLK(
        previous_gray, gray, points, None,
        winSize=(21, 21), maxLevel=3,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03)
    )
    if next_points is None or status is None:
        return None, 0
    good = status.reshape(-1) == 1
    old_xy = points.reshape(-1, 2)[good]
    new_xy = next_points.reshape(-1, 2)[good]
    if len(old_xy) < AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
        return None, int(len(old_xy))
    displacement = new_xy - old_xy
    lengths = (displacement[:, 0] ** 2 + displacement[:, 1] ** 2) ** 0.5
    plausible = lengths < 35.0
    displacement = displacement[plausible]
    if len(displacement) < AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
        return None, int(len(displacement))
    median = np.median(displacement, axis=0)
    scale = max(1, int(zoom))
    return (float(median[0]) / scale, float(median[1]) / scale), int(len(displacement))


def automatic_centering(dx, dy, frame=None, target_box=None, zoom=1):
    """Use sustained motion for large errors and responsive pulses near center.

    Stationary targets use the established centering controller. Moving targets
    use a continuous per-axis PI controller with a filtered live error-rate term.
    The controller therefore reacts to actual target/camera relative motion on
    every frame instead of following a stale velocity estimate.
    """
    global auto_motor_active, auto_continuous_active, auto_precision_active
    global active_direction, last_motor_send
    global auto_pulse_until, auto_next_correction
    global auto_x_was_moving, auto_y_was_moving
    global auto_precision_pulse_start, auto_last_motor_stop
    global auto_target_velocity, auto_follow_velocity_time
    global auto_follow_reversal_candidate, auto_follow_reversal_count
    global auto_follow_command_sign, auto_follow_command_candidate, auto_follow_command_count
    global auto_follow_active, auto_follow_slow_since, auto_follow_probe_until
    global auto_follow_probe_completed
    global auto_follow_pi_integral, auto_follow_previous_error
    global auto_follow_filtered_rate, auto_follow_previous_time
    global auto_last_console_status

    if not auto_enabled:
        if auto_motor_active:
            stop_motor()
        auto_pulse_until = 0.0
        auto_next_correction = 0.0
        auto_continuous_active = False
        auto_precision_active = False
        return

    now = time.monotonic()

    # When the target reaches the centering deadband, briefly hold the gimbal
    # still for the initial motion estimate. During sustained follow, background
    # optical flow separates camera-induced image motion from target motion.
    # Do not restart this window on every frame: it is one deliberate probe.
    # Begin measuring target motion as soon as it enters the precision zone.
    # Requiring it to reach the tiny restart deadband can prevent follow from
    # ever engaging when precision pulses/no-progress protection hold it nearby.
    probe_center_limit = AUTO_CONTINUOUS_EXIT_ERROR
    # Re-arm motion detection only after the target has genuinely left the
    # near-center region. A completed no-motion probe must not restart every
    # frame, otherwise stationary centering can remain trapped in probe mode.
    if max(abs(dx), abs(dy)) > probe_center_limit:
        auto_follow_probe_completed = False

    if (not auto_follow_active and not auto_follow_probe_completed
            and not auto_motor_active
            and auto_follow_probe_until <= 0.0
            and abs(dx) <= probe_center_limit
            and abs(dy) <= probe_center_limit):
        auto_idle_motion_samples.clear()
        auto_target_velocity = (0.0, 0.0)
        auto_follow_probe_until = now + AUTO_FOLLOW_PROBE_DURATION
        print("AUTO: Holding briefly to measure target motion after gimbal settling.")

    probing_for_motion = auto_follow_probe_until > 0.0
    if (probing_for_motion and not auto_motor_active
            and now - auto_last_motor_stop >= AUTO_FOLLOW_IDLE_SETTLE):
        auto_idle_motion_samples.append((now, float(dx), float(dy)))
        if len(auto_idle_motion_samples) >= 3:
            first_t, first_x, first_y = auto_idle_motion_samples[0]
            last_t, last_x, last_y = auto_idle_motion_samples[-1]
            elapsed = last_t - first_t
            if elapsed >= 1.00 and len(auto_idle_motion_samples) >= 10:
                vx = (last_x - first_x) / elapsed
                vy = (last_y - first_y) / elapsed
                speed = math.hypot(vx, vy)
                displacement = math.hypot(last_x - first_x, last_y - first_y)
                # Check both halves of the observation window. A brief gimbal
                # coast or one bad tracker-box update must not look like a
                # steadily moving target.
                samples = list(auto_idle_motion_samples)
                midpoint = len(samples) // 2
                mid_t, mid_x, mid_y = samples[midpoint]
                first_half_dt = mid_t - first_t
                second_half_dt = last_t - mid_t
                first_half_v = (
                    (mid_x - first_x) / first_half_dt if first_half_dt > 0 else 0.0,
                    (mid_y - first_y) / first_half_dt if first_half_dt > 0 else 0.0,
                )
                second_half_v = (
                    (last_x - mid_x) / second_half_dt if second_half_dt > 0 else 0.0,
                    (last_y - mid_y) / second_half_dt if second_half_dt > 0 else 0.0,
                )
                dominant_axis = 0 if abs(vx) >= abs(vy) else 1
                first_dominant = first_half_v[dominant_axis]
                second_dominant = second_half_v[dominant_axis]
                consistent_motion = (
                    first_dominant * second_dominant > 0.0
                    and abs(first_dominant) >= AUTO_FOLLOW_PROBE_MIN_HALF_SPEED
                    and abs(second_dominant) >= AUTO_FOLLOW_PROBE_MIN_HALF_SPEED
                )
                auto_target_velocity = (vx, vy)
                auto_follow_velocity_time = now
                # Require meaningful displacement and same-direction motion
                # throughout both halves of the post-settle probe.
                if (speed >= AUTO_FOLLOW_DETECT_SPEED
                        and displacement >= AUTO_FOLLOW_PROBE_MIN_DISPLACEMENT
                        and consistent_motion):
                    auto_follow_active = True
                    auto_follow_slow_since = None
                    auto_follow_probe_until = 0.0
                    # Start with no stored position bias. A bounded integral
                    # term below will remove steady tracking offset gradually.
                    auto_follow_pi_integral = {"x": 0.0, "y": 0.0}
                    auto_follow_previous_error["x"] = float(dx)
                    auto_follow_previous_error["y"] = float(dy)
                    auto_follow_filtered_rate = {"x": 0.0, "y": 0.0}
                    auto_follow_previous_time = now
                    print(
                        f"AUTO: Moving-target follow detected "
                        f"(estimated image velocity X:{vx:+.1f}, "
                        f"Y:{vy:+.1f} px/s)."
                    )

    # Keep the camera stationary for the full probe unless motion is detected.
    # If the target is stationary, the original centering controller resumes.
    if probing_for_motion and not auto_follow_active:
        if now < auto_follow_probe_until:
            return
        auto_follow_probe_until = 0.0
        auto_idle_motion_samples.clear()
        auto_follow_probe_completed = True
        auto_target_velocity = (0.0, 0.0)
        print("AUTO: No sustained target motion detected; returning to stationary centering.")

    # Emit a readable, throttled snapshot to the launching terminal. These
    # snapshots remain available in PowerShell after the GUI is closed.
    if now - auto_last_console_status >= 1.0:
        if auto_follow_active:
            console_mode = "SUSTAINED FOLLOW"
        elif auto_follow_probe_until > now:
            console_mode = "MEASURING MOTION"
        elif auto_precision_active:
            console_mode = "PRECISION CORRECTION"
        elif auto_continuous_active:
            console_mode = "CONTINUOUS CENTERING"
        else:
            console_mode = "CENTERING / HOLD"
        velocity_x, velocity_y = auto_target_velocity
        probe_age = (max(0.0, now - auto_follow_velocity_time)
                     if auto_follow_active and auto_follow_velocity_time > 0.0 else 0.0)
        print(
            f"AUTO STATUS | mode={console_mode} | motor={'MOVING' if auto_motor_active else 'STOPPED'} "
            f"| offset_x={dx:+d}px offset_y={dy:+d}px "
            f"| target_vx={velocity_x:+.1f}px/s target_vy={velocity_y:+.1f}px/s "
            f"| probe_age={probe_age:.1f}s "
            f"| direction={active_direction or 'none'}",
            flush=True,
        )
        auto_last_console_status = now

    # Moving targets use a continuous feedback servo. The measured offset is
    # refreshed every frame, including while the gimbal is moving. Its derivative
    # is the actual relative target/camera motion, so no stale world-velocity
    # estimate or direction override is needed. The integral term supplies the
    # steady motor command needed to keep a moving target near the center.
    if auto_follow_active:
        dt = (now - auto_follow_previous_time) if auto_follow_previous_time > 0.0 else 0.0
        dt = max(0.005, min(0.12, dt))
        background_shift, background_points = (None, 0)
        if frame is not None and target_box is not None:
            background_shift, background_points = estimate_background_image_motion(
                frame, target_box, zoom
            )
        axis_outputs = {}
        axis_errors = {"x": float(dx), "y": float(dy)}
        for axis, error_value in axis_errors.items():
            previous_error = auto_follow_previous_error[axis]
            if previous_error is not None and dt > 0.0:
                raw_rate = (error_value - previous_error) / dt
                old_rate = auto_follow_filtered_rate[axis]
                auto_follow_filtered_rate[axis] = (
                    (1.0 - AUTO_FOLLOW_DERIVATIVE_FILTER) * old_rate
                    + AUTO_FOLLOW_DERIVATIVE_FILTER * raw_rate
                )
                # Relative target motion contains both target motion and camera
                # motion. Subtract the median flow of background features to
                # recover the target's apparent motion with the camera held still.
                if background_shift is not None and background_points >= AUTO_FOLLOW_BACKGROUND_MIN_POINTS:
                    camera_rate = background_shift[0 if axis == "x" else 1] / dt
                    target_rate = max(-600.0, min(600.0, raw_rate - camera_rate))
                    old_velocity = auto_target_velocity[0 if axis == "x" else 1]
                    # Require a short run of consistent, meaningful measurements
                    # before accepting a velocity sign reversal. A single noisy
                    # camera-compensated sample must not flip the feed-forward term.
                    old_sign = 1 if old_velocity > 0.0 else -1 if old_velocity < 0.0 else 0
                    new_sign = 1 if target_rate > 0.0 else -1 if target_rate < 0.0 else 0
                    reversing = (
                        old_sign != 0
                        and abs(old_velocity) >= AUTO_FOLLOW_REVERSAL_MIN_OLD_SPEED
                        and new_sign != 0
                        and new_sign != old_sign
                        and abs(target_rate) >= AUTO_FOLLOW_REVERSAL_MIN_SPEED
                    )
                    accept_velocity_update = True
                    if reversing:
                        if auto_follow_reversal_candidate[axis] == new_sign:
                            auto_follow_reversal_count[axis] = min(
                                AUTO_FOLLOW_REVERSAL_CONFIRMATIONS,
                                auto_follow_reversal_count[axis] + 1
                            )
                        else:
                            auto_follow_reversal_candidate[axis] = new_sign
                            auto_follow_reversal_count[axis] = 1
                        accept_velocity_update = (
                            auto_follow_reversal_count[axis]
                            >= AUTO_FOLLOW_REVERSAL_CONFIRMATIONS
                        )
                    else:
                        auto_follow_reversal_candidate[axis] = 0
                        auto_follow_reversal_count[axis] = 0

                    if accept_velocity_update:
                        # A confirmed target reversal invalidates the old
                        # direction's accumulated position bias.
                        if reversing and auto_follow_reversal_count[axis] == AUTO_FOLLOW_REVERSAL_CONFIRMATIONS:
                            auto_follow_pi_integral[axis] = 0.0
                        adapt_alpha = AUTO_FOLLOW_VELOCITY_ADAPT_ALPHA
                        adapted_velocity = (
                            (1.0 - adapt_alpha) * old_velocity
                            + adapt_alpha * target_rate
                        )
                        if axis == "x":
                            auto_target_velocity = (adapted_velocity, auto_target_velocity[1])
                        else:
                            auto_target_velocity = (auto_target_velocity[0], adapted_velocity)
                else:
                    # A missing background-flow estimate breaks the consecutive
                    # reversal evidence; start confirmation over on the next valid frame.
                    auto_follow_reversal_candidate[axis] = 0
                    auto_follow_reversal_count[axis] = 0
            else:
                auto_follow_filtered_rate[axis] = 0.0

            # Use moderate velocity feed-forward to maintain pursuit without
            # driving the gimbal past the target. Position trim is deliberately
            # softer, especially near center, to limit overshoot and oscillation.
            # Keep a small 5px dead zone to avoid chasing box jitter. Do not
            # integrate position error or use raw derivative in the command.
            position_error = math.copysign(
                max(0.0, abs(error_value) - 5.0), error_value
            )
            target_velocity = auto_target_velocity[0 if axis == "x" else 1]
            velocity_feedforward = AUTO_FOLLOW_VELOCITY_GAIN * target_velocity
            # Apply only a very small, slow bias for persistent position error.
            # This corrects a steady off-center follow without adding enough
            # stored command to cause a large overshoot after direction changes.
            if abs(error_value) > AUTO_FOLLOW_INTEGRAL_DEADBAND:
                integral_value = auto_follow_pi_integral[axis] + error_value * dt
                auto_follow_pi_integral[axis] = max(
                    -AUTO_FOLLOW_INTEGRAL_LIMIT,
                    min(AUTO_FOLLOW_INTEGRAL_LIMIT, integral_value),
                )
            integral_trim = max(
                -AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT,
                min(
                    AUTO_FOLLOW_INTEGRAL_MAX_OUTPUT,
                    AUTO_FOLLOW_KI * auto_follow_pi_integral[axis],
                ),
            )
            center_ratio = min(
                1.0, abs(error_value) / AUTO_FOLLOW_CENTER_RESTRAINT_PX
            )
            center_scale = (
                AUTO_FOLLOW_CENTER_RESTRAINT_MIN
                + (1.0 - AUTO_FOLLOW_CENTER_RESTRAINT_MIN) * center_ratio
            )
            catchup_ratio = min(
                1.0,
                max(
                    0.0,
                    (abs(error_value) - AUTO_FOLLOW_CATCHUP_START_PX)
                    / (AUTO_FOLLOW_CATCHUP_FULL_PX - AUTO_FOLLOW_CATCHUP_START_PX),
                ),
            )
            catchup_gain = AUTO_FOLLOW_KP + (
                AUTO_FOLLOW_CATCHUP_BOOST * catchup_ratio
            )
            position_trim = catchup_gain * position_error * center_scale
            output = velocity_feedforward + position_trim + integral_trim

            axis_outputs[axis] = output
            auto_follow_previous_error[axis] = error_value

        auto_follow_previous_time = now

        # If camera-compensated target motion fades to near zero, the target is
        # stationary (or the original probe was a false positive). Leave follow
        # mode rather than letting its derivative term chase motor-induced
        # image movement around the center. The stationary controller resumes.
        target_motion_speed = math.hypot(*auto_target_velocity)
        if target_motion_speed < AUTO_FOLLOW_QUIET_SPEED:
            if auto_follow_slow_since is None:
                auto_follow_slow_since = now
            elif now - auto_follow_slow_since >= AUTO_FOLLOW_QUIET_DURATION:
                auto_follow_active = False
                auto_follow_probe_completed = True
                auto_follow_pi_integral = {"x": 0.0, "y": 0.0}
                auto_follow_previous_error = {"x": None, "y": None}
                auto_follow_filtered_rate = {"x": 0.0, "y": 0.0}
                auto_follow_previous_time = 0.0
                auto_follow_slow_since = None
                auto_follow_command_sign = {"x": 0, "y": 0}
                auto_follow_command_candidate = {"x": 0, "y": 0}
                auto_follow_command_count = {"x": 0, "y": 0}
                if auto_motor_active:
                    send_motor_message("stop")
                    active_direction = None
                    auto_motor_active = False
                    auto_continuous_active = False
                    auto_last_motor_stop = now
                print("AUTO: Target motion no longer sustained; returning to stationary centering.")
        else:
            auto_follow_slow_since = None

        # If the target is lost or has moved far from the tracking center, let
        # the proven high-authority centering controller recover it.
        if max(abs(dx), abs(dy)) > 180:
            auto_follow_active = False
            auto_follow_pi_integral = {"x": 0.0, "y": 0.0}
            auto_follow_previous_error = {"x": None, "y": None}
            auto_follow_filtered_rate = {"x": 0.0, "y": 0.0}
            auto_follow_reversal_candidate = {"x": 0, "y": 0}
            auto_follow_reversal_count = {"x": 0, "y": 0}
            auto_follow_command_sign = {"x": 0, "y": 0}
            auto_follow_command_candidate = {"x": 0, "y": 0}
            auto_follow_command_count = {"x": 0, "y": 0}
            auto_follow_previous_time = 0.0
            print("AUTO: Follow error exceeded 180px; handing back to centering.")
        else:
            command_x = axis_outputs["x"]
            command_y = axis_outputs["y"]
            # Ignore brief command sign flips while an axis is already moving.
            # A genuine reversal must be present for several consecutive frames.
            for axis in ("x", "y"):
                value = command_x if axis == "x" else command_y
                sign = 1 if value > 0.0 else -1 if value < 0.0 else 0
                previous_sign = auto_follow_command_sign[axis]
                if sign == 0:
                    auto_follow_command_candidate[axis] = 0
                    auto_follow_command_count[axis] = 0
                elif previous_sign == 0 or sign == previous_sign:
                    auto_follow_command_sign[axis] = sign
                    auto_follow_command_candidate[axis] = 0
                    auto_follow_command_count[axis] = 0
                else:
                    if auto_follow_command_candidate[axis] == sign:
                        auto_follow_command_count[axis] += 1
                    else:
                        auto_follow_command_candidate[axis] = sign
                        auto_follow_command_count[axis] = 1
                    if auto_follow_command_count[axis] >= AUTO_FOLLOW_COMMAND_REVERSAL_CONFIRMATIONS:
                        auto_follow_command_sign[axis] = sign
                        auto_follow_command_candidate[axis] = 0
                        auto_follow_command_count[axis] = 0
                    else:
                        # Preserve the previous direction briefly rather than
                        # issuing a reverse command on a single noisy sample.
                        value = abs(value) * previous_sign
                        if axis == "x":
                            command_x = value
                        else:
                            command_y = value
            # Decide whether to move as a 2-D vector, not with two unrelated
            # per-axis deadbands. A modest secondary-axis correction should be
            # retained when the dominant axis is already commanding movement;
            # otherwise the 8-way gimbal command becomes horizontal/vertical
            # stair-steps near center.
            dominant_output = max(abs(command_x), abs(command_y))
            secondary_axis_floor = max(
                AUTO_FOLLOW_SECONDARY_AXIS_MIN,
                dominant_output * AUTO_FOLLOW_SECONDARY_AXIS_RATIO,
            )
            vector_active = math.hypot(command_x, command_y) >= AUTO_FOLLOW_COMMAND_DEADBAND
            move_x = vector_active and abs(command_x) >= secondary_axis_floor
            move_y = vector_active and abs(command_y) >= secondary_axis_floor

            if not move_x and not move_y:
                if auto_motor_active:
                    send_motor_message("stop")
                    active_direction = None
                    auto_motor_active = False
                    auto_continuous_active = False
                    auto_last_motor_stop = now
                auto_precision_active = False
                auto_follow_command_sign = {"x": 0, "y": 0}
                auto_follow_command_candidate = {"x": 0, "y": 0}
                auto_follow_command_count = {"x": 0, "y": 0}
                auto_follow_previous_time = now
                return

            horizontal = ("right" if command_x > 0 else "left") if move_x else None
            vertical = ("down" if command_y > 0 else "up") if move_y else None
            if horizontal and vertical:
                direction = f"{vertical}_{horizontal}"
            else:
                direction = vertical or horizontal

            demand = max(abs(command_x) if move_x else 0.0,
                         abs(command_y) if move_y else 0.0)
            strength = AUTO_FOLLOW_MIN_STRENGTH + (
                (AUTO_FOLLOW_MAX_STRENGTH - AUTO_FOLLOW_MIN_STRENGTH)
                * min(1.0, demand / 0.12)
            )
            direction_changed = direction != active_direction
            starting = not auto_motor_active or not auto_continuous_active
            now_wall = time.time()
            if starting or direction_changed or now_wall - last_motor_send >= MOTOR_KEEPALIVE:
                send_motor_message("move", direction, strength)
                active_direction = direction
                last_motor_send = now_wall
            auto_motor_active = True
            auto_continuous_active = True
            auto_precision_active = False
            auto_x_was_moving = move_x
            auto_y_was_moving = move_y
            auto_pulse_until = 0.0
            auto_next_correction = 0.0
            if starting or direction_changed:
                print(
                    f"AUTO: Follow servo {direction.replace('_', '+')} "
                    f"strength {strength:.3f} "
                    f"(offset X:{dx:+d}, Y:{dy:+d}; "
                    f"servo X:{command_x:+.3f}, Y:{command_y:+.3f}; "
                    f"catchup gain X:{catchup_gain:.5f}; "
                    f"integral X:{AUTO_FOLLOW_KI * auto_follow_pi_integral['x']:+.3f}, "
                    f"Y:{AUTO_FOLLOW_KI * auto_follow_pi_integral['y']:+.3f}; "
                    f"feedforward X:{AUTO_FOLLOW_VELOCITY_GAIN * auto_target_velocity[0]:+.3f}, "
                    f"Y:{AUTO_FOLLOW_VELOCITY_GAIN * auto_target_velocity[1]:+.3f}; "
                    f"rate X:{auto_follow_filtered_rate['x']:+.1f}, "
                    f"Y:{auto_follow_filtered_rate['y']:+.1f}px/s)."
                )
            return

    # Stationary-target centering uses the raw measured position.
    control_dx, control_dy = dx, dy

    # Use a wider restart threshold after an axis has settled to prevent
    # tracker noise from repeatedly restarting that axis.
    if auto_follow_active:
        threshold_x = threshold_y = 3
        # A moving target must not be frozen by the stationary no-progress guard.
        auto_precision_blocked["x"] = None
        auto_precision_blocked["y"] = None
        auto_precision_no_progress["x"] = 0
        auto_precision_no_progress["y"] = 0
    else:
        threshold_x = AUTO_DEADBAND_X if auto_x_was_moving else AUTO_RESTART_DEADBAND
        threshold_y = AUTO_DEADBAND_Y if auto_y_was_moving else AUTO_RESTART_DEADBAND

    # A pulse that produces no measurable improvement twice in a row is not
    # repeated indefinitely. Keep the axis held until its offset changes by
    # more than 3px, reverses sign, or grows beyond the blocked offset + 3px.
    for axis, value in (("x", control_dx), ("y", control_dy)):
        blocked = auto_precision_blocked[axis]
        if blocked is not None:
            blocked_sign, blocked_abs = blocked
            if (value == 0 or (1 if value > 0 else -1) != blocked_sign
                    or abs(value) <= blocked_abs - 3
                    or abs(value) >= blocked_abs + 4):
                auto_precision_blocked[axis] = None
                auto_precision_no_progress[axis] = 0

    move_x = abs(control_dx) > threshold_x and auto_precision_blocked["x"] is None
    move_y = abs(control_dy) > threshold_y and auto_precision_blocked["y"] is None

    if not move_x and not move_y:
        was_active = (
            auto_x_was_moving or auto_y_was_moving or auto_motor_active
            or (auto_precision_active and not auto_follow_active)
        )
        if auto_motor_active:
            send_motor_message("stop")
            active_direction = None
            auto_last_motor_stop = now
            auto_idle_motion_samples.clear()
        auto_motor_active = False
        auto_continuous_active = False
        auto_precision_active = auto_follow_active
        auto_pulse_until = 0.0
        auto_next_correction = 0.0
        auto_x_was_moving = False
        auto_y_was_moving = False
        if was_active:
            print(
                f"AUTO: Centered within {AUTO_RESTART_DEADBAND}px restart "
                f"deadband (X:{dx:+d}, Y:{dy:+d}); holding position."
            )
        return

    auto_x_was_moving = move_x
    auto_y_was_moving = move_y

    if move_x and move_y:
        horizontal = "right" if control_dx > 0 else "left"
        vertical = "down" if control_dy > 0 else "up"
        direction = f"{vertical}_{horizontal}"
    elif move_x:
        direction = "right" if control_dx > 0 else "left"
    else:
        direction = "down" if control_dy > 0 else "up"

    error = max(abs(control_dx) if move_x else 0,
                abs(control_dy) if move_y else 0)

    # Both modes retain the same continuous/precision hysteresis. Follow mode
    # differs only in its motion lead, tighter near-center threshold, and bypass
    # of the stationary no-progress guard.
    if auto_precision_active:
        if error > AUTO_CONTINUOUS_EXIT_ERROR:
            auto_precision_active = False
            if auto_motor_active:
                send_motor_message("stop")
                active_direction = None
                auto_motor_active = False
                auto_last_motor_stop = now
                auto_idle_motion_samples.clear()
            auto_pulse_until = 0.0
            auto_next_correction = 0.0
            print(
                f"AUTO: Returning to continuous mode at X:{dx:+d}, Y:{dy:+d} "
                f"(above {AUTO_CONTINUOUS_EXIT_ERROR}px)."
            )
    elif error <= AUTO_CONTINUOUS_ERROR:
        auto_precision_active = True
        if auto_continuous_active and auto_motor_active:
            send_motor_message("stop")
            active_direction = None
            auto_motor_active = False
            auto_last_motor_stop = now
            auto_idle_motion_samples.clear()
        auto_continuous_active = False
        auto_pulse_until = 0.0
        auto_next_correction = 0.0
        print(
            f"AUTO: Entering precision mode at X:{dx:+d}, Y:{dy:+d}; "
            "continuing without transition delay."
        )

    if not auto_precision_active:
        progress = min(
            1.0,
            max(0.0, (error - AUTO_RESTART_DEADBAND) /
                (AUTO_FULL_SPEED_ERROR - AUTO_RESTART_DEADBAND))
        )
        strength = AUTO_MIN_STRENGTH + (
            AUTO_MAX_STRENGTH - AUTO_MIN_STRENGTH
        ) * progress

        # Keep the joystick engaged and refresh its watchdog. Resend only
        # when starting, changing direction, or reaching the keepalive interval.
        direction_changed = direction != active_direction
        starting = not auto_motor_active or not auto_continuous_active
        now_wall = time.time()
        if starting or direction_changed or now_wall - last_motor_send >= MOTOR_KEEPALIVE:
            send_motor_message("move", direction, strength)
            active_direction = direction
            last_motor_send = now_wall
        auto_motor_active = True
        auto_continuous_active = True
        auto_pulse_until = 0.0
        auto_next_correction = 0.0
        if starting or direction_changed:
            print(
                f"AUTO: Continuous {direction.replace('_', '+')} movement "
                f"at strength {strength:.3f} "
                f"(measured X:{dx:+d}, Y:{dy:+d}; "
                f"precision entry at {AUTO_CONTINUOUS_ERROR}px)."
            )
        return

    auto_continuous_active = False

    # Finish a precision pulse, stop, and reassess after only a brief interval.
    if auto_motor_active:
        if now < auto_pulse_until:
            return
        send_motor_message("stop")
        active_direction = None
        auto_motor_active = False
        auto_last_motor_stop = now
        auto_idle_motion_samples.clear()
        # Compare the measured offset before and after this pulse. Only count
        # axes that were actually commanded by the completed pulse.
        if auto_precision_pulse_start is not None and not auto_follow_active:
            start_dx, start_dy, pulse_direction = auto_precision_pulse_start
            commanded_x = "left" in pulse_direction or "right" in pulse_direction
            commanded_y = "up" in pulse_direction or "down" in pulse_direction
            for axis, before, after, commanded in (
                ("x", start_dx, dx, commanded_x),
                ("y", start_dy, dy, commanded_y),
            ):
                if not commanded:
                    continue
                if abs(after) >= abs(before) - 1:
                    auto_precision_no_progress[axis] += 1
                else:
                    auto_precision_no_progress[axis] = 0
                if auto_precision_no_progress[axis] >= 2:
                    auto_precision_blocked[axis] = (
                        1 if after > 0 else -1 if after < 0 else 0,
                        abs(after),
                    )
                    auto_precision_no_progress[axis] = 0
                    print(
                        f"AUTO: Holding {axis.upper()} precision correction; "
                        f"two pulses made no measurable progress "
                        f"(offset {after:+d}px)."
                    )
            auto_precision_pulse_start = None
        auto_next_correction = now + AUTO_PRECISION_SETTLE_TIME
        print(
            f"AUTO: Precision pulse complete; reassessing in "
            f"{AUTO_PRECISION_SETTLE_TIME:.2f}s."
        )
        return

    if now < auto_next_correction:
        return

    precision_progress = min(
        1.0,
        max(0.0, (error - AUTO_RESTART_DEADBAND) /
            (AUTO_CONTINUOUS_ERROR - AUTO_RESTART_DEADBAND))
    )
    precision_strength = AUTO_PRECISION_MIN_STRENGTH + (
        AUTO_PRECISION_MAX_STRENGTH - AUTO_PRECISION_MIN_STRENGTH
    ) * precision_progress
    pulse_ms = AUTO_PRECISION_MIN_PULSE_MS + (
        AUTO_PRECISION_MAX_PULSE_MS - AUTO_PRECISION_MIN_PULSE_MS
    ) * precision_progress
    send_motor_message("move", direction, precision_strength)
    auto_precision_pulse_start = (dx, dy, direction)
    active_direction = direction
    last_motor_send = time.time()
    auto_pulse_until = now + pulse_ms / 1000.0
    auto_motor_active = True

    print(
        f"AUTO: Precision {direction.replace('_', '+')} pulse "
        f"{pulse_ms:.0f}ms at strength {precision_strength:.3f} "
        f"(measured X:{dx:+d}, Y:{dy:+d}; "
        f"deadband X:{threshold_x}, Y:{threshold_y}; "
        f"precision exit above {AUTO_CONTINUOUS_EXIT_ERROR}px"
        f"{'; FOLLOW vx=' + format(auto_target_velocity[0], '.1f') + ' vy=' + format(auto_target_velocity[1], '.1f') if auto_follow_active else ''})."
    )

def capture_thread(cap):
    global latest_frame, latest_frame_time, running
    while running:
        success, frame = cap.read()
        if not success:
            time.sleep(0.01)
            continue
        with frame_lock:
            latest_frame = frame
            latest_frame_time = time.time()


def tele_capture_thread(cap):
    global latest_tele_frame, latest_tele_frame_time, running
    while running:
        success, frame = cap.read()
        if not success:
            time.sleep(0.01)
            continue
        with tele_frame_lock:
            latest_tele_frame = frame
            latest_tele_frame_time = time.time()


def current_zoom():
    return ZOOM_LEVELS[zoom_index]


def cycle_zoom():
    """Cycle 1x -> 2x -> 4x -> 1x without changing the recorded source."""
    global zoom_index, pending_zoom_reinit, pending_zoom_old
    old_zoom = current_zoom()
    if not pending_zoom_reinit:
        pending_zoom_old = old_zoom
    zoom_index = (zoom_index + 1) % len(ZOOM_LEVELS)
    new_zoom = current_zoom()
    pending_zoom_reinit = True
    print(f"Wide-camera digital zoom: {old_zoom}x -> {new_zoom}x")


def apply_digital_zoom(frame, zoom):
    """Center-crop the wide frame and enlarge it back to its original dimensions."""
    if zoom == 1:
        return frame.copy()

    height, width = frame.shape[:2]
    crop_width = max(1, int(round(width / zoom)))
    crop_height = max(1, int(round(height / zoom)))
    left = (width - crop_width) // 2
    top = (height - crop_height) // 2
    crop = frame[top:top + crop_height, left:left + crop_width]
    return cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)


def transform_box_for_zoom(box, old_zoom, new_zoom, frame_width, frame_height):
    """Map a target box between two center-cropped digital zoom levels."""
    x, y, w, h = [float(v) for v in box]
    ratio = float(new_zoom) / float(old_zoom)
    center_x = frame_width / 2.0
    center_y = frame_height / 2.0

    new_w = max(8, int(round(w * ratio)))
    new_h = max(8, int(round(h * ratio)))
    new_cx = center_x + (x + w / 2.0 - center_x) * ratio
    new_cy = center_y + (y + h / 2.0 - center_y) * ratio

    new_x = int(round(new_cx - new_w / 2.0))
    new_y = int(round(new_cy - new_h / 2.0))
    new_x = max(0, min(frame_width - new_w, new_x))
    new_y = max(0, min(frame_height - new_h, new_y))
    new_w = min(new_w, frame_width - new_x)
    new_h = min(new_h, frame_height - new_y)
    return new_x, new_y, new_w, new_h


def draw_zoom_control(frame):
    """Draw a clickable zoom selector; keyboard Z performs the same action."""
    global zoom_ui_rect
    x, y = 25, 310
    width, height = 205, 42
    zoom_ui_rect = (x, y, x + width, y + height)
    cv2.rectangle(frame, (x, y), (x + width, y + height), (55, 65, 80), -1)
    cv2.rectangle(frame, (x, y), (x + width, y + height), (230, 230, 230), 1)
    label = f"WIDE ZOOM: {current_zoom()}x  [Z]"
    cv2.putText(frame, label, (x + 10, y + 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.68, (255, 255, 255), 2, cv2.LINE_AA)


def current_box_size_mode():
    return BOX_SIZE_MODES[box_size_mode_index]


def cycle_box_size_mode():
    """Cycle AUTO -> SMALL -> MEDIUM -> LARGE -> AUTO."""
    global box_size_mode_index
    box_size_mode_index = (box_size_mode_index + 1) % len(BOX_SIZE_MODES)
    print(f"Tracking box size mode: {current_box_size_mode()}")


def apply_box_size_mode(frame, center_x, center_y, automatic_box):
    """Keep contour-based automatic sizing unless the user selects a fixed size."""
    mode = current_box_size_mode()
    if mode == "AUTO":
        return automatic_box

    size = BOX_SIZE_VALUES[mode]
    height, width = frame.shape[:2]
    left = max(0, min(width - size, int(center_x - size / 2)))
    top = max(0, min(height - size, int(center_y - size / 2)))
    actual_width = min(size, width - left)
    actual_height = min(size, height - top)
    return left, top, actual_width, actual_height, f"{mode.lower()} {size}x{size}"


def draw_box_size_control(frame):
    global box_size_ui_rect
    x, y = 25, 360
    width, height = 205, 42
    box_size_ui_rect = (x, y, x + width, y + height)
    cv2.rectangle(frame, (x, y), (x + width, y + height), (55, 65, 80), -1)
    cv2.rectangle(frame, (x, y), (x + width, y + height), (230, 230, 230), 1)
    label = f"BOX SIZE: {current_box_size_mode()}  [B]"
    cv2.putText(frame, label, (x + 10, y + 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)


def draw_selection_preview(frame):
    """Show a temporary 3x crop of the most recently clicked target."""
    global selection_preview_rect
    if selection_preview_frame is None or time.time() > selection_preview_until:
        selection_preview_rect = None
        return

    height, width = frame.shape[:2]
    preview = cv2.resize(selection_preview_frame, (360, 203), interpolation=cv2.INTER_CUBIC)
    x = max(10, width - 380)
    y = max(330, height - 500)
    y = min(y, height - 225)
    selection_preview_rect = (x, y, x + 360, y + 203)

    cv2.rectangle(frame, (x - 3, y - 28), (x + 363, y + 206), (15, 15, 15), -1)
    frame[y:y + 203, x:x + 360] = preview
    cv2.rectangle(frame, (x, y), (x + 359, y + 202), (0, 255, 255), 2)
    cv2.putText(frame, "TARGET SELECTION PREVIEW - 3x", (x + 5, y - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 255, 255), 1, cv2.LINE_AA)


def draw_telephoto_overlay(frame, tele_frame, zoom):
    global telephoto_ui_rect
    height, width = frame.shape[:2]
    effective_h_fov = H_FOV / zoom
    effective_v_fov = V_FOV / zoom
    box_width = max(2, int(width * TELE_H_FOV / effective_h_fov))
    box_height = max(2, int(height * TELE_V_FOV / effective_v_fov))
    center_x = width // 2 + int(round(TELE_BORESIGHT_OFFSET_X * zoom))
    center_y = height // 2 + int(round(TELE_BORESIGHT_OFFSET_Y * zoom))
    left = center_x - box_width // 2
    top = center_y - box_height // 2
    right = left + box_width
    bottom = top + box_height

    cv2.rectangle(frame, (left, top), (right, bottom), (255, 255, 0), 2)
    cv2.putText(frame, "TELE FOV (EST.)", (left, max(22, top - 8)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 0), 1, cv2.LINE_AA)

    inset_width = max(240, int(width * 0.25))
    inset_height = int(inset_width * 9 / 16)
    margin = max(12, int(width * 0.015))
    inset_x = width - inset_width - margin
    inset_y = margin
    telephoto_ui_rect = (inset_x, inset_y, inset_x + inset_width, inset_y + inset_height)

    if tele_frame is not None:
        inset = cv2.resize(tele_frame, (inset_width, inset_height), interpolation=cv2.INTER_AREA)
    else:
        inset = cv2.resize(frame, (inset_width, inset_height), interpolation=cv2.INTER_AREA)
        cv2.rectangle(inset, (0, 0), (inset_width - 1, inset_height - 1), (0, 0, 180), -1)
        cv2.putText(inset, "TELEPHOTO OFFLINE", (15, inset_height // 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)

    cv2.rectangle(frame, (inset_x - 3, inset_y - 3),
                  (inset_x + inset_width + 3, inset_y + inset_height + 27), (15, 15, 15), -1)
    frame[inset_y:inset_y + inset_height, inset_x:inset_x + inset_width] = inset
    cv2.rectangle(frame, (inset_x, inset_y),
                  (inset_x + inset_width, inset_y + inset_height), (255, 255, 0), 2)
    cv2.putText(frame, "TELEPHOTO", (inset_x + 8, inset_y + inset_height + 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)


def create_tracker():
    if hasattr(cv2, "TrackerCSRT_create"):
        return cv2.TrackerCSRT_create()
    return cv2.legacy.TrackerCSRT_create()


def estimate_object_box(frame, center_x, center_y):
    frame_h, frame_w = frame.shape[:2]
    half_search = AUTO_BOX_SEARCH_SIZE // 2
    roi_left = max(0, center_x - half_search)
    roi_top = max(0, center_y - half_search)
    roi_right = min(frame_w, center_x + half_search + 1)
    roi_bottom = min(frame_h, center_y + half_search + 1)
    roi = frame[roi_top:roi_bottom, roi_left:roi_right]
    local_x = center_x - roi_left
    local_y = center_y - roi_top

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    median = float(cv2.medianBlur(gray, 5).mean())
    lower = int(max(15, 0.55 * median))
    upper = int(min(220, max(lower + 25, 1.35 * median)))
    edges = cv2.Canny(gray, lower, upper)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    candidates = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < AUTO_BOX_MIN_AREA:
            continue
        bx, by, bw, bh = cv2.boundingRect(contour)
        if bw < 5 or bh < 5 or bw > AUTO_BOX_MAX_SIZE or bh > AUTO_BOX_MAX_SIZE:
            continue
        if cv2.pointPolygonTest(contour, (float(local_x), float(local_y)), False) < 0:
            continue
        candidates.append((area, bx, by, bw, bh))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        _, bx, by, bw, bh = candidates[0]
        pad_x = max(4, int(bw * AUTO_BOX_PADDING))
        pad_y = max(4, int(bh * AUTO_BOX_PADDING))
        left = max(0, roi_left + bx - pad_x)
        top = max(0, roi_top + by - pad_y)
        right = min(frame_w, roi_left + bx + bw + pad_x)
        bottom = min(frame_h, roi_top + by + bh + pad_y)
        if right - left >= 12 and bottom - top >= 12:
            return left, top, right - left, bottom - top, "edge contour"

    half = BOX_SIZE // 2
    left = max(0, center_x - half)
    top = max(0, center_y - half)
    right = min(frame_w, left + BOX_SIZE)
    bottom = min(frame_h, top + BOX_SIZE)
    left = max(0, right - BOX_SIZE)
    top = max(0, bottom - BOX_SIZE)
    return left, top, right - left, bottom - top, "50x50 fallback"


def check_target_appearance(frame, box):
    if target_template is None:
        return 1.0
    x, y, w, h = [int(v) for v in box]
    frame_h, frame_w = frame.shape[:2]
    left, top = max(0, x), max(0, y)
    right, bottom = min(frame_w, x + w), min(frame_h, y + h)
    if right - left < 4 or bottom - top < 4:
        return -1.0
    patch_gray = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
    template_h, template_w = target_template.shape[:2]
    patch_gray = cv2.resize(patch_gray, (template_w, template_h), interpolation=cv2.INTER_AREA)
    patch_gray = cv2.GaussianBlur(patch_gray, (3, 3), 0)
    template_gray = cv2.GaussianBlur(target_template, (3, 3), 0)
    if float(patch_gray.std()) < 3.0 or float(template_gray.std()) < 3.0:
        return -1.0
    result = cv2.matchTemplate(patch_gray, template_gray, cv2.TM_CCOEFF_NORMED)
    return float(result[0, 0])


def predicted_target_center(now=None):
    """Estimate a short-horizon target position from recent measured centers."""
    if not predictive_enabled or len(motion_samples) < 3:
        return None
    now = time.monotonic() if now is None else now
    t0, x0, y0 = motion_samples[0]
    t1, x1, y1 = motion_samples[-1]
    elapsed = t1 - t0
    if elapsed < 0.06 or elapsed > 0.8:
        return None
    vx = (x1 - x0) / elapsed
    vy = (y1 - y0) / elapsed
    speed = math.hypot(vx, vy)
    if speed > PREDICTION_MAX_SPEED:
        scale = PREDICTION_MAX_SPEED / speed
        vx *= scale
        vy *= scale
    # Avoid extrapolating from stale measurements after a dropped frame.
    age = max(0.0, min(0.25, now - t1))
    horizon = PREDICTION_HORIZON + age
    dx = max(-PREDICTION_MAX_OFFSET, min(PREDICTION_MAX_OFFSET, vx * horizon))
    dy = max(-PREDICTION_MAX_OFFSET, min(PREDICTION_MAX_OFFSET, vy * horizon))
    return int(round(x1 + dx)), int(round(y1 + dy))

def predicted_centering_offset(target_dx, target_dy):
    """Predict target offset for automatic centering using recent motion."""

    if not AUTO_PREDICTION_ENABLED or len(motion_samples) < 3:
        return target_dx, target_dy

    t0, x0, y0 = motion_samples[0]
    t1, x1, y1 = motion_samples[-1]

    elapsed = t1 - t0

    if elapsed < 0.06 or elapsed > 0.8:
        return target_dx, target_dy

    vx = (x1 - x0) / elapsed
    vy = (y1 - y0) / elapsed

    speed = math.hypot(vx, vy)

    if speed > PREDICTION_MAX_SPEED:
        scale = PREDICTION_MAX_SPEED / speed
        vx *= scale
        vy *= scale

    predict_x = max(
        -AUTO_PREDICTION_MAX_OFFSET,
        min(AUTO_PREDICTION_MAX_OFFSET, vx * AUTO_PREDICTION_HORIZON_X)
    )

    predict_y = max(
        -AUTO_PREDICTION_MAX_OFFSET,
        min(AUTO_PREDICTION_MAX_OFFSET, vy * AUTO_PREDICTION_HORIZON_Y)
    )

    print(
        f"PREDICT: measured=({target_dx:+d},{target_dy:+d}) "
        f"velocity=({vx:+.1f},{vy:+.1f}) px/s "
        f"correction=({predict_x:+.1f},{predict_y:+.1f}) "
        f"predicted=({target_dx + predict_x:+.1f},"
        f"{target_dy + predict_y:+.1f})"
    )

    return (
        int(round(target_dx + predict_x)),
        int(round(target_dy + predict_y))
    )
    
def attempt_reacquire(frame):
    global tracker, target_template, last_good_box
    if target_template is None or last_good_box is None:
        return False, None, 0.0
    frame_h, frame_w = frame.shape[:2]
    x, y, w, h = last_good_box
    search_center = predicted_target_center() if predictive_enabled else None
    if search_center is None:
        search_cx, search_cy = x + w // 2, y + h // 2
    else:
        search_cx, search_cy = search_center
    radius = max(RECOVERY_MIN_SEARCH, int(max(w, h) * RECOVERY_SEARCH_SCALE))
    left = max(0, search_cx - radius)
    top = max(0, search_cy - radius)
    right = min(frame_w, search_cx + radius)
    bottom = min(frame_h, search_cy + radius)
    search = frame[top:bottom, left:right]
    th, tw = target_template.shape[:2]
    if search.shape[0] < th or search.shape[1] < tw:
        return False, None, 0.0
    search_gray = cv2.cvtColor(search, cv2.COLOR_BGR2GRAY)
    result = cv2.matchTemplate(search_gray, target_template, cv2.TM_CCOEFF_NORMED)
    _, max_score, _, max_location = cv2.minMaxLoc(result)
    if max_score < RECOVERY_MATCH_THRESHOLD:
        return False, None, float(max_score)
    new_x, new_y = left + max_location[0], top + max_location[1]
    new_box = (new_x, new_y, tw, th)
    tracker = create_tracker()
    tracker.init(frame, new_box)
    last_good_box = new_box
    print(f"TARGET REACQUIRED: match score {max_score:.2f} at ({new_x}, {new_y}).")
    return True, new_box, float(max_score)


def reset_motion_detection_history(clear_candidates=True):
    """Forget frame differencing and optionally discard candidate tracks."""
    global motion_previous_gray, motion_candidates, motion_candidate_ui_rects
    motion_previous_gray = None
    motion_candidate_ui_rects = []
    if clear_candidates:
        motion_candidates.clear()

def update_motion_candidates(frame):
    """Find persistent moving blobs while the gimbal is stationary.

    Components are matched by proximity across frames. A candidate is shown
    only after appearing in at least 9 of its most recent 12 observations.
    """
    global motion_previous_gray, motion_candidates, motion_next_candidate_id
    global motion_last_gimbal_motion, motion_detection_enabled

    now = time.monotonic()

    # Auto-center is a mode-level lockout, even when already centered and no
    # motor command is currently active.
    if auto_enabled:
        if motion_detection_enabled:
            motion_detection_enabled = False
            print("Motion detection disabled because automatic centering is enabled.")
        reset_motion_detection_history()
        return []

    gimbal_moving = active_direction is not None or auto_motor_active
    if gimbal_moving:
        motion_last_gimbal_motion = now
        reset_motion_detection_history()
        return []

    # Let vibration and residual optical motion settle after manual movement.
    if now - motion_last_gimbal_motion < MOTION_GIMBAL_SETTLE_TIME:
        reset_motion_detection_history()
        return []

    if not motion_detection_enabled:
        reset_motion_detection_history()
        return []

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if motion_previous_gray is None or motion_previous_gray.shape != gray.shape:
        motion_previous_gray = gray
        return []

    difference = cv2.absdiff(gray, motion_previous_gray)
    motion_previous_gray = gray
    _, mask = cv2.threshold(difference, MOTION_DIFF_THRESHOLD, 255, cv2.THRESH_BINARY)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)

    detections = []
    for component_index in range(1, count):
        x, y, w, h, area = [int(v) for v in stats[component_index]]
        if area < MOTION_MIN_COMPONENT_AREA or area > MOTION_MAX_COMPONENT_AREA:
            continue
        if w < 1 or h < 1 or w > MOTION_MAX_COMPONENT_DIMENSION or h > MOTION_MAX_COMPONENT_DIMENSION:
            continue
        cx, cy = centroids[component_index]
        detections.append((float(cx), float(cy), (x, y, w, h), area))

    detections.sort(key=lambda item: item[3], reverse=True)
    detections = detections[:40]

    # Group fragments only after the raw component list is capped at 40.
    # This keeps the proximity work strictly bounded (at most 40 detections).
    clusters = []
    for detection in detections:
        pending = detection
        changed = True
        while changed:
            changed = False
            px, py, (bx, by, bw, bh), barea = pending
            for index, existing in enumerate(clusters):
                ex, ey, (x, y, w, h), area = existing
                gap_x = max(0, x - (bx + bw), bx - (x + w))
                gap_y = max(0, y - (by + bh), by - (y + h))
                if math.hypot(gap_x, gap_y) > MOTION_CLUSTER_GAP:
                    continue
                nx1, ny1 = min(bx, x), min(by, y)
                nx2, ny2 = max(bx + bw, x + w), max(by + bh, y + h)
                nw, nh = nx2 - nx1, ny2 - ny1
                if nw > MOTION_CLUSTER_MAX_DIMENSION or nh > MOTION_CLUSTER_MAX_DIMENSION:
                    continue
                total_area = max(1, barea + area)
                ncx = (px * barea + ex * area) / total_area
                ncy = (py * barea + ey * area) / total_area
                pending = (ncx, ncy, (nx1, ny1, nw, nh), total_area)
                clusters.pop(index)
                changed = True
                break
        clusters.append(pending)
    detections = clusters

    for candidate in motion_candidates:
        candidate["hits"].append(False)

    unmatched = set(range(len(motion_candidates)))
    for cx, cy, bbox, area in detections:
        best_index = None
        best_distance = float("inf")
        for index in unmatched:
            candidate = motion_candidates[index]
            distance = math.hypot(cx - candidate["cx"], cy - candidate["cy"])
            old_w, old_h = candidate["bbox"][2:]
            match_radius = max(18.0, 1.5 * max(old_w, old_h, bbox[2], bbox[3]))
            if distance <= match_radius and distance < best_distance:
                best_index = index
                best_distance = distance
        if best_index is None:
            motion_candidates.append({
                "id": motion_next_candidate_id,
                "cx": cx, "cy": cy, "bbox": bbox, "area": area,
                "hits": deque([True], maxlen=MOTION_HISTORY_LENGTH),
                "last_seen": now,
            })
            motion_next_candidate_id += 1
        else:
            candidate = motion_candidates[best_index]
            unmatched.remove(best_index)
            # Smooth the center as well as the dimensions. The centroid of a
            # frame-difference blob can jump as individual edge pixels appear
            # and disappear, even when the object moves smoothly.
            position_alpha = MOTION_BOX_POSITION_SMOOTHING
            smooth_cx = (1.0 - position_alpha) * candidate["cx"] + position_alpha * cx
            smooth_cy = (1.0 - position_alpha) * candidate["cy"] + position_alpha * cy
            old_x, old_y, old_w, old_h = candidate["bbox"]
            new_x, new_y, new_w, new_h = bbox
            # Expand moderately when needed, but contract much more slowly.
            # This prevents the outline from pulsing with changing motion edges.
            alpha_w = (MOTION_BOX_GROW_SMOOTHING if new_w > old_w
                       else MOTION_BOX_SHRINK_SMOOTHING)
            alpha_h = (MOTION_BOX_GROW_SMOOTHING if new_h > old_h
                       else MOTION_BOX_SHRINK_SMOOTHING)
            smooth_w = max(1, int(round((1.0 - alpha_w) * old_w + alpha_w * new_w)))
            smooth_h = max(1, int(round((1.0 - alpha_h) * old_h + alpha_h * new_h)))
            smooth_x = int(round(smooth_cx - smooth_w / 2.0))
            smooth_y = int(round(smooth_cy - smooth_h / 2.0))
            candidate["cx"] = smooth_cx
            candidate["cy"] = smooth_cy
            candidate["bbox"] = (smooth_x, smooth_y, smooth_w, smooth_h)
            candidate["area"] = area
            candidate["hits"][-1] = True
            candidate["last_seen"] = now

    motion_candidates[:] = [
        candidate for candidate in motion_candidates
        if now - candidate["last_seen"] <= MOTION_CANDIDATE_RETENTION
    ]
    # Bound internal state in busy/noisy scenes as well as the displayed list.
    if len(motion_candidates) > 80:
        motion_candidates.sort(key=lambda c: (sum(c["hits"]), c["last_seen"]), reverse=True)
        del motion_candidates[80:]

    visible = [c for c in motion_candidates
               if sum(c["hits"]) >= MOTION_PERSISTENCE_FRAMES]
    visible.sort(key=lambda c: (sum(c["hits"]), c["area"]), reverse=True)
    return visible[:MOTION_MAX_VISIBLE_CANDIDATES]

def draw_motion_detection_control(frame):
    """Draw the clickable motion-detection toggle."""
    global motion_detection_ui_rect
    x, y, width, height = 25, 455, 245, 42
    motion_detection_ui_rect = (x, y, x + width, y + height)
    enabled = motion_detection_enabled and not auto_enabled
    color = (0, 105, 0) if enabled else (65, 65, 65)
    cv2.rectangle(frame, (x, y), (x + width, y + height), color, -1)
    cv2.rectangle(frame, (x, y), (x + width, y + height), (235, 235, 235), 1)
    label = "MOTION FINDER: ON" if enabled else "MOTION FINDER: OFF"
    cv2.putText(frame, label, (x + 10, y + 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)

def draw_motion_candidates(frame, candidates, source_frame=None):
    """Draw numbered candidate boxes and adjacent enlarged image chips."""
    global motion_candidate_ui_rects
    motion_candidate_ui_rects = []
    frame_h, frame_w = frame.shape[:2]
    source_frame = frame if source_frame is None else source_frame
    for display_number, candidate in enumerate(candidates, start=1):
        x, y, w, h = candidate["bbox"]
        cx, cy = int(round(candidate["cx"])), int(round(candidate["cy"]))
        pad = max(2, int(round(max(w, h) * 0.10)))
        left, top = max(0, x - pad), max(0, y - pad)
        right, bottom = min(frame_w, x + w + pad), min(frame_h, y + h + pad)
        cv2.rectangle(frame, (left, top), (right, bottom), (0, 165, 255), 2)
        cv2.putText(frame, str(display_number), (left, max(18, top - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 165, 255), 2, cv2.LINE_AA)

        chip_source_size = max(24, min(64, max(w, h) * 4))
        half = chip_source_size // 2
        crop_left = max(0, min(frame_w - 1, cx - half))
        crop_top = max(0, min(frame_h - 1, cy - half))
        crop_right = min(frame_w, crop_left + chip_source_size)
        crop_bottom = min(frame_h, crop_top + chip_source_size)
        crop = source_frame[crop_top:crop_bottom, crop_left:crop_right]
        if crop.size == 0:
            continue
        chip_size = 72
        chip = cv2.resize(crop, (chip_size, chip_size), interpolation=cv2.INTER_NEAREST)
        chip_x = right + 8
        if chip_x + chip_size >= frame_w:
            chip_x = left - chip_size - 8
        chip_x = max(0, min(frame_w - chip_size, chip_x))
        chip_y = max(0, min(frame_h - chip_size, cy - chip_size // 2))
        frame[chip_y:chip_y + chip_size, chip_x:chip_x + chip_size] = chip
        cv2.rectangle(frame, (chip_x, chip_y), (chip_x + chip_size, chip_y + chip_size),
                      (0, 165, 255), 2)
        cv2.putText(frame, str(display_number), (chip_x + 3, chip_y + 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 165, 255), 1, cv2.LINE_AA)
        motion_candidate_ui_rects.append({
            "id": candidate["id"],
            "box": (left, top, right, bottom),
            "chip": (chip_x, chip_y, chip_x + chip_size, chip_y + chip_size),
        })

def motion_candidate_selection_box(frame, candidate):
    """Build a padded CSRT initialization region around a tiny motion blob."""
    frame_h, frame_w = frame.shape[:2]
    x, y, w, h = candidate["bbox"]
    cx, cy = int(round(candidate["cx"])), int(round(candidate["cy"]))
    box_w = max(20, min(72, int(round(max(w, 4) * 3.0))))
    box_h = max(20, min(72, int(round(max(h, 4) * 3.0))))
    left = max(0, min(frame_w - box_w, cx - box_w // 2))
    top = max(0, min(frame_h - box_h, cy - box_h // 2))
    return left, top, min(box_w, frame_w - left), min(box_h, frame_h - top), "motion candidate"

def build_recording_commands(choice, timestamp):
    """Build one independent FFmpeg command per selected camera.

    Each stream keeps its native RTSP timestamps. Independent processes avoid
    the timestamp rewriting and multi-input scheduling that hurt BOTH mode.
    """
    if not shutil.which("ffmpeg") and FFMPEG_PATH == "ffmpeg":
        raise RuntimeError("FFmpeg was not found on PATH.")

    selected = []
    if choice in ("WIDE", "BOTH"):
        selected.append(("WIDE", RTSP_URL))
    if choice in ("NARROW", "BOTH"):
        selected.append(("NARROW", TELE_RTSP_URL))

    os.makedirs(RECORDINGS_DIR, exist_ok=True)
    jobs = []
    for label, url in selected:
        output_path = os.path.join(RECORDINGS_DIR, f"{timestamp}_{label}.mp4")
        command = [
            FFMPEG_PATH,
            "-hide_banner", "-loglevel", "warning", "-y",
            "-rtsp_transport", "tcp",
            "-i", url,
            "-map", "0:v:0",
            "-c:v", "copy",
            "-an",
            "-movflags", "+faststart",
            output_path
        ]
        jobs.append((command, output_path))
    return jobs


def _finish_ffmpeg_process(process, send_quit=True):
    """Ask FFmpeg to finalize its MP4, then force-stop only if necessary."""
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


def start_recording():
    """Start FFmpeg in the background so tracking never waits for startup."""
    global recording_starting, recording_start_thread, recording_error
    if recording_processes or recording_starting:
        return

    recording_starting = True
    recording_error = None
    recording_start_thread = threading.Thread(
        target=_start_recording_worker,
        name="RecordingStartup",
        daemon=True
    )
    recording_start_thread.start()



def _start_recording_worker():
    """Launch and validate selected FFmpeg streams away from the tracking loop."""
    global recording_processes, recording_started_at, recording_files
    global recording_error, recording_starting

    choice = recording_choices[recording_choice_index]
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    launched = []
    outputs = []
    try:
        jobs = build_recording_commands(choice, timestamp)
        print("Starting independent recording process(es):", choice)

        # Launch every selected camera before checking startup, minimizing the
        # start-time difference between the wide and narrow recordings.
        for command, output_path in jobs:
            print("FFmpeg command:", subprocess.list2cmdline(command))
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=None,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            launched.append(process)
            outputs.append(output_path)

        # Keep the existing startup validation, but do not block video/tracking.
        time.sleep(0.8)
        failed = [process for process in launched if process.poll() is not None]
        if failed:
            codes = [process.returncode for process in failed]
            raise RuntimeError(f"FFmpeg exited during startup (code(s) {codes}). Check the console output.")

        recording_started_at = time.time()
        recording_files = outputs
        recording_error = None
        recording_processes = launched
        print("RECORDING:")
        for path in outputs:
            print("  ", path)
    except Exception as error:
        for process in launched:
            _finish_ffmpeg_process(process)
        recording_processes = []
        recording_started_at = None
        recording_files = []
        recording_error = str(error)
        print("Could not start recording:", error)
    finally:
        recording_starting = False

def stop_recording():
    global recording_processes, recording_started_at, recording_files
    if not recording_processes:
        return

    processes = list(recording_processes)
    print("Stopping recording and finalizing MP4 file(s)...")
    # Send quit to all FFmpeg instances first, then wait for each to finish.
    for process in processes:
        if process.poll() is None and process.stdin:
            try:
                process.stdin.write(b"q\n")
                process.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
    for process in processes:
        _finish_ffmpeg_process(process, send_quit=False)

    recording_processes = []
    recording_started_at = None
    print("Recording stopped. Files:")
    for path in recording_files:
        if os.path.exists(path):
            print(f"  {path} ({os.path.getsize(path) / (1024 * 1024):.1f} MB)")
        else:
            print("  WARNING: output file not found:", path)
    recording_files = []


def recording_is_active():
    global recording_processes, recording_started_at
    if recording_starting:
        return False
    if not recording_processes:
        return False

    failed = [process for process in recording_processes if process.poll() is not None]
    if failed:
        codes = [process.returncode for process in failed]
        print(f"FFmpeg recording process exited unexpectedly (code(s) {codes}). Stopping remaining stream(s).")
        stop_recording()
        return False
    return True



def draw_recording_controls(frame):
    """Draw clickable source selector and record/stop button; return hitboxes."""
    global recording_ui_rects
    height, width = frame.shape[:2]
    x = 25
    y = max(260, height - 225)
    box_h = 42
    selector_w = 190
    button_w = 150
    gap = 12

    # Panel background, separate from tracker symbology.
    panel_w = selector_w + gap + button_w + 24
    panel_h = 88
    cv2.rectangle(frame, (x - 8, y - 8), (x + panel_w, y + panel_h), (20, 20, 20), -1)

    selector = (x, y, x + selector_w, y + box_h)
    button_x = x + selector_w + gap
    button = (button_x, y, button_x + button_w, y + box_h)
    choice = recording_choices[recording_choice_index]

    cv2.rectangle(frame, (selector[0], selector[1]), (selector[2], selector[3]), (90, 90, 90), -1)
    cv2.rectangle(frame, (selector[0], selector[1]), (selector[2], selector[3]), (220, 220, 220), 1)
    cv2.putText(frame, f"RECORD: {choice}  v", (selector[0] + 10, selector[1] + 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)

    active = recording_is_active()
    starting = recording_starting
    button_color = (0, 125, 180) if starting else ((0, 0, 180) if active else (0, 125, 0))
    button_label = "STARTING..." if starting else ("STOP" if active else "RECORD")
    cv2.rectangle(frame, (button[0], button[1]), (button[2], button[3]), button_color, -1)
    cv2.rectangle(frame, (button[0], button[1]), (button[2], button[3]), (240, 240, 240), 1)
    label_size = cv2.getTextSize(button_label, cv2.FONT_HERSHEY_SIMPLEX, 0.75, 2)[0]
    label_x = button[0] + (button_w - label_size[0]) // 2
    cv2.putText(frame, button_label, (label_x, button[1] + 29),
                cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2, cv2.LINE_AA)

    if starting:
        cv2.putText(frame, "STARTING RECORDING...", (x, y + 68), cv2.FONT_HERSHEY_SIMPLEX,
                    0.58, (0, 200, 255), 2, cv2.LINE_AA)
    elif active and recording_started_at is not None:
        elapsed = int(time.time() - recording_started_at)
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        timer_text = f"RECORDING  {hours:02d}:{minutes:02d}:{seconds:02d}"
        cv2.putText(frame, timer_text, (x, y + 68), cv2.FONT_HERSHEY_SIMPLEX,
                    0.58, (0, 80, 255), 2, cv2.LINE_AA)
    elif recording_error:
        cv2.putText(frame, "RECORD ERROR - SEE CONSOLE", (x, y + 68),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 100, 255), 1, cv2.LINE_AA)
    else:
        cv2.putText(frame, "Click source to change; click RECORD to start", (x, y + 68),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, (220, 220, 220), 1, cv2.LINE_AA)

    recording_ui_rects = {"selector": selector, "button": button}


def battery_listener():
    """Receive battery percentages forwarded by the JavaScript controller."""
    global battery_percentage

    battery_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    try:
        battery_socket.bind((BATTERY_HOST, BATTERY_PORT))
        battery_socket.settimeout(0.5)

        print(f"Battery listener active on localhost:{BATTERY_PORT}")

        while running:
            try:
                data, _ = battery_socket.recvfrom(1024)
                message = json.loads(data.decode("utf-8"))

                if message.get("action") != "battery":
                    continue

                level = int(message.get("level", -1))

                if 0 <= level <= 100:
                    with battery_lock:
                        battery_percentage = level

            except socket.timeout:
                continue

            except (ValueError, TypeError, json.JSONDecodeError) as error:
                print("Invalid battery update:", error)

    except OSError as error:
        if running:
            print("Battery listener error:", error)

    finally:
        battery_socket.close()
     
def draw_battery_indicator(frame):
    with battery_lock:
        level = battery_percentage

    if level is None:
        label = "BATTERY: WAITING"
        color = (0, 190, 255)
    else:
        label = f"BATTERY: {level}%"

        if level <= 15:
            color = (0, 0, 255)
        elif level <= 30:
            color = (0, 190, 255)
        else:
            color = (0, 220, 0)

    x, y = 245, 385
    text_size = cv2.getTextSize(
        label, cv2.FONT_HERSHEY_SIMPLEX, 0.58, 1
    )[0]

    cv2.rectangle(
        frame,
        (x - 7, y - text_size[1] - 7),
        (x + text_size[0] + 7, y + 7),
        (20, 20, 20),
        -1
    )

    cv2.putText(
        frame, label, (x, y),
        cv2.FONT_HERSHEY_SIMPLEX, 0.58, color, 1, cv2.LINE_AA
    )
    
def mouse_callback(event, x, y, flags, userdata):
    global tracker, tracking, status
    global target_template, last_good_box, lost_since, recovery_score
    global appearance_failures, recording_choice_index
    global tracking_confidence, tracking_history, motion_samples
    global zoom_ui_rect, telephoto_ui_rect, box_size_ui_rect, selection_preview_rect
    global selection_preview_frame, selection_preview_until
    global auto_enabled, motion_detection_enabled
    global panorama_mode, panorama_dragging, panorama_start, panorama_rect, panorama_mouse

    if panorama_mode and panorama_sequence_state in ("STITCHED", "STITCHED_PARTIAL"):
        global panorama_crop_rect, panorama_crop_drag_start, panorama_crop_dragging
        if panorama_review_image is None:
            return
        ox, oy = panorama_crop_display_offset
        dw, dh = panorama_crop_display_size
        if dw <= 0 or dh <= 0:
            return
        px = int(round((x - ox) / panorama_crop_display_scale))
        py = int(round((y - oy) / panorama_crop_display_scale))
        ih, iw = panorama_review_image.shape[:2]
        px = max(0, min(iw - 1, px))
        py = max(0, min(ih - 1, py))
        inside = ox <= x < ox + dw and oy <= y < oy + dh
        if event == cv2.EVENT_LBUTTONDOWN and inside:
            panorama_crop_dragging = True
            panorama_crop_drag_start = (px, py)
            panorama_crop_rect = (px, py, px, py)
        elif event == cv2.EVENT_MOUSEMOVE and panorama_crop_dragging:
            x0, y0 = panorama_crop_drag_start
            panorama_crop_rect = (min(x0, px), min(y0, py), max(x0, px), max(y0, py))
        elif event == cv2.EVENT_LBUTTONUP and panorama_crop_dragging:
            panorama_crop_dragging = False
            x0, y0 = panorama_crop_drag_start
            rect = (min(x0, px), min(y0, py), max(x0, px), max(y0, py))
            if rect[2] - rect[0] >= 20 and rect[3] - rect[1] >= 20:
                panorama_crop_rect = rect
        return

    if panorama_mode:
        if displayed_frame is None:
            return
        px = max(0, min(displayed_frame.shape[1] - 1, int(x * display_scale_x)))
        py = max(0, min(displayed_frame.shape[0] - 1, int(y * display_scale_y)))
        if event == cv2.EVENT_LBUTTONDOWN and panorama_done.is_set():
            panorama_dragging = True
            panorama_start = (px, py)
            panorama_mouse = (px, py)
            panorama_rect = None
            panorama_master_rect = None
            panorama_scene_transform = np.eye(3, dtype=np.float64)
        elif event == cv2.EVENT_MOUSEMOVE and panorama_dragging:
            panorama_mouse = (px, py)
            x0, y0 = panorama_start
            panorama_rect = (min(x0, px), min(y0, py), max(x0, px), max(y0, py))
        elif event == cv2.EVENT_LBUTTONUP and panorama_dragging:
            panorama_dragging = False
            panorama_mouse = (px, py)
            x0, y0 = panorama_start
            rect = (min(x0, px), min(y0, py), max(x0, px), max(y0, py))
            panorama_rect = rect if rect[2] - rect[0] >= 35 and rect[3] - rect[1] >= 35 else None
            panorama_master_rect = tuple(panorama_rect) if panorama_rect else None
            panorama_scene_transform = np.eye(3, dtype=np.float64)
        return

    if event != cv2.EVENT_LBUTTONDOWN or displayed_frame is None:
        return

    frame = displayed_frame.copy()
    frame_x = int(x * display_scale_x)
    frame_y = int(y * display_scale_y)
    frame_x = max(0, min(frame.shape[1] - 1, frame_x))
    frame_y = max(0, min(frame.shape[0] - 1, frame_y))

    # Clicking either a candidate outline or its magnified chip selects that candidate.
    selected_candidate = None
    if motion_detection_enabled and not auto_enabled:
        for hit in motion_candidate_ui_rects:
            for rect_name in ("box", "chip"):
                rect = hit[rect_name]
                if rect[0] <= frame_x <= rect[2] and rect[1] <= frame_y <= rect[3]:
                    selected_candidate = next((c for c in motion_candidates if c["id"] == hit["id"]), None)
                    break
            if selected_candidate is not None:
                break

    # Ignore clicks on the telephoto picture-in-picture window.
    if telephoto_ui_rect and telephoto_ui_rect[0] <= frame_x <= telephoto_ui_rect[2] and telephoto_ui_rect[1] <= frame_y <= telephoto_ui_rect[3]:
        return

    if selection_preview_rect and selection_preview_rect[0] <= frame_x <= selection_preview_rect[2] and selection_preview_rect[1] <= frame_y <= selection_preview_rect[3]:
        return

    # The motion-finder toggle has priority over target selection.
    if motion_detection_ui_rect and motion_detection_ui_rect[0] <= frame_x <= motion_detection_ui_rect[2] and motion_detection_ui_rect[1] <= frame_y <= motion_detection_ui_rect[3]:
        if auto_enabled:
            print("Disable automatic centering before enabling motion detection.")
        else:
            motion_detection_enabled = not motion_detection_enabled
            reset_motion_detection_history()
            print("Motion detection " + ("ENABLED" if motion_detection_enabled else "DISABLED"))
        return

    # The on-screen zoom control cycles 1x -> 2x -> 4x.
    if zoom_ui_rect and zoom_ui_rect[0] <= frame_x <= zoom_ui_rect[2] and zoom_ui_rect[1] <= frame_y <= zoom_ui_rect[3]:
        cycle_zoom()
        return

    if box_size_ui_rect and box_size_ui_rect[0] <= frame_x <= box_size_ui_rect[2] and box_size_ui_rect[1] <= frame_y <= box_size_ui_rect[3]:
        cycle_box_size_mode()
        return

    # Recording controls get first priority so they never select a target.
    selector = recording_ui_rects.get("selector")
    button = recording_ui_rects.get("button")
    if selector and selector[0] <= frame_x <= selector[2] and selector[1] <= frame_y <= selector[3]:
        if recording_starting or recording_is_active():
            print("Stop the current recording before changing the source selection.")
        else:
            recording_choice_index = (recording_choice_index + 1) % len(recording_choices)
            print("Recording selection:", recording_choices[recording_choice_index])
        return
    if button and button[0] <= frame_x <= button[2] and button[1] <= frame_y <= button[3]:
        if recording_starting:
            print("Recording startup is still in progress.")
        elif recording_is_active():
            stop_recording()
        else:
            start_recording()
        return

    candidate_box = None
    if selected_candidate is not None:
        motion_detection_enabled = False
        reset_motion_detection_history()
        frame_x = int(round(selected_candidate["cx"]))
        frame_y = int(round(selected_candidate["cy"]))
        candidate_box = motion_candidate_selection_box(frame, selected_candidate)
        print(f"Motion candidate {selected_candidate['id']} selected; motion detection disabled.")

    # A newly selected target invalidates the old target's motor/settling state.
    # Keep auto mode enabled if it was enabled, but stop before tracking the new box.
    stop_motor()

    automatic_box = candidate_box if candidate_box is not None else estimate_object_box(frame, frame_x, frame_y)
    left, top, box_width, box_height, method = apply_box_size_mode(
        frame, frame_x, frame_y, automatic_box
    )

    # Save a centered crop around the click for a short magnified confirmation view.
    preview_width, preview_height = 120, 68
    crop_left = max(0, min(frame.shape[1] - preview_width, frame_x - preview_width // 2))
    crop_top = max(0, min(frame.shape[0] - preview_height, frame_y - preview_height // 2))
    preview_crop = frame[crop_top:crop_top + preview_height,
                         crop_left:crop_left + preview_width].copy()
    if preview_crop.shape[1] < preview_width or preview_crop.shape[0] < preview_height:
        preview_crop = cv2.copyMakeBorder(
            preview_crop, 0, preview_height - preview_crop.shape[0],
            0, preview_width - preview_crop.shape[1], cv2.BORDER_REPLICATE
        )
    selection_preview_frame = preview_crop
    selection_preview_until = time.time() + 3.0

    tracker = create_tracker()
    tracker.init(frame, (left, top, box_width, box_height))
    selected = frame[top:top + box_height, left:left + box_width]
    target_template = cv2.cvtColor(selected, cv2.COLOR_BGR2GRAY).copy()
    last_good_box = (left, top, box_width, box_height)
    lost_since = None
    recovery_score = 0.0
    appearance_failures = 0
    tracking_confidence = None
    tracking_history.clear()
    motion_samples.clear()
    motion_samples.append((time.monotonic(), left + box_width // 2, top + box_height // 2))
    tracking = True
    status = "TRACKING"
    print(f"Target selected using {method}: box {box_width}x{box_height} at ({left}, {top}).")





def panorama_tile_plan(rect, frame_shape, overlap=PANORAMA_OVERLAP):
    """Return telephoto tile rectangles/centers in fixed wide-frame coordinates.

    Tile dimensions use the calibrated angular FOV ratio. The +45 px boresight
    offset is applied when converting each desired telephoto image center into
    the wide-camera pointing center; it is not added to the displayed tile box.
    """
    if not rect:
        return [], (0, 0)
    h, w = frame_shape[:2]
    x1, y1, x2, y2 = rect
    tile_w = max(2.0, w * TELE_H_FOV / H_FOV)
    tile_h = max(2.0, h * TELE_V_FOV / V_FOV)
    step_x = tile_w * (1.0 - overlap)
    step_y = tile_h * (1.0 - overlap)

    def centers(lo, hi, tile, step):
        extent = max(1.0, hi - lo)
        if extent <= tile:
            return [(lo + hi) / 2.0]
        count = int(math.ceil((extent - tile) / step)) + 1
        first = lo + tile / 2.0
        last = hi - tile / 2.0
        if count <= 1:
            return [(lo + hi) / 2.0]
        return [first + i * (last - first) / (count - 1) for i in range(count)]

    xs = centers(x1, x2, tile_w, step_x)
    ys = centers(y1, y2, tile_h, step_y)
    tiles = []
    for row, cy in enumerate(ys):
        # Snake across each row to avoid returning to the same side.
        col_order = range(len(xs)) if row % 2 == 0 else range(len(xs) - 1, -1, -1)
        for col in col_order:
            cx = xs[col]
            # At this planned scene center, the required wide-camera pointing
            # center is scene center minus the existing boresight correction.
            pointing_x = cx - TELE_BORESIGHT_OFFSET_X
            pointing_y = cy - TELE_BORESIGHT_OFFSET_Y
            tile_number = len(tiles) + 1
            tiles.append((tile_number, cx, cy, tile_w, tile_h,
                          pointing_x, pointing_y))
    return tiles, (len(xs), len(ys))


def panorama_validate_plan(rect, frame_shape, tiles):
    """Check that the planned telephoto footprints cover the selection."""
    h, w = frame_shape[:2]
    if not rect or not tiles:
        return False, False, "No tile plan"

    x1, y1, x2, y2 = rect
    left = min(cx - tw / 2.0 for _, cx, cy, tw, th, px, py in tiles)
    top = min(cy - th / 2.0 for _, cx, cy, tw, th, px, py in tiles)
    right = max(cx + tw / 2.0 for _, cx, cy, tw, th, px, py in tiles)
    bottom = max(cy + th / 2.0 for _, cx, cy, tw, th, px, py in tiles)

    # Small floating-point tolerance avoids false failures from rounded math.
    covered = (left <= x1 + 0.01 and top <= y1 + 0.01
               and right >= x2 - 0.01 and bottom >= y2 - 0.01)
    within_frame = (left >= 0 and top >= 0 and right <= w and bottom <= h)
    if not covered:
        message = "WARNING: selected area is NOT fully covered"
    elif not within_frame:
        message = "WARNING: some planned tiles extend beyond the wide frame"
    else:
        message = "Coverage check PASSED: selected area fully covered"
    return covered, within_frame, message


def panorama_gray(frame):
    """Return a lightly reduced grayscale frame for robust panorama registration."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


def panorama_estimate_shift(previous_gray, current_gray, max_motion=120.0):
    """Median static-background optical flow in full-resolution wide pixels."""
    if previous_gray is None or current_gray is None:
        return None, 0
    points = cv2.goodFeaturesToTrack(
        previous_gray, maxCorners=240, qualityLevel=0.008,
        minDistance=7, blockSize=7
    )
    if points is None or len(points) < 8:
        return None, 0
    next_points, status, errors = cv2.calcOpticalFlowPyrLK(
        previous_gray, current_gray, points, None,
        winSize=(31, 31), maxLevel=4,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.02)
    )
    if next_points is None or status is None:
        return None, 0
    good = status.reshape(-1) == 1
    old_xy = points.reshape(-1, 2)[good]
    new_xy = next_points.reshape(-1, 2)[good]
    if len(old_xy) < 8:
        return None, int(len(old_xy))
    delta = (new_xy - old_xy) * 2.0  # registration images are half resolution
    lengths = np.linalg.norm(delta, axis=1)
    plausible = lengths <= max_motion
    delta = delta[plausible]
    if len(delta) < 8:
        return None, int(len(delta))
    median = np.median(delta, axis=0)
    deviations = np.linalg.norm(delta - median, axis=1)
    inliers = delta[deviations <= max(3.0, float(np.median(deviations)) * 2.5)]
    if len(inliers) < 8:
        return None, int(len(inliers))
    shift = np.median(inliers, axis=0)
    return (float(shift[0]), float(shift[1])), int(len(inliers))


def panorama_estimate_transform(previous_gray, current_gray, max_motion=45.0):
    """Estimate a robust previous-to-current scene homography in full pixels."""
    if previous_gray is None or current_gray is None:
        return None, 0, None
    points = cv2.goodFeaturesToTrack(
        previous_gray, maxCorners=500, qualityLevel=0.008,
        minDistance=6, blockSize=7
    )
    if points is None or len(points) < 16:
        return None, 0, None
    next_points, status, _ = cv2.calcOpticalFlowPyrLK(
        previous_gray, current_gray, points, None,
        winSize=(31, 31), maxLevel=4,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.02)
    )
    if next_points is None or status is None:
        return None, 0, None
    good = status.reshape(-1) == 1
    old_xy = points.reshape(-1, 2)[good] * 2.0
    new_xy = next_points.reshape(-1, 2)[good] * 2.0
    if len(old_xy) < 16:
        return None, int(len(old_xy)), None
    displacement = np.linalg.norm(new_xy - old_xy, axis=1)
    plausible = displacement <= float(max_motion)
    old_xy, new_xy = old_xy[plausible], new_xy[plausible]
    if len(old_xy) < 16:
        return None, int(len(old_xy)), None
    H, mask = cv2.findHomography(
        old_xy.reshape(-1, 1, 2), new_xy.reshape(-1, 1, 2),
        cv2.RANSAC, 3.0, maxIters=2000, confidence=0.995
    )
    if H is None or mask is None or not np.isfinite(H).all():
        return None, 0, None
    inliers = mask.reshape(-1).astype(bool)
    count = int(np.count_nonzero(inliers))
    if count < 16 or count / float(len(old_xy)) < 0.35:
        return None, count, None
    H = H.astype(np.float64)
    if abs(H[2, 2]) < 1e-9:
        return None, count, None
    H /= H[2, 2]
    projected = cv2.perspectiveTransform(
        old_xy[inliers].reshape(-1, 1, 2).astype(np.float32), H
    ).reshape(-1, 2)
    residuals = np.linalg.norm(projected - new_xy[inliers], axis=1)
    median_residual = float(np.median(residuals)) if len(residuals) else 999.0
    if median_residual > 2.5:
        return None, count, median_residual
    # Reject implausible per-frame scale, rotation, or projective distortion.
    a, b = H[0, 0], H[0, 1]
    scale = math.hypot(a, b)
    rotation = math.degrees(math.atan2(H[1, 0], H[0, 0]))
    if not (0.975 <= scale <= 1.025) or abs(rotation) > 2.0:
        return None, count, median_residual
    if max(abs(H[2, 0]), abs(H[2, 1])) > 2.0e-4:
        return None, count, median_residual
    return H, count, median_residual


def panorama_track_fixed_reference(start_gray, previous_gray, current_gray,
                                   start_points, previous_points, max_step=45.0):
    """Track the SAME landmarks from the start of a slew into the current frame.

    Unlike composing a new homography from newly detected features on every
    frame, this estimates one direct start-to-current transform. This prevents
    per-frame scale/rotation/translation errors from accumulating into grid drift.
    Points are held in half-resolution image coordinates.
    """
    if (start_gray is None or previous_gray is None or current_gray is None
            or start_points is None or previous_points is None
            or len(previous_points) < 16):
        return None, start_points, previous_points, 0, None

    next_points, status, _ = cv2.calcOpticalFlowPyrLK(
        previous_gray, current_gray, previous_points.reshape(-1, 1, 2), None,
        winSize=(31, 31), maxLevel=4,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.02)
    )
    if next_points is None or status is None:
        return None, start_points[:0], previous_points[:0], 0, None

    next_points = next_points.reshape(-1, 2)
    old_points = previous_points.reshape(-1, 2)
    origin_points = start_points.reshape(-1, 2)
    good = status.reshape(-1).astype(bool)
    step = np.linalg.norm((next_points - old_points) * 2.0, axis=1)
    good &= np.isfinite(next_points).all(axis=1) & (step <= float(max_step))
    origin_points = origin_points[good]
    next_points = next_points[good]
    if len(origin_points) < 20:
        return None, origin_points, next_points, int(len(origin_points)), None

    origin_full = origin_points * 2.0
    current_full = next_points * 2.0
    # Use the homography only to identify a robust set of matching landmarks.
    # The DWARF Mini gimbal pans/tilts; small fitted roll/scale changes are
    # mostly optical-flow noise and cause the overlay grid to creep vertically
    # as transforms are committed from tile to tile. Estimate a translation
    # from the RANSAC inliers instead, then suppress sub-2.5px cross-axis jitter.
    _, mask = cv2.findHomography(
        origin_full.reshape(-1, 1, 2), current_full.reshape(-1, 1, 2),
        cv2.RANSAC, 3.0, maxIters=3000, confidence=0.995
    )
    if mask is None:
        return None, origin_points, next_points, 0, None
    inliers = mask.reshape(-1).astype(bool)
    count = int(np.count_nonzero(inliers))
    if count < 20 or count / float(len(origin_full)) < 0.45:
        return None, origin_points, next_points, count, None

    # Keep the same broad image-coverage requirement so a small repeated
    # feature cluster cannot determine the whole panorama grid position.
    inlier_xy = origin_full[inliers]
    span_x = float(np.ptp(inlier_xy[:, 0])) if len(inlier_xy) else 0.0
    span_y = float(np.ptp(inlier_xy[:, 1])) if len(inlier_xy) else 0.0
    image_h, image_w = start_gray.shape[:2]
    if span_x < image_w * 0.18 or span_y < image_h * 0.12:
        return None, origin_points, next_points, count, None

    # Median displacement is robust to residual local parallax and avoids
    # carrying estimated rotation/scale into the next tile's master grid.
    deltas = current_full[inliers] - origin_full[inliers]
    # Preserve sub-2.5px Y motion too. Each estimate is relative to the
    # fixed pre-slew frame; zeroing small vertical changes can hide real
    # scene movement that accumulates over successive panorama tiles.
    dx, dy = np.median(deltas, axis=0)

    projected = origin_full[inliers] + np.array([dx, dy], dtype=np.float64)
    residuals = np.linalg.norm(projected - current_full[inliers], axis=1)
    median_residual = float(np.median(residuals)) if len(residuals) else 999.0
    # Translation-only fitting is intentionally less flexible than a
    # homography; tolerate modest edge parallax while rejecting bad tracking (12px median limit).
    if median_residual > 12.0:
        return None, origin_points, next_points, count, median_residual

    H = np.array([
        [1.0, 0.0, float(dx)],
        [0.0, 1.0, float(dy)],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)
    return H, origin_points, next_points, count, median_residual


def panorama_transform_point(H, x, y):
    point = np.array([[[float(x), float(y)]]], dtype=np.float64)
    result = cv2.perspectiveTransform(point, H).reshape(2)
    return float(result[0]), float(result[1])


def panorama_transform_rect(rect, H):
    x1, y1, x2, y2 = rect
    corners = np.array([[[x1, y1], [x2, y1], [x2, y2], [x1, y2]]], dtype=np.float64)
    moved = cv2.perspectiveTransform(corners, H).reshape(-1, 2)
    return (int(round(float(np.min(moved[:, 0])))),
            int(round(float(np.min(moved[:, 1])))),
            int(round(float(np.max(moved[:, 0])))),
            int(round(float(np.max(moved[:, 1])))))


def panorama_translate_plan(dx, dy, reason, announce=True):
    """Move the grid with the observed wide-scene displacement, retaining subpixels."""
    global panorama_rect, panorama_alignment_message, panorama_manual_shift_count
    global panorama_grid_shift_remainder
    if panorama_rect is None:
        return
    total_x = float(dx) + float(panorama_grid_shift_remainder[0])
    total_y = float(dy) + float(panorama_grid_shift_remainder[1])
    step_x = int(round(total_x))
    step_y = int(round(total_y))
    panorama_grid_shift_remainder[:] = (total_x - step_x, total_y - step_y)
    if step_x or step_y:
        x1, y1, x2, y2 = panorama_rect
        panorama_rect = (x1 + step_x, y1 + step_y, x2 + step_x, y2 + step_y)
        translation = np.array([[1.0, 0.0, float(step_x)],
                                [0.0, 1.0, float(step_y)],
                                [0.0, 0.0, 1.0]], dtype=np.float64)
        global panorama_scene_transform
        panorama_scene_transform = translation @ panorama_scene_transform
    if reason == "Manual correction":
        panorama_manual_shift_count += 1
    if announce:
        panorama_alignment_message = (
            f"{reason}: grid shifted X {dx:+.1f}px, Y {dy:+.1f}px"
        )
        print("PANORAMA ALIGNMENT:", panorama_alignment_message, flush=True)


def panorama_begin_slew(frame, tile_index=0):
    """Start bounded positioning, anchored to one fixed pre-move wide frame."""
    global panorama_alignment_state, panorama_slew_target, panorama_slew_shift
    global panorama_flow_previous_gray, panorama_slew_start_gray, panorama_slew_pulse_until
    global panorama_slew_start_rect, panorama_slew_transform
    global panorama_master_rect, panorama_scene_transform
    global panorama_slew_start_points, panorama_slew_track_points
    global panorama_slew_settle_until, panorama_slew_pulse_count
    global panorama_slew_final_settle_until, panorama_slew_final_settle_start_transform
    global panorama_slew_no_flow_count, panorama_slew_previous_error
    global panorama_alignment_message
    if panorama_rect is None:
        panorama_alignment_message = "Draw a selection rectangle before pressing ENTER."
        print("PANORAMA:", panorama_alignment_message)
        return
    if panorama_master_rect is None:
        panorama_master_rect = tuple(panorama_rect)
        panorama_scene_transform = np.eye(3, dtype=np.float64)
    master_tiles, _ = panorama_tile_plan(panorama_master_rect, frame.shape)
    tiles = []
    for item in master_tiles:
        number, cx, cy, tw, th, px, py = item
        tcx, tcy = panorama_transform_point(panorama_scene_transform, cx, cy)
        tpx, tpy = panorama_transform_point(panorama_scene_transform, px, py)
        tiles.append((number, tcx, tcy, tw, th, tpx, tpy))
    # Validate the user's original selection only before the first slew.
    # After tile 01, the scene plan is transformed by measured camera motion;
    # comparing those transformed footprints with the axis-aligned bounding
    # rectangle (panorama_rect) is geometrically invalid and falsely rejects
    # later tiles. Keep the immutable master plan and its tile count instead.
    if tile_index == 0:
        coverage_ok, frame_ok, coverage_message = panorama_validate_plan(
            panorama_master_rect, frame.shape, master_tiles
        )
        if not tiles or not coverage_ok or not frame_ok:
            panorama_alignment_message = "Fix the selection: " + coverage_message
            print("PANORAMA:", panorama_alignment_message, flush=True)
            return
    elif not tiles:
        print("PANORAMA: No transformed tile plan is available.", flush=True)
        return
    if tile_index < 0 or tile_index >= len(tiles):
        print(f"PANORAMA: Invalid tile index {tile_index + 1}.", flush=True)
        return
    first = tiles[tile_index]
    panorama_slew_target = (float(first[5]), float(first[6]))
    panorama_slew_start_rect = tuple(int(v) for v in panorama_rect)
    panorama_slew_shift = np.array([0.0, 0.0], dtype=np.float32)
    panorama_slew_transform = np.eye(3, dtype=np.float64)
    panorama_slew_start_gray = panorama_gray(frame)
    panorama_flow_previous_gray = panorama_slew_start_gray.copy()
    panorama_slew_start_points = cv2.goodFeaturesToTrack(
        panorama_slew_start_gray, maxCorners=700, qualityLevel=0.008,
        minDistance=6, blockSize=7
    )
    if panorama_slew_start_points is not None:
        panorama_slew_start_points = panorama_slew_start_points.reshape(-1, 2).astype(np.float32)
        panorama_slew_track_points = panorama_slew_start_points.copy()
    else:
        panorama_slew_track_points = None
    panorama_slew_pulse_until = 0.0
    panorama_slew_settle_until = 0.0
    panorama_slew_final_settle_until = 0.0
    panorama_slew_final_settle_start_transform = None
    panorama_slew_pulse_count = 0
    panorama_slew_no_flow_count = 0
    panorama_slew_previous_error = None
    panorama_alignment_state = "SLEW"
    panorama_alignment_message = f"Moving toward tile {tile_index + 1:02d}; short pulses with image feedback."
    print(
        f"PANORAMA: Starting tile {tile_index + 1:02d}/{len(tiles):02d} alignment. Target wide-frame point "
        f"X:{panorama_slew_target[0]:.1f}, Y:{panorama_slew_target[1]:.1f}.",
        flush=True
    )


def panorama_update_alignment(frame):
    """Advance a geometrically registered slew or a settled manual correction."""
    global panorama_alignment_state, panorama_flow_previous_gray, panorama_slew_start_gray, panorama_slew_shift
    global panorama_rect, panorama_slew_start_rect, panorama_slew_transform, panorama_scene_transform
    global panorama_slew_start_points, panorama_slew_track_points
    global panorama_slew_pulse_until, panorama_slew_settle_until
    global panorama_slew_final_settle_until, panorama_slew_final_settle_start_transform
    global panorama_slew_pulse_count, panorama_slew_no_flow_count
    global panorama_slew_previous_error, panorama_alignment_message
    global panorama_manual_baseline, panorama_manual_was_moving
    global panorama_manual_settle_until

    now = time.monotonic()
    current_gray = panorama_gray(frame)

    if panorama_alignment_state == "SLEW":
        # Track persistent landmarks from the fixed pre-slew frame. Estimate a
        # direct start-to-current homography each frame; do NOT compose small
        # per-frame transforms, which lets tiny scale/rotation errors accumulate.
        previous_gray = panorama_flow_previous_gray
        (direct_transform, panorama_slew_start_points, panorama_slew_track_points,
         points, flow_residual) = panorama_track_fixed_reference(
            panorama_slew_start_gray, previous_gray, current_gray,
            panorama_slew_start_points, panorama_slew_track_points, max_step=45.0
        ) if previous_gray is not None else (None, None, None, 0, None)
        panorama_flow_previous_gray = current_gray.copy()
        if direct_transform is None:
            panorama_slew_no_flow_count += 1
            if panorama_slew_no_flow_count >= 8:
                send_motor_message("stop")
                panorama_alignment_state = "SLEW_FAILED" if panorama_sequence_active else "MANUAL_READY"
                panorama_alignment_message = (
                    "Slew paused: fixed-reference scene tracking was unreliable. Use arrows to align."
                )
                panorama_manual_baseline = current_gray.copy()
                print("PANORAMA: " + panorama_alignment_message, flush=True)
                return
        else:
            panorama_slew_no_flow_count = 0
            panorama_slew_transform = direct_transform

        if panorama_slew_start_rect is not None:
            panorama_rect = panorama_transform_rect(
                panorama_slew_start_rect, panorama_slew_transform
            )

        target_x, target_y = panorama_slew_target
        current_x, current_y = panorama_transform_point(
            panorama_slew_transform, target_x, target_y
        )
        error_x = current_x - frame.shape[1] / 2.0
        error_y = current_y - frame.shape[0] / 2.0
        error = math.hypot(error_x, error_y)

        # If the stopped gimbal settles outside the deadband, resume normal
        # image-feedback positioning instead of committing an unsettled pose.
        if error > PANORAMA_SLEW_DEADBAND_PX and panorama_slew_final_settle_until > 0.0:
            panorama_slew_final_settle_until = 0.0
            panorama_slew_final_settle_start_transform = None

        if now < panorama_slew_pulse_until:
            return
        if panorama_slew_pulse_until > 0.0:
            send_motor_message("stop")
            panorama_slew_pulse_until = 0.0
            panorama_slew_settle_until = now + PANORAMA_SLEW_SETTLE_SECONDS
            return
        if now < panorama_slew_settle_until:
            return

        if error <= PANORAMA_SLEW_DEADBAND_PX:
            send_motor_message("stop")
            # Keep tracking the same fixed-reference landmarks with the motors
            # stopped. This captures any final coast/backlash before tile capture.
            if panorama_slew_final_settle_until <= 0.0:
                panorama_slew_final_settle_until = now + PANORAMA_FINAL_SETTLE_SECONDS
                panorama_slew_final_settle_start_transform = panorama_slew_transform.copy()
                panorama_alignment_message = "Position reached; verifying final gimbal settle."
                return
            if now < panorama_slew_final_settle_until:
                return
            start_transform = panorama_slew_final_settle_start_transform
            post_stop_dx = (float(panorama_slew_transform[0, 2] - start_transform[0, 2])
                            if start_transform is not None else 0.0)
            post_stop_dy = (float(panorama_slew_transform[1, 2] - start_transform[1, 2])
                            if start_transform is not None else 0.0)
            # panorama_rect has already followed the scene using the total
            # displacement from the fixed pre-slew reference. Keep that exact
            # final rectangle; applying the displacement again would double-shift it.
            final_dx = current_x - target_x
            final_dy = current_y - target_y
            rotation_deg = math.degrees(math.atan2(
                panorama_slew_transform[1, 0], panorama_slew_transform[0, 0]
            ))
            scale_factor = math.hypot(
                panorama_slew_transform[0, 0], panorama_slew_transform[1, 0]
            )
            # Commit this slew's local transform exactly once onto the immutable
            # original scene plan. Future tile centers are always derived from
            # that master plan, never from a rebuilt bounding rectangle.
            panorama_scene_transform = panorama_slew_transform @ panorama_scene_transform
            panorama_rect = panorama_transform_rect(panorama_master_rect, panorama_scene_transform)
            panorama_alignment_state = "MANUAL_READY"
            panorama_manual_baseline = current_gray.copy()
            panorama_alignment_message = (
                f"Tile {panorama_tile_index + 1:02d} positioned. Grid reference updated once after settling."
            )
            print(
                f"PANORAMA: Tile {panorama_tile_index + 1:02d}/{panorama_tile_total:02d} positioned after {panorama_slew_pulse_count} pulses; "
                f"residual X:{error_x:+.1f}px Y:{error_y:+.1f}px; "
                f"scene transform shift X:{final_dx:+.1f} Y:{final_dy:+.1f}px; "
                f"post-stop correction X:{post_stop_dx:+.1f} Y:{post_stop_dy:+.1f}px; "
                f"rotation:{rotation_deg:+.3f}deg scale:{scale_factor:.5f}; "
                f"fixed-reference inliers:{points} residual:{flow_residual if flow_residual is not None else -1:.2f}px.",
                flush=True
            )
            if panorama_sequence_active:
                panorama_start_tile_capture(panorama_tile_index + 1)
            return

        if panorama_slew_pulse_count >= PANORAMA_SLEW_MAX_PULSES:
            send_motor_message("stop")
            panorama_alignment_state = "SLEW_FAILED" if panorama_sequence_active else "MANUAL_READY"
            panorama_manual_baseline = current_gray.copy()
            panorama_alignment_message = (
                f"Slew safety limit reached ({PANORAMA_SLEW_MAX_PULSES} pulses); "
                "use arrows for final positioning."
            )
            print("PANORAMA:", panorama_alignment_message, flush=True)
            return

        # Image point to the right/below center requires the camera to move
        # right/down; the static scene then moves left/up in the wide image.
        direction_x = "right" if error_x > 0 else "left"
        direction_y = "down" if error_y > 0 else "up"
        if abs(error_x) < PANORAMA_SLEW_DEADBAND_PX:
            direction = direction_y
        elif abs(error_y) < PANORAMA_SLEW_DEADBAND_PX:
            direction = direction_x
        else:
            direction = f"{direction_y}_{direction_x}"
        send_motor_message("move", direction, PANORAMA_SLEW_STRENGTH)
        panorama_slew_pulse_count += 1
        panorama_slew_pulse_until = now + PANORAMA_SLEW_PULSE_SECONDS
        panorama_slew_previous_error = error
        panorama_alignment_message = (
            f"Positioning tile {panorama_tile_index + 1:02d}: error X {error_x:+.0f}px Y {error_y:+.0f}px "
            f"| pulse {panorama_slew_pulse_count}/{PANORAMA_SLEW_MAX_PULSES}"
        )
        if panorama_slew_pulse_count == 1 or panorama_slew_pulse_count % 5 == 0:
            print("PANORAMA:", panorama_alignment_message, flush=True)
        return

    if panorama_alignment_state != "MANUAL_READY":
        return

    # The manual baseline is the last settled view. Any arrow-key movement is
    # measured once after release and settling, then the entire grid is shifted.
    if active_direction is not None:
        if not panorama_manual_was_moving:
            panorama_manual_was_moving = True
        return
    if panorama_manual_was_moving:
        panorama_manual_was_moving = False
        panorama_manual_settle_until = now + PANORAMA_MANUAL_SETTLE_SECONDS
        return
    if panorama_manual_settle_until > 0.0:
        if now < panorama_manual_settle_until:
            return
        shift, points = panorama_estimate_shift(
            panorama_manual_baseline, current_gray, max_motion=150.0
        )
        panorama_manual_settle_until = 0.0
        panorama_manual_baseline = current_gray.copy()
        if shift is None:
            panorama_alignment_message = (
                "Manual shift not measured reliably; make a smaller arrow correction and retry."
            )
            print("PANORAMA:", panorama_alignment_message, flush=True)
            return
        dx, dy = shift
        if math.hypot(dx, dy) >= 1.5:
            panorama_translate_plan(dx, dy, "Manual correction")
        else:
            panorama_alignment_message = "Manual correction measured; grid shift was under 1.5px."
            print("PANORAMA:", panorama_alignment_message, flush=True)
        return

    # Keep a fresh reference while stationary so the next key press is measured
    # against the position immediately before the user's correction.
    if panorama_manual_baseline is None:
        panorama_manual_baseline = current_gray.copy()


def panorama_draw_ui(frame):
    """Planning overlay; selection/grid stay registered to fixed wide-scene features."""
    h, w = frame.shape[:2]
    if panorama_rect:
        x1, y1, x2, y2 = panorama_rect
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 255), 2)
        # Draw the exact same immutable tile centers used by the sequence.
        # Replanning from the axis-aligned bounding box of a transformed
        # rectangle changes tile spacing/centers whenever the scene rotates or
        # scales, making the visible grid appear to jump between tiles.
        master_rect = panorama_master_rect if panorama_master_rect is not None else panorama_rect
        master_tiles, grid = panorama_tile_plan(master_rect, frame.shape)
        # During a slew, the latest fixed-reference transform describes where
        # the physical scene has moved in the live wide frame. The grid must use
        # that transform immediately, not wait until the slew completes and the
        # transform is committed to panorama_scene_transform. Otherwise the
        # live video moves beneath a screen-locked grid during ENTER alignment.
        display_transform = panorama_scene_transform
        if panorama_alignment_state == "SLEW":
            display_transform = panorama_slew_transform @ panorama_scene_transform
        tiles = []
        for item in master_tiles:
            number, cx, cy, tw, th, pointing_x, pointing_y = item
            if panorama_master_rect is not None:
                cx, cy = panorama_transform_point(display_transform, cx, cy)
                pointing_x, pointing_y = panorama_transform_point(
                    display_transform, pointing_x, pointing_y
                )
            tiles.append((number, cx, cy, tw, th, pointing_x, pointing_y))
        for number, cx, cy, tw, th, pointing_x, pointing_y in tiles:
            left = int(round(cx - tw / 2))
            top = int(round(cy - th / 2))
            right = int(round(cx + tw / 2))
            bottom = int(round(cy + th / 2))
            cv2.rectangle(frame, (left, top), (right, bottom), (255, 180, 0), 2)
            cv2.circle(frame, (int(round(cx)), int(round(cy))), 5, (0, 0, 255), -1)

            # High-contrast, zero-padded sequential tile ID in the upper-left
            # of each tile. This is easier to read than text over the center
            # dot and makes the capture order unambiguous (01, 02, ...).
            tile_label = f"{number:02d}"
            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.42
            thickness = 1
            (label_w, label_h), baseline = cv2.getTextSize(
                tile_label, font, font_scale, thickness)
            label_x = left + 3
            label_y = top + label_h + 4
            pad = 2
            cv2.rectangle(
                frame,
                (label_x - pad, label_y - label_h - pad),
                (label_x + label_w + pad, label_y + baseline + pad),
                (25, 25, 25), -1)
            cv2.putText(frame, tile_label, (label_x, label_y), font,
                        font_scale, (255, 255, 255), thickness, cv2.LINE_AA)
        summary = (f"Selected: {x2-x1} x {y2-y1}px | Tele FOV: "
                   f"{w*TELE_H_FOV/H_FOV:.0f} x {h*TELE_V_FOV/V_FOV:.0f}px")
        plan_line = (f"Plan: {grid[0]} columns x {grid[1]} rows = {len(tiles)} tiles "
                     f"| overlap {PANORAMA_OVERLAP:.0%} | boresight X {TELE_BORESIGHT_OFFSET_X:+d}, "
                     f"Y {TELE_BORESIGHT_OFFSET_Y:+d}px")
        if (panorama_master_rect is not None and
                not np.allclose(panorama_scene_transform, np.eye(3), atol=1e-6)):
            # The transformed footprint is generally a quadrilateral, whereas
            # panorama_rect is only its axis-aligned display bounding box.
            # Do not run the original rectangular coverage test against it.
            coverage_line = "Grid locked to original tile geometry; transformed with scene motion."
            coverage_color = (80, 230, 80)
        else:
            coverage_ok, frame_ok, coverage_line = panorama_validate_plan(
                panorama_rect, frame.shape, tiles)
            if coverage_ok and frame_ok:
                coverage_color = (80, 230, 80)
            else:
                coverage_color = (0, 180, 255)
    else:
        summary = "Drag a rectangle on the wide view to select the panorama area."
        plan_line = "Tile coverage preview will appear here."
        coverage_line = "Coverage validation will appear after selecting an area."
        coverage_color = (245, 245, 245)
    overlay = frame.copy()
    cv2.rectangle(overlay, (12, 12), (min(w-12, 1500), 214), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.70, frame, 0.30, 0, frame)
    cv2.putText(frame, "PANORAMA MULTI-TILE CAPTURE", (28, 42),
                cv2.FONT_HERSHEY_SIMPLEX, 0.68, (0, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(frame, panorama_alignment_message[:125], (28, 151),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (180, 255, 180), 1, cv2.LINE_AA)
    cv2.putText(frame, summary, (28, 72), cv2.FONT_HERSHEY_SIMPLEX,
                0.53, (245, 245, 245), 1, cv2.LINE_AA)
    cv2.putText(frame, plan_line, (28, 98), cv2.FONT_HERSHEY_SIMPLEX,
                0.49, (245, 245, 245), 1, cv2.LINE_AA)
    cv2.putText(frame, coverage_line, (28, 126), cv2.FONT_HERSHEY_SIMPLEX,
                0.49, coverage_color, 1, cv2.LINE_AA)
    cv2.putText(frame, "ENTER: align tile 01    C: capture ALL tiles in order    P/ESC: exit",
                (28, 174), cv2.FONT_HERSHEY_SIMPLEX, 0.48,
                (220, 220, 255), 1, cv2.LINE_AA)
    capture_line = f"Capture: {panorama_status}"
    if panorama_output:
        capture_line += f" | {os.path.basename(panorama_output)}"
    if panorama_error:
        capture_line += f" | {panorama_error[:90]}"
    cv2.putText(frame, capture_line[:150], (28, 194),
                cv2.FONT_HERSHEY_SIMPLEX, 0.43,
                (80, 230, 80) if panorama_status.startswith("SAVED") else (180, 220, 255),
                1, cv2.LINE_AA)


def panorama_largest_valid_crop(image):
    """Return the largest axis-aligned rectangle containing no black canvas pixels."""
    h, w = image.shape[:2]
    # Uncovered stitch canvas is black. A low threshold tolerates JPEG noise
    # while retaining genuinely dark scene detail in most images.
    mask = np.max(image, axis=2) > 8
    heights = np.zeros(w, dtype=np.int32)
    best_area = 0
    best = (0, 0, w, h)
    for y in range(h):
        heights = np.where(mask[y], heights + 1, 0)
        stack = []
        for x in range(w + 1):
            current = int(heights[x]) if x < w else 0
            start = x
            while stack and stack[-1][1] > current:
                left, height = stack.pop()
                area = height * (x - left)
                if area > best_area:
                    best_area = area
                    best = (left, y - height + 1, x, y + 1)
                start = left
            if not stack or stack[-1][1] < current:
                stack.append((start, current))
    x1, y1, x2, y2 = best
    if best_area < 0.25 * w * h or x2 <= x1 or y2 <= y1:
        # Conservative fallback: remove only the outer black border.
        points = cv2.findNonZero(mask.astype(np.uint8))
        if points is not None:
            x, y, bw, bh = cv2.boundingRect(points)
            return (x, y, x + bw, y + bh)
        return (0, 0, w, h)
    return best


def panorama_load_review_image():
    """Load the completed mosaic and initialize its crop to the largest valid area."""
    global panorama_review_image, panorama_crop_rect
    global panorama_crop_display_scale, panorama_crop_display_offset, panorama_crop_display_size
    if panorama_review_image is not None:
        return True
    if not panorama_session_dir:
        return False
    path = os.path.join(panorama_session_dir, "panorama_stitched.jpg")
    image = cv2.imread(path, cv2.IMREAD_COLOR)
    if image is None:
        print(f"PANORAMA REVIEW ERROR: Could not load {path}", flush=True)
        return False
    panorama_review_image = image
    panorama_crop_rect = panorama_largest_valid_crop(image)
    h, w = image.shape[:2]
    scale = min(SCREEN_WIDTH / float(w), SCREEN_HEIGHT / float(h))
    dw, dh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    panorama_crop_display_scale = scale
    panorama_crop_display_size = (dw, dh)
    panorama_crop_display_offset = ((SCREEN_WIDTH - dw) // 2, (SCREEN_HEIGHT - dh) // 2)
    x1, y1, x2, y2 = panorama_crop_rect
    print(f"PANORAMA REVIEW: Loaded {w}x{h}; default crop {x2-x1}x{y2-y1} at ({x1},{y1}).", flush=True)
    return True


def panorama_save_review(use_full_image=False):
    """Save the selected crop; panorama_stitched.jpg remains the uncropped original."""
    global panorama_review_feedback, panorama_review_feedback_until

    def feedback(message, seconds=4.0):
        global panorama_review_feedback, panorama_review_feedback_until
        panorama_review_feedback = message
        panorama_review_feedback_until = time.time() + seconds

    if panorama_review_image is None or not panorama_session_dir:
        feedback("SAVE FAILED - NO PANORAMA LOADED")
        print("PANORAMA REVIEW: No stitched image is loaded.", flush=True)
        return False
    h, w = panorama_review_image.shape[:2]
    rect = (0, 0, w, h) if use_full_image else panorama_crop_rect
    if rect is None:
        feedback("SAVE FAILED - SELECT A CROP")
        print("PANORAMA REVIEW: Draw a crop rectangle first.", flush=True)
        return False
    x1, y1, x2, y2 = [int(v) for v in rect]
    x1, x2 = max(0, min(w, x1)), max(0, min(w, x2))
    y1, y2 = max(0, min(h, y1)), max(0, min(h, y2))
    if x2 - x1 < 2 or y2 - y1 < 2:
        feedback("SAVE FAILED - CROP AREA TOO SMALL")
        print("PANORAMA REVIEW: Crop area is too small.", flush=True)
        return False
    cropped = panorama_review_image[y1:y2, x1:x2]
    cropped_path = os.path.join(panorama_session_dir, "panorama_cropped.jpg")
    # panorama_stitched.jpg is already the full uncropped panorama. Do not
    # write a redundant panorama_uncropped.jpg copy.
    if not cv2.imwrite(cropped_path, cropped, [int(cv2.IMWRITE_JPEG_QUALITY), 97]):
        feedback("SAVE FAILED - COULD NOT WRITE IMAGE")
        print(f"PANORAMA REVIEW ERROR: Could not save cropped image {cropped_path}", flush=True)
        return False
    feedback("SAVED!  ORIGINAL + CROPPED VERSION ARE SAFE", 6.0)
    source_path = os.path.join(panorama_session_dir, "panorama_stitched.jpg")
    print(f"PANORAMA REVIEW: Saved cropped image {cropped_path} ({x2-x1}x{y2-y1}).", flush=True)
    print(f"PANORAMA REVIEW: Uncropped original preserved at {source_path} ({w}x{h}).", flush=True)
    return True


def panorama_draw_review():
    """Render the stitched image with an editable crop rectangle and clear controls."""
    if not panorama_load_review_image():
        return np.zeros((SCREEN_HEIGHT, SCREEN_WIDTH, 3), dtype=np.uint8)
    image = panorama_review_image
    h, w = image.shape[:2]
    dw, dh = panorama_crop_display_size
    ox, oy = panorama_crop_display_offset
    shown = cv2.resize(image, (dw, dh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((SCREEN_HEIGHT, SCREEN_WIDTH, 3), dtype=np.uint8)
    canvas[oy:oy+dh, ox:ox+dw] = shown
    if panorama_crop_rect:
        x1, y1, x2, y2 = panorama_crop_rect
        scale = panorama_crop_display_scale
        a = (ox + int(round(x1 * scale)), oy + int(round(y1 * scale)))
        b = (ox + int(round(x2 * scale)), oy + int(round(y2 * scale)))
        shade = canvas.copy()
        cv2.rectangle(shade, (ox, oy), (ox+dw-1, oy+dh-1), (0, 0, 0), -1)
        shade[ a[1]:b[1], a[0]:b[0] ] = canvas[a[1]:b[1], a[0]:b[0]]
        cv2.addWeighted(shade, 0.42, canvas, 0.58, 0, canvas)
        cv2.rectangle(canvas, a, b, (0, 255, 80), 2, cv2.LINE_AA)
        crop_w, crop_h = x2-x1, y2-y1
    else:
        crop_w = crop_h = 0
    overlay = canvas.copy()
    cv2.rectangle(overlay, (12, 12), (min(SCREEN_WIDTH-12, 1500), 112), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.78, canvas, 0.22, 0, canvas)
    title = "PANORAMA REVIEW - ADJUST CROP, THEN SAVE"
    cv2.putText(canvas, title, (28, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, f"Default crop removes black borders: {crop_w} x {crop_h} px | Source: {w} x {h} px",
                (28, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (245,245,245), 1, cv2.LINE_AA)
    cv2.putText(canvas, "DRAG: adjust crop   S: SAVE CROPPED + KEEP ORIGINAL   F: USE FULL IMAGE AS CROP   R: RESET AUTO CROP   P/ESC: EXIT",
                (28, 94), cv2.FONT_HERSHEY_SIMPLEX, 0.43, (180,255,180), 1, cv2.LINE_AA)
    if panorama_review_feedback and time.time() < panorama_review_feedback_until:
        msg = panorama_review_feedback
        color = (70, 255, 90) if msg.startswith("SAVED!") else (60, 80, 255)
        (tw, th), _ = cv2.getTextSize(msg, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
        bx1 = max(12, (SCREEN_WIDTH - tw) // 2 - 28)
        bx2 = min(SCREEN_WIDTH - 12, (SCREEN_WIDTH + tw) // 2 + 28)
        by1 = SCREEN_HEIGHT - 94
        by2 = SCREEN_HEIGHT - 28
        cv2.rectangle(canvas, (bx1, by1), (bx2, by2), (12, 12, 12), -1)
        cv2.rectangle(canvas, (bx1, by1), (bx2, by2), color, 2, cv2.LINE_AA)
        if msg.startswith("SAVED!"):
            cx = bx1 + 27
            cy = by1 + 33
            cv2.line(canvas, (cx - 9, cy), (cx - 2, cy + 8), color, 4, cv2.LINE_AA)
            cv2.line(canvas, (cx - 2, cy + 8), (cx + 12, cy - 9), color, 4, cv2.LINE_AA)
            text_x = cx + 24
        else:
            text_x = max(24, (SCREEN_WIDTH - tw) // 2)
        cv2.putText(canvas, msg, (text_x, by1 + 44),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2, cv2.LINE_AA)
    return canvas


def panorama_draw_capture_progress(frame):
    """Large live tile counter, progress bar, and elapsed-time ETA."""
    if not panorama_sequence_active or panorama_tile_total <= 0:
        return
    h, w = frame.shape[:2]
    current = min(panorama_tile_index + 1, panorama_tile_total)
    completed = min(panorama_completed_tiles, panorama_tile_total)
    if panorama_sequence_state == "SLEWING":
        headline = f"MOVING TO IMAGE {current:03d} / {panorama_tile_total:03d}"
        detail = f"SAVED {completed:03d} OF {panorama_tile_total:03d} IMAGES"
    else:
        headline = f"SAVING IMAGE {current:03d} / {panorama_tile_total:03d}"
        detail = f"PREVIOUSLY SAVED {completed:03d} OF {panorama_tile_total:03d} IMAGES"

    eta_text = "ETA CALCULATING - FIRST IMAGE"
    elapsed = max(0.0, time.monotonic() - panorama_sequence_started_at)
    if completed > 0:
        avg_per_tile = elapsed / completed
        remaining = max(0, panorama_tile_total - completed)
        seconds = int(round(avg_per_tile * remaining))
        eta_text = f"ESTIMATED TIME REMAINING: {seconds // 60:02d}:{seconds % 60:02d}"

    panel_w = int(w * 0.76)
    panel_h = max(150, int(h * 0.19))
    x1 = (w - panel_w) // 2
    y1 = int(h * 0.73)
    x2 = x1 + panel_w
    y2 = min(h - 12, y1 + panel_h)
    overlay = frame.copy()
    cv2.rectangle(overlay, (x1, y1), (x2, y2), (8, 8, 8), -1)
    cv2.addWeighted(overlay, 0.88, frame, 0.12, 0, frame)

    scale = max(0.8, min(1.45, w / 1500.0))
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(frame, headline, (x1 + 24, y1 + int(43 * scale)),
                font, scale, (0, 245, 255), 2, cv2.LINE_AA)
    cv2.putText(frame, detail, (x1 + 24, y1 + int(80 * scale)),
                font, scale * 0.62, (245, 245, 245), 1, cv2.LINE_AA)
    cv2.putText(frame, eta_text, (x1 + 24, y1 + int(112 * scale)),
                font, scale * 0.58, (130, 255, 150), 1, cv2.LINE_AA)

    bar_x1, bar_x2 = x1 + 24, x2 - 24
    bar_y = min(y2 - 18, y1 + int(132 * scale))
    cv2.rectangle(frame, (bar_x1, bar_y), (bar_x2, bar_y + 12), (90, 90, 90), 1)
    fraction = completed / float(panorama_tile_total)
    fill_x = bar_x1 + int((bar_x2 - bar_x1) * fraction)
    if fill_x > bar_x1:
        cv2.rectangle(frame, (bar_x1 + 1, bar_y + 1),
                      (fill_x, bar_y + 11), (0, 210, 255), -1)


def panorama_draw_stitch_notice(frame):
    """Large, persistent on-screen notice during stitching and after completion."""
    state = panorama_sequence_state
    if state not in ("STITCHING", "STITCHED", "STITCHED_PARTIAL", "STITCH_FAILED"):
        return
    h, w = frame.shape[:2]
    overlay = frame.copy()
    cv2.rectangle(overlay, (int(w * 0.06), int(h * 0.30)),
                  (int(w * 0.94), int(h * 0.70)), (8, 8, 8), -1)
    cv2.addWeighted(overlay, 0.90, frame, 0.10, 0, frame)
    if state == "STITCHING":
        headline = "STITCHING PANORAMA"
        detail = "DO NOT TOUCH THE TELESCOPE OR COMPUTER"
        color = (0, 220, 255)
        sub = panorama_status
    elif state == "STITCHED":
        headline = "PANORAMA STITCHING COMPLETE!"
        detail = "YOUR PANORAMA HAS BEEN SAVED"
        color = (80, 255, 80)
        sub = panorama_status + "   |   Press P or ESC to close this screen"
    elif state == "STITCHED_PARTIAL":
        headline = "PARTIAL PANORAMA SAVED"
        detail = "SOME TILES WERE EXCLUDED - ORIGINALS ARE SAFE"
        color = (0, 200, 255)
        sub = panorama_status + "   |   Press P or ESC to close this screen"
    else:
        headline = "PANORAMA STITCHING FAILED"
        detail = "YOUR ORIGINAL TILE IMAGES ARE SAFE"
        color = (80, 100, 255)
        sub = (panorama_stitch_error or "Unknown stitching error")[:110]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.8, min(1.7, w / 1050.0))
    for text_line, y, size, thickness, col in (
        (headline, int(h * 0.44), scale, 3, color),
        (detail, int(h * 0.54), scale * 0.62, 2, (245, 245, 245)),
        (sub, int(h * 0.62), scale * 0.38, 1, (210, 220, 230))):
        (tw, th), _ = cv2.getTextSize(text_line, font, size, thickness)
        cv2.putText(frame, text_line, (max(18, (w - tw) // 2), y), font,
                    size, col, thickness, cv2.LINE_AA)


def panorama_request_still(output_dir, timeout=45):
    """Request one native telephoto still from the existing Node SDK bridge."""
    request_id = f"pano_test_{os.getpid()}_{time.time_ns()}"
    reply = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    reply.bind(("127.0.0.1", 0))
    reply.settimeout(timeout)
    try:
        command = {"action": "panorama_capture", "outputDir": output_dir,
                   "replyPort": reply.getsockname()[1], "requestId": request_id}
        motor_socket.sendto(json.dumps(command).encode("utf-8"), (MOTOR_HOST, MOTOR_PORT))
        while True:
            payload, _ = reply.recvfrom(65535)
            result = json.loads(payload.decode("utf-8"))
            if result.get("action") != "panorama_capture_result" or result.get("requestId") != request_id:
                continue
            if result.get("error"):
                raise RuntimeError(result["error"])
            return result["filePath"]
    finally:
        reply.close()


def panorama_capture_worker(session_dir, tile_number):
    """Capture one telephoto still and assign its sequential tile filename."""
    global panorama_error, panorama_output, panorama_status
    try:
        os.makedirs(session_dir, exist_ok=True)
        panorama_status = f"CAPTURING TILE {tile_number:02d}"
        saved_path = panorama_request_still(session_dir)
        extension = os.path.splitext(saved_path)[1] or ".jpg"
        numbered_path = os.path.join(session_dir, f"tile_{tile_number:02d}{extension.lower()}")
        if os.path.abspath(saved_path) != os.path.abspath(numbered_path):
            if os.path.exists(numbered_path):
                os.remove(numbered_path)
            os.replace(saved_path, numbered_path)
            saved_path = numbered_path
        image = cv2.imread(saved_path, cv2.IMREAD_UNCHANGED)
        if image is None or image.size == 0:
            raise RuntimeError(f"DWARF returned a file, but OpenCV could not read it: {saved_path}")
        panorama_output = saved_path
        panorama_status = f"SAVED TILE {tile_number:02d} {image.shape[1]}x{image.shape[0]}"
        print(f"PANORAMA: Saved tile {tile_number:02d}: {saved_path} ({image.shape[1]}x{image.shape[0]})", flush=True)
    except Exception as exc:
        panorama_error = str(exc)
        panorama_status = "FAILED"
        print(f"PANORAMA ERROR on tile {tile_number:02d}:", panorama_error, flush=True)
    finally:
        panorama_done.set()


def panorama_start_tile_capture(tile_number):
    """Launch a single still request for the active multi-tile sequence."""
    global panorama_thread, panorama_error, panorama_output, panorama_status
    global panorama_sequence_state
    if not panorama_done.is_set():
        print("PANORAMA: A still capture is already in progress.", flush=True)
        return
    stop_motor()
    panorama_done.clear()
    panorama_error = None
    panorama_output = None
    panorama_status = f"STARTING TILE {tile_number:02d}"
    panorama_sequence_state = "CAPTURING"
    panorama_thread = threading.Thread(
        target=panorama_capture_worker,
        args=(panorama_session_dir, tile_number), daemon=True
    )
    panorama_thread.start()
    print(f"PANORAMA: Capturing tile {tile_number:02d}/{panorama_tile_total:02d}; gimbal held still.", flush=True)


def panorama_start_sequence(frame):
    """Start an explicitly user-triggered, ordered capture of every planned tile."""
    global panorama_sequence_active, panorama_tile_index, panorama_tile_total
    global panorama_completed_tiles, panorama_sequence_started_at
    global panorama_session_dir, panorama_sequence_state, panorama_stitch_error
    global panorama_grid_cols, panorama_grid_rows
    if panorama_rect is None:
        print("PANORAMA: Draw a selection rectangle first.", flush=True)
        return
    # The sequence must use the same immutable master geometry used by each
    # subsequent tile slew, not a newly planned grid from the transformed
    # axis-aligned display rectangle.
    plan_rect = panorama_master_rect if panorama_master_rect is not None else panorama_rect
    tiles, grid = panorama_tile_plan(plan_rect, frame.shape)
    if not tiles:
        print("PANORAMA: No tiles in the current plan.", flush=True)
        return
    panorama_tile_total = len(tiles)
    panorama_grid_cols, panorama_grid_rows = grid
    panorama_tile_index = 0
    panorama_completed_tiles = 0
    panorama_sequence_started_at = time.monotonic()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    panorama_session_dir = os.path.join(PANORAMA_DIR, f"Panorama_{stamp}")
    os.makedirs(panorama_session_dir, exist_ok=True)
    panorama_sequence_active = True
    panorama_sequence_state = "CAPTURING"
    panorama_stitch_error = None
    panorama_start_tile_capture(1)
    print(f"PANORAMA: Full sequence started: {panorama_tile_total} tiles. Folder: {panorama_session_dir}", flush=True)


def panorama_register_pair(image_a, image_b, direction):
    """Robustly estimate tile B's translation relative to tile A."""
    gray_a = cv2.cvtColor(image_a, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(image_b, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(nfeatures=8000, scaleFactor=1.2, nlevels=8,
                         edgeThreshold=19, fastThreshold=5)
    key_a, des_a = orb.detectAndCompute(gray_a, None)
    key_b, des_b = orb.detectAndCompute(gray_b, None)
    if des_a is None or des_b is None or len(key_a) < 12 or len(key_b) < 12:
        raise RuntimeError("Not enough visual features in adjacent tiles")
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(des_a, des_b, k=2)
    good = [m for pair in pairs if len(pair) == 2
            for m, n in [pair] if m.distance < 0.75 * n.distance]
    if len(good) < 10:
        raise RuntimeError(f"Only {len(good)} reliable feature matches between adjacent tiles")
    pts_a = np.float32([key_a[m.queryIdx].pt for m in good])
    pts_b = np.float32([key_b[m.trainIdx].pt for m in good])

    # Estimate a near-translation with RANSAC. This rejects false matches,
    # moving objects and repeated patterns before computing the final offset.
    affine, inliers = cv2.estimateAffinePartial2D(
        pts_b, pts_a, method=cv2.RANSAC, ransacReprojThreshold=3.5,
        maxIters=6000, confidence=0.997, refineIters=20)
    if affine is None or inliers is None:
        raise RuntimeError("RANSAC could not establish a stable adjacent-tile match")
    keep = inliers.ravel().astype(bool)
    inlier_count = int(np.count_nonzero(keep))
    # A handful of matches is not a trustworthy placement measurement.
    # Return None so the grid solver can use the other overlapping neighbors
    # instead of aborting the entire panorama.
    if inlier_count < 50:
        raise RuntimeError(f"Weak neighbor link: only {inlier_count} RANSAC inliers")

    # Reject substantial rotation/scale: the controlled panorama grid should
    # be close to a translation, not a free-form perspective warp.
    a, b = float(affine[0, 0]), float(affine[1, 0])
    rotation = abs(math.degrees(math.atan2(b, a)))
    scale = math.hypot(a, b)
    if rotation > 1.5 or abs(scale - 1.0) > 0.025:
        raise RuntimeError(f"Adjacent tile transform is not translation-like (rotation {rotation:.2f}°, scale {scale:.3f})")

    # Use the median displacement of RANSAC inliers; it is less sensitive to
    # small lens/parallax differences than chaining a full affine transform.
    delta = pts_a[keep] - pts_b[keep]
    dx, dy = np.median(delta, axis=0)
    residual = np.linalg.norm(delta - np.array([dx, dy]), axis=1)
    tight = residual < 5.0
    if int(np.count_nonzero(tight)) >= 10:
        dx, dy = np.median(delta[tight], axis=0)
        inlier_count = int(np.count_nonzero(tight))

    h, w = image_a.shape[:2]
    # The first 3x3 field test produced a 416px horizontal displacement with
    # 3,394 tight inliers. That is just below the old 22% cutoff (422px), but
    # the exceptionally strong consensus makes it a credible overlap. Relax
    # the minimum only when the match has a large, tightly clustered inlier set;
    # weak/ambiguous matches retain the stricter 22% limit.
    strong_match = inlier_count >= 500
    min_fraction = 0.15 if strong_match else 0.22
    if direction == "horizontal":
        if not (min_fraction * w <= dx <= 0.98 * w and abs(dy) < 0.30 * h):
            raise RuntimeError(f"Horizontal tile match outside plausible range (offset {dx:.0f}, {dy:.0f}; {inlier_count} inliers; minimum {min_fraction:.0%})")
    else:
        if not (min_fraction * h <= dy <= 0.98 * h and abs(dx) < 0.30 * w):
            raise RuntimeError(f"Vertical tile match outside plausible range (offset {dx:.0f}, {dy:.0f}; {inlier_count} inliers; minimum {min_fraction:.0%})")
    return float(dx), float(dy), inlier_count


def panorama_pairwise_log_gains(image_a, image_b, origin_a, origin_b):
    """Measure robust per-channel log exposure difference in the tile overlap."""
    ax, ay = origin_a
    bx, by = origin_b
    x0, y0 = max(ax, bx), max(ay, by)
    x1 = min(ax + image_a.shape[1], bx + image_b.shape[1])
    y1 = min(ay + image_a.shape[0], by + image_b.shape[0])
    ix0, iy0 = int(math.ceil(x0)), int(math.ceil(y0))
    ix1, iy1 = int(math.floor(x1)), int(math.floor(y1))
    if ix1 - ix0 < 40 or iy1 - iy0 < 40:
        raise RuntimeError("Overlap too small for exposure estimation")
    a = image_a[iy0-int(round(ay)):iy1-int(round(ay)),
                ix0-int(round(ax)):ix1-int(round(ax))]
    b = image_b[iy0-int(round(by)):iy1-int(round(by)),
                ix0-int(round(bx)):ix1-int(round(bx))]
    hh, ww = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:hh:8, :ww:8], b[:hh:8, :ww:8]
    if a.size == 0 or b.size == 0:
        raise RuntimeError("No usable overlap samples")
    ya = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    yb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    mask = (ya > 22) & (ya < 238) & (yb > 22) & (yb < 238)
    samples = int(mask.sum())
    if samples < 80:
        raise RuntimeError("Overlap has too few unsaturated samples")
    av = a[mask].astype(np.float32)
    bv = b[mask].astype(np.float32)
    delta = np.log(np.maximum(av, 8.0)) - np.log(np.maximum(bv, 8.0))
    return np.median(delta, axis=0).astype(np.float64), samples


def panorama_solve_exposure_gains(used, edges, origins, images):
    """Solve a globally consistent per-tile BGR gain from all usable overlaps."""
    local = {node: k for k, node in enumerate(used)}
    rows, rhs = [], []
    reports = []
    for i, j, dx, dy, count, direction in edges:
        if i not in local or j not in local:
            continue
        try:
            delta, samples = panorama_pairwise_log_gains(
                images[i], images[j], origins[i], origins[j])
            wt = math.sqrt(min(samples, 5000))
            for ch in range(3):
                row = np.zeros(len(used), dtype=np.float64)
                row[local[j]] = wt
                row[local[i]] = -wt
                rows.append((ch, row))
                rhs.append((ch, float(delta[ch]) * wt))
            reports.append(f"{i+1:02d}->{j+1:02d}: exposure overlap {samples} samples")
        except Exception as exc:
            reports.append(f"{i+1:02d}->{j+1:02d}: exposure estimate skipped ({exc})")
    gains = np.ones((len(used), 3), dtype=np.float32)
    for ch in range(3):
        channel_rows = [row for c, row in rows if c == ch]
        channel_rhs = [value for c, value in rhs if c == ch]
        if not channel_rows:
            continue
        anchor = np.zeros(len(used), dtype=np.float64)
        anchor[0] = 1.0
        A = np.vstack([anchor] + channel_rows)
        y = np.array([0.0] + channel_rhs, dtype=np.float64)
        solution = np.linalg.lstsq(A, y, rcond=None)[0]
        gains[:, ch] = np.exp(np.clip(
            solution, math.log(0.72), math.log(1.38))).astype(np.float32)
    return {node: gains[k] for k, node in enumerate(used)}, reports


def panorama_stitch_worker(session_dir, tile_total):
    """Stitch the largest reliable connected tile group; preserve all originals."""
    global panorama_status, panorama_stitch_error, panorama_sequence_state
    try:
        cols, rows = int(panorama_grid_cols), int(panorama_grid_rows)
        if cols * rows != tile_total:
            raise RuntimeError(f"Tile grid metadata mismatch: {cols} x {rows} != {tile_total}")
        paths = [os.path.join(session_dir, f"tile_{i:02d}.jpg")
                 for i in range(1, tile_total + 1)]
        images = []
        for path in paths:
            image = cv2.imread(path, cv2.IMREAD_COLOR)
            if image is None or image.size == 0:
                raise RuntimeError(f"Could not read tile image: {path}")
            images.append(image)
        h, w = images[0].shape[:2]
        if any(im.shape[:2] != (h, w) for im in images):
            raise RuntimeError("Tile images have different dimensions; cannot make a consistent grid")

        # Capture order is serpentine; restore the physical row/column layout.
        grid_capture_index = [
            [r * cols + c if r % 2 == 0 else r * cols + (cols - 1 - c)
             for c in range(cols)] for r in range(rows)
        ]

        edges = []
        match_report = []
        for r in range(rows):
            for c in range(cols):
                idx = grid_capture_index[r][c]
                neighbors = []
                if c > 0:
                    neighbors.append((grid_capture_index[r][c - 1], "horizontal", "H"))
                if r > 0:
                    neighbors.append((grid_capture_index[r - 1][c], "vertical", "V"))
                for neighbor, direction, label in neighbors:
                    try:
                        dx, dy, count = panorama_register_pair(
                            images[neighbor], images[idx], direction)
                        edges.append((neighbor, idx, dx, dy, count, label))
                        match_report.append(
                            f"{neighbor+1:02d}->{idx+1:02d} {label} "
                            f"{dx:.1f},{dy:.1f} ({count} inliers) ACCEPTED")
                    except Exception as match_exc:
                        match_report.append(
                            f"{neighbor+1:02d}->{idx+1:02d} {label} SKIPPED: {match_exc}")
                panorama_status = f"STITCHING - registering tile {idx+1}/{tile_total}"

        def graph_components(edge_list):
            adjacency = [[] for _ in range(tile_total)]
            for i, j, *_ in edge_list:
                adjacency[i].append(j)
                adjacency[j].append(i)
            components = []
            seen = set()
            for start_node in range(tile_total):
                if start_node in seen:
                    continue
                stack = [start_node]
                seen.add(start_node)
                component = []
                while stack:
                    node = stack.pop()
                    component.append(node)
                    for nxt in adjacency[node]:
                        if nxt not in seen:
                            seen.add(nxt)
                            stack.append(nxt)
                if len(component) > 1:
                    components.append(sorted(component))
            # Prefer the largest component; on a tie, prefer the one containing tile 01.
            components.sort(key=lambda comp: (len(comp), 0 in comp), reverse=True)
            return components

        components = graph_components(edges)
        if not components:
            raise RuntimeError(
                "No reliable overlapping tile pairs were found. Original tiles preserved.")

        def solve_component(component, edge_list):
            local_index = {node: pos for pos, node in enumerate(component)}
            local_edges = [e for e in edge_list
                           if e[0] in local_index and e[1] in local_index]
            if not local_edges:
                raise RuntimeError("Selected tile group has no reliable registration links")
            base = np.array([math.sqrt(min(float(e[4]), 2500.0))
                             for e in local_edges], dtype=np.float64)
            weights = base.copy()
            result_x = result_y = None
            residuals = np.zeros(len(local_edges), dtype=np.float64)
            for _ in range(12):
                A = np.zeros((len(local_edges) + 1, len(component)), dtype=np.float64)
                bx = np.zeros(len(local_edges) + 1, dtype=np.float64)
                by = np.zeros(len(local_edges) + 1, dtype=np.float64)
                A[0, 0] = 1.0
                for k, (i, j, dx, dy, count, direction) in enumerate(local_edges, start=1):
                    wt = weights[k - 1]
                    A[k, local_index[i]] = -wt
                    A[k, local_index[j]] = wt
                    bx[k] = dx * wt
                    by[k] = dy * wt
                result_x = np.linalg.lstsq(A, bx, rcond=None)[0]
                result_y = np.linalg.lstsq(A, by, rcond=None)[0]
                residuals = np.array([
                    math.hypot(
                        (result_x[local_index[j]] - result_x[local_index[i]]) - dx,
                        (result_y[local_index[j]] - result_y[local_index[i]]) - dy)
                    for i, j, dx, dy, count, direction in local_edges
                ], dtype=np.float64)
                robust = np.ones_like(residuals)
                mask = residuals > 30.0
                robust[mask] = 30.0 / np.maximum(residuals[mask], 1e-6)
                new_weights = base * np.sqrt(robust)
                if np.max(np.abs(new_weights - weights)) < 1e-3:
                    break
                weights = new_weights
            origins = {node: (float(result_x[local_index[node]]),
                              float(result_y[local_index[node]])) for node in component}
            return origins, local_edges, residuals

        # Solve the largest component. If robust outlier removal disconnects it,
        # retain the largest surviving connected group rather than aborting all tiles.
        selected = components[0]
        origins, selected_edges, residuals = solve_component(selected, edges)
        tolerance = max(55.0, 0.05 * min(w, h))
        kept_edges = [edge for edge, residual in zip(selected_edges, residuals)
                      if residual <= tolerance]
        if len(kept_edges) != len(selected_edges):
            for edge, residual in zip(selected_edges, residuals):
                if residual > tolerance:
                    i, j, *_ = edge
                    match_report.append(
                        f"{i+1:02d}->{j+1:02d} EXCLUDED: global residual {residual:.1f}px")
            surviving = graph_components(kept_edges)
            if not surviving:
                raise RuntimeError("Registration links were inconsistent; no usable partial panorama")
            selected = surviving[0]
            origins, selected_edges, residuals = solve_component(selected, kept_edges)

        worst = float(np.max(residuals)) if len(residuals) else 0.0
        mean = float(np.mean(residuals)) if len(residuals) else 0.0
        if worst > tolerance:
            raise RuntimeError(
                f"Selected tile group remains inconsistent (mean {mean:.1f}px, "
                f"worst {worst:.1f}px); original tiles preserved")

        used = sorted(selected)
        discarded = sorted(set(range(tile_total)) - set(used))
        min_x = int(math.floor(min(origins[i][0] for i in used)))
        min_y = int(math.floor(min(origins[i][1] for i in used)))
        max_x = int(math.ceil(max(origins[i][0] + w for i in used)))
        max_y = int(math.ceil(max(origins[i][1] + h for i in used)))
        canvas_w, canvas_h = max_x - min_x, max_y - min_y
        if canvas_w <= 0 or canvas_h <= 0 or canvas_w * canvas_h > 450_000_000:
            raise RuntimeError(f"Calculated mosaic dimensions are unsafe: {canvas_w} x {canvas_h}")

        panorama_status = "STITCHING - balancing tile exposure"
        print("PANORAMA: Estimating per-tile exposure and white-balance corrections...", flush=True)
        gains, exposure_report = panorama_solve_exposure_gains(
            used, selected_edges, origins, images)
        gain_report = {
            f"tile_{idx+1:02d}": [round(float(v), 4) for v in gains[idx]]
            for idx in used
        }
        print("PANORAMA: Per-tile BGR gains:", json.dumps(gain_report, sort_keys=True), flush=True)

        # Blend in horizontal bands. This avoids allocating full-canvas float
        # accumulators, which is important for large high-resolution panoramas.
        panorama_status = "STITCHING - blending compensated tiles"
        print(f"PANORAMA: Blending {canvas_w}x{canvas_h} with seam feathering...", flush=True)
        wx = np.minimum(np.arange(w) + 1, np.arange(w, 0, -1)).astype(np.float32)
        wy = np.minimum(np.arange(h) + 1, np.arange(h, 0, -1)).astype(np.float32)
        feather = np.outer(wy, wx)
        feather = 0.15 + 0.85 * feather / max(float(feather.max()), 1.0)
        output = np.zeros((canvas_h, canvas_w, 3), dtype=np.uint8)
        band_h = 256
        for y0 in range(0, canvas_h, band_h):
            y1 = min(canvas_h, y0 + band_h)
            accum_band = np.zeros((y1-y0, canvas_w, 3), dtype=np.float32)
            weight_band = np.zeros((y1-y0, canvas_w), dtype=np.float32)
            for idx in used:
                ox, oy = origins[idx]
                tx, ty = int(round(ox - min_x)), int(round(oy - min_y))
                iy0, iy1 = max(y0, ty), min(y1, ty + h)
                if iy1 <= iy0:
                    continue
                sy0, sy1 = iy0 - ty, iy1 - ty
                corrected = images[idx][sy0:sy1].astype(np.float32)
                corrected *= gains[idx][None, None, :]
                feather_band = feather[sy0:sy1]
                accum_band[iy0-y0:iy1-y0, tx:tx+w] += corrected * feather_band[:, :, None]
                weight_band[iy0-y0:iy1-y0, tx:tx+w] += feather_band
            output[y0:y1] = np.clip(
                accum_band / np.maximum(weight_band[:, :, None], 1e-6), 0, 255
            ).astype(np.uint8)
            print(f"PANORAMA: Blend {y1}/{canvas_h} rows", flush=True)
            del accum_band, weight_band

        output_path = os.path.join(session_dir, "panorama_stitched.jpg")
        if not cv2.imwrite(output_path, output, [int(cv2.IMWRITE_JPEG_QUALITY), 95]):
            raise RuntimeError("Could not write the stitched panorama JPEG")

        partial = len(used) != tile_total
        used_text = ", ".join(f"{i+1:02d}" for i in used)
        discarded_text = ", ".join(f"{i+1:02d}" for i in discarded) or "none"
        panorama_sequence_state = "STITCHED_PARTIAL" if partial else "STITCHED"
        panorama_status = (
            f"PARTIAL - used {len(used)}/{tile_total} tiles; excluded {discarded_text}"
            if partial else f"STITCHED {canvas_w}x{canvas_h}"
        )
        print(
            f"PANORAMA: {'PARTIAL' if partial else 'COMPLETE'} stitch saved: {output_path} "
            f"({canvas_w}x{canvas_h}); used tiles [{used_text}]; "
            f"excluded tiles [{discarded_text}]; mean residual={mean:.1f}px, "
            f"max residual={worst:.1f}px. All original tiles preserved.", flush=True)
        for line in match_report:
            print("PANORAMA MATCH:", line, flush=True)
        for line in exposure_report:
            print("PANORAMA EXPOSURE:", line, flush=True)
    except Exception as exc:
        panorama_stitch_error = str(exc)
        panorama_sequence_state = "STITCH_FAILED"
        panorama_status = "STITCH FAILED"
        print("PANORAMA GRID STITCH ERROR:", panorama_stitch_error, flush=True)
        print("PANORAMA: All original tile images have been preserved.", flush=True)

def panorama_start_stitch(session_dir, tile_total):
    """Run stitching off the display thread after all tile captures finish."""
    global panorama_stitch_thread, panorama_stitch_error, panorama_status, panorama_sequence_state
    panorama_stitch_error = None
    panorama_status = "STITCHING"
    panorama_sequence_state = "STITCHING"
    panorama_stitch_thread = threading.Thread(
        target=panorama_stitch_worker, args=(session_dir, tile_total), daemon=True
    )
    panorama_stitch_thread.start()
    print(f"PANORAMA: All {tile_total} tiles captured. Starting automatic stitching...", flush=True)


def panorama_sequence_tick(frame):
    """Advance the ordered sequence only after the prior still has completed."""
    global panorama_sequence_active, panorama_tile_index, panorama_sequence_state, panorama_status
    global panorama_completed_tiles
    if not panorama_sequence_active:
        return
    if panorama_sequence_state == "SLEWING":
        if panorama_alignment_state == "SLEW_FAILED":
            panorama_sequence_active = False
            panorama_sequence_state = "FAILED"
            print("PANORAMA: Sequence stopped because the next tile could not be aligned safely.", flush=True)
        elif panorama_alignment_state == "MANUAL_READY" and panorama_done.is_set():
            panorama_start_tile_capture(panorama_tile_index + 1)
        return
    if panorama_sequence_state != "CAPTURING" or not panorama_done.is_set():
        return
    if panorama_error:
        panorama_sequence_active = False
        panorama_sequence_state = "FAILED"
        print("PANORAMA: Sequence stopped after capture failure; existing tile files were kept.", flush=True)
        return
    panorama_completed_tiles += 1
    if panorama_tile_index >= panorama_tile_total - 1:
        panorama_sequence_active = False
        print(f"PANORAMA: COMPLETE. {panorama_tile_total} native telephoto stills saved in {panorama_session_dir}", flush=True)
        panorama_start_stitch(panorama_session_dir, panorama_tile_total)
        return
    panorama_tile_index += 1
    panorama_sequence_state = "SLEWING"
    print(f"PANORAMA: Moving to next tile {panorama_tile_index + 1:02d}/{panorama_tile_total:02d}.", flush=True)
    panorama_begin_slew(frame, panorama_tile_index)


def discover_dwarf_ip():
    """Find the DWARF Mini by checking its RTSP service on known addresses."""
    # Only support the two intended networks: home Wi-Fi, then the Mini hotspot.
    candidates = [HOME_DWARF_IP, HOTSPOT_DWARF_IP]

    for host in candidates:
        print(f"Checking DWARF Mini at {host}...")
        try:
            with socket.create_connection((host, 554), timeout=1.5):
                print(f"DWARF Mini RTSP service found at {host}.")
                return host
        except OSError:
            print(f"No RTSP response at {host}.")

    raise RuntimeError(
        "Could not find the DWARF Mini at either known address. "
        "Connect the PC to home Wi-Fi (192.168.1.181) or the DWARF Mini "
        "hotspot (192.168.88.1), then try again."
    )


def main():
    global tracker, tracking, status
    global displayed_frame, display_scale_x, display_scale_y
    global running, fullscreen, auto_enabled
    global auto_pulse_until, auto_next_correction
    global target_template, last_good_box, lost_since, recovery_score
    global appearance_failures, tracking_confidence, tracking_history
    global DWARF_IP, RTSP_URL, TELE_RTSP_URL
    global predictive_enabled, motion_samples
    global pending_zoom_reinit, pending_zoom_old
    global current_filter, motion_detection_enabled
    global panorama_mode, panorama_thread, panorama_rect, panorama_dragging
    global panorama_alignment_state, panorama_slew_target, panorama_slew_shift
    global panorama_flow_previous_gray, panorama_slew_start_gray, panorama_slew_pulse_until, panorama_slew_transform
    global panorama_slew_start_points, panorama_slew_track_points
    global panorama_slew_settle_until, panorama_slew_pulse_count
    global panorama_slew_final_settle_until, panorama_slew_final_settle_start_transform
    global panorama_slew_no_flow_count, panorama_manual_baseline
    global panorama_manual_was_moving, panorama_manual_settle_until
    global panorama_alignment_message
    global panorama_sequence_active, panorama_sequence_state, panorama_tile_index
    global panorama_tile_total, panorama_session_dir
    global panorama_review_image, panorama_crop_rect, panorama_crop_dragging

    DWARF_IP = discover_dwarf_ip()
    RTSP_URL = f"rtsp://{DWARF_IP}/ch1/stream0"
    TELE_RTSP_URL = f"rtsp://{DWARF_IP}/ch0/stream0"
    print(f"Using DWARF Mini at {DWARF_IP}")

    print("Connecting to DWARF Mini wide camera...")
    cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)
    if not cap.isOpened():
        print("ERROR: Could not open camera stream.")
        return
    print("Wide camera connected.")

    print("Connecting to DWARF Mini telephoto camera...")
    tele_cap = cv2.VideoCapture(TELE_RTSP_URL, cv2.CAP_FFMPEG)
    if tele_cap.isOpened():
        print("Telephoto camera connected.")
        tele_reader = threading.Thread(target=tele_capture_thread, args=(tele_cap,), daemon=True)
        tele_reader.start()
    else:
        print("WARNING: Could not open telephoto stream. Continuing with wide camera only.")
        tele_cap = None
        tele_reader = None

    reader = threading.Thread(target=capture_thread, args=(cap,), daemon=True)
    reader.start()
    battery_reader = threading.Thread(target=battery_listener, daemon=True)
    battery_reader.start()

    window = "DWARF Mini Tracker"
    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    cv2.setWindowProperty(window, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    cv2.setMouseCallback(window, mouse_callback)

    previous_time = time.time()
    fps = 0.0
    last_processed_frame_time = 0.0
    stale_frame_stop_reported = False

    try:
        while True:
            if panorama_mode and not panorama_done.is_set():
                if active_direction is not None:
                    stop_motor()
            else:
                update_motor_controls()

            with frame_lock:
                if latest_frame is None:
                    frame = None
                    frame_time = 0
                else:
                    frame = latest_frame.copy()
                    frame_time = latest_frame_time
            if frame is None:
                time.sleep(0.005)
                continue

            # The capture thread may run slower than this UI loop. Never update
            # CSRT or motion history more than once for the same camera frame.
            if frame_time <= last_processed_frame_time:
                time.sleep(0.001)
                continue
            last_processed_frame_time = frame_time

            # Stop active motion if the RTSP stream stalls; resume only when a
            # fresh frame arrives and the tracker has current measurements.
            frame_age_at_start = max(0.0, time.time() - frame_time)
            if frame_age_at_start > 0.75:
                if auto_motor_active:
                    stop_motor()
                    if not stale_frame_stop_reported:
                        print("AUTO: Motor stopped because the camera frame became stale.")
                        stale_frame_stop_reported = True
                time.sleep(0.005)
                continue
            else:
                stale_frame_stop_reported = False

            # Preserve the untouched wide-camera frame for panorama-area selection.
            # The tracker uses a digitally zoomed copy below, but panorama coverage
            # must be selected against the stable, full wide-camera image.
            raw_wide_frame = frame.copy()

            # Work on the digitally zoomed wide-camera image. Recording still
            # captures the untouched RTSP stream in the separate FFmpeg process.
            old_zoom_for_reinit = pending_zoom_old if pending_zoom_reinit else current_zoom()
            frame = apply_digital_zoom(frame, current_zoom())

            if pending_zoom_reinit:
                # Pause motion while the tracker box and pixel scale are remapped.
                if auto_enabled:
                    stop_motor()
                new_zoom = current_zoom()
                if tracking and tracker is not None and last_good_box is not None:
                    if lost_since is None:
                        height_for_zoom, width_for_zoom = frame.shape[:2]
                        remapped_box = transform_box_for_zoom(
                            last_good_box, old_zoom_for_reinit, new_zoom,
                            width_for_zoom, height_for_zoom
                        )
                        bx, by, bw, bh = remapped_box
                        if bw >= 8 and bh >= 8:
                            tracker = create_tracker()
                            tracker.init(frame, remapped_box)
                            selected_patch = frame[by:by + bh, bx:bx + bw]
                            if selected_patch.size:
                                target_template = cv2.cvtColor(
                                    selected_patch, cv2.COLOR_BGR2GRAY
                                ).copy()
                            last_good_box = remapped_box
                            appearance_failures = 0
                            recovery_score = 0.0
                            status = f"ZOOM {new_zoom}x - TRACKING CONTINUES"
                        else:
                            tracking = False
                            tracker = None
                            target_template = None
                            status = "ZOOM CHANGED - CLICK TARGET AGAIN"
                    else:
                        tracking = False
                        tracker = None
                        target_template = None
                        lost_since = None
                        appearance_failures = 0
                        status = "ZOOM CHANGED - CLICK TARGET AGAIN"
                        if auto_enabled:
                            auto_enabled = False
                            stop_motor()
                tracking_history.clear()
                tracking_confidence = None
                motion_samples.clear()
                pending_zoom_reinit = False

            with tele_frame_lock:
                tele_frame = latest_tele_frame.copy() if latest_tele_frame is not None else None

            if panorama_mode:
                if panorama_sequence_state in ("STITCHED", "STITCHED_PARTIAL"):
                    review_display = panorama_draw_review()
                    cv2.imshow(window, review_display)
                    review_key = cv2.waitKey(1) & 0xFF
                    if review_key in (ord("s"), ord("S")):
                        panorama_save_review(False)
                    elif review_key in (ord("f"), ord("F")):
                        panorama_save_review(True)
                    elif review_key in (ord("r"), ord("R")):
                        global panorama_crop_rect
                        panorama_crop_rect = panorama_largest_valid_crop(panorama_review_image)
                        print("PANORAMA REVIEW: Default largest valid crop restored.", flush=True)
                    elif review_key in (27, ord("p"), ord("P")):
                        send_motor_message("stop")
                        panorama_mode = False
                        panorama_sequence_active = False
                        panorama_dragging = False
                        panorama_rect = None
                        print("Panorama review closed; tracker display restored.", flush=True)
                    continue
                panorama_update_alignment(raw_wide_frame)
                panorama_sequence_tick(raw_wide_frame)
                pano_view = raw_wide_frame.copy()
                panorama_draw_ui(pano_view)
                panorama_draw_capture_progress(pano_view)
                # Show the live telephoto feed while positioning so the user
                # can verify the actual narrow-field view, not just the wide
                # camera's estimated telephoto footprint.
                draw_telephoto_overlay(pano_view, tele_frame, current_zoom())
                panorama_draw_stitch_notice(pano_view)
                h_p, w_p = pano_view.shape[:2]
                display_scale_x = w_p / SCREEN_WIDTH
                display_scale_y = h_p / SCREEN_HEIGHT
                displayed_frame = raw_wide_frame.copy()
                display = cv2.resize(pano_view, (SCREEN_WIDTH, SCREEN_HEIGHT), interpolation=cv2.INTER_LINEAR)
                cv2.imshow(window, display)
                pano_key = cv2.waitKey(1) & 0xFF
                if pano_key in (27, ord("p"), ord("P")):
                    send_motor_message("stop")
                    panorama_mode = False
                    panorama_sequence_active = False
                    panorama_sequence_state = "ABORTED"
                    panorama_dragging = False
                    panorama_rect = None
                    panorama_alignment_state = "SELECTING"
                    panorama_manual_baseline = None
                    panorama_manual_was_moving = False
                    panorama_manual_settle_until = 0.0
                    panorama_grid_shift_remainder[:] = (0.0, 0.0)
                    print("Panorama alignment test exited; tracker display restored.")
                elif pano_key in (10, 13):
                    if panorama_alignment_state == "SELECTING":
                        panorama_begin_slew(raw_wide_frame)
                    elif panorama_alignment_state == "MANUAL_READY":
                        print("PANORAMA: Alignment is ready. Use arrow keys for final correction, then press C to capture tile 01.", flush=True)
                    else:
                        print("PANORAMA: Initial positioning is already in progress.")
                elif pano_key in (ord("c"), ord("C")):
                    if panorama_alignment_state != "MANUAL_READY":
                        print("PANORAMA: Align tile 01 first (ENTER), then press C to start all tiles.", flush=True)
                    elif panorama_sequence_active:
                        print("PANORAMA: The full tile sequence is already running.", flush=True)
                    elif not panorama_done.is_set():
                        print("PANORAMA: A still capture is already in progress.", flush=True)
                    else:
                        panorama_start_sequence(raw_wide_frame)
                continue

            height, width = frame.shape[:2]
            motion_detection_frame = frame.copy()
            center_x = width // 2 + int(round(TELE_BORESIGHT_OFFSET_X * current_zoom()))
            center_y = height // 2 + int(round(TELE_BORESIGHT_OFFSET_Y * current_zoom()))
            target_dx = None
            target_dy = None

            if tracking and tracker is not None:
                success, box = tracker.update(frame)
                if success:
                    x, y, w, h = [int(v) for v in box]
                    appearance_score = check_target_appearance(frame, (x, y, w, h))
                    # This is an appearance-match estimate, not an OpenCV tracker's
                    # internal certainty. Smooth it to avoid flickering UI.
                    raw_confidence = max(0.0, min(1.0, (appearance_score - 0.15) / 0.75))
                    tracking_confidence = (raw_confidence if tracking_confidence is None
                                           else 0.70 * tracking_confidence + 0.30 * raw_confidence)
                    if appearance_score < APPEARANCE_MATCH_THRESHOLD:
                        appearance_failures += 1
                    else:
                        appearance_failures = 0
                    if appearance_failures >= APPEARANCE_FAILURE_FRAMES:
                        success = False
                        print("Target appearance check failed "
                              f"({appearance_score:.2f}); starting recovery.")

                if success:
                    x, y, w, h = [int(v) for v in box]
                    last_good_box = (x, y, w, h)
                    measured_center = (x + w // 2, y + h // 2)
                    tracking_history.append(measured_center)
                    motion_samples.append((time.monotonic(), measured_center[0], measured_center[1]))
                    lost_since = None
                    recovery_score = 0.0
                    target_x, target_y = x + w // 2, y + h // 2
                    target_dx, target_dy = target_x - center_x, target_y - center_y
                    distance = math.sqrt(target_dx ** 2 + target_dy ** 2)
                    angle_x = target_dx * (H_FOV / current_zoom()) / width
                    angle_y = target_dy * (V_FOV / current_zoom()) / height
                    # Preserve a clean image for background optical flow before
                    # drawing tracking overlays into the displayed frame.
                    background_flow_frame = frame.copy() if auto_follow_active else frame

                    # Draw a short recent path so motion and tracker jitter are visible.
                    points = list(tracking_history)
                    for trail_index in range(1, len(points)):
                        age_fraction = trail_index / max(1, len(points) - 1)
                        trail_color = (0, int(90 + 165 * age_fraction), 255)
                        cv2.line(frame, points[trail_index - 1], points[trail_index],
                                 trail_color, 2, cv2.LINE_AA)
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.drawMarker(frame, (target_x, target_y), (0, 255, 255), cv2.MARKER_CROSS, 22, 2)
                    cv2.line(frame, (center_x, center_y), (target_x, target_y), (0, 255, 255), 2)
                    if predictive_enabled:
                        prediction = predicted_target_center()
                        if prediction is not None:
                            cv2.drawMarker(frame, prediction, (255, 100, 0),
                                           cv2.MARKER_TILTED_CROSS, 20, 2)
                            cv2.putText(frame, "PREDICTED", (prediction[0] + 12, prediction[1] - 10),
                                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 150, 0), 1, cv2.LINE_AA)
                    status = "TRACKING"
                    confidence_pct = int(round((tracking_confidence or 0.0) * 100))
                    if confidence_pct >= 70:
                        confidence_color = (0, 210, 0)
                        confidence_label = "GOOD"
                    elif confidence_pct >= 40:
                        confidence_color = (0, 190, 255)
                        confidence_label = "FAIR"
                    else:
                        confidence_color = (0, 0, 255)
                        confidence_label = "LOW"
                    cv2.putText(frame, f"APPEARANCE MATCH: {confidence_label} {confidence_pct}%",
                                (25, 415), cv2.FONT_HERSHEY_SIMPLEX, 0.72, confidence_color, 2, cv2.LINE_AA)

                    cv2.putText(frame, f"TARGET X:{target_x} Y:{target_y}", (25, 75),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 255, 255), 2)
                    cv2.putText(frame, f"OFFSET X:{target_dx:+d} Y:{target_dy:+d} px", (25, 115),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 255, 255), 2)
                    cv2.putText(frame, f"DISTANCE: {distance:.1f} px", (25, 155),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 255, 255), 2)
                    cv2.putText(frame, f"ANGLE X:{angle_x:+.2f} Y:{angle_y:+.2f} deg", (25, 195),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 255, 255), 2)
                    # Convert zoomed pixel offsets back to 1x-equivalent pixels so
                    # the existing deadband and pulse thresholds retain the same
                    # angular meaning at every zoom level.
                    # Automatic centering uses measured position only. The
                    # image-motion predictor is intentionally not fed into
                    # motor control because gimbal motion contaminates it.
                    automatic_centering(
                        int(round(target_dx / current_zoom())),
                        int(round(target_dy / current_zoom())),
                        frame=background_flow_frame,
                        target_box=(x, y, w, h),
                        zoom=current_zoom(),
                    )
                else:
                    if lost_since is None:
                        lost_since = time.time()
                        stop_motor()
                        print("Tracking interrupted. Attempting target recovery...")
                    recovered, recovered_box, recovery_score = attempt_reacquire(frame)
                    if recovered:
                        x, y, w, h = recovered_box
                        tracking_history.append((x + w // 2, y + h // 2))
                        motion_samples.clear()
                        motion_samples.append((time.monotonic(), x + w // 2, y + h // 2))
                        tracking_confidence = max(0.0, min(1.0, (recovery_score - 0.15) / 0.75))
                        lost_since = None
                        status = "TARGET REACQUIRED"
                        cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 255), 2)
                    elif time.time() - lost_since <= RECOVERY_TIMEOUT:
                        status = f"SEARCHING FOR TARGET ({recovery_score:.2f})"
                        cv2.putText(frame, f"LAST APPEARANCE MATCH: {int(round((tracking_confidence or 0.0) * 100))}%",
                                    (25, 415), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 165, 255), 2, cv2.LINE_AA)
                        if last_good_box is not None:
                            lx, ly, lw, lh = last_good_box
                            radius = max(RECOVERY_MIN_SEARCH, int(max(lw, lh) * RECOVERY_SEARCH_SCALE))
                            sx1 = max(0, lx + lw // 2 - radius)
                            sy1 = max(0, ly + lh // 2 - radius)
                            sx2 = min(width - 1, lx + lw // 2 + radius)
                            sy2 = min(height - 1, ly + lh // 2 + radius)
                            cv2.rectangle(frame, (sx1, sy1), (sx2, sy2), (0, 165, 255), 1)
                    else:
                        tracking = False
                        tracker = None
                        target_template = None
                        lost_since = None
                        appearance_failures = 0
                        status = "TARGET LOST - CLICK TO REACQUIRE"
                        if auto_enabled:
                            auto_enabled = False
                            stop_motor()
                        print("Target recovery timed out. Click to select again.")
            elif auto_enabled:
                auto_enabled = False
                stop_motor()

            visible_motion_candidates = update_motion_candidates(motion_detection_frame)
            cv2.drawMarker(frame, (center_x, center_y), (255, 0, 0), cv2.MARKER_CROSS, 30, 2)
            # Keep a clean zoomed image for mouse selection; UI overlays are not
            # included in the target-selection pixels.
            selection_frame = frame.copy()
            if motion_detection_enabled and not auto_enabled:
                draw_motion_candidates(frame, visible_motion_candidates, motion_detection_frame)
            else:
                motion_candidate_ui_rects.clear()
            draw_telephoto_overlay(frame, tele_frame, current_zoom())

            current_time = time.time()
            elapsed = current_time - previous_time
            if elapsed > 0:
                instant_fps = 1.0 / elapsed
                fps = fps * 0.8 + instant_fps * 0.2
            previous_time = current_time
            frame_age = max(0, current_time - frame_time)
            mode_text = "AUTO CENTERING" if auto_enabled else "MANUAL MODE"

            cv2.putText(frame, status, (25, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
            cv2.putText(frame, mode_text, (25, 235), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                        (0, 255, 0) if auto_enabled else (255, 255, 255), 2)
            cv2.putText(frame, f"DWARF: {DWARF_IP}", (25, 270),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, (200, 220, 255), 1, cv2.LINE_AA)
            cv2.putText(frame, f"PREDICTIVE RECOVERY: {'ON' if predictive_enabled else 'OFF'} [P]",
                        (25, 300), cv2.FONT_HERSHEY_SIMPLEX, 0.58,
                        (255, 150, 0) if predictive_enabled else (190, 190, 190), 1, cv2.LINE_AA)

            # Live auto-controller diagnostics are drawn on the GUI so the
            # user does not need to keep the PowerShell console visible.
            if not auto_enabled:
                auto_mode_label = "OFF"
                auto_reason = "Automatic centering disabled"
            elif auto_follow_active:
                auto_mode_label = "SUSTAINED FOLLOW"
                auto_reason = ("Following measured target motion" if auto_motor_active
                               else "Follow active; motor currently stopped")
            elif auto_follow_probe_until > time.monotonic():
                auto_mode_label = "MEASURING MOTION"
                auto_reason = "Camera held still to measure target drift"
            elif auto_precision_active:
                auto_mode_label = "PRECISION CORRECTION"
                auto_reason = "Short correction pulse / reassessing"
            elif auto_continuous_active:
                auto_mode_label = "CONTINUOUS CENTERING"
                auto_reason = "Correcting target position"
            elif auto_motor_active:
                auto_mode_label = "MOTOR ACTIVE"
                auto_reason = "Motor command engaged"
            else:
                auto_mode_label = "CENTERING / HOLD"
                auto_reason = "Waiting for position error or motion probe"

            target_vx, target_vy = auto_target_velocity
            motor_label = "MOVING" if auto_motor_active else "STOPPED"
            if auto_follow_active and auto_follow_velocity_time > 0.0:
                probe_age = max(0.0, time.monotonic() - auto_follow_velocity_time)
                follow_label = f"Velocity estimate updated: {probe_age:.1f}s ago"
            else:
                follow_label = "Velocity estimate: inactive"

            diag_lines = [
                f"AUTO STATUS: {auto_mode_label}",
                f"MOTOR: {motor_label}   |   {auto_reason}",
                f"TARGET SPEED: X {target_vx:+.1f}, Y {target_vy:+.1f} px/s",
                follow_label,
            ]
            diag_x, diag_y = max(25, width - 510), 42
            diag_font, diag_scale, diag_thickness = cv2.FONT_HERSHEY_SIMPLEX, 0.52, 1
            diag_width = max(cv2.getTextSize(line, diag_font, diag_scale, diag_thickness)[0][0]
                             for line in diag_lines)
            diag_height = 23 * len(diag_lines) + 14
            cv2.rectangle(frame, (diag_x - 10, diag_y - 22),
                          (min(width - 8, diag_x + diag_width + 10), diag_y + diag_height - 8),
                          (18, 18, 18), -1)
            for diag_index, diag_line in enumerate(diag_lines):
                diag_color = ((80, 230, 255) if diag_index == 0 and auto_follow_active
                              else (100, 240, 100) if diag_index == 0 and auto_enabled
                              else (220, 220, 220))
                cv2.putText(frame, diag_line, (diag_x, diag_y + diag_index * 23),
                            diag_font, diag_scale, diag_color, diag_thickness, cv2.LINE_AA)

            filter_color = (0, 220, 0) if current_filter != "UNKNOWN" else (0, 190, 255)
            filter_label = f"FILTER: {current_filter} (LAST SENT)"
            filter_origin = (245, 338)  # To the right of the zoom button, not underneath it.
            filter_size = cv2.getTextSize(
                filter_label, cv2.FONT_HERSHEY_SIMPLEX, 0.58, 1
            )[0]
            cv2.rectangle(
                frame,
                (filter_origin[0] - 7, filter_origin[1] - filter_size[1] - 7),
                (filter_origin[0] + filter_size[0] + 7, filter_origin[1] + 7),
                (20, 20, 20), -1
            )
            cv2.putText(frame, filter_label, filter_origin,
                        cv2.FONT_HERSHEY_SIMPLEX, 0.58, filter_color, 1, cv2.LINE_AA)
            draw_battery_indicator(frame)
            draw_zoom_control(frame)
            draw_box_size_control(frame)
            draw_motion_detection_control(frame)
            draw_selection_preview(frame)
            cv2.putText(frame, f"VIDEO DELAY: {frame_age:.2f}s", (25, height - 75),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)
            cv2.putText(frame, f"PROCESSING FPS: {fps:.1f}", (25, height - 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)

            # Recording controls are drawn into the display only, never into saved video.
            draw_recording_controls(frame)

            legend_lines = [
                "UP ARROW     Hold: Move up",
                "DOWN ARROW   Hold: Move down",
                "LEFT ARROW   Hold: Move left",
                "RIGHT ARROW  Hold: Move right",
                "1  Select Astro filter",
                "2  Select Duo-Band filter",
                "A  Run autofocus",
                "B  Box size: AUTO / S / M / L",
                "C  Clear tracking",
                "F  Toggle fullscreen",
                "P  Toggle predictive recovery",
                "M  Toggle motion finder",
                "Q  Quit",
                "T  Toggle auto centering",
                "Z  Cycle wide zoom: 1x / 2x / 4x"
            ]
            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.55
            thickness = 1
            line_height = 25
            padding = 12
            text_width = max(cv2.getTextSize(line, font, font_scale, thickness)[0][0]
                             for line in legend_lines)
            legend_width = text_width + padding * 2
            legend_height = len(legend_lines) * line_height + padding * 2
            legend_x = width - legend_width - 20
            legend_y = height - legend_height - 20
            overlay = frame.copy()
            cv2.rectangle(overlay, (legend_x, legend_y),
                          (legend_x + legend_width, legend_y + legend_height), (20, 20, 20), -1)
            cv2.addWeighted(overlay, 0.65, frame, 0.35, 0, frame)
            for i, line in enumerate(legend_lines):
                text_y = legend_y + padding + (i + 1) * line_height - 5
                cv2.putText(frame, line, (legend_x + padding, text_y), font, font_scale,
                            (230, 230, 230), thickness, cv2.LINE_AA)

            display = cv2.resize(frame, (SCREEN_WIDTH, SCREEN_HEIGHT), interpolation=cv2.INTER_LINEAR)
            display_scale_x = width / SCREEN_WIDTH
            display_scale_y = height / SCREEN_HEIGHT
            displayed_frame = selection_frame
            cv2.imshow(window, display)
            key = cv2.waitKey(1) & 0xFF

            if key == ord("q"):
                break
            elif key == ord("1"):
                if send_device_command("filter", filter="astro"):
                    current_filter = "ASTRO"
                    print("Requested filter: Astro.")
            elif key == ord("2"):
                if send_device_command("filter", filter="duo-band"):
                    current_filter = "DUO-BAND"
                    print("Requested filter: Duo-Band.")
            elif key in (ord("a"), ord("A")):
                if send_device_command("autofocus"):
                    print("Requested autofocus.")
            elif key == ord("c"):
                tracker = None
                tracking = False
                target_template = None
                last_good_box = None
                lost_since = None
                appearance_failures = 0
                tracking_confidence = None
                tracking_history.clear()
                motion_samples.clear()
                status = "TRACKING CLEARED"
                auto_enabled = False
                auto_pulse_until = 0
                auto_next_correction = 0
                stop_motor()
            elif key == ord("t"):
                if tracking:
                    auto_enabled = not auto_enabled
                    auto_pulse_until = 0
                    auto_next_correction = 0
                    stop_motor()
                    print("Automatic centering " + ("ENABLED" if auto_enabled else "DISABLED"))
                else:
                    print("Click an object before enabling automatic centering.")
            elif key == ord("z"):
                cycle_zoom()
            elif key == ord("b"):
                cycle_box_size_mode()
            elif key in (ord("m"), ord("M")):
                if auto_enabled:
                    print("Disable automatic centering before enabling motion detection.")
                else:
                    motion_detection_enabled = not motion_detection_enabled
                    reset_motion_detection_history()
                    print("Motion detection " + ("ENABLED" if motion_detection_enabled else "DISABLED"))
            elif key in (ord("p"), ord("P")):
                panorama_mode = True
                panorama_sequence_active = False
                panorama_sequence_state = "IDLE"
                panorama_tile_index = 0
                panorama_tile_total = 0
                panorama_session_dir = None
                panorama_review_image = None
                panorama_crop_rect = None
                panorama_crop_dragging = False
                panorama_rect = None
                panorama_master_rect = None
                panorama_scene_transform = np.eye(3, dtype=np.float64)
                panorama_dragging = False
                auto_enabled = False
                motion_detection_enabled = False
                stop_motor()
                panorama_alignment_state = "SELECTING"
                panorama_slew_target = None
                panorama_slew_shift = np.array([0.0, 0.0], dtype=np.float32)
                panorama_slew_transform = np.eye(3, dtype=np.float64)
                panorama_flow_previous_gray = None
                panorama_slew_start_gray = None
                panorama_slew_start_points = None
                panorama_slew_track_points = None
                panorama_slew_pulse_until = 0.0
                panorama_slew_settle_until = 0.0
                panorama_slew_final_settle_until = 0.0
                panorama_slew_final_settle_start_transform = None
                panorama_slew_pulse_count = 0
                panorama_slew_no_flow_count = 0
                panorama_manual_baseline = None
                panorama_manual_was_moving = False
                panorama_manual_settle_until = 0.0
                panorama_grid_shift_remainder[:] = (0.0, 0.0)
                panorama_alignment_message = "Draw an area, then press ENTER to slew to tile 01."
                print("PANORAMA: drag a wide-view area; ENTER aligns tile 01; C starts automatic capture of ALL tiles in order. P/ESC exits.", flush=True)
            elif key in (ord("v"), ord("V")):
                predictive_enabled = not predictive_enabled
                motion_samples.clear()
                if tracking and last_good_box is not None:
                    bx, by, bw, bh = last_good_box
                    motion_samples.append((time.monotonic(), bx + bw // 2, by + bh // 2))
                print("Predictive recovery " + ("ENABLED" if predictive_enabled else "DISABLED"))
            elif key == ord("f"):
                fullscreen = not fullscreen
                cv2.setWindowProperty(window, cv2.WND_PROP_FULLSCREEN,
                                      cv2.WINDOW_FULLSCREEN if fullscreen else cv2.WINDOW_NORMAL)

    finally:
        running = False
        auto_enabled = False
        motion_detection_enabled = False
        reset_motion_detection_history()
        stop_motor()
        if recording_start_thread is not None and recording_start_thread.is_alive():
            recording_start_thread.join(timeout=3)
        if recording_processes:
            stop_recording()
        reader.join(timeout=2)
        battery_reader.join(timeout=2)
        cap.release()
        if tele_reader is not None:
            tele_reader.join(timeout=2)
        if tele_cap is not None:
            tele_cap.release()
        motor_socket.close()
        cv2.destroyAllWindows()
        print("Tracker closed.")


if __name__ == "__main__":
    main()




















