"""Bounded YuNet reinspection. A proposal can choose a view, never a mask."""

import math

import cv2
import numpy as np

from .geometry import iou

# Only when no face has been confirmed may a weaker hint from the full pass
# choose a crop. Extra tiles must clear the higher proposal floor.
PROPOSAL_SCORE = 0.10
SMALL_PROPOSAL_SCORE = 0.015
TIGHT_RETRY_SCORE = 0.05
FULL_MAX_EDGE = 960
INPUT_SIZE = 128
CROP_SIDE = 64
TIGHT_SIDE = 52
WIDE_SIDE = 80
MAX_WINDOWS = 3
MAX_REGIONS = 2
STILL_EXTRA = 4


def _vertical_band(crop):
    """Look for an uninterrupted flat strip among otherwise textured columns."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    contrast = int(np.ptp(gray))
    if contrast < 32:
        return False
    spread = np.ptp(gray, axis=0)
    if 2 * np.count_nonzero(spread > contrast / 3) < len(spread):
        return False
    flat = spread <= contrast / 5
    steps = np.diff(np.r_[False, flat, False].astype(np.int8))
    lengths = np.flatnonzero(steps < 0) - np.flatnonzero(steps > 0)
    return bool(np.any(4 * lengths >= len(spread)))


def still_margin(frame, hit, bounds):
    """Protect only confirmed, potentially partial faces. Never shrink a mask."""
    x, y, r, b = hit["box"]
    w, h = r - x, b - y
    left, top, right, bottom = bounds
    dx = dy = 0
    reason = "narrow"
    if 4 * w <= 3 * h:
        # Tall boxes can exclude one cheek. Limit horizontal growth even
        # when the input is large and compute it from the unclipped side.
        dx = min(STILL_EXTRA, max(0, h // 4 - max(x - left, right - r)))
    if (
        hit.get("pass") in ("face_focus", "detail")
        and 8 <= min(w, h)
        and max(w, h) <= CROP_SIDE // 2
        and _vertical_band(frame[y:b, x:r])
    ):
        dx = dy = min(STILL_EXTRA, h // 4)
        reason = "vertical_band"
    if not dx:
        return bounds, {}
    height, width = frame.shape[:2]
    box = [max(0, left - dx), max(0, top - dy), min(width, right + dx), min(height, bottom + dy)]
    if box == bounds:
        return bounds, {}
    return box, {"base_mask": bounds, "face_margin": reason}


def predictions(model, image, width, height):
    """Map to the source view before rounding. Discard landmarks immediately."""
    h, w = image.shape[:2]
    model.setInputSize((w, h))
    _, rows = model.detect(image)
    if rows is None:
        return []
    if rows.ndim != 2 or rows.shape[1] != 15 or not np.isfinite(rows).all():
        raise ValueError("人脸模型输出异常。")
    results = []
    for row in rows:
        x, y, bw, bh = map(float, row[:4])
        score = float(row[-1])
        if not 0 <= score <= 1 or bw <= 0 or bh <= 0:
            raise ValueError("人脸模型输出异常。")
        results.append(
            (x * width / w, y * height / h, (x + bw) * width / w, (y + bh) * height / h, score)
        )
    return results


def _inside(box, other):
    x, y, r, b = box
    return other[0] <= (x + r) / 2 <= other[2] and other[1] <= (y + b) / 2 <= other[3]


def _duplicate(box, confirmed):
    return any(
        iou(box, other) > 0.20 or _inside(box, other) or _inside(other, box) for other in confirmed
    )


def _square(width, height, box, size):
    x, y, r, b = box
    left = max(0, min(width - size, round((x + r - size) / 2)))
    top = max(0, min(height - size, round((y + b - size) / 2)))
    return left, top, left + size, top + size


def _eligible(width, height, ordered, floor):
    for box, score, scale in ordered:
        if score < floor:
            break
        x, y, r, b = box
        w, h = r - x, b - y
        if (
            0 <= x < r <= width
            and 0 <= y < b <= height
            and 0.5 * h <= w <= 1.25 * h
            and min(w, h) >= 6
            and max(w, h) <= TIGHT_SIDE * scale
        ):
            yield box, score, scale


def windows(width, height, proposals, confirmed, *, still):
    """Visit distinct regions before changing scale for an unresolved hint."""
    floor = PROPOSAL_SCORE if confirmed else SMALL_PROPOSAL_SCORE
    ordered = sorted(proposals, key=lambda p: -p[1])
    regions = []

    def selected(box):
        return any(iou(box, seen) > 0.3 for seen, _, _ in regions)

    for box, score, scale in _eligible(width, height, ordered, floor):
        if _duplicate(box, confirmed) or selected(box):
            continue
        regions.append((box, score, scale))
        if len(regions) == MAX_REGIONS:
            break
    tried = set()
    for retry in (False, True):
        for box, score, scale in regions:
            if len(tried) >= MAX_WINDOWS:
                break
            if _duplicate(box, confirmed):
                continue
            x, y, r, b = box
            span = max(r - x, b - y)
            # A broad weak box can include the whole head or background.
            # Tightening that crop can remove the context needed to confirm it.
            broad = span > CROP_SIDE * scale / 2
            if retry and not broad and score < TIGHT_RETRY_SCORE:
                continue
            side = CROP_SIDE
            if retry:
                side = WIDE_SIDE if broad else TIGHT_SIDE
            size = min(width, height, round(side * scale))
            if span > size - 4:
                continue
            region = _square(width, height, box, size)
            if region in tried:
                continue
            tried.add(region)
            yield list(region), box, score, False

    # A tile can outrank the full-view hint for the same small, blurred
    # face. Use the original context once, without visiting a third region.
    if still and not confirmed and regions and max(width, height) > FULL_MAX_EDGE:
        for box, score, scale in _eligible(width, height, ordered, PROPOSAL_SCORE):
            if scale > 1 and selected(box):
                size = min(width, height, round(WIDE_SIDE * scale))
                if size >= CROP_SIDE:
                    yield list(_square(width, height, box, size)), box, score, True
                    break


def restore(region, seed, prediction, confirmed):
    """Reject cut-off detections and votes for unrelated faces in the same crop."""
    left, top, r, b = region
    x, y, right, bottom, _ = prediction
    if not (0 <= x < right <= r - left and 0 <= y < bottom <= b - top):
        return None
    box = [left + x, top + y, left + right, top + bottom]
    overlap = iou(seed, box)
    if overlap < 0.25:
        # A blurred coarse proposal can include the surrounding head. A much
        # smaller confirmation must lie inside it, centred in both dimensions.
        x0, y0, x1, y1 = seed
        if not (
            overlap >= 1 / 16
            and x0 <= box[0] < box[2] <= x1
            and y0 <= box[1] < box[3] <= y1
            and abs(box[0] + box[2] - x0 - x1) <= (x1 - x0) / 2
            and abs(box[1] + box[3] - y0 - y1) <= (y1 - y0) / 2
        ):
            return None
    rounded = [math.floor(box[0]), math.floor(box[1]), math.ceil(box[2]), math.ceil(box[3])]
    return None if _duplicate(rounded, confirmed) else rounded
