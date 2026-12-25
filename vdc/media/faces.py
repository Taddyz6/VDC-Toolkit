"""Bounded YuNet reinspection. A proposal can choose a view, never a mask."""

import math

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


def windows(width, height, proposals, confirmed):
    """Visit distinct regions before changing scale for an unresolved hint."""
    floor = PROPOSAL_SCORE if confirmed else SMALL_PROPOSAL_SCORE
    regions = []
    for box, score, scale in sorted(proposals, key=lambda p: -p[1]):
        if score < floor:
            break
        x, y, r, b = box
        w, h = r - x, b - y
        if (
            not (0 <= x < r <= width and 0 <= y < b <= height)
            or not 0.5 * h <= w <= 1.25 * h
            or min(w, h) < 6
            or max(w, h) > TIGHT_SIDE * scale
            or _duplicate(box, confirmed)
            or any(iou(box, seen) > 0.3 for seen, _, _ in regions)
        ):
            continue
        regions.append((box, score, scale))
        if len(regions) == MAX_REGIONS:
            break
    tried = set()
    for retry in (False, True):
        for box, score, scale in regions:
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
            left = max(0, min(width - size, round((x + r - size) / 2)))
            top = max(0, min(height - size, round((y + b - size) / 2)))
            region = left, top, left + size, top + size
            if region in tried:
                continue
            tried.add(region)
            yield list(region), box, score
            if len(tried) >= MAX_WINDOWS:
                return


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
