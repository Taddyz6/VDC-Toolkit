"""Bounded plate reinspection views. Color alone never creates a detection."""

import math
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np

from .geometry import iou

MAX_VIEWS = 2
_MAX_COMPONENTS = 64


@dataclass
class View:
    panel: list[int]
    window: list[int]
    gap: list[int] | None
    method: str

    def image(self, frame):
        x, y, r, b = self.window
        if self.gap is None:
            return frame[y:b, x:r]
        # Omit the occluded columns in the detector input only. No restoration
        # of hidden characters, no changes to the original or the output image.
        left, right = self.gap
        return np.concatenate((frame[y:b, x:left], frame[y:b, right:r]), axis=1)

    def restore(self, box):
        """Map a local prediction to source pixels. Reject one-sided votes."""
        x, y, r, b = self.window
        u, v, w, h = box
        l, t, end, bottom = x + math.floor(u), y + math.floor(v), x + math.ceil(w), y + math.ceil(h)
        if self.gap:
            left, right = self.gap
            end += right - left
            # Prediction must cover at least half of each original fragment.
            if 2 * l > left + self.panel[0] or 2 * end < right + self.panel[2]:
                return None
        restored = [l, t, end, bottom]
        if not (x <= l < end <= r and y <= t < bottom <= b):
            return None
        if iou(self.panel, restored) < (0.55 if self.gap else 0.4):
            return None
        return restored


def _components(selection):
    if not selection.any():
        return
    _, labels, stats, _ = cv2.connectedComponentsWithStats(selection.astype(np.uint8))
    widths, heights, sizes = stats[:, 2:].T
    candidates = np.flatnonzero(
        (heights >= 8)
        & (heights <= 160)
        & (widths >= 0.75 * heights)
        & (widths <= 6.5 * heights)
        & (sizes >= 0.25 * widths * heights)
    )
    for index in sorted(candidates, key=sizes.__getitem__, reverse=True)[:_MAX_COMPONENTS]:
        if not index:
            continue
        x, y, w, h, _ = map(int, stats[index])
        yield (x, y, w, h), labels[y : y + h, x : x + w] == index


def _panels(frame):
    """Find bright-on-color or neutral high-contrast regions at a bounded scale."""
    height, width = frame.shape[:2]
    factor = min(1, 1280 / width, 960 / height)
    if factor < 1:
        size = max(1, round(width * factor)), max(1, round(height * factor))
        frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
    sx, sy = width / frame.shape[1], height / frame.shape[0]
    hue, saturation, value = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
    if value.max() <= 155:
        return
    for neutral in (False, True):
        selection = (
            (saturation <= 54) & (value < 78) if neutral else (saturation >= 96) & (value >= 56)
        )
        for (x, y, w, h), support in _components(selection):
            region = np.s_[y : y + h, x : x + w]
            light = (value[region] > 155) & (saturation[region] < 100)
            if light.sum() < 0.07 * w * h:
                continue
            box = [round(x * sx), round(y * sy), round((x + w) * sx), round((y + h) * sy)]
            if neutral:
                # Never pair separate grey panels by hue.
                if w >= 2.75 * h and saturation[region].mean() < 54:
                    yield box, None, 0
                continue
            votes = np.bincount(hue[region][support], minlength=180)
            n = w // 3
            imbalance = abs(support[:, :n].mean() - support[:, -n:].mean())
            yield box, int(votes.argmax()), imbalance


def _choices(frame):
    fragments = []
    for box, hue, imbalance in _panels(frame):
        x, y, r, b = box
        if hue is None:
            yield box, None, "contrast"
        elif r - x < 2.75 * (b - y):
            fragments.append((box, hue))
        elif imbalance >= 0.25:
            yield box, None, "side"
    # Ambiguous neighbours may be different plates. Neither gets paired.
    pairs = []
    partners = Counter()
    for (a, hue), (b, hue2) in combinations(sorted(fragments), 2):
        top, bottom = min(a[1], b[1]), max(a[3], b[3])
        w, h, gap = b[2] - a[0], bottom - top, b[0] - a[2]
        diff = abs(hue2 - hue)
        if (
            2.75 * h <= w <= 6.5 * h
            and max(3, round(0.08 * w)) <= gap <= 0.40 * w
            and min(a[3], b[3]) - max(a[1], b[1]) >= 0.70 * h
            and min(diff, 180 - diff) < 12
        ):
            pairs.append((a, b, top, bottom))
            partners.update((tuple(a), tuple(b)))
    for a, b, top, bottom in pairs:
        if partners[tuple(a)] == partners[tuple(b)] == 1:
            yield [a[0], top, b[2], bottom], [a[2], b[0]], "split"


