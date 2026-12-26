"""Detect from originals, write new pixels only, then inspect the encoded results."""

import json
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import chain
from pathlib import Path

import av
import numpy as np
import PIL
from PIL import Image, ImageOps

from ..audit import document, line, rows
from ..files import file_digest, parse_json
from .channels import coverage
from .contract import corrections
from .detect import Detector
from .diagnostics import ReviewIndex
from .faces import still_margin
from .geometry import covered, iou
from .plates import RECHECK_PASSES, side_support
from .temporal import sequence
from .video import open_video, write_video

SCAN_FILES = ("inventory.jsonl", "coverage.jsonl", "findings.jsonl")


def detector(directory, **options):
    model = Detector(directory, **options)
    model.settings.update(av=av.__version__, pillow=PIL.__version__, numpy=np.__version__)
    return model


def _image(path, *, output, inventory=None):
    try:
        with Image.open(path, formats=["PNG", "JPEG"]) as image:
            expected = "PNG" if path.suffix.lower() == ".png" else "JPEG"
            if image.format != expected or getattr(image, "n_frames", 1) != 1:
                raise ValueError("图片类型与后缀不符或包含多帧。")
            if image.width * image.height > 40_000_000:
                raise ValueError("单张图片超过当前像素上限。")
            image.load()  # Read trailing PNG text before testing metadata.
            if inventory is not None:
                inventory.update(
                    channels={"image": 1},
                    metadata_entries=len(image.info),
                    exif_present="exif" in image.info,
                )
            if output and (image.info or image.mode != "RGB"):
                raise ValueError("输出图片含附加信息或非 RGB 通道。")
            rgba = ImageOps.exif_transpose(image).convert("RGBA")
            rgb = Image.new("RGB", rgba.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            return np.asarray(rgb)[:, :, ::-1].copy()
    except (Image.DecompressionBombError, OSError, EOFError, SyntaxError, OverflowError):
        raise ValueError("图片无法安全完整读取。") from None


@contextmanager
def _frames(path, kind, *, output=False, inventory=None):
    if kind == "image":
        frame = _image(path, output=output, inventory=inventory)
        h, w = frame.shape[:2]
        yield {"width": w, "height": h, "streams": 1}, None, {}, iter([frame])
    else:
        timing = {}
        with open_video(path, timing=timing, output=output, inventory=inventory) as (info, frames):
            yield (
                {
                    "width": info.width,
                    "height": info.height,
                    "fps": str(info.fps),
                    "streams": info.streams,
                },
                info,
                timing,
                frames,
            )


def _observe(target, detections):
    # A disputed plate can still be relevant to a policy threshold. Its
    # dimensions must not disappear just because it was not painted black.
    for hit in chain(
        detections, getattr(detections, "plate_edges", ()), getattr(detections, "pattern_hits", ())
    ):
        if hit["kind"] in ("face", "plate"):
            x, y, r, b = hit["box"]
            key = hit["kind"] + "_short_px"
            target[key] = max(target.get(key, 0), min(r - x, b - y))


def _still_record(hits):
    windows = getattr(hits, "edge_windows", 0)
    edges = getattr(hits, "plate_edges", [])
    record = {"plate_edge_windows": windows, "plate_edges": edges} if windows or edges else {}
    if getattr(hits, "pattern_hits", None):
        record["plate_pattern_hits"] = hits.pattern_hits
    return record


def scan(folder, job, sources, source_hashes, model, previous=None, *, progress=None):
    """Only a full, digest-verified source scan can be reused for new corrections."""
    if previous:
        for name in SCAN_FILES:
            shutil.copyfile(previous / name, folder / name)
        with (folder / "inventory.jsonl").open("rb") as handle:
            assets = [parse_json(row) for row in handle]
        if progress:
            progress("scan", sum(a["frames"] for a in assets))
        return assets
    scanned = 0
    assets = []
    with (
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdc-face") as worker,
        (folder / "coverage.jsonl").open("w") as coverage,
        (folder / "findings.jsonl").open("w") as findings,
    ):
        for source in job["inputs"]:
            key, kind = source["asset_id"], source["type"]
            path = sources[key]
            counts = Counter()
            observed = {}
            inventory = {}
            with _frames(path, kind, inventory=inventory) as (shape, info, timing, frames):
                for index, frame in enumerate(frames):
                    hits = model.detect(frame, worker=worker, still=kind == "image")
                    _observe(observed, hits)
                    still_record = _still_record(hits)
                    if "plate_edges" in still_record:
                        counts["plate_edge_windows"] += still_record["plate_edge_windows"]
                        counts["plate_edge_reviews"] += len(still_record["plate_edges"])
                    if "plate_pattern_hits" in still_record:
                        counts["plate_grille_reviews"] += len(still_record["plate_pattern_hits"])
                    present = Counter(d["kind"] for d in hits)
                    counts.update(present)
                    counts["face_focus_windows"] += getattr(hits, "face_windows", 0)
                    counts["face_focus_hits"] += sum(h.get("pass") == "face_focus" for h in hits)
                    counts["plate_focus_windows"] += getattr(hits, "focus_windows", 0)
                    plate_passes = Counter(h.get("pass") for h in hits if h["kind"] == "plate")
                    for method in RECHECK_PASSES:
                        counts[f"plate_{method}_hits"] += plate_passes[method]
                    counts["plate_panel_windows"] += getattr(hits, "panel_windows", 0)
                    counts["plate_pattern_frames"] += int(bool(getattr(hits, "patterns", [])))
                    counts["frames"] += 1
                    counts["oversized_frames"] += int(bool(getattr(hits, "oversized", 0)))
                    if not hits:
                        counts["no_hits"] += 1
                    ref = {"asset_id": key, "frame": index}
                    line(
                        coverage,
                        {
                            **ref,
                            **shape,
                            **timing,
                            "source_sha256": source_hashes[key],
                            "oversized_proposals": getattr(hits, "oversized", 0),
                            "face_focus_windows": getattr(hits, "face_windows", 0),
                            "plate_focus_windows": getattr(hits, "focus_windows", 0),
                            "plate_panel_windows": getattr(hits, "panel_windows", 0),
                            "plate_patterns": getattr(hits, "patterns", []),
                            **still_record,
                            "relative_seconds": str(index / info.fps) if info else "0",
                            **{k: "hit" if present[k] else "no_hit" for k in ("face", "plate")},
                        },
                    )
                    line(findings, {**ref, "detections": hits})
                    if progress:
                        scanned += 1
                        progress("scan", scanned)
                assets.append(
                    {
                        "asset_id": key,
                        "type": kind,
                        "inventory": inventory,
                        "format": path.suffix.lower()[1:],
                        "source_sha256": source_hashes[key],
                        **shape,
                        "frames": counts["frames"],
                        "counts": dict(counts),
                        "observed": observed,
                        "output": key + (".mp4" if info else ".png"),
                    }
                )
    rows(folder, "inventory", assets)
    return assets


def observations(job, assets):
    """Manual additions are source evidence too, even when the model scan is reused."""
    for asset in assets:
        result = asset["observed"].copy()
        manual = {}
        _observe(manual, corrections(job, asset))
        for key, value in manual.items():
            result[key] = max(result.get(key, 0), value)
        yield {"observed": result, "manual": manual}


def _gaps(before, masks, after):
    """Check the predicted midpoint, suggesting the union for manual correction."""
    for prev in before:
        kind, box = prev["kind"], prev["box"]
        choices = (hit["box"] for hit in after if hit["kind"] == kind)
        other = max(choices, key=lambda nxt: iou(box, nxt), default=None)
        if not other or not iou(box, other):
            continue
        midpoint = [
            (n + m + (i >= 2)) // 2 for i, (n, m) in enumerate(zip(box, other, strict=True))
        ]
        if not covered(midpoint, [mask for mask in masks if mask["kind"] == kind]):
            x, y, r, b = box
            a, c, d, e = other
            yield {"kind": kind, "box": [min(x, a), min(y, c), max(r, d), max(b, e)]}


def _expand(hit, asset):
    x, y, r, b = hit["box"]
    dx, dy = max(4, (r - x + 4) // 5), max(4, (b - y + 4) // 5)
    if hit.get("pass") == "face_focus":
        # A small or partially occluded face can yield a narrow confirmation.
        # Keep the detector geometry for scoring. Only enlarge its mask.
        dx, dy = max(6, (r - x + 2) // 3), max(6, (b - y + 2) // 3)
    if hit.get("pass") == "edge_focus":
        # Keep the entire compact support and a safety margin. Detection
        # metrics continue to use the unexpanded model box.
        left, top, right, bottom = hit["band"]
        x, y, r, b = min(left, x), min(top, y), max(right, r), max(bottom, b)
    unit = 16 if asset["type"] == "video" else 1
    return [
        max(0, (x - dx) // unit * unit),
        max(0, (y - dy) // unit * unit),
        min(asset["width"], (r + dx + unit - 1) // unit * unit),
        min(asset["height"], (b + dy + unit - 1) // unit * unit),
    ]


def _mask_box(frame, hit, asset):
    bounds = _expand(hit, asset)
    if hit["kind"] == "face" and hit["origin"] == "model" and asset["type"] == "image":
        return still_margin(frame, hit, bounds)
    if hit["kind"] != "plate" or hit["origin"] == "manual":
        return bounds, {}
    stripe = hit["box"]
    if hit.get("pass") == "side":
        # A detector can crop off the only continuous stripe along one edge.
        # Include source evidence inside the existing vertical margin only.
        x, y, r, b = stripe
        _, top, _, bottom = hit["panel"]
        stripe = [x, max(bounds[1], min(top, y)), r, min(bounds[3], max(bottom, b))]
    left, _, right, _ = support = side_support(frame, stripe)
    if support == stripe:
        return bounds, {}
    block = 16 if asset["type"] == "video" else 1
    x = max(0, (left - 4) // block * block)
    r = min(asset["width"], (right + 4 + block - 1) // block * block)
    if x >= bounds[0] and r <= bounds[2]:
        return bounds, {}
    return [min(x, bounds[0]), bounds[1], max(r, bounds[2]), bounds[3]], {
        "side_support": support,
        "base_mask": bounds,
    }


def _next(handle, key, index):
    row = next(handle, None)
    if row is None:
        raise ValueError("逐帧记录提前结束。")
    item = json.loads(row)
    if (item["asset_id"], item["frame"]) != (key, index):
        raise ValueError("影像与处理记录无法逐帧对齐。")
    return item


def _mask(frames, asset, edits, findings, actions, counts, bridge):
    key, n = asset["asset_id"], asset["frames"]
    detections = (_next(findings, key, i)["detections"] for i in range(n))
    for index, (frame, window) in enumerate(zip(frames, sequence(detections, bridge), strict=True)):
        previous, current, following, proposals = window
        manual = [
            {"kind": e["kind"], "box": e["box"], "origin": "manual"}
            for e in edits
            if e["first_frame"] <= index <= e["last_frame"]
        ]
        masks = []
        assisted = []
        for hit in current + manual + [dict(p, origin="gap") for p in proposals]:
            if hit["origin"] == "gap":
                same = [m for m in masks if m["kind"] == hit["kind"]]
                # A narrow local hit must not silently trim the edges of a
                # pending motion mask. Preserve all existing primary coverage.
                primary = [m for m in same if m.get("pass") != "face_focus"]
                if covered(hit["box"], primary) or (
                    len(primary) < len(same) and covered(_expand(hit, asset), same)
                ):
                    continue
                assisted.append({"kind": hit["kind"], "box": hit["box"], "anchors": hit["anchors"]})
            bounds, extra = _mask_box(frame, hit, asset)
            counts["plate_extensions"] += int("side_support" in extra)
            if "face_margin" in extra:
                counts["face_extensions"] += 1
            masks.append(
                {
                    "kind": hit["kind"],
                    "origin": hit["origin"],
                    "target": hit["box"],
                    **({"anchors": hit["anchors"]} if "anchors" in hit else {}),
                    "box": bounds,
                    **(
                        {"pass": hit["pass"]}
                        if hit.get("pass") in (*RECHECK_PASSES, "face_focus")
                        else {}
                    ),
                    **extra,
                }
            )
        # All supports must see the original pixels, regardless of mask order.
        for mask in masks:
            x, y, r, b = mask["box"]
            frame[y:b, x:r] = 0
        hints = assisted + list(_gaps(previous, masks, following))
        counts["assisted"] += len(assisted)
        counts["manual"] += len(manual)
        counts["gap_hints"] += len(hints)
        counts["masks"] += len(masks)
        line(
            actions,
            {
                "asset_id": key,
                "frame": index,
                "output": asset["output"],
                "masks": masks,
                "gap_hints": hints,
            },
        )
        yield frame


def _count_written(images, progress, offset):
    for number, pixels in enumerate(images, offset + 1):
        yield pixels
        progress("mask", number)


def _write(asset, job, source, target, findings, actions, bridge, *, progress=None, offset=0):
    counts = Counter(asset["counts"])
    edits = list(corrections(job, asset))
    with _frames(source, asset["type"]) as (shape, info, _, frames):
        if any(asset[k] != v for k, v in shape.items()):
            raise ValueError("原件通道、方向或时间基准变化。")
        masked = _mask(frames, asset, edits, findings, actions, counts, bridge)
        if progress:
            masked = _count_written(masked, progress, offset)
        if info:
            if write_video(target, info, masked) != asset["frames"]:
                raise ValueError("视频输出帧数发生变化。")
        else:
            (pixels,) = masked
            Image.fromarray(pixels[:, :, ::-1]).save(target, format="PNG")
    return dict(counts)


def _readback(asset, target, actions, model, rechecks, *, worker=None, progress=None, offset=0):
    key = asset["asset_id"]
    observed = {}
    possible = 0
    inventory = {}
    with _frames(target, asset["type"], output=True, inventory=inventory) as (
        shape,
        info,
        _,
        frames,
    ):
        if shape["streams"] != 1 or any(
            shape.get(k) != asset.get(k) for k in ("width", "height", "fps")
        ):
            raise ValueError("回读发现分辨率、帧率或媒体流不符。")
        for i, pixels in zip(range(asset["frames"]), frames, strict=True):
            record = _next(actions, key, i)
            for mask in record["masks"]:
                x, y, r, b = mask["box"]
                # MPEG-4 is lossy. Inspect every decoded pixel, including edges.
                if pixels[y:b, x:r].max() > (32 if info else 0):
                    raise ValueError(f"{key} 第 {i} 帧遮盖区回读异常。")
            # After any mask, keep the full residual check. A new detection
            # on modified pixels must never be downgraded to a background hint.
            hits = model.detect(
                pixels, worker=worker, still=asset["type"] == "image", masked=bool(record["masks"])
            )
            _observe(observed, hits)
            possible += len(hits)
            line(
                rechecks,
                {
                    "asset_id": key,
                    "frame": i,
                    "detections": hits,
                    "oversized_proposals": getattr(hits, "oversized", 0),
                    "face_focus_windows": getattr(hits, "face_windows", 0),
                    "plate_focus_windows": getattr(hits, "focus_windows", 0),
                    "plate_panel_windows": getattr(hits, "panel_windows", 0),
                    "plate_patterns": getattr(hits, "patterns", []),
                    **_still_record(hits),
                },
            )
            if progress:
                progress("readback", offset + i + 1)
    return {
        "observed": observed,
        "inventory": inventory,
        "possible_residuals": possible,
        "readback_frames": asset["frames"],
        "streams": 1,
    }


def _issues(folder, index):
    """Join source and output diagnostics by asset and frame, never by detection count."""
    with (
        (folder / "coverage.jsonl").open("rb") as coverage,
        (folder / "actions.jsonl").open("rb") as actions,
        (folder / "rechecks.jsonl").open("rb") as rechecks,
    ):
        for raw in coverage:
            src = parse_json(raw)
            key, i = src["asset_id"], src["frame"]
            action = _next(actions, key, i)
            check = _next(rechecks, key, i)
            reasons = []
            changes = index.changes(key, i, action["masks"])
            if changes:
                reasons.append("count_drop")
            if any("anchors" in h for h in action["gap_hints"]):
                reasons.append("assisted_gap")
            if any("anchors" not in h for h in action["gap_hints"]):
                reasons.append("gap")
            if check["detections"]:
                reasons.append("possible_residual")
            if not action["masks"]:
                reasons.append("no_mask")
            if src.get("oversized_proposals") or check["oversized_proposals"]:
                reasons.append("oversized_proposal")
            patterns = src["plate_patterns"].copy()
            for box in check["plate_patterns"]:
                if box not in patterns:
                    patterns.append(box)
            if patterns:
                reasons.append("repeated_pattern")
            edges = []
            for hit in chain(src.get("plate_edges", ()), check.get("plate_edges", ())):
                box = hit["box"]
                if box not in edges and not covered(
                    box, [mask for mask in action["masks"] if mask["kind"] == "plate"]
                ):
                    edges.append(box)
            if edges:
                reasons.append("plate_edge_review")
            if reasons:
                index.add(key, i, reasons)
                yield {
                    "asset_id": key,
                    "frame": i,
                    "source_sha256": src["source_sha256"],
                    "relative_seconds": src["relative_seconds"],
                    "reasons": reasons,
                    "count_drops": changes,
                    "plate_patterns": patterns,
                    **({"plate_edges": edges} if edges else {}),
                    "gap_hints": action["gap_hints"],
                    "recheck_boxes": check["detections"],
                }
        if actions.read(1) or rechecks.read(1):
            raise ValueError("回读记录与扫描范围不符。")


def render(folder: Path, job, sources, assets, model, *, bridge=0, progress=None):
    written = 0
    results = {}
    out = folder / "candidate"
    with (
        (folder / "findings.jsonl").open("rb") as findings,
        (folder / "actions.jsonl").open("w") as actions,
    ):
        for asset in assets:
            key = asset["asset_id"]
            results[key] = _write(
                asset,
                job,
                sources[key],
                out / asset["output"],
                findings,
                actions,
                bridge,
                progress=progress,
                offset=written,
            )
            written += asset["frames"]
        if findings.read(1):
            raise ValueError("检测结果包含多余帧。")
    checks = {}
    verified = 0
    with (
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdc-face") as worker,
        (folder / "actions.jsonl").open("rb") as actions,
        (folder / "rechecks.jsonl").open("w") as rechecks,
    ):
        for asset in assets:
            key = asset["asset_id"]
            target = out / asset["output"]
            checks[key] = _readback(
                asset,
                target,
                actions,
                model,
                rechecks,
                worker=worker,
                progress=progress,
                offset=verified,
            )
            verified += asset["frames"]
            checks[key]["output_sha256"] = file_digest(target)
            results[key]["possible_residuals"] = checks[key]["possible_residuals"]
        if actions.read(1):
            raise ValueError("遮盖记录包含多余帧。")
    document(folder, "checks", checks)
    scope = coverage(job, assets, checks)
    document(folder, "media-scope", scope)
    index = ReviewIndex()
    rows(folder, "issues", _issues(folder, index))
    counts = Counter({"assets": len(assets), "face": 0, "plate": 0, "no_hits": 0})
    for detail in results.values():
        counts.update(detail)
    return {
        "counts": dict(counts),
        "assets": results,
        "model": model.settings,
        "bridge": bridge,
        "review_index": index.summary,
        "channel_review": scope,
    }, checks
