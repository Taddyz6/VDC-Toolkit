"""Deterministic public-fixture composites and geometry, independent of detector output."""

import math

import cv2
import numpy as np


def _samples(face, plate, labels):
    for size, height in ((16, 12), (24, 16), (32, 24), (64, 40)):
        width = round(height * 680 / 144)
        portrait = cv2.resize(face, (2 * size, 2 * size), interpolation=cv2.INTER_AREA)
        sign = cv2.resize(plate, (width, height), interpolation=cv2.INTER_AREA)
        for variation in ("normal", "dark", "light", "partial", "blur"):
            track = f"s{size}-{variation}"
            for i in range(12):
                frame = np.full((384, 640, 3), 146, np.uint8)
                x, y = 40 + 10 * i, 42 + 3 * i
                u, v = 425 - 10 * i, 274 - 3 * i
                frame[y : y + 2 * size, x : x + 2 * size] = portrait
                frame[v : v + height, u : u + width] = sign
                face_box = [
                    x + size // 2,
                    y + round(0.4 * size),
                    x + size // 2 + size,
                    y + round(1.55 * size),
                ]
                plate_box = [u, v, u + width, v + height]
                if variation == "dark":
                    frame = cv2.convertScaleAbs(frame, alpha=0.23)
                if variation == "light":
                    frame = cv2.convertScaleAbs(frame, alpha=0.46, beta=137)
                if variation == "partial" and 4 <= i <= 7:
                    for lft, top, right, bottom in (face_box, plate_box):
                        frame[
                            top:bottom,
                            round(0.65 * lft + 0.35 * right) : round(0.35 * lft + 0.65 * right),
                        ] = 146
                if variation == "blur":
                    frame = cv2.blur(frame, (11, 1))
                labels.append(
                    [
                        {"kind": "face", "box": face_box, "track_id": "f-" + track},
                        {"kind": "plate", "box": plate_box, "track_id": "p-" + track},
                    ]
                )
                yield frame
    for i in range(24):
        labels.append([])
        yield np.full((384, 640, 3), 50 + 6 * i, np.uint8)


def _challenge(face, plate, labels):
    """Separate motion/contrast stress cases. Reuse fixtures, vary trajectories."""
    rng = np.random.default_rng(229)
    background = np.tile(np.linspace(52, 205, 640, dtype=np.uint8), (384, 1))
    background = cv2.cvtColor(background, cv2.COLOR_GRAY2BGR)
    for i in range(15):
        x, y = rng.integers([0, 0], [590, 350])
        cv2.rectangle(background, (int(x), int(y)), (int(x + 46), int(y + 18)), (143, 158, 153), -1)
    for variant in ("reverse", "double", "fade", "vertical", "diagonal", "empty"):
        for t in range(16):
            a = background.copy()
            marks = []
            for j in range(2 if variant == "double" else 0 if variant == "empty" else 1):
                # A curved path at new sizes. The second pair moves in the opposite direction.
                size = (21 if j == 0 else 37) + t // 5
                edge = (14 if j == 0 else 29) + t // 5
                width = round(edge * 680 / 144)
                x = 368 - 13 * t if j == 0 else 36 + 7 * t
                y = (50 if j == 0 else 137) + round(12 * math.sin(t / 4))
                u = 50 + 9 * t if j == 0 else 470 - 8 * t
                v = (214 if j == 0 else 298) + round(15 * math.cos(t / 5))
                a[y : y + size * 2, x : x + size * 2] = cv2.resize(
                    face, (2 * size, 2 * size), interpolation=cv2.INTER_AREA
                )
                a[v : v + edge, u : u + width] = cv2.resize(
                    plate, (width, edge), interpolation=cv2.INTER_AREA
                )
                boxes = {
                    "face": [
                        x + size // 2,
                        y + round(0.4 * size),
                        x + size // 2 + size,
                        y + round(1.55 * size),
                    ],
                    "plate": [u, v, u + width, v + edge],
                }
                for kind, box in boxes.items():
                    marks.append({"box": box, "kind": kind, "track_id": f"{variant}-{kind}-{j}"})
                    if variant == "reverse" and 6 <= t <= 8:
                        lft, top, r, b = box
                        mid = (r + lft) // 2
                        a[top:b, mid - 4 : mid + 4] = 130
            if variant == "fade":
                a = cv2.convertScaleAbs(a, alpha=0.18 + 0.32 * t / 15, beta=17)
            if variant == "vertical":
                a = cv2.blur(a, (1, 7))
            if variant == "diagonal":
                a = cv2.filter2D(a, -1, np.eye(9, dtype=np.float32) / 9)
            labels.append(marks)
            yield a


