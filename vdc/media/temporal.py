"""Bounded lookahead for review-only interpolation between two *real* detections.

There is no extrapolation, synthetic boxes cannot seed another match, and
competing same-class tracks veto an assignment. The caller keeps these masks
on hold until reviewed.
"""

from collections import defaultdict, deque
from itertools import islice

from .geometry import iou

MAX_BRIDGE = 6


def _size(box):
    return box[2] - box[0], box[3] - box[1]


def _near(left, right, steps):
    for axis, (a, b) in enumerate(zip(_size(left), _size(right), strict=True)):
        if min(a, b) < 0.6 * max(a, b):
            return False
        delta = abs(right[axis] + right[axis + 2] - left[axis] - left[axis + 2]) / 2
        if delta > steps * max(a, b):
            return False
    return True


def _interpolate(a, b, i, n):
    # Floor minima, ceil maxima. Interior bounds stay inside the original image.
    return [
        ((n - i) * x + i * y + (n - 1 if k >= 2 else 0)) // n
        for k, (x, y) in enumerate(zip(a, b, strict=True))
    ]


def _boxes(row, kind):
    return (d["box"] for d in row if d["kind"] == kind)


def _support(previous, kind, a, b, n):
    expected = _interpolate(a, b, -1, n)
    nearby = [d for d in previous if d["kind"] == kind and _near(expected, d["box"], 0.50)]
    return len(nearby) == 1 and nearby[0].get("pass") != "split"


def _bridges(index, previous, window, limit):
    # A local crop may show only one side of an occluded face. It can add a
    # mask on this frame, but must neither anchor nor interrupt a primary track.
    def primary(row):
        return [d for d in row if d.get("pass") != "face_focus"]

    previous = primary(previous)
    window = [primary(row) for row in window]
    for hit in window[0]:
        # A match across a removed occluder may help mask this frame only.
        if hit.get("pass") == "split":
            continue
        kind, a = hit["kind"], hit["box"]
        for n in range(1, min(limit + 2, len(window))):
            candidates = [d for d in window[n] if d["kind"] == kind and _near(a, d["box"], n)]
            if not candidates:
                continue
            # Only the first plausible future observation can end a gap.
            if n == 1 or len(candidates) != 1 or candidates[0].get("pass") == "split":
                break
            b = candidates[0]["box"]
            if sum(_near(box, b, n) for box in _boxes(window[0], kind)) != 1:
                break
            # A new plate track can start just beyond the forward gate and
            # move back into it. Its own previous frame is stronger evidence
            # than a proposed bridge across the scene change.
            if kind == "plate" and any(iou(box, b) >= 0.5 for box in _boxes(window[n - 1], kind)):
                break
            following = window[n + 1] if n + 1 < len(window) else []
            if (n > 2 or not iou(a, b)) and not (
                _support(previous, kind, a, b, n) or _support(following, kind, b, a, n)
            ):
                break
            for offset in range(1, n):
                yield (
                    index + offset,
                    {
                        "kind": kind,
                        "box": _interpolate(a, b, offset, n),
                        "anchors": [index, index + n],
                    },
                )
            break


def sequence(detections, limit):
    """Yield previous, current, next and proposals, storing only a few box lists."""
    if type(limit) is not int or not 0 <= limit <= MAX_BRIDGE:
        raise ValueError("跨帧补框上限须为 0 到 6 的整数。")
    iterator = iter(detections)
    window = deque(islice(iterator, limit + 3 if limit else 2))
    pending = defaultdict(list)
    previous = []
    index = 0
    while window:
        if limit:
            for frame, hint in _bridges(index, previous, window, limit):
                pending[frame].append(hint)
        yield previous, window[0], window[1] if len(window) > 1 else [], pending.pop(index, [])
        previous = window.popleft()
        index += 1
        item = next(iterator, None)
        if item is not None:
            window.append(item)
