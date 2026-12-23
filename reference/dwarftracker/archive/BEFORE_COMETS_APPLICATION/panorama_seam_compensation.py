#!/usr/bin/env python3
"""Re-stitch an existing serpentine DWARF Mini tile set with exposure compensation.

Run from a panorama session folder containing tile_01.jpg, tile_02.jpg, ...
The original tiles and panorama_stitched.jpg are never modified. The result is
written as panorama_stitched_compensated.jpg.
"""
import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

import cv2
import numpy as np


def register_pair(image_a, image_b, direction):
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
    affine, inliers = cv2.estimateAffinePartial2D(
        pts_b, pts_a, method=cv2.RANSAC, ransacReprojThreshold=3.5,
        maxIters=6000, confidence=0.997, refineIters=20)
    if affine is None or inliers is None:
        raise RuntimeError("RANSAC could not establish a stable adjacent-tile match")
    keep = inliers.ravel().astype(bool)
    count = int(np.count_nonzero(keep))
    if count < 50:
        raise RuntimeError(f"Weak neighbor link: only {count} RANSAC inliers")
    a, b = float(affine[0, 0]), float(affine[1, 0])
    rotation = abs(math.degrees(math.atan2(b, a)))
    scale = math.hypot(a, b)
    if rotation > 1.5 or abs(scale - 1.0) > 0.025:
        raise RuntimeError(f"Transform is not translation-like (rotation {rotation:.2f} deg, scale {scale:.3f})")
    delta = pts_a[keep] - pts_b[keep]
    dx, dy = np.median(delta, axis=0)
    residual = np.linalg.norm(delta - np.array([dx, dy]), axis=1)
    tight = residual < 5.0
    if int(np.count_nonzero(tight)) >= 10:
        dx, dy = np.median(delta[tight], axis=0)
        count = int(np.count_nonzero(tight))
    h, w = image_a.shape[:2]
    strong = count >= 500
    min_fraction = 0.15 if strong else 0.22
    if direction == "horizontal":
        if not (min_fraction * w <= dx <= 0.98 * w and abs(dy) < 0.30 * h):
            raise RuntimeError(f"Horizontal offset implausible ({dx:.0f},{dy:.0f}; {count} inliers; min {min_fraction:.0%})")
    else:
        if not (min_fraction * h <= dy <= 0.98 * h and abs(dx) < 0.30 * w):
            raise RuntimeError(f"Vertical offset implausible ({dx:.0f},{dy:.0f}; {count} inliers; min {min_fraction:.0%})")
    return float(dx), float(dy), count


def components_from_edges(node_count, edge_list):
    adjacency = [[] for _ in range(node_count)]
    for edge in edge_list:
        i, j = edge[0], edge[1]
        adjacency[i].append(j)
        adjacency[j].append(i)
    found, seen = [], set()
    for start in range(node_count):
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            node = stack.pop()
            comp.append(node)
            for nxt in adjacency[node]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        if len(comp) > 1:
            found.append(sorted(comp))
    found.sort(key=lambda c: (len(c), 0 in c), reverse=True)
    return found


def solve_component(component, edge_list):
    local = {node: k for k, node in enumerate(component)}
    edges = [e for e in edge_list if e[0] in local and e[1] in local]
    if not edges:
        raise RuntimeError("Selected component has no registration links")
    base = np.array([math.sqrt(min(float(e[4]), 2500.0)) for e in edges], dtype=np.float64)
    weights = base.copy()
    rx = ry = None
    residuals = np.zeros(len(edges), dtype=np.float64)
    for _ in range(12):
        A = np.zeros((len(edges) + 1, len(component)), dtype=np.float64)
        bx = np.zeros(len(edges) + 1, dtype=np.float64)
        by = np.zeros(len(edges) + 1, dtype=np.float64)
        A[0, 0] = 1.0
        for k, (i, j, dx, dy, count, direction) in enumerate(edges, start=1):
            wt = weights[k - 1]
            A[k, local[i]] = -wt
            A[k, local[j]] = wt
            bx[k], by[k] = dx * wt, dy * wt
        rx = np.linalg.lstsq(A, bx, rcond=None)[0]
        ry = np.linalg.lstsq(A, by, rcond=None)[0]
        residuals = np.array([
            math.hypot((rx[local[j]] - rx[local[i]]) - dx,
                       (ry[local[j]] - ry[local[i]]) - dy)
            for i, j, dx, dy, count, direction in edges], dtype=np.float64)
        robust = np.ones_like(residuals)
        bad = residuals > 30.0
        robust[bad] = 30.0 / np.maximum(residuals[bad], 1e-6)
        new_weights = base * np.sqrt(robust)
        if np.max(np.abs(new_weights - weights)) < 1e-3:
            break
        weights = new_weights
    origins = {node: (float(rx[local[node]]), float(ry[local[node]])) for node in component}
    return origins, edges, residuals


