"""Score verified final masks, not just candidates returned by the detector."""

from fractions import Fraction

from .. import workflow
from ..files import as_json, file_digest, sha
from ..media.geometry import iou
from ..media.metrics import _boxes, evaluate
from .datasets import compact
from .score import Score


def composite(sample, fixtures):
    import numpy as np
    from PIL import Image

    from ..media.demo import FIXTURES
    from ..media.fixtures import SUITES

    images = []
    for name, digest in FIXTURES.items():
        if file_digest(fixtures / name) != digest:
            raise ValueError("内置公开素材缺少或不匹配，请核对本机评测素材。")
        with Image.open(fixtures / name) as image:
            images.append(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
    _, width, height, rate, generate = SUITES["baseline"]
    wanted = sample.records["frames"]
    frames, targets, labels = [], [], []
    for i, frame in enumerate(generate(images[0][25:225, 125:325], images[1], labels)):
        if i in wanted:
            frames.append(frame)
            targets.append(labels[-1])
        if i == wanted[-1]:
            break
    return width, height, rate, frames, targets


def _prepare(sample, root, fixtures):
    assets, truth = [], []

    def add(body, ext, labels):
        asset = f"A{len(assets) + 1:02}"
        path = root / (asset + ext)
        path.write_bytes(body)
        assets.append({"asset_id": asset, "path": path.name, "type": sample.kind})
        digest = sha(body)
        for i, objects in enumerate(labels):
            truth.append(
                {"asset_id": asset, "source_sha256": digest, "frame": i, "objects": objects}
            )

    if sample.data:
        from ..media.pipeline import _frames

        rows = sample.records["frames"]
        add(sample.data, sample.records["ext"], [r["objects"] for r in rows])
        # Refuse truncated/excess videos before any expensive detection.
        with _frames(root / assets[0]["path"], sample.kind) as (shape, _, _, frames):
            count = 0
            for count, _ in enumerate(frames, 1):
                if count > len(rows):
                    raise ValueError("视频帧数超出标注范围。")
                _boxes(rows[count - 1], "objects", shape["width"], shape["height"])
            if count != len(rows):
                raise ValueError("影像帧数与标注不一致。")
    else:
        width, height, rate, frames, labels = composite(sample, fixtures)
        if sample.kind == "video":
            from ..media.video import VideoInfo, write_video

            path = root / "composite.mp4"
            write_video(path, VideoInfo(width, height, Fraction(rate), 1), iter(frames))
            add(path.read_bytes(), ".mp4", labels)
        else:
            import cv2

            for frame, targets in zip(frames, labels, strict=True):
                ok, buf = cv2.imencode(".png", frame)
                if not ok:
                    raise ValueError("无法生成本机图片样例。")
                add(buf.tobytes(), ".png", [targets])
    raw = b"".join(compact(item) + b"\n" for item in truth)
    (root / "truth.jsonl").write_bytes(raw)
    video = sample.kind == "video"
    job = {
        "job_id": "eval-media",
        "purpose": "lane_change_review",
        "recipient": "internal-test",
        "processing_authorized": True,
        "authorization_ref": "local-evaluation",
        "source_batch": "test",
        "scene": "product_test",
        "item": "test_video" if video else "test_picture",
        "jurisdictions": ["CN"],
        "assessment_mode": "internal_review",
        "retain": ["front_video", "relative_time"] if video else ["front_image"],
        "inputs": assets,
    }
    (root / "job.json").write_bytes(as_json(job))
    return sha(raw)


def frame_result(score, index, frame, width, height, objects, masks, misses):
    wrong = []
    for m in masks:
        # Padding is not itself a false positive. An output mask must overlap a
        # same-class target. Report empty frame errors separately.
        false = not any(o["kind"] == m["kind"] and iou(o["box"], m["box"]) > 0 for o in objects)
        score.count(m["kind"] + "_false", false)
        score.count("false_mask", false)
        if false:
            wrong.append(m)
    if not misses and not wrong:
        return

    def detail(items):
        return "、".join(
            n + " " + str(sum(t["kind"] == k for t in items))
            for k, n in (("face", "人脸"), ("plate", "车牌"))
        )

    def boxes(items):
        return [[item["kind"], *item["box"]] for item in items[:64]]

    score.fail(
        f"M{index + 1:04}",
        "漏遮与误遮" if misses and wrong else "目标漏遮" if misses else "误遮",
        "目标 " + detail(objects),
        "未全遮 " + detail(misses) + " · 误遮 " + detail(wrong),
        frame=frame,
        labels=sorted({m["kind"] for m in misses + wrong}),
        diagram={
            "width": width,
            "height": height,
            "truth": boxes(objects),
            "masks": boxes(masks),
            "partial": len(masks) > 64,
        },
    )


def media_score(sample, current, root, progress, models, fixtures):
    import cv2

    from ..media.models import prepare

    inputs = _prepare(sample, root, fixtures)
    options = prepare(models, fetch=False)
    bridge = 4 if current and sample.kind == "video" else 0

    def update(stage, done):
        if stage in ("scan", "mask", "readback"):
            portion = {"scan": 0, "mask": 1, "readback": 2}[stage]
            progress(min(sample.total - 1, (sample.total * portion + done) // 3))

    result = workflow.run(
        root / "job.json",
        root / "work",
        models=models,
        detail=current,
        bridge=bridge,
        progress=update,
    )
    task = root / "work" / "eval-media"
    workflow.verify(task)
    score = Score()
    for key in ("face_false", "plate_false", "false_mask"):
        score.count(key, 0, 0)
    report = evaluate(
        task / result["digest"],
        root / "truth.jsonl",
        on_frame=lambda *args: frame_result(score, *args),
    )
    score.count("empty", report["masked_empty_frames"], report["empty_frames"])
    score.details.update(
        inputs=inputs,
        frames=report["frames"],
        bridge=bridge,
        models=options,
        opencv=cv2.__version__,
        threads=cv2.getNumThreads(),
        detail=current,
    )
    for kind, g in report["classes"].items():
        total, small = g["targets"], g["small"]
        score.count(kind + "_detect", g["matched"], total)
        score.count(kind + "_miss", total - g["fully_masked"], total)
        score.count(kind + "_small", small["targets"] - small["fully_masked"], small["targets"])
        score.details[kind] = {
            k: g[k] for k in ("gap_gain", "tracks", "never_detected_tracks", "longest_unmasked_run")
        }
    progress(report["frames"])
    return score
