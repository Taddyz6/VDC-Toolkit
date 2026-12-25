"""Generate a fixed local image-only control. Never read predictions or run a model."""

import argparse
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from vdc.audit import document, rows
from vdc.files import file_digest
from vdc.media.demo import FIXTURES


def samples(plate):
    rng = np.random.default_rng(66391)
    for group in ("small", "dim", "side", "middle", "empty"):
        for i in range(8):
            frame = np.full((456, 760, 3), (114, 108, 105), np.uint8)
            frame[:170] = (211, 183, 151)
            for left in range(6, 750, 76):
                top = int(rng.integers(55, 132))
                frame[top:170, left : left + 48] = (140, 128, 119)
            # A broad colored panel and a pair of lane markings are distractors.
            cv2.rectangle(frame, (240, 41), (330, 72), (173, 98, 46), -1)
            for x in (0, 759):
                cv2.line(frame, (365, 173), (x, 455), (172, 168, 166), 4)
            objects = []
            if group != "empty":
                h = (8 + i) if group == "small" else (16 + 2 * i)
                w = round(h * 4.5)
                x = (7 + 81 * i) if i % 2 == 0 else (753 - w - 64 * (i - 1))
                y = 211 + 21 * i
                patch = cv2.resize(plate, (w, h), interpolation=cv2.INTER_AREA)
                frame[y : y + h, x : x + w] = patch
                if group in ("side", "middle"):
                    start = x + (w * 2 // 5 if group == "middle" else (3 * w // 4 if i % 2 else 0))
                    bottom = y + h if group == "middle" else y + h * 3 // 4
                    frame[y - 6 : bottom, start : start + w // 4] = (119, 113, 100)
                if group == "dim":
                    frame = cv2.convertScaleAbs(frame, alpha=0.23 + 0.03 * i, beta=14)
                    frame = cv2.GaussianBlur(frame, (5, 3), 1.3)
                objects.append({"kind": "plate", "track_id": group, "box": [x, y, x + w, y + h]})
            noise = rng.integers(-6, 7, (456, 760, 1), dtype=np.int16)
            yield (
                ".jpg" if i % 2 else ".png",
                np.clip(frame + noise, 0, 255).astype(np.uint8),
                objects,
            )


def challenges(plate):
    """Supplemental controls defined separately from the original failure cases."""
    rng = np.random.default_rng(1037)
    for group in ("tilt", "mono", "middle", "empty"):
        for i in range(8):
            frame = np.full((432, 720, 3), (112, 106, 99), np.uint8)
            frame[:154] = (207, 171, 156)
            for base in (65, 660):
                cv2.line(frame, (342, 154), (base, 431), (203, 192, 187), 6)
            x, y = int(rng.integers(20, 548)), int(rng.integers(195, 366))
            h = 12 + i * 3
            w = round(4.2 * h)
            marks = []
            if group == "empty":
                # Two text-like colored panels, but no number plate.
                for l in (x, x + 3 * h):
                    frame[y : y + h, l : l + 2 * h] = (160, 84, 27)
                    for dx in range(3, 2 * h - 2, 6):
                        frame[y + 3 : y + h - 3, l + dx : l + dx + 2] = 218
            else:
                sign = cv2.resize(plate, (w, h), interpolation=cv2.INTER_AREA)
                if group == "mono":
                    sign = cv2.cvtColor(cv2.cvtColor(sign, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
                if group == "tilt":
                    # Shear in opposite directions. Mark the enclosing rectangle.
                    shift = round(w * (0.05 + i * 0.012))
                    offset = np.rint(np.linspace(0, shift, w)).astype(int)
                    if i % 2:
                        offset = offset[::-1]
                    frame[y + np.arange(h)[:, None] + offset, x + np.arange(w)] = sign
                    h += shift
                else:
                    frame[y : y + h, x : x + w] = sign
                if group == "middle":
                    left = x + round(w * (0.28 + 0.03 * i))
                    width = round(w * (0.13 + 0.05 * (i % 4)))
                    frame[y - 9 : y + h + 7, left : left + width] = (86, 83, 77)
                marks.append({"kind": "plate", "track_id": group, "box": [x, y, x + w, y + h]})
            noise = rng.integers(-10, 11, (432, 720, 1), dtype=np.int16)
            yield (
                ".png" if i % 2 else ".jpg",
                np.clip(frame + noise, 0, 255).astype(np.uint8),
                marks,
            )


def generate(directory, fixtures, *, challenge=False, jpeg_quality=None):
    if jpeg_quality is not None and not 1 <= jpeg_quality <= 95:
        raise ValueError("JPEG 质量须在 1 至 95 之间。")
    source = fixtures / "cplate.png"
    if file_digest(source) != FIXTURES[source.name]:
        raise ValueError("车牌测试素材摘要不一致。")
    with Image.open(source) as im:
        plate = np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
    inputs_and_labels = challenges(plate) if challenge else samples(plate)
    write_batch(directory, inputs_and_labels, jpeg_quality=jpeg_quality)


def write_batch(directory, inputs_and_labels, *, jpeg_quality=None):
    """Keep pixel encoding identical across all still-image plate controls."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    inputs, truth = [], []
    for n, (ext, frame, labels) in enumerate(inputs_and_labels):
        asset = f"P{n:02d}"
        # Encode once from the same source pixels. Geometry and the RNG are unchanged.
        if jpeg_quality is not None:
            ext = ".jpg"
        path = directory / (asset + ext)
        options = {"quality": jpeg_quality or 82} if ext == ".jpg" else {}
        Image.fromarray(frame[:, :, ::-1]).save(path, **options)
        inputs.append({"asset_id": asset, "path": path.name, "type": "image"})
        truth.append(
            {"asset_id": asset, "source_sha256": file_digest(path), "frame": 0, "objects": labels}
        )
    rows(directory, "truth", truth)
    document(
        directory,
        "job",
        {
            "job_id": "plate-stills",
            "purpose": "lane_change_review",
            "recipient": "internal-test",
            "processing_authorized": True,
            "authorization_ref": "public-fixtures-only",
            "source_batch": "synthetic",
            "scene": "product_test",
            "item": "test_picture",
            "jurisdictions": ["CN"],
            "assessment_mode": "internal_review",
            "retain": ["front_image"],
            "inputs": inputs,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="用已核对的号牌示意图生成合成图片及标注")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--challenge", action="store_true", help="生成另设的倾斜、灰度和相似背景组")
    parser.add_argument(
        "--jpeg-quality", type=int, help="全部直接写为指定质量的 JPEG，范围 1 至 95"
    )
    args = parser.parse_args()
    generate(
        args.directory, args.fixtures, challenge=args.challenge, jpeg_quality=args.jpeg_quality
    )
