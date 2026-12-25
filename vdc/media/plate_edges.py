"""Bounded checks of image-wide plate proposals in still photos only."""

import math

import cv2
import numpy as np

from .geometry import covered, iou
from .plates import INPUT_SIZE, MAX_CROPS, PROPOSAL_SCORE

CHECK_BELOW = 0.65
SPILL_BELOW = 0.80
MIN_OVERLAP = 0.30
LOCAL_WIDTH = 144
LOCAL_HEIGHT = 108


def reduced(frame, width=640):
    """Match the model input's aspect envelope without stretching the subject."""
    h, w = frame.shape[:2]
    scale = min(1, width / w, (width * 3 // 4) / h)
    if scale == 1:
        return frame
    return cv2.resize(
        frame, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA
    )


def project(box, source, target):
    """Round outwards, including for two different non-integral scale factors."""
    if source is target:
        return box
    h, w = source.shape[:2]
    height, width = target.shape[:2]
    x, y, r, b = box
    return [x * width // w, y * height // h, (r * width + w - 1) // w, (b * height + h - 1) // h]


def neighbours(first, second):
    (x, y, r, b), (u, v, end, bottom) = sorted((first, second))
    height = max(b - y, bottom - v)
    return (
        0 <= u - r <= 2 * height
        and min(b, bottom) - max(y, v) >= 0.7 * height
        and abs((r - x) - (end - u)) < 0.5 * height
    )


def fine_detail(frame, *, native=False):
    """Small lettering can be lost in the reduced view, even in the mask margin."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    smooth = cv2.blur(cv2.medianBlur(gray, 3), (1, 3))
    strong = cv2.absdiff(smooth[:, 2:], smooth[:, :-2]) >= 8
    transitions = strong[:, 1:] & ~strong[:, :-1]
    density = cv2.boxFilter(
        transitions.astype(np.uint8),
        cv2.CV_16U,
        (40 if native else 64, 5),
        normalize=False,
        borderType=cv2.BORDER_CONSTANT,
    )
    # Five or more distinct runs per row on average require closer inspection.
    # Never derive a new detection from image texture.
    # On large originals, check for dense native strokes *in addition*
    # to inspecting the wider neighbourhood in the reduced view.
    dense = density >= (30 if native else 25)
    if native:
        # Adjacent two-pixel strokes can merge into a single uninterrupted
        # response. Retain the mask if at least 3/4 of a small patch is active.
        activity = cv2.boxFilter(
            strong[:, 1:].astype(np.uint8),
            cv2.CV_16U,
            (32, 5),
            normalize=False,
            borderType=cv2.BORDER_CONSTANT,
        )
        dense |= activity >= 120
    x, y, w, h = cv2.boundingRect(dense.astype(np.uint8))
    return [x, y, x + w, y + h] if w else None


def edge_candidate(source, width, left, right, score):
    """Inspect one clipped side only. Full-view votes need gross overflow too."""
    if not ((left < 0) ^ (right > width)):
        return False
    if source == "detail" and score < CHECK_BELOW:
        return True
    return (
        source in ("full", "detail")
        and score < SPILL_BELOW
        and right - left > width
        and max(-left, right - width) >= width / 10
    )


def needs_check(frame, box, score, confirmed=()):
    """Protect high scores, small plates and close-ups with repeated contrast."""
    height, width = frame.shape[:2]
    x, y, r, b = box
    w, h = r - x, b - y
    if score >= SPILL_BELOW or 3 * w < 2 * width or 4 * w * h < width * height or w < 160 or h < 48:
        return False
    if any(hit["kind"] == "plate" and iou(hit["box"], box) > 0 for hit in confirmed):
        return False

    # Count separate runs of horizontal intensity changes, not individual
    # pixels along a long edge. Texture can protect a box, never create one.
    crop = cv2.resize(frame[y:b, x:r], (160, 48), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    if np.ptp(gray) < 12:
        return False  # Too little contrast to interpret the texture reliably.
    strong = np.abs(np.diff(gray.astype(np.int16), axis=1)) >= max(5, 0.1 * np.ptp(gray))
    runs = strong[:, 0].astype(int) + np.count_nonzero(strong[:, 1:] & ~strong[:, :-1], axis=1)
    # A skyline can be dense on just one side of the horizon. Protect
    # substantial texture across both halves, not a single end of the crop.
    dense = runs >= 8
    return dense.mean() < 0.5 or min(dense[:24].mean(), dense[24:].mean()) < 0.20


def confirmations(frame, predict, threshold):
    """Retain faint stroke contrast when changing scale. Use no reflected text."""
    height, width = frame.shape[:2]
    w, h = INPUT_SIZE
    left, top = w // 4, h // 4
    view = cv2.normalize(frame, None, 0, 255, cv2.NORM_MINMAX)
    image = np.empty((h, w, 3), np.uint8)
    image[:] = cv2.mean(view)[:3]
    image[top:-top, left:-left] = cv2.resize(view, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    for kind, (x, y, r, b, score) in predict(image, threshold):
        if kind != "plate" or score < threshold:
            continue
        if (x < left and r > w - left) or (y < top and b > h - top):
            continue
        x, y = max(x, left), max(y, top)
        r, b = min(r, w - left), min(b, h - top)
        if x < r and y < b:
            yield (
                [
                    math.floor((float(x) - left) * width / (w // 2)),
                    math.floor((float(y) - top) * height / (h // 2)),
                    math.ceil((float(r) - left) * width / (w // 2)),
                    math.ceil((float(b) - top) * height / (h // 2)),
                ],
                score,
            )


def _hit(box, score, method, **info):
    return {
        "kind": "plate",
        "origin": "model",
        "pass": method,
        "box": box,
        "score": round(score, 6),
        **info,
    }


def _periodic_markers(frame, band):
    """Recognize a line of separated lights or a tall fence, not normal text."""
    x, y, r, b = band
    w, h = r - x, b - y
    if not (24 <= w <= 108 and 5 <= h <= 54) or 2 * h <= w <= 9 * h:
        return False
    gray = cv2.cvtColor(frame[y:b, x:r], cv2.COLOR_BGR2GRAY)
    low, high = np.percentile(np.median(gray, axis=0), (5, 95))
    if high - low < 24:
        return False
    bright = (gray > (low + high) / 2).mean(axis=0) >= 0.65
    edges = np.diff(np.r_[False, bright, False].astype(np.int8))
    left, right = np.flatnonzero(edges > 0), np.flatnonzero(edges < 0)
    inside = (left > 0) & (right < w)
    left, right = left[inside], right[inside]
    if len(left) < 5 or np.ptp(right - left) > 1 or right[-1] - left[0] < w / 2:
        return False
    pitches = np.diff((left + right) / 2)
    return np.ptp(pitches) <= 1 and (pitches.min() >= 1.5 * h or pitches.max() <= h / 3)


def _local(frame, band, output, predict, threshold, *, check_markers=False, source=None):
    """Return a local plate, or evidence of regular markers after two empty views."""
    height, width = frame.shape[:2]
    source = frame if source is None else source
    x, y, r, b = band
    markers = check_markers and _periodic_markers(frame, band)
    if not markers and not (24 <= r - x <= 108 and 4 <= b - y <= 28 and r - x >= 2 * (b - y)):
        return None, False
    left = max(0, min(width - LOCAL_WIDTH, (x + r - LOCAL_WIDTH) // 2))
    top = max(0, min(height - LOCAL_HEIGHT, (y + b - LOCAL_HEIGHT) // 2))
    window = [left, top, left + LOCAL_WIDTH, top + LOCAL_HEIGHT]
    crop = frame[top : window[3], left : window[2]]
    for sharpen in (False, True):
        if output.panel_windows + output.focus_windows >= MAX_CROPS:
            return None, False
        output.focus_windows += 1
        view = (
            cv2.addWeighted(crop, 6, cv2.GaussianBlur(crop, (5, 5), 1), -5, 0) if sharpen else crop
        )
        best = None
        for kind, (u, v, end, bottom, score) in predict(view, threshold):
            markers = False  # Even a clipped or ambiguous response warrants protection.
            if (
                kind != "plate"
                or score < threshold
                or not (0 < u < end < LOCAL_WIDTH and 0 < v < bottom < LOCAL_HEIGHT)
            ):
                continue
            box = [
                left + math.floor(u),
                top + math.floor(v),
                left + math.ceil(end),
                top + math.ceil(bottom),
            ]
            w, h = box[2] - box[0], box[3] - box[1]
            if not (
                20 <= w <= 104
                and 6 <= h <= 32
                and 2 * h <= w <= 7 * h
                and iou(band, box) >= MIN_OVERLAP
            ):
                continue
            if not best or score > best[0]:
                best = score, box
        if best and not output.ambiguous(source, project(best[1], frame, source)):
            hit = _hit(
                project(best[1], frame, source),
                best[0],
                "edge_focus",
                window=project(window, frame, source),
                band=project(band, frame, source),
                sharpened=sharpen,
            )
            if frame is not source:
                hit["view_size"] = [width, height]
            return hit, False
    return None, markers


def _companion(frame, hit, output, predict, threshold, enhance):
    """Look across a central occluder only if the first half touches one edge."""
    height, width = frame.shape[:2]
    x, y, r, b = hit["box"]
    if not (
        hit["pass"] == "full"
        and hit["score"] >= CHECK_BELOW
        and (x == 0 or r == width)
        and width <= 3 * (r - x) < 2 * width
        and 3 * (b - y) >= height
    ):
        return
    base = reduced(frame) if width > 800 or height > 600 else frame
    _, view = enhance(base, directional_only=True)
    if np.array_equal(view, base):
        return
    output.edge_windows += 1
    best = None
    for kind, (u, v, end, bottom, score) in predict(view, threshold):
        if base is not frame:
            u, end = float(u) * width / view.shape[1], float(end) * width / view.shape[1]
            v, bottom = float(v) * height / view.shape[0], float(bottom) * height / view.shape[0]
        if kind != "plate" or score < threshold or not (0 <= v < bottom <= height):
            continue
        if not ((x == 0 and u < r < width < end) or (r == width and u < 0 < x < end)):
            continue
        if (end - u) * (bottom - v) > width * height:
            continue
        box = [max(0, math.floor(u)), math.floor(v), min(width, math.ceil(end)), math.ceil(bottom)]
        overlap = min(b, box[3]) - max(y, box[1])
        if 4 * overlap < 3 * max(b - y, box[3] - box[1]) or 2 * (box[2] - box[0]) < width:
            continue
        if iou(hit["box"], box) <= MIN_OVERLAP and (not best or score > best[0]):
            best = score, box
    if best and not covered(best[1], [row for row in output if row["kind"] == "plate"]):
        output.append(_hit(best[1], best[0], "directional"))


def _near(box, band):
    """A distant patch must not displace a close-up elsewhere in the image."""
    x, y, r, b = box
    dx, dy = (r - x + 4) // 5, (b - y + 4) // 5
    cx, cy = (band[0] + band[2]) // 2, (band[1] + band[3]) // 2
    return x - dx <= cx < r + dx and y - dy <= cy < b + dy


def confirm_mono(frame, output, weak, predict, threshold):
    """A neutral plate can merge into a dark road in the panel search."""
    height, width = frame.shape[:2]
    if (
        width < LOCAL_WIDTH
        or height < LOCAL_HEIGHT
        or not output.focus_windows
        or output.focus_windows + output.panel_windows >= MAX_CROPS
        or any(hit["kind"] == "plate" for hit in output)
    ):
        return
    for (l, t, end, bottom), score in sorted(weak, key=lambda s: -s[1])[:MAX_CROPS]:
        if score < PROPOSAL_SCORE or not (0 <= l < end <= width and 0 <= t < bottom <= height):
            continue
        x, y, r, b = math.floor(l), math.floor(t), math.ceil(end), math.ceil(bottom)
        w, h = r - x, b - y
        if not (24 <= w <= 104 and 6 <= h <= 28 and 2 * h <= w <= 7 * h):
            continue
        _, sat, light = cv2.split(cv2.cvtColor(frame[y:b, x:r], cv2.COLOR_BGR2HSV))
        if (sat <= 54).mean() < 0.85 or (light < 78).mean() < 0.5 or (light > 155).mean() < 0.07:
            continue
        panel = [x, y, r, b]
        local, _ = _local(frame, panel, output, predict, max(CHECK_BELOW, threshold))
        if local and iou(panel, local["box"]) >= 0.5:
            local["pass"] = "contrast"
            local["panel"] = local.pop("band")
            local["proposal_score"] = round(score, 6)
            output.append(local)
        return


def review(frame, output, disputed, weak, settings, predict, enhance):
    """Keep original votes unless an isolated wide edge box can be resolved."""
    h, w = frame.shape[:2]
    if w < 160 or h < 120:
        return
    large = w > 800 or h > 600
    threshold = settings["plate_score"]
    plates = [hit for hit in output if hit["kind"] == "plate"]
    if not disputed:
        if settings["detail"] and not large:
            return
        if plates:
            # An overlapping tile may only have seen part of the opposite end.
            if len(plates) == 1 or (large and len(plates) == 2 and plates[1]["pass"] == "detail"):
                _companion(frame, plates[0], output, predict, threshold, enhance)
            return
        # A weak full-image proposal cannot create a mask. It can only
        # trigger a check of an unusually wide candidate at another scale.
        seeds = [
            box
            for box, score in weak
            if score >= PROPOSAL_SCORE
            and ((box[0] < 0) ^ (box[2] > w))
            and 0 <= box[1] < box[3] <= h
            and 3 * (box[2] - box[0]) >= 2 * w
            and 4 * (box[3] - box[1]) >= h
        ]
        if not seeds:
            return
    view = reduced(frame) if large else frame
    if view.shape[1] < 160 or view.shape[0] < 120:
        return
    # Do not use the reduced view to erase fine text visible only at
    # source resolution. Bound the extra native work at UHD.
    if disputed and large and (w * h > 3840 * 2160 or fine_detail(frame, native=True)):
        return
    band = fine_detail(view)
    output.edge_windows += 1
    support = [
        (project(box, view, frame), score) for box, score in confirmations(view, predict, threshold)
    ]
    if not disputed:
        for box, score in sorted(support, key=lambda x: -x[1]):
            if (
                score >= CHECK_BELOW
                and (box[0] == 0 or box[2] == w)
                and 3 * (box[2] - box[0]) >= 2 * w
                and any(iou(seed, box) >= 0.5 for seed in seeds)
            ):
                output.append(_hit(box, score, "edge_scale"))
                return
        if band:
            local, _ = _local(view, band, output, predict, threshold, source=frame)
            if local:
                output.append(local)
        return
    for hit in disputed:
        if any(iou(hit["box"], other) >= MIN_OVERLAP for other, _ in support):
            continue
        if band:
            if len(plates) != 1 or not _near(hit["box"], project(band, view, frame)):
                continue
            local, markers = _local(
                view, band, output, predict, threshold, check_markers=True, source=frame
            )
            if local:
                output.append(local)
            elif not markers:
                continue
        output.remove(hit)
        output.plate_edges.append(hit)
