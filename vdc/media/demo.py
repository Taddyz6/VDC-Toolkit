"""Controlled CPU regression. Only accepts the two documented local fixtures."""

import time
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

from ..audit import document, rows
from ..files import file_digest
from ..workflow import run, verify
from .fixtures import SUITES
from .metrics import evaluate
from .video import VideoInfo, write_video

FIXTURES = {
    "astro.png": "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5",
    "cplate.png": "107f4a3ec1f2cb6a41dc7538f2a248fae8b2fe6fbe4accb6db0b0b7d477cd388",
}


def demo(directory: Path, fixtures: Path, models: Path, *, suite="baseline", **options):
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
    name, width, height, rate, generator = SUITES[suite]
    write_video(
        video,
        VideoInfo(width, height, Fraction(rate), 1),
        generator(samples[0][25:225, 125:325], samples[1], labels),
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
        "fixture": name,
        "state": result["state"],
        "digest": result["digest"],
        "holds": result["holds"],
        "assisted": result["counts"]["assisted"],
        "processing_seconds": round(elapsed, 3),
        "frames_per_second": round(metrics["frames"] / elapsed, 2),
        **metrics,
    }
    document(directory, "metrics", summary)
    return summary
