"""Review cues from actual model counts, independent of provisional or manual masks."""

from collections import Counter

_WINDOW = 12
_MAX_RANGES = 8


class ReviewIndex:
    """Keep the full stream on disk and bounded excerpts in the summary report."""

    def __init__(self):
        self.summary = {}
        self._asset = None
        self._drops = {}
        self._previous = Counter()

    def changes(self, key, frame, masks):
        if key != self._asset:
            self._previous.clear()
            self._drops.clear()
            self._asset = key
        current = Counter(m["kind"] for m in masks if m["origin"] == "model")
        notices = []
        for kind in ("face", "plate"):
            before, now = self._previous[kind], current[kind]
            if kind in self._drops:
                start, peak = self._drops[kind]
                if frame - start >= _WINDOW or now >= peak:
                    del self._drops[kind]
            if before > now and kind not in self._drops:
                self._drops[kind] = (frame, before)
            if kind in self._drops:
                start, peak = self._drops[kind]
                notices.append({"kind": kind, "before": peak, "now": now, "start": start})
        self._previous = current
        return notices

    def add(self, key, frame, reasons):
        groups = self.summary.setdefault(key, {})
        for reason in reasons:
            record = groups.setdefault(reason, {"frames": 0, "ranges": []})
            record["frames"] += 1
            ranges = record["ranges"]
            if ranges and frame == ranges[-1][1] + 1:
                ranges[-1][1] = frame
            elif len(ranges) < _MAX_RANGES:
                ranges.append([frame, frame])
