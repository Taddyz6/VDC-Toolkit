"""Shared real-model regression on encoded fixture slices, without interpolation."""

import io
import json
import os
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from itertools import islice
from pathlib import Path

import numpy as np
from PIL import Image

from vdc.files import file_digest
from vdc.media import pipeline
from vdc.media.demo import FIXTURES
from vdc.media.detect import Detector
from vdc.media.fixtures import SUITES
from vdc.media.geometry import covered
from vdc.media.video import VideoInfo, open_video, write_video


def check_clip(case, suite, start, stop, *, kind, detail, expected_pass=None):
    """Require both a same-kind model mask and dark decoded pixels on every target."""
    fixture_dir = Path(os.environ["VDC_FIXTURES"])
    images = []
    for name, digest in FIXTURES.items():
        case.assertEqual(file_digest(fixture_dir / name), digest)
        with Image.open(fixture_dir / name) as image:
            images.append(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
    _, width, height, fps, generate = SUITES[suite]
    info = VideoInfo(width, height, Fraction(fps), 1)
    labels = []
    detector = Detector(Path(os.environ["VDC_MODEL_DIR"]), detail=detail)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "input.mp4", Path(tmp) / "output.mp4"
        # Keep the encoder's complete history leading up to the target section.
        samples = generate(images[0][25:225, 125:325], images[1], labels)
        write_video(src, info, islice(samples, stop))
        with open_video(src) as (_, frames):
            pixels = list(islice(frames, start, stop))
        case.assertEqual(len(pixels), stop - start)
        actions, findings = io.StringIO(), io.StringIO()
        with ThreadPoolExecutor(max_workers=1) as worker:
            for i, frame in enumerate(pixels):
                hits = detector.detect(frame, worker=worker, still=False)
                for hit in hits:
                    case.assertGreaterEqual(hit["score"], detector.settings[hit["kind"] + "_score"])
                findings.write(json.dumps({"frame": i, "asset_id": "A", "detections": hits}) + "\n")
        findings.seek(0)
        asset = {
            "asset_id": "A",
            "frames": len(pixels),
            "type": "video",
            "output": "A.mp4",
            "width": width,
            "height": height,
        }
        masked = pipeline._mask(pixels, asset, [], findings, actions, Counter(), 0)
        write_video(dst, info, masked)
        actions.seek(0)
        missed = []
        with open_video(dst, output=True) as (_, decoded):
            for i, (frame, row, truth) in enumerate(
                zip(decoded, actions, labels[start:stop], strict=True), start
            ):
                masks = [
                    m
                    for m in json.loads(row)["masks"]
                    if m["kind"] == kind and m["origin"] == "model"
                ]
                if expected_pass:
                    case.assertEqual([m.get("pass") for m in masks], [expected_pass])
                boxes = [obj["box"] for obj in truth if obj["kind"] == kind]
                case.assertTrue(boxes)
                for box in boxes:
                    x, y, r, b = box
                    if not covered(box, masks) or frame[y:b, x:r].max() > 32:
                        missed.append(i)
        case.assertEqual(missed, [])
