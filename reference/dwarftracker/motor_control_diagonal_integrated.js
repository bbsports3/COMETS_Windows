
import { DwarfClient, DeviceType, Command } from "@alikh/dwarflab-sdk";
import WebSocket from "ws";
import dgram from "node:dgram";
import net from "node:net";
import fs from "node:fs/promises";
import path from "node:path";

const HOME_DWARF_IP = "192.168.1.181";
const HOTSPOT_DWARF_IP = "192.168.88.1";
const PORT = 8765;
const PYTHON_BATTERY_PORT = 8766;

const MOTOR_STRENGTH = 0.30;
const WATCHDOG_MS = 350;

const FILTER_COMMAND = 16703;
const FILTER_PARAM_ID = "72339069014638605";
const FILTER_VALUES = { astro: 1, "duo-band": 2 };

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

let dwarf = null;
let connectedHost = null;
let batteryUnsubscribe = null;
let teleCameraOpened = false;
let panoramaCaptureBusy = false;

const server = dgram.createSocket("udp4");

let currentDirection = null;
let lastCommandTime = 0;
let stopTimer = null;

function canReachRtsp(host, timeoutMs = 1500) {
    return new Promise(resolve => {
        const client = net.createConnection({ host, port: 554 });
        let settled = false;

        const finish = result => {
            if (settled) return;
            settled = true;
            client.destroy();
            resolve(result);
        };

        client.setTimeout(timeoutMs);
        client.once("connect", () => finish(true));
        client.once("timeout", () => finish(false));
        client.once("error", () => finish(false));
    });
}

async function connectToDwarf() {
    const candidates = [HOME_DWARF_IP, HOTSPOT_DWARF_IP];

    for (const host of candidates) {
        console.log(`Checking DWARF Mini at ${host}...`);

        if (!(await canReachRtsp(host))) {
            console.log(`No RTSP response at ${host}.`);
            continue;
        }

        console.log(`RTSP service found at ${host}; connecting motor controller...`);

        const candidate = new DwarfClient({
            host,
            deviceType: DeviceType.DWARF_MINI,
            WebSocket
        });

        try {
            await candidate.connect();
            dwarf = candidate;
            connectedHost = host;
            console.log(`Connected to DWARF Mini at ${connectedHost}.`);
            return;
        } catch (error) {
            console.error(`SDK connection failed at ${host}:`, error.message || error);
            try {
                candidate.disconnect();
            } catch {}
        }
    }

    throw new Error(
        "Could not connect to the DWARF Mini at 192.168.1.181 or 192.168.88.1."
    );
}

function startBatteryNotifications() {
    if (!dwarf) return;

    batteryUnsubscribe = dwarf.on(Command.NOTIFY_ELE, (packet, decoded) => {
        const rawLevel = decoded?.percentage ?? decoded?.level;
        const level = Number(rawLevel);

        if (
            rawLevel === undefined ||
            rawLevel === null ||
            !Number.isFinite(level) ||
            level < 0 ||
            level > 100
        ) {
            console.log("Received battery notification with an invalid level:", decoded);
            return;
        }

        const message = Buffer.from(JSON.stringify({
            action: "battery",
            level: Math.round(level)
        }));

        server.send(message, PYTHON_BATTERY_PORT, "127.0.0.1", error => {
            if (error) {
                console.error("Could not forward battery level:", error.message);
            }
        });

        console.log(`DWARF Mini battery: ${Math.round(level)}%`);
    });

    console.log("Listening for DWARF Mini battery notifications.");
}

async function setFilter(filter) {
    const value = FILTER_VALUES[filter];

    if (value === undefined) {
        console.error(`Unknown filter selection: ${filter}`);
        return;
    }

    if (!dwarf) {
        console.error("Cannot switch filter: DWARF Mini is not connected.");
        return;
    }

    try {
        await dwarf.sendCommandNoWait(FILTER_COMMAND, {
            paramId: FILTER_PARAM_ID,
            value
        });

        console.log(`Filter command sent: ${filter === "astro" ? "Astro" : "Duo-Band"}.`);
    } catch (error) {
        console.error("Filter switch command failed:", error.message || error);
    }
}

async function runAutofocus() {
    if (!dwarf) {
        console.error("Cannot autofocus: DWARF Mini is not connected.");
        return;
    }

    try {
        console.log("Starting DWARF Mini autofocus...");
        await dwarf.focus.autoFocus();
        console.log("Autofocus command completed.");
    } catch (error) {
        console.error("Autofocus failed:", error.message || error);
    }
}

function stopMotor() {
    currentDirection = null;

    try {
        dwarf.motor.joystickStop();
        console.log("Motor stopped.");
    } catch (error) {
        console.error("Motor stop error:", error);
    }
}

function setDirection(direction, strength = MOTOR_STRENGTH) {
    if (!(direction in directions)) return;

    const safeStrength = Math.max(0.02, Math.min(0.35, Number(strength)));
    lastCommandTime = Date.now();

    const directionChanged = currentDirection !== direction;
    currentDirection = direction;

    if (directionChanged) {
        console.log(`Moving ${direction.replace("_", "+")} at ${safeStrength.toFixed(3)}`);
    }

    try {
        dwarf.motor.joystick(directions[direction], safeStrength);
    } catch (error) {
        console.error("Motor command error:", error);
        stopMotor();
    }
}

