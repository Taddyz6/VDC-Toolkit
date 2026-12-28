"""Self-contained, bounded, local previews. No server or external links."""

import base64
import hashlib
import json
from fractions import Fraction
from importlib.resources import files
from pathlib import Path

from ..appearance import decorate
from ..files import file_digest, parse_json, read_job, sha
from ..media.metrics import evaluate
from ..revisions import session, verify_current
from .revision import identity, publish_file, snapshot

_LIMIT = 64 * 1024**2


def _records(folder, key, start, stop):
    frames = {}
    for name in ("actions", "issues"):
        with (folder / f"{name}.jsonl").open("rb") as handle:
            for row in map(parse_json, handle):
                i = row["frame"]
                if row["asset_id"] != key or not start <= i < stop:
                    continue
                if name == "actions":
                    frames[i] = {
                        "index": i,
                        "masks": row["masks"],
                        "hints": row["gap_hints"],
                        "reasons": [],
                        "drops": [],
                        "patterns": [],
                        "plateEdges": [],
                        "uncovered": [],
                        "remaining": [],
                    }
                else:
                    frames[i].update(
                        reasons=row["reasons"],
                        remaining=row["recheck_boxes"],
                        drops=row.get("count_drops", []),
                        patterns=row.get("plate_patterns", []),
                        plateEdges=row.get("plate_edges", []),
                    )
    if list(frames) != list(range(start, stop)):
        raise ValueError("预览帧与处理记录无法对齐。")
    return frames


def thumbnail(image, size):
    """Bound the combined, encoded preview size, including both comparison channels."""
    import cv2

    h, w = image.shape[:2]
    factor = min(1, 1280 / max(w, h))
    try:
        if factor < 1:
            dims = (max(1, round(w * factor)), max(1, round(h * factor)))
            image = cv2.resize(image, dims, interpolation=cv2.INTER_AREA)
        ok, binary = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    except cv2.error:
        raise ValueError("预览图编码失败。") from None
    if not ok:
        raise ValueError("预览图编码失败。")
    encoded = base64.b64encode(binary).decode("ascii")
    size += len(encoded)
    if size > _LIMIT:
        raise ValueError("预览超过 64 MiB，请用 --start 与 --frames 分段。")
    return encoded, size


def _attach(path, asset, frames, channel, size):
    try:
        from ..media.pipeline import _frames
    except ImportError:
        raise ValueError("请先安装影像可选依赖。") from None
    count = 0
    with _frames(path, asset["type"], output=channel == "candidate") as (shape, _, _, images):
        if any(shape.get(k) != asset.get(k) for k in ("width", "height", "fps")):
            raise ValueError("预览文件的方向、尺寸或帧率有变化。")
        for index, image in enumerate(images):
            count += 1
            if index not in frames:
                continue
            frames[index][channel], size = thumbnail(image, size)
    if count != asset["frames"]:
        raise ValueError("预览文件帧数变化。")
    return size


def _html(payload):
    root = files("vdc.review")
    page = root.joinpath("page.html").read_text(encoding="utf-8")
    style = root.joinpath("review.css").read_text(encoding="utf-8")
    script = root.joinpath("review.js").read_text(encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    safe = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    for c in "<>&":
        safe = safe.replace(c, f"\\u{ord(c):04x}")
    content = (
        decorate(page)
        .replace("$SCRIPT_HASH", digest)
        .replace("$STYLE", style)
        .replace("$SCRIPT", script)
        .replace("$PAYLOAD", safe)
    ).encode()
    if len(content) > _LIMIT:
        raise ValueError("预览超过 64 MiB，请减少帧数。")
    return content


def _compare(folder, truth, key, rows):
    """Keep only the reviewed window. Ground truth can never become a model hit."""
    checksum = file_digest(truth)

    def collect(asset, frame, boxes):
        if asset == key and frame in rows:
            rows[frame]["uncovered"] = boxes

    evaluate(folder, truth, on_miss=collect)
    if file_digest(truth) != checksum:
        raise ValueError("评测标注文件发生变化，请重新核对。")
    return {
        "truth_sha256": checksum,
        "uncovered_frames": [i for i, r in rows.items() if r["uncovered"]],
    }


def preview(
    task: Path, *, asset_id=None, start=0, frames=48, include_original=False, truth=None
) -> dict:
    if type(start) is not int or start < 0 or type(frames) is not int or not 1 <= frames <= 300:
        raise ValueError("起始帧从 0 计，每页允许 1 到 300 帧。")
    with session(task) as db:
        state, _, job_path, assets = snapshot(task, db)
        if asset_id is None and len(assets) == 1:
            asset_id = next(iter(assets))
        if asset_id not in assets:
            raise ValueError("请用 --asset-id 指定清单中的一份影像。")
        asset = assets[asset_id]
        if start >= asset["frames"]:
            raise ValueError("起始帧超出影像长度。")
        stop = min(start + frames, asset["frames"])
        folder = task / state["digest"]
        rows = _records(folder, asset_id, start, stop)
        assessment = _compare(folder, truth, asset_id, rows) if truth is not None else {}
        size = _attach(folder / "candidate" / asset["output"], asset, rows, "candidate", 0)
        if include_original:
            _, sources = read_job(job_path)
            _attach(sources[asset_id], asset, rows, "source", size)
        content = _html(
            {
                "revision": identity(task, state, asset),
                "assessment": assessment,
                "width": asset["width"],
                "height": asset["height"],
                "fps": float(Fraction(asset.get("fps", "1"))),
                "total": asset["frames"],
                "frames": list(rows.values()),
            }
        )
        verify_current(task, db)
        directory = task / "previews"
        if directory.is_symlink():
            raise ValueError("复核页目录不允许使用符号链接。")
        directory.mkdir(mode=0o700, exist_ok=True)
        suffix = "-with-source" if include_original else ""
        if assessment:
            suffix += "-labels"
        name = f"{asset_id}-{start}-{stop - 1}{suffix}-{sha(content)[:16]}.html"
        target = directory / name
        if not target.exists() or target.is_symlink() or file_digest(target) != sha(content):
            publish_file(target, content)
        return {
            "page": str(target.absolute()),
            "first_frame": start,
            "last_frame": stop - 1,
            "total_frames": asset["frames"],
            "next_start": stop if stop < asset["frames"] else None,
            "includes_original": include_original,
            **assessment,
            "notice": "含原始画面，仅限内部复核。"
            if include_original
            else "候选画面仍可能存在漏遮，仅限内部复核。",
        }