def views(frame, confirmed):
    """Propose up to two additional views excluding already located plates."""
    height, width = frame.shape[:2]
    count = 0
    for panel, gap, method in _choices(frame):
        if any(iou(panel, known) > 0.2 for known in confirmed):
            continue
        x, y, r, b = panel
        if gap:
            extra = gap[1] - gap[0]
            # Use a conventional 4:3 view around the two visible fragments.
            size = max(384, 2 * (r - x - extra))
            cw, ch = min(width, size + extra), min(height, round(size * 0.75))
        else:
            # Leave more horizontal context than vertical around a visible end.
            cw, ch = min(width, 2 * (r - x)), min(height, 4 * (b - y))
        left = max(0, min(width - cw, round((x + r - cw) / 2)))
        top = max(0, min(height - ch, round((y + b - ch) / 2)))
        yield View(panel, [left, top, left + cw, top + ch], gap, method)
        count += 1
        if count == MAX_VIEWS:
            return


def repeated_bars(frame, box):
    """Route periodic, vertically uniform grilles in auxiliary views to review."""
    x, y, r, b = box
    if b - y < 8 or r - x < 18:
        return False
    margin = (b - y) // 3
    sample = frame[y + margin : b - margin, x:r]
    if max(sample.shape[:2]) > 512:
        sample = cv2.resize(sample, (512, min(128, sample.shape[0])), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
    levels = np.median(gray, axis=0)
    low, high = np.percentile(levels, (10, 90))
    if high - low < 50:
        return False
    threshold = (low + high) / 2
    stripe = levels > threshold
    if np.mean((gray > threshold) != stripe) > 0.04:
        return False
    edges = np.diff(np.r_[False, stripe, False].astype(np.int8))
    starts = np.flatnonzero(edges > 0)
    if len(starts) < 4:
        return False
    widths = np.flatnonzero(edges < 0) - starts
    for series in (widths, np.diff(starts)):
        center = np.median(series)
        if np.mean(np.abs(series - center) <= max(1, 0.15 * center)) < 0.80:
            return False
    return True


def _bars(block):
    """Count only vertically uniform, evenly spaced bright strokes."""
    levels = np.median(block, axis=0)
    low, high = np.percentile(levels, (10, 90))
    if high - low < 24 or np.std(block.mean(axis=0)) < 0.84 * np.std(block):
        return 0
    edges = np.diff(np.r_[False, levels > (low + high) / 2, False].astype(np.int8))
    left, right = np.flatnonzero(edges > 0), np.flatnonzero(edges < 0)
    if len(left) < 4 or np.ptp(right - left) > 2:
        return 0
    spacing = np.diff((left + right) / 2)
    pitch = np.median(spacing)
    if np.max(np.abs(spacing - pitch)) > max(1, 0.2 * pitch):
        return 0
    if right[-1] - left[0] < 0.75 * len(levels):
        return 0
    return len(left)


def twin_grilles(frame, box):
    """Require two aligned copies, not just one row of similar glyphs."""
    x, y, r, b = box
    w, h = r - x, b - y
    if not (10 <= h <= 96 and h <= w <= 6 * h):
        return False
    # A small horizontal smoothing window bridges the gaps made by pale
    # vertical strokes. Only use chroma to propose the two regions.
    offset = max(0, x - 5 * h)
    band = frame[y + h // 3 : b - h // 3, offset : r + 5 * h]
    x, r = x - offset, r - offset
    color = np.median(cv2.blur(band, (5, 1)), axis=0)
    chroma = np.ptp(color, axis=1)
    cutoff = max(18, 0.5 * np.percentile(chroma[x:r], 80))
    edges = np.diff(np.r_[False, chroma >= cutoff, False].astype(np.int8))
    panels = [
        (l, end)
        for l, end in zip(np.flatnonzero(edges > 0), np.flatnonzero(edges < 0), strict=True)
        if h < end - l < 3 * h
    ]
    if len(panels) != 2:
        return False
    (a, c), (d, e) = panels
    if not (0.3 * h <= d - c <= 2 * h and abs((c - a) - (e - d)) <= 0.15 * h):
        return False
    # One panel or their union must account for the detection itself.
    if not any((min(r, end) - max(x, l)) >= 0.70 * max(w, end - l) for l, end in (*panels, (a, e))):
        return False
    if np.max(np.abs(color[a:c].mean(axis=0) - color[d:e].mean(axis=0))) > 12:
        return False
    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    count = _bars(gray[:, a:c])
    return count > 0 and count == _bars(gray[:, d:e])
