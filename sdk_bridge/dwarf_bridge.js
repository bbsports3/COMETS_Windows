import { DwarfClient, DeviceType, Command } from "@alikh/dwarflab-sdk";
import WebSocket from "ws";
import fs from "node:fs/promises";
import path from "node:path";

const host = process.argv[2];

if (!host) {
    console.error("No DWARF Mini IP address supplied.");
    process.exit(1);
}

const directions = {
    right: 0,
    up: 90,
    left: 180,
    down: 270,
    up_right: 45,
    down_right: 315,
    up_left: 135,
    down_left: 225
};

const MOTOR_STRENGTH = 0.30;
const MAX_STRENGTH = 0.35;
const WATCHDOG_MS = 350;
const WATCHDOG_INTERVAL_MS = 100;

const FILTER_COMMAND = Command.PARAM_SET_GENERAL_INT_PARAM;
const FILTER_PARAM_ID = "72339069014638605";
const FILTER_VALUES = { astro: 1, "duo-band": 2 };

let dwarf = null;
let batteryUnsubscribe = null;
let focusPositionUnsubscribe = null;
let shuttingDown = false;
let cameraReady = false;
let captureInProgress = false;
let currentDirection = null;
let lastCommandTime = 0;
let stopTimer = null;
let inputBuffer = "";
let motorQueue = Promise.resolve();
let cameraQueue = Promise.resolve();
let motorGeneration = 0;

function report(event, details = {}) {
    console.log(JSON.stringify({ event, ...details }));
}

async function ensureTeleCameraReady() {
    if (!dwarf || !dwarf.connected) {
        throw new Error("DWARF Mini is not connected.");
    }
    if (!cameraReady) {
        await dwarf.cameraTele.openCamera();
        cameraReady = true;
    }
}

async function fetchTeleCameraParameters() {
    const response = await fetch(`http://${host}:8082/shootingMode/getParamAndSetting`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ modeId: 2 }),
        signal: AbortSignal.timeout(5000)
    });
    if (!response.ok) {
        throw new Error(`Mini settings endpoint returned HTTP ${response.status}.`);
    }
    const payload = await response.json();
    if (payload?.code !== 0 || !payload?.data) {
        throw new Error("Mini did not return camera settings for Astro mode.");
    }
    const tele = (payload.data.cameraParams || []).find(
        camera => Number(camera.cameraId) === 0
    );
    if (!tele) {
        throw new Error("Mini response did not include telephoto camera settings.");
    }
    return tele;
}

function parseShutterMilliseconds(name) {
    if (typeof name !== "string") return null;
    const shutter = name.trim();
    const fraction = shutter.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
    const seconds = fraction
        ? Number(fraction[1]) / Number(fraction[2])
        : Number(shutter);
    return Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds * 1000) : null;
}

function findParameterIndex(parameter, matchesValue) {
    const values = Array.isArray(parameter?.values) ? parameter.values : [];
    const match = values.find(item => matchesValue(item));
    const index = Number(match?.value);
    return Number.isInteger(index) && index >= 0 ? index : null;
}

async function cameraOperation(action, operation) {
    try {
        await operation();
        report("camera_command_result", {
            action,
            success: true,
            message: action === "autofocus"
                ? "Autofocus command accepted by the DWARF Mini."
                : `${action.replaceAll("_", " ")} command sent.`
        });
    } catch (error) {
        report("camera_command_result", {
            action,
            success: false,
            message: error?.message || String(error)
        });
    }
}

function queueCameraOperation(action, operation) {
    cameraQueue = cameraQueue.then(() => cameraOperation(action, operation));
    return cameraQueue;
}

function findMediaArray(value, depth = 0) {
    if (depth > 6 || value == null) return null;
    if (Array.isArray(value)) {
        if (value.some(x => x && typeof x === "object" && "filePath" in x && "camId" in x)) return value;
        for (const item of value) {
            const found = findMediaArray(item, depth + 1);
            if (found) return found;
        }
    } else if (typeof value === "object") {
        for (const item of Object.values(value)) {
            const found = findMediaArray(item, depth + 1);
            if (found) return found;
        }
    }
    return null;
}

async function getMedia() {
    const response = await dwarf.album.getMediaList(0, 0, 100);
    const items = findMediaArray(response);
    if (!items) throw new Error("Could not identify device album media list.");
    return items;
}