// Find the device album media array.
function findMediaArray(value, depth = 0) {
    if (depth > 6 || value == null) return null;

    if (Array.isArray(value)) {
        if (value.some(x =>
            x && typeof x === "object" &&
            "filePath" in x && "camId" in x
        )) return value;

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

// Capture one native telephoto still and download it to the PC.
async function captureTeleStill(outputDir, replyPort, requestId) {
    const reply = payload => server.send(
        Buffer.from(JSON.stringify({
            action: "panorama_capture_result",
            requestId,
            ...payload
        })),
        replyPort,
        "127.0.0.1"
    );

    if (!dwarf || panoramaCaptureBusy) {
        reply({
            error: panoramaCaptureBusy
                ? "A panorama still is already in progress."
                : "DWARF SDK is not connected."
        });
        return;
    }

    panoramaCaptureBusy = true;

    try {
        if (!teleCameraOpened) {
            console.log("Opening DWARF Mini telephoto camera...");
            await dwarf.cameraTele.openCamera();
            teleCameraOpened = true;
        }

        await fs.mkdir(outputDir, { recursive: true });

        const getMedia = async () => {
            const response = await dwarf.album.getMediaList(0, 0, 100);
            const items = findMediaArray(response);

            if (!items) {
                throw new Error("Could not identify the device album media list.");
            }

            return items;
        };

        const before = await getMedia();
        const existing = new Set(
            before.map(x => x.filePath).filter(Boolean)
        );

        console.log("Taking telephoto still...");
        await dwarf.cameraTele.takePhoto();

        const deadline = Date.now() + 30000;
        let item = null;

        while (Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 1000));

            const after = await getMedia();

            item = after.find(x =>
                Number(x.camId) === 0 &&
                x.filePath &&
                !existing.has(x.filePath)
            );

            if (item) break;
        }

        if (!item) {
            throw new Error(
                "Timed out waiting for the telephoto still in the device album."
            );
        }

        console.log("Telephoto still found. Downloading...");

        const response = await fetch(
            dwarf.album.fileUrl(item.filePath, connectedHost)
        );

        if (!response.ok) {
            throw new Error(`Photo download HTTP ${response.status}`);
        }

        const bytes = Buffer.from(await response.arrayBuffer());

        const ext = path.extname(item.fileName || item.filePath) || ".jpg";
        const safeExt = /^\.[a-z0-9]{1,8}$/i.test(ext) ? ext : ".jpg";

        const destination = path.join(
            outputDir,
            `tile_${Date.now()}${safeExt}`
        );

        await fs.writeFile(destination, bytes);

        reply({
            filePath: destination,
            bytes: bytes.length
        });

        console.log(
            `Panorama still saved: ${destination} (${bytes.length} bytes)`
        );
    } catch (error) {
        console.error(
            "Panorama still capture failed:",
            error.message || error
        );

        reply({
            error: error?.message || String(error)
        });
    } finally {
        panoramaCaptureBusy = false;
    }
}

async function main() {
    await connectToDwarf();

    startBatteryNotifications();

    server.on("message", message => {
        try {
            const command = JSON.parse(message.toString());

            if (command.action === "move") {
                setDirection(command.direction, command.strength);
            } else if (command.action === "stop") {
                lastCommandTime = Date.now();
                stopMotor();
            } else if (command.action === "filter") {
                setFilter(command.filter);
            } else if (command.action === "autofocus") {
                runAutofocus();
            } else if (command.action === "panorama_capture") {
                captureTeleStill(
                    command.outputDir,
                    Number(command.replyPort),
                    String(command.requestId)
                );
            }
        } catch (error) {
            console.error("Invalid command:", error);
        }
    });

    server.bind(PORT, "127.0.0.1", () => {
        console.log(`Motor control listening on localhost:${PORT}`);
        console.log(`Battery updates forwarded to localhost:${PYTHON_BATTERY_PORT}`);
        console.log(`Motor strength: ${MOTOR_STRENGTH}`);
        console.log("Diagonal movement enabled.");
        console.log("Device controls: Astro (1), Duo-Band (2), autofocus (A).");
    });

    stopTimer = setInterval(() => {
        if (
            currentDirection !== null &&
            Date.now() - lastCommandTime > WATCHDOG_MS
        ) {
            console.log("Watchdog timeout.");
            stopMotor();
        }
    }, 100);
}

async function shutdown() {
    console.log("Stopping motor and disconnecting...");

    if (stopTimer) clearInterval(stopTimer);

    stopMotor();

    if (typeof batteryUnsubscribe === "function") {
        batteryUnsubscribe();
    }

    server.close();

    try {
        if (dwarf) dwarf.disconnect();
    } catch {}

    process.exit(0);
}

process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

main().catch(error => {
    console.error("Could not start motor control:", error);
    process.exitCode = 1;
});
