
import { DwarfClient, DeviceType } from "@alikh/dwarflab-sdk";
import WebSocket from "ws";
import net from "node:net";
import fs from "node:fs/promises";
import path from "node:path";

const CANDIDATES = ["192.168.1.181", "192.168.88.1"];
const OUT_DIR = path.resolve("Panorama_Test");
const WAIT_FOR_MEDIA_MS = 30000;

function canReach(host, port = 554, timeoutMs = 1200) {
    return new Promise(resolve => {
        const socket = net.createConnection({ host, port });
        let done = false;

        const finish = value => {
            if (done) return;
            done = true;
            socket.destroy();
            resolve(value);
        };

        socket.setTimeout(timeoutMs);
        socket.once("connect", () => finish(true));
        socket.once("timeout", () => finish(false));
        socket.once("error", () => finish(false));
    });
}

function findMediaArray(value, depth = 0) {
    if (depth > 5 || value == null) return null;

    if (Array.isArray(value)) {
        if (value.some(x =>
            x &&
            typeof x === "object" &&
            ("filePath" in x || "fileName" in x) &&
            ("camId" in x || "mediaType" in x)
        )) {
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
    const result = await dwarf.album.getMediaList(0, 0, 100);
    const items = findMediaArray(result);

    if (!items) {
        console.log("Album response (could not identify media array):");
        console.dir(result, { depth: 5 });

        throw new Error(
            "Could not identify the media list in the SDK album response."
        );
    }

    return items;
}

async function main() {
    await fs.mkdir(OUT_DIR, { recursive: true });

    let host = null;

    for (const candidate of CANDIDATES) {
        console.log(`Checking DWARF Mini at ${candidate}...`);

        if (await canReach(candidate)) {
            host = candidate;
            break;
        }
    }

    if (!host) {
        throw new Error(
            "DWARF Mini not found at 192.168.1.181 or 192.168.88.1."
        );
    }

    console.log(`Connecting to DWARF Mini at ${host}:9900...`);

    const dwarf = new DwarfClient({
        host,
        deviceType: DeviceType.DWARF_MINI,
        WebSocket,
        requestTimeout: 15000,
        logLevel: "info"
    });

    try {
        await dwarf.connect();
        console.log("SDK connected.");

        // Record existing files so we can identify the new photo.
        const before = await getMedia(dwarf);
        const beforePaths = new Set(
            before.map(x => x.filePath).filter(Boolean)
        );

        console.log("Opening telephoto camera...");
        await dwarf.cameraTele.openCamera();

        console.log("Requesting ONE telephoto still photo...");

        const captureStarted = Date.now();
        const captureResult = await dwarf.cameraTele.takePhoto();

        console.log(
            `Photo command returned after ${
                ((Date.now() - captureStarted) / 1000).toFixed(2)
            } seconds.`
        );

        if (captureResult !== undefined) {
            console.log("Photo command response:");
            console.dir(captureResult, { depth: 3 });
        }

        console.log(
            "Waiting for the new telephoto image in the device album..."
        );

        const deadline = Date.now() + WAIT_FOR_MEDIA_MS;
        let newTele = null;

        while (Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 1500));

            const after = await getMedia(dwarf);

            newTele = after.find(item =>
                Number(item.camId) === 0 &&
                item.filePath &&
                !beforePaths.has(item.filePath)
            );

            if (newTele) break;
        }

        if (!newTele) {
            console.log(
                "\nNo new camId=0 telephoto file was identified within 30 seconds."
            );

            console.log("Recent album entries for diagnosis:");

            const recent = await getMedia(dwarf);
            console.dir(recent.slice(0, 12), { depth: 4 });

            throw new Error(
                "Still capture may have worked, but the new telephoto album file was not found."
            );
        }

        console.log("New telephoto media entry:");
        console.dir(newTele, { depth: 4 });

        const fileUrl = dwarf.album.fileUrl(
            newTele.filePath,
            host
        );

        console.log(`Downloading from device: ${fileUrl}`);

        const response = await fetch(fileUrl);

        if (!response.ok) {
            throw new Error(
                `Device file download failed: HTTP ${response.status} ${response.statusText}`
            );
        }

        const bytes = Buffer.from(await response.arrayBuffer());

        const ext = path.extname(
            newTele.fileName || newTele.filePath
        ) || ".jpg";

        const safeExt = /^\.[a-z0-9]{1,8}$/i.test(ext)
            ? ext
            : ".jpg";

        const outputPath = path.join(
            OUT_DIR,
            `tele_still_${Date.now()}${safeExt}`
        );

        await fs.writeFile(outputPath, bytes);

        console.log("\nSUCCESS — telephoto still downloaded to the PC:");
        console.log(outputPath);
        console.log(`File size: ${bytes.length.toLocaleString()} bytes`);
        console.log(
            `Device filename: ${newTele.fileName || "(not supplied)"}`
        );
        console.log(`Device path: ${newTele.filePath}`);

    } finally {
        try {
            dwarf.disconnect();
        } catch {}
    }
}

main().catch(error => {
    console.error("\nTEST FAILED:", error?.stack || error);
    process.exitCode = 1;
});