async function capturePhoto(outputDir) {
    if (captureInProgress) throw new Error("A photo capture is already in progress.");
    if (!dwarf || !dwarf.connected) throw new Error("DWARF Mini is not connected.");
    if (!outputDir) throw new Error("Mosaic output folder was not supplied.");
    captureInProgress = true;
    try {
        await fs.mkdir(outputDir, { recursive: true });
        await ensureTeleCameraReady();
        const before = await getMedia();
        const existing = new Set(before.map(x => x.filePath).filter(Boolean));
        await dwarf.cameraTele.takePhoto();
        const deadline = Date.now() + 30000;
        let item = null;
        while (Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 1000));
            const after = await getMedia();
            item = after.find(x => Number(x.camId) === 0 && x.filePath && !existing.has(x.filePath));
            if (item) break;
        }
        if (!item) throw new Error("Timed out waiting for the new telephoto still.");
        const url = dwarf.album.fileUrl(item.filePath, host);
        const response = await fetch(url);
        if (!response.ok) throw new Error(`Photo download HTTP ${response.status}`);
        const bytes = Buffer.from(await response.arrayBuffer());
        const ext = path.extname(item.filePath) || ".jpg";
        const destination = path.join(outputDir, `tile_${Date.now()}${ext}`);
        await fs.writeFile(destination, bytes);
        report("photo_captured", { path: destination });
    } finally {
        captureInProgress = false;
    }
}

function queueMotorOperation(operation) {
    motorQueue = motorQueue.then(operation).catch(error => {
        report("motor_error", { message: error?.message || String(error) });
    });
    return motorQueue;
}

function stopMotor(reason = "requested") {
    motorGeneration++;
    currentDirection = null;
    return queueMotorOperation(async () => {
        if (!dwarf) return;
        try {
            await dwarf.motor.joystickStop();
            report("motor_stopped", { reason });
        } catch (error) {
            report("motor_error", { message: error?.message || String(error) });
        }
    });
}

function moveMotor(direction, strength = MOTOR_STRENGTH) {
    if (shuttingDown || !dwarf || !dwarf.connected) {
        report("motor_error", { message: "Telescope is not connected." });
        return;
    }
    if (!Object.prototype.hasOwnProperty.call(directions, direction)) {
        report("motor_error", { message: "Invalid motor direction." });
        return;
    }
    const requestedStrength = Number(strength);
    if (!Number.isFinite(requestedStrength)) {
        report("motor_error", { message: "Invalid motor strength." });
        return;
    }
    const safeStrength = Math.max(0.02, Math.min(MAX_STRENGTH, requestedStrength));
    const directionChanged = currentDirection !== direction;
    if (directionChanged) motorGeneration++;
    const commandGeneration = motorGeneration;
    currentDirection = direction;
    lastCommandTime = Date.now();
    queueMotorOperation(async () => {
        if (shuttingDown || commandGeneration !== motorGeneration || currentDirection !== direction || !dwarf || !dwarf.connected) return;
        try {
            await dwarf.motor.joystick(directions[direction], safeStrength);
            if (directionChanged) report("motor_moving", { direction, strength: safeStrength });
        } catch (error) {
            report("motor_error", { message: error?.message || String(error) });
            if (commandGeneration === motorGeneration) {
                motorGeneration++;
                currentDirection = null;
                try {
                    await dwarf.motor.joystickStop();
                    report("motor_stopped", { reason: "command_error" });
                } catch (stopError) {
                    report("motor_error", { message: stopError?.message || String(stopError) });
                }
            }
        }
    });
}

function startWatchdog() {
    stopTimer = setInterval(() => {
        if (currentDirection !== null && Date.now() - lastCommandTime > WATCHDOG_MS) {
            stopMotor("watchdog_timeout");
        }
    }, WATCHDOG_INTERVAL_MS);
}

