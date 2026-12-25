"""Local plate reinspection and conservative side margins, independent of truth labels."""

import math

import cv2
import numpy as np

from .geometry import iou

# Proposals can choose a crop only. The second model pass must clear the
# operator's original threshold and agree spatially with the proposal.
PROPOSAL_SCORE = 0.10
# Very small objects can occupy less than one cell of the finest feature map.
SMALL_PROPOSAL_SCORE = 0.03
FINE_STRIDE = 8
MAX_CROPS = 3
INPUT_SIZE = (320, 240)
RECHECK_PASSES = (
    "focus",
    "lowlight",
    "directional",
    "side",
    "split",
    "contrast",
    "edge_focus",
    "edge_scale",
)


def focus_windows(width, height, proposals, confirmed):
    """Pick distinct, bounded crops. A strong plate elsewhere is not a veto."""
    windows = []
    for box, score in sorted(proposals, key=lambda p: -p[1]):
        x, y, r, b = box
        if x < 0 or y < 0 or r > width or b > height:
            # A weak edge proposal may choose a crop if mostly visible.
            # The new detection itself must be wholly inside that crop.
            clipped = [max(x, 0), max(y, 0), min(r, width), min(b, height)]
            if clipped[0] >= clipped[2] or clipped[1] >= clipped[3] or iou(box, clipped) < 0.80:
                continue
            x, y, r, b = box = clipped
        w, h = r - x, b - y
        if (
            w < 12
            or h < 4
            or not 1.25 * h <= w <= 7 * h
            or any(iou(box, other) > 0.20 for other in confirmed)
        ):
            continue
        cw = min(width, max(INPUT_SIZE[0], round(3 * w)))
        ch = min(height, max(INPUT_SIZE[1], round(6 * h), round(cw * 0.75)))
        if cw * ch >= width * height * 0.9:
            continue
        left = max(0, min(width - cw, round((x + r - cw) / 2)))
        top = max(0, min(height - ch, round((y + b - ch) / 2)))
        region = [left, top, left + cw, top + ch]
        for previous, seeds in windows:
            lft, top, end, bottom = previous
            if lft <= x and r <= end and top <= y and b <= bottom and iou(region, previous) > 0.65:
                # Share the inference, not the identity of the candidate plate.
                seeds.append((box, score))
                break
        else:
            if len(windows) < MAX_CROPS:
                windows.append((region, [(box, score)]))
    return windows


def focus_views(frame, windows, confirmed, *, detail, budget):
    """Spend any remaining crop budget on one dark frame with unresolved hints."""
    for region, seeds in windows[:budget]:
        x, y, r, b = region
        yield "focus", region, seeds, frame[y:b, x:r]
    # The caller appends confirmations as each local window is processed.
    # Enhanced mode has already seen a second view. Avoid a duplicate pass.
    h, w = frame.shape[:2]
    if detail or confirmed or not windows or len(windows) >= budget or w * h > 1280 * 960:
        return
    low, high, *_ = cv2.minMaxLoc(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    if high >= 128 or high - low < 12:
        return
    seeds = [seed for _, group in windows for seed in group]
    view = cv2.normalize(frame, None, 0, 255, cv2.NORM_MINMAX)
    if not np.array_equal(view, frame):
        yield "lowlight", [0, 0, w, h], seeds, view


def _continuation(columns, pad):
    """A continuous band must cross the detection boundary and have a visible end."""
    if pad <= 0:
        return 0
    stops = np.flatnonzero(~columns)
    length = int(stops[0]) if len(stops) else len(columns)
    return length if length <= pad else 0


def side_support(frame, box):
    """Look for a connected stripe of plate background past either side.

    A partial obstruction may hide most characters at one end. Use the dominant
    hue of the detection itself, never a fixed color or an inferred plate number.
    This only enlarges the written mask. It must not change detection geometry,
    rule observations or the anchors used to form a temporal bridge.
    """
    x, y, r, b = box
    w, h = r - x, b - y
    if not 5 <= h <= 160 or w < 12 or not 1.25 * h <= w <= 7 * h:
        return box
    limit = min(w, 3 * h)
    left = max(0, x - limit - 1)
    right = min(frame.shape[1], r + limit + 1)
    roi = frame[y:b, left:right]
    hue, saturation, value = cv2.split(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV))
    colored = (saturation >= 96) & (value >= 56)
    start, end = x - left, r - left
    core = np.s_[:, start:end]
    votes = hue[core][colored[core]]
    if votes.size * 5 < w * h:
        return box
    peak = int(np.bincount(votes, minlength=180).argmax())
    distance = np.abs(hue.astype(np.int16) - peak)
    support = colored & ((distance < 12) | (distance > 168))
    if np.count_nonzero(support[core]) * 5 < w * h:
        return box
    # Projection alone would join disconnected stripes on different rows.
    _, labels = cv2.connectedComponents(support.astype(np.uint8))
    counts = np.bincount(labels[core].ravel())
    counts[0] = 0
    component = int(counts.argmax())
    if counts[component] * 5 < w * h:
        return box
    active = (labels == component).sum(axis=0) >= max(2, math.ceil(h * 0.08))
    extra_left = (
        _continuation(active[:start][::-1], limit) if active[start : start + 3].all() else 0
    )
    extra_right = _continuation(active[end:], limit) if active[end - 3 : end].all() else 0
    if extra_left + extra_right > w or extra_left + w + extra_right > 7 * h:
        return box
    return [x - extra_left, y, r + extra_right, b]
