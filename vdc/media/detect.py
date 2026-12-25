"""Native OpenCV CPU inference. Coordinates are half-open original-image pixels."""

import math
from pathlib import Path

import cv2
import numpy as np

from . import faces, plate_edges
from .geometry import iou
from .models import CATALOG, prepare
from .occlusion import MAX_VIEWS, repeated_bars, twin_grilles, views
from .plates import (
    FINE_STRIDE,
    INPUT_SIZE,
    MAX_CROPS,
    PROPOSAL_SCORE,
    SMALL_PROPOSAL_SCORE,
    focus_views,
    focus_windows,
)

_DIAGONAL = np.diag(cv2.getGaussianKernel(9, 2, cv2.CV_32F).ravel())


def _anchors():
    # LPD-YuNet heads in model output order. References in docs/media-notices.md.
    levels = ((10, 16, 24), (32, 48), (64, 96), (128, 192, 256))
    anchors = []
    for stride, scales in zip((FINE_STRIDE, 16, 32, 64), levels, strict=True):
        for y in range(240 // stride):
            for x in range(320 // stride):
                for size in scales:
                    anchors.append(((x + 0.5) * stride, (y + 0.5) * stride, size * 0.1))
    return np.asarray(anchors, dtype=np.float32)


_PRIORS = _anchors()


def _plate_boxes(predictions, width, height, threshold):
    offsets, classes, qualities = predictions
    if (
        offsets.shape != (len(_PRIORS), 14)
        or classes.shape != (len(_PRIORS), 2)
        or qualities.shape != (len(_PRIORS), 1)
        or not all(np.isfinite(v).all() for v in predictions)
    ):
        raise ValueError("号牌模型输出异常。")
    scores = np.sqrt(classes[:, 1].clip(0, 1) * qualities[:, 0].clip(0, 1))
    mask = scores >= threshold
    # Offsets 8 and 9 describe the centre. Only the four corners define the plate.
    points = offsets[mask][:, [4, 5, 6, 7, 10, 11, 12, 13]].reshape(-1, 4, 2)
    priors = _PRIORS[mask]
    corners = priors[:, None, :2] + points * priors[:, None, 2:]
    corners *= (width / 320, height / 240)
    if not np.isfinite(corners).all():
        raise ValueError("车牌坐标超出支持范围。")
    for box, score in zip(corners, scores[mask], strict=True):
        x, y = box.min(axis=0)
        r, b = box.max(axis=0)
        # Some background proposals cross both sides of the window. Clipping
        # before validation would make a whole strip look like a license plate.
        # A real close-up crossing both borders also needs a manual check.
        spans = (x < 0 and r > width) or (y < 0 and b > height)
        yield ("oversized" if spans else "plate"), (x, y, r, b, float(score))


def _tiles(w: int, h: int):
    yield (0, 0, w, h)
    tile_w = min(w, 800, max(320, (w * 3 + 4) // 5))
    tile_h = min(h, 600, max(240, (h * 3 + 4) // 5))
    if (w, h) == (tile_w, tile_h):
        return

    def starts(length, size):
        return sorted({min(i, max(0, length - size)) for i in range(0, length, size * 3 // 4)})

    for y in starts(h, tile_h):
        for x in starts(w, tile_w):
            yield x, y, x + tile_w, y + tile_h


def _supplements(w, h):
    """One enlarged pass for a small frame, overlapping windows for larger frames."""
    if w <= 800 and h <= 600:
        yield 0, 0, w, h
    else:
        windows = _tiles(w, h)
        next(windows)
        yield from windows


def _enhance(crop, *, directional_only=False):
    """Build auxiliary inputs only. Edge imbalance is a hint, not proof of motion."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    low, high, *_ = cv2.minMaxLoc(gray)
    if high - low < 12:
        return crop, crop
    dx, dy = (cv2.Sobel(gray, cv2.CV_32F, *axes, ksize=3) for axes in ((1, 0), (0, 1)))
    gx, gy, cross = (cv2.mean(v)[0] for v in (dx * dx, dy * dy, dx * dy))
    # Use the two off-axis directions only when the gradient correlation is strong.
    # All decisions affect the auxiliary view only. No pixels are copied back.
    if 2 * abs(cross) > 0.38 * (gx + gy):
        kernel = _DIAGONAL if cross < 0 else np.fliplr(_DIAGONAL)
        smooth = cv2.filter2D(crop, -1, kernel)
    elif min(gx, gy) < 0.4 * max(gx, gy):
        kernel = (9, 1) if gx < gy else (1, 9)
        smooth = cv2.GaussianBlur(crop, kernel, 2)
    else:
        if directional_only:
            return crop, crop
        normalized = cv2.normalize(crop, None, 0, 255, cv2.NORM_MINMAX)
        return normalized, normalized
    if directional_only:
        return crop, cv2.addWeighted(crop, 6, smooth, -5, 0)
    return cv2.addWeighted(crop, 4.5, smooth, -3.5, 0), cv2.addWeighted(crop, 6, smooth, -5, 0)


class Detections(list):
    oversized = 0
    edge_windows = 0
    face_windows = 0
    focus_windows = 0
    panel_windows = 0

    def __init__(self, rows=()):
        super().__init__(rows)
        self.patterns = []
        self.pattern_hits = []
        self.plate_edges = []

    def ambiguous(self, frame, box):
        if not repeated_bars(frame, box):
            return False
        self._note_pattern(box)
        return True

    def _note_pattern(self, box):
        if not any(iou(box, earlier) > 0.3 for earlier in self.patterns):
            self.patterns.append(box)

    def review_grilles(self, frame):
        h, w = frame.shape[:2]
        checks = None
        paired = []
        for hit in [row for row in self if row["kind"] == "plate"]:
            direct = hit["pass"] in ("full", "detail", "directional")
            strong = hit["score"] >= (0.80 if direct else 0.95)
            if strong and hit["pass"] != "detail":
                continue
            box = hit["box"]
            if not strong and twin_grilles(frame, box):
                self._flag_grille(hit)
                continue
            x, y, r, b = box
            if max(w, h) <= 800 or not (b - y <= r - x <= 6 * (b - y)) or b - y < 16:
                continue
            if checks is None:
                checks = [plate_edges.reduced(frame, side) for side in (640, 800)]
            if all(twin_grilles(v, plate_edges.project(box, frame, v)) for v in checks):
                paired.append((hit, strong))
        for hit, strong in paired:
            # A high-scoring tile alone is never enough. Require an independent
            # detection of the neighbouring panel and both scale checks.
            if not strong or any(
                plate_edges.neighbours(hit["box"], other["box"])
                for other, _ in paired
                if other is not hit
            ):
                self._flag_grille(hit)

    def _flag_grille(self, hit):
        self._note_pattern(hit["box"])
        self.pattern_hits.append(hit)
        self.remove(hit)


class Detector:
    def __init__(self, directory: Path, *, face_score=0.65, plate_score=0.5, detail=False):
        if not (0 < face_score < 1 and 0 < plate_score < 1):
            raise ValueError("两个置信阈值都须在 0 与 1 之间。")
        self.settings = {
            **prepare(directory),
            "face_score": face_score,
            "plate_score": plate_score,
            "detail": detail,
            "opencv": cv2.__version__,
            "target": "cpu",
            "decoder": "lpd-corners-v5",
            "tiling": "adaptive-v4" if detail else None,
            "face_focus": {
                "version": 2,
                "proposal_score": faces.PROPOSAL_SCORE,
                "small_proposal_score": faces.SMALL_PROPOSAL_SCORE,
                "tight_retry_score": faces.TIGHT_RETRY_SCORE,
                "input_size": faces.INPUT_SIZE,
                "crop_side": faces.CROP_SIDE,
                "tight_side": faces.TIGHT_SIDE,
                "wide_side": faces.WIDE_SIDE,
                "max_windows": faces.MAX_WINDOWS,
                "max_still_context": 1,
                "max_still_margin_px": faces.STILL_EXTRA,
                "max_regions": faces.MAX_REGIONS,
                "mask_margin": "one-third-min-6",
            },
            "plate_focus": {
                "version": 2,
                "proposal_score": PROPOSAL_SCORE,
                "small_proposal_score": SMALL_PROPOSAL_SCORE,
                "max_crops": MAX_CROPS,
                "max_panel_crops": MAX_VIEWS,
            },
            "plate_margin": "color-continuity-v1",
            "plate_edge": {
                "version": 1,
                "check_below": plate_edges.CHECK_BELOW,
                "spill_below": plate_edges.SPILL_BELOW,
                "min_overlap": plate_edges.MIN_OVERLAP,
                "local_size": [plate_edges.LOCAL_WIDTH, plate_edges.LOCAL_HEIGHT],
            },
            "plate_still_grilles": "twin-v1",
            "plate_directional_retry": not detail,
        }
        cv2.setNumThreads(2)
        cv2.ocl.setUseOpenCL(False)
        cpu, backend = cv2.dnn.DNN_TARGET_CPU, cv2.dnn.DNN_BACKEND_OPENCV

        def face_model(threshold):
            return cv2.FaceDetectorYN.create(
                str(directory / CATALOG["face"].name),
                "",
                (320, 320),
                threshold,
                0.3,
                5000,
                backend,
                cpu,
            )

        try:
            # OpenCV rebuilds its working buffers when the input shape changes.
            # Keep a bounded number of independent contexts across video frames.
            self.face = face_model(min(faces.SMALL_PROPOSAL_SCORE, face_score))
            self.face_detail = face_model(min(faces.PROPOSAL_SCORE, face_score)) if detail else None
            self.face_local = face_model(face_score)
            self.plate = cv2.dnn.readNetFromONNX(str(directory / CATALOG["plate"].name))
            self.plate.setPreferableBackend(backend)
            self.plate.setPreferableTarget(cpu)
        except cv2.error:
            raise ValueError("无法在当前 OpenCV 环境加载两类模型。") from None

    def _window(self, crop, *, tile=False, repeated=False, worker=None):
        h, w = crop.shape[:2]
        face_crop, plate_crop = _enhance(crop) if tile else (crop, crop)
        ratio = min(1.6, 1280 / max(h, w)) if tile else min(1.0, faces.FULL_MAX_EDGE / max(h, w))
        fw, fh = max(1, round(w * ratio)), max(1, round(h * ratio))
        face_input = face_crop if (fw, fh) == (w, h) else cv2.resize(face_crop, (fw, fh))
        model = self.face_detail if tile else self.face
        args = (model, face_input, w, h)
        plates = self._plate_window(crop, plate_crop, face_input, tile=tile, repeated=repeated)
        if worker is None:
            rows = faces.predictions(*args)
        else:
            # Only independent networks for this view may run concurrently.
            # Join before the next view, including on a decoding error.
            pending = worker.submit(faces.predictions, *args)
            try:
                plates = list(plates)
            finally:
                rows = pending.result()
        for row in rows:
            yield ("face" if row[-1] >= self.settings["face_score"] else "face_proposal"), row
        yield from plates

    def _plate_window(self, crop, plate_crop, face_input, *, tile, repeated):
        h, w = crop.shape[:2]
        fh, fw = face_input.shape[:2]
        # Unlike the face model, the plate network always resizes to 320x240.
        # Contrast normalization may have left a full-size view byte-identical.
        if repeated and np.array_equal(plate_crop, crop):
            return
        threshold = self.settings["plate_score"]
        seen = False
        floor = PROPOSAL_SCORE if tile else SMALL_PROPOSAL_SCORE
        for kind, values in self._plates(plate_crop, min(floor, threshold)):
            if values[-1] >= threshold:
                seen |= kind == "plate"
                yield kind, values
            elif kind == "plate" and (
                values[-1] >= PROPOSAL_SCORE
                or (values[3] - values[1]) * INPUT_SIZE[1] <= h * FINE_STRIDE
            ):
                yield "proposal", values
        if seen or self.settings["detail"]:
            return
        # The standard path has a bounded original view (long edge <= 960)
        # already available. Avoid a second face pass and never modify source pixels.
        _, sharp = _enhance(face_input, directional_only=True)
        if not np.array_equal(sharp, face_input):
            for kind, (x, y, r, b, score) in self._plates(sharp, threshold):
                yield (
                    ("directional" if kind == "plate" else kind),
                    (x * w / fw, y * h / fh, r * w / fw, b * h / fh, score),
                )

    def _plates(self, crop, threshold):
        h, w = crop.shape[:2]
        self.plate.setInput(cv2.dnn.blobFromImage(crop, size=INPUT_SIZE))
        predictions = self.plate.forward(["loc", "conf", "iou"])
        yield from _plate_boxes(predictions, w, h, threshold)

    def _panel_views(self, frame, confirmed, output):
        threshold = self.settings["plate_score"]
        for view in views(frame, confirmed):
            output.panel_windows += 1
            best = None
            for kind, (lft, top, r, b, score) in self._plates(view.image(frame), threshold):
                if kind == "oversized":
                    output.oversized += 1
                    continue
                if score < threshold or (best and score <= best[0]):
                    continue
                box = view.restore((lft, top, r, b))
                if box is None or any(iou(box, other) > 0.30 for other in confirmed):
                    continue
                best = score, box
            if best and not output.ambiguous(frame, view.panel):
                score, box = best
                confirmed.append(box)
                output.append(
                    {
                        "kind": "plate",
                        "origin": "model",
                        "pass": view.method,
                        "box": box,
                        "score": round(score, 6),
                        "window": view.window,
                        "panel": view.panel,
                        **({"gap_columns": view.gap} if view.gap else {}),
                    }
                )

    def _focus(self, frame, proposals, output):
        h, w = frame.shape[:2]
        confirmed = [d["box"] for d in output if d["kind"] == "plate"]
        self._panel_views(frame, confirmed, output)
        if not proposals:
            return
        windows = focus_windows(w, h, proposals, confirmed)
        for method, region, seeds, view in focus_views(
            frame,
            windows,
            confirmed,
            detail=self.settings["detail"],
            budget=MAX_CROPS - output.panel_windows,
        ):
            x, y, right, bottom = region
            output.focus_windows += 1
            options = []
            for kind, (lft, top, r, b, score) in self._plates(view, self.settings["plate_score"]):
                if kind == "oversized":
                    output.oversized += 1
                    continue
                # Reject censored proposals instead of clipping them to a crop border.
                if score < self.settings["plate_score"] or not (
                    0 <= lft < r <= right - x and 0 <= top < b <= bottom - y
                ):
                    continue
                box = [x + math.floor(lft), y + math.floor(top), x + math.ceil(r), y + math.ceil(b)]
                for seed, seed_score in seeds:
                    if iou(seed, box) >= 0.30:
                        options.append((score, box, seed_score))
                        break
            for score, box, seed_score in sorted(options, key=lambda op: -op[0]):
                if any(iou(box, other) > 0.30 for other in confirmed):
                    continue
                if output.ambiguous(frame, box):
                    continue
                confirmed.append(box)
                output.append(
                    {
                        "kind": "plate",
                        "origin": "model",
                        "pass": method,
                        "box": box,
                        "score": round(score, 6),
                        "window": region,
                        "proposal_score": round(seed_score, 6),
                    }
                )

    def _face_focus(self, frame, proposals, output, *, still):
        if not proposals:
            return
        h, w = frame.shape[:2]
        confirmed = [hit["box"] for hit in output if hit["kind"] == "face"]
        threshold = self.settings["face_score"]
        for region, seed, score, context in faces.windows(w, h, proposals, confirmed, still=still):
            x, y, r, b = region
            output.face_windows += 1
            crop = frame[y:b, x:r]
            if context:
                size = (faces.CROP_SIDE, faces.CROP_SIDE)
                crop = cv2.resize(crop, size, interpolation=cv2.INTER_AREA)
            view, _ = _enhance(crop)
            image = cv2.resize(view, (faces.INPUT_SIZE, faces.INPUT_SIZE))
            rows = faces.predictions(self.face_local, image, r - x, b - y)
            for row in sorted(rows, key=lambda item: -item[-1]):
                if row[-1] < threshold:
                    break
                box = faces.restore(region, seed, row, confirmed)
                if box is None:
                    continue
                confirmed.append(box)
                output.append(
                    {
                        "kind": "face",
                        "origin": "model",
                        "pass": "face_focus",
                        **({"context": True} if context else {}),
                        "box": box,
                        "score": round(row[-1], 6),
                        "window": region,
                        "proposal_score": round(score, 6),
                    }
                )
                break

    def detect(self, frame, *, worker=None, still=True, masked=False):
        check_edges = still and not masked
        h, w = frame.shape[:2]
        if min(w, h) < 32:
            raise ValueError("图片或视频帧过小，无法可靠运行检测器。")
        candidates = {"face": [], "plate": []}
        output = Detections()
        weak_plates, weak_faces = [], []
        full_scale = max(1, max(w, h) / faces.FULL_MAX_EDGE)
        windows = [(0, 0, w, h)]
        if self.settings["detail"]:
            windows.extend(_supplements(w, h))
        try:
            for index, (x, y, right, bottom) in enumerate(windows):
                proposals = self._window(
                    frame[y:bottom, x:right],
                    tile=index > 0,
                    repeated=index > 0 and (right - x, bottom - y) == (w, h),
                    worker=worker,
                )
                for kind, (x0, y0, x1, y1, score) in proposals:
                    source = "full" if index == 0 else "detail"
                    if kind == "directional":
                        kind, source = "plate", "directional"
                    if kind in ("proposal", "face_proposal"):
                        hint = [x + float(x0), y + float(y0), x + float(x1), y + float(y1)]
                        if kind == "proposal":
                            weak_plates.append((hint, score))
                        else:
                            # Undo full-frame downsampling, never enlarge the
                            # local crop just because its tile is in a large photo.
                            weak_faces.append((hint, score, full_scale if index == 0 else 1))
                        continue
                    # Some LPD proposals span several times the entire input after
                    # decoding. Clipping first would turn them into full-frame masks.
                    if kind == "oversized" or (
                        kind == "plate" and (x1 - x0) * (y1 - y0) > (right - x) * (bottom - y)
                    ):
                        output.oversized += 1
                        continue
                    left, top = max(x, x + math.floor(x0)), max(y, y + math.floor(y0))
                    r, b = min(right, x + math.ceil(x1)), min(bottom, y + math.ceil(y1))
                    if r > left and b > top:
                        # Preserve actual clipping before rounding. A tile boundary
                        # or a real plate just touching the border is not evidence.
                        edge = (
                            check_edges
                            and kind == "plate"
                            and (right - x, bottom - y) == (w, h)
                            and 0 <= y0 < y1 <= h
                            and plate_edges.edge_candidate(source, w, x0, x1, score)
                        )
                        candidates[kind].append(([left, top, r, b], score, source, edge))
            disputed = []
            for kind, rows in candidates.items():
                if not rows:
                    continue
                # OpenCV NMS uses x,y,width,height, not the first two corners.
                sizes = [[x, y, r - x, b - y] for (x, y, r, b), _, _, _ in rows]
                # A truncated crop must not displace a full-frame detection.
                # Only NMS ordering changes. Record the unmodified model score.
                priority = [s + int(source == "full") for _, s, source, _ in rows]
                for i in cv2.dnn.NMSBoxes(sizes, priority, 0.0, 0.3):
                    box, score, source, edge = rows[int(i)]
                    hit = {
                        "kind": kind,
                        "box": box,
                        "score": round(score, 6),
                        "origin": "model",
                        "pass": source,
                    }
                    # The full view has NMS priority even over a strong, valid
                    # alternate. Do not throw that supporting vote away.
                    if (
                        edge
                        and plate_edges.needs_check(frame, box, score, output)
                        and not any(
                            not clipped and iou(box, other) >= plate_edges.MIN_OVERLAP
                            for other, _, _, clipped in rows
                        )
                    ):
                        disputed.append(hit)
                    output.append(hit)
            self._face_focus(frame, weak_faces, output, still=still)
            self._focus(frame, weak_plates, output)
            if check_edges:
                plate_edges.review(
                    frame, output, disputed, weak_plates, self.settings, self._plates, _enhance
                )
                plate_edges.confirm_mono(
                    frame, output, weak_plates, self._plates, self.settings["plate_score"]
                )
                output.review_grilles(frame)
            return output
        except cv2.error:
            raise ValueError("影像推理中断，不能将失败帧当作无目标帧。") from None
