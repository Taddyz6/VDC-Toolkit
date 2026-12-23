"""Controlled CPU regression. Only accepts the two documented local fixtures."""

import time
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from ..audit import document, rows
from ..files import file_digest
from ..workflow import run, verify
from .metrics import evaluate
from .video import VideoInfo, write_video

FIXTURES = {
    "astro.png": "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5",
    "cplate.png": "107f4a3ec1f2cb6a41dc7538f2a248fae8b2fe6fbe4accb6db0b0b7d477cd388",
}


def _samples(face, plate, labels):
    for size, height in ((16, 12), (24, 16), (32, 24), (64, 40)):
        width = round(height * 680 / 144)
        portrait = cv2.resize(face, (2 * size, 2 * size), interpolation=cv2.INTER_AREA)
        sign = cv2.resize(plate, (width, height), interpolation=cv2.INTER_AREA)
        for variation in ("normal", "dark", "light", "partial", "blur"):
            track = f"s{size}-{variation}"
            for i in range(12):
                frame = np.full((384, 640, 3), 146, np.uint8)
                x, y = 40 + 10 * i, 42 + 3 * i
                u, v = 425 - 10 * i, 274 - 3 * i
                frame[y : y + 2 * size, x : x + 2 * size] = portrait
                frame[v : v + height, u : u + width] = sign
                face_box = [
                    x + size // 2,
                    y + round(0.4 * size),
                    x + size // 2 + size,
                    y + round(1.55 * size),
                ]
                plate_box = [u, v, u + width, v + height]
                if variation == "dark":
                    frame = cv2.convertScaleAbs(frame, alpha=0.23)
                if variation == "light":
                    frame = cv2.convertScaleAbs(frame, alpha=0.46, beta=137)
                if variation == "partial" and 4 <= i <= 7:
                    for lft, top, right, bottom in (face_box, plate_box):
                        frame[
                            top:bottom,
                            round(0.65 * lft + 0.35 * right) : round(0.35 * lft + 0.65 * right),
                        ] = 146
                if variation == "blur":
                    frame = cv2.blur(frame, (11, 1))
                labels.append(
                    [
                        {"kind": "face", "box": face_box, "track_id": "f-" + track},
                        {"kind": "plate", "box": plate_box, "track_id": "p-" + track},
                    ]
                )
                yield frame
    for i in range(24):
        labels.append([])
        yield np.full((384, 640, 3), 50 + 6 * i, np.uint8)


def demo(directory: Path, fixtures: Path, models: Path, **options):
    if directory.exists() or directory.is_symlink():
        raise ValueError("演示目录已存在，请提供新目录。")
    samples = []
    for name, digest in FIXTURES.items():
        if file_digest(fixtures / name) != digest:
            raise ValueError("评测素材与指定版本不一致。")
        with Image.open(fixtures / name) as src:
            samples.append(np.asarray(src.convert("RGB"))[:, :, ::-1].copy())
    source = directory / "input"
    source.mkdir(mode=0o700, parents=True)
    video = source / "sample.mp4"
    labels = []
    write_video(
        video,
        VideoInfo(640, 384, Fraction(12), 1),
        _samples(samples[0][25:225, 125:325], samples[1], labels),
    )
    digest = file_digest(video)
    rows(
        source,
        "truth",
        (
            {"asset_id": "V01", "frame": i, "source_sha256": digest, "objects": objects}
            for i, objects in enumerate(labels)
        ),
    )
    document(
        source,
        "job",
        {
            "job_id": "media-demo",
            "purpose": "lane_change_review",
            "recipient": "internal-test",
            "processing_authorized": True,
            "authorization_ref": "public-fixtures-only",
            "source_batch": "synthetic",
            "scene": "product_test",
            "item": "test_video",
            "jurisdictions": ["CN"],
            "assessment_mode": "internal_review",
            "retain": ["front_video", "relative_time"],
            "inputs": [{"asset_id": "V01", "type": "video", "path": "sample.mp4"}],
        },
    )
    start = time.perf_counter()
    result = run(source / "job.json", directory / "work", models=models, **options)
    elapsed = time.perf_counter() - start
    task = directory / "work" / "media-demo"
    verify(task)
    metrics = evaluate(task / result["digest"], source / "truth.jsonl")
    summary = {
        "fixture": "controlled-video-v1",
        "state": result["state"],
        "digest": result["digest"],
        "holds": result["holds"],
        "processing_seconds": round(elapsed, 3),
        "frames_per_second": round(metrics["frames"] / elapsed, 2),
        **metrics,
    }
    document(directory, "metrics", summary)
    return summary
