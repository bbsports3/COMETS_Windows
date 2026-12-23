
import { DwarfClient, DeviceType } from "@alikh/dwarflab-sdk";
import WebSocket from "ws";
import fs from "node:fs/promises";
import path from "node:path";
import readline from "node:readline";

// Keep stdout reserved for the Python line protocol.
// SDK diagnostics go to stderr.
console.log = (...args) =>
    process.stderr.write(args.map(String).join(" ") + "\n");

console.info = console.log;

console.warn = (...args) =>
    process.stderr.write(args.map(String).join(" ") + "\n");

const host = process.argv[2];
const outputDir = process.argv[3];

if (!host || !outputDir) {
    throw new Error(
        "Usage: node panorama_capture_worker.mjs HOST OUTPUT_DIR"
    );
}

await fs.mkdir(outputDir, { recursive: true });

function findMediaArray(value, depth = 0) {
    if (depth > 6 || value == null) return null;

    if (Array.isArray(value)) {
        if (
            value.some(
                x =>
                    x &&
                    typeof x === "object" &&
                    "filePath" in x &&
                    "camId" in x
            )
        ) {
            return value;
        }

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

async function getMedia(dwarf) {
    const response = await dwarf.album.getMediaList(0, 0, 100);
    const items = findMediaArray(response);

    if (!items) {
        throw new Error(
            "Could not identify device album media list."
        );
    }

    return items;
}

const dwarf = new DwarfClient({
    host,
    deviceType: DeviceType.DWARF_MINI,
    WebSocket,
    requestTimeout: 15000,
    logLevel: "info"
});

await dwarf.connect();
await dwarf.cameraTele.openCamera();

const rl = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity
});

for await (const line of rl) {
    const command = line.trim();

    if (command === "QUIT") break;
    if (command !== "CAPTURE") continue;

    try {
        // Record the existing album files so we can identify
        // the newly captured telephoto still.
        const before = await getMedia(dwarf);

        const existing = new Set(
            before.map(x => x.filePath).filter(Boolean)
        );

        // Capture one native telephoto still.
        await dwarf.cameraTele.takePhoto();

        const deadline = Date.now() + 30000;
        let item = null;

        while (Date.now() < deadline) {
            await new Promise(resolve =>
                setTimeout(resolve, 1000)
            );

            const after = await getMedia(dwarf);

            item = after.find(
                x =>
                    Number(x.camId) === 0 &&
                    x.filePath &&
                    !existing.has(x.filePath)
            );

            if (item) break;
        }

        if (!item) {
            throw new Error(
                "Timed out waiting for the new telephoto still in the album."
            );
        }

        // Download the original image from the DWARF Mini.
        const url = dwarf.album.fileUrl(
            item.filePath,
            host
        );

        const response = await fetch(url);

        if (!response.ok) {
            throw new Error(
                `Photo download HTTP ${response.status}`
            );
        }

        const bytes = Buffer.from(
            await response.arrayBuffer()
        );

        const ext =
            path.extname(item.filePath) || ".jpg";

        const name = `tile_${String(Date.now())}${ext}`;

        const destination = path.join(
            outputDir,
            name
        );

        await fs.writeFile(destination, bytes);

        // Python reads this response to track successful captures.
        process.stdout.write(
            `FILE:${destination}\n`
        );

    } catch (error) {
        process.stdout.write(
            `ERROR:${error?.message || error}\n`
        );
    }
}

try {
    dwarf.disconnect();
} catch {}
