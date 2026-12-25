"""Additional synthetic face control, with geometry fixed before encoding or detection."""

import argparse
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from vdc.audit import document, rows
from vdc.files import file_digest
from vdc.media.demo import FIXTURES
from vdc.media.video import VideoInfo, write_video


def samples(portrait):
    rng = np.random.default_rng(71337)
    base = np.full((360, 640, 3), (109, 108, 113), np.uint8)
    base[:150] = (202, 178, 131)
    for x in range(0, 640, 53):
        cv2.rectangle(base, (x, int(rng.integers(32, 129))), (x + 40, 153), (125, 122, 114), -1)
    for x in (35, 605):
        cv2.line(base, (320, 156), (x, 360), (203, 205, 210), 5)
    for group in ("motion", "shade", "pair", "empty"):
        for i in range(12):
            frame = np.roll(base, 3 * i, axis=1)
            # Paired circular lights and vertical bars are present in the negative frames too.
            for x in (68, 88):
                cv2.circle(frame, (x, 49), 7, (52, 92, 219), -1)
            frame[198:249, 234:311:9] = (147, 174, 146)
            objects = []
            for j in range({"motion": 1, "shade": 1, "pair": 2, "empty": 0}[group]):
                if group == "motion":
                    size, x, y = 15 + 3 * (i // 3), 565 - 43 * i, 122 + i
                elif group == "shade":
                    size, x, y = 25, 2 + 37 * i, 192 - 4 * i
                elif j == 0:
                    size, x, y = 41, 117 + 23 * i, 75
                else:
                    size, x, y = 17, 590 - 26 * i, 187 - i
                side = size * 2
                subject = cv2.resize(portrait, (side, side), interpolation=cv2.INTER_AREA)
                if group == "motion" or j:
                    subject = cv2.flip(subject, 1)
                frame[y : y + side, x : x + side] = subject
                lft = x + size // 2
                top, bottom = y + round(0.4 * size), y + round(1.55 * size)
                objects.append(
                    {
                        "kind": "face",
                        "track_id": f"{group}-{j}",
                        "box": [lft, top, lft + size, bottom],
                    }
                )
                if group == "shade" and 5 <= i <= 7:
                    frame[top:bottom, x + size - 3 : x + size + 3] = (102, 114, 118)
            if group == "motion":
                frame = cv2.blur(frame, (7 + 2 * (i % 3), 1))
            if group == "shade":
                frame = cv2.convertScaleAbs(frame, alpha=0.22 + 0.035 * i, beta=9)
            if group == "pair":
                frame = cv2.GaussianBlur(frame, (5, 5), 1.1)
            noise = rng.normal(0, 2, frame.shape[:2]).astype(np.int16)
            yield (
                np.clip(frame.astype(np.int16) + noise[:, :, None], 0, 255).astype(np.uint8),
                objects,
            )


def generate(directory, fixtures, *, images=False):
    path = fixtures / "astro.png"
    if file_digest(path) != FIXTURES[path.name]:
        raise ValueError("人脸测试素材摘要不一致。")
    with Image.open(path) as original:
        portrait = np.asarray(original.convert("RGB"))[25:225, 125:325, ::-1].copy()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    inputs, truth = [], []
    if images:
        for n, (frame, objects) in enumerate(samples(portrait)):
            key = f"F{n:02d}"
            path = directory / (key + (".jpg" if n % 2 else ".png"))
            options = {"quality": 72} if n % 2 else {}
            Image.fromarray(frame[:, :, ::-1]).save(path, **options)
            inputs.append({"asset_id": key, "type": "image", "path": path.name})
            truth.append(
                {
                    "asset_id": key,
                    "frame": 0,
                    "objects": objects,
                    "source_sha256": file_digest(path),
                }
            )
    else:
        path = directory / "sample.mp4"

        def frames():
            for n, (frame, objects) in enumerate(samples(portrait)):
                truth.append({"asset_id": "V01", "frame": n, "objects": objects})
                yield frame

        write_video(path, VideoInfo(640, 360, Fraction(12), 1), frames())
        digest = file_digest(path)
        for row in truth:
            row["source_sha256"] = digest
        inputs.append({"asset_id": "V01", "type": "video", "path": path.name})
    rows(directory, "truth", truth)
    document(
        directory,
        "job",
        {
            "job_id": "face-images" if images else "face-video",
            "purpose": "lane_change_review",
            "recipient": "internal-test",
            "processing_authorized": True,
            "authorization_ref": "public-fixtures-only",
            "source_batch": "synthetic",
            "scene": "product_test",
            "item": "test_picture" if images else "test_video",
            "jurisdictions": ["CN"],
            "assessment_mode": "internal_review",
            "retain": ["front_image"] if images else ["front_video", "relative_time"],
            "inputs": inputs,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从同一公开照片合成额外的人脸对照组和标注")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--images", action="store_true", help="输出独立图片，默认输出视频")
    args = parser.parse_args()
    generate(args.directory, args.fixtures, images=args.images)
