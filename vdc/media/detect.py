"""Native OpenCV CPU inference. Coordinates are half-open original-image pixels."""

import math
from pathlib import Path

import cv2
import numpy as np

from .models import CATALOG, prepare

_PLATE_SIZE = (320, 240)
_DIAGONAL = np.diag(cv2.getGaussianKernel(9, 2, cv2.CV_32F).ravel())


def _anchors():
    # LPD-YuNet heads in model output order. References in docs/media-notices.md.
    levels = ((10, 16, 24), (32, 48), (64, 96), (128, 192, 256))
    anchors = []
    for stride, scales in zip((8, 16, 32, 64), levels, strict=True):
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


def _enhance(crop):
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
        normalized = cv2.normalize(crop, None, 0, 255, cv2.NORM_MINMAX)
        return normalized, normalized
    return cv2.addWeighted(crop, 4.5, smooth, -3.5, 0), cv2.addWeighted(crop, 6, smooth, -5, 0)


class Detections(list):
    oversized = 0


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
        }
        cv2.setNumThreads(2)
        cv2.ocl.setUseOpenCL(False)
        cpu, backend = cv2.dnn.DNN_TARGET_CPU, cv2.dnn.DNN_BACKEND_OPENCV
        try:
            self.face = cv2.FaceDetectorYN.create(
                str(directory / CATALOG["face"].name),
                "",
                (320, 320),
                face_score,
                0.3,
                5000,
                backend,
                cpu,
            )
            self.plate = cv2.dnn.readNetFromONNX(str(directory / CATALOG["plate"].name))
            self.plate.setPreferableBackend(backend)
            self.plate.setPreferableTarget(cpu)
        except cv2.error:
            raise ValueError("无法在当前 OpenCV 环境加载两类模型。") from None

    def _window(self, crop, *, tile=False):
        h, w = crop.shape[:2]
        face_crop, plate_crop = _enhance(crop) if tile else (crop, crop)
        ratio = min(1.6, 1280 / max(h, w)) if tile else min(1.0, 960 / max(h, w))
        fw, fh = max(1, round(w * ratio)), max(1, round(h * ratio))
        face_input = face_crop if (fw, fh) == (w, h) else cv2.resize(face_crop, (fw, fh))
        self.face.setInputSize((fw, fh))
        _, faces = self.face.detect(face_input)
        if faces is not None:
            if not np.isfinite(faces).all() or faces.shape[1] != 15:
                raise ValueError("人脸模型输出异常。")
            for row in faces:
                x, y, bw, bh = map(float, row[:4])
                yield (
                    "face",
                    (x * w / fw, y * h / fh, (x + bw) * w / fw, (y + bh) * h / fh, float(row[-1])),
                )
        self.plate.setInput(cv2.dnn.blobFromImage(plate_crop, size=_PLATE_SIZE))
        predictions = self.plate.forward(["loc", "conf", "iou"])
        yield from _plate_boxes(predictions, w, h, self.settings["plate_score"])

    def detect(self, frame):
        h, w = frame.shape[:2]
        if min(w, h) < 32:
            raise ValueError("图片或视频帧过小，无法可靠运行检测器。")
        candidates = {"face": [], "plate": []}
        output = Detections()
        windows = [(0, 0, w, h)]
        if self.settings["detail"]:
            windows.extend(_supplements(w, h))
        try:
            for index, (x, y, right, bottom) in enumerate(windows):
                proposals = self._window(frame[y:bottom, x:right], tile=index > 0)
                for kind, (x0, y0, x1, y1, score) in proposals:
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
                        candidates[kind].append(([left, top, r, b], score, index == 0))
            for kind, rows in candidates.items():
                if not rows:
                    continue
                # OpenCV NMS uses x,y,width,height, not the first two corners.
                sizes = [[x, y, r - x, b - y] for (x, y, r, b), _, _ in rows]
                # A truncated crop must not displace a full-frame detection.
                # Only NMS ordering changes. Record the unmodified model score.
                priority = [s + int(whole) for _, s, whole in rows]
                for i in cv2.dnn.NMSBoxes(sizes, priority, 0.0, 0.3):
                    box, score, whole = rows[int(i)]
                    output.append(
                        {
                            "kind": kind,
                            "box": box,
                            "score": round(score, 6),
                            "origin": "model",
                            "pass": "full" if whole else "detail",
                        }
                    )
            return output
        except cv2.error:
            raise ValueError("影像推理中断，不能将失败帧当作无目标帧。") from None
