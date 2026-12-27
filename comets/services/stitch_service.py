import json
import math
from pathlib import Path

import cv2
import numpy as np


class StitchService:
    def __init__(self):
        self.output_name = "mosaic.jpg"
        self.progress_callback = None

    def _progress(self, message):
        print(f"PANORAMA: {message}", flush=True)
        if self.progress_callback:
            self.progress_callback(message)

    @staticmethod
    def _largest_valid_rectangle(image):
        valid = np.any(image > 5, axis=2)
        heights = np.zeros(valid.shape[1], dtype=np.int32)
        best_area = 0
        best_rect = None

        for y in range(valid.shape[0]):
            heights = np.where(valid[y], heights + 1, 0)
            stack = []

            for x in range(len(heights) + 1):
                height = int(heights[x]) if x < len(heights) else 0
                start = x

                while stack and stack[-1][1] > height:
                    left, old_height = stack.pop()
                    area = old_height * (x - left)
                    if area > best_area:
                        best_area = area
                        best_rect = (
                            left, y - old_height + 1, x, y + 1
                        )
                    start = left

                if not stack or stack[-1][1] < height:
                    stack.append((start, height))

        if best_rect is None:
            return image

        left, top, right, bottom = best_rect
        return image[top:bottom, left:right]

    @staticmethod
    def _register_pair(image_a, image_b, direction):
        """Register adjacent tiles, prioritizing their expected overlap bands."""
        h, w = image_a.shape[:2]
        orb = cv2.ORB_create(
            nfeatures=8000,
            scaleFactor=1.2,
            nlevels=8,
            edgeThreshold=19,
            fastThreshold=5,
        )
        matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

        # Try several plausible overlap widths. The capture target is about
        # 45%, but small framing and motion differences can change the actual
        # overlap. A full-frame attempt remains the final fallback.
        attempts = []
        for fraction in (0.35, 0.45, 0.55, 0.65, 0.75):
            if direction == "horizontal":
                extent = max(32, int(round(w * fraction)))
                crop_a = image_a[:, w - extent:w]
                crop_b = image_b[:, 0:extent]
                offset_a = (w - extent, 0)
                offset_b = (0, 0)
            else:
                extent = max(32, int(round(h * fraction)))
                crop_a = image_a[h - extent:h, :]
                crop_b = image_b[0:extent, :]
                offset_a = (0, h - extent)
                offset_b = (0, 0)
            attempts.append((fraction, crop_a, crop_b, offset_a, offset_b))

        attempts.append((None, image_a, image_b, (0, 0), (0, 0)))

        valid = []
        failures = []

        for fraction, region_a, region_b, offset_a, offset_b in attempts:
            try:
                gray_a = cv2.cvtColor(region_a, cv2.COLOR_BGR2GRAY)
                gray_b = cv2.cvtColor(region_b, cv2.COLOR_BGR2GRAY)
                key_a, des_a = orb.detectAndCompute(gray_a, None)
                key_b, des_b = orb.detectAndCompute(gray_b, None)

                if (
                    des_a is None or des_b is None
                    or len(key_a) < 12 or len(key_b) < 12
                ):
                    raise RuntimeError("Not enough visual features in overlap")

                pairs = matcher.knnMatch(des_a, des_b, k=2)
                good = [
                    m for pair in pairs if len(pair) == 2
                    for m, n in [pair] if m.distance < 0.75 * n.distance
                ]
                if len(good) < 10:
                    raise RuntimeError(
                        f"Only {len(good)} candidate feature matches"
                    )

                pts_a = np.float32([
                    (key_a[m.queryIdx].pt[0] + offset_a[0],
                     key_a[m.queryIdx].pt[1] + offset_a[1])
                    for m in good
                ])
                pts_b = np.float32([
                    (key_b[m.trainIdx].pt[0] + offset_b[0],
                     key_b[m.trainIdx].pt[1] + offset_b[1])
                    for m in good
                ])

                affine, inliers = cv2.estimateAffinePartial2D(
                    pts_b,
                    pts_a,
                    method=cv2.RANSAC,
                    ransacReprojThreshold=3.5,
                    maxIters=6000,
                    confidence=0.997,
                    refineIters=20,
                )
                if affine is None or inliers is None:
                    raise RuntimeError("RANSAC could not establish a stable match")

                keep = inliers.ravel().astype(bool)
                inlier_count = int(np.count_nonzero(keep))
                if inlier_count < 50:
                    raise RuntimeError(f"Weak neighbor link: {inlier_count} inliers")

                a, b = float(affine[0, 0]), float(affine[1, 0])
                rotation = abs(math.degrees(math.atan2(b, a)))
                scale = math.hypot(a, b)
                if rotation > 1.5 or abs(scale - 1.0) > 0.025:
                    raise RuntimeError(
                        f"Transform rejected: rotation {rotation:.2f}, "
                        f"scale {scale:.3f}"
                    )

                delta = pts_a[keep] - pts_b[keep]
                dx, dy = np.median(delta, axis=0)
                residual = np.linalg.norm(
                    delta - np.array([dx, dy]), axis=1
                )
                tight = residual < 5.0
                tight_count = int(np.count_nonzero(tight))
                if tight_count >= 10:
                    dx, dy = np.median(delta[tight], axis=0)
                    inlier_count = tight_count

                min_fraction = 0.15 if inlier_count >= 500 else 0.22
                if direction == "horizontal":
                    plausible = (
                        min_fraction * w <= dx <= 0.98 * w
                        and abs(dy) < 0.30 * h
                    )
                else:
                    plausible = (
                        min_fraction * h <= dy <= 0.98 * h
                        and abs(dx) < 0.30 * w
                    )
                if not plausible:
                    raise RuntimeError(
                        f"{direction.title()} offset implausible: "
                        f"{dx:.0f}, {dy:.0f}"
                    )

                valid.append((
                    inlier_count, float(dx), float(dy), fraction
                ))
            except Exception as exc:
                failures.append(str(exc))

        if not valid:
            detail = failures[-1] if failures else "No registration attempts"
            raise RuntimeError(detail)

        # Prefer the attempt with the most geometrically consistent matches.
        count, dx, dy, fraction = max(valid, key=lambda item: item[0])
        return dx, dy, count

    @staticmethod
    def _pairwise_log_gains(image_a, image_b, origin_a, origin_b):
        ax, ay = origin_a
        bx, by = origin_b

        x0, y0 = max(ax, bx), max(ay, by)
        x1 = min(ax + image_a.shape[1], bx + image_b.shape[1])
        y1 = min(ay + image_a.shape[0], by + image_b.shape[0])

        ix0, iy0 = int(math.ceil(x0)), int(math.ceil(y0))
        ix1, iy1 = int(math.floor(x1)), int(math.floor(y1))

        if ix1 - ix0 < 40 or iy1 - iy0 < 40:
            raise RuntimeError("Overlap too small for exposure estimation")

        a = image_a[
            iy0 - int(round(ay)):iy1 - int(round(ay)),
            ix0 - int(round(ax)):ix1 - int(round(ax)),
        ]
        b = image_b[
            iy0 - int(round(by)):iy1 - int(round(by)),
            ix0 - int(round(bx)):ix1 - int(round(bx)),
        ]

        hh = min(a.shape[0], b.shape[0])
        ww = min(a.shape[1], b.shape[1])
        a, b = a[:hh:8, :ww:8], b[:hh:8, :ww:8]

        if a.size == 0 or b.size == 0:
            raise RuntimeError("No usable overlap samples")

        ya = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        yb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
        mask = (ya > 22) & (ya < 238) & (yb > 22) & (yb < 238)

        if int(mask.sum()) < 80:
            raise RuntimeError("Too few unsaturated overlap samples")

        av = a[mask].astype(np.float32)
        bv = b[mask].astype(np.float32)
        delta = np.log(np.maximum(av, 8.0)) - np.log(np.maximum(bv, 8.0))
        return np.median(delta, axis=0).astype(np.float64), int(mask.sum())

    def _solve_exposure(self, used, edges, origins, images):
        local = {node: k for k, node in enumerate(used)}
        rows, rhs = [], []

        for i, j, dx, dy, count, direction in edges:
            if i not in local or j not in local:
                continue
            try:
                delta, samples = self._pairwise_log_gains(
                    images[i], images[j], origins[i], origins[j]
                )
                weight = math.sqrt(min(samples, 5000))

                for channel in range(3):
                    row = np.zeros(len(used), dtype=np.float64)
                    row[local[j]] = weight
                    row[local[i]] = -weight
                    rows.append((channel, row))
                    rhs.append((channel, float(delta[channel]) * weight))
            except Exception as exc:
                self._progress(f"Exposure estimate skipped for {i+1:02d}->{j+1:02d}: {exc}")

        gains = np.ones((len(used), 3), dtype=np.float32)

        for channel in range(3):
            channel_rows = [row for c, row in rows if c == channel]
            channel_rhs = [value for c, value in rhs if c == channel]
            if not channel_rows:
                continue

            anchor = np.zeros(len(used), dtype=np.float64)
            anchor[0] = 1.0
            matrix = np.vstack([anchor] + channel_rows)
            values = np.array([0.0] + channel_rhs, dtype=np.float64)
            solution = np.linalg.lstsq(matrix, values, rcond=None)[0]
            gains[:, channel] = np.exp(
                np.clip(solution, math.log(0.72), math.log(1.38))
            ).astype(np.float32)

        return {node: gains[k] for k, node in enumerate(used)}

    @staticmethod
    def _components(nodes, edges):
        adjacency = {node: [] for node in nodes}

        for i, j, *_ in edges:
            adjacency[i].append(j)
            adjacency[j].append(i)

        components = []
        seen = set()

        for start in nodes:
            if start in seen:
                continue

            stack = [start]
            seen.add(start)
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

        components.sort(
            key=lambda comp: (len(comp), 0 in comp),
            reverse=True,
        )
        return components

    @staticmethod
    def _solve_component(component, edges):
        local = {node: pos for pos, node in enumerate(component)}
        local_edges = [
            edge for edge in edges
            if edge[0] in local and edge[1] in local
        ]

        if not local_edges:
            raise RuntimeError("Selected tile group has no reliable links")

        base = np.array(
            [math.sqrt(min(float(edge[4]), 2500.0)) for edge in local_edges],
            dtype=np.float64,
        )
        weights = base.copy()

        for _ in range(12):
            matrix = np.zeros(
                (len(local_edges) + 1, len(component)), dtype=np.float64
            )
            bx = np.zeros(len(local_edges) + 1, dtype=np.float64)
            by = np.zeros(len(local_edges) + 1, dtype=np.float64)
            matrix[0, 0] = 1.0

            for k, (i, j, dx, dy, count, direction) in enumerate(
                local_edges, start=1
            ):
                weight = weights[k - 1]
                matrix[k, local[i]] = -weight
                matrix[k, local[j]] = weight
                bx[k] = dx * weight
                by[k] = dy * weight

            result_x = np.linalg.lstsq(matrix, bx, rcond=None)[0]
            result_y = np.linalg.lstsq(matrix, by, rcond=None)[0]

            residuals = np.array([
                math.hypot(
                    (result_x[local[j]] - result_x[local[i]]) - dx,
                    (result_y[local[j]] - result_y[local[i]]) - dy,
                )
                for i, j, dx, dy, count, direction in local_edges
            ])

            robust = np.ones_like(residuals)
            mask = residuals > 30.0
            robust[mask] = 30.0 / np.maximum(residuals[mask], 1e-6)
            new_weights = base * np.sqrt(robust)

            if np.max(np.abs(new_weights - weights)) < 1e-3:
                break
            weights = new_weights

        origins = {
            node: (float(result_x[local[node]]), float(result_y[local[node]]))
            for node in component
        }
        return origins, local_edges, residuals

    def stitch_folder(self, folder):
        folder = Path(folder)

        if not folder.is_dir():
            return False, "The selected folder does not exist.", None

        manifest_path = folder / "mosaic_manifest.json"
        if not manifest_path.is_file():
            return False, (
                "This folder has no mosaic_manifest.json. "
                "A grid layout is required to stitch these images."
            ), None

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            columns = int(manifest["columns"])
            rows = int(manifest["rows"])
            total_tiles = int(manifest["total_tiles"])
            tile_records = manifest["tiles"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return False, f"Could not read mosaic manifest: {exc}", None

        if columns < 1 or rows < 1 or columns * rows != total_tiles:
            return False, "Mosaic grid metadata is invalid.", None

        images = {}
        for record in tile_records:
            try:
                index = int(record["number"]) - 1
                filename = Path(record["filename"]).name
                if not 0 <= index < total_tiles:
                    raise ValueError("Tile number is outside the grid")
                image = cv2.imread(str(folder / filename), cv2.IMREAD_COLOR)
                if image is None or image.size == 0:
                    self._progress(f"Could not read tile {filename}; skipping it.")
                    continue
                images[index] = image
            except (KeyError, ValueError, TypeError) as exc:
                self._progress(f"Skipping invalid manifest entry: {exc}")

        if len(images) < 2:
            return False, "At least two readable captured tiles are required.", None

        first = next(iter(images.values()))
        h, w = first.shape[:2]

        if any(image.shape[:2] != (h, w) for image in images.values()):
            return False, "Tile images have different dimensions.", None

        self._progress(
            f"Registering {len(images)} captured tiles in a {columns} x {rows} grid."
        )

        grid = [
            [
                r * columns + c
                if r % 2 == 0
                else r * columns + (columns - 1 - c)
                for c in range(columns)
            ]
            for r in range(rows)
        ]

        edges = []
        for row in range(rows):
            for col in range(columns):
                index = grid[row][col]
                if index not in images:
                    continue

                neighbors = []
                if col > 0:
                    neighbors.append((grid[row][col - 1], "horizontal"))
                if row > 0:
                    neighbors.append((grid[row - 1][col], "vertical"))

                for neighbor, direction in neighbors:
                    if neighbor not in images:
                        continue
                    try:
                        dx, dy, count = self._register_pair(
                            images[neighbor], images[index], direction
                        )
                        edges.append(
                            (neighbor, index, dx, dy, count, direction)
                        )
                        self._progress(
                            f"Matched tile {neighbor+1:02d} to {index+1:02d}: "
                            f"{dx:.1f}, {dy:.1f} ({count} inliers)"
                        )
                    except Exception as exc:
                        self._progress(
                            f"Skipped neighbor link {neighbor+1:02d}->"
                            f"{index+1:02d}: {exc}"
                        )

        components = self._components(sorted(images), edges)
        if not components:
            return False, (
                "No reliable overlapping tile pairs were found. "
                "Original tiles are preserved."
            ), None

        selected = components[0]
        origins, selected_edges, residuals = self._solve_component(
            selected, edges
        )
        tolerance = max(55.0, 0.05 * min(w, h))

        kept_edges = [
            edge for edge, residual in zip(selected_edges, residuals)
            if residual <= tolerance
        ]

        if len(kept_edges) != len(selected_edges):
            for edge, residual in zip(selected_edges, residuals):
                if residual > tolerance:
                    self._progress(
                        f"Excluded inconsistent link {edge[0]+1:02d}->"
                        f"{edge[1]+1:02d}: {residual:.1f}px"
                    )

            surviving = self._components(sorted(images), kept_edges)
            if not surviving:
                return False, "Registration links were inconsistent.", None

            selected = surviving[0]
            origins, selected_edges, residuals = self._solve_component(
                selected, kept_edges
            )

        worst = float(np.max(residuals)) if len(residuals) else 0.0
        mean = float(np.mean(residuals)) if len(residuals) else 0.0

        if worst > tolerance:
            return False, (
                f"Tile group remains inconsistent: mean {mean:.1f}px, "
                f"worst {worst:.1f}px. Original tiles preserved."
            ), None

        used = sorted(selected)
        discarded = sorted(set(images) - set(used))

        min_x = int(math.floor(min(origins[i][0] for i in used)))
        min_y = int(math.floor(min(origins[i][1] for i in used)))
        max_x = int(math.ceil(max(origins[i][0] + w for i in used)))
        max_y = int(math.ceil(max(origins[i][1] + h for i in used)))

        canvas_w = max_x - min_x
        canvas_h = max_y - min_y

        if (
            canvas_w <= 0 or canvas_h <= 0
            or canvas_w * canvas_h > 450_000_000
        ):
            return False, (
                f"Calculated mosaic dimensions are unsafe: "
                f"{canvas_w} x {canvas_h}"
            ), None

        self._progress("Balancing tile exposure and white balance.")
        gains = self._solve_exposure(used, selected_edges, origins, images)

        self._progress(
            f"Blending {canvas_w} x {canvas_h} panorama in memory-efficient bands."
        )

        wx = np.minimum(np.arange(w) + 1, np.arange(w, 0, -1)).astype(np.float32)
        wy = np.minimum(np.arange(h) + 1, np.arange(h, 0, -1)).astype(np.float32)
        feather = np.outer(wy, wx)
        feather = 0.15 + 0.85 * feather / max(float(feather.max()), 1.0)

        output = np.zeros((canvas_h, canvas_w, 3), dtype=np.uint8)
        band_h = 256

        for y0 in range(0, canvas_h, band_h):
            y1 = min(canvas_h, y0 + band_h)
            accum = np.zeros((y1-y0, canvas_w, 3), dtype=np.float32)
            weights = np.zeros((y1-y0, canvas_w), dtype=np.float32)

            for index in used:
                ox, oy = origins[index]
                tx = int(round(ox - min_x))
                ty = int(round(oy - min_y))
                iy0 = max(y0, ty)
                iy1 = min(y1, ty + h)

                if iy1 <= iy0:
                    continue

                sy0, sy1 = iy0 - ty, iy1 - ty
                corrected = images[index][sy0:sy1].astype(np.float32)
                corrected *= gains[index][None, None, :]
                feather_band = feather[sy0:sy1]

                accum[iy0-y0:iy1-y0, tx:tx+w] += (
                    corrected * feather_band[:, :, None]
                )
                weights[iy0-y0:iy1-y0, tx:tx+w] += feather_band

            output[y0:y1] = np.clip(
                accum / np.maximum(weights[:, :, None], 1e-6),
                0, 255,
            ).astype(np.uint8)

            self._progress(f"Blended {y1}/{canvas_h} panorama rows.")

        uncropped_path = folder / "panorama_stitched.jpg"
        cropped_path = folder / self.output_name

        if not cv2.imwrite(
            str(uncropped_path), output,
            [cv2.IMWRITE_JPEG_QUALITY, 95],
        ):
            return False, "Could not save uncropped panorama.", None

        cropped = self._largest_valid_rectangle(output)

        if not cv2.imwrite(
            str(cropped_path), cropped,
            [cv2.IMWRITE_JPEG_QUALITY, 95],
        ):
            return False, "Could not save cropped panorama.", None

        partial = len(used) != total_tiles
        self._progress(
            f"{'PARTIAL' if partial else 'COMPLETE'}: used "
            f"{len(used)}/{total_tiles} tiles; excluded "
            f"{[i+1 for i in discarded]}; residual mean {mean:.1f}px, "
            f"maximum {worst:.1f}px."
        )
        self._progress(f"Uncropped panorama: {uncropped_path}")
        self._progress(f"Cropped panorama: {cropped_path}")

        return True, (
            f"{'Partial' if partial else 'Complete'} mosaic stitched: "
            f"{len(used)}/{total_tiles} tiles."
        ), uncropped_path