def _variation(face, plate, labels):
    """A different resolution, pixel noise, motion speeds and intermittent visibility."""
    rng = np.random.default_rng(5127)
    h, w = 448, 768
    base = np.zeros((h, w, 3), np.uint8)
    base[:185] = (201, 183, 161)
    base[185:] = (109, 108, 104)
    for _ in range(14):
        x, y = rng.integers([0, 50], [w, 178])
        cv2.rectangle(base, (int(x), int(y)), (int(x) + 40, 185), (94, 101, 107), -1)
    cv2.line(base, (290, 185), (0, h), (184, 184, 184), 6)
    cv2.line(base, (472, 185), (w, h), (184, 184, 184), 6)
    for block, (size, edge) in enumerate(
        ((18, 10), (26, 15), (38, 21), (54, 31), (29, 18), (0, 0))
    ):
        for t in range(12):
            frame = np.roll(base, shift=t * 2, axis=1)
            objects = []
            if size:
                # Targets move separately and can disappear at different times.
                n = size + int(3 * math.sin(t / 3))
                x, y = 62 + 30 * t, 102 + 4 * t
                u, v = 548 - 23 * t, 262 + round(22 * math.cos(t / 3))
                span = round(edge * 4.25)
                if block != 4 or t < 6:
                    frame[y : y + 2 * n, x : x + 2 * n] = cv2.resize(
                        face, (2 * n, 2 * n), interpolation=cv2.INTER_AREA
                    )
                    objects.append(
                        {
                            "kind": "face",
                            "box": [
                                x + n // 2,
                                y + round(0.4 * n),
                                x + n // 2 + n,
                                y + round(1.55 * n),
                            ],
                            "track_id": f"f-{block}",
                        }
                    )
                if block != 4 or t >= 4:
                    frame[v : v + edge, u : u + span] = cv2.resize(
                        plate, (span, edge), interpolation=cv2.INTER_AREA
                    )
                    objects.append(
                        {
                            "kind": "plate",
                            "box": [u, v, u + span, v + edge],
                            "track_id": f"p-{block}",
                        }
                    )
            if block == 1:
                frame = cv2.convertScaleAbs(frame, alpha=0.32)
            if block == 2:
                frame = cv2.GaussianBlur(frame, (7, 7), 1.8)
            if block == 3:
                # A thin moving occluder crosses each target.
                for obj in objects:
                    x0, y0, x1, y1 = obj["box"]
                    x = x0 + round(t * (x1 - x0) / 12)
                    frame[y0:y1, x : x + 8] = (165, 172, 180)
            noise = rng.integers(-10, 11, size=(h, w, 1), dtype=np.int16)
            frame = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)
            labels.append(objects)
            yield frame


def _plates(_face, plate, labels):
    """Plate-only controls on a wider frame. Do not derive labels from predictions."""
    rng = np.random.default_rng(18045)
    background = np.zeros((540, 960, 3), np.uint8)
    background[:216] = (198, 169, 135)
    background[216:] = (99, 93, 87)
    for start, end in ((453, 100), (526, 845)):
        cv2.line(background, (start, 216), (end, 540), (167, 174, 177), 5)
    # Colored surfaces are also present on the empty frames.
    for x, y in ((150, 90), (645, 108), (433, 258)):
        cv2.rectangle(background, (x, y), (x + 83, y + 32), (151, 78, 34), -1)
        cv2.line(background, (x + 8, y + 17), (x + 58, y + 17), (213, 206, 181), 3)
    for scene in ("approach", "pair", "dim", "empty"):
        for i in range(16):
            frame = np.roll(background, (i - 8) * 3, axis=1)
            frame = np.clip(
                frame.astype(np.int16) + rng.integers(-9, 10, (540, 960, 1), dtype=np.int16), 0, 255
            ).astype(np.uint8)
            marks = []
            if scene == "approach":
                placements = [(12 + 29 * i, 315 + round(16 * math.sin(i / 3)), 10 + i)]
            elif scene == "pair":
                placements = [(595 - 15 * i, 327 - i, 16), (324 + 11 * i, 366 + i, 21)]
            elif scene == "dim":
                placements = [(829 - 23 * i, 390 - 4 * i, 24 - i // 2)]
            else:
                placements = []
            for j, (x, y, h) in enumerate(placements):
                w = round(4.4 * h)
                frame[y : y + h, x : x + w] = cv2.resize(
                    plate, (w, h), interpolation=cv2.INTER_AREA
                )
                marks.append(
                    {"kind": "plate", "box": [x, y, x + w, y + h], "track_id": f"{scene}-{j}"}
                )
                if scene == "pair" and 6 <= i < 10:
                    # Opposite ends partly hidden, with a thin strip still visible.
                    start = x if j else x + w - w // 3
                    frame[y - 14 : y + h - 4, start : start + w // 3] = (92, 104, 105)
            if scene == "dim":
                frame = cv2.convertScaleAbs(frame, alpha=0.46, beta=9)
                frame = cv2.blur(frame, (5, 1))
            labels.append(marks)
            yield frame


SUITES = {
    "baseline": ("controlled-video-v1", 640, 384, 12, _samples),
    "stress": ("stress-video-v1", 640, 384, 12, _challenge),
    "variation": ("variation-video-v1", 768, 448, 16, _variation),
    "plates": ("plate-control-v1", 960, 540, 16, _plates),
}