async function handleCommand(command) {
    if (typeof command === "string") {
        if (command.trim().toLowerCase() === "shutdown") await shutdown();
        return;
    }
    if (!command || typeof command !== "object") return;

    if (command.action === "move") {
        moveMotor(command.direction, command.strength);
    } else if (command.action === "stop") {
        await stopMotor("user_requested");
    } else if (command.action === "capture_photo") {
        try {
            await capturePhoto(command.outputDir);
        } catch (error) {
            report("photo_capture_failed", { message: error?.message || String(error) });
        }
    } else if (command.action === "camera_focus_start") {
        if (![0, 1].includes(command.direction)) return;
        await queueCameraOperation("manual_focus", async () => {
            await ensureTeleCameraReady();
            await dwarf.focus.startManualContinuous(command.direction);
        });
    } else if (command.action === "camera_focus_step") {
        if (![0, 1].includes(command.direction)) return;
        try {
            await ensureTeleCameraReady();
            void dwarf.sendCommandNoWait(Command.FOCUS_MANUAL_SINGLE_STEP_FOCUS, { direction: command.direction });
            report("camera_focus_step_sent", { direction: command.direction });
        } catch (error) {
            report("camera_command_result", { action: "manual_focus_step", success: false, message: error?.message || String(error) });
        }
    } else if (command.action === "camera_focus_stop") {
        await queueCameraOperation("manual_focus_stop", async () => {
            await dwarf.focus.stopManualContinuous();
        });
    } else if (command.action === "camera_read_parameters") {
        // Read-only local HTTP catalog. Open the tele camera first, as the
        // Mini only returns current settings after its camera session is active.
        // Opening the camera does not change filter, gain, or exposure settings.
        try {
            await ensureTeleCameraReady();
            // Read-only SDK probe: ask the Mini for its standard tele camera
            // parameter list. This is separate from general integer params;
            // inspect the response to see whether the filter is exposed here.
            const probeStartedAt = Date.now();
            try {
                const sdkParams = await Promise.race([
                    dwarf.cameraTele.getAllParams(),
                    new Promise((_, reject) => {
                        setTimeout(() => reject(new Error("Timed out waiting 4 seconds for command 10036 response.")), 4000);
                    })
                ]);
                report("camera_sdk_all_params", {
                    elapsedMs: Date.now() - probeStartedAt,
                    response: sdkParams
                });
            } catch (sdkError) {
                report("camera_sdk_all_params", {
                    elapsedMs: Date.now() - probeStartedAt,
                    error: sdkError?.message || String(sdkError)
                });
            }
            const response = await fetch(
                `http://${host}:8082/shootingMode/getParamAndSetting`,
                {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ modeId: 2 }),
                    signal: AbortSignal.timeout(5000)
                }
            );
            if (!response.ok) {
                throw new Error(`Mini settings endpoint returned HTTP ${response.status}.`);
            }
            const payload = await response.json();
            if (payload?.code !== 0 || !payload?.data) {
                throw new Error("Mini did not return camera settings for Astro mode.");
            }
            const tele = (payload.data.cameraParams || []).find(
                camera => Number(camera.cameraId) === 0
            );
            if (!tele) {
                throw new Error("Mini response did not include telephoto camera settings.");
            }

            const general = Object.fromEntries(
                (tele.generalParams || []).map(param => [param.name, param.currentValue])
            );
            const special = tele.specialParams || {};
            const exp = special.exp || {};
            const gain = special.gain || {};
            const exposureIndex = exp.currentValue;
            const exposureName = (exp.values || []).find(
                item => Number(item.value) === Number(exposureIndex)
            )?.name ?? null;

            let exposureMs = null;
            if (typeof exposureName === "string") {
                const shutter = exposureName.trim();
                const fraction = shutter.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
                const seconds = fraction
                    ? Number(fraction[1]) / Number(fraction[2])
                    : Number(shutter);
                if (Number.isFinite(seconds) && seconds > 0) {
                    exposureMs = Math.round(seconds * 1000);
                }
            }

            report("camera_parameters", {
                filterValue: general.filterType ?? null,
                // The Mini HTTP endpoint's currentValue is the gain value itself,
                // not an index into values. Keep the catalog separately for writes.
                gain: Number.isFinite(Number(gain.currentValue)) ? Number(gain.currentValue) : null,
                exposure: exposureMs,
                exposureName,
                gainMode: gain.currentMode ?? null,
                exposureMode: exp.currentMode ?? null,
                // Include raw catalog state so readback mapping can be verified
                // without changing any camera settings.
                rawGainCurrentValue: gain.currentValue ?? null,
                rawGainValues: Array.isArray(gain.values) ? gain.values : null,
                rawExposureCurrentValue: exp.currentValue ?? null,
                rawExposureValues: Array.isArray(exp.values) ? exp.values : null
            });
        } catch (error) {
            report("camera_command_result", {
                action: "read_parameters",
                success: false,
                message: error?.message || String(error)
            });
        }
    } else if (command.action === "camera_set_filter") {
        const value = FILTER_VALUES[command.filter];
        if (value === undefined) {
            report("camera_command_result", {
                action: "filter",
                success: false,
                message: "Unsupported filter selection."
            });
            return;
        }
        await queueCameraOperation("filter", async () => {
            await ensureTeleCameraReady();
            await dwarf.sendCommandNoWait(FILTER_COMMAND, {
                paramId: FILTER_PARAM_ID,
                value
            });
        });
    } else if (command.action === "camera_set_gain") {
        const value = Number(command.value);
        if (!Number.isInteger(value) || value < 0 || value > 240) {
            report("camera_command_result", {
                action: "gain",
                success: false,
                message: "Gain must be an integer from 0 to 240."
            });
            return;
        }
        await queueCameraOperation("gain", async () => {
            await ensureTeleCameraReady();
            const tele = await fetchTeleCameraParameters();
            const gain = tele.specialParams?.gain;
            // Mini returns gain.values as the actual numeric choices, in
            // protocol-index order (not {name, value} catalog objects).
            const gainValues = Array.isArray(gain?.values) ? gain.values : [];
            const index = gainValues.findIndex(item =>
                Number(item) === value
            );
            if (index < 0) {
                throw new Error(
                    `Mini does not offer gain ${value}. Available gains: ${JSON.stringify(gainValues)}`
                );
            }
            // PARAM_SET_GAIN uses a packed int64 parameter ID plus mode and
            // the actual gain value. The live Mini notification identifies
            // tele gain as mode=1, section=1, camera=0, parameter=2:
            // 0x0101000000000002. Keep this as Long-compatible low/high parts;
            // a JS Number or decimal string can corrupt this 17-digit int64.
            const initialGain = gain?.currentValue ?? null;
            const initialGainMode = gain?.currentMode ?? null;
            const gainModeCommandSent = Number(gain?.currentMode) !== 1;
            if (gainModeCommandSent) {
                await dwarf.sendCommand(Command.CAMERA_TELE_SET_GAIN_MODE, { mode: 1 });
            }
            const gainParamId = {
                low: 2,
                high: 0x01010000,
                unsigned: false
            };
            await dwarf.sendCommand(Command.PARAM_SET_GAIN, {
                paramId: gainParamId,
                mode: 1,
                value
            });
            // Verify through the Mini's HTTP camera-settings endpoint.
            const verifyTele = await fetchTeleCameraParameters();
            const verifyGain = verifyTele.specialParams?.gain;
            const verifiedGain = Number(verifyGain?.currentValue);
            report("camera_gain_write_verification", {
                requestedGain: value,
                initialGain,
                initialGainMode,
                gainModeCommandSent,
                parameterId: "72339069014638594",
                parameterMode: 1,
                reportedGain: Number.isFinite(verifiedGain) ? verifiedGain : null,
                gainMode: verifyGain?.currentMode ?? null
            });
            if (Number.isFinite(Number(verifiedGain)) && Number(verifiedGain) !== value) {
                throw new Error(
                    `Mini reports gain ${verifiedGain} after requesting ${value}.`
                );
            }
        });
    } else if (command.action === "camera_set_exposure") {
        const value = Number(command.value);
        if (!Number.isInteger(value) || value < 1 || value > 90000) {
            report("camera_command_result", {
                action: "exposure",
                success: false,
                message: "Shutter speed must be an integer from 1 to 90000 milliseconds."
            });
            return;
        }
        await queueCameraOperation("exposure", async () => {
            await ensureTeleCameraReady();
            const tele = await fetchTeleCameraParameters();
            const exposure = tele.specialParams?.exp;
            const index = findParameterIndex(exposure, item => {
                const shutterMs = parseShutterMilliseconds(item?.name);
                return shutterMs !== null && shutterMs === value;
            });
            if (index === null) {
                const catalog = {
                    parameterKeys: exposure && typeof exposure === "object" ? Object.keys(exposure) : [],
                    values: Array.isArray(exposure?.values) ? exposure.values.slice(0, 40) : exposure ?? null
                };
                throw new Error(
                    `Mini did not provide a shutter index for ${value} ms. Raw exposure catalog: ${JSON.stringify(catalog)}`
                );
            }
            // ReqSetExp also expects "index", not the SDK helper's "value".
            await dwarf.sendCommand(Command.CAMERA_TELE_SET_EXP_MODE, { mode: 1 });
            await dwarf.sendCommand(Command.CAMERA_TELE_SET_EXP, { index });
        });
    } else if (command.action === "camera_auto_exposure") {
        await queueCameraOperation("auto_exposure", async () => {
            await ensureTeleCameraReady();
            await dwarf.cameraTele.setExposureMode(0);
        });
    } else if (command.action === "shutdown") {
        await shutdown();
    }
}