def pairwise_log_gains(path_a, path_b, origin_a, origin_b, width, height):
    """Estimate per-channel log gain needed to make B match A in their overlap."""
    ax, ay = origin_a
    bx, by = origin_b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + width, bx + width), min(ay + height, by + height)
    ix0, iy0 = int(math.ceil(x0)), int(math.ceil(y0))
    ix1, iy1 = int(math.floor(x1)), int(math.floor(y1))
    if ix1 - ix0 < 40 or iy1 - iy0 < 40:
        raise RuntimeError("Overlap too small for exposure estimation")
    a = cv2.imread(str(path_a), cv2.IMREAD_COLOR)
    b = cv2.imread(str(path_b), cv2.IMREAD_COLOR)
    if a is None or b is None:
        raise RuntimeError("Could not reload tile for exposure estimation")
    a_roi = a[iy0 - int(round(ay)):iy1 - int(round(ay)),
              ix0 - int(round(ax)):ix1 - int(round(ax))]
    b_roi = b[iy0 - int(round(by)):iy1 - int(round(by)),
              ix0 - int(round(bx)):ix1 - int(round(bx))]
    hh = min(a_roi.shape[0], b_roi.shape[0]); ww = min(a_roi.shape[1], b_roi.shape[1])
    a_roi, b_roi = a_roi[:hh:8, :ww:8], b_roi[:hh:8, :ww:8]
    if a_roi.size == 0 or b_roi.size == 0:
        raise RuntimeError("No usable overlap samples")
    ya = cv2.cvtColor(a_roi, cv2.COLOR_BGR2GRAY)
    yb = cv2.cvtColor(b_roi, cv2.COLOR_BGR2GRAY)
    mask = (ya > 22) & (ya < 238) & (yb > 22) & (yb < 238)
    if int(mask.sum()) < 80:
        raise RuntimeError("Overlap has too few unsaturated samples for exposure estimation")
    av = a_roi[mask].astype(np.float32)
    bv = b_roi[mask].astype(np.float32)
    # Median log ratio is robust to local detail and moving objects.
    ratio = np.log(np.maximum(av, 8.0)) - np.log(np.maximum(bv, 8.0))
    return np.median(ratio, axis=0).astype(np.float64), int(mask.sum())


def solve_exposure_gains(used, edges, origins, paths, width, height):
    local = {node: i for i, node in enumerate(used)}
    rows, rhs, weights = [], [], []
    reports = []
    for i, j, dx, dy, count, direction in edges:
        if i not in local or j not in local:
            continue
        try:
            delta, samples = pairwise_log_gains(
                paths[i], paths[j], origins[i], origins[j], width, height)
            wt = math.sqrt(min(samples, 5000))
            for ch in range(3):
                row = np.zeros(len(used), dtype=np.float64)
                row[local[j]] = wt
                row[local[i]] = -wt
                rows.append((ch, row))
                rhs.append((ch, float(delta[ch]) * wt))
                weights.append(wt)
            reports.append(f"{i+1:02d}->{j+1:02d}: exposure overlap {samples} samples")
        except Exception as exc:
            reports.append(f"{i+1:02d}->{j+1:02d}: exposure estimate skipped ({exc})")
    gains = np.ones((len(used), 3), dtype=np.float32)
    for ch in range(3):
        channel_rows = [row for c, row in rows if c == ch]
        channel_rhs = [value for c, value in rhs if c == ch]
        if not channel_rows:
            continue
        A = np.vstack([np.eye(1, len(used), 0, dtype=np.float64)[0]] + channel_rows)
        y = np.array([0.0] + channel_rhs, dtype=np.float64)
        solution = np.linalg.lstsq(A, y, rcond=None)[0]
        gains[:, ch] = np.exp(np.clip(solution, math.log(0.72), math.log(1.38))).astype(np.float32)
    return {node: gains[k] for k, node in enumerate(used)}, reports


