"""Half-open pixel geometry shared by diagnostics and scoring."""

from itertools import pairwise


def _intersection(a, b):
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def iou(a, b):
    overlap = _area(_intersection(a, b))
    return overlap / (_area(a) + _area(b) - overlap)


def union_area(boxes):
    """Count half-open rectangles once, without allocating a frame-sized bitmap."""
    if len(boxes) < 2:
        return _area(boxes[0]) if boxes else 0
    edges = sorted({x for box in boxes for x in (box[0], box[2])})
    rows = sorted(boxes, key=lambda b: b[1])
    area = 0
    for left, right in pairwise(edges):
        last = 0
        for x, y, r, b in rows:
            if x <= left and r >= right and b > last:
                area += (right - left) * (b - max(last, y))
                last = b
    return area


def covered(target, masks):
    """Test exact rectangle union, without adding overlapping areas or rasterizing."""
    clips = [_intersection(target, mask["box"]) for mask in masks]
    if tuple(target) in clips:
        return True
    clips = sorted((c for c in clips if _area(c)), key=lambda c: c[1])
    edges = {target[0], target[2]}
    for x, _, r, _ in clips:
        edges.update((x, r))
    for left, right in pairwise(sorted(edges)):
        bottom = target[1]
        for x, y, r, b in clips:
            if y > bottom:
                break
            if x <= left and right <= r:
                bottom = max(bottom, b)
        if bottom < target[3]:
            return False
    return True