async function shutdown() {
    if (shuttingDown) return;
    shuttingDown = true;
    report("disconnecting");
    if (stopTimer) {
        clearInterval(stopTimer);
        stopTimer = null;
    }
    await stopMotor("shutdown");
    if (typeof focusPositionUnsubscribe === "function") {
        focusPositionUnsubscribe();
        focusPositionUnsubscribe = null;
    }
    if (typeof batteryUnsubscribe === "function") {
        batteryUnsubscribe();
        batteryUnsubscribe = null;
    }
    if (dwarf) {
        try {
            await dwarf.disconnect();
        } catch (error) {
            console.error("Disconnect error:", error?.message || error);
        }
        dwarf = null;
    }
    report("offline");
    process.exit(0);
}

async function main() {
    report("connecting", { host });
    dwarf = new DwarfClient({
        host,
        deviceType: DeviceType.DWARF_MINI,
        WebSocket,
        reconnect: true,
        reconnectDelay: 1000,
        maxReconnectDelay: 10000,
        requestTimeout: 10000,
        logLevel: "info"
    });
    await dwarf.connect();
    report("connected", { host, connected: dwarf.connected });
    focusPositionUnsubscribe = dwarf.on(Command.NOTIFY_FOCUS_POSITION, (packet, decoded) => {
        const position = Number(decoded?.pos);
        if (Number.isFinite(position)) report("focus_position", { position });
    });
    dwarf.onAnyNotification((packet, decoded) => {
        // Temporary read-only diagnostic: expose decoded notification payloads
        // to identify whether the Mini broadcasts current camera parameters.
        console.log("[DWARF_NOTIFICATION_RAW] " + JSON.stringify({
            cmd: packet?.cmd ?? null,
            moduleId: packet?.moduleId ?? null,
            decoded
        }));
    });
    batteryUnsubscribe = dwarf.on(Command.NOTIFY_ELE, (packet, decoded) => {
        const rawLevel = decoded?.percentage ?? decoded?.level;
        const level = Number(rawLevel);
        if (rawLevel === undefined || rawLevel === null || !Number.isFinite(level) || level < 0 || level > 100) {
            console.error("Invalid battery notification:", decoded);
            return;
        }
        report("battery", { level: Math.round(level) });
    });
    startWatchdog();
    report("listening", { message: "SDK bridge ready for telescope and motor commands." });
}

process.stdin.setEncoding("utf8");
process.stdin.on("data", data => {
    inputBuffer += data;
    while (inputBuffer.includes("\n")) {
        const newlineIndex = inputBuffer.indexOf("\n");
        const line = inputBuffer.slice(0, newlineIndex).trim();
        inputBuffer = inputBuffer.slice(newlineIndex + 1);
        if (!line) continue;
        try {
            const command = JSON.parse(line);
            handleCommand(command).catch(error => {
                console.error("Command handling error:", error?.message || error);
            });
        } catch {
            handleCommand(line).catch(error => {
                console.error("Command handling error:", error?.message || error);
            });
        }
    }
});
process.stdin.on("end", () => { shutdown(); });
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
main().catch(async error => {
    console.error("DWARF Mini SDK connection failed:", error?.message || error);
    if (dwarf) {
        try { await dwarf.disconnect(); } catch {}
        dwarf = null;
    }
    process.exitCode = 1;
});
