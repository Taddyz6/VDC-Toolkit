"""Paired backgrounds, edge close-ups and controls with known visible targets."""

import argparse
from fractions import Fraction
from io import BytesIO
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image

from vdc.files import file_digest
from vdc.media.demo import FIXTURES
from vdc.media.fixtures import SUITES
from vdc.media.pipeline import _image
from vdc.media.video import VideoInfo, open_video, write_video

from . import face_samples, plate_stills


def backgrounds(plate, portrait):
    _, road, road_labels = next(islice(plate_stills.samples(plate), 38, 39))
    city, city_labels = next(islice(face_samples.samples(portrait), 44, 45))
    if road_labels or city_labels:
        raise ValueError("两张背景须均为空场景。")
    return {"P38": road, "F44": city}


def _place(frame, patch, x, y, track):
    """Clip the label to visible source pixels, before encoding or detection."""
    h, w = patch.shape[:2]
    left, right = max(0, x), min(frame.shape[1], x + w)
    frame[y : y + h, left:right] = patch[:, left - x : right - x]
    return {"kind": "plate", "box": [left, y, right, y + h], "track_id": track}


def closeups(plate, image):
    height, width = image.shape[:2]
    size = round(width * 1.05), round(width * 0.23)
    for right in (False, True):
        for mode in ("color", "grey", "dim", "blur"):
            frame = image.copy()
            patch = cv2.resize(plate, size, interpolation=cv2.INTER_AREA)
            if mode == "grey":
                gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
                patch = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
            if mode == "dim":
                patch = cv2.convertScaleAbs(patch, alpha=0.17, beta=48)
            if mode == "blur":
                patch = cv2.blur(patch, (27, 7))
            visible = round(width * 0.95)
            x = width - visible if right else visible - size[0]
            label = _place(frame, patch, x, (height - size[1]) // 2, "close")
            yield ".png", frame, [label]


def hard_positives(plate, scenes):
    """Fixed failures from a wider exploratory sweep. Include the mask margins."""
    for name, shift, x, y, size in (
        ("F44", -3, -5, 103, (659, 156)),
        ("P38", 1, 115, 90, (793, 144)),
    ):
        frame = np.roll(scenes[name], shift, axis=1)
        patch = cv2.resize(plate, size, interpolation=cv2.INTER_AREA)
        if x < 0:
            patch[:, int(0.41 * size[0]) : int(0.60 * size[0])] = 100
        else:
            patch = cv2.convertScaleAbs(patch, alpha=0.08, beta=100)
        patch = cv2.GaussianBlur(patch, (25, 25), 8)
        yield ".png", frame, [_place(frame, patch, x, y, "partial")]
    for shift, x, y, w, h, scale, blur in (
        (-3, 648, 247, 66, 15, None, True),
        (1, 150, 113, 40, 9, 0.35, False),
        (-2, 436, 273, 40, 9, 0.20, False),
        (1, 428, 92, 62, 14, 0.20, False),
        (-3, 101, 213, 44, 10, 0.20, True),
    ):
        frame = np.roll(scenes["P38"], shift, axis=1)
        patch = cv2.resize(plate, (w, h), interpolation=cv2.INTER_AREA)
        if scale is None:
            patch = cv2.cvtColor(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        else:
            patch = cv2.convertScaleAbs(patch, alpha=scale, beta=65)
        if blur:
            patch = cv2.blur(patch, (3, 3))
        yield ".png", frame, [_place(frame, patch, x, y, "tiny")]


def samples(plate, portrait):
    scenes = backgrounds(plate, portrait)
    for image in scenes.values():
        for shift in (-11, -4, -3, -2, -1, 1, 2, 3, 4, 11):
            yield ".png", np.roll(image, shift, axis=1), []
        for gain in (0.96, 1.04):
            yield ".png", cv2.convertScaleAbs(image, alpha=gain, beta=1), []
    for image in scenes.values():
        yield from closeups(plate, image)
    for image in scenes.values():
        for i in range(4):
            frame = image.copy()
            x, y = 74 + 92 * i, 96
            frame[y : y + 80, x : x + 80] = cv2.resize(
                portrait, (80, 80), interpolation=cv2.INTER_AREA
            )
            face = {
                "kind": "face",
                "box": [x + 20, y + 16, x + 60, y + 62],
                "track_id": "mixed-face",
            }
            patch = cv2.resize(plate, (96, 22), interpolation=cv2.INTER_AREA)
            sign = _place(frame, patch, 8 if i % 2 else frame.shape[1] - 104, 245, "mixed-plate")
            yield ".jpg" if i % 2 else ".png", frame, [face, sign]
    yield from hard_positives(plate, scenes)


def _negatives(plate, portrait):
    """The 28 empty stills from the three original batches, including their JPEG losses."""
    photos = (
        (".jpg" if i % 2 else ".png", frame, labels)
        for i, (frame, labels) in enumerate(face_samples.samples(portrait))
    )
    for group, quality in (
        (photos, 72),
        (plate_stills.samples(plate), 82),
        (plate_stills.challenges(plate), 82),
    ):
        for ext, frame, labels in group:
            if labels:
                continue
            if ext == ".jpg":
                with BytesIO() as encoded:
                    Image.fromarray(frame[:, :, ::-1]).save(encoded, "JPEG", quality=quality)
                    with Image.open(encoded) as original:
                        frame = np.asarray(original.convert("RGB"))[:, :, ::-1].copy()
            yield frame


def variations(plate, portrait):
    """Deterministic perturbations, not independent real-world scenes."""
    for j, frame in enumerate(_negatives(plate, portrait)):
        h, w = frame.shape[:2]
        for i in range(16):
            rng = np.random.default_rng(63001 + j * 16 + i)
            shift = int(rng.integers(-18, 19)), int(rng.integers(-21, 22))
            pic = np.roll(frame, shift, axis=(0, 1))
            if i % 5 == 3:
                pic = cv2.flip(pic, 1)
            if i % 4 == 2:
                pic = cv2.GaussianBlur(pic, (5, 5), float(rng.uniform(0.5, 1.5)))
            x, y = int(rng.integers(w * 0.1, w * 0.7)), int(rng.integers(h * 0.16, h * 0.75))
            if i % 4 == 3:
                cv2.rectangle(pic, (x, y), (x + 85, y + 36), (147, 106, 34), -1)
                for k in range(5):
                    cv2.circle(pic, (x + 9 + 15 * k, y + 17), 3, (185, 226, 207), -1)
            if i % 5 == 4:
                pic = cv2.resize(pic, (512, 320), interpolation=cv2.INTER_AREA)
            pic = cv2.convertScaleAbs(
                pic, alpha=float(rng.uniform(0.48, 1.13)), beta=int(rng.integers(3, 21))
            )
            if i % 4 == 1:
                params = [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(45, 90))]
                pic = cv2.imdecode(cv2.imencode(".jpg", pic, params)[1], cv2.IMREAD_COLOR)
            yield ".png", pic, []


def paired(plate, portrait):
    """Four mixed positives per source, defined without reading model output."""
    for i, (_, frame, _) in enumerate(variations(plate, portrait)):
        if i % 16 not in (2, 7, 9, 12):
            continue
        rng = np.random.default_rng(91317 + i)
        h, w = frame.shape[:2]
        size = int(rng.integers(28, 44))
        x, y = int(rng.integers(15, w - size * 2 - 12)), int(rng.integers(12, h // 3))
        side = 2 * size
        frame[y : y + side, x : x + side] = cv2.resize(
            portrait, (side, side), interpolation=cv2.INTER_AREA
        )
        left = x + size // 2
        face = {
            "kind": "face",
            "track_id": "paired-face",
            "box": [left, y + round(0.4 * size), left + size, y + round(1.55 * size)],
        }
        height = int(rng.integers(15, 30))
        width = round(4.5 * height)
        x = int(rng.integers(8, w - width - 8))
        y = int(rng.integers(2 * h // 3, h - height - 8))
        patch = cv2.resize(plate, (width, height), interpolation=cv2.INTER_AREA)
        if i % 16 == 7:
            patch = cv2.cvtColor(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        if i % 16 == 12:
            patch = cv2.convertScaleAbs(patch, alpha=0.35, beta=30)
        sign = _place(frame, patch, x, y, "paired-plate")
        yield ".jpg" if i % 16 == 9 else ".png", frame, [face, sign]


def resized(plate, portrait):
    """Exercise source/tile boundaries. Enlarging a sample creates no new detail."""
    photos = ((".png", frame, labels) for frame, labels in face_samples.samples(portrait))
    for group, selected in (
        (plate_stills.samples(plate), {2, 38}),
        (photos, {2, 44}),
        (variations(plate, portrait), {67, 194, 253, 256, 294, 434}),
        (samples(plate, portrait), {48, 49, 50}),
        (paired(plate, portrait), {77, 88}),
    ):
        for i, (_, frame, labels) in enumerate(group):
            if i not in selected:
                continue
            h, w = frame.shape[:2]
            for width, height in ((1280, 720), (1920, 1080)):
                result = []
                for obj in labels:
                    x, y, r, b = obj["box"]
                    region = [
                        x * width // w,
                        y * height // h,
                        (r * width + w - 1) // w,
                        (b * height + h - 1) // h,
                    ]
                    result.append({**obj, "box": region})
                yield (
                    ".png",
                    cv2.resize(frame, (width, height), interpolation=cv2.INTER_CUBIC),
                    result,
                )


def snapshots(plate, portrait):
    """Use the same decoded pixels without video block alignment or neighbouring frames."""
    with TemporaryDirectory() as directory:
        for suite in ("baseline", "stress", "variation", "plates", "faces"):
            path = Path(directory) / (suite + ".mp4")
            labels = []
            if suite == "faces":
                width, height, fps = 640, 360, 12
                frames = _face_frames(portrait, labels)
            else:
                _, width, height, fps, generator = SUITES[suite]
                frames = generator(portrait, plate, labels)
            write_video(path, VideoInfo(width, height, Fraction(fps), 1), frames)
            with open_video(path) as (_, decoded):
                for frame, objects in zip(decoded, labels, strict=True):
                    yield ".png", frame, objects


def _face_frames(portrait, labels):
    for frame, objects in face_samples.samples(portrait):
        labels.append(objects)
        yield frame


def generate(directory, fixtures, group=samples):
    for name, digest in FIXTURES.items():
        if file_digest(fixtures / name) != digest:
            raise ValueError("影像测试素材摘要不一致。")
    plate = _image(fixtures / "cplate.png", output=False)
    portrait = _image(fixtures / "astro.png", output=False)[25:225, 125:325]
    plate_stills.write_batch(directory, group(plate, portrait))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成静态车牌贴边大框对照组和标注")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    groups = parser.add_mutually_exclusive_group()
    groups.add_argument(
        "--negative",
        dest="group",
        action="store_const",
        const=variations,
        help="生成原有空场景的 448 张扰动图",
    )
    groups.add_argument(
        "--paired",
        dest="group",
        action="store_const",
        const=paired,
        help="在同类扰动背景上生成人脸和车牌同框的 112 张图片",
    )
    groups.add_argument(
        "--resized",
        dest="group",
        action="store_const",
        const=resized,
        help="将 15 个合成样本分别放大到 720p 和 1080p，同时换算标注",
    )
    groups.add_argument(
        "--snapshots",
        dest="group",
        action="store_const",
        const=snapshots,
        help="把五组模拟视频解码成 544 张独立图片，不使用跨帧信息",
    )
    args = parser.parse_args()
    generate(args.directory, args.fixtures, args.group or samples)