def main():
    parser = argparse.ArgumentParser(description="Re-stitch existing DWARF Mini tiles with lighting compensation.")
    parser.add_argument("folder", nargs="?", default=".", help="Panorama folder (default: current folder)")
    parser.add_argument("--cols", type=int, default=9, help="Physical grid columns; this 9x14 capture uses 9")
    parser.add_argument("--quality", type=int, default=96, help="Output JPEG quality (default 96)")
    args = parser.parse_args()
    folder = Path(args.folder).resolve()
    paths_by_num = {}
    for p in folder.glob("tile_*.jpg"):
        m = re.fullmatch(r"tile_(\d+)\.jpg", p.name, flags=re.IGNORECASE)
        if m:
            paths_by_num[int(m.group(1))] = p
    if not paths_by_num:
        raise SystemExit(f"No tile_###.jpg files found in {folder}")
    total = max(paths_by_num)
    missing = sorted(set(range(1, total + 1)) - set(paths_by_num))
    if missing:
        raise SystemExit(f"Missing numbered tile files: {missing[:30]}")
    if args.cols < 2 or total % args.cols:
        raise SystemExit(f"Tile count {total} is not divisible by --cols {args.cols}")
    rows, cols = total // args.cols, args.cols
    print(f"Folder: {folder}\nTiles: {total} ({rows} rows x {cols} columns; serpentine order)", flush=True)
    paths = [paths_by_num[i] for i in range(1, total + 1)]
    first = cv2.imread(str(paths[0]), cv2.IMREAD_COLOR)
    if first is None:
        raise SystemExit(f"Cannot read {paths[0]}")
    h, w = first.shape[:2]
    del first
    print(f"Tile size: {w}x{h}. Registering adjacent tiles...", flush=True)

    grid = [[r * cols + c if r % 2 == 0 else r * cols + (cols - 1 - c)
             for c in range(cols)] for r in range(rows)]
    edges, match_report = [], []
    for r in range(rows):
        for c in range(cols):
            idx = grid[r][c]
            neighbors = []
            if c > 0:
                neighbors.append((grid[r][c - 1], "horizontal", "H"))
            if r > 0:
                neighbors.append((grid[r - 1][c], "vertical", "V"))
            for neighbor, direction, label in neighbors:
                ia = cv2.imread(str(paths[neighbor]), cv2.IMREAD_COLOR)
                ib = cv2.imread(str(paths[idx]), cv2.IMREAD_COLOR)
                try:
                    dx, dy, count = register_pair(ia, ib, direction)
                    edges.append((neighbor, idx, dx, dy, count, label))
                    line = f"{neighbor+1:02d}->{idx+1:02d} {label} {dx:.1f},{dy:.1f} ({count} inliers) ACCEPTED"
                except Exception as exc:
                    line = f"{neighbor+1:02d}->{idx+1:02d} {label} SKIPPED: {exc}"
                match_report.append(line)
                del ia, ib
            if (idx + 1) % 10 == 0 or idx == total - 1:
                print(f"  Registration pass: {idx+1}/{total} tiles visited", flush=True)

    components = components_from_edges(total, edges)
    if not components:
        raise SystemExit("No reliable adjacent tile links; no panorama created.")
    selected = components[0]
    origins, selected_edges, residuals = solve_component(selected, edges)
    tolerance = max(55.0, 0.05 * min(w, h))
    keep_edges = [e for e, res in zip(selected_edges, residuals) if res <= tolerance]
    if len(keep_edges) != len(selected_edges):
        for edge, res in zip(selected_edges, residuals):
            if res > tolerance:
                match_report.append(f"{edge[0]+1:02d}->{edge[1]+1:02d} EXCLUDED: global residual {res:.1f}px")
        surviving = components_from_edges(total, keep_edges)
        if not surviving:
            raise SystemExit("Registration links inconsistent; no usable component.")
        selected = surviving[0]
        origins, selected_edges, residuals = solve_component(selected, keep_edges)
    worst = float(np.max(residuals)) if len(residuals) else 0.0
    mean = float(np.mean(residuals)) if len(residuals) else 0.0
    if worst > tolerance:
        raise SystemExit(f"Selected component remains inconsistent (mean {mean:.1f}px, max {worst:.1f}px).")
    used = sorted(selected)
    excluded = sorted(set(range(total)) - set(used))
    print(f"Reliable connected group: {len(used)}/{total} tiles; excluded {[i+1 for i in excluded]}", flush=True)
    print(f"Registration residual: mean {mean:.2f}px, max {worst:.2f}px", flush=True)

    print("Estimating exposure / white-balance differences from tile overlaps...", flush=True)
    gains, exposure_report = solve_exposure_gains(used, selected_edges, origins, paths, w, h)
    gain_report = {f"tile_{i+1:02d}": [round(float(v), 4) for v in gains[i]] for i in used}
    print("Per-tile BGR gains:", json.dumps(gain_report, sort_keys=True), flush=True)

    min_x = math.floor(min(origins[i][0] for i in used))
    min_y = math.floor(min(origins[i][1] for i in used))
    max_x = math.ceil(max(origins[i][0] + w for i in used))
    max_y = math.ceil(max(origins[i][1] + h for i in used))
    out_w, out_h = int(max_x - min_x), int(max_y - min_y)
    if out_w <= 0 or out_h <= 0 or out_w * out_h > 450_000_000:
        raise SystemExit(f"Unsafe output dimensions: {out_w}x{out_h}")
    print(f"Compositing {out_w}x{out_h} in memory-safe horizontal bands...", flush=True)

    wx = np.minimum(np.arange(w) + 1, np.arange(w, 0, -1)).astype(np.float32)
    wy = np.minimum(np.arange(h) + 1, np.arange(h, 0, -1)).astype(np.float32)
    feather = np.outer(wy, wx)
    feather = 0.15 + 0.85 * feather / max(float(feather.max()), 1.0)
    feather3 = feather[:, :, None]
    output = np.zeros((out_h, out_w, 3), dtype=np.uint8)
    band_h = 256
    for y0 in range(0, out_h, band_h):
        y1 = min(out_h, y0 + band_h)
        acc = np.zeros((y1-y0, out_w, 3), dtype=np.float32)
        weight = np.zeros((y1-y0, out_w), dtype=np.float32)
        for idx in used:
            ox, oy = origins[idx]
            tx, ty = int(round(ox - min_x)), int(round(oy - min_y))
            iy0, iy1 = max(y0, ty), min(y1, ty + h)
            if iy1 <= iy0:
                continue
            img = cv2.imread(str(paths[idx]), cv2.IMREAD_COLOR)
            if img is None:
                raise RuntimeError(f"Could not reload {paths[idx]}")
            corrected = np.clip(img.astype(np.float32) * gains[idx][None, None, :], 0, 255)
            sy0, sy1 = iy0 - ty, iy1 - ty
            acc[iy0-y0:iy1-y0, tx:tx+w] += corrected[sy0:sy1] * feather3[sy0:sy1]
            weight[iy0-y0:iy1-y0, tx:tx+w] += feather[sy0:sy1]
            del img, corrected
        output[y0:y1] = np.clip(acc / np.maximum(weight[:, :, None], 1e-6), 0, 255).astype(np.uint8)
        print(f"  Blend: {y1}/{out_h} rows", flush=True)
        del acc, weight

    out_path = folder / "panorama_stitched_compensated.jpg"
    if not cv2.imwrite(str(out_path), output, [int(cv2.IMWRITE_JPEG_QUALITY), int(args.quality)]):
        raise SystemExit("OpenCV could not write the compensated panorama.")
    report_path = folder / "panorama_seam_compensation_report.txt"
    with report_path.open("w", encoding="utf-8") as f:
        f.write(f"Input folder: {folder}\nGrid: {rows} rows x {cols} columns\n")
        f.write(f"Used: {[i+1 for i in used]}\nExcluded: {[i+1 for i in excluded]}\n")
        f.write(f"Canvas: {out_w}x{out_h}\nMean residual: {mean:.3f}px\nMax residual: {worst:.3f}px\n")
        f.write("\nPer-tile BGR gains:\n")
        for key, value in gain_report.items():
            f.write(f"{key}: {value}\n")
        f.write("\nExposure overlap measurements:\n" + "\n".join(exposure_report) + "\n")
        f.write("\nGeometric match report:\n" + "\n".join(match_report) + "\n")
    print("\nDONE", flush=True)
    print(f"Saved: {out_path} ({out_w}x{out_h})", flush=True)
    print(f"Report: {report_path}", flush=True)
    print("Original tile files and panorama_stitched.jpg were not changed.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled. Original tiles and existing panorama remain untouched.", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        raise
